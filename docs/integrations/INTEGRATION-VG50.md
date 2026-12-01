# INTEGRATION — VG-50: unhandled menu focus strands the loop

Track: `track/vg50-menu-stall` — offline half only. Live proof is the
coordinator's (see "Live proof still owed").

Note on the filename: the task brief said to write
`docs/integrations/INTEGRATION.md`, but that file already exists on
`main` holding the R2 tracks' shared wiring notes (2092 lines), so
overwriting it would destroy them. This doc is written directly
under its post-merge name instead.

## What happened (live 2026-12-01 ~06:49–06:57 UTC, 10-20 run)

The focus became `dfhack/lua/hotkeys/menu` and the daemon skipped
every planner tick from 06:49:23 (`"tick skipped (no fort loaded;
focus 'dfhack/lua/hotkeys/menu')"`) for ~8 min. The last good tick
was tick 20 at 06:48:53 (game tick 393581). NO `game_over` /
`fort_ended` / `dialog` rows were journaled — the VG-43 handling
never fired (the focus is none of its signals) and no self-heal
happened. The daemon's "no fort loaded" reading was WRONG: live Lua
probes showed GAMETYPE=0, WORLD_LOADED=true, 95 units,
CUR_YEAR=129, CUR_YEAR_TICK=394274 — the world is loaded, the game
is in fortress mode and unpaused (PAUSED=false). The menu also
throttled the simulation (~244 ticks/min vs ~1900–3000 normal) and
the bus went quiet. What opened the menu is UNKNOWN. Recovery
(coordinator, live): `dfhack.screen.dismiss(dfhack.gui.getCurViewscreen())`
via a plain-print Lua probe — is_dismissed=true, focus returned to
`dwarfmode/Default`, planner tick 21 done 06:57:03 (4 decisions,
3 ok, game tick 395531).

Root cause: the fort-loaded check keyed off the focus
(`ui.fort_loaded`: any `dfhack/lua/*` focus reads as "no fort"),
not the world state — so any stray menu read as "no fort". And the
stall was invisible: the skip printed one line and journaled
nothing.

## What changed

### (1) The fort-loaded check is world-based — `ui.py`, `daemon.py`

- New `src/dfagent_harness/lua/probe_world_state.lua`: two globals
  only, no world walk — `dfhack.isWorldLoaded()` plus the gametype
  (the same `df.game_type[df.global.gametype]` expression
  `status.lua` already reads). The 2026-11-26 map-load crashes came
  from full collects; this probe is deliberately not one.
- New `ui.fort_loaded_world(client, timeout=10.0) -> Optional[bool]`
  (`src/dfagent_harness/ui.py`): True only when the world is loaded
  AND the gametype is DWARF; False when the probe ran and says
  otherwise; None when the probe failed or the reply is malformed
  (never raises — a failed probe is "unknown", never a guess).
- `daemon._planner_tick` (`src/dfagent_harness/daemon.py`): when the
  focus-based check says "no fort" and the focus is `dfhack/lua/*`,
  the world is probed; a loaded dwarf world reads as fort loaded
  and the tick proceeds to the dialog/menu branch instead of
  skipping. The probe runs ONLY for `dfhack/lua/*` foci — title /
  loadgame / movieplayer genuinely mean no fort, and world-state
  reads during map load crashed DF twice (2026-11-26). A failed
  probe (None) is unknown, not "loaded": the tick still skips, with
  the stall journaled (see (3)).
- `daemon._fort_loaded_now` (stop-time / quicksave guard): the same
  world probe for menu foci. Only a CONFIRMED loaded world flips a
  menu focus to True; a failed probe or an unloaded world keeps
  False (the focus probe itself succeeded, so this is not the
  "unknown" case — and a menu-state game never processes a save, so
  the stop-time quicksave stays skipped rather than burning its
  90 s poll). Title/loadgame/movieplayer never run the probe.
- `fort_loaded(focus)` itself is UNCHANGED (still focus-based) —
  the poller (`events.py`) and everything else that uses it keep
  their existing behaviour. The poller skipping cycles while a menu
  is up is harmless: the planner fix dismisses the menu within a
  tick or two, and the poller's watcher drain (file-only) still runs.

### (2) A DFHack menu focus is dismissed in the advance path — `dialogs.py`

- `classify_focus` returns a new kind `("dfhack_menu", True, ...)`
  for foci starting with `dfhack/lua/` — NOT via the dialog
  allowlist, so `textviewer` / `export_region` keep their VG-43
  capture-then-dismiss handling untouched. Excluded:
  `dfhack/lua/load_screen` (DFHack's loading screen, not a menu —
  dismissing it mid-load is exactly what the 2026-11-26 crashes
  warn against; it stays "unknown"/refused) and the bare
  `dfhack/lua` focus (no trailing slash — stays "unknown").
