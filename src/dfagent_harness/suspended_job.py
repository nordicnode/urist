"""Suspended-job diagnosis (R2-3).

A job that sits in the world unworked is not, by itself, a problem —
a brew takes ~2600 game ticks once a dwarf takes it, and a lone
carpenter can have twenty jobs queued. But a job that sits
*suspended*, or sits unassigned long past the point any dwarf could
have taken it, is stuck — and the harness used to leave it
unexplained: the snapshot listed the job and the model had to guess
why nothing was happening. This module is the diagnosis path: given
a job record and the observe state the daemon already has, it says
what the job is, how long it has been pending, and the most likely
cause, with the evidence for it and what to do about it.

The gap register's proof bar (R2-3): "a diagnosis path for
suspended jobs". This module is the diagnosis half: pure logic over
the observe state dicts, no DFHack/RPC calls, no clock. The daemon
calls :class:`SuspendedJobDiagnoser.observe` once per snapshot and
acts on the new diagnoses; the wiring lives in docs/integrations/INTEGRATION.md (the
coordinator does it at merge time).

What the module consumes — the shapes are the observe state's own:

* a job record from ``state["jobs"]["list"]`` (jobs.lua): ``id``,
  ``type`` (a ``df.job_type`` name, e.g. ``Dig``,
  ``CustomReaction``), ``reaction`` (e.g.
  ``BREW_DRINK_FROM_PLANT``, or None), ``pos`` [x, y, z],
  ``suspend`` (the ``job.flags.suspend`` flag, or None when the
  probe could not read it). The assembler also reads a
  ``suspended`` field on jobs, which jobs.lua never emits — this
  module honours it if present, but never requires it.
* citizens from ``state["units"]["citizens"]``: ``id``, ``idle``,
  ``job`` (None, or ``{"type", "id", "pos"}`` for the job the dwarf
  is currently working), ``labors`` (``df.unit_labor`` names),
  ``stress`` (``{"level", "category"}``, probe_unit.lua) and
  ``mood`` / ``mood_name`` (raw ``df.mood_type``). VG-49: the
  stress/mood records are what the ``breaking_point`` cause reads
  — a diagnoser that cannot see the dwarf's state cannot tell a
  dwarf-side stall from a site-side one, which is exactly how
  journal 15751 blamed a path that existed.
* an optional ``reachable`` set (job id -> verified path, from
  the caller's canWalkBetween probe — see :func:`diagnose_job`).
  Without it the diagnoser has no probe result; with it a job in
  the set never gets a no-path verdict.
* an optional ``probed`` set (job id -> the path was actually
  probed from every idle sane holder, and no path was found — see
  :func:`diagnose_job`). ``not_taken`` fires only for a job in
  it: a no-path verdict must not be issued without a probe.
* buildings from ``state["buildings"]["list"]``: ``id``, ``type``,
  ``subtype`` (e.g. ``Still``, ``Carpenters``), ``x1``/``y1``/
  ``x2``/``y2``/``z``.
* stocks from ``state["stocks"]``: ``wood_units``,
  ``brewable_plants``, ``empty_barrels``, ``food_stacks``.
* the tick from ``state["status"]["year_tick"]`` (1200 ticks = 1
  in-game day).
* an optional ``workers`` mapping (job id -> worker unit id) from
  probe_postings.lua. jobs.lua does not carry the worker; when the
  caller has no mapping, the module falls back to the citizens'
  current-job fields.

Causes, checked in this order (the first match wins — the most
fundamental block is named, not the most recent one):

``suspended``
    The job's suspend flag is set. Fires at any age: the flag itself
    is the problem, not the wait. A construction suspended with
    "Could not find path" is the common shape (probe_site.lua notes
    it); a suspended job never runs until it is resumed or
    re-queued. VG-49 residual: when every dwarf who could take
    the job is blocked from work (breaking/insane/patient-
    resting), the verdict keeps this cause — the flag is real —
    but names the dwarf-side block too, and a construction does
    NOT get the usual path assertion on that evidence: resuming
    alone will not get it worked, and blaming the path repeats
    the original VG-49 misattribution (archived S2 journal:
    3,565 of 4,168 job_stuck rows are this cause, 3,048 of them
    GatherPlants).
``worker_gone``
    A worker is known for the job (workers map, or a citizen whose
    current job is this job — no, that means the worker is present;
    this fires only from the workers map) but no citizen with that
    unit id exists any more. The worker died or left the map.
    Fires at any age.
``workshop_missing``
    The job is a workshop job and the workshop it belongs to is
    gone: no building of the needed subtype exists anywhere, or no
    building contains the job's position. Needs the age gate.
``no_material``
    The job is a reaction/kitchen job whose inputs are absent from
    stocks (a brew with no brewable plant or no empty barrel, a
    carpenter job with no wood, a meal with fewer than 2 food
    stacks). The material needs come from the harness's own
    ``materials.JOB_MATERIALS`` table; this module carries its own
    copy and a drift test asserts the two agree. Needs the age
    gate. A stock key that is absent from the state is not treated
    as zero — the check is skipped and the skip is recorded.
``no_worker``
    No citizen has the labor the job needs. The labor table covers
    the jobs the harness itself queues plus the designation jobs
    (Dig -> MINE, FellTree -> CUTWOOD, GatherPlants -> HERBALIST,
    PlantSeeds -> PLANT, CustomReaction MAKE WOODEN * -> CARPENTER,
    CustomReaction BREW_* -> BREWER, PrepareMeal -> COOK). Labor
    names are the ``df.unit_labor`` enum names, all present in the
    live runtime fixture. Needs the age gate.
``breaking_point`` / ``no_able_worker``
    VG-49 + LP-5: every holder of the needed labor is blocked
    from work — at breaking point (stress category 0),
    mood-insane, or a patient resting (current job ``Rest``) —
    or, for a job with no attributable labor (``GiveWater`` has
    no labor token in 0.47.05) or no labor holder at all, every
    citizen in the fort is so blocked. ``no_able_worker`` is
    the patient-only shape (a sane resting patient is not at
    breaking point); any breaking/insane citizen in the set
    keeps ``breaking_point``. Blocked counts idle citizens and
    citizens on a self-care job (Rest/Eat/Drink/Sleep/
    CleanSelf): LP-5's sole citizen was the patient himself,
    busy resting, so the old idle-only check fell through to
    ``unknown`` for RecoverWounded/GiveWater. A blocked citizen
    busy on a WORK job does not count — his queue is the
    explanation (VG-34). The dwarf-side state explains the stall: a
    breaking dwarf cancels jobs in breakdowns (tantrum /
    depression / oblivious) and takes no work, and an insane dwarf
    takes no jobs at all — so the job sits, not because the site
    is unreachable. Checked before ``not_taken``: the old order
    blamed the site for a dwarf-side stall (journal 15751: Logem
    category 0, idle, holding STONE_CRAFT, job #5982 MakeCrafts
    unassigned 12,541 ticks — diagnosed "most likely no path"
    while dfhack.maps.canWalkBetween to the workshop returned
    TRUE). Needs the age gate. Fires only on positive evidence:
    a holder with no stress record and no insane mood counts as
    unknown, never as breaking.
``not_taken``
    A citizen with the needed labor is idle and able (stress
    category >= 2, sane), but the job has sat unassigned past
    the threshold anyway — AND the caller probed the path from
    every idle sane holder and found none (the job id is in the
    ``probed`` set — see :func:`diagnose_job`). The dwarf could
    take it and has not, and the probe says why: no path. Needs
    the age gate. Two VG-49 guards: a job id in the caller's
    ``reachable`` set (a canWalkBetween probe from an able dwarf
    to the site — see :func:`diagnose_job`) excludes this cause
    entirely, and the diagnosis falls through to ``unknown``
    with the probe result in the checks; and a highly stressed
    (category 1) idle holder is named in the detail as a
    competing hypothesis, not silently folded into the path
    claim. A job that was never probed never gets this verdict:
    it falls through to ``unknown`` with "pathing was not
    probed" in the checks — the old default (no probe ->
    ``not_taken``) is retired: the live S2 brews sat unassigned
    3000–8000 ticks past the gate while a sibling brewed at the
    same still, and the guess blamed a path that existed.
``queue_wait``
    (stuck-brew-jobs, 2026-12-06) A workshop job whose sibling
    — same type + reaction, same workshop — is currently being
    worked. The sibling in progress PROVES the workshop is
    reachable, so no probe is needed, and this job is next in
    line, not stuck: the queue is draining at one brew per
    ~2000 ticks per brewer, so the tail of a 4–6 deep queue
    waits past the gate while the still works. Fires after the
    material check (a job that cannot run even at the front of
    the queue is a material problem, not a queue wait) and
    before labor — a working sibling means a holder exists. The
    daemon journals it as ``job_queue_wait``, never as
    ``job_stuck``, and it is NOT suppressible
    (``SUPPRESSIBLE_CAUSES`` is unchanged: ``not_taken``,
    ``unknown``).
``unknown``
    None of the above matched. The diagnosis says so explicitly and
    lists every check that was run, so the caller can see what was
    ruled out. This is NOT a pass: the caller must not treat it as
    "fine".

What is NOT diagnosed (deliberately):

* A job waiting behind a busy worker is normal queueing, not a
  stall — with one named exception: a WORKSHOP job whose sibling
  (same type + reaction, same workshop) is being worked right now
  is diagnosed ``queue_wait`` (see above), so the queue is visible
  instead of silent. A lone carpenter with twenty jobs queued will
  take ~5000 ticks to work through them; the job at the back of
  that queue is progressing through the queue, not stuck — but
  when the back of the queue sits past the gate while the workshop
  works, the old code read the idle holder as "no path", so the
  wait gets its own verdict now. Only when NO citizen has the
  labor, or an idle labor-holder never takes it and the path was
  probed with no result, is the job stuck.
* A job with a worker assigned is in progress, however old it is.
  A brew takes ~2600 ticks once worked; the age gate never fires
  on a job that has a worker.

Age gate: ``STUCK_AFTER_TICKS = 2400`` game ticks (2 in-game days).
A job with no worker assigned for two full days is stuck — the
fort's slowest legitimate wait (a job at the back of a long queue)
is covered by the busy-worker rule above, so the gate only bites
on jobs nobody is working on. The gate does not apply to
``suspended`` or ``worker_gone``: those fire on the evidence
itself, at any age.

Malformed input fails loudly: a non-dict job, a missing or
non-integer job id, a missing job type, a non-dict state, a state
with no ``status``/``year_tick`` or no ``jobs`` section raises
instead of silently passing — a diagnoser that swallows bad input
would report "no stuck jobs" for a state it never understood.

VG-35b: a suspended ConstructBuilding job is a distinct blocked
state, not just another stuck job — the daemon journals it as
``construction_suspended`` (job id, building id, position,
cause) on first sight, and the diagnoser tracks it until it
ends: a flag-clear is a ``resumed`` clearance, a vanished job a
``gone`` clearance (see :class:`SuspendedJobDiagnoser`). The
suspended verdict for a construction also carries ``pos`` and
``building_id`` so the journal row names the workshop.

Part (b) v1 — auto-suppress (design §6): the daemon suspends a
stuck job once it has sat past ``AUTO_SUPPRESS_AFTER_TICKS``
(4800) with cause ``not_taken`` or ``unknown``, at most 3 per
tick, oldest first, never a ``ConstructBuilding`` and never a
job with a worker. The pure selection lives here
(:func:`eligible_for_suppression`, :func:`select_suppressions`,
:func:`suppression_site`, :func:`prune_suppressed`); the daemon
owns the registry, the ``suspend_job`` call, and the journal
(``job_suppressed`` / ``job_suppressed_cleared``). The diagnoser
is handed the suppressed id set each tick so
:meth:`SuspendedJobDiagnoser.stuck_now` excludes them — one
job, one line, never two.

Ancient-suspended janitor (suspended-job-churn, 2026-12-13):
the suppression registry is per-run, so a restart re-presented
auto-suppressed GatherPlants jobs (#625/#847/#872, ages
214k-276k ticks) as plain suspended and the model burned
decisions clearing their flags. An orphan suspended job older
than ``ANCIENT_SUSPENDED_AFTER_TICKS`` (9600, Store first-seen
age) that no planner suspend map owns is now resumed (viable
holder + target), cancelled by designation-clear (stale
designation job), or quarantine-adopted into the suppression
registry (stale, no safe cancel — never removeJob, VG-21) by
the daemon before the planner decides. Pure verdict/selection
here (:func:`ancient_suspended_verdict`,
:func:`select_ancient_suspended`); the daemon owns the target
probe, the actions, and the journal
(``job_ancient_resumed`` / ``_cancelled`` / ``_quarantined``).

Assumptions (the R2-3 register entry is one line — "a diagnosis
path for suspended jobs" — so the shape above is the author's
choice, to be confirmed live by the coordinator):

* "Suspended" covers both the suspend flag and a job pending
  unassigned past the threshold. The flag is the hard case; the
  threshold is the soft case.
* The daemon calls ``observe`` once per snapshot; the tick is the
  ageing clock. A tick that goes backwards (a reload) rebases the
  first-seen tick instead of reporting a huge pending time.
* There is now a harness action to unsuspend a job (VG-23):
  ``resume_job`` (actions.py, act_job_suspend.lua with
  suspend=false). The ``suspended`` suggestion names it.
"""

