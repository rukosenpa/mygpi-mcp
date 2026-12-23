import json
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

from mygpi_mcp import server


class _NoHttp:
    """urlopen stand-in: any call is a failure (zero-HTTP assertion)."""

    def __init__(self):
        self.calls = 0

    def __call__(self, *a, **k):
        self.calls += 1
        raise AssertionError("HTTP must not be called on a guarded dry-run")


class WriteGuardsTest(unittest.TestCase):
    def setUp(self):
        self.no_http = _NoHttp()
        patcher = mock.patch.object(urllib.request, "urlopen", self.no_http)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_reserve_slot_dry_run(self):
        out = server.reserve_slot("ik", "pk", "doc1", "2026-01-01", "2026-01-02",
                                  "clinic1", confirm=False)
        self.assertTrue(out["dry_run"])
        self.assertEqual(self.no_http.calls, 0)

    def test_confirm_booking_dry_run(self):
        out = server.confirm_booking(["bk1"], confirm=False)
        self.assertTrue(out["dry_run"])
        self.assertEqual(self.no_http.calls, 0)

    def test_cancel_booking_dry_run(self):
        out = server.cancel_booking("bk1", confirm=False)
        self.assertTrue(out["dry_run"])
        self.assertEqual(self.no_http.calls, 0)

    def test_upload_attachment_dry_run(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "receipt.pdf"
            p.write_bytes(b"%PDF-fake-bytes")
            out = server.upload_attachment(str(p), confirm=False)
        self.assertTrue(out["dry_run"])
        self.assertEqual(out["request"]["POST"], "/attachment/add")
        self.assertEqual(out["request"]["filename"], "receipt.pdf")
        self.assertEqual(out["request"]["size_bytes"], len(b"%PDF-fake-bytes"))
        self.assertEqual(self.no_http.calls, 0)

    def test_submit_claim_dry_run_scrubs_pii(self):
        out = server.submit_claim(
            policy_id=1, policy_number="PPMED-SECRET-1",
            quick_compensation_list=[], uploaded_files=[{"id": 1}],
            bank_account_number="GE00SECRETIBAN", mobile="555000111",
            confirm=False)
        self.assertTrue(out["dry_run"])
        blob = json.dumps(out)
        self.assertNotIn("PPMED-SECRET-1", blob)
        self.assertNotIn("GE00SECRETIBAN", blob)
        self.assertNotIn("555000111", blob)
        self.assertEqual(self.no_http.calls, 0)


if __name__ == "__main__":
    unittest.main()
