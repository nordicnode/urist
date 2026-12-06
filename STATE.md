# STATE.md — H9 pruner enablement (`track/h9-pruner-enablement`)

## Verify-first result (the pruner was already built)

The brief said verify before building anything. Verified 2026-12-06:

- **Pruner BUILT** (commit `f4b6f66`, 2026-12-03, in `origin/main`
  and in the live checkout `/home/mikey/urist` at HEAD): 
  `scripts/prune_backups.py` (dry-run default, `--delete` flag,
  guards in code: never pinned save, never newest, never < 7
  days old, never `dead-*`/`crash*`/`damaged`, 20-char
  truncated-stem matching via `fort_watch._dated_backups`) +
  `tests/test_prune_backups.py` (24 tests).
- **Disk guard BUILT and LIVE**: `DaemonConfig.min_free_disk_bytes
  = 10 GiB` (`daemon.py:585`, enforced in `_quicksave_if_due`,
  journals `daemon_error` "DISK SPACE LOW..." and skips the
  quicksave, never fails the game). The running S2 daemon (pid
  2243545, started 2026-12-05 21:58 UTC from this repo) carries
  `min_free_disk_bytes: 10737418240` in its live `config.json`.
  Journal check: 0 `DISK SPACE LOW` events, 0 `prune` mentions
  in 8,107 `daemon_events` rows — never tripped (116 GiB free).
- **Enablement MISSING — that was the whole job.** Nothing ran
  the pruner: no cron (`crontab` not installed), no systemd
  timer, no daemon/fort-watch hook; the only in-repo reference
  was the disk-guard log message naming the script path.

## What this track did (enablement only — no pruner code changed)

- `systemd/urist-prune-backups.service` + `.timer` (new):
  USER units, weekly Sun 04:00, **dry-run only** (no `--delete`).
  Paths are the live machine's (`/home/mikey/urist`) — they do
  not run on the VM mirror; documented in the file headers.
- Installed on Mikey's machine as user units
  (`~/.config/systemd/user/`, `systemctl --user enable --now
  urist-prune-backups.timer`; Linger is on so it fires
  logged-out too). No sudo involved — there is no passwordless
  sudo on his machine. Test-fired once: service exited
  0/SUCCESS, journal shows the dry-run report
  ("89 dated backups, 89 kept, 0 to delete, would free 0
  bytes; disk free 124596985856 bytes (OK)"). Next elapse Sun
  2026-12-06 04:00 PST. Live backup count still 89 afterwards
  — nothing deleted.
- `docs/DAEMON.md`: `min_free_disk_bytes` config row + a
  "Backup pruning (H9)" section (pruner, disk guard, enablement,
  arming procedure, live dry-run numbers).
- `proof/h9-pruner-enablement/`: `dry-run-report.md` +
  `dry-run-report.json` (live dry-run, worktree code),
  `scratch-verify.py` + `scratch-verification.txt` (scratch
  verification, see below).

## Live dry-run report (approved policy)

2026-12-06 ~06:15 UTC, live save dir: **89 dated S2 backups,
89 kept, 0 to delete, would free 0 bytes; disk 116.1 GiB free
(OK)**. Zero because every backup is < 7 days old (oldest
1.54 d — the population dates from the 2026-12-04 move to this
machine). Projection (`--min-age-days 0`): once aged past 7
days the same policy deletes **12 backups / 557.6 MiB** (list
in the report). By the time the first live deletion run
happens the set will differ — re-run the dry-run first.

## Gates

- Scratch verification (worktree code, `/tmp` scratch dirs
  built from the real live population): **123 PASS, 0 FAIL** —
  dry-run proposes exactly the 12 projection backups; `--delete`
  on the scratch copy removes exactly those 12; pinned, newest,
  young, weekly keeps, `dead`/`crash`/`damaged`, sibling save
  and non-dated folders all survive; all six direct guard
  probes refuse; post-delete dry-run proposes 0.
- Offline suite, exact AGENTS.md invocation:
  **6889 passed, 2 skipped, 13 deselected, 1506 subtests
  passed** (223.98 s).
- `ruff check src scripts tests`: **All checks passed!**
- Pre-push self-review: see `SELF-REVIEW.md` (2 nits found
  and fixed: proof log renamed `.log` → `.txt` because `*.log`
  is gitignored; "no sudo" → "no passwordless sudo" in DAEMON.md).

## Live state touched

Read-only probes + the dry-run timer install + one dry-run
test-fire. The live daemon (pid 2243545) and live fort S2 were
never touched, stopped, or reloaded; no deletion ran against
the live save dir. The systemd stack units are all `inactive`
on this machine (manual stack) — noted, not changed.

## Follow-ups (coordinator-owned)

1. **First live deletion run** — after reviewing
   `proof/h9-pruner-enablement/dry-run-report.md`: re-run the
   dry-run, review the exact `to_delete` list, run once with
   `--delete`, verify pinned/newest/crash-evidence folders
   survive. The 12 names in the report are a projection, not
   a delete list.
2. **Arming the timer** — only after (1): add `--delete` to
   `urist-prune-backups.service`'s `ExecStart` (installed copy
   in `~/.config/systemd/user/` AND the repo copy in
   `systemd/`), `systemctl --user daemon-reload`. Or leave the
   timer dry-run-only and delete by hand.
3. `origin/main` advanced during this track (worktree branched
   at `c9af8c4`, now `c85f0f9` — a HANDOVER commit; does not
   touch this track's files). Branch rebased onto `c85f0f9`
   before push; tip in the handoff.
4. Trivia, not a finding: this track's docs say "~2.4 GB/day"
   backup growth (48 × ~50 MB dirs as measured by `du`); the
   `daemon.py` code comment says "~2.2 GB/day" (~47 MB). Both
   are approximations; no change made.
