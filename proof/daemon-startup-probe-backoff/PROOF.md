# Daemon startup early bind + item-values probe backoff (VG-1, VG-5)

Track `track/daemon-startup-probe-backoff`, base main `abc0f6f`.
VM only. **No DF/daemon/scratch stack was started** (per track
instructions), so there is no live proof here and VG-1/VG-5 are
not closed on the uniform bar — the live bar owed is at the end.
Nothing to tear down.

## VG-1: HTTP binds before startup collect/backfill

Before: `Daemon.start()` connected, repaired, seeded (rewind,
season, arrivals, death backfill, ghosts, accounting), built
poller+planner, and only then `create_server` bound HTTP;
`serve_forever` accepted after that plus `_warm_areas`. Live
Dec 11: health empty for ~80-150 s, stops timed out blind.

Now (`daemon.py` `start()` / `_start_after_http_bind()`):

- Display validation still fails loud before any bind.
- Bus created, HTTP bound and served on its own `dfh-http`
  thread **before any DF contact**. `ctx.client` / `ctx.poller`
  are filled in as init creates them.
- Phase tracked: `binding_http -> connecting -> seeding ->
  starting_planner -> ready` (or `failed` / `stopping`), with
  error + elapsed. `/v1/health` carries `ready`, `starting`,
  `startup_phase`, `startup_error`, `startup_elapsed_s`
  alongside the existing identity/tick-watch fields; `ok`
  stays liveness, never ready-as-fresh.
- **No route serves stale-as-fresh:** the handler gates every
  matched non-health route while starting with
  `503 DAEMON_STARTING` + the startup dict (auth still first).
  No daemon / fake without `startup_status` / never-started
  daemon behind a manually created server is not gated (that
  wiring is the caller's explicit choice; production start
  sets the phase before bind). A raising/garbage
  `startup_status` fails closed (gated, health starting/unknown).
- Planner (and poller) start only after init, as before;
  `ready` is set only after planner + tick-watch threads start.
- Stop during startup: checkpoints at phase boundaries abort
  init before poller/planner start (a single long call such as
  the backfill itself still runs to its end — the abort lands
  at the next checkpoint); HTTP is closed, `serve_forever`
  returns into `stop()`, and no stop-time quicksave burns the
  stop budget for a fort this daemon never ticked. A `stop()`
  from another thread waits for init to abort instead of
  tearing down journal/store under it.
- Startup failure: phase `failed` with the error, this
  attempt's server shut down and the port freed (no zombie
  squatter), exception re-raised. Re-start while starting or
  ready raises.
- `dfh start`'s health wait now requires `ready` not False
  (pre-VG-1 health without the field counts as ready), so
  "healthy" still means ready to serve; `dfh status` shows the
  starting fields from health as-is. `Daemon.status()` carries
  `startup` too. `docs/DAEMON.md` lifecycle updated.

## VG-5: failing item-values probe backoff

Before: `_derive_sell_list` probed when `goods is None or
elapsed >= ITEM_VALUES_REPROBE_S` and stamped
`_item_values_at` only on success — a failing probe (goods
stays None) retried and journaled `trading_error` every tick.

Now: due is keyed on the last **attempt** stamp alone; the
stamp is taken before probing, so success or failure the next
attempt is one `ITEM_VALUES_REPROBE_S` (600 s) out and exactly
one `trading_error` is journaled per interval. While backing
off the sell list stays `None` with status
`sell list probe failed: <err> (retry in Ns)`, journaling
nothing — goods cached before a failed re-probe are **not**
rebuilt into a sell list presented as fresh. No client = no
attempt, no stamp, probe runs as soon as a client exists.
Malformed probe replies (non-dict) fail as a named status.

## Tests (offline, injected failure + bind ordering)

New `tests/test_daemon_startup_probe_backoff.py` (10 tests,
5 subtests):

- Bind ordering: fake `DFHackClient.connect` blocks; while
  blocked, real HTTP health answers 200 starting/connecting/
  not-ready, `/v1/status|snapshot|journal|state` and a POST
  control route all 503 `DAEMON_STARTING`, planner/thread are
  None; stop-set + release aborts init, planner never starts,
  server closed, `serve_forever` clean-stops.
- Startup failure (connect raises): phase failed + error,
  port re-bindable afterwards.
- Gate lifts at ready (stub daemon), health ready fields;
  malformed `startup_status` table (raise/None/str/int/list)
  fails closed; no-daemon health is ready.
- `dfh._wait_healthy`: waits through `ready: false`, times
  out still-starting, pre-VG-1 shape counts ready.
- VG-5: failing probe x5 ticks = 1 probe + 1 `trading_error`,
  retry after interval = 1 more of each; injected exception
  backs off then recovers and clears the error; failed
  re-probe does not serve stale cached goods; no-client does
  not stamp.

Results (main checkout `.venv` python; worktree has no venv):

- New file: **10 passed, 5 subtests** (8.7 s).
- Focused existing: `test_daemon.py::DeriveSellListTests +
  ServerAuthTests + ConfigTests`, `test_server.py`,
  `test_dfh.py`: **177 passed, 95 subtests**.
- Gate-regression neighbours (real Daemon passed to
  `create_server`): `test_hal_diary.py`,
  `test_events_journal_parked_poller.py`,
  `test_poisoned_empty_areas_cache.py`: **81 passed,
  30 subtests**.
- Ruff on all touched files: clean.
- Full offline suite not run (track scope: focused + ruff).

## Live proof still owed (coordinator, on scratch)

1. Measured bind time with a large journal: health answers
   `starting`/`seeding` within seconds of spawn while backfill
   runs; non-health route 503s; then `ready: true` and normal
   snapshot. `dfh start` reports healthy only at ready.
2. SIGTERM during seeding: daemon exits without planner tick
   or stop-quicksave, inside the stop budget.
3. Injected item-values probe failure live: journal shows one
   `trading_error` per 600 s interval, sell status names the
   retry, tick latency no longer pays the probe every tick.
