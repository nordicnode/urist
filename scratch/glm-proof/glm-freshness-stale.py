#!/usr/bin/env python3
"""glm-freshness-stale.py — watch /v1/status ages until a section
goes stale (>60s) with the loop paused, and re-probe GET
/v1/snapshot twice (the stop-diary D2 run saw the 2nd GET fail
with a connection error — check whether that reproduces).

Starts a GLM daemon (diary off, loop paused) on a fresh state dir,
polls status every 10s for up to 180s, records the per-section ages
and the fresh->stale transition, then GETs the snapshot twice and
compares the world.db rows before/after. Stops the daemon.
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


def log(msg):
    print(msg, flush=True)


def http_get(url, token, timeout=30):
    req = urllib.request.Request(
        url, headers={"Authorization": f"Bearer {token}"}, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode())
        except Exception:
            return e.code, e.read().decode()[:500]
    except Exception as e:  # noqa: BLE001
        return None, str(e)


def read_ticks(db):
    out = {}
    for _ in range(10):
        try:
            con = sqlite3.connect(f"file:{db}?mode=ro", uri=True,
                                  timeout=5.0)
            try:
                for name in ("dig", "gather", "stocks", "status"):
                    row = con.execute(
                        "SELECT tick, json FROM snapshots WHERE "
                        "section=?", (name,)).fetchone()
                    out[name] = row[0] if row else None
            finally:
                con.close()
            return out
        except sqlite3.Error:
            time.sleep(0.5)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--state-dir", required=True)
    ap.add_argument("--http-port", type=int, default=8776)
    ap.add_argument("--df-port", type=int, default=5020)
    ap.add_argument("--display", default=":93")
    ap.add_argument("--df-dir", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    if os.environ.get("DFH_AGENT_TOKEN"):
        print("freshness-stale: REFUSAL — DFH_AGENT_TOKEN is set")
        return 2
    repo = Path(args.repo)
    state_dir = Path(args.state_dir).expanduser()
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(repo / "src"))
    sys.path.insert(0, str(repo / "scripts"))
    from dfagent_harness.daemon import load_config, save_config  # noqa: E402

    config = load_config(state_dir)
    config.http_port = args.http_port
    config.df_port = args.df_port
    config.display = args.display
    config.df_dir = str(args.df_dir)
    config.diary_enabled = False
    config.loop_paused = True
    save_config(state_dir, config)
    assert config.decider == "rule"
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
    token = (state_dir / "token").read_text().strip()
    base_url = f"http://127.0.0.1:{args.http_port}"
    world_db = state_dir / "world.db"
    results = {"series": [], "stale_seen": False}
    # The loop is paused: no new ticks, so section ages grow from
    # the startup collect. Poll until some section ages past 60s.
    deadline = time.time() + 180
    while time.time() < deadline:
        status, body = http_get(f"{base_url}/v1/status", token)
        fr = body.get("freshness") if isinstance(body, dict) else None
        results["series"].append({"http": status, "freshness": fr})
        log(f"freshness: http={status} ages="
            f"{json.dumps((fr or {}).get('sections'))} "
            f"stocks={(fr or {}).get('stocks')}")
        if fr and any(isinstance(v, (int, float)) and v > 60
                      for v in (fr.get("sections") or {}).values()):
            results["stale_seen"] = True
            log("freshness: a section went stale (>60s)")
            break
        time.sleep(10)
    # Snapshot re-probe: two GETs, rows before/after.
    before = read_ticks(world_db)
    s1, b1 = http_get(f"{base_url}/v1/snapshot?diff_only=true", token)
    s2, b2 = http_get(f"{base_url}/v1/snapshot?diff_only=true", token)
    after = read_ticks(world_db)
    results["snapshot_reprobe"] = {
        "http": [s1, s2], "rows_before": before, "rows_after": after,
        "rows_unchanged": before == after,
        "bodies_equal": b1 == b2,
        "body1_keys": sorted(b1.keys()) if isinstance(b1, dict) else None,
        "body2_error": b2 if s2 is None else None,
    }
    log(f"snapshot re-probe: http={[s1, s2]} rows_unchanged="
        f"{before == after} bodies_equal={b1 == b2}")
    t0 = time.time()
    r = subprocess.run(dfh + ["stop", "--state-dir", str(state_dir)],
                       capture_output=True, text=True, timeout=240)
    results["stop"] = {"rc": r.returncode,
                       "seconds": round(time.time() - t0, 1)}
    log(f"freshness-stale: stop rc={r.returncode}")
    (out_dir / "proof-freshness-stale.json").write_text(
        json.dumps(results, indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
