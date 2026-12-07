# PROOF — insane holder counts

Branch: `track/insane-holder-counts`, base `origin/main`
(42ab806). Worktree:
`/home/hatch/workspace/df-agent-harness-worktrees/insane-holder-counts`.
Do NOT merge — coordinator gates and merges. Deploy waits for wake.

No rebase done (coordinator's call, as the insane-dwarf-labor
track did): `origin/main` has since moved — the
insane-dwarf-other-selectors track merged as 029fa68 while this
track ran. That merge touches none of the three sites here
(it changed `rank_candidates` + `slab._first_without_labor`;
see "Before-phase code provenance" below), and this track's
slab `_is_insane` block is text-identical to the merged one,
so the merge should be clean for that hunk.

## The audit (code)

An insane dwarf takes no orders (LP-21: mood 5/6/7
Melancholy/Raving/Berserk), so a holder count that includes
him overstates the fort's real capacity.

| Site | What the count feeds | Wrong decision when the only holder is insane |
|---|---|---|
| `stress.dig_allowed` (`stress.py:185`) | Planner §5 dig gates (`planner.py:3786`) and `prerequisite.dig_hold_reason` (`prerequisite.py:239`) | A dig is proposed (dig_site designation / expansion dig / slab stone step) that nobody can work — the designation never completes. The count reads category >= 2 only. |
| Planner `_holders` counts (`planner.py:1875` rule 1b, `:1928` rule 1c, `:3736` §11, `:4077` forge) | The labor wants (HERBALIST/PLANT/BREWER/COOK, MINE x2, WEAVER/CLOTHESMAKER) and the forge-build gate | The want reads met, so the rule stays silent and never enables the labor on a sane dwarf (1b/1c/§11); the forge build fires for a forge nobody can work. These counts have NO category filter at all — an insane holder of ANY category counts. |
| `slab._has_labor` (`slab.py:279`) | `slab._labor_step` (`slab.py:339`): True means the work step fires instead of the labor toggle | The chain fires the work step (mason build / make slab / engrave / place) with no working dwarf — the workshop job sits unworked. |

Layer decision, following the LP-21 precedent: Python owns
the sanity rule, insane excluded the same way category 0 is.
No shared-helper refactor (the brief forbids it here): the
LP-21 mood sets now exist in ten modules (actions, idle,
moods, planner, slab, store, stress, stress_relief,
suspended_job, ui — see "Copies" below); this change adds
one new copy (slab) with a VG-49 drift test, and reuses the
existing copies everywhere else (`stress._is_insane` for
site 1, `planner._is_mood_insane` for site 2).
`stress._is_insane` was relocated (identical code) from
below `breaking_dwarf_items` to above `dig_allowed` so the
dependency reads top-down.

### Exposure: live-reachable vs latent, per site

- **Site 1 — latent-only.** Both live insane dwarves are
  category 0 (Logem 100000/0, Fikod 54111/0), so
  `dig_allowed` already returns False for them — the category
  >= 2 check is the mask. No live dwarf with category >= 1
  insanity has ever been observed on this VM (VG-49's "Raving
  with category 2" is the synthetic fixture in
  `tests/test_suspended_job.py:389-397`, stress level 50000 /
  category 2, mood 6). Proven fixture-grounded, with those
  exact values, plus live mask checks.
- **Site 2 — live-reachable.** The counts have no category
  filter, so Logem live IS the counted holder: on the 129
  fort HERBALIST/PLANT/BREWER/MINE all read `[5073]` with
  sane `[]`. The wrong decision needs a sane candidate
  co-located, which the 129 fort lacks (Logem is the sole
  living citizen) — so the divergence is shown composed:
  Logem's live record plus sane citizen records from the
  clean-base live collect, run through `decide()` in-process.
  Only the composition is staged; every record is
  live-observed (see "Composed checks" below).
