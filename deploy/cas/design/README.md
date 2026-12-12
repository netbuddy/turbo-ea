# Turbo EA × KIAM CAS 单点登录设计方案

> **状态**：设计稿 v0.2（2026-12）。独立审查已完成，结论 **NEEDS FIXES**；6 个阻塞项与一批重要问题的修正进入 [`16-implementation-plan.md`](16-implementation-plan.md) 的 **Phase 0**。等待探针结果确认 CAS 属性名、`EMAIL` 可用性、`format=json`、service 登记方式与 service query 是否保留。
>
> **范围**：这是面向部署与运维的内部设计文档，**不是** Turbo EA 用户手册，不随产品发布，也不参与 `docs/` 的多语言与截图流程。
>
> **认证交互主图**：[原有登录与 CAS 登录逐跳对照](../auth-interactions-imagegen.png)（内置 imagegen）
>
> **总览解说图**：[原有登录 → CAS 接入 → 容器扩展](../architecture-explained.png)（imagegen 创作）
>
> **补充技术图**：[部署架构 SVG](../architecture.svg) · [PNG](../architecture.png)；[登录时序 SVG](../login-sequence.svg) · [PNG](../login-sequence.png)

![浏览器、edge nginx、frontend nginx、backend 与 CAS 的认证交互](../auth-interactions-imagegen.png)

认证交互图为主图：页面请求经 edge 到 frontend，API 请求经 edge 到 backend；frontend 返回 302 后，由浏览器重新请求 CAS 路由。marker 控制页面引导，backend 的 JWT 校验决定 API 访问。上下两组泳道分别展示原有登录与 CAS 登录。[完整提示词](../auth-interactions-imagegen-prompt.txt)。

### 认证机制补充图

![A3 自动触发、JWT 与 Cookie、marker 分工及固定 service](../auth-mechanisms-supplement.png)

[查看完整图片](../auth-mechanisms-supplement.png)。本图解释 SPA 初始化为何触发 `/auth/me`、JWT 的签名机制、Cookie 的自动保存与携带、页面 marker 与 API JWT 的分工，以及固定 `service` 与服务端 state entry 记住原页面的区别。使用内置 imagegen 生成；[完整提示词](../auth-mechanisms-supplement-prompt.txt)。

![原有登录、CAS 接入及容器扩展方式](../architecture-explained.png)

总览图按三个章节解释原有登录流程、CAS 新增入口及容器运行时扩展。蓝色表示原有系统，橙色表示新增接入，绿色表示复用能力。所有组件均为目标设计，不表示实现已经完成。

总览图使用内置 imagegen 生成；[完整生成提示词](../architecture-imagegen-prompt.txt)与[箭头修订提示词](../architecture-imagegen-edit-prompt.txt)保存在同目录。补充技术图可通过 `python deploy/cas/tools/architecture_gen.py` 生成（需安装 `cairosvg`；输出到 `deploy/cas/`）。

---

## 一句话

**不重建任何官方镜像**：在 backend 容器启动时套一个 wrapper（`cas_boot:app`），新增一个 `/api/v1/auth/cas/login.html` 端点；在 frontend 容器挂载一份 nginx 配置，检查 marker 并跳转；CAS 校验成功后复用 Turbo EA 原有的建用户、角色、会话、审计逻辑，发出 Turbo EA 自己的 JWT。

---

## 目标

1. 用户打开 Turbo EA → 前端 nginx 自动跳转 CAS → 指纹登录 → 回到原页面，**不弹 Turbo EA 登录窗口**。
2. 首次登录**自动创建 Turbo EA 用户**（CAS 服务端校验结果是可信身份）。
3. 复用现有 RBAC、角色、最后管理员保护、审计与 JWT 会话；账号由管理员预建。
4. **官方镜像不动**；升级时 `docker compose pull` 只换 tag；新增代码全部在 `deploy/cas/`。
5. 原有本地密码、OIDC、反向代理三条登录路径**不回归**。

## 非目标（本期）

- 不做 SAML、LDAP、SCIM。
- 不做门户（portal）与发布图表的 CAS 登录；它们继续走 OIDC。
- 不做 MCP OAuth 的 CAS 化；CAS-only 部署下 MCP 不可用。
- 不做 CAS 主动发起的反向 SLO（单点登出）；只做应用主动登出并跳转 CAS `/sso/logout`。
- 不做管理后台的 CAS 配置界面；配置通过环境变量。

---

## 关键决策（摘要）

| 决策 | 结论 | 理由 |
|---|---|---|
| 接入方式 | 新增 CAS Client，不改 OIDC | 现有 OIDC 不覆盖 CAS；CAS 是独立协议 |
| 镜像 | 官方镜像不重建 | 升级快，避免每次合并源码 |
| 扩展位置 | backend wrapper + frontend nginx 配置挂载 | 新代码集中在新目录，旧文件 0 修改 |
| 端点 | 单个 `GET /api/v1/auth/cas/login.html`，两个分支 | 与示例 JSP 等价：无 ticket 跳 CAS，有 ticket 登录 |
| 前端自动跳转 | `turboea_signed_in` marker + nginx 302 | 前端容器不改 JS/构建产物 |
| 返回原页面 | 服务端 state entry 保存 `next_path` | 固定 service URL，避免 CAS query 参数问题；不再额外下发 `cas_next` cookie |
| 用户模型 | 全本地账号；CAS 只按邮箱验证身份 | 管理员建号/定角色；无自动开户、无角色映射、无 `sso_subject_id` |
| 会话 | 复用 `_issue_session` / JWT cookie | CAS 的 ST 不是会话；JWT 才是 |
| 登出 | 复用 `proxy_logout_url` 机制指向 CAS | 无需改前端登出代码 |
| SLO | 最小版不做 CAS 反向 SLO | 无状态 JWT 无法按 ST 撤销；二期设计 |
| 配置 | `TURBO_EA_CAS_*` 环境变量 | 部署级集成，不碰管理后台 |

