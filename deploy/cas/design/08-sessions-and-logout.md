# 08 · 会话、Cookie 与登出

> CAS 的 ST 不是 Turbo EA 的会话；Turbo EA 的 JWT 才是。两者生命周期解耦，这是理解登出行为的关键。

## 1. 两个会话体系

| 体系 | 凭证 | 生命周期 | 谁维护 |
|---|---|---|---|
| CAS 会话 | TGT / TGC | CAS 会话有效期 | CAS-1 |
| Turbo EA 会话 | `access_token` JWT | 24 小时，滑动续期 | Turbo EA backend |

CAS 登录成功只证明“这个人是谁”；Turbo EA 仍然签发自己的 JWT。

## 2. Cookie / 票据

| 名称 | path | 生命周期 | 用途 | 关键属性 | 是权限吗 |
|---|---|---|---|---|---|
| `cas_state` | `/api/v1/auth/cas` | 默认 600s | 防登录 CSRF；回调校验 | httpOnly、Secure、SameSite=Lax | 否 |
| `cas_trace` | `/api/v1/auth/cas` | ~10 分钟 | 把错误页参考号与日志关联 | httpOnly、Secure、SameSite=Lax | 否 |
| `access_token` | `/api` | 24h，滑动续期 | Turbo EA JWT | httpOnly、Secure、SameSite=Lax | **是** |
| `turboea_signed_in` | `/` | 与 JWT 同步 | frontend nginx 判断是否跳 CAS | 非 httpOnly（nginx 要读）、Secure、SameSite=Lax | 否 |
| `TGC` | CAS 域 | CAS 会话 | CAS 登录态 | CAS 管理 | 否 |
| ST | 不落地为 cookie | 一次性 | 浏览器带回 backend | — | 否 |

> 清除时：`access_token` 用 `/api`，`turboea_signed_in` 用 `/`，`cas_state`/`cas_trace` 用 `/api/v1/auth/cas`；漏掉 path 会留下“幽灵 cookie”。

## 3. 应用主动登出

流程：

```text
用户点“退出”
  ├─ 前端调 POST /api/v1/auth/logout
  ├─ backend 清 access_token（/api）+ turboea_signed_in（/）
  ├─ wrapper 追加清 cas_state/cas_trace（/api/v1/auth/cas）
  ├─ 前端读 /api/v1/auth/sso/config 的 proxy_logout_url
  └─ 浏览器跳转 CAS-1 /sso/logout
        ├─ CAS 结束 TGC
        └─ CAS 通知其他接入应用（如果它们实现了 SLO）
```

`proxy_logout_url` 由 wrapper 在 `/api/v1/auth/sso/config` 响应中注入，**不打开 `proxy_auth`**，因此不会触发代理自动会话。`CAS_LOGOUT_URL` 是否要带 `service` 参数（登出后回跳地址）需和 CAS 管理员确认；默认先不带，只做单点登出。

这覆盖 CAS 文档测试用例 5（业务系统登出 → CAS 同步登出）。

## 4. CAS 主动发起的反向 SLO（缺口）

CAS 文档测试用例 4：在 CAS 登出 → 访问业务系统要重新登录。

最小版 **不覆盖**：

- Turbo EA 是 24h 无状态 JWT；
- 没有服务端会话表，无法按 ST 撤销；
- CAS 的 `logoutRequest`（`SessionIndex=ST`）没有接收器。

影响：

- 用户在 CAS 门户登出后，浏览器里的 Turbo EA JWT 仍然有效，直到过期；
- 已打开的标签页仍可继续调 API；
- 重新打开 Turbo EA 时，frontend nginx 看到 marker 仍会放行（直到 marker 过期）。

> 如果验收强制用例 4，必须进入二期，见第 5 节。

## 5. 二期：CAS 反向 SLO 设计

### 5.1 会话表

新增 `cas_sessions`：

| 列 | 说明 |
|---|---|
| `id` | sid（UUID） |
| `user_id` | FK users |
| `session_index_hash` | ST 的哈希，唯一/索引 |
| `created_at` / `revoked_at` / `expires_at` | 生命周期 |
| `logout_reason` | 可选 |

### 5.2 JWT 绑定

- `create_access_token` 增加可选 `cas_sid`；
- JWT 带 `cas_sid`；
- `get_current_user` 仅当 `cas_sid` 存在时查一次会话是否 revoked（与 MCP `msid` 模式一致）；
- `/auth/refresh` 保留 `cas_sid`。

### 5.3 通知接收器

```text
POST /api/v1/auth/cas/logout
Content-Type: application/x-www-form-urlencoded

logoutRequest=<samlp:LogoutRequest …>
  <samlp:SessionIndex>ST-…</samlp:SessionIndex>
</samlp:LogoutRequest>
```

- 解析 `SessionIndex`；
- 按 hash 找 `cas_sessions`；
- 标记 `revoked_at`；
- 写审计 `auth.cas.logout`。

### 5.4 安全

CAS 文档没有给 `logoutRequest` 签名，因此必须：

- 来源 IP 白名单（CAS-2 地址）；
- 或共享密钥（如果 CAS 支持附加 header/参数）；
- XML 解析防 XXE/实体膨胀；
- 限制 body 大小；
- 不记录原始 ST。

### 5.5 代价（二期 = 源码改动阶段）

- 每次带 `cas_sid` 的请求多一次 DB 查询；
- 需要 Alembic 迁移 + 模型 + workspace transfer 排除（会话是运行时状态）；
- 需要清理过期行；
- 需要新增/更新审计词表；
- 需要修改 `deps.py`/`security.py` 的 `get_current_user` 条件检查。

> 这些都不是 `deploy/cas/` 内能完成的，也不是“只改 compose”能完成的。若业务方要求用例 4 本期必须通过，必须把二期升级为源码改动阶段并重新评估升级/回滚成本（D-SLO）。

## 6. 过期、刷新、停用

| 场景 | 行为 |
|---|---|
| JWT 过期 | `/auth/refresh` 失败 → SPA 401 → 登录页 / CAS |
| 前端 10 分钟刷新 | 续 24h；marker 同步续期 |
| 管理员停用用户 | `get_current_user` 检查 `is_active` → 401 |
| 用户离职（CAS 侧） | 新登录被 CAS 拒绝；已有 JWT 直到过期（无反向 SLO） |
| 浏览器关闭 | JWT 最长 24h 后失效；CAS TGC 可能仍有效 → 下次访问直接发新 ST |
| frontend marker 过期 | 下次页面请求跳 CAS；CAS 有 TGC 时自动登录 |

## 7. MCP

Turbo EA 的 MCP OAuth 流程依赖常规 SSO（OIDC）。**CAS-only 部署下 MCP 不可用**；需要 MCP 时另配 OIDC 身份提供方。

## 8. 行为矩阵

| 操作 | 最小版 | 二期 |
|---|---|---|
| 应用内登出 | ✅ 清 JWT+marker，跳 CAS `/sso/logout` | ✅ |
| CAS 门户登出 → 新访问要求登录 | ❌（JWT 仍有效） | ✅ `cas_sessions` + 通知 |
| CAS 会话超时 | 新登录被拒；旧 JWT 到过期 | ✅ 可撤销 |
| 管理员停用 | ✅ 立即 401 | ✅ |
| MCP | ❌ 需 OIDC | ❌/另配 |
