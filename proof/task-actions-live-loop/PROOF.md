# task-actions-live-loop (G6) — proof

Track `track/task-actions-live-loop`, base main `f7f2dcc`, worktree
`~/workspace/df-agent-harness-worktrees/task-actions-live-loop`.
VM only. No DF/daemon/scratch started (per assignment); no
merge/push. Live scratch proof is OWED — steps below. This track
is therefore NOT live-proven and G6 stays open until the scratch
run lands; what is proven here is the offline chain end to end
(stub model → validator → planner tick → stub runner → journal).

## The gap (G6)

`proof/gap-register-refresh/PROOF.md` G6: model proposes `task:*`,
live loop cannot run it, whole tick falls back to rule. Audit
confirmed three stacked causes:

1. `decision_llm._validate` rejected every `task:*` ("composed
   tasks are not runnable in the live loop"); a single such
   proposal → `all_actions_invalid` → rule tick.
2. The live catalog excluded tasks and the prompt forbade them —
   but the snapshot suggestion / catalog note elsewhere taught
   them, so models proposed them anyway (12 rule rows, decisions
   390–394, 401–407).
3. Catalog task params claimed `{}` for every task, while
   `task:smelt_ore` / `task:make_weapon` fail fast without
   `ore_token`/`product` / `mat_token`/`product`/`item_subtype`;
   and the HTTP route + M1 driver dropped those kwargs even when
   supplied, so those two tasks could never run outside a direct
   `run_task` call.

`drain_flood` was the one precedent: validator-accepted,
planner-routed to `daemon.run_task` via `task_runner`, journaled
like an `act()` result. This track generalises that route to all
catalog tasks instead of inventing a translation layer.

## What changed

- **Validator** (`decision_llm.py`): a catalog `task:<name>`
  (registry = `daemon.TASK_DEFS`, same source as the catalog)
  validates into a Decision. Kwargs normalise via
  `_clean_task_kwargs`: only `count` (int 1–20) plus the task's
  catalog `TASK_PARAMS` survive; unknown/malformed values drop
  with a `model_validation` journal note (drain_flood precedent),
  never a rejection. A missing required kwarg stands and the
  runner fails fast naming it. Only an unknown task name rejects
  (journaled, naming the catalog list). Priority/domain derive
  from new `TASK_DEFAULTS` (test pins every `TASK_DEFS` name;
  brew/cook/stock_drink/farm/gather = needs/2, slab = needs/3,
  drain = threat/2, rest production).
- **Planner** (`planner.py`): `_run_drain_flood_action`
  generalised to `_run_task_action`; execute loop routes
  `drain_flood` and `task:*` to `task_runner` (daemon already
  passes `run_task`). Count validated again at this boundary
  (internal Decisions), reserved `wait`/`_depth` never forwarded,
  non-dict kwargs / bad count / raising / non-dict runner result
  all fail the one action loud. Result reason is the runner's
  own — a brew shortage journals its have/need text
  (`need 1 empty barrel, have 0 — …`) under the model's decider
  credit, `fallback_reason` null.
- **Catalog/prompt**: live catalog now includes tasks, still no
  query routes; addendum teaches preferring a composed task with
  an example instead of forbidding `task:*`. Task params are
  truthful (`count` everywhere; required tokens on smelt/weapon,
  single source `catalog.TASK_PARAMS`, agreement test vs the
  validator for all 24 tasks). Sizes re-measured after tightening
  the long task abouts first (per assignment note): live+tasks
  **43,248**, full **44,071**, omitted `[]` both, cap unchanged
  at 44,300.
- **Survival ladder** (`survival.py`): `task:brew`/`stock_drink`
  address drink, `task:cook` food, `task:gather`/`farm` both —
  proposal and landing — so the ladder does not count the need
  ignored and escalate a duplicate brew beside the model's task.
- **HTTP/driver/MCP** (`routes_tasks.py`, `scripts/m1_driver.py`,
  `mcp/tools.py`): task kwargs forwarded with type validation
  (400 on malformed, never 502); driver and MCP pass the model's
  task kwargs instead of dropping them.
- **Assembler/docs**: stale "live loop cannot run tasks" comments
  corrected; rejection guidance for the new unknown-task why;
  `docs/PLANNER.md` composed-tasks section documents the live
  route with an UNVERIFIED-live mark.

Not changed, deliberately: snapshot suggestions still name the
explicit catalog form (`queue_job brew at bldg_N`) — valid and
runnable; only the stale cannot-run rationale was corrected.
Task wait stays `run_task`'s default 120 s (same as HTTP/driver/
drain); count is capped at 20 so one proposal cannot widen the
tick unboundedly.

