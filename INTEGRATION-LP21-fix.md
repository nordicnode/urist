# LP-21 fix: the harness sees (and saves) an insane dwarf

Status: FIX (offline only — no daemon, no live tests, no RPC, no
game touched). Worktree `lp21-fix`, branched from `f403608`.
Diagnosis: `INTEGRATION-LP21-diagnosis.md` (commit `0954d5e`).

## TL;DR

The collect now counts insane citizens (`isCitizen(u, true)` in all
four Lua files), the planner gains a no-able-worker survival rule
(1d) that emits gather/brew/cook instead of going silent, the
dig-held log no longer depends on the dig site, areas-warm failures
are journaled and the areas are warmed once at daemon start, and
the gather box anchors on the fort centre when the citizen list is
empty. The flipped diagnosis tests pass, 26 new tests pin the fix,
and the full offline gate is green (counts below).

## 1. What changed

### (1) Collect: `isCitizen(u)` → `isCitizen(u, true)` — 4 Lua files

- `src/dfagent_harness/lua/units.lua` (:73 citizen branch, :166
  non-citizen re-check), `units_lite.lua` (:50, :91),
  `status.lua` (:11), `probe_fort_loaded.lua` (:16).
- r8 semantics verified from the vendored tarball
  (`third_party/downloads/dfhack-0.47.05-r8-Linux-64bit-gcc-7.tar.bz2`,
  `hack/docs/docs/dev/Lua API.txt`):
  > `dfhack.units.isCitizen(unit[,ignore_sanity])` — "The unit is
  > an alive sane citizen of the fortress; wraps the same checks
  > the game uses to decide game-over by extinction, with an
  > additional sanity check. You can identify citizens, regardless
  > of their sanity, by passing `true` as the optional second
  > parameter."
  > r8 changelog: "`isCitizen()` now optionally ignores insane
  > citizens instead of always ignoring insane citizens."
- So `true` drops **only** the sanity check: the extinction
  checks (alive, own civ/group, fort membership) still apply, and
  visitors, animals and hostiles are still excluded. The
  non-citizen re-check in `units.lua`/`units_lite.lua` passes
  `true` too, so an insane citizen is not misclassified as a
  visitor/wildlife. The citizen record already carries `mood` /
  `mood_name`, so the insane dwarf arrives labelled
  (Melancholy/Raving/Berserk) — the label is kept, not added.
- `probe_fort_loaded.lua`: `ok` (`n_cit > 0`) now counts a living
  insane dwarf as loaded — correct, because game-over is the
  game's call (`export_region`), not the guard's. `status.lua`'s
  population headline now reports him too (the snapshot's
  population fallback reads this count).

### (2) Planner: survival rule for a fort with no able worker (1d)

`src/dfagent_harness/planner.py`, new Rule 1d (after 1c, before
Rule 2), plus helpers `_is_mood_insane` / `_able_workers` and the
`_SURVIVAL_GOAL_KEYS` set.

- Trigger: `has_s and has_u`, at least one living citizen present,
  and **zero able workers** — every citizen stress category ≤ 1
  or mood-insane (`mood` in {5,6,7} or `mood_name` in
  {Melancholy, Raving, Berserk}). The trigger is the
  no-able-worker condition itself, not a stock line: with nobody
  able to work the fort's stocks only fall, so the designation/job
  goes out now and stands for any recovery/lucid interval or the
  next migrant wave. (That is what makes the 04-22 tick-1 bar
  reachable: food 19 / drink 26 sit above the warn lines and the
  trends are comfortable, yet the sole citizen is at breaking
  point — a critical-only trigger would stay silent there, exactly
  the failure being fixed.)
- Actions, in order: cook (kitchen + food critical + no
  PrepareMeal queued) → brew (drink critical + idle Still +
  brewable + barrels) → gather (food gather, or brewing gather
  when drink is critical, no brewable plants, food is not
  critical and a kitchen exists) → P1 log (`needs:no-able-worker`)
  when nothing can be queued. Only `designate_gather` /
  `queue_job` — **never dig, never a labor toggle**: the stress
  hold is correctly scoped (diagnosis H4) and this rule does not
  fight it. A genuinely dead fort (no citizens) stays silent.
