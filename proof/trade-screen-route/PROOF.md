# PROOF — trade-screen route (R2-5): broker appoint + appoint starvation

## Verdict: IMPLEMENTED + LIVE-PROVEN (scratch only; caravan leg owed)

## Current-state map (file:line, pre-track unless noted)

- **Depot construction**: catalog entry `catalog.py:272`
  (`build_depot`, the only trade action in the catalog);
  action `actions.py:3672` (probe site/material, place
  TradeDepot, wait construction), dispatch `actions.py:6742`;
  plan `trading.py:417` (`plan_depot`); planner rule
  `planner.py:4683` (buildable plan + no depot, priority 5,
  goal `trade:depot`); affordance `affordances.py:1089`;
  daemon derivation `daemon.py` `_derive_depot_plan`
  (placement rects radius 20 + wagon probe, cached 600 s).
- **Caravan/liaison detection**: observe `caravans` section
  (trade_screen.describe_caravan), events
  `events.py:1586` (`_diff_caravans`: at_depot -> `caravan`
  event + briefing, leaving -> departed), daemon
  `daemon.py:9094` (`_at_depot_caravan`), trading cache
  `daemon.py:9112` (`_compute_trading`: buy list, depot,
  caravan, broker name, agreement plan), snapshot Trade
  section via `trading.trade_snapshot_lines`, detail route
  `server/routes_observe.py:869` (`GET /v1/trading`, 503
  before first tick — observed live).
- **Trade-screen navigation**: NO entry/exit/execute route.
  `dialogs.py:976` refuses a tradegoods screen by name with
  `trade_state` + `trade_route`; `trade_screen.py:674`
  (`route_for`: refuse / human_confirm / execute only with
  approved offer + proven programmatic route, seize always
  refused); pure offer logic `trading.py:1141`
  (`build_offer`), `trading.py:1269` (`trade_steps`).
  No buy/sell/move-goods/request-trader action exists in
  `actions.ACTIONS` or the catalog.
- **Liaison**: `trading.py:1512`
  (`describe_liaison_meeting`: surface vs resolve),
  `dialogs.py:777` (`resolve_topicmeeting`, dipscript jump,
  no keystrokes), agreement plan `trading.py:1369`
  (`plan_agreement`, pure; never presented in the meeting).
- **Broker (the gap)**: `ui.appoint_noble` supported
  `"broker"` (TRADE, position 12) and the snapshot reported
  "broker: none appointed", but NO planner rule, safety-net
  step, or catalog route ever proposed it. A caravan could
  arrive at a built depot with no broker ever appointed.

## Piece built (smallest unblocking piece)

1. **Broker appoint rule 3b** (`planner.py:1448`
   `_broker_appoint_decision`, rule at `planner.py:3645`):
   known-absent broker (`broker is False`) + a TradeDepot in
   the buildings collect -> `ui:appoint_noble`
   {position: broker, unit_id: first sane working citizen},
   priority 3, goal `nobles:broker`. No depot / broker
   present / unknown / no sane candidate = silence. Same
   step in the safety net (model ticks), same gates +
   backoff. Daemon tri-state `daemon.py:7574`
   (`_broker_present`; `_broker_name`'s None conflates
   absent with probe failure) threaded daemon -> tick ->
   _decide_tick -> decide/safety-net.
2. **Appoint starvation fix** (`planner.py`
   `_decision_sort_key`, both sorts): found live (below) —
   aging floors every once-deferred decision at effective
   P1 (one planner tick advances thousands of game ticks vs
   5 ticks/step), so domain rank alone decided and aged P4
   production preempted P2 manager / P3 broker appoints
   every tick. Sort is now (effective, static priority,
   domain).
3. **Window-lookup env fix** (`ui.py` `df_window_id`): found
   live — the stripped env dropped LD_LIBRARY_PATH, so the
   extracted scratch/tools xdotool could not load libxdo and
   every appoint failed "no Dwarf Fortress window" with the
   game up. Env now inherited like `_keys`, DISPLAY
   overridden.

## Live proof (scratch :133 / RPC 5032 / HTTP 8808)

Driver `proof/trade-screen-route/live_proof.py`, raw records
`live-proof.jsonl`. Clean base region2-00125-04-01, paused,
7 citizens, drink 38. S2 untouched.