from __future__ import annotations

from typing import Any, Optional

from .moods import is_insane as _is_mood_insane

#: Game ticks after which an unassigned job is stuck. 1200 ticks =
#: 1 in-game day, so 2400 is 2 days. Only applies to jobs with no
#: worker assigned; a job with a worker is in progress, and a job
#: waiting behind a busy worker is normal queueing (see the module
#: docstring). A brew takes ~2600 ticks once worked, so the gate
#: never fires on a job that is actually being worked.
STUCK_AFTER_TICKS = 2400

#: Game ticks after which a stuck job is auto-suppressed (part
#: (b) v1, design §6.2): 4800 is 4 in-game days, 2x
#: STUCK_AFTER_TICKS. The model sees the job as stuck from
#: 2400; the daemon acts only after a further 2400 ticks of it
#: still sitting — part (a) is the model's chance, part (b) is
#: the harness's hygiene. Do not lower it without re-arguing
#: design §6.2.
AUTO_SUPPRESS_AFTER_TICKS = 4800

#: Causes eligible for auto-suppression (design §6.2): the
#: shapes where an able dwarf is idle and the job still sits
#: (the Rîsen signature) — the job is unreachable or otherwise
#: untakeable and will not start on its own. Every other cause
#: is explicitly NOT eligible: ``suspended`` (already stopped),
#: ``worker_gone`` (re-queue is the fix), ``workshop_missing``
#: (leave it visible so the model rebuilds), ``no_material``
#: (may run when stock arrives), ``no_worker`` (the fix is a
#: labor toggle), ``breaking_point`` (the fix is dwarf
#: recovery).
SUPPRESSIBLE_CAUSES = frozenset({"not_taken", "unknown"})

#: Job types never auto-suppressed (design §6.2):
#: ConstructBuilding — a suspended construction strands a
#: half-built building and the VG-35b journal already tracks
#: its lifecycle; constructions stay model-owned.
NEVER_SUPPRESS_TYPES = frozenset({"ConstructBuilding"})

#: Max suppressions per daemon tick (design §6.2): a flood of
#: stuck jobs (169 gather jobs once) drains over many ticks,
#: not in one bulk write — both to bound the blast radius of
#: a bug and to keep the snapshot's Suppressed line readable.
MAX_SUPPRESSIONS_PER_TICK = 3

#: Job type (df.job_type name, optionally with a reaction prefix)
#: -> the df.unit_labor enum name a dwarf needs to take the job.
#: Grounded in the codebase: Dig -> MINE and the MINER labor
#: (materials.py, diagnose.py); FellTree -> CUTWOOD (docs/LABOR.md:
#: CUTWOOD is the woodcutter labor); GatherPlants -> HERBALIST
#: (catalog.py: "Gathering needs a dwarf with the HERBALIST
#: labor"); PlantSeeds -> PLANT (docs/LABOR.md: PLANT is farming);
#: the CustomReaction rows come from actions.JOB_SPECS (skill
#: BREWING -> labor BREWER, CARPENTRY -> CARPENTER, COOK -> COOK).
#: ConstructBuilding is deliberately absent, because it has NO
#: labor gate (VG-55, 2026-12-02, live Udibendok: a labor-less
#: dwarf built workshops #21-#24, the last with no citizen
#: holding CARPENTER, MASON or BUILD_CONSTRUCTION) — any idle
#: dwarf takes the job, so there is no labor for this table to
#: name. The no-worker diagnosis still cannot attribute a
#: ConstructBuilding job to a missing labor; a pending
#: unworked construction is an idle-boundary problem (rule
#: 1e2), not a labor problem. Every labor here is in the live
#: runtime fixture (tests/fixtures/runtime-enums-0.47.05-r8.json,
#: unit_labors).
_JOB_LABOR: dict[tuple[str, Optional[str]], str] = {
    ("Dig", None): "MINE",
    ("FellTree", None): "CUTWOOD",
    ("GatherPlants", None): "HERBALIST",
    ("PlantSeeds", None): "PLANT",
    ("PrepareMeal", None): "COOK",
    ("MakeBarrel", None): "CARPENTER",
    # LP-13: memorial slabs. MASONRY -> MASON (unit_labors[14]);
    # DETAILSTONE is a skill only (job_skills[4]) — the labor for
    # engraving is DETAIL (unit_labors, "stone detailing").
    ("ConstructSlab", None): "MASON",
    # G1/VG-37: ConstructCoffin labor is workshop-determined
    # (mason stone coffin MASON, carpenter casket CARPENTER —
    # live 2026-12-12); _labor_for resolves it from the
    # building at the job pos, never this table.
    ("EngraveSlab", None): "DETAIL",
    # LP-26: a stone craft. STONECRAFT (job_skills) -> STONE_CRAFT
    # (unit_labors, "stone crafting").
    ("MakeCrafts", None): "STONE_CRAFT",
    # LEVER-1 wiring: a PullLever job is worked by a dwarf with
    # the PULL_LEVER labor (a real unit_labor in the fixture).
    ("PullLever", None): "PULL_LEVER",
    # R2-21 animal jobs: MILK/SHEARING/BUTCHER job_skills ->
    # MILK/SHEARER/BUTCHER unit_labors (fixture).
    ("MilkCreature", None): "MILK",
    # CHEESEMAKING skill -> MAKE_CHEESE labor (fixture).
    ("MakeCheese", None): "MAKE_CHEESE",
    ("ShearCreature", None): "SHEARER",
    ("SlaughterAnimal", None): "BUTCHER",
    # Fishery (fishery-route): PROCESSFISH skill -> CLEAN_FISH
    # labor (fixture job_skills / unit_labors).
    ("PrepareRawFish", None): "CLEAN_FISH",
    # LP-5: recovering a wounded dwarf is staffed by the
    # RECOVER_WOUNDED labor (hospital.HEALTHCARE_ROLES). GiveWater
    # is deliberately absent: 0.47.05 has no feed-patients labor
    # token (hospital.py), so it is diagnosed by the
    # every-citizen-blocked branch, not by an invented labor.
    ("RecoverWounded", None): "RECOVER_WOUNDED",
    # R2-19 clothing: WEAVING -> WEAVER, CLOTHESMAKING ->
    # CLOTHESMAKER (both labors in the fixture). There is no
    # SHOEMAKER labor in 0.47.05 — shoes run under the
    # clothesmaker like every other clothier job.
    ("WeaveCloth", None): "WEAVER",
    ("MakeShoes", None): "CLOTHESMAKER",
    ("MakeArmor", None): "CLOTHESMAKER",
    ("MakePants", None): "CLOTHESMAKER",
    ("MakeGloves", None): "CLOTHESMAKER",
    ("MakeHelm", None): "CLOTHESMAKER",
    # R2-19 milling furniture: the quern/millstone jobs run at
    # the carpenter's under CARPENTRY; mechanisms at the
    # mechanic's under MECHANICS.
    ("ConstructQuern", None): "CARPENTER",
    ("ConstructMillstone", None): "CARPENTER",
    ("ConstructMechanisms", None): "MECHANIC",
    # R2-20 industries: charcoal + ash run at the wood furnace
    # under WOOD_BURNING (job_skills) -> BURN_WOOD (unit_labors).
    ("MakeCharcoal", None): "BURN_WOOD",
    ("MakeAsh", None): "BURN_WOOD",
    # Smelt (live 2026-12-04, job #1271): SMELT (job_skills) ->
    # SMELT (unit_labors) — the worker held SMELT + BURN_WOOD.
    ("SmeltOre", None): "SMELT",
    # MakeWeapon (live 2026-12-04, job #266): FORGE_WEAPON
    # (job_skills) -> FORGE_WEAPON (unit_labors) — the worker
    # held all forge labors.
    ("MakeWeapon", None): "FORGE_WEAPON",
    # R2-12 wells: chain at the forge under METALCRAFT
    # (skill) -> METAL_CRAFT (labor). ConstructBlocks is
    # workshop-determined like ConstructCoffin (mason stone
    # MASON / carpenter wood CARPENTER, R2-21 remainder
    # construct_blocks_wood live 2026-12-13); _labor_for
    # resolves it from the building, never this table.
    ("MakeChain", None): "METAL_CRAFT",
    # R2-12 pumps: pipe/corkscrew at the carpenter.
    ("MakePipeSection", None): "CARPENTER",
    ("MakeTrapComponent", None): "CARPENTER",
    # RR4-2: MakeCage labor is workshop-determined (carpenter
    # wooden cage CARPENTER live 2026-12-12; forge metal cage
    # FORGE_FURNITURE live proof/rr4-2-metal-cage);
    # _labor_for resolves it from the building at the job pos,
    # never this table.
    # R2-21 remainder: gelding GELD, nest box WOODCRAFT ->
    # WOOD_CRAFT, potash POTASH_MAKING (skills -> labors,
    # fixture; all three live 2026-12-13/14).
    ("GeldAnimal", None): "GELD",
    # R2-21 remainder2: training/taming/caging jobs.
    # ANIMALTRAIN is both skill and labor (fixture);
    # CageLargeCreature/CageSmallCreature are worked by
    # HAUL_ANIMALS holders (live 2026-12-13: 17 holders,
    # assigned cat caged without ANIMALCARE staffing).
    ("TrainWarAnimal", None): "ANIMALTRAIN",
    ("TrainHuntingAnimal", None): "ANIMALTRAIN",
    ("TrainAnimal", None): "ANIMALTRAIN",
    ("TameAnimal", None): "ANIMALTRAIN",
    ("CageLargeCreature", None): "HAUL_ANIMALS",
    ("CageSmallCreature", None): "HAUL_ANIMALS",
    ("MakeTool", None): "WOOD_CRAFT",
    ("MakePotashFromAsh", None): "POTASH_MAKING",
    ("MakeLye", None): "LYE_MAKING",
    ("CustomReaction", "BREW_DRINK_FROM_PLANT"): "BREWER",
    ("CustomReaction", "BREW_DRINK_FROM_PLANT_GROWTH"): "BREWER",
    ("CustomReaction", "MAKE WOODEN BED"): "CARPENTER",
    ("CustomReaction", "MAKE WOODEN TABLE"): "CARPENTER",
    ("CustomReaction", "MAKE WOODEN CHAIR"): "CARPENTER",
    ("CustomReaction", "MAKE WOODEN DOOR"): "CARPENTER",
    ("CustomReaction", "MAKE WOODEN BARREL"): "CARPENTER",
    ("CustomReaction", "MAKE WOODEN BUCKET"): "CARPENTER",
    ("CustomReaction", "MAKE WOODEN BIN"): "CARPENTER",
    ("CustomReaction", "MAKE WOODEN CHEST"): "CARPENTER",
    ("CustomReaction", "MAKE WOODEN CABINET"): "CARPENTER",
}

#: Reaction name (CustomReaction) -> the workshop subtype the job
#: runs at. Grounded in actions.JOB_SPECS / WORKSHOP_CATALOG
#: (brew -> Still, MAKE WOODEN * -> Carpenters) and
#: PrepareMeal -> Kitchen. Subtype strings are the
#: df.workshop_type names the buildings section carries.
_REACTION_WORKSHOP: dict[str, str] = {
    "BREW_DRINK_FROM_PLANT": "Still",
    "BREW_DRINK_FROM_PLANT_GROWTH": "Still",
    "MAKE WOODEN BED": "Carpenters",
    "MAKE WOODEN TABLE": "Carpenters",
    "MAKE WOODEN CHAIR": "Carpenters",
    "MAKE WOODEN DOOR": "Carpenters",
    "MAKE WOODEN BARREL": "Carpenters",
    "MAKE WOODEN BUCKET": "Carpenters",
    "MAKE WOODEN BIN": "Carpenters",
    "MAKE WOODEN CHEST": "Carpenters",
    "MAKE WOODEN CABINET": "Carpenters",
}

