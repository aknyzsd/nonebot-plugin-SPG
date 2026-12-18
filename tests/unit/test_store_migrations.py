"""SQLite 迁移：schema 变更与版本标记同事务，旧 raw uid 迁移可回滚重试。"""

from __future__ import annotations

import sqlite3

import pytest

from nonebot_plugin_spg import store as store_module
from nonebot_plugin_spg.store import Store


async def test_failed_identity_migration_rolls_back_and_can_retry(workdir, monkeypatch):
    path = workdir / "spg.sqlite3"
    migrations = store_module._MIGRATIONS
    base = migrations[:-1]

    # 先用旧 schema（未迁移命名空间）建库并写入 raw uid 数据。
    monkeypatch.setattr(store_module, "_MIGRATIONS", base)
    old = Store(path)
    await old.connect()
    await old.close()

    conn = sqlite3.connect(path)
    try:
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
        conn.commit()
    finally:
        conn.close()

    bad = migrations[-1] + "\nSELECT * FROM definitely_missing_table;"
    monkeypatch.setattr(store_module, "_MIGRATIONS", [*base, bad])
    failed = Store(path)
    with pytest.raises(sqlite3.OperationalError):
        await failed.connect()

    conn = sqlite3.connect(path)
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == len(base)
        assert conn.execute("SELECT host_uid FROM room").fetchone()[0] == "10001"
    finally:
        conn.close()

    monkeypatch.setattr(store_module, "_MIGRATIONS", migrations)
    upgraded = Store(path)
    await upgraded.connect()
    try:
        conn = sqlite3.connect(path)
        try:
            assert conn.execute("PRAGMA user_version").fetchone()[0] == len(migrations)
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
