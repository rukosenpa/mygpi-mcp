"""mygpi-auth CLI: token setup (PKCE / import / login), status, logout."""

from __future__ import annotations

import argparse
import base64
import getpass
import hashlib
import json
import os
import secrets
import sys
import time
import urllib.parse
from pathlib import Path

from . import auth, client


def _pkce_file() -> Path:
    return auth.session_path().parent / "pkce.json"


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _jwt_exp(token: str):
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        return int(json.loads(base64.urlsafe_b64decode(payload))["exp"])
    except Exception:  # noqa: BLE001
        return None


def cmd_login(args) -> None:
    email = args.email or input("email: ").strip()
    password = args.password or getpass.getpass("password: ")
    tok = auth.token_request({
        "grant_type": "password", "client_id": auth.CLIENT_ID,
        "username": email, "password": password, "scope": auth.SCOPE,
    })
    auth.save_session(tok)
    print("ok: token saved to", auth.session_path())
    print("scope:", tok.get("scope"))


def cmd_refresh(args) -> None:
    sess = auth.load_session()
    tok = auth._do_refresh(sess)
    print("refreshed, expires_in:", tok.get("expires_in"))


def cmd_import_token(args) -> None:
    data: dict = {}
    if args.file:
        data = json.loads(Path(args.file).read_text())
    if args.access:
        data["access_token"] = args.access
    if args.refresh:
        data["refresh_token"] = args.refresh
    if not data and not sys.stdin.isatty():
        data = json.load(sys.stdin)
    if "access_token" not in data and "accessToken" in data:
        data["access_token"] = data["accessToken"]
    access = data.get("access_token")
    if not access:
        raise SystemExit("no access_token given (--access, --file or JSON on stdin)")
    now = int(time.time())
    expires_in = data.get("expires_in")
    if not expires_in and data.get("access_token_expires_at"):
        expires_in = int(data["access_token_expires_at"]) / 1000 - now
    if not expires_in:
        exp = _jwt_exp(access)
        expires_in = (exp - now) if exp else 3600
    sess = {
        "access_token": access, "refresh_token": data.get("refresh_token"),
        "id_token": data.get("id_token"), "token_type": data.get("token_type", "Bearer"),
        "scope": data.get("scope"), "expires_in": int(expires_in),
        "obtained_at": now,
    }
    auth.save_session(sess)
    print(f"stored in {auth.session_path()}; valid for ~{int(expires_in)}s")


def cmd_pkce_url(args) -> None:
    verifier = _b64url(secrets.token_bytes(48))
    challenge = _b64url(hashlib.sha256(verifier.encode()).digest())
    state = _b64url(secrets.token_bytes(16))
    redirect = f"https://mygpi.ge/{args.lang}/identity"
    f = _pkce_file()
    f.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    f.write_text(json.dumps({"verifier": verifier, "state": state, "redirect": redirect}))
    os.chmod(f, 0o600)
    query = urllib.parse.urlencode({
        "client_id": auth.CLIENT_ID, "response_type": "code", "scope": auth.SCOPE,
        "redirect_uri": redirect, "code_challenge": challenge,
        "code_challenge_method": "S256", "state": state,
        "nonce": _b64url(secrets.token_bytes(16)), "culture": args.lang,
    })
    print(auth.AUTH + "/connect/authorize?" + query)
    print("\nlog in, then copy the URL you land on (it has ?code=...) and run:")
    print("  mygpi-auth pkce-finish --url '<that url>'")


def cmd_pkce_finish(args) -> None:
    f = _pkce_file()
    if not f.exists():
        raise SystemExit("run pkce-url first")
    saved = json.loads(f.read_text())
    parsed = urllib.parse.urlparse(args.url)
    qs = urllib.parse.parse_qs(parsed.query or urllib.parse.urlparse("?" + args.url).query)
    code = (qs.get("code") or [None])[0]
    state = (qs.get("state") or [None])[0]
    if not code:
        raise SystemExit("no ?code= in that URL")
    if state and state != saved["state"]:
        raise SystemExit("state mismatch - refusing to exchange")
    tok = auth.token_request({
        "grant_type": "authorization_code", "client_id": auth.CLIENT_ID,
        "code": code, "redirect_uri": saved["redirect"],
        "code_verifier": saved["verifier"],
    })
    auth.save_session(tok)
    f.unlink(missing_ok=True)
    print("ok, token saved; expires_in:", tok.get("expires_in"))


