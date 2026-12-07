#!/usr/bin/env python3
"""Probe 1: high-frequency watch for mark-consumed-without-job.

Question: what consumes a plant designation without spawning a job?
Known instance (HANDOVER + actions.py comment): one dead STRING_BEAN
shrub at (41,44,65); its mark was consumed at ~59s into a 60s
_designate_gather_ wait with no GatherPlants job ever seen, and the
shrub despawned (rotted) afterwards. Never recurred in ~258k
shrub-seconds (2 whole-field sweeps + 30 rot trials).

Mechanisms under test in this one run (each states its prediction
before running — see PROOF.md):

  M1  rare dead-shrub job spawn + cancel inside one poll gap
      (the _wait_for_paused burst is ~1s / ~46 ticks, so a job
      that lives <46 ticks is invisible to the harness).
      Prediction: polling jobs every ~0.2s burst will catch a
      transient GatherPlants job id at a watched dead tile, or
      an unmark event with a job id seen at that tile in an
      earlier poll of the same run.
  M2  rot-transition clears the mark: the dead shrub's tiletype /
      state changes shortly before the struct is removed, and
      the game clears the designation at that step.
      Prediction: a watched dead shrub reads present-but-unmarked
      one or more polls BEFORE it vanishes, and/or its `dead`
      flag / tiletype flips at the unmark poll.
  M5  poll artifact: a single poll misreads the designation.
      Prediction: any unmark reading re-probed at once reads
      marked again (transient), never a stable unmark.
  M6  season boundary: plant death/rot processing clusters at
      the season tick (year_tick 201600, Limestone 1 — this save
      loads at year_tick 192000, 9,600 ticks before it).
      Prediction: a burst of unmark / vanish events at or just
      after year_tick 201600.
  H2 (live-shrub variant): a live shrub's job spawns and is
      cancelled (e.g. no path) inside one poll gap, leaving the
      plant standing unmarked.
      Prediction: same signature as M1 but at a watched LIVE tile.

Method: mark the whole surface field (z=65, 192x192) via
act_plants.lua directly (bypassing the Python all-dead
precondition — this is a probe, not the action path), then watch.

Two-tier polling, because the measurements have different costs
(measured 2026-12-07 on this fort: a full-field probe_plants is
~10.5s — the pure-Lua JSON encoder on 1836 plant dicts; a compact
full-field read is ~1.6s, dominated by per-tile designation reads
~0.8ms/plant; a jobs-only walk is ~0.05s; a state read 0.03s):
  - FAST poll every iteration (~0.4s): ALL GatherPlants jobs as
    one compact string, plus marked/present for the watched DEAD
    shrubs only (~190 tile reads). Unmarks are persistent states,
    so they cannot be missed between plant reads; only JOBS are
    transient, and jobs are what the fast poll samples at ~0.3s
    cadence (~14 ticks — 3x finer than the harness's 1s bursts).
  - FULL poll every 10th iteration (~1.6s): every shrub in the
    rect as one compact string (marked/dead/present), for live
    unmarks (H2), the sterile-live snapshot, and census parity.
An unmark at a tile where a job was seen is JOB-CONSUMED (normal
— the job ate the mark), not a candidate. Every candidate unmark
is re-probed twice at once (M5). The watch runs until year_tick
>= 203000 (1,400 ticks past the boundary) or 30 min wall,
whichever first; if the boundary has not been crossed by then, a
fast-forward phase (long bursts, tick reads only) runs to
year_tick 201300 and a 5-minute high-frequency watch follows
across the boundary.

Pause control: bursts unpause through actions.unpause_with_guard
(the harness-standard path _wait_for_paused uses: the VG-46 guard
proves no modal can be up before the post-load Space recovery is
allowed to fire, and a modal fails loudly with no keypress).
Re-pauses use set_paused(True, send_space=False). No game action
is ever driven by keystroke; all reads/writes go through RPC and
the Lua helpers. Any pause failure aborts the whole run loudly
with the game left paused — phases never fall through on a stuck
game.

Aborted runs (2026-12-07 ~12:14/12:20 PT): first draft used
send_space=False for unpause and hit the known post-load flake
(SetPauseState(False) does not stick after a world reload);
second draft died on a missing `nonlocal` for sterile_logged.
Both runs still yielded a baseline: two JOB-CONSUMED unmarks at
(0,1,65) and (0,2,65) (jobs 6334, 6335) while the game advanced
only ~2 ticks — live shrubs job within ~2 ticks of the game
running. Census on those loads: total 1836, dead 285, live 1551,
marked_before 95; mark changed 1741, already 95; watched dead
190, live 1551; pre-existing jobs 10.

Writes watch.json (machine-readable) and watch.log (event lines)
next to this script. Game is left PAUSED at the end.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKTREE = HERE.parent.parent
sys.path.insert(0, str(WORKTREE / "src"))

from dfagent_harness import actions  # noqa: E402
from dfagent_harness.observe import DFHackClient  # noqa: E402

RPC_PORT = 5019
Z = 65
RECT = {"x0": 0, "y0": 0, "z0": Z, "x1": 191, "y1": 191, "z1": Z,
        "kind": "shrub"}
BOUNDARY = 201600          # Limestone 1 (season boundary)
END_TICK = 203000          # 1,400 ticks past the boundary
WALL_BUDGET_S = 30 * 60    # phase-1 wall cap
BURST_S = 0.2
FULL_EVERY = 10            # full plant poll every Nth iteration
OUT_JSON = HERE / "watch.json"
OUT_LOG = HERE / "watch.log"

# FAST poll: jobs (all GatherPlants, compact string) + the watched
# dead shrubs' marked/present. The dead set is embedded as a
# compact string (built after marking). Block-cached tile reads.
FAST_CHUNK_TMPL = """
local deadset = {}
for tok in string.gmatch(PARAMS.dead_s, '([^;]+)') do
  local x, y = string.match(tok, '^(%d+),(%d+)$')
  deadset[x .. ',' .. y] = true
