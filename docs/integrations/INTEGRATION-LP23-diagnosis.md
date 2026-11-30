# LP-23 diagnosis: what kills the fort at exactly tick 219020?

Branch `lp23-diagnosis`, from `2c93a9c`. Offline only: no daemon, no live
game, no RPC, no new falls manufactured. Evidence is the recorded record
only (daemon/journald logs, `events.jsonl`, the watcher raw log
`dfh-events.jsonl`, `journal.db`, `world.db`, `logs/df-crashes/*`, and the
preserved fallen saves). No code changed; no gate run (nothing to gate).

## Headline verdict

**The fort ends by an orderly game-over (extinction), not a DF crash.
Logem Uzolònul (unit 5073), the sole living citizen, dies at year-129 tick
219017 in the 07-03 / 07-13 save lineage. The game pauses at tick 219020
on the fall textviewer, then the export_region screen; the map and world
unload in order; the DF process then exits(1) — a secondary shutdown abort
after the unload, not a mid-game crash — and `df-main` loop-fails on the
missing `world.sav`.**

Two premises in the task brief are refuted by the evidence, and both
matter more than the tick:

1. **The "21 citizens (Logem + ~20 migrants)" is wrong.** No migrant wave
   arrived at 129-07-01 in year 129. The 21 "citizens" the planner sees are
   **19 ghosts + Logem (living, insane) + Atîs (ghost baby)**. The LP-21
   fix's `isCitizen(u, true)` counts ghosts as citizens, so the harness
   has been "saving" a fort of ghosts. The true living population at
   217193 is **1**.
2. **"Four falls at 219020" is now eight.** While this diagnosis ran, the
   fort fell twice more at 219020 (01:17:42 and 01:23:06 UTC). And the
   brief's "fort is currently loaded at 129-07-13, tick 217193, paused" is
   stale: as of 01:27:50 UTC the fort is **down** (last fall 01:23:06) and
   the watcher resurrection guard tripped at 01:27:22
   (`fort_resurrection_guard: save region2-00125-04-12 has fallen 4 times;
   max resurrections (3) reached — NOT restarting`), so nothing will
   auto-restore it.

## Tick arithmetic (what 219020 is)

The harness "tick" is DF's `cur_year_tick`: 1200 ticks/day, 28-day months,
403200 ticks/year. 219020 = day 183 of year 129 = **129-07-15 (Galena),
620 ticks into the day** (~12:24). It is not a season boundary (those are
0 / 100800 / 201600 / 302400), not a month boundary (multiples of 33600),
not a day boundary (multiples of 1200), and not a multiple of anything
meaningful (219020 = 2² × 5 × 10951).

**219020 is Logem's death tick (219017) + 3.** The game pauses and shows
the fall screens 3 ticks after the death; the poller observes it at
219020. The death tick, not the fall tick, is the deterministic quantity —
and it varies by save lineage (see §4), which is what proves 219020 is not
itself special.

## 1. Game-over vs crash — per-fall findings

The direct record the coordinator log said was missing **exists**: the
watcher raw log `third_party/df_47_05/dfh-events.jsonl` carries
`{"year": 129, "kind": "UNIT_DEATH", "unit_id": 5073, "tick": 219017}`
(10 copies — replay duplicates, see §5). The bus `events.jsonl` never
surfaced it because the bus dedups `unit_death` by unit id and 5073's
death already fired once (evt-11724, the first fall at tick 164456); the
daemon also died before draining it on most falls.

