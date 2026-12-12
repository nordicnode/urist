# VG-28 — daemon startup resets loop_paused

Branch `track/vg28-loop-paused` from main `932b83e`. Offline only:
no DF started, no scratch stack (main stack deliberately stopped,
fort fallen; two scratch DFs already running). Live proof owed —
see below.

## What was wrong (reproduced offline on main)

A plain, valid `"loop_paused": true` already survived
load → startup save → `Daemon` construction. The resets were in
the paths around it:

1. **Unhonourable config → running default, then overwritten.**
   `load_config` returned plain defaults for malformed JSON, a
   non-object document, an unreadable file, AND for a valid file
   whose values `DaemonConfig` rejects (bad `decider` /
   `diary_writer` raises in `__post_init__`, caught by the same
   fallback). Reproduced: `{"loop_paused": true, "decider":
   "bogus", "display": ":99"}` loaded as `loop_paused=False`,
   and the dfh startup `save_config` wrote `false` over the
   operator's `true`. Same for `{not json`, trailing comma,
   Python `True`, `[1,2]`. With `--display` supplied by the
   systemd unit, nothing else stops that daemon starting and
   ticking.
2. **Malformed `loop_paused` values passed through.**
   `from_dict` copied them untouched: `null` / `0` / `[]` are
   falsy (loop runs), `"false"` is truthy (loop paused but
   status reports a string; `fort_reload.daemon_resumed`
   checks `is False`).
3. **Stale-copy save at startup.** `dfh _cmd_start` loaded the
   config, ran pid/port checks (a network round-trip), then
   saved its in-memory copy — an operator edit landing in that
   window was overwritten by the stale copy.
4. **Torn config write.** `save_config` wrote `config.json`
   in place; a SIGKILL at the stop timeout inside
   `set_loop_paused`'s save leaves truncated JSON, which the
   next start read as malformed → reset (path 1).

Not changed, by design: `fort_watch`'s post-resurrection
`POST /v1/control/daemon/resume` (LP-16/LP-19) still resumes a
loop that the fort-ended stop persisted as paused — that is the
resurrection path working as designed, not a startup reset. If
the 2026-11-30 flip came from the watcher resuming after a
reload rather than from paths 1–4, that needs a separate
operator-hold distinction; this track does not claim it.

## Fix

- `DaemonConfig.__post_init__`: non-bool `loop_paused`
  normalises to `True` (fail closed).
- `load_config`: absent file = fresh defaults (`False`);
  present-but-unhonourable = defaults with `loop_paused=True`.
- `save_config`: atomic temp-file + `os.replace`.
- `dfh.py`: `_reload_and_save_config` — both `_cmd_start` and
  `_cmd_daemon` re-read `config.json` at save time and apply
  only the persisted CLI flags (ports/display) over it.
- `Daemon.set_loop_paused`: non-bool argument fails closed
  (pauses). Bool pause/resume API unchanged.
- `docs/DAEMON.md`: `loop_paused` config row added.

## Tests

New: value table (true/false/missing + 8 malformed shapes,
through load + startup save + reload), unhonourable-config
table (8 raws), absent-file default, atomic-save leftovers,
restart simulation (edit while down → start paused → resume
API → restart running → pause → restart paused),
`set_loop_paused` malformed table, dfh start/daemon preserve
true and false, dfh edit-during-port-check survives.

- Focused: `tests/test_dfh.py -k "LoopPaused or CmdStart or
  CmdDaemon or FlagSplit"` — 12 passed, 4 subtests.
  `tests/test_daemon.py -k "ConfigTests or LoopPausedTests"` —
  16 passed, 23 subtests.
- Full offline suite (exact AGENTS.md invocation; worktree has
  no `.venv`, so the main checkout's `.venv/bin/python`):
  8120 passed, 2 skipped, 13 deselected, 1870 subtests passed,
  8 failed — all 8 in `tests/test_install_supervisor.py`
  (`TestInstallSupervisorStep2`, exit 7 vs expected), proven
  pre-existing worktree-environment: the same test fails
  identically on clean `932b83e` in this worktree (changes
  stashed) and passes on the main checkout (10 passed). Not
  caused by this track; coordinator gate on a full checkout
  should re-run it. Focused re-run after final edits:
  28 passed, 27 subtests.
- Ruff: `ruff check src scripts tests` — clean.
- Scratch stack: none started; nothing to tear down.

## Live proof owed

Uniform bar not met offline. Owed at next stack start
(coordinator-gated, do not start DF for this alone): set
`loop_paused: true` in the state dir's `config.json` with the
daemon down, start the daemon, show `config.json` still reads
`true`, `GET /v1/control/daemon` shows `loop_paused: true`,
and no planner tick fires; then resume via POST and show the
loop ticks. Until then VG-28 stays open.