end
local blocks = {}
local function blk(x, y)
  local key = math.floor(x / 16) .. ',' .. math.floor(y / 16)
  local b = blocks[key]
  if b == nil then
    b = dfhack.maps.getTileBlock(x, y, 65)
    blocks[key] = b or false
  end
  return b
end
local dparts = dfh_arr()
local dn = 0
for _, p in ipairs(df.global.world.plants.all) do
  if p.flags.is_shrub and p.pos.z == 65 then
    local key = p.pos.x .. ',' .. p.pos.y
    if deadset[key] then
      dn = dn + 1
      local b = blk(p.pos.x, p.pos.y)
      local marked = 0
      local dead = 0
      if b then
        local lx, ly = p.pos.x % 16, p.pos.y % 16
        if b.designation[lx][ly].dig == df.tile_dig_designation.Default then marked = 1 end
        if df.tiletype.attrs[b.tiletype[lx][ly]].special == df.tiletype_special.DEAD then dead = 1 end
      end
      dparts[#dparts+1] = p.pos.x .. ',' .. p.pos.y .. ',' .. marked .. ',' .. dead
    end
  end
end
local jparts = dfh_arr()
local node = df.global.world.jobs.list
local GP = df.job_type.GatherPlants
while node ~= nil do
  local job = node.item
  if job ~= nil and job.job_type == GP then
    jparts[#jparts+1] = job.id .. ',' .. job.pos.x .. ',' .. job.pos.y
  end
  node = node.next
end
result = {tick = df.global.world.frame_counter, year_tick = df.global.cur_year_tick, paused = df.global.pause_state, dn = dn, dead_s = table.concat(dparts, ';'), jobs_s = table.concat(jparts, ';')}
dfh_print(result)
"""

# FULL poll: every shrub in the rect, compact string. No PARAMS.
FULL_CHUNK = """
local blocks = {}
local function blk(x, y)
  local key = math.floor(x / 16) .. ',' .. math.floor(y / 16)
  local b = blocks[key]
  if b == nil then
    b = dfhack.maps.getTileBlock(x, y, 65)
    blocks[key] = b or false
  end
  return b
end
local parts = dfh_arr()
local n = 0
for _, p in ipairs(df.global.world.plants.all) do
  if p.flags.is_shrub and p.pos.z == 65 and p.pos.x >= 0 and p.pos.x <= 191 and p.pos.y >= 0 and p.pos.y <= 191 then
    n = n + 1
    local b = blk(p.pos.x, p.pos.y)
    local marked = 0
    local dead = 0
    if b then
      local lx, ly = p.pos.x % 16, p.pos.y % 16
      if b.designation[lx][ly].dig == df.tile_dig_designation.Default then marked = 1 end
      if df.tiletype.attrs[b.tiletype[lx][ly]].special == df.tiletype_special.DEAD then dead = 1 end
    end
    parts[#parts+1] = p.pos.x .. ',' .. p.pos.y .. ',' .. marked .. ',' .. dead
  end
end
local jparts = dfh_arr()
local node = df.global.world.jobs.list
local GP = df.job_type.GatherPlants
while node ~= nil do
  local job = node.item
  if job ~= nil and job.job_type == GP then
    jparts[#jparts+1] = job.id .. ',' .. job.pos.x .. ',' .. job.pos.y
  end
  node = node.next
end
result = {tick = df.global.world.frame_counter, year_tick = df.global.cur_year_tick, paused = df.global.pause_state, n = n, plants_s = table.concat(parts, ';'), jobs_s = table.concat(jparts, ';')}
dfh_print(result)
"""

STATE_CHUNK = """
result = {
  tick = df.global.world.frame_counter,
  year = df.global.cur_year,
  year_tick = df.global.cur_year_tick,
  paused = df.global.pause_state,
}
dfh_print(result)
"""


def log(msg: str) -> None:
    line = f"{time.strftime('%H:%M:%S')} {msg}"
    print(line, flush=True)
    with open(OUT_LOG, "a") as f:
        f.write(line + "\n")


def _retry(fn, attempts=4):
    last = None
    for i in range(attempts):
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001 - retried, then raised
            last = exc
            print(f"  rpc retry {i + 1}/{attempts}: {exc!r:.120}",
                  flush=True)
            time.sleep(2.0)
    raise last


def _run_inline(client, chunk, timeout=60.0):
    code = (actions._LUA_DIR / "json.lua").read_text() \
        + "\nPARAMS = {}\n" + chunk
    return _retry(lambda: client.run_lua_json(code, timeout=timeout))


def _run_params(client, chunk_tmpl, params, timeout=60.0):
    code = (actions._LUA_DIR / "json.lua").read_text() \
        + "\nPARAMS = " + actions._lua_literal(params) + "\n" \
        + chunk_tmpl
    return _retry(lambda: client.run_lua_json(code, timeout=timeout))


def _helper(client, name, params, timeout=120.0):
    return _retry(lambda: actions._run_helper(client, name, params,
                                              timeout=timeout))


def _pause(client):
    actions.set_paused(client, True, send_space=False)


def _unpause(client):
    # Harness-standard burst unpause (what _wait_for_paused uses):
    # the VG-46 guard proves no modal can be up before the
    # post-load Space recovery may fire; a modal fails loudly.
    actions.unpause_with_guard(client)


def _parse_jobs(jobs_s: str):
    """'id,x,y;...' -> list of (id, (x, y, 65))."""
    out = []
    if not jobs_s:
        return out
    for tok in jobs_s.split(";"):
        jid, x, y = tok.split(",")
        out.append((int(jid), (int(x), int(y), Z)))
    return out


def _parse_plants(plants_s: str):
    """'x,y,marked,dead;...' -> dict (x, y, 65) -> (marked, dead)."""
    out = {}
    if not plants_s:
        return out
    for tok in plants_s.split(";"):
        x, y, m, d = tok.split(",")
        out[(int(x), int(y), Z)] = (m == "1", d == "1")
    return out


def main() -> int:
    OUT_LOG.write_text("")
    client = DFHackClient(port=RPC_PORT)
    st0 = _run_inline(client, STATE_CHUNK)
    log(f"START state={st0}")
    if not st0.get("paused"):
        log("START game not paused; pausing")
        _pause(client)
    yt0 = st0["year_tick"]
    log(f"START year_tick={yt0} ticks_to_boundary={BOUNDARY - yt0}")

    census = _helper(client, "probe_plants.lua", RECT)
    total = census["total"]
    dead_n = sum(1 for p in census["plants"] if p.get("dead") is True)
    marked_n = census["marked"]
    log(f"CENSUS total={total} dead={dead_n} live={total - dead_n} "
        f"marked_before={marked_n}")

    mark = _helper(client, "act_plants.lua",
                   dict(RECT, mark=True))
    changed = mark.get("changed") or []
    already = mark.get("already") or []
    log(f"MARK found={mark.get('found')} changed={len(changed)} "
        f"already={len(already)}")
    actions._flag_process_dig(client)

    after = _helper(client, "probe_plants.lua", RECT)
    after_by_pos = {tuple(p["pos"]): p for p in after["plants"]}
    changed_pos = {tuple(c["pos"]) for c in changed
                   if isinstance(c, dict)
                   and isinstance(c.get("pos"), list)}
    watched_dead = sorted(
        p for p in changed_pos
        if after_by_pos.get(p, {}).get("dead") is True)
    watched_live = sorted(
        p for p in changed_pos
        if after_by_pos.get(p, {}).get("dead") is not True)
    log(f"WATCHED dead={len(watched_dead)} live={len(watched_live)} "
        f"(changed positions only; stale already-marked excluded)")
    dead_set = set(watched_dead)
    live_set = set(watched_live)

    fast0 = _run_params(
        client, FAST_CHUNK_TMPL,
        {"dead_s": ";".join(f"{x},{y}" for x, y, _ in watched_dead)})
    pre_ids = {jid for jid, _ in _parse_jobs(fast0.get("jobs_s") or "")}
    log(f"PRE-JOBS count={len(pre_ids)} "
        f"(ids excluded from fresh-job detection)")

    events: list[dict] = []
    job_consumed_n = 0
    # Per watched shrub: last seen (present, marked, dead).
    last: dict[tuple, tuple] = {}
    for p in changed_pos:
        q = after_by_pos.get(p)
        last[p] = (q is not None,
                   bool(q and q.get("marked")),
                   bool(q and q.get("dead") is True))
    # Jobs seen at watched tiles: pos -> set of ids ever seen.
    jobs_seen: dict[tuple, set] = {}
    jobs_first_tick: dict[tuple, int] = {}
    boundary_logged = False
    sterile_logged = False
    aborted = ""
    t_start = time.monotonic()
    it = 0
    yt = yt0
    last_yt = yt0
    stuck_rounds = 0

    def absorb_jobs(jobs_s, yt_now):
        for jid, pos in _parse_jobs(jobs_s or ""):
            if jid in pre_ids:
                continue
            if pos not in dead_set and pos not in live_set:
                continue
            if jid not in jobs_seen.setdefault(pos, set()):
                jobs_seen[pos].add(jid)
                jobs_first_tick[(pos, jid)] = yt_now
                if pos in dead_set:
                    msg = (f"JOB-AT-DEAD-TILE pos={list(pos)} id={jid} "
                           f"year_tick={yt_now}")
                    log("EVENT " + msg)
                    events.append({"kind": "job_at_dead_tile",
                                   "pos": list(pos), "id": jid,
                                   "year_tick": yt_now})
            else:
                jobs_seen[pos].add(jid)

    def absorb_plants(now_by_pos, yt_now, *, phase: str,
                      positions):
        """Record transitions for `positions` only.

        FAST polls carry dead shrubs only — live shrubs keep their
        previous `last` entry (no transition is recorded for them
        on fast polls); the full poll every 10th iteration
        refreshes them. Passing the subset explicitly is what
        stops a fast poll marking every live shrub vanished.
        """
        nonlocal job_consumed_n
        for pos in sorted(positions):
            q = now_by_pos.get(pos)
            present = q is not None
            marked, dead = q if q is not None else (False, False)
            prev_present, prev_marked, prev_dead = last[pos]
            if prev_present and present and prev_marked and not marked:
                seen_here = sorted(jobs_seen.get(pos, []))
                kind = "dead" if dead else "live"
                if seen_here:
                    job_consumed_n += 1
                else:
                    # Candidate: mark gone, no job ever seen here.
                    # M5: re-probe twice at once before believing it.
                    if pos in dead_set:
                        r1 = _run_params(
                            client, FAST_CHUNK_TMPL,
                            {"dead_s": f"{pos[0]},{pos[1]}"})
                        d1 = _parse_plants(r1.get("dead_s") or "")
                        r2 = _run_params(
                            client, FAST_CHUNK_TMPL,
                            {"dead_s": f"{pos[0]},{pos[1]}"})
                        d2 = _parse_plants(r2.get("dead_s") or "")
                        m1 = d1.get(pos, (False, False))[0]
                        m2 = d2.get(pos, (False, False))[0]
                    else:
                        r1 = _run_inline(client, FULL_CHUNK)
                        d1 = _parse_plants(r1.get("plants_s") or "")
                        r2 = _run_inline(client, FULL_CHUNK)
                        d2 = _parse_plants(r2.get("plants_s") or "")
                        m1 = d1.get(pos, (False, False))[0]
                        m2 = d2.get(pos, (False, False))[0]
                    msg = (f"UNMARK-CANDIDATE pos={list(pos)} kind={kind} "
                           f"year_tick={yt_now} "
                           f"reprobe1_marked={m1} reprobe2_marked={m2}")
                    log("EVENT " + msg)
                    events.append({"kind": "unmark_candidate",
                                   "pos": list(pos),
                                   "shrub_kind": kind,
                                   "year_tick": yt_now,
                                   "reprobe1_marked": m1,
                                   "reprobe2_marked": m2})
            if prev_present and not present:
                kind = "dead" if prev_dead else "live"
                msg = (f"VANISH pos={list(pos)} kind={kind} "
                       f"year_tick={yt_now} "
                       f"jobs_seen_here={sorted(jobs_seen.get(pos, []))}")
                log("EVENT " + msg)
                events.append({"kind": "vanish", "pos": list(pos),
                               "shrub_kind": kind, "year_tick": yt_now,
                               "jobs_seen_here": sorted(
                                   jobs_seen.get(pos, []))})
            if present and prev_dead != dead:
                msg = (f"DEAD-FLAG-FLIP pos={list(pos)} "
                       f"{prev_dead}->{dead} year_tick={yt_now}")
                log("EVENT " + msg)
                events.append({"kind": "dead_flag_flip",
                               "pos": list(pos),
                               "from": prev_dead, "to": dead,
                               "year_tick": yt_now})
            last[pos] = (present, marked, dead)

    def absorb_boundary(st, phase):
        nonlocal boundary_logged
        yt_now = st["year_tick"]
        if yt_now >= BOUNDARY and not boundary_logged:
            boundary_logged = True
            log(f"BOUNDARY crossed: year_tick={yt_now} "
                f"tick={st.get('tick')} phase={phase}")
            events.append({"kind": "boundary", "year_tick": yt_now,
                           "tick": st.get("tick"), "phase": phase})
        return yt_now

    def fast_poll():
        return _run_params(
            client, FAST_CHUNK_TMPL,
            {"dead_s": ";".join(f"{x},{y}"
                                for x, y, _ in watched_dead)})

    def full_poll():
        return _run_inline(client, FULL_CHUNK)

    def burst_cycle(phase: str, wall_deadline: float) -> bool:
        """One burst iteration. Returns False to stop the phase."""
        nonlocal it, yt, last_yt, stuck_rounds, sterile_logged
        it += 1
        if time.monotonic() > wall_deadline or yt >= END_TICK:
            return False
        if not actions.get_paused(client):
            _pause(client)
        if it % FULL_EVERY == 1:
            r = full_poll()
            yt = absorb_boundary(r, phase)
            absorb_jobs(r.get("jobs_s"), yt)
            absorb_plants(_parse_plants(r.get("plants_s") or ""),
                          yt, phase=phase, positions=changed_pos)
        else:
            r = fast_poll()
            yt = absorb_boundary(r, phase)
            absorb_jobs(r.get("jobs_s"), yt)
            absorb_plants(_parse_plants(r.get("dead_s") or ""),
                          yt, phase=phase, positions=dead_set)
        if yt == last_yt:
            stuck_rounds += 1
        else:
            stuck_rounds = 0
        last_yt = yt
        if stuck_rounds >= 10:
            raise RuntimeError(
                f"tick stuck at {yt} for 10 polls; game not advancing")
        if it == 1:
            log(f"FIRST-POLL year_tick={yt} "
                f"dead_seen={r.get('dn', r.get('n'))}")
        if it % 120 == 0:
            wall = time.monotonic() - t_start
            marked_dead = sum(
                1 for pos in watched_dead if last[pos][0] and last[pos][1])
            marked_live = sum(
                1 for pos in watched_live if last[pos][0] and last[pos][1])
            log(f"PROGRESS it={it} wall={wall:.0f}s year_tick={yt} "
                f"watched_dead_marked={marked_dead}/{len(watched_dead)} "
                f"watched_live_marked={marked_live}/{len(watched_live)} "
                f"events={len(events)} job_consumed={job_consumed_n}")
        if not sterile_logged and time.monotonic() - t_start > 60:
            sterile_logged = True
            sterile = [pos for pos in watched_live
                       if last[pos][0] and last[pos][1]
                       and not jobs_seen.get(pos)]
            log(f"STERILE-SNAPSHOT live_still_marked_no_job="
                f"{len(sterile)} of {len(watched_live)} "
                f"(sibling-track 'sterile live shrub' re-measure)")
            events.append({"kind": "sterile_snapshot",
                           "sterile_live_n": len(sterile),
                           "watched_live_n": len(watched_live)})
        _unpause(client)
        time.sleep(BURST_S)
        _pause(client)
        return True

    # Phase 1: high-frequency watch.
    try:
        while burst_cycle("phase1-highfreq",
                           t_start + WALL_BUDGET_S):
            pass
    except Exception as exc:  # noqa: BLE001 - abort whole run loudly
        aborted = f"phase1: {exc!r}"
        log(f"ABORT {aborted}; game left paused")

    # Phase 2 (only if not aborted and boundary not crossed):
    # fast-forward with long bursts, tick reads only.
    if not aborted and yt < BOUNDARY:
        log(f"PHASE2 fast-forward to {BOUNDARY - 300} "
            f"(year_tick now {yt})")
        try:
            while yt < BOUNDARY - 300:
                _unpause(client)
                time.sleep(5.0)
                _pause(client)
                st = _run_inline(client, STATE_CHUNK)
                yt = st["year_tick"]
                log(f"PHASE2 year_tick={yt}")
        except Exception as exc:  # noqa: BLE001
            aborted = f"phase2: {exc!r}"
            log(f"ABORT {aborted}; game left paused")

    # Phase 3 (only if not aborted): high-frequency across boundary.
    if not aborted and yt < END_TICK:
        log("PHASE3 high-frequency watch across the boundary (5 min)")
        try:
            while burst_cycle("phase3-highfreq",
                               time.monotonic() + 300):
                pass
        except Exception as exc:  # noqa: BLE001
            aborted = f"phase3: {exc!r}"
            log(f"ABORT {aborted}; game left paused")

    # Final census, game left paused.
    try:
        if not actions.get_paused(client):
            _pause(client)
    except Exception:  # noqa: BLE001 - best effort, already logged
        pass
    fin = _helper(client, "probe_plants.lua", RECT)
    fin_by_pos = {tuple(p["pos"]): p for p in fin["plants"]}
    fin_dead_marked = sum(
        1 for pos in watched_dead
        if fin_by_pos.get(pos, {}).get("marked") is True)
    fin_live_marked = sum(
        1 for pos in watched_live
        if fin_by_pos.get(pos, {}).get("marked") is True)
    fin_fast = fast_poll()
    fin_jobs = _parse_jobs(fin_fast.get("jobs_s") or "")
    stf = _run_inline(client, STATE_CHUNK)
    wall_total = time.monotonic() - t_start
    log(f"END iterations={it} wall={wall_total:.0f}s "
        f"year_tick={stf['year_tick']} (advanced "
        f"{stf['year_tick'] - yt0}) boundary_crossed={boundary_logged} "
        f"final_watched_dead_marked={fin_dead_marked}/{len(watched_dead)} "
        f"final_watched_live_marked={fin_live_marked}/{len(watched_live)} "
        f"final_jobs={len(fin_jobs)} events={len(events)} "
        f"job_consumed={job_consumed_n} aborted={aborted!r}")
    result = {
        "save": "gen2-region7-00332-0-00334-06-21",
        "z": Z, "boundary": BOUNDARY, "end_tick": END_TICK,
        "start_year_tick": yt0, "end_year_tick": stf["year_tick"],
        "wall_s": round(wall_total, 1), "iterations": it,
        "census_total": total, "census_dead": dead_n,
        "census_marked_before": marked_n,
        "marked_changed": len(changed), "marked_already": len(already),
        "watched_dead": len(watched_dead),
        "watched_live": len(watched_live),
        "pre_existing_job_ids": len(pre_ids),
        "final_watched_dead_marked": fin_dead_marked,
        "final_watched_live_marked": fin_live_marked,
        "final_jobs": len(fin_jobs),
        "boundary_crossed": boundary_logged,
        "job_consumed_unmarks": job_consumed_n,
        "aborted": aborted,
        "events": events,
    }
    OUT_JSON.write_text(json.dumps(result, indent=2) + "\n")
    log(f"WROTE {OUT_JSON}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
