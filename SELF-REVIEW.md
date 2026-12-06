# SELF-REVIEW — freepi-model-id-flake (pre-push)

Branch `track/freepi-model-id-flake`, base origin/main `6fd35b0`.
Reviewer: the track agent, before push. No merge, no deploy.

## What this change does

Free Pi intermittently serves `deepseek-v4-flash-0731` when asked
for `deepseek-v4.1-flash-1017`. Before this change the driver only
learned that from the response body after the call had already
burned up to 8192 completion tokens over ~100–157 s and returned
no text. This change:

1. Checks served-vs-requested on every Free Pi call, at the
   earliest point the served model is known (first SSE chunk
   when streaming, response body when not).
2. Fails fast on mismatch as a distinct `model_mismatch` error
   (connection closed at once, no retries), logged as its own
   record, classified by scoring, and surfaced through the
   existing 5-in-a-row model-failure cap.
3. Streams the driver's Free Pi calls so the check can happen
   before any tokens are spent.

## Files changed

| file | change |
|------|--------|
| `src/dfagent_harness/freepi.py` | `ModelMismatchError`, `FREEPI_RESOLVED_IDS`, `normalize_served_model`, `served_model_acceptable`, `check_served_model`, `chat_full(..., stream=)`, `_stream_once`, `_chat_full_streaming`, `finish_reason` in the returned dict |
| `scripts/m1_driver.py` | `_model_call` streams on the Free Pi route; `requested_model` on every `model_call` record; `model_mismatch` record + re-raise |
| `src/dfagent_harness/scoring.py` | `model_mismatch` classification rule |
| `src/dfagent_harness/decision_llm.py` | Free Pi leg served check in `_chat_once`; `ModelCallError` docstring |
| `tests/test_freepi_model_mismatch.py` | new (acceptance table, streaming, non-streaming, `_chat_once`) |
| `tests/test_freepi.py` | two fixtures' requested model corrected to the alias |
| `tests/test_m1_driver_emission.py` | fake accepts `**kwargs`; `TestModelMismatchRecord` |
| `tests/test_scoring.py` | `TestClassifyModelFailure` |
| `tests/test_m1_decision_log.py`, `tests/test_m1_driver_helpers.py`, `tests/test_m1_driver_throughput_d.py` | `chat_full` fakes accept `**kwargs` (driver now passes `stream=`) |
| `proof/freepi-model-id-flake/*` | `probe_rate.py`, `probe-1.jsonl`, `run-1/2/3-alias.jsonl` + stdout logs, `start_scratch.py`, `start_daemon.py`, `run_driver_detached.py`, `PROOF.md` |
| `STATE.md` | track state (repo convention: root STATE.md is overwritten per track) |

## Checks I ran

- Targeted tests after the first suite run exposed the fake
  failures: 245 passed across the 7 affected files.
- Full offline suite, exact AGENTS.md invocation:
  **7016 passed, 2 skipped, 13 deselected, 1519 subtests
  passed in 236.23 s** (log `/tmp/fmif-suite2.log` on Mikey's
  machine).
- `ruff check` on all 11 touched source/test files: all
  checks passed.
- Live verification (PROOF.md §4): runs 1–2, 9 mismatches
  failing fast at 2.3–10.0 s with 0 tokens; run 3 (alias),
  2 correct streamed calls with real reasoning and actions.
- `git diff --stat` reviewed; no unrelated files touched.

## Things I checked and deliberately did NOT do

- Did NOT change the requested model id or switch providers
  (brief). The alias resolves correctly 7/7 vs 0/26 for the
  dated id in this window — reported in PROOF.md §5 as a
  coordinator decision, not flipped here.
- Did NOT retry mismatches. A mismatch is never retried:
  the check sits after the retry loop (non-streaming) and
  aborts the stream on the first chunk (streaming), so a
  provider-side routing fault cannot be hammered into a
  correct serve.
- Did NOT touch the live FreeInference key. Scratch LLM work
  used Free Pi only. The scratch daemon's diary writer uses
  FreeInference, but `_write_diary` is only reached on
  day-complete; runs 1–2 ended on the 5-failure cap and run 3
  was stopped by hand — no diary call was made in any run.
- Did NOT widen the transport contract in `decision_llm.py`
  (still returns `(text, response_id)`); on the ok path the
  check passing means served == requested, so the timing
  detail's requested model IS the served model.
- Did NOT refactor `_post_json` to share connection setup
  with `_stream_once` (deliberate duplication, mirroring the
  `decision_llm` precedent).
- Did NOT touch the live daemon (8766), live fort S2, or any
  other track's rig (8787/5002/:102 untouched). Scratch rig
  used its own ports (8788/5003/:103).

## Risks / honest gaps

- The dated id was never served correctly in this window
  (0/26), so the streamed **correct** path for the dated id
  itself is proven only via the alias (2 live driver calls)
  plus unit tests with live-grounded fixtures. If the
  coordinator wants a dated-id correct-serve proof, it needs
  a window where the provider serves it.
- `cached_tokens` is 0 on the streamed correct calls (vs
  12800 on one non-streaming correct call). Streaming usage
  reporting from the provider; not a harness defect, but
  worth knowing for cost accounting.
- A missing `model` field in a response is treated as
  unverifiable (pass-through), never a mismatch. If the
  provider ever stops sending the field, detection silently
  stops — the driver would fall back to the old no-text
  failure mode. Accepted: failing closed there would break
  every provider that omits the field.
- The tick-3 HTTP 429 in run 1 is the provider's
  one-request-at-a-time limit (retries exhausted). Unrelated
  to the mismatch fix; pre-existing behaviour, unchanged.
- `_chat_once` in `decision_llm.py` checks only the Free Pi
  leg. The FreeInference leg is intentionally unchecked (its
  served-id shape is unverified and scratch must not use the
  live key).

## What remains for the coordinator

- Decide on the alias (`deepseek-v4.1-flash`, 7/7 correct
  this window) vs the dated id (`deepseek-v4.1-flash-1017`,
  0/26 this window, 4/8 correct in the morning window) for
  the live decider's Free Pi fallback leg. The harness now
  detects either way; the choice is a routing-reliability
  call, not a code change.
- Merge / deploy: NOT done by this track, per the brief.
