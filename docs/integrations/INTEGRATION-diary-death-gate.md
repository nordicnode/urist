# INTEGRATION — Diary GAP fix: corroboration gate on death recording

Track: `track/diary-death-gate` · Base: `eeba34f` (VG-36c, verified by
`git fetch` + `git log` before starting; HEAD had not moved) ·
Worktree: `~/workspace/df-agent-harness-worktrees/diary-death-gate` ·
Status: committed, NOT pushed · Live game/daemon untouched.

## 1. Root cause (verified in code, not taken on trust)

The Store's `deaths` table held two FALSE rows for Logem (unit
5073), the fort's only living citizen:

| unit_id | tick (absolute) | source |
|---|---|---|
| 5073 | 52177256 | bus event seq 11724, year_tick 164456, year 129 — a death from a REWOUND timeline, later rewound away |
| 5073 | 52243087 | bus event seq 13101, year_tick 230287, year 129 — the LP-25 FALSE death from the 2026-11-30 15:10 UTC DF crash; Logem alive, verified live twice |

Verified by hand: `absolute_tick(129, 164456) == 52177256` and
`absolute_tick(129, 230287) == 52243087` (clock.py), matching the
task's ticks exactly. Logem has Store samples to tick 52285428,
past both false death ticks — both rows are refuted by the Store's
own data.

Both rows were recorded by the LP-9 backfill
(`death_backfill.record_missing_deaths`), which scans the whole bus
journal and records every `unit_death` event with NO corroboration
against the live game. The per-snapshot sweep
(`daemon._record_recent_deaths`, last-200-event window) does the
same for recent events. A death row is forever: `diary._dead_uids`
(`diary.py:1003`) trusts it unconditionally, so `build_diary_feed`
skipped Logem entirely — 29 straight GAP days (129-07-22..08-22)
plus 07-16/17/19/20, with only 07-18 and 07-21 slipping through as
thin entries via the stocks branch.

## 2. The change

**Rule (one definition, used by both call sites):** never record a
Store death from a bus/journal event for a unit that has a Store
sample AFTER the death tick. Strictly after — a sample AT the death
tick does not refute (the unit may have been sampled that tick and
died later in it). No later sample, or no samples at all, means not
refuted: genuine deaths still land.

**Shared helper — yes, the two call sites share one**
(`src/dfagent_harness/death_backfill.py`, the pure module both
paths already depend on; the daemon already imports
`record_missing_deaths` from it, so no new dependency direction):

- `latest_sample_tick(store, unit_id) -> int | None` — latest
  strict-int `unit_history` tick; malformed ticks (bool, str,
  None, non-dict rows) ignored; a store without `unit_history`
  yields None, so the gate fails OPEN (records the death) rather
  than gating on data it cannot read.
- `refuting_sample_tick(store, unit_id, death_tick) -> int | None`
  — the gate itself: returns the refuting sample tick, else None.
- `RefutedDeath(unit_id, death_tick, sample_tick)` — frozen
  dataclass for a refused death.
- `refuted_death_detail(refuted)` / `journal_refuted_death(journal,
  refuted)` — journals a `death_refuted` daemon event (kind
  `death_refuted`, tick = the death tick, detail naming unit +
  death tick + refuting sample tick). A `None` journal, or one
  without `log_event`, is a no-op — the caller's `refuted`
  out-list still holds the refusal, so it is never lost silently.

**Call site (a) — backfill, `record_missing_deaths`:** new optional
params `journal=None, refuted=None`. Each missing journal death is
gated before `record_death`; a gated-out death is appended to
`refuted` (when supplied) and journaled. Return value unchanged:
the deaths actually recorded. `missing_deaths` is deliberately
UNGATED — it is the pure journal-vs-recorded set difference and
its contract is unchanged; the gate lives where recording happens.
Daemon `start()` now passes `journal=self.journal` and a `refuted`
list, and logs a `deaths_refuted` summary line when any death was
refused.

**Call site (b) — sweep, `daemon._record_recent_deaths`:** the gate
runs after the absolute death tick is computed and BEFORE the unit
is added to `_deaths_recorded`. Two deliberate details:

- A refuted unit is NOT added to `_deaths_recorded`: a later
  genuine death for the same unit must still record (tested).
- The refusal is journaled once per `(unit_id, death_tick)` per
  daemon run, tracked in a new `self._deaths_refuted` set — the
  refuted event stays in the 200-event window, and without the
  set it would be re-journaled on every snapshot (tested).

No change to death semantics for genuine deaths, to the diary
writer's validation, to the stocks-line duplication, to the 07-23
missing entry (diary_error 7703 — separate, filed), or to the
caravan/re-wound-timeline event contamination in the diary feed
(separate nit). Logging-only additions besides the gate: the
`deaths_refuted` summary line at daemon start.

