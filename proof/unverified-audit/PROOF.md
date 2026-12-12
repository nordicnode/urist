# UNVERIFIED-debt audit, 2026-12-09 (offline)

The design docs carry 547 `UNVERIFIED` marks (`grep -rn UNVERIFIED
--include=*.md`, HANDOVER excluded). Most are questions the code cannot
answer: facts about Dwarf Fortress 0.47.05's behaviour, numbers that
need a measurement, or claims that need a live run. This audit settles
only the marks whose answer the code already gives, and it says why
each remaining class stays open.

Mark count after this audit: **542** (five marks settled; one line was
split into a route claim plus its live bar, which keeps its mark).

## Settled (the code answers them)

1. **`docs/HISTORY.md` — "the endpoint is not wired yet"** (`GET
   /v1/history`). False as of this audit: the route is in
   `server/handler.py`'s `ROUTES` and served by
   `routes_journal.history_read`. The doc now states the wiring and the
   route contract. Evidence: `tests/test_server.py` (records, `season`
   and `year` filters, non-integer year answered 400);
   `tests/test_documented_routes.py` fails if the route leaves the table.
2. **`docs/HISTORY.md` — season-boundary trigger "not wired yet".**
   False: `Daemon._write_season_if_ended` asks the season tracker
   whether a season ended and calls `_build_season_record` for it
   (daemon.py), with LP-8 closing a second boundary after a restart.
3. **`docs/HISTORY.md` — run-end partial write "not wired yet".**
   False: `Daemon.stop` builds the partial record from the last full
   collect (`partial=True`, current tick as `tick_end`), best-effort.
4. **`docs/HISTORY.md` — live bar item "`GET /v1/history` returns the
   recorded seasons with the filters working, read from a real daemon
   state dir".** This one is *not* settled by code and keeps its mark:
   the route's behaviour is pinned offline, but reading a real live
   state dir is a live step.
5. **`docs/TRADING.md` §13.2 — "GET /v1/trading (UNVERIFIED) … does not
   exist yet".** False: the route is in `ROUTES`, served by
   `routes_observe.trading` from the daemon's trading cache, with
   `NO_DAEMON` / `NO_TRADING_CACHE` 503 shapes. The doc now lists the
   real payload keys (including `depot_plan_status`,
   `agreement_plan`, `agreement_presentation`).
6. **`docs/EVALUATION.md` — "GET /v1/scores (UNVERIFIED: does not
   exist)".** The claim is true and is now stated as a dated fact with
   its route-table evidence; scores are read from `scores.db` via
   `scripts/score_run.py`. It stays in the "not built" list that the
   new test pins.

## Still open, by class (not settleable from code)

- **Game-behaviour questions** (the bulk): e.g. does a gather box this
  shape spawn a job, does the game dedupe a re-marked shrub, what
  announcement type a mood death carries, whether a waiting with
  water deeper than 1/7 can exist. Only a live game answers these.
- **Design routes that are not built**: `GET /v1/labor`, `/v1/farm`,
  `/v1/hunting`, `/v1/stockpiles`, `/v1/waves`, `/v1/fishing`,
  `/v1/military`, `/v1/animals`. Each doc's mark is *accurate* today;
  the new test fails when one lands without the doc changing.
- **Measurements**: token costs of briefings and prompt text
  ("the briefing text has not been measured against the live briefing
  system"), eval match counts, cross-machine world-gen determinism.
  Some can be measured offline on a fixture (the snapshot accountant
  already does this); the live-system ones cannot.
- **Live-only bars**: every `docs/HISTORY.md` live-bar item, the MCP
  client checks in `docs/MCP.md` §9, `docs/DIALOGS.md` popup questions,
  `docs/KITCHEN.md` write route, `docs/LABOR.md` guildhall
  demonstration.
- **Harness facts that need a live service**: Free Pi JWT expiry, the
  API's own returned fields, world-gen timing.

## What this audit does not claim

- No mark was cleared because the code "looks right": each settled mark
  cites the file and function that answers it, and four of them are
  pinned by a test.
- No live behaviour was observed. A settled mark means "the claim about
  the harness's own wiring is now checkable in the tree", never "the
  live run proved it".

## Re-running the count

```sh
grep -rn "UNVERIFIED" --include=*.md . | grep -v .venv | grep -v HANDOVER | wc -l
```

A change that settles a mark must change the count in this file and in
`HANDOVER.md` in the same commit.
