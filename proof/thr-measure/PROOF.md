# PROOF — THR-B/D/E measurement pass (2026-12-12)

Branch `track/thr-measure` from main `bf86d63`. VM only. No DF,
daemon, or scratch stack was started by this track (nothing to
record or tear down); the live Zokunthob fort (:99/5000/8766) was
inspected read-only (journal.db opened `mode=ro`, config.json
read) and never mutated, paused, or restarted. The archived
Mörulethad journal
(`~/.config/df-agent-harness-scratch-s2.retired-morulethad-20261211/journal.db`)
was read the same way. All numbers below are reproducible with
the new script:

```
.venv/bin/python scripts/throughput_measure.py \
  ~/.config/df-agent-harness-scratch-s2/journal.db \
  ~/.config/df-agent-harness-scratch-s2.retired-morulethad-20261211/journal.db
```

Samples as measured 2026-12-12 ~11:30 UTC (Zokunthob live and
still growing): Zokunthob 176 decisions / 77 planner-tick groups
(contiguous rows sharing year+game-tick), decider
llm:qwen4-35b-a3b 134 / rule 42; Mörulethad 4,964 decisions /
1,294 groups, rule 3,218 / deepseek-v4-flash 1,196 / hal 393 /
others 157. Grouping caveat: consecutive planner ticks on a
frozen game tick merge into one group (Mörulethad's 13
">3 executed" groups all span 6 min–6.6 h on one game tick —
frozen/reload repeats, not budget violations).

## Cost model (the §5 took_ms pass THR-A/B owed)

`took_ms` is act()/task time only; it excludes the postcondition
verification collect (planner.py: the clock stops before
`_verify_postcondition` / the batch collect).

Executed, median / p90 (ms):

| action | Zokunthob (qwen4 era) | Mörulethad |
|---|---|---|
| designate_gather | 1,792 / 2,243 (n=34) | 1,745 / 21,077 (n=324) |
| queue_job | 18,079 (n=1) | 10,205 / 34,418 (n=999) |
| manager_order_create | — | 3,217 / 22,228 (n=289) |
| resume_job | — | 4,055 / 30,096 (n=150) |
| labor_toggle | 12,967 / 28,935 (n=17) | 23,904 / 54,729 (n=106) |
| suspend_job | 6,463 / 11,515 (n=9) | 14,409 / 31,233 (n=82) |
| build_workshop | 29,915 / 37,131 (n=9) | 39,785 / 83,269 (n=19) |
| all non-task | 2,454 / 28,935 (n=82, mean 8,612) | 6,945 / 33,397 (n=2,199, mean 13,688) |
| task:* (waits for completion) | 54,144 / 131,761 (n=12, mean 68,934) | n=1 |
| failed task:* | 128,820 / 145,272 (n=39) | n=5 |

The old traced model (~1 s/action, ~3 s collect) is wrong by an
order of magnitude on the live loop: a typical executed action
costs ~2.5–7 s median, ~9–14 s mean, and a composed task costs
~1–2.5 min whether it lands or fails (failed task:cook median
133 s, n=21 on Zokunthob — the single biggest tick consumer).

Tick phase split (tick_timing; Zokunthob n=76, Mörulethad n=11 —
the instrumentation is new): Zokunthob total median 97,686 ms
(p90 227,974, mean 125,128) = collect 11,256 + pre_snapshot
2,131 + snapshot 7,824 + derive 10,515 + planner 52,320 + tail
~0 (medians). Mörulethad total median 188,899 (collect 35,867,
pre_snapshot 58,110, planner 62,914). The planner_interval is
30 s but the median tick body is ~98 s: the loop is tick-bound,
not interval-bound. planner_ms minus the same group's summed
took_ms: median residual 19,156 ms (Zokunthob) — model call
(qwen4 median 5,877 ms, p90 18,367, n=79) + verification
collect + decide, consistent with collect_timing took_ms median
11,438 ms (n=80; units.lua 6,588 + stocks.lua 4,131 dominate;
Mörulethad collect median 29,251 ms, n=15, probe_justice.lua
12,620). One batch collect per tick (step A) therefore saves
~11 s per extra verified action on Zokunthob vs per-action
verification — measured now, not traced.

Throughput as-is (Zokunthob): 96 executed / 145 attempts over
76 tick bodies averaging 125 s ≈ 36 executed/hour, 55
attempts/hour if ticks ran back-to-back; executed/group mean
1.25 of the cap 3, deferred/group mean 0.31. Mörulethad:
executed/group mean 1.71, deferred/group mean 0.84, 305/1,294
groups (24%) deferred anything. The budget cap is rarely the
binding constraint; tick-body cost (task waits + collect/
derive/probe overhead ~32 s of medians before the planner) is.

## THR-E (pending-work observability) — NOT closable yet

Register owed items (1) deferred counts match journal and
(2) deferred ages advance, previously blocked on zero deferred
rows (VG-49 single-citizen fort). That blocker is gone:
Zokunthob has 24 deferred rows in 13/77 groups (21 non-survival
budget, 3 survival budget); Mörulethad has 1,089 (660/429).
Deferred ages do advance in the data: successive deferred rows
of one goal_key are a median 6,066 game ticks apart on
Mörulethad (n=787 repeats, p90 49,154).

