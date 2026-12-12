#!/usr/bin/env python3
"""KIAM CAS probe — the Python equivalent of the customer's sample JSP.

This is a **developer tool**, not part of the wrapper. It runs on a machine that
can reach both CAS servers, listens on the port in ``--service``, and prints the
CAS-2 response so the operator can confirm attribute names, ``EMAIL`` and
``format=json``.

    browser  <--HTTP-->  this script  <--HTTP-->  CAS server

Flow:

    GET SERVICE without ?ticket=...  -> 302 to CAS_LOGIN_URL?service=SERVICE
    GET SERVICE with    ?ticket=...  -> GET serviceValidate, print the body

``SERVICE`` must be the URL where **this script** is reachable, because CAS sends
the browser back to it. Examples:

    --service http://172.18.3.99:8765/login.jsp   -> listens on 8765
    --service http://turboea.com/login.jsp        -> listens on 80 (root)

Values that look like PII are masked by default; pass ``--raw`` only in a test
environment when you need the exact bytes.
"""

from __future__ import annotations

import argparse
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

SENSITIVE_ATTRIBUTES = {
    "EMAIL",
    "USER_NAME",
    "LOGON_ACCOUNT",
    "LOGIN_ACCOUNT",
    "USER_ID",
    "ORG_ID",
    "ORG_NO",
    "ORG_USER_STATUS",
}
_MASK = "***"


def _mask_json(value):
    if isinstance(value, dict):
        return {
            key: (_MASK if key.upper() in SENSITIVE_ATTRIBUTES else _mask_json(item))
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_mask_json(item) for item in value]
    return value


def redact_body(body: str) -> str:
    """Mask attribute values in a JSON or XML CAS response."""
    try:
        parsed = json.loads(body)
    except json.JSONDecodeError:
        pass
    else:
        return json.dumps(_mask_json(parsed), ensure_ascii=False, indent=2)

    # XML: <cas:EMAIL>value</cas:EMAIL> or <EMAIL>value</EMAIL>
    for name in SENSITIVE_ATTRIBUTES:
        pattern = re.compile(
            rf"(<(?:cas:)?{name}[^>]*>)(.*?)(</(?:cas:)?{name}>)",
            re.IGNORECASE | re.DOTALL,
        )
        body = pattern.sub(rf"\1{_MASK}\3", body)
    return body


def redact_url(url: str) -> str:
    return re.sub(r"([?&]ticket=)[^&]*", r"\1" + _MASK, url)


class Handler(BaseHTTPRequestHandler):
    service: str
    login_url: str
    validate_url: str
    raw: bool
    fmt: str

    def log_message(self, *args):
        pass

    def do_GET(self) -> None:
        # String ticket = request.getParameter("ticket");
        ticket = (
            urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).get("ticket")
            or [""]
        )[0].strip()

        # if (ticket == null || ticket.trim().equals("")) response.sendRedirect(url);
        if not ticket:
            self.send_response(302)
            self.send_header("Location", self.login_url)
            self.end_headers()
            return

        # String url2 = "...serviceValidate?format=json&service=...&ticket=" + ticket;
        query = urllib.parse.urlencode(
            {"format": self.fmt, "service": self.service, "ticket": ticket}
        )
        separator = "&" if urllib.parse.urlsplit(self.validate_url).query else "?"
        url = f"{self.validate_url}{separator}{query}"
        print(f"GET {redact_url(url)}")

        # String rs = HttpClientUtil.get(url2);
        try:
            with urllib.request.urlopen(url, timeout=10) as response:
                print(f"HTTP {response.status}")
                body = response.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            print(f"HTTP {exc.code}")
            body = exc.read().decode("utf-8", "replace")
        except urllib.error.URLError as exc:
            print(f"ERROR {exc.reason}")
            self.send_response(502)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(f"CAS-2 unreachable: {exc.reason}\n".encode())
            return

        # out.println(rs);
        print(body if self.raw else redact_body(body))

        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write((body if self.raw else redact_body(body)).encode("utf-8"))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--service",
        default="http://127.0.0.1:8765/login.jsp",
        help="URL where this probe is reachable (must be http://)",
    )
    parser.add_argument(
        "--cas-login",
        default="https://ssl.xxx.net:10443/sso/login",
        help="CAS-1 /sso/login URL",
    )
    parser.add_argument(
        "--cas-validate",
        default="http://172.18.3.xxx:27080/sso/p3/serviceValidate",
        help="CAS-2 serviceValidate URL",
    )
    parser.add_argument("--format", default="json", choices=["json", "xml"])
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument(
        "--raw", action="store_true", help="print unmasked CAS response (test only)"
    )
    args = parser.parse_args()

    parts = urllib.parse.urlsplit(args.service)
    if parts.scheme != "http":
        print("--service must be an http:// URL (this probe does not terminate TLS)")
        return 1
    port = parts.port or 80

    Handler.service = args.service
    Handler.login_url = (
        f"{args.cas_login}{'&' if '?' in args.cas_login else '?'}"
        f"service={urllib.parse.quote(args.service, safe='')}"
    )
    Handler.validate_url = args.cas_validate
    Handler.raw = args.raw
    Handler.fmt = args.format

    server = HTTPServer((args.host, port), Handler)
    print(f"service : {args.service}")
    print(f"CAS-1   : {Handler.login_url}")
    print(f"CAS-2   : {args.cas_validate}")
    print(f"listening on {args.host}:{port}")
    print("open the service URL in a browser; the CAS-2 body is printed here")
    if not args.raw:
        print("PII values are masked; pass --raw in a test environment to see them")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
