# Turbo EA × KIAM CAS 安装配置手册

> **适用版本**：Turbo EA `2.201.2`（官方镜像不改、不重建）  
> **交付包**：`turbo-ea-cas-2.201.2-r6.tar.gz`  
> **文档版本**：2026-12-11  
> **用途**：内网测试 / 受控试点（不是最终生产签收文档）

---

## 0. 先读这一页

这套方案只做一件事：

> **CAS（KIAM）证明“你是谁”，Turbo EA 用这个企业邮箱去匹配一个已经存在的本地账号。**

它**不会**：

- 自动创建 Turbo EA 用户
- 按 CAS 属性映射角色
- 把 CAS 的 TGT/TGC 写进 Turbo EA
- 修改 Turbo EA 官方镜像或官方源码

所有 Turbo EA 用户仍然由管理员在 **Users** 页面创建。CAS 登录成功的条件是：

1. CAS-1 登录成功，浏览器带回 ticket；
2. CAS-2 `serviceValidate` 返回 `authenticationSuccess`；
3. 返回的 `EMAIL` 属于配置的白名单域；
4. Turbo EA 本地 `users.email` 存在且账号处于启用/未过期状态。

任何一步不满足，都不会创建账号。

> **测试版特别注意**：本手册面向“内网测试/受控试点”。真实 KIAM 登录、真实 KIAM 登出、正式 CA 证书、故障演练和回滚演练完成前，不要把它当作全量生产上线。

---

## 1. 交付包内容

解压后目录结构：

```text
turbo-ea-cas-2.201.2-r6/
  INSTALL.md                         # 本手册
  RELEASE-NOTES.md                   # 版本说明与已知限制
  SHA256SUMS                         # 包校验
  deploy/
    cas/
      up-cas.sh                      # 启动脚本
      README.md                      # 英文快速说明（参考）
      INSTALL.md                     # 本手册副本
      UPGRADE.md                     # 升级后的 CAS 验证流程
      src/                           # wrapper 源码
      config/
        docker-compose.cas.yml       # compose override
        cas.env.example              # 环境变量模板（必须复制为 cas.env）
        frontend-nginx.conf          # frontend nginx 配置副本
        .gitignore
      tests/                         # 80 项单元/API/UI 测试 + E2E 脚本
      tools/
        probe.py                     # CAS 属性探针
        verify-upgrade.sh            # 升级验证：compat_check + 80 项测试
        diagnostics-prototype.html   # 诊断页设计参考
        diagnostics-dashboard.png    # 实际诊断页截图
      simulator/                     # 可选：本地 CAS 仿真器（不含私钥）
```

**没有包含**：

- `config/cas.env`（含环境地址/诊断 token，必须由现场创建）
- 任何真实密码、真实 token、私钥
- 官方 Turbo EA 镜像或源码

校验：

```bash
sha256sum -c SHA256SUMS
```

---

## 2. 架构与登录流程

```text
浏览器
  │  GET http://<TURBO_EA_HOST>/
  ▼
edge nginx
  │  无 turboea_signed_in marker
  ▼
frontend nginx
  │  302 /api/v1/auth/cas/login.html?next=/
  ▼
backend wrapper（cas_boot:app）
  │  生成 state，302
  ▼
CAS-1（浏览器访问）
  │  指纹/登录，302 回 service?ticket=ST-...
  ▼
backend wrapper
  │  校验 state；调用 CAS-2
  ▼
CAS-2（backend 访问）
  │  serviceValidate?format=json
  ▼
wrapper
  │  CAS-2 返回 authenticationSuccess
  │  用 EMAIL 查本地 users
  │  命中/启用 → 发 Turbo EA JWT + marker
  ▼
浏览器进入原页面
```

双 CAS 服务器：

- **CAS-1**：浏览器访问，负责登录页、指纹、TGC、签发 ST
- **CAS-2**：Turbo EA 后端访问，负责 `serviceValidate`

登出：

```text
POST /api/v1/auth/logout
  ├─ 后端清 JWT Cookie
  ├─ 写本地 cas.logout（含掩码用户 + 原登录 trace）
  └─ 前端读取 proxy_logout_url
       └─ 浏览器 GET <CAS_LOGOUT_URL>
            └─ CAS 清 TGC 会话
```

> 登出请求是**浏览器导航**，不是 Turbo EA 后端直接调用 CAS。  
> 如果 KIAM 的 `/sso/logout` 不接受 GET，当前前端流程不适用，必须先适配再上线。

---

## 3. 前置条件

### 3.1 现有 Turbo EA

