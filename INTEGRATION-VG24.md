# INTEGRATION-VG24 — lever-wiring read-back: target_state for a linked DOOR

Branch: `vg24-door-target-state` (from `bf2ba44`).
Gap: VG-24, filed 2026-11-30. Offline-only track — no live game, daemon,
RPC, or scenario gens touched; no dfkit changes.

## The bug

The lever-wiring read-back in `src/dfagent_harness/lua/buildings.lua`
omitted `target_state` for a linked DOOR.

Live evidence (coordinator, wiring live proof step 1, scratch fort,
2026-11-30): lever 8 read back as `trap_type` Lever, `state` 0,
`linked_mechanisms` `[{target_id 9, target_type Door, item_id 6632} x2]`
— but NO `target_state`.

Root cause: `buildings.lua` read the target state from
`tgt.gate_flags` only. A Door has no `gate_flags` — its state lives in
`door_flags.closed`. The probe
`~/workspace/goals/dwarf-fortress-0-47-05-autonomous-play-harness/hidden_files/lever1-probe-redo/door_state.lua`
proved live 2026-11-30 that `d.door_flags.closed` tracks the door
(True when closed, False when open, flipping with each pull;
`door_forbidden` tracks it too). `gate_flags` is the field for
floodgate / hatch / grate / bars / bridge, not doors.

## The fix

`src/dfagent_harness/lua/buildings.lua`, linked_mechanisms block only:

- When `entry.target_type == 'Door'`, read `tgt.door_flags` via
  `dfh_try` and set `entry.target_state` to `'closed'` when
  `door.closed` is true, `'opened'` when false. No timer suffix:
  doors carry no closing/opening timer, so none is invented.
- The `gate_flags` path is kept unchanged for the other gate types
  (floodgate, hatch, grate, bars, bridge), including the
  `closing`/`opening` timer suffix.
- Every read stays best-effort (`dfh_try`, omit when unavailable):
  a target whose state field is unreadable gets NO `target_state`,
  never a guessed one.
- The comment that wrongly listed "door" under `gate_flags` is
  corrected.
- Nothing else in `buildings.lua` was touched, and the shape of
  `linked_mechanisms` entries is unchanged (`item_id`, `target_id`,
  `target_type`, `target_state`) — `levers.linked_targets` and
  `describe_lever` consume that shape as before.

## Offline verification

Exact AGENTS.md offline invocation (venv: the main repo's
`.venv/bin/python` — this worktree has no `.venv` of its own, as it
is gitignored and not carried into worktrees):

```
.venv/bin/python -m pytest tests/ -q --ignore-glob='tests/*_live.py' \
  -k "not TestBriefingsLive and not TestCatalogLive and not TestDiagnoseLive \
  and not TestSitesLive and not TestTasksLive and not TestWikiLive"
```

Result: **2960 passed, 2 skipped, 13 deselected, 394 subtests passed**
in 195.42s.

Ruff: `.venv/bin/ruff check src tests scripts` — **All checks passed!**

New offline tests (`tests/test_levers.py`,
`TestBuildingsLuaTrapFields`, source assertions on the established
seam — no Lua runtime exists offline):

- `test_door_target_state_reads_door_flags` — the `door_flags`
  branch exists and maps `closed` to `'closed'`/`'opened'`.
- `test_gate_flags_kept_for_non_door_gate_types` — `gate_flags`,
  `gate.closing`/`gate.opening`, and the `tgt.timer` suffix are kept.
- `test_no_timer_invented_for_doors` — no `timer` read between the
  Door branch and its `else`.
- `test_comment_no_longer_lists_door_under_gate_flags` — the old
  `(door / floodgate ...)` comment is gone.
- `test_unreadable_state_omits_target_state` — `target_state` is
  assigned only inside the `if door ~= nil` / `if gate ~= nil`
  guards (exactly 2 assignments), so an unreadable state field
  yields no `target_state`.

`tests/test_levers.py` alone: 110 passed.

## Fail-without-fix

Reverted `buildings.lua` to HEAD (tests kept) and re-ran
`TestBuildingsLuaTrapFields`: **4 failed, 7 passed** — the four
failing tests were `test_door_target_state_reads_door_flags`,
`test_no_timer_invented_for_doors`,
`test_comment_no_longer_lists_door_under_gate_flags`, and
`test_unreadable_state_omits_target_state`. (The fifth new test,
`test_gate_flags_kept_for_non_door_gate_types`, passes on the old
code too, as designed — it guards against removing the gate path,
not against the missing door branch.) The Lua fix was then
re-applied from the saved patch and the full suite re-run green
(see above).

## Live-proof bar (coordinator, after merge)

NOT live-proved by this track — offline only. After merge, on the
scratch fort:

1. Re-read lever 8 and show `linked_mechanisms` carries
   `target_state` `'closed'` for door 9 while lever state is 0.
2. Pull once via the harness `pull_lever` action and show the same
   entry flips to `'opened'`.

Until both steps pass live, VG-24 stays open under the uniform
acceptance bar (offline green + ruff clean is not live proof).

## Files changed

- `src/dfagent_harness/lua/buildings.lua` — door branch in the
  linked_mechanisms target-state read + corrected comment.
- `tests/test_levers.py` — 5 new tests in
  `TestBuildingsLuaTrapFields`.
