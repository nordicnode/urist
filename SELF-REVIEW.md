# SELF-REVIEW — freepi-fallback-alias (pre-push)

Branch `track/freepi-fallback-alias`, base origin/main `dfc468d`.
Reviewer: the track agent, before push. No merge, no deploy.

## What this change does

The freepi-model-id-flake track proved Free Pi serves the wrong
model provider-side for the dated id `deepseek-v4.1-flash-1017`
(0/26 correct in the 11:21–12:00 UTC window) while the alias
`deepseek-v4.1-flash` resolved correctly 7/7, and added a
mismatch check that fails fast as a distinct `model_mismatch`.
On the coordinator's decision, this track flips the Free Pi
routes to the alias:

1. The live decider's Free Pi fallback leg
   (`FREEPI_PROVIDER` in `decision_llm.py`) now requests the
   alias, with decider label `llm:deepseek-v4.1-flash`.
2. The M1 driver default needed no code change: it was already
   the alias at dfc468d. This is pinned by a new test instead
   of silently assumed.

If the alias ever resolves to an unexpected backend, the
mismatch check fails fast as `model_mismatch` instead of
serving a wrong-model decision — the flip is safe by
construction, not by hope.

## Files changed

| file | change |
|------|--------|
| `src/dfagent_harness/decision_llm.py` | `FREEPI_PROVIDER` model + decider label to the alias; comment records the flip (date, decision, flake rates, why the check makes it safe, where the dated id remains documented) |
| `tests/test_decision_llm.py` | three fallback-leg decider assertions now expect `llm:deepseek-v4.1-flash`; new `TestFreepiFallbackAlias` pins `FREEPI_PROVIDER` and that the fallback leg's transport receives the alias provider |
| `tests/test_m1_driver_emission.py` | new `TestDriverDefaultModel` pins `DEFAULT_MODEL` as the alias and that a driver built with the default requests the alias (`requested_model` on the `model_call` record) |
| `proof/freepi-fallback-alias/` | `probe_leg.py`, `leg-probe.jsonl`, `start_scratch.py`, `start_daemon.py`, `run_driver_detached.py`, `run-1.jsonl`, `run-1.stdout.log`, `PROOF.md` |
| `STATE.md`, `SELF-REVIEW.md` | track state and this review (root files, replaced per track as usual) |

## Deliberately NOT changed

- `scripts/m1_driver.py` — default already the alias; no code
  change to make. Verified by grep at dfc468d and by the
  driver's own run-start record (`"model":
  "deepseek-v4.1-flash"`, no `--model` passed).
- FreeInference primary leg, decider choice, any credential,
  `FREEPI_RESOLVED_IDS` (no new backend id appeared — every
  serve was the known resolved form, so no extension was
  needed), no provider switch, no retry changes.
- `decisions.py` docstring — old journal rows still carry the
  dated label, so the enumeration is not wrong.
- `freepi.py` module docstring ("The model id is
  deepseek-v4.1-flash-1017") — describes the resolved backend
  id; the client's `DEFAULT_MODEL` is the alias. Out of the
  brief's two-place scope; changing prose there adds nothing.
- Test fixtures that set an explicit `--model` / served model
  to the dated id (`test_m1_driver_emission.py`
  `TestModelMismatchRecord`, `test_runaway_guard.py`) — they
  test behaviour for an explicitly requested dated id, which
  remains a valid request; they do not pin a default.

## Correctness checks done before push

- Grep over `src/` + `scripts/`: the only remaining
  `deepseek-v4.1-flash-1017` occurrences are comments,
  docstrings, and the `FREEPI_RESOLVED_IDS` map. No requested
  id on any Free Pi path still names the dated id.
  `decision_llm.py` has exactly two mentions left, both
  comments (the new flip note and the flake's historical note).
- The new `TestFreepiFallbackAlias` test constructs the real
  decider path (FreeInference 429 → Free Pi fallback) with a
  fake transport and asserts the provider object handed to the
  transport is the alias — not just the constant.
- The new driver test drives the real `_model_decide` /
  `_model_call` path with a fake model and asserts the emitted
  `model_call` record's `requested_model` is the alias.
- Live proof (PROOF.md): leg probe 5/5 via the real
  `_chat_once` (alias → 1017, text returned); driver run 3/3
  on real ~26k prompts with the driver's own default, 0
  `model_mismatch`, game verified PAUSED at exit, scratch
  daemon healthy afterwards. Live daemon (:8766) and live
  fort S2 untouched throughout — the live daemon process was
  still running at the end, and this track's rig used only
  its own ports (:108 / RPC 5004 / daemon 8789) and state
  dirs.
- One launch failure on the way, fixed in the rig (not the
  product): the first driver launch exited 2 because
  `--state-dir` derives the token path and the run's state dir
  is not the daemon's. Fixed with an explicit `--token-path`;
  `run_driver_detached.py` documents it. No product code was
  changed to work around it.

## Gates

- Offline suite (exact AGENTS.md invocation): 7029 passed,
  2 skipped, 13 deselected, 1521 subtests passed in 229.22 s.
- Ruff on all 8 touched/new Python files: all checks passed.
- Live verification: leg probe + driver run (PROOF.md §2–§3).
