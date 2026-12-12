"""CAS diagnostics log filtering tests; no backend/DB required."""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import tests.support  # noqa: F401 - adds src/ to sys.path

from turboea_cas import diagnostics


def entry(ts: str, level: str = "INFO", event: str = "cas.start", **extra):
    return {"ts": ts, "level": level, "event": event, **extra}


class TestDiagnostics(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="cas-diag-test-")
        self.dir = Path(self.tmp.name)
        self.lines = [
            entry("2026-12-09T10:00:00.000Z", "INFO", "cas.start", trace_id="C-aaaa1111"),
            entry(
                "2026-12-09T10:00:01.000Z",
                "WARNING",
                "cas.account.missing",
                trace_id="C-bbbb2222",
                user="b***@example.com",
            ),
            entry(
                "2026-12-09T10:00:02.000Z",
                "ERROR",
                "cas.validate.unreachable",
                trace_id="C-aaaa1111",
            ),
        ]
        (self.dir / "cas.log").write_text(
            "\n".join(json.dumps(item) for item in self.lines) + "\nnot-json\n[]\n",
            encoding="utf-8",
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_trace_filter_and_order(self):
        result = diagnostics.read_logs(str(self.dir), trace_id="C-aaaa1111")
        self.assertEqual(
            [item["event"] for item in result["entries"]],
            ["cas.validate.unreachable", "cas.start"],
        )
        self.assertEqual(result["entries"][0]["trace_id"], "C-aaaa1111")

    def test_trace_is_chronological_when_requested(self):
        result = diagnostics.read_logs(
            str(self.dir), trace_id="C-aaaa1111", newest_first=False
        )
        self.assertEqual(
            [item["event"] for item in result["entries"]],
            ["cas.start", "cas.validate.unreachable"],
        )

    def test_level_is_a_minimum(self):
        result = diagnostics.read_logs(str(self.dir), level="WARNING")
        self.assertEqual(
            [item["event"] for item in result["entries"]],
            ["cas.validate.unreachable", "cas.account.missing"],
        )

    def test_q_is_case_insensitive(self):
        result = diagnostics.read_logs(str(self.dir), q="B***@EXAMPLE.COM")
        self.assertEqual([item["event"] for item in result["entries"]], ["cas.account.missing"])

    def test_limit_marks_truncated(self):
        result = diagnostics.read_logs(str(self.dir), limit=1)
        self.assertEqual(len(result["entries"]), 1)
        self.assertTrue(result["truncated"])

    def test_since_filters_old_entries(self):
        cutoff = datetime.now(timezone.utc) - timedelta(hours=1)
        result = diagnostics.read_logs(str(self.dir), since=cutoff)
        self.assertEqual(result["entries"], [])

    def test_malformed_lines_are_skipped(self):
        result = diagnostics.read_logs(str(self.dir))
        self.assertEqual(len(result["entries"]), 3)
        self.assertEqual(result["scanned_lines"], 5)

    def test_file_summaries(self):
        files = diagnostics.file_summaries(str(self.dir))
        self.assertEqual(files[0]["name"], "cas.log")
        self.assertGreater(files[0]["size"], 0)

    def test_missing_directory_is_empty(self):
        result = diagnostics.read_logs(str(self.dir / "missing"))
        self.assertEqual(result["entries"], [])
        self.assertEqual(result["files"], [])

    def test_trace_and_since_validation(self):
        self.assertTrue(diagnostics.valid_trace_id("C-0123456789abcdef"))
        self.assertFalse(diagnostics.valid_trace_id("C-xyz"))
        self.assertFalse(diagnostics.valid_trace_id("not-a-trace"))
        self.assertIsNone(diagnostics.parse_since(None))
        with self.assertRaises(ValueError):
            diagnostics.parse_since("7w")
        with self.assertRaises(ValueError):
            diagnostics.read_logs(str(self.dir), level="LOUD")


if __name__ == "__main__":
    unittest.main()
