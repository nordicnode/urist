# VG-15 — Dead-not-risen exclusion in the collect

Branch `vg15-dead-exclusion`, from origin/main `5273168`
(VG-14: ghost exclusion in the collect). Offline track: no
daemon, no live game, no RPC, no scenario gens, no live tests.
Do not push — the coordinator gates the commit alone,
live-proves after merge, and pushes.

## Why

VG-14 excluded ghosts (`isGhost`) from the citizen count, but
`dfhack.units.isCitizen(u, true)` ALSO counts DEAD units that
have not risen as ghosts. Live probe (coordinator, dfhack-run,
named ids, 2026-11-30 02:20-02:23 UTC, main fort, year 129 tick
126939, active_total 69): of the 21 units passing
`isCitizen(u, true)`, only Logem Uzolònul (unit 5073) is actually
alive (ghost=false, killed=false, dead=false). 8 are ghosts
(ghost=true, killed=false, dead=true). 12 are KILLED non-ghosts
(ghost=false, killed=true, dead=true): Rakust Cattenaval 5408,
Ral Dalzatolin 5413, Cog Letmossazir 1778, Moldath Talinnomal
2704, Amost Kùsushat 5678, Kogan Tekkudrigòth 2672, Solon
Bimlegon 2485, Olon Melbillùbrit 5068, Avuz Nishzuntûr 5067,
Shorast Bomrekishen 5064, Atîs Ginettun 6241, Kikrost
Ingishkonad 6557. The snapshot therefore still reported "13
living citizens" (13x inflated), /v1/status population read 13,
gate 2 passed on a wrong count, the P0 "Only 1 living citizen
left" attention item did not fire, and planner rule 1d2 did not
fire. The arithmetic that closes the proof: 8 ghosts + 12
killed-not-yet-risen at 04-22 = 20 ghosts at 07-03 (LP-23).

The snapshot's exception needs for Rakust ("hungry, very
thirsty") and Ral ("very hungry") are frozen counters on dead
records and do NOT prove life — needs are never a liveness
signal.

## The dead predicate — verified, not guessed

`dfhack.units.isDead(unit)` exists in the vendored DFHack
0.47.05-r8: the Lua API doc
(`third_party/df_47_05/hack/docs/docs/dev/Lua API.txt`) says
"The unit is completely dead and passive, or a ghost. Equivalent
to `dfhack.units.isKilled(unit)` or `dfhack.units.isGhost(unit)`";
`isKilled` is "The unit has been killed". This is the predicate
used throughout. Why `not isDead` and not `not isKilled and not
isGhost`: isDead is exactly that disjunction in one doc-grounded
predicate, so one check covers both dead classes and a future
caller cannot forget half of it. The ghost branch still runs
first (a ghost is dead too, and stays in the ghosts list); the
citizen branch additionally requires `not isDead` as
belt-and-braces against a reorder.

## What changed

### 1. Dead-not-risen exclusion in the collect (P0)

- `src/dfagent_harness/lua/units.lua` — a `dead` /
  `dead_count` list between the ghost and citizen branches:
  `isDead(u) and isCitizen(u, true)`, checked after ghosts and
  before citizens; the citizen branch requires `not isDead(u)`.
  The bucket is citizen-scoped (the `isCitizen` gate): a dead
  animal/visitor still classifies below exactly as before.
  The neither-branch `isCitizen` re-check keeps a dead citizen
  out of visitors/wildlife. Reconciliation now sums
  `#citizens + #ghosts + #dead + #hostiles + #wildlife +
  #visitors + #livestock`. The compact dead record is
  `{id, name, race, profession, pos, kind='dead', role='dead'}`.
- `src/dfagent_harness/lua/units_lite.lua` — same partition
  (dead records carry `profession` inline, like the ghost
  records, since its `compact()` has none).
- `src/dfagent_harness/lua/status.lua` — `population.dead`
  added; `population.citizens` is the LIVING count. The jobless
  count sits inside the citizen branch, so the isDead exclusion
  fixes its inflation automatically (a dead jobless corpse no
  longer counts as an idle citizen).
- `src/dfagent_harness/lua/probe_fort_loaded.lua` — `n_dead`
  counted separately, reported as `dead`; `ok = n_cit > 0 and
  wagon >= 1` now living-gated against dead-only forts too: a
  fort of only dead-not-risen does NOT pass gate 2.
