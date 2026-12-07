# SELF-REVIEW — track/scratch-bus-job-completed (pre-push gate)

Read the full diff as a critic, not the author. The diff is
proof-only: no `src/`, `scripts/`, or doc changes; the tree
under test is unchanged. Findings:

## What was checked

1. **Claims vs evidence (re-read the JSON, not the PROOF).**
   - Phase A: `repro-phase-a.json` baseline bus=5 watch=5,
     final bus=8 watch=8, barrel job 88 seq 51 tick 106362 —
     matches PROOF.md. The five baseline rows are autonomous
     Drink2/Fish completions from the earlier unpaused window;
     PROOF.md says so.
   - Phase B: `repro-phase-b.json` before_stop bus=8 watch=8,
     pre-start completion job 90 tick 112149, after fresh
     restart bus=0 watch=9 with `drain-offset.json`
     offset=3724 == log size 3724, control bus=2 (jobs 91/92,
     ticks 114047/115976). Matches PROOF.md exactly. Job 90 is
     the only one of 11 watch-log completions absent from the
     bus — verified by direct grep of both files.
   - Phase C: `repro-phase-c.json` brew job 101 ok on building
     #8, drink 32→36, brewable 3→2, bus evt-68
     `job_completed:101:CustomReaction:125:121839`. Matches.
     Bus 17 vs watch 26 is the 9 pre-restart rows, not a drain
     gap: 26−9=17, exact.
   - Live S2 comparison: VM copy
     `~/.config/df-agent-harness-scratch-s2/events.jsonl`,
     32,997 rows / 10,665 `job_completed` — read-only count,
     matches PROOF.md.
2. **Writer trace citations.** `drain_start_offset`
   (`events.py:2541`), `Daemon.start` drainer construction
   (`daemon.py:2381-2389`), `EventPoller._poll_once_locked`
   (`events.py:2861`), `watcher_record_to_event`
   (`events.py:2237`), `EventBus.publish` (`events.py:2145`),
   `poller.start()` (`daemon.py:2536`) — all re-checked in the
   worktree at the cited line numbers; the functions exist and
   do what PROOF.md says.
3. **No feed rework.** `git status` shows only
   `proof/scratch-bus-job-completed/` added. No diary/feed
   source touched. No `src/` change at all, so there is no
   untrusted-input surface, no new endpoint, no error-path
   change to review. The negative (by design) is the correct
   call: the gate is deliberate poisoning protection, and
   changing it would reintroduce the 31,858 stale-row replay
   documented in `drain_start_offset`'s own docstring.
4. **Repro scripts (safety).** All three scripts + `bringup.py`
   hardcode only this track's scratch paths and ports
   (:110 / RPC 5010 / HTTP 8795). No live markers (:99, 5000,
   8766, main DF tree, live state dir) appear anywhere. The
   daemon is stopped by PID from this track's own `stack.json`
   (Phase B `stop_daemon`, SIGTERM then SIGKILL fallback);
   teardown used `teardown_scratch.py`, which re-verifies PID
   identity. Other tracks' stacks (:113/:116) were never
   touched — verified by `ps` before and after.
5. **Ruff.** `ruff check proof/scratch-bus-job-completed/`:
   clean after fixing 2 unused imports in `repro_phase_b.py`.
   Note: the first suite run happened before that fix; the fix
   touches only an unused-import removal in a proof script, and
   ruff was re-run clean after it. The suite itself ran on the
   unchanged tree.
6. **Suite.** Exact AGENTS.md offline invocation: 7478 passed,
   2 skipped, 13 deselected, 1680 subtests, 341.07 s, exit 0
   (`offline-suite.log`). No `-k "not live"` shortcut used.

## Issues found and fixed

- `repro_phase_b.py`: `ActionResult` has `.detail`, not
  `.evidence` (crashed the first Phase B run after queueing job
  90 — the queued job was harmless, re-used by the re-run);
  fixed, and `stop_daemon` made tolerant of an already-dead pid.
- `repro_phase_c.py`: `find_sites` kind is `workshop` with
  subtype `Still`, not kind `still`; fixed (two attempts).
- `bringup.py`'s `start_daemon` re-opens `daemon.log` with
  `"wb"`, so the Phase B restart overwrote the Phase A daemon
  log. Not material — the JSON outputs are the evidence — but
  a future bringup should append. Left as a note, not changed
  (the script is a copy of another track's bringup; editing it
  for this would diverge it for no proof value).
- PROOF.md originally carried TBD placeholders for suite/ruff/
  teardown; all three filled with the real numbers before
  commit.

## Verdict

No issues blocking the push. Proof-only diff, verdict (by
design) grounded in live rows on both sides of the gate, suite
green, ruff clean, stack torn down and verified.
