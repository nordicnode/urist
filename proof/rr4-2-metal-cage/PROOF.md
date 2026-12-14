# rr4-2-metal-cage — metal-cage production route + jail

Base: main `a37b8d5`. Branch `track/rr4-2-metal-cage`, worktree
`~/workspace/df-agent-harness-worktrees/rr4-2-metal-cage`. VM only.

Scratch stack: Xvfb :183 / DFHack RPC 5083 / daemon HTTP 8813,
DF dir `scratch/rr4-2-metal-cage/df` (main checkout), state dir
`scratch/rr4-2-metal-cage/state`, save = fresh copy of
`saves-clean/region2-00125-04-01-clean` as `rr42-clean`
(125-04-01, tick 101323, 7 citizens, carpenter only, anvil 1,
no bars/fuel/stone). Recorded in
`scratch/rr4-2-metal-cage/stack.json` (daemon 45658 / DF 45585 /
Xvfb 45570). Main fort never touched (5000/8766 still listening
at teardown).

## The gap

A jail cage must be metal (wooden ineligible, r2-16-dungeon),
but `make_cage` only makes the wooden cage at the carpenter —
no planner route could produce a jail-eligible cage; the rope
chain was the only producible restraint.

## What landed

- `make_metal_cage` JOB_SPEC: MakeCage 120, skill BLACKSMITH
  (labor FORGE_FURNITURE), manager-order only (the make_chain
  shape). `queue_job` refuses it naming the manager route.
- `manager_order_create` refuses a bare MakeCage order (no
  metal named): unnamed it cannot be the jail cage; the
  refusal steers wooden cages to `queue_job make_cage`.
- `industries.metal_bars_on_hand` / `pick_cage_metal` /
  `METAL_CAGE_BARS=3`: bars by metal from `BAR|INORGANIC:*`
  rows (fuel/ash excluded), cheapest-common metal first.
- Planner justice rule 5: jail short + nothing to designate +
  forge stands + ≥3 bars of one metal + fuel + manager + no
  cage in flight → `manager_order_create` MakeCage naming the
  metal (amount capped by missing/bars/fuel). Route not ready
  → log decision naming the held piece (no forge / no metal
  holds 3 bars / no fuel / no manager / already in
  production); rope Chain remains the no-metal path.
- Materials row (3 bars + 1 fuel), catalog + justice doc +
  build_furniture Cage hint name the metal route.

## Manufacture (recorded plainly, scratch only)

`createItem` 1 granite boulder + iron bars + charcoal bars
(clean fort has no stone/ore/fuel; the charcoal/smelt/forge
planner chain producing these in real play is R2-20-proven);
noble row-fill + histfig links (manager 5409 bucket 4 =
MANAGE_PRODUCTION, mayor 5410, captain 5411, sheriff 5413);
`justice_active=true` by lua (flip mechanism still open);
sheriff labors stripped; mayor mandate forced Make + expiry.
Two aborted script runs preceded the successful resume on the
same fresh fort (boulder `dimension` field read error; a
`Decision.title` typo) and the resume re-created a second set
of bars (iron 8 / fuel 4 at order time) — consumption below
is read against that. The order also sat unvalidated until
`ensure_manager_office` ran (chair #9, Meager Office) — in
real play the planner's appoint→office chain arms that;
manufacture appointment bypassed it. Everything else is
harness: labor_toggle, build_workshop, planner.decide on the
live collect, the order, build_furniture, designate_jail.

## Live result

- `labor_toggle FORGE_FURNITURE` on 5412 ok;
  `build_workshop forge` → forge #8 built (96,109,175),
  construction_stage 3 (granite boulder + embark anvil).
- `jail_inventory` before: designated 0, requested 1,
  missing 1. Planner on the live collect emitted exactly one
  `justice:jail` decision: `manager_order_create`
  `{job_type: MakeCage, amount: 1, ore_token: IRON}`.
- Order #0 created (mat_type 0, mat_index 0 = IRON); after
  office ensure it validated, dispatched at the forge, and
  produced iron cage item #1451 at the forge. Consumption:
  iron bars 8→5 (3 bars), charcoal 4→3 (1 fuel).
- `build_furniture Cage` → Cage #10 at (96,104,175),
  before `is_room/justice/is_metal` False/False/True;
  `designate_jail` ok, after True/True/True;
  `jail_inventory` designated 1 / free 1 / missing 0.
- Mandate sentence: criminal 5407 assigned `chain=10` at
  sentencing tick 125666, officer 5413 `CageLargeCreature`
  escort, serving `prison_counter` 10080→9272 held at the
  cage (96,102,175). JAILED in the forged cage.

## R2-16 remainder (honest)

Metal-cage production route CLOSED by this proof. Row stays
OPEN: `justice_active` flip mechanism, interrogation live
flow, guild/export mandate modes, literal next Zokunthob
crime. Caged prisoners must be fed/watered by others (chain
remains the lower-maintenance restraint); the planner forges
a cage only when the jail is short and no restraint exists to
designate — it does not yet place/designate the finished cage
(build_furniture + designate_jail stay model/log-guided).

## Tests

- New: planner justice metal-cage ready/held (forge/bars/
  fuel/manager), spec + bare-order guard, bar pick
  (iron before gold, fuel/ash excluded, malformed rows).
  Fixtures grounded in live shapes (BAR|INORGANIC:IRON rows,
  MakeCage 120, order mat_index 0).
- Focused: test_planner Justice 13 passed; test_justice 148
  passed.
- Full offline suite (exact AGENTS.md invocation): 9193
  passed, 2 skipped, 13 deselected (first run caught 8 drift
  failures — postcondition/suspended_job/outcome tables +
  compact-catalog budget — all fixed at root: MakeCage is
  workshop-determined like ConstructCoffin).
- Ruff: clean on changed Python + proof scripts.

## Teardown

`teardown_scratch.py teardown --stack
scratch/rr4-2-metal-cage/stack.json` rc 0 ("stack
'rr4-2-metal-cage' is DOWN (all pids gone, ports free)");
`check` rc 0. Daemon 45658, DF 45585, Xvfb 45570 gone;
ports 5083/8813 free; main 5000/8766 untouched.
