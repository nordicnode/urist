# INTEGRATION — VG-49: the breaking-point dwarf takes no work jobs

Worktree: `~/workspace/df-agent-harness-worktrees/vg49-breaking-point-dwarf`,
branch `track/vg49-breaking-point-dwarf`, base origin/main 13ddc38.
OFFLINE-ONLY track: no daemon, no live game, no DF, no M1 drivers, no
touching the live game, saves, or journal.db (read-only reads only).
No push, merge, or deploy from this track — the coordinator owns the
gate, merge, deploy, and all live turns. Do not change diary behavior.
Do not flip any decider flag.

## 0. The verdict, up front

**Why he takes no jobs: repeated temporary mental breakdowns
(tantrum / depression / obliviousness) at maxed stress, cycling until
permanent insanity — not pathing, not labor, not materials, not the
workshop.** The game cancels his jobs as the breakdowns hit (including
need jobs: Eat, Drink), and between bouts he wanders idle; the probe
reads that as plain "idle", and the diagnoser read plain "idle" as
"should have taken it, so no path". Both readings are wrong in the
same way: the harness has no breakdown signal in the citizen record,
so a breakdown-idle dwarf is indistinguishable from an available-idle
one — until now.

**The diagnoser is fixed** (new `breaking_point` cause, §2). The
planner already knew: its able-check excludes a category-0 dwarf
(`_able_workers`, planner.py:549), and its dig gate holds on exactly
this dwarf — the diagnoser was the one module that never looked at
stress or mood.

**This fort's dwarf is unrecoverable by any lever the harness has or
can build cheaply** (§3): stress 100000, needs unfixable on a 1-dwarf
fort, recovery needs in-game YEARS, and every run ends in starvation
death after ~21 in-game days and restores the same save, so no
progress accumulates. The LP-26 bars as written assume a working
dwarf; they are re-specified in §4 as harness-half / game-half, with
the game halves moved to a proof vehicle with an able dwarf
(Udibendok / the 07-16 backup / a fresh fort — §4.3). **This is a
recommendation, not a unilateral abandonment**: the live fort stays
the coordinator's + Mikey's decision; this track does not restore,
reload, or re-point anything.

**Two corrections to the task brief, established below:** (a) the
LP-26 guard did NOT "never fire" — it fired 8 times, all on the
ghost-battering trigger (decisions 2627, 2673, 2692, 2730, 2733,
2739, 2829, 2884); what never fired in the LP-26 era were its other
two triggers (§5). (b) The 10-20 save was replayed twice for the
LP-26 proof (decisions 2481 and 2620 both queue the craft at tick
325222); the claim failed on both replays.

## 1. WHY he takes no jobs — mechanism + evidence

### 1.1 The chain, each link with its evidence

**Link 1 — Stress is maxed and long-term.** Logem Uzolònul (5073),
sole citizen, stress level 100000, category 0 ("at breaking point"),
on every live reading in the era (coordinator log 2026-12-01 ~06:31
UTC: Store sample tick 52338022, mood -1 'none', stress 100000,
category 0, job 'Sleep'; fall-52 check 2026-12-01 ~14:47 UTC: hunger
98211, "still sane, idle"). Wiki "Stress": short-term stress ranges
-100000..100000 and long-term stress -50000..120000, with statuses
stressed at +25000, haggard at +50,000, harrowed at +100,000. His
needs (LP-26 characterization, 2026-11-30, tick 158427; gap register
row 245): PrayOrMeditate -140660 x2 + -28132, CraftObject -70330,
EatGoodMeal -28132, BeWithFamily -12584 (UNFIXABLE, family dead),
Socialize -6292 (UNFIXABLE, sole citizen), MakeMerry / BeCreative /
AcquireObject / BeExtravagant -13622..-14066 (no tavern/performances).

**Link 2 — Maxed stress means breakdowns.** Wiki "Stress": "Only if
both short-term and long-term stress are high does a creature become
prone to emotional breakdowns." Wiki "Mental breakdown": breakdowns
are "temporary conditions that cause a stressed dwarf to stop current
work and go mad"; the three kinds are tantrum, obliviousness,
depression. Each one cancels work: "Tantruming dwarves will cancel
any job they may be doing at the moment"; "Oblivious dwarves will
cancel any job they may be doing at the moment and stumble around
until they regain their composure"; "Depressed dwarves will cancel
any job they may be doing at the moment and mope around until they
regain their composure." And the endpoint: "Unless stress levels are
reduced, bouts of depression will repeat until the dwarf is
eventually stricken by melancholy" (tantrum → berserk, oblivious →
stark raving mad, same page).

**Link 3 — The breakdowns are observed, repeatedly, in every
timeline including the current one.** `events.jsonl` (read-only;
whole-file counts — see the timeline-mixing limit in §6) for Logem:

| pattern | year 128 | year 129 | year 130 |
| --- | --- | --- | --- |
| "is throwing a tantrum!" | 11 | 40 | 4 |
| "has slipped into depression..." | 1 | 9 | 0 |
| "is stumbling around obliviously!" | 0 | 7 | 3 |
| "cancels …: Throwing tantrum" / "…: Oblivious." | 2 | 4 | 3 |
| "is stricken by melancholy!" / "has gone berserk!" / "gone stark raving mad!" | 0 | 2 / 12 / 3 | 1 / 0 / 0 |

