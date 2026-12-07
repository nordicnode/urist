# Proof — planner-map-name-suspend

Branch `track/planner-map-name-suspend`. Base `origin/main` `85d6bf4`
at work start; rebased onto `3010fcb` before push (upstream moved
only in `HANDOVER.md` — no code, no map-shape change; see
Concurrency below).

## The fix

`Planner._finish_action` (`src/dfagent_harness/planner.py`, map block)
read `_unit = d.kwargs.get("unit")` and recorded only int units. A
model-issued `suspend_job`/`resume_job` by dwarf NAME carries a
string there, so it recorded nothing — even though the action had
already resolved the name to its int id (fresh units read,
`_find_citizen`) and carried the resolved id in
`result.detail["unit"]` (plus `"unit_name"`).

Fix (shape (a) from the brief): before the `isinstance(_unit, int)`
gate, take the resolved id from the action's own detail when it is
a valid int. One site, both maps (eat `unit -> job`, construction
`unit -> SET`), both actions (suspend records, resume clears). The
`effective_ok` and `already_gone` guards are untouched and still
gate the block. `d.kwargs` itself is NOT mutated — the map is the
only consumer that needs the resolved id, and the journal row keeps
faithfully recording what the decision said (the detail, with the
resolved id, is persisted with the row).

Why this shape, not validation-time resolution (b): the action's
detail is authoritative — it is the unit the action actually
verified (VG-26: still on the job, on suspend) and suspended /
resumed for. A second name lookup at validation time could disagree
with the action's resolution (TOCTOU); taking the id from the
detail cannot record against a different unit than the action acted
on. An ambiguous name is the action's resolution to own
(`_find_citizen`: first exact-name match); the map follows the
action, it does not add a second opinion.

No rebuild change: `rebuild_eat_suspended` replays only the eat
rule's own rows (`needs:eat-suspend:` / `needs:eat-resume:` keys,
int units) — model rows are excluded by goal key by design, so a
name-issued model suspend was never rebuildable and still is not;
the construction map has no rebuild (per-run by design). The fix
is about the live map telling the truth; restart fidelity for
model suspends is unchanged from before, by design.

## Offline verification

Exact AGENTS.md invocation, from the worktree:

```
.venv/bin/python -m pytest tests/ -q --ignore-glob='tests/*_live.py' \
  -k "not TestBriefingsLive and not TestCatalogLive and not TestDiagnoseLive \
  and not TestSitesLive and not TestTasksLive and not TestWikiLive"
```

Result: **7394 passed, 2 skipped, 13 deselected, 1629 subtests
passed in 236.36s**. Baseline at the merge before this work was
7387 passed — the +7 is exactly the new tests below.

`ruff check src scripts tests`: **All checks passed!**

### New tests (7, `tests/test_planner.py`)

