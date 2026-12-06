# PROOF.md — workshop-construction-labors-map

Track: extend `WORKSHOP_CONSTRUCTION_LABORS` (`src/dfagent_harness/actions.py`)
from 2 mapped kinds (clothier, forge) to the brief's 18, grounding each
mapping LIVE on scratch. Rig: scratch DF :102 / RPC 5002 / daemon 8787,
pristine save `gen2-region7-00332-0-00337-04-08` (337-04-08), 32 citizens
at baseline (48 after a migrant wave, 47 at the end — one death, see
Notes). Driver: `verify.py` (direct placement with the build action's
own helpers + `_wait_for_paused` bursts; phase A 3000 ticks, phase B
6000 ticks per candidate, build wait 6000 ticks). Raw log:
`verify.jsonl` in this directory (one JSON object per event).

Method per kind: phase A turns the candidate labor(s) OFF on every
sane holder, places the workshop, and polls the ConstructBuilding
job claim (jobs.lua `worker` field) and completion. A claim by a
dwarf holding none of the candidates is VG-55 (the kind stays
unmapped). No claim in 3000 ticks means gated; phase B enables ONE
candidate on an idle sane citizen and observes the same pending
workshop — a claim by the enabled citizen grounds the kind to that
labor. All toggles restored after each kind; game left paused.

## Grounded (10) — added to the map

| kind | labor | building | claim (job, worker, tick) | phase A | built |
|---|---|---|---|---|---|
| carpenter | CARPENTER | #43 | job 13369, Bembul Ustuthvush #13525, tick 137253 (+500 after enable) | expired unclaimed 3297 ticks | stage 3, 2096 ticks |
| kitchen | COOK | #44 | job 13394, Kib Rakustzim #13524, tick 145470 (+3381) | expired unclaimed 3240 ticks | stage 3, 6251 ticks |
| craftsdwarf | WOOD_CRAFT | #46 | job 13475, Bembul #13525, tick 161329 (+477) | expired unclaimed 3255 ticks | stage 3, 4455 ticks |
| loom | WEAVER | #47 | job 13540, Kib #13524, tick 169075 (+505) | expired unclaimed 3263 ticks | stage 3, 2754 ticks |
| bowyer | BOWYER | #50 | job 13743, Kib #13524, tick 180987 (+501) | expired unclaimed 3095 ticks | stage 3, 2771 ticks |
| tanner | TANNER | #51 | job 13926, Kib #13524, tick 195284 (+1390) | expired unclaimed 3299 ticks | stage 3, 5546 ticks |
| leatherworks | LEATHER | #52 | job 13975, Kib #13524, tick 203041 (+419) | expired unclaimed 3182 ticks | stage 3, 4836 ticks |
| jeweler | CUT_GEM | #53 | job 14123, Kib #13524, tick 210906 (+437) | expired unclaimed 3011 ticks | stage 3, 3228 ticks |
| mason | MASON | #56 | job 14566, Bembul #13525, tick 229755 (+418) | expired unclaimed 3277 ticks | stage 3, 6227 ticks |
| mechanic | MECHANIC | #54 | job 14215, Kib #13524, tick 217371 (+329) | expired unclaimed 3345 ticks | stage 3, 8689 ticks incl. meeting freeze |

Notes on the grounded kinds:

- carpenter: phase A turned CARPENTRY off on the sole holder Kib
  #13524; no claim in 3297 ticks. Phase B enabled CARPENTRY on
  idle Bembul #13525 (never held it); she claimed it in 500 ticks.
- kitchen: phase A turned COOK off on Aban #12520; no claim in 3240
  ticks. Phase B enabled COOK on idle Kib #13524; he claimed it in
  3381 ticks (he was busy first — the long offset is the idle wait,
  same shape as the clothier precedent).
- craftsdwarf: phase A turned all four craft labors off on all 9
  holders; no claim in 3255 ticks. Phase B tried WOOD_CRAFT first
  (placement material was stone, yet WOOD_CRAFT gated it — the
  construction labor is the workshop's own, not the material's).
  Bembul claimed in 477 ticks. STONE_CRAFT, BONE_CARVE and
  GLASSMAKER were not tested (first grounding stops the kind);
  the map entry is WOOD_CRAFT only.
- loom: phase A turned WEAVER off on Bembul #13525; no claim in
  3263 ticks. Phase B enabled WEAVER on idle Kib #13524; claimed
  in 505 ticks.
