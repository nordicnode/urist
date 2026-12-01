# INTEGRATION.md — VG-53 gather-box diagnostic: one journal row from _derive_gather_box

Branch: `track/vg53-gather-box-diag`, base `origin/main` `812f9ac`.
Offline track only — no live game touched, no live proof run. This
section is self-contained; the coordinator moves it to
`docs/integrations/INTEGRATION-VG53-GATHER-DIAG.md` at merge time.

## The symptom

On the scratch fort (Udibendok, region5), the planner never sees a
gather box (`gather=None`), so VG-53's held logs fire (12 so far)
and 0 `designate_gather` decisions have ever executed — while a
live shrub census (dfhack-run, summer 240) shows 2236 shrubs at
z50, 1000 brewable, 1000 unmarked brewable, and the REAL
probe_plants.lua (json.lua prelude + PARAMS + probe, exactly as
`_run_helper` builds it) runs in 681 ms with ok=true, total 2246,
marked 0. The scoring in `_derive_gather_box` (`daemon.py:3658`)
is sound on paper, the wiring (`planner.tick` passes
`gather_box=self._derive_gather_box(state)`, `daemon.py:2033`) is
correct, and the anchor should be z50. What is NOT observed live:
what `_ground_levels` actually returns, and what
`_derive_gather_box` actually returns per tick. The areas table in
the scratch world.db is EMPTY (in-memory cache only), so the levels
cannot be read from the DB. (Coordinator log 2026-12-01 ~20:33 UTC,
"GATHER-BOX INVESTIGATION".)

## The change (diagnostic only — no behavior change, no fix)

All in `src/dfagent_harness/daemon.py` (+ tests). No planner,
materials, action, or Lua change; the derivation's return value is
unchanged on every path.

### 1. `_log_gather_box_diag(levels, centre, outcomes, box)` (new)

One journal row per `_derive_gather_box` call, kind
`gather_box_diag`, via the existing `journal.log_event` mechanism
(the same call shape as the `watcher_gap` / `loop_blocked` rows).
The detail carries:

- `levels=[...]` — the candidate levels list from `_ground_levels`
  (placement_anchor's modal-building-z first, areas' surface_z
  second, or the min-citizen-z fallback).
- `centre=(x, y)` (or `None`) — the fort centre used for the
  distance tie-break.
- One segment per probed level: `z<level>: ok=<flag> total=<n>
  unmarked=<n> brewable_unmarked=<n>` — the ok flag straight from
  the probe dict, and the counts from the entries the derivation
  itself validated (pos 3 ints, `marked` a bool, `pos[2]` ==
  the probed level). `total` is the validated-entry count at that
  level, `unmarked` the unmarked subset, `brewable_unmarked` the
  unmarked brewable subset — the exact population the scoring
  loop sees. No extra probes: the row logs only what the
  derivation already computed.
- Or, when the probe raised: `z<level>: error=<ExceptionKind>`
  (the exception type name, e.g. `RuntimeError`).
- `box=(x0, y0, z, x1, y1, z)` or `box=None` — the returned box.

The row fires on every derivation, including the early return
(no levels and no citizens to fall back on: `levels=[] centre=None;
box=None`), and including the all-probes-failed case. The whole
write is wrapped in try/except, so a logging failure can never
kill the tick; the tick column is the planner tick count when
available, else NULL.

Example rows (from the offline tests):

```
levels=[175] centre=(97, 97); z175: ok=True total=11 unmarked=9 brewable_unmarked=9; box=(95, 95, 175, 105, 105, 175)
levels=[175] centre=(97, 97); z175: ok=True total=2 unmarked=2 brewable_unmarked=0; box=None
levels=[175] centre=(97, 97); z175: error=RuntimeError; box=None
```

### 2. `_derive_gather_box` — outcome recording only

- An `outcomes: list[str]` accumulates one segment per probed
  level; the exception branch (previously a bare `continue`) now
  records the exception kind before continuing.
- A `total` counter increments per validated entry at the probed
  level (the scoring loop's own `total` is a per-anchor window
  count reassigned inside that loop, after the segment is
  recorded — the segment reads the counter first, so the two uses
  do not interfere).
- The single exit computes `box`, logs the row, and returns it;
  the no-levels/no-citizens early return logs first, then returns
  None as before.

## Tests

`tests/test_daemon.py`, new class `GatherBoxDiagTests` (4 tests):

