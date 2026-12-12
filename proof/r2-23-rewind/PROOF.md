# PROOF — R2-23 live rewind proof (2026-12-12)

Branch `track/r2-23-rewind` from main `976add5`. VM only; Mikey's
computer untouched. Main fort Zokunthob (:99 / RPC 5000 / HTTP 8766,
DF pid 23269) never touched — verified still listening after every
teardown. Clean-machine clone untouched.

Verdict: **bar met after a root-cause fix; R2-23 closable pending
coordinator gate.** The pre-fix live run exposed the exact hole the
register row named; the fixed run passes every check.

## Bar

Gap register R2-23: "Daemon stale-cache invalidation on reload — no
invalidation mechanism", OPEN, note "Operators must trust
/v1/snapshot, not /v1/status". Register-audit2: "rewind cache drop
merged in trade leg (`8b349fb`, live rehearsal 10/10); register note
is stale; remainder is a named live rewind proof that no
cache/status surface names the voided timeline, then flip."

## Scratch stack

Own ports/display: Xvfb :134, DFHack RPC 5034, daemon HTTP 8834.
DF copy `scratch/r2-23-rewind/df` (rsync of `scratch/m2-embark/df`
excluding `data/save/`, remote-server port rewritten in the copy
only), save `r223-clean` = fresh copy of
`saves-clean/region2-00125-04-01-clean` (loaded paused, year 125
tick 101323, 7 citizens, drink 38). Daemon: this worktree, loop
paused at start, diary off, decider `rule`, poller active (3 s
paused interval, so /v1/status is a live surface). Stack recorded
with `teardown_scratch.py record` at every bringup/reload/restart
(`stack.json` here). Drivers: `bringup.py`, `run_proof.py`,
`common.py` in this dir; logs `run-prefix.log` / `run-fixed.log`,
summaries `summary-prefix.json` / `summary.json`.

Method (both runs): advance run A ≥3600 ticks via advance-clock,
one planner tick to warm caches + HTTP snapshot, seed the run-A
diary/season future directly (disclosed fixture: diary is off on
scratch, so entry `125-04-03` + complete Summer/Autumn 125 records
stand in for what a run-A diary/history would have written), then
reload the pristine save via `reload_fort.py --exact` (DF
kill/relaunch — `load-save` alone refuses outside the title screen,
and kill/relaunch is the production rewind shape) with the daemon
UP and loop PAUSED; capture /v1/status, /v1/snapshot, /v1/health
and journal before any planner tick; then one tick leg; then a
daemon-restart leg (start half).

## Pre-fix run: FAIL — the hole is the paused loop (`run-prefix.log`)

Run A tick 113546 (snapshot_tick 113546, status 113546). Reload to
101323. After >2 poller intervals, loop still paused:

- /v1/status: tick 101323 — correct, the poller follows the fort.
- **/v1/snapshot: 200, fresh=false, snapshot_tick 113546, age
  64.5 s — the void timeline**, inside its 600 s max age. The
  rewind check ran only at daemon start and on planner ticks;
  with the loop paused neither had run.
- /v1/health: `tick_stagnant_last_tick` 50513546 — the void
  absolute tick.
- Journal: **13 spurious `new_arrival` rows** (units 5488, 5489,
  5492, … present in the rewound save, absent from the future
  sample) — the detector diffed the rewound state against the
  future baseline. No `rewind_void` row; diary future still present.
- Tick leg then worked exactly as merged: `rewind_void` journaled
  (diary `125-04-03` + Summer/Autumn 125 voided, caches cleared
  incl. `last_http_snapshot`, `spatial_cache`), snapshot/status
  101323, population 7. Restart leg (start half) also voided
  before any tick. So start+tick halves were proven; the
  daemon-survives-reload paused window was not covered.

## Fix (root cause, not the symptom)

1. **Poller half** (`events.py`): `EventPoller` compares absolute
   ticks between polls; a backward clock (New Year wrap is forward
   in absolute ticks; a malformed clock proves nothing) resets the
   detector and calls `on_clock_rewind(status)` before the state
   is diffed. The daemon wires it to `_check_rewind_from_status`,
   so diary/season voiding + cache drop happen within one poll
   interval of the reload, loop paused or not. A failing callback
   never kills the poll.
