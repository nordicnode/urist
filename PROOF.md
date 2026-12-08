# PROOF — suggestion-rejection-audit (R3-P2-11)

Branch: `track/suggestion-rejection-audit`, base `origin/main`
(ebdccc6). Worktree:
`~/workspace/df-agent-harness-worktrees/suggestion-rejection-audit`.
Scratch stack: Xvfb :127 (pid 22850), DF RPC 5026 (pid 24574,
region5-00243-12-18 loaded paused, 6 citizens, drink 18),
daemon HTTP 8802 (pid 24817 pre-fix, 26202 post-fix restart,
decider external), stack.json at
`scratch/suggestion-rejection-audit/stack.json`. Live S2 never
touched. Do NOT merge — coordinator gates and merges.

## Verdict

**FIXED — the trail mostly existed, with four holes.** The
validator/planner rejection reasons were already durable in
`journal.db` and fed back to the model next tick, but (1) no
HTTP/MCP route could read them back, and (2) three
proposal-drop paths recorded nothing at all. All four are
fixed below with the existing journal machinery; no new
store, no redesign.

## Audit map: every rejection path

| Path | Where the reason goes | Survives restart | Model sees it next tick | Queryable after the fact |
|---|---|---|---|---|
| Validator reject (unknown action/task/query, dig no site, unknown/missing params, typed-id, bad building/job id) `decision_llm.py:1465` `_validate` → `_reject` `:1400` | `model_action_rejected` daemon_event `"{action}: {why}"` (300-char cap) | Yes, SQLite | Yes: REJECTED lines, prev tick only, cap 2 (`assembler.py:187,3181,3417`) | Was sqlite-only → **now** `/v1/journal?event_kind=` + MCP `journal source=events` |
| All proposals rejected (decide / ExternalDecider) | + `model_failure` event (`all_actions_invalid` / `hal_decision_invalid`); rule rows carry `fallback_reason` | Yes | Yes: fallback notice | Events route; fallback_reason via `/v1/decisions` |
| Model call / parse failure / breaker `decision_llm.py:1326` `_fail` | `model_failure` event `"{class}: {detail}"` | Yes | Yes: fallback notice | Events route |
| HAL stale decision `decision_llm.py:2053` | `hal_decision_stale` + `model_failure` events | Yes | Fallback notice | Events route |
| HAL frozen-guard drop `daemon.py` `_drop_waiting_external_decision` | `tick_stagnant_guard` event naming the drop (count, not actions) | Yes | Guard state in snapshot/health | Events route |
| **HAL inbox overwrite** (POST replaces unconsumed) | **Was: nothing** but `replaced:true` in the POST response → **now** `hal_decision_replaced` event naming dropped actions (`routes_decider.py:71`, `decision_llm.py:1942`) | Now yes | No (submitter told synchronously) | Events route |
| **Parse junk entry** (non-dict / no `action` key) `decision_llm.py:242` | **Was: silently skipped** → **now** `on_drop` callback: live loop journals `model_action_rejected` `<malformed>: …`, M1 driver logs `action_dropped` (`scripts/m1_driver.py:1609`) | Now yes | Yes, REJECTED line | Events route / run log |
| **Duplicate identical proposal** `_validate` dedup | **Was: silently dropped** → **now** `model_action_rejected` "duplicate proposal this tick…" (`decision_llm.py:1698`) | Now yes | Yes, REJECTED line | Events route |
| Planner guards: budget defer / loop-block / backoff `planner.py:7047,7075,7087` | Decision rows `status=deferred/blocked/backoff`, `result` carries the reason | Yes | History + deferred queue | `/v1/journal`, `/v1/decisions` |
| Prerequisite chain held/substituted `planner.py:6246` | `status=blocked` row with hold reason; `prerequisite_chain` event (once per action/kind) | Yes | History | Decisions + events route |
| Loop detector block `planner.py` `_block` | `loop_blocked`/`loop_unblocked` events with reason | Yes (rebuilt at startup) | Blocked rows above | Events route |
| Execution failure ok=0 / postcondition `planner.py` `_finish_action` | Decision row `status=failed`, `result` = reason (+detail JSON); `postcondition_failed` event | Yes | History outcome lines | `/v1/decisions?ok=false` |
| Affordance BLOCKED families `affordances.py` | Not a rejection path: renders blocker+unblock in the snapshot before the model proposes; ok=0 backstop records actual refusals | n/a | Yes, same tick | Snapshot only (not persisted) |
| Safety-net / rule dedup `planner.py:5731`, `decide()` sort-dedup | Silent, deliberately left: internal copies; the model's identical copy executes, no proposal is lost | n/a | n/a | n/a |
| Direct HTTP action failure / malformed decider POST | Reason in the synchronous HTTP response only; not journaled (caller already has it). Left as-is, documented | No | Caller-side | No |
| M1 driver: action cap tail, queries | `action_dropped` run-log records; queries past 3 **were silent → now logged** (`scripts/m1_driver.py:2255`); snapshot+suggestion and reasoning logged per turn, so suggestion deviation is reconstructable from `logs/m1-*.jsonl` | Yes (run log) | Dropped-count note in next prompt | Run log |
| Suggestion deviation (live loop) | No explicit "rejected suggestion because…" record: per-action `reason` is journaled on decision rows, but snapshot suggestion text and model `reasoning` are **not persisted** in the live loop (driver logs both). Documented, not fixed — persisting snapshot text per tick is a design change, not a minimal fix | Partial | n/a | Decisions only |

