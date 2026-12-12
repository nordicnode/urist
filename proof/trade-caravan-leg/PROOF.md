# PROOF — caravan leg: request-trader, move-goods, enter, select, buy, sell, confirm

## Verdict: LIVE-PROVEN 2026-12-12 — ten steps pass against the real game.

`scripts/rehearse_trade.py` ran the ten steps on a VM scratch stack
(Xvfb :138, DFHack RPC 5036, save `trade-natural-base`) and passed
10/10, rc 0, 0 restarts. Rows: `live-proof.jsonl` beside this file.
Setup, stated plainly: clean base fort, depot built by the harness at
[32,16,180] (NW wagon-accessible site; the fort-centre sites are
wagon-refused), broker appointed through the catalog action, meeting
zone beside the depot, then the clock ran from spring to the natural
autumn dwarven caravan (Umshadònul, AtDepot, wagons in the depot);
the liaison meeting was resolved through `dialogs.advance`, and the
caravan stay was extended with DFHack `caravan extend` (x33, +840
ticks each, remaining 3245 -> 30918) so the rehearsal waits fit —
trade mechanics themselves are the game's. Sell: copper battle axe
#630 (68) + copper pick #629 (44); buy: sandy clay #2475 (3).
Step evidence: no-trader refusal naming `trade_request_trader`;
flags read back; broker 5407 at the depot in 2 s; hauling jobs
[183, 184], goods arrived in 14 s; screen open with traders;
buy/sell selections read back exact; bad offer refused by the game
(`HalfEmptyBroker`, screen stayed up); leave closed; re-enter +
re-select + confirm `TradeAccepted` with ownership proof (sold
trader false->true, bought true->false, counts unchanged).

Live-found root causes fixed on this branch, each with tests:
`dfh_arr()` wrapping (JSON dict-vs-array), `caravan_state` has no
`id`, `unit_flags1` has no `dead`, rehearsal Bridge double client,
`gui.simulateInput` + `D_BUILDJOB` + reveal-before-cursor,
`traders_at_depot` is the fort trader (merchants stand jobless),
waits re-unpause per poll, writing `trade_flags` does NOT post the
TradeAtDepot job (menu toggle does, <10 s), tradelist->tradegoods
and LEAVESCREEN process on the next tick (settle: unpause/poll/
re-pause), Esc will not leave with a selection (DFHack trade-cancel
dialog; leave clears first), selected/count vectors are char/0,
DFHack confirm dialog intercepts TRADE_TRADE (SELECT after a
Welcome settle), and the effect proof is ownership flip, not depot
counts. Partial-stack trades are named unproven by the read-back.

Teardown: rehearsal stopped its DF; no scratch DF/Xvfb left, ports
5036/8812 free; diagnostic stacks torn down with
`teardown_scratch.py` (rc 0 each time).

The sections below are the original offline record, kept as history;
where they say live proof is owed, the paragraph above supersedes.

A Dwarf Fortress 0.47.05 + DFHack 0.47.05-r8 instance was started for
the live attempt (headless, `PRINT_MODE:TEXT`, RPC on 5000) and stopped
again; no daemon/scratch stack was left running (AGENTS.md
scratch-stack rule, clause 3).

A later offline pass on 2026-12-09 closed the quantity check, the
rehearsal's action contract and the clean-base depot refusal, all still
without a game; see "Finishing pass" at the end.

## Live attempt 2026-12-09 (cloud VM, Ubuntu 24.04, no root)

Goal: run the ten steps below against a real game. Result: the game
**runs** here, but a fort cannot be created in this container, so the
steps were not reached.

What worked, with the game's own output:

1. Downloaded the game and DFHack and unpacked their distro libraries
   into a private tree (no root):
   `curl https://www.bay12games.com/dwarves/df_47_05_linux.tar.bz2` ->
   13 MB; `dfhack-0.47.05-r8-Linux-64bit-gcc-7.tar.bz2` from the
   DFHack GitHub release -> 18 MB. `apt-get -o Dir::Cache=/tmp/apt/cache
   -d -y install xvfb ... libsdl2-2.0-0 ...` fetched 192 .debs (104 MB),
   `dpkg-deb -x` into `/tmp/sysroot` (441 MB).
2. The game binary needed its shipped old `libstdc++` moved aside
   (`CXXABI_1.3.9 not found`), `libncursesw.so.5` mapped to the system
   `libncursesw.so.6`, and `libpulsecommon-16.1.so` on the library path
   (`Failed loading SDL2 library` until then).
3. **The game runs**: `PRINT_MODE:TEXT`, `SDL_VIDEODRIVER=dummy`, no
   display, under a pty. DFHack attached and the RPC answered:
   `{'dwarf_fortress_version': '0.47.05', 'dfhack_version':
   '0.47.05-r8', 'remote_fortress_reader_version': '0.21.0'}`.
   `dfhack.gui.getCurFocus()` read `movieplayer`, then, with
   `[INTRO:NO]`, `title`.
