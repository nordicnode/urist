# VG-44 — quicksave overwrites the pinned dated backup

Track: `track/vg44-quicksave-backup-collision`, from `origin/main` (`cb22d20`).
Status: fix + offline proof done in this worktree. **Not pushed** (coordinator
merges). Live proof still owed — see §6.

## 1. The defect

The daemon's quicksave overwrites the pinned dated recovery backup
`region2-00125-04-12-00129-07-16` (world.sav md5 `a00521b9`, the restore
point for the live fort, tick 220636, date 129-07-16). On 2026-11-30 it was
overwritten twice in ~4 minutes, `a00521b9 -> b7725578 -> f167d7fc`, and
both times the live save took the same md5 — the restore point was destroyed
twice over, and only the VM's copy of `a00521b9` saved it.

Root cause: DF names an autosave's dated backup from the **current in-game
date** (`<save_dir>-<YYYYY>-<MM>-<DD>`), and the daemon triggers the autosave
by setting `ui.main.autosave_request` directly. After a restore the fort
sits on the restore point's date, so the next quicksave writes its backup
under the restore point's own name — in place, with no new directory
appearing. The old verification only looked for a **new** directory name, so
an in-place overwrite was invisible to it: both overwrites were logged as
"no new backup appeared (world.sav advanced) — dated backups are off", a
misdiagnosis (AUTOBACKUP was YES throughout).

## 2. Investigation — the "unproven" first overwrite is resolved

The brief filed the first overwrite (`a00521b9 -> b7725578`, between 22:01
and 22:30 UTC) as unproven: no tick-path quicksave was due (Run B lived
only 24 min) and Run A's stop quicksave "FAILED" (journal row 9433). That
reasoning missed the stop-time path, which is `force=True` and therefore
interval-independent, and misread the row that proves the write. The live
journal rows (read below) settle it.

### 2.1 Evidence (journal.db, his machine — read-only, see §2.4)

All times real UTC, from `daemon_events`:

| Row | Time | What it proves |
|-----|------|----------------|
| 9433 `daemon_error` | 22:05:19 | Run A's stop quicksave: "quicksave failed to set the flag: could not connect to DFHack RPC at 127.0.0.1:5000: [Errno 111] Connection refused". The flag was never set — **Run A is ruled out as a writer**. |
| 9448 `daemon_error` | 22:34:20 | Run B's stop quicksave: "quicksave finished but no new region2-00125-04-12 backup appeared (world.sav advanced)". The autosave **processed**: live world.sav mtime moved 16:15:56 (the `a00521b9` restore) -> **22:34:15** (row 9452 baseline). With AUTOBACKUP=YES a processed autosave writes a dated backup; no new dir appeared, so it landed in an existing dir — **this is the first overwrite** (`-> b7725578`, observed when the deploy restore copied the backup to the live save). |
| 9462 `daemon_error` | 22:37:57 | Run C's stop quicksave: the **identical** message. **This is the second overwrite** (`-> f167d7fc`). The backup dir's files showed mtime 14:37 PST = 22:37 UTC — the note attributed that mtime to "Run B's stop-time quicksave"; it was Run C's. |
| 9436 / 9451 / 9465 | starts | `autosave_request_initial false` at every Run B/C/D start — no flag was left armed between runs. |
| 9400–9500 | — | **Zero** `save_dir_changed` rows and **zero** `autosave_request_flipped` rows in the window: nothing else touched the save dir or the flag. No tick-path quicksave could have fired (`_last_quicksave` is set at daemon start; Run A ~4 min, Run B ~29 min, Run C 45 s, interval 3600 s). |
| reflog | 22:34:00 | `~/urist` fast-forwarded `cca8e24 -> cb22d20` at 14:34:00 -0800 — **before** Run C started (22:37:11). Run C ran `cb22d20`. |
| 9466 baseline | 22:45:48 | Live world.sav mtime 1796078709 = **22:45:09 UTC** — the VM recovery copy of `a00521b9` landing. Run D resumed 22:48:13 at tick 220636. |

