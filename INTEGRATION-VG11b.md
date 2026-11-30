# INTEGRATION.md — VG-11b: post-restore drink guard reads drink from a live source

Track: `vg11b-drink-guard` (base `c167785`, merge of VG-10b).
Worktree: `~/workspace/df-agent-harness-worktrees/vg11b-drink-guard`.
Status: **implemented + offline tests green; NOT proven live.**
VG-11 stays OPEN in the gap register until the live-proof bar
below runs — this track fixes the guard, it does not prove the
recovery end to end.

## 1. The finding (live-observed, not a guess)

The post-restore drink guard in `scripts/fort_watch.py`
(`verify_post_restore_guards`, the `"post_restore_guard"`
stage) read drink from `GET /v1/status`. That endpoint
reports drink **0 live while the fort actually has 26** —
observed on the 04-22 restore (2026-11-29 23:32:58 UTC:
citizens=1, drink 26, food 19). The guard's `drink_low`
failure is **terminal** (`handle_crash` marks the crash
handled, no retry, fort left paused for a human), so the
guard could false-fail on a perfectly good restore and kill
the recovery.

The mechanism, verified by code reading (not a guess):

- `/v1/status` → `ctx.get_state()` → the poller's
  `last_state` whenever the poller has one
  (`src/dfagent_harness/server/context.py`).
- The poller collects fast sections `("status", "units",
  "jobs", "reports")` every fast tick while paused, and adds
  `"stocks"` only on its 60 s slow cadence — and every fast
  poll **overwrites** `_last_state` with a stock-less state
  (`src/dfagent_harness/events.py`, `EventPoller`,
  `FAST_SECTIONS`, `slow_interval=60.0`,
  `_poll_once_locked`).
- `state_summary` then reports `"drink":
  stocks.get("drink_units") or 0` — 0 whenever the stocks
  section is absent (`src/dfagent_harness/planner.py`,
  `_summary`).
- So `/v1/status` reports drink 0 for ~50 s out of every
  60 s while paused, and at guard time — right after a
  df-main restart + daemon restart, before the daemon loop
  has ticked — the poller's most recent state is very likely
  a stock-less fast collect. The guard polled a number that
  was 0 by construction most of the time, and treated it as
  a fact about the loaded save.

## 2. The fix

`verify_post_restore_guards` now reads both of its inputs
from live sources, in `scripts/fort_watch.py` only:

- `paused` from `GET /v1/pause` — a fresh RPC read of the
  pause flag (`get_paused`), documented in the route itself
  as "Fresh RPC read of the pause flag (not the poller's
  cached state, which only updates while paused). Used by
  run-script pre-flight checks."
  (`src/dfagent_harness/server/routes_health.py`, `pause`).
- `drink` from `GET /v1/stocks` — a fresh paused RPC
  collect of exactly the stocks section on every call
  (`ctx.collect_section("stocks")` → `paused_read` →
  `observe.collect(sections=("stocks",))`), returning the
  raw stocks dict as JSON with the `drink_units` int — the
  same field `reload_fort.py`'s GUARD 2 reads
  (`src/dfagent_harness/server/routes_units.py`, `section`;
  `src/dfagent_harness/server/context.py`,
  `collect_section`).

Both are live **by construction** at guard time: they need
only the daemon up and DF reachable (gate 1 already proved
that) and work before the daemon loop has ticked. They are
independent of the poller and its cadence entirely. The
pause read runs first (cheap single RFR read, timeout 10);
the stocks read runs only once pause is established True
(timeout 30, as the old status read had). A readable
`paused: false` or `drink < DRINK_FLOOR` is still terminal
(`"not_paused"`, `"drink_low"`); an unreadable read
(exception, non-200, non-dict body, malformed value) is
still transient, retried until the deadline. The pass
threshold is unchanged: `DRINK_FLOOR = 10`.

Two deliberate deviations from the brief, with the
evidence for each:

### (a) The live source is `/v1/stocks`, not `/v1/snapshot`

The brief offered `/v1/snapshot` or reload_fort's probe.
`/v1/snapshot` **is** live (a full paused collect on every
call), but it is the wrong source for a machine guard:

- It returns assembled **prose**, not JSON numbers. Drink
  lives only as `"Stocks: drink 26, food ..."` in the stocks
  section text — a terminal guard would have to regex-parse
  prose to decide.
- The Store diffing can collapse that section to
  `"stocks: unchanged (drink 26, ...)"` — a second prose
  shape — and the token-cap `fit()` can cut sections. The
  restored save's stocks are very likely identical to the
  Store's last recorded stocks (same save), so the diffed
  shape is the *likely* one at guard time, not an edge case.
- It carries **no machine-readable `paused`** at all
  (paused is prose in the header section text), so the
  snapshot alone cannot supply the guard's other input.
