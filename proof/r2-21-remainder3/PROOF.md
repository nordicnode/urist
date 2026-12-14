# R2-21 remainder3 — seed reserve, milk completion, lye potash route

Branch `track/r2-21-remainder3` off main `413600b`.
Probe: `proof/r2-21-remainder3/probe.py` (legs A, C, C2,
C4, B, B2 in run order; C3 was superseded by C4 after the
direct-job disproof below). Scratch stack record:
`~/workspace/df-agent-harness/scratch/r2-21-remainder3/stack.json`
— display `:173`, DF RPC 5073, HTTP 8863 (no daemon),
DF pid 64368, Xvfb pid 64325. Save `r2213-zok` copied
from the r2-21-remainder2 scratch DF (Zokunthob, loaded
1052-02-08, 19 citizens, drink 510, food 389, wood 12,
plot #5 3x3 crop RYE, yaks 10133/10134 milk-ready,
3 empty buckets, ash/potash/lye 0, no farmer's workshop /
ashery / wood furnace, no MILK holder).

Subset chosen by survival value: seed-reserve (next-season
famine cooked today), milk-completion (planner queued,
never completed), lye potash route (make_lye had no
JOB_SPEC; planner soap rule dormant since 2026-12-04).
Irrigation deferred (below).

## Leg A — seed reserve (live)

Natural breach on the save: plot #5 3x3 RYE, RYE seeds 10,
reserve 9 tiles + 5 bank = 14, RYE plant 104u inedible
brewable cook-allowed. `seed_reserve_rows` read it
breached; `decide()` on a real collect emitted P2
`kitchen:seed-reserve:RYE`; executed exactly: exclusion
row -1 -> 110, kitchen section read RYE cook ban back
(plant_brewable true, seed_cook_ban 110). Second
`decide()`: neither the ban nor a K3 clear (drink 510 —
K3 would have cleared a brew-stock ban; the reserve
guard holds it). Non-brewable leg: CABBAGE cook ban set
via harness, kitchen section read it with
plant_brewable=false (kitchen.lua widened — before, a
non-brewable cook ban was invisible, re-fired every tick
and could never be cleared), then cleared.

## Leg C — lye chain + potash-from-lye (live)

Wood furnace #22 built, make_ash x3 (ash 0->3),
construct_blocks_wood, ashery #23 built (bucket
component: empty buckets 3->2). `decide()` emitted P4
`production:make_lye` (ash 3, buckets 2, lye 0);
executed: lye_units 1, LIQUID_MISC token LYE stack 1
dimension 150 (token live-verified; stocks lye_units /
milk_units headlines added). make_bucket + make_lye x2:
ash 0, lye 3. Refusals live: make_lye x2 with 1 empty
bucket (shortage naming make_bucket), make_lye at ash 0
(shortage naming make_ash).

Direct MakePotashFromLye queue_job DISPROVED: LIQUID_MISC
q1 mat 11/-1 cancelled "Needs lye" (matinfo.find LYE =
11/-1, the item carries 11/0 — resolve_material.lua now
grounds an index -1 in a live item); q1/q150 mat 11/0,
lye_bearing flag, and BUCKET shapes all vanished
producing nothing, lye untouched. Manager order route
works (exploration order x1: lye 3->2, potash 0->1), so
the planner orders MakePotashFromLye, never queue_job —
the SmeltOre precedent; no JOB_SPEC. Planner leg (C4):
potash bar forbidden (simulates spent, disclosed),
fertilizer_decisions on the real summary emitted
`food:potash-lye` manager_order_create amount 1 (lye 2,
one kept for soap), executed: lye 2->1, potash_units
0->1, unforbid read potash 2. Two suspended stale
experiment jobs initially silenced the route —
fertilizer job counting now ignores suspended jobs
(removeJob does not remove unclaimed jobs, VG-21).

## Leg B — milk completion (live)

Food is 389 on this save, so eat_crit was staged by
argument to animal_decisions on the real herd + summary
(disclosed; the herd, workshops, buckets and jobs are
real). Bucket gate: all buckets forbidden
(bucket_units 0) with farmer's workshop #24 built by the
planner's own build decision — planner emitted
`food:milk-bucket` make_bucket at carpenter's #3 and no
milk queue. Unforbidden: planner queued milk_creature x2
at #24 (jobs 3671/3672) but no MILK holder existed and
the labor toggle never fired — lite collect citizen_list
carries no labors field. Fixed: unknown labors read as
no known holder. Re-decide emitted `labor:MILK:10122`;
executed; milk completed: milk_units 0->1,
milk_ready [10133, 10134] -> [10134], LIQUID_MISC
CREATURE:YAK:MILK stack 1.

## Planner / wiring

- seed_reserve.py: reserve = plot tiles + 5 bank per
  grown crop; K-seed P2 cook ban at/below reserve with
  the K1 last-food guard; K3 drink-recovered clear
  skips breached crops (food-critical still clears).
- Milk gates: known-zero buckets make a bucket first;
  no known MILK holder enables MILK beside the queue.
- make_lye JOB_SPEC (188, per-item ASH token + any
  bucket; queue_job per-item resolve_token support);
  planner rule 6 un-dormanted (one lye bucket kept:
  ashery + ash>=2 + bucket + lye known-zero, P4).
- Fertilizer lye route: no ash + lye>=2 + ashery +
  manager present + no pending order -> manager order
  MakePotashFromLye amount min(lye-1, cost); ash route
  preferred; suspended jobs do not block.
- stocks headlines lye_units/milk_units; soap_ledger
  reads lye_units; kitchen.lua emits all PLANT cook
  bans with plant_brewable; catalog make_lye row
  (full 55,090 / live 54,267, cap 55,200 unchanged).

## Tests

- `tests/test_r221_remainder3.py`: 20 tests, live-grounded
  fixtures (plot #5 RYE, yaks 10133/10134, lite citizens).
- `test_make_lye_never_fires_without_job_spec` rewritten
  to the un-dormanted contract.
- Full offline suite (exact AGENTS invocation): 9133
  passed, 2 skipped, 13 deselected (first run 9128 + 5
  audit-table failures — industries LYE_COUNT reason,
  outcome/postcondition allowlists, suspended_job
  labor/materials rows — all fixed to precedent).
- Ruff `src tests proof/r2-21-remainder3/probe.py`: clean.

## Remainder (honest)

R2-21 stays OPEN: irrigation (bucket brigade needs
pit/pond pond-setting + a mud read; flood risk — not
attempted this track), yield-stack measurement,
remaining UNVERIFIED marks, per-animal history,
work-animal assignment to a dwarf, restraint assignment.
Seed reserve protects the plant half only (seed items
rely on the vanilla 110-row cook ban; no seed stockpile
placement). Soap making itself (MakeSoapFromTallow
reaction) not wired — lye stock + allocation only.
Milk eat_crit was staged by argument (food 389 live);
the bucket/labor gates and completion are real.

## Teardown

Scratch :173/5073 torn down via teardown_scratch.py
teardown rc=0, check rc=0: DF pid 64368 and Xvfb pid
64325 gone-confirmed, ports 5073/8863 free, display
:173 socket free. Main fort untouched (DF 23439 still
running).
