"""Attention section: what is wrong, what changed, what needs acting
on, in plain words (world-model design §6.1; milestone 5 assembler
seed).

The agent is TOLD, not left to query: this module builds the
attention list from the live state and the poll diff's arrival
record. The troll gap (2026-11-26) is the reason it exists — a troll
arrived in the caverns and fired no event anywhere, because the
watcher drops non-hostile UNIT_NEW_ACTIVE and the poll diff only
covered citizens and hostiles. Now a new non-citizen unit is a
first-class attention item the moment the diff sees it, with its
class, its name, and its position — and units already present when
monitoring starts are listed as already here, not silently
baselined away.

Milestone 5 grows this into the full assembler (stocks, distress,
diffing, the token accountant, the State Store). What is here now
is the arrivals + threats core, built so the fix is verifiable live
before the rest of the assembler lands.
"""

from __future__ import annotations

from typing import Any, Optional

__all__ = [
    "prettify_race", "describe_arrival", "describe_unit",
    "build_attention", "ATTENTION_WINDOW_TICKS",
    "MAX_DEATH_ITEMS",
]

# An arrival stays in attention for one in-game day after its tick,
# then drops out (it remains in the journal/event stream for history).
ATTENTION_WINDOW_TICKS = 1200
# At most this many recent deaths get their own attention item;
# more than that, the rest collapse into one overflow line (the
# Events section still lists every death).
MAX_DEATH_ITEMS = 5
# A baseline arrival (already present when the first snapshot was
# taken) can age out of the 1,200-tick window before the agent's
# first planner tick ever sees it. Baseline arrivals stay for 7
# in-game days (7 x 1,200 ticks) instead — long enough for the
# planner to notice them, short enough that they still drop out of
# attention once the fort has settled.
BASELINE_WINDOW_TICKS = 8400


def _briefing_for(kind: str) -> dict[str, Any] | None:
    """The situation briefing for an attention kind (GOAL.md step 5,
    layer 5). A wiki failure never breaks attention — the briefing
    is None and the item stands on its own text."""
    try:
        from .briefings import brief_for
        return brief_for(kind)
    except Exception:  # noqa: BLE001 - briefing is best-effort
        return None


def prettify_race(race: Optional[str]) -> str:
    """Turn a DF race id into plain words.

    "CRUNDLE" -> "crundle", "DEMON_14" -> "demon", "BIRD_TURKEY" ->
    "turkey", "WATER_BUFFALO" -> "water buffalo". The raw id is
    never shown to the agent without its plain form.
    """
    if not race:
        return "unknown creature"
    parts = race.lower().replace("_", " ").split()
    # Strip a trailing number (DEMON_14 is a demon) and a leading
    # "bird" (BIRD_TURKEY is a turkey).
    if parts and parts[-1].isdigit():
        parts = parts[:-1]
    if parts and parts[0] == "bird":
        parts = parts[1:]
    return " ".join(parts) or "unknown creature"


def _cheb3(a: tuple[int, int, int], b: tuple[int, int, int]) -> int:
    return max(abs(a[0] - b[0]), abs(a[1] - b[1]), abs(a[2] - b[2]))


# Job-type verbs for the citizen description. The map lives in
# dwarves.py (JOB_VERBS, shared with the diary feed) so a new job
# token gets plain words everywhere at once; this alias keeps the
# existing uses below unchanged. Only the common ones are mapped;
# anything else falls back to the raw type name, never an invented
# verb.
from .dwarves import JOB_VERBS as _JOB_VERBS  # noqa: E402


def _counter_words(counters: dict[str, Any]) -> list[str]:
    """Plain words for hunger/thirst/sleepiness, from the measured
    live thresholds (hunger eats at ~40,000, thirst drinks at
    ~20,000, sleepiness sleeps at ~50,000)."""
    out = []
    hunger = counters.get("hunger")
    if isinstance(hunger, int):
        if hunger >= 40000:
            out.append("very hungry")
        elif hunger >= 30000:
            out.append("hungry")
        elif hunger >= 20000:
            out.append("getting hungry")
    thirst = counters.get("thirst")
    if isinstance(thirst, int):
        if thirst >= 20000:
            out.append("very thirsty")
        elif thirst >= 15000:
            out.append("thirsty")
        elif thirst >= 10000:
            out.append("getting thirsty")
    sleepiness = counters.get("sleepiness")
    if isinstance(sleepiness, int):
        if sleepiness >= 50000:
            out.append("exhausted, needs sleep")
        elif sleepiness >= 40000:
            out.append("very tired")
        elif sleepiness >= 30000:
            out.append("getting tired")
    return out


def describe_unit(rec: dict[str, Any],
                  surface_z: Optional[int] = None,
                  fort_centre: Optional[tuple[int, int, int]] = None
                  ) -> str:
    """One plain-words sentence (or two) for any unit record.

    Citizens get name, profession, what they are doing, where they
    are, and their state (hunger/thirst/sleepiness/stress/wounds)
    in words, not raw numbers. Compact records (wildlife, visitors,
    livestock, hostiles) get class, race in plain words, position,
    and distance to the nearest dwarf where known. The raw record
    stays alongside; this is the readable form.
    """
    pos = rec.get("pos") or [None, None, None]
    where = _where((pos[0], pos[1], pos[2]), surface_z)
    at = f"at ({pos[0]}, {pos[1]}, z{pos[2]})"
    loc = f"{where}, {at}" if where else at
    kind = rec.get("kind")
    name = rec.get("name") or ""
    # Citizens: the full record (profession, job, counters, stress).
    if kind is None and rec.get("profession"):
        prof = rec["profession"]
        who = f"{name}, a citizen dwarf ({prof.lower()})" \
            if name else f"A citizen dwarf ({prof.lower()})"
        doing = ""
        job = rec.get("job") or {}
        if rec.get("idle"):
            doing = "idle"
        elif job.get("type"):
            doing = _JOB_VERBS.get(job["type"],
                                   f"doing {job['type']}")
        # Per-value coercion (events per-value track): a malformed
        # counters / stress dict reads as empty, a non-int counter
        # or stress category reads as absent — one bad value drops
        # only that citizen's state words, never the snapshot.
        # Bool is not an int.
        counters = rec.get("counters")
        state = _counter_words(
            counters if isinstance(counters, dict) else {})
        stress = rec.get("stress")
        stress = stress if isinstance(stress, dict) else {}
        cat = stress.get("category")
        if isinstance(cat, int) and not isinstance(cat, bool):
            if cat <= 1:
                state.append("highly stressed")
            elif cat == 2:
                state.append("stressed")
        wounds = rec.get("wound_count")
        if isinstance(wounds, int) and not isinstance(wounds, bool) \
                and wounds > 0:
            state.append(f"wounded ({wounds} wound"
                         f"{'s' if wounds != 1 else ''})")
        mood_name = rec.get("mood_name")
        if isinstance(mood_name, str) and mood_name \
                and mood_name != "none":
            state.append(f"in a {mood_name.lower()} mood")
        text = f"{who} is {loc}"
        if doing:
            text += f", {doing}"
        if state:
            joined = "; ".join(state)
            text += ". " + joined[0].upper() + joined[1:]
        return text + "."
    # Compact records and hostiles.
    race = prettify_race(rec.get("race"))
    if kind == "visitor":
        role = rec.get("role") or ""
        what = role if role and role != "visitor" else "visitor"
        noun = f"a {race} ({what})"
    elif kind == "livestock":
        noun = f"a {race} (pet)"
    elif kind == "wildlife":
        noun = f"a {race} (wild animal)"
    elif kind == "hostile":
        noun = f"a {race} (HOSTILE)"
    else:
        noun = f"a {race}"
    if name and name.lower() not in (race, "unit"):
        noun = f"{name}, {noun}"
    text = f"{noun} is {loc}"
    dist = rec.get("dist_nearest_citizen")
    if isinstance(dist, int) and not isinstance(dist, bool):
        text += (f", {dist} tile{'s' if dist != 1 else ''} from "
                 f"the nearest dwarf")
    return text + "."