目标机必须已经运行官方 Turbo EA `2.201.2`，至少有：

```text
turboea-db-1
turboea-backend-1
turboea-frontend-1
turboea-nginx-1
```

检查：

```bash
cd <TURBO_EA_ROOT>
cat VERSION
docker compose ps
grep -E '^(TURBO_EA_TAG|HOST_PORT)=' .env
```

建议先备份：

```bash
docker compose ps > /tmp/turboea-compose-before-cas.txt
cp -a deploy /tmp/deploy-before-cas-$(date +%Y%m%d-%H%M%S)
cp -a .env /tmp/turboea-env-before-cas-$(date +%Y%m%d-%H%M%S)
```

数据库备份按现有运维流程执行。

### 3.2 网络与证书

| 方向 | 要求 |
|---|---|
| 用户浏览器 → Turbo EA | 能访问 `http://<TURBO_EA_HOST>` 或 HTTPS 地址 |
| 用户浏览器 → CAS-1 | 能访问 `https://<CAS1_HOST>:<CAS1_PORT>/sso/login` |
| backend 容器 → CAS-2 | 能访问 `http://<CAS2_HOST>:<CAS2_PORT>/sso/p3/serviceValidate`，或 HTTPS |
| 所有主机 | 时钟同步（NTP），偏差不要超过几分钟 |

证书：

- CAS-1 是 HTTPS，浏览器必须信任其证书；否则用户会看到证书错误。
- CAS-2 如果也是 HTTPS，backend 容器必须信任其 CA；必要时配置 `TURBO_EA_CAS_CA_BUNDLE` 并挂载 CA 文件。
- 不要在生产环境关闭 TLS 校验。

### 3.3 KIAM 侧登记

必须先向 KIAM 管理员登记 **完全一致的 service URL**（路径固定）：

```text
http://<TURBO_EA_HOST>/api/v1/auth/cas/login.html
```

如果 Turbo EA 使用 HTTPS：

```text
https://<TURBO_EA_HOST>/api/v1/auth/cas/login.html
```

该地址由 `TURBO_EA_CAS_PUBLIC_URL`（origin）+ 固定路径自动派生，启动日志的
`service_url` 会显示准确值。

要求：

- 协议、主机、端口、路径完全一致；
- path 固定为 `/api/v1/auth/cas/login.html`，不能多斜杠、不能省略 `/api`；
- **KIAM 回调时直接给 service 追加 `?ticket=ST-...`，不判断 service 是否已有查询参数**，因此本方案使用 `TURBO_EA_CAS_STATE_IN_SERVICE=false`，service URL 必须与登记值完全一致、不带查询参数；
- 只有确认 KIAM 能在 service 已有 query 时正确追加 `&ticket=...`，才可设为 `true`（此时 service URL 会带 `?state=`）。

#### 3.3.1 回调路径固定为 login.html

回调路径是应用的 API 契约，不是配置项：**只配置 Turbo EA 对外的 origin
（协议 + 主机 + 端口），path 固定为 `/api/v1/auth/cas/login.html`**。

`TURBO_EA_CAS_SERVICE_URL` 已删除。backend 用
`TURBO_EA_CAS_PUBLIC_URL`（未设置时回退 `TURBO_EA_PUBLIC_URL`）派生：

```text
<TURBO_EA_CAS_PUBLIC_URL>/api/v1/auth/cas/login.html
```

把这个完整地址登记到 KIAM。若该变量带了路径、查询或片段，backend 会在启动时
记 `cas.config.invalid` 并禁用 CAS（本地登录保留），不会等到回调时才 404。

前端 marker 跳转已固定为
`return 302 /api/v1/auth/cas/login.html?next=$uri`，无需按部署修改。

### 3.4 本地管理员

先确认可以用本地密码登录：

```text
http://<TURBO_EA_HOST>/login
```

保留至少一个本地破窗管理员。CAS 出问题时，管理员仍能通过 `/login` 进入。

所有业务用户由管理员在 **Users → Create user** 创建，邮箱必须是企业邮箱，和 CAS 返回的 `EMAIL` 完全一致（大小写不敏感）。

---

## 4. 安装

### 4.1 拷贝包

把 tar 包上传到目标机，例如 `/tmp`：

```bash
cd /tmp
tar xzf turbo-ea-cas-2.201.2-r6.tar.gz
```

假设 Turbo EA 根目录是 `/opt/turbo-ea`：

