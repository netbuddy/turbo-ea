"""File logger and masking tests."""

from __future__ import annotations

import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from tests.support import valid_env
from turboea_cas import cas_log, config


class TestLogger(unittest.TestCase):
    def test_writes_jsonl_and_sanitizes_newlines(self):
        settings = config.load_settings(valid_env())
        with tempfile.TemporaryDirectory() as tmp:
            logger = cas_log.CasLogger(
                replace(settings, log_dir=tmp), stdout=False
            )
            # A previous import may have installed a handler for another dir.
            for handler in list(logger.logger.handlers):
                if getattr(handler, "_turboea_cas_handler", False) and not str(
                    getattr(handler, "baseFilename", "")
                ).startswith(tmp):
                    handler.close()
                    logger.logger.removeHandler(handler)
            logger = cas_log.CasLogger(
                replace(settings, log_dir=tmp), stdout=False
            )
            logger.event("cas.test", trace_id="C-1", value="a\nb")
            for handler in logger.logger.handlers:
                handler.flush()
            payload = json.loads(
                (Path(tmp) / "cas.log").read_text(encoding="utf-8").strip()
            )
            self.assertEqual(payload["event"], "cas.test")
            self.assertEqual(payload["trace_id"], "C-1")
            self.assertEqual(payload["value"], "a b")
            for handler in list(logger.logger.handlers):
                if getattr(handler, "_turboea_cas_handler", False):
                    handler.close()
                    logger.logger.removeHandler(handler)


class TestMasks(unittest.TestCase):
    def test_ticket_is_only_hashed(self):
        hashed = cas_log.ticket_hash("ST-1234")
        self.assertEqual(len(hashed), 16)
        self.assertNotIn("ST-1234", hashed)

    def test_mask_email(self):
        self.assertEqual(cas_log.mask_email("alice@corp.local"), "a***@corp.local")
        self.assertEqual(cas_log.mask_email("not-an-email"), "***")


if __name__ == "__main__":
    unittest.main()
