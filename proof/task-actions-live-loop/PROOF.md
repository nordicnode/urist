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

## Live proof — run 2026-12-12 (track/task-live-proof, main c5b630f)

**PASS, full G6 bar: llm-credited task:brew executed live with
drink rising and no rule fallback, plus the
broken-precondition twin naming have/need.** Scratch stack
Xvfb :98 / RPC 5001 / HTTP 8770, state
`~/.config/df-agent-harness-scratch-task-20261212`, stack.json
recorded there (daemon 15113 at teardown, DF 13960, Xvfb
13751). Main fort Zokunthob never touched (:99/5000/8766,
DF 7350 / daemon 13260 throughout). Fort: clean base
125-04-01 copied to `task-clean-20261212` in the scratch DF
tree, loaded paused tick 101323, drink 38, 7 citizens,
PROBE-OK df=v0.47.05 dfhack=0.47.05-r8. The clean base has
no Still: built via harness action API (`build_workshop`
still at 97,104,175 -> Still #8 stage 3). Baseline fresh
snapshot tick 102680: drink 33, brewable 3 stacks (12
plants), empty barrels 3.

### Evidence (journal decisions, scratch journal.db)

1. HAL/external route (deterministic): single proposal
   `task:brew {count:1}` -> decision 2, decider `hal`,
   fallback_reason null, executed ok, "brew x1 completed on
   building #8" (28.2 s). Drink 33 -> 43 (+10: one 2-plant
   stack at 5 drink/plant), brewable 3 -> 2 stacks, empty
   barrels 3 -> 2. No all_actions_invalid /
   model_action_rejected event. (Decision 1 was a safety-net
   ui:appoint_noble addition, failed "no Dwarf Fortress
   window found on display :98" — not a fallback for the
   proposal; see note below.)
2. Broken-precondition twin, pre-fix: both empty barrels
   forbidden (DFHack setup, scratch only; barrel ids
   1017/1018). Stocks still read empty barrels 2 — root
   cause below. Same proposal -> decision 3, hal, fallback
   null, failed: brew queued then cancelled by the game
   ("cancels Brew drink from plant: Needs empty ...")
   instead of failing fast with have/need.
3. Twin post-fix: fresh snapshot empty barrels 0, BLOCKED
   brew "need 1 empty barrel, have 0". Same proposal ->
   decision 11, hal, fallback null, failed:
   "cannot brew: material shortage — need 1 empty barrel,
   have 0 — queue make_barrel at the carpenter #7 ...".
   (Decision 4 in between was a backoff suppression of the
   identical proposal 67 s after decision 3; decisions 5-10
   were one rule tick, no_hal_decision, when a pause landed
   after the next tick had started at planner_interval 10 s
   — interval raised to 60 s for the rerun.)
4. LLM route (real model): decider=llm, loop resumed one
   tick at tick 110074 (drink 42, brewable 2 stacks/10
   plants, empty barrels 2). Decision 14:
   `task:brew {count:2}`, decider `llm:qwen4-35b-a3b`,
   fallback_reason null, executed ok, "brew x2 completed
   on building #8" (46.5 s); model reason named the exact
   precondition arithmetic. Drink 42 -> 92 (+50: two
   5-plant stacks), brewable 2 -> 0 stacks. Decision 15
   designate_gather also llm-credited executed; decision 13
   safety-net appoint_noble deferred (budget cap). No rule
   fallback row for either proposal.

Optional breadth (smelt_ore / make_weapon kwargs) NOT run:
both need an appointed manager, and ui:appoint_noble fails
on this headless scratch ("no Dwarf Fortress window found
on display :98", decisions 1/12) — no manager, no
smelter/forge, no stone on the clean base. Kwargs forwarding
is proven live for count (1 and 2 above); token kwargs stay
offline-proven only. The appoint_noble headless failure is
recorded, not fixed here (outside G6).

### Root cause fixed (with test)

stocks.lua `empty_barrels` counted forbidden barrels as
brewable capacity (brewable plants and well components
already excluded forbidden). A brew against forbidden-only
barrels queued a doomed job and cancelled in-game instead
of failing fast naming have/need — and every brew
availability number (snapshot BLOCKED line, planner,
task check) overstated capacity. Fix: `empty_barrels`
counts only non-forbidden empty barrels. Pin:
`test_brewable_stacks.py::test_empty_barrels_exclude_forbidden`
(static lua pin, same style as the brewable-stack pins;
execution proof is the twin above, pre/post).

### Gate

- Focused: test_brewable_stacks 18 passed. Ruff clean
  (CI invocation `ruff check src scripts tests`).
- Full offline suite (exact AGENTS.md invocation): 8362
  passed, 2 skipped, 8 failed — all 8
  test_install_supervisor Step2 (known worktree artifact,
  same 8 as burial/wells live proofs; pass in main
  checkout). Coordinator merged-tree run is authoritative.
- Teardown: daemon 15113 stopped, DF 13960 SIGKILLed,
  Xvfb 13751 SIGTERM/exited; teardown rc 0, check rc 0,
  ports 5001/8770 free, display :98 gone. Stack file:
  `~/.config/df-agent-harness-scratch-task-20261212/stack.json`.

G6 closable on this evidence (llm + hal executed rows,
broken-precondition have/need row, no rule fallback).
Register flip is the coordinator's.
