# small-fixes-live — PROOF

Base: main `700a5a8`. Branch `track/small-fixes-live`, worktree
`~/workspace/df-agent-harness-worktrees/small-fixes-live`.
VM only; scratch stack :98 / RPC 5001 / HTTP 8770, state dir
`~/.config/df-agent-harness-scratch-small-fixes-live`. Main fort
Zokunthob (:99/5000/8766) never touched by this track. No
merge/push/deploy.

Owed item (proof/small-fixes-dec11/PROOF.md ready-to-run
sequence): per-type bare MakeShield/MakeAmmo/MakeTrapComponent/
MakeToy/MakeTool manager-order behaviour bypassing the Python
guard, named-order dispatch/product, garment cancel names; then
guard/repair-scan adjustment per evidence.

## Scratch precondition

Base save `region5-00243-12-18` (Udibendok, 243-12-18,
6 citizens, manager Minkot Seshrakust appointed, carpenter/
craftsdwarf/mason/still/kitchen, wood 436, no forge, no bars,
no manager office). Prepared once, then copied fresh per leg:
labors enabled on all citizens (Lua), forge #20 / bowyer #21 /
leatherworks #22 / clothier #23 built through `build_workshop`,
chair #24 placed and assigned as manager office
(`assign_office.lua`, "Meager Office"), and setup materials
created with `dfhack.items.createItem` (10 granite boulders,
30 iron bars, 30 charcoal bars, 10 tanned leather, 10 cloth —
scratch precondition manufacture, recorded here, not harness
behaviour). Quicksaved as `sf-prepared-base`; every leg below
ran on a fresh copy of it (`sf-bare-<type>` / `sf-named-<type>`),
loaded paused via `reload_fort.py --exact --force --df-dir
scratch/m2-embark/df --df-port 5001 --display :98`
(PROBE-OK df=v0.47.05 dfhack=0.47.05-r8). Scratch daemon
loop-paused throughout; bare orders created via `act_order.lua`
directly (item_type/item_subtype/mat unset), named orders via
daemon `POST /v1/actions/manager_order_create`. Announcement
popups re-paused the game on some legs; the observer re-unpaused
(recorded per leg) — the first MakeShield attempt sat paused at
tick 397248 for its whole window and was rerun.

A VM replacement mid-track (2026-12-12 ~09:58 UTC) killed every
process including the main stack (supervisor units gone) and
the scratch stack between the named MakeTrapComponent and
MakeToy legs. Scratch was rebuilt on the same ports/display
(Xvfb 1910, daemon 4425) and the remaining legs rerun. Main
stack recovery is the coordinator's (recover.sh +
install-supervisor.sh per AGENTS.md); this track did not touch
it.

## Bare legs (order id 0, item_type/item_subtype/mat -1)

| Type | Dispatched job | Outcome |
|---|---|---|
| MakeShield (119) | job 13496 at clothier (98,98,50), worker 8171, item_type/subtype -1/-1, 0 job_items, tick 399587 | **DF died** by t=40.6 s (~10 s after dispatch poll) |
| MakeAmmo (131) | job 13496 at craftsdwarf (90,98,50), -1/-1, 0 job_items, tick 399275 | **DF died** by t=30.5 s |
| MakeTrapComponent (142) | job 13496 at clothier (98,98,50), -1/-1, 0 job_items, tick 399015 | **DF died** by t=30.6 s |
| MakeToy (125) | job 13496 at craftsdwarf, -1/-1, 0 job_items, tick 399304 | no crash in 130 s + continuation; completed **vacuously**: "Make unknown material Toy (1) has been completed.", TOY count 3 -> 3 |
| MakeTool (218) | job 13496 at craftsdwarf, -1/-1, 0 job_items, tick 399386 | no crash in 300 s; completed **vacuously**: "Make unknown material Tool (1) has been completed.", TOOL count unchanged |

Crash evidence: scratch DF pid gone at the next 10 s poll,
RPC transport error "connection closed by server while reading
8 bytes"; reload preserved the dead DF's logs under
`logs/df-crashes/` in the main checkout (e.g.
`*-20261212-094053.log` for MakeAmmo). No signal line is
recorded in the preserved stdout (22 bytes, font resize only) —
the death is established by pid-gone + transport close, the
same shape as the garment aborts, not by a captured SIGABRT
line. Derived job names read "make shield/ammo/trap
component/toy/tool" (jobs.lua derivation, never getName).

## Named legs (daemon manager_order_create, subtype resolved live from raws)

