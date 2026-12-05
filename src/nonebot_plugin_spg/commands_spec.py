"""命令表：动作 id、默认词、作用域校验，以及**不做正则猜测**的消息解析。

设计约束（对应文档 §5.6）：

1. 按空白切词，第一段必须**完全等于**某个根词；
2. 第二段必须**完全等于**某个动作词；
3. 命中后剩下的词原样交给 handler，参数校验发生在 service 层；
4. 任何一步不满足都返回 ``None``，调用方必须当作「这不是命令」处理——
   不撤回、不回复、不记录。

这里刻意不使用「包含关键词」或模糊匹配：群里有人问「有人打卫戍吗」、
贴一条 `https://...?room=XXXX`，都不应该被当成命令。
"""

from __future__ import annotations

from typing import Literal
from dataclasses import field, dataclass

Scope = Literal["dm", "group", "both"]
Role = Literal["user", "admin", "superuser"]

MAX_MESSAGE_LEN = 200
MAX_WORD_LEN = 8

# 无论配置怎么改，这些动作必须存在，否则插件无法工作。
# 开房不走 token 命令，只接受整条邀请文案（见 ``invite.py``）。
REQUIRED_ACTIONS: tuple[str, ...] = ("join", "cancel", "status", "help")


@dataclass(frozen=True)
class ActionSpec:
    id: str
    words: tuple[str, ...]
    scope: Scope = "dm"
    role: Role = "user"
    help: str = ""
    usage: str = ""


DEFAULT_ACTIONS: dict[str, ActionSpec] = {
    "join": ActionSpec("join", ("报名", "join"), "dm", "user", "加入房间", "<房间号>"),
    "match": ActionSpec(
        "match", ("匹配", "match"), "dm", "user", "自动匹配有空位的房间", "[难度]"
    ),
    "cancel": ActionSpec(
        "cancel", ("取消", "cancel"), "dm", "user", "取消待确认的开房或退出房间", ""
    ),
    "status": ActionSpec(
        "status", ("状态", "status"), "dm", "user", "我的房间与配额", ""
    ),
    "close": ActionSpec("close", ("关闭", "close"), "dm", "user", "关闭自己的房间", ""),
    "report": ActionSpec(
        "report", ("上报", "report"), "dm", "user", "上报异常房间", "<房间号> <原因>"
    ),
    "privacy": ActionSpec("privacy", ("隐私", "privacy"), "dm", "user", "隐私说明", ""),
    "forget": ActionSpec(
        "forget", ("删除我的数据", "forget"), "dm", "user", "删除我的联系方式", ""
    ),
    "bind": ActionSpec(
        "bind",
        ("绑定", "bind"),
        "dm",
        "user",
        "绑定森空岛（提高配额上限）",
        "[cred]",
    ),
    "unbind": ActionSpec(
        "unbind", ("解绑", "unbind"), "dm", "user", "解除森空岛绑定", ""
    ),
    "board": ActionSpec(
        "board", ("公告", "board"), "group", "admin", "发布本群公告", "[on|off]"
    ),
    "switch": ActionSpec(
        "switch", ("开关", "switch"), "group", "admin", "开关本群入口", "on|off"
    ),
    "help": ActionSpec("help", ("帮助", "help"), "both", "user", "用法", ""),
}

DEFAULT_ROOTS: tuple[str, ...] = ("卫戍", "spg")


@dataclass(frozen=True)
class CommandSpec:
    roots: tuple[str, ...]
    actions: dict[str, ActionSpec]
    _by_word: dict[str, str] = field(default_factory=dict, repr=False)

    def action_for(self, word: str) -> ActionSpec | None:
        action_id = self._by_word.get(word.casefold())
        if action_id is None:
            return None
        return self.actions[action_id]

    def is_root(self, word: str) -> bool:
        return word.casefold() in {root.casefold() for root in self.roots}


@dataclass(frozen=True)
class ParsedCommand:
    action: str
    args: tuple[str, ...]

    @property
    def action_spec(self) -> ActionSpec:
        raise AttributeError("请通过 CommandSpec 取 ActionSpec")


def _validate_word(word: str, *, where: str) -> None:
    if not word:
        raise ValueError(f"{where}: 命令词不能为空")
    if len(word) > MAX_WORD_LEN:
        raise ValueError(f"{where}: 命令词 {word!r} 超过 {MAX_WORD_LEN} 字")
    if any(char.isspace() for char in word):
        raise ValueError(f"{where}: 命令词 {word!r} 不能包含空白")
    if word.startswith(("-", "#", "/")):
        raise ValueError(f"{where}: 命令词 {word!r} 不能以 - # / 开头")