4. `./dfhack -gen 1 777 "QUICK"` (a 33x33 world, 5 years of history)
   generated `data/save/region1` in 90 s and quit as documented.

What blocked the fort, at which command:

- **A display cannot start.** `Xvfb :99 -screen 0 1280x1024x24` dies:
  `_XSERVTransmkdir: ERROR: euid != 0,directory /tmp/.X11-unix will not
  be created.` then `sh: 1: /usr/bin/xkbcomp: not found`,
  `XKB: Failed to compile keymap`, `Fatal server error:`,
  `(EE) Failed to activate virtual core keyboard: 2(EE)`. The X server
  hardcodes `/usr/bin/xkbcomp`, `XKB_BINDIR` does not override it,
  `/tmp/.X11-unix` can only be made user-owned, and there is no root to
  install the package (`sudo: The "no new privileges" flag is set`).
- **The pre-game UI cannot be driven without a window.**
  `src/dfagent_harness/embark.py` states: "there is no non-UI way to
  embark in DFHack 0.47.05-r8, so the embark screen is driven with
  xdotool keystrokes sent to the DF window". With no X display there is
  no window for xdotool. RPC key feed is accepted but ignored:
  `dfhack.gui.simulateInput(vs, "SELECT")` (and `"A"`, `"B"`,
  `"DOWN"`) returned `true` while `getCurFocus()` stayed `title`;
  keystrokes written to the TEXT-mode pty advanced the "Press any key"
  prompt but did not move the title menu.
- **No fort save exists** and none can be made without the embark UI, so
  there is no depot, no broker and no caravan to test against.

So: the ten steps below remain **not run**. Nothing in
`trade_caravan.py` or `act_trade.lua` was called against the game. A
host with a display (or a `dfhack` window under Xvfb as on the dev VM)
and a fort save is what closes this.

## What was built

| Piece | File:line |
|---|---|
| Pure plans, gates and verdicts | `src/dfagent_harness/trade_caravan.py` (new) |
| Game read/write helper, `PARAMS.op` dispatch | `src/dfagent_harness/lua/act_trade.lua` (new) |
| Seven actions + shared helpers | `actions.py:3851` (`_trade_op`), `:3899` (`trade_request_trader`), `:3944` (`trade_move_goods`), `:4010` (`trade_enter`), `:4139` (`trade_leave`), `:4182` (`trade_sell`), `:4196` (`trade_buy`), `:4209` (`trade_confirm`) |
| Registry entries (auto-exposed by the catalog route) | `actions.py:7151` `ACTIONS`, entries at `:7181` |
| Model-facing notes | `catalog.py:744`–`836` |
| Derivation rows | `decision_llm.py:505` (`production`, 4) |
| Tests | `tests/test_trade_caravan.py` (new) |

The caravan leg deliberately does NOT touch: `trade_screen.route_for`
(the existing `human_confirm` gate stays), `dialogs.advance` (a trade
screen it did not open is still a blocked modal), the depot-plan radius
search, agreement presentation, or the `appoint_noble` catalog route.
Those stay owed, as the owner asked.

## Contract per action

All six name their failures instead of claiming success. A refused gate
never writes to the game (the tests assert the helper call count).

- **`trade_request_trader(broker_only=True)`** — sets
  `trade_flags.trader_requested` (or `anyone_can_trade`) on the single
  depot; verified by the flag reading back. Says in its reason that a
  dwarf must still walk there.
- **`trade_move_goods(items)`** — creates the game's own
  `BringItemToDepot` jobs (the `autotrade.cpp` recipe: Hauled job item,
  `general_ref_building_holderst`, `depot.jobs`,
  `job.linkIntoWorld`); verified by the created job ids in the jobs
  read-back. Refuses (before writing) forbidden / in-job / in-building /
  trader-owned / already-at-depot items, no depot, no caravan.
- **`trade_enter()`** — requires one depot, `AtDepot` caravan, and a
  caravan merchant whose job is at the depot; feeds `BUILDJOB` and
  `BUILDJOB_DEPOT_TRADE` with the cursor on the depot centre. Verified by
  `main_interface.tradegoods` being the trade screen with
  `has_traders`. Any failure closes the screen (`LEAVESCREEN`) so it
  cannot block the clock.
- **`trade_leave()`** — feeds `LEAVESCREEN` (up to three times) while the
  screen is up and verifies the focus left it. No screen open is a
  success that says "nothing to close". Needed because a refused
  confirm leaves the screen up and it takes the input feed.
- **`trade_sell` / `trade_buy`** — gate on an open screen, `has_traders`
  and an id on that side's list; write the screen's own
  `broker_selected`/`trader_selected` flag (and count) — no cursor, no
  keystroke; verify from the read-back. Never confirm.