#: Job type -> workshop subtype, for non-reaction workshop jobs.
_TYPE_WORKSHOP: dict[str, str] = {
    "PrepareMeal": "Kitchen",
    "MakeBarrel": "Carpenters",
    # LP-26: a stone craft runs at the craftsdwarf's workshop.
    "MakeCrafts": "Craftsdwarfs",
    # R2-19 clothing: weaving at the loom, garments at the
    # clothier's.
    "WeaveCloth": "Loom",
    "MakeShoes": "Clothiers",
    "MakeArmor": "Clothiers",
    "MakePants": "Clothiers",
    "MakeGloves": "Clothiers",
    "MakeHelm": "Clothiers",
    # R2-19 milling furniture: quern/millstone at the
    # carpenter's, mechanisms at the mechanic's.
    "ConstructQuern": "Carpenters",
    "ConstructMillstone": "Carpenters",
    "ConstructMechanisms": "Mechanics",
    # MakeWeapon runs at the metalsmith's forge.
    "MakeWeapon": "MetalsmithsForge",
    "MakeChain": "MetalsmithsForge",
    # R2-21 remainder workshops.
    "GeldAnimal": "Farmers",
    "MakeTool": "Craftsdwarfs",
    "MakePotashFromAsh": "Ashery",
    "MakeLye": "Ashery",
    "MakePipeSection": "Carpenters",
    # MakeCage absent: workshop-determined (carpenter/forge,
    # RR4-2), the ConstructCoffin precedent.
    "MakeTrapComponent": "Carpenters",
}

#: Job -> its material needs, as (stock key, per job, label).
#: Derived from materials.JOB_MATERIALS (brew: 1 brewable plant stack +
#: 1 brewable plant + 1 empty barrel; make_*: 1 wood; cook:
#: 1 raw food stack — live 2026-12-04, one stack per meal); the
#: drift
#: test in tests/test_suspended_job.py asserts this table agrees
#: with materials.JOB_MATERIALS via actions.JOB_SPECS, so a change
#: to the source table fails loudly here instead of silently
#: drifting. Keyed by (job type, reaction): the reaction selects
#: the row for CustomReaction jobs, the type for the rest.
_JOB_MATERIALS: dict[tuple[str, Optional[str]],
                     list[tuple[str, int, str]]] = {
    ("CustomReaction", "BREW_DRINK_FROM_PLANT"): [
        ("brewable_stacks", 1, "1 brewable plant stack"),
        ("brewable_plants", 1, "1 brewable plant"),
        ("empty_barrels", 1, "1 empty barrel"),
    ],
    ("CustomReaction", "BREW_DRINK_FROM_PLANT_GROWTH"): [
        ("brewable_stacks", 1, "1 brewable plant stack"),
        ("brewable_plants", 1, "1 brewable plant"),
        ("empty_barrels", 1, "1 empty barrel"),
    ],
    ("CustomReaction", "MAKE WOODEN BED"): [("wood_units", 1, "1 wood")],
    ("CustomReaction", "MAKE WOODEN TABLE"): [("wood_units", 1, "1 wood")],
    ("CustomReaction", "MAKE WOODEN CHAIR"): [("wood_units", 1, "1 wood")],
    ("CustomReaction", "MAKE WOODEN DOOR"): [("wood_units", 1, "1 wood")],
    ("CustomReaction", "MAKE WOODEN BARREL"): [("wood_units", 1, "1 wood")],
    ("CustomReaction", "MAKE WOODEN BUCKET"): [("wood_units", 1, "1 wood")],
    ("CustomReaction", "MAKE WOODEN BIN"): [("wood_units", 1, "1 wood")],
    ("CustomReaction", "MAKE WOODEN CHEST"): [("wood_units", 1, "1 wood")],
    ("CustomReaction", "MAKE WOODEN CABINET"): [("wood_units", 1, "1 wood")],
    ("PrepareMeal", None): [("cookable_stacks", 1,
                             "1 cookable food stack")],
    ("MakeBarrel", None): [("wood_units", 1, "1 wood")],
    # LP-13: memorial slabs. ConstructSlab takes 1 stone; the
    # engraving takes the slab itself ("SLAB" is not a
    # stocks-section key — see materials._SLAB_1 — so the
    # no-material check skips it as unknown; the planner gates the
    # engrave on items_by_type SLAB > 0 instead).
    ("ConstructSlab", None): [("stone_units", 1, "1 stone")],
    ("ConstructCoffin", None): [("stone_units", 1, "1 stone")],
    ("ConstructDoor", None): [("stone_units", 1, "1 stone")],
    ("EngraveSlab", None): [("SLAB", 1, "1 slab in stock")],
    # LP-26: a stone craft takes 1 stone (materials.make_craft).
    ("MakeCrafts", None): [("stone_units", 1, "1 stone")],
    # LEVER-1 wiring: a pull needs no materials.
    ("PullLever", None): [],
    # R2-21 animal jobs need animals, not items.
    ("MilkCreature", None): [],
    ("MakeCheese", None): [("milk_units", 1, "1 unit of milk")],
    ("ShearCreature", None): [],
    ("SlaughterAnimal", None): [],
    # Fishery: consumes a raw fish (no stocks key; see
    # materials.JOB_MATERIALS prepare_raw_fish).
    ("PrepareRawFish", None): [],
    # R2-19 clothing: one thread per weave, one cloth per
    # garment (materials.JOB_MATERIALS).
    ("WeaveCloth", None): [("thread_units", 1, "1 thread")],
    ("MakeShoes", None): [("cloth_units", 1, "1 cloth")],
    ("MakeArmor", None): [("cloth_units", 1, "1 cloth")],
    ("MakePants", None): [("cloth_units", 1, "1 cloth")],
    ("MakeGloves", None): [("cloth_units", 1, "1 cloth")],
    ("MakeHelm", None): [("cloth_units", 1, "1 cloth")],
    # R2-19 milling furniture: one wood per job
    # (materials.JOB_MATERIALS).
    ("ConstructQuern", None): [("wood_units", 1, "1 wood")],
    ("ConstructMillstone", None): [("wood_units", 1, "1 wood")],
    ("ConstructMechanisms", None): [("wood_units", 1, "1 wood")],
    # R2-20 industries: one wood per job at the wood furnace
    # (materials.JOB_MATERIALS).
    ("MakeCharcoal", None): [("wood_units", 1, "1 wood")],
    ("MakeAsh", None): [("wood_units", 1, "1 wood")],
    # Smelt (live 2026-12-04, job #1271): 1 ore boulder + 1
    # fuel per smelt; the ore row is token-specific (see
    # materials._ORE_BOULDER_1).
    ("SmeltOre", None): [("ore_boulders", 1, "1 ore boulder"),
                         ("fuel_units", 1, "1 fuel")],
    # MakeWeapon (live 2026-12-04, job #266): 1 metal bar + 1
    # fuel per weapon; the bar row is metal-specific (see
    # materials._BAR_METAL_1).
    ("MakeWeapon", None): [("metal_bars", 1, "1 metal bar"),
                          ("fuel_units", 1, "1 fuel")],
    # ConstructBlocks: stone OR wood (alternatives below);
    # this row is the mason reading.
    ("ConstructBlocks", None): [("stone_units", 1, "1 stone")],
    ("GeldAnimal", None): [],
    ("MakeTool", None): [("wood_units", 1, "1 wood")],
    ("MakePotashFromAsh", None): [("ash_units", 1, "1 ash bar")],
    ("MakeLye", None): [("ash_units", 1, "1 ash bar"),
                        ("bucket_units", 1, "1 empty bucket")],
    ("MakeChain", None): [("metal_bars", 1, "1 metal bar"),
                          ("fuel_units", 1, "1 fuel")],
    ("MakePipeSection", None): [("wood_units", 1, "1 wood")],
    ("MakeTrapComponent", None): [("wood_units", 1, "1 wood")],
    ("MakeCage", None): [("wood_units", 1, "1 wood")],
}

#: Alternative material sets, OR over sets — the jobs whose
#: inputs are "this OR that" (LP-26: a craft is stone OR wood —
#: materials.JOB_MATERIAL_ALTERNATIVES). Keyed by job type only
#: (no reaction split: the alternatives live in the plain job).
#: The drift test below keeps each set's stock keys in step with
#: the materials table. A job in this table is short only when
#: EVERY set is short; one covered set means the job can run,
#: so the diagnosis must never name a single missing material
#: for it (the old AND reading told a wood-only fort its craft
#: "needs 1 stone" — the exact misdiagnosis the LP-26 live
#: proof would trip over).
_JOB_MATERIAL_ALTERNATIVES: dict[
        str, list[list[tuple[str, int, str]]]] = {
    "MakeCrafts": [
        [("stone_units", 1, "1 stone")],
        [("wood_units", 1, "1 wood (log)")],
    ],
    # R2-21 remainder: blocks stone OR wood.
    "ConstructBlocks": [
        [("stone_units", 1, "1 stone")],
        [("wood_units", 1, "1 wood (log)")],
    ],
    # G1/VG-37: coffin stone OR wood (materials alternatives).
    "ConstructCoffin": [
        [("stone_units", 1, "1 stone")],
        [("wood_units", 1, "1 wood (log)")],
    ],
    # Door stone OR wood (seal-limits make_stone_door).
    "ConstructDoor": [
        [("stone_units", 1, "1 stone")],
        [("wood_units", 1, "1 wood (log)")],
    ],
    # Cage wood OR metal (RR4-2 make_metal_cage: 3 bars +
    # 1 fuel at the forge; wooden 1 log at the carpenter).
    "MakeCage": [
        [("wood_units", 1, "1 wood")],
        [("metal_bars", 3, "3 metal bars"),
         ("fuel_units", 1, "1 fuel")],
    ],
}

#: Causes, in the order they are checked. The first match wins.
CAUSES = ("suspended", "worker_gone", "workshop_missing",
          "no_material", "queue_wait", "no_worker",
          "breaking_point", "no_able_worker", "not_taken",
          "unknown")

#: Current-job types that are self-care, not work: a citizen on
#: one is not progressing a work queue, so a breaking/insane/
#: patient citizen on one is still blocked from taking the
#: stuck job (LP-5). A citizen busy on any other job type is
#: working, and his queue explains the wait (VG-34).
_SELF_CARE_JOBS = frozenset(
    {"Rest", "Eat", "Drink", "Drink2", "Sleep", "CleanSelf"})


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _job_key(job: dict[str, Any]) -> tuple[str, Optional[str]]:
    return (job.get("type"), job.get("reaction"))


def _labor_for(job: dict[str, Any],
               state: Optional[dict[str, Any]] = None
               ) -> Optional[str]:
    """The labor a dwarf needs to take this job, or None when the
    job has no labor gate in this table (ConstructBuilding: its
    labor is material-determined — VG-33 — and the job record
    carries no material, so it cannot be attributed here) or
    the mapping does not cover it. ConstructCoffin is
    workshop-determined (mason MASON / carpenter CARPENTER,
    live 2026-12-12): resolved from the building at the job
    pos when state is given, else None (unattributed)."""
    if job.get("type") in ("ConstructCoffin",
                           "ConstructBlocks",
                           "ConstructDoor",
                           "MakeCage"):
        if not isinstance(state, dict):
            return None
        pos = job.get("pos")
        if not (isinstance(pos, (list, tuple)) and len(pos) == 3
                and all(_is_int(v) for v in pos)):
            return None
        for b in _buildings(state):
            if b.get("type") != "Workshop":
                continue
            rect = [b.get(k) for k in ("x1", "y1", "x2", "y2", "z")]
            if not all(_is_int(v) for v in rect):
                continue
            if rect[0] <= pos[0] <= rect[2] \
                    and rect[1] <= pos[1] <= rect[3] \
                    and pos[2] == rect[4]:
                return {"Masons": "MASON",
                        "Carpenters": "CARPENTER",
                        "MetalsmithsForge": "FORGE_FURNITURE",
                        "MagmaForge": "FORGE_FURNITURE"}.get(
                            b.get("subtype"))
        return None
    key = _job_key(job)
    if key in _JOB_LABOR:
        return _JOB_LABOR[key]
    return _JOB_LABOR.get((job.get("type"), None))


def _workshop_for(job: dict[str, Any]) -> Optional[str]:
    """The workshop subtype this job runs at, or None when the job
    is not a workshop job."""
    reaction = job.get("reaction")
    if isinstance(reaction, str) and reaction in _REACTION_WORKSHOP:
        return _REACTION_WORKSHOP[reaction]
    return _TYPE_WORKSHOP.get(job.get("type"))


def _materials_for(job: dict[str, Any]
                   ) -> list[tuple[str, int, str]]:
    """The material needs for this job, or [] when the job has no
    known material needs."""
    key = _job_key(job)
    if key in _JOB_MATERIALS:
        return _JOB_MATERIALS[key]
    return _JOB_MATERIALS.get((job.get("type"), None), [])


def _citizens(state: dict[str, Any]) -> list[dict[str, Any]]:
    units = state.get("units") or {}
    citizens = (units.get("citizens") or []) if isinstance(units, dict) \
        else []
    return [c for c in citizens if isinstance(c, dict)]


