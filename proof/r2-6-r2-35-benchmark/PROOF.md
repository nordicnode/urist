# r2-6-r2-35-benchmark — proof

Track: R2-6 + R2-35 benchmark rows. Branch
`track/r2-6-r2-35-benchmark` off main `875b7b5`. VM only; live
fort (5000/8766) untouched throughout.

**Verdict: NOT CLOSED (either row).** Remainder after this track:
R2-6 two-year headline suite (12 runs x 672d) and the S1-S5
matrix legs; R2-35 model-driven multi-day / siege-through
benchmark. What this track adds: the first scored multi-day
(season-tier, 84d) anchor baseline beyond the 1-day smoke runs,
plus general fixes for blockers found live trying to run it.
Register stays IN PROGRESS (R2-6) / OPEN (R2-35) with the
remainder refined — a scripted baseline is not a model
benchmark and no siege was reached in 84 spring days.

## Blockers found live and fixed generally

1. **Scratch-targeted eval would hijack the live fort.**
   `eval_run run/baselines --daemon-url <scratch>` still called
   `_reload_anchor()`: restore into the MAIN DF tree, write the
   live reload-request, `systemctl restart
   urist-df-main.service`. Fix: `_prepare_anchor` — live target
   (exact 8766 + S2 token pair) uses the supervisor protocol;
   any other target only verifies the pristine S0 anchor is
   already loaded/paused on that daemon and refuses otherwise.
   Also `REQUEST_FILE` pointed at the dead
   `~/.config/df-agent-harness/reload-request` (live is
   `df-agent-harness-scratch-s2/`), and store/events scoring
   defaulted to the live fort's files — now derived from
   `--state-dir` when given. Manifest model attribution now
   passes through (scripted was recorded as the log's default
   deepseek model). Worktree `.venv` hardcode fixed (fall back
   to the running interpreter). `baselines --tier` added
   (was hardcoded day/1d). Plan estimate 97 -> 152.7 s/day
   (7-day pilot pace, SCOPE.md).
2. **Driver snapshots frozen under a paused loop.** Per-tick
   `GET /v1/snapshot` served the daemon's cached peek, which
   only refreshes on planner ticks; with the loop paused for a
   driver run the snapshot tick never advanced (live: tick
   101323 on every snapshot while the clock advanced past
   102700), so a run could never reach its end tick. Fix:
   driver requests `?fresh=1` for snap0 and every decision
   tick. Cost measured: ~10-23 s collect on the young fort
   under live-fort CPU contention.
3. **Scripted baseline could never start S0.** Suggestion
   parse only ran `run the X task` / `query unit N`; the S0
   opening suggestion is an explicit build
   (`build_workshop kind=still at 97, 104, 175`), so scripted
   idled every tick (live: 26 idle ticks, 0 actions — a noop
   in disguise). Fix: parse explicit primary actions with all
   required params named (`build_workshop kind=.. at x,y,z`,
   `create_stockpile category=.. at x,y,z`,
   `build_farm_plot at x,y,z` -> x/y/z kwargs; pos transport
   failure observed live and fixed). No-site / prose /
   malformed shapes still return None; subordinate
   "Only then run the brew task" still never runs.

## Live run (scratch :183 / RPC 5083 / HTTP 8813)

Pristine S0 `region2-00125-04-01` (tick 101323, 125-04-01,
7 citizens, drink 38), parked poller, loop paused, diary off.
`eval_run.py baselines --kind scripted --tier season
--allow-live --daemon-url http://127.0.0.1:8813 --state-dir
scratch/r2-6-r2-35/state --db scratch/r2-6-r2-35/scores.db`.
Anchor verified in place, no supervisor reload. Early ticks:
still #8 built (97,104,175), brew x2 completed, food
stockpile #9, farm plot built (alternative site after
occupancy refusal). Completed: run_end day complete tick 202509 (end 202123),
84.32 days lasted, 165 decision ticks, 40 actions taken,
124 idle, wall 4560 s (54.3 s/day at window 600; window is
recorded in run_start — model tiers keep protocol 150).
Manifest (logs/eval-baseline-scripted-season-S0-20261214-
103248.jsonl.manifest.json, gitignored log): model scripted,
tier season, validity valid (reached planned duration),
v1 87.5 (survival/lives/wealth/threats 100, needs 75,
growth 60, competence 0), milestone first migrant wave
(7 -> 16 citizens), wealth 5418 -> 11068, drink 38 -> 19,
food 32 -> 2 (critical at end), 35 failed actions of which
33 repeated — the late suggestion looped `task:cook` with
no kitchen ("no kitchen workshop exists" x33): the
assembler suggests cook without naming the kitchen build,
and scripted has no failure memory. Recorded in scratch
scores.db (not the live leaderboard). Store supplied but
store_covered=false (no in-window rows; deaths from log
population trace) — needs dimension is the neutral-assumed
75, not measured. Periodic quicksaves verdict ok every
7 days (dated backups 04-08 .. 07-01) once state-dir +
df_dir were right.

Aborted attempts (disclosed): (a) pre-fix scripted idled
26 ticks on frozen snapshot — killed; (b) stockpile
suggestion unparsed, idle — killed, parse extended;
(c) build_farm_plot pos-kwarg transport failure x4 — killed,
kwargs fixed; (d) window-150 season at day 13.1 lost to a
VM replacement (all stacks died incl. live supervisor
inactive — coordinator's recovery, not touched here) with
no quicksave backup because eval never passed --state-dir
to the driver — fixed; (e) bringup decider "rules" invalid
-> daemon config fallback defaults (df_dir dropped, poller
unparked) — bringup fixed to "rule", restarted pristine.
Each restart from pristine S0, fresh state dir.

## Suite / ruff

Offline suite exact AGENTS invocation: 9233 passed, 2 skipped,
13 deselected, 1973 subtests (596 s, under benchmark+live CPU
contention). One edit landed mid-suite (farm-plot kwargs +
its test); focused rerun after: 114 passed. Ruff clean on
changed files. SELF-REVIEW.md in this dir.

## Teardown

`teardown_scratch.py teardown --stack
scratch/r2-6-r2-35/stack.json` (copy in this dir): daemon
6104 SIGTERM graceful, DF 6046 SIGKILLed (cwd/display
verified), Xvfb 6032 SIGTERM; stack DOWN, `check` rc=0,
ports 5083/8813 free. Earlier aborted stacks torn down the
same way each time.
