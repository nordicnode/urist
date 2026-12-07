# SELF-REVIEW — teardown-default-live-worktree

Pre-push self-review gate (AGENTS.md standing rule). Read the full
diff as a critic, not as the author, before committing.

## Scope

`scripts/teardown_scratch.py` (+70/−3): new `_git_common_dir()` +
`default_live()` now resolves via the git common dir.
`tests/test_teardown_scratch.py` (+157): 9 new tests. Nothing else
touched — this is the one resolver, not a teardown rework.

## Checks

- **Untrusted input.** `_git_common_dir` takes only `repo_root()`
  (derived from `__file__`, trusted). The git argv is a fixed list,
  no shell. git's stdout is validated before use: non-zero exit /
  empty output / unresolvable path / a common dir not named `.git`
  all return None. `subprocess.TimeoutExpired` is a
  `SubprocessError` and `FileNotFoundError` is an `OSError` — both
  caught, so a missing/slow git fails closed, never raises into a
  CLI run. No new input surface anywhere else.
- **Error paths.** The only new fallible step is the git call, and
  every failure mode lands on the same fallback: this checkout's
  own tree, i.e. exactly the old behaviour, which still refuses
  the script's own tree. The fallback only loses the worktree
  distinction, never the protection. `record`/`check`/`teardown`
  keep their existing exit codes (2 bad input, 3 refused).
- **Duplicated helper.** `_git_common_dir` is a deliberate
  duplicate of `scratch_daemon.py`'s (verified line-for-line the
  same logic as `ae6f762`), not shared: both scripts are
  stdlib-only, import-independent CLIs, and sharing would couple
  them through an importlib path trick. The docstring says so and
  says to keep the two in sync. No `subprocess` import was needed
  — it was already imported for `listening_ports_by_pid`.
- **No duplicated blocks, no stale comments.** The old
  `default_live` docstring was replaced, not left beside the new
  behaviour. Considered and declined: rewording the module
  docstring's "the live DF (cwd `third_party/df_47_05`)" bullet —
  it is still true (that is the live DF's cwd relative to the main
  checkout) and the brief says keep the rest untouched.
- **No other callers.** `default_live()` is used only by
  `_cmd_record`, `_cmd_check`, `_cmd_teardown`, and the tests.
  `verify_pid` / `validate_stack` take `live` as a parameter and
  are unchanged; the per-PID live checks (cwd, ports, display,
  state dir) now compare against the correctly resolved tree.
- **Tests pin the behaviour, not the implementation.** 7 of the 9
  new tests fail against the unfixed code (verified by stashing
  only the script change); the other 2 correctly skip there — the
  skip guard is itself the old behaviour. The mocked tests use a
  fake main checkout, so they pin the resolution on any machine;
  the two unmocked worktree tests pin the real end-to-end path
  from a linked worktree and skip on the main checkout.
- **Performance.** One `git rev-parse` subprocess per CLI run
  (inside `default_live()`), same as the scratch-daemon fix.
  Negligible against a teardown/check run.
- **Fixture values grounded in live values.** The unmocked tests
  use the real git answer for this checkout; the mocked tests use
  synthetic temp dirs (not game values — no game values are
  involved in a path resolver).

## Verification

- Live, both directions, unfixed → fixed (PROOF.md §3):
  worktree DF dir refused pre-fix / recorded post-fix; real live
  tree recorded pre-fix / refused post-fix; `check` accepts the
  worktree stack (rc=0) and refuses a hand-written live-tree stack
  (rc=2); fallback with no git on PATH and with a non-repo dir
  returns None and the old behaviour.
- `tests/test_teardown_scratch.py`: 50 passed, 27 subtests passed.
- Full offline suite (exact AGENTS.md invocation): 7506 passed,
  2 skipped, 13 deselected, 1694 subtests passed.
- `ruff check scripts/teardown_scratch.py
  tests/test_teardown_scratch.py`: all checks passed.

## Findings

None. No issues found; nothing changed as a result of this review.
