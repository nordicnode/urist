# INTEGRATION-VG25 — build_trap / build_lever probed TRAPCOMP, not TRAPPARTS

Gap VG-25 (filed 2026-11-30, OPEN in the gap register). Branch
`vg25-trapcomp-trapparts`, from `bf2ba44`. Offline-only track: no
daemon, no live tests, no RPC, no dfkit changes. The coordinator
gates this commit alone, merges, and live-proves after merge.

## 1. The bug

`build_trap` (and `build_lever` through it) probed
`probe_material.lua` with `item_type TRAPCOMP` for the
construction material (`src/dfagent_harness/actions.py:2191`
pre-fix; docstring ~2135: "The construction material is a
MECHANISM (item type TRAPCOMP)"). A mechanism is
`df.item_type.TRAPPARTS`, not TRAPCOMP — TRAPCOMP is the
trap-COMPONENT type (weapon-trap parts). The link path
(`levers.py`, `traps.py`, `link_lever`) already used TRAPPARTS
correctly; only the build path had it wrong. The wiring
track's offline tests mocked the probe with a TRAPCOMP entry
in the fake, so they never caught it.

Proven live by the coordinator during the wiring live proof
(P5, scratch fort, 2026-11-30): `build_lever` at (96,90,50)
failed precondition "no mechanism in stock to build a trap"
while mechanisms existed — `probe_material` TRAPCOMP returned
total 0 / accessible 0; TRAPPARTS returned total 6 /
accessible 3 (the 3 free mechanisms, mat 0/162).

The error message was stale on a second count: "(the
make_mechanism job is not wired yet; its exact job type is
UNVERIFIED and must be settled live, never guessed)". The job
type WAS settled live — `ConstructMechanisms`, job type 141;
the coordinator's probe made 3 mechanisms with it on
2026-11-30. What is still unwired is the harness JOB SPEC for
making mechanisms (gap VG-20, true).

## 2. The fix (and why it is shaped this way)

The trap type's real construction input was read off DFHack's
`buildings.lua` `trap_inputs` table (summarised in
`docs/MECHANISMS_AND_SIEGE.md` §10.2 and
`docs/ADVANCED_MECHANICS.md` §4), NOT hardcoded blindly:

| trap_inputs entry | Construction input |
|---|---|
| StoneFallTrap | 1 mechanism (stone is loaded later, `LoadStoneTrap`) |
| WeaponTrap | 1 mechanism + 1 weapon (`ANY_WEAPON`) |
| CageTrap | 1 mechanism (cage is loaded later, `LoadCageTrap`) |
| Lever | 1 mechanism |
| PressurePlate | 1 mechanism |
| Upright spear/spike | NOT a Trap building (`building_type.Weapon`); never reaches the probe — `build_trap` already refuses it |

Every buildable trap type takes exactly 1 mechanism as a
construction input, so the mechanism probe is TRAPPARTS for
all of them — but it is expressed as a per-type table, not a
bare string, so a type whose input ever differs has one place
to change:

- `src/dfagent_harness/actions.py` — new
  `_TRAP_MECHANISM_ITEM_TYPE` (`stonefall` / `weapon` /
  `cage` / `lever` → `"TRAPPARTS"`), cited to the
  `trap_inputs` table and VG-25. `build_trap` resolves the
  probe item type from the table (unknown type → precondition
  `_Fail` naming the `trap_inputs` table, never a `KeyError`)
  and probes `probe_material.lua` with it. The `mat_type` /
  `mat_index` the probe returns still feed `act_build.lua`
  as the single material filter for `constructBuilding`,
  unchanged.
- Same file — `build_trap` docstring corrected (TRAPPARTS,
  live evidence, `trap_inputs` citation) and the
  make-mechanism paragraph corrected to the true state: job
  type `ConstructMechanisms` 141 verified live 2026-11-30,
  harness job spec still unwired per VG-20.
