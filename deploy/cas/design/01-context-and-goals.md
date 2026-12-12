# 01 · 背景、目标与约束

## 1. 背景

客户在内网部署 Turbo EA，已有 **格尔软件（KOAL）KIAM 可信身份管理与认证系统**，用户通过**指纹登录** KIAM。KIAM 对外提供 **CAS 3.0** 协议（`/sso/login` + `/sso/p3/serviceValidate`）。

客户希望：

- 用户指纹登录后**直接进入 Turbo EA**；
- 不需要在 Turbo EA 里再单独创建用户；
- 体验类似单点登录（SSO），但采用 CAS，而不是 OIDC。

客户环境中 CAS 有两个入口/服务器：

| 节点 | 地址（示例） | 谁访问 | 作用 |
|---|---|---|---|
| CAS-1 | `https://ssl.xxx.net:10443/sso/login` | 浏览器 | 登录页、指纹、签发 ST |
| CAS-2 | `http://172.18.3.111:27080/sso/p3/serviceValidate` | Turbo EA backend | 校验 ST、返回用户属性 |

> 两台服务器必须能互相认可同一张 ST：要么共享票据登记表/用户数据，要么是同一套 CAS 集群的两个入口。详见 `03-cas-protocol-and-two-servers.md`。

## 2. 现状

Turbo EA 当前有三条认证路径：

1. **本地密码**：`POST /auth/login`，bcrypt 校验，签发 JWT；
2. **OIDC SSO**：`/auth/sso/callback`，授权码 + id_token 验签；
3. **可信反向代理**：`/auth/proxy/session`，网关注入身份头 + 共享密钥。

**没有 CAS Client**：代码中没有 CAS 协议的任何实现。CAS 既不是 OIDC，也不是网关头，因此现有两条联邦接缝都用不上。

## 3. 目标

### 3.1 业务目标

- 指纹登录后直接进入 Turbo EA，**不显示 Turbo EA 登录表单**。
- 所有用户由管理员在 Turbo EA 本地创建；CAS 只按企业邮箱验证身份。
- CAS 邮箱匹配到 active 本地账号 → 自动进入；匹配不到 → 回默认登录页，不自动建号。
- 复用现有 RBAC、角色、审计、JWT 会话；**不复用** SSO 自动开户/邀请/角色映射。
- 官方本地密码登录保留为 A1 备用入口。

### 3.2 工程目标

- **不重建任何官方镜像**；
- 新代码集中在新目录 `deploy/cas/`；
- 旧仓库文件 **0 修改**；
- 升级时只换镜像 tag，wrapper 启动自检，frontend nginx 配置做一次 diff；
- 可回滚：删掉 compose override 即可恢复原版。

## 4. 非目标

- SAML、LDAP、SCIM；
- 门户（portal）与发布图表的 CAS 登录（继续 OIDC）；
- MCP OAuth 的 CAS 化；
- CAS 主动发起的反向单点登出（SLO）；
- 管理后台的 CAS 配置界面（用环境变量）；
- 国密算法的 JWT 验签（CAS 路径不在 Turbo EA 里验 SM2 签名）。

## 5. 约束

| 约束 | 影响 |
|---|---|
| 官方镜像不重建 | 只能在容器启动命令、挂载、环境变量层面扩展 |
| 快速升级 | wrapper 必须固定 tag、启动自检；frontend nginx 配置要能 diff |
| 旧文件 0 修改 | frontend 配置用副本挂载，backend 用 wrapper 入口；**唯一例外**是 D-EDGE-LOG 选择在 edge 对 `/api/v1/auth/cas/login.html` 关闭/脱敏 access log 时新增的 edge 配置挂载 |
| 内网 CAS-1 HTTPS / CAS-2 HTTP | 浏览器到 CAS-1 走 HTTPS；backend 到 CAS-2 可能走 HTTP，需网络隔离 |
| 两台 CAS 服务器 | ST 必须能被 CAS-2 识别；否则流程不通 |
| CAS service 可能白名单 | 必须把派生的 service URL（`TURBO_EA_CAS_PUBLIC_URL` + 固定路径）登记到 CAS |
| EMAIL 可能为空 | A1 要求 EMAIL 必填；缺失即拒绝，不做合成邮箱 |

## 6. 验收标准

### 6.1 CAS 文档的 5 条用例

1. 未登录访问业务系统 → 跳转 CAS 登录页；
2. 已登录 CAS → 直接进入业务系统；
3. 正常登录：先认证，再访问业务系统 → 正常进入；
4. 在 CAS 登出 → 访问业务系统需要重新登录；
5. 在业务系统登出 → CAS 同步登出。

> 用例 4 是 **CAS 反向 SLO**，最小版不覆盖；若验收强制，需要进入二期（见 `08-sessions-and-logout.md`）。**二期不是“只改部署”的阶段**：它需要 Alembic 迁移、`users`/会话模型、`get_current_user` 条件检查、审计词表和 workspace transfer 排除——这与“旧文件 0 修改/无迁移”的约束冲突，必须在 Gate 0 由业务方书面确认（D-SLO）。用例 5 通过“应用登出后跳转 CAS `/sso/logout`”覆盖。

### 6.2 Turbo EA 侧验收

- CAS 邮箱匹配本地账号 → 自动进入；角色保持管理员建号时的设置；
- 无本地账号 → 302 `/login`，失败审计 `no_account`，`users` 不增加；
- 停用/过期账号 → 403，不发 JWT；
- 本地密码登录（A1）不回归；
- 审计记录成功/失败/登出；
- `docker compose pull` 升级后 wrapper 启动自检通过；
- 回滚只需删除 compose override。

## 7. 术语

| 术语 | 含义 |
|---|---|
| **CAS-1** | 浏览器访问的 CAS 登录/发票据节点 |
| **CAS-2** | backend 访问的 CAS 校验/用户信息节点 |
| **ST** | Service Ticket，CAS 签发给某个 service 的一次性票据 |
| **TGT / TGC** | CAS 自己的全局会话票据/cookie；应用永远看不到 |
| **service** | CAS 回跳地址；登录和校验必须完全一致 |
| **wrapper** | 以 `uvicorn cas_boot:app` 启动的入口文件；加载官方 app，加 CAS 路由/补丁 |
| **SPA** | 运行在浏览器里的 React 应用；真正发 `/api/*` 请求的人 |
| **frontend nginx** | 只发静态文件的容器；不调用 backend |
| **edge nginx** | 唯一入口；`/` → frontend，`/api/*` → backend |
| **marker** | `turboea_signed_in` cookie；仅用于 nginx 判断是否跳 CAS，不是权限 |
| **state entry** | 服务端一次性记录：`service_url` + `next_path` + `trace_id`；不再用 `cas_next` cookie |
| **`/api/v1/auth/me`** | backend API：SPA 问“我登录了吗/我是谁/有什么权限” |

## 8. 假设

1. KIAM 的 CAS 服务端支持 `format=json`（示例代码使用）；Phase 2 固定使用 JSON，不维护 XML 分支；
2. `cas:attributes` 可配置，至少能拿到登录账号、姓名；EMAIL 是否必填待探针确认；
3. CAS-1 与 CAS-2 共享票据登记表/用户数据；
4. CAS service 白名单可由管理员登记派生的 service URL；
5. Turbo EA 对用户提供 HTTPS（否则 cookie 不带 `Secure`）；
6. backend 容器能访问 CAS-2；浏览器能访问 CAS-1 和 Turbo EA 的 service URL；
7. 允许通过环境变量配置 CAS（不需要管理后台）。
