# PROOF — R2-33 `test_embark_live.py` end to end (2026-12-12)

Branch `track/r2-33-embark` from main `0f60300`. VM only; Mikey's
computer untouched. Main fort Zokunthob (:99 / RPC 5000 / HTTP 8766,
DF pid 23269) never touched — verified still listening after
teardown. Clean-machine clone untouched.

## Bar

Gap register R2-33: "`test_embark_live.py` — not run end to end",
OPEN. Register-audit2 tractable list: "run it on scratch;
still-less-fort staleness is known, do not remove the still" (no
still involved here). No fresh world gen: the verified scenario
seed route was used — pristine `world.dat` backup
`scratch/scenario-world-backups/region7-seed110276/` (S2 seed
110276, verified gen1+gen2 in `scenarios/scenarios.json`) as the
only save (`region7`) in a scratch DF copy.

## Scratch stack

Own ports/display: Xvfb :133 (pid 29256), scratch DF pid 29302,
RPC 5033 (remote-server.json + DFHACK_PORT), HTTP 8833 recorded
(no daemon needed by this test). DF copy:
`~/workspace/df-agent-harness/scratch/r2-33-embark/df` (rsync of
`scratch/m2-embark/df` excluding `data/save/`, plus region7 above).
Recorded with `teardown_scratch.py record` (`stack.json` in this
dir). Memory watched: main DF ~1.04 GB RSS throughout; scratch DF
349 MB at title, ~804 MB on the embark screen; host available
memory bottomed ~217 MB, no OOM.

Navigation: `scripts/embark.py --to-screen` on :133/5033 ->
`{'ok': True, 'screen': 'viewscreen_choose_start_sitest'}`
(`to-screen.log`).

## First run: 3/4, real defect exposed (`live-test.log`)

`test_probe_embark_live`, `test_fileresult_live`,
`test_match_grid_live` PASSED. `test_cursor_and_rect_move_and_return_live`
FAILED: `move_rect_to: rect at (12,12) after 40 rounds, wanted
(12,13)`.

Root cause, probed live on the same screen: rect key movement is
capped at `rect_max` 15 (rect_min 12 for the 4x4 rect). At
(12,12)/(15,15), `m`/`k` never move the rect (repeated slow keys,
cursor inside and outside the rect, overlay confirmed off by
screenshot); `h`/`u` move it to (9,9) step by step and `m`/`k`
return it to exactly (12,12) and stop. The finder leaves the rect
at that cap, and the test unconditionally moved it one tile down —
a move that can never converge. This is the same (12,12) stall
documented in `docs/EMBARK.md`/`embark_site`, previously blamed
only on the overlay.

## Fixes

1. `tests/test_embark_live.py`: move cursor/rect in a direction
   with headroom (cursor: right unless at x=64; rect: down unless
   `rect_max.y == 15`, then up), and back. Also env-parameterised
   like the other live tests (`DFH_TEST_PORT` / `DFH_TEST_DISPLAY`
   / `DFH_EMBARK_DF_DIR`, defaults unchanged :98/5001/m2-embark),
   refusing the live markers (:99 / 5000) outright — the test was
   hardwired to the m2 stack, so it could not run on an own-ports
   scratch stack at all.
2. `src/dfagent_harness/embark.py::move_rect_to`: fail fast on a
   stuck rect — `RECT_STALL_ROUNDS = 12` consecutive no-movement
   rounds raises naming the overlay-intercept / key-cap causes
   and pointing at `set_rect`, instead of burning 40 rounds with
   a bare "did not converge". Offline tests pin both the stuck
   case (live-grounded (12,12)/(15,15) fixture) and flaky-then-
   converges.
3. `scripts/embark.py::_launch_df`: extracted `_launch_env` and
   pinned `SDL_VIDEODRIVER=x11` (setdefault) — the flagged
   follow-up from the 2026-12-06 appoint-manager window-theft
   root cause (WAYLAND_DISPLAY makes SDL2 ignore DISPLAY; DF
   never maps an X window). Offline tests pin pin + explicit-
   driver respect.

## Second run: 4/4 end to end (`live-test2.log`)

Rect restored to the cap (12,12) first, to reproduce the original
conditions, then the full file in order:

```
DFH_TEST_PORT=5033 DFH_TEST_DISPLAY=:133 \
DFH_EMBARK_DF_DIR=~/workspace/df-agent-harness/scratch/r2-33-embark/df \
.venv/bin/python -m pytest tests/test_embark_live.py -v
4 passed in 19.79s
```

Stall fail-fast also verified live (`stall-live.log`): at the cap,
`move_rect_to(12,13)` raised the stuck error after 7.3 s (was 40
rounds), rect unchanged.

## Uniform bar

- Live: above, real game, real mechanics, scratch only.
- Offline suite (exact AGENTS.md invocation, main checkout's
  .venv): 8405 passed, 2 skipped, 13 deselected, 1941 subtests; 8 failed, all `test_install_supervisor.py::TestInstallSupervisorStep2` — the known worktree-env failures (same file: 10 passed in the main checkout, verified this track).
- Ruff: clean on all four touched files.
- Self-review: diff re-read as critic before commit; malformed
  env values (`DFH_TEST_PORT` non-int) raise at import like the
  other live tests — acceptable, same pattern; live-marker guard
  covers the dangerous mispointing. No new endpoints.

## Teardown

`teardown_scratch.py teardown --stack .../r2-33-embark/stack.json`
rc 0: DF pid 29302 SIGKILLed (cwd verified), Xvfb pid 29256
SIGTERM exited, "stack 'r2-33-embark' is DOWN (all pids gone,
ports free)". `check` rc 0 DOWN. Ports 5033/8833 free, :133
socket gone (only X99 remains), main DF pid 23269 / RPC 5000 /
daemon 8766 still listening.

R2-33 closable on the uniform bar pending coordinator gate.
No merge/push/deploy by this track.
