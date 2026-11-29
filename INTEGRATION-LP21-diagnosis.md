# LP-21 diagnosis: why the planner makes zero decisions while the last dwarf starves

Status: DIAGNOSIS ONLY (no existing code changed). Repro tests:
`tests/test_lp21_diagnosis.py` (4 tests, green). Worktree `lp21-diagnosis`,
branched from `7bdd0f0`. Offline only — no daemon, no live tests, no RPC,
no game touched. All live evidence read read-only from
`~/.config/df-agent-harness/` (`journal.db`, `world.db`, `diary.md`,
`events.jsonl`).

## TL;DR

**Root cause: the collect goes blind the moment the sole citizen goes
insane.** `dfhack.units.isCitizen(u)` excludes insane dwarves unless passed
`true`, and the harness calls it bare in `units.lua`, `units_lite.lua` and
`status.lua`. Logem went insane at ~tick 162830 (129-05-24/25); from then on
the collect lists **0 citizens** while he lives. Every survival rule in
`decide()` reads the citizen list, so with food 0, no kitchen and drink 25
above the warn line, the planner goes silent — and on fresh daemon runs even
the one surviving decision (the dig-held log) dies too, because the dig site
derives from the in-memory areas cache whose warm fails silently. The journal
proves it: last decision id 1290 at 21:42:47 UTC (tick 202062), zero after
that through the deterministic death at tick 219020.

Two corrections to the brief's framing, both journal-proven: (1) "0
decisions since 21:42" holds for the **doomed timeline**; on the restored
129-04-22 fort the planner resumed deciding at 23:37 UTC (ids 1291–1295) —
but **log-only** (distress + dig-held, zero actions). "Zero decisions" is
literally true on the doomed timeline and means "zero actions" on the
restored fort. (2) The death at 219020 was polled on `export_region` **four**
times (22:33, 22:42, 23:09, 23:31 UTC), not twice — the 23:09/23:31 pair in
the brief are the last two.

## 1. Timeline (journal-proven, all times UTC 2026-11-29)

| When | What |
|---|---|
| 20:33 / 20:47 | Game hits `export_region` at tick **162830** (twice). The game's own extinction check fires: the sole citizen has gone insane, so 0 *sane* citizens remain. Insanity onset ≈ tick 162830. |
| 21:14:29–21:44:04 | Daemon run pid 20959. Game reloaded to the 129-04-22 save (tick 126939) and **replays deterministically**: 48 decisions over 29 snapshots. Trend-gathers at 141996–158488, level-gather id 1276 at tick 161956, then from tick 163710 only the dig-held log, every tick, through tick 202062 (id 1290, 21:42:47). The replay reproduces the insanity at the same game moment: distress logging stops after 161956 (no citizens left to be distressed about), gathers stop (no gather box without citizens). |
| 21:46–23:31 | Seven short daemon runs (pids 28100, 31348, 33787, 34980, 36223, 5340, 23157). Each restores the 129-07-03 save (tick ~204216), advances to 219020 and dies there. **0 decisions in every run** (3–6 snapshots each, 0 journal rows). No `planner_error` "decide() failed" anywhere, so `decide()` returned `[]` cleanly. |
| 22:33 / 22:42 / 23:09 / 23:31 | `export_region` polled at tick **219020** (four times = repeated reload-and-die cycles, not one death). |
| 23:35:20– | Daemon run pid 24833, restored 129-04-22 fort. Decisions resume: ids 1291–1295, ticks 126939–126944 — distress log + dig-held log only. The game clock is nearly frozen (~2 ticks per planner tick; unpause failures, see §6). |