2. **Detector reset** (`DiffDetector.reset_for_rewind`): fresh
   baseline next detect (reports/distress/stocks/mandates/moods
   seed silently); arrival records void but announced/present
   units fold into `_known_arrivals` so existing wildlife is not
   re-announced; completed/event-counted job ids void (a void
   completion must not corroborate a reused id). Same fort, so
   restart seeds and activation counters are kept.
3. **Tick-watch clear** (`daemon.py::_invalidate_timeline_caches`):
   `_tw_last_tick`/guard reset and any waiting external decision
   dropped, so /v1/health stops naming the void tick and no
   decision based on the void snapshot survives.
4. `docs/DAEMON.md` rewind section updated (it still said "only
   when something was voided" with the pre-completion cache list).

Tests (live-grounded fixtures: 113546→101323, units 5488/5489/5492,
absolute 50513546): `TestPollerClockRewind` in
`tests/test_rewind_lp24.py` — backward clock resets + calls daemon
with no spurious arrivals, New Year wrap/forward are not rewinds,
malformed clock resets nothing, failing callback does not kill the
poll, rewind clears tick-watch + snapshot. Focused:
`test_rewind_lp24.py` + `test_events.py` 196 passed.

## Fixed run: PASS, all checks (`run-fixed.log`, `summary.json`)

Fresh stack/state/save. Run A tick 107409 (snapshot/status 107409).
Reload to 101323, daemon up, loop paused:

- B immediate: status 101323, snapshot fresh collect tick 101323,
  health last_tick None.
- B after poller: status 101323, snapshot_tick 101323,
  health last_tick None; journal `rewind_void` (id 68) already
  landed — diary `125-04-03` + Summer/Autumn 125 voided, caches
  `placement_cache, sites_cache, trading_cache,
  last_http_snapshot, …`; **zero `new_arrival` rows**; diary
  future gone — all before any planner tick.
- C tick leg: snapshot/status 101323, population 7 = start
  citizens, health last_tick 50501323 (rewound absolute).
- D restart leg: start half voided the re-seeded future before
  any tick (`rewind_void`, cleared caches none — fresh daemon),
  status consistent with direct clock.

Residual, stated plainly: the fingerprint-keyed derivation caches
(`_derive_sites_cache_entry`, `_gather_box_cache_entry`) are not in
the drop list — a gather-box `cache_hit` fired after the rewind
(journal id 69, same box/geography; the key covers jobbed/picked
fingerprints + building count, so a hit means the inputs match the
rewound fort). Blocked-sites/picked-out memories are TTL'd learned
geography, also left. Store history is kept on purpose (LP-25 is
the separate Store/bus-journal residue row). Journal rows from run
A remain append-only history; nothing after the rewind names the
void timeline as current.

## Uniform bar

- Live: above, real game, real reload mechanics, scratch only;
  pre-fix FAIL and fixed PASS on the same driver.
- Offline suite (exact AGENTS.md invocation, main checkout's
  .venv): 8410 passed, 2 skipped, 13 deselected, 1941 subtests; 8 failed, all test_install_supervisor.py::TestInstallSupervisorStep2 — the known worktree-env failures (same file: 10 passed in the main checkout, verified this track).
- Ruff: clean (`src/`, `tests/test_rewind_lp24.py`,
  `proof/r2-23-rewind/`).
- Self-review: diff re-read as critic before commit; malformed
  clocks fail closed via `parse_clock`; callback/reset never
  raise into the poll; no new endpoints; no duplicated blocks
  (reset_for_rewind shares the fort-reset shape deliberately —
  same-fort semantics differ in seeds/counters/known arrivals).

## Teardown

Final stack (Xvfb 35024, DF 35348, daemon 35585):
`teardown_scratch.py teardown` rc 0 — daemon SIGTERM exited, DF
SIGKILLed (cwd verified), Xvfb SIGTERM exited, "stack
'r2-23-rewind' is DOWN (all pids gone, ports free)"; `check` rc 0
DOWN. Ports 5034/8834 free, :134 socket gone (only X99 remains),
main RPC 5000 / daemon 8766 still listening. The pre-fix stack was
torn down the same way (rc 0 + check rc 0) before the fixed rerun.

R2-23 closable on the uniform bar pending coordinator gate.
No merge/push/deploy by this track.
