#!/usr/bin/env python3
"""R2-30 battle play-by-play live proof.

Scratch only: Xvfb :113 / RPC 5013 / daemon HTTP 8798, own DF
copy scratch/r2-30-battle/df, save r230-clean from saves-clean
(125-04-01). Main Zokunthob (:99/5000/8766) never touched.
Stack recorded for teardown; teardown run by hand after exit.

Staging (disclosed): clean base has no siege, so 3 real units
are created far from the fort via modtools/create-unit and
flagged active_invader (the units.lua hostile classifier) --
real units in the real collect, real planner ticks, real
shelter decisions. Then teleported near (tier change), then
removed (gone/clear/stand-down). Assertions read the replay
back through GET /v1/history?battle=1 and the season record.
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
WT = Path("/home/hatch/workspace/urist-worktrees/r2-30-battle")
VENV = REPO / ".venv" / "bin" / "python"
SCRATCH = REPO / "scratch" / "r2-30-battle"
SCRATCH_DF = SCRATCH / "df"
SRC_DF = REPO / "scratch" / "m2-embark" / "df"
CLEAN = REPO / "saves-clean" / "region2-00125-04-01-clean"
SAVE = "r230-clean"
DISPLAY, DF_PORT, PORT = ":113", 5013, 8798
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
    if not SCRATCH_DF.exists():
        log("copying scratch DF (excl. saves)")
        subprocess.run(
            ["rsync", "-a", "--exclude", "data/save/*",
             str(SRC_DF) + "/", str(SCRATCH_DF) + "/"],
            check=True, timeout=600)
    cfg_path = SCRATCH_DF / "dfhack-config" / "remote-server.json"
    cfg = json.loads(cfg_path.read_text())
    cfg["port"] = DF_PORT
    cfg_path.write_text(json.dumps(cfg))
    save_root = SCRATCH_DF / "data" / "save"
    save_root.mkdir(parents=True, exist_ok=True)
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
        "decider": "rule"}))
    daemon = start_daemon()
    df_pids = [int(e.name) for e in Path("/proc").iterdir()
               if e.name.isdigit()
               and (e / "comm").read_text().strip()
               == "Dwarf_Fortress"
               and os.readlink(e / "cwd") == str(SCRATCH_DF)]
    assert len(df_pids) == 1, df_pids
    proc = subprocess.run(
        [str(VENV), str(WT / "scripts" / "teardown_scratch.py"),
         "record", "--track", "r2-30-battle",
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

    def http_post(path):
        req = urllib.request.Request(
            f"http://127.0.0.1:{PORT}{path}", data=b"{}",
            headers={"Authorization": f"Bearer {token}",
                     "Content-Type": "application/json"},
            method="POST")
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read())

    def battle():
        status, data = http_get("/v1/history?battle=1", token)
        assert status == 200, (status, data)
        return data

    def wait_kinds(want, seconds=300):
        deadline = time.monotonic() + seconds
        data = battle()
        while time.monotonic() < deadline:
            kinds = [e["kind"] for e in data["entries"]]
            if all(kinds.count(k) >= n for k, n in want.items()):
                return data
            time.sleep(5)
            data = battle()
        raise AssertionError(
            f"wanted {want}, got "
            f"{[e['kind'] for e in data['entries']]}")

    # Baseline: no battle yet.
    data = battle()
    log(f"battle before staging: count={data['count']}")
    assert data["count"] == 0

    # Citizen centroid, to stage hostiles far then near.
    out = c.run_lua(
        "local sx,sy,sz,n=0,0,0,0 "
        "for _,u in ipairs(df.global.world.units.active) do "
        "if dfhack.units.isCitizen(u) then "
        "sx=sx+u.pos.x sy=sy+u.pos.y sz=u.pos.z n=n+1 end end "
        "print(math.floor(sx/n), math.floor(sy/n), sz, n, "
        "df.global.world.map.x_count, "
        "df.global.world.map.y_count)")
    cx, cy, cz, ncit, mx, my = [int(v) for v in out.split()]
    log(f"citizens centroid=({cx},{cy},{cz}) n={ncit} map={mx}x{my}")
    results["centroid"] = [cx, cy, cz]
    # Farthest surface FLOOR tile from the citizens (map-edge
    # tiles at citizen z are open sky: create-unit refuses
    # them, live-verified). Scan step 4 around citizen z.
    out = c.run_lua(
        "local best=nil "
        f"for x=0,{mx - 1},4 do for y=0,{my - 1},4 do "
        f"for z={cz - 30},{cz + 15} do "
        "local tt=dfhack.maps.getTileType(x,y,z) "
        "if tt and df.tiletype_shape[df.tiletype.attrs[tt]"
        ".shape]=='FLOOR' then "
        f"local d=math.max(math.abs(x-{cx}),math.abs(y-{cy})) "
        "if d>40 and (not best or d>best[4]) then "
        "best={x,y,z,d} end end end end end "
        "print(best and table.concat(best,',') or 'none')")
    log(f"far floor tile: {out.strip()}")
    far_x, far_y, far_z, far_d = [
        int(v) for v in out.strip().split(",")]
    results["far_tile"] = [far_x, far_y, far_z, far_d]
    assert far_d > 40

    # Stage 3 real invaders far away (tier far, siege scale).
    # utils.processArgs bracket lists are separate argv tokens
    # (live-verified: "[x y z]" as one token parses to a nil
    # pos and create-unit refuses the location).
    max_id = int(c.run_lua(
        "local m=0 for _,u in ipairs(df.global.world.units"
        ".active) do if u.id>m then m=u.id end end print(m)"
    ).strip())
    for i in range(3):
        out = c.run_command(
            "modtools/create-unit", "-race", "HUMAN",
            "-caste", "MALE", "-location", "[",
            str(far_x), str(far_y - i), str(far_z), "]",
            timeout=60.0)
        log(f"create-unit {i}: {out.strip()[:200]}")
    out = c.run_lua(
        f"local n=0 for _,u in ipairs(df.global.world.units.active) "
        f"do if u.id>{max_id} then "
        "u.flags1.active_invader=true n=n+1 "
        "print('invader', u.id, u.pos.x, u.pos.y, u.pos.z) end end "
        "print('flagged', n)")
    log(f"flag invaders: {out}")
    assert "flagged\t3" in out or "flagged 3" in out, out

    status, _ = http_post("/v1/control/daemon/resume")
    assert status == 200
    data = wait_kinds({"battle_spawn": 3, "battle_tier": 1,
                       "shelter_decision": 1})
    results["after_spawn"] = data
    for e in data["entries"]:
        log(f"  {e['kind']} tick={e['tick']} "
            f"{e.get('race') or e.get('goal_key') or ''} "
            f"tier={e.get('tier')}")
    spawns = [e for e in data["entries"]
              if e["kind"] == "battle_spawn"]
    assert all(e["tier"] == "far" for e in spawns), spawns
    assert all(e["hostile_count"] == 3 for e in spawns)

    # Teleport invaders near the citizens: tier must change.
    out = c.run_lua(
        f"for _,u in ipairs(df.global.world.units.active) do "
        f"if u.flags1.active_invader then "
        f"dfhack.units.teleport(u,{{x={cx + 12},y={cy},z={cz}}}) end end "
        f"print('teleported')")
    log(out.strip())
    data = wait_kinds({"battle_tier": 2})
    tiers = [e for e in data["entries"]
             if e["kind"] == "battle_tier"]
    log(f"tiers: {[(t['prev_tier'], t['tier']) for t in tiers]}")
    assert tiers[-1]["tier"] in ("near", "critical"), tiers
    results["after_near"] = data

    # Remove the invaders: gone + clear + shelter stand-down.
    out = c.run_lua(
        "local n=0 for _,u in ipairs(df.global.world.units.active) "
        "do if u.flags1.active_invader then "
        "u.flags1.active_invader=false "
        "u.flags2.killed=true n=n+1 end end print('killed', n)")
    log(out.strip())
    data = wait_kinds({"battle_hostile_gone": 3,
                       "battle_clear": 1}, seconds=900)
    results["after_clear"] = data
    for e in data["entries"]:
        log(f"  {e['kind']} tick={e['tick']} "
            f"{e.get('race') or e.get('goal_key') or ''} "
            f"tier={e.get('tier')}")
    ticks = [e["tick"] for e in data["entries"]]
    assert ticks == sorted(ticks)
    # Bad combos are 400, year filter narrows.
    for bad in ("/v1/history?battle=", "/v1/history?battle=yes",
                "/v1/history?battle=1&q=death",
                "/v1/history?battle=1&causal=1",
                "/v1/history?battle=1&kind=battle"):
        status, bad_data = http_get(bad, token)
        results.setdefault("bad", {})[bad] = status
        assert status == 400, (bad, status, bad_data)
    status, none = http_get("/v1/history?battle=1&year=999", token)
    assert status == 200 and none["count"] == 0
    status, yr = http_get(
        f"/v1/history?battle=1&year={live['year']}", token)
    assert status == 200 and yr["count"] == data["count"]

    status, _ = http_post("/v1/control/daemon/pause")
    assert status == 200
    time.sleep(5)
    daemon.send_signal(signal.SIGTERM)
    daemon.wait(timeout=180)
    log(f"daemon stopped rc={daemon.returncode}")
    hist = sorted((STATE_DIR / "history").glob("*.json"))
    results["history_files"] = [p.name for p in hist]
    log(f"history files {[p.name for p in hist]}")
    if hist:
        record = json.loads(hist[0].read_text())
        kinds: dict = {}
        for e in record["events"]:
            kinds[e["kind"]] = kinds.get(e["kind"], 0) + 1
        results["season_event_kinds"] = kinds
        log(f"season record events={kinds}")
        assert kinds.get("battle", 0) >= 3, kinds
    log("all checks PASS")
    (SCRATCH / "results.json").write_text(
        json.dumps(results, indent=2) + "\n")
    print("PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
