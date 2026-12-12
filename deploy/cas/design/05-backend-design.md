# 05 · 后端设计（wrapper + CAS 路由）

> 目标：不改 Turbo EA 源码，只在启动时加载官方 app，增加一个 CAS 路由、给 cookie 函数打补丁、覆盖一个配置响应。

## 1. 启动方式

官方镜像的默认命令：

```text
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

compose override 改为：

```text
PYTHONPATH=/opt/cas/src
uvicorn cas_boot:app --host 0.0.0.0 --port 8000
```

`src/cas_boot.py` 是薄入口：

```python
from turboea_cas.boot import app
```

真正的接线在 `src/turboea_cas/boot.py`：导入官方 app，然后把新路由、补丁挂到同一个 `app` 对象上。**官方 app 对象、生命周期、路由、RBAC 全部原样保留**。

## 2. `src/turboea_cas/` 模块职责

| 模块 | 职责 |
|---|---|
| `boot.py` | 加载官方 app；依赖自检；安装 cookie 补丁；加 SSO config 中间件；注册 CAS 路由；kill switch |
| `routes.py` | `GET /api/v1/auth/cas/login.html` 两个分支（无 ticket / 有 ticket）；state、限流、CAS-2 校验、错误页 |
| `login.py` | CAS 校验成功后的邮箱匹配、停用检查、审计、`_issue_session`；不建号、不改角色 |
| `config.py` | 环境变量解析与校验（缺配置只禁用 CAS，不抛异常） |
| `identity.py` | EMAIL 规范化、域名白名单、登录名/显示名兜底；不要求 subject、不做角色映射 |
| `client.py` | CAS-2 `serviceValidate` HTTP 客户端（超时、TLS、CA、响应大小上限） |
| `parsing.py` | JSON/多值属性解析（固定 `format=json`，不维护 XML 分支） |
| `cookies.py` | `_set_auth_cookie` / `_clear_auth_cookie` 补丁；`cas_state`/`cas_trace` |
| `middleware.py` | `/api/v1/auth/sso/config` 响应改写，加 `proxy_logout_url` |
| `urls.py` | 登录/校验 URL 拼接；`next` 开放重定向防护 |
| `state.py` | 一次性 state 存储与每 IP 限流 |
| `cas_log.py` | JSONL 文件日志、trace_id、ticket 哈希、掩码 |
| `errors.py` | 用户错误页（参考号、CSP、转义） |
| `runtime.py` | 把 settings/logger/state/limiter 收进一个对象，路由用闭包捕获 |
| `models.py` / `reasons.py` | 值对象与原因码 |
| `cas_boot.py`（`src/` 下） | uvicorn 入口，只 re-export `app` |

## 3. CAS 协议职责

- 拼 CAS-1 登录 URL：`CAS_LOGIN_URL?service=<urlencode(service_url)>`；
- 调 CAS-2：`CAS_VALIDATE_URL?format=json&service=<urlencode(service_url)>&ticket=<urlencode(ticket)>`；
- 只解析 JSON（wrapper 固定发送 `format=json`）；
- 处理 `authenticationFailure`、缺字段、畸形响应；
- 把 `cas:attributes` 映射成 `CasIdentity`：`email`、`display_name`、`login_account`、`attributes`（没有 `subject_id`）；
- 纯函数部分（`parsing`/`identity`/`urls`）与 HTTP 调用（`client`）分离，便于单测和 mutation。

**不访问数据库。** 数据库工作由路由在 CAS 调用完成后再做。

## 4. 路由逻辑

### 4.1 无 ticket

```text
GET /api/v1/auth/cas/login.html?next=/inventory
  ├─ next 必须是本站路径（/ 开头、无 //、无反斜杠、无控制字符）
  ├─ 生成一次性 state，服务端保存 {service_url, next_path, trace_id}
  ├─ 写 cas_state + cas_trace cookie（path=/api/v1/auth/cas，httpOnly，SameSite=Lax）
  └─ 302 CAS-1 login?service=<service_url（可含 state）>
```

派生的 service URL 是**固定**的（origin + 固定路径），例如：

```text
https://turbo-ea.example.com/api/v1/auth/cas/login.html
```

不把 `next` 放进 service URL，避免 CAS query 参数兼容问题。

### 4.2 有 ticket

```text
GET /api/v1/auth/cas/login.html?ticket=ST-…
  ├─ 调 CAS-2 serviceValidate（service=<派生的 service URL>）
  ├─ 解析 attributes
  ├─ 映射身份（EMAIL / LOGON_ACCOUNT / USER_NAME；不要求 USER_ID）
  ├─ 校验域名白名单
  ├─ 开短 DB 会话：
  │    ├─ 按 lower(users.email) 匹配本地用户
  │    ├─ 无 → 失败审计 reason=no_account → 302 /login（不建号）
  │    ├─ _session_block：停用/过期 → 失败审计 → 403
  │    └─ last_login + 成功审计 + commit
  ├─ _issue_session（发 JWT cookie；补丁同时发 marker）
  ├─ 清 cas_state + cas_trace
  └─ 302 到 state entry 的 next_path（或 /）
