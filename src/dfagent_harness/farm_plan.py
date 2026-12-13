"""Season plan and crop choice (FARMING_PLAN.md Phase 1).

Pure decision logic over fresh collects: which crop each farm plot
grows this season, under the plan's rules in order (FARMING_PLAN.md
section 4.1):

  1. the staple first — one plot always grows plump helmets (dark)
     or the best-ranked surface brewable (light) every season,
     because drink is the survival need;
  2. the season's industrial crop second — pig tail / cave wheat /
     sweet pod / quarry bush underground, rope reed / longland
     grass above ground — only when the fort has the workshop to
     process it;
  3. variety third — a different brewable, for drink variety;
  4. dye last — dimple cup only with a loom AND a dyer;
  5. never plant a crop the fort has no seeds for, no workshop to
     process, or no days left to ripen.

Seasons, growdur and depth come from the live plant raws
(probe_crop.lua) — this module never hardcodes them. What it does
carry is the ROLE table: which raw is the staple, which is
industrial and what workshop it needs, which is dye. Roles are
design (FARMING_PLAN.md section 2.4); facts are live.

Ranking is by need, not by seed count alone: the tier order above
is the ranking, and seed count breaks ties inside a tier. The old
farm task ranked purely by most seeds; the plan ranks by what the
fort needs first.

The days-left rule (FARMING_PLAN.md section 2.1): never set a
crop with fewer days left in the season than it needs to ripen.
growdur is in units of 100 ticks (300 = 25 days, 500 = 42 days);
days needed = ceil(growdur / 12). A crop set for a season other
than the current one has the whole season ahead of it (84 days),
so the check only bites on the current season.

Malformed input fails closed: every parser returns None (or skips
the crop) instead of guessing, so a bad clock or a bad growdur
can never produce a plan that plants a crop that will not ripen.
"""

from __future__ import annotations

from typing import Any, Optional

__all__ = [
    "CROP_ROLES",
    "DAYS_PER_SEASON",
    "SEASON_NAMES",
    "SURFACE_CANDIDATES",
    "UNDERGROUND_CANDIDATES",
    "compute_season_plan",
    "days_left_for_season",
    "days_left_in_season",
    "days_to_grow",
    "season_of_year_tick",
]

#: A season is 3 months of 28 days: 84 days. A year is 336 days.
DAYS_PER_SEASON = 84

#: Ticks per in-game day (1200) and per year (403200).
TICKS_PER_DAY = 1200
TICKS_PER_YEAR = 403200

SEASON_NAMES = ("spring", "summer", "autumn", "winter")

#: Role tiers, in plan order (FARMING_PLAN.md section 4.1).
#: The tier IS the need ranking: staple (drink survival) first,
#: industrial second, variety third, dye last.
ROLE_STAPLE = "staple"
ROLE_INDUSTRIAL = "industrial"
ROLE_VARIETY = "variety"
ROLE_DYE = "dye"
_ROLE_ORDER = (ROLE_STAPLE, ROLE_INDUSTRIAL, ROLE_VARIETY, ROLE_DYE)

