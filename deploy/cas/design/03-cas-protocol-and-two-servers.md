# 03 · CAS 协议与两台服务器

> 本文只讲 CAS 侧事实：**谁签发 ticket、谁校验 ticket、返回什么字段**。Turbo EA 侧的设计见 `04`/`05`。

## 1. 角色

| 角色 | 在本项目里是谁 |
|---|---|
| CAS Server | KIAM（CAS-1 / CAS-2） |
| CAS Client | Turbo EA 的 backend wrapper |
| 浏览器 | 用户，负责在 CAS 登录并在 service 之间携带 ST |

CAS 不是 OIDC：没有 `client_id`/`client_secret`，没有 `id_token` 签名/JWKS；应用靠 **ST + `serviceValidate`** 取得用户信息。

## 2. 两台服务器

示例 JSP 里有两个不同地址，对应两台服务器/两个入口：

| 节点 | 示例地址 | 协议 | 谁访问 | 职责 |
|---|---|---|---|---|
| **CAS-1 登录/发票据** | `https://ssl.xxx.net:10443/sso/login` | HTTPS | **浏览器** | 登录页、指纹、TGC、**签发 ST** |
| **CAS-2 校验/用户信息** | `http://172.18.3.111:27080/sso/p3/serviceValidate` | HTTP（内网） | **backend** | **校验 ST**、返回 `cas:attributes` |

对应示例代码：

```java
String url  = "https://ssl.xxx.net:10443/sso/login?service=http://172.18.3.99/eap/xxx_person_login.jsp";
String ticket = request.getParameter("ticket");
if (ticket == null || ticket.trim().equals("")) {
    response.sendRedirect(url);                       // 去 CAS-1 拿 ticket
} else {
    String url2 = "http://172.18.3.111:27080/sso/p3/serviceValidate?format=json"
                + "&service=http://172.18.3.99/eap/xxx_person_login.jsp"
                + "&ticket=" + ticket;                 // 去 CAS-2 换用户信息
    String rs = HttpClientUtil.get(url2);
    // 解析 serviceResponse.authenticationSuccess.attributes.LOGON_ACCOUNT
}
```

> **命名说明：`service` 是 Turbo EA 自己的地址，不是 CAS 的地址。**
>
> 示例里的 `service=http://172.18.3.99/eap/xxx_person_login.jsp` 属于业务系统（`172.18.3.99`），不是 CAS-1/CAS-2。CAS 只负责把浏览器送回这个地址。
>
> 本方案把它称为 **service URL**，含义是 **Turbo EA 在 CAS 注册的 service（CAS 回调入口）**，由 `TURBO_EA_CAS_PUBLIC_URL` + 固定路径 `/api/v1/auth/cas/login.html` 派生。三个地址必须分清：
>
> | 变量 | 指向谁 | 谁访问 |
> |---|---|---|
> | `CAS_LOGIN_URL` | CAS-1，登录/发票据服务器 | 浏览器 |
> | `CAS_VALIDATE_URL` | CAS-2，校验/用户信息服务器 | backend |
> | 派生的 service URL（`TURBO_EA_CAS_PUBLIC_URL` + 固定路径） | **Turbo EA 自己**（CAS 注册的 service） | 浏览器（CAS 回跳） |
>
> 前两个是 CAS 服务器；第三个是应用系统。`TURBO_EA_` 前缀就是为了避免把应用地址误读成 CAS 地址。

## 3. 完整流程

```mermaid
sequenceDiagram
    autonumber
    participant B as 浏览器
    participant T as Turbo EA backend
    participant C1 as CAS-1 登录/发票据
    participant C2 as CAS-2 校验/用户信息

    B->>T: GET /api/v1/auth/cas/login.html（无 ticket）
    T-->>B: 302 CAS-1 login?service=<派生的 service URL>
    B->>C1: GET login?service=…
    C1-->>B: 登录页（指纹）
    B->>C1: 提交登录
    C1-->>B: Set-Cookie TGC；302 service?ticket=ST-…
    B->>T: GET /api/v1/auth/cas/login.html?ticket=ST-…
    T->>C2: GET serviceValidate?format=json&service=…&ticket=ST-…
    C2-->>T: JSON authenticationSuccess.attributes
    T-->>B: Set-Cookie access_token + marker；302 原页面
```

关键点：

- 浏览器只接触 **CAS-1**；backend 只接触 **CAS-2**；
- 浏览器把 **CAS-1 签发的 ST** 带回 Turbo EA；backend 拿它去 **CAS-2** 校验；
- TGT/TGC 永远留在 CAS；Turbo EA 只接触 ST；
- ST **一次性**，校验后失效；`service` 必须与签发时完全一致。

## 4. 票据模型

