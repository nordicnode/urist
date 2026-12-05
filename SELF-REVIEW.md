# Self-review — task-wait-pause-truth (pre-push, 2026-12-05)

Change: one shared Space-recovery guard (`announcement_popup.space_recovery_guard`)
used by BOTH the daemon's tick-end retry (VG-46) and the action wait's burst
unpause; `actions.unpause_with_guard`; the task route's wait `_Fail` mapped to a
task envelope instead of a 502 "handler failed at the transport".

## Findings from the A/B runs that forced this
- Arm A tick 1: `build_workshop` failed "pause flag did not stick: wanted False,
  got True" right after the pristine load (d_init `PAUSE_ON_LOAD:YES`).
- Arm B tick 1: the same flake inside `task:brew`'s completion wait; `_Fail`
  escaped `_run_single_task`, hit the HTTP net and read
  "502 RPC_ERROR handler failed at the transport" while DF + RPC were healthy.

## Critic pass (not author)
1. First attempt (focus-only proof: `dialogs.classify_focus == non_modal`) was
   WRONG and the existing VG-46 tests caught it: an in-dwarfmode announcement
   POPUP force-pauses the game while the focus stays `dwarfmode/Default`, so
   focus alone is not proof. Replaced by the existing guard (map focus AND
   empty-or-stale reports AND a readable fresh clock). One guard, two callers —
   no second mechanism, no duplicated decision block.
2. `set_paused` semantics are UNCHANGED (VG-42): a `send_space=False` caller
   still fails loudly by itself. The recovery is explicit at the two call sites.
3. Untrusted inputs: `space_recovery_guard` treats every read as untrusted
   (non-string/None focus, malformed reports, unreadable clock, unreadable
   newest entry all BLOCK). `parse_game_date` keeps its malformed table (moved,
   not changed; its table test moved with it).
4. Error paths: a blocked guard re-raises the original `_Fail` (no keypress); a
   dead connection on the first attempt still propagates unmasked (only `_Fail`
   is caught). The wait's `finally` uses the same guard when restoring "running".
5. The wait `_Fail` becomes a task failure (`ok=False`, action `task:<name>`,
   reason naming the wait, `fix` naming the retry, `evidence.job_ids`), matching
   the existing farm `_StuckFarmJobs` handling — never a new 502 surface.
6. No stale docs: `_wait_for_paused`'s VG-46 paragraph now names the exception;
   `_vg46_space_retry`'s docstring still describes its own budget/logging.
7. Every new public function has offline tests: the guard (9 cases incl. the
   malformed/blocked table), `unpause_with_guard` (allowed/blocked/wait), the
   task envelope, and the moved date parser table.

## Verification
- Offline suite (AGENTS.md invocation): 6758 passed, 2 skipped, 13 deselected,
  1506 subtests. ruff clean.
- Live: on the reloaded pristine fort (337-04-08, PAUSE_ON_LOAD), the guard read
  `allowed=True, focus=dwarfmode/Default, reports_empty=False, newest_age=2108,
  now=(337,118499)` and the unpause stuck; the flake-recovery branch itself was
  captured on an earlier identical load (the `set_paused` suppression + Space
  branch), see HANDOVER.
- NOT live-proven: the modal-refusal branch with a manufactured popup (see
  HANDOVER limitation note).
