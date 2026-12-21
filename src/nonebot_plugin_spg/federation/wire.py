"""SPG-CBM/1 的公开线格式与严格校验。

只描述中心与 bot 之间的协议对象，不依赖 NoneBot 运行时。
"""

from __future__ import annotations

import re
import base64
import secrets
from enum import Enum
from typing import Any, Literal

from pydantic import (
    Field,
    BaseModel,
    SecretStr,
    StrictInt,
    ConfigDict,
    field_validator,
    model_validator,
)

from ..model import Difficulty

ID_PATTERN = r"^(?:cred|bnd|grt|ses|off|tkt|int|mat|evt)_[A-Za-z0-9_-]{22}$"
QQ_PATTERN = r"^[1-9][0-9]{4,10}$"
BOT_TOKEN_PATTERN = r"^spg_bot_(cred_[A-Za-z0-9_-]{22})\.([A-Za-z0-9_-]{43})$"
GRANT_TOKEN_PATTERN = r"^spg_grant_(grt_[A-Za-z0-9_-]{22})\.([A-Za-z0-9_-]{43})$"
IDEMPOTENCY_KEY_PATTERN = r"^[A-Za-z0-9_-]{16,64}$"
ROOM_CODE_PATTERN = r"^[0-9A-Za-z]{4,32}$"

MAX_PLAINTEXT_BYTES = 2048
MAX_CIPHERTEXT_BYTES = MAX_PLAINTEXT_BYTES + 16

_BASE64URL = re.compile(r"^[A-Za-z0-9_-]+$")
_BOT_TOKEN = re.compile(BOT_TOKEN_PATTERN)
_GRANT_TOKEN = re.compile(GRANT_TOKEN_PATTERN)
_IDEMPOTENCY_KEY = re.compile(IDEMPOTENCY_KEY_PATTERN)


def b64url_encode(raw: bytes) -> str:
    """无填充的 URL 安全 base64。"""
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def b64url_decode(value: str) -> bytes:
    """严格解码：只接受规范的、无填充的 base64url。"""
    if not value or not _BASE64URL.fullmatch(value) or len(value) % 4 == 1:
        raise ValueError("invalid_base64url")
    padded = value + "=" * (-len(value) % 4)
    try:
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
    except (ValueError, UnicodeEncodeError) as error:
        raise ValueError("invalid_base64url") from error
    if b64url_encode(raw) != value:
        raise ValueError("invalid_base64url")
    return raw


def _decode_key(value: str) -> str:
    try:
        raw = b64url_decode(value)
    except ValueError as error:
        raise ValueError("invalid_x25519_public_key") from error
    if len(raw) != 32:
        raise ValueError("invalid_x25519_public_key")
    return value


def new_idempotency_key() -> str:
    """为一次新的逻辑 POST/PATCH 生成幂等键；重试时必须复用原值。"""
    return secrets.token_urlsafe(24)


def validate_bot_token(value: str) -> str:
    if not _BOT_TOKEN.fullmatch(value):
        raise ValueError("invalid_bot_token")
    return value


def validate_grant_token(value: str) -> str:
    if not _GRANT_TOKEN.fullmatch(value):
        raise ValueError("invalid_grant_token")
    return value


def validate_idempotency_key(value: str) -> str:
    if not _IDEMPOTENCY_KEY.fullmatch(value):
        raise ValueError("invalid_idempotency_key")
    return value


class SessionState(str, Enum):
    PENDING = "pending"
    SCANNED = "scanned"
    VERIFIED = "verified"
    REJECTED = "rejected"
    EXPIRED = "expired"


class OfferState(str, Enum):
    OPEN = "open"
    WITHDRAWN = "withdrawn"
    EXPIRED = "expired"


class IntentState(str, Enum):
    PENDING = "pending"
    ACCEPTED = "accepted"
    CONFIRMED = "confirmed"
    REJECTED = "rejected"
    CANCELED = "canceled"
    EXPIRED = "expired"


