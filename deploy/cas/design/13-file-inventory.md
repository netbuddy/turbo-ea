# 13 · 文件清单与变更边界

> 本文回答“到底要新增/挂载哪些文件，哪些东西绝对不动”。

## 1. 新增文件

| 文件 | 作用 | 是否镜像内 | 挂载 |
|---|---|---|---|
| `deploy/cas/src/cas_boot.py` | uvicorn 入口（薄）：`from turboea_cas.boot import app` | 否 | `/opt/cas:ro` |
| `deploy/cas/src/turboea_cas/` | wrapper 包，按职责拆分：config / models / reasons / urls / parsing / identity / client / cas_log / state / cookies / middleware / errors / runtime / routes / login / diagnostics / diagnostic_page / diagnostic_routes / boot | 否 | `/opt/cas:ro` |
| `deploy/cas/config/frontend-nginx.conf` | frontend nginx 配置副本；marker 检查 + 302（已 `nginx -t`） | 否 | `/etc/nginx/conf.d/default.conf:ro` |
| `deploy/cas/config/docker-compose.cas.yml` | compose override：command/env/volume；固定 `TURBO_EA_TAG` | 否 | — |
| `deploy/cas/config/cas.env.example` | 环境变量模板与注释；copy 为 `cas.env`（gitignored） | 否 | — |
| `deploy/cas/up-cas.sh` | source `cas.env` + 基础 compose + override 启动 backend/frontend | 否 | — |
| `deploy/cas/config/edge-nginx.conf` | 可选：D-EDGE-LOG 选择关闭/脱敏 `/api/v1/auth/cas/login.html` access log | 否 | edge 配置挂载（唯一 edge 例外） |
| `deploy/cas/tools/probe.py` | CAS 属性探针（从 `scripts/cas_probe.py` 移入；默认掩码输出） | 否 | — |
| `deploy/cas/src/turboea_cas/diagnostics_ui.{html,css,js}` | 实时诊断控制台静态资产；由 `diagnostic_page.py` 读入并加 nonce 内联 | 否 | `/opt/cas:ro` |
| `deploy/cas/tests/` | wrapper 单测/API/安全/仿真器 e2e（已创建 80 项） | 否 | — |
| `deploy/cas/tests/e2e_login.py` | Postgres + 仿真器的可重复登录 E2E；CI 的 `e2e` job 调用 | 否 | — |
| `deploy/cas/tests/spike/` | Phase 1 兼容性 spike（`compat_check.py`、`nginx-marker.conf`）；通过后并入 `tests/` | 否 | — |
| `deploy/cas/simulator/` | CAS-1/CAS-2 仿真器、证书生成、控制 API、compose/README | 否 | — |
| `.github/workflows/cas-tests.yml` | 独立 CAS CI：unit + Postgres/simulator E2E（不改旧 CI） | 否 | — |
| `deploy/cas/tools/diff-frontend-nginx.sh` | 升级时自动 diff frontend 配置 | 否 | — |
| `deploy/cas/README.md` | 部署说明 + 部署级 ops 页面例外说明 | 否 | — |
| `deploy/cas/architecture.svg` | 主图 | 否 | — |
| `deploy/cas/architecture.png` | 主图预览 | 否 | — |
| `deploy/cas/login-sequence.svg` / `.png` | 登录时序图与预览 | 否 | — |
| `deploy/cas/tools/architecture_gen.py` | 架构与时序图生成脚本（输出到 `deploy/cas/`） | 否 | — |
| `/app/data/logs/cas/` | CAS 日志文件（`cas.log` + 轮转），位于 backend_data 卷 | 否 | 无需额外挂载 |

## 2. compose override

```yaml
services:
  backend:
    command: ["uvicorn", "cas_boot:app", "--host", "0.0.0.0", "--port", "8000", "--log-level", "info"]
    environment:
      PYTHONPATH: /opt/cas/src
      CAS_LOGIN_URL: "https://ssl.xxx.net:10443/sso/login"
      CAS_VALIDATE_URL: "http://172.18.3.111:27080/sso/p3/serviceValidate"
      TURBO_EA_CAS_PUBLIC_URL: "https://turbo-ea.example.com"
      TURBO_EA_CAS_LOG_DIR: "/app/data/logs/cas"
      TURBO_EA_CAS_LOG_LEVEL: "INFO"
      TURBO_EA_CAS_LOG_RAW: "false"
    volumes:
      - ./deploy/cas:/opt/cas:ro
      # 日志默认写到 backend_data 卷的 /app/data/logs/cas，无需额外挂载。

  frontend:
    volumes:
      - ./deploy/cas/config/frontend-nginx.conf:/etc/nginx/conf.d/default.conf:ro
```

