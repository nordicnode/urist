# PROOF — insane-dig-allowed: does `dig_allowed` admit an insane miner?

Branch: `track/insane-dig-allowed`, base `origin/main` (0fa60a5 after
fast-forward 2026-12-07 — see Scope note).
Worktree: `/home/hatch/workspace/df-agent-harness-worktrees/insane-dig-allowed`.
Do NOT merge — coordinator gates and merges. Deploy waits for wake.

## Scope note (coordinator heads-up, 2026-12-07 ~13:54 PT)

The sibling track `insane-holder-counts` (branch `track/insane-holder-counts`,
tip `bb41c35`, in the coordinator's gate at the time of writing) ALSO fixed
`stress.dig_allowed` to skip insane miners, with `dig_block_reason` naming
the mood, plus the planner `_holders` comprehensions and `slab._has_labor`.
Checked 2026-12-07 ~14:00 PT: `origin/main` does NOT have it yet
(`dig_allowed` there is still the category-only gate), so this track
proceeds as briefed. At verdict time origin/main is re-checked: if the
sibling fix has merged, this track re-verifies it live and closes as
re-verified/already-implemented rather than duplicating it; if this
track's live work finds a gap the sibling fix misses (e.g. a category
>= 2 insane holder it does not exclude), that gap is the result.
This track does NOT touch `_holders` / `_has_labor` (sibling's scope)
and does NOT do the LP-21 six-copies shared-helper refactor.

**Update 2026-12-07 ~15:00 PT (verdict time): the sibling fix HAS
merged.** `origin/main` is now 0fa60a5 (merge 253ada4
"insane-holder-counts", gate 7d7f2dc; plus c6b6913 gate updating the
1d2 stone-0 tests). `dig_allowed` on `origin/main` now skips insane
holders via `_is_insane` (mood 5/6/7 or mood_name in
{Melancholy, Raving, Berserk}) and `dig_block_reason` names the mood
— exactly the fix this brief describes for the YES case. Per the
coordinator's instruction this track did NOT re-implement it: the
branch was fast-forwarded to 0fa60a5 and the merged fix was
re-verified live (legs below). This track's own contribution is the
live proof that the gap is real (E3c) plus two live-grounded offline
tests (tests/test_stress.py) using the reachable insane-at-category-3
record — the merged tests use only the VG-49 level-50000/category-2
fixture, which E1 proved is not a reachable game state.

## Question

`stress.dig_allowed(miners)` returns True when any MINE holder has
`classify()[1] >= ABLE_MIN_CATEGORY` (2). The planner builds
`_mine_holders` by labor only (no insanity filter) and `prerequisite.py`
uses the same gate for dig-site readiness. Can an insane dwarf
(mood 5/6/7) be category >= 2 at all — i.e. is the exposure real,
or is it fully masked by the category gates (both live insane dwarves
are category 0)?

## Live proof — scratch fort, VM only

Stack: Xvfb :116 (pid 2395), DF RPC 5016 (pid 2431), daemon HTTP 8801
(pid 3657, STOPPED after startup — its pause guard re-paused the game
while the loop was paused, freezing E2's clock; the unpaused legs run
against DF + Xvfb by RPC only, pause-flag management via the harness
`set_paused` RPC, never a dialog keystroke). Save: clean base
`region2-00125-04-01` restored from `saves-clean` (never written to).
Live S2 daemon/fort and the year-run-336 stack (both on Mikey's asleep
machine) never touched. Stack file:
`scratch/insane-dig-allowed/stack.json` (daemon pid recorded dead —
stopped deliberately; teardown treats it as already down).

Note: the VM itself restarted at ~13:42 PT mid-E2 (uptime 0 on
re-check; the whole cell rebooted, all stack PIDs dead). The stack
was re-started from scratch (new PIDs above); the scratch save was
restored fresh from `saves-clean`; E2's partial log survived in the
workspace. E2 was re-run from the top after the restart.

### E1 — the classifier, pinned live twice over (DONE)

The question reduces to a number: category >= 2 ⟺ stress level <= 24999.

1. **Unit-mutation probe** (`probe_thresholds.lua`, unit 5407 Äs
   Oslanlumash, sane, orig level 286/cat 3, restored after): writing
   `soul.personality.stress_level` to each probe value and reading
   `dfhack.units.getStressCategory(u)` gives 100000→0, 99999→0,
   50000→0, 49999→1, 25000→1, 24999→2, 10000→2, 9999→3, 0→3,
   -10000→3, -10001→4, -25000→4, -25001→5, -50000→5, -50001→6,
   -100000→6. Original level restored (verify read: cat 3).
2. **Pure-classifier probe** (`probe_classifier.lua`, read-only):
   `dfhack.units.getStressCategoryRaw(level)` over the same range
   returns the identical mapping, and `dfhack.units.getStressCutoffs()`
   returns `{0: 50000, 1: 25000, 2: 10000, 3: -10000, 4: -25000,
   5: -50000, 6: -100000}` — the game's own cutoff table.
   The classifier takes a level only: it has no mood input, so it is
   mood-independent by construction. Whether the GAME ever produces
   (insane, level <= 24999) is a state question, answered by E2/E3.

Corollary, recorded because it corrects the record: **VG-49's
"Raving with category 2" fixture is internally inconsistent with the
real classifier** — its level 50000 reads category 0 live, not 2.
The fixture remains a valid unit test of the mood-exclusion logic
(if such a record ever arrived), but it is not a reachable game
state via level 50000. A category-2 insane dwarf needs level
<= 24999, not merely "calmer than breaking".

Baseline (clean base, tick 101323, paused): 7 citizens, all sane
(mood -1), all category 3, stress levels 0–296. Sole MINE holder:
Äs Oslanlumash (5407, Miner, stress 286).

### E2 — stress-triggered insanity (IN PROGRESS at last edit)

Set 5407's stress to 100000 (paused), unpaused, polled every 30 s.

- **The break path DOES engage on a directly-set level.** At tick
  105593 (~4.3k ticks in, ~3.5 in-game days at the cap) the game
  announced `Äs Oslanlumash, Miner is stumbling around obliviously!`
  (announcement type `STRESSED_CITIZEN`, read live from
  `df.global.world.status.announcements[4]`, year 125 time 105593 —
  between E2 polls t=30.2 tick 104836 and t=60.5 tick 107776).
  Per the DF wiki ("Mental breakdown"): Obliviousness is a TEMPORARY
  breakdown — the dwarf cancels his job and stumbles around until he
  regains composure; "if unchecked, this can repeat until the dwarf
  eventually goes stark raving mad". Mood stayed -1 after it: a
  temporary breakdown is not insanity, and the cap does not produce
  instant permanent insanity — it produces repeated temporary
  breakdowns that escalate.
- Stress hovers at the cap with small need-driven moves (99984 →
  100000 → 99964 → 99900 → 99857 → 99873 → 99888 → 99766 → 99632 →
  99500 → 99521 over ~36k ticks, ~30 in-game days). No permanent
  insane mood in that window.
- **Migrant auto-pause froze E2's clock.** At tick 137490 "Some
  migrants have arrived" (announcement [10]) auto-paused the game;
  citizens 7 → 11; E2 polls t=362–604 read the same frozen tick.
  E2 driver stopped (game already paused — safe) and continued as
  E2c with auto-re-unpause.
- E2c (from tick 137490): t=30.3 tick 140531 level 99549, t=60.6
  tick 143535 level 99590, t=91.0 tick 146433 level 99619, mood -1
  throughout. Second temporary breakdown (Oblivious) at tick
  143593. **5407 went permanently insane — "has gone stark raving
  mad!" (mood 6, Raving) at tick 174893** (third escalation;
  "cancels Drink: Went insane" same tick), after ~73k ticks
  (~61 in-game days) at stress ~99500. Last pre-insanity stress:
  99444/cat 0 (tick 173809).
