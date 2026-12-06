# SELF-REVIEW.md — year-run-save-strategy (pre-push gate)

Critic read of the final diff against `origin/main` (`b51d0ae`),
done 2026-12-06 after the live proof runs, before commit. Read
as an adversary: is anything wrong, stale, duplicated, or
untested; does the proof actually show what it claims.

## What was reviewed

- Full `git diff` of the 4 modified files
  (`scripts/m1_driver.py`, `src/dfagent_harness/daemon.py`,
  `tests/test_daemon.py`, `STATE.md`).
- New files read in full: `src/dfagent_harness/quicksave_verify.py`,
  `tests/test_quicksave_verify.py`,
  `tests/test_m1_driver_quicksave.py`,
  `proof/year-run-save-strategy/bringup.py`,
  `proof/year-run-save-strategy/recover_scratch.py`,
  `proof/year-run-save-strategy/PROOF.md` (numbers checked
  against the run logs in the evidence pull).
- Live evidence: run logs `m1-year-save-proof3/4/5/6.jsonl`,
  `offline-suite.out`, `driver3.out`–`driver6.out`.

## Findings — design

1. **Layer is right.** Driver schedules, daemon saves, driver
   verifies independently. No new save mechanism, no new
   endpoint, no change to the daemon's save path. The one
   daemon addition (`status()` gains `"save_dir"`) is a
   read-only field, `None` until the first live read.
2. **Interval is defended with measured numbers**, not
   asserted. 7 days from the pilot's ~153 s/day and the
   9.7 s / ~100 s save costs. The proof ran at 0.25 days so
   saves fire before a 5-failure run death — the proof
   interval is not the shipped default, and PROOF.md says so.
3. **Verification never trusts the status field.** Every
   verdict in the proof runs comes from disk + journal. The
   lying-status case is covered by an offline test
   (`_FakeDaemon` reports `done` while writing nothing →
   `failed`).
4. **A failed/unverified save never ends the run.** Every
   error path in `_quicksave_and_verify` ends in a logged
   verdict. Correct: ending the run on a save failure would
   orphan progress. The loud log line is the signal.

## Findings — the two live-found defects (both fixed in-tree)

5. **Same-date skip burned 180 s** (run 5 tick 6: 180.1 s).
   Root cause: `wait_for_save_signal` only watched the disk
   while the daemon had already journaled the skip. Fix:
   the wait now ends at once on a terminal journal row
   (`quicksave_skipped`, `quicksave_blocked`, `QUICKSAVE`
   `daemon_error`). Live A/B: run 6 tick 5, identical
   verdict, 5.0 s. Four offline tests pin the behaviour,
   including the two negative cases (unrelated error row,
   stale pre-request row do not cut the wait short). The
   verdict step is the backstop: `skipped_already_saved`
   still requires the backup to exist complete on disk, so
   a wrong early exit can only yield `failed`/`unverified`,
   never a false `ok`.
6. **Bare `resolve_save(SAVE)` loads the live folder, not
   the newest dated backup** — the base name
   `region2-00125-04-01` itself matches `reload_fort`'s
   date regex. Kill 1's reload therefore proved resume
   from the last save's state (tick exact, 114221) but not
   reload-from-dated-backup. Fixed in the proof script
   (optional explicit dated folder); kill 2 reloaded
   explicitly from `-04-13`. `reload_fort.resolve_save`
   itself was deliberately NOT changed — the live reload
   path depends on its current semantics, and changing it
   is out of this track's scope. PROOF.md states the
   caveat plainly instead of hiding it.

## Findings — edges, checked and accepted

7. **End check precedes the quicksave check.** A due save
   on the run's final tick is skipped (run 4 proved it:
   a +5538-tick wait jumped over due and end). Accepted:
   the exit quicksave covers the end; firing a periodic
   save one tick before the exit save would be redundant.
   Documented in PROOF.md.
8. **Fort-dead at a due tick:** the quicksave fires before
   the run ends on "fort dead" and may log a loud `failed`.
   Harmless — the run still ends correctly. Left as is.
9. **Reschedule uses the loop-top snapshot tick**, not the
   post-save live tick (~+600 after the unpause window).
   Conservative direction: the next due is measured from
   the earlier tick, so saves fire slightly more often
   than the interval, never less.
10. **Verdict shape is inconsistent on the error paths:**
    `status_field` is only set on the success path. The
    run log reads only `verdict` / `new_backup` /
    `world_sav_advanced` / `reason` / `took_s`, all present
    in every path. Cosmetic; not worth churning the diff.
11. **`since_wall` is set before the POST.** A terminal
    journal row written between `since_wall` and the POST
    could end the wait early. Narrow in practice (the
    daemon's own periodic path is paused during driver
    runs, so the only quicksave activity in the window is
    this request) and safe by finding 5's backstop.
12. **`recover_scratch.py` explicit folder is not
    existence-checked** — a typo'd name fails loudly at
    `load-save` time, never silently loads the wrong
    save. Acceptable for proof tooling.
13. **No stale comments or docs found.** The
    `--quicksave-every-days` help, the `DEFAULT_…` comment,
    and STATE.md all match the shipped behaviour (7.0
    default, 0 disables mid-run, exit unaffected). STATE.md
    was updated from its run-3-era state as part of this
    gate (proof plan + results).
14. **No duplicated blocks.** The due-check + reschedule
    appears once (loop top); the exit path reuses
    `_quicksave_and_verify` rather than duplicating the
    POST + verify.
15. **No new public endpoint, no catalog entries, no
    scorer / `year_validity` / `run_end` change, no
    `--resume` or log-merge, no live deploy, no config
    flip, no cron.** Scope respected.
16. **Untrusted input:** journal rows are read through
    `read_quicksave_journal_rows` (read-only sqlite,
    malformed rows tolerated, non-str detail coerced to
    `""`) — the malformed-input rule is satisfied, with
    tests (BLOB detail → `""`). The interval flag is
    validated (`TypeError` on non-numeric/bool, 0 on
    zero/negative/non-finite) with tests.

## Findings — proof accuracy

17. Every number in PROOF.md was re-checked against the
    run logs: run 3/4/5/6 quicksave tables, suite count
    (7162 passed, 2 skipped, 13 deselected, 1532
    subtests, 237.74 s), skip A/B (180.1 s → 5.0 s),
    kill/reload ticks (114371 → 114221, loss 150;
    115959 → 115305, loss 654), bringup numbers. All
    match. The loss-bound discussion is honest: kill 2's
    654 exceeds the 300-tick proof interval, and PROOF.md
    says why (same-date skip) and why the 7-day
    production interval cannot skip — it does not claim
    a bound the evidence contradicts.
18. The two "daemon reconnected on its own" claims were
    each observed directly (`df_reachable: True` + a
    successful `/v1/snapshot` after a transient 503),
    twice, with no daemon restart.

## Verdict

Ship it. The diff is minimal for what it does (one status
field, one driver method + loop check + flag, one new
verifier module, tests, proof scripts), every live claim
is backed by a log line or a disk listing, the two defects
the proof runs exposed were fixed in-tree and re-proved
live, and the one place the proof fell short of its own
bound (kill 2) is reported with its cause rather than
smoothed over. Nothing in the diff is untested, stale, or
out of scope.
