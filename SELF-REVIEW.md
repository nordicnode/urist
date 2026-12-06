# SELF-REVIEW.md — build-workshop-timeout (pre-push gate)

Re-read the full diff as a critic (2026-12-06). Branch
`track/build-workshop-timeout`, base `origin/main` @ `313b0d2`.
Files: `src/dfagent_harness/actions.py`, `planner.py`,
`catalog.py`, `survival.py`, `daemon.py`, `idle.py`,
`scripts/dfh-act.py`, `docs/ACTIONS.md`, `docs/PLANNER.md`,
`docs/STRESS.md`, `tests/test_actions.py`,
`tests/test_decision_llm.py`.

## Findings (all fixed before commit)

1. **`WORKSHOP_CONSTRUCTION_LABORS` missing from `actions.__all__`.**
   The sibling map `CONSTRUCTION_LABOR_BY_ITEM_TYPE` is listed;
   the new map (imported by `planner.py`, referenced by
   `idle.py`'s comment) was not. Added. The two new
   `DEFAULT_*` constants follow `DEFAULT_BUILD_TIMEOUT`'s
   precedent (not in `__all__`) and stay out.
2. **Catalog cap breach.** The first catalog-constraint draft
   pushed the full compact catalog to 43,741 pre-loop (> 43,600
   cap, `unlock_door` omitted) and the live catalog to 37,786
   (> 37,600 pin), failing 4 completeness tests. Fixed by
   tightening the constraint prose twice (final: full 43,570,
   live 37,615, omitted `[]`) and moving the live pin one +100
   step, 37600 -> 37700, per the established precedent in the
   test comments.
3. **Still/Kitchen merge broke a materials pin.**
   `test_build_workshop_names_per_kind_material` pins the
   literal "Still: 1 stone or 1 wood"; merging the line to
   "Still/Kitchen:" broke it. Restored the separate listing and
   recovered the chars with "an idle dwarf to build it".
4. **Verify-script snapshot-shape bug.** The first
   `verify_fix.py` assumed `/v1/snapshot` returns raw sections;
   it returns rendered text sections (top-level `tick` is the
   live year_tick). Fixed to read tick/paused/sites from
   `/v1/snapshot` (tick), `/v1/pause`, `/v1/status`, `/v1/sites`.
5. **Fail-fast site selection.** `/v1/sites` candidates are not
   guaranteed free (shrub at 98,93 sat inside both (97,92,65)
   and (97,91,65); the action's named alternatives ping-pong
   between them). Fixed by filtering candidates (shrub tile +
   built footprints) and trying them in score order until one
   passes the site check.
6. **`ruff format --check` is NOT the repo's gate.** HEAD itself
   is not format-clean (a format check would rewrite thousands
   of lines the track never touched). The gate is `ruff check`,
   which passes on every changed file.

## Untrusted-input validation

- `build_workshop` params: `kind` is stripped/lowered and
  looked up in `WORKSHOP_CATALOG` (unknown -> precondition);
  `pos` must be 3 ints; `build_tick_budget` is a float bound —
  a negative/zero budget expires immediately as a truthful
  timeout, never a crash; `build_timeout` is the wall backstop.
- `_construction_labor_holders`: citizens validated
  `isinstance dict`; `labors` read defensively (`.get` + `or
  []`); `mood` validated int-not-bool, missing reads as sane
  (fail open); the units read catches `_Fail`/`TransportError`
  and fails open (unknown pool), never refusing a build on a
  read that never happened.
- `_year_tick`: validates int-not-bool; catches `_Fail` /
  `TransportError` -> `None` (wall-only wait).
- The route passes `kind`/`pos` through `_req_seq` (3 ints)
  as before; no new route, no new HTTP body field.
- Malformed-input coverage (new tests): no-holder clothier /
  forge fail fast; insane sole holder fails fast; tick-budget
  expiry and wall-backstop expiry both name their bound.

## Duplication / scope

- No duplicated blocks: the fresh path's `_construction_done`
  closure (identical to `_wait_construction`'s predicate) is
  deleted — both paths now share `_wait_construction_ticks`.
  `_FORGE_LABORS` is now an alias into
  `WORKSHOP_CONSTRUCTION_LABORS` (single source of truth);
  `planner.py` uses unchanged.
- `build_depot` / `build_furniture` / other builders are
  untouched and keep the 120 s wall `DEFAULT_BUILD_TIMEOUT`.
  `DEFAULT_BUILD_TIMEOUT` itself is unchanged.
- The stale-plan guard (`STALE_ACTION_S`) is untouched.
- No new public endpoint; the `build` route forwards no new
  kwargs (defaults apply).

## Error paths

- Timeout -> `error_kind="timeout"` with the bound that fired
  named ("within 15000 game ticks (game advanced …)" or
  "within the 600s wall backstop (…)") plus `tick_budget` /
  `ticks_elapsed` in the detail. Tick ends, not run.
- Never-claimable -> `_Fail("precondition")` naming the labor
  and the fix (`labor_toggle` first). Nothing placed.
- Transport failure -> `_Fail("transport")` via `_read_section`
  (outcome unknown), except the tick read, which degrades to
  the wall backstop by design.
- Cancellation -> `error_kind="verification"` with the newest
  matching announcement, as before.

## Stale comments / docs

- VG-55 blanket corrected everywhere it taught the refuted
  claim: `actions.py` (docstring, VG-55 block,
  `CONSTRUCTION_LABOR_BY_ITEM_TYPE` comment), `catalog.py`
  (constraint), `survival.py` (rule 1e2), `planner.py` (the
  two "able" comments), `daemon.py` (probe-origin comment),
  `idle.py` (`JOB_LABORS` comment), `docs/ACTIONS.md`
  (heading signature + own-labor sentence + tick-bound wait),
  `docs/PLANNER.md` + `docs/STRESS.md` (rule-1e2 mirrors).
- Material-labor claims (no MASON/CARPENTER gate) stand and
  were left alone wherever they were correctly scoped
  (`planner.py` relief toggles, `slab.py`, `STRESS.md` material
  toggles, `ADVANCED_MECHANICS.md` forge note).

## Gate results

- Offline suite (exact AGENTS.md invocation): final full run
  on the committed tree — see PROOF.md for the numbers.
- `ruff check` on all changed files: clean.
- `TestBuild`: 23 passed.
- Live proof (scratch, same pristine state): see PROOF.md —
  clothier completes (13,767 ticks), craftsdwarf control fast,
  fail-fast names CLOTHESMAKER in 11.2 s with nothing placed.
- Pre-push review done, no open findings.
