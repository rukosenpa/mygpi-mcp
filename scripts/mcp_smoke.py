#!/usr/bin/env python3
"""Clean-shell smoke test for the packaged mygpi-mcp server (stdio).

Read-only calls + confirm=False dry-runs only. Zero live writes.
The server child does NOT inherit MYGPI_* from the caller (the MCP stdio
client only inherits HOME/PATH/etc.), so this script forwards
MYGPI_KEYCHAIN=0 explicitly via server.env to force file-only storage
in the child. Session isolation relies on HOME pointing at a tmp copy
of ~/.mygpi/session.json; MYGPI_SESSION is deliberately not forwarded,
so this passes both in a normal shell and in a minimal env with only a
copy of ~/.mygpi/session.json present.

Usage:
    python scripts/mcp_smoke.py
    env -i HOME=<tmp_home> PATH=/usr/bin:/bin MYGPI_KEYCHAIN=0 \
        /Users/tony/.hermes/venvs/mygpi-mcp/bin/python scripts/mcp_smoke.py
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.client.session import ClientSession

SERVER_BIN = Path.home() / ".hermes/venvs/mygpi-mcp/bin/mygpi-mcp"


def _server_params() -> StdioServerParameters:
    env = {"MYGPI_KEYCHAIN": os.environ.get("MYGPI_KEYCHAIN", "0")}
    if SERVER_BIN.exists():
        return StdioServerParameters(command=str(SERVER_BIN), args=[], env=env)
    return StdioServerParameters(
        command=sys.executable, args=["-m", "mygpi_mcp.server"], env=env)


READ_CALLS = [
    ("session_status", {}),
    ("whoami", {}),
    ("list_policies", {}),
    ("policy_cards", {}),
    ("health_referrals", {}),
    ("expense_policies", {}),
    ("list_appeals", {}),
    ("list_communications", {}),
    ("has_unread_messages", {}),
    ("dashboard_block", {"block": "health-block"}),
]

DRY_RUN_CALLS = [
    ("reserve_slot", {"insured_key": "smoke", "policy_key": "smoke",
                      "doctor_id": "smoke", "date_begin": "2026-01-01",
                      "date_end": "2026-01-02", "clinic_id": "smoke",
                      "confirm": False}),
    ("confirm_booking", {"booking_keys": ["smoke"], "confirm": False}),
    ("cancel_booking", {"booking_key": "smoke", "confirm": False}),
    ("submit_claim", {"policy_id": 1, "policy_number": "smoke",
                      "quick_compensation_list": [], "uploaded_files": [{"id": 1}],
                      "confirm": False}),
]


def _payload(result) -> dict:
    for item in getattr(result, "content", []) or []:
        text = getattr(item, "text", None)
        if text:
            try:
                return json.loads(text)
            except ValueError:
                return {"raw": text[:200]}
    return {}


async def run() -> int:
    failures = []
    params = _server_params()
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
            names = {t.name for t in tools.tools}
            print(f"tools discovered: {len(names)}")
            for name, _ in READ_CALLS + DRY_RUN_CALLS:
                if name not in names:
                    failures.append(f"missing tool: {name}")
            for name, args in READ_CALLS:
                if name not in names:
                    continue
                out = _payload(await session.call_tool(name, args))
                if "error" in out or (
                    "status" in out and out.get("status") not in (200, "ok")
                ):
                    failures.append(f"{name}: {out}")
                status = out.get("status", "ok")
                print(f"read  {name}: status={status}")
            for name, args in DRY_RUN_CALLS:
                if name not in names:
                    continue
                out = _payload(await session.call_tool(name, args))
                if out.get("dry_run") is not True:
                    failures.append(f"{name} dry-run not returned: {str(out)[:200]}")
                else:
                    print(f"dry   {name}: dry_run=True")
            # upload_attachment dry-run needs a real file
            if "upload_attachment" in names:
                with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as fh:
                    fh.write(b"%PDF-smoke")
                    tmp = fh.name
                out = _payload(await session.call_tool(
                    "upload_attachment", {"file_path": tmp, "confirm": False}))
                os.unlink(tmp)
                if out.get("dry_run") is not True:
                    failures.append(f"upload_attachment dry-run failed: {str(out)[:200]}")
                else:
                    print("dry   upload_attachment: dry_run=True")
            # submit_claim refusal even with confirm=True and no files
            if "submit_claim" in names:
                out = _payload(await session.call_tool(
                    "submit_claim", {"policy_id": 1, "policy_number": "smoke",
                                     "quick_compensation_list": [],
                                     "uploaded_files": [], "confirm": True}))
                if "error" not in out:
                    failures.append(f"submit_claim empty-files refusal missing: {str(out)[:200]}")
                else:
                    print("dry   submit_claim(empty, confirm=True): refused")
    if failures:
        print("SMOKE FAILED:")
        for f in failures:
            print(" -", f)
        return 1
    print("SMOKE OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run()))
