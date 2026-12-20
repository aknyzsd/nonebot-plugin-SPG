from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest
from helpers import Clock
from helpers import open_room as _open_room

from nonebot_plugin_spg.model import (
    Room,
    SpgError,
    Difficulty,
    RoomStatus,
    ReportReason,
)
from nonebot_plugin_spg.store import Store
from nonebot_plugin_spg.service import CONSENT_VERSION, MatchService


class Env:
    """一个测试用的最小环境：临时 SQLite + 可控时钟。"""

    def __init__(self, path, **overrides) -> None:
        self.clock = Clock()
        self.store = Store(path)
        asyncio.run(self.store.connect())
        self.service = MatchService(self.store, clock=self.clock, **overrides)

    def close(self) -> None:
        asyncio.run(self.store.close())

    def run(self, coro):
        return asyncio.run(coro)


@pytest.fixture
def env(workdir):
    instance = Env(workdir / "spg.sqlite3")
    yield instance
    instance.close()


def code_of(error: pytest.ExceptionInfo[SpgError]) -> str:
    return error.value.code


async def _consent(env, *uids: str) -> None:
    for uid in uids:
        await env.service.agree(uid)


# ---------------------------------------------------------------- 校验


def test_code_and_seats_validation(env):
    env.run(_consent(env, "10001"))
    with pytest.raises(SpgError) as error:
        env.run(env.service.create_pending("10001", "abc", 2, Difficulty.RISK))
    assert code_of(error) == "error.bad_code"

    with pytest.raises(SpgError) as error:
        env.run(env.service.create_pending("10001", "123456", 4, Difficulty.RISK))
    assert code_of(error) == "error.bad_seats"


def test_consent_required(env):
    with pytest.raises(SpgError) as error:
        env.run(env.service.create_pending("10001", "123456", 2, Difficulty.RISK))
    assert code_of(error) == "error.need_consent"


def test_invite_code_and_display_label_roundtrip(env):
    env.run(_consent(env, "10001"))
    room = env.run(
        env.service.create_pending(
            "10001",
            "f46hhhd4hde3lf",
            2,
            Difficulty.RISK,
            difficulty_text="险境模拟",
            invite_text="[f46hhhd4hde3lf]一只沙貂邀请你加入卫戍协议:规程【险境模拟】",
        )
    )
    loaded = env.run(env.store.get_room(room.id))
    assert loaded is not None
    assert loaded.code == "f46hhhd4hde3lf"
    assert loaded.difficulty_text == "险境模拟"
    assert loaded.difficulty_display == "险境模拟"
    assert loaded.invite_text == (
        "[f46hhhd4hde3lf]一只沙貂邀请你加入卫戍协议:规程【险境模拟】"
    )


def test_code_lookup_is_case_insensitive(env):
    env.run(_consent(env, "10001"))
    room = env.run(env.service.create_pending("10001", "AbCd1234", 2, Difficulty.RISK))
    found = env.run(env.store.find_active_by_code("abcd1234"))
    assert found is not None
    assert found.id == room.id


def test_same_code_cannot_be_opened_twice(env):
    env.run(_consent(env, "10001", "10002"))
    env.run(env.service.create_pending("10001", "AbCd1234", 2, Difficulty.RISK))
    with pytest.raises(SpgError) as error:
        env.run(env.service.create_pending("10002", "abcd1234", 2, Difficulty.RISK))
    assert code_of(error) == "error.code_in_use"


def test_force_close_removes_room_from_pool(env):
    env.run(_consent(env, "10001"))
    room = env.run(
        env.service.create_pending("10001", "f46hhhd4hde3lf", 2, Difficulty.RISK)
    )
    env.run(env.service.confirm("10001", room.id))
    assert env.run(env.store.find_active_by_code("f46hhhd4hde3lf")) is not None

    env.run(env.service.close("10001", room.id, force=True))

    assert env.run(env.store.find_active_by_code("f46hhhd4hde3lf")) is None
    assert env.run(env.store.list_open()) == []


def test_confirm_then_quota(env):
    env.run(_consent(env, "10001"))
    room = env.run(env.service.create_pending("10001", "123456", 2, Difficulty.RISK))
    assert room.status is RoomStatus.PENDING
    assert env.run(env.service.quota_used("10001")) == 0

    confirmed = env.run(env.service.confirm("10001", room.id))
    assert confirmed.status is RoomStatus.OPEN
    assert env.run(env.service.quota_used("10001")) == 1


