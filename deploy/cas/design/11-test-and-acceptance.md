# 11 · 测试与验收

> wrapper 是安全关键组件，**必须进入 CI**：测试放在 `deploy/cas/tests/`，由新增的 `.github/workflows/cas-tests.yml` 运行（不改旧 CI 文件）。上线前必须跑 CAS 文档的验收用例。F6 的“wrapper 在 CI 之外”是审查阻塞项，不能以“独立维护”代替。

## 1. 测试层次

| 层次 | 对象 | 方式 |
|---|---|---|
| 单元 | `src/turboea_cas/`（parsing/identity/urls/config） | 纯函数 + mock HTTP |
| API | `/api/v1/auth/cas/login.html` 两个分支 | FastAPI TestClient + mock CAS |
| 前端配置 | marker 302 / 豁免路径 | curl + `nginx -t` |
| 端到端 | 真实浏览器 + 测试 CAS | 手工/Playwright |
| 回归 | 本地/OIDC/代理/门户 | 现有测试 + 手工 |

## 2. Mock CAS

> 具体设计见 [`14-cas-simulator.md`](14-cas-simulator.md)：CAS-1 监听 10443（HTTPS，签发票据），CAS-2 监听 27080（HTTP，校验/返回属性），共享票据登记表。
>
> 故障日志/参考号/原因码的测试见 [`15-cas-logging-and-diagnostics.md`](15-cas-logging-and-diagnostics.md)。

建议在 wrapper 测试里起一个本地 HTTP 服务，模拟 CAS-2：

| 场景 | 返回 |
|---|---|
| 成功 | `200 applicationSuccess.attributes` |
| 失败 | `200 authenticationFailure` |
| 缺 EMAIL | 成功但无 `EMAIL` |
| 畸形 | 非 JSON |
| 超时 | 延迟超过 `TURBO_EA_CAS_TIMEOUT` |
| service 不一致 | 失败（模拟 CAS 拒绝） |

Mock CAS-1 只需返回登录页/302（端到端测试时可用）。

## 3. 单元测试（`src/turboea_cas/`）

- JSON 解析：成功、失败、缺字段、数组/多值；
- `EMAIL` / `USER_ID` 缺失：拒绝（无合成、无 login fallback）；
- 域名白名单：非白名单域名拒绝；空白名单是配置错误；
- `next` 校验：`/inventory` 通过；`//evil`、`https://evil`、`\`、控制字符拒绝；
- service URL 拼接与 URL 编码；
- 超时/不可达错误映射。

## 4. API 测试（wrapper 路由）

| 用例 | 期望 |
|---|---|
| 无 ticket，带 `next` | 302 CAS-1；`cas_state`/`cas_trace` 设置 |
| ticket 成功（已有本地用户） | 按邮箱匹配；不建号；JWT + marker；302 next |
| ticket 成功（无本地用户） | 302 `/login`；失败审计 `no_account`；users 不增加 |

| ticket 失败 | 友好错误；无 JWT |
| 缺 `cas_state` / state 不匹配 / 过期 | 拒绝；不校验 ticket；`reason=state_invalid` |
| 缺 EMAIL | 拒绝（不合成） |
| 停用/过期用户 | 403/错误页；**不得先改角色或写成功审计** |
| 未知本地用户 | CAS 成功后 302 `/login`，失败审计 `no_account`，不建号 |
| `next=//evil` | 拒绝/回落 `/` |
| 重复 ticket | 错误页；不重复建号 |
| 超过每 IP 限额 | 429/友好错误；不调 CAS-2 |
| JSON 多值属性 | 解析符合预期；多值取确定性首值 |
| `TURBO_EA_CAS_ENABLED=false` | CAS 路由 503；本地登录正常 |
| 审计 | 成功/失败/角色变化记录；reason 与 `15` 一致 |

## 5. 前端/部署测试

- 无 marker 访问 `/inventory` → 302 `/api/v1/auth/cas/login.html?next=/inventory`；
- 有 marker → `index.html`；
- `/login`、`/auth/*`、`/portal/*`、`/embed/*`、`/drawio/*`、静态资源不被 302；
- `nginx -t` 通过；
- 原本地/OIDC 登录后页面不被误跳；
- `/auth/me` 200/401 行为不变。

## 5.1 日志文件与诊断端点

