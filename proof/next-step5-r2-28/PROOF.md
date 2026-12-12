# PROOF — R2-28 skill event pre-fetch (next-step5)

Branch `track/next-step5` off main `a66717f`. VM only; main fort
Zokunthob (:99/5000/8766, paused awaiting Mikey) never touched —
ports still listening after teardown, only X99 in /tmp/.X11-unix.
Clean-machine clone untouched. No merge/push/deploy.

Row choice: remaining named rows were R2-28 deviation/reflection/
prefetch, R2-30 (battle staging), R2-31 (design pass), R2-32
(meeting-screen staging), R2-6/R2-35 (multi-hour serial
benchmarks). R2-28's event pre-fetch is the smallest tractable
slice with a clean live bar: HARNESS_ROLE §6.2 step 4 defines
offering "on demand and pre-fetched on relevant events"; the
on-demand half landed in next-step4. R2-28 stays OPEN after this:
automatic deviation detection, reflection/dreaming, and folding
pre-fetched skills into attention briefings remain.

## What landed

- `skills.prefetch_for_event(state_dir, event_kind)` — promoted
  skills whose capture declared that event kind relevant.
  Relevance is declared, never guessed from reason text: the
  candidate payload gains an optional `events` list, validated
  against the briefing kinds (`briefings.BRIEFINGS` — the kinds
  attention items carry; a tag outside that set could never
  pre-fetch, so it is refused at capture, as are duplicates,
  non-strings, and >20 entries). Candidates are never
  pre-fetched: one success is not offered unasked. Records
  captured before event tags existed load with `events: []`
  (never pre-fetched); a stored record with a dead tag fails
  loudly on load like every other inconsistency.
- Route: `GET /v1/skills?event=<kind>` returns
  `{skills, count, event}`; unknown/blank kind 400 (never a
  silent empty that reads as "no skill fits"),
  `event` + `status=candidate` 400, `event` + `status=skill`
  allowed. Nothing is injected into briefings/snapshot yet.
- Docs: SKILLS.md rules/routes/remainder, HARNESS_ROLE §2.8.
- Tests: `tests/test_skills.py` +2 store tests (promoted-only
  offering, untagged never offered, unknown kind refused;
  malformed-events table incl. stored dead tag) and route legs
  (candidate pre-fetch empty, promoted pre-fetch hit, other
  event empty, bad combos 400).

## Live proof — scratch :98 / RPC 5001 / daemon 8770

Stack recorded (`scratch/next-step5-r2-28/stack.json` in the
main checkout: daemon 23014, DF 22978, Xvfb 22964), daemon
loop-paused, save `r228b-clean` copied from saves-clean.
Probe: `probe.py` in this folder; results in
`scratch/next-step5-r2-28/results.json` (main checkout).

- Loaded paused: 125-04-01, tick 101323, citizens 7, drink 38.
- First success, real mechanics: Carpenters #7, barrel jobs 0;
  `queue_job make_barrel` → 200 ok, job 87; metric read back
  from the game job list: 1. Candidate captured with
  `events: ["low_drink"]` → 201.
- Candidate stage: `GET /v1/skills?event=low_drink` → 200,
  count 0 (not offered unasked). Same success re-recorded → 400.
- Game advanced to tick 101438, sequence re-run (job 88, metric
  1→2), second success → promoted, 2 successes.
- Promoted stage: `?event=low_drink` → 200, count 1, event
  echoed, `queue-barrel-job` with verbatim sequence params and
  both successes; `?event=invasion` → 200, count 0.
- Malformed legs live: `?event=bogus_kind`, `?event=`, and
  `?event=low_drink&status=candidate` all 400; capture with
  `events: ["bogus"]` 400; duplicate candidate 409;
  failed-retest candidate dropped (GET 404). On-disk store holds
  only the promoted skill, `events: ["low_drink"]`.

Teardown: `teardown_scratch.py teardown` rc 0 (daemon 23014
SIGTERM graceful, DF 22978 SIGKILLed, Xvfb 22964 SIGTERM; stack
DOWN, ports free), `check` rc 0. Main 5000/8766 still listening,
only X99 in /tmp/.X11-unix.

## Verification

- Focused: test_skills + test_documented_routes 11 passed.
- Full offline suite (exact AGENTS.md invocation): 8524 passed, 2 skipped, 13 deselected, 1941 subtests, + 8 known worktree install-supervisor failures (test_install_supervisor.py 10 passed in main checkout).
- Ruff: clean (`ruff check src/ tests/ proof/next-step5-r2-28/`).
- Pre-push self-review gate: full diff re-read as critic —
  untrusted-input validation (events list: type/kind/duplicates/
  length, stored dead tag, query combos), error paths (400,
  never 500, no silent empty for unknown kinds), offline tests
  for the new route behaviour. Findings: one docstring wrap in
  routes_skills (fixed); no other issues.
