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
region dir and every fort save is cleared from the gen copy
before generating.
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
from dfagent_harness.deblibs import deblibs_ld_library_path  # noqa: E402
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


def _is_world_dir(path: Path) -> bool:
    """True when a save dir holds a DF world or a fort save.

    The world file is the ground truth, not the dir name: dated
    fort saves are usually ``region<N>-<date>``, but a preserved
    save copied back into data/save keeps its
    ``gen<N>-region<N>-<date>`` stem (the live fort's saves are
    ``gen2-region7-...``), and the live-play ``current`` dir holds
    a world.sav too. A dir with no world file is not a loadable
    save and is left alone.
    """
    return ((path / "world.sav").is_file()
            or (path / "world.dat").is_file())


def _clear_other_regions(df_dir: Path, region: int) -> None:
    """Remove every other world and every fort save from the gen copy.

    The embark navigation loads the (only) world without a fort;
    leftover worlds would make it load the wrong one, and any
    leftover fort save puts "Continue Playing" first on the title
    screen, which breaks the navigation the same way (the
    screen-preset-durable-home track's copy inherited 27
    ``gen2-region7-*`` fort saves and nav died twice, 2026-12-05).
    The gen copy is disposable (the originals live in
    scratch/m2-embark/df). A fresh DF copy has no data/save dir yet
    (DF creates it on first launch) — nothing to clear, so return
    instead of crashing (found on a fresh clone 2026-11-28).

    Only the disposable gen copy is ever touched: a dir is removed
    only when it is provably a world or a fort save — its name
    starts with ``region``, or it holds a world file. Anything else
    (an empty ``current`` dir, an unknown dir with no world file)
    is left alone, and a symlink is never followed: it fails loud
    instead. After clearing, any fort-bearing dir left behind
    (other than the kept region) raises instead of letting a
    broken nav fail later.
    """
    save_dir = df_dir / "data" / "save"
    if not save_dir.is_dir():
        return
    keep = f"region{region}"
    for child in save_dir.iterdir():
        if not child.is_dir() or child.name == keep:
            continue
        if not (child.name.startswith("region")
                or _is_world_dir(child)):
            continue
        if child.is_symlink():
            raise SystemExit(
                "generate_scenario: refusing to follow symlink "
                f"{child.name} in {save_dir} — clear it by hand")
        shutil.rmtree(child)
        print(f"generate_scenario: cleared {child.name}", flush=True)
    left = sorted(c.name for c in save_dir.iterdir()
                  if c.is_dir() and c.name != keep
                  and _is_world_dir(c))
    if left:
        raise SystemExit(
            "generate_scenario: fort saves survived cleanup in "
            f"{save_dir}: {left}")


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


def _finder_prelude(client: DFHackClient, df_dir: Path, wid: str,
                    display: str, timeout: float = 30.0,
                    tag: str = "diagnose") -> tuple[list[dict], dict]:
    """The embark_site prelude, shared by --diagnose and the probe.

    Profile, fileresult, f/l/f, scan, then 'q' to close the overlay.
    Returns (matches, target) with target the first match (topmost,
    then leftmost). Raises EmbarkError when the grid shows no match
    even though fileresult counted some.
    """
    embark.write_profile(df_dir, dict(embark.M2_PROFILE))
    count = embark.run_fileresult(client, df_dir, wid=wid,
                                  display=display)
    print(f"{tag}: fileresult count={count}", flush=True)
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
        print(f"{tag}: match grid empty (attempt {_attempt + 1}/3)",
              flush=True)
        time.sleep(10.0)
    if not matches:
        raise embark.EmbarkError(
            "fileresult said matches but the grid showed none")
    target = matches[0]
    # Overlay off before the key tests (the same 'q' embark_site sends).
    embark._keys_one(wid, display, "q", delay=0.5)
    time.sleep(1.0)
    state = embark.probe_embark(client, timeout=timeout)
    print(f"{tag}: probe after overlay close: {_probe_str(state)}",
          flush=True)
    return matches, target


