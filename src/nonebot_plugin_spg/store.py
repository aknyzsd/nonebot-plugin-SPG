"""SQLite 仓储。

- 单连接 + ``asyncio.Lock``，所有阻塞调用丢进 ``asyncio.to_thread``；
- ``:memory:`` 也能工作（测试用），因为连接是复用的；
- 迁移用 ``PRAGMA user_version`` 顺序执行。
"""

from __future__ import annotations

import asyncio
import sqlite3
from typing import TypeVar
from pathlib import Path
from datetime import datetime
from collections.abc import Callable

from .model import (
    Room,
    Member,
    Report,
    Difficulty,
    RoomStatus,
)

T = TypeVar("T")

_MIGRATIONS: list[str] = [
    """
    CREATE TABLE room (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        code TEXT NOT NULL,
        difficulty TEXT NOT NULL,
        seats INTEGER NOT NULL,
        filled INTEGER NOT NULL DEFAULT 0,
        host_uid TEXT NOT NULL,
        status TEXT NOT NULL,
        created_at TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        note TEXT,
        origin_group TEXT,
        consent_version TEXT NOT NULL DEFAULT '',
        report_count INTEGER NOT NULL DEFAULT 0
    );
    CREATE INDEX idx_room_status ON room(status);
    CREATE INDEX idx_room_code ON room(code, status);

    CREATE TABLE member (
        room_id INTEGER NOT NULL,
        uid TEXT NOT NULL,
        display_name TEXT NOT NULL,
        joined_at TEXT NOT NULL,
        PRIMARY KEY (room_id, uid)
    );

    CREATE TABLE consent (
        uid TEXT PRIMARY KEY,
        version TEXT NOT NULL,
        agreed_at TEXT NOT NULL
    );

    CREATE TABLE quota (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        uid TEXT NOT NULL,
        kind TEXT NOT NULL,
        room_id INTEGER,
        created_at TEXT NOT NULL,
        refunded INTEGER NOT NULL DEFAULT 0
    );
    CREATE INDEX idx_quota_uid ON quota(uid, created_at);

    CREATE TABLE report (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        room_id INTEGER NOT NULL,
        reporter_uid TEXT NOT NULL,
        reason TEXT NOT NULL,
        created_at TEXT NOT NULL,
        UNIQUE (room_id, reporter_uid)
    );

    CREATE TABLE stats (
        day TEXT NOT NULL,
        difficulty TEXT NOT NULL,
        created INTEGER NOT NULL DEFAULT 0,
        full INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (day, difficulty)
    );
    """,
    """
    CREATE TABLE queue (
        uid TEXT PRIMARY KEY,
        difficulty TEXT NOT NULL,
        can_host INTEGER NOT NULL,
        group_key TEXT,
        joined_at TEXT NOT NULL,
        expires_at TEXT NOT NULL
    );
    CREATE INDEX idx_queue_diff ON queue(difficulty, joined_at);

    CREATE TABLE spg_match (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        difficulty TEXT NOT NULL,
        host_uid TEXT,
        code TEXT,
        status TEXT NOT NULL,
        created_at TEXT NOT NULL,
        deadline TEXT NOT NULL
    );

    CREATE TABLE match_member (
        match_id INTEGER NOT NULL,
        uid TEXT NOT NULL,
        can_host INTEGER NOT NULL,
        display_name TEXT NOT NULL DEFAULT '',
        joined_at TEXT NOT NULL,
        PRIMARY KEY (match_id, uid)
    );
    """,
    """
    ALTER TABLE room ADD COLUMN difficulty_text TEXT;
    """,
    """
    ALTER TABLE room ADD COLUMN invite_text TEXT;
    """,
    """
    DROP TABLE IF EXISTS queue;
    DROP TABLE IF EXISTS spg_match;
    DROP TABLE IF EXISTS match_member;
    """,
    """
    CREATE TABLE skland_bind (
        uid TEXT PRIMARY KEY,
        account_hash TEXT NOT NULL UNIQUE,
        bound_at TEXT NOT NULL
    );
    """,
    """
    ALTER TABLE member ADD COLUMN origin_parent TEXT;
    """,
]

