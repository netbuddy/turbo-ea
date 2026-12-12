# 15 · 日志文件、诊断端点与故障定位

> 目标：CAS 相关日志**写入一个固定文件**，并提供**一组诊断端点 + 一个实时控制台**，让管理员不用 `docker logs`、不用登服务器，就能按参考号/时间/用户/原因检索并查看完整登录链路。

## 1. 简化后的原则

1. **一个日志目录**：`/app/data/logs/cas/`，持久化卷，重启不丢。
2. **一个当前文件**：`cas.log`，JSONL，一行一条；按天轮转，保留 30 天。
3. **一个页面**：`/api/v1/auth/cas/diagnostics`，管理员打开即可搜索/查看。
4. **一组端点**：给脚本/自动化用，和页面共用同一套检索逻辑。
5. **一个参考号**：错误页显示 `trace_id`，粘贴到页面搜索框即可定位。
6. **不要求登录服务器**：管理员用 Turbo EA 账号（本地密码或 CAS）登录后直接访问诊断页。

## 2. 日志分层

| 层 | 位置 | 用途 |
|---|---|---|
| **CAS 日志文件** | backend 容器 `/app/data/logs/cas/cas.log`（持久卷） | CAS 每一步、耗时、错误、trace_id |
| **诊断端点/页面** | wrapper 注册的 `/api/v1/auth/cas/diagnostics/*` | 检索/查看文件日志、连通性检查 |
| **Turbo EA 审计日志** | `audit_log` 表 / Admin → Settings → Audit log | 安全事件（成功/失败/登出） |
| **edge nginx** | `nginx` 容器 stdout | 请求时间/IP/状态码 |
| **CAS-1 / CAS-2** | KIAM 服务器 | CAS 侧票据/登录日志 |

CAS 日志文件是**主证据**；审计日志是安全记录；两者用 `trace_id` 对齐。

> **事件视角**：`cas.*` 条目全部由 Turbo EA wrapper 写入，不是从 CAS-1/CAS-2
> 内部读取的。CAS 的 TGT/TGC、票据签发、登录页是否出现等内部状态不在日志里；
> `cas.callback` 只表示浏览器把 ticket 带回了 wrapper，`cas.validate.ok` 只表示
> CAS-2 返回了 `authenticationSuccess`，`ticket_hash` 是回调 ticket 的哈希。
> `auth.sso.*` 是 Turbo EA 自己的审计表。不要把“CAS 静默签票/TGC 仍存在”写成
> trace 事件；那些只能在 CAS/浏览器侧观察，不能由 Turbo EA 诊断端点推断。

### 2.1 事件谱系：每个节点证明了什么，不能证明什么

trace 不是“把 CAS 和 Turbo EA 的内部状态拼在一起”，而是**按时间排列 Turbo EA
自己产生或收到的事实**。一个节点只有两种合法来源：

1. wrapper 写出的一条日志（`cas.*`）；
2. Turbo EA 审计表的一条记录（`auth.sso.*`），按 `trace_id` 关联，并明确标注
   来源不同。

