"""Wrapper skeleton tests; run inside the official backend image.

They load the real ``app.main`` but never start its lifespan or touch the
database: the no-ticket branch and the state checks are pure, and the callback
test replaces ``CasClient`` with a fake.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from dataclasses import replace

import tests.support  # noqa: F401 - adds src/ to sys.path

os.environ.setdefault("CAS_LOGIN_URL", "https://cas.example:10443/sso/login")
os.environ.setdefault(
    "CAS_VALIDATE_URL", "http://cas2.example:27080/sso/p3/serviceValidate"
)
os.environ.setdefault("TURBO_EA_CAS_PUBLIC_URL", "https://ea.example")
os.environ.setdefault("CAS_LOGOUT_URL", "https://cas.example:10443/sso/logout")
os.environ.setdefault("TURBO_EA_CAS_ALLOWED_DOMAINS", "corp.local")
os.environ.setdefault("TURBO_EA_CAS_ENABLED", "true")
os.environ.setdefault(
    "TURBO_EA_CAS_LOG_DIR", tempfile.mkdtemp(prefix="cas-boot-test-logs-")
)

try:
    from turboea_cas import boot, routes
    from turboea_cas.errors import error_page
    from turboea_cas.middleware import SsoConfigMiddleware
    from turboea_cas.models import CasValidation
except Exception:  # noqa: BLE001 - skipped outside the backend image
    boot = None
    routes = None
    CasValidation = None


def header_list(headers, name: str):
    getter = getattr(headers, "get_list", None) or getattr(headers, "getlist")
    return getter(name)


def cookie_value(response, name: str) -> str | None:
    for header in header_list(response.headers, "set-cookie"):
        if header.startswith(f"{name}="):
            return header.split(";", 1)[0].split("=", 1)[1].strip('"')
    return None


@unittest.skipIf(boot is None, "requires the backend image (fastapi/app.main)")
class TestCasBoot(unittest.TestCase):
    def setUp(self):
        from fastapi.testclient import TestClient

        self.client = TestClient(boot.app)

    def test_no_ticket_redirects_to_cas_with_state_cookies(self):
        response = self.client.get(
            "/api/v1/auth/cas/login.html?next=/inventory", follow_redirects=False
        )
        self.assertEqual(response.status_code, 302)
        location = response.headers["location"]
        self.assertTrue(location.startswith(boot.runtime.settings.login_url))
        self.assertIn("service=", location)
        self.assertIn("state%3D", location)

        state = cookie_value(response, "cas_state")
        self.assertTrue(state)
        self.assertEqual(cookie_value(response, "cas_trace")[:2], "C-")
        for header in header_list(response.headers, "set-cookie"):
            self.assertIn("Path=/api/v1/auth/cas", header)
            self.assertIn("HttpOnly", header)
            self.assertIn("SameSite=lax", header)

    def test_prefetch_start_is_ignored(self):
        from types import SimpleNamespace

        events: list[tuple[str, dict]] = []
        original_logger = boot.runtime.logger
        boot.runtime.logger = SimpleNamespace(
            event=lambda name, **fields: events.append((name, fields))
        )
        try:
            prefetch = self.client.get(
                "/api/v1/auth/cas/login.html?next=/inventory",
                headers={"Sec-Purpose": "prefetch"},
            )
            normal = self.client.get(
                "/api/v1/auth/cas/login.html?next=/inventory", follow_redirects=False
            )
        finally:
            boot.runtime.logger = original_logger

        self.assertEqual(prefetch.status_code, 204)
        self.assertEqual(normal.status_code, 302)
        self.assertIn("cas.start.prefetch_ignored", [name for name, _ in events])
        ignored = dict(events)["cas.start.prefetch_ignored"]
        self.assertNotIn("trace_id", ignored)
        self.assertEqual(ignored["purpose"], "prefetch")
        self.assertIn("cas.start", [name for name, _ in events])

    def test_state_can_be_cookie_only(self):
        original = boot.runtime.settings
        boot.runtime.settings = replace(original, state_in_service=False)
        try:
            response = self.client.get(
                "/api/v1/auth/cas/login.html?next=/inventory", follow_redirects=False
            )
        finally:
            boot.runtime.settings = original
        self.assertEqual(response.status_code, 302)
        self.assertNotIn("state%3D", response.headers["location"])
        self.assertTrue(cookie_value(response, "cas_state"))

    def test_second_start_reuses_inflight_state(self):
        from types import SimpleNamespace

        events: list[tuple[str, dict]] = []
        original_logger = boot.runtime.logger
        boot.runtime.logger = SimpleNamespace(
            event=lambda name, **fields: events.append((name, fields))
        )
        try:
            first = self.client.get(
                "/api/v1/auth/cas/login.html?next=/inventory", follow_redirects=False
            )
            state = cookie_value(first, "cas_state")
            trace = cookie_value(first, "cas_trace")
            second = self.client.get(
                "/api/v1/auth/cas/login.html?next=/inventory",
                cookies={"cas_state": state, "cas_trace": trace},
                follow_redirects=False,
            )
        finally:
            boot.runtime.logger = original_logger

        self.assertEqual(second.status_code, 302)
        self.assertEqual(cookie_value(second, "cas_trace"), trace)
        self.assertIn("cas.start.reused", [name for name, _ in events])
        reused = dict(events)["cas.start.reused"]
        self.assertEqual(reused["trace_id"], trace)
        self.assertIsNotNone(boot.runtime.state.peek(state))

    def test_callback_without_state_is_rejected(self):
        response = self.client.get(
            "/api/v1/auth/cas/login.html?ticket=ST-without-state",
            follow_redirects=False,
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("参考号", response.text)
        self.assertIn("登录状态无效", response.text)

    def test_removed_paths_are_not_registered(self):
        for path in ("/api/v1/auth/cas", "/api/v1/auth/cas/index.html"):
            with self.subTest(path=path):
                response = self.client.get(path, follow_redirects=False)
                self.assertEqual(response.status_code, 404)

    def test_callback_validates_and_enters_local_login(self):
        start = self.client.get(
            "/api/v1/auth/cas/login.html?next=/inventory", follow_redirects=False
        )
        state = cookie_value(start, "cas_state")
        trace = cookie_value(start, "cas_trace")
        self.assertTrue(state and trace)

        calls: list[tuple[str, str]] = []
        provisioned: list[tuple[object, object]] = []

        class FakeClient:
            def __init__(self, settings):
                self.settings = settings

            async def validate(self, ticket: str, service_url: str):
                calls.append((ticket, service_url))
                return CasValidation(
                    success=True,
                    user="alice",
                    attributes={
                        "EMAIL": ["alice@corp.local"],
                    },
                )

        async def fake_finish(
            runtime,
            request,
            db,
            *,
            entry,
            validation,
            trace_id,
            ticket_id,
            secure,
        ):
            provisioned.append((entry, validation))
            return error_page(trace_id, "session_failed", 501)

        original_client = routes.CasClient
        original_finish = routes.finish_login
        routes.CasClient = FakeClient
        routes.finish_login = fake_finish
        try:
            response = self.client.get(
                "/api/v1/auth/cas/login.html",
                params={"ticket": "ST-123", "state": state},
                cookies={"cas_state": state, "cas_trace": trace},
                follow_redirects=False,
            )
        finally:
            routes.CasClient = original_client
            routes.finish_login = original_finish

        self.assertEqual(response.status_code, 501)
        self.assertIn("参考号", response.text)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], "ST-123")
        self.assertTrue(calls[0][1].endswith(state))
        self.assertEqual(len(provisioned), 1)
        self.assertEqual(provisioned[0][1].user, "alice")

        # The state is one-time; a replay is a state failure, not a new validation.
        replay = self.client.get(
            "/api/v1/auth/cas/login.html",
            params={"ticket": "ST-123", "state": state},
            cookies={"cas_state": state, "cas_trace": trace},
            follow_redirects=False,
        )
        self.assertEqual(replay.status_code, 400)

    def test_callback_logs_state_and_raw_debug_fields(self):
        from types import SimpleNamespace

        raw_response = (
            '{"serviceResponse":{"authenticationSuccess":'
            '{"user":"alice","attributes":{"EMAIL":["alice@corp.local"]}}}}'
        )
        events: list[tuple[str, dict]] = []
        original_settings = boot.runtime.settings
        original_logger = boot.runtime.logger
        boot.runtime.settings = replace(original_settings, log_raw=True)
        boot.runtime.logger = SimpleNamespace(
            event=lambda name, **fields: events.append((name, fields))
        )

        class FakeClient:
            def __init__(self, settings):
                self.settings = settings

            async def validate(self, ticket: str, service_url: str):
                return CasValidation(
                    success=True,
                    user="alice",
                    attributes={"EMAIL": ["alice@corp.local"]},
                    raw=raw_response,
                )

        async def fake_finish(*args, **kwargs):
            return error_page("C-test", "session_failed", 501)

        original_client = routes.CasClient
        original_finish = routes.finish_login
        routes.CasClient = FakeClient
        routes.finish_login = fake_finish
        try:
            start = self.client.get(
                "/api/v1/auth/cas/login.html?next=/inventory", follow_redirects=False
            )
            state = cookie_value(start, "cas_state")
            trace = cookie_value(start, "cas_trace")
            response = self.client.get(
                "/api/v1/auth/cas/login.html",
                params={"ticket": "ST-123", "state": state},
                cookies={"cas_state": state, "cas_trace": trace},
                follow_redirects=False,
            )
        finally:
            routes.CasClient = original_client
            routes.finish_login = original_finish
            boot.runtime.settings = original_settings
            boot.runtime.logger = original_logger

        self.assertEqual(response.status_code, 501)
        names = [name for name, _ in events]
        self.assertIn("cas.state.ok", names)
        callback = dict(events)["cas.callback"]
        self.assertEqual(callback["ticket"], "ST-123")
        self.assertIn("ticket_hash", callback)
        request = dict(events)["cas.validate.request"]
        self.assertEqual(request["ticket"], "ST-123")
        ok = dict(events)["cas.validate.ok"]
        self.assertEqual(ok["cas_response"], raw_response)

    def test_logout_middleware_logs_cas_logout_and_clears_cookie(self):
        from types import SimpleNamespace

        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from turboea_cas.middleware import LogoutLogMiddleware

        events: list[tuple[str, dict]] = []
        mini = FastAPI()

        @mini.post("/api/v1/auth/logout")
        async def logout():
            return {"ok": True}

        mini.add_middleware(
            LogoutLogMiddleware,
            logger=SimpleNamespace(
                event=lambda name, **fields: events.append((name, fields))
            ),
        )
        client = TestClient(mini)

        response = client.post(
            "/api/v1/auth/logout",
            headers={
                "Cookie": (
                    "cas_login_trace=C-0123456789abcdef; "
                    'cas_login_user="a***@corp.local"'
                )
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(events[0][0], "cas.logout")
        self.assertEqual(events[0][1]["login_trace_id"], "C-0123456789abcdef")
        self.assertEqual(events[0][1]["user"], "a***@corp.local")
        self.assertIn("cas.logout", [name for name, _ in events])
        set_cookies = response.headers.get_list("set-cookie")
        self.assertTrue(
            any(
                header.startswith(("cas_login_trace=;", "cas_login_user=;"))
                and "Path=/api" in header
                and "Max-Age=0" in header
                for header in set_cookies
            )
        )

        events.clear()
        client.post("/api/v1/auth/logout")
        self.assertEqual(events, [])

    def test_required_cas_makes_health_fail_when_unavailable(self):
        original_settings = boot.runtime.settings
        original_available = boot.runtime.available
        boot.runtime.settings = replace(original_settings, required=True)
        boot.runtime.available = False
        try:
            response = self.client.get("/api/health")
        finally:
            boot.runtime.settings = original_settings
            boot.runtime.available = original_available
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["cas"], "unavailable")

    def test_required_cas_leaves_health_alone_when_available(self):
        original_settings = boot.runtime.settings
        boot.runtime.settings = replace(original_settings, required=True)
        try:
            response = self.client.get("/api/health")
        finally:
            boot.runtime.settings = original_settings
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "ok")

    def test_required_cas_leaves_health_alone_when_disabled(self):
        original_settings = boot.runtime.settings
        original_available = boot.runtime.available
        boot.runtime.settings = replace(
            original_settings, required=True, enabled=False
        )
        boot.runtime.available = False
        try:
            response = self.client.get("/api/health")
        finally:
            boot.runtime.settings = original_settings
            boot.runtime.available = original_available
        self.assertEqual(response.status_code, 200)

    def test_disabled_route_returns_503(self):
        original = boot.runtime.available
        boot.runtime.available = False
        try:
            response = self.client.get(
                "/api/v1/auth/cas/login.html", follow_redirects=False
            )
        finally:
            boot.runtime.available = original
        self.assertEqual(response.status_code, 503)

    def test_cookie_marker_patch(self):
        from fastapi import Response

        from app.api.v1 import auth as auth_mod

        response = Response()
        auth_mod._set_auth_cookie(response, "token", secure=False)
        cookies = header_list(response.headers, "set-cookie")
        self.assertTrue(
            any(
                "turboea_signed_in=1" in header and "Path=/" in header
                for header in cookies
            )
        )

        cleared = Response()
        auth_mod._clear_auth_cookie(cleared, secure=False)
        self.assertTrue(
            any(
                "turboea_signed_in=" in header and "Path=/" in header
                for header in header_list(cleared.headers, "set-cookie")
            )
        )

    def test_sso_config_middleware_adds_logout_url(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        mini = FastAPI()

        @mini.get("/api/v1/auth/sso/config")
        def config():
            return {"enabled": False, "proxy_auth": False}

        mini.add_middleware(
            SsoConfigMiddleware, logout_url="https://cas.example/sso/logout"
        )
        response = TestClient(mini).get("/api/v1/auth/sso/config")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json()["proxy_logout_url"], "https://cas.example/sso/logout"
        )
        self.assertFalse(response.json()["proxy_auth"])

    def test_default_next_is_not_logged_as_rejected(self):
        from types import SimpleNamespace

        from starlette.requests import Request

        from turboea_cas.state import StateStore

        events: list[str] = []
        runtime = SimpleNamespace(
            settings=boot.runtime.settings,
            state=StateStore(),
            logger=SimpleNamespace(event=lambda name, **kwargs: events.append(name)),
        )
        request = Request(
            {
                "type": "http",
                "method": "GET",
                "path": "/api/v1/auth/cas/login.html",
                "raw_path": b"/api/v1/auth/cas/login.html",
                "query_string": b"next=/",
                "headers": [],
                "scheme": "http",
                "server": ("testserver", 80),
                "client": ("127.0.0.1", 12345),
            }
        )
        response = routes._start_login(runtime, request)
        self.assertEqual(response.status_code, 302)
        self.assertIn("cas.start", events)
        self.assertNotIn("cas.next.rejected", events)

    def test_unsafe_next_is_logged_as_rejected(self):
        from types import SimpleNamespace

        from starlette.requests import Request

        from turboea_cas.state import StateStore

        events: list[str] = []
        runtime = SimpleNamespace(
            settings=boot.runtime.settings,
            state=StateStore(),
            logger=SimpleNamespace(event=lambda name, **kwargs: events.append(name)),
        )
        request = Request(
            {
                "type": "http",
                "method": "GET",
                "path": "/api/v1/auth/cas/login.html",
                "raw_path": b"/api/v1/auth/cas/login.html",
                "query_string": b"next=//evil.example",
                "headers": [],
                "scheme": "http",
                "server": ("testserver", 80),
                "client": ("127.0.0.1", 12345),
            }
        )
        response = routes._start_login(runtime, request)
        self.assertEqual(response.status_code, 302)
        self.assertIn("cas.next.rejected", events)

    def test_error_page_escapes_the_trace(self):
        page = error_page("<script>alert(1)</script>", "invalid_ticket")
        self.assertNotIn("<script>", page.body.decode("utf-8"))
        self.assertIn("&lt;script&gt;", page.body.decode("utf-8"))
        self.assertIn("no-store", page.headers["cache-control"])


if __name__ == "__main__":
    unittest.main()
