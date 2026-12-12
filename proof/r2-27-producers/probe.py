#!/usr/bin/env python3
"""R2-27 history-producer live proof (mood -> mood_outcome).

Scratch only: Xvfb :98 / RPC 5001 / daemon 8770, save
r227p-clean copied from saves-clean (125-04-01, Summer).
Main Zokunthob (:99/5000/8766) never touched. Stack recorded
for teardown; teardown run by hand after this probe exits
(daemon restarted mid-probe, recorded daemon pid stale by
design -- teardown's verified port-listener path stops it).

Flow: load clean base paused -> daemon up -> causal empty (no
records) -> resume loop (rule decider, 0 actions) so real bus
events land -> pause/resume/pause so the run-end partial
record's tick_end covers the first window's events -> stop
daemon (partial record from the live fort) -> restart daemon
-> GET /v1/history?causal=1 must return links whose cause and
effect events exist verbatim in that record, with correct
tick gaps; filters narrow; bad combos 400.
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
WT = Path("/home/hatch/workspace/df-agent-harness-worktrees"
          "/r2-27-producers")
VENV = REPO / ".venv" / "bin" / "python"
SCRATCH = REPO / "scratch" / "r2-27-producers"
SCRATCH_DF = REPO / "scratch" / "m2-embark" / "df"
CLEAN = REPO / "saves-clean" / "region2-00125-04-01-clean"
SAVE = "r227p-clean"
DISPLAY, DF_PORT, PORT = ":98", 5001, 8770
STATE_DIR = SCRATCH / "state"
RUN_SECONDS = int(sys.argv[1]) if len(sys.argv) > 1 else 150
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
         "record", "--track", "r2-27-producers",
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

    status, data = http_get("/v1/history?causal=1", token)
    results["causal_before"] = {"status": status, "data": data}
    log(f"causal before any record: {status} {data}")
    assert status == 200 and data["count"] == 0

    def http_post(path):
        req = urllib.request.Request(
            f"http://127.0.0.1:{PORT}{path}", data=b"{}",
            headers={"Authorization": f"Bearer {token}",
                     "Content-Type": "application/json"},
            method="POST")
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read())

    def resume_pause(label, seconds):
        status, data = http_post("/v1/control/daemon/resume")
        log(f"{label} resume {status}")
        assert status == 200
        time.sleep(seconds)
        status, data = http_post("/v1/control/daemon/pause")
        log(f"{label} pause {status}")
        assert status == 200
        time.sleep(5)

    def bus_events():
        path = STATE_DIR / "events.jsonl"
        if not path.exists():
            return []
        out = []
        for line in path.read_text().splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                pass
        return out

    # Baseline window: citizens known, no mood active.
    resume_pause("baseline", 60)
    enum = c.run_lua(
        "for i=0,7 do print(i, df.mood_type[i]) end")
    log(f"mood_type enum: {enum.splitlines()}")
    results["mood_enum"] = enum.splitlines()
    cands = c.run_lua(
        "for _,u in ipairs(df.global.world.units.active) do "
        "if dfhack.units.isCitizen(u) then "
        "print(u.id, u.mood) end end")
    log(f"citizens: {cands.splitlines()}")
    first = cands.splitlines()[0].split(None, 2)
    uid, mood_before = int(first[0]), int(first[1])
    assert mood_before == -1, cands
    results["mood_unit"] = {"unit_id": uid}

    # Force a Fey mood (mood_type 0, read from the live enum
    # above) while paused; the poll diff must fire strange_mood
    # on the next collects -- the real detector, real bus.
    out = c.run_lua(
        f"for _,u in ipairs(df.global.world.units.active) do "
        f"if u.id == {uid} then u.mood = 0 "
        f"print('set', u.id, u.mood) end end")
    log(f"force mood: {out}")
    mood_tick = None
    status, data = http_post("/v1/control/daemon/resume")
    assert status == 200
    deadline = time.monotonic() + 240
    while time.monotonic() < deadline:
        for ev in bus_events():
            if ev.get("type") == "strange_mood" and \
                    (ev.get("data") or {}).get("dwarf_id") == uid:
                mood_tick = ev.get("tick")
                results["strange_mood_event"] = ev
                break
        if mood_tick is not None:
            break
        time.sleep(5)
    status, data = http_post("/v1/control/daemon/pause")
    assert status == 200
    time.sleep(5)
    log(f"strange_mood tick={mood_tick}")
    assert mood_tick is not None, "no strange_mood bus event"

    # Clear the mood; the dwarf returns to work and a real
    # completion/cancellation by the same unit is the outcome.
    # Clearing the mood alone leaves the mood job attached
    # (first run: 420 s, no completion -- the dwarf stayed on
    # the mood job). Remove that job and raise thirst past the
    # drink trigger (20000, events.py) so the dwarf's next
    # real job is a Drink2 completion.
    out = c.run_lua(
        f"for _,u in ipairs(df.global.world.units.active) do "
        f"if u.id == {uid} then u.mood = -1 "
        f"local j = u.job.current_job "
        f"if j then dfhack.job.removeJob(j) end "
        f"u.counters2.thirst_timer = 30000 "
        f"print('cleared', u.id, u.mood, "
        f"u.counters2.thirst_timer) end end")
    log(f"clear mood: {out}")
    outcome = None
    status, data = http_post("/v1/control/daemon/resume")
    assert status == 200
    deadline = time.monotonic() + 420
    while time.monotonic() < deadline:
        for ev in bus_events():
            data_ev = ev.get("data") or {}
            if ev.get("type") == "job_completed" and \
                    data_ev.get("worker_id") == uid and \
                    isinstance(ev.get("tick"), int) and \
                    ev["tick"] > mood_tick:
                outcome = ev
                break
        if outcome is not None:
            break
        time.sleep(5)
    status, data = http_post("/v1/control/daemon/pause")
    assert status == 200
    time.sleep(5)
    log(f"outcome completion: {outcome}")
    assert outcome is not None, "no same-unit completion after mood"
    results["outcome_event"] = outcome
    # Final short window so the run-end partial's tick_end
    # covers the outcome event.
    resume_pause("final", 20)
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
    kinds: dict = {}
    for e in record["events"]:
        kinds[e["kind"]] = kinds.get(e["kind"], 0) + 1
    results["event_kinds"] = kinds
    log(f"season record {record['year']} {record['season']} "
        f"partial={record['partial']} tick_end="
        f"{record['tick_end']} events={kinds}")
    assert record["year"] == live["year"]
    assert record["partial"] is True

    daemon2 = start_daemon()
    results["pids"]["daemon2"] = daemon2.pid
    token = (STATE_DIR / "token").read_text().strip()
    status, data = http_get("/v1/history?causal=1", token)
    results["causal"] = {"status": status, "data": data}
    log(f"causal: {status} count={data.get('count')}")
    for link in data.get("links", []):
        log(f"  link {link['relation']} {link['strength']} "
            f"gap={link['tick_gap']} cause={link['cause']} "
            f"effect={link['effect']}")
    assert status == 200
    assert data["count"] >= 1, (
        "no causal link from live record; events="
        f"{kinds} record_events={record['events']}")
    mood_links = [link for link in data["links"]
                  if link["relation"] == "mood_outcome"]
    assert len(mood_links) == 1, mood_links
    assert mood_links[0]["strength"] == "same_unit"
    assert mood_links[0]["cause"]["kind"] == "mood"
    assert mood_links[0]["cause"]["unit_id"] == \
        results["mood_unit"]["unit_id"]
    assert mood_links[0]["effect"]["kind"] == "completion"
    assert mood_links[0]["effect"]["unit_id"] == \
        results["mood_unit"]["unit_id"]
    assert kinds.get("mood") == 1, kinds
    # Every link endpoint is a verbatim record event, gap exact.
    for link in data["links"]:
        for ref in (link["cause"], link["effect"]):
            assert (ref["year"], ref["season"]) == \
                (record["year"], record["season"])
            event = {k: v for k, v in ref.items()
                     if k not in ("year", "season")}
            assert event in record["events"], (event, kinds)
        assert link["tick_gap"] == \
            link["effect"]["tick"] - link["cause"]["tick"] > 0
    # Filters narrow; bad combos are 400.
    first = data["links"][0]
    status, narrowed = http_get(
        f"/v1/history?causal=1&kind={first['effect']['kind']}",
        token)
    assert status == 200 and narrowed["count"] >= 1
    assert all(link["effect"]["kind"] == first["effect"]["kind"]
               for link in narrowed["links"])
    status, none = http_get("/v1/history?causal=1&year=999", token)
    assert status == 200 and none["count"] == 0
    for bad in ("/v1/history?causal=",
                "/v1/history?causal=yes",
                "/v1/history?causal=1&q=death",
                "/v1/history?causal=1&summary=year",
                "/v1/history?causal=1&kind=party"):
        status, bad_data = http_get(bad, token)
        results.setdefault("bad", {})[bad] = status
        assert status == 400, (bad, status, bad_data)
    log("all checks PASS")
    (SCRATCH / "results.json").write_text(
        json.dumps(results, indent=2) + "\n")
    print("PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