Breakdown cancellations name work jobs AND need jobs: "cancels
Gather Plants: Oblivious." (year 129 x2), "cancels Construct
Building: Oblivious." (year 129), "cancels Drink: Oblivious."
(year 130 x2), "cancels Clean Self: Throwing tantrum." (year 129
and year 130), "cancels Construct Building: Throwing …" (year 129
x8), "cancels Gather/Harvest Plants: Throwing tantrum." (year 128
x2).
In the 10-20 LP-26 run's tick window (325222–393581) the bout starts
are visible directly: tantrum at 332727, depression at 357627,
tantrum at 381227 (events.jsonl seq 14541/14559/14583). The run then
ends the way the wiki says it ends: mood flips none → Melancholy
between absolute ticks 52389824 and 52397369, planner decisions
2515/2519/2523/2527+ log `survival:last-dwarf-insane`, and the
12-20 save has him Raving (mood 6). Wiki "Insanity": "Dwarves that
are insane are unable to sleep, eat, drink, follow orders or perform
any job. Insanity is permanent" — melancholy dwarves "will simply
starve or dehydrate themselves to death".

**Link 4 — During a breakdown the dwarf reads as plain idle.**
`probe_unit.lua:77`: `idle = cur == nil`, where `cur` is
`u.job.current_job`. Breakdowns set no job: the runtime fixture's
241 `job_types` contain no Tantrum / Sulk / Depression / Oblivious /
Wander token, so a breaking-down dwarf has `current_job == nil` and
the probe reports `idle: true, job: null` — exactly the readings the
coordinator got (job `''` / `JOB=none` in two live probes). The
citizen record's only other dwarf-state signals are `stress`
(`{level, category}`, probe_unit.lua:100-102) and `mood` /
`mood_name` (probe_unit.lua:95-97) — mood covers insanity only,
after the fact. **There is no breakdown signal in the observe state.**
That is the harness gap underneath VG-49: nothing in the snapshot
distinguishes breakdown-idle from available-idle.