- E2d (post-insanity, 300 s, direct `df.unit.find` reads): stress
  99040 → 98583, category 0 throughout, hovering ~98500–99160;
  thirst/hunger climb monotonically (~3000/30 s each) — he never
  eats/drinks while Raving; trajectory toward death by thirst.
  **Stress-route conclusion: an insane dwarf produced by the
  stress path stays category 0; the category >= 2 window does not
  open on this route.**
- Method note: the citizens probe used `dfhack.units.isCitizen(u)`
  (no second arg), which reads FALSE for a Raving dwarf — 5407
  vanished from E2c polls after insanity (n_citizens 11→10), first
  mistaken for death. Direct read confirmed alive, mood 6, stress
  99160, cat 0, `isCitizen(u)=false`, `isCitizen(u, true)=true`.
  The harness uses `isCitizen(u, true)` and does list Raving
  dwarves. Probe filter, not harness, was the gap.
- **5407 is now dead.** Between the E3c run and the before/after
  leg (tick ~331452), `observe.collect` lists him in `units.dead`
  (only dead entry) — died of thirst, exactly the E2d trajectory
  (like Fikod, who died 334-06-08). Natural game outcome, not
  caused by this track. Consequence: the fort has NO live MINE
  holder at leg time (see below).

### E3 — direct mood-set does NOT engage (DONE as a negative)