- `src/dfagent_harness/assembler.py` — `_status` reports "N
  living citizens, M ghosts, D dead" when ghosts or dead exist
  (a zero class is omitted, so the VG-14 ghosts-only line and
  the no-dead/no-ghost line are both byte-identical); the total
  fallback sums the dead in; new `_dead_line()` (count + up to
  20 names + "and N more", the mirror of `_ghost_line()`);
  `_units` names the dead and handles dead-only / ghosts+dead
  with no citizens ("Units: no living citizens. …"); the
  exception list is built from the citizens list only, so a dead
  dwarf's frozen need counters never surface as distress;
  `_units_compact` includes the dead when present.
- `src/dfagent_harness/planner.py` — `_summary` carries
  `dead` / `dead_count` alongside `ghosts` / `ghost_count`
  (non-list reads as no dead, never an error). No rule logic
  changed: rules 1d/1d2 and the P0 attention item key off the
  citizen list, which is living-only now.
- `docs/OBSERVE.md` — `population` gains `dead`; the `units`
  table gains the `dead` / `dead_count` row; the `citizens` row
  states the dead are never here. The frozen-needs warning
  ("never use needs as a liveness signal") is recorded there.

### 2. What needed NO change (verified, not assumed)

- `/v1/status` population: `routes_health.status` returns
  `"population": s["citizens"]` from `state_summary`, and the
  summary's citizen count is the living-only collect list — so
  population reads 1 with no code change. Pinned by a test that
  asserts the seam string in `routes_health.py` and the summary
  count on the 04-22 fixture
  (`test_status_route_reads_living_count`).
- `fort_reload.is_fort_loaded` (gate 2): reads the
  `/v1/status` population int; a dead-only fort reports 0 and
  fails. Pinned end-to-end through `state_summary` in the gate
  tests.
- Planner rules 1d/1d2 and the P0 attention item: no logic
  change. Pinned: rule 1d fires its food gather for the
  breaking sole citizen with the dead present (no 1d2); rule
  1d2 fires once he goes insane (no gather/brew/cook, reason
  names the 11 ghosts, never a dead dwarf); the slab route
  names a ghost from the state list (Olon Medtobalod, the
  first), never a dead dwarf; the P0 item fires first on the
  1-living-with-dead state.
- `slab.find_ghosts`: returns exactly the 11 ghosts on the
  04-22 fixture — the dead are not ghosts yet, and their
  professions carry no "Ghostly " prefix, so the fallback scan
  cannot mistake them either (pinned by
  `test_find_ghosts_ignores_dead`).

### 3. Other consumers — audited, each ruled out or fixed

Grepped for `isCitizen` and `citizen_list` across `src/`:

- `daemon.py` (state-summary population, idlers, citizen
  positions for the gather box / surface-z): reads the
  living-only summary/list — fixed by the collect, no change.
- `attention.py` (threat distances from citizen positions),
  `assembler._sample_state_at` (population trend + per-citizen
  samples via `dwarves.record_citizens`), `acceptance.py`
  (population deltas), `routes_journal.py` (population
  recount): all read the living-only citizen list — no change.
- `briefings.py`: the "1 living citizen" briefing text already
  says the count is living dwarves only — no change.
- `slice.lua`: `isCitizen(u)` bare, used only for the map
  glyph (`d` vs `u`) in a rect render — a display glyph, not a
  count, and it uses the bare call VG-14 never touched. Left
  alone; a dead unit rendering `d` in a slice is cosmetic and
  out of this fix's scope.
- `act_labor.lua`: `isCitizen(u)` bare, targets one unit by id
  or name from a planner decision — the planner only ever names
  units from the living-only citizen list. Left alone.
- `probe_unit.lua`: single-unit informational probe (`is_cit`
  flag on one unit) — not a count. Left alone.
- `probe_item_values.lua` / `probe_seeds.lua` / `stocks.lua` /
  `wealth.lua`: `isCitizen(holder)` classifies an item's holder
  for stock accounting — not a citizen count. Left alone.
- `dwarves.record_citizens`: samples the citizen list the
  collect hands it — living-only post-fix. No change.

### 4. VG-14 tests updated (expectation changes, stated here)

- `tests/test_vg14_ghost_exclusion.py` — `CITIZEN_FILES`
  2/2/1/1 → 3/3/2/2: the new dead branch also calls
  `isCitizen(u, true)` (the bucket is citizen-scoped).
  `test_ghost_check_precedes_citizen_check` now pins the
  branch head and checks the `not isDead` continuation
  separately (the branch spans two lines).
- `tests/test_lp21_fix.py` — `COLLECT_FILES` 2/2/1/1 →
  3/3/2/2, same reason.
