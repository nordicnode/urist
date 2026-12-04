# INTEGRATION — LP-26 on Udibendok: the able-dwarf proof vehicle

Worktree: `~/workspace/df-agent-harness-worktrees/lp26-udibendok-proof`,
branch `track/lp26-udibendok-proof`, base origin/main 4a35a88.
OFFLINE-ONLY track: no daemon, no live game, no DF, no M1 drivers, no
touching the live game, saves, or journal.db. No push, merge, or deploy
from this track — the coordinator owns the gate, merge, deploy, and all
live turns. Do not change diary behavior. Do not flip any decider flag.
Dwarf Fortress 0.47.05 only — never a 50.x port. Do not modify dfkit.
dig-now is never an acceptable dig mechanism.

## 0. The verdict, up front

**Route: a second daemon instance.** The LP-26 bars are planner-loop
decisions (the daemon's planner ticks every 30 s and journals them),
so the proof runs need the daemon's loop pointed at the scratch DF —
not an M1 driver, which is a model-in-the-loop runner that itself
needs a daemon to talk to. The daemon already supports everything a
second instance needs (ports, display, df_dir in `DaemonConfig`);
the one missing seam was a `--state-dir` flag on `dfh.py`, which
this track adds — including the catch that `dfh start` spawns the
daemon as a child process, so the flag must be threaded through the
spawn or the child falls back to the live state dir (§2.1).

**The fort is not ready to prove anything yet.** At the verified
238-07-23 load the deepest CraftObject focus is -15150, above the
-20000 relief threshold, so the relief rules are silent until the
fort plays forward and the need deepens (§6). Drink is 0, food is
20, wood is 3, and the loop cannot fell trees — the coordinator
must establish drink and wood FIRST (§5), or the proof dies
mid-run. Stone, the workshop list, stills, barrels, food_stacks,
and ghosts are all UNKNOWN until the preflight (§4).

**Bar 3's precondition is corrected in §7.3:** the slab chain
needs a NAMED GHOST haunting Udibendok first, then stone ≥ 1.
No miner is anywhere in the chain (slab.py) — the brief's "stone
or a working miner" is wrong as written; a miner matters only as
the means to GET stone (digging the expansion room, planner
rule 5). If Udibendok has no ghost, bar 3 cannot fire there at
all, and the plan says so instead of spending runs on it.

**Bar 4 is not runnable in this track.** The re-specified guard
needs the trigger-set code change (breakdown announcements +
freshness window, INTEGRATION-VG49.md §5), which is a separate
follow-up, NOT this track. Until it lands, battering-only firing
is the documented behavior, not a failure — and the LP-26 gate
must not be held on bar 4.

## 1. The route decision: second daemon vs M1 driver

| Question | Answer (with the code that settles it) |
| --- | --- |
| What decides the LP-26 bars? | The daemon's planner loop. `craft_step` / `cook_step` are called from `planner.decide()` rules 1f/1g (planner.py:1344-1376); the slab step from rule 4a (planner.py:1056, 1752); the guard from `stress_guard.break_imminent`. The decisions land in `journal.db` via `Journal.log_decision` (planner.py:2250). |
| Does an M1 driver replace the daemon? | No. The driver is an HTTP client of the daemon (`DaemonClient`, m1_driver.py:226, `DAEMON_URL = "http://127.0.0.1:8766"`, m1_driver.py:76). It drives model decisions; LP-26 bars are planner decisions. A driver run against scratch would still need a scratch daemon underneath it. |
| Can the daemon run a second instance today? | Almost. `DaemonConfig` already carries `http_port` (8765), `df_port` (5000), `display` (`:99`), `df_dir` (daemon.py:325-333) and `from_dict` passes known config.json fields through (daemon.py:403-414). `Daemon.__init__` takes `state_dir` (daemon.py:760-763) and puts journal (`journal.db`), token, world.db, and diary.md under it (daemon.py:771-787, diary.py:854-855). The only missing seam was the CLI: `dfh.py` hardcoded `_state_dir()` to `default_state_dir()` (dfh.py, pre-change) with no flag. |
| Can the M1 driver target a second daemon today? | Yes, since the m1-driver-live-url merge: `--daemon-url` / `--token-path` / `--state-dir` via `resolve_target()` (explicit token-path > state-dir-derived `DIR/token` > live S2 defaults, 8766 + the S2 state-dir token), and `--state-dir` also derives the world.db, so a scratch run never reads the live store. `eval_run.py` has the same three flags. `score_run.py` never touches the daemon — it scores a run log plus the store/events files offline. None of this was needed for LP-26: the proof runs are planner-loop runs (see §3). |
| Does the scratch daemon disturb the live one? | No, by construction — see the cross-talk audit (§3). The one real catch found while building: see §2.1. |

Decision: **second daemon instance, via `scripts/scratch_daemon.py`
+ `dfh.py --state-dir`. Least new machinery that still lets the
coordinator run the bars and read the proof out of the journal.**

## 2. What was built

### 2.1 `scripts/dfh.py`: `--state-dir` on all four subcommands

`--state-dir DIR` selects the state dir (config.json, token,
journal.db, pid file, log). Default unchanged
(`~/.config/df-agent-harness` / `$XDG_CONFIG_HOME/...`).
`_resolve_state_dir` raises ValueError on a non-str/empty value;
`~` expands; relative paths resolve against the cwd.

**The catch (found by reading `_cmd_start`, not by testing):**
`dfh start` spawns the daemon as a child process
(`[sys.executable, dfh.py, "daemon", "--port", ..., "--df-port",
...]`). The child re-parses argv — without `--state-dir` in the
spawned command it would load the DEFAULT state dir, bind the
live config's ports, and then SAVE the scratch ports into the
LIVE config.json. `dfh start` now always passes
`--state-dir <resolved dir>` to the child, so parent and child
use exactly the same dir. This is covered by
`TestStateDirSpawn.test_start_spawns_child_with_state_dir`
(tests/test_dfh.py). `--no-auth` / `--allow-raw` stay
runtime-only per H11 — the split is unchanged.

### 2.2 `scripts/scratch_daemon.py`: the coordinator wrapper

`init` / `start` / `stop` / `status`, delegating to `dfh.main()`
with `--state-dir`. Defaults: state dir
`~/.config/df-agent-harness-scratch`, HTTP 8770, DFHack 5001,
display `:98`, df_dir `<repo>/scratch/m2-embark/df`
(derived from this file's location, so it works on the VM and
on Mikey's machine wherever the repo is checked out;
`--df-dir` / `--state-dir` override). `init` writes
config.json with:

* `http_port` 8770, `df_port` 5001, `display` `:98`,
  `df_dir` the scratch DF dir;
* `diary_enabled: false` — proof runs are instrument runs, not
  story runs; a diary would spend model calls narrating a
  scratch fort into a scratch diary.md nobody reads (the file
  would live in the scratch state dir either way, so the live
  diary is never polluted);
* `loop_paused: true` — the first start must not decide before
  the coordinator has verified the fort and resumed the loop
  deliberately (POST `/v1/control/daemon/resume` on :8770).

Guards (`validate_setup`, all fail-closed with a named live
thing protected):

* state dir must not be the live state dir
  (`dfh.default_state_dir()`);
* HTTP port must not be 8766, DF port must not be 5000;
* df_dir must not be the main DF tree (`third_party/df_47_05`)
  — the daemon's quicksave/backup guardrails (VG-36c/VG-44:
  `daemon.py:3899, 4281`, `df_dir/data/save`) would otherwise
  read and write the live fort's saves;
