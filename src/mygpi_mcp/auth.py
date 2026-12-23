"""Auth storage & refresh for MyGPI (token-only MCP server).

Refresh token lives in the macOS Keychain (service "mygpi-refresh",
account "mygpi") when running on darwin with the default session path;
otherwise it falls back to ``session.json`` (mode 0600). Passwords are
never stored, accepted or prompted here.
"""

from __future__ import annotations

import json
import os
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import certifi

API = "https://mgapi.mygpi.ge/api"
AUTH = "https://accounts.gpih.ge"
TOKEN_URL = AUTH + "/connect/token"
REVOCATION_URL = AUTH + "/connect/revocation"
CLIENT_ID = "mygpi"
SCOPE = "openid profile mygpi offline_access voovlymanagerapi.integration"
UA = "mygpi-mcp/1.0"
CTX = ssl.create_default_context(cafile=certifi.where())

KEYCHAIN_SERVICE = "mygpi-refresh"
KEYCHAIN_ACCOUNT = "mygpi"
_SECURITY = "/usr/bin/security"

DEFAULT_SESSION = Path.home() / ".mygpi" / "session.json"

_refresh_lock = threading.Lock()


class AuthError(Exception):
    """Typed auth failure. Never carries token values."""

    def __init__(self, code: str, message: str, remediation: str = ""):
        super().__init__(message)
        self.code = code
        self.message = message
        self.remediation = remediation or "Run `mygpi-auth pkce-url` to sign in again."

    def __str__(self):
        return self.message


def session_path(path: str | Path | None = None) -> Path:
    if path is not None:
        return Path(path).expanduser()
    env = os.environ.get("MYGPI_SESSION")
    if env:
        return Path(env).expanduser()
    return DEFAULT_SESSION


def _keychain_active(path=None, keychain_path=None) -> bool:
    if sys.platform != "darwin":
        return False
    if os.environ.get("MYGPI_KEYCHAIN") == "0":
        return False
    if keychain_path is not None:
        # Explicit override (e.g. isolated temp keychain in tests) forces Keychain.
        return True
    # Default rule: Keychain only with the default session location.
    return session_path(path) == DEFAULT_SESSION


def keychain_enabled(path=None, keychain_path=None) -> bool:
    return _keychain_active(path, keychain_path)


def _security(stdin_cmd: str) -> tuple[int, str]:
    """Run ``security -i`` feeding the command (incl. any secret) via stdin,
    never via argv where ``ps`` could see it."""
    try:
        r = subprocess.run([_SECURITY, "-i"], input=stdin_cmd,
                           capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as e:
        raise AuthError("keychain_error", "macOS Keychain is unavailable",
                        "Check Keychain access, or set MYGPI_KEYCHAIN=0 to use file-only storage.") from e
    return r.returncode, r.stdout


def _kc_suffix(keychain_path) -> str:
    return f" {keychain_path}" if keychain_path else ""


def keychain_set(token: str, keychain_path=None) -> None:
    code, _ = _security(
        f"add-generic-password -a {KEYCHAIN_ACCOUNT} -s {KEYCHAIN_SERVICE} "
        f"-w {token} -U{_kc_suffix(keychain_path)}\n")
    if code != 0:
        raise AuthError("keychain_error", "failed to store refresh token in Keychain")


def keychain_get(keychain_path=None) -> str:
    code, out = _security(
        f"find-generic-password -a {KEYCHAIN_ACCOUNT} -s {KEYCHAIN_SERVICE} "
        f"-w{_kc_suffix(keychain_path)}\n")
    token = out.strip()
    if code != 0 or not token:
        raise AuthError("keychain_error", "refresh token not found in Keychain")
    return token


def _keychain_get_or_none(keychain_path=None) -> str | None:
    try:
        return keychain_get(keychain_path=keychain_path)
    except AuthError:
        return None


def keychain_delete(keychain_path=None) -> None:
    # Ignore item-not-found (security exits non-zero when nothing matches):
    # logout must succeed even if the entry was already removed.
    _security(f"delete-generic-password -a {KEYCHAIN_ACCOUNT} "
              f"-s {KEYCHAIN_SERVICE}{_kc_suffix(keychain_path)}\n")


# ------------------------------------------------------------------ session

def load_session(path=None, keychain_path=None) -> dict:
    sp = session_path(path)
    sess: dict | None = None
    if sp.exists():
        try:
            sess = json.loads(sp.read_text())
        except (ValueError, OSError) as e:
            raise AuthError("no_session", f"session file at {sp} is unreadable") from e
    if _keychain_active(sp, keychain_path):
        kc_token = _keychain_get_or_none(keychain_path)
        if kc_token:
            sess = dict(sess or {})
            sess["refresh_token"] = kc_token
            return sess
    if sess is None:
        raise AuthError("no_session", f"no session at {sp} - run `mygpi-auth pkce-url`")
    # File-only fallback: refresh_token may live in session.json itself.
    return sess


def save_session(sess: dict, path=None, keychain_path=None) -> None:
    sp = session_path(path)
    data = dict(sess)
    if _keychain_active(sp, keychain_path) and data.get("refresh_token"):
        keychain_set(data["refresh_token"], keychain_path=keychain_path)
        data.pop("refresh_token", None)
        data["refresh_token_storage"] = "keychain"
    sp.parent.mkdir(parents=True, exist_ok=True)
    tmp = sp.with_suffix(sp.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2))
    os.chmod(tmp, 0o600)
    tmp.replace(sp)
    os.chmod(sp, 0o600)


