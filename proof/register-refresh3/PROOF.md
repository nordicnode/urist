# PROOF — gap register refresh 3 (register-refresh3)

Branch `track/register-refresh3` off `origin/main` `dc1716a`.
VM only. No scratch stack started (audit against code, `proof/`,
HANDOVER and the coordinator log on main), so no teardown
applies. Register edited in place:
`~/workspace/goals/dwarf-fortress-0-47-05-autonomous-play-harness/hidden_files/gap-register.md`
(outside the repo, per AGENTS.md). This file + the HANDOVER
entry are the repo change; docs-only, no code touched.

## Method

Register parsed before: 168 rows. Every OPEN / IN PROGRESS /
DEFERRED row (29) re-checked against its own proof bar, the
code and `proof/` on main `dc1716a`, HANDOVER, and the
coordinator log tail (source of truth where the register
lagged). Merges since the last audit covered: event-replay
`6c89c37`, fishery `0b5001c`, prune `00fcfc0`+`24e55ff`,
gather-box `d746434`, outcome-bans `de058dc`,
hunger-preemption `1cd4eda`, food-buffer-rot `875d2ad`,
brew-warn `edcd037`, shelter-sealing `ce4da8e`, farm-planting
`b10f438`, wood-supply `2e36e7a`, stocks-audit `0a134a5`,
safety-net-farm `40a1bd3`, safety-net-threat `8213e27`,
suspended-janitor `3a376cf`, stone-supply `1d114f1`,
outcome-classify `18cbc43`, clean-machine `dc1716a`.
Uniform bar: a merge alone is not closure; flips only with
proof cited in-row.

## Counts

- Before: 168 rows = 139 CLOSED / 16 OPEN / 3 IN PROGRESS /
  10 DEFERRED.
- After flips, before new rows: 142 / 14 / 3 / 9.
- After new rows RR3-1..RR3-11: 179 rows = 145 CLOSED /
  22 OPEN / 3 IN PROGRESS / 9 DEFERRED.
- Parser-verified after editing (status cell of every table
  row); counts above are the parser output, not hand counts.

## Flips applied (3, proof cited in-row)

- **R2-9 OPEN → CLOSED** — clean-machine rehearsal live end
  to end, merged `dc1716a`, `proof/clean-machine-rehearsal/`:
  clean directory, embark 250Y rc=0 in 8m30s, 7 citizens,
  drink 60, observe/daemon/decisions OK, teardown verified.
  Boundary: git archive, no network clone.
- **LP-25 OPEN → CLOSED** — Store/bus rewind voiding merged
  `b751a32`, `proof/lp25-void/`: live scratch run-A residue
  voided, ancestor preserved, re-reach rows all new-timeline.
  This row was closable-pending-gate in HANDOVER and the gate
  merge landed; the register had simply lagged.
- **R3-P2-5 DEFERRED → CLOSED** — farm/trade/mood milestones
  are implemented evidence-gated detectors in
  `scoring.milestones_from_log` (ok `task:farm`, ok
  `trade_confirm`, year-tier mood), pinned by
  `tests/test_scoring.py` R3-P2-5 class; farm and trade
  systems live-proved (`b10f438`, `37abcae`). Nothing is
  hard-coded False.

## Flips rejected (18, remainder named in-row)

Diary-gated: R3-P1-4 (exhaustive bar, unmechanised classes,
bar-reframe decision owed), LP-18 (async merged, cutover live
leg + watchdog scope owed), VG-39 (paused, writing off),
THR-D (cap-6 M1 run blocked while writing off) — all behind
new gate row RR3-8.
Live-run owed: R2-1 (persistence limit fixed by `de058dc`;
full M1 day block-fires-mid-run still owed), R2-35 (no scored
multi-day/siege benchmark; live survival ops are not one),
VG-12 (fall during backoff, opportunistic), LP-14 (absolute
clock merged, boundary-survival check never cited).
Breadth remainders: R2-6 (S0–S6 now all verified live twice;
two-year headline suite owed), R2-16 (mandate/dungeon/
punishment/Cage/guard/interrogation), R2-21 (animal/farm/
fishery landed; fertilizer/irrigation/seed-reserve, gelding,
training, cages, eggs, live shear owed), R2-28 (skill library
+ pre-fetch + reflection live; deviation detection, model
synthesis, briefing fold-in owed), R2-31 (no design pass),
R2-32 (meeting route exercised in trade leg; model read
quality, use-case enumeration, dfkit scorecard owed).
Fort-state: LP-26 / VG-49 (no executable relief lever for a
sole category-0 dwarf; janitor explicitly excludes them).
Throughput: THR-E (ages-advancing owed, all live ages 0),
THR-B (aged promotion + threat ordering + ages owed;
threat P2 now in net via `8213e27` but no THR-B ordering
proof recorded).

