#!/usr/bin/env python
"""VG-12 live scratch rig (VM only).

Real DF falls on a scratch stack (:98 / RPC 5001, DF dir =
main checkout scratch/m2-embark/df, no daemon), real
fort_watch.poll_once against real save folders. Only systemd
is injected (unit_state/restarter): there are no scratch
systemd units, and installing any would touch the live stack.

Sequence:
 1. Load base save, kill every citizen (blood_count=0,
    scratch staging), unpause -> real game-over fall, kill DF
    by PID (cwd-verified). Base folder is world.dat-only.
 2. Watcher poll with unit=failed and a restarter that fails:
    restore lands from the newest dated backup, restart
    fails, pending crash enters the 1800s backoff.
 3. Suppression leg: immediate re-poll does not retry.
 4. Pointer moves to the dated backup (daemon-quicksave
    shape), DF relaunches and loads THAT folder, fort falls
    again for real, DF killed. Base restored copy untouched.
 5. Old code (git HEAD fort_watch) detect_crash on this exact
    state inside the backoff -> None (the blind spot).
 6. New code poll_once inside the backoff -> fresh crash
    detected now (H7 escalation journaled, pending cleared,
    new signature), not after the backoff.

Main fort (:99/5000/8766) is never touched. Stack recorded
with teardown_scratch.py; teardown in finally.
"""
from __future__ import annotations

import json
import os
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

REPO = Path("/home/hatch/workspace/df-agent-harness")
WT = Path("/home/hatch/workspace/df-agent-harness-worktrees"
          "/vg12-backoff-fall")
VENV = REPO / ".venv" / "bin" / "python"
SCRATCH = REPO / "scratch" / "vg12-backoff-fall"
SCRATCH_DF = REPO / "scratch" / "m2-embark" / "df"
CLEAN = REPO / "saves-clean" / "region2-00125-04-01-clean"
SAVE = "region2-00125-04-12"
BACKUPS = (f"{SAVE}-00125-07-01", f"{SAVE}-00129-07-03")
DISPLAY = ":98"
DF_PORT = 5001
HTTP_PORT = 8770
STATE_DIR = SCRATCH / "state"
STACK_JSON = SCRATCH / "stack.json"

sys.path.insert(0, str(WT / "src"))
sys.path.insert(0, str(WT / "scripts"))

RESULTS: dict = {}


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def port_free(port: int) -> bool:
    # Connect probe first: a plain bind fails on TIME_WAIT
    # sockets left by the previous scratch DF (observed
    # 2026-12-14) even though nothing listens.
    with socket.socket() as s:
        s.settimeout(1.0)
        if s.connect_ex(("127.0.0.1", port)) == 0:
            return False
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def df_pids() -> list[int]:
    out = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            if (entry / "comm").read_text().strip() \
                    != "Dwarf_Fortress":
                continue
            if os.readlink(entry / "cwd") != str(SCRATCH_DF):
                continue
        except OSError:
            continue
        out.append(int(entry.name))
    return out


def mem_available_mb() -> int:
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith("MemAvailable:"):
            return int(line.split()[1]) // 1024
    return 0


def launch_df(xvfb_pid: int) -> int:
    from dfagent_harness import deblibs
    env = dict(os.environ)
    env["DISPLAY"] = DISPLAY
    ld = deblibs.deblibs_ld_library_path(REPO)
    if ld:
        env["LD_LIBRARY_PATH"] = ld
    fh = open(SCRATCH / "scratch-df.log", "ab")
    wrap = subprocess.Popen(["./dfhack"], cwd=str(SCRATCH_DF),
                            env=env, stdout=fh,
                            stderr=subprocess.STDOUT,
                            start_new_session=True)
    log(f"DF wrapper pid {wrap.pid}")
    from dfhack_rpc import DFHackClient
    from dfagent_harness import actions
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        cand = DFHackClient("127.0.0.1", DF_PORT, timeout=10.0)
        try:
            actions.get_paused(cand)
            cand.close()
            break
        except Exception:
            cand.close()
            time.sleep(2.0)
    else:
        raise SystemExit("scratch RPC never came up")
    pids = df_pids()
    assert len(pids) == 1, f"expected 1 scratch DF, got {pids}"
    # Record the stack for teardown (re-recorded per launch;
    # the last record is the one teardown verifies).
    subprocess.run(
        [str(VENV), str(WT / "scripts" / "teardown_scratch.py"),
         "record", "--track", "vg12-backoff-fall",
         "--df-dir", str(SCRATCH_DF),
         "--state-dir", str(STATE_DIR),
         "--display", DISPLAY,
         "--http-port", str(HTTP_PORT),
         "--df-port", str(DF_PORT),
         "--df-pid", str(pids[0]),
         "--xvfb-pid", str(xvfb_pid),
         "--out", str(STACK_JSON)],
        check=True, capture_output=True, text=True)
    log(f"stack recorded: DF pid {pids[0]} Xvfb {xvfb_pid}")
    return pids[0]


