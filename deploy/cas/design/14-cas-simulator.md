# 14 · CAS 仿真器设计（CAS-1 / CAS-2）

> 目标：在**没有真实 KIAM** 的环境里，跑通 Turbo EA CAS 登录的端到端验收测试。
> 仿真器模拟两台 CAS 服务器：**CAS-1 在 10443（HTTPS）签发票据，CAS-2 在 27080（HTTP）校验票据/返回用户信息**。
> **仅用于测试环境，绝不部署到生产。**

## 1. 为什么要仿真器

真实 CAS 依赖：

- 指纹认证控件/客户端；
- KIAM 用户目录；
- CAS-1/CAS-2 两台服务器与共享票据库；
- service 白名单；
- 可能还有网络/域名/证书限制。

这些在 CI 或开发机上不可用。仿真器只模拟**协议行为**：

- CAS-1：登录页、TGC、签发 ST、`/sso/logout`；
- CAS-2：`serviceValidate`、校验 ST、返回 `cas:attributes`；
- 两台共享票据登记表（模拟真实集群）；
- 可选测试控制 API：重置、直接发 ST、让票据过期、模拟 SLO。

## 2. 拓扑

```text
                 ┌─────────────────────────────┐
                 │  cas-sim（测试容器/进程）    │
 浏览器 ──HTTPS──▶│  CAS-1 :10443 /sso/login     │
                 │    ├─ TGC cookie            │
                 │    ├─ 登录页 / 模拟指纹按钮  │
                 │    └─ 签发 ST                │
                 │                             │
 backend ──HTTP──▶│  CAS-2 :27080               │
                 │    /sso/p3/serviceValidate   │
                 │    ├─ 校验 ST               │
                 │    └─ 返回 attributes        │
                 │                             │
                 │  共享票据登记表（内存/SQLite）│
                 └─────────────────────────────┘
```

- 默认：**一个进程，两个监听端口**，共享内存票据表；
- 需要“真正两台服务器”的网络隔离测试时：**两个进程 + 共享 SQLite/Redis**（见 9.2）；
- CAS-1 用自签名 HTTPS；CAS-2 用 HTTP，与示例代码一致。

## 3. 角色与端口

| 节点 | 端口 | 协议 | 模拟的真实对象 | 关键端点 |
|---|---|---|---|---|
| CAS-1 | `10443` | HTTPS（自签名） | `https://ssl.xxx.net:10443` | `/sso/login`、`/sso/logout` |
| CAS-2 | `27080` | HTTP | `http://172.18.3.111:27080` | `/sso/p3/serviceValidate` |
| 测试控制 | `27080` | HTTP | — | `/__sim__/*`（仅测试） |

## 4. CAS-1 行为

### 4.1 `GET /sso/login?service=…`

1. 校验 `service` 在仿真器白名单里（默认只允许派生的 service URL）；否则返回“service 未授权”页面。
2. 如果请求带有效 `TGC` cookie：
   - 直接创建 ST；
   - `302 service?ticket=ST-…`。
3. 否则显示一个极简登录页：
   - 用户下拉框（来自测试用户表）；
   - “模拟指纹登录”按钮；
   - 提交到同一 `/sso/login?service=…`。

> 仿真器不模拟真实指纹；它只模拟“用户完成认证后 CAS 的行为”。

### 4.2 `POST /sso/login?service=…`

1. 读取测试用户名；
2. 生成 TGT，设置 `TGC` cookie（HttpOnly，SameSite=Lax）；
3. 生成 ST，绑定 `service`，记录签发时间/过期时间；
4. `302 service?ticket=ST-…`。

### 4.3 `GET /sso/logout`

1. 清除 `TGC`；
2. 可选：向已注册的 Turbo EA 登出通知地址 POST `logoutRequest`（模拟 CAS 反向 SLO）；
3. 返回“已登出”页面。

## 5. CAS-2 行为

### 5.1 `GET /sso/p3/serviceValidate`

参数：

| 参数 | 必填 | 说明 |
|---|---|---|
| `service` | 是 | 必须与 ST 签发时完全一致 |
| `ticket` | 是 | ST |
| `format` | 否 | `json`（默认）/ `xml` |

校验：

1. ST 存在？
2. 未过期？
3. 未被使用？
4. `service` 与 ST 绑定值完全一致？

