# PROOF — R2-27 yearly rolling summaries (next-step2)

Branch `track/next-step2` off main `9eb5357`. VM only; main
fort Zokunthob (:99/5000/8766) never touched — both ports
still listening after teardown. Clean-machine clone untouched.
No merge/push/deploy.

Row choice: of R2-27/28/30/31/32, R2-6, R2-35, the smallest
tractable step is R2-27's yearly half. The seasonal half
already exists (`history.py` season records + `GET
/v1/history`); yearly rolling summaries were missing. R2-28
(skill library/dreaming), R2-30 (battle play-by-play), R2-31
(observations channel, needs design) are zero-code design
scale; R2-32 needs meeting-screen staging; R2-6/R2-35 are
multi-hour serial benchmark runs. R2-27 stays OPEN after this:
general question retrieval and full causal linking remain.

## What landed

- `history.build_year_summary(records)` /
  `query_year_summaries(state_dir, year=None, limit=None)` —
  yearly rolling summaries **derived at query time** from the
  season records, never persisted: no yearly file to disagree
  with the season files, no yearly `.json` for
  `list_season_records` to misread as a season record, and a
  rewind voiding season records voids the yearly view with
  them. Aggregate: seasons recorded, `complete` only with all
  four seasons present and none partial (otherwise `partial`
  and the summary line names the recorded seasons), population
  and stocks earliest-start → latest-end (None stays None,
  never backfilled/zero), event counts by kind, buildings and
  jobs summed, per-season summary lines, derived year line.
  Malformed input (non-list, empty, mixed years, duplicate
  season, bad record, bad year/limit incl. bool) fails loudly.
- `GET /v1/history?summary=year` (`{"summaries": [...],
  "count": n}`; `year`/`limit` narrow). Any other `summary`
  value, and per-season filters (`season`/`kind`/`dwarf`)
  against the aggregate, are 400 — never silently ignored.
- **Root-cause fix found by the live proof:**
  `Daemon._season_end_values` read `status.population` as a
  bare int; live it is a dict `{"citizens": n, ...}`, so every
  real season record had population end None ("population
  unknown" on a 7-citizen fort). The HistoryWiringTests
  `_state` fixture shared the wrong int shape (the VG-50 gate
  failure mode); fixture corrected to the live dict shape, so
  the existing wiring tests now pin reality. Malformed
  population/stocks (bool, negative, wrong type) yield
  None/absent, never a fabricated count.
- `docs/HISTORY.md`: yearly-summary section.
- Tests: `TestYearSummary` (6 tests: full-year aggregate,
  partial naming, partial season, None honesty, malformed
  table, query + no-file-persisted), server route legs
  (summary, year filter, five 400s), daemon live-shape +
  malformed table.

## Live proof — scratch :98 / RPC 5001 / daemon 8770

Stack recorded (`scratch/next-step2-r2-27/stack.json` in the
main checkout: daemon 17556, DF 17507, Xvfb 17493), save
`r227-clean` copied from saves-clean. Probe: `probe.py` here.

- Loaded paused: date 125-04-01, tick 101323, citizens 7,
  drink 38. `GET /v1/history?summary=year` → 200
  `{"summaries": [], "count": 0}` (no records yet).
- Loop resumed 25 s (rule decider, 0 actions — ticks observe,
  never act; a loop-paused daemon never collects/tracks the
  season, so the run-end partial is skipped — first probe run
  proved that), paused; live read citizens 7, drink 38.
- Daemon stopped: run-end partial `125-summer.json` written,
  population `{start: null, end: 7}`, drink end 38 — the
  population fix live (pre-fix run: end null).
- Daemon restarted: `?summary=year` → 1 summary, Year 125,
  seasons [Summer], partial, population/stocks/jobs exactly
  the season record's, event_total = record events,
  season_summaries = the record's line, end citizens 7 and
  drink 38 matching the live RPC read. Summary line:
  "Year 125: 7 citizens, drink 38; 30 arrivals. (partial
  year: Summer recorded)" (arrival count is the bus journal's
  replayed rows in the record; the aggregate faithfully sums
  the record, which is the claim proved).
- `?summary=year&year=125` → count 1; `year=999` → count 0;
  `summary=month`, `summary=year&season=Summer`,
  `summary=year&kind=death` → 400. **PASS.**

Teardown: recorded daemon pid already gone (stopped by
probe); teardown verified the restarted daemon pid 17715 as
this stack's port listener and SIGTERMed it, DF 17507
SIGKILLed, Xvfb 17493 SIGTERM; stack DOWN, `check` rc 0,
ports 5001/8770 free, main 5000/8766 still listening.

## Suite / ruff / self-review

Offline suite (exact AGENTS.md invocation, PYTHONPATH at the
worktree src): **8488 passed, 2 skipped, 13 deselected, 1941
subtests; 8 failed, all
`test_install_supervisor.py::TestInstallSupervisorStep2`** —
the known worktree-environment failures (same file: 10
passed in the main checkout, verified this track). Ruff
clean (history, daemon, routes_journal, the three test
files, probe). Pre-push self-review of the full diff done
before commit, no issues: untrusted input (records, query
filters, collect state) type-validated with malformed tables;
400s for ambiguous filters, never silent ignores; summary
helpers shared between season/year lines (no duplicated
blocks); docs match code; new route surface has offline
tests, not only the live probe.
