# 端到端验证手册（现网 2.201.2 + CAS 仿真器）

> 目标机器：`public@192.168.213.11`
> 项目目录：`~/tool/turbo-ea-2.201.2`
> 现网镜像：`ghcr.1ms.run/vincentmakes/turbo-ea/*:latest`，实际版本 **2.201.2**
> 对外入口：**HTTP 80**（`TURBO_EA_TLS_ENABLED=false`）
> 网络：`turboea_default`

> 本手册只描述测试机；生产部署时把 `TEST_IP` 换成生产固定 IP（或稳定 DNS 名），
> 只改 `deploy/cas/config/cas.env`，不改 compose/代码。

```bash
export TEST_IP=192.168.213.11
export REGISTRY=ghcr.1ms.run
export NETWORK=turboea_default
export SERVICE_URL="http://${TEST_IP}/api/v1/auth/cas/login.html"
```

## 0. 仿真器是什么

`deploy/cas/simulator/cas_sim.py` 是 Python 3.12 单文件程序，不是编译二进制：

```bash
python3 deploy/cas/simulator/cas_sim.py --help
# 或
./deploy/cas/simulator/cas_sim.py --help
```

一个进程里启动：

- CAS-1：`https://<host>:10443/sso/login`（浏览器，自签名证书）；
- CAS-2：`http://<host>:27080/sso/p3/serviceValidate`（backend）；
- 共享内存票据表，模拟两台 CAS。

Docker 里使用 `python:3.12-alpine`，无 pip 依赖。

---

## 1. 复制 `deploy/cas` 到目标机

开发机仓库根目录：

```bash
ssh public@192.168.213.11 'mkdir -p ~/tool/turbo-ea-2.201.2/deploy'
rsync -av deploy/cas public@192.168.213.11:~/tool/turbo-ea-2.201.2/deploy/
```

目标机：

```bash
ssh public@192.168.213.11
cd ~/tool/turbo-ea-2.201.2
ls deploy/cas/src/turboea_cas/
```

---

## 2. 兼容性检查（必须先做）

```bash
cd ~/tool/turbo-ea-2.201.2

cat VERSION
docker compose ps
grep -E '^(TURBO_EA_TAG|HOST_PORT)=' .env

# 用现网镜像源，不要用 ghcr.io
docker run --rm \
  -v "$PWD/deploy/cas:/opt/cas:ro" \
  ${REGISTRY}/vincentmakes/turbo-ea/backend:latest \
  python /opt/cas/tests/spike/compat_check.py

docker run --rm \
  -v "$PWD/deploy/cas:/opt/cas:ro" \
  ${REGISTRY}/vincentmakes/turbo-ea/backend:latest \
  python -m unittest discover -s /opt/cas/tests -t /opt/cas -v
```

在 2.201.2 上的预期结果：

- 兼容性 spike **5/5 通过**；
- 76 项测试 **全部通过**；A1 不再依赖 `_resolve_mapped_role` / `_apply_directory_role`。

### frontend nginx 配置对比

```bash
docker run --rm --entrypoint cat \
  ${REGISTRY}/vincentmakes/turbo-ea/frontend:latest \
  /etc/nginx/conf.d/default.conf > /tmp/frontend-current.conf

diff -u /tmp/frontend-current.conf deploy/cas/config/frontend-nginx.conf
```

2.201.2 的配置只比我们的副本少 `large_client_header_buffers 4 16k`，其余差异是 marker/豁免段。合并后：

```bash
docker run --rm \
  -v "$PWD/deploy/cas/config/frontend-nginx.conf:/etc/nginx/conf.d/default.conf:ro" \
  ${REGISTRY}/vincentmakes/turbo-ea/frontend:latest nginx -t
```

---

## 3. 备份

```bash
cd ~/tool/turbo-ea-2.201.2
mkdir -p ~/cas-backup

docker compose exec -T db sh -c \
  'pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB"' \
  > ~/cas-backup/turboea-before-cas-$(date +%F-%H%M).sql

docker compose ps > ~/cas-backup/compose-ps.txt
docker compose config > ~/cas-backup/compose-config.txt
```

---

## 4. 配置 `cas.env`

```bash
cd ~/tool/turbo-ea-2.201.2
cp deploy/cas/config/cas.env.example deploy/cas/config/cas.env
vi deploy/cas/config/cas.env
```

测试机内容：

