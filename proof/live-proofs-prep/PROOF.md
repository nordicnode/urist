# live-proofs-prep (queue item 4) — proof prep

Track `track/live-proofs-prep`, base main `37abcae`, worktree
`~/workspace/df-agent-harness-worktrees/live-proofs-prep`.
VM only. **No DF/daemon/scratch stack was started** (G2 track
has the scratch slot; main stopped after fort fall) — nothing
to tear down. Offline audit/prep only; no merge/deploy/push,
coordinator gates. None of the four items is live-proven by
this track; each stays OPEN until its scratch run lands
(uniform bar).

## Per-item status (cited, not invented)

| Item | Merged | Register/HANDOVER | Live proof owed |
|---|---|---|---|
| Burial (G1/VG-37) | `99d331c` (branch `bc3db2d`) | HANDOVER 2026-12-11: "live scratch proof owed for burial" | ConstructCoffin dispatch+completion, 47.x tomb fields + assignment/haul, corpse/coffin loose counts, occupant_id, ghost bar, idempotence |
| Wells (R2-12) | `d487df7` (branch `d8da4c6`) | Gap R2-12 OPEN, refresh 2026-12-12: "stays OPEN until scratch run; pumps/reservoirs still open breadth" | Well constructBuilding + 4-component job, ConstructBlocks/MakeChain dispatch, site probe shapes, loose counts, Drink/GiveWater use, negatives. Pumps/reservoirs: unmerged `track/r2-12-wells` `4d1bf8d` pure logic, never wired — separate wiring track, NOT proved by a well |
| task:* (G6) | `6ebb857` (branch `695d439`) | Gap G6 OPEN, refresh 2026-12-12: "NOT live-proven, G6 stays open until scratch run" | One llm-credited task:brew tick executed live + broken-precondition twin, no rule fallback (offline stub chain already proven) |
| small-fixes bare Make* | `97d8096` (branch `5153bfd`) | HANDOVER 2026-12-11: "MakeShield/Ammo/TrapComponent/Toy/Tool bare-order guards, live check owed on scratch" | Per-type bare render/dispatch (may abort DF — fresh save copy per type) + named dispatch/product + garment cancel names; then guard/repair-scan adjustment per evidence |

Ready-to-run sequences (common scratch stack, preconditions,
assertions, negatives, teardown, record template) appended to
each item's existing PROOF.md:
`proof/corpse-burial-route/PROOF.md`,
`proof/wells-water-security/PROOF.md`,
`proof/task-actions-live-loop/PROOF.md`,
`proof/small-fixes-dec11/PROOF.md`.

## Offline gap found + fixed

`manager_order_create` (shared by burial ConstructCoffin,
wells MakeChain, small-fixes Make* guards) malformed-input
holes, probed offline on `37abcae` before fixing:

- `amount="2"` crashed `TypeError`; `amount=True/1.5` reached Lua.
- `job_type=["MakeShield"]` crashed unhashable on the itemdef
  lookup; `job_type=None/73` reached Lua.
- `mat_index="x"/True/1.5`, `mat_type=-2` reached Lua.
- **`SmeltOre mat_index=-1` bypassed the bare-order guard**
  (it checked `is None`; -1 IS the bare unknown-material shape).
- `ore_index.lua` malformed/missing `index` -> `KeyError`;
  `act_order.lua` malformed `id` / non-dict `manager_orders`
  entries -> `KeyError`/`AttributeError` on read-back.
- `_helper_or_fail`: non-string helper `error` crashed on
  `error.startswith`.

Fix in `actions.py`: named precondition refusals for all of
the above (nothing written), verification failure on
malformed read-back. Burial/wells pure modules and task:*
validator/route were probed malformed (non-dict summaries,
bad sites/workshops/kwargs) — already safe, no change.

## Offline verification

- New `test_malformed_order_inputs_refused` (14 shapes):
  fails on base `37abcae` (14 subfailures), passes with fix.
- Focused: garment+burial+wells+job-type-names **65 passed,
  40 subtests**; task/order selection **20 passed**.
- Ruff clean on touched Python. Full offline suite NOT run
  (focused + ruff per assignment; coordinator gate owes the
  exact AGENTS.md invocation on the merged tree).

## Scratch / teardown

No scratch stack started. Nothing to tear down.