1. **Baseline**: nobles TRADE `[]`, no depot, caravans
   `{"list": []}`, `GET /v1/trading` 503 NO_TRADING_CACHE
   (before first tick), `decide(broker=False)` on the live
   collect -> no broker decision (no depot yet).
2. **Depot plan refusal (recorded, owed)**: after warm ticks
   `depot_plan_status` = "no verified 5x5 depot rects near
   the fort centre" (daemon radius-20 search). A radius-30
   placement search found verified sites; depot built
   through the harness action: `POST
   /v1/actions/build_depot` {pos [112,101,175], material
   wood_units} ok, depot #10 centre [114,103,175],
   construction_stage 3, paused after.
3. **decide() fires live**: with depot present,
   `decide(broker=False)` -> one `nobles:broker` decision,
   unit 5407, priority 3.
4. **Starvation (pre-fix)**: loop resumed (rule decider);
   manager + broker deferred 8 straight ticks (journal ids
   16-66, ticks 112156-140530) behind aged P4 production.
   Phase `appoint-starved-pre-fix` in the jsonl.
5. **Window failure (pre-fix)**: after the sort fix the
   broker executed but failed "no Dwarf Fortress window
   found on display :133" (journal id 72, also manager
   id 2/71) — xdotool absent from daemon PATH, then
   LD_LIBRARY_PATH stripped by `df_window_id`.
6. **Landed**: daemon restarted on fixed code with
   tools-env; manager appointed ok=1 (id 84, tick 145126),
   broker deferred one tick behind it, then **broker
   appointed ok=1 (id 92, tick 148359): "äs Oslanlumash
   appointed broker"**, loop paused by the driver.
7. **Verify**: paused, focus dwarfmode/Default, nobles
   TRADE = [{position_id 12, äs Oslanlumash, unit_id 5407}],
   depot #10 stage 3, caravans `[]`,
   `decide(broker=True)` -> no broker decision,
   `route_for("tradegoods/NoTraders", caravan=None)` ->
   refuse "no traders at the depot; nothing to trade with"
   (honest refusal, no caravan faked).

## Tests

- `tests/test_planner.py::DecideBrokerTests` (8): fires with
  depot+absent; silence on no depot / present / unknown /
  missing buildings / all-insane; insane-first skipped;
  safety-net fires + gates (present/unknown/backoff/no depot).
- `tests/test_daemon.py` broker tri-state (present/absent/
  probe-fail -> True/False/None).
- `tests/test_throughput_step_b.py::AgingSortTests`
  aged appoints beat aged production.
- `tests/test_ui.py::TestDfWindowId` env inherits
  LD_LIBRARY_PATH, DISPLAY overridden.
- Full offline suite (exact AGENTS.md invocation): **7779 passed, 2 skipped, 13 deselected, 1766 subtests (363 s), rc 0** (first run 7778+1 failed: a safety-net mock missing the new broker kwarg; mock fixed, full suite re-run green)
- Ruff clean on all touched files + proof driver.

## Teardown

Stack recorded at startup and re-recorded after each daemon
restart (`scratch/trade-screen-route/stack.json`: daemon
84251, DF 69924, Xvfb 69909, :133/5032/8808).
`teardown_scratch.py teardown` rc 0 (daemon SIGTERM
graceful, DF SIGKILL, Xvfb SIGTERM; all pids gone, ports
free); `check` rc 0 after.

## What trading still owes

- **Caravan leg**: no caravan arrived (125-05-12 at verify);
  trade-screen entry/selection/confirm, buy/sell execution,
  move-goods-to-depot, request-trader/broker-to-depot, and
  the R2-5 step-2 live probe of viewscreen_tradegoodsst
  fields all remain unbuilt/unproven. `route_for` still
  returns human_confirm for an approved offer.
- **Depot plan derivation** refuses on the clean base
  (radius-20 rect search; sites exist at radius 30) — the
  planner depot rule cannot fire there.
- **Agreement presentation**: plan_agreement output is never
  presented in the liaison meeting; liaison surfacing leaves
  the meeting up for a human.
- Catalog route for `ui:appoint_noble` still absent (model
  cannot post it; rule + safety net only, as with manager).
