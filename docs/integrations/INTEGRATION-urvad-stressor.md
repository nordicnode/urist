# Urvad stressor investigation — why the dig is held and what could unblock it

- **Track:** `track/urvad-stressor`, base `6d9d53d`. No code changes.
- **Status:** investigation complete; verdict below. No protocol change proposed.
- **Live reads:** standalone read-only Lua probes via `scripts/lua_probe.py`
  on RPC 5001, game ticks 349053–352954, year 244, early winter
  (season 3, season_tick ~5000). Gamelog
  `scratch/m2-embark/df/gamelog.txt` (6852 lines) and journal
  `~/.config/df-agent-harness-scratch/journal.db` (3098 daemon events,
  ~3878 decisions) read directly. Nothing was written to the game:
  no POSTs, no labor toggles, no placements, no dig-now.

## Verdict

Urvad's stress is **actively rising, not recovering**, and the rise is
driven by stressors the harness currently has **no working lever**
against. The dig is effectively blocked until migrants arrive — not
for weeks or months of in-game waiting on Urvad.

- Urvad (uid 8174, sole MINE holder): stress **40148 at tick 349053
  → 41171 at tick 352954** (category 1, "highly stressed"). The
  coordinator's earlier reads in the same window were 33729 (~11:52
  UTC) → 39370 → 39580. Every read in the window is higher than the
  last.
- The category-2 line ("able", `stress.py` `ABLE_MIN_CATEGORY = 2`)
  sits at stress **25000** (DFHack cutoffs
  50000/25000/10000/-10000/…, `dwarves.py`). Urvad must shed **16,171
  points** from 41171. The DF wiki Stress page caps long-term
  decrease at **43,564/year under ideal circumstances** — 0.37 years
  of *perfect* conditions. Current conditions are the opposite: the
  observed rise is **+1023 over 3901 ticks** (~+105,000/year if
  sustained — event-driven jumps, not smooth drift). At that pace he
  crosses into category 0 (50000) in ~33,700 ticks, about **one
  in-game month**.
- The other adults are worse and cannot substitute: Minkot 8171 at
  **100000** (the maximum, category 0), Kogan 5074 at 89887, Alåth
  2351 at 85570 — all category 0, all excluded from labor candidacy
  by `rank_candidates`. Ingish 10830 is a baby (category 3, stress 0).
- The next possible migrant wave is **spring 245**, ~50,246 ticks
  away (year tick 352954 → 403200). It is **possible, not assured**:
  see §5. What it must bring is any calm adult (baseline category 3)
  — rule 1c enables MINE on a ranked calm candidate — or a MINE
  holder already at category ≥ 2. Rule 1b's labor extension covers
  only HERBALIST/PLANT/BREWER/COOK, never MINE; MINE comes only
  from rule 1c, which is the correct route and is already wired.

## 1. What is actively raising Urvad's stress

### (a) Ghost haunting and battering — PRIMARY, ongoing

Urvad's most recent emotion is **FRIGHT / GhostHaunt at tick
348426**, ~600 ticks before the first probe; the same thought
appears at 332777 and 336326. Three GhostHaunt frights in year 244,
the latest hours before the read.

- **10 ghosts** roam the fort (live probe, tick 349053 and again
  352954 — count 10 both times), not the 3 the coordinator brief
  carried. All have `job=none` (haunting is event-driven, not a job)
  and all sit in the fort core (z 49–52, x 37–174, y 60–140).
  Two are on top of Urvad: **Aban Nishâst (8168) at (86,90,49)**
  and **Ducim Kolison (8170) at (90,93,50)** against Urvad at
  (90,90,50). Ghosts move between probes (Minkot Gusilmörul
  120,97,49 → 101,109,49), i.e. they actively roam the living areas.
- The gamelog (current run, after the last winter load) records
  **"Minkot Gusilmörul, Ghostly Lye Maker batters Kogan Zimdoren,
  Bone Carver!"** twice, plus earlier batterings of Udib and Mafol.
  The gamelog also records ghosts *following* dwarves: "Zan
  èkthagber, Ghostly Mechanic is following Urvad Takùthustuth" and
  "Mebzuth âmber, Ghostly Woodworker is following Minkot Seshrakust".
