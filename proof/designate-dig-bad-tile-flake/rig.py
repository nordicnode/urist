#!/usr/bin/env python3
"""Reproduction rig for the designate_dig bad-tile flake.

Context (workshop-construction-labors-map track, 2026-12-06,
scratch fort, pristine 337-04-08 state): `designate_dig`
intermittently reported a bad tile on boxes whose tiles were
verified WALL (3 occurrences in dig_stone.py runs; direct calls
always succeed, retry succeeds). No exact error text was captured
then, so this rig captures everything per call: tick, pause
state, per-tile shapes before the call, the exact result /
exception (kind, reason, detail incl. bad_tiles), and an
immediate re-probe of shapes + designations on failure.

Phases (direct RPC 5003 to this track's own scratch DF, no
daemon loop running, so nothing else unpauses the game):
  A  paused, pure designate_dig designate -> clear cycles on
     fresh verified-WALL 1x4 boxes (tight loop, high N).
     Every 10th iteration designates twice without clearing
     (already-designated box) before the clear.
  B  the original path: dig_to_completion on a frontier walk of
     reachable 1x4 columns at z=63 (the workshop track's shape:
     each box opened by its predecessor; its literal list assumed
     (95,93-96) pre-dug, which the pristine fort does not have).
  C  unpaused at call time: game unpaused for the designate call
     itself, then re-paused (tests designate_dig's "game is left
     paused throughout" assumption).
  D  mechanism proof: designate a box, let miners dig part of it,
     then call designate_dig / dig_to_completion on the same
     partially-dug box. check_dig_box does NOT gate on tile shape
     for mode "dig" (hazards / reachability only), so a partially-
     dug box passes the check and act_dig.lua's validation is the
     first shape gate that fires — the flake's reported error,
     reproduced deterministically by widening the race window.
  E  after-fix validation: the same raced-box setup as D, but
     calling the FIXED dig_to_completion (1s polls to catch the
     partial state). A partial box must succeed via the narrow
     retry; a fully-dug box must return ok "already dug".

Every attempt is one JSON object in rig.jsonl. A summary is
printed and written to rig-summary.json.

Usage (on Mikey's machine, from the worktree):
  /home/mikey/urist/.venv/bin/python \
    proof/designate-dig-bad-tile-flake/rig.py [--phase A|B|C|all] \
    [--iters N] [--boxes N]
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKTREE = HERE.parent.parent
sys.path.insert(0, str(WORKTREE / "src"))

from dfagent_harness import actions  # noqa: E402
from dfagent_harness import dialogs  # noqa: E402
from dfagent_harness.observe import DFHackClient, collect  # noqa: E402

RPC_PORT = 5003
LOG = HERE / "rig.jsonl"
SUMMARY = HERE / "rig-summary.json"
PRELUDE = open(WORKTREE / "src/dfagent_harness/lua/json.lua").read()

# Scan region at z=63 for WALL boxes (pristine fort: z=65/64 are
# soil, z=63 is stone; the stairwell column is near (92,94)).
SCAN = (85, 85, 63, 140, 115, 63)
Z = 63

# Frontier-walk boxes for phase B: 1x4 columns at z=63, each
# reachable once its predecessor is dug, starting from the dug
# pocket (91,93-96) + singles (92,93), (94,93), (92,96), (94,96)
# the first B run already dug. (The workshop track's literal list
# assumed (95,93-96) already open — it had dug ~68 tiles by then,
# not just these scripts' boxes — so on the pristine fort its
# (96,93-96) box refuses as unreachable; the walk below is the
# same shape with a chain that actually advances. x=94 is skipped:
# its (94,93)/(94,96) are already dug, so it is partially dug.)
FRONTIER_BOXES = [
    (93, 93, 63, 93, 96, 63),
    (95, 93, 63, 95, 96, 63),
    (96, 93, 63, 96, 96, 63),
    (97, 93, 63, 97, 96, 63),
    (98, 93, 63, 98, 96, 63),
    (99, 93, 63, 99, 96, 63),
    (100, 93, 63, 100, 96, 63),
    (101, 93, 63, 101, 96, 63),
    (102, 93, 63, 102, 96, 63),
    (103, 93, 63, 103, 96, 63),
    (104, 93, 63, 104, 96, 63),
    (99, 97, 63, 99, 100, 63),
    (100, 97, 63, 100, 100, 63),
    (101, 97, 63, 101, 100, 63),
    (102, 97, 63, 102, 100, 63),
]


def connect() -> DFHackClient:
    client = DFHackClient(port=RPC_PORT, timeout=60.0)
    for attempt in range(6):
        try:
            client.run_lua("dfh_print('hi')")
            return client
        except Exception as exc:
            print(f"RPC attempt {attempt + 1} failed: {exc}",
                  flush=True)
            try:
                client.close()
            except Exception:
                pass
            client = DFHackClient(port=RPC_PORT, timeout=60.0)
            time.sleep(10)
    raise SystemExit("RPC never answered")


def tick(client) -> int | None:
    """Live tick counter (cur_year_tick, cf. observe.measure_fps)
    via one cheap Lua read."""
    try:
        return int(client.run_lua("print(df.global.cur_year_tick)",
                                   timeout=30.0).strip())
    except Exception as exc:
        print(f"tick read failed: {exc}", flush=True)
        return None


def shapes(client, box):
    """Per-tile shape list [(x, y, shape)] for a box (dig_more.py)."""
    x0, y0, z0, x1, y1, z1 = box
    lua = PRELUDE + """
