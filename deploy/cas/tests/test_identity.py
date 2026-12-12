"""Identity mapping tests: every local account is matched by verified email."""

from __future__ import annotations

import unittest

from tests.support import valid_env
from turboea_cas import config, identity, reasons
from turboea_cas.identity import CasIdentityError


class TestIdentity(unittest.TestCase):
    def setUp(self):
        self.settings = config.load_settings(valid_env())

    def test_email_is_normalized_and_identity_has_no_subject(self):
        result = identity.identity_from_attributes(
            self.settings,
            {
                "USER_ID": ["u1"],
                "EMAIL": ["Alice@Corp.Local"],
                "USER_NAME": ["Alice"],
                "LOGON_ACCOUNT": ["alice"],
            },
        )
        self.assertEqual(result.email, "alice@corp.local")
        self.assertEqual(result.display_name, "Alice")
        self.assertEqual(result.login_account, "alice")
        self.assertFalse(hasattr(result, "subject_id"))

    def test_subject_is_not_required(self):
        result = identity.identity_from_attributes(
            self.settings, {"EMAIL": ["alice@corp.local"]}
        )
        self.assertEqual(result.email, "alice@corp.local")
        self.assertEqual(result.login_account, "alice@corp.local")
        self.assertEqual(result.display_name, "alice")

    def test_display_name_falls_back_to_email_local_part(self):
        result = identity.identity_from_attributes(
            self.settings, {"EMAIL": ["alice@corp.local"]}
        )
        self.assertEqual(result.display_name, "alice")

    def test_missing_email_is_rejected(self):
        with self.assertRaises(CasIdentityError) as caught:
            identity.identity_from_attributes(self.settings, {"USER_ID": ["u1"]})
        self.assertEqual(caught.exception.reason, reasons.REASON_NO_EMAIL)

    def test_email_domain_is_enforced(self):
        with self.assertRaises(CasIdentityError) as caught:
            identity.identity_from_attributes(
                self.settings, {"EMAIL": ["a@evil.example"]}
            )
        self.assertEqual(caught.exception.reason, reasons.REASON_DOMAIN_REJECTED)

    def test_attribute_lookup_is_case_insensitive(self):
        result = identity.identity_from_attributes(
            self.settings, {"email": ["Alice@Corp.Local"]}
        )
        self.assertEqual(result.email, "alice@corp.local")


if __name__ == "__main__":
    unittest.main()
