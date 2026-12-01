# INTEGRATION-throughput-E — pending-work observability: Work queue section, split attention cap (P12), job ages (P9)

Branch: `track/throughput-step-e`, from `2458b67`.
Offline-only track: no daemon, no live game, no RPC, no live tests.
No push — the coordinator gates the COMMIT alone, live-proves after
merge, and pushes.

Step 1 of the action-throughput design (Mikey-approved 2026-11-30):
**Option E (observability) + P12/P9 from the info-delivery review**
(`~/workspace/goals/dwarf-fortress-0-47-05-autonomous-play-harness/hidden_files/action-throughput-design.md`
§3 Option E, §4 step 1;
`.../hidden_files/info-delivery-review.md` P9/P12). P1 (wire
decisions/events into the snapshot) is NOT redone here — it already
landed (P3+P1 merge) and was verified present in
`daemon._record_snapshot` and `server/routes_observe.py:snapshot`
before this track started.

## What it does

The 40 pending things are now visible in ~6 lines instead of
invisible. Three changes, all rendering from data the harness
already had — nothing new is collected from the game:

1. **New snapshot section "Work queue"** — one line per domain
   (counts, oldest age, top 3 items), computed from the daemon's
   own `decide()` output for the tick: the deferred decisions.
   Format per domain:
   `needs: 6 pending, oldest 14 ticks — brew drink (P1), gather
   plants (P2), cook meal (P3)`. Ages are game ticks since the
   goal key was first seen deferred.
2. **Split attention cap (P12)** — P0/P1 items always render in
   full; the 8-item cap applies only to P2/P3. Survival items stop
   being pushed out on threat-heavy ticks. Dropped lower-priority
   items are named by a trailing `(+N lower-priority items not
   shown)` line, so the model knows the list was cut.
3. **Job ages (P9)** — the jobs section gains an age for each
   listed job (game ticks since first seen); the blocked list
   carries age first
   (`RecoverWounded (id 5670), 8843 ticks old (no path)`), and the
   by-type counts carry the oldest age per type
   (`RecoverWounded 1 (oldest 8843 ticks)`).

Token cost (measured offline, 40 deferred items across 5 domains):
**+169 accountant tokens** (~127 wire tokens) on a 772-token base
snapshot — far inside the +1–2K budget and the 30K target. The
section is bounded by construction (one line per domain, max 5
domains, top 3 each), so it cannot grow with the queue length
(assembler scaling invariant).

## The attention-cap choice (P12)

**Chosen: split the cap** (P0/P1 always in full; 8-item cap only
on P2/P3) — **not** raising 8 → 12. Reasons:

- Raising to 12 only moves the push-out point: on a threat-heavy
  tick with 13+ items the survival items still get pushed out,
  which is the failure mode L12 names, not the number 8.
- The split removes the failure mode structurally: the items the
  planner's own rules still act on (loop blocks, breaking dwarves,
  threats, low stocks — all P1) can never be pushed out by P2/P3
  arrivals and trends, whatever the tick looks like.
- Cost is negligible: the typical snapshot is ~3K tokens against
  a 30K target, and P1 items are few by construction (the VG-16
  ghost-heavy state renders 13 P1 items — 11 ghosts + breaking +
  last-citizen — where the old flat cap showed 8).

## The change

### `src/dfagent_harness/planner.py`