local ok, err = pcall(function()
  local arr = dfh_arr()
  for x = """ + str(x0) + """, """ + str(x1) + """ do
    for y = """ + str(y0) + """, """ + str(y1) + """ do
      local b = dfhack.maps.getTileBlock(math.floor(x/16)*16, math.floor(y/16)*16, """ + str(z0) + """)
      local shape = 'nil-block'
      if b ~= nil then
        local tt = b.tiletype[x % 16][y % 16]
        shape = tostring(df.tiletype_shape[df.tiletype.attrs[tt].shape])
      end
      arr[#arr+1] = {x=x, y=y, shape=shape}
    end
  end
  result = {ok=true, tiles=arr}
end)
if not ok then result = {ok=false, error=tostring(err)} end
dfh_print(result)
"""
    out = client.run_lua_json(lua, timeout=120.0)
    if not out.get("ok", False):
        raise RuntimeError(f"shapes probe failed: {out.get('error')}")
    return [(t["x"], t["y"], t["shape"]) for t in out.get("tiles", [])]


def probe_dig(client, box):
    params = {"x0": box[0], "y0": box[1], "z0": box[2],
              "x1": box[3], "y1": box[4], "z1": box[5]}
    return actions._run_helper(client, "probe_dig.lua", params,
                               timeout=30.0)


def log_record(rec: dict) -> None:
    with open(LOG, "a") as fh:
        fh.write(json.dumps(rec) + "\n")


def scan_wall_boxes(client):
    """All 1x4 vertical WALL boxes in SCAN, as (x, y0, x, y0+3)."""
    got = shapes(client, SCAN)
    wall = {(x, y) for x, y, s in got if s == "WALL"}
    boxes = []
    for (x, y) in sorted(wall):
        if all((x, y + d) in wall for d in range(4)):
            boxes.append((x, y, Z, x, y + 3, Z))
    return boxes


def designate_capture(client, box, mode="dig"):
    """One designate_dig call with full capture. Returns a record
    dict; never raises for an action failure (transport errors in
    the probes still raise)."""
    rec: dict = {"box": list(box), "mode": mode,
                 "tick_before": tick(client),
                 "paused_before": actions.get_paused(client)}
    try:
        got = shapes(client, box)
    except Exception as exc:
        rec["shapes_before_error"] = str(exc)[:300]
        got = []
    rec["shapes_before"] = [[x, y, s] for x, y, s in got]
    rec["all_wall_before"] = bool(got) and all(
        s == "WALL" for _, _, s in got)
    try:
        res = actions.designate_dig(client, box, mode=mode)
        rec["outcome"] = "ok" if res.ok else "result-false"
        rec["reason"] = res.reason
        rec["error_kind"] = res.error_kind
        rec["detail"] = res.detail
    except actions._Fail as exc:  # noqa: SLF001 -- harness failure type
        rec["outcome"] = "fail-raised"
        rec["reason"] = exc.reason
        rec["error_kind"] = exc.kind
        rec["detail"] = None
    except Exception as exc:
        rec["outcome"] = "exception"
        rec["reason"] = f"{type(exc).__name__}: {exc}"[:500]
        rec["error_kind"] = None
        rec["detail"] = None
    rec["tick_after"] = tick(client)
    rec["paused_after"] = actions.get_paused(client)
    if rec["outcome"] != "ok":
        # Immediate re-probe on failure: did the tile really
        # change, or did the act's read disagree with ours?
        try:
            after = shapes(client, box)
            rec["shapes_after_fail"] = [[x, y, s]
                                        for x, y, s in after]
        except Exception as exc:
            rec["shapes_after_fail_error"] = str(exc)[:300]
        try:
            rec["probe_dig_after_fail"] = probe_dig(client, box)
        except Exception as exc:
            rec["probe_dig_after_fail_error"] = str(exc)[:300]
    return rec


def clear_box(client, box) -> dict:
    return designate_capture(client, box, mode="clear")


def phase_a(client, boxes, iters: int):
    """Paused designate -> clear cycles on rotating fresh boxes."""
    fails = 0
    used = 0
    for i in range(iters):
        box = boxes[(used) % len(boxes)]
        used += 1
        actions.set_paused(client, True)
        rec = designate_capture(client, box, mode="dig")
        rec["phase"] = "A"
        rec["iter"] = i
        if rec["outcome"] != "ok":
            fails += 1
            print(f"A#{i} box {box} FAIL {rec['outcome']} "
                  f"{rec['error_kind']}: {rec['reason'][:200]}",
                  flush=True)
        else:
            # Every 10th: designate again without clearing first.
            if i % 10 == 9:
                rec2 = designate_capture(client, box, mode="dig")
                rec2["phase"] = "A-double"
                rec2["iter"] = i
                log_record(rec2)
                if rec2["outcome"] != "ok":
                    fails += 1
                    print(f"A-double#{i} box {box} FAIL "
                          f"{rec2['outcome']} {rec2['error_kind']}: "
                          f"{rec2['reason'][:200]}", flush=True)
        log_record(rec)
        clr = clear_box(client, box)
        clr["phase"] = "A-clear"
        clr["iter"] = i
        log_record(clr)
        if clr["outcome"] != "ok":
            print(f"A-clear#{i} box {box} FAIL {clr['outcome']}: "
                  f"{clr['reason'][:200]}", flush=True)
        if (i + 1) % 20 == 0:
            print(f"A: {i + 1}/{iters} done, fails={fails}",
                  flush=True)
    return {"phase": "A", "attempts": iters, "fails": fails}


def phase_b(client, boxes, count: int):
    """The original path: dig_to_completion on fresh boxes."""
    fails = 0
    for i in range(count):
        box = boxes[i % len(boxes)]
        actions.set_paused(client, True)
        rec: dict = {"phase": "B", "iter": i, "box": list(box),
                     "tick_before": tick(client),
                     "paused_before": actions.get_paused(client)}
        try:
            got = shapes(client, box)
            rec["shapes_before"] = [[x, y, s] for x, y, s in got]
            rec["all_wall_before"] = bool(got) and all(
                s == "WALL" for _, _, s in got)
        except Exception as exc:
            rec["shapes_before_error"] = str(exc)[:300]
        t0 = time.monotonic()
        try:
            res = actions.dig_to_completion(
                client, box, mode="dig", complete_timeout=300.0,
                surface_z=65)
            rec["outcome"] = "ok" if res.ok else "result-false"
            rec["reason"] = res.reason
            rec["error_kind"] = res.error_kind
            rec["detail"] = res.detail
        except actions._Fail as exc:  # noqa: SLF001
            rec["outcome"] = "fail-raised"
            rec["reason"] = exc.reason
            rec["error_kind"] = exc.kind
            rec["detail"] = None
        except Exception as exc:
            rec["outcome"] = "exception"
            rec["reason"] = f"{type(exc).__name__}: {exc}"[:500]
            rec["error_kind"] = None
            rec["detail"] = None
        rec["wall_s"] = round(time.monotonic() - t0, 1)
        rec["tick_after"] = tick(client)
        rec["paused_after"] = actions.get_paused(client)
        if rec["outcome"] != "ok":
            fails += 1
            print(f"B#{i} box {box} FAIL {rec['outcome']} "
                  f"{rec['error_kind']}: {rec['reason'][:200]}",
                  flush=True)
            try:
                after = shapes(client, box)
                rec["shapes_after_fail"] = [[x, y, s]
                                            for x, y, s in after]
            except Exception as exc:
                rec["shapes_after_fail_error"] = str(exc)[:300]
        else:
            print(f"B#{i} box {box} ok wall={rec['wall_s']}s",
                  flush=True)
        log_record(rec)
        actions.set_paused(client, True)
    return {"phase": "B", "attempts": count, "fails": fails}


def phase_c(client, boxes, iters: int):
    """Unpaused at call time: unpause, designate, re-pause, clear."""
    fails = 0
    for i in range(iters):
        box = boxes[i % len(boxes)]
        actions.set_paused(client, False)
        rec = designate_capture(client, box, mode="dig")
        rec["phase"] = "C"
        rec["iter"] = i
        if rec["outcome"] != "ok":
            fails += 1
            print(f"C#{i} box {box} FAIL {rec['outcome']} "
                  f"{rec['error_kind']}: {rec['reason'][:200]}",
                  flush=True)
        log_record(rec)
        actions.set_paused(client, True)
        clr = clear_box(client, box)
        clr["phase"] = "C-clear"
        clr["iter"] = i
        log_record(clr)
        if (i + 1) % 10 == 0:
            print(f"C: {i + 1}/{iters} done, fails={fails}",
                  flush=True)
    return {"phase": "C", "attempts": iters, "fails": fails}


def phase_d(client):
    """Mechanism proof: designate a box, let miners dig part of it,
    then call designate_dig / dig_to_completion on the same
    partially-dug box. The box is the next frontier column after
    phase B ((105,93,63)-(105,96,63), reachable once B dug x=104).

    check_dig_box does NOT gate on tile shape for mode "dig"
    (digging.py: it checks hazards / reachability only), so a
    partially-dug box passes the check and the first shape gate
    that fires is act_dig.lua's validation — the flake's reported
    error, reproduced here deterministically by widening the race
    window (verify WALL, let a miner change a tile, designate).
    """
    box = (105, 93, 63, 105, 96, 63)
    out: dict = {"phase": "D", "box": list(box)}
    actions.set_paused(client, True)
    got = shapes(client, box)
    out["shapes_initial"] = [[x, y, s] for x, y, s in got]
    out["all_wall_initial"] = all(s == "WALL" for _, _, s in got)
    print(f"D: initial shapes: {out['shapes_initial']}", flush=True)
    if not out["all_wall_initial"]:
        out["aborted"] = "box not all WALL at start"
        log_record(out)
        return out
    des = designate_capture(client, box, mode="dig")
    des["phase"] = "D-designate"
    log_record(des)
    out["designate_ok"] = des["outcome"] == "ok"
    if not out["designate_ok"]:
        out["aborted"] = "initial designate failed"
        log_record(out)
        return out
    # Let miners dig part of the box.
    actions.set_paused(client, False)
    partial = None
    polls = []
    for _ in range(30):
        time.sleep(5)
        cur = shapes(client, box)
        walls = sum(1 for _, _, s in cur if s == "WALL")
        floors = sum(1 for _, _, s in cur if s == "FLOOR")
        polls.append({"tick": tick(client), "wall": walls,
                      "floor": floors})
        if 0 < floors < 4:
            partial = cur
            break
        if floors == 4:
            partial = cur
            break
    out["dig_polls"] = polls
    actions.set_paused(client, True)
    if partial is None:
        out["aborted"] = "no tile dug in 150s unpaused"
        log_record(out)
        return out
    out["shapes_partial"] = [[x, y, s] for x, y, s in partial]
    print(f"D: partial shapes: {out['shapes_partial']}", flush=True)
    # 1. designate_dig on the partially-dug box: expect the
    # act_dig precondition refusal naming the FLOOR tile(s).
    rec = designate_capture(client, box, mode="dig")
    rec["phase"] = "D-redesignate"
    log_record(rec)
    out["redesignate"] = {"outcome": rec["outcome"],
                          "error_kind": rec["error_kind"],
                          "reason": rec["reason"]}
    print(f"D redesignate: {rec['outcome']} {rec['error_kind']}: "
          f"{rec['reason'][:200]}", flush=True)
    # 2. dig_to_completion on the same box: where does it refuse?
    # (check_dig_box has no shape gate; the dedupe branch may
    # fire if Dig jobs still cover the undug tiles.)
    jobs = actions._run_helper(  # noqa: SLF001
        client, "probe_jobs_at.lua",
        {"tiles": [[x, y, 63] for x in range(105, 106)
                   for y in range(93, 97)],
         "types": ["Dig"]}, timeout=30.0)
    out["jobs_at_box_before_dtc"] = jobs.get("jobs")
    rec2: dict = {"phase": "D-dig-to-completion", "box": list(box),
                  "tick_before": tick(client),
                  "paused_before": actions.get_paused(client)}
    t0 = time.monotonic()
    try:
        res = actions.dig_to_completion(
            client, box, mode="dig", complete_timeout=300.0,
            surface_z=65)
        rec2["outcome"] = "ok" if res.ok else "result-false"
        rec2["reason"] = res.reason
        rec2["error_kind"] = res.error_kind
        rec2["detail"] = res.detail
    except actions._Fail as exc:  # noqa: SLF001
        rec2["outcome"] = "fail-raised"
        rec2["reason"] = exc.reason
        rec2["error_kind"] = exc.kind
        rec2["detail"] = None
    except Exception as exc:
        rec2["outcome"] = "exception"
        rec2["reason"] = f"{type(exc).__name__}: {exc}"[:500]
        rec2["error_kind"] = None
        rec2["detail"] = None
    rec2["wall_s"] = round(time.monotonic() - t0, 1)
    rec2["tick_after"] = tick(client)
    rec2["paused_after"] = actions.get_paused(client)
    log_record(rec2)
    out["dig_to_completion"] = {
        "outcome": rec2["outcome"], "error_kind": rec2["error_kind"],
        "reason": rec2["reason"]}
    print(f"D dig_to_completion: {rec2['outcome']} "
          f"{rec2['error_kind']}: {rec2['reason'][:200]}", flush=True)
    actions.set_paused(client, True)
    log_record(out)
    return out


def phase_e(client):
    """After-fix validation (requires the fixed code): for up to 6
    fresh frontier boxes, designate, let miners dig part/all of
    the box, then call the FIXED dig_to_completion. The path
    alternates per box: "retry" clears the designations after the
    partial dig (no live job left, so dig_to_completion must go
    through the designate refusal + narrow retry); "dedupe"
    leaves them (a live job covers the box, so dig_to_completion
    must dedupe onto it — the path v1/v2 never exercised, which
    is why the verify timeout on pre-dug tiles survived both:
    the rig's own designate job intercepted the call, job 14310).
    A partial box must succeed on either path; a fully-dug box
    must return ok "already dug". Uses 1s polls to catch the
    partial state (the miners clear a 4-tile box in <5s). The
    poll loop watches for a frozen tick (the game re-paused mid
    loop in the v2 run, cases x=110/111 — a CITIZEN_TANTRUM
    announcement textviewer, "Edëm Lolumasmel, Woodcutter is
    throwing a tantrum!", tick 222108, followed by the outpost
    liaison's topicmeeting screen; the rig has no daemon, so on
    a frozen tick it runs the harness's own dialogs.advance()
    itself — the same capture-then-dismiss / dipscript-jump
    routes the daemon uses — records the audit in the case,
    then unpauses and keeps polling) and retries a bounded
    number of times instead of burning 60 blind polls."""
    out: dict = {"phase": "E", "cases": []}
    # v4 validation (2026-12-06): x=110-115 were dug by the E6
    # run (6/6 ok, but the retry-path cases deduped onto the
    # "cleared" jobs — a paused game never cancels them — so the
    # narrow retry still never ran live; the retry branch now
    # lets the game run until the jobs clear). The frontier
    # continues at x=116.
    for i, x in enumerate((116, 117, 118, 119, 120, 121)):
        path = "retry" if i % 2 == 0 else "dedupe"
        box = (x, 93, 63, x, 96, 63)
        actions.set_paused(client, True)
        case: dict = {"box": list(box), "path": path}
        got = shapes(client, box)
        case["shapes_initial"] = [[a, b, s] for a, b, s in got]
        if not all(s == "WALL" for _, _, s in got):
            case["aborted"] = "box not all WALL at start"
            out["cases"].append(case)
            log_record({**case, "phase": "E"})
            continue
        des = designate_capture(client, box, mode="dig")
        des["phase"] = "E-designate"
        log_record(des)
        if des["outcome"] != "ok":
            case["aborted"] = "initial designate failed"
            out["cases"].append(case)
            log_record({**case, "phase": "E"})
            continue
        actions.set_paused(client, False)
        partial = None
        polls = []
        last_tick = None
        frozen = 0
        unpause_retries = 0
        for _ in range(60):
            time.sleep(1)
            cur = shapes(client, box)
            walls = sum(1 for _, _, s in cur if s == "WALL")
            floors = sum(1 for _, _, s in cur if s == "FLOOR")
            t = tick(client)
            polls.append({"tick": t, "wall": walls,
                          "floor": floors})
            if t is not None and t == last_tick:
                frozen += 1
                if frozen >= 5 and unpause_retries < 5:
                    unpause_retries += 1
                    frozen = 0
                    # The clock is stuck on a modal: run the
                    # harness's own dialog advance (capture-then-
                    # dismiss for textviewers, the dipscript jump
                    # for a liaison topicmeeting — the same routes
                    # the daemon uses; no depot/leader on this
                    # scratch fort, so a meeting is auto-resolved,
                    # never surfaced). advance() never unpauses
                    # (VG-36c), so unpause after it and keep
                    # polling; a resolved meeting's bye textviewer
                    # appears next tick and is cleared by the next
                    # intervention. The audit is recorded in the
                    # case — no dialog text is silently discarded.
                    print(f"E box {box}: tick frozen at {t}, "
                          f"running dialogs.advance "
                          f"(try {unpause_retries})", flush=True)
                    try:
                        # prev_tick=None: no baseline. advance()
                        # compares against the ABSOLUTE tick
                        # (clock.absolute_tick_from_status), while
                        # the rig's tick() reads cur_year_tick —
                        # passing the rig's tick as prev_tick makes
                        # every comparison read "advancing" (the
                        # absolute tick is always far larger) and
                        # advance() no-ops. With no baseline a modal
                        # focus is assumed blocked, which is exactly
                        # what the frozen-tick evidence already
                        # established; a non-modal focus still
                        # returns "clock advancing" correctly.
                        audit = dialogs.advance(client)
                        case.setdefault("dialogs", []).append(audit)
                        print(f"E box {box}: advance: "
                              f"{audit.get('reason')}", flush=True)
                    except Exception as exc:  # noqa: BLE001
                        print(f"E box {box}: advance failed: "
                              f"{exc}", flush=True)
                    try:
                        actions.set_paused(client, False)
                    except Exception as exc:  # noqa: BLE001
                        print(f"E box {box}: re-unpause failed: "
                              f"{exc}", flush=True)
            elif t is not None:
                last_tick = t
                frozen = 0
            if floors > 0:
                partial = cur
                break
        case["dig_polls"] = polls
        case["unpause_retries"] = unpause_retries
        actions.set_paused(client, True)
        if partial is None:
            ticks = [p["tick"] for p in polls if p["tick"] is not None]
            if ticks and len(set(ticks)) == 1:
                case["aborted"] = ("tick frozen — game re-paused "
                                   "during the poll loop (possible "
                                   "announcement popup); no tile dug")
            else:
                case["aborted"] = "no tile dug in 60s unpaused"
            out["cases"].append(case)
            log_record({**case, "phase": "E"})
            continue
        case["shapes_before_dtc"] = [[a, b, s]
                                     for a, b, s in partial]
        print(f"E box {box} [{path}] shapes before dtc: "
              f"{case['shapes_before_dtc']}", flush=True)
        if path == "retry":
            # Clear the rig's designations (and their jobs) so
            # dig_to_completion finds no live job and must take
            # the designate path. Clearing while a miner is
            # mid-dig cancels its job; the dug tiles stay dug.
            clr = designate_capture(client, box, mode="clear")
            clr["phase"] = "E-clear"
            log_record(clr)
            case["clear"] = {"outcome": clr["outcome"],
                             "reason": clr["reason"]}
            jobs = actions._run_helper(  # noqa: SLF001
                client, "probe_jobs_at.lua",
                {"tiles": [[x, y, 63] for y in range(93, 97)],
                 "types": ["Dig"]}, timeout=30.0)
            case["jobs_after_clear"] = jobs.get("jobs")
            print(f"E box {box} [{path}] clear: {clr['outcome']}, "
                  f"jobs left: {jobs.get('jobs')}", flush=True)
            # A paused game never processes the cancellation: the
            # E6 retry cases deduped onto the "cleared" jobs
            # (their dtc found the stale jobs and waited on them,
            # so the narrow retry never ran live). Let the game run
            # briefly so it cancels the designation-less jobs, and
            # poll until none remain at the box — then
            # dig_to_completion must take the designate path. Stop
            # early if the box finishes digging meanwhile (then
            # the call returns already-dug, still a valid
            # outcome). Bounded at 10s; if jobs never clear, the
            # case proceeds and the dtc result says which path it
            # actually took.
            actions.set_paused(client, False)
            jobs_now = jobs.get("jobs")
            cleared_jobs = None
            for _ in range(10):
                time.sleep(1)
                jobs_now = actions._run_helper(  # noqa: SLF001
                    client, "probe_jobs_at.lua",
                    {"tiles": [[x, y, 63] for y in range(93, 97)],
                     "types": ["Dig"]}, timeout=30.0).get("jobs")
                if not jobs_now:
                    cleared_jobs = True
                    break
                cur2 = shapes(client, box)
                if all(s != "WALL" for _, _, s in cur2):
                    cleared_jobs = False
                    break
            actions.set_paused(client, True)
            case["jobs_cleared_after_unpause"] = cleared_jobs
            case["jobs_after_unpause"] = jobs_now
            after = shapes(client, box)
            case["shapes_after_unpause"] = [[a, b, s]
                                            for a, b, s in after]
            print(f"E box {box} [{path}] after unpause poll: "
                  f"jobs cleared={cleared_jobs}, "
                  f"shapes={case['shapes_after_unpause']}", flush=True)
        rec: dict = {"phase": "E-dig-to-completion",
                     "box": list(box),
                     "tick_before": tick(client),
                     "paused_before": actions.get_paused(client)}
        t0 = time.monotonic()
        try:
            res = actions.dig_to_completion(
                client, box, mode="dig", complete_timeout=300.0,
                surface_z=65)
            rec["outcome"] = "ok" if res.ok else "result-false"
            rec["reason"] = res.reason
            rec["error_kind"] = res.error_kind
            rec["detail"] = res.detail
        except actions._Fail as exc:  # noqa: SLF001
            rec["outcome"] = "fail-raised"
            rec["reason"] = exc.reason
            rec["error_kind"] = exc.kind
            rec["detail"] = None
        except Exception as exc:
            rec["outcome"] = "exception"
            rec["reason"] = f"{type(exc).__name__}: {exc}"[:500]
            rec["error_kind"] = None
            rec["detail"] = None
        rec["wall_s"] = round(time.monotonic() - t0, 1)
        rec["tick_after"] = tick(client)
        rec["paused_after"] = actions.get_paused(client)
        log_record(rec)
        case["dig_to_completion"] = {
            "outcome": rec["outcome"],
            "error_kind": rec["error_kind"],
            "reason": rec["reason"],
            "detail": rec.get("detail")}
        print(f"E box {box} [{path}] dtc: {rec['outcome']} "
              f"{rec['error_kind']}: {rec['reason'][:200]}", flush=True)
        # If the narrowed dig completed, the box is now fully dug:
        # a second call must return ok "already dug" (the at-entry
        # R2 path) instead of refusing the box.
        if rec["outcome"] == "ok":
            rec2: dict = {"phase": "E-redesignate-after-complete",
                          "box": list(box),
                          "tick_before": tick(client),
                          "paused_before": actions.get_paused(client)}
            t0 = time.monotonic()
            try:
                res2 = actions.dig_to_completion(
                    client, box, mode="dig", complete_timeout=300.0,
                    surface_z=65)
                rec2["outcome"] = "ok" if res2.ok else "result-false"
                rec2["reason"] = res2.reason
                rec2["error_kind"] = res2.error_kind
                rec2["detail"] = res2.detail
            except actions._Fail as exc:  # noqa: SLF001
                rec2["outcome"] = "fail-raised"
                rec2["reason"] = exc.reason
                rec2["error_kind"] = exc.kind
                rec2["detail"] = None
            except Exception as exc:
                rec2["outcome"] = "exception"
                rec2["reason"] = f"{type(exc).__name__}: {exc}"[:500]
                rec2["error_kind"] = None
                rec2["detail"] = None
            rec2["wall_s"] = round(time.monotonic() - t0, 1)
            rec2["tick_after"] = tick(client)
            rec2["paused_after"] = actions.get_paused(client)
            log_record(rec2)
            case["redesignate_after_complete"] = {
                "outcome": rec2["outcome"],
                "error_kind": rec2["error_kind"],
                "reason": rec2["reason"],
                "detail": rec2.get("detail")}
            print(f"E box {box} re-dtc: {rec2['outcome']} "
                  f"{rec2['error_kind']}: "
                  f"{rec2['reason'][:200]}", flush=True)
        out["cases"].append(case)
        log_record({**case, "phase": "E"})
        actions.set_paused(client, True)
    log_record(out)
    return out


def phase_f(client):
    """Live proof of the narrow retry itself (the one path phase E
    cannot reach through dig_to_completion: any live job on the
    box makes dtc dedupe, and the jobs only vanish once the box
    is fully dug — so the designate path with a partial box is
    nearly unreachable through dtc, in the rig and in production;
    the realistic trigger is a G3 cancel followed by a
    re-proposal, which is not arrangeable deterministically).
    Instead the rig drives the helper directly against the real
    game: designate a fresh box, let miners dig part of it, then
    call designate_dig (it must refuse — the D-phase proof) and
    feed that refusal to _designate_with_race_retry with the
    captured before-shapes. The helper must narrow to the WALL
    tiles, designate them (verified by probe_dig), and a Dig job
    must appear at a narrowed tile once unpaused. Two boxes.
    No game surgery: no jobs are removed, suspended, or faked.
    """
    out: dict = {"phase": "F", "cases": []}
    for x in (122, 123):
        box = (x, 93, 63, x, 96, 63)
        actions.set_paused(client, True)
        case: dict = {"box": list(box)}
        got = shapes(client, box)
        case["shapes_initial"] = [[a, b, s] for a, b, s in got]
        if not all(s == "WALL" for _, _, s in got):
            case["aborted"] = "box not all WALL at start"
            out["cases"].append(case)
            log_record({**case, "phase": "F"})
            continue
        des = designate_capture(client, box, mode="dig")
        des["phase"] = "F-designate"
        log_record(des)
        if des["outcome"] != "ok":
            case["aborted"] = "initial designate failed"
            out["cases"].append(case)
            log_record({**case, "phase": "F"})
            continue
        actions.set_paused(client, False)
        partial = None
        polls = []
        last_tick = None
        frozen = 0
        unpause_retries = 0
        for _ in range(60):
            time.sleep(1)
            cur = shapes(client, box)
            walls = sum(1 for _, _, s in cur if s == "WALL")
            floors = sum(1 for _, _, s in cur if s == "FLOOR")
            t = tick(client)
            polls.append({"tick": t, "wall": walls,
                          "floor": floors})
            if t is not None and t == last_tick:
                frozen += 1
                if frozen >= 5 and unpause_retries < 5:
                    unpause_retries += 1
                    frozen = 0
                    try:
                        audit = dialogs.advance(client)
                        case.setdefault("dialogs", []).append(audit)
                    except Exception as exc:  # noqa: BLE001
                        print(f"F box {box}: advance failed: {exc}",
                              flush=True)
                    try:
                        actions.set_paused(client, False)
                    except Exception as exc:  # noqa: BLE001
                        print(f"F box {box}: re-unpause failed: "
                              f"{exc}", flush=True)
            elif t is not None:
                last_tick = t
                frozen = 0
            if floors > 0:
                partial = cur
                break
        case["dig_polls"] = polls
        actions.set_paused(client, True)
        if partial is None:
            case["aborted"] = "no tile dug in 60s unpaused"
            out["cases"].append(case)
            log_record({**case, "phase": "F"})
            continue
        case["shapes_before_retry"] = [[a, b, s]
                                       for a, b, s in partial]
        print(f"F box {box} shapes before retry: "
              f"{case['shapes_before_retry']}", flush=True)
        # The before-state, as dig_to_completion captures it.
        from dfagent_harness import digging
        before_shapes = {
            tile: shape for tile, (shape, _depth)
            in digging.tile_shapes(
                client, [(x, y, 63) for y in range(93, 97)]).items()}
        try:
            actions.designate_dig(client, box, mode="dig")
            case["refusal"] = {"outcome": "unexpected-ok"}
            print(f"F box {box}: designate unexpectedly succeeded",
                  flush=True)
        except actions._Fail as exc:  # noqa: SLF001
            case["refusal"] = {"outcome": "fail-raised",
                               "kind": exc.kind,
                               "reason": exc.reason}
            print(f"F box {box}: refusal: {exc.kind}: "
                  f"{exc.reason[:200]}", flush=True)
            if exc.kind != "precondition":
                out["cases"].append(case)
                log_record({**case, "phase": "F"})
                continue
            retried = actions._designate_with_race_retry(  # noqa: SLF001
                client, box, "dig", 30.0, before_shapes, exc)
            if retried is None:
                case["retry"] = {"outcome": "already-dug"}
            else:
                res, dropped = retried
                case["retry"] = {
                    "outcome": "ok" if res.ok else "result-false",
                    "reason": res.reason,
                    "detail": res.detail,
                    "dropped": [[t[0], t[1], t[2], s]
                                for t, s in dropped]}
                print(f"F box {box}: retry: {res.reason}; "
                      f"dropped={case['retry']['dropped']}", flush=True)
                # The narrowed tiles must now be designated.
                probe = actions._run_helper(  # noqa: SLF001
                    client, "probe_dig.lua",
                    {"x0": box[0], "y0": box[1], "z0": box[2],
                     "x1": box[3], "y1": box[4], "z1": box[5]},
                    timeout=30.0)
                case["probe_after_retry"] = probe.get("dig_total")
                # A Dig job must appear at a narrowed tile once
                # the game runs.
                actions.set_paused(client, False)
                time.sleep(5)
                jobs = actions._run_helper(  # noqa: SLF001
                    client, "probe_jobs_at.lua",
                    {"tiles": [[x, y, 63] for y in range(93, 97)],
                     "types": ["Dig"]}, timeout=30.0)
                actions.set_paused(client, True)
                case["jobs_after_retry"] = jobs.get("jobs")
                print(f"F box {box}: probe dig_total="
                      f"{probe.get('dig_total')}, jobs="
                      f"{jobs.get('jobs')}", flush=True)
        out["cases"].append(case)
        log_record({**case, "phase": "F"})
        actions.set_paused(client, True)
    log_record(out)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--phase", default="all",
                    choices=["A", "B", "C", "D", "E", "F", "all"])
    ap.add_argument("--iters", type=int, default=100,
                    help="iterations for phases A and C")
    ap.add_argument("--boxes", type=int, default=15,
                    help="dig_to_completion boxes for phase B")
    args = ap.parse_args()

    client = connect()
    st = collect(client, timeout=120.0)
    status = st.get("status") or {}
    print(f"fort: date={status.get('date')} "
          f"citizens={(status.get('population') or {}).get('citizens')} "
          f"paused={status.get('paused')} "
          f"tick={tick(client)}", flush=True)
    actions.set_paused(client, True)
    boxes = scan_wall_boxes(client)
    print(f"scan {SCAN}: {len(boxes)} all-WALL 1x4 boxes",
          flush=True)
    if len(boxes) < 20:
        print("too few WALL boxes to run the rig", file=sys.stderr)
        return 1
    print(f"first boxes: {boxes[:5]}", flush=True)

    summary: dict = {"scan_boxes": len(boxes),
                     "scan_region": list(SCAN),
                     "results": []}
    if args.phase in ("A", "all"):
        summary["results"].append(
            phase_a(client, boxes, args.iters))
    if args.phase in ("B", "all"):
        # The original path: a frontier walk of reachable 1x4
        # columns at z=63, each opened by its predecessor.
        summary["results"].append(
            phase_b(client, list(FRONTIER_BOXES),
                    min(args.boxes, len(FRONTIER_BOXES))))
    if args.phase in ("D", "all"):
        summary["results"].append(phase_d(client))
    if args.phase in ("E", "all"):
        summary["results"].append(phase_e(client))
    if args.phase in ("F", "all"):
        summary["results"].append(phase_f(client))
    if args.phase in ("C", "all"):
        fresh = [b for b in boxes
                 if all(s == "WALL" for _, _, s in shapes(client, b))]
        print(f"C: {len(fresh)} boxes still all-WALL", flush=True)
        summary["results"].append(
            phase_c(client, fresh, args.iters))
    actions.set_paused(client, True)
    print(f"SUMMARY: {json.dumps(summary)}", flush=True)
    SUMMARY.write_text(json.dumps(summary, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
