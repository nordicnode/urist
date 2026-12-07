# PROOF — Focus jumps are resets, not increments

Track: `focus-jumps-are-resets` · branch `track/focus-jumps-are-resets`
Question (HANDOVER.md, audit #12 finding 3): a craft sets the maker's need
focus to ~+380 regardless of depth. Focus jumps are resets, not increments.
This supposedly explains Kib's unexplained +19k jump in the audit #12 scratch
run (same mechanism, non-craft route unknown).

Verdict: **answered question, proof-only, no code change.** The reset law is
confirmed live at depths from +380 down to −135,275 (audit) / −71,810 (this
track), the decay law is pinned, the non-craft route hunt found social resets
but no CraftObject route, and the harness audit finds nothing that treats
focus as an increment.

## Method

All numbers are raw reads from the game, not the harness's own rendering:
`probe_needs_fjr.lua` reads `soul.personality.needs[].focus_level` per
citizen plus labors, current job, and the active jobs list (linked-list walk
of `df.global.world.jobs.list`, worker via UNIT_WORKER general_ref).
`focus_probe.py` drives it with `sample` / `watch` (unpause, sample every
5 s, re-pause) / `jumps` (consecutive-sample deltas ≥ +100 with job
attribution). Ticks are `df.global.world.frame_counter`.

Scratch forts only (VM). Two forts:
- Clean base `region2-00125-04-01` (125-04-01, 7 citizens → 14 after a
  migrant wave), workshop #8 at [97,104,175]. Samples:
  `samples-baseline.jsonl`, `samples-craft1.jsonl` (93),
  `samples-craft2.jsonl` (36), `samples-hunt.jsonl` (110).
- Gen2 S2-lineage `gen2-region7-00332-0-00334-07-11` (334-07-11, 24
  citizens, drink 176, food 49, wood 515), craftsdwarf workshop #19 at
  (109,98,65). Samples: `samples-gen2b.jsonl` (94),
  `samples-kib.jsonl` (27). The 334-07-15 save of the same fort was also
  loaded first and abandoned: the game sits on a `topicmeeting` screen
  (tick frozen at 17), which cannot be advanced without keystrokes/dialog
  changes, both forbidden by the brief.

The full sample files (~11 MB) are not committed; the bracketed
before/after rows for every craft are in `evidence.jsonl` (12 rows).

## 1. The reset law — CONFIRMED, sharper than "~+380"

**Satisfying a need resets its focus to exactly +400**, regardless of prior
depth and regardless of need level.

Pinning: Lòr DrinkAlcohol read exactly 400 in a first sample (reset ≥ 400);
Ral DrinkAlcohol read 393 with completion ≤ 533 ticks before the sample
(reset ≤ 400). Several Socialize / BeWithFriends first-samples also read
exactly 400. The audit's +385 and my first-samples of 387–399 are 400 minus
decay steps between completion and sampling (see §2).

### Craft completions (CraftObject, all worker-attributed via MakeCrafts job)

| Maker | Depth before (last sample) | First sample after | Δ | Ticks |
|---|---|---|---|---|
| Olon #5409 (clean base) | −6,260 | 396 | +6,656 | 3175→3711 |
| äs #5407 (clean base) | −7,695 | 396 | +8,091 | 23237→23770 |
| Cattenaval #5408 (clean base) | −8,775 | 387 | +9,162 | 38327→39402 |
| Udib #13521 (gen2, job #6449) | −71,810 | 396 | +72,206 | 1254→1855 |
| Udib #13521 (gen2, job #6450) | +380 (still positive from #1) | 392 | +12 | 2986→3615 |
| Kib #13524 (gen2, job #6449) | −20,925 | 397 | +21,322 | 1231→1832 |

Plus the audit #12 scratch run: Udib −135,275 → +385. Depth-independence
now spans +380 to −135,275. Udib's second craft is the cleanest
demonstration: a reset from an already-positive prior still lands at +400
(392 after ~8 decay steps), not at prior + increment.

One craft satisfies **four needs at once**, all reset to +400:
CraftObject, StayOccupied, BeCreative, PracticeSkill. (E.g. Kib: SO −8,370
→ 397, BC −4,185 → 397, PS −2,870 → 397.) Drinking resets only
DrinkAlcohol.

## 2. The decay law

Fitted from clean runs: **every 70 game ticks, each need's focus decreases
by `level` if focus < 0, by 1 if focus ≥ 0.**

- Olon CraftObject positive run 396 → 8 over 27,177 ticks = 1 per 70.04
  ticks.
- Negative level-5 decay −1,410 over 19,764 ticks = 5 per 70 ticks.
- Zero-crossing at tick 31,423 exactly: 149 → … → 8 → 0 → −40 → −80 …
  with the slope changing from 1/step to 5/step at 0.
- Embark baseline: all 7 clean-base dwarves started CraftObject focus
  −6,035 = −1,207 × level 5.
- Kib post-craft: 397 → 389 → 381 (1 per ~70 ticks) ✓.
- Udib #2: 396 → 387 (597 ticks, −9) → 380 (530 ticks, −7) ✓.

## 3. The non-craft hunt — bounded, ~121k ticks / 14 dwarves, 98 positive jumps ≥ +100

- DrinkAlcohol: 34 (31 Drink2-attributed; 2 early "NO-JOB" rows are
  pre-fix samples, both actually Drink2 jobs in the before-sample; 1 Eat).
- CraftObject: 3/3 (clean base) + 3/3 (gen2) coincide with a MakeCrafts job
  by that dwarf. **Zero CraftObject resets without a MakeCrafts job in the
  whole hunt.**
- Social needs reset freely with NO job: Socialize 22 (20 no-job, 2 Eat),
  Argue 7 (6 no-job, 1 Eat), CauseTrouble 6 (5 no-job, 1 Eat),
  ThinkAbstractly 8 (6 no-job, 2 Eat), BeWithFriends 4 (3 no-job, 1 Eat).
  Examples: Lòr Argue −1,695 → 392 and Mestthos CauseTrouble/Argue −108 →
  392 in the same window (one argument, both participants reset);
  whole-group Socialize resets in one window (ticks 38327→39402: Moldath,
  Zasit, Litast, Zutthan all → ~396–399; ticks 76872→77876: Lòr Socialize
  27→400 + BeWithFriends −3,550→400, Zulban Socialize 191→400).
- Other job-attributed resets: StayOccupied via GiveWater ×3, Clean ×1;
  HelpSomebody via GiveWater ×1; social needs via Eat jobs (meals with
  others). Cog HelpSomebody −1,621 → 391 with no job at all (gen2);
  Degël AdmireArt −306 → 397 while drinking (Drink2#6448).

**Verdict on the hunt:** the non-craft reset class that exists is SOCIAL
(conversation / meals / arguing / helping / admiring art), not a
CraftObject route. No non-craft route FOR CraftObject was found in
~121k ticks.

### Kib's +19k jump — the two remaining explanations

The audit's Kib jump is +19k from ~−18,600 to ~+400, which is exactly the
reset shape at Kib's own depth band: this track observed Kib #13524 at
CraftObject −21,150 (334-07-15 save) and −20,835 (334-07-11 save), and
watched Kib himself reset −20,925 → +397 (+21,322) via MakeCrafts #6449.

1. **Coarse sampling (parsimonious).** The audit sampled via the daemon
   loop (~30 s+ cadence, snapshot lag); a craft completes in ~600–1,200
   ticks (~1–2 min wall on the gen2 fort) and easily completes between
   snapshots, reading as an unattributed jump.
2. **Strange-mood artifact (prime suspect for a "non-craft" route).** On
   the 334-07-15 save Kib #13524 is in a Secretive strange mood,
   StrangeMoodCarpenter #6463, at (113,101,65), CraftObject −21,150. A
   mood artifact completion would reset his CraftObject from ~−21k to
   +400 — a +21.5k jump, the same magnitude — and the job is NOT a
   MakeCrafts job, so job-based attribution keys on MakeCrafts would miss
   it. **This could not be watched to completion:** the 334-07-15 save is
   stuck on a `topicmeeting` screen (tick frozen at 17) and the brief
   forbids keystrokes and dialog changes. The 334-07-11 save predates the
   mood (Kib job None there). No other gen2 save between 07-11 and 07-15
   exists. So the mood route is identified with its live state (mood job
   id, depth, location) but not proven to completion — reported as the
   outstanding candidate, not a finding.

Note the 07-11 run was itself cut short by a liaison meeting: at tick
~2986–3615 a `textviewer` opened ("The Fisherdwarf Mistêm Solozîton meets
with the outpost liaison Ral Mondùlfikod", `data/dipscript/text/dwarf_liaison1`)
and froze the tick at 2982 for the rest of the watch. It was read, not
dismissed. Same behaviour blocked the 07-15 save (`topicmeeting`).

## 4. Harness audit — no code change needed

All need-focus reads are absolute thresholds/comparisons or sorted
worst-first, never increments added, never trends extrapolated:

- `dwarves.py`: `most_unmet_needs` (focus < 0, sorted); diff
  `need_unmet` / `need_met` with NEED_BIG_MOVE=25 — a reset correctly
  narrates "finally got X" (cf−pf ≥ 25).
- `stress_relief.py`: NEED_FOCUS_DEEP = −20000 thresholds,
  `worst_need_focus` comparisons; `craft_step` toggle + queue (audit #12).
- `planner.py` `_craft_futility_observe`: `focus <= prev_focus`
  comparison — a reset counts as improvement and restarts the count.
  Correct under the reset shape.
- `diary.py`: absolute thresholds (focus ≥ 0 skip; ≤ −5000 "badly");
  lite stress delta is on stress_level, not focus.
- `observe.py` `_worst_needs`: renders "need focus N" absolute.
- `events.py:1619` is GUI viewscreen focus, not need focus.
  `stress.py` relief items use focus ≤ NEED_FOCUS_DEEP, absolute.
- Docs (STRESS.md / PLANNER.md) describe observed falls (−69,585 →
  −130,735), not an increment model.
- No focus delta is ever rendered as a number or summed anywhere.

The reset shape is therefore already the shape the harness assumes: a
−71,810 → +396 jump is read as "need met", never as a +72,206 increment
to be added to anything. Nothing to fix at any layer.

## 5. Scratch stack teardown

Stack `focus-jumps-are-resets` (Xvfb :117, RPC 5017, HTTP 8802):
teardown via `scripts/teardown_scratch.py teardown --stack
~/workspace/df-agent-harness/scratch/focus-jumps-are-resets/stack.json` —
DF pid 17717 (post-reload DF, verified by port 5017) SIGKILLed, Xvfb pid
6910 SIGTERM'd, stack DOWN. Verified with `teardown_scratch.py check`
(exit 0): df pid 10515 down, xvfb pid 6910 down, stack DOWN. No other
track's stack was touched.

## 6. Limitations

- The strange-mood route for Kib's jump is identified, not live-proven to
  completion (blocked save, see §3).
- The decay law's 70-tick step is fitted from clean runs on two forts;
  it is consistent everywhere checked, including post-reset decay on the
  gen2 fort.
- Sample files are raw game reads; the `jumps` attribution for samples
  from before the jobs-list fix (early craft1 watch) shows
  vanished-jobs-mine=[] even for real completions — the before-sample job
  field is the reliable attribution there.

## Change set

Proof-only. `proof/focus-jumps-are-resets/`: PROOF.md (this file),
SELF-REVIEW.md, `probe_needs_fjr.lua`, `focus_probe.py`,
`start_scratch.py`, `reload_gen2.py`, `evidence.jsonl`, and the raw sample
JSONL files (kept in the worktree, not committed — ~11 MB; the bracketed
evidence rows are the committed record). No `src/` or `tests/` changes.
