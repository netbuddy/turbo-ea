# 04 · 目标架构

> 一句话：**官方镜像不动，wrapper 加一个 CAS 路由，frontend nginx 挂一份配置做 marker 跳转，剩下的全部复用 Turbo EA 原有逻辑。**

## 1. 设计原则

1. **镜像只读**：不重建、不 fork、不改官方源码。
2. **改动在容器层**：启动命令、挂载、环境变量。
3. **新代码集中**：`deploy/cas/`。
4. **旧文件 0 修改**：frontend nginx 用副本挂载。
5. **一个 CAS 端点**：与示例 JSP 等价。
6. **复用优先**：建用户、角色、邀请、会话、审计全部用原函数。
7. **可回滚**：删掉 compose override 即恢复原版。

## 2. 组件与职责

| 组件 | 运行位置 | 职责 | 不做什么 |
|---|---|---|---|
| **浏览器 / SPA** | 用户电脑 | 运行 SPA；发 `/api/*`；渲染页面 | 不验证 ticket；不签 JWT |
| **edge nginx** | 服务器 | 唯一入口；`/` → frontend；`/api/*` → backend | 不做认证 |
| **frontend nginx** | 服务器 | 发 `index.html`/JS/CSS/DrawIO；检查 marker；302 CAS 路由 | **不调 backend**；无业务逻辑 |
| **backend wrapper** | 服务器 | 单 CAS 路由；CAS 校验；用户供给；发 JWT | 不改官方业务代码 |
| **Turbo EA 原逻辑** | 服务器 | 用户、角色、会话、审计、RBAC | 完全不变 |
| **CAS-1** | 外部 | 登录/指纹/签 ST | 不管 Turbo EA 的会话 |
| **CAS-2** | 外部 | 校验 ST/返回属性 | 不直接与浏览器交互 |
| **PostgreSQL** | 服务器 | users/roles/audit 等数据 | — |

> **关键关系：** frontend nginx 只发文件；真正调 API 的是浏览器里的 SPA，经 edge 到 backend。frontend nginx 与 backend 之间没有直接调用。

## 3. 目录结构

```text
deploy/cas/
  src/
    cas_boot.py            # backend wrapper 启动入口（新增）
    turboea_cas/           # CAS 校验/解析/映射/路由（新增，按模块拆分）
  config/
    frontend-nginx.conf    # frontend nginx 配置副本（新增，挂载覆盖）
    docker-compose.cas.yml # compose override（新增）
    env.example            # 环境变量模板
  tools/
    probe.py               # 属性探针
    architecture_gen.py    # 主图生成脚本
  tests/                   # 单元/API/仿真器测试
  README.md                # 部署说明（新增）
  architecture.svg         # 主图
  architecture.png         # 主图预览
  design/                  # 本设计文档
```

## 4. 单端点：两个分支

```text
GET /api/v1/auth/cas/login.html
  ├─ 没有 ?ticket=
  │    ├─ 读取 ?next=（没给就 /）
  │    ├─ 校验 next 必须是本站路径（防开放重定向）
  │    ├─ 生成一次性 state；服务端保存 {service_url, next_path, trace_id}
  │    ├─ 写短时 cookie cas_state + cas_trace
  │    └─ 302 CAS-1 /sso/login?service=<service_url（可含 state）>
  │
  └─ 有 ?ticket=ST-…
       ├─ 校验 state / 限流
       ├─ 调 CAS-2 /sso/p3/serviceValidate?format=json&service=<同一 service_url>&ticket=…
       ├─ 解析 authenticationSuccess.attributes
       ├─ 按邮箱匹配本地用户；不建号、不改角色
       ├─ 写审计
       ├─ 发 Turbo EA JWT（access_token）+ 标记 cookie（turboea_signed_in）
       ├─ 清 cas_state + cas_trace
       └─ 302 state entry 的 next_path 或 /
```

这与示例 JSP 的两个分支一一对应。

## 5. Cookie / 票据

