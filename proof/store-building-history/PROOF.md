# PROOF — store building history (gap R3-P1-1)

## Status: PARTIAL — implementation + offline tests done, LIVE PROOF NOT DONE

Wind-down (2026-12-07 ~07:29 PT): Mikey is taking development local;
the VM-side coordinator stops here. This branch is committed and pushed
as a partial result. The code is complete and the offline suite is green
(or its result is recorded below), but the live scratch-fort proof was
never run. **Do not merge on this proof alone** — the uniform bar
requires live verification, and that leg is still open for the local AI.

## Verdict: IMPLEMENTED (code) / UNPROVEN LIVE

Scope-first audit found a real consumer, so this is not a refutation:

- `store.py` recorded no building history: the only "building" refs
  were comments (lines 571-579, the `earliest_unit_z` pin, which
  consults live building level first). The `snapshots` table holds
  only the latest rendered TEXT per section — no structured building
  data, no history.
- "Carpenters unmapped" is STALE/REFUTED: the mapping exists in four
  places (`actions.py:150` `"carpenter"` -> subtype `"Carpenters"`,
  `affordances.py:149`, `moods.py:192`, `daemon.py:12136`), and every
  live consumer resolves `"Carpenters"` against the live snapshot
  (planner `_workshop`/`_workshops`, `actions.py:5560/5774`,
  `materials.py:workshop_id`, affordances `_has_built`).
- The ONE real consumer of durable building identity is the diary's
  workshop map (`diary.py:2509`, `read_workshop_map` in
  `day_events.py:626`): the only consumer that reads building identity
  from a durable record rather than the live snapshot, and its source
  — M1 run logs (`m1-*.jsonl`) — only records workshops built by
  M1-driver runs. Workshops built by the live loop never appear, so
  their completions fall back to "a workshop job". The feed builder
  receives store + journal + paths, NOT the live snapshot, so it
  cannot use live state for a past day.
- Not consumers: fortress history's "buildings created" counts
  successful build DECISIONS from the journal (`daemon.py:5050`) —
  counts by action, no per-building identity needed; the
  `store.py:571` pin needs only "does the fort have buildings" live.

## What was built

- `src/dfagent_harness/store.py`: new `building_history` table
  (id, type, subtype, center_json, first_seen_tick, last_seen_tick);
  `record_buildings(tick, buildings)` — upsert per id, first_seen
  kept, last_seen moves, same-id-different-building restarts
  first_seen, malformed entries fail open; `buildings_in_range(
  start, end)` — alive at any point in the range; `clear_timeline`
  also wipes `building_history` (a dead timeline's buildings would
  misdate the new one).
- `src/dfagent_harness/assembler.py`: `_sample_state_at` ingests the
  live buildings list into the store at the daily sample (one place);
  a missing buildings section records nothing.
- `src/dfagent_harness/day_events.py`: `workshop_map_from_store(
  store, tick_start, tick_end)` — pos -> {id, kind} for workshops
  alive in the range, kind is the subtype; fail open.
- `src/dfagent_harness/diary.py`: `build_diary_feed` unions the
  store map (first, day-bounded) with the run-log map (fallback for
  pre-history builds, e.g. the 04-01 still); store wins a position
  both claim. `_workshop_display` handles subtype forms
  ("Carpenters"/"Still") identically to catalog keys.
- Planner live workshop reads untouched (live state stays live).

## Offline tests (new, 15)

- `tests/test_store.py::TestStoreBuildingHistory` (7): first-seen
  kept / last-seen moves; first seen one day, in history the next;
  demolished building stays in history with first-seen date;
  malformed input fails open; same-id new subtype restarts
  first-seen; `clear_timeline` wipes history; bad bounds.
- `tests/test_day_events.py::TestWorkshopMapFromStore` (5):
  workshops map by centre with subtype kind, furnaces excluded;
  day-bounded (built-after-day excluded, demolished-before-day
  excluded); missing store/method is empty; malformed rows skipped;
  non-list history is empty.
- `tests/test_diary.py::TestWorkshopDisplay` (2): subtype forms.
- `tests/test_diary_feed.py::TestFeed` (2): feed workshops read
  store history; union with run logs, store wins a conflict.
- Targeted run: 15 passed. Ruff clean on all touched files.

## Full offline suite

Exact AGENTS.md invocation:
`.venv/bin/python -m pytest tests/ -q --ignore-glob='tests/*_live.py'
-k "not TestBriefingsLive and not TestCatalogLive and not
TestDiagnoseLive and not TestSitesLive and not TestTasksLive and not
TestWikiLive"`.
Result: exit 0 — **7644 passed, 2 skipped, 13 deselected, 1708
subtests passed in 379.91s** (full log: /tmp/store-bldg-offline.log).

## Live proof — NOT DONE (open leg)

A scratch stack was started (see stack.json) and reached GUARD 1/2 OK
(clean base 125-04-01, paused, 7 citizens, drink 38, food 32,
wood 123, stone 0; daemon healthy on :8797, DF reachable, DF 0.47.05 /
DFHack 0.47.05-r8), but the build_workshop live leg never ran before
the wind-down. Still to prove, on a scratch fort, by the local AI:

1. Build a carpenter's workshop via the harness (live-loop path, NOT
   M1 logs), wait for it to complete.
2. Show `building_history` in the scratch world.db holds it with
   subtype `Carpenters` and a first-seen tick on the build day.
3. Show `read_workshop_map` on a logs dir with no M1 record of the
   build returns nothing for its position, while the store map
   (and the diary feed's `workshops` for that day) contains it —
   i.e. a completion at its centre now names the carpenter's
   workshop instead of "a workshop job".
4. Show a demolished workshop stays in history with its first-seen
   date (second scratch leg, or same fort after demolishing).

## Teardown verification

Stack recorded in `scratch/store-building-history/stack.json`.
Torn down with `scripts/teardown_scratch.py teardown --stack
<stack.json>` after pushing. Verification (PIDs gone, ports/display
free) is recorded here at teardown time:

- Xvfb :121 (pid 80547): GONE (kill -0 fails)
- DF (pid 80560, cwd scratch df dir): GONE
- Daemon (pid 81283, :8797): GONE (SIGTERM, exited gracefully)
- Ports 5021 (RPC) / 8797 (HTTP) free; /tmp/.X11-unix empty
  (:121 socket gone). Teardown script: "stack
  'store-building-history' is DOWN (all pids gone, ports free)",
  exit 0.
- Note: the :98/5001/8770 (m1-stall-counter-reset) and :120/5020
  stacks are also down at verification time — those tracks are
  winding down concurrently under the same instruction; my
  teardown log names only my three PIDs and touched nothing else.

## Branch

`track/store-building-history`, base `origin/main` @ 126b781.