| 事件 | 来源 | 它证明的事实 | 它不能证明的事实 |
|---|---|---|---|
| `cas.start` | wrapper | wrapper 收到无 ticket 的入口，生成 state，准备跳 CAS-1 | CAS 是否可达、用户是谁、CAS 是否已有会话 |
| `cas.redirect` | wrapper | wrapper 返回了 302，目标是配置的 CAS-1 | 浏览器是否真的打开登录页、是否显示指纹表单 |
| `cas.callback` | wrapper | 浏览器把 ticket 带回了 wrapper | ticket 有效、state 已通过、CAS 为什么签票 |
| `cas.state.invalid/expired` | wrapper | wrapper 自己的 state/时效校验失败 | CAS 侧任何状态 |
| `cas.rate_limited` | wrapper | wrapper 的本地限流拒绝 | CAS 侧任何状态 |
| `cas.validate.request` | wrapper | wrapper 已经/即将向 CAS-2 发送 ticket 和 service | CAS 是否接受、ticket 与 service 是否匹配 |
| `cas.validate.ok` | wrapper | CAS-2 的响应是 `authenticationSuccess`，并返回了这些属性名 | 用户按了指纹、CAS 复用了 TGC、CAS 内部如何校验 |
| `cas.validate.failed` | wrapper | CAS-2 返回了 `authenticationFailure`（含厂商返回的 code/message） | code 之外的内部原因；不要替 CAS 下结论 |
| `cas.validate.unreachable/http_error` | wrapper | 从 wrapper 看，CAS-2 不可达/超时/HTTP 错误 | CAS 是否收到请求、CAS 内部是否出错 |
| `cas.identity.rejected` | wrapper | 本地身份映射/域名白名单拒绝 | CAS 返回的身份是否“真实” |
| `cas.account.missing/blocked/matched` | wrapper + 本地 DB | Turbo EA 本地 `users` 表的查询结果 | CAS 用户目录中是否存在这个人 |
| `cas.session.issued/failed` | wrapper | Turbo EA 自己签发/拒绝 JWT 和 marker | CAS 会话是否仍然有效 |
| `auth.sso.*` | 审计表 | Turbo EA 自己记录的安全审计 | CAS-1/CAS-2 的日志或内部状态 |

**写 trace 的五条硬规则：**

1. **每个节点必须有证据。** 没有对应日志行的事实，不画成节点；需要节点就先加
   日志事件，而不是在 UI 里推断。
2. **用“响应语言”，不用“动机语言”。** 写“CAS-2 返回 `authenticationSuccess`”，
   不写“CAS 验证了指纹”“CAS 复用了 TGC”“CAS 静默签票”。
3. **通过要有自己的事件。** `cas.state.ok` 只在一次性 state 取出成功后写出；
   UI 以这个节点为准，不要因为后续 `cas.validate.request` 出现就反推“state
   通过”，也不要凭空补一个没有日志行的成功节点。
4. **`cas.callback` 只表示收到 ticket。** 它在限流和 state 校验之前写出；不要
   把“收到 ticket”写成“ticket 已绑定”或“state 已通过”。
5. **跨源必须标源。** `/trace` 以 `cas.log` 为主，并按 `trace_id` 合并审计表
   `auth.sso.*`；每条事件的 `source` 必须是 `cas.log` 或 `audit_log`。审计查询
   失败时返回 `audit_error`，不要假装“没有审计行”。

**时间与耗时**：日志里没有 `duration_ms` 字段；trace 的耗时应由相邻事件的
`ts` 计算，并标注为“派生值”，不要写成 CAS 或 wrapper 记录的原始字段。

## 3. 日志文件

### 3.1 位置

```text
/app/data/logs/cas/
  cas.log                  # 当前文件
  cas.log.2026-12-08       # 轮转文件（按天）
  cas.log.2026-12-07
  ...
```

- `/app/data` 是 compose 的 `backend_data` 持久卷，容器重启/升级不丢；
- 默认不需要额外挂载。确实需要宿主机目录直接 `tail` 时，再在 override 里加：

```yaml
services:
  backend:
    volumes:
      - ./deploy/cas/logs:/app/data/logs/cas
```

（该目录必须先 `mkdir -p deploy/cas/logs` 并 `chown` 给容器用户，否则文件日志会退化为 stderr。）

查看：

```bash
docker compose exec backend tail -f /app/data/logs/cas/cas.log
docker compose exec backend grep 'C-8f3a2b1c' /app/data/logs/cas/cas.log*
```

### 3.2 格式

UTF-8、JSONL、一行一个 JSON：

```json
{"ts":"2026-12-08T12:35:04.450Z","level":"INFO","logger":"turboea.cas","event":"cas.validate.ok","trace_id":"C-8f3a2b1c","client_ip":"10.1.2.3","user":"zhangsan","service":"https://turbo-ea.example.com/api/v1/auth/cas/login.html","validate_host":"172.18.3.111","validate_port":27080,"http_status":200,"duration_ms":42,"ticket_hash":"9a8b7c6d","attributes":["USER_NAME","EMAIL","LOGON_ACCOUNT","USER_ID"]}
```

字段见第 5 节。

### 3.3 轮转与保留

