# 16 · 实施方案（含独立审查修正）

> **审查结论：NEEDS FIXES。** 独立审查发现 6 个阻塞项和一批重要问题；本方案把修正放在 **Phase 0**，Gate 0 通过后才进入编码。
>
> 本文是实施顺序、任务、依赖、验收门和回滚的权威文档；设计细节仍以 `01`–`15` 为准，冲突处以本文 Phase 0 的修正为准。
>
> **2026-12-09 · A1 账号模型变更（优先于本文旧描述）**：用户模型改为
> **全本地账号**。所有用户由管理员在 Turbo EA 本地创建；CAS 只验证邮箱身份，
> 匹配到 active 本地用户就自动进入，匹配不到就回 `/login`，**不自动建号、不映射
> 角色、不写 `sso_subject_id`**。`provisioning.py` 已替换为 `login.py`；角色映射、
> bootstrap 管理员、邀请和 `_provision_federated_user` 依赖已删除。官方 `/login`
> 密码登录保留为 A1 备用入口。`05`/`07`/`13`/`15` 已同步；76 项测试通过，Postgres +
> 仿真器 E2E 本地通过（alice 自动登录、bob → `/login`、users 不增加）。本文下面
> Phase 3/4 的“自动开户/角色映射”段落属于历史记录，以 A1 段落和 `07` 为准。
>
> **当前进度**：F1–F20 的文档级修正已应用到 `01`/`03`/`05`/`06`/`07`/`08`/`09`/`10`/`11`/`12`/`13`/`14`/`15`；2.3 的四个决策已确认（2026-12-08）；Phase 1 兼容性 spike 已在 `backend/frontend:2.231.0` 上全部通过；Phase 2 wrapper 骨架已写入 `deploy/cas/src/cas_boot.py` / `deploy/cas/src/turboea_cas/` / `deploy/cas/config/`；A1 的本地账号匹配/会话签发已接入（`login.finish_login`），CAS 仿真器和独立 CI workflow 已创建；76 项测试通过；本地已在真实 Postgres 上验证 CAS 自动登录、未知用户回登录页且不建号、本地密码登录仍可用。`deploy/cas/tools/probe.py` 已就位（默认掩码）。GitHub Actions 的 E2E job 尚未实际运行，浏览器级验收和正式上线仍未完成（Phase 9–10）。Gate 0 仍需现场探针结果（属性名/EMAIL/format/service query）。

## 1. 独立审查结论

### 1.1 阻塞项（必须先修）

> 下表是 2026-12-08 的审查记录；其中 F1/F9/F17 的“自动开户/角色映射”前提已被
> 2026-12-09 的 A1 全本地账号模型取代，保留作历史依据。当前实现以 `07` 为准。

| ID | 问题 | 修正方向 |
|---|---|---|
| F1 | CAS 身份可顶替已有 OIDC/代理账号：`sso_subject_id` 无 provider 区分，email 相同会覆盖 subject | CAS subject 命名空间化（`cas:<USER_ID>`）；默认不按 email 静默关联非 CAS SSO 账号；本地账号 409 |
| F2 | CAS 可被 `/login` 自助注册绕过；`registrationEnabled` 默认 true | 上线前强制关闭自助注册；只保留一个本地 break-glass 管理员；测试注册 403 |
| F3 | `/auth/sso/config` 的“加一条路由/改模块函数”覆盖方式无效 | 用响应改写中间件（或插入 index 0 的路由）并测试；保持 `proxy_auth=false` |
| F4 | 停用/过期用户可能在 403 前先被改角色/写成功审计 | 在角色映射和成功审计之前调用 `_session_block`；失败审计用新短会话 |
| F5 | 登录 CSRF 可选；CAS 回调无速率限制 | `cas_state` 强制；state 进入 service URL（若 CAS 保留 query）；按 `X-Real-IP` 限流；CAS-2 超时 |
| F6 | 安全关键的 wrapper 没有测试、明确在 CI 之外 | `deploy/cas/tests/`；新增 `.github/workflows/cas-tests.yml`；mutation 范围/例外书面化 |