def test_confirm_persists_room_ttl_expiry(env):
    env.run(_consent(env, "10001"))
    room = env.run(env.service.create_pending("10001", "123456", 2, Difficulty.RISK))
    confirmed = env.run(env.service.confirm("10001", room.id))
    assert confirmed.expires_at == env.clock.now + env.service.room_ttl


def test_confirm_rejected_after_pending_deadline(env):
    env.run(_consent(env, "10001"))
    room = env.run(env.service.create_pending("10001", "123456", 2, Difficulty.RISK))
    env.clock.advance(minutes=6)
    with pytest.raises(SpgError) as error:
        env.run(env.service.confirm("10001", room.id))
    assert code_of(error) == "error.not_pending"
    assert env.run(env.service.quota_used("10001")) == 0


def test_confirm_requires_current_consent(env):
    env.run(_consent(env, "10001"))
    room = env.run(env.service.create_pending("10001", "123456", 2, Difficulty.RISK))
    env.run(env.store.forget_user("10001"))
    with pytest.raises(SpgError) as error:
        env.run(env.service.confirm("10001", room.id))
    assert code_of(error) == "error.need_consent"
    assert env.run(env.service.quota_used("10001")) == 0
    after = env.run(env.store.get_room(room.id))
    assert after is not None
    assert after.status is RoomStatus.PENDING


def test_cancel_pending_closes_unconfirmed_room(env):
    env.run(_consent(env, "10001"))
    room = env.run(env.service.create_pending("10001", "123456", 2, Difficulty.RISK))

    assert env.run(env.service.cancel_pending("10001", room.id)) is True
    closed = env.run(env.store.get_room(room.id))
    assert closed is not None
    assert closed.status is RoomStatus.CLOSED


def test_cancel_pending_does_not_close_confirmed_room(env):
    env.run(_consent(env, "10001"))
    room = env.run(env.service.create_pending("10001", "123456", 2, Difficulty.RISK))
    env.run(env.service.confirm("10001", room.id))

    assert env.run(env.service.cancel_pending("10001", room.id)) is False
    after = env.run(env.store.get_room(room.id))
    assert after is not None
    assert after.status is RoomStatus.OPEN
    assert env.run(env.service.quota_used("10001")) == 1


def test_open_pending_does_not_reopen_closed_room(env):
    env.run(_consent(env, "10001"))
    room = env.run(env.service.create_pending("10001", "123456", 2, Difficulty.RISK))
    assert env.run(env.service.cancel_pending("10001", room.id)) is True

    assert (
        env.run(env.store.open_pending(room.id, env.clock.now, env.clock.now)) is False
    )
    after = env.run(env.store.get_room(room.id))
    assert after is not None
    assert after.status is RoomStatus.CLOSED


def test_pending_is_exclusive(env):
    env.run(_consent(env, "10001"))
    env.run(env.service.create_pending("10001", "123456", 2, Difficulty.RISK))
    with pytest.raises(SpgError) as error:
        env.run(env.service.create_pending("10001", "654321", 2, Difficulty.RISK))
    assert code_of(error) == "error.pending_exists"


def test_duplicate_code_rejected(env):
    env.run(_consent(env, "10001", "10002"))
    env.run(_open_room(env, "10001"))
    with pytest.raises(SpgError) as error:
        env.run(env.service.create_pending("10002", "123456", 2, Difficulty.RISK))
    assert code_of(error) == "error.code_in_use"


# ---------------------------------------------------------------- 报名


def test_join_and_full(env):
    env.run(_consent(env, "10001", "10002"))
    room_id = env.run(_open_room(env, "10001", seats=1))
    room = env.run(env.service.join("10002", room_id, "凯尔希"))
    assert room.status is RoomStatus.FULL
    assert room.filled == 1
    assert env.run(env.service.quota_used("10002")) == 1

    members = env.run(env.service.roster(room_id))
    assert [member.uid for member in members] == ["10002"]


def test_join_stores_origin_parent(env):
    env.run(_consent(env, "10001", "10002"))
    room_id = env.run(_open_room(env, "10001", seats=2))
    env.run(env.service.join("10002", room_id, "凯尔希", origin_parent="island-id"))
    members = env.run(env.service.roster(room_id))
    assert members[0].origin_parent == "island-id"


