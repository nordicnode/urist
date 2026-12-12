# lp-vg-live — LP-5/LP-7 + VG-1/VG-5 live bars

Base: main `8ceb334` (THR merge). Branch `track/lp-vg-live`,
worktree `~/workspace/df-agent-harness-worktrees/lp-vg-live`.
VM only; scratch stack Xvfb :98 / DFHack RPC 5001 / daemon
HTTP 8770, state dir `scratch/lp-vg-live/state` (main checkout),
DF dir `scratch/m2-embark/df`, save = fresh copy of
`saves-clean/region2-00125-04-01-clean` as `lpvg-clean`
(125-04-01, tick 101323, Carpenters #7, sole CARPENTER holder
Lòr Mebzuthkin 5410). Daemon loop-paused, diary off, intervals
parked. No merge/push/deploy. No production code change — no
defect was exposed; this track is the live proof owed by
`proof/suspended-postcondition-fixes/PROOF.md` (LP-5/LP-7,
fix `d90cd23`) and `proof/daemon-startup-probe-backoff/PROOF.md`
(VG-1/VG-5, fix `accdbee`). Scripts beside this file:
`bringup.py`, `probe_lp.py`, `probe_vg.py`.

Main fort Zokunthob (:99/5000/8766) was never touched by this
track. Note: a VM restart mid-track (~12:05 UTC) took down
every stack including main (supervisor units inactive,
5000/8766 free afterwards); main recovery is the
coordinator/supervisor's, per the HANDOVER rule — this track
rebuilt only its scratch stack and finished there.

## LP-7 — postcondition identity vs concurrent completion

Real queue + real completion, paused collects either side:
queue make_barrel x2 (jobs 87, 88), collect before; queue x1
(job 89), collect mid [87, 88, 89]; unpause 22 s until a
sibling really completes, pause, collect after [88, 89]
(tick 101323 -> 103285). Count net 2 -> 2, exactly the
register shape (gather 2 -> 2, job 590).

- Current `postcondition.verify`: **pass** — "queued
  make_barrel x1 on building #7: matching jobs 2 -> 2
  (delta 0); new matching job id(s) 89; matching job id(s)
  gone (completed/cancelled concurrently) 87".
- Pre-fix module (`git show d90cd23^:.../postcondition.py`) on
  the identical before/after: **fail** — "expected 1 new
  make_barrel job(s) on building #7 (job_type 211, reaction
  MAKE WOODEN BARREL), but matching jobs went 2 -> 2
  (delta 0); stocks do not explain it (122 wood in stock)".

LP-7 live-proved; closable.

## LP-5 — dwarf-side diagnosis (breaking, then patient)

Same fort, barrel backlog queued x6 (jobs 88, 89, 91-96 at
Carpenters #7). The daemon diagnosis surface is driven
exactly as a tick drives it: a `Daemon` object (probe state
dir) whose diagnoser is primed with the T0 collect
(tick 103285, 0 diagnoses), then `_diagnose_suspended_jobs`
on later collects, journaling `job_stuck` rows.

Manufactured preconditions, recorded plainly (not harness
behaviour): every citizen's `stress_level` set to 100000 via
lua so the backlog ages unclaimed; game unpaused 35 s
(1 announcement auto-pause re-unpaused by the probe) to
tick 106074 (pending 2789 ticks, past the 2400 gate; all 8
barrel jobs still unassigned, suspend flag clear). One
citizen (5409) died and one went raving during the breaking
advance — real game consequences of the manufacture.

- Breaking leg: all 8 jobs diagnosed `breaking_point`,
  journal `job_stuck` #1-8 at tick 106074, e.g. job 88:
  "has sat unassigned for 2789 ticks, but every holder of
  the CARPENTER labor is unable to work — Lòr Mebzuthkin
  (breaking point (stress category 0))". Pre-fix
  `diagnose_job` on the same state also says
  `breaking_point` (idle breaking holder was already
  covered pre-LP-5; the patient leg is the discriminator).
- Patient leg: stress reset to 0 via lua (6 citizens), sole
  CARPENTER holder Lòr manufactured into a resting patient
  (lua `current_job` = Rest job struct id 99 + one wound
  struct; collect reads job Rest, wound_count 7 — tantrum
  wounds plus the manufactured one — stress category 3).
  All 8 jobs re-diagnosed `no_able_worker`, journal
  `job_stuck` #9-16: "every holder of the CARPENTER labor
  is unable to work — Lòr Mebzuthkin (patient (resting,
  7 wound(s)))". Pre-fix `diagnose_job` on the identical
  state returns **None** for every job (the busy Rest holder
  read as queue, so the stall was silent — the LP-5
  "unknown/nothing actionable" family). Rest struct removed
  after the leg.

An earlier attempt on a first scratch fort also produced the
breaking verdict (jobs 91/93/106, holder Rakust, pending
2601) before a tantrum destroyed that fort's Carpenters
workshop; the stack was torn down and rebuilt fresh for the
coherent run above.

LP-5 live-proved (both named shapes: breaking-point holder
and resting patient, journal rows for each); closable.

## VG-1 — early HTTP bind, honest starting, SIGTERM legs

Daemon spawn measured three times (bringup x2 + leg D);
representative final run: spawn -> first `/v1/health` answer
**2.76 s** (`ok: true, ready: false, starting: true,
startup_phase: connecting, startup_elapsed_s: 0.1`), phases
connecting 2.76 s -> seeding 3.02 s -> starting_planner
3.51 s -> ready **25.11 s**. While starting, authenticated
`/v1/status` answered **503 DAEMON_STARTING** with the
startup dict. First two spawns: health 2.58 s / ready
32.45 s and health 2.16 s / ready 26.78 s. Register
baseline was health empty ~115-118 s. The owed "large
journal" variant was not staged (fresh scratch state each
spawn; seeding itself is ~0.5 s here and the long pole is
areas warm inside starting_planner) — the bind-before-init
ordering, 503 gate, and phase honesty are what the legs
prove, with ready 10x later than first health.