- `TimedRotatingFileHandler(when="midnight", backupCount=N, utc=True, encoding="utf-8")`；
- Phase 2 固定保留 **30 天**（`CasLogger(backup_days=30)`；暂不提供 env）；
- 当前文件与轮转文件都在同一目录；
- Phase 2 同时镜像到 stdout（`CasLogger(stdout=True)`），方便 `docker logs`；
- 文件由容器内 `APP_UID` 创建；宿主机挂载时保持同一 UID。

> 单 backend 进程写文件是安全的。如果未来多副本，每个 pod 有本地文件；诊断端点只读本 pod 文件，跨副本用日志平台聚合。

### 3.4 配置

| 变量 | 默认 | 说明 |
|---|---|---|
| `TURBO_EA_CAS_LOG_DIR` | `/app/data/logs/cas` | 日志目录 |
| `TURBO_EA_CAS_LOG_LEVEL` | `INFO` | `INFO`/`WARNING`/`ERROR`/`DEBUG` |
| `TURBO_EA_CAS_LOG_LEVEL` | `INFO` | 日志级别 |
| （Phase 7）`TURBO_EA_CAS_DIAG_*` | — | 诊断端点配置在 Phase 7 加入；Phase 2 只写文件 |

## 4. trace_id

每次 CAS 登录尝试生成一个短 ID，例如 `C-8f3a2b1c`：

1. 无 ticket 分支生成；
2. 写入 `cas_trace` cookie（path=`/api/v1/auth/cas`，10 分钟，HttpOnly）；
3. 302 到 CAS-1；
4. CAS 回跳时读取；
5. 每一条日志、错误页、审计 `context` 都带它。

`cas_trace` 是错误页追踪号；登录目的地 `next_path` 存在服务端 state entry，不再下发 `cas_next` cookie。

## 5. 字段与事件目录

### 5.1 字段

| 字段 | 说明 |
|---|---|
| `ts` | UTC ISO8601，毫秒 |
| `level` | INFO / WARNING / ERROR |
| `logger` | 固定 `turboea.cas` |
| `event` | 固定事件名 |
| `trace_id` | 本次登录参考号 |
| `client_ip` | `X-Real-IP` |
| `user` | 登录账号/邮箱（按 PII 策略可打码） |
| `service` | Turbo EA 的 service URL（不含 ticket） |
| `login_host/port` | CAS-1 |
| `validate_host/port` | CAS-2 |
| `http_status` | CAS-2 返回码 |
| `duration_ms` | CAS-2 耗时 |
| `ticket_hash` | ST 的 SHA-256 前 8 位 |
| `reason` | 固定原因码 |
| `cas_code` | CAS 的 `authenticationFailure.code` |
| `attributes` | **字段名列表**，不是值 |

### 5.2 事件

| event | level | 何时 |
|---|---|---|
| `cas.config.loaded` | INFO | 启动加载配置 |
| `cas.config.invalid` | ERROR | 配置缺失/URL 非法 |
| `cas.start` | INFO | 无 ticket 分支，生成 trace_id |
| `cas.start.reused` | INFO | 同一浏览器已有未完成 state；复用原 trace/state，避免第二条无回调轨迹 |
| `cas.start.prefetch_ignored` | INFO（无 trace_id） | 浏览器 prefetch/prerender；不建 state、不跳 CAS、不进入轨迹列表 |
| `cas.next.rejected` | WARNING | `next` 非法，回落 `/` |
| `cas.redirect` | INFO | 302 到 CAS-1 |
| `cas.callback` | INFO | 带 ticket 回到 backend（只表示收到，尚未限流/state 校验） |
| `cas.rate_limited` | WARNING | 本地限流拒绝 |
| `cas.state.invalid` | WARNING | state Cookie/query 不匹配 |
| `cas.state.expired` | WARNING | state 已消费/过期 |
| `cas.state.query_missing` | WARNING | CAS 未保留 `?state=`，改用 Cookie 证明 |
| `cas.state.ok` | INFO | state 一次性校验通过 |
| `cas.validate.request` | INFO | 请求 CAS-2 |
| `cas.validate.ok` | INFO | CAS-2 成功 |
| `cas.validate.failed` | WARNING | `authenticationFailure` |
| `cas.validate.unreachable` | ERROR | 连接失败/超时 |
| `cas.validate.parse_error` | ERROR | JSON 解析失败 |
| `cas.identity.rejected` | WARNING | 缺 email/域名不允许 |
| `cas.account.missing` | WARNING | CAS 邮箱没有对应本地账号 |
| `cas.account.blocked` | WARNING | 本地用户停用/到期 |
| `cas.account.matched` | INFO | 按邮箱匹配到本地账号 |
| `cas.session.issued` | INFO | JWT + marker 已设置 |
| `cas.session.failed` | ERROR | 会话签发失败 |
| `cas.logout` | INFO | 应用主动登出 |
| `cas.slo.received` | INFO（二期） | CAS 登出通知 |
| `cas.slo.rejected` | WARNING（二期） | 通知来源/格式非法 |
| `cas.diagnostics.access` | INFO | 有人访问诊断端点/页面 |

