"""URL construction and ``next`` validation tests."""

from __future__ import annotations

import unittest

from turboea_cas import urls


class TestUrls(unittest.TestCase):
    def test_validate_next(self):
        self.assertEqual(urls.validate_next("/inventory"), "/inventory")
        self.assertEqual(urls.validate_next(None), "/")
        self.assertEqual(urls.validate_next("//evil.example"), "/")
        self.assertEqual(urls.validate_next("https://evil.example"), "/")
        self.assertEqual(urls.validate_next("/\\evil"), "/")
        self.assertEqual(urls.validate_next("/api/v1/auth/cas/login.html"), "/")
        self.assertEqual(urls.validate_next("/api/v1/auth/cas/login.html?x=1"), "/")
        self.assertEqual(urls.validate_next("/a\nb"), "/")

    def test_service_and_login_url(self):
        service = urls.build_service_url(
            "https://ea.example/api/v1/auth/cas", "abc"
        )
        self.assertEqual(service, "https://ea.example/api/v1/auth/cas?state=abc")

        with_query = urls.build_service_url(
            "https://ea.example/api/v1/auth/cas?x=1", "abc"
        )
        self.assertEqual(
            with_query, "https://ea.example/api/v1/auth/cas?x=1&state=abc"
        )

        login = urls.build_login_url("https://cas.example/sso/login", service)
        self.assertTrue(login.startswith("https://cas.example/sso/login?service="))
        self.assertIn("https%3A%2F%2Fea.example", login)


if __name__ == "__main__":
    unittest.main()
