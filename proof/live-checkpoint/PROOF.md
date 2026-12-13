# Live checkpoint — scheduled checkpoints outside the DF tree + scratch disk guard (2026-12-13)

Branch `track/live-checkpoint` off main `9f01d95`. Scratch stack
`:120` / DFHack RPC 5020 / HTTP 8805, DF tree
`scratch/live-checkpoint/df` (real copy of the live DF tree,
saves excluded), state `scratch/live-checkpoint/state`, save
`region2-00125-04-01` copied real from
`saves-clean/region2-00125-04-01-clean`. Live fort read-only
except one checkpoint creation via the harness CLI (below).
Stacks recorded at `scratch/live-checkpoint/stack.json` and
`stack2.json`; teardown at the end of this file.

## The loss

2026-12-13 the live Zokunthob save was lost when
`third_party/df_47_05` vanished (VM replacement / disk-quota
churn; scratch had grown to 122 GB of per-track DF copies).
R2-29 checkpoints existed (`checkpoints.py`, verified
manifests, restore) but nothing ever scheduled one for the
live fort, so the only copy lived inside the DF tree.

## Fix (general mechanism)

- **Daemon-scheduled live checkpoints**
  (`checkpoints.create_live_checkpoint`, daemon hooks):
  after every verified quicksave (the live-save pointer
  write — the pointer only ever names a verified save), on
  a dedicated thread that checks immediately at startup
  (before seeding/planner) and then every
  `live_checkpoint_interval` (default 1800 s), and on the
  tick tail. Copy lands in `<state-dir>/checkpoints`,
  outside the DF tree and the workspace. Deduped by
  `world.sav` sha256; a save landing mid-copy discards the
  checkpoint loudly (torn-copy proof: pre-copy hash +
  mtime/size must match the copy); re-verified against its
  sha256 manifest before retention. Bounded retention:
  newest `live_checkpoint_keep` (default 8, ~400 MB worst
  case; 0 disables). Only `kind: "live-auto"` checkpoints
  are pruned — manual checkpoints never, corrupt live
  checkpoints kept + journaled. Failures journal
  `daemon_error`, never kill a quicksave/tick; disk
  threshold skips loudly. Save-name traversal refused.
  First scratch attempt proved the tick tail alone is not a
  schedule (no tick tail in ~6 min under load, 0 decisions)
  — hence the startup thread, which touches only files,
  never RPC.
- **Recovery CLI**: `checkpoint.py create-live /
  restore-latest / prune-live` on the same mechanism.
  Recovery: rebuild tree, `restore-latest` into
  `data/save/<source_save>`, `install-supervisor.sh --save
  <source_save>`, reload.
- **Scratch disk guard** (`scripts/prune_scratch.py` +
  `urist-prune-scratch.{service,timer}`, weekly dry-run
  report installed/enabled by `install-supervisor.sh`,
  deletes nothing): reclaims `scratch/<track>/{df,state}`
  and `~/.config/df-agent-harness-scratch-*` older than
  14 days, keeping logs/results/stack.json. Guards in code:
  never live DF tree / live state dir, never
  proof/scenario-saves/saves-clean roots, never
  retired/archive/proof/scenario/crash-evidence names,
  never symlinks, never a tree a running process has its
  cwd in, never young/unreadable-aged; delete re-checks
  every guard. Arming `--delete` is coordinator-owned.

## Live proof (scratch, real game)

1. Reload clean base: `loaded: focus=dwarfmode/Default
   date=125-04-01 paused=True citizens=7 drink=38 food=32
   wood=123`; Lua clock `year=125 tick=101323`.
2. Daemon (worktree code) started with the pointer naming
   `region2-00125-04-01`: within seconds of startup the
   checkpoint thread created
   `live-20261213-022615` (505 files, 18,283,258 bytes,
   journal `live_checkpoint ... stored outside the DF tree
   ... verified; pruned none`); `checkpoint.py verify`
   ok=true.
