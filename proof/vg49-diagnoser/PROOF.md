# PROOF — vg49-diagnoser (VG-49 / LP-26 mechanism, offline)

Branch: `track/vg49-diagnoser`, base main `8ca47ef`. Worktree:
`~/workspace/df-agent-harness-worktrees/vg49-diagnoser`.
OFFLINE ONLY: no DF, no daemon, no RPC. Scratch slot was busy
(wells) and main fort Zokunthob (:99/5000/8766) untouched — this
track never started a scratch stack, so no teardown applies.
Do NOT merge/push — coordinator gates.

## Mechanism verdict

**Game mechanics, not harness labor candidacy and not the
job-claim path.** A sane category-0 dwarf (stress ~100000) is
breakdown-cycling: tantrum / depression / obliviousness bouts
cancel any job he holds and he takes no work between bouts,
until a bout tips him into permanent insanity (melancholy /
raving / berserk), after which he takes no jobs at all. This
was established by the first VG-49 track
(`docs/integrations/INTEGRATION-VG49.md`, merged `1628fe4`) and
re-verified here against current code + the archived journal:

- Wiki (DF wiki export, `dfq.py page Stress / mental-breakdown /
  Insanity`): only when short- and long-term stress are both
  high is a dwarf prone to emotional breakdowns; each breakdown
  type "will cancel any job they may be doing at the moment";
  repeated bouts end in melancholy/berserk/raving; insane
  dwarves are "unable to sleep, eat, drink, follow orders or
  perform any job" and insanity is permanent. Long-term stress
  falls at most 43,564/year under ideal conditions — recovery
  from harrowed is ~1.7+ in-game years.
- Live case (gap register VG-49/LP-26): Logem, sole citizen,
  stress 100000 category 0, sane, idle and mobile, holding
  CARPENTER/STONE_CRAFT/COOK/HERBALIST/BREWER/PLANT, claimed
  ZERO work jobs in 68k+ ticks (325222→393581); MakeCrafts
  #5982 unassigned 12,541+ ticks, constructions
  #5953/#5977/#5983 14,132 ticks, 164 GatherPlants unassigned;
  need jobs still fired (Sleep, Drink2). Pathing refuted live:
  `canWalkBetween` from (95,84,176) to workshops #22–#25 TRUE.
  Run ended in melancholy — the wiki endpoint.
- Harness candidacy is NOT the cause: `stress.rank_candidates`
  excludes category-0/insane citizens only from being *given
  new* labors; it never strips held labors, and the LP-26
  relief exception deliberately toggles STONE_CRAFT/COOK (and
  construction labors) ONTO the breaking dwarf
  (`stress_relief.py`, STRESS.md §2.5). Logem held every labor
  the stuck jobs needed. Job claiming is game-side: `queue_job`
  creates the job (postconditions passed, decisions 2481/2489);
  the game assigns it, and it never assigned him.
- Breakdowns carry no job token (runtime fixture job_types has
  no Tantrum/Depression/Oblivious/Wander), so a breaking-down
  dwarf reads `idle: true, job: null` (`units.lua:236`
  `idle = cur == nil`) — indistinguishable from available-idle
  except via stress category / mood. That missing signal is
  why the diagnoser originally said "most likely unreachable
  (no path)" (journal 15751 in the Logem-era journal).

## Diagnoser: already fixed, one residual hole fixed here

The main misattribution was fixed in `1628fe4` (breaking_point
cause, checked before not_taken; reachable set; category-1
named not blamed) and hardened since (LP-5 patient shape,
probed-only not_taken, probe origins exclude insane/breaking
holders, daemon wiring of reachable/probed). Archived S2
journal (`~/workspace/urist-retired-morulethad-2026-12-11/
state-s2/journal.db`, read-only) shows it working live on
Mörulethad: 58 job_stuck rows name breaking/insane holders
(e.g. ids 11596–11604, Edëm/Nil category 0, MakeCrafts/
PlantSeeds unassigned 3,122 ticks — dwarf-side verdict, no
path claim). Note: that archive is the Mörulethad S2 journal,
not Logem's fort (Logem appears only inside "Logemabras");
its unit_history is pruned to 1 row, so journal rows are the
evidence.

Residual hole found + fixed in this track: the `suspended`
cause fires before breaking_point and never looked at dwarf
state. On an all-blocked fort a suspended GatherPlants read
"resume it" (futile) and a suspended construction asserted
"usually 'Could not find path': no dwarf can reach the site"
— the VG-49 misattribution with a flag on it. It is the
dominant shape in the archive: 3,565 of 4,168 job_stuck rows
are `suspended`, 3,048 of them GatherPlants (93 distinct jobs,
re-reported across restarts).