```bash
TURBO_EA_ROOT=/opt/turbo-ea

# 1) 备份现有 deploy/cas（如果存在）
if [ -d "$TURBO_EA_ROOT/deploy/cas" ]; then
  mv "$TURBO_EA_ROOT/deploy/cas" \
     "$TURBO_EA_ROOT/deploy/cas.bak.$(date +%Y%m%d-%H%M%S)"
fi

# 2) 复制新的 deploy/cas
mkdir -p "$TURBO_EA_ROOT/deploy"
cp -a /tmp/turbo-ea-cas-2.201.2-r6/deploy/cas "$TURBO_EA_ROOT/deploy/"

# 3) 保留手册
cp /tmp/turbo-ea-cas-2.201.2-r6/INSTALL.md "$TURBO_EA_ROOT/INSTALL-CAS.md"
```

不要覆盖已有的 `cas.env`。如果旧目录里已有 `cas.env`，先从备份中取回或重新创建。

### 4.2 创建 cas.env

```bash
cd "$TURBO_EA_ROOT"
cp deploy/cas/config/cas.env.example deploy/cas/config/cas.env
chmod 600 deploy/cas/config/cas.env
vi deploy/cas/config/cas.env
```

模板如下（把 `<...>` 替换为现场值）：

```bash
CAS_LOGIN_URL=https://<CAS1_HOST>:<CAS1_PORT>/sso/login
CAS_VALIDATE_URL=http://<CAS2_HOST>:<CAS2_PORT>/sso/p3/serviceValidate
CAS_LOGOUT_URL=https://<CAS1_HOST>:<CAS1_PORT>/sso/logout

# Turbo EA 对外 origin（协议+主机+端口），不要带路径。
# 回调路径固定为 /api/v1/auth/cas/login.html，程序自动拼接；
# KIAM 登记的就是这个完整地址：
TURBO_EA_CAS_PUBLIC_URL=http://<TURBO_EA_HOST>

TURBO_EA_CAS_ALLOWED_DOMAINS=<CORP_DOMAIN>

TURBO_EA_CAS_EMAIL_ATTRIBUTE=EMAIL
TURBO_EA_CAS_LOGIN_ATTRIBUTE=LOGON_ACCOUNT
TURBO_EA_CAS_NAME_ATTRIBUTE=USER_NAME

TURBO_EA_CAS_ENABLED=true
# 生产门禁：CAS 已启用但不可用时 /api/health 返回 503，容器 unhealthy。
# 这是部署失败告警，不要为了让健康检查变绿而关掉它。
TURBO_EA_CAS_REQUIRED=true
TURBO_EA_CAS_STATE_TTL=600
# KIAM 直接追加 ?ticket=，必须保持 false；改 true 会把 ticket 吞进 state
TURBO_EA_CAS_STATE_IN_SERVICE=false
TURBO_EA_CAS_RATE_LIMIT=20
TURBO_EA_CAS_TIMEOUT=10

TURBO_EA_CAS_LOG_DIR=/app/data/logs/cas
TURBO_EA_CAS_LOG_LEVEL=INFO
TURBO_EA_CAS_LOG_RAW=false

# 生成：python3 -c 'import secrets; print(secrets.token_urlsafe(32))'
TURBO_EA_CAS_DIAG_TOKEN=<生成一个 43 位随机字符串>
```

### 4.3 变量说明

| 变量 | 必填 | 说明 |
|---|---|---|
| `CAS_LOGIN_URL` | 是 | CAS-1 登录页，浏览器访问 |
| `CAS_VALIDATE_URL` | 是 | CAS-2 `serviceValidate`，backend 访问 |
| `CAS_LOGOUT_URL` | 建议 | CAS-1 `/sso/logout`；不配置则不跳 CAS 登出 |
| `TURBO_EA_CAS_PUBLIC_URL` | 是 | Turbo EA 对外的 origin（`scheme://host[:port]`，不能带路径/查询/片段）；未设置时回退 `TURBO_EA_PUBLIC_URL`。程序派生 service URL = 该值 + `/api/v1/auth/cas/login.html`，KIAM 登记这个完整地址（见 3.3.1） |
| `TURBO_EA_CAS_ALLOWED_DOMAINS` | 是 | 精确域名，逗号分隔；为空会拒绝启动 CAS |
| `TURBO_EA_CAS_EMAIL_ATTRIBUTE` | 否 | 默认 `EMAIL`；必须与真实 CAS 返回的属性名一致 |
| `TURBO_EA_CAS_LOGIN_ATTRIBUTE` | 否 | 默认 `LOGON_ACCOUNT`，只用于日志/显示兜底 |
| `TURBO_EA_CAS_NAME_ATTRIBUTE` | 否 | 默认 `USER_NAME` |
| `TURBO_EA_CAS_ENABLED` | 否 | `false` 时 CAS 路由返回 503，本地登录保留（主动 kill switch，不受 required 影响） |
| `TURBO_EA_CAS_REQUIRED` | 否 | 默认 `true`（本包）。CAS 已启用但不可用时，`/api/health` 返回 503，容器标记 unhealthy；本地 `/login` 仍保留。这是升级验证的运行时门禁，不要为了让健康检查变绿而关掉 |
| `TURBO_EA_CAS_STATE_IN_SERVICE` | 否 | **保持 `false`（本方案默认）**：service URL 不带查询参数，state 只走 HttpOnly Cookie。仅当确认 CAS 能在 service 已带 query 时正确追加 `&ticket=` 才设 `true` |
| `TURBO_EA_CAS_STATE_TTL` | 否 | state 有效期，默认 600 秒 |
| `TURBO_EA_CAS_RATE_LIMIT` | 否 | 每 IP 每分钟回调上限，默认 20；0 关闭 |
| `TURBO_EA_CAS_TIMEOUT` | 否 | 调 CAS-2 超时秒数 |
| `TURBO_EA_CAS_LOG_RAW` | 否 | **调试开关**；true 时日志含 ticket 和 CAS 原始响应，含 PII |
| `TURBO_EA_CAS_DIAG_TOKEN` | 建议 | 诊断页 token；不配置则只允许 `admin.events` 管理员 |