But bars (1)/(2) as written compare the rendered Work queue
section against the journal, and the rendered snapshot text is
not journaled — snapshot events carry only "tick N: T tokens"
(Zokunthob median 3,114 tokens, Mörulethad 11,402). Job ages
(P9) likewise live only in the rendered section / Store, not
the journal. So the count-match cannot be verified
retroactively from the journal alone, and this track did not
call GET /v1/snapshot on the live fort (read-only journal/
config inspection only). What this track fixed so the next
deferred tick closes it: deferred journal rows now carry
detail {age_ticks, effective_priority, budget} (all 1,113
existing deferred rows have detail NULL — measured
`with_age_detail=0` on both journals). Remaining for closure:
after deploy, one snapshot read on a tick with a deferred row,
counts/ages cross-checked against that tick's journal rows,
plus a blocked-job age read (bar 4 half).

## THR-B (per-domain budgets + aging + tiebreak) — NOT closable yet

Bar (1) non-survival slot fires while survival is full:
EVIDENCED live — 4 Zokunthob groups and 168 Mörulethad groups
executed >=2 survival + >=1 other in one group; 77 Mörulethad
groups executed an other-budget item while a survival item was
deferred. Bar (4) no tick >3 executed: Zokunthob 0/77 groups
over 3 (executed/group {0:11, 1:40, 2:22, 3:4}); Mörulethad's
13 over-3 groups are frozen-tick merges (see caveat), not
single ticks — but the journal cannot prove that split, which
is why tick_timing now journals planner_ticks + record counts.
Bar (2) aged P5 promoted: deferred-then-executed same-goal
rows exist (Mörulethad n=742, incl. 32 P5 and 271 P4; median
deferral-to-execution 12,030 game ticks), but effective
priority was never journaled, so promotion past a fresher item
is unprovable retroactively — fixed going forward by the
deferred detail above. Bar (3) P1 threat hold first: Zokunthob
has 0 threat rows; Mörulethad has 2 executed P1 threat rows
(ids 733, 4936) with no same-tick P1 non-threat ordering
evidence in the journal (batch rows journal in finish order).
Still blocked on a threat tick. Bar (5) Work queue ages
advancing: same snapshot-text limit as THR-E.

Aging sizing note: game ticks between planner groups median
3,194 (Zokunthob) / 3,095 (Mörulethad) against AGING_STEP_TICKS
=5, confirming the register's saturation limit — one deferral
floors any priority at effective P1; order among deferred
items is static-priority/domain, not wait time.

## THR-D (M1 driver cap 2 -> 6) — NOT closable, still blocked

No cap-6 M1 run exists and none was run here: diary writing is
off in the live config (diary_enabled=false) and the register
blocks M1 runs while it is off. Cap-2 baseline from the
2026-11-27 run logs (14 runs, 67 actions): 1.5–4.6
actions/minute on the non-transport-failure runs, ok rate
85.1% (57/67), queue_job 53/67 actions. Those logs predate
model_turn/model_call logging, so tokens/action and drop rate
have no baseline — the cap-6 run's own logs (usage is logged by
m1_driver) will be the first measurement, not a comparison.
Sizing from the live loop: qwen4 model call median 5.9 s;
driver-path actions have no postcondition collect, so 6
actions at the non-task executed mean (~9–14 s live-loop,
which includes waits the driver path may not) is an upper
bound, not the traced ~1 s/action the design assumed. Live
model_call_timing carries no token usage (detail keys:
duration/model/outcome/kind/leg/provider/response_id/times —
usage is discarded by the transport), so live-loop
tokens/action is unmeasurable until that is plumbed; named,
not fixed here.

## Instrumentation fixed in this track (with tests)

1. planner.py: deferred rows journal detail
   {age_ticks, effective_priority, budget}; the deferred record
   also carries effective_priority.
2. daemon.py: collect_timing/tick_timing journal the year-local
   game tick (event column + detail game_tick; all 87 existing
   timing rows across both journals had tick NULL);
   tick_timing also journals planner_ticks/decisions/executed/
   failed/deferred counts. Malformed tick/counts degrade to
   absent/None.
3. scripts/throughput_measure.py: the reproducible read-only
   measurement above (mode=ro, malformed detail counted).

Tests: tests/test_throughput_measure.py (4 tests: deferred
detail age/promotion across ticks, timing tick+counts incl.
malformed table, script on a synthetic journal incl. malformed
detail, percentile/summarize edges).

## Verification

- Targeted: test_throughput_measure + step_b + step_e +
  tick_collect_latency + pre_snapshot_latency — 78 passed,
  32 subtests.
- Full offline suite (exact AGENTS.md invocation): 8,369
  passed, 2 skipped, 13 deselected, 1,927 subtests; 8 failed,
  all `test_install_supervisor.py::TestInstallSupervisorStep2`
  (exit 7 vs expected). Proven pre-existing worktree-
  environmental, not this change: a pristine bf86d63 worktree
  fails the same 8 (the install preflight refuses in a
  worktree without the live save tree), and the same test
  passes in the main checkout.
- `ruff check src tests scripts`: clean.
- Self-review: deferred detail is additive JSON (readers parse
  detail as a dict or None; no schema change); timing changes
  are best-effort journaling inside the existing try/except;
  the script opens journals mode=ro and validates every
  numeric it reads. No live behaviour change beyond journal
  content. Live proof of the new journal fields is owed after
  deploy (first deferred row / tick_timing row on the live
  fort) — not claimed here.
- No scratch stack started; nothing to tear down. No merge,
  push, or deploy.
