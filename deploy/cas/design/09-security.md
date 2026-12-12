# 09 · 安全设计

> CAS 没有 `client_secret`、没有签名 id_token；安全边界是 **ST 一次性 + service 绑定 + 后端到 CAS-2 的校验 + 网络/TLS**。

## 1. 信任模型

```text
用户 ──指纹──> CAS-1 ──签发 ST──> 浏览器
浏览器 ──ST──> Turbo EA backend
backend ──ST + service──> CAS-2 ──校验/返回属性──> backend
backend ──签发自己的 JWT──> 浏览器
```

- Turbo EA **只信任 CAS-2 的校验结果**；
- 不信任浏览器提交的 ticket 本身；
- ST 一次性、短时效、绑定 service；
- 两套会话不混用：CAS 的 TGT/TGC 不进 Turbo EA，Turbo EA 的 JWT 不回传 CAS。

## 2. 威胁与控制

| 威胁 | 控制 |
|---|---|
| 伪造 ticket | 必须 CAS-2 校验；ST 随机、一次性 |
| 盗用 ST | 一次性 + 短时效 + service 绑定；校验走服务端 |
| 把 A 应用的 ST 拿到 B 应用 | `service` 必须完全一致；CAS 拒绝 |
| 重放 ST | CAS 校验后失效；重复回调友好报错 |
| 中间人篡改校验响应 | CAS-2 优先 HTTPS；HTTP 时必须内网隔离；配置 CA bundle |
| 伪造 `turboea_signed_in` | 仅 UX 标记；SPA `/auth/me` 仍 401；不是权限 |
| 开放重定向（`next`） | 只允许本站路径：`/` 开头、无 `//`、无 `\`、无控制字符 |
| 登录 CSRF | **强制** `cas_state` cookie（短时、httpOnly、Secure、SameSite=Lax）；state 尽可能放进 service URL 并由 CAS 原样带回；回调必须校验 |
| 回调刷量/暴力尝试 | 按 `X-Real-IP` 限流（默认 20/min）；CAS-2 超时；失败快速返回 |
| 伪造 CAS 登出通知 | 来源 IP 白名单 / 共享密钥；XML 防 XXE；限制 body |
| 本地账号被接管 | CAS 只匹配邮箱；账号必须由管理员预建；不自动建号 |
| 管理员建号时角色选错 | 建号时显式选角色；定期审计 |
| 邮箱被伪造 | 只信 CAS-2 校验结果；域名白名单；EMAIL 是否可信由 IdP 保证 |
| 管理配置泄露 | 配置用环境变量；不写入镜像；不暴露给前端 |
| ST 进入日志 | 默认只记 `ticket_hash`；`TURBO_EA_CAS_LOG_RAW=true` 时明确记录原始 ticket/CAS 响应，日志按秘密保护，仅 `admin.events`/诊断 token 可读 |
| 诊断页泄露/XSS | `admin.events` 权限或 secret token；HTML 转义 + CSP；`no-store`；访问写 DB 审计 |
| 野指针/SSRF | CAS-1/CAS-2 地址是运维配置，不是用户输入；只对固定主机发请求 |
| DoS | 校验超时；错误快速返回；不在 CAS 网络调用上占用 DB 连接 |

## 3. TLS / 网络

| 链路 | 建议 |
|---|---|
| 浏览器 → CAS-1 | **HTTPS**（示例就是 HTTPS） |
| 浏览器 → Turbo EA | **HTTPS**；否则 `access_token` 不带 `Secure` |
| backend → CAS-2 | 优先 HTTPS；示例是 HTTP，必须内网隔离 |
| backend → PostgreSQL | 内网 |
| CAS-2 → backend（二期登出通知） | 内网；来源白名单 |

- 私有 CA：`TURBO_EA_CAS_CA_BUNDLE` 指向容器内证书；
- 时钟同步：CAS 票据有效期/TLS 都依赖时钟；
- 防火墙：CAS-2 只允许 backend 访问；Turbo EA 的 `/api/v1/auth/cas/login.html` 允许用户浏览器访问。

## 4. service 登记

- 派生 service URL（`TURBO_EA_CAS_PUBLIC_URL` + `/api/v1/auth/cas/login.html`）必须是 CAS 白名单里的精确值；
- 推荐 `https://turbo-ea.example.com/api/v1/auth/cas/login.html`；
- 登录和校验两处必须使用**同一个字符串**；
- 如果 CAS 要求 HTTPS service，而 Turbo EA 只有 HTTP，需要 TLS 终止。

