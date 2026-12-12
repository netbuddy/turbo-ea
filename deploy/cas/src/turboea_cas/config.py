"""配置：环境变量、校验与默认值。

设计原则：
- **坏配置不抛异常**。返回 ``CasSettings(enabled=False)``，把原因放进
  ``errors``；backend、本地 break-glass 登录和诊断仍然可用（F12 kill switch）。
- **只读取当前阶段真正使用的变量**。账号由管理员在 Turbo EA 本地创建，
  CAS 只负责验证身份，因此这里没有角色映射、bootstrap 管理员或 SSO subject。
- ``CAS_LOGIN_URL`` / ``CAS_VALIDATE_URL`` 是 CAS 服务器地址；
  ``TURBO_EA_CAS_PUBLIC_URL``（回退 ``TURBO_EA_PUBLIC_URL``）是 Turbo EA
  对外的 origin；CAS 回调路径固定，service URL 由程序拼接，不再单独配置。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Mapping
from urllib.parse import urlsplit

from turboea_cas.urls import CAS_ROUTE

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}


@dataclass(frozen=True)
class CasSettings:
    """wrapper 从环境变量读到的全部配置（当前阶段）。"""

    enabled: bool                     # kill switch
    login_url: str                    # CAS-1 登录地址（浏览器访问）
    validate_url: str                 # CAS-2 校验地址（backend 访问）
    service_url: str                  # Turbo EA 在 CAS 登记的回调地址
    logout_url: str | None            # CAS-1 /sso/logout，可选
    email_attribute: str              # CAS 属性名：邮箱（本地账号匹配键）
    login_attribute: str              # CAS 属性名：登录账号（仅日志/显示兜底）
    name_attribute: str               # CAS 属性名：显示名
    allowed_domains: tuple[str, ...]  # 邮箱域名白名单（必填）
    timeout: float                    # 调 CAS-2 的超时秒数
    ca_bundle: str | None             # 私有 CA 文件路径
    state_ttl: int                    # cas_state 有效期
    state_in_service: bool            # 是否把 state 放进 service URL
    rate_limit: int                   # 每 IP 每分钟回调上限；0=关闭
    log_dir: str                      # 日志目录
    log_level: str                    # 日志级别
    log_raw: bool = False             # 调试：把原始 ticket / CAS 响应写入日志
    required: bool = False            # CAS 不可用时让 /api/health 失败（生产门禁）
    diag_token: str | None = None     # 诊断 token；为空仅允许 admin.events
    errors: tuple[str, ...] = field(default_factory=tuple)

    @property
    def ready(self) -> bool:
        """配置合法且未被 kill switch 关闭。"""
        return self.enabled and not self.errors


def _env(env: Mapping[str, str], name: str, default: str = "") -> str:
    return (env.get(name) or default).strip()


def _env_bool(
    env: Mapping[str, str], name: str, default: bool, errors: list[str]
) -> bool:
    """解析布尔环境变量；非法值记入 errors 并使用默认值。"""
    raw = env.get(name)
    if raw is None or not raw.strip():
        return default
    value = raw.strip().lower()
    if value in _TRUE:
        return True
    if value in _FALSE:
        return False
    errors.append(f"{name} must be a boolean, got {raw!r}")
    return default


def _env_int(
    env: Mapping[str, str],
    name: str,
    default: int,
    errors: list[str],
    *,
    minimum: int = 0,
) -> int:
    """解析整数环境变量；非法值/低于下限记入 errors。"""
    raw = env.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw.strip())
    except ValueError:
        errors.append(f"{name} must be an integer, got {raw!r}")
        return default
    if value < minimum:
        errors.append(f"{name} must be >= {minimum}, got {value}")
        return default
    return value


def _validate_url(name: str, value: str, errors: list[str]) -> str:
    """URL 必须是 http(s) 绝对地址，且不能内嵌用户名/密码。"""
    if not value:
        errors.append(f"{name} is required")
        return value
    parts = urlsplit(value)
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        errors.append(f"{name} must be an absolute http(s) URL, got {value!r}")
    if parts.username or parts.password:
        errors.append(f"{name} must not embed credentials")
    return value


def _validate_origin(name: str, value: str, errors: list[str]) -> str:
    """只接受 origin（scheme://host[:port]）；回调路径由程序固定拼接。"""
    if not value:
        errors.append(
            "TURBO_EA_CAS_PUBLIC_URL is required (or set TURBO_EA_PUBLIC_URL)"
        )
        return ""
    parts = urlsplit(value)
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        errors.append(f"{name} must be an absolute http(s) URL, got {value!r}")
        return ""
    if parts.username or parts.password:
        errors.append(f"{name} must not embed credentials")
        return ""
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        errors.append(
            f"{name} must be an origin only (scheme://host[:port]); "
            f"the callback path is fixed to {CAS_ROUTE}"
        )
        return ""
    return value.rstrip("/")


