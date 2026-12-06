# STATE.md — workshop-construction-labors-map

Track: extend `WORKSHOP_CONSTRUCTION_LABORS` (`src/dfagent_harness/actions.py`)
from 2 mapped kinds (clothier, forge) to every remaining kind in the
brief's 18 (carpenter, mason, still, kitchen, craftsdwarf, jeweler,
magmaforge, loom, farmers, ashery, butcher, tanner, bowyer, mechanic,
leatherworks, dyer). Furnaces (glassfurnace, smelter, kiln, woodfurnace)
and quern/millstone are NOT in the brief's 18 — out of scope.
Branch: `track/workshop-construction-labors-map`, base origin/main 1ed5019.
Coordinator merges; this track does not merge or deploy.

## Rig (scratch only — live daemon 8766 / live fort S2 untouched)

- Own scratch DF tree: `/home/mikey/urist/scratch/workshop-construction-labors-map/df`
  (copy of `scratch/snapshot-affordance-layer/df`), pristine save
  `gen2-region7-00332-0-00337-04-08` (337-04-08).
- Display :102, RPC 5002, scratch daemon 8787, state dir
  `/home/mikey/urist/scratch/workshop-construction-labors-map/state`.
- Other tracks' rigs live alongside: rule-1e2-holder-first (:106/5006/8791),
  poisoned-empty-areas-cache (:107/5007/8779) — never touch.

## Method (per kind, live on scratch) — driver proof/.../verify.py

Direct placement + own poller, NOT the daemon build action: the
action's 15k-tick budget would burn the fort's food (31 units at
run start) across 16 kinds. Same placement helpers as the action
(probe_site, probe_material, act_build, probe_bldg_mat) and the
same VG-34 guard (_pending_workshop_construction) — no second
workshop is ever placed on a pending kind.

1. Census (full collect): sane holders of the candidate labor(s).
   Sane = mood not in (5,6,7); babies (mood 8) excluded from picks.
2. Phase A: candidate labor(s) OFF on every sane holder (HTTP
   /v1/actions/labor, toggle verified stuck) -> place at the
   assigned free site -> unpause and poll jobs+buildings every 4 s
   for the ConstructBuilding claim (jobs.lua worker field) and
   completion. Window 3000 ticks. Claim by a dwarf holding none
   of the candidates => VG-55 (kind stays unmapped). No claim in
   3000 ticks => gated.
3. Phase B (only if A timed out): enable ONE candidate on an idle
   sane citizen who never held it (fallback: any eligible worker,
   then an original holder) -> observe the SAME pending workshop.
   Window 6000 ticks per candidate. Claim by the enabled citizen
   => grounded to that labor. Claim by anyone else => VG-55 (late).
   No claim => next candidate, else unmapped.
4. After a claim, wait up to 6000 ticks for stage 3 (job clears,
   building remains). All toggles restored after each kind; game
   left paused. Per-kind JSONL in verify.jsonl; --resume skips
   kinds with a recorded verdict.
5. Multi-candidate kinds (craftsdwarf, farmers, jeweler,
   magmaforge) test candidates in order and stop at the first
   grounding; the map entry is the proven labor only, untested
   candidates are named in PROOF.md (honest partial, not assumed
   complete).

Kind order (single-holder kinds first, food is the constraint):
carpenter, still, kitchen, craftsdwarf, loom, farmers, butcher,
tanner, bowyer, leatherworks, jeweler, mechanic, dyer, mason,
ashery, magmaforge. Ashery pre-step: queue 4x ConstructBlocks
(job_type 81, BOULDER item) on the mason's workshop, wait for
blocks >= 4 (12k-tick bound). Magmaforge last.

Candidate labors (hypotheses only, from the live runtime-enums fixture):
carpenter CARPENTER, mason MASON, still BREWER, kitchen COOK,
craftsdwarf WOOD_CRAFT/STONE_CRAFT/BONE_CARVE/GLASSMAKER,
jeweler CUT_GEM/ENCRUST_GEM, loom WEAVER, farmers MILLER/PROCESS_PLANT,
ashery POTASH_MAKING, butcher BUTCHER, tanner TANNER, bowyer BOWYER,
mechanic MECHANIC, leatherworks LEATHER, dyer DYER,
magmaforge FORGE_WEAPON/FORGE_ARMOR/FORGE_FURNITURE/METAL_CRAFT.

