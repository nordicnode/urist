# stone-supply — proof

Track: stone supply chain (mirror of wood-supply). Base
`origin/main` `3a376cf`, branch `track/stone-supply`.

## Root cause (live evidence)

Decisions 900/901: stone stock 0 blocking mason/smelter/forge/
wood furnace, model improvising dig; 899 brew blocked on the
barrel/wood chain. Audit: usable stone (`stocks.lua`
`stone_units`, BOULDER+ROUGH+BLOCKS excluding forbidden/
construction/container-forbidden) was sound, but the planner
dug only at stone exactly 0, as expansion P5, only in
`decide()` — the safety net carried no dig on model ticks.
No reserve floor: mason/kitchen/wood furnace/smelter/forge/
slab/mechanisms/shelter wall/craft relief drew stock to zero.
No stone stockpile, nobody ensured HAUL_STONE, MINE toggle
absent from the safety net.

## Fix

- `stone_supply.STONE_FLOOR = 12` (mason 1 + kitchen 1 + wood
  furnace 1 + smelter 1 + forge 1 + slab 1 + mechanisms 2 +
  shelter wall-seal 1 + 3 spare).
- Below floor, parallel needs-P2 steps in `decide()` rule 2a3
  and the safety net: dig (`expansion:dig`, existing
  `stone_dig.next_dig_plan`, in-flight dig jobs count ~1
  boulder/4 tiles, able-miner + pick gates, stands down while
  the shelter route digs), MINE toggle toward 2 holders, stone
  stockpile (`stone:stockpile`, standing infrastructure,
  first verified site that is not a missing food/wood pile's
  box), HAUL_STONE toggle only when nobody holds it. One
  stone labor toggle per tick; held log
  `expansion:dig:held` whenever the dig cannot run below the
  floor. Model digs and stone stockpiles derive needs P2.
- Craft relief burns only surplus stone, and waits while the
  other material sits in its reserve band (bare make_craft
  carries no material). Reserve builds draw the reserve.
- Live-found dig-chain fixes, each with a regression test:
  pile pinned to the third verified site (occupied fort
  centre) failed site-not-free 4 ticks — candidate boxes
  best-first; deep column under FarmPlot #17 refused every
  tick — building-occupied floor excluded, cached column
  re-derived; deep room box centre open over the dug room
  read exhausted — solid tiles in the box are dug; fresh
  columns over the dug room yielded ~1 boulder — prefer
  floor over undug stone; room floor used up at stone 5u
  with no dig site — fresh-floor candidates reach dug floor
  beside the room box.

## Live scratch proof (2026-12-13, VM only)

Scratch stack: display :149, DFHack RPC 5051, daemon HTTP
8841, save `brew-warn-base` (live-save copy), external decider
posting empty actions (all stone steps below are safety-net,
decider `rule`/`safety_net`), journal
`scratch/stone-supply/state2/journal.db`. Start: stone 0,
drink 17, wood 40, food+wood piles, no stone pile, no mason.

- id 3 tick 373492: `expansion:dig` executed, up-stair dug.
- id 5 tick 375051: room dig [92,91,53,94,97,53] executed.
- id 19 tick 391579: stone stockpile #22 created (108,93,55).
- Deep columns/rooms executed ids 54/56/58/59/60/61/69/70/72/
  73/74/75/76/77/78/85/93/94; stone 0 -> 1 -> 3 -> 5 -> 6
  (wood furnace #25 built id 86 drew 1 reserve stone, as
  intended), then 12 at snapshot tick 73139 — floor reached,
  dig stood down.
- id 107 tick 79747: mason workshop #28 built at
  [116,100,55] (disclosed model `build_workshop kind=mason`
  at the snapshot-verified site; stone at floor made it
  buildable — previously BLOCKED slab/mason at stone 0).
- id 114 tick 82326: dig resumed below floor after the mason
  build drew the reserve (down-stair [95,97,54] executed).

Gap: a mason job queue (make_slab at #28) was not journaled —
the VM restarted at 13:13 UTC during that post, killing the
scratch stack; the save copy holds no progress. Workshop
built from reserve stone is the unblocked evidence; the slab
queue path is covered offline. Boulders-in-pile census also
lost to the restart.

Teardown: first stack wiped by a VM restart (11:37 UTC);
second stack recorded in `scratch/stone-supply/stack2.json`
(daemon 27217, DF 4165, Xvfb 4034, :149/5051/8841), wiped by
the 13:13 UTC restart; `teardown_scratch.py check` rc=0,
all pids down, stack DOWN. Ports 5051/8841 free.

## Offline

- `tests/test_stone_supply.py`: 21 tests grounded in the real
  observe fixture (stone 0, one MINE holder, HAUL_STONE held,
  wagon only; mutations mirror live shape).
- Regression tests in `test_lp13_stone_dig.py` (occupied
  floor, solid-below preference, outside-room floor),
  `test_daemon.py` (deep room centre-open-but-solid).
- Expectation updates with rationale: dig P5->P2 aging/
  starvation, phantom stone 1u now digs below floor, craft
  fixtures to surplus stone, slab dedupe keeps
  `expansion:dig`, model dig/stone-pile derivation P2.
- Full suite (exact AGENTS invocation): 8924 passed, 2 skipped,
  13 deselected, 1960 subtests passed. Ruff clean.
