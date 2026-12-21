from __future__ import annotations

import pytest
from pydantic import ValidationError

from nonebot_plugin_spg.model import Difficulty
from nonebot_plugin_spg.federation.wire import (
    QQ_PATTERN,
    AckView,
    GrantView,
    OfferView,
    OfferState,
    IntentState,
    OfferCreate,
    HpkeEnvelope,
    SessionState,
    BindingSessionView,
    validate_bot_token,
    new_idempotency_key,
    validate_grant_token,
    validate_idempotency_key,
)

OFFER_ID = "off_" + "A" * 22
TICKET_ID = "tkt_" + "B" * 22


def test_request_models_are_strict() -> None:
    assert (
        OfferCreate(difficulty="risk", capacity=2, offer_public_key="A" * 43).difficulty
        is Difficulty.RISK
    )
    with pytest.raises(ValidationError):
        OfferCreate(
            difficulty="risk",
            capacity=2,
            offer_public_key="A" * 43,
            unexpected=True,
        )
    with pytest.raises(ValidationError):
        OfferCreate(difficulty="risk", capacity=True, offer_public_key="A" * 43)
    with pytest.raises(ValidationError):
        OfferCreate(difficulty="risk", capacity=4, offer_public_key="A" * 43)


def test_response_models_ignore_future_fields() -> None:
    offer = OfferView.model_validate(
        {
            "offer_id": OFFER_ID,
            "state": "open",
            "revision": 1,
            "difficulty": "risk",
            "capacity": 2,
            "unconfirmed_holds": 0,
            "lease_expires_at": 10,
            "expires_at": 20,
            "future_field": "ignored",
        }
    )
    assert offer.state is OfferState.OPEN
    assert offer.capacity == 2


def test_grant_repr_does_not_expose_token() -> None:
    token = "spg_grant_grt_" + "A" * 22 + "." + "B" * 43
    view = GrantView(
        grant_id="grt_" + "A" * 22,
        token=token,
        binding_id="bnd_" + "C" * 22,
        expires_at=100,
    )
    assert token not in repr(view)
    assert token not in str(view)
    assert token not in str(view.model_dump())
    assert view.token.get_secret_value() == token


@pytest.mark.parametrize(
    "value",
    [
        "spg_bot_cred_" + "A" * 22 + "." + "B" * 42,
        "spg_bot_xcred_" + "A" * 22 + "." + "B" * 43,
        "spg_grant_grt_" + "A" * 22 + "." + "B" * 43,
    ],
)
def test_bot_token_validation_rejects_bad_values(value: str) -> None:
    with pytest.raises(ValueError, match="invalid_bot_token"):
        validate_bot_token(value)


def test_valid_tokens_and_idempotency_key() -> None:
    bot = "spg_bot_cred_" + "A" * 22 + "." + "B" * 43
    grant = "spg_grant_grt_" + "A" * 22 + "." + "B" * 43
    assert validate_bot_token(bot) == bot
    assert validate_grant_token(grant) == grant
    key = new_idempotency_key()
    assert validate_idempotency_key(key) == key
    assert len(key) >= 16


def test_session_state_requires_matching_payload() -> None:
    with pytest.raises(ValidationError):
        BindingSessionView(session_id="ses_" + "A" * 22, state="verified", expires_at=1)
    with pytest.raises(ValidationError):
        BindingSessionView(session_id="ses_" + "A" * 22, state="rejected", expires_at=1)
    pending = BindingSessionView(
        session_id="ses_" + "A" * 22,
        state=SessionState.PENDING,
        expires_at=1,
        qr_payload="hypergryph://scan_login?scanId=x",
    )
    assert pending.grant is None


def test_invalid_payload_types_and_statuses() -> None:
    with pytest.raises(ValidationError):
        AckView(event_id="evt_" + "A" * 22, acknowledged=False)
    with pytest.raises(ValidationError):
        HpkeEnvelope(enc="A" * 22, ciphertext="A" * 22)
    pattern = __import__("re").compile(QQ_PATTERN)
    assert pattern.fullmatch("123456789")
    assert not pattern.fullmatch("012345")
    assert IntentState.EXPIRED.value == "expired"
    assert OfferState.EXPIRED.value == "expired"
