"""群内贴邀请后私聊确认提示的交接：提示发不出去要回滚待确认房。"""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING, cast
from datetime import datetime, timezone

if TYPE_CHECKING:
    from nonebot.adapters import Bot, Event

from nonebot_plugin_spg import handlers
from nonebot_plugin_spg.model import Room, Difficulty, RoomStatus

INVITE_TEXT = "[f46hhhd4hde3lf]一只沙貂邀请你加入卫戍协议:规程【险境模拟】 2"


class _FakeStore:
    async def find_active_by_code(self, code: str):
        return None


class _FakeService:
    def __init__(self, room: Room) -> None:
        self.store = _FakeStore()
        self.room = room
        self.closed: list[tuple[str, int]] = []

    async def create_pending(self, uid: str, code: str, seats: int, difficulty, **kw):
        return self.room

    async def close(self, uid: str, room_id: int, *, force: bool = False):
        self.closed.append((uid, room_id))
        return self.room


async def test_invite_group_prompt_failure_rolls_back_pending(monkeypatch):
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
    fake_service = _FakeService(room)
    monkeypatch.setattr(handlers, "service", fake_service)
    monkeypatch.setattr(handlers.plugin_config, "spg_lianji_open", True)

    finished: list[str] = []
    remembered: list[tuple[str, str, int]] = []
    cleared: list[str] = []
    private_calls: list[dict[str, object]] = []

    async def fake_finish(text: str) -> None:
        finished.append(text)

    async def fake_send_private(
        bot, user_id: str, text: str, *, parent_id: str | None = None
    ) -> bool:
        private_calls.append({"uid": user_id, "text": text, "parent_id": parent_id})
        return False

    monkeypatch.setattr(
        handlers,
        "invite",
        SimpleNamespace(finish=fake_finish),
    )
    monkeypatch.setattr(handlers, "session_scope", lambda ev, bot=None: (True, "g1"))
    monkeypatch.setattr(handlers, "event_parent_id", lambda ev, bot=None: "g1")
    monkeypatch.setattr(handlers, "send_private", fake_send_private)
    monkeypatch.setattr(
        handlers,
        "remember_confirm",
        lambda uid, action, room_id: remembered.append((uid, action, room_id)),
    )
    monkeypatch.setattr(handlers, "clear_confirm", lambda uid: cleared.append(uid))

    event = cast(
        "Event",
        SimpleNamespace(
            get_plaintext=lambda: INVITE_TEXT,
            get_user_id=lambda: "10001",
        ),
    )
    await handlers._handle_invite(cast("Bot", object()), event)

    assert remembered == [("10001", "open", 7)]
    assert len(private_calls) == 1
    assert private_calls[0]["parent_id"] == "g1"
    assert fake_service.closed == [("10001", 7)]
    assert cleared == ["10001"]
    assert len(finished) == 1
    assert "已取消" in finished[0]
