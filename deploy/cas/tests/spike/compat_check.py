#!/usr/bin/env python3
"""Phase 1 compatibility spike for the CAS wrapper.

Runs inside the official backend image (no database, no startup):

    docker run --rm -v "$PWD/deploy/cas:/opt/cas:ro" \
      ghcr.io/vincentmakes/turbo-ea/backend:<tag> \
      python /opt/cas/tests/spike/compat_check.py

It proves the four mechanisms the design depends on, before any wrapper code is
written:

1. ``app.main:app`` imports and the real SSO config route exists.
2. A response-rewriting ASGI middleware can add ``proxy_logout_url``.
3. ``_issue_session`` sets the auth cookie on a ``RedirectResponse``.
4. Patching ``_set_auth_cookie`` / ``_clear_auth_cookie`` also sets/clears the
   ``turboea_signed_in`` marker, and ``_issue_session`` picks the patch up.
"""

from __future__ import annotations

import json
import sys
import uuid
from types import SimpleNamespace

RESULTS: list[dict[str, object]] = []


def record(name: str, fn) -> None:
    try:
        detail = fn()
        RESULTS.append({"check": name, "ok": True, "detail": detail})
    except Exception as exc:  # noqa: BLE001 - the spike reports, it does not raise
        RESULTS.append(
            {"check": name, "ok": False, "error": f"{type(exc).__name__}: {exc}"}
        )


class SsoConfigMiddleware:
    """Add ``proxy_logout_url`` to the SSO config JSON response."""

    def __init__(self, app, logout_url: str) -> None:
        self.app = app
        self.logout_url = logout_url

    async def __call__(self, scope, receive, send) -> None:
        if (
            scope["type"] != "http"
            or scope.get("method") != "GET"
            or scope.get("path") != "/api/v1/auth/sso/config"
        ):
            await self.app(scope, receive, send)
            return

        messages = []

        async def send_wrapper(message):
            messages.append(message)

        await self.app(scope, receive, send_wrapper)
        start = next(m for m in messages if m["type"] == "http.response.start")
        body = b"".join(
            m.get("body", b"") for m in messages if m["type"] == "http.response.body"
        )
        payload = json.loads(body.decode("utf-8"))
        payload["proxy_logout_url"] = self.logout_url
        new_body = json.dumps(payload).encode("utf-8")
        headers = [
            (key, value)
            for key, value in start["headers"]
            if key.lower() != b"content-length"
        ]
        headers.append((b"content-length", str(len(new_body)).encode("ascii")))
        await send(
            {"type": "http.response.start", "status": start["status"], "headers": headers}
        )
        await send({"type": "http.response.body", "body": new_body, "more_body": False})


def check_import_and_route() -> str:
    from app.main import app

    paths = list(app.openapi()["paths"])
    sso_paths = [path for path in paths if "sso" in path]
    assert "/api/v1/auth/sso/config" in sso_paths, (
        f"SSO config route not found; sso paths: {sso_paths!r}"
    )
    assert "/api/v1/auth/cas/login.html" not in paths, (
        "CAS route already registered unexpectedly"
    )
    return f"{len(paths)} documented paths; sso paths: {sso_paths}"


def check_middleware() -> str:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    mini = FastAPI()

    @mini.get("/api/v1/auth/sso/config")
    def config():
        return {"enabled": False, "registration_enabled": False, "proxy_auth": False}

    mini.add_middleware(
        SsoConfigMiddleware, logout_url="https://cas.example/sso/logout"
    )
    response = TestClient(mini).get("/api/v1/auth/sso/config")
    assert response.status_code == 200
    payload = response.json()
    assert payload["proxy_auth"] is False
    assert payload["proxy_logout_url"] == "https://cas.example/sso/logout"
    return "response rewritten; proxy_auth stays false"


