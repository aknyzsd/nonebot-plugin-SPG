"""森空岛绑定（IdentityGate）单测。

覆盖：绑定/解绑全流程、账号哈希唯一性、配额门槛（未绑定 3 次、
已绑定 6 次）、校验失败文案，以及 ``skland.verify_cred`` 的解析行为
（用 httpx.MockTransport 模拟森空岛响应，不发真实网络请求）。
"""

from __future__ import annotations

import json
import asyncio
import hashlib

import httpx
import pytest
from helpers import Clock
from helpers import open_room as _open_room

from nonebot_plugin_spg.model import SpgError, RoomStatus
from nonebot_plugin_spg.store import Store
from nonebot_plugin_spg.skland import (
    REFRESH_URL,
    BINDING_PATH,
    SklandError,
    SklandAccount,
    verify_cred,
    build_signed_headers,
)
from nonebot_plugin_spg.service import MatchService


class FakeVerifier:
    """可编程的 cred 校验器。"""

    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.calls: list[str] = []

    async def __call__(self, cred: str) -> SklandAccount:
        self.calls.append(cred)
        if self.fail:
            raise SklandError("bad cred")
        return SklandAccount(uid="sk-10086", nickname="博士")


class BindingEnv:
    def __init__(self, path, *, fail: bool = False, **overrides) -> None:
        self.clock = Clock()
        self.store = Store(path)
        asyncio.run(self.store.connect())
        self.verifier = FakeVerifier(fail=fail)
        self.service = MatchService(
            self.store,
            clock=self.clock,
            skland_verify=self.verifier,
            **overrides,
        )

    def close(self) -> None:
        asyncio.run(self.store.close())

    def run(self, coro):
        return asyncio.run(coro)


@pytest.fixture
def benv(workdir):
    instance = BindingEnv(workdir / "spg.sqlite3")
    yield instance
    instance.close()


def code_of(error: pytest.ExceptionInfo[SpgError]) -> str:
    return error.value.code


async def _consent(service, *uids: str) -> None:
    for uid in uids:
        await service.agree(uid)


async def _drain_quota(env: BindingEnv, uid: str, limit: int) -> None:
    for index in range(limit):
        host = f"900{index:02d}"
        await _consent(env.service, host)
        room_id = await _open_room(env, host, seats=1, code=f"c000{index:03d}")
        await env.service.join(uid, room_id, "队友")


# ---------------------------------------------------------------- 绑定流程


def test_bind_and_unbind(benv):
    benv.run(_consent(benv.service, "10001"))
    nickname = benv.run(benv.service.skland_bind("10001", "cred-token"))
    assert nickname == "博士"
    assert benv.verifier.calls == ["cred-token"]
    assert benv.run(benv.service.is_skland_bound("10001")) is True

    benv.run(benv.service.skland_unbind("10001"))
    assert benv.run(benv.service.is_skland_bound("10001")) is False


def test_bind_requires_consent(benv):
    with pytest.raises(SpgError) as error:
        benv.run(benv.service.skland_bind("10001", "cred-token"))
    assert code_of(error) == "error.need_consent"
    assert benv.verifier.calls == []


def test_bind_twice_rejected(benv):
    benv.run(_consent(benv.service, "10001"))
    benv.run(benv.service.skland_bind("10001", "cred-token"))
    with pytest.raises(SpgError) as error:
        benv.run(benv.service.skland_bind("10001", "cred-token"))
    assert code_of(error) == "error.skland_bind_exists"
    # 第二次没有真的去校验
    assert benv.verifier.calls == ["cred-token"]


def test_concurrent_bindings_do_not_overwrite(benv):
    async def scenario():
        await _consent(benv.service, "10001")
        started = 0
        barrier = asyncio.Event()

        async def verifier(cred):
            nonlocal started
            started += 1
            if started == 2:
                barrier.set()
            await barrier.wait()
            return SklandAccount(uid=f"sk-{cred}", nickname=cred)

        benv.service.skland_verify = verifier
        return await asyncio.gather(
            benv.service.skland_bind("10001", "cred-a"),
            benv.service.skland_bind("10001", "cred-b"),
            return_exceptions=True,
        )

    results = benv.run(scenario())
    successes = [result for result in results if isinstance(result, str)]
    failures = [result for result in results if isinstance(result, SpgError)]
    assert len(successes) == 1
    assert len(failures) == 1
    assert failures[0].code == "error.skland_bind_exists"
    winner = successes[0]
    loser = "cred-b" if winner == "cred-a" else "cred-a"
    assert (
        benv.run(benv.store.get_binding("10001"))
        == hashlib.sha256(f"sk-{winner}".encode()).hexdigest()
    )
    assert (
        benv.run(
            benv.store.hash_bound_by(hashlib.sha256(f"sk-{loser}".encode()).hexdigest())
        )
        is None
    )


def test_forget_during_verify_prevents_binding(benv):
    async def scenario():
        await _consent(benv.service, "10001")

        async def verifier(cred):
            await benv.store.forget_user("10001")
            return SklandAccount(uid="sk-delete-race", nickname="博士")

        benv.service.skland_verify = verifier
        with pytest.raises(SpgError) as error:
            await benv.service.skland_bind("10001", "cred-token")
        assert error.value.code == "error.need_consent"
        assert await benv.store.get_binding("10001") is None
        assert (
            await benv.store.hash_bound_by(
                hashlib.sha256(b"sk-delete-race").hexdigest()
            )
            is None
        )

    benv.run(scenario())


