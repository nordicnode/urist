# PROOF — scratch-daemon-worktree-df-dir

Branch: `track/scratch-daemon-worktree-df-dir`, base `origin/main`
(`8d40463`). Worktree:
`~/workspace/df-agent-harness-worktrees/scratch-daemon-worktree-df-dir`.

## Verdict

**Fix landed.** The guard's refusal was an over-broad path
assumption, and it was unsafe in the other direction too. The
fix distinguishes a legitimate worktree DF dir from the live
tree by resolving the live tree from the git common dir
instead of from the script's own checkout. Same safety, both
directions: a worktree DF dir now passes, the live tree is
still refused from any checkout.

## 1. Guard analysis — what it checked and why it refused

`scripts/scratch_daemon.py::validate_setup` refuses a `df_dir`
that equals `main_df_dir()`. Before this change:

```python
def main_df_dir() -> Path:
    return repo_root() / "third_party" / "df_47_05"
```

`repo_root()` is derived from the script's own location
(`Path(__file__).resolve().parent.parent`). So "the live tree"
meant "this checkout's `third_party/df_47_05`" — true only
when the script runs from the main checkout.

Two defects, both reproduced live on the unfixed code from
this worktree (see §3):

1. **False positive.** A worktree's own DF copy at
   `<worktree>/third_party/df_47_05` equals that worktree's
   `main_df_dir()`, so `init` refused it as "the main DF
   tree" — even though it is a different directory from the
   live tree. Worktrees really do carry DF copies there
   (e.g. `df-agent-harness-worktrees/idle-and-breaking-dwarf/
   third_party/df_47_05` exists), and the daemon's empty
   `df_dir` default is documented as resolving to "the
   worktree's `third_party/df_47_05`" (`events.py:2508`
   comment). That is the defect the brief names.
2. **False negative (worse).** From a worktree, the REAL live
   tree (`~/workspace/df-agent-harness/third_party/df_47_05`)
   does NOT equal the worktree's `main_df_dir()`, so the
   identity guard did not fire at all. The only error
   returned for the live tree was the incidental region5
   absence ("no region5 save under ..."). If region5 were
   ever restored into the live tree, nothing in the guard
   would stop a scratch daemon being pointed at the live
   fort. The guard's protection evaporated exactly where
   the workaround (hand-written `config.json` + direct
   `dfh.py` start, which bypasses ALL guards) was pushing
   people.

The refusal was therefore NOT protecting something real in
the worktree case: the path it protected was the wrong path.
The state-dir guard (`~/.config/df-agent-harness`, absolute)
and the port guards (constants 8766/5000) are unaffected by
checkouts and needed no change.

## 2. The fix

`scripts/scratch_daemon.py` (+59/−1, `main_df_dir()` +
new `_git_common_dir()`; no change to `validate_setup`'s
logic, only its docstring):

- `main_df_dir()` now returns
  `<main checkout>/third_party/df_47_05`, where the main
  checkout is the parent of the git common dir:
  `git -C <repo_root> rev-parse --git-common-dir`. A
  linked worktree's common dir IS the main checkout's
  `.git` (verified: from this worktree it returns
  `/home/hatch/workspace/df-agent-harness/.git`; from the
  main checkout it returns `.git`, resolved against the
  checkout). Pattern follows the existing precedent in
  `src/dfagent_harness/evaluation.py` (`git -C ... rev-parse`,
  `capture_output`, 30 s timeout, fail-None).
- Fallbacks, all fail-closed: no git binary / non-zero exit /
  empty output / a common dir not named `.git` (e.g. a bare
  repo) / an unresolvable path → fall back to this
  checkout's own tree, i.e. exactly the old behaviour. The
  script's own tree is still refused; the fallback only
  loses the worktree distinction, never the protection.
- `Path.resolve()` on both sides of the comparison (already
  in `validate_setup`) means a symlink pointing at the live
  tree still resolves to the live tree and is refused.
- Deliberately NOT changed: exact-equality semantics (a
  parent/child of the live tree is not the live tree; the
  region5 check still fails those), and the state-dir/port
  guards.

Known same-pattern elsewhere, NOT fixed here (out of scope
for this brief, needs its own brief): `scripts/
teardown_scratch.py::default_live()` resolves the live DF
dir from its own file location the same way, so it
misidentifies the live tree when run from a worktree too.

## 3. Live proof (VM, this worktree, unfixed → fixed)

