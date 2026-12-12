# Corpse-burial route (G1 + VG-37) — proof

Track `track/corpse-burial-route`, base main `abc0f6f`. VM only.
**No DF/daemon/scratch was started for this track** (per task
instruction); nothing to tear down. Live proof is OWED — the
exact bar is below. Nothing here claims live verification.

## Audit (what existed)

- Slab route complete for risen ghosts: `slab.py`
  `next_slab_step` (build mason → make slab → engrave → place
  memorial), planner rule 4a, ghost/dead snapshot lines,
  ghost attention + briefing. It needs a named ghost and no
  body — it is the cure, not prevention.
- Coffin/burial: **nothing**. Only the `Coffin` furniture
  name in `FURNITURE_ITEMS`/`postcondition`, a `corpses`
  stockpile category, and valuation rows. No coffin job
  spec, no burial rule, no tomb/burial assignment action, no
  corpse/coffin counts in stocks, no burial read-back on
  buildings, no attention/snapshot surfacing. Gap register
  G1/VG-37 confirmed as filed.
- Mechanics (wiki export Coffin/Ghost/Hauling + repo docs):
  coffin (stone) / casket (wood) built as furniture, burial
  enabled for citizens auto-assigns from the burial queue,
  HAUL_BODY labor hauls the corpse in; unburied/
  unmemorialized citizens may rise as ghosts within
  3 months; burial dismisses ghosts. In 0.47.05 burial is
  the tomb room designated from the placed coffin (q-menu),
  **not** the 50.x tomb zone — `create_zone` correctly has
  no tomb kind and did not gain one.
- Fixture pins (runtime-enums, live-derived 2026-12-04):
  ConstructCoffin 73, PlaceItemInTomb 36, Coffin building 3,
  COFFIN item 21, CORPSE item 23, HAUL_BODY labor present.

## Implemented (root route, one step per tick)

- `burial.py` (pure, malformed-safe): need =
  `min(dead citizens, loose corpses)` — never dead_count
  alone, because a buried unit stays in `units.dead`
  forever and the route would order coffins without bound;
  animal corpses cannot inflate need past dead citizens.
  Supply = loose + built + queued + ordered coffins caps
  production. Steps in order: enable built coffin
  (`set_coffin_burial`) → HAUL_BODY labor toggle (sane,
  non-child candidate) → place loose coffin at a verified
  1x1 bed site (named held log when no site) →
  `manager_order_create ConstructCoffin` for the shortfall
  (cap 10/order; named held logs for no-manager and
  no-stone-or-wood) → quiet while the game hauls.
- Planner rule **4a2** (after slab 4a, before beds) +
  safety-net inclusion, so the route fires on model ticks
  too (decide() alone starves under decider llm).
- `make_coffin` JOB_SPEC, manager-order-only like cook
  (bare plain jobs vanish — slab live lesson); materials
  stone-or-wood alternatives; postcondition/suspended-job
  drift tables updated.
- `set_coffin_burial` action + `act_coffin.lua`: writes
  `burial_mode.allow_citizens/allow_pets` + `is_room`,
  guarded field probes, named precondition failure when
  fields are absent (nothing written), helper read-back,
  then buildings-section re-read requiring
  `burial_citizens` to match. Catalog, decision_llm domain
  row, and postcondition check included.
- Lua collect: `stocks.lua` `coffin_units` (loose,
  not in_building/in_job — bed rule) and `corpse_units`
  (loose, not in_building/in_container); `buildings.lua`
  Coffin `burial_citizens`/`burial_pets`/`occupant_id`
  read-back (absent field emits nothing, never a guess).
- Surfacing: snapshot burial line + one `unburied_dead`
  attention item (priority 2) + briefing. Token cost,
  measured at 16 dead/16 corpses: snapshot line 118 chars
  ≈ **30 tokens**, attention text 234 chars ≈ **58
  tokens**; both counts-only and absent when nothing
  awaits burial.

## UNVERIFIED (live bar below clears each)

