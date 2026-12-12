#!/usr/bin/env python3
"""R2-28 skill event pre-fetch live proof.

Scratch only: Xvfb :98 / RPC 5001 / daemon 8770 loop-paused,
save r228b-clean copied from saves-clean (125-04-01, Summer).
Main Zokunthob (:99/5000/8766) never touched. Stack recorded
for teardown; teardown is run by hand after this probe exits
(the daemon is restarted mid-probe, so the recorded daemon pid
is stale by design -- teardown's verified port-listener path
stops the restarted daemon).

Flow: load clean base paused -> daemon up -> empty library ->
queue_job make_barrel through the harness API, metric read back
from the game -> candidate captured -> same success refused ->
advance game (different fort state) -> queue again, metric read
again -> second success promotes to skill -> failed-retest
candidate dropped -> malformed legs 400/409. Teardown by hand
after exit (recorded pids are current; no daemon restart).
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path("/home/hatch/workspace/df-agent-harness")
WT = Path("/home/hatch/workspace/df-agent-harness-worktrees/next-step5")
VENV = REPO / ".venv" / "bin" / "python"
SCRATCH = REPO / "scratch" / "next-step5-r2-28"
SCRATCH_DF = REPO / "scratch" / "m2-embark" / "df"
CLEAN = REPO / "saves-clean" / "region2-00125-04-01-clean"
SAVE = "r228b-clean"
DISPLAY, DF_PORT, PORT = ":98", 5001, 8770
STATE_DIR = SCRATCH / "state"
sys.path.insert(0, str(WT / "src"))


def log(m):
    print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True)


def http_get(path, token=None):
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def start_daemon():
    denv = {k: v for k, v in os.environ.items()
            if k != "DFH_AGENT_TOKEN"}
    denv["PYTHONPATH"] = str(WT / "src")
    proc = subprocess.Popen(
        [str(VENV), str(WT / "scripts" / "dfh.py"), "daemon",
         "--port", str(PORT), "--df-port", str(DF_PORT),
         "--display", DISPLAY, "--state-dir", str(STATE_DIR)],
        cwd=str(WT), env=denv,
        stdout=open(SCRATCH / "daemon.log", "ab"),
        stderr=subprocess.STDOUT, start_new_session=True)
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        try:
            status, data = http_get("/v1/health")
            if status == 200 and data.get("ready"):
                return proc
        except Exception:
            pass
        if proc.poll() is not None:
            raise SystemExit(f"daemon exited rc={proc.returncode}")
        time.sleep(1.0)
    raise SystemExit("daemon never ready")


def main() -> int:
    results: dict = {}
    SCRATCH.mkdir(parents=True, exist_ok=True)
    for port in (PORT, DF_PORT):
        with socket.socket() as s:
            s.settimeout(2)
            if s.connect_ex(("127.0.0.1", port)) == 0:
                raise SystemExit(f"port {port} busy")
    if Path(f"/tmp/.X11-unix/X{DISPLAY[1:]}").exists():
        raise SystemExit(f"X {DISPLAY} exists")
    cfg = json.loads((SCRATCH_DF / "dfhack-config"
                      / "remote-server.json").read_text())
    assert cfg.get("port") == DF_PORT, cfg
    save_root = SCRATCH_DF / "data" / "save"
    dest = save_root / SAVE
    if dest.exists():
        shutil.rmtree(dest)
    for e in save_root.iterdir():
        if e.is_dir() and e.name.startswith(SAVE + "-"):
            shutil.rmtree(e)
    shutil.copytree(CLEAN, dest, symlinks=True)
    log("pristine save copied")

    xvfb = subprocess.Popen(
        ["/usr/bin/Xvfb", DISPLAY, "-screen", "0", "1024x768x24"],
        stdout=open(SCRATCH / "xvfb.log", "ab"),
        stderr=subprocess.STDOUT, start_new_session=True)
    for _ in range(40):
        if Path("/tmp/.X11-unix/X98").exists():
            break
        time.sleep(0.25)
    from dfagent_harness import actions, deblibs
    from dfagent_harness.observe import collect
    from dfhack_rpc import DFHackClient
    env = dict(os.environ, DISPLAY=DISPLAY)
    ld = deblibs.deblibs_ld_library_path(REPO)
    if ld:
        env["LD_LIBRARY_PATH"] = ld
    subprocess.Popen(["./dfhack"], cwd=str(SCRATCH_DF), env=env,
                     stdout=open(SCRATCH / "scratch-df.log", "ab"),
                     stderr=subprocess.STDOUT,
                     start_new_session=True)
    c = None
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        cand = DFHackClient("127.0.0.1", DF_PORT, timeout=180.0)
        try:
            actions.get_paused(cand)
            c = cand
            break
        except Exception:
            cand.close()
            time.sleep(2.0)
    assert c is not None, "RPC never came up"
    c.run_command("load-save", SAVE, timeout=180.0)
    live = {}
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        try:
            doc = collect(c, sections=("status", "stocks")) or {}
            st, stocks = doc.get("status") or {}, \
                doc.get("stocks") or {}
        except Exception:
            st, stocks = {}, {}
        if str(st.get("focus") or "").startswith("dwarfmode"):
            clock = c.run_lua(
                "print(df.global.cur_year, df.global.cur_year_tick)")
            year, tick = clock.split()[:2]
            live = {"focus": st.get("focus"), "date": st.get("date"),
                    "citizens": (st.get("population") or {}).get(
                        "citizens"),
                    "drink": stocks.get("drink_units"),
                    "year": int(year), "tick": int(tick),
                    "paused": actions.get_paused(c)}
            break
        time.sleep(1.5)
    results["live"] = live
    log(f"live {live}")
    assert live["paused"] is True and live["citizens"] == 7

    if STATE_DIR.exists():
        shutil.rmtree(STATE_DIR)
    STATE_DIR.mkdir(parents=True)
    (STATE_DIR / "config.json").write_text(json.dumps({
        "http_host": "127.0.0.1", "http_port": PORT,
        "df_host": "127.0.0.1", "df_port": DF_PORT,
        "display": DISPLAY, "df_dir": str(SCRATCH_DF),
        "loop_paused": True, "diary_enabled": False,
        "fast_interval": 2.0, "paused_interval": 2.0,
        "slow_interval": 15.0, "planner_interval": 1.0,
        "decider": "rule",
        "planner_max_actions": 0, "planner_other_actions": 0}))
    daemon = start_daemon()
    df_pids = [int(e.name) for e in Path("/proc").iterdir()
               if e.name.isdigit()
               and (e / "comm").read_text().strip()
               == "Dwarf_Fortress"
               and os.readlink(e / "cwd") == str(SCRATCH_DF)]
    assert len(df_pids) == 1, df_pids
    proc = subprocess.run(
        [str(VENV), str(WT / "scripts" / "teardown_scratch.py"),
         "record", "--track", "next-step5",
         "--df-dir", str(SCRATCH_DF), "--state-dir", str(STATE_DIR),
         "--display", DISPLAY, "--http-port", str(PORT),
         "--df-port", str(DF_PORT), "--daemon-pid", str(daemon.pid),
         "--df-pid", str(df_pids[0]), "--xvfb-pid", str(xvfb.pid),
         "--out", str(SCRATCH / "stack.json")],
        capture_output=True, text=True, timeout=60)
    log(f"record rc={proc.returncode} {proc.stdout}{proc.stderr}")
    assert proc.returncode == 0
    results["pids"] = {"daemon1": daemon.pid, "df": df_pids[0],
                       "xvfb": xvfb.pid}
    token = (STATE_DIR / "token").read_text().strip()

    def http_post(path, body):
        req = urllib.request.Request(
            f"http://127.0.0.1:{PORT}{path}",
            data=json.dumps(body).encode(),
            headers={"Authorization": f"Bearer {token}",
                     "Content-Type": "application/json"},
            method="POST")
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def barrel_count():
        doc = collect(c, sections=("jobs", "status", "buildings")) or {}
        jobs = (doc.get("jobs") or {}).get("list") or []
        barrels = [j for j in jobs
                   if j.get("reaction") == "MAKE WOODEN BARREL"]
        return doc, barrels

    doc, barrels = barrel_count()
    carp = next(b for b in doc["buildings"]["list"]
                if b.get("subtype") == "Carpenters")
    tick1 = doc["status"]["year_tick"]
    before1 = len(barrels)
    results["first"] = {"carpenters_id": carp["id"], "tick": tick1,
                        "barrel_jobs_before": before1,
                        "barrel_job_ids_before":
                            [j["id"] for j in barrels]}
    log(f"first: carp #{carp['id']} tick {tick1} barrels {before1}")
    assert actions.get_paused(c) is True

    # Empty library offered on demand.
    status, data = http_get("/v1/skills", token)
    assert status == 200 and data["count"] == 0, data

    # Execute the sequence through the harness API, read the
    # metric back from the game, then capture the candidate.
    params = {"building_id": carp["id"], "job": "make_barrel",
              "count": 1}
    status, data = http_post("/v1/actions/queue_job", params)
    results["first"]["action"] = {"status": status, "data": data}
    log(f"queue_job #1 {status} {data}")
    assert status == 200 and data.get("ok") is True, data
    doc, barrels = barrel_count()
    after1 = len(barrels)
    results["first"].update(barrel_jobs_after=after1,
                            barrel_job_ids_after=
                            [j["id"] for j in barrels])
    assert after1 == before1 + 1, (before1, after1)

    candidate = {
        "name": "queue-barrel-job",
        "sequence": [{"action": "queue_job", "params": params}],
        "preconditions": ["a carpenter's workshop exists",
                          "wood is available"],
        "verification": {
            "metric": "queued_make_barrel_jobs",
            "direction": "higher",
            "description":
                "MAKE WOODEN BARREL jobs in the world job list"},
        "reason": "barrels gate brewing; queue one ahead of need",
        "events": ["low_drink"],
        "evidence": {"fort": SAVE, "tick_start": tick1,
                     "tick_end": doc["status"]["year_tick"],
                     "before": before1, "after": after1}}
    status, data = http_post("/v1/skills", candidate)
    results["candidate"] = {"status": status, "data": data}
    log(f"candidate {status} status={data.get('status')}")
    assert status == 201 and data["status"] == "candidate", data
    assert data["events"] == ["low_drink"], data
    status, data = http_get("/v1/skills?event=low_drink", token)
    results["prefetch_candidate"] = {"status": status,
                                     "count": data.get("count")}
    assert status == 200 and data["count"] == 0, data

    # The same success again must not promote.
    status, data = http_post(
        "/v1/skills/queue-barrel-job/success",
        candidate["evidence"])
    results["duplicate_success_status"] = status
    assert status == 400, (status, data)
    status, data = http_get("/v1/skills?status=skill", token)
    assert status == 200 and data["count"] == 0, data

    # Different fort state: advance the game, pause, run the
    # sequence again, read the metric again.
    actions.set_paused(c, False)
    time.sleep(20)
    actions.set_paused(c, True)
    assert actions.get_paused(c) is True
    doc, barrels = barrel_count()
    tick2 = doc["status"]["year_tick"]
    before2 = len(barrels)
    results["second"] = {"tick": tick2,
                         "barrel_jobs_before": before2,
                         "barrel_job_ids_before":
                             [j["id"] for j in barrels]}
    log(f"second: tick {tick2} barrels {before2}")
    assert tick2 > tick1
    status, data = http_post("/v1/actions/queue_job", params)
    results["second"]["action"] = {"status": status, "data": data}
    log(f"queue_job #2 {status} {data}")
    assert status == 200 and data.get("ok") is True, data
    doc, barrels = barrel_count()
    after2 = len(barrels)
    results["second"].update(barrel_jobs_after=after2,
                             barrel_job_ids_after=
                             [j["id"] for j in barrels])
    assert after2 == before2 + 1, (before2, after2)

    status, data = http_post(
        "/v1/skills/queue-barrel-job/success",
        {"fort": SAVE, "tick_start": tick2,
         "tick_end": doc["status"]["year_tick"],
         "before": before2, "after": after2})
    results["promoted"] = {"status": status, "data": data}
    log(f"promoted {status} status={data.get('status')} "
        f"successes={len(data.get('successes') or [])}")
    assert status == 200 and data["status"] == "skill", data
    assert len(data["successes"]) == 2
    status, data = http_get("/v1/skills?status=skill", token)
    assert status == 200 and data["count"] == 1, data
    assert data["skills"][0]["sequence"][0]["params"] == params
    status, data = http_get("/v1/skills?event=low_drink", token)
    results["prefetch_promoted"] = {
        "status": status, "count": data.get("count"),
        "event": data.get("event"),
        "names": [x["name"] for x in data.get("skills") or []],
        "successes": len(data["skills"][0]["successes"])}
    assert status == 200 and data["count"] == 1, data
    assert data["event"] == "low_drink"
    assert data["skills"][0]["name"] == "queue-barrel-job"
    assert data["skills"][0]["sequence"][0]["params"] == params
    status, data = http_get("/v1/skills?event=invasion", token)
    results["prefetch_other_event"] = {"status": status,
                                       "count": data.get("count")}
    assert status == 200 and data["count"] == 0, data

    # Failed-retest drop leg: a second candidate whose re-test
    # evidence (read from the same live job list, no new job
    # queued) does not improve is dropped.
    doc, barrels = barrel_count()
    now = len(barrels)
    tick3 = doc["status"]["year_tick"]
    dud = dict(candidate, name="queue-barrel-job-dud",
               evidence={"fort": SAVE, "tick_start": tick3,
                         "tick_end": tick3,
                         "before": now - 1, "after": now})
    status, data = http_post("/v1/skills", dud)
    assert status == 201 and data["status"] == "candidate", data
    status, data = http_post(
        "/v1/skills/queue-barrel-job-dud/failure",
        {"fort": SAVE, "tick_start": tick3 + 1,
         "tick_end": tick3 + 1, "before": now, "after": now,
         "note": "re-test queued nothing; job count unchanged"})
    results["dropped"] = {"status": status, "data": data}
    log(f"dropped {status} {data}")
    assert status == 200 and data["status"] == "dropped", data
    status, data = http_get("/v1/skills/queue-barrel-job-dud", token)
    assert status == 404, (status, data)

    # Malformed legs are 400/409, never 500.
    bad = dict(candidate, name="bad-action",
               sequence=[{"action": "fly_to_moon", "params": {}}])
    for path, body, want in (
            ("/v1/skills", bad, 400),
            ("/v1/skills", candidate, 409),
            ("/v1/skills/queue-barrel-job/success",
             {"fort": SAVE, "tick_start": tick3 + 2,
              "tick_end": tick3 + 2, "before": now, "after": now},
             400)):
        status, data = http_post(path, body)
        results.setdefault("bad", []).append(
            {"path": path, "status": status})
        assert status == want, (path, status, data)
    status, data = http_get("/v1/skills?status=promoted", token)
    assert status == 400, (status, data)
    for path in ("/v1/skills?event=bogus_kind", "/v1/skills?event=",
                 "/v1/skills?event=low_drink&status=candidate"):
        status, data = http_get(path, token)
        results.setdefault("bad_event", []).append(
            {"path": path, "status": status})
        assert status == 400, (path, status, data)
    bad_tag = dict(candidate, name="bad-tag", events=["bogus"])
    status, data = http_post("/v1/skills", bad_tag)
    results["bad_tag_status"] = status
    assert status == 400, (status, data)

    # The store on disk is the offered record.
    store = json.loads((STATE_DIR / "skills.json").read_text())
    results["store"] = store
    assert [s["name"] for s in store["skills"]] == ["queue-barrel-job"]
    assert store["skills"][0]["status"] == "skill"
    log("all checks PASS")
    (SCRATCH / "results.json").write_text(
        json.dumps(results, indent=2) + "\n")
    print("PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