* df_dir must exist and `df_dir/data/save/region5` must exist
  (the proof fort must be restored before init).

`start` additionally refuses when `DFH_AGENT_TOKEN` is set in
the environment (`load_or_create_token` prefers the env, so the
scratch daemon would accept the LIVE token instead of its own
token file), when no config.json exists (run `init` first),
when the existing config.json mismatches the requested setup
(`dfh start` only overrides ports from argv — df_dir/display/
diary/loop_paused come from config.json, so a stale config
would silently point the daemon at the wrong DF), and when the
scratch DF's RPC does not answer on 5001 (TCP connect, no
bytes sent — a connect is not a game action;
`--no-rpc-check` skips it). `init` refuses to overwrite a
mismatching config.json without `--force`, and never touches
the token file (a re-init must not rotate the token the
coordinator already uses).

The scratch daemon is NOT supervised: there is no systemd unit
for it (`urist-df-scratch.service` supervises the scratch DF
only). The coordinator starts/stops it by hand per proof run,
and must stop it before any live-daemon maintenance that
assumes a single daemon.

### 2.3 `scripts/lp26_focus_watch.py`: the crossing detector

Polls `GET <daemon>/v1/units?kind=citizens&fresh=1` (the full
collect, which carries each citizen's needs list —
`{need, level, focus}` per `units.lua:139-150`), prints one
timestamped reading per poll, exits 0 the moment the deepest
focus for the watched need crosses the threshold (default
`CraftObject`, -20000 = `NEED_FOCUS_DEEP`). `--once` prints one
reading (0 crossed / 3 not crossed — for the preflight).
`--timeout` gives up (exit 2); 3 consecutive fetch/parse
failures give up (exit 1). Token resolution: `--token`, then
`DFH_AGENT_TOKEN`, then `<state-dir>/token`. Defaults target
the scratch daemon (`http://127.0.0.1:8770`, scratch state
dir) — the defaults must match `scratch_daemon.py` and are
pinned by a comment + the doc.

