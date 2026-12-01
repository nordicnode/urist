# INTEGRATION — throughput step D: M1 driver cap 2 → 6, drop logging, matching outcome feedback

Implements Option D from `action-throughput-design.md` §3 (design
§4 step 4), Mikey-approved 2026-11-30. Base: HEAD c074687
(origin/main, throughput steps E/A/B merged). Track branch:
`track/throughput-step-d`.

## What changed

All in `scripts/m1_driver.py` (plus tests), with one manifest
constant in `src/dfagent_harness/year_tier.py`. No daemon change,
no live-loop change, no planner change, no diary change. The
driver cap and the planner cap are independent constants; this
step touches only the driver.

### 1. Cap 2 → 6 (`m1_driver.py:92`)

`MAX_ACTIONS_PER_TICK = 2 → 6`. The design cited line 84; at HEAD
c074687 it was line 84 before this change (line 92 after the
added comment). The system prompt's "At most 2 actions per turn"
line (`m1_driver.py:116`, design cited line 108) now reads "At
most 6 actions per turn", and the query line's "2-action limit"
now reads "6-action limit" — the prompt and the constant agree,
and a test pins them together (below). The comment on the
constant states why 6 is affordable on this path: no
postcondition full collect (~1 s per action via HTTP → `act()`),
so 6 actions cost ~6 s inside a tick already dominated by model
latency + the 3 s snapshot collect.

### 2. Never silently drop (`m1_driver.py`, `run()`)

The old code sliced `real[:MAX_ACTIONS_PER_TICK]` in two places
with no trace of the dropped tail. Now `run()` splits once into
`executed` / `dropped` before the `model_turn` log, and:

- every dropped action gets its own `action_dropped` run-log
  record (`name`, `reason`, `params` — the same fields the
  executed actions log), so a dropped action is visible in
  `logs/m1-*.jsonl` and in a run-log review;
- the dropped count goes into `self.dropped_action_note`, a
  one-line note rendered into the next prompt's outcomes section
  by `_prompt` (formatted by `dropped_actions_note(count)`,
  which takes the cap from `MAX_ACTIONS_PER_TICK` so the note
  can never disagree with the enforced limit): "N actions were
  not executed (limit 6 per turn); re-propose the most important
  ones next turn." (Singular form for 1.)
- the `model_turn` record names only the executed actions
  (post-cap), as before — its meaning is unchanged, and the
  execute loop now iterates `executed` instead of re-slicing.

The drop path consumes only `parse_model_reply`-validated data
(action is a str, kwargs a dict, reason coerced to str), the
same validation the executed-action path below it relies on —
no new untrusted-input surface. The note is a one-shot: rendered
once, then cleared, so a later prompt never repeats a stale
drop. In guidance-off group D the whole outcomes section is
stripped, so the note is never shown there either (it stays set
but unread — group D runs log their drops in `action_dropped`
records only, which is the correct ablation behaviour).

### 3. Outcome feedback matches the cap (`m1_driver.py`, `_prompt`)

`last_action_results[-4:]` → `[-MAX_ACTIONS_PER_TICK:]` (design
cited line 1074; at HEAD c074687 it was line 1087). The model now
hears back about every action it took — 6 outcome lines, each
≤ 250 chars, ≈ 1.5K chars inside the ~9K prompt, plus the
dropped-note line when there is one (so the outcomes block is at
most 7 lines). Using the constant instead of a literal `[-6:]`
keeps the slice in step with the cap if it ever moves again.

`_prompt` reads the note via `getattr(self,
"dropped_action_note", "")`: offline tests build the driver with
`__new__` and never run `__init__`, so the attribute may not
exist yet — it is "" (no drop) until `run()` sets it. `__init__`
is still the canonical initializer.

### 4. Bulk steering (system prompt)

One new line in `SYSTEM_PROMPT` (carried into the knowledge
variant automatically, since that variant is built by replacing
only the opening paragraph): "Prefer bulk forms over repeated
calls: one `queue_job` with `count=N` instead of N `queue_job`
calls, one large `designate_dig` box instead of many small
ones. The cap counts actions, not work done — a bulk call does
more per slot." The bulk forms already exist in the action layer;
the model just wasn't steered to them.

### 5. Year-tier manifest (`year_tier.py:114`)