def _level_gap(pos: tuple[int, int, int],
                 surface_z: Optional[int]) -> str:
    """Plain-words vertical distance from the fort: "many levels
    below the fort", "3 levels below the fort", "on the fort's
    level", "2 levels above the fort". The model cannot tell a
    threat deep below from one 3 levels down from the
    coordinates alone — the gap has to be stated.
    """
    if surface_z is None or pos[2] is None:
        return ""
    gap = surface_z - pos[2]
    if gap == 0:
        # On the fort's level is the default — saying so adds
        # nothing.
        return ""
    if gap > 0:
        return (f"{gap} level{'s' if gap != 1 else ''} "
                f"below the fort")
    gap = -gap
    return f"{gap} level{'s' if gap != 1 else ''} above the fort"


def _where(pos: tuple[int, int, int],
           surface_z: Optional[int]) -> str:
    """Plain-words location for a position: surface / underground /
    deep in the caverns, plus the vertical distance from the fort.
    ``surface_z`` is the embark level (55 on the S1 fort);
    without it the answer is just the coordinates.
    """
    if surface_z is None:
        return ""
    z = pos[2]
    if z >= surface_z - 8:
        base = "on the surface"
    elif z < surface_z - 40:
        base = "deep underground, in the caverns"
    else:
        base = "underground"
    gap = _level_gap(pos, surface_z)
    return f"{base}, {gap}" if gap else base


#: Ticks per in-game year (336 days x 1,200). Arrival ticks are
#: year_ticks, so ages must be computed on the absolute timeline
#: (``year * TICKS_PER_YEAR + year_tick``): a bare year_tick
#: subtraction wraps at the year boundary, and an arrival from
#: late December read as "just arrived" (negative age, never past
#: the attention window) for most of the following year (RA-2).
TICKS_PER_YEAR = 403_200


def _arrival_age(arrival_tick: Any, arrival_year: Any,
                 now_tick: Any, now_year: Any) -> Optional[int]:
    """Age in ticks of an arrival record, or None when undatable.

    Strict ints only (bool is not a tick). With both years known
    the age is absolute, so it stays correct across the year
    boundary; without them it falls back to the bare year_tick
    difference (legacy records). A negative age means the record
    is dated after "now" — a rewind left it in the detector from
    a timeline that no longer happened.
    """
    if type(arrival_tick) is not int or type(now_tick) is not int:
        return None
    if type(arrival_year) is int and type(now_year) is int:
        return ((now_year - arrival_year) * TICKS_PER_YEAR
                + now_tick - arrival_tick)
    return now_tick - arrival_tick


def _date_for_tick(tick: int, year: int) -> str:
    """Calendar date (YYYY-MM-DD) for a year_tick: 1,200 ticks per
    in-game day, 28 days per month. The snapshot tick IS the
    year_tick (125-04-01 == 100800 == 3 months x 28 days x 1200)."""
    day_of_year = max(0, tick) // 1200
    month = day_of_year // 28 + 1
    day = day_of_year % 28 + 1
    return f"{year}-{month:02d}-{day:02d}"


def describe_arrival(data: dict[str, Any],
                     surface_z: Optional[int] = None,
                     arrival_tick: Optional[int] = None,
                     now_tick: Optional[int] = None,
                     year: Optional[int] = None,
                     count: int = 1,
                     now_year: Optional[int] = None) -> str:
    """One plain-words sentence for a new-arrival event's data.

    Carries the class, the position, and (for wildlife) the distance
    to the nearest dwarf, so the agent can judge the risk without
    another query. Says whether the unit just arrived or was already
    here when monitoring started — "just arrived" only when it
    arrived since the last decision tick (age <= 300 game ticks);
    an older arrival names its date, so a troglodyte that arrived
    three ticks ago does not still read as just arrived on every
    later tick (run #12: the same 8 troglodytes said "It just
    arrived." on ticks 2, 3 and 4). ``count`` > 1 renders a cohort
    ("8 troglodytes ... are ...") instead of one unit. ``year`` is
    the ARRIVAL year (the date named is the arrival's own, not the
    current year's) and ``now_year`` the current year; together
    they make the age absolute across the year boundary (RA-2).
    """
    kind = data.get("kind") or "wildlife"
    role = data.get("role") or ""
    race = prettify_race(data.get("race"))
    if kind == "visitor":
        what = role if role and role != "visitor" else "visitor"
        noun = f"a {race} ({what})"
    elif kind == "livestock":
        noun = f"a {race} (pet)"
    elif kind == "cavern_creature":
        # A cavern dweller is not a visitor and not a surface wild
        # animal: it lives in the caverns below the fort.
        noun = f"a {race} (cavern creature)"
    else:
        noun = f"a {race} (wild animal)"
    if count > 1:
        # Plural cohort: "8 troglodytes (cavern creatures) are ..."
        noun = noun.replace("a ", f"{count} ", 1)
        if "(cavern creature)" in noun:
            noun = noun.replace("(cavern creature)",
                                "(cavern creatures)")
        elif "(wild animal)" in noun:
            noun = noun.replace("(wild animal)", "(wild animals)")
        elif "(visitor)" in noun:
            noun = noun.replace("(visitor)", "(visitors)")
        if not noun.split()[1].endswith("s"):
            noun = noun.replace(race, race + "s", 1)
        verb = "are"
    else:
        verb = "is"
    pos = data.get("pos") or [None, None, None]
    where = _where((pos[0], pos[1], pos[2]), surface_z)
    at = f"at ({pos[0]}, {pos[1]}, z{pos[2]})"
    loc = f"{where}, {at}" if where else at
    dist = data.get("dist_nearest_citizen")
    dist_txt = ""
    if isinstance(dist, int):
        dist_txt = (f", {dist} tile{'s' if dist != 1 else ''} from "
                    f"the nearest dwarf")
    if data.get("at_baseline"):
        timing = "They were already here when monitoring started." \
            if count > 1 else \
            "It was already here when monitoring started."
    elif ((_age := _arrival_age(arrival_tick, year,
                                 now_tick, now_year)) is not None
            and (_age > 300 or _age < 0)):
        # Older than the just-arrived age names its date; a
        # future-dated record (rewind) is never "just arrived"
        # either — build_attention drops those, this is the
        # direct-caller guard.
        if type(year) is int and type(arrival_tick) is int:
            timing = (f"{'They' if count > 1 else 'It'} arrived on "
                      f"{_date_for_tick(arrival_tick, year)}.")
        else:
            timing = (f"{'They' if count > 1 else 'It'} arrived "
                      f"earlier.")
    else:
        timing = ("They just arrived." if count > 1
                  else "It just arrived.")
    return f"{noun} {verb} {loc}{dist_txt}. {timing}"


