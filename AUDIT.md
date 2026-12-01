# VG-35 suspend/resume journaling audit (offline, read-only)

- **Base:** `5c72dd8` (= `origin/main` at audit time), worktree
  `vg35-audit`, branch `track/vg35-audit`. No code changed.
- **Scope:** the VG-35 suspend/resume machinery — rule 1e2
  (`survival.construction_boundary_actions`), rule 1e
  (`survival.eat_boundary_actions`), the construction resume map,
  `_prune_suspended_map`, resume-all, `_wait_construction`, and every
  other path that can clear a suspend or complete a construction —
  read against the code plus the attempt-3 live evidence cited in the
  gap register (VG-35, line 254) and the coordinator log
  (2026-11-30 ~19:09 UTC evaluation).
- **Method:** offline code read only. No daemon, no live tests, no
  harness runs, nothing pushed. Live facts below are the cited
  evidence, not re-observations; where the cited evidence does not
  settle a question, the question is named with the live observation
  that would settle it.

## Verdict (one paragraph)

The reframed bar **is provable as written, but attempt 3 did not test
it**: its precondition — an *unsuspended* pending construction — was
voided live in the window when the game suspended construction job
#5953 itself (first observed tick 246975, event 7712), and rule 1e2 is
designed to ignore a suspended construction, so the rule, the resume
map and the gather gate all correctly stayed silent while #23 was
completed by a clearer outside the loop. What attempt 3 actually
proved is a gap the bar does not cover (proposed **VG-35b** below):
a game-suspended construction is invisible to the rule loop, nothing
in the loop resumes it, and the journal records its appearance once
but never its clearance. The next attempt must use the controlled
setup in §4 (dwarf pre-placed on a long job, CB job verified
unsuspended at setup and per tick, a game-suspension aborts the
attempt as *invalid*, not as a failed bar), and the evaluation must
stop searching for the non-existent `construction_resumed` event kind
and stop counting a tick-windowed decisions query across rewinds.

## 1. Every path that can clear a suspend or mark a construction complete

`job.flags.suspend` is the only flag. It is written in exactly one
place in the harness: `actions._set_job_suspended`
(`src/dfagent_harness/actions.py:2095`, via `lua/act_job_suspend.lua`),
shared by `suspend_job` (`:2199`) and `resume_job` (`:2217`). It
verifies the flag on re-read. Everything else is a *caller* of that
function, a *reader* of the flag, or something outside the harness.
`jobs.lua` reads the flag straight off the struct (`:31`); it walks
the whole jobs list (guard 100000), so a "job vanished" reading is
not a truncation artifact.

### 1a. Paths that clear `job.flags.suspend`

| # | Path | Journals? |
|---|------|-----------|
| 1 | **Rule 1e2 resume** — `construction_boundary_actions` emits `resume_job` (`needs:construction-resume:{uid}`), one decision per suspended job id, when the unit is in the construction map and no workshop construction is pending (`survival.py:819`, resume branch). Executed via `Planner.tick` → `Journal.log_decision` (decisions table, `ok` + `result`). | **Yes — decisions row.** No `daemon_events` row. |
| 2 | **Rule 1e resume** — `eat_boundary_actions` emits `resume_job` (`needs:eat-resume:{uid}`) when hunger is below `HUNGER_EAT_RESUME` and the job still exists (`survival.py:556`). Same decisions-table journaling. Only ever resumes jobs in the *eat* map. | **Yes — decisions row.** |
| 3 | **Model `resume_job`** — the catalog entry (`catalog.py:353`) lets the M1 driver / a future LLM decider call `resume_job`. In the live loop at this HEAD there is no model call (`daemon._planner_tick` is rule-only), so this path was inactive in attempt 3. Its record would live in the driver's run log, not in `journal.db`. | **Not in the daemon journal.** |
| 4 | **Direct HTTP action** — `POST /v1/actions/resume_job` → `server/routes_actions.py` → `Daemon.run_task` (`daemon.py:4637`) → `actions.resume_job`. Neither `routes_actions.py` nor `run_task` calls `log_decision`/`log_event` anywhere. A direct resume executes with **zero journal trace**. | **No.** |
| 5 | **DFHack `unsuspend` / `autounsuspend`** — shipped with DFHack 0.47.05-r8 (`hack/scripts/unsuspend.lua`, `autounsuspend.lua`). `unsuspend` clears `job.flags.suspend = false` on *every* suspended `ConstructBuilding` job (except underwater or buildingplan-planned ones); `autounsuspend start` runs it once per in-game day. The harness never starts it (no reference anywhere in `src/`, `scripts/`, `docs/`, `systemd/`), and it is not enabled in the VM copy's `dfhack-config/init/*.init` — but the live install on Mikey's machine is unverified across the migration (VG-36 note), so its live state is unknown. | **No — silent by design.** |
| 6 | **Manual in-game unsuspend** — `q` menu on the building, `s` (DF wiki, 40d Workshop: after a suspension "you will need to … manually un-suspend construction with the q menu"). | **No.** |
| 7 | **Vanilla DF auto-clear** — no evidence it exists. The wiki's model is suspend-until-manually-unsuspended, and DFHack ships `unsuspend`/`autounsuspend` precisely because vanilla does not do it. Treated as ruled out on the available evidence. | n/a |
| 8 | **Planner prune** — `_prune_suspended_map` (`planner.py:2738`) drops a map record when the job is gone from the jobs list, the citizen is gone, or the citizen is insane. It **does not touch the flag**: a pruned job stays suspended in the game. Each drop *is* journaled (`eat_suspended_pruned` / `construction_suspended_pruned`). Latent hole: the insane-citizen prune fires while the job still exists — the record is dropped, the job stays suspended, and no rule will ever resume it again (1e2 only resumes jobs in its map; the diagnoser only diagnoses). Not observed in attempt 3 (the prune there was job-gone). | **Yes — prune event, but the flag is NOT cleared.** |

