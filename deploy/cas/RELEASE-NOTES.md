# Turbo EA × KIAM CAS 发布说明

**包名**：`turbo-ea-cas-2.201.2-r6`  
**适用**：Turbo EA `2.201.2`  
**日期**：2026-12-11  
**性质**：内网测试 / 受控试点版本

---

## 1. 这个版本包含什么

在**不修改、不重建官方镜像**的前提下，为 Turbo EA 增加 KIAM CAS 单点登录：

- CAS-1 浏览器登录，CAS-2 `serviceValidate`
- 用 CAS 返回的 `EMAIL` 匹配 Turbo EA 本地账号
- 命中且启用的本地账号自动签发 Turbo EA JWT
- 无本地账号 → `/login`，不自动创建
- 停用/过期 → 403
- 本地密码 `/login` 保留为破窗入口
- CAS 登出跳转 `CAS_LOGOUT_URL`，并写本地 `cas.logout`
- 实时诊断控制台：轨迹、事件线、原始 JSON、CAS 返回数据、筛选、UTC+8
- 可选 raw 调试日志：ticket、CAS 原始响应

账号模型是 **A1：全本地账号**。CAS 不建号、不映射角色、不写 `sso_subject_id`。

---

## 2. 本版新增/修复

### 2.1 登录轨迹

- 新增 `cas.state.ok`，state 通过不再靠推断
- `/trace` 合并 `cas.log` 与 `audit_log`，每条带 `source`
- 审计查询失败时仍返回 cas.log，并给出 `audit_error`
- 登出写 `cas.logout`，带掩码用户和 `login_trace_id`
- 登出 Cookie 有掩码身份；旧登出记录从登录轨迹推导身份

### 2.2 重复导航 / 预取

- 浏览器 `prefetch` / `prerender` 请求：
  - 返回 204
  - 不创建 state
  - 不创建 trace
  - 写无 `trace_id` 的 `cas.start.prefetch_ignored`
- 第二次真实导航带着有效 `cas_state`：
  - 复用原 trace/state
  - 写 `cas.start.reused`
  - 不再产生孤立的“未回调”轨迹

### 2.3 诊断控制台

- 真实页面替换原简单表单
- 全宽布局，字体放大
- CAS 返回数据解析面板
- 每个事件旁原始 JSON
- 已进入 / 未找到账号 / 未回调 / 已登出 筛选
- 时间显示 UTC+8，原始 JSON 保持 UTC
- CSP：nonce 脚本/样式，`connect-src 'self'`

### 2.4 安全

- `TURBO_EA_CAS_LOG_RAW` 默认 `false`
- raw 开启时诊断页顶部显示敏感信息警告
- 诊断 token HttpOnly Cookie，1 小时
- 登出身份只记掩码邮箱
- 不记录 CAS 内部 TGT/TGC

### 2.5 r2：KIAM 兼容默认值

- `cas.env.example`、`docker-compose.cas.yml` 和安装手册模板中
  `TURBO_EA_CAS_STATE_IN_SERVICE` 默认改为 `false`
- 修复 KIAM 回调 `...?state=xxx?ticket=ST-xxx` 导致登录失败/404 的问题：
  KIAM 直接给 service 追加 `?ticket=`，会吞掉已有的 state 查询参数

### 2.6 r3：回调路径 index.html 别名

- backend 同时注册 `/api/v1/auth/cas` 和 `/api/v1/auth/cas/index.html`，
  两条路径进入同一个 CAS 处理函数
- 用于内网网关/WAF 拒绝“最后一段无扩展名”URL 的场景
- Cookie `Path=/api/v1/auth/cas` 同时覆盖两个路径，state/trace 行为一致
- `validate_next` 同样拒绝把这两个回调路径当作 `next`

### 2.7 r4：回调路径收口为固定值

- 规范的固定回调路径改为 `/api/v1/auth/cas/login.html`（网关要求文件名时使用）
- backend 注册三个固定路径：`/api/v1/auth/cas`、`.../login.html`、
  `.../index.html`（r3 兼容）；不再是任意 path
- `TURBO_EA_CAS_SERVICE_URL` 的 path 只接受这三个值，且不允许 query/fragment；
  其它值在启动时记 `cas.config.invalid` 并禁用 CAS，本地登录保留
- 前端 marker 跳转固定为 `/api/v1/auth/cas/login.html?next=$uri`，
  不再需要按部署手改
- 启动日志和诊断配置摘要新增 `service_path`，便于核对 KIAM 登记值

### 2.8 r5：单一路径 + 只配置 origin

- **只注册一个回调路径**：`/api/v1/auth/cas/login.html`；默认路径和
  `index.html` 别名全部移除（与 r4 及更早**不兼容**）
- **删除 `TURBO_EA_CAS_SERVICE_URL`**，改为 `TURBO_EA_CAS_PUBLIC_URL`
  （origin，未设置时回退 `TURBO_EA_PUBLIC_URL`）；service URL 固定派生为
  `<origin>/api/v1/auth/cas/login.html`，path 不再可配置
