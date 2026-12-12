# PROOF — LP-25 Store/bus-journal voiding (2026-12-12)

Branch `track/lp25-void` from main `0c1128c`. VM only; Mikey's
computer untouched. Main fort Zokunthob (:99 / RPC 5000 / HTTP
8766) never touched by this track — it was listening before
bringup and after the first teardown; a VM replacement during
the final proof leg killed every process on the VM (main
included, supervisor inactive after) — recovery is the
coordinator's, not this track's. Clean-machine clone untouched.

Verdict: **bar met; LP-25 closable pending coordinator gate.**
Store and bus-journal residue past the rewound clock is voided
on the rewind path (poller, tick and start halves), scoped so
the ancestor timeline survives, proven live on scratch.

## Bar

Gap register LP-25: after a rewind void (LP-24) the Store
(`world.db`) and bus journal (`events.jsonl`) still hold run-A
samples/events for the voided span; unverified whether run-A
facts leak into a re-reached day's diary entry. Proof bar:
re-reached day contains no run-A fact, or Store/journal are
voided/scoped on the same rewind path. R2-23 residual named
the same hole ("Store history is kept on purpose (LP-25 is
the separate Store/bus-journal residue row)").

Pre-fix state, verified in code: the Store timeline was
cleared only by `sample_daily_days` on a planner tick
(`clear_timeline`, all-or-nothing — pre-rewind history wiped
too, and never while the loop was paused); the bus journal
was never voided at all, and the restart seeds
(known arrivals / known completed jobs / ghost names), the
death backfill and the day-events feed all read it raw.

## Fix (root cause)

1. **Store scoped void** (`store.py::void_after` /
   `has_future_residue`): rows dated past the rewound
   absolute tick are deleted (trends, unit_history, deaths,
   buildings first seen in the span, job_first_seen); a
   spanning building's `last_seen_tick` clamps to the tick;
   rows at/before stay (ancestor history is the year tier's
   evidence). Single-row caches with year-local ticks
   (snapshots, areas, survey) and cumulative job_accounting
   clear whole and re-derive/re-seed. Tick indexes added so
   the per-tick residue probe does not full-scan.
2. **Bus void** (`events.py::void_bus_journal`,
   `EventBus.void_after`): journal rows dated past the tick
   are removed by atomic rewrite (kept/malformed/no-clock
   rows verbatim); ring and dedup keys prune with the file,
   so a genuine `unit_death:{uid}` in the rewound timeline
   publishes again. A `timeline_void` marker stamped at the
   rewound clock takes the next seq — seq is never reused
   across the void or the next restart. Journal appends now
   ride the bus lock (seq/ring/file move together).
3. **Daemon wiring** (`_check_rewind_from_status`): residue
   past the clock is itself proof of a rewind (restart after
   the diary/season future was already voided, diary off,
   no backward-clock memory). Store probe every check; bus
   file scanned on the first check of a run, any proven
   rewind, or ring/store residue. Derived memory prunes
   with the files: recent events, recorded-death ids whose
   rows were voided, refuted pairs in the span, ghost names
   re-seeded from the voided journal. Detector restart
   seeds re-base on the rewound state in
   `reset_for_rewind` (present wildlife stays known; run-A
   arrivals/completions are forgotten). The `rewind_void`
   journal row names Store counts + bus rows voided.