Live state at the 04-22 restore (world.db snapshot, tick 126939):
1 citizen, drink 26, food 19, wood 85, stone 0, brewable plants 6, empty
barrels 37; Logem stress 99998 category 0, mood `-1`/`none` (breaking point,
**not** mood-insane — so the collect still lists him here), hunger 12634,
thirst 10206, sleepiness 45130, 1 wound; buildings Carpenters #7, Still #8,
Bed x8, FarmPlot x2, Stockpile x1, **no kitchen**; jobs RecoverWounded 1,
GiveWater 1. At 07-03 the same fort reads drink 25, food 0, stone 0,
"Citizens: 0" (diary 129-06-01/06-03, while the prose still calls Logem "the
only citizen left" / "the only one here").

## 2. Root cause (one, named): the insane-citizen blindness

**`isCitizen` without `include_insane` drops the only dwarf from the
collect, and every survival rule reads the citizen list.**

Code path:

1. `src/dfagent_harness/lua/units.lua:129` — `if dfhack.units.isCitizen(u)
   then` builds the `citizens` list; line ~163 re-checks bare `isCitizen`
   for the non-citizen branch. `status.lua:12` counts `population.citizens`
   the same way. `units_lite.lua:50,91` the same (so the poller's lite
   collect loses him too). `probe_fort_loaded.lua` the same.
2. DFHack 0.47.05-r8 Lua API: "`dfhack.units.isCitizen(unit[,include_insane])`
   — The unit is a non-dead **sane** citizen of the fortress; wraps the same
   checks the game uses to decide game-over by extinction, with an additional
   sanity check. You can identify citizens, regardless of their sanity, by
   passing `true` as the optional second parameter." The r8 changelog:
   "`isCitizen()` now optionally ignores insane citizens instead of always
   ignoring insane citizens."
3. `planner._summary` (`planner.py`): `citizens = units.get("citizens") or
   []`, `s["citizens"] = len(citizens)`, `s["citizen_list"] = citizens` —
   all 0 from the insanity onward. There is **no** explicit "fort empty →
   skip" branch; the planner skips implicitly because every rule's inputs
   are empty. Rule-by-rule trace for the 07-03 state (food 0, drink 25,
   stone 0, no kitchen, Still #8, 16 unworked GatherPlants jobs):
   - **Rule 1b (labor):** condition fires (food 0 ≤ 5) but every
     `_candidates` list is built from the empty citizen list → `continue`
     for HERBALIST / PLANT / BREWER / COOK. No decision.
   - **Rule 1c (miner):** `dig_site` present or not, `_candidates` is empty
     → no decision.
   - **Rule 2 (drink):** drink 25 > critical 5 and > warn `max(20, 1)` = 20
     → silent. The second-still branch needs drink ≤ 20 → silent.
   - **Rule 2b (food):** food 0 ≤ 5, but the cook arm needs a kitchen
     (none) and the gather arm needs `gather is not None` — and
     `daemon._derive_gather_box` returns `None` immediately when the
     citizen list is empty (`daemon.py:2617-2618`: `if not citizens: return
     None`). Silent.
   - **Rule 2b2 (trends):** food days-left is 0.0 (critical) so
     `trend_survival_actions` returns a gather action — but `decide()`
     skips it when `gather is None`. Drink trend is silent (stock not
     falling: nobody drinks). Silent.
   - **Rule 2c (distress):** `_distressed([])` is `[]` → no log.
   - **Nobles / beds / carpenter / kitchen / stockpile / farm / slab /
     depot:** no leader (empty list), beds 8 < 0 citizens is false,
     carpenter exists, kitchen needs stone ≥ 1 (stone 0), stockpile
     exists, farm needs seeds ≥ 5 / sites, slab needs a ghost step with
     sites, depot plan not buildable. All silent.
   - **The one survivor — dig-held log (§5):** `_dig_would_fire` needs only
     `has_s`, stone 0, `dig_site is not None`, and no unblocked drink
     decision. `dig_allowed([])` is False, so it emits the P1 log
     "dig held: no miner able to dig" every tick. This is the only decision
     that does not read the citizen list — and it is a log, not an action.
4. The diary feed shares the blind spot: `dwarves.record_citizens(store,
   tick, [])` records nothing (`dwarves.py:712-720` iterates the list), so
   there is "no fresh per-dwarf record" — the `diary_error` text
   ("no fresh per-dwarf record, no usable lite record, no decisions, and
   no fresh stocks", journal 3774/3775/3862, 205 total) — and the season
   history records "population unknown" (journal 3864/3874, drink 25).
   The snapshot's stored population falls back to `status.population`
   (`assembler.py:1309`: `len(citizens) or pop.get("citizens")`), but that
   fallback is itself 0 because `status.lua` uses the same bare
   `isCitizen`.

Reproduced offline (`tests/test_lp21_diagnosis.py`, fixtures built from the
live 126939 snapshot and the 07-03 state): 0-citizen + no site → `decide()
== []`; 0-citizen + dig site → exactly `[dig-held log]`; breaking Logem
visible (04-22) → `[distress log, dig-held log]`, log-only; control with a
sane Logem visible → real decisions (trend-critical food gather + deep dig).
The control proves the blindness is the whole difference: no gather/dig rule
is missing — they just cannot see a dwarf, a box, or a miner.

## 3. The second half: why even the dig-held log dies on fresh runs

On the 07-03 runs `decide()` returned `[]`, which — given §2 — requires
`dig_site is None` (else the dig-held log fires) and `sites is None` (else a
build/farm rule could fire). Both derive from the **in-memory** areas cache
(`server.spatial_cache`); `world.db`'s `areas` table is empty — nothing
persists. A fresh daemon warms it via `server.get_areas()` inside
`daemon._derive_sites`, and `_derive_dig_site` returns `None` when the
cache is empty. The warm's failure is **silent by design**
(`daemon.py: _derive_sites`: `except Exception: return None`, no journal
entry), so the journal cannot prove the warm failed — but elimination
leaves it as the only live candidate (see §5, H1). Note the 21:14 run warmed
fine on tick 1 (dig-held from 21:15:39) while its game was healthy
(~3000 game ticks per planner tick, unpauses succeeding); the 07-03 runs'
game was degraded (clock ~2 ticks per planner tick, unpause failures at
22:03/22:04 and 23:38 — see §6), which is when an expensive full-map scan
plausibly fails. The fix must not depend on guessing which RPC call failed:
log the warm failure, and stop letting a fresh daemon start blind (§4).

## 4. Fix plan (minimal)

1. **Collect: count insane citizens** — `src/dfagent_harness/lua/units.lua`
   (citizen branch + non-citizen re-check), `units_lite.lua`,
   `status.lua`, `probe_fort_loaded.lua`: `dfhack.units.isCitizen(u)` →
   `dfhack.units.isCitizen(u, true)`. The citizen record already carries
   `mood`/`mood_name`, so an insane dwarf arrives labelled
   (Berserk/Melancholy/StarkRavingMad) and the snapshot/model can see he
   cannot work. Note for the coordinator: this also changes the load
   guard's `ok` (`n_cit > 0`) — correct, because game-over is the game's
   call (`export_region`), not the guard's; a save with one living insane
   dwarf is loadable.
2. **Planner: a survival rule for a fort with no able worker**
   (`src/dfagent_harness/planner.py`, new Rule 1d or an extension of 2b):
   when food/drink is critical or trending critical and no citizen can
   work (all category ≤ 1 or mood-insane), the planner must still emit the
   gather/brew/cook decision — it is the only chance, and it keeps the
   designation in place for any recovery/lucid interval. Paired with (1),
   the 07-03 fixture must yield a gather, not `[]`.
3. **Planner: decouple the dig-held signal from the areas cache**
   (`planner.py` §5): if stone is 0 and no miner is able to dig, log the
   hold even when `dig_site is None`. The hold is about the miner, not
   the site — the last surviving signal must not depend on a warm scan.
4. **Daemon: make the areas warm observable and non-fatal**
   (`src/dfagent_harness/daemon.py`, `_derive_sites`): journal the warm
   failure (kind + error) instead of swallowing it, and warm once at
   daemon start (or persist the derived areas/dig-site) so a fresh run
   never starts blind. No behaviour change to the scan itself.
5. **Daemon: gather box without citizens** (`_derive_gather_box`): anchor
   on the fort centre (buildings) when the citizen list is empty, instead
   of returning `None` outright. Backstop only — (1) is the real fix.
6. **Food-gather scoring (secondary, see §5 H2):** the gather box is
   scored by *brewable* count; a food emergency should score by *edible*
   count (separate box or a food-scored variant). Verify live what the
   141996–161956 gathers actually hauled before building it.

Files touched: `lua/units.lua`, `lua/units_lite.lua`, `lua/status.lua`,
`lua/probe_fort_loaded.lua`, `planner.py`, `daemon.py`. No change needed in
`dwarves.py` / diary feed — they recover automatically once the collect
lists Logem again (verified by code reading, not live).

Offline tests for the fix track (flip the LP-21 repro tests):
- 07-03 fixture with the insane citizen record present → a survival
  decision (`designate_gather`, food) is emitted, not `[]`.
- 04-22 fixture → an action, not log-only output.
- `decide()` with a genuinely empty fort (all citizens dead) still
  returns `[]` — the fix must not invent work for a dead fort.
- Warm-failure logging: `_derive_sites` with a failing `get_areas`
  journals the failure (offline, mocked client).
- Dig-held fires with `dig_site=None` (new §5 rule).
- Malformed-input table for the new rule (citizen with missing/non-dict
  `stress`, non-int category — must not raise; cf. GLM T3b-2).

Live proof for the coordinator (the bar): (a) reload the 129-04-22 save
with the collect fix and confirm tick 1 shows citizens = 1 **and** a
survival decision (gather/brew) in the journal — not log-only; (b) run the
replay and confirm Logem is **not** insane at tick ~162830 (stress
trajectory changed by food/drink actions) **and** the fort is alive past
tick 219020. Determinism cuts both ways: the death is deterministic given
identical inputs, so any real behaviour change breaks the replay — the
proof is empirical (a live run past 219020), not deducible from first
principles. If Logem still goes insane on the replay despite (a), the
stress-recovery gap (§5 H3) is the next track, not a re-run of this one.

## 5. Ranked hypotheses (secondary)

- **H1 — areas warm failed silently on the 07-03 runs (BEST, for the
  post-202062 total silence).** For: `decide() == []` requires
  `dig_site is None` (§2 elimination); the warm is the only producer of
  areas on a fresh daemon, its failure is swallowed without a trace, and
  the 07-03 runs show other RPC fragility (unpause failures, quicksave
  RPC-refused at every stop, DF dying). Against: no direct evidence —
  the silent `except` means absence of evidence is expected, not
  informative. The §4.4 fix (log + warm at start) closes it regardless
  of which RPC call failed.
- **H2 — the food gather gathers the wrong plants.** For: `_derive_gather_box`
  scores by *brewable* count and the food rule reuses that box; in the
  21:14 replay Logem did gather ("the haul was small; it did not fill the
  gap", diary 129-06-01) yet food stayed 0 while brewable plants sat at 6.
  Against: unproven — no live record of what was hauled vs. what is edible
  raw. Fix is §4.6, after a live check of the haul.
- **H3 — no stress-recovery lever exists (the hard problem behind the
  insanity).** For: the planner has no rule that reduces stress; Logem's
  worst recorded needs are PrayOrMeditate (−136160), EatGoodMeal (−27232)
  and Socialize/BeWithFamily/Friends — all unfillable alone, and the
  kitchen path needs stone → a miner → the only candidate is the breaking
  dwarf himself, whom the stress protocol (correctly) will not use.
  Against as *the* LP-21 cause: it explains why he goes insane, not why
  the planner goes silent — the silence is fully explained by §2. This is
  the follow-up track if the replay still ends in insanity after §4.
- **H4 — the stress hold is too broad. RULED OUT.** The hold suppresses
  only dig (`stress.dig_allowed`) and labor toggles (`rank_candidates`
  excludes category 0). Gather/brew/cook never consult the stress
  protocol. It is correctly scoped; the problem is there is no able dwarf
  left to act, and no recovery rule.
- **H5 — a stocks/buildings collect failure silenced the tick. RULED OUT
  for stocks:** the season record written at the 23:24 run's stop reports
  drink 25 ("Autumn 129 (partial): … drink 25", journal 3864), so stocks
  were collected on the 07-03 runs. Buildings failure alone cannot kill
  the dig-held log (`_dig_would_fire` does not require `has_b`).
- **H6 — a drink decision blocked the dig gate. RULED OUT:** needs
  drink ≤ 20 (second still) or ≤ 5 (brew); drink was 25 (history +
  diary). Stone ≠ 0 is also ruled out (diary: Stone: 0 at death).
- **H7 — `decide()` raised and the error log was lost. RULED OUT:** no
  `planner_error` "decide() failed" exists in the journal, and the
  offline fixture returns `[]` with no exception.

## 6. Overlaps checked (not duplicated)

- **GLM T3b-2 (one malformed citizen aborts every rule for the tick —
  `_distressed`, `rank_candidates`):** ruled out as the cause. No
  `planner_error` exists, and Logem's record is well-formed (the 126939
  snapshot renders him fully). Residual fragility noted: `rank_candidates`
  raises `TypeError` on a malformed citizen inside `decide()` with no
  local guard — the new rule (§4.2) must carry the malformed-input test
  table, but this is not what silenced these ticks.
- **GLM T1b (Rule 1b fires on hallucinated stocks — planner gates on
  `has_u` while `_summary` turns a missing stocks section into drink 0):**
  not the cause — the opposite happened. On the 04-22 fort the 1b gate
  never fired because drink 26 / food 19 were genuinely above the lines
  and the trend days stayed comfortable; on the 07-03 fort it fired and
  found no candidates. No hallucinated stock is involved.
- **LP-5 (diagnoser returns unknown cause; RecoverWounded/GiveWater sat
  unassigned because the only able dwarf was the patient or breaking):**
  confirmed as a **co-symptom**, not the cause. The jobs sit unassigned
  because the only able dwarf *is* the patient — and after insanity he is
  invisible too. The `job_stuck` flood (1354 events; ~59 in the 23:24 run
  alone, tick 206722: "Job 5833 (GatherPlants) needs a dwarf with the
  HERBALIST labor, but no citizen has it enabled") is the diagnoser
  correctly reporting an empty citizen list. The 16 GatherPlants jobs from
  the last real action (decision 1276, tick 161956, ok=1) never completed.
- **Stress protocol hold:** see H4 — correctly scoped, ruled out.
- **Diary feed too thin:** same blind spot as §2, confirmed — see §2.4.
  Fixed by the same collect change; no separate diary fix.
- **LP-17 unpause failure (secondary, not LP-21):** `daemon_error`
  3415/3418 (22:03/22:04) and 3877/3879 (23:38): "planner tick failed:
  pause flag did not stick: wanted False, got True" (`daemon.py:1240`).
  It does **not** cause the 0 decisions (`decide()` runs before the
  unpause, and the journal shows decisions on ticks whose unpause then
  failed) — but it froze the game clock on the 07-03 runs (~2 game ticks
  per planner tick vs ~3000 on the healthy 21:14 run), which is why the
  death took seven runs to reach. Left for the LP-17 track.

## 7. Evidence index (all read-only)

- `journal.db`: decisions 1243–1290 (21:14 run, 48 decisions / 29
  snapshots), 0 decisions in runs 21:46 / 22:01 / 23:24 (and the other
  four 07-03 runs); last doomed-timeline decision id 1290, 21:42:47 UTC,
  tick 202062; restore-run decisions 1291–1295 (23:37–23:39, ticks
  126939–126944); `daemon_error` 3415/3418/3877/3879 (unpause);
  `diary_error` ×205; `job_stuck` ×1354; `history_written` 3864/3874
  ("population unknown, drink 25"); `daemon_started`/`daemon_stopped`
  per run (pids in §1).
- `world.db`: latest snapshot tick 126939 (full text in §1); `unit_history`
  single row = Logem at absolute tick 52139739 (stress 99998, cat 0,
  mood −1, hunger 12634, thirst 10206, sleepiness 45130, 1 wound);
  `areas` and `survey` tables empty (areas are in-memory only).
- `diary.md`: "Drink: 25 Food: 0 Wood: 85 Stone: 0 Citizens: 1 -> 0.",
  then "Citizens: 0." (129-06-01, 129-06-03) with prose still naming
  Logem as the only citizen.
- `events.jsonl`: `export_region` at tick 162830 (20:33, 20:47) and at
  tick 219020 (22:33, 22:42, 23:09, 23:31).
- DFHack docs (0.47.05-r8): `isCitizen(unit[,include_insane])` — sane-only
  by default; r8 changelog: "isCitizen() now optionally ignores insane
  citizens instead of always ignoring insane citizens."
- Code: `lua/units.lua:129,163`, `lua/units_lite.lua:50,91`,
  `lua/status.lua:12`, `lua/probe_fort_loaded.lua`, `planner.py`
  (`_summary`, `decide` rules 1b/1c/2/2b/2b2/2c/§5), `daemon.py`
  (`_planner_tick`, `_derive_sites`, `_derive_dig_site`,
  `_derive_gather_box:2617-2618`, `_deep_advance`),
  `spatial.py` (`derive_areas`, `_label_region`, `_surface_z`),
  `survival.py` (`trend_survival_actions`, `should_log_distress`),
  `stress.py` (`rank_candidates`, `dig_allowed`), `dwarves.py:712`
  (`record_citizens`).
