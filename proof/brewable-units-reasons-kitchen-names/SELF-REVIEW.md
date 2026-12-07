# SELF-REVIEW — brewable-units-reasons-kitchen-names

Pre-push self-review gate (AGENTS.md standing rule): the full diff
re-read as a critic, not as the author, before pushing
`track/brewable-units-reasons-kitchen-names`. Reviewed 2026-12-07.

## What the diff does

- `materials.py`: new public `brewable_plant_units(stocks)` —
  per-species split of `brewable_plants`.
- `planner.py`: `_brewable_plant_units` delegates to it (duplicate
  killed); new `_brew_stock_txt` / `_brew_short_why` helpers used
  at 4 reason sites (rule-2 brew, brew-short critical, warn
  brew-short, death-branch brew-short); trend context gains
  `brewable_stacks` + `brews_affordable`.
- `survival.py`: `_as_context` gains opt-int `brewable_stacks` /
  `brews_affordable`; trend-critical brew reason stacks-led when
  known.
- `assembler.py`: `_kitchen` annotates each listed name with
  in-stock units, bare names when stocks are unknown.
- Tests: `test_materials.py` (per-species + malformed),
  `test_kitchen.py` (annotation, 0-stock stale name, no-stocks
  degradation; `test_forbidden_brewables_listed` updated),
  `test_planner.py` (rule-2 brew + 3 brew-short reasons, incl.
  old-collect fallbacks), `test_lp13_survival.py` (trend reason
  stacks-led + old-context fallback).

## Checks

- Untrusted-input validation: `brewable_plant_units` guards
  non-dict stocks, non-dict entries, non-int/bool units, and
  malformed material tokens — all skipped, never raised
  (covered by `test_brewable_plant_units_malformed_never_raises`).
  `_as_context`'s new fields go through `_opt_int` (int,
  non-bool, else None) — unknown is never read as zero.
  `_brew_stock_txt` / `_brew_short_why` check the stacks value
  is an int non-bool before using it. `_kitchen` requires
  `by_material` to be a list before annotating.
- Error paths: every new function degrades, never raises, on
  malformed input — matching the fail-open conventions of the
  code around it. The planner's `_brewable_plant_units`
  delegation returns `{}` for a non-dict summary where the old
  code would have raised on `.get` — strictly safer.
- No duplication: the per-species rule now lives in exactly one
  place (`materials.brewable_plant_units`); the planner's copy
  is gone. The two reason helpers are shared across all four
  reason sites; the trend reason builds its stock phrase once.
- No stale comments or docs: every new docstring/comment names
  the live evidence date (2026-12-07) and the mechanism.
- Every new public endpoint has an offline test: the only new
  public function is `materials.brewable_plant_units` (two
  tests). The reason helpers are private and are pinned through
  `decide()` / `trend_survival_actions()` reason assertions.
- Behavior scope: reason text + one display section only. No
  decision, count, cap, or action changes. K1/K4, the warn brew
  reason, rule-1d / zero-plants / no-gather-box reasons, the
  postcondition units text, and the trend brew's flat count=5
  are deliberately untouched.

## Findings

1. FOUND (fixed before push): three comments/docstrings
   attributed the live evidence to "live S2" — the 12u/3-stack,
   5u/1-stack, and forbidden-12u observations were all made on
   the scratch fort, not S2 (S2's journal is unreachable, which
   is the whole reason the "8" is unprovable). Fixed to "live
   scratch fort" in `materials.py`, `planner.py`
   (`_brew_stock_txt`), and `survival.py`. PROOF.md §5 had no
   such misattribution; §3's duplicated verification sentence
   (introduced by an edit slip) was also removed.
2. No other issues. No unvalidated input paths, no duplicated
   blocks, no stale comments, no missing tests.

## Verification at gate time

- Full offline suite (exact AGENTS.md invocation): 7527 passed,
  1 skipped, 13 deselected, 1694 subtests passed (6:53).
  Re-run after the comment-only fixes above (targeted files +
  ruff; the post-fix changes touch comments only).
- `ruff check` clean on touched files and on the whole `src/` +
  `tests/` trees.
- Live re-verification with the fixed code on a fresh scratch
  collect (`state-12-fixed.json`, tick 109579, game paused):
  brew-short and trend reasons read stacks-led with the live
  numbers (see PROOF.md §6).
