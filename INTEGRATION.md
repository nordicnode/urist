# INTEGRATION.md — VG-40: diary-feed death gate (track/vg40-diary-feed-death-gate)

Offline track. HEAD 41be6cc. No live game, daemon, or Mikey's machine
was touched. The coordinator owns merging, gating the COMMIT alone,
and all live proof below.

## What changed

### The defect (VG-40, OPEN in the gap register)

The 41be6cc corroboration gate fixed the Store deaths table, but the
same false `unit_death` bus event reached the diary writer through a
second path — the feed's per-day events list. The 129-07-24 entry
(diary.md line 4191, on Mikey's machine) says "Logem Uzolònul died
today. The record does not give the cause." FALSE — Logem finished
constructing a building on 07-25 and felt ghost fright on 07-26.

### The exact path traced (no guessing)

1. `diary.build_diary_feed` (`src/dfagent_harness/diary.py:1899`)
   calls `day_events.read_day_events(events_path, year, first, ...)`
   on the daemon state dir's `events.jsonl` (the bus journal).
2. `read_day_events`, pass 2 (`src/dfagent_harness/day_events.py`,
   `unit_death` branch) took **every** bus death at face value:
   resolve the unit id to a name, append `{"name": ...}` to
   `result["deaths"]`. No corroboration of any kind.
3. `build_diary_feed` puts that in `feed["events"]["deaths"]`.
4. `diary.diary_prompt` renders each events death the summary does
   not already name as: `Died: {name} died today (the record does
   not give the cause).` — the exact sentence in the false 07-24
   entry. The Store-gated summary path (`build_daily_summary` →
   `store.deaths()`) correctly omits Logem, so the summary-death
   dedup (`d.get("name") not in summary_death_names`) did NOT save
   it — it is what let the false line through unopposed.

The false event: bus seq 13101, tick 230287 (year-local, year 129),
unit 5073 — the LP-25 false death from the 2026-11-30 15:10 UTC DF
crash. 129-07-24 spans year_ticks 229200..230399 (07-16 restore point
is tick 220636), so 230287 lands on 07-24. Absolute death tick
52,243,087; Logem has Store samples to 52,285,428.

The open-threads section was checked and is NOT a leak path:
`open_threads` derives from Store samples, never bus events.
`_dead_uids` / the per-dwarf feed read the (already gated) Store
deaths table only.

### The fix

Same shared helper as the Store gate, applied in the feed path:

- `day_events.read_day_events(..., store=None)` — new optional
  keyword. When a Store is passed, each `unit_death` is checked
  with `death_backfill.refuting_sample_tick` (via the new local
  `_refuted_death`, which converts the year-local bus tick to an
  absolute tick with `clock.absolute_tick`): a death is refuted
  iff the unit has a Store sample **strictly after** the death
  tick. A refuted death goes to `result["deaths_refuted"]` (plain
  dicts: `unit_id`, `name`, `death_tick` absolute, `sample_tick`
  absolute) and **never** to `deaths` — and is NOT counted as a
  wildlife death either. Duplicate publications of one false death
  collapse to one refuted entry. `has_events` is False when a
  refuted death was the day's only event. Fail-open, exactly like
  the Store gate: `store=None` keeps the old ungated behaviour
  (offline callers without a Store are unchanged); a Store without
  `unit_history`, or a unit with no samples, or a sample at/before
  the death tick, means not refuted — a genuine death still lands.
  A bad year/tick (absolute conversion raising) fails open too.
  A refuted unit is marked nowhere, so a LATER genuine death for
  the same unit still lands.
- `diary.build_diary_feed` passes `store=store` to
  `read_day_events`, journals each refuted death as a
  `death_refuted` event via the existing
  `death_backfill.journal_refuted_death` (the `journal` argument —
  the planner Journal in the daemon, `Journal` in the rebuild
  script; both have `log_event(kind, detail, tick)`), and records
  them on the feed as `feed["deaths_refuted"]` — the same
  record-don't-hide pattern as `dropped_stock_alerts`. The prompt
  never mentions a refuted death: the writer must not see it.
- Strict-int typing in the branch (the backfill's rule): a
  `unit_id` that is missing, a bool, a string, or a float is
  unattributable and counts as wildlife, as an unnamed death
  always did — `True` must not resolve as unit 1 (`isinstance`
  alone would let it). A non-dict `data` is treated as `{}` instead
  of crashing the feed on `.get` (the old code would raise
  AttributeError on a `"data": "junk"` line).

### Files

- `src/dfagent_harness/day_events.py` — `store` param, `_refuted_death`
  helper, gated `unit_death` branch, `deaths_refuted` in the result.
- `src/dfagent_harness/diary.py` — pass `store`, journal + record
  refuted deaths on the feed.
- `tests/test_feed_death_gate.py` — 13 tests, 12 subtests (new).

### Tests (offline suite, AGENTS.md invocation)

```
.venv/bin/python -m pytest tests/ -q --ignore-glob='tests/*_live.py' \
  -k "not TestBriefingsLive and not TestCatalogLive and not TestDiagnoseLive \
  and not TestSitesLive and not TestTasksLive and not TestWikiLive"
```
Result: **3214 passed, 2 skipped, 13 deselected, 596 subtests passed.**
`ruff check` on the three touched files: clean. (`ruff format` is not
enforced by this repo — `ruff.toml` runs `ruff check` with F rules
only, and pre-existing files fail `format --check` too.)

New tests (`tests/test_feed_death_gate.py`):

- **The offline feed proof** — with the real seq-13101 event present
  (5073, tick 230287, Store samples to 52,285,428), the 129-07-24
  feed has `events["deaths"] == []`, `deaths_refuted == [{5073,
  "Logem Testdwarf", 52243087, 52285428}]`, one `death_refuted`
  journal event at tick 52243087, the prompt contains no "died
  today", and Logem is still the day's living citizen (feed
  writable). A genuine death (Shorast, no later sample) still lands
  in the feed and renders as the "Died: … died today (the record
  does not give the cause)." line.
