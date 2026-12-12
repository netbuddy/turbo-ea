# Turbo EA 升级后的 CAS 验证与适配

> **适用**：`deploy/cas` 的 KIAM CAS wrapper。r5 起回调路径固定为
> `/api/v1/auth/cas/login.html`，service URL 由 `TURBO_EA_CAS_PUBLIC_URL`
> （回退 `TURBO_EA_PUBLIC_URL`）+ 该固定路径派生。
>
> **原则**：升级不是"CAS 自己禁用也能过"。验证是**硬门禁**：任何一层失败，
> 升级立即停止，先按最新代码适配 CAS 模块；适配完成并重新验证通过后，才允许
> 部署新版本。

---

## 0. 为什么是硬门禁

CAS 是这个部署的核心登录方式，不是可选插件。上游升级可能改变 wrapper 依赖的
官方内部接口（`_set_auth_cookie`、`_clear_auth_cookie`、`_issue_session`、
`_session_block`）或前端 nginx 配置。

- **验证失败 = 升级失败**：`compat_check.py` / 76 项测试 / CI 任一处失败，都
  不允许继续部署。
- **运行时不允许静默降级**：包内默认
  `TURBO_EA_CAS_REQUIRED=true`。CAS 已启用但不可用时，官方 `/api/health`
  返回 503，容器被标记为 **unhealthy**——这是部署失败的明确告警，不是可接受
  的运行状态。本地 `/login` 仍保留，仅作为破窗入口。
- 只有明确要一个纯本地登录实例时，才设置
  `TURBO_EA_CAS_ENABLED=false`（kill switch）或 `TURBO_EA_CAS_REQUIRED=false`。

### 0.1 首次在一台新机器上

新机器只需要 Git 和 Docker。克隆你自己的 fork，并把官方仓库加为 `upstream`：

```bash
git clone https://github.com/netbuddy/turbo-ea.git
cd turbo-ea
git remote add upstream https://github.com/vincentmakes/turbo-ea.git
git fetch upstream
```

**不要用 `--depth 1` 克隆**：第 6 节的适配需要 `git diff` 到 CAS 基线提交，
浅克隆里没有历史。

确认远端：

```bash
git remote -v
# origin   → https://github.com/netbuddy/turbo-ea.git
# upstream → https://github.com/vincentmakes/turbo-ea.git
```

确保 Docker 能拉到目标镜像（内网换成现场 registry）：

```bash
docker pull ghcr.io/vincentmakes/turbo-ea/backend:latest
```

镜像地址按现场 registry 替换。默认脚本用
`ghcr.io/vincentmakes/turbo-ea/backend:latest`；内网使用镜像时显式传参：

```bash
ghcr.1ms.run/vincentmakes/turbo-ea/backend:<TAG>
```

> 验证脚本在**仓库 checkout** 里默认测试 `backend/app` 最新源码；在只有交付包
> 的机器上（没有 `backend/app`）自动退化为测试镜像。两种模式见第 2 节。

---

## 1. 合并上游

```bash
# origin   = 你的仓库（netbuddy/turbo-ea）
# upstream = 官方仓库（vincentmakes/turbo-ea）

git fetch upstream
git switch main
git merge upstream/main

# 唯一需要人工合并的文件：frontend/nginx.conf 的副本
diff frontend/nginx.conf deploy/cas/config/frontend-nginx.conf
```

把上游 nginx 的新改动合并进 `deploy/cas/config/frontend-nginx.conf`，
**保留 marker 相关段落**：

- `location /` 里的 `return 302 /api/v1/auth/cas/login.html?next=$uri;`
- `/login`、`/auth/`、`/portal/`、`/embed/` 的豁免
- `@spa` 命名 location

`deploy/cas/` 是新增目录，正常情况下与上游没有 Git 冲突。

---

## 2. 一键验证（硬门禁）

在仓库 checkout 里直接运行：

```bash
./deploy/cas/tools/verify-upgrade.sh
```

脚本默认把**当前 checkout 的 `backend/app`** 挂载到官方镜像的 `/app/app`，
测试的是你 fork 的最新源码，而不是只测已发布镜像。

在只有交付包的机器上没有 `backend/app`，脚本会自动进入镜像模式；如果要在包
机器上测试另一个源码 checkout，用 `--source /path/to/turbo-ea`。镜像地址按
现场 registry 替换（内网 `ghcr.1ms.run/...`）。

也可以显式指定：

```bash
# 测试另一个 checkout
./deploy/cas/tools/verify-upgrade.sh --source /path/to/turbo-ea

# 只测已发布镜像（升级前的 canary）
./deploy/cas/tools/verify-upgrade.sh --image-only ghcr.io/vincentmakes/turbo-ea/backend:<TAG>
```