---

## 阅读顺序

| 文档 | 内容 | 主要读者 |
|---|---|---|
| [`01-context-and-goals.md`](01-context-and-goals.md) | 背景、现状、目标、约束、验收标准 | 所有人 |
| [`02-current-turboea-auth.md`](02-current-turboea-auth.md) | 原版认证体系、JWT、RBAC、`/auth/me`、前后端关系 | 开发、运维 |
| [`03-cas-protocol-and-two-servers.md`](03-cas-protocol-and-two-servers.md) | CAS 3.0 流程、CAS-1/CAS-2、ST/TGT、示例代码 | 开发、集成 |
| [`04-target-architecture.md`](04-target-architecture.md) | 目标架构、单端点、Cookie、组件职责 | 所有人 |
| [`05-backend-design.md`](05-backend-design.md) | wrapper、`src/turboea_cas/`、路由、配置、审计 | 后端开发 |
| [`06-frontend-design.md`](06-frontend-design.md) | frontend nginx 配置、marker、豁免路径、`/auth/me` | 前端/运维 |
| [`07-provisioning-and-rbac.md`](07-provisioning-and-rbac.md) | 全本地账号模型、邮箱匹配、管理员建号、A1 备用登录 | 后端、管理员 |
| [`08-sessions-and-logout.md`](08-sessions-and-logout.md) | Cookie、登出、SLO 缺口、MCP 限制 | 后端、运维 |
| [`09-security.md`](09-security.md) | 信任模型、威胁与控制、TLS、审计 | 安全、运维 |
| [`10-deployment-and-operations.md`](10-deployment-and-operations.md) | compose override、环境变量、上线/回滚/升级、排障 | 运维 |
| [`11-test-and-acceptance.md`](11-test-and-acceptance.md) | 单测、API、前端、验收用例、Mock CAS | 测试、开发 |
| [`12-decisions-risks-open-questions.md`](12-decisions-risks-open-questions.md) | 决策记录、风险、备选方案、待确认问题 | 所有人 |
| [`13-file-inventory.md`](13-file-inventory.md) | 文件清单、挂载点、变更边界 | 开发、运维 |
| [`14-cas-simulator.md`](14-cas-simulator.md) | CAS-1/CAS-2 仿真器、10443/27080 端口、测试控制 API、端到端验收 | 测试、开发 |
| [`15-cas-logging-and-diagnostics.md`](15-cas-logging-and-diagnostics.md) | 文件日志、trace_id、原因码、只读诊断端点（页面为后续）、排障矩阵 | 运维、开发 |
| [`16-implementation-plan.md`](16-implementation-plan.md) | **实施方案**：独立审查修正（Phase 0）、兼容性 spike、分阶段任务、Gate、测试/回滚/升级 | 所有人 |

---

## 目录结构

```text
deploy/cas/
  architecture-explained.png # imagegen 总览解说图
  architecture.svg          # 补充部署架构图
  architecture.png          # 主图预览
  login-sequence.svg        # 登录时序图
  login-sequence.png        # 登录时序预览
  design/                   # 本设计文档
    README.md
    01-context-and-goals.md
    ...
  src/
    cas_boot.py             # uvicorn 入口（薄）
    turboea_cas/            # wrapper 包，按模块拆分
      config.py             # 环境变量/校验
      models.py             # CasValidation / CasIdentity
      reasons.py            # 原因码
      urls.py               # service/login URL + next 校验
      parsing.py            # JSON 解析
      identity.py           # 邮箱/登录名/显示名/域名白名单
      client.py             # CAS-2 客户端
      cas_log.py            # JSONL 文件日志
      state.py              # state store + 限流
      cookies.py            # marker 补丁 + CAS cookies
      middleware.py         # SSO config 响应改写
      errors.py             # 错误页
      runtime.py            # 运行时对象
      routes.py             # CAS 路由两个分支
      login.py              # 本地账号匹配、审计、会话签发
      diagnostics.py        # 日志过滤（纯函数）
      diagnostic_page.py    # 浏览器登录/查询页
      diagnostic_routes.py  # admin.events 只读诊断端点
      boot.py               # 接入官方 app
  config/
    frontend-nginx.conf     # marker 检查（nginx -t 通过）
    docker-compose.cas.yml  # compose override
    cas.env.example         # 环境变量模板（copy 为 cas.env，gitignored）
  tools/
    probe.py                # CAS 属性探针（默认掩码）
    architecture_gen.py     # 两张图的生成脚本（输出到 deploy/cas/）
  tests/                    # 已创建：76 项测试 + e2e_login.py
    spike/                  # Phase 1 兼容性 spike（已通过）
  simulator/                # CAS-1/CAS-2 仿真器（已实现）
```

---

## 使用方式

1. 先读 `01`、`02`、`03`，理解“原版怎么工作”和“CAS 两台服务器各自做什么”。
2. 再看 `04`、`05`、`06`，理解改造边界与前后端调用关系。
3. 部署前读 `07`–`10`，确认账号、角色、安全、运维前提。
4. 开发/测试按 `11` 的用例执行。
5. 所有待确认事实汇总在 `12`；探针结果回来后再收敛配置默认值。
6. 实施顺序、Phase 0 修正和 Gate 以 `16` 为准；Gate 0 未通过不进入编码。
