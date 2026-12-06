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
from collections.abc import Callable, Awaitable

import httpx

REFRESH_URL = "https://zonai.skland.com/web/v1/auth/refresh"
API_REFRESH_URL = "https://zonai.skland.com/api/v1/auth/refresh"
BINDING_PATH = "/api/v1/game/player/binding"

# 鹰角通行证扫码登录（内容来源：hypergryph://scan_login?scanId=...）
SKLAND_APP_CODE = "4ca99fa6b56cc2ba"
SCAN_CREATE_URL = "https://as.hypergryph.com/general/v1/gen_scan/login"
SCAN_STATUS_URL = "https://as.hypergryph.com/general/v1/scan_status"
SCAN_TOKEN_URL = "https://as.hypergryph.com/user/auth/v1/token_by_scan_code"
GRANT_URL = "https://as.hypergryph.com/user/oauth2/v2/grant"
CRED_BY_CODE_URL = "https://zonai.skland.com/api/v1/user/auth/generate_cred_by_code"

_ARKNIGHTS_APP_CODE = "arknights"
_TIMEOUT = httpx.Timeout(15.0)


def new_client() -> httpx.AsyncClient:
    """供调用方复用的客户端（如扫码轮询期间共用连接池）。"""
    return httpx.AsyncClient(timeout=_TIMEOUT)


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
    new_cred, sign_token = await _refresh_sign_token(cred, client)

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
        # 新版结构是 list[].bindingList[]（一个游戏可绑多个角色），旧版是扁平条目。
        candidates = entry.get("bindingList")
        if not isinstance(candidates, list) or not candidates:
            candidates = [entry]
        default_uid = str(entry.get("defaultUid") or "")
        chosen: dict[str, object] | None = None
        fallback: dict[str, object] | None = None
        for role in candidates:
            if not isinstance(role, dict):
                continue
            uid = str(role.get("uid") or "").strip()
            if not uid:
                continue
            if role.get("isDelete"):
                continue
            fallback = fallback or role
            if default_uid and uid == default_uid:
                chosen = role
        role = chosen or fallback
        if role is None:
            continue
        uid = str(role.get("uid") or "").strip()
        nickname = str(role.get("nickName") or role.get("nick_name") or "").strip()
        if uid:
            return SklandAccount(uid=uid, nickname=nickname)
    raise SklandError("该森空岛账号未绑定明日方舟角色")


# ---------------------------------------------------------------- 扫码登录


def qr_link(scan_id: str) -> str:
    """二维码里编码的深链，鹰角/森空岛 App 扫码后跳转确认。"""
    return f"hypergryph://scan_login?scanId={scan_id}"


async def _refresh_sign_token(cred: str, client: httpx.AsyncClient) -> tuple[str, str]:
    """换取签名 token；兼容社区两种 refresh 实现。

    - POST ``/web/v1/auth/refresh``（body 带 cred）：返回新 cred + token；
    - GET ``/api/v1/auth/refresh``（header 带 cred）：只返回 token，cred 不变。
    """

    def _token_from(data: dict[str, object]) -> str | None:
        token = data.get("token")
        return token.strip() if isinstance(token, str) and token.strip() else None

    try:
        response = await client.post(REFRESH_URL, json={"cred": cred, "kind": 1})
        payload = response.json()
        if isinstance(payload, dict) and _token_from_data(payload) is not None:
            data = payload.get("data")
            assert isinstance(data, dict)
            new_cred = data.get("cred")
            return (
                (
                    new_cred.strip()
                    if isinstance(new_cred, str) and new_cred.strip()
                    else cred
                ),
                str(_token_from_data(payload)),
            )
    except (httpx.HTTPError, ValueError):
        pass

    # 回落：GET /api/v1/auth/refresh，cred 放请求头
    response = await client.get(API_REFRESH_URL, headers={"cred": cred})
    try:
        payload = response.json()
    except ValueError as error:
        raise SklandError("森空岛 refresh 响应不是 JSON") from error
    if not (isinstance(payload, dict) and _token_from_data(payload)):
        raise SklandError("森空岛 refresh 响应缺少 token")
    return cred, str(_token_from_data(payload))


def _token_from_data(payload: dict[str, object]) -> str | None:
    data = payload.get("data")
    if not isinstance(data, dict):
        return None
    token = data.get("token")
    if isinstance(token, str) and token.strip():
        return token.strip()
    return None


def _hg_expect_ok(payload: dict[str, object], where: str) -> dict[str, object]:
    status = payload.get("status")
    if status != 0:
        raise SklandError(f"森空岛扫码 {where} 失败: {payload.get('msg')}")
    data = payload.get("data")
    if not isinstance(data, dict):
        raise SklandError(f"森空岛扫码 {where} 响应缺少 data")
    return data


def _skland_expect_ok(payload: dict[str, object]) -> dict[str, object]:
    """森空岛 zonai 接口用 code/message；兼容通行证的 status/msg。"""
    ok = payload.get("code") == 0 or payload.get("status") == 0
    if not ok:
        message = payload.get("message") or payload.get("msg") or "未知错误"
        raise SklandError(f"森空岛扫码换取 cred 失败: {message}")
    data = payload.get("data")
    if not isinstance(data, dict):
        raise SklandError("森空岛扫码换取 cred 响应缺少 data")
    return data