### 2.2 Corrected mechanism (the brief's title-screen theory is not needed)

The brief theorised the title-screen game "has no current fort date" and so
wrote the backup as `...-00129-07-16`. The journal supports a simpler
mechanism that needs no title-screen behaviour at all:

1. Fall 18 -> DF exits(1) -> the supervisor restarts DF -> `run_df` reloads
   the pinned 07-16 save -> the game is in **dwarfmode, paused, date frozen
   at 129-07-16**, loop paused (Runs B and C never unpause it).
2. The stop-time quicksave sets the flag and unpauses -> the game processes
   the autosave -> current date 07-16 -> backup name is the pinned backup's
   name -> DF overwrites it in place and advances world.sav to the same
   content (both files took the new md5 each time).

Supporting point: Run C ran `cb22d20`, whose `stop()` skips the quicksave
when no fort is loaded — yet row 9462 shows a quicksave was **attempted**
and processed. The fort-loaded probe must therefore have read "loaded"
(the residual corner is a failed probe reading "unknown", which also
attempts the save — see §5). Either way the write is a loaded-fort
same-date autosave, not a title-screen write. The title-screen case
remains a real risk in principle (fall 19's stop proved the `cb22d20` skip
works there, row 10357), and the fix guards it in the choke point too —
but it did not cause these two overwrites.

Also corrected: the old code comment claimed the autosave "does NOT update
the base world.sav". Rows 9448/9462 and the `f167d7fc`-in-both-files
observation prove it **does** update world.sav. The comment is fixed in
this track.

### 2.3 What the code alone could not explain (now settled from the journal)

- Whether row 9433's failure was at the flag-set or later: settled — the
  verbatim detail says the flag-set itself was refused, so Run A wrote
  nothing.
- Whether row 9448's "no new backup" meant "no backup written": settled —
  it meant "written into the existing dir". The H8 message misdiagnosed
  the collision as a config problem.
- Which run wrote at 22:37: settled — Run C (row 9462), not Run B.

### 2.4 How the live evidence was read

Read-only, through the established wrapper
(`~/workspace/tools/ssh-via-proxy.sh`, which the coordinator log already
records as the working route): `sqlite3 'file:.../journal.db?mode=ro'`
SELECTs on rows 9400–9500, plus `git -C ~/urist reflog`. No writes, no
daemon/DF contact, no live tests, no game state touched. (A `journalctl
--user` read for the df-main restart lines failed — exit 1, no output —
and was not pursued: the reflog + row 9462 already pin what was needed.)

### 2.5 Still open

- **The 05-20 backup md5 drift** (noted in the VG-44 filing: the 05-20
  backup reads `02de0da6`, not the recorded `287c71b3`). It is *consistent*
  with the same same-date-overwrite mechanism (any autosave landing on a
  date that already has a backup overwrites it — this is DF's vanilla
  behaviour, not a one-off restore quirk), but it was **not verified** in
  this track. Do not trust the 05-20 (or 06-03) backup as a fallback until
  its lineage is re-verified against the journal rows / mtimes from then.
- **TOCTOU on the pre-check** (§3): two concurrent forced quicksaves could
  both pass the check. Documented limitation; the tripwire is the backstop.
- **Unknown-probe corner**: if the focus probe fails while the game is at
  the title screen, the save is attempted (same rule as `stop()`). The
  pre-check and tripwire still apply.

## 3. The fix

In `Daemon._quicksave_if_due` (`src/dfagent_harness/daemon.py`) — the single
choke point for all three callers (planner tick, `stop()`, and
`POST /v1/control/quicksave`). `stop()`'s own guard is unchanged (it is
already live-proved from fall 19); the in-method guards cover the paths
`stop()` never sees, chiefly the endpoint (the m1-driver exit quicksave).

