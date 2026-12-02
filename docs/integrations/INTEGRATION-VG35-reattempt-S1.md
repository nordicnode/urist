# VG-35 re-attempt on the S1 fort — design

- **Base:** `680e7c4` (= `origin/main` at design time), worktree
  `vg35-reattempt-s1`, branch `track/vg35-reattempt-s1`. **No code
  changed in this track** — 1e2, 1e3, the forbid action and the
  VG-55 redefinition are all already merged and deployed (see §2).
  This doc is the design only; the live run waits on §7.
- **Status: BLOCKED on material.** S1 has wood 0, stone 0 (§7) — no
  workshop can be placed, so no attempt step has run. Nothing in
  this doc has live proof on S1 yet; every bar item below carries
  an UNVERIFIED mark until the run clears it.

## 1. Goal

Close VG-35 (gap register line 254) on the new S1 fort by proving
the reframed bar (INTEGRATION-VG35.md, "Live-proof bar", reframed
2026-11-30 ~14:40 UTC) with a **persistent** suspended job: rule
1e2 suspends a dwarf's long job for a pending workshop
construction, the dwarf takes a *new* long job at the created
boundary, 1e2 **re-suspends** it, the construction still completes,
and **all** suspended jobs resume once construction clears. The
attempt reuses the VG-35b forbid-item trigger (closed 2026-12-02,
gap register line 255) as deterministic timing control — not as
the mechanism under test (§4).

## 2. What the code does at this base (read, not assumed)

- **Rule 1e2** (`survival.construction_boundary_actions`,
  `survival.py:1035`): suspend branch fires per sane citizen on a
  suspendable long job (`EAT_SUSPENDABLE_JOBS`: PickupEquipment,
  GatherPlants, hauling family, StoreItemInStockpile) while a
  workshop `ConstructBuilding` job is pending — unsuspended, no
  worker, pos at a Workshop centre (`pending_workshop_constructions`,
  `survival.py:799`) — and **no sane citizen is idle**. A citizen
  already in the construction map whose current job is a NEW
  suspendable job gets that suspended too (VG-35 re-suspension);
  the map is unit id -> SET of job ids (`planner.py:3241`). Resume
  branch fires one `resume_job` decision per suspended job id once
  no construction is pending. A game-suspended construction is
  invisible to 1e2 by design (pending skips `suspend is True`).
- **Rule 1e3** (`survival.suspended_construction_actions`,
  `survival.py:899`): one decision per game-suspended construction
  job. A blocked decision (action `log`, journaled, never an
  action slot) names the job/building/pos/cause, once per
  suspension. A `resume_job` fires only for a job in the
  `reachable` set from the daemon's per-tick `probe_site` wiring
  (`Daemon._suspended_construction_reachable`); unknown never
  resumes. The probe checks the site CENTRE, not the blocking
  tile (VG-35b note) — a resume can fire while the forbidden item
  is still on the site, and the game then re-suspends. That is the
  probe's shape, not a defect.
- **VG-55 "able"** (merged `f92f8b0`, in this base): construction
  labor does NOT gate who takes a `ConstructBuilding` job — "able"
  is **any sane citizen**. 1e2's idle check, the resume gate and
  the 1e3 probe origin are all "first sane citizen", not a
  labor-holder. The `CONSTRUCTION_LABORS` set is gone.
- **VG-35 gather gate** (`planner.py:2514`): drops
  `designate_gather` decisions while a construction is pending
  **only when the sole sane citizen is the only worker**
  (`_vg35_sole = len(_vg35_sane) == 1`). On S1 (7 sane citizens)
  the gate **never engages by design** — see §6.
- **Budgets** (`daemon.py:359`): survival budget 2 actions/tick,
  non-survival 1/tick, effective cap 3/tick. 1e2/1e3 decisions are
  domain `needs`, priority 2, so they spend survival slots: at
  most **2 suspends/resumes per planner tick**. 1e3 blocked
  decisions (action `log`) consume no slot.