成功（JSON）：

```json
{
  "serviceResponse": {
    "authenticationSuccess": {
      "user": "zhangsan",
      "attributes": {
        "USER_NAME": "张三",
        "EMAIL": "zhangsan@corp.local",
        "LOGON_ACCOUNT": "zhangsan",
        "USER_ID": "u-001",
        "ORG_ID": "ORG-001",
        "ORG_USER_STATUS": "2000"
      }
    }
  }
}
```

成功（XML）：

```xml
<cas:serviceResponse xmlns:cas="http://www.yale.edu/tp/cas">
  <cas:authenticationSuccess>
    <cas:user>zhangsan</cas:user>
    <cas:attributes>
      <cas:USER_NAME>张三</cas:USER_NAME>
      <cas:EMAIL>zhangsan@corp.local</cas:EMAIL>
      <cas:LOGON_ACCOUNT>zhangsan</cas:LOGON_ACCOUNT>
      <cas:USER_ID>u-001</cas:USER_ID>
      <cas:ORG_ID>ORG-001</cas:ORG_ID>
    </cas:attributes>
  </cas:authenticationSuccess>
</cas:serviceResponse>
```

失败：

```json
{"serviceResponse":{"authenticationFailure":{"code":"INVALID_TICKET","description":"ticket not recognized or already used"}}}
```

或 `INVALID_SERVICE`。

校验成功后 ST 标记为 **used**，再次校验返回 `INVALID_TICKET`（验证一次性）。

## 6. 数据模型

### 6.1 测试用户

`users.json`：

```json
{
  "zhangsan": {
    "password": "test",
    "attributes": {
      "USER_NAME": "张三",
      "EMAIL": "zhangsan@corp.local",
      "LOGON_ACCOUNT": "zhangsan",
      "USER_ID": "u-001",
      "ORG_ID": "ORG-001",
      "ORG_USER_STATUS": "2000"
    }
  },
  "lisi": {
    "attributes": {
      "USER_NAME": "李四",
      "LOGON_ACCOUNT": "lisi",
      "USER_ID": "u-002",
      "ORG_ID": "ORG-002"
    }
  },
  "wangwu": {
    "attributes": {
      "USER_NAME": "王五",
      "EMAIL": "wangwu@corp.local",
      "LOGIN_ACCOUNT": "wangwu",
      "USER_ID": "u-003"
    }
  },
  "eaadmin": {
    "attributes": {
      "USER_NAME": "EA Admin",
      "EMAIL": "eaadmin@corp.local",
      "LOGON_ACCOUNT": "eaadmin",
      "USER_ID": "u-004",
      "ORG_ID": "EA-ADMIN"
    }
  },
  "localcollision": {
    "attributes": {
      "USER_NAME": "Local Collision",
      "EMAIL": "local@corp.local",
      "LOGON_ACCOUNT": "localcollision",
      "USER_ID": "u-005"
    }
  }
}
```

覆盖：正常、缺 `EMAIL`、`LOGIN_ACCOUNT` 变体、未知本地用户。

### 6.2 票据

```text
TGT: { id, user, issued_at, expires_at }
ST:  { id, service, user, issued_at, expires_at, used }
```

- ST TTL：默认 60 秒；
- TGT TTL：默认 30 分钟；
- ST ID：`ST-<uuid>`；
- TGC：随机值，HttpOnly cookie。

### 6.3 共享票据表

- 单进程模式：内存 dict；
- 双进程模式：SQLite 文件或 Redis；
- 两台“服务器”必须能看到同一张 ST——这正是真实环境的要求。

## 7. 测试控制 API

仅在 `SIM_TEST_API=1` 时启用；建议绑定测试网络并加 `X-Sim-Token`。

| 方法/路径 | 作用 |
|---|---|
| `POST /__sim__/reset` | 清空 TGT/ST，重置测试状态 |
| `POST /__sim__/login` | `{user, service}` → 直接生成 ST（跳过浏览器） |
| `GET /__sim__/tickets` | 列出当前票据（调试） |
| `POST /__sim__/expire` | `{ticket}` → 立刻过期 |
| `POST /__sim__/slo` | `{target_url, st}` → 向 Turbo EA POST `logoutRequest`（二期 SLO 测试） |
| `GET /__sim__/health` | 健康检查 |

