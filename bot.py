"""本地调试入口：``python bot.py``。

只在开发时使用；插件发布不依赖这个文件。
配置读取顺序与 NoneBot 文档一致：先 ``.env``，再 ``.env.{ENVIRONMENT}``，
后者覆盖前者。``ENVIRONMENT=test`` 时会读到 ``.env.test``，其中
``LOCALSTORE_USE_CWD=true`` 让 sqlite 落在工作区的 ``data/`` 下，
避免写用户目录（受限环境里那里写不进去）。
"""

import os

import nonebot
from nonebot.adapters.onebot.v11 import Adapter as OneBotV11Adapter


def main() -> None:
    env = os.getenv("ENVIRONMENT", "prod")
    nonebot.init(_env_file=(".env", f".env.{env}"))
    driver = nonebot.get_driver()
    driver.register_adapter(OneBotV11Adapter)
    nonebot.load_from_toml("pyproject.toml")
    nonebot.run()


if __name__ == "__main__":
    main()
