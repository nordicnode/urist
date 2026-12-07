# SELF-REVIEW — scratch-daemon-worktree-df-dir

Pre-push self-review gate (AGENTS.md standing rule), done
2026-12-07 by the track agent re-reading the full diff as a
critic. Diff: 2 files, +204/−1 (at review time; one
except-clause widening followed, see Findings).

## What the change does

`scripts/scratch_daemon.py`: `main_df_dir()` resolves the
live DF tree from the git common dir instead of from the
script's own checkout; new `_git_common_dir()` helper;
`validate_setup` docstring only. `tests/
test_scratch_daemon.py`: 8 new tests in
`TestLiveDfDirResolution`.

## Checks

- **Untrusted input.** No new untrusted-input surface.
  `_git_common_dir` parses `git rev-parse` stdout — local
  tool output, not model/HTTP/Lua input. It is still
  constrained: non-zero exit / empty output → None; the
  path must resolve to a dir named `.git`; construction and
  `resolve()` are wrapped (`OSError`, `RuntimeError`,
  `ValueError` — the last added in review for a NUL byte in
  git output, which would otherwise raise out of `Path()`).
  `subprocess.run` uses an argv list (no shell), 30 s
  timeout; `TimeoutExpired` is a `SubprocessError` and
  `FileNotFoundError` an `OSError`, both caught. All failure
  modes return None → the old-behaviour fallback, never a
  crash out of a guard. No HTTP body / Lua JSON consumer
  touched.
- **Error paths end the right thing.** `validate_setup`
  logic is untouched; every `_git_common_dir` failure ends
  in the fail-closed fallback (own checkout's tree refused),
  never in a permissive pass. `init` still validates before
  writing config (verified live: the live-state-dir refusal
  in §3 of PROOF.md wrote nothing).
- **No duplicated blocks.** The git-invocation pattern
  (argv, `capture_output`, 30 s timeout, fail-None) is the
  existing `evaluation.py` precedent, referenced in the
  docstring rather than duplicated as a shared helper —
  acceptable: one call site, and a shared helper would drag
  `scripts/` into importing from `src/` for one line.
- **No stale comments or docs.** The `main_df_dir` and
  `validate_setup` docstrings were updated to the new
  resolution; the module docstring never described the
  guard's mechanics, so nothing there went stale.
  `docs/DAEMON.md` describes `init` behaviour, not the
  guard's internals — no doc change needed. One known
  stale-adjacent item, deliberately NOT fixed here:
  `scripts/teardown_scratch.py::default_live()` resolves
  the live DF dir the old way and has the same worktree
  flaw; recorded in PROOF.md §2 as needing its own brief.
- **New public behaviour has an offline test.** No new
  endpoint. The corrected behaviour is pinned by 8 offline
  tests (mocked fake-main in both directions, symlink,
  fallback, non-`.git` rejection, plus an unmocked
  worktree-only test that skips outside a linked worktree).
- **Fixture values grounded in live values.** No game-value
  fixture: the tests use tmp-dir paths and the real
  `git rev-parse` answer for this checkout. No `region5`
  content is asserted — only its presence as a directory,
  which is exactly what the guard checks.
- **Scope.** No keystrokes, no dialog changes, no daemon/
  DF/Xvfb started, no live deploy, no deletions, no
  spending. Only the two files above plus the two proof
  files. `git status` shows exactly those 4 files
  (proof files untracked under `proof/`).

## Findings

1. (Fixed during review.) `Path.resolve()` was wrapped for
   `OSError`/`RuntimeError` only; a NUL byte in git output
   would raise `ValueError` out of `Path()`. Widened the
   guard to catch `ValueError` too, and wrapped the whole
   parse block, not just `resolve()`. Re-ran
   `tests/test_scratch_daemon.py`: 36 passed.
2. (Noted, not changed.) `ruff format --check` flags both
   touched files — but it flags the identical files at
   HEAD, and CI enforces `ruff check` only (`lint.yml`).
   Reformatting would add a ~600-line unrelated diff.
   `ruff check` is clean on both files.

## Verdict

**Pass — no blocking issues.** Ready to commit. The full
offline suite result is recorded in PROOF.md §4.