## 3. Tests (offline, `tests/test_death_corroboration.py`, 21 tests)

- (a) Both real Logem cases gated out, in the backfill AND in the
  sweep, using the real seq/tick values as fixtures.
- (b) A death with NO later sample IS recorded (both paths).
- (c) A death whose latest sample is BEFORE its tick IS recorded
  (both paths); boundary case — sample AT the death tick does NOT
  refute.
- (d) Backfill and sweep paths each covered for (a)–(c).
- (e) Feed proof reproduced: with the two false rows present, the
  feed for every 129-07-16..07-22 day has `dwarves=[]`,
  `feed_fresh=False`, `feed_is_writable == (False, ...)`; with the
  rows gated out (deleted), the same days are writable with a
  per-dwarf record for Logem (`feed_fresh=True`,
  `feed_is_writable == (True, "")`). The test builds the feed from
  a real Store with in-day full samples for Logem.
- (f) The gate journals the refusal visibly: `death_refuted`
  events (unit + both ticks in the detail) in the backfill and
  the sweep; the sweep journals once per run per (unit, tick);
  the backfill's `refuted` out-list holds the refusal even with
  `journal=None`.
- Malformed-input rule: non-int/bool/None sample ticks ignored by
  `latest_sample_tick`; a store without `unit_history` fails open;
  `journal_refuted_death` tolerates `None` / no-`log_event`
  journals. (Journal-line malformation was already covered by
  `tests/test_death_backfill.py` — bad JSON, non-dict lines, and
  non-int `unit_id` raising `TypeError` — unchanged.)

Existing suites untouched and still green: `test_death_backfill.py`
(LP-13 fixtures) and `test_daemon.py`
(`test_record_recent_deaths_reads_bus_type` et al.) pass unmodified.

## 4. Verification

Offline suite (exact AGENTS.md invocation, run from the worktree;
the worktree has no `.venv` of its own, so the main repo's
`.venv/bin/python` was used with `PYTHONPATH=<worktree>/src` —
the tests' own `sys.path` insert already puts the worktree `src`
first):

```
PYTHONPATH=~/workspace/df-agent-harness-worktrees/diary-death-gate/src \
  ~/workspace/df-agent-harness/.venv/bin/python -m pytest tests/ -q \
  --ignore-glob='tests/*_live.py' \
  -k "not TestBriefingsLive and not TestCatalogLive and not TestDiagnoseLive \
  and not TestSitesLive and not TestTasksLive and not TestWikiLive"
```

Result: **3201 passed, 2 skipped, 13 deselected, 584 subtests
passed** (150.72 s). New file alone: 21 passed, 7 subtests passed.

Ruff: `ruff check src tests scripts` — **all checks passed**
(repo lint is `ruff check` only, F rules per `ruff.toml`;
`ruff format` is not enforced and base files fail it too).

Live verification: NOT done by this track (offline-only by design;
the live loop is playing and must not be disturbed). The live proof
bar is the coordinator's, after merge — see §6.

## 5. Pre-push self-review (as critic)

- *Does the gate change genuine-death recording?* No: the gate
  fires only on a strictly-later sample. A unit that dies has no
  later sample by definition — unless the sample itself is from a
  rewound timeline, in which case the death is exactly the kind
  this gate exists to refuse. Edge risk noted, not fixed here: a
  sample recorded AFTER a genuine death by a stale poller (a
  sample timestamped late) would suppress a real death. The
  sampler timestamps from the live collect, so this needs a
  poller bug to bite; the `death_refuted` journal row is the
  tripwire — if a genuine death ever shows up as refuted, the
  row names the unit and both ticks.
- *Could the gate hide a death forever?* The backfill re-sees a
  refuted death at every daemon start (it is not in the Store)
  and re-journals it — visible, once per start. That is intended:
  the journal still holds the false events, and the refusal must
  stay visible. It does not spam per-tick (sweep dedupes per run).
- *Is `_deaths_recorded` (per-unit) vs `_deaths_refuted`
  (per-pair) inconsistent?* Deliberate: recording is per-unit
  because a unit dies once; refusal is per-pair because the same
  unit may later genuinely die at a different tick. The asymmetry
  is documented at both sites.
- *Return-value compatibility:* `record_missing_deaths` still
  returns the recorded list; the two new params are optional and
  keyword-safe. One behavioural nuance: a caller that passed a
  `journal` positionally as a 4th arg before would now bind it to
  `journal` — no prior 4th positional param existed (`reports`
  is 3rd), so nothing breaks.