- **`trade_confirm(sell, buy, offer_approved=True)`** — refuses unless
  `offer_approved is True` and the screen selection is exactly the
  approved offer; success needs `trade_reply == "TradeAccepted"` **and**
  the sold ids gone from the depot. Counteroffer / Refused\* / unknown
  reply are named refusals. Never seizes, never gifts.

## What is proven offline

- 67 tests in `tests/test_trade_caravan.py` (60 at the first pass;
  the 2026-12-09 pass replaced the single effect test with the
  quantity cases):
  - pure: strict parsing (raw dict and JSON string), malformed reads are
    errors; no depot / two depots / no caravan / two caravans / caravan
    names its non-`AtDepot` state; move-goods plan refusals; screen
    parsing; selection plans per side; exact selection match with every
    mismatch named; reply verdicts (accepted, gift, each Refused\*,
    counteroffer, seizure, unknown); effect verdict.
  - actions: success and refusal for each of the six, including no
    caravan, no trader, a screen that will not open, another screen up, a
    selection that does not take, an id clamped below the requested
    count, a full screen whose selection is not the approved offer, an
    offer the game refuses (`RefusedLoss`), a counteroffer, a screen that
    closes with no reply, and accepted-but-goods-still-at-depot.
  - the Lua helper is checked by name only: the struct/field names it
    reads, the job recipe strings, the key names, all eight `op`s, and
    that `TRADE_SEIZE` / `TRADE_OFFER` never appear.
- The catalog: all seven appear in `catalog.describe`, in the compact
  driver catalog, and each has an `ACTION_DEFAULTS` row (the pinned
  tests enforce all three). Cap re-measured and raised (below).
- Full offline suite, CI-style (`DFH_WIKI_DIR=/nonexistent` + the exact
  workflow command): **7856 passed, 5 skipped, 13 deselected, 1770
  subtests, rc 0** (two identical runs). Ruff clean on `src scripts
  tests`.
- Every derived table the repo pins now has the seven: a catalog
  NOTES entry, an `ACTION_DEFAULTS` row, a postcondition check and a
  typed-id prefix rule (`trade_enter.depot_id -> bldg`). The
  postcondition checks are all `unverifiable` with the reason stated:
  no observe section carries the trade screen, the depot flags or the
  depot's per-item stock, so the action's own read-backs stay the
  evidence. That is a known gap, not a hidden pass.
- Catalog sizes re-measured after the seven actions: driver form 47,341
  (cap 47,500), live form 41,386 (pin 41,500).

## What this does NOT prove (read this before merging)

1. **The struct and field names.** `viewscreen_tradegoodsst` fields come
   from df-structures v0.47.05 and the DFHack source, not from a live
   screen. If any name differs, the helper errors loudly, but the leg
   does not work.
2. **The entry key feed.** `BUILDJOB` then `BUILDJOB_DEPOT_TRADE` with
   the cursor on the depot centre is a guess at the depot menu path and
   has never been sent to a running game. If it is wrong the action
   fails cleanly (screen closed), but the screen never opens.
3. **Writability of the selection.** Selection writes
   `broker_selected` / `trader_selected` and `*_count` directly; whether
   those arrays drive the screen (and survive the game's own refresh) is
   unverified.
4. **The `leave` feed.** `LEAVESCREEN` on the trade screen is assumed to
   close it; unverified, and the live step below is what checks it.
5. **`trade_reply` values.** `TradeAccepted` and the `Refused*` names
   are from the enum; the exact strings a live deal produces are
   unconfirmed, so an accepted trade may read as "unattested" even when
   it happened. That is a false refusal, not a false success.
6. **The move-goods recipe** (`autotrade.cpp`) is copied from 0.47
   source; no live depot job has come from it.

## The live route: one command

`docs/LIVE_TRADE_REHEARSAL.md` has the full page; this is the route.
On a Linux machine with a display, a DF 0.47.05 + DFHack tree, and a
save with a fort, a built depot and a caravan at it:

```
.venv/bin/python scripts/rehearse_trade.py --own-display :121 \
    --df-dir third_party/df_47_05 --save <fort-save> \
    --sell-items <ids> --buy-items <ids>
```

It sets up the display and the game, loads the save, waits until the
game really answers (RPC, then fort, then PAUSED), and walks the ten
steps named in the rehearsal (the table below) through the real
actions. Each step passes only on a game read-back. Every gate — no
display, no `./dfhack`, no `xdotool`, busy port, no RPC, no fort, no
depot, no caravan, screen will not open — stops the run with one line
naming the stage and the fix. Nothing is skipped silently and nothing
is "assumed ok".

It writes `proof/trade-caravan-leg/live-proof.jsonl` (override with
`--out`): one JSON row per gate and step with `step`, `action`,
`evidence` (the read-back), `status` and `ts`, a `crash_restart` row if
it needed one, and a `summary` row. Rows are written as they happen, so
a crash leaves the run so far. `--dry-run` checks the gates and lists
the ten steps without touching the game. The lock file holds the
runner's PID; a stale one is removed, a live one refuses. On every exit
path the run stops the game and display it started (game killed by cwd,
never a bare `pkill`) and removes the lock.

**The crash window.** The owner's machine has a known ~8-minute DF
crash window (SIGABRT; the supervisor reloads). The rehearsal survives
one restart: it records a `crash_restart` row, relaunches and reloads
the save, resumes from step 1 (the reload undid the earlier steps),
and the summary says "one restart
survived". A second crash is a loud failure with the budget named.
`--max-restarts 0` turns it off.

Exit codes: 0 pass, 1 a step failed, 2 a gate failed, 3 the lock is
held. The script is proven offline only (fake games that answer, that
refuse each gate, and that die once and twice); there is no display in
this VM, so it has not been run against a real game.

## Live steps owed (a person with the game must run these)

These are the same ten steps the rehearsal scripts; the numbers here
follow the rehearsal's order (an earlier version of this list skipped
6, which is why the old numbering ran 5 then 7).