生成诊断 token：

```bash
python3 -c 'import secrets; print(secrets.token_urlsafe(32))'
```

### 4.4 启动

```bash
cd "$TURBO_EA_ROOT"
./deploy/cas/up-cas.sh
```

它实际执行：

```bash
set -a; . deploy/cas/config/cas.env; set +a
docker compose \
  -f docker-compose.yml \
  -f deploy/cas/config/docker-compose.cas.yml \
  up -d backend frontend
```

说明：

- 官方 `docker-compose.yml` 不改；
- 不重建 db/edge；
- 不构建任何官方镜像；
- 只把 backend 命令改成 `uvicorn cas_boot:app`，并挂载 `deploy/cas`；
- frontend 只挂载 `frontend-nginx.conf`。

确认：

```bash
docker compose ps
curl -sS -o /dev/null -w '%{http_code}\n' http://127.0.0.1/api/health
docker exec turboea-backend-1 tail -n 5 /app/data/logs/cas/cas.log
```

启动日志应包含：

```json
{"event":"cas.config.loaded","available":true,"required":true,"account_model":"local","service_url":"http://<TURBO_EA_HOST>/api/v1/auth/cas/login.html","service_path":"/api/v1/auth/cas/login.html","log_raw":false}
```

如果 `available:false`，**不要部署**：`TURBO_EA_CAS_REQUIRED=true` 时
`/api/health` 会返回 503、容器标记 unhealthy；按 `UPGRADE.md` 第 6 节适配
CAS 模块，而不是把 required 关掉。

---

## 5. KIAM 属性确认

在能同时访问 CAS-1/CAS-2 的机器上运行探针：

```bash
cd "$TURBO_EA_ROOT"
python3 deploy/cas/tools/probe.py \
  --service "${TURBO_EA_CAS_PUBLIC_URL}/api/v1/auth/cas/login.html" \
  --cas-login "$CAS_LOGIN_URL" \
  --cas-validate "$CAS_VALIDATE_URL"
```

默认掩码输出。测试环境可加 `--raw` 查看完整属性值。

确认：

- `EMAIL` 存在且是完整企业邮箱；
- `USER_NAME` 是中文姓名或显示名；
- `LOGON_ACCOUNT` 是登录名；
- 如果实际属性名不同，同步修改 `cas.env` 的三个属性变量。

不要在未确认属性名之前批量建用户。

---

## 6. 首次上线与用户准备

1. 用本地管理员登录 `/login`；
2. **Settings → Authentication** 关闭 Self-Registration；
3. **Users → Create user** 创建用户：
   - 邮箱 = CAS 的 `EMAIL`
   - 角色由管理员选择（CAS 不映射角色）
   - 状态保持 active
4. 至少保留一个本地管理员作为破窗入口；
5. 不要为未知 CAS 用户提前建号，除非确实需要。

---

## 7. 验收测试

按顺序做。每项都先记录 `trace_id`，再到诊断页查。

