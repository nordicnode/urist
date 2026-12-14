"""The day's events, read from the daemon's bus event log.

The diary audit of 2026-11-27 found the feed hands the model a
ledger because the feed has never seen the day's events: the
Journal's daemon_events table holds only daemon lifecycle kinds
(snapshot, daemon_started, pause_guard...), so build_daily_summary's
"events" list is empty for every diary date — while the real event
stream sits in the daemon state dir's events.jsonl (the EventBus
persistence), which the diary never read. The 04-01 caravan
("A caravan from Umshadònul has arrived... The merchants need a
trade depot") was in that file and in no diary entry.

This module is the one reader for that file. It takes a (year, day)
and returns the day's events in plain structured form, classified
and noise-filtered:

- reports: fort announcements (caravan, liaison, migrants, a dwarf
  becoming a Herbalist, a workshop the dwarves could not complete).
  Combat chatter between wildlife ("The stray dog misses the hoary
  marmot!") and uninterpretable fragments ("ashen item.") are
  dropped — only the count of dropped lines is kept, never the
  text. Weather ("It has started raining.") is kept apart, as
  weather, so a weather claim can be grounded or left out, never
  invented.
- completions: citizen job completions, grouped by (worker, job).
  Routine jobs (Drink2, Eat, Sleep) are counted with their distinct
  workers — "five of them drank" is groundable from completions,
  not from sampled need lines. Non-routine jobs name the dwarf
  where the record does. The bus log is NOT the whole story for
  completions: its job_completed rows include the poller's
  day-start baseline (every job in progress at the day's first
  tick, worker None — 18 of the 23 bus rows on 04-01 are those,
  not completions) and it misses the still's ConstructBuilding and
  every CustomReaction in year 125. The raw watch log
  (dfh-events.jsonl, passed as watch_log_path) is the fuller
  completion source: it carries job_id, worker, and position, and
  its records are window-deduped (the watcher re-reports the same
  completion ~15-25 times). The merge prefers the raw record
  (it has the position, which the phrase resolver needs) and
  drops bus rows that duplicate it by (job_id, job_type).
- cancellations: a named dwarf cancelling a named job. The reason
  is DROPPED: the report text is truncated ("Needs " cut off), so
  the feed states the cancellation and never the reason.
- arrivals: citizen_new events (dwarves joining, with name and
  profession — this is also where the migrants' names live: the
  Store's lite samples recorded them unnamed, the events name
  them). Wildlife arrivals are counted only.
- departures: citizen_gone events, with reload artifacts filtered
  (a "gone" whose unit has a later citizen_new is the poller
  re-baselining after a reload, not a departure).
- deaths: citizen deaths only (unit_death resolved through the
  name map); wildlife deaths counted only. A pet death (a
  unit_death carrying owner_name from the pet_owner relation,
  resolved by the poller against the previous snapshot) lands
  in pet_deaths as {name, race, owner, owner_id, unit_id} —
  the diary names whose pet died, never a wildlife count. VG-40: when the caller
  passes the Store, a unit_death for a unit with a Store sample
  AFTER the death tick is refuted — the same corroboration gate
  as death_backfill (a rewound-timeline / crash-day false death,
  e.g. Logem 5073 @230287 on 129-07-24, seq 13101) — and lands in
  deaths_refuted instead of deaths, never reaching the writer.
  Without a Store the reader stays ungated (old behaviour).
  VG-41: the rewind-clear wipes the Store samples the VG-40
  gate relied on, so the caller may also pass ``journal_refuted``
  — the journal's durable ``death_refuted`` records, as
  ``(unit_id, death_tick) -> sample_tick`` — and a unit_death
  matching one is refuted even when the Store holds no later
  sample. The journal is append-only and is never rewound, so
  a refutation established when the evidence existed survives
  the clear. Either source refutes; a refutation is scoped to
  its exact (unit_id, death_tick), so a later genuine death
  for the same unit at a different tick still lands.
- distress: dwarf_distress events (named dwarf + kind).
- story_beats: R2-31 typed beats (strange mood, caravan,
  invasion, crime, punishment, mandate, flood) as overseer
  sentences — see STORY_BEAT_TYPES.

A missing or unreadable file yields an empty result
(has_events False), never an error: the June/July diary dates have
no event record in either log (the watcher file stops ~06-14 in
game time and the poller recorded nothing on those days), and the
feed must say so rather than fail. Pure functions over the JSONL
files; no game reads, no model calls.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

from .clock import TICKS_PER_DAY, TICKS_PER_YEAR, absolute_tick, year_tick_of
from .death_backfill import RefutedDeath, refuting_sample_tick

# Jobs a dwarf does every day without it being news. Counted with
# their distinct workers; never narrated one by one.
ROUTINE_JOBS = frozenset({"Drink2", "Eat", "Sleep"})

#: R2-31 (R10 design pass): the observations channel's story
#: beats. A beat is a game-originated, edge-triggered event with
#: a named actor or a fort-level consequence — the things an
#: overseer would write down that are neither a decision nor a
#: distress diagnostic. Before this, read_day_events had no
#: branch for these typed bus events, so a strange mood, a
#: caravan at the depot, an invasion, a crime, a punishment, a
#: mandate, or a flood never reached the diary feed at all
#: (only their announcement-text shadows did, when the game
#: happened to announce them). Deliberately excluded: harness
#: operations (daemon/dialog/quicksave kinds), job completions
#: (volume; completions above), stock_low and dwarf_distress
#: (already rendered), arrivals/deaths (already rendered),
#: season_change (the ledger date says it), and threat/
#: hostile_spawn (rendered as threats above).
STORY_BEAT_TYPES = frozenset({
    "strange_mood", "caravan", "caravan_departed", "invasion",
    "crime", "punishment", "mandate", "mandate_expiring",
    "flood",
})


def _beat_text(value: Any) -> str:
    """One clean string field of a beat payload, else "". A
    malformed payload degrades to the kind's generic sentence,
    never a raise and never an invented specific."""
    if not isinstance(value, str):
        return ""
    text = " ".join(value.split()).strip()
    return text[:160]


def story_beat_sentence(etype: Any, data: Any) -> str | None:
    """One overseer sentence for a story-beat bus event, or
    None when ``etype`` is not a beat. Only fields the emitters
    actually carry are read (events.py: strange_mood
    dwarf_name/mood_type; caravan caravan.civ_name/race +
    summary; invasion args; crime text; flood summary;
    mandate mandate{...}); anything missing falls back to the
    generic sentence for the kind."""
    if etype not in STORY_BEAT_TYPES:
        return None
    d = data if isinstance(data, dict) else {}
    if etype == "strange_mood":
        name = _beat_text(d.get("dwarf_name"))
        mood = _beat_text(d.get("mood_type"))
        if name and mood:
            return f"{name} was taken by a strange mood ({mood})."
        if name:
            return f"{name} was taken by a strange mood."
        return "A dwarf was taken by a strange mood."
    if etype in ("caravan", "caravan_departed"):
        car = d.get("caravan") if isinstance(
            d.get("caravan"), dict) else {}
        who = (_beat_text(car.get("civ_name"))
               or _beat_text(car.get("race")))
        if etype == "caravan":
            return (f"A caravan from {who} reached the depot."
                    if who else
                    "A caravan reached the depot.")
        return (f"The caravan from {who} left."
                if who else "The caravan left.")
    if etype == "invasion":
        return "An invasion came upon the fort."
    if etype == "crime":
        text = _beat_text(d.get("text"))
        return (f"A crime was witnessed: {text}"
                if text else
                "A crime was recorded in the fort.")
    if etype == "punishment":
        return "A punishment was carried out under the justice system."
    if etype in ("mandate", "mandate_expiring"):
        m = d.get("mandate") if isinstance(
            d.get("mandate"), dict) else {}
        item = (_beat_text(m.get("item_name"))
                or _beat_text(m.get("item")))
        if etype == "mandate_expiring":
            return ("A noble mandate was running out of time"
                    + (f" ({item})." if item else "."))
        return ("A noble mandate was issued"
                + (f" for {item}." if item else "."))
    # flood
    summary = _beat_text(d.get("summary"))
    return (f"Water where it should not be: {summary}"
            if summary else
            "Water flooded part of the fort.")

# The watcher re-reports one completion many times, and — the
# defect the first dedup rule missed — one real completion can
# span MULTIPLE job ids. A Drink2 is cancelled and re-queued
# when the dwarf is interrupted, and the watcher logs a
# JOB_COMPLETED when a job disappears, whether it completed or
# was cancelled: Olon's 04-01 drink is jobs 85 AND 86 (first
# ticks 101599 and 101863), Lòr's 04-02 drink is jobs 87, 88,
# 89 AND 186. A dedup keyed on job_id counts those as separate
# drinks — the 250-tick rule gave 5 Drink2s on 04-01 and 10 on
# 04-02, while the run logs' drink stock fell by only 3-4 and
# 2-3 over those days. So the key is (worker, job, position)
# with NO job id, and the clustering is single-linkage (chain
# while consecutive ticks are within the window), not a fixed
# window from the first tick.
#
# Two windows, by job kind. Need-jobs (Drink2, Eat, Sleep — the
# ROUTINE_JOBS) get 5000 ticks: a dwarf's need-job records for
# one drink chain across 1322 ticks on 04-02 (Lòr, 102496 to
# 103818), with consecutive gaps up to 303 ticks inside that one
# chain (job 87 Drink2, 102560 to 102863 — the same drink, not
# two completions), and the stock says one dwarf drinks at most
# once a day in this data, so 5000 (about four days) does not
# merge two genuine drinks here — but it is a blunt rule, and it
# WILL undercount a dwarf who genuinely drinks twice in four days
# in some other fort. That is the known trade-off, chosen
# because the stock is the ground truth and it says the
# per-job-id count is wrong by 5x. Queued jobs (CustomReaction,
# ConstructBuilding, GatherPlants, and the rest) get 300 ticks:
# re-report gaps for one queued completion run to 231 ticks, so
# the window must exceed 231 to collapse them, while distinct
# queued completions sharing a key are as close as 670 ticks
# apart (job 90 CustomReaction, 105536 to 106206 — two different
# jobs reusing id 90), so the window must stay below 670 to keep
# them separate. 300 sits between the two. 300 keeps the 04-05
# CustomReaction count at 2 per dwarf (the correct count) and
# still collapses every observed re-report. Job ids are reused
# across types — job 85 is a Drink2, a GatherPlants, and a
# CarveDownwardStaircase on 04-01 — so the type and the position
# are part of the key, never the id alone; and across dwarves —
# Olon's Drink2 job 85 on 04-01 and Zulban's Drink2 job 85 on
# 04-02, both at the drink stockpile [97,95,175] — so the worker
# is part of the key too.
_NEED_JOB_WINDOW_TICKS = 5000
_QUEUED_JOB_WINDOW_TICKS = 300


def _completion_window(job: str) -> int:
    """The single-linkage window for one job type: need-jobs
    (Drink2, Eat, Sleep) chain across cancellations and
    re-queues, so they get the long window; queued jobs get the
    short one."""
    return (_NEED_JOB_WINDOW_TICKS if job in ROUTINE_JOBS
            else _QUEUED_JOB_WINDOW_TICKS)


def _bus_row_duplicates_raw(bus_row: dict[str, Any],
                            raw_clusters: list[dict[str, Any]]
                            ) -> bool:
    """True when a bus job_completed row is the same completion
    as a raw watch-log cluster: same worker, same job, and the
    bus tick inside the cluster's span plus a 300-tick poll lag
    on either side. The job id is never compared — one drink
    spans several job ids. A row with no worker cannot be
    deduped (False): without a worker there is no key to match
    on, and matching on job + tick alone would collapse a real
    completion by another dwarf. Verified safe on year-125 data:
    every None-worker bus row is a baseline-burst row (tick
    100800, dropped by that filter before this check runs), and
    no None-worker row outside the burst matches a raw cluster.
    The one apparent match (Drink2 job 105, bus tick 100800 vs
    Rakust's raw cluster 101020-101036) IS a burst row."""
    uid = bus_row.get("worker_id")
    if not isinstance(uid, int):
        return False
    job = bus_row.get("job") or ""
    tick = bus_row.get("tick")
    if not isinstance(tick, int):
        return False
    for rc in raw_clusters:
        if rc.get("worker_id") != uid or rc.get("job") != job:
            continue
        first = rc.get("tick")
        last = rc.get("last_tick", first)
        if (isinstance(first, int) and isinstance(last, int)
                and first - 300 <= tick <= last + 300):
            return True
    return False

# The game's own announcement kinds (df.announcement_type names,
# resolved live in reports.lua / watch.lua to each entry's
# ``announcement_type`` field) mapped to the feed's kinds. The game
# knows the kind; the harness reads it instead of re-deriving it
# from prose. A name with no mapping here is NOT a miss — it falls
# through to the substring match below, so the old behaviour is
# the floor: a type can only ADD a keep, never remove one the
# substrings caught.
#
# Two honest gaps, both live-grounded (enum 0-338 dumped on the
# scratch fort 2026-12-03):
# - NO siege value exists in the game's enum, so a siege arrival
#   is announced in prose only and "siege" stays substring-detected.
# - CANCEL_JOB is deliberately unmapped: a cancellation belongs in
#   the feed's cancellations bucket (the bus job_cancelled event),
#   not in reports — the old code dropped watch-log cancels from
#   reports, and this keeps that.
_ANNOUNCEMENT_KIND_BY_TYPE = {
    # Moods: the dwarf, the claim, the artifact.
    "STRANGE_MOOD": "mood",
    "MOOD_BUILDING_CLAIMED": "mood",
    "ARTIFACT_BEGUN": "mood",
    "MADE_ARTIFACT": "mood",
    "NAMED_ARTIFACT": "mood",
    # Insanity: live-grounded (1003-announcement corpus, fort
    # region2-00125-04-12-00129-07-03; see
    # proof/mood-detection-announcement-type/PROOF.md):
    # melancholy + "stark raving mad" -> CITIZEN_LOST_TO_STRESS
    # (180, 7/7 hits), berserk -> BERSERK_CITIZEN (94, 2/2 hits).
    # Deliberately unmapped: STRESSED_CITIZEN (179),
    # CITIZEN_TANTRUM (181), POSSESSED_TANTRUM (283), CANCEL_JOB
    # (103). Catatonic has zero corpus occurrences — no type
    # observed, do not guess one.
    "CITIZEN_LOST_TO_STRESS": "mood",
    "BERSERK_CITIZEN": "mood",
    # Ambushes: every AMBUSH_* value the game fires.
    "AMBUSH_DEFENDER": "ambush",
    "AMBUSH_RESIDENT": "ambush",
    "AMBUSH_THIEF": "ambush",
    "AMBUSH_THIEF_SUPPORT_SKULKING": "ambush",
    "AMBUSH_THIEF_SUPPORT_NATURE": "ambush",
    "AMBUSH_THIEF_SUPPORT": "ambush",
    "AMBUSH_MISCHIEVOUS": "ambush",
    "AMBUSH_SNATCHER": "ambush",
    "AMBUSH_SNATCHER_SUPPORT": "ambush",
    "AMBUSH_AMBUSHER_NATURE": "ambush",
    "AMBUSH_AMBUSHER": "ambush",
    "AMBUSH_INJURED": "ambush",
    "AMBUSH_OTHER": "ambush",
    "AMBUSH_INCAPACITATED": "ambush",
    "AMBUSH_HERO": "ambush",
    # Deaths.
    "CITIZEN_DEATH": "death",
    "PET_DEATH": "death",
    # Births.
    "BIRTH_CITIZEN": "birth",
    "BIRTH_ANIMAL": "birth",
    "BIRTH_WILD_ANIMAL": "birth",
    # Mandates and demands.
    "NEW_MANDATE": "mandate",
    "NEW_DEMAND": "mandate",
    "DEMAND_FORGOTTEN": "mandate",
    "MANDATE_ENDS": "mandate",
    "NEW_WORK_MANDATE": "mandate",
    # Caravans, liaisons, merchants.
    "CARAVAN_ARRIVAL": "caravan",
    "TRADE_DIPLOMAT_ARRIVAL": "caravan",
    "LIAISON_ARRIVAL": "caravan",
    "DIPLOMAT_ARRIVAL": "caravan",
    "MERCHANTS_UNLOADING": "caravan",
    "MERCHANTS_NEED_DEPOT": "caravan",
    "MERCHANT_WAGONS_BYPASSED": "caravan",
    "MERCHANTS_LEAVING_SOON": "caravan",
    "MERCHANTS_EMBARKED": "caravan",
    # Migrants and guests.
    "MIGRANT_ARRIVAL": "migrant",
    "MIGRANT_ARRIVAL_NAMED": "migrant",
    "D_MIGRANTS_ARRIVAL": "migrant",
    "D_MIGRANT_ARRIVAL": "migrant",
    "D_MIGRANT_ARRIVAL_DISCOURAGED": "migrant",
    "D_NO_MIGRANT_ARRIVAL": "migrant",
    "GUEST_ARRIVAL": "migrant",
    "NOBLE_ARRIVAL": "migrant",
    # Weather and seasons.
    "WEATHER_BECOMES_CLEAR": "weather",
    "WEATHER_BECOMES_SNOW": "weather",
    "WEATHER_BECOMES_RAIN": "weather",
    "STRANGE_RAIN_SNOW": "weather",
    "STRANGE_CLOUD": "weather",
    "SEASON_WET": "weather",
    "SEASON_DRY": "weather",
    "SEASON_SPRING": "weather",
    "SEASON_SUMMER": "weather",
    "SEASON_AUTUMN": "weather",
    "SEASON_WINTER": "weather",
    # Fort news whose standard text the substring list already
    # keeps (so the type only makes the keep robust to rewording,
    # it adds no new category of news): a megabeast, an election,
    # a masterpiece, a conquest, a dwarf taking up a profession.
    "MEGABEAST_ARRIVAL": "report",
    "ELECTION_RESULTS": "report",
    "FORT_POSITION_SUCCESSION": "report",
    "MASTERPIECE_ARCHITECTURE": "report",
    "MASTERPIECE_CONSTRUCTION": "report",
    "MASTERPIECE_CRAFTED": "report",
    "MASTERPIECE_ENGRAVING": "report",
    "MASTERFUL_IMPROVEMENT": "report",
    "DYED_MASTERPIECE": "report",
    "COOKED_MASTERPIECE": "report",
    "GAIN_SITE_CONTROL": "report",
    "PROFESSION_CHANGES": "report",
    "CITIZEN_BECOMES_SOLDIER": "report",
    "CITIZEN_BECOMES_NONSOLDIER": "report",
    "UNABLE_TO_COMPLETE_BUILDING": "report",
}

# Report-text substrings that mark a fort announcement, in the
# kind they mark (first match wins). Built from the actual year-125
# report texts in the daemon's events.jsonl (26 distinct texts,
# 2026-11-27): caravan/liaison/migrants, a dwarf becoming
# something, a build the dwarves could not complete, births,
# deaths, moods, sieges. A text matching none of these is dropped
# — combat chatter between wildlife and truncated fragments
# ("ashen item.") never reach the feed. Weather is kept apart
# under its own bucket. This is the FALLBACK: it runs only when
# the announcement carries no recognised type (old collects,
# malformed rows), so an old row classifies exactly as before.
# Order matters: "caravan" before "has arrived" (a caravan's
# arrival text contains both), "siege"/"ambush" before the
# generic "report" bucket.
_KIND_SUBSTRINGS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("strange mood", "has claimed", "artifact", "has created"),
     "mood"),
    (("siege",), "siege"),
    (("ambush",), "ambush"),
    (("has given birth",), "birth"),
    (("has been struck down", "has died", "has gone missing",
      "has been found dead"), "death"),
    (("mandate", "demand"), "mandate"),
    (("caravan", "liaison", "merchant", "trader", "depot"),
     "caravan"),
    (("migrant", "has arrived", "have arrived"), "migrant"),
    (("is on fire", "has drowned", "elected", "were abducted",
      "has become a", "were unable to complete",
      "has been spotted", "thief", "has been wounded",
      "nothing to catch",
      # LP-17: a world-event announcement popup ("The hamlet of
      # Metfevries ... has been conquered ...") is captured into the
      # bus as a report event by announcement_popup.resolve_popup.
      # Without this the feed drops it as unrecognised noise and the
      # diary never sees the conquest — the exact loss LP-17 exists
      # to prevent.
      "conquered"), "report"),
)
_WEATHER_SUBSTRINGS = (
    "has started raining", "weather has cleared", "has started snowing",
    "weather has turned",
)


