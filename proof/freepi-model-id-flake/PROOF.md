# PROOF — freepi-model-id-flake

Free Pi serves the wrong model when the harness asks for
`deepseek-v4.1-flash-1017`: it returns `deepseek-v4-flash-0731`
instead. The harness now detects the mismatch on the first
streaming chunk, aborts the call at once, and fails the tick fast
with a distinct `model_mismatch` error instead of burning the
full 8192 completion tokens over ~100–157 s and failing as a
generic `model_failure`.

Times are UTC (PT = UTC − 8). All live calls below are against
the real Free Pi endpoint, `https://api.freepi.ai/v1/chat/completions` — with the
harness's own JWT. No credential was rotated or revoked; the
live FreeInference key was never touched (scratch LLM work used
Free Pi only).

## 1. Diagnosis — nothing harness-side selects the wrong model

The request path was traced end to end: driver `--model` →
`FreePiClient.model` → body `{"model": "deepseek-v4.1-flash-1017"}`.
No aliasing, no rewrite, no header names the served model (only
the body `model` field, or the first SSE chunk when streaming).
The wrong serve is provider-side: Free Pi returns a body whose
`model` is `deepseek-v4-flash-0731` (sometimes vendor-prefixed
`deepseek/deepseek-v4-flash-0731`) for a request that asked for
`deepseek-v4.1-flash-1017`.

Mechanism (measured): the wrong model spends ~90% of its
completion tokens on its reasoning trace
(`completion_tokens_details.reasoning_tokens`, e.g. 18/20,
19/21, 32/32 — the last with no text at all). On a ~26k-token
driver prompt the trace exhausts the 8192 cap → content null →
`model_failure`. On tiny prompts it usually still returns text,
so the flake is sometimes a **silent** wrong-model decision,
not just an empty failure.

Fingerprints that do NOT work: response ids come in both
`gen-<digits>-<alnum>` and `chatcmpl-<uuid>` shapes on wrong
serves, and `chatcmpl_<hex>` on correct ones — id shape is not
reliable; only `model` is authoritative. Wrong serves also show
`cached_tokens` always 0 and latency 95–157 s vs 48–76 s
correct (non-streaming).

Account state (read-only GET /me, 2026-12-06): handle
`nordicnode`, tier established, lane standard, remaining
$0.163564/$0.30 today, 2181/4000 credits. No account cause.

## 2. Prior track, re-analysed (corrected record)

`proof/m1-driver-action-timeout/*.jsonl`, 2026-12-06 09:10–09:52 UTC.
**4 of 8 calls wrong.** This corrects that track's PROOF.md §7:
run 4 tick 1 burned 6862 tokens (not 8192) and DID return text;
run 3 tick 2 burned 7732 and returned text. Only run 2 tick 1
and run 3 tick 1 (both exactly 8192) returned no text.

| run | tick | requested | served | ptok | ctok | cached | text? | latency |
|-----|------|-----------|--------|------|------|--------|-------|---------|
| 1 | 1 | 1017 | 1017 | 26466 | 1282 | 2816 | yes | 48.3 s |
| 1 | 2 | 1017 | 1017 | 26661 | 5389 | 0 | yes | 76.0 s |
| 1 | 3 | 1017 | 1017 | 27252 | 1761 | 2816 | yes | 49.8 s |
| 2 | 1 | 1017 | 0731 | 26517 | 8192 | 0 | **no** | 156.6 s |
| 2 | 2 | 1017 | 1017 | 26369 | 1400 | 12800 | yes | 47.6 s |
| 3 | 1 | 1017 | 0731 | 26520 | 8192 | 0 | **no** | 101.0 s |
| 3 | 2 | 1017 | 0731 | 26425 | 7732 | 0 | yes | 99.5 s |
| 4 | 1 | 1017 | 0731 | 26517 | 6862 | 0 | yes | 95.3 s |

## 3. Probe-1 (this track) — 2026-12-06 11:21–11:26 UTC

Script `probe_rate.py`, tiny prompt, `max_tokens=32`,
`proof/freepi-model-id-flake/probe-1.jsonl` (29 records).

| requested | served | n | notes |
|-----------|--------|---|-------|
| `deepseek-v4.1-flash-1017` | `deepseek-v4-flash-0731` | 17 | 17/17 wrong; no vendor prefix on small prompts |
| `deepseek-v4.1-flash-1017` | — (HTTP 429) | 3 | `{"code":"concurrent","message":"one request at a time,..."}`, transient ~40 s window, calls 13–15 |
| `deepseek-v4.1-flash` (alias) | `deepseek-v4.1-flash-1017` | 5 | 5/5 correct; ptok 41, ctok 16–17, latency 1.6–3.9 s |

Streaming probe: the first SSE chunk carries the model
(`deepseek-v4-flash-0731`); full stream 10 chunks, content
"OK", usage present with `stream_options.include_usage`
(ptok 94, ctok 21, reasoning 19); early abort after 1 chunk
worked, 2.47 s.