Base: a scratch fort with a built depot, a pickable unlocked door-free
path, a caravan that reaches `AtDepot`, and the harness's daemon up.
Read the depot/caravan section before each step.

1. **Request trader.** `trade_request_trader` on the at-depot caravan.
   Expect `ok=true`, `trader_requested=true`; then read the depot until
   `traders_at_depot` is non-empty (the broker walks there). If the flag
   never sets, the field name is wrong — record the real
   `trade_flags` fields and fix `act_trade.lua`.
2. **Move goods.** `trade_move_goods` on two sellable stacks not at the
   depot. Expect `ok=true` and two `BringItemToDepot` ids. Watch the
   goods reach the depot within a game day and check no job is stuck
   suspended. If the jobs never appear, dump `df.global.world.jobs.list`
   before/after and fix the recipe.
3. **Entry.** `trade_enter`. Expect `ok=true` and the screen up. Then
   dump `df.global.game.main_interface.tradegoods` and compare EVERY
   field the helper reads (`has_traders`, `depot_id`, `caravan_entity`,
   `trade_state`, `broker_items`, `trader_items`, counts, selections).
   This is the step that closes or breaks the struct-name guess. Also
   check that a second call is safe, and that an entry attempt while
   another screen is up refuses and leaves no screen behind.
4. **Selection.** `trade_sell` one stack, then `trade_buy` one stack.
   Expect `ok=true` and the screen's selected flags set. Then select by
   hand to a different set and confirm the dump reports it (the confirm
   gate depends on this read being true).
5. **Refused offer.** With a deliberately bad offer (sell nothing, take
   something), `trade_confirm(..., offer_approved=True)`. Expect
   `ok=false` with the game's real reply string named (record it: the
   `Refused*` spelling check happens here), and the screen still up, and
   no goods moved.
6. **Leave.** `trade_leave` with the screen up. Expect `ok=true` and
   `feeds` 1..3; then confirm the focus and that the game's input works
   again (open and close the `q` menu). With no screen up, `trade_leave`
   must succeed as "nothing to close".
7. **Accepted offer.** A small fair trade the broker's appraisal shows
   green. Expect `ok=true`, `trade_reply` read as `TradeAccepted`, and
   the sold ids gone from the depot. Record the exact reply string and
   the depot read-back. Then `trade_enter` again or leave; check the
   screen does not linger and the clock runs.
8. **No-caravan path.** Before any caravan (or after it leaves):
   `trade_enter` must refuse "no caravan at the depot" and never open a
   screen.
9. **No-trader path.** With a caravan at the depot but no trader:
   `trade_enter` must refuse "no trader is at depot" and name
   `trade_request_trader`.

Record each step's raw reads: the rehearsal writes them to
`live-proof.jsonl` beside this file (one row per step, with the
read-back). Replace the verdict line above with the result. Until then
this leg is offline-only.

## Offline items added after the live attempt closed (2026-12-09)

Three pieces were built and tested offline only. No game was started; the
cloud VM has no display and cannot make a fort, so nothing here is live
proof.

### 1. Depot-plan radius refusal — PROVEN OFFLINE, LIVE UNPROVEN

- Proven offline: `placement.find_sites` refuses a radius outside 3..30 and
  a non-integer radius with `ValueError` (never clamps); it reports
  `radius`, `radius_used`, `radius_honored` and `radius_clipped` (side ->
  tiles), including on the `from_pos is None` early return.
  `trading.plan_depot` refuses a radius the finder could not honour: the
  refusal names the radius and the cut sides, `site` stays `None` and
  `buildable` stays `False`. `depot_probe.plan_depot_from_probe` passes the
  radius through. `daemon.DEPOT_PLAN_RADIUS = 20` is what the daemon asks
  for; an unhonoured radius becomes a status naming the radius and the cut
  sides, and the probe is not called. A `no rects` status names the
  searched radius and says nothing beyond it was searched.
