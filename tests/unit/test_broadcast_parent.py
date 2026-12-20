"""成团广播的父会话上下文：DoDo 带 island id，OneBot 保持无 parent。"""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING, cast
from datetime import datetime, timezone

if TYPE_CHECKING:
    from nonebot.adapters import Bot

from nonebot_plugin_spg import handlers
from nonebot_plugin_spg.model import Room, Member, Difficulty, RoomStatus


class _FakeService:
    async def roster(self, room_id: int):
        return [SimpleNamespace(uid="u2", origin_parent="member-island")]


def _room() -> Room:
    now = datetime.now(timezone.utc)
    return Room(
        id=1,
        code="f46hhhd4hde3lf",
        difficulty=Difficulty.RISK,
        seats=2,
        filled=1,
        host_uid="u1",
        status=RoomStatus.OPEN,
        created_at=now,
        expires_at=now,
        origin_group="island-id",
        invite_text="invite text",
    )


async def _run_broadcasts(monkeypatch, adapter_name: str):
    calls: list[tuple[str, str | None]] = []

    async def fake_send_private(bot, uid: str, text: str, *, parent_id=None) -> bool:
        calls.append((uid, parent_id))
        return True

    monkeypatch.setattr(handlers, "send_private", fake_send_private)
    monkeypatch.setattr(handlers, "service", _FakeService())
    bot = cast(
        "Bot",
        SimpleNamespace(adapter=SimpleNamespace(get_name=lambda: adapter_name)),
    )
    room = _room()
    await handlers._broadcast(bot, room, "roster")
    await handlers._broadcast_invite(bot, room)
    return calls


async def test_dodo_broadcasts_keep_island_parent(monkeypatch):
    calls = await _run_broadcasts(monkeypatch, "DoDo")
    assert len(calls) == 4
    assert set(calls) == {("u1", "island-id"), ("u2", "member-island")}


async def test_onebot_broadcasts_keep_no_parent(monkeypatch):
    calls = await _run_broadcasts(monkeypatch, "OneBot V11")
    assert len(calls) == 4
    assert set(calls) == {("u1", None), ("u2", None)}


def test_qq_member_without_parent_does_not_fall_back_to_room_origin():
    bot = cast(
        "Bot",
        SimpleNamespace(adapter=SimpleNamespace(get_name=lambda: "QQ")),
    )
    room = _room()
    members = [
        Member(
            room_id=1,
            uid="u2",
            display_name="x",
            joined_at=room.created_at,
        )
    ]
    assert handlers._broadcast_parent_id(bot, room, "u2", members) is None
