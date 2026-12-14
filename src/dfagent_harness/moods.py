"""Strange moods and artifacts (R2-17, harness-level).

Pure logic over the observe state dicts; no DFHack/RPC calls, no clock,
no harness imports. The daemon calls it and acts on the verdicts; the
wiring lives in docs/integrations/INTEGRATION-R2-17.md (the coordinator does it at merge
time).

Grounded in docs/ADVANCED_MECHANICS.md section 5 and the DF wiki
"Strange mood" / "Legendary artifact" pages, read 2026-11-28. The
game's rules the module enforces (not mine):

* A mood needs >= 20 dwarves in the fortress; at most one mood active
  at a time; artifact caps apply (max artifacts = the lower of
  items-created / 100, or revealed subterranean tiles / 2304). The
  live fort has 7 citizens, so a real mood can only be verified live
  synthetically (DFHack ``strangemood -force -unit -type <type>
  -skill <skill>``) or on a bigger fort. Never claim a live mood
  verification that did not happen.
* One mood per dwarf per lifetime. On-duty military (other than
  Recruit) cannot enter moods; children can, babies cannot.
* Stages: announcement (does not pause the game) -> claim a workshop
  matching the dwarf's highest "moodable" skill (they kick out any
  dwarf using it; if no appropriate workshop exists or is accessible
  they do not claim one -- a moody dwarf cannot build a workshop
  themselves; another dwarf must build it) -> gather materials in
  order (you must provide the next one before they continue) ->
  construction (the game pauses and centers; usually +20,000 XP in
  the skill -> Legendary, except possessed, which gains no XP).
  Which workshop the dwarf claims follows their highest moodable
  skill, and skills ARE in the citizen record (units.lua, ``skill``
  = df.job_skill name, ``rating_num``), so the plan can name the
  workshop to build before the claim lands. The skill -> workshop
  table (MOODABLE_SKILL_TO_WORKSHOP) uses the fixture's job_skill
  names; a skill whose moodability is uncertain (siege engineering,
  engraving, spinning) is left out rather than guessed -- the plan
  then waits for the claim instead of building the wrong workshop.
* Demands: the first demand follows the mood skill (stoneworkers ->
  boulders, woodworkers -> logs, leatherworkers/tanners -> leather,
  weavers/clothiers -> cloth, metalworkers -> metal bars, gem
  cutters/setters -> rough gems, glassmakers -> raw glass, bone
  carvers -> bones). Then 1-3 base items + up to 7 decoration items
  (wood logs, metal bars, small gems, rock blocks, rough gems,
  boulders, bones, leather, cloth, raw glass). Fey states demands
  plainly; secretive sketches pictures (examine the claimed workshop
  while the dwarf waits inside); possessed mutters cryptically.
  Preferences matter (metalworkers demand adamantine/divine metals if
  available, else a preferred metal if ever smelted).
* Failure: insane after exactly 50,000 ticks (~41.66 days) of idling
  without the required workshop or item. The countdown resets after
  every item brought and does not run while fetching, working, or
  traveling. Insanity: stark raving mad, melancholy, catatonic
  (harmless) or berserk (attacks everybody). Any insane dwarf "will
  soon die, one way or another." A mood also fails immediately if the
  claimed magma forge loses power, the claimed workshop is
  deconstructed/destroyed/toppled, or a permanent building material
  of the claimed workshop is forbidden. Moody dwarves do not eat,
  drink, or sleep.
* Types: Fey (plain demands), Secretive (sketches), Possessed
  (cryptic, no XP gain), Fell (claims a butcher's/tanner's shop,
  murders the nearest dwarf, bone/leather object; only highly
  stressed dwarves), Macabre (like fell but no murder; needs bones,
  skulls, or vermin remains; only highly stressed dwarves).
* The artifact: unique, named, unsurpassable quality; at most one
  per dwarf per lifetime. Weapons/armor get a x3 quality bonus to
  accuracy/deflection (vs x2 masterwork); blades are not sharper and
  do no more damage; artifact weapons never dull. Artifact clothing
  is immune to wear. Artifact doors/hatches are indestructible,
  instantly-lockable gates, immune to building destroyers. Artifact
  furniture greatly raises room value. The creator gets a very strong
  happy thought plus partial immunity to insanity from prolonged
  stress.

What the module consumes: citizens from ``state["units"]["citizens"]``
(units.lua) -- each with ``id``, ``name``, ``profession``, ``age``,
``mood`` (raw int, -1 = none), ``mood_name`` ("none" when no mood),
``job`` (``{"type", "id", "pos"}`` or None), ``skills``; buildings
from ``state["buildings"]["list"]`` (buildings.lua) -- each with
``id``, ``type``, ``subtype``, ``center``; stocks from
``state["stocks"]`` (stocks.lua) -- ``wood_units``,
``metal_bar_units``, ``cloth_units``, ``thread_units``,
``stone_units``, ``by_material`` and ``items.by_type``.

What it cannot see yet (returns "unknown" with the reason, never a
guess): the artifact list (no artifact read-back exists -- see
ARTIFACT_READBACK_SPEC), the dwarf's highest moodable skill (no
``unit.mood_skill`` field was found anywhere), and the exact
``df.mood_type`` enum spellings (the repo fixture carries no
mood_type enum; mood names are treated as opaque strings and
matched case-insensitively against the five wiki names). The
demanded materials ARE readable now: ``lua/mood.lua`` reads the
mood job's ``job_items`` (MOOD_DEMAND_SPEC) and
:func:`parse_mood_probe` validates its output.
"""

from typing import Any, Optional

# A mood needs at least this many dwarves in the fortress (wiki).
MOOD_MIN_POPULATION = 20

# Ticks of idling without the required workshop or item before the
# dwarf goes insane (wiki: exactly 50,000, ~41.66 days). The
# countdown resets after every item brought and does not run while
# fetching, working, or traveling.
INSANITY_TICKS = 50000

# Warn the model when the insanity countdown is this close to firing.
INSANITY_WARN_TICKS = 10000

# Mood job types from the runtime fixture
# (tests/fixtures/runtime-enums-0.47.05-r8.json, "job_types").
MOOD_JOB_TYPES = frozenset({
    "SeekArtifact",
    "StrangeMoodCrafter",
    "StrangeMoodJeweller",
    "StrangeMoodForge",
    "StrangeMoodMagmaForge",
    "StrangeMoodBrooding",
    "StrangeMoodFell",
    "StrangeMoodCarpenter",
    "StrangeMoodMason",
    "StrangeMoodBowyer",
    "StrangeMoodTanner",
    "StrangeMoodWeaver",
    "StrangeMoodGlassmaker",
    "StrangeMoodMechanics",
})

# The StrangeMood* jobs (a claimed workshop); SeekArtifact is the
# separate gathering job and is not in this set.
STRANGE_MOOD_JOBS = frozenset(t for t in MOOD_JOB_TYPES
                              if t.startswith("StrangeMood"))

# The five mood types, as the wiki names them. "Fey" is verified
# live (2026-12-04, a forced mood read mood_name "Fey" through
# units.lua's tostring(df.mood_type[...])) — the other four runtime
# spellings are UNVERIFIED (the repo fixture carries no mood_type
# enum); mood_name is treated as an opaque string and matched
# case-insensitively against these. Anything else is "unknown",
# never guessed.
KNOWN_MOOD_TYPES = ("Fey", "Secretive", "Possessed", "Fell", "Macabre")

#: The failed-mood ids/names (LP-21): df.mood_type 5 Melancholy,
#: 6 Raving, 7 Berserk — a dwarf in one of these is insane, not
#: moody, and takes no orders. This is the ONE canonical copy of
#: the rule (lp21-shared-helper): the per-module copies in idle,
#: planner, slab, stress, stress_relief, suspended_job and ui
#: are deleted, and those modules import is_insane /
#: insane_mood_name from here instead. The collect labels the
#: citizen record both ways (``mood`` int and ``mood_name`` str);
#: either one naming an insane mood counts — see is_insane.
INSANE_MOOD_ID_TO_NAME = {5: "Melancholy", 6: "Raving", 7: "Berserk"}
INSANE_MOOD_IDS = frozenset(INSANE_MOOD_ID_TO_NAME)
INSANE_MOOD_NAMES = frozenset(INSANE_MOOD_ID_TO_NAME.values())
_INSANE_MOOD_IDS = INSANE_MOOD_IDS
#: Lowercase spellings, for detect_moods only: the collect's
#: mood_name spelling varies in case there, so detect_moods
#: matches case-insensitively (and strip-tolerantly). NOT the
#: canonical set — the LP-21 rule (is_insane) matches the exact
#: title-case names above.
_INSANE_MOOD_NAMES_LOWER = frozenset({"melancholy", "raving",
                                       "berserk"})


def is_insane(citizen: Any) -> bool:
    """True when a citizen record carries an insane mood (LP-21).

    The collect labels the mood both ways (``mood`` int and
    ``mood_name`` str); either one naming Melancholy / Raving /
    Berserk counts. A missing or malformed mood reads as sane —
    fail open: an unreadable record must never raise here and
    never silently exclude a dwarf who might work. A bool mood
    id is malformed, never insane (bool is an int subclass).
    """
    if not isinstance(citizen, dict):
        return False
    mood = citizen.get("mood")
    if (isinstance(mood, int) and not isinstance(mood, bool)
            and mood in INSANE_MOOD_IDS):
        return True
    name = citizen.get("mood_name")
    return isinstance(name, str) and name in INSANE_MOOD_NAMES


