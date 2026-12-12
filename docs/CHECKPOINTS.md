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
