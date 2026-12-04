# INTEGRATION — Lever wiring (planner wiring for LEVER-1)

Track: `lever-wiring`, from `81ce07a` ("README: lever linking proven
live on the scratch fort"). This is the §6 follow-up to
`docs/integrations/INTEGRATION-LEVER1.md`: the probe PASSED 2026-11-30
(scratch fort Udibendok, region5 — LinkBuildingToTrigger job 1301
linked lever 8 to door 9 with mechanisms #6624/#6632, link read back
complete, two pulls moved the door closed→open→closed), so the wiring
is no longer blocked on the probe. The route is the real
LinkBuildingToTrigger job, worked by a mechanic; `fake_linking` is
still only the read-back spec, never a construction route.

Offline only. No live game, daemon, RPC, or scenario gens touched.
No dfkit changes. The worktree has no `.venv`; tests ran with the main
checkout's venv (`~/workspace/df-agent-harness/.venv/bin/python`),
which works because the tests insert the worktree's own `src` on
`sys.path` — the code under test is this worktree's.

## What changed, per §6 item

### 1. Read-back — `src/dfagent_harness/lua/buildings.lua`

For Trap buildings, best-effort (`dfh_try`, omit when unavailable):

- `trap_type` — `b:getSubtype()` through `df.trap_type`
  (live-verified: lever 8 read Trap/Lever).
- `state` — `b.state` (0/1).
- `linked_mechanisms` — follows `lever.rb` `lever_descr`: each linked
  mechanism's `BUILDING_HOLDER` general ref names the target building;
  target type from `df.building_type[tgt:getType()]`; gate state when
  the target responds to `gate_flags` (`closed`/`opened`, plus
  `closing`/`opening` with `tgt.timer`, guarded by `dfh_try`).
  Entries without a resolvable holder ref are omitted, because
  `levers.linked_targets` raises ValueError on an entry with no
  `target_id`. Entry shape: `{item_id, target_id, target_type?,
  target_state?}`.

`levers.describe_lever` tolerates the buildings.lua shape: `jobs` may
be a list of `{"type": ...}` records (probe_link.lua) or a job COUNT
(buildings.lua). A count cannot say whether a PullLever job is among
them, so `pending_pull` stays False and the count is named in
`unknown` — the pull action checks the jobs section itself instead.

### 2. Build — lever build action

`act_build.lua` already had the type-aware Trap lookup (`df.trap_type`
for Trap, landed in the R2-13 wiring) — nothing to change there.
`build_trap` gains a `"lever"` case (`params = {"subtype": "Lever"}`; a
lever is not a placement trap type, so no `design_trap` entry), plus a
trap_type verification when the re-read record carries it, plus a
success-reason suffix that is empty for levers (no payload). New thin
wrapper `build_lever(client, pos, ...)` calls
`build_trap(client, "lever", pos, ...)` and re-wraps the result with
`action="build_lever"` — one placement path, not a ~130-line copy.
Cost: exactly 1 mechanism in stock (`trap_inputs[Lever]`).

### 3. Pull — `actions.py` JOB_SPECS

`JOB_SPECS["pull_lever"] = {"job_type": 149, "reaction_name": None,
"skill": None}` — 149 is the LIVE-verified PullLever id (the fixture
agrees since its 2026-12-04 re-derivation; it used to say 147,
gap VG-19's fixture half); `skill` is None because PullLever has no
`df.job_skill` (the fixture's `job_skills` has no LEVER/PULL entry);
`PULL_LEVER` is a real fixture `unit_labor`. `queue_job` already
supports the holder ref: `act_job.lua` adds a
`GeneralRefBuildingHolderst` ref to every job it creates. Added a
`do_now` passthrough: `queue_job(..., do_now=False)` → `act_job.lua`
PARAMS → `if PARAMS.do_now then job.flags.do_now = true end`.

New `pull_lever(client, lever_id, purpose=None, confirmed=False,
priority=False, timeout=30.0)`: gates via `levers.plan_pull` against
the live lever record (ValueError → `_Fail("precondition")`, refuses
when `plan["ok"]` is False, appending `decision` to the reason);
checks the jobs section for an existing PullLever job at the lever's
center (the buildings record carries a job COUNT, not types); then
`queue_job(..., "pull_lever", count=1, do_now=priority)` and re-wraps
with `action="pull_lever"`, detail carrying `lever_id`, `priority`,
`warnings`. `plan_pull`'s `wiring_needed` is now `[]` (the wiring
exists).

Knock-ons: `materials.JOB_MATERIALS["pull_lever"] = []`;
`suspended_job._JOB_LABOR[("PullLever", None)] = "PULL_LEVER"` and
`_JOB_MATERIALS[("PullLever", None)] = []`.

### 4. Link — `levers.py` / `traps.py` / `actions.py`

Probe PASSED, so `plan_link` is flipped from blocked to the
job-creation step. `LINK_JOB_TYPE_ID` 146 → **148** with a comment
citing the live verification and the fixture drift (VG-19); the
`LINK_JOB_ROUTE` evidence/status is rewritten to PROVEN live
2026-11-30 (job 1301, lever 8, door 9, mechanisms #6624/#6632).
`link_job_spec` docstring id 146 → 148.

`levers.plan_link(lever, targets, mechanism_ids=None)`:

- Without `mechanism_ids`: ok=False with one blocked step per target,
  reason naming the missing free mechanism ids. "Blocked until the
  probe passes" is gone and is not named anywhere in the plan.
- With `mechanism_ids` (flat list, 2 per target in target order,
  [lever-end, target-end]): validates (list, exact length 2×targets,
  ints, all distinct — malformed raises ValueError) and returns ok=True
  with one `link_lever` step per target carrying `kwargs {lever_id,
  target_id, mechanism_ids}`, `blocked: False`, `spec` =
  `link_job_spec(...)`, `detail`, `mechanisms_needed`, `labor:
  MECHANIC`. Top-level return keeps `route`, `readback_spec`,
  `notes`, `mechanisms_needed`; the ok case has no `reason`/`fix` keys.

The items section carries only by-type counts, no per-item ids, so
`plan_link` cannot pick free mechanisms itself — the caller/model
must supply them (as the probe did).

`traps.plan_link` is mirrored (same mechanism_ids validation inline;
traps.py is pure with no harness imports, so no `link_job_spec`
embedding — the step carries `detail` + `note` instead of `spec`;
keeps its `refused`/`notes` shape).

New `link_lever(client, lever_id, target_id, mechanism_ids,
timeout=30.0)`: reads buildings, gates via
`levers.plan_link(lever, [target], mechanism_ids=...)` (refuses when
not ok, reason + fix), runs `act_link_lever.lua`, verifies the
returned job id is an int ≥ 0 present in the jobs section re-read
(with before/after job counts). `act_link_lever.lua` header
"UNVERIFIED until the probe passes" updated to PROVEN live
2026-11-30.

### 5. Planner — enforcement point is the action functions

`actions.pull_lever` / `actions.link_lever` call `plan_pull` /
`plan_link` — that is the single choke point for model-proposed
actions (HTTP route `server/routes_actions.py` `_dispatch_action` →
`act()`; rule-based `planner.tick` also funnels through `act()`).
`planner.decide()` has no lever rules and none were added: the
rule-based planner does not propose pulls/links; the model does via
the HTTP action route. The snapshot Lever section is realized through
item 6. No edits to `planner.py` or `daemon.py` logic (one daemon.py
comment updated — see below).

### 6. Assembler — `assembler.py`

New `_levers(state)` mirroring `_military`: calls
`levers.lever_snapshot_lines(state)`; ValueError/TypeError →
`("Levers: unavailable (...).", "unavailable")`; no lines →
`("Levers: none built yet.", "no levers")`; else joined lines, short
= first line. Registered in `assemble()` as the `levers` section after
`military` (cap 75, same cut shape).

### 7. Fixture — `tests/fixtures/runtime-enums-0.47.05-r8.json`

Added `"trap_type": ["Lever"]` (3-line diff, no reformatting). ONLY
Lever = 0 — no other trap types; the upright spear/spike
`df.trap_type` name is explicitly UNVERIFIED (see Open notes).

## Also changed

- `catalog.py`: NOTES entries for `build_lever`, `pull_lever`,
  `link_lever` (params/about/constraints/example); the stale
  `build_trap` constraint "there is no DFHack link-lever API" now
  points at `link_lever`.
- `postcondition.py`: `_check_build_lever` (mirror of
  `_check_build_trap`, predicate also requires trap_type in (None,
  "Lever")), `_check_pull_lever` / `_check_link_lever` (count jobs by
  TYPE NAME "PullLever"/"LinkBuildingToTrigger" via `_job_list`,
  delta ≥ 1 → pass — deliberately not the numeric id, to avoid a
  second VG-19), plus `_CHECKS` entries.
- Stale pre-probe text corrected (probe cited in each):
  `docs/MECHANISMS_AND_SIEGE.md` §6.4 ("Whether the game accepts a
  directly created link job... is UNVERIFIED" → PROVEN; "The link
  stays blocked until a real route is proven" → a real route is now
  proven); `docs/LEVERS.md` link-route section ("not live-proven" /
  "UNVERIFIED: the harness has never created this job" → PROVEN);
  `README.md` ("planner wiring is the follow-up; linking through the
  planner stays blocked until it lands" → wiring in place, live proof
  still owed).
- Stale "read-back lands" language corrected wherever the read-back
  now exists: `levers.py` (module + `describe_lever` docstrings,
  `plan_pull`/`plan_link` identity-unverified reason/fix — now "this
  building record carries no trap_type" / "re-observe the fort"),
  `traps.py` (module + `arming_state` docstrings/details, `plan_link`
  identity-unverified reason/fix, trap-target refusal fix,
  `plan_trap` verify note), `daemon.py` (trap-sweep comment: trap_type
  is emitted but loaded/jammed/contents/prisoner are not, so
  `arming_state` still returns "unknown").
- `tests/test_actions.py` FakeGame/FakeClient: `act_link_lever.lua`
  branch (records a `LinkBuildingToTrigger` job, job_type 148) +
  routing entry; mock `act_build.lua` stores `trap_type` from
  params `subtype` for Trap builds (mirrors real buildings.lua);
  **the mock router now matches the helper's header line (the line
  after PARAMS) instead of a bare substring** — `act_link_lever.lua`'s
  comments mention "-- act_job.lua", so substring matching misrouted
  a link call to the act_job branch (KeyError on `building_id`).
  This was caught by the new `TestLinkLever` and fixed in the mock,
  not in the real Lua.

## Boundary — LINK_JOB_TYPE_ID (levers.py:174)

Fixed ONLY this constant (146 → 148) and the `link_job_spec`
docstring line, citing the live verification. The fixture was NOT
regenerated and no other fixture-derived job_type constant was
audited — that is gap VG-19, which stays open. Other code paths
touched that emit a fixture-derived job_type id:

- `actions.py` `JOB_SPECS["pull_lever"]` emits **149** (live-verified
  PullLever; the fixture agrees since its 2026-12-04 re-derivation
  — it used to say 147, same VG-19 drift: the fixture's
  `job_types[147]` was "PullLever" and `job_types[149]` was
  "ExtractFromPlants"; now [147] is "CastSpell", [149] is
  "PullLever", [151] is "ExtractFromPlants").
- `postcondition.py` lever-job checks deliberately match by TYPE NAME
  ("PullLever"/"LinkBuildingToTrigger"), not by numeric id, so they
  do not depend on the drifted fixture.
- `suspended_job.py` tables are keyed by type NAME, not id; the
  grounding tests map 149 → "PullLever" explicitly (see Tests).

## Offline verification

Exact AGENTS.md invocation (main venv, worktree):

```
.venv/bin/python -m pytest tests/ -q --ignore-glob='tests/*_live.py' \
  -k "not TestBriefingsLive and not TestCatalogLive and not \
  TestDiagnoseLive and not TestSitesLive and not TestTasksLive and \
  not TestWikiLive"
```

- Baseline (81ce07a, before this track): **2903 passed, 2 skipped,
  13 deselected, 394 subtests passed** (169.59 s).
- After this track: **2947 passed, 2 skipped, 13 deselected, 394
  subtests passed** (165.48 s) — **+44 net new tests, 0 failures**.
- `ruff check src tests scripts`: **clean** ("All checks passed!").

New tests (44): `test_levers.py` +14 (TestBuildingsLuaTrapFields 6
source assertions, TestFixtureTrapType 2, TestPlanLink +4 net,
TestDescribeLever +2 int-jobs tolerance); `test_traps.py` +1 net
(link route proven with mechanisms + missing-ids refusal);
`test_actions.py` +16 (TestBuildLever 3, TestPullLever 7,
TestLinkLever 5, act_job.lua do_now source assertion 1);
`test_assembler.py` +2 (levers section renders one lever / no
levers); `test_postcondition.py` +11 (TestBuildLever 4,
TestPullLever 4, TestLinkLever 3). Updated, not new:
`test_suspended_job.py` labor/materials agreement tests (149 →
"PullLever", skill-None handling); `test_postcondition.py`
TestCoverage ACTION_KWARGS entries for the three new actions.

No Lua runtime exists offline (no lupa, no `lua` binary), so the
Lua helpers are guarded by source assertions on the established seam
(as the rtti track does for `act_job.lua`) — stated honestly, not
claimed as executed.

## Fail-without-fix evidence

Each revert was done by restoring the HEAD (81ce07a) version of the
file (or the single constant), running the named tests, then
restoring the fix and re-running the affected files (500 passed
after all restores):

| Revert | Tests run | Result with old code |
|---|---|---|
| `LINK_JOB_TYPE_ID` 148 → 146 | TestLinkJobSpec, TestPlanLink route/step, TestLinkLever link | 3 failed, 3 passed |
| Old `plan_link` (blocked, no `mechanism_ids`) | TestPlanLink + test_traps | 6 failed, 61 passed |
| Old `buildings.lua` (no Trap fields) | TestBuildingsLuaTrapFields | 5 failed, 1 passed (the `_rtti_classname` guard passes on old code too — it guards a different change) |
| Old `act_job.lua` (no do_now) | do_now source assertion + pull priority | 1 failed (source assertion), 1 passed (Python passthrough — it tests the Python side, the Lua guard is the regression test) |
| Old fixture (no `trap_type`) | TestFixtureTrapType | 2 failed |

## Live-proof bar (coordinator, after merge, scratch fort)

The wiring itself still owes its live proof — the probe proved the
JOB, not the harness actions. On the scratch fort (Udibendok,
region5), in order:

1. **Snapshot Trap read-back**: build a lever (or use lever 8), take
   a snapshot, confirm the Lever section shows it: trap_type Lever,
   state 0/1, `linked_mechanisms` with target id/type/state for the
   linked door (9), and no `unknown` for those fields. This proves
   `buildings.lua` §6.1 end to end (the read-back was source-asserted
   only, never executed live).
2. **`link_lever` action**: link a fresh lever to a fresh door with
   two free mechanism ids from the items section; confirm the
   LinkBuildingToTrigger job appears, a mechanic works it, and
   `verify_link_readback` returns linked:true (same bar as the
   probe, but driven through the harness action + `plan_link`, not
   the probe scripts).
3. **`pull_lever` action**: pull the linked lever through the harness
   action; confirm the PullLever job is queued with the holder ref,
   a dwarf pulls it, and the door moves closed→open; pull again,
   confirm open→closed. Also confirm the refusals: a second pull
   while one is pending is refused, and a pull of a lever linked to
   a one-shot device without `confirmed=True` is refused.
4. **`build_lever` action**: build a lever through the harness
   action; confirm 1 mechanism is consumed and the placed building
   re-reads as Trap/Lever.

## Open notes

- **VG-19 (stays open)**: the fixture's `job_types` list diverges
  from the live enum — live 148=LinkBuildingToTrigger / 149=PullLever,
  fixture 146/147. This track fixes the two constants it touches
  (LINK_JOB_TYPE_ID 148, pull_lever 149) and flags the drift; it does
  not regenerate the fixture or audit other fixture-derived ids.
- **Upright spear/spike `df.trap_type` name UNVERIFIED**: not in the
  fixture, `build_trap` still refuses `upright_spear`. Only
  spear-type traps and flood control genuinely need a lever link.
- **Diary mappings**: `build_lever` / `pull_lever` / `link_lever`
  have no `diary_decision_text` mapping in `scripts/m1_driver.py` —
  deliberately skipped for parity (`build_trap` has none either).
  Model lever pulls/links/builds get no diary phrase yet.
- **`describe_lever` pending_pull unknown on count records**: when
  the buildings record carries a job count (not types), a pending
  pull is unknown, never claimed; `pull_lever` covers it with its
  own jobs-section check.
- **Loaded/jammed/contents/prisoner still unread**: `buildings.lua`
  emits trap_type/state/linked_mechanisms only; `arming_state`
  still returns "unknown" for the arming detail, and the daemon trap
  sweep still journals nothing.
- **Planner**: no `planner.decide()` lever rules were added (the
  rule-based planner does not propose pulls/links); enforcement is
  in the action functions, the single choke point for model-proposed
  actions.
- **Pre-push self-review gate** (this track, logged here): re-read
  the full diff as a critic. Findings, all fixed in this commit:
  (1) assembler `_levers` docstring said "a lever whose read-back
  has not landed" — reworded to "a lever record that lacks a field";
  (2) `pull_lever` skipped its pending-pull jobs check when the
  lever center was a tuple, not a list — now accepts both;
  (3) `queue_job` docstring still said "workshop job" — reworded to
  "a job"; (4) `describe_lever` treated a bool `jobs` field as a
  count — now excludes bool. No duplicated blocks, no stale
  comments/docs found beyond those fixed; every new public action
  has an offline test (actions, catalog, postcondition, assembler).
