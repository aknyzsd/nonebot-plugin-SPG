"""邀请文案解析：把游戏里复制出来的邀请文本变成开房参数。

实测格式（名字与码会变）::

    [f46hhhd4hde3lf]一只沙貂邀请你加入卫戍协议:规程【险境模拟】

用户在这条文案后补上「空位（0-3）」和可选备注，就构成一次开房请求::

    [f46hhhd4hde3lf]一只沙貂邀请你加入卫戍协议:规程【险境模拟】 2 晚上八点

``Invite.invite_text`` 保留前半段的原文（不含用户补的空位/备注），
成团时原样转发给队友，方便直接复制回游戏。

这里只做**整条消息**匹配：锚点不对就返回 ``None``，调用方必须完全静默。
不做「包含关键词」或模糊匹配，避免把群里随手转发的文案当成命令。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

MAX_INVITE_LEN = 300

_FULLWIDTH_DIGITS = str.maketrans("０１２３４５６７８９", "0123456789")

_PATTERN = re.compile(
    r"^(?P<invite>"
    r"\[(?P<code>[0-9A-Za-z]{4,32})\]"
    r"(?P<host>[^\[\]]{1,40}?)"
    r"邀请你加入卫戍协议\s*[:：]\s*规程\s*"
    r"【\s*(?P<difficulty>[\u4e00-\u9fff]{4})\s*】"
    r")"
    r"(?P<rest>.*)$",
    re.DOTALL,
)

# 空位后面可以跟空格再跟备注，也可以直接接中文备注；纯数字串（如 23）不猜。
_SUFFIX = re.compile(r"^(?P<seats>[0-3])(?:\s+|(?=[^0-9A-Za-z\s])|$)(?P<note>.*)$")


@dataclass(frozen=True, slots=True)
class Invite:
    """一条邀请文案解析结果。``seats`` 为 ``None`` 表示用户还没补空位。"""

    code: str
    host_name: str
    difficulty_text: str
    seats: int | None = None
    note: str | None = None
    # 游戏生成的原文，单独保存以便成团时原样转发。
    invite_text: str = ""


def parse_invite(text: str) -> Invite | None:
    """解析整条邀请文案；不是邀请文案时返回 ``None``。"""
    if not text:
        return None
    stripped = text.strip()
    if not stripped or len(stripped) > MAX_INVITE_LEN:
        return None

    match = _PATTERN.match(stripped)
    if match is None:
        return None

    host = match.group("host").strip()
    if not host:
        return None

    seats: int | None = None
    note: str | None = None
    rest = match.group("rest").strip().translate(_FULLWIDTH_DIGITS)
    if rest:
        suffix = _SUFFIX.match(rest)
        if suffix is not None:
            seats = int(suffix.group("seats"))
            note = suffix.group("note").strip() or None

    return Invite(
        code=match.group("code"),
        host_name=host,
        difficulty_text=match.group("difficulty"),
        seats=seats,
        note=note,
        invite_text=match.group("invite").strip(),
    )


__all__ = ["MAX_INVITE_LEN", "Invite", "parse_invite"]
