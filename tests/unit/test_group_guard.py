"""跨平台私聊目的地与会话作用域。"""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

from fake import fake_group_message_event_v11
from nonebot_plugin_alconna import Target, SupportAdapter

from nonebot_plugin_spg import group_guard

if TYPE_CHECKING:
    from nonebot.adapters import Bot, Event


def _target(monkeypatch, target: Target) -> None:
    monkeypatch.setattr(group_guard, "get_target", lambda event, bot=None: target)


def test_dodo_channel_uses_island_id(monkeypatch):
    _target(
        monkeypatch,
        Target("channel-id", "island-id", channel=True, adapter=SupportAdapter.dodo),
    )
    assert (
        group_guard.event_parent_id(fake_group_message_event_v11(), None) == "island-id"
    )


def test_onebot_group_keeps_group_id(monkeypatch):
    _target(monkeypatch, Target("87654321", adapter=SupportAdapter.onebot11))
    assert (
        group_guard.event_parent_id(fake_group_message_event_v11(), None) == "87654321"
    )


def test_private_target_has_no_parent(monkeypatch):
    _target(monkeypatch, Target("user-id", private=True, adapter=SupportAdapter.dodo))
    assert group_guard.event_parent_id(fake_group_message_event_v11(), None) is None


async def test_send_private_passes_parent_to_target(monkeypatch):
    captured: dict[str, object] = {}

    async def fake_send(self, target=None, bot=None, **kwargs):
        captured["target"] = target

    monkeypatch.setattr(group_guard.UniMessage, "send", fake_send)
    bot = cast("Bot", object())
    sent = await group_guard.send_private(bot, "user-id", "hi", parent_id="island-id")
    assert sent is True
    target = captured["target"]
    assert isinstance(target, Target)
    assert target.id == "user-id"
    assert target.private is True
    assert target.parent_id == "island-id"


def test_ntchat_private_event_is_private(monkeypatch):
    """alconna 的 NTChat target 永远 private=False，私聊要按 room_wxid 判定。"""
    _target(monkeypatch, Target("wx-user", "", adapter=SupportAdapter.ntchat))
    event = cast("Event", SimpleNamespace(room_wxid=""))
    assert group_guard.session_scope(event, None) == (False, "")


def test_ntchat_group_event_uses_room_id(monkeypatch):
    _target(
        monkeypatch,
        Target("wx-user", "room-wxid", adapter=SupportAdapter.ntchat),
    )
    event = cast("Event", SimpleNamespace(room_wxid="room-wxid"))
    assert group_guard.session_scope(event, None) == (True, "room-wxid")