| # | 场景 | 操作 | 预期 |
|---|---|---|---|
| 1 | 本地破窗 | `/login` 用管理员密码 | 正常进入；不被跳 CAS |
| 2 | 正常 CAS 登录 | 访问 `/`，完成 KIAM 登录 | 回到原页面；生成 JWT + marker；`cas.session.issued` |
| 3 | 无本地账号 | 用一个 CAS 有效、但 Turbo EA 没建号的用户 | 302 `/login`；不创建用户；`cas.account.missing` |
| 4 | 停用账号 | 本地停用某用户后 CAS 登录 | 403；不发 JWT；`cas.account.blocked` |
| 5 | 过期账号 | 本地设置过期后 CAS 登录 | 403；不发 JWT |
| 6 | 错误 ticket | 构造无效 ticket 回调 | 401 错误页；`cas.validate.failed` |
| 7 | CAS-2 不可达 | 临时改错 `CAS_VALIDATE_URL` 或断网 | 502；`cas.validate.unreachable` |
| 8 | state 过期 | 打开登录页后等待超过 TTL 再回调 | 400；`cas.state.expired` |
| 9 | 限流 | 快速重复回调超过 20/min | 429；`cas.rate_limited` |
| 10 | 登出 | 页面 Logout | 本地 `cas.logout`；浏览器跳 KIAM `/sso/logout`；KIAM TGC 清除 |
| 11 | 预取 | 在 Chrome 地址栏输入地址，不点击 | 日志 `cas.start.prefetch_ignored`；**不产生新轨迹** |
| 12 | 重复导航 | 连续刷新/两次导航 | `cas.start.reused`；只有一条轨迹 |
| 13 | 诊断页 | 管理员或 token 打开 | 列表、事件线、原始 JSON、CAS 返回数据均可见 |
| 14 | kill switch | `TURBO_EA_CAS_ENABLED=false` 后重启 | CAS 路由 503；本地登录仍可用 |

### 7.1 正常登录的日志顺序

```text
cas.start
cas.redirect
cas.callback
cas.state.query_missing   ← 可选：state 只在 Cookie、service 不带 query 时
cas.state.ok
cas.validate.request
cas.validate.ok
auth.sso.succeeded   ← audit_log，按 trace_id 合并
cas.account.matched
cas.session.issued
```

### 7.2 无本地账号的日志顺序

```text
cas.start
cas.redirect
cas.callback
cas.state.query_missing   ← 可选：state 只在 Cookie、service 不带 query 时
cas.state.ok
cas.validate.request
cas.validate.ok
cas.account.missing
auth.sso.failed      ← audit_log
```

### 7.3 登出的日志顺序

```text
cas.logout
  trace_id=<本次登出>
  login_trace_id=<原登录>
  user=<掩码邮箱>
  status=200
```

旧版本产生的登出记录没有 `user`，页面会从 `login_trace_id` 推导；原始 JSON 不会改写。

---

## 8. 诊断控制台

访问：

```text
http://<TURBO_EA_HOST>/api/v1/auth/cas/diagnostics
```

两种身份：

1. Turbo EA 管理员（`admin.events`）：直接打开；
2. 调试人员：在 token 登录页输入 `TURBO_EA_CAS_DIAG_TOKEN`。

页面功能：

- 最近活动：登录、登出、未回调
- 筛选：全部 / 需关注 / 已进入 / 未回调 / 已登出
- 按掩码邮箱、trace_id、原因搜索
- 点击轨迹：事件线、`cas.log` / `audit_log` 来源、每个事件的原始 JSON
- “CAS 返回数据”：解析 `cas_response`，显示认证成功/失败内容
- 显示时间 **UTC+8**；原始 JSON 的 `ts` 仍是 UTC
- 登出记录显示掩码用户和 `login_trace_id`
- 预取请求不会进入轨迹列表

> `TURBO_EA_CAS_LOG_RAW=true` 时页面和日志会含 ticket、完整邮箱和属性值。  
> 测试结束请改回 `false`；诊断 token 按密码管理。

API 示例：

```bash
TOKEN=$(grep '^TURBO_EA_CAS_DIAG_TOKEN=' \
  "$TURBO_EA_ROOT/deploy/cas/config/cas.env" | cut -d= -f2-)

curl -sS -H "X-CAS-Diag-Token: $TOKEN" \
  "http://127.0.0.1/api/v1/auth/cas/diagnostics/logs?level=WARNING&limit=20"

curl -sS -H "X-CAS-Diag-Token: $TOKEN" \
  "http://127.0.0.1/api/v1/auth/cas/diagnostics/trace/<trace_id>"
```

---

## 9. 日志、审计与监控

### 9.1 CAS 文件日志

容器内：

```text
/app/data/logs/cas/cas.log
/app/data/logs/cas/cas.log.YYYY-MM-DD
```

