# 06 · 前端设计（frontend nginx 配置）

> 前端容器 **不改镜像、不改 JS、不改构建产物**；只挂载一份 nginx 配置副本，加一条 marker 检查。

## 1. frontend 容器到底是什么

| 事实 | 说明 |
|---|---|
| 它是一个运行中的 nginx | 监听 8080，读取 `/usr/share/nginx/html` |
| 它只有静态文件 | `index.html`、带 hash 的 JS/CSS、图片、DrawIO 静态资源 |
| 它没有业务逻辑 | 没有数据库、没有用户会话、没有 API |
| 它不调用 backend | 只把文件发给浏览器 |
| SPA 运行在浏览器里 | React/JS 下载后在用户电脑上执行，**它才是调 `/api/*` 的人** |

> [部署架构图](../architecture.svg)将 SPA 放在浏览器内，frontend 与 backend 分别由 edge 路由连接，体现上述职责。

## 2. 挂载方式

官方 frontend 镜像的配置路径：

```text
/etc/nginx/conf.d/default.conf
```

compose override 挂载：

```yaml
services:
  frontend:
    volumes:
      - ./deploy/cas/config/frontend-nginx.conf:/etc/nginx/conf.d/default.conf:ro
```

`config/frontend-nginx.conf` 是官方 `frontend/nginx.conf` 的副本，只加一段 marker 检查。

## 3. 配置改动

在 `location /` 中增加：

```nginx
if ($cookie_turboea_signed_in = "") {
    return 302 /api/v1/auth/cas/login.html?next=$uri;
}
try_files $uri $uri/ /index.html;
```

### 3.1 为什么用 `$uri` 而不是 `$request_uri`

- `$uri` 是规范化路径，不带 query，拼到 `?next=` 里无歧义；
- `$request_uri` 带 query，直接拼接会和 `&` 冲突（`next=/inventory?tab=a&x=b`
  会被解析成 `next=/inventory?tab=a` + `x=b`）；
- 首次登录丢失筛选 query 是可接受的；需要保留时再改成服务端 state entry
  保存完整路径（不能直接把原始 query 拼进 `next`）。

### 3.2 豁免路径必须走 `@spa`

`/login`、`/auth/`、`/portal/`、`/embed/` 的 `try_files` 末尾必须是命名
location `@spa`，不能写 `/index.html`。`try_files` 的 URI 回退是**内部重定向**，
会重新进入 `location /` 并再次执行 marker 检查，导致 `/login` 也被 302 到 CAS。
`@spa` 直接 `try_files /index.html =404`，不经过 marker 检查；`tests/test_nginx_config.py`
固定这一点。

### 3.2 需要豁免的路径

以下路径不能加 marker 检查，否则会被送到 CAS：

| 路径 | 原因 |
|---|---|
| `/login` | 本地管理员后备登录页 |
| `/auth/*` | OIDC 回调、设置密码、忘记密码 |
| `/portal/*` | 公开门户（无账号访问） |
| `/embed/*` | 公开嵌入图 |
| `/drawio/*` | DrawIO 静态资源 |
| `/assets/*`、静态文件 | SPA 的 JS/CSS/图片 |
| `/api/*` | 不经过 frontend（edge 直接转 backend） |

实现上可以用 `location` 优先级（`= /login`、`^~ /auth/`、`^~ /portal/`、`^~ /embed/`、`^~ /drawio/`、静态文件正则）让它们绕过 marker 检查。

## 4. 为什么不改前端 JS

1. 官方镜像是构建产物，改 JS 要重新构建，违背“不重建镜像”。
2. 登录状态由 backend 设置在 cookie 里；SPA 的 `/auth/me` 会自然识别。
3. 自动跳转只需要 nginx 在**页面请求**阶段做 302，不需要 React 参与。
4. 登出复用现有 `proxy_logout_url` 机制，不需要改 `useAuth.logout()`。

## 5. 前端 ↔ 后端调用关系

```text
浏览器 / SPA
  ├─ GET /inventory          → edge → frontend nginx → index.html + JS
  ├─ GET /api/v1/auth/me     → edge → backend
  ├─ GET /api/v1/cards       → edge → backend
  └─ GET /api/v1/auth/cas/login.html    → edge → backend（CAS 登录/回调）
```

- **frontend nginx 不调用 backend**；
- 所有 API 请求由浏览器里的 SPA 发起，经 edge 转发；
- frontend nginx 的 302 只是把浏览器**导航**到 backend 的 CAS 路由。

## 6. `/auth/me` 与登录页

- CAS 回调成功后，backend 设置 `access_token`；
- SPA 加载后调 `/auth/me`；
- **200** → 直接渲染应用；
- **401** → 显示登录页（正常情况下 nginx 已先跳 CAS，不会到这里）。

在 `/login` 豁免路径下，管理员仍可以用本地密码登录；本地登录也会设置 `turboea_signed_in`，后续页面不会被误跳。

### 6.1 本地登录与自助注册（阻断项 F2/F9）

- `/login` 的豁免既用于 break-glass 管理员，也用于 A1 保留的本地密码登录；
- 首个管理员创建后关闭自助注册（`registrationEnabled=false`），并验证已有用户时 `POST /api/v1/auth/register` 返回 403；
- 所有用户都是 `auth_provider="local"`；CAS 只匹配邮箱，不改变账号类型或角色；
- 如条件允许，在 edge 对 `/login` 加 IP 白名单（可选，不作为唯一防线）。

### 6.2 已有会话（升级后首次访问）

`turboea_signed_in` marker 只对补丁生效后的新会话设置；升级前已登录的用户没有 marker：

- 首次页面请求会被 nginx 送到 CAS；CAS 有 TGC 时自动发 ST，用户无感；
- 本地/OIDC 用户若被送到 CAS，可能遇到 `/login` 或错误页；上线说明应要求重新登录一次；
- 如果 marker 存在但 `/api/v1/auth/me` 返回 401，SPA 仍会显示登录表单；可在 `src/turboea_cas/` 的 `/auth/me` 401 响应中间件上清除 marker，让下一次页面请求重新走 CAS（作为可选增强，需测试不会造成循环）。

## 7. 公开门户 / 嵌入图

`/portal/*`、`/embed/*` 走的是 OIDC 门户认证，不是 Turbo EA 用户会话。marker 检查必须豁免，否则公开访问者会被送到 CAS。

## 8. 升级时的处理

1. 拉新 frontend 镜像；
2. 取出新镜像里的 `/etc/nginx/conf.d/default.conf`；
3. 和 `deploy/cas/config/frontend-nginx.conf` diff；
4. 把官方新增的内容合并进来，只保留 marker 检查这一小段；
5. `nginx -t` 验证；
6. 重启 frontend。

> 这段配置是方案里唯一“覆盖旧文件”的地方；保持 diff 最小。

## 9. 验证

- 无 marker 访问 `/inventory` → 302 `/api/v1/auth/cas/login.html?next=/inventory`；
- 有 marker 访问 `/inventory` → `index.html`；
- `/login`、`/auth/*`、`/portal/*`、`/embed/*` 不受 marker 影响；
- `/assets/*` 正常返回，不被 302；
- `nginx -t` 通过；
- 原 OIDC / 本地登录后页面不被误跳。