class EventType(str, Enum):
    INTENT_CREATED = "intent.created"
    INTENT_ACCEPTED = "intent.accepted"
    INTENT_REJECTED = "intent.rejected"
    INTENT_CANCELED = "intent.canceled"
    INTENT_CONFIRMED = "intent.confirmed"
    INTENT_EXPIRED = "intent.expired"
    MATCH_ENDED = "match.ended"
    GRANT_REVOKED = "grant.revoked"


class StrictRequest(BaseModel):
    """请求严格：不允许未知字段；整数字段显式使用 StrictInt。"""

    model_config = ConfigDict(extra="forbid", frozen=True)


class WireResponse(BaseModel):
    """响应宽松：忽略未来可能新增的字段。"""

    model_config = ConfigDict(extra="ignore", frozen=True)


class EmptyRequest(StrictRequest):
    pass


class BindingSessionCreate(StrictRequest):
    qq: str = Field(pattern=QQ_PATTERN)


class GrantView(WireResponse):
    grant_id: str = Field(pattern=ID_PATTERN)
    token: SecretStr
    binding_id: str = Field(pattern=ID_PATTERN)
    expires_at: int = Field(ge=0)

    @field_validator("token")
    @classmethod
    def _grant_token(cls, value: SecretStr) -> SecretStr:
        validate_grant_token(value.get_secret_value())
        return value


class BindingSessionView(WireResponse):
    session_id: str = Field(pattern=ID_PATTERN)
    state: SessionState
    expires_at: int = Field(ge=0)
    qr_payload: str | None = None
    grant: GrantView | None = None
    reason: (
        Literal["binding_conflict", "verification_failed", "binding_unavailable"] | None
    ) = None

    @model_validator(mode="after")
    def _state_fields(self) -> BindingSessionView:
        if self.state is SessionState.VERIFIED and self.grant is None:
            raise ValueError("verified session requires grant")
        if self.state is SessionState.REJECTED and self.reason is None:
            raise ValueError("rejected session requires reason")
        if self.state is SessionState.PENDING and not self.qr_payload:
            raise ValueError("pending session requires qr_payload")
        return self


class OfferCreate(StrictRequest):
    difficulty: Difficulty
    capacity: StrictInt = Field(ge=1, le=3)
    offer_public_key: str

    @field_validator("offer_public_key")
    @classmethod
    def _public_key(cls, value: str) -> str:
        return _decode_key(value)


class OfferPatch(StrictRequest):
    revision: StrictInt = Field(ge=1)
    capacity: StrictInt | None = Field(default=None, ge=1, le=3)


class OfferView(WireResponse):
    offer_id: str = Field(pattern=ID_PATTERN)
    state: OfferState
    revision: int = Field(ge=1)
    difficulty: Difficulty
    capacity: int = Field(ge=0, le=3)
    unconfirmed_holds: int = Field(ge=0)
    lease_expires_at: int = Field(ge=0)
    expires_at: int = Field(ge=0)


class OfferDeletedView(WireResponse):
    offer_id: str = Field(pattern=ID_PATTERN)
    state: OfferState


class SearchRequest(StrictRequest):
    difficulty: Difficulty | None = None


class TicketView(WireResponse):
    ticket_id: str = Field(pattern=ID_PATTERN)
    offer_id: str = Field(pattern=ID_PATTERN)
    difficulty: Difficulty
    offer_public_key: str = Field(min_length=1, max_length=64)
    expires_at: int = Field(ge=0)

    @field_validator("offer_public_key")
    @classmethod
    def _public_key(cls, value: str) -> str:
        return _decode_key(value)


class SearchResponse(WireResponse):
    ticket: TicketView | None


class HpkeEnvelope(WireResponse):
    enc: str
    ciphertext: str

    @field_validator("enc")
    @classmethod
    def _enc(cls, value: str) -> str:
        if len(b64url_decode(value)) != 32:
            raise ValueError("invalid_hpke_enc")
        return value

    @field_validator("ciphertext")
    @classmethod
    def _ciphertext(cls, value: str) -> str:
        raw = b64url_decode(value)
        if not 16 <= len(raw) <= MAX_CIPHERTEXT_BYTES:
            raise ValueError("invalid_hpke_ciphertext")
        return value


