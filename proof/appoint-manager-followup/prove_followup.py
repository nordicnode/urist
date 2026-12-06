#!/usr/bin/env python3
"""prove_followup.py — scratch reproduction for appoint-manager-followup.

Runs the WORKTREE's reload path (scripts/reload_fort.py launch_env)
against scratch :98 (m2-embark/df, region5) under a Wayland desktop
env (launch this driver with WAYLAND_DISPLAY=wayland-1 set), then:

  D0. Probe stability right after load: probe_nobles 3x, 1s apart
      (post-reload transient hypothesis for live decision 2999).
  A.  Appoint a sane adult who holds NO office as manager (baseline;
      replace branch — the seat is occupied on region5).
  B.  Appoint a sane adult who HOLDS another office as manager
      (the Kib hypothesis: live 2999 targeted Kib Rakustzim, the
      hammerer — EXECUTIONS holder. If the game refuses a second
      office, this fails with read-back [] while A passes).
  C.  Reliability: 3x replace between two clean candidates.
  E.  Manager order PrepareMeal x1, unpause, wait for a meal
      (cook unblocked once a manager holds the seat).

Writes prove_followup_result.json and logs to prove_followup.log
(file only — stdout must never be a pipe through an SSH session).
Leaves the scratch DF running (paused). Never touches live (:99).
"""
import importlib.util
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

WORKTREE = Path("/home/mikey/urist-worktrees/appoint-manager-followup")
MAIN = Path("/home/mikey/urist")
SCRATCH_DF = MAIN / "scratch" / "m2-embark" / "df"
PROOF = WORKTREE / "proof" / "appoint-manager-followup"
LOG = PROOF / "prove_followup.log"
RESULT = PROOF / "prove_followup_result.json"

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

result: dict = {"wayland_display_in_parent_env":
                "WAYLAND_DISPLAY" in os.environ}
INSANE = ("Melancholy", "Raving", "Berserk")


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
    out = {}
    for resp, entries in (nobles.get("nobles") or {}).items():
        out[resp] = [(a.get("unit_id"), a.get("name"))
                     for a in entries or []]
    return out


def _office_map(nobles: dict) -> dict:
    """unit_id -> [responsibilities held]."""
    m: dict = {}
    for resp, entries in (nobles.get("nobles") or {}).items():
        for a in entries or []:
            m.setdefault(a.get("unit_id"), []).append(resp)
    return m


