# HANDOVER — track/outcome-verify

Survival critical path #3 (proof/food-chain/PROOF.md): outcome
verification + route escalation. Full evidence in PROOF.md
beside this file.

## What landed on the branch

- `src/dfagent_harness/outcome.py` (new, pure): survival route
  classification, per-route metrics/windows, OutcomeTracker
  (expected outcome -> verified/failed/dropped by peak metric
  movement; bounded failed-route bans; unknown metric never
  fails; rewind drops; repeat ok never extends deadline).
- `src/dfagent_harness/planner.py`: summary `livestock`;
  Planner records expectations on executed ok survival actions
  (`outcome_expected`), verifies at tick start
  (`outcome_verified`/`outcome_failed`/`outcome_dropped`),
  drops repeats of failed routes and injects the next route
  (`outcome_escalated`: food gather->cook->butcher->fish->farm,
  drink brew->gather->farm) or one blocked diagnosis naming
  every missing route (`outcome_blocked`). Fish and
  slaughter-after-shop are named missing routes (no fishery
  kind / fishing / slaughter action exists yet). status()
  carries outcome_pending / outcome_failed_routes.
- `tests/test_outcome_verify.py`: 14 tests.
- `docs/PLANNER.md`: outcome verification section.
- `proof/outcome-verify/`: PROOF.md, driver.py, success/fail
  logs + journals, stack.json.

## Gate (uniform bar)

- Live scratch proof (:117 / RPC 5017 / HTTP 8802, starving
  Zokunthob copy): succeeding gather verified (eat_now 0->11,
  outcome_verified); staged no-yield gather (24 jobs suspended)
  failed after its window (eat_now peak 0) and escalated to
  butcher — shop #10 built stage 3, expectation recorded,
  gather banned. An earlier no-site tick produced the blocked
  diagnosis naming cook/butcher/fish/farm. Attribution is
  fort-level (recorded in PROOF.md).
- Offline suite (exact AGENTS.md invocation): 8571 passed,
  2 skipped, 8 failed — all 8 the known worktree
  install-supervisor failures (live-save pointer / no
  third_party tree in worktree; same 8 as food-chain).
- Ruff clean (`ruff check src/ tests/` + driver).
- Pre-push self-review: diff re-read as critic. Malformed
  input: classify/metric_values/record/observe all degrade to
  None/no-verdict on junk (tested); escalation wrapped so a
  failure (incl. journal write failure under disk quota, hit
  live) never kills the tick. No new public endpoint. Known
  limits: tracker is per-daemon-run (restart forgets pending
  expectations and bans; journal outcome_* rows are the record
  for a future rebuild); metric attribution is fort-level, not
  per-route yield; butcher/farm expectations verify the
  infrastructure step (shop/plot built), not eventual yield.
- Teardown verified: stack DOWN (DF 45531, Xvfb 12633 gone;
  daemon 16093 stopped earlier), ports 5017/8802 free,
  display :117 gone, scratch remote-server port restored
  5001. Merge gate: `teardown_scratch.py check --stack
  proof/outcome-verify/stack.json` should exit 0.

## Coordinator notes

- No merge / main push done by this track.
- Follow-ups worth filing: slaughter action (butcher route
  dead-ends at shop-built), fishery kind + fishing action,
  journal rebuild of outcome bans across restarts (LP-6
  shape), per-route yield attribution if fort-level peak
  proves too generous live.