- No other VG-14 expectation changed: the ghosts-only and
  no-ghost snapshot lines are byte-identical (pinned by the
  existing exact-match tests plus the new
  `test_status_empty_dead_list_unchanged`).

## Tests

New `tests/test_vg15_dead_exclusion.py` (28 tests):

- (a) Lua call shape, pinned statically: 2 `isDead(u)` code
  calls per file (dead branch + citizen branch), ghost/citizen
  counts unchanged apart from the dead branch's `isCitizen`
  call; branch order ghost < dead < citizen in all four files;
  `dead` / `dead_count` emitted; reconciliation includes
  `#dead`; `status.lua` population has `dead`; the probe
  reports `dead` and gate 2 still gates on living only.
- (b) Snapshot: "1 living citizens, 11 ghosts, 12 dead" (and
  never "13 citizens" / "21 citizens"); dead-alone earns the
  "living" qualifier; empty dead list renders byte-identically;
  jobless/idle is living-only ("(1 idle, 1 wounded)"); the
  Units dead line names Rakust/Ral while their frozen counters
  (attached to the dead records at 99999) produce NO Exceptions
  section; dead-only and ghosts+dead no-citizen forms;
  `_dead_line` malformed table; compact form; `state_summary`
  partition (citizens 1, ghosts 11, dead 12, dead ids exactly
  the 12); malformed dead reads as none; `find_ghosts` ignores
  the dead; malformed dead never raises.
- (c) Gate 2: dead-only fort fails (through `state_summary`),
  1-living-with-dead passes; the /v1/status seam pinned.
- (d) Planner: 1d fires its food gather for the breaking sole
  citizen with the dead present (goal set exactly
  `{food:gather, needs:distress, expansion:dig:held}`, as
  LP-21); 1d2 fires once he is insane (no gather/brew/cook,
  reason names "11 ghost(s)", never Rakust/Ral); slab route
  names Olon Medtobalod; dead-only fort decides nothing (LP-21
  inputs: no dig site, no sites, no gather box).
- (e) Attention: P0 item first on 1-living-with-dead (12 items:
  1 P0 + 11 ghost items), names Logem + insane, "11 ghost(s)",
  never names a dead dwarf; breaking variant fires without
  "insane"; dead-only fires no P0 item.

Fail-without-the-fix, verified: with `src/dfagent_harness/lua/`
reverted to VG-14, all 5 LuaCollectTests fail (assertion
errors, not collection errors); with `src/` reverted to VG-14
the module fails at collection (missing `_dead_line`), and the
old assembler on the fixture renders no "12 dead", no dead
line, a compact form without dead, and no `dead_count` key
(checked in `/tmp/vg15-prefix-check/check_old.py`, kept out of
the repo). The planner/attention tests pin branch behaviour on
the fixed partition — their fail-without-fix lives upstream in
the collect (a hand-built fixture cannot see the collect bug),
which is stated here, not hidden.

Fixture note (corrected by the coordinator's gate, 2026-11-30
02:38 UTC — the track had the 5068/5082 pair crossed): the
04-22 fixture has 11 ghosts — the 8 the probe named among the
21 isCitizen-passing units (Olon Medtobalod, Lòr, Zulban,
Mestthos, Bomrek, Dastot, Catten Tiristkol, Mûthkat) plus the 3
ghosts in active that do NOT pass `isCitizen(u, true)` — the
isGhost-first branch already catches those, which is why VG-14
reported them. Their live identities are now confirmed
(coordinator probe, dfhack-run, 2026-11-30 02:38 UTC, main
fort, tick 126939, all 11 ghosts enumerated): Äs Oslanlumash
Vathezoddom (5407), Litast Aknùbònul (1700), Sazir Zozstukos
Ralûthtûrdug (5679) — all isCit=false. The fixture uses the
real ids/names (no stand-ins); the earlier draft's stand-ins
(ids 9001–9003) and the crossed 5068/5082 pair (Olon
Melbillùbrit is the killed 5068, Catten Tiristkol is the ghost
5082) are corrected in the fixture. The 8/11 split is
consistent with the coordinator's bar (ghosts=11) and the probe
(8 isCitizen-passing ghosts).

Pre-existing, found while testing, NOT fixed here: if a caller
hands `decide()` a gather box for a citizen-less fort, the trend
rule still fires `food:gather:trend` — verified on the no-dead
shape too (the trend rules never check citizens). The daemon
derives no gather box with no citizens, so the live path is
unaffected; the dead-only test uses the LP-21 inputs. Flagged
for a future track, not silently fixed in this one.

## Gate

