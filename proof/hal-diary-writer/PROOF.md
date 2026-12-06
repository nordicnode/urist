# PROOF — hal-diary-writer track

Branch: `track/hal-diary-writer`, worktree
`/home/mikey/urist-worktrees/hal-diary-writer`, from `origin/main`
@ `2bedeaa`. Date: 2026-12-06. All live work on a scratch fort only;
the live S2 daemon (8766), live fort, and live config were never
touched.

## What was built

A HAL diary writer alongside the existing provider path (nothing
ripped out — rollback is a config flip). Design answers are in
`STATE.md`; the shape:

- New config `diary_writer: "llm" | "external"` (default `"llm"`).
  The daemon's `_record_snapshot` diary block fires only when
  `diary_enabled and diary_writer == "llm"`. In external mode the
  daemon never auto-writes and never auto-GAPs.
- New daemon routes (all gated on `diary_writer == "external"`,
  409 `DIARY_WRITER_NOT_EXTERNAL` otherwise):
  `GET /v1/diary/pending`, `GET /v1/diary/feed?date=`,
  `POST /v1/diary/entry`, `POST /v1/diary/gap`.
- The POST route rebuilds the feed with `build_diary_feed` and
  validates with the same `_validate_ai_entry` the provider path
  uses (`store_validated_entry` in `diary.py`), stores via
  `write_ai_body` + ledger. Failed validation writes a GAP marker
  itself (`write_failure_marker`) and returns 422; a thin feed
  returns 422 `DIARY_FEED_THIN` + GAP marker. No provider imports
  anywhere in the new path (AST-level test, not a grep).
- `scripts/hal_diary.py` (stdlib only): `pending`, `feed`,
  `post`, `gap`. Token from `DFH_AGENT_TOKEN` or the state dir,
  never printed. Exit 0 ok, 1 daemon/HTTP/token failure, 2 bad
  flags/local shape validation.
- `docs/HAL_DIARY_WORKER.md`: the runner brief (15-min cadence,
  oldest pending first, one day per visit, must-nevers, rollback).

## Offline gates

- New tests `tests/test_hal_diary.py`: **36 passed, 30 subtests
  passed** (parse-date table, entry/gap shape tables, GAP vs real
  entries, pending-days bounds, store-validated-entry, daemon
  config, full route tests against a local test server, zero-
  provider-traffic AST test).
- Full offline suite, the exact AGENTS.md invocation
  (`.venv/bin/python -m pytest tests/ -q
  --ignore-glob='tests/*_live.py' -k "not TestBriefingsLive and
  not TestCatalogLive and not TestDiagnoseLive and not
  TestSitesLive and not TestTasksLive and not TestWikiLive"`):
  **7142 passed, 2 skipped, 13 deselected, 1562 subtests passed
  in 258.38 s** (2026-12-06).
- `ruff check` clean on every changed file (`diary.py`,
  `daemon.py`, `server/routes_diary.py`, `server/handler.py`,
  `server/__init__.py`, `scripts/hal_diary.py`,
  `tests/test_hal_diary.py`).

## Live rig (scratch, his machine)

- Scratch DF tree `/home/mikey/urist/scratch/hal-diary-writer`
  (copy of the bridge tree), display `:110`, DFHack RPC 5010,
  HTTP 8796, state dir
  `/home/mikey/urist/scratch/hal-diary-writer/state`.
- Pristine save `gen2-region7-00332-0-00337-04-08` restored.
  GUARD 1 OK at load: focus `dwarfmode/Default`, date 337-04-08,
  paused, 32 citizens, drink 828, food 59, wood 199.
- Scratch daemon pid 2967153, launched with scrubbed HOME
  `/tmp/hal-diary-nohome` (empty). Config (read back from the
  state dir): `decider: "external"`, `diary_writer: "external"`,
  `diary_enabled: true`, `loop_paused: false` (resumed after
  launch). `diary_enabled: true` is deliberate: it proves the
  `diary_writer` gate alone stops auto-writes.
- Rig scripts: `proof/hal-diary-writer/start_scratch.py`,
  `launch_scratch_daemon.py`, `scratch_tools.py`,
  `stop_scratch.py`, `zero_traffic.py`, `diary_check.py`,
  `wait_day.py` (superseded — see note below), `feed_facts.py`,
  `check_thin.py`.

## Live sequence (all via `scripts/hal_diary.py` vs daemon 8796)

### 337-04-08 — broken entry GAPs, good entry lands

1. `feed --date 337-04-08` → writable True. Feed: 11 of 32
   wounded, 29 wounds total, no new wounds today; drink 828→825.