DEFERRED re-verified (9): R3-P2-6, R3-P2-7 (VM-replacement
recovery is manual, plain reboot still unproven), R2-22,
R2-24, R2-34 (recounted: 444 UNVERIFIED lines in `docs/*.md`),
DOCS-1, VG-7, LLC-1 (both live legs hard-coded FreeInference
in `decision_llm.py`, README presents it as the shipped path),
LP-14.

## New rows (RR3-1..RR3-11)

From recent PROOF honest limits + coordinator log:
RR3-1 thread reachability (1164u cavern webs in headline)
OPEN; RR3-2 `outcome:drink:gather` misclassify CLOSED
(`18cbc43`); RR3-3 wood supply CLOSED (`2e36e7a`); RR3-4
stone supply CLOSED (`1d114f1`); RR3-5 safety-net
decide-only remainder OPEN (list updated post threat/farm/
wood/stone); RR3-6 wall-seal stragglers OPEN; RR3-7
building-destroyers OPEN; RR3-8 diary cutover pending Mikey
OPEN (gate row); RR3-9 mid-siege migrants OPEN; RR3-10
`outcome_history` 1000-event window OPEN; RR3-11 barrel
chain still binding live OPEN (0 empties decision 989, 149
brewable 987, coordinator log 2026-12-13).

## Recommended next survival queue

1. **Barrel throughput (RR3-11) + safety-net drink chain /
   survival labors (RR3-5 head).** The binding live constraint
   is empties, not brewable, wood or stone (all three now
   have reserve floors in the net). Barrel track already
   spawned; the deterministic half — BREWER/COOK/HERBALIST
   labors and drink-chain steps on model ticks — is the same
   shape as the proven farm/threat extractions.
2. **Sustained food-buffer verification.** Eat-now hovered
   12–14 against threshold 15 with recurring rotten stacks
   before food-buffer-rot; no post-deploy sustained window
   above buffer is recorded in the log tail. Verify live
   before building more food routes.
3. **Seal hardening: RR3-6/7/9.** The seal is proved against
   goblin invaders only. Stragglers, building-destroyers and
   mid-siege migrants are the three named ways it still loses
   dwarves; siege is the demonstrated fort-killer.
4. **Cheap closures while waiting:** RR3-10 outcome window
   (persist open bans), THR-B threat-ordering journal check
   (threat rows now exist post-`8213e27`), LP-14 boundary
   check on scratch. RR3-1 thread reachability next
   clothing-chain touch.
5. **Decisions for Mikey, batched:** diary cutover (RR3-8,
   unblocks 4 rows), R3-P1-4 bar reframe, R3-P2-6 clean-base
   backup. Nothing peripheral (R2-31, DOCS-1, R2-6 headline)
   ahead of 1–3.

## Finding: HANDOVER merge-state lag

HANDOVER top entries for the Dec 12–13 merges still read
"UNMERGED; coordinator gates merge/deploy" although the
merges are on main and deployed per the coordinator log.
Not edited here (coordinator-owned merge entries); recommend
the coordinator flips those headings on merge so HANDOVER
stops contradicting `git log`.

## Gate

Docs-only change (this file + HANDOVER entry; register is
outside the repo). Ruff clean (src/ tests/ scripts/ + this
proof dir). Offline suite, exact AGENTS.md invocation from
the main checkout venv (worktree has none): 8973 passed,
2 skipped, 13 deselected, 1959 subtests, 2 failures in
tests/test_dfh.py stale-pid tests under contention; both
pass isolated (2 passed in 0.80s) and the diff touches no
code, so they are environmental, not this change.
Pre-push self-review done: full diff re-read as critic
(HANDOVER entry + this file; register annotations checked
row-by-row against the audit notes, parser counts verified,
no status flipped without in-row proof, no pipe characters
introduced into table cells). No findings.