| 名称 | path | 生命周期 | 用途 | 是权限吗 |
|---|---|---|---|---|
| `cas_state` | `/api/v1/auth/cas` | 约 10 分钟 | 防登录 CSRF；关联服务端 state entry | 否 |
| `cas_trace` | `/api/v1/auth/cas` | 约 10 分钟 | 错误页参考号 | 否 |
| `access_token` | `/api` | 24 小时，滑动续期 | **真正的 Turbo EA 会话**（JWT） | **是** |
| `turboea_signed_in` | `/` | 与 JWT 同步 | 告诉 frontend nginx 不要跳 CAS | **否**，仅 UX |
| `TGC` | CAS 域 | CAS 会话 | CAS 自己的登录态 | 否，应用看不到 |

> `turboea_signed_in` 被伪造最多让 nginx 放行页面；SPA 调 `/auth/me` 仍会 401，看不到任何数据。

## 6. 完整流程

```mermaid
sequenceDiagram
    autonumber
    participant B as 浏览器 / SPA
    participant E as edge nginx
    participant F as frontend nginx
    participant W as backend wrapper
    participant A as Turbo EA 原逻辑
    participant C1 as CAS-1 登录/发票据
    participant C2 as CAS-2 校验/用户信息
    participant D as PostgreSQL

    B->>E: GET /inventory（无 marker）
    E->>F: GET /inventory
    F-->>B: 302 /api/v1/auth/cas/login.html?next=/inventory
    B->>E: GET /api/v1/auth/cas/login.html?next=/inventory
    E->>W: GET /api/v1/auth/cas/login.html?next=/inventory
    W-->>B: Set-Cookie cas_state + cas_trace；302 CAS-1 login
    B->>C1: GET login?service=…
    C1-->>B: TGC；302 service?ticket=ST-…
    B->>E: GET /api/v1/auth/cas/login.html?ticket=ST-…（Cookie: cas_state）
    E->>W: GET /api/v1/auth/cas/login.html?ticket=ST-…
    W->>C2: GET serviceValidate?format=json&service=…&ticket=…
    C2-->>W: JSON attributes
    W->>A: 按邮箱匹配本地用户 / 审计
    A->>D: users / roles / sso_invitations / audit_log
    W-->>B: Set-Cookie access_token + turboea_signed_in；302 /inventory
    B->>E: GET /inventory（有 marker）
    E->>F: GET /inventory
    F-->>B: index.html + SPA
    B->>E: GET /auth/me（JWT）
    E->>A: GET /auth/me
    A-->>B: 200 UserResponse
```

## 7. `/auth/me` 在流程中的位置

- CAS 回调成功后，backend 已经设置 `access_token`；
- SPA 加载后调 `/auth/me`；
- **200** → 渲染应用；
- **401** → 登录页 / 重新走 CAS。

它是“登录状态自检 + 用户/权限加载”，不是 CAS 特有接口，原版就有。

## 8. 为什么满足约束

| 约束 | 满足方式 |
|---|---|
| 官方镜像不重建 | backend 只改 `command`；frontend 只挂配置 |
| 新目录 | `deploy/cas/` |
| 旧文件 0 修改 | compose override + nginx 配置副本 |
| 快速升级 | wrapper 启动自检；frontend 配置 diff；固定 tag |
| 回滚 | 删除 override，`docker compose up -d` |
| 不弹登录窗 | frontend nginx 在 SPA 加载前就 302 CAS |
| 不单独建用户 | 管理员在 Turbo EA 建号；CAS 只按邮箱匹配，不自动开户 |
| 原登录不回归 | marker 补丁让原路径也设 marker |

## 9. 架构与时序图

- [认证交互主图](../auth-interactions-imagegen.png)：使用固定泳道对照原有登录与 CAS 登录，逐跳展示浏览器、edge、frontend、backend 和 CAS 的交互。

- [部署架构图](../architecture.svg)：浏览器、四个应用容器、外部 CAS 的部署边界，以及运行时扩展点。
- [登录时序图](../login-sequence.svg)：页面入口、CAS 认证、应用会话三个阶段；浏览器与应用的所有交互均经过 edge。
- wrapper 与原 app 在同一 backend 进程内，不是独立服务；frontend 与 backend 之间没有调用。
- 文件挂载与变更边界见 [`13-file-inventory.md`](13-file-inventory.md)，Cookie 与登出细节见 [`08-sessions-and-logout.md`](08-sessions-and-logout.md)。
