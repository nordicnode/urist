# SKILLS.md: the skill library (R2-28)

Verified reusable action sequences, captured as data. The design
is GOAL step 6 / HARNESS_ROLE.md section 6.2; this doc is what is
built, and what is not.

## The rules

- A tactic that worked is recorded as a **candidate**: a named
  sequence over the typed catalog (real action names, only their
  real parameters, required ones present), its preconditions, a
  verification check (a metric, whether higher or lower is
  better, and how it is read), the model's stated reason
  verbatim, and the first success evidence.
- Evidence is mechanical: the metric's before/after values read
  from the game, with the fort and tick range. Evidence whose
  after value does not strictly improve on the before value is
  refused.
- A candidate becomes a **skill** only after a second live
  verified success on a different run or fort state (a distinct
  fort/tick start; the same success counted twice is refused).
  One success is a story; two is a skill.
- A candidate that fails on re-test is **dropped**, not kept as a
  lesson (that is the mistake ledger's job). A promoted skill
  keeps later failures on its record.
- Skills are offered on demand with their evidence, as an option
  the agent may use, adapt, or ignore, and pre-fetched on
  relevant events: capture may declare `events` (briefing event
  kinds, e.g. `low_drink`), and only a promoted skill is ever
  pre-fetched -- a candidate's single success is not offered
  unasked. Relevance is declared at capture, never guessed from
  the reason text; records captured before event tags existed
  load with `events: []` and are never pre-fetched. Skills are
  never injected into the snapshot as an instruction or a
  suggestion, and never runtime codegen against a live fort.

## Store and routes

`<state_dir>/skills.json` (`{"version": 1, "skills": [...]}`),
written atomically. A missing file is an empty library; a corrupt
or internally inconsistent file (including a hand-promoted skill
with one success) fails loudly by name.

- `GET /v1/skills` — all records; `?status=candidate|skill`
  narrows. `?event=<kind>` pre-fetches the promoted skills
  declared relevant to that briefing event kind (response carries
  `event`); an unknown kind, or `event` with `status=candidate`,
  is a 400. Any other filter is a 400.
- `GET /v1/skills/<name>` — one record, 404 when absent.
- `POST /v1/skills` — record a candidate (201; 409 on a duplicate
  name; 400 on malformed input, an unknown catalog action, or
  non-improving evidence).
- `POST /v1/skills/<name>/success` — append a verified success;
  the second distinct one promotes.
- `POST /v1/skills/<name>/failure` — record a failed re-test
  (evidence that does not improve); a candidate is dropped and
  the response says so.

## Reflection/dreaming (outside the tick loop)

Deterministic, no model call (`reflection.py`). The daemon's own
thread runs a pass every `reflection_interval_s` (default 60);
a pass distils only when the journal importance since the last
watermark reaches `reflection_threshold` (default 20; a failed
decision weighs 3, a success 1, fort-ending/loop/postcondition
events most, daemon chatter and the startup arrival baseline nothing). It never runs on the
planner tick and never touches the game.

Lessons are upserted by pattern key into
`<state_dir>/reflection.json` (atomic; corrupt fails loudly),
each with evidence pointers, recomputed from the whole record
so re-runs are idempotent:

- `repeated_failure` — one (action, goal_key) failed >= 2 times.
- `shared_cause` — >= 3 failures across >= 2 actions share the
  exact recorded result text.
- `skill_proposal` — one catalog action with identical params
  succeeded at >= 2 distinct ticks and is not in the library.
  A proposal, not a candidate: the journal holds no before/after
  metric read, so reflection cannot mint capture evidence
  (`needs_evidence: true`).
- `skill_reinforced` — that repeated success already matches a
  library record; referenced by name, not duplicated.
- `history_pattern` — a notable event kind (death/siege/mood/
  distress) recorded in >= 2 season records.
- `deviation_worked` — automatic deviation detection
  (`deviation.py`): the planner journals the suggestion in
  force (`suggestion_offered`, with its extracted job, the
  fort identity, and the absolute tick) before every
  model-decider tick; reflection joins model rows to it and a
  tick that ignored the suggestion, acted otherwise, and got
  an `outcome_verified` metric improvement for that route
  becomes a lesson carrying the model's reason verbatim and
  the parsed before/peak evidence. `GET /v1/reflection` also
  carries the deviation counts/rates (followed / deviated /
  worked / failed / pending).

## Automatic capture, synthesis, briefing fold-in

The same reflection pass mints a skill candidate from each
worked deviation (`capture.py`), with no caller: evidence
fort/tick range/metric come from the journal record itself
(fort identity + absolute tick on `suggestion_offered`, the
verdict event's tick+year for the range end). A deviation
whose record predates that journaling, whose action is not a
catalog action, whose params are not the action's real
parameters, or whose model stated no reason is refused by
name in the lesson evidence — never minted on invented
identity, never with params silently dropped. A second
worked deviation verified by a distinct outcome verdict
records a second success and promotes; the same verdict
credited to several ticks is one success. Event tags derive
from the outcome route (food -> `low_food`, drink ->
`low_drink`, and the production routes that directly answer
a briefing: coffins -> `unburied_dead`, slabs -> `ghost`,
cages -> `jail_short`, charcoal -> `fuel_out`), never from
the reason text. Capture breadth is the outcome tracker's:
the food/drink survival ladders plus verification-only
production routes (beds, coffins, cages, slabs, charcoal,
bins/doors/tables/chairs/chests/cabinets, buckets, blocks,
mechanisms, chains, corkscrews, pipes, nest boxes, ash,
potash, lye, cloth, garments, weapons, bars, millstones,
querns, chopped wood, workshop builds) whose metric is a
direct stock/building count. Production routes have no
escalation ladder and ban nothing; the verdict is evidence
for capture, not planner policy. Capture is idempotent
across passes and restarts.

Each run also writes a synthesis over the lessons + capture
report + library: bounded lines naming what worked, what
keeps failing, and what is offered where, stored in
`reflection.json` and returned by `GET /v1/reflection`
(`synthesis`, with per-event lines in `by_event`). Under the
llm decider (config `reflection_model_synthesis`, default
on) one model call per run rewrites the deterministic
distillation into prose (`method: "model"`, model label
recorded) under strict validation: same bounds, `by_event`
kinds only from the deterministic record, counts/deviations
carried unchanged. Any model failure falls back to the
deterministic synthesis with `model_error` naming why;
rule/external deciders never call a provider from
reflection.

Briefings fold the offering in: an attention item whose
briefing kind has promoted skills declared relevant to it
carries them (option with evidence, never an instruction),
plus deviation lessons and synthesis lines for that kind —
bounded at 2 skills / 2 lessons / 2 synthesis lines per
kind. Candidates are never folded in; one success is not
offered unasked.

- `GET /v1/reflection` — assessment (due/importance/threshold),
  lessons, runs, synthesis, deviation counts;
  `?threshold=<int>` overrides the assessment.
- `POST /v1/reflection/run` — one pass in the HTTP thread;
  body `{}` (threshold-gated), `{"force": true}`, and/or
  `{"threshold": <int>}`. Malformed bodies/filters are 400.
  The run result carries the capture report
  (minted/promoted/recorded/skipped with reasons).

## Not built (the R2-28 remainder)

- Capture from acted-where-no-suggestion ticks and from idle
  ticks: detection counts the former separately and cannot
  see the latter (no rows), so neither mints.
- Outcome routes with no direct stock/building count
  (engraving, crafts, animal state-guarded jobs, digging):
  capture mints only what the outcome tracker verifies.