Do not poll faster than ~30 s (default 60 s): a fresh collect
is a full units collect, and the daemon's poller already
saturates the RPC server at ~40%.

## 3. Cross-talk audit (what shares what)

Checked by reading every path derivation in the daemon's
startup path, not by assuming:

| Surface | Verdict |
| --- | --- |
| journal.db, token, config.json, daemon.pid, daemon.log, world.db, diary.md, events.jsonl drain state | Under `state_dir` (`Daemon.__init__`, daemon.py:763-787; `diary_md_path`, diary.py:854). Separate per instance. The scratch journal is `<scratch-state-dir>/journal.db` — THAT file is where LP-26 proof is read from, never the live one. |
| `dfh-events.jsonl` (watch log) | Under `df_dir` (daemon.py:767-770). With `df_dir` = scratch DF, separate. |
| Quicksave / dated backups / VG-44 tripwire / `d_init.txt` AUTOSAVE read | Under `df_dir/data/save` and `df_dir/data/init` (daemon.py:3899, 4004, 4281). Separate once `df_dir` is set — this is why the main-DF-tree guard exists. |
| HTTP port, DFHack RPC port, X display | Config values, separate (8770 / 5001 / `:98`). `display` reaches the planner (daemon.py:1136, planner.py:2794) so UI-driven actions target the scratch X display. |
| `Leaderboard` / scores.db | NOT used by the daemon — only `eval_run.py` / `score_run.py` construct it (scoring.py:1552-1572). No daemon cross-talk. |
| `ServerContext.default_store()` fallback | Falls back to the LIVE world.db path — but only when the server runs WITHOUT a daemon (`dfh-events --serve`, `dfh-mcp`). The daemon passes `daemon=self` to `create_server` (daemon.py:1153), and `get_areas` prefers `daemon.store` (server/context.py). No cross-talk from the scratch daemon itself. |
| `m1_driver.py` / `eval_run.py` / `score_run.py` | Hardcode the live URL, live token path, and/or live world.db path (§1). They read/write LIVE state even when a scratch daemon runs. Do not point them at scratch. |
| `run_df.py` requested-reload file | `~/.config/df-agent-harness/reload-request` is the DEFAULT for both DF units; `--request-file` exists (run_df.py:190) but the installed scratch unit does not pass it. A requested reload written for the main DF could be consumed by the scratch wrapper on its next restart (and vice versa). LP-26 runs do not use requested reloads — do not write one while the scratch DF is supervised, or give the scratch unit its own `--request-file` first. Not fixed here (out of scope, pre-existing). |
| `DFH_AGENT_TOKEN` in the environment | Shadows the token file in `load_or_create_token` (daemon.py:422-448). The wrapper refuses to start with it set. The focus watch reads it second (after `--token`) — a stale env token against the scratch daemon just 401s, loudly. |

## 4. Preflight (before the loop is resumed — run once, on :8770)

Token: `~/.config/df-agent-harness-scratch/token`
(`--no-auth` was NOT used; the scratch daemon requires its own
bearer token). All reads below are GETs against
`http://127.0.0.1:8770` unless stated.

1. **Daemon is the scratch one.** `GET /v1/health` answers;
   `scratch_daemon.py status` shows pid + health. Confirm the
   config: `cat <state-dir>/config.json` shows `df_port` 5001,
   `df_dir` ending in `scratch/m2-embark/df`, `display` `:98`.
2. **GUARD 1 again.** `GET /v1/snapshot`: focus
   `dwarfmode/Default`, paused, date 238-07-23, citizens 11,
   drink 0, food 20, wood 3. If the date/citizens differ, the
   wrong save is loaded — stop, do not resume.
3. **The unknowns this track could not close — read them now:**
   * `stone`: snapshot stocks `stone_units` (stocks.lua:
     BOULDER + ROUGH + BLOCKS). Decides the wood budget (§5)
     and the bar-3 gate (§7.3).
   * Workshops: snapshot buildings list — is there a
     craftsdwarf's workshop? A kitchen? A still? A mason's?
     A carpenter's? Each with `construction_stage` (0 =
     still being built — `craft_step`/`cook_step` wait on it,
     they do not queue past it, stress_relief.py VG-34).
   * `barrels` / `empty_barrels`, `food_stacks`
     (cook_step gates on `food_stacks >= 2`), brewable plants
     (`by_material` entries with `brewable: true`).
   * Ghosts: snapshot `units.ghosts` (structural, VG-14) or
     a ghost announcement in `daemon_events`. Names the bar-3
     ghost, if any.
   * Squads: snapshot `military.squads` — `[]` proves none;
     `null` means UNKNOWN, not zero (military.py:405-424),
     and then the Lua probe in §8 item 4a is the check.
   * Per citizen (fresh): `GET /v1/units?kind=citizens&fresh=1`
     — stress `{level, category}`, mood, labors, and needs
     `{need, level, focus}`. Confirm all 11 sane, category 3,
     and record each citizen's CraftObject / EatGoodMeal
     `level` (need_level): the level sets the fast/slow end of
     the crossing bound in §6.
