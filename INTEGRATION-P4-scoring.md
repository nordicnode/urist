# INTEGRATION-P4-scoring — fix the benchmark scoring inflation (GLM pattern 4)

- Track: GLM Phase 0, pattern 4 (benchmark scoring inflation)
- Branch: `glm-p4-scoring`, from `7bdd0f0` (origin/main)
- Code commit: `c3afe391b024134aac5befe8f5101141d0d679fd` (fix + tests)
- This doc + docs/LEADERBOARD.md + docs/SCORING.md + docs/EVALUATION.md:
  second commit on the same branch (see git log)
- Scope: OFFLINE-ONLY. No daemon, no live tests, no RPC, no scenario
  gens, no live game, daemon, or supervisor touched. dfkit read-only
  (not modified). No push; the coordinator merges.

## 1. What was wrong (verified, not re-litigated)

The published benchmark scores' lives and needs dimensions were
never actually measured — lives=100 / needs=100 / deaths=0 by
construction in all 19 manifests and all 12 `eval_runs` rows
(incl. the noop baseline at 83.0, scripted at 84.0, deepseek r1–r10
86.1–92.8, qwen 92.8). The chain, re-verified at HEAD before fixing:

1. `scripts/eval_run.py` never passed the store to the manifest
   builders — `run` (~:398), `replay` (~:154), `baselines` (~:488)
   all called `_build_manifest` / `build_manifest` with no `store`
   and no `events_path`. `build_manifest` accepts both; nobody
   passed them.
2. `scoring.compute_score`'s `store=None` branch left `deaths`
   empty, so lives was structurally 100. The docstring's promised
   log fallback for deaths did not exist.
3. Even with a store, `scoring.py` compared ABSOLUTE store ticks
   (`year * 403200 + year_tick`; `store.py`, `clock.py`) against
   the YEAR-LOCAL log window (`start_tick`/`end_tick` are
   `cur_year_tick` values — the 19 manifests all show
   `start_tick` 101323 / `end_tick` 102523 for date 125-04-01).
   An absolute tick (~50,501,323) can never land in [101323,
   102523]. Deaths could never be counted even if a store had
   been passed.

The honest statement, now published in SCORING.md and
LEADERBOARD.md: **lives and needs were never measured; every
published score's lives/needs = 100 was structural, not measured.**

## 2. The NEEDS finding (verified, not assumed)

Needs does NOT share the lives mechanism exactly — it is half
measured, half store/window-dependent:

- **Measured half — zero-stock.** `needs_score`'s −50 for drink/food
  hitting zero comes from the run log's snapshot `Stocks:` lines.
  That half was genuinely measured all along: in all 19 runs drink
  stayed 33–43 and food 30–32, never zero.
- **Unmeasured half — dangerous counters.** The up-to-−50 for the
  fraction of citizen-time spent dangerously hungry/thirsty
  (hunger ≥ 50,000 / thirst ≥ 30,000) comes from the store's
  `unit_history` in the run window. It was never measured: no
  store was passed AND the window comparison was frame-broken.
- The qualitative snapshot text cannot reconstruct it: "Very
  thirsty" only proves thirst ≥ 20,000 (the drink trigger;
  `attention.py`), while dangerous is ≥ 30,000. Dwarves show
  "Very thirsty" in every run's snapshots — that is the fort's
  baseline state (it starts drink-starved; drink 38), not
  evidence of dangerous thirst. No `dwarf_distress` event of kind
  thirsty/starving fired in any eval run's window.

## 3. The fix

### 3.1 One tick-frame conversion seam (`scoring.py`)

`store_tick_in_window` / `event_in_window`, with helpers
`run_local_tick`, `run_year_from_date`, `year_local_in_window`,
`_run_window`, `_run_wallclock`:

- Store ticks are converted before comparing against the log
  window. With the run year known (from the log's `date`) the
  comparison is exact in **absolute** ticks: a bare legacy
  (pre-LP-14) store tick is read as the run year's year-local
  tick, a death from another year at the same year_tick does NOT
  match, and multi-year spans work. Without a parseable date it
  falls back to a year-local modulo comparison (documented
  limitation: assumes a sub-year span).
- The year-boundary case is handled: `end_tick` is unwrapped
  (`start + budget`, can exceed 403199) and `run_end`'s tick is
  unwrapped once when it lands below `start_tick`, so
  `days_lasted` / survival is also right for a boundary-crossing
  run (a multi-year run cannot be unwrapped from a year-local
  tick alone — the window's unwrapped `end_tick` is the ceiling;
  documented).
- The events journal gets the same treatment, plus a second
  filter the re-score proved necessary: the journal mixes YEARS
  (events with year 125–129, 306, 0, None at the same year_ticks
  — 120 events fall in the 101323–102523 tick window, only 97 of
  them year 125) and REPEATS (the anchor is reloaded between
  repeats, so the same game ticks recur in every repeat of a
  suite). Events are therefore matched on (year, tick) AND on
  the run's wall-clock span from the log's own record timestamps
  (+60 s grace for daemon poll lag — the 2026-11-28 noop
  baseline's last `job_completed` landed 25 s after its
  `run_end`; the tightest inter-run gap in those suites is 83 s,
  so the grace cannot reach the next run). An event with no usable
  `at` falls back to the tick window. This was NOT in the original
  brief; it is required for "pass events_path" to be safe, because
  without it a repeat's manifest inherits the previous repeats'
  events at the same ticks (verified: the unfiltered journal gave
  r1-111546 12 completed jobs that belong to other repeats; the
  filtered count is 0, matching its wall-clock span).

### 3.2 The log fallback for deaths now exists

`deaths_from_log`: the population trace across the run
(`Population: N citizens` snapshot lines + `diary_citizens`
start/end). Each downward step is a death, kind "other" (the log
carries no cause). The store is authoritative only when it
observed the run (unit_history samples or deaths in-window);
otherwise deaths come from the log, or are UNKNOWN when the log
has no trace either — and then lives is neutral 50, never a
silent 100.

### 3.3 Unmeasured inputs are neutral, never 100

Same convention as wealth's neutral 50 when unmeasured:

- Lives unmeasurable from every source → 50 (`LIVES_UNKNOWN`).
- Needs dangerous-counters half unmeasured → neutral 0.5 assumed
  (`NEEDS_DANGEROUS_UNKNOWN_FRACTION`), so needs is 75 when the
  zero-stock half is clean. The pure `needs_score` / `lives_score`
  functions are unchanged; the rule lives in `compute_score`.
- Every score's evidence now records `store_supplied`,
  `store_covered`, `deaths_source` (`store` | `log` | `unknown`),
  `deaths_basis`, `dangerous_fraction` (None when unmeasured),
  `dangerous_fraction_assumed`, `needs_basis`, `run_year`.
  `run_summary`'s `not_recorded["deaths"]` now fires only when
  deaths are truly unknown (source `unknown`), not whenever the
  store is absent.

### 3.4 `eval_run.py` passes the store and journal

`run`, `replay` and `baselines` resolve the Store and events
journal (explicit `--store` / `--events`, else the daemon state
dir's `world.db` / `events.jsonl`) and pass them into the
manifest builders, including the year-tier path. `score_run.py`
already did this and needed no change. The year-tier wiring from
`91fb2f3` (events_path through `compute_score` and the v2 path,
deferred `year_tier` import) is completed, not duplicated.

## 4. The re-score (method)

The run-time store does not survive: the live `world.db` holds
0 deaths and 0 `unit_history` rows (wiped by `clear_timeline` on
later anchor reloads). So the re-score rebuilt all 19 manifests
with the fixed code, `store=None`, `events_path=` the live
`events.jsonl` (year + wall-clock filtered by the fixed code).
That is the honest input: deaths from the log's population trace,
needs' dangerous half unmeasured (neutral), threats/siege from
the journal's own events in each run's span.

- Backup first: `/tmp/p4-backup-20261129-234726/` (19 manifests +
  `scores.db`).
- Rebuilt the 19 manifests in place (`logs/*.manifest.json` in
  the main repo — local-only, not in git), preserving each
  manifest's model / scenario / tier / repeat / `harness_commit`
  (the RUN's commit) and `start_save`.
- Updated ONLY the existing `scores.db` rows: the 12 `eval_runs`
  rows (matched by `run_log`, `harness_version` = the fix commit
  `c3afe39`) and the 2 `scores` rows (m1 smoke runs, re-recorded
  from `compute_score`). No new rows were created: `eval_runs`'
  PK is (model, scenario, repeat, tier), so recording the earlier
  suites' manifests (same repeats, never recorded) would have
  overwritten the 111546 suite's rows.
- Dry run first (`/tmp/rescore_p4_dry.py`, writes nothing), then
  the real run (`/tmp/rescore_p4_real.py`): the real run matched
  the dry run exactly on all 19 composites.
- Two logs have no manifest and were correctly NOT re-scored:
  `eval-day-S0-r6-20261128-111546.jsonl` (run_end "model failed
  5 ticks in a row" — discarded) and
  `eval-day-S0-r4-20261128-100843.jsonl` (no run_end — incomplete).

### What the surviving evidence actually showed

- **No citizen died in any of the 19 runs.** Population is 7 in
  every snapshot of every run (and `diary_citizens` end = 7
  wherever recorded); no `citizen_new` / `citizen_gone` event
  falls in any run's span, so no arrival could mask a death.
  The two `unit_death` events in the noop baseline's span
  (units 5488, 5492) were wildlife: population stayed 7 in the
  snapshots after both.
- **No need failure in any run.** Stocks never hit zero (drink
  33–43, food 30–32). No starving/thirsty distress event fired
  in any run's span. The single `dwarf_distress` event in a run's
  span is the noop run's Lòr Mebzuthkin "wounded, 1 wound" — a
  pre-existing wound from the anchor save (the fort starts with
  4 wounded dwarves), not a need failure and not a death; it does
  not move any score.
- **So no composite moved because a death or distress was found.
  Every composite moved by exactly −2.5 for one reason only: the
  needs dangerous-counters half, never measured, is now scored
  neutral (75) instead of assumed perfect (100).** Lives stays
  100 in all 19 — but now it is measured (log population trace),
  not structural. No other dimension, milestone, or ordering
  moved. The noop baseline is still the lowest, deepseek r3/r8
  still the highest, qwen still ties the best deepseek repeat.

## 5. Corrected numbers

### 5.1 All 19 manifests (v1 composite; lives 100 → 100, needs 100 → 75 in every row)

| run log | old | corrected | Δ |
|---|---|---|---|
| eval-baseline-noop-S0-20261128-085200 | 83.0 | 80.5 | −2.5 |
| eval-baseline-scripted-S0-20261128-085431 | 84.0 | 81.5 | −2.5 |
| eval-day-S0-r1-20261128-090537 | 92.8 | 90.3 | −2.5 |
| eval-day-S0-r1-20261128-092611 | 91.1 | 88.6 | −2.5 |
| eval-day-S0-r1-20261128-100843 | 92.2 | 89.7 | −2.5 |
| eval-day-S0-r1-20261128-111546 | 88.6 | 86.1 | −2.5 |
| eval-day-S0-r10-20261128-111546 | 86.1 | 83.6 | −2.5 |
| eval-day-S0-r2-20261128-100843 | 88.6 | 86.1 | −2.5 |
| eval-day-S0-r2-20261128-111546 | 86.6 | 84.1 | −2.5 |
| eval-day-S0-r3-20261128-100843 | 85.6 | 83.1 | −2.5 |
| eval-day-S0-r3-20261128-111546 | 92.8 | 90.3 | −2.5 |
| eval-day-S0-r4-20261128-111546 | 91.1 | 88.6 | −2.5 |
| eval-day-S0-r5-20261128-111546 | 91.1 | 88.6 | −2.5 |
| eval-day-S0-r7-20261128-111546 | 91.6 | 89.1 | −2.5 |
| eval-day-S0-r8-20261128-111546 | 92.8 | 90.3 | −2.5 |
| eval-day-S0-r9-20261128-111546 | 88.6 | 86.1 | −2.5 |
| m1-20261127-071025 (smoke) | 91.8 | 89.3 | −2.5 |
| m1-20261127-073557 (smoke) | 91.7 | 89.2 | −2.5 |
| m1-qwen-day1-20261128-172301 | 92.8 | 90.3 | −2.5 |

### 5.2 All 12 `eval_runs` rows (same numbers; these are the leaderboard rows)

| model | scenario | repeat | tier | old v1 | corrected v1 |
|---|---|---|---|---|---|
| deepseek-v4.1-flash | S0 | 1 | day | 88.6 | 86.1 |
| deepseek-v4.1-flash | S0 | 2 | day | 86.6 | 84.1 |
| deepseek-v4.1-flash | S0 | 3 | day | 92.8 | 90.3 |
| deepseek-v4.1-flash | S0 | 4 | day | 91.1 | 88.6 |
| deepseek-v4.1-flash | S0 | 5 | day | 91.1 | 88.6 |
| deepseek-v4.1-flash | S0 | 7 | day | 91.6 | 89.1 |
| deepseek-v4.1-flash | S0 | 8 | day | 92.8 | 90.3 |
| deepseek-v4.1-flash | S0 | 9 | day | 88.6 | 86.1 |
| deepseek-v4.1-flash | S0 | 10 | day | 86.1 | 83.6 |
| noop | S0 | 1 | day | 83.0 | 80.5 |
| scripted | S0 | 1 | day | 84.0 | 81.5 |
| qwen3.6-35b | S0 | 1 | day | 92.8 | 90.3 |

All 12 rows now carry `lives` 100, `needs` 75, `harness_version`
`c3afe39`. The 2 `scores`-table rows (m1 smoke runs) moved
91.8 → 89.3 and 91.7 → 89.2 (raw composites 89.3000, 89.2315).
`docs/LEADERBOARD.md` was regenerated from the updated
`scores.db` (figures corrected + one-line correction note added;
see §6).

### 5.3 Non-scoring changes the rebuild picked up

Rebuilding with current code (not the November-28 code) also
changed, per manifest — all correct, none of it scoring:

- **qwen manifest:** `provider` unknown → `freeinference`
  (the model id is now recognised), `cost_usd` None → computed
  from its `model_call` records, `gaps` updated accordingly.
  The old manifest was built before FreeInference support landed.
- **`run_summary` counts now come from the journal** (the old
  manifests were built with no `events_path`, so arrivals /
  units-killed / jobs-completed were all None / 0). With the
  year + wall-clock filter they are the runs' own counts, e.g.
  noop: 5 jobs completed (Drink2), 2 units killed (0 citizens,
  2 wildlife), 1 wounded distress; r1-111546: 0 completed, 0
  killed. `not_recorded` no longer lists `deaths` or
  `arrivals_departures` for these runs.
- **`harness` column in the leaderboard** now shows `c3afe39`
  (was `n/a` — the old eval rows were recorded with
  `harness_version` None).

## 6. Files changed

- `src/dfagent_harness/scoring.py` — conversion seam, log death
  fallback, neutral-unmeasured rules, event year + wall-clock
  window, evidence fields.
- `scripts/eval_run.py` — store/events resolution + forwarding in
  run/replay/baselines, `--store` / `--events` flags.
- `tests/test_scoring.py` — 13 new tests (tick conversion incl.
  year-boundary + cross-year aliasing, log fallback, store=None
  path, foreign-year / other-repeat event exclusion, needs
  measured vs neutral); stale structural-100 expectations updated.
- `tests/test_eval_run.py` (new) — manifest-level regression: a
  run WITH a recorded absolute-tick death does not report
  lives=100; replay end-to-end with a real sqlite Store.
- `tests/test_evaluation.py` — 8 stale expectations updated
  (96.2 → 93.7 on the synthetic log; `not_recorded["deaths"]`
  rule). NOTE: this file is outside this track's owned list, but
  its assertions encoded the old bug and the gate is the full
  offline suite; the changes are confined to those expectations.
- `docs/SCORING.md` — evidence sources, needs unmeasured-half
  rule, worked examples corrected (91.8 → 89.3, 91.7 → 89.2),
  correction note.
- `docs/EVALUATION.md` — Phase 3 status (median 89.3, IQR
  89.2–89.3) + scoring-wiring fix note.
- `docs/LEADERBOARD.md` — regenerated figures + one-line
  correction note; the generator dropped the hand-written
  "Model presentation" section, which was restored by hand (see
  §7).
- `logs/*.manifest.json` (19, main repo, local-only) + live
  `~/.config/df-agent-harness/scores.db` (12 + 2 rows) — re-scored
  in place; not in git.

## 7. Known limitations / follow-ups for the coordinator

1. **The siege/milestone event readers in `evaluation.py`
   (`milestones_v2_from_log`) and `year_tier.py`
   (`_read_events_in_window`, `year_milestones_from_log`) still
   filter events by tick only** — no year, no wall-clock window.
   They are not this track's files, so they were not changed.
   They do not affect the 19 re-scored runs (no hostile_spawn /
   siege / invasion event falls in any run's window in any year),
   but a siege in one repeat could falsely trigger "first siege
   survived" in another repeat's manifest. The fix is to route
   them through `scoring.event_in_window` (or an equivalent) —
   suggested follow-up for the evaluation/year-tier owner.
2. **A malformed journal line with a non-int `tick` crashes
   scoring via `year_tier.py:418`** (`start_tick <= t` raises
   `TypeError`), found while testing: `scoring.py`'s own readers
   guard tick/year types, but `milestones_from_log` calls the
   year-tier reader, which does not. The live journal has no such
   line (all 12,126 events carry int ticks), so this is latent;
   same owner as (1).
3. **LEADERBOARD.md is generated, and the generator does not emit
   the correction note or the "Model presentation" section.**
   Both were added/restored by hand in this branch; the next
   `eval_run.py leaderboard` regen will wipe them. If the note is
   meant to survive, `evaluation.render_leaderboard_md` needs to
   emit it (evaluation.py is not this track's file).
4. **Replay validity depends on the store's timeline.** A replay
   against the live store long after the run scores from the log
   alone (the store is wiped on every anchor reload). For a
   replay to measure lives/needs from the store, the run-time
   `world.db` must be captured at run time. Future suite runs
   should snapshot `world.db` next to the run log (or the runner
   should score before the next reload). The manifest evidence
   records the basis either way, so a stale-store replay is
   detectable, not silent.
5. **Dateless runs longer than a year** over-match in the modulo
   fallback path (documented in the seam). Every real run carries
   a date; this only bites on a malformed log.

## 8. Gate

Exact offline invocation from AGENTS.md (run in the worktree
before the second commit; the first commit's gate was run before
the re-score):

`.venv/bin/python -m pytest tests/ -q --ignore-glob='tests/*_live.py' -k "not TestBriefingsLive and not TestCatalogLive and not TestDiagnoseLive and not TestSitesLive and not TestTasksLive and not TestWikiLive"`

- **2548 passed, 2 skipped, 13 deselected** (full suite, incl.
  the 13 new scoring tests + 4 new eval-run tests).
- `ruff check` clean (whole repo).
- Never `-k "not live"` (it would drop the "lives" tests).
