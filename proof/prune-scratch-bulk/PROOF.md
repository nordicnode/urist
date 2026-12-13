# prune-scratch-bulk — proof

Track: scratch prune actually reclaims the bulk.
Branch `track/prune-scratch-bulk` off origin/main `6c89c37`.
No scratch stack was started (no DF/daemon/Xvfb): the live
proof is the pruner run `--delete` against a synthetic
scratch tree in the real layout shapes, plus a dry-run
against the real scratch root. `--delete` was NOT run on
the real tree — arming is the coordinator's call after
review.

## Root cause (sampled, not a full du)

Coordinator evidence: scratch/ 122G, 248 entries, 56 df/
trees; `prune_scratch.py` dry-run found 2 candidates /
0.28 GiB, 166 kept (reproduced exactly before the fix:
2 trees, 0.283 GiB, 161 "too young" / 4 protected /
1 live-state overlap).

Targeted sampling of a few trees:

- `scratch/m2-embark/df` 4.6G with 168 save folders;
  `scratch/dig-ok1-stone/df` 150M with 2; a fresh tree
  (`animal-planner/df`) 111M with no saves yet. State dirs
  ~136K. So the bulk is inside df/ trees, in `data/save/`.
- Stat-only census of all 55 real df/ trees: 4,061 save
  folders, 3,705 with `world.sav` (median 17-32 MiB,
  folders 30-46 MB). Every tree is a full copy of a tree
  whose `data/save/` had accumulated ~150 dated backups
  (`gen2-region7-00332-0-00334-07-15`, `region4-00440-01-15`,
  ...). Save-folder ages: 139 under 1d, 434 at 3-7d, 2,857
  at 7-14d, 275 at 14d+.
- Every tree's newest save was under 14 days old (30 trees
  3-7d, 16 trees 7-14d, none 14d+), so the 14-day
  whole-tree age guard kept nearly everything — and would
  keep doing so while tracks keep copying fresh trees.
- DF binaries are hardlinked between scratch copies (same
  inode, nlink 2); save folders are real copies (nlink 1).
  The old `_size_bytes` counted hardlinked files in full,
  overstating reclaim.
- Save folders without `world.sav` (356) are almost all
  `current` (53) or dead/crash/damaged-marker saves — the
  guard set already names them.
- Only the live state dir and `scratch/live-checkpoint/
  state` contain `checkpoints/`.

## Fix (scripts/prune_scratch.py)

Three grains, all existing guards preserved (live tree/
state overlap, protected markers retired/archive/proof/
scenario/dead/crash/damaged on entry/tree/save names,
symlinks, occupied cwd, unreadable age, banned roots),
delete path re-checks guards:

1. Save thinning: inside an unprotected, unoccupied
   scratch df/ tree, save folders beyond the newest
   `--save-keep` (default 3, by world.sav mtime) and older
   than `--save-min-age-days` (default 3) are pruned
   whatever the tree's age. `current`, protected-marker
   and no-world.sav folders are never thinned and do not
   consume retention slots. Delete-time recheck recomputes
   the tree's whole save plan (guards + retention + age).
2. Whole df/ trees older than `--df-min-age-days`
   (default 7; re-extractable from the kept tarballs).
3. state/ subtrees and config state dirs keep the 14-day
   `--min-age-days` guard (journals are evidence, small).

Plus: a non-empty `checkpoints/` dir anywhere in a
candidate is a hard keep; reclaimable bytes count only
single-hardlink files (honest reclaim); sizing is fanned
out over 8 threads (exact sum, order preserved — the real
dry-run still took 3m31s under live-fort contention,
stat-bound over ~2.6M files; acceptable for the weekly
timer, noted for the coordinator); the live DF tree is
resolved from the git common dir (same fix as
teardown_scratch/scratch_daemon — the old code resolved it
from the script's own checkout, so a worktree invocation
pointing at the real scratch root had no live-tree guard),
with a `--live-df-dir` override. Verified from this
worktree: resolves to
`/home/hatch/workspace/df-agent-harness/third_party/df_47_05`.

systemd unit comment updated to the new grains; the timer
still ships dry-run only.

## Dry-run against the real scratch root (no --delete)

Before: 2 trees, 0.28 GiB reclaimable, 166 kept.
After: 22 trees (43.79 GiB) + 1,850 save folders thinned
across 21 df/ trees (52.34 GiB) = **96.13 GiB reclaimable**,
146 trees kept (140 too young, 4 protected, 1 checkpoints,
1 live-state overlap). Save keep reasons: 82 retained
newest, 124 too young, 170 protected-name, 30 current.
No protected-marker, checkpoints, live-tree or live-state
path appears in the delete list (checked programmatically).

Arming consideration for the coordinator: thinning also
applies to the shared `m2-embark` (97 saves) and
`lp8-diary-feed` (98) trees when no process has cwd inside
them — newest 3 + under-3-day saves survive, older named
bases do not. `--save-keep` can be raised for the first
armed run if that is unwanted.

## Live proof (synthetic tree, --delete)

`synthetic_proof.py` builds a scratch root in the sampled
real shapes (young df tree with dated backups + current +
dead-marker save + hardlinked binary, occupied tree with a
real `sleep` process cwd inside it, scenario-protected
entry, old df tree, checkpoints state, retired archive,
live state/df), runs the CLI with `--delete`, and asserts
16 guard/retention checks. Result (`synthetic-proof.log`):
all PASS; reported reclaimable 40.0 MiB, allocated bytes
reclaimed exactly 40.0 MiB (6 saves x 6 MiB + old df tree
3 MiB + old config state 1 MiB; hardlinked 10 MiB binary
not counted, intact after).

## Tests / suite / ruff

- `tests/test_prune_scratch.py`: 16 passed (7 pre-existing
  + 9 new: thinning retention/protected/current, young
  saves beyond retention, occupied+protected not thinned,
  df ages out before state, checkpoints never pruned,
  hardlink reclaim accounting, delete-time stale-plan
  refusal, bad save params, live-dir resolution shape).
  Fixtures use the sampled real names/shapes.
- Offline suite (exact AGENTS.md invocation, sparse
  worktree): 8705 passed, 1 skipped, 6 failed — all 6
  proven environmental and rerun green: 5 evaluation tests
  needed `scenarios/` outside the sparse cone (4 passed +
  1 skipped, S0 anchor absent in worktree, after adding it
  to the cone) and 1 farm-task test hit a sqlite disk I/O
  error under disk pressure (passed on rerun).
- Ruff clean on changed files.

## Self-review

Pre-push self-review done as critic over the full diff.
Findings fixed before push: NaN/inf age guards would have
silently disabled the age check (all NaN comparisons are
False) — now refused in `_check_age` with tests. Checked:
untrusted input is CLI args only (all validated, bool
rejected); error paths exit 2 on bad params, guards fail
closed (unreadable checkpoints/age keep the candidate);
no duplicated guard logic (hard/age split shared by plan,
execute, thinning); docstring + systemd unit updated to
the new grains; new CLI surface covered by offline tests.
No other issues.
