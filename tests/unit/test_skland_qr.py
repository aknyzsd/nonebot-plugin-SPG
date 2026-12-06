"""森空岛扫码登录单测（httpx.MockTransport，不发真实网络请求）。

覆盖：创建扫码会话、状态轮询（等待/确认）、scanCode → token →
OAuth2 → cred 全链、complete_scan_login 的轮询与超时、嵌套
bindingList 的解析，以及二维码 PNG 渲染。
"""

from __future__ import annotations

import asyncio

import httpx
import pytest

from nonebot_plugin_spg.skland import (
    GRANT_URL,
    SCAN_TOKEN_URL,
    SCAN_CREATE_URL,
    CRED_BY_CODE_URL,
    SklandError,
    qr_link,
    verify_cred,
    scan_login_code,
    create_scan_login,
    cred_by_scan_code,
    complete_scan_login,
)
from nonebot_plugin_spg.qrrender import render_qr_png

BINDING_PATH = "/api/v1/game/player/binding"


class ScanFlow:
    """可编程的扫码登录流程。"""

    def __init__(self, *, confirm_after: int = 1, expire: bool = False) -> None:
        self.confirm_after = confirm_after
        self.expire = expire
        self.polls = 0
        self.bodies: list[object] = []

    async def handler(self, request: httpx.Request) -> httpx.Response:
        url = request.url
        if url == httpx.URL(SCAN_CREATE_URL):
            assert json_body(request) == {"appCode": "4ca99fa6b56cc2ba"}
            return ok({"scanId": "scan-1"})
        if url.path == "/general/v1/scan_status":
            self.polls += 1
            if self.expire:
                return hg_error("二维码已过期")
            if self.polls <= self.confirm_after:
                return hg_error("等待扫码")
            return ok({"scanCode": "sc-9"})
        if url == httpx.URL(SCAN_TOKEN_URL):
            assert json_body(request) == {"scanCode": "sc-9"}
            return ok({"token": "hg-token"})
        if url == httpx.URL(GRANT_URL):
            assert json_body(request) == {
                "appCode": "4ca99fa6b56cc2ba",
                "token": "hg-token",
                "type": 0,
            }
            return ok({"code": "grant-code"})
        if url == httpx.URL(CRED_BY_CODE_URL):
            assert json_body(request) == {"code": "grant-code", "kind": 1}
            # zonai 接口实际返回 code/message（森空岛风格），不是 status/msg
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "message": "OK",
                    "data": {"cred": "final-cred", "userId": "8001"},
                },
            )
        if "generate_cred_by_code" in url.path:
            # web/v1 回落端点
            assert json_body(request) == {"code": "grant-code", "kind": 1}
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "message": "OK",
                    "data": {"cred": "final-cred", "userId": "8001"},
                },
            )
        if url == httpx.URL("https://zonai.skland.com/web/v1/auth/refresh"):
            return skland_ok({"cred": "new", "token": "tok"})
        if url.path == BINDING_PATH:
            self.bodies.append(dict(request.headers))
            return skland_ok(
                {
                    "list": [
                        {
                            "appCode": "arknights",
                            "defaultUid": "68463675",
                            "bindingList": [
                                {
                                    "uid": "68463675",
                                    "nickName": "博士",
                                    "isDefault": True,
                                    "isDelete": False,
                                },
                                {
                                    "uid": "1",
                                    "nickName": "小号",
                                    "isDelete": True,
                                },
                            ],
                        }
                    ]
                }
            )
        raise AssertionError(f"未知请求 {url}")


def json_body(request: httpx.Request) -> object:
    import json

    return json.loads(request.content)


def ok(data: dict) -> httpx.Response:
    return httpx.Response(
        200, json={"status": 0, "type": "A", "msg": "OK", "data": data}
    )


def hg_error(msg: str) -> httpx.Response:
    return httpx.Response(200, json={"status": 1, "type": "A", "msg": msg})


def skland_ok(data: dict) -> httpx.Response:
    return httpx.Response(200, json={"code": 0, "message": "OK", "data": data})


def client_of(flow: ScanFlow) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(flow.handler))


def test_qr_link_format():
    assert qr_link("scan-1") == "hypergryph://scan_login?scanId=scan-1"


