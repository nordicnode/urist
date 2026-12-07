# SELF-REVIEW — quicksave-probe-guard (pre-push gate)

Branch `track/quicksave-probe-guard` @ `origin/main` `176c45a`.
Reviewer acting as critic, not author. Date: 2026-12-07 ~00:40 PT.

## What this push actually contains

**Only proof docs.** The code fix (`fc3b702`) was already merged
into `origin/main` before this track ran (verified:
`git merge-base --is-ancestor fc3b702 origin/main` passes). The
diff under review is:

- `proof/quicksave-probe-guard/PROOF.md` (new)
- `proof/quicksave-probe-guard/SELF-REVIEW.md` (new, this file)

No `src/`, no `tests/`, no config, no README change. There is
therefore no new untrusted-input surface, no new endpoint, and no
behaviour change in this push. The gate below still re-examines the
fix code on main as a critic, since this branch carries it and the
brief asked for both call sites plus every other `region` probe to
be checked.

## 1. Pushed diff: accuracy of every cited fact

Re-checked each load-bearing claim in PROOF.md against primary
evidence (tool output, not memory):

- Line numbers on current main — verified by grep against
  `origin/main:src/dfagent_harness/daemon.py`: resolver def 7679,
  `_quicksave_if_due` def 8138, `_valid_save_dir_name` def 7661,
  `_backup_stems` def 205, loud rows 8172 / 8541 / 8560 / 8571 /
  8583. (One correction made during this review: the draft cited
  the FAILED / no-backup rows as ~8590 / ~8610; the true lines are
  8571 / 8583. Fixed before commit.)
- Suite numbers — from the run's own tail: 7436 passed, 2 skipped,
  13 deselected, 1652 subtests passed, 1 failed, 433.69 s. Exact
  AGENTS.md offline invocation used (no improvised `-k`).
- Live numbers — from `journal.db` / `events.jsonl` / `stat`
  output captured during the run: baseline row 3 (mtime
  1796365531.4216902), bus events evt-54 / evt-57
  (`{"saved": true}`) / evt-60 (`{"saved": false}`), journal rows
  93–94 (re-pause + QUICKSAVE INCOMPLETE), mtimes 1796365531 →
  1796631944 → 1796632113, backup name
  `gen2-region7-00332-0-00334-07-15`. Epoch→UTC conversions
  checked with `date -d @<epoch>`.
- Teardown — `teardown` rc=0, `check` rc=0, quoted verbatim.
- No identifiers invented: all PIDs, ports, paths, and epochs are
  from tool output. The scratch starter script path and the
  `stack.json` path are real files in the workspace.

No stale claims found. PROOF.md states plainly that the code fix
pre-dates this track and that the live S2 proof is still owed to
the coordinator — it does not present re-verification as authorship
of the fix.

## 2. The fix code on main, as critic

Read `_valid_save_dir_name`, `_vg36c_resolve_save_dir`,
`_vg36c_snapshot_save_dir`, and `_quicksave_if_due` on current
main (`daemon.py` 205, 7661–7760, 8138–8595).

