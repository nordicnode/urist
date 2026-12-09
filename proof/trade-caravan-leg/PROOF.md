# PROOF — caravan leg: request-trader, move-goods, enter, select, buy, sell, confirm

## Verdict: IMPLEMENTED + OFFLINE-TESTED. LIVE PROOF NOT DONE (owed).

First written on a machine with no game; the live attempt on 2026-12-09
reached a running game but not a fort (see "Live attempt" below). No
trade action has been exercised against a game. Every game-facing claim
below is a design statement plus an offline test; the live steps that
would prove it are listed at the end. Do not merge this on the strength
of this file alone.

A Dwarf Fortress 0.47.05 + DFHack 0.47.05-r8 instance was started for
the live attempt (headless, `PRINT_MODE:TEXT`, RPC on 5000) and stopped
again; no daemon/scratch stack was left running (AGENTS.md
scratch-stack rule, clause 3).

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

- 60 tests in `tests/test_trade_caravan.py`:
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
the save, resumes at `trade_enter`, and the summary says "one restart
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
