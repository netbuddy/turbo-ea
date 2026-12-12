# CAS 仿真器（仅测试）

单进程、标准库实现，模拟 KIAM 的两台 CAS：

- **CAS-1**：`https://<host>:10443/sso/login?service=...`（浏览器访问，自签名证书）
- **CAS-2**：`http://<host>:27080/sso/p3/serviceValidate`（backend 访问，HTTP）
- 两个端口共享内存票据表，模拟“CAS-1 签票、CAS-2 校验”。

## 在目标机主机上运行（推荐）

目标机测试时不要用容器跑仿真器：直接在主机上运行 Python 进程，让 backend
容器按配置的 IP 访问它，最接近以后内网 KIAM 的状态。

```bash
cd ~/tool/turbo-ea-2.201.2

# 1. 生成带目标机 IP SAN 的 CAS-1 证书
SIM_CERT_EXTRA_SAN=",IP:192.168.213.11" \
  ./deploy/cas/simulator/gen-certs.sh

# 2. 主机上运行（前台）
python3 deploy/cas/simulator/cas_sim.py \
  --cas1-port 10443 \
  --cas2-port 27080 \
  --cert "$PWD/deploy/cas/simulator/certs/cert.pem" \
  --key "$PWD/deploy/cas/simulator/certs/key.pem" \
  --service-allowlist http://192.168.213.11/api/v1/auth/cas/login.html \
  --test-api --control-token test-token
```

后台运行：

```bash
nohup python3 deploy/cas/simulator/cas_sim.py \
  --cas1-port 10443 \
  --cas2-port 27080 \
  --cert "$PWD/deploy/cas/simulator/certs/cert.pem" \
  --key "$PWD/deploy/cas/simulator/certs/key.pem" \
  --service-allowlist http://192.168.213.11/api/v1/auth/cas/login.html \
  --test-api --control-token test-token \
  > ~/cas-sim.log 2>&1 &
echo $! > ~/cas-sim.pid
```

backend 的配置指向主机 IP，而不是容器名：

```bash
CAS_LOGIN_URL=https://192.168.213.11:10443/sso/login
CAS_VALIDATE_URL=http://192.168.213.11:27080/sso/p3/serviceValidate
CAS_LOGOUT_URL=https://192.168.213.11:10443/sso/logout
TURBO_EA_CAS_PUBLIC_URL=http://192.168.213.11
TURBO_EA_CAS_ALLOWED_DOMAINS=example.com
TURBO_EA_CAS_STATE_IN_SERVICE=false
```

从 backend 容器验证：

```bash
docker compose exec backend python -c \
  "import urllib.request; print(urllib.request.urlopen('http://192.168.213.11:27080/__sim__/health', timeout=5).read().decode())"
```

返回 `{"ok": true, "users": ["alice","bob","carol"]}` 即通。若不通报文，检查主机
防火墙是否允许 Docker 网段访问 27080；CAS-1 的 10443 只需对浏览器所在网段开放。

## 用容器运行（仅 CI / 隔离环境）

以下 compose 方式只用于 CI 或没有主机 Python 的隔离环境；它让 backend 用
`http://cas-sim:27080` 访问容器，不是目标机推荐方式。

```bash
./deploy/cas/simulator/gen-certs.sh
TURBOEA_NETWORK=$(docker network ls --format '{{.Name}}' | grep -E 'turbo.*ea.*default' | head -1) \
  docker compose -f deploy/cas/simulator/docker-compose.sim.yml up -d
```

仿真器默认加入 `turboea_default` 网络；如果 compose 项目名不同，用
`TURBOEA_NETWORK=<实际网络名>` 指定（`docker network ls` 查看）。
如果目标机不能拉 Docker Hub 的 `python:3.12-alpine`，加
`SIM_IMAGE=ghcr.1ms.run/vincentmakes/turbo-ea/backend:latest`（仿真器只用标准库）。

通过 IP 地址访问 CAS-1 时，生成证书要加 SAN：

```bash
SIM_CERT_EXTRA_SAN=",IP:192.168.213.11" ./deploy/cas/simulator/gen-certs.sh
```

Turbo EA 的 CAS 配置（示例）：

```bash
CAS_LOGIN_URL=https://localhost:10443/sso/login
CAS_VALIDATE_URL=http://cas-sim:27080/sso/p3/serviceValidate
TURBO_EA_CAS_PUBLIC_URL=http://localhost:8920
TURBO_EA_CAS_ALLOWED_DOMAINS=example.com
```

> `SIM_SERVICE_ALLOWLIST` 必须包含 `TURBO_EA_CAS_PUBLIC_URL` + `/api/v1/auth/cas/login.html` **完全一致**的字符串。

## 测试用户

| 用户名 | 密码 | 邮箱 |
|---|---|---|
| `alice` | `password` | `alice@example.com` |
| `bob` | `password` | `bob@example.com` |
| `carol` | `password` | `carol@example.com` |

> 仿真器仍返回 `ORG_ID` 属性，但 A1 不使用角色映射。

## 控制 API（仅 `SIM_TEST_API=1`）

```bash
curl -H 'X-Sim-Token: test-token' http://localhost:27080/__sim__/health
curl -X GET -H 'X-Sim-Token: test-token' http://localhost:27080/__sim__/reset
```

## 限制

- 不模拟指纹控件、国密、真实证书链、CAS 集群高可用；
- 只实现 JSON；不实现 XML、反向 SLO；
- TGC/ST 只在内存中，容器重启即清空；
- 仅供测试，不要暴露到生产网络。

## 测试

```bash
cd deploy/cas
python3 -m unittest tests.test_simulator -v
```
