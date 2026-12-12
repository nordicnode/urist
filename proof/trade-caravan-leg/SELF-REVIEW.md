# SELF-REVIEW — caravan leg

## Live attempt (2026-12-09): no fort, so no live proof

The game runs in this container (DF 0.47.05 + DFHack 0.47.05-r8,
`PRINT_MODE:TEXT`, RPC live, a 33x33 world generated), but an X display
cannot start and `embark.py` needs xdotool against a DF window, so no
fort could be embarked. Detail and the exact errors: `PROOF.md`, "Live attempt".
Consequence: every trade action is still offline-only. The next person
should run the ten steps on a host with a display (or bring a fort save
here and load it with DFHack's `load-save`).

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
   by an empty offer (it is not: since 2026-12-11 an empty offer is
   refused by `selection_matches` itself, before any key feed).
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

## Integration fixes 2026-12-11 (critic round)

Offline only; no DF/daemon/scratch was started, nothing merged or
pushed. Reviewer focus, in order:

1. **`act_trade.lua` rollback paths are unproven.** Select restores a
   selection snapshot and move-goods removes created jobs with
   `dfhack.job.removeJob`; neither has run against the game, and
   there is no Lua interpreter in this VM — the tests pin the tokens,
   not the behaviour. Same for merchant `civ_id` attribution,
   `has_offer` as a boolean, and the enter cleanup closing any
   non-`dwarfmode` modal.
2. **Exact counts cut both ways.** An over-trade now fails
   verification after the game already traded; that is the honest
   report (the goods moved), but a live run should confirm the
   game's own counts move exactly as approved, or every fair trade
   reads as a failure.
3. **The rehearsal now unpauses the clock** for the trader/goods
   waits. On a fort where unpausing is dangerous (siege, mood), the
   wait is the risk; the re-pause is in a `finally`, and a failed
   re-pause fails the step loudly.
4. **R2-23/R3-P2-5 are offline-closed only.** HANDOVER now says so;
   they close when a live rewind drops the caches and a live run
   earns first-farm/first-trade.

## Live pass 2026-12-12 (pre-push self-review)

Ten steps pass live (PROOF verdict). Reviewer focus now: (1)
`trade_confirm`'s dialog feed — SELECT is sent only when the reply
is still Welcome after a settle; with DFHack's confirm plugin
disabled the reply moves first and no SELECT is fed. The residual
risk is a stuck-Welcome screen with no dialog, where SELECT would
toggle the cursor row and the confirm then fails verification by
name; no trade is made. (2) Partial-stack trades fail the effect
proof by name (ownership flip only proves whole stacks); the
selection/confirm path still allows a count, so a partial trade
would execute in game and then report verification failure — the
agent must not retry it blind. (3) `trade_leave` clears selections
(DFHack trade-cancel dialog otherwise blocks Esc); leaving
discards the selection, as in the game. (4) Settle unpauses the
game for up to 5 s per screen transition and restores the prior
pause state; announcement auto-pauses are re-unpaused inside the
settle. (5) Catalog pins re-measured after rebase (live 46,929 /
pin 47,000).
