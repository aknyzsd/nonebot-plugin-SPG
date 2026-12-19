"""隐私：同意文案、名单渲染、数据删除。

联系方式的可见范围只有「同房成员」，且房间结束后由 ``jobs`` 物理删除。
"""

from __future__ import annotations

from .model import Room, Member
from .runtime import mask, spec
from .group_guard import identity_label

CONSENT_TEXT = (
    "首次使用需要确认：\n"
    "· 匹配成功时，你的平台账号标识（QQ 号、平台 openid 等）会发给同一房间的其他成员，"
    "用于互相添加好友；\n"
    "· 房号与联系方式只在私聊里出现，不会出现在群里；\n"
    "· 房间结束 24 小时后，联系方式会从记录中删除；\n"
    f"· 你可以随时发送「{spec.roots[0]} 删除我的数据」清空自己的报名记录。\n"
    "按提示回复确认词继续，回复其他内容放弃。"
)


def roster_text(room: Room, members: list[Member], host_name: str) -> str:
    """把一次匹配的结果渲染成私聊名单。"""
    lines = [
        f"房号 {room.code} · {room.difficulty_display} · "
        f"成员 {room.filled + 1}/{room.seats + 1}",
        f"房主：{host_name}（{identity_label(room.host_uid)}）",
    ]
    if members:
        lines.append(
            "队友："
            + "、".join(f"{m.display_name}（{identity_label(m.uid)}）" for m in members)
        )
    else:
        lines.append("队友：暂无")
    lines.append("进房后可直接加好友；请勿把房号转发到群里。")
    return "\n".join(lines)


def mask_value(value: str) -> str:
    return mask(value)


__all__ = ["CONSENT_TEXT", "mask_value", "roster_text"]
