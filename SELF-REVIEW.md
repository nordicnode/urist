# Self-review — track/typed-ids-macros (wind-down, 2026-12-05)

Branch `track/typed-ids-macros`, HEAD ed66d9a (rebased onto
origin/main 7406932, clean rebase, no conflicts). One commit.

## What this track found

The brief's work (Part 1 typed ids, Part 2 lock_door) was already
on main — commit acd0d38 "Typed ids + lock_door macro" (2026-12-03),
plus unlock_door from the military-invasion-response follow-up
(c1527d5). I audited that implementation against the brief instead
of re-implementing it:

- Validator wiring confirmed: `decision_llm._validate` runs
  `typed_ids.validate_kwargs` (typed in, ints out) before
  `_bad_building_id` / `_bad_job_id`; wrong-domain errors name the
  expected prefix AND the id given ("Expected item_<id>, got
  bldg_19"); bare ints rejected on the model path, passed through
  at the `act()` boundary by design.
- Scope rule confirmed as stated in `typed_ids.py`: model-facing
  surface typed-only; harness internals stay bare ints; no
  backwards compat with old journal rows / snapshots (stated).
- Grounding confirmed against a COPY of the live journal
  (`/tmp/typed-ids-audit/journal-copy.db`, never read in place):
  decision 60, tick 124464, `set_farm_crop` with
  `{"building_id": 1}`, result "building #1 is a Workshop, not a
  farm plot" — exactly what the module docstring cites.
- lock_door mechanics confirmed as implemented: one Lua call sets
  `door_flags.forbidden`, read-back verified, idempotent,
  non-door refused, captured/propped-open doors refused.

## The one gap, and the fix (this commit)

Systematic audit of all 31 registered actions' parameters found
exactly one id-bearing parameter missing from `ID_PARAMS`:
`create_burrow.citizen_ids` — a list of unit ids the model can
propose. Before the fix a typed `["unit_15196"]` list failed
inside the action ("citizen_ids: want a list of unit ids") while
bare ints passed straight through — the prompt's "a bare number
is rejected" did not hold for this parameter, and the typed form
the prompt demands was the form that broke.

Fix (3 files, +129/-4):
- `src/dfagent_harness/typed_ids.py`: `create_burrow` ->
  `{"citizen_ids": "unit"}` in `ID_PARAMS`, entry in
  `LIST_ID_PARAMS`, audit paragraph updated.
- `src/dfagent_harness/catalog.py`: `citizen_ids` description
  now says one `unit_<n>` each; example carries
  `"citizen_ids": ["unit_15196"]`.
- `tests/test_typed_ids.py`: 9 new tests (validate/coerce/
  validator/catalog for citizen_ids) and the audit test now
  DERIVES the id-parameter set from `ACTIONS` (any `*_id` /
  `*_ids` parameter, or `unit`) instead of a hardcoded list —
  the hardcoded list is what let citizen_ids slip through.

Considered and excluded: `mat_index` (manager_order_create) is
an index into a material list, not a game entity id — same class
as plant raw ids / job_type names, no prefix. `width`/`height`
are dimensions, not ids. `dig_to_completion.buildings` is
planner-internal, never model-proposed. The snapshot's Units
section lists dwarves by name (no ids); unit ids reach the model
via query routes, which is pre-existing design, not this track.

## Verification

- Offline suite (exact AGENTS.md invocation) on the rebased
  HEAD: see `/tmp/typed-ids-proof/suite-rebased.log`.
  Pre-rebase run: 6725 passed, 2 skipped, 13 deselected,
  1498 subtests passed. Ruff `check`: clean both runs.
- Compact catalog: 43,260 chars vs the 43,300 cap (baseline
  43,212; this change +48). The cap test passes with 40 chars
  headroom — the next catalog-prose addition will need to
  tighten something. Flagged for the queue, not fixed here
  (tightening other tracks' prose is out of scope).
- Live proof on scratch (my own DF, :91 / RPC 5011, region5
  Udibendok save 243-12-18): 14/14 checks passed.
  Door had to be built first (the save has no doors): queued
  `make_door` at Carpenters bldg_7 (typed id), unpaused — hit
  the known post-reload SetPauseState flake, recovered by the
  Space fallback — door item made, placed at verified-free
  site (84,84,49) as Door bldg_20, re-paused.
  Proof: lock bldg_20 typed (ok, read back forbidden=True),
  idempotent re-lock, unlock (read back forbidden=False),
  lock on Workshop bldg_7 refused ("is a Workshop, not a
  Door"), lock with job_7 refused ("Expected bldg_<id>, got
  job_7"), bare int passes act() by design, create_burrow
  with ["unit_8171","unit_8172"] creates burrow 'TypedIdsProof'
  with units [8171, 8172] read back, validator accepts typed
  lock_door against live-collected state (kwargs normalised
  to int 20), validator rejects citizen_ids ["item_101"] live
  ("create_burrow: citizen_ids: Expected unit_<id>, got
  item_101"). Evidence: /tmp/typed-ids-proof/proof.json,
  proof.py, build_door.log, load*.log (his machine, /tmp).
  Ticks: fort loaded paused at year_tick 390622 (243-12-18);
  unpaused play rolled the year over (proof ran at year_tick
  2393, year 244).

## Not done / for the queue

- Live-loop proof (model proposes a typed id live; wrong-domain
  rejection observed live; lock during a live siege) is
  coordinator-owned after merge + deploy — explicitly out of
  this track's scope, and no siege is to be manufactured.
- Next two macros if the pattern continues (brief asked to
  name them): `unlock_door` already exists (military track);
  obvious next: `forbid_item`/`unforbid` is covered by
  set_item_forbidden; candidates are `seal_room` (lock all
  doors of a room) and `raise_alert`/`lower_alert` as one
  atomic civilian-alert macro — both need their own
  mechanics verification, not assumed.
- Catalog cap headroom is 40 chars (see above).

## Risks / notes

- No live daemon / live fort touched. Scratch DF was mine
  only (:91 / 5011 / scratch/typed-ids-macros/df, copy of the
  region5 save); torn down at wind-down, tree removed.
- The region5 scratch save (243-12-18) has no doors; any
  future lock_door proof needs the build-a-door step again
  (or a later save). Region3/region4 saves in the m2-embark
  tree are fresh embarks (wagon only, 7 citizens) — not
  useful for door proofs.
