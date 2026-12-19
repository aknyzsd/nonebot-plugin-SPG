"""领域服务：开房 / 确认 / 报名 / 自动匹配 / 关闭 / 上报。

这一层不依赖 NoneBot，I/O 只有 ``Store`` 与注入的时钟，因此可以直接单测。
"""

from __future__ import annotations

import re
import hashlib
import secrets
import sqlite3
from datetime import datetime, timezone, timedelta
from collections.abc import Callable, Awaitable

from .model import (
    Room,
    Member,
    Report,
    SpgError,
    Difficulty,
    RoomStatus,
    UserStatus,
    ReportReason,
)
from .store import Store
from .skland import SklandError, SklandAccount

CONSENT_VERSION = "2026-12-18"
QUOTA_LIMIT = 3
QUOTA_WINDOW = timedelta(hours=1)
CANCEL_REFUND_WINDOW = timedelta(minutes=10)

_QUOTA_KIND_OPEN = "open"
_QUOTA_KIND_JOIN = "join"

# 自动匹配的难度顺序：同级 → 先降完 → 再升。
_TIER_ORDER: tuple[Difficulty, ...] = (
    Difficulty.ENTRY,
    Difficulty.STANDARD,
    Difficulty.RISK,
    Difficulty.DESPERATE,
    Difficulty.ULTIMATE,
)

_HOST_PENDING_LIMIT = 1
_HOST_ACTIVE_LIMIT = 1