- Strictly-after rule: a sample at exactly the death tick, and a
  sample before it, both do NOT refute.
- Fail-open: `store=None` (ungated), a Store without `unit_history`,
  and a unit with no samples all let the death land.
- A refuted unit can still die genuinely later (false 07-24 death
  refuted; genuine 09-18 death at tick 290000, after the latest
  sample 52,290,000, lands).
- Mixed day: false Logem death dropped, genuine Shorast death kept.
- Duplicate false event published twice → one refuted entry.
- **Malformed-input table** for the `unit_death` branch (12 rows +
  a garbage-lines control): data missing / non-dict (string, list),
  unit_id missing / bool True / bool False / string / float / None,
  tick missing / string, wrong year. None crashes the feed, none
  invents a citizen death.

Regression sensitivity was verified: with HEAD's ungated
`day_events.py`/`diary.py` restored, 21 of the new tests fail; with
the fix, all pass.

## What the coordinator must do live

### 1. Merge + gate the COMMIT alone (do not gate the dirty tree)

Standard track handover: merge this branch, verify the commit alone
passes the offline suite + `ruff check`, then push.

### 2. Live-proof bar (VG-40 closes only when ALL of these hold)

1. **Feed drops seq 13101 before the writer.** On Mikey's machine,
   with the live Store (`~/.config/df-agent-harness/world.db`) and
   live bus journal (`events.jsonl`), build the feed for 129-07-24
   (e.g. a small script calling `diary.build_diary_feed(store,
   journal, 229200, "Erushtathtat", 129, state_dir=...)`) and show:
   `feed["events"]["deaths"] == []`,
   `feed["deaths_refuted"]` contains unit 5073 with death_tick
   52243087 and a sample_tick > 52243087, `diary_prompt(feed)`
   contains no "Logem … died today", and `journal.db` gains a
   `death_refuted` event (kind `death_refuted`, tick 52243087).
   Also confirm Logem is in `feed["dwarves"]` (alive).
2. **A re-reached / rebuilt day's entry contains no false death.**
   Rebuild 129-07-24 (step 3) and confirm the new entry has no
   Logem death claim, passes the diary validator, and passes the
   two-bar re-check (dwarf-focus, events-not-stats).
3. **Genuine deaths still flow.** Rebuild a day with a genuine
   death (129-07-22 — the VG-38/LP-24 closure rests on it; its
   deaths are real) and confirm its deaths still render in the
   entry. Do NOT rewrite 07-22's entry permanently unless it needs
   it — a `--dry-run` rebuild, or a feed-only check, is enough.
4. **The 07-24 entry is corrected with a note** (step 3), visible
   in `diary.md` and the regenerated `diary.html`.

### 3. Repairing the 129-07-24 entry (coordinator does this live)

Do NOT use `diary.void_entries_after` for this. That voids a
**suffix**: it keeps the entry FOR the given date and deletes
everything after it. The false entry sits mid-diary with valid
entries after it (07-25, 07-26, …) — voiding after 07-23 would
delete 07-24 AND every valid entry after it; voiding after 07-24
keeps the false entry. Wrong tool.

The repair is a **re-write of the one day**, then a **visible
correction note**. Steps, in order:

1. Back up the diary first: copy
   `~/.config/df-agent-harness/diary.md` (and `diary.html`) to a
   dated backup. If the rewrite goes wrong, restore from this.
