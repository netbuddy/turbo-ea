# 10 · 部署与运维

> 本文假设你已经拿到 CAS 的登录/校验地址、service 登记结果，以及探针确认的属性名。

## 1. 前置条件

- [ ] CAS-1 登录地址可被用户浏览器访问（HTTPS）；
- [ ] CAS-2 校验地址可被 backend 容器访问；
- [ ] 派生 service URL（`TURBO_EA_CAS_PUBLIC_URL` + 固定路径）已在 CAS 登记/白名单；
- [ ] CAS-1 与 CAS-2 共享票据登记表/用户数据；
- [ ] Turbo EA 对外地址确定（HTTPS 推荐）；
- [ ] 自助注册已关闭（`registrationEnabled=false`），且已有用户时 `POST /api/v1/auth/register` 返回 403；
- [ ] 第一个本地管理员已创建，并关闭自助注册；
- [ ] 本地 break-glass 管理员已创建并演练 CAS 故障登录；
- [ ] 所有用户的本地邮箱与 CAS EMAIL 一致；
- [ ] 探针确认属性名、EMAIL、JSON；
- [ ] CAS-2 的 CA 证书（如私有 CA）已挂载进 backend；
- [ ] edge 对 `/api/v1/auth/cas/login.html` 的 access log 已关闭/脱敏（决策 D-EDGE-LOG）。

## 2. 目录

```text
deploy/cas/
  src/
    cas_boot.py            # uvicorn 入口
    turboea_cas/           # wrapper 包（按模块拆分）
  config/
    frontend-nginx.conf
    docker-compose.cas.yml
    env.example
  tools/
    probe.py
    architecture_gen.py
  tests/
  README.md
  design/
  architecture.svg
```

## 3. compose override

```yaml
services:
  backend:
    # No `image:` here: the override inherits the base compose image.
    command: ["uvicorn", "cas_boot:app", "--host", "0.0.0.0", "--port", "8000", "--log-level", "info"]
    environment:
      PYTHONPATH: /opt/cas/src
      TURBO_EA_CAS_ENABLED: "true"
      CAS_LOGIN_URL: "https://ssl.xxx.net:10443/sso/login"
      CAS_VALIDATE_URL: "http://172.18.3.111:27080/sso/p3/serviceValidate"
      TURBO_EA_CAS_PUBLIC_URL: "https://turbo-ea.example.com"
      TURBO_EA_CAS_EMAIL_ATTRIBUTE: "EMAIL"
      TURBO_EA_CAS_LOGIN_ATTRIBUTE: "LOGON_ACCOUNT"
      TURBO_EA_CAS_NAME_ATTRIBUTE: "USER_NAME"
      TURBO_EA_CAS_ALLOWED_DOMAINS: "corp.local"
      CAS_LOGOUT_URL: "https://ssl.xxx.net:10443/sso/logout"
      TURBO_EA_CAS_LOG_DIR: "/app/data/logs/cas"
      TURBO_EA_CAS_LOG_LEVEL: "INFO"
      TURBO_EA_CAS_LOG_RAW: "false"
      TURBO_EA_CAS_STATE_TTL: "600"
      TURBO_EA_CAS_STATE_IN_SERVICE: "true"
      TURBO_EA_CAS_RATE_LIMIT: "20"
      # TURBO_EA_CAS_CA_BUNDLE: /opt/cas/ca/corp-ca.pem
    volumes:
      - ./deploy/cas:/opt/cas:ro
      # 日志默认写到 backend_data 卷的 /app/data/logs/cas。
      # - ./deploy/cas/ca:/opt/cas/ca:ro
      # - ./deploy/cas/config/edge-nginx.conf:/etc/nginx/conf.d/default.conf:ro  # 仅当 D-EDGE-LOG 选择关闭日志

  frontend:
    volumes:
      - ./deploy/cas/config/frontend-nginx.conf:/etc/nginx/conf.d/default.conf:ro
```

启动：

```bash
docker compose -f docker-compose.yml -f deploy/cas/config/docker-compose.cas.yml up -d
```

> 官方 `docker-compose.yml` 不改；升级仍用 `docker compose pull`。

## 4. 环境变量

