"""改写 ``/api/v1/auth/sso/config`` 的响应。

为什么不直接“再加一条同路径路由”：
- Starlette 按注册顺序匹配，先注册的官方路由永远会赢；
- 官方路由在 import 时已经捕获了 endpoint 函数，事后改模块变量无效。

因此这里用纯 ASGI 中间件：先拿到官方响应，确认是 200 + JSON 后，在 JSON
里补上 ``proxy_logout_url``，再原样返回。保留原状态码和所有其它响应头。
"""

from __future__ import annotations

import json
from typing import Any

from turboea_cas.cas_log import new_trace_id
from turboea_cas.cookies import (
    LOGIN_USER_COOKIE,
    login_trace_cookie_header,
    login_user_cookie_header,
)
from turboea_cas.diagnostics import valid_trace_id


class CasRequiredHealthMiddleware:
    """把 ``/api/health`` 变成 CAS 可用性的门禁。

    生产部署设置 ``TURBO_EA_CAS_REQUIRED=true`` 后，如果 CAS 已启用但不可用
    （配置错误或官方内部接口变化），官方 healthcheck 会收到 503，容器被标记
    为 unhealthy；本地 ``/login`` 仍可作破窗入口。这样“升级成功但 CAS 悄悄
    没工作”会变成一次明确的部署失败，而不是可接受状态。

    ``TURBO_EA_CAS_ENABLED=false``（kill switch）时不拦截：那是运维主动关闭。
    """

    def __init__(self, app, runtime) -> None:
        self.app = app
        self.runtime = runtime

    async def __call__(self, scope, receive, send) -> None:
        settings = self.runtime.settings
        if (
            scope.get("type") == "http"
            and scope.get("path") == "/api/health"
            and settings.required
            and settings.enabled
            and not self.runtime.available
        ):
            body = json.dumps(
                {
                    "status": "error",
                    "cas": "unavailable",
                    "errors": list(settings.errors),
                    "missing_dependencies": list(self.runtime.missing_dependencies),
                },
                ensure_ascii=False,
            ).encode("utf-8")
            await send(
                {
                    "type": "http.response.start",
                    "status": 503,
                    "headers": [
                        (b"content-type", b"application/json; charset=utf-8"),
                        (b"content-length", str(len(body)).encode("ascii")),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": body})
            return
        await self.app(scope, receive, send)


class SsoConfigMiddleware:
    def __init__(self, app, logout_url: str) -> None:
        self.app = app
        self.logout_url = logout_url

    async def __call__(self, scope, receive, send) -> None:
        # 只处理目标路径；其它请求完全透传，不增加额外开销。
        if (
            scope["type"] != "http"
            or scope.get("method") != "GET"
            or scope.get("path") != "/api/v1/auth/sso/config"
            or not self.logout_url
        ):
            await self.app(scope, receive, send)
            return

        # 先缓存官方响应；这个端点很小，缓存不会造成内存问题。
        messages: list[dict[str, Any]] = []

        async def capture(message: dict[str, Any]) -> None:
            messages.append(message)

        await self.app(scope, receive, capture)
        start = next(
            (item for item in messages if item["type"] == "http.response.start"),
            None,
        )

        # 非 200 或没有 response.start：原样回放，绝不吞掉官方响应。
        if start is None or start.get("status") != 200:
            for message in messages:
                await send(message)
            return

        body = b"".join(
            item.get("body", b"")
            for item in messages
            if item["type"] == "http.response.body"
        )
        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            for message in messages:
                await send(message)
            return
        if not isinstance(payload, dict):
            for message in messages:
                await send(message)
            return

        # 关键字段：前端 useAuth.logout() 读它来跳 CAS 登出。
        # 注意不要打开 proxy_auth，否则登录页会去调 /auth/proxy/session。
        payload["proxy_logout_url"] = self.logout_url
        new_body = json.dumps(payload, ensure_ascii=False).encode("utf-8")

        # Content-Length 必须重算；其它头（含 Set-Cookie）原样保留。
        headers = [
            (key, value)
            for key, value in start.get("headers", [])
            if key.lower() != b"content-length"
        ]
        headers.append((b"content-length", str(len(new_body)).encode("ascii")))
        await send(
            {
                "type": "http.response.start",
                "status": start["status"],
                "headers": headers,
            }
        )
        await send({"type": "http.response.body", "body": new_body, "more_body": False})


def _header(scope: dict, name: str) -> str:
    for key, value in scope.get("headers", []):
        if key.decode("latin-1").lower() == name:
            return value.decode("latin-1")
    return ""


def _cookie(scope: dict, name: str) -> str | None:
    header = _header(scope, "cookie")
    for part in header.split(";"):
        key, separator, value = part.strip().partition("=")
        if separator and key == name:
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] == '"':
                value = value[1:-1]
            return value
    return None


def _client_ip(scope: dict) -> str:
    real = _header(scope, "x-real-ip").strip()
    if real:
        return real
    forwarded = _header(scope, "x-forwarded-for").split(",", 1)[0].strip()
    if forwarded:
        return forwarded
    client = scope.get("client")
    return client[0] if client else "unknown"


def _secure(scope: dict) -> bool:
    return (
        _header(scope, "x-forwarded-proto") == "https" or scope.get("scheme") == "https"
    )


class LogoutLogMiddleware:
    """Log an official ``POST /api/v1/auth/logout`` into ``cas.log``.

    The official route already writes ``auth.logout`` to ``audit_log``. This
    middleware adds a CAS trace row, using the ``cas_login_trace`` cookie set
    by a successful CAS login, then deletes that cookie. A local-password
    session has no such cookie, so it is not mislabelled as a CAS logout.
    """

    def __init__(self, app, logger) -> None:
        self.app = app
        self.logger = logger

    async def __call__(self, scope, receive, send) -> None:
        if (
            scope["type"] != "http"
            or scope.get("method") != "POST"
            or scope.get("path") != "/api/v1/auth/logout"
        ):
            await self.app(scope, receive, send)
            return

        login_trace_id = _cookie(scope, "cas_login_trace")
        login_user = _cookie(scope, LOGIN_USER_COOKIE)
        if not login_trace_id or not valid_trace_id(login_trace_id):
            await self.app(scope, receive, send)
            return

        status = None

        async def send_wrapper(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message.get("status")
                if status == 200:
                    headers = list(message.get("headers", []))
                    headers.extend(
                        [
                            (
                                b"set-cookie",
                                login_trace_cookie_header(secure=_secure(scope)).encode(
                                    "latin-1"
                                ),
                            ),
                            (
                                b"set-cookie",
                                login_user_cookie_header(secure=_secure(scope)).encode(
                                    "latin-1"
                                ),
                            ),
                        ]
                    )
                    message = dict(message)
                    message["headers"] = headers
            await send(message)

        await self.app(scope, receive, send_wrapper)
        if status == 200:
            try:
                fields = {
                    "trace_id": new_trace_id(),
                    "login_trace_id": login_trace_id,
                    "client_ip": _client_ip(scope),
                    "status": status,
                }
                if login_user:
                    fields["user"] = login_user
                self.logger.event("cas.logout", **fields)
            except Exception:  # noqa: BLE001 - diagnostics must never break logout
                pass
