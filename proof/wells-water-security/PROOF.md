# Wells / water security (R2-12) — proof

Branch `track/wells-water-security` off main `f7f2dcc`.
VM only; no DF/daemon/scratch started for this track, nothing
to tear down. Live proof is OWED (steps below); per AGENTS.md
uniform bar this item stays OPEN until the scratch run lands.

## Audit (main f7f2dcc)

- No `build_well` action, no well planner rule, no well site
  derivation. `Well` buildings only read back for flood
  legitimate-water rects (daemon.py) and a recipes precondition.
- Unmerged `track/r2-12-wells` (4d1bf8d) carries a 1315-line
  pure-logic wells/pumps/reservoirs module + tests, never wired
  to an action/planner. Not imported (scope: one wired well
  route; pumps/reservoirs remain open breadth).
- Components existed partially: `make_bucket` (carpenter),
  `construct_mechanisms` (mechanic), blocks counted in
  stocks.lua; NO `construct_blocks` job spec (materials.py
  named it in ashery prose only), NO chain production spec,
  no loose chain/bucket/mechanism counts.
- Wiki (export, Well): 1 block + 1 bucket (lye/milk-free) +
  1 chain or rope + 1 mechanism; open space/downward slope
  with adjacent floor; clear column to water >=3/7 somewhere
  below; wounded drink only water, brought in a bucket.
  Rope not promised (chain only, UNVERIFIED item type).

## What landed

- `wells.py` (pure): ledger + one-step route. Urgent =
  drink <= max(20, citizens) or wounded > 0; proactive only
  with a verified site. Order: urgent-no-site held log ->
  unknown-counts held -> block/bucket/mechanism queue_job
  (building the workshop first when a verified site exists)
  -> chain manager order -> build_well. In-flight
  queued/ordered components wait (no duplicates).
- `actions.build_well`: re-verifies site
  (`probe_well_site.lua`: shape, adjacent floor, clear
  column, water >=3/7, magma refusal) and accessible
  BLOCKS/BUCKET/CHAIN/TRAPPARTS (`probe_material.lua`),
  places via `act_well.lua` constructBuilding with the
  block's material filter, waits construction, re-reads.
  Active/dry never claimed.
- `probe_well_site.lua` scan mode + daemon derivation:
  bounded radius-20 scan around the anchor while no Well
  exists -> `sites["well_sites"]` (placement floor sites
  cannot express a hole over water).
- Job specs `construct_blocks` (81, BOULDER job_item) and
  `make_chain` (121, manager-order only) + materials,
  postcondition, suspended-job tables in step.
- stocks.lua loose `chain_units`/`bucket_units` (empty
  only)/`mechanism_units`; planner summary unknown
  discipline (no by_type fallback).
- Planner rule 4a3 + urgent-only safety net (held logs stay
  rule-tick only); attention `no_well` + briefing; snapshot
  Water line (urgent + known counts only).
- Catalog: `build_well` added; prose tightened first
  (set_item_forbidden/lock/unlock). Measured: full compact
  43258 (cap 44300), live 37303 (pin 38400), omitted [].
  No cap move. Assembler token pin 1712 -> 1872 after
  tightening (2005 -> 1872), comment in test.

## UNVERIFIED mechanics (live bar below)

1. constructBuilding type Well + block material filter;
   ConstructBuilding job demands exactly the 4 components
   and completes; labor gate (mason/carpenter/metal by
   block material, wiki).
2. probe_well_site shape names EMPTY/RAMP_TOP, obstruction
   set (stairs/hatch/grate/bars), scan cost + reachability.
3. ConstructBlocks direct shape; MakeChain manager-order
   dispatch at forge (metal bar + fuel); job-type ids
   81/121 re-probed live (fixture-derived).
4. stocks.lua loose counts incl. bucket emptiness;
   bucket emptiness NOT checked in build_well itself.
5. Active/dry read-back (none exists; route claims only
   "built over verified water"); dwarf actually drinking /
   GiveWater from the well.

## Tests

- `tests/test_wells.py`: 21 passed (pins, trigger,
  component order, in-flight dedup, workshop/raw holds,
  malformed table, action fakes, postcondition, summary
  discipline).
- Focused: wells+catalog+decision_llm+burial 193 passed;
  planner+actions 825 passed; postcondition+escalation
  230 passed; assembler+attention+briefings+suspended+
  wells+catalog+decision_llm 670 passed (1 live-class
  failure TestBriefingsLive 503, excluded offline; 1
  catalog live error, same class).
- Ruff clean on src/ + touched tests.
- Full offline suite NOT run (focused + ruff per task).

## Live scratch steps (owed)

