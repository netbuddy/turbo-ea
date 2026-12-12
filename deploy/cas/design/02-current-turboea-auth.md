# 02 · 原版 Turbo EA 认证体系与前后端关系

> 本文回答两个问题：**原版怎么登录**、**前端和后端到底谁调谁**。CAS 改造必须建立在这两个事实之上。

## 1. 三条认证路径

| 路径 | 入口 | 谁验证用户 | Turbo EA 拿到什么 |
|---|---|---|---|
| 本地密码 | `POST /api/v1/auth/login` | Turbo EA（bcrypt） | 用户输入的密码 |
| OIDC SSO | `GET /auth/sso/config` → IdP → `POST /auth/sso/callback` | 外部 IdP | 签名过的 `id_token` claims |
| 可信反向代理 | `POST /auth/proxy/session` | 前置换证网关 | HTTP 头 + 共享密钥 |

三条路径最终都调用同一个会话签发逻辑（`_issue_session`），设置 Turbo EA 自己的 JWT cookie。

**原版没有 CAS Client。** CAS 的 `serviceValidate` 是另一套协议，不能复用 OIDC 或代理路径。

## 2. 会话：JWT + httpOnly cookie

- JWT 算法：HS256，签发/验证使用 `SECRET_KEY`；
- claims：`sub`（用户 UUID）、`role`、`iat`、`exp`、`iss=turbo-ea`、`aud=turbo-ea`；
- cookie：`access_token`，`httpOnly`、`SameSite=Lax`、`path=/api`、`Secure` 由 `X-Forwarded-Proto` 决定；
- 有效期：`ACCESS_TOKEN_EXPIRE_MINUTES`，默认 24 小时；
- 前端每 10 分钟调 `POST /auth/refresh` 滑动续期；
- 服务端没有会话表；JWT 本身就是会话。

**这就是为什么 frontend nginx 看不到登录状态**：JWT cookie 的 path 是 `/api`，浏览器请求 `/inventory` 这种页面时不会带上它。CAS 方案额外设置 `turboea_signed_in`（path=`/`）作为 UX 标记。

## 3. `/auth/me` 是什么

`GET /api/v1/auth/me` 是 **backend API**，不是页面。

SPA 加载后第一件事就是调它，问三个问题：

1. **我登录了吗？**（JWT cookie 是否有效）
2. **我是谁？**（id、email、display_name、role）
3. **我能做什么？**（permissions、`type_permissions`、UI 偏好）

返回 `UserResponse`：

```json
{
  "id": "…",
  "email": "…",
  "display_name": "…",
  "role": "member",
  "role_label": "Member",
  "permissions": { "inventory.view": true, "…": true },
  "type_permissions": { "Application": { "inventory.edit": true } },
  "ui_preferences": { "dashboard_default_tab": "overview" }
}
```

- **200** → SPA 知道已登录、是谁、有什么权限，正常渲染；
- **401** → SPA 显示登录页；CAS 方案下 frontend nginx 通常会先把用户送去 CAS。

`/auth/me` 不负责登录，只负责“登录状态自检 + 用户/权限加载”。

## 4. 用户与 RBAC

- `users` 表是权限、负责人、干系人、评论、审计的唯一锚点；
- `email` 唯一；`sso_subject_id` 唯一；`auth_provider` 为 `local` / `sso`；
- 角色在 `roles` 表（admin / bpm_admin / member / viewer 等），默认角色是 `member`；
- 权限由 `PermissionService` 按角色 + 干系人角色逐请求计算；
- `SsoInvitation` 允许管理员按 email 预分配角色；
- 目录角色映射规则：首个匹配、claim 缺失不改、未知回落默认、最后管理员不降级。

## 5. 前端 / 后端到底谁调谁

这是最容易误解的地方。

```text
浏览器（用户电脑）
  ├─ 运行 SPA（React/JS）
  ├─ 请求页面文件：GET /inventory
  └─ 发 API 请求：GET /api/v1/auth/me、/api/v1/cards…

服务器
  ├─ edge nginx：唯一入口，按路径分派
  │    ├─ /          → frontend nginx
  │    └─ /api/*     → backend
  ├─ frontend nginx：静态文件仓库
  │    └─ 只发 index.html / JS / CSS / DrawIO；不调 backend
  └─ backend：业务办公室
       ├─ 处理 /api/*
       ├─ 读写 PostgreSQL
       └─ 签发 JWT
```

**关键结论：**

- `frontend nginx` **不会**调用 `backend`；
- 真正发 API 请求的是**浏览器里的 SPA**；
- `edge nginx` 是门卫，只按 `/` 和 `/api` 把请求分给 frontend / backend；
- frontend nginx 没有任何业务逻辑，也没有数据库/会话/用户状态。

> 主图的“图解：为什么 frontend nginx 不调用 backend？”和“文件仓库 / 业务办公室 / 门卫”三个比喻，就是这张关系的可视化。

## 6. 原版登录时序

```mermaid
sequenceDiagram
    autonumber
    participant B as 浏览器 / SPA
    participant E as edge nginx
    participant F as frontend nginx
    participant A as backend
    participant D as PostgreSQL

    B->>E: GET /inventory
    E->>F: GET /inventory
    F-->>B: index.html + JS（SPA 开始运行）
    B->>E: GET /api/v1/auth/me
    E->>A: GET /api/v1/auth/me
    A-->>B: 401（未登录）
    B->>B: 渲染 LoginPage
    B->>E: POST /api/v1/auth/login（或 OIDC / 代理）
    E->>A: 校验身份
    A->>D: 查/写 users、roles
    A-->>B: Set-Cookie access_token（JWT）
    B->>E: GET /api/v1/auth/me（带 JWT）
    E->>A: 校验 JWT、查用户
    A-->>B: 200 UserResponse（role / permissions）
    B->>B: 渲染应用
```

## 7. CAS 改造复用了什么

| 能力 | 现有实现 | CAS 改造 |
|---|---|---|
| 找/建用户 | `_provision_federated_user` | **A1 不复用**；CAS 只按邮箱匹配管理员预建的本地用户 |
| 邀请 | `SsoInvitation` | **A1 不复用**；管理员直接建号 |
| 默认角色 | `_default_role_key` | **A1 不复用**；建号时管理员指定 |
| 角色映射/最后管理员 | `_resolve_mapped_role` / `_apply_directory_role` | **A1 不复用**；CAS 不改角色 |
| 会话签发 | `_issue_session` / `_set_auth_cookie` | 直接复用 |
| 审计 | `audit_log.record` | 直接复用（provider=cas） |
| JWT / RBAC / DB | 现有 | 完全不变 |
| `/auth/me` | 现有 | 完全不变 |

**没有重写任何业务逻辑**；wrapper 只是把 CAS 身份翻译成现有函数认识的输入。

## 8. 总览解说图对应

[总览解说图](../architecture-explained.png)第一章展示原有登录与三条认证路径，第二章展示新增 CAS 入口如何接到同一套认证与会话能力，第三章展示 wrapper 与配置挂载的实现边界。