Feedback-loop limits (by design, unchanged): REJECTED lines
render only the previous tick's rejections, capped at 2
(`MAX_REJECTED_LINES`), anchored on the latest decision
row's tick; older rejections remain in the journal and are
now API-queryable. `_log_event` still swallows journal-write
failures (journaling must never kill the tick); production
deciders always carry the daemon journal.

## Fix summary

- `planner.Journal.recent_events(limit, kind=None)` — kind
  filter in SQL (a windowed Python filter would miss old
  rejections), validated limit/kind, `id` in rows.
- `GET /v1/journal?event_kind=<kind>` / `?events=1` — events
  read; decisions shape unchanged without the parameters;
  blank event_kind is a 400. MCP `journal` gains
  `source=events` (kind = event kind). PROTOCOL/MCP docs
  updated (PROTOCOL already claimed events were served).
- `parse_model_reply(on_drop=…)` + live/driver wiring;
  `_validate` dedup journals; inbox `submit_replacing` +
  route journals `hal_decision_replaced`; driver logs
  excess queries.
- Tests: `tests/test_suggestion_rejection_audit.py` (12) +
  MCP events test. Offline HTTP tests hit the new route
  shape (no new endpoint).

## Live proof (scratch only)

Script: `proof/suggestion-rejection-audit/live_proof.py`,
outputs `before.txt` / `after.txt` beside it. Real
rejections forced through the external-decider path on the
scratch daemon; no model/provider call.

BEFORE (pre-fix daemon, tick 390621):
- `frobnicate_widget: unknown action` and `queue_job: no
  building bldg_999999 exists — use an id from the snapshot's
  Buildings section` journaled in sqlite (ids 101/102) and
  rendered as REJECTED lines in the next snapshot — the
  existing trail works.
- `GET /v1/journal?event_kind=model_action_rejected` → 200
  `keys=['counts', 'decisions']` — parameter ignored, no
  events readable via API.
- Duplicate `set_civilian_alert` x2 → duplicate-rejection
  event: **None** (silent drop).
- Inbox overwrite → `replaced: True`, `hal_decision_replaced`
  event: **None**, sqlite rows mentioning the overwritten
  action: **[]** (vanished).

AFTER (post-fix daemon restarted on same stack/state, tick
392182; journal rows from the before run still present —
restart survival of the trail):
- `GET /v1/journal?event_kind=model_action_rejected` → 200
  `keys=['count', 'events']`, returning the before-run
  rejection rows (ids 101/102/108) via API.
- Duplicate `set_civilian_alert` x2 → new event id 131:
  `set_civilian_alert: duplicate proposal this tick —
  identical action+kwargs already accepted, this copy
  dropped`.
- Inbox overwrites journaled: id 129 (the first after POST
  overwritten by the duplicate POST before a tick consumed
  it — `dropped action(s): frobnicate_widget, queue_job`)
  and id 132 (`dropped action(s): frobnicate_overwritten`).
- Next snapshot REJECTED line present for the survivor
  rejection.
Note: the after daemon ran the fix minus one later
self-review change (removing a 1000-row clamp in
`recent_events` that would have broken the diary feed's
10000-row read; the HTTP route clamps its own limit). That
change does not touch the event_kind path proven here and is
pinned by `test_wide_internal_limit_not_clamped`.

## Suite + ruff

Exact AGENTS.md offline invocation: **7724 passed, 2
skipped, 13 deselected, 1722 subtests passed in 377.14s.**
`ruff check src scripts tests` (+ proof script): **All
checks passed.** New tests: 12 in
`tests/test_suggestion_rejection_audit.py` + 1 MCP test.
Self-review: `SELF-REVIEW.md` (one finding fixed — the
recent_events clamp vs diary's 10000-row read).

## Teardown

`teardown_scratch.py teardown --stack
scratch/suggestion-rejection-audit/stack.json` → exit 0:
daemon 26202 SIGTERM graceful, DF 24574 SIGKILLed, Xvfb
22850 SIGTERM exited, "stack 'suggestion-rejection-audit'
is DOWN (all pids gone, ports free)". Follow-up `check` →
exit 0, all three PIDs down, ports 5026/8802 free.
