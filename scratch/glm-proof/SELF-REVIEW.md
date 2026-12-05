# SELF-REVIEW — glm-tier1-tier2-scratch-proof (pre-push)

Branch: `track/glm-tier1-tier2-scratch-proof`, base `36587d2`
(GLM Tier 1/2 branch `track/glm-tier1-tier2-rebased`). Reviewer: the
track agent, 2026-12-05. This branch is PROOF ONLY: scratch scripts,
proof outputs, and notes. No production code was changed.

## What is in this commit

- `scratch/glm-proof/*.py` (10 scripts): loader, dig proof (GLM +
  base runs), T1-watch, vanish test, cavern diag/probe, T3 targeted
  test, diary unit test, stop/diary phases, diary day-2 follow-up,
  freshness-stale follow-up.
- `scratch/glm-proof/proof-*/proof.json` (+ `proof.log` where made):
  the machine-readable evidence for every run.
- `scratch/glm-proof/PROOF-SUMMARY.md`: per-item verdicts + evidence.
- `scratch/glm-proof/SELF-REVIEW.md`: this file.

Explicitly NOT in this commit: the scratch DF copy (5.5G), the
pristine save, DF logs, `dfhack.log`, `xvfb-96.log`, `cp.log`, any
state dir, any production file. `scratch/` is gitignored, so these
files were added with `git add -f` on explicit paths only — the
staged set was verified with `git status` / `git diff --cached
--stat` before committing (no `git add -A`, no force-push).

## What was verified live (scratch fort only)

Fort: `region5-00243-12-18` (Udibendok), pristine restore before
each dig run; scratch DF on RPC 5020, Xvfb :93 (moved off :96 after
the :96 X server died mid-run and a DF aborted with a core dump —
one-off, see PROOF-SUMMARY), daemon HTTP 8776, decider `rule`,
diary off except the diary legs. Live daemon / live fort S2 never
touched. See PROOF-SUMMARY.md for the per-item verdicts and the
GLM-vs-base A/B table.

## Checks run

- Offline suite (exact AGENTS.md invocation, main checkout `.venv`,
  from the worktree dir): **6648 passed, 2 skipped, 13 deselected,
  1481 subtests passed in 215.68s**.
- `ruff check .`: **All checks passed** (ruff 0.17.6).
- No production code changed, so no new tests were needed for the
  proof itself; the proof scripts are the test artefacts.

## Known gaps / honest limits (also in PROOF-SUMMARY.md)

- Item 4 cancel attribution: NOT PROVEN live — no job was ever
  cancelled in any scratch run (0 journal/bus cancel rows), so the
  per-job attribution code ran only in the offline tests.
- Item 3 live leg: the diary write ran live twice (FreeInference
  deepseek-v4-flash) but both entries failed the diary's own
  wound-count validation (AI claims 2 wounds, feed says 7–8) and
  landed as GAP markers, not narrative entries. The 120s bound,
  the lock, and the except path are proved (unit + live); a
  successful narrative entry was not observed live.
- GET `/v1/snapshot` failed client-side on 2 of 4 attempts (no
  server-side error logged); world.db rows never moved (read-only
  proved). Responsiveness flake, needs a look — not a GLM
  regression (the endpoint predates GLM except for `diff_only`).
- The horizontal-dig designation on the surface stone outcrop
  (3,95,50) vanishes within ~15s of unpausing with no job, no
  cancel, tile unchanged — reproduced 5 times, identically on
  base. Game-side, not GLM-caused. Down-stairs execute fine.

## Self-review verdict

The commit contains only proof artefacts; the staged set was
checked file by file; suite green; ruff clean; no production code
touched; no live daemon/fort touched; teardown done (scratch DF
killed by PID with cwd confirmation, base worktree removed, ports
verified free). Safe to push.
