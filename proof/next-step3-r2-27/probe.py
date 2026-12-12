#!/usr/bin/env python3
"""R2-27 general-question-retrieval live proof.

Scratch only: Xvfb :98 / RPC 5001 / daemon 8770 loop-paused,
save r227q-clean copied from saves-clean (125-04-01, Summer).
Main Zokunthob (:99/5000/8766) never touched. Stack recorded
for teardown; teardown is run by hand after this probe exits
(the daemon is restarted mid-probe, so the recorded daemon pid
is stale by design -- teardown's verified port-listener path
stops the restarted daemon).

Flow: load clean base paused -> daemon up -> q empty (no
records) -> resume loop briefly (rule decider, 0 actions) ->
pause -> stop daemon (run-end partial record from the live
fort) -> restart daemon -> question retrieval must find that
record by its real arrival events, with evidence events
exactly from the record and end values matching the live RPC
read; no-match questions empty; bad combos 400.
"""
from __future__ import annotations

import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path("/home/hatch/workspace/df-agent-harness")
WT = Path("/home/hatch/workspace/df-agent-harness-worktrees/next-step3")
VENV = REPO / ".venv" / "bin" / "python"
SCRATCH = REPO / "scratch" / "next-step3-r2-27"
SCRATCH_DF = REPO / "scratch" / "m2-embark" / "df"
CLEAN = REPO / "saves-clean" / "region2-00125-04-01-clean"
SAVE = "r227q-clean"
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
         "record", "--track", "next-step3",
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

    import urllib.parse
    def qget(question):
        return http_get("/v1/history?q=" +
                        urllib.parse.quote(question), token)
    status, data = qget("when did anyone arrive")
    results["q_before"] = {"status": status, "data": data}
    log(f"q before any record: {status} {data}")
    assert status == 200 and data["count"] == 0 and data["hits"] == []

    # Resume the loop so planner ticks collect full state and
    # seed the season tracker (loop-paused, neither happens and
    # the stop-time partial is skipped -- first probe run proved
    # that). Rule decider, 0 actions: ticks observe, never act.
    def http_post(path):
        req = urllib.request.Request(
            f"http://127.0.0.1:{PORT}{path}", data=b"{}",
            headers={"Authorization": f"Bearer {token}",
                     "Content-Type": "application/json"},
            method="POST")
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read())
    status, data = http_post("/v1/control/daemon/resume")
    log(f"loop resume {status} {data}")
    assert status == 200
    time.sleep(25)
    status, data = http_post("/v1/control/daemon/pause")
    log(f"loop pause {status} {data}")
    assert status == 200
    time.sleep(5)
    # Live read after the pause: the fort is stable now, so the
    # partial record's end values must match this read.
    doc = collect(c, sections=("status", "stocks")) or {}
    st, stocks = doc.get("status") or {}, doc.get("stocks") or {}
    live2 = {"date": st.get("date"),
             "citizens": (st.get("population") or {}).get("citizens"),
             "drink": stocks.get("drink_units"),
             "paused": actions.get_paused(c)}
    results["live_after_ticks"] = live2
    log(f"live after ticks {live2}")

    daemon.send_signal(signal.SIGTERM)
    daemon.wait(timeout=180)
    log(f"daemon1 stopped rc={daemon.returncode}")
    hist = sorted((STATE_DIR / "history").glob("*.json"))
    results["history_files"] = [p.name for p in hist]
    log(f"history files {[p.name for p in hist]}")
    assert len(hist) == 1, hist
    record = json.loads(hist[0].read_text())
    results["season_record"] = record
    log(f"season record {record['year']} {record['season']} "
        f"partial={record['partial']} pop={record['population']} "
        f"drink_end={record['stocks']['end']['drink']}")
    assert record["year"] == live["year"]
    assert record["partial"] is True

    daemon2 = start_daemon()
    results["pids"]["daemon2"] = daemon2.pid
    token = (STATE_DIR / "token").read_text().strip()
    arrivals = [e for e in record["events"]
                if e["kind"] == "arrival"]
    assert arrivals, record["events"][:5]
    # Live arrival events carry unit_id, not a dwarf name (first
    # probe run proved that shape), so ask by kind+season+year.
    question = (f"When did arrivals happen in "
                f"{record['season']} {record['year']}?")
    status, data = qget(question)
    results["q_arrival"] = {"question": question, "status": status,
                            "data": data,
                            "record_arrivals": len(arrivals)}
    log(f"q {question!r}: {status} count={data.get('count')}")
    assert status == 200 and data["count"] == 1, data
    hit = data["hits"][0]
    assert (hit["year"], hit["season"]) == \
        (record["year"], record["season"])
    assert hit["summary"] == record["summary"]
    assert "arrival" in hit["matched_terms"]
    assert "events" in hit["matched_in"]
    assert hit["events"] == arrivals, (len(hit["events"]),
                                       len(arrivals))
    # Live grounding: citizens/drink question hits the same record
    # whose end values match the live fort read.
    assert record["population"]["end"] == live2["citizens"]
    assert record["stocks"]["end"]["drink"] == live2["drink"]
    status, data = qget("citizens drink")
    assert status == 200 and data["count"] == 1, data
    # No-match is empty, never a near-miss; AND across seasons.
    for question in ("siege", "arrivals siege", "Nobody died"):
        status, data = qget(question)
        results.setdefault("q_nomatch", {})[question] = data["count"]
        assert status == 200 and data["count"] == 0, (question, data)
    # Filters narrow; bad combos/questions are 400.
    status, data = http_get(
        f"/v1/history?q=arrival&year={live['year']}", token)
    assert status == 200 and data["count"] == 1
    status, data = http_get("/v1/history?q=arrival&year=999", token)
    assert status == 200 and data["count"] == 0
    for bad in ("/v1/history?q=",
                "/v1/history?q=when+did+it+happen",
                "/v1/history?q=death&kind=death",
                "/v1/history?q=death&dwarf=Urist",
                "/v1/history?q=death&summary=year"):
        status, data = http_get(bad, token)
        results.setdefault("bad", {})[bad] = status
        assert status == 400, (bad, status, data)
    log("all checks PASS")
    (SCRATCH / "results.json").write_text(
        json.dumps(results, indent=2) + "\n")
    print("PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
