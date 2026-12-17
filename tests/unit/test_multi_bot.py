"""多 bot 环境去重：同一群消息只响应一次，bot 消息不回声，群白名单生效。"""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

import pytest

if TYPE_CHECKING:
    from nonebot.adapters import Bot, Event
from fake import fake_group_message_event_v11, fake_private_message_event_v11

from nonebot_plugin_spg import runtime, handlers


class FakeBot:
    def __init__(self, self_id: str = "99999") -> None:
        self.self_id = self_id
        self.adapter = SimpleNamespace(get_name=lambda: "OneBot V11")


@pytest.fixture
def bot():
    return FakeBot()


@pytest.fixture(autouse=True)
def _clear_claim_cache(monkeypatch):
    """隔离签名缓存，避免跨测试命中同一签名。"""
    monkeypatch.setattr(runtime, "_message_signature_cache", runtime.OrderedDict())


@pytest.fixture
def bots_registry(monkeypatch):
    """替换 nonebot.get_bots，测试结束自动还原。"""

    def _use(registry: dict):
        import nonebot

        monkeypatch.setattr(nonebot, "get_bots", lambda: registry)

    return _use


def _group_event(**field):
    return fake_group_message_event_v11(**field)


def test_same_event_object_passes_repeatedly():
    """同一条事件依次经过多个响应器时不能被自己挡掉（owner 重入）。"""
    event = _group_event(message_id=43)
    assert runtime.claim_message(event, "1") is True
    assert runtime.claim_message(event, "1") is True
    assert runtime.claim_message(event, "1") is True


def test_duplicate_delivery_blocked():
    """其他账号重复投递的同一条消息只由先到的账号处理。"""
    first = _group_event(message_id=44)
    second = _group_event(message_id=44)
    assert runtime.claim_message(first, "1") is True
    assert runtime.claim_message(second, "2") is False
    # owner 账号的后续响应器仍要放行
    assert runtime.claim_message(first, "1") is True


def test_owner_repeat_of_same_text_passes():
    """同一账号之后重发相同文本：不影响正常响应。"""
    first = _group_event(user_id=100, message_id=50)
    again = _group_event(user_id=100, message_id=51)
    other = _group_event(user_id=100, message_id=52)
    assert runtime.claim_message(first, "1") is True
    assert runtime.claim_message(again, "1") is True
    assert runtime.claim_message(other, "2") is False


def test_signature_ignores_whitespace():
    """正文只差空白宽度视为同一条消息（对齐 Pallas 归一化）。"""
    first = _group_event(user_id=100, message_id=60, raw_message="a b  c")
    second = _group_event(user_id=100, message_id=61, raw_message="a b c")
    assert runtime.claim_message(first, "1") is True
    assert runtime.claim_message(second, "2") is False


def test_different_user_same_text_both_pass():
    first = _group_event(user_id=100, message_id=70)
    second = _group_event(user_id=200, message_id=71)
    assert runtime.claim_message(first, "1") is True
    assert runtime.claim_message(second, "2") is True


def test_private_message_not_deduped():
    event = fake_private_message_event_v11()
    assert runtime.claim_message(event, "1") is True
    assert runtime.claim_message(event, "1") is True


def test_claim_expires_and_other_bot_takes_over(monkeypatch):
    """owner 超时未续期后，其他账号可接手。"""
    clock = {"now": 1000.0}
    monkeypatch.setattr(runtime, "_claim_now", lambda: clock["now"])
    event = _group_event(user_id=100, message_id=80)
    assert runtime.claim_message(event, "1") is True
    # TTL 窗口内其他账号仍被拒绝
    clock["now"] += 30
    assert runtime.claim_message(event, "2") is False
    # owner 掉线（不再续期），窗口过后其他账号接手
    clock["now"] += 61
    assert runtime.claim_message(event, "2") is True
    assert runtime.claim_message(event, "1") is False


def test_owner_reentry_refreshes_expiry(monkeypatch):
    """owner 持续活跃时不会过期。"""
    clock = {"now": 2000.0}
    monkeypatch.setattr(runtime, "_claim_now", lambda: clock["now"])
    event = _group_event(user_id=100, message_id=81)
    assert runtime.claim_message(event, "1") is True
    for _ in range(10):
        clock["now"] += 30
        assert runtime.claim_message(event, "1") is True
        assert runtime.claim_message(event, "2") is False


def test_rejected_attempt_does_not_refresh_lru_position():
    """被拒绝的尝试不刷新 LRU 位置：最旧的条目仍是最旧的。

    需要至少两个不同签名才有顺序可言：换 user_id 产生第二个签名。
    """
    first = _group_event(user_id=100, message_id=90)
    assert runtime.claim_message(first, "1") is True
    second = _group_event(user_id=200, message_id=91)
    assert runtime.claim_message(second, "1") is True
    rejected = _group_event(user_id=100, message_id=90)
    assert runtime.claim_message(rejected, "2") is False
    key = (
        str(first.group_id),
        first.get_user_id(),
        runtime._normalize_plaintext(first.get_plaintext()),
    )
    assert next(iter(runtime._message_signature_cache)) == key