- 日志写入 `/app/data/logs/cas/cas.log`，JSONL，一行一条；
- 按天轮转、保留 30 天；
- `GET /api/v1/auth/cas/diagnostics/logs?trace_id=…` 能查到完整链路；
- `GET /api/v1/auth/cas/diagnostics/logs/{trace_id}` 返回 first_seen/last_seen/outcome/reason；
- `GET /api/v1/auth/cas/diagnostics` 页面管理员可打开，非管理员 403；
- `GET /logs/export` 有大小/行数上限；
- `POST /check` 用无效 ticket 调 CAS-2，返回 `INVALID_TICKET` 即证明连通；
- 日志中无原始 ST、无 attributes 值；
- 仿真器制造 `invalid_ticket`/`invalid_service`/超时，断言诊断端点能查到原因；
- 文件路径固定，拒绝路径遍历/任意文件读取；
- 诊断访问写 `cas.diagnostics.access`。

## 6. 验收用例

### 6.1 CAS 文档 5 条

1. 未登录访问业务系统 → 跳 CAS 登录页；
2. 已登录 CAS → 直接进入业务系统；
3. 正常登录 → 进入；
4. 在 CAS 登出 → 访问业务系统需要重新登录（**二期**）；
5. 在业务系统登出 → CAS 同步登出。

### 6.2 Turbo EA 专项

- CAS 匹配本地账号后自动进入，角色保持管理员建号时的设置；
- 无本地账号 → 302 `/login`，不建号；
- 停用/过期账号 → 拒绝；
- 应用登出后浏览器到 CAS `/sso/logout`；
- 原 OIDC/本地/代理不回归；
- 审计可查；
- 升级后 wrapper 启动自检通过；
- 回滚删 override 生效。

## 7. 安全测试

- 伪造 ticket → 失败；
- 盗用/重放 ST → 失败；
- service 不一致 → CAS 拒绝；
- 登录 CSRF：无 state/错误 state 的 ticket → 拒绝；
- 回调刷量 → 限流生效；
- `next` 开放重定向 → 拒绝；
- 伪造 `turboea_signed_in` → SPA 仍 401；
- 本地账号/OIDC 账号碰撞 → 不自动合并、不覆盖 subject；
- 已有用户时自助注册 → 403；
- CAS-2 超时 → 不阻塞 DB 连接池；
- edge/uvicorn 日志扫描：不出现 `ST-` 原文；
- 诊断页：非管理员 403；XSS 字符串被转义；路径遍历被拒；访问写 DB 审计；
- 二期：伪造 `logoutRequest` → 来源拒绝；XXE 防护。

## 8. 升级测试

每次换镜像 tag：

1. wrapper 启动自检；
2. mock CAS 全用例；
3. 真实 CAS 冒烟（本地账号自动登录/未知用户被拒/登出）；
4. frontend nginx config diff；
5. 原登录路径回归。

## 9. CI / mutation

- 新增 `.github/workflows/cas-tests.yml`（不改旧 CI 文件），跑 ruff + pytest + 仿真器 e2e；
- `deploy/cas/tests/` 至少覆盖：parser（JSON/多值）、state/限流、供给/碰撞（Phase 4）、停用顺序、诊断（Phase 7：权限/XSS/路径遍历/审计）、配置 kill switch；
- mutation 先覆盖 `cas_auth` 的纯函数（parser、URL/next/state 校验、邮箱规范化）；wrapper 对内部函数的依赖部分若无法纳入 Turbo EA 的 mutation 门禁，由 maintainer 书面例外，写明范围和理由（D-CI）；
- 公开路由 guard/allowlist：按 `test_card_read_scope_guard.py` 的模式登记新路由；
- 如果未来将 wrapper 合入仓库，需要按 Turbo EA 的测试/coverage/mutation 门禁补齐；
- 当前阶段：以 mock + 端到端验收为主，不降低 Turbo EA 自身门禁。

## 10. 验收签字清单

- [ ] 探针属性确认；
- [ ] CAS-1/CAS-2 票据共享确认；
- [ ] service 登记；
- [ ] 默认角色/映射；
- [ ] EMAIL 策略；
- [ ] 本地账号迁移；
- [ ] 5 条验收（4 为二期或已实现）；
- [ ] 原登录回归；
- [ ] 安全测试；
- [ ] 升级/回滚演练。