_LEGACY_UID_COLUMNS: tuple[tuple[str, str], ...] = (
    ("room", "host_uid"),
    ("member", "uid"),
    ("consent", "uid"),
    ("quota", "uid"),
    ("report", "reporter_uid"),
    ("skland_bind", "uid"),
)
_IDENTITY_MIGRATION_VERSION: int = len(_MIGRATIONS) + 1


def _iso(value: datetime) -> str:
    return value.isoformat()


def _room_from_row(row: sqlite3.Row) -> Room:
    return Room(
        id=row["id"],
        code=row["code"],
        difficulty=Difficulty(row["difficulty"]),
        seats=row["seats"],
        filled=row["filled"],
        host_uid=row["host_uid"],
        status=RoomStatus(row["status"]),
        created_at=datetime.fromisoformat(row["created_at"]),
        expires_at=datetime.fromisoformat(row["expires_at"]),
        note=row["note"],
        origin_group=row["origin_group"],
        consent_version=row["consent_version"],
        report_count=row["report_count"],
        difficulty_text=row["difficulty_text"],
        invite_text=row["invite_text"],
    )


def _insert_room(conn: sqlite3.Connection, room: Room) -> int:
    cursor = conn.execute(
        """
        INSERT INTO room (
            code, difficulty, difficulty_text, invite_text,
            seats, filled, host_uid, status, created_at, expires_at,
            note, origin_group, consent_version
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            room.code,
            room.difficulty.value,
            room.difficulty_text,
            room.invite_text,
            room.seats,
            room.filled,
            room.host_uid,
            room.status.value,
            _iso(room.created_at),
            _iso(room.expires_at),
            room.note,
            room.origin_group,
            room.consent_version,
        ),
    )
    rowid = cursor.lastrowid
    if rowid is None:  # pragma: no cover - INSERT 成功时 sqlite 一定给 id
        raise RuntimeError("sqlite 未返回 lastrowid")
    return int(rowid)


class Store:
    def __init__(
        self, path: str | Path, *, legacy_namespace: str | None = None
    ) -> None:
        self._path = str(path)
        self._legacy_namespace = (legacy_namespace or "").strip() or None
        self._conn: sqlite3.Connection | None = None
        self._lock = asyncio.Lock()

    # ------------------------------------------------------------ 生命周期

    async def connect(self) -> None:
        async with self._lock:
            await asyncio.to_thread(self._connect_blocking)

    def _connect_blocking(self) -> None:
        if self._conn is not None:
            return
        conn = sqlite3.connect(self._path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA foreign_keys=ON")
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            for index, script in enumerate(_MIGRATIONS[version:], start=version):
                # executescript 会隐式提交；把 schema 变更与版本标记放进同一显式事务，
                # 避免 ALTER 已生效但 user_version 未更新时重启重放失败。
                conn.executescript(
                    f"BEGIN IMMEDIATE;\n{script}\n"
                    f"PRAGMA user_version={index + 1};\nCOMMIT;"
                )
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version == len(_MIGRATIONS):
                self._apply_identity_migration(conn)
        except Exception:
            conn.close()
            raise
        self._conn = conn

    def _apply_identity_migration(self, conn: sqlite3.Connection) -> None:
        """把旧版 raw uid 迁移到显式声明的命名空间；来源未声明时拒绝认领。"""
        raw_counts: dict[str, int] = {}
        for table, column in _LEGACY_UID_COLUMNS:
            row = conn.execute(
                f"SELECT COUNT(*) AS n FROM {table} WHERE instr({column}, '|') = 0"
            ).fetchone()
            if row["n"]:
                raw_counts[f"{table}.{column}"] = int(row["n"])

        namespace = self._legacy_namespace
        if namespace is not None and "|" in namespace:
            raise RuntimeError("SPG_LEGACY_NAMESPACE 不能包含 '|'")
        if raw_counts and namespace is None:
            details = ", ".join(f"{key}={count}" for key, count in raw_counts.items())
            raise RuntimeError(
                "检测到旧版未带适配器命名空间的用户键，为避免把其他适配器的历史"
                "数据误归为 OneBot，升级不会自动认领。请先核实旧库只来自单一适配器，"
                "并设置 SPG_LEGACY_NAMESPACE 为该适配器命名空间（如 OneBot V11）；"
                f"混合旧库需先手工隔离/迁移。待迁移字段: {details}"
            )

        conn.execute("BEGIN IMMEDIATE")
        try:
            if raw_counts and namespace is not None:
                prefix = f"{namespace}|"
                for table, column in _LEGACY_UID_COLUMNS:
                    conn.execute(
                        f"UPDATE {table} SET {column} = ? || {column} "
                        f"WHERE instr({column}, '|') = 0",
                        (prefix,),
                    )
            conn.execute(f"PRAGMA user_version={_IDENTITY_MIGRATION_VERSION}")
            conn.execute("COMMIT")
        except Exception:
            if conn.in_transaction:
                conn.rollback()
            raise

    async def close(self) -> None:
        async with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    # ------------------------------------------------------------ 内部工具

    def _db(self) -> sqlite3.Connection:
        if self._conn is None:
            raise RuntimeError("Store.connect() 尚未调用")
        return self._conn

    async def _run(self, fn: Callable[[sqlite3.Connection], T]) -> T:
        async with self._lock:
            worker = asyncio.create_task(
                asyncio.to_thread(lambda: self._run_blocking(fn))
            )
            try:
                return await asyncio.shield(worker)
            except asyncio.CancelledError:
                # 取消调用方不能提前释放锁，否则 close() 可能在 worker 收尾前关连接。
                while not worker.done():
                    try:
                        await asyncio.shield(worker)
                    except asyncio.CancelledError:
                        continue
                    except Exception:
                        break
                if worker.done() and not worker.cancelled():
                    worker.exception()
                raise

    def _run_blocking(self, fn: Callable[[sqlite3.Connection], T]) -> T:
        conn = self._db()
        try:
            result = fn(conn)
        except Exception:
            conn.rollback()
            raise
        conn.commit()
        return result

    # ------------------------------------------------------------ room

    async def add_room(self, room: Room) -> int:
        def op(conn: sqlite3.Connection) -> int:
            return _insert_room(conn, room)

        return await self._run(op)

    async def try_add_room(self, room: Room) -> tuple[str, int | None]:
        """在同一事务里检查活跃码/房主占用并插入；返回 (状态, 新房 id)。"""
        active = (
            RoomStatus.PENDING.value,
            RoomStatus.OPEN.value,
            RoomStatus.FULL.value,
        )

        def op(conn: sqlite3.Connection) -> tuple[str, int | None]:
            placeholders = ",".join("?" for _ in active)
            row = conn.execute(
                f"SELECT id FROM room WHERE code COLLATE NOCASE = ? "
                f"AND status IN ({placeholders}) LIMIT 1",
                (room.code, *active),
            ).fetchone()
            if row is not None:
                return "code_in_use", None
            rows = conn.execute(
                "SELECT status FROM room WHERE host_uid = ? AND status IN (?, ?, ?)",
                (room.host_uid, *active),
            ).fetchall()
            statuses = {row["status"] for row in rows}
            if RoomStatus.PENDING.value in statuses:
                return "pending_exists", None
            if statuses & {RoomStatus.OPEN.value, RoomStatus.FULL.value}:
                return "room_exists", None
            return "ok", _insert_room(conn, room)

        return await self._run(op)

    async def get_room(self, room_id: int) -> Room | None:
        def op(conn: sqlite3.Connection) -> Room | None:
            row = conn.execute("SELECT * FROM room WHERE id = ?", (room_id,)).fetchone()
            return _room_from_row(row) if row is not None else None

        return await self._run(op)

    async def find_active_by_code(
        self, code: str, namespace: str | None = None
    ) -> Room | None:
        active = (
            RoomStatus.PENDING.value,
            RoomStatus.OPEN.value,
            RoomStatus.FULL.value,
        )

        def op(conn: sqlite3.Connection) -> Room | None:
            placeholders = ",".join("?" for _ in active)
            sql = (
                f"SELECT * FROM room WHERE code COLLATE NOCASE = ? "
                f"AND status IN ({placeholders})"
            )
            params: list[object] = [code, *active]
            if namespace is not None:
                sql += (
                    " AND instr(host_uid, '|') > 0"
                    " AND substr(host_uid, 1, instr(host_uid, '|') - 1) = ?"
                )
                params.append(namespace)
            sql += " ORDER BY id DESC LIMIT 1"
            row = conn.execute(sql, params).fetchone()
            return _room_from_row(row) if row is not None else None

        return await self._run(op)

    async def list_open(
        self,
        difficulty: Difficulty | None = None,
        limit: int = 5,
        *,
        namespace: str | None = None,
    ) -> list[Room]:
        def op(conn: sqlite3.Connection) -> list[Room]:
            conditions = ["status = ?"]
            params: list[object] = [RoomStatus.OPEN.value]
            if difficulty is not None:
                conditions.append("difficulty = ?")
                params.append(difficulty.value)
            if namespace is not None:
                conditions.append("instr(host_uid, '|') > 0")
                conditions.append("substr(host_uid, 1, instr(host_uid, '|') - 1) = ?")
                params.append(namespace)
            params.append(limit)
            rows = conn.execute(
                "SELECT * FROM room WHERE "
                + " AND ".join(conditions)
                + " ORDER BY created_at ASC LIMIT ?",
                params,
            ).fetchall()
            return [_room_from_row(row) for row in rows]

        return await self._run(op)

    async def set_status(
        self, room_id: int, status: RoomStatus, expires_at: datetime | None = None
    ) -> None:
        def op(conn: sqlite3.Connection) -> None:
            if expires_at is None:
                conn.execute(
                    "UPDATE room SET status = ? WHERE id = ?", (status.value, room_id)
                )
            else:
                conn.execute(
                    "UPDATE room SET status = ?, expires_at = ? WHERE id = ?",
                    (status.value, _iso(expires_at), room_id),
                )

        await self._run(op)

    async def close_stale_consent_rooms(self, consent_version: str) -> int:
        """关闭所有仍活跃但同意版本已过期的房间；返回关闭数量。"""

        def op(conn: sqlite3.Connection) -> int:
            cursor = conn.execute(
                "UPDATE room SET status = ? WHERE status IN (?, ?, ?) "
                "AND consent_version <> ?",
                (
                    RoomStatus.CLOSED.value,
                    RoomStatus.PENDING.value,
                    RoomStatus.OPEN.value,
                    RoomStatus.FULL.value,
                    consent_version,
                ),
            )
            return cursor.rowcount

        return await self._run(op)

    async def close_pending(self, room_id: int) -> bool:
        """仅当房间仍为 PENDING 时原子置为 CLOSED；返回是否由本次关闭。"""

        def op(conn: sqlite3.Connection) -> bool:
            cursor = conn.execute(
                "UPDATE room SET status = ? WHERE id = ? AND status = ?",
                (RoomStatus.CLOSED.value, room_id, RoomStatus.PENDING.value),
            )
            return cursor.rowcount == 1

        return await self._run(op)

    async def open_pending(
        self, room_id: int, expires_at: datetime, now: datetime
    ) -> bool:
        """仅当房间仍为 PENDING 时原子置为 OPEN 并写入新过期时间。"""

        def op(conn: sqlite3.Connection) -> bool:
            cursor = conn.execute(
                "UPDATE room SET status = ?, expires_at = ? "
                "WHERE id = ? AND status = ? AND expires_at > ?",
                (
                    RoomStatus.OPEN.value,
                    _iso(expires_at),
                    room_id,
                    RoomStatus.PENDING.value,
                    _iso(now),
                ),
            )
            return cursor.rowcount == 1

        return await self._run(op)

    async def open_pending_and_charge(
        self,
        room_id: int,
        expires_at: datetime,
        now: datetime,
        uid: str,
        kind: str,
        consent_version: str,
    ) -> str:
        """同事务校验同意、置 OPEN 并记配额；返回 ok/not_pending/need_consent。"""

        def op(conn: sqlite3.Connection) -> str:
            row = conn.execute(
                "SELECT version FROM consent WHERE uid = ?", (uid,)
            ).fetchone()
            if row is None or row["version"] != consent_version:
                return "need_consent"
            cursor = conn.execute(
                "UPDATE room SET status = ?, expires_at = ? "
                "WHERE id = ? AND status = ? AND expires_at > ?",
                (
                    RoomStatus.OPEN.value,
                    _iso(expires_at),
                    room_id,
                    RoomStatus.PENDING.value,
                    _iso(now),
                ),
            )
            if cursor.rowcount != 1:
                return "not_pending"
            conn.execute(
                "INSERT INTO quota (uid, kind, room_id, created_at) "
                "VALUES (?, ?, ?, ?)",
                (uid, kind, room_id, _iso(now)),
            )
            return "ok"

        return await self._run(op)

    async def bump_filled(self, room_id: int) -> bool:
        """条件自增：只有仍在 OPEN 且未满时才成功。"""

        def op(conn: sqlite3.Connection) -> bool:
            cursor = conn.execute(
                "UPDATE room SET filled = filled + 1 WHERE id = ? AND status = ? "
                "AND filled < seats",
                (room_id, RoomStatus.OPEN.value),
            )
            return cursor.rowcount == 1

        return await self._run(op)

    async def drop_filled(self, room_id: int) -> None:
        def op(conn: sqlite3.Connection) -> None:
            conn.execute(
                "UPDATE room SET filled = MAX(filled - 1, 0) WHERE id = ?", (room_id,)
            )

        await self._run(op)

    async def rooms_of_host(self, uid: str) -> list[Room]:
        def op(conn: sqlite3.Connection) -> list[Room]:
            rows = conn.execute(
                "SELECT * FROM room WHERE host_uid = ? AND status IN (?, ?, ?) "
                "ORDER BY id DESC",
                (
                    uid,
                    RoomStatus.PENDING.value,
                    RoomStatus.OPEN.value,
                    RoomStatus.FULL.value,
                ),
            ).fetchall()
            return [_room_from_row(row) for row in rows]

        return await self._run(op)

    async def rooms_of_member(self, uid: str) -> list[Room]:
        def op(conn: sqlite3.Connection) -> list[Room]:
            rows = conn.execute(
                "SELECT room.* FROM room JOIN member ON member.room_id = room.id "
                "WHERE member.uid = ? AND room.status IN (?, ?, ?) "
                "ORDER BY room.id DESC",
                (
                    uid,
                    RoomStatus.PENDING.value,
                    RoomStatus.OPEN.value,
                    RoomStatus.FULL.value,
                ),
            ).fetchall()
            return [_room_from_row(row) for row in rows]

        return await self._run(op)

    # ------------------------------------------------------------ member

    async def add_member(self, member: Member) -> bool:
        def op(conn: sqlite3.Connection) -> bool:
            cursor = conn.execute(
                "INSERT OR IGNORE INTO member "
                "(room_id, uid, display_name, joined_at, origin_parent) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    member.room_id,
                    member.uid,
                    member.display_name,
                    _iso(member.joined_at),
                    member.origin_parent,
                ),
            )
            return cursor.rowcount == 1

        return await self._run(op)

    async def remove_member(self, room_id: int, uid: str) -> bool:
        def op(conn: sqlite3.Connection) -> bool:
            cursor = conn.execute(
                "DELETE FROM member WHERE room_id = ? AND uid = ?", (room_id, uid)
            )
            return cursor.rowcount == 1

        return await self._run(op)

    async def members(self, room_id: int) -> list[Member]:
        def op(conn: sqlite3.Connection) -> list[Member]:
            rows = conn.execute(
                "SELECT * FROM member WHERE room_id = ? ORDER BY joined_at ASC",
                (room_id,),
            ).fetchall()
            return [
                Member(
                    room_id=row["room_id"],
                    uid=row["uid"],
                    display_name=row["display_name"],
                    joined_at=datetime.fromisoformat(row["joined_at"]),
                    origin_parent=row["origin_parent"],
                )
                for row in rows
            ]

        return await self._run(op)

    # ------------------------------------------------------------ consent

    async def get_consent(self, uid: str) -> str | None:
        def op(conn: sqlite3.Connection) -> str | None:
            row = conn.execute(
                "SELECT version FROM consent WHERE uid = ?", (uid,)
            ).fetchone()
            return row["version"] if row is not None else None

        return await self._run(op)

    async def set_consent(self, uid: str, version: str, agreed_at: datetime) -> None:
        def op(conn: sqlite3.Connection) -> None:
            conn.execute(
                "INSERT INTO consent (uid, version, agreed_at) VALUES (?, ?, ?) "
                "ON CONFLICT(uid) DO UPDATE SET version = excluded.version, "
                "agreed_at = excluded.agreed_at",
                (uid, version, _iso(agreed_at)),
            )

        await self._run(op)

    # ------------------------------------------------------------ quota

    async def add_quota(
        self, uid: str, kind: str, room_id: int | None, at: datetime
    ) -> None:
        def op(conn: sqlite3.Connection) -> None:
            conn.execute(
                "INSERT INTO quota (uid, kind, room_id, created_at) "
                "VALUES (?, ?, ?, ?)",
                (uid, kind, room_id, _iso(at)),
            )

        await self._run(op)

    async def count_quota(self, uid: str, since: datetime) -> int:
        def op(conn: sqlite3.Connection) -> int:
            row = conn.execute(
                "SELECT COUNT(*) FROM quota "
                "WHERE uid = ? AND created_at >= ? AND refunded = 0",
                (uid, _iso(since)),
            ).fetchone()
            return int(row[0])

        return await self._run(op)

    async def refund_quota(self, uid: str, kind: str, room_id: int) -> None:
        def op(conn: sqlite3.Connection) -> None:
            conn.execute(
                "UPDATE quota SET refunded = 1 WHERE id = ("
                "SELECT id FROM quota WHERE uid = ? AND kind = ? AND room_id = ? "
                "AND refunded = 0 ORDER BY id DESC LIMIT 1)",
                (uid, kind, room_id),
            )

        await self._run(op)

    # ------------------------------------------------------------ report

    async def add_report(self, report: Report) -> bool:
        def op(conn: sqlite3.Connection) -> bool:
            cursor = conn.execute(
                "INSERT OR IGNORE INTO report "
                "(room_id, reporter_uid, reason, created_at) "
                "VALUES (?, ?, ?, ?)",
                (
                    report.room_id,
                    report.reporter_uid,
                    report.reason.value,
                    _iso(report.created_at),
                ),
            )
            if cursor.rowcount != 1:
                return False
            conn.execute(
                "UPDATE room SET report_count = report_count + 1 WHERE id = ?",
                (report.room_id,),
            )
            return True

        return await self._run(op)

    async def report_count_of_host(self, uid: str, since: datetime) -> int:
        def op(conn: sqlite3.Connection) -> int:
            row = conn.execute(
                "SELECT COUNT(*) FROM report JOIN room ON room.id = report.room_id "
                "WHERE room.host_uid = ? AND report.created_at >= ?",
                (uid, _iso(since)),
            ).fetchone()
            return int(row[0])

        return await self._run(op)

    # ------------------------------------------------------------ 森空岛绑定

    async def get_binding(self, uid: str) -> str | None:
        """返回账号标识哈希；未绑定返回 None。"""

        def op(conn: sqlite3.Connection) -> str | None:
            row = conn.execute(
                "SELECT account_hash FROM skland_bind WHERE uid = ?", (uid,)
            ).fetchone()
            return row["account_hash"] if row is not None else None

        return await self._run(op)

    async def hash_bound_by(self, account_hash: str) -> str | None:
        """该森空岛账号已被哪个 QQ 绑定；无人绑定时返回 None。"""

        def op(conn: sqlite3.Connection) -> str | None:
            row = conn.execute(
                "SELECT uid FROM skland_bind WHERE account_hash = ?", (account_hash,)
            ).fetchone()
            return row["uid"] if row is not None else None

        return await self._run(op)

    async def set_binding(self, uid: str, account_hash: str, at: datetime) -> None:
        def op(conn: sqlite3.Connection) -> None:
            conn.execute(
                "INSERT INTO skland_bind (uid, account_hash, bound_at) "
                "VALUES (?, ?, ?) ON CONFLICT(uid) DO UPDATE SET "
                "account_hash = excluded.account_hash, bound_at = excluded.bound_at",
                (uid, account_hash, _iso(at)),
            )

        await self._run(op)

    async def add_binding(
        self,
        uid: str,
        account_hash: str,
        at: datetime,
        *,
        consent_version: str,
        should_commit: Callable[[], bool] | None = None,
    ) -> str:
        """同意版本有效、未绑定且未取消时写入；返回 ok/bound/need_consent/cancelled。"""

        def op(conn: sqlite3.Connection) -> str:
            if should_commit is not None and not should_commit():
                return "cancelled"
            row = conn.execute(
                "SELECT version FROM consent WHERE uid = ?", (uid,)
            ).fetchone()
            if row is None or row["version"] != consent_version:
                return "need_consent"
            if should_commit is not None and not should_commit():
                return "cancelled"
            cursor = conn.execute(
                "INSERT INTO skland_bind (uid, account_hash, bound_at) "
                "VALUES (?, ?, ?) ON CONFLICT(uid) DO NOTHING",
                (uid, account_hash, _iso(at)),
            )
            return "ok" if cursor.rowcount == 1 else "bound"

        return await self._run(op)

    async def delete_binding(self, uid: str) -> bool:
        def op(conn: sqlite3.Connection) -> bool:
            cursor = conn.execute("DELETE FROM skland_bind WHERE uid = ?", (uid,))
            return cursor.rowcount == 1

        return await self._run(op)

    # ------------------------------------------------------------ 清理

    async def forget_user(self, uid: str) -> None:
        """删除某人的报名记录与同意状态（「删除我的数据」）。"""

        def op(conn: sqlite3.Connection) -> None:
            conn.execute("DELETE FROM member WHERE uid = ?", (uid,))
            conn.execute("DELETE FROM consent WHERE uid = ?", (uid,))
            conn.execute("DELETE FROM skland_bind WHERE uid = ?", (uid,))

        await self._run(op)

    async def expire(self, now: datetime) -> list[int]:
        """把到期的 PENDING / OPEN / FULL 房间置为 EXPIRED，返回受影响的 id。"""

        def op(conn: sqlite3.Connection) -> list[int]:
            rows = conn.execute(
                "SELECT id FROM room WHERE status IN (?, ?, ?) AND expires_at <= ?",
                (
                    RoomStatus.PENDING.value,
                    RoomStatus.OPEN.value,
                    RoomStatus.FULL.value,
                    _iso(now),
                ),
            ).fetchall()
            ids = [int(row["id"]) for row in rows]
            if ids:
                placeholders = ",".join("?" for _ in ids)
                conn.execute(
                    f"UPDATE room SET status = ? WHERE id IN ({placeholders})",
                    (RoomStatus.EXPIRED.value, *ids),
                )
            return ids

        return await self._run(op)

    async def purge(self, before: datetime) -> int:
        """物理删除已结束且早于 ``before`` 的房间与其成员（联系方式随之消失）。"""

        def op(conn: sqlite3.Connection) -> int:
            rows = conn.execute(
                "SELECT id FROM room WHERE status IN (?, ?, ?, ?) AND expires_at <= ?",
                (
                    RoomStatus.CLOSED.value,
                    RoomStatus.EXPIRED.value,
                    RoomStatus.REPORTED.value,
                    RoomStatus.FULL.value,
                    _iso(before),
                ),
            ).fetchall()
            ids = [int(row["id"]) for row in rows]
            if ids:
                placeholders = ",".join("?" for _ in ids)
                conn.execute(
                    f"DELETE FROM member WHERE room_id IN ({placeholders})", ids
                )
                conn.execute(f"DELETE FROM room WHERE id IN ({placeholders})", ids)
            return len(ids)

        return await self._run(op)


__all__ = ["Store"]
