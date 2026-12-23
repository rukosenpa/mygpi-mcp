#!/usr/bin/env python3
"""Compatibility shim: the packaged implementation lives in mygpi_mcp.server.

Kept so `python server.py` and existing Hermes config pointers keep working.
"""

from mygpi_mcp.server import main, mcp  # noqa: F401

if __name__ == "__main__":
    main()
