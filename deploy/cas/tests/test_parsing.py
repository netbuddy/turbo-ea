"""CAS-2 JSON parsing tests."""

from __future__ import annotations

import json
import unittest

from turboea_cas import parsing
from turboea_cas.parsing import CasParseError


class TestParsing(unittest.TestCase):
    def test_json_success_flat_and_array(self):
        body = json.dumps(
            {
                "serviceResponse": {
                    "authenticationSuccess": {
                        "user": "alice",
                        "attributes": {
                            "EMAIL": "Alice@Corp.Local",
                            "USER_ID": "u1",
                            "ROLE": ["admin", "user"],
                        },
                    }
                }
            }
        )
        result = parsing.parse_validate_response(body)
        self.assertTrue(result.success)
        self.assertEqual(result.user, "alice")
        self.assertEqual(result.attributes["EMAIL"], ["Alice@Corp.Local"])
        self.assertEqual(result.attributes["ROLE"], ["admin", "user"])
        self.assertEqual(result.raw, body)

    def test_json_failure(self):
        body = json.dumps(
            {
                "serviceResponse": {
                    "authenticationFailure": {
                        "code": "INVALID_TICKET",
                        "description": "ticket not recognized",
                    }
                }
            }
        )
        result = parsing.parse_validate_response(body)
        self.assertFalse(result.success)
        self.assertEqual(result.code, "INVALID_TICKET")
        self.assertEqual(result.message, "ticket not recognized")
        self.assertEqual(result.raw, body)

    def test_json_malformed_raises(self):
        with self.assertRaises(CasParseError):
            parsing.parse_validate_response("{")

    def test_json_without_success_or_failure_raises(self):
        with self.assertRaises(CasParseError):
            parsing.parse_validate_response('{"serviceResponse": {}}')


if __name__ == "__main__":
    unittest.main()
