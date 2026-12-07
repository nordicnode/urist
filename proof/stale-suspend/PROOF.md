# PROOF — stale suspend (VG-26 race) reclassification

Track: `track/stale-suspend`, base `e6063df` (origin/main).
Scratch stack: display `:112`, RPC `5013`, HTTP `8799`
(clean base `region2-00125-04-01`, 7 citizens, drink 38, food 32,
wood 123; GUARD 1 + GUARD 2 OK on both brings-up).
Live evidence: S2 journal (read-only) decisions 3174/3202/3204/3205
(HAL suspends failing ok=0 "stale suspend (VG-26 race)"), 3175
(backoff on `needs:eat-suspend` after 3174).

## Root cause

A suspended gather is cancelled by the game once the dwarf abandons
it: it vanishes from the world jobs list ~1100 ticks after the
suspend (measured twice on scratch: 12 s wall at ~100 tps). A HAL
decision made from a minutes-old snapshot still names it. The
VG-26 pre-check in `_set_job_suspended` is correct as a race guard;
its OUTCOME classification is wrong: a suspend whose job is already
gone has its purpose achieved, yet ok=0 poisons the goal with a
180 s backoff (`_finish_action` -> `_record_failure`) and reads as
a failure.

Two further defects found while root-causing (both fixed here):

1. **Validator existence checks were dead live.** `tick()` passed
   the SUMMARY's `jobs`/`buildings` (flat lists) to `_decide_tick`,
   but `_bad_job_id` / `_building_by_id` expect the section DICTS
   (`{"list": [...]}`), so both checks skipped silently — a
   hallucinated job id sailed through validation to `act()`.
   `tick()` now passes the raw section dicts
   (`state.get("jobs")` / `state.get("buildings")`).
2. **Worker guard never fired live.** `drop_already_suspended`
   compared `ok is True` (the journal returns JSON `1`, an int)
   and bare-int job ids (a posted action carries the typed
   `"job_144"`). Both sides are now normalised; 4 live-shape tests
   added.
3. **Worker CLI misdirected to the live daemon.** `main()`'s
   subparsers shared the parent parser, so their defaults
   clobbered pre-subcommand `--daemon-url`/`--state-dir` — the CLI
   silently used the live S2 daemon + token even when the scratch
   stack was named. Four scratch decisions were posted to live
   during the guard check. Live impact, verified in the live
   journal (read-only): exactly one executed row, 3279
   (suspend job 127, ok=0 failed "stale suspend" — a failed
   suspend writes nothing, so no game effect; its 180 s backoff
   expired long ago). The other three were replaced by HAL's own
   later decisions / rejected as stale; no rows for jobs 144/266
   exist on live. Subparser copies now use
   `default=argparse.SUPPRESS`; 3 regression tests added.

## The fix

- `actions.py`: `act()` derives the tick-start job-id set from
  `state` via `_tick_start_job_ids` (well-formed jobs list only,
  else `None` — fail closed) and forwards it as `known_jobs` to
  `suspend_job` only (model-supplied `known_jobs` is popped in
  `act()` and stripped by the validator). `_set_job_suspended`:
  on the missing-job pre-check AND the post-write vanish, if
  suspend and the id is in `known_jobs` -> ok=True "already gone"
  with `detail={"already_gone": True}`; else fail closed as
  before. `resume_job` unchanged (a vanished job is a failed
  resume — purpose NOT achieved).
- `planner.py` `_finish_action`: an `already_gone` suspend does
  NOT write the `_eat_suspended` / `_construction_suspended` map
  (the job is gone; recording it would make the resume rule chase
  a ghost). ok=True already gives no backoff; the batch
  postcondition returns "unverifiable" for a missing job, so the
  ok stands.
- `decision_llm.py`: `_DAEMON_KWARGS` includes `"known_jobs"`.
- `catalog.py` `describe()`: skips `known_jobs` alongside `client`
  (daemon-owned evidence; the compact catalog is 43,570 chars vs
  the 43,600 cap — the ~90-char param entry had pushed it over and
  dropped `unlock_door`).
- `planner.py` `tick()`: passes the raw jobs/buildings section
  dicts to `_decide_tick` (defect 1 above).
- `scripts/hal_decider.py`: `cmd_post` drops a suspend the recent
  journal (GET /v1/journal?limit=20) already shows suspended ok=1
  with no resume since (fail-open on fetch failure); if all
  actions drop, exit 0 with nothing posted. `main()` argparse
  fix (defect 3 above).

## Distinguishing test (with evidence)