- bowyer: phase A turned BOWYER off on Kib #13524; no claim in 3095
  ticks. Phase B re-enabled BOWYER on Kib (idle; the original
  holder — the pick logic sees him as not-holding while the labor
  is off, so he was picked as idle-fresh); claimed in 501 ticks.
  Same shape as the clothier precedent (sole holder re-enabled).
- tanner: phase A turned TANNER off on Bembul #13525; no claim in
  3299 ticks. Phase B enabled TANNER on idle Kib #13524; claimed
  in 1390 ticks.
- leatherworks: phase A turned LEATHER off on Bembul #13525; no
  claim in 3182 ticks. Phase B enabled LEATHER on idle Kib
  #13524; claimed in 419 ticks.
- jeweler: no CUT_GEM or ENCRUST_GEM holder exists on the fort
  (phase A off-plan empty); no claim in 3011 ticks. Phase B
  enabled CUT_GEM on idle Kib #13524; claimed in 437 ticks.
  ENCRUST_GEM untested; the map entry is CUT_GEM only.
- mason: phase A turned MASON off on Degel #684; no claim.
  Phase B enabled MASON on idle Bembul #13525; claimed in 418
  ticks, built stage 3.
- mechanic: no MECHANIC holder exists on the fort (phase A
  off-plan empty); no claim in 3345 ticks. Phase B enabled
  MECHANIC on idle Kib #13524; claimed in 329 ticks. The
  phase-B wait was interrupted by an outpost-liaison meeting
  textviewer that froze the game (tick 218082-218101): the
  unpause guard refused (Space fallback disabled), the wait
  raised, and the kind recorded an error. The meeting was
  resolved programmatically (dialogs.resolve_topicmeeting jumped
  the dipscript to the farewell step, then dismiss_current
  cleared the farewell textviewer); the build then completed
  stage 3 at tick 226060 in a follow-up observe_build (8689
  ticks from claim to done, most of it the freeze). The original
  claim evidence stands; Kib's MECHANIC was turned off after.

## VG-55 (4) — deliberately unmapped, a labor-less dwarf built it

| kind | building | claim (job, worker, tick) | claimer's labors (candidate absent) | built |
|---|---|---|---|---|
| still | #45 | job 13447, Cog Esast #5075, tick 155350 (+500, phase A) | ANIMALCARE, BONE_CARVE, BUILD_CONSTRUCTION, BUILD_ROAD, CLEAN, FEED_WATER_CIVILIANS, HANDLE_VEHICLES, HAUL_*, HERBALIST, PULL_LEVER, RECOVER_WOUNDED, REMOVE_CONSTRUCTION — no BREWER | stage 3, 2747 ticks |
| farmers | #48 | job 13634, Iden Mersethdeler #685, tick 171824 (+500, phase A) | ANIMALCARE, BUILD_CONSTRUCTION, BUILD_ROAD, CLEAN, CUTWOOD, FEED_WATER_CIVILIANS, GELD, HANDLE_VEHICLES, HAUL_*, PULL_LEVER, RECOVER_WOUNDED, REMOVE_CONSTRUCTION — no MILLER, no PROCESS_PLANT | stage 3, 3266 ticks |
| butcher | #49 | job 13709, Tekkud Udilust #12518, tick 175590 (+500, phase A) | ANIMALTRAIN, BUILD_CONSTRUCTION, BUILD_ROAD, CLEAN, FEED_WATER_CIVILIANS, HANDLE_VEHICLES, HAUL_*, MINE, PULL_LEVER, RECOVER_WOUNDED, REMOVE_CONSTRUCTION, TRAPPER, WOOD_CRAFT — no BUTCHER | stage 3, 2301 ticks |
| ashery | #57 | job 14828, Lor Tunmuzish #8586, tick 240848 (+311, phase A) | BUILD_CONSTRUCTION, BUILD_ROAD, CLEAN, FEED_WATER_CIVILIANS, GELD, HANDLE_VEHICLES, HAUL_*, LYE_MAKING, PULL_LEVER, RECOVER_WOUNDED, REMOVE_CONSTRUCTION, SHEARER, SPINNER — no POTASH_MAKING | stage 3, 2596 ticks |

