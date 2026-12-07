# PROOF — insane idle holders

Branch: `track/insane-idle-holders`, base `origin/main`
(7d7f2dc). Worktree:
`/home/hatch/workspace/df-agent-harness-worktrees/insane-idle-holders`.
Do NOT merge — coordinator gates and merges. Deploy waits for wake.

No rebase done (coordinator's call, as the insane-holder-counts
track did): `origin/main` has since moved — the
suggest-food-branch-slab-route track merged as 42ff7c8 while
this track ran. That merge touches `assembler.py` +
`test_assembler.py` + its own proof/scratch only; it does not
touch `idle.py` or `test_idle.py`, so the merge should be
clean.

## The hole (code)

An insane dwarf takes no orders (LP-21: mood 5/6/7
Melancholy/Raving/Berserk), so a holder count that includes
him overstates the fort's real capacity.

| Site | What the count feeds | Wrong decision when the only holder is insane |
|---|---|---|
| `idle._holders` (`idle.py:342`) | `idle_hands_step` (`idle.py:420-422`): a labor is skipped when `holders >= want` | The want reads met and no toggle fires — idle hands never get assigned to work that is already queued, even though the "holder" takes no orders. The candidate pool itself was already safe (`_is_workable` filtered, `rank_candidates` excludes insane) — the count was the hole, not the pool. |
| `idle._holders`, craft gate (`idle.py:619`) | `_need_route` CraftObject: `if not _holders(...)` names the "nobody holds STONE_CRAFT" line | The gate reads a holder exists, so the line sends the breaking dwarf to "queue a stone craft at the workshop (idle, no craft queued)" — work nobody can do. |
| `idle._holders`, meal gate (`idle.py:653`) | `_need_route` EatGoodMeal: `if not _holders(...)` names the "nobody holds COOK" line | Same shape: the line reads "order a meal at the kitchen (idle, no meal queued)" with no working cook. |

### Audit of the other two uses — fixed by the same change

Both gates read the same `_holders`, so the one-line fix in
`_holders` corrects all three uses; no separate change was
needed at :619 or :653, and none was made. The before/after
composed gate checks below show both lines flipping from the
unworkable-work line to the "nobody holds" line.

### Before-phase code provenance (stated honestly)

The before-phase verifier runs imported the main repo's
`src`. The sibling merge 42ff7c8 landed mid-track, after
the 129 before run and before the gen2/clean before runs;
it touches `assembler.py` only (plus its own proof/scratch
files). Its `assembler.py` change cannot affect the before
values: the verifier calls `idle._holders`,
`idle.idle_hands_step`, `idle.breaking_interventions`, and
`planner.state_summary` only, none of which the sibling
merge touches. The before values below therefore equal
base-7d7f2dc behavior at every site.

## The fix

`idle._holders`: skip insane citizens, using the module's
existing LP-21 `_is_insane` (no new copy — `idle.py`
already carries the mood sets and the predicate, used by
`_is_workable`). One-line change plus a docstring stating
the contract at all three call sites. No shared-helper
refactor (the brief forbids it here): the LP-21 mood sets
remain module-local copies, and this track adds the VG-49
drift test for idle's copy against planner's sets (see
"Verification").

## Live proof — scratch forts, real insane dwarves

Stack (all free at start, verified by inventory): Xvfb :120,
DF RPC 5020, daemon HTTP 8804, DF dir
`scratch/insane-idle-holders/df`, daemon state dir
`scratch/insane-idle-holders/state`. Neighbouring stacks
left untouched: :116/5016 and :118/5018 (two other tracks'
DFs), :8803 (insane-stress-relief-has-labor daemon). Live S2
daemon/fort and the year-run-336 stack (both on Mikey's
asleep machine) never touched. The game stayed paused
throughout every run; 0 decisions were executed (the
verifier calls the pure functions in-process on live
snapshots; nothing went through the daemon HTTP API except
the `/v1/status` paused checks).

Starter: `scratch/insane-idle-holders/start_scratch.py`
(the insane-holder-counts starter, adapted: :120/5020/8804);
verifier:
`scratch/insane-idle-holders/verify_idle_holders.py`
(`--phase before|after --fort 129|gen2|clean`,
`--compose-sane` for the 129 composed checks,
`--write-sane` for the clean control). Before-phase runs
import the main repo `src` (`IIH_SRC`), after-phase runs
import the worktree `src`; the daemon only serves snapshots
(loop paused), so the before/after difference is exactly the
changed pure function.