Offline invocation from AGENTS.md, in the worktree, main repo's
`.venv`:
`.venv/bin/python -m pytest tests/ -q --ignore-glob='tests/*_live.py' -k "not TestBriefingsLive and not TestCatalogLive and not TestDiagnoseLive and not TestSitesLive and not TestTasksLive and not TestWikiLive"`

- First full run: 2718 passed, 2 skipped, 13 deselected, 339
  subtests — 1 failed:
  `tests/test_lp21_fix.py::LuaCollectTests::test_no_bare_iscitizen_call_remains`
  (its `COLLECT_FILES` pin, 2/2/1/1, predated the dead
  branch). Fixed by updating that pin to 3/3/2/2 with a VG-15
  note — the same expectation change as the VG-14 file, missed
  on the first pass because the pin lives in a third file.
- Final run (after the fix): **2719 passed, 2 skipped, 13
  deselected, 339 subtests passed** (VG-14's run was 2691
  passed — +28, the new VG-15 tests).
- `ruff check src tests`: **All checks passed!**

## Pre-push self-review (gate, done before committing)

Re-read the full diff as a critic. Findings:

1. Stale comment in `assembler._status`: the VG-14 sentence
   "The 'living' qualifier appears exactly when ghosts exist"
   was contradicted by the VG-15 behaviour (dead alone earns
   the qualifier). Rewrote the block to state ghosts OR dead.
   Fixed before committing.
2. Third `isCitizen(u, true)` pin found by the suite, not by
   the review: `test_lp21_fix.py` carries its own copy of the
   count pin (see Gate). Updated, suite re-run green. Lesson
   recorded: the call-count pin lives in three test files
   (LP-21, VG-14, VG-15) — a future collect change must update
   all three.
3. No other findings: every function taking untrusted input
   validates types (`_dead_line` mirrors `_ghost_line`'s
   isinstance guards; every `units.get("dead")` read coerces a
   non-list to `[]`, never raises); every error path degrades
   to "no dead" / no line, never a raise; no duplicated blocks
   beyond the intentional `_ghost_line`/`_dead_line` mirror
   (the codebase's existing pattern); no stale comments or docs
   found on a grep for the old invariant phrasing; every new
   path has an OFFLINE test (Lua static, snapshot, summary,
   gate, planner, attention, malformed tables).

## Live-proof bar (for the coordinator)

Fort already loaded paused at 129-04-22 tick 126939; loop held.
After merge, on that fort:

- Snapshot Population line: `1 living citizens (1 idle, 1
  wounded), 11 ghosts, 12 dead, 37 animals, 0 hostiles, 69
  active units (reconciled).` — short form `1 living citizens,
  11 ghosts, 12 dead, 0 hostiles`. (The `37 animals` is the
  test fixture's number, inherited from the LP-21 `_state`
  default — the probe gave only active_total 69. The bar is the
  1/11/12 split and `reconciled = true`, not the animal count;
  if live animals differ, only that segment moves.)
- Snapshot Units section: `Units: 1 citizens.` + `Ghosts (11):`
  line + `Dead — not yet risen (12): Rakust Cattenaval, Ral
  Dalzatolin, Cog Letmossazir, Moldath Talinnomal, Amost
  Kùsushat, Kogan Tekkudrigòth, Solon Bimlegon, Olon
  Melbillùbrit, Avuz Nishzuntûr, Shorast Bomrekishen, Atîs
  Ginettun, Kikrost Ingishkonad.` — and NO Exceptions entry for
  Rakust/Ral (their frozen hunger/thirst must not appear).
- `/v1/status` population = **1**; gate 2 passes on living 1.
- P0 attention item fires: "Only 1 living citizen left: Logem
  Uzolònul — insane, will not eat or drink. 11 ghost(s) haunt
  the fort. …" — first item.
- Planner rule 1d fires while Logem is breaking (food gather,
  as on the 04-22 restore); rule 1d2 fires when he goes insane
  at t163527 (log-only "last dwarf insane", no gather/brew/cook).
- Reconciliation: `reconciled = true` on the units section
  (1 + 11 + 12 + hostiles + wildlife + visitors + livestock =
  69).
- The 3 ghosts beyond the probe's 8 named ones are confirmed
  (coordinator probe 2026-11-30 02:38 UTC, all 11 ghosts
  enumerated live): Äs Oslanlumash Vathezoddom (5407), Litast
  Aknùbònul (1700), Sazir Zozstukos Ralûthtûrdug (5679) — all
  isCit=false. Live-proof confirms the snapshot's Ghosts (11)
  line names these three (plus the 8 citizen-ghosts) and no
  other ids.