1. Bare `ConstructCoffin` manager order dispatch: which
   workshop (mason/stone vs carpenter/wood), job_items
   shape the game attaches, completion producing a COFFIN
   item. Fixture job_type 73 itself re-probed live.
2. 47.x tomb fields `burial_mode.allow_citizens/allow_pets`
   + `is_room` (df-structures shape, not a live probe) and
   whether enabling alone queues assignment + PlaceItemInTomb.
3. `corpse_units` falling on burial (in_container flag on a
   coffin-contained corpse) and `coffin_units` loose count.
4. `occupant_id` (`unit_id`) read-back semantics.

## Exact live scratch proof steps (coordinator)

Scratch stack per AGENTS.md (record stack.json, free
display/ports, teardown + verify after). Use a save with
corpses present and ≥1 living citizen who can work, or
kill/spawn per existing scratch practice; record baseline
first. Do NOT use the live fort.

1. Baseline read (snapshot + raw sections): record
   `units.dead` count/names, `units.ghosts` count,
   `stocks.corpse_units`, `stocks.coffin_units`, built
   Coffin buildings (+ `burial_citizens`), stone/wood,
   manager appointed. Assert corpses present
   (`corpse_units ≥ 1`, dead ≥ 1) and the snapshot shows
   the Burial line + `unburied_dead` attention item.
2. Probe enums live: `df.job_type.ConstructCoffin`,
   `df.job_type.PlaceItemInTomb`, `df.item_type.COFFIN`,
   `df.item_type.CORPSE` — must read 73/36/21/23; if not,
   fix pins before proceeding (slab lesson).
3. Run planner ticks (rule or model+ safety net). Assert
   journal shows `burial:order` →
   `manager_order_create ConstructCoffin xN` (N = shortfall,
   ≤10), order visible in `jobs.manager_orders` with
   `job_type_name=ConstructCoffin`; then a dispatched
   ConstructCoffin job (dump its job_items/workshop/labor),
   then `coffin_units` rises by N and stone or wood falls
   by N. No duplicate order while supply covers need.
4. Assert `burial:labor` toggles HAUL_BODY onto a sane
   living citizen if nobody held it (skip-check if held).
5. Assert `burial:place` places the coffin
   (`build_furniture Coffin` at a verified site; Coffin
   building appears, `coffin_units` falls by 1).
6. Assert `burial:enable:<id>` runs `set_coffin_burial`
   ok and buildings re-read shows `burial_citizens=true`.
   If it fails named on absent fields: dump the coffin
   building struct live (`:lua` print of its fields),
   fix `act_coffin.lua`/`buildings.lua` field names,
   re-run from step 6 — do not weaken the verification.
7. Unpause and wait bounded ticks. Assert a PlaceItemInTomb
   (or burial haul) job appears/completes, then on live
   re-read: **`corpse_units` falls** by the buried count,
   coffin `occupant_id`/contained_items shows the corpse,
   and the Burial line need falls accordingly.
8. Ghost bar: `units.ghosts` count does **not rise** from
   the buried dead over the following in-game month
   (advance ≥ 1 month; ghosts rise within 3 months, so
   1 month is necessary-not-sufficient — record the window
   honestly; full bar is 3 months or a pre-risen ghost
   dismissed by burial with the "put to rest" report).
   Also check no new SawDeadBody emotion for the buried
   dwarf in citizen thoughts/emotions read.
9. Idempotence: further ticks emit no burial decision once
   need = 0 (buried dead still in `units.dead`).
10. Gate: offline suite (AGENTS.md invocation) green,
    ruff clean, teardown verified (PIDs gone, ports free)
    stated here with numbers.

## Offline verification (this track)

- `tests/test_burial.py`: 20 tests (pins, need/supply
  accounting, every step, malformed-input table, planner
  decide + safety-net wiring on the observe fixture,
  postcondition pass/unverifiable).
- Focused: burial+slab+attention+assembler+catalog+
  materials+postcondition — 720 passed before drift-table
  fixes, then postcondition+burial 236 passed;
  planner+burial+attention+assembler 879 passed.
  (Full offline suite not run — coordinator gate at merge.)
