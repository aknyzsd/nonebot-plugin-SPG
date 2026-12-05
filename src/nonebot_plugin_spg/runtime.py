"""运行时装配：配置 → 命令表 → 存储 → 服务。

单独成模块，避免 ``__init__`` 与 handler 之间循环导入。
"""

from __future__ import annotations

from datetime import datetime, timezone, timedelta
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
