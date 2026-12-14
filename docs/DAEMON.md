# DF Agent Harness — Daemon (`dfh`)

The daemon is the long-running process that plays the fort: it owns the
one DFHack RPC connection, polls the game, runs the planner every 30 s,
and serves the REST API + SSE event stream. DF 0.47.05 pinned, never
50.x.

## Lifecycle

```sh
cd ~/workspace/df-agent-harness
.venv/bin/python scripts/dfh.py start    # daemon + HTTP on 127.0.0.1:8765
.venv/bin/python scripts/dfh.py stop     # graceful stop (forced quicksave; ~45 s)
.venv/bin/python scripts/dfh.py status   # health + poller/planner counters
```

- `dfh start` refuses to start a second daemon in the SAME state
  dir (pid file). A second instance for another fort is a
  different state dir: see "Second daemon (scratch fort)" below.
  The daemon does NOT launch DF itself — launch DF first
  (`bash scripts/recover.sh` after a VM reboot, or
  `DISPLAY=:99 ./dfhack` from `third_party/df_47_05/`).
- Startup binds HTTP first (VG-1): `/v1/health` answers during
  the startup connect/collect/backfill with `ready: false`,
  `starting: true`, `startup_phase` (`binding_http` /
  `connecting` / `seeding` / `starting_planner`) and
  `startup_elapsed_s`; every other route answers
  `503 DAEMON_STARTING` until init finishes and the planner
  starts, so pre-init state never serves as fresh. `dfh start`
  waits for `ready: true`, not just a health answer. A stop
  during startup aborts init at the next phase checkpoint
  (before poller/planner start, no stop-time quicksave); a
  startup failure frees the port again.
- `dfh stop` is graceful: it quicksaves, stops the poller, publishes
  `daemon_stopped`, pauses the game (a stopped daemon never leaves
  the fort running unsupervised), and shuts down the HTTP server. (A SIGTERM handler
  that called `stop()` synchronously deadlocked against
  `serve_forever()` on the same thread — fixed 2026-11-26: the handler
  only sets a flag and kicks shutdown from a helper thread.)
- DF ignores SIGTERM: stop the game with `pkill -9 -x Dwarf_Fortress`.
  The daemon survives a dead game (planner ticks fail on the focus
  probe, poller skips) and resumes when DF is back on the map — but it
  does NOT reinstall the watcher into a relaunched DF on its own;
  restart the daemon after a reload.
- After a VM/cell reboot, apt packages (xdotool, SDL/GL libs)
  are gone until the system package replay restores them.
  `scripts/recover.sh` handles it: the apt step is non-fatal, and
  xdotool is extracted from cached .debs into
  `scratch/tools/` (source `scratch/tools-env.sh` for PATH/LD_LIBRARY_PATH)
  and the SDL/GL libs into `scratch/deblibs/` (LD_LIBRARY_PATH).
  The daemon resolves bare `xdotool` via PATH, so start it with that
  environment when the system packages are missing.

## State dir

`~/.config/df-agent-harness/`:

| File | Contents |
|---|---|
| `config.json` | ports, intervals, thresholds (see below) |
| `token` (0600) | bearer token for the HTTP API |
| `journal.db` | planner decisions + daemon events (SQLite) |
| `events.jsonl` | watcher event log (append-only, drained with a persistent offset) |
| `drain-offset.json` | watcher drain offset (no full-log replay on restart) |
| `daemon.pid`, `daemon.log` | pid file, stdout log |

## Second daemon (scratch fort)

The scratch fort (Udibendok, region5) runs on its own DF
(Xvfb `:98`, DFHack RPC 5001) beside the live fort, and the
LP-26 proof runs need the planner loop pointed at it — a second
daemon instance. It is a different state dir, not a different
binary:

```sh
.venv/bin/python scripts/scratch_daemon.py init    # writes the scratch config.json
.venv/bin/python scripts/scratch_daemon.py start   # HTTP :8770, DFHack :5001, display :98
.venv/bin/python scripts/scratch_daemon.py status
.venv/bin/python scripts/scratch_daemon.py stop
```

