# Pre-push self-review — track/teardown-kill-by-port

Read the full diff as a critic, not the author, before pushing.
Gate: AGENTS.md pre-push self-review rule (2026-11-27).

## Diff under review

- `scripts/teardown_scratch.py` (+113/−11): `port_listeners()`,
  `verify_port_listeners()`, wired into `_cmd_teardown`; module
  docstring updated.
- `tests/test_teardown_scratch.py` (+12 tests: 9 fake-/proc unit,
  3 end-to-end with real processes).
- `AGENTS.md`: scratch-stack section, "kills by PID only" ->
  PID + verified port listener.
- `proof/teardown-kill-by-port/`: PROOF.md, SELF-REVIEW.md (this
  file), `demo_bringup.py`, demo logs (`daemon.log`,
  `scratch-df.log`, `xvfb.log`).

## Checks

1. **Untrusted input.** No new input surface. `port_listeners` /
   `verify_port_listeners` read `stack["http_port"]`,
   `stack["df_port"]`, `stack["pids"]` — only called after
   `load_stack` + `validate_stack`, so the keys exist and the
   ports are valid ints. `ports_map` comes from `ss` (same source
   `verify_all` already trusts); a missing/failed `ss` still
   exits 3 before any kill. No new parsing of model replies,
   HTTP bodies, or Lua JSON.
2. **Error paths end the right thing.** Listener refusal -> exit
   3, whole run, nothing killed (same as a refused recorded
   pid); the refusal names the foreign pid AND its cmdline.
   Listener stop failure -> named survivor -> exit 1. A
   listener that vanishes between scan and kill is "already
   gone", not an error. A listener appearing after the scan is
   caught by the existing post-verify port check -> exit 1.
   `check` is untouched (no edits to `_cmd_check`).
3. **No duplicated blocks worth factoring.** The REFUSED print
   block is repeated once for listener refusals (4 lines,
   mirroring the existing block). Small enough to leave; a
   helper would be churn for two call sites.
4. **No stale comments or docs.** Module docstring and AGENTS.md
   scratch section both updated. Grepped the repo for other
   "kills by PID only" claims about this tool: the two hits in
   `docs/integrations/` are generic never-bare-pkill rules, not
   descriptions of this script — still true, left alone. The
   docstring's "Kill by PID only" bullet now carries the
   one-exception sentence directly under it.
5. **Every new public function has an offline test.**
   `port_listeners` and `verify_port_listeners` are covered by
   the 9 fake-/proc unit tests; the teardown wiring is covered
   by the 3 e2e tests (real processes, real `ss`, real signals).
6. **Safety re-check (the non-negotiable bar).**
   - Listener kill goes through `verify_pid` with the port's
     role (http -> daemon, df RPC -> DF): same cwd/cmdline/
     ports/display/live-marker checks as a recorded pid.
   - `stop_one` re-verifies immediately before the signal, so
     a pid recycled between scan and kill is never signalled.
   - Recorded pids are excluded from the listener set (the pid
     path stops those); a pid on both recorded ports is
     resolved once (`seen` set) so it cannot be refused as a
     DF after verifying as a daemon.
   - Live-marker listener is refused by `verify_pid` itself
     (live port / live state dir in the cmdline flags, or a
     live port in its `ss` entry) — tested at both levels.
   - No `pkill`, no kill by name anywhere in the new code.
   - SIGTERM first with the existing grace, then SIGKILL
     (daemon); DF still SIGKILL by PID (it ignores SIGTERM).
7. **CLI / exit-code contract.** No new flags, no changed exit
   codes (0/1/2/3 keep their meanings). The only behavioural
   change is the one the brief asked for: teardown now also
   stops a verified listener on a recorded port. AGENTS.md was
   still updated in the same change because its behaviour
   description ("kills by PID only") became false.
8. **Malformed-input rule.** No new parser touched; the stack
   file validation path is unchanged.

## Findings

- None blocking. One judgement call, recorded: when the
  recorded pid for a role is `None`, the old loop `continue`d
  past that role; the new loop still stops that role's verified
  listeners (a stack with a null daemon pid but a live daemon
  listener is now torn down instead of left behind). That is
  the intended consequence of the fix, covered by the loop
  restructure, and the `None`-pid path is still exercised by
  the existing `test_null_pids_allowed_when_one_present` and
  e2e refusal tests.

## Verdict

Pre-push review done, no issues. Suite green, ruff clean,
live demo run (see PROOF.md).