### 1.2 重要项（Phase 0/1 内解决）

| ID | 问题 | 修正方向 |
|---|---|---|
| F7 | email 未 lower/trim；域名白名单空列表语义未定义 | `strip().lower()`；格式/长度校验；空列表 fail-closed；合成邮箱也走白名单 |
| F8 | ST 会进入 edge/uvicorn access log | 明确决策：edge 对 `/api/v1/auth/cas/login.html` 关闭/脱敏 access log（允许 edge 配置例外），uvicorn 过滤器；记录浏览器 history 残余风险 |
| F9 | 唯一管理员若是 CAS-provisioned，CAS 故障时无法本地登录 | 预先创建本地 break-glass 管理员（有密码、不参与 CAS 角色映射）；`TURBO_EA_CAS_BOOTSTRAP_ADMIN` 不是 break-glass |
| F10 | 诊断端点权限、页面 XSS、审计、路由顺序 | 用 `admin.events`；HTML 转义 + CSP/nosniff/no-store；DB `access.cas.diagnostics` 审计；静态路由先于 `{trace_id}`；diag token 用 secret/文件并限流 |
| F11 | 仿真器网络/CDN/证书/allowlist 不通 | 接入 compose 项目网络或 `host.docker.internal`；显式 allowlist；证书生成脚本；`.gitignore` |
| F12 | CAS 配置错误会让整个 backend 启动失败 | `TURBO_EA_CAS_ENABLED` kill switch；配置错误只禁用 CAS，保留本地登录/诊断 |
| F13 | `TURBO_EA_CAS_CA_BUNDLE` 没有挂载 | compose 挂载 CA 文件/目录并测试私有 CA；否则删除该变量、明确 HTTP-only |
| F14 | 升级靠人工 diff + 签名自检，抓不到行为变化 | 固定 `TURBO_EA_TAG`；自动 diff frontend 配置；mock + 真实 CAS 冒烟；canary/回滚触发 |
| F15 | 二期反向 SLO 与“无源码改动/无迁移”冲突 | 明确二期是源码改动阶段（迁移、`cas_sid`、workspace transfer 排除、测试）；或书面接受用例 4 本期不通过 |
| F16 | `scripts/cas_probe.py` 在 `deploy/cas` 之外且打印 PII | 移到 `deploy/cas/tools/probe.py`，加入清单；默认掩码输出 |
| F17 | `_provision_federated_user` 内部 commit，供给+成功审计非原子 | 文档化两段事务；失败路径用新短会话写失败审计；覆盖 create/link/invite/409 测试 |
| F18 | 未处理 attributes 的数组/多值形状 | parser 支持 flat map/数组/XML；多值取确定性首值或拒绝；fixture 测试 |
| F19 | 回滚后 CAS 用户无密码、无法登录；若唯一管理员是 CAS 用户则失去后台 | 回滚 runbook：先把 CAS 用户转 local（设密码）或启用 OIDC；保留本地管理员；演练 |
| F20 | bootstrap admin 的匹配/优先级/已有账号行为未定义 | 明确按规范化 email/账号匹配、每次登录生效、优先于角色映射、已有账号提升/保留规则；测试 |
| F21 | 文档混用 `/auth/me` 与 `/api/v1/auth/me` | 统一写全路径；图内的 `/auth/me` 标注为简写 |
| F22 | 审计 reason 码两套 | 以 `15` 的原因码表为唯一来源；`05` 引用它 |
| F23 | env/文件清单漂移；`logs/` 权限/gitignore | 只保留当前阶段 env；诊断变量 Phase 7 再加；日志目录用命名卷或显式 mkdir/chown |
| F24 | `cas_trace` 缺 Secure；marker 清除 path 未写明 | 统一 Secure；cookie 表加 `cas_trace`；清除 `cas_state`+`cas_trace`；marker 用 `path=/` 清除 |
| F25 | 已有会话没有 marker；401 仍显示登录表单 | 上线说明一次性重新认证；决定 401 回退；可在 `/auth/me` 401 时清 marker 触发下次 CAS |
| F26 | `cas.logout`/`cas.session.issued` 没有 emitter | 指定 emitter（logout 路由/`_issue_session` 补丁）或从事件表删除 |
| F27 | 新公开路由不在 committed OpenAPI；诊断页绕过 MUI/i18n | 明确“部署级 ops 页面”例外；在 `deploy/cas/README.md` 手写 API 说明 |
| F28 | `--log-level info` 不一致；诊断 token 静态 env；`CAS_LOGOUT_URL` service 参数未确认；`ORG_USER_STATUS` 策略未定 | 统一 CMD；token 用 secret；联调确认 logout/CAS 行为；明确状态策略 |

