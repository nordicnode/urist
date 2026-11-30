# INTEGRATION — VG-30: build_trap verifies material after construction, not at placement

## Problem

`build_trap` verified the construction material immediately after
placement. But `constructBuilding` places a trap with mat NONE and
the material is assigned *during* construction, so the action
failed good builds.

Live evidence (2026-11-30, wiring proof P5, scratch fort):
`build_lever` at (96,90,50) placed trap #10 (stage 0, mat NONE,
contained 0) and returned `ok=False`: "trap #10 placed with no
material (mat NONE) — the game assigned no construction item;
deconstruct it and retry". The probe had returned the correct
material (TRAPPARTS, mat_type 0, mat_index 162, accessible 3) and
`build_trap` passed it to `act_build.lua` — but the game placed the
building with mat -1. After one 30 s unpause window the
ConstructBuilding job completed: trap #10 is stage 1, Trap/Lever,
contained 1, `probe_bldg_mat` reads mat_type 0 / mat_index 162 /
INORGANIC:SILTSTONE, and TRAPPARTS accessible dropped 3 → 2
(mechanism #6915 consumed). The build was fine; it just needed
construction time. The same eager check fired again on the P5 redo
(same outcome, lever built fine).

## What changed

`src/dfagent_harness/actions.py` — `build_trap` only:

- The placement-time `probe_bldg_mat.lua` call is now **recorded,
  never failed on**. Its result rides in the result detail as
  `mat_at_placement` (`mat_type` / `mat_index` / `mat_name`), so the
  before/after is visible in the driver log. A probe that itself
  errors is still a transport `_Fail` (the read never happened —
  the Table 5 row 2 rule, unchanged).
- The material is verified **after** `_wait_construction`, with a
  second `probe_bldg_mat.lua` call once the construction job has
  cleared. Its result rides in the detail as top-level `mat_type` /
  `mat_index` / `mat_name`.
- The genuine-failure case still fails: if construction completes
  and the trap still has no material, the action returns `ok=False`,
  `error_kind="verification"`, with the corrected reason:
  "trap #N finished construction with no material (mat NONE) —
  construction completed without assigning a mechanism; the trap is
  unusable, remove it and build a fresh one". The old
  "placed with no material … deconstruct it and retry" reason is
  gone from `build_trap` entirely.
- Timeout and cancelled-construction paths are unchanged (same
  reasons, same error kinds). `build_lever` needs no change — it
  re-wraps `build_trap`'s result wholesale, so the new detail and
  reasons flow through.
- Docstring updated to state the material is assigned during
  construction (VG-30).

`src/dfagent_harness/lua/probe_bldg_mat.lua` — comment only:

- The blanket claim "A building placed with mat NONE can never be
  constructed" is now disproven for traps, so it is scoped to
  workshops (carpenter #22, 2026-11-26) with a note that traps
  assign material during construction and `build_trap` verifies
  only after the wait. No Lua behaviour changed.

`tests/test_actions.py` — fake + tests:

- `FakeGame` gains a `mat_assign` knob (`"placement"` default,
  `"construction"`, `"never"`) plus a `pending_mat` map. Under
  `"construction"` a Trap build is placed mat NONE and gains the
  material the probe passed to `act_build.lua` when construction
  completes; under `"never"` it stays mat NONE. Trap builds only —
  workshops keep placement assignment. This mirrors the live game:
  the filter is passed, placement still reads -1.
- Three new tests:
  - `TestBuildTrap.test_trap_mat_none_at_placement_succeeds_once_built`
    — material arrives during construction → `ok=True`, placement
    probe recorded mat NONE, final mat is (0, 162).
  - `TestBuildTrap.test_trap_mat_none_after_construction_still_fails`
    — construction completes with no material → `ok=False`,
    `verification`, reason "finished construction with no material";
    the old strings are asserted absent.
  - `TestBuildLever.test_lever_mat_none_at_placement_succeeds_once_built`
    — the live case itself (lever), same shape.

Deliberately NOT changed (out of scope, flagged not dropped):
`build_workshop` and `build_depot` keep their eager mat-NONE
fail-fast and their "deconstruct it and retry" reasons. VG-30's
evidence is trap-only, and the workshop rule rests on its own live
observation (carpenter #22, 2026-11-26: a mat-NONE workshop's job
can never be worked). A follow-up track should live-test whether
workshops/depots also get their material during construction before
touching them — do not extend this fix by analogy.

Known trade-off: a genuinely mat-less trap now waits out
construction (up to `build_timeout`) instead of failing instantly
at placement — that wait is the only way to tell a good build from
a bad one, and the timeout path stays honest about it.

## Verification (offline only — no daemon, no live tests, no game)

Exact offline invocation (per AGENTS.md, never `-k "not live"`):

```
.venv/bin/python -m pytest tests/ -q --ignore-glob='tests/*_live.py' \
  -k "not TestBriefingsLive and not TestCatalogLive and not TestDiagnoseLive \
  and not TestSitesLive and not TestTasksLive and not TestWikiLive"
```

- Baseline (before, HEAD 8ff9afb): **3026 passed, 2 skipped,
  13 deselected, 455 subtests passed**.
- After: **3029 passed, 2 skipped, 13 deselected, 455 subtests
  passed** (+3 new tests, zero regressions).
- `ruff check src tests scripts`: clean (before and after).
- Mutation check: with the production fix stashed (tests kept),
  all 3 new tests fail and the pre-existing transport test still
  passes — the tests prove the fix, not the fake.

## Pre-push self-review (gate, 2026-11-30)

Re-read the full diff as a critic. Findings:

1. No new function parses untrusted input, so no new
   malformed-input test table is owed. The new probe reads use the
   existing tolerant `.get(..., -1)` + `in (None, -1)` pattern, same
   as the code they replaced.
2. Error paths end the right thing: placement-probe failure and
   final-probe failure are both transport `_Fail` (read never
   happened); timeout / cancelled paths unchanged; post-construction
   mat NONE is `ok=False` / `verification` with the true reason;
   success carries the final material in the detail.
3. No duplicated blocks worth extracting: the two probe call sites
   serve different points in the flow; the repo repeats the
   `_run_helper` + ok-check inline everywhere.
4. No stale comments/docs left by this change: `build_trap`
   docstring and the `probe_bldg_mat.lua` header are corrected;
   `act_build.lua`'s header stays accurate (it describes the
   carpenter #22 workshop observation and the filter is still
   passed); `ACTIONS.md` never documented the trap mat check.
   The `build_workshop` / `build_depot` eager checks are
   intentionally untouched — see "Deliberately NOT changed" above.
5. No new public function; the behaviour change is covered by 3
   offline tests (plus the mutation check above). No downstream
   consumer reads the new detail keys (`stage_at_placement`,
   `mat_at_placement`, `mat_type`/`mat_index`/`mat_name` in the
   result detail) outside the tests — the postcondition verifier
   works off before/after state.
6. One behaviour note, not a defect: see "Known trade-off" above.

No fixes were needed from the review.

## Live-proof bar (for the coordinator, after merge)

UNVERIFIED until proven live against the real game. Do not close
VG-30 on the offline suite alone.

1. On the scratch fort (or main fort with a free 1x1 site and a
   mechanism in stock), run `build_lever` at a fresh pos and
   confirm it returns `ok=True` on the first attempt — no
   "placed with no material" failure — and the lever stands as
   Trap/Lever with a mechanism consumed from stock.
2. Confirm the detail trail shows the VG-30 signature:
   `mat_at_placement.mat_type == -1` at placement and a real
   material (`mat_type` 0 / `mat_index` 162 / INORGANIC:SILTSTONE
   in the P5 case) in the final detail — i.e. the model can see
   the material arrived during construction.
3. Confirm the same for a defensive trap type (`stonefall` via
   `build_trap`), not only the lever.
4. Negative case (only if a mat-less completion can be produced
   live; do not fabricate one): a trap whose construction finishes
   with mat still NONE must return `ok=False` / `verification`
   with "finished construction with no material" — never `ok=True`
   and never the old "placed with no material" reason.
5. Re-run the offline suite + ruff after the merge; the merge must
   not reintroduce the placement-time failure (check
   `build_workshop` / `build_depot` were not swept into this
   change — they intentionally still fail fast).