`MAX_ACTIONS_PER_TICK = 2 → 6`. This constant is manifest
metadata only (recorded as `max_actions_per_tick` in the
year-tier run manifest, line 241) — the driver enforces the cap,
not this. It is bumped so a year-tier manifest does not falsely
record cap 2 while the driver ran at 6; the comment on it says
so and names the driver as the enforcement point. The design's
§1.1 table named `year_tier.py:110` as a cap location; this is
that location.

## What did NOT change

- The live planner's cap (`DaemonConfig.planner_max_actions`,
  default 2, plus step B's per-domain budgets) is untouched.
  The live loop still runs at its own cap.
- No parallelisation, no batching without verification, no
  postcondition change. The driver path never had a
  postcondition full collect, so there is nothing to batch here.
- No change to pause discipline, the snapshot, the catalog, the
  stall escalation/fallback, or the diary record. A dropped
  action is not a diary decision (it never ran), and the
  `model_turn` record's meaning is unchanged.

## Tests

New file `tests/test_m1_driver_throughput_d.py` (18 tests):

- Cap/prompt agreement: the constant is 6; the "At most N
  actions per turn" line and the "N-action limit" query line
  parse to `MAX_ACTIONS_PER_TICK` on every guidance group
  (None, a, b, c, d) and on the knowledge variant; the
  bulk-steering line is present on both prompt variants.
- `dropped_actions_note`: singular/plural forms, the count and
  the cap in the text, the cap taken from the constant.
- `_prompt` outcomes: all 6 outcome lines reach the model (not
  just 4); 7 results feed back exactly the last 6; the dropped
  note rides along as a 7th line after the outcomes; the note is
  cleared after one prompt; the note alone still renders; group
  D strips the note with the rest of the outcomes section.
- `run()` with a scripted model and daemon (the
  `test_m1_decision_log.py` pattern): 8 proposed → 6 executed
  in order, 2 `action_dropped` records naming the dropped ones,
  `model_turn` lists 6, `actions_taken` is 6; at/below the cap
  no drop is logged; 6 real actions + 2 queries run with no
  drop (queries do not consume cap slots); the next turn's
  prompt carries "2 actions were not executed (limit 6 per
  turn)" in its outcomes section alongside all 6 outcomes.

No existing test needed changing, except one pin that records
the changed behaviour itself:
`tests/test_year_tier.py::TestYearConfig::test_defaults` asserted
`cfg["max_actions_per_tick"] == 2` — it now asserts 6, with a
comment tying it to the driver's constant.

## Offline verification

- Full offline suite, AGENTS.md invocation:
  `.venv/bin/python -m pytest tests/ -q
  --ignore-glob='tests/*_live.py' -k "not TestBriefingsLive and
  not TestCatalogLive and not TestDiagnoseLive and not
  TestSitesLive and not TestTasksLive and not TestWikiLive"`
  — **3668 passed, 2 skipped, 13 deselected, 788 subtests
  passed in 179.41s** (third run; the first run caught the
  year-tier pin above, 1 failed / 3667 passed; the second run
  showed 2 failures in `tests/test_server.py::TestSpatialStampede`
  — thread-timing tests with a 0.3 s slow scan, unrelated to
  this change (`test_server.py` has no reference to the driver,
  the cap, or the year tier), passing in isolation and green on
  the third run: load flake under full-suite contention on the
  1.5-CPU VM, not a regression).
- `ruff check src tests scripts` — clean.
- Pre-push self-review gate — done, no issues (see below).
- Not run: any live test, M1 driver, daemon, or game touch.
  Nothing here is live-proved.

## Pre-push self-review gate

Re-read the full diff as a critic before committing:

- Every function taking untrusted input validates types: the
  only new consumer of model data is the drop loop, which reads
  `parse_model_reply`-validated actions (name str, kwargs dict,
  reason coerced to str) — the same validation the
  executed-action path below it relies on. `dropped_actions_note`
  takes an `int` from `len(dropped)`, called only when `dropped`
  is non-empty; no parsing, no new malformed-input surface.
- Every error path ends the right thing: a drop never ends the
  tick or the run — the executed actions still run, the tick
  still advances. The note is one-shot and cleared on render;
  in group D it is never rendered and never read elsewhere, so
  it cannot leak guidance into the ablation.
