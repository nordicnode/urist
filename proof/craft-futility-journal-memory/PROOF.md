# PROOF — craft-futility-journal-memory

Branch: `track/craft-futility-journal-memory`, base `origin/main`
(932aee7). Change: the audit #12 craft-futility block + count
survive a daemon restart by rebuilding from the journal; a save
reload that rewinds past the engagement clears exactly that
engagement.

## The defect

`_last_failure` (the 180s backoff record), `_failed` (the
cause-gated block) and `_craft_futile` (the futile-queue count)
were in-memory only. Every daemon restart wiped all three, so the
loop re-ran up to 4 futile `needs:craft` queues before re-engaging
(the block engages on the 4th executed queue: counts 0, 1, 2, then
3 = `CRAFT_FUTILE_MAX`).

## Scoping decision (which rows, what the rebuild replays)

Read first: `_last_failure` / `_block` / `_record_failure` /
`_prune_failures` / `_cause_still_holds` (craft branch) /
`_craft_futility_observe` in `src/dfagent_harness/planner.py`, the
`Journal` schema (`decisions` + `daemon_events`), and the VG-23
`rebuild_eat_suspended` precedent in `src/dfagent_harness/
survival.py`.

The live loop already writes exactly three row shapes that carry
the engagement:

1. `daemon_events` `loop_blocked` — written by `_block` when the
   block engages. Detail:
   `queue_job goal=needs:craft is blocked until its cause clears ::
   <reason>`, where `<reason>` holds the `CRAFT_FUTILE_REASON`
   marker ("craft relief is futile"), the "fell from \<a\> to \<b\>"
   focus pair (the engagement focus is \<b\>), and the named labor
   fix ("Enable WOOD_CRAFT on …"). Tick column = engagement tick,
   `at` = wall time.
2. `daemon_events` `loop_unblocked` — written by `_prune_failures`
   when the cause clears, same reason after `:: `. This is the
   clear that supersedes (1).
3. `decisions` rows for the executed `needs:craft` queues — NOT
   used. They carry the tick but never the focus, and futility is
   defined by focus movement, so the count cannot be reconstructed
   from them.

The rebuild replays (1) and (2) only, oldest → newest by id, via a
new `Journal.craft_futility_history()` (same shape as
`eat_suspend_history`: kind filter + marker filter, limit
validated, oldest-first) and a pure `rebuild_craft_futility()`
(read-only derivation, no new schema, no writes):

- A `loop_blocked` event sets: `_failed[("queue_job",
  "needs:craft", ())]` = `{"reason", "tick", "site": ()}`;
  `_craft_futile` = `{"count": CRAFT_FUTILE_MAX, "focus": <b>,
  "needy": None, "tick": <engagement tick>}`;
  `_last_failure["needs:craft"]` = `{"t": <event at>, "action":
  "queue_job", "kwargs": {"job": "make_craft"}, "reason"}`.
- A later `loop_unblocked` for the same block clears all three.
  Only the latest engagement survives a re-engagement.
- Malformed rows (non-int tick, non-numeric `at`, no focus pair,
  marker without `goal=needs:craft`, any other kind) are skipped,
  never raised over; a journal failure rebuilds to the empty state
  and construction never dies (same `try/except` wrap as the VG-23
  eat rebuild, which the rebuild sits next to in `__init__`).

What the rebuild can and cannot restore (honest limits):

- Restored: the block, the count (at the threshold — the block
  engaged, so the count was there), the engagement focus and tick,
  and the backoff record (wall time from the event, so a restart
  inside the backoff still waits it out; past it the record reads
  expired, exactly as it would live).
