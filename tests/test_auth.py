import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from mygpi_mcp import auth, client


@unittest.skipUnless(sys.platform == "darwin", "macOS Keychain only")
class KeychainTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        self.kc = self.dir / "test.keychain-db"
        subprocess.run(["/usr/bin/security", "create-keychain", "-p", "pw", str(self.kc)],
                       check=True, capture_output=True)
        self.addCleanup(lambda: subprocess.run(
            ["/usr/bin/security", "delete-keychain", str(self.kc)],
            capture_output=True))
        self.session_path = self.dir / "session.json"

    def test_keychain_round_trip(self):
        sess = {"access_token": "acc", "refresh_token": "REFRESH-SECRET-1",
                "expires_in": 3600, "obtained_at": int(time.time())}
        auth.save_session(sess, path=self.session_path, keychain_path=self.kc)
        on_disk = json.loads(self.session_path.read_text())
        self.assertNotIn("refresh_token", on_disk)
        self.assertEqual(on_disk.get("refresh_token_storage"), "keychain")
        self.assertEqual(oct(self.session_path.stat().st_mode & 0o777), "0o600")
        loaded = auth.load_session(path=self.session_path, keychain_path=self.kc)
        self.assertEqual(loaded["refresh_token"], "REFRESH-SECRET-1")

    def test_file_only_fallback_keychain_disabled(self):
        sess = {"access_token": "acc", "refresh_token": "REFRESH-2",
                "expires_in": 3600, "obtained_at": int(time.time())}
        with mock.patch.dict(os.environ, {"MYGPI_KEYCHAIN": "0"}):
            auth.save_session(sess, path=self.session_path, keychain_path=self.kc)
            loaded = auth.load_session(path=self.session_path, keychain_path=self.kc)
        self.assertEqual(loaded["refresh_token"], "REFRESH-2")
        # nothing was written to the isolated keychain
        with self.assertRaises(auth.AuthError) as cm:
            auth.keychain_get(keychain_path=self.kc)
        self.assertEqual(cm.exception.code, "keychain_error")

    def test_logout_revokes_and_clears(self):
        sess = {"access_token": "acc", "refresh_token": "REFRESH-SECRET-3",
                "expires_in": 3600, "obtained_at": int(time.time())}
        auth.save_session(sess, path=self.session_path, keychain_path=self.kc)
        (self.dir / "pkce.json").write_text("{}")
        calls = []
        with mock.patch.object(auth, "_revoke_http",
                               lambda token, hint: calls.append((token, hint)) or 200):
            out = auth.logout(path=self.session_path, keychain_path=self.kc)
        self.assertEqual(calls, [("REFRESH-SECRET-3", "refresh_token")])
        self.assertFalse(self.session_path.exists())
        self.assertFalse((self.dir / "pkce.json").exists())
        self.assertTrue(out["logged_out"])


class AuthErrorTest(unittest.TestCase):
    def test_no_session_code(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(auth.AuthError) as cm:
                auth.load_session(path=Path(d) / "missing.json")
        self.assertEqual(cm.exception.code, "no_session")

    def test_refresh_missing_code(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "s.json"
            p.write_text(json.dumps({"access_token": "acc-token-value",
                                     "expires_in": 1, "obtained_at": 0}))
            with self.assertRaises(auth.AuthError) as cm:
                auth.get_access_token(path=p)
        self.assertEqual(cm.exception.code, "refresh_missing")
        self.assertNotIn("REF-SECRET-XYZ", str(cm.exception))

    def test_refresh_rejected_code_and_no_token_leak(self):
        secret = "REFRESH-SECRET-LEAK"
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "s.json"
            p.write_text(json.dumps({"access_token": "acc", "refresh_token": secret,
                                     "expires_in": 1, "obtained_at": 0}))
            with mock.patch("urllib.request.urlopen",
                            side_effect=urllib.error.HTTPError(
                                "u", 400, "bad", {}, None)):
                with self.assertRaises(auth.AuthError) as cm:
                    auth.get_access_token(path=p)
        self.assertEqual(cm.exception.code, "refresh_rejected")
        self.assertNotIn(secret, cm.exception.message)
        self.assertNotIn(secret, str(cm.exception))

    def test_concurrent_refresh_lock_serialises(self):
        # Two threads racing an expired token: only one token-endpoint call.
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "s.json"
            p.write_text(json.dumps({"access_token": "old", "refresh_token": "r1",
                                     "expires_in": 1, "obtained_at": 0}))
            calls = []

            def fake_token(sess, **kw):
                calls.append(1)
                time.sleep(0.05)
                tok = {"access_token": "new", "refresh_token": "r2",
                       "expires_in": 3600, "obtained_at": int(time.time())}
                p.write_text(json.dumps(tok))
                return tok

            results = []
            with mock.patch.object(auth, "_do_refresh", fake_token):
                def work():
                    results.append(auth.get_access_token(path=p))
                ts = [threading.Thread(target=work) for _ in range(2)]
                [t.start() for t in ts]
                [t.join() for t in ts]
            self.assertEqual(results, ["new", "new"])
            self.assertEqual(len(calls), 1)


class Client401Test(unittest.TestCase):
    def test_401_forces_one_refresh_and_retries_once(self):
        class Resp:
            def __init__(self, status, body):
                self.status = status
                self._body = body
                self.headers = {}

            def read(self):
                return self._body

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        seq = [Resp(401, b"{}"), Resp(200, b'{"ok":1}')]
        token_calls = []

        def fake_token(force_refresh=False, **kw):
            token_calls.append(force_refresh)
            return "tok"

        with mock.patch.object(client.auth, "get_access_token", fake_token), \
             mock.patch("urllib.request.urlopen", lambda *a, **k: seq.pop(0)):
            status, body = client._call("GET", "/person/profile-info")
        self.assertEqual(status, 200)
        self.assertTrue(any(token_calls), "expected a token fetch")
        # the retry must have gone through a forced refresh
        self.assertIn(True, token_calls)


if __name__ == "__main__":
    unittest.main()