- Live unproven: that a 20-tile radius at a real fort's centre is fully
  inside the map (it is a fact about the map, not about the code), and that
  the refusal text reaches a real model turn. Both need a fort.
- Not proven by the tests: that a clipped radius would have hidden a usable
  site; the tests prove the refusal, not the counterfactual.

### 2. Agreement plan presentation — PROVEN OFFLINE, LIVE UNPROVEN

- Proven offline: `trading.agreement_presentation` returns
  `{ready, race, requests, warnings, headline, options, recommendation,
  summary}`; options are `drop_warned_items` (only with warnings),
  `accept_plan`, `request_fewer`, `skip_agreement`, or
  `surface_without_plan` when the plan is `None`; the recommendation is the
  first option; a malformed plan raises `ValueError`; `max_shown` caps the
  headline; the daemon caches it as `agreement_presentation` (a build
  failure journals `trading_error` and presents none); the liaison
  journal line and the Trade snapshot's optional fourth line use it; the
  `/v1/trading` payload carries it.
- Live unproven: that a real liaison meeting reads well to a model, and
  that the option names match what an agent then does. No liaison has met
  the harness.

### 3. `appoint_noble` catalog route — PROVEN OFFLINE, LIVE UNPROVEN

- Proven offline: the action refuses an unknown position, a non-integer
  unit and a missing display **before any key is sent** (the tests assert
  `ui.appoint_noble` was not called); it reads `DF_AGENT_DISPLAY` when no
  `display` is given and an explicit display wins; `ok=False` is a
  `verification` failure carrying the UI's reason; a UI crash is a
  `transport` failure; it is in `ACTIONS`, `__all__`, the catalog notes,
  `ACTION_DEFAULTS`, the typed-id table (`unit`) and the postcondition
  table (`unverifiable`, reasoned). Catalog size re-measured (48,220 full,
  43,088 live) and the cap and pins moved to 48,400 / 43,200.
- Live unproven: the whole action end to end — one appointment through the
  catalog route on a fort with a display. `ui.appoint_noble` underneath it
  was proven live on 2026-11-26 and 2026-12-04; this wrapper was not.

## Finishing pass 2026-12-09 — the six owed items, offline only

No game was started: this VM has no display and cannot embark a fort
(see the live attempt above). Everything below is offline-proven;
nothing is live-proven. The verdict at the top stands.

### What each owed item now has

| # | Owed item | Offline status | Live status |
|---|---|---|---|
| 1 | Trade screen entry, selection, confirm | Built in `0185c7a`, tested. This pass fixed the rehearsal so it can actually drive the real actions (below). | Unproven |
| 2 | Sell the named goods, buy the named goods, verify the quantity after the trade | **New**: `trade_confirm` proves the approved quantities moved both ways from the depot count read-back; the depot probe now reads each stack's size. A short or unreadable count is a named failure. | Unproven |
| 3 | Move goods to and from the depot and the caravan | Fort -> depot hauling (`trade_move_goods`, `0185c7a`), sold goods -> caravan and bought goods -> depot proven by the same post-trade count check. The game's own haulers move bought goods on from the depot; this leg stops at the depot read-back and does not claim a stockpile. | Unproven |
| 4 | Request the trader and walk them to the depot | Flag read-back (`trade_request_trader`); step 3 polls the real parsed depot dump for `traders_at_depot` with a 60 s default. | Unproven |
| 5 | Agreement plan presentation, `appoint_noble` catalog route | Built in `f4b0b73`, tested (`tests/test_trading.py`, `tests/test_appoint_noble_action.py`). | Unproven |
| 6 | Depot-plan radius refusal on a clean base | Code in `f4b0b73`; the parked audit and live geometry are now on this branch at `proof/depot-plan-radius/` (copied, not redone), and `tests/test_trading.py` replays the clean-base r20/r30 geometry as data. | Unproven; state-dependent |

### The action contract (why the one command could not have passed)

The rehearsal's first version was tested against fakes whose results
were friendlier than the real actions: the steps expected a refusal
returned as `ok=False`, `detail["job_ids"]`, `detail["trade_reply"]`,
a probe shaped `{"depot": ...}`, and a screen with `open` /
`broker_selected`. The real actions raise `actions._Fail`, report jobs
in `after["jobs"]` / `detail["jobs"]`, report the reply in
`detail["reply"]`, and the real probe returns the parsed depot dump
(`depots`/`caravans`/`traders_at_depot`) and screen (`is_trade_screen`,
`broker` rows). Step 1 or 8 would have crashed, step 3 would never have
seen the trader, and step 4 would have read no job ids.

