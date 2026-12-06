#!/usr/bin/env python3
"""AFTER proof for the build-workshop-tick-budget bound (38,000).

Runs ONE clothier build through the real scratch daemon route
(POST /v1/actions/build) with the FIXED code (38,000-tick
budget), on the pristine 337-04-08 state — the same route the
build-workshop-timeout verify_fix.py used (clothier -> ok=True,
13,767 ticks, 178.8 s wall). The holder is gather-pinned and
busy (the live-loop case the new bound must cover), and a
sidecar thread plays the planner's role: it polls live state
and executes the holder-first `construction_boundary_actions`
suspends each poll, so the claim leg runs exactly as on the
live loop. The sidecar records claim / walk / build phases;
the POST outcome is the after verdict.

Why this route, not measure.py's thread: the thread rig holds
the game paused for its own collects most of the wall time
(~17 ticks/s wall), so its build threads always hit the 600 s
wall backstop at ~10k ticks — the tick budget never binds
there. On the daemon route the action runs at the live pace
(~77 ticks/s wall), so a 20-35k-tick build finishes inside
both the 38,000-tick budget and the 600 s wall backstop, and
the POST returning ok=True IS the after proof. If the build
lands under 15,000 ticks it proves nothing new about the
bound (it would also have passed before) — it is then just
another distribution sample, reported as such.

Scratch only: own DF tree, display :107 / RPC 5007, daemon
port 8793, state dir scratch/build-workshop-tick-budget/state.
Never the live daemon (8766) or live fort S2.

Usage (on Mikey's machine, from the worktree):
  /home/mikey/urist/.venv/bin/python \\
    proof/build-workshop-tick-budget/after_verify.py
"""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKTREE = HERE.parent.parent
sys.path.insert(0, str(WORKTREE / "src"))

from dfagent_harness import actions, observe  # noqa: E402
from dfagent_harness.observe import DFHackClient  # noqa: E402
from dfagent_harness.planner import state_summary  # noqa: E402
from dfagent_harness.survival import (  # noqa: E402
    EAT_SUSPENDABLE_JOBS, construction_boundary_actions)

RPC_PORT = 5007
DAEMON_PORT = 8793
DAEMON = f"http://127.0.0.1:{DAEMON_PORT}"
STATE_DIR = Path(
    "/home/mikey/urist/scratch/build-workshop-tick-budget/state")
OUT = HERE / "after_verify.jsonl"
SUMMARY = HERE / "after-verify-summary.json"
BEMBUL = 13525
SITE = (100, 96, 65)
PIN_BOX = (85, 85, 65, 115, 115, 65)
GENERIC_BOXES = [(40, 40, 65, 100, 100, 65),
                 (100, 40, 65, 160, 100, 65),
                 (40, 100, 65, 100, 160, 65),
                 (100, 100, 65, 160, 160, 65),
                 (85, 85, 65, 115, 115, 65)]


def log(obj: dict) -> None:
    obj["t_wall"] = round(time.time(), 1)
    with open(OUT, "a") as f:
        f.write(json.dumps(obj, default=str) + "\n")
    print(json.dumps(obj, default=str)[:500], flush=True)


def req(method: str, path: str, body: dict | None = None,
        timeout: float = 120.0) -> dict:
    token = (STATE_DIR / "token").read_text().strip()
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(
        DAEMON + path, data=data, method=method,
        headers={"Authorization": f"Bearer {token}",
                 "Content-Type": "application/json"})
    with urllib.request.urlopen(r, timeout=timeout) as resp:
        return json.loads(resp.read())


def cheb(a, b) -> int:
    return max(abs(a[0] - b[0]), abs(a[1] - b[1]), abs(a[2] - b[2]))


def manh(a, b) -> int:
    return abs(a[0] - b[0]) + abs(a[1] - b[1]) + abs(a[2] - b[2])


