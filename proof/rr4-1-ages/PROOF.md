# rr4-1-ages — deferred ages + loop memory survive daemon restart

Branch `track/rr4-1-ages` off origin/main `ebf040f`. VM only;
live fort untouched. Scratch stack :176 / RPC 5076 / HTTP 8876,
own DF copy under `scratch/rr4-1/df`, save `brew-warn-base`
(1050-12-18, abs tick 423751170, paused). Stack file:
`~/workspace/df-agent-harness/scratch/rr4-1/stack.json`.
Log: `~/workspace/df-agent-harness/scratch/rr4-1/live-proof.log`.
Drivers: `bringup.py`, `live_proof.py` in this dir.

## The gap

THR-B's starved tier needs ≥10000 game ticks of deferral, but
`_deferred_first_seen` was per daemon run: every restart reset
ages to 0 and re-starved an aged decision (live journal:
needs:craft age 26544 id 971, no starved row since — ages reset
on restart, thr-b-live-obs). Same family: `loop_block_history`
read only the newest 1000 events (a still-open block older than
the window vanished on restart) and `craft_futility_history`
read the OLDEST 200 (`ORDER BY id ASC LIMIT 200` — past 200
marker rows a fresh engagement was never read at all).

## The fix (planner.py, journal-replay like outcome bans)

- `Journal.deferred_history()` + `rebuild_deferred_first_seen()`:
  Planner construction rebuilds `_deferred_first_seen` (and the
  republished deferred queue) from the journal's still-open
  deferred episodes — latest-batch deferred rows, first-seen =
  abs_tick − journalled `detail.age_ticks`. An episode closed
  by a later batch (goal absent or executed — matching tick()'s
  in-memory prune) or a later non-deferred row never
  resurrects. Malformed age reads as 0, never a promotion.
- Rewind-safe: `_prune_rebuilt_deferred` settles rebuilt ages
  against the live absolute clock before decide() on the first
  tick; a restart onto a save rewound past the last deferral
  drops exactly that age and journals `deferred_age_cleared`
  (naming the deferred row id) so later restarts stay closed.
- `loop_block_history` / `craft_futility_history`: newest
  window PLUS the opener of every still-open block however old
  (the outcome_history RR3-10 shape; shared `_loop_block_key`
  parse so history and rebuild cannot disagree). Cleared blocks
  never resurrect.

## Live scratch proof (real daemon restart)

Real daemon (external decider, decisions submitted via
POST /v1/decider/decision, loop resumed/paused per leg),
production collect/merge/sort/budgets/act()/journal path.
Disclosed staging: the pre-existing deferral history is seeded
into the journal before daemon 1 (needs:craft deferred age
26544 — the live journal's actual age; production:aged-cage
age 15000; one loop_blocked event) instead of advancing the
scratch game ~26k ticks under deferral. Everything after the
seed is real.

- LEG1 (daemon 1, pid 97679): fresh P1 barrel + craft(26544) +
  aged-cage(15000) + blocked-barrel → needs:craft executed
  (journal #6, MakeCrafts job 1438 at Craftsdwarfs #10),
  aged-cage re-deferred at age exactly 15000 (#3), fresh-1
  deferred age 0 (#4). Daemon 1 rebuilt the ages at
  construction; pre-fix craft would defer at age 0.
- Daemon 1 SIGKILLed (crash restart, the VM-replacement shape;
  journal rows commit per write). Daemon 2 (pid 98179, fresh
  process, same state dir) started.
- LEG2 (daemon 2): fresh P1 + aged-cage + blocked-barrel →
  production:aged-cage executed (#7, make_cage job 1449 at
  Carpenters #3, tick 391394), fresh-2 deferred (#8). The age
  survived the restart; pre-fix aged-cage defers at age 0
  behind the fresh P1. (The leg's pause request timed out
  client-side at 30 s under load after the rows landed; loop
  paused manually, no extra tick ran — max decision id stayed
  leg 2's. Driver timeout raised to 120 s and blocked-barrel
  given distinct kwargs after validation deduped it against
  fresh-1 in legs 1–2.)
- LEG3 (daemon 2, via the driver's own run_leg): blocked-barrel
  P1 + fresh cage P1 → production:blocked-barrel journalled
  "blocked" (#11), fresh-3 executed (#12, job 1470). Loop
  memory survived both daemon starts.
- First stack attempt (df 97026) was torn down and re-run clean
  after leg-1 actions were rejected for bare building ids
  (model path wants typed `bldg_<id>`); no proof rows from that
  attempt are cited.

## Tests / suite / teardown

- New `tests/test_rr4_1_restart_memory.py` (11 tests):
  aged deferral survives Planner restart + starved sort order,
  closed episodes not resurrected (later batch / same-batch
  non-deferred), rewind prune clears durably, confirm leg,
  malformed-row table, open loop block buried under 1200 events,
  cleared block not resurrected, craft engagement past oldest-200,
  open craft block buried under marker filler, cleared craft
  block not resurrected. Fixtures are live shapes (needs:craft
  age 26544, craft-futility detail).
- Full offline suite (exact AGENTS invocation): 9148 passed,
  3 skipped, 13 deselected, 2 failed — both proven not this
  track: `test_live_catalog_size_measured` fails identically
  on a clean origin/main archive (catalog 54311 vs pin 54300,
  pre-existing since the r2-21 remainder3 merge; catalog code
  untouched here), and `test_read_pid_live_daemon_keeps_file`
  passes isolated on this branch (environmental under suite
  load). Ruff clean (src/ + new tests + proof drivers).
- Teardown: daemon pid 98179 SIGTERM exited gracefully, df pid
  97608 SIGKILLed, xvfb pid 97589 SIGTERM exited, stack DOWN
  (all pids gone, ports free), teardown rc=0,
  `teardown_scratch.py check` rc=0. First stack (daemon 97093 /
  df 97026 / xvfb 97012) likewise torn down rc=0/check rc=0.