- Box returned: the richest-cluster fixture → box
  `(95, 95, 175, 105, 105, 175)` and exactly one
  `gather_box_diag` row whose detail carries `levels=[175]`,
  `z175: ok=True total=11 unmarked=9 brewable_unmarked=9`, and
  the box.
- No brewable: 2 unmarked non-brewable shrubs → box None, one
  row, `z175: ok=True total=2 unmarked=2 brewable_unmarked=0`,
  `box=None`.
- Probe raises (`RuntimeError`): box None, one row,
  `z175: error=RuntimeError`, `box=None` — the derivation still
  returns None instead of propagating.
- Logging failure never kills the derivation: `journal.log_event`
  replaced with a raising mock → the box is still returned.

Rows are read back from the test journal.db directly
(`SELECT kind, detail FROM daemon_events WHERE kind =
'gather_box_diag'`), the same pattern as the existing
`quicksave_skipped` row assertions in `test_daemon.py`.

Pre-existing tests that pin the derivation (unchanged, still
passing): all 7 `GatherBoxTests` (richest cluster wins,
fully-marked None, no-brewable None, malformed entries skipped,
no-areas anchor, both-levels richest wins, no-positions None).

## Verification (offline, this worktree)

- Full offline suite (AGENTS.md invocation, final tree):
  **3792 passed, 2 skipped, 13 deselected, 848 subtests passed**
  (2 min 41 s). The +4 tests over the 812f9ac baseline (3788
  passed, 2 skipped, 13 deselected, 848 subtests — verified by
  collect-only on the stashed tree: 3790 collected vs 3794 with
  the change) are this track's `GatherBoxDiagTests`; subtests
  unchanged (no new subtest tables).
- `ruff check` on touched files: clean (ruff 0.17.6).
  (`ruff format --check` is not the repo gate — it also fails on
  untouched base files.)

## Live-proof bar (NOT run — for the coordinator)

Deploy on the scratch daemon and read the `gather_box_diag` rows
in the scratch journal:

1. One `gather_box_diag` row per planner tick (same cadence as the
   VG-53 held logs), with the tick column matching the tick.
2. Read the live values the investigation needs: what `levels`
   actually is on Udibendok (is z50 in it at all, and first?),
   what `centre` is, and the per-level `ok/total/unmarked/
   brewable_unmarked` — then name which None-cause holds:
   no levels, probe error, probe ok but zero shrubs, shrubs but
   zero unmarked brewable, or a box that the planner never sees
   for another reason.
3. If a box appears in a row while the held logs keep firing,
   that is itself a finding (the box exists but the planner-side
   path drops it) — report it, do not fix it here.
4. Regression: the scratch daemon ticks normally on the deployed
   code (new decision ids advance; no new `daemon_error` rows
   attributable to the row; the VG-53 held logs keep their shape).

## What this does NOT do / known limitations

- Does not fix the gather box. Whatever the rows show, the fix is
  a separate track after the live reading.
- Does not log the raw probe plant count — `total` counts only
  entries that pass the derivation's own validation. If the probe
  returned entries the validator rejects (bad pos, non-bool
  marked), they are invisible in `total`; the gap would show as
  `total` far below the census (2246) with no error segment.
  The malformed-entries test pins that the validator skips such
  entries rather than crashing.
- Does not record the probe's `ok` flag when `_run_helper` returns
  a non-dict (the derivation itself would raise on
  `probe.get("plants")` before the segment is built — pre-existing
  behavior, unchanged here; the row would be absent for that tick
  rather than naming the shape).
- Does not record which level the winning box came from beyond
  the box tuple itself (the box's z is the level).
- One row per tick while the block persists (like the dig-HELD
  precedent) — noisier than a once-per-change note, but the row
  is the record the coordinator reads, and silence was the bug.
- Hypothesis (NOT a finding — recorded only so the fix track can
  check it against the live rows): the most likely live shape,
  given the census and the 681 ms probe, is `levels` missing z50
  or ordered with another level first — e.g. placement_anchor
  returning a non-surface z (the modal building z on a fort whose
  buildings sit below the surface, or the areas' surface_z pinned
  wrong by the sliding unit_history window, the LP-10 shape) —
  so the probe runs at a level with no shrubs and the z50 shrubs
  are never probed. The rows will confirm or kill this in one
  tick: if `levels` contains 50 and the z50 segment shows
  `brewable_unmarked=1000`, the hypothesis is dead and the cause
  is downstream of the probe.
