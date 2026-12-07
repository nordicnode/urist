# scratch-bus-job-completed — PROOF

## Verdict: BY DESIGN (negative, no code change)

The scratch bus (`state/events.jsonl`) carries no `job_completed`
rows **only for completions that happened before the daemon
started** (or while it was not running). The bus is not a mirror
of the watch log: it carries exactly the rows the daemon's poller
drained while running. When the daemon runs, completions land on
the scratch bus 1:1 with the watch log — including a real brew.
There is no writer defect to fix, and rewiring the bus to
duplicate the watch log is explicitly out of scope (brief §4).

## The mechanism (the exact gate)

`drain_start_offset` (`src/dfagent_harness/events.py:2541`,
called from `Daemon.start`, `src/dfagent_harness/daemon.py:2384`):

- a saved drain offset for this log file resumes from it;
- else, when the state dir already holds journal history, the
  first drain replays from byte 0 (`drain_replay_expected`,
  `events.py:2519`);
- else — **a fresh state dir — the first drain starts at the
  watch log's CURRENT END**, so every `JOB_COMPLETED` row written
  before daemon start is skipped by design. The docstring's
  reason: replaying a copied DF install's whole watcher history
  into the journal poisons year scoring (measured 2026-12-06:
  31,858 in-window rows from other forts).

So the diary-brew-feed scratch observation — bus with zero
`job_completed` rows while the watch log had the brew — is the
fresh-state-dir case: that run's brew completed before its
daemon started draining (or while no daemon was running), and
the bus never sees it. The feed reads both sources today, which
is why the feed still had the brew.

## Writer trace (file + function + trigger)

1. **Watcher (game side):** `install_watcher`
   (`events.py:2667`) installs `watch.lua` eventful handlers in
   the live game; `onJobCompleted` appends a `JOB_COMPLETED`
   row to `df/dfh-events.jsonl` (the watch log). Installed once
   at `Daemon.start` (`daemon.py:2360`); best-effort.
2. **Drain (daemon side):** `EventPoller._poll_once_locked`
   (`events.py:2861`) calls `WatcherDrainer.drain`
   (`events.py:2626`) → `drain_watch_log` (`events.py:2320`) →
   `watcher_record_to_event` (`events.py:2237`): a
   `JOB_COMPLETED` record becomes a `job_completed` bus event
   (`source="eventful"`, dedup key
   `job_completed:<id>:<type>:<year>:<tick>`).
3. **Publish:** `EventBus.publish` (`events.py:2145`) assigns
   `seq`/`id` and appends the stamped event to
   `state_dir/events.jsonl` (the bus journal) plus the in-memory
   ring.
4. **Trigger:** the poller thread, started by `Daemon.start`
   (`daemon.py:2536`, `self.poller.start()`), drains every poll
   — fast interval 6 s while running, paused interval 10 s
   while paused (`EventPoller`, `events.py:2720`). Loop-paused
   does NOT stop the drain; only a stopped daemon stops it.
   `POST /v1/control/advance-clock` additionally runs one
   `poll_once` after each slice
   (`server/routes_events.py:134`).

Nothing gates the writer on scratch-vs-live: same code, same
intervals. The only difference is run history — the live daemon
runs continuously against a reused state dir, so its drain
offset resumes and every completion lands.

## Reproduction (VM scratch fort)

