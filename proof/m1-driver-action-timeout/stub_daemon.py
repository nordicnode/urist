#!/usr/bin/env python3
"""Stub daemon for the m1-driver-action-timeout stuck control.

A fake daemon that answers every read and every control POST at
once, but NEVER answers an action or task POST: the handler
sleeps forever. It stands in for a genuinely wedged daemon (a
build whose daemon-side wait never returns). The real M1 driver
binary (fixed code, --mock --max-ticks 1) is pointed at it; the
control proves the 660 s action timeout still fires, logs
action_error, ends the tick, and does NOT kill the run.

The snapshot names the brew task as its suggestion, so the mock
route posts run_task("brew") — the stuck action. The tick
counter advances only on POST /v1/control/advance-clock (+50
per slice), so the clock advance after the timeout completes
in 3 slices and the run ends on max_ticks.

Usage (on Mikey's machine):
  nohup /home/mikey/urist/.venv/bin/python \\
    proof/m1-driver-action-timeout/stub_daemon.py \\
    --port 8790 --pid-file /tmp/m1dat-stub.pid \\
    > /tmp/m1dat-stub.log 2>&1 &
  Kill by PID only when the control is done.
"""

from __future__ import annotations

import argparse
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

TICK0 = 109713


class State:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.tick = TICK0
        self.log = Path("/tmp/m1dat-stub-requests.jsonl")

    def note(self, method: str, path: str, note: str = "") -> None:
        rec = {"t": time.time(), "method": method, "path": path,
               "tick": self.tick, "note": note}
        with self.lock:
            with self.log.open("a") as f:
                f.write(json.dumps(rec) + "\n")

    def snapshot(self) -> dict:
        return {
            "tick": self.tick,
            "date": "337-04-08",
            "text": ("Mörulethad, 337-04-08 (tick "
                     f"{self.tick}) paused: True "
                     "focus: dwarfmode/Default.\n\n"
                     "Population: 32 citizens."),
            "sections": {
                "status": ("Population: 32 citizens "
                           "(23 idle, 11 wounded), 0 animals, "
                           "0 hostiles."),
            },
            "suggestion": ("Suggested action: run the brew task "
                           "(POST /v1/tasks/brew) — the fort is "
                           "short on drink."),
        }


STATE = State()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):  # noqa: D102 - quiet
        pass

    def _json(self, obj: dict, code: int = 200) -> None:
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _hang(self, path: str) -> None:
        # The genuinely-stuck action: never answer. The handler
        # thread sleeps forever; the driver's client timeout is
        # the only thing that ends it.
        STATE.note("POST", path, "hanging (never answers)")
        while True:
            time.sleep(3600)

    def do_GET(self) -> None:  # noqa: N802 - stdlib name
        path = self.path.split("?")[0]
        if path == "/v1/snapshot":
            STATE.note("GET", self.path)
            self._json(STATE.snapshot())
        elif path == "/v1/pause":
            self._json({"paused": True})
        elif path == "/v1/stocks":
            self._json({"drink_units": 828, "food_units": 59})
        elif path == "/v1/units":
            self._json({"units": [
                {"id": 1000 + i, "name": f"Dwarf{i}",
                 "race": "DWARF"} for i in range(32)]})
        elif path == "/v1/control/daemon":
            self._json({"loop_paused": True})
        elif path == "/v1/memory/summary":
            self._json({"text": ""})
        elif path == "/v1/goals":
            self._json({"goals": []})
        elif path == "/v1/wealth":
            self._json({"fortress_value": 50956,
                        "created_value": 36542, "item_count": 1404})
        elif path == "/v1/catalog":
            self._json({"actions": []})
        elif path == "/v1/health":
            self._json({"ok": True})
        elif path == "/v1/status":
            self._json({"tick": STATE.tick, "paused": True})
        else:
            self._json({})

    def do_POST(self) -> None:  # noqa: N802 - stdlib name
        path = self.path.split("?")[0]
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        if path == "/v1/control/advance-clock":
            with STATE.lock:
                before = STATE.tick
                STATE.tick += 50
                after = STATE.tick
            STATE.note("POST", path, f"tick {before} -> {after}")
            self._json({"advanced": 50, "tick_after": after,
                        "tick_before": before, "unpaused_s": 0.5})
        elif path == "/v1/control/advance":
            self._json({"ok": True, "advanced": False})
        elif path in ("/v1/control/daemon/pause",
                      "/v1/control/daemon/resume"):
            self._json({"ok": True, "loop_paused":
                        path.endswith("pause")})
        elif path == "/v1/control/quicksave":
            self._json({"ok": True})
        elif path == "/v1/actions/pause":
            self._json({"ok": True})
        elif path.startswith("/v1/actions/") or path.startswith(
                "/v1/tasks/"):
            self._hang(path)
        else:
            self._json({"ok": True})


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8790)
    ap.add_argument("--pid-file", default="/tmp/m1dat-stub.pid")
    args = ap.parse_args()
    if STATE.log.exists():
        STATE.log.unlink()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    import os
    Path(args.pid_file).write_text(str(os.getpid()))
    print(f"stub daemon on 127.0.0.1:{args.port} "
          f"pid={os.getpid()}", flush=True)
    server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