启动：

```bash
docker compose -f docker-compose.yml -f deploy/cas/config/docker-compose.cas.yml up -d
```

## 3. 官方镜像与旧文件

| 对象 | 是否修改 | 说明 |
|---|---|---|
| `ghcr.io/…/backend` 镜像内容 | ❌ | 只改 command/mount/env |
| `ghcr.io/…/frontend` 镜像内容 | ❌ | 只挂载配置副本 |
| `ghcr.io/…/nginx`（edge） | ⚠️ | 默认不动；D-EDGE-LOG 选择关闭/脱敏 CAS access log 时，只新增一个配置挂载 |
| `ghcr.io/…/db` | ❌ | 不动 |
| `docker-compose.yml` | ❌ | 用 override |
| `frontend/nginx.conf`（仓库） | ❌ | 复制一份到 `deploy/cas/config/` |
| Turbo EA 源码 | ❌ | 不动 |
| 数据库 schema | ❌ | 最小版无迁移 |

## 4. 文件与主图对应

| 主图元素 | 文件/位置 |
|---|---|
| `cas_boot.py（新增）` | `deploy/cas/src/cas_boot.py` |
| `turboea_cas/`（新增） | `deploy/cas/src/turboea_cas/` |
| `frontend-nginx.conf` | `deploy/cas/config/frontend-nginx.conf` |
| `docker-compose.cas.yml` | `deploy/cas/config/docker-compose.cas.yml` |
| `/opt/cas` 挂载 | compose override `volumes`（`PYTHONPATH=/opt/cas/src`） |
| `Δ command: cas_boot:app` | compose override `command` |
| `Δ env: TURBO_EA_CAS_*` | compose override `environment` |
| `cas.log` / 轮转文件 | `/app/data/logs/cas/`（backend_data 卷） |
| 诊断摘要 | `GET /api/v1/auth/cas/diagnostics` |
| 诊断日志/轨迹 | `GET /api/v1/auth/cas/diagnostics/logs`、`/trace/{trace_id}` |
| `Δ cookie marker` | `src/turboea_cas/cookies.py` 对 `_set_auth_cookie` 的包装 |
| `Δ /api/v1/auth/sso/config` | `src/turboea_cas/middleware.py` 的响应改写（不是追加路由） |
| `Δ route /api/v1/auth/cas/login.html` | `src/turboea_cas/boot.py` 注册 |

## 5. 运行面（最小版）

```text
浏览器
  ├─ GET /inventory
  ├─ GET /api/v1/auth/cas/login.html
  ├─ GET /auth/me
  └─ GET /api/v1/cards …
```

```text
backend wrapper
  ├─ GET /api/v1/auth/cas/login.html（两个分支）
  ├─ CAS-2 serviceValidate
  ├─ 按邮箱匹配本地用户
  ├─ _issue_session
  └─ audit_log
```

## 6. 二期可能新增

| 文件/对象 | 作用 |
|---|---|
| `cas_sessions` 表 + Alembic 迁移 | 反向 SLO 撤销（**源码改动阶段**，见 D-SLO；不是 `deploy/cas/` 内可完成） |
| `POST /api/v1/auth/cas/logout` | CAS 登出通知接收 |
| JWT `cas_sid` claim | 会话绑定 |
| `get_current_user` 条件检查 | 撤销生效 |
| workspace transfer 排除 | 会话状态不传输 |

## 7. 变更审批清单

- [ ] 新增文件仅位于 `deploy/cas/`（D-EDGE-LOG 的 edge 配置挂载是唯一例外）；
- [ ] 官方 compose 未改；
- [ ] 官方镜像未重建；
- [ ] frontend 配置 diff 已审查（自动 diff 脚本）；
- [ ] wrapper 代码已安全审查；
- [ ] `deploy/cas/tests/` 已接入 CI；
- [ ] 回滚步骤已验证（A1 下用户本来就是本地账号；确认本地管理员可登录）；
- [ ] 升级演练已通过。
