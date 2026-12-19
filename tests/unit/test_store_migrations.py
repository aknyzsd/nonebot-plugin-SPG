"""SQLite 迁移：旧 raw uid 需显式来源命名空间，身份迁移事务可回滚。"""

from __future__ import annotations

import sqlite3

import pytest

from nonebot_plugin_spg import store as store_module
from nonebot_plugin_spg.store import Store


def _create_v7_db(path) -> None:
    conn = sqlite3.connect(path)
    try:
        for script in store_module._MIGRATIONS:
            conn.executescript(script)
        conn.execute(f"PRAGMA user_version={len(store_module._MIGRATIONS)}")
        conn.commit()
    finally:
        conn.close()


def _seed_raw(conn: sqlite3.Connection) -> None:
    cursor = conn.execute(
        "INSERT INTO room (code, difficulty, seats, filled, host_uid, status, "
        "created_at, expires_at) VALUES "
        "('ABCD', 'risk', 2, 0, '10001', 'pending', "
        "'2026-01-01T00:00:00+00:00', '2026-01-01T00:05:00+00:00')"
    )
    room_id = cursor.lastrowid
    conn.execute(
        "INSERT INTO member (room_id, uid, display_name, joined_at) "
        "VALUES (?, '10001', 'host', '2026-01-01T00:00:00+00:00')",
        (room_id,),
    )
    conn.execute(
        "INSERT INTO consent (uid, version, agreed_at) "
        "VALUES ('10001', 'v', '2026-01-01T00:00:00+00:00')"
    )
    conn.execute(
        "INSERT INTO quota (uid, kind, room_id, created_at) "
        "VALUES ('10001', 'open', ?, '2026-01-01T00:00:00+00:00')",
        (room_id,),
    )
    conn.execute(
        "INSERT INTO report (room_id, reporter_uid, reason, created_at) "
        "VALUES (?, '10001', 'mismatch', '2026-01-01T00:00:00+00:00')",
        (room_id,),
    )
    conn.execute(
        "INSERT INTO skland_bind (uid, account_hash, bound_at) "
        "VALUES ('10001', 'hash', '2026-01-01T00:00:00+00:00')"
    )


async def test_legacy_raw_ids_require_explicit_namespace(workdir):
    path = workdir / "legacy.sqlite3"
    _create_v7_db(path)
    conn = sqlite3.connect(path)
    try:
        _seed_raw(conn)
        conn.commit()
    finally:
        conn.close()

    with pytest.raises(RuntimeError, match="SPG_LEGACY_NAMESPACE"):
        await Store(path).connect()

    conn = sqlite3.connect(path)
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == len(
            store_module._MIGRATIONS
        )
        assert conn.execute("SELECT host_uid FROM room").fetchone()[0] == "10001"
    finally:
        conn.close()

    upgraded = Store(path, legacy_namespace="OneBot V11")
    await upgraded.connect()
    try:
        conn = sqlite3.connect(path)
        try:
            assert conn.execute("PRAGMA user_version").fetchone()[0] == (
                store_module._IDENTITY_MIGRATION_VERSION
            )
            assert conn.execute("SELECT host_uid FROM room").fetchone()[0] == (
                "OneBot V11|10001"
            )
            assert conn.execute("SELECT uid FROM member").fetchone()[0] == (
                "OneBot V11|10001"
            )
            assert conn.execute("SELECT uid FROM consent").fetchone()[0] == (
                "OneBot V11|10001"
            )
            assert conn.execute("SELECT uid FROM quota").fetchone()[0] == (
                "OneBot V11|10001"
            )
            assert conn.execute("SELECT reporter_uid FROM report").fetchone()[0] == (
                "OneBot V11|10001"
            )
            assert conn.execute("SELECT uid FROM skland_bind").fetchone()[0] == (
                "OneBot V11|10001"
            )
        finally:
            conn.close()
    finally:
        await upgraded.close()


async def test_identity_migration_rolls_back_on_conflict(workdir):
    path = workdir / "conflict.sqlite3"
    _create_v7_db(path)
    conn = sqlite3.connect(path)
    try:
        _seed_raw(conn)
        conn.execute(
            "INSERT INTO consent (uid, version, agreed_at) "
            "VALUES ('OneBot V11|10001', 'v', '2026-01-01T00:00:00+00:00')"
        )
        conn.commit()
    finally:
        conn.close()

    with pytest.raises(sqlite3.IntegrityError):
        await Store(path, legacy_namespace="OneBot V11").connect()

    conn = sqlite3.connect(path)
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == len(
            store_module._MIGRATIONS
        )
        assert conn.execute("SELECT host_uid FROM room").fetchone()[0] == "10001"
        consents = {
            row[0] for row in conn.execute("SELECT uid FROM consent").fetchall()
        }
        assert consents == {"10001", "OneBot V11|10001"}
    finally:
        conn.close()


async def test_fresh_db_marks_identity_migration_without_namespace(workdir):
    path = workdir / "fresh.sqlite3"
    store = Store(path)
    await store.connect()
    try:
        conn = sqlite3.connect(path)
        try:
            assert conn.execute("PRAGMA user_version").fetchone()[0] == (
                store_module._IDENTITY_MIGRATION_VERSION
            )
        finally:
            conn.close()
    finally:
        await store.close()
