# SPG-CBM/1 跨 bot 匹配协议规范

> 状态：**v1.0 定稿，待实现**。本文件是 SPG-CBM/1 的规范文本；设计依据、威胁模型和
> 取舍说明见[协议设计](design-cross-bot-match-protocol.md)。两者若有冲突，以实现前
> 冻结的本规范为准。协议版本 `SPG-CBM/1`，HTTP 路径 `/v1`。
>
> 规范用语：**必须/MUST**、**不得/MUST NOT** 为强制要求；**应当/SHOULD** 为推荐，
> 偏离时需要记录理由；**可以/MAY** 为可选。服务端的数值限额可以配置，但线格式、
> 状态语义和安全边界不得由部署私自改变。

## 1. 范围与角色

本协议让多个独立部署的 bot 通过一个中心服务匹配「卫戍协议」房间并交换联系方式。
中心同时是森空岛绑定核验者、目录、密文中继和限额/封禁执行点。

- **bot 实例**：持有中心签发的 bot 凭据，可能被修改、有漏洞或凭据泄露，不能信任它
  上报的身份或行为。
- **运营者绑定**：bot 运营者在中心管理面用森空岛扫码获得的已验证身份。未完成绑定
  的实例不得获得联邦业务凭据。
- **用户绑定**：中心亲自用森空岛扫码 OAuth 验证一个森空岛账号，并把它与某 bot
  声明的 QQ 号关联。未完成绑定的用户不能获得用户授权参与联邦匹配。
- **用户授权（grant）**：中心签发给某个 bot、代表某个 `binding_id` 的 bearer 凭据。
  它与 bot 凭据同时使用；中心不读取请求体里自报的身份或配额。
- **中心**：可以在权限内还原 QQ、已核验森空岛账号标识和绑定状态；看不到 HPKE 密文
  里的游戏房号、邀请原文、备注、昵称和名单。中心对路由、核验、CAS、配额和封禁判定
  是权威，但无法验证房间真实存在、QQ 真正属于扫码者或用户此刻的真实意愿。

本协议不证明客户端是「官方插件」。中心只认证实例登记、运营者绑定、用户授权和扫码
结果。撤销/封禁只能保证中心提交点之后不再授权或路由；已经交给 bot/对端的明文不能
远程收回。

## 2. 传输、编码与标识

### 2.1 HTTP 约定

- 所有数据面接口使用 HTTPS，TLS 1.2+（优先 1.3），校验服务端证书。默认根路径
  `/v1`；认证与授权只使用 HTTP 头，不接受 URL 查询参数传凭据。
- 请求和成功响应为 `application/json; charset=utf-8`。时间戳均为 **Unix 秒**
  （非负整数，UTC）；时长均为正秒数。截止时间由服务器时钟判定，客户端只能把返回值
  作为提示，并应为网络延迟留余量。
- JSON 必须为 UTF-8、单层对象字段唯一。请求对象严格校验：未知字段、类型错误、
  超出范围都返回 `400 invalid_request`。成功响应可以新增字段，客户端必须忽略不认识的
  响应字段；不得依赖字段顺序。空请求体等同于 `{}`（仅限允许空体的接口）。
- 所有 JSON 请求体（含密文对象）最多 16 KiB；HPKE 密文对象另受 §7 大小约束。
  超过返回 `413 payload_too_large`。
- 服务端每个响应带 `X-Request-Id`；不得在响应、错误详情或日志中回显凭据、OAuth
  token/cred、二维码中含 token 的深链或身份明文字段。

### 2.2 字节与标识

- `base64url` 指 RFC 4648 §5 URL 安全字母表、**去掉 `=` 填充、无空白**的编码。
  解码时拒绝非规范编码和错误长度。X25519 公钥、HPKE `enc` 固定 32 字节；随机 secret
  固定 32 字节。
- 资源 ID 均为带前缀的 128 bit 随机值，共 22 个 base64url 字符，不连续、不编码业务
  含义：

  | 对象 | 前缀与格式示例 |
  | --- | --- |
  | bot 凭据 ID / 绑定 / 授权 | `cred_…` / `bnd_…` / `grt_…` |
  | 绑定会话 / offer / ticket | `ses_…` / `off_…` / `tkt_…` |
  | intent / match / 事件 | `int_…` / `mat_…` / `evt_…` |

  正则记为 `^(cred|bnd|grt|ses|off|tkt|int|mat|evt)_[A-Za-z0-9_-]{22}$`。
- bot 凭据完整值：`spg_bot_<credential_id>.<secret>`，经 HTTP 头
  `Authorization: Bearer <value>` 发送。`<secret>` 为 32 字节 base64url（43 字符）。
  凭据由管理面线下登记/发放，不在本协议数据面申请。
- 用户授权完整值：`spg_grant_<grant_id>.<secret>`，请求头为
  `X-SPG-User-Grant: <value>`。两种凭据均不得写日志、放 URL、放 Cookie 或返回给
  其他主体；服务端只存带服务端密钥的摘要（如 HMAC-SHA-256），比较用常量时间。
