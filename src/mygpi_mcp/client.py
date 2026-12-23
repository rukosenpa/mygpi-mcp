"""HTTP transport, redaction and write guards for MyGPI."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import ssl
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import certifi

from . import auth

API = auth.API
UA = auth.UA
CTX = ssl.create_default_context(cafile=certifi.where())

REDACT_KEYS = {
    "personalNumber", "mobile", "email", "bankAccountNumber", "iban",
    "policyDownloadKey", "wordingDownloadKey", "phone", "phoneNumber",
    "policyNumber",
}

MAX_INLINE_BYTES = 5 * 1024 * 1024


def _verbose() -> bool:
    return os.environ.get("MYGPI_VERBOSE") == "1"


def _scrub(o):
    if _verbose():
        return o
    if isinstance(o, dict):
        return {k: ("••••" if (k in REDACT_KEYS and isinstance(v, str) and v)
                    else _scrub(v)) for k, v in o.items()}
    if isinstance(o, list):
        return [_scrub(v) for v in o]
    return o


def _out(status: int, payload: bytes, redact: bool = True):
    try:
        obj = json.loads(payload) if payload else None
    except Exception:
        obj = payload.decode("utf-8", "replace")[:2000]
    if redact and not _verbose():
        obj = _scrub(obj)
    return {"status": status, "data": obj}


def _call(method: str, path: str, params: dict | None = None,
          body=None, raw_body: bytes | None = None,
          content_type: str = "application/json",
          headers: dict | None = None) -> tuple[int, bytes]:
    url = API + "/" + path.lstrip("/")
    if params:
        clean = {k: v for k, v in params.items() if v is not None}
        if clean:
            url += "?" + urllib.parse.urlencode(clean, doseq=True)
    data = raw_body if raw_body is not None else (
        json.dumps(body).encode() if body is not None else None)
    if data is not None and method == "GET":
        method = "POST"

    def send(token: str) -> tuple[int, bytes]:
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Authorization", "Bearer " + token)
        req.add_header("Accept", "application/json")
        req.add_header("User-Agent", UA)
        if data is not None:
            req.add_header("Content-Type", content_type)
        for k, v in (headers or {}).items():
            req.add_header(k, v)
        try:
            with urllib.request.urlopen(req, timeout=60, context=CTX) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    status, payload = send(auth.get_access_token())
    if status == 401:
        status, payload = send(auth.get_access_token(force_refresh=True))
    return status, payload


def _call_raw(method: str, path: str, params: dict | None = None
              ) -> tuple[int, bytes, str]:
    """Like _call but returns (status, bytes, content_type) for binary bodies."""
    url = API + "/" + path.lstrip("/")
    if params:
        clean = {k: v for k, v in params.items() if v is not None}
        if clean:
            url += "?" + urllib.parse.urlencode(clean, doseq=True)

    def send(token: str):
        req = urllib.request.Request(url, method=method)
        req.add_header("Authorization", "Bearer " + token)
        req.add_header("Accept", "*/*")
        req.add_header("User-Agent", UA)
        try:
            with urllib.request.urlopen(req, timeout=60, context=CTX) as r:
                return r.status, r.read(), r.headers.get("Content-Type", "")
        except urllib.error.HTTPError as e:
            return e.code, e.read(), e.headers.get("Content-Type", "")

    status, payload, ctype = send(auth.get_access_token())
    if status == 401:
        status, payload, ctype = send(auth.get_access_token(force_refresh=True))
    return status, payload, ctype


def _download_bytes(path: str, params: dict | None = None) -> tuple[int, bytes, str]:
    return _call_raw("GET", path, params)


def _get(path: str, **params):
    return _out(*_call("GET", path, params or None))


def _post(path: str, body, headers: dict | None = None, **params):
    return _out(*_call("POST", path, params or None, body, headers=headers))


def _guard(confirm: bool, action: str, request: dict):
    if confirm:
        return None
    return {"dry_run": True, "action": action, "request": _scrub(request),
            "note": "nothing was sent; call again with confirm=true to execute"}


def download(path: str, params: dict | None = None, save_to: str | None = None) -> dict:
    """Fetch a binary document; optionally save it (0600) or inline base64."""
    status, payload, content_type = _download_bytes(path, params)
    if status != 200:
        return {"status": status, "error": "download failed",
                "data": payload[:2000].decode("utf-8", "replace")}
    if save_to:
        dest = Path(save_to).expanduser()
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(dest.suffix + ".tmp")
        tmp.write_bytes(payload)
        os.chmod(tmp, 0o600)
        tmp.replace(dest)
        os.chmod(dest, 0o600)
        return {"status": status, "content_type": content_type,
                "size_bytes": len(payload),
                "sha256": hashlib.sha256(payload).hexdigest(),
                "saved_path": str(dest)}
    out = {"status": status, "content_type": content_type,
           "size_bytes": len(payload),
           "sha256": hashlib.sha256(payload).hexdigest()}
    if len(payload) > MAX_INLINE_BYTES:
        out["truncated"] = True
    else:
        out["base64"] = base64.b64encode(payload).decode()
    return out