### Fort 1: region2-00125-04-12-00129-07-03 (Logem)

Copied FROM the main tree's save dir (never written to).
Live on load: **Logem Uzolònul, id 5073, mood 6, mood_name
"Raving", stress 100000/category 0, labors [BREWER,
HERBALIST, MINE, PLANT], idle, sole living citizen**,
drink 25, food 325, stone 0. Workshops: Carpenters 1,
Still 1.

| Check | BEFORE (unfixed base) | AFTER (fixed) |
|---|---|---|
| Live `_holders` (HERBALIST/PLANT/MINE/BREWER) | 1 each — Logem IS the counted holder | **0 each** |
| Live `_holders` (COOK/STONE_CRAFT/FISH/HUNT) | 0 | 0 — identical |
| Live `idle_hands_step` on the real summary | None (mass idleness cannot fire: 1 citizen; 57 GatherPlants + 1 RecoverWounded + 1 GiveWater queued) | None — identical |
| Live `_need_route` gates | none present (no sane breaking dwarf on the fort) | none present — identical |
| Composed `idle_hands_step`, COOK (Logem live record + COOK token, 5 idle sane + 1 busy sane, 1 PrepareMeal queued) | **None** — holders read 1, want 1 met | **"enable COOK on äs Oslanlumash"** (5407), "only 0 holder(s) (want 1)" |
| Composed craft gate (sane breaking dwarf, CraftObject focus -70330, craftsdwarf's workshop, Logem live record + STONE_CRAFT token) | "craft relief — queue a stone craft at craftsdwarf's workshop #12 (idle, no craft queued)" | **"craft relief — nobody holds STONE_CRAFT, enable it on äs Oslanlumash, then queue a stone craft at craftsdwarf's workshop #12"** |
| Composed meal gate (sane breaking dwarf, EatGoodMeal focus -28132, kitchen, food 1, Logem live record + COOK token) | "meal relief — order a meal at kitchen #12 (idle, no meal queued)" | **"meal relief — nobody holds COOK, enable it on äs Oslanlumash, then order a meal at kitchen #12"** |

Composed records, disclosed: the sane citizens are the
clean-base live records (5407 äs Oslanlumash, 5408 Rakust
Cattenaval, 5409 Olon Medtobalod, 5410 Lòr Mebzuthkin, 5411
Zulban Rithgemesh, 5413 Ral Dalzatolin — 5412 Mestthos
Zassezuk is the only clean-base record holding COOK, so he
is excluded from the pool; five are idle, one busy, so mass
idleness fires 5 of 6). Staged fields, and only these: the
COOK / STONE_CRAFT token added to Logem's live record (the
token is a plain enum value; mood/id/name/stress are the
live ones), `idle=True` set on five composed sane copies
(the clean-base collect has only two idle; the flag is
transient state), and the breaking dwarf's needs set on its
composed copy (CraftObject -70330 / EatGoodMeal -28132 —
the same focus values the offline tests use). Nothing else
is staged. The compose pool was cross-checked: a fresh
`--write-sane` collect on the clean base in this track
reproduced the holder-counts track's `sane-citizens.json`
exactly (same ids, labors, moods, stress categories).

### The stated live gap

No available save presents the `idle_hands_step`
divergence live, and this is stated plainly rather than
faked: the 129 fort has Logem as its sole citizen, so mass
idleness can never fire there; the gen2 fort's insane dwarf
holds no counted labor (see below); the clean base has no
insane dwarf at all. The live divergence is therefore the
`_holders` count itself (Logem counted 1 before, 0 after,
on four labors), and the step divergence is pinned on the
composed live records above, per the brief.

### Fort 2: gen2-region7-00332-0-00334-05-23 (Fikod)

Copied FROM the main tree's save dir (never written to).
Live on load: **25 citizens, drink 98, food 88, stone 0;
Fikod Mistêmseng, id 4070, mood 6, mood_name "Raving",
stress 54111/category 0, profession Miller, idle** — the
only insane citizen. Workshops: Still 2, Kitchen 1,
Carpenters 2, Craftsdwarfs 1. **Fikod holds no counted
labor** (MILLER + hauling only — no MINE/BREWER/COOK/
HERBALIST/PLANT/STONE_CRAFT/FISH/HUNT), so every count
reads all == sane on this fort too.