| Fall (UTC) | Restore | Poller signature | DF process | Verdict |
|---|---|---|---|---|
| 2026-11-29 22:33 | 07-03 autobackup (DF started 21:58) | `export_region` at 219020, 22:33:26 and again 22:42:46 | Sat on the export screen until VM replacement #24 killed it ~22:43 (external kill) | **Game-over.** No crash. |
| 2026-11-29 23:09 | 07-03 (DF pid 5222, daemon 5340) | `export_region` at 219020, 23:09:53 | DF pid 5222 died 23:09:56. Fallen save `…-dead-00129-07-15/events-dfhack.log`: `SC_MAP_UNLOADED` 23:09:30, `SC_WORLD_UNLOADED` 23:09:54 — orderly. No `Aborted`/segfault in `dfhack/stderr-20261129-231013.log` (grep count 0). | **Game-over, orderly unload.** Process death follows the unload. |
| 2026-11-29 23:31 | 07-03 (DF pid 23003, daemon 23157) | `export_region` at 219020, 23:31:10 | Fallen save `…-dead2-00129-07-15/events-dfhack.log`: `SC_MAP_UNLOADED` 23:30:34, `SC_WORLD_UNLOADED` 23:31:11 — orderly. | **Game-over, orderly unload.** |
| ~2026-11-30 00:30 | 07-03 (00:18 recovery; daemon pid 44538 still in ~115 s startup backfill when DF died 00:30:32) | **None** — the poller/daemon was mid-startup, no screens recorded | DF died ~00:30:32; `df-main` failed (start-limit-hit) ~00:40:06 | **Game-over, inferred.** Watcher continuity (`watcher_continuity` journal rows 00:49:40 and 00:54:56) says `last_tick=219017` — the same death tick. No poller signature exists for this fall, so this one is inference from the shared death tick, not direct observation. |
| 2026-11-30 00:58 | 07-13 (resurrection 2/3; daemon pid 2794) | `textviewer` at 219020, 00:58:18 → `export_region` 00:59:12. Daemon `dialog advance failed: connection closed by server` 00:59:13 (RPC died as DF unloaded). | DF pid 2650 died 00:59:16, `systemd: Main process exited, code=exited, status=1/FAILURE`. Fallen save `…-dead-20261130-010357/events-dfhack.log`: `SC_MAP_UNLOADED` 00:58:18, `SC_WORLD_UNLOADED` 00:59:12 — orderly. | **Game-over, orderly unload; DF exits(1) after it.** |
| 2026-11-30 01:09 | 07-13 (resurrection 3/3; daemon pid 4410) | `textviewer` at 219020, 01:08:05 → `export_region` 01:09:13. Daemon `dialog advance failed` 01:09:13. | DF pid 4299 died 01:09:17, exit code 1. | **Game-over, orderly unload; DF exits(1) after it.** |
| 2026-11-30 01:17 | 07-13 (daemon pid 9304, manual/coordinator restart) | `textviewer` 01:17:42 → `export_region` 01:18:48. Daemon stopped 01:19:07. | DF died after the unload (daemon quicksave failed, RPC refused). | **Game-over.** |
| 2026-11-30 01:23 | 07-13 (daemon pid 22109) | `textviewer` at 219020, 01:23:06. Daemon stopped 01:24:20. | Same pattern. | **Game-over.** |

Common sequence in every observed fall: Logem dies at 219017 →
`textviewer` (the fall epitaph) at 219020 → the daemon's LP-17 dialog
advance dismisses it (or it advances) → `export_region` ~1 min later →
`SC_MAP_UNLOADED` → `SC_WORLD_UNLOADED` → DF process exits(1) →
`df-main` loop-fails on `load-save: Can't find save` (base folder has
`world.dat`, no `world.sav` — DF renames on load and never saves again).
All five preserved fallen saves (`-dead-00129-07-15`, `-dead2-00129-07-15`,
`-dead-20261130-001821`, `-dead-20261130-004856`,
`-dead-20261130-010357`) contain `world.dat` and no `world.sav`,
consistent with a fall, not diagnostic of one on its own.

