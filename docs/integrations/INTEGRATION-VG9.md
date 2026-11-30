# INTEGRATION-VG9 — install-supervisor.sh step 2 repair (gap VG-9)

Branch: `vg9-supervisor-repair` (from `81ce07a`).
Files changed: `scripts/install-supervisor.sh`, `scripts/recover.sh`,
`tests/test_install_supervisor.py` (new).

## The bug and the incident

`scripts/install-supervisor.sh` step 2 checked only whether
`urist-stack.target` was active. A target can read active while a
member unit is failed, so the script exited 0 and repaired nothing.

Concrete incident (live, 2026-11-29, VM replacement #24 recovery,
coordinator log ~22:43–23:05 UTC): after a direct
`systemctl start urist-stack.target` while the recover.sh manual DF
still lived, a second main DF launched, df-main looped start/stop
and went failed (start-limit-hit), and the target still read active
— so re-running install-supervisor.sh exited 0 at step 2 and the
handover had to be done by hand (kill manual DF by PID+cwd,
reset-failed, start the failed units).

## What changed, per state

`scripts/install-supervisor.sh`:

- New `STACK_UNITS` array holding exactly the six services
  (`urist-xvfb-main`, `urist-xvfb-scratch`, `urist-df-main`,
  `urist-df-scratch`, `urist-daemon`, `urist-fort-watch`) — the same
  list as `urist-stack.target`'s `Wants=` and step 5's final
  `is-active` check, which now reuses the array instead of a
  hardcoded second copy of the list.
- Step 2 now checks all six units when the target is active:
  - **Target active + all six active** → no-op, exit 0 (the old
    correct behavior, kept verbatim including the `systemctl status`
    print).
  - **Target active + one or more units NOT active** (failed /
    inactive / activating) → repair in place: `reset-failed` for
    the failed ones, then `start` just the non-active units, then
    verify all six active and print `REPAIR-OK`, exit 0. The full
    handover (steps 4–5) is deliberately NOT run here: step 4 kills
    DFs by PID+cwd and stops the daemon via `dfh stop`, which would
    kill supervised processes that are currently healthy.
  - **Repair still not fully active afterwards** → diagnostics
    (`is-active` for all six + `status` of the repaired units) and
    exit **6** (new code; step 5 already uses 5 for daemon
    unhealthy). A failed `start`/`reset-failed` does not abort
    repair of the other units — it is recorded and the final verify
    decides the exit code.
  - **Target NOT active** → falls through to the handover as before
    (steps 3–5 unchanged).
- `start` (not `restart`) is deliberate in the repair: on an
  activating unit it waits for the in-progress start instead of
  killing it (df-main takes minutes to load; `restart` would kill
  a legitimate startup), and after `reset-failed` a failed unit —
  including a start-limit-hit one — starts cleanly.
- Guards kept intact: root check, systemd-is-PID-1 check,
  `--install-only` mode (exits before step 2), M1-run refusal
  (step 3), handover guard on manual processes (step 4).
- Two test seams, `URIST_SYSTEMD_UNIT_DIR` (default
  `/etc/systemd/system`) and `URIST_SYSTEMD_RUN_DIR` (default
  `/run/systemd/system`): they only change which directories are
  probed, the root and systemd-is-PID-1 guards still run against
  them, and production defaults are unchanged. No weakening of the
  real guards.

`scripts/recover.sh` (step 5 comment only, no behavior change): the
old note said to re-run install-supervisor.sh (without
`--install-only`) as the recovery path, which only works from a
fully-manual state. It now states which state each path covers —
target inactive → handover path; target active but a unit failed →
in-place repair, not handover — and warns never to start
`urist-stack.target` directly while manual processes are alive
(that is what created the VG-9 mixed state).

## Test design

New `tests/test_install_supervisor.py` (8 tests, unittest, same
style as `tests/test_supervisor.py`). No existing test covered this
script.

- Fake `systemctl` (Python) on PATH, driven by a state JSON file
  (`target` + per-unit state + a `broken` list) and appending every
  invocation to a calls log. It implements `is-active` (exit 0 iff
  all named units active), `is-failed`, `reset-failed` (failed →
  inactive), `start` (→ active, or exit 1 with state unchanged for
  a `broken` unit), `daemon-reload` / `enable` / `status`.
- Fake `id` (returns 0) and fake `pgrep` (exit 0 for the
  `m1_driver.py` pattern only when `FAKE_PGREP_M1=1`, and logs its
  calls) on the same stub PATH, so the script's root guard is
  exercised without needing root and the handover path can be
  proven entered without running it.
- The script's `URIST_SYSTEMD_UNIT_DIR` / `URIST_SYSTEMD_RUN_DIR`
  seams point step 1 at temp dirs, so nothing touches `/etc` or the
  real system.