查看：

```bash
docker exec turboea-backend-1 tail -f /app/data/logs/cas/cas.log
docker exec turboea-backend-1 grep 'C-xxxx' /app/data/logs/cas/cas.log*
```

默认按天轮转，保留 30 天，位于 `backend_data` 卷。

### 9.2 官方审计

Turbo EA 的 **Security & admin log** 仍记录：

```text
auth.sso.succeeded
auth.sso.failed
auth.logout
```

诊断页的 trace 会按 `trace_id` 合并 `auth.sso.*`，但文件日志和审计表是两套数据源。

### 9.3 敏感信息

- 普通 `cas.*` 顶层字段：邮箱掩码，ticket 只记哈希；
- `TURBO_EA_CAS_LOG_RAW=true`：原始 ticket、CAS 原始响应、完整属性值会进日志；
- 诊断 token 只发给调试人员；
- `cas.env` 权限保持 `600`；
- 生产环境建议 `TURBO_EA_CAS_LOG_RAW=false`，并限制日志目录访问。

### 9.4 edge access log

CAS 回调 URL 含 `ticket=...`，edge nginx 的 access log 可能记录完整查询串。  
测试环境可接受；生产环境应评估是否对 `/api/v1/auth/cas/login.html` 关闭/脱敏 access log。本包未自动修改 edge 日志配置。

---

## 10. 故障定位

| 现象 | 先看 | 可能原因 | 处理 |
|---|---|---|---|
| 访问 `/` 一直跳 CAS | `cas.start` / `cas.redirect` | marker 没设、cookie 域/路径 | 查 `/login`、cookie、frontend nginx |
| 回调 URL 变成 `...?state=xxx?ticket=ST-...`，页面显示 `{"detail":"Not Found"}` | `cas.redirect` 的 `state_in_service` | CAS 直接追加 `?ticket=`，ticket 被吞进 state 值 | 设 `TURBO_EA_CAS_STATE_IN_SERVICE=false`，并**重建** backend（`docker restart` 不重新读取 env） |
| 回调地址 `/api/v1/auth/cas/login.html` 返回 404 | backend 包版本 | r1–r3 未注册 `login.html` | 升级到 r4；或把 service URL 改为 r3 支持的 `/api/v1/auth/cas` / `.../index.html` |
| 启动日志 `cas.config.loaded` 为 `available:false`，errors 提到 `TURBO_EA_CAS_PUBLIC_URL` | `cas.env` | origin 带了路径/查询/片段，或未设置 | 按 3.3.1 改成纯 origin（如 `http://10.0.0.20`），重建 backend |
| `/api/health` 返回 503 / 容器 unhealthy | `cas.config.loaded` | CAS 已启用但不可用（`TURBO_EA_CAS_REQUIRED=true`） | 这是**部署失败**；按 `UPGRADE.md` 第 6 节适配，不要关 required 绕过 |
| errors 提到 `TURBO_EA_CAS_SERVICE_URL is no longer supported` | `cas.env` | 仍在用 r4 的旧变量 | 删除该行，改用 `TURBO_EA_CAS_PUBLIC_URL`（只写 origin） |
| `state.invalid` | `cas.state.invalid` | CAS 丢失 `?state=` 或 Cookie 被覆盖 | 设 `TURBO_EA_CAS_STATE_IN_SERVICE=false`，确认 Cookie 可用 |
| `invalid_ticket` | `cas.validate.failed` + `cas_code` | ticket 过期/已用/service 不一致/时钟 | 核对 service、TTL、NTP、CAS-1/CAS-2 票据共享 |
| `cas2_unreachable` | `cas.validate.unreachable` | 防火墙、DNS、端口、TLS | 从 backend 容器测试 CAS-2 |
| `cas2_http_error` | `status` | 路径/端口/HTTP 方法错误 | 核对 `CAS_VALIDATE_URL` |
| `parse_error` | CAS 原始响应 | CAS 未返回 JSON | 探针确认 `format=json` |
| `no_email` | `cas.identity.rejected` | 属性名不对/未下发 | 用 `probe.py` 确认 `EMAIL` |
| `no_account` | `cas.account.missing` | 本地没有该邮箱 | 管理员建号，不会自动创建 |
| `account.blocked` | `reason=inactive/expired` | 本地账号停用/过期 | 恢复账号或拒绝 |
| 登出没有记录 | `cas.logout` | 登录早于本次版本/本地密码登录/未配置 logout | 重新 CAS 登录；本地密码登出不写 cas.logout |
| 登出没跳 KIAM | SSO config / 浏览器 | `CAS_LOGOUT_URL` 为空、缓存旧配置 | 检查 `/api/v1/auth/sso/config` 的 `proxy_logout_url` |
| KIAM 登出 400/404 | 浏览器 URL | KIAM 需要 `service` 或 POST | 在 `CAS_LOGOUT_URL` 加 `service`，或先适配 POST |
| 多一条“未回调” | 诊断页 | 重复导航/预取/历史记录 | 新版本会 `prefetch_ignored` 或 `start.reused`；历史记录无法回写 |
| 诊断页 401 | 登录状态/token | token 错误或 Cookie 过期 | 重新 token 登录；管理员确认 `admin.events` |
| 诊断页 403 | 权限 | 非管理员且 token 错误 | 使用 `TURBO_EA_CAS_DIAG_TOKEN` 或管理员 |
| CAS 返回数据为空 | 原始 JSON | `LOG_RAW=false` 或旧日志 | 开启 raw 后重新登录；旧日志不会补写 |