| Check | BEFORE | AFTER |
|---|---|---|
| Live `_holders` counts (all 8 idle labors) | all == sane (HERBALIST 9, PLANT 2, MINE 3, BREWER 2, COOK 1, STONE_CRAFT 1, FISH 1, HUNT 0) | identical |
| Live `idle_hands_step` | None — mass idleness fires (14 of 17 idle) and 7 brews sit queued at stills, but BREWER want 1 is met by 2 sane holders and FISH want 1 by 1 sane holder | None — identical |
| Live `_need_route` gates | none present (no sane breaking dwarf with a deeply unmet CraftObject/EatGoodMeal need) | none present — identical |

The gen2 probe confirms the fix is invisible where no
insane dwarf holds a counted labor — and that Fikod's
insanity is invisible to all three sites because he holds
none of the counted labors.

### Sane control: clean base region2-00125-04-01

Copied FROM `saves-clean` (never written to). Live: 7
citizens, all sane (mood -1/none), category 3, drink 38,
food 32, stone 0, 1 Fish job queued, Carpenters 1.

| Check | BEFORE | AFTER |
|---|---|---|
| Live `_holders` counts (all 8 idle labors) | all == sane (HERBALIST 1, PLANT 1, MINE 1, BREWER 1, COOK 1, STONE_CRAFT 1, FISH 1, HUNT 0) | identical |
| Live `idle_hands_step` | None (no mass idleness) | None — identical |
| Live `_need_route` gates | none present | none present — identical |

## Verification

- Offline suite (exact AGENTS.md invocation): **7602
  passed, 2 skipped, 13 deselected, 1702 subtests passed**
  (335 s). (The holder-counts merge measured 7538 passed /
  1694 subtests; the rise since then is this track's 13 new
  tests plus the sibling suggest-food-branch-slab-route
  merge's assembler tests that landed on origin/main
  mid-track.)
- `ruff check` clean on both touched files. (`ruff format
  --check` flags both files, but the base files fail it
  identically — pre-existing drift, same as the
  holder-counts track found; CI runs `ruff check` only.)
- New tests (13): `TestHolders` (8: insane-only does not
  count, mood-name-only, moods 5 and 7, insane+sane counts
  1, sane-only counts, malformed mood reads sane,
  malformed never raises, VG-49 drift test vs planner's
  sets) + `TestIdleHandsStep` (3: insane-only COOK holder
  still toggles, two insane MINE holders still toggle,
  insane+sane holder meets the want) +
  `TestBreakingInterventions` (2: craft gate and meal gate
  name "nobody holds" on an insane-only holder).
- Fail-on-base check: with `src/dfagent_harness/idle.py`
  stashed to the base, **9 of the new tests fail** (all 4
  fix-dependent `_holders` tests, both step-divergence
  tests, both gate tests, and insane+sane-counts-one);
  the 4 remaining new tests pass on base too, as they
  should (they pin the fail-open malformed-mood
  convention, the sane-only control, the drift test, and
  the insane+sane-meets-want control — not the fix).
- Pre-push self-review: SELF-REVIEW.md in this directory
  (the root SELF-REVIEW.md was not touched).

## Teardown verification

`teardown_scratch.py teardown --stack
scratch/insane-idle-holders/stack.json` exit 0 on each of
the three lifecycles, final `check` exit 0 — all PIDs gone,
ports 5020/8804 free, :120 socket gone. Lifecycle PIDs:
129 daemon 36592 / DF 35268 / Xvfb 35255; gen2 daemon
38930 / DF 38616 / Xvfb 38603; clean daemon 40004 / DF
39673 / Xvfb 39660. Neighbouring stacks left running
untouched (:116/5016, :118/5018, :8803 daemon).

## Copies of the LP-21 rule (drift audit)

No new copy was needed: `idle.py` already carries the
LP-21 mood sets and `_is_insane` (used by `_is_workable`),
and this fix reuses them. The VG-49 drift test for idle's
copy is new in this track (`TestHolders.
test_insane_moods_agree_with_planner`). A shared helper is
still the flagged-not-done refactor — deliberately not
attempted here, per the brief.

## Open items / notes for the coordinator

* **Out of scope, untouched:** `stress_relief._has_labor`
  (running track), `suspended_job._labor_holders`
  (`suspended_job.py:565`), `military.py:877`.
* **Expected merge points with origin/main:** none — the
  sibling merge 42ff7c8 touches neither `idle.py` nor
  `test_idle.py`. No rebase done; merge is the
  coordinator's call.
* Deploy waits for wake, per the brief (Python-only
  change; no Lua touched, so no per-call reload question).
* No keystrokes, no dialog changes, no live deploys, no
  spending, nothing sent/posted as Mikey, no deletions.