4. **Scratch `d_init.txt`.** Read
   `<scratch-df>/data/init/d_init.txt` for AUTOSAVE /
   AUTOBACKUP (the live fort lost AUTOBACKUP in migration,
   VG-44 lesson — same check here before any multi-hour run).
   If AUTOBACKUP is off, the proof's progress has no dated
   safety net; fix it in the file before resuming, and log it.

## 5. Survival first: drink 0, food 20, wood 3

The loop's survival rules handle drink/food — but only if the
chain exists, and the loop CANNOT fell trees. The coordinator
must establish the chain before the LP-26 runs, in this order:

1. **Wood, first — because everything else spends it.**
   There is NO tree-felling rule in the planner: no
   `designate_chop` call in planner.py, no wood warn/critical
   threshold anywhere in `src/dfagent_harness/`. Wood 3 is a
   hard budget until the coordinator designates chopping by
   hand (`POST /v1/actions/designate_chop`, box over surface
   trees from `/v1/areas` — the box is a live detail). The
   worst-case spend against wood 3, if stone is 0 and every
   build takes wood: still 1 (`drink:still`, planner rule 2,
   priority 1) + carpenter's 1 (`drink:barrels`, only if
   barrels == 0) + barrels 3 (`drink:barrels`,
   `make_barrel` x3) + kitchen 1 (`needs:meal:kitchen`) +
   craftsdwarf's 1 (`needs:craft:workshop`) = 7 wood vs 3 on
   hand — and a wood craft then needs 1 more per craft, and
   beds need wood too. If stone ≥ 1 the builds take stone
   first (catalog order — verify live from the build
   postcondition, which names the material used) and wood is
   spared. **Designate chopping to a comfortable margin
   (20+ wood) before resuming the loop**, and do not start
   the focus watch until wood is no longer the binding
   constraint.
2. **Drink.** Rule 2 (planner.py:1400-1534, priority 1):
   no still → build one (`drink:still`); still + brewable
   plants + empty barrels → brew (`drink:brew`, capped by
   `_brew_affordable` — VG-47); no brewable plants → gather
   (`drink:gather`, HERBALIST/PLANT designations); barrels 0
   + brewable > 0 → carpenter's + `make_barrel` x3. 8173
   already holds BREWER + COOK + HERBALIST + PLANT, so the
   labor side is covered; what must exist is the still, the
   plants, and the barrels. One still brews ~2.5 drink/day
   against ~3/day at 13 citizens (planner.py LP-11 comment)
   — 11 citizens is close enough that a single still is
   marginal; the loop builds a second still at drink warn
   (`drink:still2`) when there is exactly one. **Do not
   resume the loop until drink is rising or the gather/brew
   chain is visibly queued** — a thirst spiral kills the
   proof fort the same way hunger killed the live one.
3. **Food.** Food 20u with `food_stacks` unknown: rule 2b
   (food critical → cook if a kitchen exists, else gather).
   The relief kitchen and the survival cook share goal key
   `food:cook`. Watch the food trend (`days_left` in the
   snapshot trends) alongside drink; if `food_stacks` < 2
   the relief cook step cannot fire at all (cook_step gates
   on it) and gathering comes first.

## 6. The crossing: CraftObject -15150 → -20000

The relief rules fire only when the worst focus for their need
is ≤ -20000 (`NEED_FOCUS_DEEP`, stress_relief.py:106). The gap
is 4,850 points. **There is no measured decay rate in the repo
or in the game docs** — the DF wiki "Need" page says the
formula "is not precisely known" and gives only a rule of thumb
(to keep a need above -10,000, fulfill it every 2 years at
need level 1, every year at level 2, every 6 months at level 5,
every 3 months at level 10; a satisfied need refreshes to 400).
Read as a bound: falling 10,400 points (400 → -10,000) takes
100,800 ticks (3 months, level 10) to 806,400 ticks (2 years,
level 1), i.e. ~0.103 to ~0.013 focus/tick — so 4,850 points
takes roughly **47,000–376,000 ticks, 39–313 in-game days**.
At ~7 FPS that is ~2–15 hours of wall clock (Mikey's machine's
FPS is unknown — faster hardware shortens it). The spread is
too wide to plan on: **measure it live.** Run the focus watch
in the background from the first resumed tick:

```sh
.venv/bin/python scripts/lp26_focus_watch.py --need CraftObject > logs/lp26-craft-focus.log 2>&1 &
.venv/bin/python scripts/lp26_focus_watch.py --need EatGoodMeal --threshold -20000 > logs/lp26-meal-focus.log 2>&1 &
```

After the first hour, fit the rate from two timestamped
readings (focus is sampled against game ticks — take the
game tick from the snapshot at each end) and project the
crossing; re-project hourly. The relief-effect half needs the
crossing — the mechanics halves (queue → claim → craft/meal in
stock) can run on a fresh fort's mechanics, but the focus-move
half cannot run until a need is actually deep. If the measured
rate lands at the slow end (level 1), the crossing is a
multi-day wall-clock wait: say so in the coordinator log and
let the fort play; do not lower the threshold to manufacture a
crossing (that would change the bar).

Note the shape of the wait: while the fort plays forward, the
planner's OTHER rules keep firing (survival, production,
expansion) — the journal will accumulate non-LP-26 decisions.
That is fine; the bar reads are filtered by goal_key (§7).
But the fort must SURVIVE the wait (§5) — a fort that dies
before the crossing proves nothing.

## 7. Run plan (ordered)

Loop state for every run: scratch daemon running, loop resumed
(`POST /v1/control/daemon/resume`, scratch token), game
unpaused by the loop itself at the end of each tick. Pause
(`POST /v1/control/daemon/pause`) before stopping the daemon
at the end of a session, so a later restart does not decide
before the preflight. All proof reads are against the SCRATCH
journal: `sqlite3 <state-dir>/journal.db`, or
`GET /v1/decisions` / `GET /v1/journal` on :8770. Decision
table columns (planner.py:2250): `id, at, tick, year,
priority, domain, decision, reason, action, goal_key, ok,
result, took_ms, kwargs, status`. `job_stuck` rows are
`daemon_events`, not decisions (§8).

### 7.1 Run A — mechanics half, bar 2 (wood craft), first

Preconditions: §5 done (drink rising, wood ≥ 20), CraftObject
focus still above -20000 (the relief rule has NOT fired yet —
this run is mechanics-only). The mechanics do not need the
relief rule: queue a craft by hand through the API and watch
the game claim and complete it.

1. Read the craftsdwarf's workshop id from the snapshot
   buildings (`subtype` Craftsdwarfs, `construction_stage` > 0).
   If none exists, the loop's own build rules will place one
   once the focus crosses — this run waits for Run B instead.
2. `POST /v1/actions/queue_job {"building_id": <id>,
   "job": "make_craft", "count": 1}` — the same bare job
   `craft_step` queues. Record the decision row (if issued
   through the loop) or the action result (job ids).
3. Claim proof (the jobs list carries NO worker field —
   jobs.lua emits `{id, type, job_type, reaction, pos, suspend,
   repeat_}` only): poll `GET /v1/unit/<proof-dwarf-id>`
   (or `/v1/units?kind=citizens&fresh=1`) until the proof
   dwarf's record shows `job.type == "MakeCrafts"` with
   `job.id` equal to the queued job id (units.lua:175-181:
   `job: {type, id, pos}`, `idle` false). That row IS the
   claim. The proof dwarf is 8170 (holds STONE_CRAFT) or 8171
   (holds CARPENTER) — whichever is idle and sane at queue
   time; record which one.
4. Completion proof: the MakeCrafts job id vanishes from the
   jobs list AND stocks `items.by_type` gains a CRAFTS entry
   (verify the exact type token live — it comes from the game
   enum) AND the decision/action postcondition reports the
   craft in stock. Job-gone-alone is not completion (a
   cancellation also removes it) — the stock entry is the
   proof. This also settles the bare-job material question:
   the queue carries no material, so record whether the
   dwarf took wood or stone (stock deltas + the craft's
   material, read live).

Pass: claim row (dwarf + job id) + CRAFTS in stock. Fail:
job sits unassigned past the VG-49 2400-tick stuck gate — then
read the `job_stuck` row (§8 item 2): on an able dwarf it must
say `not_taken`, not `breaking_point`.

### 7.2 Run B — relief halves, bars 1 + 2 (after the crossing)

Preconditions: the focus watch has printed CROSSED for
CraftObject (≤ -20000) and/or EatGoodMeal. Both levers run in
the same window — the planner emits at most one relief step
per rule per tick (craft_step + cook_step, planner.py:1375).

Bar 1 (wood kitchen), game half — pass requires ALL THREE:
1. Kitchen completes: snapshot buildings shows a Kitchen
   with `construction_stage` ≥ 1 (the harness half — placement
   ok — is decision `needs:meal:kitchen`, action
   `build_workshop`, `ok` = 1; the construction-labor toggle
   before it is `labor:CARPENTER:<id>` on the neediest dwarf
   lacking it, wood build).
