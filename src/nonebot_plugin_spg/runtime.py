"""运行时装配：配置 → 命令表 → 存储 → 服务。

单独成模块，避免 ``__init__`` 与 handler 之间循环导入。
"""

from __future__ import annotations

import re
import time
import asyncio
import secrets
from datetime import datetime, timezone, timedelta
from collections import OrderedDict
from dataclasses import dataclass

from nonebot_plugin_localstore import get_plugin_data_file

from .store import Store
from .config import plugin_config
from .skland import verify_cred
from .service import MatchService
from .commands_spec import CommandSpec, build_spec

spec: CommandSpec = build_spec(plugin_config.spg_roots, plugin_config.spg_actions)

store = Store(
    get_plugin_data_file("spg.sqlite3"),
    legacy_namespace=plugin_config.spg_legacy_namespace,
)

service = MatchService(
    store,
    code_regex=plugin_config.spg_room_code_regex,
    room_ttl=timedelta(minutes=plugin_config.spg_room_ttl_minutes),
    pending_ttl=timedelta(minutes=plugin_config.spg_pending_ttl_minutes),
    quota_limit=plugin_config.spg_quota_per_hour,
    bound_quota_limit=plugin_config.spg_quota_bound_per_hour,
    note_max_len=plugin_config.spg_note_max_len,
    skland_verify=verify_cred if plugin_config.spg_skland_open else None,
)


@dataclass
class PendingConfirm:
    """等用户回「确认 <token>」的那一步。只放内存，重启即失效。"""

    action: str
    room_id: int
    expires_at: datetime
    uid: str
    token: str = ""
    generation: int = 0


_pending: dict[str, PendingConfirm] = {}
_confirm_in_progress: dict[str, int] = {}
_group_state: dict[str, dict[str, object]] = {}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def remember_confirm(uid: str, action: str, room_id: int) -> PendingConfirm:
    pending = PendingConfirm(
        action=action,
        room_id=room_id,
        expires_at=utcnow() + timedelta(minutes=plugin_config.spg_pending_ttl_minutes),
        uid=uid,
        token=f"{secrets.randbelow(1_000_000):06d}",
    )
    _pending[uid] = pending
    return pending


def take_confirm(uid: str) -> PendingConfirm | None:
    pending = _pending.pop(uid, None)
    if pending is None:
        return None
    if pending.expires_at <= utcnow():
        return None
    return pending


def take_confirm_if(
    uid: str, action: str, room_id: int, token: str
) -> PendingConfirm | None:
    """仅当当前确认槽仍指向指定动作、房间与确认码时才取走它。"""
    pending = _pending.get(uid)
    if pending is None:
        return None
    if pending.expires_at <= utcnow():
        _pending.pop(uid, None)
        return None
    if pending.action != action or pending.room_id != room_id or pending.token != token:
        return None
    return _pending.pop(uid, None)


def mark_confirm_in_progress(uid: str) -> None:
    _confirm_in_progress[uid] = _confirm_in_progress.get(uid, 0) + 1


def clear_confirm_in_progress(uid: str) -> None:
    remaining = _confirm_in_progress.get(uid, 0) - 1
    if remaining > 0:
        _confirm_in_progress[uid] = remaining
    else:
        _confirm_in_progress.pop(uid, None)


def confirm_in_progress(uid: str) -> bool:
    return _confirm_in_progress.get(uid, 0) > 0


def bump_confirm_generation(
    uid: str, action: str, room_id: int, token: str
) -> PendingConfirm | None:
    """提示成功重发后递增代次，让更早的发送失败清理不再撤销房间。"""
    pending = _pending.get(uid)
    if pending is None:
        return None
    if pending.expires_at <= utcnow():
        return None
    if pending.action != action or pending.room_id != room_id or pending.token != token:
        return None
    pending.generation += 1
    return pending


def peek_confirm(uid: str) -> PendingConfirm | None:
    """只看不取：用于多个响应器之间协商谁处理下一条消息。"""
    pending = _pending.get(uid)
    if pending is None:
        return None
    if pending.expires_at <= utcnow():
        return None
    return pending


def clear_confirm(uid: str) -> None:
    _pending.pop(uid, None)


def group_enabled(group_key: str) -> bool:
    return bool(_group_state.get(group_key, {}).get("enabled", True))


# --------------------------------------------------------------- 多 bot 去重


# 同一进程挂着多个 bot 账号时，协议端可能对同一条群消息向每个连接各投递一次。
# 用内容签名（群号+发送者+归一化正文）做抢占：先到的 bot 账号成为 owner，
# 只有 owner 账号的事件能通过。同一账号重发相同文本不受影响（owner 仍是自己）。
# owner 归属有时效：owner 账号掉线后，窗口一过其他账号即可接手；
# 同一条消息的重复投递都在秒级到达，60s 窗口足够宽。
@dataclass
class _ClaimOwner:
    bot_id: str
    claimed_at: float


_message_signature_cache: "OrderedDict[tuple[str, str, str], _ClaimOwner]" = (
    OrderedDict()
)
_SIGNATURE_LIMIT = 4000
_CLAIM_TTL_SECONDS = 60

_WHITESPACE_RE = re.compile(r"\s+")


def _claim_now() -> float:
    return time.monotonic()