- NOT restored: the needy dwarf's id. The event names him but
  never records his id, and construction has no live citizens to
  resolve a name → id, so `needy` reads None ("unknown", never a
  guessed id). `_craft_futility_observe` now treats an unknown
  needy as "don't reset on mismatch": the focus-improvement leg
  still resets the count, and a changed needy whose focus is still
  at or below the engagement level is still futility evidence
  against the same unmet need. Without this, the first post-clear
  re-test queue would silently restart the count at 0 instead of
  incrementing 3 → 4 and re-engaging, as the live loop does
  (pinned by `test_rebuilt_block_retest_reengages_after_labor_gain`,
  mirroring `test_block_holds_until_named_labor_gained`).
- NOT restored: a partial count (1–2 futile queues, block not yet
  engaged). The executed-queue decision rows carry no focus, so
  there is no recoverable trace. A restart after 1–2 futile queues
  still loses them; only the engaged block is durable. Fixing that
  would need a new per-queue journal write — out of scope for the
  minimal shape, noted as a follow-up, not smuggled in here.

Scope kept: only the craft-futility block is rebuilt. No other
backoff state is touched, the futility threshold
(`CRAFT_FUTILE_MAX` = 3, i.e. the block engages on the 4th queue)
and the block's engagement rule are unchanged.

## Rewind semantics (how the rebuild treats a rewind)

The journal is append-only and is never rewound (VG-41), so the
rebuild at construction cannot tell a restart on the same timeline
from a restart onto a rewound save — it has no live state yet — and
restores the block either way. The first ticks with a live clock
settle it, in `Planner.tick()` via `_prune_rebuilt_craft_futility`
(advisory, never kills the tick, runs before the backoff set is
computed so the same tick can execute):

- Tick at or past the engagement tick → the block is confirmed
  (the engagement happened in this timeline) and the marker drops;
  the check never runs again. A tick exactly at the engagement
  tick confirms, it does not read as a rewind.
