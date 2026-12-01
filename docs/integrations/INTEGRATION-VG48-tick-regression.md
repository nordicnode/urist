---

# INTEGRATION.md — VG-48: mid-run tick-regression anomaly (false positive)

Gap register row 278 (OPEN). Track branch: `track/vg48-tick-regression`.
Built and tested offline only — the coordinator owns live proof.

## Mechanism determined: a false positive, not a reload

**It is the year boundary, not a reload and not a dedup-window replay.**

Evidence, all from code (no live game touched):

1. `WatcherContinuity.note_drain` compared raw `year_tick`s
   (`src/dfagent_harness/watcher.py`, old §2: `tick < self.last_tick`).
   The DF year tick wraps 403199 -> 0 at every New Year, so any
   drain straddling the boundary looked like a reload. The codebase
   had already hit this exact bug elsewhere: `src/dfagent_harness/clock.py`
   documents LP-14 (2026-11-29) — `sample_daily`'s reload check fired
   at EVERY year boundary and wiped the Store timeline — and fixed it
   with absolute ticks (`year * 403200 + year_tick`). The watcher
   was the one reload-check that never got the same fix.
2. The fall-30 numbers fit the wrap exactly: last-seen 402475, batch
   max 403197 (3 ticks below the 403200 wrap), regressing ticks
   1128/1428/4414/7508 — early new-year ticks, increasing, a
   forward-moving clock. A genuine reload would show the same
   shape, but journalctl for 03:50–04:25 UTC shows no DF death and
   no `reload_fort` invocation, and the wrap predicts the rest:
   exactly TWO consecutive regression rows. Drain 1 mixes
   pre-rollover (129:403197) and post-rollover (130:1428) records;
   drain 2 is all post-rollover below the stale 403197 baseline;
   drain 3 stops because the baseline reset to drain 2's max.
   Both rows 14155 and 14158 are explained; no third row exists.
3. Fall 33, journal row 15383 ("tick 215 below last-seen 397026"):
   the boundary passed during a quiet stretch — last record
   129:397026, 6174 ticks before the wrap — and the first
   post-rollover record (130:215) tripped the old check.
4. The dedup-window replay hypothesis (candidate (b) in the task)
   is ruled out as the cause here: `lua/watch.lua` opens the log
   in append mode (`io.open(..., 'a')`) and never truncates it;
   `install_watcher` runs Lua only and never touches the file; the
   `onStateChange` reinstall hook only re-takes baselines. Nothing
   in the repo shrinks `dfh-events.jsonl`, so the drainer's
   `size < offset → offset = 0` reset never fires on a healthy
   run — and a full-log replay would produce ONE regression drain
   with thousands of `events_new`, not two consecutive small ones.
   (The window gap the docstring names is still real in principle:
   a replay of records older than the 1000-window would still pass
   dedup. It just is not what happened in falls 30/33.)

## The stall follow-up (same run, ~07:00 UTC, journal 15941–15944)

"Watcher stalled: no new records for 30/31/32/33 drains while the
game tick advanced 6010 ticks." The sole citizen is Melancholy
(insane, wandering). Verdict: **expected quiet, not a dead watcher**
— or rather, the stall signal cannot tell the two apart.

- The thresholds (`STALL_POLLS = 30`, `STALL_TICKS = 3000`) were
  tuned on a 7-citizen fort (~1 job completion per 1300 ticks).
  A melancholy dwarf completes ~no jobs and files ~no reports, so
  the expected inter-record gap is unbounded; no fixed threshold
  distinguishes "quiet fort" from "dead watcher". The only true
  discriminator is asking the game (`watcher_status`).
- The old code also reinstalled the watcher on EVERY stalled drain
  (4 reinstalls in ~24 s of wall time here), churning the journal
  and re-baselining the Lua replay suppression each time.

## What changed

`src/dfagent_harness/watcher.py`
- Regression and stall checks run on **absolute ticks**
  (`year * 403200 + year_tick`). A genuine reload still regresses
  (same year + lower tick, or any earlier year). A year boundary
  is forward motion. `TICKS_PER_YEAR = 403200` is mirrored here
  (not imported: `store` imports this module, so importing it
  back would cycle); a test pins it equal to
  `store.TICKS_PER_YEAR`.
- The regression message now names the **regressing record's**
  clock (`year 129 tick 100 (absolute …)`), not the batch max; the
  batch max is still reported as context (`drain max … over N new
  record(s)`). This is the minimum the task required — the old
  message is what misled the fall-30 forensics.
- `record_identity`'s fallback is now `type:year:tick:data`
  (was `type:tick:data`): without the year, a genuine new-year
  record would dedup against last year's same-tick record.
