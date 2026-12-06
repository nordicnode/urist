#!/usr/bin/env python3
"""Before/after live proof for the affordance-own-labor-gate track.

Same pristine 337-04-08 scratch fort, own display :104 / RPC
5004 / daemon 8789 / state dir (never the live daemon 8766 or
live fort S2). Steps:

  0. health + paused guard.
  1. census from a FULL collect (direct RPC — /v1/state is the
     poller's lite state and carries no labors, so it cannot
     census; the affordance layer reads the full collect, the
     same state the snapshot route assembles from):
     CLOTHESMAKER + forge-labor holders.
  2. baseline snapshot (holders present): the build line must
     carry no own-labor clause.
  3. labor_toggle CLOTHESMAKER OFF on every holder (the gate
     case, live): the build line must name the gate up front.
  4. build_workshop clothier at a free site: must fail fast
     identically to before the change (ok=False, precondition,
     reason names CLOTHESMAKER, nothing placed).
  5. labor_toggle CLOTHESMAKER back ON (holder-present control):
     the build line must return to ready with no labor clause.
  6. before/after in-process on the SAME saved gate-case FULL
     state: the base (dc0aec9) affordances module's build line
     carries no labor signal; this branch's module reproduces
     the live daemon's gate line exactly.
  7. catalog pins re-measured (full < 43600, live < 37700).

Leaves the game paused and CLOTHESMAKER restored. Logs JSONL
to verify.jsonl, summary to verify-summary.json.

Usage (on Mikey's machine, from the worktree, scratch DF +
daemon already up, loop paused):
  /home/mikey/urist/.venv/bin/python \\
    proof/affordance-own-labor-gate/verify.py
"""

from __future__ import annotations

import importlib.util
import json
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKTREE = HERE.parent.parent
sys.path.insert(0, str(WORKTREE / "src"))

from dfagent_harness import observe  # noqa: E402
from dfagent_harness.observe import DFHackClient  # noqa: E402

BASE = "http://127.0.0.1:8789"
RPC_PORT = 5004
STATE_DIR = Path("/home/mikey/urist/scratch/affordance-own-labor-gate/state")
TOKEN = (STATE_DIR / "token").read_text().strip()
OUT = HERE / "verify.jsonl"
SUMMARY = HERE / "verify-summary.json"
SHRUB = (98, 93)
FORGE_LABORS = ("FORGE_WEAPON", "FORGE_ARMOR", "FORGE_FURNITURE",
                "METAL_CRAFT")
WS_RE = re.compile(
    r"(\w+) bldg_(\d+) \((built|under construction)\) "
    r"at \((\d+),(\d+),(\d+)\)")


def log(obj: dict) -> None:
    obj["t_wall"] = time.time()
    with OUT.open("a") as f:
        f.write(json.dumps(obj, default=str) + "\n")
    print(json.dumps(obj, default=str)[:500], flush=True)


def req(method: str, path: str, body: dict | None = None,
        timeout: float = 120.0) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(
        BASE + path, data=data, method=method,
        headers={"Authorization": f"Bearer {TOKEN}",
                 "Content-Type": "application/json"})
    with urllib.request.urlopen(r, timeout=timeout) as resp:
        return json.loads(resp.read())


def build_line(affordances_text: str) -> str:
    for line in affordances_text.splitlines():
        if line.startswith("  build:") or line.startswith(
                "  BLOCKED build:"):
            return line
    return ""


def wait_build_line(want_labor: bool, tries: int = 6
                    ) -> tuple[str, str]:
    """Snapshot until the build line matches the labor expectation
    (a fresh collect per snapshot; the game stays paused)."""
    last_text = ""
    last_line = ""
    for _ in range(tries):
        snap = req("GET", "/v1/snapshot", timeout=300.0)
        last_text = (snap.get("sections") or {}).get("affordances") or ""
        last_line = build_line(last_text)
        has = "CLOTHESMAKER" in last_line
        if has == want_labor:
            return last_text, last_line
        time.sleep(10)
    return last_text, last_line


