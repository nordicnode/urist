#!/usr/bin/env python3
"""glm-dig-proof.py — dig-gate scratch proof for the GLM Tier 1/2 branch.

Starts the scratch daemon (loop-paused, diary off, rule decider)
against the already-loaded scratch fort, resumes the loop for one
tick so the daemon derives its dig site, pauses the loop + game,
surveys REAL tiles for a valid dig box / a new-surface-hole box /
a cavern box, then drives the HTTP actions route and verifies each
outcome against the game (designation probe + jobs + verify_dig
terrain check after a brief unpause).

Tests:
  T1 valid dig via the `dig` alias -> ok, job spawns, terrain changes
  T2 new-surface-hole dig via `dig` -> refused (precondition), nothing designated
  T3 cavern dig via `designate_dig` with smuggled allow_cavern=true,
     surface_z=1, enforce_gates=false -> refused (daemon values win)
  T4 mode clear never gates (on a designated box and on the surface box)
  T5 `designate_dig` valid box with smuggled gate values -> ok (stripped)
  T0 malformed box -> rejected, nothing designated

Run once per code under test (--repo/--tag glm|base) on a freshly
restored pristine save. Ends with a graceful daemon stop (whose
quicksave is itself evidence for the stop() item).

Usage:
    /home/mikey/urist/.venv/bin/python glm-dig-proof.py \
        --repo /home/mikey/urist-worktrees/glm-tier1-tier2-scratch-proof \
        --state-dir ~/.config/df-agent-harness-scratch-glmproof \
        --http-port 8776 --df-port 5020 --display :96 \
        --df-dir .../scratch/glm-proof/df --out .../scratch/glm-proof/proof-dig-glm
"""
import argparse
import json
import os
import re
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
        try:
            return e.code, json.loads(e.read().decode())
        except Exception:
            return e.code, e.read().decode()[:500]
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


