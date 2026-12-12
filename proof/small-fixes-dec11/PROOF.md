# small-fixes-dec11 — PROOF

Base: main `0615410`. Branch `track/small-fixes-dec11`, worktree
`~/workspace/df-agent-harness-worktrees/small-fixes-dec11`.
VM only; no DF/daemon/scratch started (no scratch stack to tear
down); no merge/push. Offline track: live checks owed are named
below, not claimed.

## 1. docs/HAL_DECIDER_WORKER.md

Applied only the HAL_DECIDER_WORKER hunk of
`~/workspace/urist-pull-2026-12-11/main-dirty.patch` (the
actions/act_job/tests hunks were the garment fix, already merged
`8c3dec8` — not re-applied). Its wording kept: this brief owns
the worker contract, the canonical "S2 decider — canonical
state" block in HANDOVER.md owns producer state. Updated for
2026-12-11 reality: STATUS header (trial over, historical
design), live decider `llm` qwen4-35b-a3b primary /
deepseek-v4-flash fallback on the VM (merged `08c2a02`), stack
on Mikey's machine stopped+disabled, no current HAL producer
anywhere; present-tense producer/cadence/rollback claims
relabelled historical; rollback marked executed 2026-12-11.
The historical host in the fetch/post examples is labelled not
a current endpoint.

## 2. Dead job_type names (fixture audit)

Audited all job_type name strings in `src/` + `scripts/`
(Lua/Python) against
`tests/fixtures/runtime-enums-0.47.05-r8.json` (live-enumerated
2026-12-04, 240 job types). Dead names found and fixed at root:

- `lua/jobs.lua` MAKE_MATERIAL_TYPES: `MakeShirt`/`MakeTrousers`
  -> `MakeArmor`/`MakePants`. Derived cancel names for garment
  jobs now carry the material qualifier ("make unknown material
  armor"/"pants" — INFERRED from the MakeCrafts-verified path,
  same status as MakeShoes; not live-verified).
- `industries.py` FUEL_JOB_TYPES: removed `MakeClayJug/Bricks/
  Statue`, `MakeLargeClayPot`, `MakeClayCrafts`, `GlazeJug/
  Statue/LargePot/Craft` — kiln jobs are CustomReactions
  (MAKE_CLAY_JUG, GLAZE_JUG, ...; docs/CERAMICS.md), so these
  never matched. Kiln fuel need remains uncounted (pre-existing
  gap, now commented; counting it needs the reaction name).
- `survival.py` EAT_SUSPENDABLE_JOBS: removed `HaulStone/Wood/
  Item/Food/Furniture/Body` — no Haul* job types exist; hauling
  reads as StoreItemInStockpile (already listed). No behaviour
  change: dead entries never matched a held job.
- `dwarves.py` JOB_VERBS: removed the same six Haul* keys
  (unmapped tokens still render via CamelCase split).
- `perf.py` synthetic _JOB_TYPES: `StoreItem` ->
  `StoreItemInStockpile`, `HaulStone` removed, `BrewDrink` ->
  `CustomReaction` (fixture rule: mocks match reality).
