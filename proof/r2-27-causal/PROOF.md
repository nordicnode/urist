# PROOF — R2-27 causal linking (first slice)

Branch `track/r2-27-causal` off main `dc02ad1` (R2-27 retrieval
merge, verified HEAD). VM only; main fort Zokunthob
(:99/5000/8766) never touched — both ports still listening
after teardown. Clean-machine clone untouched. No
merge/push/deploy.

Verdict: R2-27 stays OPEN. Seasonal + yearly summaries and
general retrieval landed earlier; this slice lands causal
linking over the events the record actually carries. Remainder:
producers for `birth`/`mood`/`siege`/`trade`/`liaison` history
events (linkable when recorded, nothing records them yet), and
any cause the record does not show stays uninvented.

## What landed

- `history.causal_links(state_dir, year=, season=, kind=,
  dwarf=, limit=)` — derived at query time across every season
  record (never persisted; rewind-voided records void their
  links), events flattened onto one absolute (year, year_tick)
  timeline so links cross season/year boundaries. Rules, each
  linking an effect to the NEAREST satisfying predecessor:
  `distress_preceded_death` (same unit, ≤1 season),
  `need_relieved` (same unit, distress detail naming
  thirst/hunger/sleepiness → matching Drink2/Eat/Sleep
  completion ≤7 days; a thirsty dwarf finishing a bed is not
  relief), `mood_outcome` (same unit → completion/cancellation
  ≤1 season), `caravan_visit_outcome` (caravan → trade/departure
  ≤1 season, same `caravan_id` when recorded else sequence),
  `death_during_siege_window` (≤14 days, `temporal_only`
  candidate, never asserted), `same_unit_later`
  (arrival/birth → that unit's distress/death/departure ≤1 year,
  `precondition`). Every link carries relation, strength
  (`same_unit`/`same_caravan`/`sequence`/`precondition`/
  `temporal_only`), basis, tick_gap, and full cause/effect refs.
  Unprovable identity (named cause, id-only effect) never links.
- `GET /v1/history?causal=1` → `{"links", "count"}`;
  year/season/kind/dwarf/limit narrow the effect; `causal` with
  `q`/`summary`, a bad causal value, or a bad kind is 400.
- Root-cause identity fixes in `Daemon._season_bus_events`,
  without which causal linking had nothing to link: completion
  `worker_id` → `unit_id` (live job_completed shape; previously
  dropped), caravan `id` → `caravan_id` (new validated event
  key), `citizen_new` → `arrival` (migrants previously had no
  arrival event; only non-citizen `new_arrival` mapped), and a
  bus event stamped with another year no longer lands in this
  year's record (bus ticks are year_ticks). Bool/negative ids
  rejected.
- `docs/HISTORY.md`: causal section; remainder named.
- Tests: `TestCausalLinks` (4: cross-year links + nearest-cause
  + evidence, no-identity-no-link, sequence caravan + name
  identity, filters/limit/malformed), server route legs (empty,
  positive link, kind+dwarf narrowing, five 400s), daemon
  boundary fixture extended (citizen_new arrival, worker_id
  completion, caravan_id, wrong-year exclusion) with
  live-grounded shapes.

## Live proof — scratch :98 / RPC 5001 / daemon 8770

Stack recorded (`scratch/r2-27-causal/stack.json` in the main
checkout: daemon 26421, DF 26381, Xvfb 26362), save
`r227c-clean` copied from saves-clean. Probe: `probe.py` here.

- Loaded paused: date 125-04-01, tick 101323, citizens 7,
  drink 38. `GET /v1/history?causal=1` → 200, count 0.
- Loop resumed 150 s, paused, resumed 30 s, paused (rule
  decider, 0 actions; second window's collect covers the first
  window's events in the run-end record). Live read citizens 7,
  drink 33, date 125-04-02. Daemon stopped: run-end partial
  `125-summer.json`, tick_end 102691, events 32 arrivals,
  5 completions, 2 deaths, 2 distress. Completions now carry
  unit_id + dwarf name live (e.g. Drink2 unit 5412
  "Mestthos Zassezuk"); distress details are the live
  "1 wound(s)" shape, correctly NOT need-relieved by the same
  dwarves' later Drink2 completions.
- Daemon restarted (pid 26800): `causal=1` → 200, count 2,
  both `same_unit_later`/`precondition`: arrival unit 5488
  tick 101323 → death tick 101526 (gap 203), arrival unit 5492
  tick 101323 → death tick 101935 (gap 612). Probe verified
  every link endpoint is a verbatim event in the record and
  tick_gap exact. `kind=death` narrowing ≥1, `year=999` → 0,
  blank/yes causal, causal+q, causal+summary, causal+bad-kind
  → 400. **PASS.** Stronger-strength rules
  (distress→death, need relief, caravan identity, siege
  window) are pinned offline on live-grounded shapes; staging
  them live needs a distressed/caravan/siege fort, which is
  the stated remainder, not claimed here.

Teardown: recorded daemon pid already gone (stopped by probe);
teardown verified restarted daemon 26800 as this stack's port
listener and SIGTERMed it, DF 26381 SIGKILLed, Xvfb 26362
SIGTERM; stack DOWN, `check` rc 0, ports 5001/8770 free, main
5000/8766 still listening, only X99 remains.

## Suite / ruff / self-review

Offline suite (exact AGENTS.md invocation, PYTHONPATH at the
worktree src): **8498 passed, 2 skipped, 13 deselected, 1941
subtests; 8 failed, all
`test_install_supervisor.py::TestInstallSupervisorStep2`** —
the known worktree-environment failures (same file: 10 passed
in the main checkout, verified this track). Ruff clean
(history, daemon, routes_journal, all three test files, probe).

Pre-push self-review of the full diff done before commit:
untrusted filter input type-validated with malformed tables;
ambiguous view combos 400, never silent ignores; nearest-cause
scan is newest-first with window break (no quadratic all-pairs
over thousands of routine completions); identity must be
recorded on both sides or name-only on both; docs match code;
new route surface has offline tests, not only the live probe.
