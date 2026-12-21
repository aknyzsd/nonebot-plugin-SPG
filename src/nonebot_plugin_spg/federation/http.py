"""SPG-CBM/1 的最小异步 HTTP 客户端。

这里不运行后台任务、不保存凭据、不自动重试业务操作。调用方负责为一次逻辑操作
复用幂等键，并根据 ``FederationError.retry_after`` 退避。
"""

from __future__ import annotations

import re
from typing import Any, TypeVar
from urllib.parse import quote
from typing_extensions import Self

import httpx
from pydantic import BaseModel, ValidationError

from .wire import (
    ID_PATTERN,
    AckView,
    InboxView,
    OfferView,
    OfferPatch,
    OfferCreate,
    EmptyRequest,
    HpkeEnvelope,
    LeaveRequest,
    SearchRequest,
    StrictRequest,
    MatchEndedView,
    SearchResponse,
    FederationError,
    GrantRevokedView,
    OfferDeletedView,
    IntentCreatedView,
    IntentHpkeRequest,
    BindingSessionView,
    IntentAcceptedView,
    IntentCanceledView,
    IntentRejectedView,
    IntentConfirmedView,
    BindingSessionCreate,
    validate_bot_token,
    new_idempotency_key,
    validate_grant_token,
    validate_idempotency_key,
)
from ..model import Difficulty

_T = TypeVar("_T", bound=BaseModel)
_RESOURCE_ID = re.compile(ID_PATTERN)
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


