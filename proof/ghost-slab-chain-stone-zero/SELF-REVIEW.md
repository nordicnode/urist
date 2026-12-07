# SELF-REVIEW — ghost-slab-chain-stone-zero (pre-push gate)

Re-read the full diff as a critic before commit. Diff: planner.py
+39/−33 (gate hoist + 1d2 wiring + stone-0 text), stone_dig.py
+64 (new `dig_gate`), assembler.py +32/−17 (dig_site threading),
slab.py +7/−3 (docstring only), tests +314 (10 dig-gate + 6 1d2
+ 3 suggestion tests, 1 comment fix).

## Untrusted-input validation

- `dig_gate` never raises: a non-dict summary reads as the gates
  failing (ready False, allowed False, hold reason naming the
  unreadable input); the stress `TypeError` guard is the planner
  block's own (GLM T3b-2), including the malformed-miner-record
  case (`stress` a non-dict). Covered by
  `test_malformed_summary_never_raises` and
  `test_malformed_miner_record_is_held_not_crash`.
- The `citizen_list` read uses `.get(...) or []` where the old
  planner block indexed `s["citizen_list"]` directly — a
  hardening, only reachable on summaries `_summary` never
  produces (the key is always present). No behaviour change on
  any real summary.
- `_slab_step_suggestion` keeps its broad try/except → None;
  `dig_gate` cannot raise out of it anyway. `next_slab_step`
  still validates the plan dict itself (`_stone_step`'s
  malformed-plan table, merged) — the gate hands it a plan from
  `next_dig_plan` or None, never an unvalidated dict.
- `suggest()`'s new `dig_site` param is keyword-only in
  practice (appended after `live`, default None); the only
  in-repo caller is `assemble()`, which passes the daemon's
  derived site. Other callers/tests keep the old behaviour.

## Error paths

- Gates failing → `None` from the suggestion (fall-through
  applies, §5 hold log names the blocker) and the 1d2 text
  names the gate blocker instead of the old workshop claim.
  Covered: no-miner and no-pick at both levels.
- Gates passing, no plan → the held diagnosis (`slab:dig:held`)
  at both levels, never silence. This is load-bearing on the
  merged semantics: `ready` is True when the gates pass EVEN
  with plan None — my first draft set `ready = plan is not
  None`, which would have re-silenced the no-site case; the
  `test_no_site_is_held_diagnosis` test caught it before the
  suite ran. The docstring now states the shape explicitly.
- No re-queue hazard: the suggestion's dig kwargs are the §5
  plan's kwargs, identical to rule 4a's `slab:dig` — the same
  dedupe the merged fix relies on. The suggestion names an
  action; it queues nothing itself.
- 1d2 with a passing gate never reaches the new `_no_slab`
  stone branch: the step above is the dig or the held diagnosis
  and the text names it instead. The branch is only reachable
  with the gates failing, so `_dig_hold_reason` (or the no-pick
  fallback) is always meaningful there.

## The hoist (the one structural risk)

- The gate block + plan computation moved from just above rule
  4a to just above rule 1d2, and the inline computation became
  a `dig_gate` call. The move is pure: the block reads only the
  summary and the `dig_site` param, both fixed before 1d2, and
  nothing between 1d2 and 4a assigns `dig_site`,
  `_dig_allowed`, `_dig_hold_reason`, `_no_pick_at_all`,
  `_slab_dig_plan` or `_slab_dig_ready`. §5's uses of
  `_dig_allowed` / `_dig_hold_reason` / `_no_pick_at_all` are
  unchanged and read identical values — verified by the full
  suite (7533 passed, incl. all §5 hold-log tests) and by the
  live S2 baseline tick, where rule 4a queued `slab:dig` for
  Kivish Alåthudiz exactly as before.
- `dig_gate` reproduces the old block value-for-value:
  `allowed` stays True when stone is not 0 or stocks are
  unreadable (the gates only bind at stone 0); `no_pick` is
  computed unconditionally; a missing picks section is unknown,
  never a hold. Pinned by `TestDigGate` (10 tests).
- No duplicated blocks: the gate logic now lives once, in
  `dig_gate`; the old inline planner block is deleted, not
  copied.

## Duplication / shape