The scratch state dir is `~/.config/df-agent-harness-scratch/`
(own config.json, token, journal.db, pid, log); the scratch
`config.json` sets `df_dir` to `scratch/m2-embark/df` (its
quicksave/backup guardrails then read the scratch saves, not
the live ones), `diary_enabled` false, and `loop_paused` true
(the loop starts paused — resume it deliberately after the
preflight). The wrapper refuses a setup that would touch the
live state dir, the live ports (8766/5000), or the main DF
tree, and refuses to start when the scratch DF's RPC does not
answer or `DFH_AGENT_TOKEN` is set (it would shadow the
scratch token file). The underlying flag is
`dfh.py --state-dir DIR` (all four subcommands); `dfh start`
passes its state dir to the daemon it spawns, so the child
never falls back to the default dir. Full design + run plan:
`docs/integrations/INTEGRATION-LP26-UDIBENDOK.md`.

An M1 driver run targets the LIVE daemon by default
(`http://127.0.0.1:8766`, token in the S2 state dir
`~/.config/df-agent-harness-scratch-s2/token`). Point it at a
scratch daemon explicitly instead:
`m1_driver.py --daemon-url http://127.0.0.1:8770 --state-dir
~/.config/df-agent-harness-scratch` (the state dir also
supplies the token and the world.db the driver clears/reads;
`--token-path` overrides the token alone). Eval and acceptance
runs target the live S2 daemon by default too (`eval_run.py`
`--daemon-url` / `--token-path` / `--state-dir`,
`acceptance_run.py` `--daemon-url` / `--state-dir`);
`score_run.py` never touches the daemon — it scores a run log
plus the store/events files offline. The LP-26 proof runs are
planner-loop runs and do not need a driver.

## Config (`config.json`)

| Key | Default | Notes |
|---|---|---|
| `http_host` / `http_port` | 127.0.0.1 / 8765 | localhost-only |
| `df_host` / `df_port` | 127.0.0.1 / 5000 | DFHack RPC |
| `display` | *(required — no default)* | Xvfb display for xdotool. The display is a property of the daemon instance: live `:99`, scratch `:98`/`:97`. A daemon started without one fails at startup instead of guessing — a scratch daemon must never fall back to the live `:99` and key its game. Set it in `config.json` or with `dfh.py --display`. |
| `loop_paused` | false | planner loop starts paused; persisted by `POST /v1/control/daemon/pause\|resume`, and an explicit edit while the daemon is down survives the next start (VG-28). Only a real JSON bool is honoured — a malformed value, or a config file that cannot be parsed/honoured at all, starts paused (fail closed); a missing file is a fresh daemon and starts running |
| `allow_raw_actions` | false | `lua`/`command` endpoints return 403 unless true |
| `no_auth` | false | bearer token required unless true |
| `fast_interval` | 6.0 s | poller lite collect while running |
| `paused_interval` | 10.0 s | poller lite collect while paused |
| `slow_interval` | 60.0 s | stocks + mandates cadence |
| `planner_interval` | 30.0 s | plain-interval wait between planner ticks (loop paused / task in flight / unreadable clock) and first-tick delay; NOT a minimum unpaused window — the advance window ends on `advance_target_ticks` (game-tick-waits) |
| `advance_target_ticks` | 1200 | game ticks the advance window guarantees between planner ticks (0 disables) |
| `advance_max_seconds` | 240.0 s | advance-window wall cap |
| `advance_poll_seconds` | 0.5 s | advance-window clock/pause poll cadence (overshoot past the target is at most one poll of game time) |
| `planner_max_actions` | 2 | survival actions executed per tick (threat P1 + needs P1/P2; throughput step B) |
| `planner_other_actions` | 1 | non-survival actions executed per tick (all other domains; throughput step B) — effective cap is the sum, 3/tick |
| `backoff_s` | 180.0 s | per-goal backoff after a failed action |
| `quicksave_interval` | 1800.0 s | first quicksave 30 min after daemon start (not on tick 1) |
| `min_free_disk_bytes` | 10 GiB | H9 disk-space guard: below this much free space on the save filesystem the daemon skips the quicksave (stops creating backups) and journals a `daemon_error` (`DISK SPACE LOW ...`) — the game keeps playing, never fails to save disk. See "Backup pruning (H9)" below. |
| `drink_warn` / `drink_critical` | 20 / 5 | drink units |
| `food_warn` / `food_critical` | 15 / 5 | food units |

