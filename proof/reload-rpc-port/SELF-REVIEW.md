# SELF-REVIEW — reload-rpc-port (pre-push gate)

Re-read the full diff as critic before push.

## Scope check against the brief

Brief: `--df-port` (default 5000) threaded through `wait_rpc`
and its callers; fix the same class where it blocks scratch
use; do not refactor beyond that.

`--df-port` alone cannot reload a scratch fort: `main()` also
hardcoded the live install (`DF_DIR`/`SAVE_DIR`, kill + launch
cwd) and display `:99` (`launch_env`). A port-only change
would have killed/relaunched the LIVE install on :99 and then
waited on the scratch port it never opens — worse than the
trap it fixes, and the brief's live proof (scratch reload via
the CLI on :125/5024) would be impossible to run safely. So
`--df-dir` and `--display` thread through as one named stack
(same names as `scripts/supervisor/run_df.py`), defaults
exactly the live stack. Everything else is untouched: save
resolution, GUARD 1/2, kill-by-cwd, detach launch.

## Findings checked

- **Defaults unchanged.** No overrides → kill/launch `DF_DIR`,
  `DISPLAY=:99`, `wait_rpc(df_port=5000)`. Pinned by
  `test_main_defaults_are_the_live_stack` and
  `test_wait_rpc_default_targets_5000` (never reload live S2
  to prove it). Supervisor/eval reload commands pass no new
  flags and behave as before.
- **Backward-compatible signatures.** `wait_rpc(timeout,
  df_port=5000)`, `launch_env(display=":99")`,
  `list_saves/exact_save_ok/resolve_save/preserve_crash_evidence`
  gain optional trailing params defaulting to the old globals
  (None sentinel, so existing `mock.patch.object(...,
  "SAVE_DIR")` tests still bind). No other caller in
  scripts/src uses these functions except `kill_df`
  (unchanged).
- **Untrusted input.** `--df-port`/`--display` are validated
  by argparse types (port 1–65535 integer; display `:N[.M]`);
  malformed table in `test_malformed_port_and_display_rejected`
  (0, 65536, non-integer, missing colon, non-numeric display).
  Hostname displays are rejected deliberately — scratch stacks
  are local Xvfb.
- **Error paths.** Missing `./dfhack` in the named DF dir now
  refuses BEFORE killing anything, exit 5
  (`EXIT_MISSING_DF`), distinct from missing-save exit 2 so
  systemd `RestartPreventExitStatus=2` keeps its exact
  meaning. Previously this was a Popen traceback (exit 1)
  AFTER the kill. Exit 5 under the supervisor still restarts
  (no unit change — out of scope; a missing dfhack on live is
  an operator error either way, and 5 is no worse than 1).
- **`--list` with `--df-dir`** lists the scratch saves and
  returns before the dfhack pre-flight — listing must not
  require a launchable install. Correct.
- **Symlinked `--df-dir`** is resolved once in `main()`, so
  kill-by-cwd, launch cwd, and save dir all name the real
  path the DF process will report. Correct.
- **Log file** stays `HARNESS/logs/dfhack.log` (append) for
  both stacks; `logs/` is now created if absent (a worktree
  has none — that alone would have failed a scratch reload).
  A scratch reload from the main checkout appends to the same
  log the live reload uses: evidence mixing, not fort harm;
  splitting it is beyond the brief. Noted, not fixed.
- **Deblibs** still resolve under the reload script's own
  checkout; the proof symlinks the worktree's
  `scratch/deblibs` to the main checkout's (gitignored).
  Pre-existing environment shape, not changed here.
- **No duplicated blocks, no stale comments.** Docstring usage
  and `--help` document the scratch form and that the DF
  copy's `remote-server.json` must already carry the port
  (reload does not rewrite DFHack config — deliberate: the
  config belongs to the install, and silently rewriting it
  on a live-default run would be a footgun).
- **Tests are offline** and hit the new CLI surface through
  `main()` with mocks at the kill/launch/RPC boundary; the
  live leg is the scratch proof in PROOF.md, not a live test
  file.

Verdict: pre-push review done, no blocking issues. Two
noted-not-fixed items above (shared dfhack.log, exit-5
restart behaviour) are pre-existing shapes outside the
brief's scope.
