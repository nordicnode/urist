# PROOF — R2-29 save checkpoints outside the DF save dir

Branch `track/next-step` off main `502ba4e`. VM only; main
fort Zokunthob (:99/5000/8766, DF pid 11068, daemon pid 11406)
never touched — both still listening after teardown.
Clean-machine clone untouched. No merge/push/deploy.

Row choice: of the remaining tractable/design rows
(R2-27/28/29/30/31/32, R2-6, R2-35), R2-29 is the smallest
self-contained step: zero code, a stated purpose (GOAL step
11: "M2 needs save/restore checkpoints (a fort state the agent
can return to after a failure, so a run is repeatable)"), and
a live end-to-end bar that fits one scratch run. R2-27's
seasonal half already exists (history.py + GET /v1/history);
its yearly/retrieval/causal remainder and R2-28/30/31 are
design-scale, R2-32 needs meeting-screen staging, R2-6/R2-35
are multi-hour serial runs.

## What landed

- `src/dfagent_harness/checkpoints.py` — create / verify /
  list / restore. Layout `<root>/<name>/{manifest.json,save/}`;
  manifest carries every file's rel path, size, sha256.
  Create refuses a root inside the DF save tree (the R2-29
  point: DF cannot overwrite it), an existing name, a folder
  with no `world.sav`, and symlinks; copies to a temp sibling,
  hashes, renames into place. Restore verifies the checkpoint
  BEFORE touching the destination, re-verifies the copy in a
  temp sibling, then swaps (replaced folder removed only
  after the new one is in place); existing destination needs
  explicit overwrite. Malformed manifests (version, name
  mismatch, traversal/abs paths, non-int/bool sizes, bad
  sha256, duplicate paths, count/total mismatch) all refused
  named.
- `scripts/checkpoint.py` — create/list/verify/restore CLI,
  JSON stdout, refusals exit 2.
- `docs/CHECKPOINTS.md` — layout, commands, rules, the
  stop-daemon-before-restore hazard, model presentation
  (operator-only, nothing on the snapshot).
- `tests/test_checkpoints.py` — 32 tests; fixture file names
  live-grounded in the clean base save (world.sav, unit-0.dat,
  feature-1-1.dat, raw/).

## Live proof — scratch :98 / RPC 5001 / daemon 8770

Stack recorded (`scratch/next-step-r2-29/stack.json` in the
main checkout: daemon 12905, DF 12829, Xvfb 12815), daemon
loop-paused, save `r229-clean` copied from saves-clean.
Probe: `probe.py` in this folder.

- A (loaded, paused): date 125-04-01, tick 101323,
  citizens 7, drink 38.
- Create with root inside the save tree refused rc 2
  ("checkpoints live outside the DF save dir"). Create
  `clean-base` outside: 505 files, 18,283,240 bytes; verify
  ok; list ok; checkpoint world.sav sha256 =
  de821b0f… = live save's.
- Mutate: unpaused ~646 ticks (tick 101969, drink 35),
  quicksave over the save; world.sav sha256 changed to
  fa3e01e0….
- Corrupt-checkpoint restore refused rc 2 ("size changed
  world.sav"), destination hash unchanged.
- Daemon stopped first (its shutdown quicksave would write
  the mutated in-memory fort over restored files — found by
  the first probe run, now documented), restore
  `clean-base --overwrite` rc 0, world.sav hash back to
  de821b0f…, `reload_fort.py r229-clean --exact` rc 0
  (loaded paused, citizens 7, drink 38).
- C (restored + reloaded): date 125-04-01, tick 101323,
  citizens 7, drink 38 — identical to A on every field.
  **PASS.**

Teardown: recorded daemon/DF pids already gone (daemon
stopped by probe, DF replaced by reload_fort); teardown
verified the new DF listener pid 13106 as this stack's and
SIGKILLed it, Xvfb 12815 SIGTERM; stack DOWN, ports free,
`check` rc 0. Main 5000/8766 still listening, same pids.

## Suite / ruff / self-review

Offline suite (exact AGENTS.md invocation, PYTHONPATH at the
worktree src): **8481 passed, 2 skipped, 13 deselected, 1941
subtests; 8 failed, all
`test_install_supervisor.py::TestInstallSupervisorStep2`** —
the known worktree-environment failures (same file: 10 passed
in the main checkout, verified this track). Ruff clean
(`ruff check src/ scripts/checkpoint.py
tests/test_checkpoints.py proof/next-step-r2-29/probe.py`).
Pre-push self-review of the full diff done before commit, no
issues: untrusted input (manifest JSON, names, notes) fully
type-validated with malformed tables; every refusal is a
CheckpointError -> CLI exit 2, nothing partial left behind
(temp dirs removed on failure); no duplicated blocks; docs
match code; new surface is a CLI with offline tests, no new
HTTP endpoint.
