#!/usr/bin/env python3
"""prove_fix2.py — verify the live screen-order probe fix on scratch.

Runs the FIXED ui.appoint_noble (worktree code) on scratch :98
(RPC 5001), three experiments:

  F1 region5 (pre-mayor, 6 citizens): appoint Mafol Romektirist
     (8172) as manager — replace branch, manager row 4. The old
     code also passed here; this is the regression check that the
     probe reads row 4 on the pre-mayor fort.
  F2 S2 copy (61 citizens, mayor): appoint Kib Rakustzim (13524)
     as manager — vacant seat, manager row 5. This is the 2999
     replay: the old code failed with read-back [] (it appointed
     Kib hammerer instead). Expect ok=1, seat [13524].
  F3 same S2 copy, no reload: appoint Bëmbul Ustuthvúsh (13525,
     the mayor, already holds MEET_WORKERS + MILITARY_GOALS) as
     manager — replace branch + multi-office on the big fort.
     Expect ok=1, seat [13525], and Bëmbul keeps his other two
     offices.

Each experiment also logs the probe_noble_screen.lua rows (the
grounding for the test fixtures). The S2 copy is re-copied fresh
from the dated backup gen2-region7-00332-0-00338-01-19 (the live
save dir is only ever read, never written).

File-only logging (prove_fix2.log). Leaves the scratch DF running
(paused). Never touches live (:99 / RPC 5000).
"""
import importlib.util
import json
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

WORKTREE = Path("/home/mikey/urist-worktrees/appoint-manager-followup")
MAIN = Path("/home/mikey/urist")
SCRATCH_DF = MAIN / "scratch" / "m2-embark" / "df"
PROOF = WORKTREE / "proof" / "appoint-manager-followup"
LOG = PROOF / "prove_fix2.log"
RESULT = PROOF / "prove_fix2_result.json"
SRC_SAVE = (MAIN / "third_party" / "df_47_05" / "data" / "save"
            / "gen2-region7-00332-0-00338-01-19")
DST_SAVE = SCRATCH_DF / "data" / "save" / "s2copy-0119"
KIB = 13524
BEMBUL = 13525
MAFOL = 8172

sys.path.insert(0, str(WORKTREE / "src"))
sys.path.insert(0, str(WORKTREE / "scripts"))

from dfagent_harness import actions, ui  # noqa: E402
from dfhack_rpc import DFHackClient  # noqa: E402

spec = importlib.util.spec_from_file_location(
    "rf_worktree", WORKTREE / "scripts" / "reload_fort.py")
rf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rf)
rf.HARNESS = MAIN
rf.DF_DIR = SCRATCH_DF
rf.SAVE_DIR = SCRATCH_DF / "data" / "save"

result: dict = {"source_save": str(SRC_SAVE)}


def log(msg: str) -> None:
    line = f"[{datetime.now(timezone.utc):%H:%M:%S}] {msg}"
    with LOG.open("a") as fh:
        fh.write(line + "\n")


def _detach() -> None:
    import signal
    signal.signal(signal.SIGHUP, signal.SIG_IGN)


def wait_rpc(port: int, timeout: int = 180) -> DFHackClient:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            c = DFHackClient("127.0.0.1", port, timeout=10.0)
            c.connect()
            return c
        except Exception:
            time.sleep(2)
    raise RuntimeError(f"RPC {port} did not come up")


def _holders(nobles: dict) -> dict:
    return {resp: [(a.get("unit_id"), a.get("name"))
                   for a in entries or []]
            for resp, entries in (nobles.get("nobles") or {}).items()}


def _office_map(nobles: dict) -> dict:
    m: dict = {}
    for resp, entries in (nobles.get("nobles") or {}).items():
        for a in entries or []:
            m.setdefault(a.get("unit_id"), []).append(resp)
    return m


def _load(client, save: str) -> dict:
    client.run_command("load-save", save)
    state = rf.wait_fort(client)
    st = state.get("status") or {}
    log(f"loaded {save}: focus={st.get('focus')} "
        f"date={st.get('date')} paused={st.get('paused')} "
        f"citizens={(st.get('population') or {}).get('citizens')}")
    if not st.get("paused"):
        actions.set_paused(client, True)
    assert actions.get_paused(client) is True
    return {"focus": st.get("focus"), "date": st.get("date"),
            "citizens": (st.get("population") or {}).get("citizens")}


