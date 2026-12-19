"""扫码绑定后台通知保留发起私聊的路由上下文。"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast
from contextlib import asynccontextmanager

if TYPE_CHECKING:
    from nonebot.adapters import Bot

from nonebot_plugin_spg import runtime, handlers


async def test_reserve_qr_is_exclusive(monkeypatch):
    monkeypatch.setattr(runtime, "_qr_sessions", {})
    monkeypatch.setattr(runtime, "_qr_locks", {})
    first = await runtime.reserve_qr("u1")
    assert first is not None
    assert await runtime.reserve_qr("u1") is None
    assert runtime.qr_session("u1") is first


async def test_cancel_qr_reports_completed_if_finished_while_waiting(monkeypatch):
    monkeypatch.setattr(
        runtime,
        "_qr_sessions",
        {"u1": runtime.QrSession(uid="u1", scan_id="scan-1")},
    )
    monkeypatch.setattr(runtime, "_qr_locks", {})
    lock = runtime.qr_lock("u1")
    await lock.acquire()

    async def finish_and_release():
        runtime.drop_qr("u1")
        lock.release()

    task = asyncio.create_task(finish_and_release())
    assert await runtime.cancel_qr("u1") == "completed"
    await task


async def test_cancel_qr_does_not_undo_committed_binding(monkeypatch):
    monkeypatch.setattr(runtime, "_qr_sessions", {})
    monkeypatch.setattr(runtime, "_qr_locks", {})
    session = await runtime.reserve_qr("u1")
    assert session is not None
    session.committed = True
    assert await runtime.cancel_qr("u1") == "completed"
    assert runtime.qr_session("u1") is None


async def test_cancel_qr_committed_stops_stale_notification(monkeypatch):
    monkeypatch.setattr(runtime, "_qr_sessions", {})
    monkeypatch.setattr(runtime, "_qr_locks", {})
    session = await runtime.reserve_qr("u1")
    assert session is not None
    session.committed = True

    async def worker():
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            return

    session.task = asyncio.create_task(worker())
    assert await runtime.cancel_qr("u1") == "completed"
    await asyncio.sleep(0)
    assert session.task.done()


@asynccontextmanager
async def _client():
    yield object()


async def test_qr_flow_preserves_parent_for_notifications(monkeypatch):
    calls: list[tuple[str, str | None]] = []

    async def fake_send_private(bot, uid, text, *, parent_id=None):
        calls.append((uid, parent_id))
        return True

    async def fake_complete(scan_id, *, timeout, on_scanned, client):
        await on_scanned()
        return "cred"

    async def fake_prepare(uid, cred):
        return "account-hash", "nick"

    async def fake_commit(uid, account_hash, *, should_commit=None):
        return True

    async def fake_limit(uid):
        return 6

    monkeypatch.setattr(handlers, "send_private", fake_send_private)
    monkeypatch.setattr(handlers, "new_client", _client)
    monkeypatch.setattr(handlers, "complete_scan_login", fake_complete)
    monkeypatch.setattr(
        handlers,
        "service",
        SimpleNamespace(
            prepare_skland_binding=fake_prepare,
            commit_skland_binding=fake_commit,
            quota_limit_for=fake_limit,
        ),
    )
    monkeypatch.setattr(handlers, "drop_qr", lambda uid, session=None: None)

    session = runtime.QrSession(uid="u1", scan_id="scan-1")
    monkeypatch.setattr(runtime, "_qr_sessions", {"u1": session})
    await handlers._qr_bind_flow(
        "u1",
        "scan-1",
        cast("Bot", object()),
        session,
        parent_id="island-id",
    )

    assert len(calls) == 2
    assert all(parent == "island-id" for _, parent in calls)
    assert {uid for uid, _ in calls} == {"u1"}


async def test_qr_flow_does_not_bind_superseded_session(monkeypatch):
    called: list[str] = []

    async def fake_bind(uid, cred):
        called.append(uid)
        return "nick"

    monkeypatch.setattr(handlers, "service", SimpleNamespace(skland_bind=fake_bind))
    session = runtime.QrSession(uid="u1", scan_id="old")
    monkeypatch.setattr(
        runtime,
        "_qr_sessions",
        {"u1": runtime.QrSession(uid="u1", scan_id="new")},
    )
    await handlers._qr_bind_flow(
        "u1",
        "old",
        cast("Bot", object()),
        session,
        parent_id=None,
    )
    assert called == []
