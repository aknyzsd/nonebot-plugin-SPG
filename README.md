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

## TODO

- [] 森空岛绑定逻辑优化

- [x] alconna全平台适配：收发层已切换到 UniMessage / Target / message_recall（解析层仍为自研 spec，OneBot 优先）

- [ ] 跨 bot 匹配：[SPG-CBM/1 协议规范](docs/protocol-spg-cbm-1.md) · [客户端实施计划](docs/plan-cross-bot-client.md)（协议已定稿，尚未实现）

## 所有命令仅限私聊触发！你也不想在千人大群里公开自己uid吧:D 不过依旧需要注意隐私问题

- QQ号会发给同房间的人，房间内其他人的QQ号也对你可见
- 不过日志里房号和QQ都打了码，不用担心作者视奸(真的不用嘛)
- 插件应该会把超过24小时的成团记录连同联系方式物理删除
- 随时可以 `卫戍 删除我的数据` 一键清空；
- 第一次会询问同意不同意，之后就默认同意了

## 怎么玩

开房不用敲命令，把游戏里复制的邀请文案整条贴给 bot，末尾补上空位数（0–3）和可选备注，如：

```text
[f46hhhd4hde3lf]一只沙貂邀请你加入卫戍协议:规程【险境模拟】 2（人数） 突袭大丑来(备注信息)
```

没房的人发 `卫戍 匹配 [难度]`：优先找同难度的空位，找不到就先降一级再往上升，跨级会先问你愿不愿意进。难度写 `n1`–`n5` 都行，不填就不限。房间 30 分钟没人填满就过期。

每开一房或加入一次都算 1 次配额，每小时 3 次。开房后 10 分钟内没人加入就关闭的话，配额会退回来。

### 森空岛绑定

配额超限后，绑定森空岛账号可以把上限提升到每小时 6 次。发送 `卫戍 绑定`，bot 会发一张登录二维码，用森空岛 App 扫码并在 App 里确认即可，全程不需要找神秘小代码。一个森空岛账号只能绑一个 QQ。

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

这里需要注意，开房不走命令表，直接发邀请文案就行，所以没有 `open` 这个动作。


## 升级与回滚

内部用户键带适配器命名空间（如 `OneBot V11|123456`）。升级迁移**不会默认**
把旧版 raw uid 认作 OneBot：若旧库已有数据，需先确认旧部署只接入过单一
适配器，并显式设置 `SPG_LEGACY_NAMESPACE` 为该适配器的命名空间标签
（OneBot V11 填 `OneBot V11`，可按 `bot.adapter.get_name()` / 平台标签确认）。
检测到 raw uid 而未设置时插件会拒绝启动并列出待迁移字段；混合旧库无法靠
自动迁移判断来源，必须先按来源人工分类/隔离或恢复备份。

**所有回滚（无论当前扫描结果是否只有 OneBot 行）都要求整个回滚窗口只允许
OneBot V11 适配器连接旧库**：停止/禁用其他适配器，或让它们改用独立数据库。
只扫描到 OneBot 行不能保证旧版启动后没有外族适配器写入 raw uid。

回滚到旧版二进制前必须同时回滚数据：把 `room.host_uid`、`member.uid`、
`consent.uid`、`quota.uid`、`report.reporter_uid`、`skland_bind.uid` 中
带 `OneBot V11|` 前缀的键还原为原始 QQ 号（或恢复到升级前的备份，但这会
丢失升级后写入的数据）。只换回旧版二进制直接打开新库时，旧版按 raw uid
查不到带命名空间的房主/成员/同意/配额/森空岛绑定记录，广播也可能在转换
ID 时失败。

由于迁移与版本标记在同一事务中提交，就地回滚时还要把 SQLite 的迁移检查点
退回到命名空间迁移之前：`PRAGMA user_version = 7;`（保留 `origin_parent`
列，不要降到 6）。这样以后再次升级到带命名空间迁移的版本时，迁移会重新
执行；重新升级前同样要设置正确的 `SPG_LEGACY_NAMESPACE`，才能把还原后的
raw uid 转回带前缀的键；否则新版本会误以为迁移已完成而跳过它。

### 混合适配器数据库的回滚

上面的就地转换只适用于**只含 OneBot V11 记录**的库。若升级后还有其他适配器
写入的记录（`uid` 命名空间前缀不是 `OneBot V11`），旧版二进制无法识别这些
记录，而且可能把其他适配器的房间加入匹配池、写入 OneBot 成员/配额后才在
广播时失败。因此混合部署必须先检查各身份表是否存在非 OneBot 命名空间的行：

```sql
SELECT COUNT(*) FROM room
WHERE instr(host_uid, '|') > 0
  AND substr(host_uid, 1, instr(host_uid, '|') - 1) <> 'OneBot V11';
```

（`member.uid`、`consent.uid`、`quota.uid`、`report.reporter_uid`、
`skland_bind.uid` 同样检查。）

只要存在非 OneBot 记录，就不要把转换后的库直接交给旧版：

1. 停止服务并保留完整备份；**整个回滚窗口内只允许 OneBot V11 适配器连接
   这个库**（卸载/禁用其他适配器，或让它们改用独立数据库/停止运行）。旧版
   不识别命名空间；若窗口内仍接入非 OneBot 适配器，它们会写入 raw uid，
   下次升级迁移会把它们误当成 OneBot V11 数据归到同名前缀下，破坏身份隔离。
   归档已有的外族行不能代替这一步入口隔离；
2. 把非 OneBot 命名空间的房间、成员、同意、配额、上报导出到独立归档，并
   从旧版将打开的库中移除（尤其不能让其他适配器的活跃房间留在 `room`
   表里）。但 **`skland_bind` 不要移除非 OneBot 行**：保留它们带命名空间
   前缀的 `uid` 和 `account_hash`，只把其中 OneBot 行还原为 raw uid。旧版
   的 `hash_bound_by(account_hash)` 仍能看到这些哈希并拒绝把同一森空岛账号
   重新绑定到 OneBot 身份，而 `get_binding(raw_uid)` 不会把带前缀的外族行
   当成 OneBot 用户的绑定；这样一家森空岛账号只能绑一个身份的约束在回滚
   窗口内仍然成立。若确实必须把外族绑定也移走，就必须在回滚期间人工冻结
   对应森空岛账号的再绑定，并在恢复新版时人工对账（无法无损自动合并）；
3. 对干净的 OneBot 子集执行前缀还原和 `PRAGMA user_version = 7`；
4. 回到新版时，升级会先迁移 OneBot 行；随后把归档中的非 OneBot 房间、成员、
   同意、配额、上报合并回在线库（它们本来就带命名空间，迁移不会重复加
   前缀）。`skland_bind` 的外族占位行一直留在表里，**不要再次插入/复制**
   这些行，避免唯一键冲突或重复；只在对照归档确认缺失时才补回。合并回
   活跃房间前还要对账邀请码：归档房间曾占用的邀请码在回滚窗口内可能被
   OneBot 侧再次登记；若两边都仍有活跃房，必须关闭/移出其中一个或让房主
   重新发起，不能把两个同码活跃房一起恢复进匹配池；
5. 若无法完成隔离迁移，则只能恢复升级前备份，并接受升级后写入的丢失。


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
