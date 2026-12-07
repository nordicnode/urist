# PROOF — dig-ok1-stone (PARTIAL — wind-down, 2026-12-07)

Track branch: `track/dig-ok1-stone`, base `origin/main` `53b7ec7`.
Worktree: `/home/hatch/workspace/df-agent-harness-worktrees/dig-ok1-stone`.
Scratch: `/home/hatch/workspace/df-agent-harness/scratch/dig-ok1-stone`
(display `:120`, RPC `5020`, HTTP `8805`; DF pid `64459`,
Xvfb pid `64446`, daemon pid `65959` — see Teardown).
Save: S2 `gen2-region7-00332-0-00334-07-15` (copied from the
ghost track's scratch copy, never the live fort). Live daemon/fort
untouched; Mikey's machine asleep. No FreeInference key use.

**Status: PARTIAL.** The (92,96,64) shape is reproduced live and
root-caused to the stage level; the up-stair follow-up is
recorded with stone still 0 and NOT yet explained; the
deep-room leg, the JSON-serialization fix, and the
deep_xy-restart hypothesis are all OPEN (stated below).
Wound down on parent instruction 2026-12-07 ~07:30 PT — no
successor; the local AI takes over from HANDOVER.md.

## The original event (grounded)

- Coordinator log ~2026-12-05 05:32–05:35 UTC: S2 decision 1504,
  tick 131849 — `dig_to_completion` ok=1, down-stair dug at
  (92,96,64) "for the slab chain"; stone still 0, mason/slab
  step stayed blocked. (The live journal with the full row is
  on Mikey's asleep machine; only the log summary is on the VM.)
- First check vs merged `ab5fc24` (dig-ok1-no-designation): that
  fix is about the SHALLOW site's ground-level overshoot (stairs
  in open air at z176, zero designations). This row is a
  different shape: a DEEP down-stair through a dug room floor.
  `ab5fc24` does not cover it. Merged `f53e153`
  (ghost-slab-chain-stone-zero) routes the slab chain to dig for
  stone via `stone_dig.dig_gate` / the §5 plan — it does not
  change what a single down-stair yields.

## Live reproduction (this track, scratch S2 save 334-07-15)

Baseline (snapshot tick 218906, daemon rule decider):
stone 0, drink 171, food 47, wood 515, 24 citizens.
Snapshot Dig section: **"Dig (deep): down-stair at (92,96) into
the stone below the dug room — the shallow room is dug out"**.
The derived site is deep, deep_xy=(92,96), room_z=64,
surface_z=65, stair column (95,95) (STAIR_DOWN at z65,
STAIR_UP at z64, stone at z63).

Tile ground truth (live probes, `tile_shapes`):
- (92,96,64) FLOOR (dug room floor), (92,96,63) WALL (solid),
  (95,95,63) class `stone`.
- Room map z64 (x92–94, y93–98): **ten STAIR_DOWN tiles**
  already carved in the room floor, three STAIR_UP below
  at z63 ((94,94), (92,95), (94,95)); no deep room dug at z63.
- Miners: 3 MINE holders, all holding picks in play
  (Udib Kinrigòth stress 4, Goden Zonurvad stress 2,
  Tekkud Udilùst stress 6); 5 picks in play, 0 on the ground.

### The (92,96,64) down-stair — REPRODUCED

- HTTP `dig_to_completion` [92,96,64] down-stair: designation
  set, job 6513 (CarveDownwardStaircase) spawned, claim watch
  timed out at 30 s — because the game clock was FROZEN by an
  open liaison meeting (`focus: topicmeeting`, year_tick stuck
  at 218923 through 30 s unpaused). The HTTP response then
  crashed serializing the result (see side finding below).
- Meeting resolved with the harness's proven programmatic
  route (`dialogs.resolve_topicmeeting`, dipscript jump to the
  farewell step) + `dismiss_current` on the farewell
  textviewer. Focus back to `dwarfmode/Default`; clock ran
  (218924 → 219120 in 10 s unpaused).
- Once the clock ran, job 6513 completed: **(92,96,64) now
  reads STAIR_DOWN, job gone, designation gone — stone still 0.**
  A second down-stair I designated at (93,93,64) likewise dug
  once the clock ran. **This is decision 1504's shape, live:
  a down-stair dug at (92,96,64), ok=1-equivalent, stone 0.**
- Root cause at the stage level: the deep down-stair carves
  the SOIL room floor. A soil floor yields no stone by
  construction; the stone lives one level down (z63, class
  `stone`). So ok=1 + stone 0 is the deep_stairs stage working
  as designed — NOT a false ok in `dig_to_completion`'s
  completion check (verify_dig confirmed terrain changed:
  FLOOR → STAIR_DOWN). The slab chain's expectation ("dig for
  stone") is only met by the FULL deep sequence
  (stairs → upstairs → room), not by the first stage alone.

### The up-stair — dug ok=1, stone STILL 0 (OPEN)

- Direct `act(dig_to_completion)` [92,96,63] up-stair
  (daemon stopped, clock running): **ok, 4.2 s, job 6538,
  worker 12518 (Tekkud), verify complete, terrain_ok,
  (92,96,63) now STAIR_UP. Stone after: 0.**
- The up-stair carved into the stone layer (z63 reads `stone`
  at the stair column) yet no stone appeared in stocks. NOT
  explained in this session: whether the carve yields a
  boulder that lands uncounted (on the ground / unstockpiled),
  whether `stocks.lua` stone_units lags, or whether an
  up-stair carve yields nothing. The deep-room leg (which
  should yield stone in bulk) was NOT run — wind-down.
- Note the live fort previously HAD stone transiently
  (run-review 2026-12-06: "1 stone in stock" during a
  MakeCrafts failure), so boulders from stair carves may be
  consumed by stone-craft jobs before the mason/slab step
  sees them. Unproven.

## Side finding — HTTP dig result unserializable for stair modes (OPEN, not fixed)

- `verify_dig` returns `result["shapes"]` keyed by TUPLE
  `(x, y, z)` for stair modes (`digging.py`, `verify_dig`
  return). Every terminal path of `dig_to_completion` embeds
  that verify dict in the result `detail`
  (`actions.py`: cancelled / claim-timeout / completed paths).
  The HTTP route serializes with plain `json.dumps`
  (`server/helpers.py` `_json`) → `TypeError: keys must be
  str, int, float, bool or None, not tuple` → the client gets
  `RPC_ERROR` and never sees the result. Reproduced live on
  the (92,96,64) call (daemon log 15:16:37 traceback).
- Daemon path is unaffected (in-process `act()`); the daemon
  journal degrades gracefully (`json.dumps(detail,
  default=str)` raising TypeError is caught → detail NULL).
  So this does NOT explain decision 1504 (daemon-path ok=1).
  Fix shape (not attempted): stringify the shapes keys in
  `verify_dig` (or sanitize in `_json`). Needs its own track.

## Hypothesis — deep_xy resets on daemon restart (OPEN, not proven)

- The ten carved down-stairs + three up-stairs + no deep room
  fit this mechanism: `deep_xy` is cached only in memory
  (`daemon._dig_site`); on every daemon restart it is
  re-derived by `deep_column_tile` (nearest FLOOR tile to the
  stair column), and a previously-dug column reads `passage`,
  so a NEW column is picked and the stage resets to
  `deep_stairs`. Each restart carves one more soil-floor
  down-stair (ok=1, stone 0) and the machine rarely survives
  long enough at one column to reach `deep_room`. S2's daemon
  restarted 36× in the Dec 6 review window, which fits the
  count. **Not proven:** no restart-cycle test was run in
  this session (no daemon restart + re-derive observation).
  The fix, if proven, belongs in the daemon: persist
  `deep_xy` (or the whole `_dig_site`) across restarts, or
  re-derive to the nearest PASSAGE column with an undug tile
  below instead of the nearest floor tile. Do not implement
  on the hypothesis alone.

## What the daemon did on scratch (observational)

- Rule decider, ticks 1–3 (218906–218910): 2 + 7 + 2
  decisions. Rule 4a fired `slab:dig` ("dig down for stone
  (memorial for Kivish Alåthudiz)") on tick 2 but DEFERRED
  (non-survival budget cap). No dig was executed by the
  daemon on scratch; the digs above were my direct calls.
- Tick-1 snapshot showed "0 citizens / no miner able to dig"
  — a transient units-collect failure on that tick (units
  section failed); tick 2's rule 4a firing proves the gates
  passed once the collect worked. Direct `units.lua` reads
  24 citizens / 3 MINE holders throughout.

## Offline verification

- Full offline suite (exact AGENTS.md invocation) was NOT
  run in this session — no code was changed, so there is
  nothing to gate. If a successor adds the JSON fix or a
  deep_xy persistence fix, the suite + ruff must run then.
- No regression test was added: the reproduced shape
  (down-stair ok=1, stone 0) is correct stage behaviour,
  not a defect, so there is nothing to pin as a failure.
  A test pinning "deep_stairs yields no stone; only the
  full deep sequence yields stone" would be an offline
  `stone_dig` stage test, not a live-shape test — left open.

## Teardown

- Daemon: `dfh.py stop` hung 180 s (SIGTERM not exiting,
  HTTP down, process sleeping in futex wait) — SIGKILLed by
  explicit PID 65959 after verifying cwd = this worktree.
  Stale `daemon.pid` file remains in the state dir (pid 65959).
- `teardown_scratch.py teardown --stack
  scratch/dig-ok1-stone/stack.json`: see teardown output in
  the wind-down report (run at push time).
- Stack file: `~/workspace/df-agent-harness/scratch/dig-ok1-stone/stack.json`
  (display :120, RPC 5020, HTTP 8805; DF 64459, Xvfb 64446,
  daemon 65959).

## Files (this worktree, `proof/dig-ok1-stone/`)

- `PROOF.md` (this file), `SELF-REVIEW.md`
- `start_scratch.py` — scratch DF launcher (:120 / RPC 5020,
  S2 334-07-15 save from the ghost track's scratch copy)
- `probe.py` — snapshot / dig / journal client for the
  scratch daemon (HTTP 8805)
- `ground_truth.py` — direct-RPC miners / picks / column probes
- `direct_dig.py` — direct `act()` dig probe (down / up /
  room / stone-only), tuple-key-safe result printing
