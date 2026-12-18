"""跨平台私聊目的地与会话作用域。"""

from __future__ import annotations

import time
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


def test_dodo_private_event_keeps_island_parent(monkeypatch):
    _target(
        monkeypatch,
        Target(
            "user-id",
            "island-id",
            channel=True,
            private=True,
            adapter=SupportAdapter.dodo,
        ),
    )
    assert (
        group_guard.event_parent_id(fake_group_message_event_v11(), None) == "island-id"
    )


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
    assert group_guard.session_scope(event, None) == (True, "ntchat:room-wxid")


def test_session_scope_namespaces_same_group_id(monkeypatch):
    event = cast("Event", SimpleNamespace())
    _target(monkeypatch, Target("room-1", adapter=SupportAdapter.onebot11))
    onebot = group_guard.session_scope(event, None)
    _target(monkeypatch, Target("room-1", adapter=SupportAdapter.dodo))
    dodo = group_guard.session_scope(event, None)

    assert onebot == (True, "OneBot V11:room-1")
    assert dodo == (True, "DoDo:room-1")
    assert onebot != dodo


def test_group_whitelist_entries_are_namespaced():
    assert group_guard.group_whitelist_entry(87654321) == "OneBot V11:87654321"
    assert group_guard.group_whitelist_entry("87654321") == "OneBot V11:87654321"
    assert group_guard.group_whitelist_entry("0087654321") == "OneBot V11:87654321"
    assert group_guard.group_whitelist_entry("ntchat:room-wxid") == "ntchat:room-wxid"


async def test_superuser_only_trusted_on_onebot11(monkeypatch):
    """其他适配器上碰巧相同数字 id 的用户不能借用 OneBot 超管身份。"""
    calls: list[object] = []

    async def fake_call_api(*args, **kwargs):
        calls.append((args, kwargs))
        return {"role": "admin"}

    config = SimpleNamespace(superusers={"12345"})
    bot = cast("Bot", SimpleNamespace(config=config, call_api=fake_call_api))
    event = cast("Event", SimpleNamespace(get_user_id=lambda: "12345", group_id=None))

    _target(monkeypatch, Target("12345", adapter=SupportAdapter.dodo))
    assert await group_guard.is_group_admin(bot, event) is False

    _target(monkeypatch, Target("12345", adapter=SupportAdapter.onebot11))
    assert await group_guard.is_group_admin(bot, event) is True
    assert calls == []


async def test_recall_requires_admin_and_recent_message(monkeypatch):
    called: list[object] = []

    async def fake_recall(**kwargs):
        called.append(kwargs)

    async def fake_call_api(*args, **kwargs):
        return {"role": "admin"}

    bot = cast(
        "Bot",
        SimpleNamespace(
            self_id="99999",
            adapter=SimpleNamespace(get_name=lambda: "OneBot V11"),
            call_api=fake_call_api,
        ),
    )
    monkeypatch.setattr(group_guard, "message_recall", fake_recall)

    recent = fake_group_message_event_v11(time=int(time.time()))
    assert await group_guard.recall_message(bot, recent) is True
    assert len(called) == 1

    old = fake_group_message_event_v11(time=1000000)
    assert await group_guard.recall_message(bot, old) is False
    assert len(called) == 1


def test_user_identity_includes_adapter_namespace(monkeypatch):
    event = cast("Event", SimpleNamespace(get_user_id=lambda: "12345"))
    _target(monkeypatch, Target("group", adapter=SupportAdapter.onebot11))
    onebot = group_guard.user_identity(event, None)
    _target(monkeypatch, Target("group", adapter=SupportAdapter.dodo))
    dodo = group_guard.user_identity(event, None)

    assert onebot == "OneBot V11|12345"
    assert dodo == "DoDo|12345"
    assert group_guard.raw_user_id(onebot) == "12345"


async def test_send_private_rejects_namespace_mismatch(monkeypatch):
    called: list[object] = []

    async def fake_send(self, target=None, bot=None, **kwargs):
        called.append(target)

    monkeypatch.setattr(group_guard.UniMessage, "send", fake_send)
    bot = cast(
        "Bot",
        SimpleNamespace(adapter=SimpleNamespace(get_name=lambda: "DoDo")),
    )
    assert await group_guard.send_private(bot, "OneBot V11|123", "hi") is False
    assert called == []


async def test_qq_guild_dm_keeps_channel_and_parent_scope(monkeypatch):
    captured: dict[str, object] = {}

    async def fake_send(self, target=None, bot=None, **kwargs):
        captured["target"] = target

    monkeypatch.setattr(group_guard.UniMessage, "send", fake_send)
    bot = cast(
        "Bot",
        SimpleNamespace(adapter=SimpleNamespace(get_name=lambda: "QQ")),
    )
    assert (
        await group_guard.send_private(bot, "QQ|openid", "hi", parent_id="guild-id")
        is True
    )
    target = captured["target"]
    assert isinstance(target, Target)
    assert target.channel is True
    assert target.private is True
    assert target.parent_id == "guild-id"


def test_qq_parent_scope_only_for_guild_dm(monkeypatch):
    event = cast("Event", SimpleNamespace())
    _target(monkeypatch, Target("group-openid", adapter=SupportAdapter.qq))
    assert group_guard.event_parent_id(event, None) is None
    _target(
        monkeypatch,
        Target(
            "user-openid",
            "guild-id",
            channel=True,
            private=True,
            adapter=SupportAdapter.qq,
        ),
    )
    assert group_guard.event_parent_id(event, None) == "guild-id"
