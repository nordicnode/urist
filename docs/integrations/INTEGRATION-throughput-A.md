# INTEGRATION-throughput-A — batch verification: one postcondition collect per tick

Branch: `track/throughput-step-a`, from `63dc02a`.
Offline-only track: no daemon, no live game, no RPC, no live tests.
No push — the coordinator gates the COMMIT alone, live-proves after
merge, and pushes.

Step 2 of the action-throughput design (Mikey-approved 2026-11-30):
**Option A (batch verification)**
(`~/workspace/goals/dwarf-fortress-0-47-05-autonomous-play-harness/hidden_files/action-throughput-design.md`
§3 Option A, §4 step 2). Step E (observability) merged as `8f249f7`;
step B (per-domain budgets + aging + tiebreak) is next and is NOT
touched here.

## What it does

`Planner.tick` used to run a full paused `observe.collect` after
**every** executed action (R2-2) — ~3 s of RPC per action, on top of
the tick's own ~3 s collect. At cap 2 that is ~9 s of collects per
30 s tick; at cap 10 it would be ~33 s, more than the tick interval,
which is why the 2-cap is load-bearing (design §2 B1). This track
batches the verification:

1. The tick's actions still execute sequentially, in `decide()`
   order, under the same pause discipline and RPC lock. Nothing
   about execution changes.
2. An action that reports ok and touches no target another action
   in the tick touches defers its verification: after the execute
   loop, **one** `paused_read(observe.collect)` runs and every
   deferred action is verified against the (tick-start state,
   batch-end state) pair through the unchanged
   `postcondition.verify(action, kwargs, state_before, state_after)`.
3. Two actions in one batch that touch the same target (same
   building id, same lever, same job, same unit, same build pos, or
   same designation box) fall back to per-action verification for
   that pair only: each is verified immediately after it runs, on
   the old path, before the next action executes.
4. The per-action internal before/after read-backs inside `act()`
   are untouched — only the R2-2 outer verification is batched.

Tick RPC at cap N falls from `~3 + N×3` s of collects to `~6` s
total (one tick collect + one batch collect), plus the actions' own
RPCs. At N=2: ~6 s instead of ~9 s. The saving is what makes the
later cap raises (steps B/D/C) affordable at all.

## Why batching does not misattribute (traced from code, not measured)

The verifier's checks were read before batching, and the batch is
safe for the independent case by construction:

- **Global-count checks are threshold checks, not exact deltas.**
  `queue_job` passes on `delta >= count` (`postcondition.py:1130`),
  `designate_dig` on `total_after > total_before` (`:831`),
  chop/gather on `n_after > n_before` (`:885`), `manager_order_create`
  on growth (`:975`). Two same-kind actions on different targets in
  one batch each see the combined rise and pass; neither can
  false-fail the other.
- **Appearance checks are per-target.** `build_workshop` passes
  when a new building of the kind appears at the requested `pos`
  (`:379-461`); two builds at different positions both appear in
  the batch-end state and both pass. The same position is a shared
  target and falls back.
- **Per-target checks are identity checks.** `deconstruct_building`
  (building absent after), `suspend_job`/`resume_job` (job id),
  `pull_lever`/`link_lever` (lever id), `labor_toggle` (unit) —
  each names its target, and a shared target falls back.

The one masking case the target rule alone does not catch is
opposite directions on the same global counter: a `designate_dig`
with `mode == "clear"` pulls `dig_total` down while a designate
pushes it up, so a batched clear + designate can net to ~0 and
false-fail both. That pair is forced onto the per-action path by an
explicit rule in `_interfering_indices`. `decide()` emits no clear
today (only dig / up-stair / down-stair), so the rule is a guard
for a future rule, not a live path — but the class of failure is
real and the guard is tested.

## The change

### `src/dfagent_harness/planner.py`

