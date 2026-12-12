# Pumps / reservoirs (R2-12 breadth) — proof

Branch `track/r2-12-pumps` off main `b751a32`. VM only;
main fort Zokunthob (:99/5000/8766) never touched — still
listening after teardown. Scratch stack Xvfb :98 / RPC
5001 / HTTP 8770, state
`~/.config/df-agent-harness-scratch-pumps-20261212`,
stack.json recorded there (daemon 20530, DF 19875, Xvfb
19846). **Live PASS: planner built a reservoir-fill screw
pump, manual operation moved water intake 7/7 -> reservoir
7/7, 6 negatives refused named.**

## Audit (main b751a32)

- Well route live-proven and merged; pumps/reservoirs were
  the open breadth. Unmerged `track/r2-12-wells` (4d1bf8d)
  pure logic never wired, and its pump geometry was off by
  one tile (discharge tile where the output tile sits) —
  not imported; geometry re-grounded in wiki Screw pump +
  DFHack buildings.lua ScrewPump inputs (BLOCKS + TRAPCOMP
  screw filter + PIPE_SECTION).
- No build_pump/operate_pump action, no pump planner rule,
  no pump site derivation, no pipe/corkscrew production
  spec or loose counts. Lever/floodgate reservoir filling
  already exists as actions (link_lever/pull_lever live).

## What landed

- `pumps.py` (pure): ledger + one-step reservoir-fill
  route. Needed = no pump, no well, citizens > 0; urgent
  mirrors wells (wounded / drink warn). Order:
  urgent-no-site held log -> unknown counts held ->
  block (mason) / pipe section / corkscrew (carpenter)
  queue_job, building the workshop first -> build_pump.
  In-flight components wait. Operating the pump is never
  automatic (operate_pump is a model decision — an
  auto-starting pump is how forts flood).
- `actions.build_pump(pos=input tile, direction=flow)`:
  re-verifies site (`probe_pump_site.lua`: input/output
  floor dry, intake >=2/7 water not magma, above-source
  open or floor grate/bars, discharge not wall) and
  accessible BLOCKS / PIPE_SECTION / TRAPCOMP-corkscrew
  (`probe_material.lua` subtype-filtered by def name),
  places via `act_pump.lua` constructBuilding ScrewPump
  with block material filter + From* direction, waits
  construction, re-reads. Pumping never claimed.
- `actions.operate_pump`: sets `pump_manually`, flag
  read-back verified; water movement proven by depth
  re-reads only.
- `probe_pump_site.lua` scan mode + daemon derivation:
  bounded radius-20 scan while no Well/ScrewPump ->
  `sites["pump_sites"]`. Scan is reservoir-fill only
  (discharge over an open pit), so the automatic route
  can fill a cistern but never flood a floor.
- Job specs `make_pipe_section` (195) and
  `make_corkscrew` (142, product TRAPCOMP/"corkscrew")
  + materials, postcondition, suspended-job tables.
  Repair scan no longer rewrites bare MakeTrapComponent
  jobs into corkscrews (unknown product stays on the
  remove/report path).
- stocks.lua loose `pipe_units`/`corkscrew_units`
  (subtype resolved by def name); planner summary unknown
  discipline; rule 4a4 + urgent safety net; snapshot
  Water pump line (urgent + known counts only).
- Catalog: build_pump + operate_pump; prose trimmed
  (manager/workshop/depot) first. Live catalog 46,896
  (cap 47,000), full omitted []. No cap move.
- `reservoir_state`: fill fraction + well-usable (>=3/7)
  only; no days-of-supply (drawdown unmeasured).

## Live proof — run 2026-12-12

Fort: clean base 125-04-01 copied to
`pumps-clean-20261212` in the scratch DF tree (tick
101323, 7 citizens, drink 38, 4 wounded — urgent).
Setup (DFHack/designate_dig, scratch only): channels at
(94,109)/(97,109)/(94,111)/(97,111)/(94,114) z175 by the
miner; intake water 7/7 at (94,109,174), shallow 1/7 at
(94,111,174), magma 7/7 at (94,114,174), water 7/7 under
floor at (94,115,174); 6 granite boulders + granite grate
spawned (no stone on clean base); GrateFloor #8 placed
over the intake (blocks the well shaft, pump pulls
through). Everything after setup went through the harness
(planner decisions, action API, advance-clock).

### Evidence

