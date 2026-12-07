# SELF-REVIEW — queue-wait live proof (pre-push gate)

Read the full diff as a critic, not the author. 2026-12-07.

## Diff scope

- Only new files under `proof/queue-wait-live-proof/`:
  `PROOF.md`, `SELF-REVIEW.md` (this file),
  `prove_queue_wait.py` (attempt 1 driver),
  `prove_queue_wait_2.py` (attempt 2 driver, the proof),
  `probe_fort.py` (one-shot live read),
  `prove_queue_wait_results.json`,
  `prove_queue_wait_2_results.json`,
  `prove_queue_wait.log`, `prove_queue_wait_2.log`,
  `driver.stdout.log`, `driver2.stdout.log`.
- `git status`: only `?? proof/queue-wait-live-proof/` — no tracked
  file modified, **no src change, no test change**. The row fired
  on the merged fix as-is.

## Findings

1. **No untrusted-input surface.** The drivers parse live game
   state (`observe.collect` dicts) and the daemon's own journal
   sqlite rows — both local, both read with `.get()` defaults.
   No model replies, no HTTP bodies, no new public endpoints.
   Subprocess calls use fixed arg lists; no game data is
   interpolated into a shell. Nothing here needs a
   malformed-input test table.
2. **Error paths end the right thing.** Drivers fail loudly
   (asserts + `RuntimeError`) and unwind through `finally`
   (pause the game, stop their own daemon). A SIGTERM handler
   raises `_Terminated` so a kill unwinds instead of orphaning
   the daemon — added after attempt 1's orphan incident
   (daemon pid 45076 survived a pkill and had to be stopped
   by hand; see PROOF.md).
3. **Known recording wart (not silently fixed).**
   `prove_queue_wait_results.json` records `queued_at_tick`
   101323 — that is the load tick, not the queue tick (the log
   shows the queue at tick ≈110800, right after prep done at
   110797). The results file is a run record, so it is left
   as-is and PROOF.md states the correct tick with its source
   (the driver log). The attempt-2 driver records the tick
   from the post-queue collect and is correct (125893).
4. **Duplication between the two drivers** (poll loop, journal
   reading, daemon start) is accepted: they are one-shot proof
   scripts recording two different attempts, not library code;
   factoring them now would rewrite the recorded scripts.
5. **No stale comments.** Both drivers' docstrings describe
   their actual flow, including the attempt-1 lesson in
   attempt 2's header. `PROOF.md` numbers were re-checked
   against the results JSONs and an independent sqlite3 read
   of both journals (3 `job_queue_wait` rows, 0 `job_stuck`
   in the proof journal; 0/0 in attempt 1's).
6. **No secrets, no live-stack contact.** No credentials,
   tokens, or tokens in any file. All ports/display are the
   scratch triple (:107 / 5010 / 8795); the live stack is on
   Mikey's (asleep) machine and was never touched. No
   `dig-now`, no UI keystrokes for game actions (all actions
   via the harness API; the save was restored by file copy).
   No `MEMORY.md` edit, no message to Mikey.
7. **Lint.** `ruff check` clean, `ruff format --check` clean,
   `py_compile` clean on all three scripts (one unused
   `shutil` import in the attempt-2 driver found and removed
   by this gate).
8. **Offline suite: not re-run, deliberately.** No src or test
   file changed, and pytest does not collect `proof/` — the
   suite cannot be affected by this diff. The brief scopes
   this track as proof-only ("no suite re-run beyond the
   targeted tests"); there are no targeted tests (no test
   files touched). If the coordinator wants the suite run
   anyway as belt-and-braces, it is a 6-minute job on the
   untouched tree.
9. **Teardown verified before this review:** `teardown_scratch
   .py check` rc 0, stack DOWN, ports 5010/8795 free, display
   :107 free, all stack PIDs gone. The merge-gate path is the
   stack file `scratch/queue-wait-live-proof/stack.json`
   (state dir `driver-state-2`, daemon 24960, DF game pid
   7233, Xvfb 2206 — all down).

## Verdict

No issues blocking the push. The diff is proof-only, the
evidence was re-read independently of the drivers, and the
one wart is disclosed above rather than edited away.