def test_join_own_room_rejected(env):
    env.run(_consent(env, "10001"))
    room_id = env.run(_open_room(env, "10001"))
    with pytest.raises(SpgError) as error:
        env.run(env.service.join("10001", room_id, "阿米娅"))
    assert code_of(error) == "error.join_own"


def test_join_rejects_other_namespace(env):
    env.run(_consent(env, "OneBot V11|10001", "Telegram|10002"))
    room = env.run(
        env.service.create_pending("OneBot V11|10001", "123456", 2, Difficulty.RISK)
    )
    env.run(env.service.confirm("OneBot V11|10001", room.id))
    with pytest.raises(SpgError) as error:
        env.run(env.service.join("Telegram|10002", room.id, "x"))
    assert code_of(error) == "error.room_not_open"


def test_same_code_rejected_across_namespaces(env):
    env.run(_consent(env, "OneBot V11|10001", "Telegram|10002"))
    env.run(
        env.service.create_pending("OneBot V11|10001", "123456", 2, Difficulty.RISK)
    )
    with pytest.raises(SpgError) as error:
        env.run(
            env.service.create_pending("Telegram|10002", "123456", 2, Difficulty.RISK)
        )
    assert code_of(error) == "error.code_in_use"


def test_list_open_filters_namespace(env):
    env.run(_consent(env, "OneBot V11|10001", "Telegram|10002"))
    onebot = env.run(
        env.service.create_pending("OneBot V11|10001", "1234", 2, Difficulty.RISK)
    )
    env.run(env.service.confirm("OneBot V11|10001", onebot.id))
    telegram = env.run(
        env.service.create_pending("Telegram|10002", "5678", 2, Difficulty.RISK)
    )
    env.run(env.service.confirm("Telegram|10002", telegram.id))

    opens = env.run(env.service.list_open(namespace="OneBot V11"))
    assert [room.id for room in opens] == [onebot.id]


def test_stale_consent_room_not_joinable_and_reconciled(env):
    env.run(_consent(env, "10001", "10002"))
    now = env.clock.now
    stale_id = env.run(
        env.store.add_room(
            Room(
                id=0,
                code="9999",
                difficulty=Difficulty.RISK,
                seats=2,
                filled=0,
                host_uid="10001",
                status=RoomStatus.OPEN,
                created_at=now,
                expires_at=now + timedelta(minutes=30),
                consent_version="old",
            )
        )
    )
    with pytest.raises(SpgError) as error:
        env.run(env.service.join("10002", stale_id, "x"))
    assert code_of(error) == "error.room_not_open"
    after = env.run(env.store.get_room(stale_id))
    assert after is not None
    assert after.status is RoomStatus.CLOSED

    stale_pending = env.run(
        env.store.add_room(
            Room(
                id=0,
                code="old1",
                difficulty=Difficulty.RISK,
                seats=2,
                filled=0,
                host_uid="10001",
                status=RoomStatus.PENDING,
                created_at=now,
                expires_at=now + timedelta(minutes=5),
                consent_version="old",
            )
        )
    )
    assert env.run(env.service.reconcile_consent_version()) == 1
    pending_after = env.run(env.store.get_room(stale_pending))
    assert pending_after is not None
    assert pending_after.status is RoomStatus.CLOSED


def test_join_twice_rejected(env):
    env.run(_consent(env, "10001", "10002"))
    room_id = env.run(_open_room(env, "10001", seats=3))
    env.run(env.service.join("10002", room_id, "凯尔希"))
    with pytest.raises(SpgError) as error:
        env.run(env.service.join("10002", room_id, "凯尔希"))
    assert code_of(error) == "error.already_joined"


def test_leave_reopens_room(env):
    env.run(_consent(env, "10001", "10002"))
    room_id = env.run(_open_room(env, "10001", seats=1))
    env.run(env.service.join("10002", room_id, "凯尔希"))
    room = env.run(env.service.leave("10002", room_id))
    assert room.status is RoomStatus.OPEN
    assert room.filled == 0


def test_seats_zero_rejects_join(env):
    env.run(_consent(env, "10001", "10002"))
    room_id = env.run(_open_room(env, "10001", seats=0))
    with pytest.raises(SpgError) as error:
        env.run(env.service.join("10002", room_id, "凯尔希"))
    assert code_of(error) == "error.no_seat"