def cmd_status(args) -> None:
    sp = auth.session_path()
    if not sp.exists():
        print(f"no session at {sp} - run `mygpi-auth pkce-url`")
        return
    sess = auth.load_session()
    left = int(float(sess.get("obtained_at", 0)) + float(sess.get("expires_in", 0)) - time.time())
    print(f"session: {sp}")
    print(f"expires_in_seconds: {max(left, 0)}")
    print(f"has_refresh_token: {bool(sess.get('refresh_token'))}")
    print(f"refresh_token_storage: {sess.get('refresh_token_storage', 'file')}")
    print(f"keychain: {'on' if auth.keychain_enabled() else 'off'}")
    print(f"scope: {sess.get('scope')}")


def cmd_logout(args) -> None:
    out = auth.logout(local_only=args.local_only)
    print("logged out", "(revoked)" if out.get("revoked") else "(local only)")


def cmd_migrate_keychain(args) -> None:
    out = auth.migrate_keychain()
    print(out)


def cmd_whoami(args) -> None:
    print(json.dumps(client._get("/person/profile-info"), indent=2)[:2000])


def cmd_get(args) -> None:
    params = dict(p.split("=", 1) for p in (args.params or []))
    print(json.dumps(client._get(args.path, **params), indent=2)[:4000])


def cmd_post(args) -> None:
    print(json.dumps(client._post(args.path, json.loads(args.payload)), indent=2)[:4000])


def cmd_probe(args) -> None:
    print("probe: use mygpi_client.py probe (unauthenticated route map)")


def cmd_legacy(args) -> None:
    print("legacy protocol is available via mygpi_client.py legacy")


def main() -> None:
    ap = argparse.ArgumentParser(prog="mygpi-auth", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("login"); p.add_argument("--email"); p.add_argument("--password")
    p.set_defaults(func=cmd_login)
    sub.add_parser("refresh").set_defaults(func=cmd_refresh)
    sub.add_parser("status").set_defaults(func=cmd_status)

    p = sub.add_parser("logout"); p.add_argument("--local-only", action="store_true")
    p.set_defaults(func=cmd_logout)
    sub.add_parser("migrate-keychain").set_defaults(func=cmd_migrate_keychain)

    p = sub.add_parser("import-token"); p.add_argument("--access"); p.add_argument("--refresh")
    p.add_argument("--file"); p.set_defaults(func=cmd_import_token)

    p = sub.add_parser("pkce-url"); p.add_argument("--lang", default="ka-GE")
    p.set_defaults(func=cmd_pkce_url)
    p = sub.add_parser("pkce-finish"); p.add_argument("--url", required=True)
    p.set_defaults(func=cmd_pkce_finish)

    sub.add_parser("whoami").set_defaults(func=cmd_whoami)
    p = sub.add_parser("get"); p.add_argument("path"); p.add_argument("--params", nargs="*")
    p.set_defaults(func=cmd_get)
    p = sub.add_parser("post"); p.add_argument("path"); p.add_argument("payload")
    p.set_defaults(func=cmd_post)
    sub.add_parser("probe").set_defaults(func=cmd_probe)
    p = sub.add_parser("legacy"); p.add_argument("route"); p.add_argument("payload", nargs="?")
    p.set_defaults(func=cmd_legacy)

    args = ap.parse_args()
    try:
        args.func(args)
    except auth.AuthError as e:
        print(f"error [{e.code}]: {e.message}", file=sys.stderr)
        print(f"remediation: {e.remediation}", file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
