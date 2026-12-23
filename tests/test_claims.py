import json
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

from mygpi_mcp import auth, claims, client, server


class _FakeResp:
    status = 200
    headers = {}

    def __init__(self, payload=b'{"ok": true}'):
        self._payload = payload

    def read(self):
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class ClaimsTest(unittest.TestCase):
    def setUp(self):
        self.no_http = mock.Mock(side_effect=AssertionError("HTTP called"))
        p = mock.patch.object(urllib.request, "urlopen", self.no_http)
        p.start()
        self.addCleanup(p.stop)

    def _submit(self, **kw):
        kw.setdefault("policy_id", 7)
        kw.setdefault("policy_number", "PN1")
        kw.setdefault("quick_compensation_list", [])
        kw.setdefault("uploaded_files", [{"id": 9}])
        return server.submit_claim(confirm=False, **kw)

    def test_empty_uploaded_files_refused_zero_http(self):
        out = self._submit(uploaded_files=[])
        self.assertIn("error", out)
        self.no_http.assert_not_called()

    def test_invalid_product_refused_zero_http(self):
        out = self._submit(product=99)
        self.assertIn("error", out)
        self.no_http.assert_not_called()

    def test_flattens_nested_uploaded_files(self):
        att = {"id": 42, "name": "r.pdf"}
        out = self._submit(uploaded_files=[[att]])
        app = out["request"]["body"]
        self.assertEqual(app["saveModel"]["uploadedFiles"], [att])

    def test_savemodel_product1_medical_keys(self):
        out = self._submit(product=1)
        sm = out["request"]["body"]["saveModel"]
        self.assertIn("quickCompensationList", sm)
        self.assertIn("bankAccountNumber", sm)
        self.assertIn("recipient", sm)
        self.assertIn("compensationType", sm)
        self.assertIn("clientTransactionID", sm)

    def test_savemodel_product2_omits_quick(self):
        out = self._submit(product=2)
        sm = out["request"]["body"]["saveModel"]
        self.assertNotIn("quickCompensationList", sm)
        self.assertIn("bankAccountNumber", sm)
        self.assertIn("uploadedFiles", sm)

    def test_savemodel_product3_minimal_keys(self):
        out = self._submit(product=3)
        sm = out["request"]["body"]["saveModel"]
        self.assertEqual(set(sm), {
            "policyID", "claimNo", "policyNumber", "people", "holder",
            "policyHolderID", "isContactMenegerToClient",
            "isExternalInsurer", "uploadedFiles", "fileUploadComment",
            "mobile"})

    def test_no_top_level_id_no_addnewcard_wizardstate_canned(self):
        out = self._submit(product=1)
        app = out["request"]["body"]
        self.assertNotIn("id", app)
        self.assertNotIn("addNewCard", app["saveModel"])
        ws = app["wizardState"]
        self.assertEqual(ws["root"], "compensation")
        self.assertEqual(ws["currentStep"], "summary/summary")
        self.assertTrue(ws["isLastStep"])
        self.assertIn("policies/policies", ws["stepOrder"])
        self.assertIn("recipient/recipient-bank-accaount", ws["stepPaths"])

    def test_external_insurer_id_only_when_flagged(self):
        out_default = self._submit(product=1, external_insurer_id=99)
        self.assertNotIn("externalInsurerID", out_default["request"]["body"]["saveModel"])
        out_flagged = self._submit(product=1, external_insurer_id=99,
                                   is_external_insurer=True)
        self.assertEqual(out_flagged["request"]["body"]["saveModel"]["externalInsurerID"], 99)

    def test_build_claim_application_client_passthrough(self):
        app = claims.build_claim_application(
            policy_id=1, policy_number="PN", quick_compensation_list=[],
            uploaded_files=[{"id": 1}], product=1, client={"name": "x"})
        self.assertEqual(app["client"], {"name": "x"})
        self.assertEqual(app["product"], 1)

    def test_upload_attachment_confirm_multipart(self):
        captured = {}

        def fake_urlopen(req, timeout=None, context=None):
            captured["data"] = req.data
            captured["ctype"] = req.get_header("Content-type")
            captured["source_id"] = req.get_header("X-source-id")
            return _FakeResp(b'[{"id": 5, "fileName": "doc.pdf", '
                             b'"fileExtenction": ".pdf", "length": 7.0}]')

        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "doc.pdf"
            p.write_bytes(b"PDFDATA")
            with mock.patch.object(auth, "get_access_token", return_value="tok"), \
                 mock.patch.object(urllib.request, "urlopen", fake_urlopen):
                out = server.upload_attachment(str(p), confirm=True)
        self.assertEqual(out["data"], [{"id": 5, "fileName": "doc.pdf",
                                        "fileExtenction": ".pdf", "length": 7.0}])
        self.assertIn("multipart/form-data", captured["ctype"])
        self.assertIn(b'name="file"', captured["data"])
        self.assertIn(b'doc.pdf', captured["data"])
        self.assertIn(b"PDFDATA", captured["data"])
        self.assertEqual(captured["source_id"], "1")

    def test_submit_claim_confirm_guid_response_polls_result(self):
        guid = "11111111-2222-3333-4444-555555555555"
        calls = []

        def fake_urlopen(req, timeout=None, context=None):
            calls.append((req.get_full_url(), req.get_header("X-source-id")))
            if req.get_full_url().endswith("/compensation"):
                return _FakeResp(json.dumps(guid).encode())
            return _FakeResp(json.dumps({
                "claimId": 1, "claimNumber": "EMD 000001/26", "success": True,
                "product": 1, "client": {"guid": "g", "firstName": "x"},
                "feedbackSent": False}).encode())

        with mock.patch.object(auth, "get_access_token", return_value="tok"), \
             mock.patch.object(urllib.request, "urlopen", fake_urlopen):
            out = server.submit_claim(policy_id=7, policy_number="PN1",
                                      quick_compensation_list=[],
                                      uploaded_files=[{"id": 9}], product=1,
                                      confirm=True)
        self.assertEqual(out["status"], 200)
        self.assertEqual(out["data"], guid)
        self.assertEqual(out["submission_result"]["data"]["claimNumber"], "EMD 000001/26")
        self.assertEqual(out["submission_result"]["data"]["client"], "<redacted>")
        self.assertEqual(calls[0][1], "1")  # x-source-id on the compensation POST


if __name__ == "__main__":
    unittest.main()