def _normalize_plaintext(text: str) -> str:
    return _WHITESPACE_RE.sub(" ", text.strip())


def claim_message(event, bot_id: str, group_key: str | None = None) -> bool:
    """群消息抢占去重：返回 True 表示允许本 bot 账号处理。

    私聊不会跨账号重复投递，恒放行。``group_key`` 是 ``session_scope`` 识别出的
    带命名空间会话键（传空串表示私聊，不做去重）；不传时回退到旧的
    ``event.group_id``（兼容直接调用）。bot_id 从 ``bot.self_id`` 传入，不读
    event.self_id——OneBot v12 等适配器的事件没有该字段。
    被拒绝的尝试不刷新签名的 LRU 位置，避免高频被拒消息挤掉有效条目。
    """
    if group_key is None:
        group_id = getattr(event, "group_id", None)
        if group_id is None:
            return True
        group_key = str(group_id)
    elif not group_key:
        return True
    key = (
        group_key,
        event.get_user_id(),
        _normalize_plaintext(event.get_plaintext()),
    )
    now = _claim_now()
    claim = _message_signature_cache.get(key)
    if claim is None:
        _message_signature_cache[key] = _ClaimOwner(bot_id, now)
        while len(_message_signature_cache) > _SIGNATURE_LIMIT:
            _message_signature_cache.popitem(last=False)
        return True
    if claim.bot_id == bot_id:
        # owner 重入（同一条事件过多个响应器 / 同账号重发）：续期。
        claim.claimed_at = now
        _message_signature_cache.move_to_end(key)
        return True
    if now - claim.claimed_at > _CLAIM_TTL_SECONDS:
        # 窗口已过（owner 掉线或超时），允许其他账号接手。
        claim.bot_id = bot_id
        claim.claimed_at = now
        _message_signature_cache.move_to_end(key)
        return True
    return False


def set_group_enabled(group_key: str, enabled: bool) -> None:
    _group_state.setdefault(group_key, {})["enabled"] = enabled


def board_cooldown_ok(group_key: str) -> bool:
    state = _group_state.setdefault(group_key, {})
    last = state.get("last_board")
    now = utcnow()
    if isinstance(last, datetime) and now - last < timedelta(
        minutes=plugin_config.spg_board_interval_minutes
    ):
        return False
    state["last_board"] = now
    return True


def mask(value: str, keep: int = 3) -> str:
    """日志脱敏：房号、QQ 都只保留前几位。"""
    text = str(value)
    if len(text) <= keep:
        return "*" * len(text)
    return text[:keep] + "*" * (len(text) - keep)


# ---------------------------------------------------------------- 森空岛扫码会话


@dataclass
class QrSession:
    """一次进行中的扫码登录；轮询任务在后台跑，重启即失效。"""

    uid: str
    scan_id: str
    task: asyncio.Task[None] | None = None
    committed: bool = False
    cancelled: bool = False
    aborted: bool = False


_qr_sessions: dict[str, QrSession] = {}
_qr_locks: dict[str, asyncio.Lock] = {}


def qr_lock(uid: str) -> asyncio.Lock:
    lock = _qr_locks.get(uid)
    if lock is None:
        lock = asyncio.Lock()
        _qr_locks[uid] = lock
    return lock


def qr_session(uid: str) -> QrSession | None:
    return _qr_sessions.get(uid)


def register_qr(uid: str, scan_id: str) -> QrSession:
    session = QrSession(uid=uid, scan_id=scan_id)
    _qr_sessions[uid] = session
    return session


async def reserve_qr(uid: str) -> QrSession | None:
    """原子占位：已有进行中的扫码会话时返回 ``None``。"""
    async with qr_lock(uid):
        if uid in _qr_sessions:
            return None
        session = QrSession(uid=uid, scan_id="")
        _qr_sessions[uid] = session
        return session


def drop_qr(uid: str, session: QrSession | None = None) -> None:
    """结束扫码会话；传入 session 时只清理自己注册的那一次，
    避免旧任务的 finally 误删用户重新发起的新会话。"""
    if session is not None and _qr_sessions.get(uid) is not session:
        return
    _qr_sessions.pop(uid, None)


async def cancel_qr(uid: str) -> str:
    """取消扫码等待；返回 cancelled / completed / none。"""
    target = _qr_sessions.get(uid)
    if target is None:
        return "none"
    target.cancelled = True
    async with qr_lock(uid):
        current = _qr_sessions.get(uid)
        if current is not target:
            # 等待期间目标会话已完成；新会话属于另一个请求，不能误删。
            if target.committed:
                return "completed"
            if target.aborted and target.cancelled:
                return "cancelled"
            return "completed"
        _qr_sessions.pop(uid, None)
        if target.committed:
            # 绑定已经提交，不再撤销；但停掉旧任务，避免它继续发送过期的成功通知。
            if target.task is not None and not target.task.done():
                target.task.cancel()
            return "completed"
        if target.task is not None and not target.task.done():
            target.task.cancel()
        return "cancelled"


def cancel_all_qr() -> None:
    """关闭时先同步撤掉全部会话占位，再取消任务，避免逐个等待锁/发送。"""
    sessions = list(_qr_sessions.values())
    _qr_sessions.clear()
    for session in sessions:
        if session.task is not None and not session.task.done():
            session.task.cancel()