def _death_items(deaths: Any, now_abs_tick: Optional[int],
                   year: Any, fort_save_dir: Any,
                   recent_ticks: int, same_fort_save: Any,
                   ticks_per_year: int,
                   live: bool = False) -> list[dict[str, Any]]:
    """One attention item per recent diagnosed death.

    ``deaths`` is the Store's death rows (``store.deaths()``:
    unit_id / tick / cause / history_ref / fort), optionally
    with a ``name`` the caller resolved from the death event
    or the state's unit lists. A row counts only when it is well-formed (strict-int
    unit_id and tick, non-empty str cause), in the state's
    calendar year, from this fort (same rule as the planner's
    death rule: a row from another fort, when both dirs are
    known, is skipped), not in the future, and within
    ``recent_ticks`` of ``now_abs_tick`` — the same window the
    planner's death rule uses, so attention and the rule agree
    on which deaths are recent. Without a usable clock
    (``now_abs_tick`` / ``year`` not ints) the function
    abstains entirely: unknown is never read as recent. The
    Store's rows are already corroborated (the daemon's
    corroboration gate refutes a death before it is ever
    recorded), so no refuted filter is needed here. The cause
    is the Store's diagnosis, never invented: a row with no
    usable cause is skipped, not guessed at. Most recent
    first, capped at MAX_DEATH_ITEMS; older deaths stay in
    the Events section and the Store. ``live`` drops the
    /v1/memory/why pointer from the item text: live play
    cannot query, and the diagnosed cause already is the
    full diagnosis.
    """
    if type(now_abs_tick) is not int or type(year) is not int:
        return []
    if not isinstance(deaths, (list, tuple)):
        return []
    rows = []
    for death in deaths:
        if not isinstance(death, dict):
            continue
        uid = death.get("unit_id")
        tick = death.get("tick")
        cause = death.get("cause")
        if type(uid) is not int or type(tick) is not int:
            continue
        if not isinstance(cause, str) or not cause.strip():
            continue
        if tick // ticks_per_year != year:
            continue
        fort = death.get("fort")
        if (isinstance(fort, str) and fort
                and isinstance(fort_save_dir, str)
                and fort_save_dir
                and not same_fort_save(fort, fort_save_dir)):
            continue
        if tick > now_abs_tick \
                or now_abs_tick - tick > recent_ticks:
            continue
        rows.append(death)
    rows.sort(key=lambda d: d["tick"], reverse=True)
    items: list[dict[str, Any]] = []
    for death in rows[:MAX_DEATH_ITEMS]:
        uid = death["unit_id"]
        cause = death["cause"].strip()
        name = death.get("name")
        # The name only when the caller resolved one; otherwise
        # the bare unit id — the Store row carries no race or
        # citizen flag, so an unnamed death is never called a
        # dwarf (the recent deaths on the scratch fort were
        # crundles, not citizens).
        who = (f"{name.strip()} (unit {uid})"
               if isinstance(name, str) and name.strip()
               else f"unit {uid}")
        # The diagnosed cause IS the full diagnosis (counters,
        # insanity, slab — store.diagnose_death): the pointer is
        # only the driver's way back to the raw history. Live
        # play has no query route, so the live item carries the
        # cause and no pointer; the driver keeps the pointer.
        text = f"DEATH: {who} — {cause}."
        if not live:
            text += f" Full diagnosis: /v1/memory/why/{uid}."
        items.append({
            "priority": 1, "kind": "unit_death",
            "text": text,
            "unit_id": uid, "pos": None,
            "at_baseline": False, "tick": death["tick"],
            "briefing": _briefing_for("unit_death"),
        })
    if len(rows) > MAX_DEATH_ITEMS:
        items.append({
            "priority": 1, "kind": "deaths_overflow",
            "text": (f"{len(rows) - MAX_DEATH_ITEMS} more "
                     f"died recently — see the Events section."),
            "unit_id": None, "pos": None,
            "at_baseline": False, "tick": None,
        })
    return items