2. BROKEN post (claimed twelve wounded, thirty-one in total):
   **422 `DIARY_ENTRY_REJECTED`**, request `0db5e9a5c6c7` —
   "diary AI entry claims 8 wounds but the feed says 29".
   The validator rejected on the *per-dwarf* phrasing, not the
   planted errors: "cleaned all day with eight wounds on him"
   does not bind the count to Aban (the number must sit in an
   adjacent carrying construction — "Aban Godensat carries eight
   wounds"). GAP marker written to diary.md; `diary_error`
   journaled.
3. GOOD post (1102 chars, Aban's count in the carrying form):
   **200 ok**. Entry landed with ledger
   `Drink: 828 -> 825 Food: 59 -> 57 Wood: 199 Stone: 0
   Citizens: 32`; GAP marker replaced; `diary_entry` journaled;
   day left pending.

### 337-04-09 — explicit gap, broken entry GAPs, good entry lands

1. `feed --date 337-04-09` → writable True. Feed: 13 of 32
   wounded, 32 wounds total, 4 new wounds today across 4
   dwarves (Bëmbul, Etur, Udib, èrith, one each); food 59→38.
2. `gap --date 337-04-09` (explicit gap route): **200 ok,
   gap: true**. Marker written; `diary_error` journaled.
3. BROKEN post (same prose, counts right except the day
   phrasing shared a sentence with a totality phrase):
   **422 `DIARY_ENTRY_REJECTED`**, request `4443efb76b3e` —
   "diary AI entry claims 4 wounded but the feed says 13 of 32
   are". The totality check scans the whole sentence, so "all
   four of the newly hurt" in a sentence containing "in total"
   was read as an all-time claim. GAP marker stayed in place.
4. GOOD post (845 chars; day claims in their own sentences):
   **200 ok**. Ledger `Drink: 828 -> 822 Food: 59 -> 38
   Wood: 199 -> 198 Stone: 0 Citizens: 32`; marker replaced.

### 337-04-11 — real entry (death, no name)

1. `feed --date 337-04-11` → writable True. Feed: 13 of 32
   wounded, 33 wounds total, no new wounds today; one dwarf
   died with no name or history recorded; clothier's shop,
   planting, and turnips all worked; 23 idle, 9 working.
2. GOOD post (766 chars): **200 ok**. Ledger `Drink: 822
   Food: 38 Wood: 198 Stone: 0 Citizens: 32`.

### 337-04-12 — thin feed GAPs on the route's own 422

1. `feed --date 337-04-12` → writable False:
   "no fresh per-dwarf record; no decisions; no fresh stocks".
2. Post attempt: **422 `DIARY_FEED_THIN`**, request
   `5442cd17999c` — "feed too thin or stale: no fresh per-dwarf
   record, no usable lite record, no decisions, and no fresh
   stocks". GAP marker written by the route; `diary_error`
   journaled. The day stays pending with `has_gap_marker: true`
   (a later real entry replaces the marker).

## Final diary state (diary_check.py, fixed — see below)

- diary.md: **4 entries** — 337-04-08 REAL, 337-04-09 REAL,
  337-04-11 REAL, 337-04-12 GAP. Verified by direct read
  (headings + bodies), not only the checker.
- diary.html regenerated, 8077 bytes, contains all four dates.
- Journal: **7 diary events**, all HAL-prefixed, in order:
  04-08 error (rejected), 04-08 entry, 04-09 gap, 04-09 error
  (rejected), 04-09 entry, 04-11 entry, 04-12 error (thin).
- `pending`: `last_real_entry: 337-04-11`,
  `current_date: 337-04-23`, pending from 337-04-12 (GAP
  marker present) onward.

## Zero provider traffic

- `proof/hal-diary-writer/zero_traffic.py`: daemon env
  `HOME=/tmp/hal-diary-nohome`, directory contents `[]`;
  **provider markers in daemon log: 0** (case-insensitive grep
  for freeinference/freepi/deepseek/provider over
  `/tmp/hal-diary-daemon.log`, 67 lines).
- Journal `model_failure` details: only
  "no_hal_decision: no HAL decision waiting" — a HAL reason, no
  provider error. HAL tick count 0; every tick fell back to the
  rule engine (`rule no_hal_decision`).
- The daemon never auto-wrote: with `diary_enabled: true` +
  `diary_writer: "external"`, diary.md holds exactly the four
  worker-made entries above, and every journal diary event is a
  worker post. The gate alone stops auto-writes.

## Two things found live (both fixed / recorded)

1. **Validator phrasing traps** (validator working as designed;
   the entries were wrong, not the checks). A HAL worker writing
   prose must use the adjacent carrying form for per-dwarf wound
   counts ("Aban Godensat carries eight wounds", one dwarf per
   sentence) and must keep day-scoped dwarf claims ("four newly
   hurt") out of sentences containing a totality phrase
   ("in total"). Both traps are now documented in
   `docs/HAL_DIARY_WORKER.md` under "Validator phrasing (learned
   live 2026-12-06)" so the next worker does not re-learn them.
2. **`diary_check.py` regex bug**: with `re.S`, `.*` in the
   heading pattern swallowed whole entries and the checker
   reported one merged entry. Fixed to `[^\n]*` for the heading
   words; the checker now reports all four entries correctly.
   Diary.md itself was always correct — verified by direct read.
   `wait_day.py` was also superseded during the run: the snapshot
   digest has no `Date:` line, so waiting on it times out; the
   pending endpoint is the correct clock (the fort advanced
   ~15 in-game days in ~27 min while the waiter timed out).

## Honest gaps

- **04-10 was skipped**: writable, still pending. The run
  worked oldest-first through 04-09, then jumped to 04-11 (the
  death day) and 04-12 (the thin case) for proof coverage.
  Production worker order is oldest-first; 04-10 is not lost,
  just unwritten.
- **04-13 and 04-14 are also thin** (same reason as 04-12,
  found by `check_thin.py`) but were not posted; 04-12 is the
  live thin-feed case.
- **Featured dwarves were 0 on 04-08, 04-09, and 04-11** (the
  scratch Store's sparse sampling detects no changes), so the
  validator's featured-dwarf check was vacuous live. It is
  covered by the offline route tests (real Store + real routes,
  feed byte-identical to `diary_prompt(feed)`), where featured
  dwarves are present.
- The thin-feed GAP path is proven live by the 04-12 422; the
  offline route test proves the same path with a real Store.
- No live deploy, no live config flip, no cron created — the
  coordinator gates and cuts over.
