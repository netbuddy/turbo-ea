"""CAS 仿真器的纯标准库测试：票据表 + CAS-1/CAS-2 HTTP 流程。"""

from __future__ import annotations

import http.client
import sys
import threading
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "simulator"))

import cas_sim  # noqa: E402


class TestRegistry(unittest.TestCase):
    def test_login_ticket_is_one_time_and_service_bound(self):
        registry = cas_sim.Registry(cas_sim.default_users())
        self.assertIsNone(registry.login("alice", "wrong"))
        tgc = registry.login("alice", "password")
        self.assertTrue(tgc)

        ticket = registry.issue_ticket(tgc, "http://app.example/cas")
        self.assertTrue(ticket)
        # 错误 service 会消费掉票据（与真实 CAS 一样）。
        self.assertIsNone(registry.validate_ticket(ticket, "http://evil/cas"))

        ticket = registry.issue_ticket(tgc, "http://app.example/cas")
        attributes = registry.validate_ticket(ticket, "http://app.example/cas")
        self.assertEqual(attributes["EMAIL"], "alice@example.com")
        self.assertIsNone(
            registry.validate_ticket(ticket, "http://app.example/cas")
        )

    def test_reset_clears_sessions_and_tickets(self):
        registry = cas_sim.Registry(cas_sim.default_users())
        tgc = registry.login("alice", "password")
        ticket = registry.issue_ticket(tgc, "http://app.example/cas")
        registry.reset()
        self.assertIsNone(registry.username_for_tgc(tgc))
        self.assertIsNone(registry.validate_ticket(ticket, "http://app.example/cas"))


class TestHttpFlow(unittest.TestCase):
    def setUp(self):
        self.service = "http://app.example/cas"
        self.registry = cas_sim.Registry(cas_sim.default_users())
        self.cas1 = cas_sim.make_server(
            cas_sim.Cas1Handler,
            0,
            self.registry,
            allowlist=(self.service,),
            test_api=True,
        )
        self.cas2 = cas_sim.make_server(
            cas_sim.Cas2Handler, 0, self.registry, test_api=True
        )
        self.threads = [
            threading.Thread(target=self.cas1.serve_forever, daemon=True),
            threading.Thread(target=self.cas2.serve_forever, daemon=True),
        ]
        for thread in self.threads:
            thread.start()
        self.cas1_port = self.cas1.server_address[1]
        self.cas2_port = self.cas2.server_address[1]

    def tearDown(self):
        for server in (self.cas1, self.cas2):
            server.shutdown()
            server.server_close()

    def _get(self, port, path, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        conn.request("GET", path, headers=headers or {})
        response = conn.getresponse()
        body = response.read().decode("utf-8", "replace")
        headers = response.getheaders()
        conn.close()
        return response.status, headers, body

    def test_login_form_post_and_validate(self):
        status, _, body = self._get(
            self.cas1_port, f"/sso/login?service={self.service}"
        )
        self.assertEqual(status, 200)
        self.assertIn("CAS 仿真", body)

        conn = http.client.HTTPConnection("127.0.0.1", self.cas1_port, timeout=10)
        conn.request(
            "POST",
            f"/sso/login?service={self.service}",
            body="username=alice&password=password",
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        response = conn.getresponse()
        response.read()
        location = response.getheader("Location")
        set_cookies = [
            value for key, value in response.getheaders() if key.lower() == "set-cookie"
        ]
        conn.close()
        self.assertEqual(response.status, 302)
        self.assertIn("ticket=ST-", location)
        tgc = next(
            (
                cookie.split(";", 1)[0].split("=", 1)[1]
                for cookie in set_cookies
                if cookie.startswith("TGC=")
            ),
            None,
        )
        self.assertTrue(tgc)

        ticket = parse_qs(urlsplit(location).query)["ticket"][0]
        status, _, body = self._get(
            self.cas2_port,
            f"/sso/p3/serviceValidate?format=json&service={self.service}&ticket={ticket}",
        )
        self.assertEqual(status, 200)
        self.assertIn("authenticationSuccess", body)
        self.assertIn("alice@example.com", body)

        # 已用过的 ST 必须失败。
        status, _, body = self._get(
            self.cas2_port,
            f"/sso/p3/serviceValidate?format=json&service={self.service}&ticket={ticket}",
        )
        self.assertEqual(status, 200)
        self.assertIn("authenticationFailure", body)

    def test_existing_tgc_issues_ticket_directly(self):
        tgc = self.registry.login("alice", "password")
        status, headers, _ = self._get(
            self.cas1_port,
            f"/sso/login?service={self.service}",
            headers={"Cookie": f"TGC={tgc}"},
        )
        self.assertEqual(status, 302)
        location = dict(headers)["Location"]
        self.assertIn("ticket=ST-", location)

    def test_logout_clears_tgc(self):
        tgc = self.registry.login("alice", "password")
        status, headers, _ = self._get(
            self.cas1_port, "/sso/logout", headers={"Cookie": f"TGC={tgc}"}
        )
        self.assertEqual(status, 200)
        cleared = [
            value for key, value in headers if key.lower() == "set-cookie"
        ]
        self.assertTrue(any(value.startswith("TGC=;") for value in cleared))

        # 旧 TGC 已失效：再访问登录入口应回到登录页，而不是直接签票。
        status, _, body = self._get(
            self.cas1_port,
            f"/sso/login?service={self.service}",
            headers={"Cookie": f"TGC={tgc}"},
        )
        self.assertEqual(status, 200)
        self.assertIn("CAS 仿真", body)

    def test_service_not_in_allowlist_is_rejected(self):
        status, _, _ = self._get(
            self.cas1_port, "/sso/login?service=http://evil.example/cas"
        )
        self.assertEqual(status, 400)


if __name__ == "__main__":
    unittest.main()