### 1b. Paths that mark a construction complete (without touching the flag)

| # | Path | Journals? |
|---|------|-----------|
| 9 | **Game-side work** — a dwarf works an unsuspended `ConstructBuilding` job; the job leaves the jobs list, the building stands at stage 1. This is the only way a construction actually completes. Observed by `_wait_construction` (`actions.py:1884`: job gone + building remains = done; building gone = cancelled) and by `pending_workshop_constructions` going empty. | **No direct row** — completion is visible only as absence (no CB job, building stage 1 in a snapshot). |
| 10 | **`build_workshop` pending guard** — `_pending_workshop_construction` (`actions.py:1277`) waits on an *unsuspended* pending job instead of placing a second workshop. A **suspended** pending job does *not* trigger the guard (`actions.py:1314` skips it): a re-ordered build would place a second workshop. A `build_workshop` decision would journal its own decisions row; none ran in the window, and no second workshop exists. | Only via its own decision row, if one runs. |
| 11 | **Suspended-job diagnoser** — `SuspendedJobDiagnoser.observe` (`suspended_job.py:647`) + `Daemon._diagnose_suspended_jobs` (`daemon.py:4541`) journal a `job_stuck` event once per (job, cause). The daemon docstring is explicit: "The daemon does NOT act on the diagnosis (no auto-resume, no auto-cancel)". The diagnosis is dropped silently when the flag clears — there is **no clearance event** for any `job_stuck` diagnosis. | **Yes on appearance, no on clearance.** |
| 12 | **Postcondition verification** — `_check_resume_job` / `_check_suspend_job` (`postcondition.py:1162`) only read the flag in `state_after`. A `postcondition_failed` event (49 in the window, untriaged) says an effect was absent; it never writes a flag. | Read-only. |
| 13 | **Reload / rewind** — a reload loads the save's flags as saved; a suspended job stays suspended across save/load. A rewind changes *which* ticks the journal's tick column refers to (see §2.4), not the flags. | No. |

Two corrections to the attempt-3 evaluation follow from this table.
First, **`construction_resumed` is not an event kind the code ever
emits** (zero hits for the string in `src/`, `tests/`, `docs/`).
Resumes are journaled as decisions-table rows (paths 1–2), never as
`daemon_events`. The evaluation's "no `construction_resumed` events"
is therefore vacuous; the load-bearing half of its claim is the
other one — zero `resume_job` decisions in the window — which is
correct and sufficient.
Second, **the decisions-table window mixes timelines.** `journal.db`
is append-only and is never rewound (VG-41 note), and the pre-resume
timeline also played ticks 243407–257668 (it reached ~274386 before
the crash-1 rewind). A `WHERE tick BETWEEN 243407 AND 257668` count
(368 rows) therefore unions two timelines. The post-resume subset is
the rows with `id > 7712` (journal max id at 19:01 UTC). The zero
still holds for the union — so the conclusion survives — but the
denominator is wrong, and any future window query must filter by
`id`/`at`, not by tick alone.

## 2. What attempt 3 actually shows

### 2.1 Timeline (cited evidence only)

- 17:11 UTC (tick ~220636, crash-1 timeline): Logem **on**
  `ConstructBuilding` #5953, workshop #23 centre `[104,100,175]`,
  hunger 16889. The flag was clear then — a dwarf cannot be working
  a suspended job.