**Emitter（F26）**：

- `cas.session.issued` / `cas.session.failed`：由 `src/turboea_cas/login.py` 在 `_issue_session` 前后发出；只在 CAS 回调路径生效，避免本地/OIDC 登录刷屏；
- `cas.logout`：由 `src/turboea_cas/` 对 `POST /api/v1/auth/logout` 的响应中间件发出（看到 2xx 后记录）；如果实现成本高，就从事件表删除，不要在文档里保留不存在的 emitter；
- `cas.start`/`cas.redirect`/`cas.callback`：路由内直接写；
- `cas.account.*`：`login.py` 内直接写。

## 6. 默认不记录的内容与 raw 调试开关

默认（`TURBO_EA_CAS_LOG_RAW=false`）：

- ❌ 原始 ST；只记 `ticket_hash`；
- ❌ 完整 `attributes` 值（PII）；只记字段名；
- ❌ Cookie / JWT / 密码 / 密钥；
- ❌ 带 ticket 的完整 URL；
- ❌ 完整 CAS 响应；失败时只记厂商返回的 code/message（截断）。

调试时（`TURBO_EA_CAS_LOG_RAW=true`，**默认关闭**）：

- `cas.callback` / `cas.validate.request` 增加原始 `ticket`；
- `cas.validate.ok` / `cas.validate.failed` 增加 `cas_response`（CAS-2 原始响应，可能含完整邮箱和属性值）；
- 日志因此是**敏感数据**；诊断端点仍只允许 `admin.events` 或 `TURBO_EA_CAS_DIAG_TOKEN`，但日志文件、`docker logs`、日志平台都必须按秘密保护；
- 不要把 raw 日志附到工单、发到群聊或长期保留；排查完改回 `false`。

## 7. 原因码

| reason | 含义 | 处理 |
|---|---|---|
| `config_error` | 配置缺失/URL 非法 | 看 `cas.config.invalid` |
| `cas2_unreachable` | 连不上 CAS-2 | 网络/防火墙/端口/DNS |
| `cas2_timeout` | CAS-2 超时 | 网络/负载/超时 |
| `cas2_http_error` | CAS-2 4xx/5xx | 看 CAS-2 日志 |
| `invalid_ticket` | ST 不存在/过期/已用 | 查 TTL/重放/票据共享 |
| `invalid_service` | service 不一致 | 核对派生 service URL |
| `parse_error` | 响应格式不符 | 用探针确认 CAS-2 接受 `format=json` |
| `no_email` | 无 EMAIL | 确认 CAS 属性名/补属性 |
| `domain_rejected` | 域名不允许 | 加白名单 |
| `no_account` | CAS 邮箱没有对应本地账号 | 管理员在 Users 页面创建该邮箱 |
| `inactive` | 用户停用 | 检查 `is_active` |
| `expired` | 访问到期 | 检查 `access_expires_at` |
| `state_invalid` | `cas_state` 缺失/不匹配/过期 | 重新从 Turbo EA 发起登录 |
| `rate_limited` | 回调超过每 IP 限额 | 检查是否被刷/误配置 |
| `cas_disabled` | `TURBO_EA_CAS_ENABLED=false` | 预期行为 |
| `session_failed` | JWT/cookie 失败 | 查 `SECRET_KEY` |
| `next_rejected` | `next` 非法 | 正常防护 |