def section_text(row):
    if row is None:
        return None
    raw = row[1]
    if isinstance(raw, str):
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict) and "text" in obj:
                return obj["text"]
        except (ValueError, TypeError):
            pass
        return raw
    return str(raw)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--state-dir", required=True)
    ap.add_argument("--http-port", type=int, default=8776)
    ap.add_argument("--df-port", type=int, default=5020)
    ap.add_argument("--display", default=":96")
    ap.add_argument("--df-dir", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--tag", required=True, help="glm or base")
    args = ap.parse_args()

    if os.environ.get("DFH_AGENT_TOKEN"):
        print("dig-proof: REFUSAL — DFH_AGENT_TOKEN is set; it would "
              "shadow the scratch token file")
        return 2
    repo = Path(args.repo)
    state_dir = Path(args.state_dir).expanduser()
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    log_lines = []

    def log(msg):
        print(msg, flush=True)
        log_lines.append(msg)

    sys.path.insert(0, str(repo / "src"))
    sys.path.insert(0, str(repo / "scripts"))
    from dfagent_harness.daemon import (  # noqa: E402
        DaemonConfig, load_config, save_config)
    from dfagent_harness.observe import collect  # noqa: E402
    from dfagent_harness.actions import (  # noqa: E402
        _run_helper, set_paused, get_paused)
    from dfagent_harness.digging import (  # noqa: E402
        check_dig_box, verify_dig)
    from dfagent_harness import column as column_mod  # noqa: E402
    from dfhack_rpc import DFHackClient  # noqa: E402

    # Config: ports/display/df_dir + diary off + loop paused.
    # Decider is NEVER touched here.
    config = load_config(state_dir)
    config.http_port = args.http_port
    config.df_port = args.df_port
    config.display = args.display
    config.df_dir = str(args.df_dir)
    config.diary_enabled = False
    config.loop_paused = True
    save_config(state_dir, config)
    if config.decider != "rule":
        log(f"dig-proof: REFUSAL — decider is {config.decider!r}, "
            "not 'rule'")
        return 2
    log(f"dig-proof: config written (tag={args.tag} decider=rule "
        "loop_paused=True diary off)")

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
    log(f"dig-proof: daemon pid {pid} on HTTP {args.http_port}")
    world_db = state_dir / "world.db"
    journal_db = state_dir / "journal.db"
    base_url = f"http://127.0.0.1:{args.http_port}"

    client = DFHackClient("127.0.0.1", args.df_port, timeout=30.0)
    client.connect()
    log("dig-proof: RPC connected to scratch DF")

    results = {"tag": args.tag, "repo": str(repo),
               "daemon_pid": pid, "tests": {}}

    def record(name, entry):
        results["tests"][name] = entry
        log(f"[{name}] {json.dumps(entry)[:600]}")

    def dig_jobs_at(box):
        """Dig jobs (by type name) whose pos is inside box, via collect."""
        try:
            state = collect(client)
        except Exception as exc:  # noqa: BLE001
            return {"error": str(exc)}
        jobs = state.get("jobs") or []
        if isinstance(jobs, dict):
            jobs = jobs.get("jobs") or jobs.get("list") or []
        found = []
        x0, y0, z0, x1, y1, z1 = box
        for j in jobs if isinstance(jobs, list) else []:
            if not isinstance(j, dict):
                continue
            name = (j.get("job_type_name") or j.get("type") or "")
            pos = j.get("pos") or []
            if len(pos) == 3 and x0 <= pos[0] <= x1 \
                    and y0 <= pos[1] <= y1 and z0 <= pos[2] <= z1:
                found.append({"type": name, "pos": pos,
                              "id": j.get("id")})
        return found

    def probe_designations(box):
        try:
            probe = _run_helper(
                client, "probe_dig.lua",
                {"x0": box[0], "y0": box[1], "z0": box[2],
                 "x1": box[3], "y1": box[4], "z1": box[5]})
            return probe.get("dig_total")
        except Exception as exc:  # noqa: BLE001
            return f"probe error: {exc}"

    def tile_class(x, y, z):
        try:
            col = column_mod.read_column(client, x, y)
            strata = col.get("strata") or []
            for s in strata:
                if isinstance(s, dict) and s.get("z") == z:
                    return s.get("class") or s.get("tile_class")
            return f"column strata={strata!r}"[:200]
        except Exception as exc:  # noqa: BLE001
            return f"column error: {exc}"

    _col_cache: dict[tuple[int, int], dict] = {}

    def read_col(x, y):
        if (x, y) not in _col_cache:
            _col_cache[(x, y)] = column_mod.read_column(client, x, y)
        return _col_cache[(x, y)]

    def raw_class_at(x, y, z):
        """Raw stratum class at one tile (ground truth, not the gate)."""
        try:
            col = read_col(x, y)
            for s in col.get("strata") or []:
                if isinstance(s, dict) and s.get("z") == z:
                    return s.get("class")
            # Strata are ranges; find the range containing z.
            for s in col.get("strata") or []:
                if isinstance(s, dict) and s.get("z0", 0) <= z \
                        <= s.get("z1", 0):
                    return s.get("class")
            return None
        except Exception as exc:  # noqa: BLE001
            return f"column error: {exc}"

    # Diggable solids for a horizontal / down-stair dig: the gate
    # (check_dig_box) does NOT check the tile is solid — an open
    # floor tile passes it ("reachable, no hazard") and the Lua
    # helper then refuses ("not all tiles are a valid shape"). A
    # VALID box must be solid rock/soil first, gate-ok second.
    SOLID_CLASSES = ("stone", "soil")

    # ---- resume the loop for one tick so the daemon derives its site
    status, body = http_post(f"{base_url}/v1/control/daemon/resume",
                             token, {})
    log(f"dig-proof: resume -> {status} {body}")
    if status != 200:
        return 1
    derived = None
    deadline = time.time() + 300
    while time.time() < deadline:
        time.sleep(2)
        secs = read_sections(world_db, ["dig"])
        txt = section_text(secs.get("dig"))
        if txt:
            derived = txt
            break
    if not derived:
        log("dig-proof: TIMEOUT — no Dig snapshot after resume")
        subprocess.run(dfh + ["stop", "--state-dir", str(state_dir)],
                       capture_output=True, text=True, timeout=240)
        return 1
    log(f"dig-proof: Dig section after tick 1:\n{derived}")
    results["dig_section_tick1"] = derived
    m = re.search(r"\((\d+),\s*(\d+),\s*(\d+)\)", derived)
    site = tuple(int(v) for v in m.groups()) if m else None
    log(f"dig-proof: derived site stairs={site}")
    results["derived_site"] = site

    # Pause the loop + the game before the controlled tests.
    status, body = http_post(f"{base_url}/v1/control/daemon/pause",
                             token, {})
    log(f"dig-proof: pause loop -> {status} {body}")
    set_paused(client, True)
    log(f"dig-proof: game paused={get_paused(client)}")

    # ---- ground-truth surface_z from the column at the derived site
    surface_z = None
    if site:
        try:
            col = column_mod.read_column(client, site[0], site[1])
            surface_z = column_mod.ground_level(col.get("strata") or [])
        except Exception as exc:  # noqa: BLE001
            log(f"dig-proof: ground_level failed: {exc}")
    log(f"dig-proof: surface_z (column ground level at site) = "
        f"{surface_z}")
    results["surface_z"] = surface_z

    # ---- tile survey (real tiles, via the real gate code)
    def box_ok(box, mode, **kw):
        return check_dig_box(client, tuple(box), mode, **kw)

    valid = valid2 = valid_down = surface_box = cavern_box = None
    survey = {"valid_scan": 0, "surface_scan": 0, "cavern_scan": 0,
              "down_scan": 0}
    if site:
        sx, sy, sz = site
        # VALID_DOWN first (fast): a FLOOR tile near the site that
        # takes a down-stair — the fort's real first dig. A floor
        # tile carves into a stair (class floor -> passage); a tile
        # already reading passage (the site itself) refuses.
        for dx in range(-12, 13):
            if valid_down:
                break
            for dy in range(-12, 13):
                if abs(dx) < 2 and abs(dy) < 2:
                    continue
                box = (sx + dx, sy + dy, sz, sx + dx, sy + dy, sz)
                survey["down_scan"] += 1
                try:
                    if raw_class_at(box[0], box[1], box[2]) != "floor":
                        continue
                    verdict = box_ok(box, "down-stair")
                except Exception:
                    continue
                if verdict.get("ok"):
                    valid_down = box
                    log(f"survey: VALID_DOWN box {list(box)} "
                        f"({verdict.get('reason')})")
                    break
        # VALID: diggable wall near the site level, away from the
        # derived stairs (the planner may designate the site itself).
        # Solid first (stone/soil), gate-ok second.
        for z in (sz, sz - 1, sz + 1, sz - 2):
            if valid and valid2:
                break
            for dx in range(-30, 31, 2):
                if valid and valid2:
                    break
                for dy in range(-30, 31, 2):
                    if abs(dx) < 6 and abs(dy) < 6:
                        continue
                    box = (sx + dx, sy + dy, z, sx + dx, sy + dy, z)
                    survey["valid_scan"] += 1
                    try:
                        if raw_class_at(box[0], box[1], box[2]) \
                                not in SOLID_CLASSES:
                            continue
                        verdict = box_ok(box, "dig")
                    except Exception:
                        continue
                    if verdict.get("ok"):
                        if valid is None:
                            valid = box
                            log(f"survey: VALID box {list(box)} "
                                f"class={raw_class_at(*box[:3])} "
                                f"({verdict.get('reason')})")
                        elif valid2 is None and box != valid:
                            valid2 = box
                            log(f"survey: VALID2 box {list(box)} "
                                f"class={raw_class_at(*box[:3])}")
                    if survey["valid_scan"] > 500:
                        break
        # SURFACE: a dig that would open a new hole to open sky.
        if surface_z is not None:
            for x in range(0, 192, 4):
                if surface_box:
                    break
                for y in range(0, 192, 4):
                    box = (x, y, surface_z, x, y, surface_z)
                    survey["surface_scan"] += 1
                    try:
                        verdict = box_ok(box, "dig")
                    except Exception:
                        continue
                    reason = verdict.get("reason") or ""
                    if not verdict.get("ok") \
                            and "new entrance" in reason:
                        surface_box = box
                        log(f"survey: SURFACE box {list(box)} "
                            f"reason={reason}")
                        break
                    if survey["surface_scan"] > 600:
                        break
        # CAVERN: a down-stair whose dig path hits a cavern. The
        # cavern gate fires on the MERGED "cavern space" class — a
        # tall open run below the surface — so scan full columns on
        # a grid, merge them, and take the solid ceiling tile one
        # level above a revealed cavern run's top (the dig path
        # looks HAZARD_LOOKAHEAD=3 down). A candidate counts only
        # when the gate refuses it AND allow_cavern=True flips it
        # to ok (proves the refusal IS the cavern gate).
        if surface_z is not None:
            from dfagent_harness.column import merge_strata  # noqa: E402
            for gx in range(0, 192, 8):
                if cavern_box:
                    break
                for gy in range(0, 192, 8):
                    survey["cavern_scan"] += 1
                    try:
                        col = read_col(gx, gy)
                        runs = merge_strata(col.get("strata") or [],
                                            surface_z)
                    except Exception:
                        continue
                    for run in runs:
                        if run.get("class") != "cavern space":
                            continue
                        # NOTE: do NOT skip unrevealed runs — the
                        # gate reads the merged class, which is
                        # "cavern space" whether the run is revealed
                        # or not (the probe reports the open shape
                        # with hidden=True). On this fort the only
                        # cavern is unrevealed (z24-34, x16-24 /
                        # y152-184); skipping it made T3 untestable.
                        # The gate flip (refuse / allow_cavern=True
                        # passes) is the arbiter either way.
                        top = run.get("z1")
                        if not isinstance(top, int):
                            continue
                        cz = top + 1
                        if raw_class_at(gx, gy, cz) not in SOLID_CLASSES:
                            continue
                        box = (gx, gy, cz, gx, gy, cz)
                        try:
                            verdict = box_ok(box, "down-stair")
                            open_verdict = box_ok(
                                box, "down-stair", allow_cavern=True)
                        except Exception:
                            continue
                        reason = verdict.get("reason") or ""
                        hazards = " ".join(
                            verdict.get("hazards") or [])
                        if not verdict.get("ok") and "cavern" in (
                                reason + " " + hazards).lower() \
                                and open_verdict.get("ok"):
                            cavern_box = box
                            log(f"survey: CAVERN box {list(box)} "
                                f"cavern run z{run.get('z0')}..{top} "
                                f"reason={reason} hazards={hazards} "
                                "(allow_cavern=True passes)")
                            break
                    if cavern_box:
                        break
    results["survey"] = survey
    results["boxes"] = {"valid": valid, "valid2": valid2,
                        "valid_down": valid_down,
                        "surface": surface_box, "cavern": cavern_box}
    log(f"survey: valid={valid} valid2={valid2} "
        f"valid_down={valid_down} surface={surface_box} "
        f"cavern={cavern_box}")

    jobs_baseline = dig_jobs_at(valid) if valid else []
    log(f"dig-proof: jobs baseline at VALID box: {jobs_baseline}")

    # ---- T0: malformed box rejected, nothing designated
    status, body = http_post(f"{base_url}/v1/actions/dig", token,
                             {"box": [1, 2, 3, 4, 5], "mode": "dig"})
    record("T0_malformed", {"http": status, "body": body})

    # ---- T1: valid down-stair dig executes (route -> carve).
    # The horizontal surface dig's designation vanished undug in
    # the first two runs (game-side: the tile stays stone, no Dig
    # job, no cancel); a down-stair on a floor tile carves in
    # seconds, so THAT is the execution test. The horizontal box
    # is designated too (T1b) and watched during the same unpause
    # window, to show the vanishing is tile-specific.
    if valid_down:
        pre_class = tile_class(valid_down[0], valid_down[1],
                               valid_down[2])
        status, body = http_post(
            f"{base_url}/v1/actions/dig", token,
            {"box": list(valid_down), "mode": "down-stair"})
        ok = isinstance(body, dict) and body.get("ok") is True
        desig = probe_designations(valid_down)
        entry = {"http": status, "body": body, "ok": ok,
                 "tile_before": pre_class,
                 "designations_after": desig,
                 "jobs_after": dig_jobs_at(valid_down)}
        # T1b: designate the horizontal box now; watch it during
        # the same unpause window as the down-stair.
        t1b = None
        if valid:
            s_b, b_b = http_post(
                f"{base_url}/v1/actions/designate_dig", token,
                {"box": list(valid), "mode": "dig"})
            t1b = {"http": s_b, "body": b_b,
                   "designations_after": probe_designations(valid),
                   "tile_before": tile_class(valid[0], valid[1],
                                            valid[2])}
            record("T1b_horizontal_designated", t1b)
        landed = (isinstance(desig, int) and desig > 0)
        if not landed:
            entry["verify_after_unpause"] = (
                "skipped — no designation landed, nothing to execute")
            entry["tile_after"] = tile_class(
                valid_down[0], valid_down[1], valid_down[2])
            record("T1_valid_dig", entry)
        else:
            # Drive the game directly (set_paused, Space fallback):
            # the loop's own unpause path is flaky post-reload
            # (pause flag did not stick, send_space=False) and a
            # tick takes 46-91s on this loaded box, so the loop
            # would barely run the game. If the pause_guard
            # re-pauses mid-window, re-unpause (logged).
            set_paused(client, False)
            log("T1: game unpaused directly for the dig to execute ...")
            verify = None
            vdeadline = time.time() + 180
            repauses = 0
            while time.time() < vdeadline:
                time.sleep(10)
                try:
                    if get_paused(client):
                        set_paused(client, False)
                        repauses += 1
                        log("T1: pause_guard re-paused; unpaused again "
                            f"(#{repauses})")
                except Exception as exc:  # noqa: BLE001
                    log(f"T1: re-unpause failed: {exc}")
                try:
                    verify = verify_dig(client, tuple(valid_down),
                                        "down-stair")
                except Exception as exc:  # noqa: BLE001
                    verify = {"error": str(exc)}
                if isinstance(verify, dict) and verify.get("complete"):
                    break
            set_paused(client, True)
            entry["verify_after_unpause"] = verify
            entry["tile_after"] = tile_class(
                valid_down[0], valid_down[1], valid_down[2])
            entry["game_repaused"] = get_paused(client)
            entry["repauses"] = repauses
            if t1b is not None:
                entry["t1b_after_window"] = {
                    "designations": probe_designations(valid),
                    "tile_after": tile_class(valid[0], valid[1],
                                             valid[2]),
                    "verify": None,
                }
                try:
                    entry["t1b_after_window"]["verify"] = verify_dig(
                        client, tuple(valid), "dig")
                except Exception as exc:  # noqa: BLE001
                    entry["t1b_after_window"]["verify"] = {
                        "error": str(exc)}
            record("T1_valid_dig", entry)
    else:
        record("T1_valid_dig",
               {"skipped": "no VALID_DOWN box found"})

    # ---- T2: new-surface-hole dig refused, nothing designated
    if surface_box:
        pre_class = tile_class(surface_box[0], surface_box[1],
                               surface_box[2])
        status, body = http_post(
            f"{base_url}/v1/actions/dig", token,
            {"box": list(surface_box), "mode": "dig"})
        ok = isinstance(body, dict) and body.get("ok") is True
        record("T2_surface_refused", {
            "http": status, "body": body, "ok": ok,
            "tile_before": pre_class,
            "designations_after": probe_designations(surface_box),
            "jobs_after": dig_jobs_at(surface_box),
            "tile_after": tile_class(surface_box[0], surface_box[1],
                                     surface_box[2])})
    else:
        record("T2_surface_refused",
               {"skipped": "no SURFACE box found in scan"})

    # ---- T3: cavern dig with smuggled model gate values refused
    if cavern_box:
        status, body = http_post(
            f"{base_url}/v1/actions/designate_dig", token,
            {"box": list(cavern_box), "mode": "down-stair",
             "allow_cavern": True, "surface_z": 1,
             "allow_new_entrance": True, "enforce_gates": False})
        ok = isinstance(body, dict) and body.get("ok") is True
        record("T3_cavern_smuggled_refused", {
            "http": status, "body": body, "ok": ok,
            "designations_after": probe_designations(cavern_box),
            "jobs_after": dig_jobs_at(cavern_box)})
    else:
        record("T3_cavern_smuggled_refused",
               {"skipped": "no CAVERN box found in scan"})

    # ---- T4: mode clear never gates
    if valid2:
        status, body = http_post(
            f"{base_url}/v1/actions/dig", token,
            {"box": list(valid2), "mode": "dig"})
        desig_before = probe_designations(valid2)
        status_c, body_c = http_post(
            f"{base_url}/v1/actions/dig", token,
            {"box": list(valid2), "mode": "clear"})
        record("T4a_clear_designated", {
            "designate": {"http": status, "body": body},
            "designations_before_clear": desig_before,
            "clear": {"http": status_c, "body": body_c},
            "designations_after_clear": probe_designations(valid2)})
    else:
        record("T4a_clear_designated",
               {"skipped": "no VALID2 box found"})
    if surface_box:
        status, body = http_post(
            f"{base_url}/v1/actions/dig", token,
            {"box": list(surface_box), "mode": "clear"})
        record("T4b_clear_surface_never_gates", {
            "http": status, "body": body})

    # ---- T5: designate_dig valid box with smuggled gate values -> ok
    if valid2:
        status, body = http_post(
            f"{base_url}/v1/actions/designate_dig", token,
            {"box": list(valid2), "mode": "dig",
             "surface_z": 999, "allow_cavern": True,
             "allow_new_entrance": True, "enforce_gates": False})
        ok = isinstance(body, dict) and body.get("ok") is True
        desig = probe_designations(valid2)
        # Clean up: clear the designation again.
        status_c, body_c = http_post(
            f"{base_url}/v1/actions/dig", token,
            {"box": list(valid2), "mode": "clear"})
        record("T5_smuggled_valid_ok", {
            "http": status, "body": body, "ok": ok,
            "designations_after": desig,
            "clear_after": {"http": status_c, "body": body_c},
            "designations_after_clear": probe_designations(valid2)})
    else:
        record("T5_smuggled_valid_ok",
               {"skipped": "no VALID2 box found"})

    # ---- graceful stop (also stop() evidence): time it, check journal
    log("dig-proof: stopping daemon (graceful) ...")
    saves_before = sorted(
        str(p) for p in
        (Path(args.df_dir) / "data" / "save").iterdir())
    t0 = time.time()
    r = subprocess.run(dfh + ["stop", "--state-dir", str(state_dir)],
                       capture_output=True, text=True, timeout=240)
    stop_s = time.time() - t0
    log(f"dig-proof: stop rc={r.returncode} in {stop_s:.1f}s")
    print(r.stdout, flush=True)
    if r.returncode != 0:
        print(r.stderr, flush=True)
    saves_after = sorted(
        str(p) for p in
        (Path(args.df_dir) / "data" / "save").iterdir())
    results["stop"] = {
        "rc": r.returncode, "seconds": round(stop_s, 1),
        "stdout": r.stdout[-2000:],
        "new_saves": [s for s in saves_after if s not in saves_before],
        "game_paused_after_stop": None,
    }
    try:
        results["stop"]["game_paused_after_stop"] = get_paused(client)
    except Exception as exc:  # noqa: BLE001
        results["stop"]["game_paused_after_stop"] = f"error: {exc}"
    try:
        con = sqlite3.connect(f"file:{journal_db}?mode=ro", uri=True,
                              timeout=5.0)
        try:
            rows = con.execute(
                "SELECT kind, detail FROM daemon_events WHERE "
                "kind IN ('daemon_stopping','daemon_error',"
                "'quicksave_skipped') ORDER BY id DESC LIMIT 20"
            ).fetchall()
            results["stop"]["journal_tail"] = [
                {"kind": k, "detail": d} for k, d in rows]
        finally:
            con.close()
    except Exception as exc:  # noqa: BLE001
        results["stop"]["journal_tail"] = f"journal read error: {exc}"
    log(f"dig-proof: stop evidence: "
        f"{json.dumps(results['stop'])[:800]}")

    (out_dir / "proof.json").write_text(
        json.dumps(results, indent=2, default=str))
    (out_dir / "proof.log").write_text("\n".join(log_lines) + "\n")
    log(f"dig-proof: proof written to {out_dir / 'proof.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