- Tick before the engagement tick → the fort rewound past the
  engagement, so exactly that engagement is undone: the `_failed`
  entry, the count, and the backoff record all go, and the clear is
  journalled as `loop_unblocked` ("…is back on the table — the fort
  rewound past its engagement (tick \<now\> < \<engaged\>) :: …"),
  so a later restart does not resurrect the block from the original
  `loop_blocked` row. Nothing else is touched — other `_failed`
  entries are out of scope, and live observations supersede the
  rebuild (if `_craft_futile` no longer carries the engagement
  tick, queues have executed since the restart and their count is
  the truth: the marker just drops, nothing is cleared).
- A malformed or missing tick skips the check (fail closed: the
  block stands until the cause check clears it).

Two known boundaries, stated not smoothed over:

- The comparison is on the year-local tick the engagement event
  carries (the event has no year column — `_block` is never passed
  one). A restart across a year boundary can read as a rewind and
  clear a block engaged late last year. That costs at most one
  fresh run of futile queues — the same as a restart before this
  change — never a wedge.
- A mid-run rewind (same Planner, no restart) is NOT covered by
  the guard: the in-memory block then stands under the existing
  `_cause_still_holds` focus leg, as before. That leg already
  covers the normal rewind shape — focus falls monotonically while
  the need is unmet, so a rewound fort's need reads less deep
  (focus above the engagement focus) and the block clears on the
  first tick's prune. The guard additionally covers the shape the
  cause check cannot: a rewind to a tick where the focus is still
  at or below the engagement focus.

## Tests (offline)

New tests in `tests/test_planner.py`,
`PlannerCraftFutilityTests` (9 new, 25 in the class total):

- `test_craft_futility_history_returns_only_craft_events` /
  `test_craft_futility_history_limit_validation` — the reader
  returns only craft block/unblock events, oldest-first, with the
  same limit validation as `eat_suspend_history`.
- `test_rebuild_from_blocked_event` — one engagement rebuilds to
  block + count 3 + focus −80600 + tick 109000 + backoff record.
- `test_rebuild_clears_on_unblock_then_reengages` — unblock clears
  all three; a re-engagement supersedes with its own focus/tick.
- `test_rebuild_skips_malformed_rows` — non-list input, non-dict
  rows, marker without the craft goal, non-int tick (block stands,
  no engagement tick — fail closed), non-numeric `at` (backoff
  reads expired), reason with no focus pair (focus None).
- `test_restart_rebuilds_block_and_count_from_journal` — a full
  live drive (4 futile queues engage the block at tick 109000,
  focus −80600), then a fresh Planner over the same journal file
  starts with the block, count 3, focus, tick, backoff record,
  `blocked_goals()` entry, `loop_warnings()` entry, and the rewind
  marker all intact.
- `test_restart_blocks_first_post_restart_attempt` — the first
  post-restart `needs:craft` decision comes back "blocked", never
  executed (0 `act` calls); the block engages on the first
  post-restart attempt, not the 5th.
- `test_rewind_to_engagement_tick_keeps_block` — the boundary tick
  confirms, does not clear.
- `test_rewind_past_engagement_clears_rebuilt_state` — a tick
  before the engagement tick with focus still below the engagement
  focus (−80700 < −80600, so the cause check alone would hold)
  clears the block + count + backoff record, journals the rewind
  `loop_unblocked`, the queue then executes, and a third Planner
  over the same journal rebuilds nothing (the clear is durable).
- `test_rebuilt_block_retest_reengages_after_labor_gain` — the
  needy dwarf gains WOOD_CRAFT, the rebuilt block clears, one
  re-test queue executes, still futile it re-engages (count 3 → 4,
  second `loop_blocked` naming "already holds WOOD_CRAFT").

Results:

- Craft-futility class: 25 passed
  (`.venv/bin/python -m pytest tests/test_planner.py -q -k
  CraftFutility`).
- Craft + eat-rebuild selection: 36 passed.
- Full offline suite (exact AGENTS.md invocation):
  `.venv/bin/python -m pytest tests/ -q
  --ignore-glob='tests/*_live.py' -k "not TestBriefingsLive and not
  TestCatalogLive and not TestDiagnoseLive and not TestSitesLive and
  not TestTasksLive and not TestWikiLive"` — 7492 passed, 2 skipped,
  13 deselected, 1684 subtests passed in 308.47s (exit 0). Note: the
  suite run started before the self-review dedup fix (removing the
  duplicated empty-state literal in `rebuild_craft_futility`); that
  fix is behavior-neutral and the craft + eat-rebuild selection was
  re-run after it: 36 passed.
- Ruff: `ruff check src/dfagent_harness/planner.py
  tests/test_planner.py` — all checks passed.

## Live scratch demonstration

NOT run. A live demo would need a scratch fort engineered into the
exact pre-condition (a dwarf with a deeply unmet CraftObject need
whose focus keeps falling while another dwarf makes the crafts),
four crafts queued and completed at ~7 FPS, a daemon restart, and a
first post-restart tick — a 30+ minute game-time exercise to
re-prove what the offline tests already pin through the exact code
path the daemon uses (the daemon constructs its Planner over the
same journal at start, `daemon.py` Planner construction; the
restart shape in the tests opens a fresh Planner over the same
journal file). The offline tests drive the real `_block` /
`_craft_futility_observe` / `_prune_failures` / tick path with the
real journal rows, not mocks of the rebuild. No scratch stack was
started, so there is nothing to tear down.

## Files changed

- `src/dfagent_harness/planner.py` (+284/−5): `Journal.
  craft_futility_history()`; module-level `rebuild_craft_futility()`;
  Planner construction rebuild; `_craft_futility_observe`
  unknown-needy leg; `_prune_rebuilt_craft_futility()` + tick()
  call; two stale "never persisted" comments corrected.
- `tests/test_planner.py` (+380): 9 new tests + 3 helpers in
  `PlannerCraftFutilityTests`, one import.
- `proof/craft-futility-journal-memory/PROOF.md` (this file),
  `SELF-REVIEW.md` alongside it.