Stack (recorded in
`~/workspace/df-agent-harness/scratch/scratch-bus-job-completed/stack.json`):
Xvfb `:110`, DF RPC `5010`, daemon HTTP `8795`, DF copy
`scratch/scratch-bus-job-completed/df`, state dir
`scratch/scratch-bus-job-completed/state`, save
`region2-00125-04-01` restored pristine from
`saves-clean/region2-00125-04-01-clean`, loop paused, diary off.
Bring-up: `proof/scratch-bus-job-completed/bringup.py`
(adapted from the completed-ids-misbucket track's bringup).

### Phase A — daemon running, job completes: rows land

- Baseline (daemon up, tick 104388, date 125-04-03, drink 33):
  bus `job_completed` = 5, watch `JOB_COMPLETED` = 5 — five
  autonomous completions drained during the earlier unpaused
  window already sat in the bus.
- `POST /v1/tasks/make_barrel` → ok, job 88, completed on
  building #7 (Carpenters). After one advance-clock slice
  (3001 ticks): bus = 8, watch = 8.
- Bus row: `seq 51 CustomReaction job 88 tick 106362 source
  eventful`, 1:1 with the watch-log row. Full output:
  `repro-phase-a.json`.

### Phase B — job completes while the daemon is DOWN, fresh state dir: row skipped (the gate, live)

- Before stop: bus = 8, watch = 8.
- Daemon stopped (SIGTERM, pid 41232 gone). Queued
  `make_barrel` job 90 over RPC directly, unpaused, waited:
  watch log gained `JOB_COMPLETED job 90 CustomReaction tick
  112149 worker 5410`. Bus stayed 8.
- Daemon restarted with a **fresh state dir** (pid 43959).
  After 45 s of poller cycles: **bus = 0, watch = 9**.
  `drain-offset.json` read `{"offset": 3724, ...}` and the
  watch log's size was 3724 bytes — the drain started exactly
  at the log's current end, skipping all nine pre-start
  completions including job 90.
- Control (daemon running): `POST /v1/tasks/make_barrel` →
  job 92 ok; after 30 s: **bus = 2, watch = 11**. The two bus
  rows are `seq 40 job 91 tick 114047` and `seq 48 job 92 tick
  115976` — both completed while the daemon was up. Job 90
  (tick 112149, completed while the daemon was down) is the
  only one of the 11 watch-log completions absent from the bus.
  Full output: `repro-phase-b.json`.

### Phase C — a real brew, daemon running: row lands

- Clean base has no still, so one was built first:
  `find_sites` (workshop/Still 3×3) → `[95, 108, 175]`;
  `POST /v1/actions/build {kind: still, pos: [95,108,175]}` →
  ok, still #8 built at `[96, 109, 175]`, construction_stage 3
  (the route holds the RPC lock + pause ownership across the
  build, so the poller cannot race the running game).
- `POST /v1/tasks/brew` → ok, job 101, completed on building
  #8. Drink 32 → 36, brewable 3 → 2.
- After one advance-clock slice: bus = 17, watch = 26 (15
  autonomous completions also drained in the build+brew
  windows). The brew row: bus `seq 68 / evt-68`,
  `job_completed`, `job_id 101`, `job_type CustomReaction`,
  `tick 121839`, `year 125`, `worker_id 5412`,
  `pos [96, 109, 175]`, `source eventful`,
  `dedup_key job_completed:101:CustomReaction:125:121839` —
  identical to the watch-log row.
  Full output: `repro-phase-c.json`.

## Live S2 comparison (read-only)

VM copy of the live S2 bus
(`~/.config/df-agent-harness-scratch-s2/events.jsonl`, copied
2026-12-03, read-only): 32,997 rows, **10,665
`job_completed`** — the live bus carries them because the live
daemon runs continuously against a reused state dir. Same writer,
same drain; the difference is uptime + state-dir reuse, not a
scratch gate.

## What was NOT changed

No source change: the tree is untouched (`git status` clean
apart from the proof files). The diary feed's sources were not
touched (it reads both bus and watch log today, and that dual
read is exactly what covers the pre-start case). No fix is
warranted: changing `drain_start_offset` to replay on a fresh
state dir would reintroduce the poisoning it was built to stop
(31,858 stale in-window rows, 2026-12-06).

## Suite + ruff

- Offline suite, exact AGENTS.md invocation:
  **7478 passed, 2 skipped, 13 deselected, 1680 subtests passed
  in 341.07 s** (exit 0; full log
  `proof/scratch-bus-job-completed/offline-suite.log`).
- Ruff: `ruff check proof/scratch-bus-job-completed/` — **all
  checks passed** (2 unused imports fixed first).

## Teardown verification

`scripts/teardown_scratch.py teardown --stack
~/workspace/df-agent-harness/scratch/scratch-bus-job-completed/stack.json`
— daemon pid 43959 SIGTERM/exited gracefully, DF pid 41180
SIGKILLed, Xvfb pid 41166 SIGTERM/exited; "stack
'scratch-bus-job-completed' is DOWN (all pids gone, ports free)".
Independent re-check (`teardown_scratch.py check`, exit 0):
daemon 43959 gone, DF 41180 gone, Xvfb 41166 gone, ports
5010/8795 free, display :110 socket gone. No other track's
stack touched (other DFs on :113/:116 left alone). Scratch DF
copy + state dir left on disk for the record (teardown stops
processes only, never deletes files).
