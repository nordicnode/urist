# SELF-REVIEW — appoint-manager-followup (pre-push gate)

Re-read the full diff as a critic, not the author. Branch
`track/appoint-manager-followup` @ `7054d3c` + this track's changes.

## Files changed

- `src/dfagent_harness/lua/probe_noble_screen.lua` (new)
- `src/dfagent_harness/ui.py` — `_NOBLE_POSITION_CODES`,
  `_noble_screen`, `_parse_noble_screen`, `_noble_row`;
  `appoint_noble` closed-loop position navigation; docstring.
- `src/dfagent_harness/actions.py` — `NOBLES_SCREEN_ORDER` removed
  (definition + `__all__`).
- `src/dfagent_harness/planner.py` — `_manager_appoint_decision`
  (factored rule 3); safety-net appoint step + `blocked` param;
  `_decide_tick` passes `blocked`; `ui:`-failure backoff.
- `tests/test_ui.py` — row fixtures (live rows), `_run` screen mock,
  7 new appoint tests, `TestParseNobleScreen` malformed table.
- `tests/test_planner.py` — 7 new safety-net/backoff tests; `_net`
  mock signature updated.

## Findings (all fixed in-tree before this gate)

1. **Lua helper used a nonexistent field.** The first version read
   `df.global.ui.main.viewscreen`; r8 has no such field (the probe
   returned `ok=false`, `Cannot read field ui.T_main.viewscreen`).
   The working probes used `dfhack.gui.getCurViewscreen()`. Fixed;
   verified live by the debug probe and by `prove_fix2` (rows match
   the fixtures on both forts). Lesson: the helper's access path
   was written from the probe summary, not from the probe code —
   read the probe, not the summary.
2. **Signature change broke a mock.** Adding `blocked` to
   `_safety_net_decisions` made `_decide_tick` pass a keyword the
   `_net` mock in `test_safety_net_cook_is_not_the_models_pending`
   did not accept. The TypeError was swallowed by the
   decide-dispatch fallback, so the test failed on a downstream
   assertion (`survival_ignored_needs` `{}` instead of
   `{'drink:brew': 1}`), not on the mock. Isolated by stashing
   `planner.py` only: the test passed on main code, failed with
   the src change, passes after the mock fix. The mock now mirrors
   the real signature (`blocked=None`). No other callers/mocks of
   `_safety_net_decisions` exist (grep).
3. **`_parse_noble_screen` KeyError edge.** Indexing
   `rows_raw[str(key)]` after `int(k)` conversion would raise
   KeyError (not ValueError) for non-string keys. Fixed by
   indexing through the parsed `by_index` map; the function now
   raises ValueError on every malformed shape.
4. **Mid-run `load-save` needs the title screen.** `prove_fix2`
   failed at the F2 load with `CR_FAILURE: Can't find title or
   load game screen`. Fixed by relaunching DF for the S2 copy
   (same launch path as the driver start).
5. **Test insertion landed mid-test.** The planner-test patch
   anchored inside `test_net_merges_on_model_tick` and split it.
   Fixed by moving the inserted block after the complete test;
   verified by the test-file diff having zero removed lines.

## Checks

- **Untrusted input:** `_parse_noble_screen` validates every row
  field's type, the 1..n key sequence, the row-index match, and
  the cursor range; malformed-input table in `TestParseNobleScreen`
  (14 cases). The Lua JSON consumer never trusts a row.
- **Error paths:** probe failure / refusal / malformed → refusal
  before any navigation key (only `'n'` sent; the nobles screen
  stays open, as with the existing pre-chooser failures, and
  `ensure_map_view` recovers on the next call). Cursor stall (3
  non-advancing keys) → refusal, no Return. Missing row → refusal,
  no navigation. Exception-shaped ui failure (`"ui action ...
  failed:"`) → no backoff (unknown outcome). Named ui failure →
  180 s backoff. Every refusal names the reason.
- **Duplication:** the manager-appoint decision is factored once
  (`_manager_appoint_decision`, used by rule 3 and the net); the
  probe/parse calls in the navigation loop are the same two calls
  as the initial probe. No duplicated blocks.
- **Stale comments/docs:** `NOBLES_SCREEN_ORDER` is gone from src
  and tests (grep clean); the appoint docstring and the probe
  helper's header carry the new grounding. `ADVANCED_MECHANICS.md`
  §8 does not state the screen order — no doc change needed.
  `NOBLE_POSITIONS` (actions.py, a different constant) is untouched.
- **New public surface:** none. `_noble_screen` / `_parse_noble_screen`
  / `_noble_row` / `_manager_appoint_decision` are all private.
- **No live touch:** all verification on scratch :98 / RPC 5001;
  the live save dir was read-only throughout.

## Verdict

Gate passed. The offline suite is green (see PROOF.md), ruff
check is clean, live verification on scratch covers the vacant
seat, the replace branch, and multi-office on both forts.