Sites (free, probe_site-verified, shrub tile (98,93) excluded):
carpenter (92,96,65), still (92,97,65), kitchen (100,96,65),
craftsdwarf (90,90,65), loom (87,102,65), farmers (88,105,65),
butcher (88,106,65), tanner (93,82,65), bowyer (89,83,65),
leatherworks (87,106,65), jeweler (89,82,65), mechanic (109,88,65),
dyer (78,100,65), mason (77,100,65), ashery (110,82,65),
magmaforge (85,75,65).

## Progress

- 2026-12-06 ~02:40 PT: worktree created at 1ed5019; scratch DF tree copied.
- ~02:55 PT: rig up (DF :102 / RPC 5002 / daemon 8787, GUARD 1 OK);
  census: 32 citizens, all sane; stone 0, wood 199, drink 828, food 59.
- ~03:00 PT: 55 floor rects scanned, 40 verified FREE; sites assigned.
- ~03:05 PT: stone digs: 12 tiles z=63 -> stone 3. designate_dig flake:
  act_dig validation intermittently reports a bad tile on boxes whose
  tiles are verified WALL; direct calls always succeed, retry succeeds.
  Recorded as an open item; dig_more.py retries once on failure.
- ~03:10 PT: frontier digs: 6 more tiles dug -> stone 5; singles
  (92,93) and (94,96) designated but no Dig job in 60 s (left
  designated, miners may clear them during the kind runs); 3 more
  frontier singles (91,97), (92,97), (96,97) digging now.
  Stone budget: need mason 1 + magmaforge 1 + ashery blocks 4 = 6.
- verify.py written (direct placement + poller, tight tick windows)
  and py_compile-clean.
- ~03:20 PT: first driver run found TWO defects, both fixed live:
  (a) the daemon re-pauses the game within ~30 s, so a single
  unpause never holds — observe_build now uses the harness's own
  _wait_for_paused bursts (read-safety: state is only read while
  paused; polling jobs while unpaused risked the DF double-free
  crash). (b) the site list was assigned from adjacent free rects
  without an overlap check — still's site sat inside the new
  carpenter #43. All remaining sites re-picked from scan.json
  against live building footprints + each other (non-overlapping).
  (c) a placement failure leaked the phase-A toggles off (Aban
  BREWER) — run_kind now restores toggles before re-raising.
- ~03:38 PT: chunk 1 DONE: carpenter GROUNDED to CARPENTER
  (Bembul #13525 claimed 500 ticks after the labor was enabled on
  her, built, stage 3); kitchen GROUNDED to COOK (Kib #13524
  claimed at +3381 ticks, built); still placement_failed (site
  overlap, being re-run with the corrected site). Phase A expired
  unclaimed for both grounded kinds (3297 / 3240 ticks) — gated.
  Food 1, drink 779, citizens 48 (migrant wave arrived during
  kitchen). Stone 5: kitchen spent 1 boulder; the two designated
  singles (92,93),(94,96) were dug during the runs but yielded 0.
  Need 6 (mason 1 + magmaforge 1 + ashery blocks 4): 4 more
  frontier singles digging now.
- ~04:00 PT: chunk 2 DONE: craftsdwarf GROUNDED to WOOD_CRAFT
  (Bembul claimed +477 ticks, built; placement used stone yet
  WOOD_CRAFT gated it — the construction labor is the workshop's
  own, not the material's); loom GROUNDED to WEAVER (Kib +505,
  built); farmers VG-55 (Iden Mersethdeler #685, no MILLER or
  PROCESS_PLANT, built) — unmapped. Runtime restart mid-chunk
  killed the driver during craftsdwarf toggles-off; recovered by
  restoring the 3 leaked toggles and resuming (no building had
  been placed). Zuntir #544 went insane (mood 5); his WOOD_CRAFT
  restore was refused — not a leak, insane dwarves hold no labors.
- Gather designated on the gather box [181,159,65,191,169,65]
  (485 shrubs, 18 herbalists): food 1 -> 27-37, fort is eating
  gathered plants during the runs. Citizens 48 (migrant wave).