async def _fetch_cred(client: httpx.AsyncClient, grant_code: str) -> dict[str, object]:
    """generate_cred_by_code：先试 api/v1，失败回落到 web/v1。"""

    payload: dict[str, object] | None = None
    last_error: SklandError | None = None
    for path in (
        "/api/v1/user/auth/generate_cred_by_code",
        "/web/v1/user/auth/generate_cred_by_code",
    ):
        try:
            response = await client.post(
                f"https://zonai.skland.com{path}",
                json={"code": grant_code, "kind": 1},
            )
            result = response.json()
        except (httpx.HTTPError, ValueError) as error:
            last_error = SklandError(f"森空岛扫码换取 cred 请求失败: {error}")
            continue
        if not isinstance(result, dict):
            last_error = SklandError("森空岛扫码换取 cred 响应不是 JSON 对象")
            continue
        payload = result
        try:
            return _skland_expect_ok(payload)
        except SklandError as error:
            # 响应格式合法但被拒绝（如 code != 0）时，换端点再试一次。
            last_error = error
            continue
    raise last_error or SklandError("森空岛扫码换取 cred 失败")


async def _hg_request(
    coro_factory: Callable[[], Awaitable[httpx.Response]], where: str
) -> dict[str, object]:
    try:
        response = await coro_factory()
    except httpx.HTTPError as error:
        raise SklandError(f"森空岛扫码 {where} 请求失败: {error}") from error
    try:
        payload: dict[str, object] = response.json()
    except ValueError as error:
        raise SklandError(f"森空岛扫码 {where} 响应不是 JSON") from error
    return _hg_expect_ok(payload, where)


async def create_scan_login(client: httpx.AsyncClient | None = None) -> str:
    """生成一个扫码会话，返回 scanId。"""

    own_client = client is None
    if own_client:
        client = httpx.AsyncClient(timeout=_TIMEOUT)
    assert client is not None
    try:
        data = await _hg_request(
            lambda: client.post(SCAN_CREATE_URL, json={"appCode": SKLAND_APP_CODE}),
            "创建二维码",
        )
    finally:
        if own_client:
            await client.aclose()
    scan_id = str(data.get("scanId") or "").strip()
    if not scan_id:
        raise SklandError("森空岛扫码创建响应缺少 scanId")
    return scan_id


async def scan_login_code(
    scan_id: str, client: httpx.AsyncClient | None = None
) -> str | None:
    """查询扫码状态；用户确认后返回 scanCode，等待中返回 None。"""

    own_client = client is None
    if own_client:
        client = httpx.AsyncClient(timeout=_TIMEOUT)
    assert client is not None
    try:
        try:
            response = await client.get(SCAN_STATUS_URL, params={"scanId": scan_id})
        except httpx.HTTPError as error:
            raise SklandError(f"森空岛扫码状态请求失败: {error}") from error
        try:
            payload: dict[str, object] = response.json()
        except ValueError as error:
            raise SklandError("森空岛扫码状态响应不是 JSON") from error
    finally:
        if own_client:
            await client.aclose()
    if payload.get("status") != 0:
        return None  # 等待扫码 / 等待确认
    data = payload.get("data")
    if not isinstance(data, dict):
        return None
    code = str(data.get("scanCode") or "").strip()
    return code or None


async def cred_by_scan_code(
    scan_code: str, client: httpx.AsyncClient | None = None
) -> str:
    """scanCode → 通行证 token → OAuth2 code → 森空岛 cred。"""

    own_client = client is None
    if own_client:
        client = httpx.AsyncClient(timeout=_TIMEOUT)
    assert client is not None
    try:
        data = await _hg_request(
            lambda: client.post(SCAN_TOKEN_URL, json={"scanCode": scan_code}),
            "换取 token",
        )
        hg_token = str(data.get("token") or "").strip()
        if not hg_token:
            raise SklandError("扫码响应缺少 token")

        data = await _hg_request(
            lambda: client.post(
                GRANT_URL,
                json={"appCode": SKLAND_APP_CODE, "token": hg_token, "type": 0},
            ),
            "OAuth2 授权",
        )
        grant_code = str(data.get("code") or "").strip()
        if not grant_code:
            raise SklandError("OAuth2 授权响应缺少 code")

        data = await _fetch_cred(client, grant_code)
        cred = str(data.get("cred") or "").strip()
        if not cred:
            raise SklandError("cred 响应缺少 cred 字段")
        return cred
    finally:
        if own_client:
            await client.aclose()


async def complete_scan_login(
    scan_id: str,
    *,
    interval: float = 2.0,
    timeout: float = 150.0,
    on_scanned: Callable[[], Awaitable[None]] | None = None,
    client: httpx.AsyncClient | None = None,
) -> str:
    """轮询扫码状态直到确认，返回可直接使用的森空岛 cred。"""

    import asyncio

    deadline = time.monotonic() + timeout
    notified = False
    while time.monotonic() < deadline:
        code = await scan_login_code(scan_id, client)
        if code is not None:
            if on_scanned is not None and not notified:
                notified = True
                await on_scanned()
            return await cred_by_scan_code(code, client)
        await asyncio.sleep(interval)
    raise SklandError("二维码已过期，请重新发送「卫戍 绑定」")
