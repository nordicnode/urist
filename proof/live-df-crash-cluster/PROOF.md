# Proof — live DF crash cluster (SIGABRT via `Job::getName`)

Track: `live-df-crash-cluster` · Branch: `track/live-df-crash-cluster` ·
Date: 2026-12-06 · Fort: S2 Mörulethad (gen2-region7-00332-01-15) · DF 0.47.05 pinned

## 1. Verdict

Every live crash in the cluster is the **same abort**: a SIGSEGV inside
`std::string::append`, reached from DF's job-name code, caught by Ruby's
signal handler, which calls `rb_bug` → `abort` (SIGABRT). The crashing
call is `DFHack::Job::getName`, invoked from Lua through a `pcall`
chain — so the `dfh_try` guard in `jobs.lua` cannot catch it (a pcall
cannot catch a segfault). The crash is reproduced on scratch six times
with the identical stack (same symbols, same offsets) under the
rule-loop daemon.

The trigger has two layers (§4l):
  1. **`getName` on a MakeShoes job is (near-)deterministically
     fatal** — two consecutive single calls on a fresh MakeShoes
     job (CLOTH item, mat -1) killed the DF outright, game paused,
     daemon stopped (§4k), while the identical call on a fresh
     MakeCrafts job survived 500× (§4f) and again in the
     discriminator (§4l). The live loop queues `make_shoes` on
     most ticks, so a MakeShoes job is in the list for most walks,
     and the batch collect (the walk right after the tick's
     actions) is the one that catches it — which is why the crash
     lands at tick end, ~1 s after the tick's last journaled
     decision, and the tick then fails in `_unpause_at_tick_end`'s
     `get_paused` with connection-refused.
  2. **`getName` on any other job is rarely fatal** — the same
     list walks fine dozens of times, then dies once (§4h/§4j);
     the probe caught the abort on a MakeCrafts (§4e). No job
     shape or state distinguishes the fatal call from a safe one
     for non-shoes jobs, so there is no safe way to call it at all.

