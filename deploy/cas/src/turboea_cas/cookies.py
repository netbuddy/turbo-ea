"""Cookie：登录 marker 补丁与 CAS 每次尝试的短时 Cookie。

- ``turboea_signed_in``：给 frontend nginx 看的 UX marker，**不是权限**，
  故意不设 httpOnly（nginx 要读）。
- ``cas_state``：防登录 CSRF，回调必须与 state entry 匹配。
- ``cas_trace``：把错误页参考号和日志关联起来。

三个 CAS Cookie 都限制在 ``/api/v1/auth/cas`` 路径，httpOnly + SameSite=Lax。
"""

from __future__ import annotations

from typing import Any

MARKER_COOKIE = "turboea_signed_in"
STATE_COOKIE = "cas_state"
TRACE_COOKIE = "cas_trace"
LOGIN_TRACE_COOKIE = "cas_login_trace"
LOGIN_USER_COOKIE = "cas_login_user"
CAS_COOKIE_PATH = "/api/v1/auth/cas"
LOGIN_TRACE_PATH = "/api"


def install_cookie_marker() -> bool:
    """包装官方 ``_set_auth_cookie`` / ``_clear_auth_cookie``。

    官方所有登录路径（本地、OIDC、代理、CAS 复用 ``_issue_session``）都会
    经过这两个函数，因此在这里加 marker 可以一次覆盖所有登录方式。
    重复调用安全。
    """
    from app.api.v1 import auth as auth_mod
    from app.config import settings as app_settings

    if getattr(auth_mod, "_turboea_cas_marker_installed", False):
        return True
    if not hasattr(auth_mod, "_set_auth_cookie") or not hasattr(
        auth_mod, "_clear_auth_cookie"
    ):
        return False

    original_set = auth_mod._set_auth_cookie
    original_clear = auth_mod._clear_auth_cookie

    def set_cookie(response: Any, token: str, *, secure: bool) -> None:
        # 先保留官方行为（真正的 JWT access_token）。
        original_set(response, token, secure=secure)
        # 再加 UX marker；max_age 与 JWT 一致。
        response.set_cookie(
            MARKER_COOKIE,
            "1",
            max_age=app_settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
            path="/",
            httponly=False,
            secure=secure,
            samesite="lax",
        )

    def clear_cookie(response: Any, *, secure: bool) -> None:
        original_clear(response, secure=secure)
        # 清除时必须用 path="/"，否则 / 下的旧 marker 不会被删掉。
        response.delete_cookie(
            MARKER_COOKIE,
            path="/",
            httponly=False,
            secure=secure,
            samesite="lax",
        )

    auth_mod._set_auth_cookie = set_cookie
    auth_mod._clear_auth_cookie = clear_cookie
    auth_mod._turboea_cas_marker_installed = True
    return True


def set_cas_cookie(
    response: Any, key: str, value: str, max_age: int, *, secure: bool
) -> None:
    """写一个 CAS 短时 Cookie（httpOnly、Lax、限定回调路径）。"""
    response.set_cookie(
        key,
        value,
        max_age=max_age,
        path=CAS_COOKIE_PATH,
        httponly=True,
        secure=secure,
        samesite="lax",
    )


def clear_cas_cookies(response: Any, *, secure: bool) -> None:
    """清除 state/trace；登录成功后调用，避免留下旧状态。"""
    for key in (STATE_COOKIE, TRACE_COOKIE):
        response.delete_cookie(
            key,
            path=CAS_COOKIE_PATH,
            httponly=True,
            secure=secure,
            samesite="lax",
        )


def set_login_trace_cookie(response: Any, trace_id: str, *, secure: bool) -> None:
    """把本次 CAS 登录的 trace_id 留在 ``/api``，供登出时关联。

    路径必须是 ``/api``：``cas_trace`` 只在 ``/api/v1/auth/cas`` 发送，登出
    请求到不了那里。HttpOnly + SameSite=Lax，和 access_token 同一生命周期。
    """
    from app.config import settings as app_settings

    response.set_cookie(
        LOGIN_TRACE_COOKIE,
        trace_id,
        max_age=app_settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        path=LOGIN_TRACE_PATH,
        httponly=True,
        secure=secure,
        samesite="lax",
    )


def set_login_user_cookie(response: Any, user: str, *, secure: bool) -> None:
    """留下本次 CAS 登录的掩码身份，供登出日志显示是谁。"""
    from app.config import settings as app_settings

    response.set_cookie(
        LOGIN_USER_COOKIE,
        user,
        max_age=app_settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        path=LOGIN_TRACE_PATH,
        httponly=True,
        secure=secure,
        samesite="lax",
    )


def _login_cookie_delete_header(name: str, *, secure: bool) -> str:
    parts = [
        f"{name}=",
        "Max-Age=0",
        f"Path={LOGIN_TRACE_PATH}",
        "HttpOnly",
        "SameSite=lax",
    ]
    if secure:
        parts.append("Secure")
    return "; ".join(parts)


def login_trace_cookie_header(*, secure: bool) -> str:
    """返回删除 ``cas_login_trace`` 的 Set-Cookie 值（供 ASGI 中间件追加）。"""
    return _login_cookie_delete_header(LOGIN_TRACE_COOKIE, secure=secure)


def login_user_cookie_header(*, secure: bool) -> str:
    """返回删除 ``cas_login_user`` 的 Set-Cookie 值。"""
    return _login_cookie_delete_header(LOGIN_USER_COOKIE, secure=secure)
