# SELF-REVIEW.md — appoint-manager-window (pre-push)

Branch `track/appoint-manager-window`, base `origin/main` @ `b51d0ae`,
rebased onto `origin/main` @ `5405278` before push (clean rebase).
Reviewer: the track agent, before push. Live daemon / live fort S2
untouched throughout; all diagnosis read-only on live, all
verification on scratch (:98).

## What changed

- `scripts/reload_fort.py::launch_env()`: one line —
  `env.setdefault("SDL_VIDEODRIVER", "x11")` — with a comment
  naming the root cause (WAYLAND_DISPLAY inherited from the KDE
  Plasma desktop session makes SDL2 pick the Wayland driver, so
  the supervised DF never maps an X window). Same pattern as
  `scripts/generate_scenario.py` (2026-11-28).
- `scripts/reload_fort.py::wait_title` / `send_space` docstrings:
  corrected the disproven movie-timing collapse theory; waiting
  for the title is sequencing hygiene, not the window fix.
- `tests/test_reload_fort.py`: two tests —
  `test_launch_env_pins_x11_despite_wayland_display` (pin present
  with WAYLAND_DISPLAY in the env) and
  `test_launch_env_respects_explicit_video_driver` (setdefault
  keeps an explicitly chosen driver).
- No change to `ui.py`, `df_window_id()`, `appoint_noble`, the
  supervisor units, or any live config. No cron created, no live
  deploy, no live config flip.

## What was checked

- Root-cause isolation, live on scratch (five experiments, same
  display/dir/save/code — see PROOF.md): supervised collapses,
  manual maps, full desktop env collapses, WAYLAND_DISPLAY alone
  collapses (clean re-run), SDL_VIDEODRIVER=x11 overrides it.
  Focus timelines identical across all five (movie → title →
  loadgame), so intro timing is excluded as the cause.
- Proof run `prove_fix.py` (worktree code, WAYLAND_DISPLAY set):
  window 4194358 mapped 640x600 with key masks; appoint manager
  ok=1 with probe_nobles read-back ([8172], replaced 8171);
  manager PrepareMeal order created; meal completed
  (job_type 115 seen, order left the list), re-paused. Full log
  and JSON in `proof/appoint-manager-window/`.
- Offline suite: exact AGENTS.md invocation — **7142 passed, 2
  skipped, 13 deselected, 1544 subtests passed in 224.25s** on the
  rebased tree (2026-12-06 ~12:12 PT, worktree dir, main checkout's
  venv). First run on the pre-rebase tree: 7125 passed, 2 skipped,
  13 deselected, 1532 subtests in 241.30s. The two new `launch_env`
  tests pass standalone (`pytest tests/test_reload_fort.py -q -k
  launch_env`: 4 passed).
- Ruff: `check` only — **clean** on both changed files, re-checked
  after the final docstring edit below.
- No function in this change takes untrusted input (model replies,
  HTTP bodies, Lua JSON): `launch_env()` copies `os.environ` and
  sets two known keys; the tests use `mock.patch.dict`. No new
  public endpoint. No duplicated blocks (the pin is the one line
  the codebase already has in `generate_scenario.py`; `embark.py`
  is flagged as the same gap, deliberately left for a follow-up
  rather than widened here).
- Error paths: `setdefault` cannot fail on a missing key; the
  `wait_title`/`send_space` behaviour is unchanged, only the
  docstrings. The appoint/meal proof exercises the pre-existing
  `appoint_noble` and `manager_order_create` paths, not new ones.

## Findings

- One unverified claim caught in the author's own `send_space`
  docstring during review: "Space sent while the movie is still
  playing is swallowed" — no evidence for that; the docstring now
  says only that skipping/loading before the title races the load
  screen. Fixed before push; ruff re-checked after.
- Two proof-harness issues found and fixed during verification
  (not in the shipped code): the meal detector waited for an
  amount_left of 0 that a finished order never shows (a finished
  order leaves the list — detector now treats gone-after-seen as
  completion), and the proof driver logged to stdout through an
  SSH pipe (a dead session kills the run with BrokenPipeError —
  logging is file-only now).