---

## 11. 升级

1. 备份 `cas.env`、`deploy/cas`、数据库；
2. 在 `.env` 固定 `TURBO_EA_TAG`，避免 `latest` 漂移；
3. `docker compose pull`；
4. 运行兼容性检查（用目标 backend 镜像）：

```bash
docker run --rm \
  -v "$PWD/deploy/cas:/opt/cas:ro" \
  <BACKEND_IMAGE> \
  python /opt/cas/tests/spike/compat_check.py
```

5. 对照新 frontend 镜像的 nginx 配置与 `deploy/cas/config/frontend-nginx.conf`，只合并 marker 相关差异；
6. 运行一键验证（**硬门禁**，失败即停止升级）：

```bash
# 在仓库 checkout 里：测试当前 backend/app 最新源码
./deploy/cas/tools/verify-upgrade.sh

# 在部署包/内网机器上：测试已发布镜像（替换为现场 registry）
./deploy/cas/tools/verify-upgrade.sh \
  ghcr.1ms.run/vincentmakes/turbo-ea/backend:<TAG>
```

首次在新机器上运行时，先按 `UPGRADE.md` 0.1 节克隆 fork 并添加 `upstream`。

7. `./deploy/cas/up-cas.sh`；
8. 看 `cas.config.loaded`（`available:true`、`required:true`）、`/api/health` 200、
   `docker compose ps backend` healthy，做一次 CAS 登录 + 登出；
9. 保留旧包以便回滚。

> 完整的升级后验证与适配流程（四层检查、CI、检查表、失败处置）见
> [`UPGRADE.md`](UPGRADE.md)。验证失败时按第 6 节改 CAS 模块，不允许把
> `TURBO_EA_CAS_REQUIRED` 关掉来绕过。

> **从 r4 升级到 r5**：`TURBO_EA_CAS_SERVICE_URL` 已删除。删除 `cas.env` 中的
> 该行，改为 `TURBO_EA_CAS_PUBLIC_URL=http://<TURBO_EA_HOST>`（只写 origin）；
> KIAM 登记值不变，仍是 `.../api/v1/auth/cas/login.html`。
>
> **从 r5 升级到 r6**：新增 `TURBO_EA_CAS_REQUIRED`（本包默认 `true`）。
> 升级后 `/api/health` 必须为 200、backend 为 healthy；如果 503，说明 CAS
> 不可用，按 `UPGRADE.md` 第 6 节适配，不要关闭 required 绕过。

---

## 12. 回滚 / kill switch

### 12.1 只关闭 CAS，保留本地登录

编辑 `cas.env`：

```bash
TURBO_EA_CAS_ENABLED=false
```

重启 backend：

```bash
cd "$TURBO_EA_ROOT"
set -a; . deploy/cas/config/cas.env; set +a
docker compose -f docker-compose.yml -f deploy/cas/config/docker-compose.cas.yml \
  up -d --force-recreate backend
```

此时 `/api/v1/auth/cas/login.html` 返回 503，`/login` 仍可用。

### 12.2 完全回到官方 compose

```bash
cd "$TURBO_EA_ROOT"
docker compose -f docker-compose.yml up -d --force-recreate backend frontend
```

说明：

- 本方案没有数据库迁移；
- 本地用户、角色、审计不会因回滚丢失；
- 官方镜像不改，回滚只需恢复 compose 启动方式。

---

## 13. 安全清单