Set Lòr Mebzuthkin (5410, Carpenter, stress 0/cat 3) mood=0 (Fey)
via Lua. Mood field read 0 across ~20k ticks (~18 in-game days),
stress 0/cat 3, job None, no "taken by a fey mood" announcement,
no workshop claim (workshop id 7, Carpenters, at 92–94/104–106/
z175; Lòr idle at 126/19/179, no path destination). **A bare
`u.mood = 0` write does not engage the strange-mood machinery.**
Driver: `scratch/insane-dig-allowed/e3_failed_mood.py`.
Mood enum confirmed live: Fey=0, Secretive=1, Possessed=2,
Macabre=3, Fell=4, Melancholy=5, Raving=6, Berserk=7, Baby=8,
Traumatized=9.

### E3b — real forced mood, but it COMPLETED (DONE)

DFHack's `strangemood` plugin exists (`strangemood.plug.so`).
Help: `-force` ignores preconditions; `-unit` strikes the
UI-selected unit; `-type fey|secretive|possessed|fell|macabre`;
`-skill <skill>` forces a skill; limitation: won't trigger if the
selected unit is performing a job. Bare `strangemood` fails:
"Fortress is not eligible for a strange mood at this time - not
enough moodable units." `df.global.ui_selected_unit` does NOT drive
`dfhack.gui.getSelectedUnit()` ("No unit is selected in the UI.",
returns nil), so -unit targeting by id that way is dead. E3b v2
granted without -unit: `strangemood -force -type fey -skill
carpenter`.
Grant worked: **Zasit Bistöklòr (1714, Stoneworker, migrant),
stress 1429, cat 3** — a CALM dwarf. Announcement: "Zasit
Bistöklòr, Stoneworker is taken by a fey mood!" He claimed the
Carpenter's Workshop at tick 288134, "begun a mysterious
construction" at 288735, and **completed the artifact at tick
294246** ("has created Uvares Othôsikudsub, a ashen armor stand!...
has become a Carpenter"). Claim→artifact ≈ 6100 ticks (~61 s
wall). The mood ended normally (mood -1).
Why the fail leg missed: claim detection checked
`job_type == "StrangeMood"` but the real type is
**"StrangeMoodCarpenter"**, and the 30 s poll interval was too
slow for the ~61 s claim→artifact window. No deconstruct fired;
workshop still exists (shops=1).

### E3c — failed real mood on a CALM dwarf: DECISIVE (DONE)

Driver: `scratch/insane-dig-allowed/e3c_real_mood.py` (polls every
5 s; deconstructs workshop 7 the moment the grantee's job starts
with "StrangeMood" or a claim announcement appears; then polls
the grantee every 10 s for mood 5/6/7 plus 5 post-insanity polls;
auto-pause handling programmatic only; whole run in try/finally
so a grant-phase failure still re-pauses).

