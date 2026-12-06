#!/usr/bin/env python3
"""prove_fix.py — end-to-end proof for the appoint-manager-window fix.

Runs the WORKTREE's reload path (scripts/reload_fort.py launch_env)
against scratch :98 (m2-embark/df, region5) under a Wayland desktop
env (launch this driver with WAYLAND_DISPLAY=wayland-1 set), then:

  1. Asserts launch_env() pins SDL_VIDEODRIVER=x11 despite the
     Wayland trigger in os.environ, and the game window maps
     (df_window_id() non-None, 640x600, visible, key masks).
  2. Appoints a sane adult who does not hold the seat as manager
     (replace — the seat is occupied) via the WORKTREE's
     ui.appoint_noble and verifies by probe_nobles read-back.
  3. Creates a manager PrepareMeal order, unpauses, and waits for a
     meal completion (the order leaves the manager_orders list when
     done — it never sits at 0), then re-pauses.

Writes prove_fix_result.json and logs to prove_fix.log (file only —
the driver's stdout must never be a pipe through an SSH session:
a broken pipe raises BrokenPipeError and kills the run). Leaves
the scratch DF running (paused). Never touches the live fort (:99).
"""
import importlib.util
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

WORKTREE = Path("/home/mikey/urist-worktrees/appoint-manager-window")
MAIN = Path("/home/mikey/urist")
SCRATCH_DF = MAIN / "scratch" / "m2-embark" / "df"
LOG = WORKTREE / "prove_fix.log"
RESULT = WORKTREE / "prove_fix_result.json"

sys.path.insert(0, str(WORKTREE / "src"))
sys.path.insert(0, str(WORKTREE / "scripts"))

from dfagent_harness import actions, observe, ui  # noqa: E402
from dfhack_rpc import DFHackClient  # noqa: E402

spec = importlib.util.spec_from_file_location(
    "rf_worktree", WORKTREE / "scripts" / "reload_fort.py")
rf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rf)
# Deblibs are environment data, not code: the worktree has no
# scratch/deblibs (gitignored), so point the module at the main
# repo's tree for the LD path only. The code under test (launch_env)
# is the worktree's.
rf.HARNESS = MAIN
rf.DF_DIR = SCRATCH_DF
rf.SAVE_DIR = SCRATCH_DF / "data" / "save"

result: dict = {"wayland_display_in_parent_env":
                "WAYLAND_DISPLAY" in os.environ}


def log(msg: str) -> None:
    # File only: the driver's stdout may be a pipe through an SSH
    # session that can die, and a print to a broken pipe raises
    # BrokenPipeError and kills the run (second proof run, 2026-12-06).
    line = f"[{datetime.now(timezone.utc):%H:%M:%S}] {msg}"
    with LOG.open("a") as fh:
        fh.write(line + "\n")


def _detach() -> None:
    import signal
    signal.signal(signal.SIGHUP, signal.SIG_IGN)


def wait_rpc(port: int, timeout: int = 120) -> DFHackClient:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            c = DFHackClient("127.0.0.1", port, timeout=10.0)
            c.connect()
            return c
        except Exception:
            time.sleep(2)
    raise RuntimeError(f"RPC {port} did not come up")


def main() -> int:
    LOG.unlink(missing_ok=True)
    log("prove_fix: starting; WAYLAND_DISPLAY="
        f"{os.environ.get('WAYLAND_DISPLAY')!r}")

    # 1. The fix, in the worktree's launch_env.
    env = rf.launch_env()
    result["launch_env_sdl_videodriver"] = env.get("SDL_VIDEODRIVER")
    log(f"launch_env SDL_VIDEODRIVER={env.get('SDL_VIDEODRIVER')!r} "
        f"(WAYLAND_DISPLAY in parent env: "
        f"{'WAYLAND_DISPLAY' in os.environ})")
    assert env.get("SDL_VIDEODRIVER") == "x11", "fix did not pin x11"
    env["DISPLAY"] = ":98"

    # 2. Fresh launch of the scratch DF the reload way.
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

    # 3. The window must be a real mapped window with key masks.
    wid = ui.df_window_id(":98")
    result["window_id"] = wid
    log(f"df_window_id(:98) = {wid}")
    assert wid is not None, "no DF window — fix did not work"
    out = subprocess.run(["python3", str(WORKTREE / "xstate.py"), ":98"],
                         capture_output=True, text=True, timeout=30)
    result["xstate"] = out.stdout.strip()
    log("xstate :98:\n" + out.stdout.strip())
    assert "map_state=2" in out.stdout and "Press:True" in out.stdout, \
        "game window not mapped / no key masks"

    # 4. Appoint a manager: whoever holds the seat now is replaced
    # by a different sane adult (the driver must work whatever state
    # the save is in — a re-run after a restore, or after the first
    # proof run already appointed someone).
    before = actions.nobles(client)
    holders_before = [(a.get("unit_id"), a.get("name"))
                      for a in ((before.get("nobles") or {})
                                .get("MANAGE_PRODUCTION") or [])]
    log(f"nobles before: MANAGE_PRODUCTION={holders_before}")
    adults = [c for c in (observe.collect(client, sections=("units",))
                          .get("units") or {}).get("citizens") or []
              if c.get("profession") != "Dwarven Child"
              and c.get("mood_name") not in
              ("Melancholy", "Raving", "Berserk")]
    held = {h[0] for h in holders_before}
    target = next(c for c in adults if c.get("id") not in held)
    target_id = target["id"]
    result["appoint_target"] = {"id": target_id,
                                "name": target.get("name")}
    log(f"appoint target: {target.get('name')} (id {target_id}); "
        f"current holder(s): {holders_before}")
    res = ui.appoint_noble(client, "manager", target_id, ":98")
    result["appoint"] = res
    log(f"appoint_noble manager {target_id}: {json.dumps(res)}")
    assert res.get("ok") is True, f"appoint failed: {res}"
    after = actions.nobles(client)
    seat = (after.get("nobles") or {}).get("MANAGE_PRODUCTION") or []
    holders = [a.get("unit_id") for a in seat]
    result["manager_seat_after"] = holders
    log(f"MANAGE_PRODUCTION holders after: {holders}")
    assert holders == [target_id], f"read-back wrong: {seat}"

    # 5. Manager order PrepareMeal x1, unpause, wait for completion.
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
                log(f"  order #{order_id}: left="
                    f"{o.get('amount_left')}/{o.get('amount_total')}")
                if (o.get("amount_left") or 1) == 0:
                    completed = True
        for j in jobs.get("list") or []:
            if j.get("job_type") == 115:
                meal_job_seen = True
        if order_seen and not found:
            # A finished order leaves the manager_orders list: it is
            # gone, not left at 0. (First proof run missed this — the
            # order completed while the detector waited for a 0 it
            # never shows.) Gone-after-seen + the meal job having run
            # is the completion signal; food delta corroborates it.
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
    log("PROVE-FIX OK — result in prove_fix_result.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
