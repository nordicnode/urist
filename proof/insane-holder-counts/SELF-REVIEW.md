# SELF-REVIEW — insane holder counts

Pre-push self-review gate (standing rule): re-read the full
diff as a critic, not the author. Diff: 6 code/test files +
`docs/STRESS.md` + this proof directory, on branch
`track/insane-holder-counts` vs base 42ab806.

## What the diff does

- `src/dfagent_harness/stress.py`: relocated the
  `_INSANE_MOOD_IDS` / `_INSANE_MOOD_NAMES` / `_is_insane`
  block (identical code) to just above `dig_allowed`;
  `dig_allowed` skips insane miners; `dig_block_reason`
  names the mood (mood_name, else mood-id name, else
  "insane") when the worst holder is insane.
- `src/dfagent_harness/planner.py`: `and not
  _is_mood_insane(c)` in four `_holders` comprehensions
  (rule 1b, rule 1c, §11, forge).
- `src/dfagent_harness/slab.py`: new module-local
  `_INSANE_MOOD_IDS` / `_INSANE_MOOD_NAMES` / `_is_insane`
  (text-identical to the sibling track's merged block);
  `_has_labor` skips insane citizens; docstrings updated.
- `docs/STRESS.md`: §2.2 updated to the corrected
  `dig_allowed` contract.
- Tests: 27 new tests across `test_stress.py`,
  `test_planner.py`, `test_lp13_slab.py` (see PROOF.md).

## Critic's checks

**Untrusted input / types.** No new function takes
untrusted input (no model replies, HTTP bodies, or Lua
JSON touched). The three changed predicates read only
`citizen.get("mood")` / `citizen.get("mood_name")` /
`citizen.get("labors")` on snapshot records and fail open:
a non-int mood (float, bool), a non-str mood_name, a
non-dict citizen, or a missing labors list reads sane /
no-labor and never raises — the same convention as the
other LP-21 copies, pinned by `test_malformed_mood_reads_sane`
(stress), `test_malformed_mood_reads_sane` + `_has_labor`
malformed-input table (slab). `dig_allowed` and
`dig_block_reason` keep their existing TypeError contract
(non-list / non-dict citizen still raises); no call site
changes that contract. `dig_block_reason`'s mood-naming
branch guards the id→name map with `_is_int`, so a float
mood cannot hit `.get` on a non-int key path wrongly —
and the map lookup itself is total (default "insane").

**Error paths.** No new error paths. `dig_block_reason`
returns the same two shapes as before (category-named
reason, or the new mood-named reason); the insane branch
fires only when the worst holder himself is insane, so a
sane breaking dwarf still gets the old category reason
(pinned by `test_insane_plus_sane_breaking_worst_named`).
`_has_labor`'s False on malformed input is the existing
fail-closed behaviour for missing labors.

**Duplicated blocks.** The slab `_is_insane` copy is a
deliberate duplicate (the brief forbids the shared-helper
refactor; the LP-21 rule is ten copies by design right
now). It is text-identical to the merged sibling block
and is guarded by the VG-49 drift test
(`test_insane_moods_agree_with_planner`). The stress
relocation is a move, not a copy — verified: exactly one
`_is_insane` definition remains in stress.py.
`dig_block_reason`'s inline `{5: "Melancholy", 6:
"Raving", 7: "Berserk"}` map duplicates the name mapping
once; it is three lines, and the mood-id-only test pins
it — a shared constant would be the helper refactor the
brief forbids. Acceptable.

**Stale comments / docs.** `dig_allowed` and
`dig_block_reason` docstrings updated (sane, LP-21);
`_has_labor` and `_labor_step` docstrings updated (sane
holder); planner rule comments added at the four sites
(LP-21, one line each); `docs/STRESS.md` §2.2 updated.
The LP-21 comment in `dig_block_reason` references the
planner's `_insane_mood_label` — verified that name
exists in planner.py (it is the id→name helper; the
reason's naming matches it). No other doc describes
`dig_allowed`, the `_holders` wants, or `_has_labor` in a
way this change contradicts (checked `docs/STRESS.md`,
`docs/PLANNER.md`).

**New public endpoints.** None. No new public function,
no new HTTP endpoint, no new Lua. The only newly
importable name is slab's private `_has_labor` /
`_INSANE_*`, covered by offline tests (TestHasLabor,
drift test), not only live.

**Tests pin the fix, not the fixture.** Fail-on-base
check done: with `src/` stashed, 12 new tests fail (all
6 planner decide tests, the dig-gate test, the stress
insane tests); slab base/fixed pair checked directly
(base `_has_labor` True + build step vs fixed False +
toggle on 5407). Malformed/sane-control tests pass on
base too, as they should (they pin the fail-open
convention). Fixture values are VG-49's live-grounded
values (stress 50000 / category 2 / mood 6 Raving) and
Logem's live record shape (id 5073, Raving, mood 6) —
no invented game values.

**Behaviour that could surprise.** (1) `dig_allowed`
now returns False for a fort whose only miners are
insane at category >= 2 — the intended fix; the hold
reason names the mood so the operator sees why. (2)
The planner reason strings quoting `len(_holders)` now
count sane holders only — truthful, no text change
needed. (3) On this track's base (sibling unmerged),
after the fix the slab chain emits a labor-toggle step
for an insane dwarf when he is the lowest-id citizen
lacking the labor; `labor_toggle` refuses him named
(dd1141f). The sibling's merged `_first_without_labor`
fix completes the chain (toggle to a sane dwarf or the
work step when no candidate exists). Disclosed in
PROOF.md, not hidden. (4) No behaviour change for sane
forts: clean-base before/after identical on every row.

**Scope.** Only the brief's three sites. Audited
out-of-scope sites (`idle._holders`,
`stress_relief._has_labor`, `suspended_job._labor_holders`,
`military.labor_holders`) are listed in PROOF.md, not
fixed. No keystrokes, no dialog changes, no Lua, no
deploy, no spending, nothing sent as Mikey, no
deletions. Scratch stack torn down and verified (PROOF.md).

## Verdict

No issues found. The diff is minimal, the fail-open
convention holds on every malformed-input path, the one
deliberate duplicate is drift-tested, docs are current,
and the tests fail on the unfixed base. Ready to commit;
merge is the coordinator's call (no rebase done, sibling
merge 029fa68 landed mid-track — merge points listed in
PROOF.md).
