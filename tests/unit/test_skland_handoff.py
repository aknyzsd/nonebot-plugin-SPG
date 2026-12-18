"""扫码绑定后台通知保留发起私聊的路由上下文。"""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING, cast
from contextlib import asynccontextmanager

if TYPE_CHECKING:
    from nonebot.adapters import Bot

from nonebot_plugin_spg import runtime, handlers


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

    async def fake_bind(uid, cred):
        return "nick"

    async def fake_limit(uid):
        return 6

    monkeypatch.setattr(handlers, "send_private", fake_send_private)
    monkeypatch.setattr(handlers, "new_client", _client)
    monkeypatch.setattr(handlers, "complete_scan_login", fake_complete)
    monkeypatch.setattr(
        handlers,
        "service",
        SimpleNamespace(
            skland_bind=fake_bind,
            quota_limit_for=fake_limit,
        ),
    )
    monkeypatch.setattr(handlers, "drop_qr", lambda uid, session=None: None)

    session = runtime.QrSession(uid="u1", scan_id="scan-1")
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
