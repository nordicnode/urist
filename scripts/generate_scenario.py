#!/usr/bin/env python3
"""Generate one benchmark scenario live from its registry entry.

Usage:
  .venv/bin/python scripts/generate_scenario.py --scenario S1 \\
      --region 6 --generation 1
  .venv/bin/python scripts/generate_scenario.py --scenario S1 \\
      --region 6 --generation 2 --compare scenarios/records/S1-gen1.json

One invocation = one generation: world gen (seed from the registry)
+ embark at the first match (topmost, then leftmost) + quicksave +
a JSON record (match count, picked site, start state). Run it twice
per scenario; the second run re-generates from the same entry and
compares match count + start state. A scenario is verified only
when both generations agree; the registry is updated then, not
before.

With --diagnose it stops on the embark screen instead of embarking
and runs the key/rect diagnostic battery (run-11 follow-up: the
batched sender's arrows and the Lua confirm both failed there while
the one-key sender's f/l/q worked), prints one PASS/FAIL line per
test, and exits without saving a fort or writing a record.

Runs on its own DF copy (scratch/scenario-gen-df, :97, RPC 5002)
so it never disturbs the supervised main+scratch stack. The
navigation loads the (only) world without a fort, so every other
region dir is cleared from the gen copy before generating.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

HARNESS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HARNESS / "src"))
sys.path.insert(0, str(HARNESS / "scripts"))

from dfagent_harness import embark  # noqa: E402
from dfagent_harness.actions import set_paused  # noqa: E402
from dfagent_harness import evaluation as ev  # noqa: E402
from dfagent_harness import ui  # noqa: E402
from dfhack_rpc import DFHackClient  # noqa: E402

GEN_DF_DIR = HARNESS / "scratch" / "scenario-gen-df"
DISPLAY = ":97"
PORT = 5002
HOST = "127.0.0.1"
RECORDS_DIR = HARNESS / "scenarios" / "records"
SAVES_DIR = HARNESS / "scenario-saves"
#: World backups live outside the scratch DF tree (gitignored via
#: scratch/; home survives VM replacements), one dir per world:
#: scratch/scenario-world-backups/region<N>-seed<S>/. A lost world
#: is restored from here instead of regenerated (30+ min); the
#: deterministic regen from seed is the last resort, not the first.
BACKUP_ROOT = HARNESS / "scratch" / "scenario-world-backups"

# Fields that must agree between two generations for the scenario
# to count as verified (registry: match count + start state).
AGREE_FIELDS = ("matches", "citizens", "drink_units", "year",
                "season", "target_x", "target_y")


def records_agree(a: dict, b: dict) -> list[str]:
    """Fields in AGREE_FIELDS that differ between two records.

    Empty means the generations agree. Comparison is by value,
    so a record written by an older script shape still compares.
    """
    return [f for f in AGREE_FIELDS if a.get(f) != b.get(f)]


def _reused_world_is_embarkable(gen: dict) -> bool:
    """A reused world is embarkable only when it is pre-save.

    A save renames world.dat to world.sav, and the title screen
    offers "Start Playing" only for a world WITHOUT a fort
    (verified live 2026-11-27: absent while every world had a fort;
    and again by the restore proof 2026-11-28: the nav failed 3
    tries on a restored world.sav world). A reused post-save world
    therefore cannot be freshly embarked through this script — the
    caller fails fast instead of launching DF and flailing at the
    title screen. A restored world.sav backup is still worth
    keeping: it preserves the world + fort for Continue Playing.
    """
    if not gen.get("reused"):
        return True
    return not str(gen.get("world_file", "")).endswith("world.sav")


def _restore_if_needed(df_dir, region: int, seed: int,
                       backup_root) -> dict:
    """Restore a backed-up world, falling back to regen on failure.

    A restore that fails verification must not kill the run: the
    deterministic regen from seed is the last resort, and it is
    still available. The failure is logged, not swallowed silently.
    """
    try:
        return embark.restore_world(df_dir, region, seed, backup_root)
    except embark.EmbarkError as exc:  # noqa: BLE001 - fall back
        print(f"generate_scenario: world restore failed ({exc}); "
              "regenerating from seed", file=sys.stderr)
        return {"restored": False}


def _backup_fresh_world(df_dir, region: int, seed: int,
                        backup_root) -> dict | None:
    """Back up a freshly generated world; a backup failure warns
    but never kills a good generation. The world was already
    generated — losing the run over a backup failure would waste
    the 30+ min that just went into it."""
    try:
        return embark.backup_world(df_dir, region, seed, backup_root)
    except embark.EmbarkError as exc:  # noqa: BLE001 - warn only
        print(f"generate_scenario: world backup failed ({exc}); "
              "continuing without a backup", file=sys.stderr)
        return None


def _wait_rpc(host: str, port: int, timeout: float = 180.0) -> None:
    import socket
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with socket.create_connection((host, port), timeout=2.0):
                return
        except OSError:
            time.sleep(2.0)
    raise SystemExit(f"generate_scenario: RPC port {port} never came up")


def _wait_window(display: str, timeout: float = 120.0) -> str | None:
    """Poll for the DF window; a single check after RPC is racy.

    The second gen-1 re-run died on a single df_window_id check
    right after RPC came up: the window lookup returned None even
    though the DF was healthy (a manual launch the same hour had
    the window up before RPC). One xdotool call is one sample of
    a moving target on a slow box — poll for up to two minutes
    instead of betting the run on a single sample.
    """
    deadline = time.time() + timeout
    while time.time() < deadline:
        wid = ui.df_window_id(display)
        if wid is not None:
            return wid
        time.sleep(2.0)
    return None


def _clear_other_regions(df_dir: Path, region: int) -> None:
    """Remove every region dir except the one being generated.

    The embark navigation loads the (only) world without a fort;
    leftover worlds would make it load the wrong one. The gen copy
    is disposable (the originals live in scratch/m2-embark/df).
    A fresh DF copy has no data/save dir yet (DF creates it on
    first launch) — nothing to clear, so return instead of
    crashing (found on a fresh clone 2026-11-28).
    """
    save_dir = df_dir / "data" / "save"
    if not save_dir.is_dir():
        return
    for child in save_dir.iterdir():
        if not child.is_dir() or not child.name.startswith("region"):
            continue
        if child.name == f"region{region}":
            continue
        shutil.rmtree(child)
        print(f"generate_scenario: cleared {child.name}", flush=True)


def _save_fort(client, df_dir: Path, region: int,
               timeout: float = 120.0) -> Path | None:
    """Save the fort via the daemon's verified autosave mechanism.

    DFHack's `quicksave` command shows an overlay whose render()
    sets the autosave flag — but the overlay never renders while the
    game is paused, so no save lands (daemon._quicksave_if_due,
    verified live 2026-11-27). Set the flag directly via Lua and
    unpause so the main loop processes it; the autosave writes a
    dated backup folder. The game is re-paused in a finally — a save
    must never leave it running. Returns the new backup dir, or None
    if none appeared. The quicksave-then-poll approach does NOT work
    here: the dated dir never appears while the game stays paused
    (S1 gen 1, 2026-11-28: 180 s of polling after quicksave, no dir).
    """
    save_root = df_dir / "data" / "save"
    before = {p.name for p in save_root.iterdir()
              if p.is_dir() and p.name.startswith(f"region{region}")}
    try:
        client.run_lua("df.global.ui.main.autosave_request = true",
                       timeout=30.0)
    except Exception as exc:  # noqa: BLE001 - flag failed, no save
        print(f"generate_scenario: autosave flag failed: {exc}",
              file=sys.stderr)
        return None
    try:
        set_paused(client, False)
    except Exception as exc:  # noqa: BLE001 - unpause may still land
        # A timeout here does NOT mean the game stayed paused: the
        # request can land while its response is lost (the game is
        # busy writing the save). The dated dir is the ground truth,
        # so poll for it anyway instead of giving up (S1 gen 1,
        # 2026-11-28: SetPauseState timed out after 30 s, yet the
        # autosave still wrote region6-01050-01-15).
        print(f"generate_scenario: unpause uncertain ({exc}); "
              "polling for the save dir anyway", file=sys.stderr)
    try:
        deadline = time.time() + timeout
        while time.time() < deadline:
            time.sleep(2.0)
            now = {p.name for p in save_root.iterdir()
                   if p.is_dir()
                   and p.name.startswith(f"region{region}")}
            new = now - before
            if new:
                return sorted(save_root / n for n in new)[-1]
    finally:
        try:
            set_paused(client, True)
        except Exception:  # noqa: BLE001 - re-pause is best-effort
            pass
    return None


def _find_fort_save(df_dir: Path, region: int) -> Path:
    """The fort save dir created by the embark (region<N>-...)."""
    save_dir = df_dir / "data" / "save"
    cands = [c for c in save_dir.iterdir()
             if c.is_dir() and c.name.startswith(f"region{region}-")]
    if not cands:
        raise SystemExit(
            f"generate_scenario: no fort save dir for region{region}")
    cands.sort(key=lambda c: c.stat().st_mtime)
    return cands[-1]


def _kill_gen_df(df_dir: Path) -> None:
    """Stop the gen DF by PID after confirming its cwd."""
    import reload_fort as rf
    killed = rf.kill_df(df_dir)
    print(f"generate_scenario: killed gen DF pids {killed}", flush=True)


def _set_rpc_port(df_dir: Path, port: int) -> None:
    """Point the gen DF copy's remote server at ``port``.

    The copy was cloned from scratch/m2-embark/df, whose
    remote-server.json says 5001 — but this script waits on 5002.
    The first gen-1 re-run died exactly that way: the DF loaded
    fine and stderr.log said "Listening on port 5001" while the
    script waited 180 s on 5002 and gave up. Writing the config
    here (and setting DFHACK_PORT, the documented override, to
    the same value) makes the script own its port instead of
    trusting whatever the disposable copy happens to carry.
    """
    cfg = df_dir / "dfhack-config" / "remote-server.json"
    cfg.write_text(json.dumps({"allow_remote": False, "port": port},
                              indent="\t") + "\n")
    print(f"generate_scenario: RPC port set to {port}", flush=True)


def _probe_str(state: dict) -> str:
    """One-line summary of a probe_embark result (full rect included).

    rect_max/w/h matter here, not just rect_min: run 11 never
    showed them, so a degenerate rect (Lua-written min with a max
    that did not take) is still compatible with everything seen.
    """
    if not state.get("ok"):
        return f"NOT-OK: {state.get('error', state)}"
    return (
        f"cursor=({state['cursor']['x']},{state['cursor']['y']}) "
        f"rect_min=({state['rect_min']['x']},{state['rect_min']['y']}) "
        f"rect_max=({state['rect_max']['x']},{state['rect_max']['y']}) "
        f"rect={state['rect_w']}x{state['rect_h']} "
        f"biome={state.get('biome_idx')}")


def _diagnose_embark(client: DFHackClient, df_dir: Path, wid: str,
                     display: str, timeout: float = 30.0) -> dict:
    """Run the embark key/rect diagnostic battery, print verdicts.

    Run-11 facts it discriminates (S2 gen1, 2026-11-28): the scan
    swept the cursor through 10 viewport centres, so the batched
    sender's arrows WORKED with the overlay open; after the overlay
    closed, the same sender's arrows did not move the cursor at
    all, and both the xdotool 'e' and the Lua SETUP_EMBARK feed
    left the screen unchanged — while the one-key sender's f/l/q
    worked throughout. Each test isolates one variable:

    - windows: more than one visible Dwarf_Fortress window means
      the window id itself is suspect.
    - arrow-closed-fast / arrow-closed-slow: the same Left arrow
      through the batched sender vs the one-key sender, overlay
      closed. Tells us whether the sender or the screen state is
      at fault.
    - rect-4x4-after-lua: whether set_rect's Lua write leaves a
      real 4x4 rect (max included), or a degenerate one the game
      would refuse to embark from.
    - arrow-after-lua-rect: whether the Lua rect write itself is
      what breaks the arrows.
    - e-via-slow-keys / e-via-lua-confirm: the 'e' itself, each
      route on its own. A pass here stops the battery: the game
      embarked, so the diagnostic has done its job.
    - rect-key-u: whether a rect key moves the rect through the
      one-key sender (the keys-only rect path, if the Lua rect
      turns out to be the problem).

    Never embarks except when a test itself succeeds (T5/T6), and
    never saves a fort or writes a record.
    """
    verdicts: dict[str, str] = {}

    def _note(name: str, ok: bool, detail: str = "") -> None:
        verdicts[name] = ("PASS" if ok else "FAIL") + (
            f": {detail}" if detail else "")
        print(f"diagnose: {name}: {verdicts[name]}", flush=True)

    # 0. Windows on the display (rule out a stale-window id).
    try:
        xdotool = shutil.which("xdotool")
        out = subprocess.run(
            [xdotool, "search", "--onlyvisible", "--class",
             "Dwarf_Fortress"],
            capture_output=True, text=True, timeout=10,
            env={"DISPLAY": display, "PATH": "/usr/bin:/bin"},
        )
        wins = [ln.strip() for ln in out.stdout.splitlines()
                if ln.strip()]
        print(f"diagnose: windows on {display}: {wins} "
              f"(in use: {wid})", flush=True)
        _note("windows", len(wins) == 1,
              f"{len(wins)} window(s), in use {wid}")
    except Exception as exc:  # noqa: BLE001 - diagnostic only
        _note("windows", False, f"list failed: {exc}")

    # Prelude (the same calls embark_site makes): profile,
    # fileresult, f/l/f, scan, q.
    embark.write_profile(df_dir, dict(embark.M2_PROFILE))
    count = embark.run_fileresult(client, df_dir, wid=wid,
                                  display=display)
    print(f"diagnose: fileresult count={count}", flush=True)
    embark._keys_one(wid, display, "f", delay=0.5)
    time.sleep(1.0)
    embark._keys_one(wid, display, "l", delay=0.5)
    time.sleep(1.0)
    embark._keys_one(wid, display, "f", delay=0.5)
    time.sleep(2.0)
    matches: list[dict] = []
    for _attempt in range(3):
        matches = embark.scan_matches(client, wid, display,
                                      timeout=timeout)
        if matches:
            break
        print(f"diagnose: match grid empty (attempt {_attempt + 1}/3)",
              flush=True)
        time.sleep(10.0)
    if not matches:
        _note("scan", False,
              "fileresult said matches but the grid showed none")
        return verdicts
    _note("scan", True, f"{len(matches)} match(es), first {matches[0]}")
    target = matches[0]

    # Overlay off before the key tests (the same 'q' embark_site sends).
    embark._keys_one(wid, display, "q", delay=0.5)
    time.sleep(1.0)
    state = embark.probe_embark(client, timeout=timeout)
    print(f"diagnose: probe after overlay close: {_probe_str(state)}",
          flush=True)

    def _cursor(st: dict) -> tuple[int, int]:
        c = st.get("cursor", {})
        return (int(c.get("x", -1)), int(c.get("y", -1)))

    def _move_test(name: str, send) -> tuple[bool, object]:
        """Send one Left arrow via ``send``; report if the cursor moved."""
        try:
            before = _cursor(embark.probe_embark(client,
                                                 timeout=timeout))
            send()
            time.sleep(0.5)
            after = _cursor(embark.probe_embark(client,
                                                timeout=timeout))
            moved = after != before
            _note(name, moved, f"{before} -> {after}")
            return moved, after
        except Exception as exc:  # noqa: BLE001 - diagnostic only
            _note(name, False, f"error: {exc}")
            return False, None

    # T1: arrow via the batched sender, overlay closed.
    moved_fast, _ = _move_test(
        "arrow-closed-fast",
        lambda: embark._keys_fast(wid, display, "Left"))
    if moved_fast:
        embark._keys_fast(wid, display, "Right")
        time.sleep(0.5)
    # T2: arrow via the one-call-per-key sender, overlay closed.
    moved_slow, _ = _move_test(
        "arrow-closed-slow",
        lambda: ui._keys(wid, display, "Left"))
    if moved_slow:
        ui._keys(wid, display, "Right")
        time.sleep(0.5)

    # T3: the rect after a Lua write — full size, not just rect_min.
    try:
        embark.set_rect(client, wid, display, target["x"],
                        target["y"], timeout=timeout)
        st = embark.probe_embark(client, timeout=timeout)
        print(f"diagnose: probe after set_rect: {_probe_str(st)}",
              flush=True)
        ok_rect = (st.get("ok") and int(st["rect_w"]) == 4
                   and int(st["rect_h"]) == 4)
        _note("rect-4x4-after-lua", bool(ok_rect),
              f"rect={st.get('rect_w')}x{st.get('rect_h')}"
              if st.get("ok") else str(st.get("error")))
    except Exception as exc:  # noqa: BLE001 - diagnostic only
        _note("rect-4x4-after-lua", False, f"error: {exc}")

    # T4: arrow again after the Lua rect write.
    moved_after, _ = _move_test(
        "arrow-after-lua-rect",
        lambda: embark._keys_fast(wid, display, "Left"))
    if moved_after:
        embark._keys_fast(wid, display, "Right")
        time.sleep(0.5)

    # T5/T6: 'e' itself. Cursor back on the match first, with the
    # sender that worked (slow one if it did, else fast).
    sender = ui._keys if moved_slow else embark._keys_fast
    try:
        cur = _cursor(embark.probe_embark(client, timeout=timeout))
        dx = target["x"] - cur[0]
        dy = target["y"] - cur[1]
        keys = ((["Right"] * dx if dx > 0 else ["Left"] * (-dx))
                + (["Down"] * dy if dy > 0 else ["Up"] * (-dy)))
        if keys:
            sender(wid, display, *keys)
            time.sleep(0.5)
        cur2 = _cursor(embark.probe_embark(client, timeout=timeout))
        print(f"diagnose: cursor for 'e' test: {cur2} "
              f"(target {target})", flush=True)
    except Exception as exc:  # noqa: BLE001 - diagnostic only
        print(f"diagnose: cursor reposition failed: {exc}", flush=True)

    for name, fn in (
            ("e-via-slow-keys",
             lambda: ui._keys(wid, display, "e")),
            ("e-via-lua-confirm",
             lambda: embark.confirm_embark(client, timeout=timeout))):
        try:
            fn()
            try:
                embark._wait_screen(client, embark.SCREEN_SETUP,
                                    timeout=10.0)
                _note(name, True, "reached setup screen")
                return verdicts  # embarked; stop the battery here
            except embark.EmbarkError:
                scr = embark._screen_name(client)
                _note(name, False, f"screen still {scr!r}")
        except Exception as exc:  # noqa: BLE001 - diagnostic only
            _note(name, False, f"error: {exc}")

    # T7: rect keys via the slow sender (does 'u' move the rect?).
    try:
        before = embark.probe_embark(client, timeout=timeout)
        ui._keys(wid, display, "u")
        time.sleep(0.5)
        after = embark.probe_embark(client, timeout=timeout)
        r0 = (before.get("rect_min", {}).get("x"),
              before.get("rect_min", {}).get("y"))
        r1 = (after.get("rect_min", {}).get("x"),
              after.get("rect_min", {}).get("y"))
        _note("rect-key-u", r1 != r0, f"rect_min {r0} -> {r1}")
    except Exception as exc:  # noqa: BLE001 - diagnostic only
        _note("rect-key-u", False, f"error: {exc}")

    return verdicts


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--scenario", required=True,
                    help="registry id, e.g. S1")
    ap.add_argument("--region", type=int, required=True,
                    help="world region number, e.g. 6")
    ap.add_argument("--generation", type=int, required=True,
                    choices=[1, 2])
    ap.add_argument("--compare", default=None,
                    help="gen-1 record to compare a gen-2 run against")
    ap.add_argument("--timeout", type=float, default=1800.0,
                    help="seconds allowed for world gen (default 1800; "
                    "measured 25+ min CPU on this VM, so pass 3600 "
                    "for a fresh generation)")
    ap.add_argument("--reuse-world", action="store_true",
                    help="skip -gen when a complete world already "
                    "exists for the region (a timed-out run whose DF "
                    "finished the world afterwards). A complete world "
                    "is world.dat (pristine) or world.sav (embarked "
                    "and saved); when the region dir is missing but "
                    "a backup exists, it is restored first (see "
                    "--backup-root). A reused post-save (world.sav) "
                    "world is refused before DF launches: the title "
                    "screen offers no fresh embark on a fort-bearing "
                    "world. Never for gen 2: a comparison "
                    "run must regenerate from the seed.")
    ap.add_argument("--backup-root", default=str(BACKUP_ROOT),
                    help="where whole-region world backups live "
                    "(default scratch/scenario-world-backups)")
    ap.add_argument("--df-dir", default=str(GEN_DF_DIR))
    ap.add_argument("--display", default=DISPLAY)
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--diagnose", action="store_true",
                    help="stop on the embark screen and run the "
                    "key/rect diagnostic battery instead of "
                    "embarking; prints one PASS/FAIL line per test "
                    "and exits 0 without saving a fort or writing "
                    "a record")
    args = ap.parse_args(argv)

    registry = ev.load_scenarios()
    by_id = {s["id"]: s for s in registry["scenarios"]}
    scenario = by_id.get(args.scenario)
    if scenario is None:
        print(f"generate_scenario: unknown scenario {args.scenario}",
              file=sys.stderr)
        return 2
    if scenario.get("kind") != "seeded-embark":
        print(f"generate_scenario: {args.scenario} is not a "
              "seeded embark", file=sys.stderr)
        return 2
    seed = scenario["world_seed"]
    profile = scenario.get("profile", "M2_PROFILE")
    if profile != "M2_PROFILE":
        print(f"generate_scenario: unknown profile {profile}",
              file=sys.stderr)
        return 2

    df_dir = Path(args.df_dir)
    if not df_dir.is_dir():
        print(f"generate_scenario: no such DF dir: {df_dir}",
              file=sys.stderr)
        return 2
    # World gen and the DF itself both need the gen display (not
    # :99 — that belongs to the supervised main DF).
    os.environ["DISPLAY"] = args.display

    _clear_other_regions(df_dir, args.region)
    print(f"generate_scenario: {args.scenario} gen{args.generation} "
          f"region{args.region} seed={seed} ...", flush=True)
    # A lost world is restored from backup instead of regenerated
    # (30+ min) — but only on a gen-1 run, which establishes the
    # world. A gen-2 run must regenerate from the seed to prove
    # determinism, so it never restores, reuses, or backs up. A
    # restored world is then reused, never regenerated over.
    restored = {"restored": False}
    if args.generation == 1:
        restored = _restore_if_needed(df_dir, args.region, seed,
                                      args.backup_root)
        print(f"generate_scenario: world restore: {restored}",
              flush=True)
    gen = embark.generate_world(
        df_dir, args.region, seed,
        timeout=args.timeout,
        reuse_world=args.reuse_world or restored.get("restored", False))
    print(f"generate_scenario: world generated: {gen}", flush=True)
    if not _reused_world_is_embarkable(gen):
        print("generate_scenario: reused world is post-save "
              "(world.sav) — the title screen offers no fresh embark "
              "on a fort-bearing world (verified live 2026-11-28). "
              "Regenerate from seed, or restore a pre-save "
              "(world.dat) backup.", file=sys.stderr)
        return 2
    # A freshly generated world is backed up whole (world.dat state,
    # before any embark) so a later loss costs a copy, not a regen.
    # Gen-2 skips this: its world is identical by determinism and
    # gen 1 already backed it up.
    if not gen["reused"] and args.generation == 1:
        backed = _backup_fresh_world(df_dir, args.region, seed,
                                     args.backup_root)
        print(f"generate_scenario: world backed up: {backed}",
              flush=True)

    _set_rpc_port(df_dir, args.port)

    env = dict(os.environ)
    env["DISPLAY"] = args.display
    env["DFHACK_PORT"] = str(args.port)
    # SDL2 (via sdl12-compat) prefers the Wayland driver when
    # WAYLAND_DISPLAY is set and ignores DISPLAY — on a Wayland
    # desktop the DF window would open on the real screen instead
    # of the Xvfb display. Force X11 unless the caller set a
    # driver explicitly (found on a Wayland desktop 2026-11-28).
    env.setdefault("SDL_VIDEODRIVER", "x11")
    ldpath = HARNESS / "scratch" / "deblibs-ldpath.txt"
    if ldpath.is_file():
        env["LD_LIBRARY_PATH"] = ldpath.read_text().strip()
    proc = subprocess.Popen(["./dfhack"], cwd=df_dir, env=env,
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    try:
        _wait_rpc(HOST, args.port)
        wid = _wait_window(args.display)
        if wid is None:
            print("generate_scenario: no DF window on "
                  f"{args.display}", file=sys.stderr)
            return 2
        with DFHackClient(HOST, args.port, timeout=30.0) as client:
            nav = embark.navigate_to_embark_screen(
                client, wid, args.display)
            print(f"generate_scenario: {nav}", flush=True)
            if args.diagnose:
                verdicts = _diagnose_embark(client, df_dir, wid,
                                            args.display)
                print("diagnose: verdicts:", flush=True)
                for name, verdict in verdicts.items():
                    print(f"diagnose:   {name}: {verdict}", flush=True)
                return 0
            fort = embark.embark_site(
                client, df_dir, wid, args.display,
                profile=dict(embark.M2_PROFILE))
            print(f"generate_scenario: FORT LOADED: {fort}",
                  flush=True)
            saved = _save_fort(client, df_dir, args.region)
            if saved is None:
                print("generate_scenario: fort save did not land",
                      file=sys.stderr)
                return 2
            print(f"generate_scenario: fort saved at {saved}",
                  flush=True)
    finally:
        _kill_gen_df(df_dir)
        try:
            proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            proc.kill()

    fort_save = _find_fort_save(df_dir, args.region)
    dest = SAVES_DIR / args.scenario / f"gen{args.generation}-{fort_save.name}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(fort_save, dest)
    print(f"generate_scenario: fort save preserved at {dest}",
          flush=True)

    target = fort.get("target") or {}
    record = {
        "scenario": args.scenario,
        "generation": args.generation,
        "region": args.region,
        "world_seed": seed,
        "preset": gen.get("preset", "SMALL REGION"),
        "matches": fort.get("matches"),
        "scanned": fort.get("scanned"),
        "target_x": target.get("x"),
        "target_y": target.get("y"),
        "citizens": fort.get("citizens"),
        "drink_units": fort.get("drink_units"),
        "food_units": fort.get("food_units"),
        "wood": fort.get("wood"),
        "year": fort.get("year"),
        "season": fort.get("season"),
        "year_tick": fort.get("year_tick"),
        "paused": fort.get("paused"),
        "save": str(dest.relative_to(HARNESS)),
        "harness_commit": ev.current_harness_commit(),
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }
    RECORDS_DIR.mkdir(parents=True, exist_ok=True)
    record_path = RECORDS_DIR / f"{args.scenario}-gen{args.generation}.json"
    record_path.write_text(json.dumps(record, indent=2),
                           encoding="utf-8")
    print(f"generate_scenario: record {record_path}", flush=True)
    print(json.dumps(record, indent=2), flush=True)

    if args.compare:
        prev = json.loads(Path(args.compare).read_text(
            encoding="utf-8"))
        differing = records_agree(prev, record)
        if differing:
            print("generate_scenario: GENERATIONS DIFFER on: "
                  + ", ".join(differing), file=sys.stderr)
            return 1
        print("generate_scenario: generations AGREE on "
              + ", ".join(AGREE_FIELDS), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