def _buildings(state: dict[str, Any]) -> list[dict[str, Any]]:
    buildings = state.get("buildings") or {}
    lst = (buildings.get("list") or []) \
        if isinstance(buildings, dict) else []
    return [b for b in lst if isinstance(b, dict)]


def _stocks(state: dict[str, Any]) -> dict[str, Any]:
    stocks = state.get("stocks") or {}
    return stocks if isinstance(stocks, dict) else {}


def _worker_for(job_id: int, state: dict[str, Any],
                workers: Optional[dict[Any, Any]]) -> Optional[int]:
    """The unit id working this job, or None when no worker is
    known. The workers map (probe_postings) wins when present;
    otherwise a citizen whose current job is this job."""
    if workers:
        for key, value in workers.items():
            try:
                if int(key) == job_id and _is_int(value):
                    return value
            except (TypeError, ValueError):
                continue
    for citizen in _citizens(state):
        current = citizen.get("job")
        if isinstance(current, dict) and current.get("id") == job_id:
            citizen_id = citizen.get("id")
            if _is_int(citizen_id):
                return citizen_id
    return None


def _labor_holders(labor: str, state: dict[str, Any]
                   ) -> list[dict[str, Any]]:
    """Citizens with the given labor enabled."""
    holders = []
    for citizen in _citizens(state):
        labors = citizen.get("labors") or []
        if isinstance(labors, list) and labor in labors:
            holders.append(citizen)
    return holders


def _stress_category(citizen: dict[str, Any]) -> Optional[int]:
    """A citizen's stress category (0..6), or None when the
    record carries none. Deliberately NOT fail-closed (contrast
    stress.classify): the diagnoser names breaking-point only on
    positive evidence, so an unreadable category is unknown,
    never breaking — a corrupt record must not manufacture a
    dwarf-side verdict."""
    if not isinstance(citizen, dict):
        return None
    stress = citizen.get("stress")
    if not isinstance(stress, dict):
        return None
    category = stress.get("category")
    if _is_int(category) and 0 <= category <= 6:
        return category
    return None


def _current_job_type(citizen: dict[str, Any]) -> Optional[str]:
    job = citizen.get("job") if isinstance(citizen, dict) else None
    if isinstance(job, dict):
        job_type = job.get("type")
        if isinstance(job_type, str) and job_type:
            return job_type
    return None


def _patient_reason(citizen: dict[str, Any]) -> Optional[str]:
    """"patient (resting...)" when the citizen's current job is
    Rest — the game-side evidence he is recovering from wounds
    and cannot take work (LP-5) — else None. A wound count
    alone is NOT enough: a minorly wounded dwarf still works,
    so wounds only annotate a Rest already observed. Malformed
    wound fields annotate nothing, never raise."""
    if _current_job_type(citizen) != "Rest":
        return None
    count = citizen.get("wound_count")
    if not _is_int(count) or count < 0:
        wounds = citizen.get("wounds")
        count = len(wounds) if isinstance(wounds, list) else None
    if _is_int(count) and count > 0:
        return f"patient (resting, {count} wound(s))"
    return "patient (resting)"


def _unavailable_reason(citizen: dict[str, Any]) -> Optional[str]:
    """Why this citizen cannot work, or None when the state does
    not say so: "insane (mood <name>)", "breaking point (stress
    category 0)", and/or "patient (resting...)" (LP-5), joined
    when several hold — the sole-citizen shape is often patient
    AND breaking, and naming only one hides the other. A
    category-1 (highly stressed) dwarf is NOT unavailable — he
    can still work — so he returns None here (unless resting)
    and is named separately by the not_taken detail."""
    if not isinstance(citizen, dict):
        return None
    reasons: list[str] = []
    if _is_mood_insane(citizen):
        name = citizen.get("mood_name")
        if not isinstance(name, str) or not name:
            mood = citizen.get("mood")
            name = f"mood {mood}" if _is_int(mood) else "insane"
        reasons.append(f"insane ({name})")
    elif _stress_category(citizen) == 0:
        reasons.append("breaking point (stress category 0)")
    patient = _patient_reason(citizen)
    if patient is not None:
        reasons.append(patient)
    return "; ".join(reasons) if reasons else None


def _blocked_reason(citizen: dict[str, Any]) -> Optional[str]:
    """The unavailable reason when it actually blocks this
    citizen from taking work, else None. Idle counts; so does
    a self-care current job (LP-5: the patient is busy Resting,
    a breaking dwarf may be busy Eating — neither is working a
    queue). Busy on a work job does not count (VG-34: his queue
    is the explanation), and a busy citizen whose current job
    type is unreadable does not count either — unknown is not
    positive evidence."""
    reason = _unavailable_reason(citizen)
    if reason is None:
        return None
    if citizen.get("idle") is True:
        return reason
    if _current_job_type(citizen) in _SELF_CARE_JOBS:
        return reason
    return None


def _dwarf_side_cause(reasons: list[str]) -> str:
    """``no_able_worker`` for the patient-only shape, else
    ``breaking_point`` (any insane/breaking citizen present)."""
    if reasons and all(r.startswith("patient") for r in reasons):
        return "no_able_worker"
    return "breaking_point"


def _all_blocked(job: dict[str, Any], state: dict[str, Any]
                 ) -> Optional[list[tuple[dict[str, Any], str]]]:
    """[(citizen, blocked reason)] when EVERY citizen who could
    take this job is blocked from work (breaking/insane/
    patient-resting, idle or on a self-care job), else None.

    The pool is the holders of the job's labor when the job has
    an attributable labor and somebody holds it; otherwise every
    citizen (a labor-less job, or nobody holds the labor — in
    both shapes any able citizen could be given the work, so
    only an all-blocked fort is dwarf-side). Positive evidence
    only, same rule as the breaking_point branch: a citizen
    with no stress record, sane mood and no Rest job is unknown,
    never blocked, and one such citizen in the pool returns
    None. An empty pool returns None (no citizens is not
    evidence about dwarves)."""
    labor = _labor_for(job, state)
    holders = _labor_holders(labor, state) if labor else []
    pool = holders if holders else _citizens(state)
    if not pool:
        return None
    blocked = [(c, _blocked_reason(c)) for c in pool]
    if all(r is not None for _c, r in blocked):
        return [(c, r) for c, r in blocked if r is not None]
    return None


def _id_set(value: Any, what: str) -> set[int]:
    """A caller-supplied job-id collection as a set of ints, or
    the empty set when the caller supplied nothing. A
    non-collection raises TypeError (malformed input fails
    loudly, like the rest of this module); a non-int entry
    inside a collection is skipped, never counted (same
    coercion as survival's)."""
    if value is None:
        return set()
    if not isinstance(value, (set, frozenset, list, tuple)):
        raise TypeError(
            f"{what} must be a collection of job ids or None, "
            f"got {type(value).__name__}")
    return {j for j in value if _is_int(j)}


def _reachable_ids(reachable: Any) -> set[int]:
    """A reachability probe result as a set of job ids, or the
    empty set when the caller probed nothing. ``reachable`` is
    the caller's canWalkBetween set (same shape as
    survival.suspended_construction_actions' ``reachable``):
    a set/frozenset/list/tuple of job ids with a verified path."""
    return _id_set(reachable, "reachable")


def _probed_ids(probed: Any) -> set[int]:
    """A probe-coverage result as a set of job ids, or the empty
    set when the caller probed nothing. ``probed`` is the
    caller's set of job ids whose path was actually probed from
    every idle sane holder, with no path found (stuck-brew-jobs,
    2026-12-06): only a job in it may receive the ``not_taken``
    verdict — a no-path verdict without a probe is a guess.
    Same coercion as :func:`_reachable_ids`."""
    return _id_set(probed, "probed")


def _suppressed_ids(suppressed: Any) -> set[int]:
    """The daemon's suppressed job ids as a set of ints, or the
    empty set when nothing is suppressed. Same coercion as
    :func:`_reachable_ids`."""
    return _id_set(suppressed, "suppressed")


def eligible_for_suppression(diagnosis: Any) -> bool:
    """True when a stuck-job diagnosis may be auto-suppressed
    (part (b) v1, design §6.2): cause ``not_taken`` or
    ``unknown``, pending at least ``AUTO_SUPPRESS_AFTER_TICKS``,
    a real job id and type, and not a ``ConstructBuilding``.
    Anything else — any other cause, too young, malformed —
    is False, never a raise: the daemon selects from a list
    that may hold hand-built rows."""
    if not isinstance(diagnosis, dict):
        return False
    if diagnosis.get("cause") not in SUPPRESSIBLE_CAUSES:
        return False
    job_type = diagnosis.get("job_type")
    if not isinstance(job_type, str) or not job_type:
        return False
    if job_type in NEVER_SUPPRESS_TYPES:
        return False
    if not _is_int(diagnosis.get("job_id")):
        return False
    pending = diagnosis.get("pending_ticks")
    return (_is_int(pending)
            and pending >= AUTO_SUPPRESS_AFTER_TICKS)


def select_suppressions(stuck: Any,
                        limit: int = MAX_SUPPRESSIONS_PER_TICK
                        ) -> list[dict[str, Any]]:
    """The eligible diagnoses to suppress this tick, oldest
    first, capped at ``limit`` (part (b) v1, design §6.2).
    ``stuck`` is the diagnoser's ``stuck_now()`` list; a
    non-list input, a non-dict row, or an ineligible row is
    skipped, never a raise. Ties on pending ticks break by
    job id, so the order is deterministic. The returned dicts
    are the caller's own rows, in suppression order."""
    if not isinstance(stuck, (list, tuple)):
        return []
    rows = [d for d in stuck if eligible_for_suppression(d)]
    rows.sort(key=lambda d: (-d["pending_ticks"], d["job_id"]))
    if not _is_int(limit) or limit < 0:
        limit = MAX_SUPPRESSIONS_PER_TICK
    return rows[:limit]


def suppression_site(job: dict[str, Any], state: dict[str, Any]
                     ) -> dict[str, Any]:
    """Where a job runs, for the suppression record and the
    snapshot's Suppressed line: ``{"workshop", "building_id"}``.
    ``workshop`` is the workshop subtype the job runs at (from
    its reaction/type); ``building_id`` is the building at the
    job's position, but only when its subtype agrees with the
    job's workshop — a building of another subtype at the pos
    means the workshop is gone, so no id is named. Either
    field is None when unknown; never raises."""
    if not isinstance(job, dict) or not isinstance(state, dict):
        return {"workshop": None, "building_id": None}
    workshop = _workshop_for(job)
    building = _building_at(job.get("pos"), state)
    building_id = None
    if isinstance(building, dict):
        subtype = building.get("subtype")
        if workshop is not None and subtype != workshop:
            # The workshop the job belongs to is gone; the
            # building at its position is something else.
            return {"workshop": workshop, "building_id": None}
        if _is_int(building.get("id")):
            building_id = building.get("id")
        if workshop is None and isinstance(subtype, str) \
                and subtype:
            workshop = subtype
    return {"workshop": workshop, "building_id": building_id}


def prune_suppressed(suppressed: Any, jobs_list: Any
                     ) -> tuple[dict[int, dict[str, Any]],
                                list[dict[str, Any]]]:
    """Prune a suppression registry against the live jobs list
    (part (b) v1, design §6.5).

    Returns ``(kept, clearances)``: ``kept`` is the registry
    minus the cleared jobs (the same record dicts, not copies);
    each clearance is the cleared job's record plus
    ``"outcome"`` — ``gone`` (left the jobs list: the game
    cleared it) or ``resumed`` (still listed but the suspend
    flag reads clear: the model resumed it via ``resume_job``).
    A non-dict registry is treated as empty; a non-list jobs
    list means the collect failed, so nothing is pruned (a
    failed read must not mass-clear the registry); a malformed
    registry record clears with just its job id and outcome.
    Never raises."""
    if not isinstance(suppressed, dict):
        return {}, []
    if not isinstance(jobs_list, list):
        return suppressed, []
    live: dict[int, dict[str, Any]] = {}
    for job in jobs_list:
        if not isinstance(job, dict):
            continue
        job_id = job.get("id")
        if _is_int(job_id) and job_id not in live:
            live[job_id] = job
    kept: dict[int, dict[str, Any]] = {}
    clearances: list[dict[str, Any]] = []
    for job_id, record in suppressed.items():
        if not _is_int(job_id):
            continue
        if job_id not in live:
            clearance = dict(record) \
                if isinstance(record, dict) else {}
            clearance["job_id"] = job_id
            clearance["outcome"] = "gone"
            clearances.append(clearance)
            continue
        job = live[job_id]
        if job.get("suspend") is True \
                or job.get("suspended") is True:
            kept[job_id] = record
            continue
        clearance = dict(record) \
            if isinstance(record, dict) else {}
        clearance["job_id"] = job_id
        clearance["outcome"] = "resumed"
        clearances.append(clearance)
    return kept, clearances