- Not dead-name defects, left alone: `MakeBed`/`BrewDrink` in
  catalog.py prose explicitly saying no such job_type exists;
  `MakeMerry` in a stress_relief comment (activity need, not a
  job_type claim); test fixtures using "BrewDrink" as an
  arbitrary tally string (out of this track's scope).

New `tests/test_job_type_names.py` (5 tests): any Python
string collection / Lua `Name = true` table in src+scripts with
>=2 live job_type members must have only live PascalCase
members; `df.job_type.Name` refs must be live; MAKE_MATERIAL_
TYPES exact set; JOB_SPECS job_type_name live + index matches
fixture; _itemdef_order_types keys/values live. A name not in
the live enum now fails offline.

## 3. Bare manager orders, other Make* types

Offline audit of every live Make* type; evidence level per type:

| Type | Evidence | Guard |
|---|---|---|
| MakeArmor/Pants/Gloves/Helm/Shoes, MakeWeapon | LIVE-PROVEN render-from-itemdefs (2026-12-08 / 12-04 aborts) | already guarded |
| MakeShield | STRUCTURAL-STRONG: 2 raw subtypes ITEM_SHIELD_SHIELD/BUCKLER (docs/LEATHERWORKING.md); job must carry subtype to name product, same shape as MakeWeapon | **extended** (SHIELD) |
| MakeAmmo, MakeTrapComponent, MakeToy, MakeTool | STRUCTURAL-UNVERIFIED: product item types (AMMO/TRAPCOMP/TOY/TOOL) are subtype-defined itemdef classes; no live bare-order render observed | **extended**, fail-closed |
| MakeCrafts | LIVE bare-queued without abort (garment proof); game-chosen subtype | not extended |
| MakeBarrel/Bucket/Cage/Chain/Flask/Goblet/AnimalTrap/Backpack/Quiver/PipeSection/Window/BallistaArrowHead | UNVERIFIED-FIXED: fixed product item type, no subtype choice to name | not extended |
| MakeCharcoal/Ash/Cheese/Lye/PotashFromAsh/PotashFromLye/RawGlass | UNVERIFIED-FIXED substance (charcoal/ash live bare-pair proved, garment proof) | not extended |
| MakeFigurine/Amulet/Scepter/Crown/Ring/Earring/Bracelet/Gem/Totem | UNVERIFIED-FIXED: job type itself is the craft subtype (docs/BONE_CARVING.md) | not extended |

Extension is in `actions._ITEMDEF_ORDER_TYPES_EXTRA` (evidence
levels commented there). A bare order of an extended type is
refused precondition; a named order (item_type + item_subtype)
still works and act_order.lua range-checks the subtype against
the world's raws (`getSubtypeCount`), so a wrong assumption
surfaces as a clean Lua error, not an abort.

Known gap, not hidden: `repair_itemdef_jobs` scans only
garments + MakeWeapon, so a PRE-EXISTING bare
MakeShield/MakeAmmo/MakeTrapComponent/MakeToy/MakeTool order or
job in a loaded save is not healed/gated. Extending the repair
scan needs the live evidence below first (which shapes actually
abort, and whether bare orders of these types exist in saves).

### Exact live check for coordinator (scratch, not live fort)

For each of MakeShield, MakeAmmo, MakeTrapComponent, MakeToy,
MakeTool: on a scratch fort with a manager appointed, create a
BARE manager order bypassing the Python guard (act_order.lua
directly, item_type/item_subtype unset), unpause, and observe
>=2 min: (a) does DF abort on render/dispatch, (b) does a job
dispatch and with what item_type/item_subtype, (c) what name
does the order/job render. Then a NAMED order via
manager_order_create (item_type + a subtype index resolved live
from raws) and confirm dispatch + product. Record per type;
drop any type from the guard that proves fixed-name/bare-safe,
and extend repair_itemdef_jobs for any type that aborts.
Also verify derived garment cancel names: queue make_shirt /
make_trousers with mat -1, cancel, compare announcement text
against "make unknown material armor/pants".

## Tests

- tests/test_job_type_names.py + tests/test_garment_job_crash.py
  (incl. new bare/named tests for the 5 extended types):
  23 passed, 26 subtests.
- tests/test_lp13_survival.py + tests/test_industries.py:
  206 passed, 194 subtests.
- tests/test_perf.py + tests/test_actions.py: 332 passed,
  104 subtests. tests/test_diary_feed.py: 243 passed.
- Ruff clean on all touched Python files.
- Full offline suite NOT run (focused only, per track brief);
  coordinator gate owes the exact AGENTS invocation.

### Ready-to-run sequence (live-proofs-prep, 2026-12-12, main 37abcae)

Status: merged 97d8096 (branch 5153bfd); HANDOVER 2026-12-11
"MakeShield/Ammo/TrapComponent/Toy/Tool bare-order guards,
live check owed on scratch". Owed exactly: per-type bare
render/dispatch behaviour + named-order dispatch/product +
garment cancel names; then guard/repair-scan adjustment per
evidence. This is the one sequence that may crash DF by
design — scratch only, one type per fresh save copy.

Common stack (all four live-proofs-prep items; run ONE at a time —
the scratch slot is serial). From the MAIN checkout (scratch DF
tree is gitignored there), free display/ports substituted
consistently if :98/5001/8770 are busy; never :99/5000/8766:

```sh
cd ~/workspace/df-agent-harness
STATE=~/.config/df-agent-harness-scratch-small-fixes-$(date +%Y%m%d%H%M%S)
DFDIR=$PWD/scratch/m2-embark/df
Xvfb :98 -screen 0 1024x768x24 >/tmp/xvfb98-small-fixes.log 2>&1 &
.venv/bin/python scripts/reload_fort.py <save-with-manager> --exact \
    --df-dir "$DFDIR" --df-port 5001 --display :98
(cd "$DFDIR" && ./dfhack-run lua \
  'print("PROBE-OK df="..dfhack.getDFVersion().." dfhack="..dfhack.getDFHackVersion())')
# expect PROBE-OK df=v0.47.05 linux64 dfhack=0.47.05-r8, fort paused
.venv/bin/python scripts/scratch_daemon.py --state-dir "$STATE" \
    --df-dir "$DFDIR" --http-port 8770 --df-port 5001 --display :98 init
env -u DFH_AGENT_TOKEN .venv/bin/python scripts/scratch_daemon.py \
    --state-dir "$STATE" --df-dir "$DFDIR" \
    --http-port 8770 --df-port 5001 --display :98 start
until curl -s http://127.0.0.1:8770/v1/health | grep -q '"ready": true'; do sleep 2; done
.venv/bin/python scripts/teardown_scratch.py record --track small-fixes \
    --df-dir "$DFDIR" --state-dir "$STATE" --display :98 \
    --http-port 8770 --df-port 5001 \
    --daemon-pid "$(cat "$STATE/daemon.pid")" \
    --df-pid <df-pid> --xvfb-pid <xvfb-pid> --out "$STATE/stack.json"
TOKEN=$(cat "$STATE/token")
snap() { curl -s -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8770/v1/snapshot; }
```

Teardown (always, pass or fail): `scratch_daemon.py ... stop`,
then `teardown_scratch.py teardown --stack "$STATE/stack.json"`;
record PIDs gone + ports/display free in this file with the
before/after numbers and decision/job ids. A run that cannot
meet a precondition stops and records that — it does not
manufacture state on the live fort.

For EACH of MakeShield, MakeAmmo, MakeTrapComponent,
MakeToy, MakeTool (fresh save copy each):
1. Baseline paused: record orders/jobs; resolve a valid
   subtype index live from raws for the named leg (never
   guess; ipairs off-by-one lesson).
2. BARE leg: create the order bypassing the Python guard
   (act_order.lua directly via dfhack-run, item_type/
   item_subtype unset), unpause, observe >=2 min. Record:
   (a) abort? (signal + log tail), (b) job dispatched with
   what item_type/item_subtype, (c) rendered order/job name.
3. NAMED leg (fresh copy if 2 aborted): manager_order_create
   via daemon with item_type + resolved subtype; assert
   dispatch + product item appears.
4. Verdict per type: aborts -> stays guarded AND extend
   repair_itemdef_jobs scan to it (pre-existing bare orders
   in saves are currently unhealed — known gap above);
   bare-safe/fixed-name -> drop from
   _ITEMDEF_ORDER_TYPES_EXTRA with evidence cited here.
5. Garment cancel names: queue make_shirt/make_trousers
   mat -1, cancel, compare announcement vs "make unknown
   material armor/pants".
6. Record per-type table here; do not close on fewer than
   all five types.

Precondition save: a fort with manager appointed and workshops able to dispatch shield/ammo/trapcomp/toy/tool jobs (forge/craftsdwarf as applicable); SAVE AND RESTORE the scratch save between types — a bare order may abort DF.
