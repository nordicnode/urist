#!/usr/bin/env python3
"""focus-jumps-are-resets: raw-game focus sampler + jump hunter.

Reads focus straight from the game (soul.personality.needs via
probe_needs_fjr.lua over the DFHack RPC transport), never from
the harness's snapshot rendering. Subcommands:

  sample --out FILE     one sample, appended as a JSON line
  watch --seconds N --interval S --out FILE
                        unpause, sample every S seconds, re-pause
                        at the end (pause restored even on error)
  jumps --in FILE       report every per-dwarf per-need focus jump
                        >= --threshold between consecutive samples,
                        with the dwarf's job before/after and the
                        jobs that vanished between the samples

Usage (from the worktree):
  .venv/bin/python proof/focus-jumps-are-resets/focus_probe.py ...
(Use the MAIN repo .venv: the worktree has no .venv of its own.)
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKTREE = HERE.parent.parent
sys.path.insert(0, str(WORKTREE / "src"))

from dfagent_harness import actions  # noqa: E402
from dfagent_harness.observe import DFHackClient  # noqa: E402

RPC_PORT = 5017
PRELUDE = (WORKTREE / "src" / "dfagent_harness" / "lua" / "json.lua").read_text()
PROBE = (HERE / "probe_needs_fjr.lua").read_text()
CODE = PRELUDE + "\n" + PROBE


def sample(client: DFHackClient) -> dict:
    return client.run_lua_json(CODE, timeout=60.0)


def _needs_map(citizen: dict) -> dict[str, int]:
    out = {}
    for n in citizen.get("needs") or []:
        if isinstance(n, dict) and isinstance(n.get("focus"), int):
            out[n.get("need")] = n["focus"]
    return out


def cmd_sample(args: argparse.Namespace) -> int:
    with DFHackClient(port=RPC_PORT) as client:
        s = sample(client)
    with open(args.out, "a") as f:
        f.write(json.dumps(s) + "\n")
    print(
        f"tick={s['tick']} date={s['date']} paused={s['paused']} "
        f"citizens={len(s['citizens'])}"
    )
    for c in s["citizens"]:
        co = _needs_map(c).get("CraftObject")
        print(
            f"  #{c['id']} {c['name']}: CraftObject focus={co} job={c.get('job_type')}"
        )
    return 0


def cmd_watch(args: argparse.Namespace) -> int:
    with DFHackClient(port=RPC_PORT) as client:
        was_paused = actions.get_paused(client)
        print(f"was_paused={was_paused}; unpausing for {args.seconds}s ...", flush=True)
        actions.set_paused(client, False)
        end = time.monotonic() + args.seconds
        try:
            while True:
                s = sample(client)
                with open(args.out, "a") as f:
                    f.write(json.dumps(s) + "\n")
                print(
                    f"tick={s['tick']} date={s['date']} citizens={len(s['citizens'])}",
                    flush=True,
                )
                if time.monotonic() >= end:
                    break
                time.sleep(args.interval)
        finally:
            actions.set_paused(client, True)
            print(f"re-paused (was {was_paused})", flush=True)
    return 0


def cmd_jumps(args: argparse.Namespace) -> int:
    rows = [
        json.loads(line)
        for line in Path(args.infile).read_text().splitlines()
        if line.strip()
    ]
    thr = args.threshold
    found = 0
    for prev, cur in zip(rows, rows[1:]):
        prev_c = {c["id"]: c for c in prev["citizens"]}
        prev_jobs = {j["id"]: j for j in prev.get("jobs") or []}
        cur_jobs = {j["id"]: j for j in cur.get("jobs") or []}
        vanished = {jid: j for jid, j in prev_jobs.items() if jid not in cur_jobs}
        for c in cur["citizens"]:
            p = prev_c.get(c["id"])
            if p is None:
                continue
            pn, cn = _needs_map(p), _needs_map(c)
            for need, cf in cn.items():
                pf = pn.get(need)
                if pf is None:
                    continue
                delta = cf - pf
                if abs(delta) < thr:
                    continue
                found += 1
                mine = [j for j in vanished.values() if j.get("worker") == c["id"]]
                print(
                    f"tick {prev['tick']}->{cur['tick']} "
                    f"#{c['id']} {c['name']} {need}: "
                    f"{pf} -> {cf} (delta {delta:+d}) "
                    f"job {p.get('job_type')}#{p.get('job_id')} -> "
                    f"{c.get('job_type')}#{c.get('job_id')} "
                    f"vanished-jobs-mine={mine}"
                )
    print(f"{found} jumps >= {thr} in {len(rows)} samples")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("sample")
    p.add_argument("--out", required=True)
    p.set_defaults(fn=cmd_sample)
    p = sub.add_parser("watch")
    p.add_argument("--seconds", type=float, required=True)
    p.add_argument("--interval", type=float, default=10.0)
    p.add_argument("--out", required=True)
    p.set_defaults(fn=cmd_watch)
    p = sub.add_parser("jumps")
    p.add_argument("--in", dest="infile", required=True)
    p.add_argument("--threshold", type=int, default=1000)
    p.set_defaults(fn=cmd_jumps)
    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