- Cases: healthy stack → exit 0, no-op, no reset/start calls, no
  pgrep calls; df-main failed (the VG-9 incident shape) → exit 0,
  `REPAIR-OK`, exactly `reset-failed` + `start` of df-main and
  nothing else; two failed units → both repaired; inactive (not
  failed) daemon → started without `reset-failed`; activating
  df-main → started, never restarted; unrepairable (broken) unit →
  exit 6 with `reset-failed` still having run; target inactive +
  fake M1 run → exit 3, proving step 2 did not no-op and step 3 was
  reached (the handover itself is not executed in tests — step 4
  would stop the real daemon/DFs); `--install-only` → exits before
  step 2.

## Offline verification

Worktree has no `.venv`, so the main repo's venv was used with the
worktree as cwd (same Python/pytest/ruff):
`~/workspace/df-agent-harness/.venv/bin/python`.

- New tests: **8 passed in ~10–12 s**
  (`.venv/bin/python -m pytest tests/test_install_supervisor.py -q`).
- Full offline suite, exact AGENTS.md invocation:
  **2911 passed, 2 skipped, 13 deselected, 394 subtests passed in
  174.66 s** (`-q --ignore-glob='tests/*_live.py' -k "not
  TestBriefingsLive and not TestCatalogLive and not TestDiagnoseLive
  and not TestSitesLive and not TestTasksLive and not TestWikiLive"`).
- `ruff check src tests scripts`: **all checks passed** (ruff 0.17.6).
- `bash -n scripts/install-supervisor.sh` and
  `bash -n scripts/recover.sh`: **both OK** (ruff does not lint bash).

### Fail-without-fix

Restored the old `install-supervisor.sh` (`git checkout HEAD --`
on that file only) and re-ran the new tests: **6 failed, 2 passed**.
The 5 repair cases fail (old script exits 0 with "already
supervised" and repairs nothing; the unrepairable case returns 0
instead of 6), and the healthy-stack case fails because the old
script lacks the `URIST_SYSTEMD_UNIT_DIR` seam (it installs into
real `/etc` instead of the scratch dir). The 2 passing cases are
target-inactive (exit 3) and `--install-only`, which the old script
already handled. Fix restored afterwards; new tests green again
(8 passed).

Side effect of that run, checked and harmless: the old script, run
as root, copied the 7 unit files into real `/etc/systemd/system`
(its step 1, no seam). Verified afterwards with `diff` that all 7
files are byte-identical to the repo's `systemd/` units — only
timestamps changed. No real `daemon-reload`/`enable`/`start` ran
(the fake systemctl handled those calls), so the live stack was
never touched.

### Self-review gate

Diff re-read as critic before commit: no duplicated blocks (step 5
reuses `STACK_UNITS`); no stale comments (header, step 2, and
recover.sh step 5 all updated); every error path ends the right
thing (repair failure → exit 6 with diagnostics, not a silent 0;
one bad unit does not abort the others); `is-failed --quiet` /
`reset-failed` / `start` are real systemctl verbs with the
semantics used; the env seams do not weaken the root/PID-1 guards.
No issues found.

## Live-proof bar (coordinator, after merge)

Offline tests are NOT live proof. Do not close VG-9 until all of
these pass against the real systemd stack on Mikey's machine:

1. **No-op case (healthy stack):** confirm target active and all
   six units active; record each unit's `ActiveEnterTimestamp`
   (`systemctl show -p ActiveEnterTimestamp <unit>`). Re-run
   `bash scripts/install-supervisor.sh` → exit 0, "already
   supervised". All six timestamps unchanged afterwards (no unit
   was restarted).
2. **Repair case (one unit down):** `systemctl stop
   urist-fort-watch.service` (the safe pick — a non-game unit; do
   NOT use df-main for the first proof, its restart reloads the
   fort and takes minutes). Confirm the target still reads active
   with fort-watch inactive. Re-run
   `bash scripts/install-supervisor.sh` → exit 0, `REPAIR-OK`,
   all six units active, and the other five units' timestamps
   unchanged (proves the handover did not run and healthy
   supervised processes were not killed). `systemctl status
   urist-fort-watch.service` shows it up.
3. **Optional, exact-incident shape:** only if (2) passes — stop
   `urist-df-main.service`, wait for it to show failed/inactive,
   re-run the script, verify `REPAIR-OK` and the fort reloads to
   the pinned save with the daemon healthy. Do NOT reproduce the
   original incident itself (a second manual DF + direct target
   start) — that risks the live fort and the unit-stop test already
   proves the repair logic.
4. Record the proof (commands, exit codes, before/after
   `systemctl is-active` output) in the coordinator log and the
   gap register before closing VG-9.

## Not verified offline

- The real repair against systemd (see live-proof bar above) — the
  fake systemctl models `start`/`reset-failed`/`is-active`
  semantics but is not systemd.
- The handover path (steps 3–5) end to end — unchanged code, and
  the tests prove it is entered when the target is inactive, but
  no live handover was run from this worktree (offline-only track;
  no daemon, no live game, no RPC touched).
- `systemctl start` on an activating df-main blocking for up to
  its 600 s `TimeoutStartSec` — same behavior as step 5's target
  start, but not exercised live.