Now `Ctx.call` turns a named refusal (`kind` + `reason`) into a
`Refusal` row, `GameDead` stays a crash, and small normalisers accept
both the real and the fake shapes (`depot_view`, `screen_open`,
`selected_rows`, `job_ids`). `tests/test_trade_rehearsal.py` gained a
`TestRealActionContract` class that drives the **real** `actions.trade_*`
functions through steps 1, 2, 3, 4, 8 and 10 (including a short bought
count), so the contract is pinned against the code the script calls.

### Quantity verification, exactly

- `act_trade.lua`'s `probe_depot` now returns `{id, count}` per depot
  item (`getStackSize`, with `dfhack.items.getStackSize` as the
  fallback). A count it cannot read stays `nil`.
- `trade_caravan.effect_verdict(before, after, sell, buy)` compares the
  depot's counts before and after the confirm. For each sold spec the
  count must fall by exactly its approved count; a partly sold stack
  may remain with less (the old check wrongly demanded the whole stack
  vanish). For each bought spec the count must rise by exactly its
  approved count. (2026-12-11: "at least" became "exactly" — an
  over-trade is a verification failure, see below.) A count that is `nil` is a refusal naming the item
  and the side: the quantity is never assumed.
- `trade_confirm` raises a verification failure with the effect rows in
  the refusal's evidence, and on success returns `after["sold"]`,
  `after["bought"]` and `detail["effect"]` so the live row carries the
  numbers.
- Step 10 passes only when `trade_reply == "TradeAccepted"` **and**
  `detail["effect"]["ok"]` is true with a non-empty sold and bought
  side.

### The depot-plan radius refusal on a clean base (item 6)

The parked `track/depot-plan-radius` commit `3a0c441` (proof only) is
now on this branch under `proof/depot-plan-radius/`: its audit, its
geometry script, its live `live-proof.jsonl`, and the scratch starter.
It was copied, not re-run. Its finding, which stands:

- On the clean base (region2-00125-04-01, anchor (93,105), surface
  z 175), r20 returns hilltop rects at z 176 and r30 returns five
  surface rects; all are refused by the wagon probe (open sky, no
  wagon path, no stockpile). No legal depot site exists on that base.
- The r20 refusal the trade-screen-route row saw is therefore
  state-dependent and was not reproduced there. What *is* proven
  offline is the refusal path: `find_sites` refuses a radius outside
  3..30 instead of clamping, reports `radius_honored` /
  `radius_clipped`, and `plan_depot` refuses an unhonoured radius with
  the radius and cut sides named (`f4b0b73`).
- `tests/test_trading.py` now replays the recorded r30 and r20 sites as
  data: `buildable` stays False, `site` stays None, every site's block
  is named (inside, wagon, parking, stockpile), and the radius is
  honoured, so the sites — not a clipped search — are the block.

Decision still open (not built, not hidden): the parked audit's next
step is to escalate the daemon's search from r20 to r30 with
`probe_budget >= 30` when r20 yields no rects. That is a change to what
the daemon searches, not to the refusal, and on the clean base r30
still yields no legal site. Whether to escalate or to keep the single
r20 search and the honest refusal is the owner's call.

### Still not provable without a live game

The list above under "What this does NOT prove" still holds: the
viewscreen struct/field names, the depot-menu key feed, the writability
of the selection arrays, `LEAVESCREEN`, the real `trade_reply`
strings, and the `BringItemToDepot` recipe. This pass adds two:

1. **The stack-size read.** `item:getStackSize()` (or
   `dfhack.items.getStackSize`) is the documented API, but no live game
   has returned a count through `probe_depot`. If both names fail, every
   depot count is `nil`, and the quantity check refuses loudly — a safe
   failure, not a silent trade.
2. **Where bought goods land.** The check requires the bought count to
   rise at the depot. If a real trade places bought goods somewhere
   else first, the accepted offer reads as a failure with
   "bought item #N did not arrive at the depot" and the live run says
   so. That refusal is the probe that answers it.

### The exact command (the live route)

On a Linux machine with a display, a DF 0.47.05 + DFHack tree, and a
save with a fort, one built depot, and a caravan at that depot:

```
.venv/bin/python scripts/rehearse_trade.py --own-display :121 \
    --df-dir third_party/df_47_05 --save <save> \
    --sell-items <ids> --buy-items <ids>
```

Each id may carry a count (`4717:2`). The run writes
`proof/trade-caravan-leg/live-proof.jsonl`; step 10's row carries the
sold and bought count rows under `evidence.effect`. `--dry-run` lists
the ten steps and touches no game. Exit codes: 0 pass, 1 step fail,
2 gate, 3 lock.

### Checks run for this pass

