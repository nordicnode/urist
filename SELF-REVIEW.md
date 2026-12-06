# SELF-REVIEW — m1-driver-action-timeout

Branch `track/m1-driver-action-timeout`, base `origin/main` @
`d67d48c`. Reviewer: the track agent (pre-push self-review).
Date: 2026-12-06. Changed files: `scripts/m1_driver.py`,
`tests/test_m1_driver_target.py`, plus proof scripts under
`proof/m1-driver-action-timeout/` (new).

## The diff, line by line

`git diff` (107 insertions, 6 deletions across the two files):

1. `scripts/m1_driver.py` — new `ACTION_POST_TIMEOUT_S = 660`
   with a grounding comment (600 s daemon build backstop +
   60 s / 10% margin; clothier measured ~180 s wall live).
   - Correct: the value is derived from the daemon-side bound,
     not guessed. 660 > 600, so every response the daemon can
     legitimately produce arrives before the client gives up.
     The next-longest daemon waits (other builders, task waits)
     are <= 120 s, so 660 covers the whole action/task path.
2. `post()` gains a `timeout: int = 120` parameter, passed to
   `_req`. Default unchanged: every existing `post()` caller
   that does not pass a timeout (daemon pause/resume,
   quicksave) behaves exactly as before.
3. `do_action(..., timeout: int = ACTION_POST_TIMEOUT_S)` and
   `run_task` pass 660. These are the only two callers on the
   game-action path (tick loop actions, stall-fallback tasks).
4. `set_paused` passes `timeout=120` explicitly. It goes
   through `do_action`, so without this it would silently
   inherit 660 s — and the run's exit path (finally block,
   two attempts) could then hang 22 minutes on a wedged
   daemon before warning. The 120 s pin keeps exit fast.
5. No other driver code touched: `_req`, `get`, `snapshot`,
   `catalog`, the tick loop, the stale-plan guard, preflight,
   the clock advance, and the model path are byte-identical
   (verified in the diff — the only hunks are the constant,
   `post`, `do_action`/`run_task`, `set_paused`).

## Scope check (against the brief)

- Driver script only: yes. No daemon code, no action, no tick
  budget, no catalog, no docs.
- No preflight guard weakened: the preflight function is
  untouched; its 120 s pause read stands.
- No decision logic changed: the driver proposes, parses, and
  scores exactly as before; only how long it waits for an
  action outcome changed.
- No timeout raised anywhere else on a guess: snapshot stays
  180 s, status/catalog/control reads keep their timeouts.
  `run_task` shares the constant because tasks go through the
  same POST path and the same class (task:brew) — the daemon
  task wait is 120 s, so 660 is coverage, not a behavior
  change for any task that answers.
- Fixtures: no game values invented. The one numeric fixture
  in the tests is the daemon's own backstop constant, imported
  from `dfagent_harness.actions` and pinned at 600.0 — if the
  daemon's backstop ever grows past the timeout, the test
  fails instead of silently reintroducing the bug.

## Tests

- 6 new tests (`TestActionPostTimeout` in
  `tests/test_m1_driver_target.py`): the 660 value, the
  backstop grounding (`ACTION_POST_TIMEOUT_S >
  DEFAULT_BUILD_WALL_BACKSTOP_S`, backstop == 600.0),
  do_action posts with 660, run_task posts with 660, control
  posts (pause/resume/quicksave) keep 120, set_paused keeps
  120. They stub `_req` with a recorder — no network, no game.
- Full offline suite (exact AGENTS.md invocation): 6943
  passed, 2 skipped, 13 deselected, 1519 subtests passed.
- `ruff check` clean on all changed files including the proof
  scripts (one unused import caught and fixed during the run).

## Live proof check

- BEFORE/AFTER are the real driver binary + real model +
  real game on the same pristine fort (see PROOF.md). The
  BEFORE run reproduces the exact defect (120.1 s timeout,
  build completed anyway, run log scores a failure); the
  AFTER run observes the completion (150.8 s wall, ok=true,
  actions_taken counts it). The site differs by model choice
  (BEFORE (100,96,65), AFTER [97,92,65]) — recorded honestly
  in PROOF.md, not hidden.
- The stuck control uses the real driver binary against a
  stub that never answers: timeout fires at 660.1 s, tick
  ends, run ends normally (max_ticks), exit 0. The stub stands
  in for a wedged daemon — the one case the real game cannot
  produce deterministically — and the control is labeled as
  such; it does not claim a real-game stuck build.
- The invalidated run 3 (`before-run-3.jsonl`, Broken pipe
  artifact from the runtime restart) is excluded from the
  proof and explained, not presented as evidence.

## Open findings

None. Two follow-ups belong to the coordinator (STATE.md):
the Free Pi model-id flake and the 8-commit drift on
origin/main. Neither blocks this merge.
