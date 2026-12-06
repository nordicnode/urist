#!/usr/bin/env python3
"""Fail-fast-only proof for the build-workshop-timeout fix (round 2).

Round 1 picked sites from /v1/sites that the site check refused
(shrub at 98,93 sits inside both (97,92,65) and (97,91,65) — the
placement cache's candidates are not guaranteed free, and the
action's named alternatives ping-pong between the two). This round
fetches the live /v1/sites list, filters out any rect containing
the shrub tile or overlapping the built workshops, and tries the
candidates in score order until one passes the site check — the
attempt that reaches the labor gate is the proof.

Steps (fort state: clothier #43 and craftsdwarf #44 built, Bembul
holds CLOTHESMAKER, game paused):
  1. labor_toggle CLOTHESMAKER OFF on Bembul.
  2. For each candidate site: build clothier -> stop at the first
     attempt that is NOT a site refusal. Expect ok=False,
     error_kind=precondition, reason names CLOTHESMAKER, fast,
     workshop set unchanged.
  3. labor_toggle CLOTHESMAKER back ON on Bembul.
Writes verify-failfast.jsonl + verify-failfast-summary.json.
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
OUT = HERE / "verify-failfast.jsonl"
SUMMARY = HERE / "verify-failfast-summary.json"

BEMBUL = "Bëmbul Ustuthvúsh"
SHRUB = (98, 93)
# Built footprints to avoid: clothier #43 (100-102,96-98),
# craftsdwarf #44 (109-111,88-90).
BUILT = [((100, 96), (102, 98)), ((109, 88), (111, 90))]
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


def workshops() -> set[tuple[str, int]]:
    snap = req("GET", "/v1/snapshot", timeout=180.0)
    text = (snap.get("sections") or {}).get("buildings") or ""
    return {(m.group(1), int(m.group(2)))
            for m in WS_RE.finditer(text)}


def candidates() -> list[list[int]]:
    d = req("GET", "/v1/sites", timeout=120.0)
    out = []
    for s in d.get("sites") or []:
        pos = s.get("pos")
        if not pos or len(pos) != 3:
            continue
        x, y, _z = pos
        if SHRUB[0] >= x and SHRUB[0] <= x + 2 \
                and SHRUB[1] >= y and SHRUB[1] <= y + 2:
            continue
        hit = False
        for (x0, y0), (x1, y1) in BUILT:
            if not (x + 2 < x0 or x > x1 or y + 2 < y0 or y > y1):
                hit = True
        if hit:
            continue
        out.append(pos)
    return out


def main() -> int:
    if OUT.exists():
        OUT.unlink()
    health = req("GET", "/v1/health", timeout=15.0)
    log({"phase": "health", "health": health})
    assert health.get("df_reachable"), "scratch DF not reachable"
    assert req("GET", "/v1/pause", timeout=15.0)["paused"], \
        "game not paused"

    off = req("POST", "/v1/actions/labor",
              {"unit": BEMBUL, "labor": "CLOTHESMAKER", "on": False},
              timeout=60.0)
    log({"phase": "labor_off", "ok": off.get("ok"),
         "reason": off.get("reason"),
         "labors_after": (off.get("after") or {}).get("labors")})
    assert "CLOTHESMAKER" not in ((off.get("after") or {}).get("labors")
                                  or []), "toggle off did not stick"

    sites = candidates()
    log({"phase": "candidates", "sites": sites})
    assert sites, "no candidate sites left"
    ws_before = workshops()
    result = None
    for site in sites:
        w0 = time.monotonic()
        r = req("POST", "/v1/actions/build",
                {"kind": "clothier", "pos": site}, timeout=120.0)
        w = time.monotonic() - w0
        log({"phase": "attempt", "site": site, "ok": r.get("ok"),
             "reason": r.get("reason"),
             "error_kind": r.get("error_kind"), "wall_s": round(w, 1)})
        if (r.get("reason") or "").startswith("site not free"):
            continue
        result = (site, r, w)
        break
    assert result is not None, "every candidate site was refused"
    site, r, w = result
    ws_after = workshops()
    log({"phase": "fail_fast", "site": site, "ok": r.get("ok"),
         "reason": r.get("reason"), "error_kind": r.get("error_kind"),
         "wall_s": round(w, 1), "workshops_before": sorted(ws_before),
         "workshops_after": sorted(ws_after)})

    on = req("POST", "/v1/actions/labor",
             {"unit": BEMBUL, "labor": "CLOTHESMAKER", "on": True},
             timeout=60.0)
    log({"phase": "labor_on", "ok": on.get("ok"),
         "reason": on.get("reason"),
         "labors_after": (on.get("after") or {}).get("labors")})
    assert "CLOTHESMAKER" in ((on.get("after") or {}).get("labors")
                              or []), "toggle on did not stick"

    p_end = req("GET", "/v1/pause", timeout=15.0)["paused"]
    if not p_end:
        req("POST", "/v1/actions/pause", {"paused": True}, timeout=30.0)
        p_end = True
    summary = {
        "fail_fast_site": site,
        "fail_fast_ok": r.get("ok"),
        "fail_fast_error_kind": r.get("error_kind"),
        "fail_fast_reason": r.get("reason"),
        "fail_fast_wall_s": round(w, 1),
        "fail_fast_nothing_placed": ws_before == ws_after,
        "final_paused": p_end,
    }
    SUMMARY.write_text(json.dumps(summary, indent=2) + "\n")
    print("SUMMARY " + json.dumps(summary), flush=True)
    ok = (r.get("ok") is False
          and r.get("error_kind") == "precondition"
          and "CLOTHESMAKER" in (r.get("reason") or "")
          and ws_before == ws_after and p_end)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