脚本依次执行：

1. `tests/spike/compat_check.py`：5 项内部接口检查，输出 JSON；
2. 完整 76 项单元/API 套件（无需环境变量）；
3. 检查前端 nginx 副本仍包含 marker 重定向、配置里没有旧变量
   `TURBO_EA_CAS_SERVICE_URL`，并打印与官方 `frontend/nginx.conf` 的差异。

**任何一步失败，脚本以非 0 退出，并打印 `ADAPTATION REQUIRED`。此时不要部署，
按第 6 节适配。**

---

## 3. 四层验证

### 3.1 静态兼容（compat_check.py）

```bash
docker run --rm \
  -v "$PWD/deploy/cas:/opt/cas:ro" \
  -v "$PWD/backend/app:/app/app:ro" \
  ghcr.io/vincentmakes/turbo-ea/backend:<TAG> \
  python /opt/cas/tests/spike/compat_check.py
```

它验证五件事：

1. `app.main:app` 可导入，`/api/v1/auth/sso/config` 存在；
2. ASGI 中间件能改写 SSO config 响应（登出跳转）；
3. `_issue_session` 能在 `RedirectResponse` 上设置 auth cookie；
4. `_set_auth_cookie` / `_clear_auth_cookie` 的 marker patch 生效，
   且 `_issue_session` 调用时能看到 patch；
5. `_issue_session(request, response, user)` / `_session_block(user)` 签名未变。

输出是 JSON 数组；任何一项 `ok:false` 都表示官方内部接口变了。

### 3.2 单元/API 套件

```bash
docker run --rm \
  -v "$PWD/deploy/cas:/opt/cas:ro" \
  -v "$PWD/backend/app:/app/app:ro" \
  ghcr.io/vincentmakes/turbo-ea/backend:<TAG> \
  python -m unittest discover -s /opt/cas/tests -t /opt/cas
```

预期：

```text
Ran 80 tests
OK
```

覆盖：配置派生/校验、固定回调路径、state/限流、Cookie、CAS-1/CAS-2 解析、
本地账号匹配/无账号/停用/过期、错误页转义、诊断端点/页面、prefetch 忽略、
重复 start 复用、前端 nginx 配置、`TURBO_EA_CAS_REQUIRED` 健康门禁。

### 3.3 启动自检与健康门禁

部署后先看 backend 日志：

```bash
docker exec turboea-backend-1 grep 'cas.config.loaded' /app/data/logs/cas/cas.log | tail -1
```

必须满足：

```json
{
  "event": "cas.config.loaded",
  "available": true,
  "required": true,
  "service_url": "http://<TURBO_EA_HOST>/api/v1/auth/cas/login.html",
  "service_path": "/api/v1/auth/cas/login.html",
  "log_raw": false,
  "errors": []
}
```

再检查：

```bash
docker exec turboea-backend-1 env | grep TURBO_EA_CAS_PUBLIC_URL
curl -sS -o /dev/null -w '%{http_code}\n' http://127.0.0.1/api/health   # 200
docker compose ps backend   # 必须是 healthy
```

- `/api/health` 返回 **503** → CAS 已启用但不可用；这是部署失败，不是可接受
  状态。先看 `cas.config.loaded.errors` / `cas.boot.dependencies_missing`，
  修复后重建 backend。
- `TURBO_EA_CAS_ENABLED=false`（主动 kill switch）时健康门禁不拦截；
  这是运维主动关闭，不是升级结果。

### 3.4 功能冒烟 / E2E

**自动**：CI 的 `CAS Tests` e2e job 会启动 Postgres + CAS 仿真器 + wrapper，
并把 checkout 的 `backend/app` 挂载进 backend 容器，验证正常登录、未知用户
不建号、审计写入。

**手工**：按 `INSTALL.md` 第 7 节的 14 个场景。升级后至少跑：

| # | 场景 | 预期 |
|---|---|---|
| 1 | 本地破窗 `/login` | 正常进入，不被跳 CAS |
| 2 | 正常 CAS 登录 | 回到原页面；`cas.session.issued` |
| 3 | CAS 有效但本地无账号 | 302 `/login`；不建号；`cas.account.missing` |
| 4 | 停用/过期账号 | 403；不发 JWT |
| 10 | 登出 | `cas.logout`；浏览器跳 KIAM |
| 14 | kill switch | `TURBO_EA_CAS_ENABLED=false` 后 CAS 503，本地登录仍可用 |

正常登录的日志顺序（`state_in_service=false` 时）：