| 票据 | 谁持有 | 作用 | Turbo EA 能看到吗 |
|---|---|---|---|
| **TGT / TGC** | CAS-1 + 浏览器 cookie | CAS 全局登录会话；已登录时直接签发新 ST | 看不到 |
| **ST** | 浏览器 → Turbo EA | 针对一个 service 的一次性票据 | 看得到，只能后端校验 |

`service` 是 CAS 绑定票据的键：

- 登录时 `service=<派生的 service URL>`；
- 校验时 `service=<派生的 service URL>`；
- 两次必须完全一致，否则 CAS 拒绝；
- service URL 通常需要 CAS 管理员登记/白名单。

## 5. 返回字段

KIAM 的 `serviceValidate` 支持 `format=json`（默认 XML）。JSON 结构：

```json
{
  "serviceResponse": {
    "authenticationSuccess": {
      "user": "username",
      "attributes": {
        "USER_NAME": "张三",
        "EMAIL": "123456@koal.com",
        "LOGON_ACCOUNT": "loginAccount",
        "USER_ID": "…",
        "ORG_ID": "…",
        "ORG_NO": "…",
        "ORG_USER_STATUS": "2000"
      }
    }
  }
}
```

| 字段 | 用途 | 注意事项 |
|---|---|---|
| `cas:user` | 用户名 | 可能与 `LOGON_ACCOUNT` 相同 |
| `LOGON_ACCOUNT` | 第三方应用登录账号 | **示例代码用的是这个**；文档写的是 `LOGIN_ACCOUNT` |
| `LOGIN_ACCOUNT` | 文档字段 | 实际是否下发需探针确认 |
| `EMAIL` | 邮箱 | Turbo EA 的 `users.email` 唯一键；可能为空 |
| `USER_NAME` | 姓名 | 显示名 |
| `USER_ID` | 用户基础信息 ID | 最稳定的 subject 候选 |
| `ORG_ID` / `ORG_NO` | 组织 | 可用于角色映射 |
| `ORG_USER_STATUS` | 用户状态 | ≥2000 有效，<2000 无效 |

> **属性名以现场探针为准。** 文档与示例代码已经不一致（`LOGIN_ACCOUNT` vs `LOGON_ACCOUNT`）；配置必须可改属性名。

### 5.1 属性形状与多值（审查 F18）

CAS 的 `attributes` 在不同版本/配置下可能是：

1. **扁平 map**（本文示例）：`{"EMAIL": "a@b", "USER_ID": "…"}`；
2. **数组值**：`{"EMAIL": ["a@b"], "ROLE": ["admin", "user"]}`；
3. **XML**：`<cas:attributes><cas:EMAIL>a@b</cas:EMAIL>…</cas:attributes>`，带 `cas:` 命名空间。

解析规则：

- 取单值属性：如果是数组，取第一个非空值；空数组视为缺失；
- 角色属性不参与登录；A1 下所有角色由管理员在本地用户上设置；
- 同一属性既出现单值又出现数组 → 以数组处理；
- 无法解析/类型不符 → `parse_error`，不猜测；
- 所有分支都要有 fixture 测试（JSON 扁平、JSON 数组、XML）。

## 6. 两台服务器必须共享票据

CAS-1 签发 ST，CAS-2 校验 ST。CAS-2 必须能查到这张 ST，否则返回 `INVALID_TICKET`。

因此现场必须确认属于哪种情况：

1. **同一套 CAS 集群的两个入口**（推荐）：共享票据登记表/用户数据；
2. **两台独立服务器但共享票据库/用户库**：厂商配置同步；
3. **两台完全独立的 CAS**：流程不通，需要厂商提供票据同步或改为单入口。

[部署架构图](../architecture.svg)在 CAS-1 与 CAS-2 之间标注共享票据登记表及用户数据；[登录时序图](../login-sequence.svg)也明确以此为前提。

## 7. Turbo EA 需要实现什么

只需要一个 **CAS Client 端点**，两个分支：

```text
GET /api/v1/auth/cas/login.html
  ├─ 无 ticket → 302 到 CAS-1 login?service=<fixed service URL>
  └─ 有 ticket → 调 CAS-2 serviceValidate → 建用户/发 JWT → 302 原页面
```

这与示例 JSP **完全等价**：JSP 是一个 URL 的两个分支，Turbo EA 也是一个路由的两个分支。

## 8. 待确认问题

- 实际下发的是 `LOGON_ACCOUNT` 还是 `LOGIN_ACCOUNT`？
- `EMAIL` 是否必填、唯一、可信？没有 EMAIL 时是否允许合成邮箱？
- `format=json` 是否启用？XML 是否也要支持？
- `USER_ID` 是否稳定、是否随 CAS 属性下发？
- CAS-1 与 CAS-2 是集群两个入口，还是两台独立服务器？
- `ORG_USER_STATUS` 是否会下发？是否要按它拒绝无效用户？
- service URL 是否白名单？允许 HTTP 还是必须 HTTPS？
- CAS-2 是 HTTP 还是 HTTPS？私有 CA 是否受信？