The DF `exit(1)` after the unload is a **secondary shutdown abort**, not
the cause of the fall. It is the "map-unload abort" the coordinator log
already suspected (`Aborted` appears in `dfhack-20261130-004856.log` line
297, surrounded by texture-reset lines of the supervisor's restart loop).
It turns every fall into a restart loop, but the fall itself is the
orderly game-over flow; no fall shows a segfault, a mid-game RPC death, or
an unload that precedes the fall screens. Note the 22:33 fall is the
cleanest proof: the game sat alive on `export_region` for 9 minutes
(22:33:26 and 22:42:46 sightings) before the VM replacement killed it —
a crashing game does not sit on its game-over screen for 9 minutes.

## 2. What happens at tick 219020 — the event, and the ghost finding

At 219020 nothing arrives, nothing sieges, no mood fires, no caravan
comes. What happens is one thing: **the game's extinction check fires
because its last living citizen is dead.** The recorded events at the fall
tick are:

- `UNIT_DEATH` 5073 (Logem) at **219017** — the only death at the fall.
  No other citizen dies anywhere near 219020: `journal.db` deaths has no
  row at absolute tick 52231820 (129×403200+219020), and the raw log's
  year-129 deaths in 219000–219030 are only the 5073 death (×10 replay
  copies) plus one stale year-127 `JOB_COMPLETED` line.
- 19× `citizen_gone` at 219020 (00:58 fall only) — **not 19 deaths.**
  These are the poll-diff detector firing when the fall empties the
  collect's citizen list. The 19 names are the fort's ghosts (see below);
  Logem (5073) and Atîs (6241) are absent from the flood only because
  their `citizen_gone` already fired once before (evt-11720 for Logem at
  the first fall; Atîs at her death in year 129) and the bus dedups by
  unit id. The 01:09 fall shows no `citizen_gone` flood at all — the
  detector's baseline differed — which confirms the flood is a detector
  artifact of the fall, not the fall's cause.
- 8× `job_completed` at 219020 (00:58 fall only): GatherPlants jobs
  5834–5840 plus ConstructBuilding job 5841 (the Bed at [97, 101, 175]).
  These are the planner's tick-1 actions completing as the fort died —
  the food arrived at the exact tick of the fall, too late, and useless
  to an insane dwarf who will not eat.
- The snapshot at 217193 (the last before the fall) reports: `Population:
  21 citizens (21 idle, 3 wounded), 49 animals, 0 hostiles, 86 active
  units`; `Reports: [y129 t202560] It has started raining. [y129 t208746]
  Dastot Thimshurushat, Ghostly Brewer batters Logem Uzolònul, expedition
  leader!`; `Threat: none in range. Last hostile: none.` No siege, no
  ambush, no megabeast, no mood, no caravan anywhere in the record.

### The 21 citizens are ghosts (refutes the brief's premise)

The citizen list at 217193, from three independent sources that agree
exactly:

- `events.jsonl` `citizen_new` burst at tick 217193 (00:27:16 UTC, the
  00:18-recovery daemon's baseline): 21 ids — 5408 Rakust, 5409 Olon
  Medtobalod, 5410 Lòr, 5411 Zulban, 5412 Mestthos, 5413 Ral, 1778 Cog,
  2704 Moldath, 5678 Amost, 2232 Bomrek, 2672 Kogan, 5680 Dastot,
  2485 Solon, 5082 Catten, **5073 Logem**, 5068 Olon Melbillûrit,
  5067 Avuz, 5065 Mûthkat, 5064 Shorast, **6241 Atîs**, 6557 Kikrost.
- The planner's distress list (decisions 1346/1352/1358, all three runs):
  11 distressed — Amost, Kogan, Solon, Catten, **Logem**, Olon, Avuz,
  Mûthkat, Shorast, **Atîs**, Kikrost — all from the same 21.
- The snapshot's units section names the same dwarves (Rakust, Ral, Cog,
  Moldath, Amost, Kogan, Solon, Catten, "…and 7 more").

Every one of the 21 except Logem has a death row in `world.db` deaths,
and the raw watcher log independently confirms 12 of them
(Cog 1778 y127 t373156, Bomrek 2232 y127 t339892, Kogan 2672 y128
t296109, Shorast 5064 y127 t369706, Mûthkat 5065 y127 t374306, Avuz
5067 y127 t371223, Olon 5068 y128 t261878, Catten 5082 y128 t195882,
Mestthos 5412 y128 t93498, Dastot 5680 y127 t297210, Atîs 6241 y129
t97673, Kikrost 6557 y128 t371109); the other 8 died in year 126, before
the raw log's coverage (e.g. Rakust 5408, absolute tick 51093271 =
y126 t290071). Logem's own death row is his *first* death (y129 t164456,
the original fall) — he is alive in the restored timeline only because
the restores predate it.

