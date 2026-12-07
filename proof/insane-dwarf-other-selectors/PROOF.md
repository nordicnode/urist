# PROOF — insane dwarves in the other selectors

Branch: `track/insane-dwarf-other-selectors`, base `origin/main`
(3e2b26a). Worktree:
`/home/hatch/workspace/df-agent-harness-worktrees/insane-dwarf-other-selectors`.
Do NOT merge — coordinator gates and merges. Deploy waits for wake.

## The audit (code)

Four named selectors, plus the `labor_toggle` pre-check:

| Selector | Before | After |
|---|---|---|
| Planner rules 1b/1c (`planner.py:1895,1945`) | Candidates → `stress.rank_candidates`, which excluded category 0 only. An insane dwarf at category ≥ 1 ranked and could be chosen; the toggle then failed named at `labor_toggle` (dd1141f) — a doomed decision every tick, burning the 2-action budget. | `rank_candidates` excludes insane (mood 5/6/7 or mood_name, LP-21) the same way it excludes category 0. One fix covers 1b, 1c, §11 labor wants (`planner.py:3753`) and the forge toggle (`planner.py:4107`) — all four call sites feed `labor_toggle` and no caller wants an insane candidate. `idle.py:406` is unchanged in behaviour (its pool is already `_is_workable`-filtered). |
| Forge toggle (`planner.py:4107`) | Same `rank_candidates` call; same exposure. | Same fix. The held-log branch (`production:forge:held`) already exists, so an insane-only fort now logs the hold instead of toggling. |
| `slab._first_without_labor` (`slab.py:291`) | No insane filter at all (no stress filter either): lowest-id citizen lacking the labor, insane or not. | Skips insane citizens (new module-local `_is_insane`, LP-21 rule, VG-49 drift test). When no sane candidate exists the chain falls through to the work step — the existing no-candidate behaviour, not a new path. |
| `labor_toggle` pre-check (brief item 3) | Already fixed by the predecessor track (dd1141f): the Python gate refuses an insane citizen naming dwarf + mood before any Lua call. | No change. Re-verified live below (named refusal, both paths). |

Layer decision, following the insane-dwarf-labor precedent:
Python owns the sanity rule, the refusal/selection names the
dwarf, and it lands before any Lua call. The snapshot is
unchanged (LP-21 lists insane dwarves deliberately).

## The correction the audit forced: VG-49's "Raving with category 2" is a synthetic fixture

