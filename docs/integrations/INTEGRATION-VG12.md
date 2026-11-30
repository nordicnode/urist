# VG-12 — a new fall during a pending crash's backoff is invisible to the watcher

Branch: `vg12-backoff-new-crash`, base `af25c38`.

## 1. Problem

`detect_crash` in `scripts/fort_watch.py`, Branch A, started with:

```python
if pending is not None and pending.get("restored_backup"):
    if now - pending["last_attempt_at"] < fr.RETRY_BACKOFF_S:
        return None
```

That early return ran **before** the `_base_is_restored_copy` check. So
while a pending crash (a restore that landed, then a restart/recovery
failure) was inside its 1800 s backoff, **any** new fall was invisible:
the function returned `None` without ever evaluating Branch B (fresh
crash), even though the base folder was no longer the restored copy —
it was a new fallen `world.dat` with no `world.sav` — and the new crash
had a different signature.

Verified live 2026-11-30 ~00:41 UTC (not a guess):

- Crash 1 at 00:18:21, signature `...:221715`, restored from the 07-03
  backup; its recovery failed at gate 2 (`fort_loaded`) at 00:28:52.
- The fort fell **again** at ~00:30:30 (new `world.dat` 00:30, new
  signature).
- `df-main` hit `failed` (`NRestarts=20`) at ~00:40:06, but the watcher
  did not fire — Branch A returned `None` on the backoff until
  ~00:58:52.

The code's own comment already stated the intent the early return
defeated: "The base is no longer our restore (something else
intervened) — fall through: a fresh crash is evaluated on its own
terms below."

## 2. Change

`scripts/fort_watch.py`, `detect_crash` Branch A only (no other file
touched except the tests):

- The restored-copy check is hoisted into one `restored_copy`
  variable (one `world.sav` stat instead of two).
- The backoff early return now applies **only when the base is still
  the restored copy**:

```python
restored_copy = _base_is_restored_copy(
    ctx.save_dir, ctx.save, pending)
if (now - pending["last_attempt_at"] < fr.RETRY_BACKOFF_S
        and restored_copy):
    return None
```

- The Branch A retry condition reuses `restored_copy` (same
  semantics as before: `(unit == "failed" or daemon_down) and
  restored_copy`).
- The `detect_crash` docstring's Branch A paragraph now states the
  rule: inside the backoff the retry is suppressed only while the
  base is still the restored copy; when the base changed, Branch B
  evaluates the fresh crash without waiting (VG-12).

What is deliberately unchanged:

- Backoff duration (`RETRY_BACKOFF_S = 1800`), the N=3 guard, the
  crash signature, and every other trigger.
- The deliberate-stop distinction: an inactive `df-main` matches
  neither arm (Branch A needs `failed`/daemon-down; Branch B needs
  `failed` or sustained absence under an active/activating unit).
- The daemon, planner, scoring, and supervisor unit files — untouched.
- No parsing of untrusted input was added or touched, so no new
  malformed-input table is owed (the change is a reordering of two
  existing checks over already-validated state).

## 3. Tests

`tests/test_fort_watch.py` — 3 new tests, no existing assertion
weakened:

- `TestCrashTriggerPoll.test_new_crash_during_backoff_is_detected_vg12`
  (poll-level, the exact live case): crash 1 fires, restore lands,
  restart fails; 13 min later (780 s, inside the 1800 s backoff) the
  base is a new fallen `world.dat` with no `world.sav` and the
  journal's newest ticked row is at tick 221715; `df-main` failed.
  Asserts the second poll restarts both units immediately, counts a
  second resurrection (different fall, different signature), restores
  from the newest backup again, and clears the pending crash. The
  first poll's failure mode is a failed restart; the live case
  failed at gate 2 instead, but the pending record it leaves
  (`restored_backup` set, `last_attempt_at` set) is identical, and
  that record is what this bug is about.
