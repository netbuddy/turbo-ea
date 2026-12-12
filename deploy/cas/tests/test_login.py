"""Local-account login tests（不需要真实数据库）。

覆盖：
- 成功：按规范化邮箱找到本地用户 → session_block → 成功审计 → 发 JWT；
- 找不到：不建号，302 回 /login，写失败审计；
- 停用/过期：403，且不发 JWT、不写成功审计；
- 身份映射失败：403，且不查数据库；
- 本地用户的 role/auth_provider 不被 CAS 修改。
"""

from __future__ import annotations

import os
import tempfile
import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import tests.support  # noqa: F401 - adds src/ to sys.path

os.environ.setdefault("CAS_LOGIN_URL", "https://cas.example:10443/sso/login")
os.environ.setdefault(
    "CAS_VALIDATE_URL", "http://cas2.example:27080/sso/p3/serviceValidate"
)
os.environ.setdefault("TURBO_EA_CAS_PUBLIC_URL", "https://ea.example")
os.environ.setdefault("TURBO_EA_CAS_ALLOWED_DOMAINS", "corp.local")
os.environ.setdefault("TURBO_EA_CAS_ENABLED", "true")
os.environ.setdefault(
    "TURBO_EA_CAS_LOG_DIR", tempfile.mkdtemp(prefix="cas-login-test-logs-")
)

try:
    from starlette.requests import Request

    from app.api.v1 import auth as auth_mod
    from turboea_cas import boot, login
    from turboea_cas.models import CasValidation
    from turboea_cas.state import StateEntry
except Exception:  # noqa: BLE001 - skipped outside the backend image
    boot = None
    login = None
    auth_mod = None