def _allowed_domains(env: Mapping[str, str], errors: list[str]) -> tuple[str, ...]:
    """解析邮箱域名白名单；空列表直接视为配置错误（fail-closed）。"""
    domains = tuple(
        domain.strip().lstrip("@").lower()
        for domain in _env(env, "TURBO_EA_CAS_ALLOWED_DOMAINS").split(",")
        if domain.strip()
    )
    if not domains:
        errors.append("TURBO_EA_CAS_ALLOWED_DOMAINS is required")
    return domains


def load_settings(env: Mapping[str, str] | None = None) -> CasSettings:
    """读取并校验配置；任何情况下都不抛异常。"""
    env = os.environ if env is None else env
    errors: list[str] = []

    # 三个必填地址：CAS-1、CAS-2、Turbo EA 自己的 service。
    login_url = _validate_url("CAS_LOGIN_URL", _env(env, "CAS_LOGIN_URL"), errors)
    validate_url = _validate_url(
        "CAS_VALIDATE_URL", _env(env, "CAS_VALIDATE_URL"), errors
    )
    # The callback path is fixed; only the public origin is configurable.
    # Derive the service URL so it cannot drift from the registered route.
    cas_public_url = _env(env, "TURBO_EA_CAS_PUBLIC_URL")
    public_url = cas_public_url or _env(env, "TURBO_EA_PUBLIC_URL")
    if not public_url and _env(env, "TURBO_EA_CAS_SERVICE_URL"):
        errors.append(
            "TURBO_EA_CAS_SERVICE_URL is no longer supported; set "
            "TURBO_EA_CAS_PUBLIC_URL to its origin (scheme://host[:port])"
        )
    public_url = _validate_origin(
        "TURBO_EA_CAS_PUBLIC_URL" if cas_public_url else "TURBO_EA_PUBLIC_URL",
        public_url,
        errors,
    )
    service_url = f"{public_url}{CAS_ROUTE}" if public_url else ""

    # 登出地址可选；配置了就必须是合法 URL。
    logout_url = _env(env, "CAS_LOGOUT_URL") or None
    if logout_url:
        _validate_url("CAS_LOGOUT_URL", logout_url, errors)

    # 私有 CA：路径必须真实存在，否则 HTTPS 校验会失败。
    ca_bundle = _env(env, "TURBO_EA_CAS_CA_BUNDLE") or None
    if ca_bundle and not Path(ca_bundle).is_file():
        errors.append(f"TURBO_EA_CAS_CA_BUNDLE does not exist: {ca_bundle}")

    settings = CasSettings(
        enabled=_env_bool(env, "TURBO_EA_CAS_ENABLED", True, errors),
        login_url=login_url,
        validate_url=validate_url,
        service_url=service_url,
        logout_url=logout_url,
        email_attribute=_env(env, "TURBO_EA_CAS_EMAIL_ATTRIBUTE", "EMAIL"),
        login_attribute=_env(env, "TURBO_EA_CAS_LOGIN_ATTRIBUTE", "LOGON_ACCOUNT"),
        name_attribute=_env(env, "TURBO_EA_CAS_NAME_ATTRIBUTE", "USER_NAME"),
        allowed_domains=_allowed_domains(env, errors),
        timeout=float(_env_int(env, "TURBO_EA_CAS_TIMEOUT", 10, errors, minimum=1)),
        ca_bundle=ca_bundle,
        state_ttl=_env_int(env, "TURBO_EA_CAS_STATE_TTL", 600, errors, minimum=30),
        state_in_service=_env_bool(env, "TURBO_EA_CAS_STATE_IN_SERVICE", True, errors),
        rate_limit=_env_int(env, "TURBO_EA_CAS_RATE_LIMIT", 20, errors, minimum=0),
        log_dir=_env(env, "TURBO_EA_CAS_LOG_DIR", "/app/data/logs/cas"),
        log_level=_env(env, "TURBO_EA_CAS_LOG_LEVEL", "INFO").upper() or "INFO",
        log_raw=_env_bool(env, "TURBO_EA_CAS_LOG_RAW", False, errors),
        required=_env_bool(env, "TURBO_EA_CAS_REQUIRED", False, errors),
        diag_token=_env(env, "TURBO_EA_CAS_DIAG_TOKEN") or None,
        errors=tuple(errors),
    )
    if settings.log_level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
        errors.append("TURBO_EA_CAS_LOG_LEVEL is not a Python log level")
        return replace(settings, errors=tuple(errors))
    return settings