- Placement is 1d, not after 2b2, so the brew/cook branches are
  live: placed after the level/trend rules they could never fire
  (rules 2/2b emit the same actions on the same keys first, and
  the sort-then-dedup keeps the first copy). The shared goal keys
  (`drink:brew`, `drink:gather`, `food:cook`, `food:gather` +
  `:trend` variants) mean a failed gather/brew backs off under
  one key whichever rule proposed it. The no-survival-action-yet
  check is belt-and-braces for a future rule move — at 1d no
  survival decision can exist yet in the tick.
- The stock/workshop reads (`citizens`, `drink_warn`, `drink`,
  `stills`, `still`, `food_warn`, `food`, `kitchen`) are hoisted
  above 1d out of rules 2/2b — same values, one definition.
- Malformed input: `_able_workers` never raises (non-dict
  citizen, missing/non-dict stress, non-int/out-of-range category
  all read as NOT able — the same fail-closed direction as
  `stress.classify`). `_distressed` was hardened the same way
  (non-dict citizen skipped; non-dict counters/stress read as
  empty) — it used to raise `AttributeError` on a string stress
  section, which would have killed the tick the new rule's
  fixtures exercise. `rank_candidates` / `assess_threat` still
  raise on malformed citizens (GLM T3b-2 residual, out of scope
  for this track — the tests pin the boundary: `_able_workers`
  never raises; `decide()` tolerates malformed *fields* on dict
  citizens).

### (3) Planner: dig-held log decoupled from the dig site

`planner.py` §5. The able-miner check (`dig_allowed` over the
MINE holders) now runs whenever `has_s and stone == 0` — with or
without a site — and the hold log fires when stone is 0, no miner
can dig, at least one citizen lives, and no unblocked drink
decision exists. The DIG action still needs a site; only the log
is decoupled. Two catches, both tested:

- The check must run with no site: my first cut gated the whole
  computation on citizens-present, which left `_dig_allowed`
  True on a 0-citizen fort — and the deep-dig action then fired
  on a dead fort. The computation is now unconditional on
  stone==0, so a dead fort never digs itself.
- A malformed MINE holder no longer raises `TypeError` out of
  `decide()`: the dig is held with an "unreadable" reason.

### (4) Daemon: areas warm is observable and non-fatal

`src/dfagent_harness/daemon.py`, `_derive_sites` +
`_warm_areas` (new) + one call in `start()`.

