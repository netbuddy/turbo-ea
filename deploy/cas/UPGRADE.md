# Turbo EA 升级后的 CAS 验证

> **适用**：`deploy/cas` 的 KIAM CAS wrapper。r5 起回调路径固定为
> `/api/v1/auth/cas/login.html`，service URL 由 `TURBO_EA_CAS_PUBLIC_URL`
> （回退 `TURBO_EA_PUBLIC_URL`）+ 该固定路径派生。
>
> **目的**：上游 Turbo EA 升级后，用一套可重复的机制确认 CAS 仍能正常工作；
> 不兼容时安全降级，不让 CAS 拖垮本地登录。

---

## 0. 原则

- CAS 是**部署侧增量**：官方源码零修改，只新增 `deploy/cas/` 和一个
  workflow。升级时正常合并上游即可。
- 验证分四层，从便宜到贵：

  | 层 | 机制 | 失败意味着 |
  |---|---|---|
  | 静态兼容 | `tests/spike/compat_check.py` | wrapper 依赖的官方内部接口变了 |
  | 单元/API | 76 项 unittest | 路由/state/cookie/登录/诊断逻辑回归 |
  | 启动自检 | `cas.config.loaded` + `/api/health` | 配置或依赖不满足 |
  | 功能冒烟 | CI E2E + INSTALL 第 7 节手工验收 | 真实登录/登出链路有问题 |

- **fail-closed**：启动自检失败时 wrapper 记 `cas.boot.dependencies_missing`
  或 `cas.config.invalid`，CAS 路由返回 503，本地 `/login` 保持可用。

---

## 1. 升级流程

```bash
# origin  = 你的仓库（netbuddy/turbo-ea）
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

## 2. 一键验证

```bash
./deploy/cas/tools/verify-upgrade.sh ghcr.io/vincentmakes/turbo-ea/backend:<新TAG>
```

脚本依次执行：

1. 在新版本官方 backend 镜像内跑 `tests/spike/compat_check.py`；
2. 在镜像内跑完整的 76 项单元/API 套件（无需环境变量）；
3. 检查前端 nginx 副本仍包含 marker 重定向、配置里没有旧变量
   `TURBO_EA_CAS_SERVICE_URL`，并打印与官方 `frontend/nginx.conf` 的差异
   供人工合并。

脚本退出码非 0 时，不要继续上线。

---

## 3. 四层机制详解

### 3.1 静态兼容（compat_check.py）

```bash
docker run --rm -v "$PWD/deploy/cas:/opt/cas:ro" \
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

输出是 JSON 数组，最后一项 `ok:false` 就是失败点。

**失败含义**：官方认证内部接口变了。CAS 会在启动时自动禁用（本地登录保留）；
需要适配 `deploy/cas/src/turboea_cas/`，补测试，并把 CAS 包版本升到下一个
`rN`。

### 3.2 单元/API 套件

```bash
docker run --rm -v "$PWD/deploy/cas:/opt/cas:ro" \
  ghcr.io/vincentmakes/turbo-ea/backend:<TAG> \
  python -m unittest discover -s /opt/cas/tests -t /opt/cas
```

预期：

```text
Ran 76 tests
OK
```

覆盖：配置派生/校验、固定回调路径、state/限流、Cookie、CAS-1/CAS-2 解析、
本地账号匹配/无账号/停用/过期、错误页转义、诊断端点/页面、prefetch 忽略、
重复 start 复用、前端 nginx 配置。CI 的 `CAS Tests` unit job 跑的是同一条
命令（不带环境变量）。

### 3.3 启动自检

部署后先看 backend 日志：

```bash
docker exec turboea-backend-1 grep 'cas.config.loaded' /app/data/logs/cas/cas.log | tail -1
```

必须满足：

```json
{
  "event": "cas.config.loaded",
  "available": true,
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
```

- `available:false`：先看 `errors`；常见是 `TURBO_EA_CAS_PUBLIC_URL` 带了路径，
  或只设置了旧的 `TURBO_EA_CAS_SERVICE_URL`。
- `missing_dependencies` 非空：按 3.1 处理。