**The fix (§5) has two parts.** Part 1: `jobs.lua` no longer
calls `dfhack.job.getName` at all — the job's display name is
derived in Lua from the job struct (reaction / type / first
job_item's material flag), equal to the game's printed name for
every case the harness verifies by cancel — reaction jobs
(verified 2026-12-05), Make* jobs with a material-less item
("make unknown material <noun>", verified for MakeCrafts;
MakeShoes by the same rendering path — its live name is
unobservable because calling `getName` on it crashes the DF),
and plain jobs (type-derived). Cancel matching
(`_job_cancel_names`, `_task_job_names`) is preserved: it
consumes the jobs list's `name` field, which now equals the
announcement's form. Part 2: the same poison (a CLOTH job_item
with mat -1) also kills the game's own viewscreen shortly after
unpausing (a second stack, hash `acdd3608191d23be`, §4n/§4o) —
so `queue_job` now resolves a specific cloth material for the
five garment jobs before calling act_job (the most-stocked
cloth, resolved live via `dfhack.matinfo.find`; a resolution
failure refuses the queue rather than sending mat -1). The
crash classes are eliminated by construction — zero getName
calls, zero mat -1 garment jobs — with no guard, no retry, and
no supervisor mitigation around either SIGABRT. Durable crash
counting is implemented (§6) so the count never again depends
on core retention. Known degradation from part 2: a garment
job's derived name is now the type-derived form ("make shoes")
while its live name carries the material ("Make pig tail
Shoes") — a garment cancel reads as "vanished" until the
material-qualified live form is observed from a natural cancel
announcement; the crash fix is the priority.

What is settled already, and what is not:

- SETTLED: one stack signature for the whole live cluster (§2); the
  call path is `jobs.lua` → `getName` (§3); the crash lands at tick
  end after the action phase (§4); scratch reproduces it six times
  (§4c, §4e, §4h, §4j, §4k); `getName` on a MakeShoes job is
  (near-)deterministically fatal (2/2 single calls, §4k) while the
  same call on a MakeCrafts job survives 500× (§4f) and again in
  the discriminator (§4l); the fix drops the call entirely and
  derives the name (§5, verified end-to-end §4m); the offline
  suite is green with the fix (7114 passed); crash counting is
  durable and path-independent (§6).
- NOT SETTLED: the exact DF-internal reason `getName` segfaults
  on a MakeShoes job (a null material deref in the garment-name
  rendering is the suspected mechanism, not a proven one — it
  would need DF source or a debugger, neither of which the
  harness has); the shoes live name is inferred from the craft
  pattern, not directly observed (§4m); the clean-run duration
  and the functional cancel check are still accumulating (§5).
  None of the three blocks the fix: the call is gone, so the
  mechanism is moot for the harness, and a wrong shoes-name
  inference degrades gracefully (a shoes cancel reads as
  "vanished", never a crash).

## 2. Per-crash stack table

Normalized stack hash (top 12 frames, install-dir-independent —
`crash_stack_hash` strips the directory prefix from library paths):
**`9cafe43d50bed392`**. (The raw, path-sensitive hash of the live
frames was `24b25dbc120bd026`; the scratch frames hashed
`335d29b55b2016a7` under it for the same stack — that split is what
the normalization fixes. §6.)

Crashing-thread stack (identical for every row marked `9cafe43d…`):

```
pthread_kill [libc.so.6 + 0xaeb4b]
raise [libc.so.6 + 0x44d48]
abort [libc.so.6 + 0x257c1]
rb_bug [libruby.so + 0x2d297]
n/a [libruby.so + 0x95dcf]
n/a [libc.so.6 + 0x44e70]            (signal trampoline)
_ZNSs6appendERKSs [libstdc++.so.6 + 0x12e7eb]
n/a [Dwarf_Fortress + 0x929106]
n/a [Dwarf_Fortress + 0x37222d]
_ZN6DFHack3Job7getNameEPN2df3jobE [libdfhack.so + 0x709e98]
_ZN2df17function_identity<...>::invoke [libdfhack.so + 0x4b6316]
_ZL18meta_call_function [libdfhack.so + 0x495e08]
... luaD_precall → luaV_execute → luaD_callnoyield → luaD_pcall →
    lua_pcallk → luaB_pcall (×2 nested) → dfhack_safecall →
    Lua::SafeCall → RunCoreQueryLoop → Core::runCommand →
    CoreService::RunCommand → ServerConnection::threadFn
```

### 2a. Live crashes — 20, all SIGABRT, all `9cafe43d50bed392`

Times are PT (UTC-8). "Seq" is this proof's sequence of live
SIGABRTs in time order, NOT the coordinator's running count —
the coordinator's numbers are undercounted and do not align
(e.g. their "#14" is the 07:52 crash, seq 19 here; their "#17"
is the 09:38 crash, seq 25 here). #10's core has rotated out of
`coredumpctl` (systemd-coredump prunes old cores); its stack
was verified identical at capture time.

| Seq | Time (PT) | PID | Signal | Hash | Notes |
|---|-----------|-----|--------|------|-------|
| 10 | Dec 5 19:49 | 25808 | 6 | 9cafe43d… | core pruned; stack verified at capture |
| 11 | Dec 6 01:38 | 2132383 | 6 | 9cafe43d… | |
| 12 | Dec 6 01:46 | 2452406 | 6 | 9cafe43d… | |
| 13 | Dec 6 04:03 | 2459587 | 6 | 9cafe43d… | |
| 14 | Dec 6 04:19 | 2586523 | 6 | 9cafe43d… | test-sample source (trimmed `coredumpctl info`) |
| 15 | Dec 6 05:35 | 2601714 | 6 | 9cafe43d… | |
| 16 | Dec 6 05:45 | 2659183 | 6 | 9cafe43d… | |
| 17 | Dec 6 05:53 | 2666466 | 6 | 9cafe43d… | |
| 18 | Dec 6 07:19 | 2672274 | 6 | 9cafe43d… | |
| 19 | Dec 6 07:52 | 2740063 | 6 | 9cafe43d… | |
| 20 | Dec 6 08:12 | 2769425 | 6 | 9cafe43d… | |
| 21 | Dec 6 08:32 | 2785764 | 6 | 9cafe43d… | |
| 22 | Dec 6 08:50 | 2804627 | 6 | 9cafe43d… | |
| 23 | Dec 6 09:08 | 2822284 | 6 | 9cafe43d… | |
| 24 | Dec 6 09:23 | 2839903 | 6 | 9cafe43d… | |
| 25 | Dec 6 09:38 | 2853709 | 6 | 9cafe43d… | |
| 26 | Dec 6 10:11 | 2865646 | 6 | 9cafe43d… | |
| 27 | Dec 6 10:24 | 2901891 | 6 | 9cafe43d… | journal-correlated in §4 |
| 28 | Dec 6 10:59 | 2911706 | 6 | 9cafe43d… | journal-correlated in §4 |
| 29 | Dec 6 11:24 | 2940015 | 6 | 9cafe43d… | journal-correlated in §4; crash during HAL cutover (loop resumed, rule fallback — `model_failure: no_hal_decision`) |
| 30 | Dec 6 12:00 | 2994885 | 6 | 9cafe43d… | live DF restarted after #29; crashed 36 min later, same stack |

Count note: the brief/HANDOVER said "~27". Twenty-one live SIGABRTs
are verified here with stacks (20 on Dec 6 + #10 on Dec 5). The
gap to ~27 is unreconciled: older cores rotate out of
`coredumpctl`, so crashes before Dec 5 19:49 cannot be recovered
from this machine. The durable counter (§6) exists precisely so
the count never again depends on core retention.

### 2b. Scratch crashes — same signature (7) + viewscreen signature (2) + one outlier

| Time (PT) | PID | Fort / track | Signal | Hash |
|-----------|-----|--------------|--------|------|
| Dec 5 22:20 | 2243891 | scratch, diary-rejected-text-logging | 6 | 9cafe43d… |
| Dec 6 09:41 | 2837690 | scratch, hal-decider-bridge | 6 | 9cafe43d… |
| Dec 6 11:32 | 2978750 | scratch S2 copy, **this track's reproduction #1** | 6 | 9cafe43d… |
| Dec 6 11:39 | 2964653 | scratch, hal-diary-writer | 6 | 9cafe43d… |
| Dec 6 11:54 | 3027207 | scratch S2 copy, **this track's reproduction #2 — probe-named killer, §4e** | 6 | 9cafe43d… |
| Dec 6 12:20 | 3047253 | scratch S2 copy, **this track's reproduction #3 — daemon-only, no craft, §4h** | 6 | 9cafe43d… |
| Dec 6 12:28 | 3074891 | scratch S2 copy, **this track's reproduction #4 — same list twice, §4j** | 6 | 9cafe43d… |
| Dec 6 12:40 | 3087293 | scratch S2 copy, **this track's reproduction #5 — single getName on a fresh MakeShoes, §4k** | 6 | 9cafe43d… |
| Dec 6 12:43 | 3094101 | scratch S2 copy, **this track's reproduction #6 — single getName on a fresh MakeShoes (repeat), §4k** | 6 | 9cafe43d… |
| Dec 6 13:53 | 3096899 | scratch S2 copy, **viewscreen crash (different stack), §4n — ended clean run #1** | 6 | acdd3608… |
| Dec 6 14:15 | 3661160 | scratch S2 copy, **viewscreen crash (test A: unpause with mat -1 shoes jobs), §4n** | 6 | acdd3608… |
| Dec 5 21:40 | 2225291 | scratch, build-farm-plot-plant | — | **different** |

The Dec 5 21:40 outlier (2225291) is a separate, scratch-only
issue: `std::terminate` via string `_S_create`/`_M_clone` from
`tweak.plug.so plugin_onupdate` → `PluginManager::OnUpdate` →
`Core::onUpdate` (21 frames). Unrelated to the live cluster; not
addressed here.

The 11:39 hal-diary-writer scratch crash is that track's data
point, not this track's; it is listed because it corroborates the
cluster is not specific to the S2 fort state or the live loop.

## 3. The call path: `jobs.lua` is the only `getName` caller

- `src/dfagent_harness/lua/jobs.lua` walks
  `df.global.world.jobs.list` and calls `dfhack.job.getName(job)`
  for EVERY job, inside `dfh_try` (pcall). A segfault inside
  `getName` bypasses the pcall entirely — the process dies.
- Grep: no other harness Lua calls `getName` (`cancel_names.py`
  and `daemon.py` mention it only in comments/docstrings).
- `observe.py` maps `"jobs": "jobs.lua"` and `jobs` is in
  `FAST_SECTIONS`, so every snapshot/lite collect runs it.
- The daemon's read paths are pause-guarded on paper
  (`paused_read`, poller skips the collect while running,
  planner tick holds the RPC lock, HTTP snapshot routes use
  `paused_read` under `rpc_lock`). No hole was found by static
  review; the pause invariant is not the (known) defect — the
  defect is the call itself on a poisoned job.

## 4. Trigger analysis (journal correlation)

Method: for each crash second, the live journal's decisions
(`at` = completion time, rowid = insertion order) and
`daemon_events` were read from a read-only copy of
`~/.config/df-agent-harness-scratch-s2/journal.db`. An earlier
ad-hoc query of mine used a malformed `strftime` (leading space
→ NULL bounds → empty result); the numbers below come from
corrected queries and are the ones that stand.

### 4a. The crash lands at tick end, ~1 s after the last decision

Three crashes correlated in full (10:24, 10:59, 11:24 PT); the
pattern holds across all 20 (same six actions failing in the
±90 s window — see §4b):

- 11:24:46 PT (pid 2940015): snapshot 19:22:05 (tick 21818);
  actions 19:22:42–19:24:46; crash 19:24:46. The tick then fails
  at 19:24:47 in `_unpause_at_tick_end` → `get_paused` →
  `GetPauseState` → connection refused (daemon_error traceback:
  `daemon.py:4531 → _unpause_at_tick_end → actions.py:1134 →
  client.py bind/call_raw/connect → ECONNREFUSED`).
- 10:59:40 PT (pid 2911706): same shape — five actions failed
  at the crash second, `needs:craft` executed with job_ids
  [15524]; tick failed in the same place.
- 10:24:21 PT (pid 2901891): same shape.

In every crash tick the last journaled decision is within ~1 s
of the core timestamp, and the tick's failure is always the
unpause's `get_paused` finding the DF already dead. The killing
call is therefore the last `jobs.lua` walk before the unpause:
the tick's **batch verification collect**
(`planner.tick` → `_collect_batch_state`, one paused full
collect verifying every independent ok action) and/or the
**post-tick poller sample** (`_post_tick_sample` → `poll_once`,
lite collect while still paused). Both run `jobs.lua` over the
job list as it stands after the tick's actions.

### 4b. The failing six are the batch, not the signal

In the ±90 s window of every crash, the same actions fail with
`transport failure: could not connect to DFHack RPC at
127.0.0.1:5000: [Errno 111] Connection refused`:
`production:make_shoes`, `slab:mason`, `production:make_bed`,
`expansion:stairwell`, `expansion:farm`, `nobles:manager`.
These are the tick's batch-deferred actions: their `act()` calls
ran after the DF died, and their rows were written at batch-finish
time with the transport error as the reason. `slab:mason` also
fails on non-crash ticks for an ordinary reason (stone 0: "no
accessible material for a mason workshop"); `nobles:manager`
fails with "no Dwarf Fortress window found on display :99" —
also seen on non-crash ticks. They are noise, not signal.

`needs:craft` is executed in only 2 of the 12 crash ticks in the
18:00–19:24 window (18:59, 19:24); it is failed/blocked/absent in
the rest. Craft execution does NOT correlate with the crash —
an earlier "crash follows craft" read of the data was wrong and
is retracted here. The craft job ids (15476 recurring for hours,
then 15500/15505/15512/15524/15556) show the craft job sits
unworked in the list across many ticks; it is not the obvious
killer on id evidence alone.

### 4c. Scratch reproduction (this track, 11:32:50 PT)

Scratch DF (pid 2978750, S2 save copy, display :107, RPC 5012,
HTTP 8795) driven by the worktree daemon (rule decider, diary
off) crashed 13 minutes into the run with the identical stack
(hash `9cafe43d50bed392` after normalization). Scratch journal,
tick 18850:

- 19:32:50: `slab:mason`, `production:make_bed`,
  `expansion:stairwell`, `expansion:farm`, `needs:farm-crop`
  failed (transport, connection refused to 5012);
  `needs:hospital:zone:held`, `justice:jail`,
  `justice:no-sheriff` logged; `nobles:manager` failed (no
  window on :107); `needs:craft` **executed** (queued
  make_craft x1 on building #19, jobs [15516]).
- 19:32:51: `daemon_error | planner tick failed: could not
  connect ... 5012` (same `_unpause_at_tick_end` traceback
  shape as live).
- Store jobs summary at tick 18850 (last good sample): 6 active
  jobs (Fish 2, Drink2 1, Sleep 1, PlantSeeds 1, HarvestPlants
  1); MakeCrafts accounting: "1 queued, 0 completed, 0
  cancelled with text, 1 left the queue with no cancel
  announcement".

The reproduction proves the crash needs no live-loop component
(no LLM/HAL decider, no diary, no live fort): the rule loop +
the S2 save + the harness's own job-creating actions suffice.
It also proves the crash is in the harness's call pattern, not
in a one-off live state.

### 4d. What is still unknown

The job list at the crash is small (~6–20 jobs) and the same
list is walked successfully many times (the tick's own collect,
each action's before/after reads) before the fatal walk. The
probe named the killer job (§4e), but controlled tests (§4f)
prove the same call on the same job shape is safe when the loop
is stopped and the game is paused — so the trigger is a
transient around the live loop, not the job's static shape.
Remaining candidates:

- (a) **Claimed transient**: a job in the seconds after a dwarf
  claims it (worker assigned, job_items being resolved by the
  game) segfaults `getName`. The fatal job was created seconds
  before the fatal walk; the game runs in bursts between ticks
  and a dwarf can claim it in that window. Not yet directly
  observed — craft jobs complete/vanish within seconds of the
  game running, faster than a 2 s poll can catch a claim (§4f).
- (b) **Walk while running**: a `jobs.lua` walk overlapping a
  job-list mutation while the game runs. The daemon's own walks
  are pause-guarded (`paused_read`, poller checks paused), but
  the probe is not pause-aware — and the fatal walk ran during
  an active daemon tick, when action waits unpause the game.
  On live there is no probe, so (b) needs a daemon walk that
  runs unpaused; the batch collect (`_collect_batch_state`) is
  pause-guarded and failure-silent (returns None on any error),
  so if the DF dies inside it the tick continues and fails at
  the unpause — the observed shape. Whether the pause
  verification can be wrong (flag says paused, game running) is
  unproven.
- (c) **Rare per-call flake** (heap corruption / use-after-free
  in DF's name code, manifesting randomly): the live rate
  (~20 crashes/day over ~3,000 jobs walks/day ≈ 0.7% per walk,
  ≈0.07% per `getName` call) is consistent with a low per-call
  probability, and the controlled tests surviving 1,000
  tight-loop + 3,300 walk calls do not rule it out (at
  p=0.07%/call, 3,300 calls survive with probability ≈10% —
  suggestive, not conclusive).

The probe v2 run (§4i) discriminates (a) vs (c): it logs every
job's worker field on every walk, so the fatal (or last) walk
shows whether the killer was claimed.

### 4e. Probe names the killer (reproduction #2, 11:54:05 PT)

Scratch DF relaunched after the 11:32 crash (pid 3027207, save
reloaded 338-01-14); daemon (pid 2980160) resumed ticking;
probe loop (pid 3030307, one walk every ~0.5 s, `DFHackClient`
on RPC 5012) ran continuously. At 11:54:05 PT the DF aborted
again — signal 6, hash `9cafe43d50bed392` (same signature).
Probe loop failed at walk 140: "recv failed: [Errno 104]
Connection reset by peer". Probe log's last walk:

```
job 13 id=15524 type=HarvestPlants job_type=94
job 14 id=15525 type=Sleep job_type=21
job 15 id=15526 type=GiveFood job_type=179
job 16 id=15527 type=MakeCrafts job_type=83
```

The walk logged job 16 (MakeCrafts 15527) and then called
`dfhack.job.getName` on it — the DF died in that call. The
scratch journal, tick 18931: the tick's `needs:craft` executed
at 19:54:06 (queued make_craft x1 on building #19, jobs
[15527]) — the killer job was created seconds earlier by the
tick's own action. The other five actions of the tick failed
with connection-refused (DF dead), and the tick failed at the
unpause's `get_paused`, the same shape as live.

Caveat: the probe log does not say whether 15527 was claimed
at the fatal moment, nor whether the game was running during
walk 140 — that is what v2 adds (§4g). It also does not prove
15527's shape alone is sufficient: §4f shows the same call
safe 1,000× on the same shape.

### 4f. Controlled tests: the same call is safe when the loop stops

Scratch DF pid 3047253 (relaunch after the 11:54 crash), daemon
STOPPED, game paused throughout. All tests use the production
code paths (`actions._helper_or_fail` with `act_job.lua`,
`observe.run_section` for reads):

- **Fresh STONE MakeCrafts, `getName` ×500 tight loop:
  SURVIVED.** Job 15528 (BOULDER item, mat −1), unclaimed;
  `getName` returned "Make unknown material Crafts" all 500
  times. (First attempt of this test used `df.job.find`, which
  does not exist in DFHack Lua — the loop errored without
  calling `getName`; the fixed version walks the list to find
  the job. The bogus "SURVIVED" from the broken version is not
  counted.)
- **Fresh WOOD MakeCrafts, `getName` ×500 tight loop:
  SURVIVED.** Job 15608 (WOOD item, mat −1), same name.
- **Production `jobs`-section walk ×300: SURVIVED.** Fresh
  STONE craft job 15735 in the list throughout; 300
  `observe.run_section(client, "jobs")` calls (≈3,300
  `getName` calls), all ok, DF alive.
- **Claimed state: NOT TESTED.** Catch-a-claim test (poll the
  jobs list every 2 s after unpausing): the craft job was GONE
  within 3–6 s of the game running on all 3 attempts — claimed
  and completed/cancelled faster than the poll could observe a
  worker. (The fort has stone 0, so a STONE craft job likely
  cancels at once for lack of material.) The 90 s runs in the
  first test also lost both jobs to completion/vanishing.
  The claimed transient remains the leading untested candidate.

Conclusion: the trigger is not the fresh job, not the material
variant (STONE vs WOOD — both render "Make unknown material
Crafts" and both survive), and not the repeated walk. It needs
the live loop running around the walk.

### 4g. Probe v2 bug (found and fixed, 12:2x PT)

The v2 probe as first written never executed a single `getName`:
its Lua read `df.global.pause`, which does not exist in this
DFHack ("Cannot read field global.pause: not found", line 11) —
the script errored before the job loop, `run_lua` returned the
error text (no exception), and the loop treated it as success
for 42 walks before timing out on walk 43 (server busy behind
the daemon's long collect) and exiting. The fix: the Lua no
longer reads the pause flag (the driver logs it per walk from
the Python side via `actions.get_paused`), and the loop RETRIES
on timeout (server busy ≠ DF dead) and exits only on
connection refused/reset. Verified fixed: the restarted v2
probe logs real worker data (e.g. `job 1 id=15488 type=Sleep
worker=9329`; MakeCrafts worker=`-` when unclaimed).

### 4h. Reproduction #3 (12:20:37 PT) — daemon-only, no craft, same list twice

Scratch DF pid 3047253, daemon (pid 3065986) ticking, probe v2
BROKEN (the §4g bug — its walks errored before any `getName`
call), so the fatal walk was the DAEMON's own. The daemon's
tick 1 (game tick 39751) ran 20:19:11–20:20:38 UTC; the DF died
at 20:20:37 (core; signal 6, hash `9cafe43d50bed392` via
`record_df_crash`). The tick's 11 decisions: 5 ok (all
no-RPC logs: distress, hospital, jail, no-sheriff, farm-fallow);
the six act() actions (make_shoes, slab:mason, make_bed,
stairwell, farm, plus nobles:manager which failed at 20:19:59
for an ordinary reason — "nobles screen did not appoint Kib
Rakustzim as manager (read-back: [])") all failed with
connection-refused — the DF was dead when they ran. **No
`needs:craft` executed in this tick** — the crash does not
need a craft job. The fatal call was the tick's batch collect
(`_collect_batch_state` → `observe.collect` → `jobs.lua`),
which returned None; the tick printed "tick 1 done" at
20:20:38 and the post-tick sample failed at 20:21:08.

The jobs summary at tick 39751 (the tick-1 collect, which
SUCCEEDED): 11 active — Sleep 5, Fish 2, Drink2 1, GiveWater 1,
HuntVermin 1, MakeCrafts 1. No job was created during the tick
(the act() calls all failed at their first read, before
`act_job`), and the game was paused throughout, so the batch
collect walked **the same list the tick-1 collect walked
successfully** — once fine, once fatal. That rules out the job
shape alone as the trigger and leaves: (a) a claimed transient
(the MakeCrafts in the list may have been claimed between the
two walks — the game ran briefly during the manager screen
action; untested, §4f), or (c) a rare per-call flake / heap
state (the same call on the same list is not deterministically
fatal). The v2 run now in flight (§4i) discriminates (a) vs
(c) by logging every job's worker on every walk.

### 4i. Probe v2 run (in flight, restarted 12:2x PT)

- Probe Lua v2 (fixed): `/tmp/live-df-crash-cluster-probe2.lua`
  — per job logs `id`, `type`, `worker` (UNIT_WORKER ref id,
  `-` when unclaimed); driver logs `paused` per walk via
  `actions.get_paused`. Log:
  `/tmp/live-df-crash-cluster-getname2.log`; driver log
  `/tmp/probe_loop2.out` (walk count + paused per walk).
- Scratch DF relaunched pid 3074891 (save 338-01-14, paused);
  the ORIGINAL daemon (pid 3065986, started 20:14:53 UTC) is
  still running and resumed ticking after the reload (its
  `dfh.py stop` reported "no daemon running" — stale pid file —
  and a fresh daemon failed with "Address already in use", so
  the original was kept; it logged a harmless "tick skipped
  (no fort loaded; focus 'movieplayer')" during the reload and
  recovered; decisions 66 by 20:26:50, tick 15686).
- Probe v2 walking (walk 24 done by ~20:27, 11 jobs; MakeCrafts
  15503 worker=`-`). Awaiting reproduction #4; its fatal walk
  (or the last completed walk before the daemon's fatal batch
  collect) will show every job's worker state.

### 4j. Reproduction #4 (12:28:02 PT) — same list twice, again

Scratch DF pid 3074891, daemon (pid 3065986) ticking, fixed
probe v2 walking. The DF died at 20:28:02 UTC (signal 6, hash
`9cafe43d50bed392`); the probe's walk 37 failed to connect (DF
already dead), so the fatal call was the DAEMON's batch collect
again. Tick 2 (game tick 15686): 13 decisions, 7 ok; the batch
rows at 20:28:03 show make_shoes / make_bed / stairwell / farm
failed with connection-refused, `needs:craft` EXECUTED (queued
make_craft x1 on building #19, jobs [15503] — the SAME MakeCrafts
15503, re-reported, not newly created), `needs:farm-crop`
EXECUTED. "Tick 2 done" printed 20:28:03, one second after the
death. The probe's last completed walk (walk 36) shows the list
at the fatal moment: 11 jobs — Sleep 5, Fish 2, PlantSeeds 1,
Drink2 3, MakeCrafts 1 (15503, worker=`-`); every other job
CLAIMED by a stable worker (the same ids as reproduction #3's
list). The v2 Lua truncates its log at each walk's start, so
only walk 36 survives — the worker history across walks is
lost, but walk 36 IS the list at the fatal moment. The claimed
jobs are long-claimed and stable (same ids/workers as #3), the
unclaimed craft was walked fine dozens of times (§4f: 500×) —
so neither "recently claimed" nor "fresh unclaimed craft"
explains this one either. The same list, walked fine many
times, dies once: the per-call flake (c) stands, now with a
sharper edge in §4k.

### 4k. Reproductions #5/#6 (12:40:40, 12:43:27 PT) — a single getName on a fresh MakeShoes kills the DF

While verifying the fix (§5), two consecutive single `getName`
calls on a FRESH MakeShoes job killed the scratch DF outright
— pid 3087293 at 12:40:40 PT (during the first verify run) and
pid 3094101 at 12:43:27 PT (a deliberate repeat: one call on
shoes job 15503, game paused, daemon stopped). Both signal 6,
hash `9cafe43d50bed392`. Contrast: the identical conditions on
a fresh MakeCrafts job survived 500× (§4f) and a further single
call (§4l). The difference between the two jobs is the job_item:
MakeShoes carries CLOTH (mat_type -1), MakeCrafts carries
BOULDER/WOOD (mat_type -1). DF's `getName` for a MakeShoes job
apparently resolves the garment's (unspecified) cloth material
and dereferences something null; the MakeCrafts rendering takes
the "unknown material" path that works. Two single-call crashes
is suggestive, not a proof of determinism — but it is a
type-specific trigger on top of the rare flake, and it fits the
live pattern exactly: the live loop queues `production:make_shoes`
on most ticks, so a MakeShoes job is in the list for most
walks, and the batch collect (the walk right after the tick's
actions) is the one that catches it.

### 4l. Discriminator (12:4x PT) — the fault is the target job, not the call context

After relaunch (pid 3096899), queued one make_shoes (#43
Clothiers) and one make_craft (#19 Craftsdwarfs) via the FIXED
code (zero getName), then called `getName` ONCE on the CRAFT
job only (15504, BOULDER, mat -1) — never on the shoes job
(15503). It SURVIVED and returned "Make unknown material
Crafts"; the DF stayed alive. So the fault is specific to
calling `getName` ON a MakeShoes job, not to the list
containing one and not to the post-queue server state. Refined
trigger model:
  1. `getName` on a MakeShoes job (CLOTH item, mat -1) is
     (near-)deterministically fatal — 2/2 single calls, paused,
     daemon stopped. (The shoes live name itself is therefore
     unobservable by `getName` — see §5.)
  2. `getName` on any other job is rarely fatal (~0.04%/call
     on live by the §4d rate) — the same-list nondeterminism of
     #3/#4, the probe's fatal walk on a MakeCrafts (#2), and
     the 500× craft survival are all consistent with a low
     per-call rate for non-shoes jobs.
The fix (§5) removes the call entirely, so it covers both.

### 4m. The derived name, verified end-to-end with zero getName calls

With the fix in place (§5), queued one make_shoes (#43) and
one make_craft (#19) via the FIXED `queue_job` (its jobs reads
now use the derived name) and read the jobs list back through
the FIXED jobs.lua — no `getName` anywhere in the path:
  * MakeShoes id=15503 → name `'make unknown material shoes'`
  * MakeCrafts id=15504 → name `'make unknown material crafts'`
The craft derived name equals the live form observed 500×
("Make unknown material Crafts", lowercased); the discriminator
(§4l) re-confirmed the craft live form with one `getName` call
on the craft job. The shoes live name is INFERRED, not directly
observed — observing it crashes the DF (§4k) — from the same DF
rendering path and the same job_item shape (CLOTH, mat -1) as
the verified craft case. If the inference were wrong, a shoes
cancel would read as "vanished" instead of "cancelled" (the
`_job_cancel_names` / `_task_job_names` sets would lack the
announcement's form) — a graceful degradation, never a crash.
A natural shoes cancel during the clean run (§5) would confirm
it functionally (counted as "cancelled with text"); none has
occurred yet.

### 4n. A second crash signature ends clean run #1 — the viewscreen, not getName

Clean run #1 (fixed code, daemon ticking since 20:46:16 UTC,
DF pid 3096899) ran 12 ticks / ~1 h with NO getName crash —
then the DF died at 13:53:45 PT (21:53:45 UTC), signal 6, with
a DIFFERENT stack, hash **`acdd3608191d23be`**. Crashing thread
(thread 3096900, the game's MAIN loop — not the DFHack RPC
server thread):

```
pthread_kill → raise → abort → rb_bug → libruby +0x95dcf →
signal trampoline → std::string::append (libstdc++ +0x12e7eb) →
DF +0x929106 → DF +0x92ae51 → DF +0xc413a3 → DF +0x5cd5d8 →
DF +0xe0152c → DF +0x9a4318 → DF +0x9a497d → DF +0x3a20ba →
viewscreen_overlay::interpose_fn_logic (overlay.plug.so) →
interfacest::loop → mainloop → enablerst::async_loop → SDL3
```

No Lua, no DFHack RPC, no `Job::getName` anywhere in it. The
game was RUNNING (main loop, viewscreen rendering) when it
died. Two facts link it to the same poison: (a) frame #7 is
DF +0x929106 — the SAME shared string helper the getName stack
hits right after `std::string::append`; (b) the journal: at
21:52:14, tick 50714, the daemon queued `production:make_shoes`
x1 on building #43 (jobs [15912]) — a CLOTH job_item with
mat -1 — and the crash came 91 s later, 48 s after "tick 12
done" (21:52:57), while the game ran free between ticks. The
getName fix (part 1) held — that stack never recurred — but the
shoes job itself is poisonous to the game's own rendering too.
Test A proves it (§4o).

### 4o. Test A / test B — the poison is the mat -1 CLOTH item, and a specific material cures it

Daemon STOPPED for both tests; the game was paused, one job
queued, then unpaused and watched.

- **Test A (14:15 PT):** queued make_shoes twice via the fixed
  `queue_job` (jobs 15912 — left over in the reloaded save from
  the crashed run — and 15913, both CLOTH mat -1, derived name
  'make unknown material shoes'), unpaused. **DF died within
  15 s**, signal 6, hash `acdd3608191d23be` (the viewscreen
  stack). Reproduces the clean-run #1 crash on demand.
- **Test B (14:2x PT):** queued ONE make_shoes with a SPECIFIC
  material — pig-tail cloth, mat_type=422, mat_index=173
  (resolved live via `dfhack.matinfo.find`; token
  "PLANT:GRASS_TAIL_PIG:THREAD") — via act_job.lua directly,
  unpaused. **Survived the full 5 min**, the job was worked and
  completed, re-paused cleanly. The MakeShoes job itself is
  safe; the unresolved (mat -1) material is the poison.
- **Control (earlier):** shoes job 15503 (CLOTH mat -1, queued
  while paused) completed without crashing the viewscreen — so
  the mat -1 viewscreen fault is probabilistic per render, not
  deterministic per job; the getName fault on the same job is
  (near-)deterministic (§4k). Both are eliminated by never
  creating a mat -1 garment job (part 2, §5).

Why the material matters: DF renders a garment job's name from
its material. With the material unspecified (mat -1) there is no
name to render — the string code dereferences something null.
With a specific cloth, the name renders ("Make pig tail
Shoes" or similar — the exact form is unobserved; see §5) and
the job completes normally. The craft jobs (BOULDER/WOOD
mat -1) take DF's "unknown material" path instead and did not
crash the viewscreen in 1 h of clean-run #1 — so part 2 is
scoped to the garment (CLOTH) jobs; craft stays a watch item
(§5).

## 5. Fix (CHOSEN and implemented — two parts)

**The fix: `jobs.lua` no longer calls `dfhack.job.getName` at
all.** The job's display name is derived in Lua from the job
struct (reaction code, job type, first job_item's material
flag), mirroring Python's `cancel_names._display_name_from_code`
exactly (CamelCase split + underscore→space + whitespace
collapse + lowercase). The call is gone, so the crash class is
gone by construction — no guard, no retry, no per-call risk
remains in the hot path. This is the only shape that covers
both trigger layers (§4l): the (near-)deterministic MakeShoes
fatality and the rare flake on other jobs. A narrow guard was
rejected: no distinguishable state separates the fatal call
from a safe one (§4f/§4h/§4j), and a pcall cannot catch a
segfault, so any remaining call is still a live grenade.
Supervisor mitigation alone was rejected for the same reason —
the harness CAN avoid the call, so it should.

The derivation (in `jobs.lua`, header comment carries the full
reasoning + verification basis):
  * reaction jobs → reaction code derived ("BREW_DRINK_FROM_PLANT"
    → "brew drink from plant") == live, verified 2026-12-05.
  * Make* garment/craft jobs in {MakeCrafts, MakeShoes,
    MakeShirt, MakeTrousers, MakeGloves, MakeHelm} with a first
    job_item whose mat_type is -1 ("any material") →
    "make unknown material <noun>" — the form DF prints for a
    material-less Make* job. Verified live for MakeCrafts
    ("Make unknown material Crafts", 500× tight loop + the §4l
    discriminator); MakeShoes by the same rendering path and
    job_item shape (its live name is unobservable — calling
    `getName` on it crashes the DF, §4k). The rule fires ONLY
    when a job_item exists with mat_type -1 (verified basis);
    a bare Make* job (0 items) falls back to the type-derived
    name — the harness never creates bare Make* jobs
    (`queue_job` always attaches an item), so no harness-owned
    cancel is affected.
  * everything else → type-derived ("ConstructBuilding" →
    "construct building"). Plain jobs with no material
    qualifier render exactly this.
  * Deliberately EXCLUDED from the unknown-material list:
    MakeCharcoal / MakeAsh (product is a fixed substance, no
    material qualifier expected — unverified, do not add
    without a live read) and MakeWeapon (manager-order
    dispatched with specific materials, never mat -1).
Cancel matching is preserved, not bypassed: `_job_cancel_names`
(events) and `_task_job_names` (daemon) consume the jobs
list's `name` field, which now equals the announcement's form
for the verified cases (§4m). The only code change besides
`jobs.lua` is docstring updates in `daemon.py`
(`_task_job_names`) and `cancel_names.py`
(`_job_cancel_names`) — the name's provenance changed from
"live getName" to "derived in jobs.lua". No logic change in
either Python file. Grep confirms no remaining `getName`
CALL in the repo (only comments/docstrings describing the
removal and the historical verification).

## 5. Fix (CHOSEN and implemented — two parts)

**Part 1 — drop `getName`, derive the name** (see the
derivation list above): `jobs.lua` no longer calls
`dfhack.job.getName` at all. This eliminates the getName crash
class (hash `9cafe43d50bed392`) by construction.

**Part 2 — resolve a specific cloth material for garment jobs.**
The getName fix alone does NOT stop the crashes: the same
poison (a CLOTH job_item with mat -1) also kills the game's
own viewscreen shortly after unpausing (hash `acdd3608191d23be`,
§4n/§4o). So `queue_job` now resolves a specific material
before calling act_job for the five garment specs
(`make_shoes`, `make_shirt`, `make_trousers`, `make_gloves`,
`make_helm`, all carrying `"resolve_material": "CLOTH"`):
`_resolve_job_material` picks the by_material CLOTH entry
with the most units from the stocks just read, resolves its
token to a live (mat_type, mat_index) pair through the new
`resolve_material.lua` helper (`dfhack.matinfo.find` — read-only,
never a fixture; material indices vary by world), and sets
those on the CLOTH item(s) in a COPY of the job_items list (the
spec's fixed list object is never mutated). A resolution
failure is a precondition failure — the action refuses rather
than falling back to mat -1, which would crash the game. A
non-garment job never calls the resolver. The craft jobs
(BOULDER/WOOD mat -1) are NOT resolved: their mat -1 takes DF's
"unknown material" path and did not crash the viewscreen in 1 h
of clean run #1 — they stay a watch item (if a craft
viewscreen crash ever appears, the same machinery applies).

Known degradation from part 2 (stated, not hidden): a garment
job now carries a specific material, so its live name is
"Make <material> <noun>" (e.g. "Make pig tail Shoes"), while
the jobs.lua derived name falls back to the type-derived form
("make shoes") — the mat -1 rule no longer fires for it. A
garment cancel would therefore read as "vanished" instead of
"cancelled" until the material-qualified live form is observed
from a natural cancel announcement (a getName-free
observation) and the derivation updated. The crash fix is the
priority: a crash rewinds days, a misattributed cancel only
re-queues. The craft derivation (§4m) is unaffected.

Scratch verification (this track, all on the S2 copy):
  * Part 1, derivation end-to-end, zero `getName` calls (§4m):
    MakeShoes → 'make unknown material shoes', MakeCrafts →
    'make unknown material crafts', via the fixed `queue_job`
    + fixed jobs.lua read-back.
  * Part 1, craft live form re-confirmed by the §4l
    discriminator (one `getName` on the craft job: "Make unknown
    material Crafts").
  * Part 1, clean run #1 (daemon with the part-1 code, NO probe):
    12 ticks / ~1 h (20:46–21:53 UTC), DF pid 3096899, with a
    MakeShoes job in the list that was walked repeatedly and
    completed — NO getName crash (hash `9cafe43d50bed392` never
    recurred). It ended on the viewscreen crash (§4n), which is
    what part 2 addresses.
  * Part 2, unit tests: 6 new tests in
    `TestQueueJobResolveMaterial` (top-material resolution,
    never mat -1, no-cloth and unknown-token fail-fast,
    spec-list-not-mutated, non-garment skips resolution) — all
    pass; the fake's material indices are its own, never the
    live world's.
  * Part 2, live through the real `queue_job` path: shoes job
    queued with material 422/173 (pig-tail), game unpaused 5
    min, DF survived, job completed, re-paused cleanly. (Test B
    proved the same through act_job directly; this run proves
    the production queue path resolves it.)
  * Part 2, clean run #2 (daemon with BOTH fixes): started
    2026-12-06 22:33:37 UTC, scratch DF pid 3664465; tick 1 done
    22:40:41 UTC (13 decisions, 6 ok, game tick 110942), DF
    alive. **IN FLIGHT at commit time — the run needs several
    hours; the exact clean-run duration, the cancel-attribution
    check, and any garment-cancel live form are recorded when
    it ends (a follow-up commit to this proof). The pre-fix
    loop crashed ~1/hour, so 3 clean hours ≈ p 0.08 at the
    live rate (~20/day) if the fixes did nothing.**
  * Functional check (cancel attribution): a natural craft or
    shoes cancel during clean run #2 should be counted as
    "cancelled with text" (derived name matched), not
    "vanished" — and a garment cancel would additionally teach
    the material-qualified live form. **[TO BE FILLED — none
    observed yet.]**
  * Offline suite with the exact AGENTS.md invocation (with
    BOTH fixes): **7120 passed, 2 skipped, 13 deselected, 1532
    subtests passed in 234.90 s** (2026-12-06, worktree). `ruff
    check` on the touched Python files: clean. (The Lua files
    are not ruff-checked — a `ruff check` invocation that
    mistakenly included jobs.lua reported 545 parse errors;
    that was my invocation error, not a code defect.)
The 24 h zero-live-SIGABRT bar is a live soak after deploy,
not something scratch can prove — stated precisely, not
claimed.

## 6. Durable crash counting (implemented)

`scripts/supervisor/run_df.py` (+ tests in
`tests/test_supervisor.py`, 8 crash tests):

- `parse_coredump_info(text)` → (signal, crashing-thread frames):
  takes the FIRST "Stack trace of thread" block (a non-group split
  took the second block's frames; caught by a failing test).
- `crash_stack_hash(frames)` → first 16 hex of SHA-256 over the
  top 12 frames, **path-normalized** (install-dir prefix stripped
  from library paths — the 2026-12-06 scratch reproduction
  exposed the split: same stack hashed `24b25dbc120bd026` live
  and `335d29b55b2016a7` scratch; normalized both are
  `9cafe43d50bed392`).
- `record_df_crash(repo_root, *, name, df_dir, pid, reason, ...)`
  → appends one JSON line to `<repo>/logs/df-crashes.jsonl`
  (gitignored: `logs/*.jsonl`); fields ts (UTC ISO Z), name,
  df_dir, pid, reason ("died"/"replaced"), signal, stack_hash,
  stack_top (12 frames), plus `coredump_error` when coredumpctl
  fails. Never raises; a logging failure returns None and never
  blocks the restart. coredumpctl call has a 30 s timeout.
- Hooked into `main()`'s watch loop: `_pid_dead(pid)` records
  reason "died"; pid-recycled records "replaced". A clean
  `systemctl stop` returns 0 before those checks, so stops are
  never logged.
- Live verification (2026-12-06): `record_df_crash` against real
  coredumpctl for live pids 2911706, 2586523, 2940015, 2994885 and
  scratch pids 2978750, 3027207, 3047253, 3074891, 3087293, 3094101
  (all signal 6, hash `9cafe43d50bed392`) and scratch pids
  3096899, 3661160 (signal 6, hash `acdd3608191d23be` — the
  viewscreen signature; the counter records every SIGABRT the
  supervisor sees, whatever the stack).

Tests: `pytest tests/test_supervisor.py` — **26 passed**
(2026-12-06, worktree); full offline suite with the exact
AGENTS.md invocation — **7114 passed, 2 skipped, 13 deselected,
1532 subtests** (231.77 s, 2026-12-06, worktree, WITH the fix);
`ruff check` on the touched Python files
(`daemon.py`, `cancel_names.py`, `run_df.py`,
`test_supervisor.py`) — clean.

Note: `logs/df-crashes/*` stdout files are 22-byte stubs
("Resizing font to 8x12") with NO abort line — abort evidence
comes from systemd-coredump only; `journalctl --user` returns no
entries for the DF service. The JSONL is the durable count the
coordinator was missing (10 Dec-6 crashes were never counted).

## 7. Incidents and notes for the coordinator

- **Port-5010 collision (2026-12-06 ~11:13 PT, this track).**
  My scratch relaunch first used RPC 5010, which by then belonged
  to the hal-diary-writer track's scratch DF. My launch's
  `_wait_rpc` connected to the WRONG DF: one Space keypress
  (intro skip) and one failed `load-save gen2-region7-00332-01-15`
  (failed — save not in that DF's dir, no state change) went to
  the hal-diary DF while it was at the title screen. The hal-diary
  DF ended in `dwarfmode/Default` with a world loaded — my Space
  plausibly triggered "Continue Playing". Also one bare `dfhack-run
  lua "print(PING)"` (no `-p`, defaults to 5000) ran ~11:2x PT —
  grep found no "PING" in the live DF's stdout.log, so it did NOT
  reach the live DF (went to the hal-diary DF on 5010); a
  read-only print, no state change. No further contact with port
  5010. **The hal-diary-writer track should verify its fort state
  (which save is loaded, paused?) before proceeding.** Lesson
  implemented: `scratch_driver.py` now uses RPC 5012 and
  `_verify_rpc_owner()` (parses `ss -ltnp`, checks the listener
  pid's cwd is the scratch dir) runs inside `_wait_rpc` on every
  subcommand; the probe loop verifies the owner at startup too.
  Other DFs confirmed untouched by cwd check (live 2940015,
  m2-embark 2955743, year-run-resume-story 2878116,
  designate-dig-bad-tile-flake 2735626).
- **Scratch DF copy**: `/home/mikey/urist/scratch/live-df-crash-cluster`
  (full `cp -r` of `third_party/df_47_05`, 7.7G, 186,302 files;
  includes a copy of the live save folder
  `gen2-region7-00332-01-15`, world.sav 36M). No deblibs on his
  machine; system libs suffice there. Ports: Xvfb :107, RPC 5012,
  HTTP 8795. State dir:
  `~/.config/df-agent-harness-scratch-live-df-crash-cluster`.
- **Live loop state during this track**: HAL is the live decider
  (hal-decider-bridge merged 2bedeaa, cutover ~11:02 PT; diary
  paused). The 11:24 crash happened with the loop resumed under
  the rule fallback (`model_failure: no_hal_decision` — no HAL
  decision was waiting, so the rule engine decided that tick).
  Live DF crashed again 12:00:16 PT (pid 2994885, seq 30 in §2a)
  — same stack; the supervisor restarts it, the cluster
  continues live.
- **`pkill -f <pattern>` matches your own ssh command.** Killing
  the first trigger test with `pkill -f probe_loop.py` also
  matched the fish `-c` wrapper running my own ssh command (it
  contains the pattern text) and killed my shell mid-command —
  the scratch DF relaunch after it never ran. Kill by pid
  (anchored `pgrep -f "^/path/to/python /tmp/script.py"`) instead.
- **VM /tmp is wiped on VM service restarts** (happened again
  during this track): the earlier stack capture (`/tmp/stacks.json`)
  and crash-test outputs are gone from the VM; the evidence in
  this proof is re-derived from `coredumpctl` on his machine,
  which is the durable source.

## 8. Remaining work (this track)

1. Clean run #2 in flight (§5): scratch daemon (BOTH fixes)
   ticking since 22:33:37 UTC against DF pid 3664465. Let it run
   several hours; record the exact clean-run duration, whether a
   natural craft/shoes cancel was counted as "cancelled with
   text", and whether a garment cancel taught the
   material-qualified live form. If the DF crashes, the stack
   hash decides: `9cafe43d…` → part 1 missed a caller (grep
   again); `acdd3608…` → part 2 missed a mat -1 garment job
   (check which job was queued); any other hash → a new,
   separate issue (record it, do not fold it into this cluster).
2. Re-run the FULL offline suite with the exact AGENTS.md
   invocation + ruff after the part-2 change; fill in the three
   [TO BE FILLED] items in §5; update SELF-REVIEW.md for part 2;
   commit as nordicnode, push `track/live-df-crash-cluster`
   (fetch first, never force-push).
3. Tear down scratch processes (daemon stop, DF stop, Xvfb :107)
   only after proof is captured; leave the live loop untouched.
   No live deploy, no live config flip, no cron.
