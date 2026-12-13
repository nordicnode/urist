# PROOF — R2-28 remainder: automatic deviation detection

Branch `track/r2-28-remainder` off origin/main `810e5f6`. VM
only; main fort Zokunthob (:99/5000/8766) never touched — ports
still listening after teardown. No merge/push to main, no
deploy; coordinator gates merge/deploy.

Row: R2-28 remainder after skill library (`516cdd4`), event
pre-fetch (`a9cb55e`), reflection (`08d8d8b`). This slice is
deviation detection (HARNESS_ROLE §6.2 step 1), the gate for
automatic capture. R2-28 stays OPEN after this: automatic
candidate capture from a detected deviation, model-written
synthesis, and folding pre-fetched skills/lessons into
attention briefings remain.

## What landed

- `deviation.py` — pure detection over journal rows.
  `suggestion_job(text)` extracts the job a suggestion names
  (explicit catalog forms first, earliest mention wins, then
  scoring's prose patterns); `action_job(action, kwargs)`
  normalises journal action forms (`task:cook`,
  `designate_gather`, `queue_job`+job, `build_workshop`+kind).
  `detect(decisions, events)` joins model rows (`hal` /
  `llm:<model>`) to the `suggestion_offered` event in force,
  classifies each model tick followed / deviated (worked /
  failed / pending) / no-suggestion / no-job, and returns the
  §8.2 aggregates (deviation rate, deviation success rate).
  Worked requires mechanical evidence: deviating row `ok=1`
  AND the route's first outcome verdict `outcome_verified`
  (the tracker's before/peak metric read). `ok` alone is not
  improvement; a failed verdict first means a later same-route
  success does not credit the deviation. Route matching bridges
  the hashed composed-task goal_key (`task:gather:f40fc3c5`)
  to the verdict's need goal (`food:gather`) via the
  `outcome_expected` parenthetical — found live, see below.
- Journal record: planner journals one `suggestion_offered`
  event (JSON `{suggestion, job}`, nulls included) before
  deciding on every tick a model decider could decide from;
  daemon stashes the assembled suggestion and passes it through
  `planner.tick(suggestion_text=...)`. Rule ticks journal
  nothing. A journal failure never kills the tick.
- Reflection: new `deviation_worked` lesson kind (one per
  action/goal/suggestion-job pattern, count = worked ticks,
  evidence = suggestion, model's reason verbatim, kwargs,
  outcome detail, parsed metric, decision ids, ticks);
  `GET /v1/reflection` also carries `deviations` counts/rates.
  Reflection does NOT mint a skill candidate: the journal
  records no fort identity or absolute tick, and inventing
  either would fabricate evidence. `outcome_verified` /
  `outcome_failed` now weigh in the importance trigger (3/5).
- Docs: SKILLS.md (lesson + remainder), HARNESS_ROLE §2.8.
  Tests: `tests/test_deviation.py` (11: job extraction incl.
  the exact live still suggestion, live action forms,
  followed/deviated/worked/failed/pending, rule/unassigned
  exclusion, stale-outcome and hashed-goal-key bridges,
  malformed table, reflection lesson + idempotence, planner
  journaling legs). Fixtures write through the real Journal;
  shapes copied from the live S2 journal (decider
  `llm:qwen4-35b-a3b`, outcome detail strings verbatim).

## Live proof — scratch :98 / RPC 5001 / daemon 8770

Stack recorded (`scratch/r2-28-remainder/stack.json` in the
main checkout: daemon 61806, DF 61737, Xvfb 61722). Probe:
`probe.py` in this folder; results in
`scratch/r2-28-remainder/results.json` (main checkout).
Daemon loop RUNNING, `decider: external`,
`reflection_interval_s=5`, `reflection_threshold=5`. The probe
reads `GET /v1/decider/prompt` (the exact model input),
extracts the suggestion in force, and posts a deliberately
deviating action fresh each tick.

- Loaded paused: 125-04-01, tick 101323, citizens 7, drink 38.
- Suggestion in force all three ticks: build a still first
  (`build_workshop kind=still ... Only then queue_job brew`),
  journaled `suggestion_offered` job `build_still`. Probe
  deviated with `task:gather {count: 3}` (hal rows 5, 9, both
  ok=1, goal_key `task:gather:f40fc3c5`).
- Outcome tracker verified the deviating route from the game:
  `food:gather via task:gather: eat_now 32 -> peak 33 within
  window`. Game advanced 101323 -> 108312.
- `GET /v1/reflection`: deviations `{model_ticks: 2, followed:
  0, deviated: 2, worked: 2, failed: 0, pending: 0,
  deviation_rate: 1.0, deviation_success_rate: 1.0}` and a
  `deviation_worked` lesson count 2 (decision ids 5+9, metric
  eat_now 32->33, reason verbatim, first_seen_run 3) distilled
  by the reflection thread. No skills.json minted.
- Two live finds fixed before the passing run, both now pinned
  by tests with the exact live strings: (1) job extraction
  picked the later `queue_job brew` over the earlier
  `build_workshop kind=still` — earliest mention now wins;
  (2) verdict matching by (goal_key, action) never matched
  composed-task rows (hashed goal_key vs need goal) — bridged
  via `outcome_expected`. The aborted run's journal re-detects
  as worked 3/4 under the fixed matcher.

## Suite / ruff / teardown

- Offline suite (exact AGENTS.md invocation): 9048 passed, 2 skipped, 13 deselected, 1963 subtests.
- Ruff clean on src/ + new tests/probe.
- Scratch torn down verified DOWN: teardown rc 0 (daemon
  SIGTERM graceful, DF SIGKILLed by pid, Xvfb SIGTERM), check
  rc 0, ports 5001/8770 free, main 5000/8766 still listening.
  Two aborted probe runs earlier the same session were also
  torn down and check-verified DOWN (stale X98 socket removed
  by hand after the kill took the process tree; no other
  track's stack touched).

## Honest limits

- Idle model ticks (no actions, no rows) are invisible to
  detection; deviation rate is over model ticks that acted.
- Acted-where-no-suggestion is counted (`no_suggestion`), not
  called deviation — it is most ticks and would flood signal.
- Routes with no outcome expectation stay `pending` forever;
  worked is only ever claimed on a verified metric rise.
- Detection does not capture: minting a candidate needs fort
  identity + absolute tick in the journal (named remainder),
  and briefing fold-in / model-written synthesis are untouched.