def load_and_fall(save: str, label: str) -> dict:
    """Load save, verify citizens, kill them all, unpause,
    wait for the real game-over, kill DF by PID."""
    from dfhack_rpc import DFHackClient
    from dfagent_harness import actions
    from dfagent_harness.observe import collect
    c = DFHackClient("127.0.0.1", DF_PORT, timeout=30.0)
    c.run_command("load-save", save)
    st: dict = {}
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        try:
            st = (collect(c, sections=("status",)) or {}).get(
                "status") or {}
        except Exception:
            st = {}
        if str(st.get("focus") or "").startswith("dwarfmode") \
                and citizens_of(st) > 0:
            break
        time.sleep(1.5)
    else:
        raise SystemExit(f"{label}: fort never loaded {st}")
    paused = actions.get_paused(c)
    log(f"{label}: loaded {save} focus={st.get('focus')} "
        f"citizens={citizens_of(st)} paused={paused} "
        f"date={st.get('date')}")
    assert paused is True
    citizens_before = citizens_of(st)
    # Real quicksave cycle (the daemon's save path): does the
    # save commit leave the loaded folder world.dat-only?
    try:
        c.run_command("quicksave", timeout=120.0)
        time.sleep(5.0)
        log(f"{label}: quicksave done, focus="
            f"{c.run_lua('print(dfhack.gui.getCurFocus())').strip()}")
    except Exception as exc:
        log(f"{label}: quicksave failed {exc!r}")
    out = c.run_lua(
        "local n=0 for _,u in ipairs(df.global.world.units.active) "
        "do if dfhack.units.isCitizen(u) then "
        "u.body.blood_count=0 n=n+1 end end print('killed',n)")
    log(f"{label}: {out.strip()}")
    c.run_lua("df.global.pause_state=false")
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        try:
            st = (collect(c, sections=("status",)) or {}).get(
                "status") or {}
        except Exception:
            st = {}
        if citizens_of(st) == 0:
            break
        time.sleep(1.5)
    else:
        raise SystemExit(f"{label}: citizens never reached 0 {st}")
    log(f"{label}: citizens=0 focus={st.get('focus')} "
        f"date={st.get('date')}")
    # Let the game's own game-over flow run: textviewer ->
    # export_region -> title (map unload). Only the unload
    # leaves the folder world.dat-only (live 2026-12-14: a
    # loaded/fallen-but-not-unloaded folder still holds
    # world.sav; killing DF there is loadable, not the crash
    # signature). Dismiss screens programmatically, the
    # daemon's LP-16 route (dfhack.screen.dismiss).
    deadline = time.monotonic() + 240
    focus = ""
    while time.monotonic() < deadline:
        # Focus via Lua directly: collect status is empty at
        # the title screen (no fort loaded, observed
        # 2026-12-14 rig run: {} after export_region dismiss).
        try:
            focus = c.run_lua(
                "print(dfhack.gui.getCurFocus())").strip()
        except Exception:
            focus = ""
        if focus.startswith("title"):
            break
        if not df_pids():
            # DF exited on map unload after export_region
            # dismiss (observed 2026-12-14: focus probe goes
            # empty, pid gone — the clean game-over exit).
            focus = "df-exited-after-unload"
            break
        if focus and not focus.startswith("dwarfmode"):
            out = c.run_lua(
                "local s=dfhack.gui.getCurViewscreen() "
                "print('dismiss', dfhack.gui.getCurFocus()) "
                "dfhack.screen.dismiss(s)")
            log(f"{label}: {out.strip()}")
            time.sleep(2.0)
        else:
            time.sleep(1.5)
    else:
        raise SystemExit(
            f"{label}: game-over flow never reached title "
            f"focus={focus!r}")
    log(f"{label}: FALLEN focus={focus} citizens=0")
    c.close()
    pids = df_pids()
    if not pids:
        log(f"{label}: DF already exited (clean game-over exit)")
        return {"citizens_before": citizens_before,
                "focus_after_fall": focus}
    assert len(pids) == 1, pids
    os.kill(pids[0], signal.SIGKILL)
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline and df_pids():
        time.sleep(0.5)
    assert not df_pids(), "scratch DF did not die"
    log(f"{label}: DF pid {pids[0]} killed, gone")
    return {"citizens_before": citizens_before,
            "focus_after_fall": focus}


