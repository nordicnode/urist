# PROOF — ra1-weather-combat-dup (RA-1)

## Verdict: REAL, one path remained — fixed

RA-1 ("weather/combat duplication") was reopened by the
uniform-bar audit. The snapshot path was fixed long ago
(`d7cf907`, type-driven since the reports-announcement-type
track), but the audit of every reporting path found one
unfiltered renderer left: `observe.render_text` — the
`dfh-observe --format text` output, documented in observe.py
itself as "the text form is what an LLM agent reads first".
It printed the announcements list and then the whole reports
vector under "Combat reports", so every announcement printed
twice and weather/season lines were labelled combat.

Root fact, live-grounded on scratch (below): the game's
`world.status.reports` vector repeats every announcement.
On the clean base the two lists were **identical** — same ids,
same entries — so any verbatim rendering of both duplicates
everything, not just weather.

## Audit map (current main c3043f0, before this fix)

Source of both lists:

- `src/dfagent_harness/lua/reports.lua:51,55` — collect tails
  `world.status.announcements` and `world.status.reports`
  (20 each) into `reports.announcements` / `reports.reports`,
  each entry carrying `announcement_type`.
- `src/dfagent_harness/lua/watch.lua:129` — eventful REPORT
  watcher over the reports vector, baseline-suppressed.

Consumers:

- **Snapshot Reports section** — `assembler.py:2655`
  `_reports`: announcements printed plain; combat tail
  filtered by shown-key dedup + `_is_weather` (type-first
  WEATHER_*/SEASON_*, prefix fallback, `assembler.py:2641`).
  No duplication. `_reports_trimmed` (`assembler.py:5259`)
  prints only the newest announcement. Attention
  (`attention.py`) carries no report/weather lines at all.
- **Event bus / journal** — `events.py:1938`
  `_diff_reports` iterates announcements then reports under
  one `_seen_reports` set keyed `year|time|text`, so the same
  entry in both lists emits once; the watcher path
  (`events.py:2335`) uses the identical bus dedup key
  `report:year|time|text`, so watcher vs poll collapse to one
  journal event. The announcement-popup capture
  (`daemon.py` `_resolve_announcement_popup`,
  `announcement_popup.announcement_key`) deliberately uses
  the same key format. No duplication (live leg 3 below).
- **Day-events / diary feed** — `day_events.py:857`
  `read_day_events`: bus reports and raw watch-log reports
  merge under one `seen_reports` text set; weather goes to
  its own bucket (`day_events.py:1079,1303`), never also to
  reports; combat chatter is dropped to a count
  (`dropped_reports`, bus path only — the raw path does not
  double-count it). Diary renders the buckets once each
  (`diary.py:3211` Announced, `:3214` Weather, `:3299`
  dropped combat count). No duplication.
- **Text rendering** — `observe.py` `render_text` printed
  both lists verbatim: **duplication, the RA-1 remainder.**

## Fix (minimal, existing pattern)

`observe.py:810` `_combat_entries` + `render_text` now prints
under "Combat reports" only reports-vector entries that are
not already shown as an announcement (same year/time/text),
not weather/season (same type-first rule as
`assembler._is_weather`, kept local because observe is the
low-level layer), and not a repeat of a kept entry. Malformed
non-dict entries are dropped, never a crash. A combat-typed
entry with weather-like text still prints (type wins, same
as assembler). `docs/OBSERVE.md` reports row + text-rendering
note updated. No other path changed.

## Live proof (VM scratch :131 / RPC 5030 / HTTP 8806)

Stack: own DF copy at `scratch/ra1-weather-combat-dup/df`
(rsync of the main DF tree minus saves, clean base
`region2-00125-04-01`, `remote-server.json` port 5030), Xvfb
:131 (pid 64949), DF pid 64963, daemon HTTP 8806 pid 65808,
own state dir (loop paused, diary off, decider rule).
Recorded at startup with `teardown_scratch.py record`
(`scratch/ra1-weather-combat-dup/stack.json`). Live S2 never
touched; no model calls.

**Before** (baseline collect, tick 101323): announcements ==
reports, the identical 4 entries (ids 1–4:
NOTHING_TO_CATCH_IN_WATER, WEATHER_BECOMES_CLEAR "The weather
has cleared." t25960, WEATHER_BECOMES_RAIN "It has started
raining." t68350, SEASON_SUMMER "It is now summer." t100800).
`render_text` printed each **twice** — once under
Announcements, once under "Combat reports (4 total, last 4)".

The fort then ran ~12.7k ticks (101323 → 114057, re-paused):
two new announcements landed (WEATHER_BECOMES_CLEAR t106920,
NOTHING_TO_CATCH_IN_WATER t107160); lists still identical
(6 == 6, overlap 6). No genuine combat entry occurred on
scratch in that window — stated honestly; combat-still-prints
is pinned by the offline test using the live-observed entry
shape, not manufactured live.

**After** (`demo.py`, DEMO-OK, `demo-result.json` in scratch):

1. render_text: each announcement text rendered exactly as
   many times as announced (weather-clear ×2 = two distinct
   announcements t25960/t106920), "Combat reports (6 total,
   last 0)", no announcement text in the combat block.
2. assembler `_reports`: last 3 announcements plain, no
   `combat:` line, no duplicates.
3. Bus journal: exactly 2 report events for the 2 new
   announcements (watcher REPORT rows in dfh-events.jsonl +
   poll diff collapsed), dedup keys
   `report:125|106920|The weather has cleared.` and
   `report:125|107160|There is nothing to catch…`, unique.

## Tests

`tests/test_observe.py` +2 (41 passed in file): the exact
live baseline 4 entries in both lists render once each with
"last 0" combat; a combat entry repeated in the vector
renders once, weather scrolled out of announcements is not
relabelled combat, combat-typed weather text prints, malformed
entries don't crash.

## Suite / lint / teardown

- Full offline suite, exact AGENTS.md invocation
  (main-checkout venv, run in this worktree, base c3043f0):
  **7758 passed, 2 skipped, 13 deselected, 1749 subtests
  passed in 357.97 s**.
- Ruff: `ruff check src/dfagent_harness/observe.py
  tests/test_observe.py proof/ra1-weather-combat-dup/
  start_scratch.py proof/ra1-weather-combat-dup/demo.py` —
  all checks passed.
- Teardown: `teardown_scratch.py teardown --stack
  scratch/ra1-weather-combat-dup/stack.json` — **rc 0**,
  stack DOWN (daemon 65808 SIGTERM graceful, DF 64963
  SIGKILL after cwd verification, Xvfb 64949 SIGTERM; ports
  5030/8806 and :131 free). `check` also rc 0.
- Pre-push self-review: `SELF-REVIEW.md` beside this file.
