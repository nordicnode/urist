# PROOF — register refresh 4 (2026-12-14, main 6a44113)

Branch `track/register-refresh4` off main `6a44113`. VM only.
No scratch stack started; live fort untouched. Register:
`~/workspace/goals/dwarf-fortress-0-47-05-autonomous-play-harness/hidden_files/gap-register.md`
(outside repo; annotations applied there, this file + HANDOVER
entry are the repo change). Approved by Mikey 2026-12-14
10:38 PT.

## Method

Every OPEN / IN PROGRESS / DEFERRED row (27 rows) re-checked
against main 6a44113: merged proofs since the prior read-only
audit at c5470b2, HANDOVER entries, coordinator log (source of
truth where the register lagged). Cited hashes in non-CLOSED
rows verified as ancestors of main: 53 hashes, all ancestors
except `85c4783` in R2-21's refresh3 note, which is not an
object in this repo (flagged in-row; R2-21 closure rests on
the later merged proofs). Counts by table-row parser before
and after.

## Counts

- Before: 183 rows = 156 CLOSED / 16 OPEN / 3 IN PROGRESS /
  8 DEFERRED. (Prior audit at c5470b2: 179 = 151/17/3/8; the
  register had since gained RR4-1, ANCHOR-1, RR4-4, RR4-7 as
  CLOSED-pending rows and several track-applied flips.)
- After flips + THR-A split: 184 = 163 / 11 / 2 / 8.
- After new rows: **189 = 163 CLOSED / 16 OPEN / 2 IN
  PROGRESS / 8 DEFERRED.**

## Flips to CLOSED (proof cited in-row)

- **RR3-1** thread reachability: merged e29f6a3, generalised
  RR4-4 81a4c6b. Remainder split to RR4-5.
- **R2-21** farming/animal breadth: last remainder
  milk-completion merged 2b0180e (irrigation b5a0301, yield
  4b59fb9, animal history fecef08 before it). Follow-up
  RR4-6.
- **R2-31** observations channel: story beats merged 04af1c8.
- **THR-D** cap-6 measurement: merged 1aba92d, closable as
  measured (tokens/action halved, wall/failure not better;
  repetition split to RR4-9). No longer blocked by RR3-8.
- **THR-E** pending-work observability: merged 1aba92d,
  workqueue_render journaling; post-deploy journal spot-check
  owed to coordinator (not a bar).
- **VG-12** fall-in-backoff: merged 3085563 + deployed;
  organic fall-in-backoff still never observed.
- **THR-A** split out of THR-E's row (was nested) as its own
  CLOSED row, merged 1aba92d; bar-3 remainder is RR4-8.

## Staying open (annotated in-row)

R3-P1-4, LP-18, VG-39 (diary cluster, gated RR3-8);
R2-1 (single-run block+change owed, reachable after
game-tick waits 5c16f8f); R2-6 + R2-35 (84d scripted baseline
72e0865 scored, verdict NOT CLOSED either row); R2-16
(justice_active/interrogation/guild-export/literal crime);
R2-28 (no-suggestion/idle capture, unverifiable routes);
R2-32 (in-meeting read, FB/hospital/natural-siege use cases);
LP-26/VG-49 (claim leg 7af446f + meal 6a44113 proven, stress
trend still rising, category-0 recovery + PrayOrMeditate
open); RR3-5 (approved, running); RR3-8 (Mikey decision).

DEFERRED re-verified: R3-P2-6, R3-P2-7, R2-22, R2-24, R2-34
(439 UNVERIFIED lines in docs/*.md, was 444), DOCS-1, VG-7,
LLC-1.

## New rows

RR4-5/RR4-6 reuse the unused numbers from the prior audit's
RR4-1..7 proposal; its text for 5/6 was never recorded in the
register or coordinator log, so these are re-derived from
current proof limits, not the original proposals (stated in
the register).

- **RR4-5** reachability remainder: other stock
  (drink/food/bars/leather) headline-counted, per-material
  reach not probed (rr4-4 named limits).
- **RR4-6** diary pet-death owner naming (animal-history /
  milk-completion follow-up).
- **RR4-8** THR-A bar-3 postcondition-fail half unit-pinned
  only (thr-ade A3).
- **RR4-9** model cross-turn repetition: outcome feedback
  does not stop unchanged re-proposal (thr-ade: 53% failure,
  all repetition).
- **RR4-10** per-task wait budgets: brew/cook 600-tick
  timeout-read watch after game-tick waits.

## Queue (survival-first)

1. RR3-5 safety-net remainder (approved 2026-12-14, running)
2. LP-26/VG-49 category-0/sole-citizen recovery,
   PrayOrMeditate route, stress trend falling
3. R2-1 single-run block + model changes course
4. R2-16 justice_active flip, interrogation, guild/export
5. RR4-9 cross-turn repetition feedback
6. R2-35/R2-6 model multi-day + natural siege-through
   benchmark; two-year headline suite
7. R2-32 live in-meeting read; FB/hospital use cases
   (hospital chain already running)
8. R2-28 no-suggestion/idle capture
9. RR4-5 reachability remainder
10. RR4-10 per-task wait budgets

Then RR4-6/RR4-8, the diary cluster gated on RR3-8 (Mikey's
re-enable decision; also R3-P2-6 clean-base decision), and
the DEFERRED set.

## Gate

Docs-only change (this file + HANDOVER entry; register is
outside the repo). No scratch stack was started, so no
teardown applies. Offline suite, exact AGENTS.md invocation: 9359 passed,
3 skipped, 13 deselected, 1981 subtests (771.82s, rc=0).
Ruff clean (src/ tests/ scripts/). Pre-push self-review
done: full diff re-read as critic (HANDOVER entry + this
file; register annotations checked row-by-row, parser
counts verified 189=163/16/2/8, no flip without in-row
proof, no pipe characters introduced into table cells).
No findings.
