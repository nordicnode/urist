# PROOF — R2-31 observations channel + R2-32 step-11 remainder

Branch `track/r2-31-r2-32` off `origin/main` `b5a0301`.
VM only; live fort untouched (manual stack 8766/5000 and the
benchmark scratch both left alone). Scratch stack :186 /
DF RPC 5086 / daemon HTTP 8866, df_dir
`scratch/r2-31-r2-32/df` in the main checkout, state
`scratch/r2-31-r2-32/state`, recorded in
`scratch/r2-31-r2-32/stack.json`. Probe: `probe.py` here.

## R2-31 — R10 observations channel (design pass + build)

Audit: observations were distress-only by construction.
`read_day_events` had no branch for typed bus beats
(strange_mood, caravan, invasion, crime, punishment, mandate,
flood), so they never reached the diary feed; journal beats
were invisible too — `flood_detected/cleared` rows carried
absolute ticks and `liaison_meeting` rows no tick, so the
diary's year-local day filter could never place them.

Design (docs/DIARY.md): a story beat is game-originated,
edge-triggered, named-actor or fort-level. Typed bus beats ->
`day_events.story_beats` sentences rendered "Noted: ...";
journal beats (liaison, flood detected/cleared, world
announcement game-text only) -> daily-summary observations
beside distress. Excluded: harness ops, job completions,
stock_low/distress/arrivals/deaths/threat (already rendered),
season_change. Beat-only day lifts the quiet-day cap and
counts in has_events. Malformed payloads degrade to generic
sentences (malformed table in tests/test_story_beats.py).
Daemon journal stamps fixed to year-local tick + year.
Mood announcement echo deduped against the typed beat
(found live, below).

Live scratch proof (gen2-region6-01050-0-01051-02-19,
1051-03-01, 17 citizens, paused load verified):

- Forced Secretive mood (DFHack `strangemood -force`, the
  documented synthetic route under 20 citizens) ->
  poller bus event evt-16 `strange_mood` tick 67924 year
  1051, dwarf Rakust Alnistun (10164), mood_type Secretive.
- `read_day_events` on the scratch bus: story_beats =
  ["Rakust Alnistun was taken by a strange mood
  (Secretive)."], has_events True.
- Full `build_diary_feed` from scratch state: story_beats
  as above; observations = ["3 dwarves were in distress,
  all starving.", "Rakust Alnistun, Armorer withdraws from
  society..."] — distress and journal beat side by side;
  prompt carries the Noted lines. The announcement echo
  beside the typed beat is now deduped in the prompt.

Verdict: R2-31 CLOSABLE.

## R2-32 — step-11 remainder

- Use-case enumeration: docs/USE_CASES.md — 14 cases
  (threat, starvation, mood spiral, siege, trade, strange
  mood, forgotten beast, flooding, tantrum spiral, death
  investigation, migrant wave, mandate, hospital, fort
  fallen), each detection/read/route/verify/proof.
  Forgotten beast, mood-spiral recovery, hospital chain,
  natural siege honestly UNVERIFIED.
- dfkit scorecard: docs/EVALUATION.md scored
  See/Target/Act/Verify per system (0-4, proof-cited, no
  axis 0-1; hospital + knowledge Act = 2 frontier).
- Meeting read quality, live scratch: real focus
  `dwarfmode/Default`, depot False, leader_available True,
  season Spring, next caravan elf. One real planner tick
  populated the trading cache; `/v1/trading` agreement
  presentation reads clean: headline "trade agreement with
  the elf caravan: request 2 item(s) — cloth, wood; 2
  warning(s)", options drop_warned_items / accept_plan /
  request_fewer / skip_agreement with reasons,
  recommendation drop_warned_items. Snapshot trade line:
  "Trade: no depot. Build one: wagon-accessible, near the
  stockpiles. no caravan. broker: none appointed."
  `describe_liaison_meeting` on the real focus honestly
  returns no-meeting with the focus named.
- Honest limit: no liaison was present on this fort/season,
  so a live in-meeting read remains unproven. R2-32 stays
  OPEN for that plus the UNVERIFIED use cases.

## Suite / ruff / teardown

- Offline suite (exact AGENTS invocation): 9291 passed, 2 skipped, 13 deselected, 1973 subtests (final code; one comment-only edit after).
- Ruff clean on touched files.
- Teardown: `teardown_scratch.py teardown` rc=0 — daemon
  18613 SIGTERM graceful, DF 18448 SIGKILLed, Xvfb 18093
  SIGTERM; stack DOWN, all pids gone, ports free.
