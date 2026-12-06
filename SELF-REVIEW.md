# SELF-REVIEW.md — pre-push self-review (daemon-poller-unpause)

Read the full diff as a critic before committing. Branch
`track/daemon-poller-unpause`, base 69657e1. Files:
`src/dfagent_harness/actions.py`, `daemon.py`, `read_safety.py`,
`server/context.py`, `server/routes_actions.py`,
`tests/test_pause_ownership.py`, `proof/daemon-poller-unpause/`,
`STATE.md`, `PROOF.md`.

## What the diff does (5 source files, +223/−24)

- `actions.py`: stack-based `pause_owner` + process-wide active
  token set + `_foreign_pause_owner_active()`; `pause_rpc_lock`
  ContextVar carrying the daemon's RLock; `set_paused` wrapped so
  the write+verify runs under the installed lock (body moved
  verbatim to `_set_paused_inner`); `_wait_for_paused` holds the
  lock across each pause+verify+read triple and across the
  finally's check+restore, and skips the restore while a foreign
  owner is active.
- `read_safety.py`: `paused_read` finally holds the lock across
  check + foreign-check + restore, and skips the restore while a
  foreign owner is active. Exception tagging (`_tag_phase` /
  `_tag_entry_paused`, "restore") preserved.
- `daemon.py`: `pause_owner("task")` + `pause_rpc_lock(self.lock)`
  around `run_task`; `pause_owner("tick")` +
  `pause_rpc_lock(self.lock)` around `_planner_tick`;
  `_unpause_at_tick_end` skips while `_task_depth > 0` (inside the
  lock, after the `_loop_paused` re-read).
- `server/routes_actions.py`: `pause_owner("action")` +
  `pause_rpc_lock(ctx.rpc_lock)` around the direct-action route.
- `server/context.py`: `pause_owner("snapshot")` around the
  snapshot/state reads in `get_state` / `collect_section`
  (deferred import, matching the module's convention).

## Critic pass — checked, no blocking issue found

1. **Deadlock / lock ordering.** The installed lock is the
   daemon's own RLock; every holder either holds it explicitly
   already (tick collect, snapshot route, quicksave worker,
   `set_loop_paused`) and re-enters, or acquires it via
   `set_paused` / the triple / the finally. `_PAUSE_ACTIVE_LOCK`
   is always taken while possibly holding the daemon lock
   (`pause_owner` enter/exit inside the `with ctx.rpc_lock...`
   chain, `_foreign_pause_owner_active` from the finallys) and
   never the reverse — one consistent order, no cycle. The client
   lock is a leaf (daemon-lock -> client-lock only). The lock is
   never held across a sleep: bursts sleep outside the triple,
   and the triple is pause + verify + read only. A slow predicate
   can block other writers for its duration — bounded by the
   predicate, same as any collect holding the lock.
2. **Re-entrancy.** `_wait_for_paused`'s finally calls
   `unpause_with_guard` while holding the lock; its
   `set_paused` re-enters the same RLock on the same thread.
   `paused_read`'s restore `set_paused` likewise. No
   non-re-entrant lock is introduced anywhere.
3. **VG-42 preserved.** `_set_paused_inner` is the old
   `set_paused` body verbatim (verified in the diff); the wrapper
   only adds the lock. The offline tests cover both stuck-flag
   shapes: `send_space=False` fails loudly with zero Space
   presses; default sends exactly one Space (two
   PassKeyboardEvent calls, down+up) then fails.
4. **No-owner behaviour unchanged.** With nothing installed the
   active set is empty and `_pause_rpc_lock` is a no-op — plain
   CLI, scripts and tests take the old paths. Covered by an
   offline test that reproduces the pre-fix restore-over-task
   behaviour when no owner is installed (documents that the fix
   is the owner check, not something else).
5. **Restore-skip composition.** The last scope out performs its
   restore (traced through snapshot+task and tick+task orderings
   in STATE.md); same-owner nested writes do not block a restore;
   concurrent same-kind tasks get distinct tokens; exiting a
   scope discards its token (no leak leaves a restore skipped
   forever — covered by the token-scoping test).
6. **Scope-exit ordering in the action route.** The `with`
   exits in reverse: `pause_rpc_lock`, then `pause_owner`
   (takes `_PAUSE_ACTIVE_LOCK` while still holding
   `ctx.rpc_lock`), then `popup_resolver`, then `ctx.rpc_lock`
   — same daemon -> active order as everywhere else.
7. **Tick-end skip safety.** A planner-nested task finishes
   before the tick end, so `_task_depth` is back to 0 and the
   tick still unpauses. A task in flight is not left paused: its
   own wait restores its entry state when it ends.
8. **Snapshot owner placement.** `get_state`'s cached-state
   early return is above the `with`, so no owner is installed on
   a path that never calls `paused_read`. `collect_section` has
   no cached path.
9. **Threads without the ContextVar.** The quicksave worker,
   `set_loop_paused` and the tick-watch thread hold the real lock
   explicitly (or only read); their `set_paused` calls see no
   ContextVar lock, which is correct — other threads' writes
   block on the real lock they already hold.
10. **Test honesty.** The fake client widens the write->verify
    window (0.02 s sleep in SetPauseState) so the serialisation
    test observes real interleaving protection; the negative
    control is the no-owner test, not a flaky no-lock race. The
    14 new tests use the REAL `set_paused` / `paused_read` /
    `_wait_for_paused`, not mocks of them.

## Changes made during this review

- `read_safety.py`: the restore was first placed outside the
  `with _pause_rpc_lock()` (check inside, restore after) — a
  writer could still land between check and restore. Moved the
  restore inside the lock (`apply_fix2b.py`).
- `tests/test_pause_ownership.py`: ruff flagged two unused
  imports (`_pause_rpc_lock`, `get_paused`) — removed; also fixed
  the stuck-flag Space assertion (one Space = two
  PassKeyboardEvent calls, down+up), which the first run caught
  (13/14 → 14/14).
- `apply_fix.py` (the superseded generation-design applier) and
  `apply_fix2.py` / `apply_fix2b.py` (applied scaffolding) are
  deleted from the worktree before commit: the diff itself is the
  change, STATE.md records the design evolution, and the v1
  script's anchors would partly re-apply the reverted design on
  top of v2. Local VM copies remain as staging records only.

## Known limits (not blockers — see STATE.md follow-ups)

- `dialogs.advance` and the advance-clock route write pause
  state outside the ownership check. Deliberate control
  transfers, not stale-entry restores; narrow and unproven live.
- Game-side flag flips (popup force-pause) are not `set_paused`
  writes and are not tracked; LP-17/guard paths own that case.
- Phase-N attribution in the pre arm could not be pinned to one
  writer from the 0.2 s trace; the fix covers all writers and
  the post arm shows zero incidents across the same shape.

## Gates

- Exact AGENTS.md offline suite: 6887 passed, 2 skipped, 13
  deselected, 1506 subtests passed.
- `ruff check` clean on `src/dfagent_harness/` and
  `tests/test_pause_ownership.py`.
- Live before/after proof: pre 1 distinct `_Fail` + farm run 2
  HTTP 502, phase D `restore_undid_pause: true`; post 0 `_Fail`,
  all farm runs HTTP 200 on the known no-job reason, phase D
  `restore_undid_pause: false`. Details in PROOF.md.