- **Forbid action** (`actions.set_item_forbidden`,
  `actions.py:2679`, merged `cfca498`): sets/clears
  `item.flags.forbid` in place, verified by read-back. It cannot
  move an item — the trigger needs a loose item **already lying
  on the chosen 3x3 site** (INTEGRATION-VG35b-trigger-design.md
  §4.1).
- **Daemon on S1 runs this base**: verified live 2026-12-02
  ~16:35 UTC — `~/urist` at `680e7c4`, daemon pid 3588060 on port
  8766, DF pid 3583535, RPC 5001. No deploy is owed for this
  attempt.

## 3. The bar on S1 (adapted from INTEGRATION-VG35.md)

UNVERIFIED until the run clears each item, evaluated by journal
`id` (§8), never by tick range.

1. **Suspend fires (UNVERIFIED).** A `needs:construction-suspend:{uid}`
   decision `ok=1` while a CB job is pending unsuspended and no sane
   citizen is idle, with the flag reading set on re-read.
2. **Re-suspension fires (UNVERIFIED — the VG-35 core).** The
   suspended dwarf takes a NEW suspendable long job at the created
   boundary; a second `needs:construction-suspend:{uid}` `ok=1`
   fires for the new job id; the construction map holds both jobs
   (`Planner.status().construction_suspended_jobs` counts jobs,
   not units, since VG-35).
3. **Construction completes (UNVERIFIED).** The workshop reaches
   stage 1+ / "(built)", no second workshop placed while one is
   pending (`build_workshop` pending guard — note it does NOT
   trigger on a *suspended* pending job, so §4 holds the loop
   through the forbid phase).
4. **Resume-all (UNVERIFIED).** One `needs:construction-resume:{uid}`
   decision `ok=1` per suspended job id once construction clears;
   the map empties; no suspended job is lost (a prune event for a
   map job is recorded as data under §6, not silently dropped).
5. **1e3 half, forbid phase (UNVERIFIED).** `construction_suspended`
   event + 1e3 blocked decision within one planner tick of the
   flag appearing; after unforbid, a 1e3 resume decision `ok=1`
   with the flag reading clear on re-read.
6. **NOT APPLICABLE on S1 — the gather gate.** INTEGRATION-VG35.md
   bar item 5 ("no NEW `designate_gather` while the construction
   is pending and the sole sane worker") cannot be tested here:
   the gate is scoped to sole-citizen forts and S1 has 7 sane
   citizens. `designate_gather` decisions during the window are
   recorded as data (§6 pool-refill watch), never counted as a
   bar failure.
7. **Watch item — hunger/drink lines.** Rule 1e still fires at
   hunger 30,000 while the construction runs; the eat suspend
   wins a same-tick double suspend. No bar, just a check that
   the construction window does not starve a need.

## 4. Exact sequence (coordinator's serialized live turn)

The loop is rule-only; every mutation below is a coordinator POST
or a loop decision. No track agent mutates game state directly.

**Phase 0 — precondition (BLOCKED now).** Stone or wood > 0 in
stocks. Then the coordinator HOLDS the loop before the tick that
would place a workshop on its own (the drink-critical still rule
already tries every tick — decisions 21/25, `ok=0` for no
material — and will place a still the first tick material
exists). While held: fresh census probe of loose ground items in
the fort area; pick a free, reachable 3x3 site with exactly one
loose item lying on it (VG-35b proof vehicle: ARMOR #2865 at
(66,94,50), site anchor [65,92,50], on Udibendok — S1 needs its
own census; coordinates do not transfer). Record baselines (§8).
Vehicle: a **still** (the fort's actual need; the craftsdwarf
relief rule needs a deeply-unmet craft need, which S1 does not
show — attention is drink/food only). One workshop only.

**Phase 1 — forbid hold (timing control).** Coordinator POSTs
`set_item_forbidden` on the site item (`ok=1`, flag read back),
then POSTs `build_workshop` still at the site (short
`build_timeout`). Resume the loop. Expected: the game suspends
the CB job when the builder cannot clear the forbidden item;
the diagnoser journals `construction_suspended` and 1e3 logs the
blocked decision within one planner tick (bar 5, first half).
While the CB is suspended, 1e2 correctly stays silent (pending
excludes suspended jobs) and the loop is watched, not held — but
no second `build_workshop` may be ordered in this phase (the
pending guard does not trigger on a suspended job).

**Phase 2 — arrange the 1e2 window (before opening it).** While
the CB is suspended, get all 7 sane citizens onto suspendable
long jobs: the planner's own `designate_gather` does this (it
already fires every tick for food — decisions 18/20/22/23/26,
all `ok=1`). Verify from a fresh snapshot that **no sane citizen
is idle** and at least one is on GatherPlants/PickupEquipment.
If a citizen is idle, the window is not open — 1e2 stays silent
by design and an idle dwarf would take the CB at the next
boundary. Do not open the window until the snapshot shows zero
idle sane citizens. (This is the fragile step on a 7-citizen
fort; §6.)