- QQ 号在线上是规范十进制字符串，匹配 `^[1-9][0-9]{4,10}$`（5–11 位），不带空白、平台前缀或
  适配器命名空间。其他平台的适配器只有能确定用户 QQ 账号时才可使用 v1，不能把群
  号、openid 或昵称当 QQ。

### 2.3 认证与授权头

- 除 §5 的绑定会话接口外，所有接口要求有效 bot 凭据，且该实例状态为允许服务、其
  运营者绑定有效。失败统一为 `401 invalid_bot_credential`（未知/已撤销/格式错误）
  或 `403 bot_not_eligible`（无有效运营者绑定）或 `403 client_blocked`。
- 代表用户的操作还必须带 `X-SPG-User-Grant`。中心只从 grant 得出 `binding_id`、
  所属 `client_id` 和 `network_id`，不接受请求体自报。未知/格式错误→
  `401 invalid_user_grant`；过期/已撤销→`403 user_grant_unavailable`；绑定或主体
  被封禁/停权→`403 binding_blocked`。不得透露授权在哪个别的实例上仍有效。
- grant 必须属于当前 bot 凭据的 `client_id`、同一池、有效绑定；grant 到期或绑定
  解绑后不能续用，客户端用新的绑定会话重新取得授权。
- 每个带凭据的请求在同一事务/带版本条件的锁中重新检查 bot、运营者、grant、绑定
  和资源状态。不得依赖可能陈旧的进程内缓存或离线自包含令牌。

## 3. 通用错误与幂等

### 3.1 错误结构

非 2xx 响应：

```json
{"error":{"code":"state_conflict","details":{"field":"capacity"}},"request_id":"…"}
```

`details` 可省略，只允许固定、无隐私的辅助键（如 `field`、`retryable`）；不得放
内部异常、其他主体信息、风控阈值或身份数据。客户端按 `code` 分支，忽略未知
`details`。常用状态/码：

| HTTP | `error.code` | 含义 |
| --- | --- | --- |
| 400 | `invalid_request` | JSON/字段/范围/空体不合法 |
| 401 | `invalid_bot_credential`、`invalid_user_grant` | 凭据或授权未知、格式错或已撤销 |
| 403 | `bot_not_eligible`、`client_blocked`、`user_grant_unavailable`、`binding_blocked` | 实例无资格/被封，授权失效，绑定被停权/封禁 |
| 404 | `not_found` | 资源不存在、已过保留期或不属于调用主体（不可区分） |
| 409 | `state_conflict`、`offer_unavailable`、`recipient_unavailable`、`revision_conflict`、`capacity_below_holds`、`idempotency_reuse` | 与当前状态/版本冲突，不产生副作用 |
| 413 | `payload_too_large` | JSON 或密文超限 |
| 429 | `rate_limited`、`user_quota_exceeded` | 服务器侧速率/存量耗尽，或绑定用户联邦配额不足 |
| 500 | `internal_error` | 中心内部失败；客户端可退避后用同一幂等键重试 |
| 503 | `temporarily_unavailable` | 熔断/过载/维护；按 `Retry-After` 重试 |

429 和 503 响应应带 `Retry-After`（非负整数秒）。429 **不得**产生任何业务副作用，
也**不得**作为封禁状态；封禁只走 §3 的 401/403 与明确服务端状态。对相同输入重复
得到 429 是正常退避，不是撤销或改变资源状态的理由。

### 3.2 幂等键

- 所有 `POST`、`PATCH` 请求（包括绑定会话、意图转移、收件箱 ack、离开）要求
  `Idempotency-Key`，格式 `^[A-Za-z0-9_-]{16,64}$`。客户端每次逻辑上的新操作生成
  新的随机值；超时重试复用同一个值。`GET`、`DELETE` 不要求该头。
- 服务端以 `(client_id, method, path, key)` 唯一定位记录，保留至少 24 小时；同键
  同请求体（RFC 8785 等价语义比较或保存摘要/正文）重放返回原 HTTP 状态和响应体，
  不再扣额度/写资源。同键不同请求体返回 `409 idempotency_reuse`。成功业务响应和
  可缓存业务错误都应按原结果重放；5xx/429/503 尚未执行业务副作用的结果不缓存。
- 幂等重放仅在当前 bot/授权仍通过 §2.3 认证授权后才查找；被撤销/过期/封禁的
  grant 或实例不能用旧幂等键重放取得先前响应。
- 幂等记录与业务状态变化在同一事务提交。没有 `Idempotency-Key` 的 POST/PATCH
  返回 400。失败业务请求（如 409）可以被重试，但状态变化只能成功一次；不要用幂等
  键代替 CAS/状态机检查。

## 4. 默认时间常量

下表为服务端 v1 默认值，也是本协议测试默认配置。部署可以调小/调大，但接口返回的
绝对时间始终是唯一权威；客户端不得把常量写死为服务端保证。无法满足“有效 offer
续租不超过 TTL”的客户端将在租约过期后失去候选资格。

