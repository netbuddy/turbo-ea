# 12 · 决策记录、风险、备选方案与待确认问题

## 1. 决策记录（ADR 风格）

### D1 · 新增 CAS Client，而不是改 OIDC

- **背景**：KIAM 提供 CAS 3.0，不是 OIDC。
- **决定**：新增独立的 CAS 路径。
- **后果**：不污染现有 OIDC/代理逻辑；代价是需要新 wrapper。

### D2 · 不重建官方镜像

- **背景**：Turbo EA 升级频繁。
- **决定**：backend 用 wrapper 启动；frontend 挂载配置副本；compose override。
- **后果**：升级快；wrapper 依赖内部函数，需要固定 tag + 自检。

### D3 · 单端点两个分支

- **背景**：示例 JSP 一个 URL 两个分支。
- **决定**：`GET /api/v1/auth/cas/login.html` 同时处理“无 ticket 跳 CAS”和“有 ticket 登录”。
- **后果**：与示例等价；不需要前端回调页。

### D4 · marker cookie（`turboea_signed_in`）

- **背景**：JWT cookie path=`/api`，frontend nginx 看不到。
- **决定**：所有登录路径额外设 path=`/` 的 marker。
- **后果**：nginx 可判断是否跳 CAS；marker 不是权限。

### D5 · 服务端 state entry 记住原页面

- **背景**：CAS 回跳固定 service URL。
- **决定**：`next_path` 存在一次性 state entry 里，与 `cas_state` 一起消费；不再下发 `cas_next` cookie。
- **后果**：service URL 固定；少一个 cookie；state 丢失时用户重新登录即可。

### D6 · 复用原有 session/audit，不复用 provisioning

- **决定**：只复用 `_issue_session`、`_session_block`、cookie 补丁和 `audit_log`；
  不调用 `_provision_federated_user` / `_apply_directory_role`。
- **后果**：账号由管理员创建；CAS 只匹配本地账号，wrapper 依赖面更小，2.201.2 也兼容。

### D7 · 应用主动登出跳 CAS；反向 SLO 二期

- **决定**：复用 `proxy_logout_url` 指向 CAS `/sso/logout`；CAS 主动通知暂不做。
- **后果**：用例 5 覆盖；用例 4 需二期。

### D8 · CAS 配置走环境变量

- **决定**：不做管理后台；`TURBO_EA_CAS_*` env。
- **后果**：部署级配置；改配置需重启/改 compose。

### D9 · 两台 CAS 共享票据

- **背景**：CAS-1 发票据，CAS-2 校验。
- **决定**：假设共享票据登记表/用户数据；上线前确认。
- **后果**：若不共享，流程不通。

### D10 · frontend 配置副本挂载

- **决定**：复制 `frontend/nginx.conf`，加 marker 检查，挂载覆盖。
- **后果**：升级需 diff；旧文件 0 修改。

### D11 · 全本地账号，CAS 不做 subject（2026-12-09 A1）

- **决定**：不写 `sso_subject_id`，不要求 `USER_ID`；CAS 验证的邮箱匹配管理员
  预建的本地账号。
- **后果**：没有 SSO 账号概念、没有自动开户/邀请/角色映射；账号接管风险由
  “管理员建号 + 企业邮箱唯一 + CAS 服务端校验”控制。

### D12 · 关闭自助注册 + 保留本地密码（A1）

- **决定**：首个管理员创建后设 `registrationEnabled=false`；保留一个本地
  break-glass 管理员；A1 下所有本地账号的密码登录都保留为备用入口。
- **后果**：CAS 故障仍可登录后台/诊断；但本地密码是 CAS 之外的第二条认证路径，
  不是“CAS 唯一入口”。

### D13 · 诊断页是部署级 ops 页面（审查 F10/F27）

- **决定**：诊断 HTML 不经过 React/MUI/i18n；使用 `admin.events` 权限、CSP、HTML 转义、DB 审计。
- **后果**：这是对前端/ i18n 约定的书面例外，仅限 `deploy/cas/`。

### D14 · CAS 回调日志脱敏（审查 F8）

- **决定**：edge 对 `/api/v1/auth/cas/login.html` 关闭/脱敏 access log；uvicorn 过滤器只记 `ticket_hash`。
- **后果**：edge 配置多一个挂载（旧文件 0 修改的唯一例外）；浏览器 history 的 ST 残余风险另行记录。

### D15 · 本期不做 CAS 反向 SLO（2026-12-08 确认）

- **决定**：本期只做“应用登出 → CAS 登出”；CAS 反向 SLO（验收用例 4）列为二期源码改动阶段，验收记录写明偏差。
- **后果**：不阻塞本期；若业务强制用例 4，需先批准源码改动/迁移。