- 17:13:28 (tick 224115): Logem idle, #23 still under construction.
  He left #5953 somewhere in 220636–224115.
- 18:53 UTC: loop resumed from the 07-16 restore (tick 220636).
  Tick 8 done 19:01:35 at game tick **243407**; `journal.db` max id
  **7712**.
- Tick **246975**: decision 1861, eat-suspend of a PickupEquipment
  job, `ok=1`; **and** event 7712, `job_stuck`: construction job
  #5953 "is suspended — a suspended construction is usually 'Could
  not find path'".
- Tick **250540**: decision 1863, eat-suspend of GatherPlants,
  `ok=0` FAILED; event 7714, `eat_suspended_pruned`: job #6036 gone
  from the jobs list.
- 19:09 UTC (tick 257668): #23 `(built)`; Logem gathering plants;
  drink 21, food 344. Construction completed somewhere in
  243407–257668. Zero construction/resume decisions in the window;
  `daemon_events` kinds: `job_stuck` 978, `snapshot` 191,
  `postcondition_failed` 49, `loop_detected` 31, `loop_blocked` 5,
  `eat_suspended_pruned` 1; no `construction_suspended_pruned`.

### 2.2 Why rule 1e2 never fired

All three of its gates were closed by one fact — #5953 was
suspended — and the rule is *designed* to stay silent then:

1. `pending_workshop_constructions` (`survival.py:750`) skips any
   job with `suspend is True` (`:799`). While #5953 was suspended,
   `pending` was empty. The rule's docstring says this outright
   ("Never fires: … the pending construction job is suspended by
   the game (a suspended job never runs until resumed — suspending
   the dwarf's job cannot help it; the R2-3 diagnosis names the
   resume)").
2. With `pending` empty, the suspend branch is unreachable *and*
   the resume branch has nothing to resume — the construction map
   was empty in this timeline (no construction suspend had ever
   landed here; attempt 1's suspends died with the lost timeline).
3. The VG-35 gather gate reads the same `pending` list, so it was
   off too — which is why the planner kept designating gather
   (`loop_detected` 31, a `designate_gather` repeat loop) and 263
   GatherPlants jobs sat unassigned, each firing one `job_stuck`
   event (978 in the window).

A 1e2 decision could in principle have been emitted and then
deferred (2-action cap), blocked (failure memory), or backoff'd —
those leave no decisions-table row (`planner.py:2301` records them
only in the tick's returned records). But the pending-empty gate
makes that moot: `decide()` never emitted one while #5953 was
suspended, and the eat-map skip (decision 1861 put Logem in the eat
map at 246975) is a second, redundant reason for silence in
246975–250540.

### 2.3 When #5953 became suspended

The flag became set **inside the window**, between game ticks
243407 and 246975. The diagnoser instance is created fresh per
daemon run (`daemon.py:801`), and the `suspended` cause "fires on
the evidence itself, at any age" (`suspended_job.py:110`) — so had
the flag been set at the resume, the first post-resume tick (game
tick ≤ 243407) would have journaled it. Event 7712 carries tick
246975, so the flag was clear at the tick-8 collect and set by the
next collect. The most plausible game-side story, grounded in the
repo's own notes, is the site-clearing competition: the wiki (40d
Workshop, the 0.47-era text) says items claimed by other tasks
("Bring Item to Stockpile") "will cause the dwarf to suspend
construction of the workshop", and `lua/probe_site.lua:17` notes a
construction "suspends with 'Could not find path'". Logem was on
PickupEquipment at 246975 — hauling ground gear next to the site he
had just left. The exact trigger (which item, which tile) is not in
the cited evidence; the announcements around 243407–246975 would
carry the game's own text, if the coordinator still has them.

### 2.4 Which path built #23, and why no resume was journaled

The harness did not resume it: the only journaled resume paths in
the live loop are 1e2 and 1e (paths 1–2), neither fired, and the
decisions table has zero `resume_job` rows in the window. So the
flag was cleared outside the loop, or the job was replaced. Ranked:

1. **DFHack `autounsuspend` / a manual `unsuspend`** (path 5) —
   the only known mechanism that clears exactly this flag on
   exactly this job class, silently, on a schedule (once per
   in-game day once started). Status on the live install is
   **unknown**: not enabled in the VM copy's init files, never
   started by the harness, live init unverified. This is the
   leading hypothesis, and it is checkable (§4).
2. **Manual in-game unsuspend** (path 6) — same effect, same
   silence. No record of anyone doing it in the coordinator log;
   cannot be excluded from the journal alone.
3. **Direct HTTP `resume_job`** (path 4) — leaves no journal trace
   by design, so it cannot be excluded from the journal alone
   either; excluded only by the coordinator's account of what was
   POSTed in the window (controlled placement + polls). Worth
   closing properly: direct actions should journal, or the
   evaluation must state the HTTP log was checked.
4. **Job cancelled + fresh job created** — no supporting evidence.
   The wiki's model is suspend-until-manually-unsuspended, and no
   second `ConstructBuilding` job id at `[104,100,175]` was
   reported. Open only because the evaluation did not check for
   one; the coordinator can settle it from the jobs-list history
   (see §4).
5. **Transient / wrong suspended reading** — unlikely. `jobs.lua`
   reads `job.flags.suspend` directly off the struct, the
   diagnoser fires on first observation, and the tick argument in
   §2.3 shows the flag genuinely flipped in-window. The reading
   was real; what is unknown is the clearer, not the suspension.

Why no resume was journaled follows from §2.2: there was nothing
in the construction map to resume, and while the construction was
suspended the rule could not even see it. The journal *did* record
the suspension (event 7712) — the gap is that it records no
clearance (§1, path 11), so the completion is journal-invisible
from the suspension's point onward.

### 2.5 The vanishing suspended jobs (context, not the bar)

Every harness-suspended job observed live so far has vanished
before resuming: #5774 and #5844 in the VG-34 replay (prune events
6673, 6760) and #6036 in attempt 3 (event 7714, tick 250540). That
is 3/3, across both maps. The prune's journal reason is "gone from
the jobs list"; the *game-side* cause is unknown — a suspended
PickupEquipment job disappearing within ~3,500 ticks needs its own
investigation (the game's cancellation announcement for that job,
if any, is the evidence to look for). The bar's "does NOT vanish"
clause is a scoping clause, not a claim that vanishing never
happens — but a 3/3 vanishing rate means proving runs will be rare
until the mechanism is understood. A GatherPlants suspension may
persist better than a PickupEquipment one (designation-based vs
item-based), but that is a hypothesis, not evidence: the types of
#5774/#5844 are not in the cited evidence.

## 3. Decision 1863: VG-32 territory, not VG-35

Decision 1863 (tick 250540, `suspend GatherPlants so Logem can
eat`, `ok=0`) is an **eat-rule** suspend (`goal_key`
`needs:eat-suspend:*`, rule 1e). Its shape is exactly VG-32's:
"a suspend decision fires but the job finishes in the
decision→action gap, and no retry lands the suspend" (VG-32's
decision 1610 is the same rule, the same failure, on GatherPlants
#5776). It is not a VG-35 construction-suspend failure — different
rule, different goal key, different resume trigger.

- Its failure *reason* is in the decisions row's `result` text
  (not quoted in the cited evidence): the coordinator should read
  `decisions.id = 1863` — VG-26 stale-suspend text vs a
  verification failure changes which VG-32 fix applies.
- Its interaction with VG-35 is indirect and small: had 1863
  succeeded, Logem would have entered the eat map and 1e2 would
  have skipped him — but 1e2 was already abstaining (pending
  empty), so the failure did not block VG-35. What it did do is
  leave Logem on GatherPlants, a job 1e2 *could* have suspended
  had the construction been pending and unsuspended.
- The eat machinery's churn in the window (1861 ok=1, then #6036
  pruned; 1863 ok=0) is useful negative evidence: the suspend
  *action* works, so 1e2's silence is attributable to its gates,
  not to a broken suspend path.

## 4. Recommendation

### 4.1 The bar as written: provable, with a controlled setup

The reframed bar — "with a suspended job that does NOT vanish, the
construction still completes (re-suspension fires on the new job)
and all suspended jobs resume once construction clears" — is
provable as written. The logic is implemented and offline-proved
(`test_tick_persistent_sequence_re_suspends_then_resumes_all`,
`tests/test_planner.py:3205`). What attempt 3 lacked was a setup
that controls the bar's preconditions. Exact setup for the next
attempt (all steps verifiable live, in order):

1. **Hold the loop. Pre-place the dwarf on a long job.** Verify
   from a live snapshot that Logem is mid-`GatherPlants` (preferred:
   designation-based, ~14k ticks, and the 263-job pool makes a
   competing take at the boundary likely) or mid-`PickupEquipment`
   — *not* idle (attempt 1 failed here: he took the construction
   himself, so re-suspension was never exercised) and not on a need
   job. Do not place while he is idle.
2. **Place the workshop** (relief rule or controlled
   `POST /v1/actions/build_workshop`). Verify from fresh reads:
   the `ConstructBuilding` job exists, `suspend` is `False`, and
   Logem is *not* on it. If the job reads suspended at placement,
   the attempt has not started — do not resume into it.