- `TestDetectCrashBackoffVG12.test_new_crash_inside_backoff_is_detected`
  (direct `detect_crash`): same pending crash inside the backoff,
  base no longer the restored copy → returns a crash dict with a new
  signature, `base_state == "dat_only"`, `restored_already` False,
  `already_counted` False.
- `TestDetectCrashBackoffVG12.test_same_crash_retry_inside_backoff_still_suppressed`
  (direct `detect_crash`): base still the restored copy, 13 min into
  the backoff, `df-main` failed → `None`. Pins that the fix does not
  weaken same-crash suppression; the existing poll-level backoff
  tests (`test_restart_failure_retries_after_backoff_without_recount`,
  `test_recovery_failure_after_restore_retries_restart_only`,
  `test_retry_skipped_when_base_no_longer_matches_restore`,
  `test_daemon_start_failure_retries_while_df_active`) also still
  pass unchanged.

Bug-catching check: with the fix stashed (code reverted to `af25c38`),
both new-crash tests fail and the suppression test passes — the tests
catch exactly this bug and nothing else.

## 4. Gate

Exact offline invocation from the worktree (venv symlinked from the
main checkout; `.venv` is gitignored, not committed):

```
.venv/bin/python -m pytest tests/ -q --ignore-glob='tests/*_live.py' -k "not TestBriefingsLive and not TestCatalogLive and not TestDiagnoseLive and not TestSitesLive and not TestTasksLive and not TestWikiLive"
.venv/bin/python -m ruff check scripts/fort_watch.py tests/test_fort_watch.py
```

Result: **2647 passed, 1 failed, 2 skipped, 13 deselected, 333
subtests passed**; ruff clean ("All checks passed!"). The one failure
is `tests/test_evaluation.py::TestEvalRunCLI::test_replay_two_logs`,
verified pre-existing: it fails identically on the unmodified base
`af25c38` (stash test), and it touches evaluation replay, not
`fort_watch`. All 70 `test_fort_watch.py` tests pass, including the 3
new VG-12 tests and all pre-existing backoff tests.

Commit: branch `vg12-backoff-new-crash` (the hash is reported in the
coordinator handoff — a hash line inside the committed file cannot
name its own commit).

## 5. Pre-push self-review (AGENTS.md gate)

Re-read the diff as a critic:

- The change is a reorder of two existing checks plus one hoisted
  boolean; no new input is parsed, no new error path, no duplicated
  block, no stale comment (the old "fall through" comment is now
  true, and the new VG-12 comment explains why).
- `restored_copy` is computed once and used in both the backoff
  return and the retry condition — the retry condition's semantics
  are unchanged.
- No public endpoint added; the new tests are offline (mocked unit
  states and temp save dir, no game, no systemd, no network).
- No other trigger behaviour changes: Branch B's own backoff check
  only fires when the pending signature equals the new signature,
  which cannot happen for a genuinely new fall (the signature is
  the fallen `world.dat` stat plus the last live tick).

## 6. Live-proof bar (NOT claimed — owed, do not manufacture a fall)

A real sequence of two falls where the second happens inside the
first's backoff must show the watcher detecting and resurrecting the
second fall **immediately** (within one poll interval of `df-main`
going `failed` / DF being absent), instead of waiting out the backoff.
Evidence to collect when it happens naturally: the two crash
signatures (must differ), the pending crash's `last_attempt_at` and
the second fall's time (second fall inside the 1800 s backoff), the
watcher's log lines showing the Branch B detection and the restore,
and the resurrection count going to 2. Until that sequence occurs
live, this item stays **UNVERIFIED** under the uniform acceptance bar
— the offline suite green is not live proof.

## 7. Open questions

- None for the coordinator. The one thing to watch on deploy: the
  first real double-fall will be the live proof (§6); if it does not
  arrive for a long time, that is fine — the fix is inert for
  single falls and same-crash retries, which the existing tests
  already cover.
