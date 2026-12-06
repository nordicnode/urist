# STATE.md — daemon poller can unpause the game under an in-progress task

Branch: `track/daemon-poller-unpause` (from `origin/main` 69657e1).
Worktree: `/home/mikey/urist-worktrees/daemon-poller-unpause`.
Scratch only. Live S2 fort/daemon never touched.

## Status

- [x] Step 1 — reproduced live on scratch (pre-fix, main 69657e1).
- [x] Mechanism corrected (see below) and fix implemented.
- [x] Post-fix live proof (run `run_repro.py --arm post`).
  2026-12-06 ~21:27–21:37 PT: phase N 0 `_Fail` incidents, all
  farm runs HTTP 200 on the known no-job reason; phase D
  `restore_undid_pause: false`. Details in PROOF.md.
- [x] Offline suite (exact AGENTS.md invocation) + ruff +
  self-review. Suite: 6887 passed, 2 skipped, 13 deselected,
  1506 subtests passed. Ruff clean. Self-review in SELF-REVIEW.md.
- [x] Commit + handoff to coordinator (no merge — coordinator merges).
  Commit 4095b6b on `track/daemon-poller-unpause`.

## Step 1 — reproduction (PRE arm, 2026-12-06 ~21:05-21:13 PT)

Scratch stack (own display/RPC/state dir): DF copy
`~/urist/scratch/daemon-poller-unpause/df`, Xvfb :104, RPC 5004,
daemon 8795, save `gen2-region7-00332-0-00336-05-02` (tick 146775 at
load). Full `observe.collect` took **21.8 s** on this fort. Driver:
`proof/daemon-poller-unpause/run_repro.py` (two phases per arm).

### Phase N — natural race, real daemon surface (loop LIVE)

Daemon with `loop_paused=false`, `planner_interval=20`,
fast/paused/slow at defaults (6/10/60); three consecutive
`POST /v1/tasks/farm` (building 8, wait 120) while a second client
`GET`s `/v1/snapshot` every 20 s and a monitor polls `get_paused`
every 0.2 s. Result:

- **The exact farm-incident signature, reproduced**: daemon log
  `2026-12-06T05:12:17 dfh actions: set_paused Space fallback
  suppressed (send_space=False; wanted True, got False)`, then the
  traceback `routes_tasks.task_run -> run_task -> _run_single_task ->
  _run_farm_task -> _wait_for_paused (actions.py:1166, the re-pause
  set_paused(True, send_space=False)) -> _Fail("verification",
  "pause flag did not stick: wanted True, got False")`, surfacing as
  HTTP **502** on farm run 2 (runs 0-1 failed on the known no-job
  state, as in the farm investigation). One distinct `_Fail`
  incident (the daemon log carries it on two lines: the suppression
  print + the traceback; the driver's "2" count double-counted
  lines — the PROOF.md counts distinct incidents).
- 43 pause transitions in ~7 min: the flag was being flipped by
  several writers at once (task bursts, tick actions' bursts,
  snapshot restores, tick-end unpauses). The snapshot call ending
  05:12:14 and planner tick 2 (started ~05:10:34, 9 decisions, tick
  1 took 235,781 ms) were both in flight around the 05:12:17 hit;
  the 0.2 s trace cannot name which write landed in the window, and
  the fix covers all writers rather than one.

### Phase D — deterministic mechanism, direct RPC (no daemon)

One thread runs `paused_read` with a slow full collect whose entry
state is RUNNING (entry check: paused=False, tick 148213 -> 148314);
mid-read a second thread (the "task") pauses and tight-loops
`set_paused(True, send_space=False)`. Result:
**`restore_undid_pause: true`** — after the reader's restore the
game was running (`paused_after_restore: false`) although the task
paused it and never unpaused it. The restore wrote False because its
entry state was False. No `set_paused` failure fired in this phase
(the narrow write->verify window did not align in one restore), so
phase D proves the undo deterministically and phase N proves the
`_Fail` symptom.

## Mechanism — correction to the brief

**The brief's literal mechanism is wrong, and the code proves it:
`EventPoller` never calls `set_paused` or `paused_read`** — on main
69657e1 and on the farm branch (`track/farm-wait-reachability`,
checked). It only collects when the game is already paused
(`events.py: _poll_once_locked`, `get_paused` check, early return
while running). There is no poller restore to fix, and no 20 s
poller default exists anywhere (defaults are fast 6 / paused 10 /
slow 60 / planner 30; the farm daemon's configs on disk all show
those defaults). The "poller at 20 s" in the farm note is loose
language for the periodic loop; the periodic actor that writes pause
state is the **planner tick** (full collect ~22 s here, tick-end
unpause) plus any `paused_read(restore=True)` caller.

The defect class is real and is what reproduced: **concurrent pause
writers with no ownership, and task actions run outside the daemon
lock.** Verified in code:

- `_run_step` (action kind) and `_run_single_task` collect state
  under `self.lock`, then call `act(...)` — whose `_wait_for_paused`
  burst loop does all its `set_paused` calls — with **no lock held**
  (daemon.py:10939-10982, 11573-11576 vs the `act` call sites).
- The planner tick-end `_unpause_at_tick_end` writes
  `set_paused(False)` under the lock, so it can land between a
  task's `SetPauseState(True)` write and its verify read -> the
  `wanted True, got False` `_Fail`.
- Any `paused_read(restore=True)` (HTTP `/v1/snapshot` via
  `server/context.py:85`, task step state collects, site search)
  whose entry state was running restores False at the end, undoing
  a task's pause made mid-read (phase D).
- `_wait_for_paused`'s own `finally` restores its entry state
  blindly — same stale-entry shape.

