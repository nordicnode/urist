#!/usr/bin/env python3
"""prove_s2copy.py — reproduce live decision 2999 on a scratch copy.

Copies the S2 dated backup gen2-region7-00332-0-00338-01-19 (Dec 6
12:24 PT, ~12 min before live decision 2999) into the scratch DF's
save dir as s2copy-0119 — the LIVE save dir is only ever read, never
written — then loads it on scratch :98 (RPC 5001) and appoints Kib
Rakustzim (unit 13524, the hammerer) as manager, exactly as 2999
did. Discriminates:

  * S1 passes  -> 2999 was a one-off flake (lost key / transient);
                  the fix is retry scheduling, not the appoint path.
  * S1 fails with read-back [] (as live) and S2 (another candidate
    on the same save) passes  ->  Kib-specific; the fix is the
    candidate pick (or a Kib-state finding).
  * S1 and S2 both fail  ->  fort-state/systematic on a 61-citizen
    fort (e.g. long chooser list); the fix is in the navigation.

Also records Kib's state in the copy (mood, stress, job, offices)
to compare with the live probe, and times the long-list navigation.

File-only logging (prove_s2copy.log). Leaves the scratch DF running
(paused). Never touches live (:99 / RPC 5000).
"""
import importlib.util
import json
import os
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
LOG = PROOF / "prove_s2copy.log"
RESULT = PROOF / "prove_s2copy_result.json"
SRC_SAVE = (MAIN / "third_party" / "df_47_05" / "data" / "save"
            / "gen2-region7-00332-0-00338-01-19")
DST_SAVE = SCRATCH_DF / "data" / "save" / "s2copy-0119"
KIB = 13524
INSANE = ("Melancholy", "Raving", "Berserk")

sys.path.insert(0, str(WORKTREE / "src"))
sys.path.insert(0, str(WORKTREE / "scripts"))

from dfagent_harness import actions, observe, ui  # noqa: E402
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


def main() -> int:
    LOG.unlink(missing_ok=True)
    log("prove_s2copy: starting")
    if DST_SAVE.exists():
        shutil.rmtree(DST_SAVE)
    shutil.copytree(SRC_SAVE, DST_SAVE)
    log(f"copied {SRC_SAVE.name} -> {DST_SAVE.name} "
        f"({sum(f.stat().st_size for f in DST_SAVE.rglob('*') if f.is_file())} bytes)")
    result["copied_bytes"] = sum(
        f.stat().st_size for f in DST_SAVE.rglob("*") if f.is_file())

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
    log("RPC 5001 up; waiting for title, skipping intro, loading copy")
    rf.send_space(client)
    time.sleep(2)
    client.run_command("load-save", "s2copy-0119")
    state = rf.wait_fort(client)
    st = state.get("status") or {}
    log(f"loaded: focus={st.get('focus')} date={st.get('date')} "
        f"paused={st.get('paused')} citizens="
        f"{(st.get('population') or {}).get('citizens')}")
    if not st.get("paused"):
        actions.set_paused(client, True)
    assert actions.get_paused(client) is True
    result["loaded"] = {"focus": st.get("focus"), "date": st.get("date"),
                        "citizens": (st.get("population") or {}
                                    ).get("citizens")}
    wid = ui.df_window_id(":98")
    log(f"df_window_id(:98) = {wid}")
    assert wid is not None, "no DF window on scratch copy"

    nobles0 = actions.nobles(client)
    holders0 = _holders(nobles0)
    log(f"nobles at load: {holders0}")
    result["nobles_at_load"] = holders0
    offices = _office_map(nobles0)

    cits = (observe.collect(client, sections=("units",))
            .get("units") or {}).get("citizens") or []
    adults = [c for c in cits
              if c.get("profession") != "Dwarven Child"
              and c.get("mood_name") not in INSANE]
    kib = next((c for c in cits if c.get("id") == KIB), None)
    assert kib is not None, "Kib 13524 not a citizen in this copy"
    kib_state = {
        "name": kib.get("name"), "profession": kib.get("profession"),
        "mood": kib.get("mood"), "mood_name": kib.get("mood_name"),
        "stress": kib.get("stress"),
        "job": kib.get("job"), "pos": kib.get("pos"),
        "offices": offices.get(KIB, []),
        "hunger": (kib.get("counters") or {}).get("hunger"),
        "thirst": (kib.get("counters") or {}).get("thirst"),
    }
    log(f"Kib in copy: {json.dumps(kib_state)}")
    result["kib_state"] = kib_state
    first5 = [(c.get("id"), c.get("name"), c.get("profession"),
               offices.get(c.get("id"), [])) for c in adults[:5]]
    log(f"planner first-5 in observe order: {first5}")
    result["planner_first5"] = first5
    result["citizens"] = len(cits)
    result["sane_adults"] = len(adults)

    def _appoint(tag: str, target_id: int, position: str = "manager"):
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

    # S1: Kib as manager — the 2999 replay.
    result["exp_s1_kib_manager"] = _appoint("S1", KIB, "manager")

    if result["exp_s1_kib_manager"]["ok"] is True:
        # A pass replays 2999 successfully: check reliability with a
        # second Kib appoint after a fresh reload of the same copy.
        client.run_command("load-save", "s2copy-0119")
        state = rf.wait_fort(client)
        if not (state.get("status") or {}).get("paused"):
            actions.set_paused(client, True)
        result["exp_s1b_kib_manager_reload"] = _appoint("S1b", KIB,
                                                       "manager")
    else:
        # S1 failed like live: is it Kib, or the fort? Try another
        # candidate on the same save (no reload — the seat is vacant).
        others = [c for c in adults
                  if c.get("id") != KIB and c.get("id") not in offices]
        assert others, "no clean alternate candidate"
        alt = others[0]
        log(f"S2 alternate (clean): {alt.get('name')} id={alt.get('id')} "
            f"prof={alt.get('profession')}")
        result["exp_s2_alt_manager"] = _appoint("S2", alt["id"],
                                                "manager")
        result["alt_candidate"] = {"id": alt.get("id"),
                                   "name": alt.get("name")}
        # S3: can Kib be appointed to anything? Try broker.
        result["exp_s3_kib_broker"] = _appoint("S3", KIB, "broker")

    RESULT.write_text(json.dumps(result, indent=2))
    log("PROVE-S2COPY done — result in prove_s2copy_result.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
