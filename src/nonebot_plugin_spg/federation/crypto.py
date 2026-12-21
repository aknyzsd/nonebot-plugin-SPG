"""SPG-CBM/1 的 HPKE 封装和可验证的应用层明文。

规范要求 Base 模式、X25519 / HKDF-SHA-256 / ChaCha20Poly1305；上下文使用
``info``，aad 固定为空。中心只转发，不持有任何私钥。
"""

from __future__ import annotations

import re
import json
from types import MappingProxyType
from typing import Any

from pydantic import ValidationError
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hpke
from cryptography.hazmat.primitives.asymmetric import x25519

from .wire import (
    ID_PATTERN,
    MAX_PLAINTEXT_BYTES,
    JoinRequest,
    HpkeEnvelope,
    JoinResponse,
    b64url_decode,
    b64url_encode,
)

_SUITE = hpke.Suite(
    hpke.KEM.X25519,
    hpke.KDF.HKDF_SHA256,
    hpke.AEAD.CHACHA20_POLY1305,
)
_ENC_LEN = 32
_TAG_LEN = 16
_ID = re.compile(ID_PATTERN)
_INTENT_INFO = b"SPG-CBM/1 intent\x00"
_ACCEPT_INFO = b"SPG-CBM/1 accept\x00"


class HPKEError(ValueError):
    """密钥、密文或明文不合法；不得把部分明文交给业务。"""


class HPKEKeyPair:
    """一次性 X25519 密钥对；私钥对象的 repr 不输出密钥内容。"""

    __slots__ = ("_private_key", "public_key")

    def __init__(self, private_key: x25519.X25519PrivateKey) -> None:
        self._private_key = private_key
        self.public_key = b64url_encode(private_key.public_key().public_bytes_raw())

    @classmethod
    def generate(cls) -> HPKEKeyPair:
        return cls(x25519.X25519PrivateKey.generate())

    def __repr__(self) -> str:
        return f"HPKEKeyPair(public_key={self.public_key!r})"


def _context(prefix: bytes, resource_id: str) -> bytes:
    if not _ID.fullmatch(resource_id):
        raise HPKEError("invalid_context_id")
    return prefix + resource_id.encode("ascii")


def _canonical_json(payload: JoinRequest | JoinResponse) -> bytes:
    try:
        raw = json.dumps(
            payload.model_dump(mode="json"),
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as error:
        raise HPKEError("invalid_payload") from error
    if not 1 <= len(raw) <= MAX_PLAINTEXT_BYTES:
        raise HPKEError("plaintext_too_large")
    return raw


def _seal(
    public_key: str, info: bytes, payload: JoinRequest | JoinResponse
) -> HpkeEnvelope:
    plaintext = _canonical_json(payload)
    try:
        raw_public = b64url_decode(public_key)
        recipient = x25519.X25519PublicKey.from_public_bytes(raw_public)
        combined = _SUITE.encrypt(plaintext, recipient, info)
    except (ValueError, TypeError):
        raise HPKEError("encryption_failed") from None
    enc, ciphertext = combined[:_ENC_LEN], combined[_ENC_LEN:]
    return HpkeEnvelope(
        enc=b64url_encode(enc),
        ciphertext=b64url_encode(ciphertext),
    )


def _reject_constant(_: str) -> Any:
    raise HPKEError("invalid_json_constant")


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise HPKEError("duplicate_json_key")
        result[key] = value
    return result


def _parse_plaintext(raw: bytes, model: type[JoinRequest | JoinResponse]) -> Any:
    if not 1 <= len(raw) <= MAX_PLAINTEXT_BYTES:
        raise HPKEError("plaintext_size")
    try:
        text = raw.decode("utf-8")
        parsed = json.loads(
            text,
            object_pairs_hook=_unique_object,
            parse_constant=_reject_constant,
        )
    except (UnicodeDecodeError, json.JSONDecodeError, TypeError) as error:
        raise HPKEError("invalid_payload") from error
    if not isinstance(parsed, dict):
        raise HPKEError("invalid_payload")
    try:
        return model.model_validate(parsed)
    except ValidationError as error:
        raise HPKEError("invalid_payload") from error


def _open(
    envelope: HpkeEnvelope,
    key: HPKEKeyPair,
    info: bytes,
    model: type[JoinRequest | JoinResponse],
) -> Any:
    try:
        enc = b64url_decode(envelope.enc)
        ciphertext = b64url_decode(envelope.ciphertext)
    except ValueError as error:
        raise HPKEError("invalid_envelope") from error
    if len(enc) != _ENC_LEN or not _TAG_LEN <= len(ciphertext):
        raise HPKEError("invalid_envelope")
    try:
        plaintext = _SUITE.decrypt(enc + ciphertext, key._private_key, info)
    except (ValueError, InvalidTag, TypeError) as error:
        raise HPKEError("decryption_failed") from error
    return _parse_plaintext(plaintext, model)


def seal_join_request(
    offer_id: str,
    offer_public_key: str,
    request: JoinRequest,
) -> HpkeEnvelope:
    """把加入申请封装给 offer 公钥；上下文绑定 offer_id。"""
    info = _context(_INTENT_INFO, offer_id)
    return _seal(offer_public_key, info, request)


def open_join_request(
    offer_id: str,
    offer_key: HPKEKeyPair,
    envelope: HpkeEnvelope,
) -> JoinRequest:
    info = _context(_INTENT_INFO, offer_id)
    return _open(envelope, offer_key, info, JoinRequest)


def seal_join_response(
    intent_id: str,
    reply_public_key: str,
    response: JoinResponse,
) -> HpkeEnvelope:
    """把房主回复封装给该 intent 的一次性回复公钥。"""
    info = _context(_ACCEPT_INFO, intent_id)
    return _seal(reply_public_key, info, response)


def open_join_response(
    intent_id: str,
    reply_key: HPKEKeyPair,
    envelope: HpkeEnvelope,
) -> JoinResponse:
    info = _context(_ACCEPT_INFO, intent_id)
    return _open(envelope, reply_key, info, JoinResponse)


# 仅供调用方/测试引用常量，避免两处各自拼错上下文。
CONTEXTS = MappingProxyType(
    {
        "intent_label": _INTENT_INFO,
        "accept_label": _ACCEPT_INFO,
        "enc_length": _ENC_LEN,
    }
)
