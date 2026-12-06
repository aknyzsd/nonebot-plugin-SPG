"""单元测试的公共夹具。

纯逻辑测试不需要 NoneBot 的响应器，但插件包的 ``__init__`` 会注册它们，
所以这里不再绕过包导入，直接复用 ``tests/conftest.py`` 初始化好的环境。
"""

from __future__ import annotations

import shutil
from uuid import uuid4
from pathlib import Path

import pytest


@pytest.fixture
def workdir():
    """普通权限的临时目录。

    不用 pytest 的 ``tmp_path``：它用 ``mode=0o700`` 建目录，在受限的
    Windows 沙箱里会得到一个连自己都读不了的目录。
    """
    base = Path(__file__).resolve().parents[2] / ".test-work"
    base.mkdir(exist_ok=True)
    path = base / uuid4().hex
    path.mkdir()
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)