Fix (`suspended_job.py`, `_all_blocked`): when every dwarf who
could take the job is blocked from work (breaking/insane/
patient-resting, idle or self-care — same positive-evidence
rule as breaking_point; pool = labor holders, else all
citizens), the verdict keeps cause `suspended` (the flag is
real; VG-35b tracking and suppression eligibility unchanged)
but names the blocked dwarves, says resuming alone will not
get it worked, and a construction drops the path assertion.
An able or unknown citizen in the pool keeps the plain
wording byte-for-byte.

## What relief lever can actually execute

- **Sole category-0 dwarf: none that relieves.** Craft/meal/
  slab/construction all need a dwarf to claim a work job —
  the exact thing breakdown-cycling prevents. Harness-side
  preconditions execute (labor_toggle, workshop placement,
  queue_job creation, meeting-area zone — a zone is abstract,
  no construction job), but none satisfies a need: craft
  relief is maker-only, meal relief needs an eater who eats,
  Socialize needs another dwarf, PrayOrMeditate has no temple
  route. LP-26 bars on such a fort can only ever pass their
  harness halves (INTEGRATION-VG49 §4 re-spec stands).
- **Category-1 (highly stressed, still sane): the executable
  lever is prevention.** He still works, so craft/meal/
  meeting-area relief can land — the early-warning item +
  category-1 meeting-area rule (STRESS.md §2.4/2.4b) exist
  for exactly this window (Fikod: category 1 for a week
  before raving).
- **Multi-dwarf fort: other dwarves execute.** Meal (cook ≠
  eater) and slab chain run on able dwarves; craft does not
  transfer (maker-only — archived journal decisions 3562–3587:
  crafts completed by another dwarf while Edëm's CraftObject
  focus fell −181640→−182095; the futility block now stops
  re-queueing). Removing the breaking dwarf from frustrating
  work early (`rank_candidates`, dig gate) is the driver-level
  lever.

## Verification (offline part of the uniform bar)

- `tests/test_suspended_job.py`: 156 passed (7 new
  `TestDiagnoseSuspendedBreaking` tests, fixtures grounded in
  Logem's live-observed values: id 5073, stress 100000/0,
  mood none, held labors; able-holder, unknown-holder,
  no-citizen and busy-breaking regressions keep plain
  wording).
- Full offline suite (exact AGENTS.md invocation, worktree):
  8356 passed, 2 skipped, 13 deselected, 1922 subtests, 8
  failed — all 8 are `test_install_supervisor`
  TestInstallSupervisorStep2, the known worktree-environment
  failures (verified: same 8 pass in the main checkout;
  HANDOVER records the same 8 on clean bases in worktrees).
  No other failures. (First suite run was lost to a runtime
  restart with no confirmed result; re-run from scratch is
  the result quoted.)
- `ruff check src tests scripts`: clean.
- Pre-push self-review (full diff re-read as critic): one
  wording overclaim found + fixed ("every dwarf who could
  take it" → "no dwarf who could take it as things stand" —
  an able non-holder could be toggled, same pool semantics
  as the breaking_point branch); malformed-input behaviour
  unchanged (`_all_blocked` only reads already-validated
  job/state through the module's defensive accessors;
  unknown citizens never count as blocked); cause, VG-35b
  fields and suppression eligibility untouched; plain
  wording byte-identical when nobody is blocked (pinned by
  able/unknown/no-citizen/busy tests + pre-existing suite).

## Live bar still owed (coordinator, scratch slot)

1. On a fort with a category-0/insane sole-or-all-blocked
   workforce and a suspended job (GatherPlants or
   ConstructBuilding), the journal `job_stuck` /
   `construction_suspended` row names the blocked dwarf(s)
   and contains no "Could not find path" / "no dwarf can
   reach" claim; quote row ids.
2. Regression: on an able-dwarf fort a suspended construction
   still reads the plain path wording, and a stuck job with
   an able idle holder still diagnoses not_taken only when
   probed no-path.
3. VG-49/LP-26 game halves remain as re-specified in
   INTEGRATION-VG49 §4/§7: claim+craft / kitchen+meals+focus
   on an able-dwarf proof vehicle (category ≥2, deeply unmet
   need), never on a category-0 sole-citizen fort. Gap
   register VG-49/LP-26 stay OPEN until that lands; THR-E
   items 1–2 likewise need a fort with a working dwarf.
