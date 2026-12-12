#!/usr/bin/env python3
"""Repeatable CAS login E2E: backend + simulator + Postgres.

Used by ``.github/workflows/cas-tests.yml`` and runnable locally:

    python3 deploy/cas/tests/e2e_login.py

It expects:
- Turbo EA wrapper on http://127.0.0.1:8000;
- CAS simulator on http://127.0.0.1:10443 (CAS-1, --no-tls) and
  http://127.0.0.1:27080 (CAS-2);
- TURBO_EA_CAS_STATE_IN_SERVICE=false, so the simulator's exact service
  allowlist matches the registered service URL.

The test creates ``alice@example.com`` as a local Turbo EA user first (the
first-user bootstrap registration), then proves CAS only *matches* that local
account and never creates one. ``bob@example.com`` is a valid CAS user with no
local Turbo EA account: CAS must send him to ``/login``, not create him.
"""

from __future__ import annotations

import http.client
import json
import os
import ssl
import sys
from urllib.parse import parse_qs, quote, urlencode, urlsplit


def host_port(value: str) -> tuple[str, int]:
    host, _, port = value.rpartition(":")
    return host, int(port)


BACKEND = host_port(os.getenv("CAS_E2E_BACKEND", "127.0.0.1:8000"))
CAS1 = host_port(os.getenv("CAS_E2E_CAS1", "127.0.0.1:10443"))
SERVICE = os.getenv(
    "CAS_E2E_SERVICE", "http://127.0.0.1:8000/api/v1/auth/cas/login.html"
)
CAS1_TLS = os.getenv("CAS_E2E_CAS1_TLS") == "1"
BACKEND_TLS = os.getenv("CAS_E2E_BACKEND_TLS") == "1"


def request(
    host,
    method: str,
    path: str,
    *,
    body: str | None = None,
    headers=None,
    tls: bool = False,
):
    if tls:
        conn = http.client.HTTPSConnection(
            *host, timeout=30, context=ssl._create_unverified_context()
        )
    else:
        conn = http.client.HTTPConnection(*host, timeout=30)
    conn.request(method, path, body=body, headers=headers or {})
    response = conn.getresponse()
    response_body = response.read()
    response_headers = response.getheaders()
    status = response.status
    location = response.getheader("Location")
    conn.close()
    return status, response_headers, response_body, location


def cookie(headers, name: str) -> str | None:
    for key, value in headers:
        if key.lower() == "set-cookie" and value.startswith(name + "="):
            return value.split(";", 1)[0].split("=", 1)[1].strip('"')
    return None


def register_local_alice() -> None:
    """Create the first local admin. CAS must match, never create, this user."""
    payload = json.dumps(
        {
            "email": "alice@example.com",
            "display_name": "Alice",
            "password": "AlicePass123",
        }
    ).encode("utf-8")
    status, _, body, _ = request(
        BACKEND,
        "POST",
        "/api/v1/auth/register",
        body=payload.decode("utf-8"),
        headers={"Content-Type": "application/json"},
        tls=BACKEND_TLS,
    )
    # A re-run against the same database is allowed; a fresh CI database is not.
    if status == 400 and b"already registered" in body:
        return
    if status == 403:
        # Registration is closed on an already-provisioned target; prove the
        # same test account can still sign in locally before continuing.
        status, _, body, _ = request(
            BACKEND,
            "POST",
            "/api/v1/auth/login",
            body=json.dumps(
                {"email": "alice@example.com", "password": "AlicePass123"}
            ),
            headers={"Content-Type": "application/json"},
            tls=BACKEND_TLS,
        )
        assert status == 200, (status, body[:300])
        return
    assert status == 200, (status, body[:300])


def start_cas() -> tuple[str, str]:
    status, headers, _, location = request(
        BACKEND, "GET", "/api/v1/auth/cas/login.html?next=/inventory", tls=BACKEND_TLS
    )
    assert status == 302, (status, location)
    state = cookie(headers, "cas_state")
    trace = cookie(headers, "cas_trace")
    assert state and trace, (state, trace)
    return state, trace


def cas_ticket(username: str) -> str:
    cas_path = "/sso/login?service=" + quote(SERVICE, safe="")
    status, _, _, cas_location = request(
        CAS1,
        "POST",
        cas_path,
        body=f"username={quote(username)}&password=password",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        tls=CAS1_TLS,
    )
    assert status == 302, (status, cas_location)
    ticket = (parse_qs(urlsplit(cas_location).query).get("ticket") or [None])[0]
    assert ticket and ticket.startswith("ST-"), ticket
    return ticket


def callback(state: str, trace: str, ticket: str):
    callback_path = "/api/v1/auth/cas/login.html?" + urlencode(
        {"ticket": ticket, "state": state}
    )
    return request(
        BACKEND,
        "GET",
        callback_path,
        headers={"Cookie": f"cas_state={state}; cas_trace={trace}"},
        tls=BACKEND_TLS,
    )


def main() -> int:
    # 0. Bootstrap one local admin; after this, CAS has an account to match.
    register_local_alice()

    # 1. alice: CAS verifies, wrapper matches the existing local user, issues JWT.
    state, trace = start_cas()
    status, headers, body, location = callback(state, trace, cas_ticket("alice"))
    assert status == 302, (status, body[:300])
    assert location == "/inventory", location
    assert cookie(headers, "access_token"), "missing access_token"
    assert cookie(headers, "turboea_signed_in") == "1"

    # 2. bob: valid CAS identity, but no local Turbo EA account. The wrapper
    #    must not create one; it sends the browser to the default login page.
    state, trace = start_cas()
    status, headers, body, location = callback(state, trace, cas_ticket("bob"))
    assert status == 302, (status, body[:300])
    assert location == "/login", location
    assert cookie(headers, "access_token") is None, "bob must not get a session"

    print("E2E OK: local alice auto-login; unknown bob -> /login; no auto-create")
    return 0


if __name__ == "__main__":
    sys.exit(main())
