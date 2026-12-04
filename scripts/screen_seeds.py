#!/usr/bin/env python3
"""Screen seed candidates for one scenario at short history (250y).

A full-history world gen takes ~30 min on this VM, so a dead seed
must not be found that way. Short-history (250y) worlds predict
full-history match counts: the control proves it (seed 20261127
gives 0 matches at 250y AND at full history for M2_PROFILE — S1,
2026-11-28). Screen the registry seed first; if it is dead, walk
seed+1, seed+2, ... and accept the first seed with >= 5 fileresult
matches. The full-history gen 1 + gen 2 then confirm the accepted
seed for real; screening is a filter, not the verification.

Usage:
  .venv/bin/python scripts/screen_seeds.py --scenario S2 --region 7
  .venv/bin/python scripts/screen_seeds.py --scenario S2 --region 7 \\
      --seeds 110273 110274 110275
  .venv/bin/python scripts/screen_seeds.py --control
      # control only: seed 20261127 must give 0 matches

One attempt = 250y world gen + launch + navigate to the embark
screen + fileresult count (no embark, no fort, no record). Runs on
the gen DF copy (scratch/scenario-gen-df, :97, RPC 5002), so it
never disturbs the supervised main+scratch stack. The result is
written to scenarios/screening/<id>.json (tried seeds + accepted
seed + control outcome).
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

HARNESS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HARNESS / "src"))
sys.path.insert(0, str(HARNESS / "scripts"))

from dfagent_harness import embark  # noqa: E402
from dfagent_harness import evaluation as ev  # noqa: E402
from dfagent_harness.deblibs import deblibs_ld_library_path  # noqa: E402
from dfhack_rpc import DFHackClient  # noqa: E402
import generate_scenario as gs  # noqa: E402

GEN_DF_DIR = HARNESS / "scratch" / "scenario-gen-df"
DISPLAY = ":97"
PORT = 5002
HOST = "127.0.0.1"
SCREENING_DIR = HARNESS / "scenarios" / "screening"

#: Short-history preset: same 65x65 world, 250 years of history.
PRESET_250Y = "SMALL REGION 250Y"
#: A seed is accepted when fileresult finds at least this many
#: matches for M2_PROFILE (S1's accepted seed gave 42; the bar is
#: deliberately low — screening filters out dead seeds, the
#: full-history gens confirm the real count).
ACCEPT_BAR = 5
#: The control seed: dead at full history (0 matches, S1) and dead
#: at 250y. If it ever gives matches, short-history screening no
#: longer predicts full-history counts and the method is broken.
CONTROL_SEED = 20261127
#: How many seeds to try by default (registry seed, then +1, +2...).
DEFAULT_TRIES = 5


def candidates(registry_seed: int, tries: int = DEFAULT_TRIES) -> list[int]:
    """Seed walk: the registry seed, then +1, +2, ... (S1's accepted
    seed was its dead seed + 1, so the walk starts next door)."""
    return [registry_seed + i for i in range(tries)]


def accept(matches: int, bar: int = ACCEPT_BAR) -> bool:
    """A seed is accepted when fileresult finds >= bar matches."""
    return matches >= bar


def validate_control(matches: int) -> bool:
    """The control seed must give 0 matches. Anything else means
    short-history screening does not predict full-history counts."""
    return matches == 0


def screen_one(df_dir: Path, region: int, seed: int,
               display: str = DISPLAY, port: int = PORT,
               timeout: float = 1800.0,
               reuse_world: bool = False) -> int:
    """Generate one 250y world and return its fileresult match count.

    No embark, no fort, no record — the world is left in the gen
    copy for the next attempt to clear. Raises EmbarkError (or
    SystemExit from the helpers) on any failure. With reuse_world,
    a present world file is taken as-is (generate_world's rule: an
    interrupted -gen leaves no region dir, so a present world file
    means a completed world) — the nav + fileresult below verify it
    loads, so a corrupt world fails loudly, not silently. Reuse is
    for recovering a world a VM replacement killed the run on, not
    for skipping work."""
    df_dir = Path(df_dir)
    os.environ["DISPLAY"] = display
    gs._clear_other_regions(df_dir, region)
    print(f"screen_seeds: region{region} seed={seed} "
          f"preset={PRESET_250Y} ...", flush=True)
    gen = embark.generate_world(df_dir, region, seed,
                                preset=PRESET_250Y, timeout=timeout,
                                reuse_world=reuse_world)
    print(f"screen_seeds: world generated: {gen}", flush=True)
    gs._set_rpc_port(df_dir, port)
    env = dict(os.environ)
    env["DISPLAY"] = display
    env["DFHACK_PORT"] = str(port)
    # Deblibs path built from the package list in
    # dfagent_harness.deblibs (single source of truth) — never from
    # a hand-written ldpath file, which went stale (2026-12-04).
    ld = deblibs_ld_library_path()
    if ld:
        env["LD_LIBRARY_PATH"] = ld
    proc = subprocess.Popen(["./dfhack"], cwd=df_dir, env=env,
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    try:
        gs._wait_rpc(HOST, port)
        wid = gs._wait_window(display)
        if wid is None:
            raise SystemExit(
                f"screen_seeds: no DF window on {display}")
        with DFHackClient(HOST, port, timeout=30.0) as client:
            nav = embark.navigate_to_embark_screen(
                client, wid, display)
            print(f"screen_seeds: {nav}", flush=True)
            embark.write_profile(df_dir, dict(embark.M2_PROFILE))
            count = embark.run_fileresult(client, df_dir, wid=wid,
                                          display=display)
            print(f"screen_seeds: seed={seed} matches={count}",
                  flush=True)
            return count, gen["reused"]
    finally:
        gs._kill_gen_df(df_dir)
        try:
            proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            proc.kill()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--scenario", default=None,
                    help="registry id, e.g. S2")
    ap.add_argument("--region", type=int, default=None,
                    help="world region number, e.g. 7")
    ap.add_argument("--seeds", type=int, nargs="*", default=None,
                    help="seed candidates to try in order (default: "
                    "registry seed, then +1, +2, ...)")
    ap.add_argument("--tries", type=int, default=DEFAULT_TRIES,
                    help="how many seeds to try when --seeds is not "
                    "given (default 5)")
    ap.add_argument("--control", action="store_true",
                    help="screen the control seed only (20261127, "
                    "must give 0 matches) and exit")
    ap.add_argument("--timeout", type=float, default=1800.0,
                    help="seconds allowed for the 250y world gen")
    ap.add_argument("--reuse-world", action="store_true",
                    help="reuse a complete world.dat already in the "
                    "gen copy for the region (recovery after a VM "
                    "replacement killed a run mid-screen)")
    ap.add_argument("--df-dir", default=str(GEN_DF_DIR))
    ap.add_argument("--display", default=DISPLAY)
    ap.add_argument("--port", type=int, default=PORT)
    args = ap.parse_args(argv)

    df_dir = Path(args.df_dir)
    if not df_dir.is_dir():
        print(f"screen_seeds: no such DF dir: {df_dir}",
              file=sys.stderr)
        return 2

    if args.control:
        region = args.region if args.region is not None else 7
        count, _reused = screen_one(df_dir, region, CONTROL_SEED,
                                    display=args.display,
                                    port=args.port,
                                    timeout=args.timeout,
                                    reuse_world=args.reuse_world)
        ok = validate_control(count)
        print(f"screen_seeds: CONTROL seed={CONTROL_SEED} "
              f"matches={count} valid={ok}", flush=True)
        return 0 if ok else 1

    if args.scenario is None or args.region is None:
        print("screen_seeds: --scenario and --region are required "
              "(or --control)", file=sys.stderr)
        return 2
    registry = ev.load_scenarios()
    by_id = {s["id"]: s for s in registry["scenarios"]}
    scenario = by_id.get(args.scenario)
    if scenario is None:
        print(f"screen_seeds: unknown scenario {args.scenario}",
              file=sys.stderr)
        return 2
    if scenario.get("kind") != "seeded-embark":
        print(f"screen_seeds: {args.scenario} is not a seeded "
              "embark", file=sys.stderr)
        return 2
    seeds = args.seeds if args.seeds else candidates(
        scenario["world_seed"], args.tries)

    tried: list[dict] = []
    accepted: int | None = None
    for i, seed in enumerate(seeds):
        # --reuse-world recovers ONE world: the first seed's, the
        # one a VM replacement killed the run on. Every later seed
        # must generate fresh — generate_world's reuse path does not
        # check the seed, so reusing past the first seed would
        # re-screen the same world and report its count as the new
        # seed's (that bug burned the first S2 run: 110274-110277
        # all "measured" 110273's world, 3 matches each).
        try:
            count, reused = screen_one(df_dir, args.region, seed,
                                       display=args.display,
                                       port=args.port,
                                       timeout=args.timeout,
                                       reuse_world=args.reuse_world
                                       and i == 0)
        except embark.EmbarkError as exc:
            # A seed whose world gen crashes DF (rc=134) is a dead
            # seed, not a screening failure: record it and move on.
            # (S2: 110274 crashes full-history at ~16 min, 110275
            # crashes 250y at ~15s.) Anything else — a nav failure,
            # a missing window — raises SystemExit and still aborts
            # the run, because that is the environment, not the seed.
            print(f"screen_seeds: seed={seed} CRASHED during gen "
                  f"({exc}); skipping", file=sys.stderr)
            tried.append({"seed": seed, "matches": None,
                          "crashed": True})
            continue
        tried.append({"seed": seed, "matches": count,
                      "reused": reused})
        if accept(count):
            accepted = seed
            break
    record = {
        "scenario": args.scenario,
        "region": args.region,
        "preset": PRESET_250Y,
        "bar": ACCEPT_BAR,
        "tried": tried,
        "accepted_seed": accepted,
        "harness_commit": ev.current_harness_commit(),
        "screened_at": datetime.now(timezone.utc).isoformat(),
    }
    SCREENING_DIR.mkdir(parents=True, exist_ok=True)
    record_path = SCREENING_DIR / f"{args.scenario}.json"
    record_path.write_text(json.dumps(record, indent=2),
                           encoding="utf-8")
    print(f"screen_seeds: record {record_path}", flush=True)
    print(json.dumps(record, indent=2), flush=True)
    if accepted is None:
        print("screen_seeds: NO seed accepted "
              f"(tried {len(tried)}, bar {ACCEPT_BAR})",
              file=sys.stderr)
        return 1
    print(f"screen_seeds: ACCEPTED seed={accepted} "
          f"({tried[-1]['matches']} matches)", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