4. `docs/DAEMON.md` rewind section updated (it said "The
   Store's history is never cleared").

Residuals, stated plainly: the watcher log
(`dfh-events.jsonl`, DF dir, shared across forts, rows carry
no fort identity) and `journal.db` (append-only decision
audit) are not voided — a re-reached day's feed can still
read run-A watcher completions/reports and run-A decisions
from those two. Pre-LP-14 Store rows (bare year_ticks, year
unrecorded) and bus rows with malformed/no clock prove no
future and are kept. Subscribers that already saw a voided
bus row cannot unsee it; the marker is their signal.

Tests (`tests/test_rewind_lp25.py`, live-grounded fixtures:
year 125, rewound tick 101323 / abs 50501323, run A 113546 /
50513546, units 5488/5489/5492): scoped Store void +
ancestor preservation + building clamp + malformed-tick
table, bus journal void + marker seq + dedup reuse + restart
seq, residue-only daemon trigger, forward-run no-op,
idempotent second check, re-reached-day feed clean
(`read_day_events`), detector seed re-base.

## Live scratch proof (`run-fixed.log`, `summary.json`)

Own stack: Xvfb :135, DFHack RPC 5035, daemon HTTP 8835, DF
copy `scratch/lp25-void/df`, save `lp25-clean` (fresh clean
base, 125-04-01 tick 101323, 7 citizens), daemon loop paused
at start, diary off, decider `rule`. Drivers `bringup.py` /
`run_proof.py` / `common.py` here; stack recorded at every
bringup/reload/restart (`stack.json`).

- A0 ancestor tick: trend sample at abs 50501323, bus 31 rows.
- A run A: advance to tick 107494 + one tick. Real residue:
  trends_future 25, unit_history_future 35, deaths_future 8,
  building_future 2, job_first_seen_future 1, bus_future 25
  (dwarf_distress, job_completed, new_arrival, report,
  unit_death), bus max seq 56.
- B reload pristine, daemon up, loop paused, no planner
  tick: poller voided everything — all future counts 0,
  ancestor trend tick 50501323 preserved, bus_future 0,
  `timeline_void` marker seq 57 (removed 25), journal
  `rewind_void` id 66 naming building_history=1,
  building_history_clamped=1, deaths=8, job_accounting=2,
  job_first_seen=1, snapshots=28, trends=25,
  unit_history=35, bus rows 25. Run-A day (103200) feed:
  has_events False. Status tick 101323.
- C one tick: ancestor sample survives sampling (no
  clear_timeline wipe), snapshot tick 101323.
- D start-half: seeded future Store/bus rows (disclosed
  fixture, abs 50508523, bus seq 157) + daemon restart loop
  paused: start check voided them before any tick (marker
  seq 158, journal row naming deaths=1, trends=1, bus 1).
- E re-reach: advance to tick 107980 (past run-A 107494) +
  tick. A VM replacement killed the driver during the E
  tick wait, after the advance completed and every B/C/D
  check had passed; E was verified from the preserved
  state dir: 30 bus rows dated in the span, seq 59–183,
  zero stale (seq ≤ 57 B marker). `summary.json` records
  this; the first full run (`run-prefix.log`, same B/C/D
  passes) failed only the driver's own E stale definition
  (a post-rewind seq-58 row dated 101979 counted stale) —
  driver fixed, rerun is the run above.

## Uniform bar

- Live: above, real game, real reload mechanics, scratch
  only.
- Offline suite (exact AGENTS.md invocation, main
  checkout's .venv): 8422 passed, 2 skipped, 13 deselected,
  1941 subtests; 8 failed, all
  test_install_supervisor.py::TestInstallSupervisorStep2 —
  the known worktree-env failures (same file: 10 passed in
  the main checkout, verified this track).
- Ruff: clean (`src/`, `tests/test_rewind_lp25.py`,
  `proof/lp25-void/`).
- Self-review: diff re-read as critic before commit;
  malformed clocks/ticks fail closed (void nothing);
  each void side fails safe and retries next check; no new
  endpoints; seq monotonic across void + restart pinned by
  test; accounting reset re-seeds from the rewound baseline
  (live: job_accounting back to 2 types after the void).

## Teardown

Final stack (Xvfb 40981, DF 41370, daemon 41612) was killed
by the VM replacement; `teardown_scratch.py teardown` rc 0
("stack 'lp25-void' is DOWN (all pids gone, ports free)"),
`check` rc 0 DOWN, ports 5035/8835 free, no X sockets. The
first run's stack was torn down the same way (rc 0 + check
rc 0) before the rerun, with main 5000/8766 still listening.

LP-25 closable on the uniform bar pending coordinator gate.
No merge/push/deploy by this track.
