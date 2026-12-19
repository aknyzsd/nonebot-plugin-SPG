from __future__ import annotations

from typing import Any

from nonebot import get_driver, get_plugin_config
from pydantic import Field, BaseModel


class Config(BaseModel):
    # 命令表：根词 + 每个动作的词/作用域/角色
    spg_roots: list[str] = Field(default_factory=lambda: ["卫戍", "spg"])
    spg_actions: dict[str, Any] = Field(default_factory=dict)

    # 房号：官方邀请链接里是 14 位字母数字，这里放宽到 4-32 位
    spg_room_code_regex: str = r"^[0-9A-Za-z]{4,32}$"
    spg_note_max_len: int = 40
    # 升级旧库时旧 raw uid 的来源命名空间（确认旧部署只来自单一适配器后填写，
    # 例如 "OneBot V11"）；留空则遇到旧 raw uid 时拒绝自动认领并报错。
    spg_legacy_namespace: str = ""

    # 生命周期
    spg_room_ttl_minutes: int = 30
    spg_pending_ttl_minutes: int = 5
    spg_retain_hours: int = 24

    # 配额
    spg_quota_per_hour: int = 3
    spg_quota_bound_per_hour: int = 6  # 已绑定森空岛的额度

    # 森空岛绑定（IdentityGate）
    spg_skland_open: bool = True
    spg_qr_timeout_seconds: int = 150  # 扫码登录等待时长

    # 群内行为
    spg_recall: bool = True
    spg_board_interval_minutes: int = 30
    # 多 bot 环境：本实例只在这些群里响应；留空表示所有群都响应。
    # 同群多 bot 时按群分配给各实例，避免重复响应。
    # 群号可以是数字（OneBot）也可以是适配器的不透明字符串会话 id。
    # 其他适配器的字符串需带命名空间，如 "ntchat:room-wxid"、"DoDo:channel-id"；
    # 整数及纯数字字符串按 OneBot V11 群号处理。
    spg_groups: list[int | str] = Field(default_factory=list)

    # 业务开关
    spg_lianji_open: bool = True


plugin_config: Config = get_plugin_config(Config)
global_config = get_driver().config

NICKNAME: str = next(iter(global_config.nickname), "")