#: Crop roles (FARMING_PLAN.md section 2.4). "workshops" is the set
#: of workshop subtypes that can process the crop; an industrial
#: crop needs ANY of them present, a dye crop needs ALL of them
#: (a loom AND a dyer — FARMING_PLAN.md section 4.1 rule 4).
#: "product" is the one-line why the plan names for the crop.
#: Seasons / growdur / depth are NOT here: they come from the live
#: raws via probe_crop.lua, never from this table.
CROP_ROLES: dict[str, dict[str, Any]] = {
    # Underground (subterranean) crops — the six dwarven crops.
    "MUSHROOM_HELMET_PLUMP": {
        "role": ROLE_STAPLE, "workshops": (),
        "product": "staple, food and drink"},
    "GRASS_TAIL_PIG": {
        "role": ROLE_INDUSTRIAL, "workshops": ("Farmers",),
        "product": "cloth (thread)"},
    "GRASS_WHEAT_CAVE": {
        "role": ROLE_INDUSTRIAL, "workshops": ("Quern", "Millstone"),
        "product": "flour"},
    "POD_SWEET": {
        "role": ROLE_INDUSTRIAL,
        "workshops": ("Millstone", "Farmers"),
        "product": "sugar / syrup"},
    "BUSH_QUARRY": {
        "role": ROLE_INDUSTRIAL,
        "workshops": ("Farmers", "ScrewPress"),
        "product": "leaves / oil"},
    "MUSHROOM_CUP_DIMPLE": {
        "role": ROLE_DYE, "workshops": ("Loom", "Dyer"),
        "needs_all_workshops": True, "product": "dye"},
    # Above-ground crops the harness knows (verified live
    # 2026-11-27 and 2026-11-29).
    # STRAWBERRY (wild strawberry, the plan's above-ground staple
    # in the wiki) is NOT here: probe_crop was run live on scratch
    # 2026-12-04 and there is no STRAWBERRY plant raw in DF
    # 0.47.05 at all, so it can never be planted. Until a verified
    # above-ground staple exists, the light staple falls back to
    # the best-ranked brewable below.
    "REED_ROPE": {
        "role": ROLE_INDUSTRIAL, "workshops": ("Farmers",),
        "product": "cloth (thread)"},
    "GRASS_LONGLAND": {
        "role": ROLE_INDUSTRIAL,
        "workshops": ("Quern", "Millstone"), "product": "flour"},
    "BILBERRY": {
        "role": ROLE_VARIETY, "workshops": (),
        "product": "drink variety"},
    "RASPBERRY": {
        "role": ROLE_VARIETY, "workshops": (),
        "product": "drink variety"},
    "TURNIP": {
        "role": ROLE_VARIETY, "workshops": (),
        "product": "drink variety"},
    "FINGER_MILLET": {
        "role": ROLE_VARIETY, "workshops": (),
        "product": "drink variety"},
    "KANIWA": {
        "role": ROLE_VARIETY, "workshops": (),
        "product": "drink variety"},
}

#: Candidate crops per plot light, in the order the plan
#: considers them (role order is applied by the ranking, not by
#: this list order — the list only bounds the probe set).
UNDERGROUND_CANDIDATES = (
    "MUSHROOM_HELMET_PLUMP", "GRASS_TAIL_PIG", "GRASS_WHEAT_CAVE",
    "POD_SWEET", "BUSH_QUARRY", "MUSHROOM_CUP_DIMPLE",
)
SURFACE_CANDIDATES = (
    "REED_ROPE", "GRASS_LONGLAND", "BILBERRY",
    "RASPBERRY", "TURNIP", "FINGER_MILLET", "KANIWA",
)