**Phase 3 — open the window.** Coordinator POSTs
`set_item_forbidden` with `enable=false` on the site item
(`ok=1`, flag read back). Next planner tick: the reachability
probe reads the centre reachable and 1e3 resumes (`resume_job`
`ok=1`, flag clear on re-read — bar 5, second half). The CB is
pending unsuspended; with zero idle sane citizens, 1e2's suspend
branch fires (up to 2 survival slots that tick — bar 1). The
freed dwarf goes idle; at the next game boundary he takes the
CB (construction proceeds — bar 3, first-suspend path) or a NEW
long job (bar 2: 1e2 re-suspends it next tick, map holds both).
Per-tick watch: read the CB job's `suspend` flag, the map, and
the jobs list from the snapshot every poll — the journal cannot
show a clearance (the diagnoser journals a suspension once and
never its clearance; audit §1 path 11).

**Phase 4 — close.** When the workshop reaches stage 1+ and no
CB job remains, 1e2's resume branch fires one `resume_job`
`ok=1` per suspended job (bar 4). Verify: map empty, every
suspended job id reappears or completes, no stray forbid on the
site item (`forbid=false` on re-read), no second workshop.
Evaluate by journal id (§8).

## 5. What differs from attempt 4

- **Fort:** Udibendok was a 6-citizen fort with a tantruming
  dwarf (Minkot, stress cat 0); S1 is a fresh 7-citizen fort,
  0 deaths, no tantrum evidence in the journal (no `job_stuck`,
  no cancel events; see §7). Attempt 4's vanish mechanism —
  tantrum cancel, 5/5 suspended jobs vanished
  (#5774, #5844, #6036, #14724, #14727) — is not expected here.
  If a suspended job vanishes on S1 anyway, that is NEW data
  (a non-tantrum vanish mechanism), not a repeat.
- **"Able":** attempt 4 set up a *sole* able dwarf (Minkot,
  CARPENTER held, MASON off Alath) on the VG-33 labor premise.
  VG-55 refuted that premise live: any idle dwarf takes a CB
  job, so "able" is any sane citizen. There is no sole-able
  setup to build on S1, and none is needed — but the flip side
  is the 1e2 window needs *zero* idle sane citizens out of 7,
  not 1 out of 1.
- **Gather gate:** attempt 4's fort had the gate engaged (sole
  sane citizen). On S1 it never engages (§2) — the pool-refill
  question is live, not gated. See §6.
- **Trigger:** attempts 1–4 relied on the relief rule placing a
  workshop at whatever tick it chose. This attempt controls the
  timing with the VG-35b forbid hold (Phase 1): the CB exists,
  is suspended, and the dwarves are arranged *before* the 1e2
  window opens. The forbid is setup control, not the mechanism
  under test — the bar is still the 1e2 chain after the
  unforbid+resume.
