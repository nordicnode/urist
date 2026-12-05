#!/usr/bin/env python3
"""glm-vanish-test.py — minimal actor test for the vanishing dig
designation. NO daemon running: designate directly via act(), then
poll the designation + paused flag + game tick every 15s for 2 min
with the game unpaused (Space fallback allowed).

If the designation persists with no daemon, the daemon's tick is
the actor. If it vanishes with no daemon at all, it is DF-side.

Usage:
    /home/mikey/urist/.venv/bin/python glm-vanish-test.py \
        --repo ... --df-port 5020 --box 3,95,50 --secs 120
"""
import argparse
import sys
import time
from pathlib import Path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--df-port", type=int, default=5020)
    ap.add_argument("--box", default="3,95,50")
    ap.add_argument("--secs", type=int, default=120)
    args = ap.parse_args()
    sys.path.insert(0, str(Path(args.repo) / "src"))
    from dfagent_harness.actions import (  # noqa: E402
        act, _run_helper, set_paused, get_paused)
    from dfhack_rpc import DFHackClient  # noqa: E402

    box = tuple(int(v) for v in args.box.split(","))
    box6 = (box[0], box[1], box[2], box[0], box[1], box[2])
    client = DFHackClient("127.0.0.1", args.df_port, timeout=30.0)
    client.connect()

    def probe():
        try:
            p = _run_helper(
                client, "probe_dig.lua",
                {"x0": box6[0], "y0": box6[1], "z0": box6[2],
                 "x1": box6[3], "y1": box6[4], "z1": box6[5]})
            return p.get("dig_total")
        except Exception as exc:  # noqa: BLE001
            return f"probe error: {exc}"

    def tick():
        try:
            out = client.run_lua(
                "print(df.global.world.frame_counter)")
            txt = str(out).strip().splitlines()
            for line in txt:
                line = line.strip()
                if line.lstrip("-").isdigit():
                    return int(line)
            return f"unparsed: {out!r}"[:120]
        except Exception as exc:  # noqa: BLE001
            return f"tick error: {exc}"

    print(f"vanish-test: paused={get_paused(client)} "
          f"tick={tick()} desig={probe()}", flush=True)
    res = act(client, "designate_dig", box=list(box6), mode="dig")
    print(f"vanish-test: designate -> ok={res.ok} "
          f"reason={res.reason}", flush=True)
    print(f"vanish-test: desig after designate={probe()}", flush=True)
    try:
        set_paused(client, False)
        print(f"vanish-test: unpaused, paused now="
              f"{get_paused(client)}", flush=True)
    except Exception as exc:  # noqa: BLE001
        print(f"vanish-test: unpause FAILED: {exc}", flush=True)
    t0 = time.time()
    while time.time() - t0 < args.secs:
        time.sleep(15)
        el = round(time.time() - t0)
        print(f"vanish-test: t+{el}s paused={get_paused(client)} "
              f"tick={tick()} desig={probe()}", flush=True)
    print(f"vanish-test: final desig={probe()}", flush=True)
    try:
        set_paused(client, True)
        print(f"vanish-test: re-paused, paused={get_paused(client)}",
              flush=True)
    except Exception as exc:  # noqa: BLE001
        print(f"vanish-test: re-pause FAILED: {exc}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
