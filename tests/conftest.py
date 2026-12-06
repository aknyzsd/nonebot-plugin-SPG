import os
from pathlib import Path

import nonebot
from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter

# 每个 pytest-xdist worker 用独立的 localstore 数据目录：nonebug 的
# ``nonebug_init`` 会替所有测试跑一次 lifespan，若多个 worker 共用同一个
# sqlite 文件，会同时执行迁移而报 ``table room already exists``。
_worker = os.environ.get("PYTEST_XDIST_WORKER", "main")
_data_dir = (
    Path(__file__).resolve().parents[1] / ".test-work" / f"localstore-{_worker}"
).resolve()

os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("LOCALSTORE_USE_CWD", "true")
# xdist worker 会继承 controller 的环境变量，所以这里直接覆盖而不是 setdefault。
os.environ["LOCALSTORE_DATA_DIR"] = str(_data_dir)

try:
    nonebot.get_driver()
except ValueError:
    nonebot.init(driver="~none", superusers={"10000"})

driver = nonebot.get_driver()
driver.register_adapter(OnebotV11Adapter)
nonebot.load_from_toml("pyproject.toml")
