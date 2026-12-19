"""领域模型：枚举、实体与解析辅助。

这里不依赖 NoneBot / 适配器 / 数据库，全部是可单测的纯数据。
"""

from __future__ import annotations

from enum import Enum
from datetime import datetime
from dataclasses import field, dataclass

# ---------------------------------------------------------------- 难度


class Difficulty(str, Enum):
    """联合模拟可选难度。"""

    ENTRY = "entry"
    STANDARD = "standard"
    RISK = "risk"
    DESPERATE = "desperate"
    ULTIMATE = "ultimate"

    @property
    def label(self) -> str:
        return _DIFFICULTY_LABEL[self]

    @classmethod
    def parse(cls, raw: str | None) -> Difficulty | None:
        """把用户输入解析成难度，未知返回 None。大小写与别名不敏感。"""
        if raw is None:
            return None
        key = raw.strip().lower()
        if not key:
            return None
        return _DIFFICULTY_ALIAS.get(key)

    @classmethod
    def from_display(cls, raw: str | None) -> Difficulty:
        """把邀请文案里的难度（可能是「险境模拟」这类四字标签）映射到内部五档。

        映射不上时归到标准档，但展示仍用文案原文（``Room.difficulty_text``）。
        """
        text = (raw or "").strip()
        parsed = cls.parse(text)
        if parsed is not None:
            return parsed
        for suffix in ("模拟", "协议", "模式"):
            if text.endswith(suffix):
                parsed = cls.parse(text[: -len(suffix)])
                if parsed is not None:
                    return parsed
        return cls.STANDARD


_DIFFICULTY_LABEL: dict[Difficulty, str] = {
    Difficulty.ENTRY: "入门",
    Difficulty.STANDARD: "标准",
    Difficulty.RISK: "险境",
    Difficulty.DESPERATE: "绝境",
    Difficulty.ULTIMATE: "终极",
}

_DIFFICULTY_ALIAS: dict[str, Difficulty] = {
    "入门": Difficulty.ENTRY,
    "entry": Difficulty.ENTRY,
    "标准": Difficulty.STANDARD,
    "普通": Difficulty.STANDARD,
    "standard": Difficulty.STANDARD,
    "normal": Difficulty.STANDARD,
    "险境": Difficulty.RISK,
    "困难": Difficulty.RISK,
    "risk": Difficulty.RISK,
    "hard": Difficulty.RISK,
    "绝境": Difficulty.DESPERATE,
    "地狱": Difficulty.DESPERATE,
    "desperate": Difficulty.DESPERATE,
    "终极": Difficulty.ULTIMATE,
    "极限": Difficulty.ULTIMATE,
    "ultimate": Difficulty.ULTIMATE,
    # 短别名：n1 最简单，n5 最难
    "n1": Difficulty.ENTRY,
    "n2": Difficulty.STANDARD,
    "n3": Difficulty.RISK,
    "n4": Difficulty.DESPERATE,
    "n5": Difficulty.ULTIMATE,
}


# ---------------------------------------------------------------- 状态


class RoomStatus(str, Enum):
    """房间生命周期。"""

    PENDING = "pending"  # 待用户确认
    OPEN = "open"  # 可报名
    FULL = "full"  # 成团
    CLOSED = "closed"  # 房主主动关闭
    EXPIRED = "expired"  # TTL 到期
    REPORTED = "reported"  # 被举报，停止分发

    @property
    def active(self) -> bool:
        return self in (RoomStatus.PENDING, RoomStatus.OPEN, RoomStatus.FULL)


class ContactKind(str, Enum):
    """联系方式类型。当前只允许 QQ，保留枚举以便未来扩展。"""

    QQ = "qq"


class ReportReason(str, Enum):
    """异常房间的上报原因。只针对房间，不针对人。"""

    INVALID_CODE = "invalid_code"
    HOST_GONE = "host_gone"
    MISMATCH = "mismatch"

    @property
    def label(self) -> str:
        return _REPORT_LABEL[self]

    @classmethod
    def parse(cls, raw: str | None) -> ReportReason | None:
        if raw is None:
            return None
        key = raw.strip().lower()
        return _REPORT_ALIAS.get(key)


_REPORT_LABEL: dict[ReportReason, str] = {
    ReportReason.INVALID_CODE: "房号无效",
    ReportReason.HOST_GONE: "房主失联",
    ReportReason.MISMATCH: "信息不符",
}

_REPORT_ALIAS: dict[str, ReportReason] = {
    "房号无效": ReportReason.INVALID_CODE,
    "invalid": ReportReason.INVALID_CODE,
    "invalid_code": ReportReason.INVALID_CODE,
    "房主失联": ReportReason.HOST_GONE,
    "host": ReportReason.HOST_GONE,
    "host_gone": ReportReason.HOST_GONE,
    "信息不符": ReportReason.MISMATCH,
    "mismatch": ReportReason.MISMATCH,
}


# ---------------------------------------------------------------- 实体


@dataclass(slots=True)
class Room:
    # 0 表示尚未入库：``Store.add_room`` 写入后会立即赋上自增 id。
    id: int
    code: str
    difficulty: Difficulty
    seats: int
    filled: int
    host_uid: str
    status: RoomStatus
    created_at: datetime
    expires_at: datetime
    note: str | None = None
    origin_group: str | None = None
    consent_version: str = ""
    report_count: int = 0
    # 邀请文案里的难度原文（如「险境模拟」）；为空时回落到枚举标签。
    difficulty_text: str | None = None
    # 游戏生成的邀请原文，成团时原样转发给队友。
    invite_text: str | None = None

    @property
    def difficulty_display(self) -> str:
        return self.difficulty_text or self.difficulty.label

    @property
    def remaining(self) -> int:
        return max(self.seats - self.filled, 0)

    @property
    def is_full(self) -> bool:
        return self.filled >= self.seats


@dataclass(slots=True)
class Member:
    room_id: int
    uid: str
    display_name: str
    joined_at: datetime
    origin_parent: str | None = None


@dataclass(slots=True)
class Report:
    room_id: int
    reporter_uid: str
    reason: ReportReason
    created_at: datetime


@dataclass(slots=True)
class UserStatus:
    """「我的状态」：我开的房、我报的名与配额。"""

    hosted: list[Room] = field(default_factory=list)
    joined: list[Room] = field(default_factory=list)
    quota_used: int = 0
    quota_limit: int = 0


# ---------------------------------------------------------------- 错误


class SpgError(Exception):
    """可预期的业务错误，``code`` 用于文案查表，``params`` 用于插值。"""

    def __init__(self, code: str, /, **params: object) -> None:
        super().__init__(code)
        self.code = code
        self.params = params
