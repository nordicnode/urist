# PROOF — THR-E/THR-B post-deploy journal-field + deferred-tick snapshot proof (2026-12-12)

Branch `track/thr-eb` from main `c1e04d8`. VM only. Proof-only:
no code change, no defect found. No DF, daemon, or scratch stack
was started by this track (nothing to record or tear down). The
live Zokunthob fort (:99/5000/8766) was read only: journal.db
opened `mode=ro` throughout, one `/v1/health` check, and exactly
ONE `GET /v1/snapshot` (cached path, `fresh=false`, no
`?fresh=1` — no collect, no pause/mutate/restart). The daemon
restarted on its own at 14:32:09 UTC (pid 23641, another track's
deploy) before the watch began; the fort reloaded at year-tick
59299. Evidence: `watch.txt` (the journal-poll + snapshot-read
log) and `snapshot-extract.json` (target journal row + the
snapshot's workqueue/jobs/blocked/stuck sections) in this dir.

## New journal fields populated live (thr-measure instrumentation)

As of the snapshot read (2026-12-12 15:02:49 UTC), live journal:

- Deferred detail: 38 of 63 deferred rows carry detail (ids
  191–345, first 2026-12-12 11:50:51 UTC; the 25 detail-NULL
  rows predate the deploy). All 38 parse with exactly
  {age_ticks, effective_priority, budget}; budgets 23 other /
  15 survival, and every row's budget matches the survival
  definition (threat P1 or needs P1/P2) recomputed from its
  domain+priority — 0 mismatches.
- tick_timing: 47 rows carry the tick column (ids 1008–1885;
  78 older rows NULL), all 47 with detail game_tick equal to
  the tick column and all of planner_ticks / decisions /
  executed / failed / deferred present. collect_timing: 49
  rows with tick (ids 998–1887).
- Per-tick counts cross-check against the decision rows in
  each tick_timing window: 45/47 exact. The 2 exceptions
  (events 1008, 1148) contain orphan rows from a preceding
  tick that journaled no tick_timing (restart/rewind between
  ticks) — window-method artefact, not a count error; the
  rows at each event's own game tick match its counts.

## Deferred-tick snapshot match (THR-E bar 1, THR-B bar 5 render half)

Watch: polled the journal read-only from 14:34 UTC. Deferred
ticks are sparse post-restart (tick 1 deferred 1, ticks 2–9
deferred 0, tick 10 deferred 1). On tick 10's tick_timing
(event 1885, game tick 106574, decisions 3, executed 2,
deferred 1) the watch waited for the next tick's snapshot
event (1889, tick 109733 — the snapshot recorded before
planner tick 11 renders tick 10's deferred queue), waited
30 s for the HTTP cache, then made the one snapshot read:
200, fresh=false, snapshot_tick 109733, loop_tick 11,
snapshot_age_s 38.2.

Journal deferred row for that tick (the only one):

```
id 345, tick 106574, P4, domain needs, goal_key needs:craft,
"make a wood craft (craft relief)",
detail {"age_ticks": 0, "effective_priority": 4, "budget": "other"}
```

Rendered Work queue in that snapshot, verbatim:

```
Work queue: 1 pending across 1 domains (oldest 0 ticks).
  needs: 1 pending, oldest 0 ticks — make a wood craft (craft relief) (P4)
```

Count (1 = tick_timing deferred 1 = 1 journal row), domain,
item text, priority, and oldest age (0 = age_ticks 0) all
match the journal. THR-E bar (1) deferred counts match
journal: PASS live.

Same snapshot, job-age corroboration (THR-E bar 4 half):
`Jobs: 5 active. By type: Drink2 3 (oldest 0 ticks), Fish 2
(oldest 3159 ticks).` Job ages render, including a nonzero
age. `Blocked: nothing in backoff.` — no blocked job existed
to read an age from; bar (4) already passed live 2026-12-01
(oldest 5519 -> 8524), this is corroboration, not a re-proof
of advancing.

## Ages advancing / aging promotion — NOT evidenced live yet

All 38 detail rows have age_ticks 0 and effective_priority
equal to static priority. Since the deploy, no goal_key has
been deferred on two consecutive planner ticks on Zokunthob
(deferred ticks: 11 of 47 tick_timing rows, never
back-to-back with a shared key; a non-deferred tick clears
the first-seen map, and the 14:32 restart reset it again).
So:

- THR-E bar (2) deferred ages advance: the rendered age
  faithfully matched the journal age (0 = 0), but an age
  greater than 0, advancing, has not been observed live.
  NOT proven; remains the THR-E remainder.
- THR-B bar (2) aged P5 promoted: no row yet shows
  effective_priority below static priority. NOT proven.
- THR-B bar (5) Work queue ages advancing: same remainder
  as THR-E (2). The render half passes (above).

This is an observability-of-opportunity gap, not a defect:
the fields are populated and correct on every row; the fort
simply has not produced a consecutive-tick deferral since
deploy. First journal row with age_ticks > 0 closes the
journal half; a snapshot on such a tick closes the rendered
half (that would be a second snapshot read, outside this
track's one-read allowance).

## THR-B remaining bars, updated with post-deploy data

- Bar (1) non-survival slot fires while survival is full:
  PASS, now exact per-tick (not grouped inference). 5
  tick_timing ticks executed >=2 survival + >=1 other
  (events 1008, 1015, 1056, 1498, 1642); on 1498 (game tick
  35458, 15 deferred) and 1642 (62972, 13 deferred) the
  other-budget item executed while survival items were
  deferred — the exact bar shape.
- Bar (3) P1 threat hold orders first: still NOT proven —
  0 threat-domain rows in the whole live journal. Blocked
  on a threat tick, unchanged.
- Bar (4) no tick >3 executed: PASS exact. All 47
  count-carrying tick_timing rows have executed <= 3
  (dist {0:1, 1:27, 2:14, 3:5}); the frozen-tick grouping
  caveat from thr-measure is gone — these are per-planner-
  tick counts journaled by the daemon.

## Verdicts

- THR-E: NOT closable yet. Bars (1) count match, (3) P12,
  (4) job ages, (5) tick_ms, (6) renders-not-unavailable
  all pass live; bar (2) deferred ages advancing remains,
  blocked only on a consecutive-tick deferral occurring.
- THR-B: NOT closable yet. Bars (1) and (4) pass exact;
  (2) aged promotion, (3) threat ordering, (5) ages
  advancing remain. (2) and (5) share THR-E (2)'s blocker;
  (3) needs a threat tick.

## Verification

- Targeted: test_throughput_measure + step_b + step_e —
  53 passed, 32 subtests.
- Full offline suite (exact AGENTS.md invocation, main
  checkout's .venv): 8,401 passed, 2 skipped, 13 deselected,
  1,941 subtests; 8 failed, all
  `test_install_supervisor.py::TestInstallSupervisorStep2` —
  the same proven worktree-environmental failures
  thr-measure recorded (install preflight refuses in a
  worktree without the live save tree; passes in the main
  checkout). Proof-only diff (this file, watch.txt,
  snapshot-extract.json, HANDOVER entry), so no code path
  changed.
- `ruff check src tests scripts`: clean.
- Self-review: read-only journal (mode=ro) + one cached
  snapshot GET; no mutation, pause, restart, or scratch
  stack; nothing to tear down. No merge, push, or deploy.