## 2. Phase 0 — 修正设计与决策（Gate 0）

### 2.1 任务

1. 更新 `01`/`03`/`04`/`05`/`06`/`07`/`08`/`09`/`10`/`13`/`14`/`15`，落实 F1–F28 中与设计有关的修正。
2. 记录四个决策：
   - **D-SLO**：CAS 反向 SLO（用例 4）是否本期必须；若必须，二期升级为源码改动阶段。
   - **D-EDGE-LOG**：是否为 `/api/v1/auth/cas/login.html` 关闭/脱敏 edge access log（推荐关闭）；接受 edge 配置例外。
   - **D-CI**：wrapper 的测试与 mutation 是新增 CI job，还是书面申请 maintainer 例外。
   - **D-EMAIL**：EMAIL 必填 / 合成 / 禁止自动开户。
3. 确认 CAS-1/CAS-2 票据共享、service 登记、`USER_ID`/`EMAIL` 探针结果。

### 2.2 Gate 0（全部通过才进入 Phase 1）

- [ ] F1–F6 的修正已写入设计文档；
- [ ] F7–F28 的修正已分配（设计/实现/决策）；
- [ ] D-SLO / D-EDGE-LOG / D-CI / D-EMAIL 有书面结论；
- [ ] 探针确认属性名、EMAIL、`format`、service 登记、service query 是否保留；
- [ ] 本地 break-glass 管理员方案确定；
- [ ] 默认角色/角色映射方案确定。

### 2.3 已确认的决策（2026-12-08）

| 决策 | 建议 | 影响 |
|---|---|---|
| **D-SLO** | 本期只做“应用登出 → CAS 登出”；CAS 反向登出（用例 4）列为**二期源码改动阶段**，并在验收记录中写明偏差 | 不阻塞本期；若业务强制用例 4，需先批准源码改动/迁移 |
| **D-EDGE-LOG** | edge 对 `/api/v1/auth/cas/login.html` 关闭/脱敏 access log；这是 edge 配置的唯一例外 | 多一个 `deploy/cas/edge-nginx.conf` 挂载；日志无原始 `ST-` |
| **D-CI** | 新增 `.github/workflows/cas-tests.yml`（不改旧 CI）；mutation 先覆盖 `src/turboea_cas/` 的纯函数模块，wrapper 依赖部分由 maintainer 书面例外 | CI 绿 + 例外可审计 |
| **D-EMAIL** | A：EMAIL 必填、缺失拒绝；域名白名单空 = 拒绝所有；不合成邮箱 | 最安全；需探针确认 EMAIL 可用 |

> **状态：已确认。** 四项按表中的推荐值执行。它们不改变 F1–F6 的修复；只影响上线范围与 CI/日志策略。实现时同步 `09`/`10`/`15`。

## 3. Phase 1 — 兼容性 spike（先证明再编码）

在一次性容器里用固定 `TURBO_EA_TAG` 验证：

1. `from app.main import app` 可加载；
2. **`/api/v1/auth/sso/config` 响应改写**：中间件或 index 0 路由能加 `proxy_logout_url`，且 `proxy_auth=false`；
3. `_issue_session` 设置 cookie 后返回 `RedirectResponse`，cookie 仍在（FastAPI/Starlette 行为）；
4. `_set_auth_cookie`/`_clear_auth_cookie` 补丁对 login/refresh/logout 全部生效；
5. frontend nginx 副本通过 `nginx -t`，保留 `large_client_header_buffers 4 16k`、缓存头、`/drawio/`；
6. 内部函数 import/签名与文档一致。

