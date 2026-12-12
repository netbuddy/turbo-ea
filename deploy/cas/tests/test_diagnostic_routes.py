"""Diagnostics endpoint access tests; no database or real CAS needed."""

from __future__ import annotations

import json
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import tests.support  # noqa: F401 - adds src/ to sys.path

try:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api.deps import get_db
    from turboea_cas import boot
    from turboea_cas.diagnostic_page import dashboard_page
    from turboea_cas.diagnostic_routes import make_diagnostics_router
except Exception:  # noqa: BLE001 - skipped outside the backend image
    boot = None
    make_diagnostics_router = None


@unittest.skipIf(boot is None, "requires the backend image (fastapi/app.main)")
class TestDiagnosticRoutes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="cas-diag-route-test-")
        log_dir = Path(self.tmp.name)
        (log_dir / "cas.log").write_text(
            json.dumps(
                {
                    "ts": "2026-12-09T10:00:00.000Z",
                    "level": "WARNING",
                    "event": "cas.account.missing",
                    "trace_id": "C-0123456789abcdef",
                }
            )
            + "\n",
            encoding="utf-8",
        )
        settings = replace(
            boot.runtime.settings,
            diag_token="debug-token",
            log_dir=str(log_dir),
        )
        runtime = replace(boot.runtime, settings=settings)
        app = FastAPI()
        app.include_router(make_diagnostics_router(runtime))
        self.app = app
        self.runtime = runtime
        self.client = TestClient(app)

    def tearDown(self):
        self.tmp.cleanup()

    def test_requires_auth_or_token(self):
        self.assertEqual(
            self.client.get("/api/v1/auth/cas/diagnostics").status_code, 401
        )
        self.assertEqual(
            self.client.get(
                "/api/v1/auth/cas/diagnostics",
                headers={"X-CAS-Diag-Token": "wrong"},
            ).status_code,
            401,
        )

    def test_browser_login_page_and_cookie(self):
        page = self.client.get(
            "/api/v1/auth/cas/diagnostics",
            headers={"Accept": "text/html"},
        )
        self.assertEqual(page.status_code, 200)
        self.assertIn("CAS 诊断登录", page.text)

        login = self.client.post(
            "/api/v1/auth/cas/diagnostics/login",
            data={"token": "debug-token"},
            follow_redirects=False,
        )
        self.assertEqual(login.status_code, 303)
        self.assertIn("cas_diag_token=", login.headers.get("set-cookie", ""))

        dashboard = self.client.get(
            "/api/v1/auth/cas/diagnostics",
            headers={"Accept": "text/html"},
        )
        self.assertEqual(dashboard.status_code, 200)
        self.assertIn("CAS 诊断", dashboard.text)
        self.assertIn("查询日志", dashboard.text)
        self.assertIn("traceRows", dashboard.text)
        self.assertIn("CAS 返回数据", dashboard.text)
        self.assertIn("casReturnBody", dashboard.text)
        self.assertIn("UTC+8", dashboard.text)
        self.assertIn(
            "script-src 'nonce-", dashboard.headers["content-security-policy"]
        )
        self.assertIn(
            "connect-src 'self'", dashboard.headers["content-security-policy"]
        )

        logs = self.client.get(
            "/api/v1/auth/cas/diagnostics/logs?level=WARNING",
            headers={"Accept": "application/json"},
        )
        self.assertEqual(logs.status_code, 200)

    def test_dashboard_shows_raw_warning_when_enabled(self):
        original = self.runtime.settings
        self.runtime.settings = replace(original, log_raw=True)
        try:
            page = self.client.get(
                "/api/v1/auth/cas/diagnostics",
                headers={
                    "Accept": "text/html",
                    "X-CAS-Diag-Token": "debug-token",
                },
            )
        finally:
            self.runtime.settings = original

        self.assertEqual(page.status_code, 200)
        self.assertIn('id="rawWarning"', page.text)
        self.assertNotIn('id="rawWarning" hidden', page.text)

    def test_dashboard_escapes_summary_json_for_script_context(self):
        page = dashboard_page(
            {"login_host": "</script><script>alert(1)</script>", "log_raw": False}
        )
        text = page.body.decode("utf-8")
        self.assertNotIn("</script><script>alert(1)", text)
        self.assertIn(r"\u003c/script>", text)

    def test_browser_login_rejects_wrong_token(self):
        response = self.client.post(
            "/api/v1/auth/cas/diagnostics/login",
            data={"token": "wrong"},
            follow_redirects=False,
        )
        self.assertEqual(response.status_code, 401)
        self.assertIn("诊断 token 不正确", response.text)

    def test_trace_merges_audit_rows_and_labels_sources(self):
        audit_row = SimpleNamespace(
            created_at=datetime(2026, 12, 9, 10, 0, 1, tzinfo=timezone.utc),
            action="auth.sso.failed",
            outcome="failure",
            subject_email="bob@example.com",
            actor_email=None,
            ip="192.0.2.10",
            details={
                "reason": "no_account",
                "context": {"trace_id": "C-0123456789abcdef"},
            },
        )

        class FakeDb:
            async def scalars(self, statement):
                return SimpleNamespace(all=lambda: [audit_row])

        async def override_db():
            yield FakeDb()

        self.app.dependency_overrides[get_db] = override_db
        try:
            trace = self.client.get(
                "/api/v1/auth/cas/diagnostics/trace/C-0123456789abcdef",
                headers={"X-CAS-Diag-Token": "debug-token"},
            )
        finally:
            self.app.dependency_overrides.clear()

        self.assertEqual(trace.status_code, 200)
        payload = trace.json()
        self.assertEqual(payload["sources"], {"cas.log": 1, "audit_log": 1})
        self.assertEqual(
            [entry["source"] for entry in payload["entries"]],
            ["cas.log", "audit_log"],
        )
        self.assertEqual(payload["entries"][1]["event"], "auth.sso.failed")
        self.assertEqual(payload["entries"][1]["user"], "bob@example.com")

    def test_trace_still_returns_cas_log_when_audit_query_fails(self):
        class BrokenDb:
            async def scalars(self, statement):
                raise RuntimeError("audit table unavailable")

        async def override_db():
            yield BrokenDb()

        self.app.dependency_overrides[get_db] = override_db
        try:
            trace = self.client.get(
                "/api/v1/auth/cas/diagnostics/trace/C-0123456789abcdef",
                headers={"X-CAS-Diag-Token": "debug-token"},
            )
        finally:
            self.app.dependency_overrides.clear()

        self.assertEqual(trace.status_code, 200)
        payload = trace.json()
        self.assertEqual(payload["audit_error"], "RuntimeError")
        self.assertEqual(payload["sources"], {"cas.log": 1, "audit_log": 0})
        self.assertEqual(payload["entries"][0]["event"], "cas.account.missing")

    def test_token_allows_summary_and_logs(self):
        headers = {"X-CAS-Diag-Token": "debug-token"}
        summary = self.client.get("/api/v1/auth/cas/diagnostics", headers=headers)
        self.assertEqual(summary.status_code, 200)
        self.assertEqual(summary.headers["cache-control"], "no-store")
        self.assertTrue(summary.json()["available"])
        self.assertIn("login_port", summary.json())
        self.assertIn("validate_port", summary.json())

        logs = self.client.get(
            "/api/v1/auth/cas/diagnostics/logs?level=WARNING",
            headers=headers,
        )
        self.assertEqual(logs.status_code, 200)
        self.assertEqual(logs.json()["entries"][0]["event"], "cas.account.missing")

        trace = self.client.get(
            "/api/v1/auth/cas/diagnostics/trace/C-0123456789abcdef",
            headers=headers,
        )
        self.assertEqual(trace.status_code, 200)
        self.assertEqual(trace.json()["trace_id"], "C-0123456789abcdef")


if __name__ == "__main__":
    unittest.main()