def insane_mood_name(citizen: Any) -> Optional[str]:
    """'Melancholy' / 'Raving' / 'Berserk' for an insane citizen,
    else None. The label form of is_insane: the mood id names
    the mood when the record carries one, else the mood_name
    when it names one. Same fail-open as is_insane — a missing
    or malformed mood reads as sane (None), never raises.
    """
    if not isinstance(citizen, dict):
        return None
    mood = citizen.get("mood")
    if isinstance(mood, int) and not isinstance(mood, bool):
        name = INSANE_MOOD_ID_TO_NAME.get(mood)
        if name is not None:
            return name
    name = citizen.get("mood_name")
    if isinstance(name, str) and name in INSANE_MOOD_NAMES:
        return name
    return None

# Workshop a mood job claims, by job type. Subtype spellings are the
# fixture's workshop_types / furnace_types. StrangeMoodFell claims
# either a butcher's or a tanner's shop (the game picks one);
# StrangeMoodBrooding has no known workshop -- do not guess one.
# A moody dwarf cannot build the workshop themselves; another dwarf
# must build it.
MOOD_JOB_TO_WORKSHOP: dict[str, Any] = {
    "StrangeMoodCrafter": {"building_type": "Workshop",
                           "subtype": "Craftsdwarfs"},
    "StrangeMoodJeweller": {"building_type": "Workshop",
                            "subtype": "Jewelers"},
    "StrangeMoodForge": {"building_type": "Workshop",
                         "subtype": "MetalsmithsForge"},
    "StrangeMoodMagmaForge": {"building_type": "Workshop",
                              "subtype": "MagmaForge"},
    "StrangeMoodBrooding": None,
    "StrangeMoodFell": {"options": [
        {"building_type": "Workshop", "subtype": "Butchers"},
        {"building_type": "Workshop", "subtype": "Tanners"},
    ]},
    "StrangeMoodCarpenter": {"building_type": "Workshop",
                             "subtype": "Carpenters"},
    "StrangeMoodMason": {"building_type": "Workshop",
                         "subtype": "Masons"},
    "StrangeMoodBowyer": {"building_type": "Workshop",
                          "subtype": "Bowyers"},
    "StrangeMoodTanner": {"building_type": "Workshop",
                          "subtype": "Tanners"},
    "StrangeMoodWeaver": {"building_type": "Workshop",
                          "subtype": "Loom"},
    "StrangeMoodGlassmaker": {"building_type": "Furnace",
                              "subtype": "GlassFurnace"},
    "StrangeMoodMechanics": {"building_type": "Workshop",
                             "subtype": "Mechanics"},
}

# Workshop subtype -> build_workshop kind (actions.WORKSHOP_CATALOG).
# The planner builds the mood workshop through the same action as
# every other workshop; the kind is what build_workshop takes.
# GlassFurnace is a Furnace, not a Workshop (act_build.lua does a
# type-aware subtype lookup); every other entry here is a Workshop.
WORKSHOP_SUBTYPE_TO_KIND: dict[str, str] = {
    "Masons": "mason",
    "Carpenters": "carpenter",
    "Still": "still",
    "Kitchen": "kitchen",
    "Jewelers": "jeweler",
    "MetalsmithsForge": "forge",
    "MagmaForge": "magmaforge",
    "Loom": "loom",
    "GlassFurnace": "glassfurnace",
    "Butchers": "butcher",
    "Tanners": "tanner",
    "Bowyers": "bowyer",
    "Craftsdwarfs": "craftsdwarf",
    "Mechanics": "mechanic",
    "Clothiers": "clothier",
}

# Highest moodable skill -> workshop the dwarf will claim. Skill
# names are the fixture's df.job_skill names. A skill whose
# moodability is uncertain (siege engineering, engraving, spinning)
# is left out rather than guessed; workshop_for_skills then returns
# None and the plan waits for the claim.
MOODABLE_SKILL_TO_WORKSHOP: dict[str, dict[str, str]] = {
    "MASONRY": {"building_type": "Workshop", "subtype": "Masons"},
    "CARPENTRY": {"building_type": "Workshop", "subtype": "Carpenters"},
    "BOWYER": {"building_type": "Workshop", "subtype": "Bowyers"},
    "MECHANICS": {"building_type": "Workshop", "subtype": "Mechanics"},
    "CUTGEM": {"building_type": "Workshop", "subtype": "Jewelers"},
    "ENCRUSTGEM": {"building_type": "Workshop", "subtype": "Jewelers"},
    "GLASSMAKER": {"building_type": "Furnace",
                   "subtype": "GlassFurnace"},
    "WEAVING": {"building_type": "Workshop", "subtype": "Loom"},
    "CLOTHESMAKING": {"building_type": "Workshop",
                      "subtype": "Clothiers"},
    "TANNER": {"building_type": "Workshop", "subtype": "Tanners"},
    "BUTCHER": {"building_type": "Workshop", "subtype": "Butchers"},
    "WOODCRAFT": {"building_type": "Workshop",
                  "subtype": "Craftsdwarfs"},
    "STONECRAFT": {"building_type": "Workshop",
                   "subtype": "Craftsdwarfs"},
    "BONECARVE": {"building_type": "Workshop",
                  "subtype": "Craftsdwarfs"},
    "LEATHERWORK": {"building_type": "Workshop",
                    "subtype": "Craftsdwarfs"},
    "METALCRAFT": {"building_type": "Workshop",
                   "subtype": "Craftsdwarfs"},
    "FORGE_WEAPON": {"building_type": "Workshop",
                     "subtype": "MetalsmithsForge"},
    "FORGE_ARMOR": {"building_type": "Workshop",
                    "subtype": "MetalsmithsForge"},
    "FORGE_FURNITURE": {"building_type": "Workshop",
                        "subtype": "MetalsmithsForge"},
}

# First-demand hint by mood job, from the wiki's skill -> material
# table. A HINT, never a claim: the real first demand follows the
# dwarf's highest moodable skill, which the harness cannot see, and
# preferences can change it (a metalworker demands adamantine or a
# preferred metal when available). None means no hint exists for
# that job. item_type is the stocks.lua item-type name used for the
# have/need lookup, or None when the demanded item type is
# UNVERIFIED (bone: no item-type name is known for it).
FIRST_DEMAND_HINT: dict[str, Any] = {
    "StrangeMoodMason": {"category": "boulder", "item_type": "BOULDER"},
    "StrangeMoodCarpenter": {"category": "log", "item_type": "WOOD"},
    "StrangeMoodBowyer": {"category": "log", "item_type": "WOOD"},
    "StrangeMoodTanner": {"category": "leather",
                          "item_type": "SKIN_TANNED"},
    "StrangeMoodWeaver": {"category": "cloth", "item_type": "CLOTH"},
    "StrangeMoodForge": {"category": "metal bar", "item_type": "BAR"},
    "StrangeMoodMagmaForge": {"category": "metal bar",
                              "item_type": "BAR"},
    "StrangeMoodJeweller": {"category": "rough gem",
                            "item_type": "ROUGH"},
    "StrangeMoodGlassmaker": {"category": "raw glass",
                              "item_type": "ROUGH"},
    "StrangeMoodFell": {"category": "bone", "item_type": None},
    "StrangeMoodCrafter": None,
    "StrangeMoodMechanics": None,
    "StrangeMoodBrooding": None,
}

# Item type -> stocks-section key for the have/need lookup. BOULDER,
# ROUGH and BLOCKS all read stone_units, which counts all three
# together (stocks.lua) -- an approximation, said so in the output.
# Any item type not listed here falls back to items.by_type, then to
# unknown (never 0).
DEMAND_STOCK_KEY: dict[str, str] = {
    "WOOD": "wood_units",
    "BAR": "metal_bar_units",
    "CLOTH": "cloth_units",
    "THREAD": "thread_units",
    # RR4-4: the probe buckets boulder/rough-gem/blocks
    # separately, so each demand reads its own reachable
    # subset instead of the stone aggregate upper bound
    # (headline fallback when reach unknown: boulder/rough
    # headlines are probe-synthesised, absent = by_type).
    "BOULDER": "boulder_units",
    "ROUGH": "rough_gem_units",
    "BLOCKS": "blocks_units",
}

# Announcement types that mark a dwarf as insane, dumped live
# 2026-12-07 (df.announcement_type 0-338, fort
# region2-00125-04-12-00129-07-03, 1003 announcements scanned):
# "is stricken by melancholy!" and "has gone stark raving mad!"
# both carry CITIZEN_LOST_TO_STRESS (180), "has gone berserk!"
# carries BERSERK_CITIZEN (94). The type is the primary signal;
# the phrases below are the fallback only. Do NOT add
# STRESSED_CITIZEN (179, "has slipped into depression...") or
# CITIZEN_TANTRUM (181, "is throwing a tantrum!") here: those are
# stressed / tantruming dwarves, not insane ones. CANCEL_JOB
# (103, "cancels Strange Mood: Went insane.") is likewise generic
# — every job cancellation carries it — so it is not an insanity
# type either, even though the text says "insane".
INSANITY_ANNOUNCEMENT_TYPES = frozenset({
    "CITIZEN_LOST_TO_STRESS", "BERSERK_CITIZEN"})

