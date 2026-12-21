from __future__ import annotations

import base64
from typing import Any

import pytest
from pydantic import ValidationError

from nonebot_plugin_spg.federation.wire import (
    Contact,
    RoomInfo,
    MemberInfo,
    JoinRequest,
    HpkeEnvelope,
    JoinResponse,
    b64url_decode,
)
from nonebot_plugin_spg.federation.crypto import (
    HPKEError,
    HPKEKeyPair,
    open_join_request,
    seal_join_request,
    open_join_response,
    seal_join_response,
)

OFFER_ID = "off_" + "A" * 22
INTENT_ID = "int_" + "B" * 22


def _join_request(reply_key: HPKEKeyPair) -> JoinRequest:
    return JoinRequest(
        v=1,
        type="join_request",
        reply_key=reply_key.public_key,
        contact=Contact(qq="123456789"),
    )


def _join_response() -> JoinResponse:
    return JoinResponse(
        v=1,
        type="join_response",
        room=RoomInfo(
            invite_text="[abcd] 房主邀请你加入卫戍协议:规程【险境模拟】",
            code="abcd",
            difficulty="risk",
            note="晚上八点",
        ),
        members=[
            MemberInfo(qq="123456789", display_name="房主", role="host"),
            MemberInfo(qq="987654321", display_name="队友", role="member"),
        ],
    )


def test_intent_hpke_roundtrip_and_wire_sizes() -> None:
    offer = HPKEKeyPair.generate()
    reply = HPKEKeyPair.generate()
    request = _join_request(reply)

    envelope = seal_join_request(OFFER_ID, offer.public_key, request)

    assert len(b64url_decode(envelope.enc)) == 32
    assert len(b64url_decode(envelope.ciphertext)) <= 2048 + 16
    assert open_join_request(OFFER_ID, offer, envelope) == request
    assert "private" not in repr(offer).lower()


def test_accept_hpke_roundtrip() -> None:
    reply = HPKEKeyPair.generate()
    response = _join_response()

    envelope = seal_join_response(INTENT_ID, reply.public_key, response)

    assert open_join_response(INTENT_ID, reply, envelope) == response


def test_hpke_rejects_wrong_context_and_wrong_key() -> None:
    offer = HPKEKeyPair.generate()
    reply = HPKEKeyPair.generate()
    request = _join_request(reply)
    envelope = seal_join_request(OFFER_ID, offer.public_key, request)

    with pytest.raises(HPKEError, match="decryption_failed"):
        open_join_request("off_" + "C" * 22, offer, envelope)
    with pytest.raises(HPKEError, match="decryption_failed"):
        open_join_request(OFFER_ID, HPKEKeyPair.generate(), envelope)


def test_hpke_rejects_tampered_ciphertext() -> None:
    offer = HPKEKeyPair.generate()
    reply = HPKEKeyPair.generate()
    envelope = seal_join_request(OFFER_ID, offer.public_key, _join_request(reply))
    raw = bytearray(b64url_decode(envelope.ciphertext))
    raw[-1] ^= 1
    tampered = envelope.model_copy(
        update={
            "ciphertext": base64.urlsafe_b64encode(bytes(raw)).rstrip(b"=").decode()
        }
    )

    with pytest.raises(HPKEError, match="decryption_failed"):
        open_join_request(OFFER_ID, offer, tampered)


def test_hpke_accept_wrong_intent_context() -> None:
    reply = HPKEKeyPair.generate()
    envelope = seal_join_response(INTENT_ID, reply.public_key, _join_response())

    with pytest.raises(HPKEError, match="decryption_failed"):
        open_join_response("int_" + "C" * 22, reply, envelope)


def test_oversized_plaintext_is_rejected_before_encrypting() -> None:
    offer = HPKEKeyPair.generate()
    reply = HPKEKeyPair.generate()
    huge = "abcd" + "🏠" * 508
    payload = JoinResponse(
        v=1,
        type="join_response",
        room=RoomInfo(invite_text=huge, code="abcd", difficulty="risk", note="x" * 40),
        members=[MemberInfo(qq="123456789", role="host")],
    )

    with pytest.raises(HPKEError, match="plaintext_too_large"):
        seal_join_response(INTENT_ID, reply.public_key, payload)
    # offer 公钥无关，确认没有生成任何可发送的密文。
    assert offer.public_key


def test_plaintext_schema_rejects_code_not_in_invite() -> None:
    with pytest.raises(ValidationError, match="room code not in invite text"):
        JoinResponse(
            v=1,
            type="join_response",
            room=RoomInfo(invite_text="[wxyz] 邀请", code="abcd", difficulty="risk"),
            members=[MemberInfo(qq="123456789", role="host")],
        )


@pytest.mark.parametrize(
    ("members", "message"),
    [
        (
            [MemberInfo(qq="123456789", role="member")],
            "exactly one host",
        ),
        (
            [
                MemberInfo(qq="123456789", role="host"),
                MemberInfo(qq="123456789", role="member"),
            ],
            "duplicate member qq",
        ),
    ],
)
def test_plaintext_schema_rejects_bad_members(
    members: list[MemberInfo], message: str
) -> None:
    with pytest.raises(ValidationError, match=message):
        JoinResponse(
            v=1,
            type="join_response",
            room=RoomInfo(invite_text="[abcd] 邀请", code="abcd", difficulty="risk"),
            members=members,
        )


@pytest.mark.parametrize(
    "payload",
    [
        {"enc": "!!!", "ciphertext": "A" * 22},
        {"enc": "A" * 22, "ciphertext": "A" * 8},
    ],
)
def test_hpke_envelope_validation(payload: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        HpkeEnvelope.model_validate(payload)


def test_hpke_envelope_tolerates_future_fields() -> None:
    envelope = HpkeEnvelope.model_validate(
        {"enc": "A" * 43, "ciphertext": "A" * 43, "extra": 1}
    )
    assert envelope.enc == "A" * 43


def test_join_request_rejects_unknown_fields_and_noncanonical_qq() -> None:
    reply = HPKEKeyPair.generate()
    with pytest.raises(ValidationError):
        JoinRequest.model_validate(
            {
                "v": 1,
                "type": "join_request",
                "reply_key": reply.public_key,
                "contact": {"qq": "123456789"},
                "extra": "nope",
            }
        )
    with pytest.raises(ValidationError):
        Contact(qq="012345")
