# INTEGRATION — trading implementation (TRADING.md phases 1-6)

Track branch: `track/trading`, base `408a5d5` (the R2-5
trade-screen route commit — the coordinator merges R2-5
first, then this). Three new files only, nothing else
touched:

- `src/dfagent_harness/trading.py` — the pure trading logic
- `tests/test_trading.py` — 82 offline tests
- `INTEGRATION-trading.md` — this file

The module builds on `trade_screen.py` (R2-5) and does not
duplicate it: the elf filter, the never-sell / mandate
filter, the profit verdict, and the trade-screen route
decision are called from there. Zero harness imports other
than `trade_screen`. No DFHack/RPC calls live in the module.

## Wiring points (coordinator does these at merge time)

### 1. Depot build — new `build_depot` action in `actions.py`

Call `trading.plan_depot(state, candidates)` in the daemon
(or a new `build_depot` action) with:

- `state`: the observe state (`stocks` + `buildings`).
- `candidates`: site dicts for `trading.depot_site_ok`
  (from the site probe, ranked by the caller — the first
  legal site wins). Once `placement.py` gains a depot kind,
  the candidates should come from `placement.find_sites`
  with that kind; until then the probe output is used
  directly, and the depot site gates in `depot_site_ok`
  are the spec.

When `plan_depot` returns `buildable: True`, queue the
build through the generic build machinery (ConstructBuilding
job, same pattern as `build_workshop`): 5x5 footprint at
`site["pos"]`, 3 units of `material["stock"]`
(`stone_units` / `wood_units` / `metal_bar_units`),
job type `material["job_type"]` (masonry / carpentry /
metalsmithing). Exactly one depot is ever built — the plan
refuses when a `TradeDepot` already exists in `buildings`.

Caveat (flagged in the plan result, not hidden): the
stone check is a proxy — the stocks section does not split
economic from non-economic stone, so the live build must
confirm a non-economic boulder is picked.

### 2. Buy list / sell list — daemon `_planner_tick` + new route

- `trading.build_buy_list(state, survey=..., next_caravan_race=...)`:
  `survey` is the survey dict (`has_sand`, `has_clay`,
  `has_flux`, `has_iron_ore`, `has_cave_spiders`,
  `has_above_ground_seeds` — each bool or absent; absent
  is unknown, never "absent"). `next_caravan_race` comes
  from `trading.next_caravan(season)`. Rebuild every
  season and whenever a caravan is detected.
- `trading.build_sell_list(state, items, race=...)`: `items`
  are the normalised goods (same shape as the sell-list
  test factory: `name`, `category`, `material`, `value`,
  `weight`, `count`, plus the `sellable()` flags). Values
  come from the live `dfhack.items.getValue` read (the
  wealth system's read).
- New route `GET /v1/trading` (TRADING.md §13.2,
  UNVERIFIED — the route does not exist yet): the full
  buy list, the full sell list, depot state, caravan
  state, broker state. Until it exists, the same detail
  is behind `/v1/stocks`, `/v1/wealth`, `/v1/buildings`.

### 3. Snapshot Trade section — assembler

`trading.trade_snapshot_lines(state, buy=..., sell=...,
caravan=..., broker=...)` returns the three lines from
TRADING.md §13.1 (depot/caravan/broker; top 3 buy items;
sell readiness). `caravan` is a
`trade_screen.describe_caravan` result; `broker` is the
broker's name or None. The section is capped (3 buy items
maximum) and must not grow with population, buy-list size,
or trade-stockpile size — if a future change makes it
grow, refuse the change until it is capped again.

### 4. Trade-goods pipeline — composed task

