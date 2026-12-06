# STATE.md — freepi-fallback-alias

Track `track/freepi-fallback-alias`, base `origin/main` @ `dfc468d`.
Worktree `/home/mikey/urist-worktrees/freepi-fallback-alias` (Mikey's machine).
Scratch only; live daemon (:8766) and live fort S2 never touched.

## Baseline (freepi-model-id-flake, merged 2026-12-06 as dfc468d)

- Dated id `deepseek-v4.1-flash-1017`: 0/26 correct in the 11:21–12:00 UTC
  window (4/8 in the 09:10–09:52 window — the rate fluctuates, the route
  is unreliable). The mismatch check now guards every Free Pi call: a
  wrong serve fails fast as a distinct `model_mismatch`, never a silent
  wrong-model decision.
- Alias `deepseek-v4.1-flash`: 7/7 correct in the same window (probe-1
  5/5 on a tiny prompt + driver run 3 2/2 on ~26k prompts).
- Coordinator decision (2026-12-06): flip the Free Pi routes to the alias;
  the check makes the flip safe.

## What this track does

- Flip the Free Pi fallback leg in `src/dfagent_harness/decision_llm.py`
  (`FREEPI_PROVIDER`): model `deepseek-v4.1-flash-1017` →
  `deepseek-v4.1-flash`, decider label `llm:deepseek-v4.1-flash-1017` →
  `llm:deepseek-v4.1-flash`, plus the comment recording the flip.
- M1 driver default: ALREADY the alias at dfc468d (`DEFAULT_MODEL =
  "deepseek-v4.1-flash"`, `--model` default) — no code change in
  `scripts/m1_driver.py`; pinned by a new test instead. (The brief
  assumed the default was the dated id; it was not — verified by grep
  at dfc468d and by the flake track's run 3, which used the driver's
  own default.)
- Nothing else changes its requested id. FreeInference primary leg
  untouched; decider choice untouched; no credential touched. The dated
  id stays the documented resolved form in `freepi.FREEPI_RESOLVED_IDS`
  and in the flake comments. `decisions.py` docstring left alone: old
  journal rows still carry the dated label, so the enumeration is not
  wrong.

## Status

- [x] Worktree created from origin/main dfc468d.
- [x] Code flip in decision_llm.py (FREEPI_PROVIDER to the alias).
- [x] Tests updated/added (fallback-leg alias, driver-default alias).
- [x] Offline suite green (exact AGENTS.md invocation): 7029 passed,
      2 skipped, 13 deselected, 1521 subtests passed in 229.22 s.
      Ruff clean on all 8 touched/new Python files.
- [x] Live proof: leg probe via `_chat_once` 5/5 (alias -> 1017,
      ~12:32 UTC); driver run on scratch with the driver's own
      default (no --model) 3/3, 12:37-12:49 UTC, 0 model_mismatch,
      game verified PAUSED at exit. Alias this window 8/8.
- [x] PROOF.md, SELF-REVIEW.md written. Decision: SHIPPABLE.
- [ ] Push branch. No merge, no deploy (coordinator merges).
