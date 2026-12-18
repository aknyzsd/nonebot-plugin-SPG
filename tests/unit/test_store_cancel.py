"""Store._run 被取消时仍持锁等待后台写入结束，避免 close 抢跑。"""

from __future__ import annotations

import time
import asyncio
import threading

import pytest

from nonebot_plugin_spg.store import Store


async def test_cancelled_run_keeps_lock_until_worker_finishes(workdir):
    store = Store(workdir / "cancel.sqlite3")
    await store.connect()
    started = threading.Event()
    finished = threading.Event()

    def slow(conn):
        started.set()
        time.sleep(0.2)
        finished.set()
        return 1

    task = asyncio.create_task(store._run(slow))
    assert await asyncio.to_thread(started.wait, 1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert finished.is_set()
    assert not store._lock.locked()
    await store.close()
