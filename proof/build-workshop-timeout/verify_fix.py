#!/usr/bin/env python3
"""Live proof for the build-workshop-timeout fix (AFTER).

Via the real scratch daemon route (POST /v1/actions/build), on the
same pristine 337-04-08 state the BEFORE probes used (probes 1-3:
clothier -> 120 s timeout; probe2 craftsdwarf control <15 s).

Route notes (verified live 2026-12-06): /v1/snapshot returns
RENDERED text sections — its top-level "tick" is the live
year_tick; the Buildings section text lists workshops as
"Clothiers bldg_43 (built) at (101,97,65)". /v1/status gives
tick/paused/population/drink; /v1/pause gives the live paused
flag; /v1/sites gives the verified workshop sites raw.

Prerequisites (done by the operator before running this): the
scratch DF is freshly loaded from the pristine save (start_scratch.py)
and the scratch daemon has been restarted so it runs the FIXED code.

Steps:
  0. Baseline: tick 109713, paused, citizens 32, drink 828, no Clothiers.
  1. build clothier at (100,96,65) (the M1 site) -> expect ok=True,
     ~13.7k ticks, ~3 min wall (BEFORE: 120 s timeout).
  2. build craftsdwarf at (109,88,65) (probe2 control site) -> expect
     ok=True fast (<60 s wall).
  3. Fail-fast: labor_toggle CLOTHESMAKER OFF on Bembul, then build
     clothier at [97,92,65] (third verified site) -> expect ok=False,
     error_kind=precondition, reason names CLOTHESMAKER, fast,
     nothing placed. Then re-enable CLOTHESMAKER.
Writes verify.jsonl + verify-summary.json next to this script.
Leaves the game paused.
"""

from __future__ import annotations

import json
import re
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASE = "http://127.0.0.1:8787"
TOKEN = Path("/tmp/bw-timeout-state/token").read_text().strip()
OUT = HERE / "verify.jsonl"
SUMMARY = HERE / "verify-summary.json"

CLOTHIER_SITE = [100, 96, 65]
CRAFT_SITE = [109, 88, 65]
FAIL_FAST_SITE = [97, 92, 65]
BEMBUL = "Bëmbul Ustuthvúsh"
WS_RE = re.compile(
    r"(\w+) bldg_(\d+) \((built|under construction)\) "
    r"at \((\d+),(\d+),(\d+)\)")


def log(obj: dict) -> None:
    obj["t_wall"] = time.time()
    with OUT.open("a") as f:
        f.write(json.dumps(obj, default=str) + "\n")
    print(json.dumps(obj, default=str)[:400], flush=True)


def req(method: str, path: str, body: dict | None = None,
        timeout: float = 120.0) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(
        BASE + path, data=data, method=method,
        headers={"Authorization": f"Bearer {TOKEN}",
                 "Content-Type": "application/json"})
    with urllib.request.urlopen(r, timeout=timeout) as resp:
        return json.loads(resp.read())


def snap_tick() -> int:
    return req("GET", "/v1/snapshot", timeout=120.0)["tick"]


def paused() -> bool:
    return req("GET", "/v1/pause", timeout=15.0)["paused"]


def status() -> dict:
    return req("GET", "/v1/status", timeout=60.0)


def workshops(subtype: str | None = None) -> list[dict]:
    snap = req("GET", "/v1/snapshot", timeout=120.0)
    text = (snap.get("sections") or {}).get("buildings") or ""
    out = []
    for m in WS_RE.finditer(text):
        if subtype is not None and m.group(1) != subtype:
            continue
        out.append({"subtype": m.group(1), "id": int(m.group(2)),
                    "state": m.group(3),
                    "center": [int(m.group(4)), int(m.group(5)),
                               int(m.group(6))]})
    return out