- Kogan's emotions carry the receipt: **HORROR / AttackedByDead,
  FEAR / Trauma, SHAKEN / MajorInjuries at ticks 339429–339900** —
  the battering injured him. The stress guard fired on it live:
  journal decision 3867 (tick 340797), "breaking imminent:
  Minkot Gusilmörul, Ghostly Lye Maker batters Kogan Zimdoren!"
- Four of Urvad's six kindred-spirit bonds (love = 100 in
  `hf.info.relationships.hf_visual`) are with ghosts now haunting
  him: **Aban Nishâst, Såkzul Stâkudåblel, Ducim Kolison, Melbil
  Delererar**; a fifth, Mafol Romektirist, is dead (see (b)). The
  only living love-100 bond is Minkot — himself at stress 100000.
  Urvad has no spouse, lover, mother or father in the fort
  (`relationship_ids` all none).

### (b) Grief and the dead lying everywhere — ACTIVE

- Urvad: **SADNESS / Death at tick 311698** and **SawDeadBody ×8**
  in year 244 (295488, 311384, 311496, 311698, 311827, 317231,
  319561, 336855). Alåth shows SADNESS / Death at 331571;
  Kogan and Minkot show repeated SawDeadBody too.
- Live item count: **60 corpses + 111 corpse pieces** on the map.
  Udib Ukerlorbam (hf 12475, died year 244) lies dead-not-risen at
  (58,3,50); Mafol Romektirist (hf 24020, died year 244) lies
  dead-not-risen at (30,6,50). Gamelog: "Udib Ukerlorbam,
  Weaponsmith has been missing for a week. / … has been found dead,
  dehydrated." Both are unburied and unmemorialized — both are
  liable to rise as ghosts, which would make (a) worse.
- The other adults' emotions show the same load (Alåth: HORROR /
  GhostHaunt 348964; Kogan: FRIGHT / GhostHaunt 348309 and 342473,
  FEAR / GhostNightmare 339716; Minkot: FRIGHT / GhostHaunt 346173
  and 344018, FEAR / GhostNightmare 343336).

### (c) Chronically unmet needs — ACTIVE background load

- Urvad has **no need with level < 0** (the coordinator's check
  holds), but focus — the number that reads as unmet
  (`dwarves.NEED_UNMET_FOCUS`, focus < 0) — is deeply negative on
  14 of his 23 needs. Worst: **CraftObject −196530, AcquireObject
  −196530, AdmireArt −78612, BeWithFamily −78612, EatGoodMeal
  −39306, BeExtravagant −39306, MakeMerry −39306,
  MartialTraining −39306, TakeItEasy −39306, PrayOrMeditate
  −39306**. DrinkAlcohol is satisfied (level 10, focus +293).
- The needs evaluation fires as a batch: **tick 344400, twelve
  NeedsUnfulfilled emotions at once** (FRUSTRATION ×9, LONELINESS
  ×3, one at severity 95). That batch is the single largest
  stress event in Urvad's recent list.
- Hunger 12748 / thirst 7462 / sleepiness 21268 — all far below the
  distress lines (50000 / 30000 / 60000). Hunger and thirst are
  **not** stressors right now; drink 26–32u and food ~270–285u are
  adequate.

### (d) Tantrum spiral — ACTIVE, cause and consequence at once

- Gamelog holds **32 "is throwing a tantrum" lines at the time of
  counting (6856 lines, still growing as the game runs)**; the current
  run alone (after the last winter load, line 6835) has Urvad
  tantruming three times, cancelling Fish once and Plant Seeds
  twice, with Alåth "stumbling around obliviously", Minkot
  tantruming twice, Alåth tantruming once, and Kogan having
  "slipped into depression…" — and, as the log grew during this
  investigation, Kogan cancelling a job with "Too depressed." The
  preceding loads add more of the same, including Urvad himself
  "stumbling around obliviously" (line 6830) and Udib "stricken by
  melancholy!" before dying.