### 3.4 功能冒烟 / E2E

**自动**：CI 的 `CAS Tests` e2e job 会启动 Postgres + CAS 仿真器 + wrapper，
验证正常登录、未知用户不建号、审计写入。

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
| `unit` | 官方 backend 镜像内 76 项 | push `main`、PR、手动 |
| `e2e` | Postgres + 仿真器真实登录 | 同上 |

- push/PR 的路径过滤是 `deploy/cas/**` 和 workflow 本身。上游升级如果没改
  这些路径，**不会自动触发**；升级后到 Actions → CAS Tests →
  Run workflow 手动跑一次。
- workflow 拉 `ghcr.io/vincentmakes/turbo-ea/backend:latest`，所以上游发布
  新版本后，手动跑一次就是最早的兼容性预警。
- 生产部署仍应在 `.env` 固定 `TURBO_EA_TAG`，不要跟 `latest`。

---

## 5. 每次升级的检查表

复制下表逐项打勾：

- [ ] `git merge upstream/main` 完成，`deploy/cas` 无冲突
- [ ] `diff frontend/nginx.conf deploy/cas/config/frontend-nginx.conf` 已合并
- [ ] `tests/spike/compat_check.py` 全部 `ok:true`
- [ ] 76 项 unittest `OK`
- [ ] 新镜像已 `docker pull`，旧镜像/旧 tag 仍保留可回滚
- [ ] 启动日志 `cas.config.loaded`：`available:true`、`service_url` 正确、
      `errors:[]`
- [ ] `/api/health` 200，本地 `/login` 管理员可登录
- [ ] CAS 正常用户可进入；未知用户回 `/login` 不建号
- [ ] 停用/过期用户被拒绝
- [ ] 登出写 `cas.logout` 且浏览器跳 KIAM
- [ ] 诊断页管理员/token 可打开，能看到新 trace
- [ ] kill switch 演练：`TURBO_EA_CAS_ENABLED=false` 后 CAS 503、本地登录可用
- [ ] 记录本次使用的 `TURBO_EA_TAG` 和 CAS 包版本（rN）

---

## 6. 失败处置

| 失败 | 先看 | 处理 |
|---|---|---|
| `compat_check.py` 有 `ok:false` | JSON 里的 `check`/`error` | 官方内部接口变了；改 `src/turboea_cas/`，补测试，升 `rN` |
| `available:false` | `cas.config.loaded.errors` | 修 `cas.env`（origin 不能带路径；不能只留旧变量） |
| `missing_dependencies` 非空 | `cas.boot.dependencies_missing` | 同 compat_check；CAS 已自动禁用，本地登录不受影响 |
| 登录 404 | 回调路径 | 只能是 `/api/v1/auth/cas/login.html`；KIAM 登记值必须一致 |
| `state.invalid` | `cas.state.invalid` | 确认 `TURBO_EA_CAS_STATE_IN_SERVICE=false`；确认 Cookie 可用 |
| `invalid_ticket` | `cas.validate.failed` + `cas_code` | 核对 service、ticket TTL、NTP、CAS-1/CAS-2 共享 |
| 前端一直跳 CAS | marker / cookie | 查 `/login`、Cookie、frontend nginx 副本 |
| 登出没跳 KIAM | `proxy_logout_url` | 查 `CAS_LOGOUT_URL` 与 `/api/v1/auth/sso/config` |

回滚：

```bash
# 只关 CAS，保留本地登录
# cas.env: TURBO_EA_CAS_ENABLED=false
docker compose -f docker-compose.yml -f deploy/cas/config/docker-compose.cas.yml \
  up -d --force-recreate backend

# 完全回到官方 compose
docker compose -f docker-compose.yml up -d --force-recreate backend frontend
```

---

## 7. 版本策略

- 生产 `.env` 固定 `TURBO_EA_TAG`，升级前先在测试环境用同一 tag 跑完本文档。
- CAS 包版本（`rN`）只跟随 `deploy/cas` 的变更；上游版本变化不需要改它。
- 每次升级保留上一版镜像和 `deploy/cas` 备份，回滚不依赖重新构建。