- Grant: `strangemood -force -type fey -skill carpenter` →
  **Litast Aknûnònul (id 1700, Bowyer migrant), stress 3842,
  cat 3** — calm. Claim seen via job=StrangeMoodCarpenter.
- **First deconstruct was a no-op.** The driver's raw
  `dfhack.buildings.deconstruct(b)` returned ok but changed
  nothing: workshop 7 still listed, `markedForRemoval` false,
  zero DeconstructBuilding jobs, only the mood job on it. The
  game (or DFHack) refuses to queue deconstruction on a
  mood-claimed workshop that way.
- **Real destruction via the harness's own helper.** One-shot
  `actions.deconstruct_building(c, 7)` (act_deconstruct.lua:
  `deconstruct(b)` + `b.flags.almost_deleted = true` + occupancy
  clear) returned ok in 203 ms, building_count 1 → 0. The
  `almost_deleted` flag is what makes the building vanish.
- **Insanity at category 3.** Litast stayed Fey (mood 0) while
  the workshop stood, stress drifting down slowly (3842 → 3291).
  After the workshop vanished (~t=250 s wall, between the
  t=246.6 tick 326950 and t=251.6 tick 327451 polls): t=266.7
  tick 328960 still Fey, level 3286, cat 3; **t=271.7 tick
  329443 mood 5 (Melancholy), level 3291, cat 3, job None**.
  Announcement tick 329300: "Litast Aknûnònul, Bowyer is
  stricken by melancholy!" Post-insanity, 5 polls stable:
  levels 3291 → 3296 → 3301 → 3306 → 3311, category 3
  throughout (ticks 329443–331451). **The game did NOT spike
  stress on mood failure** — his stress kept its slow downward
  drift through the transition.
- **YES. An insane dwarf CAN be category >= 2, live, via the
  failed-strange-mood route, which is stress-independent.**
  Log: `scratch/insane-dig-allowed/e3c-real-mood.jsonl`,
  `e3c-run.log`.

Composition with the dig gate: the exposure additionally needs
the insane dwarf to hold MINE. That composition is sound on live
evidence: insane dwarves keep their labors (Logem, Raving, held
MINE — live, 129 fort and this fort's 5407, Raving Miner, until
his death), and the planner builds `_mine_holders` by labor only.
So a MINE holder who fails a mood becomes an insane holder the
old gate reads as able (category 3 >= 2, words "content").

### Before/after legs — merged fix re-verified live (DONE)

Driver: `scratch/insane-dig-allowed/before_after_leg.py`, log
`before-after-leg.log`, against the worktree code (fast-forwarded
to origin/main 0fa60a5, containing merge 253ada4). Live
`observe.collect` at leg time (paused, tick ~331452):

- Live Litast collect record: `{"id": 1700, "name": "Litast
  Aknûnònul", "mood": 5, "mood_name": "Melancholy", "stress":
  {"level": 3311, "category": 3}, ...}`, `classify` →
  `(3311, 3, 'content')`.
- Live MINE holders: **[]** (5407 dead, see E2 note) → old gate
  False, merged `dig_allowed` False, reason "no miner able to
  dig — no citizen holds MINE; waiting on stress recovery or
  migrants" (the no-holder case, identical under both gates).
- **Composed Litast+MINE** (his live record verbatim, MINE added
  to labors — the composition is the only non-live field, and it
  is labelled as such): BEFORE (old category-only gate)
  **True** — the bug, on a live record. AFTER (merged
  `dig_allowed`) **False**; `dig_block_reason` → "no miner able
  to dig — Litast Aknûnònul is Melancholy (insane, takes no
  orders); waiting on a sane miner (labor toggle or migrants)".
- Composed + a sane able holder: merged `dig_allowed` True,
  reason None — the fix excludes, it does not poison the pool.

### Liaison meeting interlude (resolved, disclosed)