| 常量 | 默认秒数 | 说明 |
| --- | --- | --- |
| `OFFER_LEASE_TTL` | 60 | offer 每次创建/续租后的有效期；客户端应 ≤20 秒续租一次 |
| `OFFER_MAX_LIFETIME` | 1800 | 同一 offer 从创建起最长存活，续租不能超过；与默认本地房间 TTL 对齐 |
| `TICKET_TTL` | 60 | 检索得到的候选票有效期，未消费前有效 |
| `INTENT_PENDING_TTL` | 60 | 意图等待发布方接受/拒绝 |
| `INTENT_ACCEPT_TTL` | 60 | 发布方接受后等待加入方确认 |
| `MATCH_TTL` | 86400 | 已确认 Match 的默认最长存活，可被任一方 leave 提前结束 |
| `BINDING_SESSION_TTL` | 150 | 用户森空岛扫码会话 |
| `GRANT_TTL` | 2592000 | 用户授权最长 30 天；返回值可更短；续期需重新扫码 |
| `IDEMPOTENCY_TTL` | 86400 | 幂等记录最少保留时间 |
| `EVENT_TTL` | 86400 | 事件记录最长默认保留；绑定验证/意图事件可更短且不能超过其关联动作有效期后 1 小时 |

中心按自身时钟推进超时：Offer 租约/硬过期、Ticket 过期、Intent PENDING/ACCEPTED
过期、Match 到期、会话过期、Grant 到期、未 ack 事件清理。超时处理可与请求并发，
但必须原子，不允许已过期对象创建资源或确认。客户端至少应在到期前留出时钟偏差和
网络延迟的余量，并处理对象已被服务器过期时的 409/403。

## 5. 绑定会话与用户授权

### 5.1 发起会话

`POST /v1/binding-sessions`，只需有效 bot 凭据（且运营者绑定有效、实例允许服务），
不需要也不接受用户 grant。

```json
{"qq":"123456789"}
```

成功 `201`：

```json
{
  "session_id":"ses_…",
  "state":"pending",
  "qr_payload":"hypergryph://scan_login?scanId=…",
  "expires_at":1760000150
}
```

- 中心校验 QQ 正则后**自己**向森空岛发起扫码登录；`qr_payload` 是中心生成的一次性
  扫码深链，bot 只能渲染为二维码/本地等待提示，不得改写内容。若中心此时无法联系
  森空岛，返回 503，不创建半成品会话。
- 创建成功才开始占用该实例未结束会话存量。`Idempotency-Key` 重放必须返回同一会话/
  同一二维码深链和同一截止时间，不重复创建新会话。
- 同一实例最多同时保留 5 个未结束会话（默认，可配置）；超限/创建过频为 429。

### 5.2 查询会话

`GET /v1/binding-sessions/{session_id}`，同一 bot 凭据，仅创建者可查。成功 `200`：

```json
{"session_id":"ses_…","state":"pending","expires_at":1760000150}
```

`state` 枚举：

| 状态 | 含义 |
| --- | --- |
| `pending` | 尚未检测到扫码，继续显示二维码 |
| `scanned` | 已扫码，等待用户在森空岛 App 确认 |
| `verified` | 中心已完成 OAuth、角色绑定检查和唯一性检查，`grant` 字段必填 |
| `rejected` | 验证失败或 QQ—森空岛一对一冲突；`reason` 为 `binding_conflict`、`verification_failed` 或 `binding_unavailable`，不再改变 |
| `expired` | 截止时间已过，不再改变 |

`verified` 响应示例：

```json
{
  "session_id":"ses_…",
  "state":"verified",
  "expires_at":1760000150,
  "grant":{
    "grant_id":"grt_…",
    "token":"spg_grant_grt_….…",
    "binding_id":"bnd_…",
    "expires_at":1762592150
  }
}
```

- 中心必须直接完成森空岛扫码状态轮询、OAuth、`cred` 换取、刷新和角色绑定查询。
  必须确认至少一个 `arknights` 角色绑定；任意第三方凭据/临时 token/cred 只在内存
  使用，用完即弃，不得入库、写日志或发给 bot。QQ 声明在创建会话时锁定，核验过程中
  不得改号。
- 验证通过时中心检查一对一：同一池内一个有效 QQ 不得绑另一个有效森空岛账号，一个
  有效森空岛账号不得绑另一个 QQ。冲突进入 `rejected/binding_conflict`，不返回对方
  QQ、账号或哪一方冲突。有效记录已存在且配对相同，用户本次重新扫码确认后给当前
  实例签发新 grant（替换该实例旧的活动 grant），不新建第二个绑定。
- 服务中心必须让 `GET verified` 在会话到期前幂等：响应丢失后重复查询同一会话返回
  同一 grant（同 `grant_id` 和 `token`），不得泄漏给别的实例，也不得重复签发多个
  活动 grant。授权值可短期加密保存在会话记录中，会话清理后只保留摘要；若用户在
  清理后才保存失败，只能重新扫码。