def _coerce_announcement_type(value: Any) -> str | None:
    """A report's ``announcement_type`` name, or None. The Lua side
    resolves df.announcement_type to a name string; anything else
    — a number (the raw ``type`` field), a non-string, an empty or
    whitespace-only string — is not a type and falls back to
    substring matching, never a raise. An unknown-but-well-formed
    name also falls back (the map lookup misses): a future
    DFHack enum addition must not change what the feed keeps."""
    if not isinstance(value, str):
        return None
    name = value.strip()
    return name or None


def report_kind(text: Any, announcement_type: Any = None
                ) -> str | None:
    """The feed kind of one announcement, type-first.

    Returns "mood" | "siege" | "ambush" | "death" | "birth" |
    "mandate" | "caravan" | "migrant" | "weather" | "report", or
    None when the feed drops it (combat chatter and fragments).
    A recognised type decides the kind even when the text says
    otherwise — an ambush report mentioning an artifact is an
    ambush, not a mood — and a reworded mood ("possessed by an
    idea", no "strange mood" in the text) is still a mood. A
    missing, malformed or unrecognised type falls back to the
    substring match, so old collects and malformed rows classify
    exactly as before. A non-string text has no kind.
    """
    if not isinstance(text, str):
        return None
    name = _coerce_announcement_type(announcement_type)
    if name is not None:
        kind = _ANNOUNCEMENT_KIND_BY_TYPE.get(name)
        if kind is not None:
            return kind
    lowered = text.lower()
    if any(s in lowered for s in _WEATHER_SUBSTRINGS):
        return "weather"
    for substrings, kind in _KIND_SUBSTRINGS:
        if any(s in lowered for s in substrings):
            return kind
    return None