def _patch_words(
    action_id: str, patch: dict[str, object], fallback: tuple[str, ...]
) -> tuple[str, ...]:
    raw = patch.get("words", fallback)
    if isinstance(raw, str) or not isinstance(raw, (list, tuple)):
        raise ValueError(f"{action_id}: 命令词必须是字符串列表")
    words = tuple(word for word in raw if isinstance(word, str))
    if len(words) != len(raw):
        raise ValueError(f"{action_id}: 命令词只能是字符串")
    return words


def _patch_scope(action_id: str, patch: dict[str, object], fallback: Scope) -> Scope:
    raw = patch.get("scope", fallback)
    if raw == "dm":
        return "dm"
    if raw == "group":
        return "group"
    if raw == "both":
        return "both"
    raise ValueError(f"{action_id}: 非法作用域 {raw!r}")


def _patch_role(action_id: str, patch: dict[str, object], fallback: Role) -> Role:
    raw = patch.get("role", fallback)
    if raw == "user":
        return "user"
    if raw == "admin":
        return "admin"
    if raw == "superuser":
        return "superuser"
    raise ValueError(f"{action_id}: 非法角色 {raw!r}")


def build_spec(
    roots: list[str] | tuple[str, ...],
    overrides: dict[str, dict[str, object]] | None = None,
) -> CommandSpec:
    """按默认表合并配置，校验冲突后返回不可变的 CommandSpec。"""
    if not roots:
        raise ValueError("根命令不能为空")

    actions: dict[str, ActionSpec] = dict(DEFAULT_ACTIONS)
    if overrides:
        for action_id, patch in overrides.items():
            if action_id not in DEFAULT_ACTIONS:
                raise ValueError(f"未知命令动作: {action_id}")
            base = DEFAULT_ACTIONS[action_id]
            actions[action_id] = ActionSpec(
                id=base.id,
                words=_patch_words(action_id, patch, base.words),
                scope=_patch_scope(action_id, patch, base.scope),
                role=_patch_role(action_id, patch, base.role),
                help=str(patch.get("help", base.help)),
                usage=str(patch.get("usage", base.usage)),
            )

    for action_id in REQUIRED_ACTIONS:
        if action_id not in actions:
            raise ValueError(f"缺少必需命令动作: {action_id}")

    roots = tuple(root.strip() for root in roots)
    for root in roots:
        _validate_word(root, where="根命令")

    seen: dict[str, str] = {}
    for root in roots:
        key = root.casefold()
        if key in seen:
            raise ValueError(f"根命令重复: {root!r}")
        seen[key] = "__root__"

    by_word: dict[str, str] = {}
    for action_id, spec in actions.items():
        if spec.scope not in ("dm", "group", "both"):
            raise ValueError(f"{action_id}: 非法作用域 {spec.scope}")
        if spec.role not in ("user", "admin", "superuser"):
            raise ValueError(f"{action_id}: 非法角色 {spec.role}")
        if not spec.words:
            raise ValueError(f"{action_id}: 至少需要一个命令词")
        for word in spec.words:
            _validate_word(word, where=action_id)
            key = word.casefold()
            if key in seen:
                raise ValueError(
                    f"命令词冲突: {word!r} 同时属于 {seen[key]} 与 {action_id}"
                )
            seen[key] = action_id
            by_word[key] = action_id

    return CommandSpec(roots=roots, actions=actions, _by_word=by_word)


def parse_message(text: str, spec: CommandSpec) -> ParsedCommand | None:
    """解析一条消息；``None`` 表示「不是命令」，调用方必须完全静默。"""
    if not text or len(text) > MAX_MESSAGE_LEN:
        return None

    stripped = text.strip()
    if not stripped:
        return None
    # 带链接的消息一律不处理：哪怕它以根词开头，也多半是在分享而不是下命令。
    lowered = stripped.casefold()
    if any(token in lowered for token in ("http://", "https://", "www.", "?room=")):
        return None
    # 含换行的消息视为多段文本 / 转发内容。
    if "\n" in stripped or "\r" in stripped:
        return None

    parts = stripped.split()
    if len(parts) < 2:
        return None

    if not spec.is_root(parts[0]):
        return None

    action = spec.action_for(parts[1])
    if action is None:
        return None

    return ParsedCommand(action=action.id, args=tuple(parts[2:]))


__all__ = [
    "DEFAULT_ACTIONS",
    "DEFAULT_ROOTS",
    "REQUIRED_ACTIONS",
    "ActionSpec",
    "CommandSpec",
    "ParsedCommand",
    "build_spec",
    "parse_message",
]
