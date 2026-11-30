# INTEGRATION — fortress history (track/fortress-history)

New files only; nothing else touched. The coordinator does the wiring
at merge time. Do not wire this in a track worktree: `daemon.py`,
`server/handler.py` and `server/routes_journal.py` are shared files.
(The worktree-root `INTEGRATION.md` already holds the combined R2-1/
R2-2/R2-3 notes, so this track's note lives in its own file, the
same way R2-4 used `INTEGRATION-R2-4.md`.)

## What this track built

- `docs/HISTORY.md` — the design doc (record shape, honesty rules,
  GET /v1/history filters, model presentation, live-verification bar).
- `src/dfagent_harness/history.py` — pure logic, no daemon/store/game
  imports: season arithmetic, `SeasonTracker`, `build_season_record`,
  `validate_season_record`, `render_season_markdown`,
  `write_season_record` (atomic, with the overwrite guard),
  `read_season_record`, `list_season_records`, `query_history`.
- `tests/test_history.py` — 34 tests, 18 subtests, all offline.

## Wiring point 1: season-boundary write (daemon.py, `_planner_tick`)

Next to the diary write block in `Daemon._planner_tick` (the block
guarded by `if sampled and isinstance(tick, int) and tick >=
TICKS_PER_DAY`), hold one `SeasonTracker` per daemon (construct in
`Daemon.__init__`, next to the other per-daemon state). On each
planner tick, after the full state collect:

```python
from .history import SeasonTracker, build_season_record, write_season_record
# in __init__: self._season_tracker = SeasonTracker()
year = (state.get("status") or {}).get("year") or 0
tick = (state.get("status") or {}).get("year_tick")
if isinstance(year, int) and isinstance(tick, int):
    ended = self._season_tracker.observe(year, tick)
    if ended is not None:
        # The season that just ended: build its record from the
        # store (deaths in the season's tick range), the journal,
        # and the day events, then write it. Best-effort: wrap in
        # try/except like the diary block and journal a
        # "history_error" event on failure; never kill the tick.
```

The season's inputs come from sources the daemon already has:

- Stocks: `state.get("stocks")` fields `drink_units`,
  `food_units`, `wood_units` (same mapping the diary block uses
  for `fresh_end`). Population: `state["status"]["population"]`.
  The season-start values are the previous season's end values;
  keep them on the daemon (one small dict) or read them from the
  previous season's record file.
- Deaths: `self.store.deaths()` filtered to the season's tick
  range, with the dwarf name resolved the same way the diary feed
  resolves names.
- Arrivals, moods, sieges, trades, caravans: the day events
  (`day_events.read_day_events`) for the season's days, or the
  bus event log. Only events the record actually shows; never
  invent one.
- Buildings created and jobs completed/failed: the journal
  decisions and the run log for the season, same sources as
  `scoring.run_summary`.

## Wiring point 2: run-end partial write (daemon.py, `Daemon.stop`)

In `Daemon.stop`, before the stop-time quicksave path, write the
current season as a partial record (`partial=True`, `tick_end` set
to the current year_tick) using the same input builder as wiring
point 1. The next season-boundary write replaces it with the
complete record; the overwrite guard in `write_season_record`
already allows partial-to-complete replacement and refuses
complete-to-complete.

## Wiring point 3: GET /v1/history (server)

- Add a `history_read` handler in
  `src/dfagent_harness/server/routes_journal.py`, next to
  `diary_read` (same pattern: state dir from `ctx.daemon.state_dir`
  or `default_state_dir()`, no game read). It parses the query
  params (`year`, `season`, `kind`, `dwarf`, `limit`), calls
  `history.query_history`, and returns
  `{"records": [...], "count": n}`. Malformed filter values are a
  400 with the validation message, not a 500. A missing history dir
  returns an empty list.
- Register it in `src/dfagent_harness/server/handler.py` next to
  the diary routes:
  `("GET", _exact("/v1/history"), history_read)`.
- Add an offline test that hits the endpoint (per the pre-push
  self-review gate: every new public endpoint gets an offline test,
  not only a live test). The live proof is a real daemon state dir
  with recorded seasons.

## What the coordinator must live-prove after merge

Per docs/HISTORY.md, the UNVERIFIED marks:

1. A season boundary write lands a complete record for the season
   that just ended, with stocks and population matching the live
   snapshot at the boundary, on a real fort.
2. A run-end write lands a partial record, and the partial record
   is replaced by the complete record when the season finishes.
3. `GET /v1/history` returns the recorded seasons with the filters
   working, read from a real daemon state dir.
4. An eventless season records honestly in both files, with no
   invented event.
5. A death in the season appears in the record with the cause the
   store holds, and an arrival appears with the name the event bus
   saw.

## Notes for the coordinator

- The history does not go on the snapshot. The snapshot carries
  only the season count and the most recent summary line; the model
  queries `/v1/history` when it needs the past. See the "Model
  presentation" section in docs/HISTORY.md.
- `history.py` deliberately has no dependency on `diary.py`'s
  season helpers (it re-derives the season from the tick with its
  own constants) so the module stays importable without the diary's
  model-call machinery. If the diary constants move, keep the two
  in agreement: 1200 ticks/day, 33600 ticks/month, 3 months/season.
- R3-P1-1 (store records no building history) is NOT closed by
  this track: the history's `buildings` counts are per-season
  aggregates, not a building registry. That item still needs its
  own store change.