1. Scratch stack per AGENTS.md (record stack.json, free
   display/ports); fort with water below an open tile
   (channel over a pool/reservoir if needed), drink low.
2. Re-probe enums: df.job_type ConstructBlocks/MakeChain,
   df.building_type.Well; dump a q-menu well job's inputs
   if constructBuilding shape differs.
3. Observe: stocks chain/bucket/mechanism counts vs items;
   daemon well_sites contains the channel tile; planner
   emits component steps in order, then build_well.
4. Build: Well in buildings, construction completes,
   components consumed; then drink=0 / wounded dwarf:
   Drink/GiveWater job uses the well (bucket travel).
5. Negative: site over <3/7, floored column, magma below,
   missing chain — each refused named, nothing placed.
6. Teardown via teardown_scratch.py; record PIDs/ports
   free here before merge.

### Ready-to-run sequence (live-proofs-prep, 2026-12-12, main 37abcae)

Status: merged d487df7 (branch d8da4c6); gap R2-12 OPEN
(refresh 2026-12-12: "stays OPEN until scratch run;
pumps/reservoirs still open breadth"). Unmerged
track/r2-12-wells 4d1bf8d is pure-logic pumps/reservoirs,
never wired — this proof covers the WELL route only;
pumps/reservoirs need their own wiring track + proof, they
are not proved by a well. Owed exactly: UNVERIFIED 1-5 above.

Common stack (all four live-proofs-prep items; run ONE at a time —
the scratch slot is serial). From the MAIN checkout (scratch DF
tree is gitignored there), free display/ports substituted
consistently if :98/5001/8770 are busy; never :99/5000/8766:

```sh
cd ~/workspace/df-agent-harness
STATE=~/.config/df-agent-harness-scratch-wells-$(date +%Y%m%d%H%M%S)
DFDIR=$PWD/scratch/m2-embark/df
Xvfb :98 -screen 0 1024x768x24 >/tmp/xvfb98-wells.log 2>&1 &
.venv/bin/python scripts/reload_fort.py <save-with-water-below> --exact \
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
.venv/bin/python scripts/teardown_scratch.py record --track wells \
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

1. Baseline: snap Water line/attention no_well (urgent),
   stocks chain/bucket/mechanism/blocks vs raw items,
   sites.well_sites contains the channel tile. No well_sites
   entry over known water = derivation bug, stop and record.
2. Enum probe: ConstructBlocks=81, MakeChain=121,
   building Well=18. Mismatch = fix pins first.
3. Resume loop; assert component steps in order
   (block/bucket/mechanism queue_job, chain manager order
   MakeChain dispatch at forge consuming bar+fuel), each
   count rising, no duplicates while in flight, then
   build_well: Well in buildings, ConstructBuilding job
   demands exactly the 4 components (dump job_items),
   completes, components consumed.
4. Use bar: drink=0 or wounded dwarf — Drink/GiveWater job
   uses the well (bucket travel observed in jobs/reports).
   "Built" alone does not close R2-12's well half.
5. Negatives (each refused named, nothing placed): site
   over <3/7, floored column, magma below, missing chain,
   lye/milk bucket only.
6. Record numbers/ids; R2-12 stays OPEN for
   pumps/reservoirs regardless — note that in the register.

Precondition save: a fort with water >=3/7 below an open/channel tile, drink low or wounded>0, mason/carpenter/mechanic or sites for them, stone+wood+metal bar+fuel+manager for the chain.

## Live proof — run 2026-12-12 (track/wells-live-proof, main 8ca47ef)

**PASS for the well route; R2-12 stays OPEN for
pumps/reservoirs breadth regardless.** Scratch stack Xvfb
:98 / RPC 5001 / HTTP 8770, state
`~/.config/df-agent-harness-scratch-wells-20261212-r2`,
stack.json recorded there (daemon 9049, DF 4868, Xvfb
2223). Main fort never touched (it was down after a VM
replacement mid-run; coordinator recovery, not this track).
Fort: clean base 125-04-01 copied to `wells-clean-20261212`
in the scratch DF tree. Setup (DFHack, scratch only):
4 tiles channelled by the miner via designate_dig
(99,109 / 101,109 / 99,111 / 101,111 at z175 -> RAMP_TOP
over RAMP z174), pit water set 7/7, 2/7, magma 7/7, 7/7;
6 granite boulders, iron anvil, 3 iron bars, 3 charcoal
spawned (no stone/metal on the clean base). Everything
after setup went through the harness (planner decisions,
action API, advance-clock).

### Evidence

- Enums live: ConstructBlocks 81, MakeChain 121,
  MakeBucket 128, ConstructMechanisms 141,
  ConstructBuilding 68, Well 18, BLOCKS 2 / BUCKET 18 /
  CHAIN 10 / TRAPPARTS 66, Drink 17, GiveWater 178.
  PROBE-OK df=v0.47.05 dfhack=0.47.05-r8.
- Baseline tick 101323: P2 `no_well` (4 wounded),
  components block 0 / bucket 3 / mechanism 0 / chain 3 —
  loose counts match raw IN_PLAY items exactly.
- Site probe: RAMP_TOP channel tile (99,109,175) free,
  water 7/7 z174, adjacent floor (98,109,175); scan
  radius 20 returns both water pits sorted by distance;
  natural murky-pool RAMP_TOP (74,167,179) also verifies.
- Planner chain (journal decisions): 9 build mason
  workshop #10 for the well; 10 queue construct_blocks
  job 100 (blocks_units 0 -> 4, 1 boulder consumed);
  13 build mechanic workshop #12; 17 queue
  construct_mechanisms job 116 (wood mechanism, loose
  mechanism 0 -> 1); 22 build_well: Well #17 built at
  (99,109,175) over water 7/7 z174. Bucket/chain were
  embark stock (3 each).
- Job dump (second well #20 at 101,111,175, job 151
  ConstructBuilding): exactly 4 job_items — TRAPPARTS,
  CHAIN, BUCKET, BLOCKS with mat 0:172 (granite, the
  block filter binds the block). Completed stage 1;
  contained_items = the 4 components (well #17: TRAPPARTS
  1475, CHAIN 663, BUCKET 659, BLOCKS 1450).
- MakeChain dispatch: bare manager order completed
  vacuously "Make unknown material Chain (1)" t157403,
  no chain, bars untouched (the SmeltOre trap). Iron-named
  order (mat 0:0) dispatched at forge #21, worker 5545,
  "Forge iron Chain (1) has been completed" t169203,
  iron chain item 1788, 1 iron bar + 1 charcoal consumed,
  chain_units 1 -> 2.
- Drink use: alcohol forbidden, citizen 5410 burrowed to
  the well, thirst forced; Drink job 190 at (99,108,175)
  with BUILDING_WELL_TAG ref, thirst 10129 -> 30, well
  bucket holds water. GiveWater to a wounded dwarf NOT
  attempted.
- Final snapshot tick 179683: no `no_well` attention, no
  Water line, section_errors [].

### Negatives (each refused named, nothing placed)

1. Shallow 2/7 pit: refused; message now names the
   shallow water (was only "column blocked WALL").
2. Floored column (93,105,176): "no adjacent floor tile;
   column blocked at z=175 (FLOOR...)".
3. Magma below: "magma below at z=174 (depth 7/7)".
4. Missing chain (only loose chain forbidden): pre-fix
   probe_material read accessible=2 and build_well PLACED
   an unbuildable well; post-fix accessible=0, refused
   "no accessible CHAIN", stocks chain_units 0.
5. Lye bucket only: pre-fix probe read accessible=1 while
   bucket_units read 0; post-fix accessible=0, refused
   "no accessible BUCKET".

### Root causes fixed (each with tests)

1. probe_material.lua counted forbidden items and
   non-empty buckets as accessible. Now excludes forbid;
   BUCKET counts only empty (contained-items read).
2. stocks.lua well counts (blocks/chain/bucket/mechanism)
   excluded in_job but not forbidden; now both, agreeing
   with probe_material.
3. Bare MakeChain manager orders complete vacuously.
   manager_order_create refuses unnamed MakeChain;
   wells route names the most numerous inorganic bar
   metal from by_material (ore_token) and holds named
   when no metal bar exists.
4. probe_well_site shallow-water refusal hid the cause
   behind the blocking tile under the water; the refusal
   now appends "water below is only N/7".

### Gate

- Focused: test_wells 26 passed; wells+garment-crash+
  burial 69 passed. Ruff clean on touched Python.
- Full offline suite (exact AGENTS.md invocation): 8354
  passed, 2 skipped, 8 failed — all 8
  test_install_supervisor Step2 exit-7 (known worktree
  artifact: live-save pointer vs no third_party tree in
  worktree; same 8 as burial-live-proof). Coordinator
  merged-tree run is authoritative.
- Teardown: daemon 9049 stopped, DF 4868 SIGKILLed,
  Xvfb 2223 SIGTERM/exited; teardown rc 0, check rc 0,
  ports 5001/8770 free, display :98 gone. Stack file:
  `~/.config/df-agent-harness-scratch-wells-20261212-r2/stack.json`.

R2-12 well half closable on this evidence; pumps/
reservoirs remain open breadth. Register flip is the
coordinator's.
