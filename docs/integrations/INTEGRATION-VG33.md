# INTEGRATION — VG-33: build_workshop fails fast on a missing construction labor; LP-26 relief rule enables it
#
# NOTE (VG-55, 2026-12-02): the labor premise this track is built
# on is FALSE live — a labor-less dwarf built workshops #21-#24
# on Udibendok, #24 with no citizen holding CARPENTER, MASON or
# BUILD_CONSTRUCTION. The fail-fast was removed, rule 1e2's
# "able dwarf" was redefined to any sane citizen, and the
# relief/slab labor toggles are retained as sequencing steps
# only. This file is the historical record of the VG-33 track;
# its "can never complete" and "that claim is wrong" passages
# below describe what was believed then, not the game.

Track: `vg33-workshop-construction-labor`, from `fdbaf75`.
Offline-only track: no daemon, no live tests, no RPC, no game
touched. The coordinator gates the commit alone, merges, and
live-proves after merge.

## The problem

Live, 2026-11-30 ~13:20 UTC, main fort: decision 1661 "build a
craftsdwarf's workshop (craft relief)" returned ok=0 —
"workshop #22 placed but construction did not finish within
120.0s". Workshop #22 EXISTS (Craftsdwarfs, center (106,106,175),
construction_stage 0, jobs 1 — a construction job is pending)
but can never complete: the build used wood (stone 0, wood 85),
so construction needs a dwarf with CARPENTRY, and Logem (the
sole citizen, labors BREWER/HERBALIST/MINE/PLANT/STONE_CRAFT)
has neither CARPENTRY nor MASON. Two defects:

1. `build_workshop`'s catalog note says it "fails fast on a
   missing material rather than queuing a job that can never be
   worked" — but it did NOT fail fast on a missing construction
   LABOR, so it placed a workshop that can never be built and
   burned the full 120 s timeout.
2. The LP-26 relief rule (planner 1f, `stress_relief.craft_step`)
   builds the workshop but never enables the construction labor,
   so the relief chain stalls at its first step (the STONE_CRAFT
   toggle, decision 1665, DID land ok=1 — but with no workshop,
   no craft can be queued).

A third, latent defect: `suspended_job.py` claimed
"ConstructBuilding has no labor gate in DF (any dwarf builds)".
That claim is wrong and is corrected here — it is what let the
gap hide: the no-worker diagnosis never fired for the pending
ConstructBuilding job because the table had no row for it.

## The construction-labor mapping (grounded, not guessed)

**Wood build → CARPENTER. Stone build → MASON.** The labor is
MATERIAL-determined, not workshop-type-determined.

How it was grounded, in order of strength:

1. **In-repo, already claimed but unenforced.** `catalog.py`
   `build_workshop` already told the model the build needs "a
   dwarf with the matching labor", and `build_depot` names it
   "(masonry / carpentry / metalsmithing)" for stone / wood /
   metal. The code just never checked it.
2. **DF wiki, Building designer (v0.34).** A building is built
   in two stages — the first by the architect when one is
   required, the second "by a mason (if the building built from
   stone, stone blocks, or glass blocks), a carpenter (if it is
   built from logs or wood blocks), or a metalsmith (if it is
   built from metal bars, blocks, or metal ores)". Workshops
   that need no architecture skip stage one; the material rule
   for the building stage is the same.
3. **DF wiki, Workshop.** "You must have a dwarf with the
   appropriate labor enabled to build the workshop... For
   instance, to build a carpenter's workshop, you must have a
   dwarf with the 'Carpentry' labor enabled."
4. **In-repo, docs/CERAMICS.md §6.1.** "Construction labor is
   Masonry for stone, or Blacksmithing, Weaponsmithing, Armoring,
   or Metalcrafting for metal (Kiln page)."
5. **Live evidence (VG-33).** Workshop #22, wood, stage 0, its
   ConstructBuilding job pending for the full 120 s, sole citizen
   holding neither CARPENTER nor MASON.
6. **Fixture.** Both tokens are in
   `tests/fixtures/runtime-enums-0.47.05-r8.json` unit_labors
   (pinned by test).

