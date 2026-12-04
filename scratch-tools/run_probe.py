#!/usr/bin/env python3
"""Run a scratch probe Lua file against the r2-20 scratch DF.

Prepends the json.lua prelude + PARAMS exactly like
actions._load_lua, so probe files can use dfh_print/dfh_arr/
dfh_try and PARAMS. Prints the returned JSON object.

Usage:
  run_probe.py probe_logs.lua [--params '{"x": 1}'] [--port 5006]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

WORKTREE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(WORKTREE / "src"))

from dfhack_rpc import DFHackClient  # noqa: E402
from dfagent_harness.actions import _lua_literal  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("lua_file")
    ap.add_argument("--params", default="{}")
    ap.add_argument("--port", type=int, default=5006)
    ap.add_argument("--timeout", type=float, default=60.0)
    args = ap.parse_args()
    prelude = (WORKTREE / "src" / "dfagent_harness" / "lua"
               / "json.lua").read_text()
    helper = Path(args.lua_file).read_text()
    params = json.loads(args.params)
    code = (prelude + "\nPARAMS = "
            + _lua_literal(params) + "\n" + helper)
    with DFHackClient("127.0.0.1", args.port,
                      timeout=args.timeout) as client:
        out = client.run_lua_json(code, timeout=args.timeout)
    print(json.dumps(out, indent=1, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