All runs used the worktree's `scripts/scratch_daemon.py`
with the main checkout's `.venv` (worktrees carry no
`.venv` of their own). DF dirs were stubs containing only
`data/save/region5/` — that is exactly what `init` inspects
(existence + region5 presence); no DF, daemon, or Xvfb was
started at any point, so no scratch stack exists to tear
down (see §5). State dirs were fresh `/tmp` dirs.

### Pre-fix (unfixed code, `8d40463`)

- `init --df-dir <worktree>/third_party/df_47_05` →
  **exit 1**: `df dir .../scratch-daemon-worktree-df-dir/
  third_party/df_47_05 IS the main DF tree — refusing`
  (false positive reproduced).
- `validate_setup(<live tree>)` from the worktree → errors
  were ONLY `no region5 save under .../df_47_05/data/save`;
  **no "main DF tree" error** (false negative reproduced).
- Control: `init --df-dir <worktree>/scratch/
  scratch-daemon-worktree-df-dir/df` (a non-`third_party`
  worktree path) succeeded pre-fix, exit 0 — confirming the
  refusal was purely the `third_party/df_47_05` path
  equality, not anything about the worktree itself.

### Post-fix (this branch)

1. `init --state-dir /tmp/sd-wt-proof/post/state-wt
   --df-dir <worktree>/third_party/df_47_05
   --http-port 8795 --df-port 5010 --display :110` →
   **exit 0**, `config.json written`, `df_dir` recorded as
   the worktree path, `loop_paused: true`,
   `diary_enabled: false`. The worktree DF dir passes.
2. `init --df-dir /home/hatch/workspace/df-agent-harness/
   third_party/df_47_05` (the live tree) → **exit 1**:
   `df dir ... IS the main DF tree — refusing` (plus the
   region5 note). The live tree is refused by identity.
3. `init --df-dir /tmp/sd-wt-proof/post/linked-df` (symlink
   → live tree) → **exit 1**: `IS the main DF tree`.
   Symlink indirection does not bypass the guard.
4. `init --state-dir ~/.config/df-agent-harness --df-dir
   <worktree>/third_party/df_47_05` → **exit 1**: `state
   dir ... IS the live daemon's state dir — refusing`.
   The live-state-dir guard is intact alongside the fix
   (validation runs before any write, so the live
   `config.json` was never touched).

## 4. Tests

- `tests/test_scratch_daemon.py`: 8 new tests in
  `TestLiveDfDirResolution` (36 tests total in the file,
  all passing): unmocked git-common-dir resolution;
  mocked fake-main resolution; fake live tree with region5
  present refused by identity alone (exactly 1 error);
  worktree DF copy passes; symlink to the live tree
  refused; no-git fallback to own-checkout tree; non-`.git`
  common dir rejected; unmocked worktree-only test
  (skipped unless run from a linked worktree) that the
  worktree's own `third_party/df_47_05` validates and the
  real live tree is refused by identity.
- Full offline suite (exact AGENTS.md invocation, on the
  final code): **7505 passed, 2 skipped, 13 deselected,
  1694 subtests passed** in 348 s. An identical earlier run
  (before a one-line review fix widening an except clause)
  gave the same tally.
- `ruff check scripts/scratch_daemon.py
  tests/test_scratch_daemon.py`: **clean** (`All checks
  passed!`). `ruff format --check` reports both files, but
  it reports the identical files at HEAD too — the repo's
  enforced bar is `ruff check` (CI `lint.yml`), and no
  reformat was applied, to avoid a 600+-line unrelated
  diff.

## 5. Scratch-stack teardown

No scratch stack was started in this track: no DF, no
daemon, no Xvfb was ever launched — only `init`
(config-writing) and pure `validate_setup` calls. There is
nothing to tear down and no `stack.json` exists. The
`third_party/df_47_05/data/save/region5/` and
`scratch/scratch-daemon-worktree-df-dir/df/data/save/region5/`
stubs in this worktree are gitignored (`third_party/
df_47_05/`, `scratch/`), contain no game files, and are not
part of the commit; the `/tmp/sd-wt-proof/` state dirs are
ephemeral. The live S2 daemon/fort and the year-run-336
stack were never touched (Mikey's machine asleep).

## 6. Files changed

- `scripts/scratch_daemon.py` (+59/−1): `_git_common_dir()`,
  `main_df_dir()` rework, `validate_setup` docstring.
- `tests/test_scratch_daemon.py` (+146): 8 new tests.
- `proof/scratch-daemon-worktree-df-dir/PROOF.md` (this file).
- `proof/scratch-daemon-worktree-df-dir/SELF-REVIEW.md`
  (pre-push self-review).
