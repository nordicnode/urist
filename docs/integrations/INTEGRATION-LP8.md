# INTEGRATION-LP8 — diary feed fixes (LP-8 diary half)

Branch `lp8-diary-fix`, from `a5e45fd` (origin/main). Offline-only
track: no daemon, no live game, no live state writes. The live
diary (`~/.config/df-agent-harness/diary.md`, `journal.db`,
`events.jsonl`) was READ only, as evidence; nothing in it was
rewritten. The old LP-8 work (`e9dcd51`, missed-days catch-up +
fresh per-dwarf feed) is already in main — this builds on it.

## The three defects

### 1. Contradictory 129-05-18 entry

The live entry (`diary.md` line 4167) reads: "Logem Uzolònul ate
today. The store still holds seventeen units of food, though the
last of it ran out according to the event log." Self-contradictory
in one entry: stocks say 17, the event log says ran out.

Grounding (all read-only, from the live state dir):

- The "ate today" half is TRUE. The one observed eat is at game
  tick 155235 = 129-05-18 (155235 // 1200 = day 129 = 18th
  Malachite); hunger 39726 → 91.
- The "ran out" half came from exactly one feed line: the
  `stock_low` bus event at tick 155058, year 129, in
  `events.jsonl` — `{"kind": "food", "units": 0, "threshold": 15}`.
  `read_day_events` renders it as a stock alert, and `diary_prompt`
  renders that as "Ran out: the last of the food ran out today."
  The planner's decisions at the same tick agree with the alert,
  not the ledger: journal.db decisions 1317 (tick 155058) and 1268
  (tick 155207) both say "food 0u, 0.0 days left (critical <= 7)".
  The decision *reasons* do not reach the prompt (only the decision
  phrase does), so the stock alert is the sole carrier of the "ran
  out" half. The ledger in the same entry says Food: 17.
- Root cause of the disagreement: the pre-VG-17 food counter and
  the trend-sample ledger measured different things. VG-17
  (`161aad0`, merged) fixed the counter definition, so new alerts
  should not disagree with the ledger by construction — but the
  diary feed had no defence for any future disagreement, and the
  05-18 entry was written from the unreconciled feed.

Fix (two independent layers, each in one place):

- Feed: `_reconcile_stock_alerts` in `diary.py`, called in
  `build_diary_feed` right after the events are attached. A "ran
  out" alert (units 0) is dropped when the day's ledger end for
  that stock is a non-zero int, and the drop is recorded on the
  feed (`dropped_stock_alerts`) instead of hidden. A "running low"
  alert (units > 0) is kept — an intraday dip the stock later
  recovered from is not a contradiction. An alert the ledger has
  no end value for is kept (no ground truth, no call). Malformed
  alerts are dropped and recorded, never rendered. When a dropped
  alert was the day's only event, `has_events` is recomputed so
  the prompt does not claim an event record it then renders empty.
  All production feeds go through `build_diary_feed` (daemon,
  retry route, rebuild), so this is the single reconciliation
  point; no `day_events.py` change was needed.
- Validator backstop: `_check_numbers` now also checks "ran out"
  at sentence level — a sentence that names a stock and says it
  ran out is a zero claim about that stock, whatever word does the
  running out. The old adjacent-word regex never fired on the
  05-18 sentence because the model wrote "the last of it ran out"
  (pronoun "it" for food). Strict by design: a same-day "ran out"
  with a non-zero ledger end is a contradiction, and a reject only
  skips the day — a false accept writes the lie.

Regeneration (offline, fixture — not the live diary): a full live
regeneration is impossible from surviving artifacts, because the
Store is in-memory and `store.db` is 0 bytes — the 05-18 trend
samples and unit history died with the daemon's memory. What
survives is reproduced exactly in
`tests/test_diary_lp8.py::TestStockAlertReconciliation::test_0518_reproduction_no_ran_out_in_prompt`:
the stock_low row (tick 155058, year 129, food 0), the "food 0u"
decision (journal.db 1317), and the ledger (food 17). The pipeline
now produces a prompt with no "Ran out" line, the ledger's
"food: 17" intact, and the drop recorded. The live 05-18 entry
itself is NOT hand-edited (per the brief); when the coordinator
regenerates it post-merge, the pipeline above is the route, and the
entry's "ran out" half must come out — the "ate today" half stays.