```

### 4.3 错误

- 无 ticket / 登录失败 → 302 CAS-1；
- ticket 无效 → 友好 HTML 错误页 + “重新登录”链接；
- 本地无此邮箱 → 302 `/login`（默认登录页），写 `no_account` 失败审计，**不建号**；
- EMAIL 缺失/域名不符 → 403 错误页；
- CAS-2 不可达 → 502 错误页 + 日志（不泄露内部地址给普通用户）。

## 5. Cookie 补丁

### 5.1 为什么需要

真正的 JWT cookie path=`/api`，frontend nginx 在请求 `/inventory` 时看不到它。需要额外的 `turboea_signed_in`（path=`/`）让 nginx 判断“是否放行页面”。

### 5.2 怎么打

包装两个模块级函数：

```text
_set_auth_cookie(response, token, secure)
  ├─ 调原函数设置 access_token
  └─ 同时设置 turboea_signed_in（path=/，httpOnly，SameSite=Lax，secure 相同，max_age 与 JWT 一致）

_clear_auth_cookie(response, secure)
  ├─ 调原函数清除 access_token
  └─ 同时清除 turboea_signed_in
```

因为 `_issue_session` 和所有登录/refresh 路由都调用这两个函数，**CAS、本地、OIDC、代理登录都会自动设 marker**，原路径不会被 nginx 误跳 CAS。

### 5.3 限制

marker 是 **UX 标记，不是权限**。伪造它最多让 nginx 放行页面；SPA 的 `/auth/me` 仍会 401。

## 6. `/api/v1/auth/sso/config` 覆盖（阻断项 F3）

前端 `useAuth.logout()` 已经会读 `/api/v1/auth/sso/config` 的 `proxy_logout_url`，登出后跳转过去。

**不能用“再 add_api_route 一条同路径”或“事后改模块函数”的方式覆盖**：Starlette 按注册顺序匹配，先注册的原路由会赢；`APIRoute.dependant.call` 在注册时已经捕获了函数对象。必须二选一，并在 Phase 1 用测试证明：

1. **响应改写中间件（推荐）**：拦截 `GET /api/v1/auth/sso/config`，放行原响应，读取 JSON body，加入 `proxy_logout_url` 后重新返回；保留原状态码/cookie；
2. **插入 index 0 的 APIRoute**：构造同路径路由并 `app.router.routes.insert(0, route)`，其 endpoint 调用原 `sso_config_endpoint(db)`，再加入字段；必须测试原路由不会先匹配。

响应增加：

```json
{
  "proxy_logout_url": "https://ssl.xxx.net:10443/sso/logout"
}
```

**不要打开 `proxy_auth`**，否则登录页会去调 `/api/v1/auth/proxy/session`（CAS 方案没有网关头）。`proxy_logout_url` 在原实现里受 `proxy_auth` 门控，所以中间件必须无条件补上这个字段，不能只改模块变量。

这样应用登出时可以复用现有前端逻辑，把浏览器送到 CAS 的 `/sso/logout`，结束 TGC 会话。

## 7. 本地账号匹配

本部署没有 “SSO 账号”。CAS 身份是 **verified**（后端到 CAS-2 的服务端校验），
但它只用于证明邮箱控制权；账号必须事先由管理员创建。

| 函数 | 用途 |
|---|---|
| `select(User).where(func.lower(User.email) == identity.email)` | 按规范邮箱匹配本地账号 |
| `_session_block` | `is_active` / `access_expires_at` |
| `_issue_session` | JWT + cookie |
| `audit_log.record` | 审计 |

**不调用**：`_provision_federated_user`、`_federated_user_exists`、
`_default_role_key`、`_resolve_mapped_role`、`_apply_directory_role`。
因此 2.201.2 与 2.231.0 都只依赖四个内部函数：
`_set_auth_cookie` / `_clear_auth_cookie` / `_issue_session` / `_session_block`。

## 8. 数据库会话规则

**不要抱着 DB session 做 CAS HTTP 调用。**

顺序：

1. 解析请求、校验 `state`/`next`；
2. 调 CAS-2 `serviceValidate`（无 DB）；
3. 打开短 `async_session()`；
4. 按邮箱查本地用户；无 → 失败审计 → `commit()` → 302 `/login`；
5. **_session_block(user)**：停用/过期 → 失败审计 → `commit()` → 403（不得先写成功审计，F4）；
6. 更新 `last_login` + 成功审计；
7. `commit()`、关闭；
8. `_issue_session`（只读 user 对象属性，不再查库）；
9. 返回 302。

连接池只有 30 个连接（默认），不能把 CAS 网络等待算进 DB 会话。

## 9. 配置（环境变量）

> **命名规则**：按“归属”拆，不按“CAS 相关”一刀切。
>
> - `CAS_LOGIN_URL` / `CAS_VALIDATE_URL` / `CAS_LOGOUT_URL`：**CAS 服务器**地址（CAS-1 / CAS-2），不加 Turbo EA 前缀；
> - `TURBO_EA_CAS_PUBLIC_URL`：Turbo EA 对外 origin；CAS 注册的 `service`（回调入口）由它 + 固定路径派生；
> - 其余 `TURBO_EA_CAS_*`：Turbo EA 这一侧的 CAS 集成配置（格式、属性名、超时、CA 等）。

| 变量 | 必填 | 说明 |
|---|---|---|
| `CAS_LOGIN_URL` | 是 | CAS-1 登录地址，如 `https://ssl.xxx.net:10443/sso/login` |
| `CAS_VALIDATE_URL` | 是 | CAS-2 校验地址，如 `http://172.18.3.111:27080/sso/p3/serviceValidate` |
| `TURBO_EA_CAS_PUBLIC_URL` | 是 | Turbo EA 对外 origin（`scheme://host[:port]`）；service URL 固定派生为 origin + `/api/v1/auth/cas/login.html`，其它路径/query 判为配置错误 |
| `TURBO_EA_CAS_EMAIL_ATTRIBUTE` | 否 | 默认 `EMAIL`；本地账号匹配键 |
| `TURBO_EA_CAS_LOGIN_ATTRIBUTE` | 否 | 默认 `LOGON_ACCOUNT`；仅日志/显示兜底 |
| `TURBO_EA_CAS_NAME_ATTRIBUTE` | 否 | 默认 `USER_NAME`；仅显示兜底 |
| `TURBO_EA_CAS_ALLOWED_DOMAINS` | 是 | 邮箱域名白名单；空列表视为配置错误 |
| `CAS_LOGOUT_URL` | 否 | CAS-1 `/sso/logout` |
| `TURBO_EA_CAS_TIMEOUT` | 否 | HTTP 超时，默认 10s |
| `TURBO_EA_CAS_CA_BUNDLE` | 否 | CAS-2 使用私有 CA 时的证书路径；compose 必须把这个文件挂载进 backend |
| `TURBO_EA_CAS_ENABLED` | 否 | 默认 `true`；`false` 时 CAS 路由返回 503，保留本地登录（kill switch） |
| `TURBO_EA_CAS_STATE_TTL` | 否 | `cas_state` 有效期，默认 600s |
| `TURBO_EA_CAS_STATE_IN_SERVICE` | 否 | 默认 `true`：service URL 带 `?state=`；CAS 要求精确 service 时设 `false`（仅 cookie 校验） |
| `TURBO_EA_CAS_RATE_LIMIT` | 否 | 每 IP 每分钟回调次数，默认 20 |
| `TURBO_EA_CAS_DIAG_TOKEN` | 否 | 诊断端点 token；为空时只允许 `admin.events` |