- ~04:15 PT: chunk 3 DONE: butcher VG-55 (Tekkud #12518, no
  BUTCHER, built) — unmapped; bowyer GROUNDED to BOWYER (Kib
  claimed +501 after re-enable, built); tanner placement_failed
  (sapling at 110,88 grew into the site); farmers re-run at
  (109,65,65) after a sapling blocked (94,82). Stone 2 (every
  placement spends 1 boulder — probe picks BOULDER first).
  Digging a 36-tile z=63 block (x99-103, y93-100) for ~9-10
  boulders before the last chunks; remaining sites being
  re-probed for saplings in the same run.
- ~05:00 PT: chunk 4 DONE: tanner GROUNDED to TANNER (Kib +1390,
  built), leatherworks GROUNDED to LEATHER (Kib +419, built),
  jeweler GROUNDED to CUT_GEM (Kib +437, built; ENCRUST_GEM
  untested), mechanic GROUNDED to MECHANIC (Kib +329) — but the
  phase-B wait was interrupted by an outpost-liaison meeting
  textviewer freezing the game (tick 218082-218101, unpause guard
  refused); resolved programmatically via
  dialogs.resolve_topicmeeting + dismiss_current; build finished
  stage 3 at tick 226060. Citizens 47 (one death, cause not
  established). Stone 8.
- ~06:00 PT: final chunk DONE: mason GROUNDED to MASON (Bembul
  +418, built); ashery VG-55 (Lor #8586, LYE_MAKING but no
  POTASH_MAKING, built) — blocks pre-step worked (4x
  ConstructBlocks job_type 81 on the mason's workshop, 4 blocks
  in 4221 ticks); dyer placement_failed (mat NONE — see below);
  magmaforge unmapped (placed with diorite, job cancelled "Needs
  diorite item" — no magma on this fort).
- Dyer wood test: deconstructed the stone-placed mat-NONE dyer
  #55, placed a wood dyer #59 (mat 420:202) — also mat NONE.
  Dyer is unbuildable on this fort; #59 deconstructed. Verdict
  unmapped with the cause recorded.
- Magmaforge: mat 0:173 confirmed DIORITE, so the cancellation
  is the missing magma, not the material. Ungroundable here.
- Map extended (10 new entries) + 14 new tests + 11 existing
  tests updated for the map consequences (5 test_actions,
  5 test_affordances, 1 test_assembler token total 1569->1712).
- Gates: offline suite 6986 passed / 0 failed (exact AGENTS.md
  invocation); ruff check clean (format drift pre-existing on
  base); catalog pins full 43570/43600, live 37615/37700 (no
  breach). Live fail-fast re-verified on the restarted scratch
  daemon (worktree code, pid 2715299): jeweler and mechanic
  refuse fast naming CUT_GEM / MECHANIC, nothing placed.
- Final tally (16 kinds): grounded 10 (carpenter, kitchen,
  craftsdwarf, loom, bowyer, tanner, leatherworks, jeweler,
  mason, mechanic); VG-55 unmapped 4 (still, farmers, butcher,
  ashery); unmapped with cause 2 (dyer, magmaforge).
- Per-kind results: `proof/workshop-construction-labors-map/PROOF.md`
  and `verify.jsonl`. Self-review: `SELF-REVIEW.md`.
- DONE — branch ready to push; do NOT merge or deploy.
- 2026-12-06 ~07:30 PT: coordinator gate FIX (commit de5453f,
  test-only): the test-merge gate failed 33 VG-34 / rule-1e2 tests
  — fixtures stale under holder-first (42f3889) + the WOOD_CRAFT
  mapping. Fixture citizens now hold WOOD_CRAFT; the
  suspends-without-labor tests use a genuinely unmapped still
  (VG-55); the mason-holder test is re-aimed at a mason workshop;
  the idle test needs an idle WOOD_CRAFT holder. No src/ change.
  Gate simulation (/tmp/wclm-gate, main a27598c + branch):
  affected files 547 passed / 1 failed — the one failure is
  test_mapped_plus_unmapped_keeps_old_behaviour, which exists
  only on main and needs the same still swap, verified in the
  gate tree (lp13 142 passed after the swap) but not committable
  on this branch; the coordinator applies it on main / at merge
  time (exact patch in the fix handoff). With the swap, the full
  suite is green: 7040 passed, 2 skipped, 13 deselected, 1521
  subtests passed, 0 failed. Ruff clean. No live state touched.
