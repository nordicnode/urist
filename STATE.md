# STATE.md — hal-diary-writer

Branch `track/hal-diary-writer`, worktree
`/home/mikey/urist-worktrees/hal-diary-writer`, base
`origin/main` @ `2bedeaa` (bridge merged). Scratch only; the
live daemon (8766) and live fort S2 are never touched by this
track. No live deploy, no live config flip, no cron creation —
the coordinator gates, merges, deploys, and creates the diary
cron at cutover.

## What this is

The HAL-decider trial (Mikey 2026-12-06 ~08:34 PT, temporary
"just for a while") must actually stop FreeInference / Free Pi
use. The diary writer is a second FreeInference consumer
(`daemon.py` `_write_diary_entry` calls
`FreeInferenceClient("deepseek-v4-flash")`), so diary writes
are PAUSED since the 2026-12-06 ~10:50 PT cutover (config
`decider: "external"`, `diary_enabled: false`). This track
builds the HAL diary writer: a Muse-agent worker writes one
diary entry per in-game day with the same validator bar the
DeepSeek writer met, zero provider calls anywhere in the new
path. Purely additive: the provider path stays in the tree,
tested, and working; the trial ends by flipping config back
(`diary_writer` to `"llm"`, `diary_enabled` to `true`).

## Design — the brief's 4 questions, answered BEFORE building

### 1. Who triggers the write: a separate diary cron, 15 min to start

NOT the decider cron, NOT the daemon.

- The decider worker visits every 5 min and decides ticks;
  a diary day turns only every ~8–24 min of wall clock (a
  day is 1200 game ticks, ~8 loop ticks, 1–3 min per tick),
  so most decider visits would have no new day — and
  coupling the two jobs means a diary failure (or a slow
  diary visit) could block a decider visit, and vice versa.
  Separate cron, separate failure domain.
- The daemon cannot trigger it: the daemon's day-boundary
  trigger IS the provider path (it calls the model in a
  thread). The HAL path is worker-owned by design — the
  daemon has no way to call HAL, and it must never wait on
  him. The daemon's job in the HAL path is to serve the feed
  and validate/store the entry, nothing more.
- Cadence 15 min: catches each ended day within about one
  visit; a visit writes at most ONE day (oldest pending
  first), so visits stay cheap and ordered. Tighten later
  only if the backlog grows.

### 2. How the entry gets validated: daemon-side, in the POST route, same validator

`POST /v1/diary/entry` rebuilds the day's feed with
`build_diary_feed` (the same inputs as the daemon trigger)
and validates the posted body with `_validate_ai_entry` —
the exact function `write_ai_entry` uses — before storing
it with `write_ai_body` plus the ledger line. There is no
worker-side validator and no second validator to drift:
one validator, one feed builder, shared by both paths.

- The worker's CLI only shape-checks (the date parses, the
  body is text); the daemon is authoritative. An entry that
  fails validation never lands: the route writes a GAP
  marker itself (`write_failure_marker`, which never
  overwrites a real entry) and returns 422 with the
  validator error, so the day is never left hanging.
- A feed too thin to write from (`feed_is_writable`
  false) also GAPs via the same route (422
  `DIARY_FEED_THIN`, marker names what is missing), never a
  fabricated entry, never a silent skip.

### 3. Which days: backfill, decided explicitly, bounded, oldest first

Pending = every ENDED day after the last REAL diary entry
(a GAP marker does not count as written — a later real
entry replaces it, by design) AND within the Store's
sampled range (first sampled day through the current day).
The worker writes the oldest pending day first, one per
visit.

- YES, backfill the pause backlog: the days since the
  cutover (the live diary's latest entries are GAP markers
  for 338-01-07..11, timed-out DeepSeek writes, plus any
  day the paused daemon never attempted) get real entries,
  because the feed data is still in the append-only
  Store/Journal — the days can be written honestly from the
  same feed the model would have used. This is a decided
  backfill, not a silent one.
- Bounded: days before the first sampled day are NOT
  pending (no feed data exists for them; `rebuild_diary.py`
  is the tool for those), and days before the last real
  entry are history (already written, or GAPped by an
  earlier deliberate attempt and left alone). The pending
  list is therefore short: at most the days since the last
  real entry that the Store sampled.
- A pending day whose feed is too thin GAPs (see Q2) and
  stays pending-after-GAP in the sense that a later real
  entry may still replace the marker — the next visit
  re-feeds it, so a transient thin feed is retried, not
  buried.

### 4. Where the writer reads the day feed: `build_diary_feed` on the daemon, served as `diary_prompt` messages