def _is_report(text: str, announcement_type: Any = None) -> bool:
    return report_kind(text, announcement_type) not in (None, "weather")


def _is_weather(text: str, announcement_type: Any = None) -> bool:
    return report_kind(text, announcement_type) == "weather"


def _normalize_journal_refuted(
        journal_refuted: Any) -> dict[tuple[int, int], int]:
    """The caller's ``journal_refuted`` mapping, validated:
    ``(unit_id, death_tick) -> sample_tick`` with strict ints
    only. Anything else — None, a non-dict, a bad key or a bad
    value (bools included) — is dropped entry by entry, never
    a crash: the mapping is caller-supplied data, and a bad
    entry must fail OPEN (the death lands) rather than refute
    on a misread or kill the feed."""
    if not isinstance(journal_refuted, dict):
        return {}
    out: dict[tuple[int, int], int] = {}
    for key, value in journal_refuted.items():
        if (not isinstance(key, tuple) or len(key) != 2
                or type(key[0]) is not int or type(key[1]) is not int
                or type(value) is not int):
            continue
        out.setdefault(key, value)
    return out


def _refuted_death(store: Any, year: int, tick: int,
                   uid: int,
                   journal_refuted: dict[tuple[int, int], int]
                   | None = None) -> RefutedDeath | None:
    """The RefutedDeath for a bus ``unit_death`` at year-local
    ``tick``, or None when the death is NOT refuted (or cannot be
    checked). Two sources, either refutes. The Store source is
    the same shared helper as the Store gate
    (death_backfill.refuting_sample_tick): refuted iff the unit
    has a Store sample strictly AFTER the death tick (absolute —
    the bus tick is converted with the calendar year). The
    journal source is VG-41: ``journal_refuted`` holds the
    journal's durable ``death_refuted`` records, and a
    (unit_id, death_tick) pair present there refutes with the
    sample tick the journal recorded — the refutation was
    established when the evidence existed, and the journal is
    never rewound, so it survives the rewind-clear that wipes
    the Store's refuting sample. Fail-open on an unusable
    year/tick: absolute_tick raising means the death stands —
    a bad clock value must never eat a genuine death. A Store
    without unit_history also fails open (the helper returns
    None), same as the Store gate. A refutation is scoped to
    its exact (unit_id, death_tick): a later genuine death for
    the same unit at a different tick is not in the map and
    still lands."""
    try:
        abs_tick = absolute_tick(year, tick)
    except (TypeError, ValueError):
        return None
    sample_tick = refuting_sample_tick(store, uid, abs_tick)
    if sample_tick is not None:
        return RefutedDeath(uid, abs_tick, sample_tick)
    if journal_refuted:
        journal_sample = journal_refuted.get((uid, abs_tick))
        if type(journal_sample) is int:
            return RefutedDeath(uid, abs_tick, journal_sample)
    return None


