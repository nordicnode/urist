#!/usr/bin/env python3
"""Screen seed candidates for one scenario at short history (250y).

A full-history world gen takes ~30 min on this machine, so a dead
seed must not be found that way. Short-history (250y) screening is
a DEAD-SEED FILTER ONLY: a 250y count of 0 still means dead (no
counter-evidence — no 0-count seed has ever been run through the
verification gens), but a high 250y count does NOT predict a high
full-history count. The control is the proof: seed 20261127 gives
56 matches at true SMALL REGION 250y (measured 5x independently,
regions 6 and 7) but 0 matches at full history (S1). Screen the
registry seed first; if it is dead, walk seed+1, seed+2, ... and
accept the first seed with >= 5 fileresult matches. The
full-history gen 1 + gen 2 then confirm the accepted seed for
real; screening is a filter, not the verification. Measured
250y-vs-full pairs for every verified seed are in
scenarios/screening/calibration-250y-vs-full.json — read them
before assuming a screen count means anything about the verified
count: S2's accepted seed screens 4 at true 250y (below the bar)
and verifies at 6; S3 screens 9 and verifies at 9; S5 screens 55
and verifies at 55.

The control is a DETERMINISM smoke check, not a predictor: seed
20261127 + preset SMALL REGION 250Y + M2_PROFILE must give exactly
56 matches every time (see CONTROL_EXPECTED_MATCHES). If it gives
anything else, the screen pipeline (preset, nav, fileresult) has
drifted. A count of 0 would be the MEDIUM ISLAND fallback talking:
that is how the old "0 at 250y" was measured — the preset was
missing and DF fell back to a 1050y world. The expected value is
tied to the exact preset block, the profile, and DF 0.47.05:
re-baseline it if any of those change, do not widen it.

Bars (coordinator decision FLAG 1, 2026-12-05 — this track
changes none of them): the script's screen bar stays >= 5
(ACCEPT_BAR). Verification is two agreeing full-history gens. The
28–70 range is the precedent for judging a screen count strong
enough to spend verification gens on (S6: 610276 at 11 was held to
it, 610279 at 33 accepted) — track-level judgment, not a script
bar. Its endpoints are the fallback-era screen counts of S2 (70)
and S3 (28); at true 250y the accepted seeds span 4–55, so do not
cite 28–70 as a measured range.

Usage:
  .venv/bin/python scripts/screen_seeds.py --scenario S2 --region 7
  .venv/bin/python scripts/screen_seeds.py --scenario S2 --region 7 \\
      --seeds 110273 110274 110275
  .venv/bin/python scripts/screen_seeds.py --control
      # control only: seed 20261127 must give 56 matches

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
#: The SMALL REGION 250Y preset block, appended to a gen copy's
#: ``data/init/world_gen.txt`` when it is missing (see
#: ``ensure_preset_250y``). Grounded in the stock SMALL REGION block
#: (``third_party/df_47_05/data/init/world_gen.txt:487``): an exact
#: copy with TITLE retitled and END_YEAR 1050 -> 250, nothing else
#: changed. LF endings: DF reads them fine (proved live by the S5
#: track's worktree-local fix, 2026-12-05), and the existing file
#: bytes are preserved untouched -- only this block is appended.
PRESET_250Y_BLOCK = """[WORLD_GEN]
	[TITLE:SMALL REGION 250Y]
	[DIM:65:65]
	[EMBARK_POINTS:1504]
	[END_YEAR:250]
	[BEAST_END_YEAR:100:80]
	[REVEAL_ALL_HISTORY:1]
	[CULL_HISTORICAL_FIGURES:0]
	[ELEVATION:1:400:202:202]
	[RAINFALL:0:100:101:101]
	[TEMPERATURE:25:75:101:101]
	[DRAINAGE:0:100:101:101]
	[VOLCANISM:0:100:101:101]
	[SAVAGERY:0:100:101:101]
	[ELEVATION_FREQUENCY:1:1:1:1:1:1]
	[RAIN_FREQUENCY:1:1:1:1:1:1]
	[DRAINAGE_FREQUENCY:1:1:1:1:1:1]
	[TEMPERATURE_FREQUENCY:1:1:1:1:1:1]
	[SAVAGERY_FREQUENCY:1:1:1:1:1:1]
	[VOLCANISM_FREQUENCY:1:1:1:1:1:1]
	[POLE:NORTH_AND_OR_SOUTH]
	[MINERAL_SCARCITY:2500]
	[MEGABEAST_CAP:4]
	[SEMIMEGABEAST_CAP:9]
	[TITAN_NUMBER:3]
	[TITAN_ATTACK_TRIGGER:80:0:100000]
	[DEMON_NUMBER:22]
	[NIGHT_TROLL_NUMBER:11]
	[BOGEYMAN_NUMBER:11]
	[NIGHTMARE_NUMBER:11]
	[VAMPIRE_NUMBER:11]
	[WEREBEAST_NUMBER:11]
	[WEREBEAST_ATTACK_TRIGGER:50:5000:50000]
	[SECRET_NUMBER:22]
	[REGIONAL_INTERACTION_NUMBER:22]
	[DISTURBANCE_INTERACTION_NUMBER:22]
	[EVIL_CLOUD_NUMBER:11]
	[EVIL_RAIN_NUMBER:11]
	[GENERATE_DIVINE_MATERIALS:1]
	[ALLOW_DIVINATION:1]
	[ALLOW_DEMONIC_EXPERIMENTS:1]
	[ALLOW_NECROMANCER_EXPERIMENTS:1]
	[ALLOW_NECROMANCER_LIEUTENANTS:1]
	[ALLOW_NECROMANCER_GHOULS:1]
	[ALLOW_NECROMANCER_SUMMONS:1]
	[GOOD_SQ_COUNTS:6:63:127]
	[EVIL_SQ_COUNTS:6:63:127]
	[PEAK_NUMBER_MIN:3]
	[PARTIAL_OCEAN_EDGE_MIN:1]
	[COMPLETE_OCEAN_EDGE_MIN:0]
	[VOLCANO_MIN:1]
	[REGION_COUNTS:SWAMP:66:0:0]
	[REGION_COUNTS:DESERT:66:0:0]
	[REGION_COUNTS:FOREST:264:0:0]
	[REGION_COUNTS:MOUNTAINS:528:0:0]
	[REGION_COUNTS:OCEAN:528:0:0]
	[REGION_COUNTS:GLACIER:0:0:0]
	[REGION_COUNTS:TUNDRA:0:0:0]
	[REGION_COUNTS:GRASSLAND:528:0:0]
	[REGION_COUNTS:HILLS:528:0:0]
	[EROSION_CYCLE_COUNT:250]
	[RIVER_MINS:25:25]
	[PERIODICALLY_ERODE_EXTREMES:1]
	[OROGRAPHIC_PRECIPITATION:1]
	[SUBREGION_MAX:2750]
	[CAVERN_LAYER_COUNT:3]
	[CAVERN_LAYER_OPENNESS_MIN:0]
	[CAVERN_LAYER_OPENNESS_MAX:100]
	[CAVERN_LAYER_PASSAGE_DENSITY_MIN:0]
	[CAVERN_LAYER_PASSAGE_DENSITY_MAX:100]
	[CAVERN_LAYER_WATER_MIN:0]
	[CAVERN_LAYER_WATER_MAX:100]
	[HAVE_BOTTOM_LAYER_1:1]
	[HAVE_BOTTOM_LAYER_2:1]
	[LEVELS_ABOVE_GROUND:15]
	[LEVELS_ABOVE_LAYER_1:5]
	[LEVELS_ABOVE_LAYER_2:1]
	[LEVELS_ABOVE_LAYER_3:1]
	[LEVELS_ABOVE_LAYER_4:1]
	[LEVELS_ABOVE_LAYER_5:2]
	[LEVELS_AT_BOTTOM:1]
	[CAVE_MIN_SIZE:5]
	[CAVE_MAX_SIZE:25]
	[MOUNTAIN_CAVE_MIN:6]
	[NON_MOUNTAIN_CAVE_MIN:12]
	[ALL_CAVES_VISIBLE:0]
	[SHOW_EMBARK_TUNNEL:2]
	[TOTAL_CIV_NUMBER:10]
	[TOTAL_CIV_POPULATION:15000]
	[SITE_CAP:264]
	[PLAYABLE_CIVILIZATION_REQUIRED:1]
	[ELEVATION_RANGES:528:1056:528]
	[RAIN_RANGES:264:528:264]
	[DRAINAGE_RANGES:264:528:264]
	[SAVAGERY_RANGES:264:528:264]
	[VOLCANISM_RANGES:264:528:264]

