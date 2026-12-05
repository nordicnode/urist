#!/usr/bin/env python3
"""glm-t1-watch.py — resolve the T1 execution question: after the
route designates a valid dig, does a Dig job spawn and the terrain
change? The first GLM run's designation vanished with the terrain
unchanged, no Dig job and no Dig cancel ever observed — while the
game was unpaused directly (set_paused False) with the loop paused,
so the pause_guard / unpause path was suspect. This run drives the
game through the LOOP (resume) instead and polls the designation,
the live job list, the game tick, and the paused flag every 15s,
so the whole execution is visible. It also dumps the fort's mining
labors first (a fort with no working miner can never spawn the job).

Usage:
    /home/mikey/urist/.venv/bin/python glm-t1-watch.py \
        --repo ... --state-dir ... --http-port 8776 --df-port 5020 \
        --display :96 --df-dir .../scratch/glm-proof/df \
        --out .../scratch/glm-proof/proof-t1-watch \
        --box 3,95,50 --watch-secs 240
"""
import argparse
import json
import os
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

VENV_PY = "/home/mikey/urist/.venv/bin/python"


def http_get(url, token, timeout=30):
    req = urllib.request.Request(
        url, headers={"Authorization": f"Bearer {token}"}, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()[:300]
    except Exception as e:  # noqa: BLE001
        return None, str(e)


def http_post(url, token, payload, timeout=60):
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode(),
        headers={"Authorization": f"Bearer {token}",
                 "Content-Type": "application/json"},
        method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, raw[:300]
    except Exception as e:  # noqa: BLE001
        return None, str(e)


def read_sections(db, names):
    out = {}
    for _ in range(10):
        try:
            con = sqlite3.connect(f"file:{db}?mode=ro", uri=True,
                                  timeout=5.0)
            try:
                for name in names:
                    row = con.execute(
                        "SELECT tick, json FROM snapshots WHERE "
                        "section=?", (name,)).fetchone()
                    out[name] = (row[0], row[1]) if row else None
            finally:
                con.close()
            return out
        except sqlite3.Error:
            time.sleep(0.5)
    raise RuntimeError(f"world.db unreadable: {db}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--state-dir", required=True)
    ap.add_argument("--http-port", type=int, default=8776)
    ap.add_argument("--df-port", type=int, default=5020)
    ap.add_argument("--display", default=":96")
    ap.add_argument("--df-dir", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--tag", default="glm")
    ap.add_argument("--box", default="3,95,50")
    ap.add_argument("--watch-secs", type=int, default=240)
    args = ap.parse_args()

    if os.environ.get("DFH_AGENT_TOKEN"):
        print("t1-watch: REFUSAL — DFH_AGENT_TOKEN is set")
        return 2
    repo = Path(args.repo)
    state_dir = Path(args.state_dir).expanduser()
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    log_lines = []
    results = {"tag": args.tag, "box": args.box}

    def log(msg):
        print(msg, flush=True)
        log_lines.append(msg)

    box = tuple(int(v) for v in args.box.split(","))
    box6 = (box[0], box[1], box[2], box[0], box[1], box[2])

    sys.path.insert(0, str(repo / "src"))
    sys.path.insert(0, str(repo / "scripts"))
    from dfagent_harness.daemon import load_config, save_config  # noqa: E402
    from dfagent_harness.observe import collect  # noqa: E402
    from dfagent_harness.actions import (  # noqa: E402
        _run_helper, set_paused, get_paused)
    from dfagent_harness.digging import verify_dig  # noqa: E402
    from dfagent_harness import column as column_mod  # noqa: E402
    from dfhack_rpc import DFHackClient  # noqa: E402

    config = load_config(state_dir)
    config.http_port = args.http_port
    config.df_port = args.df_port
    config.display = args.display
    config.df_dir = str(args.df_dir)
    config.diary_enabled = False
    config.loop_paused = True
    save_config(state_dir, config)
    assert config.decider == "rule", f"decider {config.decider!r}"
    log(f"t1-watch: config written (tag={args.tag} decider=rule)")

    dfh = [VENV_PY, str(repo / "scripts" / "dfh.py")]
    r = subprocess.run(
        dfh + ["start", "--port", str(args.http_port),
               "--df-port", str(args.df_port),
               "--display", args.display,
               "--state-dir", str(state_dir)],
        cwd=str(repo), capture_output=True, text=True, timeout=300)
    print(r.stdout, flush=True)
    if r.returncode != 0:
        print(r.stderr, flush=True)
        return 1
    pid = int((state_dir / "daemon.pid").read_text().strip())
    token = (state_dir / "token").read_text().strip()
    base_url = f"http://127.0.0.1:{args.http_port}"
    log(f"t1-watch: daemon pid {pid}")
    world_db = state_dir / "world.db"

    client = DFHackClient("127.0.0.1", args.df_port, timeout=30.0)
    client.connect()

    # Mining labors: who can dig at all?
    try:
        state = collect(client)
        units = state.get("units") or {}
        log(f"t1-watch: units keys: {sorted(units.keys())[:12]}")
        citizens = units.get("citizen_list") or units.get("citizens") \
            or []
        miners = []
        for u in citizens if isinstance(citizens, list) else []:
            labors = u.get("labors") or u.get("labor") or ""
            if "min" in str(labors).lower():
                miners.append({"name": u.get("name"),
                               "labors": labors})
        results["miners"] = miners
        results["citizen_count"] = len(citizens) \
            if isinstance(citizens, list) else None
        log(f"t1-watch: citizens={results['citizen_count']} "
            f"miners={miners}")
    except Exception as exc:  # noqa: BLE001
        log(f"t1-watch: miner probe failed: {exc}")

    # One tick so the daemon derives its site, then pause everything.
    status, body = http_post(f"{base_url}/v1/control/daemon/resume",
                             token, {})
    log(f"t1-watch: resume -> {status}")
    deadline = time.time() + 300
    while time.time() < deadline:
        time.sleep(2)
        if read_sections(world_db, ["dig"]).get("dig"):
            break
    status, body = http_post(f"{base_url}/v1/control/daemon/pause",
                             token, {})
    set_paused(client, True)
    log(f"t1-watch: loop paused, game paused={get_paused(client)}")

    def probe_designations(b):
        try:
            probe = _run_helper(
                client, "probe_dig.lua",
                {"x0": b[0], "y0": b[1], "z0": b[2],
                 "x1": b[3], "y1": b[4], "z1": b[5]})
            return probe.get("dig_total")
        except Exception as exc:  # noqa: BLE001
            return f"probe error: {exc}"

    def dig_jobs_at(b):
        try:
            jobs = _run_helper(client, "jobs.lua", {})
            lst = jobs.get("list") if isinstance(jobs, dict) else None
            found = []
            for j in lst or []:
                if not isinstance(j, dict):
                    continue
                name = j.get("job_type_name") or ""
                pos = j.get("pos") or []
                if "Dig" in str(name) and len(pos) == 3 \
                        and b[0] <= pos[0] <= b[3] \
                        and b[1] <= pos[1] <= b[4] \
                        and b[2] <= pos[2] <= b[5]:
                    found.append({"type": name, "pos": pos,
                                  "id": j.get("id")})
            return found
        except Exception as exc:  # noqa: BLE001
            return f"jobs error: {exc}"

    def tile_class(x, y, z):
        try:
            col = column_mod.read_column(client, x, y)
            for s in col.get("strata") or []:
                if isinstance(s, dict) and s.get("z0", 0) <= z \
                        <= s.get("z1", 0):
                    return s.get("class")
            return None
        except Exception as exc:  # noqa: BLE001
            return f"column error: {exc}"

    # Designate through the route.
    status, body = http_post(f"{base_url}/v1/actions/dig", token,
                             {"box": list(box6), "mode": "dig"})
    log(f"t1-watch: POST dig -> {status} "
        f"ok={body.get('ok') if isinstance(body, dict) else body}")
    results["designate"] = {"http": status, "body": body,
                            "designations": probe_designations(box6),
                            "tile_before": tile_class(*box)}
    log(f"t1-watch: designations after POST: "
        f"{results['designate']['designations']} "
        f"tile_before={results['designate']['tile_before']}")

    # Drive the game through the LOOP and watch.
    status, body = http_post(f"{base_url}/v1/control/daemon/resume",
                             token, {})
    log(f"t1-watch: resume loop for execution -> {status}")
    polls = []
    t0 = time.time()
    done = None
    while time.time() - t0 < args.watch_secs:
        time.sleep(15)
        el = round(time.time() - t0)
        try:
            paused = get_paused(client)
        except Exception as exc:  # noqa: BLE001
            paused = f"error: {exc}"
        s, b = http_get(f"{base_url}/v1/status", token)
        tick = (b.get("meta") or {}).get("tick") \
            if isinstance(b, dict) else None
        poll = {"t": el, "paused": paused, "status_tick": tick,
                "designations": probe_designations(box6),
                "dig_jobs": dig_jobs_at(box6)}
        polls.append(poll)
        log(f"t1-watch poll t+{el}s paused={paused} tick={tick} "
            f"desig={poll['designations']} jobs={poll['dig_jobs']}")
        try:
            v = verify_dig(client, box6, "dig")
        except Exception as exc:  # noqa: BLE001
            v = {"error": str(exc)}
        if isinstance(v, dict) and v.get("complete"):
            done = v
            log(f"t1-watch: VERIFY COMPLETE at t+{el}s: {v}")
            break
    if done is None:
        try:
            done = verify_dig(client, box6, "dig")
        except Exception as exc:  # noqa: BLE001
            done = {"error": str(exc)}
        log(f"t1-watch: final verify: {done}")
    status, body = http_post(f"{base_url}/v1/control/daemon/pause",
                             token, {})
    set_paused(client, True)
    results["polls"] = polls
    results["verify"] = done
    results["tile_after"] = tile_class(*box)
    results["game_repaused"] = get_paused(client)
    log(f"t1-watch: tile_after={results['tile_after']} "
        f"repaused={results['game_repaused']}")

    r = subprocess.run(dfh + ["stop", "--state-dir", str(state_dir)],
                       capture_output=True, text=True, timeout=240)
    results["stop_rc"] = r.returncode
    log(f"t1-watch: stop rc={r.returncode}")
    (out_dir / "proof.json").write_text(
        json.dumps(results, indent=2, default=str))
    (out_dir / "proof.log").write_text("\n".join(log_lines) + "\n")
    log(f"t1-watch: proof written to {out_dir / 'proof.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
