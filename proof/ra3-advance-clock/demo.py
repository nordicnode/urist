#!/usr/bin/env python3
"""RA-3 live proof: DF death mid clock-advance ends the M1 driver
run cleanly (no crash, no phantom tick), on VM scratch only
(:128 / RPC 5027 / HTTP 8803, stack.json beside the scratch).

Legs:
1. Healthy --noop driver tick: clock advances, rc 0.
2. --noop driver with a 2000-tick window; scratch DF is
   SIGKILLed by PID (cwd-verified) after >=2 advance slices
   land, i.e. mid-advance. Expect: rc 1, run_end
   'game unreachable during clock advance: ...', no traceback,
   no snapshot/decision record after run_end.
3. Direct advance-clock POST with DF dead, daemon up: capture
   the real exception type/message (test fixture source).
4. Daemon stopped by PID (cmdline-verified); direct POST again:
   capture the real connection-level exception.

Never touches live S2. Run after start_scratch.py; teardown
afterwards via teardown_scratch.py.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

WORKTREE = Path(__file__).resolve().parent.parent.parent
MAIN = WORKTREE.parent.parent / "df-agent-harness"
SCRATCH = WORKTREE / "scratch" / "ra3-advance-clock"
STATE = SCRATCH / "state"
PY = MAIN / ".venv" / "bin" / "python"
STACK = json.loads((SCRATCH / "stack.json").read_text())

sys.path.insert(0, str(WORKTREE / "scripts"))
sys.path.insert(0, str(WORKTREE / "src"))


def driver_cmd(window: int, out: Path) -> list[str]:
    return [str(PY), str(WORKTREE / "scripts" / "m1_driver.py"),
            "--noop", "--window", str(window),
            "--max-ticks", "5",
            "--daemon-url", "http://127.0.0.1:8803",
            "--state-dir", str(STATE),
            "--out", str(out)]


def records(out: Path) -> list[dict]:
    if not out.exists():
        return []
    rows = []
    for line in out.read_text().splitlines():
        if line.strip():
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                pass
    return rows


def main() -> int:
    env = dict(os.environ)
    env["NO_PROXY"] = "localhost,127.0.0.1"
    env["no_proxy"] = "localhost,127.0.0.1"
    result: dict = {"stack": STACK}

    # Leg 1: healthy advance.
    out1 = SCRATCH / "leg1-healthy.jsonl"
    if out1.exists():
        out1.unlink()
    t0 = time.monotonic()
    p1 = subprocess.run(driver_cmd(150, out1), env=env,
                        capture_output=True, text=True, timeout=600)
    recs1 = records(out1)
    result["leg1"] = {
        "rc": p1.returncode,
        "wall_s": round(time.monotonic() - t0, 1),
        "stdout_tail": p1.stdout.strip().splitlines()[-3:],
        "traceback": "Traceback" in p1.stdout + p1.stderr,
        "clock_advance": [r for r in recs1
                          if r["kind"] == "clock_advance"],
        "run_end": [r for r in recs1 if r["kind"] == "run_end"],
    }
    print("leg1:", json.dumps(result["leg1"], default=str),
          flush=True)

    # Leg 2: kill scratch DF mid-advance.
    df_pid = STACK["pids"]["df"]
    cwd = Path(os.readlink(f"/proc/{df_pid}/cwd"))
    assert cwd == (SCRATCH / "df").resolve(), f"df cwd {cwd}"
    out2 = SCRATCH / "leg2-df-killed.jsonl"
    if out2.exists():
        out2.unlink()
    t0 = time.monotonic()
    proc = subprocess.Popen(driver_cmd(2000, out2), env=env,
                            stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True)
    slices = 0
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        slices = sum(1 for r in records(out2)
                     if r["kind"] == "clock_advance_slice")
        if slices >= 2:
            break
        if proc.poll() is not None:
            break
        time.sleep(0.2)
    print(f"leg2: {slices} slices landed; killing DF pid "
          f"{df_pid} (cwd {cwd})", flush=True)
    os.kill(df_pid, signal.SIGKILL)
    killed_at = time.monotonic()
    try:
        stdout2, _ = proc.communicate(timeout=300)
    except subprocess.TimeoutExpired:
        proc.kill()
        stdout2, _ = proc.communicate()
        result["leg2_timeout"] = True
    recs2 = records(out2)
    kinds2 = [r["kind"] for r in recs2]
    run_end_idx = (kinds2.index("run_end")
                   if "run_end" in kinds2 else None)
    result["leg2"] = {
        "rc": proc.returncode,
        "wall_s": round(time.monotonic() - t0, 1),
        "exit_after_kill_s": round(time.monotonic() - killed_at, 1),
        "slices_before_kill": slices,
        "stdout_tail": stdout2.strip().splitlines()[-5:],
        "traceback": "Traceback" in stdout2,
        "kinds": kinds2,
        "clock_advance_slices": [
            {k: r.get(k) for k in
             ("tick_before", "tick_after", "advanced")}
            for r in recs2 if r["kind"] == "clock_advance_slice"],
        "clock_advance_summary": [r for r in recs2
                                  if r["kind"] == "clock_advance"],
        "run_end": [r for r in recs2 if r["kind"] == "run_end"],
        "records_after_run_end": (
            kinds2[run_end_idx + 1:]
            if run_end_idx is not None else None),
    }
    print("leg2:", json.dumps(result["leg2"], default=str),
          flush=True)

    # Leg 3: direct POST, DF dead, daemon up.
    from m1_driver import DaemonClient
    client = DaemonClient("http://127.0.0.1:8803",
                          STATE / "token")
    try:
        res = client.post("/v1/control/advance-clock",
                          {"sleep_s": 0.25}, timeout=60)
        result["leg3"] = {"no_exception": res}
    except Exception as exc:  # noqa: BLE001 - capturing evidence
        result["leg3"] = {"type": type(exc).__name__,
                          "message": str(exc)[:500]}
    print("leg3:", json.dumps(result["leg3"], default=str),
          flush=True)

    # Leg 4: daemon down -> connection-level exception.
    daemon_pid = STACK["pids"]["daemon"]
    cmdline = Path(f"/proc/{daemon_pid}/cmdline").read_bytes()
    assert b"8803" in cmdline or str(STATE).encode() in cmdline, \
        cmdline
    os.kill(daemon_pid, signal.SIGTERM)
    for _ in range(60):
        if not Path(f"/proc/{daemon_pid}").exists():
            break
        time.sleep(0.5)
    result["leg4_daemon_gone"] = not Path(
        f"/proc/{daemon_pid}").exists()
    try:
        res = client.post("/v1/control/advance-clock",
                          {"sleep_s": 0.25}, timeout=15)
        result["leg4"] = {"no_exception": res}
    except Exception as exc:  # noqa: BLE001 - capturing evidence
        result["leg4"] = {"type": type(exc).__name__,
                          "message": str(exc)[:500],
                          "reason_type": type(
                              getattr(exc, "reason", None)).__name__,
                          "reason": str(
                              getattr(exc, "reason", ""))[:200]}
    print("leg4:", json.dumps(result["leg4"], default=str),
          flush=True)

    (SCRATCH / "demo-result.json").write_text(
        json.dumps(result, indent=2, default=str))
    ok = (
        result["leg1"]["rc"] == 0
        and result["leg1"]["clock_advance"]
        and result["leg2"]["rc"] == 1
        and not result["leg2"]["traceback"]
        and result["leg2"]["run_end"]
        and result["leg2"]["run_end"][0]["reason"].startswith(
            "game unreachable during clock advance:")
        and result["leg2"]["records_after_run_end"] == []
        and result["leg3"].get("type") == "RuntimeError"
        and result["leg4"].get("type") == "URLError")
    print("DEMO-OK" if ok else "DEMO-FAILED", flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