> 这些端点不是 CAS 协议的一部分，只用于测试；生产/真实 CAS 没有它们。

## 8. 配置

| 变量 | 默认 | 说明 |
|---|---|---|
| `SIM_CAS1_PORT` | `10443` | CAS-1 HTTPS 端口 |
| `SIM_CAS2_PORT` | `27080` | CAS-2 HTTP 端口 |
| `SIM_CAS1_CERT` | `/certs/cert.pem` | 自签名证书 |
| `SIM_CAS1_KEY` | `/certs/key.pem` | 私钥 |
| `SIM_SERVICE_ALLOWLIST` | 派生的 service URL | 允许的 service |
| `SIM_USERS_FILE` | `/app/users.json` | 测试用户 |
| `SIM_ST_TTL` | `60` | ST 秒 |
| `SIM_TGT_TTL` | `1800` | TGT 秒 |
| `SIM_TEST_API` | `0` | 是否启用 `/__sim__/*` |
| `SIM_CONTROL_TOKEN` | — | 控制 API 的 `X-Sim-Token` |
| `SIM_STORE` | `memory` | `memory` / `sqlite` / `redis` |

## 9. 运行方式

### 9.1 单进程（推荐用于 CI）

```yaml
services:
  cas-sim:
    build: ./deploy/cas/simulator
    ports:
      - "10443:10443"
      - "27080:27080"
    volumes:
      # compose 文件位于 simulator/，相对路径以该目录为基准
      - .:/app:ro
      - ./certs:/certs:ro
    environment:
      SIM_TEST_API: "1"
      SIM_CONTROL_TOKEN: "test-token"
      SIM_SERVICE_ALLOWLIST: "https://localhost:8920/api/v1/auth/cas/login.html,https://<turbo-ea-host>/api/v1/auth/cas/login.html"
    networks: [turboea_default]

networks:
  turboea_default:
    external: true
```

> `turboea_default` 是 Turbo EA compose 项目的默认网络；项目名不同时用 `docker network ls` 查实际名字，或让仿真器和 backend 使用同一个自定义网络。只跑仿真器时，也可以定义本地网络，但 backend 的 `CAS_VALIDATE_URL` 必须跟着改。

- 浏览器访问 `https://localhost:10443/sso/login?service=…`；
- backend 容器访问 `http://cas-sim:27080/sso/p3/serviceValidate`；
- 两个端口、一个进程、共享内存票据表。

### 9.2 双进程（模拟真正两台服务器）

- `cas-sim-1`：只监听 10443，负责 TGT/ST 签发；
- `cas-sim-2`：只监听 27080，负责校验；
- 两者共享 SQLite 文件或 Redis；
- 用于验证网络隔离、跨主机访问、票据共享。

### 9.3 网络与证书前置（F11）

- **网络**：CAS-2 是 backend 容器访问的地址。仿真器必须和 backend 在同一个 Docker 网络（通常 `turboea_default`），否则 `http://cas-sim:27080` 不解析。backend 在宿主机上运行时，用 `http://host.docker.internal:27080`（Linux 需 `extra_hosts: host.docker.internal:host-gateway`）。
- **证书**：CAS-1 的 10443 是 HTTPS；仓库不提交私钥。首次运行前生成：

  ```bash
  mkdir -p deploy/cas/simulator/certs
  openssl req -x509 -newkey rsa:2048 -nodes -days 365 \
    -keyout deploy/cas/simulator/certs/key.pem \
    -out deploy/cas/simulator/certs/cert.pem \
    -subj "/CN=localhost" \
    -addext "subjectAltName=DNS:localhost,IP:127.0.0.1,DNS:cas-sim"
  ```

  `certs/` 加入 `.gitignore`。
- **service 白名单**：CAS-1 只接受明确登记的 service。`SIM_SERVICE_ALLOWLIST` 必须包含派生 service URL 的完整值（含协议/端口/路径），且与 CAS-2 校验时收到的字符串完全一致。
- **浏览器地址**：如果浏览器不在运行 Docker 的机器上，`https://localhost:10443` 指向的是浏览器自己的机器；改成 `https://<docker-host>:10443`，并把该地址同时写进 `CAS_LOGIN_URL`、service 白名单和 `TURBO_EA_CAS_PUBLIC_URL`。

## 10. 与 Turbo EA 的对接

