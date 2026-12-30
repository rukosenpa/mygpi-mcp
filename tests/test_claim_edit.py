import copy
import json
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

from mygpi_mcp import auth, claims, server

FIX = json.loads((Path(__file__).parent / "fixtures" / "claim_edit_stomatology.json").read_text())
GUID = "11111111-2222-3333-4444-555555555555"


class _Resp:
    status = 200
    headers = {}

    def __init__(self, payload):
        self._p = payload if isinstance(payload, bytes) else json.dumps(payload).encode()

    def read(self):
        return self._p

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakePortal:
    """Routes urlopen calls; records (method, path, body) for assertions."""

    def __init__(self, detail=None, replace_on_edit=False):
        self.detail = copy.deepcopy(detail or FIX["detail"])
        if not self.detail.get("attachmentFiles"):
            self.detail["attachmentFiles"] = [{"attachmentId": 1, "attachmentGuidID": "g-1",
                                               "fileName": "old.jpg", "fileSize": 3}]
        self.calls = []
        self.replace_on_edit = replace_on_edit
        self.next_id = 900

    def __call__(self, req, timeout=None, context=None):
        path = req.get_full_url().split("/api", 1)[1].split("?")[0]
        self.calls.append((req.get_method(), path, req.data))
        if path == "/compensation/claim-detail":
            return _Resp(self.detail)
        if path == "/person/getpersonwithcontactinfo":
            return _Resp(FIX["client"])
        if path == "/attachment/add":
            self.next_id += 1
            body = req.data.decode("latin-1")
            name = body.split('filename="', 1)[1].split('"', 1)[0]
            return _Resp([{"id": self.next_id, "fileName": name, "fileExtenction": ".jpg", "length": 4.0}])
        if path == "/attachment/download-attachment":
            return _Resp(b"OLDBYTES")
        if path == "/compensation":
            sent = json.loads(req.data)
            new = [{"attachmentId": f["id"], "fileName": f["fileName"], "fileSize": 1}
                   for f in sent["saveModel"]["uploadedFiles"]]
            old = [] if self.replace_on_edit else self.detail["attachmentFiles"]
            self.detail = {**self.detail, "attachmentFiles": old + new}
            return _Resp(GUID)
        if path.startswith("/compensation/result/"):
            return _Resp({"claimId": 1, "claimNumber": "EMD 000001/26", "success": True,
                          "product": 2, "client": {"x": 1}, "feedbackSent": False})
        raise AssertionError("unexpected request " + path)

    def writes(self):
        return [(m, p) for m, p, _ in self.calls if m != "GET"]


