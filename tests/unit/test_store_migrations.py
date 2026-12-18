"""SQLite 迁移：schema 变更与 user_version 在同一事务里提交。"""

from __future__ import annotations

import sqlite3

import pytest

from nonebot_plugin_spg import store as store_module
from nonebot_plugin_spg.store import Store


async def test_failed_migration_rolls_back_column_and_version(workdir, monkeypatch):
    path = workdir / "spg.sqlite3"
    migrations = store_module._MIGRATIONS
    bad = (
        "ALTER TABLE member ADD COLUMN origin_parent TEXT;\n"
        "SELECT * FROM definitely_missing_table;"
    )
    monkeypatch.setattr(store_module, "_MIGRATIONS", [*migrations[:-1], bad])
    store = Store(path)
    with pytest.raises(sqlite3.OperationalError):
        await store.connect()

    conn = sqlite3.connect(path)
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == len(migrations) - 1
        columns = [row[1] for row in conn.execute("PRAGMA table_info(member)")]
        assert "origin_parent" not in columns
    finally:
        conn.close()

    monkeypatch.setattr(store_module, "_MIGRATIONS", migrations)
    upgraded = Store(path)
    await upgraded.connect()
    try:
        conn = sqlite3.connect(path)
        try:
            assert conn.execute("PRAGMA user_version").fetchone()[0] == len(migrations)
            columns = [row[1] for row in conn.execute("PRAGMA table_info(member)")]
            assert "origin_parent" in columns
        finally:
            conn.close()
    finally:
        await upgraded.close()