`trading.plan_trade_goods(state, buy, workshops=...,
buy_values=...)`: `buy` is the buy list (or the full
`build_buy_list` dict — either shape is accepted);
`workshops` is the list of workshop kinds the fort has;
`buy_values` maps buy-list item names to live values per
unit. The returned `jobs` are queued through the normal
job machinery with the have/need check naming the
material and the count. The composed task is "have trade
goods ready for the next caravan" (TRADING.md §6.2).
Target value is the top three buy items' value x 1.5
(the merchant's 50 percent); when no live values are
given the target is None and the job count is 0 — the
route is still picked so production can start before the
values are read.

### 5. Offer and trade steps — daemon, when a caravan is at the depot

- `trading.build_offer(state, depot_goods, buy, race=...,
  buy_values=..., all_appraised=...)`: `depot_goods` are
  the goods at the depot (same normalised shape as the
  sell list); `buy` is the buy list; `buy_values` prices
  the take side; `all_appraised` is whether the broker's
  Appraisal skill makes every value accurate (False means
  estimates — the profit verdict says so).
- `trading.trade_steps(offer, caravan=..., focus=...,
  offer_approved=..., programmatic_route_proven=...,
  seize_requested=..., all_appraised=...)`: `caravan` is a
  `describe_caravan` result; `focus` is the current focus
  string. The outcome is one of `refuse`,
  `human_confirm`, `execute`, `not_trade_screen`.
  **The `execute` path is gated on the R2-5 live probe
  proving the programmatic route** (`programmatic_route_proven`
  is False until the coordinator proves it live). Until
  then an approved offer returns `human_confirm`: the
  harness prepared everything up to the screen and hands
  the final confirm to a human. Never work around it with
  keystrokes. On `execute`, log the full offer before and
  after feeding the confirm keys.
- Seize is refused on every path (`seize_requested=True`
  returns `refuse` even with an approved offer and a
  proven route).

### 6. Liaison meeting and the agreement — daemon dialog handling

- `trading.describe_liaison_meeting(focus, has_depot=...,
  leader_available=..., fort_qualifies_promotion=...)`:
  when it recommends `surface_to_agent`, surface the
  meeting to the agent instead of auto-ending it (the
  standing rule, GOAL.md item 17 — a fort with a depot
  can use the trade agreement). When it recommends
  `end_meeting`, keep the existing `dialogs.resolve_topicmeeting`
  route (the dipscript jump, proven live). Plain
  `screen.dismiss` is never an option: the game re-creates
  the meeting screen every tick.
- `trading.plan_agreement(buy, race=..., max_requests=...)`
  when the meeting is surfaced: requests are the top
  buy-list items the fort cannot get another way
  (unblocking/scarcity first). A survival item in the
  requests is a warning — requesting it makes it more
  expensive to buy.
- `trading.agreement_record(agreement, tick=..., year=...,
  season=..., civ=..., race=...)`: write the returned
  record to the journal AND the fortress history the
  moment the agreement is made — the game clears the
  agreement when the next liaison appears, so unrecorded
  information is lost.
- **UNVERIFIED (TRADING.md §10.2): the DFHack route for
  reading the current agreement from the game.** This
  module takes the agreement as already-parsed input and
  invents no Lua for it. The coordinator must probe the
  route live (phase 2) before the agreement can be read
  back from the game.

### 7. Animals — prerequisite: named animals in the units section

`trading.animal_buy_ok(animal, state)` and
`trading.animal_sell_ok(animal, state, race=...)` take
named-animal dicts. The units section emits animals only
as a count today, so the observation fix (named animals,
not just a count) is the prerequisite — do not wire the
animal functions to live data until it lands.
`trading.animal_purchase_verified(animal_id, units)`
verifies each purchase after the trade (Bug 10162: bought
animals do not always become usable).

### 8. Caravan detection — event system

No caravan event kinds exist in `events.py` yet. The
detection half is R2-5 (`parse_caravan_dump` /
`describe_caravan` over `df.global.ui.caravans` — no
screen needed). Wire it into the event system as a
caravan arrival event (and the bypass case: a caravan
that cannot reach the depot, with the reason — no depot,
no wagon path, depot forbidden), with the existing
caravan briefing in `briefings.py` served on it.
`trading.next_caravan(season)` gives the calendar
(elves spring, humans summer, dwarves autumn, none in
winter); `trading.caravan_days_remaining(ticks)` gives
the trade clock (25-33 days at 1200 ticks/day — the
`/120` conflict with caravan.lua is flagged in
`trade_screen.py` and the live probe must settle it).

### 9. Scoring "first trade" milestone

`scoring.py` documents the milestone as always False
today. Once a trade completes (the `trade_steps`
`execute` outcome, or a `human_confirm` the human
completes), the trade record (what was sold, what was
bought, the profit given) is what the milestone reads.
Wire the record into scoring when the trade path lands.

## Live proof still owed (coordinator, after merge)

Per TRADING.md §9, in order:

1. **Phase 1 (depot):** a depot is built on the scratch
   fort, read back as a `TradeDepot` building, and a
   caravan path check confirms a wagon can reach it from
   the map edge. The main fort keeps its state.
2. **Phase 2 (detection + agreement):** a caravan arrives
   at the scratch fort's depot, the harness reports it
   with race and season, the liaison meeting is surfaced,
   and an agreement is recorded and read back from the
   journal after the caravan leaves. Blocked on the
   agreement-read probe (§10.2) until it is settled.
3. **Phase 3 (buy/sell lists):** on the main fort, the
   buy list names a real shortage (verified against the
   stocks) and the sell list names only genuine surplus
   above the reserves (verified by hand against the
   stockpiles). No item on either list is wrong by
   inspection.
4. **Phase 4 (pipeline):** a full season of production on
   the scratch fort ends with the target value of goods
   in the trade stockpile (verified by the wealth read).
5. **Phase 5 (animals):** needs the named-animals
   observation fix first.
6. **Phase 6 (the trade itself):** a real trade completes
   on the scratch fort with a caravan at the depot; the
   bought goods are in the stockpiles afterwards, the
   sold goods are gone, the journal records the trade,
   and the "first trade" milestone becomes detectable.
   Blocked on the R2-5 live probe (step 2) proving the
   programmatic route for the trade screen.
7. **Phase 7 (sentiment):** needs two in-game years; last.

## Assumptions the coordinator can challenge

(All are in the module docstring; the notable ones:)

- Depot material order is stone, then wood, then metal
  (the doc names the three but does not rank them).
- Wood reserve for selling is `10 + citizens` logs;
  food/drink reserve is the per-dwarf floor plus one
  season (taken as the floor again). The caller may pass
  its own numbers.
- Agreement requests cap at 4 types by default.
- Trade-goods target is the top of the buy list x 1.5.
- Drink has no per-dwarf floor in the buy list: the doc
  names drink in the survival check but gives it no
  threshold (§2.6 lists food, log, cloth/leather only);
  drink is tracked by the daemon's low-drink warnings.
- A race string that is not elf/dwarf/human is
  `"unknown"` and fails closed where a race matters.
