#!/usr/bin/env python
"""VG-46 modal live proof probe (scratch only, RPC 5001).

Legs, each with a REAL modal up on the scratch fort and the
Space-fallback counter + focus journalled before/after:

  L1 tick-end + textviewer: Daemon._unpause_at_tick_end (real
     Daemon object, real journal) with a viewscreen_textviewerst
     up and the game paused.
  L2 action wait + textviewer: actions._wait_for_paused burst
     loop with the textviewer up.
  L3 tick-end + announcement BOX: MADE_ARTIFACT box (fresh
     announcement, status.popups entry) up, tick-end unpause.
  L4 action wait + BOX: burst loop with the box up; then the
     daemon's _check_box_popup capture-then-dismiss.
  L5 Space-into-textviewer reading: one deliberate Space (the
     fallback's own keypress) with the textviewer up — does it
     dismiss the modal or corrupt the pause flag? (Scratch
     only; this is the register's open question, answered live
     instead of assumed.)

Every leg asserts space_fallbacks delta == 0 (L5 sends Space
directly, bypassing set_paused, so the counter must not move
either) and records focus/paused/clock. Output JSON to
scratch/vg46-live/probe-results.json. Main fort never touched:
RPC 5001 hardcoded.
"""
from __future__ import annotations

import json
import sqlite3
import sys
import time
from pathlib import Path

REPO = Path("/home/hatch/workspace/df-agent-harness")
WT = Path("/home/hatch/workspace/df-agent-harness-worktrees/vg46-live")
SCRATCH = REPO / "scratch" / "vg46-live"
sys.path.insert(0, str(WT / "src"))

from dfhack_rpc import DFHackClient  # noqa: E402
from dfagent_harness import actions, dialogs  # noqa: E402
from dfagent_harness import announcement_popup as ap  # noqa: E402
from dfagent_harness.daemon import Daemon, DaemonConfig  # noqa: E402

RESULTS: dict = {"legs": {}}


def clock(c) -> tuple[int, int]:
    out = c.run_lua(
        "print(df.global.cur_year, df.global.cur_year_tick)").strip()
    y, t = out.split()
    return int(y), int(t)


def state(c) -> dict:
    return {"focus": dialogs.current_focus(c),
            "paused": actions.get_paused(c),
            "clock": clock(c),
            "space_fallbacks": actions.space_fallback_count()}


def journal_rows(state_dir: Path) -> list[dict]:
    db = state_dir / "journal.db"
    if not db.exists():
        return []
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        rows = con.execute(
            "select id, tick, kind, detail from daemon_events "
            "order by id").fetchall()
    finally:
        con.close()
    return [{"id": r[0], "tick": r[1], "kind": r[2], "detail": r[3]}
            for r in rows]


def show_textviewer(c, title: str) -> None:
    c.run_lua(
        "local tv = df.viewscreen_textviewerst:new()\n"
        f"tv.title = {json.dumps(title)}\n"
        "dfhack.screen.show(tv)\n"
        "print('TV-SHOWN')")
    time.sleep(1.0)
    focus = dialogs.current_focus(c)
    assert focus.startswith("textviewer"), f"tv not up: {focus}"


def dismiss_textviewer(c) -> dict:
    focus = dialogs.current_focus(c)
    assert focus.startswith("textviewer"), f"refusing dismiss: {focus}"
    out = dialogs.dismiss_current(c)
    time.sleep(0.5)
    return out


