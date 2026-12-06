# STATE — gather-family-cold-cache

Branch `track/gather-family-cold-cache`, base origin/main `c6d96b4`.
Worktree `/home/mikey/urist-worktrees/gather-family-cold-cache`.
Status: fix implemented + live-proved BEFORE/AFTER + tests green
(full suite pending at write time — see "Gate" below).

## Diagnosis (from evidence, before any code change)

Two bundled symptoms, two different causes. Neither is what the
follow-up first guessed.

### Symptom 1 — gather family absent on a cold cache

**Cause: the A/B arms ran with the daemon loop PAUSED, and the
fc19146 warm-up lives inside `_planner_tick`, which never runs
while the loop is paused.**

Evidence:
- A/B arms ran 2026-12-05 21:09–21:40 PT on commit `69657e1`.
  `fc19146` (merged 02:33 PT) and `ef5dcb6` (merged 03:07 PT) are
  both ancestors of `69657e1` — the A/B did NOT predate either
  fix. "A/B predated fc19146" is ruled out.
- Both A/B arm configs have `"loop_paused": true`
  (`~/.config/df-agent-harness-scratch-ab-{a,b}/config.json`).
  `m1_driver.py:1220` requires the loop paused. `_planner_tick`
  (`daemon.py:3418`) returns immediately when `_loop_paused`.
- Both A/B journals (`daemon_events` census): 106 rows each,
  zero `gather_box_diag` rows, zero `decisions` rows, zero
  planner-tick rows of any kind. `_derive_gather_box` NEVER ran
  in either arm — not once per tick, not even once.
- Consequence: `_gather_box` / `_gather_brewable_unmarked`
  stayed `None` for the whole run. The HTTP `/v1/snapshot`
  route (the only snapshot producer in driver mode —
  `_last_http_snapshot` is only populated by `_record_snapshot`,
  which only runs in `_planner_tick`) falls through to a fresh
  collect every fetch and assembles with the daemon's cached
  (None) gather values. `affordances._gather` returns None on a
  None box / non-int count, so:
- Arm B snap0 (`armB_snap0.json`, tick 109713, fresh=True):
  Affordances section present, 5 ready + BLOCKED
  garments/slab/smelt/forge/charcoal + build + farm — NO gather
  line at all. No `Gather:` line in the snapshot text either.
- Arm B tick snapshots 1–5 (armB.jsonl): Affordances section
  present in all five, gather line in NONE of them. The absence
  is not a snap0-only / tick-1-only hole — it lasts the whole run
  in driver mode.
- The fc19146 warm-up is therefore NOT sufficient for driver
  mode: it fixes the live-loop (planner-tick) path only. The
  follow-up is NOT closed by fc19146 as a side effect for
  loop-paused operation — a fix was needed.

### Symptom 2 — arm B re-gathered the same dead shrubs 3x

**Cause: `task:gather` anchors deterministically on the first
shrub in probe world order, which on this fort is dead — and the
ef5dcb6 refusal fired correctly every time, but its remedy (the
snapshot's gather box) was absent (symptom 1), so the model had
nowhere else to go.**

Evidence (armB.jsonl):
- t1, t3, t5 `task:gather` all ok=False, identical reason:
  "all 2 shrub(s) in [15, 19, 65, 25, 29, 65] are dead (POTATO,
  SOYBEAN) — dead shrubs never yield a GatherPlants job; gather
  live shrubs instead (the snapshot's gather box) or pick a
  different site".
- The refusal (ef5dcb6) worked exactly as designed: it fired
  BEFORE marking, named the species, burned no 60 s timeout,
  spawned no jobs. It is NOT the bug — untouched.
- The task handler (`daemon.py` `_run_task`, gather branch)
  does NOT use `_derive_gather_box`: it probes the surface and
  builds "a 10x10 box around the first shrub found (the probe
  returns them in world order, so this is deterministic for a
  given fort state)". On the pristine 337-04-08 fort that first
  shrub is dead, so every `task:gather` re-derives the same dead
  box. (Arm A, at a later tick with a changed field, derived a
  different first shrub and its task:gather succeeded — the
  handler CAN find live shrubs; the pristine start state just
  happens to lead with a dead one.)
- The refusal's remedy points at the snapshot's gather box,
  which symptom 1 removed. The model re-proposed the identical
  task because it had no live box in view.
- Fix target is symptom 1, not this handler: with the gather
  family rendering (live box + count), the refusal's remedy
  becomes actionable and the model can `designate_gather` the
  snapshot's box instead of re-running `task:gather`. The task
  handler's shrubs[0] anchoring and the refusal itself are
  out of scope for this track (brief: dead-shrub re-gather is
  evidence, not the fix target). The family fix does not change
  `task:gather`'s own behaviour — it still anchors on shrubs[0]
  and still refuses a dead box; what changes is that the model
  now sees a live box to use instead.

## Fix

`src/dfagent_harness/server/routes_observe.py::snapshot`,
fresh-collect path, before `assembler.assemble(...)` (+31 lines):
when the daemon's loop is paused, derive the gather box once per
fetch from the just-collected state (`_derive_gather_box`, under
`ctx.rpc_lock` + `paused_read`), storing it on the daemon like
the tick does. Precedents: fc19146 (derive before the first
snapshot; one derivation per tick; None renders no line, never a
guessed box) and VG-16 ghosts (same gap class — cache warmed
only in the tick path, cold when the loop is paused — derived
LIVE from the just-collected state in the route).

Rules kept:
- Never derived when the loop is running — the tick owns the one
  derivation per tick, and a pre-first-tick peek keeps today's
  cold read (the tick warms it moments later).