def main() -> int:
    if OUT.exists():
        OUT.unlink()
    r = subprocess.run(
        ["/home/mikey/urist/.venv/bin/python",
         str(HERE / "start_scratch.py")],
        capture_output=True, text=True, timeout=300)
    print(r.stdout, flush=True)
    print(r.stderr, file=sys.stderr, flush=True)
    if r.returncode != 0:
        return 3
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    daemon = subprocess.Popen(
        ["/home/mikey/urist/.venv/bin/python",
         str(WORKTREE / "scripts" / "dfh.py"), "daemon",
         "--port", str(DAEMON_PORT), "--df-port", str(RPC_PORT),
         "--state-dir", str(STATE_DIR), "--display", ":107"],
        cwd=str(WORKTREE), stdout=open("/tmp/bwtb-daemon.log", "ab"),
        stderr=subprocess.STDOUT, start_new_session=True)
    log({"phase": "daemon_started", "pid": daemon.pid})
    try:
        healthy = False
        for _ in range(30):
            try:
                h = req("GET", "/v1/health", timeout=15.0)
                if h.get("df_reachable"):
                    healthy = True
                    break
            except Exception as exc:  # noqa: BLE001 - retry
                log({"phase": "health_retry",
                     "error": str(exc)[:150]})
            time.sleep(5)
        assert healthy, "scratch daemon never healthy"
        log({"phase": "daemon_healthy"})
        client = DFHackClient(port=RPC_PORT, timeout=30.0)
        if not actions.get_paused(client):
            actions.set_paused(client, True, send_space=False)
        # Census + gather pin (direct client, game paused).
        s = state_summary(observe.collect(
            client, sections=("status", "units", "jobs", "buildings"),
            timeout=120.0))
        clothes = [c for c in s["citizen_list"]
                   if "CLOTHESMAKER" in (c.get("labors") or [])]
        assert [c.get("id") for c in clothes] == [BEMBUL], \
            f"sole holder is not Bembul: {clothes}"
        log({"phase": "census", "citizens": len(s["citizen_list"]),
             "tick": s.get("tick")})
        tog = actions.labor_toggle(client, BEMBUL, "HERBALIST", True)
        assert tog.ok, "HERBALIST toggle failed"
        used: list = []
        for box in [PIN_BOX] + GENERIC_BOXES:
            if list(box) in used:
                continue
            g = actions.designate_gather(client, box)
            used.append(list(box))
            log({"phase": "designate_gather", "box": list(box),
                 "ok": g.ok, "reason": (g.reason or "")[:150]})
            if g.ok:
                break
        actions.set_paused(client, False)
        # Wait until Bembul is busy on a suspendable job.
        t0 = time.monotonic()
        busy = False
        while time.monotonic() - t0 < 600:
            try:
                if actions.get_paused(client):
                    actions.set_paused(client, False)
            except Exception:  # noqa: BLE001 - next poll retries
                pass
            st = state_summary(observe.collect(
                client,
                sections=("status", "units", "jobs", "buildings"),
                timeout=120.0))
            me = next((c for c in st["citizen_list"]
                       if c.get("id") == BEMBUL), None)
            job = (me or {}).get("job") or {}
            if job.get("type") in EAT_SUSPENDABLE_JOBS:
                busy = True
                log({"phase": "holder_busy", "tick": st.get("tick"),
                     "job": job.get("type"),
                     "pos": (me or {}).get("pos")})
                break
            gp = sum(1 for j in st["jobs"]
                     if isinstance(j, dict)
                     and j.get("type") == "GatherPlants"
                     and not j.get("worker"))
            if gp < 40:
                for box in GENERIC_BOXES:
                    if list(box) not in used:
                        try:
                            actions.designate_gather(client, box)
                            used.append(list(box))
                        except Exception:  # noqa: BLE001 - next box
                            pass
                        break
            time.sleep(5)
        log({"phase": "holder_busy" if busy else "holder_never_busy",
             "busy": busy})
        # Sidecar: planner role (poll + CBA suspends + phases).
        stop = threading.Event()
        phases: dict = {}
        center = [SITE[0] + 1, SITE[1] + 1, SITE[2]]

        def sidecar() -> None:
            c = DFHackClient(port=RPC_PORT, timeout=30.0)
            suspended: set[int] = set()
            executed: set[int] = set()
            while not stop.is_set():
                try:
                    if actions.get_paused(c):
                        actions.set_paused(c, False)
                except Exception:  # noqa: BLE001 - next poll retries
                    pass
                try:
                    st = state_summary(observe.collect(
                        c, sections=("status", "units", "jobs",
                                     "buildings"), timeout=120.0))
                except Exception as exc:  # noqa: BLE001 - retry
                    log({"phase": "sidecar_collect_failed",
                         "error": str(exc)[:150]})
                    time.sleep(5)
                    continue
                me = next((x for x in st["citizen_list"]
                           if x.get("id") == BEMBUL), None)
                job = (me or {}).get("job") or {}
                bldg = next((b for b in st["buildings"]
                             if isinstance(b, dict)
                             and b.get("subtype") == "Clothiers"
                             and b.get("center") == center), None)
                cjob = None
                if bldg is not None:
                    cjob = next((j for j in st["jobs"]
                                 if isinstance(j, dict)
                                 and j.get("type") == "ConstructBuilding"
                                 and j.get("pos") == center), None)
                pos = (me or {}).get("pos")
                ev = {"phase": "poll", "tick": st.get("tick"),
                      "holder_pos": pos,
                      "holder_job": job.get("type"),
                      "cjob_worker": (cjob or {}).get("worker"),
                      "stage": (bldg or {}).get("construction_stage"),
                      "dist_cheb": cheb(pos, center) if pos else None,
                      "dist_manh": manh(pos, center) if pos else None,
                      "gp_unassigned": sum(
                          1 for j in st["jobs"]
                          if isinstance(j, dict)
                          and j.get("type") == "GatherPlants"
                          and not j.get("worker"))}
                cmap = ({BEMBUL: set(suspended)} if suspended else {})
                try:
                    decisions = construction_boundary_actions(
                        st["citizen_list"], st["jobs"],
                        st["buildings"], construction_suspended=cmap)
                except Exception:  # noqa: BLE001 - log only
                    decisions = []
                ev["cba"] = len(decisions)
                for d in decisions:
                    if d["action"] != "suspend_job":
                        continue
                    jid = d["kwargs"]["job_id"]
                    if jid in executed:
                        continue
                    try:
                        rr = actions.suspend_job(
                            c, jid, d["kwargs"]["unit"])
                        executed.add(jid)
                        suspended.add(jid)
                        ev.setdefault("executed_suspends", []).append(
                            {"job_id": jid, "ok": rr.ok})
                    except Exception as exc:  # noqa: BLE001
                        log({"phase": "suspend_failed", "job_id": jid,
                             "error": str(exc)[:150]})
                log(ev)
                tick = st.get("tick")
                if ("claim" not in phases
                        and (cjob or {}).get("worker") is not None):
                    phases["claim"] = {
                        "tick": tick, "worker": cjob["worker"],
                        "holder_pos": pos,
                        "dist_cheb": ev["dist_cheb"],
                        "dist_manh": ev["dist_manh"]}
                    log({"phase": "claimed", **phases["claim"]})
                if ("arrive" not in phases and "claim" in phases
                        and ev["dist_cheb"] is not None
                        and ev["dist_cheb"] <= 2):
                    phases["arrive"] = {"tick": tick,
                                        "holder_pos": pos}
                    log({"phase": "arrived", **phases["arrive"]})
                if (bldg is not None and cjob is None
                        and bldg.get("construction_stage") in (2, 3)):
                    phases["done"] = {
                        "tick": tick,
                        "stage": bldg.get("construction_stage")}
                    log({"phase": "done", **phases["done"]})
                    return
                if ev["gp_unassigned"] < 40:
                    for box in GENERIC_BOXES:
                        if list(box) not in used:
                            try:
                                actions.designate_gather(c, box)
                                used.append(list(box))
                            except Exception:  # noqa: BLE001
                                pass
                            break
                time.sleep(30)

        sc = threading.Thread(target=sidecar, daemon=True)
        sc.start()
        tick_place = req("GET", "/v1/snapshot",
                         timeout=120.0)["tick"]
        w0 = time.monotonic()
        try:
            res = req("POST", "/v1/actions/build",
                      {"kind": "clothier", "pos": list(SITE)},
                      timeout=660.0)
            outcome = {"ok": res.get("ok"),
                       "error_kind": res.get("error_kind"),
                       "reason": res.get("reason"),
                       "detail": res.get("detail"),
                       "took_ms": res.get("took_ms")}
        except Exception as exc:  # noqa: BLE001 - recorded
            outcome = {"raised": repr(exc)}
        wall_s = round(time.monotonic() - w0, 1)
        stop.set()
        sc.join(timeout=60)
        tick_after = req("GET", "/v1/snapshot",
                         timeout=120.0)["tick"]
        summary = {"tag": "AFTER-DAEMON", "kind": "clothier",
                   "site": list(SITE), "tick_place": tick_place,
                   "tick_after": tick_after,
                   "total_ticks": (tick_after - tick_place
                                  if tick_after is not None
                                  and tick_place is not None else None),
                   "wall_s": wall_s, "phases": phases,
                   "claim_ticks": (
                       phases["claim"]["tick"] - tick_place
                       if "claim" in phases else None),
                   "walk_ticks": (
                       phases["arrive"]["tick"]
                       - phases["claim"]["tick"]
                       if "claim" in phases and "arrive" in phases
                       else None),
                   "build_ticks": (
                       phases["done"]["tick"]
                       - phases["arrive"]["tick"]
                       if "arrive" in phases and "done" in phases
                       else None),
                   "outcome": outcome,
                   "holder_busy_at_place": busy}
        try:
            req("POST", "/v1/actions/pause", {"paused": True},
                timeout=30.0)
        except Exception:  # noqa: BLE001 - best effort
            pass
        SUMMARY.write_text(json.dumps(summary, indent=2) + "\n")
        print("SUMMARY " + json.dumps(summary, default=str),
              flush=True)
        return 0 if outcome.get("ok") is True else 1
    finally:
        try:
            daemon.terminate()
        except Exception:  # noqa: BLE001 - best effort
            pass


if __name__ == "__main__":
    raise SystemExit(main())