1. **Fort-loaded guard.** `_fort_loaded_now()` first; `False` journals
   `quicksave_skipped` ("no fort loaded …") and returns before the flag is
   set. `None` (probe failed) still attempts the save, as in `stop()`.
2. **Collision pre-check (the fix proper).** The expected backup name is
   computed from the live in-game date (one Lua read of `cur_year` /
   `cur_year_tick`, new helpers `_parse_game_date` and
   `_dated_backup_name`; the name is cross-checked against
   `reload_fort._DATE_RE` in tests). If that dir exists **and** holds a
   `world.sav` (a complete backup), the quicksave is skipped and
   `quicksave_skipped` journals the name — the existing backup is left
   byte-identical. A dir without `world.sav` is a partial backup, not a
   restore point, and does not block the save. An unreadable/unparseable
   date never blocks the save (fail-open). The skip counts as handled for
   the interval (`_last_quicksave` was already updated), so the tick path
   does not re-probe every tick; the next quicksave, after the date rolls
   over (minutes of play), saves normally.
3. **Post-save tripwire (defense in depth).** The pre-save `world.sav`
   mtimes of all pre-existing backups (base dir excluded — its `world.sav`
   is meant to advance) are snapshotted; after the poll, any change journals
   `daemon_error` `QUICKSAVE OVERWROTE existing dated backup(s) <names>`.
   The old new-dir-only check is blind to in-place overwrites — that
   blindness is what let rows 9448/9462 be misread for hours — so the
   tripwire makes a future overwrite loud even if the pre-check is ever
   bypassed. When it fires, the misleading H8 "dated backups are off" row
   is suppressed (the tripwire row is the true diagnosis).

### Why skip, not a distinct name

The brief offered either. Distinct-name is not implementable as a
quicksave-path fix: **DF picks the backup name** (from the in-game date);
there is no DFHack parameter for it. The only "distinct name" would be
renaming the *existing* backup aside before firing — which would break the
name-based pin (`region2-00125-04-12 --exact` and the `...-00129-07-16`
restore point) and `reload_fort`'s newest-backup resolution. Skip is the
root-cause minimal fix, and it loses no saved state: the existing backup
already **is** that date's save; only intra-day progress goes
un-checkpointed until the date rolls over.

### Deviations from the brief

- Chose skip over distinct-name (reason above).
- The brief's title-screen mechanism for the two overwrites is corrected
  (§2.2); the title-screen case is still guarded, but it is not what
  happened on 2026-11-30.
- The brief called the first overwrite unproven; it is now proven to be
  Run B's stop-time quicksave (row 9448), and the 22:37 mtime is
  re-attributed to Run C's stop (row 9462).
- Added the post-save tripwire and the stale-comment correction; neither
  was in the brief, both follow directly from what the investigation
  proved (the old verification is blind to this failure mode; the old
  comment states a falsehood the journal refutes).
- The brief's "read the journal rows if the code alone cannot explain it"
  was used (§2.4, read-only).

## 4. Files changed

- `src/dfagent_harness/daemon.py` — `_parse_game_date`,
  `_dated_backup_name`, `_backup_sav_mtime` (module level);
  `Daemon._expected_backup_name`; the two guards + tripwire baseline in
  `_quicksave_if_due`; the tripwire check + H8 gating after the poll;
  corrected autosave comment; `TICKS_PER_YEAR` import.
- `tests/test_daemon.py` — `TestQuicksaveCollision` (8 tests) and
  `TestParseGameDate` (3 tests, incl. the malformed-input tables per
  AGENTS.md), plus the `_CollisionClient` fake.
- `INTEGRATION.md` (this file).

No other files touched. No `dfkit` changes. No live game/daemon contact
beyond the read-only evidence reads in §2.4. Not pushed.

## 5. Offline verification

Exact AGENTS.md invocation, main repo's venv + `PYTHONPATH` pointing at
the worktree (the worktree has no `.venv`):