# Phrases in report text that mark a dwarf as insane, from the wiki
# (stark raving mad, melancholy, catatonic, berserk). The FALLBACK
# only: assess_mood_outcome reads announcement_type first and
# matches these only when the type is missing, malformed, or
# unrecognised (old collects carry no type). Matched only when the
# dwarf's name is in the same string; a heuristic, said so in the
# output. "catatonic" has no observed type: no catatonic text
# appears in the 1003-announcement live corpus, so it stays
# text-only until a live catatonic announcement is seen.
INSANITY_PHRASES = ("stark raving mad", "melancholy", "catatonic",
                    "berserk", "has gone insane")

# The probe that reads the demanded materials (R2-17): lua/mood.lua
# reads the mood job's job_items; each df.job_item carries item_type,
# item_subtype, mat_type, mat_index, quantity, flags1/2/3. The probe
# reports the material as a dfhack.matinfo token (the stocks.lua
# by_material format) and the flags as raw whole values. Parsed by
# parse_mood_probe below; the MOOD_DEMAND_SPEC contract is the
# demands list it returns.
MOOD_DEMAND_SPEC = {
    "probe": "mood job_items read (new Lua, e.g. mood.lua)",
    "input": "the moody dwarf's current StrangeMood*/SeekArtifact job id",
    "output": {
        "demands": [
            {"item_type": "df.item_type name, e.g. BOULDER",
             "item_subtype": "df.item subtype name or None",
             "material": "material name, e.g. IRON, or None",
             "quantity": "int, units the dwarf wants",
             "label": "plain-language label, e.g. 'iron bars'"},
        ],
    },
    "order": "demands are in the order the dwarf takes them; the "
             "first unsatisfied demand is the blocker",
    "cross_check": "DFHack showmood (compiled plugin, via the "
                   "guarded /v1/actions/command route only)",
}

# The read-back the coordinator must land before artifacts are
# trackable. No artifact section exists in the observe state today.
ARTIFACT_READBACK_SPEC = {
    "probe": "artifact list read (new Lua, e.g. artifacts.lua)",
    "output": {
        "artifacts": [
            {"name": "artifact name",
             "creator_id": "unit id of the creator",
             "creator_name": "creator name",
             "item_type": "df.item_type name",
             "material": "material name or None",
             "value": "int value or None"},
        ],
    },
    "note": "an artifact item is an IN_PLAY item; the probe must "
            "identify it as an artifact, not just list items",
}


def _require_mapping(value: Any, what: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{what} must be a dict, got "
                         f"{type(value).__name__}")
    return value


def _require_list(value: Any, what: str) -> list[Any]:
    if not isinstance(value, list):
        raise ValueError(f"{what} must be a list, got "
                         f"{type(value).__name__}")
    return value


def _require_int(value: Any, what: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{what} must be an int, got "
                         f"{value!r}")
    return value


def _opt_int(value: Any, what: str) -> int | None:
    if value is None:
        return None
    return _require_int(value, what)


def _opt_str(value: Any, what: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{what} must be a str, got "
                         f"{type(value).__name__}")
    return value


def _pos3(value: Any, what: str) -> list[int]:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError(f"{what} must have 3 elements, got "
                         f"{value!r}")
    return [_require_int(v, f"{what}[{i}]") for i, v in enumerate(value)]


#: DF's unset coordinate: a job with no position yet reads -30000
#: on every axis (ui.py:427 — the same sentinel for unset
#: positions elsewhere). A mood job at the null pos means the
#: dwarf has not claimed a workshop yet, not that they claimed
#: one at (-30000, -30000, -30000).
NULL_COORD = -30000


def _is_null_pos(pos: Any) -> bool:
    """True when a job pos is unset (None, or the -30000 sentinel
    on every axis)."""
    if pos is None:
        return True
    if not isinstance(pos, (list, tuple)) or len(pos) != 3:
        return False
    return all(v == NULL_COORD for v in pos)


def normalize_mood_type(mood_name: Any) -> str:
    """Normalize a raw ``mood_name`` to a known mood type.

    Returns one of the five wiki names, ``"none"`` (no mood), or
    ``"unknown"``. The runtime spellings of df.mood_type are
    UNVERIFIED, so matching is case-insensitive against the wiki
    names and anything unrecognized is "unknown", never guessed.
    """
    if mood_name is None:
        return "none"
    if not isinstance(mood_name, str):
        raise ValueError(f"mood_name must be a str, got "
                         f"{type(mood_name).__name__}")
    name = mood_name.strip()
    if name == "" or name.lower() == "none":
        return "none"
    for known in KNOWN_MOOD_TYPES:
        if name.lower() == known.lower():
            return known
    return "unknown"


def is_mood_job(job_type: Any) -> bool:
    """True when ``job_type`` is a strange-mood job (fixture list)."""
    return isinstance(job_type, str) and job_type in MOOD_JOB_TYPES


def _citizen_job(citizen: dict[str, Any]) -> dict[str, Any]:
    job = citizen.get("job")
    if job is None:
        return {"type": None, "id": None, "pos": None}
    if not isinstance(job, dict):
        raise ValueError(f"citizen job must be a dict, got "
                         f"{type(job).__name__}")
    job_type = job.get("type")
    if job_type is not None and not isinstance(job_type, str):
        raise ValueError(f"job type must be a str, got "
                         f"{type(job_type).__name__}")
    job_id = _opt_int(job.get("id"), "job id")
    pos = job.get("pos")
    pos3 = _pos3(pos, "job pos") if pos is not None else None
    return {"type": job_type, "id": job_id, "pos": pos3}


def detect_moods(citizens: Any) -> list[dict[str, Any]]:
    """Detect the dwarves currently in a strange mood.

    A citizen counts as moody when their raw ``mood`` is not -1, or
    their ``mood_name`` is not "none", or their current job is a
    mood job (the job is the stronger signal; the mood field may
    lag). Returns one record per moody dwarf, in citizen order.
    """
    citizens = _require_list(citizens, "citizens")
    out: list[dict[str, Any]] = []
    for citizen in citizens:
        citizen = _require_mapping(citizen, "citizen")
        mood = citizen.get("mood")
        if mood is not None:
            mood = _require_int(mood, "citizen mood")
        mood_name = citizen.get("mood_name")
        if mood_name is not None and not isinstance(mood_name, str):
            raise ValueError("citizen mood_name must be a str, got "
                             f"{type(mood_name).__name__}")
        job = _citizen_job(citizen)
        has_mood = (mood is not None and mood != -1) or (
            mood_name is not None and mood_name.strip() != ""
            and mood_name.strip().lower() != "none")
        if not has_mood and not is_mood_job(job["type"]):
            continue
        # An insane dwarf (Melancholy/Raving/Berserk, mood ids
        # 5/6/7 — INSANE_MOOD_IDS) is NOT in a strange
        # mood: the mood already failed, he will never claim a
        # workshop, and the snapshot must not brief him as
        # "unknown mood (announced), no workshop claimed yet"
        # with advice to provide demanded materials (live S2:
        # Stukos, melancholy, briefed as an announced mood while
        # dying of thirst). The breaking-dwarf items cover the
        # insane; this list is strange moods only.
        if (isinstance(mood, int) and mood in _INSANE_MOOD_IDS) or (
                isinstance(mood_name, str)
                and mood_name.strip().lower()
                in _INSANE_MOOD_NAMES_LOWER):
            continue
        mood_type = normalize_mood_type(mood_name)
        if has_mood and mood_type == "none":
            # The raw mood int says a mood is active but the name is
            # missing: the type is unknown, not "none".
            mood_type = "unknown"
        if job["type"] == "SeekArtifact":
            stage = "gathering"
        elif job["type"] in STRANGE_MOOD_JOBS:
            # A mood job with no position yet (DF's -30000 null
            # sentinel) means the dwarf has NOT claimed a workshop:
            # they are waiting for one, i.e. stage announced — the
            # plan must build it. A claimed workshop puts the
            # workshop centre in the job pos. Seen live 2026-12-04:
            # a forced mason mood arrived as StrangeMoodMason with
            # job_pos [-30000, -30000, -30000] and no workshop.
            stage = "announced" if _is_null_pos(job["pos"]) \
                else "at_workshop"
        else:
            stage = "announced"
        workshop = MOOD_JOB_TO_WORKSHOP.get(job["type"]) if job["type"] \
            else None
        workshop_reason = None
        if job["type"] in STRANGE_MOOD_JOBS and workshop is None:
            workshop_reason = (
                f"no known workshop for job {job['type']}; the "
                "claimed workshop is UNVERIFIED")
        dwarf_id = citizen.get("id")
        if dwarf_id is not None:
            dwarf_id = _require_int(dwarf_id, "citizen id")
        name = citizen.get("name")
        if name is not None and not isinstance(name, str):
            raise ValueError("citizen name must be a str, got "
                             f"{type(name).__name__}")
        profession = citizen.get("profession")
        if profession is not None and not isinstance(profession, str):
            raise ValueError("citizen profession must be a str, got "
                             f"{type(profession).__name__}")
        skills = citizen.get("skills") or []
        skills = _require_list(skills, "citizen skills")
        for entry in skills:
            _require_mapping(entry, "skill entry")
        out.append({
            "dwarf_id": dwarf_id,
            "name": name or "",
            "profession": profession or "",
            "mood": mood,
            "mood_name": mood_name or "none",
            "mood_type": mood_type,
            "job_type": job["type"],
            "job_id": job["id"],
            "job_pos": job["pos"],
            "stage": stage,
            "workshop": workshop,
            "workshop_unknown_reason": workshop_reason,
            "skills": skills,
        })
    return out