Poll intervals were raised 2026-11-26 (fast 2.0→6.0, slow 30→60)
after measuring ~98% RPC-server saturation at the old rates (lite
collect ~1.6 s every 2 s + planner ~3 s/30 s + slow ~5 s/30 s →
queueing → 30 s timeouts → stale replies).

## Endpoints (all `127.0.0.1:8765`, bearer token except `/v1/health`)

| Route | Method | Notes |
|---|---|---|
| `/v1/health` | GET | no auth; daemon + DF reachability, the answering daemon's identity (`pid`, `state_dir` — `dfh status` only reports `health.ok` when that identity is its own state dir's daemon, else `ok: false` with `foreign_daemon: true`); also the H10 tick-watch snapshot (`tick_stagnant`, `tick_stagnant_seconds`, `tick_stagnant_last_tick`) |
| `/v1/state` | GET | poller's **lite** last_state (fast sections only), not a full collect |
| `/v1/status`, `/v1/units`, `/v1/unit/{id}` | GET | live reads |
| `/v1/buildings`, `/v1/jobs`, `/v1/items`, `/v1/reports`, `/v1/map`, `/v1/cursor` | GET | live reads |
| `/v1/events` | GET | SSE stream + JSON |
| `/v1/journal`, `/v1/goals`, `/v1/tasks` | GET | journal, goals, tasks (+create/get/done/delete) |
| `/v1/control/daemon` | GET | daemon state |
| `/v1/actions/{pause,dig,undesignate,chop,gather,build,deconstruct,stockpile,order,order-remove,queue-job,labor,key,cursor,lua,command}` | POST | verified actions; `lua`/`command` need `allow_raw_actions` |
| `/v1/tasks/{name}` | POST | run a composed task |
| `/v1/control/quicksave`, `/v1/control/daemon/pause`, `/v1/control/daemon/resume` | POST | control |

## How the daemon ticks

