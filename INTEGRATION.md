# INTEGRATION.md — Decision-log window, Step 4: M1 recording

Track: `track/decision-log-step4` · Base: `5c72dd8` (= origin/main)
Design: `~/workspace/goals/dwarf-fortress-0-47-05-autonomous-play-harness/hidden_files/decision-log-window-design.md`
§4.2 / §5 Step 4. Offline track only — no daemon, no live game, no M1
run against the game. The coordinator owns the live M1 proof after merge.

## What changed

### 1. `scripts/m1_driver.py` — one `model_turn` record per model turn

In `run()`, after the model reply is parsed and the queries split off,
the driver logs one record per model turn, before the action/idle branch:

```json
{"kind": "model_turn", "tick_no": 1,
 "reasoning": "Brew now: drink is low and dwarves thirsty.",
 "actions": ["task:brew", "build_workshop"]}
```

- `reasoning` is the model's overall reasoning for the turn, truncated
  to 200 chars — the same cap the `idle_tick` record already used.
  Before this step the reasoning was logged only on idle ticks; on
  action ticks it was discarded. Now every model turn carries it.
- `actions` is the names of the actions the turn attempted, **post-cap**
  (`real[:MAX_ACTIONS_PER_TICK]`) — what was actually executed, not what
  was proposed.
- A turn with no reasoning logs `""` — never an invented one (design
  §4.4). Idle turns get the same record with `actions: []`.
- `tick_no` on the record comes from `_log`: the 1-based model-turn
  counter, the same key the turn's snapshot / `model_call` / action
  records carry, so all records of one turn join on it.

Boundaries (deliberate, not gaps):

- A tick where `_model_decide` raises (transport error, or parse
  retries exhausted) has **no** `model_turn` record — there is no parsed
  reply to record. The `model_failure` record covers that tick.
- `--noop` runs never call the model, so they log no `model_turn`
  records (they log `noop_tick`, unchanged).
- Mock/scripted routes log a `model_turn` too, with the route string as
  the reasoning (e.g. `"mock: suggestion task"`) — that is the route's
  stated reason, not a model's, and the run log's `run_start` already
  says which route ran.
- Dropped over-cap actions are **not** named here and **not** logged
  anywhere by this step: that logging belongs to the throughput
  design's step 4, which has not landed. If it lands first, this step
  reuses it; this step does not pre-empt it. The `model_turn.actions`
  list therefore names only the actions the cap let through.

### 2. `model_call` records already carried `tick_no` — verified, not changed

The design doc (§4.2) says a `model_call` record "has no `tick_no`
today". That claim is stale at this HEAD: `_log` stamps every record
with `"tick_no": self.tick_no`, and the real run log
`logs/m1-qwen-day1-20261128-172301.jsonl` confirms it
(`model_call` records with `tick_no` 1, 2, …). No driver change was
needed for this half of the step; the behaviour is locked in by test
(`test_model_call_records_carry_the_turn_tick_no`,
`test_parse_retry_calls_share_the_turn_tick_no` — a parse retry is a
second call on the same `tick_no`).

Note the run-log meaning of "tick": `tick_no` is the driver's 1-based
**model-turn counter**, not the game tick. The game tick lives only in
the snapshot text. The window joins on the turn counter, the same key
`parse_run_log` already uses to match suggestions to actions.

### 3. `src/dfagent_harness/scoring.py` — `parse_run_log` joins calls and turns to ticks

New keys on the parsed run (additive; existing consumers untouched):

- `model_calls` — the raw `model_call` records, in log order.
- `model_turns` — the raw `model_turn` records, in log order.
- `model_calls_by_tick` — `{tick_no: [call, ...]}`. Each call's
  `prompt_tokens` / `completion_tokens` / `cached_tokens` /
  `latency_s` join to the tick that made them. A parse retry is a
  second call on the same tick. No token total is summed here: when
  the API omits usage the tokens are `None`, and summing `None`
  would invent a number.
- `model_turn_by_tick` — `{tick_no: {"tick_no", "reasoning",
  "actions"}}`, the normalised per-turn view the window reads: the
  overall reasoning beside the actions, looked up by the action's
  `tick_no`. Old logs (no `model_turn` records) yield an empty map —
  "not recorded", never invented.

Normalisation rules (the log file is untrusted input):

- `tick_no` must be a real `int` (`bool` excluded explicitly — JSON
  `true` must not become tick 1). Records with a missing or non-int
  `tick_no` stay in the flat lists and out of the joins.
- Missing / null reasoning reads as `""`; a non-string reasoning is
  stringified, never dropped. Non-list `actions`, or non-string
  entries in it, read as absent.
- A duplicate `model_turn` for one tick (corrupt log) keeps the last
  in the join; both raw records stay in `model_turns` for audit.
- Drive-by fix in the same function: a JSON line that is not an
  object (a list, a number) is now skipped instead of crashing
  `parse_run_log` with `AttributeError` on `.get()`.

