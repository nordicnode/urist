# INTEGRATION — Decision-log window, Step 1: recording (kwargs + statuses + tick index)

Branch: `track/decision-log-step1`, from origin/main `5c72dd8`.
Worktree: `/home/hatch/workspace/df-agent-harness-worktrees/decision-log-step1`.
Offline-only track: no daemon, no live game, no RPC, no live tests. No push.

Design: `~/workspace/goals/dwarf-fortress-0-47-05-autonomous-play-harness/hidden_files/decision-log-window-design.md`, section 5, Step 1.

## What changed

`src/dfagent_harness/planner.py` only (Journal + `Planner.tick`).

### 1. Journal schema: `kwargs` + `status` columns, `decisions_tick` index

- `decisions` gains `kwargs TEXT` (the decision's parameters as JSON)
  and `status TEXT` (`executed` / `failed` / `logged` / `deferred` /
  `blocked` / `backoff`).
- `CREATE INDEX IF NOT EXISTS decisions_tick ON decisions(tick)` —
  `decisions_in_range` was a full table scan.
- `Journal._migrate()` runs in `__init__` after the schema script:
  a pre-step-1 `journal.db` gets the two columns via `ALTER TABLE`
  (both nullable) and the index. Idempotent — a fresh DB already has
  everything, re-opening a migrated DB is a no-op. Old rows read back
  with `kwargs=None` and `status=None` ("not recorded").

### 2. `log_decision` records kwargs + status

- New `status` parameter. Every internal call site passes it
  explicitly; when omitted it is derived from `ok` (True ->
  "executed", False -> "failed", None -> NULL, i.e. not recorded).
- `kwargs` is stored with `json.dumps(decision.kwargs, default=str)`
  — a tuple `pos` round-trips as a JSON array, an unserialisable
  value is stringified rather than failing the tick, and a kwargs
  that still cannot serialise stores NULL.

### 3. `tick()` journals the deferred / blocked / backoff branches

Previously these three branches only appended to the returned
`records` list — the decision existed only in daemon stdout until
the log rotated (the design's "deferred hole"; the VM journal held
zero rows mentioning "defer"). Now each is one `log_decision` call
(`ok=None`, `took_ms` unset) with a result naming the cause:

- deferred: `"deferred: action cap reached (N per tick)"`
- blocked: `"blocked: <loop-detector reason>"` (from the `_failed`
  record; `"unknown cause"` if the record carries no reason)
- backoff: `"backoff: <goal_key> failed Ns ago"`

The existing paths pass their status explicitly too: `"log"` actions
-> `"logged"`, `"pause"` -> `"executed"` / `"failed"`, and `_record`
-> `"executed"` / `"failed"`. The returned `records` list is
unchanged in shape (it already carried `status` + `kwargs` via
`to_dict()`).

### 4. Read paths return the new fields

`recent_decisions` and `decisions_in_range` now select `kwargs` and
`status` and return them in each dict — so `/v1/journal` returns
them with no route change (it already serves `recent_decisions`).
`Journal._kwargs_from_db` parses the stored JSON defensively: NULL
(pre-step-1 row), non-JSON text, or valid JSON that is not a dict
all read as `None` — never a raise, never a guessed dict.

## Design decisions recorded

- **Status derivation, not NULL, for `ok`-known rows.** A caller
  that passes `ok` without a status gets `executed`/`failed` derived
  from it, so the column is populated even for any future caller
  that does not know about statuses. `ok=None` stays NULL — a
  decision whose outcome is genuinely unknown is "not recorded",
  not invented.
- **No pruning, no thread-safety fix here.** Deferred rows are the
  majority of considered decisions on a busy fort, so the journal
  will grow ~5–10x faster (design §4.1 names this cost; the GLM
  pattern-5 pruning conversation happens alongside, not here).
  Journal thread safety (GLM T2a) is explicitly step 2's work, per
  the brief — not touched.
- **No throughput queue view here.** This step only records the
  rows the pending-queue view will read; the view itself is the
  separate throughput track. `tick()`'s branches are the single
  shared recording point — the throughput track must not add a
  second one.
- **Result strings, not a separate reason column, for why a
  decision was deferred/blocked/backed-off.** The `status` column
  is the filterable fact; the human-readable cause lives in
  `result` alongside every other outcome, matching how the
  executed path already records cause + fix there.

## Files touched

- `src/dfagent_harness/planner.py` — Journal schema + `_migrate`,
  `log_decision`, `recent_decisions` / `decisions_in_range`,
  `Planner.tick` deferred/blocked/backoff/log/pause branches,
  `Planner._record`.
- `tests/test_planner.py` — 9 new tests (see below).
- This file.

## Proof bar (step 1, from the design)

- [x] Offline: a planner tick that defers a decision leaves a row
  with `status='deferred'` and the kwargs in the journal
  (`test_tick_journals_deferred_decision_with_kwargs`; same for
  blocked and backoff). `/v1/journal` returns it — the route
  serves `recent_decisions`, which now includes `kwargs` and
  `status` (verified by the read-back assertions, not by a live
  HTTP call).
- [x] Offline suite green + ruff clean (see Verification).
- [ ] **Live proof (coordinator, after merge):** a live planner
  tick that defers a decision leaves a row with
  `status='deferred'` and the kwargs in the daemon's `journal.db`;
  `/v1/journal` returns it. Not done here — this track is
  offline-only by brief.

## Tests

New, in `tests/test_planner.py`:

- `JournalDecisionLogTests` (5):
  `test_log_decision_stores_kwargs_and_status` (tuple pos
  round-trips as a JSON array; index exists on a fresh DB),
  `test_status_derived_from_ok_when_omitted`,
  `test_unserialisable_kwargs_never_fails_the_write`,
  `test_legacy_db_migrates_and_old_rows_read_not_recorded`
  (legacy schema built with raw sqlite3, old row reads
  kwargs/status None, migration idempotent on re-open, new rows
  record normally),
  `test_malformed_kwargs_reads_as_none` (non-JSON text and valid
  non-dict JSON both read as None — the malformed-input table
  for `_kwargs_from_db`, the only new function parsing stored /
  untrusted input).
- `PlannerTickDecisionLogTests` (4, `decide()` mocked, `act()`
  mocked ok): `test_tick_journals_deferred_decision_with_kwargs`,
  `test_tick_journals_blocked_decision_with_reason` (drives a real
  severity-2 loop block first, then asserts the blocked journal
  row carries the loop's reason and `act()` was never called),
  `test_tick_journals_backoff_decision`,
  `test_tick_journals_log_action_as_logged`.

## Verification

- `.venv/bin/python -m pytest tests/test_planner.py -q`:
  **173 passed, 18 subtests passed** (includes the 9 new tests;
  `-k DecisionLog` selects exactly those 9).
- Full offline suite (prescribed invocation):
  `.venv/bin/python -m pytest tests/ -q
  --ignore-glob='tests/*_live.py' -k "not TestBriefingsLive and not
  TestCatalogLive and not TestDiagnoseLive and not TestSitesLive and
  not TestTasksLive and not TestWikiLive"`:
  **3356 passed, 2 skipped, 13 deselected, 686 subtests passed**.
- `ruff check src/dfagent_harness/planner.py tests/test_planner.py`:
  **all checks passed**. (`ruff format` is not the repo bar —
  `ruff.toml` states the project never adopted it; the CI lint job
  runs `ruff check` only.)
- Note: the worktree has no `.venv` of its own (worktrees do not
  carry it); tests were run with the main checkout's
  `~/workspace/df-agent-harness/.venv/bin/python`. The test files
  resolve `src` from their own worktree path, so the code under
  test is this branch's.

## Pre-push self-review (author as critic)

- Untrusted input: only `_kwargs_from_db` parses stored input —
  NULL / non-JSON / non-dict all read as `None`, never raise;
  covered by the malformed-input test. `json.dumps(..., default=str)`
  on planner-owned kwargs cannot fail the tick (try/except ->
  NULL). The SQL column list is a class constant concatenated
  into the query, never user input (an earlier f-string form was
  replaced with concatenation to match repo style).
- Error paths: a failing journal insert in the new branches fails
  the tick exactly as the pre-existing executed-path inserts
  already did — no new failure mode, no swallowed error. Each new
  branch is one SQLite insert: no extra collects, no model calls,
  no tick-thread cost beyond what executed decisions already pay.
- No duplicated blocks; the two readers share `_decisions_from_rows`
  and the column/key tuples. No stale comments or docs: no doc
  states the journal schema columns, so none needed updating;
  `tick()`'s docstring ("one record per decision considered")
  is still accurate.
- No new public endpoint: `/v1/journal` is unchanged and needs no
  new offline route test (its shape is covered by the Journal
  read-back tests).
- Outcome: **no issues found**.
