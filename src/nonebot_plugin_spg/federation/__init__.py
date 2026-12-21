"""SPG-CBM/1 联邦客户端基础库。

当前模块只提供线格式、HPKE 与 HTTP 传输，不注册命令、不启动任务，也不改变
本地匹配行为。插件接入与生命周期接线在后续 PR 完成。
"""

from .http import FederationClient
from .wire import FederationError
from .crypto import (
    HPKEError,
    HPKEKeyPair,
    open_join_request,
    seal_join_request,
    open_join_response,
    seal_join_response,
)

__all__ = [
    "FederationClient",
    "FederationError",
    "HPKEError",
    "HPKEKeyPair",
    "open_join_request",
    "open_join_response",
    "seal_join_request",
    "seal_join_response",
]
