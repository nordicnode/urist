# Proof — year-run-save-strategy (SCOPE.md §5 item 2)

Periodic quicksave strategy for the 336-day S0 year run: the driver
schedules, the daemon saves, the driver verifies on disk +
`journal.db`, never from the quicksave status field. Crash recovery
is proved on scratch by SIGKILL + reload from the newest dated
backup.

## Design (what shipped)

- **Interval:** `--quicksave-every-days`, default **7.0 game days**
  (8400 ticks). 0 disables mid-run quicksaves; the exit quicksave
  still fires. Defence, from the year-tier pilot pace (~153 s/day):
  7 days is ~18 min wall between saves; a quicksave costs ~5 s on
  this young scratch fort (up to ~97–104 s on mature S2), so 1–9%
  overhead; a crash loses at most the interval plus the effects in
  §"Loss bound, refined". 1 day would cost up to ~40% overhead on
  a mature fort; 30 days risks ~76 min wall + ~66 model calls.
- **Layer:** driver schedules, daemon saves. The driver checks
  due-ness at the top of each decision tick, after the fresh
  snapshot (covers model, noop, and model-failure branches
  uniformly), and calls the daemon's existing
  `POST /v1/control/quicksave` — the same call the exit path
  already used. No new save mechanism, no new endpoint. The
  daemon's own periodic quicksave (`quicksave_interval`, 1800 s
  wall) never fires during a driver run: planner ticks do not run
  while the loop is paused for a driver run. That is the gap this
  track closes.
- **Daemon change:** `status()` gains `"save_dir"` (the daemon's
  own last-known live dir, refreshed by every quicksave resolve).
