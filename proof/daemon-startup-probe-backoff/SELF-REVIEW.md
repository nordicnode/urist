# Self-review — daemon-startup-probe-backoff

Pre-push gate checklist (AGENTS.md), author-as-critic pass over
the full diff. No push/merge per track instructions.

- Untrusted input: `startup_status` consumers (handler gate,
  health route) type-check the dict and every field; raising/
  garbage fails closed, tested with a malformed table. Health
  `startup_error` is the daemon's own exception string, same
  trust level as existing journal/health error fields.
  Item-values probe reply: non-dict now a named failure
  instead of AttributeError-as-status (same journal shape).
- Error paths: startup failure frees only this attempt's
  server (a bind failure cannot close a pre-existing server
  reference — caught in review, fixed with `bound_server`
  tracking); abort vs failure distinguished; re-start while
  starting/ready raises; `serve_forever` after aborted
  startup clean-stops instead of raising "not started".
- Races checked: health reads phase/client/poller without the
  RPC lock (try-lock path unchanged); gate reads phase only.
  `stop()` from another thread during init waits for the
  abort checkpoint; stop from the startup thread does not
  self-wait. Stop-quicksave skipped pre-ready (review catch:
  abort after poller start would have quicksaved). Checkpoint
  added after `_warm_areas` (review catch).
- Stale-as-fresh: all matched non-health routes gated while
  starting, including POST controls; failed item-values
  re-probe does not rebuild from cached goods. Unknown paths
  still 404 (gate only on matched routes); auth precedes gate.
- Known limits, stated not hidden: a single long init call
  (the backfill itself) is not interruptible — stop lands at
  the next checkpoint; health `df_reachable` during seeding
  may read busy (lock held) which is honest. Sell-list *build*
  failure still journals per tick (not the probe; out of
  VG-5 scope, noted for a future track).
- Docs: DAEMON.md lifecycle updated; no stale "binds after
  init" text found. New public behaviour (health fields,
  503 code) has offline tests hitting real HTTP.
- Duplication: startup-status sanitising exists in gate and
  health with different defaults (gate needs only `starting`;
  health needs all fields) — deliberate, both fail closed.

Verdict: no open findings. Live proof owed per PROOF.md.
