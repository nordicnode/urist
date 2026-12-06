# PROOF.md — frozen-tick guard

Branch `track/frozen-tick-guard`, worktree
`/home/mikey/urist-worktrees/frozen-tick-guard`, base `59e36b2`.
Live fort S2 / daemon 8766 never touched; all live verification
on a scratch fort. Design record: `STATE.md` in this directory.

## What the guard does

When the game tick has not advanced for > 600 s
(`TICK_STAGNANT_AFTER_S`, the same threshold as the
`tick_stagnant` alert), the watch thread engages the guard
alongside the alert: the planner tick skips its decide+act step
(no rule, model, or HAL decision on the frozen tick) while the
tick itself keeps running probe/dialog/collect/unpause, so a
stalled screen can still clear and the thaw is observed. A
waiting HAL decision is dropped on engage and again on thaw.
The first tick completing on a different game tick disengages
it; the thaw tick itself still makes 0 decisions (fail-closed),
deciding resumes on the next tick. `/v1/health` carries
`tick_guard_engaged`, `tick_guard_frozen_tick`,
`tick_guard_engaged_seconds`. Never kills DF, never touches the
save, never pauses the game.

## Live proof — attempt 4, 2026-12-06 (textviewer freeze)

Scratch stack: display `:113`, RPC `5013`, daemon `8799`,
state dir `/home/mikey/urist/scratch/frozen-tick-guard/state`,
DF tree `/home/mikey/urist/scratch/frozen-tick-guard/df`,
clean-base save `region2-00125-04-01` restored from
`saves-clean`. Daemon config pre-seeded
`{"dialog_advance": false, "diary_writer": "external"}` —
the kill-switch holds the dialog gate (this track tests the
guard, not the textviewer gate) and `external` stops the
diary writer burning 120 s model timeouts per tick with no
provider on scratch (attempt 1 finding). Rule decider
throughout (no HAL driving; HAL decisions were posted by the
verify script as inbox probes).

The freeze is a real textviewer viewscreen — the live
liaison-stall shape — opened programmatically
(`df.viewscreen_textviewerst:new()` + `dfhack.screen.show`,
no keystrokes; proven by `probe_textviewer.py`: focus
`textviewer`, tick frozen 60 s with the pause flag CLEAR,
`dialogs.dismiss_current` thaws it). The thaw is the same
programmatic dismiss. `verify.py` drives the run;
`recheck_attempt4.py` re-validates the saved artifacts.

Measured (all UTC 2026-12-06; `verify-summary.json` +
`verify.jsonl` in this directory; journal
`state/journal.db`, `state/daemon.log`):

- **Baseline (240 s): 26 decisions, game tick 50501323 →
  50517676 (+16353).** The loop was deciding healthily before
  the freeze.
- **Freeze:** textviewer shown 21:36:16, confirmed 21:36:41 —
  focus `textviewer`, tick **50518188 frozen**, pause flag
  **clear** (the modal shape, not a plain pause).
- **Engage:** HAL decision #1 posted while frozen (accepted,
  inbox waiting). Guard engaged **21:53:22, 600.4 s after the
  freeze was confirmed** (stagnant 630 s at the health read;
  the watch's last noted tick lags the freeze by ~1k ticks).
  Health: `tick_guard_engaged: true`,
  `tick_guard_frozen_tick: 50517160`,
  `tick_guard_engaged_seconds: 29`. Journal event 72
  `tick_stagnant_guard` (601 s, "dropped 1 waiting HAL
  decision") and event 71 `tick_stagnant` (alert, same firing).
  **Decisions since the freeze: 0.**
- **Thaw:** HAL decision #2 posted while engaged (accepted,
  inbox waiting). Textviewer dismissed programmatically
  21:53:22; focus back to `dwarfmode/Default`, tick advanced
  to **50518190**.
- **Resume (150 s after thaw): 4 decisions** (ids 27–30,
  year_tick 121238), **0 decisions on the frozen tick** since
  the freeze, journal event 75 `tick_stagnant_guard_resumed`
  ("50517160 -> 50518229 … dropped 1 waiting HAL decision"),
  health `tick_guard_engaged: false`.
- **Guard-gate isolation:** the thaw tick (year_tick 118190)
  made **0 decisions** — the dialog gate had already passed
  (focus Default), so that 0 is the guard's own gate alone.
  `daemon.log:11`: `21:53:38 dfh planner: frozen-tick guard
  engaged (tick 50517160) — no decisions this tick`, followed
  by the disengage line the same second.
- **Recheck: 22/22 assertions PASS**
  (`recheck_attempt4.py` on the saved artifacts).

One honest confound, stated in `STATE.md` too: with
`dialog_advance=false` the dialog gate's kill-switch hold
skips every tick while the textviewer is up, so decisions
stop at the freeze via the gate and the guard engages at
~600 s as the backstop. The guard's proof is its engagement
(journal + health), its inbox drops on engage and on thaw,
and the thaw tick's 0 decisions (gate passed, guard alone).

## The artifact-box dead end (attempts 1–3, same day)

The brief's freeze (MADE_ARTIFACT box via
`showAutoAnnouncement`) does **not** freeze the tick under
the daemon, proven three ways and then abandoned:

- **Attempt 1 (~20:54):** baseline OK (7 decisions, tick
  +3057). Freeze failed: fired mid-tick-body while the game
  was paused, no modal rose. Root cause: the scratch daemon's
  default `diary_writer: "llm"` burned 2×120 s model timeouts
  per tick (no provider on scratch), wedging each tick ~270 s.
- **Attempt 2 (~21:05):** baseline OK (21 decisions, tick
  +16877). `showAutoAnnouncement` with pos=nil, then with a
  coord, returned ok=true idx=nil and raised no modal; DF then
  aborted (core dumped, known Resetting-textures unpause
  abort) at the migrant wave.
- **Attempt 3 (~21:13):** baseline OK (22 decisions, tick
  +13497). Same no-modal result; DF aborted again at the
  migrant wave (tick 6 end, game tick 118396).
- **Probes (daemon OFF):** `probe_freeze.py` — the box queues
  in `status.popups` and the tick froze only because nobody
  unpaused; a raw unpause sticks and the clock runs behind it.
  `probe_freeze2.py` — MIGRANT_ARRIVAL (P, no BOX) only pauses
  briefly, no popup. `probe_freeze3.py` —
  `showPopupAnnouncement` queues a popup, tick runs on. The
  daemon's tick-end unpause clears the box every tick, so the
  clock runs. The LP-17 force-pause popup would freeze the
  tick, but the daemon's own LP-17 path resolves it within
  ~1–3 failed tick-end unpauses (ungated by
  `dialog_advance=false`), far short of 600 s. Conclusion: the
  box is not a freeze under the daemon; the textviewer is
  (`probe_textviewer.py`, then attempt 4 above).

## verify.py exit code (attempt 4)

`verify.py` exited 1 on a single assertion bug in the script,
not the product: it grepped `daemon.log` for the guard-skip
line with *this script's* freeze-confirm tick (50518188)
instead of the *guard's* frozen tick (the watch's last noted
tick, 50517160, from the engage health). The line was in the
log all along (`daemon.log:11`). Fixed in `verify.py` (the
grep now uses the engage health's `tick_guard_frozen_tick`)
and re-validated by `recheck_attempt4.py`: **22/22 PASS**.
No re-run of the 22-minute live run was needed — the live
evidence was complete; only the assertion was wrong. The
fixed `verify.py` is committed with the correction.

## Scratch DF aborts (not this track's code)

The scratch DF aborted (core dumped, "Resetting textures"
unpause abort) three times, each at the clean-base save's
migrant wave (~year_tick 118k, game tick ~50518k): attempts
2, 3, and after the resume evidence in attempt 4 (pid
3400247, after decisions 27–30 had landed). The daemon was
deciding normally; the abort is the game's known flaky
unpause crash, correlated with the migrant arrival on this
save. It cost two attempts and is recorded here as an open
observation for the coordinator, not as a guard issue — the
guard never kills DF, and the abort happened after the
resume proof in attempt 4. If it recurs it deserves its own
track; the guard's proof does not depend on it.

## Offline suite + ruff

- Suite (exact AGENTS.md invocation, on Mikey's machine in
  the worktree, final tree incl. the self-review fix):
  **7196 passed, 2 skipped, 13 deselected, 1574 subtests
  passed in 232.15 s** (one more pass than the pre-fix run's
  7195 — the new `test_disengage_never_raises_when_journal_fails`).
- Ruff: **`ruff check` clean ("All checks passed!")** on all
  five changed Python files. (`ruff format --check` fails on
  untouched files too; the repo's `ruff.toml` states CI lint
  runs `ruff check` only — format is not enforced.)

## Teardown (AGENTS.md stack rule)

Stack recorded in
`/home/mikey/urist/scratch/frozen-tick-guard/stack.json`
(daemon 3406375, DF 3400247, Xvfb 3134267; display :113, RPC
5013, HTTP 8799). Torn down with
`scripts/teardown_scratch.py teardown --stack <stack.json>`:
"stack 'frozen-tick-guard' is DOWN (all pids gone, ports
free)". Daemon exited gracefully, DF was already gone
(crashed — see above), Xvfb exited; all three PIDs confirmed
gone and ports 5013/8799 free. Merge gate:
`teardown_scratch.py check --stack <stack.json>` should exit
0. Live daemon 8766 / S2 never touched.