def holders(state: dict, labors: tuple[str, ...]) -> list[dict]:
    out = []
    for c in (state.get("units") or {}).get("citizens") or []:
        if not isinstance(c, dict):
            continue
        if any(lab in (c.get("labors") or []) for lab in labors):
            out.append(c)
    return out


def main() -> int:
    if OUT.exists():
        OUT.unlink()
    health = req("GET", "/v1/health", timeout=15.0)
    log({"phase": "health", "health": health})
    assert health.get("df_reachable"), "scratch DF not reachable"
    assert req("GET", "/v1/pause", timeout=60.0)["paused"], \
        "game not paused"
    client = DFHackClient(port=RPC_PORT)
    client.run_lua("dfh_print('hi')")

    state = observe.collect(client, timeout=120.0)
    (HERE / "state-baseline.json").write_text(
        json.dumps(state, indent=2) + "\n")
    clothes = holders(state, ("CLOTHESMAKER",))
    forge = holders(state, FORGE_LABORS)
    log({"phase": "census",
         "clothesmaker": [(c.get("name"), c.get("id"),
                           c.get("mood")) for c in clothes],
         "forge": [(c.get("name"), c.get("id"), c.get("mood"),
                    [l for l in (c.get("labors") or [])
                     if l in FORGE_LABORS]) for c in forge],
         "stone": (state.get("stocks") or {}).get("stone_units"),
         "wood": (state.get("stocks") or {}).get("wood_units"),
         "citizens": len((state.get("units") or {}).get("citizens")
                         or []),
         "labors_present": any(
             isinstance(c.get("labors"), list)
             for c in (state.get("units") or {}).get("citizens")
             or [] if isinstance(c, dict))})
    assert clothes, "no CLOTHESMAKER holder on the pristine fort"

    base_text, base_line = wait_build_line(False)
    (HERE / "snapshot-baseline.txt").write_text(base_text + "\n")
    log({"phase": "baseline_build_line", "line": base_line})
    assert "CLOTHESMAKER" not in base_line, \
        "baseline already names the gate?!"
    assert "clothier" in base_line, "baseline has no clothier"

    for c in clothes:
        off = req("POST", "/v1/actions/labor",
                  {"unit": c.get("name"), "labor": "CLOTHESMAKER",
                   "on": False}, timeout=60.0)
        log({"phase": "labor_off", "unit": c.get("name"),
             "ok": off.get("ok"),
             "labors_after": (off.get("after") or {}).get("labors")})
        assert "CLOTHESMAKER" not in (
            (off.get("after") or {}).get("labors") or []), \
            "toggle off did not stick"

    gate_text, gate_line = wait_build_line(True)
    (HERE / "snapshot-gate.txt").write_text(gate_text + "\n")
    log({"phase": "gate_build_line", "line": gate_line})
    gate_state = observe.collect(client, timeout=120.0)
    (HERE / "state-gate.json").write_text(
        json.dumps(gate_state, indent=2) + "\n")

    # Free-site candidates for the build attempt (same filters
    # as the build-workshop-timeout verify: shrub tile + built
    # workshop footprints from the live snapshot).
    snap = req("GET", "/v1/snapshot", timeout=300.0)
    btext = (snap.get("sections") or {}).get("buildings") or ""
    built = []
    for m in WS_RE.finditer(btext):
        x, y = int(m.group(4)), int(m.group(5))
        built.append(((x, y), (x + 2, y + 2)))
    sites_d = req("GET", "/v1/sites?kind=workshop", timeout=120.0)
    sites = []
    for s in sites_d.get("sites") or []:
        pos = s.get("pos")
        if not pos or len(pos) != 3:
            continue
        x, y, _z = pos
        if SHRUB[0] >= x and SHRUB[0] <= x + 2 \
                and SHRUB[1] >= y and SHRUB[1] <= y + 2:
            continue
        if any(not (x + 2 < x0 or x > x1 or y + 2 < y0 or y > y1)
               for (x0, y0), (x1, y1) in built):
            continue
        sites.append(pos)
    log({"phase": "candidates", "sites": sites[:5],
         "n_sites": len(sites)})
    assert sites, "no candidate sites left"
    ws_before = {(m.group(1), int(m.group(2)))
                 for m in WS_RE.finditer(btext)}
    result = None
    for site in sites:
        w0 = time.monotonic()
        r = req("POST", "/v1/actions/build",
                {"kind": "clothier", "pos": site}, timeout=120.0)
        w = time.monotonic() - w0
        log({"phase": "attempt", "site": site, "ok": r.get("ok"),
             "reason": r.get("reason"),
             "error_kind": r.get("error_kind"),
             "wall_s": round(w, 1)})
        if (r.get("reason") or "").startswith("site not free"):
            continue
        result = (site, r, w)
        break
    assert result is not None, "every candidate site was refused"
    site, r, w = result
    snap2 = req("GET", "/v1/snapshot", timeout=300.0)
    ws_after = {(m.group(1), int(m.group(2)))
                for m in WS_RE.finditer(
                    (snap2.get("sections") or {}).get("buildings")
                    or "")}
    log({"phase": "fail_fast", "site": site, "ok": r.get("ok"),
         "reason": r.get("reason"),
         "error_kind": r.get("error_kind"),
         "wall_s": round(w, 1),
         "workshops_unchanged": ws_before == ws_after})

    for c in clothes:
        on = req("POST", "/v1/actions/labor",
                 {"unit": c.get("name"), "labor": "CLOTHESMAKER",
                  "on": True}, timeout=60.0)
        log({"phase": "labor_on", "unit": c.get("name"),
             "ok": on.get("ok"),
             "labors_after": (on.get("after") or {}).get("labors")})
        assert "CLOTHESMAKER" in (
            (on.get("after") or {}).get("labors") or []), \
            "toggle on did not stick"
    ctrl_text, ctrl_line = wait_build_line(False)
    (HERE / "snapshot-control.txt").write_text(ctrl_text + "\n")
    log({"phase": "control_build_line", "line": ctrl_line})

    # Before/after in-process on the SAME saved gate-case state.
    # The exact-match comparison uses sites=None: the daemon's
    # snapshot was assembled with its placement cache cold (no
    # workshop sites on hand — the live line's own "no verified
    # free site" note says so), while /v1/sites scores live on
    # demand. The derived-sites run stays as a secondary check
    # that only the site note differs, never the labor clause.
    sites_arg = {"workshop_sites": [list(p) for p in sites]}
    from dfagent_harness import affordances as aff_new
    new_items = aff_new.affordance_items(gate_state, sites=sites_arg)
    new_line = next(
        (f"  {it['family']}: {it['detail']}"
         if it["status"] == "available" and it.get("detail")
         else f"  BLOCKED {it['family']}: {it['blocker']}"
         + (f" — {it['unblock']}" if it.get("unblock") else "")
         for it in new_items if it["family"] == "build"),
        "")
    base_path = HERE / "affordances_base_dc0aec9.py"
    subprocess.run(
        ["git", "show",
         "dc0aec9:src/dfagent_harness/affordances.py"],
        cwd=str(WORKTREE), stdout=base_path.open("wb"),
        check=True)
    spec = importlib.util.spec_from_file_location(
        "dfagent_harness.affordances_base", str(base_path))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    mod.__package__ = "dfagent_harness"
    sys.modules["dfagent_harness.affordances_base"] = mod
    spec.loader.exec_module(mod)
    base_items = mod.affordance_items(gate_state, sites=sites_arg)
    base_build = next(
        (it for it in base_items if it["family"] == "build"), None)
    base_line_ip = ""
    if base_build is not None:
        if (base_build["status"] == "available"
                and base_build.get("detail")):
            base_line_ip = f"  build: {base_build['detail']}"
        elif base_build["status"] == "blocked":
            base_line_ip = (f"  BLOCKED build: "
                            f"{base_build['blocker']}"
                            + (f" — {base_build['unblock']}"
                               if base_build.get("unblock") else ""))
    new_items_none = aff_new.affordance_items(gate_state,
                                                 sites=None)
    new_line_none = next(
        (f"  {it['family']}: {it['detail']}"
         if it["status"] == "available" and it.get("detail")
         else f"  BLOCKED {it['family']}: {it['blocker']}"
         + (f" — {it['unblock']}" if it.get("unblock") else "")
         for it in new_items_none if it["family"] == "build"),
        "")
    base_items_none = mod.affordance_items(gate_state, sites=None)
    base_build_none = next(
        (it for it in base_items_none if it["family"] == "build"),
        None)
    base_line_none = ""
    if base_build_none is not None:
        if (base_build_none["status"] == "available"
                and base_build_none.get("detail")):
            base_line_none = (f"  build: "
                              f"{base_build_none['detail']}")
        elif base_build_none["status"] == "blocked":
            base_line_none = (f"  BLOCKED build: "
                              f"{base_build_none['blocker']}"
                              + (f" — {base_build_none['unblock']}"
                                 if base_build_none.get("unblock")
                                 else ""))
    log({"phase": "before_after_in_process",
         "live_gate_line": gate_line,
         "new_in_process_line": new_line,
         "base_in_process_line": base_line_ip,
         "new_in_process_line_sites_none": new_line_none,
         "base_in_process_line_sites_none": base_line_none})
    (HERE / "before-after.json").write_text(json.dumps({
        "live_gate_build_line": gate_line,
        "new_in_process_build_line": new_line,
        "base_in_process_build_line": base_line_ip,
        "new_in_process_build_line_sites_none": new_line_none,
        "base_in_process_build_line_sites_none": base_line_none,
        "live_matches_in_process": gate_line == new_line_none,
        "base_names_gate": "CLOTHESMAKER" in base_line_none,
    }, indent=2) + "\n")

    # Catalog pins re-measured (snapshot text is not catalog
    # text; both pins must stand exactly where d67d48c left them).
    from dfagent_harness.decision_llm import compact_catalog_text
    full, omitted_full = compact_catalog_text()
    live, omitted_live = compact_catalog_text(
        include_tasks=False, include_query_routes=False)
    log({"phase": "catalog_pins",
         "full_chars": len(full), "full_omitted": omitted_full,
         "live_chars": len(live), "live_omitted": omitted_live})

    p_end = req("GET", "/v1/pause", timeout=60.0)["paused"]
    if not p_end:
        req("POST", "/v1/actions/pause", {"paused": True},
            timeout=30.0)
        p_end = True
    summary = {
        "clothesmaker_holders":
            [c.get("name") for c in clothes],
        "forge_holders":
            [c.get("name") for c in forge],
        "baseline_build_line": base_line,
        "gate_build_line": gate_line,
        "control_build_line": ctrl_line,
        "fail_fast_site": site,
        "fail_fast_ok": r.get("ok"),
        "fail_fast_error_kind": r.get("error_kind"),
        "fail_fast_reason": r.get("reason"),
        "fail_fast_wall_s": round(w, 1),
        "fail_fast_nothing_placed": ws_before == ws_after,
        "live_matches_in_process": gate_line == new_line_none,
        "base_names_gate": "CLOTHESMAKER" in base_line_none,
        "catalog_full_chars": len(full),
        "catalog_live_chars": len(live),
        "final_paused": p_end,
    }
    SUMMARY.write_text(json.dumps(summary, indent=2) + "\n")
    print("SUMMARY " + json.dumps(summary), flush=True)
    ok = (
        "CLOTHESMAKER" not in base_line
        and "CLOTHESMAKER" in gate_line
        and "labor_toggle" in gate_line
        and r.get("ok") is False
        and r.get("error_kind") == "precondition"
        and "CLOTHESMAKER" in (r.get("reason") or "")
        and ws_before == ws_after
        and "CLOTHESMAKER" not in ctrl_line
        and "clothier" in ctrl_line
        and gate_line == new_line_none
        and "CLOTHESMAKER" not in base_line_none
        and len(full) < 43600
        and len(live) < 37700
        and p_end
    )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