def resolve_claimed_workshop(mood: Any,
                             buildings: Any) -> dict[str, Any]:
    """Find the workshop a moody dwarf claimed.

    The claimed workshop is the building whose ``center`` matches
    the mood job's ``pos`` (ADVANCED_MECHANICS section 5). Returns
    ``{"found": bool, "workshop": building|None, "reason": str|None}``.
    ``buildings`` is the buildings.lua list; pass None when no list
    is available and the answer is "unknown", never a guess.
    """
    mood = _require_mapping(mood, "mood")
    job_pos = mood.get("job_pos")
    if job_pos is not None:
        job_pos = _pos3(job_pos, "mood job_pos")
    if job_pos is None or _is_null_pos(job_pos):
        return {"found": False, "workshop": None,
                "reason": "no workshop claimed yet (stage announced)"}
    if buildings is None:
        return {"found": False, "workshop": None,
                "reason": "no buildings list passed; cannot resolve "
                          "the claimed workshop"}
    buildings = _require_list(buildings, "buildings")
    for building in buildings:
        building = _require_mapping(building, "building")
        center = building.get("center")
        if center is None:
            continue
        if _pos3(center, "building center") == job_pos:
            return {"found": True, "workshop": building, "reason": None}
    return {"found": False, "workshop": None,
            "reason": "no building at the mood job's pos; the "
                      "claimed workshop may have been deconstructed, "
                      "destroyed, or toppled (a mood fails then)"}


def workshop_for_skills(skills: Any) -> dict[str, Any] | None:
    """The workshop a dwarf will claim, from their skills.

    ``skills`` is the citizen's skills list (units.lua: each entry
    ``{"skill": df.job_skill name, "rating_num": int, ...}``).
    Returns ``{"building_type", "subtype", "skill", "rating_num",
    "tied": [...]}`` for the highest-rated moodable skill, or None
    when no moodable skill is in the list. Ties at the top rating
    are listed (the game's tie-break is unknown); the pick is the
    first tied skill in list order.
    """
    skills = _require_list(skills, "skills")
    best: dict[str, Any] | None = None
    tied: list[str] = []
    for entry in skills:
        entry = _require_mapping(entry, "skill entry")
        skill = entry.get("skill")
        if skill is not None and not isinstance(skill, str):
            raise ValueError("skill name must be a str, got "
                             f"{type(skill).__name__}")
        rating_num = _require_int(entry.get("rating_num"),
                                  "skill rating_num")
        if skill not in MOODABLE_SKILL_TO_WORKSHOP:
            continue
        if best is None or rating_num > best["rating_num"]:
            best = {"building_type":
                    MOODABLE_SKILL_TO_WORKSHOP[skill]["building_type"],
                    "subtype":
                    MOODABLE_SKILL_TO_WORKSHOP[skill]["subtype"],
                    "skill": skill, "rating_num": rating_num}
            tied = [skill]
        elif rating_num == best["rating_num"]:
            tied.append(skill)
    if best is None:
        return None
    best["tied"] = tied
    return best


def first_demand_hint(mood: Any) -> dict[str, Any] | None:
    """The first-demand HINT for a mood, or None when there is none.

    The hint follows the wiki's skill -> material table by mood job.
    It is a hint, never a claim: the real first demand follows the
    dwarf's highest moodable skill (not observable) and preferences
    can change it. None means no hint exists for this job.
    """
    mood = _require_mapping(mood, "mood")
    hint = FIRST_DEMAND_HINT.get(mood.get("job_type"))
    if hint is None:
        return None
    return dict(hint)


def _stock_have(stocks: dict[str, Any], items: dict[str, Any] | None,
                demand: dict[str, Any]) -> tuple[int | None, str | None]:
    """Have-count for one demand, or (None, reason) when unknowable.

    Have is REACHABLE stock when the probe has run (RR3-1
    textiles, RR4-4 wood/boulder/rough/blocks): a moody
    dwarf cannot fetch cavern stock, so the headline must
    not read as a satisfied demand. A material-specific row
    is capped at the reachable total (an upper bound, noted
    as such).
    """
    item_type = demand["item_type"]
    material = demand.get("material")
    _reach_cap = None
    _demand_key = DEMAND_STOCK_KEY.get(item_type)
    if _demand_key is not None:
        from .thread_reach import REACH_KEYS, reachable_stock
        if _demand_key in REACH_KEYS:
            _reach_cap = reachable_stock(stocks, _demand_key)
    if material is not None:
        by_material = stocks.get("by_material")
        if isinstance(by_material, list):
            for entry in by_material:
                if not isinstance(entry, dict):
                    continue
                if (entry.get("type") == item_type
                        and isinstance(entry.get("material"), str)
                        and entry["material"].lower()
                        == material.lower()
                        and isinstance(entry.get("units"), int)):
                    if _reach_cap is not None \
                            and entry["units"] > _reach_cap:
                        return _reach_cap, (
                            "capped at reachable stock; the "
                            "material row may sit out of reach")
                    return entry["units"], None
    key = DEMAND_STOCK_KEY.get(item_type)
    if key is not None:
        val = _reach_cap if _reach_cap is not None \
            else stocks.get(key)
        if isinstance(val, int) and not isinstance(val, bool):
            return val, None
        # Pre-probe collect: boulder/rough headlines are
        # probe-synthesised and absent — fall back to the
        # stone aggregate upper bound (the old behaviour,
        # noted as such), never unknown.
        if key in ("boulder_units", "rough_gem_units"):
            val = stocks.get("stone_units")
            if isinstance(val, int) \
                    and not isinstance(val, bool):
                return val, (
                    "stone_units counts boulders, rough gems "
                    "and blocks together; the count is an "
                    "upper bound for this demand")
    if items is not None:
        by_type = items.get("by_type")
        if isinstance(by_type, list):
            for entry in by_type:
                if (isinstance(entry, dict)
                        and entry.get("type") == item_type
                        and isinstance(entry.get("units"), int)):
                    if _reach_cap is not None:
                        return min(entry["units"], _reach_cap), None
                    return entry["units"], None
    return None, (f"no stock count for item type {item_type}; the "
                  "harness does not track it")


def demand_have_need(demands: Any, stocks: Any,
                     items: Any = None) -> dict[str, Any]:
    """Have/need per demand, in the order the dwarf takes them.

    ``demands`` is the MOOD_DEMAND_SPEC list. ``stocks`` is the
    stocks section; ``items`` is the items section (both from
    stocks.lua) or None. Returns per-demand entries plus
    ``blocking_index`` (the first unsatisfied demand, or None when
    all are satisfied) and ``all_satisfied`` (None when any have is
    unknown -- never a guessed pass).
    """
    demands = _require_list(demands, "demands")
    stocks = _require_mapping(stocks, "stocks")
    if items is not None:
        items = _require_mapping(items, "items")
    entries: list[dict[str, Any]] = []
    for demand in demands:
        demand = _require_mapping(demand, "demand")
        item_type = demand.get("item_type")
        if not isinstance(item_type, str) or item_type == "":
            raise ValueError("demand item_type must be a non-empty str")
        quantity = _require_int(demand.get("quantity"), "demand quantity")
        if quantity <= 0:
            raise ValueError("demand quantity must be positive, got "
                             f"{quantity}")
        material = _opt_str(demand.get("material"), "demand material")
        label = _opt_str(demand.get("label"), "demand label")
        have, note = _stock_have(stocks, items, {
            "item_type": item_type, "material": material})
        if have is None:
            entries.append({
                "demand": {"item_type": item_type,
                           "material": material,
                           "quantity": quantity,
                           "label": label or item_type.lower()},
                "have": None, "need": quantity, "shortfall": None,
                "satisfied": None,
                "unknown_reason": note,
            })
        else:
            shortfall = max(0, quantity - have)
            entries.append({
                "demand": {"item_type": item_type,
                           "material": material,
                           "quantity": quantity,
                           "label": label or item_type.lower()},
                "have": have, "need": quantity, "shortfall": shortfall,
                "satisfied": shortfall == 0,
                "unknown_reason": note,
            })
    blocking_index = None
    blocking_unknown = False
    for i, entry in enumerate(entries):
        if entry["satisfied"] is False:
            blocking_index = i
            break
        if entry["satisfied"] is None:
            blocking_index = i
            blocking_unknown = True
            break
    all_satisfied = None
    if not entries:
        all_satisfied = True
    elif any(e["satisfied"] is None for e in entries):
        all_satisfied = None
    else:
        all_satisfied = all(e["satisfied"] for e in entries)
    return {"demands": entries,
            "blocking_index": blocking_index,
            "blocking_unknown": blocking_unknown,
            "all_satisfied": all_satisfied}


