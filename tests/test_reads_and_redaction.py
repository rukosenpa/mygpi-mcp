import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from mygpi_mcp import client, server


class RedactionTest(unittest.TestCase):
    def test_scrub_nested(self):
        obj = {"personalNumber": "123", "nested": {"mobile": "555", "ok": "x"},
               "lst": [{"email": "a@b.c"}]}
        out = client._scrub(obj)
        self.assertEqual(out["personalNumber"], "••••")
        self.assertEqual(out["nested"]["mobile"], "••••")
        self.assertEqual(out["nested"]["ok"], "x")
        self.assertEqual(out["lst"][0]["email"], "••••")

    def test_verbose_disables_scrub(self):
        obj = {"personalNumber": "123"}
        with mock.patch.dict(os.environ, {"MYGPI_VERBOSE": "1"}):
            out = client._scrub(obj)
        self.assertEqual(out["personalNumber"], "123")


class RawGetTest(unittest.TestCase):
    def test_rejects_dotdot(self):
        with mock.patch.object(client, "_call",
                               side_effect=AssertionError("http")):
            out = server.raw_get("/policy/../secret")
        self.assertIn("error", out)

    def test_rejects_full_url(self):
        with mock.patch.object(client, "_call",
                               side_effect=AssertionError("http")):
            out = server.raw_get("https://evil.example/x")
        self.assertIn("error", out)

    def test_rejects_embedded_query(self):
        with mock.patch.object(client, "_call",
                               side_effect=AssertionError("http")):
            out = server.raw_get("/policy/x?a=1")
        self.assertIn("error", out)


class ParamMappingTest(unittest.TestCase):
    def setUp(self):
        self.captured = {}

        def fake_call(method, path, params=None, body=None, raw_body=None,
                      content_type="application/json"):
            self.captured.update(method=method, path=path, params=params)
            return 200, b'{"ok": true}'

        p = mock.patch.object(client, "_call", fake_call)
        p.start()
        self.addCleanup(p.stop)

    def test_policy_expenses_uses_policyID(self):
        server.policy_expenses(5)
        self.assertEqual(self.captured["path"], "/policyexpense/policy-expenses")
        self.assertEqual(self.captured["params"], {"policyID": 5})

    def test_policy_expense_details_uses_policyId(self):
        server.policy_expense_details(5, 2, "GEL")
        self.assertEqual(self.captured["path"], "/policyexpense/policy-expenses-detail")
        self.assertEqual(self.captured["params"],
                         {"policyId": 5, "serviceTypeId": 2, "limitCurrencyCode": "GEL"})

    def test_appeal_details_mapping(self):
        server.appeal_details(99)
        self.assertEqual(self.captured["params"], {"appointmentServiceId": 99})

    def test_expense_policies_path(self):
        server.expense_policies()
        self.assertEqual(self.captured["path"], "/policyexpense/policies")

    def test_dashboard_block_allowlist_rejects(self):
        with mock.patch.object(client, "_call",
                               side_effect=AssertionError("http")):
            out = server.dashboard_block("not-a-block")
        self.assertIn("error", out)

    def test_dashboard_block_valid(self):
        out = server.dashboard_block("health-block", policy_number="PN9")
        self.assertEqual(self.captured["path"], "/dashboard/health-block")
        self.assertEqual(self.captured["params"], {"policyNumber": "PN9"})

    def test_download_policy_document_saves_0600(self):
        payload = b"%PDF-hello"
        with tempfile.TemporaryDirectory() as d:
            dest = Path(d) / "doc.pdf"
            with mock.patch.object(client, "_download_bytes",
                                   return_value=(200, payload, "application/pdf")):
                out = server.download_policy_document("key1", "file", str(dest))
            self.assertEqual(out["sha256"], hashlib.sha256(payload).hexdigest())
            self.assertEqual(dest.read_bytes(), payload)
            self.assertEqual(oct(dest.stat().st_mode & 0o777), "0o600")

    def test_download_rejects_bad_doc_kind(self):
        with mock.patch.object(client, "_download_bytes",
                               side_effect=AssertionError("http")):
            out = server.download_policy_document("k", "bogus")
        self.assertIn("error", out)


if __name__ == "__main__":
    unittest.main()