So: **19 ghosts + 1 living insane dwarf (Logem) + 1 ghost baby (Atîs) =
21 "citizens". The true living population is 1.** The mechanism is the
LP-21 fix itself: `isCitizen(u, true)` in `units.lua:73`,
`units_lite.lua:50`, `status.lua:16`, `probe_fort_loaded.lua:20`. The
code's own comment (`units.lua:18-20`) claims "a ghost is not a citizen
(isCitizen is false for the dead)" — true for the bare call, **false for
the `true` call, as the live data proves**: pre-fix the collect showed 0
citizens; post-fix it shows 21, and the 20 non-Logem entries are all
dead. (Most likely cause: ghosts retain a non-`None` mood field, so the
sane-only check excludes them and `include_insane=true` lets them back
in. The exact DFHack predicate is not verified from source; the
empirical fact does not depend on it.)

No migrant wave arrived at 129-07-01 in year 129: there is no
`citizen_new` / dwarf `new_arrival` for any new unit id in the year-129
runs (the tick-201600 arrivals in the file are wildlife and baseline
re-fires of the ghost units from other years/wall-times), and the 217193
citizen list contains zero new ids — a ~20-dwarf wave would have added
~20 new ids and ~20 living citizens, taking the count to ~41, not 21.
(The diary's "No migrants came this season" line is year 126, not 129,
and is not cited as 129 evidence.)

Consequence: the LP-21 fix did not give the planner 21 living citizens
to save. Its tick-1 decisions (distress log naming 11, gather ok=1 with
7 jobs, bed, dig, farm plot — decisions 1346–1351, 1352–1357,
1358–1363, identical across all three runs) were aimed at a fort with
one dying dwarf. The gather worked; the food it produced could not save
a dwarf who will not eat.

## 3. Is 219020 special? No — the death tick is what varies by lineage

Logem's death tick in year 129, from the raw watcher log
(`UNIT_DEATH`, unit 5073):

| Death tick | Observed fall | Lineage |
|---|---|---|
| 164456 | textviewer 164460 (first fall, 129-05-26) | Original playthrough |
| 208977 | textviewer 208980 (21:49 — the "crash" that was a fall) | 20:44 / 21:12 DF lineage |
| **219017** | textviewer/export_region 219020 (×8 falls) | **07-03 / 07-13 lineage** |
| 223700 | export_region 223710 (00:14 fall) | 04-22 restore (23:32) |

The observed fall tick is the death tick + 3 (208977→208980,
219017→219020, 164456→164460 is +4; 223700→223710 is +10, the poller
was slow that time). The death tick is deterministic *within* a lineage
(the 07-03 save's RNG state is frozen, and the 0-decision replays
reproduce it) and different *across* lineages — because the original
04-22→07-03 playthrough had a working planner making decisions, while
the restores replay it with 0 decisions, so the RNG state at 07-03
diverges. That is the whole of the "determinism": a fixed RNG state in
the save, not a special tick. (The 162830 falls are the exception that
clarifies the rule — see §5.)

## 4. Most likely cause of Logem's death (the killing blow)

**Not directly recorded.** The candidates, in order:

1. **Thirst / starvation from insanity (leading).** Logem is insane
   (mood ≠ `None` — proven by the sane-only `isCitizen` exclusion) and
   has stopped eating/drinking: the Bed postcondition quotes the live
   game text `Logem Uzolònul, Farmer cancels Eat: Went insane.`; the
   distress list has him `starving/thirsty/exhausted/stressed`; a
   melancholy dwarf's thirst counter climbs 1/tick to a lethal threshold,
   which is deterministic given his counters in the save — consistent
   with a fixed death tick per lineage.
2. **Ghost-battering wounds (contributing, possibly the final blow).**
   The last report before the fall is ghost Dastot battering Logem at
   t208746 (~10k ticks before the death); the Store's diagnosis for the
   *first* fall (164456) was "died of wounds (1 wound in the last
   sample)". Wounds were present; whether the final blow was a wound or
   thirst is not in the record.

What would have settled it — the fall textviewer's epitaph text, or the
game's death announcement — was never captured: the LP-17 dialog advance
dismisses the fall textviewer without recording its text (no
`dialog_dismissed` journal entry exists for any fall textviewer), the
reports snapshot at 217193 predates the death, and `world.db`
`unit_history` is empty (0 rows), so no per-tick counters survive.

## 5. Open tension (not resolved by the evidence)

The 162830 falls (20:32–20:47 UTC 2026-11-29, `textviewer` then
`export_region` at 162830) have **no** `UNIT_DEATH` for 5073 anywhere
near 162830 in the raw log, and no `citizen_gone` for 5073 at 162830
(the only one is evt-11720 at the first fall). The LP-22 correction's
reading — the game's extinction check fired when the last citizen went
insane — is consistent with that absence. But in the 07-03 lineage the
fort survived Logem's insanity (he is insane at 217193) until his death
at 219017. The recorded evidence does not resolve why: the exact tick
Logem went insane in the 07-03 lineage is not recorded (the `Went
insane` cancellation is undated in the evidence), so it is possible he
went insane only at ~219017 itself, or that the check fires on insanity
only under conditions the 07-03 lineage did not meet. This matters for
the fix (below): if insanity alone ends a fort with one citizen, keeping
Logem merely *alive* is not enough — he must also be sane, or the fort
needs a second living citizen.

## 6. Verdict, falsification, fix direction

**Verdict.** Game-over by extinction, not a crash, in every observed
219020 fall. Logem — the only living citizen — dies at 219017 in the
07-03/07-13 lineage; the fort falls at 219020. The "21 citizens" are
ghosts counted by the LP-21 fix; no migrants arrived at 129-07-01.
219020 is not special; the death tick is lineage-determined.

**What would falsify it.**
- A 219020 fall in which Logem is alive afterward (a post-fall collect
  listing 5073, or a `UNIT_DEATH` for a different unit at 219017). The
  raw log shows only 5073 dying at 219017.
- A 219020 fall from a save in which the fort has a second living
  citizen (his death would not end the fort). No such save exists in the
  record — every 07-03/07-13 replay has the same 1-living-citizen state.
- A fall at 219020 with no death at 219017 in the raw log (the 00:30
  fall is the weak point here: no poller screens, inferred from watcher
  continuity only).

**Fix direction (do not restore 07-03 or 07-13 again — both are proven
dead ends; Logem dies at 219017 in every replay, 8 falls).**
1. **P0 — ghost exclusion in the collect.** `isCitizen(u, true)` counts
   ghosts. The collect must exclude ghosts (ghost flag / profession
   check — the harness already has `find_ghosts` and a ghost briefing;
   the citizen list must not include them). Until this lands, every
   population count, distress list, bed target, and "citizens" claim is
   ghost-inflated, and the planner will keep "saving" a fort of ghosts.
   The snapshot must report living citizens separately from ghosts, and
   "1 living citizen" must be a P0 attention item.
2. **P0 — the planner must key survival rules on living citizens**, and
   Rule 1d / the survival rules need a branch for "last dwarf insane":
   gathering food cannot save a dwarf who will not eat. The real levers
   are memorial slabs for the battering ghosts (the LP-13 slab chain,
   still unbuilt — stone is 0, which the dig cannot fix while Logem
   cancels every dig) and, failing that, accepting the fort is lost.