- `is_blocking`: a `dfhack_menu` focus is blocked regardless of tick
  movement. The menu throttles the sim without freezing it, so the
  tick comparison alone can read "advancing" while the menu is
  still up — and the planner must never act through a menu.
- `advance()`: a `dfhack_menu` focus routes through the existing
  dismissable block (`dismiss_current` → `dfhack.screen.dismiss`,
  same programmatic call the live recovery used). No text capture:
  `dismiss_current` only captures textviewer content, and there is
  no game text to preserve on a DFHack menu. The `export_region`
  `game_over` flag keys off the focus string, so a menu can never
  set it. No UI keystrokes anywhere — `screen.dismiss` is
  programmatic, the same call `dismiss_current` already uses; a
  simulated keypress is out of scope and was not introduced.
- The VG-43 signal precedence in `_planner_tick` is untouched:
  `world_sav_absent` still fires first (any focus), `title_no_fort`
  still needs title + world.sav absent, `export_region` (held or
  dismiss-failed) still stops the loop. A menu focus cannot trip
  any of them.

### (3) The stall journals distinctly — `daemon.py`

New `_journal_menu_stalled(focus, detail)` journals a `menu_stalled`
row naming the focus, once per focus value (dedup on
`_last_menu_stalled_focus`, reset when the game is back on a
playable screen). It fires wherever a tick is skipped on a menu
focus:

- the no-fort skip, when the world probe says not-loaded or failed
  (detail names the probe outcome);
- the kill-switch path (`dialog_advance=false`, held menu);
- the `dismiss_pending` path (the normal case: the menu was marked
  dismissed but is still up at the re-read);
- the advance-refused/failed path (alongside `dialog_blocked`).

The `dialog_dismissed` row for the dismiss itself is unchanged.

## Tests (offline)

New tests, all in the worktree (run with the main repo's venv —
the worktree has no `.venv` of its own; the test files insert the
worktree's `src/` on `sys.path`, so the worktree's code is what
runs):

- `tests/test_ui.py::TestFortLoadedWorld` (6 tests): loaded dwarf
  world → True (and the probe reads `isWorldLoaded` + `gametype`
  with no world walk); adventure mode / unloaded world → False;
  failed probe, malformed replies (7-case table), transport
  failure → None.
- `tests/test_dialogs.py` VG-50 block (6 tests): menu classification
  (incl. `load_screen` exclusion, bare `dfhack/lua`, case);
  `is_blocking` blocked despite an advancing tick (403300 →
  403400); `advance()` dismisses the menu and the next round sees
  the map (ok True, `game_over` False); menu dismiss-pending;
  the REAL `dismiss_current` on a menu focus sends only the
  dismiss Lua (a stub client raises on any other Lua call — no
  capture runs, no `textviewer` key on the audit); VG-43 screens
  still classify as dismissable dialogs, never `dfhack_menu`.
- `tests/test_daemon.py::MenuStallTests` (7 tests) +
  `FortLoadedNowTests` (4 tests): (a) menu focus + loaded world
  reaches `dialogs.advance` (called once, no "no fort loaded"
  line, `dialog_dismissed` + `menu_stalled` journaled,
  `_fort_seen_loaded` True, planner never runs); stall journals
  once per focus across two ticks; unloaded world / failed probe
  skip with `menu_stalled` naming the outcome and advance never
  called; kill-switch and refused-dismiss paths journal
  `menu_stalled`; (b) the next map-view tick runs the planner and
  resets the dedup; `_fort_loaded_now` True/False/False for
  world True/False/None, and title never runs the world probe.

Full offline suite: see the final report for counts. Ruff clean.

## Live proof still owed (coordinator's run, NOT done here)

On the next menu stall: the loop must recover without a manual
dismiss — a tick skipped on a `dfhack/lua/*` focus, a `menu_stalled`
row in the journal, the menu dismissed via `screen.dismiss`, and the
next tick seeing `dwarfmode/Default` with the planner running.
Also worth confirming live: `dfhack.isWorldLoaded()` + gametype
read cleanly while a menu is up (the probe is two globals, but it
has never run against the live game), and that a `load_screen`
focus during a real load still just skips (never reaches `advance`).

## Notes / deliberately not done

- What opened the menu is still UNKNOWN (no Space fallback fired,
  no dialog activity; Mikey viewing the game is an open
  possibility, not a claim). This track fixes the stall, not the
  trigger.
- The poller (`events.py:1440`) still uses focus-based
  `fort_loaded` — out of scope, harmless (see (1)).
- `fort_loaded(focus)` semantics unchanged — no other caller is
  affected.
