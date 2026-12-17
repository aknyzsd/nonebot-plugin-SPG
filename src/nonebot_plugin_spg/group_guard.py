"""群内行为：撤回、提示、管理员公告。

原则：群里能看见的只有「这不是命令」的静默、管理员公告和帮助；
房号、QQ、谁在玩什么，一律不出现在群消息里。
"""

from __future__ import annotations

from nonebot import logger
from nonebot.adapters import Bot, Event
from nonebot_plugin_alconna import (
    Target,
    UniMessage,
    SupportAdapter,
    get_target,
    message_recall,
)

from .config import plugin_config
from .runtime import mask, spec
from .commands_spec import ActionSpec


async def recall_message(bot: Bot, event: Event) -> bool:
    """尽力撤回触发消息；不支持的平台或失败就放弃，绝不打扰用户。"""
    message_id = get_message_id_safe(event)
    try:
        await message_recall(event=event, bot=bot)
        return True
    except Exception as error:
        logger.debug(f"spg: 撤回失败 {mask(message_id or '')}: {error!r}")
        return False


def get_message_id_safe(event: Event) -> str | None:
    try:
        message_id = getattr(event, "message_id", None)
        return str(message_id) if message_id is not None else None
    except Exception:  # pragma: no cover - 防御式
        return None


async def send_private(
    bot: Bot, user_id: str | int, text: str, *, parent_id: str | None = None
) -> bool:
    """跨平台私聊发送：用户 id 保持字符串，不做 OneBot 式 int 化。

    ``parent_id``：目标用户来自群/频道上下文时传入其父会话 id，
    OneBot 系会据此走临时会话路由（对方不是好友也能送达）。
    """
    target = Target.user(str(user_id))
    if parent_id:
        target.parent_id = str(parent_id)
    try:
        await UniMessage(text).send(target, bot=bot)
        return True
    except Exception as error:
        logger.debug(f"spg: 私聊失败 {mask(str(user_id))}: {error!r}")
        return False


def event_parent_id(event: Event, bot: Bot | None = None) -> str | None:
    """群聊事件返回私聊发送所需的父会话 id，私聊/未知返回 ``None``。

    OneBot 临时会话用群号（``Target.id``）；DoDo 私聊接口需要
    island_source_id（alconna 放在 ``Target.parent_id``）。
    """
    try:
        target = get_target(event, bot)
    except Exception:
        return None
    if target.private:
        return None
    if target.adapter == SupportAdapter.dodo:
        return target.parent_id or None
    return target.id


def session_scope(event: Event, bot: Bot | None = None) -> tuple[bool, str]:
    """返回 ``(是否群聊, 群会话键)``。

    用 alconna 的 ``get_target`` 做跨平台判定；未知适配器回退到
    ``group_id`` 属性探测（OneBot 系依旧可用）。NTChat 的 exporter 不会把
    私聊 target 标记成 ``private``，按 ``room_wxid`` 归一化：
    有 ``room_wxid`` 是群聊（会话键为它），没有则是私聊。
    私聊的会话键为空串。
    """
    try:
        target = get_target(event, bot)
    except Exception:
        target = None
    if target is not None:
        if target.adapter == SupportAdapter.ntchat:
            room = str(getattr(event, "room_wxid", "") or "")
            return (bool(room), room)
        return (not target.private, "" if target.private else target.id)
    gid = getattr(event, "group_id", None)
    return (gid is not None, str(gid) if gid is not None else "")


async def handle_misplaced(bot: Bot, event: Event, action: ActionSpec) -> None:
    """私聊命令在群里被触发：撤回 + 私聊引导，群里不留可用信息。"""
    user_id = event.get_user_id()
    recalled = False
    if plugin_config.spg_recall:
        recalled = await recall_message(bot, event)

    hint = (
        "找卫戍协议队友请私聊我，群里不显示房号和联系方式。\n"
        f"私聊发送「{spec.roots[0]} 帮助」查看用法。"
    )
    sent = await send_private(bot, user_id, hint, parent_id=event_parent_id(event, bot))
    if not recalled and not sent:
        # 两件事都没成，才在群里留一句自删提示，且不含任何房号。
        logger.debug("spg: 撤回与私聊均失败，放弃群内提示")


async def is_group_admin(bot: Bot, event: Event) -> bool:
    """仅 OneBot V11 群事件可判定管理员。

    全局 superusers 是 OneBot QQ 号名单，不能套到其他适配器的同名 id 上；
    ``get_group_member_info`` 也是 OneBot V11 接口。
    """
    try:
        is_onebot11 = get_target(event, bot).adapter == SupportAdapter.onebot11
    except Exception:
        return False
    if not is_onebot11:
        return False
    user_id = str(event.get_user_id())
    superusers = {str(user) for user in getattr(bot.config, "superusers", set())}
    if user_id in superusers:
        return True
    group_id = getattr(event, "group_id", None)
    if group_id is None:
        return False
    try:
        info = await bot.call_api(
            "get_group_member_info", group_id=int(group_id), user_id=int(user_id)
        )
    except Exception:
        return False
    return info.get("role") in ("admin", "owner")


def board_text(open_count: int) -> str:
    """管理员公告：只有聚合数字。"""
    return (
        "要找卫戍协议队友？私聊我发送"
        f"「{spec.roots[0]} 帮助」。\n"
        f"当前有 {open_count} 个房间有空位可加入。"
    )


__all__ = [
    "board_text",
    "event_parent_id",
    "get_message_id_safe",
    "handle_misplaced",
    "is_group_admin",
    "recall_message",
    "send_private",
    "session_scope",
]
