# rr4-7-catalog-budget — RR4-7 proof

Track: catalog cap growth guard. Cap raised repeatedly
(51,400 -> 52,800 -> 55,200 -> 57,100) with no budget guard
tying catalog size to snapshot token cost. Branch
`track/rr4-7-catalog-budget` off origin/main `72e0865`.
VM only; live fort untouched. Scratch stack :188 / DF RPC
5088 / recorded HTTP 8818 (no daemon; proof drives
collect/assemble/decider-prompt directly), own DF copy
under `scratch/rr4-7-catalog-budget/df` in the main
checkout, save `brew-warn-base`. Stack file:
`~/workspace/df-agent-harness/scratch/rr4-7-catalog-budget/stack.json`.
Log:
`~/workspace/df-agent-harness/scratch/rr4-7-catalog-budget/live-proof.log`.

## Measurement (before)

Accountant tokens = assembler.TokenAccountant (~3
chars/token, the conservative count the snapshot ladder
enforces: TARGET 30,000 / WARNING 60,000 / COMPACTION
100,000 / NEVER 140,000). Wire = spatial.estimate_tokens
(~4 chars/token).

| Part | Chars | Accountant | Wire |
|---|---|---|---|
| Live catalog (tasks, no query routes) | 56,152 | 18,717 | 14,038 |
| Full catalog | 56,975 | 18,991 | 14,243 |
| Live system prompt | 4,905 | 1,635 | 1,226 |
| Snapshot at TARGET | 90,000 | 30,000 | 22,500 |
| System + live catalog + target snapshot | — | 50,352 | — |

The static catalog alone was 62% of the snapshot target,
repeated every tick, and nothing tied a cap raise to that
cost: the completeness tests pinned only "under the cap,
nothing omitted", so each raise re-measured and moved on.

Catalog composition (live): actions 50,566 chars of
56,152; params 23,914, constraints 18,762, about 3,678,
example 2,754; tasks 4,877. Every one of the 57 actions
carried a `timeout` param (plus 11 `build_timeout` /
3 `job_timeout`): harness wait bounds, never a model
lever, ~3,700 chars. `required:false` x152 and
`default:null` x35 restated absences; 62 non-ASCII chars
escaped as `\uXXXX` (+310 chars).

## Fix

- `decision_llm.CATALOG_BUDGET_TOKENS = TARGET_TOKENS * 3
  // 5` (18,000): the static catalog may cost at most 60%
  of the snapshot target, so the state being decided on
  stays the majority of the prompt. The test pins
  `TokenAccountant.count("x" * CATALOG_MAX_CHARS) <=
  CATALOG_BUDGET_TOKENS`, so raising the cap past the
  budget fails generally, before the catalog even grows
  into the raise.
- `PROMPT_BUDGET_TOKENS = WARNING_TOKENS` (60,000):
  system + catalog + snapshot accountant tokens.
- `prompt_budget_report(catalog, snapshot, system=None)`:
  per-part chars/accountant/wire, totals, budgets, catalog
  share of snapshot target, within-flags. Non-string input
  raises TypeError (malformed-input table pinned).
- Runtime guard, loud like `catalog_incomplete`:
  `ModelDecider.decide` refuses `catalog_over_budget`
  before any provider call; `GET /v1/decider/prompt`
  refuses 503 `CATALOG_OVER_BUDGET` and carries
  `prompt_budget` on every served prompt.
- Safe trims, compact rendering only (full `/v1/catalog`
  stays truthful, pinned by test): drop `timeout` /
  `*_timeout` params, `required:false`, `default:null`;
  `ensure_ascii=False`; note names the convention
  ("Params without 'required' are optional; harness
  wait-bound params (timeout) are not listed.").
  Required params and real defaults survive (pinned).
- Result: full 56,975 -> 50,427 chars, live 56,152 ->
  49,609 (16,536 accountant / 12,402 wire, 55.1% of
  target), nothing omitted either scope; cap lowered
  57,100 -> 51,000. System + catalog + target-size
  snapshot = 48,171 accountant, under the 60,000 budget
  with the snapshot at its full target.

## Live scratch proof

DF v0.47.05 / DFHack 0.47.05-r8 probe OK; brew-warn-base
loaded, Zokunthob tick 373492, 17 citizens, paused.
Real `collect` + `assemble`: snapshot 9,375 chars /
3,125 accountant tokens, cuts []. Decider prompt built
from that snapshot text:

- system 4,905 chars / 1,635 accountant / 1,226 wire
- catalog 49,609 / 16,536 / 12,402 (share 0.5512)
- snapshot 9,375 / 3,125 / 2,343
- total 21,296 accountant / 15,971 wire;
  within_catalog_budget and within_prompt_budget true
- full catalog 50,427, omitted [] both scopes
- over-budget leg: same live snapshot with the catalog
  padded +20,000 chars refused `catalog_over_budget`
  before the (exploding) transport was reached

Snapshot renders within budget, live. PROOF-OK in log.

## Suite / ruff / self-review

Offline suite (exact AGENTS invocation): 9,308 passed,
2 skipped, 13 deselected, 1,973 subtests. Ruff clean
(changed files and whole src/tests/scripts). New tests:
TestCatalogBudgetGuard (7: both scopes within budget,
cap-itself-fits general guard, prompt at snapshot target,
safe trims compact-only + full catalog truthful,
malformed-input table, over-budget catalog and snapshot
refuse before transport) + prompt-route budget fields.
Pre-push self-review done: report input strictly typed;
decide guard sits after catalog_incomplete, before prompt
build/provider; route parity 503 + additive field only;
compact trims guarded against non-dict params; docstring
mutation note updated; no stale cap prose (51,000 pins
updated with history kept). One noted judgement: the 60%
share is a stated policy bound derived from TARGET, not a
measured provider limit — changing it means changing the
guard with its reason, never moving the cap alone.

## Teardown

Recorded stack torn down and verified: DF pid 4118
SIGKILLed, Xvfb pid 4099 SIGTERM exited, teardown rc=0,
check rc=0, ports 5088/8818 free, display :188 gone.
No daemon was started (recorded HTTP 8818 unused).

## Honest limits

- Accountant/wire counts are the harness's own estimators
  (~3 / ~4 chars per token), not a provider tokenizer;
  the guard is exact in accountant terms, approximate in
  billed tokens.
- The live snapshot leg is one fort at one tick (3,125
  accountant tokens, well under target); the at-target
  leg is pinned offline with exact-size text, and the
  runtime guard covers any fort whose snapshot grows.
- Trimming teaching prose (constraints 18,762 chars) was
  deliberately not done: it is the content the model
  needs, and the structural trims already bought the
  budget headroom.