```
cd ~/workspace/df-agent-harness-worktrees/vg44-quicksave-backup-collision
PYTHONPATH=~/workspace/df-agent-harness-worktrees/vg44-quicksave-backup-collision/src:~/workspace/df-agent-harness-worktrees/vg44-quicksave-backup-collision \
  ~/workspace/df-agent-harness/.venv/bin/python -m pytest tests/ -q \
  --ignore-glob='tests/*_live.py' \
  -k "not TestBriefingsLive and not TestCatalogLive and not TestDiagnoseLive and not TestSitesLive and not TestTasksLive and not TestWikiLive"
```

Result: **3296 passed, 2 skipped, 13 deselected, 647 subtests passed in
150.29s.**

Baseline check (the count moved, so it was verified, not assumed): a
pristine `cb22d20` worktree collects **3287** tests; this worktree collects
**3298** — exactly +11 new tests, **0 dropped** (collect-only diff;
temporary baseline worktree removed afterwards). Subtests 621 -> 647 (+26:
18 `_parse_game_date` cases + 8 `_dated_backup_name` cases). The 2 skipped
are pre-existing (same 2 at `cb22d20`).

Ruff: **clean** on `src`, `tests`, `scripts` (ruff 0.17.6).

Targeted run (new + adjacent quicksave/fort-ended tests):
`TestQuicksaveCollision`, `TestParseGameDate`, `TestQuicksaveVerification`,
`TestQuicksaveLocks`, `TestFortEnded` — **30 passed, 26 subtests passed**.

What the new tests prove offline (the brief's proof bar, minus the live
half in §6):

1. A quicksave whose dated-backup name collides with an existing complete
   backup does **not** set the autosave flag (no save is triggered), the
   existing `world.sav` bytes are unchanged, and exactly one
   `quicksave_skipped` row names the backup.
2. The tick path (`force=False`, aged `_last_quicksave`) skips the same way
   as the forced path.
3. A different date proceeds normally; a partial backup (dir, no
   `world.sav`) does not block; an unreadable date fails open; no fort
   loaded skips inside `_quicksave_if_due` itself (the endpoint path); an
   unknown fort probe proceeds.
4. The tripwire names a pre-existing backup whose `world.sav` changes
   mid-poll, and the H8 row does not fire alongside it.
5. `_dated_backup_name` output parses back under `reload_fort._DATE_RE`
   (`00129-07-16` for year_tick 220636; `00125-04-01` for 100800).

## 6. Live-proof bar (for the coordinator, after merge)

Offline tests prove the code paths; the real game proves the behaviour.
Suggested run (restore point is `a00521b9` at 129-07-16):

1. Restore the 07-16 backup, resume, and stop the daemon (or POST
   `/v1/control/quicksave`) while the in-game date is still 07-16.
   Expect: one `quicksave_skipped` row naming
   `region2-00125-04-12-00129-07-16`, and the backup's `world.sav` md5
   still `a00521b9` afterwards.
2. Let the fort play past 07-16, then force a quicksave. Expect: a normal
   save (new dated backup for the new date, no skip, no
   `QUICKSAVE OVERWROTE` row).
3. After the next fall: the stop-time quicksave leaves the pinned backup
   untouched (`quicksave_skipped` on stop, as in fall 19 row 10357 —
   re-confirm under the new code).

## 7. Pre-push self-review gate (as critic)

Diff re-read in full (`daemon.py` + `test_daemon.py`): no duplicated
blocks (test helpers follow the file's existing per-class pattern); every
new parser validates types and ranges (`_parse_game_date` returns None on
anything malformed, `_dated_backup_name` raises on bad input, bools
rejected as ints); every error path ends the right thing (skip returns
before the flag-set, unknown proceeds, tripwire failure cannot kill the
tick — `_backup_sav_mtime` never raises); no stale comments or docs (the
one stale comment found was corrected); no new public endpoint (the
`/v1/control/quicksave` route is untouched — the guards live in the
method it already calls). Known limitations are §2.5's TOCTOU and
unknown-probe corner, both documented, both backstopped by the tripwire.
