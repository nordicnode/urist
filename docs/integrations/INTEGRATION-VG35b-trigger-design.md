# INTEGRATION — VG-35b trigger design: why no safe controlled trigger exists on Udibendok

- **Track:** worktree `vg35b-trigger`, branch `track/vg35b-trigger`,
  base `f4955f0`. Research + design only. **No live attempt was made,
  no game mutation was made, no code was changed.** Read-only probes
  only (snapshot / jobs / buildings / units GETs on the scratch
  daemon, plus two read-only Lua probes via `scripts/lua_probe.py`
  on RPC 5001). No POSTs. No daemon restart, no merge, no deploy.
- **Background (not re-proved):** VG-35b's investigation + probe
  wiring are merged and deployed (daemon on `f4955f0`, scratch fort
  Udibendok region5, Xvfb `:98`, RPC 5001). What is still OWED is
  only the live proof: a game-suspended `ConstructBuilding` job on
  the deployed daemon — a `construction_suspended` event + a blocked
  decision within one tick, then resume `ok=1` or an aborted row.
  Scratch base rate is zero: the game has never suspended a CB on
  this fort in the observed journal.

## 0. Verdict, up front

**No safe controlled trigger exists on Udibendok with the deployed
daemon's action set.** Every wiki-grounded way the game suspends a
construction on its own (§1) is blocked on this fort by a specific,
checkable fact (§3): the reversible triggers the brief prefers
(forbid/unforbid a material, block/unblock a site) need actions the
deployed daemon does not have — no forbid/unforbid item action, no
door/floodgate/drawbridge to operate — and the fort has no doors, no
chokepoint sealable by one building, no disconnected floor in the
fort area, and no claimed item lying on a free site. The remaining
mechanisms are race- or ghost-dependent (base rate zero) or cancel
rather than suspend. Do not manufacture a trigger: the attempts
that look closest (place a workshop on a loose item; place a
workshop in a far-off sealed area) have ~zero mechanism behind them
or fail at the API layer, and would leave stray buildings for no
expected signal.

What the proof needs instead (§4): (a, preferred) a new
forbid/unforbid item action + coordinator deploy; (b) a long passive
watch for a natural suspension; or (c) a different fort with a
door/chokepoint (which still needs a lock action).

## 1. Research: when DF suspends a construction job on its own