**Link 5 — The zero-claim run.** In the 10-20 LP-26 run
(ticks 325222→393581, 68k+ ticks) Logem claimed ZERO work jobs while
holding CARPENTER, STONE_CRAFT, COOK, HERBALIST, BREWER, PLANT
(live Lua probe, coordinator log 2026-12-01 ~06:55 UTC). Job #5982
MakeCrafts (queued by LP-26 decision 2481, ok=1, "queued make_craft
x1 on building #22 (jobs [5982])") sat unassigned 12,541+ ticks;
construction jobs #5953/#5977/#5983 unassigned 14,132 ticks; 164
GatherPlants unassigned. He was mobile the whole time (positions
[91,61,177] → [77,40,178] → [90,38,179] → [78,21,180] → [95,84,176])
— wandering, not stuck. Need jobs still fired in lucid intervals
(Sleep, Drink2 — thirst fell 21027 → 10449), but hunger rose
throughout (30571 and rising; on the 03-20 restores, 77202 at load →
~98000+ at the fall). VG-18 explains the hunger half: "Eat fires
ONLY at job boundaries" (planner.py rule 1e comment: he starved to
berserk at hunger 50885 across a PickupEquipment chain, but ate at
once when idle at ~39.7k) — a dwarf who never holds a job never
reaches an eat boundary, and breakdowns cancel Eat itself when it
does fire ("cancels Eat: Went insane." x2, year 129; "cancels Drink:
Oblivious."). The 13 Eat completions by Logem in years 129/130 in
`events.jsonl` show eating is possible for him in some states — they
cannot be attributed to the LP-26 run post-hoc (rewind mixing, §6),
and they do not change the run's own numbers: hunger rose
monotonically across it.

**Link 6 — The 03-20 doom loop is the same mechanism replayed.**
Live save 130-03-20, md5 5d90d0e9. Every restore loads the same
state (hunger 77202, thirst 52970, stress 100000, sane, idle); every
run replays the same breakdown cycling, the same zero work claims,
the same starvation; the fort falls every ~13 minutes (fall count 52
as of 2026-12-01 ~14:47 UTC) and the loop restores the same save.
Decisions 2951–3162 (the 03-20 era) are only `needs:distress` +
`needs:dig held` — no insanity rows there, i.e. in those runs he
starves while still sane (or goes melancholy after the last planner
tick; the journal cannot distinguish — §6). The fall is the game-over
screen after the last dwarf dies; the death is starvation while
breakdown-cycling, not a crash (crash count stays 7).

### 1.2 What is ruled out, and how

| Hypothesis | Verdict | Evidence |
| --- | --- | --- |
| No path to the workshops | **REFUTED live** | `dfhack.maps.canWalkBetween` (the game's own check, `{x,y,z}` table form) from Logem's live position (95,84,176) to all four workshops (#22, #23, #24, #25) returns TRUE (coordinator log 2026-12-01 ~06:55 UTC). The diagnoser never had pathing input — see §2. |
| No labor | **Ruled out** | Live Lua probe: Logem holds COOK, CARPENTER, STONE_CRAFT, HERBALIST, BREWER, PLANT (decision 2486 COOK toggle landed ok=1). |
| No materials | **Ruled out** | Wood 85u on hand (decision 2481 reason); stone 0 blocks only the stone craft, and the wood craft (LP-26 OR rule) was queued. |
| No workshop | **Ruled out** | Workshops #22/#23/#24/#25 exist; jobs #5982/#5986/#5987 were created on them (decisions 2481/2489 ok=1). |
| Job never created (queue failure) | **Ruled out for craft/cook** | Postconditions passed: "queued make_craft x1 on building #22 (jobs [5982])", "queued cook x2 on building #25 (jobs [5986, 5987])". (Brew is the exception — VG-47, fail-fast mislabeled as postcondition failure; it does not touch the craft/cook claim.) |
| Burrow / confinement | **Ruled out** | He is mobile across a wide area ([77..95, 21..84, 176..180]); a confined dwarf does not roam the fort. |
| Strange mood | **Ruled out** | Mood -1 'none' at load on 10-20 (Store sample tick 52338022) and "still sane" at fall 52. |
| Insanity (already mad) | **Ruled out for the claim window** | Mood 'none' through the 10-20 claim window; melancholy comes after (absolute ticks 52389824→52397369). Insanity is the END of the sequence, not the cause of the zero claims. (On 12-20 he IS Raving — that save is a different, already-lost state.) |
| One site / one material | **Ruled out by breadth** | Four different job types at four different sites/materials (craft at #22, gather on the surface, construction at #25, cook at #25) all sit unclaimed. A site/material cause would have to fail identically at all four; the one common factor is the dwarf. |
| Breakdown cycling | **Best explanation; fits every link** | §1.1 links 2–5. The one open thread is the bout duty-cycle arithmetic — see §5. |

### 1.3 What the planner already knew (the internal contradiction)

The harness contradicts itself on this dwarf, and the contradiction
is the VG-49 fix's location:

* `planner._able_workers` (planner.py:549): "Citizens who can work
  (LP-21): dict records, not mood-insane, stress category in 2..6."
  Logem (category 0) is NOT able. Every rule that needs a worker
  goes through it (or `stress.dig_allowed` / `rank_candidates`,
  which exclude category 0 the same way).
* The dig gate holds on him by name: "no miner able to dig — Logem
  Uzolònul at breaking point (stress category 0); waiting on stress
  recovery or migrants" (decisions 2951–3162, every 03-20 tick).
* `stress_guard.py` (the LP-26 guard) keys off category 0 + a fresh
  trigger; `attention.py:379`: a breaking-point dwarf gets no
  production proposed.
* But `suspended_job.diagnose_job` never read `stress` or `mood` at
  all — it checked labor + idle only, and concluded "most likely
  unreachable (no path)". One module said "this dwarf cannot work",
  another said "this idle labor-holder should have taken it, so the
  site must be unreachable". The second one was wrong, and it was
  the one whose text reached the journal (15700–15751: ~50
  GatherPlants rows + 15751 MakeCrafts + 15752/15753 PrepareMeal,
  all "most likely unreachable (no path)") and the model.

## 2. The diagnoser fix

### 2.1 What changed (`src/dfagent_harness/suspended_job.py`)

New cause **`breaking_point`**, checked after `no_worker` and before
`not_taken` (`CAUSES`, suspended_job.py). It fires on positive
evidence only:

* **Labor branch:** every idle holder of the job's labor is at
  breaking point (stress category 0) or mood-insane (mood id 5/6/7
  or name Melancholy/Raving/Berserk — a deliberate copy of
  `planner._INSANE_MOOD_IDS` / `_INSANE_MOOD_NAMES`, planner.py:90-91,
  pinned by a drift test, same pattern as stress.py's copy of
  `dwarves.STRESS_WORDS`). Detail names the dwarf(s), the category /
  mood, the pending ticks, and the mechanism ("breakdowns cancel
  jobs; an insane dwarf takes none"), and says the stall is a
  dwarf-side reason, not a site-side one. The detail contains
  neither "no path" nor "unreachable". Suggestion: leave the job
  where it is; the dwarf cannot work until stress recovers (or a
  calmer dwarf / migrants arrive); do not queue more of the same job.
* **Labor-less branch:** for a job with no attributable labor
  (ConstructBuilding — VG-33, material-determined, job record
  carries no material), when *every* citizen in the fort is idle
  AND breaking/insane. This reclassifies the #5953/#5977/#5983
  constructions (previously `unknown`). A busy citizen does NOT
  trigger it — a working dwarf's queue is the explanation, not his
  stress (the VG-34 shape stays `unknown`).
* **Fail-open, deliberately:** a holder with no stress record and
  no insane mood counts as *unknown*, never as breaking — unlike
  `stress.classify`, which fails closed to 0. The diagnoser is
  advisory; a corrupt record must not manufacture a dwarf-side
  verdict. Consequence: all pre-existing tests that build citizens
  without stress records still diagnose `not_taken` (unchanged).
  A mixed set (one breaking holder + one able idle holder) stays
  `not_taken` — the able one should have taken it.
* **Category 1 is named, not blamed:** a highly stressed (category
  1) idle holder can still work, so the verdict stays `not_taken`,
  but the detail names him ("highly stressed (stress category 1),
  which can also keep a dwarf from working — pathing was not
  probed") instead of silently folding him into the path claim.

New optional **`reachable`** parameter on `diagnose_job` and
`SuspendedJobDiagnoser.observe` (job ids with a verified path — the
caller's canWalkBetween probe, same shape as
`survival.suspended_construction_actions`' `reachable`):

* A job in the set never gets a no-path verdict: `not_taken` is
  excluded and the diagnosis falls through to `unknown` with the
  probe result in the checks. A probed path plus a breaking holder
  still diagnoses `breaking_point` — the probe rules out the site,
  it does not rule out the dwarf.
* A suspended ConstructBuilding in the set notes the path was probed
  reachable and suggests resuming instead of re-siting.
* Malformed input fails loudly per the repo rule: a non-collection
  `reachable` raises `TypeError`; non-int entries inside a
  collection are skipped (same coercion as survival's).

When the diagnoser cannot distinguish two causes from its inputs, it
now says so instead of inventing a verdict: the `unknown` verdict
carries the full checks list (including "path: probed reachable" when
a probe exists), and its suggestion says the state carries no fact
that explains it.

### 2.2 What was deliberately NOT changed

* **The `suspended` verdict for constructions keeps its "usually
  'Could not find path'" wording** when no probe exists: the suspend
  flag is set *by the game*, and the game's suspension reason for a
  construction is pathing (probe_site.lua notes it) — that wording
  rests on game-set evidence, unlike `not_taken`, which was a guess
  from idle + labor. With a probe result it now notes the path
  exists instead.
* **`not_taken` keeps the no-path wording for the able-holder case:**
  an able, sane, idle labor-holder past the 2400-tick gate really
  does point at the site first — the original reasoning holds there,
  and the VG-49 correction is scoped to the cases where the state
  contradicts it.
* **No daemon wiring in this track.** `daemon._diagnose_suspended_jobs`
  (daemon.py:4955) still calls `observe(state)` with no `reachable`
  argument. Threading a per-tick canWalkBetween probe for every
  stuck job is a live design decision (one RPC call per stuck job
  per tick; the VG-35b resume probe is the pattern to reuse) and
  belongs to the coordinator — and the live fort does not need it:
  `breaking_point` fires from the state alone, which is what the
  live-proof bar in §4.4 checks. The `reachable` parameter is the
  hook for that follow-up, with its offline tests already in place.
* **No guard change in this track** (see §5 for the findings and the
  recommended follow-up).

### 2.3 Tests (`tests/test_suspended_job.py`, 81 passed)

New `TestDiagnoseBreakingPoint` (14 tests) + 2 malformed-input tests
+ 1 drift test, all offline, no game. The regression test for the
exact live row: job #5982 MakeCrafts, Logem idle holding
STONE_CRAFT, stress 100000 / category 0, wood 85 / stone 0,
craftsdwarf's #22 built, pending 12,541 ticks → `breaking_point`,
detail names Logem + "breaking point", contains neither "no path"
nor "unreachable". Also pinned: insane mood alone decides (Raving
with category 2; Melancholy by name only); able holder stays
`not_taken`; mixed holders stay `not_taken`; no-stress holder stays
`not_taken`; category-1 holder is named in the `not_taken` detail;
`reachable` blocks `not_taken` → `unknown` (with the probe in the
checks) but not `breaking_point`; reachable suspended construction
notes the path; labor-less construction on the 1-dwarf breaking fort
is `breaking_point`, while the busy-holder VG-34 shape stays
`unknown`; cause change re-reports through `observe`; `reachable`
passes through `observe`. The drift test pins
`_INSANE_MOOD_IDS` / `_INSANE_MOOD_NAMES` to planner's. No existing
test was weakened — the three pre-existing `not_taken` tests pass
unchanged (their citizens carry no stress records, so the new cause
cannot fire on them).

### 2.4 Docs updated

* `docs/integrations/INTEGRATION.md`: the diagnosis-shape cause list
  now includes `breaking_point`.
* This file. The gap register is NOT edited (coordinator owns it);
  VG-49 stays OPEN until the live-proof bar in §4.4 lands.

## 3. What the LP-26 bars need instead

### 3.1 The assumption that failed

Every LP-26 lever presupposes a working dwarf. `stress_relief.py`
says it outright: "A craft / cooked meal can only satisfy its need
when a dwarf works the job". The relief-labor exception (§2.5) was
written for "lucid time" — "a breaking dwarf given a relief labor
may spend lucid time crafting instead of eating or drinking". The
live run shows there is no lucid time in which he takes work: 68k+
ticks, zero work claims, twice (decisions 2481 and 2620 queue the
same job #5982 on two replays of the 10-20 save; neither is ever
claimed). The levers' harness halves all landed — craft queued
(2481, ok=1), kitchen placed (2482 — placement ok, construction
never finished in 120s because no dwarf works the ConstructBuilding
job), COOK toggled (2486, ok=1), meals queued (2489, ok=1, on the
unbuilt #25) — and every game half failed at the claim. LP-26's bars
1–2 as written ("queue AND claim AND craft in stock") cannot pass on
this fort, because the claim step is owned by the game, not the
harness, and the game will not give a breakdown-cycling dwarf a job.

### 3.2 Is this fort's dwarf unrecoverable? Yes — by any lever the harness has or can build cheaply

* **Stress arithmetic.** Wiki "Stress": long-term stress decreases
  at most 43,564/year under ideal conditions. From harrowed (+100,000)
  to merely stressed (+25,000) is 75,000 / 43,564 ≈ **1.7 in-game
  years** of ideal conditions; to content is ~2.3 years. One in-game
  year is 403,200 ticks. A 03-20 run lasts ~21 in-game days (~25k
  ticks) before starvation death — two orders of magnitude short.
  And every fall restores the same save, so **no progress
  accumulates across runs**: the stress is in the save.
* **Needs unfixable on a 1-dwarf fort.** BeWithFamily (-12584) and
  Socialize (-6292) need other dwarves; PrayOrMeditate (-140660 x2,
  the largest need) needs a temple — temple creation is UI-only, no
  working API (LP-26 characterization; planner.py:24). The wiki's
  own "Things that didn't matter" list includes "being unable to
  craft an item" and "not having decent meals" — the two needs the
  LP-26 levers *can* touch do not reach long-term memory. The levers
  were always breakdown *prevention* (keep short-term stress from
  spiking), not a cure — and prevention needs a dwarf who works.
* **No lever executable on a non-working dwarf exists in the
  harness.** Inventory, checked against the code:
  * Harness-side steps that DO execute: `labor_toggle` (2486
    landed), `build_workshop` placement (2482 placed), `queue_job`
    creation (2481/2489 landed), guard log (2627 fired). All are
    preconditions for work, not work itself; none makes the dwarf
    work or eat.
  * Therapy squad (wiki "Stress": schedule training with no barracks
    and "they will actively seek to satisfy any needs") — **no write
    path**: military.py: "Squad creation, uniforms, barracks,
    burrows, alerts, and orders have no verified write path in
    0.47.05-r8 (MILITARY.md §13: all UNVERIFIED)". Building it is a
    new UI-write capability, and the wiki method was tested on
    mildly stressed dwarves, not category-0 breakdown-cycling ones.
    Research item, not a bar.
  * Lock-in-a-room with bed/chair/table + provisions (wiki "Mental
    breakdown" damage control) — needs construction by a working
    dwarf. Circular on this fort.
  * Exile — pointless on a 1-dwarf fort (exiling the only dwarf ends
    it).
  * Migrants — the only other recovery vector the harness itself
    names ("waiting on stress recovery or migrants",
    stress.py `dig_block_reason`). But the fort falls every ~13
    minutes wall / ~21 in-game days per run, before any wave can
    arrive, and nothing in the evidence says a wave is due. Do not
    plan on it.
* **Conclusion to carry to Mikey:** the 03-20 (and 10-20, and 12-20)
  dwarf is unrecoverable *as an LP-26 proof vehicle*. The fort is
  not being abandoned by this track — the decision is the
  coordinator's + Mikey's — but no further LP-26 proof runs should
  be spent on these saves: they have already proved the failure
  twice over, and re-running them re-proves the failure.

### 3.3 The alternative proof vehicles

A proof fort needs **at least one able dwarf (stress category ≥ 2,
sane) who holds (or can be given) the relief labors AND has a deeply
unmet CraftObject or EatGoodMeal need** (focus ≤ -20000,
`stress_relief.NEED_FOCUS_DEEP`). In order of preference:

1. **The 07-16 backup (region2, md5 a00521b9, pinned).** Same dwarf,
   same needs, earlier state. **Logem's stress there is UNKNOWN
   offline** — the coordinator must check it live (mood + stress
   category from one probe). If he is category ≥ 2 and sane there,
   it is the ideal proof fort: the levers were written for his
   needs, and the claim step becomes testable. If he is category 0
   there too, it is not a proof fort.
2. **Udibendok, region5 (scratch fort).** Last verified tick 248227,
   date 239-08-11, PAUSED, 15 citizens — **NOT re-verified after VM
   #31** (coordinator log). **Its state could NOT be verified from
   files on this VM**: there is no region5 save dir here
   (`third_party/df_47_05/data/save/` holds region2 only; the
   scratch dir holds region5 *world-gen* files only) — the live
   region5 is on Mikey's machine. First live step: load it (paused),
   read all 15 citizens' stress categories + needs; if ≥ 1 able
   citizen has a deeply unmet craft/meal need, bars 1–2 game halves
   can run there. If its citizens are all content, it proves the
   mechanics only (see 3).
3. **A fresh fort (new embark / the 04-01 clean base,
   `saves-clean/region2-00125-04-01-clean`).** Citizens start content,
   so the relief *effect* (focus moves) cannot be shown until needs
   go unmet — but the *mechanics* (queue → claim → craft/meal in
   stock) can be proven there quickly. Split the proof: mechanics on
   the fresh fort, relief effect on a fort with a stressed-but-able
   dwarf (vehicle 1 or 2).
4. **NOT the 10-20 save (e6287738) and NOT the 03-20 save (5d90d0e9)**
   as LP-26 proof vehicles. Same dwarf, same stress, same failure —
   already proved twice (decisions 2481 + 2620).

## 4. LP-26 bars, re-specified (VG-49)

Split every bar into a **harness half** (executable on a non-working
dwarf) and a **game half** (needs a working dwarf). On the 03-20 fort
only harness halves can land; the game halves move to the §3.3
vehicle.

* **Bar 1 (wood kitchen) — harness half: PASSABLE on 03-20 (already
  landed, decision 2482: placement ok).** Re-confirm post-deploy
  that `needs:meal:kitchen` still places. **Game half (moved):**
  the kitchen completes (construction_stage 1+ — needs a working
  builder), a `food:cook` queue completes (meals in stock — needs a
  working cook), and Logem's — or the proof dwarf's — EatGoodMeal
  focus moves from -28132. The wood-build claim for the kitchen
  specifically is still UNVERIFIED live; it is verified by the game
  half, on the proof vehicle.
* **Bar 2 (wood craft) — harness half: PASSABLE on 03-20 (already
  landed, decisions 2481 + 2620).** Re-confirm post-deploy.
  **Game half (moved):** the queued MakeCrafts is *claimed* (worker
  = the proof dwarf) and a craft enters stock. The queue alone does
  NOT pass this bar — that wording stands, it just cannot be
  satisfied on 03-20. This is also the bar that settles the bare-job
  material question (does a bare MakeCrafts let the dwarf choose
  wood when stone is 0 — `stress_relief.craft_step` docstring).
* **Bar 3 (slab toggles) — cannot land on 03-20 at all** (stone 0 +
  no able miner; the slab chain stays silent by design until stone
  exists). **Moved whole** to the proof vehicle *with stone or a
  working miner*: `slab:mason:labor` / `slab:make:labor` /
  `slab:engrave:labor` / `slab:place:labor` fire one per tick and
  each enables its work step.
* **Bar 4 (guard) — RE-SPECIFIED (see §5).** Old wording: "a
  `needs:break-guard` decision appears on a cancellation/battering
  tick, and the relief or slab step it boosted executes that tick."
  New wording: a `needs:break-guard` decision appears on a
  **breakdown-announcement tick** (a `report` event "is throwing a
  tantrum!" / "has slipped into depression..." / "is stumbling
  around obliviously!" naming the breaking citizen, or a breakdown
  cancellation) **or** a battering tick, AND the step it boosts is
  one that can execute on the fort's dwarves (a `labor_toggle`,
  build placement, or queue — not a claim-dependent step). The
  trigger-set change is a follow-up code change (see §5); until it
  lands, battering-only firing is the documented behavior, not a
  failure — and a firing that boosts a queue the dwarf never claims
  proves the guard's wiring, not relief.
* **Bar 5 (production kitchen gate) — holds vacuously on 03-20**
  (no `production:kitchen` decision on any tick where
  `needs:meal:kitchen` fired). Keep as a regression check on the
  proof vehicle, not a pass criterion on 03-20.
* **Bar 6 (site collision) — holds on 03-20** (no two builds shared
  a position). Keep as a regression check on the proof vehicle.
* **Bar 7 (stress readings) — on 03-20 the readings CANNOT move
  down** (no relief can land); the bar becomes "report the readings
  after each harness-half landing; a landing that does not move them
  is still a landing". The relief half (focus moves) moves to the
  proof vehicle with bar 1/2's game halves.

## 5. The LP-26 guard: what the offline evidence actually shows

The task brief said the guard never fired (zero `needs:break-guard`
decisions in 2478–2530). That range is true but misleading: **the
guard fired 8 times in the journal** (decisions 2627, 2673, 2692,
2730, 2733, 2739, 2829, 2884) — **all on the ghost-battering
trigger** ("… Ghostly Miner/Brewer batters Logem Uzolònul …"). What
never fired in the LP-26 era were its other two triggers, for reasons
established from code + event shapes (not from run attribution):

* **`dwarf_distress` / `tantrum_risk` is dead by design on this
  fort.** `events._distress_for` (events.py:286) emits `tantrum_risk`
  edge-triggered: it fires when category 0 appears or worsens and
  re-arms only when it clears. Logem has been category 0
  continuously, so it fired once (seq 10822, year 128 tick 224503)
  and once more after a rewind re-arm (seq 12255, year 129 tick
  217193) — never again in the LP-26 era. The guard cannot re-trip
  on a level that never changes.
* **`job_cancelled` sees the wrong cancellations.** In the file, the
  `job_cancelled` events naming Logem are (i) empty-reason dig
  cancellations (year 128–129, before the LP-26 era), (ii) "Went
  insane" cancellations — which arrive *at* insanity, when planner
  rule 1e0's not-insane gate is already off — and (iii) "Throwing …"
  construct cancellations (year 129 ticks 189917–226827, before the
  10-20 run). The breakdown cancellations that matter ("cancels
  Drink: Oblivious.", "cancels Clean Self: Throwing tantrum.") arrive
  as **`report`** events, not `job_cancelled` — `break_imminent`
  (stress_guard.py) never sees them. Its `report` branch only
  matches text containing "batters", so the breakdown announcements
  themselves ("is throwing a tantrum!", "has slipped into
  depression...", "is stumbling around obliviously!") are invisible
  to it too.
* **The freshness window is narrower than the planner tick spacing.**
  `BREAK_WINDOW_TICKS = 1200` (stress_guard.py) vs measured live
  planner spacing of ~3000 game ticks (decisions 2515→2527: ticks
  378510, 381515, 384569, 387571 — spacings 3005, 3054, 3002; the
  LP-26 doc's "roughly once a day [1200 ticks] apart" is stale
  against this measurement). An event must land within 1200 ticks
  before a planner tick to trip; with ~3000-tick spacing a
  uniformly-timed event has only ~40% chance of ever being
  in-window. Battering reports are frequent enough that some land
  in-window (hence the 8 firings); rare triggers almost never do.
* **A firing changes nothing on this fort.** The guard reorders the
  tick toward relief/slab steps — which presuppose a working dwarf.
  Decision 2627 (tick 333057, battering trigger) boosted the cook
  queue (2628, ok=1, jobs [5987, 5988]); the meals were never
  worked. The guard's wiring works; its leverage does not exist on
  a non-working fort.

**Recommended follow-up (not implemented here — out of the tasked
scope, for the coordinator to spawn):** extend `break_imminent`'s
trigger set to the breakdown announcements themselves (report
events matching "is throwing a tantrum!" / "has slipped into
depression" / "is stumbling around obliviously" naming a breaking
citizen, and breakdown cancellations "Throwing tantrum" /
"Oblivious." / "Depression" in the text), and widen or re-base the
freshness window so a trigger is not lost between ~3000-tick planner
ticks (e.g. window ≥ the measured tick spacing, or "seen since the
last planner tick" instead of a fixed 1200). The guard's docstring
(§2.6 of STRESS.md) and bar 4 above need the same update when that
lands.

## 6. Honest limits of this offline work

* **Offline only.** No live game, no daemon, no DF, no M1 drivers.
  The diagnoser fix is proven by unit tests only (81 passed, §2.3)
  plus `ruff check` clean; the uniform bar's live half is owed and
  is specified in §4.4. Nothing here is live-verified.
* **Timeline mixing.** `events.jsonl` and `journal.db` mix rewinds:
  the same game-tick ranges recur across several restores (10-20,
  12-20, 01-11, 01-19, 03-20), so an individual event cannot be
  attributed to a specific run post-hoc. Whole-file counts and the
  decision/journal rows cited with ids are attributable; event-level
  claims in §1.1 are pattern claims (the pattern recurs in every
  timeline), not run claims. Where attribution mattered (the guard's
  8 firings, the 2481/2620 double queue), the citation is the
  decision row, not the event.
* **The bout duty-cycle gap (open thread).** In the 10-20 run's
  window only 3 bout starts announce (tantrum 332727, depression
  357627, tantrum 381227). If bouts lasted only "several days" each
  (wiki "Mental breakdown"), they would not cover the 68k-tick
  window — yet zero work jobs were claimed in it. The breakdown
  mechanism is the only one in the evidence that fits the signature
  (cancels jobs + no work + no eat/drink + mobile wandering +
  eventual insanity), but the coverage arithmetic is not closed
  offline. Possibilities: bouts chain back-to-back at max stress
  (the wiki's "several days" is for ordinary tantrums; a harrowed
  dwarf "will remain in a tantrum-capable state for months if not
  years"), or there is an additional unobserved factor (e.g. a
  "spacing out" state with no announcement — wiki "Thoughts and
  preferences": stressed dwarves "may cancel jobs in order to space
  out"). Live checks in §4.4 item 7 are designed to close this.
* **Udibendok state not re-verified.** Last verified tick 248227,
  date 239-08-11, PAUSED, 15 citizens, not re-verified after VM #31
  (coordinator log); no region5 files exist on this VM to check
  from. Its citizens' stress categories are unknown until the
  coordinator reads them live.
* **07-16 Logem stress unknown offline.** The backup exists
  (region2-…-00129-07-16, md5 a00521b9 per the LP-26 doc); reading a
  dwarf's stress out of a save needs the game.
* **Guard window arithmetic** is from one same-run measurement
  (decisions 2515–2527, ~3000-tick spacing), not a distribution.
* **Catatonic mood.** Planner's insane set is {5,6,7}
  (Melancholy/Raving/Berserk); whether Catatonic is a `df.mood_type`
  value in 0.47.05-r8 was not verifiable offline. The drift test
  pins this track's copy to planner's, so if planner's set is
  incomplete the copy inherits it. Not changed here.
* **Related items NOT fixed by this track:** the VG-35b gather flood
  (same mechanism — its rows now diagnose `breaking_point` instead
  of no-path, but the flood itself continues until a dwarf works);
  VG-47 brew mislabel (fail-fast logged as postcondition failure —
  separate track, queued); the job_stuck flood volume (~170 jobs
  per restart — a consequence of 164+ unassigned jobs on a fort
  with no working dwarf, not a diagnoser bug).

## 7. Live-proof bar for the coordinator

### 7.1 VG-49 (after merge + deploy)

1. **The diagnoser's new verdict on the live fort.** Reload the
   03-20 save (or any run), let the loop tick, and read the
   `job_stuck` journal rows: the MakeCrafts / GatherPlants /
   PrepareMeal rows must now read `breaking_point` (detail names
   Logem + "breaking point (stress category 0)", no "no path" /
   "unreachable"), and the construction rows (#5953/#5977/#5983
   shapes) must read `breaking_point`, not `unknown`. Quote the
   journal row ids in the coordinator log. The flood itself
   continues (the jobs are still stuck — the fix changes the
   verdict, not the fort) — judge by the CAUSE, not the count.
2. **Regression on an able dwarf.** On a fort with an able idle
   dwarf (Udibendok or a fresh fort), a stuck job still diagnoses
   `not_taken` with the no-path wording. The fix must not have
   broken the able case.
3. **Probed-reachable → `unknown`.** Needs the daemon to pass
   `reachable` into `observe()` — NOT wired in this track (§2.2).
   This item belongs to the follow-up wiring, not this deploy; do
   not hold the VG-49 gate on it.
4. **Open-thread checks for the WHY** (one run, cheap):
   a. Confirm Logem holds no squad assignment / military duty (one
      Lua read — the harness has no squad write path, so this
      should be negative, but it was not verifiable offline).
   b. Sample Logem's job / mood / pos at high frequency across one
      run: is he ever lucid-idle (no job, no breakdown announcement
      within the preceding ticks) and still not claiming work? That
      closes the §6 duty-cycle gap.
   c. Confirm the breakdown announcements continue to arrive in
      the run's own event window (tantrum / depression / oblivious),
      and note the bout start ticks — the durations are the missing
      number.

### 7.2 LP-26 re-specified bars (on the §3.3 vehicle)

5. **Harness halves on 03-20 (re-confirm post-deploy):** craft
   queued (2481-shape), kitchen placed (2482-shape), COOK toggled
   (2486-shape), meals queued (2489-shape). They already landed
   pre-fix; they prove the harness side works on a non-working
   dwarf.
6. **Game halves on the chosen proof vehicle** (Udibendok / 07-16 /
   fresh fort — whichever the coordinator picks after the live
   stress check in §3.3): claim + craft in stock (bar 2), kitchen
   completes + meals in stock + focus moves (bar 1), slab toggles
   once stone exists (bar 3), guard on a breakdown-announcement
   tick with a boosted executable step (bar 4 re-specified), bars
   5–6 as regression checks, bar 7 readings.
7. **Stress check first.** Before spending runs on a vehicle, read
   the proof dwarf's stress category + needs live: the vehicle only
   qualifies if the dwarf is able (category ≥ 2, sane) with a deeply
   unmet craft/meal need (focus ≤ -20000). If no vehicle qualifies,
   the LP-26 bars stay open with that finding — do not re-run them
   on the 03-20 / 10-20 saves.

## 8. Verification (offline part)

* Exact AGENTS.md offline invocation (main repo's `.venv` — the
  worktree carries no venv; the invocation is otherwise verbatim):
  `.venv/bin/python -m pytest tests/ -q
  --ignore-glob='tests/*_live.py' -k "not TestBriefingsLive and not
  TestCatalogLive and not TestDiagnoseLive and not TestSitesLive and
  not TestTasksLive and not TestWikiLive"` — **3685 passed, 2
  skipped, 13 deselected, 788 subtests passed in 166.04s** (first
  run 216.14s, same counts — re-run confirms).
  Baseline re-run on clean 13ddc38 (stashed, same invocation):
  3668 passed, 2 skipped, 13 deselected, 788 subtests passed —
  delta is exactly +17, the new tests in this track, 0 failures
  either way.
* `ruff check src tests scripts`: **all checks passed**.
* `tests/test_suspended_job.py` alone: **81 passed**.
* Pre-push self-review (full diff re-read as a critic):
  - Found and fixed during review: (1) `_citizens = _citizens(state)`
    shadowed the module function — UnboundLocalError, 12 failures;
    renamed the local to `_all`. (2) The reachable fall-through to
    `unknown` hit the busy-queue `return None` — 3 failures; the
    return is now the `else` branch of `if idle:`, with a comment
    marking the fall-through. Both re-run green after the fix.
  - Corrected in review: the year-129 "Oblivious." breakdown
    cancellations in §1.1 are Gather Plants x2 + Construct Building
    x1, not Gather Plants x3 (re-read the raw rows); the brief's
    "guard never fired" is corrected in §5 (8 firings, all
    battering).
  - Checked, no issues: every function taking untrusted input
    validates types (`reachable` raises TypeError on a
    non-collection, non-int entries skipped — malformed-input tests
    added; the existing malformed table still passes); every error
    path ends the right thing (fail-open to `unknown`/`not_taken`
    on unreadable stress, never a manufactured `breaking_point`;
    `observe` validates `reachable` before the loop); no duplicated
    blocks (one `_unavailable_reason` for both branches, one
    `_reachable_ids` for both entry points); no stale comments/docs
    (module docstring causes + consumes, INTEGRATION.md cause list,
    this doc); every new parameter has an offline test
    (`diagnose_job` reachable, `observe` pass-through); the daemon
    call site is intentionally unchanged and the reason is
    documented (§2.2); no test was weakened (the three pre-existing
    `not_taken` tests pass unchanged).
  - One deliberate copy, flagged for the reviewer: `_INSANE_MOOD_IDS`
    / `_INSANE_MOOD_NAMES` copy planner's sets (same pattern as
    stress.py's copy of `dwarves.STRESS_WORDS`); the drift test pins
    them together. Catatonic is not in either set — see §6.

## 9. Files changed

* `src/dfagent_harness/suspended_job.py` — `breaking_point` cause
  (labor + labor-less branches), `reachable` parameter on
  `diagnose_job` / `SuspendedJobDiagnoser.observe`, category-1 note
  in `not_taken`, reachable-aware `unknown`, insane-mood local copy
  + helpers, docstring updates.
* `tests/test_suspended_job.py` — `TestDiagnoseBreakingPoint` (14),
  2 malformed-input tests, 1 drift test (insane moods vs planner).
* `docs/integrations/INTEGRATION.md` — cause list gains
  `breaking_point`.
* `docs/integrations/INTEGRATION-VG49.md` — this file.
