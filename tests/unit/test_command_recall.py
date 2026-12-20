"""群内误触撤回前的高置信度参数校验。"""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from nonebot.adapters import Bot, Event

from fake import fake_group_message_event_v11
from nonebot.adapters.onebot.v11 import Message, MessageSegment

from nonebot_plugin_spg import handlers
from nonebot_plugin_spg.commands_spec import parse_message


def _parsed(text: str):
    parsed = parse_message(text, handlers.spec)
    assert parsed is not None
    return parsed


def test_invalid_dm_command_args_are_not_recalled():
    assert handlers._is_high_confidence_dm(_parsed("卫戍 报名")) is False
    assert handlers._is_high_confidence_dm(_parsed("卫戍 报名 abc")) is False
    assert handlers._is_high_confidence_dm(_parsed("卫戍 报名 ²")) is False
    assert handlers._is_high_confidence_dm(_parsed("卫戍 报名 abcd")) is True
    assert handlers._is_high_confidence_dm(_parsed("卫戍 匹配 xx")) is False
    assert handlers._is_high_confidence_dm(_parsed("卫戍 匹配 n1")) is True
    assert handlers._is_high_confidence_dm(_parsed("卫戍 上报 1234 房主失联")) is True
    assert handlers._is_high_confidence_dm(_parsed("卫戍 上报 1234 xx")) is False
    assert handlers._is_high_confidence_dm(_parsed("卫戍 状态")) is True
    assert handlers._is_high_confidence_dm(_parsed("卫戍 状态 x")) is False


def test_image_or_reply_message_is_not_recalled():
    bot = cast(
        "Bot",
        SimpleNamespace(adapter=SimpleNamespace(get_name=lambda: "OneBot V11")),
    )
    text_event = fake_group_message_event_v11(message=Message("卫戍 报名 abcd"))
    assert handlers._is_plain_text_event(text_event, bot) is True

    image_event = fake_group_message_event_v11(
        message=Message(
            [
                MessageSegment.text("卫戍 报名 abcd"),
                MessageSegment.image("https://example.com/x.png"),
            ]
        )
    )
    assert handlers._is_plain_text_event(image_event, bot) is False

    quoted_event = cast("Event", SimpleNamespace(reply=object()))
    assert handlers._is_plain_text_event(quoted_event, bot) is False
