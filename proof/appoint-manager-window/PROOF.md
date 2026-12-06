# PROOF — appoint-manager-window

Branch `track/appoint-manager-window`, base `origin/main` @ `b51d0ae`,
rebased onto `origin/main` @ `5405278` before push (clean rebase,
no conflicts; the two suite runs below cover both trees).
Worktree `/home/mikey/urist-worktrees/appoint-manager-window`.
Live daemon / live fort S2 untouched throughout; all diagnosis
read-only on live, all verification on scratch (:98, m2-embark/df,
region5).

## Root cause (named)

**`WAYLAND_DISPLAY=wayland-1` inherited from the KDE Plasma desktop
session makes sdl12-compat pick the Wayland video driver, so the
game never creates a mapped X window on the Xvfb display.**

The systemd user manager is started by Mikey's desktop login, so
every supervised DF inherits the full Plasma session env,
including `WAYLAND_DISPLAY=wayland-1`, `XDG_SESSION_TYPE=wayland`,
`XDG_CURRENT_DESKTOP=KDE`. DF runs on sdl12-compat (SDL 1.2 over
SDL2, Debian libsdl1.2debian 1.2.68 in scratch/deblibs), and SDL2
picks the Wayland driver whenever `WAYLAND_DISPLAY` is set,
ignoring `DISPLAY`. The game then never maps a window on the Xvfb
display: only the 10x10 unmapped bootstrap window (2097153) ever
appears, `df_window_id()` returns None, and every X-keystroke ui
action fails — appoint_noble 36/36 on live, cook and manager-order
BLOCKED in affordances. Manual shell launches (SSH login shell,
`XDG_SESSION_TYPE=tty`, no `WAYLAND_DISPLAY`) let SDL2 pick X11,
so the 640x600 mapped window appears and keys work — which is why
scratch proofs passed and live failed.

The 2026-12-02 movie-timing theory is disproven as the cause: the
supervised reload waits for the title screen (no wait_title timeout
in the journal; focus goes movieplayer → title → loadgame on both
paths) and still collapses. The Dec 2 track already concluded
"movie timing is NOT the (only) cause on the supervised path";
this track names the actual cause.

## Evidence — five scratch experiments, same display :98, same DF dir, same save, same reload code

Window poller: xdotool every 0.5 s (`window-poller.sh`); focus
poll: DFHack RPC every 1 s (`focus-poller.py`); one-shot map-state
+ event masks via python-xlib (`xstate.py`). Raw logs in this dir.

| # | Launch | Env delta | Good window (640x600 mapped, key masks) | Focus |
|---|--------|-----------|------------------------------------------|-------|
| S | supervised (`systemctl --user restart urist-df-scratch.service`) | systemd desktop env | NEVER (4 min polling; only 2097153 10x10 unmapped) | movieplayer → title → loadgame |
| M | manual (`reload_scratch.py` by hand, login shell) | no WAYLAND_DISPLAY | YES — appears at movie start (19:09:14), persists | movieplayer → title → loadgame |
| E1 | manual + full desktop env (`WAYLAND_DISPLAY=wayland-1 XDG_SESSION_TYPE=wayland XDG_CURRENT_DESKTOP=KDE DESKTOP_SESSION=...`) | desktop env | NO — 0 occurrences | movieplayer → title → loadgame |
| E2 | manual + `WAYLAND_DISPLAY=wayland-1` only | single var | NO — 0 occurrences (clean re-run) | movieplayer → title → loadgame |
| E3 | manual + `WAYLAND_DISPLAY=wayland-1` + `SDL_VIDEODRIVER=x11` | pin overrides trigger | YES — 393 polls, persists | movieplayer → title → loadgame |

Env diff (supervised vs manual DF process, `/proc/<pid>/environ`):
supervised-only includes `WAYLAND_DISPLAY=wayland-1`,
`XDG_SESSION_TYPE=wayland`, `XDG_CURRENT_DESKTOP=KDE`,
`DESKTOP_SESSION=/usr/share/wayland-sessions/plasma.desktop`,
`XAUTHORITY=...`, `SESSION_MANAGER=...`; manual-only includes
`SSH_CLIENT`, `SSH_CONNECTION`, `XDG_SESSION_TYPE=tty`.

