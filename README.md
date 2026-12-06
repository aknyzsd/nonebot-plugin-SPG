<div align="center">
    <a href="https://v2.nonebot.dev/store">
    <img src="https://raw.githubusercontent.com/fllesser/nonebot-plugin-template/refs/heads/resource/.docs/NoneBotPlugin.svg" width="310" alt="logo"></a>

## ✨ nonebot-plugin-spg ✨

[![python](https://img.shields.io/badge/python-3.10|3.11|3.12|3.13|3.14-blue.svg)](https://www.python.org)
[![license](https://img.shields.io/github/license/aknyzsd/nonebot-plugin-SPG.svg?v=2)](https://github.com/aknyzsd/nonebot-plugin-SPG/blob/master/LICENSE)
<br/>
[![ruff](https://img.shields.io/badge/code%20style-ruff-black?style=flat-square&logo=ruff)](https://github.com/astral-sh/ruff)
[![CI](https://github.com/aknyzsd/nonebot-plugin-SPG/actions/workflows/ci.yml/badge.svg?v=2)](https://github.com/aknyzsd/nonebot-plugin-SPG/actions/workflows/ci.yml)
[![GitHub Release](https://img.shields.io/github/v/release/aknyzsd/nonebot-plugin-SPG?v=2)](https://github.com/aknyzsd/nonebot-plugin-SPG/releases)

_明日方舟「卫戍协议」找队友插件，私聊匹配、私聊换联系方式。_

</div>

## 为什么是私聊

游戏里自带匹配，但凑齐之后互相加好友是个麻烦事——房号发到群里，等于全群都能进你的房间。

所以这个插件把能聊的都搬到私聊：开房、报名、成团、发联系方式都在私聊里进行。群里只剩三样东西：私聊引导、管理员公告、帮助，外加「这条邀请已经被别的房间用了」的警告。谁触发了命令，那条群消息会被试着撤回（可以关掉），撤回失败也不会在群里补发任何有用的信息。

## 怎么玩

开房不用敲命令，把游戏里复制的邀请文案整条贴给 bot，末尾补上空位数（0–3）和可选备注，如：

```text
[f46hhhd4hde3lf]一只沙貂邀请你加入卫戍协议:规程【险境模拟】 + 2（人数） (备注信息)
```

没房的人发 `卫戍 匹配 [难度]`：优先找同难度的空位，找不到就先降一级再往上升，跨级会先问你愿不愿意进。难度写 `n1`–`n5` 都行，不填就不限。房间 30 分钟没人填满就过期。

每开一房或加入一次都算 1 次配额，每小时 3 次。开房后 10 分钟内没人加入就关闭的话，配额会退回来。

### 森空岛绑定

配额超限后，绑定森空岛账号可以把上限提升到每小时 6 次。发送 `卫戍 绑定`，bot 会发一张登录二维码，用鹰角网络 / 森空岛 App 扫码并在 App 里确认即可，全程不需要找 cred。绑定只保存「绑定状态 + 账号标识哈希 + 绑定时间」，**登录凭据用完即弃，不落库、不进日志**；一个森空岛账号只能绑一个 QQ。`卫戍 解绑` 随时解除，`卫戍 删除我的数据` 也会一并删除绑定。

成团记录保留 24 小时（方便互加好友），到期连联系方式一起从数据库删掉。

## 命令

默认根命令 `卫戍`，别名 `spg`。命令词可以在配置里整套换掉。

| 命令 | 说明 |
| --- | --- |
| `卫戍 报名 <房号>` | 加入指定房间，满员即成团 |
| `卫戍 匹配 [难度]` | 自动找有空位的房间，跨级会先询问 |
| `卫戍 取消 [房号]` | 取消待确认的开房，或退出房间 |
| `卫戍 状态` | 我的房间和本小时配额 |
| `卫戍 关闭` | 关闭自己的房间 |
| `卫戍 上报 <房号> <原因>` | 上报异常房间（房号无效 / 房主失联 / 信息不符） |
| `卫戍 隐私` / `卫戍 删除我的数据` | 隐私说明 / 清空自己的记录（含森空岛绑定） |
| `卫戍 绑定` / `卫戍 解绑` | 绑定 / 解除森空岛账号，提升配额上限 |
| `卫戍 帮助` | 用法 |

管理员在群里还可以用 `卫戍 公告`（只显示「现在有几个房间有空位」，30 分钟一次）和 `卫戍 开关 on|off`。

## 💿 安装

<details open>
<summary>使用 nb-cli 安装</summary>
在 nonebot2 项目的根目录下打开命令行, 输入以下指令安装

    nb plugin install nonebot-plugin-spg

</details>


<details>
<summary>使用包管理器安装</summary>

```bash
pip install nonebot-plugin-spg
```

在 `pyproject.toml` 中添加：

```toml
[tool.nonebot]
plugins = ["nonebot_plugin_spg"]
```

</details>


## 配置

```env
SPG_ROOTS=["卫戍","spg"]
SPG_QUOTA_PER_HOUR=3
SPG_QUOTA_BOUND_PER_HOUR=6
SPG_SKLAND_OPEN=true
SPG_QR_TIMEOUT_SECONDS=150
SPG_ROOM_TTL_MINUTES=30
SPG_RETAIN_HOURS=24
SPG_RECALL=true
SPG_LIANJI_OPEN=true
# 官方邀请文案里房号是 14 位字母数字，这里放宽到 4–32 位
SPG_ROOM_CODE_REGEX="^[0-9A-Za-z]{4,32}$"
```

命令词整套可换，比如把「报名」改成「加入」：

```env
SPG_ACTIONS={"join":{"words":["加入","join"]}}
```

开房不走命令表，只认整条邀请文案，所以没有 `open` 这个动作。配置里写了撞词的命令词或未知动作，启动时会直接报错，不会悄悄失效。

## 隐私

- QQ 号只发给同房间的人；
- 日志里房号和 QQ 都打了码；
- 成团记录 24 小时后连同联系方式物理删除；
- 随时可以 `卫戍 删除我的数据` 一键清空；
- 第一次使用会先问你一次同不同意，之后不再问。

## 开发

Python 3.10+，用 [uv](https://docs.astral.sh/uv/)：

```bash
uv sync
uv run poe test                 # 测试 + 覆盖率
uv run ruff check src tests
uv run ruff format --check src tests
```

本地联调 `uv run python bot.py`，会按 NoneBot 的顺序读 `.env` 再读 `.env.{ENVIRONMENT}`。

## License

本项目采用 [AGPL-3.0](./LICENSE) 协议发布。

简单说：可以自由使用、修改、分发，但修改后的版本（包括只搭在服务器上跑、不发放副本的情况）也必须以同样的协议开放源代码。毕竟这是个群友互助的小工具，希望它一直开放。