**Gate 1：已通过（2026-12-08，固定 `backend/frontend:2.231.0`）**

`deploy/cas/tests/spike/compat_check.py` 在官方 backend 镜像内运行，5 项全过：

1. `app.main:app` 可导入；`/api/v1/auth/sso/config` 在 `app.openapi()` 的 507 条路径中；`/api/v1/auth/cas/login.html` 未预先注册；
2. 响应改写中间件把 `proxy_logout_url` 加入 JSON，`proxy_auth` 保持 `false`；
3. `_issue_session` 在 `RedirectResponse` 上设置 `access_token`（`Path=/api`），状态 302；
4. `_set_auth_cookie`/`_clear_auth_cookie` 补丁能设置/清除 `turboea_signed_in`（`Path=/`），`_issue_session` 调用时能看到补丁；
5. `_provision_federated_user`、`_issue_session`、`_session_block` 的签名与设计一致。

`deploy/cas/tests/spike/nginx-marker.conf` 在官方 frontend 镜像内 `nginx -t` 通过（`large_client_header_buffers 4 16k`、`/drawio/`、静态缓存、SPA fallback 都保留）。

> 发现：`app.routes` 只有 5 个顶层路由（API 路由在子路由/挂载内），检查存在性要用 `app.openapi()["paths"]`；middleware 的 `send` 必须是 async 函数（第一版用了 `list.append`，已修）。

## 4. Phase 2 — wrapper 骨架

- `deploy/cas/src/cas_boot.py` + `src/turboea_cas/boot.py`：加载 app、注册路由、cookie 补丁、config middleware、startup self-check、`TURBO_EA_CAS_ENABLED` kill switch；
- `deploy/cas/src/turboea_cas/`：配置、HTTP client、JSON parser、属性映射、reason codes（按模块拆分）；
- 日志文件 handler + trace_id filter（可先只写文件）。

**Gate 2 — 骨架级已通过（2026-12-08，`backend:2.231.0`）**

- `src/cas_boot.py` + `src/turboea_cas/boot.py`：导入官方 app；注册 `GET /api/v1/auth/cas`；cookie marker 补丁；`/api/v1/auth/sso/config` 中间件；依赖自检；`TURBO_EA_CAS_ENABLED` kill switch。
- `src/turboea_cas/`：配置校验（fail-closed）、JSON/多值解析、身份映射（`cas:<USER_ID>`、邮箱规范化、域名白名单）、CAS-2 客户端、JSONL 文件日志；按 `config`/`parsing`/`identity`/`client`/`cas_log` 等模块拆分。
- 骨架期 41 项测试；A1 后为 76 项：设置/解析/身份/URL/日志/state 开关 + 路由 302/state/cookie、cookie-only state、无 state 拒绝、kill switch 503、cookie marker、SSO config 中间件、错误页转义 + 本地账号匹配/无账号/停用/过期/会话失败 + 仿真器票据表/CAS-1/CAS-2/登出流程 + 4 项 frontend nginx 静态检查（`/login` 等豁免路径必须走 `@spa`，防止内部重定向回 marker 检查）+ 15 项诊断日志/访问/登录页测试 + state.ok、raw ticket/CAS 响应、trace 合并 audit_log、审计查询失败降级、实时控制台 CSP/转义、登出日志、重复 start 复用及 prefetch 忽略的 9 项测试。
- `config/frontend-nginx.conf` 已创建，`nginx -t` 通过；`config/docker-compose.cas.yml`（只写增量，不写 image）/ `config/cas.env.example` / `up-cas.sh` / README 已创建。

**尚未验证**（需要数据库/完整启动，放到 Phase 10 staging）：backend 正常启动、本地登录、`/api/v1/auth/me` 回归。配置错误只禁用 CAS、启动自检日志可读已由骨架测试覆盖。

