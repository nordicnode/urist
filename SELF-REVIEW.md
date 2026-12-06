# Self-review — affordance A/B re-run (pre-push gate, 2026-12-05)

Change: the farm biome detail (`src/dfagent_harness/affordances.py`,
`_farm` no-plan path — all-above and mixed-split details name the
biome constraint and point at the farm task), the
`DFH_NO_AFFORDANCES=1` switch (`src/dfagent_harness/assembler.py`,
`assemble()` — the section is omitted entirely), and tests
(`TestFarmLight` asserts the biome sentence + farm-task pointer in
both branches and its absence below ground; `TestAccountant`
asserts the switch omits the section and the default keeps it).
No catalog prose changed; no daemon change; no new game reads.

Why: the fixed-baseline A/B's treatment arm still proposed the
exact futile crop twice (MUSHROOM_HELMET_PLUMP on sunlit plots,
BERRIES_PRICKLE wrong biome) because the farm line named light but
not biome — and the re-run needs a control arm on current main,
which needs a way to turn the section off without reverting it.

## Critic pass (not author)

1. **One mechanism.** The biome sentence lives inside the existing
   `_farm` no-plan detail — no new decision path, no new family.
   The switch filters one entry from the `sections` list in
   `assemble()` — the section's builder, renderer, and cut form
   are untouched.
2. **Untrusted inputs.** `_farm_light` still trusts only ints
   (plot z, crop_index, surface_z); a non-int anywhere returns
   None and the family omits. The biome sentence names a
   constraint, never a per-plot verdict — no crop is named, no
   biome is named, so nothing in the line can be wrong about a
   plot the collect never saw. The switch reads one env var with
   an exact `== "1"` match; anything else leaves the section on.
3. **Error paths.** The filter runs after the sections list is
   built and before diffing, so a disabled section records no
   baseline (re-enabling renders in full, never a stale
   "unchanged" one-liner). The `_affordances` computation still
   runs when disabled — it is pure (state in, text out; no probes,
   no store writes), so computing and dropping it costs nothing
   and cannot fail a tick (it is still behind `_guard`).
4. **No extra probe.** No new game reads anywhere. The farm-task
   pointer reuses the existing route name (`POST /v1/tasks/farm`)
   already in the catalog/suggestion text.
5. **No stale docs.** `_farm` and `_farm_light` docstrings record
   the biome rule and its live-observed grounding (plot #3
   BIOME_MOUNTAIN vs plots #8/#14 taking prickle berries);
   the assembler comment at the filter records why the switch
   exists and why it is read in `assemble()`; the `TestFarmLight`
   class docstring records the follow-up.
6. **Budget.** No catalog prose added. The token pin is unchanged
   (1490) — but see the finding below: the fixture has no fallow
   plot, so the pin does not cover the new sentence. The live
   first-call delta is +637 tokens (25,596 → 26,233, same start
   tick 109713, same code, section on/off) and is reported in
   HANDOVER, not hidden.
7. **Fixed in review:** nothing in the code needed changing. Two
   process traps were caught during the run and are recorded in
   STATE.md instead: fish rejects `VAR=value` / `$?` and bare
   `pgrep -f` matches its own command line; `load_pristine.py`'s
   first collect hits the `loadgame` screen, so verification
   polls until `dwarfmode/Default`.

## Findings the review records (not merged as fixed)

- **The token pin does not cover the new sentence.** The pin
  fixture (`_state()` in `test_assembler.py`) has no FarmPlot, so
  the farm line there is "no farm plot built" and the pin stays
  1490 with the change. The sentence's cost is measured live
  (+637 for the whole section, first call) instead. A pin that
  covered a fallow-plot fixture would catch silent wording drift
  in this line; that is a test-improvement candidate, not a
  correctness gap.
- **The plan's fallow why doesn't name biome.** `task:farm` failed
  twice in the treatment arm on plot #3 (MOUNTAIN) with the generic
  "no seeds on hand for a crop that grows in this season and
  light, or no workshop..., or too few days left" — the model did
  the sanctioned thing and the plan told the truth, but without
  the biome reason. The `_ranked_candidates` biome exclusion is
  silent. Candidate follow-up: name the biome in the plan's why.
- **Gather family absent on a cold cache.** The treatment arm
  re-gathered the same dead-shrub box three times; snap0 carries
  no gather line (no `gather_box` derived yet). Known cold-cache
  gap, separate track — not an affordance failure, but it is why
  the treatment arm's overall ok=0 (7/14) barely moved.
- **Dig improvement unattributed.** Dig went 4/3 → 5/1, but with
  n=5 decisions per arm and the dig line only saying "ready", the
  review does not attribute it to the section. The verdict table
  reports it; the claim does not use it.

## Verification

- Offline suite (exact AGENTS.md invocation, worktree):
  **6874 passed, 2 skipped, 13 deselected, 1506 subtests**;
  ruff clean (`All checks passed!`).
- Live before/after on the same pristine 337-04-08 fort (tick
  109713): Arm A daemon (`DFH_NO_AFFORDANCES=1`) serves a snapshot
  with **no Affordances section** (`proof/affordance-ab-rerun/
  armA_snap0.json`); Arm B daemon renders the section with the new
  farm biome sentence in full (`armB_snap0.json`).
- Live A/B, equal decisions: Arm A 5 ticks, 11 covered proposals,
  6 futile (54.5%); Arm B 5 ticks, 7 covered, 1 futile (14.3%);
  both `max_ticks reached`. Farm 6/3 → 0 proposals. Full table,
  limits, and files in HANDOVER and STATE.md.