class FederationClient:
    """一个 bot 实例对中心数据面的异步客户端。

    ``bot_token`` 只放请求头；对象的 repr、异常与响应模型都不会带出完整值。
    传 ``transport`` 仅用于测试/受控代理，不支持任意重定向。
    """

    def __init__(
        self,
        base_url: str,
        bot_token: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        allow_insecure_loopback: bool = False,
        timeout: httpx.Timeout | None = None,
    ) -> None:
        validate_bot_token(bot_token)
        self._base = self._validated_base_url(base_url, allow_insecure_loopback)
        self._bot_token = bot_token
        self._client = httpx.AsyncClient(
            timeout=timeout
            or httpx.Timeout(connect=5.0, read=35.0, write=10.0, pool=5.0),
            follow_redirects=False,
            trust_env=False,
            transport=transport,
        )

    def __repr__(self) -> str:
        return f"FederationClient(base_url={self._base!r})"

    @staticmethod
    def _validated_base_url(base_url: str, allow_insecure_loopback: bool) -> str:
        parsed = httpx.URL(base_url)
        if parsed.scheme not in {"https", "http"} or not parsed.host:
            raise ValueError("invalid_federation_base_url")
        if parsed.userinfo or parsed.query or parsed.fragment:
            raise ValueError("invalid_federation_base_url")
        if parsed.path not in {"", "/"}:
            raise ValueError("federation_base_url_must_not_include_path")
        if parsed.scheme == "http":
            if not (allow_insecure_loopback and parsed.host.lower() in _LOOPBACK_HOSTS):
                raise ValueError("federation_requires_https")
        return base_url.rstrip("/")

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._client.aclose()

    @staticmethod
    def _resource_id(value: str) -> str:
        if not _RESOURCE_ID.fullmatch(value):
            raise ValueError("invalid_resource_id")
        return quote(value, safe="")

    def _headers(
        self,
        *,
        grant: str | None,
        idempotency_key: str | None,
    ) -> dict[str, str]:
        headers = {"Accept": "application/json"}
        if grant is not None:
            headers["Authorization"] = f"Bearer {self._bot_token}"
            headers["X-SPG-User-Grant"] = validate_grant_token(grant)
        else:
            headers["Authorization"] = f"Bearer {self._bot_token}"
        if idempotency_key is not None:
            headers["Idempotency-Key"] = validate_idempotency_key(idempotency_key)
        return headers

    async def _request(
        self,
        method: str,
        path: str,
        response_model: type[_T],
        *,
        expected_statuses: set[int],
        grant: str | None = None,
        idempotency_key: str | None = None,
        body: StrictRequest | None = None,
        params: dict[str, Any] | None = None,
    ) -> _T:
        request_kwargs: dict[str, Any] = {
            "headers": self._headers(grant=grant, idempotency_key=idempotency_key),
            "params": params,
        }
        if body is not None:
            request_kwargs["json"] = body.model_dump(mode="json")
        response = await self._client.request(
            method, f"{self._base}/v1/{path}", **request_kwargs
        )
        request_id = response.headers.get("X-Request-Id")
        if response.status_code not in expected_statuses:
            raise self._error_from_response(response, request_id)

        content_type = response.headers.get("content-type", "")
        if not content_type.lower().startswith("application/json"):
            raise FederationError(
                response.status_code,
                "invalid_response",
                request_id=request_id,
            )
        try:
            return response_model.model_validate_json(response.content)
        except (ValidationError, ValueError):
            raise FederationError(
                response.status_code,
                "invalid_response",
                request_id=request_id,
            ) from None

    @staticmethod
    def _error_from_response(
        response: httpx.Response, header_request_id: str | None
    ) -> FederationError:
        code = "invalid_response"
        details: dict[str, Any] = {}
        request_id = header_request_id
        try:
            payload = response.json()
        except ValueError:
            payload = None
        if isinstance(payload, dict):
            raw_id = payload.get("request_id")
            if isinstance(raw_id, str):
                request_id = raw_id
            error = payload.get("error")
            if isinstance(error, dict):
                raw_code = error.get("code")
                if isinstance(raw_code, str) and raw_code:
                    code = raw_code
                raw_details = error.get("details")
                if isinstance(raw_details, dict):
                    details = raw_details
        retry_after: int | None = None
        raw_retry = response.headers.get("Retry-After")
        if raw_retry is not None and raw_retry.isascii() and raw_retry.isdigit():
            retry_after = int(raw_retry)
        return FederationError(
            response.status_code,
            code,
            details=details,
            retry_after=retry_after,
            request_id=request_id,
        )

    async def create_binding_session(
        self, qq: str, *, idempotency_key: str
    ) -> BindingSessionView:
        return await self._request(
            "POST",
            "binding-sessions",
            BindingSessionView,
            expected_statuses={201},
            idempotency_key=idempotency_key,
            body=BindingSessionCreate(qq=qq),
        )

    async def get_binding_session(self, session_id: str) -> BindingSessionView:
        return await self._request(
            "GET",
            f"binding-sessions/{self._resource_id(session_id)}",
            BindingSessionView,
            expected_statuses={200},
        )

    async def revoke_grant(self, grant_id: str) -> GrantRevokedView:
        return await self._request(
            "DELETE",
            f"grants/{self._resource_id(grant_id)}",
            GrantRevokedView,
            expected_statuses={200},
        )

    async def create_offer(
        self, grant: str, payload: OfferCreate, *, idempotency_key: str
    ) -> OfferView:
        return await self._request(
            "POST",
            "offers",
            OfferView,
            expected_statuses={201},
            grant=grant,
            idempotency_key=idempotency_key,
            body=payload,
        )

    async def update_offer(
        self,
        grant: str,
        offer_id: str,
        payload: OfferPatch,
        *,
        idempotency_key: str,
    ) -> OfferView:
        return await self._request(
            "PATCH",
            f"offers/{self._resource_id(offer_id)}",
            OfferView,
            expected_statuses={200},
            grant=grant,
            idempotency_key=idempotency_key,
            body=payload,
        )

    async def delete_offer(self, offer_id: str) -> OfferDeletedView:
        return await self._request(
            "DELETE",
            f"offers/{self._resource_id(offer_id)}",
            OfferDeletedView,
            expected_statuses={200},
        )

    async def search(
        self,
        grant: str,
        difficulty: Difficulty | None = None,
        *,
        idempotency_key: str,
    ) -> SearchResponse:
        return await self._request(
            "POST",
            "search",
            SearchResponse,
            expected_statuses={200},
            grant=grant,
            idempotency_key=idempotency_key,
            body=SearchRequest(difficulty=difficulty),
        )

    async def create_intent(
        self,
        grant: str,
        ticket_id: str,
        hpke: HpkeEnvelope,
        *,
        idempotency_key: str,
    ) -> IntentCreatedView:
        return await self._request(
            "POST",
            f"tickets/{self._resource_id(ticket_id)}/intents",
            IntentCreatedView,
            expected_statuses={201},
            grant=grant,
            idempotency_key=idempotency_key,
            body=IntentHpkeRequest(hpke=hpke),
        )

    async def accept_intent(
        self,
        grant: str,
        intent_id: str,
        hpke: HpkeEnvelope,
        *,
        idempotency_key: str,
    ) -> IntentAcceptedView:
        return await self._request(
            "POST",
            f"intents/{self._resource_id(intent_id)}/accept",
            IntentAcceptedView,
            expected_statuses={200},
            grant=grant,
            idempotency_key=idempotency_key,
            body=IntentHpkeRequest(hpke=hpke),
        )

    async def reject_intent(
        self, grant: str, intent_id: str, *, idempotency_key: str
    ) -> IntentRejectedView:
        return await self._request(
            "POST",
            f"intents/{self._resource_id(intent_id)}/reject",
            IntentRejectedView,
            expected_statuses={200},
            grant=grant,
            idempotency_key=idempotency_key,
            body=EmptyRequest(),
        )

    async def confirm_intent(
        self, grant: str, intent_id: str, *, idempotency_key: str
    ) -> IntentConfirmedView:
        return await self._request(
            "POST",
            f"intents/{self._resource_id(intent_id)}/confirm",
            IntentConfirmedView,
            expected_statuses={200},
            grant=grant,
            idempotency_key=idempotency_key,
            body=EmptyRequest(),
        )

    async def cancel_intent(
        self, grant: str, intent_id: str, *, idempotency_key: str
    ) -> IntentCanceledView:
        return await self._request(
            "POST",
            f"intents/{self._resource_id(intent_id)}/cancel",
            IntentCanceledView,
            expected_statuses={200},
            grant=grant,
            idempotency_key=idempotency_key,
            body=EmptyRequest(),
        )

    async def get_inbox(self, *, wait: int = 0) -> InboxView:
        if isinstance(wait, bool) or not isinstance(wait, int) or not 0 <= wait <= 25:
            raise ValueError("invalid_inbox_wait")
        return await self._request(
            "GET",
            "inbox",
            InboxView,
            expected_statuses={200},
            params={"wait": wait},
        )

    async def ack_event(self, event_id: str, *, idempotency_key: str) -> AckView:
        return await self._request(
            "POST",
            f"inbox/{self._resource_id(event_id)}/ack",
            AckView,
            expected_statuses={200},
            idempotency_key=idempotency_key,
            body=EmptyRequest(),
        )

    async def leave_match(
        self,
        grant: str,
        match_id: str,
        reason: str,
        *,
        idempotency_key: str,
    ) -> MatchEndedView:
        return await self._request(
            "POST",
            f"matches/{self._resource_id(match_id)}/leave",
            MatchEndedView,
            expected_statuses={200},
            grant=grant,
            idempotency_key=idempotency_key,
            body=LeaveRequest(reason=reason),
        )


__all__ = ["FederationClient", "new_idempotency_key"]