2. A `food:cook` queue completes: decision row `goal_key`
   `food:cook`, action `queue_job`, `ok` = 1, result naming
   the PrepareMeal job ids; then the jobs vanish AND stocks
   `items.by_type` FOOD units rise (prepared meals are
   `df.item_type.FOOD`, stocks.lua:144-155).
3. EatGoodMeal focus moves: the proof dwarf's (8173 holds
   COOK; EatGoodMeal deepest -6060 at load) focus for
   EatGoodMeal rises after a meal is eaten — a satisfied need
   refreshes to 400 (wiki). Read it from
   `/v1/units?kind=citizens&fresh=1` before the queue and
   after the meal. A rise that does not reach 400 still
   counts as movement — quote both numbers.

Bar 2 (wood craft), game half — pass requires BOTH:
1. The queued MakeCrafts is CLAIMED by the proof dwarf:
   decision row `goal_key` `needs:craft`, action `queue_job`,
   `ok` = 1; then the proof dwarf's citizen record shows
   `job.type == "MakeCrafts"`, `job.id` = the queued id
   (same read as Run A step 3). The queue alone does NOT pass
   this bar — that wording stands.
2. A craft enters stock: stocks `items.by_type` CRAFTS entry
   appears (same read as Run A step 4), and the proof dwarf's
   CraftObject focus moves (same 400-refresh read as bar 1
   step 3, for CraftObject).

Harness-half rows to quote alongside: `labor:STONE_CRAFT:<id>`
(craft relief toggle, 8170 already holds it — so on Udibendok
this toggle likely never fires; quote its ABSENCE as the
expected shape, not a failure), `needs:craft:workshop` (build,
if no workshop exists), `labor:COOK:<id>` (8173 already holds
COOK — same note), `needs:meal:kitchen`.

### 7.3 Run C — bar 3 (slab toggles), ONLY if the gate holds

Gate (check at preflight, §4 — all three must hold):
1. A ghost haunts Udibendok: a named ghost in snapshot
   `units.ghosts` or a ghost announcement in `daemon_events`
   (parse via `slab.parse_ghost_announcement`). The slab route
   returns None on a falsy ghost name (slab.py:341-345) — no
   ghost, no step, no run.
2. Stone ≥ 1 (`stone_units` in stocks). Each step gates on it
   (mason build: stone < 1 → None; make slab: stone < 1 →
   None, slab.py:381-404).
3. A verified workshop site is available (the mason's build
   takes `workshop_sites[0]`-style free sites from the daemon).