- New module-level `_action_targets(d) -> frozenset`: the target
  keys one decision touches, from the same kwarg names
  `postcondition.verify` reads (`building_id`, `lever_id`,
  `target_id`, `order_id`, `job_id`, `unit`, `pos`, `box`).
  Defensive: a non-int id, a non-int pos/box element, or a
  non-sequence pos/box is skipped, never a raise and never an
  invented key — the worst case is a missed fallback, never a
  crash. `unit` accepts an int id or a non-empty name string,
  matching the labor check.
- New module-level `_interfering_indices(decisions) -> frozenset`:
  indices of act() decisions sharing a target with another act()
  decision in the same tick. `log` / `pause` / `ui:` decisions are
  never candidates (they never reach the verifier). The check runs
  over the whole tick's list, not just the actions that end up
  executing — a deferred twin still forces its partner onto the
  per-action path (one extra collect on a rare tick), because the
  executed set is only known once failures free slots, and a missed
  fallback would misattribute a verification. Plus the dig-clear
  rule above.
- `Planner.tick()`: the execute loop precomputes `interfering`;
  an ok action whose index is not in it is appended to
  `pending_batch` (decision, result, recorded reason, took_ms,
  `now`, record position) and its slot is consumed provisionally
  (see the delta below); an interfering ok action, or any failed
  action, finishes inline on the old path. After the loop, one
  `_collect_batch_state()` runs and each pending action is finished
  against the shared batch-end state. Records land in `decide()`
  order (each entry remembers the records length at defer time);
  the journal rows land in finish order (end of tick), after the
  tick's deferred/blocked rows — same tick, same content.
- New `Planner._collect_batch_state() -> state | None`: one paused
  full collect under the RPC lock; None when there is no lock or
  the read is refused (unverifiable, never a failure).
- New `Planner._verify_against(d, state_before, state_after)`:
  the `postcondition.verify` call against a pre-fetched after-state;
  a malformed input raises inside `verify` and is caught here to
  None (unverifiable, never a failure).
- `Planner._verify_postcondition` refactored onto the two above
  (collect, then verify against) — same signature, same behaviour,
  one collect path.
- New `Planner._finish_action(...) -> (record, effective_ok)`: the
  shared tail of one executed act() action — apply the verdict,
  journal the record, feed the loop detector, update the
  suspend/resume maps (VG-23/34/35/35b, moved verbatim), update the
  counters and the backoff. Called inline for an interfering or
  failed action and at end of tick for a batch-verified one, so the
  two paths cannot drift apart. The caller places the record
  (append inline, insert-in-order for the batch).

### `src/dfagent_harness/postcondition.py`

No change. `verify` already takes
`(action, kwargs, state_before, state_after)` — only the caller
changed, exactly as the design specified.

### `tests/test_planner.py` (updated, 5 tests)

- The three tick-level postcondition tests
  (`test_tick_postcondition_fail_marks_action_failed`,
  `test_tick_postcondition_pass_leaves_ok`,
  `test_tick_postcondition_unverifiable_leaves_ok`) now mock the
  batch seams (`_collect_batch_state` + `_verify_against`) instead
  of `_verify_postcondition`: a single independent action takes the
  batch path, so the old mock is bypassed. Same behaviour asserted
  through the real new path.
- The two VG-47 tests (`test_tick_failed_action_skips_postcondition_vg47`,
  `test_tick_transport_failure_skips_postcondition`) additionally
  assert `_collect_batch_state` is never called: a failed action
  never joins the batch, so no end-of-tick collect runs either.