- No new backoff or dedupe invented. The suggestion's dig is
  the §5 plan object, passed through — never re-derived in the
  assembler (the `dig_site` arrives from `assemble()`, which
  already had it in scope for `_affordances`).
- The 1d2 stone-0 text is the only place that branches on the
  hold reason; it does not duplicate the §5 hold-log wording,
  it quotes the reason itself (`_dig_hold_reason`).
- `_gate` is a fresh local in both `decide()` and
  `_slab_step_suggestion` — no collision with any existing
  name in either function (checked by grep).

## Stale comments / docs

- Fixed during review: `stone_dig.py`'s module docstring said
  "no harness imports" while `dig_gate` lazy-imports `.stress`
  — now reads "no top-level harness imports … (dig_gate
  lazy-imports .stress inside the function)".
- `slab.py`'s "old callers passing neither" line updated: every
  in-repo caller now passes both dig args.
- The rule-4a comment block still describes the stone-0 step
  correctly after the hoist (the plan "rides in when the dig
  gates pass"); the §5 comment block above `_dig_would_fire`
  still describes the hold-log behaviour correctly.
- No README/HANDOVER changes: the coordinator owns HANDOVER.md;
  the fix restores the chain's stated behaviour in the two
  guidance expressions, it adds no user-facing feature.

## Tests for the new surface

- `dig_gate` (10): gates passing returns the §5 plan; stone
  present / no stocks do not bind; no miner / breaking miner /
  no pick hold; unknown picks never hold; no site is the held
  diagnosis (ready True, plan None); malformed summary and
  malformed miner record never raise.
- 1d2 (6): gates passing names the dig as the lever,
  mason-present and mason-missing; no miner / no pick name the
  true blocker and never claim "no mason's workshop built";
  no site names the held diagnosis; stone-present control names
  the make step.
- Suggestion (3): gates passing + site → concrete
  `dig_to_completion` (down-stair, §5 kwargs), no brew/farm;
  no site → held diagnosis, no brew/farm; mason-missing digs.
  The pre-existing no-stone test still passes (its fixture has
  no MINE holder, so the gates fail) — its comment now names
  the real blocker instead of "no stone".
- Baseline check (src stashed, tests kept): 8 failed, 1 passed
  (the stone-present control); the `dig_gate` tests fail at
  import without the fix. New tests fail without the fix and
  pass with it.
- Fixture grounding: Athelunol dump (stone 0, MINE holder
  citizen 15196, stress category 3) and the §5 site shape
  (stairs (97, 97, 175), room (94, 94, 174, 100, 100, 174)) —
  live shapes, not invented values.

## Nits (no change)

- The 1d2 stone branch keys on `s["stone"] < 1`, while the gate
  keys on `stone == 0`: a malformed negative stone would reach
  the branch with the "no stone-bearing dig site" fallback
  text. Pre-existing edge (the old text had the same branch
  shape); stocks are counts from the collect, never negative.
  Left as-is.
- The food branch of `suggest()` (dying dwarf + hunger text +
  food in stock) still does not route to the slab suggestion —
  it just `continue`s. Same wrong-step shape the drink branch
  had; out of scope for this brief, logged as a follow-up
  candidate in PROOF.md.

## Live verification (see PROOF.md)

- Fort 1 (S1 129-07-03: Logem Raving, 11 ghosts, stone 0, no
  mason's): baseline 3 ticks — 1d2 row in the old form, snapshot
  suggests gather+brew for a dwarf who will not drink. Fixed
  2 ticks — 1d2 row names the dig and the true blocker (no able
  miner); suggestion correctly unchanged (gates fail live).
- Fort 2 (S2 334-07-15: 24 citizens, 1 ghost, stone 0, no
  mason's): baseline tick 1 — rule 4a queues `slab:dig` for
  Kivish Alåthudiz (merged fix intact); no dying-dwarf item, so
  the suggest leg does not present there; probe stopped.
- Not proved live, stated in PROOF.md: the workshop-present
  variant (no available save has a mason's workshop) and the
  gates-passing dig suggestion (no available save presents a
  dying insane dwarf with drink in stock AND an able miner AND
  stone 0) — both pinned offline.

Verdict: ship it. One docstring fixed during review; one
pre-existing nit and one out-of-scope follow-up noted, no
changes needed.