Per the brief ("if the reproduction does not show it, say so and
stop; do not build on an assumed mechanism"): the poller-restore
mechanism does not reproduce because it does not exist. The race
that DOES reproduce is this same-class race via the tick-end
unpause and `paused_read` restores, so the fix targets those writers
instead of the poller. Nothing was built on the assumed mechanism.

## The fix

Pause-state ownership, three parts (all minimal, `set_paused`
semantics untouched — a `send_space=False` caller still fails
loudly by itself, VG-42; `_vg46_space_retry` and
`actions.unpause_with_guard` untouched). The first draft was
generation-aware restores (a registry of verified writes); it was
replaced before any test ran, because it misses the phase-D case:
the task's `set_paused(True)` there is a *redundant* write (the
game is already paused by the reader), so it changes no state and
bumps no generation, yet the reader's restore still undoes the
task's pause. The correct restore rule is active ownership, not
generation — and a generation check can also wrongly skip a
correct restore when a short foreign task finishes mid-read. The
generation code was reverted (`git checkout` of `actions.py` +
`read_safety.py`) and the design below applied instead
(`apply_fix2.py`, plus `apply_fix2b.py` — the read-safety restore
moved inside the lock).

1. **Mutual exclusion for the write->verify window**
   (`actions.py`). A second `ContextVar` carries the daemon's RPC
   lock (`pause_rpc_lock`, installed alongside `pause_owner` at
   the three scopes below). `set_paused` is a thin wrapper that
   acquires it for the whole write+verify (body moved to
   `_set_paused_inner`), so *every* pause write is serialized —
   all writers go through `set_paused`. `_wait_for_paused` holds
   it across each [ensure-paused + predicate-read] triple and
   across the finally's [get + active-check + set]; the burst
   sleep stays outside the lock, and the lock is never held across
   a sleep. `paused_read`'s finally holds it across [get +
   active-check + restore]. The lock is the daemon's own RLock
   (re-entrant: callers that already hold it — the tick collect,
   the snapshot route, the quicksave worker — re-enter it), and it
   is a leaf lock (daemon-lock -> client-lock order only, no
   inversion). With no lock installed (plain CLI, scripts, tests)
   every call is a bare write exactly as before.
2. **Active-owner restore check** (`actions.py` +
   `read_safety.py`). `pause_owner(name)` mints a unique token
   per scope (`"task"` around `run_task`, `"tick"` around
   `_planner_tick` in `_planner_loop`, `"action"` around the
   direct-action route in `server/routes_actions.py`,
   `"snapshot"` around the HTTP snapshot/state reads in
   `server/context.py` `get_state`/`collect_section`), kept in a
   process-wide active set and on the thread's own stack
   (ContextVar, same shape as the existing `popup_resolver`).
   `paused_read` and `_wait_for_paused` finally skip their
   restore — with one log line — when a *foreign* owner is
   currently active (a token in the active set that is not on this
   thread's stack). This covers the redundant-write phase-D case;
   same-owner nested writes (an `act()` inside a `paused_read`)
   do not block the restore; concurrent same-kind tasks get
   distinct tokens; nested sub-tasks exit before the outer
   restore; and the last scope out performs its restore, so
   deferred restores compose and nothing is left paused by a
   skip. With no owner installed the active set is empty and
   behaviour is exactly the old one. Game-side flag flips (a
   popup force-pause) are not `set_paused` writes and are not
   tracked — out of scope, owned by the LP-17/guard paths.
3. **Tick-end unpause respects task ownership** (`daemon.py`
   `_unpause_at_tick_end`): inside the lock, after the
   `_loop_paused` re-read, skip the unpause when
   `self._task_depth > 0` (same stand-down shape `_pause_guard`
   already uses), with one log line. Defense in depth alongside
   (1): the task's own wait restores its entry pause state when
   it ends, so the game is not left paused; the next tick-end
   unpause runs normally. A nested task run by the planner itself
   finishes before the tick end, so `_task_depth` is back to 0
   and the tick still unpauses.

Known remaining direct writers, NOT touched here (follow-up, see
below): `dialogs.advance` (`set_paused(False/True)`) and the
advance-clock route (`routes_events.py:196,203`) — deliberate
control transfers, not stale-entry restores. The M1 pre-flight
pause starvation item is the same lock-contention class but is
queued separately and was NOT taken here.

## Verification (uniform bar)

- `proof/daemon-poller-unpause/run_repro.py --arm pre|post`: same
  scratch save, same phases. Pre: phase N 1 distinct `_Fail`
  incident + farm run 2 HTTP 502; phase D `restore_undid_pause:
  true`. Post (to run): phase N 0 `_Fail` incidents, all farm runs
  ending on the no-job reason (no 502); phase D
  `restore_undid_pause: false` (game still paused after the
  reader's restore).
- Offline suite with the EXACT AGENTS.md invocation, ruff clean,
  pre-push self-review in SELF-REVIEW.md.
- No regression: poller still collects, tasks still run,
  pause/unpause otherwise unchanged (the post arm's phase N is the
  live check: farm tasks run, ticks run, snapshots answer).

## Follow-ups (for the coordinator)

- `dialogs.advance` and the advance-clock route write pause state
  outside the ownership check: a dialog advance racing a task wait
  can still land in a write->verify window (narrow, unproven live).
  Candidate: route those writes through the same owner registry, or
  hold the daemon lock across the advance.
- The phase-N `_Fail` attribution (tick-end vs snapshot restore)
  could not be pinned from the 0.2 s trace; a writer-tagged pause
  trace (log the owner token with each verified write) would pin
  the next one. The owner tokens added here make that cheap.
- The farm task still fails on the no-PlantSeeds-job state (game
  side, known); unrelated to this race.
