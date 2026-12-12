# garment-job-crash-fix — PROOF

Branch `track/garment-job-crash-fix` off main `493a162`. Mikey's
uncommitted patch (`urist-pull-2026-12-11/main-dirty.patch`, against
`cef1f40`) applied cleanly with `git apply` — no conflicts vs
`493a162`. The patch's `docs/HAL_DECIDER_WORKER.md` wording hunk was
SPLIT OUT (reverted in this worktree): it is unrelated to the crash
and should land as its own commit; the original patch file retains
it verbatim.

No scratch stack was started (coordinator owns live serially). Live
proof is the coordinator's, on a scratch copy of pulled save
341-04-05: load paused, start daemon (repair scan journals
`itemdef_jobs_repaired` with the garment job ids), unpause, survive
well past the ~8 s abort window, queue a fresh garment job and
watch it complete. NOT done here — offline gate only.

## Root cause (from the patch, live 2026-12-08)

Garment jobs queued without `job.item_type`/`job.item_subtype`
(left at -1) make DF read `raws.itemdefs.<type>[-1]` rendering the
job name and abort ~8 s after unpause (40+ SIGABRTs, 56-crash
loop). Mikey's patch: garment `JOB_SPECS` gain `product_item`
(make_shoes SHOES/shoe, make_shirt ARMOR/shirt, make_trousers
PANTS/trousers, make_gloves GLOVES/glove, make_helm HELM/helm),
`queue_job` sends `product_item_type`/`product_subtype`,
`act_job.lua` resolves the subtype NAME via
`dfhack.items.getSubtypeDef` and sets the pair; unknown name =
precondition error before any job is created.

## Critic review of the patch — defects found and fixed at root

1. **Save already poisoned**: the patch stops new bare jobs but a
   save carrying one still aborts on unpause. → Remediation below.
2. **Direct `queue_job make_weapon`** was still queueable: a bare
   MakeWeapon job is the identical -1 shape (weapons itemdefs).
   Catalog steering is not a guard. → `cook`/`smelt_ore`/
   `make_weapon` specs gain `manager_order_only`; `queue_job`
   refuses all three with a precondition naming the manager-order
   route (cook/smelt direct also silently produce nothing,
   live-disproved). Planner already rewrites its cook trend
   decision to a PrepareMeal order; daemon tasks already route
   all three through `manager_order_create`.
3. **Generic `manager_order_create`** accepted bare garment orders
   (MakeArmor etc. with item_subtype -1) — only MakeWeapon was
   refused, and even that accepted a negative/typed-wrong subtype
   or a missing item_type. → Every itemdef-rendered order type
   (derived from JOB_SPECS `product_item` + MakeWeapon, via new
   `job_type_name` on garment specs) must name the correct
   item_type + a 0-based int subtype; half-named pairs refused
   for any order. `act_order.lua` additionally validates the
   subtype against `getSubtypeCount` in this world's raws.
4. **`act_job.lua` trusted its caller**: any other caller could
   queue a bare garment/weapon job. → Lua refuses itemdef job
   types (MakeArmor/Helm/Pants/Gloves/Shoes/Weapon, by
   `df.job_type` lookup) without a product pair, before creating
   anything.
5. **`act_job.lua` job_items validated inside the per-copy loop**:
   count > 1 with a bad spec queued earlier copies, then errored.
   → Validated once, before the first job is created.

## Remediation design (existing poisoned saves)

