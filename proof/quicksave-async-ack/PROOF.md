# quicksave-async-ack — PROOF

Date: 2026-12-05 (scratch run 17:45–17:46 UTC; local 01:45–01:46 2026-12-06).
Branch: `track/quicksave-async-ack` (base `7e1b35f`, rebased onto main before merge).

## The defect

`POST /v1/control/quicksave` used to run the save **inside the request**:

```python
with ctx.rpc_lock:
    ctx.daemon._quicksave_if_due(force=True)
_json(handler, 200, {...})
```

The save holds `rpc_lock` for its whole poll (tens of seconds to minutes on a
mature fort), so the 200 could only be written after the save finished. A
client with a sane 10 s timeout got HTTP 000 and no answer either way — the
same timeout shape as the snapshot endpoint, on a different route.

## The change

- `Daemon.request_quicksave()` starts a `dfh-quicksave` worker and returns
  at once. The worker calls `_quicksave_if_due(force=True)` under `self.lock`
  — confirmed to be the server's `rpc_lock` (`create_server(lock=self.lock)`,
  `daemon.py:8014`) — so the save still blocks every concurrent RPC reader.
  A second request while the worker is alive is deduped
  (`already_running: true`) instead of queueing a second save.
- `Daemon.quicksave_status()` (idle/running/done/error, started/finished,
  error text) is exposed in `daemon.status()`, i.e. `GET
  /v1/control/daemon -> quicksave`, which does not take `rpc_lock`.
- The route returns `{ok, action, accepted, state, already_running,
  took_ms}` immediately; a refused start is a 503.
- `Daemon.stop()` joins an in-flight endpoint save (bounded 150 s) before
  the stop-time quicksave, and skips the stop-time save if one is still
  running (never two saves queued behind one lock).

## Live proof (real game, real HTTP surface)

Environment: scratch DF `gen2-region7-00332-0-00336-05-11` (the same S2-era
fort copy), 18 citizens, paused, RPC `127.0.0.1:5002`, Xvfb `:102`;
daemon started from this worktree on `127.0.0.1:8786`, state dir
`/tmp/quicksave-live-state`, `--no-auth`, loop paused. The poller was parked
at 86400 s for the run so no poller read-save could race the game pause
(a separate farm-track finding, below); the quicksave path itself is
untouched by that setting.

Raw run JSON: `/tmp/quicksave-live-proof.json`. Requests:

```
POST /v1/control/quicksave
  200 in 0.001 s
  {"ok":true,"action":"quicksave","accepted":true,"state":"running",
   "already_running":false,"took_ms":0,...}

POST /v1/control/quicksave   (immediately again)
  200 in 0.001 s
  {"ok":true,"action":"quicksave","accepted":true,"state":"running",
   "already_running":true,"took_ms":0,...}

GET /v1/health   (during the save)
  200 in 0.001 s, "busy": true, "df_reachable": true,
  DF 0.47.05 / DFHack 0.47.05-r8

GET /v1/control/daemon   (poll every 2 s)
  0 s  running, health busy true
  2–14 s running, health busy true
  16 s done, error null, health busy false
```

The save's own timestamps (from the same status): `started_at
1796521590.094607` → `finished_at 1796521604.5284448` = **14.4 s**. The ack
returned in 0.001 s, i.e. **~14.4 s before the save finished**.

On-disk confirmation: `.../data/save/gen2-region7-00332-0-00336-05-11/world.sav`,
**35,187,256 bytes, mtime 2026-12-05 17:46** — a new dated backup created by
this save (the date had no backup before the run).

Daemon consistency afterwards:

```
GET /v1/health         200, ok true, busy false, tick_stagnant false
GET /v1/control/daemon (3 s apart)
  quicksave {"state":"done","started_at":1796521590.094607,
             "finished_at":1796521604.5284448,"error":null}
  event_seq 41670 in both reads
GET /v1/jobs           200, count 4  (a normal rpc_lock read works again)
```

No `daemon_error` row after the run; the daemon kept serving `/v1/health`
with `df_reachable: true` throughout.

## Limits (do not overclaim)

- The pre-fix no-ack is established from the code path, not a live pre-fix
  capture: the old route could not write the response until
  `_quicksave_if_due` returned, by construction.
- The save took 14.4 s on this scratch fort; the point is ordering (ack
  before completion), not a particular duration.
- The poller was parked for this run (see the farm findings). That does not
  alter the route/worker code under test, but a full-rate poller run was
  not captured here.
- The scratch game needed one manual Space recovery after the load
  (post-load pause flake; the fresh-announcement age freezes while paused —
  recorded as a separate queued item). That is environment setup, not part
  of this change.

## Gate

- Offline suite: see SELF-REVIEW.md (recorded on the branch).
- Ruff: clean on the changed files (see SELF-REVIEW.md).
- Self-review: `proof/quicksave-async-ack/SELF-REVIEW.md`.
- No catalog change: the catalog tokens are untouched by this route.