## 4. Driver runs on scratch (this track) — the fix, live

Rig: scratch DF copy on Xvfb:103 / RPC 5003, scratch daemon
8788, state `/tmp/fmif-state`, pristine save
`gen2-region7-00332-0-00337-04-08`, fort Mörulethad
337-04-08, 32 citizens, drink 828, food 59. Live daemon
(8766) and live fort S2 untouched. Driver `--model
deepseek-v4.1-flash-1017`, `--max-ticks 300`, `--days 1.0`,
`--window 150`.

### Run 1 — 2026-12-06 11:45–11:53 UTC, `run-1.jsonl`

4/5 calls mismatched, 1 × HTTP 429. Every mismatch failed
fast with a distinct record; run ended at tick 5
("model failed 5 ticks in a row", exit 2), game verified
PAUSED. No diary call (day not complete — the diary writer
is only reached on day-complete).

| tick | outcome | requested → served | ctok | latency | response id |
|------|---------|-------------------|------|---------|-------------|
| 1 | `model_mismatch` | 1017 → 0731 | — (aborted) | 3.949 s | `chatcmpl-873e3387-16fd-946e-ac26-b80b14405319` |
| 2 | `model_mismatch` | 1017 → 0731 | — | 2.309 s | `chatcmpl-d205ccbd-612f-9ed7-b499-ad8dbe36f2da` |
| 3 | `model_failure` | HTTP 429 concurrent (retries exhausted) | — | — | — |
| 4 | `model_mismatch` | 1017 → 0731 | — | 4.065 s | `chatcmpl-ad296b6e-71ee-90fc-a8c1-198d6cbebe63` |
| 5 | `model_mismatch` | 1017 → 0731 | — | 3.513 s | `chatcmpl-7c15dc75-2b94-96d5-8367-5a81056815cc` |

Log lines (before → after):

```
# BEFORE (m1dat run 2 tick 1, non-streaming):
[m1 tick 1 model_call] {"model": "deepseek/deepseek-v4-flash-0731", "completion_tokens": 8192, "latency_s": 156.622}
[m1 tick 1 model_failure] {"error": "model call returned no text content", "consecutive": 1}

# AFTER (run 1 tick 1, streaming + check):
[m1 tick 1 model_mismatch] {"requested_model": "deepseek-v4.1-flash-1017", "served_model": "deepseek-v4-flash-0731", "response_id": "chatcmpl-873e3387-16fd-946e-ac26-b80b14405319", "completion_tokens": null, "latency_s": 3.949}
[m1 tick 1 model_failure] {"error": "model_mismatch: requested deepseek-v4.1-flash-1017, served deepseek-v4-flash-0731 (response chatcmpl-873e3387-16fd-946e-ac26-b80b14405319)", "consecutive": 1}
```

### Run 2 — 2026-12-06 11:55–12:00 UTC, `run-2.jsonl`

5/5 mismatched. Same fast-fail shape; run ended at tick 5,
exit 2, game verified PAUSED.

| tick | outcome | requested → served | latency | response id |
|------|---------|-------------------|---------|-------------|
| 1 | `model_mismatch` | 1017 → 0731 | 3.904 s | `chatcmpl-6cf83544-0f4a-9714-a25a-3384b9a27e28` |
| 2 | `model_mismatch` | 1017 → 0731 | 2.773 s | `chatcmpl-54cab450-51b5-9581-bfa0-81878387993d` |
| 3 | `model_mismatch` | 1017 → 0731 | 4.565 s | `chatcmpl-29eeb6b5-63b5-95f9-adcf-04f2efb9737c` |
| 4 | `model_mismatch` | 1017 → 0731 | 4.529 s | `chatcmpl-f0043ace-3f73-921a-b896-52914ff7271a` |
| 5 | `model_mismatch` | 1017 → 0731 | 9.994 s | `chatcmpl-44abe956-1d33-9a09-844b-49da7a25b700` |

### Run 3 (alias) — 2026-12-06 12:02–12:09 UTC, `run-3-alias.jsonl`

The dated id served wrong 26/26 completed calls in this
window (probe-1 17 + runs 1–2 9), so no correct serve of the
dated id landed to prove the streamed happy path. Run 3 used
the driver's own default `--model deepseek-v4.1-flash`
(the alias), which probe-1 showed resolving correctly 5/5.
It proves the streamed correct path end-to-end on real ~26k
driver prompts: content assembled, usage captured, `model_turn`
with real reasoning and actions. Stopped by hand mid-tick-3
(game paused: True at the kill; daemon health afterwards:
df reachable, snapshot tick 111327, paused True).

| tick | outcome | requested → served | ptok | ctok | cached | latency | response id |
|------|---------|-------------------|------|------|--------|---------|-------------|
| 1 | `model_call` + `model_turn` | alias → 1017 | 26456 | 2686 | 0 | 27.628 s | `chatcmpl-6f9415da-1af7-9250-80a8-cc8dbfb46e1b` |
| 2 | `model_call` + `model_turn` | alias → 1017 | 26962 | 2843 | 0 | 26.117 s | `chatcmpl-38c90c82-8536-9492-92b5-177747445840` |