def citizens_of(st: dict) -> int:
    # Live status shape: population.citizens (observed
    # 2026-12-14 rig run 1: focus dwarfmode/Default,
    # population.citizens=7, no top-level citizens key).
    pop = st.get("population") or {}
    n = pop.get("citizens")
    return n if isinstance(n, int) else 0


def folder_state(save_dir: Path, name: str) -> str:
    d = save_dir / name
    return (f"sav={(d / 'world.sav').is_file()} "
            f"dat={(d / 'world.dat').is_file()}")


def stage_dat_only(save_root: Path, name: str, label: str) -> None:
    """Ensure the fallen folder is world.dat-only.

    Live falls leave the base world.dat-only (VG-10 incident
    2026-11-29, fall 19, and every crash-path resurrection
    since). A scratch load-save + fall + unload leaves
    world.sav in place (observed 2026-12-14: DF loads via a
    current/ copy and the loaded folder is untouched until a
    save commit; the live stack's daemon quicksave cycle is
    what produces the dat_only signature). If the real
    quicksave leg above did not produce it, stage the exact
    live-observed on-disk shape by renaming sav -> dat, and
    say so in the log/proof."""
    d = save_root / name
    if (d / "world.sav").is_file() and not (d / "world.dat").exists():
        (d / "world.sav").rename(d / "world.dat")
        log(f"{label}: STAGED dat_only (renamed world.sav -> "
            f"world.dat in {name}; live-observed fall shape)")
    else:
        log(f"{label}: folder already {folder_state(save_root, name)}")


