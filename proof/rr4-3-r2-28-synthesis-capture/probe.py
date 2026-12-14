#!/usr/bin/env python3
"""RR4-3 / R2-28 remainder live proof: capture breadth +
model-written synthesis.

Scratch only: Xvfb :98 / RPC 5001 / daemon 8770, save
rr43-clean copied from saves-clean (125-04-01). Main fort
(:99/5000, daemon 8766) never touched. Stack recorded for
teardown; teardown run by hand after exit.

Flow: load clean base paused -> daemon up, loop RUNNING,
decider external -> probe posts a deliberately deviating
task:make_bed (production route, not food/drink) fresh each
tick while the suggestion in force is build_still -> outcome
tracker verifies bed_items rises (production:beds) ->
reflection mints a candidate, a second distinct verdict
promotes it -> daemon stopped, then reflect() with the real
decision_llm.synthesize_text transport writes model
synthesis over the live lessons, and a raising transport
falls back to deterministic with model_error named.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path("/home/hatch/workspace/df-agent-harness")
WT = Path("/home/hatch/workspace/df-agent-harness-rr4-3")
VENV = REPO / ".venv" / "bin" / "python"
SCRATCH = REPO / "scratch" / "rr4-3-r2-28"
SCRATCH_DF = REPO / "scratch" / "m2-embark" / "df"
CLEAN = REPO / "saves-clean" / "region2-00125-04-01-clean"
SAVE = "rr43-clean"
DISPLAY, DF_PORT, PORT = ":98", 5001, 8770
STATE_DIR = SCRATCH / "state"
sys.path.insert(0, str(WT / "src"))


def log(m):
    print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True)


def http(method, path, token=None, body=None):
    req = urllib.request.Request(
        f"http://127.0.0.1:{PORT}{path}",
        data=json.dumps(body).encode() if body is not None
        else None,
        headers={**({"Authorization": f"Bearer {token}"}
                     if token else {}),
                 "Content-Type": "application/json"},
        method=method)
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def main() -> int:
    results: dict = {"posts": []}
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
    from dfagent_harness import actions, deblibs, deviation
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
                    "bed_units": stocks.get("bed_units"),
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
        "loop_paused": False, "diary_enabled": False,
        "fast_interval": 2.0, "paused_interval": 2.0,
        "slow_interval": 15.0, "planner_interval": 5.0,
        "decider": "external",
        "planner_max_actions": 10, "planner_other_actions": 10,
        "reflection_interval_s": 5.0,
        "reflection_threshold": 5}))
    denv = {k: v for k, v in os.environ.items()
            if k != "DFH_AGENT_TOKEN"}
    denv["PYTHONPATH"] = str(WT / "src")
    daemon = subprocess.Popen(
        [str(VENV), str(WT / "scripts" / "dfh.py"), "daemon",
         "--port", str(PORT), "--df-port", str(DF_PORT),
         "--display", DISPLAY, "--state-dir", str(STATE_DIR)],
        cwd=str(WT), env=denv,
        stdout=open(SCRATCH / "daemon.log", "ab"),
        stderr=subprocess.STDOUT, start_new_session=True)
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        try:
            status, data = http("GET", "/v1/health")
            if status == 200 and data.get("ready"):
                break
        except Exception:
            pass
        if daemon.poll() is not None:
            raise SystemExit(f"daemon exited rc={daemon.returncode}")
        time.sleep(1.0)
    else:
        raise SystemExit("daemon never ready")
    df_pids = [int(e.name) for e in Path("/proc").iterdir()
               if e.name.isdigit()
               and (e / "comm").read_text().strip()
               == "Dwarf_Fortress"
               and os.readlink(e / "cwd") == str(SCRATCH_DF)]
    assert len(df_pids) == 1, df_pids
    proc = subprocess.run(
        [str(VENV), str(WT / "scripts" / "teardown_scratch.py"),
         "record", "--track", "rr4-3-r2-28",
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

    # Deviate with task:make_bed (production:beds) fresh each
    # tick until capture promotes a skill, max ~20 min.
    reflection = {}
    promoted = []
    deadline = time.monotonic() + 1200
    last_loop_tick = None
    while time.monotonic() < deadline:
        status, data = http("GET", "/v1/skills?status=skill",
                            token)
        assert status == 200, data
        promoted = [x for x in data.get("skills") or []
                    if x["sequence"][0]["action"]
                    == "task:make_bed"]
        status, data = http("GET", "/v1/reflection", token)
        assert status == 200, data
        reflection = data
        if promoted:
            break
        status, prompt = http("GET", "/v1/decider/prompt", token)
        if status != 200:
            log(f"prompt {status} {prompt}")
            time.sleep(5.0)
            continue
        loop_tick = prompt.get("loop_tick")
        if loop_tick == last_loop_tick:
            time.sleep(3.0)
            continue
        text = prompt.get("user") or ""
        match = re.search(r"Suggested action: [^\n]+", text)
        suggestion = match.group(0) if match else None
        job = deviation.suggestion_job(suggestion)
        if job in ("make_bed", None):
            last_loop_tick = loop_tick
            time.sleep(3.0)
            continue
        body = {
            "base_snapshot_tick": prompt.get("snapshot_tick"),
            "base_loop_tick": loop_tick,
            "actions": [{
                "action": "task:make_bed", "kwargs": {"count": 1},
                "reason": "capture breadth proof: deliberately "
                          f"not the {job} suggestion; beds "
                          "first"}],
            "reasoning": "RR4-3 production capture proof"}
        status, resp = http("POST", "/v1/decider/decision",
                            token, body)
        dev = reflection.get("deviations") or {}
        log(f"loop {loop_tick} suggestion_job={job} "
            f"post task:make_bed -> {status} dev={dev}")
        results["posts"].append(
            {"loop_tick": loop_tick, "suggestion": suggestion,
             "suggestion_job": job, "action": "task:make_bed",
             "status": status})
        if status == 200:
            last_loop_tick = loop_tick
        time.sleep(5.0)
    results["reflection"] = reflection
    results["promoted"] = promoted
    dev = reflection.get("deviations") or {}
    lessons = [x for x in reflection.get("lessons") or []
               if x["kind"] == "deviation_worked"]
    log(f"deviations={dev} promoted={promoted} "
        f"lessons={lessons}")
    assert promoted, "no production skill promoted"
    skill = promoted[0]
    assert len(skill["successes"]) >= 2, skill
    assert skill["verification"]["metric"] == "bed_items", skill
    assert all(e["after"] > e["before"]
               for e in skill["successes"]), skill
    results["skill"] = skill

    # Journal cross-check: production outcome verdicts.
    db = sqlite3.connect(f"file:{STATE_DIR}/journal.db?mode=ro",
                         uri=True)
    outcomes = db.execute(
        "SELECT kind, detail FROM daemon_events "
        "WHERE kind LIKE 'outcome%' ORDER BY id").fetchall()
    hal = db.execute(
        "SELECT id, tick, action, goal_key, ok FROM decisions "
        "WHERE decider='hal' ORDER BY id").fetchall()
    db.close()
    results["journal"] = {"hal": hal, "outcomes": outcomes}
    log(f"hal={hal} outcomes={outcomes}")
    assert any(k == "outcome_verified"
               and d.startswith("production:beds")
               for k, d in outcomes), outcomes

    clock = c.run_lua(
        "print(df.global.cur_year, df.global.cur_year_tick)")
    year, tick = (int(x) for x in clock.split()[:2])
    results["tick_after"] = {"year": year, "tick": tick}
    log(f"tick {live['tick']} -> {tick}")
    assert tick > live["tick"]

    # Model synthesis legs. Stop the scratch daemon first so
    # its reflection thread cannot interleave writes with the
    # in-process reflect() calls (teardown still owns DF/Xvfb;
    # the recorded daemon pid will already be gone, which
    # teardown verifies).
    os.kill(daemon.pid, signal.SIGTERM)
    try:
        daemon.wait(timeout=60)
    except subprocess.TimeoutExpired:
        os.kill(daemon.pid, signal.SIGKILL)
        daemon.wait(timeout=30)
    log(f"daemon stopped rc={daemon.returncode}")
    from dfagent_harness import reflection as reflection_mod
    from dfagent_harness.decision_llm import synthesize_text
    out = reflection_mod.reflect(
        STATE_DIR, force=True, synthesize_fn=synthesize_text)
    model_synthesis = out["synthesis"]
    results["model_synthesis"] = model_synthesis
    log(f"model synthesis: {json.dumps(model_synthesis)[:800]}")
    assert model_synthesis["method"] == "model", model_synthesis
    assert model_synthesis["model"], model_synthesis
    assert model_synthesis["lines"], model_synthesis

    def boom(prompt):
        raise RuntimeError("probe-forced provider failure")

    out = reflection_mod.reflect(STATE_DIR, force=True,
                                 synthesize_fn=boom)
    fallback = out["synthesis"]
    results["fallback_synthesis"] = fallback
    log(f"fallback synthesis: {json.dumps(fallback)[:500]}")
    assert fallback["method"] == "deterministic", fallback
    assert "probe-forced" in fallback["model_error"], fallback

    log("all checks PASS")
    (SCRATCH / "results.json").write_text(
        json.dumps(results, indent=2, default=str) + "\n")
    print("PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
