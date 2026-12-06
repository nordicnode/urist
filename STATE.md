# STATE.md — appoint-manager-window

Branch `track/appoint-manager-window`, base `origin/main` @ `b51d0ae`.
Worktree `/home/mikey/urist-worktrees/appoint-manager-window`.

## Status: DONE (scratch proof complete) — awaiting merge + deploy

## Root cause (named)

`WAYLAND_DISPLAY=wayland-1`, inherited by the supervised DF from
the KDE Plasma desktop session via the systemd user manager, makes
sdl12-compat/SDL2 pick the Wayland video driver, so the game never
creates a mapped X window on the Xvfb display. Only the 10x10
unmapped bootstrap appears; `df_window_id()` returns None; every
X-keystroke ui action fails (appoint_noble 36/36 on live). The
2026-12-02 movie-timing theory is disproven: focus timelines are
identical on collapsing and mapping launches.

## Fix (shipped in this branch)

`scripts/reload_fort.py::launch_env()`:
`env.setdefault("SDL_VIDEODRIVER", "x11")` — same pattern as
`generate_scenario.py`. Covers all reload paths (main + scratch).
Plus `wait_title`/`send_space` docstring corrections and two
offline tests. No unit change needed.

## Proof (scratch, :98, region5)

- Window maps under a Wayland desktop env (4194358, 640x600,
  map_state=2, KeyPress/KeyRelease masks).
- `appoint_noble` manager ok=1 (Mafol 8172, replaced Minkot 8171),
  probe_nobles read-back [8172].
- Manager PrepareMeal order created; meal completed (job_type 115
  seen, order left the list); re-paused. Food 281 → 279.
- Full record: `proof/appoint-manager-window/PROOF.md`.

## What the coordinator must do after merge

- No unit file change. The fix takes effect at the next DF launch:
  restart `urist-df-main.service` after deploy (or wait for the
  next crash/restart). The currently running live DF will NOT fix
  its window on its own — SDL picks the driver once at startup.
- Live proof still owed: appoint-manager ok=1 ON LIVE, cook and
  manager-order unblocked in affordances, PrepareMeal completion.
- Scratch leftovers: :98 scratch DF running (paused, region5,
  Mafol manager); `urist-df-scratch.service` stopped. Restart the
  unit to return scratch to supervised operation (until merge, the
  supervised scratch window collapses again — expected).
- Follow-up (not in this branch): `scripts/embark.py::_launch_df`
  builds its own DF env without the pin — same gap, manual-only
  path today.

## What was NOT done

- No live writes, no daemon restarts, no live config flips, no
  cron. No `df_window_id()` fallback widening (barred). No
  DFHack-UI rewrite of `appoint_noble` (unnecessary — the window
  was the cause). No crop-set keystroke work (Mikey's question
  still open).