def _identity_namespace(uid: str) -> str:
    return uid.partition("|")[0] if "|" in uid else ""


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class MatchService:
    def __init__(
        self,
        store: Store,
        *,
        code_regex: str = r"^[0-9A-Za-z]{4,32}$",
        room_ttl: timedelta = timedelta(minutes=30),
        pending_ttl: timedelta = timedelta(minutes=5),
        quota_limit: int = QUOTA_LIMIT,
        bound_quota_limit: int = 6,
        note_max_len: int = 40,
        clock: Callable[[], datetime] = _utcnow,
        skland_verify: Callable[[str], Awaitable[SklandAccount]] | None = None,
    ) -> None:
        self.store = store
        self.code_pattern = re.compile(code_regex)
        self.code_regex = code_regex
        self.room_ttl = room_ttl
        self.pending_ttl = pending_ttl
        self.quota_limit = quota_limit
        self.bound_quota_limit = bound_quota_limit
        self.note_max_len = note_max_len
        self.clock = clock
        self.skland_verify = skland_verify

    # ------------------------------------------------------------ 校验

    def validate_code(self, raw: str) -> str:
        code = raw.strip()
        if not self.code_pattern.fullmatch(code):
            raise SpgError("error.bad_code", regex=self.code_regex)
        return code

    def validate_seats(self, raw: int) -> int:
        if not 0 <= raw <= 3:
            raise SpgError("error.bad_seats")
        return raw

    def validate_note(self, raw: str | None) -> str | None:
        if raw is None:
            return None
        note = raw.strip()
        if not note:
            return None
        if len(note) > self.note_max_len:
            raise SpgError("error.note_too_long", max=self.note_max_len)
        return note

    # ------------------------------------------------------------ 同意

    async def has_consent(self, uid: str) -> bool:
        return await self.store.get_consent(uid) == CONSENT_VERSION

    async def agree(self, uid: str) -> None:
        await self.store.set_consent(uid, CONSENT_VERSION, self.clock())

    async def require_consent(self, uid: str) -> None:
        if not await self.has_consent(uid):
            raise SpgError("error.need_consent")

    async def reconcile_consent_version(self) -> int:
        """启动时关闭旧同意版本的活跃房，避免旧参与者未续同意却被加入房间。"""
        return await self.store.close_stale_consent_rooms(CONSENT_VERSION)

    async def _room_consent_current(self, room: Room) -> bool:
        if room.consent_version != CONSENT_VERSION:
            return False
        if await self.store.get_consent(room.host_uid) != CONSENT_VERSION:
            return False
        for member in await self.store.members(room.id):
            if await self.store.get_consent(member.uid) != CONSENT_VERSION:
                return False
        return True

    # ------------------------------------------------------------ 配额

    def quota_since(self) -> datetime:
        return self.clock() - QUOTA_WINDOW

    async def quota_used(self, uid: str) -> int:
        return await self.store.count_quota(uid, self.quota_since())

    async def is_skland_bound(self, uid: str) -> bool:
        return await self.store.get_binding(uid) is not None

    async def quota_limit_for(self, uid: str) -> int:
        """IdentityGate：已绑定森空岛的用户额度更高，未绑定走基础额度。"""
        if await self.is_skland_bound(uid):
            return max(self.bound_quota_limit, self.quota_limit)
        return self.quota_limit

    async def ensure_quota(self, uid: str) -> None:
        used = await self.quota_used(uid)
        if used >= await self.quota_limit_for(uid):
            binding_available = self.skland_verify is not None
            if binding_available and not await self.is_skland_bound(uid):
                raise SpgError(
                    "error.quota_need_bind",
                    limit=self.quota_limit,
                    bound_limit=self.bound_quota_limit,
                    hours=1,
                )
            raise SpgError("error.quota_exceeded", limit=self.quota_limit, hours=1)

    # ------------------------------------------------------------ 森空岛绑定

    async def prepare_skland_binding(self, uid: str, cred: str) -> tuple[str, str]:
        """校验 cred 与绑定前置，返回 (account_hash, nickname)，暂不写入。"""
        await self.require_consent(uid)
        if await self.is_skland_bound(uid):
            raise SpgError("error.skland_bind_exists")
        if self.skland_verify is None:
            raise SpgError("error.skland_unavailable")

        try:
            account = await self.skland_verify(cred)
        except SklandError as error:
            raise SpgError("error.skland_verify_failed", reason=str(error)) from error
        account_hash = hashlib.sha256(account.uid.encode()).hexdigest()

        taken_by = await self.store.hash_bound_by(account_hash)
        if taken_by is not None and taken_by != uid:
            raise SpgError("error.skland_account_taken")
        return account_hash, account.nickname

    async def commit_skland_binding(
        self,
        uid: str,
        account_hash: str,
        *,
        should_commit: Callable[[], bool] | None = None,
    ) -> bool:
        """按同意版本条件写入绑定；并发/删除时以存储结果为准。"""
        try:
            outcome = await self.store.add_binding(
                uid,
                account_hash,
                self.clock(),
                consent_version=CONSENT_VERSION,
                should_commit=should_commit,
            )
        except sqlite3.IntegrityError as error:
            # account_hash UNIQUE：并发绑定同一森空岛账号时兜底。
            raise SpgError("error.skland_account_taken") from error
        if outcome == "cancelled":
            return False
        if outcome == "need_consent":
            raise SpgError("error.need_consent")
        if outcome != "ok":
            # 并发绑定不同账号时，先写者生效；后到者不能覆盖已绑定的 uid。
            raise SpgError("error.skland_bind_exists")
        return True

    async def skland_bind(self, uid: str, cred: str) -> str:
        """校验 cred 并绑定森空岛，返回账号昵称（哈希入库，凭据即弃）。"""
        account_hash, nickname = await self.prepare_skland_binding(uid, cred)
        await self.commit_skland_binding(uid, account_hash)
        return nickname

    async def skland_unbind(self, uid: str) -> None:
        if not await self.store.delete_binding(uid):
            raise SpgError("error.skland_not_bound")

    # ------------------------------------------------------------ 开房

    async def create_pending(
        self,
        uid: str,
        code: str,
        seats: int,
        difficulty: Difficulty,
        *,
        difficulty_text: str | None = None,
        invite_text: str | None = None,
        note: str | None = None,
        origin_group: str | None = None,
    ) -> Room:
        """落一条待确认记录。开房本身不占配额，确认时才占。"""
        await self.require_consent(uid)
        code = self.validate_code(code)
        seats = self.validate_seats(seats)
        note = self.validate_note(note)
        difficulty_text = (difficulty_text or "").strip() or None
        invite_text = (invite_text or "").strip() or None

        now = self.clock()
        room = Room(
            id=0,
            code=code,
            difficulty=difficulty,
            seats=seats,
            filled=0,
            host_uid=uid,
            status=RoomStatus.PENDING,
            created_at=now,
            expires_at=now + self.pending_ttl,
            note=note,
            origin_group=origin_group,
            consent_version=CONSENT_VERSION,
            difficulty_text=difficulty_text,
            invite_text=invite_text,
        )
        outcome, room_id = await self.store.try_add_room(room)
        if outcome == "code_in_use":
            raise SpgError("error.code_in_use", code=code)
        if outcome == "pending_exists":
            raise SpgError("error.pending_exists")
        if outcome == "room_exists":
            raise SpgError("error.room_exists")
        if room_id is None:  # pragma: no cover - ok 一定返回 id
            raise RuntimeError("新建房间未返回 id")
        room.id = room_id
        return room

    async def confirm(self, uid: str, room_id: int) -> Room:
        """确认开房：占一次配额，房间转为 OPEN。"""
        room = await self._require_room(room_id)
        if room.host_uid != uid:
            raise SpgError("error.not_host")
        if room.status is not RoomStatus.PENDING or room.expires_at <= self.clock():
            raise SpgError("error.not_pending")

        await self.ensure_quota(uid)
        now = self.clock()
        outcome = await self.store.open_pending_and_charge(
            room.id,
            now + self.room_ttl,
            now,
            uid,
            _QUOTA_KIND_OPEN,
            CONSENT_VERSION,
        )
        if outcome == "need_consent":
            raise SpgError("error.need_consent")
        if outcome != "ok":
            raise SpgError("error.not_pending")
        room.status = RoomStatus.OPEN
        room.expires_at = now + self.room_ttl
        return await self._require_room(room.id)

    async def close(self, uid: str, room_id: int, *, force: bool = False) -> Room:
        room = await self._require_room(room_id)
        if not force and room.host_uid != uid:
            raise SpgError("error.not_host")
        if room.status not in (RoomStatus.PENDING, RoomStatus.OPEN, RoomStatus.FULL):
            raise SpgError("error.already_closed")

        now = self.clock()
        await self.store.set_status(room.id, RoomStatus.CLOSED)

        # 误开房退款：10 分钟内关闭、且还没人加入，退掉开房那一次配额。
        if room.status is not RoomStatus.PENDING and not await self.store.members(
            room.id
        ):
            if now - room.created_at <= CANCEL_REFUND_WINDOW:
                await self.store.refund_quota(room.host_uid, _QUOTA_KIND_OPEN, room.id)

        return await self._require_room(room.id)

    async def cancel_pending(self, uid: str, room_id: int) -> bool:
        """把仍为 PENDING 的房间原子关闭；已被确认或已结束则返回 False。"""
        room = await self._require_room(room_id)
        if room.host_uid != uid:
            raise SpgError("error.not_host")
        return await self.store.close_pending(room_id)

    # ------------------------------------------------------------ 报名

    async def join(
        self,
        uid: str,
        room_id: int,
        display_name: str,
        *,
        origin_parent: str | None = None,
    ) -> Room:
        await self.require_consent(uid)
        room = await self._require_room(room_id)
        if _identity_namespace(room.host_uid) != _identity_namespace(uid):
            raise SpgError("error.room_not_open", status=room.status.value)
        if room.host_uid == uid:
            raise SpgError("error.join_own")
        if room.status is not RoomStatus.OPEN:
            raise SpgError("error.room_not_open", status=room.status.value)
        if not await self._room_consent_current(room):
            await self.store.set_status(room.id, RoomStatus.CLOSED)
            raise SpgError("error.room_not_open", status=room.status.value)
        if room.seats == 0:
            raise SpgError("error.no_seat")

        members = await self.store.members(room.id)
        if any(member.uid == uid for member in members):
            raise SpgError("error.already_joined")

        await self.ensure_quota(uid)
        ok = await self.store.bump_filled(room.id)
        if not ok:
            raise SpgError("error.room_full")
        await self.store.add_member(
            Member(
                room_id=room.id,
                uid=uid,
                display_name=display_name,
                joined_at=self.clock(),
                origin_parent=origin_parent,
            )
        )
        await self.store.add_quota(uid, _QUOTA_KIND_JOIN, room.id, self.clock())

        updated = await self._require_room(room.id)
        if updated.is_full:
            # 成团后顺延一个 TTL：满员房间也会过期，房主不会被一直锁住。
            await self.store.set_status(
                room.id, RoomStatus.FULL, expires_at=self.clock() + self.room_ttl
            )
            updated.status = RoomStatus.FULL
        return updated

    async def leave(self, uid: str, room_id: int) -> Room:
        room = await self._require_room(room_id)
        if room.host_uid == uid:
            raise SpgError("error.host_use_close")
        removed = await self.store.remove_member(room.id, uid)
        if not removed:
            raise SpgError("error.not_member")
        await self.store.drop_filled(room.id)
        if room.status is RoomStatus.FULL:
            await self.store.set_status(room.id, RoomStatus.OPEN)
        return await self._require_room(room.id)

    # ------------------------------------------------------------ 名单

    async def roster(self, room_id: int) -> list[Member]:
        return await self.store.members(room_id)

    # ------------------------------------------------------------ 上报

    async def report(self, uid: str, room_id: int, reason: ReportReason) -> Room:
        room = await self._require_room(room_id)
        if room.host_uid == uid:
            raise SpgError("error.report_own")
        is_member = any(
            member.uid == uid for member in await self.store.members(room.id)
        )
        if not is_member:
            raise SpgError("error.not_member")
        created = await self.store.add_report(
            Report(
                room_id=room.id,
                reporter_uid=uid,
                reason=reason,
                created_at=self.clock(),
            )
        )
        if not created:
            raise SpgError("error.already_reported")
        await self.store.set_status(room.id, RoomStatus.REPORTED)
        return await self._require_room(room.id)

    # ------------------------------------------------------------ 自动匹配

    async def find_match_candidate(
        self,
        uid: str,
        difficulty: Difficulty | None,
    ) -> Room | None:
        """按「同级 → 先降完 → 再升」找第一个可加入的房间，不占用空位。

        房间的 ``seats`` 就是匹配容量；这里只挑候选，真正占位在 ``join``。
        """
        await self.require_consent(uid)
        await self.ensure_quota(uid)
        if difficulty is None:
            return await self._first_open_room(uid, None)

        index = _TIER_ORDER.index(difficulty)
        tiers = [difficulty]
        tiers.extend(reversed(_TIER_ORDER[:index]))
        tiers.extend(_TIER_ORDER[index + 1 :])
        for tier in tiers:
            room = await self._first_open_room(uid, tier)
            if room is not None:
                return room
        return None

    async def _first_open_room(
        self, uid: str, difficulty: Difficulty | None
    ) -> Room | None:
        rooms = await self.store.list_open(
            difficulty, limit=50, namespace=_identity_namespace(uid) or None
        )
        for room in rooms:
            if _identity_namespace(room.host_uid) != _identity_namespace(uid):
                continue
            if room.host_uid == uid or room.remaining <= 0:
                continue
            members = await self.store.members(room.id)
            if any(member.uid == uid for member in members):
                continue
            if not await self._room_consent_current(room):
                continue
            return room
        return None

    # ------------------------------------------------------------ 查询

    async def list_open(
        self,
        difficulty: Difficulty | None = None,
        limit: int = 5,
        *,
        namespace: str | None = None,
    ) -> list[Room]:
        return await self.store.list_open(difficulty, limit, namespace=namespace)

    async def status(self, uid: str) -> UserStatus:
        hosted = await self._host_rooms(uid)
        joined = await self.store.rooms_of_member(uid)
        return UserStatus(
            hosted=hosted,
            joined=joined,
            quota_used=await self.quota_used(uid),
            quota_limit=await self.quota_limit_for(uid),
        )

    # ------------------------------------------------------------ 过期

    async def expire(self) -> list[int]:
        return await self.store.expire(self.clock())

    # ------------------------------------------------------------ 内部

    async def _host_rooms(self, uid: str) -> list[Room]:
        return await self.store.rooms_of_host(uid)

    async def _require_room(self, room_id: int) -> Room:
        room = await self.store.get_room(room_id)
        if room is None:
            raise SpgError("error.room_missing")
        return room


def new_short_id() -> str:
    """给用户看的房间短号（4 位 base32，去掉易混字符）。"""
    alphabet = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
    return "".join(secrets.choice(alphabet) for _ in range(4))
