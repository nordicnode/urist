# STATE.md — hal-decider-bridge

Branch `track/hal-decider-bridge`, worktree
`/home/mikey/urist-worktrees/hal-decider-bridge`, base
`origin/main` @ `4394e60`. Scratch only; the live daemon (8766)
and live fort S2 were never touched.

## What this is

Shape B only (async inbox, decider never waits). Mikey
2026-12-06 ~08:34 PT: HAL drives the live loop himself instead
of FreeInference / Free Pi. TEMPORARY trial — 2026-12-06 ~08:45
PT, "just for a while", not a permanent switch. The bridge is
PURELY ADDITIVE: `freeinference.py`, `freepi.py`, and the
provider chain in `decision_llm.py` stay in the tree, tested,
and working; the trial ends by flipping config `decider` back
to `"llm"` with no code restoration. No changes to the `llm`
path except the config-value addition and the `_model_decider`
branch.

## Status (2026-12-06 ~09:45 PT) — DONE, awaiting coordinator merge

- Code written in the worktree; new tests pass (30 passed,
  11 subtests); ruff clean on all changed files.
- Full offline suite, exact AGENTS.md invocation, after the
  `loop_tick` fixes: **7072 passed, 2 skipped, 13 deselected,
  1532 subtests passed**; ruff all checks passed.
- Scratch live verification DONE — proof in
  `proof/hal-decider-bridge/PROOF.md`. Own scratch DF tree
  (:109 / RPC 5009 / HTTP 8795), pristine 337-04-08 fort,
  8 ticks: 2 HAL ticks (25% share, 5 hal rows), empty /
  stale / invalid / restart-drop fallbacks all proven live
  with the distinct reasons in the journal; zero provider
  traffic (HOME scrubbed, 0 provider markers in the daemon
  log, no auth-failure events); prompt parity byte-identical
  on the real fort. Scratch rig stopped and cleaned up.
- NOT committed yet — commit + push are the last step.
  NOT merged, NOT deployed. No live config flip, no cron
  created.

## Files changed

- `src/dfagent_harness/decision_llm.py` — `ExternalDecisionInbox`
  + module singleton `EXTERNAL_DECIDER_INBOX`,
  `validate_decision_body`, `ExternalDecider` (subclasses
  `ModelDecider`, reuses `_validate`/`_prompt`/`_catalog`,
  never calls the transport), `HAL_MAX_STALE_LOOP_TICKS = 2`,
  distinct fallback reasons `no_hal_decision` /
  `hal_decision_stale` / `hal_decision_invalid`. `__all__` +
  `threading` import. `ModelAttempt` docstring mentions `hal`.
- `src/dfagent_harness/daemon.py` — config accepts
  `"external"`; `_model_decider()` constructs `ExternalDecider`
  for it; `_record_snapshot` stashes `loop_tick`
  (planner loop tick) in `_last_http_snapshot`.
- `src/dfagent_harness/server/routes_decider.py` (new) —
  `POST /v1/decider/decision` (Bearer, one slot, newer
  overwrites, malformed → 400) and `GET /v1/decider/prompt`
  (exact model prompt, pure assembly, no API call; 503
  `NO_DAEMON` / `NO_SNAPSHOT` / `CATALOG_INCOMPLETE`).
- `src/dfagent_harness/server/handler.py` — both routes
  registered.
- `src/dfagent_harness/server/routes_observe.py` — `loop_tick`
  added to the cached and fresh `GET /v1/snapshot` responses.
- `src/dfagent_harness/planner.py` — `Journal.log_decision`
  accepts `"hal"` (fallback_reason must be None, like `llm:`);
  module helper `_is_model_decider` (`hal` or `llm:*`) used at
  the four survival-ladder / landed-counting sites that
  previously tested `startswith("llm:")`, so a HAL tick cannot
  silently reset model-built escalation. Planner logic
  otherwise untouched.
- `scripts/hal_decider.py` (new) — worker CLI: `fetch`
  (snapshot + prompt + recent journal decisions as JSON) and
  `post` (local validation, then POST). Stdlib only, never
  calls FreeInference / Free Pi, never prints the token.
- `docs/HAL_DECIDER_WORKER.md` (new) — runner brief: 5-min
  cadence to start, per-visit steps, must-nevers, HAL-share
  reporting, rollback = flip config back to `"llm"`.
- `tests/test_hal_decider.py` (new) — 30 tests: inbox
  (consume-once / overwrite / loop counter), body-validation
  malformed table, decider (empty / fresh / idle / stale /
  invalid / malformed-entry-never-raises / no-loop-tick),
  `_is_model_decider`, config + `_model_decider`, journal
  `hal` rows, HTTP routes (auth, overwrite, 400s, prompt
  parity vs `ModelDecider._prompt`, waiting flag), worker CLI
  (post invalid exits 2 without a daemon; fetch against a
  test server, token never printed).

## Two documented deviations from the brief's first draft

1. `ExternalDecider.decide()` RETURNS a fallback attempt
   instead of raising. The planner collapses a raising decider
   to the single reason `"decider_error"`, which would destroy
   the distinct `no_hal_decision` / `hal_decision_stale` /
   `hal_decision_invalid` reasons. Returning the attempt is the
   `ModelDecider` contract ("never raises for a model-side
   failure") and preserves the distinct reasons in the journal.
2. Staleness is measured in loop ticks via `base_loop_tick`,
   not inbox-arrival time. A pop-on-read inbox can never be
   >1 tick old by arrival time; the real risk is a worker that
   read a snapshot, decided slowly, and posted after the loop
   ticked on. `base_loop_tick` is optional in the body (absent
   = staleness skipped, documented); the worker always sends
   it. Planner `log_decision` + survival-ladder seams were the
   minimal required planner changes despite the brief's "no
   planner changes" line — without them HAL ticks crash at
   journal write and silently reset escalation.

## Remaining

1. Commit as nordicnode, push `track/hal-decider-bridge`.
   Do NOT merge, deploy, flip live config, or create a cron.
   (Coordinator gates the merge; note Mikey's 2026-12-06
   ~09:38 PT "pause merges until CI is green" — that pauses
   MERGES, not this branch push.)
2. Live-loop observation for the coordinator (not this
   track's doing, no action taken): the live DF crashed
   ~09:36 PT (RPC 5000 refused), the live daemon stopped
   gracefully and restarted ~09:41:40 PT (pid 2869324, still
   booting at end of run). See PROOF.md §8.
