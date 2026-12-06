# action-wait-fresh-announcement — pre-push self-review

Reviewer: Buffy (author), full diff re-read as a critic, 2026-12-06.

## Change under review

5 files, +289/−34, plus this proof dir:

- `src/dfagent_harness/actions.py` — `popup_resolver` ContextVar +
  `unpause_with_guard`'s `fresh-announcement` branch delegates to it,
  retries the plain no-keypress unpause once, and otherwise re-raises.
- `src/dfagent_harness/daemon.py` — `run_task` and `_planner_loop`
  install `self._resolve_announcement_popup` for their execution.
- `src/dfagent_harness/server/routes_actions.py` — the raw action route
  installs the same resolver (None when there is no daemon).
- `tests/test_actions.py` — resolver success / refusal / error /
  absent / non-fresh-block cases, wait recovery, scope reset.
- `tests/test_daemon.py` — `run_task` installs the resolver and resets
  the scope on exit.

## Critical checks

- **Untrusted input:** none new. `popup_resolver` takes a callable or
  None; the resolver's bool result is coerced; the route's
  `getattr(..., None)` + `callable` guard cannot crash a daemon-less
  server. No new parser or HTTP body coercion, so no new malformed-input
  table is owed.
- **Every error path ends the right thing:** resolver absent → the old
  `_Fail`; resolver returns False → the old `_Fail`; resolver raises →
  logged, then the old `_Fail`; the retry's own `_Fail` propagates (the
  popup did not clear); a non-fresh block never calls the resolver
  (tested). The scope resets in `finally` (tested); a ContextVar keeps
  concurrent task/action threads from stealing each other's resolver.
- **One mechanism, not two:** the callback is the daemon's existing
  `_resolve_announcement_popup`, which calls
  `announcement_popup.resolve_popup`; capture-before-Enter is enforced
  inside that function. No Enter is sent by `actions.py`.
- **No age-rule bodge:** the guard and its game-tick freshness rule are
  untouched; the fix is routing only.
- **Locking:** no lock changes. The task scope is outside the existing
  `self.lock` blocks; the route scope is inside `ctx.rpc_lock` exactly
  as the dispatch already was.
- **No duplicated blocks / stale comments:** the two docstrings were
  updated with the new behavior; the old "a blocked guard always
  re-raises" wording is gone from both.
- **Tests hit the changed behavior:** 14 focused tests pass, including
  the guard branch, the no-resolver path, the resolver-refusal path,
  and the task-scope install/reset. The raw-action and planner-tick
  installs are the same `popup_resolver` call but are not separately
  unit-tested (residual, below).
- **Docs:** HANDOVER row + PROOF.md in this change; no catalog input
  changed (catalog pin not moved).

## Findings

1. **Residual, accepted:** the planner-tick and raw-action resolver
   scopes have no dedicated tests; both are one `with popup_resolver(...)`
   around existing code, and the task scope (the path the live proof
   exercised) is tested.
2. **Residual, accepted:** the live proof's fresh announcement is fired
   through `showAnnouncement` at a frozen tick, not a native popped
   window; the guard branch (`fresh-announcement`) is identical and the
   force-pause is the loaded save's own state, but no live S2 popup was
   available. Recorded in PROOF.md.

## Gate

- Focused: 14 passed (fresh-announcement/resolver/guard/task-scope).
- Full offline, exact AGENTS invocation (this worktree):
  **6873 passed, 2 skipped, 13 deselected, 1506 subtests passed**
  (227 s).
- Ruff on the five changed files + the proof driver: **clean**.
- Live proof: `PROOF.md` — pre-fix `ok:false` at the wait; post-fix
  `ok:true`, 3 shrubs marked, 2 GatherPlants jobs, journal
  `world_announcement` before `dialog_dismissed`, clock 146776→146881.
- Live S2 fort/daemon untouched; scratch DF stopped after the run.