> CAS-2 固定 `format=json`。角色映射/bootstrap 已移除；Phase 7 的诊断变量在对应阶段加入。

### 9.1 配置校验与 kill switch（审查 F12）

- 启动时校验：`CAS_LOGIN_URL`/`CAS_VALIDATE_URL` 必须是合法 URL；`TURBO_EA_CAS_PUBLIC_URL`（回退 `TURBO_EA_PUBLIC_URL`）必须是纯 origin；缺配置或坏配置只禁用 CAS，不让整个 backend 启动失败；
- `TURBO_EA_CAS_ENABLED=false`：CAS 路由仍存在但返回 503，不注入 `/api/v1/auth/sso/config` 的登出跳转，保留本地登录；
- 配置错误写 `cas.config.invalid`，诊断页 `/config` 显示脱敏摘要；
- **不要**把“CAS 配置错误”变成“Turbo EA 完全不可用”：本地 break-glass 管理员必须始终能登录。

## 10. 审计

建议沿用现有 action 名，避免改前端审计 UI：

- 成功：`auth.sso.succeeded`，`context={"provider": "cas", "account": "local", "trace_id": …}`
- 失败：`auth.sso.failed`，`details={"reason": …}`；**原因码以 `15` 的“原因码表”为唯一来源**（含 `invalid_ticket|no_email|domain_rejected|no_account|inactive|expired|config_error|state_invalid|rate_limited`）。
- 登出：`auth.logout`（应用主动）；二期通知：`auth.cas.logout`

如果希望独立 action（`auth.cas.*`），需要同步更新审计 UI 的 action 词表与多语言。

## 11. 兼容性与风险

- wrapper 依赖 Turbo EA 内部函数名与签名；升级可能破坏。
- 对策：固定镜像 tag；启动自检；升级后跑 mock CAS + 冒烟测试。
- Phase 9 会把 `deploy/cas/tests/` 接入独立 CI；当前先靠本地 unittest。
- wrapper 是安全关键组件：只从挂载目录加载，代码审查严格。