def _require_clock_int(name: str, value: Any) -> Optional[int]:
    """A clock value as a strict int (bools rejected), else None.

    Mirrors clock._require_clock_int's type rule, returning None
    instead of raising: the plan fails closed on a bad clock
    rather than raising out of a pure function.
    """
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def season_of_year_tick(year_tick: Any) -> Optional[int]:
    """Season index (0-3) of a year tick, or None when malformed.

    year_tick is df.global.cur_year_tick in 0..403199; a season
    is 84 days of 1200 ticks.
    """
    tick = _require_clock_int("year_tick", year_tick)
    if tick is None or tick < 0 or tick >= TICKS_PER_YEAR:
        return None
    return (tick // TICKS_PER_DAY) // DAYS_PER_SEASON


def days_left_in_season(year_tick: Any) -> Optional[int]:
    """Days left in the current season (1-84), or None malformed.

    Day 1 of a season has 84 days left; the last day has 1.
    """
    tick = _require_clock_int("year_tick", year_tick)
    if tick is None or tick < 0 or tick >= TICKS_PER_YEAR:
        return None
    day_of_year = tick // TICKS_PER_DAY
    return DAYS_PER_SEASON - (day_of_year % DAYS_PER_SEASON)


def days_left_for_season(year_tick: Any,
                         target_season: Any) -> Optional[int]:
    """Days left to ripen a crop set for ``target_season``.

    The current season has whatever is left of it; any other
    season (past or future) is planted at its start, so the whole
    84 days are ahead of it. None when the clock or the season
    is malformed.
    """
    if (isinstance(target_season, bool)
            or not isinstance(target_season, int)
            or target_season not in (0, 1, 2, 3)):
        return None
    cur = season_of_year_tick(year_tick)
    if cur is None:
        return None
    if target_season != cur:
        return DAYS_PER_SEASON
    return days_left_in_season(year_tick)


def days_to_grow(growdur: Any) -> Optional[int]:
    """Days a crop needs to ripen from its growdur, or None bad.

    growdur is in units of 100 ticks (FARMING.md): 300 is 25
    days, 500 is 41.666 days, i.e. 42. Ceiling division, so a
    crop is never claimed ripe a day early.
    """
    if isinstance(growdur, bool) or not isinstance(growdur, int):
        return None
    if growdur < 0:
        return None
    return -(-growdur // 12)


def _crop_fact(crops: Any, raw: str) -> Optional[dict[str, Any]]:
    """One crop's live facts, or None when absent / malformed."""
    if not isinstance(crops, dict):
        return None
    fact = crops.get(raw)
    if not isinstance(fact, dict):
        return None
    return fact


def _seed_units(seeds: Any, raw: str) -> int:
    """Seeds on hand for a crop (0 when unknown — never guessed)."""
    if not isinstance(seeds, dict):
        return 0
    have = seeds.get(raw)
    if isinstance(have, dict):
        units = have.get("units")
    elif isinstance(have, int) and not isinstance(have, bool):
        units = have
    else:
        units = None
    if not isinstance(units, int) or isinstance(units, bool):
        return 0
    return max(0, units)


def _workshop_gate(role: dict[str, Any],
                   workshops: Any) -> bool:
    """True when the fort has the workshop(s) the crop needs.

    A staple or variety crop needs none. An industrial crop
    needs ANY of its workshops; a dye crop needs ALL of them.
    An unknown workshop set fails closed (no workshop, no
    industrial crop) — never assume the fort has one.
    """
    needed = role.get("workshops") or ()
    if not needed:
        return True
    if not isinstance(workshops, (set, frozenset, list, tuple)):
        return False
    have = set(workshops)
    if role.get("needs_all_workshops"):
        return all(w in have for w in needed)
    return any(w in have for w in needed)


def _ranked_candidates(underground: bool, crops: Any, seeds: Any,
                       season: int, days_left: Optional[int],
                       workshops: Any,
                       biomes: Optional[Any] = None,
                       remaining: Optional[dict[str, int]] = None
                       ) -> tuple[list[tuple[str, str]],
                                  tuple[str, ...]]:
    """Crops a plot of this light may grow, ranked by need.

    Each entry is (raw, why). Ranking: role tier first (staple,
    industrial, variety, dye — FARMING_PLAN.md section 4.1),
    seed count second (most seeds first). A crop is excluded
    when it does not grow this season, the fort has no seeds
    for it, its workshop is missing, it does not grow in the
    plot's biome (above-ground crops only — subterranean crops
    skip the biome check, as set_farm_crop does), or it cannot
    ripen in the days left (days_left None skips the ripeness
    check — the set_farm_crop action still enforces it live;
    the plan never claims a check it could not run). ``remaining``
    is the seed stock left after earlier plots took theirs (the
    plan deducts a plot's tiles from the crop it assigns, so 9
    seeds never plan two 9-tile plots of one crop); when it is
    None the raw seed counts are used. Returns (ranked,
    biome_biomes): biome_biomes is the plot's BIOME_* names
    (sorted) when the biome gate is the reason no seeded crop is
    plantable — a seeded in-season crop exists, but none of the
    seeded in-season crops grows in the plot's biome — else
    empty. The fallow why names the biome only from this tuple,
    never by re-deriving the gate.
    """
    # Candidate set: the role table's crops PLUS every other
    # crop the caller probed facts for (the daemon probes every
    # seeded raw). A fort's actual seed stock is mostly gathered
    # surface crops (Zokunthob 1051-02-19: RYE 29, WHITE_MILLET
    # 25, QUINOA 21 — none of them in SURFACE_CANDIDATES, so the
    # plan declared the plot fallow while 75 plantable seeds sat
    # in stock). An unlisted crop ranks as variety with no
    # workshop gate; season/depth/biome/ripeness still come from
    # its live facts, so trees and shrubs (no season flags) are
    # excluded by the season check, never by a hardcoded list.
    cands = list(UNDERGROUND_CANDIDATES if underground
                 else SURFACE_CANDIDATES)
    if isinstance(crops, dict):
        for raw in crops:
            if isinstance(raw, str) and raw not in cands:
                cands.append(raw)
    want_biomes = None
    if not underground and isinstance(biomes, list):
        want_biomes = {f"BIOME_{b}" for b in biomes
                       if isinstance(b, str)}
    ranked: list[tuple[int, int, str, str]] = []
    # Whether the plot's biome is the reason no seeded crop is
    # plantable: a seeded in-season crop exists, but none of the
    # seeded in-season crops grows in the plot's biome. A seeded
    # crop that passes the biome gate but fails a later check
    # (workshop, days left) is not a biome failure, so it must
    # not set the flag.
    seeded_in_season = False
    seeded_passes_biome = False
    for raw in cands:
        role = CROP_ROLES.get(raw) or {
            "role": ROLE_VARIETY, "workshops": (),
            "product": "seeded crop on hand"}
        fact = _crop_fact(crops, raw)
        if fact is None:
            continue
        seasons = fact.get("seasons") or []
        if SEASON_NAMES[season].upper() not in [
                str(s).upper() for s in seasons]:
            continue
        depth_min = fact.get("depth_min")
        if (isinstance(depth_min, bool)
                or not isinstance(depth_min, int)):
            continue
        if (depth_min >= 1) != underground:
            continue
        have_seeds = (_seed_units(seeds, raw) if remaining is None
                      else remaining.get(raw, 0))
        if have_seeds >= 1:
            seeded_in_season = True
        if want_biomes is not None:
            # ANY tile biome, not ALL: DF gates the crop list on
            # the biomes the plot touches, then plants per tile.
            # Zokunthob plot #5 is 7 SWAMP_TEMPERATE_SALTWATER +
            # 2 GLACIER tiles; no crop grows in GLACIER, so the
            # old all-biomes gate declared the plot biome-dead
            # forever (34 failed task:farm, 0 planted). Live
            # scratch 2026-12-13: RYE set on that plot spawned
            # PlantSeeds on all 9 tiles and every planted seed's
            # grow_counter advanced, glacier tiles included.
            have_flags = set(fact.get("biome_flags") or [])
            if want_biomes and not (want_biomes & have_flags):
                continue
        if have_seeds >= 1:
            seeded_passes_biome = True
        if have_seeds < 1:
            continue
        if not _workshop_gate(role, workshops):
            continue
        need = days_to_grow(fact.get("growdur"))
        if need is None:
            continue
        if days_left is not None and need > days_left:
            continue
        tier = _ROLE_ORDER.index(role["role"])
        ranked.append((tier,
                       -have_seeds, raw,
                       f"{role['role']}, {role['product']}"))
    ranked.sort(key=lambda r: (r[0], r[1], r[2]))
    biome_biomes: tuple[str, ...] = ()
    if (want_biomes is not None and seeded_in_season
            and not seeded_passes_biome):
        biome_biomes = tuple(sorted(want_biomes))
    return ([(raw, why) for _, _, raw, why in ranked],
            biome_biomes)


def compute_season_plan(plots: Any, crops: Any, seeds: Any,
                        season: Any, days_left: Optional[int],
                        workshops: Any,
                        plot_biomes: Optional[Any] = None
                        ) -> dict[Any, dict[str, Any]]:
    """Crop per plot for this season (FARMING_PLAN.md section 4.1).

    ``plots`` is a list of ``{"id": ..., "light": "dark" | "all"}``
    (a "mixed" plot is never planned — it cannot be fully planted —
    and a plot with unknown light is skipped with the reason
    named). ``crops`` is per-raw probe_crop facts (seasons,
    growdur, depth_min, biome_flags); ``seeds`` is per-raw seed
    counts; ``season`` is 0-3; ``days_left`` is days left in the
    season (None: the ripeness check is skipped here and left to
    set_farm_crop); ``workshops`` is the set of workshop subtypes
    present; ``plot_biomes`` maps plot id to the plot's biome
    names (above-ground crops must grow in at least one).

    Returns ``{plot_id: {"plant": raw | None, "why": str}}``. A
    plot with no plantable crop is fallow, with the why naming
    the reason — a silent zero is never acceptable (section 13).
    Every fallow entry also carries ``"biome_biomes"``: the
    plot's ``BIOME_*`` names (sorted tuple) when the biome gate
    is the reason nothing is plantable, else an empty tuple —
    the same tuple the why's biome sentence is built from, so
    the caller reporting the failure can name the biome without
    parsing the why.

    Assignment is greedy in plot order: the first dark plot takes
    the staple, later plots take the next-ranked crop, and a crop
    is not doubled across plots while another ranked crop is
    available — the staple repeats only when nothing else fits,
    because more drink is never wrong. A plot's tiles are deducted
    from the crop's seed stock when assigned (a plot with no
    "tiles" counts as the standard 3x3, 9 tiles), so the plan
    never promises seeds the fort does not have.
    """
    out: dict[Any, dict[str, Any]] = {}
    if (isinstance(season, bool) or not isinstance(season, int)
            or season not in (0, 1, 2, 3)):
        return out
    if not isinstance(plots, list):
        return out
    used: set[str] = set()
    # Seed stock left after earlier plots took theirs, seeded
    # from the fresh counts before the first plot is planned.
    remaining = {raw: _seed_units(seeds, raw) for raw in CROP_ROLES}
    if isinstance(crops, dict):
        for raw in crops:
            if isinstance(raw, str) and raw not in remaining:
                remaining[raw] = _seed_units(seeds, raw)
    for plot in plots:
        if not isinstance(plot, dict):
            continue
        pid = plot.get("id")
        if pid is None:
            continue
        light = plot.get("light")
        if light == "mixed":
            out[pid] = {
                "plant": None,
                "why": ("mixed Light and Dark tiles — the plot will "
                        "never be fully planted; rebuild it wholly "
                        "one way or the other"),
                "biome_biomes": ()}
            continue
        if light == "dark":
            underground = True
        elif light == "all":
            underground = False
        else:
            out[pid] = {
                "plant": None,
                "why": f"plot light is {light!r} — cannot tell "
                       f"whether it is above or below ground",
                "biome_biomes": ()}
            continue
        tiles = plot.get("tiles")
        if (isinstance(tiles, bool) or not isinstance(tiles, int)
                or tiles < 1):
            tiles = 9
        ranked, biome_biomes = _ranked_candidates(
            underground, crops, seeds, season, days_left, workshops,
            biomes=(plot_biomes or {}).get(pid)
            if isinstance(plot_biomes, dict) else None,
            remaining=remaining)
        pick: Optional[tuple[str, str]] = None
        for raw, why in ranked:
            if raw not in used:
                pick = (raw, why)
                break
        if pick is None and ranked:
            # Nothing unplanted left: repeat the staple rather
            # than leave the plot fallow — drink first.
            staple = next((r for r in ranked
                           if (CROP_ROLES.get(r[0]) or {})
                           .get("role")
                           == ROLE_STAPLE), None)
            if staple is not None:
                pick = (staple[0],
                        staple[1] + " (extra plot, drink)")
        if pick is None:
            why = ("no crop can be planted here this season: "
                   "no seeds on hand for a crop that grows in "
                   "this season and light, or no workshop to "
                   "process it, or too few days left to ripen")
            if biome_biomes:
                # The biome gate said so (not a guess): a seeded
                # crop exists, but none of the seeds on hand
                # grows in this plot's biome.
                why += (f". This plot's biome "
                        f"({', '.join(biome_biomes)}) grows none of "
                        f"the seeds on hand")
            out[pid] = {"plant": None, "why": why,
                        "biome_biomes": biome_biomes}
            continue
        used.add(pick[0])
        remaining[pick[0]] -= min(remaining[pick[0]], tiles)
        out[pid] = {"plant": pick[0], "why": pick[1]}
    return out