- It is heavy: full collect + assembly + on-demand
  area/placement scans on a cold cache, and it writes Store
  section baselines as a side effect on every call.
  `/v1/stocks` is a ~0.9 s single-section collect with no
  side effects and a machine-readable int.

### (b) `paused` moved to `/v1/pause` too, not just drink

The same staleness class affects the pause flag in
`/v1/status`: the poller only collects while paused, so a
`last_state` collected while paused keeps saying
`paused: True` after the game is unpaused. Leaving half the
guard on the known-bad source would have kept a
stale-true hole in it. The guard's criteria are unchanged
(paused must still be True); only where the value comes
from changed. The same argument covers `/v1/pause` being
the documented live pause read.

### (c) Why not reload_fort's own probe (`fr.wait_fort`)

It is live too (a full collect via `paused_read`), but it
opens a **second DFHack RPC client from the watcher**
(the watcher otherwise talks to the daemon only via HTTP +
systemctl), polls focus every 10 s, and carries its own
300 s timeout that would fight this guard's deadline loop
— for a full collect when only the stocks section is
needed.

### Minor behaviour changes, recorded not hidden

- The timeout reason is renamed `"status_timeout"` →
  `"guard_timeout"`: the read is no longer a status read,
  and keeping the old name would be a stale label. Only
  one test asserted the old string; it was updated, not
  weakened.
- A malformed `paused` (not a bool) is now transient.
  The old code could terminally fail `"drink_low"` on a
  half-established read (paused `None`, drink `< 10`). The
  guard now never decides until both inputs are
  established.

## 3. What was deliberately NOT done

- **No change to gate 2** (`fort_loaded`, citizens > 0 from
  `/v1/status`). Out of scope: that gate retries
  transiently until the 600 s deadline, so a stale citizens
  count can only delay the recovery, never false-fail it
  terminally. (Its LP-21 failure mode is a sequencing
  matter, not a guard change — see §6.)
- **No change to `DRINK_FLOOR` (10) or any other guard.**
  Health, fort-loaded, resume, reload_fort GUARD 2, the
  N=3 resurrection guard, and the Branch A retry are all
  untouched.
- **No daemon / planner / scoring / supervisor change.**
  No unit file, no Lua, no `run_df.py`, no `fort_reload.py`.
- **No change to the `game_over` path.** It does not use
  the post-restore guards (crash path only, as in VG-10).
- **No retry after a terminal `drink_low`.** Deliberate
  and unchanged: the same backup would fail the same
  guard, so the fort stays paused for a human.

## 4. What changed, per file

- **`scripts/fort_watch.py`** (only production file changed)
  — `verify_post_restore_guards`: reads `paused` from `GET
  /v1/pause` and `drink_units` from `GET /v1/stocks`;
  terminal `"not_paused"` / `"drink_low"` and transient
  retry semantics preserved; timeout reason renamed to
  `"guard_timeout"`; malformed `paused` is transient;
  docstring rewritten with the mechanism and the rejected
  alternatives. `recover_after_restart` docstring updated
  (the extra gate is now the live reads, not
  `/v1/status`). Module docstring gained a VG-11b
  paragraph, following the VG-10b precedent.
- **`tests/test_fort_watch.py`** — `_healthy_http` fake
  now also answers `/v1/pause` (`{"paused": ...}`) and
  `/v1/stocks` (`{"drink_units": ..., "food_units": 41}`),
  mirroring the real daemon's contract on the new
  endpoints; the `/v1/status` drink/paused stay for gate 2
  and other callers. `test_unreadable_status_times_out`
  renamed `test_unreadable_guard_reads_time_out` with the
  new reason string, same strength. New
  `TestDrinkGuardLiveSourceVG11b` (7 tests): (a) the guard
  **PASSES** on the exact live-observed mismatch
  (`/v1/status` drink 0, live stocks 26) and the test
  asserts the guard never called `/v1/status` at all;
  (b) the guard still **FAILS** `"drink_low"` when the live
  stocks genuinely report drink < 10, even when
  `/v1/status` says 25 (stale-high must not mask a real
  low); (c) paused comes from the live `/v1/pause` read
  both ways (stale-true status + live False fails
  `"not_paused"`; stale-false status + live True passes);
  (d) a malformed-input table per the AGENTS.md rule —
  five malformed pause bodies and seven malformed stocks
  bodies (non-dict, missing field, string, bool, null,
  float, HTTP 404/503) plus a raising HTTP call, all
  transient to `"guard_timeout"`; (e) a transient 503
  stocks read is retried and the guard passes once the
  live read lands; (f) end to end through `poll_once`: the
  crash path restores the save and the recovery
  **completes** (`resurrections: 1`,
  `JOURNAL_RESURRECTED`, no `JOURNAL_FAILED`) with
  `/v1/status` reporting drink 0. No existing assertion
  was weakened: the pre-existing guard and crash-path
  tests pass unchanged in assertion, through the updated
  fake.