def _tick_range(path: str | Path, year: int, day_start_tick: int
                ) -> tuple[int | None, int | None, int]:
    """(first, last, in-day) ticks of a JSONL log's records for
    ``year`` — the source-coverage facts (P0-2, gap review 3):
    which event sources were live for a day, and when each ended.
    A missing or unreadable file yields (None, None, 0), never an
    error. Malformed lines are skipped."""
    first_tick: int | None = None
    last_tick: int | None = None
    in_day = 0
    day_end = day_start_tick + 1200 - 1
    try:
        lines = Path(path).read_text(errors="replace").splitlines()
    except OSError:
        return None, None, 0
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            e = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(e, dict) or e.get("year") != year:
            continue
        tick = e.get("tick")
        if not isinstance(tick, int):
            continue
        if first_tick is None or tick < first_tick:
            first_tick = tick
        if last_tick is None or tick > last_tick:
            last_tick = tick
        if day_start_tick <= tick <= day_end:
            in_day += 1
    return first_tick, last_tick, in_day


def _read_watch_log(path: str | Path, year: int
                    ) -> tuple[list[dict[str, Any]],
                               list[dict[str, Any]]]:
    """The raw DFHack watch log (dfh-events.jsonl): its
    JOB_COMPLETED and REPORT records for ``year``.

    Returns (completions, reports). Completions are clustered by
    (worker, job_type, position) with single-linkage inside
    _completion_window(job) — 5000 ticks for need-jobs, 300 for
    queued jobs — keeping the earliest tick of each cluster, and
    carry job_id (of the cluster's first record, for display),
    job_type, worker_id, position, tick, and last_tick (the
    cluster's last tick, for the bus dedup). The job id is NOT
    part of the key: one drink spans several job ids. Reports are
    deduped by (index, text) keeping the earliest tick: the index
    recycles (index 5 is the caravan at 101250 and "nothing to
    catch" at 107158), so the text is part of the key, and the
    tick is an observation tick, so the earliest observation owns
    the day. A missing/unreadable file yields ([], []), never an
    error. Malformed lines are skipped."""
    completions: list[dict[str, Any]] = []
    reports: list[dict[str, Any]] = []
    try:
        lines = Path(path).read_text(errors="replace").splitlines()
    except OSError:
        return completions, reports
    # Collect first, then sort by tick: the file is append-ordered
    # by poll, not strictly tick-ordered, so a windowed dedup over
    # file order would drop a real completion that happens to be
    # written after a later-ticked re-report of the same job id
    # (job 85 Drink2 on 04-01 was lost exactly that way).
    raw_rows: list[dict[str, Any]] = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            e = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(e, dict) or e.get("year") != year:
            continue
        kind = e.get("kind") or ""
        tick = e.get("tick")
        if not isinstance(tick, int):
            continue
        if kind == "JOB_COMPLETED":
            job = e.get("job_type") or ""
            if not job:
                continue
            pos = e.get("pos")
            pos_t = tuple(pos) if isinstance(pos, list) else None
            uid = e.get("worker_id")
            raw_rows.append({
                "job_id": e.get("job_id"), "job": job,
                "worker_id": uid if isinstance(uid, int) else None,
                "pos": list(pos_t) if pos_t is not None else None,
                "tick": tick,
            })
        elif kind == "REPORT":
            raw_text = e.get("text")
            text = raw_text.strip() if isinstance(raw_text, str) \
                else ""
            if not text:
                continue
            # The type rides along when the watcher emitted it
            # (watch.lua, same resolution as reports.lua); a
            # missing or malformed one is dropped here, and the
            # classifier falls back to the text.
            atype = e.get("announcement_type")
            atype = atype if isinstance(atype, str) and atype.strip() \
                else None
            reports.append({"index": e.get("index"), "text": text,
                            "tick": tick,
                            "announcement_type": atype})
    raw_rows.sort(key=lambda r: (r["tick"], str(r["job_id"]),
                                 r["job"]))
    # Cluster by (worker, job, position), single-linkage: sort
    # each group's ticks, chain while consecutive ticks are
    # within the window. The job id is not in the key — one drink
    # spans several job ids (Olon 85 + 86 on 04-01, Lòr 87 + 88
    # + 89 + 186 on 04-02), and a fixed window from the first
    # tick would split a long chain (Lòr's 04-02 drink spans
    # 1322 ticks). Each cluster is one completion, dated by its
    # first tick; last_tick is kept for the bus dedup.
    grouped: dict[tuple, list[dict[str, Any]]] = {}
    for r in raw_rows:
        key = (r["worker_id"], r["job"],
               tuple(r["pos"]) if r["pos"] is not None else None)
        grouped.setdefault(key, []).append(r)
    for (uid, job, pos_t), rows in grouped.items():
        rows.sort(key=lambda r: r["tick"])
        window = _completion_window(job)
        cluster: list[dict[str, Any]] = []
        for r in rows:
            if cluster and r["tick"] - cluster[-1]["tick"] > window:
                completions.append({
                    "job_id": cluster[0]["job_id"], "job": job,
                    "worker_id": uid,
                    "pos": (list(pos_t) if pos_t is not None
                            else None),
                    "tick": cluster[0]["tick"],
                    "last_tick": cluster[-1]["tick"],
                })
                cluster = []
            cluster.append(r)
        if cluster:
            completions.append({
                "job_id": cluster[0]["job_id"], "job": job,
                "worker_id": uid,
                "pos": (list(pos_t) if pos_t is not None else None),
                "tick": cluster[0]["tick"],
                "last_tick": cluster[-1]["tick"],
            })
    completions.sort(key=lambda c: (c["tick"], c["job"]))
    # Reports: keep only the earliest tick per (index, text).
    earliest: dict[tuple, dict[str, Any]] = {}
    for r in reports:
        key = (r["index"], r["text"])
        if key not in earliest or r["tick"] < earliest[key]["tick"]:
            earliest[key] = r
    return completions, list(earliest.values())


