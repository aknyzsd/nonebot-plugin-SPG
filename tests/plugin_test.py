"""插件级冒烟测试：能否在 NoneBot 里加载、命令表是否可用。

这里刻意不依赖 nonebug（它在受限环境里装不上）。真正的行为测试在
``tests/unit``：命令解析、服务层状态机、配额、自动匹配与过期。
"""

from __future__ import annotations

import nonebot


def test_plugin_loaded():
    plugin = nonebot.get_plugin("nonebot_plugin_spg")
    assert plugin is not None
    assert plugin.metadata is not None
    assert plugin.metadata.name == "卫戍协议找队友"
    assert plugin.matcher, "插件应注册响应器"


def test_command_table_matches_handlers():
    from nonebot_plugin_spg.runtime import spec
    from nonebot_plugin_spg.commands_spec import parse_message

    assert spec.roots
    assert spec.actions["join"].scope == "dm"
    assert spec.actions["board"].role == "admin"
    assert parse_message("卫戍 报名 123456", spec) is not None
    assert parse_message("卫戍 开房 123456 2 险境", spec) is None


def test_talk_is_not_a_command():
    from nonebot_plugin_spg.runtime import spec
    from nonebot_plugin_spg.commands_spec import parse_message

    assert parse_message("有人在打卫戍协议吗", spec) is None