class BuildEditTest(unittest.TestCase):
    def test_matches_live_capture(self):
        got = claims.build_claim_edit_application(FIX["detail"], FIX["uploaded_files"],
                                                  FIX["client"], guid=FIX["guid"],
                                                  client_guid=FIX["client"]["guid"])
        self.assertEqual(got, FIX["expected"])

    def test_only_new_files_and_same_claim_number(self):
        got = claims.build_claim_edit_application(FIX["detail"], [{"id": 1, "fileName": "a.jpg"}],
                                                  FIX["client"])
        self.assertEqual(got["saveModel"]["claimNo"], FIX["detail"]["claimNo"])
        self.assertEqual([f["id"] for f in got["saveModel"]["uploadedFiles"]], [1])
        self.assertNotIn("quickCompensationList", got["saveModel"])  # stomatology has none
        self.assertEqual(got["product"], 2)

    def test_client_guid_differs_from_holder_and_record_guid(self):
        got = claims.build_claim_edit_application(FIX["detail"], [{"id": 1}], FIX["client"])
        self.assertNotEqual(got["client"]["guid"], FIX["client"]["guid"])
        self.assertNotEqual(got["client"]["guid"], got["saveModel"]["holder"])
        rest = lambda c: {k: v for k, v in c.items() if k != "guid"}
        self.assertEqual(rest(got["client"]), rest(FIX["client"]))

    def test_comment_and_random_guid(self):
        a = claims.build_claim_edit_application(FIX["detail"], [{"id": 1}], FIX["client"], "note")
        b = claims.build_claim_edit_application(FIX["detail"], [{"id": 1}], FIX["client"])
        self.assertEqual(a["saveModel"]["fileUploadComment"], "note")
        self.assertIsNone(b["saveModel"]["fileUploadComment"])
        self.assertNotEqual(a["saveModel"]["holder"], b["saveModel"]["holder"])

    def test_wizard_state_is_a_copy(self):
        a = claims.build_claim_edit_application(FIX["detail"], [{"id": 1}], FIX["client"])
        a["wizardState"]["currentStep"] = "mutated"
        b = claims.build_claim_edit_application(FIX["detail"], [{"id": 1}], FIX["client"])
        self.assertEqual(b["wizardState"]["currentStep"], "summary/summary")

    def test_medical_includes_quick_compensation(self):
        d = {**FIX["detail"], "applicationType": 1, "quickCompensationList": [
            {"medicalServices": [{"serviceName": "X-ray"}], "medicalServiceTypeId": 5,
             "medicalServiceTypeName": "Amb", "appointmentServiceId": 0}]}
        got = claims.build_claim_edit_application(d, [{"id": 1}], FIX["client"])
        self.assertEqual(got["product"], 1)
        self.assertEqual(got["saveModel"]["compensationType"], 1)
        self.assertEqual(got["saveModel"]["quickCompensationList"][0]["name"], [" X-ray"])

    def test_unusable_input(self):
        self.assertIsNone(claims.build_claim_edit_application(FIX["detail"], [], FIX["client"]))
        self.assertIsNone(claims.build_claim_edit_application(
            {**FIX["detail"], "applicationType": 3}, [{"id": 1}], FIX["client"]))


class EditableTest(unittest.TestCase):
    def test_statuses(self):
        for status, ok in ((1, True), (3, True), (2, False), (4, False), (7, False), (8, False)):
            err = claims.check_claim_editable({**FIX["detail"], "claimStatusId": status}, 4)
            self.assertEqual(err is None, ok, status)

    def test_type_mismatch_and_unsupported(self):
        self.assertIn("does not match", claims.check_claim_editable(FIX["detail"], 1))
        guarantee = {**FIX["detail"], "applicationType": 3}
        self.assertIn("not supported", claims.check_claim_editable(guarantee, 3))


class AddClaimDocumentsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.f1 = Path(self.tmp.name) / "pano1.jpg"
        self.f2 = Path(self.tmp.name) / "pano2.jpg"
        self.f1.write_bytes(b"AAAA")
        self.f2.write_bytes(b"BBBB")
        tok = mock.patch.object(auth, "get_access_token", return_value="tok")
        tok.start()
        self.addCleanup(tok.stop)

    def _run(self, portal, **kw):
        with mock.patch.object(urllib.request, "urlopen", portal):
            return server.add_claim_documents("EMD 000001/26", 4,
                                              [str(self.f1), str(self.f2)], **kw)

    def test_dry_run_reads_only_and_scrubs(self):
        portal = FakePortal()
        out = self._run(portal)
        self.assertTrue(out["dry_run"])
        self.assertEqual(portal.writes(), [])
        req = out["request"]
        self.assertEqual(req["new_files"], ["pano1.jpg", "pano2.jpg"])
        self.assertEqual(req["existing_attachments"], ["old.jpg"])
        text = json.dumps(out, ensure_ascii=False)
        for secret in ("GE00TB0000000000000001", "00 0000000", "555000111", "user@example.com",
                       "PPMED 0000000/26"):
            self.assertNotIn(secret, text)
        self.assertEqual(req["body"]["client"], "<redacted person record>")
        self.assertEqual(req["body"]["saveModel"]["claimNo"], "EMD 000001/26")

    def test_confirm_uploads_then_posts_only_new_files(self):
        portal = FakePortal()
        out = self._run(portal, confirm=True, comment="CT panorama")
        order = portal.writes()
        self.assertEqual(order, [("POST", "/attachment/add"), ("POST", "/attachment/add"),
                                 ("POST", "/compensation")])
        sent = json.loads([c for c in portal.calls if c[1] == "/compensation" and c[0] == "POST"][0][2])
        self.assertEqual(sent["saveModel"]["claimNo"], "EMD 000001/26")
        self.assertEqual([f["fileName"] for f in sent["saveModel"]["uploadedFiles"]],
                         ["pano1.jpg", "pano2.jpg"])
        self.assertEqual(sent["saveModel"]["fileUploadComment"], "CT panorama")
        self.assertEqual(out["submission_result"]["data"]["claimNumber"], "EMD 000001/26")
        v = out["verification"]
        self.assertEqual((v["attachments_before"], v["attachments_after"]), (1, 3))
        self.assertTrue(v["existing_kept"] and v["new_files_present"])
        self.assertNotIn("warning", out)

    def test_warns_when_server_replaces_attachments(self):
        out = self._run(FakePortal(replace_on_edit=True), confirm=True)
        self.assertFalse(out["verification"]["existing_kept"])
        self.assertIn("REPLACED", out["warning"])

    def test_backup_dir_is_written_before_the_edit(self):
        portal = FakePortal()
        backup = Path(self.tmp.name) / "bk"
        out = self._run(portal, confirm=True, backup_dir=str(backup))
        self.assertEqual(out["backed_up"], ["old.jpg"])
        self.assertEqual((backup / "old.jpg").read_bytes(), b"OLDBYTES")
        paths = [p for _, p, _ in portal.calls]
        self.assertLess(paths.index("/attachment/download-attachment"), paths.index("/compensation"))

    def test_refuses_non_editable_status_without_writes(self):
        portal = FakePortal({**FIX["detail"], "claimStatusId": 4, "claimStatus": "refused"})
        out = self._run(portal, confirm=True)
        self.assertIn("not editable", out["error"])
        self.assertEqual(portal.writes(), [])

    def test_unverified_type_needs_explicit_flag(self):
        portal = FakePortal({**FIX["detail"], "applicationType": 1})
        with mock.patch.object(urllib.request, "urlopen", portal):
            out = server.add_claim_documents("EMD 000001/26", 1, [str(self.f1)], confirm=True)
            self.assertIn("allow_unverified", out["error"])
            self.assertEqual(portal.writes(), [])
            dry = server.add_claim_documents("EMD 000001/26", 1, [str(self.f1)])  # dry-run is fine
            self.assertTrue(dry["dry_run"])

    def test_missing_or_oversized_file_means_no_http(self):
        portal = FakePortal()
        with mock.patch.object(urllib.request, "urlopen", portal):
            out = server.add_claim_documents("EMD 000001/26", 4, ["/no/such/file.jpg"], confirm=True)
            self.assertIn("no such file", out["error"])
            self.assertEqual(server.add_claim_documents("EMD 000001/26", 4, [])["error"],
                             "file_paths is empty")
        self.assertEqual(portal.calls, [])

    def test_failed_upload_aborts_before_the_edit(self):
        class Failing(FakePortal):
            def __call__(self, req, timeout=None, context=None):
                if req.get_full_url().endswith("/attachment/add"):
                    self.calls.append(("POST", "/attachment/add", req.data))
                    return _Resp({"message": "boom"})  # no id record
                return super().__call__(req, timeout, context)
        portal = Failing()
        out = self._run(portal, confirm=True)
        self.assertIn("NOT changed", out["error"])
        self.assertNotIn(("POST", "/compensation"), portal.writes())


if __name__ == "__main__":
    unittest.main()