- [ ] `cas.env` 权限 `600`，不提交、不共享
- [ ] `TURBO_EA_CAS_DIAG_TOKEN` 至少 32 字节随机值
- [ ] 生产环境 `TURBO_EA_CAS_LOG_RAW=false`
- [ ] 至少一个本地破窗管理员可用
- [ ] Self-Registration 已关闭
- [ ] KIAM 登记的 service URL = `<TURBO_EA_CAS_PUBLIC_URL>/api/v1/auth/cas/login.html`，与启动日志的 `service_url` 完全一致
- [ ] CAS-1 证书受浏览器信任
- [ ] CAS-2 证书受 backend 信任
- [ ] 时钟同步
- [ ] 诊断页只对授权人员开放
- [ ] 日志目录和备份访问受限
- [ ] edge access log 中的 ticket 查询串已评估/脱敏
- [ ] 已演练 kill switch 和回滚

---

## 14. 测试状态与已知限制

本次包已完成：

- 80 项单元/API/UI 测试通过（官方 `2.201.2` backend 镜像）
- CAS 登录/未知用户/停用/过期/错误 ticket/state/限流
- 诊断页、raw 数据、trace 合并、登出身份、UTC+8
- 重复 start 复用、Chrome `prefetch;prerender` 忽略
- 浏览器实测：管理员与 token 登录、原始 JSON、筛选、移动端、深色主题

尚未完成（正式生产前必须做）：

- 真实 KIAM 登录联调（当前只验证仿真器）
- 真实 KIAM `/sso/logout` 的方法/参数/TGC 清除验证
- 正式 CA 证书和真实网络防火墙
- 负载/并发/日志量测试
- 官方镜像升级和回滚演练
- 真实浏览器矩阵（Chrome/Edge/版本差异）
- 共享目标库上的 E2E 可能因已有 `bob` 用户失败；E2E 应在干净数据库运行

---

## 15. 部署检查表

### 部署前

- [ ] 已备份 `deploy`、`.env`、数据库
- [ ] 已确认 Turbo EA 版本 `2.201.2`
- [ ] 已确认本地管理员可登录
- [ ] 已向 KIAM 登记 service URL
- [ ] 已确认 CAS-1/CAS-2 网络可达
- [ ] 已确认 CAS-1 证书、CAS-2 CA
- [ ] 已生成诊断 token
- [ ] 已确认 `cas.env` 不含测试 IP/测试密码

### 部署后

- [ ] `verify-upgrade.sh`（源码模式）通过：compat 5/5、80 项 `OK`
- [ ] `TURBO_EA_CAS_REQUIRED=true`
- [ ] `cas.config.loaded` 为 `available:true`、`required:true`
- [ ] `/api/health` 返回 200，`docker compose ps backend` 为 healthy
- [ ] `/login` 本地管理员可用
- [ ] CAS 正常用户可进入
- [ ] 未知用户回 `/login` 且不建号
- [ ] 停用/过期用户被拒绝
- [ ] 登出写 `cas.logout` 且浏览器跳 KIAM
- [ ] 诊断页管理员/token 可访问
- [ ] 预取不产生新轨迹
- [ ] 回滚命令已演练

---

## 16. 常用命令

```bash
cd <TURBO_EA_ROOT>

# 启动/重载
./deploy/cas/up-cas.sh

# 状态
docker compose ps
docker exec turboea-backend-1 tail -n 30 /app/data/logs/cas/cas.log

# 测试（宿主机纯单测，部分会 skip）
python3 -m unittest discover -s deploy/cas/tests -t deploy/cas -v

# 官方 backend 镜像测试
docker run --rm -v "$PWD/deploy/cas:/opt/cas:ro" \
  -e CAS_LOGIN_URL=https://cas.example/sso/login \
  -e CAS_VALIDATE_URL=http://cas2.example/sso/p3/serviceValidate \
  -e TURBO_EA_CAS_PUBLIC_URL=https://ea.example \
  -e TURBO_EA_CAS_ALLOWED_DOMAINS=corp.local \
  -e TURBO_EA_CAS_LOG_DIR=/tmp/caslogs \
  <BACKEND_IMAGE> \
  python -m unittest discover -s /opt/cas/tests -t /opt/cas -v

# 兼容性检查
docker run --rm -v "$PWD/deploy/cas:/opt/cas:ro" \
  <BACKEND_IMAGE> python /opt/cas/tests/spike/compat_check.py
```

---

## 17. 反馈问题时请提供

- Turbo EA 版本（`cat VERSION`）
- 发生时间（精确到秒，注明时区）
- `trace_id`
- 用户邮箱（可掩码）
- 相关 `cas.log` 行
- 浏览器和版本
- 是否可稳定复现
- 真实 KIAM 的 `CAS-1` / `CAS-2` 地址类型（不要发密码/token）