Tick 1 `model_turn` reasoning (truncated): "Stone is zero,
which blocks mason/smelter/forge and all ten ghost memorial
slabs, so the deep dig comes first; gathering fresh shrubs and
planting the 5 fallow plots secures future food/drink …",
actions: `designate_dig, designate_gather, task:farm,
manager_order_create, queue_job, labor_toggle`.

## 5. Rates measured (dated id `deepseek-v4.1-flash-1017`)

| window | correct | wrong | other |
|--------|---------|-------|-------|
| m1dat runs, 09:10–09:52 UTC | 4/8 | 4/8 | — |
| probe-1, 11:21–11:26 UTC (tiny prompt) | 0/17 | 17/17 | 3 × 429 |
| driver runs 1–2, 11:48–12:00 UTC | 0/9 | 9/9 | 1 × 429 |
| **this track, dated id, completed calls** | **0/26** | **26/26** | — |
| alias `deepseek-v4.1-flash`, this window | 7/7 | 0/7 | — |

The flake is intermittent across the day (50% wrong in the
morning window, 100% wrong in this window) — a provider-side
routing behaviour, not a harness bug. The dated id was never
served correctly in this track's window; that is reported as
measured, not as a claim that it never serves correctly.

## 6. What changed

- `src/dfagent_harness/freepi.py` — `ModelMismatchError`;
  `FREEPI_RESOLVED_IDS` mirror of the alias map;
  `normalize_served_model` (strips one `vendor/` prefix);
  `served_model_acceptable` (exact match, either direction of
  a resolved pair, unknown id accepts only itself; a missing
  `model` field is unverifiable, never a mismatch);
  `check_served_model`; `chat_full(..., stream=False)` with
  the post-hoc check after the retry loop (never retried) and
  `finish_reason` in the returned dict; `_stream_once` +
  `_chat_full_streaming` (SSE via `resp.readline()`, first
  chunk carrying a model is checked, mismatch closes the
  connection at once; same retry policy for 429/5xx/network;
  `stream_options: {"include_usage": True}`).
- `scripts/m1_driver.py` — `_model_call` streams on the Free
  Pi route only (`stream=True`; FreeInference keeps its
  non-streaming call — its client has no streaming path);
  every `model_call` record carries `requested_model`; a
  mismatch logs a distinct `model_mismatch` record
  (requested/served/response_id/completion_tokens/latency)
  and re-raises, so `run()` ends the tick via the existing
  model-failure path (scoring + 5-in-a-row cap unchanged;
  `model_failure` error string starts with `model_mismatch:`).
- `src/dfagent_harness/scoring.py` — `("model_mismatch",
  ("model_mismatch",))` rule in `_MODEL_FAILURE_RULES`.
- `src/dfagent_harness/decision_llm.py` — `_chat_once` checks
  served-vs-requested on the Free Pi leg only →
  `ModelCallError("model_mismatch", ...)`; journal
  `model_failure` event carries the detail; timing outcome
  becomes `model_mismatch`. FreeInference leg: never failed
  on mismatch (its served-id shape is unverified; scratch
  must not use the live key).
- Tests — new `tests/test_freepi_model_mismatch.py` (fixtures
  from live-observed values: run 2 tick 1 mismatch payload,
  run 2 tick 2 correct payload, probe-1 SSE fixtures);
  `tests/test_freepi.py` (two fixtures' requested model
  corrected to the alias the client actually asks for);
  `tests/test_m1_driver_emission.py` (fake accepts `**kwargs`,
  `TestModelMismatchRecord`); `tests/test_scoring.py`
  (`TestClassifyModelFailure`); three further fakes that
  define `chat_full(self, messages)` gained `**kwargs`
  (`test_m1_decision_log.py`, `test_m1_driver_helpers.py`,
  `test_m1_driver_throughput_d.py`) — the driver now passes
  `stream=` and those fakes rejected the kwarg.

Not changed, deliberately: the requested model id
(`deepseek-v4.1-flash-1017`) is untouched; no provider switch;
no credential touched; the alias is NOT flipped in the
harness. The alias finding (7/7 correct vs 0/26 for the dated
id in this window) is a diagnosed option for the coordinator,
not a change made by this track.

## 7. Gates

- Offline suite (exact AGENTS.md invocation, second run after
  the fake fixes): **7016 passed, 2 skipped, 13 deselected,
  1519 subtests passed in 236.23 s**. First run: 14 failed,
  7002 passed — all 14 were the three `chat_full` fakes above
  rejecting the new `stream` kwarg; fixed, targeted re-run
  245 passed, full re-run green.
- Ruff (`ruff check` on all 11 touched files): **all checks
  passed**.
- Live verification: runs 1–3 above (real Free Pi calls,
  real scratch fort, real driver).
- `SELF-REVIEW.md` in the worktree root (pre-push self-review).
