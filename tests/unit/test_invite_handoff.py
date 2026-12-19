"""群内贴邀请后私聊确认提示的交接：提示发不出去要回滚本次待确认房。"""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING, cast
from datetime import datetime, timezone, timedelta

if TYPE_CHECKING:
    from nonebot.adapters import Bot, Event

from nonebot.exception import FinishedException

from nonebot_plugin_spg import handlers
from nonebot_plugin_spg.model import Room, Difficulty, RoomStatus

INVITE_TEXT = "[f46hhhd4hde3lf]一只沙貂邀请你加入卫戍协议:规程【险境模拟】 2"
CONFIRM_TOKEN = "123456"


class _FakeStore:
    async def find_active_by_code(self, code: str, namespace: str | None = None):
        return None


class _FakeService:
    def __init__(
        self,
        room: Room,
        *,
        cancel_result: bool,
        cancel_error: Exception | None = None,
    ) -> None:
        self.store = _FakeStore()
        self.room = room
        self.cancel_result = cancel_result
        self.cancel_error = cancel_error
        self.cancelled: list[tuple[str, int]] = []
        self.create_kwargs: dict[str, object] = {}

    async def create_pending(self, uid: str, code: str, seats: int, difficulty, **kw):
        self.create_kwargs = kw
        return self.room

    async def cancel_pending(self, uid: str, room_id: int) -> bool:
        self.cancelled.append((uid, room_id))
        if self.cancel_error is not None:
            raise self.cancel_error
        return self.cancel_result


async def _run_invite(
    monkeypatch,
    *,
    pending: object | None,
    cancel_result: bool,
    cancel_error: Exception | None = None,
) -> tuple[list[str], list[str], list[tuple[str, str, int]], _FakeService]:
    now = datetime.now(timezone.utc)
    room = Room(
        id=7,
        code="f46hhhd4hde3lf",
        difficulty=Difficulty.RISK,
        seats=2,
        filled=0,
        host_uid="10001",
        status=RoomStatus.PENDING,
        created_at=now,
        expires_at=now,
        invite_text=INVITE_TEXT.rsplit(" ", 1)[0],
    )
    fake_service = _FakeService(
        room, cancel_result=cancel_result, cancel_error=cancel_error
    )
    monkeypatch.setattr(handlers, "service", fake_service)
    monkeypatch.setattr(handlers.plugin_config, "spg_lianji_open", True)

    finished: list[str] = []
    remembered: list[tuple[str, str, int]] = []
    cleared: list[str] = []
    private_calls: list[dict[str, object]] = []

    async def fake_finish(text: str) -> None:
        finished.append(text)
        raise FinishedException()

    async def fake_send_private(
        bot, user_id: str, text: str, *, parent_id: str | None = None
    ) -> bool:
        private_calls.append({"uid": user_id, "text": text, "parent_id": parent_id})
        return False

    monkeypatch.setattr(handlers, "invite", SimpleNamespace(finish=fake_finish))
    monkeypatch.setattr(handlers, "session_scope", lambda ev, bot=None: (True, "g1"))
    monkeypatch.setattr(handlers, "event_parent_id", lambda ev, bot=None: "g1")
    monkeypatch.setattr(handlers, "send_private", fake_send_private)
    monkeypatch.setattr(
        handlers,
        "remember_confirm",
        lambda uid, action, room_id: (
            remembered.append((uid, action, room_id)),
            SimpleNamespace(token=CONFIRM_TOKEN, generation=0),
        )[1],
    )
    monkeypatch.setattr(handlers, "peek_confirm", lambda uid: pending)
    monkeypatch.setattr(handlers, "clear_confirm", lambda uid: cleared.append(uid))

    event = cast(
        "Event",
        SimpleNamespace(
            get_plaintext=lambda: INVITE_TEXT,
            get_user_id=lambda: "10001",
        ),
    )
    try:
        await handlers._handle_invite(cast("Bot", object()), event)
    except FinishedException:
        pass

    assert len(private_calls) == 1
    assert private_calls[0]["parent_id"] == "g1"
    assert remembered == [("10001", "open", 7)]
    assert fake_service.create_kwargs.get("origin_group") == "g1"
    return finished, cleared, remembered, fake_service


async def test_invite_group_prompt_failure_rolls_back_pending(monkeypatch):
    pending = SimpleNamespace(
        action="open", room_id=7, token=CONFIRM_TOKEN, generation=0
    )
    finished, cleared, _, fake_service = await _run_invite(
        monkeypatch, pending=pending, cancel_result=True
    )

    assert fake_service.cancelled == [("10001", 7)]
    assert cleared == ["10001"]
    assert len(finished) == 1
    assert "已取消" in finished[0]


async def test_invite_group_prompt_failure_keeps_successor_confirmation(monkeypatch):
    """旧请求的失败回调不能清掉后来新房间的确认槽。"""
    pending = SimpleNamespace(action="open", room_id=8, token="999999", generation=0)
    finished, cleared, _, fake_service = await _run_invite(
        monkeypatch, pending=pending, cancel_result=False
    )

    assert fake_service.cancelled == []
    assert cleared == []
    assert finished == []


async def test_invite_group_prompt_failure_keeps_reissued_prompt(monkeypatch):
    """重发提示换了新确认码后，首次发送失败不能再关掉这个待确认房。"""
    pending = SimpleNamespace(
        action="open", room_id=7, token=CONFIRM_TOKEN, generation=1
    )
    finished, cleared, _, fake_service = await _run_invite(
        monkeypatch, pending=pending, cancel_result=True
    )

    assert fake_service.cancelled == []
    assert cleared == []
    assert finished == []