- *What did I get wrong while writing this?* My first draft of
  the "refuted unit can still die genuinely later" sweep test
  used a genuine-death tick BEFORE Logem's latest sample, and the
  gate (correctly) refuted it — the test failed, the gate was
  right, the fixture was wrong. Fixed by moving the genuine death
  after the latest sample (year_tick 290000, abs 52302800). The
  failure is a useful confirmation that the gate does what it
  says, not what the test assumed.
- *Scope check:* no diary writer, stocks, 07-23, caravan, or
  dfkit changes. Three files changed: `death_backfill.py`,
  `daemon.py`, `tests/test_death_corroboration.py`, plus this doc.

## 6. Deploy + data-repair steps (coordinator-owned — DO NOT run from this track)

State dir (daemon default): `STATE_DIR=~/.config/df-agent-harness`
on the machine running the daemon. Store:
`$STATE_DIR/world.db`. Journal (daemon events):
`$STATE_DIR/journal.db`. Bus journal (still holds the false
events — this is why the gate, not the repair, makes the fix
stick): `$STATE_DIR/events.jsonl`.

**Sequencing — ONE daemon restart (DF stays up), carrying BOTH
this gate AND the just-merged VG-36c instrumentation (base
eeba34f).** Restart the daemon by the normal path (coordinator's
call — `dfh.py stop` + `start`, or the `urist-daemon.service`
restart). Do NOT touch `urist-df-main.service`, DF, or the live
fort. At that restart the backfill runs the GATED code, so the
false rows must NOT be re-imported; the repair step then verifies
absence. The backfill runs at EVERY daemon start, so the gate —
not the repair — is what makes the fix stick.

**Step 0 — before the restart, snapshot the deaths table** (so
"no genuine rows touched" is checkable afterwards):

```sh
STATE_DIR=~/.config/df-agent-harness
cp "$STATE_DIR/world.db" "$STATE_DIR/world.db.pre-diary-gate-$(date +%Y%m%d-%H%M%S).bak"
sqlite3 "$STATE_DIR/world.db" "SELECT unit_id, tick, cause FROM deaths ORDER BY tick;"
sqlite3 "$STATE_DIR/world.db" "SELECT COUNT(*) FROM deaths;"
```

Current live state (2026-11-30, after the restore rewind): the
deaths table has **0 rows** (5073 rows = 0) — the false rows are
gone FOR NOW. The steps below cover both cases.

**Step 1 — restart the daemon** (gated code live). Then check the
daemon journaled the refusals (the bus journal still contains
seq 11724 / 13101, so the gated backfill should refuse both):

```sh
sqlite3 "$STATE_DIR/journal.db" \
  "SELECT kind, detail, tick FROM daemon_events \
   WHERE kind IN ('death_refuted','deaths_refuted','deaths_backfilled') \
   ORDER BY id DESC LIMIT 10;"
```

Expect: two `death_refuted` rows (unit 5073, ticks 52177256 and
52243087) and one `deaths_refuted` summary row. `deaths_backfilled`
must NOT include Logem.

**Step 2 — verify / repair the deaths table** (rows present →
delete; rows absent → verify absent):

```sh
sqlite3 "$STATE_DIR/world.db" "SELECT COUNT(*) FROM deaths WHERE unit_id=5073;"
```

- If the count is **0**: done — the rows are absent. No delete.
  Confirm no genuine rows were touched:
  `SELECT COUNT(*) FROM deaths;` must equal the Step 0 count
  (0 right now; if the fort has recorded genuine deaths since,
  the count must equal the Step 0 count exactly).
- If the count is **> 0** (e.g. the restart ran pre-gate code, or
  the rows survived the rewind): delete EXACTLY the two false
  rows — nothing else:

```sh
sqlite3 "$STATE_DIR/world.db" \
  "DELETE FROM deaths WHERE unit_id=5073 AND tick IN (52177256, 52243087);"
sqlite3 "$STATE_DIR/world.db" "SELECT COUNT(*) FROM deaths WHERE unit_id=5073;"
-- expect 0
sqlite3 "$STATE_DIR/world.db" "SELECT COUNT(*) FROM deaths;"
-- expect (Step 0 count) minus (number of 5073 rows deleted, 0..2)
sqlite3 "$STATE_DIR/world.db" "SELECT unit_id, tick, cause FROM deaths ORDER BY tick;"
-- eyeball: every remaining row is a genuine death (no 5073 rows)
```

**Step 3 — confirm the fix sticks:** restart the daemon once
more (or wait for the next natural restart) and re-run the Step 2
`SELECT COUNT(*) ... WHERE unit_id=5073` — it must still be 0,
with two fresh `death_refuted` rows in `journal.db`. If a 5073
row ever reappears, the gate is not live — stop and investigate
before touching the table again.

**Live-proof bar (one line):** after the fix + restart, the next
re-reached day writes a REAL diary entry with a per-dwarf record
for Logem.
