# PROOF — R2-28 reflection/dreaming outside the tick loop

Branch `track/r2-28-reflection` off main `3791784`. VM only; main
fort Zokunthob (:99/5000/8766) never touched — ports still
listening after teardown. No merge/push to main, no deploy;
coordinator gates merge/deploy.

Row: R2-28 remainder after skill library first slice (`516cdd4`)
+ event pre-fetch (`a9cb55e`): reflection/dreaming outside the
tick loop. R2-28 stays OPEN after this: automatic deviation
detection, model-written synthesis, and folding pre-fetched
skills/lessons into attention briefings remain.

## What landed

- `reflection.py` — deterministic, no model call.
  `assess()` scores journal rows since the last watermark
  (failed decision 3, success 1, named important daemon events
  3–10, daemon chatter and the startup `new_arrival` baseline
  flood zero — the first live run proved counting chatter makes
  reflection due with no decisions read, so only named kinds
  weigh). `reflect()` runs only when importance reaches the
  threshold (default 20) or forced; not-due writes nothing.
- Lessons distilled from the whole journal + history season
  records + skill library, upserted by pattern key into
  `<state_dir>/reflection.json` (atomic, corrupt fails loudly,
  counts recomputed so re-runs are idempotent):
  `repeated_failure` (one action+goal_key failed ≥2),
  `shared_cause` (≥3 failures, ≥2 actions, exact same recorded
  result text), `skill_proposal` (identical catalog action+params
  succeeded at ≥2 distinct ticks, not in library — a proposal
  with `needs_evidence`, never a minted candidate: the journal
  holds no before/after metric read), `skill_reinforced`
  (matches a library record, referenced by name),
  `history_pattern` (death/siege/mood/distress in ≥2 seasons).
- Periodic path: daemon's own `dfh-reflection` thread
  (`reflection_interval_s` default 60, `reflection_threshold`
  default 20, both config-validated), journaling
  `reflection_run` / `reflection_error` (once per distinct
  error). Never on the planner tick, never touches the game.
- Routes: `GET /v1/reflection` (assessment/lessons/runs,
  `?threshold=`), `POST /v1/reflection/run` (`{}`, `force`,
  `threshold`); malformed bodies/filters 400, never 500.
  Lessons offered on demand only; nothing injected into
  snapshot/briefings.
- Docs: SKILLS.md reflection section + remainder, HARNESS_ROLE
  §2.8. Tests: `tests/test_reflection.py` (10: trigger,
  chatter-zero, distillation kinds, reinforcement, idempotence,
  history pattern, config validation, corrupt/malformed table,
  route legs) + documented-routes entries. Fixtures write
  through the real `Journal.log_decision`.

## Live proof — scratch :98 / RPC 5001 / daemon 8770

Stack recorded (`scratch/r2-28-reflection/stack.json` in the
main checkout: daemon 9115, DF 8600, Xvfb 8568). Probe:
`probe.py` in this folder; results in
`scratch/r2-28-reflection/results.json` (main checkout).
Daemon loop RUNNING (rule decider plays the fort),
`reflection_interval_s=5`, `reflection_threshold=5`, planner
budgets raised so decisions execute instead of deferring.

- Loaded paused: 125-04-01, tick 101323, citizens 7, drink 38.
- Planner played real ticks (tick → 108171; journal decisions
  11 ok / 3 failed). The reflection thread — not a planner tick,
  not the probe — ran 3 passes on importance alone (8, 5, 7),
  each journaled `reflection_run`, no `reflection_error`.
- Run 3 distilled a real lesson from the live journal:
  `repeated_failure` — `ui:appoint_noble (nobles:manager)`
  failed 2 times (decision ids 4 and 14, ticks 101323 and
  107837, result "no Dwarf Fortress window found on display
  :98"), read back over `GET /v1/reflection` and on disk in
  `reflection.json` (watermark decision 14 / event 72 after
  the forced re-run).
- Forced re-run (`POST /v1/reflection/run {"force": true}`):
  ran, lesson counts unchanged-or-grown, no duplicates.
  Not-due leg (`threshold: 100000`): 200, `ran: false`.
  Malformed legs (bogus filter, non-int threshold, non-bool
  force, zero threshold, unknown body key): all 400.

Teardown: `teardown_scratch.py teardown` rc 0 (daemon 9115
SIGTERM graceful, DF 8600 SIGKILLed, Xvfb 8568 SIGTERM; stack
DOWN, ports free), `check` rc 0. Main 5000/8766 still
listening; only X99 (+ another track's X112) in /tmp/.X11-unix.
Two earlier probe attempts were killed by hand (event-weighting
fix; planner budget deferral) — their stacks were verified
down by port/process checks and stale X98 sockets removed;
the recorded-stack teardown above is the final run's.

## Verification

- Focused: test_reflection + test_skills +
  test_documented_routes 21 passed.
- Full offline suite (exact AGENTS.md invocation): 8534 passed, 2 skipped, 13 deselected, 1941 subtests, + 8 known worktree install-supervisor failures (test_install_supervisor.py 10 passed in main checkout).
- Ruff: clean (`ruff check src/ tests/test_reflection.py
  tests/test_documented_routes.py proof/r2-28-reflection/`).
- Pre-push self-review gate: full diff re-read as critic —
  untrusted input (route body/query validation, stored lesson
  shape, journal kwargs parse failure skips proposal, corrupt
  journal/history/skills/reflection stores fail by name),
  error paths (400 never 500; daemon thread journals once per
  distinct error and keeps going; stop joins reflection thread
  bounded), no tick-path code touched, offline tests hit both
  new routes. Findings: event chatter weighting (fixed live,
  above); unused import (fixed); HTTP-force vs daemon-thread
  store race (fixed with an in-process lock). No other issues.
