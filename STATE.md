# STATE.md — freepi-model-id-flake

Track `track/freepi-model-id-flake`, base `origin/main` @ `6fd35b0`.
Worktree `/home/mikey/urist-worktrees/freepi-model-id-flake` (Mikey's machine).
Scratch only; live daemon (pid 2539207, :8766) and live fort S2 never touched.

## Diagnosis (measured, not assumed)

- Harness sends exactly `deepseek-v4.1-flash-1017`: driver `--model` →
  `FreePiClient.model` → body `{"model": ...}`; no aliasing, no rewrite.
  Endpoint `https://api.freepi.ai/v1/chat/completions`, Bearer JWT,
  temp 0.2, max_tokens 8192. No response header names the served
  model (probe-1 headers dump) — only the body `model` field, or the
  first SSE chunk when streaming.
- Free Pi intermittently serves `deepseek-v4-flash-0731` (with or
  without a `deepseek/` prefix) for that request:
  - prior track, 2026-12-06 09:10–09:52 UTC: 4/8 calls wrong
    (incl. run 3 tick 2 — NOT tick-1-only). Corrected record: run 4
    tick 1 burned 6862 tokens and DID return text (PROOF.md §7's
    "full 8192, no text" is wrong for run 4 and run 3 tick 2).
  - this track's probe-1, 2026-12-06 11:21–11:26 UTC, tiny prompt,
    max_tokens=32: 17/17 completed calls served 0731, 0/17 the
    requested model; 3 more calls failed HTTP 429 concurrent
    (transient ~40 s window). Rate is time-varying.
  - the alias `deepseek-v4.1-flash` (the client's DEFAULT_MODEL,
    documented route name) resolved correctly 5/5 in the same
    window where the dated id went 0/17.
- Mechanism: the wrong model spends ~90% of completion tokens on
  its reasoning trace (`completion_tokens_details.reasoning_tokens`,
  e.g. 32/32 on probe rate call 20 → no text). On a 26k-token
  driver prompt the trace exhausts the 8192 cap → content null →
  `model_failure`; on tiny prompts it usually still returns text —
  so the flake is sometimes a SILENT wrong-model decision, not
  just an empty failure.
- Account state (read-only GET /me): handle nordicnode, tier
  established, lane standard, $0.164/$0.30 left today,
  2181/4000 credits. No account cause. No credential touched.
- Response-id shape is NOT a fingerprint: wrong serves carry
  `gen-…` ids (driver runs) AND `chatcmpl-<uuid>` ids (probe);
  correct serves carry `chatcmpl_<hex>`. Only `model` is
  authoritative.

## Fix (provider-side branch of the brief; requested id unchanged)

The brief keeps the decider on `deepseek-v4.1-flash-1017`, so the
alias finding (5/5 vs 0/17) is reported as a diagnosed option for
the coordinator, NOT flipped in this track.

1. `freepi.py`: `ModelMismatchError` (requested/served/id/tokens);
   served-vs-requested check in `chat_full` (alias map: only the
   verified `deepseek-v4.1-flash` → `deepseek-v4.1-flash-1017`
   expansion; a `vendor/` prefix is stripped for comparison;
   missing `model` field is unverifiable, never a mismatch);
   mismatch raises AFTER the retry loop — no retry, no hammering.
   Streaming `chat_full(..., stream=True)`: first SSE chunk's
   `model` is checked, mismatch aborts the connection at once
   (probe: abort after 1 chunk, 2.47 s, ~0 tokens vs 95–157 s /
   up to 8192 tokens non-streaming). Correct streamed calls
   assemble content + usage (`stream_options.include_usage`) +
   finish_reason identically to the non-streaming shape.
2. `m1_driver.py`: `_model_call` uses streaming; every
   `model_call` record carries `requested_model`; a mismatch
   logs a distinct `model_mismatch` record and re-raises, so
   run() ends the tick via the existing model-failure path
   (scoring + 5-in-a-row cap unchanged).
3. `scoring.py`: `classify_model_failure` gains a
   `model_mismatch` class (keyword `model_mismatch`).
4. `decision_llm.py` (`_chat_once`, Free Pi leg only): served
   model recorded in the `model_call_timing` detail; a mismatch
   raises `ModelCallError("model_mismatch", "model", …)` —
   same fallback outcome as today's `no_content`, distinct
   label. FreeInference leg: served logged only, never failed
   (its served-id shape is unverified; scratch must not use
   the live key).

## Proof plan

- Probe-1 (done): `proof/freepi-model-id-flake/probe-1.jsonl`
  — /me, headers, 20x dated id, 5x alias, streaming full+abort.
- Scratch rig (own ports — 8787/5002/:102 are in use by
  workshop-construction-labors-map): own DF tree copy, Xvfb :103,
  RPC 5003, daemon 8788, state /tmp/fmif-state, pristine
  gen2-region7-00332-0-00337-04-08.
- Driver runs with the fixed code: expect mismatches to fire
  (current rate ~100%), each failing fast (~seconds, ~0 tokens)
  as `model_mismatch`; repeat short runs until a correct serve
  lands to prove the streamed correct path end-to-end.

## Driver runs (done, 2026-12-06 11:45–12:09 UTC)

- Run 1 (`run-1.jsonl`): 4/5 mismatched, 1x HTTP 429; every
  mismatch failed fast (2.3–4.1 s, 0 tokens) as `model_mismatch`;
  run ended tick 5 ("model failed 5 ticks in a row", exit 2),
  game verified PAUSED. No diary call (day not complete).
- Run 2 (`run-2.jsonl`): 5/5 mismatched (2.8–10.0 s, 0 tokens);
  same clean end at tick 5, exit 2.
- Run 3 alias (`run-3-alias.jsonl`, `--model
  deepseek-v4.1-flash`, the driver's own default): 2/2 correct
  streamed calls (ptok 26456/26962, ctok 2686/2843, lat
  27.6/26.1 s), `model_turn` with real reasoning + actions;
  stopped by hand mid-tick-3, game paused: True.
- Dated-id tally this window: 0/26 correct (probe-1 17 + runs
  1–2 9); alias 7/7 correct. Full tables in PROOF.md.

## Gates (DONE)

- [x] Offline suite, exact AGENTS.md invocation: **7016 passed,
  2 skipped, 13 deselected, 1519 subtests passed in 236.23 s**
  (second run; first run: 14 failed, all three `chat_full`
  fakes rejecting the new `stream` kwarg — fixed with
  `**kwargs`, targeted re-run 245 passed). Log
  `/tmp/fmif-suite2.log` on Mikey's machine.
- [x] ruff clean (`ruff check` on all 11 touched files: all
  checks passed).
- [x] Pre-push self-review in SELF-REVIEW.md.
- [x] PROOF.md with per-call tables (prior track corrected,
  probe-1, runs 1–3, before/after log lines, rates).
- [ ] Push branch; no merge, no deploy