def _probe_rows(client, tag: str) -> dict:
    # Open the nobles screen via a throwaway 'n' is NOT done here:
    # the probe needs the screen open, so read the rows through
    # the same path appoint_noble uses — send 'n', probe, Escape.
    import dfagent_harness.ui as _ui
    wid = _ui.df_window_id(":98")
    _ui._keys(wid, ":98", "n")
    time.sleep(0.8)
    screen = _ui._noble_screen(client)
    if not screen.get("ok"):
        raise RuntimeError(
            f"noble screen probe refused: {screen.get('error')}")
    rows, cursor = _ui._parse_noble_screen(screen)
    codes = [r["code"] for r in rows]
    log(f"{tag} rows: {codes} cursor={cursor}")
    _ui._keys(wid, ":98", "Escape")
    time.sleep(0.5)
    return {"rows": codes, "cursor": cursor}


def _appoint(client, tag: str, target_id: int,
             position: str = "manager") -> dict:
    t0 = time.monotonic()
    res = ui.appoint_noble(client, position, target_id, ":98")
    took = round(time.monotonic() - t0, 1)
    after = _holders(actions.nobles(client))
    seat = [u for u, _ in
            after.get({"manager": "MANAGE_PRODUCTION",
                       "broker": "TRADE"}.get(position, "")) or []]
    log(f"{tag}: appoint {position} {target_id}: ok={res.get('ok')} "
        f"reason={res.get('reason')!r} took={took}s "
        f"seat_after={seat} holders={after}")
    return {"ok": res.get("ok"), "reason": res.get("reason"),
            "took_s": took, "seat_after": seat,
            "holders_after": after}


def _launch() -> DFHackClient:
    env = rf.launch_env()
    assert env.get("SDL_VIDEODRIVER") == "x11", "fix did not pin x11"
    env["DISPLAY"] = ":98"
    killed = rf.kill_df(SCRATCH_DF)
    log(f"killed stale scratch DF pids: {killed}")
    time.sleep(2)
    dflog = open(MAIN / "logs" / "dfhack-scratch.log", "ab")
    subprocess.Popen(["./dfhack"], cwd=SCRATCH_DF, env=env,
                     stdin=subprocess.DEVNULL,
                     stdout=dflog, stderr=subprocess.STDOUT,
                     start_new_session=True, preexec_fn=_detach)
    client = wait_rpc(5001)
    log("RPC 5001 up")
    rf.send_space(client)
    time.sleep(2)
    wid = ui.df_window_id(":98")
    log(f"df_window_id(:98) = {wid}")
    assert wid is not None, "no DF window on scratch"
    return client


def main() -> int:
    LOG.unlink(missing_ok=True)
    log("prove_fix2: starting (fixed ui.appoint_noble)")
    client = _launch()

    # F1: region5 pre-mayor regression.
    result["f1_loaded"] = _load(client, "region5")
    result["f1_rows"] = _probe_rows(client, "F1 region5")
    result["f1_mafol_manager"] = _appoint(client, "F1", MAFOL,
                                           "manager")
    assert result["f1_mafol_manager"]["ok"] is True, "F1 failed"
    assert result["f1_mafol_manager"]["seat_after"] == [MAFOL]

    # F2/F3: S2 copy, re-copied fresh from the dated backup.
    if DST_SAVE.exists():
        shutil.rmtree(DST_SAVE)
    shutil.copytree(SRC_SAVE, DST_SAVE)
    result["copied_bytes"] = sum(
        f.stat().st_size for f in DST_SAVE.rglob("*") if f.is_file())
    log(f"copied {SRC_SAVE.name} -> {DST_SAVE.name} "
        f"({result['copied_bytes']} bytes)")
    # load-save needs the title screen: relaunch for the S2 copy.
    client = _launch()
    result["f2_loaded"] = _load(client, "s2copy-0119")
    result["f2_rows"] = _probe_rows(client, "F2 s2copy")
    result["f2_kib_manager"] = _appoint(client, "F2", KIB, "manager")
    assert result["f2_kib_manager"]["ok"] is True, "F2 failed"
    assert result["f2_kib_manager"]["seat_after"] == [KIB]
    # F3: replace + multi-office on the big fort, no reload.
    result["f3_bembul_manager"] = _appoint(client, "F3", BEMBUL,
                                           "manager")
    assert result["f3_bembul_manager"]["ok"] is True, "F3 failed"
    assert result["f3_bembul_manager"]["seat_after"] == [BEMBUL]
    offices = _office_map(actions.nobles(client))
    result["f3_bembul_offices"] = offices.get(BEMBUL, [])
    log(f"F3 Bembul offices after: {result['f3_bembul_offices']}")
    assert "MANAGE_PRODUCTION" in result["f3_bembul_offices"]
    assert "MEET_WORKERS" in result["f3_bembul_offices"]
    assert "MILITARY_GOALS" in result["f3_bembul_offices"]

    RESULT.write_text(json.dumps(result, indent=2))
    log("PROVE-FIX2 done — result in prove_fix2_result.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