3. **Capture the fall textviewer text.** The LP-17 dialog advance should
   read and journal the textviewer content before dismissing it. That
   epitaph is the evidence that would have settled thirst-vs-wounds, and
   it is currently thrown away on every fall.
4. **Next experiment (pins the killing blow; needs a live call).**
   Restore 07-13, run a tight live collect loop on Logem from 217193 to
   219017, and record his thirst/hunger/wound counters per tick. Thirst
   hitting the lethal threshold at 219017 → thirst; a wound event at
   219017 → ghost battering. Do not do this as a background fall — it is
   a deliberate replay of a known death and needs the coordinator's call.
   (Note: the watcher guard is tripped, so a replay will not
   auto-resurrect; a manual restore is required either way.)
5. **The DF exit(1) after the unload** is secondary (the fall is the
   cause) but worth a note: every fall becomes a supervisor restart loop
   on the missing `world.sav`. The watcher + guard handled it; no action
   beyond what VG-10/VG-12 already cover.

## Evidence index (all read, none modified)

- `~/.config/df-agent-harness/events.jsonl` (12,331 lines): all
  `export_region`/`textviewer` mode events (complete fall inventory);
  the 21-`citizen_new` burst at tick 217193; the 19-`citizen_gone` flood
  at 00:58:18; the 01:17:42 and 01:23:06 falls.
- `~/.config/df-agent-harness/journal.db`: decisions 1346–1363 (the
  identical 6-decision tick in all three 07-13 runs); `daemon_events`
  (resurrections 1–3, watcher continuity `last_tick=219017`, the
  01:27:22 `fort_resurrection_guard` trip); no `game_over` kind exists.
- `~/workspace/df-agent-harness/third_party/df_47_05/dfh-events.jsonl`
  (3,893 lines, watcher raw log): `UNIT_DEATH` 5073 at y129 t164456,
  t208977, t219017 (×10 replay copies), t223700; `UNIT_DEATH` rows
  confirming 12 of the 19 ghosts' deaths; no 5073 death at 162830.
- `~/.config/df-agent-harness/world.db`: `snapshots` (21 citizens at
  217193, ghost-battering report t208746); `deaths` (1,586 rows; death
  rows for all 21, none at absolute tick 52231820); `unit_history`
  empty (0 rows — no counters survive).
- `journalctl -u urist-daemon.service` / `-u urist-df-main.service`:
  tick-1 lines (6 decisions, 2 ok, 217193), `dialog advance failed:
  connection closed by server` at 00:59:13 and 01:09:13, DF pids 2650
  (00:59:16) and 4299 (01:09:17) exited status 1, reload loop-failures
  on `load-save: Can't find save`.
- `~/workspace/df-agent-harness/logs/df-crashes/*`: `dfhack-20261130-004856.log:297`
  `Aborted` (00:30-fall DF, post-unload); no `Aborted`/segfault in the
  23:09 fall's `dfhack/stderr-20261129-231013.log`.
- Fallen saves' `events-dfhack.log` (DFHack state-change log):
  `SC_MAP_UNLOADED` → `SC_WORLD_UNLOADED` in order for the 23:09,
  23:31, and 00:58 falls; all five preserved fallen saves hold
  `world.dat`, no `world.sav`.
- `src/dfagent_harness/lua/units.lua:18-20,73-77`,
  `units_lite.lua:50`, `status.lua:16`, `probe_fort_loaded.lua:20`
  (worktree `lp23-diagnosis` @ `2c93a9c`): the `isCitizen(u, true)`
  call sites and the (refuted-for-the-`true`-call) "isCitizen is false
  for the dead" comment.
- Coordinator log + gap register (LP-21, LP-22, VG-10, VG-11, VG-12):
  used as context only; the LP-22 correction (162830 falls were falls,
  not save-path crashes) is independently confirmed here by the raw
  log's absence of a 5073 death at 162830.
