# 07 · 本地账号模型、邮箱策略与 RBAC

> **结论（2026-12-09，A1）**：所有 Turbo EA 用户都是管理员创建的**本地账号**。
> CAS 只验证身份，不创建账号、不映射角色、不写 `sso_subject_id`。CAS 校验出的
> 企业邮箱匹配到一个 active 的本地用户 → 自动进入；匹配不到 → 回到默认登录页。
> 本地密码登录保留为 A1 备用入口。

## 1. 为什么没有“SSO 账号”

Turbo EA 的 `users.auth_provider` 仍可取值 `local` / `sso`，但在本部署中**只使用
`local`**。账号是权限主体；CAS 是认证方式。把 CAS 当成一种账号类型会带来：

- 自动开户、邀请、默认角色、角色映射等额外策略；
- 本地账号与 CAS 账号的合并/冲突问题；
- 旧版本缺少 `_provision_federated_user` / 角色映射函数时的兼容性分支。

本模型把这些全部去掉：管理员在 **Users → Create user** 建号并指定角色，CAS 只
回答“这个邮箱现在由谁控制”。

## 2. 身份字段映射

| Turbo EA | CAS 字段（默认） | 必填 | 说明 |
|---|---|---|---|
| `users.email` | `EMAIL` | **是** | 唯一匹配键；去空格、转小写、域名白名单 |
| 显示名 | `USER_NAME` | 否 | 缺失时用邮箱 local part；不回写数据库 |
| 登录名 | `LOGON_ACCOUNT` | 否 | 仅日志/显示；缺失时用邮箱 |
| `sso_subject_id` | — | — | **不使用**，保持 NULL |
| 角色 | — | — | 管理员建号时指定；CAS 不改 |

CAS 返回的 `USER_ID` 可以保留在属性里用于排障，但不参与匹配，也不要求存在。
匹配用大小写不敏感的邮箱查询，兼容首用户注册时可能保留的 local part 大小写。

## 3. 邮箱策略

`users.email` 是 NOT NULL 且唯一。本部署要求 CAS 的 `EMAIL` 可靠：

- `EMAIL` 缺失/格式非法 → `reason=no_email`，403；
- 域名不在 `TURBO_EA_CAS_ALLOWED_DOMAINS` → `reason=domain_rejected`，403；
- 白名单为空 → 配置错误，CAS 禁用（fail-closed）；
- 不合成邮箱、不按登录名兜底匹配；没有邮箱就无法安全地对应本地账号。

## 4. 登录流程

```text
CAS-2 返回 attributes
  ├─ 取 EMAIL → strip/lower → 格式校验 → 域名白名单
  ├─ 按 lower(users.email) 查本地用户
  │    ├─ 无 → 不建号；失败审计 reason=no_account；302 /login
  │    ├─ 有 → _session_block(user)
  │    │      ├─ 停用/过期 → 失败审计 → 403
  │    │      └─ active → last_login + 成功审计 → _issue_session
  └─ 302 回 next
```

- **不调用** `_provision_federated_user` / `_federated_user_exists`；
- **不写** `auth_provider`、`sso_subject_id`、`role`；
- 成功审计 `auth.sso.succeeded`，context `provider=cas, account=local`；
- 失败审计 `auth.sso.failed`，`reason` 为 `no_account` / `inactive` / `expired` /
  `no_email` / `domain_rejected`。

## 5. 管理员建号

1. 第一个管理员用 `/login` 的 Register 页创建（官方首用户逻辑，自动 admin）；
2. 立即在 **Settings → Authentication → Self-Registration** 关闭自助注册；
3. 之后所有用户在 **Users → Create user** 创建：邮箱、显示名、角色，密码可选；
4. 用户的邮箱必须与 CAS 返回的企业邮箱一致（大小写不敏感）；
5. 角色由管理员决定；CAS 登录不会覆盖。

> 首个管理员也可以由运维直接在数据库创建，避免开放 Register 页。无论哪种方式，
> 上线前必须至少有一个可用的本地管理员。

## 6. A1：本地密码登录保留

A1 决策保留官方 `/login` 的邮箱/密码登录，作为：

- CAS 故障时的 break-glass 入口；
- 管理员配置错误时的恢复入口。

这意味着**本地密码是 CAS 之外的第二条认证路径**。如果要求“只有指纹能进”，需要
额外的 A2 策略（限制 `/api/v1/auth/login` 只允许指定 break-glass 邮箱），当前未
启用。普通用户如果不需要密码，管理员可以不设置密码；但官方设置密码/邀请流程
仍可能创建密码，因此不要把 A1 误认为“CAS 唯一入口”。

## 7. 与权限系统的关系

- `users.role` 是应用级角色（admin/member/viewer/...），管理员建号时指定；
- 干系人角色、卡片级权限完全不变；
- CAS 不读取 `ORG_ID` 等目录属性，不做角色映射；
- 默认角色仍由官方 `roles.is_default` 决定；建号时管理员应显式选择角色。

## 8. 治理清单

- [ ] 创建第一个本地管理员（Register 首用户或 DB 初始化）；
- [ ] 关闭自助注册（`registrationEnabled=false`），确认登录页不再显示 Register；
- [ ] 保留一个本地 break-glass 管理员，演练 CAS 故障时 `/login` 登录；
- [ ] 确认 `TURBO_EA_CAS_ALLOWED_DOMAINS` 非空且覆盖企业邮箱域名；
- [ ] 确认 CAS 的 `EMAIL` 属性名（`tools/probe.py`）与本地用户邮箱一致；
- [ ] 管理员为每个用户选择正确角色；不要依赖 CAS 属性；
- [ ] 明确 A1 的本地密码是备用入口；如需 CAS-only，另立 A2 策略。

## 9. 字段示例

```json
{
  "USER_NAME": "张三",
  "EMAIL": "zhangsan@corp.example.com",
  "LOGON_ACCOUNT": "zhangsan",
  "USER_ID": "8f3c…"
}
```

登录后：

```text
users.email          = zhangsan@corp.example.com   （已存在，管理员创建）
users.auth_provider  = local                        （不变）
users.role           = 管理员建号时指定              （不变）
users.sso_subject_id = NULL                         （不使用）
users.last_login     = 本次时间
```
