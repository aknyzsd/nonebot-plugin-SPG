"""service 层单测的公共工具：可控时钟与开房辅助。"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone, timedelta

from nonebot_plugin_spg.model import Difficulty, RoomStatus
from nonebot_plugin_spg.store import Store
from nonebot_plugin_spg.service import MatchService


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 11, 10, 12, 0, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs) -> None:
        self.now += timedelta(**kwargs)


async def open_room(
    env,
    uid: str = "10001",
    seats: int = 2,
    code: str = "123456",
    difficulty: Difficulty = Difficulty.RISK,
) -> int:
    """开房并确认，返回房间 id。``env`` 可以是测试环境对象或裸 service。"""
    service: MatchService = getattr(env, "service", env)
    room = await service.create_pending(uid, code, seats, difficulty)
    confirmed = await service.confirm(uid, room.id)
    assert confirmed.status is RoomStatus.OPEN
    return confirmed.id


def run_store(path, **service_kwargs) -> tuple[Store, MatchService]:
    """连接临时库并返回 (store, service)；测试结束由调用方关闭。"""
    store = Store(path)
    asyncio.run(store.connect())
    service = MatchService(store, **service_kwargs)
    return store, service