# A run-log build_workshop action's reason: "still workshop #8
# built at [95, 108, 175] (construction_stage 3)". The journal's
# decisions carry the same text, but the journal mixes forts (the
# 07-01 rows build a still #14 at z=42 — the scratch fort, same
# year, same ticks), and the main fort's 04-01 still build is not
# in the journal at all. The run logs are the source.
_BUILD_RE = re.compile(
    r"(\w+) workshop #(\d+) built at \[(\d+), (\d+), (\d+)\]")


def read_workshop_map(run_logs_dir):
    """pos -> {id, kind} for every workshop built in the run logs.

    The map is how a completion's position becomes a name: a
    CustomReaction at [95, 108, 175] is work at the still, not
    "working a reaction". A missing or unreadable dir is an
    empty map, never an error — the phrases fall back to the
    vague-but-true forms. Malformed lines are skipped."""
    out = {}
    if run_logs_dir is None:
        return out
    try:
        paths = sorted(Path(run_logs_dir).glob("m1-*.jsonl"))
    except (OSError, ValueError):
        return out
    for path in paths:
        try:
            lines = path.read_text(
                encoding="utf-8", errors="replace").splitlines()
        except (OSError, ValueError):
            continue
        for line in lines:
            try:
                rec = json.loads(line)
            except (ValueError, TypeError):
                continue
            if not isinstance(rec, dict):
                continue
            if rec.get("kind") != "action":
                continue
            act = rec.get("action")
            if not isinstance(act, dict):
                continue
            if act.get("name") != "build_workshop":
                continue
            if not act.get("ok"):
                continue
            reason = act.get("reason") or ""
            if not isinstance(reason, str):
                continue
            m = _BUILD_RE.search(reason)
            if not m:
                continue
            kind = m.group(1)
            pos = (int(m.group(3)), int(m.group(4)), int(m.group(5)))
            out[pos] = {"id": int(m.group(2)), "kind": kind}
    return out


def workshop_map_from_store(store, tick_start, tick_end):
    """pos -> {id, kind} for every workshop alive in the tick
    range, from the Store's building history (R3-P1-1).

    The diary's workshop map used to read the M1 run logs only,
    so a workshop the live loop built never appeared in it and
    its completions fell back to \"a workshop job\". The live
    snapshot can name today's workshops, but a past day's feed
    needs the workshops that existed then — that is what the
    history is for: first_seen <= range end, last_seen >= range
    start, so a demolished workshop still names its own day's
    completions and a workshop built after the day is excluded.
    kind is the subtype (\"Carpenters\"/\"Still\"/...) — the diary's
    _workshop_display handles the subtype forms. Only type
    \"Workshop\" rows map, matching the run-log map's coverage
    (furnaces, furniture and traps were never in it). A missing
    store, a store without the history, or a malformed row is an
    empty map (or that row skipped), never an error — the
    phrases fall back to the vague-but-true forms."""
    out = {}
    if store is None:
        return out
    try:
        rows = store.buildings_in_range(tick_start, tick_end)
    except (AttributeError, TypeError, ValueError):
        return out
    if not isinstance(rows, list):
        return out
    for r in rows:
        try:
            if not isinstance(r, dict):
                continue
            if r.get("type") != "Workshop":
                continue
            bid = r.get("id")
            if isinstance(bid, bool) or not isinstance(bid, int):
                continue
            center = r.get("center")
            if (not isinstance(center, (list, tuple))
                    or len(center) != 3
                    or not all(isinstance(v, int)
                               and not isinstance(v, bool)
                               for v in center)):
                continue
            kind = r.get("subtype") or r.get("type") or "building"
            if not isinstance(kind, str) or not kind:
                kind = "building"
            out[(center[0], center[1], center[2])] = {
                "id": bid, "kind": kind}
        except (TypeError, ValueError):
            continue
    return out


# Birth re-dating (334-01-07/08, S2): a birth is first OBSERVED
# days after it happened — the sampler back-dates the observation
# to the missed day's end (the baby's first sample is stamped at
# the end of day 7) while the bus stamps the live detection tick
# (day 8) — so the same birth lands in two days' feeds: the
# per-dwarf diff dates it to day 7, the citizen_new arrival and
# the birth report to day 8. The Store's first sample dates the
# birth; the bus tick dates only the detection.
_BIRTH_REDATE_MAX_LAG = 8 * TICKS_PER_DAY  # 9600 ticks: the
# sampler's catch-up window (MAX_CATCHUP_DAYS = 7, assembler.py)
# plus a day — the longest legitimate lag between a birth and
# its first observation. A longer lag means the resolved child
# is an older sibling (the newborn was never sampled), not the
# baby this report is about.


def _first_sample_year_tick(store: Any, year: int,
                            uid: Any) -> int | None:
    """Year-local tick of the unit's first same-year Store
    sample, or None. Fail-open: no Store, a non-int uid, no
    history, no same-year sample, or any Store failure returns
    None and the caller keeps the event's own tick. Same-year
    only — unit ids collide across forts/worlds, so a sample
    from another year must not date this year's birth."""
    if store is None or not isinstance(uid, int) \
            or isinstance(uid, bool):
        return None
    try:
        hist = store.unit_history(uid)
    except Exception:  # noqa: BLE001 - a broken Store must not fail the feed
        return None
    first: int | None = None
    for s in hist or []:
        if not isinstance(s, dict):
            continue
        t = s.get("tick")
        if not isinstance(t, int) or isinstance(t, bool):
            continue
        if t // TICKS_PER_YEAR != year:
            continue
        yt = year_tick_of(t)
        if first is None or yt < first:
            first = yt
    return first


def _attributed_day_start(tick: int,
                          first_sample_yt: int | None) -> int | None:
    """The day-start tick an event belongs to, from its
    detection tick and its first Store sample: the earlier of
    the two days. None when there is no first sample — fail-open,
    the caller keeps the tick day. A genuine arrival (first
    sample on its detection day) is unchanged; a late-sampled
    arrival keeps its detection day via the min."""
    if first_sample_yt is None:
        return None
    return min(tick, first_sample_yt) // TICKS_PER_DAY * TICKS_PER_DAY


