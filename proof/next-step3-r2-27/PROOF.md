# PROOF — R2-27 general question retrieval (next-step3)

Branch `track/next-step3` off main `895ccb0` (R2-27 yearly
merge, verified HEAD). VM only; main fort Zokunthob
(:99/5000/8766) never touched — both ports still listening
after teardown. Clean-machine clone untouched. No
merge/push/deploy.

Row choice: of R2-27 retrieval/causal, R2-28/30/31/32, R2-6,
R2-35, the smallest tractable step is R2-27's retrieval half
(seasonal + yearly summaries landed; causal linking remains).
R2-28/30/31 are zero-code design scale, R2-32 needs
meeting-screen staging, R2-6/R2-35 are multi-hour serial
benchmark runs. R2-27 stays OPEN after this: full causal
linking remains.

## What landed

- `history.search_history(state_dir, question, year=, season=,
  limit=)` — deterministic general-question retrieval over the
  season records, no model: stopwords dropped, accents folded,
  plurals stripped, question words synonym-mapped to record
  vocabulary (die→death, migrants→arrival, …). A record is a hit
  only when EVERY term appears in it (summary, season/year,
  event kind/dwarf/detail, building kind, job type, or a
  stock/population field with actual evidence — a null stock
  never matches its name). Hits chronological, limit keeps last
  N, each hit carries evidence: `matched_terms`, `matched_in`,
  matching `events`/`buildings`. No match returns [], never a
  near-miss. Malformed question (non-string, empty/stopword-only,
  >500 chars, >20 terms) and malformed filters raise
  TypeError/ValueError.
- `GET /v1/history?q=...` → `{"query", "hits", "count"}`;
  year/season/limit narrow; `q` with kind/dwarf/summary is 400,
  never silently ignored. Root-cause fix for blank `q=`:
  handler now parses query with `keep_blank_values=True`, so a
  blank value reaches validation (400) instead of vanishing.
- `docs/HISTORY.md`: retrieval section; causal linking named
  as the remaining R2-27 half.
- Tests: `TestSearchHistory` (6 tests: question→event evidence,
  every-term-must-match, accents/plurals/synonyms/building/job
  fields, null-stock honesty, filters/limit, malformed table),
  server route legs (hit, no-match, five 400s).

## Live proof — scratch :98 / RPC 5001 / daemon 8770

Stack recorded (`scratch/next-step3-r2-27/stack.json` in the
main checkout: daemon 22126, DF 21959, Xvfb 21945), save
`r227q-clean` copied from saves-clean. Probe: `probe.py` here.

- Loaded paused: date 125-04-01, tick 101323, citizens 7,
  drink 38. `GET /v1/history?q=when+did+anyone+arrive` → 200,
  count 0 (no records yet).
- Loop resumed 25 s (rule decider, 0 actions), paused; live
  read citizens 7, drink 38. Daemon stopped: run-end partial
  `125-summer.json`, population end 7, drink end 38, summary
  "Summer 125: 7 citizens, drink 38; 30 arrivals. (partial
  season)". First probe run proved live arrival events carry
  `unit_id`, not a dwarf name — probe asks by kind+season+year.
- Daemon restarted (pid 22301): `q=When did arrivals happen in
  Summer 125?` → 200, count 1, matched_terms
  [arrival, summer, 125], matched_in [events, season, summary],
  hit events exactly the record's 30 arrival events, summary
  identical, end values matching the live RPC read.
  `q=citizens drink` → count 1. No-match questions (`siege`,
  `arrivals siege`, `Nobody died`) → count 0. `q=arrival&year=125`
  → 1, `year=999` → 0. Blank q, stopword-only q, q+kind,
  q+dwarf, q+summary → 400. **PASS.**

Teardown: recorded daemon pid already gone (stopped by probe);
teardown verified restarted daemon 22301 as this stack's port
listener and SIGTERMed it, DF 21959 SIGKILLed, Xvfb 21945
SIGTERM; stack DOWN, `check` rc 0, ports 5001/8770 free, main
5000/8766 still listening.

## Suite / ruff / self-review

Offline suite (exact AGENTS.md invocation, PYTHONPATH at the
worktree src): **8494 passed, 2 skipped, 13 deselected, 1941
subtests; 8 failed, all
`test_install_supervisor.py::TestInstallSupervisorStep2`** —
the known worktree-environment failures (same file: 10 passed
in the main checkout, verified this track). Ruff clean
(history, handler, routes_journal, both test files, probe).
Pre-push self-review of the full diff done before commit, no
issues: untrusted question/filter input type-validated with
malformed tables and size caps; ambiguous filter combos 400,
never silent ignores; blank query values now reach validation
instead of vanishing; docs match code; new route surface has
offline tests, not only the live probe.