- Stall verdicts **latch**: `needs_reinstall` fires on the first
  drain past the thresholds, then every `STALL_REPEAT_POLLS = 100`
  drains (~10 min wall). Between verifications the report still
  names the stall (`watcher still stalled … already reported`)
  with `needs_reinstall=False`, so the daemon does nothing. A new
  record resets the counters, as before.
- Records whose clock halves are unusable (missing/non-int/bool
  tick, `year < 1`, tick out of range) are unorderable: they count
  as new and reset the stall counters, but can neither trigger nor
  clear a regression. Year-less records fall back to the last-seen
  year (old log lines only — the live stream always carries a
  year). State-file note: `last_tick` is now absolute; a pre-fix
  file holds a raw year_tick (< 403200), which is stale-but-harmless
  (smaller than any post-fix absolute tick, so the first comparison
  can only miss a reload for one drain, and the seen window is
  preserved — deliberately no version bump, per the `clock.py`
  LP-14 precedent).

`src/dfagent_harness/events.py`
- The poller passes the **absolute** game tick to `note_drain`
  (`clock.absolute_tick_from_state(last_state)`; `None` on a
  malformed clock, failing closed as before). Previously it passed
  the raw `year_tick`, which both fed the false regression and
  blinded the stall check across a boundary (negative advance
  clamped to 0).

`src/dfagent_harness/daemon.py`
- `_on_continuity_report` **verifies against the game before
  reinstalling** (new `_watcher_needs_reinstall`, via
  `watcher_status`): reinstall only when the watcher is actually
  not installed. When it is installed, the daemon journals a
  `watcher_gap` instead — "quiet fort, no reinstall" for a stall,
  "already reinstalled by the in-game reload hook" for a
  regression. A failed probe, a non-dict reply, or a non-bool
  `installed` fails safe to a reinstall (the old behaviour).
  Runs on the poller thread under the RPC lock, like
  `install_watcher`.

## Tests (offline)

- `tests/test_watcher.py` (40 tests): fall-30 and fall-33
  reproductions (boundary crossing is not a regression, including
  after a quiet stretch), genuine regressions still flag (same year
  and earlier year), the message names the regressing record not
  the batch max, year-less fallback, unorderable records, the
  `TICKS_PER_YEAR` drift pin, stall latch → repeat → reset, and
  stall ticks measured across a boundary. Existing tests updated
  to absolute `game_tick`s.
- `tests/test_daemon.py`: stall + installed → no reinstall, gap
  note "quiet fort"; stall + gone → reinstall; regression +
  installed → no reinstall, gap note "reload hook"; probe failure
  → fail-safe reinstall + `watcher_verify_failed`.
- `tests/test_events.py`: the poller passes
  `130 * 403200 + 215` for a `(130, 215)` last state.

Full offline suite (AGENTS.md invocation) and ruff: see the track
report for counts.

## Live proof still owed (coordinator)

1. **Year boundary with the fix deployed:** let the fort cross a
   New Year with the daemon running; expect zero `tick_regression`
   rows across the boundary and a normal `last_tick` advance in the
   `watcher_continuity` resume row. (The next boundary is the
   strongest proof; a synthetic check — drain a fabricated
   boundary-crossing log through a live daemon — is weaker but
   faster if the coordinator wants it sooner.)
2. **Stall on the quiet fort:** with Melancholy still the sole
   citizen, confirm the stall verdict fires once, the daemon
   journals `watcher_gap` "quiet fort, no reinstall" instead of
   `watcher_reinstalled`, and no reinstall repeats while the fort
   stays quiet. Then confirm a repeat verification ~10 min later.
3. **Genuine reload still flags:** after a real reload (any
   `reload_fort` run), expect exactly one `tick_regression` row
   naming the reloaded save's clock, and a `watcher_reinstalled`
   row only if the in-game hook had not already reinstalled.
4. **State-file migration:** on first start after deploy, the
   `watcher_continuity` resume row should show the old raw
   `last_tick` once, then absolute ticks thereafter; no spurious
   regression on that first drain.

## Out of scope / noted, not fixed

- The dedup-window replay gap named in the watcher docstring is
  still real in principle (a replay older than the 1000-window
  passes dedup). It did not cause falls 30/33, and no replay path
  that fires on a healthy run exists (append-only log). Left open
  as designed; the bus dedup remains the backstop.
- Other raw year_tick comparisons exist (`day_events.py`,
  `diary.py` day bounds) but are year-local day math, not reload
  checks; not touched. The assembler reload check was already
  fixed by LP-14.
