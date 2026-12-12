"""Static checks for the frontend nginx marker config.

The exempt locations (/login, /auth/, /portal/, /embed/) must serve the SPA
through the named `@spa` location. A direct `try_files ... /index.html`
fallback is an internal redirect into `location /`, where the missing marker
redirects the browser to CAS — which would break the local break-glass login.
"""

from __future__ import annotations

import unittest
from pathlib import Path

CONFIG = Path(__file__).resolve().parents[1] / "config" / "frontend-nginx.conf"


class TestFrontendNginxConfig(unittest.TestCase):
    def setUp(self):
        self.text = CONFIG.read_text(encoding="utf-8")

    def test_login_uses_named_spa_location(self):
        start = self.text.index("location = /login {")
        end = self.text.index("}", start)
        block = self.text[start:end]
        self.assertIn("try_files $uri $uri/ @spa;", block)
        self.assertNotIn("/index.html", block)

    def test_public_locations_use_named_spa_location(self):
        for path in ("/auth/", "/portal/", "/embed/"):
            start = self.text.index(f"location ^~ {path} {{")
            end = self.text.index("}", start)
            block = self.text[start:end]
            self.assertIn("try_files $uri $uri/ @spa;", block, path)
            self.assertNotIn("/index.html", block, path)

    def test_named_spa_location_serves_index_without_marker(self):
        start = self.text.index("location @spa {")
        end = self.text.index("}", start)
        block = self.text[start:end]
        self.assertIn("try_files /index.html =404;", block)

    def test_root_redirects_without_marker(self):
        start = self.text.index("location / {")
        end = self.text.index("\n    }", start)
        block = self.text[start:end]
        self.assertIn("$cookie_turboea_signed_in", block)
        self.assertIn("return 302 /api/v1/auth/cas/login.html?next=$uri;", block)

    def test_redirects_are_relative_to_the_edge_host(self):
        # The frontend listens on 8080 internally; an absolute redirect would
        # point the browser at host:8080, which is not published.
        self.assertIn("absolute_redirect off;", self.text)


if __name__ == "__main__":
    unittest.main()