The brief (and HANDOVER.md) cite VG-49 for "Raving with
category 2". That traces to exactly one place:
`tests/test_suspended_job.py:389-397` — a constructed citizen
(`stress={"level": 50000, "category": 2}`, mood 6 Raving) proving
the diagnoser treats mood alone as deciding ("even when the
stress record reads calmer"). The 12-20 save it is modelled on
has him Raving (mood 6); its stress category is never stated
anywhere. **No live dwarf with category ≥ 1 insanity has ever
been observed on this VM.** Both live insane dwarves are
category 0:

- Logem Uzolònul (region2 129-07-03): stress 100000 / cat 0.
- Fikod Mistêmseng (gen2 334-05-23): stress 54111 / cat 0 —
  category 0 already covers level 54111, so the "calmer"
  window is narrower than the level suggests.

Consequence, stated honestly: on every VM fort the planner
selectors' exposure is **latent, masked by the category-0
exclusion**. The live before/after for rules 1b/1c/forge/§11
is therefore "no insane-targeting decision before, none after"
— the mask, not the fix, is doing the work there — while the
fix itself is proven at the shared function on live records
plus offline tests with the VG-49 fixture values. The slab
selector is the one with a decisive live before/after (below):
it has no stress filter at all, so the mask never applied.

## Live proof — scratch forts, real insane dwarves

Stack (all free at start, verified by inventory): Xvfb :108,
DF RPC 5011, daemon HTTP 8796, DF dir
`scratch/insane-dwarf-other-selectors/df`, daemon state dir
`scratch/insane-dwarf-other-selectors/state`. Neighbouring
stacks left untouched: focus-jumps-are-resets (:117/5017,
DF 17717); mark-consumed-trigger-idea (:113/5019, DF 18332).
Live S2 daemon/fort and the year-run-336 stack (both on
Mikey's asleep machine) never touched. The game stayed paused
throughout every run; 0 decisions were executed (decide() was
called in-process on live snapshots; only the two HTTP
labor_toggle probes and the sane roundtrip went through the
daemon, and the insane ones refuse before any game change).

Starter: `scratch/insane-dwarf-other-selectors/start_scratch.py`
(the insane-dwarf-labor starter, renamed); verifier:
`scratch/insane-dwarf-other-selectors/verify_other_selectors.py`
(`--phase before|after --fort 129|gen2|clean`).

### Fort 1: region2-00125-04-12-00129-07-03 (Logem)

Copied FROM the main tree's save dir (never written to).
Live on load: **Logem Uzolònul, id 5073, mood 6, mood_name
"Raving", stress 100000/category 0, labors [BREWER,
HERBALIST, MINE, PLANT], idle, sole living citizen**,
drink 25, food 325, stone 0, 11 ghosts.

| Check | BEFORE (unfixed base) | AFTER (fixed) |
|---|---|---|
| `rank_candidates` on the live citizen list | `[]` — excluded by category 0 (the mask) | `[]` — identical |
| Per-selector simulation (1b HERBALIST/PLANT/BREWER/COOK, 1c MINE, §11 WEAVER/CLOTHESMAKER, forge — planner filter + `rank_candidates` on the live list) | all `[]` | all `[]` — identical |
| `slab._first_without_labor` on the live list | **MASON → Logem (5073); DETAIL → Logem (5073)** — the insane dwarf IS selected | **MASON → None; DETAIL → None** — skipped |
| `slab.next_slab_step` (ghost Lòr Mebzuthkin) | None — stone 0 gates the chain first (`_stone_step`, dig_ready False) | None — identical |
| `planner.decide()` on the live snapshot (ghost + a workshop site) | 6 decisions; **no labor_toggle names Logem** | 6 decisions, **byte-identical list** |
| HTTP `labor_toggle` MINE on Logem, by id and by name | ok=0, precondition, `Logem Uzolònul is Raving - insane dwarves cannot take labors` (973/953 ms) — dd1141f behaviour, intact | same named refusal (2010/1077 ms — first call on a cold freshly-restarted daemon; the reason text is the Python gate's) |

The slab before/after is the decisive live pair: the same
live record in, Logem out before, nothing out after.

### Fort 2: gen2-region7-00332-0-00334-05-23 (Fikod)

Copied FROM the main tree's save dir (never written to).
Live on load: **25 citizens, drink 98, food 88, stone 0;
Fikod Mistêmseng, id 4070, mood 6, mood_name "Raving",
stress 54111/category 0, profession Miller, idle** — the
only insane citizen. (The diary window said "raving at
breaking point since 9th Hematite"; the load confirms
category 0.) Also live-noted: babies carry mood 8 /
mood_name "Baby" (ids 14162/14183/14184/14266) — not insane,
pinned by a test.

| Check | BEFORE | AFTER |
|---|---|---|
| `rank_candidates` on the live citizen list | 24 ids, **4070 absent** (category 0) | identical 24 ids |
| Per-selector simulation | Fikod in no ranked list | identical |
| `slab._first_without_labor` | MASON → Zuntîr Avuzsebsúr (544); DETAIL → 544 (sane) | identical |
| `slab.next_slab_step` (ghost Goden Zonurvad) | None — stone 0 | None — identical |
| `planner.decide()` on the live snapshot | 7 decisions, incl. `enable WOOD_CRAFT on Udib Kinrigòth` (sane, 13521); **no toggle names Fikod** | 7 decisions, **byte-identical list** |

The gen2 probe was the category hunt: it confirms the mask
holds on the second fort lineage too — no VM save exhibits
an insane dwarf at category ≥ 1.

### Sane control: clean base region2-00125-04-01

Copied FROM `saves-clean` (never written to). Live: 7
citizens, all sane (mood -1/none), categories 3, drink 38,
food 32, stone 0.

| Check | AFTER (fixed) |
|---|---|
| `rank_candidates` on the live citizen list | all 7 ranked: [5408, 5410, 5407, 5409, 5411, 5412, 5413] — idle-first order preserved |
| Per-selector simulation | sane candidates ranked per selector (e.g. 1c MINE: [5408, 5410, 5409, 5411, 5412, 5413]) |
| `slab._first_without_labor` | MASON → äs Oslanlumash (5407); DETAIL → 5407 (lowest-id sane citizen lacking the labor) |
| HTTP `labor_toggle` MINE off→on on äs Oslanlumash (5407) | ok=1 both ways; fresh-collect labors 19 → 18 (MINE absent) → 19 (MINE present, back to baseline) |
| `planner.decide()` on the live snapshot | 3 decisions; no insane-targeting toggle |

Staged input, disclosed: the clean-base run passed ghost
name "Lòr Mebzuthkin" so the slab wrapper could run; Lòr is
not a ghost on the clean base, so decide()'s "slab blocked
on stone" log there is staged input, not a real-fort
decision. The un-staged sane evidence is the direct
`_first_without_labor` call and the MINE roundtrip.

### Recording notes (honest)

- `verify-129-before.jsonl` holds 19 records, not 10: the
  BEFORE script was run twice — the second run added the
  `_first_without_labor` probe. Both runs were on the same
  fort state; the values quoted above are from the second.
- The BEFORE files carry a key collision in the slab-step
  record (the slab result overwrote the `"step"` label, so
  the record reads `"step": null`); the values are preserved
  (slab step None on both forts, stone 0). Fixed in the
  script before the AFTER runs (`"slab_step"` key).

## Verification

- Offline suite (exact AGENTS.md invocation): **7533 passed,
  2 skipped, 13 deselected, 1694 subtests passed** (6m16s).
  Touched files alone: 952 passed, 232 subtests.
- `ruff check` clean on all of `src/` + `tests/` (the
  `ruff format --check` drift is pre-existing, untouched by
  this change; CI runs `ruff check` only).
- New tests: `TestRankCandidates` (5: insane cat-2 excluded,
  insane-only empties, mood-name-only, malformed mood reads
  sane, baby mood 8 is not insane); `TestSlabLaborToggles`
  (4: insane never takes the toggle, insane skipped for sane,
  mood-name-only, malformed mood reads sane) +
  `TestFirstWithoutLabor` (4 incl. the VG-49 drift test);
  `DecideLaborTests` (4: 1b skip + silent, 1c skip + silent);
  `TestPlannerIndustries` (2: forge all-insane held, forge
  skips insane lowest id).
- Three pre-existing tests **pinned the bug** and were updated
  to the corrected behaviour (same assertions otherwise):
  `test_vg14_ghost_exclusion.py::PlannerLastDwarfTests::test_slab_is_the_lever`
  and `::test_ghost_name_from_state_list`, and
  `test_vg15_dead_exclusion.py::PlannerTests::test_slab_route_names_ghost_not_dead`
  — all three asserted the slab chain's first step was
  `enable MASON on Logem Uzolònul` (Berserk, sole citizen).
  The chain now goes straight to the mason's-workshop build
  (`slab:mason`, no `slab:mason:labor`); the ghost-naming
  assertions are preserved on the build step. No test was
  weakened — the assertions changed shape, not dropped.

## Teardown verification

`teardown_scratch.py teardown --stack
scratch/insane-dwarf-other-selectors/stack.json` exit 0 on
each of the three lifecycles, final `check` exit 0 — all
PIDs gone, ports 5011/8796 free, :108 socket gone.
Lifecycle PIDs: 129-before daemon 21229 / DF 20461 / Xvfb
20448; gen2 daemon 23693 / DF 22918 / Xvfb 22901; 129-after
daemon 34114 / DF 32898 / Xvfb 32869; clean daemon 38176 /
DF 37023 / Xvfb 37008. Neighbouring stacks left running
untouched (focus-jumps-are-resets, mark-consumed-trigger-idea).

## Open items / notes for the coordinator

* **Same-class exposure, NOT fixed here (brief scope was the
  four named selectors):** (1) `stress.dig_allowed` counts a
  MINE holder as able on category ≥ 2 alone — an insane
  category-2 MINE holder would let a dig be proposed that
  nobody can work. (2) The planner's `_holders` counts in
  1b/1c/§11/forge count insane holders toward the want, so a
  sole insane holder can read as "want met" while his labor
  sits unworked. (3) `slab._has_labor` counts an insane
  holder, so the chain fires the work step with no working
  dwarf. Each deserves its own track with its own live bar;
  none is touched here.
* **Six copies of the LP-21 rule now exist** (planner, idle,
  stress, actions, slab, suspended_job). Deliberate, VG-49
  pattern, drift-tested where the pattern exists
  (suspended_job, slab). A shared helper would be a bigger
  refactor; the modules deliberately avoid imports (stress.py
  zero-import rule). Flagged, not done.
* The forge/§11 call sites were not named in the brief but
  share the `rank_candidates` call — the central fix covers
  them, and the forge decide tests pin it; §11 has no new
  decide test (same function, same proof).
* Deploy waits for wake, per the brief (Python-only change;
  no Lua touched, so no per-call reload question).
* No keystrokes, no dialog changes, no live deploys, no
  spending, nothing sent/posted as Mikey, no deletions.