- No duplicated blocks: `executed`/`dropped` are computed once
  and shared by the `model_turn` log and the execute loop (the
  old code sliced twice); the outcomes slice uses the constant,
  not a second literal.
- No stale comments or docs in the diff: the constant's comment
  states the new cost model; the year-tier comment names the
  driver as the enforcement point. One deliberate non-edit: the
  repo's prose docs still say "max 2 actions per tick" for the
  driver (`docs/EVALUATION.md`, `docs/HARNESS_ROLE.md`,
  `docs/DAEMON.md`, `scripts/eval_run.py`, `AGENTS.md` M1
  workflow) — those are out of this track's scope (design-named
  files + tests only) and are flagged as a follow-up below,
  not silently left.
- Gate outcome: no issues found.

## Live-proof bar (for the coordinator) — OWED, NOT RUN

This step is offline-verified only, and the design requires
measuring on a live M1 run **before** committing. That run is
**blocked while diary writing is off** — no M1 drivers until it
resumes (a Mikey decision). The coordinator decides the merge;
this is the measurement plan to run once M1 runs resume:

1. Run the M1 driver at cap 6 on the standard 1-day M1
   (clean base, same protocol as the cap-2 baselines) and the
   same run at cap 2 (or use the existing cap-2 run logs as the
   baseline, if the protocol matches). Compare, from the run
   logs:
   - **actions/minute** (wall): cap 6 should do more work per
     model call; the design's model is ~6 s of actions per tick
     inside a tick dominated by model latency + the 3 s
     snapshot collect — measure the actual tick wall time.
   - **tokens/action**: prompt tokens per model call divided by
     actions executed — the design expects ~3× fewer tokens per
     action at cap 6 (same ~9K prompt, 3× the actions).
   - **failure rate**: failed actions / executed actions at cap
     6 vs cap 2. A bad early action can poison later ones in
     the same batch (e.g. building on a site the earlier action
     just occupied) — the failure rate is the number that says
     whether the model proposes coherent 6-action batches.
   - **Drop rate**: `action_dropped` records per run — how
     often the model proposes over the cap, and whether the
     rate falls across the run as the note teaches it the cap.
   - **Coherence**: read the run log's `model_turn` records —
     do the 6-action turns read as one coherent plan, or as
     six unrelated orders? A turn whose later actions fail
     with "site not free" / "already occupied" after an
     earlier action in the same turn is the poison pattern.
2. Confirm in the log that the outcomes section carries all 6
   results on a 6-action turn (no truncation) and that the
   dropped-note line appears exactly on turns that dropped.
3. Confirm no tick's wall time regresses beyond the cap-2
   baseline by more than the extra actions' cost, and no new
   RPC timeouts appear on the driver path.
4. The live planner is untouched — no live-loop proof is owed
   for this step. The year-tier manifest change is provenance
   only; verify the next year-tier manifest records
   `max_actions_per_tick: 6`.

## Honest limits

- Offline only. Whether the model proposes coherent 6-action
  batches is untested — it is the design's core risk and can
  only be settled by the live M1 run above. The report does not
  assert the model will do it well.
- Model-call latency distribution is still unknown (design §5):
  the "model latency dominates the driver tick" claim is
  structural, not measured. The live run should record it.
- The per-action cost on the driver path (~1 s, ~5 RPCs) is
  traced from code, not timed live. The step B measurement
  pass over `journal.db` (coordinator-measured 2026-12-01)
  found `queue_job` median 4518 ms on the *planner* path
  (which includes the postcondition collect the driver path
  does not run) — do not quote either number as the driver
  cost. The live run measures the driver tick wall directly.
- The dropped-note feedback loop assumes the model reads the
  outcomes section and adapts. If the model keeps proposing
  over the cap turn after turn, the note is not working and the
  cap (or the steering) needs rethinking, not more logging.
- Bulk steering is one prompt line, not a mechanism. The model
  may still emit N small calls; the cap and the drop log are
  what make that visible.
- Repo prose docs still describe the driver cap as 2
  (`docs/EVALUATION.md`, `docs/HARNESS_ROLE.md`,
  `docs/DAEMON.md`, `scripts/eval_run.py`, `AGENTS.md` M1
  workflow). Follow-up for the coordinator or a docs pass:
  update those lines to 6 once the live proof lands, or the
  docs will contradict the code they describe.