3. Teardown stop-quicksave exercised the quicksave hook:
   dated backup `region2-00125-04-01-00125-04-01` written,
   pointer moved (`source: daemon-quicksave`), checkpoint
   `live-20261213-022712` created from it (504 files,
   18,275,366 bytes, verified).
4. **DF-tree save deleted**: `rm -rf scratch/live-checkpoint/
   df/data/save/*` (save dir empty — the 2026-12-13 loss
   shape). `checkpoint.py restore-latest` restored
   `live-20261213-022712` into `data/save/region2-00125-04-01`.
5. Reload restored save: `loaded: ... date=125-04-01
   paused=True citizens=7 drink=38 food=32 wood=123`;
   Lua clock `LC-RESTORED year=125 tick=101323` —
   **identical tick and citizens** to step 1.

## Live fort (read-only + one CLI checkpoint)

`checkpoint.py create-live` on the pointer save
`gen2-region6-01050-01-15` into
`~/.config/df-agent-harness-scratch-s2/checkpoints`:
`live-20261213-022835`, 423 files, 46,564,458 bytes,
world.sav sha256 `47638cf0...725b2`, verified by the
create path; `list` ok=true. Live daemon health ok after.
The scheduled mechanism itself deploys with the daemon
merge/restart (coordinator-owned); until then this manual
checkpoint is the outside-the-tree copy.

## Scratch guard dry-run (real roots)

`prune_scratch.py --scratch-root ~/workspace/df-agent-
harness/scratch --config-root ~/.config --live-state-dir
~/.config/df-agent-harness-scratch-s2`: 2 candidates,
0.28 GiB reclaimable (`navigate-embark-guard/df`,
`r2-33-embark/df`, both >14 d), 166 kept (161 too young,
4 protected-name incl. the retired Mörulethad archive,
1 live state dir overlap). Free disk 43.7 GiB. Nothing
deleted (dry-run default).

## Offline

Exact AGENTS.md offline invocation (with `PYTHONPATH=
src:scripts` and the main repo venv — the worktree has no
`.venv` and the main venv lost its editable install in the
VM replacement; plain `.venv/bin/python -m pytest` fails
collection on main too): 8678 passed, 2 skipped, 10 failed in 379 s — all 10 then
fixed/proven environmental and re-run green together
(99 passed): 8 install-supervisor tests resolved the LIVE
pointer (new fort lineage, rc 7; fixture now hermetic via
the URIST_STATE_DIR/SAVE_DIR seams, unit count 7->9), 1
save-pointer test fixture missing the new checkpoint lock,
1 fort_watch ENOSPC (/tmp tmpfs 96% full, 452 MB
sluice-target; passes with workspace TMPDIR). A second
full run was stopped at 18% after 14 min (workspace-TMPDIR
IO starvation under live load) — coordinator gate should
re-run the full suite. Ruff clean on all
touched files. New tests: live checkpoint
create/dedupe/retention/manual-kept/corrupt-kept/bad-keep/
restore-latest/torn-copy, daemon config validation,
pointer-writer checkpoint + traversal refusal, prune
guards (old/young/retired/occupied/symlink/banned-roots/
dry-run).

Pre-push self-review: full diff re-read as critic.
Findings fixed before commit: tick-tail-only scheduling
(not a schedule under load -> startup thread), pointer
save-name traversal guard, prune age markers (dir mtime
kept dead trees young -> content markers), free-bytes
probe on a missing scratch root. No new HTTP endpoint.

## Teardown

Phase 1 stack (daemon 31735, DF 27678, Xvfb 27268):
`teardown_scratch.py teardown` rc=0, "stack
'live-checkpoint' is DOWN (all pids gone, ports free)".
Phase 2 restore stack (DF 31923, Xvfb 31890, no daemon):
rc=0, DOWN. Verified after: ports 5020/8805 free,
`/tmp/.X11-unix` holds only X99 (live). Live stack
(22939/23057, :99/5000/8766) untouched throughout.