The job was present in THIS tick's tick-start jobs list — the
same collect `_validate` checked. Hallucinated ids never reach
the action with that evidence (rejected at validation; direct
callers with no state get no evidence and stay fail-closed).
The bogus-job control (#999999) below proves the fail-closed side
on both code versions.

## Live proof — Scenario A (action level)

Baseline code (`/home/mikey/urist`, job #94, unit 5412):
- tick 113516: suspend ok=1 "job #94 (GatherPlants) suspended".
- tick 114604 (12 s later): job #94 VANISHED from the jobs list.
- Re-suspend with the tick-start state as evidence: **ok=0,
  error_kind=precondition, "stale suspend (VG-26 race): no job
  #94 in the world jobs list ..."**.
- Bogus control suspend #999999 with the same state: **ok=0
  precondition**.

Fixed code (worktree root, job #93, unit 5412):
- tick 115681: suspend ok=1.
- tick 116762 (12 s later): job #93 VANISHED.
- Re-suspend with the tick-start state as evidence: **ok=1,
  "job #93 already gone — it was in this tick's jobs list at
  collect but is no longer in the world jobs list ...",
  detail `already_gone: True`**.
- Bogus control #999999: **still ok=0 precondition**.

## Live proof — Scenario B (daemon level, natural race)

Baseline daemon (pid 3838959, state dir
`...-stale-suspend-base`):
- Phase A, attempt 4: HAL suspend job #345 -> journal row 100,
  tick 212719, **ok=0 "stale suspend (VG-26 race)"**.
- Phase B (follow-up suspend, same goal_key
  `needs:eat-suspend`, 43 s later): journal row 101, tick
  215736, **status backoff, "backoff: needs:eat-suspend failed
  43s ago"** — the 3175 shape.

Fixed daemon (pid 3868359, state dir `...-stale-suspend`):
- Phase A, job #88 -> journal row 14, tick 108857, **ok=0
  stale**. This is the evidence-ABSENT shape, and the fix
  correctly fails closed: the gather completed BEFORE the
  tick's collect, so the job was never in the tick-start list
  and there is no evidence to distinguish it from a
  hallucination. Phase B row 15: backoff ("failed 38s ago"),
  as expected after a genuine failure.

## Live proof — Scenario C (daemon level, evidence present)

Fixed daemon, deterministic window: stage the suspend ok=1,
freeze the game the moment the row lands (loop pause), then a
race tick whose collect lists the job (frozen) while a
`dig_to_completion` first in the same decision runs the game in
`_wait_for_paused` bursts, so the suspended gather vanishes
mid-tick and the re-posted suspend executes after it.
- Stage: journal row 28, tick 123186, **ok=1 "job #127
  (GatherPlants) suspended for unit #5412"**.
- Race: journal row 30, tick 123186, **ok=1 "job #127 already
  gone — it was in this tick's jobs list at collect but is no
  longer in the world jobs list ..."**. (The dig itself failed
  ok=0 — no miner claimed the job in 30 s — but its wait still
  ran the game in bursts, which is what opened the window.)
- Phase 4 (follow-up suspend, job #144): journal row 31, tick
  129103, **ok=1 executed, no backoff** — the backoff poisoning
  is gone.
- No eat-map entry for the already-gone job #127 (the suspend
  rows for #127 are 28 ok=1 and 30 ok=1 already-gone; the
  planner does not record a resume target for a gone job).

## Live proof — worker guard (hal_decider.py post)

- Seed: journal row 139, job #324 (PlantSeeds) suspended ok=1.
- `hal_decider.py --daemon-url http://127.0.0.1:8799
  --state-dir ...-stale-suspend post` with the same suspend:
  stderr "hal_decider: dropping already-suspended suspend_job
  job_324 (journal shows it suspended with no resume since)"
  + "every action was already suspended; nothing posted",
  **exit 0, no new HAL journal rows** — nothing reached the
  daemon. (The guard's two live-shape bugs and the CLI
  misdirection above were found and fixed by this check.)

## Tests

- New: `TestSuspendAlreadyGone` (8 tests, test_actions),
  planner already-gone map suppression + control,
  `test_known_jobs_stripped_not_rejected`
  (test_decision_llm), `TestDropAlreadySuspendedActions`
  (10 tests incl. 4 live-wire-shape tests, test_hal_decider),
  `TestValidatorReceivesSectionDicts` (2 tests, test_planner),
  `TestCliFlagResolution` (3 tests, test_hal_decider).
  All written TDD (red on baseline first, except the
  validator/argparse/guard-shape tests, which were written
  against the discovered live behaviour).
- Targeted run (test_actions + test_planner +
  test_decision_llm + test_hal_decider): **882 passed,
  181 subtests passed**; test_hal_decider.py alone after the
  argparse tests: **43 passed, 11 subtests passed**. The full
  suite below is the authoritative count.
- Full offline suite (exact AGENTS.md invocation, stack DOWN):
  **7342 passed, 2 skipped, 13 deselected, 1629 subtests passed
  in 243.06 s, 0 failed.** (First run, before the validator /
  guard / argparse fixes: 5 failed, 7328 passed.)
- ruff: **All checks passed!** (`ruff check`; `ruff format`
  is not enforced repo-wide — 283 files would reformat).

## Teardown verification

- `scripts/teardown_scratch.py teardown --stack
  .../scratch/stale-suspend/stack.json`: daemon pid 3868359
  SIGTERM (exited gracefully), DF pid 3867724 SIGKILLed, Xvfb
  pid 3813312 SIGTERM (exited) — **stack DOWN (all pids gone,
  ports free)**.
- Merge-gate check (`teardown_scratch.py check --stack ...`):
  **exit 0 — stack down, proceed.** (Run after the suite; see
  below.)

## Open gaps (not in this change)

- Unit-moved-on stale shape still fails ok=0: a suspend whose
  job still exists but whose dwarf is idle / on another job is
  out of scope (the fix covers only the missing-job shapes).
- The worker guard only sees the last 20 journal rows.
- The validator's `_bad_job_id` / `_building_by_id` now work
  live, but a HAL decision whose ids come from a stale worker
  snapshot can now be rejected at validation (fail fast, no
  backoff) instead of failing at act() — intended, and the
  already-gone reclassification still covers the
  collect->act window.
