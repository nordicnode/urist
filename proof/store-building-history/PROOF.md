# PROOF — store building history (gap R3-P1-1)

## Status: COMPLETE — implemented, live-proven on VM scratch, suite green

2026-12-08: development resumed on the VM. The branch was rebased
onto `origin/main` @ 6485fc7 BEFORE the live proof (clean rebase,
no conflicts; `store.py` had changed on main since the old base
126b781), so the live proof ran the final code. For the push, the
same tree was reconstructed as a fast-forward merge of
`origin/main` into the previously pushed branch tip (5464ef4) —
never force-push — and verified tree-identical to the rebased
proof tip (`git diff` empty). The live leg left
open by the 2026-12-07 wind-down is now proven, including
demolished-building persistence. One extra root-cause fix landed
from the live run (bus completion `pos`, below).

## Verdict: IMPLEMENTED + LIVE-PROVEN

Scope-first audit (2026-12-07) found a real consumer, so this is
not a refutation:

- `store.py` recorded no building history: the only "building"
  refs were comments (the `earliest_unit_z` pin). The `snapshots`
  table holds only the latest rendered TEXT per section.
- "Carpenters unmapped" is STALE/REFUTED: the mapping exists in
  four places (`actions.py` `"carpenter"` -> subtype
  `"Carpenters"`, `affordances.py`, `moods.py`, `daemon.py`), and
  every live consumer resolves `"Carpenters"` against the live
  snapshot.
- The ONE real consumer of durable building identity is the
  diary's workshop map (`read_workshop_map` in `day_events.py`):
  its source — M1 run logs (`m1-*.jsonl`) — only records
  workshops built by M1-driver runs. Workshops built by the live
  loop never appear, so their completions fell back to the vague
  phrase. The feed builder receives store + journal + paths, NOT
  the live snapshot, so it cannot use live state for a past day.

## What was built

- `src/dfagent_harness/store.py`: new `building_history` table
  (id, type, subtype, center_json, first_seen_tick,
  last_seen_tick); `record_buildings(tick, buildings)` — upsert
  per id, first_seen kept, last_seen moves, same-id-different-
  building restarts first_seen, malformed entries fail open;
  `buildings_in_range(start, end)` — alive at any point in the
  range; `clear_timeline` also wipes `building_history`.
- `src/dfagent_harness/assembler.py`: `_sample_state_at` ingests
  the live buildings list into the store at the daily sample (one
  place); a missing buildings section records nothing.
- `src/dfagent_harness/day_events.py`: `workshop_map_from_store(
  store, tick_start, tick_end)` — pos -> {id, kind} for workshops
  alive in the range, kind is the subtype; fail open.
- `src/dfagent_harness/diary.py`: `build_diary_feed` unions the
  store map (first, day-bounded) with the run-log map (fallback
  for pre-history builds); store wins a position both claim.
  `_workshop_display` handles subtype forms ("Carpenters"/
  "Still") identically to catalog keys.
- `src/dfagent_harness/day_events.py` (2026-12-08, found live):
  bus `job_completed` rows now carry their `pos` through the
  merge instead of hardcoding `pos: None`. The bus event carries
  the completion position, but the merge dropped it, so a
  bus-only completion could never join the workshop map and read
  "constructing a building" even with the Store history naming
  the workshop. Malformed pos is dropped, never a crash.
- Planner live workshop reads untouched (live state stays live).

## Offline tests (new, 18)

- `tests/test_store.py::TestStoreBuildingHistory` (7):
  first-seen kept / last-seen moves; first seen one day, in
  history the next; demolished building stays in history with
  first-seen date; malformed input fails open; same-id new
  subtype restarts first-seen; `clear_timeline` wipes history;
  bad bounds.
- `tests/test_day_events.py::TestWorkshopMapFromStore` (5):
  workshops map by centre with subtype kind, furnaces excluded;
  day-bounded (built-after-day excluded, demolished-before-day
  excluded); missing store/method is empty; malformed rows
  skipped; non-list history is empty.
- `tests/test_day_events.py` bus-pos (3, 2026-12-08): bus
  completion pos carried through (live-observed fixture:
  ConstructBuilding at [96, 109, 175]); malformed pos dropped
  (5-shape table); group pos dropped when completions span two
  places.
- `tests/test_diary.py::TestWorkshopDisplay` (1): subtype forms
  match catalog keys.
- `tests/test_diary_feed.py::TestFeed` (2): feed workshops read
  store history; union with run logs, store wins a conflict.
  (15 as originally landed + 3 bus-pos = 18.)

## Full offline suite

Exact AGENTS.md invocation:
`.venv/bin/python -m pytest tests/ -q --ignore-glob='tests/*_live.py'
-k "not TestBriefingsLive and not TestCatalogLive and not
TestDiagnoseLive and not TestSitesLive and not TestTasksLive and not
TestWikiLive"` (run with the main repo venv; worktrees have no
`.venv` of their own).
Result 2026-12-08: exit 0 — **7661 passed, 2 skipped, 13
deselected, 1708 subtests passed in 343.91s**. Ruff clean on all
touched files plus the proof driver.