# ---------------------------------------------------------------- 配额


def test_quota_blocks_fourth_match(env):
    env.run(_consent(env, *[f"2000{i}" for i in range(1, 8)]))
    for index in range(1, 4):
        host = f"3000{index}"
        env.run(_consent(env, host))
        room_id = env.run(_open_room(env, host, seats=1, code=f"40000{index}"))
        env.run(env.service.join("20001", room_id, "队友"))

    assert env.run(env.service.quota_used("20001")) == 3
    host = "30009"
    env.run(_consent(env, host))
    room_id = env.run(_open_room(env, host, seats=1, code="49999"))
    with pytest.raises(SpgError) as error:
        env.run(env.service.join("20001", room_id, "队友"))
    assert code_of(error) == "error.quota_exceeded"


def test_quota_window_expires(env):
    env.run(_consent(env, "10001"))
    env.run(_open_room(env, "10001"))
    assert env.run(env.service.quota_used("10001")) == 1
    env.clock.advance(hours=1, seconds=1)
    assert env.run(env.service.quota_used("10001")) == 0


def test_close_refunds_within_window(env):
    env.run(_consent(env, "10001"))
    room_id = env.run(_open_room(env, "10001"))
    env.clock.advance(minutes=3)
    env.run(env.service.close("10001", room_id))
    assert env.run(env.service.quota_used("10001")) == 0


def test_close_after_window_keeps_quota(env):
    env.run(_consent(env, "10001"))
    room_id = env.run(_open_room(env, "10001"))
    env.clock.advance(minutes=11)
    env.run(env.service.close("10001", room_id))
    assert env.run(env.service.quota_used("10001")) == 1


# ---------------------------------------------------------------- 上报


def test_report_requires_member(env):
    env.run(_consent(env, "10001", "10002", "10003"))
    room_id = env.run(_open_room(env, "10001", seats=2))
    with pytest.raises(SpgError) as error:
        env.run(env.service.report("10002", room_id, ReportReason.INVALID_CODE))
    assert code_of(error) == "error.not_member"


def test_report_sets_reported_and_is_idempotent(env):
    env.run(_consent(env, "10001", "10002"))
    room_id = env.run(_open_room(env, "10001", seats=2))
    env.run(env.service.join("10002", room_id, "凯尔希"))

    room = env.run(env.service.report("10002", room_id, ReportReason.INVALID_CODE))
    assert room.status is RoomStatus.REPORTED
    assert room.report_count == 1

    with pytest.raises(SpgError) as error:
        env.run(env.service.report("10002", room_id, ReportReason.INVALID_CODE))
    assert code_of(error) == "error.already_reported"


# ---------------------------------------------------------------- 过期


def test_expire_and_purge(env):
    env.run(_consent(env, "10001", "10002"))
    room_id = env.run(_open_room(env, "10001", seats=2))
    env.run(env.service.join("10002", room_id, "凯尔希"))

    env.clock.advance(minutes=31)
    expired = env.run(env.service.expire())
    assert room_id in expired
    room = env.run(env.store.get_room(room_id))
    assert room is not None
    assert room.status is RoomStatus.EXPIRED

    env.clock.advance(hours=25)
    purged = env.run(env.store.purge(env.clock()))
    assert purged == 1
    assert env.run(env.store.get_room(room_id)) is None
    assert env.run(env.store.members(room_id)) == []


def test_full_room_expires_after_new_ttl(env):
    """成团后顺延一个 TTL，满员房间也会过期，房主不被长期锁住。"""
    env.run(_consent(env, "10001", "10002"))
    room_id = env.run(_open_room(env, "10001", seats=1))
    env.run(env.service.join("10002", room_id, "凯尔希"))

    # 成团时刻起 29 分钟内不过期
    env.clock.advance(minutes=29)
    assert env.run(env.service.expire()) == []
    # 超过一个 TTL 后过期，房主可以再开房
    env.clock.advance(minutes=2)
    assert room_id in env.run(env.service.expire())
    env.run(_consent(env, "10001"))
    room = env.run(env.service.create_pending("10001", "reop001", 2, Difficulty.RISK))
    assert room.status is RoomStatus.PENDING