**Honest caveat, stated plainly.** The live evidence is
confounded: Logem was berserk around that window (LP-26: he went
berserk ~12:10 UTC the same day), and a berserk dwarf works no
job at all — so #22 sitting unworked does not by itself prove
the labor was the blocker. The mapping stands on (1)–(4), not
on (5) alone; (5) is consistent with it, not proof of it. The
live-proof bar below is what settles it: a wood workshop must
complete with CARPENTRY enabled and fail fast without it. If
live-proof shows a wood workshop completing with NO carpenter
holding the labor, the mapping is wrong and this fix is reverted,
not patched around.

**Scope of the map.** Only BOULDER → MASON and WOOD → CARPENTER.
No workshop in WORKSHOP_CATALOG builds from metal, so there is
no BAR row (the kiln note's metalsmithing set is not needed
here). An unmapped material skips the check (fail open, old
behaviour) rather than refusing a build the map cannot judge.

## What changed

### (a) build_workshop fails fast on a missing construction labor

`src/dfagent_harness/actions.py`:

- New `CONSTRUCTION_LABOR_BY_ITEM_TYPE` (`BOULDER → MASON`,
  `WOOD → CARPENTER`, exported), with the grounding above in
  its comment.
- New `_any_citizen_holds_labor(units_section, labor)`:
  true when a living citizen in the units section holds the
  labor. Malformed input fails closed (False): non-dict
  section, non-list citizens, non-dict citizen, missing /
  non-list labors never read as "holds it". Only living
  citizens count — visitors, livestock, ghosts and the dead
  cannot take fort jobs, and units.lua already partitions them
  out. A citizen who holds the labor but cannot work (insane,
  busy) still counts: this is the "can anyone work it" gate,
  not a willingness check.
- In `build_workshop`, after the material probe loop picks the
  material the build WILL use (first accessible in catalog
  order) and before any placement: when the material maps to a
  labor and no citizen holds it, raise `_Fail("precondition",
  ...)` naming the labor, the material, and the fix
  (`labor_toggle` it on first). Nothing is placed, no
  `act_build.lua` call is made, no timeout is burned. A failed
  units read is a transport failure, like every other section
  read in the action. Docstring updated.

This guards EVERY build_workshop caller, not just the relief
rule: direct model builds, the still rule, the mason build, the
slab rule. In a normal multi-dwarf fort a MASON / CARPENTER is
almost always held, so the check only fires where the old code
would have burned 120 s.

### (b) The LP-26 relief rule enables the construction labor

`src/dfagent_harness/stress_relief.py` (`craft_step`):

- New `CONSTRUCTION_LABOR_BY_MATERIAL` (`stone → MASON`,
  `wood → CARPENTER`), the twin of the action-side map. A
  drift test pins the two maps together (below).
- The craft step chain is now: enable the construction labor
  for the build material → build the workshop → enable
  STONE_CRAFT → queue one stone craft. The construction toggle
  fires ONLY when the build itself would fire (material +
  site present) and no citizen holds the labor for the material
  the build will use (stone first, like the catalog). It is a
  second, separate toggle, on the neediest dwarf lacking the
  labor (same selection as the STONE_CRAFT toggle), goal key
  `labor:<LABOR>:<id>`, priority 4, domain `needs`. Next tick
  the build fires (the labor is now held), then STONE_CRAFT,
  then the queue.
- It enables ONLY that labor: the decision is a single
  `labor_toggle` for the construction labor, and nothing in
  this change touches `rank_candidates`, the dig gate, or rules
  1b/1c — general candidacy stays closed to category-0 dwarves.

### (c) The false "no labor gate" claim, corrected

`src/dfagent_harness/suspended_job.py`:

- The `_JOB_LABOR` comment now says ConstructBuilding is
  absent NOT because it has no gate, but because the job record
  carries no material, so the table cannot attribute the labor
  from the job alone — the guard is build_workshop's fail-fast,
  not the diagnosis here. `_labor_for`'s docstring and the
  "unknown" audit-trail string ("no labor attributable from
  this job") say the same. No ConstructBuilding row is added:
  a wrong attribution (guessing the material from the job)
  would be worse than none.

### Docs

- `docs/STRESS.md` §2.5: the relief-labor exception extends to
  the construction labor, scoped to the workshop-build step
  only; §4 bar item 2 amended the same way; new UNVERIFIED
  item for the VG-33 toggle + workshop completion.
- `docs/PLANNER.md` rules 1f/1g section: step chain and
  exception scope updated.
- `docs/ACTIONS.md` `build_workshop`: the labor precondition,
  its grounding, and the fail-fast behaviour.
- `src/dfagent_harness/catalog.py`: the build_workshop
  constraint now names the mapping (wood → carpentry, stone →
  masonry) so the model can pick the right `labor_toggle`.
- `src/dfagent_harness/planner.py`: the 1f comment matches the
  new step chain.

## Interaction between (a) and (b)

Both are needed, and neither suffices alone:

- **(a) alone** would make the relief rule dead code for a sole
  citizen lacking the construction labor: the build would fail
  fast every tick under its goal key and the chain would never
  advance past its first step. The model could still enable the
  labor by hand, but the rule itself would never do it.
- **(b) alone** would leave every direct model build (still,
  mason, depot-adjacent workshop builds) burning the 120 s
  timeout on an unworkable placement.
- Together: the rule enables the labor first, so the build it
  orders passes (a)'s check; any other caller that forgets the
  labor fails fast instead of placing a dead workshop. If the
  construction toggle itself fails, its goal key backs off and
  the build keeps failing fast — no placement loop, no timeout
  burn.

## Verification (offline, in this worktree)

Exact AGENTS.md invocation (main repo's `.venv`; the worktree
has no `.venv` of its own; tests self-insert the worktree's
`src` on `sys.path`):

```
~/workspace/df-agent-harness/.venv/bin/python -m pytest tests/ -q \
  --ignore-glob='tests/*_live.py' \
  -k "not TestBriefingsLive and not TestCatalogLive and not TestDiagnoseLive and not TestSitesLive and not TestTasksLive and not TestWikiLive"
```

- Baseline (before changes, same invocation): **3067 passed, 2
  skipped, 13 deselected, 476 subtests passed**.
- After changes: **3077 passed, 2 skipped, 13 deselected, 484
  subtests passed** (+10 tests, +8 subtests).
- `ruff check src tests scripts`: **clean** (`All checks passed!`).

### New tests (counted in the after-change total)

- `tests/test_actions.py` `TestBuild`: +3 — wood build with
  no CARPENTER holder fails fast (precondition, names
  CARPENTER + `labor_toggle`, nothing placed, `act_build.lua`
  never called); stone still build with no MASON holder fails
  fast (names MASON + stone); stone build with a MASON holder
  completes. Existing `test_build_completes` covers
  wood-with-CARPENTER.
- `tests/test_actions.py` `TestAnyCitizenHoldsLabor`: +2 (one
  with an 8-case malformed-input subtest table: non-dict
  section, non-list citizens, non-dict citizen, string labors,
  missing labors — all False).
- `tests/test_lp26_stress_relief.py` `TestCraftStep`: +4 net —
  CARPENTER toggle before a wood build on the live Logem shape
  (only the construction labor, goal key
  `labor:CARPENTER:5073`); build fires when CARPENTER is held;
  MASON toggle before a stone build; build fires when MASON is
  held; plus the two-map agreement test (stone↔BOULDER→MASON,
  wood↔WOOD→CARPENTER, both labors in the fixture
  unit_labors). The old "builds workshop from wood when no
  stone" test is replaced by the CARPENTER-toggle test — the
  old expectation is exactly the VG-33 bug.
- `tests/test_planner.py` `DecideStressReliefTests`: +1 —
  decide-level CARPENTER toggle before the wood build on the
  live shape, plus the build-fires-when-held case. The COOK
  test now expects both toggles (CARPENTER from the craft rule
  + COOK from the cook rule — one toggle per rule per tick),
  which the old single-toggle assertion would have missed.

## Pre-push self-review gate (done, findings fixed)

Read the full diff as a critic before committing; findings,
all fixed in this commit:

1. The first draft of the fail-fast error message advised
   "or build from {other} if a dwarf holds that labor" — but
   the caller cannot choose the build material (the probe loop
   takes the first accessible material in catalog order), so
   the advice was unactionable. Fixed: the message names only
   the real fix (`labor_toggle` the labor on first). The
   ACTIONS.md paragraph carried the same stale clause; fixed
   there too.
2. The review checked the "one toggle per tick" wording in
   STRESS.md §2.5 against the updated COOK test, which now
   shows two toggles in one tick (craft rule + cook rule).
   Fixed: the exception is scoped to "one toggle per tick per
   rule", which is what the code has always done.
3. Checked for duplicated blocks: the two maps
   (action-side by item_type, planner-side by material name)
   are deliberate twins, not duplication — they are keyed
   differently because their call sites see different keys,
   and the agreement test pins them together.
4. Checked error paths end the right thing: missing material
   → precondition (unchanged, fires before the labor check);
   missing labor → precondition, no placement; failed units
   read → transport (via `_read_section`); malformed units
   section → fail closed (precondition refusal), never a raise
   out of `act()`; unknown material → check skipped (old
   behaviour). The construction toggle returning None when no
   neediest dwarf qualifies is silent, never a raise out of
   `decide()`.
5. Checked untrusted-input handling: the new public function
   `_any_citizen_holds_labor` takes the Lua-derived units
   section and has a malformed-input test table; `craft_step`
   already had one (malformed summaries) and the new branch
   reads only through the existing guarded helpers
   (`_has_labor`, `_neediest_without_labor`).
6. No other findings: no stale comments or docs (the one
   remaining "no labor gate" phrasing in suspended_job.py is
   the corrected explanation, not the old claim); every new
   public function has an offline test (`_any_citizen_holds_labor`,
   the construction-labor branch of `craft_step`, both maps).

## What could NOT be verified offline

- Whether the material rule is exactly right for every
  workshop kind in 0.47.05. The wiki's Workshop page adds a
  footnote that the labor "varies from workshop to workshop,
  but is usually related to what the workshop processes or
  produces" — for the catalog's BOULDER/WOOD workshops the
  material rule is the grounded reading (Building designer,
  CERAMICS.md, the kiln page), but a per-kind exception is not
  ruled out by the sources. The live-proof bar below is the
  check, on the craftsdwarf's workshop specifically.
- Whether a dwarf who holds the labor but is berserk/insane
  counts for the game: the action-level check counts any
  holder, including an insane one. The planner gates the relief
  rule on the last dwarf not being insane, so the relief chain
  never relies on an insane holder; a direct model build could
  still place a workshop an insane holder cannot construct.
  That is a pre-existing shape (the material check has the same
  property), not a new one.
- `build_depot` has the identical shape (catalog claims the
  matching labor: masonry / carpentry / metalsmithing; the
  action never checks it) and is NOT fixed here — same fix,
  separate action, out of this track's scope. Follow-up, not
  a blocker: a depot build with no holder burns the same 120 s.
  Its metal case needs the metalsmithing set (BLACKSMITH /
  WEAPONSMITH / ARMORER / METALCRAFTER), not a single labor,
  so the check there is a set-membership test, not a map
  lookup.

## Live-proof bar (coordinator, after merge)

The VG-33 proof bar:

1. **Relief chain, wood (the live case).** On the fort, with
   stone 0 and wood on hand and no CARPENTER holder: a
   `labor_toggle` CARPENTER decision fires on Logem (goal key
   `labor:CARPENTER:<id>`), ok=1, read-back verified; the next
   tick a `build_workshop` kind craftsdwarf decision fires and
   the workshop appears in the buildings list with
   construction_stage 1+ (construction completes — stage 3 on
   the still precedent). No other `labor_toggle` on him fires
   in the same window except STONE_CRAFT once the workshop
   stands (STRESS.md §4 bar 2 as amended).
2. **Fail-fast.** A `build_workshop` decision with no dwarf
   holding the construction labor returns ok=0 with
   error_kind `precondition` naming the labor — NOT a 120 s
   timeout — and no workshop is placed (buildings count
   unchanged). Either the relief rule's toggle or a manual
   `labor_toggle` is the fix the error names.
3. **Stone side (if stone exists).** Same chain with MASON for
   a stone build, or the fail-fast naming MASON.
4. **Watch items.** No second craft queued while one is
   running; no suspend/resume flapping on the craft job; the
   construction-labor toggle fires at most once per rule per
   tick; hunger/drink must not cross their lines while the
   relief runs (rule 1e still fires at hunger 30,000).

On success, close VG-33 in the gap register with the decision
ids, the construction_stage read-back, and the fail-fast
decision id cited as proof. If (1) fails because the workshop
completes with NO carpenter holding the labor, the mapping is
wrong: revert this fix, do not patch around it.