> `CAS_LOGIN_URL` / `CAS_VALIDATE_URL` 是 **CAS 服务器**地址；`TURBO_EA_CAS_PUBLIC_URL` 是 Turbo EA 对外 origin，service URL（CAS 回调入口）由它 + 固定路径派生，不要混。

| 变量 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `CAS_LOGIN_URL` | 是 | — | CAS-1 登录地址 |
| `CAS_VALIDATE_URL` | 是 | — | CAS-2 校验地址 |
| `TURBO_EA_CAS_PUBLIC_URL` | 是 | — | Turbo EA 对外 origin（`scheme://host[:port]`，不能带路径）；service URL 固定派生为 origin + `/api/v1/auth/cas/login.html`，不是 CAS 服务器地址 |
| `TURBO_EA_CAS_EMAIL_ATTRIBUTE` | 否 | `EMAIL` | 邮箱属性名 |
| `TURBO_EA_CAS_LOGIN_ATTRIBUTE` | 否 | `LOGON_ACCOUNT` | 登录账号 |
| `TURBO_EA_CAS_NAME_ATTRIBUTE` | 否 | `USER_NAME` | 显示名 |
| `TURBO_EA_CAS_ALLOWED_DOMAINS` | 是 | — | 逗号分隔域名；空列表视为配置错误 |
| `CAS_LOGOUT_URL` | 否 | — | CAS `/sso/logout` |
| `TURBO_EA_CAS_TIMEOUT` | 否 | `10` | HTTP 超时秒 |
| `TURBO_EA_CAS_CA_BUNDLE` | 否 | — | 私有 CA 证书路径 |
| `TURBO_EA_CAS_LOG_DIR` | 否 | `/app/data/logs/cas` | CAS 日志文件目录 |
| `TURBO_EA_CAS_LOG_LEVEL` | 否 | `INFO` | 日志级别 |
| `TURBO_EA_CAS_LOG_RAW` | 否 | `false` | 调试开关：把原始 ticket / CAS-2 响应写入日志；日志因此是敏感数据 |
| `TURBO_EA_CAS_DIAG_TOKEN` | 否 | — | 诊断端点的 `X-CAS-Diag-Token`；为空时只允许 `admin.events` |
| `TURBO_EA_CAS_ENABLED` | 否 | `true` | kill switch；`false` 只禁用 CAS，保留本地登录 |
| `TURBO_EA_CAS_STATE_TTL` | 否 | `600` | `cas_state` 有效期（秒） |
| `TURBO_EA_CAS_STATE_IN_SERVICE` | 否 | `true` | `true` 时 service URL 带 `?state=`；CAS 要求精确 service 时设 `false` |
| `TURBO_EA_CAS_RATE_LIMIT` | 否 | `20` | 每 IP 每分钟回调次数 |

> CAS-2 固定使用 `format=json`，不提供格式开关。A1 已移除角色映射/bootstrap；Phase 7 的诊断变量在对应阶段加入。

## 5. 上线步骤

1. **探针**：用 `deploy/cas/tools/probe.py`（已从 `scripts/` 移入，默认掩码输出）确认属性、EMAIL、JSON；
2. **登记 service**：把 `TURBO_EA_CAS_PUBLIC_URL` + `/api/v1/auth/cas/login.html` 给 CAS 管理员；
3. **关闭注册 + 建本地管理员**：`registrationEnabled=false`；创建本地 break-glass 管理员并演练；
4. **准备配置**：管理员建号时选择角色；CAS 不再做角色映射；
5. **测试环境**：部署 override，跑验收用例；
6. **回归**：本地密码、OIDC、代理登录、门户、嵌入图；
7. **生产**：低峰期部署；观察日志/审计；
8. **迁移**：按 runbook 处理本地账号 409；
9. **验收**：CAS 5 条用例（用例 4 按是否二期）。

### 5.1 日志目录权限

默认日志写在现有 `backend_data:/app/data` 卷的 `logs/cas/` 下，无需额外挂载。只有确实需要宿主机 bind mount（`./deploy/cas/logs:/app/data/logs/cas`）时，目录才必须先由 root 创建并交给容器用户：

```bash
mkdir -p deploy/cas/logs
sudo chown -R 1000:1000 deploy/cas/logs   # 以镜像的 APP_UID/APP_GID 为准
```