- **Untrusted input (Lua read).** `_valid_save_dir_name` checks
  `isinstance(name, str)`, non-empty, rejects `.` / `..` / `/` /
  `\`, requires `is_dir()` under the save root, catches
  `OSError`/`ValueError`, never raises. The resolver takes the last
  whitespace token of the Lua output and validates it by existence;
  a `run_lua` raise falls through to the last-known dir. A name
  like `a..b` (no separator) cannot traverse — it must be a real
  dir. Sound.
- **Fallback discipline.** Unknown dir → loud `daemon_error` and
  return before any save is attempted and before the 90–150 s poll
  is burned. No guessed `"region2"` anywhere in the resolver path
  (VG-36e). The snapshot path returns `(None, frozenset())` when
  the dir is unknown instead of a stale mtime. Sound.
- **Error paths end the right thing.** Every early return in
  `_quicksave_if_due` leaves the game paused (flag never set, or
  set-then-re-paused in `finally`); the re-pause retries once and
  goes loud on failure. The bus event is published exactly once,
  after the grace re-list, so the verdict it carries is final.
  The grace re-list only runs on the failure path.
  `request_quicksave` dedupes concurrent requests
  (`already_running`). Sound.
- **Duplication.** `_backup_stems` is mirrored in three modules
  (daemon, `reload_fort`, `fort_watch`) with an explicit
  "keep the three in sync" note and a shared `BACKUP_STEM_MAX_LEN`
  constant. Accepted pre-existing duplication, not introduced by
  this track; the three were not re-checked for drift here, but
  the daemon's rule was verified live (the truncated-stem backup
  landed and matched).
- **Stale comments.** The two remaining `startswith("region")`
  mentions in `daemon.py` are comments narrating the old guard —
  accurate as history. No live `startswith("region")` guard
  remains in the daemon. `scripts/generate_scenario.py:205` keeps
  a `region`-prefix cleanup heuristic; it is scenario generation,
  not a daemon probe, and a gen2 dir is still caught by its
  `_is_world_dir` arm. Out of scope; left alone deliberately.
- **H8 bonus.** The `d_init.txt` AUTOSAVE/AUTOBACKUP read at
  daemon start is present in main (log line observed live on the
  scratch daemon). Small, as the brief allowed.

**Findings on the fix code: none.** No change requested.

## 3. Live-proof methodology, as critic

- **Did the verified saves actually verify?** Yes, twice, on
  both signals: mtime advance (1796365531 → 1796631944, then →
  1796632113) and a new dated backup under the truncated stem.
  The second save ran under a deliberately short poll (5 s) and
  still verified — the 72 s worker time is explained in PROOF.md
  (unpause verification read timeout + grace re-list), not hidden.
- **Did the loud failure actually fail?** Yes: `{"saved": false}`,
  `daemon_error` QUICKSAVE INCOMPLETE naming the gen2 dir, mtime
  unchanged, no new backup. One nuance stated honestly in PROOF.md:
  the verdict is INCOMPLETE, not FAILED, because the staging file
  showed the save was in flight when DF was killed — the correct
  diagnosis, and the attempt was genuinely unverified.
- **Was anything live touched?** No. Mikey's machine asleep;
  all work on the VM scratch stack (:113 / 5013 / 8799); the only
  save used was a copy of the S2 base. No deploy, no FreeInference
  key use, no model calls.
- **Was the stack really down?** `teardown` rc=0 and `check`
  rc=0 after the run; daemon 42054, DF 40704 (already gone —
  SIGKILLed by the test), Xvfb 33301 all confirmed gone. Scratch
  files remain on disk (teardown never deletes files) — stated in
  PROOF.md.
- **The unknown-dir path was not demonstrated live** (the daemon
  refuses to start against a dead DF — recorded in PROOF.md §5e).
  It is covered by unit tests. Accepted: demonstrating it live
  would require a running daemon whose Lua probe fails while DF is
  up, which is not constructible through the public surface, and
  the brief's live bar is the verified save + the loud failure,
  both shown.

## 4. Suite failure disposition, as critic

`test_teardown_stops_all_three` fails on this VM for an
environmental reason, twice observed with two different foreign
listeners: first my own scratch stack's RPC 5013, then the
`teardown-8798-free-port` track's live daemon on HTTP 8798
(`ss` confirms pid 39008 holds 8798). In both runs the test's own
three PIDs were stopped by its teardown; only the hardcoded-port
check trips. This is a test-environment collision, not a code
regression, and killing the foreign track's stack to make it green
would be wrong. PROOF.md records it as environmental with the
evidence. No code change made or needed.

Ruff: `ruff check src scripts tests` clean. `ruff format --check`
drift on daemon.py / test_daemon.py is pre-existing on main and
outside the CI gate (`lint.yml` runs `check` only); reformatting
was not attempted — it would be a multi-thousand-line unrelated
diff.

## 5. Gate verdict

**Pass.** The pushed diff is two accurate proof documents; the fix
code on main survives a critic's read (both call sites, no
remaining daemon probe, loud paths correct, untrusted-input
handling sound); the live proof shows the verified save and the
loud failure on the gen2 dir; the suite's single failure is
environmental with evidence; ruff is clean; the scratch stack is
down with `check` rc=0. Push is approved.
