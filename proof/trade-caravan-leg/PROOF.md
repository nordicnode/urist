# PROOF — caravan leg: request-trader, move-goods, enter, select, buy, sell, confirm

## Verdict: IMPLEMENTED + OFFLINE-TESTED. LIVE PROOF NOT DONE (owed).

This branch was built on a machine with no Dwarf Fortress and no DFHack
game. Nothing in it has been run against the game. Every game-facing
claim below is a design statement plus an offline test; the live steps
that would prove it are listed at the end. Do not merge this on the
strength of this file alone.

No scratch stack was started for this track, so there is no stack to
tear down (AGENTS.md scratch-stack rule, clause 3).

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

## Live steps owed (a person with the game must run these)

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
7. **Leave.** `trade_leave` with the screen up. Expect `ok=true` and
   `feeds` 1..3; then confirm the focus and that the game's input works
   again (open and close the `q` menu). With no screen up, `trade_leave`
   must succeed as "nothing to close".
8. **Accepted offer.** A small fair trade the broker's appraisal shows
   green. Expect `ok=true`, `trade_reply` read as `TradeAccepted`, and
   the sold ids gone from the depot. Record the exact reply string and
   the depot read-back. Then `trade_enter` again or leave; check the
   screen does not linger and the clock runs.
9. **No-caravan path.** Before any caravan (or after it leaves):
   `trade_enter` must refuse "no caravan at the depot" and never open a
   screen.
10. **No-trader path.** With a caravan at the depot but no trader:
   `trade_enter` must refuse "no trader is at depot" and name
   `trade_request_trader`.

Record each step's raw reads in `live-proof.jsonl` beside this file and
replace the verdict line above with the result. Until then this leg is
offline-only.
