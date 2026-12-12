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

## Not built (the R2-28 remainder)

- Automatic detection: noticing a deviation that worked
  (suggestion not followed + action ok + measurable improvement)
  without the caller recording it. Today capture is explicit.
- Reflection/dreaming outside the tick loop (importance-triggered
  synthesis over the journal). The history summaries are the
  seasonal/yearly half of that; the trigger and synthesis are not
  built.
- Folding pre-fetched skills into attention briefings
  automatically. The pre-fetch route exists; nothing attaches
  its result to a briefing or snapshot yet.