def _probe_embark_state(client: DFHackClient, df_dir: Path, wid: str,
                        display: str,
                        timeout: float = 30.0) -> dict:
    """Dump the embark screen's full state around the 'e' press.

    The --diagnose battery (b2426f0) proved the sender and the rect
    are fine and 'e' is swallowed in every form, but it never asked
    the screen WHAT state it is in. The first probe (2026-11-29)
    dumped the 0.47.05 fields and killed the three state
    hypotheses: civ_idx 1 of 2 civs (a civ IS selected), every
    in_embark_* warning false at the site, finder_state -1 (None),
    page 0 (Biome) — the screen looks fully valid and 'e' still
    does nothing, in any form, with Enter after it. What the first
    probe did NOT test is the run-11 observation that the cursor
    would not move after a failed 'e' (move_cursor_to failed 3x
    for matches 2/3): a modal dialog swallowing input. A dialog
    the struct cannot see is possible — the wiki's embark page says
    the confirmation warns about nearby necromancer towers, and no
    in_embark_* bool covers towers. So this probe adds an arrow
    test after every key (a stuck cursor = a modal is open) and
    tries the confirm keys a bare 'e' never tried: Return, 'y'
    (the DF yes-confirm), Space, the other civilization, the other
    matches, 'e' again, the Lua confirm, and Escape last (it
    cancels a dialog, or leaves the screen). Stops at the setup
    screen when a path works — never saves a fort or writes a
    record.
    """
    def _dump(tag: str) -> dict:
        try:
            st = embark.probe_embark_state(client, timeout=timeout)
        except Exception as exc:  # noqa: BLE001 - diagnostic only
            print(f"probe: {tag}: state read failed: {exc}", flush=True)
            return {}
        print(f"probe: {tag}: {json.dumps(st, sort_keys=True)}",
              flush=True)
        return st

    def _screen() -> str:
        try:
            return embark._screen_name(client)
        except Exception as exc:  # noqa: BLE001 - diagnostic only
            return f"probe failed: {exc}"

    def _reached_setup() -> bool:
        try:
            embark._wait_screen(client, embark.SCREEN_SETUP, timeout=5.0)
            return True
        except embark.EmbarkError:
            return False

    def _arrow_test(tag: str) -> bool:
        """Left arrow, then Right to restore: moved = no modal.

        A modal dialog swallows cursor keys, so a cursor that does
        not move after 'e' means 'e' DID open something. The probe
        restores the cursor with Right when it moved, so the rect
        and the cursor stay where the test put them.
        """
        try:
            before = embark.probe_embark(client, timeout=timeout)
            c0 = (before["cursor"]["x"], before["cursor"]["y"])
            embark._keys_fast(wid, display, "Left")
            time.sleep(1.0)
            after = embark.probe_embark(client, timeout=timeout)
            c1 = (after["cursor"]["x"], after["cursor"]["y"])
            moved = c1 != c0
            print(f"probe: {tag}: arrow Left {c0} -> {c1} "
                  f"moved={moved}", flush=True)
            if moved:
                embark._keys_fast(wid, display, "Right")
                time.sleep(1.0)
            return moved
        except Exception as exc:  # noqa: BLE001 - diagnostic only
            print(f"probe: {tag}: arrow test failed: {exc}", flush=True)
            return False

    _dump("fresh")
    matches, target = _finder_prelude(client, df_dir, wid, display,
                                      timeout=timeout, tag="probe")
    print(f"probe: matches={len(matches)}, target={target}", flush=True)
    _dump("after-finder")
    embark.set_rect(client, wid, display, target["x"], target["y"],
                    timeout=timeout)
    _dump("after-set-rect")
    # Baseline: arrows must move the cursor before 'e' (run 11 had
    # them working at this point; the failure came after 'e').
    _arrow_test("baseline")

    # Phase 1: 'e' alone (the failing path, for the state record).
    ui._keys(wid, display, "e")
    time.sleep(2.0)
    print(f"probe: after-e screen={_screen()!r}", flush=True)
    _dump("after-e")
    if _reached_setup():
        print("probe: VERDICT: 'e' alone reached setup", flush=True)
        return {"embarked": True, "how": "e"}
    _arrow_test("after-e")
    # Phase 2: Return — the warning confirmation's confirm key.
    ui._keys(wid, display, "Return")
    time.sleep(2.0)
    print(f"probe: after-enter screen={_screen()!r}", flush=True)
    _dump("after-enter")
    if _reached_setup():
        print("probe: VERDICT: 'e' + Enter reached setup", flush=True)
        return {"embarked": True, "how": "e+enter"}
    _arrow_test("after-enter")
    # Phase 3: 'y' — the DF yes-confirm, for a warning window the
    # struct cannot see (a necromancer tower has no in_embark_*).
    ui._keys(wid, display, "y")
    time.sleep(2.0)
    print(f"probe: after-y screen={_screen()!r}", flush=True)
    _dump("after-y")
    if _reached_setup():
        print("probe: VERDICT: 'e' + y reached setup", flush=True)
        return {"embarked": True, "how": "e+y"}
    _arrow_test("after-y")
    # Phase 4: Space — the other common confirm key.
    ui._keys(wid, display, "space")
    time.sleep(2.0)
    print(f"probe: after-space screen={_screen()!r}", flush=True)
    _dump("after-space")
    if _reached_setup():
        print("probe: VERDICT: 'e' + Space reached setup", flush=True)
        return {"embarked": True, "how": "e+space"}
    _arrow_test("after-space")
    # Phase 5: the other civilization. The screen's civ_idx is 1
    # of 2 in S2 gen1; if that civ is the blocker, 'e' under the
    # other civ works. The dump's civs list names each civ's
    # entity_raw code (DWARF for a dwarven civ).
    st = _dump("before-civ-switch")
    civ_idx = st.get("civ_idx")
    civ_count = st.get("available_civs_count") or 0
    if isinstance(civ_idx, int) and civ_count >= 2:
        other = 1 - civ_idx if civ_idx in (0, 1) else 0
        try:
            res = embark.set_embark_civ(client, other, timeout=timeout)
            print(f"probe: set civ -> {res}", flush=True)
        except Exception as exc:  # noqa: BLE001 - diagnostic only
            print(f"probe: set civ failed: {exc}", flush=True)
        time.sleep(1.0)
        _dump("after-civ-switch")
        ui._keys(wid, display, "e")
        time.sleep(2.0)
        print(f"probe: after-e-civ{other} screen={_screen()!r}",
              flush=True)
        if _reached_setup():
            print(f"probe: VERDICT: 'e' with civ {other} reached "
                  f"setup", flush=True)
            return {"embarked": True, "how": f"e+civ{other}"}
        _arrow_test(f"after-e-civ{other}")
        try:
            embark.set_embark_civ(client, civ_idx, timeout=timeout)
        except Exception as exc:  # noqa: BLE001 - diagnostic only
            print(f"probe: restore civ failed: {exc}", flush=True)
        time.sleep(1.0)
        _dump("after-civ-restore")
    else:
        print(f"probe: civ switch skipped (civ_idx={civ_idx}, "
              f"count={civ_count})", flush=True)
    # Phases 6-7: the other matches. Match 1 (34,23) failed in
    # every form; a site-specific blocker (a necromancer tower the
    # struct cannot see, a bad tile) would let match 2 or 3 work.
    for mi in (1, 2):
        if mi >= len(matches):
            break
        m = matches[mi]
        try:
            embark.move_cursor_to(client, wid, display, m["x"], m["y"],
                                  timeout=timeout)
            embark.set_rect(client, wid, display, m["x"], m["y"],
                            timeout=timeout)
        except Exception as exc:  # noqa: BLE001 - diagnostic only
            print(f"probe: move to match {mi + 1} failed: {exc}",
                  flush=True)
            continue
        _dump(f"after-match{mi + 1}")
        ui._keys(wid, display, "e")
        time.sleep(2.0)
        print(f"probe: after-e-match{mi + 1} screen={_screen()!r}",
              flush=True)
        if _reached_setup():
            print(f"probe: VERDICT: 'e' at match {mi + 1} reached "
                  f"setup", flush=True)
            return {"embarked": True, "how": f"e+match{mi + 1}"}
        _arrow_test(f"after-e-match{mi + 1}")
    # Phase 8: 'e' again + Return (the first 'e' may have toggled
    # the confirmation off instead of opening it).
    ui._keys(wid, display, "e")
    time.sleep(2.0)
    _dump("after-e2")
    ui._keys(wid, display, "Return")
    time.sleep(2.0)
    print(f"probe: after-e2-enter screen={_screen()!r}", flush=True)
    if _reached_setup():
        print("probe: VERDICT: 'e' + Enter (2nd try) reached setup",
              flush=True)
        return {"embarked": True, "how": "e2+enter"}
    _arrow_test("after-e2-enter")
    # Phase 9: the Lua confirm + Return (same matrix, other sender).
    try:
        embark.confirm_embark(client, timeout=timeout)
    except Exception as exc:  # noqa: BLE001 - diagnostic only
        print(f"probe: Lua confirm failed: {exc}", flush=True)
    time.sleep(2.0)
    _dump("after-lua-confirm")
    ui._keys(wid, display, "Return")
    time.sleep(2.0)
    print(f"probe: after-lua-enter screen={_screen()!r}", flush=True)
    if _reached_setup():
        print("probe: VERDICT: Lua confirm + Enter reached setup",
              flush=True)
        return {"embarked": True, "how": "lua+enter"}
    _arrow_test("after-lua-enter")
    # Phase 10: Escape LAST — it cancels a dialog, or leaves the
    # screen for the title. If the screen changed, the run is over.
    ui._keys(wid, display, "Escape")
    time.sleep(2.0)
    print(f"probe: after-escape screen={_screen()!r}", flush=True)
    _dump("after-escape")
    if _reached_setup():
        print("probe: VERDICT: Escape reached setup (unexpected)",
              flush=True)
        return {"embarked": True, "how": "escape"}
    _arrow_test("after-escape")
    print("probe: VERDICT: no confirm path reached setup", flush=True)
    return {"embarked": False, "how": None}


