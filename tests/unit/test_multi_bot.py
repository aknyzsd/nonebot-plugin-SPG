"""多 bot 环境去重：同一群消息只响应一次，bot 消息不回声，群白名单生效。"""

from __future__ import annotations

import pytest

from nonebot_plugin_spg import handlers, runtime
from fake import fake_group_message_event_v11, fake_private_message_event_v11


class FakeBot:
    self_id = "99999"


@pytest.fixture
def bot():
    return FakeBot()


def _group_event(**field):
    return fake_group_message_event_v11(**field)


def test_same_event_object_passes_repeatedly():
    """同一条事件依次经过多个响应器时不能被自己挡掉（owner 重入）。"""
    event = _group_event(message_id=43, self_id=1)
    assert runtime.claim_message(event) is True
    assert runtime.claim_message(event) is True
    assert runtime.claim_message(event) is True


def test_duplicate_delivery_blocked():
    """其他账号重复投递的同一条消息只由先到的账号处理。"""
    first = _group_event(message_id=44, self_id=1)
    second = _group_event(message_id=44, self_id=2)
    assert runtime.claim_message(first) is True
    assert runtime.claim_message(second) is False
    # owner 账号的后续响应器仍要放行
    assert runtime.claim_message(first) is True


def test_owner_repeat_of_same_text_passes():
    """同一账号之后重发相同文本：不影响正常响应。"""
    first = _group_event(user_id=100, message_id=50, self_id=1)
    again = _group_event(user_id=100, message_id=51, self_id=1)
    other = _group_event(user_id=100, message_id=52, self_id=2)
    assert runtime.claim_message(first) is True
    assert runtime.claim_message(again) is True
    assert runtime.claim_message(other) is False


def test_signature_ignores_whitespace():
    """正文只差空白宽度视为同一条消息（对齐 Pallas 归一化）。"""
    first = _group_event(user_id=100, message_id=60, self_id=1, raw_message="a b  c")
    second = _group_event(user_id=100, message_id=61, self_id=2, raw_message="a b c")
    assert runtime.claim_message(first) is True
    assert runtime.claim_message(second) is False


def test_different_user_same_text_both_pass():
    first = _group_event(user_id=100, message_id=70, self_id=1)
    second = _group_event(user_id=200, message_id=71, self_id=2)
    assert runtime.claim_message(first) is True
    assert runtime.claim_message(second) is True


def test_private_message_not_deduped():
    event = fake_private_message_event_v11()
    assert runtime.claim_message(event) is True
    assert runtime.claim_message(event) is True


@pytest.mark.asyncio
async def test_scope_skips_bot_senders(monkeypatch, bot):
    event = _group_event(user_id=88888)
    monkeypatch.setattr(handlers.nonebot, "get_bots", lambda: {"88888": bot})
    assert await handlers._scope(bot, event) is False


@pytest.mark.asyncio
async def test_scope_allows_human_senders(monkeypatch, bot):
    event = _group_event(user_id=12345678)
    monkeypatch.setattr(handlers.nonebot, "get_bots", lambda: {"88888": bot})
    assert await handlers._scope(bot, event) is True


@pytest.mark.asyncio
async def test_scope_dedupes_same_group_message(monkeypatch, bot):
    monkeypatch.setattr(handlers.nonebot, "get_bots", lambda: {"88888": bot})
    first = _group_event(message_id=777, self_id=1)
    second = _group_event(message_id=777, self_id=2)
    assert await handlers._scope(bot, first) is True
    assert await handlers._scope(bot, second) is False


@pytest.mark.asyncio
async def test_scope_group_whitelist(monkeypatch, bot):
    monkeypatch.setattr(handlers.nonebot, "get_bots", lambda: {"88888": bot})
    monkeypatch.setattr(handlers.plugin_config, "spg_groups", [87654321])
    inside = _group_event(group_id=87654321, message_id=1001)
    outside = _group_event(group_id=111, message_id=1002)
    assert await handlers._scope(bot, inside) is True
    assert await handlers._scope(bot, outside) is False


@pytest.mark.asyncio
async def test_scope_empty_whitelist_allows_all(monkeypatch, bot):
    monkeypatch.setattr(handlers.nonebot, "get_bots", lambda: {"88888": bot})
    monkeypatch.setattr(handlers.plugin_config, "spg_groups", [])
    event = _group_event(group_id=111, message_id=1003)
    assert await handlers._scope(bot, event) is True
