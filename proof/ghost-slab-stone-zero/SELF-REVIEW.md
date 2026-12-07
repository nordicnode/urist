# SELF-REVIEW — ghost-slab-stone-zero (pre-push gate)

Re-read the full diff as a critic before commit. Diff: planner.py
+75/−25 (hoist + rule-4a wiring), slab.py +102/−3 (`_stone_step`,
two call sites), tests +220 (8 slab-unit + 7 decide tests).

## Untrusted-input validation

- `_stone_step` validates the whole plan dict before building a
  step: box exactly 6 ints (bools excluded — `isinstance(True,
  int)` is the classic trap), mode a non-empty str, surface_z
  int-or-None (bool excluded), entrance exactly 2 ints. A
  malformed plan reads as no plan → the diagnosis log, never a
  crash, never a blind dig. Covered by the 6-subtest malformed
  table (`test_malformed_plan_is_diagnosis_not_crash`).
- `buildings` non-list → `[]`; `reason` non-str/empty → the
  default "dig below the surface for stone". `ghost_name` /
  `stone` reach `_stone_step` only after `next_slab_step`'s
  ghost guard, and only from the two stone-0 branches.
- `next_dig_plan(dig_site)` at rule 4a: its docstring is "Never
  raises" and it returns None for a non-dict site, so calling it
  before §5 (instead of only in §5) adds no crash surface.
- `dig_ready` is a real bool from the planner; no other caller
  passes these params (only planner + tests, both keyword).

## Error paths

- Gates failing → `None`, and the §5 hold log names the blocker
  that tick (covered: no-miner → `expansion:dig:held`, no-pick →
  `expansion:dig:held`). No ghost → `None` (covered).
- Gates passing, no plan → `slab:dig:held` log (covered at slab
  level by `test_no_plan_logs_diagnosis` and at decide level by
  the no-site test). The chain never goes silent on stone 0 when
  it can speak.
- No re-queue hazard: the dig's kwargs are identical to §5's
  dig kwargs, so `decide()`'s identical-(action, kwargs) dedupe
  keeps `slab:dig` (P4) and drops `expansion:dig`. Live proof:
  zero `expansion:dig` rows in the fixed journal across 10
  ticks, while `slab:dig` executed three times.

## Duplication / shape

- The gate computation (able miner, pick) is computed once
  before rule 4a and reused by §5 — a pure move, byte-identical
  text, not a copy. The §5 hold-log emissions stay in §5.
- `_stone_step`'s decision shape mirrors the module's
  `_labor_step` shape (priority/domain/decision/reason/action/
  kwargs/goal_key). No new backoff invented: in-flight
  deduping stays with `dig_to_completion` (LP-13).
- The mason-missing branch order changed: stone < 1 now calls
  `_stone_step` BEFORE the no-sites check. Intended: without
  stone the site question is moot, and the dig/diagnosis is
  still the right step. With stone ≥ 1 and no sites it still
  returns None as before.

## The drink-yield removal (the one judgment call)

- Rule 4a deliberately does NOT yield to drink, unlike §5's
  dig. Reasons, all in the code comment: budgets are separate
  (survival 2, other 1) so the dig cannot displace a drink
  action; live decision 1504 shows the slab-chain dig
  proceeding with drink 19 < 20; the §5 yield would have
  suppressed the slab dig for the whole drink crisis (baseline
  ticks 1–2 both queued a drink decision every tick). Pinned
  by `test_drink_crisis_does_not_yield_slab_dig` (drink 0 +
  idle still → `drink:brew` fires AND `slab:dig` fires).
- §5's own drink yield is untouched.

## Stale comments / docs

- The §5 comment block above `_dig_would_fire` still describes
  the hold-log behaviour correctly after the hoist; its
  parenthetical "(the old code let dig_allowed raise TypeError
  here; GLM T3b-2)" is historical and now points at the hoisted
  block rather than §5 — slightly off, not misleading about
  behaviour. Left as-is (nit, no behaviour).
- The `_stone_step` docstring line-break "never re-derives /
  digging" is awkward but harmless; ruff clean.
- No README/HANDOVER changes: the coordinator owns HANDOVER.md;
  the fix needs no doc section (it restores rule 4a's stated
  behaviour, it does not add a user-facing feature).

## Tests for the new surface

- Slab level (8): mason-missing digs, mason-present digs,
  deep-plan digs, no-plan diagnosis, gates-failing silent,
  no-ghost silent with plan, malformed-plan diagnosis,
  stone-present ignores dig plan.
- Decide level (7): ghost+stone0+site → exactly one dig
  (`slab:dig`, kwargs == plan kwargs, no `expansion:dig`);
  mason-present digs; no-site → `slab:dig:held`; no-miner /
  no-pick → silent + `expansion:dig:held`; no-ghost →
  `expansion:dig` unchanged; drink crisis → `drink:brew` AND
  `slab:dig`.
- Baseline check (src stashed, tests kept): 16 failed, 4 passed
  — the passes are the three guard-rail absence tests plus the
  malformed-plan node (its 6 subtests fail on baseline with
  `TypeError: unexpected keyword 'dig_plan'`). New tests fail
  without the fix, pass with it.
- Fixture grounding: the decide tests use the Athelunol dump
  (`tests/fixtures/observe-athelunol.json`, stone 0, MINE
  holder citizen 15196 stress category 3) and the §5 site shape
  (stairs (97,97,175), room (94,94,174,100,100,174)) — live
  shapes, not invented values. The deep-plan test uses a
  deep_room with centre class "soil" (live-observed).

## Live verification (see PROOF.md)

- Baseline 2 ticks: 39 decisions, zero `slab:*` rows (silence
  reproduced, 6 ghosts known, stone 0, no mason's).
- Fixed 10 ticks: `slab:dig` ok=1 (down-stair, then up-stair),
  `slab:mason` ok=1 (bldg 44), `slab:dig` ok=1 (deep room),
  `slab:make` ok=1 (building 44, make_slab). Stone 0 → 1 → 0
  → 5. Both stone-0 branches exercised live.
- Dig-ok1 finding: not a false ok, not verification lag — the
  down-stair carves the dug room's soil floor (column probe:
  z64–65 `floor`, z63 `stone`), which yields no boulder; stone
  arrives only when the dig cuts rock (z63 up-stair → stone 1,
  z63 room → stone 5).

Verdict: ship it. One nit noted, no changes needed.