def main() -> int:
    if OUT.exists():
        OUT.unlink()
    health = req("GET", "/v1/health", timeout=15.0)
    log({"phase": "health", "health": health})
    assert health.get("df_reachable"), "scratch DF not reachable"

    t0 = snap_tick()
    st0 = status()
    p0 = paused()
    log({"phase": "baseline", "tick": t0, "status_tick": st0.get("tick"),
         "citizens": st0.get("population"), "drink": st0.get("drink"),
         "clothiers": workshops("Clothiers"), "paused": p0})
    assert t0 == 109713, f"not the pristine baseline tick: {t0}"
    assert st0.get("tick") == t0, "status tick disagrees with snapshot"
    assert not workshops("Clothiers"), "pristine has a clothier?!"
    assert p0, "game not paused"

    # 1. Clothier at the M1 site — the BEFORE case (120 s timeout).
    w0 = time.monotonic()
    r1 = req("POST", "/v1/actions/build",
             {"kind": "clothier", "pos": CLOTHIER_SITE}, timeout=600.0)
    w1 = time.monotonic() - w0
    t1 = snap_tick()
    log({"phase": "clothier", "ok": r1.get("ok"),
         "reason": r1.get("reason"), "error_kind": r1.get("error_kind"),
         "wall_s": round(w1, 1), "tick_before": t0, "tick_after": t1,
         "ticks_elapsed": (t1 - t0) if t1 is not None and t0 is not None
         else None,
         "detail": r1.get("detail"), "took_ms": r1.get("took_ms"),
         "clothiers": workshops("Clothiers")})

    # 2. Craftsdwarf control (probe2 site) — must stay fast.
    w0 = time.monotonic()
    r2 = req("POST", "/v1/actions/build",
             {"kind": "craftsdwarf", "pos": CRAFT_SITE}, timeout=120.0)
    w2 = time.monotonic() - w0
    t2 = snap_tick()
    log({"phase": "craftsdwarf", "ok": r2.get("ok"),
         "reason": r2.get("reason"), "error_kind": r2.get("error_kind"),
         "wall_s": round(w2, 1), "tick_before": t1, "tick_after": t2,
         "detail": r2.get("detail"),
         "craftsdwarfs": workshops("Craftsdwarfs")})

    # 3. Fail-fast: CLOTHESMAKER off on Bembul, then a clothier build.
    off = req("POST", "/v1/actions/labor",
              {"unit": BEMBUL, "labor": "CLOTHESMAKER", "on": False},
              timeout=60.0)
    log({"phase": "labor_off", "ok": off.get("ok"),
         "reason": off.get("reason"),
         "labors_after": (off.get("after") or {}).get("labors")})
    assert "CLOTHESMAKER" not in ((off.get("after") or {}).get("labors")
                                  or []), "toggle off did not stick"
    ws_before = {(w["subtype"], w["id"]) for w in workshops()}
    w0 = time.monotonic()
    r3 = req("POST", "/v1/actions/build",
             {"kind": "clothier", "pos": FAIL_FAST_SITE}, timeout=120.0)
    w3 = time.monotonic() - w0
    ws_after = {(w["subtype"], w["id"]) for w in workshops()}
    log({"phase": "fail_fast", "site": FAIL_FAST_SITE, "ok": r3.get("ok"),
         "reason": r3.get("reason"), "error_kind": r3.get("error_kind"),
         "wall_s": round(w3, 1), "workshops_before": sorted(ws_before),
         "workshops_after": sorted(ws_after)})
    on = req("POST", "/v1/actions/labor",
             {"unit": BEMBUL, "labor": "CLOTHESMAKER", "on": True},
             timeout=60.0)
    log({"phase": "labor_on", "ok": on.get("ok"),
         "reason": on.get("reason"),
         "labors_after": (on.get("after") or {}).get("labors")})
    assert "CLOTHESMAKER" in ((on.get("after") or {}).get("labors")
                              or []), "toggle on did not stick"

    p_end = paused()
    if not p_end:
        req("POST", "/v1/actions/pause", {"paused": True}, timeout=30.0)
        p_end = True
    t_end = snap_tick()
    summary = {
        "clothier_ok": r1.get("ok"),
        "clothier_wall_s": round(w1, 1),
        "clothier_ticks": (t1 - t0) if t1 is not None and t0 is not None
        else None,
        "clothier_reason": r1.get("reason"),
        "clothier_detail": r1.get("detail"),
        "craftsdwarf_ok": r2.get("ok"),
        "craftsdwarf_wall_s": round(w2, 1),
        "fail_fast_ok": r3.get("ok"),
        "fail_fast_error_kind": r3.get("error_kind"),
        "fail_fast_reason": r3.get("reason"),
        "fail_fast_wall_s": round(w3, 1),
        "fail_fast_nothing_placed": ws_before == ws_after,
        "final_tick": t_end,
        "final_paused": p_end,
    }
    SUMMARY.write_text(json.dumps(summary, indent=2) + "\n")
    print("SUMMARY " + json.dumps(summary), flush=True)
    ok = (r1.get("ok") is True and r2.get("ok") is True
          and r3.get("ok") is False
          and r3.get("error_kind") == "precondition"
          and "CLOTHESMAKER" in (r3.get("reason") or "")
          and ws_before == ws_after and p_end)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
