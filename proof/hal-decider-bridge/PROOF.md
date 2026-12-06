# PROOF.md — hal-decider-bridge

Branch `track/hal-decider-bridge`, worktree
`/home/mikey/urist-worktrees/hal-decider-bridge`, base
`origin/main` @ `4394e60`. Scratch only; the live daemon (8766)
and live fort S2 were never touched by this track (see §8 for
a live-loop event observed, not caused, during the run).

Rig: own scratch DF tree
`/home/mikey/urist/scratch/hal-decider-bridge` (copy of the
build-workshop-tick-budget tree, pristine save
`gen2-region7-00332-0-00337-04-08` restored), Xvfb :109, DFHack
RPC 5009, daemon HTTP 8795, state dir
`.../hal-decider-bridge/state`, `decider: "external"`,
`diary_enabled: false`, loop paused at start. Daemon launched
with `HOME=/tmp/hal-nohome` (empty dir) so the FreeInference
key and Free Pi JWT were unreachable even if any code path had
looked for them. Scripts: `start_scratch.py` (this dir),
`launch_scratch_daemon.py` / `restart_scratch_daemon.py` /
`scratch_tools.py` / `journal_check.py` / `prompt_parity.py` /
`zero_traffic.py` / `stop_scratch.py` (this dir, except the
launch/restart scripts which live in `/tmp/hal-bridge-staging`
on Mikey's machine).

## 1. Gates

- Full offline suite, exact AGENTS.md invocation:
  **7072 passed, 2 skipped, 13 deselected, 1532 subtests
  passed** in 235.85 s; `ruff check src tests scripts docs`:
  **all checks passed**. First run had 7 failures in
  `TestSnapshotLoopWarnings` (fresh-path `loop_tick` read
  `_planner.ticks` directly; a stubbed planner has no `ticks`)
  — fixed with `getattr`, re-run green. New tests:
  `tests/test_hal_decider.py`, 30 passed, 11 subtests.
- Pre-push self-review: `SELF-REVIEW.md` (worktree root).

## 2. Rig start

- `start_scratch.py`: `GUARD 1 OK` — pristine save loaded,
  focus `dwarfmode/Default`, date 337-04-08, paused=True,
  32 citizens, drink 828, food 59, wood 199.
- Scratch daemon healthy (pid 2839004, later restarts
  2844642, 2863261): `df_reachable: true`, DF 0.47.05,
  DFHack 0.47.05-r8, `loop_paused: true` at start, then
  resumed deliberately via `POST /v1/control/daemon/resume`.

## 3. HAL ticks (the worker is me, via `scripts/hal_decider.py`)

Tick table (game tick, decider, fallback, rows) from the
scratch journal (`state/journal.db`, `decisions`):

| game tick | decider | fallback | rows | note |
|---|---|---|---|---|
| 109713 | rule | no_hal_decision | 12 | loop paused start, empty inbox |
| 111294 | rule | no_hal_decision | 11 | post-restart tick 1 |
| 112844 | **hal** | — | 3 | decision-1: cook order, gather, dig |
| 114649 | rule | no_hal_decision | 11 | inbox empty between posts |
| 116307 | **hal** | — | 2 | decision-2: cook order, brew |
| 117986 | rule | hal_decision_stale | 12 | stale test |
| 119678 | rule | hal_decision_invalid | 12 | invalid test |
| 125350 | rule | no_hal_decision | 11 | post-restart tick 1 (inbox dropped) |

**HAL share: 2 of 8 ticks (25%)** — 5 `hal` rows. The other
6 ticks fell back to rule by design (3 empty inbox, 1 stale,
1 invalid, 1 restart). The worker cadence here was manual
(read the prompt, decide, post — slower than the 5-min
cron's intended cadence); the 25–50% band in the runner
brief is the expectation at cron cadence, and 25% is inside
it at the slow end.

Decision-1 (snapshot 111294, loop 1, posted before tick 2):
`manager_order_create PrepareMeal x5` → **executed ok**;
`designate_gather [181,159,65,191,169,65]` → **executed
ok**; `designate_dig` (no box/mode — harness filled
`[92,93,64,92,93,64] down-stair` from the derived site) →
**deferred** (other-budget cap 1/tick; gather took the
slot — it stays in the deferred queue, not lost). Food was
57 and falling, drink 825, stone 0, kitchen idle. The cook
order matters: `queue_job cook` is NOT a cook (direct
PrepareMeal produces nothing, live 2026-12-04) — the HAL
decision used the manager order, and a `PrepareMeal` job
was active in the Jobs section afterwards (oldest 14118
ticks). Food still fell 57 → 41 → 37 over the run: one
cook job at a time cannot outpace 32 dwarves eating — a
fort-economy finding, not a bridge defect. Brewables rose
5 → 10 → 11 stacks (gather working); brews queued at both
stills by the end.

Decision-2 (snapshot 114649, loop 3): `manager_order_create
PrepareMeal x5` → executed ok; `queue_job brew x2` at Still
bldg_40 → executed ok. (Farm planting was deliberately NOT
proposed: the snapshot says do not guess a crop, run the
farm task; the rule engine planted a crop on the next rule
tick instead. The stone-craft relief was already covered by
the safety net's `make_craft` row.)

## 4. Fallback behaviour, each case proven live

- **Empty inbox** — ticks 109713, 111294, 114649, 125350:
  `rule` rows, fallback `no_hal_decision`, event
  `model_failure: no_hal_decision: no HAL decision waiting`.
  The loop never stalls.
- **Stale** — decision posted with `base_loop_tick: 1`
  against loop 5: tick 117986, 12 `rule` rows, fallback
  `hal_decision_stale`, events `hal_decision_stale: base
  snapshot loop tick 1, now 5 (age 4 > 2)` and the matching
  `model_failure`. The stale brew never executed.
- **Invalid** — decision with action `no_such_action`
  (fresh `base_loop_tick: 5`): tick 119678, 12 `rule` rows,
  fallback `hal_decision_invalid`, events
  `model_action_rejected: no_such_action: unknown action`
  and `model_failure: hal_decision_invalid: 1 proposed, all
  rejected`. The unknown action never executed.
- **Restart drops the inbox** — valid brew decision posted
  (`base_loop_tick: 6`, `inbox_waiting: true` confirmed via
  `GET /v1/decider/prompt` before the restart), daemon
  restarted, next tick 125350: 11 `rule` rows, fallback
  `no_hal_decision`, event `no HAL decision waiting`. The
  brew never executed. The prompt endpoint 503s with
  `NO_SNAPSHOT` until the first post-restart tick records a
  snapshot — expected, not a failure.

## 5. Zero provider traffic

- Daemon env (read from `/proc/<pid>/environ`): `HOME=
  /tmp/hal-nohome`; no `FREE*` / `TOKEN` / `JWT` /
  `API_KEY` variables. `/tmp/hal-nohome` stayed empty.
- `grep -ci` for `freeinference|free-pi|freepi|deepseek|
  api_key|jwt|chat_once` over the whole daemon log:
  **0 hits**.
- `model_failure` events in the scratch journal: only the
  three HAL reasons (`no_hal_decision`,
  `hal_decision_stale`, `hal_decision_invalid`) — no auth
  failures, no timeouts, no provider errors.
- Code-level: every decider test injects a transport that
  raises if ever called; all 30 tests pass. `ExternalDecider`
  never constructs a transport; the provider clients read
  their key files only inside the per-attempt transport
  construction that external mode never reaches.
- The `llm` path is untouched (config value + `_model_decider`
  branch only) and still tested: the full suite includes the
  `ModelDecider` / provider tests, all green.

## 6. Prompt parity (real fort)

`prompt_parity.py` against snapshot 125350 (loop 1
post-restart): `GET /v1/decider/prompt` vs a direct
`ModelDecider._prompt` on the same snapshot text —
**messages identical: True, system identical: True, user
identical: True** (system 4,487 chars, user 91,175 chars,
catalog omissions: none). HAL decides on byte-identical
input to the model. The unit test
`test_prompt_parity_with_model_decider` proves the same
offline.

## 7. Two fixes found by verification (not by review)

1. **`loop_tick` off-by-one.** `_record_snapshot` runs
   before `planner.tick()` increments `planner.ticks`, so
   the cached snapshot for tick N was stamped `N-1` while
   the decider's counter reads `N` at that tick's decide().
   Fixed by stamping `ticks + 1` (the tick the snapshot was
   assembled for). After the fix the scratch snapshot read
   `loop_tick: 1` for tick 1 and `loop_tick: 2` for tick 2,
   matching the decider counter at consume time; a decision
   from snapshot N is age 1 at tick N+1 and stale at N+3.
   The fresh (`?fresh=1`) path reports the last completed
   tick (`planner.ticks`), documented in code.
2. **Mid-tick journal reads undercount.** A journal read
   taken while a tick is still in its postcondition phase
   shows only the deferred rows — executed rows land at
   `_finish_action` after the batch collect. The first HAL
   tick briefly looked like "only the dig landed" for this
   reason; the full row set (cook executed, gather executed)
   was there once the tick finished. PROOF reads only
   finished ticks (daemon log `tick N done` line).

## 8. Live loop — observed, not caused

At ~09:40 PT, while stopping the scratch rig, the live
daemon (8766) did not answer health checks. Read-only
diagnosis from the S2 journal: the live DF (RPC 5000)
refused connections (`daemon_error: could not connect to
DFHack RPC at 127.0.0.1:5000`), the live daemon stopped
gracefully (`daemon_stopped graceful`), and a new live
daemon started at ~09:41:40 PT (pid 2869324, from the main
repo's `scripts/dfh.py`, port 8766) — a live DF crash and
the live loop's own restart, while this track was stopping
its scratch rig. This track never touched port 8766, RPC
5000, the main repo's daemon, or any live process (all
kills were pid-file / cwd-scoped to the scratch tree), and
took no action on the live loop. The newest S2 journal rows
at the time were `http_429` fallbacks. Flagged here for the
coordinator; the live daemon was alive (pid 2869324, still
booting, health 000) at the end of this track's run.

## 9. Cleanup

Scratch daemon stopped (SIGTERM, then SIGKILL after 10 s),
scratch DF killed by PID after the cwd check (pid 2837690;
all other DFs left alone), Xvfb :109 stopped. Scratch tree
and state dir left in place for the coordinator's inspection.
No cron created, no live config flipped, no merge, no deploy.
