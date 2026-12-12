# PROOF — R2-28 skill library first slice (next-step4)

Branch `track/next-step4` off main `899d078`. VM only; main fort
Zokunthob (:99/5000/8766, loop_paused) never touched — read-only
health check only, both ports still listening after teardown.
Clean-machine clone untouched. No merge/push/deploy.

Row choice: remaining rows were R2-28/30/31/32 (design),
R2-6/R2-35 (multi-hour serial benchmarks), THR (opportunistic —
main fort paused, no new deferred ticks to observe), and the
diary-blocked rows. R2-28's skill-library half is the smallest
tractable slice with a clean live bar: HARNESS_ROLE §6.2 defines
capture (candidate with preconditions, verification check,
evidence, verbatim reason), promotion only after a second live
verified success, failed candidates dropped, offering on demand
as an option with evidence. R2-30 needs staging a real battle,
R2-31 needs a design pass, R2-32 needs meeting-screen staging.
R2-28 stays OPEN after this: automatic deviation detection,
reflection/dreaming, and event pre-fetch remain.

## What landed

- `src/dfagent_harness/skills.py` — the store and its rules.
  `record_candidate` / `record_success` / `record_failure` /
  `list_skills` / `get_skill` over `<state_dir>/skills.json`
  (atomic temp+rename; missing file = empty library; corrupt or
  inconsistent file fails loudly by name, including a
  hand-promoted skill with one success). Sequences must name
  real catalog actions with only their real parameters
  (required ones present) — a stored skill can never name an
  action the harness does not have. Evidence carries fort,
  tick range, and the verification metric's before/after read
  from the game; non-improving "success" evidence and improving
  "failure" evidence are refused. Promotion needs a second
  distinct (fort, tick_start) success; the same success counted
  twice is refused. A failed re-test drops a candidate; a
  promoted skill keeps the failure on its record.
- Routes (`server/routes_skills.py`, wired in handler):
  `GET /v1/skills` (`?status=candidate|skill`, other filters
  400), `GET /v1/skills/<name>`, `POST /v1/skills` (201, 409
  duplicate), `POST /v1/skills/<name>/success`,
  `POST /v1/skills/<name>/failure`. Malformed input is 400,
  unknown name 404, never 500. Nothing is injected into the
  snapshot — offering is on demand only.
- `docs/SKILLS.md` — rules, routes, and the named remainder;
  HARNESS_ROLE §2.8 skill-library bullet updated to match.
- Tests: `tests/test_skills.py` (6 tests: candidate→promotion,
  same-success refusal, drop vs keep-failure, duplicate/unknown,
  19-case malformed table, corrupt/inconsistent store, and the
  HTTP route legs incl. 400/404/409), documented-routes pins for
  the two new routes.

## Live proof — scratch :98 / RPC 5001 / daemon 8770

Stack recorded (`scratch/next-step4-r2-28/stack.json` in the
main checkout: daemon 17123, DF 17077, Xvfb 17063), daemon
loop-paused, save `r228-clean` copied from saves-clean.
Probe: `probe.py` in this folder; results in
`scratch/next-step4-r2-28/results.json` (main checkout).

- Loaded paused: 125-04-01, tick 101323, citizens 7, drink 38.
  `GET /v1/skills` → 200, count 0.
- First success, real mechanics: Carpenters #7, barrel jobs
  (reaction `MAKE WOODEN BARREL`) 0 before;
  `POST /v1/actions/queue_job {building_id:7, job:make_barrel,
  count:1}` → 200 ok, job 87; metric read back from the game
  job list: 1. `POST /v1/skills` with that evidence → 201,
  status candidate.
- Same success re-recorded → 400; `GET /v1/skills?status=skill`
  still count 0 (no promotion on one success).
- Different fort state: game advanced 20 s unpaused, re-paused
  at tick 101367, barrel jobs 1; sequence run again through the
  API → 200 ok, job 88; metric read back: 2.
  `POST .../success` → 200, status skill, 2 successes;
  `GET /v1/skills?status=skill` count 1, sequence params
  verbatim.
- Drop leg: a second candidate captured, then a failed re-test
  (live job count 2 → 2, nothing queued) → 200 dropped;
  `GET` on it → 404. The on-disk store holds only the promoted
  skill.
- Malformed legs live: unknown catalog action 400, duplicate
  candidate 409, non-improving success 400, bad status filter
  400.

Teardown: `teardown_scratch.py teardown` rc 0 (daemon 17123
SIGTERM graceful, DF 17077 SIGKILLed, Xvfb 17063 SIGTERM; stack
DOWN, ports free), `check` rc 0. Main 5000/8766 still listening,
only X99 in /tmp/.X11-unix.

## Verification

- Focused: test_skills + test_documented_routes 9 passed.
- Full offline suite (exact AGENTS.md invocation): 8522 passed, 2 skipped, 13 deselected, 1941 subtests, + 8 known worktree install-supervisor failures (test_install_supervisor.py 10 passed in main checkout).
- Ruff clean (`ruff check src/ tests/ proof/next-step4-r2-28/`).
- Pre-push self-review gate: full diff re-read as critic —
  untrusted-input validation (candidate/evidence/sequence
  params, store file), error paths (400/404/409, no 500s),
  offline tests for every new endpoint. Findings: unused
  `signal` import in probe (removed); no other issues.
