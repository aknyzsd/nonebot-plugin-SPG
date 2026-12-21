from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from nonebot_plugin_spg.federation.http import FederationClient
from nonebot_plugin_spg.federation.wire import (
    Difficulty,
    OfferPatch,
    OfferCreate,
    HpkeEnvelope,
    FederationError,
)

BOT_TOKEN = "spg_bot_cred_" + "A" * 22 + "." + "B" * 43
GRANT_TOKEN = "spg_grant_grt_" + "C" * 22 + "." + "D" * 43
OFFER_ID = "off_" + "E" * 22
TICKET_ID = "tkt_" + "F" * 22
INTENT_ID = "int_" + "G" * 22
SESSION_ID = "ses_" + "H" * 22
EVENT_ID = "evt_" + "I" * 22
ENVELOPE = HpkeEnvelope(enc="A" * 43, ciphertext="A" * 43)


def _client(handler: Any) -> FederationClient:
    return FederationClient(
        "https://center.example",
        BOT_TOKEN,
        transport=httpx.MockTransport(handler),
    )


async def test_binding_session_request_and_response() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            201,
            json={
                "session_id": SESSION_ID,
                "state": "pending",
                "qr_payload": "hypergryph://scan_login?scanId=x",
                "expires_at": 123,
            },
            headers={"X-Request-Id": "req-1"},
        )

    async with _client(handler) as client:
        result = await client.create_binding_session(
            "123456789", idempotency_key="idem-key-1234567890"
        )

    assert result.session_id == SESSION_ID
    assert len(seen) == 1
    request = seen[0]
    assert request.method == "POST"
    assert str(request.url) == "https://center.example/v1/binding-sessions"
    assert request.headers["authorization"] == f"Bearer {BOT_TOKEN}"
    assert request.headers["idempotency-key"] == "idem-key-1234567890"
    assert "x-spg-user-grant" not in request.headers
    assert json.loads(request.content) == {"qq": "123456789"}


async def test_offer_and_intent_use_grant_and_strict_body() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/v1/offers" and request.method == "POST":
            return httpx.Response(
                201,
                json={
                    "offer_id": OFFER_ID,
                    "state": "open",
                    "revision": 1,
                    "difficulty": "risk",
                    "capacity": 2,
                    "unconfirmed_holds": 0,
                    "lease_expires_at": 10,
                    "expires_at": 20,
                },
            )
        if request.url.path.startswith("/v1/offers/") and request.method == "PATCH":
            return httpx.Response(
                200,
                json={
                    "offer_id": OFFER_ID,
                    "state": "open",
                    "revision": 2,
                    "difficulty": "risk",
                    "capacity": 1,
                    "unconfirmed_holds": 0,
                    "lease_expires_at": 10,
                    "expires_at": 20,
                },
            )
        return httpx.Response(
            201,
            json={"intent_id": INTENT_ID, "state": "pending", "expires_at": 10},
        )

    async with _client(handler) as client:
        offer = await client.create_offer(
            GRANT_TOKEN,
            OfferCreate(
                difficulty=Difficulty.RISK,
                capacity=2,
                offer_public_key="A" * 43,
            ),
            idempotency_key="idem-create-offer-1",
        )
        await client.create_intent(
            GRANT_TOKEN,
            TICKET_ID,
            ENVELOPE,
            idempotency_key="idem-create-intent-1",
        )
        await client.update_offer(
            GRANT_TOKEN,
            OFFER_ID,
            OfferPatch(revision=1, capacity=1),
            idempotency_key="idem-patch-offer-1",
        )

    assert offer.offer_id == OFFER_ID
    assert seen[0].headers["x-spg-user-grant"] == GRANT_TOKEN
    assert json.loads(seen[0].content) == {
        "difficulty": "risk",
        "capacity": 2,
        "offer_public_key": "A" * 43,
    }
    assert seen[1].url.path == f"/v1/tickets/{TICKET_ID}/intents"
    assert json.loads(seen[1].content) == {
        "hpke": {"enc": ENVELOPE.enc, "ciphertext": ENVELOPE.ciphertext}
    }
    assert json.loads(seen[2].content) == {"revision": 1, "capacity": 1}


async def test_profile_repr_and_errors_do_not_expose_secrets() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            429,
            json={
                "error": {
                    "code": "rate_limited",
                    "details": {"field": "capacity"},
                },
                "request_id": "req-err",
            },
            headers={"Retry-After": "7", "X-Request-Id": "req-header"},
        )

    client = _client(handler)
    assert BOT_TOKEN not in repr(client)
    assert GRANT_TOKEN not in repr(client)
    with pytest.raises(FederationError) as caught:
        await client.create_offer(
            GRANT_TOKEN,
            OfferCreate(difficulty="risk", capacity=2, offer_public_key="A" * 43),
            idempotency_key="idem-offer-error-1",
        )
    await client.aclose()

    error = caught.value
    assert error.status_code == 429
    assert error.code == "rate_limited"
    assert error.details == {"field": "capacity"}
    assert error.retry_after == 7
    assert error.request_id == "req-err"
    assert BOT_TOKEN not in str(error)
    assert GRANT_TOKEN not in str(error)


async def test_redirect_is_not_followed() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(302, headers={"Location": "https://evil.example/"})

    async with _client(handler) as client:
        with pytest.raises(FederationError) as caught:
            await client.get_inbox()

    assert caught.value.status_code == 302
    assert caught.value.code == "invalid_response"
    assert len(seen) == 1


async def test_success_with_wrong_payload_is_contract_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"events": "not-a-list"})

    async with _client(handler) as client:
        with pytest.raises(FederationError) as caught:
            await client.get_inbox(wait=0)
    assert caught.value.status_code == 200
    assert caught.value.code == "invalid_response"


async def test_inbox_wait_is_bounded_before_network() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("network must not be called for invalid wait")

    async with _client(handler) as client:
        with pytest.raises(ValueError, match="invalid_inbox_wait"):
            await client.get_inbox(wait=26)


def test_base_url_requires_https_except_explicit_loopback() -> None:
    with pytest.raises(ValueError, match="federation_requires_https"):
        FederationClient("http://center.example", BOT_TOKEN)
    with pytest.raises(ValueError, match="must_not_include_path"):
        FederationClient("https://center.example/api", BOT_TOKEN)
    with pytest.raises(ValueError, match="invalid_bot_token"):
        FederationClient("https://center.example", "bad")
    client = FederationClient(
        "http://127.0.0.1:8000",
        BOT_TOKEN,
        allow_insecure_loopback=True,
        transport=httpx.MockTransport(lambda request: httpx.Response(200)),
    )
    assert not hasattr(client, "_allow_insecure_loopback")


async def test_leave_and_cancel_require_idempotency_and_grant() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path.endswith("/leave"):
            return httpx.Response(
                200,
                json={"match_id": "mat_" + "J" * 22, "state": "ended"},
            )
        return httpx.Response(
            200,
            json={"intent_id": INTENT_ID, "state": "canceled"},
        )

    async with _client(handler) as client:
        await client.cancel_intent(
            GRANT_TOKEN, INTENT_ID, idempotency_key="idem-cancel-intent-1"
        )
        await client.leave_match(
            GRANT_TOKEN,
            "mat_" + "J" * 22,
            "left",
            idempotency_key="idem-leave-match-1",
        )

    assert json.loads(seen[0].content) == {}
    assert seen[0].headers["x-spg-user-grant"] == GRANT_TOKEN
    assert json.loads(seen[1].content) == {"reason": "left"}
    assert seen[1].headers["idempotency-key"] == "idem-leave-match-1"
