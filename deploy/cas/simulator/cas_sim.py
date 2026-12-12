#!/usr/bin/env python3
"""KIAM CAS 3.0 仿真器（单进程、标准库实现）。

用途：在没有真实 KIAM 的环境中验证 Turbo EA 的 CAS wrapper。

- CAS-1（默认 HTTPS :10443）：浏览器打开 ``/sso/login?service=...``；
  没有 TGC 时显示测试用户登录页，登录后设置 TGC 并 302 回
  ``service?ticket=ST-...``；已有 TGC 则直接签票。
- CAS-2（HTTP :27080）：backend 调 ``/sso/p3/serviceValidate``；校验
  ST 是否一次性、未过期、service 完全一致，然后返回 JSON attributes。
- 两个端口在同一个进程里共享内存票据表，模拟“两台 CAS 共享票据”。

这不是生产 CAS：只用于测试，没有指纹、国密、集群高可用。
"""

from __future__ import annotations

import argparse
import html
import json
import os
import secrets
import ssl
import threading
import time
from dataclasses import dataclass, field
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Iterable
from urllib.parse import parse_qs, urlsplit

TICKET_TTL_SECONDS = 60


@dataclass
class SimUser:
    username: str
    password: str
    attributes: dict[str, str] = field(default_factory=dict)


@dataclass
class Ticket:
    username: str
    service: str
    expires_at: float


class Registry:
    """共享的 TGC/ST 表；单进程内存实现。"""

    def __init__(self, users: Iterable[SimUser]) -> None:
        self.users = {user.username: user for user in users}
        self.sessions: dict[str, str] = {}   # TGC -> username
        self.tickets: dict[str, Ticket] = {}  # ST -> ticket
        self._lock = threading.Lock()

    def login(self, username: str, password: str) -> str | None:
        """校验测试用户密码，成功返回新的 TGC。"""
        user = self.users.get(username)
        if user is None or user.password != password:
            return None
        tgc = f"TGC-{secrets.token_urlsafe(24)}"
        with self._lock:
            self.sessions[tgc] = username
        return tgc

    def username_for_tgc(self, tgc: str | None) -> str | None:
        if not tgc:
            return None
        with self._lock:
            return self.sessions.get(tgc)

    def logout(self, tgc: str | None) -> None:
        """结束 CAS 会话（清 TGC）。"""
        if not tgc:
            return
        with self._lock:
            self.sessions.pop(tgc, None)

    def issue_ticket(self, tgc: str | None, service: str) -> str | None:
        """为已登录的 TGC 签发一次性 ST。"""
        username = self.username_for_tgc(tgc)
        if username is None:
            return None
        ticket = f"ST-{secrets.token_urlsafe(24)}"
        with self._lock:
            self.tickets[ticket] = Ticket(
                username=username,
                service=service,
                expires_at=time.time() + TICKET_TTL_SECONDS,
            )
        return ticket

    def validate_ticket(self, ticket: str, service: str) -> dict[str, str] | None:
        """校验 ST：存在、未过期、service 完全一致，然后删除（一次性）。"""
        with self._lock:
            entry = self.tickets.pop(ticket, None)
        if entry is None or entry.expires_at <= time.time():
            return None
        if entry.service != service:
            return None
        user = self.users.get(entry.username)
        if user is None:
            return None
        return {"USER_NAME": user.username, **user.attributes}

    def reset(self) -> None:
        with self._lock:
            self.sessions.clear()
            self.tickets.clear()


def default_users() -> list[SimUser]:
    """测试用户；ORG_ID 仅保留作旧版演示属性，A1 不使用角色映射。"""
    return [
        SimUser(
            "alice",
            "password",
            {
                "USER_ID": "sim-alice",
                "EMAIL": "alice@example.com",
                "LOGON_ACCOUNT": "alice",
                "USER_NAME": "Alice",
                "ORG_ID": "ORG1",
            },
        ),
        SimUser(
            "bob",
            "password",
            {
                "USER_ID": "sim-bob",
                "EMAIL": "bob@example.com",
                "LOGON_ACCOUNT": "bob",
                "USER_NAME": "Bob",
                "ORG_ID": "ORG2",
            },
        ),
        SimUser(
            "carol",
            "password",
            {
                "USER_ID": "sim-carol",
                "EMAIL": "carol@example.com",
                "LOGON_ACCOUNT": "carol",
                "USER_NAME": "Carol",
                "ORG_ID": "ORG2",
            },
        ),
    ]