def _birth_report_baby_first_sample(
        store: Any, year: int, names: dict[int, str] | None,
        day_end: int, report_tick: int, text: str) -> int | None:
    """Year-local tick of the first Store sample of the baby a
    birth report is about, or None to keep the report's own
    tick day. The mother is the name before the first ", "
    ("Bëmbul Ustuthvúsh, Fish Cleaner has given birth to a
    girl."); the baby is her youngest in-fort child — the one
    first sampled latest — in her latest sample at or before
    the day end that carries relations. Fail-open at every step:
    no Store, no birth phrasing, an unresolvable or ambiguous
    mother name (animals are not citizens, so their births
    never resolve), no relations, or no child — all keep the
    tick day. The gap bound is the guard for a same-day
    birth+death: the newborn was never sampled, so the youngest
    resolved child is an older sibling, whose first sample is
    far before the report — outside the legitimate lag, so the
    re-date is refused. Twins re-date through the youngest twin
    (same day, same first sample) — correct."""
    if store is None or " has given birth to " not in text:
        return None
    mother_name = text.partition(", ")[0].strip()
    if not mother_name:
        return None
    uids = [uid for uid, nm in (names or {}).items()
            if nm == mother_name]
    if len(uids) != 1:
        return None
    try:
        hist = store.unit_history(uids[0])
    except Exception:  # noqa: BLE001 - a broken Store must not fail the feed
        return None
    day_end_abs = year * TICKS_PER_YEAR + day_end
    latest: dict[str, Any] | None = None
    latest_tick = -1
    for s in hist or []:
        if not isinstance(s, dict):
            continue
        t = s.get("tick")
        if not isinstance(t, int) or isinstance(t, bool):
            continue
        if t > day_end_abs:
            continue
        rels = s.get("relations")
        if not isinstance(rels, list) or not rels:
            continue
        if t > latest_tick:
            latest = s
            latest_tick = t
    if latest is None:
        return None
    youngest_first: int | None = None
    for r in latest.get("relations") or []:
        if not isinstance(r, dict):
            continue
        if r.get("type") != "child" or not r.get("in_fort"):
            continue
        cuid = r.get("unit_id")
        first = _first_sample_year_tick(store, year, cuid)
        if first is not None and (youngest_first is None
                                  or first > youngest_first):
            youngest_first = first
    if youngest_first is None:
        return None
    if not 0 <= report_tick - youngest_first <= _BIRTH_REDATE_MAX_LAG:
        return None
    return youngest_first