## 8. 错误页

```text
登录失败
参考号：C-8f3a2b1c
原因：CAS 校验失败（ticket 无效或已过期）
请把参考号发给管理员，或在诊断页搜索该参考号。
```

不显示内部 URL/堆栈/CAS 原始响应。

## 9. 审计关联

wrapper 写：

```text
auth.sso.failed
reason=invalid_ticket
context={"provider":"cas","trace_id":"C-8f3a2b1c"}
```

Security & admin log 与 CAS 日志文件用同一个 trace_id。

## 10. 启动自检

```json
{"event":"cas.config.loaded","login_host":"ssl.xxx.net","login_port":10443,"validate_host":"172.18.3.111","validate_port":27080,"service":"https://turbo-ea.example.com/api/v1/auth/cas/login.html","format":"json","email_attr":"EMAIL","subject_attr":"USER_ID","allow_domains":["corp.local"],"timeout":10}
```

- 配置错误 → ERROR 并拒绝启动；
- CAS-2 连通性 → WARNING，不阻塞启动。

## 11. 诊断端点

### 11.1 当前实现（2026-12-09）

> **已落地：实时 HTML 控制台 + 三个只读 JSON 端点**。控制台在浏览器里带
> HttpOnly Cookie 调 `/logs` 与 `/trace/{id}`，展示轨迹列表、事件线、每个
> 事件的原始 JSON、筛选和结果分布。日志导出与 CAS-2 连通性检查仍未实现。

基础路径：

```text
/api/v1/auth/cas/diagnostics
```

| 方法/路径 | 作用 |
|---|---|
| `GET /` | 浏览器：token 登录页或实时控制台；`Accept` 不含 HTML 或 `?format=json` 时返回摘要 JSON |
| `GET /logs` | 检索 JSONL（`trace_id` / `level` / `q` / `since` / `limit`） |
| `GET /trace/{trace_id}` | 一个参考号的完整链路，按时间正序 |

实际参数：

| 参数 | 说明 |
|---|---|
| `trace_id` | `C-` 加 8–64 位十六进制；精确匹配 |
| `level` | **最低级别**：`WARNING` 包含 WARNING/ERROR/CRITICAL |
| `q` | 大小写不敏感的子串搜索（event / user / reason 等） |
| `since` | `15m` / `2h` / `7d` |
| `limit` | 默认 200，最大 1000 |

响应包含 `files`、`scanned_files`、`scanned_lines`、`truncated`、`entries`。
`trace` 响应还包含 `trace_id`、`sources`（`cas.log` / `audit_log` 计数）和每条
事件的 `source`。trace 以 `cas.log` 为主，并按 `details.context.trace_id`
合并 `audit_log` 行；审计查询失败时仍返回 cas.log，并给出 `audit_error`。
默认不返回 ticket/Cookie/原始 CAS 响应；`TURBO_EA_CAS_LOG_RAW=true` 时它们
会出现在 `cas.log` 条目中，端点按日志原样返回。

权限：Turbo EA 登录 + `admin.events`，或 `TURBO_EA_CAS_DIAG_TOKEN`。浏览器用
`POST /login` 表单换取 1 小时 HttpOnly 诊断 Cookie；API 客户端用
`X-CAS-Diag-Token` 请求头。

### 11.2 权限

> 当前实现支持 **Turbo EA 登录 + `admin.events`**，或配置
> `TURBO_EA_CAS_DIAG_TOKEN` 后使用 `X-CAS-Diag-Token` 请求头。控制台和 trace
> 合并已实现；下面的 DB 审计写入和日志导出仍未实现。

- 需要 Turbo EA 登录 + **`admin.events`**，或匹配 `X-CAS-Diag-Token`（Security & admin log / 审计日志的权限键；`admin.settings` 不是审计权限）；
- 或 `TURBO_EA_CAS_DIAG_TOKEN`：浏览器 `POST /login` 设置 1 小时 HttpOnly
  `cas_diag_token` Cookie；API 客户端用 `X-CAS-Diag-Token` 请求头。常量时间比较；
  当前未做 IP 限流，建议用防火墙限制来源；