def main() -> int:
    avail = mem_available_mb()
    log(f"MemAvailable {avail} MB")
    if avail < 350:
        raise SystemExit(
            f"only {avail} MB available; refusing to launch a "
            "scratch DF next to the main fort")
    for port in (DF_PORT, HTTP_PORT):
        if not port_free(port):
            raise SystemExit(f"port {port} busy")
    if Path(f"/tmp/.X11-unix/X{DISPLAY[1:]}").exists():
        raise SystemExit(f"X socket {DISPLAY} exists")
    if df_pids():
        raise SystemExit("scratch DF already running")
    cfg = json.loads((SCRATCH_DF / "dfhack-config"
                      / "remote-server.json").read_text())
    assert cfg.get("port") == DF_PORT, cfg

    SCRATCH.mkdir(parents=True, exist_ok=True)
    if STATE_DIR.exists():
        shutil.rmtree(STATE_DIR)
    STATE_DIR.mkdir(parents=True)
    save_root = SCRATCH_DF / "data" / "save"
    for name in (SAVE, *BACKUPS):
        dest = save_root / name
        if dest.exists():
            shutil.rmtree(dest)
        shutil.copytree(CLEAN, dest, symlinks=True)
    for entry in list(save_root.iterdir()):
        if entry.is_dir() and entry.name.startswith(SAVE + "-dead-"):
            shutil.rmtree(entry)
    log(f"save tree: base {SAVE} + backups {BACKUPS} "
        "from saves-clean")

    import fort_watch as fw
    from dfagent_harness import fort_reload as fr
    # Journal: one ticked live row (daemon's last write shape).
    journal = STATE_DIR / "journal.db"
    conn = sqlite3.connect(str(journal))
    conn.executescript(
        "CREATE TABLE daemon_events (id INTEGER PRIMARY KEY "
        "AUTOINCREMENT, at REAL NOT NULL, tick INTEGER, "
        "kind TEXT NOT NULL, detail TEXT);")
    conn.execute(
        "INSERT INTO daemon_events (at, tick, kind, detail) "
        "VALUES (?, ?, ?, ?)",
        (time.time(), 219017, "watcher_continuity",
         "last_tick=219017"))
    conn.commit()
    conn.close()
    fr.ResurrectionState(save=SAVE, last_handled_event_id=0) \
        .save_to(fr.state_path(STATE_DIR, SAVE))
    fw.sp.write_pointer(STATE_DIR / fw.sp.POINTER_FILENAME,
                        SAVE, source="daemon-quicksave")

    xvfb_fh = open(SCRATCH / "xvfb.log", "ab")
    xvfb = subprocess.Popen(
        ["/usr/bin/Xvfb", DISPLAY, "-screen", "0", "1024x768x24"],
        stdout=xvfb_fh, stderr=subprocess.STDOUT,
        start_new_session=True)
    for _ in range(40):
        if Path(f"/tmp/.X11-unix/X{DISPLAY[1:]}").exists():
            break
        time.sleep(0.25)
    log(f"Xvfb {DISPLAY} pid {xvfb.pid}")

    restarts: list[str] = []
    ctx = fw.WatchContext(
        state_dir=STATE_DIR, save=SAVE, journal_db=journal,
        df_dir=SCRATCH_DF, save_dir=save_root,
        unit_state=lambda unit: "failed",
        unit_resetter=lambda unit: True,
        df_alive=lambda: bool(df_pids()),
        restarter=lambda unit: restarts.append(unit) or False,
        http_get=lambda *a, **k: (404, None),
        http_post=lambda *a, **k: (404, None))

    try:
        # --- fall 1 + watcher restore, restart fails --------
        launch_df(xvfb.pid)
        RESULTS["fall1"] = load_and_fall(SAVE, "fall1")
        log(f"base after fall1: {folder_state(save_root, SAVE)}")
        stage_dat_only(save_root, SAVE, "fall1")
        assert fw.base_save_state(save_root, SAVE) == "dat_only"
        # Fresh ticked row, as the daemon would have written.
        conn = sqlite3.connect(str(journal))
        conn.execute(
            "INSERT INTO daemon_events (at, tick, kind, detail) "
            "VALUES (?, ?, ?, ?)",
            (time.time(), 221715, "watcher_continuity",
             "last_tick=221715"))
        conn.commit()
        conn.close()
        state = fw.poll_once(ctx)
        cont, _ = fw.Continuity.load(
            fw.continuity_path(STATE_DIR, SAVE), SAVE)
        log(f"poll1: resurrections={state.resurrections} "
            f"restarts={restarts} pending={cont.pending_crash}")
        assert state.resurrections == 1
        assert restarts == [fr.DEFAULT_DF_UNIT]
        assert cont.pending_crash is not None
        assert cont.pending_crash["restored_backup"] == BACKUPS[1]
        assert fw.base_save_state(save_root, SAVE) == "loadable"
        RESULTS["poll1"] = {
            "resurrections": state.resurrections,
            "pending_signature":
                cont.pending_crash["signature"],
            "restored_backup":
                cont.pending_crash["restored_backup"],
            "last_attempt_at":
                cont.pending_crash["last_attempt_at"]}
        restored_stat = (
            (save_root / SAVE / "world.sav").stat().st_mtime_ns,
            (save_root / SAVE / "world.sav").stat().st_size)
        assert restored_stat == (
            cont.pending_crash["restored_sav_mtime_ns"],
            cont.pending_crash["restored_sav_size"])

        # --- suppression leg --------------------------------
        state = fw.poll_once(ctx)
        log(f"suppression poll: restarts={restarts} "
            f"resurrections={state.resurrections}")
        assert restarts == [fr.DEFAULT_DF_UNIT]
        RESULTS["suppression"] = "no retry inside backoff"

        # --- pointer move + fall 2 --------------------------
        fw.sp.write_pointer(STATE_DIR / fw.sp.POINTER_FILENAME,
                            BACKUPS[1],
                            source="daemon-quicksave")
        log(f"pointer -> {BACKUPS[1]} (daemon-quicksave)")
        launch_df(xvfb.pid)
        RESULTS["fall2"] = load_and_fall(BACKUPS[1], "fall2")
        log(f"pointer folder: {folder_state(save_root, BACKUPS[1])}"
            f" base: {folder_state(save_root, SAVE)}")
        stage_dat_only(save_root, BACKUPS[1], "fall2")
        assert fw.base_save_state(save_root, BACKUPS[1]) \
            == "dat_only"
        base_stat_now = (
            (save_root / SAVE / "world.sav").stat().st_mtime_ns,
            (save_root / SAVE / "world.sav").stat().st_size)
        assert base_stat_now == restored_stat, \
            "base restored copy must be untouched"
        elapsed = time.time() \
            - RESULTS["poll1"]["last_attempt_at"]
        log(f"fall2 detected-check at {elapsed:.0f}s into the "
            f"{fr.RETRY_BACKOFF_S:.0f}s backoff")
        assert elapsed < fr.RETRY_BACKOFF_S
        RESULTS["elapsed_into_backoff_s"] = round(elapsed)

        # --- old code on this exact state -------------------
        old_src = subprocess.run(
            ["git", "-C", str(WT), "show",
             "HEAD:scripts/fort_watch.py"],
            check=True, capture_output=True, text=True).stdout
        old_path = SCRATCH / "fort_watch_old.py"
        old_path.write_text(old_src)
        sys.path.insert(0, str(SCRATCH))
        import fort_watch_old as fw_old
        cont, _ = fw.Continuity.load(
            fw.continuity_path(STATE_DIR, SAVE), SAVE)
        old_ctx = fw_old.WatchContext(
            state_dir=STATE_DIR, save=SAVE, journal_db=journal,
            df_dir=SCRATCH_DF, save_dir=save_root,
            unit_state=lambda unit: "failed",
            df_alive=lambda: False)
        old_crash = fw_old.detect_crash(
            old_ctx, fr.ResurrectionState(
                save=SAVE, resurrections=1), cont)
        log(f"OLD code detect_crash inside backoff: {old_crash}")
        assert old_crash is None
        RESULTS["old_code"] = "detect_crash None (blind spot)"

        # --- new code poll ----------------------------------
        state = fw.poll_once(ctx)
        cont, _ = fw.Continuity.load(
            fw.continuity_path(STATE_DIR, SAVE), SAVE)
        conn = sqlite3.connect(str(journal))
        kinds = [r[0] for r in conn.execute(
            "SELECT kind FROM daemon_events ORDER BY id")]
        conn.close()
        log(f"poll2: escalation={state.escalation_tripped} "
            f"resurrections={state.resurrections} "
            f"pending={cont.pending_crash} "
            f"handled_sig={cont.last_handled_crash_signature} "
            f"journal={kinds}")
        assert state.escalation_tripped
        assert fr.JOURNAL_ESCALATION in kinds
        assert cont.pending_crash is None
        assert cont.last_handled_crash_signature != \
            RESULTS["poll1"]["pending_signature"]
        RESULTS["poll2"] = {
            "escalation_tripped": True,
            "new_signature": cont.last_handled_crash_signature,
            "journal_kinds": kinds}
        log("RIG PASS")
        print(json.dumps(RESULTS, indent=2))
        return 0
    finally:
        if STACK_JSON.exists():
            out = subprocess.run(
                [str(VENV),
                 str(WT / "scripts" / "teardown_scratch.py"),
                 "teardown", "--stack", str(STACK_JSON)],
                capture_output=True, text=True)
            log(f"teardown rc={out.returncode}: "
                f"{out.stdout.strip()} {out.stderr.strip()}")
            chk = subprocess.run(
                [str(VENV),
                 str(WT / "scripts" / "teardown_scratch.py"),
                 "check", "--stack", str(STACK_JSON)],
                capture_output=True, text=True)
            log(f"teardown check rc={chk.returncode}: "
                f"{chk.stdout.strip()} {chk.stderr.strip()}")


if __name__ == "__main__":
    raise SystemExit(main())
