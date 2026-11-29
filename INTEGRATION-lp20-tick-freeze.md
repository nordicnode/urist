# INTEGRATION — LP-20 tick freeze + LP-15 diary `date_words` crash

Commit: `468aa67` on branch `track/lp20-tick-freeze` (base `23d227b`), worktree
`~/workspace/df-agent-harness-worktrees/lp20-tick-freeze`. One commit, NOT pushed.
Gate (pristine worktree at the commit alone): offline suite **2276 passed,
2 skipped, 13 deselected, 238 subtests passed** in 139.70s; `ruff check
src/dfagent_harness/ tests/` — **all checks passed**.

## What was wrong (proven live by the coordinator, 2026-11-29 ~20:10–20:30 UTC)

LP-20 — every planner tick failed with `daemon_error: planner tick failed:
'NoneType' object is not iterable`, game frozen at tick 162827, zero decisions
journaled, no `planner_error` events (so `decide()` never raised). Offline
reproduction pointed at `daemon.py:2285` in `_derive_sites`:
`"from": list(from_pos)` with `from_pos=None`.

LP-15 — journal event 3054: `diary.py:3377 write_ai_entry → diary_prompt →
_coverage_lines → date_words(latest_tick, year) → MONTHS[m - 1], IndexError:
tuple index out of range`. `date_of_tick` expects a year-local tick; the
samples' `latest_tick` is an absolute Store tick post-LP-14 (~52,169,870 →
month 1553).

## The insanity mechanism — VERIFIED, not inferred

DFHack 0.47.05-r8's own Lua API docs (shipped in the repo tarball
`third_party/downloads/dfhack-0.47.05-r8-Linux-64bit-gcc-7.tar.bz2`,
`hack/docs/docs/dev/Lua API.txt`):

> `dfhack.units.isCitizen(unit[,ignore_sanity])` — "The unit is an alive
> sane citizen of the fortress; wraps the same checks the game uses to decide
> game-over by extinction, with an additional sanity check. You can identify
> citizens, regardless of their sanity, by passing 'true' as the optional
> second parameter."

> `dfhack.units.isSane(unit)` — "The unit is capable of rational action,
> i.e. not dead, insane, zombie, or active werewolf."

So: Logem (stress 99999, mood=7, tantrum-spiral fort) went insane, and
`isCitizen(u)` returns false for him by default. All other exclusions were
already ruled out live (alive, civ 67, race 572 dwarf, not merchant /
diplomat / visitor / resident). The collect therefore lists 0 citizens while
the fort is alive. `placement_anchor` returns `from_pos=None` BY DESIGN in
that case — its contract is unchanged by this track.

## The three fixes

1. **LP-20, `src/dfagent_harness/daemon.py:2295`** — cache build guarded:
   `"from": list(from_pos) if from_pos is not None else None`. The five
   `find_sites` calls above it already handle `None` (return
   `"reachability_unchecked"`, no verified sites), so the cache now carries
   `None` and the tick completes instead of dying.
2. **LP-15, `src/dfagent_harness/diary.py:2170`** — `_coverage_lines`
   converts the samples' `latest_tick` with `year_tick_of` before calling
   `date_words`. `year_tick_of` is the identity on pre-LP-14 year-local rows
   (< 403200), so legacy samples render the same date. A comment at
   diary.py:2141 pins the opposite side: bus/watch `last_tick` is year-local
   and must NOT be converted (see audit below).
3. **Diagnostics, `src/dfagent_harness/daemon.py:887–897`** — the
   `_planner_loop` except clause now logs
   `f"planner tick failed: {exc}\n{traceback.format_exc()}"` in the journal
   event (same shape as the LP-15 diary diagnostic). `traceback` was already
   imported. The next tick failure names its site instead of costing a
   40-minute hand-diagnosis.
4. **Contract honesty, `src/dfagent_harness/placement.py:1108,1154`** —
   `find_sites`' `from_pos` annotation is now
   `Optional[tuple[int, int, int]]` (it already early-returned on `None`)
   with a docstring line stating `None` means "reachability unchecked".
   No behaviour change.

## Audits (both complete, no other crash sites)

`from_pos` / `list()` / `tuple()` over it, repo-wide:

| Site | Verdict |
|---|---|
| daemon.py:2305 cache build | **THE BUG — fixed** |
| daemon.py:1171 `tuple(_from) if _from else None` (planner.tick call) | guarded, safe |
| daemon.py:2406 get_placement cached return `"from": cache.get("from")` | passes `None` through, safe |
| daemon.py:2485 `self._placement_cache["from"] = found.get("from")` | `None` propagates from find_sites, safe |
| daemon.py:3084–3086 depot plan (`isinstance(_from, list)` else centre fallback) | guarded, safe |
| daemon.py:2427–2445 get_placement fresh derive → `find_sites(..., from_pos, ...)` | `find_sites` handles `None`, safe |
| placement.py:1280 `"from": list(from_pos)` in find_sites | safe — after the `from_pos is None` early return (:1173) |
| placement.py:1229–1230 probe `from_x/y/z` | safe — same early return guards the loop |
| placement.py:1304–1305 `verify_site` `from_pos[0..2]` | non-Optional param, no `None` caller (only tests call it directly), safe |
| placement.py:1392 placement_anchor `from_pos[0..2]` | guarded by `if citizen_pos:`, safe |
| actions.py:1095 `_site_fix_hint` early return on `None`; all `from_x/y/z` uses | guarded with `if from_pos else None`, safe |
| server/routes_actions.py:57 `tuple(frm) if frm else None` | guarded, safe |

`date_words` / `date_of_tick` / `season_of_tick`, all call sites:

| Site | Tick kind | Verdict |
|---|---|---|
| diary.py:2144 bus/watch `date_words(last_tick, year)` | **year-local** — bus rows carry `status["year_tick"]` (`events.py:419–422` `_tick_year`); watch rows carry `df.global.cur_year_tick` (`lua/watch.lua:58`) | correct as-is, do NOT convert |
| diary.py:2170 samples `date_words(latest_tick, year)` | **absolute** Store tick post-LP-14 | **THE BUG — fixed with `year_tick_of`** |
| diary.py:535–536 `build_daily_summary` `date_words(first, year)` / `season_of_tick(first)` | year-local `day_start_tick` (docstring; caller `build_daily_feed` converts deaths with `year * TICKS_PER_YEAR + last` explicitly) | safe |
| diary.py:2663 emotion `date_words(yt, ey)` | year-local — the Lua emotion record's own `year_tick`/`year` (`dwarves.py:344–383` `recent_emotions`) | safe |
| diary.py:1898, 1259, 1272, 1285, 1833, 1848, 1976 `date_str(year_tick_of(...))` | already converted | safe |

Note: journal event 3053 ("diary AI entry claims 2 wounded but the feed
says 1 of 1 are") is the validator doing its job, not a bug. No change.

## Daemon behaviour after the fix (what the coordinator should see live)

- A tick with 0 citizens completes: `_derive_sites` returns a sites dict,
  `_placement_cache["from"]` is `null`, every `find_sites` call returns
  `{"sites": [], "reason": "reachability_unchecked"}`. `planner.tick` runs
  with `from_pos=None` and `placement` carrying `"from": null`; it makes
  0 build decisions that need verified sites (no verified sites exist) and
  the tick logs "tick done". The game unpauses and advances past 162827.
- `/v1/snapshot` serves with 0 citizens gracefully (placement section
  present, `"from": null`, no sites) — no crash, no 500 from the cache.
- The next diary write attempt does not raise the tuple error: the coverage
  lines render e.g. "the last record is from 3rd of Galena, 128" for an
  absolute latest tick.
- If any tick still fails, its `daemon_error` journal event now carries the
  full traceback naming the file and line.

## Live-proof bar (coordinator: merge, deploy, prove — do not claim on tests alone)

1. `daemon_error` "planner tick failed" stops appearing in the journal.
2. "tick done" lines resume in the daemon log.
3. Game tick advances past 162827 (read from `/v1/snapshot` status, not
   `/v1/status` — stale after restart).
4. `/v1/snapshot` serves with 0 citizens, placement `"from": null`, no error.
5. Next diary write attempt completes without the `MONTHS[m - 1]` IndexError
   (journal event 3054's traceback must not recur).

## Follow-up (NOT done here — design question, stated plainly)

**The insane-dwarf observation gap.** The fix makes ticks resume, but the
harness still cannot see Logem: the collect lists 0 citizens while the fort
is alive, the diary feed says "Citizens: 0", and diary entries will describe
him as gone. The API surface for a real fix exists in DFHack's Lua API:
`dfhack.units.isCitizen(u, true)` identifies citizens regardless of sanity,
and `dfhack.units.isSane(u)` distinguishes the insane ones. The files that
would change are the Lua collectors that gate on `isCitizen` —
`lua/units.lua`, `lua/units_lite.lua`, `lua/status.lua`, `lua/slice.lua`
(and anything downstream that assumes "citizen" means "sane and
controllable"). What the daemon should do with a 0-citizen live fort, and how
the diary should present an insane non-citizen dwarf, is a design decision
for Mikey/the coordinator — this track deliberately did not design it. The
bar for this track is only: ticks resume, game advances, no crash.