def plan_mood_response(mood: Any, *, buildings: Any = None,
                       stocks: Any = None, items: Any = None,
                       demands: Any = None,
                       reserved: Any = None,
                       ticks_idle: Any = None,
                       claimed_workshop: Any = None) -> dict[str, Any]:
    """Plan the fort's response to one active mood.

    ``mood`` is a detect_moods record. ``buildings``/``stocks``/
    ``items`` are the observe sections (or None when unavailable).
    ``demands`` is the MOOD_DEMAND_SPEC list (or None when the probe
    has not landed). ``claimed_workshop`` is the probe's claim
    (state["moods"]["claimed_workshop"], or None): the job-pos
    match cannot see a claim — the pos stays null after one — so
    a claimed dwarf must NOT get a second build_workshop step.
    ``reserved`` maps an item type (or material name) to the minimum
    units the fort must keep; providing a demand that would eat into
    the reserve is returned as a decision for the model, never
    auto-executed. ``ticks_idle`` is the ticks since the dwarf last
    made progress on the mood (the daemon tracks it); None means the
    insanity clock is unknown.

    A step that would consume the fort's last critical material is
    named and returned with ``decision_owed: True``.
    """
    mood = _require_mapping(mood, "mood")
    if buildings is not None:
        buildings = _require_list(buildings, "buildings")
    if stocks is not None:
        stocks = _require_mapping(stocks, "stocks")
    if items is not None:
        items = _require_mapping(items, "items")
    if demands is not None:
        demands = _require_list(demands, "demands")
    if claimed_workshop is not None:
        claimed_workshop = _require_mapping(claimed_workshop,
                                            "claimed_workshop")
        # Two shapes exist: the probe's {"type", "subtype", ...}
        # (mood.lua) and the internal {"building_type", "subtype",
        # ...} (MOOD_JOB_TO_WORKSHOP). Accept both, normalize to
        # the internal shape.
        _cw_subtype = claimed_workshop.get("subtype")
        if not isinstance(_cw_subtype, str):
            raise ValueError("claimed_workshop subtype must be a str")
        _cw_type = claimed_workshop.get("building_type") \
            or claimed_workshop.get("type")
        if not isinstance(_cw_type, str):
            raise ValueError(
                "claimed_workshop building_type must be a str")
        claimed_workshop = {"building_type": _cw_type,
                            "subtype": _cw_subtype}
    if reserved is not None:
        reserved = _require_mapping(reserved, "reserved")
        for key, val in reserved.items():
            if not isinstance(key, str):
                raise ValueError("reserved keys must be strs")
            _require_int(val, f"reserved[{key}]")
            if val < 0:
                raise ValueError(f"reserved[{key}] must not be negative")
    ticks_idle = _opt_int(ticks_idle, "ticks_idle")
    if ticks_idle is not None and ticks_idle < 0:
        raise ValueError(f"ticks_idle must not be negative, got "
                         f"{ticks_idle}")

    stage = mood.get("stage")
    if stage not in ("announced", "gathering", "at_workshop"):
        raise ValueError(f"mood stage must be announced, gathering or "
                         f"at_workshop, got {stage!r}")
    workshop = resolve_claimed_workshop(mood, buildings)
    steps: list[dict[str, Any]] = []
    notes: list[str] = []
    blocking: dict[str, Any] | None = None

    if mood.get("mood_type") == "Fell":
        steps.append({
            "action": "expect_murder",
            "detail": "A Fell mood murders the nearest dwarf and "
                      "makes a bone/leather object from them. The "
                      "fort cannot prevent it; the victim is the "
                      "nearest dwarf when the mood claims, which the "
                      "harness cannot see.",
            "executable": False, "decision_owed": False, "reason": None,
        })
    if mood.get("mood_type") == "Macabre":
        steps.append({
            "action": "expect_remains",
            "detail": "A Macabre mood needs bones, skulls, or vermin "
                      "remains and murders no one. Keep remains "
                      "available, do not forbid them.",
            "executable": False, "decision_owed": False, "reason": None,
        })

    if stage == "announced" and claimed_workshop is None:
        # The dwarf has not claimed yet. Which workshop they claim
        # follows the mood job when the job already names one (the
        # game decided: MOOD_JOB_TO_WORKSHOP); the highest moodable
        # skill is only the fallback for a mood with no job yet.
        # The job wins because the two can disagree — seen live
        # 2026-12-04, a forced mason mood on a dwarf whose highest
        # moodable skills are carpentry/bowyer. (In natural play
        # they agree: the game picks the mood skill from the
        # dwarf's highest moodable skill.) Fell (butcher/tanner
        # options) and Brooding (no workshop) fall through to the
        # skill guess.
        target = None
        job_workshop = mood.get("workshop")
        if isinstance(job_workshop, dict) \
                and isinstance(job_workshop.get("subtype"), str) \
                and isinstance(job_workshop.get("building_type"), str):
            target = {"building_type": job_workshop["building_type"],
                      "subtype": job_workshop["subtype"],
                      "skill": None, "rating_num": None, "tied": []}
        if target is None:
            target = workshop_for_skills(mood.get("skills") or [])
        if target is None:
            steps.append({
                "action": "await_claim",
                "detail": "The dwarf has not claimed a workshop yet "
                          "and no moodable skill is in their skill "
                          "list, so which workshop they claim is "
                          "unknown. Wait for the claim.",
                "executable": False, "decision_owed": True,
                "reason": "claimed workshop unknown until the dwarf "
                          "claims one",
            })
        else:
            if target["skill"] is not None:
                why = (f"(highest moodable skill: "
                       f"{target['skill']})")
            else:
                why = (f"(the mood's job: {mood.get('job_type')})")
            detail = (f"Build a {target['building_type']} "
                      f"{target['subtype']} for "
                      f"{mood.get('name') or 'the dwarf'} {why}. The "
                      "moody dwarf cannot build it themselves; "
                      "another dwarf must.")
            if len(target["tied"]) > 1:
                detail += (" Tied highest skills: "
                           + ", ".join(target["tied"]) + "; the claim "
                           "may go to either -- build the higher-"
                           "priority one first.")
            exists = False
            if buildings is not None:
                for building in buildings:
                    if (building.get("type") == target["building_type"]
                            and building.get("subtype")
                            == target["subtype"]):
                        exists = True
                        break
            if exists:
                steps.append({
                    "action": "await_claim",
                    "detail": f"A {target['building_type']} "
                              f"{target['subtype']} already exists; "
                              "the dwarf will claim it. Nothing to "
                              "build.",
                    "executable": False, "decision_owed": False,
                    "reason": None,
                })
            else:
                if buildings is None:
                    detail += (" Workshop presence was not checked "
                               "(no buildings list passed); the "
                               "workshop may already exist.")
                steps.append({
                    "action": "build_workshop",
                    "detail": detail,
                    "executable": True, "decision_owed": False,
                    "reason": None,
                    "kind": WORKSHOP_SUBTYPE_TO_KIND.get(
                        target["subtype"]),
                    "building_type": target["building_type"],
                    "subtype": target["subtype"],
                })
    else:
        if demands is None:
            hint = first_demand_hint(mood)
            detail = ("The demanded materials are unknown: no probe "
                      "reads the mood job's job_items yet "
                      "(MOOD_DEMAND_SPEC). Wait for the probe; do not "
                      "guess the demands.")
            if hint is not None:
                detail += (f" First-demand hint only: a "
                           f"{mood.get('job_type')} mood usually "
                           f"wants {hint['category']} first.")
            steps.append({
                "action": "await_demand_probe",
                "detail": detail,
                "executable": False, "decision_owed": False,
                "reason": "demands unknown until the job_items probe "
                          "lands",
            })
        else:
            if stocks is None:
                steps.append({
                    "action": "await_stocks",
                    "detail": "Demands are known but no stocks were "
                              "passed, so have/need cannot be computed.",
                    "executable": False, "decision_owed": False,
                    "reason": "no stocks passed",
                })
            else:
                assessed = demand_have_need(demands, stocks, items)
                # Reserve check: every demand the dwarf takes eats
                # stock. If taking it would drop a material below its
                # reserve, that is a decision for the model -- never
                # auto-executed -- whether or not the demand is
                # otherwise satisfiable.
                breaches: list[tuple[dict[str, Any], int]] = []
                if reserved is not None:
                    for entry in assessed["demands"]:
                        demand = entry["demand"]
                        if entry["have"] is None:
                            continue
                        reserve = reserved.get(demand["item_type"])
                        if reserve is None and demand["material"]:
                            reserve = reserved.get(demand["material"])
                        if (reserve is not None
                                and entry["have"] - demand["quantity"]
                                < reserve):
                            breaches.append((entry, reserve))
                breached_labels = {e["demand"]["label"]
                                   for e, _ in breaches}
                blocking_decided = False

                if assessed["all_satisfied"] is True:
                    steps.append({
                        "action": "await_construction",
                        "detail": "Every demanded material is on hand. "
                                  "Nothing to provide; the dwarf builds "
                                  "when ready.",
                        "executable": False, "decision_owed": False,
                        "reason": None,
                    })
                else:
                    idx = assessed["blocking_index"]
                    blocking = assessed["demands"][idx]
                    demand = blocking["demand"]
                    if blocking["satisfied"] is None:
                        steps.append({
                            "action": "provide_material",
                            "detail": f"Provide {demand['label']}: need "
                                      f"{demand['quantity']}, stock "
                                      "unknown.",
                            "executable": False, "decision_owed": True,
                            "reason": blocking["unknown_reason"],
                        })
                    else:
                        decision = (demand["label"] in breached_labels)
                        blocking_decided = decision
                        reason = None
                        if decision:
                            reserve = next(
                                r for e, r in breaches
                                if e["demand"]["label"]
                                == demand["label"])
                            reason = (
                                f"providing {demand['quantity']} would "
                                f"leave "
                                f"{blocking['have'] - demand['quantity']} "
                                f"of {demand['label']}, below the "
                                f"reserve of {reserve}; the fort's last "
                                "critical material is at stake")
                        steps.append({
                            "action": "provide_material",
                            "detail": f"Provide {demand['label']}: have "
                                      f"{blocking['have']}, need "
                                      f"{demand['quantity']} (shortfall "
                                      f"{blocking['shortfall']}). Demands "
                                      "are taken in order; this is the "
                                      "blocker.",
                            "executable": not decision,
                            "decision_owed": decision,
                            "reason": reason,
                        })
                    if blocking["unknown_reason"] and blocking["satisfied"] \
                            is False:
                        notes.append(blocking["unknown_reason"])
                for entry, reserve in breaches:
                    demand = entry["demand"]
                    # The blocking provide step already carries this
                    # decision; do not add a second step for it.
                    if (blocking is not None
                            and demand["label"]
                            == blocking["demand"]["label"]
                            and blocking_decided):
                        continue
                    steps.append({
                        "action": "decide_reserve_use",
                        "detail": f"The mood will take "
                                  f"{demand['quantity']} of "
                                  f"{demand['label']} (have "
                                  f"{entry['have']}), leaving "
                                  f"{entry['have'] - demand['quantity']}, "
                                  f"below the reserve of {reserve}. Let "
                                  "the dwarf take it, or forbid the "
                                  "material and let the mood fail.",
                        "executable": False, "decision_owed": True,
                        "reason": "the fort's last critical material "
                                  "is at stake",
                    })

    if ticks_idle is None:
        insanity = {"ticks_left": None, "warn": False,
                    "overdue": False,
                    "unknown_reason": "the daemon has not tracked "
                                      "ticks since the dwarf last made "
                                      "progress"}
    else:
        left = INSANITY_TICKS - ticks_idle
        insanity = {"ticks_left": left,
                    "warn": 0 < left < INSANITY_WARN_TICKS,
                    "overdue": left <= 0,
                    "unknown_reason": None}
        if left <= 0:
            notes.append("the 50,000-tick insanity countdown should "
                         "have fired; the dwarf may already be insane "
                         "or the idle count is stale")
    decision_owed = any(s["decision_owed"] for s in steps)
    return {
        "dwarf_id": mood.get("dwarf_id"),
        "name": mood.get("name") or "",
        "mood_type": mood.get("mood_type"),
        "stage": stage,
        "steps": steps,
        "blocking_demand": blocking,
        "workshop": workshop,
        "insanity": insanity,
        "decision_owed": decision_owed,
        "notes": notes,
    }