### 2. Feed staleness: future samples naming and stating the day

What e9dcd51 already closed (pinned here as regression cover, not
redone): dead dwarves are excluded from the per-dwarf records, the
lite records, and the open threads by death tick (`_dead_uids`),
and a minor's mood is stripped where the record is built
(`dwarves.dwarf_record`, `open_threads`). Tests assert a dead dwarf
is absent the day after their death tick and a baby never receives
a mood line (full feed, lite feed in the real `units_lite.lua`
shape, and prompt).

What was still open — two future leaks in `build_diary_feed`,
both confirmed by probe before the fix:

- Relation states used the relation's latest full sample OVERALL
  (`rsamples[-1]`), with no day-end filter: a relation's "fey"
  mood first recorded the NEXT day leaked into the day's feed and
  prompt. Now filtered to `year_tick_of(tick) <= last`.
- Store names used the last full sample OVERALL: a death was named
  from a sample recorded after the day ("Ghost Name" for a death
  on the day, named only by a next-day sample). Now filtered to
  the day end. This aligns the code with DIARY.md's Names section,
  which already stated the rule ("the Store's names come only from
  full samples at or before the day end") — the code violated it.

Proof bar: the diary validator passes AND an independent re-check
passes under both bars (dwarf-focus; events-not-stats) on the
regenerated entries. The re-check is the coordinator's step, live,
after merge — it cannot be done offline.

### 3. Feed-too-thin skips after a restart

Evidence: journal.db `daemon_events` 3696 (2026-11-29T23:01:47Z)
and 3698 (23:03:01Z) — "diary write skipped: feed too thin or
stale: no fresh per-dwarf record, no usable lite record, no
decisions, and no fresh stocks". The surrounding rows show the
cause: 3690 `watcher_continuity restored`, 3691 `season tracker
seeded from partial record: Autumn 129`, 3695 `daemon_started pid
5340` — the #24 recovery restart. The daemon was down during
those days, so no planner ticks ran (no decisions in the journal
for them) and the in-memory Store held no samples; all four
anchors were genuinely missing. There is nothing to rebuild from
for those days — the honest fix is a visible gap, not a rebuild:
166 of the 265 diary_error rows are this skip (the rest are
validator rejects, which are the validator working, and model
network errors).

Fix: `feed_gap_detail` (names each missing anchor — the same four
`feed_is_writable` judges) and `write_gap_marker` (writes a dated
entry whose body starts "GAP — ", the rebuild's marker format, so
`rebuild_diary.py` skips it instead of feeding it to the model as
a story; no ledger line, since its summary's stocks are not the
day's). A later real entry for the same date replaces the marker
(same idempotence as `write_entry`).

Daemon wiring (NOT in this track's files — coordinator step, one
call in the skip branch at `daemon.py:1920-1925`, where the
diary_error is logged today):

```python
from .diary import feed_gap_detail, write_gap_marker
# ... in the `if not writable:` branch, after log_event:
write_gap_marker(self.state_dir, feed["summary"],
                 feed_gap_detail(feed))
```

## The rewind answer

The fort is rewound to 129-04-22; diary entries run to 129-07-02
from the run that fell (drink 24, food 15, citizens 1→0 at the
fall on 129-07-15). The diary handles it as follows:

- Which entries are void: 129-04-23 through 129-07-02. They
  describe run A, a timeline that no longer exists. The entry FOR
  129-04-22 is kept — the rewind restores that day's save, so its
  entry still describes the day.
- What happens when the daemon reaches 04-23 again: the new entry
  OVERWRITES the old one. `_store_entry` replaces by date, never
  appends alongside — the file cannot double-book a date. And the
  model never sees the void future while rewriting: `recent_entries`
  includes only entries dated strictly before the day being
  written (pinned by test).
- What was missing (the gap this track closes in diary.py):
  nothing voided the not-yet-re-reached entries. Until the daemon
  re-reaches them one by one, 04-23→07-02 stand in diary.md and
  diary.html as if they happened — and if the fort falls again at
  05-24, the 05-25→07-02 entries would stand forever, describing a
  future that never happened. New: `void_entries_after(state_dir,
  date, reason)` removes every entry after `date`, notes the
  voiding in the diary's preamble (so the reader sees why the diary
  ends at the rewind date), returns the voided dates, and is
  idempotent. It raises ValueError on a malformed date (voiding on
  a garbage date would delete the diary) and voids nothing when
  diary.md is missing.
- The season tracker needs the same treatment: it seeded "Autumn
  129 (complete)" from the old run (journal event 3691) while the
  fort sits at 04-22 Spring. The stale record stays served until
  the fort advances and re-seeds — the same class of problem, in
  `history.py`, not in this track's files.

Filed as a gap (LP-24) for the coordinator to add to the gap
register — the daemon/reload-path wiring is not in this track:

> | LP-24 (rewind handling) | Diary + season tracker keep the old run's future after a rewind | OPEN | Diary entries 129-04-23→07-02 describe run A after the fort was rewound to 129-04-22; the season tracker seeded "Autumn 129 (complete)" (journal 3691) while the fort is at 04-22 Spring. The diary-side voiding exists (`diary.void_entries_after`, LP-8 track) but nothing calls it: the rewind/recovery path must void entries past the rewind date, and the season tracker must re-seed (or void the stale record) on the same path. Proof bar: after a rewind to 129-04-22, diary.md holds no entry past 129-04-22, the preamble notes the voiding, the history serves no "Autumn 129 (complete)" record, and the next re-reached day (04-23) writes exactly one entry. |

## Change

Files (branch `lp8-diary-fix`, worktree
`~/workspace/df-agent-harness-worktrees/lp8-diary-fix`):

- `src/dfagent_harness/diary.py` (+210/−3): `_reconcile_stock_alerts`
  + call in `build_diary_feed` (+ `has_events` recompute when a
  drop empties the events); day-end filter on `store_names` and on
  relation `rsamples`; sentence-level "ran out" check in
  `_check_numbers`; `feed_gap_detail`, `write_gap_marker`,
  `void_entries_after`.
- `tests/test_diary_lp8.py` (new, 24 tests + 18 subtests):
  reconciliation unit table incl. malformed inputs, the 05-18
  live-row reproduction, true-zero still renders, validator
  pronoun variants + negatives, relation/death day-bound,
  dead-absent + baby-no-mood regression pins, gap-marker
  (refused-feed detail, dated marker, real entry replaces it),
  void (future voided, idempotent, bad date raises, missing file,
  rewrite never sees future entries).
- `docs/DIARY.md` (+69): stock-alert reconciliation (05-18 case),
  day bound on dwarf state, gap markers, rewinds; Files list
  updated.
- `docs/integrations/INTEGRATION-LP8.md` (this file).

Deliberately unchanged:

- The stocks-section rendering (VG-17 owns it; just landed).
- The diary-on-the-tick-thread problem (LP-18, separate gap).
- `daemon.py` (gap-marker call + void call are coordinator wiring,
  quoted above and in the LP-24 row — not snuck in here).
- `day_events.py`: no change needed — the alert carries no tick
  in the feed and the reconciliation uses the ledger only. A
  possible follow-up (carry the alert tick through so the prompt
  could date an intraday dip) was considered and not done: the
  dropped alert is not story material when the day ends with 17.
- The live diary, journal.db, store.db, world.db, events.jsonl:
  read only. The live 05-18 entry is not hand-edited; it is
  regenerated by the pipeline post-merge (see §1).
- `history.py` / the season tracker: LP-24, not this track.

## Verification

- Fail-without-fix: `git stash` of the `src/` change only, new
  tests → 30 failed (incl. the 05-18 reproduction, the literal
  05-18 sentence + 2 pronoun variants, both day-bound tests, all
  gap-marker and void tests), 10 passed (the already-correct
  behaviours: dead-absent, baby-no-mood, true-zero keeps,
  no-stock-word negatives). Stash popped, all green again.
  Caught during this: my first validator draft shadowed
  `start` (the stocks-start dict) with a sentence-start int,
  crashing `_check_numbers` when the population was unknown —
  the unknown-stock negative test caught it; fixed by renaming
  to `sent_start`.
- Offline suite (exact AGENTS.md invocation, worktree, main
  repo's `.venv`):
  `.venv/bin/python -m pytest tests/ -q --ignore-glob='tests/*_live.py' -k "not TestBriefingsLive and not TestCatalogLive and not TestDiagnoseLive and not TestSitesLive and not TestTasksLive and not TestWikiLive"`
  → **2786 passed, 2 skipped, 13 deselected, 372 subtests passed**
  in 135.30s (baseline 2762 + 24 new; subtests 354 + 18 new).
- `ruff check src tests` → All checks passed.
- The 05-18 pipeline check (fixture, `/tmp/lp8-probe1b.py`):
  prompt carries "food: 17", no "Ran out", drop recorded
  (`{'kind': 'food', 'alert_units': 0, 'ledger_end': 17,
  'reason': 'ledger contradicts alert'}`).

## Pre-push self-review (author as critic)

Re-read the full diff before committing (gate logged here):

1. `_reconcile_stock_alerts` — malformed table covers non-dict,
   non-int/bool units, unknown kind, missing fields; `isinstance
   (units, bool)` guard is present (bool is an int subclass); a
   float ledger end (17.0) reconciles exactly as an int does —
   the Store returns floats for stocks in one path, and the
   first draft's int-only check would have kept a contradictory
   alert on a float end (caught in self-review, fixed, test
   added). The validator's `_num` still only accepts ints (shared
   pre-existing helper) — the feed layer now carries that case.
2. Validator sentence check — variable shadowing fixed (see
   above); `_sentence_end` caps the span at +120 chars past "ran
   out", but the stock word in the pronoun case sits BEFORE "ran
   out", inside the span from the sentence start — verified by
   the literal-05-18 test. No other `start`/`end` shadowing in
   `_check_numbers` (checked: `end` is only rebound at the top).
3. Day-bound filters — both use `year_tick_of(...) <= last` with
   `last` from `day_range`, the same bound the rest of the
   function uses; `isinstance(tick, int)` guard present so a
   tick-less sample cannot crash the comparison.
4. `write_gap_marker` — body starts "GAP — " (matches the
   rebuild's skip predicate `body.strip().startswith("GAP —")`,
   verified against `scripts/rebuild_diary.py:411`); goes through
   `write_ai_body` (no ledger line), matching `write_ai_entry`'s
   docstring; a real entry replaces it by date.
5. `void_entries_after` — malformed date raises before any file
   write; missing diary.md returns []; note dedup checks the
   exact "entries after {date} were voided" string it writes;
   `_emit_entries` with an empty kept list returns the preamble
   only (diary with no entries left is valid); HTML regenerated.
6. No duplicated blocks: the `has_events` recompute duplicates
   the day_events expression — accepted (it is the same
   definition, in the only place that can invalidate it, with a
   comment saying so) rather than importing a helper from
   day_events into diary (circular-import risk the codebase
   avoids).
7. No stale comments/docs: DIARY.md's Names section now matches
   the code (it already stated the rule; the code now obeys it);
   the new sections describe exactly what the code does.
8. No live state touched; no `git add -A`; no push (coordinator
   gates, live-proves, pushes).

Findings fixed during review: the `start` shadowing crash (test
caught it first, fixed before review); the gap-marker body
originally started "[No diary entry..." which the rebuild would
NOT have recognised as a marker — changed to "GAP — " after
reading `rebuild_diary.py`.

## Live-proof bar (for the coordinator, after merge)

1. Regenerate the 129-05-18 entry via the diary pipeline (retry
   route) and confirm the "ran out" half is gone while "ate
   today" and the Food: 17 ledger stay; validator pass + an
   independent re-check under both bars (dwarf-focus,
   events-not-stats).
2. Consecutive-day entries with no dead dwarf listed as alive and
   no mood on a baby/child, on the live fort.
3. After a daemon restart that skips a day, diary.md carries a
   dated GAP marker naming the missing anchors (daemon wiring
   from the section above must land first).
4. On the next rewind, diary.md holds no entry past the rewind
   date and the preamble notes the voiding (LP-24 wiring).