## Offline proof (stub model, stub runner)

`tests/test_decision_llm.py::TestTaskActionsLiveLoop` (new):

- Single `task:brew` `{"count": 2}` reply through the real
  `ModelDecider` (FakeTransport) + `Planner.tick` + stub runner:
  runner called `("brew", {"count": 2})`, one record
  executed/ok, journal row `decider=llm:…`,
  `fallback_reason=None` — no rule row.
- Single `task:brew` with the runner returning the real shortage
  shape: record failed, result contains
  `need 1 empty barrel, have 0`, journal row still llm-credited,
  no fallback.
- Malformed-input table (18 shapes): count bool/0/21/string/
  float/None, guessed `building_id`, reserved `wait`/`_depth`,
  junk kwargs, blank/non-string tokens, `item_subtype`
  bool/negative/string, missing required kwargs, envelope keys
  nested in kwargs — every shape yields the one Decision with
  cleaned kwargs, no rejection, no fallback.
- Unknown `task:breww` sole proposal: `all_actions_invalid` with
  the catalog-gate rejection journaled.
- Planner boundary: malformed Decision kwargs (bad count,
  non-dict) fail loud without reaching the runner; reserved
  kwargs not forwarded; no-runner / raising / non-dict runner
  fail loud naming `task:brew`.
- `TASK_DEFAULTS` pins all 24 tasks; catalog↔validator kwargs
  agreement for all 24; survival-family credit per task.

Plus updated pins: live catalog has tasks/no queries at 43,248;
decider prompt teaches tasks; catalog params per task; HTTP
forwarding + malformed-body 400s; assembler guidance.

Test counts: focused decision+catalog+assembler **443 passed**;
planner+survival+tasks+recipes+flood-wiring+throughput **905
passed**; server+driver files **268 passed** (after updating the
four driver test doubles to the new `run_task(name, kwargs)`
shape; the two initial failures were exactly that signature);
MCP **46 passed**. Full offline suite (AGENTS.md invocation):
**8009 passed, 12 failed, 2 skipped** — all 12 failures are
pre-existing at base `f7f2dcc` (install-supervisor x8,
pre-snapshot-latency, typed-ids audit, vg15 x2; representative
four re-run on a clean `f7f2dcc` worktree, same failures; main
has since moved to a CI-green tip). Ruff clean.

## Live scratch proof — OWED, exact steps

No scratch stack was started for this track (assignment forbade
it), so there is nothing to tear down. Coordinator/successor:

1. Scratch stack on free display/ports (not :99/5000/8766),
   record it with `scripts/teardown_scratch.py record …` per
   AGENTS.md. Load a fort with a Still, ≥1 brewable plant stack
   and ≥1 empty barrel, drink low; verify paused + snapshot.
2. Daemon on the scratch stack with `decider=llm` and a stub
   model transport (or HAL/external decider inbox) proposing
   exactly one action: `{"action": "task:brew",
   "kwargs": {"count": 1}, "reason": "drink low"}`.
3. Assert from the journal: one decision row for the tick,
   `decider` llm/hal (not `rule`), `fallback_reason` null,
   action `task:brew`, status executed; drink units rise by 5
   on a fresh snapshot (or the brew job completes and the
   postcondition passes). No `all_actions_invalid` /
   `model_action_rejected` row for the proposal.
4. Repeat with the precondition broken (forbid/consume the empty
   barrels or brewable plants, or use a fort with no Still):
   the same single proposal must journal one failed `task:brew`
   row whose result names the have/need shortage (or `no still
   workshop exists`), still llm-credited, still no rule row.
5. Teardown via `teardown_scratch.py teardown --stack …`;
   record PIDs gone + ports/display free in the closing proof,
   then flip G6 in the gap register citing both rows.

Until step 3–4 land, G6 is implemented-but-unproven live; do not
close it on the offline tests alone (uniform bar).