| Type | Named order | Dispatch + product |
|---|---|---|
| MakeShield | SHIELD subtype 0 (shield), iron mat 0/0 | forge job, 2 job_items; "Forge iron shield (1) has been completed." SHIELD 19 -> 20 |
| MakeAmmo | AMMO subtype 0 (bolt), iron | forge job; "Forge iron bolts (1) has been completed." AMMO 11 -> 12 |
| MakeTrapComponent | TRAPCOMP subtype 4 (spike), iron | forge job, 2 job_items; "Forge menacing iron spike (1) has been completed." TRAPCOMP 6 -> 7 |
| MakeToy | TOY subtype 0 (puzzlebox), granite mat 0/172 | craftsdwarf job, 1 job_item; "Make granite Toy (1) has been completed." TOY 3 -> 4 |
| MakeTool | TOOL subtype 10 (nest box) mat -1, then subtype 0 (cauldron), iron | nest box: vacuous (below); cauldron: forge job, 2 job_items, "Forge iron Cauldron (1) has been completed." TOOL 750 -> 751 |

Material matters for Toy/Tool: named-item-only and
willow-named (mat 420/202) MakeToy puzzlebox/toy-hammer and
MakeTool nest-box orders dispatched with 0 job_items and
completed vacuously ("Make unknown material Toy/Nest Box",
"Make willow Toy/Nest Box", counts unchanged). A material the
workshop recipe accepts (granite toy, iron cauldron) attaches
job_items and produces. Naming the item alone does not make a
Toy/Tool order productive — same vacuous shape as bare.

## Garment cancel names

Fresh prepared copy, clothier #23: make_shirt (MakeArmor 101,
ARMOR/shirt) and make_trousers (MakePants 103, PANTS/trousers)
queued via act_job.lua with product pair and CLOTH job_item
mat -1/-1 (jobs 13495/13496), all CLOTH forbidden, unpaused.
Announcements: "Minkot Seshrakust, manager cancels Make
unknown material **shirt**: Needs cloth." and "...cancels Make
unknown material **trousers**: Needs cloth." The derived names
were "make unknown material armor/pants" — **mismatch**: the
game noun is the product subtype name. Fixed in jobs.lua
(MAKE_MATERIAL_TYPES garment values are now the product
item_type; the noun is read from `getSubtypeDef`), live
read-back after the fix: derived names "make unknown material
shirt" / "make unknown material trousers", matching.

## Code change per evidence

- Guard stays for all five types (bare = abort or vacuous);
  nothing dropped from `_ITEMDEF_ORDER_TYPES_EXTRA`. The
  refusal wording now distinguishes: MakeToy/MakeTool refusals
  say vacuous completion, the abort types say abort.
- `repair_itemdef_jobs` extended from MakeWeapon-only to the
  abort types (`actions._ITEMDEF_REPAIR_TYPES`: MakeWeapon 97,
  MakeShield 119, MakeAmmo 131, MakeTrapComponent 142):
  bare ORDER removed, bare JOB unrepairable. MakeToy/MakeTool
  deliberately not scanned (bare completes harmlessly).
  Lua param `weapon_job_type` replaced by `remove_order_types`.
- `act_job.lua` ITEMDEF_JOB_TYPES gains MakeShield/MakeAmmo/
  MakeTrapComponent (direct bare job = same abort shape);
  MakeToy/MakeTool absent.
- `jobs.lua` garment cancel noun from subtype def (above).

Live verification of the new code on scratch (paused prepared
copy `sf-repair`, DF pid 19235): bare orders for all five types
created via act_order.lua (ids 0-4); `repair_itemdef_jobs`
scanned 5 orders, removed exactly MakeShield/MakeAmmo/
MakeTrapComponent (ids 0/1/2, reason "bare <type> order names
no product"), left MakeToy/MakeTool (ids 3/4); second scan
removed nothing (idempotent). Direct bare act_job.lua for
119/131/142 refused with "needs a product item_type/subtype".
Garment derived names read back shirt/trousers (above).

## Tests

- Focused: tests/test_garment_job_crash.py +
  tests/test_job_type_names.py — 27 passed, 45 subtests.
  New: Toy/Tool refusal wording (vacuous, not abort) vs abort
  types; repair params carry 97/119/131/142 and not 125/218;
  repair-type ids match the live fixture; act_job.lua refusal
  set; jobs.lua subtype-noun shape; MAKE_MATERIAL_TYPES
  key/item-type exact set.
- Full offline suite (exact AGENTS.md invocation):
  8365 passed, 2 skipped, 13 deselected, 1927 subtests;
  8 failures all in tests/test_install_supervisor.py
  TestInstallSupervisorStep2 — the known worktree-environment
  failures (pass in main checkout; recorded in HANDOVER for
  prior tracks), unrelated to this change.
- Ruff clean on touched Python files.

## Teardown

Scratch stack recorded (`stack.json` in the state dir;
final pids daemon 4425, DF 19235, Xvfb 1910). Daemon stopped,
`teardown_scratch.py teardown` rc 0 ("stack 'small-fixes-live'
is DOWN (all pids gone, ports free)"), `check` rc 0. Ports
5001/8770 free, :98 socket gone, no scratch DF/Xvfb processes.