- Urvad's own PlantSeeds job 14991, held at probe 1 (tick 349053),
  was gone by probe 5 (tick 352954, `job=none`) — tantrum-cancelled
  ("cancels Plant Seeds: Throwing tantrum", gamelog, current run).
  The journal's `job_stuck` rows (e.g. 3082–3088, tick 334308)
  record his PlantSeeds jobs sitting unassigned while he "is idle"
  — tantrum idle reads as idle to the detector. Each tantrum adds
  stress to the tantruming dwarf and to witnesses, and cancels the
  very work (planting, fishing) the fort needs.

### (e) Minor irritants — present, negligible against (a)–(d)

Rain ANNOYANCE 335759; DrinkWithoutCup ANNOYANCE 341591;
LackChairs EMBARRASSMENT 336305; LackBedroom EMBARRASSMENT 325285;
TatteredClothing EMBARRASSMENT 310329; SleepNoise IRRITATION 328066;
ThrownStuff SHAME 328626 and 334725 (thrown items — consistent with
poltergeist activity, but recorded here as observed, not attributed).
EatVermin MORTIFICATION 346826 (one-off). Positive counterweights
exist but are thin: SatisfiedAtWork 348665 (strength 3) and
EUPHORIA / Syndrome at 319964 and 343031 (severity 59; origin not
determined from the data — recorded, not interpreted).

## 2. Lever assessment — one stressor at a time

| Stressor | Lever exists? | Verdict |
|---|---|---|
| Ghost haunt/batter (a) | **Yes, but stone-blocked — circular.** Rule 4a (`slab.next_slab_step`) targets the named ghost (Aban Nishâst) and the chain is built: mason's workshop #19 exists. A slab needs 1 stone (`slab.py`: built at the mason's from a single stone). Stone is 0, and stone comes only from the dig, which is held because the only miner is too stressed to dig — the stressor blocks its own cure. | No working lever until stone exists. |
| Grief / corpses (b) | **No.** No planner rule queues coffins, burials, or corpse hauling. Coffin exists in the furniture catalog (`actions.py` "Coffin" → COFFIN, `postcondition.py` verifies it) but no rule calls it. | Gap G1 (filed below, not implemented). |
| Unmet needs (c) | **Partially, and running.** Meal relief (rule 1g, `stress_relief.cook_step`) fires every ~3000 ticks — decisions 3839–3878 queue 2 cooks each on kitchen #18, ok=1 (latest jobs 15031/15032, tick 350378). Craft relief (rule 1f) had STONE_CRAFT enabled on Urvad at tick 139546 (decision 3586, ok=1) but `craft_step` gates on stone material — stone 0, so no MakeCrafts can queue. BeWithFamily is unfixable (family dead); PrayOrMeditate needs a temple (no DFHack route, `stress_relief.py` docstring); MakeMerry/BeCreative/AcquireObject/BeExtravagant need a tavern/performances (no route). | Meal lever runs; empirically **not holding the line** — stress rose 33729 → 41171 across the exact window the meals were firing. Craft lever stone-blocked. The rest have no route. |
| Tantrums (d) | **No direct lever.** Tantrums are the breakdown itself. The imminent-break guard (rule 1e0, `stress_guard.break_imminent`) already boosts relief/slab priority on a fresh trigger — it fired live at tick 340797 on the Kogan battering. Nothing else can be done to a tantrum except remove (a)–(c). | Already wired; no further lever. |
| Minor irritants (e) | **Yes, minor.** Bed/chair furniture rules exist (`build_furniture`, 658 decisions). | Negligible vs (a)–(d); not the blocker. |
| Hunger/thirst | **N/A — not a stressor now.** Counters low, stocks adequate. | Nothing to do. |

### The circular deadlock, stated plainly