- Focused: **215 passed** (`tests/test_trade_caravan.py` 67,
  `tests/test_trade_rehearsal.py` 44, `tests/test_trading.py` 104); 17
  of those tests are new in this pass, and every new code path fails
  without its change (the quantity cases, the real-action contract,
  and the clean-base replay).
- Full offline suite, CI-style (`DFH_WIKI_DIR=/nonexistent` plus the
  exact `.github/workflows/offline-tests.yml` command): **7960 passed,
  5 skipped, 13 deselected, 1770 subtests, rc 0, 340 s**.
- `ruff check src scripts tests`: clean.

This pass was offline only: no display in the cloud VM, so the command
has not been run against a real game here.

## Live attempt on the owner's machine — 2026-12-09: a fort loaded, no depot

**Result: not a pass.** The rehearsal ran against a real game on this
machine and stopped at the depot gate, because no save here has a built
trade depot (so none can have a caravan at one).

- **Isolation.** The live fort (S2, `gen2-region7-00332-01-15`, display
  `:99`, RPC 5000, pid 875) was never touched. The run used a reflink
  copy of the DF tree at `~/urist-rehearsal/df` (its own
  `dfhack-config/remote-server.json` port 5060, its own `data/save`) and
  `--own-display :121` (Xvfb started and stopped by the run).
- **Command** (from this worktree, with `~/urist/.venv/bin/python`):
  `scripts/rehearse_trade.py --own-display :121 --df-dir
  ~/urist-rehearsal/df --dfhack-port 5060 --save
  gen2-region7-00332-01-15 --sell-items 17,26 --buy-items 24`
  (ids 17, 26, 24 are real items read from this fort: two battle axes
  and an armour stand. No caravan exists, so the buy id is a fort id,
  not a caravan good.)
- **What happened.** Exit 2. All six environment gates passed, the run
  started Xvfb and the game, the RPC answered, the save loaded, the
  fort was verified PAUSED (340-10-18, 28 citizens), and the depot gate
  refused with the probe's own read:
  `no usable trade depot: no trade depot on the map — build one first
  (build_depot) (fort gen2-region7-00332-01-15 at 340-10-18, 28
  citizens, paused; the probe read 0 depot(s), 0 caravan(s), 0
  trader(s) at the depot)`.
- **Rows:** `proof/trade-caravan-leg/live-proof.jsonl` — six `gate`
  passes, the `depot gate` fail row, and the `summary`. Steps 1–10 did
  not run; `TradeAccepted` and the sold/bought rows were not produced.

### No save on this machine has a trade depot

- Every `gamelog.txt` on the machine (S2's DF dir, the owner's
  `~/Games/df-0.47.05` install, and every scratch tree) logs each
  caravan arrival with "The merchants need a trade depot to unload
  their goods." — 45 arrivals in total, 0 depots.
- Both probed saves of the only live fort are copies, loaded on the
  rehearsal display: 340-09-21 (31 citizens) and 340-10-18 (28
  citizens); each read 0 depots and 0 caravans.
- The clean base (`region2-00125-04-01`) refuses every depot site
  (`proof/depot-plan-radius/`).
- So the closest save this machine can offer is a fort with goods but
  no depot, and that is what the run above used.

### Harness bugs found live and fixed here

1. `scripts/rehearse_trade.py::_start_display` opened its Xvfb log
   under `logs/` before creating `logs/`; a fresh worktree (the dir is
   gitignored) died with `FileNotFoundError` before any gate.
2. `trade_caravan._req_list`: Lua's `json.encode` writes an empty table
   as `{}`, so a real probe of a fort with no depot arrived as
   `{"depots": {}}` and the parser called it malformed. An empty dict
   now reads as an empty list; a dict with keys still fails.
3. `check_environment`'s display gate demanded a socket for
   `--own-display :N` — the socket the run itself creates later — so
   the documented command could never pass. With `own_display` it now
   checks for Xvfb instead.
4. `run_rehearsal` built `Ctx` before `game.start()`, so `ctx.actions`
   stayed `None` (step 1 raised `'NoneType' object has no attribute
   'trade_enter'`), and it never called the script's `load_save()`, so
   the steps would have run against the title screen. The run now
   loads the fort after start and re-binds the handles (and again
   after a restart).
5. The doc promises "a gate row is in the result file" for every stage
   that stops the run; a `RehearsalError` reached only the summary. It
   now writes its own gate row — that is the row carrying the depot
   refusal above.

Focused checks after the fixes: **116 passed**
(`tests/test_trade_rehearsal.py` 48, `tests/test_trade_caravan.py`
68); `ruff check src scripts tests` clean. Each fix has a test.

### Still unproven

All ten steps and every item under "What this does NOT prove" above.
No live trade has been performed on this branch; `TradeAccepted` has
not been seen.

## Integration fixes 2026-12-11 — critic round, offline only