def test_status_lists_hosted_and_joined(env):
    env.run(_consent(env, "10001", "10002"))
    room_id = env.run(_open_room(env, "10001", seats=2))
    env.run(env.service.join("10002", room_id, "凯尔希"))

    host_status = env.run(env.service.status("10001"))
    assert [room.id for room in host_status.hosted] == [room_id]
    assert host_status.joined == []

    guest_status = env.run(env.service.status("10002"))
    assert [room.id for room in guest_status.joined] == [room_id]
    assert guest_status.quota_used == 1


def test_consent_version_is_stable(env):
    assert CONSENT_VERSION
    env.run(env.service.agree("10001"))
    assert env.run(env.service.has_consent("10001")) is True
    assert env.run(env.service.has_consent("10002")) is False


# ---------------------------------------------------------------- 自动匹配


def test_match_candidate_joins_room_with_free_seat(env):
    env.run(_consent(env, "10001", "10002"))
    room_id = env.run(_open_room(env, "10001", seats=1, code="m4tch001"))

    candidate = env.run(env.service.find_match_candidate("10002", None))
    assert candidate is not None
    assert candidate.id == room_id

    room = env.run(env.service.join("10002", candidate.id, "凯尔希"))
    assert room.status is RoomStatus.FULL
    assert room.filled == 1


def test_match_candidate_without_any_room(env):
    env.run(_consent(env, "10001"))
    assert env.run(env.service.find_match_candidate("10001", None)) is None


def test_match_candidate_skips_own_room(env):
    env.run(_consent(env, "10001"))
    env.run(_open_room(env, "10001", seats=2, code="own00001"))
    assert env.run(env.service.find_match_candidate("10001", None)) is None


def test_match_candidate_skips_joined_room(env):
    env.run(_consent(env, "10001", "10002"))
    room_id = env.run(_open_room(env, "10001", seats=3, code="joined01"))
    env.run(env.service.join("10002", room_id, "凯尔希"))
    assert env.run(env.service.find_match_candidate("10002", None)) is None


def test_match_candidate_prefers_same_difficulty(env):
    env.run(_consent(env, "10001", "10002", "10003"))
    lower = env.run(
        env.service.create_pending("10001", "lower001", 2, Difficulty.STANDARD)
    )
    env.run(env.service.confirm("10001", lower.id))
    same = env.run(env.service.create_pending("10002", "same0001", 2, Difficulty.RISK))
    env.run(env.service.confirm("10002", same.id))

    candidate = env.run(env.service.find_match_candidate("10003", Difficulty.RISK))

    assert candidate is not None
    assert candidate.id == same.id


def test_match_candidate_falls_back_lower_first(env):
    env.run(_consent(env, "10001", "10002", "10003"))
    entry = env.run(
        env.service.create_pending("10001", "entry001", 2, Difficulty.ENTRY)
    )
    env.run(env.service.confirm("10001", entry.id))
    desperate = env.run(
        env.service.create_pending("10002", "dsp00001", 2, Difficulty.DESPERATE)
    )
    env.run(env.service.confirm("10002", desperate.id))

    candidate = env.run(env.service.find_match_candidate("10003", Difficulty.RISK))

    # 严格「先降完再升」：入门比绝境更先被考虑。
    assert candidate is not None
    assert candidate.id == entry.id


def test_match_candidate_falls_back_higher_when_no_lower(env):
    env.run(_consent(env, "10001", "10002"))
    higher = env.run(
        env.service.create_pending("10001", "high0001", 2, Difficulty.DESPERATE)
    )
    env.run(env.service.confirm("10001", higher.id))

    candidate = env.run(env.service.find_match_candidate("10002", Difficulty.STANDARD))

    assert candidate is not None
    assert candidate.id == higher.id


def test_match_candidate_fills_oldest_room_first(env):
    env.run(_consent(env, "10001", "10002", "10003"))
    first = env.run(_open_room(env, "10001", seats=2, code="first001"))
    env.clock.advance(minutes=1)
    second = env.run(_open_room(env, "10002", seats=2, code="second01"))

    candidate = env.run(env.service.find_match_candidate("10003", None))

    assert candidate is not None
    assert candidate.id == first
    assert env.run(env.store.get_room(first)).filled == 0
    assert env.run(env.store.get_room(second)).filled == 0