Notes: still phase A had both BREWER holders off (Aban #12520 and
migrant Ustuth #9322). Farmers phase A had MILLER off on Catten
#8709 (the only MILLER holder; no PROCESS_PLANT holder exists).
Ashery pre-step: 4x ConstructBlocks (job_type 81, BOULDER item)
queued on the mason's workshop #56, 4 blocks made in 4221 ticks,
then the ashery placed with blocks. The ashery claimer holds
LYE_MAKING (related, not POTASH_MAKING).

## Ungroundable on this fort (2) — unmapped, with the cause

- dyer: the dyer never takes a material on this fort (pre-existing
  Dec-04 issue, catalog comment). Stone placement #55 at (96,68,65)
  read mat NONE via probe_bldg_mat; wood placement #59 (mat
  420:202) at the same site also read mat NONE. Both buildings
  deconstructed. The ConstructBuilding job can never be worked, so
  DYER is untestable here; no labor claim was ever observed.
  Verdict: unmapped (not VG-55 — it was never claimed).
- magmaforge: placed with diorite (mat 0:173, confirmed DIORITE
  via df.global.world.raws.inorganics[173].id), job sat unclaimed
  3237 ticks in phase A (zero forge-labor holders on the fort).
  When FORGE_WEAPON holder Bembul #13525 attempted it, the game
  cancelled it: "Bembul Ustuthvush, expedition leader cancels
  Construct Building: Needs diorite item." / "The dwarves were
  unable to complete the Magma Forge." No magma on this fort
  (slice magma 0 at z=63-65), so a magma forge cannot complete
  here; the forge-labor hypothesis is untested. All four forge
  candidates returned cancelled (building gone). Verdict: unmapped.

## Live fail-fast re-verification (after the map change)

Scratch daemon restarted with the worktree code (pid 2715299) and
the new map verified live via the daemon build action:
- jeweler at a free site: ok=False, error_kind=precondition,
  "no citizen holds CUT_GEM — a jeweler workshop's construction
  job can only be claimed by a dwarf with one of those labors;
  enable CUT_GEM on a dwarf first (labor_toggle) and retry".
- mechanic at the same site: ok=False, error_kind=precondition,
  "no citizen holds MECHANIC — ...". Nothing placed in either
  case. (No CUT_GEM or MECHANIC holder exists on the fort.)

## Notes and open items

- Stone: the fort started at stone 0. Dug ~68 z=63 tiles for
  boulders (yield ~1 per 3-4 tiles, variable 0-2 per 4). Every
  workshop placement spends 1 boulder (probe_material picks
  BOULDER first). Final stone 14, blocks 11, wood 198.
- designate_dig flake (open): act_dig validation intermittently
  reports a bad tile on boxes whose tiles are verified WALL
  (3 occurrences in dig_stone.py runs; direct calls always
  succeed, retry succeeds). dig_more.py retries once on failure.
  No impact on the grounding runs (no digs were needed there).
- Saplings grow into free sites: the farmers site (94,82), the
  tanner site (109,88), the leatherworks site (110,82) and the
  mechanic site (89,70) each grew a sapling after the scan and
  failed probe_site at placement time; all were re-picked from
  scan.json and probe-verified free before use. The toggle-leak
  fix (restore phase-A toggles before re-raising on a placement
  failure) was added after the still failure leaked BREWER off.
- Food: the fort ran out of prepared food (59 -> 1) during the
  digs; gathering was designated on the gather box
  [181,159,65,191,169,65] (485 shrubs, 18 herbalists) and food
  recovered to 27-130. One citizen died during the runs
  (48 -> 47, cause not established — the dead dwarf was not a
  unique holder for any remaining kind). Zuntir #544 went insane
  (mood 5); his WOOD_CRAFT restore was refused by the labor
  toggle (insane dwarves hold no labors) — not a leak.
- The daemon re-pauses the game within ~30 s, so a single unpause
  never holds; the driver uses the harness's own
  _wait_for_paused bursts (read-safety: state is only read while
  paused). The first driver run read jobs/buildings while
  unpaused and stalled; fixed before any kind completed.
- A runtime restart killed the driver mid-chunk during the
  craftsdwarf toggles-off; recovered by restoring the 3 leaked
  toggles and resuming (no building had been placed).
- Multi-candidate kinds stop at the first grounding; the map
  entry is the proven labor only. Untested: STONE_CRAFT /
  BONE_CARVE / GLASSMAKER for craftsdwarf, ENCRUST_GEM for
  jeweler, FORGE_ARMOR / FORGE_FURNITURE / METAL_CRAFT for
  magmaforge (untestable here — see above). The forge kind keeps
  its 4-tuple (grounded by the earlier forge-anvil track).
- Final fort state (2026-12-06 ~06:49 PT): paused, tick 247261,
  47 citizens, food 34, drink 594, stone 14, wood 198, blocks 11.
  All 14 new workshops built to stage 3 (#43-54, #56-57).
