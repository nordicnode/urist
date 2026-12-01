---

# INTEGRATION.md — VG-47: brew queue never lands

Branch: `track/vg47-brew-fix`, base `origin/main` `c8ab1ad`. Offline
track only — no live game touched, no live proof run. This section is
self-contained; the coordinator moves it to
`docs/integrations/INTEGRATION-VG47-*.md` at merge time.

## The symptom

11 identical `postcondition_failed` rows (by 2026-12-01 ~06:31 UTC):

```
queue_job {'building_id': 8, 'job': 'brew', 'count': 3} ::
  expected 3 new brew job(s) on building #8 (job_type 211, reaction
  BREW_DRINK_FROM_PLANT), but matching jobs went 0 -> 0 (delta 0)
```

Decisions 2479/2495/2504/2513 `ok=0`, the next decisions backoff. Drink
16 and falling, brewable plants 1, empty barrels 38, food 323.

## Root cause (two defects, one stall)

**Defect 1 — the planner over-asks (the stall).** The brew rules gated
on "any stock at all" but queued a fixed count:

- Rule 2 warn branch (`planner.py`, drink <= warn): hard `count: 3`.
- Rule 2b2 trend rule (`survival.py` `trend_survival_actions`): hard
  `count: 3` (warn) / `5` (critical).
- Rule 2 critical branch already capped at `min(5, brewable)` — but not
  by barrels or by copies already queued.
- §1 no-able-worker rule: `min(5, brewable)` — same gap.

`queue_job`'s fail-fast (`actions.py` ~1959-1984, via
`materials.check_job`) needs **1 brewable plant + 1 empty barrel per
copy, counting copies already queued** (`per_job * (count +
already_queued)`). Live: need 3 plants, have 1. Verified offline
against the live numbers:

```
check_job('brew', {1 plant, 38 empty barrels}, count=3)
  -> [{'need': 3, 'per_job': 1, 'have': 1,
       'label': '1 brewable plant', ...}]
check_job('brew', same stocks, count=1) -> []   # passes
```

The fail-fast reason formats (via `materials.format_shortage`) as
"need 3 in total (1 brewable plant each), have 1" — exactly decision
2479's diagnosis text. So the live failure IS the plant fail-fast: the
shortage is real but *relative to the asked count* (3), not absolute (1
plant exists, and 1 brew is queueable). The total-vs-empty barrel
mismatch was ruled out as the live cause: the planner's `barrels` is
already EMPTY barrels (`planner.py` `_summary`), and 38 were on hand.

The postcondition matching itself is sound: `jobs.lua` emits numeric
`job_type` + `reaction`, `_check_queue_job` matches `211` +
`BREW_DRINK_FROM_PLANT`, and the M1 brew proves a landed brew matches.
No second cause is needed — the 0 -> 0 rows are fully explained by "no
job was ever queued".

**Defect 2 — the planner mislabels the refusal (the 11 rows).**
`Planner.tick` ran `_verify_postcondition` UNCONDITIONALLY after `act()`
(`planner.py` ~2595). `act()` never raises: a fail-fast becomes
`ActionResult(ok=False, error_kind="precondition")`. The verifier then
counted matching jobs before/after (delta 0 < 3) and logged
`postcondition_failed` for an effect the action never attempted. R2-2's
own contract is "a fail means the action reported ok but its effect is
absent" — an action that reported `ok=False` claimed nothing, so the
event was a category error, and the journal made a refused queue look
like a broken queue mechanism.

Backoff was already firing (180 s, `DEFAULT_BACKOFF_S`) and is
sufficient as a throttle — the spam was one failed decision + one bogus
event per backoff interval, not a tight loop. The fix removes the cause
of the re-fire, not the backoff.

## The fix

**1. Cap the brew count at what the fail-fast will accept** — new helper
`_brew_affordable(s)` in `planner.py` (next to `_brewable_plants`):
`max(0, min(brewable - already_queued, empty_barrels - already_queued))`,
where `already_queued` is `materials.queued_count(..., 211,
"BREW_DRINK_FROM_PLANT")` — the fail-fast's own counting, so the cap
cannot drift from it. Applied at all four brew-queue sites:

- Rule 2 critical: per-Still `min(5, remaining)`, remaining shared
  across stills.
- Rule 2 warn: per-Still `min(3, remaining)`, remaining shared.
- Rule 2b2 fill-in: trend count capped at affordable; the decision is
  dropped entirely when nothing is affordable (brews already queued).