All claims grounded in the DF wiki export
(`~/workspace/df-wiki-export/`, queried with `dfq.py`) or the repo
docs. A suspension sets `job.flags.suspend`; the job stays in the
jobs list, unworked until resumed (wiki `suspend`: "Suspending a
task prevents dwarves from working on the task but does not remove
the order").

1. **Item blocking site** — wiki page
   `dwarf-cancels-construct-building-item-blocking-site`: "The
   dwarves suspended the construction of Wall. This occurs when a
   dwarf is trying to clear the tile(s) of a building site, and
   there is an item which the dwarf is not allowed to pick up,
   lying on the ground where you want to place the building." The
   blocking causes: "the item is forbidden", "marked for dumping",
   "tasked to be used in a different building", "tasked to be
   hauled to a stockpile", "tasked to be hauled to the trade
   depot", "tasked to be used in a workshop". Cross-block: "If two
   buildings require stones located at each other's building
   sites... both buildings will be suspended upon the arrival of a
   builder, since the other's stone can't be moved." Reversal:
   "Forbidden items, however, will have to be manually unforbidden
   in order to make construction possible" — **the reversible
   trigger**. The `stone-management` page states the same rule in
   one line: "stones that are forbidden, already associated with
   another task, or placed upon the construction site after the
   designation will cause the construction to be suspended."
   The audit (`docs/vg35-suspend-resume-audit.md` §2.3) cites the
   40d Workshop text for the same mechanism on workshops: items
   claimed by other tasks ("Bring Item to Stockpile") "will cause
   the dwarf to suspend construction of the workshop" — and names
   this as the most plausible game-side story for #5953's
   suspension.
2. **Could not find path / cannot reach site** — wiki pages
   `dwarf-cancels-task-could-not-find-path` ("caused by closed and
   forbidden doors, floodgates, raised or retracted drawbridges,
   or any other physical obstruction of terrain-related nature,
   such as walls or water") and
   `dwarf-cancels-construct-building-cannot-reach-site` ("if a
   dwarf is unable to find a valid path to the construction site...
   on an unreachable z-level, across a body of water, or blocked
   in by walls or structures. Raising or retracting a bridge may
   lead to many of these messages"). This is the VG-35 #5953 shape
   (event 7712, 'Could not find path'; `probe_site.lua:17` notes a
   construction "suspends with 'Could not find path'").
   Reversible by restoring the path (unlock the door, lower the
   bridge) — **the other reversible trigger**.
3. **Creature occupying site** — wiki page
   `dwarf-cancels-construction-of-wall-creature-occupying-site`:
   "The dwarves suspended the construction of Wall. This error
   occurs all-too-often when a dwarf is trying to build a wall,
   and chooses to stand in the tile of the wall-to-be-built
   (Bug:5991)... If the builder is already standing on the
   construction site then no pathing is performed; the builder
   will simply 'choose' the construction site." Not controllable:
   it needs a dwarf standing on the site tile at build time, and
   the fix the wiki gives is cancel-and-reissue.
4. **Frightened away from a task** — wiki page `suspend`:
   "Suspension of tasks can occur either on purpose, through the q
   menu's suspend command, or can happen when dwarves are
   frightened away from a task like building a wall." Needs a
   scary creature adjacent at the wrong moment; no control over
   when it fires.
5. **Handling dangerous creature** — wiki page
   `dwarf-cancels-task-handling-dangerous-creature`: "this is
   generally a 'soft cancel' (meaning the task will be reissued to
   another dwarf eventually), however, constructions may be
   suspended, requiring player intervention." Needs a dwarf
   reassigned off animal handling mid-task; no animal handling
   exists on this fort.
6. **Material loss is NOT a suspension** — it is a cancel. Wiki
   page `dwarf-cancels-task-job-item-lost-or-destroyed`: "Urist
   McDwarf cancels Construct building: Job item lost or
   destroyed. The dwarves were unable to complete the Floor." The
   scratch journal's two old "cancels Construct Building: Needs
   silty clay" announcements are the same shape (cancel, not
   suspend). A trigger built on removing the material mid-build
   produces a cancellation, which the diagnoser reads as an abort,
   not a suspension — it cannot prove the `construction_suspended`
   half.

Note on scope: mechanism 1 and 2 are the only ones that suspend a
*workshop* `ConstructBuilding` job through a state the harness can
observe and reverse. The VG-35b proof needs a workshop CB (rule 1e3
mirrors 1e2's workshop match; an orphan CB gets journaled but no
planner decision — `INTEGRATION-VG35b-suspended-construction.md`).

## 2. Fort evidence (live, read-only, 2026-12-02 ~04:00–04:10 PST)

- Daemon: scratch, `http://127.0.0.1:8766`, loop running
  (`loop_paused: false` in
  `~/.config/df-agent-harness-scratch/config.json`;
  `allow_raw_actions: false`), game tick 325197 → 337620 across
  the session, date 244-10-19. Journal baselines at end of
  session: decisions max id 3866, daemon_events max id 3091,
  **zero `construction_suspended` rows ever** (one
  `construction_suspended_pruned`, id 2836, the VG-35 attempt-4
  eat-suspended job #14724).
- Citizens (5): Minkot #8171 (stress 99986, cat 0, idle, at
  [52,49,50], holds CARPENTER + BUILD_CONSTRUCTION, hunger 31843),
  Urvad #8174, Kogan #5074, Alåth #2351 (all cat 0), Ingish #10830
  (baby). Three ghosts haunt the fort (Aban Nishâst, Såkzul
  Stâkudåblel, Ducim Kolison); Minkot's emotion log shows repeated
  GhostHaunt FRIGHT — frightenings happen, but no construction has
  suspended.
- Stocks: drink 26–32, food 270–285, wood 423–426, **stone 0**,
  empty barrels 10. (The `/v1/status` second read showed 0s across
  the board with an unchanged tick — the known stale-status-cache
  artifact, `AGENTS.md`: trust the live snapshot, not
  `/v1/status`. The snapshot + jobs/buildings/units reads are the
  evidence.)
- Buildings (21): 11 workshops (Carpenters #7, Still #12/#13,
  Craftsdwarfs #17/#20/#21/#22/#23/#24, Kitchen #18, Masons #19),
  5 beds, 4 farm plots, 1 stockpile. **No doors, no floodgates, no
  drawbridges, no levers, no traps, no player-built walls.**
- Jobs (6–14 across reads, churning): MakeCrafts #13392, PlantSeeds,
  PrepareMeal, Sleep, PickupEquipment, and the HELD dig
  CarveDownwardStaircase #14459 at [93,95,49]. **No
  ConstructBuilding job, no suspended job.**
- Map (read-only Lua probe, x70–112, y70–106, z48–52): z50 is open
  surface, fully walkable from a citizen (`.` everywhere, trees /
  shrubs passable); z49 has two small rooms (beds + carpenter at
  x82–88, y82–88; empty room + the held dig staircase at x92–94,
  y92–98), each reached only by its stair column (x85,y85 and
  x93–94,y95); z48 is solid rock except the stair column. **No
  disconnected floor tile in the fort area** — every floor tile
  reads walkable from a citizen (`dfhack.maps.canWalkBetween`).
- Ground items in the fort area (49 items): armor/helm/gloves at
  (71,78,50), shoes at (92,93,49), a forbidden SEEDS item at
  (106,70,50), corpses/remains scattered, a 26-item pile at
  (97,96,50) with `on_ground=false` (stored, not loose). **No
  loose logs, stone, or food on the ground anywhere in the area**
  — the 423 wood lives in the stockpile.

## 3. Candidate elimination

### A. Forbidden item on the workshop site (mechanism 1, preferred shape) — BLOCKED: no forbid action

The trigger: forbid a loose item lying on a 3x3 workshop site,
place a craftsdwarf's workshop there (`build_workshop`, 1 wood,
cheapest), the builder arrives, cannot move the forbidden item,
the game suspends; unforbid, rule 1e3 resumes once the probe
reads reachable, the workshop completes. Fully reversible, costs
1 wood, touches nothing else.

It cannot be executed: **there is no forbid/unforbid item action
in the deployed daemon.** The `ACTIONS` map
(`src/dfagent_harness/actions.py:3467`) has 25 entries and none
forbids an item; the route list
(`src/dfagent_harness/server/routes_actions.py`) has no forbid
route (`pause, dig, undesignate, build, deconstruct, stockpile,
zone, farm, furniture, order, order-remove, queue-job, labor,
key, cursor, lua, command`); `lua`/`command` are gated on
`allow_raw_actions`, which is `false` on the scratch daemon; UI
keystrokes (`key`/`cursor`) are forbidden for game actions by
`AGENTS.md`. `set_kitchen_exclusion` forbids *cooking/brewing* a
plant, not an item. Adding the action is a code change + deploy,
which this track cannot do (no deploy/restart).

### A2. Tasked item on the site (mechanism 1, no forbid needed) — BLOCKED: no claimed item lies on a free site

The trigger: place a workshop on a site where an item claimed by
another job already lies (mechanism 1's "tasked to be used in a
different building / hauled to a stockpile" causes). Fails on the
facts:

- The only jobs claiming items are MakeCrafts #13392 (one log),
  PrepareMeal x2 (food), PlantSeeds (seeds). Claimed materials
  live in the stockpile / workshops — and a stockpile tile is not
  a free site: `probe_site.lua` refuses any site overlapping a
  building ("building #4 overlaps site"), and stockpile #4 is a
  building.
- No loose logs/stone/food exist on the ground in the fort area
  (§2 item census), so no free 3x3 site has a claimable item on
  it. The loose ground items are armor, shoes, seeds, corpses —
  none of them is a material any live job claims, and none is
  tasked.
- No action can move a claimed item onto a free site: there is no
  per-item haul control, no stockpile-overlap placement, and
  `create_stockpile` cannot overlap the workshop footprint (the
  footprint's occupancy flag is set at placement).

Placing a workshop on a site where a *movable, unclaimed* item
lies (e.g. the armor at (71,78,50)) is NOT a trigger: the wiki
(`stone-management`) says loose items "will normally be moved
outside of the building tiles by the constructing dwarf" — the
builder moves it and builds. Expected suspension probability ~0,
for the price of a stray workshop. Not attempted, per the brief's
"do not manufacture one".

### A3. Two workshops cross-blocking (mechanism 1, wiki's example) — BLOCKED: material choice is not controllable

The wiki's example needs workshop A's material log to lie on
workshop B's site and vice versa. The material pick cannot be
aimed: `probe_material.lua` returns the material of the *first*
accessible item in the game's item-list order, and
`build_workshop` passes only a material-type filter to
`constructBuilding` — the game chooses which unit of that
material to use. With 423 logs in the stockpile and none loose on
the ground, the pick is a stockpile log, not a chosen one. The
timing (fell a tree, place B before the log is hauled, place A on
the log before B's builder fetches it) is a multi-call race
against idle haulers, not a controlled trigger.

### B1. Block the path after placement (mechanism 2, preferred shape) — BLOCKED: nothing to block with

The trigger: place a workshop reachable, then close the only path
(lock a door / raise a drawbridge / close a floodgate), the game
suspends with 'Could not find path'; reopen, resume fires,
completes. Fails on the facts:

- The fort has no doors, floodgates, drawbridges, or levers (§2),
  and no lock/raise action exists (mechanism 1's action gap
  applies here too: `link_lever`/`pull_lever` exist but there is
  no lever and no mechanism — stone 0).
- No chokepoint exists that one building can seal: the z50
  surface is wide open; the two z49 rooms are reached by stair
  columns, and you cannot build on a stair tile (`probe_site.lua`
  requires FLOOR/PEBBLES). Sealing a room would need all
  approaches blocked, and the bedroom room's stair is the only
  access to the fort's beds — blocking it would trap sleepers and
  strand the carpenter, which the brief forbids.

### B2. Place at an unreachable site (mechanism 2) — BLOCKED at the API layer

Even a sealed cavern floor (unverified; none in the fort area —
§2 map) cannot be used: the `build` route passes
`from_pos=_placement_from(...)`
(`src/dfagent_harness/server/routes_actions.py:48-61,97-102`),
the daemon's fort-centre from-point whenever the placement cache
exists, and `probe_site.lua` adds "no path ... to site centre" to
the site's problems, so `build_workshop` raises a precondition
failure (`src/dfagent_harness/actions.py:1624-1632`) instead of
placing. The harness deliberately refuses unreachable sites
("A site with no path is NOT a free site"). The same threading
applies to `build_furniture` / `build_depot` / `build_trap` /
`build_lever`. A sealed-room placement would also fail the proof's
second half (never reachable → no resume; only a game cancel,
unobserved and unprompted, could abort it) — so even if the API
allowed it, it would prove at most the first half and strand a
suspended workshop the loop cannot clear.

### C. Creature occupying site (mechanism 3) — NOT CONTROLLABLE

`probe_site.lua` refuses any site with a unit on it, and a
workshop always has adjacent build tiles, so the builder never
needs to stand on the footprint. The Bug 5991 shape needs a dwarf
to be standing on the site tile at build time — a race, not a
trigger.

### D. Frightened away (mechanism 4) — NOT CONTROLLABLE

Three ghosts haunt the fort and frightenings are in the emotion
log, but the observed base rate for a game-suspended construction
is zero across the whole journal. Waiting for a ghost to frighten
a builder mid-construction is a passive watch, not a controlled
trigger.

### E. Handling dangerous creature (mechanism 5) — NOT APPLICABLE

No animal handling, no farmer's workshop, no milk/shear jobs on
this fort.

### F. Material removal mid-build (mechanism 6) — WRONG OUTCOME

Removes the material → the game *cancels* the job ("Job item lost
or destroyed", "Needs silty clay"), it does not suspend it. A
cancel produces an aborted row, never the `construction_suspended`
event the proof needs. Stone is 0 in any case.

## 4. What would make the proof possible (for the coordinator)

1. **(Preferred) A forbid/unforbid item action.** New harness
   action (`act_item_forbid.lua` + `actions.py` + catalog entry +
   offline tests, then coordinator deploy/restart): forbid a loose
   item on a chosen 3x3 site → `build_workshop` craftsdwarf at
   that site with a short `build_timeout` → builder suspends
   (mechanism 1) → diagnoser journals `construction_suspended` +
   rule 1e3 logs the blocked decision within one tick → unforbid
   the item → probe reads reachable → `resume_job` `ok=1` → flag
   clear on re-read → workshop completes. This is the brief's
   preferred shape, costs 1 wood, is fully reversible, and
   exercises exactly the VG-35b detection + resume path. The
   cheapest site candidates from the live map: the surface near
   the existing workshops (e.g. around [90,78,50] / [95,79,50],
   reachable, away from the bed/slab chains) with a loose item
   placed on it first — note the item itself must be put on the
   site, which today also has no action; the forbid action's
   design should say whether it forbids in place (needs the item
   already there) or whether a loose item must be dropped there
   by a hauling route. Loose items exist in the fort area (armor
   at (71,78,50), shoes at (92,93,49), a forbidden seeds item at
   (106,70,50), corpses/remains) — the trigger needs a *forbidden*
   item on the site, not a material, so any loose item works, but
   the site must be a free 3x3 the planner's site registry will
   accept.
2. **A long passive watch.** Leave the deployed daemon running
   and watch the journal for a natural suspension (ghost
   frightening is the only live candidate mechanism). Base rate
   zero so far; no ETA can be given. The watch costs nothing and
   disturbs nothing — it is the fallback if no action is built.
3. **A different fort.** A fort with a door on a single-access
   room (or a built floodgate + lever) could run mechanism 2
   end-to-end — but it still needs a lock/operate action for the
   door/floodgate, so this route converges on route 1's action
   work. The main fort is not a candidate (one insane dwarf, no
   working builder).

## 5. Live attempt: none made

No trigger in §3 is viable, so per the brief ("if the honest
answer is that no safe controlled trigger exists on this fort, say
so... do not manufacture one") **no live attempt was made and no
game mutation was performed by this track**. Nothing was placed,
no labor was toggled, the held dig (#14459) and the bed/slab
chains were not touched. Baselines for the next attempt (scratch
journal, 2026-12-02 ~04:10 PST): decisions max id 3866,
daemon_events max id 3091, zero `construction_suspended` rows,
game tick ~337620, date 244-10-19. A future attempt evaluates by
journal `id` (or wall-time `at`), never by a tick range alone —
the journal is append-only across rewinds (audit §1).

## 6. Verification

- **No code change.** Nothing in `src/`, `scripts/`, or `tests/`
  was modified, so no new offline tests were needed and there is
  no ruff delta to report. (The worktree is at base `f4955f0`
  plus this doc only.)
- **Pre-push self-review (this doc, critic-read):** no code to
  review; checked the doc's claims instead — every mechanism cites
  its wiki page slug; every fort fact cites the live read that
  produced it (snapshot tick 325197, buildings/jobs/units GETs,
  two Lua probes, journal SQL); the `/v1/status` 0s are called
  out as the known stale-cache artifact rather than presented as
  fort state; the "no forbid action" claim was verified three ways
  (ACTIONS map, route list, `allow_raw_actions: false`); the
  "no unreachable site" claim is scoped to the mapped fort area
  and the B2 section states the API refusal makes the wider search
  moot. No blocking findings.
- **Not pushed.** Commit only, in this worktree; the coordinator
  owns the gate, merge, deploy, and any live turn.

## Files changed

- `docs/integrations/INTEGRATION-VG35b-trigger-design.md` — this file.
