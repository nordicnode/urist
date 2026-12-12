#!/usr/bin/env python3
"""LP-8 diary feed live proof.

Scratch only: Xvfb :112 / RPC 5012 / daemon HTTP 8797
(loop-paused, diary_enabled=false in the scratch config; the
live fort :99/5000/8766 is never touched and its diary flag is
never flipped). Save lp8-clean copied from saves-clean
(125-04-01). Stack recorded for teardown; teardown run by hand
after this probe exits.

Flow: load clean base paused -> daemon up -> real collect ->
sample day D -> advance the real game across 2+ day boundaries
-> collect again -> sample_daily_days catch-up -> diary feeds
for the missed and current days -> year-boundary wiring leg
(in-process Daemon, real feed build, enqueue captured, no model
call).

Composed on real citizens (stated, scratch store only): one
citizen is recorded dead during the missed day and absent from
the second collect; one citizen's profession/mood is composed
to Dwarven Baby + fey; a newcomer baby first appears in the
second collect. Everything else — citizens, stocks, buildings,
clock, the multi-day advance — is the real fort.
"""
from __future__ import annotations

import copy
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
from unittest import mock

REPO = Path("/home/hatch/workspace/df-agent-harness")
WT = Path("/home/hatch/workspace/urist-worktrees/lp8-diary-feed")
VENV = REPO / ".venv" / "bin" / "python"
SCRATCH = REPO / "scratch" / "lp8-diary-feed"
SCRATCH_DF = SCRATCH / "df"
CLEAN = REPO / "saves-clean" / "region2-00125-04-01-clean"
SAVE = "lp8-clean"
DISPLAY, DF_PORT, PORT = ":112", 5012, 8797
STATE_DIR = SCRATCH / "state"
TPD = 1200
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
    if not SCRATCH_DF.exists():
        log("copying scratch DF tree")
        subprocess.run(
            ["cp", "-r", "--preserve=mode,timestamps,links",
             "--reflink=auto",
             str(REPO / "scratch" / "m2-embark" / "df"),
             str(SCRATCH_DF)], check=True, timeout=900)
    cfg_path = SCRATCH_DF / "dfhack-config" / "remote-server.json"
    cfg = json.loads(cfg_path.read_text())
    cfg["port"] = DF_PORT
    cfg_path.write_text(json.dumps(cfg))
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
        if Path(f"/tmp/.X11-unix/X{DISPLAY[1:]}").exists():
            break
        time.sleep(0.25)
    from dfagent_harness import actions, deblibs, diary
    from dfagent_harness.assembler import sample_daily_days
    from dfagent_harness.observe import collect
    from dfagent_harness.planner import Journal
    from dfagent_harness.store import Store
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
    probe = c.run_lua(
        'print("PROBE-OK df="..dfhack.getDFVersion()'
        '.." dfhack="..dfhack.getDFHackVersion())')
    results["probe"] = probe.strip()
    log(probe.strip())
    c.run_command("load-save", SAVE, timeout=180.0)

    def full_collect():
        return collect(
            c, sections=("status", "stocks", "units",
                         "buildings")) or {}

    state1 = {}
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        try:
            doc = full_collect()
            st = doc.get("status") or {}
        except Exception:
            doc, st = {}, {}
        if str(st.get("focus") or "").startswith("dwarfmode"):
            state1 = doc
            break
        time.sleep(1.5)
    st1 = state1["status"]
    citizens1 = state1["units"]["citizens"]
    results["live1"] = {
        "focus": st1.get("focus"), "date": st1.get("date"),
        "year": st1.get("year"), "year_tick": st1.get("year_tick"),
        "citizens": len(citizens1),
        "names": [x.get("name") for x in citizens1],
        "professions": [x.get("profession") for x in citizens1],
        "drink": (state1.get("stocks") or {}).get("drink_units"),
        "paused": actions.get_paused(c)}
    log(f"live1 {results['live1']}")
    assert results["live1"]["paused"] is True
    assert len(citizens1) == 7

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
         "record", "--track", "lp8-diary-feed",
         "--df-dir", str(SCRATCH_DF), "--state-dir", str(STATE_DIR),
         "--display", DISPLAY, "--http-port", str(PORT),
         "--df-port", str(DF_PORT), "--daemon-pid", str(daemon.pid),
         "--df-pid", str(df_pids[0]), "--xvfb-pid", str(xvfb.pid),
         "--out", str(SCRATCH / "stack.json")],
        capture_output=True, text=True, timeout=60)
    log(f"record rc={proc.returncode} {proc.stdout}{proc.stderr}")
    assert proc.returncode == 0
    results["pids"] = {"daemon": daemon.pid, "df": df_pids[0],
                       "xvfb": xvfb.pid}
    token = (STATE_DIR / "token").read_text().strip()
    status, health = http_get("/v1/health", token)
    results["health"] = {"status": status,
                         "ready": health.get("ready")}
    assert status == 200 and health.get("ready")


    # --- compose dead/baby on real citizens, sample day D
    dead_c = citizens1[0]
    baby_c = citizens1[1]
    results["composed"] = {
        "dead": {"id": dead_c["id"], "name": dead_c.get("name")},
        "baby": {"id": baby_c["id"], "name": baby_c.get("name"),
                 "real_profession": baby_c.get("profession")},
        "newcomer_id": 999001}

    def compose(state, *, newcomer=False, dead_present=True):
        s = copy.deepcopy(state)
        cits = []
        for x in s["units"]["citizens"]:
            if x["id"] == dead_c["id"] and not dead_present:
                continue
            if x["id"] == baby_c["id"]:
                x["profession"] = "Dwarven Baby"
                x["mood"] = 0
                x["mood_name"] = "fey"
            cits.append(x)
        if newcomer:
            nb = copy.deepcopy(baby_c)
            nb.update({"id": 999001, "name": "New Baby",
                       "profession": "Dwarven Baby",
                       "mood": 0, "mood_name": "fey"})
            cits.append(nb)
        s["units"]["citizens"] = cits
        return s

    probe_db = SCRATCH / "probe-world.db"
    if probe_db.exists():
        probe_db.unlink()
    store = Store(probe_db)
    journal = Journal(SCRATCH / "probe-journal.db")
    year = st1["year"]
    days1 = sample_daily_days(compose(state1), store)
    results["days1"] = days1
    log(f"days1 {days1}")
    assert len(days1) == 1
    day_d_abs = days1[0]

    # --- advance the real game across 2+ day boundaries
    start_tick = st1["year_tick"]
    target = start_tick + 2 * TPD + 600
    # A loop-paused daemon's pause guard re-pauses the game
    # (proven in the first probe run: tick +8 in 5.5 min), so
    # the multi-day advance runs with the scratch daemon
    # stopped; it restarts after, and teardown's verified
    # port-listener path stops the restarted daemon (the
    # recorded pid is the first daemon's).
    daemon.terminate()
    daemon.wait(timeout=300)
    results["daemon_stopped_for_advance"] = daemon.pid
    actions.set_paused(c, False)
    deadline = time.monotonic() + 600
    tick_now = start_tick
    while time.monotonic() < deadline:
        out = c.run_lua(
            "print(df.global.cur_year_tick)").split()
        tick_now = int(out[0]) if out else tick_now
        if tick_now >= target:
            break
        time.sleep(5.0)
    actions.set_paused(c, True)
    assert actions.get_paused(c) is True
    state2 = full_collect()
    st2 = state2["status"]
    results["live2"] = {
        "date": st2.get("date"), "year": st2.get("year"),
        "year_tick": st2.get("year_tick"),
        "citizens": len(state2["units"]["citizens"]),
        "advanced_ticks": st2["year_tick"] - start_tick,
        "paused": True}
    log(f"live2 {results['live2']}")
    assert st2["year"] == year
    assert st2["year_tick"] - start_tick >= 2 * TPD
    daemon = start_daemon()
    results["pids"]["daemon2"] = daemon.pid
    log(f"daemon restarted pid {daemon.pid}")

    # Death recorded during the missed day (composed), absent
    # from the second collect; newcomer first seen there.
    missed_abs = day_d_abs + TPD
    store.record_death(missed_abs + 600, dead_c["id"],
                       "composed death for LP-8 proof")
    days2 = sample_daily_days(
        compose(state2, newcomer=True, dead_present=False), store)
    results["days2"] = days2
    log(f"days2 {days2}")
    assert days2 == [missed_abs, missed_abs + TPD], days2
    assert store.unit_history(999001), "newcomer sampled"
    newcomer_ticks = [r["tick"]
                      for r in store.unit_history(999001)]
    results["newcomer_sample_ticks"] = newcomer_ticks
    # Not back-stamped onto the missed day.
    assert all(t >= missed_abs + TPD for t in newcomer_ticks)

    fort = st1.get("fort_name") or ""
    feeds = {}
    for label, abs_start in (("missed", missed_abs),
                             ("current", missed_abs + TPD)):
        feed = diary.build_diary_feed(
            store, journal, abs_start % (336 * TPD), fort, year)
        names = [r["name"] for r in feed["dwarves"]]
        moods = {r["name"]: r["mood"] for r in feed["dwarves"]}
        writable, why = diary.feed_is_writable(feed)
        prompt = "\n".join(
            m["content"] for m in diary.diary_prompt(feed))
        feeds[label] = feed
        results[f"feed_{label}"] = {
            "date": feed["summary"].get("date"),
            "names": names, "moods": moods,
            "population": feed.get("population"),
            "feed_fresh": feed.get("feed_fresh"),
            "writable": writable, "why": why,
            "dead_in_dwarves": dead_c.get("name") in names,
            "newcomer_in_dwarves": "New Baby" in names,
            "fey_in_prompt": "in a fey mood" in prompt,
            "threads": feed.get("threads")}
        log(f"feed_{label} {results[f'feed_{label}']}")
        assert feed["feed_fresh"] is True
        assert writable, why
        assert dead_c.get("name") not in names
        assert moods[baby_c.get("name")] == "none"
        assert "in a fey mood" not in prompt
    assert "New Baby" not in results["feed_missed"]["names"]
    assert "New Baby" in results["feed_current"]["names"]
    assert results["feed_missed"]["population"] == 6
    assert results["feed_current"]["population"] == 7

    # --- year-boundary wiring leg: in-process Daemon, real feed
    # build over the probe store, enqueue captured (no model).
    from dfagent_harness.daemon import Daemon, DaemonConfig
    wiring_dir = SCRATCH / "wiring-state"
    if wiring_dir.exists():
        shutil.rmtree(wiring_dir)
    wiring_dir.mkdir(parents=True)
    cfg = DaemonConfig()
    cfg.diary_enabled = True
    cfg.diary_writer = "llm"
    d = Daemon(config=cfg, state_dir=wiring_dir)
    d.server = None
    d.poller = None
    d.planner = None
    d.store.close()
    d.store = store
    enqueued = []
    d._enqueue_diary_entry = enqueued.append
    state_yb = compose(state2, newcomer=True, dead_present=False)
    state_yb["status"] = dict(state_yb["status"])
    state_yb["status"]["year_tick"] = 100  # day 0, new year
    state_yb["status"]["year"] = year + 1
    snap = {"text": "", "sections": {}, "tokens": 0,
            "wire_tokens": 0, "tick": 100, "cuts": [],
            "suggestion": "", "cost": {}}
    with mock.patch("dfagent_harness.assembler.assemble",
                    return_value=snap), \
            mock.patch(
                "dfagent_harness.assembler.sample_daily_days",
                return_value=[missed_abs, missed_abs + TPD]):
        d._record_snapshot(state_yb)
    enq_dates = [f["summary"].get("date") for f in enqueued]
    results["year_boundary_enqueue_dates"] = enq_dates
    log(f"year-boundary enqueued {enq_dates}")
    # ended = [day D, missed day]: both written despite
    # year_tick=100 (the old gate dropped both silently).
    assert enq_dates == [feeds["missed"]["summary"]["date"]
                         .replace(
                             feeds["missed"]["summary"]["date"]
                             [-2:],
                             f"{int(feeds['missed']['summary']['date'][-2:]) - 1:02d}"),
                         feeds["missed"]["summary"]["date"]], \
        enq_dates
    d.journal.close()
    journal.close()
    store.close()
    results["ok"] = True
    (SCRATCH / "results.json").write_text(
        json.dumps(results, indent=2, default=str))
    log("PROBE OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