#: Job age (Store first-seen, absolute ticks) after which an
#: ORPHAN suspended job is ancient and the daemon janitor owns
#: it (suspended-job-churn, 2026-12-13): 9600 = 8 in-game days,
#: 2x AUTO_SUPPRESS_AFTER_TICKS. Live shape: GatherPlants
#: #625/#847/#872 eat-suspended, resumed by the eat rule, never
#: re-taken (cause unknown, path probed reachable), auto-
#: suppressed, then — the suppression registry is per-run — a
#: daemon restart re-presented them as plain suspended jobs and
#: the model burned decisions 880/885/886/888/890 clearing the
#: flag (ages 214k-276k ticks), each resume deferred by the
#: non-survival budget cap. Janitorial suspend-clearing is not
#: a model decision: past this age, a suspended job no planner
#: map owns (eat/drink/construction maps are the VG-35 resume
#: owners; ConstructBuilding is rule 1e3's) and the suppression
#: registry does not already quarantine is resumed or cancelled
#: deterministically by the daemon, before the planner decides.
ANCIENT_SUSPENDED_AFTER_TICKS = 9600

#: Max ancient-suspended janitor actions per daemon tick, the
#: suppression cap's shape: a backlog drains over ticks, never
#: one bulk write.
MAX_ANCIENT_PER_TICK = 3

#: Designation job types with an honest cancel route: clearing
#: the designation at the job's tile (GatherPlants/FellTree via
#: unmark, dig-family via designate_dig mode clear). Every
#: other type has NO safe cancel — dfhack.job.removeJob does
#: not remove an unclaimed job (VG-21) and deleting the struct
#: crashed the game — so a stale non-designation job is
#: quarantined (adopted into the suppression registry, flag
#: left set, journaled honestly), never removeJob'd.
DESIGNATION_JOB_TYPES = frozenset({
    "GatherPlants", "FellTree", "Dig", "CarveUpwardStaircase",
    "CarveDownwardStaircase", "CarveUpDownStaircase",
    "CarveRamp", "DigChannel",
})


def ancient_suspended_verdict(
        job: Any, state: Any, age_ticks: Any,
        owned_ids: Any = None, suppressed_ids: Any = None,
        target_viable: Any = None) -> Optional[dict[str, Any]]:
    """The janitor verdict for one job, or None to leave it.

    Returns ``{"job_id", "job_type", "reaction", "pos",
    "age_ticks", "verdict", "reason"}`` where verdict is
    ``resume`` (a viable holder exists and the target is not
    known-dead: clear the flag, the game re-dispatches),
    ``cancel`` (stale designation job: clear the designation),
    or ``quarantine`` (stale but no safe cancel route: adopt
    into the suppression registry). None — leave it — when:
    the job is not suspended, is younger than
    ANCIENT_SUSPENDED_AFTER_TICKS (age unknown counts as
    young: the Store age is a lower bound, never a guess), has
    a worker, is a ConstructBuilding (rule 1e3 / VG-35b own
    it), is owned by a planner suspend map (``owned_ids`` —
    the eat/drink/construction resume owners, VG-35), is
    already suppression-quarantined, or every possible taker
    is dwarf-side blocked (VG-49: breaking/insane/patient —
    resuming cannot help and cancelling a viable job because
    its holders are breaking is wrong; the stuck line naming
    the dwarf-side block is the honest presentation).

    ``target_viable`` is the caller's target probe for
    designation jobs (True: a live plant/tree/designation
    stands at the tile; False: gone or dead; None: not
    probed). A known-dead target is stale whatever the
    holders look like. No labor holder at all is stale too:
    nobody can ever take it, and a designation cancel frees
    the tile for re-marking once a holder exists (a suspended
    GatherPlants job blocks its tile in the gather derivation's
    jobbed set, so leaving it also blocks fresh marking).
    Malformed input returns None, never raises: the daemon
    selects from a live collect that may hold hand-built rows.
    """
    if not isinstance(job, dict) or not isinstance(state, dict):
        return None
    job_id = job.get("id")
    job_type = job.get("type")
    if not _is_int(job_id) \
            or not isinstance(job_type, str) or not job_type:
        return None
    if job.get("suspend") is not True \
            and job.get("suspended") is not True:
        return None
    if not _is_int(age_ticks) \
            or age_ticks < ANCIENT_SUSPENDED_AFTER_TICKS:
        return None
    if job_type == "ConstructBuilding":
        return None
    try:
        if job_id in _id_set(owned_ids, "owned_ids"):
            return None
        if job_id in _id_set(suppressed_ids, "suppressed_ids"):
            return None
    except TypeError:
        return None
    if _worker_for(job_id, state, None) is not None:
        return None
    pos = job.get("pos")
    pos = list(pos) if isinstance(pos, (list, tuple)) \
        and len(pos) == 3 and all(_is_int(v) for v in pos) \
        else None
    base = {"job_id": job_id, "job_type": job_type,
            "reaction": job.get("reaction")
            if isinstance(job.get("reaction"), str)
            and job.get("reaction") else None,
            "pos": pos, "age_ticks": age_ticks}
    stale = None
    if target_viable is False:
        stale = "its target is gone or dead"
    else:
        labor = _labor_for(job, state)
        holders = _labor_holders(labor, state) if labor else []
        if labor is not None and not holders:
            stale = f"no citizen holds the {labor} labor"
        elif _all_blocked(job, state) is not None:
            # VG-49: dwarf-side. Leave it; the diagnosis names
            # the block. Resuming churns, cancelling destroys
            # viable work for a dwarf-state reason.
            return None
        workshop = _workshop_for(job)
        if stale is None and workshop is not None:
            building = _building_at(pos, state) \
                if pos is not None else None
            if building is None \
                    or building.get("subtype") != workshop:
                stale = f"its {workshop} workshop is gone"
    if stale is None:
        return {**base, "verdict": "resume",
                "reason": "a viable holder exists and the "
                          "target is not known-dead"}
    if job_type in DESIGNATION_JOB_TYPES and pos is not None:
        return {**base, "verdict": "cancel", "reason": stale}
    return {**base, "verdict": "quarantine", "reason": stale}


def select_ancient_suspended(
        state: Any, ages: Any, owned_ids: Any = None,
        suppressed_ids: Any = None,
        target_viable: Any = None,
        limit: int = MAX_ANCIENT_PER_TICK
        ) -> list[dict[str, Any]]:
    """The ancient orphan suspended jobs to janitor this tick,
    oldest first, capped at ``limit``. ``ages`` is the Store's
    job-age map (job id -> age ticks); ``target_viable`` an
    optional job id -> bool probe map. A malformed state/ages
    selects nothing, never raises."""
    if not isinstance(state, dict) or not isinstance(ages, dict):
        return []
    jobs = state.get("jobs")
    job_list = jobs.get("list") if isinstance(jobs, dict) else None
    if not isinstance(job_list, list):
        return []
    viable = target_viable if isinstance(target_viable, dict) \
        else {}
    rows = []
    for job in job_list:
        if not isinstance(job, dict):
            continue
        verdict = ancient_suspended_verdict(
            job, state, ages.get(job.get("id")),
            owned_ids=owned_ids, suppressed_ids=suppressed_ids,
            target_viable=viable.get(job.get("id")))
        if verdict is not None:
            rows.append(verdict)
    rows.sort(key=lambda d: (-d["age_ticks"], d["job_id"]))
    if not _is_int(limit) or limit < 0:
        limit = MAX_ANCIENT_PER_TICK
    return rows[:limit]


def _building_at(pos: Any, state: dict[str, Any]
                 ) -> Optional[dict[str, Any]]:
    """The building whose footprint contains pos, or None."""
    if not isinstance(pos, (list, tuple)) or len(pos) != 3:
        return None
    x, y, z = pos
    if not all(_is_int(v) for v in (x, y, z)):
        return None
    for building in _buildings(state):
        try:
            if (building.get("x1") <= x <= building.get("x2")
                    and building.get("y1") <= y <= building.get("y2")
                    and building.get("z") == z):
                return building
        except TypeError:
            continue
    return None


def _building_for_construction(job: dict[str, Any],
                               state: dict[str, Any]
                               ) -> Optional[dict[str, Any]]:
    """The workshop a ConstructBuilding job belongs to, or None.

    VG-35b: the construction's identity is its building, not
    just its job id — the journal kind and the planner's blocked
    decision both name it. Prefer the Workshop whose center is
    the job's pos (the same match
    survival.pending_workshop_constructions uses); fall back to
    whatever building's footprint contains the pos (a center
    read may have failed). A job at no workshop is an orphan:
    None, never a guessed building."""
    pos = job.get("pos")
    if (isinstance(pos, (list, tuple)) and len(pos) == 3
            and all(_is_int(v) for v in pos)):
        for building in _buildings(state):
            if building.get("type") != "Workshop":
                continue
            center = building.get("center")
            if (isinstance(center, (list, tuple))
                    and len(center) == 3
                    and all(_is_int(v) for v in center)
                    and (center[0], center[1], center[2])
                    == (pos[0], pos[1], pos[2])):
                return building
    return _building_at(pos, state)


def _building_key(building: dict[str, Any]) -> tuple[Any, ...]:
    """A building's identity for same-workshop comparison: its
    id plus its footprint rect. Two records with the same key
    are the same workshop; an id-less record still matches by
    rect, and two different workshops never share a rect."""
    return (building.get("id"), building.get("x1"),
            building.get("y1"), building.get("x2"),
            building.get("y2"), building.get("z"))


def _sibling_in_progress(job: dict[str, Any], state: dict[str, Any],
                         workers: Optional[dict[Any, Any]]
                         ) -> Optional[tuple[dict[str, Any],
                                             dict[str, Any]]]:
    """A sibling job being worked at the same workshop, or None.

    (stuck-brew-jobs, 2026-12-06) A sibling is another job
    (different id) with the same type + reaction whose pos falls
    inside the same building footprint as this job's pos, and
    which has a worker assigned right now — the workers map
    when the caller has one, else a citizen whose current job
    is it (the same resolution :func:`_worker_for` uses). The
    worker citizen must exist: a workers-map id with no citizen
    behind it is a gone worker, not work in progress. Returns
    ``(sibling_job, worker_citizen)`` or None. Only workshop
    jobs have siblings in this sense: a workshop job's pos is
    its workshop's centre, so two brews at one still share the
    footprint; a field job's pos is just a tile, and a busy
    neighbour there proves nothing about this job's site. A job
    with no resolvable building matches a sibling only on the
    identical pos (the workshop_missing check ahead of the
    queue_wait check normally fires first for such a job)."""
    if _workshop_for(job) is None:
        return None
    building = _building_at(job.get("pos"), state)
    building_key = _building_key(building) if building is not None \
        else None
    jobs = state.get("jobs") or {}
    job_list = jobs.get("list") if isinstance(jobs, dict) else []
    if not isinstance(job_list, list):
        return None
    job_id = job.get("id")
    for other in job_list:
        if not isinstance(other, dict):
            continue
        other_id = other.get("id")
        if not _is_int(other_id) or other_id == job_id:
            continue
        if other.get("type") != job.get("type"):
            continue
        if other.get("reaction") != job.get("reaction"):
            continue
        if building_key is not None:
            other_building = _building_at(other.get("pos"), state)
            if other_building is None:
                continue
            if _building_key(other_building) != building_key:
                continue
        elif other.get("pos") != job.get("pos"):
            continue
        worker_id = _worker_for(other_id, state, workers)
        if worker_id is None:
            continue
        worker = next(
            (c for c in _citizens(state) if c.get("id") == worker_id),
            None)
        if worker is None:
            continue
        return other, worker
    return None


def _job_footprint(job: dict[str, Any], state: dict[str, Any]
                   ) -> Optional[dict[str, int]]:
    """The probe rect for a job: its workshop's footprint
    (``x``/``y``/``z``/``width``/``height``) when the building at
    the job's pos resolves with a well-formed rect, else a 1x1
    rect at the job's pos — a job with no resolvable building
    still has a site to probe. None when the job has no usable
    pos at all (the candidate is then unprobable). Never raises."""
    if not isinstance(job, dict) or not isinstance(state, dict):
        return None
    building = _building_at(job.get("pos"), state)
    if building is not None:
        x1 = building.get("x1")
        y1 = building.get("y1")
        x2 = building.get("x2")
        y2 = building.get("y2")
        z = building.get("z")
        if all(_is_int(v) for v in (x1, y1, x2, y2, z)) \
                and x2 >= x1 and y2 >= y1:
            return {"x": x1, "y": y1, "z": z,
                    "width": x2 - x1 + 1, "height": y2 - y1 + 1}
    pos = job.get("pos")
    if (isinstance(pos, (list, tuple)) and len(pos) == 3
            and all(_is_int(v) for v in pos)):
        return {"x": pos[0], "y": pos[1], "z": pos[2],
                "width": 1, "height": 1}
    return None