1. **Focus probe first.** Every planner tick and every poller cycle
   probes the GUI focus (`dfhack.gui.getCurFocus`, GUI state only)
   before any world-state read. While the game is on a no-fort focus
   (`movieplayer`, `title`, `loadgame`, `dfhack/lua`, `dfhack/lua/*`)
   the cycle is skipped — a full Lua collect during map load crashed
   DF twice live (2026-11-26, double-free abort at "Resetting
   textures"). The watcher drain is file-only and still runs.
2. **Dialogs.** A known modal dialog (`topicmeeting`, `textviewer`,
   `topicmeeting_takerequests`, `requestagreement`) is dismissed with
   its verified key and the tick is skipped. An unknown focus is
   logged once as `dialog_blocked` and the tick is skipped — never
   blind-keyed.
3. **Full collect + decide.** The planner decides from a full
   `observe.collect` (~3 s), never from the poller's lite snapshot
   (deciding from lite state hallucinates drink 0 / no workshops).
4. **Act (max 2 actions/tick)** through the verified `act()` path;
   failures back off that goal for 180 s (no blind retries) and are
   journalled with the reason.
5. **Unpause at end of tick.** Actions re-pause the game after their
   waits; without this the fort sits paused for the whole interval.
   A critical threat (hostile ≤5 tiles) journals `threat_hold` and
   the tick stays paused through decide, but it still decides and
   still unpauses at the end of the tick — the hold never skips the
   tail (the old early return froze S1 for ~1h on 2026-12-02).

## Tick-watch / hang detector (H10) + frozen-tick guard

The planner loop notes the game tick of every completed full
collect, timestamped at the tick end (after the tick-end unpause —
the tick body runs paused, so a collect-time stamp would count
paused time toward stagnation and false-fire on a slow tick), and
a dedicated `dfh-tick-watch` thread checks it every 30 s: when the
tick has not advanced for > 10 minutes while the game is unpaused,
the loop is resumed, and no save is in flight, it journals one
`tick_stagnant` event (stagnant seconds + last tick) and the
`/v1/health` `tick_stagnant` field goes true. One event per
episode — a tick completing re-arms it. The same firing engages
the frozen-tick guard (same threshold, so alert and guard can
never drift apart): while engaged, the planner tick skips its
decide+act step, so no rule, model, or HAL decision is made on
the frozen tick — the 2026-12-05/06 live loop made 222 decisions
on frozen tick 222241 for 6h36m while the alert only watched.
The tick itself keeps running (probe, dialog advance, collect,
unpause), so a stalled screen can still clear; a waiting HAL
decision is dropped on engage and again on thaw, since it was
based on the frozen tick. The first tick that completes on a
different game tick (forward, or back after a reload/rewind)
disengages the guard and deciding resumes on the next tick.
The guard never kills DF, never touches the save, and never
pauses the game — a paused game could never advance its tick,
so a guard that paused it could never disengage on its own.
`/v1/health` also carries `tick_guard_engaged`,
`tick_guard_frozen_tick`, and `tick_guard_engaged_seconds`.
The clock only runs while all three gates hold, so a paused game,
a paused loop, a long save, map load, and the LP-9 backfill can
never fire it. The check lives on its own thread, not only in the
planner loop: live 2026-12-03 a planner tick wedged in
`_derive_sites` RPC retries for 12+ min while the game was frozen,
starving the loop-only check, so no event fired despite 677 s of
stagnation. When the pause flag cannot be read (dead RPC,
contended lock) the event falls back to the last known value and
says so in its detail ("pause flag unreadable; last known unpaused
(read Ns ago)") instead of overclaiming a live read.

## Rewind: the caches go with the void timeline (R2-23)

A rewind reloads an older save. The diary and the season records past
the fort's date are voided (LP-24); the caches built on that timeline
are voided with them (`Daemon._invalidate_timeline_caches`, called
from `_check_rewind_from_status` on any rewind — a backward fort
clock counts even when no diary/season record exists to void). The
check runs at daemon start, on every planner tick, and from the
poller when it observes the clock move backward between polls: the
poller half covers a DF relaunch on an older save while the daemon
survives with the loop paused, where neither start nor tick has run
(live 2026-12-12: `/v1/snapshot` served the void tick for its full
600 s max age, and the detector diffed the rewound state against the
future baseline, journaling spurious arrivals; the poller now resets
the detector to a fresh baseline before diffing). The cleared caches
are the placement, sites, moods, thread-reach, trade plan, depot/farm
plan, item-values, nobles probe, ghosts and flood-connectivity
caches, the last full state, the score context, the season start,
the server spatial cache, the tick-watch state (so `/v1/health`
stops naming the void tick), any waiting external decision, and the
last HTTP snapshot. Each is re-derived on its own next tick or time
gate, so the cost is one re-derive, and a snapshot taken straight
after the reload cannot name the old fort's site, caravan, moods or
ghosts. The `rewind_void` journal row names the caches it cleared
(or says `none`), so the event is auditable.

A forward run clears nothing: the check is a no-op, and clearing good
caches on every tick would throw away a verified site or trade plan.

The Store and the bus journal are voided on the same path (LP-25).
Rows dated past the rewound clock — trend/unit samples, deaths,
buildings first seen in the void span, job first-seen rows, and bus
events (`events.jsonl` + the in-memory ring and its dedup keys) —
are deleted, because a re-reached day's diary feed, the death
backfill and the restart seeds read exactly those rows and the
voided future would re-enter through them. Rows at or before the
rewound tick are the shared ancestor timeline and stay: the
pre-rewind Store history is the year tier's evidence and is never
wiped wholesale by the rewind check (the sample path's
`clear_timeline` remains only as a safety net). A building spanning
the rewind keeps its row with `last_seen_tick` clamped to the
rewound tick. The single-row caches with no absolute tick (snapshot
baselines, areas, survey) and the cumulative job accounting clear
whole and re-derive/re-seed on the next tick. Residue past the
clock is itself proof of a rewind, so a restart after the
diary/season future was already voided still voids the residue;
the bus file is scanned on the first check of a run, on any proven
rewind, and whenever the ring or Store shows residue. When bus
rows are removed a `timeline_void` marker row stamped at the
rewound clock takes the next seq, so seq is never reused across
the void. Derived memory goes with the files: recent events past
the clock, recorded-death ids whose rows were voided, and ghost
names (re-seeded from the voided journal); the detector's restart
seeds are re-based on the rewound state. The `rewind_void` journal
row names the Store counts and bus rows voided. Two residues are
deliberately not voided: the watcher log (`dfh-events.jsonl`, in
the DF dir and shared across forts, its rows carrying no fort
identity) and `journal.db` (the append-only decision audit).

## Backup pruning (H9)

Dated autobackups accumulate at ~50 MB per quicksave (1800 s
interval → ~2.4 GB/day of continuous play). Two pieces keep
that bounded, both from 2026-12-03 (policy approved the same
day: keep the newest 24, never delete anything younger than 7
days, one keep per in-game week, 10 GiB disk threshold;
deletions authorized under that policy only):

- **The pruner** (`scripts/prune_backups.py`, dry-run by
  default, `--delete` to actually delete). Guards are IN CODE,
  not policy: never the base save folder (derived from the
  live-save pointer's lineage — no hardcoded save; the old
  default named a retired fort), never the pointer's
  folder (`--save-pointer`), never the newest dated backup,
  never anything younger than `--min-age-days` (default 7, wall
  clock age of `world.sav`), never `dead-*` / `crash*` /
  `damaged` folders (crash evidence — deleted only on Mikey's
  direct call). The delete path re-checks every guard at delete
  time. Backup matching reuses `fort_watch._dated_backups`, so
  the 20-char truncated-stem rule matches the restore path
  exactly (a >20-char base backs up as `<first-20-chars>-<date>`).
- **The disk-space guard** (in the daemon, see
  `min_free_disk_bytes` above): below 10 GiB free the daemon
  skips the quicksave and journals a `daemon_error` — the game
  keeps playing.
- **Enablement:** the pruner runs weekly as a USER systemd
  timer, `urist-prune-backups.timer` →
  `urist-prune-backups.service` (both in `systemd/`, installed
  to `~/.config/systemd/user/` — no passwordless sudo on Mikey's machine;
  Linger is on, so it fires logged-out too). The timer is
  DRY-RUN ONLY: it reports what would be pruned to the journal
  and deletes nothing. Arming deletion is coordinator-owned:
  add `--delete` to the service's `ExecStart`, reload, and run
  once — only after the dry-run report is reviewed. The first
  live deletion run is the coordinator's, not this track's.
  Live dry-run 2026-12-06 ~06:07 UTC: 88 S2 dated backups (the
  population grows as the fort plays — 89 within the hour), all
  younger than 7 days, 0 to delete, 116 GiB free; once the
  population ages past 7 days the same policy deletes 12 / frees
  ~558 MB (see `proof/h9-pruner-enablement/dry-run-report.md`).

## Pause guard (added 2026-11-26, after the drink-0 incident)

While the daemon loop is paused, the game must be paused. The
planner loop runs `_pause_guard()` every iteration (every
`planner_interval`, 30 s): if the loop is paused but the game is
running, it re-pauses the game at once and logs a `pause_guard`
anomaly in the journal (`daemon_events`). This closes the "game
running free with no driver" hole: on 2026-11-26 a reload loaded
the drink-0 backup and the game came up unpaused, and ran free
with drink 0 and no driver until the parent paused it by hand.
A failed guard read never kills the loop; the next iteration
retries. Verified live 2026-11-26: a manually unpaused game was
re-paused by the guard within one interval, twice (the daemon-start
race and the manual unpause), with 2 `pause_guard` rows logged.

## Reload and run guards (added 2026-11-26, same incident)

- **reload_fort.py, GUARD 1 — pause verification after every load.**
  After any load, the pause flag is re-read; if the game came up
  unpaused, `set_paused(True)` pauses it at once (Space-key
  fallback, verified by re-reading) and the pause is re-verified.
  A reload must never leave the game running, even for a moment.
  The post-load pause state is logged every time.
- **reload_fort.py, GUARD 2 — refuse bad saves.** After loading,
  drink/citizens/date are read and reported. A save with drink < 10
  (~2 days at the measured M1 burn of ~5/day) is refused — exit 3,
  game left PAUSED — unless `--force` is passed. A bare region name
  must never silently land the fort on a drink-0 state again.
- **m1_driver.py, GUARD 3 — pre-flight check.** Before a run starts
  the driver verifies: game paused (fresh RPC read via
  `GET /v1/pause`, not the poller's cached state), drink >= 10,
  citizens > 0, daemon loop paused. Any failure refuses the run
  (exit 2) and says which check failed. On exit — normal, error, or
  crash — the driver re-pauses the game and verifies the pause stuck
  via `GET /v1/pause`, retrying once. The driver never exits with
  the game running.
- **M1 start procedure.** Always name the save explicitly with
  `--exact` (e.g. `scripts/reload_fort.py region2-00125-04-01
  --exact`). Never use a bare region name for an M1 start while the
  newest backup is a bad state. The driver runs its pre-flight
  against that save before the model is consulted.
- **`GET /v1/pause`** returns the fresh RPC pause flag
  (`{"paused": bool}`), for run-script pre-flight checks. The
  snapshot cannot answer this (`paused_read` restores the entry
  pause state after the collect) and `/v1/status` is the poller's
  cached state, which only updates while paused — both would lie
  about a running game.

## RPC robustness (learned live 2026-11-26)

- **Stream poisoning:** a call that times out mid-reply leaves a
  partial reply in the socket; every later call then reads the stale
  leftover and returns empty text in ~300 ms. Fix: `call_raw` drops
  the socket on ANY exception after the request is sent; the next
  call auto-reconnects (the failed call is NOT retried — its Lua may
  already have run). `run_lua_json` resets on invalid JSON;
  `run_section` verifies the reply's `"section"` tag and resets +
  returns ok False ("stale reply") on mismatch.
- **Quicksave:** `dfhack-run quicksave` writes only to
  `data/save/current/`, NOT to `region1/world.sav` — the daemon
  verifies the region save's mtime advanced and logs a
  `daemon_error` when it did not. Quicksave blocks RPC ~30–40 s.
- **First-tick quicksave bug:** `_last_quicksave` was initialised to
  0.0, so the first planner tick fired a quicksave immediately
  (a save landed ~30 s after daemon start, and the game died right
  after it). Fixed: initialise to `time.time()`.

## Known limits

- The daemon does not survive a cell reboot (nothing does); restart
  it after `recover.sh`.
- The `daemon_stopped` journal row is sometimes missing after a
  clean stop (log_event can fail silently, e.g. DB lock) —
  observability only.
- `/v1/screen` is not implemented (ASCII profile not active).

## Fort-fall auto-reload (LP-19 — implemented, NOT yet proven live)

When the fort falls, DF stays alive at the title screen, so the
supervisor's pid watch never fires and the daemon only stops its
loop (LP-16). A separate watcher service closes the loop:
`urist-fort-watch.service` runs `scripts/fort_watch.py`, which
polls `journal.db` for new `game_over` events and restarts
`urist-df-main.service` through the supervisor, then verifies
the reload (`GET /v1/status` shows citizens > 0) and resumes
the planner loop (`POST /v1/control/daemon/resume`) — without
the resume the resurrected fort would sit paused forever, since
the daemon restarts with `loop_paused` persisted True. A
resurrection-count guard stops reload loops: max 3 resurrections
from the same save; the 4th fall writes one
`fort_resurrection_guard` journal event and restarts stop until
a coordinator deliberately resets the count (`fort_watch.py
reset --save <save>`). State lives in
`~/.config/df-agent-harness/fort-resurrection-<save>.json`.
Stop the watcher during eval runs — an eval anchor fall must
not be resurrected or counted. Full design, N reasoning, wiring,
and the live-proof bar: `docs/integrations/INTEGRATION-lp19-auto-reload.md`.

## Model presentation

This section is required by the 2026-11-27 presentation constraint
(GOAL.md, coordinator log 2026-11-27 ~17:47 PT): every new system
must state how its information reaches the model, what it costs,
and what it deliberately does not push. The snapshot stays an
index: counts, exceptions, and diffs only, about 4,700 tokens
typical, never a replacement for full state. Budgets hold (target
30K, warning 60K, compaction 100K, hard cap 140K on a 200K
window), enforced by the assembler's token accountant with its
cut order. No system bolts its own dump onto the snapshot.

### Snapshot: the daemon owns the clock, not the text

The daemon does not write snapshot text. It owns the loop and
the clock (§How the daemon ticks) and assembles the snapshot
from the fresh collect through the assembler. What reaches the
model from the daemon is the snapshot itself, the suggestion,
and the failure feedback when a tick or an action fails. The
daemon's own state (poll intervals, RPC health, pause guard
state, reload guards) never enters the snapshot. The model sees
the fort, not the machinery.

**Token cost.** At 7 dwarves and at 50 dwarves alike, the daemon
layer costs 0 tokens in the snapshot: it writes no section. Its
cost is the snapshot it assembles, stated in OBSERVE.md. It does
not grow with population, because the daemon adds no text of
its own at any population.

### Query route: GET /v1/status and GET /v1/health (live)

GET /v1/health needs no auth and says whether the daemon is up.
GET /v1/status returns the daemon's state, but after a restart
its cache is stale: the live snapshot (GET /v1/snapshot) is the
truth, not /v1/status. The agent asks the health route when it
needs to know the daemon is alive; it never asks for the
daemon's internals. The control routes (POST /v1/control/*) are
for the operator and the driver, not for the playing model:
agent tools never include pause/unpause.

### Briefing: none from this layer

The daemon does not brief. It delivers the briefings that
briefings.py fires, on the events the event system raises. A
daemon restart, a poller hiccup, or an RPC retry is logged, not
briefed. The model is never told about machinery unless the
machinery has failed and the run cannot continue, in which case
the run ends with a hard error, not a briefing.

### Opportunities: none from this layer

The daemon does not suggest. It runs the snapshot's suggestion
as a fallback at 6 idle ticks (the stall handling), and it
sharpens the prompt at 3 idle ticks. Both are daemon behavior,
not opportunities. The opportunities section carries facts
about the fort, never facts about the daemon.

### What the system deliberately does NOT push, and why

- **Daemon internals.** Poll intervals, RPC retries, pause
  guard state, and reload guards are operator concerns. The
  model sees the fort. Pushing internals would be noise the
  model cannot act on.
- **Stale status.** After a restart, /v1/status is stale. The
  presentation never presents a stale number as fresh. The
  live snapshot is the truth.
- **The clock as a number.** The daemon owns the clock; the
  agent owns decisions. The snapshot carries the date and the
  tick. The daemon never tells the model how many ticks it has
  left to decide.
