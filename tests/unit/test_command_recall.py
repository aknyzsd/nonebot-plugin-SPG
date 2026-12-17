"""群内误触撤回前的高置信度参数校验。"""

from __future__ import annotations

from nonebot_plugin_spg import handlers
from nonebot_plugin_spg.commands_spec import parse_message


def _parsed(text: str):
    parsed = parse_message(text, handlers.spec)
    assert parsed is not None
    return parsed


def test_invalid_dm_command_args_are_not_recalled():
    assert handlers._is_high_confidence_dm(_parsed("卫戍 报名")) is False
    assert handlers._is_high_confidence_dm(_parsed("卫戍 报名 abc")) is False
    assert handlers._is_high_confidence_dm(_parsed("卫戍 报名 abcd")) is True
    assert handlers._is_high_confidence_dm(_parsed("卫戍 匹配 xx")) is False
    assert handlers._is_high_confidence_dm(_parsed("卫戍 匹配 n1")) is True
    assert handlers._is_high_confidence_dm(_parsed("卫戍 上报 1234 房主失联")) is True
    assert handlers._is_high_confidence_dm(_parsed("卫戍 上报 1234 xx")) is False
    assert handlers._is_high_confidence_dm(_parsed("卫戍 状态")) is True
    assert handlers._is_high_confidence_dm(_parsed("卫戍 状态 x")) is False