- `_derive_sites`: the on-demand warm's `except` now journals
  `daemon_error` "areas warm failed: {exc}" (and "areas warm
  returned no areas" for an empty result) instead of returning
  None silently. The tick continues with no sites, as before.
- `_warm_areas()`: warms once (calls `server.get_areas()`,
  which populates the server's `spatial_cache` itself), journals
  `areas_warmed` ("N areas cached at start") on success and
  `daemon_error` on failure, no-ops when the cache is already
  warm, returns False with no server. `start()` calls it after
  the server is created and before the planner thread starts, so
  the first planner tick is never blind. A failed warm never
  fails start — the tick-time warm still runs.

### (5) Daemon: gather box without citizens

`daemon.py`, `_derive_gather_box`: the early `if not citizens:
return None` is gone. The box now anchors on the fort centre
(`placement_anchor`: building centroid first, then the areas'
Surface bbox centre via `_ground_levels`) when the citizen list
is empty. With no anchor at all (no buildings, no areas, no
citizens) it still returns None, and the probe never runs. The
citizen-position fallback is hardened with an `isinstance`
check. Note the LP-20 comment in `_derive_sites` already
anticipated this shape (`from_pos=None` by design).

### (6) Food-gather scoring — FLAGGED, not built

The gather box is scored by **brewable** count, not edible
count (diagnosis H2). NOT fixed here: `probe_plants.lua` emits
only a `brewable` flag (raw `DRINK` flag) — there is no edible
flag to score by, so a food-scored box needs a probe change
plus a scoring change, not a one-line fix. **Live-prove item
for the coordinator**: verify what the 141996–161956 gathers
actually hauled before building it (see §4).

## 2. Tests

- Flipped `tests/test_lp21_diagnosis.py` (4 tests): the 0-citizen
  fixture stays `[]` — it is now the empty-fort invariant (a
  genuinely dead fort decides nothing); the 07-03 fixture (insane
  Logem listed + gather box) yields `food:gather` + distress +
  dig-held; the 04-22 fixture yields `food:gather` (survival rule)
  + distress + dig-held — an action, not log-only; the sane
  control is unchanged.
- New `tests/test_lp21_fix.py` (26 tests): (a) Lua call-shape
  pinning (no bare `isCitizen(u)` in the 4 files; exact
  `isCitizen(u, true)` counts; mood label still emitted;
  non-citizen re-check passes true); (b) survival rule fires
  gather/brew/cook with zero able workers, never dig/toggle,
  silent with an able worker, silent on a dead fort, logs instead
  of silence with no box; (c) dig-held with `dig_site=None`,
  not on a dead fort, malformed miner holds without raising;
  malformed-input tables for `_is_mood_insane` / `_able_workers`
  / `decide()`; (d) warm failure + warm empty journaled,
  `_warm_areas` success/failure/already-warm/no-server; (e)
  gather box anchors on buildings, on areas without buildings,
  None with no anchor at all.

## 3. Gate

Exact offline invocation from AGENTS.md (run in the worktree,
main repo's `.venv` — the worktree has no `.venv` of its own):
`.venv/bin/python -m pytest tests/ -q
--ignore-glob='tests/*_live.py' -k "not TestBriefingsLive and not
TestCatalogLive and not TestDiagnoseLive and not TestSitesLive and
not TestTasksLive and not TestWikiLive"` — **2631 passed, 2
skipped, 13 deselected, 320 subtests passed** (148.79 s).
`ruff check` — **all checks passed**. No live proof claimed: live
verification is the coordinator's job (§4).

## 4. Live proof for the coordinator (NOT done here — offline track)

1. Reload the 129-04-22 save with the collect fix: tick 1 must
   show `citizens=1` **and** a survival decision
   (`food:gather`, designate_gather) in the journal — not
   log-only. (Offline, the 04-22 fixture yields exactly that.)
2. Run the replay and confirm Logem is **not** insane at tick
   ~162830 (stress trajectory changed by the food/drink actions)
   **and** the fort is alive past tick 219020. Determinism cuts
   both ways: if he still goes insane despite (1), the
   stress-recovery gap (diagnosis H3) is the next track, not a
   re-run of this one.
3. Confirm the areas warm at start: a fresh daemon's tick 1 has
   a dig site / sites (journal `areas_warmed`), and a warm
   failure shows up as `daemon_error` "areas warm failed"
   instead of silent blindness.
4. Confirm the gather box on a fresh run derives from the fort
   centre even before any citizen is visible (journal: a
   `designate_gather` on the first ticks after a 07-03 restore).
5. H2 (food-gather scoring): before building the edible-scored
   box, verify live what the 141996–161956 gathers actually
   hauled — if the haul was brewables while food stayed 0, the
   food-scored variant is the follow-up.

## 5. Known edges (flagged, not fixed here)

- The level/trend survival actions (rules 2/2b/2b2) do not gate
  on citizens: a zero-citizen snapshot handed a gather box still
  gets a trend gather. Pre-existing behaviour, unchanged by this
  fix — but fix (5) newly makes a box derivable for a *truly*
  dead fort, so a dead fort can now receive a trend gather
  designation (it fails harmlessly at the action layer — the
  game is over — and backs off). If the coordinator wants the
  "no work for a dead fort" invariant to hold universally, the
  follow-up is to gate the survival actions on ≥1 living citizen.
- `rank_candidates` / `assess_threat` still raise on malformed
  citizens (GLM T3b-2 residual). This track hardened only the
  paths its own fixtures exercise (`_able_workers`,
  `_is_mood_insane`, `_distressed`, the §5 miner check).
- No diary/`dwarves.py` change: the diary feed recovers
  automatically once the collect lists Logem again (diagnosis
  §2.4, verified by code reading). LP-8 owns the diary.
- Stress protocol untouched (H4: correctly scoped — the
  survival rule issues gather/brew/cook only, never dig or labor
  toggles). Scoring, watcher, supervisor units untouched.