- origin 带路径/查询/片段，或仍只设置旧变量时，启动记 `cas.config.invalid`
  并禁用 CAS（本地登录保留）
- 启动日志与诊断配置摘要输出完整的 `service_url`，可直接照抄登记 KIAM

### 2.9 r6：升级硬门禁

- 新增 `TURBO_EA_CAS_REQUIRED`（本包默认 `true`）：CAS 已启用但不可用时，
  官方 `/api/health` 返回 503，容器标记 unhealthy；本地 `/login` 保留。
  这是**部署失败告警**，不允许靠关闭它绕过。
- `tools/verify-upgrade.sh` 默认把当前 checkout 的 `backend/app` 挂载进官方
  镜像，直接测试最新源码；`--image-only` 才只测已发布镜像。
- CAS CI 的 unit/e2e 都挂载 `backend/app`，路径过滤新增 `backend/app/**`；
  上游改认证内部接口时，CI 在发布前变红。
- 新增 `UPGRADE.md`：四层验证、升级检查表、失败后的适配流程；验证失败必须
  改 CAS 模块，不允许让 CAS 静默禁用。

---

## 3. 测试结果

在官方 `2.201.2` backend 镜像内：

```text
Ran 80 tests
OK
```

覆盖：

- config / parsing / identity / URLs / state / cookies
- CAS-1 / CAS-2 仿真流程
- 本地账号匹配 / 无账号 / 停用 / 过期
- state 校验 / 限流 / kill switch / 错误页转义
- JSONL 日志 / trace 合并 / 诊断端点 / 诊断页
- raw ticket / CAS 响应
- 登出日志 / 掩码身份
- 重复 start 复用 / prefetch 忽略
- frontend nginx 配置

浏览器手工验证：

- 管理员和 token 两种登录
- 真实轨迹列表、事件线、原始 JSON
- CAS 返回数据解析
- 筛选、搜索、刷新、复制、深色主题
- 移动端 390px 无页面横向溢出
- 登出 `cas.logout` 与用户身份
- Chrome `prefetch;prerender` 被忽略

---

## 4. 已知限制

1. **真实 KIAM 未联调**  
   当前为 simulator；真实 CAS 属性名、JSON 结构、service 注册、证书仍需现场验证。

2. **真实单点登出未验证**  
   当前浏览器 GET `CAS_LOGOUT_URL`。如果 KIAM 要求 POST 或 `service` 参数，需要适配。

3. **负载/并发未测试**  
   单 backend 进程、内存 state、文件日志；未做高并发和日志容量测试。

4. **升级/回滚未在真实版本演练**  
   包提供兼容性检查和回滚步骤，但正式升级前必须演练。

5. **edge access log**  
   CAS 回调 URL 含 ticket，edge 可能记录查询串；生产前需评估脱敏。

6. **raw 日志敏感**  
   `TURBO_EA_CAS_LOG_RAW=true` 会记录 ticket、完整邮箱和属性值；测试结束应关闭。

7. **E2E 需要干净数据库**  
   共享目标库若已存在测试用户（如 bob），E2E 的“未知用户”断言会失败；属测试数据状态，不是产品逻辑失败。

8. **KIAM 的 ticket 追加方式**  
   KIAM 回调时直接给 service 追加 `?ticket=ST-...`，不判断 service 是否已有查询参数。
   因此 `TURBO_EA_CAS_STATE_IN_SERVICE` 必须为 `false`（r2 已把模板默认改为
   `false`）。若设为 `true`，回调会变成 `...?state=xxx?ticket=ST-...`，ticket
   被吞进 state 值，登录失败或页面报 404。

9. **回调路径固定为 login.html，不支持网关改写前缀**  
   service URL 的 path 固定为 `/api/v1/auth/cas/login.html`。如果内网网关在
   路径前加前缀并剥离，Cookie 的 Path 和回调路由需要另行适配；本包按
   “路径不被改写”部署。

---

## 5. 升级/回滚摘要

- 升级：备份 → pull → `compat_check.py` → 测试 → `up-cas.sh`
- 升级后的完整验证流程见 `UPGRADE.md`，一键脚本
  `tools/verify-upgrade.sh <backend-image>`
- 关闭 CAS：`TURBO_EA_CAS_ENABLED=false` + 重启 backend
- 完全回滚：只用官方 `docker-compose.yml` 重建 backend/frontend
- 无数据库迁移；本地用户和审计不丢

---

## 6. 结论

本包适合：

- 内网受控验证
- 1–2 个测试用户试点
- 真实 KIAM 属性和登出联调

本包暂不适合：

- 无真实 KIAM 联调的全量生产上线
- 未验证真实 CA/TLS 的正式环境
- 未演练回滚的生产变更