- Same file — the no-mechanism precondition now reads:
  "no mechanism in stock to build a trap — make one first
  at a Mechanic's workshop (ConstructMechanisms, job type
  141, verified live 2026-11-30; the harness make_mechanism
  job spec is still unwired, gap VG-20)". No "UNVERIFIED"
  remains in `actions.py`.
- `src/dfagent_harness/catalog.py` — `build_trap`
  constraint (was "(TRAPCOMP)") and `build_lever`
  constraint (was "(TRAPCOMP, trap_inputs[Lever])") now say
  TRAPPARTS; both name the VG-20 spec gap and the verified
  141 job type.
- `tests/test_actions.py` — the `TestBuildTrap` /
  `TestBuildLever` fixtures now stock TRAPPARTS (the old
  TRAPCOMP entries were the mock that hid the bug).
- `tests/test_catalog.py` — new test asserting both trap
  catalog entries name TRAPPARTS and never TRAPCOMP.

### What was deliberately NOT changed

- `src/dfagent_harness/valuation.py:180` (`"TRAPCOMP": 10`)
  is a price-table row for a real item type, not a mechanism
  claim — left alone.
- `docs/MECHANISMS_AND_SIEGE.md:1136` lists TRAPCOMP among
  the siege item types collectable in `stocks.lua` — a
  correct enumeration, not a mechanism claim — left alone.
- No other TRAPCOMP-as-mechanism claim exists in `src/` or
  `docs/` (whole-tree grep; remaining hits are the new
  bug-history comments in `actions.py` explaining VG-25).
- `traps.py` / `levers.py` already use TRAPPARTS for the
  link path — untouched.
- WeaponTrap's second construction input (1 weapon) is NOT
  probed: the probe covers the mechanism, the single
  material filter `act_build.lua` passes to
  `constructBuilding`, and the payload is not loaded by this
  action (pre-existing contract, unchanged). A weapon trap
  with a mechanism but no weapon in stock may therefore
  still fail at the ConstructBuilding job stage rather than
  at precondition — flagged here, not fixed here; the live
  proof of a weapon-trap build should watch for it.

### Pre-push self-review (author as critic)

Re-read the full diff before committing: no function takes
new untrusted input (the probe item type comes from the
per-type table, keyed by the already-validated `trap_type`;
the unknown-type branch fails precondition, never
`KeyError`); no error path changed its outcome class
(precondition stays precondition, transport stays
transport); no duplicated blocks; no stale comments — one
wording slip found and fixed ("the table below" → the table
sits above `build_trap`). No new public endpoint. Verdict:
no issues.

## 3. Offline verification

Worktree `.venv` is a symlink to the main repo's
`.venv` (gitignored, not committed) — the worktree ships
no venv of its own.

- Targeted (new + affected classes):
  `.venv/bin/python -m pytest tests/test_actions.py::TestBuildTrap tests/test_actions.py::TestBuildLever "tests/test_catalog.py::TestCatalogOffline::test_trap_catalog_names_trapparts_not_trapcomp" -q`
  → **14 passed**.
- Full offline suite, exact AGENTS.md invocation:
  `.venv/bin/python -m pytest tests/ -q --ignore-glob='tests/*_live.py' -k "not TestBriefingsLive and not TestCatalogLive and not TestDiagnoseLive and not TestSitesLive and not TestTasksLive and not TestWikiLive"`
  → **2960 passed, 2 skipped, 13 deselected, 394 subtests
  passed in 184.20s**.
- Ruff: `.venv/bin/python -m ruff check src tests scripts`
  → **All checks passed!** (ruff 0.17.6).

### New tests (5)

- `TestBuildTrap.test_trap_probes_trapparts_not_trapcomp` —
  stonefall build with a decoy TRAPCOMP entry (accessible
  0) succeeds and asserts the only `probe_material.lua`
  call used `item_type TRAPPARTS`.