A caravan + outpost liaison arrived at tick 220110; the liaison
meeting opened a text viewer and the topicmeeting screen halted
the sim (tick frozen at 220428, pause_state False — a modal halts
the sim independently of the pause flag). Resolved via the
harness's proven programmatic route `dialogs.advance()` →
`resolve_topicmeeting()` (dipscript jump to the farewell step,
cur_step 3→4, `dwarf_liaison_bye`, next -1; no keystrokes; the
dwarf_liaison script holds no agreement and this fort has no
trade depot; liaison returns next year). The bye textviewer was
dismissed with `dialogs.dismiss_current()`. Clock verified
running (~100 ticks/s), game re-paused, focus dwarfmode/Default.
No game-committing choice; 'meeting' not added to any allowlist.

Related: pauses kept "not sticking" (verified True, then False
minutes later). Root cause: the E3 driver's real PID was 37698
but 37695 (the `$!` of the nohup launch, the wrapper, not the
python) had been killed — the zombie E3 driver survived ~12 min
and kept re-unpausing via its auto-pause handler. Killed 37698
by exact PID; pause now holds. Lesson: after a nohup launch,
confirm the actual python PID via ps, never trust `$!` alone.
Also: never `pkill -f <pattern>` when my own shell command line
contains the pattern — it SIGTERMed my own shell (2026-12-07,
while stopping E3b driver 41579; the driver had already died via
that pkill, confirmed gone by exact-PID check after).

## Verdict

**YES — the gap is real, and the fix is already merged and
re-verified live: RE-VERIFIED / ALREADY-IMPLEMENTED.**

- The question (can an insane dwarf be category >= 2?) is
  answered YES by E3c: Litast Aknûnònul went Melancholy at stress
  3291, category 3, via a failed strange mood — a
  stress-independent route the game does not guard with a stress
  spike. The old category-only gate reads such a holder as able
  (demonstrated live: True on the composed Litast+MINE record).
- The fix (exclude insane holders from `dig_allowed`, name the
  mood in `dig_block_reason`) is exactly what the sibling track
  implemented and the coordinator merged (253ada4, gate 7d7f2dc,
  origin/main 0fa60a5). This track did not duplicate it; it
  fast-forwarded to it and re-verified it live (before/after
  legs above: composed record True → False, reason names
  "Melancholy", sane-holder case still True/None).
- The stress route (E2) does NOT open the window — an insane
  dwarf produced by stress stays category 0 — so the mood-failure
  route is the whole exposure, and it is real.
- This track's own code contribution is two live-grounded offline
  tests (tests/test_stress.py:
  `test_insane_category_three_holder_live_grounded`,
  `test_live_grounded_melancholy_named_not_categorised`) using
  Litast's reachable values (Melancholy, mood 5, level 3291,
  category 3). The merged tests' VG-49 fixture (level 50000 /
  category 2) is not a reachable state (E1: level 50000 reads
  category 0 live); the new tests pin the reachable one.
- No change to `_holders` / `_has_labor` (sibling's scope), no
  LP-21 shared-helper refactor (explicitly out of scope).

Gate results: offline suite green — 7609 passed, 2 skipped, 13
deselected, 1700 subtests passed in 396 s (exact AGENTS.md
invocation, 2026-12-07); `ruff check` clean (ruff 0.17.6);
pre-push self-review in `proof/insane-dig-allowed/SELF-REVIEW.md`
(pass, one defect caught and fixed in review: a swallowed
`def test_mood_name_only_insane_named` line, restored, diff
purely additive +37/−0 in tests).

## Teardown

`scripts/teardown_scratch.py teardown --stack
scratch/insane-dig-allowed/stack.json` (2026-12-07, after the
before/after leg): daemon pid 3657 already gone (stopped
deliberately during E2), DF pid 2431 SIGKILLed, Xvfb pid 2395
SIGTERM/exited. `teardown_scratch.py check` after: exit 0,
"stack 'insane-dig-allowed' is DOWN" — all three PIDs gone,
ports 5016/8801 free, display :116 free. No other track's stack
touched (displays :118/:120, daemons 8803/8804 left running).
Scratch files (drivers, probes, logs, jsonl) remain in
`scratch/insane-dig-allowed/` (gitignored) as the evidence trail;
the save was never written to (clean base restored, never
modified by the track — the fort's own play, including 5407's
death and Litast's melancholy, happened in the scratch copy).
