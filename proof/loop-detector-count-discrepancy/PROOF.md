# PROOF — loop-detector count discrepancy (audit #12 finding 4)

Branch: `track/loop-detector-count-discrepancy`, base `origin/main` 93974bc.
Worktree: `~/workspace/df-agent-harness-worktrees/loop-detector-count-discrepancy`.

## Verdict: artefact, not a defect — no code change

The audit's "needs:craft ×16" and the "live journal copy had 6 rows"
count **different things from different snapshots**. No journal row was
lost, no counter under-counts, and no rotation rule drops live evidence:
`journal.db` is append-only by construction, so a cumulative count can
only grow — 16 can never become 6 under the same filter. The gap is a
comparison across snapshots/filters, not row loss.

## The two numbers and their sources

### 16 — the audit's number

Provenance (not the audit's own count): the observation-layer-audit
brief carried it as grounding ("loop_detected needs:craft ×16 on S2
(severity 3 once)"), and the audit-vanishing-craft brief copied it as
finding #12 evidence. Both trace to the coordinator's watch,
2026-12-05 ~03:42 UTC (coordinator-log.md line 13926):

> "loop_detected needs:craft: 16 total; latest severity 1 at tick
> 58173 (queue_job goal=needs:craft, 4 repeats, ticks 55166/58173);
> severity 3 escalation once (row 5300, 'break the cycle by forcing
> an action outside it')."

That count was taken on the **live journal on Mikey's machine**
(post-move). Proof it is the live journal, not the VM copy: it cites
daemon_events row id **5300**, while the VM copy's max daemon_events
id is **3844**. The severity-3 detail is verbatim the cycle
suggestion at severity ≥ 2
(`loop_detector.py`: "break the cycle by forcing an action outside
it"). The counted rows are cumulative `loop_detected` daemon_events
whose detail names `goal=needs:craft`, across all daemon restarts
since the craft rule began tight-looping.

The live decision stream corroborates the count's shape: decisions
1435–1442 pair a rule craft queue with an LLM brew every tick
(ticks 53337–58173, year 336). A paired `[brew, craft]` sequence is
exactly a period-2 cycle to the detector, so each tick completes a
cycle verdict (see replay, Part 3).

### 6 — the "live journal copy" number

Reproduced exactly from the VM's live-journal copy,
`~/.config/df-agent-harness-scratch-s2/journal.db`
(copied to `/tmp/loop-count-journal-copy.db`, queried read-only;
last write **2026-12-04 16:21:48 UTC** — the VM-era copy, frozen at
the move to Mikey's machine):

```sql
SELECT COUNT(*) FROM daemon_events WHERE kind='loop_detected';
-- 6
SELECT COUNT(*) FROM daemon_events
 WHERE kind='loop_detected' AND detail LIKE '%goal=needs:craft%';
-- 0
SELECT COUNT(*) FROM daemon_events WHERE kind='daemon_started';
-- 80
SELECT MIN(id), MAX(id) FROM daemon_events;   -- 1|3844
SELECT MIN(id), MAX(id) FROM decisions;       -- 1|949
```

The 6 rows, all of them (id, tick, kind):

| id | tick | detail (truncated) |
|----|------|--------------------|
| 414 | 232311 | recurring loop: set_farm_crop goal=needs:farm-crop count=3 severity=1 ticks=[219568, 222597, 232311] |
| 435 | 260269 | recurring loop: set_farm_crop goal=needs:farm-crop count=3 severity=2 ticks=[222597, 232311, 260269] |
| 613 | 376005 | recurring loop: set_farm_crop goal=needs:farm-crop count=3 severity=1 ticks=[365068, 369574, 376005] |
| 725 | 16830 | recurring loop: set_farm_crop goal=needs:farm-crop count=3 severity=1 ticks=[13770, 16814, 16830] |
| 738 | 22837 | recurring loop: set_farm_crop goal=needs:farm-crop count=3 severity=2 ticks=[16814, 16830, 22837] |
| 1278 | 237993 | cycle loop: queue_job goal=queue_job:82844965 count=4 severity=1 ticks=[234769, 234769, 237993, 237993] |

So **6 is the TOTAL `loop_detected` count in the stale pre-move
copy — 5 farm-crop + 1 unrelated cycle — and it contains zero
needs:craft rows**. It is an unfiltered total from a snapshot that
predates the tight needs:craft loop entirely, compared against a
goal-filtered cumulative total from the live post-move journal.
Different snapshot × different filter.

Why the stale copy has zero needs:craft loop rows is correct
behaviour, not missing data: it holds 25 `needs:craft` decisions
(ids 219–824, all "make a wood craft (craft relief)", same kwargs
`{"building_id": 19, "job": "make_craft", "count": 1}`), but they are
spaced **thousands of ticks apart** (e.g. ids 219→226: ticks
303778→306243, with 6 other decisions in between: dig, bed, log,
dig, set_farm_crop, bed) — a repeat streak needs 3 consecutive
same-key observations, and a cycle needs a short period repeating,
so no streak could ever form. The tight loop (craft every tick) only
began after the move, in the live journal the VM copy never saw.

## Rotation is refuted — there is no mechanism that drops rows

- `Journal` (`src/dfagent_harness/planner.py:4750`) only INSERTs:
  `log_decision` / `log_event` are plain INSERTs; the class docstring
  says "Append-only SQLite journal". `death_backfill.py:245` states
  it outright: "journal.db is append-only and is never rewound".
- Codebase grep: **no** `DELETE FROM daemon_events` and **no**
  `DELETE FROM decisions` anywhere in `src/` (the only DELETEs are
  `goals` and the Store's `world.db` tables — snapshots, trends,
  unit_history, deaths, job accounting — never the journal).
- Daemon startup (`daemon.py:1863`) only opens
  `Journal(state_dir / "journal.db")` — no rotate, archive, rename,
  or recreate step. A restart adds `daemon_started` rows (80 in the
  VM copy) and resets only the **in-memory** detector/planner state
  (`LoopDetector` history/episodes, `Planner._loop_logged`) — which
  resets *future* detection, never deletes past rows. If anything,
  restarts *grow* the cumulative loop-row count: each restart lets
  the detector re-establish and log fresh severity-1 rows for the
  same ongoing loop (replay Part 3 shows exactly this: 5 rows, then
  5 more after a restart, 0 removed).

## The "109 daemon restarts" figure

Not reproducible from any VM evidence: the VM copy has **80**
`daemon_started` rows (112 `daemon_stopping`). The figure's source
is unrecorded (no handoff text survives beyond the one-line finding),
and the live journal is unreachable (Mikey's machine asleep), so it
cannot be checked. It is consistent with a live-journal
`daemon_started` count (80 VM-era + ~29 post-move restarts during
the Dec 5 crash cluster + deploys), but that consistency is not
proof. It is also **immaterial**: whatever the restart count, a
restart cannot remove journal rows (above), so no restart count can
explain a 16→6 drop. No conclusion in this proof depends on 109.

## Offline replay — both shapes reproduced from the evidence

Script: `proof/loop-detector-count-discrepancy/replay_loop_counts.py`
(also at `/tmp/loop_replay.py`). Runs the real `LoopDetector` from
the worktree against the VM copy's actual decision stream, mirroring
`_feed_loop_detector` / `_handle_loop_verdict` exactly (feeds only
ok-NOT-NULL, non-pause decisions — deferred rows and `pause` never
reach the detector live; failed actions key on their failure cause,
succeeding ones on their rationale; the severity-rise-only logging
dedup, including `note_intervention` at severity ≥ 2). Full output
below; the `.venv` used is the main checkout's
(`/home/hatch/workspace/df-agent-harness/.venv/bin/python`).

**Part 1 — VM-era stream, one detector (most permissive: no restart
segmentation, so any streak that could ever form, forms).**

```
decisions in VM copy: 949
[VM-era unsegmented] fed=740 verdicts=17 logged_rows=17
logged rows by goal: {'needs:farm-crop': 5, 'designate_gather:e777666a': 2,
 'queue_job:7922be7c': 1, 'queue_job:82844965': 1, 'farm:plump': 1,
 'build_workshop:fdbb3f8a': 3, 'queue_job:55fa63cf': 4}
needs:craft verdicts in VM-era stream: 0
```

**Zero needs:craft verdicts even with restarts removed** — the
strongest form of the claim: segmentation can only break streaks
further, so no restart pattern could have produced a needs:craft
row from this stream. The replay also reproduces the actual rows'
shapes: the farm-crop recurring rows (same kinds/goals/ticks as
actual ids 414/435/613/725/738 — e.g. replay ticks
[219568, 222597, 232311] = actual id 414 exactly) and the cycle row
(actual id 1278: `queue_job:82844965 count=4 severity=1
ticks=[234769, 234769, 237993, 237993]` — reproduced exactly).
The replay logs 17 rows vs the actual 6 because the live detector
was reset by 80 restarts, which break streaks/windows and reset
episode counts — severities differ for the same reason (replay
farm-crop severities 1,2,3,4,5 vs actual 1,2,1,1,2). Kinds, goals,
and ticks match; the count difference is the restart effect, in the
direction restarts suppress rows, never in the direction of losing
logged ones.

**Part 2 — actual rows.** Listed in the table above (6 rows, 0
needs:craft).

**Part 3 — the post-move tight loop, simulated.** Feeds the live
shape (decision 2481's craft reason; brew reason "8 brewable plants
and 22 empty barrels") as `[brew, craft]` pairs, 4 ticks, then a
daemon restart (fresh detector + fresh logged-set, same journal
list), then 4 more ticks:

```
[tight loop, 4 ticks (live 1435-1442 shape)] verdicts=5 journal_rows_now=5
[after RESTART, 4 more ticks (same journal)] verdicts=5 journal_rows_now=10
rows before restart: 5, rows after restart: 10 (append-only: nothing removed, +5 new)
needs:craft rows from 8 ticks of paired looping: 6
  cycle goal=needs:craft count=4 severity=1
  cycle goal=drink:brew count=4 severity=1
  cycle goal=needs:craft count=4 severity=2
  cycle goal=drink:brew count=4 severity=2
  cycle goal=needs:craft count=4 severity=3
  cycle goal=needs:craft count=4 severity=1   (post-restart)
  cycle goal=drink:brew count=4 severity=1
  cycle goal=needs:craft count=4 severity=2
  cycle goal=drink:brew count=4 severity=2
  cycle goal=needs:craft count=4 severity=3
```

So the tight loop yields **~0.75 needs:craft rows per tick** and the
severity-3 escalation the coordinator cited (row 5300) appears
within 4 ticks — the live 16 is the expected product of ~21 ticks
of paired looping across restarts, and a restart mid-loop removes
nothing while the detector re-establishes and logs more. The 16 is
corroborated as a real product of the loop, not an inflated count.

## Residual uncertainty, stated plainly

- The audit #12 track's exact query for "6 rows" is unrecorded (no
  handoff text survives beyond the one-line finding), and the live
  journal is unreachable while Mikey's machine sleeps, so the live
  16 cannot be re-counted row-by-row from here. The 6 is reproduced
  exactly from the VM copy as an unfiltered total; a second live
  possibility — a restart-windowed slice of the live journal (the
  crash cluster restarted the daemon frequently, so a
  current-episode count would be small) — is plausible but not
  checkable from the VM. Both candidate mechanisms are the same
  verdict: a different filter/window or a different snapshot, not
  row loss. The verdict does not rest on choosing between them: it
  rests on append-only monotonicity (a cumulative 16 cannot fall to
  6) plus the replay (the stale stream cannot produce a needs:craft
  row; the tight loop necessarily produces them at ~0.75/tick).
- The "109 daemon restarts" figure is unverified (see above) and
  immaterial.

## What this closes

- **No defect found.** No fix is warranted: nothing loses rows, no
  counter under-counts, no rotation drops live evidence. The
  loop detector's counting is consistent with its design
  (cumulative journal rows; in-memory state resets on restart).
- **No code change.** Proof-only track. The only files added are
  this proof, the replay script, and SELF-REVIEW.md in
  `proof/loop-detector-count-discrepancy/`.
- Note for future counters: a `loop_detected` total is only
  comparable when the snapshot (journal file + its last-write time)
  and the filter (goal, kind, window) are named alongside it. The
  audit's 16 named neither explicitly; the track's 6 named neither
  either — that missing provenance is what manufactured the
  discrepancy.

## Teardown

No scratch stack was started (offline replay only, read-only use of
the VM journal copy). Nothing to tear down.

## Suite + ruff

- Offline suite (exact AGENTS.md invocation, rebased tree 0379c26):
  **7494 passed, 2 skipped, 13 deselected, 1684 subtests** (5m14s).
  (Pre-rebase base 93974bc: 7484 passed, 1680 subtests; +10/+4 is the
  craft-futility-journal-memory merge that landed on main meanwhile.)
- `ruff check` clean on `proof/`, `src/`, and `tests/`.