- Enums live: ScrewPump 33, MakePipeSection 195,
  MakeTrapComponent 142, OperatePump 196, PIPE_SECTION
  76, TRAPCOMP 67, screw_pump_direction FromNorth 0 /
  FromEast 1 / FromSouth 2 / FromWest 3; corkscrew
  subtype def name "corkscrew" (adjective "enormous",
  id ITEM_TRAPCOMP_ENORMOUSCORKSCREW, index 1 this
  world). PROBE-OK df=v0.47.05 dfhack=0.47.05-r8.
- Baseline snapshot: Water pump line "block 0 pipe 0
  corkscrew 0" beside the well line; well route held
  named every tick (`well:site:held` — no well site:
  grate over the only deep water), pump route was the
  water route.
- Planner chain (journal decisions): 3/14 build mason
  workshop #10 for the pump; 19 queue construct_blocks
  job 111 at mason #10 (blocks 0 -> 4); 25 queue
  make_pipe_section job 117 at carpenter #7; 35 queue
  make_corkscrew job 134 at carpenter #7; 43 build_pump:
  ScrewPump #16 built at input [95,109,175] pumping east
  (intake 7/7 below [94,109,174], discharge
  [97,109,175]). Decisions 19/25 read "failed" on
  postcondition (job completed before the after-state
  collect, matching 0 -> 0) while the jobs landed and
  components rose — planner recovered next tick; known
  promptly-collected-state shape, not fixed here.
- Geometry read-back: ScrewPump #16 footprint
  x 95-96, y 109, z 175, stage 1, direction FromWest,
  pump_manually false; GrateFloor #8 stage 1 over the
  intake. Contained items exactly 3: PIPE_SECTION wood,
  TRAPCOMP subtype 1 (corkscrew) wood, BLOCKS granite.
- Water move: OPERATE_PUMP labor was off for every
  citizen; labor_toggle enabled it on unit 5411,
  operate_pump #16 manual=true (flag read back), 3x
  advance-clock 20 s (tick 152830 -> 158840):
  OperatePump job 146 at input (95,109,175), operator
  standing on the input tile, intake 7/7 -> 0/7,
  reservoir pit (97,109,174) 0/7 -> 7/7 (full,
  well-usable), discharge/input tiles dry.
  operate_pump manual=false verified.

### Negatives (each refused named, nothing placed)

1. Shallow intake 1/7 (input 95,111,175): "intake is
   only 1/7 deep (pump needs >=2/7)".
2. Magma intake 7/7 (95,114,175): "magma intake —
   magma-safe components are not verified by this route".
3. Floored above source (95,115,175): "a FLOOR is above
   the fluid source — a pump cannot pull through it".
4. Bad direction "up": refused naming legal directions.
5. Good site, no block: "no accessible BLOCKS — make one
   first: construct_blocks at the mason".
6. Spiked ball only (TRAPCOMP subtype 2 spawned, pipe +
   block in stock, valid site 95,112,175): "no accessible
   TRAPCOMP (corkscrew) — enormous corkscrew subtype
   only". A shrub above that source also refused named
   before gathering.

### Gate

- Focused: test_pumps + wells/catalog/materials/
  suspended/postcondition/garment/planner/assembler/
  decision_llm green (see commit; catalog live 46,889 <
  47,000, omitted []).
- Full offline suite (exact AGENTS.md invocation):
  8445 passed, 2 skipped, 8 failed — all 8
  test_install_supervisor Step2 (known worktree artifact:
  live-save pointer vs no third_party tree in worktree;
  same 8 as wells/burial live proofs). Coordinator
  merged-tree run is authoritative.
- Ruff clean on touched Python.
- Teardown: daemon 20530 stopped, DF 19875 SIGKILLed,
  Xvfb 19846 SIGTERM/exited; teardown rc 0, check rc 0,
  ports 5001/8770 free, display :98 gone; main
  5000/8766/:99 still up. Stack file:
  `~/.config/df-agent-harness-scratch-pumps-20261212/stack.json`.

## Still UNVERIFIED / open

- Powered operation (windmill/water wheel/gear/axle
  network, 10 power accounting) — manual operation only.
- Pump stack (multi-z lift), magma pumping (refused),
  salt/stagnant cleaning, flow rate (wiki gives none).
- Reservoir floodgate-fill end-to-end (lever actions
  exist and are live-proven separately; not re-proven
  as a reservoir here), well built over the filled
  reservoir, GiveWater from it.
- GiveWater / well active-dry read-back (wells track).