`GET /v1/diary/feed?date=` builds the feed on the daemon
from Store + Journal + day events — exactly the feed the
DeepSeek writer used (ledger, per-dwarf diffs with
relations/mood/needs, open threads, recent entries for
continuity, workshop map) — and returns
`diary_prompt(feed)`, the same (system, user) messages
`write_ai_entry` builds. The worker reads prompt text
only, never raw Store rows. `GET /v1/diary/pending`
lists the pending days (see Q3) so the worker knows what
is owed without reading `diary.md` itself.

- One deliberate deviation from the daemon trigger: NO
  fresh-stocks merge. The trigger merges this tick's fresh
  stocks for the most recent ended day only — which would
  make the feed at POST time differ from the feed at FETCH
  time, so a correct entry could fail validation on stock
  drift. The HAL feed for an ended day is built
  deterministically from Store/Journal alone, so the feed
  the worker wrote from and the feed the validator checks
  are identical. Backfill days use trend rows exactly as
  `rebuild_diary.py` does; the validator still guards every
  number.

## Shape

- Config: new `diary_writer: "llm" | "external"`
  (default `"llm"`). The daemon's `_record_snapshot`
  diary block fires only when `diary_writer == "llm"` (in
  addition to `diary_enabled`); in `external` mode the
  daemon never auto-writes and never auto-GAPs — the worker
  owns both. The new routes return 409
  `DIARY_WRITER_NOT_EXTERNAL` unless `diary_writer ==
  "external"`, so the HAL worker can never race the
  DeepSeek writer. Rollback: flip `diary_writer` back to
  `"llm"` and `diary_enabled` to `true`, restart — the
  provider path is untouched.
- New routes (`server/routes_diary.py`, Bearer, same auth
  as the other control endpoints):
  - `GET /v1/diary/pending` — current fort date, last real
    entry, pending days (oldest first) with a flag for days
    currently holding a GAP marker.
  - `GET /v1/diary/feed?date=` (date optional → oldest
    pending) — the day's prompt messages, writability, and
    the gap detail when unwritable. 409 for a real entry
    already present, a day not yet ended, or a date before
    the sampled range.
  - `POST /v1/diary/entry` `{date, body}` — rebuild feed,
    writability check, `_validate_ai_entry`, store with
    ledger, journal a `diary_entry` event. 422 + GAP marker
    on thin feed or validation failure; 409 when a real
    entry already exists (a GAP marker may be replaced, a
    real entry never is).
  - `POST /v1/diary/gap` `{date, reason}` — the worker's
    explicit GAP for a day it cannot write honestly (e.g.
    feed unwritable). Same 409 guards as the entry route.
- `scripts/hal_diary.py` (new, stdlib only, mirrors
  `scripts/hal_decider.py`) — worker CLI: `pending`,
  `feed [--date]`, `post --file entry.json`, `gap --date
  --reason`. Imports neither provider module; token from
  `DFH_AGENT_TOKEN` or `<state-dir>/token`, never printed.
- `docs/HAL_DIARY_WORKER.md` (new) — runner brief: 15-min
  cadence to start, per-visit steps, must-nevers, rollback.
- `diary.py` additions (all shared helpers, no provider
  knowledge): `parse_diary_date`, `has_real_entry` /
  `is_gap_body`, `pending_diary_days`,
  `validate_hal_entry_body`, `validate_hal_gap_body`,
  `store_validated_entry` (validates with `_validate_ai_entry`
  and stores with ledger in one call).

## Status (2026-12-06 ~12:00 PT) — DONE, awaiting coordinator merge

- Code written in the worktree; new tests pass (36 passed,
  30 subtests); ruff clean on all changed files.
- Full offline suite, exact AGENTS.md invocation:
  **7142 passed, 2 skipped, 13 deselected, 1562 subtests
  passed in 258.38 s**.
- Scratch live verification DONE — proof in
  `proof/hal-diary-writer/PROOF.md`. Own scratch DF tree
  (:110 / RPC 5010 / HTTP 8796), pristine 337-04-08 fort:
  3 real entries (04-08, 04-09, 04-11), 2 deliberate
  broken-entry 422s with GAPs, 1 explicit gap replaced by a
  real entry, 1 live thin-feed 422 (04-12) with GAP; zero
  provider traffic (HOME scrubbed, 0 provider markers in
  the daemon log); diary.html regenerated. Scratch rig
  stopped after push (see PROOF.md).
- Pre-push self-review gate passed and logged in
  `SELF-REVIEW.md` (one stale doc fixed, one proof-tool bug
  fixed live, one minor duplication noted and left).
- NOT merged, NOT deployed. No live config flip, no cron
  created. Coordinator gates, merges, deploys, and creates
  the diary cron at cutover.