def diagnose_job(job: dict[str, Any], state: dict[str, Any],
                 pending_ticks: int,
                 worker_id: Optional[int] = None,
                 reachable: Any = None,
                 probed: Any = None,
                 workers: Optional[dict[Any, Any]] = None
                 ) -> Optional[dict[str, Any]]:
    """Diagnose one job, or None when it is not stuck.

    ``job`` is a record from ``state["jobs"]["list"]`` (jobs.lua).
    ``state`` is the observe state. ``pending_ticks`` is how long
    the job has been pending (the caller ages it across snapshots;
    see :class:`SuspendedJobDiagnoser`). ``worker_id`` is the unit
    id working the job when known (from probe_postings, or None).
    ``reachable`` is the caller's optional reachability probe
    result — the job ids with a verified path (a canWalkBetween
    probe from an able dwarf to the site, same shape as
    survival.suspended_construction_actions' ``reachable``). A
    job in it never gets a no-path verdict: the ``not_taken``
    cause is excluded and the diagnosis falls through to
    ``unknown`` with the probe result in the checks, and a
    suspended construction notes the path exists. When the
    caller probed nothing (None, the default) there is simply
    no probe result to report, and the dwarf-side check
    (breaking_point, from the citizens' own stress/mood
    records) is what carries the live fort instead.
    ``probed`` is the caller's optional probe-coverage result —
    the job ids whose path was actually probed from every idle
    holder, with no path found (stuck-brew-jobs, 2026-12-06).
    Only a job in it may receive the ``not_taken`` verdict: a
    no-path verdict without a probe is a guess, and an unprobed
    job falls through to ``unknown`` with "pathing was not
    probed" in the checks. ``workers`` is the optional
    probe_postings mapping (job id -> worker unit id) the
    queue_wait sibling check resolves through; without it the
    citizens' current-job fields decide, as elsewhere.

    The verdict shape::

        {"job_id": <int>, "job_type": <str>, "reaction": <str|None>,
         "cause": <one of CAUSES>, "detail": <plain words>,
         "suggestion": <what to do>, "pending_ticks": <int>,
         "checks": [<"name: outcome", ...>]}
    """
    if not isinstance(job, dict):
        raise TypeError(f"job must be a dict, got {type(job).__name__}")
    job_id = job.get("id")
    if job_id is None:
        raise ValueError("job has no id")
    if not _is_int(job_id):
        raise ValueError(f"job id must be an int, got {job_id!r}")
    job_type = job.get("type")
    if not isinstance(job_type, str) or not job_type:
        raise ValueError(f"job {job_id} has no type")
    if not isinstance(state, dict):
        raise TypeError(f"state must be a dict, got {type(state).__name__}")
    if not _is_int(pending_ticks) or pending_ticks < 0:
        raise ValueError(
            f"pending_ticks must be a non-negative int, got {pending_ticks!r}")
    if worker_id is not None and not _is_int(worker_id):
        raise ValueError(
            f"worker_id must be an int or None, got {worker_id!r}")
    _reachable = _reachable_ids(reachable)
    _probed = _probed_ids(probed)
    _path_unprobed = False

    reaction = job.get("reaction")
    if reaction is not None and not isinstance(reaction, str):
        raise ValueError(
            f"job {job_id} reaction must be a str or None, got {reaction!r}")
    checks: list[str] = []
    base = {"job_id": job_id, "job_type": job_type,
            "reaction": reaction, "pending_ticks": pending_ticks}

    def verdict(cause: str, detail: str, suggestion: str
                ) -> dict[str, Any]:
        return {**base, "cause": cause, "detail": detail,
                "suggestion": suggestion, "checks": list(checks)}

    # Suspended flag: fires at any age — the flag itself is the
    # problem. jobs.lua emits "suspend"; the assembler reads
    # "suspended", which jobs.lua never emits — honour both.
    suspended = job.get("suspend") or job.get("suspended")
    checks.append(f"suspend flag: {'set' if suspended else 'clear'}")
    if suspended:
        # VG-49 residual: the flag is real, so the cause stays
        # ``suspended`` — but when every dwarf who could take
        # the job is blocked from work (breaking/insane/
        # patient-resting), "resume it" alone is a futile fix
        # and, for a construction, "usually 'Could not find
        # path'" repeats the original VG-49 misattribution
        # (live: Logem category 0, canWalkBetween to workshop
        # #25 TRUE, construction jobs sat unclaimed). Name the
        # dwarf-side block alongside the flag. Positive
        # evidence only (_all_blocked): an able or unknown
        # citizen in the pool keeps the plain wording.
        _blocked = _all_blocked(job, state)
        _blocked_txt = ""
        if _blocked:
            _who = "; ".join(
                f"{c.get('name') or c.get('id')} ({r})"
                for c, r in _blocked[:3])
            _blocked_txt = (
                f" No dwarf who could take it as things stand "
                f"is able to work — {_who} — so resuming alone "
                "will not get "
                "it worked until stress recovers, the patient "
                "recovers, or migrants arrive.")
            for c, r in _blocked:
                checks.append(
                    f"citizen {c.get('name') or c.get('id')}: {r}")
        if job_type == "ConstructBuilding":
            _building = _building_for_construction(job, state)
            _building_id = _building.get("id") \
                if _building is not None else None
            _building_txt = (f"workshop building {_building_id}"
                             if isinstance(_building_id, int)
                             and not isinstance(_building_id, bool)
                             else "workshop building unknown")
            if job_id in _reachable:
                # VG-49: the path was probed reachable, so the
                # suspension is not a path problem now — the flag
                # is set (by the game, earlier) but the site is
                # reachable, so resume it instead of re-siting.
                _out = verdict(
                    "suspended",
                    f"Construction job {job_id} ({job_type}) at "
                    f"{job.get('pos')} ({_building_txt}) is "
                    "suspended, but a path to the site was probed "
                    "reachable — the suspension is not a path "
                    f"problem now.{_blocked_txt}",
                    f"Resume the job (action resume_job, job "
                    f"{job_id} — unsuspend it)."
                    + (" It will still sit unworked while no dwarf "
                       "is able to work." if _blocked else ""))
            elif _blocked:
                # No probe, but positive dwarf-side evidence:
                # do not assert the usual path cause — that is
                # the VG-49 misattribution with a flag on it.
                _out = verdict(
                    "suspended",
                    f"Construction job {job_id} ({job_type}) at "
                    f"{job.get('pos')} ({_building_txt}) is "
                    f"suspended.{_blocked_txt}",
                    f"Leave the job where it is — resuming it "
                    f"(action resume_job, job {job_id}) will not "
                    "get it built while no dwarf is able to work; "
                    "do not re-site it for lack of a path on this "
                    "evidence.")
            else:
                _out = verdict(
                    "suspended",
                    f"Construction job {job_id} ({job_type}) at "
                    f"{job.get('pos')} ({_building_txt}) is suspended "
                    "— a suspended construction is usually 'Could not "
                    "find path': no dwarf can reach the site.",
                    f"Resume the job once a path exists (action "
                    f"resume_job, job {job_id} — unsuspend), or cancel "
                    f"it and rebuild where a dwarf can reach it (a "
                    f"floor to stand on, a reachable area).")
            # VG-35b: the journal kind and the planner's blocked
            # decision name the job, its building and its position
            # from these fields — the detail alone is prose.
            _out["pos"] = job.get("pos")
            _out["building_id"] = _building_id
            return _out
        return verdict(
            "suspended",
            f"Job {job_id} ({job_type}"
            f"{' / ' + reaction if reaction else ''}) is suspended "
            f"after {pending_ticks} ticks — a suspended job never "
            f"runs until it is resumed.{_blocked_txt}",
            f"Resume the job (action resume_job, job {job_id} — "
            f"unsuspend it), or cancel it and re-queue it."
            + (" It will still sit unworked while no dwarf is "
               "able to work." if _blocked else ""))

    # Worker gone: a known worker id with no citizen carrying it.
    if worker_id is not None:
        citizen_ids = {c.get("id") for c in _citizens(state)}
        checks.append(f"worker {worker_id}: "
                      f"{'present' if worker_id in citizen_ids
                       else 'gone'}")
        if worker_id not in citizen_ids:
            return verdict(
                "worker_gone",
                f"Job {job_id} ({job_type}) was being worked by unit "
                f"{worker_id}, who is no longer among the citizens "
                "(dead, or left the map) — the job has no worker.",
                "Re-queue the job so another dwarf takes it.")
    else:
        checks.append("worker: none assigned")

    # A worker assigned means the job is in progress, however old
    # it is — a brew takes ~2600 ticks once worked, and the stocks
    # a running job reads are not its own inputs any more. Never
    # diagnose an in-progress job on materials or labor.
    if worker_id is not None:
        return None

    # The rest need the age gate: a young job with no worker is
    # just waiting its turn, not stuck.
    if pending_ticks < STUCK_AFTER_TICKS:
        return None

    # Workshop missing: a workshop job whose workshop is gone.
    workshop = _workshop_for(job)
    if workshop is not None:
        subtypes = {b.get("subtype") for b in _buildings(state)}
        at_pos = _building_at(job.get("pos"), state)
        checks.append(
            f"workshop {workshop}: "
            f"{'present' if workshop in subtypes else 'absent'}; "
            f"building at job pos: "
            f"{at_pos.get('subtype') if at_pos else 'none'}")
        if workshop not in subtypes:
            return verdict(
                "workshop_missing",
                f"Job {job_id} ({job_type}"
                f"{' / ' + reaction if reaction else ''}) needs a "
                f"{workshop}, but no {workshop} exists in the fort "
                f"— it was never built or was destroyed.",
                f"Build a {workshop.lower()} (action build, workshop "
                f"{workshop.lower()}) before re-queueing the job.")
        if at_pos is not None and at_pos.get("subtype") != workshop:
            return verdict(
                "workshop_missing",
                f"Job {job_id} ({job_type}"
                f"{' / ' + reaction if reaction else ''}) needs a "
                f"{workshop}, but the building at its position is a "
                f"{at_pos.get('subtype')} — the workshop it belonged "
                "to is gone.",
                f"Build a {workshop.lower()} (action build, workshop "
                f"{workshop.lower()}) before re-queueing the job.")
        if at_pos is None:
            return verdict(
                "workshop_missing",
                f"Job {job_id} ({job_type}"
                f"{' / ' + reaction if reaction else ''}) needs a "
                f"{workshop}, but no building stands at its "
                f"position {job.get('pos')} — the workshop was "
                "destroyed or deconstructed.",
                f"Build a {workshop.lower()} (action build, workshop "
                f"{workshop.lower()}) before re-queueing the job.")

    # No material: the job's inputs are absent from stocks.
    # AND over one set for most jobs; OR over sets for a job in
    # _JOB_MATERIAL_ALTERNATIVES (LP-26: a MakeCrafts runs on
    # stone OR wood). A set is covered when every row is known
    # and sufficient; a row whose stock key is missing or
    # unreadable covers nothing and proves nothing (a failed
    # collect must not invent a shortage — same rule as
    # materials._alternative_covered). The job is short only
    # when NO set is covered AND at least one set has a known
    # short row; the verdict then names every short set (each
    # with its fix), so a wood-only fort is never told its craft
    # "needs 1 stone" while stone 0 / wood 85 would run it.
    stocks = _stocks(state)
    from . import materials as _materials_mod
    _alt = _JOB_MATERIAL_ALTERNATIVES.get(job_type)
    _sets = _alt if _alt is not None else [_materials_for(job)]
    _covered_any = False
    _short_sets: list[tuple[str, int, str, int]] = []
    for _set in _sets:
        _set_covered = True
        _set_short: Optional[tuple[str, int, str, int]] = None
        for stock_key, per_job, label in _set:
            if stock_key not in stocks and not (
                    stock_key == "cookable_stacks"
                    and "raw_food_stacks" in stocks):
                checks.append(f"material {stock_key}: not in stocks")
                _set_covered = False
                continue
            # Reach-probed rows read REACHABLE stock when
            # known (RR3-1 textiles, RR4-4 wood/stone/...,
            # materials.stock_count), so a job suspended for
            # cavern stock diagnoses no_material instead of
            # queue_wait. Other rows keep the raw headline:
            # stock_count derives brewable/cookable from
            # by_material and would read a directly-carried
            # headline as unknown.
            from .thread_reach import REACH_KEYS as _REACH_KEYS
            if stock_key in _REACH_KEYS:
                have = _materials_mod.stock_count(stocks, stock_key)
            else:
                have = stocks.get(stock_key)
            if have is None and stock_key == "cookable_stacks":
                # Collect predating cookable_stacks: raw is the
                # old number (over-approves, never invents a
                # shortage the old collect could not see).
                have = stocks.get("raw_food_stacks")
            if not _is_int(have):
                checks.append(f"material {stock_key}: unreadable")
                _set_covered = False
                continue
            checks.append(
                f"material {stock_key}: {have} (needs {per_job})")
            if have < per_job:
                _set_covered = False
                if _set_short is None:
                    _set_short = (stock_key, per_job, label, have)
        if _set_covered:
            _covered_any = True
            break
        if _set_short is not None:
            _short_sets.append(_set_short)
    if not _covered_any and _short_sets:
        _needs = "; ".join(
            f"{label} (stocks show {have})"
            for _key, _per, label, have in _short_sets)
        _fixes = " Or: ".join(
            _material_fix(job, _key) for _key, _per, _label, _have
            in _short_sets)
        return verdict(
            "no_material",
            f"Job {job_id} ({job_type}"
            f"{' / ' + reaction if reaction else ''}) needs "
            f"{_needs} — the job cannot run until the material "
            f"exists.",
            _fixes)

    # Queue wait (stuck-brew-jobs, 2026-12-06): a sibling of
    # the same type + reaction is being worked at the same
    # workshop right now. The sibling in progress PROVES the
    # workshop is reachable — no probe needed — and this job is
    # next in line, not stuck. Checked after materials (a job
    # that cannot run even at the front of the queue is a
    # material problem, not a queue wait) and before labor: a
    # working sibling means a holder exists, so the labor
    # verdicts below cannot fire for it. Fires whether the
    # holders are idle or all busy — the queue drains either
    # way, and the wait is the same wait.
    _sibling = _sibling_in_progress(job, state, workers)
    if _sibling is not None:
        _sib_job, _sib_worker = _sibling
        _sib_id = _sib_job.get("id")
        _sib_name = _sib_worker.get("name") \
            or _sib_worker.get("id")
        _at_building = _building_at(job.get("pos"), state)
        _at_id = _at_building.get("id") \
            if _at_building is not None else None
        _at_txt = (f"{workshop} #{_at_id}"
                   if _is_int(_at_id) else workshop)
        checks.append(
            f"queue: sibling job {_sib_id} in progress at "
            f"{_at_txt} (worker {_sib_name})")
        return verdict(
            "queue_wait",
            f"Job {job_id} ({job_type}"
            f"{' / ' + reaction if reaction else ''}) has sat "
            f"unassigned for {pending_ticks} ticks, but job "
            f"{_sib_id} is being worked at the same {_at_txt} "
            f"by {_sib_name} — the queue is draining and this "
            "job is next in line, not stuck.",
            "Leave the job where it is — it will start when the "
            "job ahead of it finishes. Do not queue more of the "
            "same job at this workshop; a deeper queue only "
            "waits longer.")

    # No worker / dwarf-side (VG-49 + LP-5): the dwarf-side
    # state first. When every holder of the labor is blocked
    # from work (breaking/insane/patient-resting, idle or on a
    # self-care job — _blocked_reason), the stall is the dwarf,
    # not the site (live: journal 15751, job #5982; LP-5: the
    # sole citizen was the resting patient, so RecoverWounded
    # sat "unknown"). The same verdict pre-empts no_worker when
    # nobody holds the labor but every citizen is blocked:
    # telling the model to enable a labor on the patient is a
    # futile fix. Only positive evidence counts: a citizen with
    # no stress record, sane mood and no Rest job is unknown,
    # never blocked; a blocked citizen busy on a work job is
    # queueing (VG-34), not blocked.
    labor = _labor_for(job, state)
    if labor is not None:
        holders = _labor_holders(labor, state)
        checks.append(f"labor {labor}: {len(holders)} holder(s)")
        _pool = holders if holders else _citizens(state)
        _blocked = [(c, _blocked_reason(c)) for c in _pool]
        _blocked = [(c, r) for c, r in _blocked if r is not None]
        for c, reason in _blocked:
            checks.append(
                f"{'holder' if holders else 'citizen'} "
                f"{c.get('name') or c.get('id')}: {reason}")
        if _pool and len(_blocked) == len(_pool):
            _who = "; ".join(
                f"{c.get('name') or c.get('id')} ({r})"
                for c, r in _blocked[:3])
            _cause = _dwarf_side_cause([r for _c, r in _blocked])
            _labor_txt = (
                f"every holder of the {labor} labor is unable "
                "to work" if holders else
                f"no citizen has the {labor} labor enabled and "
                "every citizen in the fort is unable to work, "
                "so enabling it on one of them would not help")
            return verdict(
                _cause,
                f"Job {job_id} ({job_type}"
                f"{' / ' + reaction if reaction else ''}) has sat "
                f"unassigned for {pending_ticks} ticks, but "
                f"{_labor_txt} — {_who}. A dwarf in this state "
                "takes no work jobs (breakdowns cancel jobs; an "
                "insane dwarf takes none; a resting patient "
                "cannot treat himself), so the job sits for a "
                "dwarf-side reason, not a site-side one.",
                "Leave the job where it is — the site is not "
                "the problem. No dwarf can work until the "
                "patient recovers, stress recovers, or migrants "
                "arrive; do not queue more of the same job.")
        if not holders:
            return verdict(
                "no_worker",
                f"Job {job_id} ({job_type}"
                f"{' / ' + reaction if reaction else ''}) needs a "
                f"dwarf with the {labor} labor, but no citizen has "
                f"it enabled — nobody can ever take the job.",
                f"Enable the {labor} labor on a citizen (action "
                f"labor_toggle, labor {labor}).")
        idle = [h for h in holders
                if h.get("idle") is True
                and _blocked_reason(h) is None]
        checks.append(f"labor {labor}: {len(idle)} able holder(s) idle")
        if idle:
            # A probed path excludes the no-path verdict: the
            # cause is not in the state, so fall through to
            # unknown with the probe result in the checks.
            # (stuck-brew-jobs, 2026-12-06: not_taken is now a
            # PROBED verdict — it fires only when the daemon
            # probed the path from every idle holder and found
            # none. Without a probe the job falls through to
            # unknown instead: the old default blamed a path
            # the diagnoser never tested.)
            if job_id in _reachable:
                checks.append(
                    f"path: probed reachable to job {job_id}")
            elif job_id in _probed:
                names = ", ".join(
                    str(h.get("name") or h.get("id")) for h in idle[:3])
                # A highly stressed (category 1) idle holder is a
                # competing hypothesis, not silently folded into
                # the path claim: he can still work, but breakdowns
                # can also keep him from it.
                _stressed = [h for h in idle
                             if _stress_category(h) == 1]
                _stress_note = ""
                if _stressed:
                    _snames = ", ".join(
                        str(h.get("name") or h.get("id"))
                        for h in _stressed[:3])
                    _stress_note = (
                        f" {_snames} "
                        f"{'is' if len(_stressed) == 1 else 'are'} "
                        "highly stressed (stress category 1), which "
                        "can also keep a dwarf from working.")
                checks.append(
                    f"path: probed from every idle holder, no path "
                    f"to job {job_id}")
                return verdict(
                    "not_taken",
                    f"Job {job_id} ({job_type}) has sat unassigned for "
                    f"{pending_ticks} ticks, but {names} "
                    f"{'has' if len(idle) == 1 else 'have'} the {labor} "
                    "labor and is idle — the path to the job was "
                    "probed from every idle holder and no path was "
                    f"found, so the job is unreachable (no path)."
                    f"{_stress_note}",
                    "Check the site is reachable (a floor to stand on, "
                    "a path to it) and re-site the job if it is not.")
            else:
                # Never probed: no no-path verdict without a
                # probe — fall through to unknown, and say so.
                checks.append(
                    f"path: pathing was not probed for job {job_id}")
                _path_unprobed = True
            # A probed path — or an unprobed one — falls through
            # to unknown below — do NOT return None here (the
            # busy-queue return is the else branch).
        else:
            # No able idle holder, and not every holder is
            # blocked: an able holder is busy on a work job, so
            # this job is waiting in his queue, not stuck.
            return None

    # No labor attributable from this job and nothing else
    # matched: unknown, with the audit trail of what was checked.
    # (VG-33: ConstructBuilding DOES have a labor gate, but it is
    # material-determined and the job record carries no material,
    # so no labor is attributable here — the string says that,
    # not "no gate". GiveWater likewise has no labor token.)
    # VG-49 + LP-5: a labor-less job on a fort where every
    # citizen is blocked from work (breaking/insane/patient-
    # resting, idle or on a self-care job) stalls for the same
    # dwarf-side reason as the labor branch above (live:
    # construction jobs #5953/#5977/#5983 on the 1-dwarf fort;
    # LP-5: GiveWater for the sole resting patient) — name it
    # instead of "unknown". A citizen busy on a work job is
    # working, so his queue is the explanation (VG-34 stays
    # unknown).
    if labor is None:
        checks.append("labor: no labor attributable from this job")
        _all = _citizens(state)
        _blocked_all = [(c, _blocked_reason(c)) for c in _all]
        if _all and all(r is not None for _c, r in _blocked_all):
            _who = "; ".join(
                f"{c.get('name') or c.get('id')} is {r}"
                for c, r in _blocked_all[:3])
            return verdict(
                _dwarf_side_cause([r for _c, r in _blocked_all
                                   if r is not None]),
                f"Job {job_id} ({job_type}"
                f"{' / ' + reaction if reaction else ''}) has sat "
                f"unassigned for {pending_ticks} ticks and no labor "
                "can be attributed to it from the job alone — but "
                "every citizen in the fort is unable to work "
                f"({_who}), so the job sits for the same "
                "dwarf-side reason, not a site-side one.",
                "Leave the job where it is — the site is not the "
                "problem. The fort has no able dwarf until the "
                "patient recovers, stress recovers, or migrants "
                "arrive; do not queue more of the same job.")
    _path_txt = ""
    _suggestion = (
        "Inspect the job live (its position, its building, whether "
        "a dwarf can path to it) — the state carries no fact that "
        "explains it.")
    if job_id in _reachable:
        _path_txt = (" The path to the job was probed reachable, so "
                     "no-path is ruled out.")
        _suggestion = (
            "Inspect the job live — the path was probed reachable "
            "and an able dwarf is idle, so the state carries no "
            "fact that explains it.")
    elif _path_unprobed:
        _path_txt = (" Pathing was not probed, so no no-path "
                     "verdict can be given.")
    return verdict(
        "unknown",
        f"Job {job_id} ({job_type}"
        f"{' / ' + reaction if reaction else ''}) has sat "
        f"unassigned for {pending_ticks} ticks and none of the "
        f"known causes matched.{_path_txt}",
        _suggestion)