默认的 backend_data 卷避免了宿主机权限和 `git` 误提交；需要直接看文件时用 `docker compose exec backend` 或 `docker cp`。如果选择 bind mount，`deploy/cas/logs/` 必须加入 `.gitignore`（保留 `.gitkeep` 时用 `!logs/.gitkeep` 例外）。

## 6. 回滚

```bash
docker compose -f docker-compose.yml up -d
```

- 官方镜像、数据库、旧文件都没改；
- 不需要数据库结构回滚（最小版无新表）；
- A1 下所有用户本来就是本地账号，回滚不会产生“CAS 用户没有密码”的问题；
- 回滚后确认本地 break-glass 管理员仍可登录；本地密码路径本来就保留。

## 7. 升级

1. 固定 `TURBO_EA_TAG`（不要 `latest`）；
2. `docker compose pull`；
3. wrapper 启动自检：依赖函数缺失/配置非法 → `ERROR` 日志并禁用 CAS，保留本地登录与诊断（不让 backend 整体启动失败）；
4. **自动 diff** 新 frontend 镜像的 `default.conf` 与 `config/frontend-nginx.conf`（`deploy/cas/tools/diff-frontend-nginx.sh`），不要只靠人工；
5. 跑 mock CAS + 真实 CAS 冒烟（登录、登出、409、停用、`/api/v1/auth/sso/config`、诊断页）；
6. 观察审计/错误日志；
7. 失败触发回滚，不要在生产上现场改 wrapper。

## 8. 排障

> 结构化日志、trace_id、原因码、错误页参考号和完整排障矩阵见 [`15-cas-logging-and-diagnostics.md`](15-cas-logging-and-diagnostics.md)。

| 现象 | 可能原因 | 处理 |
|---|---|---|
| 302 循环 | marker 没设 / CAS 无 TGC / CAS 登录失败 | 查 `_set_auth_cookie` 补丁、CAS 登录页、cookie 域/path |
| CAS 报 service 未授权 | 派生 service URL 未登记/不一致 | 找 CAS 管理员登记；核对登录/校验字符串 |
| `INVALID_TICKET` | ST 过期/用过/service 不一致/CAS-1 与 CAS-2 不共享票据 | 重新登录；核对 service；找厂商确认票据共享 |
| 登录后仍 401 | JWT cookie 未设置/`Secure` 问题/域不同 | 查浏览器 cookie、HTTPS、`X-Forwarded-Proto` |
| 无 EMAIL 报错 | CAS 未下发 EMAIL | 配置 fallback domain 或让 CAS 补属性 |
| 409 local account | 同 email 本地账号 | 管理员把账号改 `auth_provider="sso"` |
| CAS-2 不可达 | 网络/防火墙/CA | 从 backend 容器 curl；检查 `TURBO_EA_CAS_CA_BUNDLE` |
| `/inventory` 不跳转 | marker 存在 / nginx 配置未挂载 | 清 cookie；`nginx -t`；检查挂载路径 |
| 公开门户被跳 CAS | `/portal/` 未豁免 | 修 nginx location |

## 9. 监控

- **CAS 日志文件**：`/app/data/logs/cas/cas.log`（backend_data 卷；用 `docker compose exec backend` 查看）；按天轮转、保留 30 天；
- **诊断页面**：管理员打开 `https://<host>/api/v1/auth/cas/diagnostics`，按参考号/时间/用户/原因检索；
- **诊断端点**：`/api/v1/auth/cas/diagnostics/logs`、`/logs/{trace_id}`、`/summary`、`/check`；
- **审计**：成功/失败/登出；
- **指标**：CAS 回调 5xx、`INVALID_TICKET` 数量、登录耗时；
- **frontend**：302 比例、marker cookie 缺失；
- **CAS 侧**：ST 签发/校验失败率。

## 10. 安全运维

- wrapper 目录只读挂载；
- 默认不在日志打印 ticket；排障时显式设 `TURBO_EA_CAS_LOG_RAW=true`，日志按秘密保护，结束后改回 `false`；
- `TURBO_EA_CAS_PUBLIC_URL`/地址变更走变更流程；
- 升级后重跑安全冒烟（伪造 ticket、开放重定向、marker 伪造）。