def _probe_embark_matches(client: DFHackClient, df_dir: Path, wid: str,
                          display: str,
                          timeout: float = 30.0) -> dict:
    """Try 'e' at every finder match in order; report per match.

    Probe #4 (2026-11-29) found the split: match 1 (34,23) refuses
    'e' in every form (no warnings, no dialog, no state change),
    while match 2 (33,24) opens an aquifer warning dialog on 'e'
    and 'e' + Return reaches the setup screen — but an aquifer
    violates M2_PROFILE (Aquifer None), so match 2 is not a valid
    S2 site. This probe tests every match the same way and records,
    per match, the game's own warnings (in_embark_*, read after
    'e') and whether 'e' works. An aquifer dialog is CANCELLED
    with Escape (never confirmed — the site is out of profile),
    then the next match is tried. A match that embarks cleanly (no
    warnings, direct 'e' -> setup) is the fix path. Stops at the
    first clean embark; never saves a fort or writes a record.
    """
    def _dump(tag: str) -> dict:
        try:
            st = embark.probe_embark_state(client, timeout=timeout)
        except Exception as exc:  # noqa: BLE001 - diagnostic only
            print(f"probe: {tag}: state read failed: {exc}", flush=True)
            return {}
        print(f"probe: {tag}: {json.dumps(st, sort_keys=True)}",
              flush=True)
        return st

    def _screen() -> str:
        try:
            return embark._screen_name(client)
        except Exception as exc:  # noqa: BLE001 - diagnostic only
            return f"probe failed: {exc}"

    def _reached_setup() -> bool:
        try:
            embark._wait_screen(client, embark.SCREEN_SETUP, timeout=5.0)
            return True
        except embark.EmbarkError:
            return False

    def _arrow_test(tag: str) -> bool:
        try:
            before = embark.probe_embark(client, timeout=timeout)
            c0 = (before["cursor"]["x"], before["cursor"]["y"])
            embark._keys_fast(wid, display, "Left")
            time.sleep(1.0)
            after = embark.probe_embark(client, timeout=timeout)
            c1 = (after["cursor"]["x"], after["cursor"]["y"])
            moved = c1 != c0
            print(f"probe: {tag}: arrow Left {c0} -> {c1} "
                  f"moved={moved}", flush=True)
            if moved:
                embark._keys_fast(wid, display, "Right")
                time.sleep(1.0)
            return moved
        except Exception as exc:  # noqa: BLE001 - diagnostic only
            print(f"probe: {tag}: arrow test failed: {exc}", flush=True)
            return False

    _dump("fresh")
    matches, target = _finder_prelude(client, df_dir, wid, display,
                                      timeout=timeout, tag="probe")
    print(f"probe: matches={len(matches)}, target={target}", flush=True)
    warn_keys = ("in_embark_aquifer", "in_embark_salt",
                 "in_embark_large", "in_embark_narrow",
                 "in_embark_only_warning", "in_embark_civ_dying")
    for mi, m in enumerate(matches):
        if _screen() != "viewscreen_choose_start_sitest":
            print(f"probe: match{mi + 1}: not on embark screen "
                  f"({_screen()!r}), stopping", flush=True)
            break
        try:
            embark.move_cursor_to(client, wid, display, m["x"], m["y"],
                                  timeout=timeout)
            embark.set_rect(client, wid, display, m["x"], m["y"],
                            timeout=timeout)
        except Exception as exc:  # noqa: BLE001 - diagnostic only
            print(f"probe: match{mi + 1} {m}: move failed: {exc}",
                  flush=True)
            continue
        _dump(f"match{mi + 1}")
        ui._keys(wid, display, "e")
        time.sleep(2.0)
        print(f"probe: match{mi + 1} after-e screen={_screen()!r}",
              flush=True)
        st = _dump(f"match{mi + 1}-after-e")
        if _reached_setup():
            print(f"probe: VERDICT: clean embark at match {mi + 1} "
                  f"{m}", flush=True)
            return {"embarked": True, "how": f"e+match{mi + 1}",
                    "match": m}
        moved = _arrow_test(f"match{mi + 1}-after-e")
        if not moved:
            # A dialog is open: record the warnings, then cancel
            # it (never confirm — an aquifer site is out of
            # profile) and move on.
            warns = [k for k in warn_keys if st.get(k)]
            print(f"probe: match{mi + 1} {m}: dialog open, "
                  f"warnings={warns} (cancelled)", flush=True)
            ui._keys(wid, display, "Escape")
            time.sleep(2.0)
            if _screen() == "viewscreen_optionst":
                # Escape opened options instead of closing the
                # dialog; a second Escape returns to the embark
                # screen.
                ui._keys(wid, display, "Escape")
                time.sleep(2.0)
            print(f"probe: match{mi + 1} after-cancel "
                  f"screen={_screen()!r}", flush=True)
            continue
        # 'e' did nothing and no dialog: retry 'e' + Return once.
        ui._keys(wid, display, "e")
        time.sleep(2.0)
        ui._keys(wid, display, "Return")
        time.sleep(2.0)
        if _reached_setup():
            print(f"probe: VERDICT: embark at match {mi + 1} {m} "
                  f"on retry", flush=True)
            return {"embarked": True,
                    "how": f"e2+enter+match{mi + 1}", "match": m}
        print(f"probe: match{mi + 1} {m}: 'e' refused (no dialog, "
              f"no setup)", flush=True)
    print("probe: VERDICT: no match embarked", flush=True)
    return {"embarked": False, "how": None}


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
    try:
        matches, target = _finder_prelude(client, df_dir, wid,
                                          display, timeout=timeout)
    except embark.EmbarkError as exc:
        _note("scan", False, str(exc))
        return verdicts
    _note("scan", True, f"{len(matches)} match(es), first {matches[0]}")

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
    ap.add_argument("--probe-embark-state", action="store_true",
                    help="stop on the embark screen and dump the "
                    "screen's full state (finder/confirm/warnings/"
                    "civ) around the 'e' press, testing the confirm "
                    "paths a bare 'e' never tried ('e' + Return, "
                    "Lua confirm + Return); exits 0 without saving "
                    "a fort or writing a record")
    ap.add_argument("--probe-embark-matches", action="store_true",
                    help="stop on the embark screen and try 'e' at "
                    "every finder match in order, recording the "
                    "game's own warnings per match and cancelling "
                    "any warning dialog; stops at the first clean "
                    "embark; exits 0 without saving a fort or "
                    "writing a record")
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
        reuse_world=args.reuse_world or restored.get("restored", False),
        display=args.display, port=args.port)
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
        _wait_rpc(HOST, args.port)
        wid = _wait_window(args.display)
        if wid is None:
            print("generate_scenario: no DF window on "
                  f"{args.display}", file=sys.stderr)
            return 2
        with DFHackClient(HOST, args.port, timeout=30.0) as client:
            nav = embark.navigate_to_embark_screen(
                client, wid, args.display, df_dir=df_dir)
            print(f"generate_scenario: {nav}", flush=True)
            if args.diagnose:
                verdicts = _diagnose_embark(client, df_dir, wid,
                                            args.display)
                print("diagnose: verdicts:", flush=True)
                for name, verdict in verdicts.items():
                    print(f"diagnose:   {name}: {verdict}", flush=True)
                return 0
            if args.probe_embark_state:
                result = _probe_embark_state(client, df_dir, wid,
                                             args.display)
                print(f"probe: result: {result}", flush=True)
                return 0
            if args.probe_embark_matches:
                result = _probe_embark_matches(client, df_dir, wid,
                                               args.display)
                print(f"probe: result: {result}", flush=True)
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
        # Warnings the embark dialog carried that were confirmed
        # (not forbidden by the profile) — S2 gen1's site (34,23)
        # is salt water, which the game flags and the profile does
        # not forbid. Recorded, not hidden, so a later reader can
        # tell the site was warned. Not an AGREE_FIELDS member.
        "warnings_confirmed": fort.get("warnings_confirmed", []),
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
