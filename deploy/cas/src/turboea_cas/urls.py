"""URL 拼接与 ``next`` 开放重定向防护。

CAS 的 ``service`` 字符串必须在“跳转 CAS-1”和“调用 CAS-2 校验”两处
**逐字节一致**；本模块的两个构建函数用同一套 URL 编码规则。
"""

from __future__ import annotations

from urllib.parse import quote

# The one CAS callback route. The path is part of the API contract, not a
# deployment variable: only the public origin is configurable, and the service
# URL is derived from it (``<origin>/api/v1/auth/cas/login.html``). The file
# extension also keeps gateways happy that refuse an extensionless URL.
CAS_ROUTE = "/api/v1/auth/cas/login.html"


def validate_next(value: str | None, *, default: str = "/") -> str:
    """只允许站内根路径；任何可疑值都回落到 ``default``。

    拒绝：绝对 URL、``//host``、反斜杠、控制字符、超长路径，以及回调自身
    （防止 CAS 登录死循环）。
    """
    if not value:
        return default
    path = value.strip()
    if not path.startswith("/") or path.startswith("//") or "\\" in path:
        return default
    if any(ord(char) < 32 for char in path):
        return default
    if len(path) > 2000:
        return default
    if path == CAS_ROUTE or path.startswith(f"{CAS_ROUTE}?"):
        return default
    return path


def build_service_url(service_url: str, state: str) -> str:
    """把一次性 state 追加到 service URL 的 query 上。

    若 CAS 要求 service 必须与登记值完全一致，调用方应改用
    ``TURBO_EA_CAS_STATE_IN_SERVICE=false``，此时不会调用本函数。
    """
    separator = "&" if "?" in service_url else "?"
    return f"{service_url}{separator}state={quote(state, safe='')}"


def build_login_url(login_url: str, service_url: str) -> str:
    """拼 CAS-1 登录地址；``service`` 必须整体 URL 编码。"""
    separator = "&" if "?" in login_url else "?"
    return f"{login_url}{separator}service={quote(service_url, safe='')}"