## 5. Phase 3 — CAS 单端点

- 无 ticket：生成 trace_id、处理 `next`、设置 `cas_state`/`cas_trace`、302 CAS-1；
- 有 ticket：校验 state、调 CAS-2、解析、错误页（含参考号）、成功返回身份；
- 速率限制（按 `X-Real-IP`）与 CAS-2 超时。

**Gate 3**：仿真器成功/失败/超时/XML/缺属性/重放全部通过；无 state 的 ticket 被拒。

## 6. Phase 4 — 本地账号匹配与会话（A1，2026-12-09 重写）

- **不建号、不映射角色、不写 `sso_subject_id`**；
- email 规范化、域名白名单；按 `lower(users.email)` 匹配管理员预建的本地用户；
- 无账号 → `no_account` 失败审计 + 302 `/login`；
- `_session_block` 在成功审计之前；
- `last_login` + `auth.sso.succeeded` + `_issue_session` + marker；
- 本地密码 `/login` 保留为 A1 备用入口。

**Gate 4 — 已通过（2026-12-09，本地）**：6 项 `test_login.py` 覆盖成功匹配/无账号/停用/过期/缺邮箱/会话失败；真实 Postgres + 仿真器 E2E 通过（alice 自动登录、bob → `/login`、users 仍 1 行）；本地密码登录返回 200。

## 7. Phase 5 — frontend nginx 与 edge 日志

- 复制 `frontend/nginx.conf`，加 marker 检查与豁免路径；
- `nginx -t`、header buffers、缓存、`/drawio/`、公开门户/嵌入图；
- 按 D-EDGE-LOG 处理 `/api/v1/auth/cas/login.html` 的 edge access log（关闭/脱敏）。

**Gate 5**：页面/API/门户/嵌入图测试；日志中无 `ST-`；原 OIDC/本地登录不被误跳。

## 8. Phase 6 — 登出

- `/auth/sso/config` 中间件加 `proxy_logout_url=CAS_LOGOUT_URL`；
- 应用登出清 JWT+marker（path=`/`）+ `cas_state`/`cas_trace`，跳 CAS `/sso/logout`；
- 确认 CAS logout 是否需要 `service` 参数。

**Gate 6**：浏览器测试：应用登出 → CAS 登出页；CAS 登出后新访问按 D-SLO 的结果。

## 9. Phase 7 — 文件日志与诊断

- `TimedRotatingFileHandler` + JSONL + trace_id；
- `/app/data/logs/cas`；轮转/保留/权限；可选宿主机挂载；
- `/diagnostics` 页面 + 端点（summary/logs/trace/export/attempts/config/check/health）；
- `admin.events`、`X-CAS-Diag-Token`（secret）、HTML 转义/CSP/nosniff/no-store、DB `access.cas.diagnostics` 审计、静态路由先于动态。

**Gate 7**：日志文件/轮转/检索/导出/权限/XSS/路径遍历/审计测试；仿真器故障可查。

## 10. Phase 8 — CAS 仿真器

- CAS-1 :10443 HTTPS、CAS-2 :27080 HTTP、共享票据表；
- 证书生成（SAN localhost/cas-sim）、`.gitignore`；
- 接入 `turboea_default` 或 `host.docker.internal`；显式 `SIM_SERVICE_ALLOWLIST`；
- 测试用户/控制 API/一次性 ST/service 绑定/XML；
- 与本方案 env 一致的 compose override。

**Gate 8 — 仿真器部分通过（2026-12-08）**：单进程 CAS-1/CAS-2、共享票据表、测试用户、控制 API、证书脚本、compose/README 已实现；5 项仿真器测试 + HTTPS 手工检查通过。浏览器（Playwright）用例和真实 KIAM 对照仍待补。

## 11. Phase 9 — 测试与 CI

- `deploy/cas/tests/`：parser、route、local-account login、security、diagnostics、simulator e2e；
- 新增 `.github/workflows/cas-tests.yml`（不动旧 CI 文件）；
- mutation 范围：`src/turboea_cas/` 纯函数模块；或 D-CI 例外；
- 公开路由 guard 清单/allowlist 条目；
- 测试矩阵见 `11`。