- One derivation per fetch while paused (each fetch is one
  decision tick in driver mode) — freshness, not cold-only: a
  frozen cache would keep reporting a picked-out box after the
  model gathers from it. Live proof of freshness below (box
  moved after designate).
- A failed derivation (probe error, ReadRefused) leaves the
  cache cold: no family, never a guessed box. `getattr` guards
  (`_loop_paused` default False, `_derive_gather_box` callable
  check) keep older stub daemons working — the existing
  `test_snapshot_passes_gather_box_and_count` pass-through is
  untouched.
- `paused_read`: the probe is a world-state read, so it runs
  verified-paused like the collect (the route's collect already
  restored the entry pause state, so the derivation re-verifies
  it). No timeout lengthened, no guard weakened.

## Live proof (scratch, same fort, true restarts)

Rig (own only): display :104, RPC 5004, HTTP 8776, state dir
`~/.config/df-agent-harness-scratch-gfcc`, DF copy
`scratch/gather-family-cold-cache/df`, pristine save
`gen2-region7-00332-0-00337-04-08` (337-04-08, 32 citizens,
drink 828). Bring-up/teardown: `proof/gather-family-cold-cache/
rig_up.py` / `rig_down.py`. Live daemon (8766) / S2 untouched.
Daemon started with `loop_paused=true` pre-seeded in config.json
so no planner tick could warm the cache before the check.

- BEFORE (origin/main code, full rig restart):
  `proof/gather-family-cold-cache/snap_before.json` —
  tick 109713, date 337-04-08, fresh=True. Affordances section
  present, NO gather line; no `Gather:` line in the text.
  Journal: 0 `gather_box_diag` rows, 0 decisions,
  `loop_paused=True` from boot. Fetch took 79.4 s.
- AFTER (this branch, full rig restart, same fort/tick):
  `proof/gather-family-cold-cache/snap_after.json` —
  tick 109713, date 337-04-08, fresh=True. Affordances:
  `ready: brew, craft, carpenter, weave, gather`. Gather line:
  `Gather: gather plants at [181, 159, 65, 191, 169, 65]
  (designate_gather) — 501 unmarked brewable shrubs there.`
  Fetch took 92.2 s (derivation ≈ +13 s on the first fetch,
  against a 30–40 s+ collect). Journal: exactly 1
  `gather_box_diag` row:
  `levels=[65, -1] centre=(106, 97); z65: ok=True total=1061
  unmarked=1061 brewable_unmarked=501 dead=769; z-1: ok=True
  total=0 unmarked=0 brewable_unmarked=0 dead=0;
  box=(181, 159, 65, 191, 169, 65)`.
  The Gather line still carries the box on tick 1 — no
  regression on fc19146 (same assemble inputs, same line).
- Bonus end-to-end (`designate_check.py`,
  `snap_after_gather.json`): `designate_gather` on the AFTER
  box → ok=true, "marked 21 shrub(s) in [181, 159, 65, 191,
  169, 65]; 18 GatherPlants job(s) spawned". A second snapshot
  fetch then renders `Gather: gather plants at [31, 58, 65, 41,
  68, 65] — 493 unmarked brewable shrubs there`, family still
  `ready: ... gather` — the per-fetch derivation re-runs and the
  box moves once the shrubs are marked/jobbed (501 → 493).
  The family box is actionable, and the remedy the sterile-shrub
  refusal names now exists in the snapshot.

## Gate

- New tests `tests/test_snapshot_gather_cold_cache.py`: 6 passed
  (loop-paused cold derives once; loop-running cold never
  derives; loop-paused warm re-derives fresh; derivation failure
  keeps the cold cache; rendered family present / absent).
  Fixture box/count are the live-observed AFTER values
  ((181, 159, 65, 191, 169, 65) / 501).
- Full offline suite (exact AGENTS.md invocation):
  **6937 passed, 2 skipped, 13 deselected, 1519 subtests passed
  in 219.71 s** (2026-12-06 ~00:46 PT, worktree).
- Ruff: `ruff check src scripts tests` (the CI scope) — clean;
  `ruff check` also passed on the two changed files earlier.
  `ruff format --check` is NOT the gate and fails repo-wide on
  pre-existing style (ruff.toml: F rules only, no format
  enforcement).

## Files

- `src/dfagent_harness/server/routes_observe.py` (the fix)
- `tests/test_snapshot_gather_cold_cache.py` (6 tests)
- `proof/gather-family-cold-cache/`: `snap_before.json`,
  `snap_after.json`, `snap_after_gather.json`, `rig_up.py`,
  `rig_down.py`, `snap_check.py`, `before_state_check.py`,
  `after_state_check.py`, `designate_check.py`,
  `load_pristine.py`, `verify_pristine.py` (copies of the A/B
  proof scripts), `snap0_inspect.py`, `ab_gather_rows.py`,
  `ab_tick_snaps.py`, `ab_journal.py`, `ab_journal_census.py`
  (A/B diagnosis evidence scripts).

## Teardown

Scratch rig torn down after proof (daemon 8776, DF :104, Xvfb
:104 stopped via `proof/gather-family-cold-cache/rig_down.py`).
State dir `~/.config/df-agent-harness-scratch-gfcc` left on disk
(run record: 2 `gather_box_diag` rows — one per fetch, AFTER
snapshot + post-designate snapshot). The DF copy + pristine save
remain under `scratch/gather-family-cold-cache/`; re-bring-up
with `proof/gather-family-cold-cache/rig_up.py`.
