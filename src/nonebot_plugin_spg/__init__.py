from nonebot import logger, require, get_driver
from nonebot.plugin import PluginMetadata, inherit_supported_adapters

require("nonebot_plugin_uninfo")
require("nonebot_plugin_alconna")
require("nonebot_plugin_localstore")
require("nonebot_plugin_apscheduler")

from .config import Config

__plugin_meta__ = PluginMetadata(
    name="卫戍协议找队友",
    description="私聊匹配官服「卫戍协议」联合模拟队友，交换联系方式",
    usage="私聊发送「卫戍 帮助」查看用法",
    type="application",
    homepage="https://github.com/aknyzsd/nonebot-plugin-SPG",
    config=Config,
    supported_adapters=inherit_supported_adapters(
        "nonebot_plugin_alconna", "nonebot_plugin_uninfo"
    ),
    extra={"author": "aknyzsd <aknyzsd@outlook.com>"},
)

from .runtime import service, cancel_all_qr

_driver = get_driver()


@_driver.on_startup
async def _startup() -> None:
    await service.store.connect()
    closed = await service.reconcile_consent_version()
    if closed:
        logger.info(f"spg: 已关闭 {closed} 个旧同意版本的活跃房间")
    logger.info("spg: 匹配服务已启动")


@_driver.on_shutdown
async def _shutdown() -> None:
    cancel_all_qr()
    await service.store.close()


from . import jobs as _jobs  # noqa: F401  (导入即注册定时任务)
from . import handlers as _handlers  # noqa: F401  (导入即注册响应器)