def test_one_skland_account_only_binds_one_qq(benv):
    benv.run(_consent(benv.service, "10001", "10002"))
    benv.run(benv.service.skland_bind("10001", "cred-token"))
    with pytest.raises(SpgError) as error:
        benv.run(benv.service.skland_bind("10002", "cred-token"))
    assert code_of(error) == "error.skland_account_taken"


def test_unbind_without_binding_rejected(benv):
    with pytest.raises(SpgError) as error:
        benv.run(benv.service.skland_unbind("10001"))
    assert code_of(error) == "error.skland_not_bound"


def test_verify_failure_maps_to_error(workdir):
    env = BindingEnv(workdir / "fail.sqlite3", fail=True)
    try:
        env.run(_consent(env.service, "10001"))
        with pytest.raises(SpgError) as error:
            env.run(env.service.skland_bind("10001", "cred-token"))
        assert code_of(error) == "error.skland_verify_failed"
    finally:
        env.close()


def test_forget_removes_binding(benv):
    benv.run(_consent(benv.service, "10001"))
    benv.run(benv.service.skland_bind("10001", "cred-token"))
    benv.run(benv.service.store.forget_user("10001"))
    assert benv.run(benv.service.is_skland_bound("10001")) is False


# ---------------------------------------------------------------- 配额门槛


def test_unbound_user_hits_quota_and_is_asked_to_bind(benv):
    benv.run(_consent(benv.service, "20001"))
    benv.run(_drain_quota(benv, "20001", 3))
    host = "90099"
    benv.run(_consent(benv.service, host))
    room_id = benv.run(_open_room(benv, host, seats=1, code="c999999"))
    with pytest.raises(SpgError) as error:
        benv.run(benv.service.join("20001", room_id, "队友"))
    assert code_of(error) == "error.quota_need_bind"


def test_bound_user_gets_higher_quota(benv):
    benv.run(_consent(benv.service, "20001"))
    benv.run(benv.service.skland_bind("20001", "cred-token"))
    # 绑定后额度 6 次：基础 3 次 + 绑定奖励 3 次，全部成功。
    benv.run(_drain_quota(benv, "20001", 3))
    for index in range(3):
        host = f"901{index:02d}"
        benv.run(_consent(benv.service, host))
        room_id = benv.run(_open_room(benv, host, seats=1, code=f"c99999{index}"))
        room = benv.run(benv.service.join("20001", room_id, "队友"))
        assert room.status is RoomStatus.FULL

    # 第 7 次才触发普通超限文案，不再提示绑定。
    host = "90199"
    benv.run(_consent(benv.service, host))
    room_id = benv.run(_open_room(benv, host, seats=1, code="c999996"))
    with pytest.raises(SpgError) as bound_error:
        benv.run(benv.service.join("20001", room_id, "队友"))
    assert code_of(bound_error) == "error.quota_exceeded"


def test_status_quota_limit_reflects_binding(benv):
    benv.run(_consent(benv.service, "10001"))
    status = benv.run(benv.service.status("10001"))
    assert status.quota_limit == 3
    benv.run(benv.service.skland_bind("10001", "cred-token"))
    status = benv.run(benv.service.status("10001"))
    assert status.quota_limit == 6


# ---------------------------------------------------------------- skland.py


def test_signed_headers_shape():
    headers = build_signed_headers(
        "token", path=BINDING_PATH, cred="cred", timestamp="1695184599"
    )
    assert headers["platform"] == ""
    assert headers["timestamp"] == "1695184599"
    assert headers["dId"] == ""
    assert headers["vName"] == "0.0.0"
    assert headers["cred"] == "cred"
    assert len(headers["sign"]) == 32
    # 相同输入签名必须稳定
    again = build_signed_headers(
        "token", path=BINDING_PATH, cred="cred", timestamp="1695184599"
    )
    assert again["sign"] == headers["sign"]


def _mock_skland(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def test_verify_cred_success():
    async def scenario():
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url == httpx.URL(REFRESH_URL):
                assert json.loads(request.content) == {
                    "cred": "cred-token",
                    "kind": 1,
                }
                return httpx.Response(
                    200,
                    json={"code": 0, "data": {"cred": "new", "token": "tok"}},
                )
            assert request.url.path == BINDING_PATH
            assert request.headers["cred"] == "new"
            assert "sign" in request.headers
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "data": {
                        "list": [
                            {"appCode": "monster_strike", "uid": "x"},
                            {
                                "appCode": "arknights",
                                "uid": "68463675",
                                "nick_name": "博士",
                            },
                        ]
                    },
                },
            )

        async with _mock_skland(handler) as client:
            account = await verify_cred("cred-token", client=client)
        assert account.uid == "68463675"
        assert account.nickname == "博士"

    asyncio.run(scenario())


def test_verify_cred_failures():
    async def scenario():
        def bad_code_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"code": 10001, "message": "bad cred"})

        async with _mock_skland(bad_code_handler) as client:
            with pytest.raises(SklandError):
                await verify_cred("cred-token", client=client)

        def no_arknights_handler(request: httpx.Request) -> httpx.Response:
            if request.url == httpx.URL(REFRESH_URL):
                return httpx.Response(
                    200, json={"code": 0, "data": {"cred": "new", "token": "tok"}}
                )
            return httpx.Response(200, json={"code": 0, "data": {"list": []}})

        async with _mock_skland(no_arknights_handler) as client:
            with pytest.raises(SklandError, match="明日方舟"):
                await verify_cred("cred-token", client=client)

    asyncio.run(scenario())


def test_verify_cred_rejects_empty():
    with pytest.raises(SklandError):
        asyncio.run(verify_cred("   "))