- 非管理员返回 403；token 错误返回 401，不泄露配置；
- 请求本身写：文件日志 `cas.diagnostics.access` + DB 审计 `access.cas.diagnostics`（`audit_log.record`，context 含 `trace_id`/`remote_ip`/查询摘要；需要同步审计 UI 的 action 词表）；
- 页面/JSON 响应加 `Cache-Control: no-store`、`X-Content-Type-Options: nosniff`；HTML 页面加 CSP（`default-src 'none'; script-src 'nonce-…'; style-src 'nonce-…'`）；
- 所有写进 HTML 的日志字段必须 HTML 转义（`html.escape`），禁止把原始日志拼进 `innerHTML`。

### 11.3 `GET /logs`

> 下面是完整目标设计；当前实现只支持 11.1 表中的 `trace_id` / `level` / `q` / `since` / `limit`。

查询参数：

| 参数 | 说明 |
|---|---|
| `trace_id` | 精确匹配 |
| `event` | 精确/前缀 |
| `level` | INFO/WARNING/ERROR |
| `reason` | 原因码 |
| `user` | 账号/邮箱 |
| `q` | 自由文本（event/reason/user/message/trace） |
| `since` / `until` | ISO8601 或相对 `1h`/`24h`/`7d`；默认 24h |
| `limit` | 默认 100，最大 500 |
| `offset` | 分页 |
| `order` | `desc`（默认）/`asc` |

响应：

```json
{
  "items": [ { "ts": "…", "level": "WARNING", "event": "cas.validate.failed", "trace_id": "C-…", "reason": "invalid_ticket", "ticket_hash": "9a8b7c6d", "duration_ms": 35 } ],
  "total": 12,
  "limit": 100,
  "offset": 0,
  "has_more": false,
  "files_scanned": ["cas.log", "cas.log.2026-12-08"],
  "malformed_lines": 0
}
```

示例：

```bash
curl -s -b "access_token=…" \
  'https://turbo-ea.example.com/api/v1/auth/cas/diagnostics/logs?trace_id=C-8f3a2b1c'

curl -s -b "access_token=…" \
  'https://turbo-ea.example.com/api/v1/auth/cas/diagnostics/logs?level=ERROR&since=7d&limit=50'
```

### 11.4 `GET /logs/{trace_id}`（后续设计；当前是 `GET /trace/{trace_id}`）

返回该 trace 的完整链路（按时间正序）：

```json
{
  "trace_id": "C-8f3a2b1c",
  "first_seen": "…",
  "last_seen": "…",
  "outcome": "failure",
  "reason": "invalid_ticket",
  "user": "zhangsan",
  "entries": [ … ]
}
```

### 11.5 `GET /logs/export`

- 同样的筛选参数；
- 返回 `application/x-ndjson`，`Content-Disposition: attachment; filename="cas-logs-…ndjson"`；
- 最大 20MB / 10 万行（可配 `TURBO_EA_CAS_DIAG_EXPORT_MAX_MB`）；
- 用于工单/支持包。

### 11.6 `GET /summary`

```json
{
  "window_hours": 24,
  "success": 42,
  "failure": 3,
  "errors": 1,
  "by_reason": {"invalid_ticket": 2, "no_email": 1},
  "last_error": {"ts": "…", "event": "cas.validate.unreachable", "reason": "cas2_timeout"},
  "files": [{"name": "cas.log", "size": 123456, "modified": "…"}],
  "config": {"login_host": "ssl.xxx.net", "login_port": 10443, "validate_host": "172.18.3.111", "validate_port": 27080, "service": "https://…", "format": "json"}
}
```

### 11.7 `POST /check`

用**无效 ticket** 调一次 CAS-2，证明网络/协议通：

```json
{
  "cas2": {"reachable": true, "http_status": 200, "latency_ms": 35, "cas_code": "INVALID_TICKET"},
  "cas1_tcp": {"checked": false, "reason": "browser-facing; not checked from backend"}
}
```

