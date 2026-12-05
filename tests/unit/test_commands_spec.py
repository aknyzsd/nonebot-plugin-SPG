from __future__ import annotations

from typing import Any, cast

import pytest

from nonebot_plugin_spg.commands_spec import (
    DEFAULT_ROOTS,
    build_spec,
    parse_message,
)


@pytest.fixture
def spec():
    return build_spec(DEFAULT_ROOTS)


def test_parse_basic(spec):
    parsed = parse_message("卫戍 报名 123456", spec)
    assert parsed is not None
    assert parsed.action == "join"
    assert parsed.args == ("123456",)


def test_parse_alias_and_case(spec):
    parsed = parse_message("SPG JOIN 123456", spec)
    assert parsed is not None
    assert parsed.action == "join"


def test_parse_english_root(spec):
    parsed = parse_message("spg join 1234", spec)
    assert parsed is not None
    assert parsed.action == "join"


@pytest.mark.parametrize(
    "text",
    [
        "有人打卫戍协议吗",
        "这套卫戍协议阵容怎么搭",
        "卫戍",
        "卫戍协议",
        # 第二个词必须完全等于命令词
        "卫戍 开房记录",
        # 开房命令已移除，开房只接受粘贴邀请文案
        "卫戍 开房 123456 2 险境",
        # 命令词前缀不算命中
        "卫戍 开房了 123456",
        # 带链接一律不处理
        "卫戍 开房 https://example.com/?room=ABCD",
        "spg join http://x",
        # 多行 / 转发内容
        "卫戍 开房\n123456 2",
        # 游戏邀请文案不是命令（由 invite 匹配器单独处理）
        "[f46hhhd4hde3lf]一只沙貂邀请你加入卫戍协议:规程【险境模拟】 2",
        # 超长
        "卫戍 开房 " + "1" * 300,
        # 空白
        "   ",
        "",
    ],
)
def test_not_a_command(spec, text):
    assert parse_message(text, spec) is None


def test_quoted_reply_is_ignored(spec):
    assert parse_message("[回复] 卫戍 报名 123456", spec) is None


def test_parse_match_action(spec):
    parsed = parse_message("卫戍 匹配 险境", spec)
    assert parsed is not None
    assert parsed.action == "match"
    assert parsed.args == ("险境",)


def test_queue_actions_are_removed(spec):
    for action_id in ("queue", "unqueue", "submit"):
        assert action_id not in spec.actions
    assert parse_message("卫戍 排队", spec) is None


def test_bind_actions_are_available(spec):
    parsed = parse_message("卫戍 绑定", spec)
    assert parsed is not None
    assert parsed.action == "bind"
    parsed = parse_message("SPG UNBIND", spec)
    assert parsed is not None
    assert parsed.action == "unbind"


async def test_help_guides_open_and_match():
    from nonebot_plugin_spg.handlers import _help

    text = await _help(
        cast(Any, None), "10001", cast(Any, None), cast(Any, None), False, ""
    )
    assert "创建房间" in text
    assert "n1–n5" in text


def test_open_command_is_removed(spec):
    assert "open" not in spec.actions
    assert parse_message("卫戍 开房 123456 2 险境", spec) is None


def test_custom_words_replace_defaults():
    spec = build_spec(["组队"], {"join": {"words": ["加入"]}})
    parsed = parse_message("组队 加入 123456", spec)
    assert parsed is not None
    assert parsed.action == "join"
    # 默认词已被替换
    assert parse_message("组队 报名 123456", spec) is None
    # 默认根词不再生效
    assert parse_message("卫戍 加入 123456", spec) is None


def test_conflicting_words_rejected():
    with pytest.raises(ValueError, match="命令词冲突"):
        build_spec(DEFAULT_ROOTS, {"join": {"words": ["状态"]}})


def test_unknown_action_rejected():
    with pytest.raises(ValueError, match="未知命令动作"):
        build_spec(DEFAULT_ROOTS, {"nope": {"words": ["nope"]}})


def test_invalid_word_rejected():
    with pytest.raises(ValueError, match="空白"):
        build_spec(DEFAULT_ROOTS, {"join": {"words": ["报 名"]}})


def test_invalid_scope_rejected():
    with pytest.raises(ValueError, match="非法作用域"):
        build_spec(DEFAULT_ROOTS, {"join": {"words": ["报名"], "scope": "everywhere"}})


def test_empty_roots_rejected():
    with pytest.raises(ValueError, match="根命令"):
        build_spec([])