### 4. `docs/EVALUATION.md` — emission spec kept current

- The `model_call` bullet now lists `tick_no`.
- New `model_turn` bullet in the driver emission spec, marked
  "Offline tests only so far; live proof is the coordinator's M1 run
  after merge."
- The "What a run log records" list now includes `model_call` and
  `model_turn` (it previously omitted `model_call` entirely).

### 5. `tests/test_m1_decision_log.py` — new, offline only

- `TestDriverModelTurn` drives `run()` with a scripted daemon and
  model (the `test_m1_driver_helpers.py` pattern): action + idle
  turns both log reasoning; `model_call` records carry the turn's
  `tick_no`; empty reasoning logs as `""`; reasoning truncates at
  200 chars; parse-retry calls share one `tick_no` with one turn;
  `parse_run_log` joins the driver's own output end to end.
- `TestParseRunLogDecisionJoin` writes synthetic JSONL logs:
  join correctness; a real pre-step-4 log
  (`logs/m1-qwen-day1-20261128-172301.jsonl`) parses with calls
  joined and turns empty; old logs without `tick_no` stay unjoined;
  malformed-input tables for `tick_no` (string / float / bool /
  null / object / list), turn fields (wrong-typed reasoning /
  actions), and malformed lines (garbage / non-object JSON /
  blank); duplicate-turn last-wins; empty reasoning survives the
  join as `""`.

## Proof bar (design §5 step 4) — status

| Bar | Status |
|---|---|
| An M1 run's log has a reasoning value on every model turn (or an explicit empty string where the model gave none) | **Proven offline** — driver tests above, incl. the empty-string and truncation cases. Live M1 run still owed (coordinator, after merge). |
| `parse_run_log` joins each call's tokens to its tick | **Proven offline** — `model_calls_by_tick` on synthetic logs and on the driver's own output; old-log case covered. |
| The window's M1 view shows the overall reasoning beside the actions | **Not this step** — step 5 builds the view on `model_turn_by_tick`. The join it needs is the deliverable here. |

## Decisions taken (design ambiguities)

1. **A `model_turn` record, not `reasoning` on each action record.**
   The design offered both and called the turn record "better". One
   row per model turn is what the window joins on; duplicating the
   reasoning onto each action record would fork the same fact.
2. **Reasoning truncated to 200 chars**, matching the existing
   `idle_tick` convention, not the full 500-char parsed value. The
   window needs one or two sentences; the log stays small.
3. **`model_turn.actions` is post-cap.** The record names what the
   turn attempted, so over-cap proposals the harness never executed
   are not presented as decisions. Dropped-action logging is the
   throughput design's step 4, not this step's.
4. **`model_turn_by_tick` is normalised, `model_turns` is raw.**
   The window gets a clean `{tick_no, reasoning, actions}` contract;
   the raw records stay available for audit.
5. **No token totals summed in the join.** `None` tokens (API omitted
   usage) must stay `None`; a sum would invent a number.

## Files touched

- `scripts/m1_driver.py` (+18: the `model_turn` log in `run()`)
- `src/dfagent_harness/scoring.py` (+75/−4: `_log_tick_no`,
  `_turn_reasoning`, `_turn_actions`, the `parse_run_log` join, the
  non-object-line guard)
- `docs/EVALUATION.md` (+21/−4: emission spec + records list)
- `tests/test_m1_decision_log.py` (new, 14 tests + 6 subtests)
- `INTEGRATION.md` (this file)

## Verification (offline)

- New tests: `14 passed, 6 subtests passed`
  (`.venv/bin/python -m pytest tests/test_m1_decision_log.py -q`)
- Full offline suite: `3361 passed, 2 skipped, 13 deselected,
  692 subtests passed in 152.19s` (prescribed invocation)
- Ruff: `All checks passed!` (whole tree)
- Pre-push self-review: done as critic — see coordinator log entry.
  No issues found; see "Self-review notes" below.

## Self-review notes (author as critic)

- Every function taking untrusted input validates types:
  `parse_run_log` (JSON lines, non-dict guard), `_log_tick_no`
  (bool/int), `_turn_reasoning` / `_turn_actions` (wrong types
  normalised). `parse_model_reply` unchanged; its table already
  existed.
- Error paths end the right thing: a failed `_model_decide` logs
  `model_failure` and no turn (tick, not run); a malformed log line
  is skipped (record, not parse). No new error path was added to the
  driver at all — the `model_turn` log sits after the decide
  succeeds, so it cannot change failure accounting.
- No duplicated blocks; no stale comments or docs (EVALUATION.md
  updated in the same commit).
- No new public endpoint; the new parse keys are covered by offline
  tests that hit them, including on the driver's own output.
- The one judgement call re-checked: `str()` on a non-string
  reasoning (`42` → `"42"`, `["x"]` → `"['x']"`) preserves corrupt-log
  data instead of discarding it; the window shows what the log said,
  which is the honest behaviour for a record the driver never writes.
