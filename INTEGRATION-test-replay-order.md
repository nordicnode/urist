# INTEGRATION — test-replay-order: test_replay_two_logs ambient-state leak

Branch: `test-replay-order`, base `2c93a9c` (VG-12).
Scope: one test only (`tests/test_evaluation.py::TestEvalRunCLI::test_replay_two_logs`).
No production code changed. No push — coordinator merges.

## Problem

`test_replay_two_logs` replays two synthetic one-day logs
(`_synthetic_log`: diary_citizens 7→7, ticks 101323→102523, date
125-04-01) via `eval_run.main(["replay", ...])` and expects
`median composite: 93.7`. It computed `81.7` — a 12.0 drop — and
failed:

- alone on `2c93a9c` (and alone / file-alone on `083f507`),
- in the full offline suite on `af25c38` and `2c93a9c`
  (the single failure: 2647 passed, 1 failed),
- while it had passed in the full offline suite on `083f507`
  (2631 passed) and `88c2f88` (2619 passed).

93.7 is the correct no-store figure for this fixture (see the
comment at `test_evaluation.py:192` — "93.7, not 96.2: GLM P4 —
the synthetic log has no store"); 81.7 is the wrong score.

## Root cause

The test called `replay` with **no `--store` / `--events`**, so
`eval_run._resolve_store` / `_resolve_events`
(`scripts/eval_run.py:98-126`) resolved the **live daemon state
dir** (`~/.config/df-agent-harness/world.db`,
`.../events.jsonl`) and scored the synthetic logs against the
real fort's Store. That is by design for real replays (GLM P4:
replay scores with the Store like a live run) — but a synthetic
fixture must not depend on whatever the live fort has done.

The live `world.db` on this machine holds death rows inside the
synthetic log's window (year 125, year-local ticks 101323–102523;
absolute 50501323–50502523):

- unit 5488 @ 50501527 and 50502001, unit 5492 @ 50501964 and
  50502060, all cause `unknown — no history recorded for this dwarf`
  (LP-9 death-backfill rows).

`compute_score` then takes the store as the deaths authority
(`store_covered = True`): 4 rows × kind "other" (−10 each in
`lives_score`) → lives 100 → 60. Lives weighs 30, so the
composite drops exactly 30 × 0.40 = 12.0: 93.7 → 81.7. Verified
directly: `compute_score` on the synthetic log with no store
gives 93.7 (lives 100, needs 75, competence 90, milestones
first bed + first brew); with `XDG_CONFIG_HOME` pointed at an
empty dir the test passes alone; with the live store it fails.

The live `events.jsonl` currently has no threat/hostile_spawn
events in the window, so it does not move the composite today —
but it is the same latent hazard (it could change milestones /
threats), and `_resolve_events` hardcodes `Path.home() /
".config" / ...`, ignoring `XDG_CONFIG_HOME`, so env-var
isolation alone would not cover it.

On "order dependence": the failure is **ambient-state
dependence, not test-order dependence**. No test in the suite
touches the live `world.db` (checked: the `mock.patch`es of
`default_world_db_path` in the m1-driver tests are all
context-managed; the full suite run on the unfixed code fails
the test too, so no earlier test neutralises it). The earlier
full-suite passes on `083f507`/`88c2f88` were runs made before
the live store gained those in-window death rows (the fort's
later play + the LP-9 backfill wrote them); the "fails alone on
`083f507`" runs happened after. The symptom looks like order
dependence when the ambient state changes between runs. Either
way, pinning the test's store/events inputs cures it: the test
no longer reads anything outside its own temp dir.

## Change

`tests/test_evaluation.py`, `test_replay_two_logs` only: pass
explicit `--store <tmp>/no-such-world.db` and `--events
<tmp>/no-such-events.jsonl` to the replay invocation. A missing
store file makes replay warn and fall back to the log alone
(the established pattern in
`tests/test_eval_run.py::test_replay_without_store_file_falls_back`);
this pins the no-store premise the 93.7 expectation is built
on. Comment in the test records why. No scoring/eval production
code needed changing — the scoring is correct; the test was
feeding it the wrong store.

## Tests (all on this worktree, `.venv/bin/python -m pytest`)

- Single test alone: **1 passed**.
- Whole `tests/test_evaluation.py` alone: **67 passed, 1 skipped**
  (was 66 passed, 1 failed, 1 skipped).
- Full offline suite (AGENTS.md offline invocation):
  **2648 passed, 2 skipped, 13 deselected, 333 subtests passed**
  (was 2647 passed, 1 failed on the unfixed code).
- `ruff check tests/test_evaluation.py`: clean.

## Gate

- Offline suite green as above; ruff clean on the touched file.
- Fix commit: head of branch `test-replay-order` (one commit on
  top of `2c93a9c`).

## Open questions

- None for this track. Note for the coordinator: any other test
  that drives `eval_run replay` without `--store`/`--events`
  would carry the same hazard — a grep shows
  `test_replay_two_logs` was the only one; the replay tests in
  `test_eval_run.py` already pass `--store` explicitly.