**Gate 9 — 本地部分通过（2026-12-09）**：新增 `.github/workflows/cas-tests.yml`（unit + Postgres/simulator E2E）；本地按同一命令跑通 `e2e_login.py` 和 DB 断言（`role=admin`、`local|`、成功审计 context `account=local`、bob 无账号/无用户行），但尚未在 GitHub Actions 实际跑绿；F1/F2/F4/F5 已有测试，F8（edge 日志脱敏）仍需部署级验证；mutation 范围/例外尚未书面化。

## 12. Phase 10 — 部署、回滚、升级

### 12.1 上线前

- 创建第一个本地管理员并关闭自助注册；
- 保留一个本地 break-glass 管理员；
- 管理员建号时选择角色；CAS 不再做角色映射；
- EMAIL 策略、service 登记、CA 挂载、日志目录权限；
- 固定 `TURBO_EA_TAG`。

### 12.2 上线

- 部署 override；先 staging，再生产；
- 观察 `cas.log`/诊断页/审计；
- 本地/OIDC/代理回归。

### 12.3 回滚

1. A1 下用户本来就是本地账号，无需转换；
2. 保留本地管理员；
3. 删 override，`docker compose up -d`；
4. 验证本地登录/`/auth/me`。

### 12.4 升级

- `docker compose pull`；
- wrapper 启动自检；
- 自动 diff frontend nginx 配置；
- mock + 真实 CAS 冒烟；
- canary/回滚触发。

**Gate 10**：staging 验收 + 生产 canary + 回滚演练 + 升级演练。

## 13. 验收矩阵（摘要）

| 用例 | 覆盖阶段 |
|---|---|
| 未登录 → CAS 登录页 | P3/P5 |
| 已登录 → 直接进入 | P3/P8 |
| 正常登录 | P3/P4/P8 |
| CAS 登出 → 需重新登录 | D-SLO（二期/例外） |
| 应用登出 → CAS 同步登出 | P6/P8 |
| 本地账号匹配 / 未知用户回 `/login` | P4 |
| 停用/过期拒绝 | P4 |
| 原有本地/OIDC/代理回归 | P5/P9 |
| 日志/诊断/排障 | P7/P8 |
| 升级/回滚 | P10 |

## 14. 风险与缓解

| 风险 | 缓解 |
|---|---|
| wrapper 依赖内部函数 | 固定 tag；Phase 1 spike；自检；行为测试 |
| `/auth/sso/config` 改写失效 | Gate 1 先证明；中间件 + 测试 |
| 账号顶替 | F1 命名空间/不静默关联；碰撞测试 |
| CAS 被绕过 | F2 注册关闭 + 本地管理员；测试 |
| 登录 CSRF | F5 state + 限流；测试 |
| ST 进日志 | F8 edge 日志决策；`ST-` 扫描测试 |
| SLO 不满足 | D-SLO 书面结论；二期源码阶段 |
| 回滚失联 | F19 runbook + 演练 |
| CAS 配置错误拖垮 backend | F12 kill switch；测试 |

## 15. 角色与职责

| 角色 | 职责 |
|---|---|
| 开发 | wrapper、frontend 配置、simulator、测试 |
| 运维 | compose/网络/TLS/日志目录/上线/回滚 |
| CAS 管理员 | service 登记、票据共享、CAS 日志/参数 |
| 安全 | F1/F2/F5/F8/F10 复核 |
| 业务 | D-SLO/D-EMAIL/默认角色确认 |

## 16. 完成定义（DoD）

- [ ] Gate 0–10 全部通过；
- [ ] 6 个阻塞项有测试证明已修复；
- [ ] 验收矩阵通过（D-SLO 例外有书面记录）；
- [ ] 日志/诊断/排障演练通过；
- [ ] 回滚/升级演练通过；
- [ ] 设计文档与实现一致；
- [ ] 运维手册/接口说明交付。