- 允许 `cas_code=INVALID_TICKET`：说明 CAS-2 可达且协议正常；
- 连接失败/超时 → `reachable: false` + `error`。

### 11.8 `GET /attempts`

内存 ring buffer（最近 200 条）：

```json
[{"ts":"…","trace_id":"C-…","outcome":"failure","reason":"invalid_ticket","user":"zhangsan","duration_ms":35,"ticket_hash":"9a8b7c6d"}]
```

## 12. 诊断页面（已实现：实时控制台）

`GET /api/v1/auth/cas/diagnostics` 返回一个内嵌 HTML/CSS/JS 的控制台（不依赖
前端构建）。登录页仍是服务端表单；登录后的页面是静态壳，浏览器带 HttpOnly
Cookie 调 `/logs` 与 `/trace/{id}`：

- 顶部状态：CAS-1/CAS-2 地址/端口、账号模型、日志大小、raw 调试标识；
- 最近 24 小时轨迹列表：时间、掩码身份、结果、轨迹、跨度；
- 筛选：全部/需关注/已进入/未回调/已登出，按掩码邮箱、trace_id、原因搜索；只有
  `cas.start`/`cas.redirect` 而没有 `cas.callback` 的轨迹归入“未回调”，并明确
  说明这是重复导航/中途关闭，不是认证失败；`cas.logout` 单独成行，带
  `login_trace_id` 指向原登录轨迹；
- 点击一行：展开该 trace 的完整事件线，`cas.log` 与 `audit_log` 用 source 标识；
- inspector 顶部显示解析后的 **CAS 返回数据**（`cas_response`）；旧日志没有该字段时
  明确说明“产生于 raw 调试开启前”，不伪造内容；
- 显示时间统一为 **UTC+8**；每个事件的原始 `ts` 仍是 UTC，避免混淆；
- 每个事件旁有“原始数据”开关，显示该事件的原始 JSON（raw 模式含 ticket/CAS 响应）；
- 按钮：刷新、复制 trace_id、主题切换、退出诊断、打开日志 JSON；
- 重复发起：浏览器对同一个入口连续导航时，第二次若带着仍有效的 `cas_state`，
  复用原 trace/state，并写 `cas.start.reused`；不会再生成一条孤立的“未回调”行；
- 预取/预渲染：`Sec-Purpose` / `Purpose` 含 prefetch/prerender 的请求直接返回 204，
  只写无 trace_id 的 `cas.start.prefetch_ignored`，不产生轨迹；
- 登出：官方 `/api/v1/auth/logout` 返回 200 时，中间件写 `cas.logout`，
  用登录时留下的 `cas_login_trace` Cookie 关联原登录，用 `cas_login_user`
  Cookie 记录掩码身份；两个 Cookie 同时删除。旧登出日志没有 `user` 字段时，
  页面从 `login_trace_id` 对应的登录轨迹推导身份，但原始 JSON 不改写；
- 页面 `Cache-Control: no-store`、`nosniff`，CSP 为
  `default-src 'none'; script-src 'nonce-…'; style-src 'nonce-…'; connect-src 'self'`；
- 动态文本走 `escapeText` / `textContent`，原始 JSON 只放进 `<pre>` 的文本节点；
  不把日志拼进 `innerHTML`。

> 页面是**部署级 ops 页面**，不经过 React/MUI/i18n；这是本方案对“所有 UI 用 MUI + i18n”的唯一例外，理由与范围写在 `deploy/cas/README.md`。页面必须自己做 HTML 转义 + CSP，见 11.2。

管理员出问题时的最短路径：

```text
打开 https://turbo-ea.example.com/api/v1/auth/cas/diagnostics
→ 在“参考号”里粘贴 C-…
→ 看到完整链路和 reason
```

如果 CAS 登录坏了，管理员可以用本地密码在 `/login` 登录，再打开诊断页。

## 13. 检索实现