async def test_invite_group_prompt_failure_does_not_close_confirmed_room(monkeypatch):
    """发送期间已被确认的房间不再 PENDING，迟到的回滚不能关它。"""
    finished, cleared, _, fake_service = await _run_invite(
        monkeypatch, pending=None, cancel_result=False
    )

    assert fake_service.cancelled == []
    assert cleared == []
    assert finished == []


async def test_invite_group_prompt_failure_keeps_confirmation_when_close_fails(
    monkeypatch,
):
    """关房失败时房间仍 PENDING，不能提前把确认槽清掉。"""
    from nonebot_plugin_spg.model import SpgError

    pending = SimpleNamespace(
        action="open", room_id=7, token=CONFIRM_TOKEN, generation=0
    )
    finished, cleared, _, fake_service = await _run_invite(
        monkeypatch,
        pending=pending,
        cancel_result=False,
        cancel_error=SpgError("error.not_host"),
    )

    assert fake_service.cancelled == [("10001", 7)]
    assert cleared == []
    assert finished == []


def test_duplicate_invite_text_reuses_existing_token(monkeypatch):
    now = datetime.now(timezone.utc)
    room = Room(
        id=7,
        code="f46hhhd4hde3lf",
        difficulty=Difficulty.RISK,
        seats=2,
        filled=0,
        host_uid="10001",
        status=RoomStatus.PENDING,
        created_at=now,
        expires_at=now,
    )
    monkeypatch.setattr(
        handlers,
        "peek_confirm",
        lambda uid: SimpleNamespace(action="open", room_id=7, token="654321"),
    )
    text = handlers._invite_duplicate_text(room, "10001")
    assert "确认 654321" in text


def test_duplicate_invite_text_uses_close_for_expired_code(monkeypatch):
    now = datetime.now(timezone.utc)
    room = Room(
        id=7,
        code="f46hhhd4hde3lf",
        difficulty=Difficulty.RISK,
        seats=2,
        filled=0,
        host_uid="10001",
        status=RoomStatus.PENDING,
        created_at=now,
        expires_at=now,
    )
    monkeypatch.setattr(handlers, "peek_confirm", lambda uid: None)
    text = handlers._invite_duplicate_text(room, "10001")
    assert f"{handlers.spec.roots[0]} 关闭" in text


async def test_reissue_open_prompt_bumps_generation(monkeypatch):
    from nonebot_plugin_spg import runtime

    monkeypatch.setattr(runtime, "_pending", {})
    monkeypatch.setattr(handlers, "_invite_locks", {})
    pending = runtime.remember_confirm("u1", "open", 7)
    now = datetime.now(timezone.utc)
    room = Room(
        id=7,
        code="f46hhhd4hde3lf",
        difficulty=Difficulty.RISK,
        seats=2,
        filled=0,
        host_uid="u1",
        status=RoomStatus.PENDING,
        created_at=now,
        expires_at=now + timedelta(minutes=5),
    )
    sent: list[str] = []
    finished: list[str] = []

    async def fake_send(text: str) -> None:
        sent.append(text)

    async def fake_finish(text: str = "") -> None:
        finished.append(text)
        raise FinishedException()

    class _Store:
        async def get_room(self, room_id: int):
            return room

    monkeypatch.setattr(handlers, "service", SimpleNamespace(store=_Store()))
    monkeypatch.setattr(
        handlers,
        "invite",
        SimpleNamespace(send=fake_send, finish=fake_finish),
    )
    monkeypatch.setattr(handlers, "event_parent_id", lambda event, bot=None: None)
    try:
        await handlers._reissue_open_prompt(
            cast("Bot", object()),
            cast("Event", SimpleNamespace()),
            "u1",
            room,
            in_group=False,
        )
    except FinishedException:
        pass

    current = runtime.peek_confirm("u1")
    assert current is not None
    assert current.token == pending.token
    assert current.generation == 1
    assert f"确认 {pending.token}" in sent[0]
    assert finished == [""]


async def test_reissue_open_prompt_skips_while_confirm_in_progress(monkeypatch):
    from nonebot_plugin_spg import runtime

    monkeypatch.setattr(runtime, "_pending", {})
    monkeypatch.setattr(runtime, "_confirm_in_progress", {"u1": 1})
    monkeypatch.setattr(handlers, "_invite_locks", {})
    pending = runtime.remember_confirm("u1", "open", 7)
    now = datetime.now(timezone.utc)
    room = Room(
        id=7,
        code="f46hhhd4hde3lf",
        difficulty=Difficulty.RISK,
        seats=2,
        filled=0,
        host_uid="u1",
        status=RoomStatus.PENDING,
        created_at=now,
        expires_at=now + timedelta(minutes=5),
    )
    finished: list[str] = []

    async def fake_finish(text: str = "") -> None:
        finished.append(text)
        raise FinishedException()

    class _Store:
        async def get_room(self, room_id: int):
            return room

    monkeypatch.setattr(handlers, "service", SimpleNamespace(store=_Store()))
    monkeypatch.setattr(
        handlers,
        "invite",
        SimpleNamespace(send=lambda text: finished.append(text), finish=fake_finish),
    )
    monkeypatch.setattr(handlers, "event_parent_id", lambda event, bot=None: None)
    await handlers._reissue_open_prompt(
        cast("Bot", object()),
        cast("Event", SimpleNamespace()),
        "u1",
        room,
        in_group=False,
    )

    assert runtime.peek_confirm("u1") is pending
    assert pending.generation == 0
    assert finished == []
