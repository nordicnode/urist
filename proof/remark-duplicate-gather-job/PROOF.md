# PROOF — remark-duplicate-gather-job

## Question

Re-marking a jobbed shrub spawns a DUPLICATE GatherPlants job
(S2 observation: jobs 12401 + 14040 at (0,1,65)). Does the duplicate
waste dwarf labour, and should the harness skip jobbed shrubs — or
does the game dedup itself?

## Verdict: NEGATIVE — no harness change

The game dedups the duplicate itself. In every observed gather the
duplicate vanished in the same poll window as the plant being
gathered and never lingered; with one herbalist it is never claimed;
when claimed by a second dwarf it functioned as a retry, not a
wasted walk; the clean waste case (first dwarf gathers while the
second walks) was NOT observed in 10 duplicate pairs across 5 runs.
A harness dedup would remove demonstrated retry value (run 2: the
same dwarf transferred from the vanished job 92 to the duplicate 93
and kept walking). No production code changed — only the offline
fake models the game's lifecycle, plus two tests documenting it.

## Fort and stack

- Scratch fort `region2-00125-04-01` (pristine clean base), date
  125-04-01 at bringup, tick 101323.
- Scratch stack: display `:113`, RPC 5013, HTTP 8793, under
  `~/workspace/df-agent-harness/scratch/remark-duplicate-gather-job/`.
- All runs on the same scratch fort; ticks/dates recorded in the
  probe jsonl files in this directory. The live S2 fort was never
  touched.

## Mechanism (confirmed 4+ times)

The game CONSUMES the designation when the GatherPlants job spawns
— `marked` goes true → false as soon as the job exists. So a
re-mark is a fresh marking and spawns a second job. Observed e.g.
run 3: mark1 → job 95, marked=false immediately after; re-mark
while 95 listed → job 96; jobs 95+96 coexisted ~260 ticks.

## Observations

| Run | Shrub | Jobs | What happened |
|-----|-------|------|---------------|
| screen | FINGER_MILLET (53,31,179) | 94 (5412) | Reachable: 5412 walked to it, stood ~430 ticks, plant gathered tick 112075. |
| run 2 | BROAD_BEAN (44,94,179) | 92+93 | Duplicate reproduced. 92 vanished (failed skill check); 5412 transferred to 93 and kept walking — the duplicate as retry. Coexisted ~850 ticks. |
| run 3 | HEMP (52,26,179) | 95+96 | 95 claimed by 5412, 96 NEVER claimed. Plant gathered tick 112646 (between watch polls 112581 and 112646, ≤65-tick window); jobs_after = []. No wasted labour; game dedups on gather. |
| run 4 | MUSKMELON (64,31,179) | 99+100 | 2 herbalists (5407 given HERBALIST). Duplicate 100 claimed IMMEDIATELY by 5407; both dwarves walked to the shrub and arrived; both jobs then vanished WITHOUT the plant being gathered (99 gone between ticks 114051–114116, 100 between 114440–114503). Same shrub's job 97 also vanished ungathered in the unmark check. |
| run 5 r0 | SOYBEAN (36,56,179) | 103+105 | Both claimed by 5407 (same dwarf, retry). BOTH_FAIL. |
| run 5 r1 | CHICORY (40,60,179) | 107+108 | Duplicate never claimed (w2 null). Plant gathered — GATHERED_AMBIGUOUS (gather landed during the dup-claim wait, before the first watch poll; the only claimant was 5407, so the gatherer is unambiguous in substance). |
| run 5 r2 | TUBER_BLOATED (45,65,179) | 109+110 | Duplicate never claimed. Plant gathered — GATHERED_AMBIGUOUS (same attribution note as r1). |
| run 5 r3 | BILBERRY (38,60,179) | 112+114 | 112 by 5407, 114 by 5412. BOTH_FAIL. |
| run 5 r4 | BILBERRY (34,58,179) | 118+119 | Both by 5412. BOTH_FAIL. |
| run 5 r5 | MUSKMELON (34,59,179) | 120+121 | Both by 5412. BOTH_FAIL. |

Run 5 verdict: unresolved for the first-vs-second-gather question —
no FIRST_GATHERS / SECOND_GATHERS observed. Gathers total across
all runs: 4 (jobs 94, 95, r1, r2); failed attempts: ~17. Success
rate ~19%.

Duplicate disposition across the 10 pairs: never claimed in 3
(run 3, r1, r2); claimed by the same dwarf as a retry in 4 (run 2,
r0, r4, r5); claimed by a second dwarf in 2 (run 4, r3) — in both
second-dwarf cases the first attempt had already failed, so no
wasted walk was observed.

## Why not fix it in the harness

1. The game's own dedup is observed and prompt: 4/4 gathers removed
   the duplicate in the same ≤65-tick poll window; it never lingered.
