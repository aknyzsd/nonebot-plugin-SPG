"""群内行为：撤回、提示、管理员公告。

原则：群里能看见的只有「这不是命令」的静默、管理员公告和帮助；
房号、QQ、谁在玩什么，一律不出现在群消息里。
"""

from __future__ import annotations

from nonebot import logger
from nonebot.adapters import Bot, Event

from .config import plugin_config
from .runtime import mask, spec
from .commands_spec import ActionSpec


async def recall_message(bot: Bot, event: Event) -> bool:
    """尽力撤回触发消息；失败就放弃，绝不打扰用户。"""
    message_id = getattr(event, "message_id", None)
    if message_id is None:
        return False
    try:
        await bot.delete_msg(message_id=message_id)
        return True
    except Exception as error:
        logger.debug(f"spg: 撤回失败 {mask(str(message_id))}: {error!r}")
        return False


async def send_private(bot: Bot, user_id: int, text: str) -> bool:
    try:
        await bot.call_api("send_private_msg", user_id=user_id, message=text)
        return True
    except Exception as error:
        logger.debug(f"spg: 私聊失败 {mask(str(user_id))}: {error!r}")
        return False


async def handle_misplaced(bot: Bot, event: Event, action: ActionSpec) -> None:
    """私聊命令在群里被触发：撤回 + 私聊引导，群里不留可用信息。"""
    user_id = int(event.get_user_id())
    recalled = False
    if plugin_config.spg_recall:
        recalled = await recall_message(bot, event)

    hint = (
        "找卫戍协议队友请私聊我，群里不显示房号和联系方式。\n"
        f"私聊发送「{spec.roots[0]} 帮助」查看用法。"
    )
    sent = await send_private(bot, user_id, hint)
    if not recalled and not sent:
        # 两件事都没成，才在群里留一句自删提示，且不含任何房号。
        logger.debug("spg: 撤回与私聊均失败，放弃群内提示")


async def is_group_admin(bot: Bot, event: Event) -> bool:
    user_id = int(event.get_user_id())
    superusers = getattr(bot.config, "superusers", set())
    if str(user_id) in superusers or user_id in superusers:
        return True
    group_id = getattr(event, "group_id", None)
    if group_id is None:
        return False
    try:
        info = await bot.call_api(
            "get_group_member_info", group_id=int(group_id), user_id=user_id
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
    "handle_misplaced",
    "is_group_admin",
    "recall_message",
    "send_private",
]
