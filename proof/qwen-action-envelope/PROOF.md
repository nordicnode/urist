# qwen-action-envelope — proof

Base: main 1165861. Branch: track/qwen-action-envelope.
No scratch stack was started (task instruction: VM only, do not
start DF/daemon/scratch), so there is no teardown to verify and
no live-game proof in this track. The failure was in the
model-reply parse/validate path, not game mechanics; the live
confirmation owed is the next qwen4-35b-a3b primary tick after
merge no longer journaling `all_actions_invalid` for nested
envelope keys.

## Live evidence (2026-12-11, from the task brief)

First qwen4-35b-a3b primary decider tick: model call ok (11.5s),
journal `model_failure all_actions_invalid`:
`labor_toggle: unknown parameter(s): domain, goal_key, priority`.
Qwen put decision metadata inside the action kwargs instead of
the decision envelope (beside `kwargs`); deepseek did not. The
rule engine covered the tick.

Reproduced offline before the fix: `parse_model_reply` on that
exact shape returned the three keys still inside `kwargs`.

## Root cause

The live prompt said the model MAY include priority/domain/
goal_key "on each action" without saying beside-vs-inside
`kwargs`. The parser only carried envelope keys found beside
`kwargs`; nested copies reached `_validate`'s
unknown-parameter check and rejected the whole action.

## Fix (src/dfagent_harness/decision_llm.py)

- `ENVELOPE_KEYS = ("priority", "domain", "goal_key")` and
  `_promote_envelope_keys(entry)`: an envelope key found in
  kwargs is removed from kwargs (never passed to action
  validation) and promoted to the envelope when the envelope
  lacks it. **Both places: the envelope value wins**, the
  kwargs copy is discarded. Promoted values ride raw —
  `_validate` derives + journals wrong-typed values.
- Applied in `parse_model_reply` and again (idempotently) at
  the top of `ModelDecider._validate`, so external/HAL inbox
  actions that bypass parsing get the same tolerance.
- Exception: a key that is a genuine parameter of the named
  action stays in kwargs. Censused all 31 ACTIONS signatures:
  only `pull_lever` has one (`priority`, bool — pull at high
  priority); no action takes `domain`/`goal_key`, none has
  `**kwargs`. Stripping pull_lever's priority would silently
  change the pull.
- Present-but-invalid `goal_key` now journals a
  `model_validation` note like priority/domain already did
  (absent stays silent — derivation is the designed path).
- Prompt: LIVE_PLAY_ADDENDUM now says BESIDE "kwargs", never
  inside it, with the exact object shape, and that kwargs
  holds only the catalog parameters. Catalog checked: its
  `how_to_call`/params never show envelope keys near action
  params (only pull_lever's legitimate `priority`), so no
  catalog change.

## Tests (tests/test_decision_llm.py, +9 new)

Parse: nested keys promoted (exact live labor_toggle shape);
envelope wins over kwargs copy; partial envelope promotes only
the missing keys; wrong-typed promoted values ride raw;
pull_lever's legitimate `priority` stays in kwargs while its
domain/goal_key promote.
Validator: nested shape validates to a Decision with promoted
metadata and clean kwargs, no rejection/fallback; wrong-typed
promoted priority/domain/goal_key derived with 3
model_validation notes, action kept; unknown param
(`frobnicate`) beside envelope keys still rejects, naming only
it; `_validate` promotes without parse (external path).
Prompt: beside/never-inside wording pinned in the existing
live-prompt test.

Results (main repo .venv python, worktree tree):
- Focused selection: 28 passed.
- tests/test_decision_llm.py: 124 passed, 13 subtests.
- Neighbours tests/test_hal_decider.py +
  tests/test_m1_driver_helpers.py: 146 passed, 24 subtests.
- Ruff on both touched files: clean.

Full offline suite not run (focused + neighbours per task);
coordinator merge gate should run it.