def test_create_and_poll():
    async def scenario():
        flow = ScanFlow()
        async with client_of(flow) as client:
            scan_id = await create_scan_login(client)
            assert scan_id == "scan-1"
            assert await scan_login_code(scan_id, client) is None
            assert await scan_login_code(scan_id, client) == "sc-9"

    asyncio.run(scenario())


def test_cred_by_scan_code_chain():
    async def scenario():
        flow = ScanFlow()
        async with client_of(flow) as client:
            cred = await cred_by_scan_code("sc-9", client)
        assert cred == "final-cred"

    asyncio.run(scenario())


def test_complete_scan_login_polls_then_returns_cred():
    async def scenario():
        flow = ScanFlow(confirm_after=2)
        scanned: list[bool] = []

        async def on_scanned() -> None:
            scanned.append(True)

        async with client_of(flow) as client:
            cred = await complete_scan_login(
                "scan-1", interval=0.01, timeout=5, on_scanned=on_scanned, client=client
            )
        assert cred == "final-cred"
        assert scanned == [True]

    asyncio.run(scenario())


def test_complete_scan_login_timeout():
    async def scenario():
        flow = ScanFlow(expire=True)
        async with client_of(flow) as client:
            with pytest.raises(SklandError, match="二维码已过期"):
                await complete_scan_login(
                    "scan-1", interval=0.01, timeout=0.05, client=client
                )

    asyncio.run(scenario())


def test_verify_cred_reads_nested_binding_list():
    async def scenario():
        flow = ScanFlow()
        async with client_of(flow) as client:
            account = await verify_cred("cred-token", client=client)
        assert account.uid == "68463675"
        assert account.nickname == "博士"

    asyncio.run(scenario())


def test_verify_cred_falls_back_to_api_refresh():
    """web refresh 挂掉时回落 GET /api/v1/auth/refresh，cred 保持不变。"""

    async def scenario():
        seen_cred_headers: list[str] = []
        refresh_attempts: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            url = request.url
            if url == httpx.URL("https://zonai.skland.com/web/v1/auth/refresh"):
                refresh_attempts.append("web")
                return httpx.Response(500)
            if url == httpx.URL("https://zonai.skland.com/api/v1/auth/refresh"):
                refresh_attempts.append("api")
                return skland_ok({"token": "tok2"})
            if url.path == BINDING_PATH:
                seen_cred_headers.append(request.headers.get("cred") or "")
                return skland_ok(
                    {
                        "list": [
                            {
                                "appCode": "arknights",
                                "uid": "68463675",
                                "nickName": "博士",
                            }
                        ]
                    }
                )
            raise AssertionError(f"未知请求 {url}")

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            account = await verify_cred("cred-token", client=client)
        assert account.uid == "68463675"
        assert refresh_attempts == ["web", "api"]
        assert seen_cred_headers == ["cred-token"]

    asyncio.run(scenario())


def test_render_qr_png():
    png = render_qr_png(qr_link("scan-1"))
    assert png is not None
    assert png[:8] == b"\x89PNG\r\n\x1a\n"


def test_cred_falls_back_to_web_endpoint():
    """api/v1 拒绝时回落 web/v1；错误信息取 message 字段。"""

    async def scenario():
        attempts: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            attempts.append(request.url.path)
            if request.url == httpx.URL(SCAN_TOKEN_URL):
                return ok({"token": "hg-token"})
            if request.url == httpx.URL(GRANT_URL):
                return ok({"code": "grant-code"})
            if "generate_cred_by_code" in request.url.path:
                if request.url.path.startswith("/api/v1"):
                    return httpx.Response(
                        200, json={"code": 1, "message": "INVALID", "data": None}
                    )
                return httpx.Response(
                    200,
                    json={"code": 0, "message": "OK", "data": {"cred": "web-cred"}},
                )
            raise AssertionError(f"未知请求 {request.url}")

        async with client_of(ScanFlow()) as client:
            pass
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            cred = await cred_by_scan_code("sc-9", client)
        assert cred == "web-cred"
        assert len([p for p in attempts if "generate_cred_by_code" in p]) == 2

    asyncio.run(scenario())
