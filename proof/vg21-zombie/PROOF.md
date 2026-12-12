# vg21-zombie — workshop removeJob zombie mechanism (VG-21)

Base: main `94ec465` (vg234 merge). Branch `track/vg21-zombie`,
worktree `~/workspace/df-agent-harness-worktrees/vg21-zombie`.
VM only; scratch stack Xvfb :98 / DFHack RPC 5001 / daemon HTTP
8770, state dir `scratch/vg21-zombie/state` (main checkout), DF
dir `scratch/m2-embark/df`, save = fresh copy of
`saves-clean/region2-00125-04-01-clean` as `vg21-clean`
(125-04-01, tick 101323, 7 citizens; carpenter's workshop #7,
carpenter Lor 5410 CARPENTER idle, wood logs on the workshop
tile). Daemon loop-paused, diary off, intervals parked. Main
fort Zokunthob (:99/5000/8766, DF pid 8192 throughout) never
touched. No merge/push/deploy. Scripts beside this file:
`bringup.py`, `probe_vg21.py` … `probe_vg21f.py`.

## Verdict

**Not a zombie. Head-of-line dispatch + a removeJob that does
not remove.** Workshop dispatch considers the head of
`building.jobs`: a head job nobody present can claim blocks
every valid job behind it indefinitely. `dfhack.job.removeJob`
is the job cancel vmethod — it detaches attached items but
leaves the job in both `building.jobs` and `world.jobs.list`,
still listed and still blocking. Nothing was ever deleted;
the original VG-21 reading ("removeJob deletes the struct,
the listing lingers") is wrong. Game side: head-of-line queue
order (intended) + cancel semantics. Harness side: the
fixture-drift queue created FireCatapult jobs on a Mechanics
workshop (no SIEGEOPERATE dwarf in that fort), and the
cleanup call chosen could not take them off the list. Fix is
harness-side, below; dispatch resuming after the fix is
live-proven (legs 5–6). **VG-21 closable** pending coordinator
gate (register flip is the coordinator's).

## Live legs (all scratch, game paused between legs)

**Leg 1 — baseline + removeJob on a valid job**
(`probe_vg21.py`). make_bed #87 claimed by Lor within one 5 s
poll, completed, bed 1→2. make_chair #89 queued, `removeJob`
returned true with **zero scalar/flag diff** and the job in
both lists; unpaused, Lor claimed and completed the chair,
then the make_door #90 behind it (door 1→2). removeJob on an
unclaimed workshop job is a no-op.

**Leg 2 — exact VG-21 shape** (`probe_vg21b.py`). FireCatapult
head #92 (WOOD job_item, material available — shortage cannot
be the blocker) + make_bed #93 behind it at workshop #7, no
SIEGEOPERATE citizen. W1 (no removeJob yet): bed unclaimed
for **9,124 ticks** (107500→116624), Lor idle throughout.
`removeJob` → true, job still in both lists, scalars identical
(the one `posting_index` change traced to tick processing,
leg 3A). W2: bed unclaimed another **9,077 ticks**
(116624→125701). Erase head from `building.jobs` only: bed
claimed within one poll (≤549 ticks), completed, bed 2→3.
Head #92 remained in the world list at erase time and had
self-cleaned from it by tick 145196.

**Leg 3 — discriminators** (`probe_vg21c.py`).
A: removeJob immediate diff (paused, zero ticks) = none.
Full cancel candidate — erase `building.jobs` entry + unlink
world-list node, struct **not** deleted — head absent from
both lists, bed claimed/completed, no crash in any later leg.
B: suspended valid head (make_chair suspended) does **not**
block: bed behind claimed/completed, chair completed after
resume. C: mismatched-but-claimable head
(ConstructMechanisms at Carpenters) cleared itself and the
bed dispatched — plain-job dispatch is labor-gated, not
workshop-subtype-gated. D: bare CustomReaction head (no
job_items) claimed and cleared vacuously, bed dispatched
after.

**Leg 4 — removeJob semantics** (`probe_vg21d.py`). Claimed
make_bed (fetching, items=1): removeJob detached the item
(items 1→0), worker/refs/listing untouched; Lor re-fetched
and completed it (bed 7→8). BringItemToDepot-shaped job:
removeJob detached its Hauled item (1→0) and the job
self-cleaned from the building list within one poll, item
unmoved — so the existing `act_trade.lua` rollback
(depot.jobs erase + removeJob) actually works and was left
alone. Erase+unlink rollback shape: never claimed.

**Leg 5 — shipped repair + guard** (`probe_vg21e.py`). First
run self-cleared: migrant Zasit 1714 has SIEGEOPERATE and
claimed all three FireCatapult heads — dispatch is
labor-gated, refining the mechanism (poison = head nobody
present can claim). Manufacture recorded: SIEGEOPERATE
disabled on Zasit to restore the original fort's condition.
Re-poisoned with 3 FireCatapult heads #140–142 + bed #143:
blocked 4,944 ticks (152827→157771), carpenter idle.
`act_job.lua` guard refused a 4th siege job on workshop #7
("job_type FireCatapult is a siege-engine job and building
#7 is not a SiegeEngine: it would block the building queue
(VG-21)"), creating nothing. `actions.repair_workshop_jobs`
removed exactly #140–142 (scanned 1 building / 4 jobs,
unrepairable []); bed claimed within one poll, completed.
Second scan clean (removed []).

**Leg 6 — daemon startup scan** (`probe_vg21f.py`). Poisoned
head #148 + bed #149, game paused; scratch daemon restarted
on the new code (pid 14835→16909, stack re-recorded). Startup
scan removed #148 before ready; journal `daemon_events` id
48 `workshop_jobs_repaired` "[(7, 148, 'FireCatapult')]".
Bed claimed within one poll, completed, bed 8→9.

## Fix

- `lua/repair_workshop_jobs.lua` + `actions.repair_workshop_jobs`:
  scan every building's jobs; erase strict poison only — a
  siege-engine job (Load/Fire Catapult/Ballista, live ids
  137–140) on a non-SiegeEngine building, or a building.jobs
  entry absent from the world list — and only when unclaimed
  (no UNIT_WORKER ref, no attached items; claimed poison is
  reported unrepairable, untouched). Erase + world-node
  unlink; struct never deleted (unlink+delete crashed DF
  once). Malformed helper report fails closed in Python.
- Daemon: scan at start, planner-tick gate, and tick-end
  unpause gate while pending; re-pended on fort change.
  Never pauses the loop or blocks unpause (poison stalls a
  workshop, it does not crash DF); removals journaled,
  failure/unrepairable journaled once per distinct signature.
- `act_job.lua` guard: refuse siege-engine job types on
  non-SiegeEngine buildings before creating anything.
- False "removeJob zombie" claims corrected in actions,
  catalog, daemon, act_job_suspend.lua, repair_itemdef_jobs.lua,
  docs/ACTIONS.md. `act_trade.lua` rollback left as-is
  (leg 4: it works).
- Tests: `tests/test_vg21_workshop_zombie.py` (11 tests):
  wrapper contract + malformed fail-closed, Lua shape
  (erase/unlink, never delete/removeJob, claimed guard),
  act_job guard before creation, siege names/ids vs the
  live-grounded runtime-enums fixture, daemon gate lifecycle
  (clean/empty/removal/unrepairable/failure, loop never
  paused).

## Gate

- Offline suite (exact AGENTS.md invocation, worktree with
  main checkout's .venv; `URIST_STATE_DIR`/`URIST_SAVE_DIR`
  pointed at empty dirs so install-supervisor's live-save
  preflight takes its fresh-clone skip instead of resolving
  the live pointer against the worktree's empty save dir —
  without the seams those 8 tests exit 7 in any worktree,
  and pass on main): **8395 passed, 2 skipped, 13 deselected,
  1934 subtests passed** (400 s). First run also caught the
  catalog-size pin (47020 ≥ 47000) from the longer suspend
  constraint; trimmed, re-ran green.
- Ruff: `ruff check src tests scripts` clean.
- Self-review: re-read full diff as critic. Findings: daemon
  gate journal spam on repeated failure/unrepairable —
  fixed with signature dedupe before commit. No other
  findings: untrusted Lua JSON validated in the wrapper;
  claimed poison never erased; guard fires pre-creation;
  no new public endpoint (internal repair, like
  repair_itemdef_jobs).
- Teardown: `teardown_scratch.py teardown` rc=0 — daemon
  16909 SIGTERM graceful, DF 14799 SIGKILLed, Xvfb 14780
  SIGTERM, "stack 'vg21-zombie' is DOWN (all pids gone, ports
  free)"; `check` rc=0, all three PIDs down, 5001/8770 free,
  X98 socket gone. Main fort DF pid 8192 still up on
  :99/5000/8766, untouched.