`PlannerEatSuspensionTests` (5) and
`PlannerConstructionSuspensionTests` (2), driving `_finish_action`
directly — the rules emit int units, so only a model-issued
decision (a name in kwargs) reaches the recording site this way.
Fixtures are the live-grounded values those classes already use
(citizen #15196 Edëm Ulzesttulon, job #5754 PickupEquipment):

- `test_name_suspend_records_resolved_unit_in_eat_map` — name
  suspend, detail `unit: 15196` → `_eat_suspended == {15196: 5754}`
- `test_name_resume_clears_resolved_unit_in_eat_map` — name resume
  clears it to `{}`
- `test_name_already_gone_suspend_records_nothing` — `already_gone`
  detail still writes NO entry (stale-suspend guard rail)
- `test_name_failed_suspend_records_nothing` — ok=False (e.g. a
  name resolving to no citizen — the action fails closed) records
  nothing
- `test_name_suspend_without_resolved_unit_records_nothing` —
  non-dict (Mock) detail reads as no resolved unit; the string
  kwargs value stands and the gate skips recording
- `test_name_suspend_records_resolved_unit_in_construction_map` —
  `{15196: {5754}}`, eat map untouched
- `test_name_resume_discards_resolved_unit_in_construction_map` —
  `{15196: {5754, 5756}}` → `{15196: {5756}}` (VG-35 survivor)

Baseline check (fix stashed, tests kept): **4 fail, 3 pass** — the
two name-suspend records and the two name-resume clears fail on
baseline; the three guard-rail tests pass on both, as they should.
Fix restored after.

## Live verification (scratch fort only)

Scratch stack: DF tree
`/home/mikey/urist/scratch/planner-map-name-suspend/df`, save
`region2-00125-04-01` (the edem presuspend checkpoint), display
`:118`, RPC `5018`, HTTP `8802`, state dirs `state-baseline` /
`state-fixed`. DF pids across re-restores: 4015003, 4041866,
4057460; Xvfb `:118` pid 4014990. Live DF (`third_party/df_47_05`,
pid 3679658) and live daemon (8766) never touched.

GUARD 1 (paused after load) OK on every load. GUARD 2 FAILED on
every load (drink=7 < 10) — the checkpoint's drink is 7, not the
10 the edem track recorded; no impact on this proof (the game
stayed paused for the direct legs; no dwarf was at risk).

### Baseline leg — the bug, live, via the full HAL route

Scratch daemon from `origin/main` (baseline worktree), decider
`external` (see note below). Posted a HAL decision
(`hal_decider.py post`, typed `job_511`, unit name):

- Journal row 66, tick 218190: `suspend_job` ok=1, kwargs
  `{"job_id": 511, "unit": "Zasit Bistöklòr"}`,
  detail `{"job_id": 511, "job_type": "GatherPlants",
  "suspend": true, "unit": 1714,
  "unit_name": "Zasit Bistöklòr"}` — the action resolved the name
  and suspended the job for unit #1714.
- `planner.eat_suspended_jobs`: **0 before, 0 after.** The suspend
  landed in the game and never landed in the map. Bug reproduced
  live, through the same route HAL uses.

Baseline resume attempt: rejected at validation — job #511 was
gone by tick 221625 (event 188: "no job job_511 exists"). A
suspended gather is cancelled by the game once the dwarf abandons
it (~1100 ticks), so a gather round trip cannot complete through
the daemon loop on this fort (see "Full-route latency" below).

### Fixed leg — direct `_finish_action` + live-state probe

The brief blesses this shape explicitly. The action is the real
`act()` against the live game (name resolved from a fresh live
units read, flag written and verified on re-read); the recording
is the real `_finish_action`. The game stayed paused throughout,
so no job could finish mid-proof. Probe:
`proof/planner-map-name-suspend/direct_probe.py`, target picked
live: Mestthos Zassezuk (unit #5412), GatherPlants #332, tick
186823. Output (verbatim):

```
picked: Mestthos Zassezuk (unit #5412) job GatherPlants#332 at tick 186823
suspend: ok=True reason='job #332 (GatherPlants) suspended for unit #5412 (Mestthos Zassezuk)' detail={'job_id': 332, 'job_type': 'GatherPlants', 'suspend': True, 'unit': 5412, 'unit_name': 'Mestthos Zassezuk'}
eat map after name-suspend: {5412: 332}
resume: ok=True reason='job #332 (GatherPlants) resumed for unit #5412 (Mestthos Zassezuk)' detail={'job_id': 332, 'job_type': 'GatherPlants', 'suspend': False, 'unit': 5412, 'unit_name': 'Mestthos Zassezuk'}
eat map after name-resume: {}
construction map after name-suspend: {5412: {332}}
construction map after name-resume: {}
unknown-name suspend: ok=False reason="no citizen matching 'Nobody Here' — use the citizen's unit_<id> from the snapshot's Citizens section"
DIRECT-PROOF-OK
```

Live flag checks inside the probe: job #332's `suspend` flag read
True after the suspend, False after the resume. Negative control:
an unknown name fails closed (ok=False), maps untouched, flag
unwritten.

Baseline control for the same probe (run from the baseline
worktree against the same live dwarf/job): the suspend lands
ok=True with detail `unit: 5412`, but `eat map after name-suspend:
{}` — the probe's assertion fails exactly where the fix matters.
(The baseline probe died on that assert with job #332 left
suspended; it was resumed afterwards via `act()` — flag verified
False — so the scratch fort was left clean.)

### Full-route latency (why the fixed leg is direct, not daemon-loop)

Three fixed-leg HAL-route attempts failed on latency, not on code
— every picked job finished before its tick's decide:

- GatherPlants #340 (Mestthos): rejected at tick 2, "no job
  job_340 exists".
- StoreItemInBag #470 (äs Oslanlumash): rejected, "no job
  job_470 exists".
- CustomReaction #476 (Mestthos): rejected at tick 7 — tick 6
  alone took 144 s, so the post waited ~11000 game ticks.

A post waits ~one tick cycle (50–144 s wall, ~3000–11000 game
ticks at full speed) for its decide. An `FPS_CAP:10` experiment
in the scratch tree only slowed the game to ~2 ticks/s, which
made tick-bound waits stretch tick 2 past 4 minutes — abandoned,
`FPS_CAP` restored to 100. The direct route removes the wait,
not the mechanics; the baseline full-route leg already proves the
validator+inbox path delivers a name decision to `_finish_action`
with the resolved detail, and the fix touches only `_finish_action`.

### Notes for the next track on this fort

- A scratch daemon does NOT consult the HAL inbox unless
  `config.json` says `{"decider": "external"}` (default is
  `"rule"`). First baseline run posted fine but the decision sat
  unconsumed (`no_hal_decision` events); flipping the config fixed
  it.
- The validator requires typed job ids: post `"job_<n>"`, never a
  bare int (event: "Expected job_<id>, got bare 392"). Unit names
  pass through as-is (`("suspend_job"/"resume_job", "unit")` are
  in `NAME_OK_PARAMS`).
- The `post.py` helper builds the body from live snapshot ticks
  and picks a target in-process (`--pick`: long job on a fed
  dwarf, else youngest gather job) to shrink the pick→post gap.

## Concurrency

- `edem-chain-gap` (`8bddf0b`, local branch only, **unmerged** at
  final check 2026-12-06 ~21:00 PT) changes `_eat_suspended` to
  `unit -> SET`. This fix is orthogonal: the unit resolution sits
  *before* the map write, and the map-write lines are the only
  ones a rebase onto the SET shape touches. If it merges first,
  the coordinator's rebase is mechanical (resolution lines apply
  unchanged above the SET write).
- `origin/main` moved `85d6bf4` → `3010fcb` during this track
  (two HANDOVER-only commits); rebased onto `3010fcb`, no conflicts.

## Bounds (restated, not overclaimed)

- Resume direction self-heals (the survival rule re-fires an
  idempotent int resume); suspend self-heals via re-adoption. The
  live impact was a map that was wrong in the meantime, not a
  stuck dwarf — the fix makes the map tell the truth.
- The construction-map branch is proven live here only through
  the shared resolution code path (routing is by goal key); a
  model decision's derived goal key never carries the 1e2
  construction prefixes, so the construction branch is reachable
  live only via rule decisions (int units) — its name-issued
  coverage is the two unit tests above.

## Teardown

`teardown_scratch.py teardown --stack
/home/mikey/urist/scratch/planner-map-name-suspend/stack.json`:
daemon pid 4058682 already gone (stopped earlier via `dfh.py
stop`), DF pid 4066564 SIGKILLed, Xvfb pid 4014990 SIGTERM, exited.
`teardown_scratch.py check` exit **0** — stack
'planner-map-name-suspend' is DOWN, all PIDs gone, ports 5018 /
8802 free, `:118` socket gone. Live stack untouched (live DF pid
3679658, live daemon on 8766 never stopped).