- **Setup validity:** attempt 3's precondition was voided live
  when the game suspended #5953 itself (audit §2.3). Here a
  game-suspension is *expected* (the forbid hold) and is the
  1e3 half of the bar — but a CB reading suspended at placement
  *before* the forbid (i.e. suspended for another reason) still
  aborts the attempt as INVALID (§6).

## 6. What could still go wrong

- **No material (CURRENT BLOCKER, §7).** Wood 0, stone 0; the
  still rule fails every tick; dig fails (decisions 19/24
  `ok=0`, 17 deferred). The dig watch is the upstream unblocker
  — this track owns no dig fix.
- **Idle dwarves (likeliest no-test).** Last snapshot: 3 of 7
  idle (Kol, Dîshmab, Lorbam), 3 gathering, 1 sleeping. Any idle
  sane citizen means 1e2 stays silent and the CB is taken
  directly — the workshop completes but VG-35 is untested.
  That is a **no-test outcome, not a bar failure**. Mitigation
  is Phase 2 only; there is no code lever to force busyness.
- **First freed dwarf takes the CB.** The common case: suspend
  fires (bar 1), the dwarf takes the CB, the workshop builds,
  resume-all fires — bars 1/3/4 pass with bar 2 (re-suspension)
  unexercised. That is a **partial pass**: the bar needs the
  new-long-job branch for bar 2, so the attempt would need
  another run.
- **Pool refill (the VG-35 honest limit, live on S1).** The
  planner keeps designating gather while the construction is
  pending (gate does not engage), and the game keeps creating
  PickupEquipment jobs the planner cannot refuse. Each suspend
  removes one job from the pool, but only 2 survival slots per
  tick drain it. If the sequence spins — suspend, new
  PickupEquipment, suspend, new PickupEquipment, … with no
  construction taken across many boundaries — that is the
  re-creation reading (INTEGRATION-VG35.md bar 5b): note job ids
  and positions (same pos as the suspended job's gear means
  re-creation; a new pos means the next chain link). That
  outcome files a new gap; it does not re-run this one.
- **Tantrum cancel (not expected, watched).** The snapshot
  lists all 7 citizens "Very tired; wounded (1 wound)" — see
  §7. If stress/tantrums appear mid-attempt, a suspended job
  may vanish by tantrum cancel exactly as in attempt 4; the
  run then records the prune as data and aborts as INVALID
  under the audit §4.1 rules (a pruned-before-resume run
  proves nothing about resume-all).
- **1e3 centre-vs-tile shape.** If the unforbid lands after a
  tick's probe already read reachable, 1e3 may resume while
  the item is still forbidden and the game re-suspends
  (VG-35b proof, event 3349). Not a defect, but it muddies the
  window timing — mitigate by unforbidding between ticks and
  verifying the flag per poll (§4 Phase 3).
- **Need-job interference.** Drink is 0 in stocks (P1
  attention); the embark's 60 drink sits in the wagon and
  stocks exclude wagon contents by design. If the wagon does
  not unload, a thirst crisis mid-window triggers need jobs
  (Drink is never suspended; Eat suspends via rule 1e and wins
  a same-tick double suspend). Precondition: drink > 0 in
  stocks, or the attempt notes the interaction explicitly.
- **Invalid-setup aborts (audit §4.1, adapted).** Abort as
  INVALID, not a failed bar, if: (a) the CB reads suspended at
  placement before the forbid; (b) a suspended job is pruned
  before resuming; (c) the CB job is cancelled by the game
  (tantrum or otherwise) before any suspend fires.

## 7. S1 live state (read-only verification, 2026-12-02 ~16:35 UTC)

Verified by read-only sqlite reads on
`~/.config/df-agent-harness-scratch-s1/journal.db` (`mode=ro`)
and read-only GETs on `/v1/snapshot` (daemon port 8766). No game
mutation, no daemon restart, no config change by this track
(SSH sessions logged in `~/urist/HAL-activity.log`).

