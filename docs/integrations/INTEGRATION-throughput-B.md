# INTEGRATION — throughput step B: per-domain budgets + aging + tiebreak

Implements Option B from `action-throughput-design.md` §3 (design
§4 step 3), Mikey-approved 2026-11-30. Base: HEAD 6ea843a
(origin/main, throughput step A merged). Track branch:
`track/throughput-step-b`.

## What changed

### Budgets (`planner.py`, `daemon.py`)

- `Planner` now spends slots from two budgets per tick instead of
  one global counter. Survival — threat P1 + needs P1/P2
  (`_is_survival_decision`) — gets `max_actions_per_tick`
  (default 2, unchanged). Everything else — production, nobles,
  expansion, and lower-priority needs/threat — shares
  `max_other_actions_per_tick` (default 1). Effective cap is
  3/tick, but the third slot can only be spent outside survival:
  a low-priority item runs every tick even when survival items
  fire constantly.
- Survival slots keep their existing semantics: blocked goals
  still report `blocked`, failures still back off, and a failed
  action still frees its own budget's slot for the next decision
  in the same tick.
- Config: `DaemonConfig.planner_max_actions` keeps its old name
  and meaning (the survival budget) for backward compatibility —
  a `config.json` written before step B still means the same
  survival cap. `DaemonConfig.planner_other_actions` (default 1)
  is new; `from_dict` ignores unknown keys, so an old config
  file loads with the default. `docs/DAEMON.md` updated.
- Budgets are validated at construction by `_coerce_budget`:
  int (or integral float, e.g. `2.0` from JSON), clamped at 0;
  anything else (string, bool, fractional float, None) raises
  `TypeError` instead of silently capping the tick.

### Aging (`planner.py`)

- **Step E's mechanism is reused, not duplicated.** Step E
  (merged 8f249f7) already added `_deferred_first_seen`
  (goal_key -> absolute game tick first seen deferred) and
  `deferred_queue()` with absolute-tick ages. Step B passes that
  same map plus the tick's absolute clock into `decide()` — no
  second dict, no second clock, no second prune. The map is
  still pruned at end of tick for keys no longer deferred, so a
  re-deferral starts its age over, exactly as step E defined.
- Effective priority = `priority - floor(ticks_deferred / 5)`,
  floored at 1 (`effective_priority`, `AGING_STEP_TICKS = 5`).
  A P5 item deferred 20 ticks runs at effective P1; a P1 item
  never goes below 1. Aging promotes **inside** the fairness
  structure: bucket membership uses the static priority, so an
  aged P5 needs item still spends the non-survival slot — a
  stale farm plot can outrank a fresh bed, never a burning fort.
- The `Decision.priority` field is never rewritten — the sort
  key ages, the journaled priority stays the static rule
  priority (audit truth). Tests pin this.
- Malformed aging input degrades to no aging: a non-dict map, a
  non-int clock, a non-int first-seen entry, or a first-seen
  tick in the future all read as "never deferred" for that
  decision. `decide()` never dies on the aging input.
- Aging state lives in the Planner instance like `_last_failure`;
  a restart resets it (acceptable per the design; LP-6
  persistence would cover it if that lands).

### Tiebreak (`planner.py`)

- `decide()` sorts by `(effective_priority, domain_rank)` where
  `domain_rank` is the explicit order threat: 0, needs: 1,
  production: 2, nobles: 3, expansion: 4 — replacing the
  alphabetical tiebreak that ranked expansion above threat at
  equal priority. The sort lives in `decide()` (the design cited
  `planner.py:1879`; at HEAD 6ea843a it was line 2115).
  Unknown or malformed domains sort after every known domain,
  never raise.
- Verified at the `decide()` level on the fixture fort: a P1
  threat hold now sorts ahead of a P1 still build (alphabetical
  order had the still first).

### Interaction with step A (batch verification, live at 6ea843a)

- Slot accounting composes with batching exactly as the design
  requires: the provisional spend happens on the action's own
  ok (per-bucket now), a batch-verification failure does NOT
  free its slot, and a deferred twin still forces the per-action
  fallback path (the `_interfering_indices` computation over
  the whole decision list is untouched). Both behaviours are
  pinned by tests in `tests/test_throughput_step_b.py`
  (`test_batch_failure_keeps_its_own_budget_slot`,
  `test_failed_action_frees_its_own_budget_slot`).
- No cap raised beyond 3/tick. No parallelised actions. No
  batching without verification. The M1 driver is untouched
  (step D, later, needs a live M1 run — blocked while diary
  writing is off).

## Tests

New file `tests/test_throughput_step_b.py` (28 tests, 32 subtests):
starvation (real `decide()` through `Planner.tick`, mocked
`act()`: a P5 dig behind a permanent P4 carpenter executes by
tick 3 as it ages), tiebreak (P1 threat beats P1 needs at equal
priority), budgets (non-survival slot fires while survival is
full; survival cannot spend the third slot; other-budget-0
reproduces the old single cap), aging-floors-at-1, and
malformed-input tables for `effective_priority`,
`_coerce_budget`, `domain_rank`, and `decide()`'s aging inputs.