## 5. CSRF / 状态 / 重定向（阻断项 F5）

CAS 本身没有 OAuth 的 `state` 参数，但登录 CSRF 必须防：

1. `/api/v1/auth/cas/login.html` 无 ticket 分支生成随机 `cas_state`，设置短时 cookie（`httpOnly`、`Secure`、`SameSite=Lax`、`path=/api/v1/auth/cas`、默认 600s）；
2. 把 state 放进 `service` 的 query（`.../auth/cas?state=...`）并由 CAS 原样带回；wrapper 用服务端短时表校验 state → 精确 service 字符串。**Phase 1 必须验证 KIAM 是否保留 service query**；若 CAS 要求精确 service 或丢弃 query，设 `TURBO_EA_CAS_STATE_IN_SERVICE=false` 退回 cookie-only 校验，并在 `12` 记录残余风险；
3. 回调缺少/不匹配/过期 state → `reason=state_invalid`，不校验 ticket；
4. 按 `X-Real-IP` 限流（默认 20/min/IP），CAS-2 超时 10s；
5. `next` 只接受本站路径；拒绝绝对 URL、`//host`、反斜杠、控制字符；
6. 登录成功后 302 到 `next`，失败回错误页，不回跳外部。

> cookie-only 的残余风险：攻击者若能让受害者先走一次无 ticket 分支（设置 state cookie），再把自己的 ST 投递到同一浏览器，仍可能形成登录 CSRF。生产应优先使用 service-query state；不能保留 query 时，必须在 `12` 书面接受该风险或改用一次性服务端 nonce + 更短 TTL。

## 6. 登出通知（二期）

CAS 的 `logoutRequest` 是 form POST，文档没有签名：

- 必须限制来源（CAS-2 IP/网段）；
- 或要求共享密钥 header/参数；
- 解析 SAML XML 时禁用外部实体/DTD；
- 限制 body 大小；
- 不把原始 ST 写入日志。

## 7. 审计与日志

记录：

- `auth.sso.succeeded`（provider=cas、subject、created、role change）
- `auth.sso.failed`（原因码以 `15` 的“原因码表”为唯一来源，含 `invalid_ticket` / `no_email` / `no_subject` / `domain_rejected` / `local_account` / `account_provider_conflict` / `inactive` / `expired` / `config_error` / `state_invalid` / `rate_limited`）
- `auth.logout`
- 二期：`auth.cas.logout`

不记录：

- 原始 ST；
- CAS 返回的完整 attributes（可能含 PII）；
- 校验 URL 里的 ticket。

## 8. 最小权限

- 角色由管理员建号时指定；
- CAS 不读取目录角色、不改变 `users.role`；
- `admin.*` 权限不因 CAS 自动放开；
- A1 下没有 bootstrap 管理员；CAS 只匹配管理员预建的本地账号。
- 必须保留一个本地密码管理员，用于 CAS 故障与诊断；
- 关闭自助注册；已有用户时注册接口必须 403。

## 9. 安全清单

- [ ] 派生 service URL 已登记且与校验一致；
- [ ] CAS-2 只对 backend 开放；
- [ ] Turbo EA 对外 HTTPS；
- [ ] `cas_state` 强制校验；CAS 是否保留 service query 已实测；
- [ ] 回调按 `X-Real-IP` 限流；
- [ ] `next` 已做同源校验；
- [ ] 管理员建号时已选择正确角色；CAS 不覆盖角色；
- [ ] EMAIL 策略/规范化/域名白名单已确认；
- [ ] 自助注册已关闭，且已有用户时注册 403；
- [ ] 本地 break-glass 管理员已创建并演练；
- [ ] 登出跳转 `CAS_LOGOUT_URL` 已配置；
- [ ] edge/uvicorn 日志不出现原始 `ST-`（已配置关闭/脱敏）；
- [ ] 诊断页权限、CSP、HTML 转义、DB 审计已测试；
- [ ] wrapper 代码已审查（安全关键）；
- [ ] 固定镜像 tag，升级后跑安全冒烟；
- [ ] 二期 SLO 的通知来源保护已设计。