- Game tick ~62010, date 1050-02-23, paused True, focus
  dwarfmode/Default. Daemon ticking steadily (~51 s mean cycle
  per the brief; decisions 24 at tick 53599, 26 at tick 62010
  during this check).
- Decisions max id 26, daemon_events max id 36, **zero**
  `construction_suspended` rows ever. No `resume_job` or
  `suspend_job` decisions yet; no `job_stuck` events.
- Stocks: drink 0, food 63, wood 0, stone 0, brewable plants 40,
  empty barrels 0. Food 0 → 63 since embark (gather works);
  drink 0 is expected until the wagon unloads.
- Citizens: 7 alive, 0 deaths (`deaths_backfilled`: "0 deaths
  backfilled"). No buildings, no CB jobs. Jobs: 1 active
  (Sleep). Last snapshot: 3 gathering, 3 idle, 1 sleeping.
- Recent decisions: gather `ok=1` (18/20/22/23/26); build a
  still `ok=0` ×3 (14/21/25 — "no
  accessible material for a still workshop (needs 1 stone
  (boulder) or 1 wood (log)) — dig stone first"); dig down for
  stone `ok=0` ×2 (19/24 — "designation set (1 tiles) but no Dig
  job appeared at their tiles within 60.0s of unpausing") and
  deferred ×1 (17).
- **Open question — "wounded (1 wound)" on all 7.** The snapshot
  lists every citizen "Very tired; wounded (1 wound)". The
  brief's ~16:02 UTC check said 0 wounded. No deaths, no
  `job_stuck`, no combat/cancel evidence in the journal — the
  likeliest reading is old pre-embark scars counted by
  `units.lua` `wound_count` (body.wounds includes healed scars),
  not fresh injuries. Not verified: a read-only wound-detail
  probe would settle it (wound ages / healed flags). Flagged
  for the coordinator, not a blocker — but if the wounds are
  fresh, the "calm fort" premise in §5 needs revisiting before
  the run.
- **Benign artifact — event 7 `daemon_error`.** "ghost seed
  failed: [Errno 2] No such file or directory:
  '.../events.jsonl'" — the fresh fort has no events file yet;
  ghost seeding needs one. Startup-only, not a blocker.

## 8. Evaluation method

By journal `id` (or wall-time `at`), never by tick range alone —
`journal.db` is append-only across rewinds (audit §1, §2.4).
Baselines to record at attempt start (values below are the
pre-baseline at design time, 2026-12-02 ~16:35 UTC): decisions
max id 26, daemon_events max id 36, game tick ~62010. The
evaluation counts only rows with `id` greater than the baseline
and quotes the decision/event ids for every bar item.

## 9. Live-proof checklist (for the coordinator's run)

- [ ] Phase 0: stone or wood > 0 in stocks; loop held; baselines
      recorded; site + loose item censused (item id, pos, site
      anchor).
- [ ] Phase 1: forbid `ok=1`; build placed; `construction_suspended`
      event + 1e3 blocked decision within one planner tick
      (ids: ______).
- [ ] Phase 2: snapshot shows zero idle sane citizens (ids/names:
      ______).
- [ ] Phase 3: unforbid `ok=1`; 1e3 resume decision `ok=1`
      (id: ______); flag clear on re-read; 1e2 suspend `ok=1`
      (id: ______); re-suspension `ok=1` (id: ______), map holds
      both jobs.
- [ ] Phase 4: workshop stage 1+ ("(built)"); resume-all decisions
      `ok=1` (ids: ______); map empty; no stray forbid; no second
      workshop.
- [ ] Journal evaluation by id (§8) written to the coordinator log
      with the gap-register VG-35 row updated (OPEN → CLOSED with
      proof cited, or the outcome + next step if any bar item
      fails or the run aborts as INVALID).