```bash
# 主机运行仿真器时用目标机 IP；容器方式才用 cas-sim。
CAS_LOGIN_URL=https://192.168.213.11:10443/sso/login
CAS_VALIDATE_URL=http://192.168.213.11:27080/sso/p3/serviceValidate
CAS_LOGOUT_URL=https://192.168.213.11:10443/sso/logout

TURBO_EA_CAS_PUBLIC_URL=http://192.168.213.11
TURBO_EA_CAS_STATE_IN_SERVICE=false
TURBO_EA_CAS_ALLOWED_DOMAINS=example.com

TURBO_EA_CAS_LOG_DIR=/app/data/logs/cas
TURBO_EA_CAS_LOG_LEVEL=INFO
```

生产部署时只改：

```bash
TURBO_EA_CAS_PUBLIC_URL=http://<生产固定IP>
CAS_LOGIN_URL=https://<CAS1_HOST>:10443/sso/login
CAS_VALIDATE_URL=http://<CAS2_HOST>:27080/sso/p3/serviceValidate
```

不要在 compose/代码里写死测试机 IP。

> KIAM 登记值 = `TURBO_EA_CAS_PUBLIC_URL` + `/api/v1/auth/cas/login.html`，必须与仿真器 `SIM_SERVICE_ALLOWLIST` 完全一致（`SERVICE_URL` 已按该规则设置）。
> `TURBO_EA_TAG` 沿用项目 `.env`（现网 `latest`，镜像实际 2.201.2）；只有确认 registry 存在对应 tag 时才在 `cas.env` 里固定。

---

## 5. 启动仿真器

> 目标机测试推荐**在主机上直接运行 Python 进程**，并让 backend 用
> `http://192.168.213.11:27080` 访问；这样与以后内网 KIAM 的访问方式一致。
> 具体命令见 [`README.md`](README.md) 的“在目标机主机上运行”。下面 compose
> 方式仅用于 CI/隔离环境。

```bash
cd ~/tool/turbo-ea-2.201.2

SIM_CERT_EXTRA_SAN=",IP:192.168.213.11" \
  ./deploy/cas/simulator/gen-certs.sh

TURBOEA_NETWORK="${NETWORK}" \
SIM_SERVICE_ALLOWLIST="${SERVICE_URL}" \
  docker compose -f deploy/cas/simulator/docker-compose.sim.yml up -d

docker compose -f deploy/cas/simulator/docker-compose.sim.yml ps
```

检查：

```bash
curl -k -I "https://127.0.0.1:10443/sso/login?service=${SERVICE_URL}"
curl -s http://127.0.0.1:27080/__sim__/health
```

期望 CAS-1 返回 200 登录页；CAS-2 返回 `{"ok": true, "users": [...]}`。

---

## 6. 启用 wrapper

```bash
cd ~/tool/turbo-ea-2.201.2
./deploy/cas/up-cas.sh
```

这个脚本做的事：

```bash
set -a
. deploy/cas/config/cas.env
set +a
docker compose -f docker-compose.yml \
  -f deploy/cas/config/docker-compose.cas.yml up -d backend frontend
```

**官方 `docker-compose.yml` 不改**。override 只写增量：

- backend：`command` 改成 `cas_boot:app`，加 `PYTHONPATH`/CAS 环境变量，加 `./deploy/cas:/opt/cas:ro`；
- frontend：加 nginx 配置挂载；
- db/edge 不出现、不重建；
- 镜像不 build，backend/frontend 用同一个镜像各重启一次。

等待健康：

```bash
curl -i "http://127.0.0.1/api/health"
docker compose logs --tail=100 backend | grep -E 'cas\.|Application startup|ERROR'
```

期望：

```json
{"event":"cas.config.loaded","available":true,"account_model":"local",...,"errors":[]}
```

`account_model:local` 表示 CAS 只匹配本地账号；`available:true` 表示 CAS 登录可用。

检查入口：

```bash
curl -i "http://127.0.0.1/api/v1/auth/cas/login.html?next=/inventory"
```

期望 302，Location 指向 `https://192.168.213.11:10443/sso/login?service=...`。

---

## 7. 浏览器 E2E

在能访问 `192.168.213.11` 的浏览器打开：

```text
http://192.168.213.11/inventory
```

预期：

0. 先在 Turbo EA 本地创建 `alice@example.com`（首个管理员可用 `/login` 的
   Register；之后由管理员在 Users 页面创建）；
1. frontend nginx 无 marker → 302 `/api/v1/auth/cas/login.html?next=/inventory`；
2. backend 302 到 CAS-1 登录页（自签名证书，接受警告）；
3. 用 `alice / password` 登录；
4. CAS-1 设 TGC，302 回 `http://192.168.213.11/api/v1/auth/cas/login.html?ticket=ST-...`；
5. backend 调 CAS-2 校验，按邮箱匹配本地用户，写 `audit_log`、发 JWT+marker，302 `/inventory`；
6. SPA 加载，`/api/v1/auth/me` 200，右上角 Alice，角色为管理员建号时指定的角色。