def main() -> int:
    LOG.unlink(missing_ok=True)
    log("prove_followup: starting; WAYLAND_DISPLAY="
        f"{os.environ.get('WAYLAND_DISPLAY')!r}")

    env = rf.launch_env()
    result["launch_env_sdl_videodriver"] = env.get("SDL_VIDEODRIVER")
    log(f"launch_env SDL_VIDEODRIVER={env.get('SDL_VIDEODRIVER')!r}")
    assert env.get("SDL_VIDEODRIVER") == "x11", "fix did not pin x11"
    env["DISPLAY"] = ":98"

    # Xvfb :98 must be up (orphaned from the window proof is fine).
    xvfb = subprocess.run(["pgrep", "-f", "Xvfb :98"],
                          capture_output=True, text=True)
    if not xvfb.stdout.strip():
        log("starting Xvfb :98")
        subprocess.Popen(["Xvfb", ":98", "-screen", "0", "1024x768x24"],
                         stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL,
                         start_new_session=True, preexec_fn=_detach)
        time.sleep(3)
    else:
        log(f"Xvfb :98 already running: {xvfb.stdout.strip()}")

    killed = rf.kill_df(SCRATCH_DF)
    log(f"killed stale scratch DF pids: {killed}")
    time.sleep(2)
    dflog = open(MAIN / "logs" / "dfhack-scratch.log", "ab")
    subprocess.Popen(["./dfhack"], cwd=SCRATCH_DF, env=env,
                     stdin=subprocess.DEVNULL,
                     stdout=dflog, stderr=subprocess.STDOUT,
                     start_new_session=True, preexec_fn=_detach)
    client = wait_rpc(5001)
    log("RPC 5001 up; waiting for title, skipping intro, loading")
    rf.send_space(client)
    time.sleep(2)
    client.run_command("load-save", "region5")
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
    result["window_id"] = wid
    log(f"df_window_id(:98) = {wid}")
    assert wid is not None, "no DF window — window fix did not hold"
    out = subprocess.run(["python3", str(PROOF / "xstate.py"), ":98"],
                         capture_output=True, text=True, timeout=30)
    result["xstate"] = out.stdout.strip()
    log("xstate :98:\n" + out.stdout.strip())
    assert "map_state=2" in out.stdout and "Press:True" in out.stdout, \
        "game window not mapped / no key masks"

    # D0: probe stability immediately after load (minimal settle —
    # live 2999 came ~45s after the first post-restart tick).
    probes = []
    for i in range(3):
        p = actions.nobles(client)
        probes.append(_holders(p))
        log(f"D0 probe {i}: MANAGE_PRODUCTION="
            f"{_holders(p).get('MANAGE_PRODUCTION')}")
        time.sleep(1)
    result["d0_probes"] = probes
    assert probes[0] == probes[1] == probes[2], \
        f"nobles probe unstable right after load: {probes}"

    # Citizens + offices.
    cits = (observe.collect(client, sections=("units",))
            .get("units") or {}).get("citizens") or []
    adults = [c for c in cits
              if c.get("profession") != "Dwarven Child"
              and c.get("mood_name") not in INSANE]
    offices = _office_map(actions.nobles(client))
    log(f"citizens={len(cits)} sane_adults={len(adults)} "
        f"office_holders={ {k: v for k, v in offices.items()} }")
    result["citizens"] = len(cits)
    result["sane_adults"] = len(adults)
    result["office_holders"] = {str(k): v for k, v in offices.items()}
    # What the planner's rule would pick: first sane working citizen
    # in observe order (planner: _working excludes only Child/Baby).
    first5 = [(c.get("id"), c.get("name"), c.get("profession"),
               offices.get(c.get("id"), [])) for c in adults[:5]]
    log(f"planner first-5 sane working in observe order: {first5}")
    result["planner_first5"] = first5

    clean = [c for c in adults if c.get("id") not in offices]
    mgr_seat = [a.get("unit_id") for a in
                (actions.nobles(client).get("nobles") or {})
                .get("MANAGE_PRODUCTION") or []]
    # The B candidate must hold a DIFFERENT office: appointing the
    # sitting manager as manager again proves nothing (Kib held
    # hammerer, not the manager seat).
    holders = [c for c in adults if c.get("id") in offices
               and c.get("id") not in mgr_seat]
    assert len(clean) >= 2, "need 2 clean candidates"
    assert holders, "need a non-manager office-holder candidate"
    c1, c2 = clean[0], clean[1]
    o1 = holders[0]
    log(f"A target (clean): {c1.get('name')} id={c1.get('id')} "
        f"prof={c1.get('profession')}")
    log(f"B target (office-holder): {o1.get('name')} id={o1.get('id')} "
        f"prof={o1.get('profession')} offices={offices[o1.get('id')]}")
    log(f"C2 (clean): {c2.get('name')} id={c2.get('id')}")
    result["targets"] = {
        "clean1": {"id": c1.get("id"), "name": c1.get("name"),
                   "profession": c1.get("profession")},
        "office_holder": {"id": o1.get("id"), "name": o1.get("name"),
                          "profession": o1.get("profession"),
                          "offices": offices[o1.get("id")]},
        "clean2": {"id": c2.get("id"), "name": c2.get("name"),
                   "profession": c2.get("profession")}}

    def _appoint(tag: str, target: dict) -> dict:
        res = ui.appoint_noble(client, "manager", target["id"], ":98")
        after = _holders(actions.nobles(client))
        seat = [u for u, _ in after.get("MANAGE_PRODUCTION") or []]
        log(f"{tag}: appoint {target.get('name')} id={target.get('id')}: "
            f"ok={res.get('ok')} reason={res.get('reason')!r} "
            f"seat_after={seat} all_holders={after}")
        return {"ok": res.get("ok"), "reason": res.get("reason"),
                "seat_after": seat, "holders_after": after}

    # A: clean candidate (baseline — must pass; window proof did).
    result["exp_a_clean"] = _appoint("A", c1)
    assert result["exp_a_clean"]["ok"] is True, \
        f"baseline clean appoint failed: {result['exp_a_clean']}"
    assert result["exp_a_clean"]["seat_after"] == [c1.get("id")]

    # B: office-holder (the Kib hypothesis — the discriminating run).
    result["exp_b_office_holder"] = _appoint("B", o1)

    # C: reliability — 3x replace between the two clean candidates.
    cyc = []
    for i, t in enumerate([c2, c1, c2]):
        cyc.append(_appoint(f"C{i}", t))
    result["exp_c_reliability"] = cyc
    result["exp_c_ok_count"] = sum(1 for r in cyc if r["ok"] is True)

    # E: manager order + meal (cook unblocked with a manager seated).
    order = actions.manager_order_create(client, "PrepareMeal", 1)
    result["manager_order"] = {"ok": order.ok, "reason": order.reason,
                               "detail": order.detail}
    log(f"manager_order_create PrepareMeal x1: ok={order.ok} "
        f"reason={order.reason}")
    assert order.ok, f"order failed: {order.reason}"
    order_id = order.detail["order_id"]
    stocks_before = (observe.collect(client, sections=("stocks",))
                     .get("stocks") or {})
    log(f"stocks before meal: food={stocks_before.get('food_units')} "
        f"drink={stocks_before.get('drink_units')}")
    result["stocks_before"] = {
        "food": stocks_before.get("food_units"),
        "drink": stocks_before.get("drink_units")}
    actions.set_paused(client, False)
    log("unpaused; waiting for the PrepareMeal order to complete")
    completed = False
    meal_job_seen = False
    order_seen = False
    deadline = time.time() + 1200
    while time.time() < deadline:
        jobs = observe.collect(client, sections=("jobs",)).get("jobs") or {}
        found = False
        for o in jobs.get("manager_orders") or []:
            if o.get("id") == order_id:
                found = True
                order_seen = True
                if (o.get("amount_left") or 1) == 0:
                    completed = True
        for j in jobs.get("list") or []:
            if j.get("job_type") == 115:
                meal_job_seen = True
        if order_seen and not found:
            completed = True
        if completed:
            break
        time.sleep(15)
    result["meal_completed"] = completed
    result["meal_job_seen"] = meal_job_seen
    log(f"meal completed={completed} meal_job_seen={meal_job_seen}")
    actions.set_paused(client, True)
    paused_now = actions.get_paused(client)
    result["repaused"] = paused_now
    log(f"re-paused: {paused_now}")
    stocks_after = (observe.collect(client, sections=("stocks",))
                    .get("stocks") or {})
    result["stocks_after"] = {
        "food": stocks_after.get("food_units"),
        "drink": stocks_after.get("drink_units")}
    log(f"stocks after meal: food={stocks_after.get('food_units')} "
        f"drink={stocks_after.get('drink_units')}")
    assert completed, "PrepareMeal order did not complete in 20 min"
    assert paused_now is True
    RESULT.write_text(json.dumps(result, indent=2))
    log("PROVE-FOLLOWUP OK — result in prove_followup_result.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
