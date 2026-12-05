"""森空岛凭证校验：用一次 cred 换取明日方舟账号标识，之后凭据即弃。

隐私边界（对应设计文档 §7.5）：

- ``verify_cred`` 只在绑定的那一刻被调用；
- 返回值只有「账号 uid + 昵称」，uid 入库前会被 service 层散列成哈希；
- cred 本体、refresh 返回的临时 token 都不落库、不进日志。

签名算法来自社区公开实现（森空岛 sign-header）：

1. POST ``/web/v1/auth/refresh``，body 为 ``{"cred": ..., "kind": 1}``，
   响应里给出新的 ``cred`` 与签名用的 ``token``；
2. 对 ``路径 + 查询串(GET) + 时间戳 + 四个请求头字段的 JSON`` 做
   HMAC-SHA256（密钥为 token），再做 MD5，得到 ``sign``；
3. 带 ``cred / sign / timestamp / platform / dId / vName`` 请求绑定列表，
   取 ``appCode == "arknights"`` 的条目。
"""

from __future__ import annotations

import hmac
import json
import time
import hashlib
from dataclasses import dataclass

import httpx

REFRESH_URL = "https://zonai.skland.com/web/v1/auth/refresh"
BINDING_PATH = "/api/v1/game/player/binding"

_ARKNIGHTS_APP_CODE = "arknights"
_TIMEOUT = httpx.Timeout(15.0)


class SklandError(Exception):
    """森空岛校验失败：凭据无效、网络错误或响应不符合预期。"""


@dataclass(slots=True)
class SklandAccount:
    """一次成功校验拿到的最小账号信息。"""

    uid: str
    nickname: str


def _md5_hex(text: str) -> str:
    return hashlib.md5(text.encode()).hexdigest()


def build_signed_headers(
    sign_token: str,
    *,
    path: str,
    query: str = "",
    cred: str,
    timestamp: str,
    platform: str = "",
    device_id: str = "",
    vname: str = "0.0.0",
) -> dict[str, str]:
    """按森空岛 sign-header 规则生成请求头。"""

    header_dict = {
        "platform": platform,
        "timestamp": str(timestamp),
        "dId": device_id,
        "vName": vname,
    }
    # 四个字段必须保持这个顺序拼接，服务端按原样校验。
    payload = json.dumps(header_dict, separators=(",", ":"))
    message = f"{path}{query}{timestamp}{payload}"
    sign = _md5_hex(
        hmac.new(sign_token.encode(), message.encode(), hashlib.sha256).hexdigest()
    )
    return {
        "cred": cred,
        "sign": sign,
        "content-type": "application/json",
        **header_dict,
    }


def _expect_ok(payload: dict[str, object], where: str) -> dict[str, object]:
    if payload.get("code") != 0:
        raise SklandError(f"skland {where} 返回 code={payload.get('code')}")
    data = payload.get("data")
    if not isinstance(data, dict):
        raise SklandError(f"skland {where} 响应缺少 data")
    return data


async def verify_cred(
    cred: str, *, client: httpx.AsyncClient | None = None
) -> SklandAccount:
    """校验 cred 并返回明日方舟账号标识；任何失败抛 ``SklandError``。"""

    cred = cred.strip()
    if not cred:
        raise SklandError("cred 为空")

    own_client = client is None
    if own_client:
        client = httpx.AsyncClient(timeout=_TIMEOUT)
    assert client is not None
    try:
        return await _verify_with(cred, client)
    finally:
        if own_client:
            await client.aclose()


async def _verify_with(cred: str, client: httpx.AsyncClient) -> SklandAccount:
    try:
        refresh = await client.post(REFRESH_URL, json={"cred": cred, "kind": 1})
    except httpx.HTTPError as error:
        raise SklandError(f"森空岛 refresh 请求失败: {error}") from error
    try:
        refresh_payload = refresh.json()
    except ValueError as error:
        raise SklandError("森空岛 refresh 响应不是 JSON") from error
    data = _expect_ok(refresh_payload, "refresh")

    new_cred = data.get("cred")
    sign_token = data.get("token")
    if (
        not isinstance(new_cred, str)
        or not isinstance(sign_token, str)
        or not sign_token
    ):
        raise SklandError("森空岛 refresh 响应缺少 cred/token")

    timestamp = str(int(time.time()))
    headers = build_signed_headers(
        sign_token,
        path=BINDING_PATH,
        cred=new_cred,
        timestamp=timestamp,
    )
    try:
        binding = await client.get(
            f"https://zonai.skland.com{BINDING_PATH}", headers=headers
        )
    except httpx.HTTPError as error:
        raise SklandError(f"森空岛 binding 请求失败: {error}") from error
    try:
        binding_payload = binding.json()
    except ValueError as error:
        raise SklandError("森空岛 binding 响应不是 JSON") from error
    data = _expect_ok(binding_payload, "binding")

    entries = data.get("list")
    if not isinstance(entries, list):
        raise SklandError("森空岛 binding 响应缺少 list")
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        if entry.get("appCode") != _ARKNIGHTS_APP_CODE:
            continue
        uid = str(entry.get("uid") or entry.get("channelMasterId") or "").strip()
        if not uid:
            continue
        nickname = str(entry.get("nick_name") or "").strip()
        return SklandAccount(uid=uid, nickname=nickname)
    raise SklandError("该森空岛账号未绑定明日方舟角色")
