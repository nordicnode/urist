#!/usr/bin/env python3
"""glm-stop-diary.py — live scratch proof for stop() join, the diary
bound (live leg), and the cheap checks (items 2-4).

Assumes the scratch fort is already loaded and paused (glm-load.py)
and the scratch DF is up. Runs against ONE code checkout (--repo)
— normally the GLM worktree; the dig proof already covers the
base comparison for the dig gate.

Phase D (cheap checks, loop paused + game paused):
  D1 /v1/status freshness before any tick (missing if never collected)
  D2 GET /v1/snapshot read-only: world.db snapshot rows identical
     across two GETs (baselines do not move on a peek)
  D3 /v1/status freshness after one tick (stocks fresh <=60s), then
     again after 65s and 125s (stale after, or refreshed — recorded
     as observed)
Phase A (stop join):
  resume the loop, sleep 2s so a tick is in flight, then time a
  graceful `dfh.py stop`: join delay shows in the journal as the
  gap between "graceful stop started" and "stop-time quicksave
  starting"; the quicksave must land and the game must be left
  paused; no "did not exit within" journal row may appear.
Phase C (diary live leg):
  restart with diary on, resume the loop, run until a new day is
  sampled: diary.md must gain the day's entry (or a gap marker +
  diary_error row), and snapshot ticks must keep landing within
  the 120s bound after the day boundary.
Phase E (cancel attribution, opportunistic):
  scan the scratch journal/bus for cancel reports and check the
  attribution recorded for them (per-job vs batch-wide).

Usage:
    /home/mikey/urist/.venv/bin/python glm-stop-diary.py \
        --repo /home/mikey/urist-worktrees/glm-tier1-tier2-scratch-proof \
        --state-dir ~/.config/df-agent-harness-scratch-glmproof \
        --http-port 8776 --df-port 5020 --display :96 \
        --df-dir .../scratch/glm-proof/df --out .../scratch/glm-proof/proof-stop-diary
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
        raw = e.read().decode()
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, raw[:500]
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
            return e.code, raw[:500]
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


def journal_rows(db, kinds, limit=40):
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5.0)
        try:
            q = ("SELECT id, at, tick, kind, detail FROM daemon_events "
                 "WHERE kind IN (%s) ORDER BY id DESC LIMIT ?" %
                 ",".join("?" * len(kinds)))
            rows = con.execute(q, (*kinds, limit)).fetchall()
            return [{"id": r[0], "at": r[1], "tick": r[2], "kind": r[3],
                     "detail": r[4]} for r in rows]
        finally:
            con.close()
    except Exception as exc:  # noqa: BLE001
        return [{"error": str(exc)}]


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
    args = ap.parse_args()

    if os.environ.get("DFH_AGENT_TOKEN"):
        print("stop-diary: REFUSAL — DFH_AGENT_TOKEN is set")
        return 2
    repo = Path(args.repo)
    state_dir = Path(args.state_dir).expanduser()
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    log_lines = []
    results = {"tag": args.tag, "repo": str(repo)}

    def log(msg):
        print(msg, flush=True)
        log_lines.append(msg)

    def save():
        (out_dir / "proof.json").write_text(
            json.dumps(results, indent=2, default=str))
        (out_dir / "proof.log").write_text("\n".join(log_lines) + "\n")

    sys.path.insert(0, str(repo / "src"))
    sys.path.insert(0, str(repo / "scripts"))
    from dfagent_harness.daemon import load_config, save_config  # noqa: E402
    from dfagent_harness.actions import set_paused, get_paused  # noqa: E402
    from dfhack_rpc import DFHackClient  # noqa: E402

    dfh = [VENV_PY, str(repo / "scripts" / "dfh.py")]
    world_db = state_dir / "world.db"
    journal_db = state_dir / "journal.db"
    base_url = f"http://127.0.0.1:{args.http_port}"

    def start_daemon(diary_enabled):
        config = load_config(state_dir)
        config.http_port = args.http_port
        config.df_port = args.df_port
        config.display = args.display
        config.df_dir = str(args.df_dir)
        config.diary_enabled = diary_enabled
        config.loop_paused = True
        save_config(state_dir, config)
        assert config.decider == "rule", \
            f"decider is {config.decider!r}, not 'rule'"
        r = subprocess.run(
            dfh + ["start", "--port", str(args.http_port),
                   "--df-port", str(args.df_port),
                   "--display", args.display,
                   "--state-dir", str(state_dir)],
            cwd=str(repo), capture_output=True, text=True, timeout=300)
        print(r.stdout, flush=True)
        if r.returncode != 0:
            print(r.stderr, flush=True)
            raise RuntimeError("daemon start failed")
        pid = int((state_dir / "daemon.pid").read_text().strip())
        token = (state_dir / "token").read_text().strip()
        log(f"daemon started pid {pid} diary_enabled={diary_enabled}")
        return pid, token

    def stop_daemon():
        t0 = time.time()
        r = subprocess.run(
            dfh + ["stop", "--state-dir", str(state_dir)],
            capture_output=True, text=True, timeout=240)
        return {"rc": r.returncode, "seconds": round(time.time() - t0, 1),
                "stdout": r.stdout[-1500:], "stderr": r.stderr[-500:]}

    client = DFHackClient("127.0.0.1", args.df_port, timeout=30.0)
    client.connect()
    log("stop-diary: RPC connected to scratch DF")
    set_paused(client, True)

    try:
        # ---------- Phase D + A on one daemon (diary off) ----------
        pid, token = start_daemon(diary_enabled=False)

        # D1: freshness before any tick.
        status, body = http_get(f"{base_url}/v1/status", token)
        results["D1_status_pre_tick"] = {"http": status, "body": body}
        log(f"D1 pre-tick status: http={status} "
            f"freshness={json.dumps(body.get('freshness') if isinstance(body, dict) else body)[:500]}")

        # Resume for one tick, then pause again.
        status, body = http_post(
            f"{base_url}/v1/control/daemon/resume", token, {})
        log(f"resume -> {status} {body}")
        deadline = time.time() + 300
        first_tick = None
        while time.time() < deadline:
            time.sleep(2)
            secs = read_sections(world_db, ["dig"])
            if secs.get("dig"):
                first_tick = secs["dig"][0]
                break
        log(f"first snapshot tick after resume: {first_tick}")
        results["first_tick"] = first_tick
        status, body = http_post(
            f"{base_url}/v1/control/daemon/pause", token, {})
        log(f"pause loop -> {status} {body}")
        set_paused(client, True)

        # D2: snapshot read-only (loop paused, game paused).
        before = read_sections(world_db, ["dig", "gather", "stocks",
                                          "status"])
        s1, b1 = http_get(f"{base_url}/v1/snapshot?diff_only=true",
                          token)
        s2, b2 = http_get(f"{base_url}/v1/snapshot?diff_only=true",
                          token)
        after = read_sections(world_db, ["dig", "gather", "stocks",
                                         "status"])
        results["D2_snapshot_readonly"] = {
            "http": [s1, s2],
            "rows_before": {k: (v[0] if v else None)
                           for k, v in before.items()},
            "rows_after": {k: (v[0] if v else None)
                          for k, v in after.items()},
            "json_unchanged": before == after,
            "snap1_keys": sorted(b1.keys()) if isinstance(b1, dict)
            else str(b1)[:200],
        }
        log(f"D2 snapshot read-only: http={s1},{s2} "
            f"rows_unchanged={before == after}")

        # D3: freshness after the tick, then over time (loop paused).
        series = {}
        status, body = http_get(f"{base_url}/v1/status", token)
        series["t0_post_tick"] = body.get("freshness") \
            if isinstance(body, dict) else body
        log(f"D3 t0 freshness: {json.dumps(series['t0_post_tick'])[:400]}")
        time.sleep(65)
        status, body = http_get(f"{base_url}/v1/status", token)
        series["t65s"] = body.get("freshness") \
            if isinstance(body, dict) else body
        log(f"D3 t65 freshness: {json.dumps(series['t65s'])[:400]}")
        time.sleep(60)
        status, body = http_get(f"{base_url}/v1/status", token)
        series["t125s"] = body.get("freshness") \
            if isinstance(body, dict) else body
        log(f"D3 t125 freshness: {json.dumps(series['t125s'])[:400]}")
        results["D3_freshness_series"] = series

        # ---------- Phase A: stop with a tick in flight ----------
        saves_before = sorted(
            str(p) for p in
            (Path(args.df_dir) / "data" / "save").iterdir())
        status, body = http_post(
            f"{base_url}/v1/control/daemon/resume", token, {})
        log(f"Phase A resume -> {status} {body}")
        time.sleep(2)  # a tick (full collect, seconds) is in flight
        stop = stop_daemon()
        saves_after = sorted(
            str(p) for p in
            (Path(args.df_dir) / "data" / "save").iterdir())
        try:
            paused_after = get_paused(client)
        except Exception as exc:  # noqa: BLE001
            paused_after = f"error: {exc}"
        stop_rows = journal_rows(
            journal_db,
            ["daemon_stopping", "daemon_error", "quicksave_skipped"])
        results["A_stop_join"] = {
            "stop": stop,
            "new_saves": [s for s in saves_after
                          if s not in saves_before],
            "game_paused_after_stop": paused_after,
            "journal_tail": stop_rows,
            "daemon_pid_gone": not Path(f"/proc/{pid}").exists(),
        }
        log(f"Phase A stop: rc={stop['rc']} in {stop['seconds']}s "
            f"new_saves={results['A_stop_join']['new_saves']} "
            f"paused_after={paused_after}")
        log(f"Phase A journal: {json.dumps(stop_rows)[:1200]}")
        save()

        # ---------- Phase C: diary live leg (diary on) ----------
        diary_md = state_dir / "diary.md"
        diary_before = diary_md.read_text() if diary_md.exists() else ""
        pid2, token2 = start_daemon(diary_enabled=True)
        status, body = http_post(
            f"{base_url}/v1/control/daemon/resume", token2, {})
        log(f"Phase C resume -> {status} {body}")
        # Watch the status section date; a new day triggers the write.
        date0 = None
        secs = read_sections(world_db, ["status"])
        txt0 = secs.get("status", (None, ""))[1] or ""
        m = __import__("re").search(
            r"(\d{3,4})-(\d{2})-(\d{2})", txt0 if isinstance(txt0, str)
            else "")
        date0 = m.group(0) if m else None
        log(f"Phase C start date in status section: {date0}")
        # Drive the game directly to the next day boundary. The
        # loop's tick-path unpause fails post-reload (known
        # set_paused flake, not GLM), so the loop alone advances
        # the game ~7 ticks in 250s — no day boundary inside the
        # 600s watch. A direct unpause (Space fallback) runs at
        # ~100 tps, so ~1200 ticks to the next midnight takes
        # ~12s. The loop keeps ticking concurrently; its first
        # tick after the boundary triggers the diary write, which
        # is what the watch below measures.
        try:
            t_start = int(client.run_lua(
                "print(df.global.cur_year_tick)").strip())
        except Exception as exc:  # noqa: BLE001
            t_start = None
            log(f"Phase C drive: tick read failed: {exc}")
        if t_start is not None:
            to_boundary = 1200 - (t_start % 1200)
            if to_boundary <= 0:
                to_boundary = 1200
            target = t_start + to_boundary
            log(f"Phase C drive: tick {t_start}, {to_boundary} "
                f"ticks to the next day (target {target})")
            set_paused(client, False)
            drive_deadline = time.time() + 120
            crossed = None
            while time.time() < drive_deadline:
                time.sleep(2)
                try:
                    if get_paused(client):
                        set_paused(client, False)
                    cur = int(client.run_lua(
                        "print(df.global.cur_year_tick)").strip())
                except Exception as exc:  # noqa: BLE001
                    log(f"Phase C drive: poll failed: {exc}")
                    continue
                if cur >= target:
                    crossed = cur
                    break
            try:
                set_paused(client, True)
            except Exception as exc:  # noqa: BLE001
                log(f"Phase C drive: re-pause failed: {exc}")
            log(f"Phase C drive: boundary crossed at tick {crossed} "
                f"(target {target})" if crossed is not None else
                "Phase C drive: TIMEOUT before the day boundary")
            results["C_diary_live_drive"] = {
                "tick_start": t_start, "ticks_to_boundary": to_boundary,
                "tick_crossed": crossed}
        boundary_at = None
        tick_at_boundary = None
        entry_at = None
        diary_result = None
        deadline = time.time() + 600
        last_tick = None
        tick_log = []
        while time.time() < deadline:
            time.sleep(5)
            secs = read_sections(world_db, ["status"])
            row = secs.get("status")
            if row:
                last_tick = row[0]
                txt = row[1] or ""
                m = __import__("re").search(r"(\d{3,4})-(\d{2})-(\d{2})",
                                            txt if isinstance(txt, str)
                                            else "")
                d = m.group(0) if m else None
                if date0 and d and d != date0 and boundary_at is None:
                    boundary_at = time.time()
                    tick_at_boundary = row[0]
                    log(f"Phase C: day boundary {date0} -> {d} at "
                        f"tick {row[0]}")
                tick_log.append((round(time.time(), 1), row[0], d))
            if diary_md.exists():
                cur = diary_md.read_text()
                if cur != diary_before:
                    entry_at = time.time()
                    diary_result = cur[len(diary_before):]
                    log(f"Phase C: diary.md changed "
                        f"(+{len(diary_result)} chars)")
                    break
        if boundary_at is not None and entry_at is not None:
            wait_s = round(entry_at - boundary_at, 1)
        else:
            wait_s = None
        # Ticks kept landing after the boundary?
        ticks_after = [t for t in tick_log
                       if boundary_at and t[0] >= boundary_at]
        results["C_diary_live"] = {
            "start_date": date0,
            "boundary_wall_offset_s": None,
            "boundary_tick": tick_at_boundary,
            "diary_changed": entry_at is not None,
            "seconds_boundary_to_diary_change": wait_s,
            "diary_tail": (diary_result or "")[-1500:],
            "ticks_after_boundary": ticks_after[-5:],
            "diary_errors": journal_rows(journal_db, ["diary_error"],
                                         limit=10),
        }
        log(f"Phase C: diary_changed={entry_at is not None} "
            f"wait_s={wait_s} errors="
            f"{json.dumps(results['C_diary_live']['diary_errors'])[:400]}")
        status, body = http_post(
            f"{base_url}/v1/control/daemon/pause", token2, {})
        set_paused(client, True)
        stop2 = stop_daemon()
        results["C_diary_live"]["final_stop"] = stop2
        log(f"Phase C final stop: rc={stop2['rc']} "
            f"in {stop2['seconds']}s")
        save()

        # ---------- Phase E: cancel attribution (opportunistic) ----------
        cancels = journal_rows(
            journal_db, ["job_cancelled", "daemon_error"], limit=20)
        bus = state_dir / "events.jsonl"
        bus_cancels = []
        if bus.exists():
            for line in bus.read_text().splitlines()[-2000:]:
                if "cancel" in line.lower():
                    bus_cancels.append(line[:500])
        results["E_cancel_attribution"] = {
            "journal_cancel_rows": cancels,
            "bus_cancel_lines": bus_cancels[-10:],
        }
        log(f"Phase E: journal cancel rows={len(cancels)} "
            f"bus cancel lines={len(bus_cancels)}")
        save()
    except Exception as exc:  # noqa: BLE001
        results["error"] = f"{type(exc).__name__}: {exc}"
        log(f"stop-diary: ERROR {type(exc).__name__}: {exc}")
        save()
        try:
            stop_daemon()
        except Exception:  # noqa: BLE001
            pass
        return 1
    log("stop-diary: done")
    save()
    return 0


if __name__ == "__main__":
    sys.exit(main())