2. Merge this track and confirm the daemon (or at least the
   rebuild path) is running the fixed code — a rebuild with the
   old code would rewrite the same false death.
3. Rebuild just that day with the AI writer:
   ```
   .venv/bin/python scripts/rebuild_diary.py --dates 129-07-24 --ai
   ```
   (`--dates` rebuilds only the named dates; `--ai` rewrites with
   the model from the corrected feed.) The rebuilt feed drops the
   seq-13101 event, so the new entry has no Logem death. `_store_entry`
   replaces the entry for a date already present — no duplication.
   Verify: the new 07-24 entry contains no "Logem … died" claim;
   the validator passes; the two-bar re-check passes. (A
   `--dry-run` first is fine, but a dry run writes nothing — the
   live bar needs the real rebuild.)
4. Add the correction note **inside the 07-24 entry** (not a silent
   edit — the diary is the record). Append to the rebuilt entry,
   e.g.:
   > Correction (2026-11-30): an earlier version of this entry said
   > Logem Uzolònul died on this day. That came from a false death
   > report (bus seq 13101, the 15:10 UTC DF crash); the fort's own
   > record shows Logem alive — he finished constructing a building
   > on 07-25. The feed now corroborates death reports against the
   > State Store before they reach the writer (VG-40).
   Regenerate `diary.html` after editing (the diary module's
   `render_html`, or re-run the rebuild's store path — do not hand
   -edit the HTML and leave the .md stale; the .md is the source of
   truth). A one-line note in the coordinator log as well.
5. Fallback if the rebuild route cannot target the day (e.g. the
   rebuild's run-log/ledger inputs for 07-24 are unusable): direct
   edit of the 07-24 entry — delete only the false death sentence,
   add the same correction note inside the entry, regenerate the
   HTML the same way. Do not rewrite the rest of the entry's prose
   by hand; the point is a minimal, attributed correction.
6. Confirm `journal.db` holds the `death_refuted` row from the
   rebuild (step 3 journals it once per feed build — a second
   rebuild of the same day re-journals it; that is accepted
   behaviour, same as the backfill's per-call journaling, not a
   bug to chase).

### 4. Notes / caveats for the coordinator

- **Rebuild re-journals.** Each feed build journals each refuted
  death once. Rebuilding 07-24 twice = two `death_refuted` rows
  for seq 13101. Harmless (a journal log, not Store state), but do
  not treat a duplicate row as a regression.
- **No daemon behaviour change.** The daemon's diary write path
  calls `build_diary_feed` with the same arguments; the gate rides
  along. No config, no new service, no flag.
- **The 07-22 entry (VG-38/LP-24) is untouched** by this change and
  must stay closed: its deaths are genuine and still render. Only
  07-24 is false.
- **Known adjacent hole, out of scope:** the other `read_day_events`
  branches (`report`, `job_completed`, `citizen_new`, …) do
  `data.get(...)` without an isinstance check, so a non-dict `data`
  on those types would still raise. Only the `unit_death` branch
  was hardened (it is the branch this track touches). Worth a
  follow-up gap item, not this track.

## The broader family (noted, not fixed)

The feed carries stale / rewound-timeline bus events with no
timeline discrimination for EVERY event type, not just deaths.
The 08-14 entry's caravan-departure claim traces to the same
family: a `report` bus event from a rewound timeline, rendered
as the day's news. This track fixes deaths only, because deaths
are the one type with a Store-side ground truth
(`unit_history`) that refutes a single event. Departures already
have a narrow version of this (a "gone" with a later
`citizen_new` is filtered as a reload artifact).

A general fix would need timeline identity, not per-event
corroboration: the bus/event source would have to stamp each
event with the load/run it belongs to (a run id set at every
restore/reload), and the feed would accept only events from the
run live at the day's end (plus events predating the earliest
rewind). Tick alone cannot do it — an abandoned timeline replays
the same tick range as the real one, so a rewound report is
indistinguishable from a real one by tick. Reports have no unit
to corroborate against, so no helper like this one covers them.
That is a larger design change; it belongs as its own gap item
(VG-40 covers deaths only), not smuggled into this track.

## Live-proof bar (summary for the gap register)

VG-40 closes when, on the live machine: (1) the 129-07-24 feed
built from the live Store + live journal has no Logem death in
`events["deaths"]`, one refuted entry for (5073, 52243087), and a
`death_refuted` row in journal.db; (2) the rebuilt 07-24 entry
contains no false death and passes validator + two-bar re-check;
(3) a genuine-death day (07-22) still renders its deaths;
(4) the 07-24 entry carries the correction note in diary.md +
diary.html. Until then VG-40 stays OPEN.