If the gate holds, the chain is one step per tick, in order,
each a decision row to quote: `slab:mason:labor`
(`labor_toggle` MASON) → `slab:mason` (`build_workshop`
mason's) → `slab:make:labor` (MASON) → `slab:make`
(`queue_job` `make_slab`, "one stone makes one slab") →
`slab:engrave:labor` (DETAIL) → `slab:engrave`
(`queue_job` `engrave_slab`) → `slab:place:labor` (MASON) →
`slab:place` (memorial placement — needs a verified 1x1
furniture site and a count of ENGRAVED slabs from the journal,
not from `items_by_type`, which cannot tell blank from
engraved, slab.py:341-360). Pass: each toggle fires once per
tick and each enables its work step (the work decision row
appears on a later tick with the toggle's labor held).

If the gate fails: bar 3 stays open with the finding (no
ghost, or stone 0 with no digging route). Do NOT spend runs
on it. A miner is NOT the gate — the chain never asks for
one; a miner matters only if the coordinator chooses digging
(planner rule 5, gated on an able miner, category ≥ 2) as the
way to GET stone.

### 7.4 Runs D — bars 5–6 (regression checks, read off Runs A–C)

* Bar 5 (production kitchen gate): no `production:kitchen`
  decision on any tick where `needs:meal:kitchen` fired.
  SQL: `SELECT id, tick FROM decisions WHERE goal_key =
  'production:kitchen' AND tick IN (SELECT tick FROM decisions
  WHERE goal_key = 'needs:meal:kitchen')` — must return 0 rows.
* Bar 6 (site collision): no two builds share a position.
  SQL over `build_workshop` rows: parse `kwargs` JSON `pos`
  per tick; any tick with two builds at the same `[x, y, z]`
  fails. (The planner re-pins sites per tick — planner.py:346
  — but the check is the proof, not the mechanism.)

### 7.5 Bar 7 — stress readings after each landing

After each harness-half landing (each decision row in §7.2–7.3)
and after each game-half completion, record: every citizen's
stress `{level, category}`, mood, and worst CraftObject /
EatGoodMeal focus, from `/v1/units?kind=citizens&fresh=1`.
On Udibendok the readings CAN move (unlike 03-20, where they
cannot) — a landing that does not move them is still a landing,
but the numbers go in the coordinator log with the decision id
they follow. The relief half is the focus move in §7.2.

### 7.6 Bar 4 — not runnable (follow-up owned elsewhere)

Re-specified wording (INTEGRATION-VG49.md §4): a
`needs:break-guard` decision appears on a breakdown-
announcement tick or a battering tick, AND the step it boosts
is executable on the fort's dwarves. The trigger-set change
(breakdown announcements + freshness window) is a separate
follow-up code change, NOT this track. Until it lands, the
guard fires battering-only — documented behavior, not a
failure. Do not hold the LP-26 gate on bar 4; when the
follow-up lands, its bar is: a `needs:break-guard` row whose
tick is within the (then-current) freshness window of a
breakdown announcement naming a Udibendok citizen, boosting a
`labor_toggle` / placement / queue that executes that tick.

## 8. VG-49 ride-along (live-proof items 2 + 4a)

Item 2 — able-dwarf regression (reads off Run A): a stuck job
on Udibendok must still diagnose `not_taken` with the no-path
wording. The diagnoser runs every planner tick already
(`Daemon._diagnose_suspended_jobs`, daemon.py:1969 call,
4955 def)
and journals only new/changed diagnoses as `daemon_events`
kind `job_stuck` — NOT as decisions. SQL (scratch journal):

```sql
SELECT id, tick, kind, detail FROM daemon_events
WHERE kind = 'job_stuck' ORDER BY id DESC LIMIT 20;
```

Pass: the detail names the job and the cause `not_taken`
with the no-path wording, for a job whose idle labor-holder
is able (category ≥ 2, sane). Fail: it reads
`breaking_point` on an able dwarf, or the no-path wording is
gone. Note the flood continues (the jobs are still stuck —
the fix changes the verdict, not the fort); judge by the
CAUSE, not the count. The `reachable` → `unknown` item
(VG-49 §7.1.3) is NOT wired in this track and is not part of
this gate.

Item 4a — no squad assignment on the proof fort (one read):
`GET /v1/snapshot` → `military.squads`. `[]` proves no
squads. `null` means UNKNOWN, not zero — then the Lua probe:

```lua
for _, s in ipairs(df.global.world.squads.all) do
  print('SQUAD', s.id, tostring(s.name))
end
```

via `scripts/lua_probe.py <probe.lua> --port 5001` (read-only
probe — it prints, it assigns nothing). Zero lines = no
squads. If a squad exists, member enumeration is a follow-up
read — the question here is only whether any squad exists.
(The harness has no squad write path, so this should be
negative; it was not verifiable offline.)

## 9. Honest limits

* **Offline only.** No live game, no daemon, no DF, no M1
  drivers. The `--state-dir` flag, the wrapper, and the watch
  are proven by unit tests only (55 passed, §10) plus `ruff
  check` clean; the uniform bar's live half is owed and is
  specified in §7–8. Nothing here is live-verified.
* **Stone, workshops, stills, barrels, food_stacks, ghosts
  unknown.** The 07-23 load evidence gives stocks (wood 3,
  drink 0, food 20) and citizens (11, sane, category 3) but
  not the workshop list, stone, or ghosts. §4's preflight
  closes them live; if any of them is missing, the affected
  run changes shape (e.g. no kitchen/still means the loop
  builds one first, spending wood and ticks).
* **Focus-decay rate unmeasured.** §6's bound (47k–376k ticks)
  is a wiki rule of thumb, not a measurement — the formula is
  "not precisely known" per the wiki. The plan measures the
  rate live instead of assuming it. If the rate is at the slow
  end, the crossing is a multi-day wall-clock wait.
* **Wood-build material order unverified live.** The catalog
  order (stone first) is asserted by stress_relief.py's
  docstring; the live build postcondition names the material
  actually used — read it, don't assume it.
* **Craft-in-stock type token.** The stocks `items.by_type`
  entry for a finished craft is read as type CRAFTS from the
  game enum; the exact token is verified live at Run A.
* **Paths on Mikey's machine.** The wrapper derives the
  scratch DF dir from the repo checkout
  (`<repo>/scratch/m2-embark/df`); the task's live path is
  `~/urist/scratch/m2-embark/df`. If the repo on his machine
  is not at `~/urist`, pass `--df-dir`. The `.venv` path in
  the run-plan commands is likewise the machine's own.
* **The live fort keeps falling and being watched.** Nothing
  in this track touches it — but the coordinator must keep
  the two stacks apart by hand: the scratch daemon is
  unsupervised, the live stack is supervised, and a
  full-stack restart (or a reload-request, §3) can confuse
  them if the scratch daemon is left running.
* **Bar 4's follow-up is not this track.** The guard
  re-specification is specified (§7.6) but the trigger-set
  code change is unbuilt; bar 4 cannot pass until it lands.
* **Check 3 (fresh fort) not needed** per the task — the
  mechanics halves run on Udibendok itself (Run A), so no
  fresh-fort run is planned.

## 10. Verification (offline part)

* Exact AGENTS.md offline invocation (main repo's `.venv` —
  the worktree carries no venv; the invocation is otherwise
  verbatim):
  `.venv/bin/python -m pytest tests/ -q
  --ignore-glob='tests/*_live.py' -k "not TestBriefingsLive and not
  TestCatalogLive and not TestDiagnoseLive and not TestSitesLive and
  not TestTasksLive and not TestWikiLive"` — **3734 passed, 2
  skipped, 13 deselected, 820 subtests passed in 165.10s**.
  Baseline re-run on clean 4a35a88 (stashed, same invocation):
  **3685 passed, 2 skipped, 13 deselected, 788 subtests passed
  in 166.13s** — delta is exactly +49 passed / +32 subtests,
  the new tests in this track, 0 failures either way. (An
  earlier run of the same tree read 3733 passed — one test was
  added by the self-review after it, §10 below.)
* `ruff check src tests scripts`: **all checks passed**.
* New tests alone: `tests/test_dfh.py tests/test_scratch_daemon.py
  tests/test_lp26_focus_watch.py` — **56 passed, 32 subtests
  passed in 3.03s**.
* Pre-push self-review (full diff re-read as a critic):
  - Found and fixed during review: (1) `LIVE_STATE_DIR_NAME`
    in scratch_daemon.py was defined but never used — removed.
    (2) The state-dir/df-dir resolution block was duplicated
    across all four `_cmd_*` handlers — extracted to
    `_resolve_dirs`. (3) The focus watch's docstring said
    "--once read ok" returns 0 — wrong: --once returns 3 when
    not crossed; docstring corrected. (4) `sample_line`'s sort
    key was convoluted and let a bool id sort as an int —
    simplified to an explicit int-or-last key. (5) A zero or
    negative `--interval` would busy-loop or raise inside
    `time.sleep`, and a negative `--timeout` was unchecked —
    both now fail fast with exit 2, with a test.
  - Corrected in review: the `_diagnose_suspended_jobs`
    citation is daemon.py:1969 (call) / 4955 (def), not the
    "1955-1969" range first written; an invented suite count
    (3721) was written into §10 before the suite ran and was
    replaced with TBD, then with the real numbers above.
  - Checked, no issues: every function taking untrusted input
    validates types (`_resolve_state_dir` raises on non-str /
    empty; `validate_setup` returns errors on unusable paths
    and bad ports; `parse_units_payload` raises on a bad
    envelope and skips bad records; `fetch_units` raises on
    HTTP / non-JSON / non-object; `config_mismatches` treats
    a malformed config.json as a mismatch, never as matching);
    every error path ends the right thing (guards refuse with
    exit 1 and a named live thing protected; a dead RPC
    refuses the start; a stale config refuses the start; the
    watch fails after 3 consecutive fetch failures, never a
    silent "no crossing"); no duplicated blocks left (one
    `_resolve_dirs`, one `scratch_config`, one
    `config_mismatches` for both init and start); no stale
    comments/docs (DAEMON.md's pid-file line now says
    per-state-dir; the `--state-dir` help and module
    docstring match the behavior; the watch's defaults are
    pinned to scratch_daemon.py's by comment); every new
    public seam has an offline test (`--state-dir` incl. the
    spawn threading, all wrapper guards, all watch parsers
    and exit codes); no test was weakened (the pre-existing
    test_dfh tests pass unchanged — `_args` gained the
    `state_dir: None` key only).

## 11. Files changed

* `scripts/dfh.py` — `--state-dir` on start/stop/status/daemon;
  `dfh start` threads it to the spawned child daemon.
* `scripts/scratch_daemon.py` — second-daemon wrapper
  (init/start/stop/status) with live-separation guards.
* `scripts/lp26_focus_watch.py` — need-focus crossing watch
  against a daemon's `/v1/units`.
* `tests/test_dfh.py` — `--state-dir` resolution table,
  spawn threading, status/stop argv tests.
* `tests/test_scratch_daemon.py` — config, guards, round-trip,
  RPC preflight, start-guard tests.
* `tests/test_lp26_focus_watch.py` — payload parse table,
  token resolution, loopback fetch, `--once` exit codes.
* `docs/DAEMON.md` — "Second daemon (scratch fort)" section;
  the pid-file line now says per-state-dir.
* `docs/integrations/INTEGRATION-LP26-UDIBENDOK.md` — this file.
