# H9 dry-run report — live S2 backup population

Generated 2026-12-06 ~06:15 UTC from the track worktree code
(`track/h9-pruner-enablement`, HEAD `c9af8c4`) against the live
save dir `/home/mikey/urist/third_party/df_47_05/data/save`
(read-only — dry-run default, no `--delete`). Machine JSON in
`dry-run-report.json` in this directory. Counts are a snapshot:
the fort keeps playing and a new ~50 MB backup lands every
30 min (88 backups at 06:07 UTC, 89 by 06:15 UTC).

## Approved policy (2026-12-03)

Keep the newest N=24 dated backups; never delete anything
younger than 7 days; one keep per in-game week; 10 GiB disk
threshold; deletions authorized under that policy only.

## Result under the approved policy

| | |
|---|---|
| Dated S2 backups | **89** |
| Kept | **89** |
| To delete | **0** |
| Would free | **0 bytes** |
| Disk free | **116.1 GiB** (threshold 10 GiB — OK) |

**Why zero:** every backup is younger than 7 days. The oldest
(`gen2-region7-00332-0-00334-08-15`) is 1.54 days old; the
newest (`gen2-region7-00332-0-00337-09-09`) is minutes old.
The whole population dates from the move to this machine
(2026-12-04) — the fort has only been quicksaving here for
~2 days. The age guard keeps all of them, correctly.

Keep-reason census (every backup carries `young`):

| Keep reasons | Count |
|---|---|
| weekly + young | 53 |
| newest-24 + weekly + young | 22 |
| young only | 12 |
| newest-24 + young | 1 |
| newest + newest-24 + weekly + young | 1 |

Total `world.sav` bytes across the 89 backups: 3,141,373,052
(~2.9 GiB; full backup dirs ~50 MB each, ~4.4 GB total).

## Projection: what the first live deletion run will delete

Same population, `--min-age-days 0` (i.e. once everything has
aged past the 7-day guard — the earliest backups cross that
line ~2026-12-11):

| | |
|---|---|
| Would delete | **12 backups** |
| Would free | **584,647,171 bytes (~557.6 MiB)** |
| Would keep | 77 (newest 24 + weekly keeps) |

The 12 (all beyond the newest 24 and not a weekly newest):

```
gen2-region7-00332-0-00335-06-25
gen2-region7-00332-0-00335-09-01
gen2-region7-00332-0-00336-03-09
gen2-region7-00332-0-00336-06-10
gen2-region7-00332-0-00336-07-10
gen2-region7-00332-0-00336-07-12
gen2-region7-00332-0-00336-07-16
gen2-region7-00332-0-00336-07-25
gen2-region7-00332-0-00336-09-01
gen2-region7-00332-0-00336-09-15
gen2-region7-00332-0-00336-11-11
gen2-region7-00332-0-00336-11-17
```

Note the weekly rule is nearly a no-op at this backup density:
backups land ~10 in-game days apart, so most in-game weeks
hold at most one backup and the weekly keep retains it. The
12 above are the ones sharing a week with a newer backup.
By the time the first live deletion run happens the population
will be larger and the set will differ — re-run the dry-run
first and review its exact list; never delete from this stale
list.

## Disk guard (live)

The running S2 daemon (pid 2243545, started 2026-12-05 21:58
UTC from this repo at a HEAD containing the H9 guard) has
`min_free_disk_bytes: 10737418240` (10 GiB) in its live
`config.json`. Journal check 2026-12-06: 0 `DISK SPACE LOW`
events, 0 `prune` mentions in 8,107 `daemon_events` rows —
the guard has never tripped, consistent with 116 GiB free.

## First live deletion run (coordinator-owned)

1. Re-run the dry-run against the live save dir and review
   the exact `to_delete` list.
2. Run with `--delete` (same command + `--delete`), once.
3. Verify the pinned folder, the newest backup, and the
   `dead-*` / `crash*` / `damaged` folders are all still there.
4. To arm the weekly timer for deletion afterwards, add
   `--delete` to `urist-prune-backups.service`'s `ExecStart`
   and `systemctl --user daemon-reload` — or leave the timer
   dry-run-only and keep deleting by hand. Do not arm it
   before the first reviewed deletion run.