class SimServer(ThreadingHTTPServer):
    daemon_threads = True
    registry: Registry
    service_allowlist: tuple[str, ...]
    test_api: bool
    control_token: str | None
    secure_cookies: bool = False


def _allowed_service(server: SimServer, service: str) -> bool:
    """service 白名单：空表示不限制（仅测试）；非空要求完全相等。"""
    return not server.service_allowlist or service in server.service_allowlist


def _redirect_with_ticket(service: str, ticket: str) -> str:
    separator = "&" if "?" in service else "?"
    return f"{service}{separator}ticket={ticket}"


class ControlMixin:
    """两个端口共用的控制 API 与简单响应工具。"""

    def _control(self):
        if not self.server.test_api:
            return self._send(404, "not found")
        if self.server.control_token:
            if self.headers.get("X-Sim-Token") != self.server.control_token:
                return self._send(403, "forbidden")
        if self.path.startswith("/__sim__/health"):
            return self._json(
                200, {"ok": True, "users": list(self.server.registry.users)}
            )
        if self.path.startswith("/__sim__/reset"):
            self.server.registry.reset()
            return self._json(200, {"ok": True})
        return self._send(404, "not found")

    def _send(self, status: int, text: str) -> None:
        payload = text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _json(self, status: int, value: dict) -> None:
        payload = json.dumps(value).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


class Cas1Handler(ControlMixin, BaseHTTPRequestHandler):
    """CAS-1：登录页、TGC、签发 ST。"""

    server: SimServer

    def log_message(self, *args):
        pass

    def _service(self) -> str:
        return (parse_qs(urlsplit(self.path).query).get("service") or [""])[0]

    def _tgc(self) -> str | None:
        raw = self.headers.get("Cookie")
        if not raw:
            return None
        jar = cookies.SimpleCookie(raw)
        morsel = jar.get("TGC")
        return morsel.value if morsel else None

    def _set_tgc(self, tgc: str) -> None:
        cookie = f"TGC={tgc}; Path=/; HttpOnly; SameSite=Lax"
        if self.server.secure_cookies:
            cookie += "; Secure"
        self.send_header("Set-Cookie", cookie)

    def _clear_tgc(self) -> None:
        cookie = "TGC=; Max-Age=0; Path=/; HttpOnly; SameSite=Lax"
        if self.server.secure_cookies:
            cookie += "; Secure"
        self.send_header("Set-Cookie", cookie)

    def do_GET(self):
        if self.path.startswith("/__sim__/"):
            return self._control()
        if self.path.startswith("/sso/logout"):
            self.server.registry.logout(self._tgc())
            service = self._service()
            if service:
                self.send_response(302)
                self._clear_tgc()
                self.send_header("Location", service)
                self.end_headers()
                return
            self.send_response(200)
            self._clear_tgc()
            body = b"<html><body><h1>CAS \xe4\xbc\x9a\xe8\xaf\x9d\xe5\xb7\xb2\xe7\xbb\x93\xe6\x9d\x9f</h1></body></html>"
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        service = self._service()
        if not service:
            return self._send(400, "missing service")
        if not _allowed_service(self.server, service):
            return self._send(400, "service not allowed")

        tgc = self._tgc()
        if self.server.registry.username_for_tgc(tgc):
            ticket = self.server.registry.issue_ticket(tgc, service)
            if ticket:
                self.send_response(302)
                self.send_header(
                    "Location", _redirect_with_ticket(service, ticket)
                )
                self.end_headers()
                return
        self._login_page(service)

    def do_POST(self):
        service = self._service()
        if not service:
            return self._send(400, "missing service")
        if not _allowed_service(self.server, service):
            return self._send(400, "service not allowed")
        length = int(self.headers.get("Content-Length", "0") or 0)
        body = self.rfile.read(length).decode("utf-8", "replace")
        form = parse_qs(body)
        username = (form.get("username") or [""])[0]
        password = (form.get("password") or [""])[0]
        tgc = self.server.registry.login(username, password)
        if tgc is None:
            return self._login_page(service, error="用户名或密码错误")
        ticket = self.server.registry.issue_ticket(tgc, service)
        if ticket is None:
            return self._send(500, "could not issue ticket")
        self.send_response(302)
        self._set_tgc(tgc)
        self.send_header("Location", _redirect_with_ticket(service, ticket))
        self.end_headers()

    def _login_page(self, service: str, error: str = "") -> None:
        users = "".join(
            f"<li><b>{html.escape(user.username)}</b> / password "
            f"({html.escape(user.attributes.get('ORG_ID', ''))})</li>"
            for user in self.server.registry.users.values()
        )
        error_html = f"<p style='color:#b91c1c'>{html.escape(error)}</p>" if error else ""
        body = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>CAS 仿真登录</title></head>