测试环境的地址：

| 变量 | 值（示例） |
|---|---|
| `CAS_LOGIN_URL` | `https://localhost:10443/sso/login` |
| `CAS_VALIDATE_URL` | `http://cas-sim:27080/sso/p3/serviceValidate` |
| `TURBO_EA_CAS_PUBLIC_URL` | `http://localhost:8920` |

- CAS-1 是浏览器访问的 HTTPS（自签名）；
- CAS-2 是 backend 容器访问的 HTTP；
- service URL 是 Turbo EA 自己，必须与 CAS-1 白名单、CAS-2 校验字符串一致。

浏览器/Playwright 需要忽略自签名证书：

```ts
use: { ignoreHTTPSErrors: true }
```

## 11. 验收用例映射

| 用例 | 仿真器如何支持 |
|---|---|
| 未登录访问 → CAS 登录页 | CAS-1 无 TGC，返回登录页 |
| 已登录 → 直接进入 | CAS-1 有 TGC，直接发 ST |
| 正常登录 | 表单选择用户 → TGC + ST → Turbo EA |
| CAS 登出 → 应用需重新登录 | CAS `/sso/logout` + `/__sim__/slo`（二期） |
| 应用登出 → CAS 同步登出 | Turbo EA 跳 CAS `/sso/logout`，仿真器清 TGC |
| 无效/过期/重放 ST | `/__sim__/expire` / 二次校验 |
| service 不一致 | 手动改 `service` 参数 |
| 缺 EMAIL | `lisi` 用户 |
| `LOGON_ACCOUNT`/`LOGIN_ACCOUNT` 变体 | `wangwu` 用户 |
| 未知本地用户 | CAS 有该用户、Turbo EA 无对应邮箱 → `/login` |
| 角色 | 管理员建号时指定；仿真器不参与角色 |
| XML 格式 | `format=xml` |
| 一次性 ST | 同一 ST 校验两次 |

## 12. 端到端测试流程

### 12.1 浏览器（Playwright）

1. `POST /__sim__/reset`；
2. 打开 `http://localhost:8920/inventory`；
3. 断言跳转到 `https://localhost:10443/sso/login?service=…`；
4. 选择 `zhangsan`，点“模拟指纹登录”；
5. 断言回到 `/inventory`，页面显示张三；
6. `GET /api/v1/auth/me` 200，role 符合预期；
7. 检查 `access_token`、`turboea_signed_in` cookie。

### 12.2 API（无浏览器）

1. `POST /__sim__/login {user: "zhangsan", service: <派生的 service URL>}` → `{ticket}`；
2. `GET http://localhost:8920/api/v1/auth/cas/login.html?ticket=…`，`redirect: manual`；
3. 断言 302 + `Set-Cookie: access_token` + `turboea_signed_in`；
4. `GET /api/v1/auth/me` 200；
5. 同一 ticket 再调一次 → 错误（一次性）。

### 12.3 隔离/并行

- 每个测试前 `reset`；
- 共享票据表时串行执行，或每个测试用不同用户 + 独立 service 后缀（如果 Turbo EA 允许）；
- 建议 CI 串行，避免 TGT/ST 串扰。

## 13. 安全

- **仅测试环境**：禁止生产部署；`SIM_TEST_API` 默认关闭；
- 自签名证书只用于测试；
- 测试用户不是真实账号；不接真实目录；
- 控制 API 加 `X-Sim-Token`，绑定测试网络；
- 不记录敏感信息；日志仅用于调试。

## 14. 限制

- 不是真实 KIAM：不模拟指纹控件、真实证书、国密、CAS 集群高可用；
- 不模拟 CAS 的性能/并发；
- 不模拟 CAS 的票据加密/签名（KIAM 的 CAS 本来就是 TLS 信任）；
- 不替代真实 CAS 联调；上线前仍需真实环境验收。

## 15. 文件清单

```text
deploy/cas/simulator/
  cas_sim.py          # 主程序：CAS-1/CAS-2 两个监听 + 共享票据表
  users.json          # 测试用户
  certs/              # 自签名证书（gitignore）
  Dockerfile
  docker-compose.sim.yml
  README.md
  tests/
    e2e-cas.spec.ts   # Playwright（或在现有 scripts/e2e 中）
    api-cas.sh        # curl 冒烟
```