- **Site 3 — live-reachable in principle, composed in fact.**
  Logem holds no slab-chain labor (BREWER/HERBALIST/MINE/
  PLANT only), and Fikod holds none either (MILLER +
  hauling), so no live fort exhibits an insane MASON/DETAIL
  holder. The divergence is shown composed: Logem's live
  record with the MASON token added (the token is a plain
  enum value; mood/id/name/stress are the live ones) plus a
  sane clean-base citizen lacking MASON.

### Before-phase code provenance (stated honestly)

The before-phase verifier runs imported the main repo's
`src` at 911425a (main had moved past this track's base
42ab806 when the runs happened — the sibling merge 029fa68
landed mid-track). The sibling merge touches none of the
three sites: its `stress.py` change is `rank_candidates`
only, its `planner.py` change does not touch the `_holders`
comprehensions, its `slab.py` change is `_is_insane` +
`_first_without_labor` (not `_has_labor`). Its
`_first_without_labor` change cannot affect the before
values either: in every composed check the insane dwarf
holds the labor (so he never reaches that selector), and
every candidate in every composed check is sane. The
before values below therefore equal base-42ab806 behavior
at all three sites.

## The fixes

1. `stress.dig_allowed`: skips insane miners (existing
   module-local `_is_insane`, no new copy). `dig_block_reason`
   names the mood when the worst holder is insane (mood_name,
   else the mood id's name, else "insane") instead of the
   stress category — an insane category-2 holder reads
   "Content", which would contradict the block. Worst-holder
   selection unchanged (lowest category, then lowest id); the
   insanity branch fires only when the worst holder himself
   is insane.
2. Planner `_holders` / `_mine_holders` / `_forge_holders`
   (1b, 1c, §11, forge): `and not _is_mood_insane(c)` — the
   planner's own LP-21 rule, no new copy. The reason strings
   quoting `len(_holders)` now count sane holders, so they
   stay truthful. The §5 dig-gate `_mine_holders`
   (`planner.py:3781`) is NOT changed — it feeds
   `dig_allowed`, which is fixed at site 1.
3. `slab._has_labor`: skips insane citizens; new
   module-local `_is_insane` (LP-21 rule, text-identical to
   the sibling track's merged block) + VG-49 drift test in
   `tests/test_lp13_slab.py`.
4. Docs: `docs/STRESS.md` §2.2 updated to the corrected
   `dig_allowed` contract (was stale: "category >= 2" only).

Interaction, stated honestly: on this track's base,
`slab._first_without_labor` (the sibling track's scope)
still selects an insane dwarf for the toggle, so after this
fix the chain emits the labor-toggle step for him when he
is the lowest-id citizen lacking the labor — and
`labor_toggle` refuses him named (dd1141f) instead of the
chain firing an unworkable work step. The sibling's merged
`_first_without_labor` fix completes the chain: on the
merged tree the toggle goes to a sane dwarf or the work
step fires when no candidate exists (the existing
no-candidate behaviour). This track's composed slab check
uses a sane candidate, so it shows the completed shape
either way.

## Live proof — scratch forts, real insane dwarves

Stack (all free at start, verified by inventory): Xvfb :108,
DF RPC 5011, daemon HTTP 8796, DF dir
`scratch/insane-holder-counts/df`, daemon state dir
`scratch/insane-holder-counts/state`. Neighbouring stacks
left untouched: brewable-units-reasons-kitchen-names
(:107/5010/8795, daemon 47377, DF 45832); :112/5015/8800
(DF 45523, daemon 47744). Live S2 daemon/fort and the
year-run-336 stack (both on Mikey's asleep machine) never
touched. The game stayed paused throughout every run; 0
decisions were executed (decide() was called in-process on
live snapshots; only the clean sane-control MINE roundtrip
went through the daemon HTTP API, and it ends back at its
baseline labors).

Starter: `scratch/insane-holder-counts/start_scratch.py`
(the insane-dwarf-other-selectors starter, renamed);
verifier:
`scratch/insane-holder-counts/verify_holder_counts.py`
(`--phase before|after --fort 129|gen2|clean`,
`--compose-sane` for the 129 composed checks,
`--sane-control` for the clean roundtrip). Before-phase
runs import the main repo `src` (`IHC_SRC`), after-phase
runs import the worktree `src`; the daemon only serves
snapshots (loop paused), so the before/after difference is
exactly the changed pure functions.

### Fort 1: region2-00125-04-12-00129-07-03 (Logem)

Copied FROM the main tree's save dir (never written to).
Live on load: **Logem Uzolònul, id 5073, mood 6, mood_name
"Raving", stress 100000/category 0, labors [BREWER,
HERBALIST, MINE, PLANT], idle, sole living citizen**,
drink 25, food 325, stone 0, 11 ghosts. Workshops:
Carpenters 1, Still 1 (so the BREWER want is live).

| Check | BEFORE (unfixed base) | AFTER (fixed) |
|---|---|---|
| Site 1 live: `dig_allowed` on Logem (MINE holder) | False — the category-0 mask | False — identical (mask) |
| Site 1 live: `dig_block_reason` on Logem | "no miner able to dig — Logem Uzolònul at breaking point (stress category 0); waiting on stress recovery or migrants" | "no miner able to dig — Logem Uzolònul is Raving (insane, takes no orders); waiting on a sane miner (labor toggle or migrants)" — the reason now names the real blocker |
| Site 1 VG-49 fixture (Raving, cat 2, level 50000) | **True** (the bug, live-imported base code), reason None | **False**, reason names Raving (insane); with a sane cat-2 miner added, True |
| Site 2 live counts (all / sane) | HERBALIST/PLANT/BREWER/MINE all `[5073]`, sane `[]` — Logem IS the counted holder | same rows (the verifier counts raw; the planner now reads the sane column) |
| `decide()` on the live snapshot (ghost + workshop site; with and without a dig site) | 6 decisions, no labor toggles, no toggle naming Logem | 6 decisions, identical — no sane candidate on the unmodified snapshot |
| Composed 1b BREWER, isolated (4 sane citizens with HERBALIST+PLANT tokens set, drink/food 0) | **no toggle at all** — BREWER reads met by Logem | **"enable BREWER on Rakust Cattenaval"** (5408), "only 0 citizen(s) hold BREWER (want 1)" |
| Composed 1b BREWER, unisolated (1 sane citizen, drink/food 0) | no BREWER toggle (HERBALIST fires first, want 4, "only 1 citizen(s) hold HERBALIST") | no BREWER toggle (HERBALIST fires first, "only 0 citizen(s) hold HERBALIST") — the loop order, not the fix, hides BREWER here; the isolated run is the decisive pair |
| Composed 1c MINE (sane MINE holder 5407 + sane candidate 5408, dig site) | **no MINE toggle** — want reads met (Logem + 5407) | **"enable MINE on Rakust Cattenaval"** (5408), "only 1 citizen(s) hold MINE (want 2)" |
| Composed slab `_has_labor` (Logem's live record + MASON token, sane citizen lacking MASON) | MASON **True** | MASON **False** |
| Composed slab step (same citizens, stone 1, no mason's workshop) | **build step** "build a mason's workshop" (`slab:mason`) — work fires with no working mason | **labor_toggle** "enable MASON on äs Oslanlumash" (5407, `slab:mason:labor`) |
| `slab_step_live` on the real snapshot (ghost Lòr) | None — stone 0 gates the chain first | None — identical |

Composed records, disclosed: the sane citizens are the
clean-base live records (5407 äs Oslanlumash, 5408 Rakust
Cattenaval, 5409, 5410, 5411 — see the clean run); the
isolated 1b run adds the HERBALIST + PLANT tokens to four
of them (the only set fields); the slab run adds the MASON
token to Logem's live record. Nothing else is staged.

### Fort 2: gen2-region7-00332-0-00334-05-23 (Fikod)

Copied FROM the main tree's save dir (never written to).
Live on load: **25 citizens, drink 98, food 88, stone 0;
Fikod Mistêmseng, id 4070, mood 6, mood_name "Raving",
stress 54111/category 0, profession Miller, idle** — the
only insane citizen. Workshops: Still 2, Kitchen 1,
Carpenters 2, Craftsdwarfs 1. **Fikod holds no counted
labor** (MILLER + hauling only — no MINE/BREWER/COOK/
HERBALIST/PLANT/WEAVER/CLOTHESMAKER/MASON/DETAIL, no forge
labor), so every site-2/3 count reads all == sane on this
fort too.

| Check | BEFORE | AFTER |
|---|---|---|
| Site 1 live: `dig_allowed` (miners 13521, 13522, 12518) | True, reason None | True, reason None — identical |
| Site 1 VG-49 fixture | True | False, Raving reason |
| Site 2 counts | all == sane on every labor | identical |
| Site 3 `_has_labor` | MASON True, DETAIL True (sane holders) | identical |
| `decide()` on the live snapshot | 7 decisions (8 with a dig site), incl. "enable WOOD_CRAFT on Udib Kinrigòth" (sane, 13521); no toggle names Fikod | 7/8 decisions, **byte-identical list** |

The gen2 probe confirms the mask holds on the second fort
lineage too — and that Fikod's insanity is invisible to all
three sites because he holds none of the counted labors.

### Sane control: clean base region2-00125-04-01

Copied FROM `saves-clean` (never written to). Live: 7
citizens, all sane (mood -1/none), categories 3, drink 38,
food 32, stone 0.

| Check | BEFORE | AFTER |
|---|---|---|
| Site 1 live: `dig_allowed` (miner 5407) | True | True |
| Site 1 VG-49 fixture | True | False, Raving reason |
| Site 2 counts | all == sane on every labor | identical |
| Site 3 `_has_labor` | MASON True, DETAIL True | identical |
| `decide()` on the live snapshot | 3 decisions; with a dig site, 5 incl. "enable MINE on Rakust Cattenaval" (want 2, only 5407 holds) | identical |
| HTTP `labor_toggle` MINE off→on on äs Oslanlumash (5407) | — (after only) | ok=1 both ways; fresh-collect labors 19 → 18 (MINE absent) → 19 (MINE present, back to baseline) |

### Recording notes (honest)

- The 129 collect is slow/flaky right now (36–64 s per
  collect on that fort, vs ~9 s on clean): two early
  verifier runs got a partial snapshot (stocks present,
  status/units missing, errors []) and were discarded. The
  verifier retries the collect up to 3 times when a section
  is missing; all evidence above is from complete collects
  (status date + citizens present). The flakiness is in
  `observe.collect` on this fort under load, not in the
  changed code (observe.py is identical between the trees).
- The first gen2 start loaded the wrong save: the starter
  takes `IDF_SAVE_SOURCE` separately from `IDF_SAVE`, and
  only the name was overridden, so the 129 save was copied
  under the gen2 name and the "gen2-before" run showed the
  129 fort. That run's jsonl was deleted and the stack was
  restarted with both variables set; the gen2 evidence
  above is from the correctly loaded 334-05-23 fort.
- `verify-129-before.jsonl` was re-run after the verifier
  gained the workshops log and the isolated-1b check; the
  file holds the final runs only.

## Verification

- Offline suite (exact AGENTS.md invocation): **7538
  passed, 2 skipped, 13 deselected, 1694 subtests passed**
  (360 s). Touched files alone: 571 passed, 127 subtests.
- `ruff check` clean on all six touched files (the `ruff
  format --check` drift is pre-existing — the base
  stashed shows the same 6 files would be reformatted;
  CI runs `ruff check` only).
- New tests (27): `test_stress.py` TestDigAllowed (5:
  insane cat-2 excluded, mood-name-only, insane + sane
  counts, malformed mood reads sane) + TestDigBlockReason
  (4: insane worst named, mood-name-only, mood-id-only,
  sane breaking worst still named); `test_planner.py`
  DecideLaborTests (3: 1b HERBALIST two-insane, 1b COOK
  single-insane, 1c two-holder) + StressWiringTests (1:
  dig held, insane cat-2 sole miner, reason names Raving)
  + TestPlannerIndustries (2: forge held, WEAVER toggle);
  `test_lp13_slab.py` TestSlabLaborToggles (2: insane
  holder does not fire the work step, insane-only fires
  it) + TestHasLabor (9: direct `_has_labor` table +
  VG-49 drift test).
- Fail-on-base check: with `src/` stashed to the base, 12
  of the new tests fail (all 6 planner decide tests, the
  dig-gate test, the stress insane tests); the malformed/
  sane-control tests pass on base too, as they should (they
  pin the fail-open convention, not the fix). The slab
  tests cannot even collect on base (they import the new
  `_INSANE_MOOD_IDS`); the base/fixed pair was checked
  directly instead: base `_has_labor` True + build step vs
  fixed False + toggle step on 5407.
- Pre-push self-review: SELF-REVIEW.md in this directory
  (the root SELF-REVIEW.md was not touched).

## Teardown verification

`teardown_scratch.py teardown --stack
scratch/insane-holder-counts/stack.json` exit 0 on each of
the four lifecycles, final `check` exit 0 — all PIDs gone,
ports 5011/8796 free, :108 socket gone. Lifecycle PIDs:
clean daemon 54626 / DF 54427 / Xvfb 54411; 129 daemon
55424 / DF 55110 / Xvfb 55095; gen2-wrong-save daemon 60036
/ DF 59559 / Xvfb 59544; gen2 daemon 61102 / DF 60689 /
Xvfb 60674. Neighbouring stacks left running untouched
(:107 brewable-units-reasons-kitchen-names, :112).

## Copies of the LP-21 rule (drift audit)

Ten modules now carry the LP-21 mood sets: actions
(`_insane_mood_name` + `_INSANE_MOOD_ID_TO_NAME`), idle
(`_is_insane`), moods (sets only), planner
(`_is_mood_insane`), slab (`_is_insane`, new this track),
store (`_insane_mood_name`, lowercase names), stress
(`_is_insane`), stress_relief (`_is_insane`), suspended_job
(`_is_mood_insane`), ui (`_is_insane`). Drift-tested where
the pattern exists (suspended_job, slab). A shared helper
is still the flagged-not-done refactor — deliberately not
attempted here, per the brief.

## Open items / notes for the coordinator

* **Same-class exposure, audited NOT fixed (out of this
  brief's three sites):** (1) `idle._holders`
  (`idle.py:342`) counts insane holders toward the want in
  `idle_hands_step` — same shape as the planner counts.
  (2) `stress_relief._has_labor` (`stress_relief.py:341`)
  counts insane holders; feeds the craft/meal relief
  steps. (3) `suspended_job._labor_holders`
  (`suspended_job.py:565`) returns holder records
  including insane (used by the diagnoser, which already
  handles insanity per VG-49, and the assembler). (4)
  `military.py:877` `labor_holders` counts all labors
  including insane — feeds the "only dwarf with X" draft
  block, a different direction (draft-blocking, not
  capacity). Each deserves its own track; none is touched
  here.
* **Already safe (precedent, no change):**
  `planner._brewer_count` (sane BREWER holders only),
  `actions._construction_labor_holders` (insane excluded,
  VG-14), `idle._is_workable` (insane excluded).
* **Expected merge points with origin/main:** the slab
  `_is_insane` block is text-identical to the merged
  sibling block (same location) — should auto-resolve;
  `tests/test_lp13_slab.py` import list gains the same two
  names on both sides plus `_has_labor` here; `stress.py`
  relocates the `_is_insane` block the sibling did not
  touch (their change is in `rank_candidates`); the
  sibling's `test_vg14`/`test_vg15` updates are untouched
  here. No rebase done — merge is the coordinator's call.
* Deploy waits for wake, per the brief (Python-only
  change; no Lua touched, so no per-call reload question).
* No keystrokes, no dialog changes, no live deploys, no
  spending, nothing sent/posted as Mikey, no deletions.
