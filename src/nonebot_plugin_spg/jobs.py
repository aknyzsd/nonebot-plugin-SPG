"""定时任务：房间过期、数据清理。"""

from __future__ import annotations

from datetime import timedelta

from nonebot import logger
from nonebot_plugin_apscheduler import scheduler

from .config import plugin_config
from .runtime import utcnow, service


@scheduler.scheduled_job("interval", seconds=60, id="spg_expire", max_instances=1)
async def _expire_rooms() -> None:
    try:
        expired = await service.expire()
        if expired:
            logger.info(f"spg: {len(expired)} 个房间过期")
        await service.store.purge(
            utcnow() - timedelta(hours=plugin_config.spg_retain_hours)
        )
    except Exception as error:
        logger.warning(f"spg: 定时任务失败 {error!r}")