2. The clean waste case (first gathers while second walks) never
   occurred in 10 duplicate pairs with 2 herbalists active.
3. The duplicate has demonstrated retry value: run 2's transfer,
   and the same-dwarf second attempts in r0/r4/r5. A skip would
   remove that.
4. S2's own data agrees the waste is rare: 219 of 220 GatherPlants
   jobs there sat UNCLAIMED (jobs.lua comment, LP-26) — duplicates
   almost never get claimed by a second dwarf even on S2.
5. The fix would touch a core action + Lua helper + verification
   logic, with regression risk, for a waste that could not be
   observed in the normal case.

## Side observation: the skill-check vanishes

Most GatherPlants jobs on this fort vanish ungathered with no
announcement — the plant stays standing. Best-supported
explanation, not proven: silent failed skill checks. DF wiki
(local `dfq.py`, Shrub page): "Skill is checked for every shrub…
proficient (or higher) herbalists without skill penalties always
harvest at least one plant per bush." Forensics: both herbalists
(5412 Mestthos Zassezuk, 5407 äs Oslanlumash) have NO Herbalist
skill entry (rating 0 / Dabbling). No cancel announcements exist
in the fort (only 4 announcements total, all weather), so the
vanishes are not cancels. A plant-struct dump showed no `growths`
field on the instance; raw growths showed no distinguishing flags
between gatherable (HEMP, FINGER_MILLET — leaves only) and failing
(MUSKMELON, BROAD_BEAN — leaves+flowers+fruit/pod) species; the
leaves-only correlation is N=2 and treated as coincidence.

## Unmark check (live, 2026-12-07 ~10:20)

Shrub (64,31,179) MUSKMELON, job 97, marked=false; unmark via
act() returned changed=0 (nothing to clear) but the job left the
list ~680 ticks after the unmark call (by tick 113450), while 5412
was still ~6 tiles away (never reached the shrub, so not a
skill-check failure). Best explanation: the game removes the job
after an unmark even when the mark was already consumed. Relevant
to the fake's unmark model (see below).

## What changed (fake + tests only, no production code)

`tests/test_actions.py` (`TestPlants` / `FakeGame` / `FakeClient`):

- `FakeGame.gather_plants`: a set of positions a test says were
  gathered on the next tick — the plant is removed and ALL its
  jobs leave the list with it (the game's own dedup).
- Tick rule (`FakeClient.call`, `SetPauseState(False)`): the
  designation of any plant that has a job at its tile is consumed
  (live: the mark goes false as soon as the job spawns). The fake
  spawns the job synchronously in `act_plants`, so the consumption
  lands on the next tick; the action's own wait usually
  short-circuits on the synchronous job, so tests that need the
  mark consumed tick the fake explicitly.
- Unmark of a shrub whose mark was already consumed now still
  queues its GatherPlants jobs for removal on ticks (live unmark
  check above). Scoped to shrubs only — FellTree jobs never leave
  the list live, so trees get no such removal.
- `test_remark_jobbed_shrub_duplicates_then_gather_dedups`: mark
  shrub → 1 job, tick → mark consumed; re-mark → 2 jobs (pins
  that the harness does NOT skip jobbed shrubs); gather → plant
  gone + 0 jobs (the game's own dedup).
- `test_gather_unmark_after_mark_consumed_removes_job`: mark → tick
  (consume) → unmark (changed=0) → job leaves on ticks,
  remaining=[].

## Verification

- Full offline suite (AGENTS.md invocation): **7470 passed,
  2 skipped, 13 deselected, 1680 subtests passed** in 346.71s
  (2026-12-07).
- Ruff: `.venv/bin/ruff check src scripts tests` — **all checks
  passed**. (`ruff` is not on PATH; use the venv binary.)
- Live evidence committed in this directory: `probe-results.jsonl`,
  `probe-summary.json`, `probe3-results.jsonl`,
  `probe3-summary.json`, `screen-results.jsonl`,
  `screen-summary.json`, `unmark-check-results.jsonl`,
  `probe4-results.jsonl`, `probe4-summary.json`,
  `probe5-results.jsonl`, `probe5-summary.json`, the probe /
  screen / forensics scripts. (`daemon.log`, `xvfb.log`,
  `scratch-df.log` are gitignored and stay in the worktree only.)

## Teardown

Torn down 2026-12-07 with `scripts/teardown_scratch.py teardown
--stack ~/workspace/df-agent-harness/scratch/remark-duplicate-gather-job/stack.json`:
daemon pid 34218 already gone (SIGTERMed deliberately during the
experiment, 10:10:46), DF pid 34182 SIGKILLed, Xvfb pid 34168
SIGTERM, exited. Verified with `teardown_scratch.py check` —
**exit 0, stack DOWN, all three pids gone, ports free**. Other
tracks' stacks (:116, :118) untouched; live S2 never touched.