- **Verification** (`src/dfagent_harness/quicksave_verify.py`):
  verdicts `ok` (new dated backup AND `world.sav` advanced),
  `ok_sav_only`, `skipped_already_saved` (daemon journaled a
  same-date skip and that backup exists complete on disk — the
  existing backup IS the restore point, VG-44),
  `failed`, `failed_overwrite` (a pre-existing dated backup's
  `world.sav` mtime changed — restore point lost),
  `unverified` (never a guessed verdict). `save_dir` comes from
  the daemon status first, `fort-identity.json` second; if
  neither answers, the verdict is `unverified`. `df_dir` is read
  back from `state-dir/config.json`; empty `""` reads as unknown,
  never defaulted (the pilot's failure mode). The status field is
  recorded only as `status_field`, informational.
- **Crash recovery:** `reload_fort.py` resolves the newest dated
  backup by in-game date suffix, never mtime; proof kills DF with
  SIGKILL by pid after a cwd check and reloads from it.

## Stack (collision note)

The brief assigned `:110` / RPC 5010 / daemon 8796, but the
`hal-diary-writer` track took exactly that triple first (its DF
pid 2964653 on 5010, daemon pid 2967153 on 8796, X `:110`,
started ~11:11 PT 2026-12-06). Bringup refused with "port 8796
busy". Their stack was left untouched. **This track used
`:111` / RPC 5011 / daemon 8797** (verified free at the time).
The coordinator needs to re-issue or record the assignment —
two tracks were given the same triple.

- State dir: `/home/mikey/urist/scratch/year-run-save-strategy/state`
  (NOT `/tmp` — wiped by VM service restarts).
- DF copy: `/home/mikey/urist/scratch/year-run-save-strategy/df`.
- Pristine save: `region2-00125-04-01` from `saves-clean`.
- Model: Free Pi `deepseek-v4.1-flash-1017`. Live S2 daemon
  (8766) and the FreeInference key untouched.

## Bringup

2026-12-06 ~11:15 PT: `BRINGUP-OK display=:111 rpc=5011
daemon=8797 save=region2-00125-04-01 date=125-04-01`. Pruned 4
inherited save dirs for the save stem, restored the pristine
save. DF wrapper pid 2971383, daemon pid 2971764 on 8797,
daemon healthy (`df_reachable: true`, DF 0.47.05 / DFHack
0.47.05-r8). Verified via RPC 5011: focus `dwarfmode/Default`,
date 125-04-01, drink 38, tick 101323, paused True. Via daemon
`/v1/snapshot`: tick 101323, 7 citizens. Via
`/v1/control/daemon`: `save_dir: region2-00125-04-01`,
quicksave idle.

## Proof runs (all `--window 150`, daemon 8797)

### Runs 1–2 — Free Pi hourly-ceiling outage, no saves

Free Pi was in an hourly-ceiling outage: model calls returned
HTTP 429 `hourly_ceiling`, each taking ~4–6 min to fail. No
model call succeeded in runs 1–2; 0 actions in either run.
Provider outage, not a driver defect.

- Run 1 (`logs/m1-year-save-proof.jsonl`): start 101323,
  interval 0.5 d, due 101923. All 5 model calls failed 429.
  Ended tick 5 at 101919, "model failed 5 ticks in a row" — 4
  ticks short of the due point. No quicksave. Exit did not
  quicksave (rc 2, not 0 — correct per design).
- Run 2 (`logs/m1-year-save-proof2.jsonl`): start 101919,
  interval 0.5 d, due 102519. Deliberately SIGTERMed after tick
  3 (snapshot 102210, 2 failures). Game verified paused True
  after; driver gone.

### Run 3 — first periodic quicksaves, live play
(`logs/m1-year-save-proof3.jsonl`, interval 0.25 d, start 102210)

| tick_no | kind | tick | verdict | backup | took |
|---|---|---|---|---|---|
| 4 | periodic | 102656 | ok | `region2-00125-04-01-00125-04-02` | 5.1 s |
| 5 | periodic | 103313 | ok | `region2-00125-04-01-00125-04-03` | 5.0 s |
| 6 | exit | — | ok | `region2-00125-04-01-00125-04-05` | 5.0 s |

6 snapshots, 4 model failures, 1 successful model turn (tick
5: 6 actions, all ok — built Still #8, food stockpile #9,
queued make_bed x2, designate_gather 16 shrubs, enabled
HERBALIST + BREWER). The build_workshop wait ran the clock
~103313 → 105987 (+2674 ticks, ~2.2 days in one wait — the
pilot's long-wait pattern). Ended "day complete" at tick
106137 (end_tick 104610), 6 actions, 0 idle ticks.

### Run 4 — one wait jumps over the due point and the run end
(`logs/m1-year-save-proof4.jsonl`, interval 0.25 d, start 106739)

| tick_no | kind | tick | verdict | backup | took |
|---|---|---|---|---|---|
| 2 | exit | — | ok | `region2-00125-04-01-00125-04-10` | 5.0 s |

2 snapshots, 0 failures, 1 action (brew). Tick 1's action
wait ran the clock 106739 → 112277 (+5538 ticks, ~4.6 days),
jumping clean over the due tick (107039) AND the end tick
(107939). The end check precedes the quicksave check in the
loop, so the periodic save never fired — the exit quicksave
covered the end, so nothing was lost. Finding: the interval
bounds save *attempts*; a single wait can jump past a due
point, and a due save near the run's end is skipped in favour
of the exit save. (The diary write timed out at 2 min in this
run; the exit quicksave still fired after it.)

Note the start tick: run 3's exit quicksave unpause window
advanced the fort 106137 → 106739 (+602) — see §"Save cost
in game time".

### Run 5 — crash recovery #1, same-date skip costs 180 s
(`logs/m1-year-save-proof5.jsonl`, interval 0.25 d, start 112905)

| tick_no | kind | tick | verdict | backup | took |
|---|---|---|---|---|---|
| 3 | periodic | 113402 | ok | `…-00125-04-11` | 5.0 s |
| 4 | periodic | 114221 | ok | `…-00125-04-12` | 5.0 s |
| 6 | periodic | 114545 | skipped_already_saved | `…-00125-04-12` | **180.1 s** |

8 snapshots, 4 model failures, 10 successful actions, driver
SIGTERMed by me at ~12:30 PT to make way for the fixed-code
run 6 (no `run_end` record — deliberate). The tick-6 skip:
backup `-04-12` already existed for in-game date 125-04-12,
so the daemon skipped and journaled `quicksave_skipped`
(id 117). The driver only watched the disk, so it burned the
whole 180 s poll before `verify_quicksave` read the journal
row. The verdict was right; the wait was pure waste. Fixed
(see §"Fix found live").

**Crash, kill 1:** live tick read via daemon snapshot
(token-authenticated) **114371**, date 125-04-12. DF
SIGKILLed by pid (2971394, cwd-checked); other DFs
(3038642, 3047253, 3050467) left alone. Reload via
`recover_scratch.py` (no args): `RECOVER-OK
folder=region2-00125-04-01 date=125-04-12 tick=114221
paused=True citizens=7 drink=42`. **Loss 150 ticks**
(114371 − 114221), inside the 300-tick proof interval.

Caveat on kill 1 (found live, fixed in the proof script):
`resolve_save("region2-00125-04-01")` returns the LIVE
folder, not the newest dated backup — the base name itself
matches `reload_fort`'s date regex, so it is treated as an
exact dated folder. The live `world.sav` and the `-04-12`
backup held the same state at 114221 (same size, 11374303
bytes), so the resumed tick is exact, but the folder identity
was not the dated backup. `recover_scratch.py` now takes an
optional explicit dated folder (kill 2 uses it). Changing
`reload_fort.resolve_save` itself is out of scope — the live
reload path depends on its current semantics.

The daemon reconnected to the relaunched DF on its own: a
`/v1/snapshot` poll ~1 min after the reload returned 503
(transient), then `df_reachable: True` and the reloaded tick.
**No daemon restart.** Run 5's driver also survived the
kill+reload and kept deciding (ticks 5–8, actions after the
reload) — the reloaded state at 114221 was identical to the
state its pre-kill snapshot described.

### Run 6 — fix verified live, crash recovery #2 from the dated backup
(`logs/m1-year-save-proof6.jsonl`, interval 0.25 d, start 114862)

| tick_no | kind | tick | verdict | backup | took |
|---|---|---|---|---|---|
| 4 | periodic | 115305 | ok | `…-00125-04-13` | 5.0 s |
| 5 | periodic | 115959 | skipped_already_saved | `…-00125-04-13` | **5.0 s** |

5 snapshots, 5 model failures (all Free Pi 429), 0 actions,
ended "model failed 5 ticks in a row" (rc 2, no exit
quicksave — correct). The tick-5 skip is the same verdict as
run 5's tick-6 skip, on the same restore point, in **5.0 s
instead of 180.1 s** — the live A/B for the fix. The tick-4
save also proves the fixed call path on a real `ok` (5.0 s).

**Crash, kill 2:** live tick **115959**, date 125-04-13.
DF SIGKILLed by pid (3065140, cwd-checked); other DFs
(3076282, 3096899) left alone. Reload with the explicit
dated backup:
`recover_scratch.py region2-00125-04-01-00125-04-13` —
`RECOVER-OK folder=region2-00125-04-01-00125-04-13
date=125-04-13 tick=115305 paused=True citizens=7 drink=42`.
**Loss 654 ticks** (115959 − 115305, ~0.55 game-days).
See §"Loss bound, refined" for why this exceeds the
300-tick proof interval.

The daemon reconnected on its own again after kill 2
(transient 503, then the snapshot returns tick 115305,
paused True). No daemon restart either time.

## Fix found live: journal-aware early exit

`wait_for_save_signal` now also watches `journal.db`: a
terminal row (`quicksave_skipped`, `quicksave_blocked`, or a
`QUICKSAVE` `daemon_error`) since the request ends the wait
at once; `verify_quicksave` classifies from that row. A
`daemon_error` about anything else is not terminal. New
tests: skip row ends the wait in <5 s (was 180 s),
QUICKSAVE error row ends it, unrelated error row does not,
stale (pre-request) terminal row does not. The driver call
site passes `journal_db` + `since_wall`. Live A/B above:
180.1 s → 5.0 s for the identical skip verdict.

## Findings the year run inherits

- **Save cost in game time:** each quicksave's unpause
  window advances the fort ~600 ticks (~0.5 day at
  ~100–120 ticks/s on this fort): run 3 tick 4, snapshot
  102656 → advance-read 103257 (+601); run 3 exit save,
  106137 → run 4 start 106739 (+602). At the 7-day
  production interval that is ~7% of the interval; at the
  0.25-day proof interval it dominates it.
- **Loss bound, refined:** the interval bounds save
  *attempts*, not loss. Loss = kill tick − last *successful*
  save's tick. Kill 1: 150 ticks (inside the 300-tick
  interval). Kill 2: 654 ticks — the tick-5 save skipped
  (same-date guard: the `-04-13` backup already existed),
  so the restore point stayed at tick 4's save. The skip
  guard is load-bearing: two saves on one in-game date
  would collide on the backup name, and overwriting the
  day's restore point is exactly what the VG-44 tripwire
  forbids. At the 7-day production interval successive
  saves are always on different in-game dates, so the skip
  cannot fire and loss ≤ 7 days + the ~600-tick save-window
  advance. Sub-day intervals (proof only) can skip and
  leave the restore point up to ~1 day stale.
- **Overshoot:** one action wait can advance the clock
  thousands of ticks, jumping over a due point and even
  the run end (run 4: +5538). The periodic check fires at
  the next loop top; only a due save at the run's end is
  lost, and the exit save covers it.
- **Daemon survives a DF kill:** reconnects on its own
  after a relaunch (transient 503 for ~1 min, then
  healthy). No daemon restart was needed in either crash.
- **Driver survives a DF kill+reload:** run 5 kept
  deciding after the reload because the restored state
  matched its snapshot.
- **Status field:** never used as a verdict anywhere in
  the proof; every verdict above is disk + journal.

## Verification (uniform bar)

- **Offline suite**, exact `AGENTS.md` invocation, worktree,
  `/home/mikey/urist/.venv/bin/python`:
  **7217 passed, 2 skipped, 13 deselected, 1574 subtests
  passed in 243.83 s (0:04:03)** — output at
  `proof/year-run-save-strategy/offline-suite.out`. (7162
  on the pre-rebase tree, 7158 before the journal-early-exit
  fix; the rebase onto `47f33b5` added the resume-story
  track's tests, all green.)
- **Targeted:** `tests/test_quicksave_verify.py`,
  `tests/test_m1_driver_quicksave.py`, `tests/test_daemon.py`:
  443 passed, 67 subtests passed.
- **Ruff:** clean on `src/dfagent_harness/quicksave_verify.py`,
  `src/dfagent_harness/daemon.py`, `scripts/m1_driver.py`,
  `tests/test_quicksave_verify.py`,
  `tests/test_m1_driver_quicksave.py`, `tests/test_daemon.py`,
  `proof/year-run-save-strategy/bringup.py`,
  `proof/year-run-save-strategy/recover_scratch.py`.
  (Two pre-existing unused imports in `recover_scratch.py`
  were removed to get it clean.)
- **Pre-push self-review:** `SELF-REVIEW.md` at the worktree
  root.

## Files changed

- `src/dfagent_harness/quicksave_verify.py` (new) — disk +
  journal verification, verdicts, journal-aware wait.
- `src/dfagent_harness/daemon.py` — `status()` gains
  `"save_dir"`.
- `scripts/m1_driver.py` — `--quicksave-every-days`
  (default 7.0), `_quicksave_and_verify`, loop-top due check,
  exit quicksave through the same verified path.
- `tests/test_quicksave_verify.py` (new, 34 tests incl. the 4
  wait tests), `tests/test_m1_driver_quicksave.py` (new),
  `tests/test_daemon.py` — `test_status_carries_save_dir`.
- `proof/year-run-save-strategy/bringup.py` — scratch stack
  bringup (`:111` / 5011 / 8797).
- `proof/year-run-save-strategy/recover_scratch.py` — kill +
  reload proof script; explicit dated-folder arg added after
  the `resolve_save` finding.
- `proof/year-run-save-strategy/PROOF.md` (this file),
  `offline-suite.out`, `driver3.out`–`driver6.out`.
- `STATE.md` (worktree root), `SELF-REVIEW.md` (worktree root).

## Final scratch-stack state (2026-12-06 ~12:47 PT)

DF up (reloaded from `-04-13`, tick 115305, date 125-04-13,
paused True, 7 citizens, drink 42), daemon 8797 up and
answering, no driver running. Run 6 ended itself on 5 model
failures. The stack is left up with the state dir intact
(`journal.db` is the proof) — stop it with
`proof/year-run-save-strategy/bringup.py --stop` if the
coordinator wants it down. Live S2, the year-tier-scoping
stack (`:105` / 5005 / 8790), and the `hal-diary-writer`
stack (`:110` / 5010 / 8796) were not touched.