- 查询过频、对同一会话并发查询、失败结果均不得让状态倒退或产生第二个有效 grant。
  会话过期/清理后查询按 404；客户端继续轮询同一已终态会话应停止或接受 404。

### 5.3 撤销单枚用户授权

`DELETE /v1/grants/{grant_id}`，只要求该 grant 所属实例的有效 bot 凭据；不需要
用户 grant。成功 `200`：

```json
{"grant_id":"grt_…","state":"revoked"}
```

- 只允许撤销 `client_id` 为自己的 grant；不属于自己的 grant 与不存在统一 404；
  已撤销的自己的 grant 再删保持 200/revoked（幂等）。
- 撤销事务必须在提交前级联（或在与并发业务操作同一可串行化事务中完成）：
  1. grant 置 `revoked`，之后携带它的请求都失败；
  2. 该实例、该 `binding_id` 发布的全部活动 offer 置 `withdrawn`；未消费的该绑定
     ticket 失效；
  3. 以该 `(client_id, binding_id)` 为发布方或加入方的 PENDING/ACCEPTED 意图置
     `canceled`；保持占用和预留配额释放，向另一方收件箱写 `intent.canceled`；
  4. 该 `(client_id, binding_id)` 参与的 ACTIVE Match 置 `ended`，向另一方写
     `match.ended`（reason `revoked`）；
  5. 删除中心持有的相关未 ack 密文/事件；无法收回已响应或已投递的数据。
- 同一绑定在其他实例的有效 grant、配额历史和 Match 不受影响。撤销后重新授权必须
  用户再次扫码（§5.2），旧 grant、旧票据、旧意图、旧 Match 不复活。全局解绑和
  个人信息删除不由 bot 凭据直接触发；由中心托管页面完成 §8。

## 6. Offer、Ticket、Intent、Match 与收件箱

### 6.1 Offer

`POST /v1/offers`，bot 凭据 + 发布用户 grant。请求：

```json
{
  "difficulty":"risk",
  "capacity":2,
  "offer_public_key":"<32 字节 X25519 公钥 base64url>"
}
```

`difficulty` ∈ `entry|standard|risk|desperate|ultimate`；`capacity` 为 1–3 的整数，
是声明的最多**未确认占用**，不是中心认证的真实余位。成功 `201`：

```json
{
  "offer_id":"off_…","state":"open","revision":1,
  "difficulty":"risk","capacity":2,"unconfirmed_holds":0,
  "lease_expires_at":1760000060,"expires_at":1760001800
}
```

- `POST` 是新建 offer，消耗该用户一次不可退的联邦开房配额并生成随机 ID；幂等重放
  不重复扣。中心保存 `owner_client_id`、`owner_binding_id`、池、难度、余位、公钥、
  revision、状态和各种时间，不保存本地 room ID。
- `PATCH /v1/offers/{offer_id}`，bot 凭据 + 同一发布绑定 grant。请求字段
  `{"revision":<当前整数>,"capacity":<可选 1–3>}`。每次成功续租并自增 revision，
  返回同 POST 的 Offer 视图。revision 不匹配返回 `409 revision_conflict`；非 OPEN
  返回 `409 state_conflict`；`capacity` 小于当前 `unconfirmed_holds` 返回
  `409 capacity_below_holds`。续租不能超过 `expires_at`；达到硬过期后只能新建
  offer（重新扣配额）。续租本身不扣用户配额。过期/租约失效的 offer 不能被 PATCH
  复活，状态按定时器转为 `expired`（并发时 CAS）。
- `DELETE /v1/offers/{offer_id}`，bot 凭据，资源属于该实例即可；无需 grant、无幂等
  键。置 `withdrawn`，取消所有未确认 Intent 并通知申请人，幂等返回
  `200 {"offer_id":"off_…","state":"withdrawn"}`。已 `expired` 的 offer 删除可返回
  当前终态 `expired`；不属于自己/不存在为 404。撤回/过期不退还开房配额。
- `unconfirmed_holds` = 该 offer 上 `PENDING + ACCEPTED` 的 Intent 数；确认后
  Intent 不再计入，发布 bot 必须在本地真实余位减少时 PATCH capacity 或撤回/重新
  发布，否则可能继续接到它会本地拒绝的申请。中心不以该数字当本地坐席真相。

### 6.2 检索与 Ticket

`POST /v1/search`，bot 凭据 + 加入用户 grant。请求
`{"difficulty":"risk"}`，`difficulty` 可省略或 `null`，表示不限。成功 `200`：

```json
{"ticket":null}
```

或

```json
{
  "ticket":{
    "ticket_id":"tkt_…","offer_id":"off_…","difficulty":"risk",
    "offer_public_key":"<32 字节 base64url>","expires_at":1760000060
  }
}
```

