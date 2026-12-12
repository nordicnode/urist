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

### Ready-to-run sequence (live-proofs-prep, 2026-12-12, main 37abcae)

Status: merged 6ebb857 (branch 695d439); gap G6 OPEN
(refresh 2026-12-12: "NOT live-proven, G6 stays open until
scratch run"). Owed exactly: one llm-credited task:brew tick
executed live + the broken-precondition twin, both without
rule fallback. Offline chain (stub model->validator->planner
->stub runner->journal) is already proven above; do not
re-prove it live, prove the real runner/game half.

Common stack (all four live-proofs-prep items; run ONE at a time —
the scratch slot is serial). From the MAIN checkout (scratch DF
tree is gitignored there), free display/ports substituted
consistently if :98/5001/8770 are busy; never :99/5000/8766:

```sh
cd ~/workspace/df-agent-harness
STATE=~/.config/df-agent-harness-scratch-task-actions-$(date +%Y%m%d%H%M%S)
DFDIR=$PWD/scratch/m2-embark/df
Xvfb :98 -screen 0 1024x768x24 >/tmp/xvfb98-task-actions.log 2>&1 &
.venv/bin/python scripts/reload_fort.py <save-with-still> --exact \
    --df-dir "$DFDIR" --df-port 5001 --display :98
(cd "$DFDIR" && ./dfhack-run lua \
  'print("PROBE-OK df="..dfhack.getDFVersion().." dfhack="..dfhack.getDFHackVersion())')
# expect PROBE-OK df=v0.47.05 linux64 dfhack=0.47.05-r8, fort paused
.venv/bin/python scripts/scratch_daemon.py --state-dir "$STATE" \
    --df-dir "$DFDIR" --http-port 8770 --df-port 5001 --display :98 init
env -u DFH_AGENT_TOKEN .venv/bin/python scripts/scratch_daemon.py \
    --state-dir "$STATE" --df-dir "$DFDIR" \
    --http-port 8770 --df-port 5001 --display :98 start
until curl -s http://127.0.0.1:8770/v1/health | grep -q '"ready": true'; do sleep 2; done
.venv/bin/python scripts/teardown_scratch.py record --track task-actions \
    --df-dir "$DFDIR" --state-dir "$STATE" --display :98 \
    --http-port 8770 --df-port 5001 \
    --daemon-pid "$(cat "$STATE/daemon.pid")" \
    --df-pid <df-pid> --xvfb-pid <xvfb-pid> --out "$STATE/stack.json"
TOKEN=$(cat "$STATE/token")
snap() { curl -s -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8770/v1/snapshot; }
```

Teardown (always, pass or fail): `scratch_daemon.py ... stop`,
then `teardown_scratch.py teardown --stack "$STATE/stack.json"`;
record PIDs gone + ports/display free in this file with the
before/after numbers and decision/job ids. A run that cannot
meet a precondition stops and records that — it does not
manufacture state on the live fort.

1. Baseline: snap shows Still + brewable + empty barrel,
   drink recorded. Configure scratch daemon decider=llm with
   stub transport (or HAL/external inbox) proposing exactly
   {"action":"task:brew","kwargs":{"count":1},
   "reason":"drink low"}; resume loop for ONE tick, re-pause.
2. Assert journal: one decision row, decider llm/hal (not
   rule), fallback_reason null, action task:brew executed;
   brew job completes / drink +5 on fresh snap; NO
   all_actions_invalid or model_action_rejected row.
3. Break precondition (forbid barrels/plants, or no-Still
   save), same proposal: one failed task:brew row naming
   have/need shortage (or no still), still llm-credited,
   still no rule row.
4. Optional breadth (same stack): task:smelt_ore with
   ore_token and task:make_weapon with
   mat_token/product/item_subtype via the same route —
   proves kwargs forwarding live, not just brew.
5. Record decision ids + drink before/after; flip G6 only
   on 2+3.

Precondition save: a fort with a Still, >=1 brewable plant stack, >=1 empty barrel, drink low.