- **`INTEGRATION-VG11b.md`** (this file).

Not touched, deliberately: `scripts/supervisor/run_df.py`,
`scripts/reload_fort.py`, `src/dfagent_harness/*` (daemon,
planner, scoring, `fort_reload.py`), `systemd/*`, any Lua
helper, any live test, dfkit.

## 5. Gate

Offline invocation from the worktree (exact, per
AGENTS.md):

```
.venv/bin/python -m pytest tests/ -q --ignore-glob='tests/*_live.py' -k "not TestBriefingsLive and not TestCatalogLive and not TestDiagnoseLive and not TestSitesLive and not TestTasksLive and not TestWikiLive"
```

Result: **2619 passed, 2 skipped, 13 deselected, 322
subtests passed** in 160.61 s. `tests/test_fort_watch.py`
alone: **67 passed, 42 subtests passed**.

```
.venv/bin/ruff check scripts/fort_watch.py tests/test_fort_watch.py
```

Result: **All checks passed!** (`ruff format --check`
is not a gate in this repo: untouched files fail it too —
pre-existing style, not this track's code. `git diff
--check` is clean.)

Commit: on branch `vg11b-drink-guard`, base `c167785` (hash
in the coordinator's merge record; do NOT push — the
coordinator merges and deploys).

## 6. Live-proof bar (UNVERIFIED — coordinator's call)

Against a **real** DF-death fall (do NOT manufacture one —
there is no spare fort to kill; wait for a genuine fall).
All of the following must hold, in order (extends VG-10
§6 and VG-10b §6, which still apply for the restore and
daemon-restart halves):

1. DF dies with the daemon; no `game_over` is written; the
   base folder is `world.dat`-only.
2. The watcher logs the crash, restores the base from the
   newest dated backup, and restarts `urist-df-main` and
   then `urist-daemon.service` with no human running
   systemctl.
3. Gate 1 (daemon healthy, DF reachable) passes, and gate
   2 (fort loaded, citizens > 0) passes — see the
   sequencing note below; gate 2 is the first blocker.
4. **At the guard moment, `/v1/status` still reports
   drink 0 while `/v1/stocks` reports the live drink**
   (26 on the 04-22 save): the watcher logs
   `post-restore guards OK: paused, drink 26 >= 10`, the
   recovery completes (`RESURRECTED-OK-CRASH`), the loop
   resumes, and the fort plays on with no human action —
   instead of false-failing at the guard and stranding the
   fort paused. The proof needs the contrast at that
   moment (status 0 vs live ≥ 10), not just a passing
   guard: capture `/v1/status` and `/v1/stocks` (or the
   watcher's guard log line) at recovery time.
5. The state + continuity files survive the restart
   (count still 1 after the daemon comes back).

### Sequencing: deploy this BEFORE (or with) the LP-21 fix

(Coordinator's note, verified in code and in the gap
register, VG-11 row "ORDERING TRAP".) Gate 2
(`fort_loaded`, population > 0 from `/v1/status`) will
fail on an insane-Logem restore until the LP-21 collect
fix lands — `dfhack.units.isCitizen(u)` excludes insane
dwarves unless passed `true`, so the collect lists 0
citizens while the fort is alive — so **this guard is the
SECOND blocker, reached only after LP-21**. And a
`drink_low` failure is **TERMINAL** in `handle_crash`
(marked handled, no retry, fort left paused for a human).
So if LP-21 lands and the watcher retries before this fix
is deployed, the recovery will pass gate 2 and then strand
paused at the guard with no automatic retry — it will need
a manual resume. **Deploy order: VG-11b first, then LP-21
(or together).** Do not deploy LP-21 alone while the
watcher can retry into an undeployed guard.

Until (1)–(5) run, VG-11 stays OPEN and this doc stays
marked UNVERIFIED. A unit test alone is not verification
(repo rule).

## 7. Follow-ups / known limitations

- **Gate 2 still reads `/v1/status`.** Deliberate, §3:
  it retries transiently, so staleness there can only
  delay. If it ever needed a terminal decision it would
  need the same treatment — it does not.
- **The stocks read briefly pauses a running game.**
  `paused_read` pauses, reads, and restores the entry
  pause state. Through this guard it cannot happen: the
  pause read runs first, and a readable `paused: false`
  fails terminally before the stocks read is ever issued.
  At guard time the game is paused anyway (the reload
  loads paused).
- **The guard still has no retry after a terminal
  `drink_low`.** Unchanged by design: the same backup
  would fail the same guard. The sequencing note in §6 is
  the consequence — deploy before LP-21 so the first
  post-LP-21 retry meets the fixed guard, not the stale
  one.
- **A deliberately stopped daemon alone, while a pending
  crash exists, would still be restarted** (VG-10b §7,
  unchanged by this track).