- `test_tick_no_lock_skips_verification` is unchanged and now
  exercises the batch path with no lock (collect returns None,
  verdicts None, the action's own ok stands).

### `tests/test_throughput_step_a.py` (new, 22 tests)

- Batch path: two independent actions → exactly one collect,
  `_verify_against` called twice with the tick-start state and the
  SAME batch-end state object; a failed batch collect leaves both
  actions ok (unverifiable, never a failure); batch records stay in
  `decide()` order across an inline `log` decision; a failed action
  frees its slot and never joins the batch.
- Fallback: an interfering pair (same building) → two
  per-action verifications, zero batch collects; a per-action fail
  marks the action failed, journals `postcondition_failed`, and
  backs the goal off while its twin still passes; a mixed tick
  (one pair + one loner, cap 3) → 2 per-action + 1 batch collect.
- Interference units: same/different building, box, pos, unit
  (id and name), job, lever; `log`/`pause`/`ui:` never interfere;
  dig-clear vs dig-designate interferes, two designates do not; a
  deferred twin still forces the fallback (whole-list rule).
- Malformed-input table for `_action_targets` (17 cases):
  non-dict kwargs, string/bool/float/None ids, pos as string /
  wrong length / with bool / with string, box wrong length / with
  string, unit empty string / bool / None, bool job_id — none
  raises, none invents a key; a valid key survives alongside junk.

## What was NOT changed

- `max_actions_per_tick` / `MAX_ACTIONS_PER_TICK`: untouched
  (raising the cap is step 4/D, after B lands).
- No change to the M1 driver, the daemon, pause discipline, the RPC
  lock, the journal schema, or the diary.
- No parallel execution, no skipped verification. Every executed ok
  action is still verified exactly once — either per-action
  (interfering pair) or against the batch-end state (independent).
  A failed action is still never verified (VG-47).
- No config change.

## The one behavioural delta (pinned by a test)

The slot is consumed provisionally on the action's own ok. Under the
old per-action path, an action whose postcondition failed did NOT
consume its slot, so the next decision in the same tick could run.
Under batching the verdict is only known at end of tick, so the
slot stays consumed and the next decision is deferred instead.
`test_batch_failure_keeps_slot_consumed` pins this: cap 2, three
decisions, first action's batch verification fails → third stays
deferred. This only bites in the postcondition-failure case (a
failure path, not the steady state), and the deferred decision is
re-decided fresh next tick. A failed action (result.ok False) still
frees its slot exactly as before.

## Cost model: traced from code, NOT measured

No fresh live measurements exist for this track — the live journal
is coordinator-owned and was not read, and no live tick was
observed. The numbers below are traced from the code comments the
design cites, not re-measured here:

- A full collect costs ~3 s per 30 s tick
  (`daemon.py:1849-1851`: "A full collect costs ~3s per 30s tick").
- The old poll cadence (lite ~1.6 s every 2.0 s + planner ~3 s/30 s
  + slow ~5 s/30 s) drove the RPC server to ~98% saturation with
  queueing, 30 s timeouts and stale replies; the 6 s/60 s cadence
  cut that to ~40% (`daemon.py:346-350`, measured 2026-11-26).
- Per-action RPC counts in the design (§1.4) are traced from
  `actions.py`, not timed live.
- `took_ms` is journaled per action but was not queried: the
  design's §5 measurement pass over `journal.db` (median/p95 per
  action kind) is still owed, and should be run by the coordinator
  before step B is sized — it grounds the B1 cost model this track
  could only trace.

What this track proves offline: the collect count per tick (1 for
N independent actions, 1 + 1 per interfering pair), not the wall
time. The wall-time saving (one ~3 s collect instead of N) follows
from the ~3 s figure above and must be confirmed live by the
`tick_ms` bar below.

## Offline verification

- New tests: `tests/test_throughput_step_a.py` — **22 passed,
  17 subtests passed**.
- Targeted file (`test_planner`): **208 passed, 18 subtests passed**.
- Full offline suite (the AGENTS.md invocation, never an
  improvised one): **3622 passed, 2 skipped, 13 deselected, 756
  subtests passed** in ~3 min. (Baseline at step E's merge was 3569
  passed / 739 subtests; the delta is this track's tests plus the
  VG-51-followup track that landed in between.)
- `ruff check src tests scripts`: **clean**.
- Self-review gate: full diff read as critic before commit — one
  nit fixed (unused `_ok` in the batch loop); no other findings.
  No duplicated blocks (the VG-23/34/35/35b map routing moved
  verbatim into `_finish_action`, not copied); no stale comments;
  no new public endpoint; the malformed-input table covers the one
  function parsing kwargs (`_action_targets`).

