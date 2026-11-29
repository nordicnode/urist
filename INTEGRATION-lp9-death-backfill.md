# INTEGRATION — LP-9 follow-up: death backfill from the bus journal

Track branch: `track/lp9-death-backfill` (base `0cfb22a`).
New files only — no shared file was touched, so the coordinator applies
the wiring below at merge time.

## What this track delivers

`src/dfagent_harness/death_backfill.py` — pure journal scan + filter,
plus a one-call recorder. `tests/test_death_backfill.py` — 16 tests
(13 subtests), offline, green; ruff clean.

```python
from .death_backfill import (JournalDeath, collect_journal_deaths,
                             missing_deaths, record_missing_deaths)

collect_journal_deaths(path)          # all unit_death (unit_id, tick),
                                      # deduped, journal order
missing_deaths(path, recorded)        # the above minus recorded
                                      # {(unit_id, tick)} pairs
record_missing_deaths(store, path, reports=None)
                                      # backfill into the Store with
                                      # diagnose_death causes; returns
                                      # the deaths actually recorded
```

- `JournalDeath` is a frozen dataclass `(unit_id, tick)` — the Store's
  deaths PRIMARY KEY.
- Missing journal file -> empty result; malformed lines skipped (same
  tolerance as `EventBus._load_journal` / LP-12's
  `known_arrival_ids_from_journal`).
- A `unit_death` event whose `data.unit_id` is present but not a strict
  `int` (bools included) raises `TypeError` loudly, like the LP-12 seed
  validation in `DiffDetector.__init__`. A `unit_death` with a missing /
  non-int `tick` is skipped — it cannot be keyed.
- `recorded` must be a set/frozenset of `(unit_id, tick)` int pairs;
  anything else raises `TypeError` (a wrong-typed set silently treated
  as empty would re-record everything).
- Cause attribution reuses `store.diagnose_death` from the unit's Store
  history — the same attribution the per-snapshot sweep uses. No
  history -> the honest "unknown — no history recorded for this dwarf".

## Wiring point 1 (recommended): daemon start() backfill

File: `src/dfagent_harness/daemon.py`, method `Daemon.start()`
(line 592). Insert immediately after the LP-12 arrivals-seed block
(lines 644–648) and before `self.poller = EventPoller(...)` (line 649)
— the Store already exists (`self.store = Store(...)` in `__init__`,
line 505), the journal path is the same file, and this is the exact
spot the LP-12 seed runs, so the two journal seeds stay together.

```python
        known_arrivals = known_arrival_ids_from_journal(
            self.state_dir / "events.jsonl")
        self.journal.log_event(
            "arrivals_seeded",
            f"{len(known_arrivals)} known arrival ids from journal")
        # LP-9 follow-up: backfill deaths whose unit_death bus event
        # scrolled out of the 200-event recent window before a
        # snapshot sweep ran (2026-11-29: Shorast 5064, Avuz 5067,
        # Cog 1778). Best-effort: a corrupt journal line must not
        # kill daemon start — the per-snapshot sweep still covers
        # new deaths.
        try:
            backfilled = record_missing_deaths(
                self.store, self.state_dir / "events.jsonl")
        except Exception as exc:  # noqa: BLE001 - best-effort backfill
            self.journal.log_event(
                "daemon_error", f"death backfill failed: {exc}")
            backfilled = []
        else:
            self.journal.log_event(
                "deaths_backfilled",
                f"{len(backfilled)} deaths backfilled from journal")
            # Keep the per-snapshot sweep (daemon.py:1414) from
            # redundantly re-diagnosing these: _deaths_recorded
            # (daemon.py:506) is per unit id.
            for death in backfilled:
                self._deaths_recorded.add(death.unit_id)
```

Import (with the other `death_backfill` import next to the LP-12 one
at the top of `daemon.py`, near line 51):

```python
from .death_backfill import record_missing_deaths
```

Notes for the wiring:

- `reports=None` at start is correct: no snapshot has run yet, so
  there are no announcements to pass to `diagnose_death`; deaths with
  no usable history get the honest "unknown" cause, same as the sweep
  would give them.
- `record_death` upserts on `(unit_id, tick)`, so a death recorded
  between the backfill's read and write is harmless — but the
  `_deaths_recorded` sync above is still wanted, so the sweep does not
  waste a `diagnose_death` + upsert on every snapshot for units the
  backfill already handled.
- Do NOT put the backfill before the `self.bus = EventBus(...)` line
  (daemon.py:612): the journal file is only guaranteed to exist after
  the bus opens it, and the LP-12 seed at line 644 is the precedent
  for "journal reads happen here".

## Wiring point 2 (optional, NOT recommended): per-snapshot catch-up

File: `src/dfagent_harness/daemon.py`, method
`Daemon._record_snapshot` (line 1442), next to the existing
`self._record_recent_deaths(tick, reports)` call (line 1557):

```python
        self._record_recent_deaths(tick, reports)
        # Optional catch-up: record_missing_deaths(self.store,
        #     self.state_dir / "events.jsonl", reports)
        # + sync self._deaths_recorded as above.
```

Not recommended: the journal is ~2.4 MB and a full scan every
snapshot tick buys nothing once point 1 is wired — the start backfill
closes the restart hole, and the existing recent-window sweep catches
every new death within 200 events. If the coordinator wires it anyway,
it must stay inside the snapshot's existing failure handling (a
backfill failure must never kill the tick) and must pass the
snapshot's `reports` so causes get the announcement text.

## Live-proof bar (for the coordinator, after merge + daemon restart)

1. The Store's deaths table gains rows for units **5064, 5067, 1778**
   at ticks **369706, 371223, 373156** (Shorast, Avuz, Cog — the LP-13
   deaths whose bus events are evt-9188/9249/9339 in
   `~/.config/df-agent-harness/events.jsonl`), with honest causes
   (`diagnose_death` from each unit's Store history; "unknown — no
   history recorded" is honest when there is no history).
2. No duplicates appear for already-recorded deaths: the pre-existing
   rows for 5065 @374306 and 5679 @374983 keep their causes (the
   backfill skips recorded `(unit_id, tick)` pairs and never
   overwrites them), and the deaths count rises by exactly the number
   of genuinely-missing journal deaths.
3. The daemon log shows the `deaths_backfilled` journal event (or a
   `daemon_error` + continued start, if the journal was corrupt —
   either way the daemon must start and keep ticking).
4. A second daemon restart backfills zero further rows (idempotent —
   the journal scan finds the pairs already in the Store).
