# Self-review — planner-map-name-suspend

Pre-push gate, 2026-12-06 ~21:00 PT. Branch
`track/planner-map-name-suspend`, base `origin/main` `3010fcb`
(rebased from `85d6bf4`; upstream moved only in `HANDOVER.md`).

## Change summary

- `src/dfagent_harness/planner.py` (+24): in `_finish_action`'s
  suspend/resume map block, resolve the recording unit from
  `result.detail["unit"]` when it is a valid int, before the
  `isinstance(_unit, int)` gate. No other behaviour touched:
  `effective_ok` / `already_gone` gating, the eat vs construction
  routing (goal-key prefixes), the VG-35 SET semantics, and the
  journal row are all unchanged. `d.kwargs` is not mutated.
- `tests/test_planner.py` (+173): 7 regression tests (5 eat, 2
  construction) driving `_finish_action` directly with
  live-grounded fixtures (citizen #15196 Edëm Ulzesttulon, job
  #5754 PickupEquipment — the values those test classes already
  use; no invented game values).
- `proof/planner-map-name-suspend/`: `start_scratch.py`,
  `scratch_client.py`, `post.py`, `direct_probe.py`, `PROOF.md`,
  this file. Scratch-only helpers; no harness code.

## Checks performed (all by hand, this session)

1. Read the brief, both HANDOVER entries (stale-suspend `0cc3139`,
   stuck-brew-jobs `b53e64e`), the recording site, `_set_job_suspended`
   (name resolution + detail), `_find_citizen` (exact-name, first
   match), `rebuild_eat_suspended` + `eat_suspend_history`
   (rule-rows only — no rebuild change needed), the validator's
   typed-id rules (`NAME_OK_PARAMS` includes suspend/resume unit),
   and the edem-chain-gap diff (SET shape — fix is orthogonal).
2. Verified the new tests fail on baseline (4 fail / 3 pass with
   the fix stashed) and pass with it — the tests discriminate.
3. Full offline suite with the exact AGENTS.md invocation: 7394
   passed, 2 skipped, 13 deselected, 1629 subtests (236.36 s).
   `ruff check src scripts tests`: all checks passed.
4. Live: baseline full-HAL-route bug reproduction (journal row 66,
   ok=1, count stayed 0); fixed direct probe against the live
   game (eat map `{5412: 332}` → `{}`, construction `{5412: {332}}`
   → `{}`, live flags verified, unknown name fails closed);
   baseline direct-probe control fails exactly at the map assert.
   Scratch fort left clean (job #332 resumed, flag False).
5. Re-checked the map shape before finalising: `origin/main` is
   `3010fcb`, `_eat_suspended` is still `dict[int, int]` there;
   edem-chain-gap is still an unmerged local branch.

## Things I deliberately did NOT do

- No validation-time name resolution (shape (b)): a second lookup
  could disagree with the action's; the detail is authoritative.
- No `rebuild_eat_suspended` change: model rows are excluded from
  rebuild by goal key by design.
- No mutation of `d.kwargs`: the map is the only consumer that
  needs the resolved id.
- No game-speed or pause fighting: the `FPS_CAP:10` experiment was
  tried, measured (~2 ticks/s, tick-bound waits exploding), and
  reverted; the direct probe runs on a paused game instead.
- No work outside the worktree: all edits/commits in
  `/home/mikey/urist-worktrees/planner-map-name-suspend`. The
  baseline worktree
  (`.../planner-map-name-suspend-baseline`, `origin/main`) holds
  only the copied probe script, uncommitted. `~/workspace/df-agent-harness`
  was never written to (coordinator warning acknowledged — nothing
  was run there).

## Risks / honest gaps

- The fixed leg is direct (`_finish_action` + live probe), not a
  daemon-loop HAL round trip: on this fort a post waits ~one tick
  cycle and every picked job finished first (see PROOF.md). The
  baseline full-route leg proves the validator+inbox path delivers
  the name decision to `_finish_action`; the fix touches only
  `_finish_action`, which the direct leg exercises against the
  live game.
- The construction-map branch has no live model-issued coverage
  (a model goal key never carries the 1e2 prefixes) — unit tests
  only, as stated in PROOF.md.
- GUARD 2 failed on every scratch load (drink=7 < 10 at the
  checkpoint). Noted; no impact on a paused-game proof.
- If `edem-chain-gap` merges first, this branch needs the
  mechanical rebase onto the SET map write (resolution lines
  unchanged).

## Pre-push checklist

- [x] Suite green with the exact invocation (7394 passed)
- [x] Ruff clean (`ruff check src scripts tests`)
- [x] Tests fail on baseline, pass on fix
- [x] Live proof on scratch (baseline bug + fixed behaviour +
      baseline control), PROOF.md written
- [x] No live daemon / live fort touched; no main-checkout writes
- [x] Branch rebased onto current `origin/main` (`3010fcb`)
- [x] Teardown `check` exit 0 (stack DOWN, all PIDs gone, ports free)
