"""群内行为：撤回、提示、管理员公告。

原则：群里能看见的只有「这不是命令」的静默、管理员公告和帮助；
房号、QQ、谁在玩什么，一律不出现在群消息里。
"""

from __future__ import annotations

import time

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


async def _can_recall(bot: Bot, event: Event) -> bool:
    """撤回策略：仅 OneBot V11 群消息，bot 是管理员，且消息未超过 2 分钟。"""
    if not plugin_config.spg_recall:
        return False
    try:
        target = get_target(event, bot)
    except Exception:
        return False
    if target.adapter != SupportAdapter.onebot11 or target.private:
        return False
    timestamp = getattr(event, "time", None)
    if not isinstance(timestamp, (int, float)):
        return False
    age = time.time() - float(timestamp)
    if not 0 <= age <= 120:
        return False
    group_id = getattr(event, "group_id", None)
    if group_id is None:
        return False
    try:
        info = await bot.call_api(
            "get_group_member_info",
            group_id=int(group_id),
            user_id=int(bot.self_id),
        )
    except Exception:
        return False
    return isinstance(info, dict) and info.get("role") in ("admin", "owner")


async def recall_message(bot: Bot, event: Event) -> bool:
    """满足撤回策略时尽力撤回触发消息；不支持的平台或失败就放弃。"""
    message_id = get_message_id_safe(event)
    if not await _can_recall(bot, event):
        return False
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
    namespace, raw = split_identity(str(user_id))
    if namespace and namespace != _namespace(None, bot):
        logger.debug(f"spg: 私聊目标命名空间不匹配 {mask(str(user_id))}")
        return False
    target = Target.user(raw)
    if parent_id:
        target.parent_id = str(parent_id)
        if namespace.split("/")[0] == SupportAdapter.qq.value:
            target.channel = True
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
    if target.adapter == SupportAdapter.dodo:
        return target.parent_id or None
    if target.adapter == SupportAdapter.qq:
        if target.channel and target.parent_id:
            return target.parent_id
        return None
    if target.private:
        if target.channel and target.parent_id:
            return target.parent_id
        return None
    return target.id


def _adapter_label(adapter: object) -> str:
    return str(getattr(adapter, "value", adapter) or "")


def _namespace(adapter: object, bot: Bot | None = None) -> str:
    name = _adapter_label(adapter)
    if not name and bot is not None:
        getter = getattr(getattr(bot, "adapter", None), "get_name", None)
        if callable(getter):
            name = str(getter())
    platform = getattr(bot, "platform", "") if bot is not None else ""
    if platform:
        name = f"{name}/{platform}"
    return name or "unknown"


_IDENTITY_SEP = "|"


def user_identity(event: Event, bot: Bot | None = None) -> str:
    """带适配器命名空间的内部用户键；未知命名空间时退回原始 id（测试兼容）。"""
    try:
        target = get_target(event, bot)
        adapter = target.adapter if target is not None else None
    except Exception:
        adapter = None
    namespace = _namespace(adapter, bot)
    raw = str(event.get_user_id())
    if namespace == "unknown":
        return raw
    return f"{namespace}{_IDENTITY_SEP}{raw}"


def split_identity(uid: str) -> tuple[str, str]:
    if _IDENTITY_SEP in uid:
        namespace, _, raw = uid.partition(_IDENTITY_SEP)
        return namespace, raw
    return "", uid


def raw_user_id(uid: str) -> str:
    return split_identity(uid)[1]


def identity_label(uid: str) -> str:
    """展示用：旧版/QQ 系保留 QQ 标签，其他平台带上适配器命名空间。"""
    namespace, raw = split_identity(uid)
    if not namespace:
        return f"QQ {raw}"
    adapter, _, platform = namespace.partition("/")
    if adapter in {
        SupportAdapter.onebot11.value,
        SupportAdapter.qq.value,
    } or (adapter == SupportAdapter.onebot12.value and platform in {"", "qq"}):
        return f"QQ {raw}"
    return f"{namespace} {raw}"


def group_whitelist_entry(value: int | str) -> str:
    """把 ``spg_groups`` 配置项归一化成带适配器命名空间的群键。

    历史配置里的整数群号（及纯数字字符串）按 OneBot V11 处理；其他适配器
    的群键需写完整形式，如 ``ntchat:room-wxid``。
    """
    text = str(value).strip()
    if isinstance(value, int):
        return f"{SupportAdapter.onebot11.value}:{text}"
    if text.isascii() and text.isdigit():
        return f"{SupportAdapter.onebot11.value}:{int(text)}"
    return text


def session_scope(event: Event, bot: Bot | None = None) -> tuple[bool, str]:
    """返回 ``(是否群聊, 群会话键)``。

    用 alconna 的 ``get_target`` 做跨平台判定；未知适配器回退到
    ``group_id`` 属性探测（OneBot 系依旧可用）。NTChat 的 exporter 不会把
    私聊 target 标记成 ``private``，按 ``room_wxid`` 归一化：
    有 ``room_wxid`` 是群聊（会话键为它），没有则是私聊。
    群会话键带适配器命名空间（如 ``OneBot V11:87654321``），不同适配器的
    同名群不会共享白名单或开关状态。私聊的会话键为空串。
    """
    try:
        target = get_target(event, bot)
    except Exception:
        target = None
    if target is not None:
        namespace = _namespace(target.adapter, bot)
        if target.adapter == SupportAdapter.ntchat:
            room = str(getattr(event, "room_wxid", "") or "")
            return (bool(room), f"{namespace}:{room}" if room else "")
        if target.private:
            return (False, "")
        return (True, f"{namespace}:{target.id}")
    gid = getattr(event, "group_id", None)
    if gid is None:
        return (False, "")
    return (True, f"{_namespace(None, bot)}:{gid}")


async def handle_misplaced(bot: Bot, event: Event, action: ActionSpec) -> None:
    """私聊命令在群里被触发：撤回 + 私聊引导，群里不留可用信息。"""
    user_id = user_identity(event, bot)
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
    "group_whitelist_entry",
    "handle_misplaced",
    "identity_label",
    "is_group_admin",
    "raw_user_id",
    "recall_message",
    "send_private",
    "session_scope",
    "split_identity",
    "user_identity",
]
