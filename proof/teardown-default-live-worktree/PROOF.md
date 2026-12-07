# PROOF — teardown-default-live-worktree

Branch: `track/teardown-default-live-worktree`, base `origin/main`
(`6798281`). Worktree:
`~/workspace/df-agent-harness-worktrees/teardown-default-live-worktree`.

## Verdict

**Fix landed.** `default_live()` resolved the live DF tree from the
script's own checkout (`repo_root()/third_party/df_47_05`), so from a
worktree it refused the worktree's own DF copy as "the main DF tree"
and let the real live tree through unrecognized. It now resolves the
live tree from the git common dir, the same fix as the
scratch-daemon track — same safety, both directions.

One correction to the brief: the source fix is **not** merged at
`3c60bcf` — `3c60bcf` merges `track/loop-detector-count-discrepancy`.
The scratch-daemon fix lives, unmerged, on
`origin/track/scratch-daemon-worktree-df-dir` at `ae6f762`
("scratch_daemon: resolve live DF tree from git common dir, not own
checkout"). This track applies the identical pattern to
`teardown_scratch.py`; the analysis below was verified against
`ae6f762` directly.

## 1. Resolver analysis

`scripts/teardown_scratch.py::default_live()` (pre-fix):

```python
def default_live() -> LiveStack:
    return LiveStack(
        df_dir=str(repo_root() / "third_party" / "df_47_05"),
        state_dir=str(Path.home() / ".config" / MAIN_STATE_DIR_NAME))
```

`repo_root()` derives from the script's own location, so "the live
tree" meant "this checkout's `third_party/df_47_05`" — true only
from the main checkout. `default_live()` feeds every guard in the
script: `validate_stack` (record/check/teardown load), `verify_pid`
(DF cwd vs live tree), and `verify_port_listeners` (same verifier).
Both defects reproduced live from this worktree, pre-fix (§3):

1. **False positive.** A stack naming the worktree's own
   `<worktree>/third_party/df_47_05` was refused at `record` as
   "IS the main DF tree".
2. **False negative (worse).** A stack naming the real live tree
   (`~/workspace/df-agent-harness/third_party/df_47_05`) was
   recorded without complaint (rc=0, stack file written). The
   identity guard did not fire at all; only the per-PID cwd check
   in `verify_pid` would have caught a live DF pid later — and
   only if a live DF happened to be running.

The state-dir guard (`~/.config/df-agent-harness-scratch-s2`,
absolute) and the port/display guards (constants) are unaffected by
checkouts and needed no change.

## 2. The fix

`scripts/teardown_scratch.py` (+70/−3, `default_live()` + new
`_git_common_dir()`; nothing else touched):

- `_git_common_dir(checkout)` runs
  `git -C <checkout> rev-parse --git-common-dir` (30 s timeout,
  fail-None on missing git / non-zero exit / empty output / a
  common dir not named `.git` / an unresolvable path). A linked
  worktree's common dir IS the main checkout's `.git`.
- `default_live()` now returns
  `<main checkout>/third_party/df_47_05` — the parent of the git
  common dir — falling back to this checkout's own tree when git
  cannot answer (exactly the old behaviour: the script's own tree
  is still refused, which is the fail-closed direction for a
  non-git copy).
- `Path.resolve()` on both sides of the comparison (already in
  `validate_stack` / `verify_pid`) means a symlink pointing at the
  live tree still resolves to the live tree and is refused.

**Duplicate, not shared.** `_git_common_dir` is deliberately
duplicated from `scripts/scratch_daemon.py` rather than imported:
both scripts are stdlib-only, import-independent CLIs (see the
`teardown_scratch.py` module docstring), so sharing would couple
them through an importlib path trick. The helper's docstring says
so and says to keep the two in sync. This is the option the brief
explicitly allows.

## 3. Live proof (VM, this worktree, unfixed → fixed)

All runs used the worktree's `scripts/teardown_scratch.py` with the
main checkout's `.venv` (worktrees carry no `.venv` of their own).
No DF, daemon, or Xvfb was started at any point, so no scratch
stack exists to tear down (§5). Stack files were written to /tmp
and removed afterwards; the only PIDs named were dead ones
(999999). The worktree's `third_party/df_47_05` was created as an
empty stub dir (gitignored path) so the paths named were real dirs.

`git -C <worktree> rev-parse --git-common-dir` →
`/home/hatch/workspace/df-agent-harness/.git`; from the main
checkout it returns `.git` (resolved against the checkout).

### Pre-fix (unfixed code, `6798281`)

- `default_live().df_dir` →
  `.../teardown-default-live-worktree/third_party/df_47_05`
  (the worktree's own tree).
- `record --df-dir <worktree>/third_party/df_47_05 ...` → **rc=2**:
  `df_dir .../teardown-default-live-worktree/third_party/df_47_05
  IS the main DF tree — refusing` (false positive reproduced).
- `record --df-dir <main checkout>/third_party/df_47_05 ...` →
  **rc=0, stack file written** (false negative reproduced).

### Post-fix

- `default_live().df_dir` →
  `/home/hatch/workspace/df-agent-harness/third_party/df_47_05`
  (the main checkout's tree).
- `record --df-dir <worktree>/third_party/df_47_05 ...` → **rc=0**,
  stack recorded (worktree dir passes).
- `record --df-dir <main checkout>/third_party/df_47_05 ...` →
  **rc=2**: `df_dir /home/hatch/workspace/df-agent-harness/
  third_party/df_47_05 IS the main DF tree — refusing` (live tree
  refused).
- `check --stack <worktree-dir stack, dead pid>` → **rc=0**:
  `daemon pid 999999: down (pid 999999 already gone)`, `stack
  'post-fix-wt' is DOWN` (the whole check path accepts the
  worktree dir).
- `check --stack <hand-written stack naming the live tree>` →
  **rc=2**: `df_dir ... IS the main DF tree — refusing` (load-time
  refusal, before any PID is looked at).

### Fallback behaviour (live)

- No git on PATH (`env -i PATH=/nonexistent ...`):
  `_git_common_dir` → `None`, `default_live().df_dir` → the
  worktree's own tree (old behaviour, fail-closed).
- Non-repo checkout (`/tmp/not-a-repo`): `_git_common_dir` →
  `None`.

## 4. Offline tests

9 new tests in `tests/test_teardown_scratch.py`
(`TestDefaultLiveResolution`, 7, + `TestDefaultLiveVerifyPid`, 2),
mirroring the scratch-daemon track's test class:

- unmocked real-git resolution; mocked common-dir resolution;
  worktree DF dir passes `validate_stack`; live tree refused by
  `validate_stack`; symlink to the live tree refused; no-git
  fallback to the own checkout's tree; non-`.git` common dir
  rejected; unmocked end-to-end from this worktree (worktree DF
  verifies as `ok` through `verify_pid` with a fake /proc, live
  tree DF refused) — the last two `skipUnless` from a linked
  worktree.
- Against the **unfixed** code (only `scripts/teardown_scratch.py`
  stashed, tests kept): 7 failed, 2 skipped (the skip guard is
  itself the old behaviour: on unfixed code the live dir equals
  the worktree dir, so those two are meaningless). With the fix:
  **9 passed**.

Full offline suite (exact AGENTS.md invocation):
**7506 passed, 2 skipped, 13 deselected, 1694 subtests passed**
in 313.70 s. `ruff check scripts/teardown_scratch.py
tests/test_teardown_scratch.py`: **all checks passed**. (`ruff
format --check` fails on these files both before and after this
change — the repo's CI runs `ruff check` only, and the files were
already not format-clean pre-change; the new code follows the
files' existing hand style.)

## 5. Scratch stack

None started. No DF, daemon, or Xvfb was launched; the only
artefacts were /tmp stack files (removed) and the empty stub dir
`<worktree>/third_party/df_47_05` (gitignored). Nothing to tear
down; no teardown check applies. The live S2 daemon/fort and the
year-run-336 stack were never touched (Mikey's machine is asleep).