- 每次调用先原子检查并扣减检索速率预算；无候选也计费、仍返回 `{"ticket":null}`。
  未消费 ticket 上限为每实例 5、每绑定 3（默认）；超过时返回 429，不产生 ticket。
- 候选只来自同池、同网络、未过期、OPEN、租约有效且 `unconfirmed_holds<capacity` 的
  offer；排除 `owner_client_id=调用实例` 或 `owner_binding_id=调用绑定`。不返回
  发布者 QQ、client/binding ID、真实余位或列表。
- 难度顺序：有 `difficulty` 时按「同级 → 从紧邻的更低档开始逐级向下遍历到入门 →
  从紧邻的更高档开始逐级向上遍历到终极」选第一个有候选的档；`difficulty=null`
  时不限档。
  在同一档内，先在有候选的实例间均匀随机选实例，再在该实例的候选 offer 间均匀
  随机，避免单实例多条 offer 占据全部展示机会。
- ticket 绑定 `(searcher_client_id, searcher_binding_id, network_id, offer_id)`，
  一次性、60 秒有效；只能被该实例和该绑定使用。中心可以叠加公平/风险额度，但不得
  根据客户端自报信息改变候选。

### 6.3 Intent 创建与状态

`POST /v1/tickets/{ticket_id}/intents`，bot 凭据 + 与 ticket 相同的加入绑定 grant。
请求只有 HPKE 封装：

```json
{"hpke":{"enc":"<32 字节 base64url>","ciphertext":"<base64url，解码 16–2064 字节>"}}
```

成功 `201`：

```json
{"intent_id":"int_…","state":"pending","expires_at":1760000060}
```

- 在一个事务中校验 grant/绑定、ticket 归属/有效期/未消费、offer 仍满足接收条件、
  `unconfirmed_holds<capacity`、收件实例收件箱未满，以及加入方联邦配额有可用单位。
  成功后 ticket 置 `consumed`，新增 `PENDING` Intent，预留 1 个加入配额单位，
  offer 的 `unconfirmed_holds` 加一，向发布实例写 `intent.created` 事件并附带
  HPKE 对象及 `action_expires_at=now+INTENT_PENDING_TTL`。失败（含 409、429、
  收件箱满）不消费 ticket、不占位、不扣配额。
- 加入配额采用**预留**：创建 Intent 时从可用余额预留 1 单位但尚不算完成加入；
  reject/cancel/expire 释放预留；confirm 成功时在同一事务转为正式消耗。一个加入
  绑定对同一 offer 同时最多一个未决（PENDING/ACCEPTED）Intent。
- 中心只验证 HPKE 编码长度与状态，不解析明文，不按明文声称修改额度。中心知道
  `(client_id,binding_id)` 元数据，但载荷内容只由目的 bot 解密。

Intent 状态与操作：

| 操作 | 调用者/头 | 前置状态 | 结果与事件 |
| --- | --- | --- | --- |
| `POST /v1/intents/{id}/accept` | 发布实例 + 发布绑定 grant；体为 HPKE 对象 | PENDING 未到期 | →ACCEPTED，`expires_at=now+INTENT_ACCEPT_TTL`；向加入实例写 `intent.accepted`（HPKE + `action_expires_at`）；返回 `{intent_id,state:"accepted",expires_at}` |
| `POST /v1/intents/{id}/reject` | 发布实例 + 发布绑定 grant；体 `{}` | PENDING | →REJECTED，释放占位/配额预留；向加入实例写 `intent.rejected`；返回 `{intent_id,state:"rejected"}` |
| `POST /v1/intents/{id}/confirm` | 加入实例 + 加入绑定 grant；体 `{}` | ACCEPTED 未超 `expires_at` | →CONFIRMED，预留配额转消耗，创建 `match_id`；向发布实例写 `intent.confirmed {intent_id,match_id,expires_at}`；返回 `{intent_id,state:"confirmed",match_id,expires_at}`（此处 `expires_at` 是 Match TTL） |
| `POST /v1/intents/{id}/cancel` | 加入实例 + 加入绑定 grant；体 `{}` | PENDING 或 ACCEPTED | →CANCELED，释放占位/配额预留；向发布实例写 `intent.canceled`；返回 `{intent_id,state:"canceled"}` |

- 每个转移是单事务 CAS，只有当前状态允许的一个竞争者成功，其他返回
  `409 state_conflict` 或授权错误，不重复发事件。重复请求必须用同一幂等键；无幂等
  键的重复/未知资源按 400/404。接受/拒绝/确认/取消不适用于已经终态的对象。
- `PENDING` 到 `expires_at` 未处理、或 `ACCEPTED` 到 `expires_at` 未确认，中心
  必须自动置相应终态 `EXPIRED`，释放占用/配额并保证之后 accept/confirm 均失败。
  中心分别向发布和加入实例写 `intent.expired`（可重复，客户端按事件 ID 去重）；
  发布 bot 在 ACCEPTED 后已做的本地临时占位据此释放。到期清理与合法请求竞争必须
  由 CAS 决定唯一结果。
