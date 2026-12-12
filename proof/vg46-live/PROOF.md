# vg46-live — VG-46 set_paused Space fallback modal live proof

Base: main `b3564a5`. Branch `track/vg46-live`, worktree
`~/workspace/df-agent-harness-worktrees/vg46-live`. VM only;
scratch stack Xvfb :98 / DFHack RPC 5001 / daemon HTTP 8770,
DF dir `scratch/m2-embark/df` (main checkout), save `vg46-clean`
(fresh copy of `saves-clean/region2-00125-04-01-clean`, loaded
paused 125-04-01, tick 101323, 7 citizens, drink 38), daemon
loop-paused, diary off. Main fort Zokunthob (:99/5000/8766,
DF pid 34085 throughout) never touched. No merge/push/deploy.
No code change — no defect was exposed; this is the
modal-specific live proof owed by the OPEN VG-46 register row
(Space fallback outside the dialog advance: tick-end unpause
and action-completion waits; fix merged `9f36a79` + guard
`10ace67`/`90d23e8`).

Driver: `bringup.py` (stack bring-up + record) and
`probe_vg46.py` (legs below; results JSON at
`scratch/vg46-live/probe-results.json`). The probe ran twice
with identical verdicts; numbers below are the second run.
Every leg journals `space_fallbacks` (the process counter)
and focus before/after: **delta 0 in every leg — no Space
fired at tick-end or in an action wait with a modal up.**

## What the modal shapes actually do (live readings)

- **Textviewer** (real `viewscreen_textviewerst` pushed via
  DFHack Lua, focus `textviewer`): the pause flag sticks BOTH
  ways (`SetPauseState(False)` -> paused False; re-pause ->
  True) and the clock is frozen while it is up (tick 102116
  unchanged across unpause/wait/Space legs). So on this build
  a textviewer does not refuse the unpause — the Space
  fallback is unreachable because the first set sticks — and
  the guard additionally blocks Space if it ever did refuse:
  live `space_recovery_guard` = `{allowed: False, blocked:
  'focus', focus: 'textviewer'}`.
- **Announcement BOX + fresh announcement** (`MADE_ARTIFACT`
  via the game's own `showAutoAnnouncement`, popups count 1,
  newest announcement age 0): guard live =
  `{allowed: False, blocked: 'fresh-announcement', focus:
  'dwarfmode/Default', newest_age: 0}`. The unpause sticks
  and the clock runs behind the box (known BOX shape); the
  box itself is untouched by tick-end and by the wait.
- **Space cannot dismiss either modal** (the register's open
  question, answered live instead of assumed): one deliberate
  Space (the fallback's own `_send_space_key`) into the
  textviewer changed nothing — focus `textviewer`, paused
  True, clock frozen, 2 s later. One Space into the BOX also
  changed nothing — popups still 1, paused stayed True, clock
  frozen (the box eats it; it does not even toggle pause).
  So even the pre-fix hole could not have dismissed these
  modals or corrupted the flag; the guard/send_space=False
  shape keeps it that way by construction.
- **No refusal was manufacturable on the clean base:** three
  loads (two bring-ups + one `reload_fort.py` reload, GUARD
  1/2 OK, drink 38) all unpaused on the first
  `set_paused(False, send_space=False)` — no post-reload
  flake, and neither modal refuses. The stuck-unpause loud
  failure therefore remains unit-pinned
  (`test_refused_unpause_sends_no_space_with_real_set_paused`
  et al.) with its guard inputs now live-read above; the
  register's alternative bar (verified reading that Space
  cannot dismiss the modal) is met by L5/L6.

## Legs (probe_vg46.py, second run)

Baseline: focus `dwarfmode/Default`, paused True, clock
125/102116 (after run 1), space_fallbacks 0.