def make_request() -> "Request":
    return Request(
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


def make_entry() -> "StateEntry":
    return StateEntry(
        service_url="https://ea.example/api/v1/auth/cas?state=s1",
        next_path="/inventory",
        trace_id="C-test",
        expires_at=9_999_999_999,
    )


def make_validation() -> "CasValidation":
    return CasValidation(
        success=True,
        user="alice",
        attributes={
            "USER_ID": ["u1"],
            "EMAIL": ["Alice@Corp.Local"],
            "LOGON_ACCOUNT": ["alice"],
            "USER_NAME": ["Alice"],
        },
    )


def make_user(**overrides):
    values = {
        "id": uuid.uuid4(),
        "email": "alice@corp.local",
        "role": "viewer",
        "auth_provider": "local",
        "sso_subject_id": None,
        "is_active": True,
        "access_expires_at": None,
        "last_login": None,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


@unittest.skipIf(boot is None, "requires the backend image (fastapi/app.main)")
class TestLocalAccountLogin(unittest.IsolatedAsyncioTestCase):
    async def test_success_matches_local_user_and_issues_session(self):
        user = make_user()
        db = SimpleNamespace(
            scalar=AsyncMock(return_value=user),
            commit=AsyncMock(),
            add=Mock(),
        )
        order: list[str] = []
        audits: list[dict] = []

        def fake_block(candidate):
            order.append("block")
            self.assertIs(candidate, user)
            return None

        def fake_issue(request, response, candidate):
            order.append("issue")
            self.assertIs(candidate, user)
            response.set_cookie("access_token", "token")

        async def fake_audit(db, **kwargs):
            order.append("audit")
            audits.append(kwargs)

        with (
            patch.object(login.auth_mod, "_session_block", fake_block),
            patch.object(login.auth_mod, "_issue_session", fake_issue),
            patch.object(login.audit_log, "record", fake_audit),
        ):
            response = await login.finish_login(
                boot.runtime,
                make_request(),
                db,
                entry=make_entry(),
                validation=make_validation(),
                trace_id="C-test",
                ticket_id="ticket-hash",
                secure=False,
            )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["location"], "/inventory")
        self.assertIsNotNone(user.last_login)
        self.assertEqual(order, ["block", "audit", "issue"])
        self.assertEqual(audits[0]["action"], "auth.sso.succeeded")
        self.assertEqual(audits[0]["actor"], user)
        self.assertEqual(audits[0]["context"]["account"], "local")
        self.assertIsNone(audits[0].get("changes"))
        self.assertEqual(user.auth_provider, "local")
        self.assertIsNone(user.sso_subject_id)
        db.add.assert_not_called()
        # Matching is case-insensitive because registration may preserve the
        # local part while CAS always lower-cases the address.
        self.assertIn("lower", str(db.scalar.call_args.args[0]).lower())
        set_cookies = [
            value.decode("latin-1")
            for key, value in response.raw_headers
            if key.lower() == b"set-cookie"
        ]
        self.assertTrue(
            any(header.startswith("cas_login_trace=") for header in set_cookies)
        )
        self.assertTrue(any("Path=/api" in header for header in set_cookies))

    async def test_unknown_email_redirects_to_login_without_creating(self):
        db = SimpleNamespace(
            scalar=AsyncMock(return_value=None),
            commit=AsyncMock(),
            add=Mock(),
        )
        audits: list[dict] = []
        issue = Mock()

        async def fake_audit(db, **kwargs):
            audits.append(kwargs)

        with (
            patch.object(login.auth_mod, "_issue_session", issue),
            patch.object(login.audit_log, "record", fake_audit),
        ):
            response = await login.finish_login(
                boot.runtime,
                make_request(),
                db,
                entry=make_entry(),
                validation=make_validation(),
                trace_id="C-test",
                ticket_id="ticket-hash",
                secure=False,
            )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["location"], "/login")
        issue.assert_not_called()
        db.add.assert_not_called()
        self.assertEqual(audits[0]["action"], "auth.sso.failed")
        self.assertEqual(audits[0]["details"]["reason"], "no_account")
        self.assertEqual(db.commit.await_count, 1)

    async def test_inactive_user_is_rejected_before_audit_and_session(self):
        user = make_user(is_active=False)
        db = SimpleNamespace(scalar=AsyncMock(return_value=user), commit=AsyncMock())
        issue = Mock()
        audits: list[dict] = []

        def fake_block(candidate):
            return ("inactive", "Account disabled")

        async def fake_audit(db, **kwargs):
            audits.append(kwargs)

        with (
            patch.object(login.auth_mod, "_session_block", fake_block),
            patch.object(login.auth_mod, "_issue_session", issue),
            patch.object(login.audit_log, "record", fake_audit),
        ):
            response = await login.finish_login(
                boot.runtime,
                make_request(),
                db,
                entry=make_entry(),
                validation=make_validation(),
                trace_id="C-test",
                ticket_id="ticket-hash",
                secure=False,
            )

        self.assertEqual(response.status_code, 403)
        issue.assert_not_called()
        self.assertIsNone(user.last_login)
        self.assertEqual(audits[0]["action"], "auth.sso.failed")
        self.assertEqual(audits[0]["details"]["reason"], "inactive")
        self.assertEqual(db.commit.await_count, 1)

    async def test_expired_user_is_rejected_before_audit_and_session(self):
        user = make_user()
        db = SimpleNamespace(scalar=AsyncMock(return_value=user), commit=AsyncMock())
        issue = Mock()
        audits: list[dict] = []

        def fake_block(candidate):
            return ("expired", "Account access has expired")

        async def fake_audit(db, **kwargs):
            audits.append(kwargs)

        with (
            patch.object(login.auth_mod, "_session_block", fake_block),
            patch.object(login.auth_mod, "_issue_session", issue),
            patch.object(login.audit_log, "record", fake_audit),
        ):
            response = await login.finish_login(
                boot.runtime,
                make_request(),
                db,
                entry=make_entry(),
                validation=make_validation(),
                trace_id="C-test",
                ticket_id="ticket-hash",
                secure=False,
            )

        self.assertEqual(response.status_code, 403)
        issue.assert_not_called()
        self.assertIsNone(user.last_login)
        self.assertEqual(audits[0]["details"]["reason"], "expired")

    async def test_missing_email_is_rejected_without_database_lookup(self):
        db = SimpleNamespace(scalar=AsyncMock(), commit=AsyncMock())
        audits: list[dict] = []
        validation = CasValidation(
            success=True,
            user="alice",
            attributes={"USER_ID": ["u1"]},
        )

        async def fake_audit(db, **kwargs):
            audits.append(kwargs)

        with patch.object(login.audit_log, "record", fake_audit):
            response = await login.finish_login(
                boot.runtime,
                make_request(),
                db,
                entry=make_entry(),
                validation=validation,
                trace_id="C-test",
                ticket_id="ticket-hash",
                secure=False,
            )

        self.assertEqual(response.status_code, 403)
        db.scalar.assert_not_awaited()
        self.assertEqual(audits[0]["details"]["reason"], "no_email")

    async def test_session_issue_failure_returns_error_page(self):
        from fastapi import HTTPException

        user = make_user()
        db = SimpleNamespace(scalar=AsyncMock(return_value=user), commit=AsyncMock())
        audits: list[dict] = []

        def fake_issue(request, response, candidate):
            raise HTTPException(403, "Account disabled")

        async def fake_audit(db, **kwargs):
            audits.append(kwargs)

        with (
            patch.object(login.auth_mod, "_session_block", lambda user: None),
            patch.object(login.auth_mod, "_issue_session", fake_issue),
            patch.object(login.audit_log, "record", fake_audit),
        ):
            response = await login.finish_login(
                boot.runtime,
                make_request(),
                db,
                entry=make_entry(),
                validation=make_validation(),
                trace_id="C-test",
                ticket_id="ticket-hash",
                secure=False,
            )

        self.assertEqual(response.status_code, 403)
        self.assertEqual(audits[0]["action"], "auth.sso.succeeded")


if __name__ == "__main__":
    unittest.main()
