from __future__ import annotations

from datetime import datetime, timezone

import pytest

from nonebot_plugin_spg.model import Room, Difficulty, RoomStatus
from nonebot_plugin_spg.invite import parse_invite

SAMPLE = "[f46hhhd4hde3lf]一只沙貂邀请你加入卫戍协议:规程【险境模拟】"


def test_parse_sample_with_suffix():
    invite = parse_invite(f"{SAMPLE} 2 晚上八点")
    assert invite is not None
    assert invite.code == "f46hhhd4hde3lf"
    assert invite.host_name == "一只沙貂"
    assert invite.difficulty_text == "险境模拟"
    assert invite.seats == 2
    assert invite.note == "晚上八点"
    # 原文要完整保留，供成团后原样转发。
    assert invite.invite_text == SAMPLE


def test_parse_without_suffix_leaves_seats_empty():
    invite = parse_invite(SAMPLE)
    assert invite is not None
    assert invite.code == "f46hhhd4hde3lf"
    assert invite.seats is None
    assert invite.note is None
    assert invite.invite_text == SAMPLE


def test_parse_tolerates_spaces_and_fullwidth_colon():
    text = "[abcdefgh1234]阿米娅  邀请你加入卫戍协议 ： 规程 【 绝境模拟 】  3"
    invite = parse_invite(text)
    assert invite is not None
    assert invite.host_name == "阿米娅"
    assert invite.difficulty_text == "绝境模拟"
    assert invite.seats == 3


@pytest.mark.parametrize("seats", [0, 1, 2, 3])
def test_parse_accepts_every_valid_seat_count(seats):
    invite = parse_invite(f"{SAMPLE} {seats}")
    assert invite is not None
    assert invite.seats == seats
    assert invite.note is None


def test_invalid_seat_count_is_not_guessed():
    invite = parse_invite(f"{SAMPLE} 4")
    assert invite is not None
    assert invite.seats is None


def test_note_without_separator():
    invite = parse_invite(f"{SAMPLE}2晚上八点")
    assert invite is not None
    assert invite.seats == 2
    assert invite.note == "晚上八点"


def test_fullwidth_digits():
    invite = parse_invite(f"{SAMPLE} ２ 备注")
    assert invite is not None
    assert invite.seats == 2
    assert invite.note == "备注"


def test_note_keeps_inner_spaces():
    invite = parse_invite(f"{SAMPLE} 2 晚上 八点")
    assert invite is not None
    assert invite.note == "晚上 八点"


@pytest.mark.parametrize(
    "text",
    [
        "",
        "   ",
        "一只沙貂邀请你加入卫戍协议:规程【险境模拟】",
        # 房号太短
        "[abc]一只沙貂邀请你加入卫戍协议:规程【险境模拟】",
        # 房号含非法字符
        "[f46-hh]一只沙貂邀请你加入卫戍协议:规程【险境模拟】",
        # 难度不是四个汉字
        "[f46hhhd4hde3lf]一只沙貂邀请你加入卫戍协议:规程【险境】",
        # 锚点不对
        "[f46hhhd4hde3lf]一只沙貂邀请你加入其他协议:规程【险境模拟】",
        # 不是整条消息
        "看这个 [f46hhhd4hde3lf]一只沙貂邀请你加入卫戍协议:规程【险境模拟】",
        # 超长
        "[f46hhhd4hde3lf]" + "名" * 400,
    ],
)
def test_not_an_invite(text):
    assert parse_invite(text) is None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("险境模拟", Difficulty.RISK),
        ("绝境模拟", Difficulty.DESPERATE),
        ("终极模拟", Difficulty.ULTIMATE),
        ("险境", Difficulty.RISK),
        ("risk", Difficulty.RISK),
        ("未知难度", Difficulty.STANDARD),
        (None, Difficulty.STANDARD),
    ],
)
def test_difficulty_from_display(raw, expected):
    assert Difficulty.from_display(raw) is expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("n1", Difficulty.ENTRY),
        ("n2", Difficulty.STANDARD),
        ("n3", Difficulty.RISK),
        ("n4", Difficulty.DESPERATE),
        ("n5", Difficulty.ULTIMATE),
        ("N5", Difficulty.ULTIMATE),
    ],
)
def test_difficulty_short_aliases(raw, expected):
    assert Difficulty.parse(raw) is expected


def test_room_display_prefers_invite_text():
    now = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)
    room = Room(
        id=1,
        code="f46hhhd4hde3lf",
        difficulty=Difficulty.RISK,
        seats=2,
        filled=0,
        host_uid="10001",
        status=RoomStatus.OPEN,
        created_at=now,
        expires_at=now,
    )
    assert room.difficulty_display == "险境"
    room.difficulty_text = "险境模拟"
    assert room.difficulty_display == "险境模拟"