```text
cas.start
cas.redirect
cas.callback
cas.state.query_missing   ← WARNING，正常
cas.state.ok
cas.validate.request
cas.validate.ok
cas.account.matched
cas.session.issued
```

---

## 4. CI 机制

`.github/workflows/cas-tests.yml`：

| Job | 内容 | 何时跑 |
|---|---|---|
| `unit` | compat_check + 80 项，**checkout 源码**挂载进官方镜像 | push `main`、PR、手动 |
| `e2e` | Postgres + 仿真器真实登录，backend 也挂载 checkout 源码 | 同上 |

- 路径过滤包含 `deploy/cas/**`、`backend/app/**` 和 workflow 本身。上游升级
  只要改了 `backend/app`，就会自动触发——这是硬门禁的一部分。
- 镜像仍用 `ghcr.io/vincentmakes/turbo-ea/backend:latest` 提供依赖；被测试的
  是 checkout 里的最新 `backend/app`。
- 生产部署仍应在 `.env` 固定 `TURBO_EA_TAG`，不要跟 `latest`。
- fork 的 Actions 需启用（Settings → Actions → Allow all actions）；本 workflow
  只用自动的 `GITHUB_TOKEN`，不需要额外 secrets。

---

## 5. 每次升级的检查表

复制下表逐项打勾：

- [ ] `git merge upstream/main` 完成，`deploy/cas` 无冲突
- [ ] `diff frontend/nginx.conf deploy/cas/config/frontend-nginx.conf` 已合并
- [ ] `./deploy/cas/tools/verify-upgrade.sh`（源码模式）通过：compat 5/5、
      80 项 `OK`
- [ ] 新镜像已 `docker pull`，旧镜像/旧 tag 仍保留可回滚
- [ ] `TURBO_EA_CAS_REQUIRED=true` 已设置
- [ ] 启动日志 `cas.config.loaded`：`available:true`、`required:true`、
      `service_url` 正确、`errors:[]`
- [ ] `/api/health` 200，`docker compose ps backend` 为 healthy
- [ ] 本地 `/login` 管理员可登录
- [ ] CAS 正常用户可进入；未知用户回 `/login` 不建号
- [ ] 停用/过期用户被拒绝
- [ ] 登出写 `cas.logout` 且浏览器跳 KIAM
- [ ] 诊断页管理员/token 可打开，能看到新 trace
- [ ] kill switch 演练：`TURBO_EA_CAS_ENABLED=false` 后 CAS 503、本地登录可用
- [ ] 记录本次使用的 `TURBO_EA_TAG` 和 CAS 包版本（rN）

---

## 6. 验证失败后的适配流程

验证失败不是"让 CAS 自己禁用"，而是**现在就改**：

1. **定位**
   - `compat_check.py` 看 JSON 里 `ok:false` 的 `check`/`error`；
   - 测试失败看第一个 traceback，通常在 `src/turboea_cas/login.py` 或
     `middleware.py`。
2. **对比官方最新代码**

   ```bash
   git diff <CAS基线提交>..HEAD -- backend/app/api/v1/auth.py
   git diff <CAS基线提交>..HEAD -- backend/app/main.py frontend/nginx.conf
   ```

   当前 CAS 基线是 `85a8700`（2.201.2 时期）；实际适配时以失败点为准。
3. **改 wrapper**
   - 认证内部函数/签名变化 → `src/turboea_cas/boot.py` 的 `_dependency_check`、
     `login.py`、`cookies.py`、`middleware.py`；
   - 前端 nginx 变化 → `config/frontend-nginx.conf`，保留 marker 块；
   - 新配置/行为 → `config.py` + `cas.env.example` + 文档。
4. **补测试**：在 `deploy/cas/tests/` 增加回归用例，确保同样的变化下次会被
   门禁抓住。
5. **重新验证**：`./deploy/cas/tools/verify-upgrade.sh`（源码模式）必须通过。
6. **升 CAS 包版本**：`INSTALL.md` / `RELEASE-NOTES.md` 从 rN 升到 rN+1，
   更新包名并重新打包（`tools/` 下没有打包脚本时按 `INSTALL.md` 第 1 节
   的目录结构打）。

适配完成前不要合并到 `main`、不要部署。

---

## 7. 版本策略

- 生产 `.env` 固定 `TURBO_EA_TAG`，升级前先在测试环境用同一 tag 跑完本文档。
- CAS 包版本（`rN`）只跟随 `deploy/cas` 的变更；上游版本变化不需要改它。
- 每次升级保留上一版镜像和 `deploy/cas` 备份，回滚不依赖重新构建。