- `Planner.__init__`: `_deferred_first_seen: dict[str, int]`
  (goal_key → absolute game tick first seen deferred) and
  `_deferred: list[dict]` (last tick's deferred records).
- `Planner.tick()`: the deferred branch now records first-seen
  and attaches `age_ticks` (game ticks, same unit as the jobs
  section's job ages) to the deferred record; at the end of
  `tick()` the first-seen map is pruned to keys deferred this
  tick (executed / blocked / backoff / no-longer-emitted keys
  drop out, so a re-deferral restarts its age at 0) and
  `_deferred` is published. A `decide()` failure returns before
  this point, so the previous tick's queue stands for one more
  tick. The clock is the absolute game tick (LP-14); an
  unparseable clock falls back to the planner tick count, and a
  reload re-bases a first-seen tick forward instead of reporting
  a negative age.
- New `Planner.deferred_queue()`: the last tick's deferred
  decisions in `decide()` order, each with priority / domain /
  decision / reason / action / kwargs / goal_key / `age_ticks`.
  Returns copies. Empty before the first tick with a deferral.
- No change to the cap (`max_actions_per_tick` untouched), no
  change to execution order, backoff, or the journal rows (the
  deferred record gains one extra key, `age_ticks`; the daemon
  only counts/sums the records, so the extra key is inert).

### `src/dfagent_harness/store.py`

- New table `job_first_seen (job_id INTEGER PRIMARY KEY,
  first_tick INTEGER NOT NULL)` in `_SCHEMA` (CREATE TABLE IF NOT
  EXISTS — existing DBs gain it on open, like the other tables).
- New `Store.job_ages(tick, job_ids) -> dict[int, int]`: notes
  `tick` as first-seen for unknown ids (MIN on conflict, so a
  reload to an earlier save re-bases instead of going negative),
  prunes ids no longer live (the table stays bounded by the live
  job count, never grows with history — GLM pattern 5), and
  returns `{job_id: max(0, tick - first_seen)}`. Non-int ids are
  ignored, never a raise. `tick` is an absolute tick (LP-14).

### `src/dfagent_harness/assembler.py`

- New `MAX_WORK_QUEUE_ITEMS = 3` (top items named per domain).
- New `_work_queue(deferred)`: groups the deferred rows by domain
  (first-appearance order, so `decide()`'s priority order is kept
  inside each domain), renders the summary line plus one line per
  domain. `None` renders "unavailable (no planner queue on
  hand)" — unknown, not empty; `[]` renders "nothing pending".
  Malformed rows (non-dict, missing domain/priority/decision,
  string/negative/bool ages) degrade, never raise.
- New `_job_ages(state, store, tick)`: first-seen tracking via
  `Store.job_ages`; no Store or no parseable clock means no ages
  (the section renders without them).
- `_jobs(state, job_ages=None)`: by-type lines carry the oldest
  age per type; blocked lines carry `id` + age before the reason.
  Signature is backward compatible (`_jobs(state)` still works).
- `_attention_items`: the P12 split (see above) via
  `_attention_priority` (missing/non-int priority degrades to
  low, never to the always-shown half, never a raise).
- `assemble(..., deferred=None)`: new optional parameter; the
  `workqueue` section sits after `jobs` (priority 50, cut to its
  first line). The jobs section is fed `_job_ages(state, store,
  abs_tick)`.

### `src/dfagent_harness/daemon.py`

- `_record_snapshot`: reads `self.planner.deferred_queue()`
  (guarded: a missing planner or a failure degrades to None,
  never a dead tick) and passes `deferred=` into `assemble()`.
  The snapshot is recorded BEFORE `planner.tick` runs, so the
  Work queue shows the **previous tick's** deferred set — the
  same convention as the History section's previous ticks'
  decisions. Job ages ride the Store automatically (assemble
  calls `Store.job_ages` itself), so no daemon-side age plumbing
  was needed.

### `src/dfagent_harness/server/routes_observe.py`

- `snapshot` (`GET /v1/snapshot`): reads
  `planner.deferred_queue()` the same way it already reads
  `loop_warnings()` (guarded try/except) and passes `deferred=`
  into `assemble()` — otherwise the model, which reads via this
  route, would never see the pending work.

### `tests/test_throughput_step_e.py` (new, 20 tests)

- Planner deferred queue from fabricated `decide()` output
  (mocked `decide` + `act`, the `test_planner.py` pattern):
  queue mirrors `decide()` minus the executed, in order;
  ages 0 on first sight and 1200 after a tick 1200 game ticks
  later; queue empties when nothing defers and a re-deferral
  restarts its age at 0; `deferred_queue()` returns copies;
  empty before any deferral.
- Work queue rendering: per-domain counts / oldest age / top 3
  (4th+ items count but are not named); empty vs None; a
  malformed-input table (non-dict rows, missing fields, string /
  negative / bool ages); 5 domains × 8 items stays under 1500
  chars / 500 tokens.
- Attention split: 2 P1 + 10 P2 → both P1 shown, 8 P2 shown,
  `(+2 lower-priority items not shown)`; P0 always shown;
  priority-less items degrade to the capped half.
- Job ages: blocked job reads `8843 ticks old` before its reason
  and `oldest 8843 ticks` on its by-type line; Store prunes
  completed jobs (a reused id restarts at 0) and re-bases on
  reload (never negative); malformed ids ignored; no Store means
  no ages, never a crash; bool/string ids carry no age.

### `tests/test_vg16_snapshot_ghosts.py` (updated, 1 assertion)

- `test_cold_cache_live_ghosts`: the 11th ghost
  ("Sazir Zozstukos Ralûthtûrdug") is now asserted IN the
  rendered Attention text, not out of it. The old assertion
  encoded the flat 8-item cap (its own comment: "That cap is
  pre-existing (MAX_ATTENTION_ITEMS) and out of scope") — the P12
  split is precisely the fix for that cap, and all 11 ghost items
  are P1, so they now render in full. The rest of the test (11
  ghosts passed to assemble, P0 reads "11 ghost(s)", Units lists
  all 11) is unchanged.

## What was NOT changed

- `max_actions_per_tick` / `MAX_ACTIONS_PER_TICK`: untouched
  (step 1 is observability only; raising the cap is step 4/D,
  after batch verification lands as step 2/A).
- No parallel execution, no batched verification (step 2/A, not
  this track).
- No aging/promotion or per-domain budgets (step 3/B — the
  first-seen tracking added here is the data B's aging will read,
  but no priority is changed by this track).
- No `jobs.lua` change: job ages come from first-seen tracking in
  the Store (the review's P9 option 2), not from a created-tick
  field in the collect.

## Offline verification

- New tests: `tests/test_throughput_step_e.py` — **20 passed**.
- Targeted files (`test_throughput_step_e`,
  `test_vg16_snapshot_ghosts`, `test_assembler`): **98 passed**.
- Full offline suite (the AGENTS.md invocation, never an
  improvised one): **3569 passed, 2 skipped, 13 deselected, 739
  subtests passed** in ~3 min. (First full run caught the VG-16
  assertion above — the one failure — fixed by updating the
  assertion to the new intended behavior, not by weakening the
  code; second full run green.)
- `ruff check src tests scripts`: **clean**.
- Token measurement (offline, fabricated 40-item queue):
  base 772 → 941 accountant tokens, **+169** (wire ≈ +127).

## Live-proof bar for the coordinator

The live fort has 1 citizen (Logem, now MELANCHOLY — he takes no
jobs), so the live loop currently has **ZERO deferred rows**
(`decide()` returns at most 1 executable per tick). A live proof
therefore needs a deferred row to exist first — either a fort
state where `decide()` emits 3+ decisions in one tick (a
multi-citizen fort, or a tick where several P1/P2 rules fire at
once), or a scratch-fort setup that produces one. Do NOT claim
this proved on the live 1-citizen fort as it stands.

After merge, on a fort/tick where `decide()` defers at least one
decision (loop running, game state as found — do not manufacture
a crisis for it):

1. `GET /v1/snapshot` (or the daemon's recorded snapshot text)
   carries a `Work queue:` section: per-domain lines with counts
   that match the tick's `decide()` output minus the executed
   actions (cross-check against the journal's `deferred` rows for
   the same tick — same goal keys, same count).
2. A decision deferred on two consecutive ticks shows its age
   advancing (second tick's age ≈ first tick's age + the game
   ticks between the ticks, ~960 per 30 s planner tick at the
   live ~1,900 ticks/min pace — order of magnitude, not exact).
3. Attention: on a tick with 9+ items including a P1, every P1
   item renders in the Attention text (previously the 9th+ item
   was cut by the flat cap — the VG-16 ghost case is the
   regression test for this).
4. Jobs: a job that has sat unassigned/blocked across ticks shows
   an age in the Jobs section (`N ticks old` on its blocked line
   and `oldest N ticks` on its by-type line), advancing between
   snapshots; a freshly-seen job reads `0 ticks old`.
5. No tick-time regression: the `tick done` line's `tick_ms`
   stays in its usual band (the section is pure-Python rendering
   of data already in hand; the only new store write is one
   upsert per live job id per snapshot, bounded by the live job
   count).
6. A tick with nothing deferred renders `Work queue: nothing
   pending` (the live 1-citizen fort, once this is merged, is
   the case for this line — it must read as empty, never as
   unavailable or as a stale queue from an earlier fort).

If (1) shows counts that do not match the journal's deferred rows
for the same tick, the queue feed is wrong — do not claim the
section proved. If the Work queue section is absent entirely, the
route/daemon wiring did not land — same verdict.