def is_expired(sess: dict, slack: int = 60) -> bool:
    expires = sess.get("expires_in")
    obtained = sess.get("obtained_at")
    if not expires or not obtained:
        return True
    return time.time() >= float(obtained) + float(expires) - slack


# ------------------------------------------------------------------ token http

def _token_http(fields: dict) -> dict:
    data = urllib.parse.urlencode(fields).encode()
    req = urllib.request.Request(TOKEN_URL, data=data)
    req.add_header("Content-Type", "application/x-www-form-urlencoded")
    req.add_header("User-Agent", UA)
    try:
        with urllib.request.urlopen(req, timeout=30, context=CTX) as r:
            body = r.read()
    except urllib.error.HTTPError as e:
        raise AuthError("refresh_rejected",
                        f"refresh token rejected by the identity server (HTTP {e.code})") from e
    except (urllib.error.URLError, OSError) as e:
        raise AuthError("network_error", "network error refreshing the token") from e
    try:
        tok = json.loads(body)
    except ValueError as e:
        raise AuthError("refresh_rejected", "identity server returned an invalid response") from e
    if not isinstance(tok, dict) or "access_token" not in tok:
        raise AuthError("refresh_rejected", "identity server returned an invalid response")
    return tok


def token_request(fields: dict) -> dict:
    tok = _token_http(fields)
    tok.setdefault("obtained_at", int(time.time()))
    return tok


def _do_refresh(sess: dict, path=None, keychain_path=None) -> dict:
    refresh_token = sess.get("refresh_token")
    if not refresh_token:
        raise AuthError("refresh_missing", "token expired and no refresh token available")
    tok = token_request({
        "grant_type": "refresh_token",
        "client_id": CLIENT_ID,
        "refresh_token": refresh_token,
        "scope": SCOPE,
    })
    tok.setdefault("refresh_token", refresh_token)
    save_session(tok, path=path, keychain_path=keychain_path)
    return tok


def get_access_token(force_refresh: bool = False, path=None, keychain_path=None) -> str:
    sess = load_session(path=path, keychain_path=keychain_path)
    if not force_refresh and not is_expired(sess):
        return sess["access_token"]
    with _refresh_lock:
        # Re-check inside the lock: another thread may have just refreshed.
        sess = load_session(path=path, keychain_path=keychain_path)
        if not force_refresh and not is_expired(sess):
            return sess["access_token"]
        tok = _do_refresh(sess, path=path, keychain_path=keychain_path)
        return tok["access_token"]


# ------------------------------------------------------------------ logout / migrate

def _revoke_http(token: str, token_type_hint: str) -> int:
    fields = {"token": token, "token_type_hint": token_type_hint, "client_id": CLIENT_ID}
    data = urllib.parse.urlencode(fields).encode()
    req = urllib.request.Request(REVOCATION_URL, data=data)
    req.add_header("Content-Type", "application/x-www-form-urlencoded")
    req.add_header("User-Agent", UA)
    try:
        with urllib.request.urlopen(req, timeout=30, context=CTX) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except (urllib.error.URLError, OSError) as e:
        raise AuthError("network_error", "network error revoking the token") from e


def logout(path=None, keychain_path=None, local_only: bool = False) -> dict:
    sp = session_path(path)
    sess: dict = {}
    if sp.exists():
        try:
            sess = json.loads(sp.read_text())
        except ValueError:
            sess = {}
    refresh_token = sess.get("refresh_token")
    access_token = sess.get("access_token")
    if _keychain_active(sp, keychain_path):
        refresh_token = refresh_token or _keychain_get_or_none(keychain_path)
    revoked = False
    if not local_only:
        if refresh_token:
            revoked = _revoke_http(refresh_token, "refresh_token") == 200
        elif access_token:
            revoked = _revoke_http(access_token, "access_token") == 200
    if _keychain_active(sp, keychain_path):
        keychain_delete(keychain_path=keychain_path)
    sp.unlink(missing_ok=True)
    (sp.parent / "pkce.json").unlink(missing_ok=True)
    return {"logged_out": True, "revoked": revoked}


def migrate_keychain(path=None, keychain_path=None) -> dict:
    sp = session_path(path)
    if not sp.exists():
        raise AuthError("no_session", f"no session at {sp} to migrate")
    sess = json.loads(sp.read_text())
    if not sess.get("refresh_token"):
        return {"migrated": False, "reason": "no refresh_token in session file"}
    keychain_set(sess["refresh_token"], keychain_path=keychain_path)
    sess.pop("refresh_token", None)
    sess["refresh_token_storage"] = "keychain"
    tmp = sp.with_suffix(sp.suffix + ".tmp")
    tmp.write_text(json.dumps(sess, indent=2))
    os.chmod(tmp, 0o600)
    tmp.replace(sp)
    os.chmod(sp, 0o600)
    return {"migrated": True}
