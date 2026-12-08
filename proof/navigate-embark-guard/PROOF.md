# PROOF — navigate-embark-guard

Gap: clear-other-regions finding 3 — `navigate_to_embark_screen`
had no guard for a fort-bearing DF copy; the two script callers
clear fort saves first (`_clear_other_regions`), but a
hand-launched DF on a dirty copy would hit "Continue Playing"
first and the function pressed Down past it.

## Diagnosis (which behaviour is the established contract)

Refuse, do not clear. `_clear_other_regions`
(scripts/generate_scenario.py, reused by scripts/screen_seeds.py)
is the established clearing route and it runs *before* DF
launches, on a disposable gen copy, knowing which region to
keep. `navigate_to_embark_screen` knows neither the region to
keep nor that the copy is disposable, and DF is already running
on it — deleting saves from inside navigation would be a third,
invented behaviour. So the function now refuses honestly with a
named reason, in two layers:

1. `df_dir=` given (all three script callers now pass it:
   scripts/embark.py, scripts/generate_scenario.py,
   scripts/screen_seeds.py): any save dir holding `world.sav`
   (the same ground-truth signal `_clear_other_regions` clears
   by) refuses before a single key is pressed, naming the dirs.
   Malformed/missing/uninspectable `df_dir` also refuses by name
   — a guard that cannot inspect its target must not wave it
   through.
2. `df_dir` omitted (hand-launched DF): if the probe Return
   lands on the load screen ("Continue Playing" was first), it
   Escapes back to the title and refuses with the same named
   reason. The old Down+Return past "Continue Playing" is gone.

Existing callers do not regress: generate_scenario/screen_seeds
already arrive with a cleared copy (only a pristine
`world.dat`), which passes layer 1 and navigates as before;
scripts/embark.py on a dirty copy now refuses by name instead
of navigating into "Continue Playing".

## Root cause found live: SCREEN_LOAD never matched

First live run: dirty copy without `df_dir` did not refuse at
the load screen — it retried 3 rounds and gave up generically
(`last: 'viewscreen'`). Raw probe on the load screen:
`tostring(vs)` = `<viewscreen: 0x...>` (generic wrapper),
`vs.parent` = `<viewscreen_loadgamest: 0x...>`. So
`SCREEN_LOAD = "viewscreen_loadgamest"` could never match the
top screen, and the old Down path was unreachable-by-detection
too. `_screen_name` now walks up through generic wrappers in
Lua to the first specific `viewscreen_*` type (a specific top
screen is returned as-is, never its parent). A first fix used
Lua pattern `viewscreen_%w+`, which truncated
`viewscreen_choose_start_sitest` to `viewscreen_choose` (%w
excludes `_`) and broke clean navigation live; corrected to
`viewscreen_[%w_]+` and re-proved.

## Live proof (VM scratch, display :125, RPC 5024, HTTP 8800)

Scratch copy at
`~/workspace/df-agent-harness/scratch/navigate-embark-guard/df`
(rsync of scratch/m2-embark/df minus saves), stack recorded at
`~/workspace/df-agent-harness/scratch/navigate-embark-guard/stack.json`
(no daemon — navigation needs none; HTTP 8800 recorded, unused).
Driver: `proof_driver.py` in the same scratch dir; full log
`proof.log` there. Final run, exit 0:

- Dirty copy: `region7` pristine (`world.dat`, from
  scenario-world-backups/region7-seed110276) + planted fort
  `region1` (`world.sav`). DF pid 27510, Xvfb pid 27476,
  title screen confirmed (`viewscreen_titlest`).
  - With `df_dir`: refused before keys —
    "refusing fort-bearing DF copy ... fort save(s) ['region1']
    put 'Continue Playing' first..."; screen after still
    `viewscreen_titlest`.
  - Without `df_dir`: refused at the load screen —
    "'Continue Playing' is first on the title screen (probe
    Return landed on the load screen; escaped back to title:
    True)"; screen after `viewscreen_titlest`. No saved fort
    was selected or loaded.
- Fort save removed (the established clearing outcome), DF
  relaunched clean (pid 27884, saves `current` + `region7`):
  navigation returned
  `{"ok": true, "screen": "viewscreen_choose_start_sitest"}`,
  screen after confirmed `viewscreen_choose_start_sitest`.

Note: `ui.df_window_id` strips LD_LIBRARY_PATH from the xdotool
subprocess env, so the extracted xdotool under scratch/tools
cannot load libxdo through it; the proof driver put a wrapper
script first on PATH that sets LD_LIBRARY_PATH and execs the
real xdotool. Proof-harness only, no product change; flagged
here because the next embark track will hit the same wall.

## Suite / ruff

- Offline suite, exact AGENTS.md invocation (main checkout
  .venv, run in the worktree): 7716 passed, 2 skipped, 13 deselected, 1722 subtests passed (314s), rc 0.
- Ruff: `python -m ruff check src scripts tests` — all checks
  passed.
- Targeted: `pytest tests/test_embark.py -k "nav or
  screen_name"` — 9 passed (new: load-screen refusal,
  df_dir fort-bearing refusal before keys incl. `current/`,
  clean copy navigates, no-save-dir navigates, malformed
  df_dir table, _screen_name parent-walk parsing).

## Teardown verification

`teardown_scratch.py teardown --stack
~/workspace/df-agent-harness/scratch/navigate-embark-guard/stack.json`
— df pid 27884 SIGKILLed, xvfb pid 27476 SIGTERM exited,
"stack 'navigate-embark-guard' is DOWN (all pids gone, ports
free)", rc 0. Earlier proof iterations' stacks (pids
25125/24714, 26084/25425, 26378/26361, 26878/26595) were each
torn down the same way, rc 0. Live S2 (:99 / RPC 5000 / HTTP
8766) and Mikey's machine were never touched.
