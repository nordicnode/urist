# SELF-REVIEW.md — year-run-resume-story (pre-push self-review gate)

Standing rule (Mikey 2026-11-27): before ANY push, the authoring
agent re-reads the full diff as a critic and checks: every function
taking untrusted input validates types; every error path ends the
right thing (tick vs run, 400 vs 502); no duplicated blocks; no stale
comments or docs; every new public endpoint has an OFFLINE test that
hits it, not only a live test. Log the gate per push.

## Gate run (2026-12-06, before push)

Reviewer: the track agent, reading the diff to `scripts/m1_driver.py`
(+347/−26) and `tests/test_m1_driver_resume.py` (new, 529 lines) as a
critic. Gate re-run on the FINAL diff after live verification
(2026-12-06 ~11:25 PT) — see finding 4.

### Findings

1. **REAL BUG — `--out` default lost (found in review, fixed before
   push).** The `--days` default change (`1.0` → `None`, resolved
   after the resume block) swallowed the `if args.out is None:`
   guard: the timestamped default log path became the body of
   `if args.days is None:`, so any explicit `--days` without `--out`
   left `args.out` None and `M1Driver.__init__` would crash on
   `Path(None)`. The pilot's exact invocation (`--days 7`, no
   `--out`) would have crashed. Fix: restored the separate
   `if args.out is None:` guard. Pinned by 6 new
   `TestMainArgResolution` tests (explicit-days/no-out,
   no-days/no-out, resume defaults, resume+wrong-days,
   resume+other-out, resume+missing-log refusals). The offline
   suite did NOT catch this (no test calls `main()`); the new
   tests close that hole for this path.
2. **REAL REGRESSION — `_resumed` on `__new__`-built drivers (found
   by the suite, fixed).** First full-suite run: 16 failures, all
   one root cause — `AttributeError: 'M1Driver' object has no
   attribute '_resumed'`. Tests build the driver with
   `M1Driver.__new__`, bypassing `__init__`. Fixed with the
   codebase's own `getattr(self, "_resumed", False)` pattern at
   the three use sites (same pattern `_prompt` already uses for
   `_first_tick_no`). Re-run of the four affected files: 121/121;
   full suite after the fix: **7077 passed** (see PROOF.md).
3. **DOC FIX on the final-diff re-read (2026-12-06 ~11:25 PT).**
   The module docstring said "the driver resumes the fort from
   the quicksaved state" — misleading: `--resume` does not reload
   anything; it resumes deciding on the live fort DF still holds
   in memory, and a DF crash is the save-strategy follow-up's
   problem. Fixed to say so. The rest of the final diff re-read
   clean: the resume branch reuses the fresh path's preflight,
   loop and exit path; every refusal returns 2 before any log
   write; `load_resume_state` validates all untrusted input;
   `Path(args.out) != Path(args.resume)` compares spellings, so
   the same file passed via different spellings is refused rather
   than split — safe direction, acceptable. No other change.
4. **Checked, no issue:**
   - `load_resume_state` validates every untrusted input (the log
     file is operator-supplied): missing/unreadable file, non-JSON
     lines skipped, non-dict lines skipped, exactly-one run_start /
     start_tick enforced, days numeric and > 0, start/end ticks
     ints (bools excluded), last_tick must exist. Malformed-input
     table covers 12 shapes (see tests).
   - Error paths end the right thing: every resume refusal returns
     2 (run refused) before ANY log write — verified by tests
     asserting the log file is byte-identical after a rewind /
     days-mismatch / completed refusal. The rewind refusal happens
     after snap0 but before any `_log`, so the log stays clean.
   - No duplicated blocks: the resume branch reuses the fresh
     path's preflight, regrounding, tick loop and exit path; only
     the run-start records and start samples are branched.
   - No stale comments/docs: the usage line now matches argparse
     (`[--resume LOG]`); the module docstring documents the mode
     and its known diary limitation; no other doc mentions
     `--resume` (grep-verified).
   - `score_year_run` untouched — the `days_planned == 336` guard
     still raises on short runs (proven live on the segment-1 log
     and offline on the joined 7-day log).
   - `load_resume_state` reproduces the real pilot logs' published
     numbers exactly (days/start/end/last/tick_no/actions/idle),
     so the loader is grounded in live-observed values, not
     assumed shapes.
   - No new public endpoint; `--resume` is a CLI flag, covered by
     offline tests (mocked-daemon full `run()` joins + refusals)
     and live verification (PROOF.md).

### Gate verdict

**PASS.** Two real defects were found and fixed before push (the
`--out` default loss, the `_resumed` regression) plus one doc fix
on the final-diff re-read; all are pinned by tests. Live verification is complete (PROOF.md): Test A — one
7-day log across 4 segments, 3 resume boundaries all gap 0,
counters match, scorer guard intact; Test B — the joined 336-day
log accepted by `score_year_run` (no raise, validity honestly
unclassified); negative control — plain-restart concatenation
raises. The honest gaps (diary end-to-end proof missing — the
writer timed out; the 601-tick inter-run drift, unexplained) are
named in PROOF.md, not hidden. Offline suite green (7083 passed),
ruff clean. Ready to push the branch; merge is the coordinator's
call (Mikey's merge pause lifted 2026-12-06 — CI green on 82d0f0a).