- Ruff clean on all touched Python files.

## Scratch / teardown

No scratch stack was started for this track. Nothing to
tear down.

### Ready-to-run sequence (live-proofs-prep, 2026-12-12, main 37abcae)

Status: merged 99d331c (branch bc3db2d); HANDOVER 2026-12-11
"live scratch proof owed for burial"; gap G1/VG-37 OPEN.
Nothing since has landed the proof. Owed exactly: UNVERIFIED
1-4 above (ConstructCoffin dispatch+completion, tomb fields +
assignment/haul, corpse/coffin loose counts falling/rising,
occupant_id), ghost bar, idempotence.

Common stack (all four live-proofs-prep items; run ONE at a time —
the scratch slot is serial). From the MAIN checkout (scratch DF
tree is gitignored there), free display/ports substituted
consistently if :98/5001/8770 are busy; never :99/5000/8766:

```sh
cd ~/workspace/df-agent-harness
STATE=~/.config/df-agent-harness-scratch-burial-$(date +%Y%m%d%H%M%S)
DFDIR=$PWD/scratch/m2-embark/df
Xvfb :98 -screen 0 1024x768x24 >/tmp/xvfb98-burial.log 2>&1 &
.venv/bin/python scripts/reload_fort.py <save-with-corpses> --exact \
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
.venv/bin/python scripts/teardown_scratch.py record --track burial \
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

1. Baseline: `snap` shows Burial line + `unburied_dead`
   attention; record dead/ghosts/corpse_units/coffin_units/
   built Coffins+burial_citizens/stone/wood/manager. Assert
   corpse_units>=1 and dead>=1 or stop (wrong save).
2. Enum probe via dfhack-run lua: ConstructCoffin=73,
   PlaceItemInTomb=36, COFFIN=21, CORPSE=23. Mismatch = fix
   pins first, do not proceed.
3. Resume loop (POST /v1/control/daemon/resume with $TOKEN;
   re-pause via /v1/control/daemon/pause) or drive planner ticks; assert journal
   sequence burial:order -> manager_order_create
   ConstructCoffin xN (N=shortfall<=10), order in
   jobs.manager_orders, dispatched job dumped
   (job_items/workshop/labor), coffin_units +N, stone/wood -N,
   no duplicate order while supply covers need.
4. burial:labor toggles HAUL_BODY if unheld; burial:place
   builds Coffin (coffin_units -1); burial:enable:<id>
   set_coffin_burial ok + buildings re-read
   burial_citizens=true. Named field-absent failure: dump
   coffin struct live, fix act_coffin.lua/buildings.lua,
   re-run from here — never weaken the re-read.
5. Unpause bounded: PlaceItemInTomb/haul job completes;
   corpse_units falls by buried count, occupant_id/
   contained_items shows corpse, Burial need falls.
6. Ghost bar: ghosts do not rise from buried dead over
   >=1 in-game month (record window; full bar 3 months or
   pre-risen ghost dismissed with "put to rest"); no new
   SawDeadBody emotion for the buried dwarf.
7. Idempotence: need=0 ticks emit no burial decision.
8. Record all numbers/ids here; flip G1/VG-37 only on 3+5
   (+6 window stated honestly).

Precondition save: a save with corpse_units>=1, dead>=1, >=1 sane living citizen, stone or wood, manager appointed (region5-dead-* saves are candidates — verify counts first, do not assume).

## Live proof — run 2026-12-12 (track/burial-live-proof, main 786625b)

**PASS, full bar including the 3-month ghost window.** Scratch
stack Xvfb :98 / RPC 5001 / HTTP 8770, state
`~/.config/df-agent-harness-scratch-burial-20261211`, stack.json
recorded there. Main stack never touched. Fort: clean base
125-04-01 copied to `burial-clean-20261211` in the scratch DF
tree (region5-dead-* are dat-only asides, not loadable; latest
region5 backup has 0 living citizens). One citizen (Fisherdwarf
5413) killed via blood_count=0 at tick 101912; game produced
corpse item 1378. Baseline before death: no Burial line, no
attention (negative). After: Burial line + P2 `unburied_dead`
(1 dead / 1 loose corpse / 0 coffins), section_errors [].
Enums live: ConstructCoffin 73, PlaceItemInTomb 36, COFFIN 21,
CORPSE 23.

### Root causes found live and fixed (each with tests)

1. **stocks.lua crashed on any corpse**: `it.flags.in_container`
   does not exist in 0.47.05 (live flag dump). Corpse loose
   count now `dfhack.items.getContainer(it) == nil`.
2. **ConstructCoffin manager orders complete vacuously** (the
   SmeltOre trap): bare order (decision 23) dispatched,
   completed "Construct unknown material Coffin" t117382, NO
   coffin item; material-named order (oak 420:197) completed
   "Construct oaken Casket" t126757, also no item. Production
   is now direct queue_job: `make_coffin` (mason, BOULDER,
   MASONRY) / `make_casket` (carpenter, WOOD, CARPENTRY);
   burial step picks by workshop+material with named held
   logs; manager_order_create refuses ConstructCoffin.
   Suspended-job labor for ConstructCoffin resolves by
   workshop at job pos (MASON/CARPENTER).
3. **Tomb fields invented**: enable failed named (decision 71);
   live dump: `burial_mode = {allow_burial, no_pets,
   no_citizens}`, no building `unit_id`. act_coffin/
   buildings.lua fixed; occupant = contained CORPSE item's
   unit_id.
4. **is_room=true blocks the burial queue**: enabled + is_room,
   no assignment ~7000 ticks; is_room=false (DFHack burial.lua
   shape), owner_id=5413 assigned and corpse hauled in within
   one advance. act_coffin now clears is_room.
5. **Insane sole citizen**: burial queued caskets on a VG-15
   1d2 fort (full-suite catch); step now abstains when every
   listed citizen is insane.

### Chain evidence (decisions in scratch journal.db)

- Manager appointed by planner; burial held named before that.
- Decision 56: `make 1 wooden casket(s)` queue_job make_casket
  carpenter #7, job 115; completed worker 5410; casket item
  1476 (almond 420:158) loose — coffin_units 0 -> 1.
- Decision 61: place build_furniture Coffin #13 at
  [92,99,175]; loose 1 -> 0, built 1.
- Decision 81: set_coffin_burial ok (allow_burial=true,
  no_citizens=false, no_pets=true, is_room cleared).
- Haul: owner_id 5413; contained_items COFFIN 1476 use 2 +
  CORPSE 1378 use 0 unit_id 5413 (occupant_id read-back);
  corpse in_building=true at coffin tile; corpse_units 1 -> 0,
  need 0, Burial line + attention gone. HAUL_BODY was held by
  all citizens by default (labor step correctly skipped).
- Ghost bar FULL: death tick 101912, observed to tick 203630
  (125-06-28+) = >3 months post-death, ghosts 0 throughout.
  (allow_burial reads false after burial — game clears it.)
- Idempotence: last burial decision 81; 57 later decisions,
  none burial. Dead count stays 1 (buried unit persists).

### Gate

- Focused: burial+materials+postcondition+catalog 338 passed;
  planner+suspended+attention+assembler 1005 passed (3
  suspended drift failures fixed, then 172 passed with burial);
  vg15+burial 51 passed. Ruff clean on touched Python.
- Full offline suite (exact AGENTS.md invocation): 8347
  passed, 9 failed — 8x test_install_supervisor Step2
  (worktree artifact: live-save pointer vs no third_party
  tree in worktree; same known failure as g2 proof) + 1x vg15
  insane-sole-citizen, fixed above and re-run green (51
  passed). Coordinator merged-tree run is authoritative.
- Teardown: daemon 44542 stopped, DF 42231 SIGKILLed, Xvfb
  41825 SIGTERM/exited; teardown rc 0, check rc 0, ports
  5001/8770 + display :98 free. Stack file:
  `~/.config/df-agent-harness-scratch-burial-20261211/stack.json`.

G1/VG-37 closable on this evidence; register flip is the
coordinator's.