`actions.repair_itemdef_jobs(client)` → `repair_itemdef_jobs.lua`,
products derived from `JOB_SPECS` (single source; subtype names
resolved in the loaded world's raws, never cached indices):

- Garment job/order with an invalid pair (wrong item_type,
  subtype < 0 or >= subtype count): pair rewritten from the spec.
  Exact, not a guess — the job type names the garment. A valid
  pair (e.g. a q-menu job for another garment) is never rewritten.
- Bare MakeWeapon ORDER: removed (act_order erase+delete pattern).
  Which weapon it meant is unknowable; losing the order is safe.
- Bare MakeWeapon JOB, or garment subtype name absent from raws:
  UNREPAIRABLE, left untouched (`removeJob` leaves a zombie
  listing, VG-21; suspending does not stop the name render) and
  reported. Caller keeps the game paused.
- Malformed helper JSON raises `_Fail` in the Python wrapper —
  "could not verify" is treated exactly like unrepairable.

Daemon wiring (`Daemon._repair_itemdef_jobs`, never raises):
`start()` pends and runs the scan after client connect, BEFORE
poller/planner threads exist. While pending, `_planner_tick`
(after fort-loaded, before collect/dialogs/actions) and
`_unpause_at_tick_end` re-scan before anything can unpause.
Unrepairable/failure journals `itemdef_jobs_unrepairable` /
`itemdef_repair_failed`, pauses the loop in memory only (never
persisted — a restart re-scans), and blocks the unpause. A 0-job/
0-order scan (title screen) stays pending without pausing the
loop. `_on_fort_change` re-pends. Repairs journal
`itemdef_jobs_repaired` with kind/id/job_type per entry.
`self.lock` is an RLock, so the tick-end gate (already holding
it) re-entering via the scan is safe.

## Other plain Make* specs — same -1 shape?

Audited every non-reaction JOB_SPECS entry and every job-creation
Lua (`df.job:new` only in act_job.lua and act_link_lever.lua):

- cook 115 / smelt_ore 90: name renders from material/meal, not
  itemdefs; bare shapes live-observed vacuous, not aborting. Now
  refused direct anyway (above).
- make_weapon 97: SAME shape — fixed (direct refused, order
  guarded, existing job unrepairable-gated, order removed).
- make_slab 212 / engrave_slab 213 / make_craft 83 / weave 116 /
  pull_lever 149 / construct_quern 203 / construct_millstone 204 /
  construct_mechanisms 141 / make_charcoal 186 / make_ash 187:
  fixed-product or game-chosen-subtype jobs, live-proved queued
  bare-pair without abort; name does not index itemdefs by
  job.item_subtype.
- LinkBuildingToTrigger (act_link_lever.lua): fixed name, live
  route; job_item subtype -1 is an ingredient wildcard, not the
  job's product pair.
- Reaction jobs (211): product in the reaction; pair stays -1 by
  design, live-proved.

Remaining -1 risks (named, not hidden):

- Manager orders for OTHER plain Make* types not in JOB_SPECS
  (MakeShield, MakeAmmo, MakeTrapComponent, MakeToy, ...) can
  still be created bare via the generic action. Whether each
  renders from itemdefs is unverified offline; the known class
  (garments + weapon) is closed. Coordinator live check: bare
  MakeShield order on scratch, watch dispatch/render.
- A daemon started mid-map-load could scan a partial jobs list
  and clear pending before the poisoned job loads. Normal
  supervisor order (DF loaded paused, then daemon) avoids it.
- Reloading a poisoned save to the SAME fort identity while the
  daemon runs does not re-pend (fort-change does). Creation
  guards prevent new poison; manual reloads of pre-fix saves
  should restart the daemon.
- jobs.lua `MAKE_MATERIAL_TYPES` lists MakeShirt/MakeTrousers —
  dead names (live df.job_type names are MakeArmor/MakePants per
  the runtime-enums fixture); derived cancel names for garment
  jobs may mismatch. Pre-existing, out of this track's scope,
  flagged for coordinator.

## Tests

- New `tests/test_garment_job_crash.py` (17 tests): direct-queue
  refusals, bare/wrong/half-named/negative garment+weapon orders
  (malformed-input table), named garment order accepted, repair
  params/malformed-report fail-closed, Lua source guards, daemon
  gate (clean clears, empty stays pending, unrepairable blocks
  unpause + pauses loop, failure fails closed, repair-then-
  unpause, fort-change re-pends).
- `test_cook_carries_no_job_items` → `test_cook_is_refused_as_direct_job`.
- Mikey's 4 garment tests from the patch kept as-is.
- Focused: test_garment_job_crash + test_actions = 337 passed,
  125 subtests.
- Full offline suite (exact AGENTS invocation,
  DFH_WIKI_DIR=/nonexistent): 7820 passed, 2 skipped,
  13 deselected, 1796 subtests passed (356.92s).
- Ruff clean on touched Python files.