- 仅发布实例且发布绑定与 offer 相同者能 accept/reject；仅加入实例且加入绑定与
  ticket 相同者能 confirm/cancel。资源不属于调用实例、错误主体或不存在统一 404；
  状态不允许 409。被撤销 grant/封禁的调用者按身份错误返回，不再有操作权。
- 接受不意味着 Match 已成立；必须等加入方 confirm 成功。中心不会因为返回了
  `ACCEPTED` 自动补写 confirm 或伪造任何一方行为。

### 6.4 Match 与离开

`confirm` 成功时创建 ACTIVE Match，记录 `match_id`、发布/加入的实例和绑定引用、
`ended_at` 到期时间。确认后发布 bot 将临时占位转正，加入 bot 把加入落为已匹配。
中心默认最多保留 24 小时路由状态，到期置 `ENDED`；已确认 Match 不因 offer 租约到期
自动消失。

`POST /v1/matches/{match_id}/leave`，bot 凭据 + 该 Match 参与绑定之一的 grant。
请求 `{"reason":"left"}`（加入方退出）或 `{"reason":"closed"}`（发布方关闭房间）。
成功 `200 {"match_id":"mat_…","state":"ended"}`：

- ACTIVE 且 `(client_id,binding_id)` 是该 Match 的一方；否则 404/409。事务置 ENDED
  并向另一方写 `match.ended {match_id,reason}`。调用方不要求收到同一事件。
  重复 leave 用同一幂等键重放原响应；不同 key 对已 ENDED 返回 409。
- 中心收到 grant 撤销、用户解绑/封禁、实例停权/封禁等生命周期事件时，以服务器
  事务结束该主体参与的 ACTIVE Match 并通知仍活跃的另一方，reason=`revoked`；
  Match 自然超时 reason=`expired`（可不产生事件）。通知不代表中心修改了对方本地
  房间；诚实 bot 据此释放临时成员/占位，本地 TTL 仍是兜底。

### 6.5 收件箱

`GET /v1/inbox?wait=<0..25>`，只需 bot 凭据。`wait` 缺省 0；有未 ack 事件立即
返回，否则最多等待 `wait` 秒，到时返回空列表。`200`：

```json
{
  "events":[
    {
      "event_id":"evt_…","type":"intent.created","created_at":1760000000,
      "expires_at":1760003650,
      "data":{"intent_id":"int_…","offer_id":"off_…","hpke":{"enc":"…","ciphertext":"…"},"action_expires_at":1760000060}
    }
  ]
}
```

- 每次返回该实例最旧的至多 50 条未 ack 事件。`events=[]` 表示暂无。收件箱是
  **至少一次**：未收到 ack 前同事件可重复返回；ack 成功即从收件箱及存储删除该
  事件（密文物理删除），ack 终态墓碑至少保留 `IDEMPOTENCY_TTL`，重复 ack 仍幂等
  成功但事件不会被再次列出。客户端必须
  按 `event_id` 去重，并在本地处理提交后再 ack。
- `POST /v1/inbox/{event_id}/ack`，bot 凭据，体 `{}`，成功
  `200 {"event_id":"evt_…","acknowledged":true}`。只可 ack 发给自己的事件；
  不存在、已清理或别人的事件统一 404。ack 不需 grant，但必须校验 bot 状态。
- 事件类型、接收方和 `data`：

  | `type` | 发给 | `data` |
  | --- | --- | --- |
  | `intent.created` | 发布实例 | `intent_id, offer_id, hpke, action_expires_at` |
  | `intent.accepted` | 加入实例 | `intent_id, hpke, action_expires_at` |
  | `intent.rejected` | 加入实例 | `intent_id` |
  | `intent.canceled` | 未主动撤销的另一方 | `intent_id` |
  | `intent.confirmed` | 发布实例 | `intent_id, match_id, expires_at`（Match 到期） |
  | `intent.expired` | 发布实例及加入实例 | `intent_id` |
  | `match.ended` | 另一方（服务端级联时可见的各方） | `match_id, reason`；reason ∈ `left,closed,revoked,expired` |
  | `grant.revoked` | 被撤销 grant 所属实例 | `grant_id, binding_id`（服务端主动撤销时；自行 DELETE 可不发或重发） |

- `event_id` 唯一、随机；同类型同对象的不同状态是不同事件。`expires_at` 是事件
  保留截止，`action_expires_at`（若有）是业务动作截止，二者不可混用。默认收件箱
  未 ack 事件≤500 条且总存储≤1 MiB；满时中心拒绝新 `intent.created`（
  `409 recipient_unavailable`），不影响已存在事件/保护控制事件，且不得因收件箱
  满导致发送方配额被扣。事件到期清理与 ack 原子；客户端不得只依赖事件必达，
  所有动作仍以 API 成功响应和自身计时器为准。

## 7. HPKE 封装与明文结构

### 7.1 套件与上下文

