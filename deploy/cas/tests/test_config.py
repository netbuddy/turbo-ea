"""Configuration parsing and validation tests."""

from __future__ import annotations

import unittest

from tests.support import valid_env
from turboea_cas import config


class TestSettings(unittest.TestCase):
    def test_valid_configuration_is_ready(self):
        settings = config.load_settings(valid_env())
        self.assertTrue(settings.ready)
        self.assertEqual(settings.allowed_domains, ("corp.local",))
        self.assertEqual(settings.email_attribute, "EMAIL")
        self.assertTrue(settings.state_in_service)

    def test_cas_required_defaults_off_and_can_be_enabled(self):
        self.assertFalse(config.load_settings(valid_env()).required)
        settings = config.load_settings(valid_env(TURBO_EA_CAS_REQUIRED="true"))
        self.assertTrue(settings.required)

    def test_state_in_service_can_be_disabled(self):
        settings = config.load_settings(
            valid_env(TURBO_EA_CAS_STATE_IN_SERVICE="false")
        )
        self.assertFalse(settings.state_in_service)

    def test_public_url_derives_the_fixed_service_url(self):
        settings = config.load_settings(valid_env())
        self.assertTrue(settings.ready, settings.errors)
        self.assertEqual(
            settings.service_url,
            "https://ea.example/api/v1/auth/cas/login.html",
        )

    def test_public_url_falls_back_to_turbo_ea_public_url(self):
        env = valid_env()
        env.pop("TURBO_EA_CAS_PUBLIC_URL")
        env["TURBO_EA_PUBLIC_URL"] = "https://ea.example"
        settings = config.load_settings(env)
        self.assertTrue(settings.ready, settings.errors)
        self.assertEqual(
            settings.service_url,
            "https://ea.example/api/v1/auth/cas/login.html",
        )

    def test_public_url_must_be_an_origin(self):
        for value in (
            "https://ea.example/api/v1/auth/cas",
            "https://ea.example?x=1",
            "https://ea.example#frag",
        ):
            with self.subTest(value=value):
                settings = config.load_settings(
                    valid_env(TURBO_EA_CAS_PUBLIC_URL=value)
                )
                self.assertFalse(settings.ready)
                self.assertTrue(
                    any("origin only" in error for error in settings.errors)
                )

    def test_old_service_url_is_reported(self):
        env = valid_env()
        env.pop("TURBO_EA_CAS_PUBLIC_URL")
        env["TURBO_EA_CAS_SERVICE_URL"] = (
            "https://ea.example/api/v1/auth/cas/login.html"
        )
        settings = config.load_settings(env)
        self.assertFalse(settings.ready)
        self.assertTrue(
            any("no longer supported" in error for error in settings.errors)
        )

    def test_missing_required_urls_disable_cas(self):
        settings = config.load_settings({})
        self.assertFalse(settings.ready)
        self.assertIn("CAS_LOGIN_URL is required", settings.errors)
        self.assertIn("CAS_VALIDATE_URL is required", settings.errors)
        self.assertIn(
            "TURBO_EA_CAS_PUBLIC_URL is required (or set TURBO_EA_PUBLIC_URL)",
            settings.errors,
        )
        self.assertIn("TURBO_EA_CAS_ALLOWED_DOMAINS is required", settings.errors)

    def test_empty_allowed_domains_is_an_error(self):
        settings = config.load_settings(valid_env(TURBO_EA_CAS_ALLOWED_DOMAINS=""))
        self.assertFalse(settings.ready)
        self.assertIn("TURBO_EA_CAS_ALLOWED_DOMAINS is required", settings.errors)

    def test_diag_token_is_optional(self):
        self.assertIsNone(config.load_settings(valid_env()).diag_token)
        settings = config.load_settings(
            valid_env(TURBO_EA_CAS_DIAG_TOKEN="debug-token")
        )
        self.assertEqual(settings.diag_token, "debug-token")

    def test_log_raw_defaults_off_and_can_be_enabled(self):
        self.assertFalse(config.load_settings(valid_env()).log_raw)
        settings = config.load_settings(valid_env(TURBO_EA_CAS_LOG_RAW="true"))
        self.assertTrue(settings.log_raw)

    def test_log_level_is_validated(self):
        settings = config.load_settings(valid_env(TURBO_EA_CAS_LOG_LEVEL="LOUD"))
        self.assertFalse(settings.ready)
        self.assertTrue(any("LOG_LEVEL" in error for error in settings.errors))


if __name__ == "__main__":
    unittest.main()