Base `1412ef8` plus the owner's dirty patch. No DF, daemon or scratch
stack was started in this pass, so no teardown was needed; nothing was
merged or pushed. The coordinator owns the live rehearsal serially.
Every fix below is offline-proven by the named tests; the Lua has no
interpreter in this VM, so Lua changes are token-pinned only.

- **Depot `inside` is not a gate** (Mikey 2026-12-09): an outdoor
  depot is legal when the wagon path and the other real gates pass;
  `inside`/`outside_tiles` are informational/preference only.
- **Exact counts, no over-trade:** `selection_matches`,
  `effect_verdict` and `_trade_select` require the approved count
  exactly (count-less specs are filled with the screen's own selected
  quantity before the effect check, so the live path is exact
  end-to-end); an empty offer is never ok; the same item on both
  sides refuses; duplicate/negative/bool ids and counts refuse in
  every touched parser (malformed-input tables in the tests).
- **`trade_enter` cleanup/identity:** every failure path (malformed
  read-back, no traders, wrong depot/caravan/`trade_state`,
  already-open wrong-depot screen) leaves no screen up and says so;
  the Lua checks the cursor move, sends `BUILDJOB_DEPOT_TRADE` only
  into a buildjob focus, and cleanup closes any non-`dwarfmode` modal
  the entry feeds raised (never feeding blind on unreadable focus).
- **Lua hardening:** select/move-goods validate side/mode/ids/counts
  and roll back partial writes (selection snapshot; created jobs
  removed via `dfhack.job.removeJob`); `canTrade` failure is
  "unverified", never tradeable; `depot_items` failure errors instead
  of an empty depot; merchants are attributed by `civ_id` only;
  `has_offer`/selected/flags must read as booleans; `translated()`
  reads names inside `pcall`; `request_trader` restores old flags on
  a failed read-back; confirm refuses an empty/unreadable selection
  before feeding the key.
- **Actions:** one `_trade_raise` sanitiser (Lua `kind` can only be
  precondition/verification); `broker_only` must be a bool and reads
  back exactly; move-goods job ids must be unique and match the
  specs; `trade_leave` requires a boolean `is_trade_screen`;
  `appoint_noble` rejects float/negative/bool unit ids (no `int()`
  truncation).
- **R2-23 rewind drop:** any backward fort clock is a rewind (even
  with no diary/season voids) and drops every timeline cache,
  including `_depot_plan_at`/`_farm_plan_at`/`_item_values_at`,
  `_last_full_state`, `_last_http_snapshot`, `_season_start` and the
  server `spatial_cache` (in place). OPEN pending live proof.
- **Radius/agreement:** `plan_depot` radius must be an int 3..30 with
  a consistent honored/clipped report; the daemon returns the real
  refusal instead of hardcoding `radius_honored=True`;
  `agreement_presentation` validates warnings/want/items and is built
  even without a buy list (`surface_without_plan`).
- **Scoring/diary:** malformed log entries cannot crash
  `milestones_from_log` (R3-P2-5 stays OPEN pending live proof: no
  run has farmed or traded); the diary journal row no longer
  duplicates the validator error.
- **Endpoint tests:** `GET /v1/trading` serves
  `agreement_presentation`; `trade_request_trader`/`trade_enter`/
  `trade_leave`/`trade_confirm` (unapproved) and `appoint_noble`
  (float unit) have real in-process HTTP route tests.
- **Rehearsal sequence:** the trader and goods-arrival waits run with
  the clock running (re-paused after, `--goods-wait-s`); step 4
  waits until the depot read-back lists the goods; the refused offer
  runs before the sell selection with the whole buy list, so the
  game — not a harness selection mismatch — refuses; select steps
  select ALL named goods; step 10 re-enters and re-selects; a crash
  restart resumes from step 1, the `crash_restart` pass row is
  written only after the restart/reload, the interrupted row is not
  a fail, and the summary (always last) passes only on a clean sheet
  including cleanup.

Checks: full offline suite, exact AGENTS invocation with
`DFH_WIKI_DIR=/nonexistent`: **7997 passed, 2 skipped, 13 deselected,
1770 subtests, 366.59 s**; `ruff check src scripts tests` clean.

### Live proof still owed (coordinator, serially)

Everything above that touches the game: a real caravan at a depot;
trader arrival and goods hauling with the clock running; enter
identity/focus/cursor behaviour; selection counts and rollback;
the game's own refusal reply; an accepted trade with exact
quantities both ways; the Lua struct fields (`has_offer`, merchant
`civ_id`, selected flags), the `removeJob` rollback and the focus
strings; `appoint_noble` through the catalog route; the rewind cache
drop and radius/agreement presentation in a live daemon/liaison.
Until that run passes, this leg is offline-only and R2-23/R3-P2-5
stay open.
