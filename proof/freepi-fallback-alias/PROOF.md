# PROOF — freepi-fallback-alias

The Free Pi routes are flipped to the alias `deepseek-v4.1-flash`.
The dated id `deepseek-v4.1-flash-1017` is no longer requested on
either flipped path; it stays the documented resolved form in
`freepi.FREEPI_RESOLVED_IDS` and in the flake comments.

Times are UTC (PT = UTC − 8). All live calls below are against the
real Free Pi endpoint, `https://api.freepi.ai/v1/chat/completions` —
with the harness's own JWT, read-only (never written, never
rotated). No credential was rotated or revoked; the live
FreeInference key was never touched (scratch LLM work used Free
Pi only).

## 1. What the flip is — and one finding

- `src/dfagent_harness/decision_llm.py` — `FREEPI_PROVIDER`:
  model `deepseek-v4.1-flash-1017` → `deepseek-v4.1-flash`,
  decider label `llm:deepseek-v4.1-flash-1017` →
  `llm:deepseek-v4.1-flash`, plus the comment recording the flip.
  This is the live-affecting path: the decider's fallback leg
  when FreeInference 429s.
- `scripts/m1_driver.py` — the `--model` default was ALREADY the
  alias at dfc468d (`DEFAULT_MODEL = "deepseek-v4.1-flash"`; the
  brief assumed it was the dated id, it was not — verified by
  grep at dfc468d, and the flake track's run 3 already used the
  driver's own default). No code change there; a new test pins
  the default instead.
- Nothing else changes its requested id. FreeInference primary
  leg untouched; decider choice untouched; `decisions.py`
  docstring left alone (old journal rows still carry the dated
  label, so the enumeration is not wrong).

## 2. Leg probe — the flipped fallback leg, through `_chat_once`

Script `probe_leg.py`, 2026-12-06 ~12:32 UTC, 5 calls,
`proof/freepi-fallback-alias/leg-probe.jsonl`. Each call goes
through the real `decision_llm._chat_once(FREEPI_PROVIDER, ...)`
with a tiny prompt ("Reply with exactly the single word OK");
the served id is captured by a recording wrapper around
`decision_llm.served_model_acceptable` (probe-only
instrumentation — it delegates to the real function and changes
no behaviour). A returned content proves the leg accepted the
serve; a `model_mismatch` raise would have proved the check
caught a wrong serve.

| # | requested | served | text? | response id | latency |
|---|-----------|--------|-------|-------------|---------|
| 1 | alias | `deepseek-v4.1-flash-1017` | OK | `chatcmpl-366bf2d9-927b-90a5-9e47-9e2085d909c6` | 2.565 s |
| 2 | alias | `deepseek-v4.1-flash-1017` | OK | `chatcmpl_bf954e0972820a6a7ecebc6a2b9ffc4c` | 4.295 s |
| 3 | alias | `deepseek-v4.1-flash-1017` | OK | `chatcmpl_67d28b30c9cf3b1c0c344de09d3729b8` | 1.744 s |
| 4 | alias | `deepseek-v4.1-flash-1017` | OK | `chatcmpl_5ced485e3460031f66d187f640430d14` | 2.177 s |
| 5 | alias | `deepseek-v4.1-flash-1017` | OK | `chatcmpl_f99839e6fe7f8fdd4a94dcb59fc79ac1` | 1.975 s |

**5/5 correct.** Every call asked for the alias and was served
its resolved dated form; no `model_mismatch`, no error.

## 3. Driver run on scratch — the driver's own default

Rig: own scratch DF tree copy on Xvfb :108 / RPC 5004, own
scratch daemon 8789, state `/tmp/ffba-state`, pristine save
`gen2-region7-00332-0-00337-04-08`, fort Mörulethad 337-04-08,
32 citizens, drink 828, food 59. Live daemon (8766) and live
fort S2 untouched. Driver launched with NO `--model` flag, so
the run exercises the driver's own default; `--max-ticks 3`,
`--days 1.0`, `--window 150`. Run 2026-12-06 12:37:44–12:49:17
UTC, `run-1.jsonl` (+ `run-1.stdout.log`).

Run-start record: `"model": "deepseek-v4.1-flash"` — the default
as shipped. 3/3 ticks correct, 0 `model_mismatch` anywhere in
the jsonl or the stdout log.

| tick | outcome | requested → served | ptok | ctok | cached | latency | response id |
|------|---------|-------------------|------|------|--------|---------|-------------|
| 1 | `model_call` + `model_turn` | alias → 1017 | 26541 | 2339 | 23040 | 32.084 s | `chatcmpl_8ad1fecc89f30ad8fa628a90f24ca9c3` |
| 2 | `model_call` + `model_turn` | alias → 1017 | 26985 | 1160 | 12800 | 6.615 s | `chatcmpl_c15d9a0e0ffe879e994b0bcd8aa2371b` |
| 3 | `model_call` + `model_turn` | alias → 1017 | 26792 | 1560 | 12804 | 12.173 s | `chatcmpl_310be058ddd1b98b4337a098d59287c8` |

Tick 1 `model_turn` reasoning: "The fort's dominant problem is
a stress crisis fueled by ten ghosts, and every path to laying
them to rest (mason's workshop, memorial slabs, smelter/forge)
is blocked by having zero stone. Meanwhile …", actions:
`designate_dig, designate_gather, queue_job, task:farm,
manager_order_create`. 12 actions executed over the run; run
ended `max_ticks reached`; exit line "game verified PAUSED";
scratch daemon afterwards: `/v1/pause` paused True,
df_reachable True.

Launch note: the first launch died at once with exit 2 — `m1:
no daemon token at /tmp/ffba-state-run1/token`. `--state-dir`
derives BOTH the token path and the run's world.db, and the
run's state dir is not the daemon's. Fixed by passing the
daemon's token explicitly (`--token-path /tmp/ffba-state/token`,
which `resolve_target` documents as beating `--state-dir`);
`run_driver_detached.py` now takes `--token-path` (default the
daemon state dir's token). The failed launch's jsonl/log were
deleted before the relaunch, so the shipped `run-1.*` hold
only the relaunched run, 12:37–12:49 UTC.

## 4. Rates measured (alias `deepseek-v4.1-flash`, this track)

| window | correct | wrong | other |
|--------|---------|-------|-------|
| leg probe, ~12:32 UTC (tiny prompt, `_chat_once`) | 5/5 | 0/5 | — |
| driver run, 12:37–12:49 UTC (~26k prompts) | 3/3 | 0/3 | — |
| **this track, alias, completed calls** | **8/8** | **0/8** | — |
| alias, flake window + this track | 15/15 | 0/15 | — |

The dated id was not re-probed this track: the flip removes it
from the flipped paths, and the flake window's 0/26 stands as
the reason for the flip. No new backend id appeared during the
window — every serve was the known resolved form
`deepseek-v4.1-flash-1017`, so `FREEPI_RESOLVED_IDS` needed no
extension.

## 5. Decision

**Shippable.** The alias resolved correctly 8/8 in this
window (15/15 counting the flake window), on both the tiny
leg prompt and real ~26k driver prompts, and the mismatch
check stands behind it: if the alias ever resolves to an
unexpected backend, the leg fails fast as `model_mismatch`
instead of deciding silently. No misroute was observed, so the
flip's fallback condition (report honestly and keep the dated
id) does not trigger.

## 6. What changed

- `src/dfagent_harness/decision_llm.py` — `FREEPI_PROVIDER`
  model + decider label to the alias; comment records the flip
  (date, coordinator decision, flake rates, why the check
  makes it safe, where the dated id remains documented).
- `tests/test_decision_llm.py` — the three fallback-leg
  decider assertions now expect `llm:deepseek-v4.1-flash`;
  new `TestFreepiFallbackAlias` pins `FREEPI_PROVIDER`
  (name/model/decider) and that the fallback leg's transport
  receives the alias provider.
- `tests/test_m1_driver_emission.py` — new
  `TestDriverDefaultModel` pins `DEFAULT_MODEL` as the alias
  and that a driver built with the default requests the alias
  on the Free Pi route (its `model_call` record carries
  `requested_model` = alias).
- `proof/freepi-fallback-alias/` — `probe_leg.py`,
  `leg-probe.jsonl`, `start_scratch.py`, `start_daemon.py`,
  `run_driver_detached.py`, `run-1.jsonl`, `run-1.stdout.log`,
  `PROOF.md` (this file).
- `STATE.md`, `SELF-REVIEW.md` — track state and pre-push
  self-review (root files, replaced per track as usual).

Not changed, deliberately: the FreeInference primary leg, the
decider choice, any credential, `FREEPI_RESOLVED_IDS`, the
`decisions.py` docstring (old rows still carry the dated
label), and `scripts/m1_driver.py` itself (default already the
alias). No provider switch; no retry changes.

## 7. Gates

- Offline suite (exact AGENTS.md invocation):
  **7029 passed, 2 skipped, 13 deselected, 1521 subtests
  passed in 229.22 s**.
- Ruff (`ruff check` on all 8 touched/new Python files):
  **all checks passed**.
- Live verification: leg probe §2 and driver run §3 above
  (real Free Pi calls, real scratch fort, real driver).
- `SELF-REVIEW.md` in the worktree root (pre-push self-review).