def read_day_events(events_path: str | Path | None,
                    year: int, day_start_tick: int,
                    names: dict[int, str] | None = None,
                    watch_log_path: str | Path | None = None,
                    store: Any = None,
                    journal_refuted: Any = None,
                    ) -> dict[str, Any]:
    """The day's events from the daemon's bus event log.

    ``events_path`` is the events.jsonl file (daemon state dir);
    None or a missing file means no event record. ``names`` maps
    unit ids to dwarf names (the caller's Store names, which win);
    the reader also builds a map from citizen_new events in the
    file itself, so dwarves the Store never named (the migrants)
    still resolve. ``watch_log_path`` is the raw DFHack watch log
    (dfh-events.jsonl): the fuller completion source (worker and
    position) and a second report source. When it is given,
    completions come from the raw log (clustered) plus bus
    completions that do not duplicate a raw cluster; without it
    the bus is the only source. ``store`` is the State Store, for
    the VG-40 death corroboration gate: a ``unit_death`` for a
    unit with a Store sample after the death tick is refuted and
    reported in ``deaths_refuted``, never in ``deaths``. None
    means ungated (the old behaviour — the offline callers
    without a Store keep it). ``journal_refuted`` is the VG-41
    durable source: the journal's ``death_refuted`` records as
    ``(unit_id, death_tick) -> sample_tick`` (absolute ticks,
    as death_backfill.journal_refuted_deaths returns them) — a
    unit_death matching one is refuted even when the Store
    holds no later sample, because the rewind-clear wiped it.
    Either source refutes; a bad entry in the mapping is
    dropped, never a refutation. Returns a dict with reports,
    weather, completions, cancellations, arrivals, departures,
    deaths, deaths_refuted, distress, wildlife counts, and
    has_events. Every list is chronological; every count is exact.
    A completion entry carries "pos" (the job's position, or
    None) and "job_id" so the feed can resolve which workshop a
    job happened at. A deaths_refuted entry carries "unit_id",
    "name", "death_tick" (absolute) and "sample_tick" (absolute,
    the refuting Store sample) — plain dicts, like the rest of
    the result, so the feed can journal them without importing
    the gate's dataclass."""
    day_end = day_start_tick + 1200 - 1
    journal_refuted = _normalize_journal_refuted(journal_refuted)
    result: dict[str, Any] = {
        "reports": [], "weather": [], "completions": [],
        "cancellations": [], "arrivals": [], "departures": [],
        "deaths": [], "deaths_refuted": [], "pet_deaths": [],
        "distress": [],
        "wildlife_arrivals": 0, "wildlife_deaths": 0,
        "dropped_reports": 0, "has_events": False,
        "known_names": {}, "stock_alerts": [], "threats": [],
        "story_beats": [],
        # Source coverage (P0-2): which event sources were live
        # for this day. The bus and the watch log end on different
        # days (the watch log ends 06-14, the bus runs to 07-08),
        # so each is measured, never assumed. "present" is False
        # when the file is missing or holds no record for the year.
        "coverage": {
            "bus": {"present": False, "first_tick": None,
                    "last_tick": None, "in_day": 0},
            "watch": {"present": False, "first_tick": None,
                      "last_tick": None, "in_day": 0},
        },
    }
    # The watch log's range is measured even when the bus file is
    # missing (the early returns below must not hide it): the
    # watch log is the primary completion source.
    if watch_log_path is not None:
        w_first, w_last, w_in_day = _tick_range(
            watch_log_path, year, day_start_tick)
        result["coverage"]["watch"] = {
            "present": w_first is not None,
            "first_tick": w_first, "last_tick": w_last,
            "in_day": w_in_day}
    if events_path is None:
        return result
    path = Path(events_path)
    if not path.exists():
        return result
    # Pass 1: unit id -> name from citizen_new events (whole file,
    # this year only — unit ids can collide across forts/worlds).
    # The caller's names win over these. The full info (name +
    # profession) is also returned as known_names, so the feed can
    # name dwarves the Store never named (the migrants).
    file_names: dict[int, str] = {}
    file_info: dict[int, dict[str, str]] = {}
    records: list[dict[str, Any]] = []
    try:
        lines = path.read_text(errors="replace").splitlines()
    except OSError:
        return result
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            e = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(e, dict) or e.get("year") != year:
            continue
        records.append(e)
        if e.get("type") == "citizen_new":
            data = e.get("data") or {}
            uid = data.get("unit_id")
            nm = data.get("name") or ""
            if isinstance(uid, int) and nm:
                file_names[uid] = nm
                # The first tick this name was recorded: the name
                # is a DETECTION, not an arrival. The migrants'
                # names were first recorded at tick 201600 (07-01)
                # though they arrived 06-02/06-03, so a feed for
                # an earlier day must not use them. The feed
                # gates on this tick.
                tick = e.get("tick")
                prev = file_info.get(uid) or {}
                first_tick = prev.get("first_seen_tick")
                if (not isinstance(first_tick, int)
                        and isinstance(tick, int)):
                    first_tick = tick
                file_info[uid] = {
                    "name": nm,
                    "profession": data.get("profession") or "",
                    "first_seen_tick": first_tick,
                }
    caller_names = names or {}
    names = {**file_names, **caller_names}
    result["known_names"] = file_info
    # Bus coverage, from the records already loaded: the file's
    # range for the year and how many of its rows fall in the day.
    bus_ticks = [e["tick"] for e in records
               if isinstance(e.get("tick"), int)]
    result["coverage"]["bus"] = {
        "present": bool(bus_ticks),
        "first_tick": min(bus_ticks) if bus_ticks else None,
        "last_tick": max(bus_ticks) if bus_ticks else None,
        "in_day": sum(1 for t in bus_ticks
                      if day_start_tick <= t <= day_end)}

    def resolve(uid: Any, tick: int | None = None) -> str:
        # A name is usable for an event only if the record had it
        # by then (P0-2, 06-12: the completion for uid 1700
        # resolved to "Litast Aknûnònul" although the name was
        # first recorded at tick 201600, sixteen days after the
        # meal — the entry then named a dwarf the 06-12 record
        # had only as an unnamed migrant). Caller (Store) names
        # pass through: the Store names founders from full samples
        # that predate the events, and it never names a migrant
        # (no full sample ever). File-derived names gate on
        # first_seen_tick; an event at its own first sighting
        # (a citizen_new) passes, since first_seen_tick is its
        # own tick.
        if not isinstance(uid, int):
            return ""
        if uid in caller_names:
            return caller_names[uid] or ""
        nm = file_names.get(uid) or ""
        if not nm or tick is None:
            return nm
        first_seen = (file_info.get(uid) or {}).get(
            "first_seen_tick")
        if isinstance(first_seen, int) and first_seen > tick:
            return ""
        return nm

    # Pass 2: the day's events, in file order (chronological).
    seen_reports: set[str] = set()
    # Bus completions are collected, not counted here: the
    # poller's day-start baseline (a burst of worker-None rows at
    # one tick) is not completions, and rows that duplicate a raw
    # watch-log record are dropped in the merge below.
    bus_completions: list[dict[str, Any]] = []
    gone: list[dict[str, Any]] = []
    # Every citizen_new sighting in the file (any tick): a "gone"
    # is a reload artifact when the unit is seen again later.
    new_sightings: list[tuple[int, int]] = []
    for e in records:
        tick = e.get("tick")
        if not isinstance(tick, int):
            continue
        etype = e.get("type") or ""
        data = e.get("data")
        if not isinstance(data, dict):
            data = {}
        if etype == "citizen_new":
            uid = data.get("unit_id")
            if isinstance(uid, int):
                new_sightings.append((uid, tick))
        # The day the event belongs to: the tick day, except a
        # birth's detection is re-dated to the baby's first Store
        # sample — the sampler back-dates the observation to the
        # missed day's end while the bus stamps the live
        # detection tick, so the same birth would otherwise land
        # in two days' feeds (334-01-07/08, S2: Kib Logemabras).
        # new_sightings above keeps the raw tick: the
        # gone/reload logic is about sightings, not attribution.
        # Coverage in_day (above) stays tick-based — diagnostic
        # only — so a re-dated event and the coverage count can
        # disagree by one; that is the known inconsistency.
        in_day = day_start_tick <= tick <= day_end
        if etype == "citizen_new":
            attributed = _attributed_day_start(
                tick, _first_sample_year_tick(
                    store, year, data.get("unit_id")))
            if attributed is not None:
                in_day = attributed == day_start_tick
        elif etype == "report":
            raw_text = data.get("text")
            text = raw_text.strip() if isinstance(raw_text, str) else ""
            if " has given birth to " in text:
                attributed = _attributed_day_start(
                    tick, _birth_report_baby_first_sample(
                        store, year, names, day_end, tick, text))
                if attributed is not None:
                    in_day = attributed == day_start_tick
        if not in_day:
            continue
        if etype == "report":
            raw_text = data.get("text")
            text = raw_text.strip() if isinstance(raw_text, str) else ""
            if not text:
                continue
            if _is_weather(text, data.get("announcement_type")):
                if text not in result["weather"]:
                    result["weather"].append(text)
            elif _is_report(text, data.get("announcement_type")):
                if text not in seen_reports:
                    seen_reports.add(text)
                    result["reports"].append(text)
            else:
                result["dropped_reports"] += 1
        elif etype == "job_completed":
            job = data.get("job_type") or ""
            if not job:
                continue
            uid = data.get("worker_id")
            # The bus event carries the completion position
            # (live 2026-12-08 scratch: ConstructBuilding at
            # [96, 109, 175], the new carpenter's centre). Carry
            # it through: the diary's workshop map joins on pos,
            # and dropping it here made every bus-only completion
            # read as the vague form ("constructing a building")
            # even when the Store history named the workshop.
            # Malformed pos is None, never a crash.
            pos = data.get("pos")
            if not (isinstance(pos, (list, tuple))
                    and len(pos) == 3
                    and all(isinstance(v, int)
                            and not isinstance(v, bool)
                            for v in pos)):
                pos = None
            bus_completions.append({
                "job_id": data.get("job_id"),
                "job": job,
                "worker_id": uid if isinstance(uid, int) else None,
                "pos": list(pos) if pos is not None else None,
                "tick": tick,
            })
        elif etype == "job_cancelled":
            raw_text = data.get("text")
            text = raw_text.strip() if isinstance(raw_text, str) else ""
            # "Lòr Mebzuthkin, expedition leader cancels Construct
            # Building: Needs " — name and job are in the text, the
            # reason is truncated, so only name + job are kept.
            name = ""
            job = ""
            if " cancels " in text:
                head, _, tail = text.partition(" cancels ")
                name = head.split(",")[0].strip()
                job = tail.split(":")[0].strip()
            if name and job:
                entry = {"name": name, "job": job}
                if entry not in result["cancellations"]:
                    result["cancellations"].append(entry)
        elif etype == "citizen_new":
            uid = data.get("unit_id")
            nm = data.get("name") or resolve(uid, tick)
            if nm:
                entry = {"name": nm,
                         "profession": data.get("profession") or ""}
                if entry not in result["arrivals"]:
                    result["arrivals"].append(entry)
        elif etype == "citizen_gone":
            uid = data.get("unit_id")
            nm = data.get("name") or resolve(uid, tick)
            if nm:
                gone.append({"name": nm, "unit_id": uid,
                             "tick": tick})
        elif etype == "unit_death":
            # VG-40 + VG-41: the corroboration gate, same shared
            # helper as the Store gate (death_backfill). A
            # unit_death for a unit with a Store sample AFTER the
            # death tick is a rewound-timeline / crash-day false
            # death — and VG-41 adds the journal's durable
            # death_refuted records, because the rewind-clear
            # wipes the Store samples the VG-40 gate relied on
            # (Logem 5073 @230287, seq 13101: the refuting
            # sample at 52257168 was wiped by the crash-5
            # restart, leaving a max sample of 52236608 —
            # before the death tick — so the Store rule alone
            # no longer refutes, and the journal rows 8792/8793
            # are the only surviving proof). Either source
            # refutes: the refusal is recorded in
            # deaths_refuted and never reaches deaths — the
            # writer never sees it. A refuted death is NOT a
            # wildlife death either — it is not a death at all.
            # Fail-open: no Store (store None) and no journal
            # record means ungated, and a unit neither source
            # covers is not refuted — a genuine death still
            # lands. A refuted unit is not marked anywhere, so
            # a LATER genuine death still lands.
            udata = data if isinstance(data, dict) else {}
            uid = udata.get("unit_id")
            if type(uid) is not int:
                # Unattributable (missing, bool, str, float):
                # a bool IS an int to isinstance, so the strict
                # check matters — True must not resolve as unit
                # 1. Counted as wildlife, as an unnamed death
                # always was; never a citizen death.
                result["wildlife_deaths"] += 1
                continue
            refuted = _refuted_death(store, year, tick, uid,
                                     journal_refuted)
            if refuted is not None:
                entry = {
                    "unit_id": refuted.unit_id,
                    "name": resolve(uid, tick),
                    "death_tick": refuted.death_tick,
                    "sample_tick": refuted.sample_tick,
                }
                if entry not in result["deaths_refuted"]:
                    result["deaths_refuted"].append(entry)
                continue
            # Pet death: the bus row carries the owner (the
            # poller resolved the pet_owner relation against
            # the previous snapshot). Strict validation — a
            # malformed owner is no owner, and the death falls
            # through to the citizen/wildlife split below,
            # never a guessed owner. The pet's own name may be
            # empty (an unnamed work animal); race still names
            # what died.
            owner_name = udata.get("owner_name")
            owner_id = udata.get("owner_id")
            if (isinstance(owner_name, str)
                    and owner_name.strip()
                    and type(owner_id) is int):
                pet_name = udata.get("name")
                race = udata.get("race")
                entry = {
                    "name": (pet_name.strip()
                             if isinstance(pet_name, str)
                             and pet_name.strip() else None),
                    "race": (race.strip()
                             if isinstance(race, str)
                             and race.strip() else None),
                    "owner": owner_name.strip(),
                    "owner_id": owner_id,
                    "unit_id": uid,
                }
                if entry not in result["pet_deaths"]:
                    result["pet_deaths"].append(entry)
                continue
            nm = resolve(uid, tick)
            if nm:
                result["deaths"].append({"name": nm})
            else:
                result["wildlife_deaths"] += 1
        elif etype == "new_arrival":
            # Wildlife/livestock arrivals: counted, never named.
            # Dwarf arrivals come through citizen_new instead.
            result["wildlife_arrivals"] += 1
        elif etype == "dwarf_distress":
            nm = data.get("name") or ""
            kind = data.get("kind") or ""
            if nm and kind:
                entry = {"name": nm, "kind": kind}
                if entry not in result["distress"]:
                    result["distress"].append(entry)
        elif etype == "stock_low":
            # The poller's dated stock crisis ("drink 9 left",
            # "drink 0"): the true date a stock ran low or out —
            # the 06-20 "ran out today" dispute is settled by the
            # stock_low event at tick 192076 (06-21), not by the
            # trend samples.
            kind = data.get("kind") or ""
            units = data.get("units")
            if kind and isinstance(units, int):
                entry = {"kind": kind, "units": units}
                if entry not in result["stock_alerts"]:
                    result["stock_alerts"].append(entry)
        elif etype in STORY_BEAT_TYPES:
            sentence = story_beat_sentence(etype, data)
            if sentence and sentence not in result["story_beats"]:
                result["story_beats"].append(sentence)
        elif etype in ("hostile_spawn", "threat"):
            nm = data.get("name") or ""
            race = data.get("race") or ""
            detail = data.get("detail") or data.get("text") or ""
            entry = {"name": nm, "race": race, "detail": detail}
            if entry not in result["threats"]:
                result["threats"].append(entry)
    # Reload artifacts: a "gone" whose unit is seen again later is
    # the poller re-baselining after a reload, not a departure
    # (04-01: the migrants "gone" at the day's first tick, then
    # citizen_new at 201600). A gone with no later sighting is a
    # real disappearance and is kept.
    for g in gone:
        uid = g.get("unit_id")
        gtick = g.get("tick")
        if (isinstance(uid, int) and isinstance(gtick, int)
                and any(u == uid and t > gtick
                        for u, t in new_sightings)):
            continue
        result["departures"].append({"name": g["name"]})
    # Completions: merge the bus rows with the raw watch log.
    # The bus rows carry the poller's day-start baseline: a burst
    # of worker-None rows at one tick (04-01: 18 rows at tick
    # 100800, every job in progress, not completions). A tick with
    # three or more worker-None completions is a baseline burst —
    # a real completion the poller could not attribute is a lone
    # row, never a burst — so those rows are dropped. The raw log
    # is then the authoritative completion source (it has the
    # worker and the position the bus lacks, and it carries the
    # still's ConstructBuilding and every CustomReaction, which
    # the bus misses entirely). A bus row that duplicates a raw
    # completion is dropped — the raw row wins, for its position.
    # The dedup is by (worker, job) and tick, NOT by job id: one
    # drink spans several job ids, so a job-id match would miss
    # the duplicate and double-count it. A bus row duplicates a
    # raw cluster when the same worker did the same job and the
    # bus tick falls inside the cluster's span plus a 300-tick
    # poll lag on either side. A bus row with no worker cannot be
    # deduped and is kept. The raw clusters are NOT filtered to
    # the day for this check — a cluster that started yesterday
    # and ended today still owns a bus row observed today.
    none_per_tick: Counter = Counter()
    for b in bus_completions:
        if b["worker_id"] is None:
            none_per_tick[b["tick"]] += 1
    baseline_ticks = {t for t, n in none_per_tick.items() if n >= 3}
    merged: list[dict[str, Any]] = []
    raw_clusters: list[dict[str, Any]] = []
    raw_reports: list[dict[str, Any]] = []
    if watch_log_path is not None:
        raw_completions, raw_reports = _read_watch_log(
            watch_log_path, year)
        raw_clusters = raw_completions
        for rc in raw_completions:
            if not (day_start_tick <= rc["tick"] <= day_end):
                continue
            merged.append(rc)
    for b in bus_completions:
        if b["worker_id"] is None and b["tick"] in baseline_ticks:
            continue
        if _bus_row_duplicates_raw(b, raw_clusters):
            continue
        merged.append({"job_id": b["job_id"], "job": b["job"],
                       "worker_id": b["worker_id"],
                       "pos": b.get("pos"),
                       "tick": b["tick"]})
    # Raw reports: a report the bus already lists is not added
    # twice; a report the bus missed (the watcher saw it, the
    # drainer did not) is added, dated by its earliest
    # observation. Weather is kept apart, as with bus reports.
    for r in raw_reports:
        rtick = r["tick"]
        text = r["text"]
        in_day = day_start_tick <= rtick <= day_end
        if " has given birth to " in text:
            # Same re-date as the bus reports above: the watch
            # log's tick is an observation tick, so a birth it
            # saw late belongs to the baby's first-sample day.
            attributed = _attributed_day_start(
                rtick, _birth_report_baby_first_sample(
                    store, year, names, day_end, rtick, text))
            if attributed is not None:
                in_day = attributed == day_start_tick
        if not in_day:
            continue
        if _is_weather(text, r.get("announcement_type")):
            if text not in result["weather"]:
                result["weather"].append(text)
        elif _is_report(text, r.get("announcement_type")):
            if text not in seen_reports:
                seen_reports.add(text)
                result["reports"].append(text)
    # Group by (worker, job): the count is the number of
    # completions, the workers are the distinct dwarves, the
    # position is carried only when every completion in the group
    # happened at one place (a GatherPlants group spans the map;
    # a brew group sits at the still).
    grouped: dict[tuple, dict[str, Any]] = {}
    for m in merged:
        uid = m["worker_id"]
        name = resolve(uid, m["tick"])
        key = (name, m["job"])
        g = grouped.get(key)
        if g is None:
            g = {"name": name, "job": m["job"], "count": 0,
                 "routine": m["job"] in ROUTINE_JOBS,
                 "workers": [], "worker_id": uid,
                 "pos": m["pos"], "job_id": m["job_id"]}
            grouped[key] = g
        g["count"] += 1
        if name and name not in g["workers"]:
            g["workers"].append(name)
        if g["worker_id"] is None and isinstance(uid, int):
            g["worker_id"] = uid
        if g["pos"] is not None and m["pos"] != g["pos"]:
            g["pos"] = None
    for (name, job), g in sorted(grouped.items()):
        entry: dict[str, Any] = {
            "name": name, "job": job, "count": g["count"],
            "routine": g["routine"],
        }
        if name:
            entry["workers"] = g["workers"] or [name]
        if isinstance(g["worker_id"], int):
            entry["worker_id"] = g["worker_id"]
        if g["pos"] is not None:
            entry["pos"] = g["pos"]
        if g["job_id"] is not None:
            entry["job_id"] = g["job_id"]
        result["completions"].append(entry)
    result["has_events"] = bool(
        result["reports"] or result["weather"]
        or result["completions"] or result["cancellations"]
        or result["arrivals"] or result["departures"]
        or result["deaths"] or result["pet_deaths"]
        or result["distress"]
        or result["stock_alerts"] or result["threats"]
        or result["story_beats"])
    return result