class IntentHpkeRequest(StrictRequest):
    hpke: HpkeEnvelope


class IntentCreatedView(WireResponse):
    intent_id: str = Field(pattern=ID_PATTERN)
    state: Literal[IntentState.PENDING]
    expires_at: int = Field(ge=0)


class IntentAcceptedView(WireResponse):
    intent_id: str = Field(pattern=ID_PATTERN)
    state: Literal[IntentState.ACCEPTED]
    expires_at: int = Field(ge=0)


class IntentRejectedView(WireResponse):
    intent_id: str = Field(pattern=ID_PATTERN)
    state: Literal[IntentState.REJECTED]


class IntentCanceledView(WireResponse):
    intent_id: str = Field(pattern=ID_PATTERN)
    state: Literal[IntentState.CANCELED]


class IntentConfirmedView(WireResponse):
    intent_id: str = Field(pattern=ID_PATTERN)
    state: Literal[IntentState.CONFIRMED]
    match_id: str = Field(pattern=ID_PATTERN)
    expires_at: int = Field(ge=0)


class LeaveRequest(StrictRequest):
    reason: Literal["left", "closed"]


class MatchEndedView(WireResponse):
    match_id: str = Field(pattern=ID_PATTERN)
    state: Literal["ended"]


class InboxEvent(WireResponse):
    event_id: str = Field(pattern=ID_PATTERN)
    type: str
    created_at: int = Field(ge=0)
    expires_at: int = Field(ge=0)
    data: dict[str, Any]


class InboxView(WireResponse):
    events: list[InboxEvent] = Field(max_length=50)


class AckView(WireResponse):
    event_id: str = Field(pattern=ID_PATTERN)
    acknowledged: Literal[True]


class GrantRevokedView(WireResponse):
    grant_id: str = Field(pattern=ID_PATTERN)
    state: Literal["revoked"]


class KeyPairView(StrictRequest):
    """应用层明文模型共用的严格配置。"""

    model_config = ConfigDict(extra="forbid", frozen=True)


class Contact(KeyPairView):
    qq: str = Field(pattern=QQ_PATTERN)


class JoinRequest(KeyPairView):
    v: Literal[1]
    type: Literal["join_request"]
    reply_key: str
    contact: Contact

    @field_validator("reply_key")
    @classmethod
    def _reply_key(cls, value: str) -> str:
        return _decode_key(value)


class RoomInfo(KeyPairView):
    invite_text: str = Field(min_length=1, max_length=512)
    code: str = Field(pattern=ROOM_CODE_PATTERN)
    difficulty: Difficulty
    note: str | None = Field(default=None, max_length=40)


class MemberInfo(KeyPairView):
    qq: str = Field(pattern=QQ_PATTERN)
    display_name: str | None = Field(default=None, max_length=32)
    role: Literal["host", "member"]


class JoinResponse(KeyPairView):
    v: Literal[1]
    type: Literal["join_response"]
    room: RoomInfo
    members: list[MemberInfo] = Field(min_length=1, max_length=4)

    @model_validator(mode="after")
    def _valid_room(self) -> JoinResponse:
        if self.room.code not in self.room.invite_text:
            raise ValueError("room code not in invite text")
        qq_set = {member.qq for member in self.members}
        if len(qq_set) != len(self.members):
            raise ValueError("duplicate member qq")
        if sum(member.role == "host" for member in self.members) != 1:
            raise ValueError("exactly one host is required")
        return self


class FederationError(Exception):
    """中心返回的非 2xx 协议错误，或成功响应的格式错误。"""

    def __init__(
        self,
        status_code: int,
        code: str,
        *,
        details: dict[str, Any] | None = None,
        retry_after: int | None = None,
        request_id: str | None = None,
    ) -> None:
        self.status_code = status_code
        self.code = code
        self.details = details or {}
        self.retry_after = retry_after
        self.request_id = request_id
        retry = f" retry_after={retry_after}" if retry_after is not None else ""
        super().__init__(f"{code} (HTTP {status_code}){retry}")
