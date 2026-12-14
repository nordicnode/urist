# PROOF — R2-28 capture / synthesis / briefing fold-in

Branch `track/r2-28-capture` off main `d9454b9`. VM only; main
fort (:99/5000, daemon 8766) never touched — both still
listening after teardown. No merge/push to main, no deploy;
coordinator gates merge/deploy.

Row: R2-28 remainder after deviation detection (`2411808`):
automatic candidate capture (fort identity + absolute tick),
synthesis, briefing surfacing. R2-28 stays OPEN after this:
model-written synthesis is not built (synthesis here is
deterministic), capture mints only outcome-verified
food/drink routes, and acted-where-no-suggestion / idle ticks
do not mint.

## What landed

- Journal capture record: planner journals `fort`, `save_dir`,
  and `abs_tick` on every `suggestion_offered` event (fort
  identity from the status collect, absolute tick only on a
  real game clock — the planner-tick fallback journals null).
  `deviation.detect` carries them plus the verdict event's
  id + absolute tick (tick+year columns).
- `capture.py`: a worked deviation mints a skill candidate
  with no caller — sequence/params verbatim from the journal
  (unknown params refuse, never drop), reason verbatim
  (over-long refuses, never truncates), evidence
  fort/tick-range/before-after from the journal record,
  event tag from the outcome route (food→`low_food`,
  drink→`low_drink`). A second distinct verdict promotes;
  the same verdict credited to several ticks is one success.
  Capture is watermark-scoped so a candidate dropped on
  re-test stays dropped. Refusals are named in the lesson
  evidence (pre-capture records refuse on missing fort
  identity, pinned by test).
- Synthesis: each reflection run writes a deterministic
  synthesis (headline, bounded lines, per-event lines,
  counts, deviation rates) into `reflection.json`, returned
  by `GET /v1/reflection` and the run result (with the
  capture report). Not model-written prose.
- Briefing fold-in: attention briefings carry promoted
  skills declared relevant to their kind (option with
  evidence, never an instruction), deviation lessons, and
  synthesis lines — bounded 2/2/2 per kind, candidates never
  folded in. Wired through daemon tick snapshot, HTTP
  snapshot, and `GET /v1/attention`; corrupt stores degrade
  to no offerings with a journaled error, never a dead tick.
- Docs: SKILLS.md, HARNESS_ROLE §2.8. Tests:
  `tests/test_capture.py` (mint→promote→briefing chain,
  same-verdict-one-success, dropped-stays-dropped,
  pre-capture refusal, malformed table, offering bounds)
  plus updated deviation journal/lesson expectations.
  Fixtures are the live journal shapes from the deviation
  proof (hal rows, hashed goal_key, outcome detail strings).

## Live proof — scratch :98 / RPC 5001 / daemon 8770

Stack recorded (`scratch/r2-28-capture/stack.json` in the
main checkout: daemon 39166, DF 39001, Xvfb 38941). Probe:
`probe.py` in this folder; results in
`scratch/r2-28-capture/results.json` (main checkout).
Daemon loop RUNNING, `decider: external`,
`reflection_interval_s=5`, `reflection_threshold=5`. The
probe reads `GET /v1/decider/prompt`, extracts the suggestion
in force, and posts a deliberately deviating `task:gather
{count: 3}` fresh each tick.

- Loaded paused: 125-04-01, tick 101323, citizens 7, drink 38.
- Suggestion in force all four ticks: build a still first
  (job `build_still`); journaled records carry
  `fort: Erushtathtat`, `save_dir: r228c-clean`,
  `abs_tick: 50501323` etc. Hal gather rows 5/9/13/17, ok=1.
- Outcome tracker verified two distinct verdicts from the
  game: `eat_now 32 -> peak 35` and `eat_now 35 -> peak 37`.
  Deviations: model_ticks 3, deviated 3, worked 3, rate 1.0
  (three worked ticks, two distinct verdicts).
- Capture minted then promoted
  `dev-task-gather-808be97d7f`: successes
  [50501323→50507946, 32→35] and [50507946→50510155, 35→37],
  fort `Erushtathtat (r228c-clean)`, events `[low_food]`,
  reason verbatim. Lesson evidence capture:
  `promoted skill dev-task-gather-808be97d7f`.
- Synthesis (run 5, deterministic): headline `3 lesson(s),
  0 candidate(s), 1 verified skill(s)`, `by_event.low_food`
  carries the deviation line + `verified skill
  dev-task-gather-808be97d7f: 2 live successes, offered on
  low_food`.
- Briefing surfacing: low food staged in the scratch fort
  (18 edible items forbidden via DFHack — disclosed staging;
  the clean base never presents `low_food` while gathering).
  `GET /v1/snapshot` attention then carried `[P1] Food is
  CRITICAL: 5 edible units left` with briefing lines
  `Verified skill (option, not an instruction):
  dev-task-gather-808be97d7f -- task:gather {'count': 3}
  (2 live successes; eat_now 35 -> 37)`, `Lesson: ...`, and
  two `Synthesis: ...` lines; `GET /v1/attention` carried
  the same offering structured. Game advanced
  101323 -> 113707.

## Suite / ruff / teardown

- Offline suite (exact AGENTS.md invocation): 9090 passed, 2 skipped, 13 deselected, 1963 subtests.
- Ruff clean on changed src/tests/probe.
- Scratch torn down verified DOWN: teardown rc 0 (daemon
  SIGTERM grace expired under load, SIGKILLed; DF SIGKILLed
  by pid; Xvfb SIGTERM), check rc 0, ports 5001/8770 free,
  main 5000/8766 still listening, another track's X172
  untouched.

## Honest limits

- Synthesis is deterministic distillation, not model-written
  prose; no model call is wired into reflection.
- Capture mints only what the outcome tracker verifies
  (food/drink survival routes today); other tactics still
  capture manually via `POST /v1/skills`.
- Acted-where-no-suggestion is counted, not captured; idle
  model ticks write no rows and stay invisible.
- The verdict judges a route, not an actor: a rule-engine
  gather in the same window can supply the rise a deviation
  is credited with (existing deviation semantics, unchanged).
- Briefing fold-in fires only when a relevant attention item
  fires; the live low-food state was staged (disclosed
  above), the mechanism and rendering are the real path.