def build_attention(state: dict[str, Any],
                    detector: Any,
                    surface_z: Optional[int] = None,
                    window_ticks: int = ATTENTION_WINDOW_TICKS,
                    loops: Optional[list[dict[str, Any]]] = None,
                    trends: Optional[dict[str, Any]] = None,
                    ghosts: Optional[list[dict[str, Any]]] = None,
                    deaths: Optional[list[dict[str, Any]]] = None,
                    fort_save_dir: str = "",
                    live: bool = False,
                    offerings: Optional[dict[str, Any]] = None
                    ) -> list[dict[str, Any]]:
    """Build the attention list: threats first, then low stocks,
    then new arrivals.

    ``detector`` is the poll diff (its ``arrivals`` property is the
    record of what the agent has been told); it may be None, in
    which case the arrivals are skipped and only the threats +
    stocks are reported. An arrival stays in attention for
    ``window_ticks`` after its tick, then drops out — it is still
    in the journal. ``loops`` is the planner's active loop blocks
    (R2-1 intervention, Planner.loop_warnings): each names a
    failing action+site and its cause, at priority 1, so the model
    sees what is blocked and why instead of repeating it.
    ``deaths`` is the Store's diagnosed death rows
    (``store.deaths()``, optionally name-enriched by the caller):
    each recent one becomes a priority-1 ``unit_death`` item
    carrying the diagnosed cause and the ``unit_death`` briefing,
    so the model learns WHY a dwarf died. ``live`` drops the
    /v1/memory/why pointer from the death item (live play
    cannot query) — the cause is the full diagnosis, so
    nothing is lost. Returns
    items sorted P0-first: {"priority", "kind", "text", "unit_id",
    "pos", "at_baseline", "tick"} (arrivals carry their tick;
    threats and stocks carry none).
    """
    items: list[dict[str, Any]] = []
    status = state.get("status")
    status = status if isinstance(status, dict) else {}
    now_tick = status.get("year_tick")
    units = state.get("units")
    units = units if isinstance(units, dict) else {}
    citizen_list = units.get("citizens")
    citizen_list = citizen_list if isinstance(citizen_list, list) \
        else []
    hostile_list = units.get("hostiles")
    hostile_list = hostile_list if isinstance(hostile_list, list) \
        else []
    citizens = [c.get("pos") for c in citizen_list
                if isinstance(c, dict) and c.get("pos")]
    # Loop blocks (priority 1, R2-1 intervention): a failing
    # action+site the planner will not re-propose while its cause
    # holds. The model must see the block and the cause, or it
    # will keep choosing the same failing action.
    for loop in (loops if isinstance(loops, list) else []):
        if not isinstance(loop, dict):
            continue
        action = str(loop.get("action") or "")
        site = loop.get("site")
        site_txt = (f" at {site}" if site else "")
        pos = None
        if (isinstance(site, (list, tuple)) and len(site) == 3
                and all(isinstance(v, int) and not isinstance(v, bool)
                        for v in site)):
            pos = list(site)
        reason = str(loop.get("reason") or "unknown cause")
        items.append({
            "priority": 1, "kind": "loop",
            "text": (f"LOOP: {action}{site_txt} is blocked — "
                     f"{reason} Do not retry it at this site; "
                     f"work on the next goal instead (brew and "
                     f"gather while drink and food are low)."),
            "unit_id": None, "pos": pos,
            "at_baseline": False, "tick": None,
        })
    # Dying dwarves (priority 0, survival-escalation): a
    # citizen past a distress line (thirst >= 30000, hunger >=
    # 50000 — the planner._distressed lines) is named
    # individually, with the exact counter, so the model cannot
    # skim past a death in progress the way it skimmed the P2
    # distress line while Fikod died of thirst at 65190 (live
    # S2, 2026-12-04). The insane clause is the Fikod
    # correction: a raving/melancholy dwarf does not drink
    # reliably even with drink in stock, so the item never
    # claims brewing will save HIM — it keeps the other dwarves
    # alive. A failure degrades to no item, never a dead
    # attention section.
    try:
        from .survival import dying_citizens
        for _dying in dying_citizens(citizen_list):
            _name = _dying.get("name") or (
                f"unit {_dying['id']}"
                if _dying.get("id") is not None else "a dwarf")
            # One item per need (not one per dwarf): the
            # suggestion maps a thirst item to brew and a hunger
            # item to cook, and a dwarf dying of thirst with
            # drink in stock must not mask a hunger item whose
            # food IS low (or vice versa).
            _thirst = _dying.get("thirst")
            if (isinstance(_thirst, int)
                    and _thirst >= 30000):
                items.append({
                    "priority": 0, "kind": "dying_dwarf",
                    "text": (
                        f"SURVIVAL: {_name} is dying of thirst "
                        f"(thirst {_thirst})"
                        + (" — insane: he will not drink reliably "
                           "even with drink in stock, so brewing "
                           "will not save him."
                           if _dying.get("insane") else
                           " — he will drink if drink is in "
                           "stock.")),
                    "unit_id": _dying.get("id"), "pos": None,
                    "at_baseline": False, "tick": None,
                })
            _hunger = _dying.get("hunger")
            if (isinstance(_hunger, int)
                    and _hunger >= 50000):
                items.append({
                    "priority": 0, "kind": "dying_dwarf",
                    "text": (
                        f"SURVIVAL: {_name} is starving "
                        f"(hunger {_hunger})"
                        + (" — insane: he will not eat, so "
                           "cooking will not save him."
                           if _dying.get("insane") else
                           " — he will eat if food is in stock.")),
                    "unit_id": _dying.get("id"), "pos": None,
                    "at_baseline": False, "tick": None,
                })
    except Exception:  # noqa: BLE001 - attention must not die
        pass
    # Breaking dwarves (priority 1, LP-stress): a dwarf at
    # breaking point gets no production proposed — the model
    # must see WHY, not a silent fort. A citizen classify()
    # rejects (missing/non-dict stress, non-int level/category)
    # carries no classifiable stress and is skipped, never
    # counted — the attention list is advisory and must never
    # raise out of the snapshot. Same degrade as
    # stress_guard._breaking_citizens; classify()'s own
    # fail-loud contract is untouched. The item carries the
    # intervention lines (idle.breaking_interventions): the
    # dwarf's worst unmet needs with the executable route for
    # each — craft / meal relief, the meeting area, or the
    # honest no-route — so the model sees what CAN be done,
    # not only that nothing is proposed. The summary for the
    # interventions is built once here; a failure degrades to
    # the bare item, never a dead attention section. The same
    # loop also emits the early warning (stress
    # .stressed_dwarf_item): a sane highly stressed
    # (category-1) dwarf with a deeply unmet need, one cutoff
    # step from breaking — Fikod Mistêmseng spent a week of
    # in-game time there with no item at all, and by category
    # 0 he was already raving.
    from .idle import breaking_interventions
    from .planner import state_summary as _state_summary_fn
    from .stress import breaking_dwarf_item, stressed_dwarf_item
    _breaking_summary: Optional[dict[str, Any]] = None
    try:
        _breaking_summary = _state_summary_fn(state)
    except Exception:  # noqa: BLE001 - advisory degrade
        _breaking_summary = None
    for c in citizen_list:
        if not isinstance(c, dict):
            continue
        try:
            _interventions = None
            if _breaking_summary is not None:
                try:
                    _interventions = breaking_interventions(
                        _breaking_summary, c)
                except Exception:  # noqa: BLE001 - bare item
                    _interventions = None
            item = breaking_dwarf_item(c, _interventions)
            if item is None:
                item = stressed_dwarf_item(c, _interventions)
        except TypeError:
            continue
        if item is not None:
            items.append(item)
    # Mass idleness (priority 2, idle-and-breaking-dwarf): the
    # S2 live case is 22 of 25 dwarves idle while the fort
    # stays alive — the model keeps the fort alive but does not
    # develop it, and the idle count was buried in the
    # Population line. The item is first-class: the idle count
    # plus the specific work waiting (idle.describe_
    # mass_idleness), so the model sees what to assign, not
    # just that dwarves stand around. A failure degrades to no
    # item, never a dead attention section.
    try:
        from .idle import describe_mass_idleness
        _idle_summary = _breaking_summary
        if _idle_summary is None:
            _idle_summary = _state_summary_fn(state)
        _idle_text = describe_mass_idleness(_idle_summary)
    except Exception:  # noqa: BLE001 - advisory degrade
        _idle_text = None
    if isinstance(_idle_text, str) and _idle_text:
        items.append({
            "priority": 2, "kind": "mass_idleness",
            "text": _idle_text,
            "unit_id": None, "pos": None,
            "at_baseline": False, "tick": None,
        })
    # Threats (priority 1): hostiles, nearest distance to a citizen.
    for h in hostile_list:
        if not isinstance(h, dict):
            continue
        pos = h.get("pos") or [None, None, None]
        dist = None
        if citizens and pos[0] is not None:
            dist = min(_cheb3((pos[0], pos[1], pos[2]),
                              (c[0], c[1], c[2])) for c in citizens)
        race = prettify_race(h.get("race"))
        where = _where((pos[0], pos[1], pos[2]), surface_z)
        loc = f"{where}, at ({pos[0]}, {pos[1]}, z{pos[2]})" \
            if where else f"at ({pos[0]}, {pos[1]}, z{pos[2]})"
        dist_txt = (f", {dist} tiles from the nearest dwarf"
                    if dist is not None else "")
        items.append({
            "priority": 1, "kind": "threat",
            "text": f"HOSTILE: a {race} is {loc}{dist_txt}. "
                    f"Keep dwarves away from it.",
            "unit_id": h.get("id"), "pos": pos,
            "at_baseline": False,
            "briefing": _briefing_for("hostile"),
        })
    # Strange moods (priority 1, R2-17): a moody dwarf without
    # their workshop or materials goes insane after 50,000 idle
    # ticks. The base line comes from moods.mood_snapshot_lines
    # (capped, exceptions only); the probe's demands (state["moods"],
    # daemon-run when a mood is active) add the next demanded item
    # with have/need, and the detector's mood-start tick adds the
    # insanity-clock line. A mood item carries the strange_mood
    # briefing. Without the moods module (or without citizens) this
    # section is skipped, never a crash.
    try:
        from .moods import (demand_have_need, detect_moods,
                            mood_snapshot_lines)
        _moods_ok = True
    except Exception:  # noqa: BLE001 - no mood module, no mood items
        _moods_ok = False
    if _moods_ok:
        citizens_list = units.get("citizens") or []
        # Malformed citizens degrade to no mood items, never a
        # failed attention section: detect_moods validates and
        # raises ValueError on a bad entry (the units section
        # already reports the malformation).
        try:
            moods_now = detect_moods(citizens_list)
        except ValueError:
            moods_now = []
        if moods_now:
            lines = mood_snapshot_lines(state)
            probe = state.get("moods") or {}
            stocks = state.get("stocks") or {}
            items_section = state.get("items") or {}
            started = {}
            if detector is not None:
                started = getattr(detector, "mood_started", {}) or {}
            year = status.get("year")
            for i, mood in enumerate(moods_now):
                text = lines[i] if i < len(lines) else (
                    f"{mood.get('name') or 'A dwarf'} is in a "
                    f"{mood.get('mood_type')} mood")
                if mood.get("mood_type") == "Fell":
                    text += (". A Fell mood murders the nearest "
                             "dwarf and makes a bone/leather object "
                             "from them.")
                elif mood.get("mood_type") == "Macabre":
                    text += (". A Macabre mood needs bones, skulls, "
                             "or vermin remains; it murders no one.")
                start_tick = started.get(mood.get("dwarf_id"))
                if isinstance(start_tick, int) and isinstance(year,
                                                             int):
                    text += (f" Mood started "
                             f"{_date_for_tick(start_tick, year)}; "
                             f"the dwarf goes insane after 50,000 "
                             f"ticks idle without the workshop or "
                             f"materials.")
                elif start_tick is None and mood.get("dwarf_id") \
                        in started:
                    text += (" Mood already active when monitoring "
                             "started; the dwarf goes insane after "
                             "50,000 ticks idle without the workshop "
                             "or materials.")
                if isinstance(probe, dict) and probe.get("active") \
                        and probe.get("dwarf_id") == mood.get("dwarf_id"):
                    demands = probe.get("demands") or []
                    if not demands:
                        text += " No materials demanded yet."
                    elif isinstance(stocks, dict):
                        assessed = demand_have_need(
                            demands, stocks,
                            items_section
                            if isinstance(items_section, dict) else None)
                        idx = assessed.get("blocking_index")
                        if assessed.get("all_satisfied") is True:
                            text += (" Every demanded material is on "
                                     "hand.")
                        elif idx is not None:
                            blocking = assessed["demands"][idx]
                            label = blocking["demand"]["label"]
                            have = blocking.get("have")
                            need = blocking["demand"]["quantity"]
                            if have is None:
                                text += (f" Next demanded: {label} "
                                         f"(stock unknown).")
                            else:
                                text += (f" Next demanded: {label} "
                                         f"(have {have}, need {need}).")
                elif mood.get("stage") != "announced":
                    text += " Demanded materials unknown (the mood " \
                            "probe has not run yet)."
                pos = None
                for c in citizens_list:
                    if isinstance(c, dict) and c.get("id") == \
                            mood.get("dwarf_id"):
                        pos = c.get("pos")
                        break
                items.append({
                    "priority": 1, "kind": "strange_mood",
                    "text": text,
                    "unit_id": mood.get("dwarf_id"), "pos": pos,
                    "at_baseline": False,
                    "briefing": _briefing_for("strange_mood"),
                })
    # Justice (R2-16, planner rules 1-6): a new crime is P1, a
    # punishment downgrade is P1, an expiring mandate is P2, no
    # sheriff with open cases or an active mandate is P3, and a
    # jail below the ~pop/10 request while justice is active is
    # P2. The lines come from justice.justice_snapshot_lines
    # (capped, exceptions only); each item carries its briefing.
    # A case with needs_trial is a decision owed to the PLAYER,
    # never the model — the snapshot carries it as "awaiting
    # player conviction" and no planner step touches it. Without
    # the justice module (or without a justice section) this
    # section is skipped, never a crash; a malformed section
    # degrades to no items, never a false alarm.
    try:
        from .justice import (jail_inventory,
                              justice_snapshot_lines, mandate_watch,
                              punishment_readiness, summarize_case)
        _justice_ok = True
    except Exception:  # noqa: BLE001 - no justice module, no items
        _justice_ok = False
    if _justice_ok:
        try:
            _jsection = state.get("justice")
            # The snapshot lines (capped, exceptions only) are the
            # crime items' base text — crimes come first in the
            # lines, so lines[i] is the i-th open case's line.
            _jlines = justice_snapshot_lines(state)
        except Exception:  # noqa: BLE001 - malformed, no items
            _jsection = None
            _jlines = []
        if isinstance(_jsection, dict):
            try:
                from .justice import parse_justice_probe
                _jparsed = parse_justice_probe(_jsection)
            except Exception:  # noqa: BLE001 - malformed, no items
                _jparsed = {"crimes": [], "incidents": [],
                            "punishments": [], "officers": {},
                            "guard": None, "justice_active": None,
                            "counts": {}}
            _jcitizens = units.get("citizens") or []
            _open = [c for c in _jparsed["crimes"]
                     if c.get("flags") is None
                     or (isinstance(c.get("flags"), dict)
                         and c["flags"].get("sentenced") is not True)]
            for _i, _crime in enumerate(_open):
                try:
                    _case = summarize_case(
                        _crime, _jparsed["incidents"], _jcitizens)
                except Exception:  # noqa: BLE001 - malformed case
                    continue
                _text = _jlines[_i] if _i < len(_jlines) else (
                    f"Justice: {_case['summary']}")
                if _case["needs_trial"] \
                        and _case.get("discovered") is not False:
                    _text += (" Awaiting player conviction — the "
                              "harness never picks a convict.")
                items.append({
                    "priority": 1, "kind": "crime",
                    "text": _text,
                    "unit_id": _case["accused_id"], "pos": None,
                    "at_baseline": False,
                    "briefing": _briefing_for("crime"),
                })
            # Bounded probe (justice-probe-timeout): open cases /
            # active punishments beyond the shown window get ONE
            # aggregate item — the backlog is decision-relevant
            # (sheriff/jail) even when individual cases are not
            # listed. Counts come from the probe, never inferred
            # from the shown lists.
            _counts = _jparsed.get("counts") or {}
            _open_total = _counts.get("crimes_open_total")
            _pun_total = _counts.get("punishments_total")
            _hidden = []
            if isinstance(_open_total, int) \
                    and _open_total > len(_open):
                _hidden.append(
                    f"{_open_total - len(_open)} older open "
                    f"case(s) ({_open_total} open in total)")
            if isinstance(_pun_total, int) and _pun_total > len(
                    _jparsed["punishments"]):
                _hidden.append(
                    f"{_pun_total - len(_jparsed['punishments'])} "
                    f"further active punishment(s) "
                    f"({_pun_total} in total)")
            if _hidden:
                items.append({
                    "priority": 1, "kind": "crime",
                    "text": ("Justice: " + "; ".join(_hidden)
                             + " not individually listed — the "
                             "justice probe shows a bounded "
                             "window; the backlog still needs a "
                             "sheriff and restraints."),
                    "unit_id": None, "pos": None,
                    "at_baseline": False,
                    "briefing": _briefing_for("crime"),
                })
            try:
                from .justice import occupied_from_punishments
                _occupied = occupied_from_punishments(
                    _jparsed["punishments"])
                _jail = jail_inventory(
                    (state.get("buildings") or {}).get("list") or [],
                    citizens=_jcitizens, occupied=_occupied)
            except Exception:  # noqa: BLE001 - malformed, no items
                _jail = None
            try:
                _ready = punishment_readiness(
                    _jparsed["punishments"], _jail)
            except Exception:  # noqa: BLE001 - malformed, no items
                _ready = {"punishments": []}
            for _row in _ready["punishments"]:
                if _row["downgrades_to"] is None:
                    continue
                items.append({
                    "priority": 1, "kind": "punishment_downgrade",
                    "text": (
                        f"PUNISHMENT DOWNGRADE: the "
                        f"{_row['sentence']} sentence for unit "
                        f"{_row['criminal']} downgrades to a "
                        f"beating — {_row['reason']}. "
                        f"Build the missing piece ({_row['missing']}) "
                        f"before the sentence lands."),
                    "unit_id": _row["criminal"], "pos": None,
                    "at_baseline": False,
                    "briefing": _briefing_for("punishment_downgrade"),
                })
            try:
                _watched = mandate_watch(state.get("mandates") or [])
            except Exception:  # noqa: BLE001 - malformed, no items
                _watched = []
            for _mandate in _watched:
                if not _mandate["expiring"]:
                    continue
                _remaining = _mandate["amount_remaining"]
                _total = _mandate["amount_total"]
                _amount = (f"{_remaining} of {_total} left"
                           if _remaining is not None
                           and _total is not None
                           else "amount unknown")
                _ticks = _mandate["ticks_left"]
                _when = (f"{_ticks} ticks left"
                         if _ticks is not None
                         else "time left unknown")
                _pun = _mandate["punishment"] or {}
                _ps = []
                if _pun.get("hammerstrikes"):
                    _ps.append(f"{_pun['hammerstrikes']} hammerstrikes")
                if _pun.get("prison_time"):
                    _ps.append(f"{_pun['prison_time']} month(s) in prison")
                _ptext = ("; the mandate carries " + " and ".join(_ps)
                          if _ps else "")
                items.append({
                    "priority": 2, "kind": "mandate_expiring",
                    "text": (
                        f"MANDATE EXPIRING: "
                        f"{_mandate['item'] or 'unknown item'} "
                        f"({_amount}, {_when}){_ptext}. Fulfil it "
                        f"with a work order, or buy back a banned "
                        f"export before the caravan leaves."),
                    "unit_id": None, "pos": None,
                    "at_baseline": False,
                    "briefing": _briefing_for("mandate_expiring"),
                })
            _officers = _jparsed["officers"]
            _sheriff_filled = bool(
                _officers.get("LAW_ENFORCEMENT") or [])
            if (_open or _watched) and not _sheriff_filled:
                try:
                    from .justice import staffing as _staffing
                    _rec = _staffing(_jcitizens)
                    _pick = _rec.get("recommended_sheriff") or {}
                except Exception:  # noqa: BLE001 - no pick, no name
                    _pick = {}
                _name = _pick.get("name")
                _rec_text = (
                    f" Suggested candidate: {_name} "
                    f"(highest observed combat skill)."
                    if _name else "")
                items.append({
                    "priority": 3, "kind": "no_sheriff",
                    "text": (
                        "No sheriff or captain of the guard is "
                        "appointed, and cases are open or a mandate "
                        "is active. Appoint one on the nobles "
                        "screen — but build restraints first, or "
                        "every sentence becomes a beating."
                        f"{_rec_text}"),
                    "unit_id": _pick.get("id"), "pos": None,
                    "at_baseline": False,
                    "briefing": _briefing_for("no_sheriff"),
                })
            if _jail is not None and _jail.get("missing") \
                    and _jparsed.get("justice_active"):
                items.append({
                    "priority": 2, "kind": "jail_short",
                    "text": (
                        f"JAIL SHORT: {_jail['missing']} designated "
                        f"cell(s) short of the {_jail['requested']} "
                        f"requested (about one tenth of the "
                        f"population, wiki rule). Build a Chain "
                        f"(rope works) or metal Cage and "
                        f"designate_jail it — a beating is what "
                        f"an unprepared fort gets."),
                    "unit_id": None, "pos": None,
                    "at_baseline": False,
                    "briefing": _briefing_for("jail_short"),
                })
    # Industries (R2-20): production chains that cannot run.
    # fuel_out is P1 (a running chain with 0 fuel); ore_out is P2
    # (smelter idle for ore); industry_blocked is P2 (a standing
    # chain whose input hit zero); soap_out is P3; alloy_choice is
    # P2 (bars + fuel + smelter on hand, the choice owed to the
    # model). The lines come from industries.chain_status (the
    # module's verdicts, not re-derived here). Without the
    # industries module (or without stocks) this section is
    # skipped, never a crash; a malformed stocks section degrades
    # to no items, never a false alarm.
    try:
        from .industries import (chain_status, fuel_have_need)
        _ind_ok = True
    except Exception:  # noqa: BLE001 - no module, no items
        _ind_ok = False
    if _ind_ok:
        try:
            ind_status = chain_status(state)
        except Exception:  # noqa: BLE001 - malformed state
            ind_status = {"available": False}
        if ind_status.get("available"):
            chains = ind_status.get("chains") or {}
            stocks = state.get("stocks") or {}
            jobs_list = (state.get("jobs") or {}).get("list") or []
            # fuel_out (P1): a fuel-needing job queued with 0 fuel.
            fuel_res = fuel_have_need(stocks, jobs_list)
            if fuel_res.get("refusal"):
                items.append({
                    "priority": 1, "kind": "fuel_out",
                    "text": fuel_res["refusal"],
                    "unit_id": None, "pos": None,
                    "at_baseline": False,
                    "briefing": _briefing_for("fuel_out"),
                })
            # ore_out (P2): smelter standing, ore the missing piece.
            metal = chains.get("metal") or {}
            if (metal.get("present") and not metal.get("can_run")
                    and isinstance(metal.get("reason"), str)
                    and "ore" in metal["reason"]):
                items.append({
                    "priority": 2, "kind": "ore_out",
                    "text": f"Smelter idle for ore: {metal['reason']}.",
                    "unit_id": None, "pos": None,
                    "at_baseline": False,
                    "briefing": _briefing_for("ore_out"),
                })
            # soap_out (P3): ashery standing, ash at zero.
            soap = chains.get("soap") or {}
            if (soap.get("present") and not soap.get("can_run")
                    and (soap.get("inputs") or {}).get("ash") == 0):
                items.append({
                    "priority": 3, "kind": "soap_out",
                    "text": "Soap chain out: the ashery has no ash "
                            "to make lye with.",
                    "unit_id": None, "pos": None,
                    "at_baseline": False,
                    "briefing": _briefing_for("soap_out"),
                })
            # industry_blocked (P2): any other standing chain whose
            # input is at zero (wood, rough gems, ...). Metal,
            # fuel, and soap have their own items above.
            for name in ("glass", "ceramics", "wood", "bone",
                         "leather", "gems", "milling"):
                chain = chains.get(name) or {}
                if not chain.get("present") or chain.get("can_run"):
                    continue
                inputs = chain.get("inputs") or {}
                zero = [k for k, v in inputs.items() if v == 0]
                if not zero:
                    continue
                items.append({
                    "priority": 2, "kind": "industry_blocked",
                    "text": f"Industry blocked: {name} cannot run "
                            f"({', '.join(zero)} at zero).",
                    "unit_id": None, "pos": None,
                    "at_baseline": False,
                    "briefing": _briefing_for("industry_blocked"),
                })
            # alloy_choice (P2): smelter + bars + fuel on hand, so
            # an alloy can be made — the choice is owed to the
            # model, never a default.
            bars = stocks.get("metal_bar_units")
            fuel = fuel_res.get("have")
            if (metal.get("present") and isinstance(bars, int)
                    and bars > 0 and isinstance(fuel, int)
                    and fuel > 0):
                items.append({
                    "priority": 2, "kind": "alloy_choice",
                    "text": f"Alloy choice owed: smelter, {bars} "
                            f"bar(s) and {fuel} fuel on hand — name "
                            "the alloy reaction to queue.",
                    "unit_id": None, "pos": None,
                    "at_baseline": False,
                    "briefing": _briefing_for("alloy_choice"),
                })
    # Flood (R2-14): water in fort areas where it should not be,
    # from the daemon's slow-cadence water scan (state["flood"],
    # the detect_flood result — never derived here). Critical and
    # danger floods are P1 like a hostile at the door; a watch
    # flood is P2 like low stocks. The item carries the
    # decisions_owed the response plan names (isolate / rescue /
    # refused drain) so the model sees what it must decide, and
    # the drain_flood action when the plan has an executable drain
    # step. The text never uses "drink"/"thirst"/"food"/"hunger":
    # the suggestion scanner below keys on those words, and a
    # flood item must suggest the flood response, never brewing.
    # A malformed flood value degrades to no item, never a false
    # alarm.
    try:
        _flood = state.get("flood")
        if isinstance(_flood, dict) and _flood.get("ok") is True \
                and _flood.get("flood") is True:
            _sev = _flood.get("severity")
            _summary = _flood.get("summary") \
                or "water in fort areas"
            _flood_text = f"FLOOD ({_sev}): {_summary}."
            _plan = state.get("flood_plan")
            _owed: list[str] = []
            _drainable = False
            if isinstance(_plan, dict):
                for _d in _plan.get("decisions_owed") or []:
                    if isinstance(_d, dict) and _d.get("step"):
                        _owed.append(str(_d["step"]))
                for _s in _plan.get("steps") or []:
                    if isinstance(_s, dict) \
                            and _s.get("task") == "drain the flood" \
                            and _s.get("executable") is True:
                        _drainable = True
            if _owed:
                _flood_text += (" Decisions owed: "
                                + ", ".join(_owed) + ".")
            if _drainable:
                _flood_text += (" Drain: run drain_flood — it digs "
                                "the drainage tunnel to a safe "
                                "outlet and verifies the water drops.")
            _clusters = _flood.get("clusters") or []
            _pos = None
            if _clusters and isinstance(_clusters[0], dict):
                _c = _clusters[0].get("centroid")
                if isinstance(_c, (list, tuple)) and len(_c) == 3:
                    _pos = [int(v) for v in _c]
            items.append({
                "priority": 1 if _sev in ("critical", "danger") else 2,
                "kind": "flood",
                "text": _flood_text,
                "unit_id": None, "pos": _pos,
                "at_baseline": False,
                "tick": _flood.get("tick"),
                "briefing": _briefing_for("flood"),
            })
    except Exception:  # noqa: BLE001 - attention must not die
        pass
    # Low stocks (design §6.1: "what is wrong"): low drink/food
    # are the fort's most common killers, and the suggestion maps
    # them to the brew/cook tasks. The thresholds match the
    # planner's (DRINK_WARN 20 / CRITICAL 5, FOOD_WARN 15 /
    # CRITICAL 5). These need no detector — they come straight
    # from the state.
    stocks = state.get("stocks")
    stocks = stocks if isinstance(stocks, dict) else {}
    # VG-17: the food number is the eat-now count (edible raw +
    # prepared meals), not the legacy food total — a fort on 300
    # inedible plants is starving, a fort on 329 fruit is not.
    # A collect predating edible_raw falls back to food_units
    # (see materials.eat_now_units).
    from .materials import eat_now_units
    for key, label, warn, crit in (
            ("drink_units", "Drink", 20, 5),
            ("food_units", "Food", 15, 5)):
        if key == "food_units":
            n = eat_now_units(stocks, state.get("items"))
            unit_word = "edible units"
        else:
            n = stocks.get(key)
            unit_word = "units"
        # Per-value coercion (events per-value track): a bool is
        # not an int — isinstance(True, int) is True, so a bool
        # drink would read as 1 and render a false CRITICAL.
        # type(n) is int excludes bools; a malformed stock
        # degrades to no low-stock item, never a false alarm.
        if type(n) is not int:
            continue
        if n <= crit:
            items.append({
                "priority": 1, "kind": f"low_{label.lower()}",
                "text": f"{label} is CRITICAL: {n} {unit_word} left. "
                        f"The fort will run out in days.",
                "unit_id": None, "pos": None,
                "at_baseline": False,
                "briefing": _briefing_for(f"low_{label.lower()}"),
            })
        elif n <= warn:
            items.append({
                "priority": 2, "kind": f"low_{label.lower()}",
                "text": f"{label} is low: {n} {unit_word} left.",
                "unit_id": None, "pos": None,
                "at_baseline": False,
                "briefing": _briefing_for(f"low_{label.lower()}"),
            })
    # Clothing (R2-19, CLOTHING.md §14.4): naked is P1, barefoot
    # and tattered are P2, all carrying the one `clothing`
    # briefing. An empty cloth stock (no cloth AND no thread)
    # is P2 — the chain has nothing to make clothes from. The
    # summary is computed from the same fresh collect the
    # snapshot reads, so attention and the Clothing section
    # cannot disagree. A failure here degrades to no clothing
    # items, never a dead attention section.
    try:
        from .clothing import compute_clothing
        _cloth = compute_clothing(state)
    except Exception:  # noqa: BLE001 - attention must not die
        _cloth = {"available": False}
    if _cloth.get("available"):
        _naked = _cloth.get("naked") or []
        if _naked:
            _shown = ", ".join(str(n) for n in _naked[:3])
            _more = (f" (+{len(_naked) - 3} more)"
                     if len(_naked) > 3 else "")
            items.append({
                "priority": 1, "kind": "naked_dwarf",
                "text": (f"NAKED: {_shown}{_more} — missing upper "
                         f"body, lower body, and footwear. Unhappy "
                         f"thoughts from nudity stack toward a "
                         f"tantrum."),
                "unit_id": None, "pos": None,
                "at_baseline": False,
                "briefing": _briefing_for("clothing"),
            })
        _barefoot = [n for n in (_cloth.get("barefoot") or [])
                     if n not in _naked]
        if _barefoot:
            _shown = ", ".join(str(n) for n in _barefoot[:3])
            _more = (f" (+{len(_barefoot) - 3} more)"
                     if len(_barefoot) > 3 else "")
            items.append({
                "priority": 2, "kind": "barefoot_dwarf",
                "text": (f"BAREFOOT: {_shown}{_more} — no footwear. "
                         f"Bare feet step in contaminants, and "
                         f"missing footwear is an unhappy thought. "
                         f"Make shoes first (CLOTHING.md §5.5)."),
                "unit_id": None, "pos": None,
                "at_baseline": False,
                "briefing": _briefing_for("clothing"),
            })
        _tattered = _cloth.get("tattered") or []
        if _tattered:
            _shown = ", ".join(
                f"{t.get('name')} ({t.get('item')} "
                f"{'X' if t.get('wear') == 2 else 'XX'})"
                for t in _tattered[:3])
            _more = (f" (+{len(_tattered) - 3} more)"
                     if len(_tattered) > 3 else "")
            items.append({
                "priority": 2, "kind": "tattered_clothing",
                "text": (f"TATTERED: {_shown}{_more} — worn at X or "
                         f"XX wear. Replace now; a tattered garment "
                         f"is an unhappy thought even when the dwarf "
                         f"is covered."),
                "unit_id": None, "pos": None,
                "at_baseline": False,
                "briefing": _briefing_for("clothing"),
            })
        # Empty only on a KNOWN zero: a state with no cloth read
        # (no headlines, no by_material, no items section) must
        # not fire — it would put a P2 + a never-cut briefing on
        # every minimal or old state.
        _cloth_usable = (_cloth.get("cloth_reachable")
                         if _cloth.get("cloth_reachable_known")
                         else _cloth.get("cloth"))
        _thread_usable = (_cloth.get("thread_reachable")
                          if _cloth.get("thread_reachable_known")
                          else _cloth.get("thread"))
        if _cloth.get("cloth_known") and _cloth.get("thread_known") \
                and _cloth_usable == 0 and _thread_usable == 0:
            _stranded = ((_cloth.get("thread") or 0)
                         + (_cloth.get("cloth") or 0))
            items.append({
                "priority": 2, "kind": "empty_cloth_stock",
                "text": ("No reachable cloth and no reachable "
                         "thread — the clothing chain has nothing "
                         "to make clothes from"
                         + (f" ({_stranded} stranded out of reach)"
                            if _stranded else "")
                         + ". Gather webs, shear, or grow fiber."),
                "unit_id": None, "pos": None,
                "at_baseline": False,
                "briefing": _briefing_for("clothing"),
            })
    # Recent deaths (priority 1): a dwarf died, and the model
    # must learn WHY — the Store's diagnosis, in the item, with
    # the unit_death briefing attached. The Events section carries
    # the same cause
    # on the death line; this item is the plain-words rendering
    # the briefing attaches to, not a third copy of it. A
    # failure here degrades to no death items, never a dead
    # attention section.
    try:
        from .clock import (TICKS_PER_YEAR,
                            absolute_tick_from_state)
        from .events import same_fort_save
        from .planner import DEATH_RECENT_TICKS
        _now_abs = absolute_tick_from_state(state)
        _year = status.get("year")
        items.extend(_death_items(
            deaths, _now_abs, _year, fort_save_dir,
            DEATH_RECENT_TICKS, same_fort_save, TICKS_PER_YEAR,
            live=live))
    except Exception:  # noqa: BLE001 - attention must not die
        pass
    # LP-13 survival items (trend / distress / ghost): after the
    # low-stocks block, before arrivals, so a threat-heavy tick
    # can push a trend item out of the 8-item cap (a hostile at
    # the door outranks a 15-day food trend) while the trend
    # decision still fires regardless of attention. The items
    # carry briefing_kind; distress/ghost carry None there, so
    # they fall back to their kind (the new BRIEFINGS entries).
    # A failure here degrades to no survival items, never a dead
    # attention section.
    try:
        from .planner import _distressed, state_summary
        from .survival import survival_attention_items
        _summary = state_summary(state)
        for _it in survival_attention_items(
                _summary, trends, _distressed(_summary),
                ghosts or []):
            _kind = _it.pop("briefing_kind", None) \
                or _it.get("kind")
            _it["briefing"] = _briefing_for(_kind) \
                if _kind else None
            items.append(_it)
        # G1/VG-37: unburied dead (burial prevention). One
        # counts-only item; names ride the dead line.
        from .burial import burial_attention_item
        _burial = burial_attention_item(_summary)
        if _burial is not None:
            _kind = _burial.pop("briefing_kind", None) \
                or _burial.get("kind")
            _burial["briefing"] = _briefing_for(_kind) \
                if _kind else None
            items.append(_burial)
        # R2-12: urgent water security, no well.
        from .wells import well_attention_item
        _well = well_attention_item(_summary)
        if _well is not None:
            _kind = _well.pop("briefing_kind", None) \
                or _well.get("kind")
            _well["briefing"] = _briefing_for(_kind) \
                if _kind else None
            items.append(_well)
    except Exception:  # noqa: BLE001 - attention must not die
        pass
    # New arrivals (priority 2 for visitors and near wildlife, 3 for
    # the rest): from the detector's record, inside the window.
    # Baseline arrivals get the long window (7 in-game days): they
    # were already present at the first snapshot, and the agent's
    # first planner tick may come much later than the 1,200-tick
    # (one-day) window.
    #
    # A "visitor" deep underground is not a visitor at all: units.lua
    # labels any non-citizen, non-hostile, non-animal humanoid a
    # visitor, so demons, trolls and troglodytes in the caverns
    # arrived as "visitors" with immigration/agent/war wiki refs
    # (run #12). A humanoid more than 40 levels below the fort is
    # reclassified here as a cavern creature — the right class, the
    # right briefing, and the deep-demotion below applies to it.
    # Same-tick cohorts of one race (a troglodyte pack arriving
    # together) collapse into ONE item: eight verbatim entries filled
    # the whole attention list every tick in run #12.
    raw_arrivals = []
    for rec in (detector.arrivals if detector is not None else []):
        if not isinstance(rec, dict):
            continue
        tick = rec.get("tick")
        window = (BASELINE_WINDOW_TICKS if rec.get("at_baseline")
                  else window_ticks)
        # Absolute age (RA-2): the bare year_tick difference wraps
        # at the year boundary, so a late-December arrival never
        # aged out and read "just arrived" into the next year.
        # A future-dated record (age < 0, left by a rewind) is
        # dropped too: it has not happened in this timeline.
        age = _arrival_age(tick, rec.get("year"),
                           now_tick, status.get("year"))
        if age is not None and (age > window or age < 0):
            continue
        raw = rec.get("data")
        data = dict(raw) if isinstance(raw, dict) else {}
        pos = data.get("pos") or [None, None, None]
        if (data.get("kind") == "visitor"
                and surface_z is not None
                and isinstance(pos[2], int)
                and surface_z - pos[2] > 40):
            data["kind"] = "cavern_creature"
        raw_arrivals.append((rec, data))
    # Cohort grouping: same kind + race + tick + baseline flag, all
    # within 25 tiles of the first, is one arrival event, not N.
    groups: list[list[tuple[dict, dict]]] = []
    for rec, data in raw_arrivals:
        placed = False
        for g in groups:
            grec, gdata = g[0]
            if (gdata.get("kind") != data.get("kind")
                    or gdata.get("race") != data.get("race")
                    or grec.get("tick") != rec.get("tick")
                    or grec.get("year") != rec.get("year")
                    or bool(grec.get("at_baseline"))
                    != bool(rec.get("at_baseline"))):
                continue
            gpos = gdata.get("pos") or [None, None, None]
            pos = data.get("pos") or [None, None, None]
            if (isinstance(gpos[0], int) and isinstance(pos[0], int)
                    and _cheb3((gpos[0], gpos[1], gpos[2]),
                               (pos[0], pos[1], pos[2])) <= 25):
                g.append((rec, data))
                placed = True
                break
        if not placed:
            groups.append([(rec, data)])
    for group in groups:
        rec, data = group[0]
        tick = rec.get("tick")
        # The arrival's own year, not the current one: the date
        # named and the age both belong to the arrival (RA-2).
        year = rec.get("year")
        now_year = status.get("year")
        severity = "warning" if data.get("kind") == "visitor" else \
            ("warning" if isinstance(
                data.get("dist_nearest_citizen"), int)
             and data["dist_nearest_citizen"] <= 15 else "info")
        priority = 2 if severity == "warning" else 3
        # Far below the fort: a wild animal deep below in the
        # caverns is not an urgent arrival, however close it looks
        # in the horizontal plane. Demote it to info (P3) — the
        # level gap is now in its text, so the model can still see
        # it. Visitors are never demoted: they come to the fort.
        # Cavern creatures are demoted the same way: they live
        # down there, they are not coming to the fort.
        pos = data.get("pos") or [None, None, None]
        if (data.get("kind") != "visitor"
                and surface_z is not None
                and isinstance(pos[2], int)
                and surface_z - pos[2] > 40):
            priority = 3
        briefing_kind = ("cavern_creature"
                         if data.get("kind") == "cavern_creature"
                         else "new_arrival")
        items.append({
            "priority": priority, "kind": "new_arrival",
            "text": describe_arrival(
                data, surface_z,
                arrival_tick=tick if type(tick) is int else None,
                now_tick=now_tick if type(now_tick) is int
                else None,
                year=year if type(year) is int else None,
                count=len(group),
                now_year=now_year if type(now_year) is int
                else None),
            "unit_id": data.get("unit_id"), "pos": data.get("pos"),
            "unit_ids": [d.get("unit_id") for _, d in group],
            "at_baseline": bool(rec.get("at_baseline")),
            "tick": tick,
            "briefing": _briefing_for(briefing_kind),
        })
    # P0-first: priority ascending, most recent first within a
    # priority. (Python's sort is stable, so equal keys keep
    # insertion order: threats before arrivals, arrivals in
    # emission order.)
    # R2-28 briefing fold-in: promoted skills / deviation
    # lessons / synthesis lines declared relevant to a
    # briefing kind ride that briefing (bounded in
    # briefings.attach_offering). No offerings (the default)
    # changes nothing; a malformed offering attaches nothing.
    if isinstance(offerings, dict) and offerings:
        from .briefings import attach_offering
        for it in items:
            briefing = it.get("briefing")
            if isinstance(briefing, dict):
                kind = briefing.get("kind") or it.get("kind")
                if isinstance(kind, str):
                    it["briefing"] = attach_offering(
                        briefing, offerings.get(kind))
    items.sort(key=lambda it: (it["priority"],
                               -(it.get("tick")
                                 if type(it.get("tick")) is int
                                 else 0)))
    return items
