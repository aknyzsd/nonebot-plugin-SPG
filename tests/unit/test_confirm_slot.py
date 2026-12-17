"""确认槽与房间绑定：规则匹配后槽位被替换时不能误确认新房间。"""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from nonebot.adapters import Bot, Event

from nonebot_plugin_spg import runtime, handlers


def test_take_confirm_if_ignores_other_room(monkeypatch):
    monkeypatch.setattr(runtime, "_pending", {})
    runtime.remember_confirm("u1", "open", 7)

    assert runtime.take_confirm_if("u1", "open", 8) is None
    assert runtime.peek_confirm("u1") is not None

    taken = runtime.take_confirm_if("u1", "open", 7)
    assert taken is not None
    assert taken.room_id == 7
    assert runtime.peek_confirm("u1") is None


async def test_confirm_handler_ignores_replaced_confirmation_slot(monkeypatch):
    monkeypatch.setattr(runtime, "_pending", {})
    runtime.remember_confirm("u1", "open", 7)
    monkeypatch.setattr(handlers, "session_scope", lambda event, bot=None: (False, ""))
    event = cast(
        "Event",
        SimpleNamespace(get_plaintext=lambda: "确认", get_user_id=lambda: "u1"),
    )
    state: dict = {}

    assert await handlers._is_confirm(cast("Bot", object()), event, state) is True
    assert runtime.peek_confirm("u1") is not None
    saved = state["spg_confirm"]
    assert getattr(saved, "room_id", None) == 7

    # 规则匹配之后，旧槽被新邀请的确认替换
    runtime.remember_confirm("u1", "open", 8)
    await handlers._handle_confirm(cast("Bot", object()), event, state)

    current = runtime.peek_confirm("u1")
    assert current is not None
    assert current.room_id == 8