Live corroboration (read-only): on :99 right now the only visible
window is the root (935); 2097153 is 10x10 unmapped, no key masks
(`all_masks=4423804`, no KeyPress/KeyRelease). The 10:24 PT restart
went through `wait_title` (journal: "RPC up; waiting for the title
screen" 10:24:43 → "loaded" 10:26:10, no timeout line) and the
window is still collapsed. init.txt is identical between the main
and scratch DF dirs; dfhack.init exists in neither.

## The fix

`scripts/reload_fort.py::launch_env()` — one line, same pattern as
`scripts/generate_scenario.py` (which already knew this, 2026-11-28,
but the reload path never got it):

```python
env.setdefault("SDL_VIDEODRIVER", "x11")
```

`setdefault`, not a forced set: an explicitly chosen driver is
respected. This covers every reload path — `reload_fort.py` (main),
`scratch/reload_scratch.py`, `scratch/reload_scratch_hospital.py`,
`scratch/load_flood_save.py` all build the DF env through
`launch_env()`. No supervisor-unit change is needed: `run_df.py`
re-runs `reload_fort.py` fresh on every DF restart, so the fix
takes effect at the next live DF restart.

Also corrected the `wait_title` / `send_space` docstrings, which
stated the disproven movie-timing theory as the collapse cause.

Not fixed here (flagged, same gap): `scripts/embark.py::_launch_df`
builds its own DF env without the pin. Embark runs are manual
shell launches today (no `WAYLAND_DISPLAY`), so it has not bitten;
a follow-up can apply the same one-liner.

No DFHack-UI-call rewrite of `appoint_noble`: the root cause is
the window, not the action, and the Lua-write path was verified
NOT to register (2026-11-26). No widening of the `df_window_id()`
fallback: keystrokes to the unmapped 10x10 window go nowhere.

## Proof run — `prove_fix.py` (worktree code, clean single run)

Driver launched with `WAYLAND_DISPLAY=wayland-1` in its env, so
the fix had to defeat the trigger; it launches the scratch DF
through the worktree's `launch_env()`, then appoints, orders, and
waits for a meal. Full log: `prove_fix.log`; machine-readable
result: `prove_fix_result.json`.

- `launch_env SDL_VIDEODRIVER='x11'` with `WAYLAND_DISPLAY` set in
  the parent env — the pin holds.
- Loaded: focus `dwarfmode/Default`, date 243-12-18, 6 citizens,
  paused.
- `df_window_id(:98) = 4194358`; xstate: `4194358 ... geo=640x600+192+84
  map_state=2 key_masks=Press:True Release:True all_masks=6471731`
  (bootstrap 2097153 still 10x10 unmapped, no masks, as expected).
- Appoint: `appoint_noble manager 8172: {"ok": true, "reason": "Mafol
  Romektirist appointed manager (replaced previous holder)", ...}`;
  read-back `MANAGE_PRODUCTION holders after: [8172]` (was Minkot
  8171). The replace branch (occupied seat) exercised.
- Manager order: `manager_order_create PrepareMeal x1: ok=True,
  manager order #0: PrepareMeal x1 (left 1/1)`.
- Meal: unpaused 19:53:00, order 1/1 at 19:53:00 and 19:53:15,
  `meal completed=True meal_job_seen=True` at 19:53:30 (a
  PrepareMeal job, job_type 115, ran; the order leaves the
  manager_orders list when done — it never sits at 0, which is
  what the first proof run's detector missed). Re-paused True.
  Stocks food 281 → 279, drink 18 → 18.
- Two earlier runs reached the same appoint (ok=1) and meal
  (order gone, food 281→283 and 281→282); their drivers died on
  harness issues (a `pkill` by the operator; a `BrokenPipeError`
  from stdout piped through a dead SSH session — `log()` is now
  file-only), so this third run is the clean single-run record.

## Offline suite

Exact AGENTS.md invocation, from the worktree dir with the main
checkout's venv (`/home/mikey/urist/.venv/bin/python -m pytest
tests/ -q --ignore-glob='tests/*_live.py' -k "not TestBriefingsLive
and not TestCatalogLive and not TestDiagnoseLive and not TestSitesLive
and not TestTasksLive and not TestWikiLive"`):

- SUITE-RESULT: **7142 passed, 2 skipped, 13 deselected, 1544
  subtests passed in 224.25s** on the rebased tree (origin/main @
  5405278), exact AGENTS.md invocation, 2026-12-06 ~12:12 PT.
  (First run on the pre-rebase tree: 7125 passed, 2 skipped, 13
  deselected, 1532 subtests in 241.30s.) The two new `launch_env`
  tests pass (`pytest tests/test_reload_fort.py -q -k launch_env`:
  4 passed, 27 deselected).

## Ruff

- RUFF-RESULT: **clean** — `/home/mikey/urist/.venv/bin/ruff check
  scripts/reload_fort.py tests/test_reload_fort.py`: "All checks
  passed!" (re-checked after the final docstring edit).

## Deploy note (for the coordinator)

- Code-only fix; no unit file change. Merge to main, then restart
  `urist-df-main.service` (or wait for the next DF crash/restart) —
  the supervised reload picks up the new `launch_env()` on the next
  launch. Do NOT expect the window to fix itself on the currently
  running DF: the SDL driver is chosen once at DF startup.
- Live proof still owed after deploy: `appoint_noble` manager ok=1
  ON LIVE, cook and manager-order unblocked in affordances, and a
  PrepareMeal completion after. This track proves the scratch side
  only, as briefed.
- Scratch state left behind: the :98 scratch DF is running (paused,
  region5, Mafol 8172 manager, meal done); `urist-df-scratch.service`
  is stopped (the proof DF was launched by hand). Restart the unit
  to return scratch to supervised operation — note the unit runs the
  main repo's `reload_scratch.py`, so until this branch merges the
  supervised scratch window will collapse again (expected).

## Files in this dir

- `PROOF.md` (this file), `prove_fix.log`, `prove_fix_result.json`
- `poll-supervised2.log`, `poll-manual.log`, `poll-wayland.log`,
  `poll-wayland-only2.log`, `poll-pin.log` (window + focus polls)
- `window-poller.sh`, `focus-poller.py`, `xstate.py`, `run-exp.sh`,
  `prove_fix.py`, `probe_region5.py`, `probe_region5b.py`
  (experiment tooling; `prove_fix.py` is the proof driver)
