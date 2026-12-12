# PROOF — R2-27 history event producers (birth/mood/siege/trade/liaison)

Branch `track/r2-27-producers` off main `42849fe` (R2-27 causal
merge). VM only; main fort Zokunthob (:99/5000/8766) never
touched by this track (at teardown check 8766 was listening
under a new daemon pid and 5000 was not — a main-stack restart
outside this track; scratch teardown verified only its own
recorded pids). Clean-machine clone untouched. No
merge/push/deploy.

Verdict: R2-27 producers landed for every kind the bus/journal
already carries. Remainder: live staging of birth/siege/trade/
liaison themselves (no caravan/siege/birth on a clean-base
scratch in tractable time; pinned offline on live-grounded
shapes), and any cause the record does not show stays
uninvented. R2-27 closable pending coordinator gate on that
basis, or stays open for the staging remainder — coordinator's
call.

## What landed

In `Daemon._season_bus_events` / new `_season_journal_events`
(daemon.py), wired into `_build_season_record`:

- `mood`: bus `strange_mood` → mood, `dwarf_id` → `unit_id`,
  `dwarf_name` → `dwarf`, detail from mood_type/stage/note
  ("Fey announced" live). Mood announcements do NOT also map
  (the diff owns mood starts; no double record).
- `birth`: a baby `citizen_new` (profession "Dwarven Baby") →
  birth instead of arrival, baby as the unit (causal identity);
  a `BIRTH_CITIZEN` report → birth when no baby diff covers it
  (daemon-down case). `BIRTH_ANIMAL` never maps; the untyped
  fallback requires the live citizen phrasing ("has given birth
  to a girl/boy"), so an animal birth cannot slip in.
- `siege`: eventful `invasion` → siege, detail
  "invasion: GOBLIN" from args; a siege-prose report (no game
  siege type exists, enum dumped live 2026-12-03) → siege only
  when no invasion event within a day already covers it.
- `liaison`: `LIAISON_ARRIVAL` / `TRADE_DIPLOMAT_ARRIVAL` /
  `DIPLOMAT_ARRIVAL` reports → liaison; untyped fallback is the
  live "outpost liaison … has arrived" phrasing. (The journal
  `liaison_meeting` row carries no tick/year, so it cannot be
  placed in a season — the arrival report is the producer.)
- `trade`: journaled ok `trade_confirm` decision → trade
  (ok is the game's read-back; a refused offer is not a trade,
  another year's is not this season's). No caravan id is
  journaled, so caravan→trade links by sequence, never by an
  invented identity.
- One happening, one event: birth announcement within 2 days
  of a recorded baby birth dropped; siege report within 1 day
  of an invasion dropped. Typed/identity event wins.
- `docs/HISTORY.md`: producers paragraph replaces the
  "nothing records them" remainder.
- Tests: `test_boundary_record_producers_birth_mood_siege_
  liaison_trade` — all five kinds in one boundary record with
  identity, dedup legs, animal-birth/caravan-report/mood-report
  negatives, malformed rows (bool tick, non-string text,
  list announcement_type, wrong year), refused/other-year
  trade negatives, and the mood→completion causal link over
  the produced record. Shapes live-grounded (strange_mood
  fields, invasion args, birth/liaison phrasings from the
  day-events corpus).

## Live proof — scratch :98 / RPC 5001 / daemon 8770

Stack recorded (`scratch/r2-27-producers/stack.json` in the
main checkout: daemon 32705, DF 32662, Xvfb 32648), save
`r227p-clean` copied from saves-clean. Probe: `probe.py` here.
Stronger causal rules live-proved, not just precondition:

- Loaded paused: 125-04-01, tick 101323, citizens 7, drink 38.
  Causal empty before any record. Baseline window 60 s (rule,
  0 actions).
- Live mood enum read: 0 Fey … 7 Berserk. Forced Fey mood on
  unit 5407 (äs Oslanlumash) via Lua while paused; the real
  poll diff fired bus `strange_mood` tick 101802
  {dwarf_id 5407, mood_type Fey, stage announced}.
- Cleared mood + removed the mood job + thirst_timer 30000
  (clearing alone left the dwarf on the mood job: first run
  420 s, no completion). Real `job_completed` Drink2 by 5407
  tick 102498; a real thirst distress (tick 101913, "thirst
  timer 30111") also fired.
- Run-end partial Summer 125, tick_end 102747: 34 arrivals,
  6 completions, 2 deaths, **1 mood**, 3 distress. Restarted
  daemon `causal=1` count 4, including the stronger rules:
  `mood_outcome` same_unit gap 696 (mood 101802 → Drink2
  completion 102498, unit 5407 both ends, detail
  "Fey announced") and `need_relieved` same_unit gap 585
  (thirst distress → Drink2). Endpoints verbatim in record,
  gaps exact, filters narrow, bad combos 400. **PASS.**

Teardown: recorded daemon pid already gone (stopped by
probe); teardown verified restarted daemon 33101 as this
stack's port listener and SIGTERMed it, DF 32662 SIGKILLed,
Xvfb 32648 SIGTERM; stack DOWN, `check` rc 0, ports
5001/8770 free.

## Suite / ruff / self-review

Offline suite (exact AGENTS.md invocation, PYTHONPATH at the
worktree src): **8499 passed, 2 skipped, 13 deselected, 1941
subtests; 8 failed, all
`test_install_supervisor.py::TestInstallSupervisorStep2`** —
the known worktree-environment failures (pass in the main
checkout, verified by prior tracks). Ruff clean (daemon, test_daemon,
probe).

Pre-push self-review of the full diff done before commit:
report classification is type-first with malformed types
falling to prose only (never a raise, never an animal birth);
identity fields validated int-not-bool ≥0 as before; dedup
windows bounded and documented; trade reads only ok
trade_confirm in tick+year range; docs match code; new
producers have offline tests on live shapes plus the live
mood leg, not only the probe.