- `TestBuildTrap.test_trap_weapon_probes_trapparts` — a
  weapon trap (the defensive type whose `trap_inputs`
  entry carries a second input) probes TRAPPARTS too.
- `TestBuildTrap.test_trap_no_mechanism_names_verified_job_type`
  — with 0 accessible mechanisms the failure names
  `ConstructMechanisms`, `141`, `VG-20`, and contains no
  "UNVERIFIED".
- `TestBuildLever.test_lever_probes_trapparts_not_trapcomp`
  — the live failure shape: lever build with a decoy
  TRAPCOMP entry succeeds and probes TRAPPARTS.
- `TestCatalogOffline.test_trap_catalog_names_trapparts_not_trapcomp`
  — both trap catalog entries name TRAPPARTS, never
  TRAPCOMP.

### Fail-without-fix

Reverted only the probe item type (`_TRAP_MECHANISM_ITEM_TYPE`
values TRAPPARTS → TRAPCOMP) and re-ran the 4 new action
tests: **3 failed, 1 passed**. The 3 probe tests failed
with the exact live failure ("no mechanism in stock to
build a trap — make one first at a Mechanic's workshop
(ConstructMechanisms, job type 141, verified live
2026-11-30; …)"); the error-message test still passed, as
expected — the revert touched only the probe, not the
message. Fix restored afterwards (`git diff` re-verified);
the 14 targeted tests pass again.

## 4. Live-proof bar for the coordinator (after merge)

Do NOT close VG-25 on the offline suite. Re-run the wiring
live proof P5 on the scratch fort, per
`~/workspace/goals/dwarf-fortress-0-47-05-autonomous-play-harness/hidden_files/lever-wiring-proof-plan.md`
§4 (P5) — with the P4 deviation in force (no fresh door;
the fresh lever links to the EXISTING door 9):

- **P5:** `actions.act(client, "build_lever", pos=(96,90,50))`
  via the harness action (paused + window, scratch fort,
  RPC 5001). Must succeed: a lever building id is
  returned, it re-reads as Trap/Lever, and TRAPPARTS
  accessible drops 3 → 2 (the build consumed one
  mechanism). This is the step that failed before the fix.
- **P6:** `link_lever` (fresh lever → door 9, the 2
  remaining free mechanism ids, re-read live before
  linking). Wait for the mechanic to complete the
  `LinkBuildingToTrigger` job; `verify_link_readback`
  (`probe_link.lua`) must show linked:true, all 4 checks.
  The readback should show door 9 linked to TWO levers (8
  and the fresh one).
- **P7:** `pull_lever` (fresh lever, purpose "wiring live
  proof"). Door 9 closed→open (verify via `door_state.lua`:
  `door_flags.closed` False). Second-pull refusal: call
  `pull_lever` again while the first PullLever job is
  pending → expect ok:False / refused (record the reason).
  Pull again after the first completes → door open→closed.
  Pulls are sequential, never simultaneous (door 9 is also
  linked to lever 8).

Abort rules, drink-0 windows, and the P8 quicksave are the
plan's own (§§3, 5, 4-P8) — follow them, do not improvise.
VG-20 (make-mechanism job spec) stays OPEN regardless of
this proof; VG-25 closes only when P5 passes live.

## 5. What could NOT be verified offline

- The live proof above (P5–P7): no game, no daemon, no RPC
  on this track by design. The offline tests prove the probe
  asks for the right item type; only the live game proves
  the build consumes a mechanism and places a Lever.
- The `trap_inputs` table itself was read from the repo
  docs' transcription of DFHack's `buildings.lua:298-338`
  (`MECHANISMS_AND_SIEGE.md` §10.2), not from a live DFHack
  — the coordinator's live probe numbers (TRAPCOMP 0/0,
  TRAPPARTS 6/3) are the independent confirmation that the
  mechanism item type is TRAPPARTS.
- The weapon-trap second-input caveat (§2, "deliberately
  NOT changed"): unprobed offline and unproven live.