<body style="font-family:system-ui;max-width:32rem;margin:10vh auto">
<h1>KIAM CAS 仿真器</h1>
{error_html}
<form method="post" action="/sso/login?service={html.escape(service, quote=True)}">
  <p><label>用户名 <input name="username" value="alice"></label></p>
  <p><label>密码 <input name="password" type="password" value="password"></label></p>
  <p><button type="submit">登录并签发票据</button></p>
</form>
<p>测试用户：</p><ul>{users}</ul>
</body></html>"""
        payload = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

class Cas2Handler(ControlMixin, BaseHTTPRequestHandler):
    """CAS-2：serviceValidate；只实现 JSON。"""

    server: SimServer

    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path.startswith("/__sim__/"):
            return self._control()
        params = parse_qs(urlsplit(self.path).query)
        ticket = (params.get("ticket") or [""])[0]
        service = (params.get("service") or [""])[0]
        attributes = self.server.registry.validate_ticket(ticket, service)
        if attributes is None:
            body = {
                "serviceResponse": {
                    "authenticationFailure": {
                        "code": "INVALID_TICKET",
                        "description": "ticket not recognized, expired or service mismatch",
                    }
                }
            }
        else:
            body = {
                "serviceResponse": {
                    "authenticationSuccess": {
                        "user": attributes.get("LOGON_ACCOUNT", "user"),
                        "attributes": attributes,
                    }
                }
            }
        payload = json.dumps(body).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def make_server(
    handler,
    port: int,
    registry: Registry,
    *,
    allowlist: tuple[str, ...] = (),
    test_api: bool = False,
    control_token: str | None = None,
    cert: str | None = None,
    key: str | None = None,
) -> SimServer:
    server = SimServer(("0.0.0.0", port), handler)
    server.registry = registry
    server.service_allowlist = allowlist
    server.test_api = test_api
    server.control_token = control_token
    if cert and key:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(certfile=cert, keyfile=key)
        server.socket = context.wrap_socket(server.socket, server_side=True)
        server.secure_cookies = True
    return server


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cas1-port", type=int, default=int(os.getenv("SIM_CAS1_PORT", "10443")))
    parser.add_argument("--cas2-port", type=int, default=int(os.getenv("SIM_CAS2_PORT", "27080")))
    parser.add_argument("--cert", default=os.getenv("SIM_CAS1_CERT", "/certs/cert.pem"))
    parser.add_argument("--key", default=os.getenv("SIM_CAS1_KEY", "/certs/key.pem"))
    parser.add_argument(
        "--service-allowlist",
        default=os.getenv("SIM_SERVICE_ALLOWLIST", ""),
        help="comma-separated exact service URLs; empty = allow all (test only)",
    )
    parser.add_argument("--test-api", action="store_true", default=os.getenv("SIM_TEST_API") == "1")
    parser.add_argument("--control-token", default=os.getenv("SIM_CONTROL_TOKEN") or None)
    parser.add_argument(
        "--no-tls",
        action="store_true",
        help="serve CAS-1 over HTTP (unit tests only; not for browser E2E)",
    )
    args = parser.parse_args()

    registry = Registry(default_users())
    allowlist = tuple(
        item.strip() for item in args.service_allowlist.split(",") if item.strip()
    )
    cert = None if args.no_tls else args.cert
    key = None if args.no_tls else args.key

    cas1 = make_server(
        Cas1Handler,
        args.cas1_port,
        registry,
        allowlist=allowlist,
        test_api=args.test_api,
        control_token=args.control_token,
        cert=cert,
        key=key,
    )
    cas2 = make_server(
        Cas2Handler,
        args.cas2_port,
        registry,
        allowlist=allowlist,
        test_api=args.test_api,
        control_token=args.control_token,
    )
    threading.Thread(target=cas2.serve_forever, daemon=True).start()
    print(f"CAS-1 {'https' if cert else 'http'} :{args.cas1_port}")
    print(f"CAS-2 http  :{args.cas2_port}")
    print(f"service allowlist: {allowlist or 'ALL (test only)'}")
    try:
        cas1.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        cas1.server_close()
        cas2.shutdown()
        cas2.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