- **L1 tick-end + textviewer.** Real `Daemon` object (real
  journal, scratch probe-state) `_unpause_at_tick_end()` with
  the textviewer up and game paused: no raise, paused ->
  False (flag sticks), focus stays `textviewer`, clock
  unchanged after 2 s, space_delta 0, no new journal rows
  (no refusal, so no `vg46_guard` row — nothing to count).
  Re-paused cleanly; textviewer dismissed programmatically.
- **L2 action wait + textviewer.** `_wait_for_paused`
  (predicate never true, timeout 3 s, burst 0.5 s): returned
  None, space_delta 0, focus `textviewer` throughout, clock
  unchanged, entry pause state restored (paused True).
- **L3 tick-end + BOX.** `_unpause_at_tick_end()` with the
  box up (fresh announcement age 0): paused -> False, clock
  advanced behind the box, popups still 1 with full text,
  space_delta 0, no journal rows.
- **L4 action wait + BOX.** Burst wait 3 s: returned None,
  space_delta 0, paused restored True, popups still 1 — the
  wait neither dismissed the box nor fired Space into it.
- **L4b capture-then-dismiss.** Daemon `_check_box_popup()`:
  journal `world_announcement` (box popup, full text, source
  dfhack-popups) BEFORE `dialog_dismissed` (attempts=1),
  popups 0. (Journal tick is None in-process — no poller
  last_state; the real daemon's poller supplies it. Not a
  defect in the shipped path.)
- **L5 Space into textviewer:** no change (above).
- **L6 Space into BOX:** no change (above); box then
  capture-dismissed via `_check_box_popup` again
  (world_announcement before dialog_dismissed).
- Final: focus `dwarfmode/Default`, paused True,
  space_fallbacks 0 for the whole probe process.

Exploration note (disclosed): the first exploration probe
assigned `tv.src_text` (Lua assign error, no screen shown)
and then called `dismiss_current` on `dwarfmode/Default`,
which dismissed the scratch dwarfmode screen and killed the
scratch DF's RPC. Scratch only; stack torn down cleanly
(teardown rc 0, DF already gone) and brought up fresh. The
committed probe asserts focus starts with `textviewer`
before any dismiss.

## Tests

- Focused: `tests/test_announcement_popup.py
  tests/test_actions.py -k "space or Space or vg46 or Vg46 or
  unpause or pause"` — 31 passed.
- Full offline suite (exact AGENTS.md invocation, main
  checkout venv from the worktree): 8365 passed, 2 skipped, 13 deselected, 1927 subtests; 8 failures all in tests/test_install_supervisor.py TestInstallSupervisorStep2 — the known worktree-environment failures (same 8 pass in the main checkout, verified this track: 8 passed), unrelated to this proof-only change.
- Ruff clean on `proof/vg46-live/`.
- Self-review: proof-only change (PROOF + bringup/probe
  scripts + HANDOVER line); no production code touched, no
  new untrusted-input surface. Probe hardcodes RPC 5001,
  asserts dwarfmode/paused baseline, asserts textviewer
  focus before dismiss, and never selects a process by name.

## Teardown

Stack recorded (`scratch/vg46-live/stack.json`; final pids
daemon 36797, DF 36986 after the reload_fort reload — stack
re-recorded with the new DF pid — Xvfb 36750).
`teardown_scratch.py teardown` rc 0 ("stack 'vg46-live' is
DOWN (all pids gone, ports free)"), `check` rc 0. Ports
5001/8770 free, only X99 remains, main DF pid 34085 still
running.

Verdict: VG-46 modal bar met live — at tick-end and in
action waits, with a textviewer and with a fresh-announcement
BOX up, the Space fallback never fires (space_fallbacks=0
every leg, focus journalled), the pause flag is not
corrupted (sticks/restores exactly as designed, clock frozen
behind the textviewer), the guard live-blocks both shapes
(`focus` / `fresh-announcement`), and Space itself cannot
dismiss either modal. VG-46 (OPEN Space-fallback row)
closable pending coordinator gate; register flip is the
coordinator's.