- HPKE 使用 RFC 9180 **Base 模式**，套件为 DHKEM(X25519, HKDF-SHA-256) /
  HKDF-SHA-256 / ChaCha20Poly1305，即 RFC 9180 的
  `HPKE_X25519_HKDF_SHA256_CHACHA20_POLY1305`。实现必须使用经过审查的实现，
  不自研密码原语；公钥、`enc`、私钥均 32 字节原始 X25519，发送时 `base64url`。
- offer 公钥对每个 offer 新生成；接受回复使用加入方为每个 Intent 新生成的一次性
  回复公钥对。私钥只在各自 bot 内存，不发送、不落库；本地持久化只能保存随机关联
  关系而不是明文私钥；重启/私钥丢失后旧密文应丢弃并重新发布/检索。

**Intent 外层封装**（加入方 → 发布方）：针对 offer 公钥调用
`SealBase(recipient_pk, info, plaintext)`（aad 固定为空字节串）：

```text
info = ASCII("SPG-CBM/1 intent") || 0x00 || ASCII(offer_id)
enc, ciphertext = SealBase(offer_pk, info, plaintext)
```

**Accept 回复封装**（发布方 → 加入方）：针对 intent 明文中的 `reply_key`：

```text
info = ASCII("SPG-CBM/1 accept") || 0x00 || ASCII(intent_id)
enc, ciphertext = SealBase(reply_key, info, plaintext)
```

本版 HPKE 的 `aad` 固定为空字节串；上下文绑定由 `info` 承担：它进入 HPKE 密钥调度，
不随包传输，双方必须提供完全相同的值，否则解封失败。库的 `SealBase` 返回值若把
`enc` 与 `ciphertext` 拼在一起（如 `cryptography` 的 `Suite.encrypt`），线格式必须
拆成 `hpke.enc`（前 32 字节）和 `hpke.ciphertext`（其余）两个字段。`0x00` 表示一个字面
空字节，`offer_id`/`intent_id` 按 ASCII 编码。

join 方用自己保存的该 intent 回复私钥和收到的 `intent.accepted.hpke` 解封；发布方
用 offer 私钥解封 `intent.created.data.hpke`。AEAD 认证失败/上下文不符必须丢弃
并记录脱敏计数，不得把失败明文交给业务。`info` 标签中的空格是单个 ASCII 空格，
版本不得省略。中心不得尝试解密，只校验线格式和长度。

### 7.2 明文大小和公共格式

明文是 UTF-8 JSON，字节数 1–2048；封装后 `ciphertext` 解码后为
明文长度+16 字节（AEAD tag），即 17–2064。超出或解码后不足 16 一律拒绝。明文对象
字段必须严格、未知字段拒绝、同键拒绝，不使用 HTML/Markdown 或可执行内容：

```json
{"v":1,"type":"join_request", "...": "..."}
```

`v` 必须为整数 1，`type` 必填。中心不读它；客户端必须验证后再使用。

### 7.3 `join_request`（Intent 明文）

```json
{
  "v":1,
  "type":"join_request",
  "reply_key":"<32 字节 X25519 回复公钥 base64url>",
  "contact":{"qq":"123456789"}
}
```

`contact.qq` 必须符合 QQ 正则。只包含参与本次匹配必需的信息；v1 不发送头像、群号、
适配器 UID、森空岛凭据或自定义自由文本联系方式。发布方先验证 schema、QQ、
`reply_key` 长度及本地房间/同意/配额判断，再决定 accept/reject。

### 7.4 `join_response`（Accept 明文）

```json
{
  "v":1,
  "type":"join_response",
  "room":{
    "invite_text":"<整条游戏邀请原文，1–512 字符>",
    "code":"<符合本地房号正则的房号，默认 4–32 位字母数字>",
    "difficulty":"risk",
    "note":"<可选，0–40 字符>"
  },
  "members":[
    {"qq":"123456789","display_name":"房主","role":"host"}
  ]
}
```

- `room.invite_text` 原样保留供游戏内粘贴，不执行链接/HTML；`room.code` 必须与
  `invite_text` 中的房号一致（由客户端校验），不得仅凭 `code` 展示为已验证房源；
  `room.difficulty` 使用 §6.1 枚举；`note` 省略表示无。邀请原文/备注由中心看不到。
- `members` 是**截至接受时发布 bot 认为当前在场的成员快照**，1–4 项，必须含
  `role:"host"` 的发布方账号且每个 QQ 唯一；不要包含尚未确认的加入者本人。
  `display_name` 是 0–32 字符的不可信展示名，不得作为身份凭据。
- 加入方必须重新校验字段/长度/房号/成员、确认 `role` 唯一，再把响应交给本地
  流程并 confirm。v1 只定义一次性交换；确认之后中心不转发聊天、成员变更或更新
  名单（除 §6.5 的固定结束/撤销控制事件）。需要多成员名单持续同步属于应用层下一
  版本，不在传输层猜测。

## 8. 配额、限流与封禁的规范要求

### 8.1 用户联邦配额