def _material_fix(job: dict[str, Any], stock_key: str) -> str:
    """The corrective action for a missing material, in plain
    words. The strings come from materials.JOB_MATERIALS' gather
    fields (the harness's own verified fixes)."""
    if stock_key == "brewable_plants":
        return ("Gather plants first (action designate_gather on a "
                "shrub-rich box — needs a dwarf with the HERBALIST "
                "labor).")
    if stock_key == "brewable_stacks":
        # Same fix as the unit row: more plants means more stacks
        # (gathered shrubs arrive as separate stacks).
        return ("Gather plants first (action designate_gather on a "
                "shrub-rich box — needs a dwarf with the HERBALIST "
                "labor).")
    if stock_key == "empty_barrels":
        return ("Queue make_barrel at the carpenter (action "
                "queue_job, job make_barrel — 1 wood each).")
    if stock_key == "wood_units":
        return ("Chop trees first (action designate_chop — needs a "
                "dwarf with the CUTWOOD labor).")
    if stock_key == "stone_units":
        return ("Dig for stone first (the deep-stone dig — stone "
                "comes from below the surface).")
    if stock_key in ("cookable_stacks", "raw_food_stacks"):
        return ("Gather plants (action designate_gather), fish, or "
                "hunt — a meal needs 1 cookable food stack.")
    if stock_key == "food_stacks":
        return ("Gather plants (action designate_gather), fish, or "
                "hunt — a meal needs 1 cookable food stack.")
    return "Obtain the missing material, then re-queue the job."