3. **Resume the loop with a per-tick CB watch.** The proof watch
   must read the CB job's `suspend` flag from the snapshot every
   poll (the journal cannot do this: the diagnoser journals the
   suspension once and never its clearance).
4. **Abort rules — an aborted attempt is invalid, not a failed
   bar.** Abort (and file separately) if: (a) the CB job reads
   suspended at any poll — that is the VG-35b case below, and the
   run stops counting toward VG-35; (b) a suspended job is pruned
   before resuming — that run proves nothing about resume-all
   (record the vanishing as data for the §2.5 investigation).
5. **Pass evidence (all journaled, all required):** a
   `needs:construction-suspend` decision `ok=1` with the flag
   reading set on re-read; the dwarf taking a *new* suspendable
   job at the boundary; a second `needs:construction-suspend`
   `ok=1` (re-suspension) with the map holding both jobs
   (`Planner.status().construction_suspended_jobs == 2` at that
   point); the building reaching stage 1 with no `ConstructBuilding`
   job left; one `needs:construction-resume` decision `ok=1` **per**
   suspended job with the flags reading clear; no second workshop;
   no `designate_gather` decision while the construction was
   pending (gather-gate half).
6. **Evaluate by `id`, not by tick.** Count decisions with
   `id > <journal max id at resume>` (or by wall-time `at`), never
   by a tick range alone — the journal is append-only across
   rewinds (§1). And evaluate resumes from the decisions table
   only; `construction_resumed` does not exist as an event kind.

### 4.2 New gap VG-35b: the game-suspended construction (file separately)

Attempt 3's real finding is outside VG-35's bar and must not be
folded into it silently: **a game-suspended construction job
blinds the whole rule loop by design** — 1e2 abstains, the gather
gate switches off, the planner keeps designating gather, the
diagnoser journals once and waits, and nothing in the loop ever
resumes it. Proposed gap:

- **VG-35b — game-suspended workshop construction is invisible to
  the rule loop.** Proof bar: a game-suspended `ConstructBuilding`
  job is journaled as a distinct blocked state within one planner
  tick of the flag appearing (not only as a one-off `job_stuck`
  diagnosis), and the harness either resumes it once a path exists
  (the catalog warns resuming without a path changes nothing, so
  the resume must be gated on the diagnoser's cause clearing) or
  records the abort visibly. Fix direction is for its track to
  decide; detection + journaling is the minimum, since today the
  clearance is entirely unjournaled (§1, paths 5–6, 11).
- **Settling the attempt-3 clearer** belongs to VG-35b's
  investigation, not to VG-35: (a) check the live DFHack init
  files on Mikey's machine for `autounsuspend start` and check
  whether a `__autounsuspend` repeat job is scheduled; (b) check
  the jobs-list history for a second `ConstructBuilding` job at
  `[104,100,175]` after tick 246975 (cancel + recreate would show
  a new id; a silent unsuspend would not); (c) check the
  announcements around ticks 243407–246975 for the game's own
  suspend/cancel text for #5953; (d) confirm from the HTTP/server
  logs that no direct `resume_job` was POSTed in the window.

### 4.3 Smaller follow-ups (do not block VG-35)

- **Journal direct actions.** `POST /v1/actions/*` (path 4) leaves
  no `journal.db` trace. Either log a decisions row for direct
  actions or document that evaluations must check the server log
  too — otherwise a future silent resume is indistinguishable from
  a game-side one.
- **Insane-prune stranding** (§1, path 8): `_prune_suspended_map`
  drops the record for an insane citizen while the job still exists
  and stays suspended. Worth a test + a fix (keep the record, or
  journal the stranding distinctly) on some later track.
- **Triage the 49 `postcondition_failed` events** in the window:
  which actions failed their postcondition is still an open
  question from the evaluation, and a failing suspend/resume
  postcondition would look exactly like a silent machinery fault.
- **Read decision 1863's `result` text** (§3) to pin the VG-32
  failure kind.

## 5. What this audit did not settle

- Which outside-the-loop path cleared #5953's flag (VG-35b
  investigation, §4.2 — the live observations listed there settle
  it).
- Why suspended jobs vanish from the world jobs list (3/3 live;
  §2.5 — needs the game's cancellation announcement at a prune
  tick).
- Whether a `GatherPlants` suspension persists better than a
  `PickupEquipment` one (hypothesis for the §4.1 setup, not
  evidence).
- The exact game-side trigger that suspended #5953 (most likely
  the site-clearing / claimed-item competition, §2.3; the
  announcements around 243407–246975 would pin it).