LP-26 bar 3 (ghost slabs) needs stone → stone needs the dig
(job 14459, held) → the dig needs a MINE holder at category ≥ 2
(`stress.py` §2.2 `dig_allowed`, logged every tick as "dig held:
no miner able to dig", 33 decisions, ticks 208813–350378) →
the only MINE holder is Urvad at category 1 → Urvad's stress is
held up by the ghosts → the ghosts are laid to rest by slabs.
**Every exit from the loop needs stone, and stone is inside the
loop.** The protocol is doing its job (the dig is correctly held:
a tantruming miner cancels the dig job and the job would fail);
lowering the able threshold would not fix this — it would put a
tantruming dwarf on the dig. No threshold change is proposed.

### Two observations for the coordinator (not code changes)

1. **Slab decisions starved, then silenced.** Six "make a slab
   (memorial for Aban Nishâst)" decisions fired at ticks
   139546–154162 while stone was still ≥ 1, and **all six were
   deferred: "non-survival budget cap reached (1 per tick)"** —
   none executed. After tick 154162 no slab decision fired at all:
   `next_slab_step` returns None when `stone < 1` and no slab is
   in stock, so the rule went silent once stone hit 0. The winner
   of the budget on those six ticks was not determined from the
   journal; the point stands that the slab step lost six times in
   a row while it was still possible. Worth a look at budget
   priority when stone exists again — but it changes nothing now.
2. **Rule 1c already did its part.** "enable MINE on Urvad" succeeded
   at tick 139546 (decision 3585, ok=1) when Urvad was presumably
   calmer; he is the MINE holder because the rule worked. The
   failure is not the rule — it is that no *second*, calmer holder
   exists, and rule 1c's candidates today are three category-0
   dwarves (excluded by `rank_candidates`) and a baby.

## 3. Recovery timeline — verdict: not plausible on weeks/months

- Distance to able: 41171 → <25000 = **16,171 points**.
- Best case (wiki cap, zero new stress): 43,564/year → **0.37
  years ≈ 4.5 in-game months** of perfect conditions.
- Actual case: new stress is arriving faster than the cap can
  remove it — GhostHaunt frights within the last ~600 ticks,
  NeedsUnfulfilled batches, tantrums every run, 60 corpses
  generating SawDeadBody. The meal relief has run throughout the
  window and stress still rose ~7,400 points across it.
- At the observed pace Urvad reaches category 0 in about a month
  of game time. The realistic trajectory is **downward, toward
  breakdown**, not recovery. The other three adults are already
  there (Minkot at the 100000 maximum). If Urvad breaks, the fort
  has zero able adults and rule 1d2 territory (last dwarf insane)
  is one melancholy away — Udib already walked that path
  (melancholy → missing a week → dead, dehydrated).

## 4. Gaps filed (evidence only — not implemented)

- **G1 — No corpse disposal / burial route.** 60 corpses + 111
  corpse pieces on the map; Udib and Mafol unburied and liable to
  rise; SawDeadBody is a standing stressor on all four adults.
  Coffin placement is already a known-good action (catalog +
  postcondition) but no planner rule queues coffins, designates a
  burial site, or hauls corpses. *What would prove it fixed:*
  a rule that queues coffins/burials live and the corpse count
  falling on a live read, with SawDeadBody stops appearing in new
  emotions. Note: burial prevents *new* ghosts; it does not lay
  the 10 existing ones — only slabs do that, and slabs need the
  dig. G1 mitigates the worsening, it does not unblock the dig.
- **No gap filed for the stress protocol.** The dig hold, the
  category-0 exclusion in `rank_candidates`, and the relief-labor
  exception (STONE_CRAFT/COOK only, `STRESS.md` §2.5) are all
  working as designed. The evidence is presented here for the
  coordinator to decide; no threshold change is proposed or
  recommended by this track.

## 5. Migrants — the realistic unblocker

- **When:** the next possible wave is **spring 245**, ~50,246
  ticks away (tick 352954 → year boundary 403200). Autumn 244
  already returned "The fortress attracted no migrants this
  season" (gamelog).
- **Not assured.** Per the DF wiki Immigration page, after the
  first two hardcoded waves migrants arrive only once the fortress
  has accumulated enough wealth, **as reported by visitors such as
  merchants** (a trade does not have to happen). The autumn-244
  caravan arrived, found no trade depot ("Their wagons have
  bypassed your inaccessible site. / The merchants need a trade
  depot to unload their goods.") and left without trading; the
  outpost liaison Reg Mengokol did arrive. Whether wealth was
  reported is not established by any live read in this track — the
  coordinator should treat a spring-245 wave as possible, not
  promised. If no wave comes in spring, the next chance is summer
  245, one season later.
- **What it must bring:** any calm adult. Baseline for a new
  arrival is category 3 (content); rule 1c (MINE, want 2) will
  enable MINE on a ranked calm candidate, and `dig_allowed` then
  passes — the dig resumes within a few ticks of the toggle. A
  migrant who already holds MINE at category ≥ 2 works directly.
  A wave of only children, or of already-stressed adults, does not
  unblock anything. Note the baby Ingish (age 0.66) is a decade
  from adulthood and is not a path.
- **Sequencing if a wave comes:** MINE toggle (rule 1c) → dig
  resumes → first stone → slab for Aban Nishâst (rule 4a, the
  already-targeted ghost and Urvad's kindred spirit) → ghosts laid
  to rest one by one → Urvad's primary stressor removed → only
  then does long-term recovery (≤ 43,564/year) become meaningful.

## 6. Live-read index (so the coordinator can re-check)

| Read | Tick / time | Result |
|---|---|---|
| Probe 1 (`/tmp/urvad_probe.lua`): stress, emotions, needs, counters, job for 8174/8171/5074/2351/10830; ghost list; clock | 349053, yr 244, season 3 | Urvad 40148 cat 1, PlantSeeds 14991; Minkot 99971, Kogan 89776, Alåth 84753, all cat 0; baby cat 3; 10 ghosts |
| Probe 2 (`/tmp/urvad_probe2.lua`): ghost jobs | ~3490xx | All 10 ghosts `job=none` |
| Probe 3 (`/tmp/urvad_probe3.lua`): Urvad relations/social | ~3490xx | No spouse/lover/parents; love=100 with Aban, Såkzul, Ducim, Minkot, Mafol, Melbil |
| Probe 4 (`/tmp/urvad_probe4.lua`): Udib/Mafol hf records; corpse counts | 352556 | Udib hf 12475 died 244; Mafol hf 24020 died 244; 60 corpses + 111 pieces; Udib unit 4931 dead at (58,3,50), Mafol unit 8172 dead at (30,6,50) |
| Probe 5 (`/tmp/urvad_probe5.lua`): final stress snapshot | 352954, 12:16:45 UTC | Urvad 41171 cat 1, job none; Minkot 100000; Kogan 89887; Alåth 85570; 10 ghosts |
| Gamelog tail + grep | — | 31 tantrum lines; Urvad tantrums + oblivious stumbling, current run; ghost batterings; Udib dehydrated; no migrants autumn 244; caravan left without depot |
| Journal `decisions` / `daemon_events` | ticks 108755–350378 | "dig held" ×33; meal relief every ~3000 ticks (jobs ≤15032); slab ×6 deferred by budget, then silent; MINE + STONE_CRAFT enabled on Urvad tick 139546; guard fired tick 340797 on ghost battering |
| DF wiki export (`dfq.py`): Stress, Immigration | — | Decrease ≤ 43,564/yr, increase ≤ 20,160/yr under ideal circumstances; migrants once per season, wealth-gated after the hardcoded waves |

## Pre-push self-review (doc-only commit, no code touched)

Critic-read of this write-up against the probe outputs, gamelog,
and journal rows cited above. The critic pass caught three count
errors in the draft, all fixed before commit: SawDeadBody ×9 → ×8
(verified by recounting the probe-1 JSON), needs with focus < 0
12 → 14 (recounted), and the current-run tantrum tally (Urvad ×3
with Fish ×1 / Plant Seeds ×2, not ×4; Alåth's depression lines
are in the preceding load, the current run has him stumbling
obliviously + tantruming — verified against gamelog lines
6835–6852). After those fixes: every stress number is a live read
from probes 1/5 (not the brief's numbers reused unchecked — the
brief's 33729→39580 trend is consistent with, and extended by,
40148→41171); every emotion/thought is copied from the probe-1
JSON; every gamelog line is quoted from the current file; the
category-2 line (25000) is the repo's own cutoff table, not a
guess; the migrant mechanics are the wiki export's Immigration
page, and the "not assured" qualifier is stated because no live
read establishes a wealth report; no identifier (uid, job id,
tick, decision id) appears that is not in a cited source; no
protocol change is proposed — the threshold question is
explicitly left to the coordinator; the two gaps are filed as
evidence, not implemented. **NO BLOCKING FINDINGS.** (Pre-push
gate logged here, not in the coordinator log — this track was
instructed not to edit it. Offline suite not run: no code
touched, doc-only commit.)
