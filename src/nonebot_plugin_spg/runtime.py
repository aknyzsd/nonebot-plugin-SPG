"""运行时装配：配置 → 命令表 → 存储 → 服务。

单独成模块，避免 ``__init__`` 与 handler 之间循环导入。
"""

from __future__ import annotations

import re
import asyncio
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

store = Store(get_plugin_data_file("spg.sqlite3"))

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
    """等用户回「确认」的那一步。只放内存，重启即失效。"""

    action: str
    room_id: int
    expires_at: datetime
    uid: str


_pending: dict[str, PendingConfirm] = {}
_group_state: dict[str, dict[str, object]] = {}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def remember_confirm(uid: str, action: str, room_id: int) -> None:
    _pending[uid] = PendingConfirm(
        action=action,
        room_id=room_id,
        expires_at=utcnow() + timedelta(minutes=plugin_config.spg_pending_ttl_minutes),
        uid=uid,
    )


def take_confirm(uid: str) -> PendingConfirm | None:
    pending = _pending.pop(uid, None)
    if pending is None:
        return None
    if pending.expires_at <= utcnow():
        return None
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
_message_signature_cache: "OrderedDict[tuple[str, str, str], str]" = OrderedDict()
_SIGNATURE_LIMIT = 4000

_WHITESPACE_RE = re.compile(r"\s+")


def _normalize_plaintext(text: str) -> str:
    return _WHITESPACE_RE.sub(" ", text.strip())


def claim_message(event, bot_id: str) -> bool:
    """群消息抢占去重：返回 True 表示允许本 bot 账号处理。

    私聊不会跨账号重复投递，恒放行。bot_id 从 ``bot.self_id`` 传入，
    不读 event.self_id——OneBot v12 等适配器的事件没有该字段。
    """
    group_id = getattr(event, "group_id", None)
    if group_id is None:
        return True
    key = (
        str(group_id),
        event.get_user_id(),
        _normalize_plaintext(event.get_plaintext()),
    )
    owner = _message_signature_cache.get(key)
    if owner is None:
        _message_signature_cache[key] = bot_id
        while len(_message_signature_cache) > _SIGNATURE_LIMIT:
            _message_signature_cache.popitem(last=False)
        return True
    _message_signature_cache.move_to_end(key)
    return owner == bot_id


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


_qr_sessions: dict[str, QrSession] = {}


def qr_session(uid: str) -> QrSession | None:
    return _qr_sessions.get(uid)


def register_qr(uid: str, scan_id: str) -> QrSession:
    session = QrSession(uid=uid, scan_id=scan_id)
    _qr_sessions[uid] = session
    return session


def drop_qr(uid: str, session: QrSession | None = None) -> None:
    """结束扫码会话；传入 session 时只清理自己注册的那一次，
    避免旧任务的 finally 误删用户重新发起的新会话。"""
    if session is not None and _qr_sessions.get(uid) is not session:
        return
    _qr_sessions.pop(uid, None)


def cancel_qr(uid: str) -> bool:
    """取消扫码等待；返回是否真的取消了一次。"""
    session = _qr_sessions.pop(uid, None)
    if session is None:
        return False
    if session.task is not None and not session.task.done():
        session.task.cancel()
    return True


def cancel_all_qr() -> None:
    for uid in list(_qr_sessions):
        cancel_qr(uid)