### D16 · edge 关闭 CAS 回调 access log（2026-12-08 确认）

- **决定**：edge 对 `/api/v1/auth/cas/login.html` 关闭/脱敏 access log。
- **后果**：新增 `deploy/cas/edge-nginx.conf` 挂载；日志中不出现原始 `ST-`。

### D17 · 新增独立 CAS CI（2026-12-08 确认）

- **决定**：新增 `.github/workflows/cas-tests.yml`，不改旧 CI；mutation 覆盖 `src/turboea_cas/` 纯函数，wrapper 依赖部分书面例外。
- **后果**：`deploy/cas/tests/` 成为必跑测试；例外范围写入 PR 说明。

### D18 · EMAIL 必填（2026-12-08 确认）

- **决定**：采用策略 A：EMAIL 必填、缺失拒绝；域名白名单空 = 拒绝所有；不合成邮箱。
- **后果**：最安全；若探针发现 EMAIL 普遍为空，必须回到 Gate 0 重新决策。

## 2. 风险

| 风险 | 影响 | 缓解 |
|---|---|---|
| wrapper 依赖内部函数 | 升级后启动失败 | 固定 tag；启动自检；mock 测试 |
| frontend nginx 配置漂移 | 升级后 marker 失效 | diff 官方配置；保持最小改动 |
| CAS 反向 SLO 缺失 | 用例 4 不通过 | 二期 `cas_sessions` + 通知 |
| EMAIL 为空 | 无法匹配本地账号 | 探针确认 EMAIL 属性；缺失即拒绝 |
| CAS-2 HTTP | 内网被篡改风险 | 内网隔离；优先 HTTPS/CA |
| 管理员建号时角色选错 | 用户权限过大/过小 | 建号时显式选角色；定期审计 |
| 本地邮箱与 CAS 邮箱不一致 | 用户被送到 `/login` | 建立用户时核对企业邮箱 |
| service 未登记 | CAS 拒绝 | 上线前登记 |
| 两台 CAS 不共享票据 | ST 校验失败 | 厂商确认/集群化 |
| wrapper 不在 CI | 缺陷漏检 | 独立测试；升级冒烟 |

## 3. 备选方案

### 3.1 重新构建镜像，直接改源码

- 优点：最直接，无内部函数耦合。
- 缺点：每次升级合并源码；违背“官方镜像”约束。
- 结论：不采用。

### 3.2 覆盖前端构建产物（JS）

- 优点：不新增容器。
- 缺点：文件名带 hash，升级必坏；不可维护。
- 结论：不采用。

### 3.3 CAS 网关 sidecar（Plan B）

- 新增一个反向代理容器，CAS 校验后把身份注入 `X-Forwarded-*` + 共享密钥，交给 Turbo EA 现有代理认证路径。
- 优点：不依赖 Turbo EA 内部 Python 函数；前端无需改。
- 缺点：要自己写完整反向代理（SSE/上传/大文件）；复制用户建号逻辑。
- 结论：wrapper 不可接受时的备选。

### 3.4 OIDC（如果 KIAM 支持）

- 如果 KIAM 能提供 OIDC 且签名算法兼容（非 SM2），现有 OIDC 路径可直接用。
- 当前确认使用 CAS，故不采用。

## 4. 待确认问题

1. 属性名：`LOGON_ACCOUNT` 还是 `LOGIN_ACCOUNT`？`USER_ID`/`EMAIL`/`ORG_ID`/`ORG_USER_STATUS` 是否下发？
2. `EMAIL` 是否必填、唯一、可信？缺失时选 A/B/C 哪种策略？
3. `format=json` 是否启用？（Phase 2 已固定 JSON；探针只需确认 CAS-2 接受该参数）
4. `service` 允许什么 URL？是否白名单？HTTPS 强制吗？
5. CAS-1 与 CAS-2 是否共享票据登记表/用户数据？
6. 是否强制 CAS 反向 SLO（用例 4）？
7. 本地账号迁移清单/邮箱是否一致？
8. 默认角色设什么？是否配置角色映射？
9. 是否需要 MCP？CAS-only 下 MCP 不可用。
10. Turbo EA 是否 HTTPS 对外？私有 CA 是否受信？
11. `ORG_USER_STATUS` 是否用于拒绝无效用户？
12. 审计 action：沿用 `auth.sso.*` 还是新增 `auth.cas.*`？

## 5. 签字清单

- [ ] 业务方确认验收范围（含 SLO 是否二期）；
- [ ] CAS 管理员确认 service 登记与两台服务器票据共享；
- [ ] 安全确认 EMAIL/域名/默认角色策略；
- [ ] 运维确认网络/TLS/回滚；
- [ ] 开发确认 wrapper 自检与测试；
- [ ] 上线后 24 小时观察审计与错误日志。