DevTools → Application → Cookies：

- `access_token`：httpOnly，Path `/api`；
- `turboea_signed_in`：Path `/`；
- CAS 域：`TGC`。

退出：

- backend 清 JWT+marker；
- 前端读 `/api/v1/auth/sso/config` 的 `proxy_logout_url`，跳 CAS `/sso/logout`；
- 仿真器清 TGC；
- 再打开 `/inventory` → 重新登录。

### API 级 E2E（目标机上）

```bash
cd ~/tool/turbo-ea-2.201.2

CAS_E2E_BACKEND="127.0.0.1:80" \
CAS_E2E_CAS1="127.0.0.1:10443" \
CAS_E2E_CAS1_TLS=1 \
CAS_E2E_SERVICE="http://192.168.213.11/api/v1/auth/cas/login.html" \
  python3 deploy/cas/tests/e2e_login.py
```

期望：

```text
E2E OK: CAS-1 -> CAS-2 -> users/audit_log -> JWT
```

---

## 8. 日志与数据库

### wrapper 日志

```bash
cd ~/tool/turbo-ea-2.201.2

docker compose logs -f --since=20m backend | grep -E 'turboea\.cas|cas\.'

docker compose exec backend tail -f /app/data/logs/cas/cas.log

docker compose exec -T backend sh -c \
  "grep 'C-xxxxxxxx' /app/data/logs/cas/cas.log*"
```

有 `jq` 时：

```bash
docker compose exec -T backend cat /app/data/logs/cas/cas.log \
  | jq -c 'select(.event|startswith("cas."))'
```

关键事件：

| 事件 | 含义 |
|---|---|
| `cas.config.loaded` | 启动配置；看 `available` / `account_model` |
| `cas.start` / `cas.redirect` | 生成 state，跳 CAS-1 |
| `cas.callback` | 带 ticket 回来 |
| `cas.validate.ok` / `cas.validate.failed` | CAS-2 校验结果 |
| `cas.account.missing` | CAS 邮箱没有对应本地账号（→ `/login`） |
| `cas.account.matched` | 按邮箱匹配到本地账号 |
| `cas.account.blocked` | 本地用户停用/到期 |
| `cas.session.issued` | JWT+marker 已发 |

### 用户与审计

```bash
docker compose exec -T db sh -c '
psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
  -c "select email, display_name, role, auth_provider, last_login from users order by email;"
'

docker compose exec -T db sh -c '
psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
  -c "select action, outcome, subject_email, details from audit_log order by created_at desc limit 10;"
'
```

期望：

```text
alice@example.com | Alice | admin | local | <时间>
```

审计：`auth.sso.succeeded`，`context.account=local`、`provider=cas`、`trace_id`；未知用户写 `auth.sso.failed` reason=`no_account`。

### 仿真器日志

```bash
docker compose -f deploy/cas/simulator/docker-compose.sim.yml logs -f cas-sim
```

### ST 是否进了 edge 日志

```bash
docker compose logs nginx | grep -i 'ticket=' | tail
```

如果出现 `ST-...`，说明 F8（edge 日志脱敏）还没做；测试阶段可接受，**生产前必须处理**。

---

## 9. 回滚

```bash
cd ~/tool/turbo-ea-2.201.2

docker compose -f deploy/cas/simulator/docker-compose.sim.yml down

docker compose -f docker-compose.yml up -d backend frontend
```

- 官方镜像、数据库、db/edge 不动；
- backend/frontend 用原 command/无挂载重启；
- A1 下用户本来就是本地账号，回滚后本地密码仍可用；保留 break-glass 管理员；
- 需要恢复数据时用第 3 步的 `pg_dump`。

---

## 10. 验收清单

- [ ] `compat_check.py` 5/5；2.201.2 测试 40 项全部通过
- [ ] frontend nginx 配置 diff 已合并，`nginx -t` 通过
- [ ] `cas.config.loaded` 为 `available:true`，`account_model:local`
- [ ] 浏览器首次登录成功，`/api/v1/auth/me` 200
- [ ] `users` 行仍为管理员预建的 `local` 账号，`sso_subject_id` 为 NULL
- [ ] `audit_log` 有 `auth.sso.succeeded`，context `account=local`
- [ ] 未知 CAS 用户 → `/login`，`users` 不增加
- [ ] 二次登录不重复建用户
- [ ] 退出后 CAS TGC 清空，再访问重新登录
- [ ] `cas.log` 无原始 `ST-`，只有 `ticket_hash`
- [ ] 回滚后本地 `/login` 可用