## Live proof — DONE 2026-12-08 (VM scratch only)

Fresh scratch stack: Xvfb :121 (pid 21092), DF RPC 5021 (pid
21108, cwd this worktree's `scratch/store-building-history/df`),
daemon HTTP 8797 (pid 21604), fresh state dir
`~/.config/df-agent-harness-scratch-storebldg-live`. Ports/display
verified free before start; stack recorded with
`scripts/teardown_scratch.py record` at startup
(`scratch/store-building-history/stack.json`). Driver:
`proof/store-building-history/live_proof.py`; raw records:
`proof/store-building-history/live-proof.jsonl`. DF 0.47.05 /
DFHack 0.47.05-r8 (daemon health). Clean base
region2-00125-04-01 restored fresh: paused, 7 citizens, drink 38,
tick 101323 (125-04-01). The clean base already has a Carpenters
(id 7, centre [93, 105, 175], stage 3), so the proof built a
SECOND carpenter's workshop and tracked it by id.

Sequence: daemon started loop-paused with diary off (no model
calls) and an empty store (`building_history` 0 rows, `trends`
0 rows) → build via the daemon HTTP action → resume loop so the
planner tick's daily sampler ingests → feed checks → demolish →
resume for a post-demolition sample → day-bounded feed checks.

1. **Build via the harness.** `POST /v1/actions/build_workshop`
   {kind: carpenter, pos: [95, 108, 175]} (top verified site from
   `GET /v1/sites`; a first guessed site [89, 105, 175] was
   refused site-not-free, no state change). Result ok: "carpenter
   workshop #8 built at [96, 109, 175] (construction_stage 3)",
   tick 101323 -> 102400, paused after. Bus completion event:
   ConstructBuilding, job 87, worker 5410 (the CARPENTER holder),
   pos [96, 109, 175], tick 102399 (125-04-02, day start 102000).
2. **Store history row, build-day first-seen.** First planner
   tick after resume (tick 1 done, game tick 102400) sampled:
   `building_history` row id 8, type Workshop, subtype
   **Carpenters**, center_json `[96, 109, 175]`,
   first_seen_tick **50502400** (= 125*403200 + 102400) — one
   tick after the completion tick (abs 50502399), same in-game
   day as the build. Next sample moved last_seen to 50505469,
   first_seen unchanged.
3. **Diary feed reads the store; run-log map misses it.** With
   an empty run-logs dir, `read_workshop_map` returned `{}` (no
   centre), while `workshop_map_from_store` for the build day
   returned both carpenters, and `build_diary_feed` for
   125-04-02 carried `workshops` including
   {pos [96, 109, 175], id 8, kind Carpenters}. The completion
   phrase against the store map: **"the carpenter's workshop"**;
   against the run-log map: "constructing a building" (the vague
   form). End to end in the rendered diary prompt:
   **"Finished: Lòr Mebzuthkin finished the carpenter's
   workshop."** (This is where the bus-pos drop was found and
   fixed: before the fix the feed completion carried no pos and
   the prompt line could not name the workshop on the bus path.)
4. **Demolished-building persistence.** `POST
   /v1/actions/deconstruct_building` {building_id: 8} ok at tick
   106965 -> 107074; building no longer listed. After a further
   planner-tick sample (trends max abs 50507074, other rows'
   last_seen moved there), row id 8 persists with first_seen
   50502400 and last_seen frozen at 50505469. Feed for the build
   day (102000) still includes id 8; feed for a post-demolition
   day (106800) excludes it (workshops then: id 7 Carpenters,
   id 10 Loom — the planner's own build, also recorded).

Known sampler convention, unchanged by this track: a catch-up
sample stamps missed days with the state first observed after
they ended, so a building completed during a multi-day daemon
gap can be first-seen stamped at an earlier missed day's end.
The proof sequence above avoided the gap (first sample on the
build day); the convention itself is the pre-existing LP-8
behaviour for trends/unit history and is not altered here.

## Teardown verification

Torn down with `scripts/teardown_scratch.py teardown --stack
scratch/store-building-history/stack.json`, exit 0: "stack
'store-building-history' is DOWN (all pids gone, ports free)".

- Daemon pid 21604 (:8797): SIGTERM, exited gracefully — GONE
  (kill -0 fails).
- DF pid 21108 (cwd scratch df dir): SIGKILLed — GONE.
- Xvfb pid 21092 (:121): SIGTERM, exited — GONE.
- Ports 5021 (RPC) / 8797 (HTTP) free; :121 socket gone from
  /tmp/.X11-unix (only another track's X122 remained).
- Other tracks' stacks were not touched (their DF/Xvfb processes
  were left alone throughout).

## Branch

`track/store-building-history`, based on `origin/main` @ 6485fc7
(tree-identical to the rebased proof tip; see Status). Not
merged — the coordinator merges.