- §1 no-able-worker: gated on affordable > 0, count `min(5, affordable)`.

The cap is applied in the planner, not in `survival.py`: the trend
rule's 3/5 stays the "want", and the planner's fill-in (where
`building_id` is assigned) is the single choke point. Rule reason
texts name stock levels, never the count, so no reason text goes stale.

**2. Skip postcondition verification when the action failed**
(`planner.py`, `tick`): `verdict = _verify_postcondition(...) if
result.ok else None`. Verified as the right fix, not a mask:

- Verification can only ever *add* failure (turn ok into not-ok) or log
  events; it can never turn a failed action into a success — so skipping
  it on failed actions cannot hide a success.
- The failure itself is still journaled loudly: the decision record
  carries the fail-fast reason + the `diagnose_failure` fix
  ("Fix: gather plants ... Brewing needs 1 brewable plant per batch."),
  and a precondition failure still backs off.
- Deliberate tradeoff, pinned by test: a **transport** failure also
  skips verification now, so the old "a postcondition fail backs off
  even on a transport error" no longer applies. A transport failure
  retries next tick (the documented transport rule); the loop detector
  (3 consecutive failures → block, R2-1) is the backstop for one that
  keeps failing. No existing test pinned the old transport+postcondition
  backoff (the transport test uses a lock-less Planner, where
  verification is `None` anyway).

## Tests

`tests/test_planner.py`, +7 tests (424 -> 431 in the four touched
files):

- `DecideBrewScaleTests` (decide-level, live numbers):
  - `test_warn_brew_capped_at_one_plant_live_vg47` — drink 16, 1 plant,
    38 empty barrels, Still #8: exactly one brew, count 1.
  - `test_critical_brew_split_capped_across_stills` — 7 plants, two
    idle stills: counts 5 + 2 = 7, not 5 + 5.
  - `test_warn_brew_capped_by_already_queued` — 3 plants, 1 brew queued:
    count 2.
  - `test_warn_brew_capped_by_empty_barrels` — 10 plants, 2 empty
    barrels: count 2.
  - `test_trend_brew_capped_at_one_plant` — drink 25 (above warn, so
    only 2b2 fires), 1 plant: trend brew count 1.
- `PlannerPostconditionTests` (tick-level, mocked `act` + a fail verdict
  from the verifier, proving the verifier is never consulted):
  - `test_tick_failed_action_skips_postcondition_vg47` — fail-fast brew
    x3: verifier not called, zero `postcondition_failed` events,
    record carries "material shortage" + the gather fix, goal backs off.
  - `test_tick_transport_failure_skips_postcondition` — transport
    failure: verifier not called, no event, no backoff.
- Well-supplied path (pre-existing, unchanged): `test_postcondition.py`
  `TestQueueJob::test_queued_job_passes` (a landed brew passes its
  postcondition) and `test_tick_postcondition_pass_leaves_ok` (ok +
  verify pass stays executed). The fail-fast pass for count=1 was
  verified directly via `materials.check_job` (see Root cause above).

## Verification (offline, this worktree)

- Full offline suite (AGENTS.md invocation, final tree):
  **3433 passed, 2 skipped, 13 deselected, 708 subtests passed**
  (2 min 32 s). The run before the last test was added showed 3432
  passed — the +1 is `test_level_and_trend_brew_dedup_to_one_capped`.
- `ruff check` on touched files: clean (ruff 0.17.6).
- Baseline before the change (same four files): 424 passed, 146
  subtests. After: 432 passed, 146 subtests.

## Live-proof bar (NOT run — for the coordinator)

A brew job lands on Still #8 and completes, and drink rises. Suggested
checks on the live fort after deploy:

1. Next `drink:brew` / `drink:brew:trend` decision carries `count: 1`
   (1 plant on hand), executes `ok=True`, and no `postcondition_failed`
   row appears for it.
2. A brew job (CustomReaction + BREW_DRINK_FROM_PLANT) appears in the
   jobs list and completes; drink rises.
3. If plants hit 0 with drink still low, the planner emits
   `drink:gather` (not a brew fail-fast) — the honest path for a true
   plant shortage.

## What this does NOT do

- Does not change `queue_job`'s fail-fast, `materials.check_job`, or
  any postcondition matching — all three were correct.
- Does not change the backoff interval or the loop detector.
- Does not touch the live game, daemon, or saves (offline track).
