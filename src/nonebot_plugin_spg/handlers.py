"""消息入口与动作派发。

判定分两路：token 命令交给 ``commands_spec.parse_message``，整条邀请文案交给
``invite.parse_invite``；两者都要求整条消息匹配，不做包含式猜测。
这里只负责作用域、权限、文案与调用 ``MatchService``。
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .runtime import QrSession

import nonebot
from nonebot import logger, on_message
from nonebot.rule import Rule
from nonebot.typing import T_State
from nonebot.adapters import Bot, Event, Message
from nonebot_plugin_alconna import Text, UniMessage, SupportAdapter

from .model import Room, Member, SpgError, Difficulty, RoomStatus, ReportReason
from .config import plugin_config
from .invite import parse_invite
from .skland import (
    SklandError,
    qr_link,
    new_client,
    create_scan_login,
    complete_scan_login,
)
from .privacy import CONSENT_TEXT, roster_text
from .runtime import (
    PendingConfirm,
    mask,
    spec,
    utcnow,
    drop_qr,
    qr_lock,
    service,
    cancel_qr,
    qr_session,
    reserve_qr,
    peek_confirm,
    take_confirm,
    claim_message,
    clear_confirm,
    group_enabled,
    take_confirm_if,
    remember_confirm,
    board_cooldown_ok,
    set_group_enabled,
    confirm_in_progress,
    bump_confirm_generation,
    mark_confirm_in_progress,
    clear_confirm_in_progress,
)
from .qrrender import render_qr_png
from .group_guard import (
    board_text,
    raw_user_id,
    send_private,
    session_scope,
    user_identity,
    is_group_admin,
    split_identity,
    event_parent_id,
    handle_misplaced,
    group_whitelist_entry,
)
from .commands_spec import ParsedCommand, parse_message

CONFIRM_WORDS = {"确认", "同意", "是", "ok", "yes"}

_ROOT = spec.roots[0]

_invite_locks: dict[str, asyncio.Lock] = {}


def _invite_lock(uid: str) -> asyncio.Lock:
    lock = _invite_locks.get(uid)
    if lock is None:
        lock = asyncio.Lock()
        _invite_locks[uid] = lock
    return lock


ERROR_TEXT: dict[str, str] = {
    # 模板支持 {root}（根词）与 SpgError.params 插值。
    "error.bad_code": "房号格式不对，请检查后重发。",
    "error.bad_seats": "空位数只能是 0-3。",
    "error.note_too_long": "备注太长了，最多 {max} 字。",
    "error.need_consent": CONSENT_TEXT,
    "error.code_in_use": "这个房号正在使用中，换一个或等它过期。",
    "error.pending_exists": (
        "你有一个待确认的房间，请按上一条提示回复「确认 <确认码>」，"
        "或发送「{root} 取消」。"
    ),
    "error.room_exists": "你已经有一个进行中的房间。",
    "error.not_host": "只有房主能做这个操作。",
    "error.not_pending": "这个房间不在待确认状态。",
    "error.already_closed": "这个房间已经结束了。",
    "error.join_own": "不能报名自己的房间。",
    "error.room_not_open": "这个房间现在不能加入。",
    "error.no_seat": "房主没有留空位。",
    "error.already_joined": "你已经在里面了。",
    "error.room_full": "房间刚好满了。",
    "error.room_missing": "找不到这个房间。",
    "error.not_member": "你不在这个房间里。",
    "error.host_use_close": "房主请用「{root} 关闭」。",
    "error.report_own": "不能上报自己的房间。",
    "error.already_reported": "你已经上报过这个房间了。",
    "error.quota_exceeded": "已达 1 小时 {limit} 次上限，请稍后再试。",
    "error.quota_need_bind": (
        "已达 1 小时 {limit} 次上限。发送「{root} 绑定」绑定森空岛账号，"
        "可把上限提升到 {bound_limit} 次。"
    ),
    "error.skland_bind_exists": "你已经绑定过森空岛账号了。",
    "error.skland_account_taken": (
        "这个森空岛账号已被其他 QQ 绑定，请先在对方那里解绑。"
    ),
    "error.skland_not_bound": "你还没有绑定森空岛账号。",
    "error.skland_verify_failed": (
        "森空岛校验失败：cred 无效或已过期，请重新获取后再试。"
    ),
    "error.skland_unavailable": "森空岛绑定功能当前未开启。",
    "error.lianji_closed": "当前为修订期，联合模拟已关闭。",
    "error.no_open_room": (
        "当前没有任何可加入的空位。可以稍后再试，或自己粘贴邀请开房。"
    ),
}


def _error_text(error: SpgError) -> str:
    """把 SpgError 渲染成文案：支持 {root} 与业务参数插值。"""
    template = ERROR_TEXT.get(error.code, "操作失败，请稍后再试。")
    params = {**error.params, "root": _ROOT}
    try:
        return template.format(**params)
    except (KeyError, IndexError, ValueError):
        logger.warning(f"spg: 错误文案渲染失败 {error.code}")
        return template


def _usage(action_id: str) -> str:
    action = spec.actions[action_id]
    root = spec.roots[0]
    words = "/".join(action.words)
    return f"{root} {words} {action.usage}".strip()


def _consent_text(token: str) -> str:
    return f"{CONSENT_TEXT}\n请回复「同意 {token}」继续。"


def _confirm_open_text(room: Room, token: str) -> str:
    ttl = plugin_config.spg_room_ttl_minutes
    return (
        "确认创建？\n"
        f"房号 {room.code} · {room.difficulty_display} · 空位 {room.seats}\n"
        f"创建后你的平台账号标识会展示给加入这个房间的人，房间 {ttl} 分钟后自动失效。\n"
        f"回复「确认 {token}」创建，回复其他内容放弃。"
    )


def _invite_suffix_hint() -> str:
    return (
        "还差空位：把邀请文案原样粘贴，在末尾加「空位（0-3）」和可选备注，"
        "例如：\n……【险境模拟】 2 晚上八点"
    )


def _invite_conflict_text(room: Room) -> str:
    return (
        f"这条邀请链接已经有房间在用了（#{room.id} · {room.difficulty_display}）。\n"
        "为避免同一房间被重复分配，已将它移出匹配池。"
        "如果是房主本人，请重新粘贴邀请并在末尾补上空位。"
    )


async def _evict_room(room: Room) -> None:
    """把可能被重复分配的活跃房间移出匹配池。"""
    try:
        await service.close(room.host_uid, room.id, force=True)
    except SpgError as error:
        logger.info(f"spg: 移出房间失败 {error.code} room=#{room.id}")


def _invite_duplicate_text(room: Room, uid: str) -> str:
    if room.host_uid == uid and room.status is RoomStatus.PENDING:
        pending = peek_confirm(uid)
        if (
            pending is not None
            and pending.action == "open"
            and pending.room_id == room.id
        ):
            instruction = f"直接回复「确认 {pending.token}」即可创建。"
        else:
            instruction = (
                f"确认码已失效，请发送「{spec.roots[0]} 关闭」关闭这个待确认房间后"
                "重新粘贴邀请。"
            )
        return (
            f"你刚提交过这条邀请（#{room.id} · {room.difficulty_display} · "
            f"空位 {room.remaining}），本次重复提交已忽略。\n"
            f"{instruction}"
        )
    return (
        f"这个邀请链接已经在用了：#{room.id} · {room.difficulty_display} · "
        f"空位 {room.remaining}\n"
        "为避免房间被重复分配，本次开房已终止。"
        f"可以发「{spec.roots[0]} 状态」查看；要重开请先关闭该房间或等它过期。"
    )


async def _is_command(event: Event) -> bool:
    return parse_message(event.get_plaintext(), spec) is not None


def _is_invite(event: Event) -> bool:
    return parse_invite(event.get_plaintext()) is not None


def _valid_room_ref(raw: str) -> bool:
    if raw.isascii() and raw.isdigit():
        return True
    try:
        service.validate_code(raw)
    except SpgError:
        return False
    return True


def _is_high_confidence_dm(parsed: ParsedCommand) -> bool:
    """群里误触撤回前，确认命令的必填参数结构合法（设计 §5.6）。"""
    action = parsed.action
    args = parsed.args
    if action == "join":
        return len(args) == 1 and _valid_room_ref(args[0])
    if action == "match":
        return not args or (len(args) == 1 and Difficulty.parse(args[0]) is not None)
    if action == "cancel":
        return not args or (len(args) == 1 and _valid_room_ref(args[0]))
    if action == "report":
        return (
            len(args) >= 2
            and _valid_room_ref(args[0])
            and ReportReason.parse(args[1]) is not None
        )
    if action == "bind":
        return True
    if action in {"status", "close", "privacy", "forget", "unbind"}:
        return not args
    return False


def _is_plain_text_event(event: Event, bot: Bot) -> bool:
    """撤回前确认原消息只有文本：图片、引用回复等不按命令撤回（设计 §5.6）。"""
    if getattr(event, "reply", None) is not None:
        return False
    get_message = getattr(event, "get_message", None)
    if not callable(get_message):
        return False
    try:
        message = get_message()
        if not isinstance(message, Message):
            return False
        uni = UniMessage.of(message, bot=bot)
    except Exception:
        return False
    return bool(uni) and all(isinstance(segment, Text) for segment in uni)


async def _cancel_owned_pending(
    uid: str, room: Room, token: str, generation: int
) -> bool:
    """仅在确认槽仍属于本次提示时取消 PENDING 房；调用方应持有 uid 的邀请锁。"""
    current = peek_confirm(uid)
    if not (
        current is not None
        and current.action == "open"
        and current.room_id == room.id
        and current.token == token
        and current.generation == generation
    ):
        return False
    try:
        cancelled = await service.cancel_pending(uid, room.id)
    except SpgError as error:
        logger.info(f"spg: {error.code} uid={mask(uid)}")
        return False
    if cancelled:
        current = peek_confirm(uid)
        if (
            current is not None
            and current.action == "open"
            and current.room_id == room.id
            and current.token == token
            and current.generation == generation
        ):
            clear_confirm(uid)
    return cancelled


async def _reissue_open_prompt(
    bot: Bot, event: Event, uid: str, room: Room, *, in_group: bool
) -> None:
    """重复贴同一邀请：复用仍有效的确认码重发，成功投递后递增代次。"""
    parent_id = event_parent_id(event, bot)
    async with _invite_lock(uid):
        current_room = await service.store.get_room(room.id)
        if (
            current_room is None
            or current_room.status is not RoomStatus.PENDING
            or current_room.host_uid != uid
            or current_room.expires_at <= utcnow()
            or confirm_in_progress(uid)
        ):
            return
        pending = peek_confirm(uid)
        if pending is not None:
            if pending.action != "open" or pending.room_id != room.id:
                return
            prompt = _confirm_open_text(current_room, pending.token)
            if in_group:
                if await send_private(bot, uid, prompt, parent_id=parent_id):
                    bump_confirm_generation(uid, "open", room.id, pending.token)
                return
            await invite.send(prompt)
            bump_confirm_generation(uid, "open", room.id, pending.token)
            await invite.finish()
            return
        new_pending = remember_confirm(uid, "open", room.id)
        prompt = _confirm_open_text(current_room, new_pending.token)
        if in_group:
            if not await send_private(bot, uid, prompt, parent_id=parent_id):
                if await _cancel_owned_pending(
                    uid, room, new_pending.token, new_pending.generation
                ):
                    await invite.finish(
                        "没能私聊发送确认提示，本次开房已取消。请私聊我重新粘贴邀请开房。"
                    )
            return
        await invite.send(prompt)
        await invite.finish()


async def _is_confirm(bot: Bot, event: Event, state: T_State) -> bool:
    # 确认只在私聊生效：群里回「确认」不能把房号带到群里。
    if session_scope(event, bot)[0]:
        return False
    pending = peek_confirm(user_identity(event, bot))
    if pending is None:
        return False
    parts = event.get_plaintext().strip().split()
    if len(parts) != 2 or parts[0].lower() not in CONFIRM_WORDS:
        return False
    if parts[1] != pending.token:
        return False
    # 把这次匹配到的确认槽带进 handler，防止规则检查与处理之间槽位被替换。
    state["spg_confirm"] = pending
    return True


async def _scope(bot: Bot, event: Event) -> bool:
    """多 bot 环境下的作用域过滤，三个响应器共用。

    - 忽略自己或其他 bot 账号发出的消息，避免 bot 之间互相触发形成回声；
    - 同一进程多账号收到同一条群消息时，只处理第一次（用识别出的会话键，
      不只依赖 legacy group_id）；
    - 配置了 spg_groups 时，只响应指定群（跨实例按群分工）。
    """
    uid = event.get_user_id()
    bots = nonebot.get_bots()
    if uid in bots:
        # 自己的消息回声或其他 bot 账号：一律不响应。
        return False
    in_group, group_key = session_scope(event, bot)
    if in_group and not group_key:
        group_key = event.get_session_id()
    if not claim_message(event, str(bot.self_id), group_key if in_group else ""):
        return False
    if in_group and plugin_config.spg_groups:
        return group_key in {
            group_whitelist_entry(entry) for entry in plugin_config.spg_groups
        }
    return True


command = on_message(rule=Rule(_scope, _is_command), priority=5, block=True)
confirm = on_message(rule=Rule(_scope, _is_confirm), priority=6, block=True)
invite = on_message(rule=Rule(_scope, _is_invite), priority=4, block=True)


@command.handle()
async def _handle_command(bot: Bot, event: Event, state: T_State) -> None:
    text = event.get_plaintext()
    parsed = parse_message(text, spec)
    if parsed is None:  # pragma: no cover - 规则已过滤
        return

    action = spec.actions[parsed.action]
    # 跨平台作用域判定：alconna get_target，未知适配器回退 group_id 探测。
    in_group, group_key = session_scope(event, bot)
    if in_group and not group_key:  # pragma: no cover - 群消息一定有会话键
        group_key = event.get_session_id()
    uid = user_identity(event, bot)

    # 群内触发私聊命令：撤回 + 私聊引导，群里不显示任何匹配信息。
    # 已关闭入口的群连撤回/引导也不做。
    if action.scope == "dm" and in_group:
        if (
            group_enabled(group_key)
            and _is_high_confidence_dm(parsed)
            and _is_plain_text_event(event, bot)
        ):
            await handle_misplaced(bot, event, action)
        return

    if action.scope == "group" and not in_group:
        await command.finish("这个命令只能在群里由管理员使用。")

    if action.role in ("admin", "superuser") and not await is_group_admin(bot, event):
        return

    # 群内状态（开关/公告冷却）按会话键记；私聊用不到这两个状态，给空串即可。
    if in_group and not group_enabled(group_key) and action.id != "switch":
        return

    try:
        reply = await _dispatch(
            parsed, uid, event, bot, in_group=in_group, group_key=group_key
        )
    except SpgError as error:
        logger.info(f"spg: {error.code} uid={mask(uid)}")
        reply = _error_text(error)
        if error.code == "error.need_consent":
            pending = remember_confirm(uid, "consent", 0)
            reply = _consent_text(pending.token)
    if reply:
        await command.send(reply)


@confirm.handle()
async def _handle_confirm(bot: Bot, event: Event, state: T_State) -> None:
    uid = user_identity(event, bot)
    saved = state.get("spg_confirm")
    if not isinstance(saved, PendingConfirm):
        return
    # 只消费与规则匹配时同一个动作、同一个房间的确认；槽位已被替换则忽略。
    pending = take_confirm_if(uid, saved.action, saved.room_id, saved.token)
    if pending is None:  # pragma: no cover - 规则已过滤
        return
    mark_confirm_in_progress(uid)
    try:
        await _finish_confirm(bot, event, uid, pending)
    finally:
        clear_confirm_in_progress(uid)


async def _finish_confirm(
    bot: Bot, event: Event, uid: str, pending: PendingConfirm
) -> None:

    if pending.action == "consent":
        await service.agree(uid)
        await confirm.finish("已记录。请重新发送刚才的命令。")
    if pending.action == "consent_retry":
        await service.agree(uid)
        await confirm.finish(
            "已记录。请重新粘贴邀请或重新发送匹配命令，以获取新的确认提示。"
        )

    if pending.action == "match_join":
        try:
            room = await service.join(
                uid,
                pending.room_id,
                _nickname(event),
                origin_parent=event_parent_id(event, bot),
            )
        except SpgError as error:
            text = _error_text(error)
            if error.code == "error.need_consent":
                consent = remember_confirm(uid, "consent_retry", 0)
                text = (
                    _consent_text(consent.token)
                    + "\n同意后请重新粘贴邀请或重新发送匹配命令，以获取新的确认提示。"
                )
            await confirm.finish(text)
        await confirm.finish(await _after_join(bot, room, uid))

    try:
        room = await service.confirm(uid, pending.room_id)
    except SpgError as error:
        logger.info(f"spg: {error.code} uid={mask(uid)}")
        text = _error_text(error)
        if error.code == "error.need_consent":
            consent = remember_confirm(uid, "consent_retry", 0)
            text = (
                _consent_text(consent.token)
                + "\n同意后请重新粘贴邀请或重新发送匹配命令，以获取新的确认提示。"
            )
        await confirm.finish(text)
    await confirm.finish(
        f"已创建：{room.difficulty_display} · 空位 {room.remaining} · "
        f"房号 {room.code}\n"
        f"房间号 #{room.id}，有人报名时会私聊你。"
    )


@invite.handle()
async def _handle_invite(bot: Bot, event: Event) -> None:
    """整条邀请文案：私聊开房；群里只在「重复分配」这类错误时出声。"""
    parsed = parse_invite(event.get_plaintext())
    if parsed is None:  # pragma: no cover - 规则已过滤
        return

    uid = user_identity(event, bot)
    in_group = session_scope(event, bot)[0]

    if not plugin_config.spg_lianji_open:
        await invite.finish(ERROR_TEXT["error.lianji_closed"])

    namespace = split_identity(uid)[0]
    existing = await service.store.find_active_by_code(
        parsed.code, namespace=namespace or None
    )
    foreign_conflict = False

    # 不带空位：分不清是房主漏填还是队友转贴（留给森空岛校验），先按现状处理。
    if parsed.seats is None:
        if existing is None:
            # 房号分配是全局保留的；跨适配器重复也必须停止旧房分发，但不泄露房内信息。
            existing = await service.store.find_active_by_code(parsed.code)
            foreign_conflict = (
                existing is not None
                and split_identity(existing.host_uid)[0] != namespace
            )
        if existing is not None:
            # 同一邀请已有活跃房间：按错误处理。待确认/可报名的房间移出池；
            # 已满员的房间已经没有池可移，只警告，避免拆散已交换联系方式的队伍。
            evicted = existing.status in (RoomStatus.PENDING, RoomStatus.OPEN)
            if evicted:
                await _evict_room(existing)
            if foreign_conflict:
                detail = (
                    "⚠️ 这条邀请链接已在其他平台登记，已停止该房间分发；"
                    "请房主重新发起邀请。"
                    if evicted
                    else "这条邀请链接已在其他平台登记使用中，本次重复提交已忽略。"
                )
            elif evicted:
                detail = _invite_conflict_text(existing)
            else:
                detail = _invite_duplicate_text(existing, uid)
            if in_group:
                if foreign_conflict:
                    await invite.finish(detail)
                    return
                await send_private(
                    bot, uid, detail, parent_id=event_parent_id(event, bot)
                )
                outcome = (
                    "已将它移出匹配池。" if evicted else "该房间已满员，未做改动。"
                )
                await invite.finish(
                    "⚠️ 这条邀请链接已经有房间登记过，可能存在重复或错误分配，"
                    f"{outcome}详情已私聊。"
                )
            await invite.finish(detail)
        if in_group:
            # 没有房间可对应：群里可能只是普通组队分享，不回应。
            return
        await invite.finish(_invite_suffix_hint())

    if existing is not None:
        if existing.host_uid == uid and existing.status is RoomStatus.PENDING:
            await _reissue_open_prompt(bot, event, uid, existing, in_group=in_group)
            return
        detail = _invite_duplicate_text(existing, uid)
        if in_group:
            await send_private(bot, uid, detail, parent_id=event_parent_id(event, bot))
            return
        await invite.finish(detail)
        return

    difficulty = Difficulty.from_display(parsed.difficulty_text)
    try:
        room = await service.create_pending(
            uid,
            parsed.code,
            parsed.seats,
            difficulty,
            difficulty_text=parsed.difficulty_text,
            invite_text=parsed.invite_text,
            note=parsed.note,
            origin_group=event_parent_id(event, bot),
        )
    except SpgError as error:
        logger.info(f"spg: {error.code} uid={mask(uid)}")
        text = _error_text(error)
        if error.code == "error.need_consent":
            pending = remember_confirm(uid, "consent", 0)
            text = _consent_text(pending.token)
        if in_group:
            await send_private(bot, uid, text, parent_id=event_parent_id(event, bot))
            return
        await invite.finish(text)

    pending = remember_confirm(uid, "open", room.id)
    confirm_token = pending.token
    confirm_generation = pending.generation
    prompt = _confirm_open_text(room, pending.token)
    if in_group:
        sent = await send_private(
            bot, uid, prompt, parent_id=event_parent_id(event, bot)
        )
        if not sent:
            # 私聊提示没发出去：群里不能确认（隐私限制），也不能留下挡住房主
            # 与房号的待确认房。清理待确认状态并关闭它，让用户重新私聊发起。
            async with _invite_lock(uid):
                # 若期间成功重发过提示（代次已变），房间归新提示，首次失败不再撤销。
                cancelled = await _cancel_owned_pending(
                    uid, room, confirm_token, confirm_generation
                )
                if cancelled:
                    await invite.finish(
                        "没能私聊发送确认提示，本次开房已取消。请私聊我重新粘贴邀请开房。"
                    )
        return
    await invite.finish(prompt)


async def _dispatch(
    parsed: ParsedCommand,
    uid: str,
    event: Event,
    bot: Bot,
    *,
    in_group: bool,
    group_key: str,
) -> str:
    handler = _HANDLERS.get(parsed.action)
    if handler is None:
        return f"「{parsed.action}」还没实现。"
    return await handler(parsed, uid, event, bot, in_group, group_key)


# ------------------------------------------------------------------ 动作


async def _join(
    parsed: ParsedCommand,
    uid: str,
    event: Event,
    bot: Bot,
    in_group: bool,
    group_key: str,
) -> str:
    if not parsed.args:
        return f"用法：{_usage('join')}"
    room = await _resolve_room(parsed.args[0], split_identity(uid)[0] or None)
    if room is None:
        raise SpgError("error.room_missing")

    updated = await service.join(
        uid,
        room.id,
        _nickname(event),
        origin_parent=event_parent_id(event, bot),
    )
    return await _after_join(bot, updated, uid)


async def _match(
    parsed: ParsedCommand,
    uid: str,
    event: Event,
    bot: Bot,
    in_group: bool,
    group_key: str,
) -> str:
    difficulty = None
    if parsed.args:
        difficulty = Difficulty.parse(parsed.args[0])
        if difficulty is None:
            return (
                f"用法：{_usage('match')}（难度：入门/标准/险境/绝境/终极，或 n1–n5）"
            )
    candidate = await service.find_match_candidate(uid, difficulty)
    if candidate is None:
        raise SpgError("error.no_open_room")
    if difficulty is not None and candidate.difficulty is not difficulty:
        # 跨级：先问一次，不直接把人塞进别的难度。
        pending = remember_confirm(uid, "match_join", candidate.id)
        return _match_offer_text(candidate, difficulty, pending.token)
    room = await service.join(
        uid,
        candidate.id,
        _nickname(event),
        origin_parent=event_parent_id(event, bot),
    )
    return await _after_join(bot, room, uid)


def _match_offer_text(room: Room, wanted: Difficulty, token: str) -> str:
    return (
        f"没有找到「{wanted.label}」的空位。\n"
        f"找到一个「{room.difficulty_display}」的房间：空位 {room.remaining}。\n"
        f"要加入吗？回复「确认 {token}」加入，发送「{_ROOT} 取消」或其他内容放弃。"
    )


async def _after_join(bot: Bot, room: Room, uid: str) -> str:
    """加入成功后的统一收尾：满员先发邀请原文，再发名单。"""
    if room.is_full:
        await _broadcast_invite(bot, room)
    roster = await _roster_text(room)
    await _broadcast(bot, room, roster, exclude=uid)
    return roster


async def _cancel(
    parsed: ParsedCommand,
    uid: str,
    event: Event,
    bot: Bot,
    in_group: bool,
    group_key: str,
) -> str:
    pending = take_confirm(uid)
    if pending is not None:
        clear_confirm(uid)
        if pending.action == "open" and pending.room_id:
            await service.close(uid, pending.room_id)
        return "已取消。"
    if parsed.args:
        # 带明确房号的取消优先退出房间，不被进行中的扫码登录抢占。
        room = await _resolve_room(parsed.args[0], split_identity(uid)[0] or None)
        if room is None:
            raise SpgError("error.room_missing")
        await service.leave(uid, room.id)
        return "已退出房间。"
    qr_result = await cancel_qr(uid)
    if qr_result == "cancelled":
        return "已取消扫码登录。"
    if qr_result == "completed":
        return "扫码登录已结束，无法取消。"
    status = await service.status(uid)
    if status.hosted:
        room = status.hosted[0]
        await service.close(uid, room.id)
        return f"已关闭 #{room.id}。"
    return "你当前没有待确认或进行中的房间。"


async def _status(
    parsed: ParsedCommand,
    uid: str,
    event: Event,
    bot: Bot,
    in_group: bool,
    group_key: str,
) -> str:
    status = await service.status(uid)
    bound = await service.is_skland_bound(uid)
    lines = [
        f"本小时已用 {status.quota_used}/{status.quota_limit} 次"
        + (
            "（森空岛已绑定）"
            if bound
            else f"（森空岛未绑定，发送「{_ROOT} 绑定」提升上限）"
        )
    ]
    for room in status.hosted:
        lines.append(f"我开的：#{room.id} {room.difficulty_display}")
        lines.append(f"  空位 {room.remaining} · 房号 {room.code}")
    for room in status.joined:
        lines.append(
            f"我加入的：#{room.id} {room.difficulty.label} "
            f"房主 {raw_user_id(room.host_uid)[:4]}***"
        )
    if len(lines) == 1:
        lines.append("当前没有房间。")
    return "\n".join(lines)


async def _close(
    parsed: ParsedCommand,
    uid: str,
    event: Event,
    bot: Bot,
    in_group: bool,
    group_key: str,
) -> str:
    status = await service.status(uid)
    if not status.hosted:
        return "你当前没有房间。"
    room = status.hosted[0]
    await service.close(uid, room.id)
    return f"已关闭 #{room.id}。"


async def _report(
    parsed: ParsedCommand,
    uid: str,
    event: Event,
    bot: Bot,
    in_group: bool,
    group_key: str,
) -> str:
    if len(parsed.args) < 2:
        return f"用法：{_usage('report')}（原因：房号无效 / 房主失联 / 信息不符）"
    room = await _resolve_room(parsed.args[0], split_identity(uid)[0] or None)
    if room is None:
        raise SpgError("error.room_missing")
    reason = ReportReason.parse(parsed.args[1])
    if reason is None:
        return "原因只能是：房号无效 / 房主失联 / 信息不符"
    await service.report(uid, room.id, reason)
    return f"已上报 #{room.id}（{reason.label}），房间已停止分发，会有人复核。"


async def _privacy(
    parsed: ParsedCommand,
    uid: str,
    event: Event,
    bot: Bot,
    in_group: bool,
    group_key: str,
) -> str:
    return CONSENT_TEXT


async def _forget(
    parsed: ParsedCommand,
    uid: str,
    event: Event,
    bot: Bot,
    in_group: bool,
    group_key: str,
) -> str:
    await cancel_qr(uid)
    status = await service.status(uid)
    for room in status.hosted:
        try:
            await service.close(uid, room.id, force=True)
        except SpgError as error:
            logger.info(f"spg: {error.code} uid={mask(uid)}")
    await service.store.forget_user(uid)
    return "已删除你的报名记录与同意状态。"


async def _help(
    parsed: ParsedCommand,
    uid: str,
    event: Event,
    bot: Bot,
    in_group: bool,
    group_key: str,
) -> str:
    lines = [
        "卫戍协议找队友（仅私聊）",
        "",
        "【创建房间】把游戏邀请文案原样粘贴，末尾补空位（0-3）和可选备注：",
        "  [码]名字邀请你加入卫戍协议:规程【险境模拟】 2 晚上八点",
        "  粘贴后按提示回复「确认 <确认码>」才创建；同一条邀请已有房间时会终止。",
        "",
        f"【匹配队友】{_usage('match')} — 同级直接加入；没有同级会先降后升跨级找",
        "  跨级会私聊问你是否加入；"
        "难度：入门/标准/险境/绝境/终极，或 n1–n5；不填则不限",
        "",
        f"【森空岛绑定】发送「{_ROOT} 绑定」，用鹰角网络 / 森空岛 App 扫码即可；",
        f"  绑定后配额上限提升；「{_ROOT} 解绑」可解除。",
        "",
        "【其余命令】",
    ]
    for action_id, action in spec.actions.items():
        if action.scope == "group" or action_id in ("match", "help"):
            continue
        lines.append(f"  {_usage(action_id)} — {action.help}")
    return "\n".join(lines)


async def _board(
    parsed: ParsedCommand,
    uid: str,
    event: Event,
    bot: Bot,
    in_group: bool,
    group_key: str,
) -> str:
    if not board_cooldown_ok(group_key):
        return ""
    opens = await service.list_open(limit=50, namespace=split_identity(uid)[0] or None)
    return board_text(len(opens))


async def _switch(
    parsed: ParsedCommand,
    uid: str,
    event: Event,
    bot: Bot,
    in_group: bool,
    group_key: str,
) -> str:
    if not parsed.args or parsed.args[0].lower() not in ("on", "off"):
        return f"用法：{_usage('switch')}"
    enabled = parsed.args[0].lower() == "on"
    set_group_enabled(group_key, enabled)
    return "本群入口已开启。" if enabled else "本群入口已关闭。"


async def _bind(
    parsed: ParsedCommand,
    uid: str,
    event: Event,
    bot: Bot,
    in_group: bool,
    group_key: str,
) -> str:
    if not plugin_config.spg_skland_open:
        raise SpgError("error.skland_unavailable")
    if await service.is_skland_bound(uid):
        raise SpgError("error.skland_bind_exists")
    await service.require_consent(uid)

    if parsed.args:
        # 高级用法：短 cred 可以直接跟在命令后面；不暴露在帮助里。
        nickname = await service.skland_bind(uid, " ".join(parsed.args))
        limit = await service.quota_limit_for(uid)
        return (
            f"已绑定森空岛账号「{nickname or '未知'}」。\n"
            f"本小时配额上限提升为 {limit} 次；发送「卫戍 解绑」可解除绑定。"
        )

    session = await reserve_qr(uid)
    if session is None:
        return (
            "扫码登录进行中，请用鹰角网络 / 森空岛 App 扫码并确认，"
            f"或发送「{_ROOT} 取消」放弃。"
        )

    parent_id = event_parent_id(event, bot)
    try:
        scan_id = await create_scan_login()
        if qr_session(uid) is not session:
            return ""
        session.scan_id = scan_id
        qr_text = (
            "请用鹰角网络 / 森空岛 App 扫描二维码，并在 App 里确认登录。\n"
            f"二维码约 {plugin_config.spg_qr_timeout_seconds // 60} 分钟有效，"
            "完成后我会私聊你结果；"
            f"发送「{_ROOT} 取消」放弃。"
        )
        png = render_qr_png(qr_link(scan_id))
        message = UniMessage()
        if png is not None:
            message += UniMessage.image(raw=png)
        else:  # pragma: no cover - 未安装 qrcode 时回退为文本
            message += f"（二维码渲染失败）登录链接：{qr_link(scan_id)}\n"
        message += qr_text
        await message.send(bot=bot)
    except asyncio.CancelledError:
        drop_qr(uid, session)
        raise
    except Exception:
        drop_qr(uid, session)
        raise
    if qr_session(uid) is not session:
        return ""
    session.task = asyncio.create_task(
        _qr_bind_flow(uid, scan_id, bot, session, parent_id=parent_id)
    )
    return ""


async def _qr_bind_flow(
    uid: str,
    scan_id: str,
    bot: Bot,
    session: "QrSession",
    *,
    parent_id: str | None = None,
) -> None:
    """后台轮询扫码状态；结果只走私聊，cred 用完即弃。"""
    try:
        if qr_session(uid) is not session:
            return
        async with new_client() as client:

            async def _notify_scanned() -> None:
                await send_private(
                    bot,
                    uid,
                    "已扫码，请在 App 上确认登录。",
                    parent_id=parent_id,
                )

            cred = await complete_scan_login(
                scan_id,
                timeout=float(plugin_config.spg_qr_timeout_seconds),
                on_scanned=_notify_scanned,
                client=client,
            )
        if qr_session(uid) is not session:
            return
        account_hash, nickname = await service.prepare_skland_binding(uid, cred)
        async with qr_lock(uid):
            if qr_session(uid) is not session:
                return
            committed = await service.commit_skland_binding(
                uid, account_hash, should_commit=lambda: not session.cancelled
            )
            if not committed:
                session.aborted = True
                return
            session.committed = True
        limit = await service.quota_limit_for(uid)
        await send_private(
            bot,
            uid,
            f"已绑定森空岛账号「{nickname or '未知'}」。\n"
            f"本小时配额上限提升为 {limit} 次；发送「卫戍 解绑」可解除绑定。",
            parent_id=parent_id,
        )
    except asyncio.CancelledError:
        return
    except SpgError as error:
        logger.info(f"spg: {error.code} uid={mask(uid)} {dict(error.params)}")
        text = _error_text(error)
        if error.code == "error.skland_verify_failed":
            reason = str(error.params.get("reason") or "")
            if reason:
                text += f"\n原因：{reason}"
        await send_private(bot, uid, text, parent_id=parent_id)
    except SklandError as error:
        logger.info(f"spg: skland qr uid={mask(uid)} {error}")
        await send_private(bot, uid, str(error), parent_id=parent_id)
    finally:
        drop_qr(uid, session)


async def _unbind(
    parsed: ParsedCommand,
    uid: str,
    event: Event,
    bot: Bot,
    in_group: bool,
    group_key: str,
) -> str:
    await service.skland_unbind(uid)
    return "已解除森空岛绑定，配额恢复为基础上限。"


_HANDLERS = {
    "join": _join,
    "match": _match,
    "cancel": _cancel,
    "status": _status,
    "close": _close,
    "report": _report,
    "privacy": _privacy,
    "forget": _forget,
    "bind": _bind,
    "unbind": _unbind,
    "help": _help,
    "board": _board,
    "switch": _switch,
}


# ------------------------------------------------------------------ 工具


def _nickname(event: Event) -> str:
    sender = getattr(event, "sender", None)
    name = getattr(sender, "card", None) or getattr(sender, "nickname", None)
    return str(name) if name else event.get_user_id()[-4:]


async def _resolve_room(raw: str, namespace: str | None = None) -> Room | None:
    if raw.isascii() and raw.isdigit():
        room = await service.store.get_room(int(raw))
        if (
            room is not None
            and room.status.active
            and (namespace is None or split_identity(room.host_uid)[0] == namespace)
        ):
            return room
    return await service.store.find_active_by_code(raw, namespace=namespace)


async def _roster_text(room: Room) -> str:
    members = await service.roster(room.id)
    host_name = "房主"
    return roster_text(room, members, host_name)


def _broadcast_parent_id(
    bot: Bot, room: Room, uid: str, members: list[Member]
) -> str | None:
    """DoDo 私聊需要 island id；房主用房间 origin，成员用加入时的上下文。"""
    getter = getattr(getattr(bot, "adapter", None), "get_name", None)
    if not callable(getter):
        return None
    adapter_name = getter()
    if adapter_name not in {SupportAdapter.dodo.value, SupportAdapter.qq.value}:
        return None
    if uid == room.host_uid:
        return room.origin_group
    for member in members:
        if member.uid == uid:
            if adapter_name == SupportAdapter.qq.value:
                # QQ 普通 C2C 成员没有 parent，不能回退成房主的 guild/group id。
                return member.origin_parent
            return member.origin_parent or room.origin_group
    if adapter_name == SupportAdapter.qq.value:
        return None
    return room.origin_group


async def _broadcast_invite(bot: Bot, room: Room) -> None:
    """成团后把游戏邀请原文单独发一遍，方便队友直接复制。"""
    if not room.invite_text:
        return
    members = await service.roster(room.id)
    targets = {room.host_uid, *(member.uid for member in members)}
    for target in targets:
        await send_private(
            bot,
            target,
            room.invite_text,
            parent_id=_broadcast_parent_id(bot, room, target, members),
        )


async def _broadcast(
    bot: Bot, room: Room, text: str, *, exclude: str | None = None
) -> None:
    members = await service.roster(room.id)
    targets = {room.host_uid, *(member.uid for member in members)}
    for uid in targets:
        if uid == exclude:
            continue
        await send_private(
            bot, uid, text, parent_id=_broadcast_parent_id(bot, room, uid, members)
        )