class SuspendedJobDiagnoser:
    """Track jobs across snapshots and diagnose the stuck ones.

    One instance per run. Feed it with :meth:`observe` once per
    snapshot, in tick order. It returns a list of diagnosis dicts
    (see :func:`diagnose_job`) for jobs whose diagnosis is new or
    changed since the last call, else ``[]``. A job diagnosed on
    one tick is not re-reported on the next unless its cause
    changes — the daemon does not need the same diagnosis every
    tick. :meth:`stuck_now` returns every currently stuck job with
    its latest diagnosis.

    VG-35b: a suspended ConstructBuilding job is tracked
    separately from the diagnosis (``_suspended_cb``) so its
    ending is visible too, not just its appearance — the old
    shape journaled the suspension once and dropped the record
    silently when the flag cleared. :meth:`observe` records a
    clearance when the flag clears while the job still exists
    (outcome ``resumed`` — resumed or unsuspended by whoever
    cleared it) or when the job leaves the jobs list (outcome
    ``gone`` — cancelled or completed; the daemon disambiguates
    with the bus job_cancelled text and the building). Drain
    them with :meth:`suspended_construction_clearances`, once
    per tick, right after :meth:`observe`.

    Part (b) v1: the daemon hands :meth:`observe` the set of
    job ids it has auto-suppressed, and :meth:`stuck_now`
    excludes them — a suppressed job is not stuck any more, it
    is suppressed (design §6.5: one job, one line, never two).
    The diagnoser still ages suppressed jobs (``_first_seen``
    keeps them) so the registry's pending time stays honest.
    """

    def __init__(self) -> None:
        # job id -> first tick it was seen pending.
        self._first_seen: dict[int, int] = {}
        # job id -> last diagnosis dict, for change detection.
        self._diagnosed: dict[int, dict[str, Any]] = {}
        # Part (b) v1: the daemon's suppressed job ids, from
        # the last observe call — stuck_now() excludes them.
        self._suppressed_ids: set[int] = {}
        # VG-35b: job id -> the suspended-construction record
        # (job id, building id, pos, cause, first tick seen
        # suspended), for jobs currently diagnosed suspended
        # with type ConstructBuilding.
        self._suspended_cb: dict[int, dict[str, Any]] = {}
        # VG-35b: clearance records since the last drain (see
        # suspended_construction_clearances).
        self._cb_clearances: list[dict[str, Any]] = []

    def __len__(self) -> int:
        return len(self._first_seen)

    def reset(self) -> None:
        """Clear all state: tracked jobs, diagnoses, and the
        suppressed set."""
        self._first_seen.clear()
        self._diagnosed.clear()
        self._suppressed_ids.clear()
        self._suspended_cb.clear()
        self._cb_clearances.clear()

    def stuck_now(self) -> list[dict[str, Any]]:
        """Every currently stuck job with its latest diagnosis,
        excluding the daemon's suppressed jobs (part (b) v1):
        a suppressed job is reported as suppressed, never as
        stuck — one job, one line, never two."""
        return [dict(d) for d in self._diagnosed.values()
                if d.get("job_id") not in self._suppressed_ids]

    def suspended_construction_clearances(self) -> list[dict[str, Any]]:
        """Drain the suspended-construction clearances recorded
        by the last :meth:`observe` call, oldest first.

        Each record is ``{"job_id", "job_type", "building_id",
        "pos", "cause", "outcome", "tick", "first_tick",
        "worker_id"}`` where ``outcome`` is ``resumed`` (the
        suspend flag cleared while the job still exists — the
        worker id is the dwarf on it now, or None) or ``gone``
        (the job left the jobs list — cancelled or completed,
        worker None). An empty list means nothing cleared. The
        drain empties the buffer: a clearance is reported once.
        """
        out = list(self._cb_clearances)
        self._cb_clearances.clear()
        return out

    def observe(self, state: dict[str, Any],
                workers: Optional[dict[Any, Any]] = None,
                reachable: Any = None,
                probed: Any = None,
                suppressed: Any = None
                ) -> list[dict[str, Any]]:
        """Observe one snapshot. Returns the new or changed
        diagnoses (possibly empty).

        ``workers`` is the optional probe_postings mapping (job id
        -> worker unit id); without it, workers are read from the
        citizens' current-job fields. ``reachable`` is the
        optional reachability probe result (job ids with a
        verified path — see :func:`diagnose_job`); without it
        the diagnoser has no probe result to report, and the
        breaking_point check (from the citizens' own stress/mood
        records) is what carries a breaking fort. ``probed`` is
        the optional probe-coverage result (job ids whose path
        was actually probed from every idle sane holder, with no path
        found — see :func:`diagnose_job`): only a job in it may
        receive the ``not_taken`` verdict; an unprobed job with
        an idle holder reads ``unknown`` instead. Both sets are
        validated like ``suppressed`` (a non-collection raises
        TypeError); a non-int entry inside either is skipped.
        ``suppressed`` is the optional set of job ids the daemon
        has auto-suppressed (part (b) v1): it is remembered for
        :meth:`stuck_now`, which excludes those jobs — a
        suppressed job is not stuck any more. The set is
        validated like ``reachable`` (a non-collection raises
        TypeError); a non-int entry inside it is skipped.
        """
        if not isinstance(state, dict):
            raise TypeError(
                f"state must be a dict, got {type(state).__name__}")
        status = state.get("status")
        if not isinstance(status, dict):
            raise ValueError("state has no status section")
        tick = status.get("year_tick")
        if not _is_int(tick):
            raise ValueError(
                f"status has no integer year_tick, got {tick!r}")
        jobs = state.get("jobs")
        if not isinstance(jobs, dict):
            raise ValueError("state has no jobs section")
        self._suppressed_ids = _suppressed_ids(suppressed)
        job_list = jobs.get("list") or []
        if not isinstance(job_list, list):
            raise ValueError(
                f"jobs.list must be a list, got {type(job_list).__name__}")

        seen: set[int] = set()
        new: list[dict[str, Any]] = []
        _reachable = _reachable_ids(reachable)
        _probed = _probed_ids(probed)
        for job in job_list:
            if not isinstance(job, dict):
                raise TypeError(
                    f"job must be a dict, got {type(job).__name__}")
            job_id = job.get("id")
            if job_id is None:
                raise ValueError("job has no id")
            if not _is_int(job_id):
                raise ValueError(
                    f"job id must be an int, got {job_id!r}")
            if job_id in seen:
                # A duplicated id in one snapshot: take the first,
                # ignore the rest (a data anomaly, not malformed
                # input to this call).
                continue
            seen.add(job_id)
            first = self._first_seen.get(job_id)
            if first is None or tick < first:
                # New job, or the tick went backwards (a reload):
                # rebase instead of reporting a huge pending time.
                first = tick
                self._first_seen[job_id] = first
            pending = tick - first
            worker_id = _worker_for(job_id, state, workers)
            diagnosis = diagnose_job(job, state, pending,
                                     worker_id=worker_id,
                                     reachable=_reachable,
                                     probed=_probed,
                                     workers=workers)
            previous = self._diagnosed.get(job_id)
            # VG-35b: a suspended construction's ending is a
            # clearance, not a silent drop. The suspended verdict
            # fires whenever the flag is set, so a tracked job
            # whose diagnosis is now None — or any cause other
            # than suspended — has had its flag cleared.
            if job_id in self._suspended_cb and (
                    diagnosis is None
                    or diagnosis.get("cause") != "suspended"):
                record = self._suspended_cb.pop(job_id)
                self._cb_clearances.append({
                    **record, "outcome": "resumed", "tick": tick,
                    "worker_id": worker_id})
            if diagnosis is not None \
                    and diagnosis.get("cause") == "suspended" \
                    and diagnosis.get("job_type") \
                    == "ConstructBuilding":
                # (Re-)record the suspended construction; the
                # first tick stays the first sighting, and a
                # re-read may now resolve the building id.
                record = self._suspended_cb.get(job_id)
                if record is None:
                    self._suspended_cb[job_id] = {
                        "job_id": job_id,
                        "job_type": "ConstructBuilding",
                        "building_id": diagnosis.get("building_id"),
                        "pos": diagnosis.get("pos"),
                        "cause": "suspended",
                        "first_tick": tick}
                else:
                    record["building_id"] = \
                        diagnosis.get("building_id")
                    record["pos"] = diagnosis.get("pos")
            if diagnosis is None:
                # Not stuck (any more): drop a stale diagnosis.
                self._diagnosed.pop(job_id, None)
                continue
            if previous is None or previous.get("cause") != \
                    diagnosis.get("cause"):
                self._diagnosed[job_id] = diagnosis
                new.append(dict(diagnosis))
            else:
                # Same cause: refresh the record (pending_ticks
                # grows) without re-reporting it.
                self._diagnosed[job_id] = diagnosis
        # Jobs no longer in the list completed or were cancelled:
        # stop tracking them.
        for job_id in list(self._first_seen):
            if job_id not in seen:
                del self._first_seen[job_id]
                self._diagnosed.pop(job_id, None)
                # VG-35b: a suspended construction that leaves
                # the list is a clearance too — cancelled or
                # completed (the daemon disambiguates).
                if job_id in self._suspended_cb:
                    record = self._suspended_cb.pop(job_id)
                    self._cb_clearances.append({
                        **record, "outcome": "gone", "tick": tick,
                        "worker_id": None})
        return new

    def probe_candidates(self, state: dict[str, Any]
                         ) -> list[dict[str, Any]]:
        """Jobs whose path the daemon should probe this tick
        (stuck-brew-jobs, 2026-12-06).

        The only jobs where a probe changes the verdict: past
        the age gate, unassigned, with attributable labor and at
        least one idle sane holder — the jobs the idle-holder branch
        of :func:`diagnose_job` would otherwise guess at. Each
        candidate carries what the daemon's probe needs: the job
        id, type and reaction, the idle holders' positions
        (probe origins — holders with no usable pos are dropped,
        and a job with no usable origin is not a candidate), and
        the probe footprint (``_job_footprint``: the building
        rect when it resolves, else 1x1 at the job pos). An insane
        holder is never an origin (LP-21: mood 5/6/7 — he takes
        no orders, so probing a path for him wastes the probe and
        can misattribute his stall to pathing instead of the
        dwarf).

        Shares :meth:`observe`'s aging step (idempotent rebase):
        a call here records first-seen ticks exactly as observe
        does, so a probe_candidates call before observe in the
        same tick does not reset the pending clock — the daemon
        calls this, probes, then observe() with the results. A
        suspended job is never a candidate (its verdict is the
        flag, not the path); a job with a worker is in progress.
        Worker detection uses the citizens' current-job fields
        (the probe runs before observe, and the daemon hands
        observe no workers map either). A state with no jobs
        section, or a malformed job in the list, raises like
        observe — the caller degrades to no probe; a missing
        units/buildings/stocks section reads as no candidates,
        never a raise.
        """
        if not isinstance(state, dict):
            raise TypeError(
                f"state must be a dict, got {type(state).__name__}")
        status = state.get("status")
        if not isinstance(status, dict):
            raise ValueError("state has no status section")
        tick = status.get("year_tick")
        if not _is_int(tick):
            raise ValueError(
                f"status has no integer year_tick, got {tick!r}")
        jobs = state.get("jobs")
        if not isinstance(jobs, dict):
            raise ValueError("state has no jobs section")
        job_list = jobs.get("list") or []
        if not isinstance(job_list, list):
            raise ValueError(
                f"jobs.list must be a list, got {type(job_list).__name__}")
        candidates: list[dict[str, Any]] = []
        for job in job_list:
            if not isinstance(job, dict):
                raise TypeError(
                    f"job must be a dict, got {type(job).__name__}")
            job_id = job.get("id")
            if job_id is None:
                raise ValueError("job has no id")
            if not _is_int(job_id):
                raise ValueError(
                    f"job id must be an int, got {job_id!r}")
            first = self._first_seen.get(job_id)
            if first is None or tick < first:
                # New job, or the tick went backwards (a reload):
                # rebase, exactly as observe does.
                first = tick
                self._first_seen[job_id] = first
            if tick - first < STUCK_AFTER_TICKS:
                continue
            if job.get("suspend") or job.get("suspended"):
                continue
            if _worker_for(job_id, state, None) is not None:
                continue
            labor = _labor_for(job, state)
            if labor is None:
                continue
            # LP-21 + LP-5: an insane or breaking-point holder
            # takes no work, so he is never a probe origin —
            # probing a path for him wastes the probe and can
            # misattribute his stall to pathing. When he is the
            # only idle holder, the job is not a candidate.
            idle = [h for h in _labor_holders(labor, state)
                    if h.get("idle") is True
                    and _unavailable_reason(h) is None]
            if not idle:
                continue
            origins: list[dict[str, Any]] = []
            for holder in idle:
                pos = holder.get("pos")
                if (isinstance(pos, (list, tuple))
                        and len(pos) == 3
                        and all(_is_int(v) for v in pos)):
                    origins.append({
                        "id": holder.get("id"),
                        "name": holder.get("name"),
                        "pos": [pos[0], pos[1], pos[2]]})
            if not origins:
                continue
            footprint = _job_footprint(job, state)
            if footprint is None:
                continue
            candidates.append({
                "job_id": job_id,
                "job_type": job.get("type"),
                "reaction": job.get("reaction"),
                "pos": job.get("pos"),
                "footprint": footprint,
                "holders": origins})
        return candidates