Existing tests updated for the new semantics (the behaviour
change is the point of the step, so the old pins had to move):

- `tests/test_throughput_step_a.py::test_batch_failure_keeps_slot_consumed`:
  restructured to three survival decisions (brew, gather, brew)
  so the step A pin ("batch failure does not free the slot")
  still reads against one budget. The old shape (brew, cook,
  gather) would now execute the cook on the other slot.
- `tests/test_throughput_step_e.py` (three queue tests): pass
  `max_other_actions_per_tick=0` so the [brew, gather, cook]
  stream still pins two deferrals — cook (P3 needs) is
  non-survival and would otherwise execute on the other slot.
- `tests/test_planner.py::test_tick_transport_failure_does_not_back_off`:
  mocked `act()` side effects extended from 4 to 6 results —
  the tick now makes 3 act calls (still + stockpile + the labor
  survival decision) instead of 2. The transport pin itself is
  unchanged.

## Offline verification

- Full offline suite, AGENTS.md invocation:
  `.venv/bin/python -m pytest tests/ -q
  --ignore-glob='tests/*_live.py' -k "not TestBriefingsLive and
  not TestCatalogLive and not TestDiagnoseLive and not
  TestSitesLive and not TestTasksLive and not TestWikiLive"`
  — **3650 passed, 2 skipped, 13 deselected, 788 subtests
  passed in 181.89s.**
- `ruff check src tests scripts` — clean (ruff 0.17.6).
- Pre-push self-review gate — done, no issues (see below).
- Not run: any live test, M1 driver, daemon, or game touch.
  Nothing here is live-proved.

## Measurement context (coordinator-measured 2026-12-01)

From `journal.db`, all executed/failed decisions with
`took_ms`, n=31 total — the live fort barely executes actions:
`queue_job` median 4518 ms, p95 5916 ms, max 26639 ms (n=26);
`labor_toggle` median 1112 ms (n=3); `build_workshop` ~100 s
median (n=2, completion waits up to 120 s). `took_ms` covers
`act()` only, NOT the verification collect (~3 s, traced from
`daemon.py` comments, not measured). The sample is tiny and the
collect cost remains traced, not measured — the step B cost
model (+1 action/tick, ~3.5 s with per-action verification,
cheaper after step A's batching) is arithmetic on those
traced numbers, not a measurement. Do not quote it as one.

## Live-proof bar (for the coordinator)

Step B is offline-verified only. Before it is live-proved, on
the live fort with the daemon running:

1. A tick where survival items fill both survival slots still
   executes one non-survival item (journal: an executed row
   with a production/nobles/expansion domain on the same tick
   as two executed survival rows).
2. A P5 decision deferred across several ticks is observed
   promoted: its journal rows show it executing after aging
   past a higher-static-priority non-survival item, with the
   deferred queue's `age_ticks` advancing between ticks.
3. A tick with a P1 threat hold and a P1 non-threat decision
   executes/journalises the hold first (decide order in the
   journal).
4. No tick executes more than 3 actions; no tick's `tick_ms`
   regresses beyond the step A baseline by more than the one
   extra action's cost; no new `postcondition_failed` rows
   attributable to the budget change.
5. The deferred queue (`/v1/snapshot` Work queue section) still
   renders, with ages advancing — step E's surface, unchanged
   by step B.

## Honest limits

- Offline only. The fairness guarantees are proven against
  mocked and fixture state; the live fort's decision mix (which
  rules fire, how often survival saturates) is not covered.
- Aging saturates after a single live deferral. The step is 5
  *game* ticks, but a live tick advances ~960 game ticks, so
  any item deferred once is already at effective P1 on the next
  tick — the gradual 5-tick promotion the tests exercise (5
  game ticks per test tick) never resolves live. The starvation
  guarantee still holds, and is stronger live than the test
  shows (a deferred P5 outranks any fresh P2–P5 item on the
  next tick), but among several deferred non-survival items the
  order is decided by domain rank, then decide order — not by
  who waited longest. A deferred expansion item behind a
  deferred production item still waits until the production
  item clears (by executing, which in the real game usually
  clears its rule). That is the design's formula working as
  specified, not a bug in this implementation — but it is a
  limit of the formula at live cadence, and a future step that
  wants longest-wait-first would need a coarser step (e.g. per
  planner tick, not per 5 game ticks).
- Aging resets on daemon restart (in-memory, by design).
  A P5 item deferred for 19 ticks across a restart starts over.
- The reserved non-survival slot spends a tick on a farm plot
  while a *new* survival item appears mid-tick — but survival
  keeps 2 slots and the tick re-decides fresh every 30 s, so
  the worst case is one 30 s delay on a survival item that
  arrived after the tick's collect. Same staleness the current
  design already accepts.
- `planner_max_actions` in an existing `config.json` now means
  the survival budget, not the total cap. The effective cap
  rose 2 -> 3 for any daemon that already had the key set; the
  only way to get the old total cap back is to set
  `planner_other_actions: 0`.
