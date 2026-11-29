# R2-5 integration: trade-screen route

Track branch: `track/r2-5-trade-screen`. New files only:
`src/dfagent_harness/trade_screen.py`, `tests/test_trade_screen.py`,
this file. No shared file was edited. The coordinator does the
wiring below at merge time.

(Note: the worktree-root `INTEGRATION.md` already exists — it is
R2-1's note, merged as 95845d1. This is the separate R2-5 note;
the R2-1 file was not touched.)

## What the module is

Pure logic, zero harness imports, no I/O. It is the investigation
(TRADING.md §10.1) plus the route's pure half:

- `is_trade_screen` / `classify_trade_focus` — detect and name the
  trade screen from the focus string (`tradegoods/*`).
- `describe_caravan` / `parse_caravan_dump` — name a caravan from
  a dump record (the fields DFHack's `caravan.lua` uses).
- `CARAVAN_DUMP_LUA` / `TRADE_SCREEN_DUMP_LUA` — the embedded Lua
  probes (step 2 of the investigation), with the pure parsers
  `parse_caravan_dump` / `parse_trade_screen_dump`.
- `elf_offer_allowed` / `sellable` — the elf filter (TRADING.md
  §2.5) and the never-sell / mandate filter (§5.3, §11).
- `profit_verdict` — the merchant-profit colour rule (§2.3).
- `route_for` — the route decision: `not_trade_screen`,
  `refuse`, `human_confirm`, `execute`.
- `describe_trade_screen` — the one-line screen state for the
  journal / refusal.

## Wiring point 1: caravan detection (the event half)

`observe.py::collect` — add a `caravans` section. Once per
collect, run `trade_screen.CARAVAN_DUMP_LUA` via
`run_lua_json` (the same call pattern `dialogs.py` uses for
its probes) and pass the result through
`trade_screen.parse_caravan_dump`. An empty list is a valid
result (no caravans). A dump failure is a collect error, not
a silent empty list. The section carries the
`describe_caravan` dicts (id, race, civ_name, state,
days_remaining, flags, summary).

`events.py` — derive a caravan arrival event from the
`caravans` section the way other events are derived from
collects: a caravan whose state becomes `at_depot` (and was
not `at_depot` on the previous collect) fires the existing
`caravan` briefing in `briefings.py` (it exists but has never
fired — there was no detection). A caravan whose state
becomes `leaving` fires a departure note. Do NOT invent a
bypass event from this section alone: a bypass (no depot / no
wagon path) is a different detection (TRADING.md §8.2) and
needs its own probe.

## Wiring point 2: the trade-screen refusal, with a name

`dialogs.py::advance` — when the blocking focus is a trade
screen, the refusal stays a refusal (the screen is
game-committing), but it should now name the state instead
of only the focus string: call
`trade_screen.describe_trade_screen(focus, caravan)` where
`caravan` is the at-depot caravan from the collect (or None),
and include its return in the failure dict (e.g. a
`"trade_state"` field alongside `blocked_by` and `reason`).
`route_for` is the decision behind it: call it with the
focus, the caravan, and the agent's offer-approval state, and
return its `action`/`reason`. Do NOT add `tradegoods` to the
dialog allowlist as dismissable — closing the trade screen
without trading is not the same as dismissing it, and the
screen must stay refused until the execute path is proven.

## Wiring point 3: the execute path (AFTER the live probe only)

A new daemon action (e.g. `trade` in `actions.py`, or a
`trade_screen` step in `planner.py` — the coordinator's call
on placement) that runs ONLY when `route_for` returns
`"execute"`: the caravan is at the depot, the agent approved
a named offer, and `programmatic_route_proven` is True. It
feeds `route_for`'s `feed_keys` and logs the full offer
before and after feeding. `programmatic_route_proven` must
be a real flag the coordinator sets after the live probe
below — never default it to True, never infer it from the
screen being open. Until then, `route_for` returns
`"human_confirm"` for approved offers, and the harness
prepares everything up to the screen and hands the final
confirm to a human.

## Live probe (step 2 of the investigation) — coordinator's job

The track could not run this (offline-only; the live game
serializes under the coordinator). Prerequisites, in order
(TRADING.md §9 phases 1-2): a depot exists on the scratch
fort and a caravan is at it. Then, with the game paused:

1. Run `CARAVAN_DUMP_LUA` via `run_lua_json` and parse it
   with `parse_caravan_dump`. Confirm the dumped caravan
   matches the caravan actually at the depot (race, civ,
   state `at_depot`).
2. Settle the `time_remaining` divisor conflict (module
   docstring, step 2): the dumped `time_remaining` against
   the known arrival/departure window. caravan.lua prints
   `time_remaining / 120` as days; TRADING.md §2.1 says
   30,000-40,000 ticks is 25-33 days (1200 ticks/day). Record
   which divisor is right and fix `TICKS_PER_DAY` (or the
   dump) to match — do not leave both in the code.
3. Open the trade screen and run `TRADE_SCREEN_DUMP_LUA`.
   Record the full `fields` list (key + type per field) in
   the coordinator log. That list is the answer to whether
   the selection and confirm are writable fields.
4. If the fields show a writable selection/confirm, test the
   feed: `gui.simulateInput(vs, "TRADE_TRADE")` on a
   deliberately losing offer (or on an empty selection, if
   the screen allows it) and record whether the screen
   responds, what changes, and whether the game state moves.
   Only if the feed demonstrably executes (or demonstrably
   refuses) the trade may `programmatic_route_proven` be set.
   If the feed does nothing, or the selection exists only as
   UI state, record exactly what was tried and what blocked
   it — step 4 (human confirm) is then the route, and it is
   stated plainly, not worked around with keystrokes.

## What the live proof must cover (R2-5's bar)

- A caravan arrives at the scratch fort's depot and the
  harness reports it with race, civilization and days
  remaining (wiring point 1, live).
- The trade screen opens and `dialogs.advance` (via wiring
  point 2) refuses it by name with the trade state attached,
  and does NOT dismiss it.
- The probe in step 2 above is run and its findings are
  recorded: either the feed route is proven and wiring
  point 3 is built, or step 4 is declared with the evidence
  of what was tried.

## Notes for the coordinator

- The elf filter fails closed on unknown materials (an
  unmapped material is refused, never guessed safe). If the
  offer builder's normalizer maps a game material to a token
  the module does not know, the trade will refuse it with an
  explicit reason — that is the design, not a bug. Extend
  `ELF_ALLOWED_TOKENS` / `ELF_BANNED_TOKENS` only from
  TRADING.md §2.5, not by guessing.
- `describe_caravan` reports `days_remaining` as
  `time_remaining // 1200` (the wiki figure). If the probe
  (step 2.2 above) proves caravan.lua's `/120` right, the
  constant changes — the parser and the dump do not.
- The module never touches the `TRADE_SEIZE` key except to
  refuse it by name. `route_for` refuses a seize on every
  path, including with an approved offer and a proven route.
