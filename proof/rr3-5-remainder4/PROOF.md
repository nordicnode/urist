# PROOF — rr3-5-remainder4 (RR3-5 last slice)

Branch `track/rr3-5-remainder4`, rebased onto origin/main
`0e044bc`. VM only. Scratch `:202` / DF RPC 5102 / HTTP 8902,
stack recorded at
`scratch/rr3-5-remainder4/stack.json` (main checkout scratch).
Save: pristine copy of `brew-warn-base` (Zokunthob, 17 citizens)
from `scratch/rr4-7-catalog-budget`. Empty-model driver:
`actions=[]` every 8 s, so every journal row below is
`decider=rule, fallback_reason=safety_net` with zero model
actions.

## Verdict

Production, clothing, beds, industries, expansion digging
(stairwell), farm scaling (P5 builds) and trade depot now ride
the safety net. Every family enumerated in the original
safety-net audit (`proof/safety-net-farm/PROOF.md`) and left
open by remainder3 now rides the net; only held/fallow log rows
stay rule-tick (forge held log, farm fallow logs — journal-spam
precedent). **RR3-5 is closable** on that enumeration. Memorial
slab 4a was never in the audit enumeration and is not claimed
here.

## Fix

Shared-helper extraction, verbatim blocks out of `decide()`:
`_production_workshop_decisions` (rule 4 carpenter/kitchen),
`_clothing_decisions` (4c), `_bed_decisions` (4b),
`_industry_decisions` (4d), `_expansion_dig_decisions`
(section-5 stairwell), `_depot_decisions` (trade depot).
`decide()` calls them at the same positions/order; claimed-list
reads became `claimed + out`. The net runs them after stone
supply, before manager appoint, in decide() order, each family
isolated in try/except, log rows filtered, blocked goal keys
skipped, suppression via `_route_suppressed` /
`_model_suppresses_survival` (extended: model `build_depot`
suppresses net depot; model dig suppresses stairwell, earlier
net dig does not — stone dig and stairwell coexist in
decide()). A net build whose `pos` a claimed decision already
took waits a tick (fixed carpenter/kitchen sites, bed/depot
pos read no claimed list in decide()). `_decide_tick` threads
`depot_plan` into the net. Farm filter widened: all actionable
`set_farm_crop/build_farm_plot/irrigate` ride, including P5
surface plot to target and peacetime underground staple.

Malformed-input hardening (valid-input decide() parity
unchanged): non-dict `depot_plan` is silence; malformed
stairwell `next` step is silence; non-dict clothing summary
treated as unavailable; malformed bed sites skip the beds
family entirely (avoid make_bed firing on empty sites);
stairwell gate recompute failure fails closed.

## decide() parity

Scripted full-output comparison vs origin/main over 13 staged
states — healthy, production, clothing, bed-place,
ind-furnace, ind-charcoal, ind-smelter, forge-toggle-smelt,
forge-build, forge-held, lye, depot, stairwell — all identical
rows (reasons, kwargs, goal keys).

## Live proof (empty model, disclosed staging)

Staging via Lua before the legs: CLOTH stack x10 and one BED
item created at a citizen; carpenter #3 and kitchen #2
deconstructed; 3 granite boulders created (stone was 0). A VM
restart mid-leg2 killed the first stack; scratch was rebuilt
from the pristine save, staging re-applied, legs 3–5 run on
the rebuilt stack. Planner ticks were minutes apart under CPU
contention early on; the game tick advanced normally later.

Executed `rule/safety_net` rows, rebuilt-stack journal
(`state/journal.db`):

- Production: id 37 tick 374607 `production:kitchen`
  build_workshop ok=1 — "kitchen workshop #26 built at
  [106, 99, 55]".
- Beds: id 47 tick 379817 `production:bed` build_furniture
  ok=1 — "Bed #28 built at [106, 91, 55]"; id 57 tick 383495
  `production:make_bed` queue_job ok=1 — make_bed x3 on #27.
- Industries: id 55 tick 380857 `production:woodfurnace`
  build_workshop ok=1 — "woodfurnace workshop #29 built";
  id 65 tick 384130 `production:make_charcoal` queue_job
  ok=1 on #29.
- Clothing: id 72 tick 386480 and id 79 tick 389707
  `production:make_trousers` queue_job ok=1 on clothier #16
  (need was 3 lower; thread stranded, staged cloth used).
- Expansion digging: id 68 tick 385004 and id 82 tick 390641
  `expansion:stairwell` dig_to_completion ok=1 — up-stairs dug
  at [95,95,50] and [95,95,49] (thread-stranded route).
  Earlier stairwell attempts failed honestly (miner did not
  claim within cap, ids 40/73) and retried.
- Farm scaling: `expansion:farm` build_farm_plot placed plot
  #25 (pre-restart journal id 28 tick 374351) and plot #30
  (id 74 tick 387426), both ok=0 on the construction
  timeout-read ("placed but construction did not finish
  within 600 game ticks") — placement is the execution
  evidence; two further attempts failed on occupied sites
  (ids 39/66) with verified alternatives named. No farm
  build read back ok=1 within the legs; stated plainly.

Honest limits, offline/parity pinned only:

- Carpenter build: the drink chain's `drink:barrels`
  carpenter build claimed the kind first live, so
  `production:carpenter` was suppressed by same-kind route
  suppression — the designed behaviour. The branch itself is
  pinned by unit tests + parity.
- Trade depot: no `trade:depot` row ever emitted because the
  derived depot plan was never buildable on this fort (no
  legal wagon-accessible inside site; same refusal class as
  `proof/depot-plan-radius`). decide() would not fire either.
  Net depot is pinned by unit tests (build rides, no plan =
  silence, malformed = silence, model suppression) + parity.
- Weave/loom, smelter, forge build/toggle/smelt, make_lye:
  not reached live within the legs; pinned by unit tests +
  parity. Forge held log filtered from net, present in
  decide(), pinned by test.

## Tests

- New `tests/test_safety_net_remainder4.py` (27 tests):
  carpenter/kitchen ride + blocked/model suppression/site
  collision; weave/shoes/WEAVER toggle, loom build, model
  weave suppression; make_bed, place bed, model bed
  suppression; wood furnace, charcoal, smelter, forge toggle
  + smelt, forge build with labor, forge held log filtered,
  make_lye, model smelt suppression; stairwell ride +
  malformed silence + model dig suppression; farm P5 build
  rides; depot ride/no-plan/malformed/model suppression;
  decide/net row parity on the healthy staged fort.
- `test_safety_net_farm.py`: peacetime surface build test
  flipped to assert it rides the net (P5 expansion build).
- `test_planner.py`: one executed-set expectation updated —
  `production:carpenter` now credited rule/safety_net; a
  genuine behaviour change, not a masked failure.
- Targeted (remainder4 + farm + planner): 590 passed,
  111 subtests. Related suites earlier: 258 passed.
- Full offline suite, exact AGENTS invocation: 9507 passed, 2 skipped, 13 deselected,
  1999 subtests passed in 545.46s on the final rebased tree
  (an earlier run was killed by a VM restart, rerun clean).
- Ruff `check src/ tests/`: all checks passed.

## Teardown

`teardown_scratch.py teardown` rc=0: daemon 7611 SIGTERM
exited gracefully, DF 4637 SIGKILLed, Xvfb 4560 SIGTERM
exited; stack DOWN, all pids gone, ports 5102/8902 free.
`check` rc=0, all three pids down. Display :202 socket gone.
Live stack untouched.