"""


def ensure_preset_250y(df_dir: Path) -> bool:
    """Ensure the SMALL REGION 250Y preset exists in the gen copy's
    ``world_gen.txt``, appending ``PRESET_250Y_BLOCK`` when it is
    missing. Returns True when the block was appended, False when
    it was already present (idempotent -- a second run never
    duplicates the block). Raises EmbarkError when the file is
    missing, unreadable, or not a world_gen file at all: a screen
    run whose preset is missing must fail loud here, not fall back
    to MEDIUM ISLAND and screen a 1050y world. The existing file
    bytes are preserved exactly; only the block is appended (with
    a newline separator when the file does not end with one).
    """
    path = Path(df_dir) / "data" / "init" / "world_gen.txt"
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        raise embark.EmbarkError(
            f"ensure_preset_250y: no world_gen.txt in {path}") from None
    except OSError as exc:
        raise embark.EmbarkError(
            f"ensure_preset_250y: cannot read {path}: {exc}") from exc
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise embark.EmbarkError(
            f"ensure_preset_250y: {path} is not UTF-8: {exc}") from exc
    if "[WORLD_GEN]" not in text:
        raise embark.EmbarkError(
            f"ensure_preset_250y: {path} has no [WORLD_GEN] block "
            "(not a world_gen.txt?)")
    if "[TITLE:SMALL REGION 250Y]" in text:
        return False
    block = PRESET_250Y_BLOCK.encode("utf-8")
    if raw and not raw.endswith(b"\n"):
        block = b"\n" + block
    path.write_bytes(raw + block)
    print("screen_seeds: appended SMALL REGION 250Y preset to "
          f"{path}", flush=True)
    return True

#: A seed is accepted when fileresult finds at least this many
#: matches for M2_PROFILE. The bar is deliberately low: screening
#: filters out dead seeds, the full-history gens confirm the real
#: count. (S1's accepted seed gave 42 matches — but that count was
#: measured on the MEDIUM ISLAND fallback world, before the 250Y
#: preset existed; it is not a true-250y count. True-250y counts
#: for the verified seeds are in
#: scenarios/screening/calibration-250y-vs-full.json.)
ACCEPT_BAR = 5
#: The control seed, and the count it must give at true 250y.
#: 20261127 is dead at FULL history (0 matches, S1) but gives 56
#: matches at true SMALL REGION 250y — measured independently four
#: times (fresh gen region 7, --reuse-world same world, fresh gen
#: region 6, fresh gen region 7 by this rebaseline, fresh gen region
#: 7 via the --control path by this rebaseline, all 2026-12-05;
#: coordinator-log.md FLAG 1), so it is a
#: determinism smoke check, NOT a predictor: same seed + same
#: preset + same profile must give the same count every time. If it
#: gives anything else, the screen pipeline (preset, nav,
#: fileresult) has drifted. A count of 0 would be the MEDIUM ISLAND
#: fallback talking — that is how the old "0 at 250y" was measured
#: (preset missing, DF fell back to a 1050y world). The expected
#: value is tied to the exact preset block, M2_PROFILE, and DF
#: 0.47.05: re-baseline it if any of those change, do not widen it.
CONTROL_SEED = 20261127
CONTROL_EXPECTED_MATCHES = 56
#: How many seeds to try by default (registry seed, then +1, +2...).
DEFAULT_TRIES = 5


def candidates(registry_seed: int, tries: int = DEFAULT_TRIES) -> list[int]:
    """Seed walk: the registry seed, then +1, +2, ... (S1's accepted
    seed was its dead seed + 1, so the walk starts next door)."""
    return [registry_seed + i for i in range(tries)]


def accept(matches: int, bar: int = ACCEPT_BAR) -> bool:
    """A seed is accepted when fileresult finds >= bar matches."""
    return matches >= bar


def validate_control(matches: int,
                     expected: int = CONTROL_EXPECTED_MATCHES) -> bool:
    """The control seed must give exactly ``expected`` matches at
    true 250y (56 for seed 20261127). Anything else means the screen
    pipeline has drifted — the preset, the nav, or fileresult is
    not reproducing the measured count. This says nothing about
    full-history counts: the control itself is 56 at 250y and 0 at
    full history."""
    return matches == expected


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
    # The preset must exist before -gen runs: DF silently falls
    # back to the default set for an undefined preset name.
    ensure_preset_250y(df_dir)
    gen = embark.generate_world(df_dir, region, seed,
                                preset=PRESET_250Y, timeout=timeout,
                                reuse_world=reuse_world,
                                display=display, port=port)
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
                client, wid, display, df_dir=df_dir)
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
                    "must give 56 matches at true 250y) and exit")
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