def mood_readiness(citizens: Any, *, artifacts: Any = None,
                   items_created: Any = None,
                   revealed_tiles: Any = None) -> dict[str, Any]:
    """Can the fort enter a strange mood, and who could it be?

    ``citizens`` is the citizens list. ``artifacts`` is the artifact
    list (ARTIFACT_READBACK_SPEC) or None when the read-back has not
    landed. ``items_created`` / ``revealed_tiles`` feed the artifact
    cap (lower of items-created / 100, revealed tiles / 2304) or
    None when unknown. ``eligible`` means no known disqualifier;
    on-duty military status is not in the observe state, so a listed
    dwarf on military duty still cannot enter a mood -- said in the
    notes, not hidden.
    """
    citizens = _require_list(citizens, "citizens")
    if artifacts is not None:
        artifacts = _require_list(artifacts, "artifacts")
        for artifact in artifacts:
            _require_mapping(artifact, "artifact")
    items_created = _opt_int(items_created, "items_created")
    revealed_tiles = _opt_int(revealed_tiles, "revealed_tiles")
    if items_created is not None and items_created < 0:
        raise ValueError("items_created must not be negative")
    if revealed_tiles is not None and revealed_tiles < 0:
        raise ValueError("revealed_tiles must not be negative")

    population = 0
    for citizen in citizens:
        _require_mapping(citizen, "citizen")
        population += 1
    moods = detect_moods(citizens)
    active = moods[0] if moods else None

    makers: set[Any] = set()
    if artifacts is not None:
        for artifact in artifacts:
            if artifact.get("creator_id") is not None:
                makers.add(artifact["creator_id"])

    cap = None
    if items_created is not None and revealed_tiles is not None:
        cap = min(items_created // 100, revealed_tiles // 2304)
    cap_reached = None
    if cap is not None and artifacts is not None:
        cap_reached = len(artifacts) >= cap

    eligible: list[dict[str, Any]] = []
    ineligible: list[dict[str, Any]] = []
    notes: list[str] = []
    if population < MOOD_MIN_POPULATION:
        notes.append(f"population {population} is below the mood "
                     f"minimum of {MOOD_MIN_POPULATION}; no mood can "
                     "start")
    if active is not None:
        notes.append("a mood is already active; at most one at a time")
    if cap is None:
        notes.append("artifact cap unknown (items_created and "
                     "revealed_tiles are both needed)")
    elif cap_reached:
        notes.append(f"artifact cap reached ({len(artifacts or [])} "
                     f"of {cap}); no new mood can start until the cap "
                     "rises")
    notes.append("on-duty military status is not in the observe "
                 "state; a dwarf on military duty (other than "
                 "Recruit) cannot enter a mood even when listed here")

    for citizen in citizens:
        dwarf_id = citizen.get("id")
        name = citizen.get("name") or ""
        profession = citizen.get("profession") or ""
        age = citizen.get("age")
        if age is not None:
            age = _require_int(age, "citizen age")
        if age is not None and age == 0:
            # Age is in years (dfhack.units.getAge); a baby is under
            # one year old. The exact baby boundary is UNVERIFIED.
            ineligible.append({"dwarf_id": dwarf_id, "name": name,
                               "profession": profession,
                               "reason": "baby (age 0); babies cannot "
                                         "enter moods"})
            continue
        if dwarf_id in makers:
            ineligible.append({"dwarf_id": dwarf_id, "name": name,
                               "profession": profession,
                               "reason": "already made an artifact; at "
                                         "most one mood per dwarf per "
                                         "lifetime"})
            continue
        eligible.append({"dwarf_id": dwarf_id, "name": name,
                         "profession": profession})
    return {
        "population": population,
        "min_population": MOOD_MIN_POPULATION,
        "can_mood": population >= MOOD_MIN_POPULATION
                    and active is None
                    and cap_reached is not True,
        "active_mood": active,
        "artifact_cap": cap,
        "artifacts_made": len(artifacts) if artifacts is not None
                          else None,
        "cap_reached": cap_reached,
        "eligible": eligible,
        "ineligible": ineligible,
        "notes": notes,
    }


def summarize_artifacts(artifacts: Any) -> dict[str, Any]:
    """Summarize the fort's artifact list (ARTIFACT_READBACK_SPEC).

    Returns the count, creators with their counts, counts by item
    type, the total value (None when any artifact's value is
    unknown -- never a partial total), and the names.
    """
    artifacts = _require_list(artifacts, "artifacts")
    creators: dict[Any, dict[str, Any]] = {}
    by_item_type: dict[str, int] = {}
    names: list[str] = []
    total_value: int | None = 0
    value_unknown = False
    for artifact in artifacts:
        artifact = _require_mapping(artifact, "artifact")
        name = artifact.get("name")
        if not isinstance(name, str) or name == "":
            raise ValueError("artifact name must be a non-empty str")
        names.append(name)
        creator_id = artifact.get("creator_id")
        creator_name = artifact.get("creator_name")
        if creator_id is not None:
            _require_int(creator_id, "artifact creator_id")
        if creator_name is not None and not isinstance(creator_name, str):
            raise ValueError("artifact creator_name must be a str")
        key = creator_id if creator_id is not None else creator_name
        if key is not None:
            entry = creators.get(key)
            if entry is None:
                entry = {"creator_id": creator_id,
                         "creator_name": creator_name or "",
                         "count": 0}
                creators[key] = entry
            entry["count"] += 1
        item_type = artifact.get("item_type")
        if item_type is not None:
            if not isinstance(item_type, str):
                raise ValueError("artifact item_type must be a str")
            by_item_type[item_type] = by_item_type.get(item_type, 0) + 1
        value = artifact.get("value")
        if value is None:
            value_unknown = True
        else:
            value = _require_int(value, "artifact value")
            if total_value is not None:
                total_value += value
    if value_unknown:
        total_value = None
    return {
        "count": len(artifacts),
        "creators": sorted(creators.values(),
                           key=lambda c: -c["count"]),
        "by_item_type": by_item_type,
        "total_value": total_value,
        "value_unknown_reason": ("an artifact's value is unknown; "
                                 "no partial total is reported")
                                if value_unknown else None,
        "names": names,
    }


def detect_new_artifacts(prev: Any, curr: Any) -> list[dict[str, Any]]:
    """Artifacts in ``curr`` that were not in ``prev``.

    Matched by (name, creator_id). Both are ARTIFACT_READBACK_SPEC
    lists. Returns the new artifact records, in curr order.
    """
    prev = _require_list(prev, "prev artifacts")
    curr = _require_list(curr, "curr artifacts")
    seen: set[tuple[Any, Any]] = set()
    for artifact in prev:
        artifact = _require_mapping(artifact, "artifact")
        name = artifact.get("name")
        if not isinstance(name, str) or name == "":
            raise ValueError("artifact name must be a non-empty str")
        seen.add((name, artifact.get("creator_id")))
    out: list[dict[str, Any]] = []
    for artifact in curr:
        artifact = _require_mapping(artifact, "artifact")
        name = artifact.get("name")
        if not isinstance(name, str) or name == "":
            raise ValueError("artifact name must be a non-empty str")
        if (name, artifact.get("creator_id")) not in seen:
            out.append(artifact)
    return out


def assess_mood_outcome(mood: Any, *, citizens: Any = None,
                        artifacts: Any = None,
                        buildings: Any = None,
                        notes_text: Any = None,
                        reports: Any = None) -> dict[str, Any]:
    """What happened to a mood: succeeded, failed, or still going.

    ``mood`` is a detect_moods record. The other arguments are the
    observe sections (or None when unavailable); ``notes_text`` is a
    list of report strings, and ``reports`` is a list of report
    mappings in the reports.lua shape (``{"text": str,
    "announcement_type": str | None}``). Insanity is read from
    the announcement TYPE first (INSANITY_ANNOUNCEMENT_TYPES);
    the text phrases (INSANITY_PHRASES) are the fallback only,
    for reports whose type is missing, malformed, or
    unrecognised. Returns one of ``in_progress``, ``succeeded``,
    ``failed_insane``, ``failed_workshop_lost``, ``dwarf_gone``,
    or ``unknown`` -- with the reason, and never a guess: when
    the evidence cannot tell insanity from a quietly ended mood,
    the answer is "unknown" with what is missing. A malformed
    report entry (not a mapping, non-string text) is skipped,
    never a raise: the reports are caller-supplied data.
    """
    mood = _require_mapping(mood, "mood")
    dwarf_id = mood.get("dwarf_id")
    if dwarf_id is None:
        raise ValueError("mood has no dwarf_id")
    _require_int(dwarf_id, "mood dwarf_id")
    if citizens is not None:
        citizens = _require_list(citizens, "citizens")
    if artifacts is not None:
        artifacts = _require_list(artifacts, "artifacts")
    if buildings is not None:
        buildings = _require_list(buildings, "buildings")
    if notes_text is not None:
        notes_text = _require_list(notes_text, "notes_text")
    if reports is not None:
        reports = _require_list(reports, "reports")

    notes: list[str] = []
    if citizens is not None:
        dwarf = None
        for citizen in citizens:
            citizen = _require_mapping(citizen, "citizen")
            if citizen.get("id") == dwarf_id:
                dwarf = citizen
                break
        if dwarf is None:
            return {"status": "dwarf_gone", "reason":
                    "the dwarf is no longer among the citizens; the "
                    "record cannot tell death from a stale sample",
                    "artifact": None, "notes": notes}
        if detect_moods([dwarf]):
            return {"status": "in_progress",
                    "reason": "the dwarf is still in a strange mood",
                    "artifact": None, "notes": notes}
    made = None
    if artifacts is not None:
        for artifact in artifacts:
            artifact = _require_mapping(artifact, "artifact")
            if artifact.get("creator_id") == dwarf_id:
                made = artifact
                break
        if made is not None:
            return {"status": "succeeded",
                    "reason": "an artifact by this dwarf exists in "
                              "the registry",
                    "artifact": made, "notes": notes}
    if buildings is not None and mood.get("job_pos") is not None:
        resolved = resolve_claimed_workshop(mood, buildings)
        if not resolved["found"]:
            return {"status": "failed_workshop_lost",
                    "reason": resolved["reason"] or
                            "claimed workshop is gone",
                    "artifact": None, "notes": notes}
    if reports is not None:
        name = (mood.get("name") or "").lower()
        for report in reports:
            if not isinstance(report, dict):
                continue
            text = report.get("text")
            if not isinstance(text, str):
                continue
            lowered = text.lower()
            if name and name not in lowered:
                continue
            atype = report.get("announcement_type")
            if (isinstance(atype, str)
                    and atype.strip() in INSANITY_ANNOUNCEMENT_TYPES):
                return {"status": "failed_insane",
                        "reason": "announcement type "
                                  f"{atype.strip()} names the dwarf "
                                  "as insane (typed match on "
                                  "announcement_type)",
                        "artifact": None, "notes": notes}
            if any(p in lowered for p in INSANITY_PHRASES):
                return {"status": "failed_insane",
                        "reason": "report text names the dwarf with "
                                  "an insanity phrase (heuristic match "
                                  "on report substrings; announcement "
                                  "type missing or unrecognised)",
                        "artifact": None, "notes": notes}
    if notes_text is not None:
        name = (mood.get("name") or "").lower()
        for text in notes_text:
            if not isinstance(text, str):
                raise ValueError("notes_text entries must be strs")
            lowered = text.lower()
            if name and name not in lowered:
                continue
            if any(p in lowered for p in INSANITY_PHRASES):
                return {"status": "failed_insane",
                        "reason": "report text names the dwarf with "
                                  "an insanity phrase (heuristic match "
                                  "on report substrings)",
                        "artifact": None, "notes": notes}
    missing = []
    if citizens is None:
        missing.append("citizens (cannot tell whether the dwarf is "
                       "still moody or gone)")
    if artifacts is None:
        missing.append("artifacts (cannot confirm a completed "
                       "artifact)")
    if buildings is None:
        missing.append("buildings (cannot check the claimed workshop)")
    if notes_text is None and reports is None:
        missing.append("reports (cannot check for insanity)")
    return {"status": "unknown",
            "reason": "the evidence cannot tell insanity from a "
                      "quietly ended mood; missing: " + "; ".join(missing),
            "artifact": None, "notes": notes}


def mood_snapshot_lines(state: Any, *, limit: int = 3,
                        ticks_idle: Any = None) -> list[str]:
    """Capped snapshot lines for an active mood; none when all is well.

    ``state`` is the observe state (``units.citizens``, ``stocks``,
    ``buildings.list``); missing sections degrade to "unknown", never
    a crash. ``ticks_idle`` maps dwarf id -> ticks since the dwarf
    last made progress (the daemon tracks it); a low insanity clock
    adds a warning line. At most ``limit`` lines; 0 lines when no
    mood is active.
    """
    state = _require_mapping(state, "state")
    limit = _require_int(limit, "limit")
    if limit <= 0:
        raise ValueError(f"limit must be positive, got {limit}")
    if ticks_idle is not None:
        ticks_idle = _require_mapping(ticks_idle, "ticks_idle")
    units = state.get("units")
    citizens = []
    if isinstance(units, dict):
        citizens = units.get("citizens") or []
    buildings = None
    buildings_section = state.get("buildings")
    if isinstance(buildings_section, dict):
        buildings = buildings_section.get("list")
    moods = detect_moods(citizens)
    if not moods:
        return []
    lines: list[str] = []
    for mood in moods:
        if len(lines) >= limit:
            break
        workshop = resolve_claimed_workshop(mood, buildings)
        if not workshop["found"]:
            # The probe (state["moods"]) knows the claim from the
            # building's job list; the job-pos match cannot see it
            # — the pos stays the -30000 null sentinel after a
            # claim (live 2026-12-04: the dwarf stood in the
            # Masons workshop with job_pos still null). Prefer
            # the probe's claim over "no workshop claimed yet".
            probe = state.get("moods")
            if isinstance(probe, dict) and probe.get("active") \
                    and probe.get("dwarf_id") == mood["dwarf_id"]:
                claimed = probe.get("claimed_workshop")
                if isinstance(claimed, dict):
                    workshop = {"found": True, "workshop": claimed,
                                "reason": None}
        if workshop["found"]:
            sub = workshop["workshop"].get("subtype") or "workshop"
            where = f"claimed a {sub}"
        elif mood["stage"] == "announced":
            where = "no workshop claimed yet"
        elif workshop["reason"]:
            where = "claimed workshop unknown"
        else:
            where = "claimed workshop unknown"
        idle = None
        if ticks_idle is not None:
            idle = ticks_idle.get(mood["dwarf_id"])
        clock = ""
        if isinstance(idle, int) and idle >= 0:
            left = INSANITY_TICKS - idle
            if left < INSANITY_WARN_TICKS:
                clock = (f" -- insanity in {left} ticks" if left > 0
                         else " -- insanity countdown overdue")
        lines.append(
            f"{mood['name'] or 'A dwarf'} ({mood['profession'] or '?'}) "
            f"is in a {mood['mood_type']} mood ({mood['stage']}), "
            f"{where}{clock}")
    return lines[:limit]


def mood_event(prev_moods: Any, curr_moods: Any,
               *, tick: Any = None) -> dict[str, Any] | None:
    """A ``strange_mood`` event record on a newly started mood, else None.

    ``prev_moods`` / ``curr_moods`` are detect_moods records. A new
    mood is a dwarf id in curr that was not in prev. The game allows
    at most one active mood; more than one new mood is a data anomaly
    and is flagged in the record.
    """
    prev_moods = _require_list(prev_moods, "prev_moods")
    curr_moods = _require_list(curr_moods, "curr_moods")
    tick = _opt_int(tick, "tick")
    prev_ids = set()
    for mood in prev_moods:
        mood = _require_mapping(mood, "mood")
        prev_ids.add(mood.get("dwarf_id"))
    new = []
    for mood in curr_moods:
        mood = _require_mapping(mood, "mood")
        if mood.get("dwarf_id") not in prev_ids:
            new.append(mood)
    if not new:
        return None
    first = new[0]
    event: dict[str, Any] = {
        "kind": "strange_mood",
        "dwarf_id": first.get("dwarf_id"),
        "dwarf_name": first.get("name") or "",
        "mood_type": first.get("mood_type"),
        "stage": first.get("stage"),
    }
    if tick is not None:
        event["tick"] = tick
    if len(new) > 1:
        event["note"] = (f"{len(new)} new moods at once; the game "
                         "allows at most one active mood -- data anomaly")
    return event


# Demand labels: item_type -> (singular, plural) plain-words noun.
# The probe reports structured fields (item_type, material token,
# quantity); the label is only the readable form, never the lookup
# key. Unknown item types fall back to the lowercased type name.
DEMAND_ITEM_NOUNS: dict[str, tuple[str, str]] = {
    "BOULDER": ("boulder", "boulders"),
    "WOOD": ("log", "logs"),
    "BAR": ("bar", "bars"),
    "CLOTH": ("cloth", "cloth"),
    "THREAD": ("thread", "thread"),
    "ROUGH": ("rough gem", "rough gems"),
    "GEM": ("cut gem", "cut gems"),
    "SKIN_TANNED": ("leather", "leather"),
    "BLOCKS": ("block", "blocks"),
    "BONE": ("bone", "bones"),
    "SKULL": ("skull", "skulls"),
    "REMAINS": ("remains", "remains"),
    "CORPSE": ("corpse", "corpses"),
    "MEAT": ("meat", "meat"),
    "PLANT": ("plant", "plants"),
    "SEEDS": ("seed", "seeds"),
    "BUCKET": ("bucket", "buckets"),
    "CHAIN": ("chain", "chains"),
}


def _material_word(token: str | None) -> str | None:
    """A plain-words material from a matinfo token.

    ``INORGANIC:IRON`` -> "iron", ``WOOD:OAK`` -> "oak",
    ``PLANT_MAT:MUSHROOM_HELMET_PLUMP:DRINK`` -> "mushroom helmet
    plump" (the plant, not the DRINK material). Anything else takes
    the last segment. The token itself stays the lookup key; this
    word is only the label.
    """
    if token is None:
        return None
    parts = token.split(":")
    if not parts:
        return None
    if parts[0] in ("INORGANIC", "WOOD"):
        word = parts[-1]
    elif parts[0] == "PLANT_MAT" and len(parts) >= 2:
        word = parts[1]
    else:
        word = parts[-1]
    word = word.strip().lower().replace("_", " ")
    return word or None


def demand_label(demand: Any) -> str:
    """Plain-words label for one MOOD_DEMAND_SPEC demand.

    ``{"item_type": "BAR", "material": "INORGANIC:IRON",
    "quantity": 3}`` -> "3 iron bars". A demand with no material
    is just the noun ("rough gems"); an unknown item type falls
    back to its lowercased name, never a guessed noun.
    """
    demand = _require_mapping(demand, "demand")
    item_type = demand.get("item_type")
    if not isinstance(item_type, str) or item_type == "":
        raise ValueError("demand item_type must be a non-empty str")
    quantity = _require_int(demand.get("quantity"), "demand quantity")
    if quantity <= 0:
        raise ValueError("demand quantity must be positive, got "
                         f"{quantity}")
    material = _opt_str(demand.get("material"), "demand material")
    singular, plural = DEMAND_ITEM_NOUNS.get(
        item_type, (item_type.lower(), item_type.lower()))
    noun = singular if quantity == 1 else plural
    word = _material_word(material)
    if word:
        return f"{quantity} {word} {noun}"
    return f"{quantity} {noun}"


def parse_mood_probe(raw: Any) -> dict[str, Any]:
    """Validate lua/mood.lua output into the MOOD_DEMAND_SPEC shape.

    ``raw`` is the probe's parsed JSON (an untrusted Lua payload:
    every field is type-checked, never trusted). Returns
    ``{"active": False, ...}`` when no dwarf is in a mood, else
    ``{"active": True, "dwarf_id", "name", "mood", "mood_name",
    "job_type", "job_id", "job_pos", "claimed_workshop",
    "demands": [...]}`` with one label per demand, in the order
    the dwarf takes them. Raises ValueError on anything malformed
    (a failed probe — ok=false — included: the caller surfaces it
    as a probe error, never as an empty demand list).
    """
    raw = _require_mapping(raw, "mood probe output")
    if raw.get("probe") != "mood":
        raise ValueError(f"mood probe output has probe "
                         f"{raw.get('probe')!r}, want 'mood'")
    if raw.get("ok") is not True:
        raise ValueError("mood probe failed: "
                         f"{raw.get('error') or 'unknown error'}")
    active = raw.get("active")
    if not isinstance(active, bool):
        raise ValueError(f"mood probe active must be a bool, got "
                         f"{active!r}")
    dwarf_id = _opt_int(raw.get("dwarf_id"), "dwarf_id")
    name = _opt_str(raw.get("name"), "dwarf name")
    if not active:
        return {"active": False, "dwarf_id": dwarf_id,
                "name": name or "",
                "mood_name": _opt_str(raw.get("mood_name"),
                                      "mood_name") or "none"}
    if dwarf_id is None:
        raise ValueError("active mood probe has no dwarf_id")
    mood = _require_int(raw.get("mood"), "mood")
    mood_name = raw.get("mood_name")
    if not isinstance(mood_name, str) or mood_name == "":
        raise ValueError("active mood probe mood_name must be a "
                         "non-empty str")
    job_type = _opt_str(raw.get("job_type"), "job_type")
    job_id = _opt_int(raw.get("job_id"), "job_id")
    job_pos = raw.get("job_pos")
    job_pos3 = _pos3(job_pos, "job_pos") if job_pos is not None else None
    claimed = raw.get("claimed_workshop")
    claimed_out: dict[str, Any] | None = None
    if claimed is not None:
        claimed = _require_mapping(claimed, "claimed_workshop")
        center = claimed.get("center")
        center3 = _pos3(center, "claimed workshop center") \
            if center is not None else None
        subtype = _opt_str(claimed.get("subtype"),
                           "claimed workshop subtype")
        btype = claimed.get("type")
        if not isinstance(btype, str) or btype == "":
            raise ValueError("claimed workshop type must be a "
                             "non-empty str")
        claimed_out = {
            "id": _require_int(claimed.get("id"),
                               "claimed workshop id"),
            "type": btype, "subtype": subtype, "center": center3,
        }
    demands_raw = raw.get("demands")
    if demands_raw is None:
        raise ValueError("active mood probe has no demands list")
    demands_raw = _require_list(demands_raw, "demands")
    demands: list[dict[str, Any]] = []
    for entry in demands_raw:
        entry = _require_mapping(entry, "demand")
        item_type = entry.get("item_type")
        if not isinstance(item_type, str) or item_type == "":
            raise ValueError("demand item_type must be a non-empty str")
        quantity = _require_int(entry.get("quantity"),
                                "demand quantity")
        if quantity <= 0:
            raise ValueError("demand quantity must be positive, got "
                             f"{quantity}")
        material = _opt_str(entry.get("material"), "demand material")
        item_subtype = _opt_int(entry.get("item_subtype"),
                                "demand item_subtype")
        flags: dict[str, int | None] = {}
        for key in ("flags1", "flags2", "flags3"):
            flags[key] = _opt_int(entry.get(key), f"demand {key}")
        demand = {"item_type": item_type,
                  "item_subtype": item_subtype,
                  "material": material,
                  "quantity": quantity,
                  "flags1": flags["flags1"],
                  "flags2": flags["flags2"],
                  "flags3": flags["flags3"]}
        demand["label"] = demand_label(demand)
        demands.append(demand)
    return {"active": True, "dwarf_id": dwarf_id,
            "name": name or "", "mood": mood, "mood_name": mood_name,
            "job_type": job_type, "job_id": job_id,
            "job_pos": job_pos3, "claimed_workshop": claimed_out,
            "demands": demands}