## Live-proof bar for the coordinator

After merge, on the live fort with the loop running (game state as
found — do not manufacture a crisis for it):

1. A tick that executes 2 independent actions shows **ONE**
   postcondition collect: the journal's `postcondition_failed`
   rows aside, the tick's RPC profile (or the daemon log / tick
   timing) shows one batch collect after the actions, not one per
   action. The practical check: `tick_ms` for a 2-action tick is
   ~3 s lower than the same shape of tick pre-deploy (the saved
   collect), and stays in the pre-deploy band — it must not grow.
   If `tick_ms` grows, the batch collect is not replacing the
   per-action ones.
2. An interfering pair falls back to per-action verification: a
   tick where two actions touch the same target (same building,
   same box, same unit) still journals a `postcondition_failed`
   row with the per-action reason when one of them fails — the
   fallback path is live, not just present in code. (This needs a
   tick where such a pair actually executes; if none occurs
   naturally, the bar is owed, not failed.)
3. A tick with a postcondition failure on the FIRST action defers
   the third decision (the pinned delta): the journal shows the
   first action `failed` with `[postcondition failed: ...]` and the
   third decision `deferred` in the same tick — not executed. If a
   postcondition failure never occurs live, this bar is owed.
4. No tick-time regression: the `tick done` line's `tick_ms` stays
   in its usual band (the batch collect replaces N per-action
   collects; the only new work is pure-Python target-key
   computation over a handful of decisions).
5. No verification is skipped: over a window of ticks, every
   executed ok action has either a batch verification (no
   `postcondition_failed` row and no missing-verification signal)
   or a per-action one — a tick that executes 2 actions and shows
   zero collects anywhere is a regression, not a saving. (The
   offline suite pins the collect counts; live, the `tick_ms`
   comparison in (1) is the observable.)

If (1) shows two collects for a 2-independent-action tick, the
batch did not engage — do not claim the step proved. If a
postcondition failure is ever journaled for an action whose effect
is visibly present in the game (a false failure), the batch-end
state is masking an effect — report it with the tick and the
actions; that is the failure mode the interference fallback exists
to prevent.

## Honest limits

- **No live measurement.** The ~3 s collect cost, the 98%/40%
  saturation figures, and the per-action RPC counts are traced
  from code comments and the design, not re-measured. The wall-time
  saving is an arithmetic consequence of those figures, not a
  measurement.
- **The journal measurement pass is still owed.** Median/p95
  `took_ms` per action kind from `journal.db` would ground the B1
  cost model; the coordinator owns live reads.
- **Interference is exact-equality on targets.** Two `designate_dig`
  boxes that overlap without being identical are treated as
  independent — the global `dig_total` check is threshold-based,
  so both still verify correctly, but a partial-overlap clear is
  not caught by the box rule (only an exact clear-mode pair is).
  `manager_order_create` vs `manager_order_remove` on the same
  order type share no target key (create names `job_type`, remove
  names `order_id`) — neither is emitted by `decide()` today, so
  the pair cannot occur in a planner tick; it is noted, not fixed.
- **Batch-end state is later than the old per-action state.** A
  transient effect that existed right after action 1 but is gone
  by end of tick (a queued job that already completed, drink
  already drunk) can false-fail where the immediate check would
  have passed. `postcondition.verify`'s own docstring names this
  staleness risk for a state "collected a tick later"; the batch
  window is seconds within one tick, not a tick later, but the
  direction of the risk is the same. A live false-failure of this
  shape should be reported, not dismissed.
- **Journal row order within a tick changes for batch actions.**
  Their rows are written at end of tick, after the tick's
  deferred/blocked rows; the returned records list keeps `decide()`
  order. Same tick, same content — but a reader that assumes
  journal order equals decide order within a tick will see the
  batch actions last.
