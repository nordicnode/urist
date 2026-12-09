# SELF-REVIEW — caravan leg

## What a reviewer should look at first

1. **`lua/act_trade.lua` cannot be tested here.** Every struct and field
   name is from df-structures 0.47.05 / the DFHack source. Treat the Lua
   as a design document until the live steps in PROOF.md run. The Python
   tests check that the names are present and consistent, not that the
   game accepts them.
2. **`trade_enter`'s key feed is the weakest guess.** Cursor to depot
   centre, `BUILDJOB`, `BUILDJOB_DEPOT_TRADE`. If the depot menu needs a
   different first key, the action fails as "the trade screen did not
   open" and closes the screen — safe, but the leg is dead until fixed
   live.
3. **`trade_confirm` is the only irreversible action.** Its gate is
   three-fold: `offer_approved is True`, exact selection match, then the
   game's reply AND the depot effect. Check the gate is not bypassable
   by an empty offer (it is not: an empty selection matches an empty
   approval and the game answers `EmptyTrade`, which is a refusal).
4. **The catalog grew.** `CATALOG_MAX_CHARS` 43,600 -> 47,000 and the
   live pin 37,700 -> 41,000, both re-measured (46,902 / 40,947) with a
   comment. This is a real prompt-cost increase for the driver; trimming
   the seven NOTES entries is the cheapest way to get some of it back.

## Deliberate limits

- No `offer` / `seize` / `gift` action. The harness's standing rule
  holds: it never gifts and never seizes.
- Selection is per stack, not per item inside a container (the game's
  own unit of trade).
- `trade_move_goods` reports "marked for hauling", not "at the depot".
  Any caller that needs the goods there must re-read the depot.
- No planner rule emits these actions yet: the agent can call them
  through the catalog route, and the planner's existing trade decisions
  are unchanged. Wiring a "caravan at depot -> trade" rule needs the
  live proof and the offer presentation that the owner parked.

## Missing tests (known)

- Every trade postcondition check is `unverifiable`: the observe state
  carries no trade screen, no depot trade flags and no per-item depot
  stock. A state-side check (depot contents per item) is the real fix;
  until then only the action's own read-back guards a trade.

- No test drives `_trade_op` against a malformed *helper* payload for the
  select/confirm ops (the parse layer is tested directly instead).
- `_read_section` for the move-goods job check is mocked; its real
  section shape is covered by the observe tests elsewhere.
