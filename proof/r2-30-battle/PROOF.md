# PROOF — R2-30 battle play-by-play persistence

Branch: `track/r2-30-battle`, base main `3791784`. Worktree:
`~/workspace/urist-worktrees/r2-30-battle`. Do NOT
merge/push main/deploy — coordinator gates. Main fort
Zokunthob (:99/5000/8766) never touched; scratch only.

## Gap

Zokunthob fell 2026-12-12 to a 28-undead siege and the
play-by-play was reconstructed by hand: spawn was a bus
event, tier lived in planner reason strings, shelter steps
were decision rows, deaths were Store rows, fall was a
`game_over` row. Nothing replayed a siege from records.

## Fix

- `battle.BattleTracker`: change-only observer over
  `military.assess_threat` — `battle_spawn` per new hostile
  (race/pos/distance), `battle_tier` on tier change
  (prev tier/count/nearest), `battle_hostile_gone` (honest:
  died/left/captured indistinguishable), `battle_clear`,
  `battle_fort_fall` (last citizen dies with hostiles up;
  `game_over` stays authoritative). Deterministic dedupe
  key `year:tick:kind:unit-or-tier`; seeds from persisted
  events at/before the fort clock (restart mid-siege
  re-spawns nothing, rewind reseeds, void-future rows never
  replay).
- Daemon observes at planner-tick start AND on every poller
  paused collect (`EventPoller.on_state`, lock-guarded) —
  planner ticks alone left a ~38k-tick gap before gone/clear
  landed in an early live run.
- Journal: `log_battle_event` (dedupe by key),
  `battle_events`, `battle_play_by_play` merging battle
  rows + shelter decisions (`threat:shelter_*`/`threat:seal:*`)
  + Store deaths (absolute ticks reduced to year/year_tick).
  Deaths/shelter are not re-recorded — one happening, one
  record.
- `GET /v1/history?battle=1` (year/limit filters; ambiguous
  combos 400). Season records gain `battle`/`shelter`
  events via `_season_journal_events` (LP-24 voiding
  covers rewind). Docs: `docs/HISTORY.md` battle section.

## Tests

- `tests/test_battle.py` 14 passed: spawn/tier/gone/clear
  sequence, fort-fall once + tier-not-none mid-siege,
  seed restart/rewind, malformed assessment table, journal
  dedupe + replay merge + rewind bound, corrupt row skipped,
  daemon observe + season producer, offline route test.
- Full offline suite (AGENTS.md invocation): 8538 passed, 2 skipped, 8 failed — all 8 test_install_supervisor worktree-environmental (exit 7 live-save pointer preflight; pass in main checkout per prior tracks).
- Ruff clean on all touched files.
- Pre-push self-review: untrusted assessment/journal/route
  inputs validated (malformed tables), corrupt rows skipped
  not guessed, no duplicated recording of deaths/shelter,
  route has offline test. One finding fixed during review:
  planner-tick-only observation was too sparse — poller
  hook added and live-reproved.

## Live proof (scratch :113 / RPC 5013 / HTTP 8798 recorded)

Clean base `r230-clean` 125-04-01 tick 101323, 7 citizens,
drink 38, paused. Disclosed staging: clean base has no
siege, so 3 real units created at far floor tile
(0,188,179), 109 tiles out, via `modtools/create-unit`,
flagged `active_invader` (the units.lua hostile
classifier) — real units in the real collect, real planner
ticks, real shelter decisions (`probe.py`, PASS):

- `battle=1` before staging: count 0.
- Spawn leg tick 101323: 3x `battle_spawn` human tier far
  (nearest 105), `battle_tier` none->far, shelter decisions
  `threat:shelter_alert` + `threat:shelter_burrow` +
  `threat:shelter_route:dig_stairs` in the same replay.
- Teleport near (`dfhack.units.teleport`, 12 tiles):
  `battle_tier` far->near tick 101810, plus
  `threat:shelter_route:dig_upstairs`; a Store death
  (tick 101526) merged into the replay in order.
- Remove invaders: 3x `battle_hostile_gone` +
  `battle_clear` + `battle_tier` near->none tick 139856.
- Bad combos (`battle=`, `battle=yes`, `+q=`, `+causal=1`,
  `+kind=`) all 400; `year=999` count 0; `year=125` full.
- Daemon stop wrote partial season record 125-summer:
  events battle 5, shelter 4, death 1 (record tick_end
  precedes the clear leg).

Not live-proved: `battle_fort_fall` (would require wiping
the scratch fort; pinned offline + tier/citizen logic
shared with the live legs). Staging notes: create-unit
bracket lists are separate argv tokens; map-edge tiles at
citizen z are open sky and refused; several scratch DF
crashes under VM memory pressure (other tracks' stacks)
before the passing run — no harness code implicated.

Teardown verified: daemon pid 5584 already gone (probe
stopped it), DF pid 5546 SIGKILLed, Xvfb pid 5532 SIGTERM
exited, stack DOWN, `check` exit 0, ports 5013/8798 free,
:113 socket gone.
