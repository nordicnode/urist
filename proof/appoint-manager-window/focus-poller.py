#!/usr/bin/env python3
"""focus-poller.py — poll DFHack GUI focus via RPC, append to a log.

Usage: focus-poller.py <rpc_port> <logfile>
One persistent DFHackClient; probes getCurFocus every 1s. Read-only.
Reconnects when the DF restarts under it (a stale client raises on
every probe after the server goes away).
"""
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, "/home/mikey/urist/src")

from dfhack_rpc import DFHackClient  # noqa: E402

port = int(sys.argv[1])
log = Path(sys.argv[2])


def _connect() -> "DFHackClient | None":
    try:
        client = DFHackClient("127.0.0.1", port, timeout=10.0)
        client.connect()
        return client
    except Exception as exc:  # noqa: BLE001 - RPC not up yet
        with log.open("a") as fh:
            fh.write(f"[{datetime.now(timezone.utc):%H:%M:%S.%f}] "
                     f"focus RPC-wait: {exc}\n")
        return None


client = None
while True:
    ts = datetime.now(timezone.utc).strftime("%H:%M:%S.%f")[:-3]
    if client is None:
        client = _connect()
        if client is None:
            time.sleep(1)
            continue
    try:
        out = client.run_lua(
            "print(dfhack.gui.getCurFocus())\n", timeout=10.0)
        focus = out.strip().splitlines()[-1] if out.strip() else "?"
    except Exception as exc:  # noqa: BLE001 - probe hiccup / DF died
        focus = f"PROBE-FAIL: {exc}"
        client = None
    with log.open("a") as fh:
        fh.write(f"[{ts}] focus {focus}\n")
    time.sleep(1)