- 默认每绑定/已核验森空岛 UID 每小时 6 个联邦单位（可按部署配置，按滚动 3600 秒
  计量）。主锚点是已核验森空岛 UID 的带服务端密钥 HMAC，跨实例、跨 grant、解绑
  重绑/换 QQ 持续累计；不得按客户端自报账号计数。
- `POST /v1/offers` 成功消耗 1 个不可退单位；`POST /v1/intents` 成功预留 1 个
  单位（可用余额需足够），仅 `confirm` 成功转为已消耗；reject/cancel/expire 或
  服务端撤销释放预留，不算完成加入。新 offer 续租/PATCH 不扣。没有可用单位时
  新建 offer/intent 返回 `429 user_quota_exceeded`，无副作用、不消费 ticket。
- 中心对用户配额是权威，不采信 bot 自报本地用量、退款或封禁。服务端到期、失败
  CAS、网络重试都不能重复扣/泄漏预留。产品若需要查看余额，可由服务端增加只读
  `GET /v1/quota`（bot+grant，返回该 binding 的限额、已消费、预留、重置时间），
  本版不要求客户端依赖它；不能返回其他绑定的信息。

### 8.2 速率与实例限额

- 中心必须实施两层配额：实例/运营者侧速率、并发与存量；绑定用户侧速率与存量。
  认证主体只取中心凭据/授权，不能取请求体 QQ 或 IP 作为公平性主体。示例默认：
  offer 写 60 次/分钟突发 10、活跃 offer≤50/实例；search 60 次/分钟突发 10；
  intent 创建 30 次/分钟突发 5、未决≤20/实例；绑定会话 30 次/小时突发 5；
  收件箱轮询 120 次/分钟；未认证失败 20 次/5 分钟/来源 IP。部署可调但必须由中心
  执行，不写死成客户端逻辑。超限返回 429，不产生副作用，客户端按 `Retry-After`
  退避，不用新幂等键或换凭据规避。
- 对 Skland 的出站请求必须由中心发起并限流、熔断、超时、总并发上限；bot 只能
  传 QQ 声明和查询自己会话，不能传任意 URL、token、cred 或让中心代理其请求。
- 重复越界且触发服务器可验证的硬信号时才由服务端自动 `SUSPENDED`（有限、可审计、
  可恢复）；举报/风险分不能单独自动永久封禁。用户/实例/运营者封禁状态、级联撤销
  和恢复按设计文档 §9；核心强制点：撤销/封禁提交后下个请求即 401/403，旧 grant、
  ticket、资源不复活，对端收到能释放占位的结束通知，已交付明文不可撤回。

### 8.3 解绑、历史数据与客户端义务

- `DELETE /v1/grants/{id}` 只能由持有该实例 bot 凭据的一方撤销自己实例的 grant；
  全局解绑/删除必须用户在中心托管页面重新扫码核验同一森空岛 UID 并明确确认，不能
  由 bot 凭据/grant 代办。中心页 URL、页面实现不在 bot 数据面规范内，但必须独立
  于 bot 文案、带明确作用范围和防 CSRF/重放；详情见设计文档 §4.4。
- 本地 `skland_bind` 或客户端自验记录是 `LOCAL_ONLY`，不得当 grant 证据或批量
  上传换取授权。旧中心 `LEGACY_UNVERIFIED` 行绝不签发 grant、不参与唯一性、不计
  配额/封禁，也不能被重放提升。只有中心扫码成功产生的新绑定有效；首次联邦使用
  必须重新扫码。旧本地数据不自动删除/覆盖，本地解绑与中心解绑是两件事。
- 客户端必须将中心签发的 grant 作为敏感 bearer 保存在服务端受保护存储，不进
  浏览器/群聊/日志；解绑或撤销后删除本地副本，不再用旧 grant 下单。中心解绑成功
  不表示 bot 本地 `skland_bind`/房间/联系人被删除；用户数据删除需各 bot 本地流程。

## 9. 版本兼容与实现顺序

- `/v1` 下只能做向后兼容的响应字段新增、可选请求字段新增和默认值调整；改变字段
  语义、必填性、认证或密文上下文必须发布新路径/新 `info` 标签和新应用 `v`。
- 所有接收方必须验证协议版本、枚举、长度、base64url、时间边界和状态；未知请求
  字段/未知明文 `v`/`type` 必须拒绝，不猜测、不降级。实现需覆盖设计文档 §13 验收点、
  状态机并发、幂等、解绑级联、绑定冲突、密钥/凭据不落日志和坏密文不交业务。
- 客户端实现顺序：wire 模型与 HPKE 工具 → 凭据/授权本地安全存储 → 绑定会话/
  轮询 → offer 心跳/撤回 → search/intent/inbox → accept/confirm/leave 与本地
  占位 → 配额/退避/解绑/历史本地绑定 UI。推荐先跑通单实例（本地无回归、联邦默认
  关闭）再与中心沙箱联调；未通过 §13 验收不得启用生产池。