@pytest.mark.asyncio
async def test_scope_skips_bot_senders(bot, bots_registry):
    event = _group_event(user_id=88888)
    bots_registry({"88888": bot})
    assert await handlers._scope(cast("Bot", bot), event) is False


@pytest.mark.asyncio
async def test_scope_allows_human_senders(bot, bots_registry):
    event = _group_event(user_id=12345678)
    bots_registry({"88888": bot})
    assert await handlers._scope(cast("Bot", bot), event) is True


@pytest.mark.asyncio
async def test_scope_dedupes_same_group_message(bots_registry):
    bot1 = FakeBot("111")
    bot2 = FakeBot("222")
    bots_registry({"111": bot1, "222": bot2})
    first = _group_event(message_id=777)
    second = _group_event(message_id=777)
    assert await handlers._scope(cast("Bot", bot1), first) is True
    assert await handlers._scope(cast("Bot", bot2), second) is False


@pytest.mark.asyncio
async def test_scope_group_whitelist(bot, bots_registry, monkeypatch):
    bots_registry({"88888": bot})
    monkeypatch.setattr(handlers.plugin_config, "spg_groups", [87654321])
    inside = _group_event(group_id=87654321, message_id=1001)
    outside = _group_event(group_id=111, message_id=1002)
    assert await handlers._scope(cast("Bot", bot), inside) is True
    assert await handlers._scope(cast("Bot", bot), outside) is False


@pytest.mark.asyncio
async def test_scope_empty_whitelist_allows_all(bot, bots_registry):
    bots_registry({"88888": bot})
    event = _group_event(group_id=111, message_id=1003)
    assert await handlers._scope(cast("Bot", bot), event) is True


@pytest.mark.asyncio
async def test_scope_whitelist_uses_session_scope_without_group_id(
    bot, bots_registry, monkeypatch
):
    """非 OneBot 群事件没有 group_id 时，白名单也按 session_scope 拦下。"""
    bots_registry({"88888": bot})
    monkeypatch.setattr(handlers.plugin_config, "spg_groups", [87654321])
    event = cast(
        "Event",
        SimpleNamespace(
            get_user_id=lambda: "12345678",
            get_plaintext=lambda: "卫戍 帮助",
        ),
    )

    monkeypatch.setattr(
        handlers, "session_scope", lambda ev, b=None: (True, "DoDo:channel-1")
    )
    assert await handlers._scope(cast("Bot", bot), event) is False

    monkeypatch.setattr(
        handlers, "session_scope", lambda ev, b=None: (True, "OneBot V11:87654321")
    )
    assert await handlers._scope(cast("Bot", bot), event) is True

    monkeypatch.setattr(handlers.plugin_config, "spg_groups", ["DoDo:channel-1"])
    monkeypatch.setattr(
        handlers, "session_scope", lambda ev, b=None: (True, "DoDo:channel-1")
    )
    assert await handlers._scope(cast("Bot", bot), event) is True


@pytest.mark.asyncio
async def test_scope_whitelist_keeps_private_events(bot, bots_registry, monkeypatch):
    bots_registry({"88888": bot})
    monkeypatch.setattr(handlers.plugin_config, "spg_groups", [87654321])
    event = cast(
        "Event",
        SimpleNamespace(
            get_user_id=lambda: "12345678",
            get_plaintext=lambda: "卫戍 帮助",
        ),
    )
    monkeypatch.setattr(handlers, "session_scope", lambda ev, b=None: (False, ""))
    assert await handlers._scope(cast("Bot", bot), event) is True


def test_spg_groups_accepts_numeric_and_string_ids():
    from nonebot_plugin_spg.config import Config

    config = Config(spg_groups=[87654321, "ntchat:room-wxid"])
    assert config.spg_groups == [87654321, "ntchat:room-wxid"]


@pytest.mark.asyncio
async def test_scope_dedupes_recognized_group_without_group_id(
    bots_registry, monkeypatch
):
    bot1 = FakeBot("111")
    bot2 = FakeBot("222")
    bots_registry({"111": bot1, "222": bot2})
    monkeypatch.setattr(
        handlers, "session_scope", lambda ev, b=None: (True, "ntchat:room-1")
    )
    first = cast(
        "Event",
        SimpleNamespace(
            get_user_id=lambda: "12345678",
            get_plaintext=lambda: "卫戍 帮助",
        ),
    )
    second = cast(
        "Event",
        SimpleNamespace(
            get_user_id=lambda: "12345678",
            get_plaintext=lambda: "卫戍 帮助",
        ),
    )

    assert await handlers._scope(cast("Bot", bot1), first) is True
    assert await handlers._scope(cast("Bot", bot2), second) is False