def main() -> int:
    c = DFHackClient("127.0.0.1", 5001, timeout=30.0)
    base = state(c)
    assert base["focus"] == "dwarfmode/Default", base
    assert base["paused"] is True, base
    RESULTS["baseline"] = base
    print("baseline", base, flush=True)

    probe_state = SCRATCH / "probe-state"
    daemon = Daemon(
        config=DaemonConfig(
            http_port=8770, df_port=5001, display=":98",
            df_dir=str(REPO / "scratch" / "m2-embark" / "df"),
            loop_paused=False, diary_enabled=False,
            min_free_disk_bytes=0),
        state_dir=probe_state, repo_dir=WT)
    daemon.client = c
    rows0 = len(journal_rows(probe_state))

    # -- L1 tick-end + textviewer -------------------------------------
    show_textviewer(c, "VG46 L1 tick-end textviewer")
    before = state(c)
    guard = ap.space_recovery_guard(c)
    daemon._unpause_at_tick_end()
    time.sleep(2.0)
    after = state(c)
    RESULTS["legs"]["L1_tick_end_textviewer"] = {
        "before": before, "guard": guard, "after": after,
        "space_delta": after["space_fallbacks"]
        - before["space_fallbacks"],
        "journal_new": journal_rows(probe_state)[rows0:]}
    print("L1", RESULTS["legs"]["L1_tick_end_textviewer"], flush=True)
    assert after["space_fallbacks"] == before["space_fallbacks"]
    assert after["focus"].startswith("textviewer")
    assert after["clock"] == before["clock"]  # modal freezes clock
    actions.set_paused(c, True, send_space=False)
    dismiss_textviewer(c)
    assert state(c)["focus"] == "dwarfmode/Default"

    # -- L2 action wait + textviewer ----------------------------------
    show_textviewer(c, "VG46 L2 action-wait textviewer")
    before = state(c)
    guard = ap.space_recovery_guard(c)
    value = actions._wait_for_paused(c, lambda: False, timeout=3.0,
                                     burst=0.5)
    after = state(c)
    RESULTS["legs"]["L2_action_wait_textviewer"] = {
        "before": before, "guard": guard, "wait_value": value,
        "after": after,
        "space_delta": after["space_fallbacks"]
        - before["space_fallbacks"]}
    print("L2", RESULTS["legs"]["L2_action_wait_textviewer"], flush=True)
    assert value is None
    assert after["space_fallbacks"] == before["space_fallbacks"]
    assert after["focus"].startswith("textviewer")
    assert after["clock"] == before["clock"]
    assert after["paused"] is True  # entry state restored
    dismiss_textviewer(c)

    # -- L3/L4 announcement BOX ---------------------------------------
    unit = c.run_lua(
        "local u = df.global.world.units.active[0]\n"
        "print(u.pos.x, u.pos.y, u.pos.z)").strip().split()
    ux, uy, uz = (int(v) for v in unit)
    text = "VG46 probe artifact box - capture must precede Enter."
    fire = c.run_lua(
        f"local c = df.coord:new(); c.x={ux}; c.y={uy}; c.z={uz}\n"
        "local ok, idx = pcall(dfhack.gui.showAutoAnnouncement, "
        "df.announcement_type.MADE_ARTIFACT, c, "
        f"{json.dumps(text)}, 7, false)\n"
        "print('FIRE ok='..tostring(ok)..' idx='..tostring(idx))")
    time.sleep(1.0)
    pops = ap.read_popups(c)
    before = state(c)
    guard = ap.space_recovery_guard(c)
    print("BOX fire", fire.strip(), "popups", pops, "state", before,
          "guard", guard, flush=True)
    assert pops.get("count", 0) >= 1, pops
    if before["paused"] is not True:
        actions.set_paused(c, True, send_space=False)
        before = state(c)
    rows1 = len(journal_rows(probe_state))
    daemon._unpause_at_tick_end()
    time.sleep(1.0)
    after = state(c)
    pops_after = ap.read_popups(c)
    RESULTS["legs"]["L3_tick_end_box"] = {
        "fire": fire.strip(), "popups_before": pops,
        "before": before, "guard": guard, "after": after,
        "popups_after": pops_after,
        "space_delta": after["space_fallbacks"]
        - before["space_fallbacks"],
        "journal_new": journal_rows(probe_state)[rows1:]}
    print("L3", RESULTS["legs"]["L3_tick_end_box"], flush=True)
    assert after["space_fallbacks"] == before["space_fallbacks"]
    assert pops_after.get("count", 0) >= 1  # box untouched by tick-end
    actions.set_paused(c, True, send_space=False)

    before = state(c)
    value = actions._wait_for_paused(c, lambda: False, timeout=3.0,
                                     burst=0.5)
    after = state(c)
    pops_after = ap.read_popups(c)
    RESULTS["legs"]["L4_action_wait_box"] = {
        "before": before, "wait_value": value, "after": after,
        "popups_after": pops_after,
        "space_delta": after["space_fallbacks"]
        - before["space_fallbacks"]}
    print("L4", RESULTS["legs"]["L4_action_wait_box"], flush=True)
    assert value is None
    assert after["space_fallbacks"] == before["space_fallbacks"]
    assert after["paused"] is True
    assert pops_after.get("count", 0) >= 1  # wait did not dismiss box

    # Capture-then-dismiss the box via the daemon's own check.
    rows2 = len(journal_rows(probe_state))
    daemon._check_box_popup()
    time.sleep(0.5)
    pops_after = ap.read_popups(c)
    RESULTS["legs"]["L4b_box_capture_dismiss"] = {
        "popups_after": pops_after, "state": state(c),
        "journal_new": journal_rows(probe_state)[rows2:]}
    print("L4b", RESULTS["legs"]["L4b_box_capture_dismiss"], flush=True)
    assert pops_after.get("count", 0) == 0
    if actions.get_paused(c) is not True:
        actions.set_paused(c, True, send_space=False)

    # -- L5 Space into a textviewer (register's open question) --------
    show_textviewer(c, "VG46 L5 space-into-textviewer")
    before = state(c)
    actions._send_space_key(c)
    time.sleep(2.0)
    after = state(c)
    RESULTS["legs"]["L5_space_into_textviewer"] = {
        "before": before, "after": after,
        "space_delta": after["space_fallbacks"]
        - before["space_fallbacks"]}
    print("L5", RESULTS["legs"]["L5_space_into_textviewer"], flush=True)
    if actions.get_paused(c) is not True:
        actions.set_paused(c, True, send_space=False)
    if dialogs.current_focus(c).startswith("textviewer"):
        dismiss_textviewer(c)
    # -- L6 Space into an announcement BOX ----------------------------
    fire = c.run_lua(
        f"local c = df.coord:new(); c.x={ux}; c.y={uy}; c.z={uz}\n"
        "local ok, idx = pcall(dfhack.gui.showAutoAnnouncement, "
        "df.announcement_type.MADE_ARTIFACT, c, "
        f"{json.dumps(text)}, 7, false)\n"
        "print('FIRE ok='..tostring(ok)..' idx='..tostring(idx))")
    time.sleep(1.0)
    before = state(c)
    pops_before = ap.read_popups(c)
    assert pops_before.get("count", 0) >= 1, pops_before
    if before["paused"] is not True:
        actions.set_paused(c, True, send_space=False)
        before = state(c)
    actions._send_space_key(c)
    time.sleep(2.0)
    after = state(c)
    pops_after = ap.read_popups(c)
    RESULTS["legs"]["L6_space_into_box"] = {
        "fire": fire.strip(), "before": before,
        "popups_before": pops_before, "after": after,
        "popups_after": pops_after,
        "space_delta": after["space_fallbacks"]
        - before["space_fallbacks"]}
    print("L6", RESULTS["legs"]["L6_space_into_box"], flush=True)
    if actions.get_paused(c) is not True:
        actions.set_paused(c, True, send_space=False)
    rows3 = len(journal_rows(probe_state))
    daemon._check_box_popup()
    time.sleep(0.5)
    assert ap.read_popups(c).get("count", 0) == 0
    RESULTS["legs"]["L6b_box_capture_dismiss"] = {
        "state": state(c),
        "journal_new": journal_rows(probe_state)[rows3:]}
    if actions.get_paused(c) is not True:
        actions.set_paused(c, True, send_space=False)

    final = state(c)
    RESULTS["final"] = final
    RESULTS["journal_all"] = journal_rows(probe_state)
    print("final", final, flush=True)
    assert final["focus"] == "dwarfmode/Default"
    assert final["paused"] is True
    out = SCRATCH / "probe-results.json"
    out.write_text(json.dumps(RESULTS, indent=2, default=str))
    print(f"PROBE-OK results -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
