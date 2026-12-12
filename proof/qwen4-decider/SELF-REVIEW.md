# Self-review — qwen4-decider (critic pass, pre-push gate)

Read the full diff as a critic, not the author. Findings and
dispositions:

1. **Double-call on quota 429 (the trap in a naive swap).** Both
   legs are now FreeInference, so `_chat_once` classifies every
   non-concurrent 429 as `rate_limited`. A literal
   FREEPI_PROVIDER→QWEN4_PROVIDER rename would have made every
   post-suspension tick call qwen4, 429, then call qwen4 again
   as its own fallback. Fixed by design, not by rename: primary
   429 suspends the primary and tries qwen4 once; a 429 from
   both legs (same attempt, or qwen4 as the next tick's starting
   leg) sets the quota suspension — later ticks journal
   `http_429` with `count=False` (the breaker-open pattern: one
   model_failure per rule tick, no counter touched, no call
   burned) until the 00:05 UTC re-probe. Pinned by
   `test_both_legs_429_suspends_model_calls_until_0005` and
   `test_qwen4_leg_429_next_tick_suspends_quota`.
2. **Identity check `provider is QWEN4_PROVIDER`.** Safe only
   because `_primary_provider()` and the fallback assignment
   both hand out the module singleton; no other construction
   site feeds `decide()`. Acceptable, but a future refactor
   constructing equal `_Provider` values would silently break
   the quota path — the model-id equality would be the robust
   check. Left as identity (matches the singleton design);
   flagged here.
3. **Cache-write cost could overstate, never understate.**
   No verified usage field carries a cache-write count (recorded
   usage has `cached_tokens` only; inventing a field name would
   violate the fixture-matches-reality rule), so `cost_usd`
   assumes every uncached prompt token was written when no
   verified count is passed. If the write charge replaces
   rather than adds to the prompt charge, prompt+write is still
   an upper bound. Side effect, intended: glm-5.3-flash costs
   (write $0.30, previously unmodelled) rise to the honest
   upper bound; its test expectation was updated with the
   reason in the comment. `total_cost_usd` exact=False now also
   covers missing write counts, and evaluation's gap text says
   so. Malformed write counts (bool/float/str/negative) fall
   back to the upper bound — table-tested. One residual: the
   M1 driver's accrued `_fi_cost_usd` print does not label
   itself an upper bound (pre-existing for missing
   cached_tokens; now also for write counts). Not fixed here —
   driver print wording is outside this track; noted for the
   coordinator.
4. **Wrong-model-serve guard removed from `_chat_once`.** It
   was Free Pi-only by design (FreeInference served-id shape
   unverified); with Free Pi out of the chain the branch was
   dead. `freepi.served_model_acceptable` and the FreePiClient
   streaming guard stay for M1/eval. Tests reworked to pin
   "neither FI leg fails on mismatch" instead of deleting the
   coverage.
5. **Journal/timing shape.** Fallback rows now read
   provider=`freeinference`, model=`qwen4-35b-a3b`,
   decider=`llm:qwen4-35b-a3b`; timing events distinguish legs
   by model + leg, not provider name. Anything keying fallback
   detection off provider=`freepi` will simply never see it
   again — correct, that leg is gone. Historical rows unchanged.
6. **Untrusted input.** No new parser. `cost_usd`/
   `total_cost_usd` keep strict token typing; a non-str model
   in a record returns None before any dict lookup on it.
7. **Stale docs left deliberately.** AGENTS.md "The M1 model"
   and docs/EVALUATION.md still describe the Free Pi route —
   that is still true for the M1/eval defaults (see PROOF.md
   remaining-references list), so they are not stale for those
   paths; the live-chain sentence in README.md was stale and
   is fixed. HANDOVER.md untouched per instructions; the
   shared-quota caveat is in the QWEN4_PROVIDER comment for
   the coordinator to lift.
8. **Diary model unchanged.** daemon.py diary writer stays
   `FreeInferenceClient("deepseek-v4-flash")` (Mikey's explicit
   2026-12-03 choice). No evidence in this track to move it to
   qwen4; reported, not changed. Note it draws on the same
   $2/day quota as both decider legs.

No new public endpoint; no duplicated blocks introduced; error
paths end the tick (rule fallback) exactly as before, with the
quota suspension as the one new terminal state, journaled.
