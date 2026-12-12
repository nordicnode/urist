# task-actions-live-loop — self-review (pre-push gate)

Reviewed the full diff as critic, not author. No merge/push made
(per assignment); this is the gate record for when the coordinator
merges, after the owed live scratch proof in PROOF.md.

## Checklist

- **Untrusted input types**: model kwargs normalise in
  `_clean_task_kwargs` (count/token/item_subtype type-checked,
  bools excluded, reserved `wait`/`_depth` dropped); planner
  re-validates count + non-dict kwargs at its boundary; HTTP task
  route type-validates forwarded tokens/item_subtype (400);
  driver passes kwargs through to that validation. Unknown task
  names reject in the validator; unknown/malformed kwargs drop
  with a journal note, never silently, never whole-tick.
- **Error paths end the right thing**: a known task proposal
  always becomes a Decision — execution failure (shortage,
  missing token, runner raise/non-dict/no runner) fails the one
  action with the reason journaled under llm credit; only
  unknown-task/query/unknown-action reject, and only an
  all-rejected tick falls back to rule, as before.
- **No duplicated blocks**: drain and task:* share
  `_run_task_action`; catalog `TASK_PARAMS` is the single source
  for task kwargs (validator + catalog agreement test);
  `TASK_DEFAULTS` mirrors `ACTION_DEFAULTS` with the same
  pin-every-name test.
- **Stale comments/docs**: prompt addendum, catalog scoping
  docstring, assembler suggestion rationale, daemon wiring
  comment, PLANNER.md (with UNVERIFIED-live mark) all updated;
  grep for "cannot run tasks / not runnable in the live loop"
  is clean outside history/proof text.
- **Offline tests for new surface**: stub-model tick success +
  have/need failure, 18-shape malformed table, planner boundary
  malformed/reserved/raising/non-dict, catalog agreement for all
  24 tasks, HTTP forwarding + 400s, survival-family credit.
- **Catalog cap**: prose tightened first (long task abouts);
  live+tasks 43,248, full 44,071, omitted [] both, cap unchanged
  44,300. No action dropped to fit tasks in.
- **Tick-length risk**: task wait is run_task's existing 120 s
  default (same as drain/HTTP/driver); count capped at 20 in
  validator and planner. Two task proposals in one tick can
  still serialise two waits — same shape as drain+act today,
  bounded, journaled; not widened by model kwargs.
- **Survival ladder**: task proposals/landings credit their
  family, so no duplicate escalation beside a model brew/cook.
- **Postcondition**: planner batch verification reads the
  existing `task:*` checks (all 24 present); run_task also
  verifies internally. Batch (not per-action) attribution is
  the drain precedent, unchanged.

## Known residuals (named, not hidden)

1. **Live proof owed** — no scratch stack started per assignment.
   G6 must not close until PROOF.md steps 3–4 land (executed
   brew + have/need failure, both llm-credited, no rule row).
2. Snapshot suggestions still name `queue_job brew at bldg_N`
   rather than `task:brew`. Valid/runnable, but the model may
   keep preferring the raw form the suggestion names; switching
   suggestion branches to task form is a follow-up if live
   journals show tasks still unused.
3. Recipes (`stock_drink`, `make_shoes_from_thread`) ignore
   `count` in run_task (documented there); catalog lists count
   for them too — a count>1 recipe proposal runs once and its
   reason says so step by step. Acceptable, recorded.
4. `task:farm` HTTP overrides (building_id/plant/season) are not
   in the live validator allowlist — the task picks plot/crop
   itself; a model-supplied override drops with a note.

## Counts

- Focused: decision+catalog+assembler 443 passed; planner+
  survival+tasks+recipes+flood-wiring+throughput 905 passed;
  server+driver 268 passed (+ forwarding tests after).
- Full offline suite (AGENTS.md invocation): 8009 passed,
  12 failed, 2 skipped, 13 deselected — the 12 are pre-existing
  at base f7f2dcc (verified: representative four fail identically
  on a clean f7f2dcc worktree; install-supervisor x8,
  pre-snapshot-latency, typed-ids audit, vg15 x2). No failure in
  any file this track touches.
- Ruff: clean (`src/ tests/ scripts/m1_driver.py`).
- Scratch stack: none started; nothing to tear down.

## Addendum — task-live-proof (2026-12-12, main c5b630f)

Live proof landed (PROOF.md live section): hal brew executed,
twin have/need post-fix, llm:qwen4 brew x2 executed, no rule
fallback. Residual 1 above is discharged.

Diff reviewed as critic: stocks.lua empty_barrels now excludes
forbidden (one guard + comment), pin test, PROOF/HANDOVER.
- Untrusted input: none new (lua item flag read, same flag the
  brewable-plant and well-component counts already read).
- Error paths: count only decreases when barrels are
  forbidden; shortage then fails fast naming have/need
  instead of queueing a cancelling job. No other consumer
  changes shape (empty_barrels stays an int count).
- Duplication: mirrors the existing forbid exclusions rather
  than adding a parallel counter.
- Stale docs: PROOF/HANDOVER updated; PLANNER.md UNVERIFIED
  mark for composed tasks can now be cleared by coordinator
  on merge (not edited here to keep diff to the fix+proof).
- Residuals named: smelt/weapon token kwargs not live-run
  (manager appoint fails headless); appoint_noble headless
  failure recorded in PROOF, not fixed in this track.
