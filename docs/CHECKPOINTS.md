# CHECKPOINTS.md — save checkpoints outside the DF save dir

A checkpoint is a verified copy of one DF save folder stored
outside the DF save tree (`data/save/`), so a run can return to
a known fort state after a failure and be repeatable — and so
DF's own autosaves and dated backups inside `data/save` can
never overwrite the only copy. (R2-29; GOAL.md step 11:
"M2 needs save/restore checkpoints".)

## Layout

```
<checkpoint-root>/<name>/manifest.json
<checkpoint-root>/<name>/save/<the save folder's files>
```

The manifest records every file's relative path, size, and
sha256, plus the source save name, creation time, and an
optional note. The checkpoint root is the operator's choice —
the daemon state dir (`<state-dir>/checkpoints`) is the natural
home. A root inside the DF save tree is refused.

## Commands

```
.venv/bin/python scripts/checkpoint.py create \
    --save-dir <df>/data/save/<save> \
    --root <state-dir>/checkpoints --name before-siege
.venv/bin/python scripts/checkpoint.py list --root <state-dir>/checkpoints
.venv/bin/python scripts/checkpoint.py verify \
    --checkpoint <state-dir>/checkpoints/before-siege
.venv/bin/python scripts/checkpoint.py restore \
    --checkpoint <state-dir>/checkpoints/before-siege \
    --dest <df>/data/save/<save> --overwrite
```

JSON on stdout; refusals exit 2 with the reason named.

## Rules the tool enforces

- **Create copies the on-disk save.** To checkpoint the fort as
  it currently stands in memory, quicksave first, then create.
- **A checkpoint is never overwritten.** Creating an existing
  name is refused; pick a new name.
- **Create is atomic.** The copy lands in a temp sibling, is
  hashed there, and is renamed into place only when complete.
- **Restore verifies before touching the destination**, then
  re-verifies the restored copy in a temp sibling before
  swapping it in. A corrupt checkpoint (missing, extra,
  resized, or changed files, all named) leaves the current
  save untouched.
- **An existing destination needs `--overwrite`.**
- Symlinks in a save folder are refused: a checkpoint must be
  self-contained, never a link back into the live tree.

## Restoring under a running stack

Stop the daemon before restoring over the live save folder:
the daemon's shutdown quicksave writes the in-memory fort over
the restored files. The safe order is: stop daemon, restore,
reload the save (`scripts/reload_fort.py <save> --exact` with
the stack's port/display), restart the daemon. Restoring to a
new folder name needs none of this.

## Model presentation

Operator tooling only. Checkpoints are not pushed to the
snapshot and cost the model nothing; the agent returns to a
checkpoint only when the operator restores one.

## Scheduled live checkpoints (2026-12-13)

The live Zokunthob save was lost when `third_party/df_47_05`
vanished (VM replacement / disk-quota churn): R2-29
checkpoints existed, but nothing ever scheduled one for the
live fort, so the only copy lived inside the DF tree. Now
the daemon schedules them:

- After every verified quicksave (the live-save pointer
  write — the pointer only ever names a verified save) and
  on a periodic pointer check (`live_checkpoint_interval`,
  default 1800 s; the first tick checks immediately, so a
  fresh embark is covered before its first quicksave), the
  daemon copies the on-disk save to
  `<state-dir>/checkpoints` — outside the DF tree and outside
  the workspace.
- Deduped by `world.sav` sha256: an unchanged save costs one
  hash, no copy. A save landing mid-copy discards the
  checkpoint loudly (torn-copy proof), never stores it under
  a verified manifest. The new checkpoint is re-verified
  against its manifest before retention runs.
- Bounded retention: newest `live_checkpoint_keep`
  (default 8, ~400 MB worst case; 0 disables scheduling).
  Only `kind: "live-auto"` checkpoints are pruned — manual
  checkpoints are never deleted by the scheduler, and a
  corrupt live checkpoint is kept and journaled, not
  silently destroyed.
- Failures journal `daemon_error` and retry at the next
  quicksave/check; a checkpoint failure never kills a
  quicksave or a tick. Below the disk threshold
  (`min_free_disk_bytes`) checkpointing skips loudly.

Operator handles on the same mechanism:

```
.venv/bin/python scripts/checkpoint.py create-live \
    --save-dir <df>/data/save/<save> \
    --root <state-dir>/checkpoints --keep 8
.venv/bin/python scripts/checkpoint.py restore-latest \
    --root <state-dir>/checkpoints \
    --dest <df>/data/save/<save>
.venv/bin/python scripts/checkpoint.py prune-live \
    --root <state-dir>/checkpoints --keep 8
```

Recovery when the DF tree is gone: rebuild the tree
(`scripts/recover.sh`), `restore-latest` into
`data/save/<source_save>` (the manifest names it), point
the supervisor at it (`install-supervisor.sh --save
<source_save>`), reload. Proven live on scratch
2026-12-13: checkpoint created by the daemon, the scratch
DF tree's save deleted, restore + reload at the identical
tick/citizens (`proof/live-checkpoint/PROOF.md`).

## Scratch disk guard

`scripts/prune_scratch.py` reclaims old scratch bulk — the
`df/` and `state/` subtrees of `scratch/<track>/` and whole
`~/.config/df-agent-harness-scratch-*` dirs older than 14
days — keeping logs/results/stack.json evidence. Dry-run by
default; `urist-prune-scratch.timer` runs the weekly report
(installed + enabled by `install-supervisor.sh`, deletes
nothing). Guards in code: never the live DF tree or live
state dir, never `proof/`/`scenario-saves/`/`saves-clean/`
roots, never retired/archive/proof/scenario/crash-evidence
names, never symlinks, never a tree a running process has
its cwd in, never anything young or unreadable-aged.
Arming deletion (`--delete` in the unit) is a coordinator
decision after reviewing a dry-run report.
