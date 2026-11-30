# INTEGRATION — VG-41: durable death refutation (journal-backed feed gate)

Branch: `track/vg41-durable-death-refutation`, from HEAD `21fbfc4`
(VG-40 merge). Worktree:
`~/workspace/df-agent-harness-worktrees/vg41-durable-death-refutation/`

## The defect (VG-41, OPEN in the gap register — blocks VG-40's live proof)

VG-40 put a corroboration gate on the diary-feed death path:
`read_day_events(..., store=...)` refutes a `unit_death` for a unit
with a Store sample strictly AFTER the death tick (shared helper
`death_backfill.refuting_sample_tick`). It works when the Store holds
post-death samples. But the rewind-clear wipes them.

PROVEN LIVE 2026-11-30 ~20:00 UTC: the coordinator ran the live
07-24 feed check on Mikey's machine (`build_diary_feed` with the live
Store + journal, code `21fbfc4`, md5-verified). Result:
`events["deaths"] == [{'name': 'Logem Uzolònul'}]` — the false death
STILL in the feed; `deaths_refuted` None; the prompt still says
Logem died. Cause: `unit_history` for 5073 has only 4 rows, max tick
52236608 — the refuting sample at 52257168 (from the crash-4 run,
cited by the daemon-start backfill's journal rows 8792/8793) was
wiped by the crash-5 restart's rewind-clear. The death tick is
52243087 > 52236608, so the VG-40 gate correctly (by its rule) does
not refute — its evidence is gone. The daemon-start backfill refutes
correctly because it runs BEFORE the rewind-clear; the feed gate runs
after, when the evidence is gone.

The false event is bus seq 13101, tick 230287 (year-local, year 129),
unit 5073, absolute death tick 52243087 (the LP-25 false death from
the 2026-11-30 15:10 UTC DF crash). The 07-24 entry currently does
NOT exist in `diary.md` (it was voided by the rewind at the 19:53
restart; the diary ends at 129-07-18) — the rebuild will RECREATE it,
so **the rebuild must not run until this fix lands**, or it would
write the false death again.

## What changed

### Mechanism chosen: the JOURNAL is the durable refutation record

The feed gate now consults the journal's `death_refuted` records in
addition to the Store. The journal (`journal.db`) is append-only and
is NOT rewound — the backfill's refutations (e.g. rows 8792/8793,
"unit 5073 death at tick 52243087 refuted by Store sample at tick
52257168") are the durable proof, established when the evidence
existed. A `unit_death` is refuted if EITHER the Store has a later
sample (VG-40 rule, unchanged) OR the journal holds a
`death_refuted` record for the exact `(unit_id, death_tick)` pair.

Why the journal, not a Store `refuted_deaths` table the rewind-clear
preserves (the alternative): the rewind-clear's whole job is to
delete Store rows past the rewind point, so any Store-side record is
one clear-rule change away from being wiped again; the journal is
already the durable, append-only record, already holds the
refutations, and needs no schema or clear-rule change. The Store
stays the source of fresh evidence; the journal is the source of
durable evidence.

### Files

- `src/dfagent_harness/death_backfill.py`
  - `parse_refuted_death_detail(detail) -> RefutedDeath | None` — parses
    back exactly the detail line `refuted_death_detail` writes
    (`unit <id> death at tick <death> refuted by Store sample at tick
    <sample>`). Only that exact format parses; a truncated,
    hand-edited, or non-string detail returns None — never guessed
    at. This is the single source of truth for the format; the
    Journal reader below uses it, so the writer and the reader
    cannot drift.
  - `journal_refuted_deaths(journal) -> dict[(unit_id, death_tick),
    sample_tick]` — duck-typed reader for the feed path. A journal
    without a `refuted_deaths` method (None, or an older test fake)
    yields `{}`; a reader that raises, or returns a non-dict, also
    yields `{}`; malformed entries inside an otherwise good mapping
    are skipped individually (strict-int keys and values only —
    bools are not ints). First occurrence wins for a duplicated
    pair. Every failure mode fails OPEN: the Store rule still
    applies, and a death the gate cannot check LANDS, never
    silently drops.
- `src/dfagent_harness/planner.py` — `Journal.refuted_deaths()`:
  reads `daemon_events WHERE kind = 'death_refuted'` in id order
  and parses each detail with `parse_refuted_death_detail`;
  unparseable rows are skipped, a SQLite error yields `{}`.
  The detail's death tick is the key (it is the record the
  backfill wrote, and it agrees with the row's tick column).
- `src/dfagent_harness/day_events.py`
  - `read_day_events(..., journal_refuted=None)` — new optional
    parameter: the journal's map as `journal_refuted_deaths`
    returns it. Validated once by `_normalize_journal_refuted`
    (bad entries dropped, never a refutation, never a crash).
  - `_refuted_death(...)` now checks both sources: Store first
    (the entry then carries the Store's fresher sample tick),
    journal second (the entry carries the journal's recorded
    sample tick — the wiped evidence, still on record). A
    refutation is scoped to its exact `(unit_id, death_tick)`: a
    later genuine death for the same unit at a different tick is
    not in the map and still lands. `store=None` with no journal
    record keeps the old ungated behaviour.
- `src/dfagent_harness/diary.py` — `build_diary_feed` reads the
  durable map once (`journal_refuted_deaths(journal)`) BEFORE
  `read_day_events`, passes it in, and DEDUPES the journaling: a
  refutation the journal already holds for `(unit_id, death_tick)`
  is NOT written again. This replaces the VG-40 behaviour ("a
  rebuild of the same day re-journals the refusal, one row per feed
  build"). A Store-refuted death whose key is already journaled is
  likewise not re-journaled. Nothing else in the feed path changed;
  the daemon's `_record_recent_deaths` sweep and the daemon-start
  backfill are untouched — both run with the live Store before any
  rewind-clear, so they do not need the durable source (see "Out of
  scope" below).
- `tests/test_feed_death_gate_durable.py` — 20 tests, 18 subtests
  (see "Offline proof" below).

No `dfkit` changes. No schema changes. No daemon/startup changes.
No live game, daemon, or Mikey's machine was touched by this track.

## Offline proof (run in this worktree, main repo's venv — the worktree has no `.venv` of its own)

- New file only:
  `.venv/bin/python -m pytest tests/test_feed_death_gate_durable.py -q`
  → **20 passed, 18 subtests passed**.
- Targeted files (new + VG-40 + Store gate + day-events):
  `... tests/test_feed_death_gate_durable.py
  tests/test_feed_death_gate.py tests/test_death_corroboration.py
  tests/test_day_events.py -q` → **88 passed, 37 subtests passed**
  (the two failures seen on the first run were test bugs, not code:
  one expected a name the day-bounded Store names cannot resolve
  without an in-day sample; the other used tick 230500, which is
  past the 07-24 day end 230399, so the event was not in the day.
  Both fixed in the tests; the code was unchanged).
- Full offline suite (exact AGENTS.md invocation):
  `.venv/bin/python -m pytest tests/ -q
  --ignore-glob='tests/*_live.py' -k "not TestBriefingsLive and not
  TestCatalogLive and not TestDiagnoseLive and not TestSitesLive and
  not TestTasksLive and not TestWikiLive"` →
  **3234 passed, 2 skipped, 13 deselected, 614 subtests passed**
  (VG-40's baseline was 3214 passed; +20 is exactly this track's
  new tests — no regressions).
- Ruff: `.venv/bin/python -m ruff check` on all five touched files
  → **All checks passed**. Note: `ruff format --check` fails on
  unmodified HEAD files too (`diary.py`,
  `tests/test_feed_death_gate.py` — verified by stashing), so the
  repo's "ruff clean" bar is `ruff check`, not format; no
  reformatting was applied.

### What the new tests cover

- **The offline proof** (`test_rewound_store_plus_journal_refutes_false_death`):
  a rewound Store (latest Logem sample 52236608 — the live
  post-clear max — plus a full in-day sample at absolute 52242600,
  before the death tick; NO sample after it) + a real `Journal`
  holding the refutation seeded via `journal_refuted_death`
  (the exact detail format the backfill writes) → the 07-24 feed
  has `events["deaths"] == []`, exactly one refuted entry
  (`unit_id` 5073, `death_tick` 52243087, `sample_tick` 52257168 —
  the journal's tick), no "died today" in the prompt, Logem the
  living citizen (`feed["dwarves"] == ["Logem Testdwarf"]`,
  `feed_is_writable` True), and no new journal row.
- `test_exact_live_rewound_max_tick`: the exact live numbers only
  (max sample 52236608, no in-day sample) → deaths `[]`, one
  refuted entry, no "died today".
- **No double-journaling on rebuild**: one seeded row + two feed
  builds → still 1 row. Store-refuted with an empty journal: first
  build journals once, second build adds none.
- **Store-only refutation still works** (no journal rows): VG-40
  rule unchanged, entry carries the Store's sample tick.
- **A genuine death still lands** (no Store sample after, no
  journal refutation) — in the feed and in the prompt.
- **A later genuine death for a refuted unit at a different tick
  still lands** (09-18, tick 290000) — and only the false death
  was ever journaled as refuted.
- **Scoping**: a journal refutation for (5073, 52243087) does not
  refute a death for 5073 at a different in-day tick (230387).
- **The durable record itself**: real-Journal round-trip
  (write via `journal_refuted_death`, read via
  `Journal.refuted_deaths()` and `journal_refuted_deaths()`);
  duplicate rows collapse, first sample tick wins (live rows
  8792/8793); malformed detail rows skipped; other-kind rows
  carrying a parseable detail are not refutations; the
  `parse_refuted_death_detail` table; `journal_refuted_deaths`
  fail-open (None, no method, raising reader, non-dict return,
  bad entries dropped one by one); a duck-typed fake journal
  drives the gate end to end with no re-journaling.
- **Reader level**: journal-only refutation with `store=None`;
  journal + rewound Store; Store sample tick wins when both
  refute; wrong-tick mapping does not refute; malformed
  `journal_refuted` mapping table (11 bad shapes — non-dict,
  string/float/bool/None sample tick, bool/string unit id, string
  death tick, non-pair key) — every one fails OPEN, the death
  lands; mixed mapping keeps the good entry, drops the bad ones.

## Live-proof bar for the coordinator (do NOT merge on offline proof alone)

Run on Mikey's machine, code at this branch's commit, md5-verified
as the VG-40 live check was. The 07-24 entry still does not exist
in `diary.md` — do NOT run the rebuild until this fix lands.

1. **Live 07-24 feed drops seq 13101 with a rewound Store.**
   `build_diary_feed` with the live Store + journal for 129-07-24
   (same invocation as the 2026-11-30 ~20:00 UTC check):
   `events["deaths"] == []`, exactly one entry in
   `deaths_refuted` for unit 5073 with `death_tick` 52243087 and
   `sample_tick` 52257168, no "died today" / "Logem … died" in the
   rendered prompt, and Logem present as a living citizen.
   Confirm the journal's `death_refuted` row count for
   (5073, 52243087) is UNCHANGED by the feed build (no
   double-journaling — the live journal already holds rows
   8792/8793).
2. **Rebuilt 07-24 entry has no false death.** Rebuild (recreate)
   the 07-24 entry from the fixed feed: the entry names no Logem
   death, passes the diary validator, and passes the two-bar
   re-check (writability + validator, as the rebuild route does).
3. **A genuine-death day still renders its deaths.** Build a feed
   for a day with a known genuine death (e.g. a Shorast/Mûthkat
   day from the deaths table) and confirm the death lands in
   `events["deaths"]` and in the prompt — the durable gate must
   not have become a blanket suppressor.
4. **The 07-24 entry is created/corrected with a visible note in
   `diary.md` + regenerated `diary.html`.** The entry (or a
   correction note on it) must say the 07-24 Logem death was a
   false crash-day report, refuted by the journal record — the
   refusal stays visible, never silent. Regenerate `diary.html`
   from the corrected `diary.md` and verify the note renders.
5. **Close VG-41 in the gap register** only after 1–4 pass, citing
   the live feed output and the journal row counts. If (1) fails,
   the gate is still not durable — do not rebuild 07-24, and send
   the live feed output back to this track.

## Out of scope / considered and not done

- **Daemon sweep (`_record_recent_deaths`) and daemon-start backfill
  (`record_missing_deaths`)**: untouched. Both run with the live
  Store before any rewind-clear, so their Store evidence exists
  when they run; the durable source is only needed by the feed
  gate, which runs after the clear. If a future defect shows the
  sweep running post-clear, it should consult
  `journal_refuted_deaths` the same way — that is a separate gap.
- **Store-side `refuted_deaths` table**: rejected (see "Mechanism
  chosen") — the journal already is the durable record.
- **Backfilling `death_refuted` rows for refutations that predate
  the journaling**: not needed — the rows that matter (8792/8793)
  already exist; any older false death without a journal row is
  still handled by the Store rule while its samples survive.
- **Journal rows whose detail was written by an older format**:
  none exist — `refuted_death_detail` has been the only writer
  since the Store gate landed, and unparseable rows fail open
  rather than refuting on a misread.
