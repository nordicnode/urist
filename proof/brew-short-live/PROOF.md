# Brew-shortage gather injection — LIVE PROOF

Date: 2026-12-06 (UTC), game date 336-04-12/13.
Host: scratch DF 0.47.05 + DFHack 0.47.05-r8, Xvfb `:102`, RPC 5002,
HTTP 8785, worktree code at `b8b30b3` (current `main`), game paused for
every read and action. The live S2 daemon (8766) and live fort
(`third_party/df_47_05`, pid 25808) were never touched.

This closes the last owed half of the brew-shortage item: the planner
ladder injecting a **gather** when the model's brew cannot land because
the brewable stacks are held — proved through the real HTTP action
surface and a real planner tick, on a real fort state reached by real
play, not a synthetic one.

## 1. Route to a real drink ≤ 5 state (all legitimate routes tried)

The injection needs, at one paused tick: **drink ≤ 5**, **brewable stock
held** (or spent), **a free empty barrel**, **a still**, and a **real
gather box**. The state must come from the real game; no fabricated
stock, no `createitem`, no forbidden/stock manipulations.

| Source | What it is | Why it could not host the proof |
|---|---|---|
| `region2-00125-04-01-clean` (S0 anchor) | Real clean base, 7→12 citizens, 3→2 brewable stacks, 10 empty barrels, **no still** (only a Carpenter #7) | Drink was brought to **5** by real drinking (125-06-11, 12 citizens, 2 brewable stacks, 10 barrels), but the brew-short branch is inside `if still is not None`; with no still the drink rule only builds one, never brews, so the injection branch is unreachable. Rejected as the host. |
| `gen2-region7-00332-0-00336-02-18` (S2 backup) | Real S2-era save: 19 citizens, drink 33, **2 stills** (#25, #40), 22 barrels, food 47, **0 brewable** | Brewable stock was already eaten. A real `designate_gather` (30 shrubs, 29 GatherPlants jobs) raised it to 5 stacks and food 37→49 in ~110 s, proving the gather route works; this fort was abandoned only because a nearer backup (336-03-28) already had brewable stock and less drink to burn. |
| `gen2-region7-00332-0-00336-06-04` | 18 citizens, drink 160, food 49, 0 brewable, 2 stills | drink too high, no stock |
| `gen2-region7-00332-0-00336-08-11` | 20 citizens, drink 249, food 180, 35 brewable | drink too high |
| `gen2-region7-00332-0-00336-11-11` | 21 citizens, drink 504, food 54, 0 brewable | drink too high |
| `gen2-region7-00332-0-00337-01-11` | 15 citizens, drink 623, food 114, 18 brewable | drink too high |
| `gen2-region7-00332-0-00336-03-28` | **The host.** Real S2-era save: 18 citizens, drink 14, food 9, **2 brewable stacks**, 25 empty barrels, **2 stills** (#25, #40) | Within ~9 units of critical and already has every prerequisite. Used. |

The host was then driven by **real play only**:

1. Loaded paused at 336-03-28 (18 citizens, drink 14, food 9, 2
   brewable stacks, 25 barrels, 2 stills).
2. `POST /v1/actions/designate_gather {"box":[178,133,65,188,143,65]}`
   → `ok:true`, “marked 30 shrub(s) … 29 GatherPlants job(s) spawned”
   (real shrub probe at z65: 1,662 live shrubs, 830 brewable unmarked).
3. Game unpaused until the dwarves picked and hauled the plants:
   336-04-02, **drink 13, food 46, brewable 15 stacks**, 25 barrels,
   18 citizens, paused.
4. Unpaused again and sampled every 10 s until drink hit the critical
   line: **336-04-12, drink 5, food 50, brewable 14 stacks (27 plants),
   25 empty barrels, 18 citizens, 2 stills**, then paused immediately.

No item spawn, no forbidden toggle, no UI keystroke, no direct DFHack
item edit was used at any point. Food recovered from the gather
(9 → 46 → 50) and the dwarves drank the stock down over 12 in-game days.

## 2. Pre-injection state and action (the model's own ask)

`GET /v1/snapshot` on the paused critical state (`/tmp/brew_short_pre_snapshot.json`, 79,973 B):

```
Drink is CRITICAL: 5u left.
DO THIS FIRST: Suggested action: run the brew task (POST /v1/tasks/brew) — the fort is short on drink and brewing turns plants into drink.
ready: brew, craft, carpenter, weave, dig
Opportunities (1):
  - Brewable plants: 14 stack(s) (27 plants) in stock, Still bldg_25 has no brew queued.
Stocks: drink 5, food 50 total (edible raw 18), wood 319, stone 0, brewable plants 14 stacks (27 plants; 1 stack = 1 brew), unusable brewable stacks: 1 rotten — gather fresh plants, 14 more brews possible (fort-wide), empty barrels 25, food stacks 26, raw food …
Materials (have / need for the next jobs):
  - Brew: need 1 brewable plant + 1 empty barrel per drink — have 27 plants in 14 stacks, 25 empty barrels (enough for 14 more brews (fort-wide — both stills share this stock))
```

The pre-injection action, through the real HTTP action surface
(`POST /v1/actions/queue_job`, same route the model uses):

```
POST /v1/actions/queue_job {"building_id":25,"job":"brew","count":14}
→ ok:true, "queued brew x14 on building #25 (jobs [11254..11267])"
```

That holds the entire brewable stock: 14 held brews = 14 stacks = 27
plants, leaving 11 free barrels.

The model's next brew ask, same route, same live state:

```
POST /v1/actions/queue_job {"building_id":25,"job":"brew","count":1}
→ ok:false, error_kind:precondition
  "cannot queue brew x1 on building #25: material shortage — need 15 in
   total (1 brewable plant stack each), have 14 — gather plants first
   (designate_gather on a shrub-rich box — needs a dwarf with the
   HERBALIST labor)"
```

Fixed arithmetic read off the same collect
(`/tmp/brew_short_held_state.json`):

```
drink 5, food 50, brewable_stacks 14, brewable units 27, empty barrels 25
held 14, affordable 0, short_on_plants True
world job list: 14 BREW_DRINK_FROM_PLANT jobs (11254..11267), 0 in flight
stills: #25, #40
```

## 3. Planner comparison on that exact real state

Deterministic `planner.decide(state, gather_box=(175,99,65,185,109,65))`
on the **same saved collect**, pre-fix code (`3f72e04^`, worktree
`brew-short-prefix-replay`) vs current `main`:

| | drink decisions | top drink decision |
|---|---|---|
| **Pre-fix** `3f72e04^` | **0** (13 decisions total) | none — the model's failed brew is left unaddressed; no gather is ever proposed |
| **Fixed** `b8b30b3` | **1** (14 decisions total) | priority **1**, `gather plants for brewing (brew short on plants)`, action `designate_gather`, reason: “drink 5u (critical <= 5) — brewable plants short: 0 brews affordable (27u in stock); gather surface shrubs for more” |

## 4. The live injection (real daemon tick)

A fresh daemon on the same paused state, `decider=rule`,
`loop_paused=true`, `planner_interval=20`, `planner_max_actions=1`,
`planner_other_actions=0`. The loop was resumed for one tick; the
planner's own journal record:

```json
{
 "id": 32, "tick": 115130, "year": 336,
 "priority": 1, "domain": "needs",
 "decision": "gather plants for brewing (brew short on plants)",
 "reason": "drink 5u (critical <= 5) — brewable plants short: 0 brews affordable (27u in stock); gather surface shrubs for more",
 "action": "designate_gather", "goal_key": "drink:gather",
 "ok": 1, "status": "executed",
 "result": "marked 27 shrub(s) in [175, 99, 65, 185, 109, 65]; 25 GatherPlants job(s) spawned",
 "took_ms": 1702, "decider": "rule"
}
```

Daemon log: `dfh planner: tick 1 done: 16 decision(s), 1 ok, game tick
115130, 92404ms`. Post-tick collect
(`/tmp/brew_short_postinject_state.json`): drink **5** (unchanged),
brewable **14 stacks**, empty barrels **25**, held **14**, affordable
**0**, `short_on_plants` **True**, and **25 new GatherPlants jobs
(11268..11292)** in the world list alongside the 14 brew jobs.

The same tick was budget-capped to one action, and its one executed
action is the injection — not a brew. The 20 s interval kept it to a
single tick; the daemon was stopped immediately after.

## 5. What this proves, and its limits

**Proved (live, real mechanics, real surface):**

- The brew-short branch fires on a real drink-critical fort with a still,
  free barrels, a real gather box, and the brewable stock fully held.
- The pre-injection action (brew) holds all stock and the next brew is
  refused by the real route with an explicit “gather plants first”.
- Pre-fix planner code on that state proposes **no** drink action; the
  fixed planner proposes the priority-1 gather, and the real daemon
  executes it (`ok:1`) with 25 real GatherPlants jobs spawned.
- The gather path itself was proved on the same fort (30 shrubs → 29
  jobs → brewable 2→15 stacks, food 9→46) before the descent.

**Limits / honesty:**

- This is a **scratch copy** of a real S2-era save (the house
  scratch-verification rule), not the live S2 fort; the live daemon and
  fort were untouched and need no deploy for this proof.
- The decider during the injection tick was the rule engine
  (`decider=rule`), which is what owns the injection; the LLM's own
  pre-injection behaviour is represented by the snapshot's suggested
  brew task and the live refused brew route, not by an LLM call.
- No live S2 fort currently sits at drink ≤ 5 with held brewable stock;
  the state above is the real state that does. The proof bar asked for a
  real state with real mechanics — this is that.
- The game advanced one in-game day (336-04-12 → 04-13) during the
  daemon tick's end-of-tick unpause before the game was re-paused; the
  post-state above is the paused 04-13 read, drink still 5.

## 6. Raw artifacts (paths on this machine)

- `/tmp/brew_short_pre_snapshot.json` — pre-injection `/v1/snapshot`
- `/tmp/brew_short_preinject_action.json` — brew x14 accepted
- `/tmp/brew_short_secondsask.json` — brew x1 refused, gather fix named
- `/tmp/brew_short_held_state.json` — the held-state collect
- `/tmp/brew_short_planner_replay.json` — pre-fix vs fixed decide()
- `/tmp/brew_short_injection_decision.json` — journal decision 32
- `/tmp/brew_short_postinject_state.json` — post-tick collect (25 jobs)
- `/tmp/brew_short_328_gathered_state.json` — post-gather, pre-descent
- `/tmp/brew_short_live_state.json` — 336-03-28 load
- daemon log / journal: `/tmp/brew-short-live-state/daemon.log`,
  `/tmp/brew-short-live-state/journal.db`