def check_issue_session_redirect() -> str:
    from starlette.requests import Request
    from starlette.responses import RedirectResponse

    from app.api.v1 import auth as auth_mod

    user = SimpleNamespace(
        id=uuid.uuid4(),
        role="viewer",
        is_active=True,
        access_expires_at=None,
    )
    request = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/api/v1/auth/cas",
            "raw_path": b"/api/v1/auth/cas",
            "query_string": b"",
            "headers": [],
            "scheme": "http",
            "server": ("testserver", 80),
            "client": ("127.0.0.1", 12345),
        }
    )
    response = RedirectResponse("/inventory", status_code=302)
    auth_mod._issue_session(request, response, user)
    cookies = response.headers.getlist("set-cookie")
    assert response.status_code == 302
    assert any("access_token=" in cookie and "Path=/api" in cookie for cookie in cookies)
    return f"{len(cookies)} cookie header(s); status 302"


def check_cookie_patch() -> str:
    from fastapi import Response

    from app.api.v1 import auth as auth_mod
    from app.config import settings

    original_set = auth_mod._set_auth_cookie
    original_clear = auth_mod._clear_auth_cookie

    def patched_set(response, token: str, *, secure: bool) -> None:
        original_set(response, token, secure=secure)
        response.set_cookie(
            "turboea_signed_in",
            "1",
            path="/",
            httponly=False,
            secure=secure,
            samesite="lax",
            max_age=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        )

    def patched_clear(response, *, secure: bool) -> None:
        original_clear(response, secure=secure)
        response.delete_cookie(
            "turboea_signed_in",
            path="/",
            httponly=False,
            secure=secure,
            samesite="lax",
        )

    auth_mod._set_auth_cookie = patched_set
    auth_mod._clear_auth_cookie = patched_clear
    try:
        response = Response()
        auth_mod._set_auth_cookie(response, "token", secure=False)
        cookies = response.headers.getlist("set-cookie")
        assert any("turboea_signed_in=1" in c and "Path=/" in c for c in cookies)

        cleared = Response()
        auth_mod._clear_auth_cookie(cleared, secure=False)
        cleared_cookies = cleared.headers.getlist("set-cookie")
        assert any(
            "turboea_signed_in=" in c and "Path=/" in c for c in cleared_cookies
        )

        # _issue_session resolves _set_auth_cookie at call time, so the patch applies.
        user = SimpleNamespace(
            id=uuid.uuid4(), role="viewer", is_active=True, access_expires_at=None
        )
        from starlette.requests import Request
        from starlette.responses import RedirectResponse

        request = Request(
            {
                "type": "http",
                "method": "GET",
                "path": "/api/v1/auth/cas",
                "raw_path": b"/api/v1/auth/cas",
                "query_string": b"",
                "headers": [],
                "scheme": "http",
                "server": ("testserver", 80),
                "client": ("127.0.0.1", 12345),
            }
        )
        redirect = RedirectResponse("/", status_code=302)
        auth_mod._issue_session(request, redirect, user)
        assert any(
            "turboea_signed_in=1" in c
            for c in redirect.headers.getlist("set-cookie")
        )
    finally:
        auth_mod._set_auth_cookie = original_set
        auth_mod._clear_auth_cookie = original_clear
    return "set/clear marker works; _issue_session sees the patch"


def check_function_signatures() -> str:
    import inspect

    from app.api.v1 import auth as auth_mod

    issue = inspect.signature(auth_mod._issue_session)
    assert list(issue.parameters) == ["request", "response", "user"]
    block = inspect.signature(auth_mod._session_block)
    assert list(block.parameters) == ["user"]
    return "local-account session/block signatures match the design"


def main() -> int:
    record("import app.main + route", check_import_and_route)
    record("SSO config middleware", check_middleware)
    record("_issue_session on RedirectResponse", check_issue_session_redirect)
    record("auth cookie marker patch", check_cookie_patch)
    record("internal function signatures", check_function_signatures)

    print(json.dumps(RESULTS, indent=2, ensure_ascii=False))
    return 0 if all(item["ok"] for item in RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