- 文件是 JSONL；逐行解析；
- 先查内存 ring buffer（最近 200 条）；
- 再按天倒序扫描 `cas.log*`；
- 默认 `since=24h`，最大 30 天；
- 每行解析失败计入 `malformed_lines`，不阻断；
- `limit` 最大 500；导出单独限流；
- 结果按 `ts` 倒序（或 `order=asc`）；
- `files_scanned` 告诉调用方查了哪些文件。

## 14. 安全

- 端点/页面仅管理员；`X-CAS-Diag-Token` 兜底；
- 默认日志顶层字段已脱敏；`TURBO_EA_CAS_LOG_RAW=true` 时主动记录原始 ticket 和
  CAS 响应，此时日志与 token 都按秘密管理；
- 不接受用户指定的文件路径；只扫描固定日志目录；
- 导出大小/行数上限；搜索限流；
- `Cache-Control: no-store`；
- 访问写 `cas.diagnostics.access`；
- 生产环境默认关闭 raw；开启必须有明确的排障窗口和回收动作。

## 15. 故障定位矩阵

| 现象 | 先看 | 可能原因 | 处理 |
|---|---|---|---|
| 打不开 CAS-1 登录页 | 浏览器/网络；日志只有 `cas.start/redirect` | DNS/TLS/端口 | 从用户机器访问 CAS-1 |
| `invalid_ticket` | `cas.validate.failed` + CAS-2 日志 | ST 过期/已用/service 不一致/票据不共享 | 重新登录；核对 service；找厂商 |
| `invalid_service` | 派生 service URL | service 未登记/不一致 | 精确核对并登记 |
| `cas2_unreachable/timeout` | `cas.validate.*`；`/check` | 网络/防火墙/CA | 放通 backend→CAS-2 |
| `parse_error` | `format`/响应片段 | CAS 是否返回 JSON | 用探针确认 `format=json` |
| `no_email` | `cas.identity.rejected` | EMAIL 未下发 | 确认属性名/补属性 |
| `no_account` | `cas.account.missing` | 本地没有该邮箱 | 管理员建号 |
| 302 循环 | marker/cookie 日志 | marker 没设/CAS TGC | 查 cookie/TLS |
| 登录后 401 | `/auth/me`/cookie | JWT 未设/Secure | 查 HTTPS/`X-Forwarded-Proto` |
| 门户被跳 CAS | frontend nginx | `/portal/` 未豁免 | 修 location |

## 16. 向 CAS 管理员索取

- 失败时间（秒级）；
- ST（如 CAS 日志能查）；
- `authenticationFailure.code`；
- service 登记字符串；
- ST/TGT TTL；
- CAS-1/CAS-2 是否共享票据库；
- 两台服务器时钟是否同步；
- CAS-2 HTTP/HTTPS、防火墙/网关。

## 17. 保留/运维

- 日志文件固定保留 30 天（Phase 2 不提供 env）；
- 审计日志默认 365 天；
- 宿主机挂载目录便于 `tail`/备份；
- 单 backend 进程；多副本时用日志平台聚合。

## 18. 测试

- 文件：JSONL 格式、轮转、保留、trace_id；
- 端点：权限（403/200）、过滤、分页、排序、trace 详情、导出上限、路径遍历拒绝；
- 页面：加载真实 `/logs`、搜索/筛选、点击 trace、原始 JSON、CSP/转义、登出记录；
- 默认脱敏：无原始 ticket、无 attributes 值；raw 开关开启时断言 ticket /
  cas_response 出现；
- 仿真器制造 `invalid_ticket`/`invalid_service`/超时/缺 EMAIL，断言日志和端点能查到原因；
- 升级：日志字段/端点稳定。

## 19. 实施清单

- [ ] `TimedRotatingFileHandler` + JSON formatter + trace_id filter；
- [ ] `/app/data/logs/cas` 目录与 compose 挂载；
- [ ] `cas_trace` cookie + 错误页参考号；
- [x] `/diagnostics` 页面与端点；实时控制台已接入 `/logs` 与 `/trace`；
- [ ] 管理员权限 + `X-CAS-Diag-Token`；
- [ ] 检索/导出/`/check`；
- [ ] 审计 context 加 trace_id；
- [ ] 排障矩阵交付运维；
- [ ] 仿真器故障用例。
