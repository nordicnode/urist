#!/usr/bin/env python3
"""glm-diary-day2.py — second live diary day: does a real entry land?

Phase C produced a GAP marker (the AI entry failed validation:
2 wounds claimed vs 8 in the feed). This drives the game to the
next day boundary with diary on and records whether diary.md gains
a real narrative entry or another gap marker, plus the wall time
from the boundary crossing to the diary.md change.
"""

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

VENV_PY = "/home/mikey/urist/.venv/bin/python"


def log(msg):
    print(msg, flush=True)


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
            return e.code, raw[:500]
    except Exception as e:  # noqa: BLE001
        return None, str(e)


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
        print("diary-day2: REFUSAL — DFH_AGENT_TOKEN is set")
        return 2
    repo = Path(args.repo)
    state_dir = Path(args.state_dir).expanduser()
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(repo / "src"))
    sys.path.insert(0, str(repo / "scripts"))
    from dfagent_harness.daemon import load_config, save_config  # noqa: E402
    from dfagent_harness.actions import set_paused, get_paused  # noqa: E402
    from dfhack_rpc import DFHackClient  # noqa: E402

    client = DFHackClient("127.0.0.1", args.df_port, timeout=30.0)
    client.connect()
    set_paused(client, True)

    config = load_config(state_dir)
    config.http_port = args.http_port
    config.df_port = args.df_port
    config.display = args.display
    config.df_dir = str(args.df_dir)
    config.diary_enabled = True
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
    diary_md = state_dir / "diary.md"
    before = diary_md.read_text() if diary_md.exists() else ""
    log(f"diary-day2: diary.md before: {len(before)} chars")
    status, body = http_post(f"{base_url}/v1/control/daemon/resume",
                             token, {})
    log(f"diary-day2: resume -> {status} {body}")
    # Drive to the next day boundary.
    t_start = int(client.run_lua(
        "print(df.global.cur_year_tick)").strip())
    to_boundary = 1200 - (t_start % 1200) or 1200
    target = t_start + to_boundary
    log(f"diary-day2: tick {t_start}, {to_boundary} ticks to boundary")
    set_paused(client, False)
    crossed_at = None
    deadline = time.time() + 120
    while time.time() < deadline:
        time.sleep(2)
        try:
            if get_paused(client):
                set_paused(client, False)
            cur = int(client.run_lua(
                "print(df.global.cur_year_tick)").strip())
        except Exception as exc:  # noqa: BLE001
            log(f"diary-day2: poll failed: {exc}")
            continue
        if cur >= target:
            crossed_at = time.time()
            break
    set_paused(client, True)
    log(f"diary-day2: boundary crossed at wall {crossed_at} "
        f"(tick {cur if crossed_at else 'TIMEOUT'})")
    # Watch diary.md for the entry / marker (the loop's next tick
    # triggers the write; ticks take 46-91s, the write joins <=120s).
    entry_at = None
    added = ""
    watch_deadline = time.time() + 600
    while time.time() < watch_deadline:
        time.sleep(5)
        if diary_md.exists():
            cur_text = diary_md.read_text()
            if cur_text != before:
                entry_at = time.time()
                added = cur_text[len(before):]
                break
    result = {
        "tick_start": t_start, "ticks_to_boundary": to_boundary,
        "boundary_wall": crossed_at,
        "diary_changed": entry_at is not None,
        "seconds_boundary_to_diary_change":
            round(entry_at - crossed_at, 1)
            if (entry_at and crossed_at) else None,
        "added_chars": len(added),
        "added_tail": added[-1500:],
        "is_gap_marker": added.startswith("\n## ") and "GAP" in added[:400],
    }
    log(f"diary-day2: changed={result['diary_changed']} "
        f"wait_s={result['seconds_boundary_to_diary_change']} "
        f"gap={result['is_gap_marker']}")
    log(f"diary-day2: added tail: {added[-600:]}")
    http_post(f"{base_url}/v1/control/daemon/pause", token, {})
    set_paused(client, True)
    t0 = time.time()
    r = subprocess.run(dfh + ["stop", "--state-dir", str(state_dir)],
                       capture_output=True, text=True, timeout=240)
    result["final_stop"] = {"rc": r.returncode,
                            "seconds": round(time.time() - t0, 1)}
    log(f"diary-day2: final stop rc={r.returncode} "
        f"in {result['final_stop']['seconds']}s")
    (out_dir / "proof-diary-day2.json").write_text(
        json.dumps(result, indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