- SIGTERM after ready: exited in 24.80 s (stop-time
  quicksave path), journal delta daemon_stopping x2,
  daemon_paused, daemon_stopped.
- SIGTERM during startup (phase `connecting`, 0.31 s after
  spawn): exited in **0.70 s**, journal delta only
  d_init_settings, autosave_request_initial,
  save_dir_baseline, daemon_stopping, daemon_paused,
  daemon_stopped — no `daemon_started`, no planner tick, no
  stop-quicksave row. Port freed.
- Respawn: health 0.33 s, ready 19.24 s, authenticated
  `/v1/snapshot` 200 in 10.81 s (keys incl. tick, text,
  fresh). Stack re-recorded with the new daemon pid.

VG-1 live-proved; closable. Residual named: bind latency
under a genuinely large journal (the original 115 s death
backfill shape) was not re-staged; health answering during
seeding is proven, the backfill duration itself is not
re-measured.

## VG-5 — failing item-values probe backoff

Exact daemon surface `Daemon._derive_sell_list` against the
live fort (tick 101323), `trade_possible=True` forced (no
depot on the clean base, so the tick gate skips the probe by
design — recorded manufacture), probe failure injected via a
client wrapper that burns 3 s then raises (the timeout-burn
shape, compressed):

- Call 1: 3.26 s, sell None, "sell list probe failed:
  item-values probe failed: injected item-values probe
  failure". Calls 2-6: **0.00 s each**, sell None, same
  status + "(retry in 597s)". Probe attempts: **1**.
  `trading_error` journal rows: **1**. Interval 600 s.
  Register baseline: a failing probe retried and journaled
  every tick (~90-100 s apart, up to 120 s burn each).
- Recovery: real client restored, attempt stamp aged past
  the interval (manufactured time passage, recorded):
  real item-values probe against the live fort succeeded in
  7.31 s, sell list derived, failures/error cleared.

VG-5 live-proved; closable.

## Tests

- Full offline suite (exact AGENTS.md invocation):
  **8369 passed, 2 skipped, 13 deselected, 1927 subtests**;
  8 failures all in tests/test_install_supervisor.py
  TestInstallSupervisorStep2 — the known worktree-environment
  failures (same 8 pass in the main checkout, verified this
  track: 8 passed), unrelated to this proof-only change.
- Ruff clean on `proof/lp-vg-live/*.py`.
- Self-review: proof-only change (PROOF + 3 probe scripts +
  HANDOVER line); scripts are scratch-only (RPC 5001 /
  HTTP 8770 hardcoded, stack-record refusal of live markers
  inherited from teardown_scratch), manufacture is lua
  precondition edits on the scratch fort only, recorded
  above; old-module extraction is read-only `git show`. No
  production code touched, no new untrusted-input surface.

## Teardown

Final stack recorded (`stack.json` in the scratch dir; daemon
4732 after VG-1 leg D respawn, DF 2024, Xvfb 1929).
`teardown_scratch.py teardown` rc 0 ("stack 'lp-vg-live' is
DOWN (all pids gone, ports free)"), `check` rc 0. Ports
5001/8770 free. (The first fort's stack — daemon 44876, DF
44840, Xvfb 44826 — was likewise torn down rc 0 before the
rebuild; the second fort's first daemon 46989 was stopped by
the VG-1 SIGTERM legs and the VM restart took the rest.)
Main stack was down after the VM restart through no action
of this track; coordinator recovery owed.

Verdict: LP-5, LP-7, VG-1, VG-5 all live-proved on the
uniform bar (VG-1 with the large-journal residual named
above). All four closable pending coordinator gate;
register flips are the coordinator's.
