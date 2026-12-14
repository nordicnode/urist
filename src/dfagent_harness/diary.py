"""The diary (GOAL.md step 4): one entry per in-game day, written
from the fort overseer's perspective, stored as markdown in the
daemon state dir, and rendered as a single self-contained DF-themed
HTML file (diary.html).

The diary is the narrative rendering of the daily rolling summary
that the memory system already plans — not a new system, the same
synthesis in story form. The hard rule is grounding: every claim in
an entry must trace to a recorded event, decision, or observation.
The entry is built ONLY from the State Store (trends, unit history,
deaths) and the planner Journal (decisions, daemon events) for that
day's tick range, so it cannot invent events that did not happen.
The daemon triggers it at the day boundary (year_tick rollover) as
part of the tick, outside the decision loop, so it never slows play.

diary.md is the source of truth; diary.html is the generated view,
re-generated after each new entry and on demand. The HTML is one
file, no server: CP437 pixel font, the 16-colour DF palette, ASCII
box-drawing borders, and the classic DF screen layout (header bar
with fort name and date, an index pane of entries by in-game date,
a main reading pane). It indexes all entries with click-to-read,
prev/next day, and jump-to-latest.
"""

from __future__ import annotations

import html
import json
import re
import threading
from pathlib import Path
from typing import Any, Optional

from .clock import year_tick_of

def _tick_in_year(tick: int, year: int) -> bool:
    """True when an absolute Store tick belongs to ``year``.

    The year-blind modulo trap (GLM Tier 1 diary, LP-14 form M):
    reducing a Store tick modulo the year matches the same day in
    EVERY year, so a later year's sample at the same year_tick wins
    the max-tick ordering and leaks into this year's entry. An
    absolute tick's year is ``tick // TICKS_PER_YEAR``. A legacy
    bare year_tick (< TICKS_PER_YEAR, pre-LP-14 rows with no year
    recorded) fails OPEN — it can only win when no absolute sample
    qualifies, and dropping it would blank pre-LP-14 days. ``year``
    0 (unknown) also fails open: callers that do not know the year
    keep the old behaviour.
    """
    if not year:
        return True
    if tick < TICKS_PER_YEAR:
        return True
    return tick // TICKS_PER_YEAR == year
from .day_events import (read_day_events, read_workshop_map,
                         workshop_map_from_store)
from .death_backfill import (RefutedDeath, journal_refuted_death,
                             journal_refuted_deaths)
from .events import same_fort_save
from .dwarves import (FEATURE_THRESHOLD, JOB_VERBS,
                      diff_unit_samples, dwarf_record, is_minor,
                      job_words, recent_emotions, salient_traits,
                      social_ties)
from .materials import JOB_MATERIALS

# DF calendar: 12 months of 28 days, 1,200 ticks/day, 33,600
# ticks/month, 403,200 ticks/year. Year 1 starts at tick 0.
TICKS_PER_DAY = 1200
TICKS_PER_MONTH = 33600
TICKS_PER_YEAR = 403200

MONTHS = ("Granite", "Slate", "Felsite", "Hematite", "Malachite",
          "Galena", "Limestone", "Sandstone", "Timber", "Moonstone",
          "Opal", "Obsidian")

SEASONS = ("Spring", "Spring", "Spring", "Summer", "Summer", "Summer",
           "Autumn", "Autumn", "Autumn", "Winter", "Winter", "Winter")

# The 16-colour DF palette (vga text colours), as used by the game.
DF_PALETTE = {
    "black": "#000000", "blue": "#0000AA", "green": "#00AA00",
    "cyan": "#00AAAA", "red": "#AA0000", "magenta": "#AA00AA",
    "brown": "#AA5500", "lightgray": "#AAAAAA",
    "darkgray": "#555555", "lightblue": "#5555FF",
    "lightgreen": "#55FF55", "lightcyan": "#55FFFF",
    "lightred": "#FF5555", "lightmagenta": "#FF55FF",
    "yellow": "#FFFF55", "white": "#FFFFFF",
}


def _as_dict(value: Any) -> dict[str, Any]:
    """A dict read, or {} when the value is not a dict. A
    malformed feed/summary section reads as empty — the entry
    degrades (that section renders nothing) instead of raising
    out of the diary write."""

    return value if isinstance(value, dict) else {}


def _as_list(value: Any) -> list[Any]:
    """A list read, or [] when the value is not a list. A
    malformed feed list reads as empty, never a raise."""

    return value if isinstance(value, list) else []


def date_of_tick(tick: int, year: int = 0) -> tuple[int, int, int]:
    """(year, month, day) for a year_tick. ``tick`` is the tick
    within the current year (0..403199); ``year`` is the calendar
    year from the status (cur_year), since year_tick alone does not
    carry it."""
    month = tick // TICKS_PER_MONTH + 1
    day = (tick % TICKS_PER_MONTH) // TICKS_PER_DAY + 1
    return year, month, day


def date_str(tick: int, year: int = 0) -> str:
    """'125-06-02' for a year_tick + year (the observe status
    format)."""
    y, m, d = date_of_tick(tick, year)
    return f"{y}-{m:02d}-{d:02d}"


def _ordinal(n: int) -> str:
    """English ordinal suffix: 1st, 2nd, 3rd, 4th, 11th, 12th, 13th,
    21st, 22nd, 23rd. The old table ({1: "st", 2: "nd", 3: "rd"})
    gave "22th" — 21/22/23 need the same suffixes as 1/2/3, and
    11/12/13 are always "th"."""
    if 11 <= n % 100 <= 13:
        return "th"
    return {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")


def date_words(tick: int, year: int = 0) -> str:
    """'2nd of Galena, 125' for a year_tick + year."""
    y, m, d = date_of_tick(tick, year)
    return f"{d}{_ordinal(d)} of {MONTHS[m - 1]}, {y}"


def season_of_tick(tick: int) -> str:
    return SEASONS[date_of_tick(tick)[1] - 1]


def day_range(day_start_tick: int) -> tuple[int, int]:
    """(first, last) year_tick of the day starting at day_start_tick
    (which must be a multiple of TICKS_PER_DAY)."""
    return day_start_tick, day_start_tick + TICKS_PER_DAY - 1


# ----------------------------------------------------------------------
# The diary text boundary (quality pass, 2026-11-27).
#
# The diary only ever receives cleaned, overseer-facing text. Raw
# tool output, internal references and diagnostic prose are stopped
# HERE, at the data boundary — never rendered and never patched over
# afterwards. Three typed inputs, three renderers; nothing is
# concatenated blindly into "I decided to ...".
# ----------------------------------------------------------------------

#: Journal decision actions that are diagnostics, not decisions.
#: A "log" decision is the planner noting something (a dwarf in
#: distress, a threat) — it is routed to the observation renderer,
#: never rendered as "I decided to ...".
LOG_ACTIONS = frozenset({"log"})

#: Daemon event kinds the diary renders as lines. Everything else
#: is a harness operation (pause_guard, dialog_dismissed, snapshot,
#: daemon_loop_paused, ...) and never reaches the diary — the diary
#: is the fort's story, not the harness's log. Arrivals and threats
#: are counted above, not rendered here. Fort-event kinds added by
#: later systems (mood, flood) go in this set when they land.
RENDERABLE_EVENT_KINDS = frozenset()

#: R2-31: journal daemon_event kinds that are fort story beats,
#: rendered as diary observations (see build_daily_summary).
#: Their details are daemon-written prose; journal_beat_sentence
#: extracts the overseer-facing part and drops harness framing.
JOURNAL_STORY_BEAT_KINDS = frozenset({
    "liaison_meeting", "flood_detected", "flood_cleared",
    "world_announcement",
})


#: Announcement phrasings for a strange mood starting. The same
#: mood arrives twice: typed bus beat + world-announcement
#: journal beat (live scratch 2026-12-14: "Rakust Alnistun was
#: taken by a strange mood (Secretive)." beside "Rakust
#: Alnistun, Armorer withdraws from society..."). The typed
#: beat wins; the announcement echo is dropped.
_MOOD_ANNOUNCEMENT_PHRASES = (
    "withdraws from society", "taken by a fey mood",
    "taken by a secretive mood", "taken by a fell mood",
    "taken by a macabre mood", "possessed by",
)


def _observation_duplicated_by_beat(obs: Any,
                                    beats: list[str]) -> bool:
    """True when a journal observation is the announcement echo
    of a typed story beat about the same named dwarf."""
    if not isinstance(obs, str) or not beats:
        return False
    low = obs.lower()
    if not any(ph in low for ph in _MOOD_ANNOUNCEMENT_PHRASES):
        return False
    name = obs.split(",")[0].strip()
    return bool(name) and any(name in b for b in beats)


def journal_beat_sentence(kind: Any, detail: Any) -> str | None:
    """One observation sentence for a journal story beat, or
    None. Malformed detail degrades to the kind's generic
    sentence; harness framing (tick/year/source headers, the
    agreement-options tail) never reaches the diary."""
    if kind not in JOURNAL_STORY_BEAT_KINDS:
        return None
    text = detail if isinstance(detail, str) else ""
    text = " ".join(text.split()).strip()
    if kind == "world_announcement":
        # "world announcement (tick N, year Y, time T, source S):
        # <the game's text>" — only the game's text is story.
        m = re.match(r"world announcement \([^)]*\): (.+)$", text)
        body = clean_diary_text(m.group(1)) if m else ""
        return body or None
    if kind == "liaison_meeting":
        body = clean_diary_text(text.split("; agreement:")[0])
        return body or "The outpost liaison met with the fort."
    if kind == "flood_detected":
        body = clean_diary_text(text)
        return (f"Water where it should not be: {body}"
                if body else
                "Water flooded part of the fort.")
    # flood_cleared
    return "The flood water was gone from the lived rooms."

#: Markers of harness-internal text. A parenthetical carrying one
#: is stripped; a bare one outside a parenthetical drops the whole
#: piece (better to lose a sentence than print harness internals
#: in the overseer's diary).
_PAREN_MARKERS = ("see ", "logged", "verified live", ".md",
                  "display :", "keystroke", "Traceback", "read-back",
                  "no Dwarf Fortress window", "jobs [-1")
_BARE_MARKERS = (".md", "display :", "keystroke", "Traceback",
                 "read-back", "no Dwarf Fortress window", "jobs [-1",
                 "Error:", "verified live")


def clean_diary_text(text: Any) -> str:
    """Strip internal debris from a piece of diary text. Returns ""
    when the piece is dropped entirely."""
    if not isinstance(text, str):
        return ""
    # Drop parentheticals that carry an internal marker.
    def _drop_group(m: Any) -> str:
        inner = m.group(0)
        if any(marker.lower() in inner.lower()
               for marker in _PAREN_MARKERS):
            return ""
        return inner
    text = re.sub(r"\([^()]*\)", _drop_group, text)
    # A bare marker outside a parenthetical drops the whole piece.
    low = text.lower()
    if any(marker.lower() in low for marker in _BARE_MARKERS):
        return ""
    # Tidy up: collapse spaces, drop a dangling dash or comma.
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"\s+—\s*$", "", text).strip()
    text = re.sub(r"\s*,\s*$", "", text).strip()
    return text


_DISTRESS_RE = re.compile(
    r"(\d+) citizen\(s\) past a distress line: (.+?)(?: — |$)")
_NEED_RE = re.compile(r"^(.+?) \(([^)]+)\)$")


def parse_distress_pairs(reason: Any) -> list[tuple[str, str]]:
    """A planner distress diagnostic as (dwarf name, need) pairs.
    "1 citizen(s) past a distress line: Olon Medtobalod (thirsty),
    ... — <advice>; <note>" -> [("Olon Medtobalod", "thirsty")].
    The advice and the internal note after the dash are planner
    guidance, not story, and are dropped. [] when the reason is
    not a distress diagnostic."""
    if not isinstance(reason, str):
        return []
    m = _DISTRESS_RE.search(reason)
    if not m:
        return []
    pairs = []
    for part in m.group(2).split(", "):
        nm = _NEED_RE.match(part.strip())
        if nm:
            pairs.append((nm.group(1), nm.group(2)))
    return pairs


def parse_distress(reason: Any) -> str | None:
    """A planner distress diagnostic as an overseer's observation.
    "15 citizen(s) past a distress line: Udil (thirsty), ... —
    <advice>; <note>" -> "15 dwarves were in distress, all thirsty."
    The advice and the internal note after the dash are planner
    guidance, not story, and are dropped. Returns None when the
    reason is not a distress diagnostic."""
    pairs = parse_distress_pairs(reason)
    if not pairs:
        return None
    needs = sorted({need for _, need in pairs})
    if len(pairs) == 1:
        return f"{pairs[0][0]} was in distress, {needs[0]}."
    if len(needs) == 1:
        return f"{len(pairs)} dwarves were in distress, all {needs[0]}."
    return (f"{len(pairs)} dwarves were in distress "
            f"({', '.join(needs)}).")


# A queue_job decision phrase, as diary_decision_text builds it:
# "queue make_bed x1 at building #7" or "queue make_bed x1 at
# the Carpenters workshop #7". The feed aggregates queued jobs by
# (workshop, job) instead of deduping them, so two x1 queues are
# two jobs, not one story beat.
_QUEUE_PHRASE = re.compile(r"^queue (\S+) x(\d+) at (.+)$")

# A queue-job token as a gerund, for what a completion at a
# workshop reads as: "brew" -> "brewing", "make_bed" -> "making
# a bed". The queue tokens are snake_case reaction/job names;
# the gerund is what the model needs — job_words alone says
# "working a reaction" for a CustomReaction, which is how the
# 04-02 entry ended up claiming "the beds want stone".
_QUEUE_GERUND = {
    "brew": "brewing",
    "cook": "cooking",
}


def _queue_job_phrase(job: str) -> str:
    """A queue-job token as a gerund phrase ("brewing",
    "making a bed"). Unknown tokens fall back to job_words."""
    if job in _QUEUE_GERUND:
        return _QUEUE_GERUND[job]
    if job.startswith("make_"):
        return "making a " + job[5:].replace("_", " ")
    return job_words(job) or job


def _workshop_display(kind: str) -> str:
    """A workshop kind as the prompt names it ("the still",
    "the carpenter's workshop"). ``kind`` is the run-log catalog
    key ("carpenter"/"still") or the Store history's subtype
    ("Carpenters"/"Still") — both render the same way."""
    k = kind.lower() if isinstance(kind, str) else ""
    if k == "still":
        return "the still"
    if k in ("carpenter", "carpenters"):
        return "the carpenter's workshop"
    return f"the {kind} workshop"


def _completion_phrase(job: str, pos, workshop_map,
                       queue_kinds) -> str:
    """What a completion reads as in the prompt.

    job_words alone says "finished working a reaction" for a
    CustomReaction and "finished constructing a building" for a
    ConstructBuilding — true, but the model cannot tell brewing
    from bed-making. The position joins the workshop map
    (run-log build actions) and the day's queue:
      CustomReaction at a mapped workshop, one queued kind
        -> the gerund ("brewing", "making a bed")
      CustomReaction at a mapped workshop, several queued kinds
        -> "work at the {workshop}" (the kind is not knowable)
      CustomReaction at an unmapped position
        -> "a workshop job" (vague, true)
      ConstructBuilding at a mapped workshop
        -> "the still" (the workshop that was built)
      anything else -> job_words, as before.
    workshop_map is {pos tuple: {id, kind}}; queue_kinds is
    {building id: set of queue-job tokens}. A completion's pos is
    a list (or None); a job id is never used here — ids are
    reused across types and days, so they cannot name a job."""
    ws = None
    if isinstance(pos, (list, tuple)) \
            and isinstance(workshop_map, dict):
        ws = workshop_map.get(tuple(pos))
        if not isinstance(ws, dict):
            ws = None
    if job == "CustomReaction" and ws is not None:
        kinds = (queue_kinds.get(ws.get("id"))
                 if isinstance(queue_kinds, dict) else None)
        if not isinstance(kinds, (set, list, tuple)):
            kinds = set()
        if len(kinds) == 1:
            return _queue_job_phrase(next(iter(kinds)))
        if len(kinds) > 1:
            return "work at " + _workshop_display(ws["kind"])
        return "a workshop job"
    if job == "CustomReaction":
        return "a workshop job"
    if job == "ConstructBuilding" and ws is not None:
        return _workshop_display(ws["kind"])
    return job_words(job) or job


def _queue_groups_and_phrases(summary: dict[str, Any]
                              ) -> tuple[list[str],
                                         dict[str, list[tuple[str, int, str]]],
                                         list[str]]:
    """The day's decisions as prompt phrases, with queue_job
    decisions grouped by workshop instead of listed one by one.
    Returns (dec_phrases, queue_groups, queue_order): the groups
    are {loc: [(job token, count, outcome)]} in first-seen order.
    A job that did not work keeps its outcome on its own item.
    This is the one place the queue phrases are parsed — the
    events section reads the groups (for the completion-phrase
    resolver) and the "What I did today" section renders them,
    so both agree on what was queued where.
    Each group also carries its materials, from JOB_MATERIALS
    with the day-start stocks as the have: "Queued at the
    Carpenters workshop #7: make_bed x5, make_barrel x2 (7 jobs
    total; needs 7 wood, have 117)". The have is the day-start
    stock (what the fort had when the queue was made), falling
    back to the day-end stock. A material the feed has no count
    for (brewable plants, empty barrels, food stacks — the
    summary stocks carry only drink/food/wood/stone/population)
    renders its need with no have, never a guessed number.
    That is the real fix for the 04-02 "the beds want stone"
    invention: the model reads the need from the feed instead of
    guessing it, and a bed needs wood, not stone."""
    dec_phrases: list[str] = []
    queue_groups: dict[str, list[tuple[str, int, str]]] = {}
    queue_order: list[str] = []
    for dec in _as_list(summary.get("decisions")):
        if not isinstance(dec, dict):
            continue
        phrase = clean_diary_text(
            dec.get("decision") or dec.get("action") or "")
        if not phrase:
            continue
        outcome = ("worked" if dec.get("ok") is True
                   else "did not work" if dec.get("ok") is False
                   else "outcome unknown")
        if dec.get("action") == "queue_job":
            m = _QUEUE_PHRASE.match(phrase)
            if m:
                loc = m.group(3)
                if loc not in queue_groups:
                    queue_groups[loc] = []
                    queue_order.append(loc)
                queue_groups[loc].append(
                    (m.group(1), int(m.group(2)), outcome))
                continue
        dec_phrases.append(f"{phrase} ({outcome})")
    for loc in queue_order:
        jobs = queue_groups[loc]
        total = sum(n for _, n, _ in jobs)
        job_bits = ", ".join(
            f"{j} x{n}" if o == "worked" else f"{j} x{n} ({o})"
            for j, n, o in jobs)
        mat_bit = _queue_materials_bit(
            jobs, summary.get("stocks_start")
            or summary.get("stocks_end") or {})
        dec_phrases.append(
            f"Queued at {loc}: {job_bits} ({total} job"
            f"{'s' if total > 1 else ''} total{mat_bit})")
    return dec_phrases, queue_groups, queue_order


# JOB_MATERIALS stock keys to the summary stocks' keys, and the
# singular/plural the prompt uses. The summary stocks carry only
# drink/food/wood/stone/population, so brewable plants, empty
# barrels, and food stacks have no have-number — their need
# renders alone, never with a guessed count.
_MATERIAL_STOCK_KEY = {
    "wood_units": "wood",
    "stone_units": "stone",
}
_MATERIAL_NAMES = {
    "wood_units": ("wood", "wood"),
    "stone_units": ("stone", "stone"),
    "brewable_plants": ("brewable plant", "brewable plants"),
    "empty_barrels": ("empty barrel", "empty barrels"),
    "food_stacks": ("food stack", "food stacks"),
}


def _queue_materials_bit(jobs: list[tuple[str, int, str]],
                         stocks: dict[str, Any]) -> str:
    """The materials bit for one queue group: "; needs 7 wood
    (have 117)" or "; needs 2 brewable plants + 2 empty barrels"
    or "" when no queued job has a materials row. The need is the
    per-job requirement times the count, summed across the
    group's jobs (5 beds + 2 barrels = 7 wood). The have is the
    day-start stock when the summary carries it; a material with
    no summary count renders its need with no have."""
    needs: dict[str, int] = {}
    stocks = _as_dict(stocks)
    for job, count, _outcome in jobs:
        for req in JOB_MATERIALS.get(job) or []:
            stock = req.get("stock") or ""
            if stock not in _MATERIAL_NAMES:
                continue
            per = req.get("per_job") or 0
            if not isinstance(per, int) or per <= 0:
                continue
            needs[stock] = needs.get(stock, 0) + count * per
    if not needs:
        return ""
    bits = []
    for stock, need in needs.items():
        singular, plural = _MATERIAL_NAMES[stock]
        name = singular if need == 1 else plural
        summary_key = _MATERIAL_STOCK_KEY.get(stock)
        have = stocks.get(summary_key) if summary_key else None
        if isinstance(have, int):
            bits.append(f"{need} {name} (have {have})")
        else:
            bits.append(f"{need} {name}")
    return "; needs " + " + ".join(bits)


def _finalize_decisions(decisions: list[dict[str, Any]]
                        ) -> tuple[list[dict[str, Any]],
                                   list[str]]:
    """Split a day's decision records into (decisions, observations)
    and deduplicate the decisions.

    * Log/diagnostic records are not decisions: a distress
      diagnostic becomes an observation sentence, anything else
      diagnostic is dropped.
    * A decision phrase that does not survive cleaning is dropped.
    * The planner re-decides the same thing every tick at a frozen
      game tick, so the same phrase repeated 30 times is ONE story
      beat, not 30. A repeated decision whose outcome CHANGED
      (failed, then worked) is kept a second time, flagged as a
      retry — the outcome changing is a story beat. At most one
      keep per (phrase, outcome): an outcome that oscillates
      (failed, worked, failed, worked) is told once per outcome,
      not once per flip — the diary is a story, not a tick log.
    * ok is normalized here (the Journal stores it as a SQLite
      int 0/1, the driver passes a bool): after this, ok is
      True/False/None, so the renderer sees the outcomes. An
      outcome-less repeat never creates a beat — it adds nothing
      to a decision already told.
    * queue_job decisions AGGREGATE instead of deduping: two
      "queue make_bed x1 at building #7" actions are two beds
      queued, not one. They group by (workshop, job, outcome),
      summing the counts, so the feed can say "make_bed x2" and
      the diary cannot compress two different jobs into "set one
      job running". A group whose outcome changed is kept a
      second time, flagged as a retry, like any other decision.

    Idempotent: re-finalizing an already-finalized list changes
    nothing (the log records are already gone, the dedup is
    stable, and an aggregated phrase re-parses to the same
    group)."""
    kept: list[dict[str, Any]] = []
    kept_ok: dict[str, set] = {}
    observations: list[str] = []
    queue_groups: dict[tuple, dict[str, Any]] = {}
    queue_counts: dict[tuple, int] = {}
    for dec in _as_list(decisions):
        if not isinstance(dec, dict):
            continue
        action = dec.get("action") or ""
        if action in LOG_ACTIONS:
            obs = parse_distress(dec.get("reason") or "")
            if obs and obs not in observations:
                observations.append(obs)
            continue
        phrase = clean_diary_text(
            dec.get("decision") or action or "")
        if not phrase:
            continue
        ok = dec.get("ok")
        ok = None if ok is None else bool(ok)
        if action == "queue_job":
            m = _QUEUE_PHRASE.match(phrase)
            if m:
                job, count, loc = (m.group(1), int(m.group(2)),
                                   m.group(3))
                key = (loc, job, ok)
                if key in queue_groups:
                    queue_counts[key] += count
                    queue_groups[key]["decision"] = (
                        f"queue {job} x{queue_counts[key]} "
                        f"at {loc}")
                    continue
                entry = dict(dec)
                entry["decision"] = phrase
                entry["ok"] = ok
                if any(k[0] == loc and k[1] == job
                       for k in queue_groups):
                    entry["retry"] = True
                queue_groups[key] = entry
                queue_counts[key] = count
                kept.append(entry)
                continue
        oks = kept_ok.setdefault(phrase, set())
        if ok in oks:
            continue  # same decision, same outcome — already told
        if ok is None and oks:
            continue  # unknown outcome on a decision already told
        oks.add(ok)
        entry = dict(dec)
        entry["decision"] = phrase
        entry["ok"] = ok
        if len(oks) > 1:
            entry["retry"] = True
        kept.append(entry)
    return kept, observations


def ledger_stocks(body: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """Parse the ledger line of an existing diary entry body back
    into (stocks_start, stocks_end). The ledger is a recorded fact
    — it was rendered from live samples — so a rebuild recovers the
    numbers from it when the Store no longer has samples for that
    day (old samples were cleared). Accepts the old "Souls" label
    as well as "Citizens". Returns ({}, {}) when there is no ledger
    line."""
    labels = {"Drink": "drink", "Food": "food", "Wood": "wood",
              "Stone": "stone", "Citizens": "population",
              "Souls": "population"}
    start: dict[str, Any] = {}
    end: dict[str, Any] = {}
    for label, metric in labels.items():
        m = re.search(rf"{label}: (\d+)(?: -> (\d+))?", body or "")
        if not m:
            continue
        start[metric] = int(m.group(1))
        end[metric] = int(m.group(2)) if m.group(2) else int(m.group(1))
    return start, end


def _last_published_moves(state_dir: str | Path | None,
                          today: str) -> dict[str, tuple[int, int]]:
    """The most recent move the diary already published, per
    metric: {metric: (start, end)} from the latest entry BEFORE
    today whose ledger for that metric is non-flat (start !=
    end). Entries for today or later are a different playthrough
    of the same day (same exclusion as the feed's recent
    entries) and never count; a flat ledger carries no move, so
    the scan keeps going back until a move is found (a duplicate
    chain — three days with the same computed ledger — is still
    caught). {} when there is no state dir, no diary, no earlier
    entry, or no earlier move — fail-open, so a fresh diary or a
    hermetic test feed gets no flattening."""
    if not state_dir or not today:
        return {}
    md = diary_md_path(state_dir)
    if not md.exists():
        return {}
    moves: dict[str, tuple[int, int]] = {}
    for e in reversed(parse_entries(md.read_text())):
        if not e["date"] or e["date"] >= today:
            continue
        start, end = ledger_stocks(e["body"])
        for metric, s in start.items():
            if metric in moves:
                continue
            en = end.get(metric)
            if isinstance(s, int) and isinstance(en, int) and s != en:
                moves[metric] = (s, en)
        if len(moves) == 5:
            break
    return moves


def _flatten_duplicate_ledger(
        summary: dict[str, Any],
        prev_published: dict[str, tuple[int, int]]) -> None:
    """Flatten a finished summary's ledger against the most
    recent move the diary already published: when a day's
    computed ledger repeats that move exactly, the day
    contributed no new value — the move was already told — so
    the day is flat (start := end), per metric. A flat ledger
    is untouched, and a ledger that differs from the published
    move is untouched. The first telling keeps the move: a day
    with no earlier published move is never flattened. Applied
    by build_diary_feed and the rebuild, on the finished
    summary (after every stock merge), never inside
    build_daily_summary — the rebuild merges the old entry's
    ledger and the run snapshots over the trend, and the
    flatten compares what the entry will actually say."""
    if not prev_published:
        return
    starts = summary.get("stocks_start") or {}
    ends = summary.get("stocks_end") or {}
    for metric, (ps, pe) in prev_published.items():
        s = starts.get(metric)
        en = ends.get(metric)
        # Numbers, not bools: the live trend samples are floats
        # (22.0) while the ledger parses back as ints (22) —
        # 22.0 == 22, but isinstance(22.0, int) is False, so the
        # guard takes either and the equality does the matching.
        if (isinstance(s, (int, float))
                and isinstance(en, (int, float))
                and not isinstance(s, bool)
                and not isinstance(en, bool)
                and s == ps and en == pe and s != en):
            starts[metric] = en


# ----------------------------------------------------------------------
# Daily summary: the recorded facts for one in-game day.
# ----------------------------------------------------------------------

def _threat_hold_streak(detail: Any) -> Optional[int]:
    """The hold-cycle number from a threat_hold detail
    ("(hold N in a row)"), or None when the detail carries none
    (rows journaled before the streak was added, or malformed)."""
    if not isinstance(detail, str):
        return None
    m = re.search(r"\(hold (\d+) in a row\)", detail)
    return int(m.group(1)) if m else None


def _count_threat_episodes(events: list[dict[str, Any]]) -> int:
    """Distinct threat episodes in a chronological event list.

    The daemon journals one threat_hold row per hold cycle, so
    counting rows would call one hostile dozens of threats
    (live 2026-12-02: 66 cycles at tick 336780 for a single
    hostile 3 tiles away; the VM journal holds 3 rows at ticks
    231611-231622 for one hold). A hold episode is the run of
    threat_hold cycles for one hold: the first cycle counts,
    the rest do not. A hostile_spawn / invasion opens its own
    episode, and a hold that follows it is part of the same
    approach, not a second threat. A hold whose streak
    restarts at 1 after an earlier hold run is a new hold, so
    it counts again. Rows without a streak (journaled before
    the streak was added) count only when the previous threat
    row was not a threat_hold.
    """
    threats = 0
    prev_kind: Optional[str] = None
    for ev in events:
        kind = ev.get("kind")
        if kind in ("hostile_spawn", "invasion"):
            threats += 1
            prev_kind = kind
        elif kind == "threat_hold":
            streak = _threat_hold_streak(ev.get("detail"))
            if prev_kind == "threat_hold":
                # Same hold run unless the streak restarted.
                if streak == 1:
                    threats += 1
            elif prev_kind in ("hostile_spawn", "invasion"):
                # The hold is the approach of the hostile that
                # just spawned — same episode.
                pass
            else:
                threats += 1
            prev_kind = "threat_hold"
    return threats


def build_daily_summary(store: Any, journal: Any,
                        day_start_tick: int,
                        fort_name: str = "",
                        year: int = 0,
                        fort_save_dir: str = "") -> dict[str, Any]:
    """Build the structured summary for the day starting at
    day_start_tick, from the State Store + the planner Journal only.
    ``day_start_tick`` is a year_tick; ``year`` is the calendar year
    from the status. Every field traces to a recorded row; nothing
    is inferred beyond the Store's own trend/death diagnosis.
    ``fort_save_dir`` is the loaded save-dir name the diary is
    being built for (the daemon passes the collect's ``save_dir``);
    deaths attributed to another fort are excluded by it (see the
    deaths loop below). '' means unknown — the year filter alone
    applies, as before. Returns a dict the diary renderer turns
    into an entry."""
    first, last = day_range(day_start_tick)
    summary: dict[str, Any] = {
        "tick_start": first, "tick_end": last,
        "date": date_str(first, year),
        "date_words": date_words(first, year),
        "season": season_of_tick(first), "fort_name": fort_name,
        "stocks_start": {}, "stocks_end": {},
        "deaths": [], "decisions": [], "events": [],
        "observations": [],
        # Distress as structured pairs, not only as an observation
        # sentence: the feed attaches each pair to the named
        # dwarf's record (audit R4 — a "Noted:" line alone was
        # dropped by the model on 06-28, while the manager and
        # stockpile attempts beside it were kept).
        "distress": [],
        "arrivals": 0, "threats": 0,
    }
    # Stocks at the day boundaries, from the trend samples (one per
    # day, taken when the daemon's tick first runs that day — so the
    # sample's tick is inside the day, not at its start). Start =
    # the last sample at or before the day start, else the first
    # sample inside the day. End = the last sample at or before the
    # next day's start (the next day's sample when the fort has run
    # another day), else the last sample inside the day.
    # LP-14 form M: Store ticks are absolute; the day bounds are
    # year-local, so each sample tick is reduced modulo the year
    # for the bound comparisons (ordering between samples stays
    # on the raw absolute ticks).
    # The two bounds are a day apart, so the ledger spans two
    # days' samples and a move first observed in the gap is
    # reported on both days — 334-01-08 and 01-09 both read Drink
    # 22 -> 15 / Food 46 -> 42, while the trends prove 01-09 was
    # flat (15 -> 15 / 42 -> 42). No sample-only bound rule can
    # date a move inside an observation gap — the gap spans days
    # — so the duplicate is suppressed against the diary's own
    # published record instead: _flatten_duplicate_ledger
    # (applied by build_diary_feed and the rebuild, on the
    # finished summary) flattens a day whose ledger repeats the
    # most recent move the diary already published. The
    # first telling keeps the move: 01-07's 28 -> 22 stands
    # because 01-06 was never written.
    for metric in ("drink", "food", "wood", "stone", "population"):
        pts = store.trend_samples(metric)
        start = None
        end = None
        for pt in pts:
            if not isinstance(pt, (list, tuple)) or len(pt) != 2:
                continue
            tick, val = pt
            if not isinstance(tick, int):
                continue
            if not _tick_in_year(tick, year):
                continue
            yt = year_tick_of(tick)
            if yt <= first and (start is None or tick > start[0]):
                start = (tick, val)
            if yt <= last + TICKS_PER_DAY and (
                    end is None or tick > end[0]):
                end = (tick, val)
        if start is None:
            for pt in pts:
                if not isinstance(pt, (list, tuple)) or len(pt) != 2:
                    continue
                tick, val = pt
                if isinstance(tick, int) \
                        and _tick_in_year(tick, year) \
                        and first <= year_tick_of(tick) <= last:
                    start = (tick, val)
                    break
        if start is not None:
            summary["stocks_start"][metric] = start[1]
        if end is not None:
            summary["stocks_end"][metric] = end[1]
    # Deaths in the day, with the Store's diagnosis attached.
    # LP-14 form M: the Store tick is absolute; reduce it modulo
    # the year against the year-local day bounds. The deaths table
    # is shared across forts and years (the S2 Store holds deaths
    # from years 125-1053), so the year_tick window alone mixes
    # other years' deaths into this year's diary — 334-01-07
    # carried 4 deaths, 01-08 10, 01-09 4, all from years 239-243
    # and none from 334. The Journal decisions just below already
    # filter by year; deaths filter the same way, on the absolute
    # tick's year.
    # Fort attribution (2026-12-04): the year filter cannot
    # separate same-year deaths from another fort — 22 deaths on
    # a scratch fort's day 107 were another fort's year-245
    # units. Deaths recorded after the fort column landed carry
    # the save dir they were recorded under (``fort``); when both
    # the row's fort and this diary's ``fort_save_dir`` are known
    # non-empty strings, the row belongs to this fort only when
    # same_fort_save says so (a dated-backup reload and a
    # -dup/-clean aside are the same fort). A row with no usable
    # fort — a pre-column row, a record made while the save dir
    # was unknown, or a malformed (non-string) value — and an
    # unknown current save dir both fail OPEN to the year filter
    # above: the row is kept, never dropped, never a crash. This
    # is deliberately not unit_history membership: a dwarf who
    # dies the day it is first sampled has no history, and
    # requiring it would drop genuine same-day deaths.
    for death in store.deaths():
        if not isinstance(death, dict):
            continue
        tick = death.get("tick")
        if not isinstance(tick, int):
            continue
        if isinstance(tick, bool) or tick // TICKS_PER_YEAR != year:
            continue
        fort = death.get("fort")
        if (isinstance(fort, str) and fort
                and isinstance(fort_save_dir, str)
                and fort_save_dir
                and not same_fort_save(fort, fort_save_dir)):
            continue
        if first <= year_tick_of(tick) <= last:
            summary["deaths"].append({
                "tick": tick, "unit_id": death.get("unit_id"),
                "cause": death.get("cause"),
                "history_ref": death.get("history_ref"),
            })
    # Decisions + daemon events in the day, from the Journal.
    # Decisions carry a year (the Journal is shared across forts,
    # so a tick range alone would mix Athelunol's year-306 decisions
    # into Erushtathtat's year-125 diary). Daemon events have no
    # year column, so they filter by tick range only.
    for dec in journal.recent_decisions(limit=10000):
        if not isinstance(dec, dict):
            continue
        tick = dec.get("tick")
        if not isinstance(tick, int) or not (first <= tick <= last):
            continue
        if dec.get("year") is not None and dec.get("year") != year:
            continue
        summary["decisions"].append({
            "decision": dec.get("decision"),
            "reason": dec.get("reason"),
            "action": dec.get("action"),
            "domain": dec.get("domain"),
            "ok": dec.get("ok"),
            "result": dec.get("result"),
        })
    for ev in journal.recent_events(limit=10000):
        if not isinstance(ev, dict):
            continue
        tick = ev.get("tick")
        if not isinstance(tick, int) or not (first <= tick <= last):
            continue
        # GLM Tier 1 diary: journal ticks are year-local, so the
        # range above matches the same day in every year. Rows
        # carrying a year (see Journal.log_event) must match this
        # diary's year; pre-column rows (year None) keep the old
        # range-only behaviour.
        ev_year = ev.get("year")
        if (year and isinstance(ev_year, int)
                and not isinstance(ev_year, bool)
                and ev_year != year):
            continue
        summary["events"].append({
            "kind": ev.get("kind"), "detail": ev.get("detail")})
        if ev.get("kind") in ("citizen_new", "new_arrival"):
            summary["arrivals"] += 1
    # Chronological order (the Journal returns newest-first).
    summary["decisions"].reverse()
    summary["events"].reverse()
    # Threats count as episodes, not journal rows (see
    # _count_threat_episodes): one hold is one threat, however
    # many cycles the daemon journaled for it.
    summary["threats"] = _count_threat_episodes(summary["events"])
    # Diary boundary: diagnostics become observations, repeated
    # identical decisions collapse to one story beat. The distress
    # pairs are kept structured alongside the observation sentence
    # (see the "distress" field above): _finalize_decisions turns
    # the diagnostic into prose and drops the reason, which is the
    # only place the dwarf's name lives.
    for dec in summary["decisions"]:
        if (dec.get("action") or "") in LOG_ACTIONS:
            for name, need in parse_distress_pairs(
                    dec.get("reason") or ""):
                pair = {"name": name, "need": need}
                if pair not in summary["distress"]:
                    summary["distress"].append(pair)
    decisions, observations = _finalize_decisions(
        summary["decisions"])
    summary["decisions"] = decisions
    # R2-31: the observations channel is no longer distress-only.
    # Journal story beats the daemon recorded for this day (a
    # liaison meeting surfaced, a flood detected/cleared, a world
    # announcement captured) join the distress observations, in
    # journal order, deduplicated. Typed bus beats (mood,
    # caravan, invasion, crime, mandate) reach the feed through
    # day_events.story_beats instead — one channel per source,
    # never the same beat told twice.
    for ev in summary["events"]:
        kind = ev.get("kind")
        if kind not in JOURNAL_STORY_BEAT_KINDS:
            continue
        sentence = journal_beat_sentence(kind, ev.get("detail"))
        if sentence and sentence not in observations:
            observations.append(sentence)
    summary["observations"] = observations
    return summary


def _stock_line(start: dict[str, Any], end: dict[str, Any],
                metric: str, label: str) -> str:
    """'Drink: 9 -> 8' (or 'Drink: 9' when only one sample). A
    malformed endpoint (not a dict) or a non-numeric stock value
    reads as no sample for that end, never a raise."""
    start = _as_dict(start)
    end = _as_dict(end)
    s = start.get(metric)
    e = end.get(metric)
    s = s if isinstance(s, (int, float)) and not isinstance(s, bool) \
        else None
    e = e if isinstance(e, (int, float)) and not isinstance(e, bool) \
        else None
    if s is None and e is None:
        return ""
    if s is not None and e is not None and s != e:
        return f"{label}: {int(s)} -> {int(e)}"
    val = e if e is not None else s
    return f"{label}: {int(val)}"


def _stock_crisis_lines(summary: dict[str, Any]) -> list[str]:
    """Stock-crisis sentences (significance, 2026-11-27): a survival
    stock hitting zero, or sitting at zero, is significant even when
    no event record fired — a day like that can never be called
    quiet. Returns the sentences, [] when the stocks are fine.
    The crossing is stated as an interval of the record, never as
    a same-day event: the ledger endpoints (06-20: drink 6 -> 0)
    do not date the crossing — the stock_low event dates the zero
    to 06-21 (tick 192076), and only two drinks are recorded
    06-13 to 06-20. "Ran out today" for a ledger interval is
    wrong; the event-dated form lives in the prompt's event list,
    where the stock_low event itself carries the date."""
    lines = []
    start = _as_dict(summary.get("stocks_start"))
    end = _as_dict(summary.get("stocks_end"))
    for metric, label in (("drink", "drink"), ("food", "food")):
        s = start.get(metric)
        e = end.get(metric)
        # Stocks are numbers (ints or floats — the Store returns
        # floats); a zero value of either type is a zero stock.
        if isinstance(e, (int, float)) and e == 0 \
                and isinstance(s, (int, float)) and s > 0:
            lines.append(f"The last of the {label} ran out during "
                         f"this record ({int(s)} at the start, "
                         "none at the end).")
        elif isinstance(e, (int, float)) and e == 0:
            lines.append(f"There is no {label} left in the fort.")
    return lines


def _ledger_line(summary: dict[str, Any]) -> str:
    """The machine-readable stock record for a day, in the format
    ledger_stocks parses back: 'Drink: 38 -> 37 Food: 32 Wood:
    124 Stone: 0 Citizens: 7.' One builder for the template
    renderer and the AI writer — the two used to disagree (the
    template entries carried the line, the AI entries did not),
    so a rebuild over AI entries had no ledger to read and fell
    back to the Store's single trend sample (04-01's drink 39),
    which lies about a June day. Empty when the summary carries
    no stocks at all."""
    stock_bits = []
    for metric, label in (("drink", "Drink"), ("food", "Food"),
                          ("wood", "Wood"), ("stone", "Stone"),
                          ("population", "Citizens")):
        line = _stock_line(summary.get("stocks_start") or {},
                           summary.get("stocks_end") or {},
                           metric, label)
        if line:
            stock_bits.append(line)
    return " ".join(stock_bits) + "." if stock_bits else ""


def render_entry(summary: dict[str, Any]) -> str:
    """Render the daily summary as a diary entry (markdown body, no
    heading — write_entry adds the heading). Narrative prose in the
    overseer's voice — plain, concrete, dry: the day's story — what
    happened, what was decided, what went wrong, what the dwarves
    did — with the stock numbers kept as a ledger line, not the
    story itself. Every sentence states a recorded fact from the
    summary; nothing is invented. When there is nothing to say
    about a topic, it is not mentioned.

    The decisions are one flowing paragraph, not a list: the
    planner re-decides the same thing every tick, so the summary
    already collapsed repeats to one story beat (a changed outcome
    reads as "I tried again to ..."). A decision's reason and raw
    result never render — the reason is planner rationale, the
    result is tool output; the outcome is only "It worked." /
    "It did not work.", from the recorded ok flag."""
    lines: list[str] = []
    date = summary.get("date_words") or ""
    season = summary.get("season") or ""
    lines.append(f"The {date}, {season}.")
    lines.append("")
    # The ledger: the numbers stay, as a ledger line.
    ledger = _ledger_line(summary)
    if ledger:
        lines.append(ledger)
        lines.append("")
    # The story: what happened, in the order it matters.
    story: list[str] = []
    # Stock crises first — they are the day's weight when they happen.
    story.extend(_stock_crisis_lines(summary))
    # Deaths.
    for death in _as_list(summary.get("deaths")):
        if not isinstance(death, dict):
            continue
        cause = death.get("cause") or "an unknown cause"
        story.append(f"A dwarf died today: {cause}.")
    # Arrivals and threats.
    arrivals = summary.get("arrivals")
    if isinstance(arrivals, int) and arrivals:
        n = arrivals
        story.append(f"{n} new {'dwarf' if n == 1 else 'dwarves'} "
                     f"joined the fort today.")
    if summary.get("threats"):
        story.append("Something hostile came too close today; "
                     "the fort held its breath.")
    # Distress observations (parsed from the planner's diagnostics).
    for obs in _as_list(summary.get("observations")):
        if not isinstance(obs, str):
            continue
        story.append(obs)
    # Decisions, as one flowing paragraph.
    dec_sentences = []
    for dec in _as_list(summary.get("decisions")):
        if not isinstance(dec, dict):
            continue
        phrase = clean_diary_text(
            dec.get("decision") or dec.get("action") or "")
        if not phrase:
            continue
        verb = ("I tried again to" if dec.get("retry")
                else "I decided to")
        sentence = f"{verb} {phrase}."
        if dec.get("ok") is True:
            sentence += " It worked."
        elif dec.get("ok") is False:
            sentence += " It did not work."
        dec_sentences.append(sentence)
    if dec_sentences:
        story.append(" ".join(dec_sentences))
    # Notable fort events only (the allowlist in
    # RENDERABLE_EVENT_KINDS) — daemon operations never render.
    event_lines = []
    for ev in _as_list(summary.get("events")):
        if not isinstance(ev, dict):
            continue
        if ev.get("kind") not in RENDERABLE_EVENT_KINDS:
            continue
        detail = clean_diary_text(ev.get("detail") or "")
        kind = ev.get("kind") or "event"
        if detail:
            event_lines.append(f"{kind}: {detail}")
        else:
            event_lines.append(f"{kind}.")
    story.extend(event_lines)
    # A quiet day says so, plainly — but only when NOTHING
    # significant happened: no deaths, decisions, fort events,
    # arrivals, threats, distress, and no survival stock at zero.
    if story:
        for s in story:
            lines.append(s)
            lines.append("")
    else:
        lines.append("A quiet day. Nothing happened that the "
                     "fort felt the need to record.")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


# ----------------------------------------------------------------------
# diary.md: the source of truth.
# ----------------------------------------------------------------------

def merge_driver_record(summary: dict[str, Any],
                        decisions: list[dict[str, Any]] | None = None,
                        stocks_start: dict[str, Any] | None = None,
                        stocks_end: dict[str, Any] | None = None
                        ) -> dict[str, Any]:
    """Fold an M1 run's own record into a daily summary built from
    the Store + Journal (in place, returned for convenience).

    The daemon's planner loop is paused during M1 runs, so the
    run's decisions are not in the Journal and no trend samples are
    taken for the run's day — without this the entry would say 'a
    quiet day' for a day the model acted on, and show no stocks.
    Driver decisions REPLACE the Journal's for the day (they are
    the authoritative record for this run): the Journal is
    cumulative across playthroughs, so its decisions for the same
    in-game ticks are from earlier reloads of the same date — run
    #17's entry invented a manager appointment and credited the
    brewing to Olon because the Journal still carried run #10's
    decisions. Appending mixed playthroughs; replacing scopes the
    feed to the current run. Driver stocks (parsed from the run's
    start/end snapshots) override the Store samples when given.
    Everything merged is still a recorded fact — the run's log and
    its snapshots — nothing is invented.
    """
    if decisions:
        # Replace, not append: the Journal's decisions for this
        # tick range are from previous playthroughs of the same
        # date (the daemon loop was paused for this run, so the
        # Journal holds nothing from it).
        combined = list(decisions) if isinstance(decisions, list) \
            else []
        # The driver's decisions are raw action records: run them
        # through the same boundary as the Journal's (dedup repeats,
        # split diagnostics) so the entry does not repeat a decision
        # once per tick.
        final, new_obs = _finalize_decisions(combined)
        summary["decisions"] = final
        existing_obs = _as_list(summary.get("observations"))
        summary["observations"] = existing_obs + [
            o for o in new_obs if o not in existing_obs]
    for key, val in (("stocks_start", stocks_start),
                     ("stocks_end", stocks_end)):
        if isinstance(val, dict) and val:
            merged = dict(_as_dict(summary.get(key)))
            for metric, v in val.items():
                if v is not None:
                    merged[metric] = v
            summary[key] = merged
    return summary


def diary_md_path(state_dir: str | Path) -> Path:
    return Path(state_dir) / "diary.md"


def diary_html_path(state_dir: str | Path) -> Path:
    return Path(state_dir) / "diary.html"


def write_entry(state_dir: str | Path,
                summary: dict[str, Any]) -> Path:
    """Append the entry for summary['date'] to diary.md (creating it
    with a header when missing) and regenerate diary.html. Returns
    the diary.md path. An entry for a date already present is
    replaced, not duplicated (re-running a day is idempotent)."""
    return _store_entry(state_dir, summary, render_entry(summary))


def write_ai_body(state_dir: str | Path, summary: dict[str, Any],
                  body: str) -> Path:
    """Append an AI-written entry body for summary['date'] to
    diary.md (same idempotence and HTML regeneration as
    write_entry). The body is the model's prose, already validated
    by write_ai_entry — this stores it, nothing more."""
    return _store_entry(state_dir, summary, body)


# Every diary.md write goes through _store_entry, which is
# read-modify-write (read the whole file, replace or append
# one entry, write it back). Two concurrent writers can
# clobber each other — the async diary worker (LP-18, daemon
# _diary_worker_main) is single-threaded FIFO, but the HTTP
# diary route and the rebuild/retry scripts can still write
# concurrently with it, so all stores serialize here. Markers
# go through write_ai_body -> this function too, so the lock
# covers every diary.md write.
_STORE_LOCK = threading.Lock()


def _store_entry(state_dir: str | Path, summary: dict[str, Any],
                 body: str) -> Path:
    """Store one entry body for summary['date'] in diary.md and
    regenerate diary.html. An entry for a date already present is
    replaced, not duplicated."""
    with _STORE_LOCK:
        return _store_entry_locked(state_dir, summary, body)


def _store_entry_locked(state_dir: str | Path,
                        summary: dict[str, Any],
                        body: str) -> Path:
    md_path = diary_md_path(state_dir)
    fort = summary.get("fort_name") or "the fort"
    heading = f"## {summary['date']} — {summary['date_words']}"
    if md_path.exists():
        text = md_path.read_text()
    else:
        text = (f"# Diary of {fort}\n\n"
                f"One entry per in-game day, written by the fort's "
                f"overseer. Every claim traces to a recorded event, "
                f"decision, or observation in the harness journal "
                f"and state store.\n\n")
    # Replace an existing entry for this date, else append.
    pattern = re.compile(
        r"^## " + re.escape(summary["date"]) + r" — .*$"
        r"(?:\n(?!## ).*)*", re.MULTILINE)
    entry = heading + "\n\n" + body.rstrip() + "\n"
    if pattern.search(text):
        # A lambda replacement (2026-11-27, external review Table 6
        # row 4): the entry body is the replacement string, and a
        # backslash in it made re.sub treat it as a bad escape and
        # raise re.error, losing the day's entry. A callable
        # replacement is used verbatim.
        text = pattern.sub(lambda _: entry.rstrip(), text)
    else:
        if not text.endswith("\n"):
            text += "\n"
        text += "\n" + entry
    text = _sort_entries_chronologically(text)
    md_path.write_text(text)
    render_html(md_path, diary_html_path(state_dir), fort)
    return md_path


def _date_key(date: str) -> tuple[int, int, int]:
    """(year, month, day) ints for a YYYY-MM-DD date string. Dates
    are zero-padded, so a string sort would agree — but parse
    defensively, so a hand-written or gap-marker date that drops
    a zero still sorts by the calendar, not the alphabet."""
    parts = date.split("-")
    try:
        return (int(parts[0]), int(parts[1]), int(parts[2]))
    except (ValueError, IndexError):
        return (0, 0, 0)


def _sort_entries_chronologically(md_text: str) -> str:
    """Re-emit diary.md with the entries in date order, keeping
    the preamble verbatim. The file was append-ordered, so a
    backfilled or retried entry (a later day written before an
    earlier one) landed out of order — and the HTML reader's
    "latest" is the last entry in the file, so it showed 04-05
    when the latest date was 07-07. Sorting on every store keeps
    the file chronological whatever order entries arrive in."""
    idx = md_text.find("## ")
    if idx == -1:
        return md_text
    preamble, rest = md_text[:idx], md_text[idx:]
    entries = parse_entries(rest)
    if len(entries) < 2:
        return md_text
    entries.sort(key=lambda e: _date_key(e["date"]))
    return _emit_entries(preamble, entries)


def _emit_entries(preamble: str,
                  entries: list[dict[str, str]]) -> str:
    """diary.md text from a preamble + parsed entries (in the
    order given — callers sort first). One blank line between
    entries, one trailing newline."""
    out = preamble.rstrip("\n") + "\n\n"
    for e in entries:
        out += (f"## {e['date']} — {e['date_words']}\n\n"
                + e["body"].rstrip("\n") + "\n\n")
    return out.rstrip("\n") + "\n"


def remove_entry(state_dir: str | Path, date: str) -> bool:
    """Delete the entry for `date` from diary.md (and regenerate
    diary.html). Returns True when an entry was removed. Used by
    the rebuild's --drop-dates for entries with no grounding —
    125-03-28 predates the fort's recorded existence, so its
    entry is deleted, not rewritten."""
    md_path = diary_md_path(state_dir)
    if not md_path.exists():
        return False
    text = md_path.read_text()
    idx = text.find("## ")
    if idx == -1:
        return False
    preamble, rest = text[:idx], text[idx:]
    entries = parse_entries(rest)
    kept = [e for e in entries if e["date"] != date]
    if len(kept) == len(entries):
        return False
    kept.sort(key=lambda e: _date_key(e["date"]))
    md_path.write_text(_emit_entries(preamble, kept))
    fort = ""
    m = re.search(r"^# Diary of (.+)$", preamble, re.MULTILINE)
    if m:
        fort = m.group(1).strip()
    render_html(md_path, diary_html_path(state_dir), fort)
    return True


# ----------------------------------------------------------------------
# The AI-written diary: per-dwarf feed + prompt + writer.
#
# The template renderer (render_entry) writes a ledger with short
# sentences — it reads as a list, not a diary entry (Mikey,
# 2026-11-26). The diary must be narrative prose ABOUT THE
# DWARVES. So the entry is written by the model, not by code
# templates: the harness supplies the facts (the feed below) and
# the model writes the story. The feed is curated, not dumped —
# only dwarves with real changes, plus their personal lives — and
# every fact in it traces to a recorded Store/Journal row.
# On model failure the caller logs and skips the day; a template
# list is never silently written instead.
# ----------------------------------------------------------------------


def _dead_uids(store: Any, abs_day_end: int) -> set[int]:
    """Unit ids dead at or before an ABSOLUTE day-end tick (LP-8:
    the per-dwarf feed must be built from the living — a dwarf
    whose last sample predates their death was listed as alive
    days after they died). A death row is the Store's diagnosis,
    recorded only on a real UNIT_DEATH event / journal backfill,
    so a row here means dead, never "maybe". Pre-LP-14 rows carry
    year_ticks (< 403200) instead of absolute ticks; they compare
    as ancient, which is right — those units are long dead. A
    unit with no death row, or a death after the day end, is
    alive for this day. A store without a deaths() method (an
    older test fake) yields no dead — the feed keeps its old
    behaviour rather than crashing."""
    getter = getattr(store, "deaths", None)
    if not callable(getter):
        return set()
    dead: set[int] = set()
    for d in _as_list(getter()):
        if not isinstance(d, dict):
            continue
        tick = d.get("tick")
        uid = d.get("unit_id")
        # Strict int: a bool tick/uid (True == 1) must never
        # mark unit 1 dead, and a str/float tick is not a death
        # time — malformed rows are ignored, never guessed.
        if (type(tick) is int and type(uid) is int
                and tick <= abs_day_end):
            dead.add(uid)
    return dead


def _is_full_sample(sample: dict[str, Any] | None) -> bool:
    """A sample recorded the per-dwarf detail the feed diffs on
    (name, relations, needs). The daemon's poller records lite
    samples — no name, no relations, no needs, wounds mostly
    empty — for cheap frequent polling; those are valid for
    position/job/hunger/thirst, but an empty field in a lite
    sample is "not recorded", not "nothing there". Diffing one
    against a full sample fabricates new-today wounds, deities,
    and needs for every dwarf (observed 2026-11-27: the daemon's
    day-boundary lite sample at tick 100800 made the feed claim
    all seven dwarves gained a god and five were newly wounded,
    when the full run-start sample at 101323 shows the deities
    were pre-existing and only two wounds were new). A dwarf
    with genuinely no relations or needs still has a name, so
    the name is the primary marker; relations/needs are
    belt-and-braces for a record that somehow lost its name."""
    if not isinstance(sample, dict):
        return False
    return bool(sample.get("name")
                or sample.get("relations")
                or sample.get("needs"))


def _feed_samples(store: Any, uid: int, first: int, last: int,
                   year: int = 0
                   ) -> tuple[dict[str, Any] | None,
                              dict[str, Any] | None]:
    """(prev, curr) samples for one dwarf around a day. curr is
    the last FULL sample at or before the day end; prev is the
    last FULL sample before the day start, falling back to the
    earliest FULL sample inside the day (so the first sampled day
    still diffs against the morning's state). Only full samples
    are used: a lite sample (see _is_full_sample) is not a
    baseline — its empty wounds/relations/needs would read as
    "nothing was there" and fabricate new-today changes. When
    no full prev exists, prev is None and the diff yields no
    changes (the dwarf's relations are background, not new).
    (None, None) when the dwarf was never sampled."""
    samples = [s for s in store.unit_history(uid)
               if _is_full_sample(s)]
    curr = None
    prev = None
    for s in samples:
        t = s.get("tick")
        if type(t) is not int:
            continue
        # LP-14 form M: Store ticks are absolute; the day bounds
        # are year-local, so the bound comparisons reduce the tick
        # modulo the year. Ordering between samples stays raw.
        # GLM Tier 1 diary: the modulo alone matches the same day
        # in every year — _tick_in_year keeps only this year's
        # samples (legacy bare ticks fail open).
        if not _tick_in_year(t, year):
            continue
        if year_tick_of(t) <= last and (curr is None or t > curr["tick"]):
            curr = s
        if year_tick_of(t) < first and (prev is None or t > prev["tick"]):
            prev = s
    if curr is None:
        return None, None
    if prev is None:
        for s in samples:
            t = s.get("tick")
            if isinstance(t, int) and _tick_in_year(t, year) \
                    and first <= year_tick_of(t) <= last \
                    and s is not curr:
                if prev is None or t < prev["tick"]:
                    prev = s
    return prev, curr


def open_threads(store: Any, day_start_tick: int,
                 year: int = 0) -> list[dict[str, Any]]:
    """The fort's open threads, derived from the day's samples:
    a wounded dwarf, a stressed dwarf, a dwarf in a strange mood,
    a dwarf with an unmet need, a survival stock at zero. Each
    thread carries how long it has been true (walked back through
    the samples), so the diary can arc a story across days — a
    wound on its third day reads differently from a fresh one. A
    thread closes when its condition clears; nothing is stored, so
    a closed thread simply stops appearing. The current sample is
    the latest at or before the DAY END, not the store's latest
    overall: a rebuild of an old day used to list July's threads
    on an April day (the rebuild cleared threads entirely to dodge
    it — that dropped real threads like Olon's 06-28 distress
    from the feed, audit R4)."""
    first, last = day_range(day_start_tick)
    # LP-8: threads are for the living. A dead dwarf's last
    # sample is their pre-death state — wound, stress and mood
    # threads built from it would keep them "alive" in the feed
    # days after they died. Deaths are absolute ticks (LP-14);
    # the day end is year-local, so the comparison converts.
    dead = _dead_uids(store, year * TICKS_PER_YEAR + last)
    # The store's earliest sample tick, once: _since needs it for
    # the pre-record boundary (a run reaching the first recorded
    # moment with the condition already true predates the record).
    # The method exists on the real Store; the fallback scans the
    # samples (test fakes) and gives the same number.
    earliest_tick: int | None = None
    getter = getattr(store, "earliest_unit_tick", None)
    if callable(getter):
        earliest_tick = getter()
    if earliest_tick is None:
        for _uid in store.unit_ids():
            for _s in store.unit_history(_uid):
                if not isinstance(_s, dict):
                    continue
                _t = _s.get("tick")
                if isinstance(_t, int) and (
                        earliest_tick is None or _t < earliest_tick):
                    earliest_tick = _t
    threads: list[dict[str, Any]] = []
    for uid in store.unit_ids():
        if uid in dead:
            continue
        samples = [s for s in store.unit_history(uid)
                   if isinstance(s, dict)
                   and isinstance(s.get("tick"), int)
                   and _tick_in_year(s["tick"], year)
                   and year_tick_of(s["tick"]) <= last]
        if not samples:
            continue
        curr = samples[-1]
        name = curr.get("name")
        if not name:
            # A lite sample carries no name: resolve it from the
            # citizen's latest full sample at or before the day
            # end (re-check 6, 06-02: the wound thread named only
            # "dwarf 5407" for äs Oslanlumash, whose name the
            # Store has at every full sample — the model then
            # wrote that there is no name for him). Samples are
            # already filtered to tick <= day end, so a name
            # first recorded after the day is never used; a
            # citizen with no full sample ever keeps
            # "dwarf {uid}".
            full_names = [s.get("name") for s in samples
                          if _is_full_sample(s) and s.get("name")]
            name = full_names[-1] if full_names else f"dwarf {uid}"
        # A condition's start: the earliest sample in the current
        # unbroken run of samples where the condition holds.
        # Returns (tick_or_None, first_sighting): the tick is a
        # true run start when the walk broke on a full sample with
        # the condition clear; a first sighting when the walk ran
        # out of samples without breaking (the condition may have
        # started earlier — rendered "(first recorded DATE)", never
        # "(since DATE)"). None when the run reaches the store's
        # first sample with the condition already true there: the
        # start predates the record and no date is honest.
        def _since(pred: Any) -> tuple[int | None, bool]:
            since = None
            broke = False
            for s in reversed(samples):
                if not _is_full_sample(s):
                    # A lite sample records no wounds, needs, or
                    # relations: its empty fields are "not
                    # recorded", not "clear". Skipping it keeps the
                    # run unbroken across the gap — Lòr's 04-02
                    # lite samples (no wound recorded) broke his
                    # wound run and dated it 04-03 instead of
                    # 04-01, contradicting the diary's own 04-01
                    # entry (re-check 2026-11-27). But a lite
                    # sample that SHOWS the condition is positive
                    # evidence it held at that tick: record it as
                    # a sighting and keep walking — an earlier
                    # full sample may push the run further back,
                    # and a full clear sample below it still
                    # breaks the run.
                    if isinstance(s.get("tick"), int) and pred(s):
                        since = s.get("tick")
                    continue
                if pred(s):
                    since = s.get("tick")
                else:
                    broke = True
                    break
            if broke:
                return (since if isinstance(since, int) else None,
                        False)
            # The walk ran out of samples. The start predates the
            # record only when the dwarf's earliest sample IS the
            # store's earliest tick AND shows the condition there
            # (Rakust's wound is already present in the lite
            # sample at tick 100800, the first tick of 04-01 —
            # re-check 3, 2026-11-27). An empty earliest lite
            # sample proves nothing ("not recorded"), and a dwarf
            # whose record starts later (a migrant, first seen
            # 06-13) has a first sighting, not a pre-record start.
            if (earliest_tick is not None and samples
                    and samples[0].get("tick") == earliest_tick
                    and pred(samples[0])):
                return (None, False)
            return (since if isinstance(since, int) else None, True)

        wounds = _as_list(curr.get("wounds"))
        if wounds:
            # Wound dates are first sightings of THIS wound id,
            # never taking-dates and never the start of an earlier
            # healed wound. A wound record's id is stable per wound
            # (dwarves._wound_ids): a new id is a new wound, a
            # missing id is a healed one. The April wounds (id 4)
            # healed by 04-12; the June wounds are id 7, then id
            # 8 — tracking wound *presence* dated the id-8 wound
            # to the id-7 run's start (06-02), and the model then
            # invented 04-01 for it (re-check 5, 06-22). Walk back
            # per id. The date is always a first sighting
            # ("(first recorded DATE)"), never "(since DATE)": a
            # first sighting is not a taking-date — the wound could
            # have been taken any day between the last clear sample
            # and the sighting. A wound present in the store's
            # earliest sample predates the record: no date, and the
            # dwarf line renders "(since before today)".
            since_ticks: list[int] = []
            pre_record = False
            for w in wounds:
                wid = w.get("id") if isinstance(w, dict) else None
                if wid is None:
                    continue
                t, _first = _since(
                    lambda s, wid=wid: any(
                        isinstance(x, dict) and x.get("id") == wid
                        for x in _as_list(s.get("wounds"))))
                if t is None:
                    pre_record = True
                else:
                    since_ticks.append(t)
            if pre_record:
                since = None
                first_sighting = False
            elif since_ticks:
                since = min(since_ticks)
                first_sighting = True
            else:
                since = None
                first_sighting = False
            threads.append({
                "kind": "wounded", "subject": name,
                "unit_id": uid,
                "detail": f"{len(wounds)} wound"
                          f"{'s' if len(wounds) > 1 else ''}",
                "since": date_str(year_tick_of(since), year) if since else None,
                "first_sighting": first_sighting})
        cat = curr.get("stress_category")
        if isinstance(cat, int) and cat != -1 and cat <= 1:
            since, first_sighting = _since(lambda s: isinstance(
                s.get("stress_category"), int)
                and s.get("stress_category") != -1
                and s.get("stress_category") <= 1)
            threads.append({
                "kind": "stressed", "subject": name,
                "unit_id": uid,
                "detail": ("at breaking point" if cat == 0
                           else "highly stressed"),
                "since": date_str(year_tick_of(since), year) if since else None,
                "first_sighting": first_sighting})
        mood = curr.get("mood")
        # LP-8: a minor has no strange mood (see dwarves.is_minor)
        # — the thread is the same bad data as the feed record.
        # curr may be a lite sample with no profession; the
        # latest full sample's profession decides then, so a
        # baby's mood never rides in through the lite shape.
        _full = [s for s in samples if _is_full_sample(s)]
        _minor = is_minor(curr) or bool(
            _full and is_minor(_full[-1]))
        if (type(mood) is int and mood != -1 and not _minor):
            since, first_sighting = _since(
                lambda s: isinstance(s.get("mood"), int)
                and s.get("mood") != -1)
            threads.append({
                "kind": "strange_mood", "subject": name,
                "unit_id": uid,
                "detail": curr.get("mood_name") or "a strange mood",
                "since": date_str(year_tick_of(since), year) if since else None,
                "first_sighting": first_sighting})
        for n in _as_list(curr.get("needs")):
            if not isinstance(n, dict):
                continue
            focus = n.get("focus")
            level = n.get("level")
            if not isinstance(focus, int) or focus >= 0:
                continue
            if isinstance(level, int) and level <= 0:
                continue
            threads.append({
                "kind": "unmet_need", "subject": name,
                "unit_id": uid,
                "detail": f"going without {n.get('need')}",
                "since": None})
            break
    return threads


def _group_counts(dwarves: list[dict[str, Any]]
                  ) -> list[dict[str, Any]]:
    """Pre-computed counts for every condition the feed lists, so
    the diary AI reads the number instead of inferring it from a
    list of names (run 060346: the feed listed six wounded dwarves
    and the AI wrote "every dwarf ... carrying an injury" — six of
    seven is six, not all). Each group carries the count, the
    total, the names in the group, and the names NOT in it — the
    complement is what stops the overgeneralization (Ral is the
    one dwarf not wounded). Groups with count 0 are still listed
    (the validator needs them: "none wounded" is true only when
    the count really is 0); the prompt renders only count > 0."""
    total = len(dwarves)

    def _stressed(rec: dict[str, Any]) -> bool:
        stress = rec.get("stress")
        cat = stress.get("category") if isinstance(stress, dict) \
            else None
        return (isinstance(cat, int) and cat != -1 and cat <= 1)

    def _thirsty(rec: dict[str, Any]) -> bool:
        return any(isinstance(n, dict)
                   and "drink" in (n.get("need") or "")
                   for n in _as_list(rec.get("needs")))

    def _hungry(rec: dict[str, Any]) -> bool:
        return any(isinstance(n, dict)
                   and any(w in (n.get("need") or "")
                           for w in ("eat", "food", "meal"))
                   for n in _as_list(rec.get("needs")))

    groups = [
        ("wounded", "Wounded", "Not wounded",
         lambda r: isinstance(r.get("wounds"), int)
         and r["wounds"] > 0),
        ("idle", "Idle", "Working",
         lambda r: not r.get("job")),
        ("stressed", "Stressed", "Not stressed", _stressed),
        ("mood", "In a mood", "Not in a mood",
         lambda r: r.get("mood") != "none"),
        ("unmet_needs", "Going without something", "Needs met",
         lambda r: bool(_as_list(r.get("needs")))),
        ("thirsty", "Thirsty", "Not thirsty", _thirsty),
        ("hungry", "Hungry", "Not hungry", _hungry),
    ]
    out = []
    for key, label, complement, pred in groups:
        names = [r.get("name") or "" for r in dwarves if pred(r)]
        entry: dict[str, Any] = {
            "key": key, "label": label, "complement": complement,
            "count": len(names), "total": total,
            "names": names,
            "not_names": [r.get("name") or "" for r in dwarves
                          if not pred(r)],
        }
        if key == "wounded":
            # VG-38: the wounded count is wounded CITIZENS; the
            # validator also needs the total wound COUNT — a
            # citizen can carry several wounds, so "two wounds"
            # on one dwarf is a true injury count, not a claim
            # of two wounded dwarves. Sum of the per-dwarf wound
            # counts (the same numbers the prompt shows per
            # dwarf), so the validator checks injury counts
            # against the same ground truth the model was shown.
            entry["wound_total"] = sum(
                r["wounds"] for r in dwarves
                if isinstance(r.get("wounds"), int))
        out.append(entry)
    return out


# The drink threshold the review itself used for Olon's distress
# (thirst counter past ~20000). The lite feed below derives a
# drink need from it — the game's need report is not in lite
# samples, so the counter is the signal.
_THIRST_THRESHOLD = 20000
# A lite record older than this before the day end is not the
# day's record at all (06-02's last sample is 04-02's, 54 days
# back) — the day gets no per-dwarf record. Up to this old, the
# record is used with its date attached, so the model attributes
# it instead of presenting it as today's. The line is a judgment
# call, flagged for the re-review.
_LITE_STALE_TICKS = 10 * TICKS_PER_DAY
# A lite-to-lite stress jump big enough to be a change, not
# noise. The full-sample diff uses a 10,000 threshold for a
# stress-category change; lite samples are the raw counter, and
# their deltas run in the tens/hundreds. Calibrated from the
# year-125 lite data: the routine band is roughly ±100 (Litast
# -30, -30, -6, +10; Cog -30, -30, -55, -10, -4, -42; Zulban
# -90, -45), while real jumps start at +131 (Zulban, 06-12) and
# run to +1034 (Litast, 06-12) and +678 (Olon, 07-05). 150 sits
# between the noise band and the signal: it catches Litast's
# +183/+212/+1034, Cog's +354, Olon's +678, Ral's +194, and
# misses Zulban's borderline +131. A judgment call, like the
# staleness line above — the re-review can move it.
_LITE_STRESS_DELTA = 150


def _day_has_full_samples(store: Any, day_start: int,
                          year: int = 0,
                          dead_uids: set[int] | None = None
                          ) -> bool:
    """True when any LIVING citizen has a full per-dwarf sample inside
    the day starting at day_start. The feed's curr is the last
    full sample at or before the day end; when no full sample
    falls inside the day, curr is an older day's sample and the
    feed's per-dwarf record is stale for this day (04-05: the
    last full samples are 101999, from 04-01; the June/July days:
    the last full is 101999 for the originals, and the migrants
    never had one). LP-8: a dead dwarf's in-day sample does not
    make the day fresh — their record is excluded from the feed,
    so it must not be what marks the feed fresh either.
    ``dead_uids`` is the caller's precomputed dead set for the
    day end (build_diary_feed computes it once); when omitted it
    is derived here from the year and day end."""
    day_end = day_start + TICKS_PER_DAY - 1
    if dead_uids is None:
        dead_uids = _dead_uids(store, year * TICKS_PER_YEAR + day_end)
    for uid in store.unit_ids():
        if uid in dead_uids:
            continue
        for s in store.unit_history(uid):
            if not isinstance(s, dict):
                continue
            tick = s.get("tick")
            if (isinstance(tick, int)
                    and _tick_in_year(tick, year)
                    and day_start <= year_tick_of(tick) <= day_end
                    and _is_full_sample(s)):
                return True
    return False


def _lite_dwarf_feed(store: Any, day_start: int, population: int,
                     year: int, dead_uids: set[int] | None = None):
    """The day's per-dwarf record from LITE samples — the only
    per-dwarf data the June/July days have. For each citizen, the
    latest sample (full or lite) at or before the day end: wounds
    from its wounds list (presence only — the lite sampler's wound
    ids are suspect: at tick 103996 all six wounded dwarves carry
    the identical wound id 4, parts 2, so only the count is used,
    never the id), job from its job column, and a drink need
    derived from its thirst counter (past _THIRST_THRESHOLD).
    Names come from the citizen's last FULL sample; a citizen with
    no full sample ever (the three migrants) has no name and
    appears as "an unnamed migrant" — the prompt names the gap
    instead of inventing one. Returns a dict — records,
    group_counts, record_tick (the latest sample tick used),
    unnamed (citizens in the records with no recorded name),
    sampled (citizens with any sample at or before the day end),
    span_ticks (the spread of the per-citizen latest-sample ticks
    — 0 when every record is from one sample round),
    in_day_sampled / in_day_wounded (citizens whose latest sample
    falls inside the day, and how many of them are wounded) — or
    None when no citizen has any sample at or before the day
    end. Moved here from scripts/rebuild_diary.py (2026-11-27,
    audit R1) so the live paths use the same fallback the rebuild
    does, instead of presenting an older day's full samples as
    today's."""
    day_end = day_start + TICKS_PER_DAY - 1
    records: list[dict] = []
    record_tick = None
    unnamed = 0
    sampled = 0
    in_day_sampled = 0
    in_day_wounded = 0
    latest_ticks: list[int] = []
    # LP-8: dead dwarves are skipped — a lite record is still a
    # per-dwarf record, and a dead dwarf's is stale by the same
    # rule as the full feed's. Derived here when the caller did
    # not pass the set.
    if dead_uids is None:
        dead_uids = _dead_uids(store, year * TICKS_PER_YEAR + day_end)
    for uid in store.unit_ids():
        if uid in dead_uids:
            continue
        samples = store.unit_history(uid)
        latest = None
        prev = None
        for s in samples:
            if not isinstance(s, dict):
                continue
            tick = s.get("tick")
            # LP-14 form M: Store ticks are absolute; the day
            # bounds are year-local, so the bound comparison
            # reduces the tick modulo the year. Ordering between
            # samples stays on the raw absolute ticks.
            # GLM Tier 1 diary: the modulo alone matches the same
            # day in every year — _tick_in_year keeps only this
            # year's samples (legacy bare ticks fail open).
            if (not isinstance(tick, int)
                    or not _tick_in_year(tick, year)
                    or year_tick_of(tick) > day_end):
                continue
            if latest is None or tick > latest["tick"]:
                prev = latest
                latest = s
            elif prev is None or tick > prev["tick"]:
                prev = s
        if latest is None:
            continue
        sampled += 1
        tick = latest.get("tick")
        if isinstance(tick, int):
            latest_ticks.append(tick)
            if (_tick_in_year(tick, year)
                    and day_start <= year_tick_of(tick) <= day_end):
                in_day_sampled += 1
                if latest.get("wounds"):
                    in_day_wounded += 1
        # Names (and the social/traits/emotions taken from the
        # same sample, below) come only from full samples at or
        # before the day end. The unfiltered version took the
        # citizen's last full sample overall — a name first
        # recorded after the day (the migrants', 06-28) would
        # land on an earlier day's feed (same root cause as
        # re-check 6's 06-02 thread: a lite record with no name
        # of its own must resolve against what the record had
        # by then, never against the future).
        full = [s for s in samples
                if _is_full_sample(s)
                and isinstance(s.get("tick"), int)
                and _tick_in_year(s["tick"], year)
                and year_tick_of(s["tick"]) <= day_end]
        name = full[-1].get("name") if full else ""
        if not name:
            unnamed += 1
        rec = dwarf_record(latest, changes=[], related_states={},
                           prev_relations=None)
        rec["name"] = name or "an unnamed migrant"
        rec["profession"] = (full[-1].get("profession") or ""
                             if full else "")
        # LP-8: dwarf_record stripped a minor's mood only when
        # the LATEST sample carried the profession; a lite
        # sample without one let a baby's mood through even
        # though the full sample (just used for name/profession)
        # says baby/child. Strip on that evidence too.
        if full and is_minor(full[-1]):
            rec["mood"] = "none"
        if full:
            # A lite sample carries no social/traits/emotions, so
            # the record takes them from the latest full sample —
            # the same override as name/profession above. Without
            # this the June/July feeds would show every dwarf as
            # friendless and characterless by construction.
            ties, outside = social_ties(full[-1], None, {})
            rec["social"] = ties
            rec["social_outside"] = outside
            rec["traits"] = salient_traits(full[-1])
            rec["emotions"] = recent_emotions(full[-1])
        rec["needs"] = []
        thirst = latest.get("thirst")
        if isinstance(thirst, int) and thirst > _THIRST_THRESHOLD:
            # Derived, not game-reported: the lite sample carries
            # the counter but not the need. Marked by the comment
            # and by the rebuild's log line, not hidden.
            rec["needs"] = [{"need": "drink", "focus": -1,
                             "level": 1}]
        # A stress jump between lite samples is the only per-dwarf
        # change signal the June/July days have (the lite feed
        # carries no needs, relations, or moods, and the wounds
        # flap). The raw counter, rendered qualitatively — never
        # the number, which the model would narrate as a stat.
        # prev is the sample before latest in tick order (None on
        # a first sighting); a missing stress on either side is
        # no signal, not a zero.
        cur_stress = latest.get("stress")
        prev_stress = prev.get("stress") if prev is not None else None
        if isinstance(cur_stress, int) and isinstance(prev_stress, int):
            delta = cur_stress - prev_stress
            if delta >= _LITE_STRESS_DELTA:
                rec["changes"].append({
                    "kind": "stress_rose",
                    "text": "stress rose sharply"})
            elif delta <= -_LITE_STRESS_DELTA:
                rec["changes"].append({
                    "kind": "stress_eased",
                    "text": "stress eased sharply"})
        rec["featured"] = False
        rec["significance"] = 0
        records.append(rec)
        if isinstance(tick, int) and (record_tick is None
                                      or tick > record_tick):
            record_tick = tick
    if not records and unnamed == 0:
        return None
    counts = _group_counts(records)
    for g in counts:
        g["total"] = population
    span = (max(latest_ticks) - min(latest_ticks)
            if latest_ticks else 0)
    return {"records": records, "counts": counts,
            "record_tick": record_tick, "unnamed": unnamed,
            "sampled": sampled, "span_ticks": span,
            "in_day_sampled": in_day_sampled,
            "in_day_wounded": in_day_wounded}


def feed_is_writable(feed: dict[str, Any]) -> tuple[bool, str]:
    """Whether a diary feed is worth writing from (audit R2:
    skip, never write from stale). A feed is writable when it
    carries a fresh per-dwarf record, or a dated lite/partial
    record plus an anchor (decisions, or stocks from a run, a
    fresh collect, or a ledger — never the Store's trend sample,
    which is a single 04-01 sample for every later day), or
    snapshot counts plus an anchor (the rebuild's 04-05 class),
    or decisions/observations plus fresh stocks. A feed with no
    fresh dwarves, no usable lite record, no decisions and only
    trend stocks is refused — the model would invent the day
    from the recent entries. Returns (True, "") or
    (False, reason); the reason always starts "feed too thin"
    so the route's existing contract holds."""
    summary = _as_dict(feed.get("summary"))
    stocks_ok = summary.get("stocks_source") in (
        "run", "fresh", "ledger")
    has_fresh_dwarves = bool(feed.get("feed_fresh")
                             and feed.get("dwarves"))
    has_dated_record = bool(
        feed.get("lite_dwarf_record_date")
        or feed.get("partial_dwarf_record"))
    has_counts = bool(feed.get("group_counts"))
    has_decisions = bool(summary.get("decisions"))
    has_observations = bool(summary.get("observations"))
    if has_fresh_dwarves:
        return True, ""
    if has_dated_record and (has_decisions or stocks_ok):
        return True, ""
    if (feed.get("no_per_dwarf_samples") and has_counts
            and (has_decisions or stocks_ok)):
        return True, ""
    if (has_decisions or has_observations) and stocks_ok:
        return True, ""
    return False, ("feed too thin or stale: no fresh per-dwarf "
                   "record, no usable lite record, no decisions, "
                   "and no fresh stocks")


def feed_gap_detail(feed: dict[str, Any]) -> str:
    """What a refused feed is missing, as one human-readable
    line — the same anchors feed_is_writable judges, named
    individually so a gap marker (or a log line) says which
    ones failed instead of only "too thin". A feed with
    nothing missing reports that; the caller decides whether
    that is a marker or a mistake."""
    summary = _as_dict(feed.get("summary"))
    stocks_ok = summary.get("stocks_source") in (
        "run", "fresh", "ledger")
    missing: list[str] = []
    if not (feed.get("feed_fresh") and feed.get("dwarves")):
        missing.append("no fresh per-dwarf record")
    if not (feed.get("lite_dwarf_record_date")
            or feed.get("partial_dwarf_record")):
        missing.append("no usable lite record")
    if not summary.get("decisions"):
        missing.append("no decisions")
    if not stocks_ok:
        missing.append("no fresh stocks")
    if not missing:
        return "no gap: the feed carries a fresh record"
    return "; ".join(missing)


def write_gap_marker(state_dir: str | Path,
                     summary: dict[str, Any],
                     reason: str) -> Path:
    """Write a dated gap marker for summary['date'] into
    diary.md (and regenerate diary.html). A marker is a record
    of a failure, not a diary entry: it says the day could not
    be written and what was missing, so no reader mistakes it
    for the day's story — LP-8: after a daemon restart/recovery
    the feed goes stale and the day is skipped silently
    (journal.db diary_errors 3696/3698: the store held no
    samples, no decisions, no fresh stocks for those days), so
    a gap the reader can see and date beats silent absence. The
    body starts "GAP — " (the rebuild's marker format:
    scripts/rebuild_diary.py skips GAP bodies instead of
    rewriting them with the AI). A later real entry for the
    same date replaces the marker (the same idempotence as
    write_entry), and a later marker for the same date replaces
    an earlier one. Written via write_ai_body, so it carries no
    ledger line: its summary's stocks are not the day's."""
    body = (f"GAP — no diary entry for this day: {reason}. The "
            f"feed held nothing true to write from, so nothing "
            f"was invented. A later entry for this date replaces "
            f"this marker.")
    return write_ai_body(state_dir, summary, body)


def failure_reason(exc: Exception, stage: str) -> str:
    """A failed diary write as one line for a gap marker: what
    failed and why. ``stage`` is "feed" (the day's feed could
    not be built) or "write" (the feed was built but the entry
    could not be written — the model call failed, or the model
    kept failing validation). Only the exception's first
    non-blank line is used, collapsed to one line and capped —
    a marker names the failure, never a stack trace. An empty
    message falls back to the exception's class name, so the
    marker still names something."""
    text = ""
    for line in str(exc).splitlines():
        if line.strip():
            text = " ".join(line.split())
            break
    text = text or exc.__class__.__name__
    if len(text) > 200:
        text = text[:200]
    if stage == "feed":
        return f"the day's feed could not be built: {text}"
    return f"the diary writer failed: {text}"


def write_failure_marker(state_dir: str | Path,
                         summary: dict[str, Any],
                         reason: str) -> Path | None:
    """Write a dated gap marker for summary['date'] into diary.md
    when the day's diary write failed (feed build or model
    write), naming the failure — the same "GAP — " format as
    write_gap_marker, but the middle sentence says the entry
    could not be written rather than that the feed held nothing
    (the feed may have been fine; the writer is what failed).
    Written via write_ai_body, so it carries no ledger line: a
    marker contributes no move to _last_published_moves, which
    scans back past it the way it scans past flat ledgers.
    Returns the diary.md path, or None when the day already has
    an entry: a real entry is never overwritten by a marker (a
    failure after the entry landed leaves the entry in place),
    and an existing marker already names the first failure —
    the first failure stands, so a day is never marked twice.
    A later successful write replaces the marker (the same
    idempotence as write_entry)."""
    date = summary.get("date") or ""
    if not date:
        return None
    md_path = diary_md_path(state_dir)
    if md_path.exists():
        for e in parse_entries(md_path.read_text()):
            if _date_key(e["date"]) == _date_key(date):
                return None
    body = (f"GAP — no diary entry for this day: {reason}. The "
            f"entry could not be written, so nothing was invented "
            f"to fill the day. A later entry for this date replaces "
            f"this marker.")
    return write_ai_body(state_dir, summary, body)


def last_entry_date(state_dir: str | Path) -> Optional[str]:
    """The latest diary entry date, canonical ``YYYY-MM-DD``, or
    None when diary.md is missing, unreadable, or holds no entry
    with a real DF calendar date. LP-24: the rewind check compares
    this against the fort's current date — a diary whose latest
    entry is past the fort date means the fort was rewound. Only
    calendar-valid dates count (year >= 1, month 1..12, day
    1..28): a hand-written or corrupt heading with a month 13 or
    a day 29 must not trigger a void on a forward run. A
    non-zero-padded heading (``129-4-2``) counts, normalised to
    ``129-04-02``, so the caller's string comparison holds.
    Fail-safe by design: anything unreadable returns None and the
    caller voids nothing.
    """
    md_path = diary_md_path(state_dir)
    if not md_path.exists():
        return None
    try:
        text = md_path.read_text()
    except OSError:
        return None
    best: Optional[tuple[int, int, int]] = None
    for entry in parse_entries(text):
        year, month, day = _date_key(entry["date"])
        if year < 1 or not 1 <= month <= 12 or not 1 <= day <= 28:
            continue
        key = (year, month, day)
        if best is None or key > best:
            best = key
    if best is None:
        return None
    return f"{best[0]}-{best[1]:02d}-{best[2]:02d}"


# The HAL diary writer (hal-diary-writer): the diary entries a
# Muse-agent worker writes through the daemon's /v1/diary/*
# routes, with no provider call anywhere in the path. The daemon
# serves the feed, validates the entry with the SAME validator
# the DeepSeek writer met, and stores it; the worker only ever
# posts prose. These helpers are the shared date / pending /
# shape logic for the routes and the worker CLI — they know
# nothing about providers.
def parse_diary_date(date: Any) -> tuple[int, int, int]:
    """(year, day_start_tick, absolute_day_start) for a diary
    date string ``YYYY-MM-DD``. Strict: the year, month and day
    must be ints on the DF calendar (year >= 1, month 1..12,
    day 1..28 — a month 13 or a day 29 is not a date, and a
    hand-written or corrupt heading must never become a day
    the worker writes to). Raises ValueError otherwise. The
    canonical date is ``f"{year}-{month:02d}-{day:02d}"``."""
    if not isinstance(date, str):
        raise ValueError(f"bad diary date {date!r}: want "
                         "'YYYY-MM-DD'")
    parts = date.split("-")
    try:
        year, month, day = (int(parts[0]), int(parts[1]),
                            int(parts[2]))
    except (ValueError, IndexError):
        raise ValueError(
            f"bad diary date {date!r}: want 'YYYY-MM-DD'") from None
    if len(parts) != 3 or year < 1 \
            or not 1 <= month <= 12 or not 1 <= day <= 28:
        raise ValueError(
            f"bad diary date {date!r}: not a DF calendar date")
    day_start = ((month - 1) * 28 + (day - 1)) * TICKS_PER_DAY
    return year, day_start, year * TICKS_PER_YEAR + day_start


def is_gap_body(body: Any) -> bool:
    """True when a diary entry body is a GAP marker (see
    write_gap_marker), not a real entry. A marker is a record
    of a failure: it may be replaced by a later real entry,
    while a real entry is never overwritten by a marker or by
    another entry through the HAL routes."""
    return isinstance(body, str) \
        and body.strip().startswith("GAP —")


def _diary_entries(state_dir: str | Path) -> list[dict[str, str]]:
    """Parsed diary.md entries, or [] when the file is missing
    or unreadable — fail-open, so a fresh diary simply has no
    entries yet."""
    md_path = diary_md_path(state_dir)
    if not md_path.exists():
        return []
    try:
        return parse_entries(md_path.read_text())
    except OSError:
        return []


def has_real_entry(state_dir: str | Path, date: str) -> bool:
    """True when diary.md already holds a REAL entry for
    ``date`` (a GAP marker does not count)."""
    key = _date_key(date)
    return any(_date_key(e["date"]) == key
               and not is_gap_body(e["body"])
               for e in _diary_entries(state_dir))


def has_gap_marker(state_dir: str | Path, date: str) -> bool:
    """True when diary.md holds only a GAP marker for
    ``date`` (no real entry)."""
    key = _date_key(date)
    return any(_date_key(e["date"]) == key
               and is_gap_body(e["body"])
               for e in _diary_entries(state_dir))


def last_real_entry_date(state_dir: str | Path) -> Optional[str]:
    """The latest REAL diary entry date, canonical
    ``YYYY-MM-DD``, or None when the diary holds no real entry
    with a calendar-valid date. GAP markers never count: the
    last real entry is the line the pending days are measured
    from, and a run of GAPs after it is still owed."""
    best: Optional[tuple[int, int, int]] = None
    for entry in _diary_entries(state_dir):
        if is_gap_body(entry["body"]):
            continue
        year, month, day = _date_key(entry["date"])
        if year < 1 or not 1 <= month <= 12 or not 1 <= day <= 28:
            continue
        key = (year, month, day)
        if best is None or key > best:
            best = key
    if best is None:
        return None
    return f"{best[0]}-{best[1]:02d}-{best[2]:02d}"


def pending_diary_days(store: Any, state_dir: str | Path,
                       now_tick: int | None) -> list[dict[str, Any]]:
    """The diary days the HAL worker owes, oldest first. A day
    is pending when it has ENDED (its absolute day start is
    before the current day's), it is after the last REAL diary
    entry, and it falls inside the Store's sampled range (the
    first sampled day through now). A GAP marker does not
    clear a day — a later real entry may still replace it —
    so GAP days stay pending with ``has_gap_marker`` set.

    The bound is deliberate (STATE.md Q3): days before the
    first sampled day have no feed data — the rebuild is the
    tool for those — and days before the last real entry are
    history, already written or GAPped by an earlier attempt
    and left alone. An empty list means nothing is owed: no
    samples yet, or the diary is current. ``now_tick`` is the
    Store's latest sampled tick (absolute); None means the
    Store has never sampled, so nothing is owed."""
    if not isinstance(now_tick, int) or isinstance(now_tick, bool):
        return []
    current_start = (now_tick // TICKS_PER_DAY) * TICKS_PER_DAY
    getter = getattr(store, "earliest_unit_tick", None)
    earliest = getter() if callable(getter) else None
    if not isinstance(earliest, int) \
            or isinstance(earliest, bool):
        return []
    first_start = (earliest // TICKS_PER_DAY) * TICKS_PER_DAY
    start = first_start
    last_real = last_real_entry_date(state_dir)
    if last_real is not None:
        _y, _d, last_abs = parse_diary_date(last_real)
        start = max(start, last_abs + TICKS_PER_DAY)
    days: list[dict[str, Any]] = []
    tick = start
    while tick < current_start:
        year = tick // TICKS_PER_YEAR
        day_start = tick % TICKS_PER_YEAR
        date = date_str(day_start, year)
        days.append({
            "date": date,
            "day_start_tick": day_start,
            "year": year,
            "absolute_day_start": tick,
            "has_gap_marker": has_gap_marker(state_dir, date),
        })
        tick += TICKS_PER_DAY
    return days


def validate_hal_entry_body(body: Any) -> tuple[str, str]:
    """(canonical date, entry text) for a HAL diary entry POST
    body. Shape only — the daemon's validator is authoritative
    on the prose. Raises ValueError on a non-dict body, an
    unparseable date, or a missing/empty body (the malformed-
    input table in tests/test_hal_diary.py pins the messages)."""
    if not isinstance(body, dict):
        raise ValueError(
            "diary entry body must be a JSON object")
    raw_date = body.get("date")
    try:
        year, month, day = _date_key(raw_date) \
            if isinstance(raw_date, str) else (0, 0, 0)
        if year < 1 or not 1 <= month <= 12 or not 1 <= day <= 28:
            raise ValueError("not a DF calendar date")
    except ValueError:
        raise ValueError(
            f"bad diary entry date {raw_date!r}: want "
            "'YYYY-MM-DD'") from None
    date = f"{year}-{month:02d}-{day:02d}"
    text = body.get("body")
    if not isinstance(text, str) or not text.strip():
        raise ValueError(
            "bad diary entry body: want non-empty text")
    return date, text


def validate_hal_gap_body(body: Any) -> tuple[str, str]:
    """(canonical date, reason) for a HAL diary GAP POST body.
    Shape only: the date must parse and the reason must be
    non-empty text, capped at 200 chars (the same cap
    failure_reason applies — a marker names the failure,
    never a stack trace). Raises ValueError otherwise."""
    if not isinstance(body, dict):
        raise ValueError(
            "diary gap body must be a JSON object")
    raw_date = body.get("date")
    try:
        year, month, day = _date_key(raw_date) \
            if isinstance(raw_date, str) else (0, 0, 0)
        if year < 1 or not 1 <= month <= 12 or not 1 <= day <= 28:
            raise ValueError("not a DF calendar date")
    except ValueError:
        raise ValueError(
            f"bad diary gap date {raw_date!r}: want "
            "'YYYY-MM-DD'") from None
    date = f"{year}-{month:02d}-{day:02d}"
    reason = body.get("reason")
    if not isinstance(reason, str) or not reason.strip():
        raise ValueError(
            "bad diary gap reason: want non-empty text")
    reason = " ".join(reason.split())
    if len(reason) > 200:
        reason = reason[:200]
    return date, reason


def void_entries_after(state_dir: str | Path, date: str,
                       reason: str) -> list[str]:
    """Void every diary entry dated after ``date`` (the fort was
    rewound to ``date``: entries past it describe a timeline
    that no longer exists) and note the voiding in the diary's
    preamble, so the reader sees why the diary ends at
    ``date``. Returns the voided dates, in file order. The
    entry FOR ``date`` itself is kept — the rewind restores
    that day's save, so its entry still describes the day.
    Re-running a date the daemon reaches again overwrites its
    old entry (write_entry replaces by date), never duplicates
    it. Raises ValueError on a malformed ``date`` — voiding on
    a garbage date would delete the diary. A missing diary.md
    voids nothing. Idempotent: a second call finds nothing to
    void and adds no second note."""
    if _date_key(date) == (0, 0, 0):
        raise ValueError(f"void_entries_after: bad date {date!r}")
    md_path = diary_md_path(state_dir)
    if not md_path.exists():
        return []
    text = md_path.read_text()
    idx = text.find("## ")
    if idx == -1:
        return []
    preamble, rest = text[:idx], text[idx:]
    entries = parse_entries(rest)
    kept = [e for e in entries
            if _date_key(e["date"]) <= _date_key(date)]
    voided = [e["date"] for e in entries
              if _date_key(e["date"]) > _date_key(date)]
    if not voided:
        return []
    note = (f"> Note: entries after {date} were voided — "
            f"{reason}.\n")
    if "entries after " + date + " were voided" not in preamble:
        preamble = preamble.rstrip("\n") + "\n\n" + note
    md_path.write_text(_emit_entries(preamble, kept))
    fort = ""
    m = re.search(r"^# Diary of (.+)$", preamble, re.MULTILINE)
    if m:
        fort = m.group(1).strip()
    render_html(md_path, diary_html_path(state_dir), fort)
    return voided


def apply_snapshot_counts(feed: dict[str, Any],
                          end: dict[str, Any]) -> bool:
    """Override a stale feed's wounded/idle counts with the run
    snapshots' own counts (rebuild-only: the live paths have no
    run logs to read them from). The snapshots are the day's own
    data — the Population lines the run recorded — so they win
    over lite counts and over a feed whose counts were already
    cleared. Only wounded/idle are overridden, with names
    cleared (their states are not the day's); the other groups
    (stressed/mood/needs from the stale day) are dropped, they
    have no record here. Returns True when the counts changed.
    A from-scratch group (feed counts already cleared) gets its
    label/complement from _group_counts' table."""
    labels = {"wounded": ("Wounded", "Not wounded"),
              "idle": ("Idle", "Working")}
    end = _as_dict(end)
    existing = {g["key"]: g for g in _as_list(feed.get("group_counts"))
                if isinstance(g, dict)}
    new_counts = []
    changed = False
    for key in ("wounded", "idle"):
        if key not in end:
            continue
        old = existing.get(key)
        label, complement = labels[key]
        if old is None:
            changed = True
        else:
            label, complement = old["label"], old["complement"]
            if (old.get("count") != end[key]
                    or old.get("total") != end.get("population")):
                changed = True
        new_counts.append({
            "key": key, "label": label, "complement": complement,
            "count": end[key], "total": end.get("population"),
            "names": [], "not_names": []})
    if changed:
        feed["group_counts"] = new_counts
        feed["dwarves"] = []
        feed["no_per_dwarf_samples"] = True
    return changed


def _reconcile_stock_alerts(
        summary: dict[str, Any],
        alerts: list[dict[str, Any]] | None,
        ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(kept, dropped) stock alerts, reconciled against the day's
    ledger. A "ran out" alert (units 0) and a non-zero ledger end
    for the same stock cannot both be true of the day — LP-8,
    129-05-18: the stock_low food event at tick 155058 said 0
    while the ledger said food 17, and the prompt handed the
    model both, so the entry wrote "holds seventeen units of
    food, though the last of it ran out". The ledger is the day's
    measurement; the alert is dropped and the drop recorded, so
    only one claim survives. A "running low" alert (units > 0)
    is kept: an intraday dip the stock later recovered from is
    not a contradiction. An alert the ledger has no end value
    for is kept — no ground truth, no call. Malformed alerts
    (not a dict, no stock kind, non-int units) are dropped and
    recorded, never rendered: the prompt must not show a stock
    claim with no stock in it."""
    end = _as_dict(summary.get("stocks_end"))
    kept: list[dict[str, Any]] = []
    dropped: list[dict[str, Any]] = []
    for alert in _as_list(alerts):
        if not isinstance(alert, dict):
            dropped.append({"alert": alert,
                            "reason": "malformed alert"})
            continue
        kind = alert.get("kind")
        units = alert.get("units")
        if kind not in ("drink", "food", "wood", "stone") \
                or isinstance(units, bool) \
                or not isinstance(units, int):
            dropped.append({"kind": kind, "alert_units": units,
                            "reason": "malformed alert"})
            continue
        ledger_end = end.get(kind)
        # The Store returns ints or floats for stocks; a float
        # end of 17.0 contradicts a zero alert exactly as an int
        # 17 does. (bool is not a stock count.)
        if units == 0 and isinstance(ledger_end, (int, float)) \
                and not isinstance(ledger_end, bool) \
                and ledger_end > 0:
            dropped.append({"kind": kind, "alert_units": 0,
                            "ledger_end": ledger_end,
                            "reason": "ledger contradicts alert"})
            continue
        kept.append(alert)
    return kept, dropped


def build_diary_feed(store: Any, journal: Any,
                     day_start_tick: int,
                     fort_name: str = "",
                     year: int = 0,
                     fort_save_dir: str = "",
                     state_dir: str | Path | None = None,
                     population: int | None = None,
                     watch_log_path: str | Path | None = None,
                     run_logs_dir: str | Path | None = None,
                     ) -> dict[str, Any]:
    """The feed for the AI diary writer: the day's ledger
    (build_daily_summary) + one structured record per dwarf who
    changed (diffed against their previous sample, with their
    relations' current state) + the last few entries for
    continuity + the open threads. Curated, not dumped: stable
    dwarves get a line or nothing; the featured dwarves (a real
    change, or named in a death) lead. ``fort_save_dir`` is the
    loaded save-dir name the feed is built for — deaths
    attributed to another fort are excluded from the summary
    (see build_daily_summary); '' means unknown, year filter
    only."""
    summary = build_daily_summary(store, journal, day_start_tick,
                                  fort_name, year, fort_save_dir)
    # Day-window re-reporting (334-01-09, S2): the trend ledger
    # spans two days' samples, so a move first observed in the
    # gap is reported on both days. Flatten it against the most
    # recent move the diary already published — the day is flat
    # when its ledger repeats that move. The first telling keeps
    # the move (no earlier published move, no flatten).
    _flatten_duplicate_ledger(
        summary,
        _last_published_moves(state_dir, summary.get("date") or ""))
    first, last = day_range(day_start_tick)
    # LP-8: the feed is built from the living. A dwarf dead at or
    # before this day's end is excluded from every per-dwarf
    # record below — their last sample is pre-death state, and
    # presenting it as today's listed them as alive days after
    # they died. Their death itself still reaches the entry
    # through summary["deaths"] (named below) and the threads.
    # Deaths are absolute ticks (LP-14); the day bounds are
    # year-local, so the set is computed on the absolute day end.
    dead = _dead_uids(store, year * TICKS_PER_YEAR + last)
    # The day's events, from the daemon's bus event log
    # (day_events) plus the raw DFHack watch log, which is the
    # fuller completion source (the bus misses CustomReaction and
    # the still's ConstructBuilding, and its day-start baseline
    # rows are not completions). The watch log lives in the repo
    # (third_party/df_47_05/dfh-events.jsonl); the caller passes
    # it. None means bus-only (the offline tests, which must not
    # read a live game file) — never auto-resolved here, so a
    # test feed stays hermetic.
    events_path = None
    if state_dir is not None:
        events_path = Path(state_dir) / "events.jsonl"
    else:
        jpath = getattr(journal, "path", None)
        if jpath:
            events_path = Path(jpath).parent / "events.jsonl"
    resolved_watch: Path | None = None
    if watch_log_path is not None:
        resolved_watch = Path(watch_log_path)
    store_names: dict[int, str] = {}
    for _uid in store.unit_ids():
        # Day-bounded (LP-8): only full samples at or before the
        # day end — a name first recorded AFTER the day must not
        # name anything on that day (DIARY.md, Names). The
        # unfiltered version named a death from a sample recorded
        # the next day.
        _full = [s for s in store.unit_history(_uid)
                 if _is_full_sample(s)
                 and isinstance(s.get("tick"), int)
                 and _tick_in_year(s["tick"], year)
                 and year_tick_of(s["tick"]) <= last]
        if _full and _full[-1].get("name"):
            store_names[_uid] = _full[-1]["name"]
    # VG-41: the journal's durable refutations, read BEFORE
    # the day's events — the rewind-clear wipes the Store
    # samples the VG-40 gate relied on, but journal.db is
    # append-only and is never rewound, so a refutation
    # established when the evidence existed (Logem 5073
    # @52243087, journal rows 8792/8793) survives. The map is
    # passed to the reader (which refutes on either source)
    # and reused below to dedupe the journaling: a refutation
    # the journal already holds is never written again.
    journal_refuted = journal_refuted_deaths(journal)
    events = read_day_events(events_path, year, first, store_names,
                             watch_log_path=resolved_watch,
                             store=store,
                             journal_refuted=journal_refuted)
    # The workshop map (run logs, not the journal — the journal
    # mixes forts and lacks the main fort's 04-01 still build):
    # pos -> {id, kind}, so a completion's position becomes a
    # name in the prompt. A missing dir is an empty map; the
    # phrases fall back to the vague-but-true forms. The Store's
    # building history (R3-P1-1) is the first source now: the run
    # logs only ever saw M1-driver builds, so a workshop the live
    # loop built never appeared in the map and its completions
    # read \"a workshop job\". The history is day-bounded (the
    # feed's day, in absolute ticks), so a demolished workshop
    # still names its own day and a later build is excluded. The
    # run-log map stays as the fallback for pre-history builds
    # (the 04-01 still predates the Store recording buildings);
    # the Store wins a position both claim.
    day_start_abs = year * TICKS_PER_YEAR + first
    day_end_abs = year * TICKS_PER_YEAR + last
    store_workshops = workshop_map_from_store(
        store, day_start_abs, day_end_abs)
    workshops = {**read_workshop_map(run_logs_dir),
                 **store_workshops}
    feed_workshops = [
        {"pos": list(pos), "id": w["id"], "kind": w["kind"]}
        for pos, w in sorted(workshops.items())]
    # Deaths, named: the Store's death diagnosis carries the cause
    # but no name; the event log carries the name but no cause.
    # Join them here (the harness joins, never the model), so the
    # prompt renders one death line with both — and the events
    # section can skip deaths the summary already names.
    deaths = [d for d in _as_list(summary.get("deaths"))
              if isinstance(d, dict)]
    for d in deaths:
        uid = d.get("unit_id")
        if isinstance(uid, int) and uid in store_names:
            d["name"] = store_names[uid]
    featured_ids: set[int] = set()
    for d in deaths:
        if isinstance(d.get("unit_id"), int):
            featured_ids.add(d["unit_id"])
    dwarves: list[dict[str, Any]] = []
    for uid in store.unit_ids():
        if uid in dead:
            continue
        prev, curr = _feed_samples(store, uid, first, last, year)
        if curr is None:
            continue
        # LP-8: curr is the last full sample at or before the
        # day end — however old. A dwarf with no sample inside
        # the day was not observed that day (dead without a
        # death row yet, departed, or simply unsampled): listing
        # their old record as today's presented them alive with
        # today's mood/wounds. They are excluded here and count
        # toward unnamed_citizens below (pop - len(dwarves));
        # when NO dwarf has an in-day sample the lite/stale
        # fallback below still dates the record honestly.
        if not (first <= year_tick_of(curr["tick"]) <= last):
            continue
        changes = diff_unit_samples(prev, curr)
        related: dict[int, dict[str, Any]] = {}
        for r in _as_list(curr.get("relations")):
            if not isinstance(r, dict):
                continue
            ruid = r.get("unit_id")
            if isinstance(ruid, int) and r.get("in_fort"):
                if ruid in dead:
                    continue
                # Only full samples: a lite latest would make the
                # diff report every deity as "lost" and mark the
                # dwarf changed when they did not (same bug as
                # _feed_samples — a lite sample is not a baseline).
                # Day-bounded (LP-8): only samples at or before
                # the day end — the unfiltered version carried a
                # relation's mood from the NEXT day into this
                # day's feed (a "fey" mood first recorded after
                # the day end).
                rsamples = [s for s in store.unit_history(ruid)
                            if _is_full_sample(s)
                            and isinstance(s.get("tick"), int)
                            and _tick_in_year(s["tick"], year)
                            and year_tick_of(s["tick"]) <= last]
                if rsamples and first <= year_tick_of(
                        rsamples[-1]["tick"]) <= last:
                    # Day-bounded AND in-day: a relation last
                    # sampled days ago carries no current mood/
                    # stress for today (same stale-record rule
                    # as the dwarf's own curr above).
                    latest = rsamples[-1]
                    prev_r = rsamples[-2] \
                        if len(rsamples) > 1 else None
                    # LP-8: a minor relation has no mood — the
                    # same strip as the dwarf's own record, so a
                    # baby's mood never rides in as "how that
                    # person is doing".
                    rel_mood = ("none" if is_minor(latest)
                                else latest.get("mood_name"))
                    related[ruid] = {
                        "mood_name": rel_mood,
                        "stress_category":
                            latest.get("stress_category"),
                        "changed": bool(diff_unit_samples(
                            prev_r, latest)),
                    }
        rec = dwarf_record(curr, changes, related,
                           prev_relations=(
                               prev.get("relations")
                               if prev else None),
                           prev_social=(
                               prev.get("social")
                               if prev else None))
        rec["featured"] = (
            rec["significance"] >= FEATURE_THRESHOLD
            or uid in featured_ids)
        dwarves.append(rec)
    dwarves.sort(key=lambda r: (not r["featured"],
                                -r["significance"],
                                r["name"]))
    counts = _group_counts(dwarves)
    # Stocks provenance: build_daily_summary reads the Store's
    # trend samples — a single 04-01 sample for every later day —
    # so unless a caller merged fresher stocks in (the retry
    # route's driver stocks, the rebuild's run/ledger stocks),
    # these are the trend's, not today's. feed_is_writable uses
    # this to refuse a feed whose only anchor is a stale trend.
    summary.setdefault("stocks_source", "trend")
    # Staleness (audit R1): the per-dwarf record above is the last
    # FULL sample at or before the day end, however old. When no
    # full sample falls inside the day, that record is an older
    # day's — presenting it as today's wrote 04-01's numbers into
    # the 04-05 entry. Fall back to the lite record (dated) or to
    # no per-dwarf record at all, exactly as the rebuild used to
    # do on its own; the live paths now get the same treatment.
    # feed_fresh is False whenever the day has no full samples,
    # even when a lite record covers it — the prompt dates the
    # record either way.
    feed: dict[str, Any] = {"summary": summary, "dwarves": dwarves,
                            "group_counts": counts,
                            "feed_fresh": True,
                            "workshops": feed_workshops}
    pop_end = _as_dict(summary.get("stocks_end")).get("population")
    if isinstance(population, int):
        # The rebuild passes the merged summary's population: the
        # ledger/run stocks know the true headcount (10 on 06-02),
        # while the trend sample says 7 for a June day.
        pop = population
    else:
        pop = pop_end if isinstance(pop_end, int) else 0
    sampled_uids = 0
    for uid in store.unit_ids():
        if uid in dead:
            continue
        # In-day and in-year only: any sample at or before the
        # day end (the old rule, year-blind) counted every
        # citizen ever sampled — departed and long-gone dwarves
        # inflated the population and fabricated unnamed
        # citizens. A citizen observed inside the day is the
        # only sampled evidence for that day's headcount.
        if any(isinstance(s, dict)
               and type(s.get("tick")) is int
               and _tick_in_year(s["tick"], year)
               and first <= year_tick_of(s["tick"]) <= last
               for s in store.unit_history(uid)):
            sampled_uids += 1
    pop = max(pop, sampled_uids)
    feed["population"] = pop
    record_tick: int | None = None
    if _day_has_full_samples(store, first, year, dead):
        # Citizens with no full sample ever (the migrants) are
        # missing from the dwarves list: name the gap instead of
        # letting the counts pretend the fort is smaller.
        missing = max(0, pop - len(dwarves))
        if missing:
            feed["unnamed_citizens"] = missing
            for g in counts:
                g["total"] = pop
    else:
        feed["feed_fresh"] = False
        lite = _lite_dwarf_feed(store, first, pop, year, dead)
        if lite is None:
            feed["dwarves"] = []
            feed["group_counts"] = []
            feed["no_per_dwarf_samples"] = True
        else:
            record_tick = lite["record_tick"]
            rec_date = (date_str(year_tick_of(record_tick), year)
                        if isinstance(record_tick, int) else None)
            no_record = pop - lite["sampled"]
            unnamed = lite["unnamed"] + max(0, no_record)
            if lite["span_ticks"] > _LITE_STALE_TICKS:
                # Partial record: the per-citizen latest samples
                # span weeks (06-02: two dwarves sampled today,
                # the rest from 04-03). No single date owns the
                # record, so no count is attributable to the day
                # — clear it, and name the partial poll instead
                # of hiding it.
                feed["dwarves"] = []
                feed["group_counts"] = []
                feed["no_per_dwarf_samples"] = True
                feed["last_dwarf_record_date"] = date_str(
                    year_tick_of(record_tick - lite["span_ticks"]), year)
                feed["partial_dwarf_record"] = {
                    "sampled": lite["in_day_sampled"],
                    "wounded": lite["in_day_wounded"]}
                if unnamed:
                    feed["unnamed_citizens"] = unnamed
            elif isinstance(record_tick, int) \
                    and last - year_tick_of(record_tick) > _LITE_STALE_TICKS:
                feed["dwarves"] = []
                feed["group_counts"] = []
                feed["no_per_dwarf_samples"] = True
                feed["last_dwarf_record_date"] = rec_date
                if unnamed:
                    feed["unnamed_citizens"] = unnamed
            else:
                feed["dwarves"] = lite["records"]
                feed["group_counts"] = lite["counts"]
                if unnamed:
                    feed["unnamed_citizens"] = unnamed
                if rec_date != summary.get("date"):
                    feed["lite_dwarf_record_date"] = rec_date
    # The day's new-wound total (M1 end diary, 337-04-08): eight
    # wound_new diffs, one per dwarf, summed to the 8 the model
    # wrote — checked against the all-time 31 because the feed
    # carried no day-scoped wound number. Full-sample path only:
    # lite samples carry no wound ids, so a lite day has no
    # day-scoped wound truth to offer, and the key stays absent
    # (a day-marked claim then goes unverified, never guessed).
    if feed.get("feed_fresh"):
        feed["wounds_new_today"] = sum(
            c["count"]
            for r in _as_list(feed.get("dwarves"))
            if isinstance(r, dict)
            for c in _as_list(r.get("changes"))
            if isinstance(c, dict)
            and c.get("kind") == "wound_new"
            and isinstance(c.get("count"), int))
    feed["events"] = events
    # The next day's completions, for the stock-interval check
    # only (live 336-05-13, diary_error 5532/5533): the ledger's
    # end is the last sample at or before the NEXT day's end, so
    # a move the ledger reports for this day can be produced by
    # a completion on the next day — drink rose 93 -> 103 on
    # 336-05-13's ledger while the only brew (CustomReaction,
    # tick 150511) completed on 336-05-14, and the day-exact
    # completions held no brewing, so the validator rejected a
    # true rise twice. _check_stock_intervals counts these
    # alongside the day's own; the prompt never renders them
    # (diary_prompt reads events["completions"] only), so the
    # model still narrates this day only, and no other feed
    # reader touches this key.
    next_first = first + TICKS_PER_DAY
    next_year = year
    if next_first >= TICKS_PER_YEAR:
        next_first -= TICKS_PER_YEAR
        next_year += 1
    next_events = read_day_events(
        events_path, next_year, next_first, store_names,
        watch_log_path=resolved_watch, store=store,
        journal_refuted=journal_refuted)
    feed["events"]["completions_next_day"] = (
        next_events.get("completions") or [])
    # VG-40: deaths the feed gate refuted (a unit_death bus event
    # for a unit with a Store sample after the death tick — the
    # LP-25 false death reached the writer through this events
    # section as "Died: ... died today (the record does not give
    # the cause)" while the Store deaths table was already gated).
    # VG-41: the gate also refutes on the journal's durable
    # death_refuted records, since the rewind-clear wipes the
    # Store samples. The refusals are journaled as death_refuted
    # events and recorded on the feed — never silently dropped —
    # and the false deaths never reach the prompt. DEDUPED: a
    # refutation the journal already holds for (unit_id,
    # death_tick) is NOT written again — a rebuild of the same
    # day must not grow journal.db by one row per build. A
    # refuted unit is NOT marked dead anywhere, so a later
    # genuine death still lands.
    refuted = _as_list(events.get("deaths_refuted"))
    if refuted:
        feed["deaths_refuted"] = refuted
        for r in refuted:
            if not isinstance(r, dict):
                continue
            uid = r.get("unit_id")
            dtick = r.get("death_tick")
            stick = r.get("sample_tick")
            if (type(uid) is int and type(dtick) is int
                    and type(stick) is int
                    and (uid, dtick) not in journal_refuted):
                journal_refuted_death(
                    journal, RefutedDeath(uid, dtick, stick))
    # LP-8: reconcile the stock alerts against the ledger before
    # anything renders them — a "ran out" alert the ledger
    # contradicts must not reach the prompt (129-05-18). The
    # drops are recorded on the feed, not hidden: a rebuild can
    # see what was held back and why.
    _kept, _dropped = _reconcile_stock_alerts(
        summary, events.get("stock_alerts"))
    feed["events"]["stock_alerts"] = _kept
    if _dropped:
        feed["dropped_stock_alerts"] = _dropped
        # A dropped alert may have been the day's only event:
        # has_events must not claim an event record the prompt
        # then renders empty.
        _ev = feed["events"]
        _ev["has_events"] = bool(
            _ev.get("reports") or _ev.get("weather")
            or _ev.get("completions") or _ev.get("cancellations")
            or _ev.get("arrivals") or _ev.get("departures")
            or _ev.get("deaths") or _ev.get("pet_deaths")
            or _ev.get("distress")
            or _ev.get("stock_alerts") or _ev.get("threats")
            or _ev.get("story_beats"))
    # Source coverage (P0-2): the feed states which sources were
    # live for the day. The events part (bus + watch log) comes
    # from read_day_events; the samples part is measured here from
    # the Store: how many full/lite samples fall in the day, and
    # the latest sample at or before the day end. Six of the seven
    # bar-failing days have no sample in the day at all, so the
    # "latest" fact is what the prompt can honestly draw on.
    full_in_day = lite_in_day = 0
    latest_tick: int | None = None
    for _uid in store.unit_ids():
        for s in store.unit_history(_uid):
            if not isinstance(s, dict):
                continue
            t = s.get("tick")
            if not isinstance(t, int):
                continue
            if first <= year_tick_of(t) <= last:
                if _is_full_sample(s):
                    full_in_day += 1
                else:
                    lite_in_day += 1
            if year_tick_of(t) <= last and (latest_tick is None or t > latest_tick):
                latest_tick = t
    feed["coverage"] = {
        **_as_dict(events.get("coverage")),
        "day_start_tick": first,
        "samples": {
            "full_in_day": full_in_day,
            "lite_in_day": lite_in_day,
            "latest_tick": latest_tick,
            "latest_date": (date_str(year_tick_of(latest_tick), year)
                            if isinstance(latest_tick, int) else None),
        },
    }
    # Per-dwarf "did": what each dwarf actually did today, from
    # the day's job completions — the per-dwarf section is what a
    # dwarf DID and what happened TO them, not their stat line.
    # Routine jobs (drink/eat/sleep) ride as counts; non-routine
    # jobs name the work. A dwarf with no completions gets none.
    for rec in feed["dwarves"]:
        uid = rec.get("unit_id")
        did = [{"job": c.get("job"), "count": c.get("count"),
                "routine": c.get("routine"), "pos": c.get("pos")}
               for c in _as_list(events.get("completions"))
               if isinstance(c, dict)
               and c.get("worker_id") == uid]
        if did:
            rec["did"] = did
    # Migrant names (audit 2026-11-27): the Store's lite samples
    # never recorded the migrants' names, but the event log's
    # citizen_new events do (Cog Letmossazir, Litast Aknònul,
    # Zasit Bistöklòr). Resolve them here so no entry calls them
    # unnamed: records named "an unnamed migrant" take the name,
    # and citizens missing from the dwarves list entirely (no full
    # sample ever) are named with their first-recorded date.
    known = _as_dict(events.get("known_names"))
    if known:
        for rec in feed["dwarves"]:
            uid = rec.get("unit_id")
            if (rec.get("name") == "an unnamed migrant"
                    and isinstance(uid, int) and uid in known):
                # The name is a detection, not an arrival: the
                # migrants' names were first recorded at tick
                # 201600 (07-01) though they arrived 06-02/06-03.
                # A feed for an earlier day must not use a name
                # the record did not have yet — the day's feed
                # keeps them unnamed, as the record had them.
                entry = known[uid]
                if not isinstance(entry, dict):
                    continue
                first_seen = entry.get("first_seen_tick")
                if (not isinstance(first_seen, int)
                        or first_seen > day_start_tick):
                    continue
                rec["name"] = entry.get("name") or rec["name"]
                if entry.get("profession"):
                    rec["profession"] = entry["profession"]
                if feed.get("unnamed_citizens"):
                    feed["unnamed_citizens"] -= 1
        present = {r.get("unit_id") for r in feed["dwarves"]}
        named_missing = []
        for uid in store.unit_ids():
            if uid in present or uid not in known or uid in dead:
                continue
            samples = store.unit_history(uid)
            if any(isinstance(s, dict) and _is_full_sample(s)
                   for s in samples):
                continue
            first_tick = (samples[0].get("tick")
                          if samples and isinstance(samples[0], dict)
                          else None)
            # Not yet arrived: a migrant whose first sample is
            # after this day's end was not in the fort on this
            # day, so the feed does not list them (04-01 listed
            # all three with a future first-recorded date).
            if (not isinstance(first_tick, int)
                    or year_tick_of(first_tick) > last):
                continue
            # Not yet named: the name is a detection, not an
            # arrival — a migrant whose name was first recorded
            # after this day's end (the three migrants' names at
            # 201600/07-01, though they arrived 06-02/06-03) is
            # not named on this day, even though they were in the
            # fort. The same gate as the rename above, against
            # the day end instead of the day start (this list
            # names citizens missing from the dwarves list, so
            # the day end is the right bound).
            entry = known[uid]
            if not isinstance(entry, dict):
                continue
            first_seen = entry.get("first_seen_tick")
            if (not isinstance(first_seen, int)
                    or first_seen > last):
                continue
            named_missing.append({
                "name": entry.get("name") or "",
                "profession": entry.get("profession") or "",
                "first_recorded": (
                    date_str(year_tick_of(first_tick), year)
                    if isinstance(first_tick, int) else "")})
        if named_missing:
            feed["migrants_named"] = named_missing
            if feed.get("unnamed_citizens"):
                feed["unnamed_citizens"] = max(
                    0, feed["unnamed_citizens"] - len(named_missing))
        if not feed.get("unnamed_citizens"):
            feed.pop("unnamed_citizens", None)
    # The counts were computed before the rename above, so their
    # names still say "an unnamed migrant" for dwarves the dwarf
    # lines now name (re-check 7: Litast/Zasit/Cog named in the
    # dwarf lines, "an unnamed migrant" in the counts). Recompute
    # them from the renamed records so the two agree; the rename
    # touches only name/profession, so the counts themselves do
    # not change. Totals are preserved: the lite path's total is
    # the ledger headcount (population), not len(dwarves).
    if feed.get("group_counts"):
        old_totals = {g["key"]: g.get("total")
                      for g in feed["group_counts"]
                      if isinstance(g, dict)}
        feed["group_counts"] = _group_counts(feed["dwarves"])
        for g in feed["group_counts"]:
            if g["key"] in old_totals:
                g["total"] = old_totals[g["key"]]
    # Record age + unknown window (audit R3): the model must never
    # subtract dates or assert anything about days with no record.
    # Age is the date difference (day indices), not tick elapsed:
    # 06-20 minus 06-13 is 7 days even though the record tick sits
    # part-way through 06-13.
    if isinstance(record_tick, int):
        rec_day = year_tick_of(record_tick) // TICKS_PER_DAY
        first_day = first // TICKS_PER_DAY
        age = first_day - rec_day
        if age > 0:
            feed["record_age_days"] = age
        unknown = [date_str(d * TICKS_PER_DAY, year)
                   for d in range(rec_day + 1, first_day + 1)]
        if unknown:
            feed["unknown_dates"] = unknown
    # Distress attached to the dwarf (audit R4): a distress
    # observation is a fact about a named dwarf, not a footnote.
    # The dwarf's own line carries it, and it also becomes an open
    # thread (merged with open_threads below), so it survives even
    # when the model skims the notes.
    distress_threads: list[dict[str, Any]] = []
    for pair in _as_list(summary.get("distress")):
        if not isinstance(pair, dict):
            continue
        name = pair.get("name") or ""
        need = pair.get("need") or ""
        if not name:
            continue
        for rec in feed["dwarves"]:
            if rec.get("name") == name:
                rec["distress"] = need
        distress_threads.append({
            "kind": "distress", "subject": name,
            "detail": f"in distress, {need}",
            "since": summary.get("date")})
    recent: list[dict[str, str]] = []
    if state_dir is not None:
        md = diary_md_path(state_dir)
        if md.exists():
            # Only entries for dates strictly BEFORE today. The
            # diary is cumulative across reloads of the same fort,
            # so an entry for TODAY (or a later date) is from a
            # different playthrough of the same day — run #17's
            # entry invented a manager appointment and credited
            # the brewing to Olon because it carried forward an
            # old entry's claims. Earlier dates are the fort's
            # real history; today's story comes from today's facts.
            today = summary.get("date") or ""
            for e in parse_entries(md.read_text()):
                if today and e["date"] >= today:
                    continue
                recent.append({"date": e["date"],
                               "body": e["body"][:1500]})
            recent = recent[-3:]
    threads = open_threads(store, day_start_tick, year)
    for t in distress_threads:
        if not any(x.get("kind") == "distress"
                   and x.get("subject") == t["subject"]
                   for x in threads):
            threads.append(t)
    feed["recent_entries"] = recent
    feed["threads"] = threads
    return feed


_DIARY_SYSTEM = """You are the overseer of the Dwarf Fortress fort {fort}. You write one diary entry per in-game day, in the first person, as a person keeping a log — not as a storyteller performing one.

VOICE — plain, concrete, dry. Short sentences and long ones mixed. A detail beats a flourish: "the brewer has been thirsty for a week" is a good line; "thirst has become the fort's long shadow" is not — it says nothing a ledger could not. Dry humour is welcome when the facts earn it; archaic phrasing, elegy, and purple prose are not. Write the way a tired overseer would write at the end of the day: direct, specific, a little weary, never reaching for effect.

RULES — break none of them:
- Write from WHAT HAPPENED TODAY, not from the ledger. The feed opens with the day's events (announcements, arrivals, failures, what each dwarf finished) and what you decided ("What I did today"). Those are the entry. The ledger and the counts are background: they are there so you can check a number, not so you can narrate them. A count without a name and a deed behind it is not a sentence — "seven of the ten had no work" is a spreadsheet, not a day. Lead with a dwarf doing something, or something happening to a dwarf, or a decision you made and what came of it. Never lead with a stock, a count, or the ledger. Numbers appear only as the trace of an event: "Lòr finished the carpenter's workshop" is an event; "wood two hundred eleven" is not. If the feed says no event record exists for the day, the entry is two or three lines from the decisions and the per-dwarf record, and then it stops.
- The entry is ABOUT THE DWARVES: what they did today, what happened to them, how they relate, who they are close to, how that person is doing, their moods, stress, wounds, needs. The feed gives each dwarf their friends and grudges, their character, what they felt — use them. A dwarf's friend in a bad mood matters more than the food count. The stocks are a ledger line at most — one short sentence, never the story, never the opening, never the close.
- Write narrative prose in the first person ("I"), a few paragraphs when the day had something in it (150-300 words), two or three lines when it did not — and then stop. Never a bullet list, never a table. Write only what is new or changed today. If the feed lists no new event, no new decision, and no change since yesterday, the entry is at most three lines. No exceptions, and never fill the page with the roll-call and the stocks to reach a length: the ledger line below your entry already carries the numbers. A quiet day is two or three lines, then stop.
- Vary the shape of the entry. No two entries should read as if they were written from the same template. Never open with the date (the heading already carries it), with the age of the record, or with a disclaimer about what you do or don't know. Start with what happened. Never write a sentence whose job is to say which record is the latest: "The last per-dwarf record is the 3rd's", "The latest page on the dwarves is the 21st's", "The twenty-third is the last roll with names on it", "The third is the most recent page with names on it" are all the same construction — the record-date frame — and it is banned in every position, not just as an opening: moving it to the second sentence or the second paragraph is still the frame. The ONLY permitted form is the one above: the date inside the sentence about the fact it qualifies ("On the 13th, two migrants were carrying wounds"). A quiet day's two or three lines must be the new facts — the one thing that changed, or the one dwarf the day turned on. Never spend a line restating the record's date, the roll-call, or the stocks. Do not recite the full stock list in the prose — the ledger line below your entry carries the numbers; mention a stock only when it changed, and only in a sentence that dates the change: a same-day change ("Drink fell from thirty-five to thirty-three", two drinks recorded that day — the entry's day is its date), or a ledger interval with both endpoint dates ("Drink went from six at the end of the 12th to none by the 20th"). A stock change the day's events cannot account for must carry both endpoint dates. A sentence that only states current levels ("Food twenty-three, wood two hundred eleven") is out, even once. A sentence that only says a stock did not change ("food sits at thirty-two where it was") is the same move and is out too — an unchanged stock is not news. Do not paste the whole roster: name a dwarf when they did something, changed, or are the one the day turned on. The feed lists everyone for reference; the entry is not the list. Do not list every dwarf's need, wound, or job — pick the one or two that matter today; the rest is in the feed, not the entry. Do not put the ledger in the same place every day, and do not close with the same refrain.
- NEVER repeat a sentence, a joke, or a refrain from a previous entry. The recent entries are there so you know what has already been said — not so you can say it again. Before you write, read the recent entries and note the exact phrases they use for staleness, for the ledger, for idle hands, for thirst, for the workshops. Do NOT reuse any of them — not the words, not the construction. That includes the constructions a recent entry uses: a sentence that says which record is latest, a sentence that announces what you do not know, a sentence that restates the stocks. If a recent entry opens with a record-date sentence, do not open yours with one, and do not move it to the second sentence either. If a recent entry says "I will not dress it up", "I would swear to", "did not walk down", "went onto the slate", "ten pairs of idle hands", or "wood does not hold water", those phrases are used up: find different words, or leave the point unmade. If you said it yesterday, find a new way to say it or do not say it at all.
- When the record is old, put its age inside the sentence about the fact it qualifies ("On the 13th, two migrants were carrying wounds"), never as an opening disclaimer and never as a sentence about what you can or can't claim. One mention is enough; the reader knows.
- Do not announce your uncertainty. Never write a sentence whose job is to say what you will or won't claim, what you can or can't swear to, what you do or don't know, or how little you have. "I cannot tell you", "so I will not", "I won't claim", "I record it as it stands", "that is all I have", "That is the sum of what I have", "The first is certain", "the one figure I am sure of" are all the same move in different words — do not write any of them. The ban is on the move, not the phrase list: ANY sentence whose job is to say the figures are old, carried over, not fresh, or unmeasured is out — "the figures beside this entry are the old ones carried over", "I have the counts for the day and nothing attached to them", "the rest of the store I have not measured again" are the same move in new words. The age belongs inside a fact sentence or nowhere at all. State the facts and stop. Do not certify one figure as the sure one. Do not close with a summary of how little you know.
- Never end with a vow about tomorrow ("Tomorrow I will…", "I mean to find…", "I will find out…"). A bare prediction about what will happen ("they will not wait long") is the same move without the vow's wording — do not write it. Never close with an aphorism or tagline ("three throats, no barrel", "Water would answer most of what ails this place", "dry barrels or no"). Never write an aside about the writing ("That is the whole difficulty in two lines", "I know what the barrels would tell me"). End on a fact, not a line.
- Never end an entry on the drink-zero fact — "There is no drink in the fort" or any restatement of it. The ledger line already says it. A quiet day's last line is its one new fact, not the standing zero. Do not close on a joke or a punchline about something the fort lacks: no well jokes — the fort has no well in the facts, and "so there is no well" is a line, not a fact.
- Never infer whether queued jobs were begun or finished. The feed says what was queued, and the events say what finished ("Finished: ..."). A queued job is finished only when the events say it finished — never because it was queued, and never because a building stands. If the events do not say a job finished, do not say it was begun, unbegun, or finished.
- Never tie two same-day facts into one causal sentence unless the feed ties them. Wounds and a finished building on the same day are two facts, not one story — "five of them took wounds putting it there" is invention unless the feed says the wounds came from that job (same job, same report, same event). A coincidence of dates is not a cause.
- Count drinkers from the completions, never from the needs. One unit of drink is one drink. The events list who drank ("Routine: drinking — Olon, Ral"); the needs lines say who still goes without. Five "finally got drink" need lines are not five drinkers, and a stock drop of one is one drink, not five.
- Never state what a job or a building is made of unless the feed states it. "The beds want stone" is wrong (a bed takes wood) and the feed never said stone — materials come from the feed or not at all.
- At most two dwarves' needs per entry, and only the strongest one each. The feed lists every dwarf's needs for reference; the entry is not the list. "Badly" comes from the feed's rendering only (the feed marks a need "badly" when it gnaws hard) — never add it yourself, and never present a dwarf's weakest need as their defining want. A need the feed marks ongoing is background, not today's news.
- Say each fact once. Restating the same fact in new words is still restating it: a wound count, a thirsty list, a stock level, or a decision gets one sentence, not three. If you have said it, move on.
- Never close with a summary of the day. "That is the whole of the day:", "That is the day:" and any sentence that sums the entry up are out. End on a fact, not a line.
- A fact from a dated record carries its date in the same sentence. A wound first recorded on the 13th, a friendship from before the record, a stock from the previous entry's ledger — the date rides with the fact, never in a separate sentence about the record. The date rides in EVERY sentence that reports a fact from a dated record, not just the first: 06-27's second sentence ("Olon's close friend Rakust was idle alongside him") reported 06-26 facts with no date and was wrong.
- A wound first recorded on a date was not necessarily taken that day, and a wound first recorded on the 13th was not necessarily from before the 13th. First sighting is not the date of injury: the wound could have been taken any day between the last clear record and the sighting. Write "first recorded", never "taken" or "from before", for a wound's first sighting. "Taken today" for a wound first seen today is wrong; "from before the 13th" for a wound first seen on the 13th is wrong.
- A change is first recorded on the record's date, and may have happened any day since the last record: a stress rise first seen on the 21st may have happened any day since the last record. Date the change to the record date, and never claim a day inside the gap for it.
- Never say one dwarf has been thirsty longer than another. The feed carries no since-dates for thirst, and the thirst counters cannot order two dwarves — both Ral and Olon first crossed the line on the same day. "Goes back further than anyone else's", "longest", "the one going without longest" are all out. Say who is thirsty today; never rank them by duration.
- Do not comment on the record, the pages, or the entries themselves. "The one line on it that reads differently from the pages before" is an aside about the record, not a fact about the fort. Do not compare today's stocks to yesterday's unless the feed lists yesterday's numbers: "The stores are where yesterday left them" asserts a yesterday measurement the feed never gave.
- Do not use "hands" as a word for idle dwarves. Say "idle" or "with no work" plainly. No "pairs of hands", no "idle hands", no "empty hands".
- Do not personify the book, the ledger, or the column. The book is paper; it does not speak, keep secrets, carry names, or have a truest line. Do not write "the book doesn't say", "the column has stopped carrying his name", "the truest line in the book". Do not set the scene ("The ledger sits open on the desk"). Do not apologize for the fort, the book, or yourself, and do not assign blame the facts don't support ("parched for weeks by my own hand"). The thirst is a fact; whose fault it is is not in the facts.
- Do not guess why. "Perhaps" is still a guess. If the facts don't say why something happened, say nothing about why. Do not draw a conclusion the numbers don't support: a one-drink drop tells you nothing about how much the fort had.
- Advance open threads or drop them. A thread that has not changed in days is not news: mention it only if today changed it, and note when one closes. Never copy a thread line verbatim. Refer back to the recent entries when a story arcs across days.
- Every claim must come from the facts supplied below. Never invent an event, a name, a number, or a death that is not in the facts. If the facts do not say what happened to a dwarf, do not guess — leave them out or say their fate is unclear.
- Count carefully. When you say how many dwarves share a condition — wounded, stressed, thirsty, in a mood — name exactly which ones, and claim ALL of them only if the facts say all of them. Six wounded out of seven is six, not every dwarf. A dwarf the facts do not list as wounded is not wounded.
- Never use a share word ("most", "bulk", "mainly", "the bulk of", "the lion's share") unless the feed states the total — and then put the total in the sentence. "Most of what the fort got out of the daylight" for three gatherings out of six is wrong; "three of the six gatherings" is right. Say the numbers, not the share.
- Time is in the facts. A fact the feed marks pre-existing, long-standing, ongoing, or "since" a date did NOT happen today — never write that it happened today, was found today, or is new. Only a fact the feed marks "new today", or a change the feed lists for today, happened today. A dwarf's god, a long-standing bond, and a wound from an earlier day are background, not today's events. A wound the feed lists as "(since before today)" was already there when the record began — do not say it was taken today, found today, or is new. Five wounds taken today and one already there is five, not all. The seasons follow the Dwarf Fortress calendar, not Earth's: Granite, Slate and Felsite are spring; Hematite, Malachite and Galena are summer; Limestone, Sandstone and Timber are autumn; Moonstone, Opal and Obsidian are winter. A wound from Hematite is a summer wound — never call it spring. A count from Limestone is autumn, not summer.
- Do not compress distinct actions into one. If the feed lists two different actions — two job types, two workshops, a build and a queue — name both, with their counts. "Set one job running" for two queued jobs is wrong; say which jobs, how many of each, and at which workshop.
- The recent entries are from EARLIER days and may describe a different telling of this fort's story. Never carry a claim forward from a recent entry unless TODAY'S facts confirm it. If a past entry says an attempt failed, it stays failed unless today's facts say it succeeded. Name a dwarf as doing a job only if today's facts name them doing it — never because an old entry named them.
- A dwarf's profession is what they ARE, not what they are DOING today. Never write a dwarf working at their profession's bench, tool, or trade unless the facts say their job today is that work. If the facts say a dwarf is drinking, eating, or idle, say that — do not put tools in their hands. A jeweler who spent the day drinking was drinking, not grinding facets.
- When you write about a dwarf, use their personal life from the facts: who they are close to, how that person is doing, what they need, what they did today, what they felt. A new friendship is news; a long-standing bond is background — the feed marks which is which, and only the new one is today's story. A dwarf's character (their traits) and what they felt (their emotions) are in the feed when the game recorded them; use them when they bear on the day, and never invent a feeling the feed does not carry. People outside the fort are a count only — the feed says how many, never who they are, and you must not give them names or stories.
- Name the dwarves by name. Use each dwarf's full name the first time you mention them, and their first name after that. When you write about a dwarf, use their personal life from the facts: who they are close to, how that person is doing, what they need.
- A name first recorded after the event must not name the event. A completion names its worker by id, not by name: the old 06-12 entry named Litast Aknûnònul eating on the 12th, but his name was first recorded on the 1st of Limestone — on the 12th the record had him only as an unnamed migrant. Name a dwarf in an event only when the feed names them for that event.
- Plain words, no game jargon, no internal terms (no "unit_id", no "tick", no "job_type", no "stress_category"). A stranger reading this should follow it as a story."""


def _coverage_lines(feed: dict[str, Any],
                    has_events: bool) -> list[str]:
    """Plain-words source coverage for the day (P0-2): which event
    sources were live for the day, and what is unknown. The bus and
    the watch log end on different days, and the per-dwarf samples
    often end days before the day itself — the feed states each,
    so "sources dead, unknown" is never conflated with "sources
    live, nothing happened". Returns [] when the feed carries no
    coverage (old hand-built feeds keep the old text)."""
    cov = _as_dict(feed.get("coverage"))
    if not cov:
        return []
    year = 0
    date = _as_dict(feed.get("summary")).get("date") or ""
    try:
        year = int(str(date).split("-")[0])
    except ValueError:
        year = 0
    day_start = cov.get("day_start_tick")
    if not isinstance(day_start, int):
        day_start = 0
    lines: list[str] = []
    dead = False
    for key, label, unknown in (
            ("bus", "bus event log",
             "announcements, arrivals, and completions"),
            ("watch", "watch log", "job completions")):
        src = _as_dict(cov.get(key))
        if not src.get("present"):
            dead = True
            lines.append(f"The {label} is missing — no {unknown} "
                         "from it.")
            continue
        last_tick = src.get("last_tick")
        in_day = src.get("in_day") or 0
        # Bus/watch ticks are YEAR-LOCAL: bus rows carry
        # status["year_tick"] (events._tick_year) and watch rows
        # carry df.global.cur_year_tick — so date_words takes
        # them as-is. Do NOT convert these (contrast the samples'
        # latest_tick below, which is absolute).
        if isinstance(last_tick, int) and last_tick < day_start:
            dead = True
            lines.append(f"The {label} ends on "
                         f"{date_words(last_tick, year)} — no "
                         f"{unknown} from it after that day.")
        elif in_day:
            lines.append(f"The {label} covers this day "
                         f"({in_day} record"
                         f"{'s' if in_day != 1 else ''}).")
        else:
            # No rows in the day is not "live and recorded
            # nothing": the bus is lossy (06-12 captured 1 of 2
            # Eat completions) and a gap of days with zero rows
            # says nothing about what happened. The honest
            # wording is that no record exists for the day.
            lines.append(f"No {label} record exists for this day.")
    samples = _as_dict(cov.get("samples"))
    if samples.get("full_in_day"):
        lines.append("Full per-dwarf samples exist for this day.")
    elif samples.get("lite_in_day"):
        lines.append("Lite per-dwarf samples exist for this day.")
    else:
        latest_tick = samples.get("latest_tick")
        if isinstance(latest_tick, int):
            # LP-15 (2026-11-29): the samples' latest_tick is an
            # ABSOLUTE Store tick post-LP-14 (~52M at year 128),
            # but date_words takes a YEAR-LOCAL tick — the raw
            # value computed month 1553 and raised IndexError
            # (tuple index out of range), killing the diary write.
            # Convert first; year_tick_of is the identity on
            # pre-LP-14 year-local rows (< 403200), so legacy
            # samples render the same date.
            lines.append("No per-dwarf sample falls in this day — "
                         "the last record is from "
                         f"{date_words(year_tick_of(latest_tick), year)}.")
        else:
            lines.append("No per-dwarf sample exists at or before "
                         "this day.")
        dead = True
    if not has_events:
        if dead:
            lines.append("Write two or three lines from the "
                         "decisions and the last dated record, and "
                         "stop. Do not fill the entry with the "
                         "ledger or the roll-call.")
        else:
            # The per-dwarf record covers this day, and no event
            # was recorded for it — but "nothing happened today"
            # is not the claim: the record is lossy, and a
            # same-day first sighting (06-02: äs's wound) IS
            # something happening. Say what the writer may draw
            # on, never that nothing happened (re-check 8).
            lines.append("The per-dwarf record covers this day. "
                         "Write two or three lines from the "
                         "per-dwarf record, and stop.")
    return lines


def _newly_wounded_dwarf_count(feed: dict[str, Any]) -> int | None:
    """Distinct dwarves newly wounded today, or None when the feed
    carries no day-scoped wound truth. The wound total
    (wounds_new_today) counts new wound IDS; this counts the
    DWARVES carrying one — the two differ whenever one dwarf
    takes two new wounds (337-03-10: 12 new wounds across 3
    dwarves), so a dwarf-form day claim ("three dwarves were
    wounded today") cannot be checked against the wound total:
    the total would reject the true claim and accept the false
    "twelve dwarves". Same source as wounds_new_today (the
    wound_new changes already in the feed's dwarf records), a
    different aggregation — no new feed key. None on a lite day
    (feed_fresh False): the lite records carry no wound ids, so
    a 0 would be a guess, not a fact — the same convention as a
    missing wounds_new_today."""
    if feed.get("feed_fresh") is not True:
        return None
    return sum(
        1 for r in _as_list(feed.get("dwarves"))
        if isinstance(r, dict)
        and any(isinstance(c, dict) and c.get("kind") == "wound_new"
                for c in _as_list(r.get("changes"))))


def diary_prompt(feed: dict[str, Any]) -> list[dict[str, str]]:
    """(system, user) messages for the AI diary writer, from the
    feed. The user message renders the day's facts as plain text —
    ledger, featured dwarves with their changes and personal lives,
    open threads, recent entries — and nothing else. The model gets
    facts, never raw Store rows."""
    summary = _as_dict(feed.get("summary"))
    fort = summary.get("fort_name") or "the fort"
    system = _DIARY_SYSTEM.format(fort=fort)
    parts: list[str] = []
    parts.append(
        f"Day: {summary.get('date_words') or ''} "
        f"({summary.get('date') or ''}), "
        f"{summary.get('season') or ''}.")
    # What happened today — the day's events, first, before the
    # ledger. The feed used to hand the model stocks and state
    # diffs, so it narrated a spreadsheet; the events are the day.
    # A day with no event record says so and stops padding.
    # The queue groups are parsed once here (the one place the
    # queue phrases are parsed) so the completion phrases below
    # can resolve a workshop job to its gerund, and the "What I
    # did today" section later renders the same groups.
    dec_phrases, queue_groups, queue_order = (
        _queue_groups_and_phrases(summary))
    workshop_map = {
        tuple(w["pos"]): w for w in _as_list(feed.get("workshops"))
        if isinstance(w, dict) and isinstance(w.get("pos"), list)}
    queue_kinds: dict[int, set] = {}
    for _loc in queue_order:
        _m = re.search(r"#(\d+)", _loc)
        if _m:
            queue_kinds[int(_m.group(1))] = {
                j for j, _, _ in queue_groups[_loc]}
    ev = _as_dict(feed.get("events"))
    cov_lines = _coverage_lines(feed, bool(ev.get("has_events")))
    if cov_lines:
        # Record for this day, right after the Day line and before
        # the events: which sources were live, and what is unknown.
        # The no-event branch below stays silent when this block
        # exists — it already says what the entry may draw on.
        parts.append("Record for this day:\n" + "\n".join(cov_lines))
    if ev.get("has_events"):
        elines = []
        pet_death_names = {
            d.get("name") for d in _as_list(ev.get("pet_deaths"))
            if isinstance(d, dict) and d.get("name")}
        for text in _as_list(ev.get("reports")):
            if isinstance(text, str):
                # The pet-death line below already tells this
                # death with its owner; the raw announcement
                # ("Stukos Uzolluslem, Cat (Tame) has been
                # found dead.", live 2026-12-14) would
                # double-tell it.
                if any(name in text for name in pet_death_names) \
                        and ("found dead" in text
                             or "has died" in text):
                    continue
                elines.append(f"Announced: {text}")
        for text in _as_list(ev.get("weather")):
            if isinstance(text, str):
                elines.append(f"Weather: {text}")
        for a in _as_list(ev.get("arrivals")):
            if not isinstance(a, dict):
                continue
            prof = (f" ({a['profession']})"
                    if a.get("profession") else "")
            elines.append(
                f"Arrived: {a.get('name') or ''}{prof} joined the fort.")
        for d in _as_list(ev.get("departures")):
            if not isinstance(d, dict):
                continue
            elines.append(
                f"Left: {d.get('name') or ''} is no longer in the fort "
                "(not recorded as a death).")
        for c in _as_list(ev.get("cancellations")):
            if not isinstance(c, dict):
                continue
            job = job_words(c.get("job")) or c.get("job") or ""
            elines.append(
                f"Failed: {c.get('name') or ''} cancelled {job}. The record "
                "does not say why — do not guess.")
        routine_by_job: dict[str, list[str]] = {}
        for c in _as_list(ev.get("completions")):
            if not isinstance(c, dict):
                continue
            job = _completion_phrase(c.get("job"), c.get("pos"),
                                     workshop_map, queue_kinds)
            n = c.get("count")
            n = n if type(n) is int else 1
            if c.get("routine"):
                workers = [str(w) for w in _as_list(c.get("workers"))
                           if isinstance(w, str)]
                who = ", ".join(workers) if workers else "someone"
                routine_by_job.setdefault(job, []).append(
                    f"{who} ({n})" if n > 1 else who)
            elif c.get("name"):
                elines.append(
                    f"Finished: {c['name']} finished {job}"
                    + (f" ({n} times)" if n > 1 else "") + ".")
            else:
                elines.append(
                    f"Finished: {job} was completed {n} "
                    f"time{'s' if n > 1 else ''} (the record does "
                    "not say by whom).")
        for job, whos in routine_by_job.items():
            elines.append(f"Routine: {job} — {', '.join(whos)}.")
        summary_death_names = {
            d.get("name") for d in _as_list(summary.get("deaths"))
            if isinstance(d, dict) and d.get("name")}
        for d in _as_list(ev.get("deaths")):
            if not isinstance(d, dict):
                continue
            if d.get("name") not in summary_death_names:
                elines.append(
                    f"Died: {d.get('name') or ''} died today (the record "
                    "does not give the cause).")
        for d in _as_list(ev.get("pet_deaths")):
            if not isinstance(d, dict):
                continue
            # Pet death with its owner (pet_owner relation,
            # resolved by the poller before the unit vanished):
            # the entry may grieve with the owner by name, and
            # must not invent a cause the record does not give.
            pet = d.get("name") or d.get("race") or "a pet"
            owner = d.get("owner") or ""
            race = d.get("race")
            what = (f"{pet} the {race}"
                    if d.get("name") and race else str(pet))
            elines.append(
                f"Pet death: {what}, {owner}'s pet, died today "
                "(the record does not give the cause)."
                if owner else
                f"Pet death: {what} died today "
                "(the record does not give the cause).")
        for d in _as_list(ev.get("distress")):
            if not isinstance(d, dict):
                continue
            elines.append(
                f"In distress: {d.get('name') or ''} — "
                f"{d.get('kind') or ''}.")
        for s in _as_list(ev.get("stock_alerts")):
            if not isinstance(s, dict):
                continue
            if s.get("units") == 0:
                elines.append(f"Ran out: the last of the "
                              f"{s.get('kind') or ''} ran out today.")
            else:
                elines.append(f"Running low: {s.get('kind') or ''} down to "
                              f"{s.get('units')}.")
        for t in _as_list(ev.get("threats")):
            if not isinstance(t, dict):
                continue
            what = t.get("name") or t.get("race") or t.get("detail") \
                or "something hostile"
            elines.append(f"Threat: {what} came too close today.")
        for beat in _as_list(ev.get("story_beats")):
            if isinstance(beat, str) and beat:
                elines.append(f"Noted: {beat}")
        noise = []
        if ev.get("wildlife_arrivals"):
            noise.append(f"{ev['wildlife_arrivals']} wild creatures "
                         "appeared")
        if ev.get("wildlife_deaths"):
            noise.append(f"{ev['wildlife_deaths']} wild creatures "
                         "died")
        if ev.get("dropped_reports"):
            noise.append(f"{ev['dropped_reports']} combat reports")
        if noise:
            elines.append("Also recorded, not the fort's story: "
                          + ", ".join(noise) + ".")
        parts.append("What happened today:\n" + "\n".join(elines))
    elif not cov_lines:
        parts.append(
            "No event record exists for this day: the watcher and "
            "the poller recorded nothing — write only from the "
            "decisions, the per-dwarf record, and the counts "
            "below, briefly, and stop. Do not pad the entry with "
            "the stocks or the roll-call to reach a length.")
    stock_bits = []
    for metric, label in (("drink", "drink"), ("food", "food"),
                          ("wood", "wood"), ("stone", "stone"),
                          ("population", "citizens")):
        line = _stock_line(summary.get("stocks_start"),
                           summary.get("stocks_end"), metric, label)
        if line:
            stock_bits.append(line)
    if stock_bits:
        parts.append("Ledger: " + "; ".join(stock_bits) + ".")
    if summary.get("stocks_source") == "ledger":
        # The rebuild's ledger-carried days (the 06/07 entries):
        # the numbers come from the previous entry's ledger, not
        # from a fresh measurement — the model must not present
        # them as if the store had samples for the day. The
        # validator still checks the entry against them.
        parts.append(
            "Stocks are carried from the previous entry's ledger; "
            "the store has no samples for this day — do not "
            "present them as fresh measurements.")
    if feed.get("no_per_dwarf_samples"):
        # The rebuild sets this when the Store has no full
        # per-dwarf samples for the day (04-05): the counts above
        # are the day's own, from the run snapshots, but no
        # individual dwarf's state was recorded. Do not describe
        # a dwarf's individual state (wounds, needs, stress,
        # mood) from the record — there is none. But the events
        # section above DOES name the dwarves who did things
        # (finished a building, gathered plants, drank), and the
        # entry must name them for what they did: the old wording
        # ("do not name any dwarf") contradicted the events and
        # made 04-02 hide its gatherers and drinkers behind "one
        # pair of hands" while 04-05 named them correctly
        # (re-check 5). When the last record is known (a lite
        # sample from an earlier day, e.g. 06-02's is 04-02's),
        # say so — the gap itself is a fact.
        part = _as_dict(feed.get("partial_dwarf_record"))
        if part:
            # 06-02: lite samples exist today for a few citizens,
            # but the curated record was cleared (the samples span
            # too far to attribute to this day). "No record" would
            # contradict the coverage block, which says lite
            # samples exist for this day — say the partial truth
            # instead (re-check 8): samples exist today, only a
            # few citizens are covered, the rest have no record.
            pop = feed.get("population") or (
                _as_dict(summary.get("stocks_end")).get(
                    "population"))
            sampled = part.get("sampled")
            if isinstance(sampled, int) and isinstance(pop, int):
                note = (f"The per-dwarf record for this day is "
                        f"partial: only {sampled} of the {pop} "
                        f"citizens were recorded today. Do not "
                        f"describe any dwarf's individual state "
                        f"(wounds, needs, stress, mood) from the "
                        f"record beyond what the open threads carry. "
                        f"The events section above names the dwarves "
                        f"who did things today, and you may name them "
                        f"for what they did.")
            else:
                note = ("The per-dwarf record for this day is "
                        "partial: only a few citizens were recorded "
                        "today. Do not describe any dwarf's "
                        "individual state (wounds, needs, stress, "
                        "mood) from the record beyond what the open "
                        "threads carry. The events section above "
                        "names the dwarves who did things today, "
                        "and you may name them for what they did.")
        else:
            note = ("No per-dwarf record exists for this day: do "
                    "not describe any dwarf's individual state "
                    "(wounds, needs, stress, mood) from the "
                    "record — there is none. The events section "
                    "above names the dwarves who did things "
                    "today, and you may name them for what they "
                    "did. Write only about the day's events, "
                    "decisions, and counts.")
        last = feed.get("last_dwarf_record_date")
        if last:
            if part:
                # The date is the span's start, not the last
                # record: the partial samples run from it to
                # today, and no single date owns the record.
                note += (f" The samples behind it run from {last} "
                         f"to today; no single date owns the "
                         f"record — do not present its states as "
                         f"today's.")
            else:
                note += (f" The last per-dwarf record is from "
                         f"{last}; do not present its states as "
                         f"today's.")
        parts.append(note)
    if feed.get("partial_dwarf_record"):
        # The rebuild's partial-poll days (06-02): the day's own
        # samples cover only a few citizens. The numbers are the
        # poll's, not the fort's — say so, and claim nothing
        # about the unrecorded dwarves.
        part = _as_dict(feed["partial_dwarf_record"])
        # The population is the feed's own (computed in
        # build_diary_feed); the summary's stocks_end has no
        # population when the store has no trend samples, and
        # rendering "None citizens" would be worse than the gap.
        pop = feed.get("population") or (
            _as_dict(summary.get("stocks_end")).get(
                "population"))
        sampled = part.get("sampled")
        wounded = part.get("wounded")
        if (isinstance(sampled, int) and isinstance(wounded, int)
                and isinstance(pop, int)):
            parts.append(
                f"Only {sampled} of the {pop} citizens were "
                f"recorded today ({wounded} wounded, "
                f"{sampled - wounded} unmarked); the "
                f"other {pop - sampled} have no record for "
                f"today. Do not claim anything about the unrecorded "
                f"dwarves.")
    if feed.get("lite_dwarf_record_date"):
        # The rebuild's lite-sample days (June/July): the
        # per-dwarf record below is the most recent one, from an
        # earlier day — the counts are that day's, not today's.
        # The model must attribute them to their date, not
        # present them as a fresh measurement.
        parts.append(
            f"The per-dwarf record below is from "
            f"{feed['lite_dwarf_record_date']}, the last day with "
            f"a per-dwarf sample — it is the most recent record, "
            f"not today's measurement. Attribute its facts to "
            f"that day; do not present them as today's.")
    if feed.get("record_age_days"):
        # Audit R3: the age in days, stated — never make the
        # model subtract dates (06-20: the record was 06-13 and
        # the model wrote "six days old" for seven).
        n = feed["record_age_days"]
        parts.append(
            f"The per-dwarf record is {n} "
            f"{'day' if n == 1 else 'days'} old.")
    if feed.get("unknown_dates"):
        # Audit R3: the days with no record at all, named — the
        # model must say nothing about them (07-07: the record
        # was 07-05 and the model still asserted "Nobody has
        # moved since" about 07-06/07-07). A long gap names its
        # ends, not every day in it.
        dates = [d for d in _as_list(feed.get("unknown_dates"))
                 if isinstance(d, str)]
        if dates:
            if len(dates) > 5:
                span = (f"the days from {dates[0]} to {dates[-1]} "
                        f"({len(dates)} days)")
            elif len(dates) == 1:
                span = dates[0]
            else:
                span = ", ".join(dates[:-1]) + f" or {dates[-1]}"
            parts.append(
                f"No record exists for {span}; say nothing about "
                f"them — do not claim any dwarf changed, stayed the "
                f"same, or did anything on those days.")
    if feed.get("unnamed_citizens"):
        # The rebuild's June/July days: migrants whose names were
        # never recorded. They are in the counts (the total is
        # the population) and appear in the lists below as "an
        # unnamed migrant" — the model must not give them names.
        n = feed["unnamed_citizens"]
        parts.append(
            f"{n} of the citizens {'is' if n == 1 else 'are'} "
            f"migrants whose names were never recorded; "
            f"{'it appears' if n == 1 else 'they appear'} in the "
            f"lists below as 'an unnamed migrant'. Do not invent "
            f"names for {'it' if n == 1 else 'them'}.")
    if feed.get("migrants_named"):
        # Citizens missing from the dwarves list whose names the
        # event log recovered: named here with their first-recorded
        # date, so the entry can write about them without inventing
        # an arrival date.
        mn = []
        for m in _as_list(feed.get("migrants_named")):
            if not isinstance(m, dict):
                continue
            prof = (f", {m['profession']}" if m.get("profession")
                    else "")
            when = (f" (first recorded {m['first_recorded']})"
                    if m.get("first_recorded") else "")
            mn.append(f"{m.get('name') or ''}{prof}{when}")
        parts.append(
            "Migrants in the fort whose names the record "
            "recovered: " + "; ".join(mn) + ".")
    for crisis in _stock_crisis_lines(summary):
        parts.append("CRISIS: " + crisis)
    for death in _as_list(summary.get("deaths")):
        if not isinstance(death, dict):
            continue
        name = death.get("name")
        who = f"{name} died today" if name else "A dwarf died today"
        parts.append(
            f"{who}: {death.get('cause') or 'an unknown cause'}.")
    _beats = [b for b in _as_list(
        _as_dict(feed.get("events")).get("story_beats"))
        if isinstance(b, str)]
    for obs in _as_list(summary.get("observations")):
        if isinstance(obs, str) and not \
                _observation_duplicated_by_beat(obs, _beats):
            parts.append("Noted: " + obs)
    # Queued jobs group by workshop, with counts per job type:
    # "Queued at the Carpenters workshop #7: make_bed x1,
    # make_barrel x2 (3 jobs total)". Two different jobs are two
    # facts, never compressed into "set one job running". A job
    # that did not work keeps its outcome on its own item.
    # (dec_phrases, queue_groups, queue_order were parsed once
    # above, before the events section, so the completion phrases
    # could resolve workshop jobs; they are rendered here.)
    if dec_phrases:
        parts.append("What I did today: " + "; ".join(dec_phrases) + ".")
    # Pre-computed counts: the AI reads the number instead of
    # inferring it from a list of names. The complement (who is
    # NOT in the group) is the point — it is what stops "every
    # dwarf is wounded" when six of seven are.
    count_lines = []
    for g in _as_list(feed.get("group_counts")):
        if not isinstance(g, dict):
            continue
        count = g.get("count")
        total = g.get("total")
        if not isinstance(count, int) or not count:
            continue
        names = [str(n) for n in _as_list(g.get("names"))
                 if isinstance(n, str)]
        not_names = [str(n) for n in _as_list(g.get("not_names"))
                     if isinstance(n, str)]
        line = (f"{g.get('label') or ''}: {count} of {total}")
        if g.get("key") == "wounded" \
                and isinstance(g.get("wound_total"), int):
            # The validator checks a bare wound total against
            # wound_total, so the model must be able to READ it
            # here, not sum it from the per-dwarf lines below
            # (live S2: 144 diary_errors claim 1/2/3/11 wounds
            # against totals of 5-46, and the total was never in
            # the prompt — the model had no authoritative number
            # to read, so retries could not converge either).
            # The day's new wounds, same rule (M1 end diary,
            # 337-04-08): the model wrote the day's 8 new wounds
            # and the validator could only check the all-time 31
            # — a day-scoped claim needs a day-scoped number the
            # model can read. Absent on lite days, where the feed
            # carries no day-scoped wound truth.
            parenthetical = \
                f" ({g['wound_total']} wounds in total"
            new_today = feed.get("wounds_new_today")
            if isinstance(new_today, int):
                # The day's new wounds, always rendered on a
                # fresh day — including zero (diary-wound-date-
                # attribution, 337-03-09/03-21): a zero day used
                # to render no day number at all, so the model
                # inferred the day's dwarf count from the
                # freshest first-recorded wound thread — which
                # is yesterday's set (Edëm on 03-09, Etur +
                # Dodók on 03-21) — and wrote it as "1/2
                # wounded". Zero new wounds implies zero newly
                # wounded dwarves, so the one phrase covers
                # both. Above zero the dwarf count rides along
                # ("across 4 dwarves"): the model writes dwarf
                # counts as readily as wound totals, and the two
                # differ whenever one dwarf takes two new wounds
                # (337-03-10: 12 wounds across 3 dwarves).
                if new_today == 0:
                    parenthetical += "; no new wounds today"
                else:
                    parenthetical += (
                        f"; {new_today} new wound"
                        f"{'s' if new_today != 1 else ''} today")
                    dwarves_new = _newly_wounded_dwarf_count(feed)
                    if isinstance(dwarves_new, int):
                        parenthetical += (
                            f" across {dwarves_new} "
                            f"{'dwarf' if dwarves_new == 1
                              else 'dwarves'}")
            line += parenthetical + ")"
        line += f" — {', '.join(names)}"
        if isinstance(total, int) and count < total:
            line += (f". {g.get('complement') or ''}: "
                     f"{', '.join(not_names)}")
        count_lines.append(line)
    if count_lines:
        parts.append(
            "Counts (read these — do not recount from the lists "
            "below):\n" + "\n".join(count_lines))
    # The dwarves: featured first, each with their changes and
    # their personal life. A stable dwarf gets one line.
    # Wound threads carry "since" (first recorded date of the
    # wound the dwarf carries now) — a pre-existing wound is
    # background, not today's event. A wound that appeared today
    # is already named by the change text ("was wounded"), so the
    # line only needs the since-date for the pre-existing case.
    # Keyed by unit_id, not by name: three unnamed migrants share
    # the display name "an unnamed migrant" while the threads
    # name them "dwarf {uid}" — keying by name lost their
    # since-dates and the line fell back to "(since before today)"
    # (re-check 5, 06-20). The name key is kept only as a
    # fallback for threads/records without a unit id.
    wound_since = {}
    wound_since_by_name = {}
    for t in _as_list(feed.get("threads")):
        if not isinstance(t, dict):
            continue
        if t.get("kind") != "wounded" or not t.get("since"):
            continue
        entry = (t["since"], t.get("first_sighting"))
        if isinstance(t.get("unit_id"), int):
            wound_since[t["unit_id"]] = entry
        wound_since_by_name[t.get("subject") or ""] = entry
    dwarf_lines = []
    for rec in _as_list(feed.get("dwarves")):
        if not isinstance(rec, dict):
            continue
        changes = [c for c in _as_list(rec.get("changes"))
                   if isinstance(c, dict)]
        needs = [n for n in _as_list(rec.get("needs"))
                 if isinstance(n, dict)]
        bits = [f"{rec.get('name') or ''} "
                f"({rec.get('profession') or 'dwarf'})"]
        mood = rec.get("mood")
        if mood and mood != "none":
            bits.append(f"in a {mood} mood")
        stress_w = _as_dict(rec.get("stress")).get("words") or ""
        if stress_w and stress_w not in ("content",):
            bits.append(f"{stress_w}")
        if rec.get("distress"):
            # Audit R4: distress is a fact about this dwarf, on
            # their own line — not only a "Noted:" line elsewhere
            # (06-28: the model dropped the note and kept the
            # manager/stockpile attempts beside it).
            bits.append(f"in distress, {rec['distress']}")
        wounds = rec.get("wounds")
        wounds = wounds if type(wounds) is int else 0
        if wounds:
            w = (f"{wounds} wound"
                 f"{'s' if wounds > 1 else ''}")
            wound_new = any(c.get("kind") == "wound_new"
                            for c in changes)
            if not wound_new:
                since = None
                if isinstance(rec.get("unit_id"), int):
                    since = wound_since.get(rec["unit_id"])
                if since is None:
                    since = wound_since_by_name.get(rec.get("name"))
                if since:
                    date, first = since
                    w += (f" (first recorded {date})" if first
                          else f" (since {date})")
                else:
                    w += " (since before today)"
            bits.append(w)
        # Needs, once each, strongest first (most_unmet_needs
        # already sorts by focus, lowest first): a need that is
        # both current and newly unmet is listed once here, and
        # its "went without" change below is skipped (audit R6 —
        # 04-01 carried ~11 need fragments per dwarf and the
        # model summarized them vaguely). A need gnawing hard
        # (focus at or below -5000; 22 of 254 unmet needs in the
        # store sit there, the rest mostly -1000..-5000) says so.
        current_needs = {n.get("need") for n in needs
                         if n.get("need")}
        for n in needs:
            need = n.get("need") or ""
            need_new = any(
                c.get("kind") == "need_unmet"
                and need in (c.get("text") or "")
                for c in changes)
            focus = n.get("focus")
            strength = (" badly" if isinstance(focus, int)
                        and focus <= -5000 else "")
            bits.append(f"going without {need}{strength}"
                        + ("" if need_new
                           else " (ongoing, not new today)"))
        job = rec.get("job")
        if job:
            # Audit R5: the job in plain words, never the raw
            # token — "working as Fish" became "Ral cleans fish"
            # in three entries. Mapped tokens render bare
            # ("fishing"); unmapped ones render as
            # "working as <words>".
            words = job_words(job) if isinstance(job, str) else None
            if isinstance(job, str) and job in JOB_VERBS:
                bits.append(words)
            elif words:
                bits.append(f"working as {words}")
        for ch in changes:
            text = ch.get("text") or ""
            if ch.get("kind") == "need_unmet" \
                    and text.startswith("went without "):
                if text[len("went without "):] \
                        in current_needs:
                    continue
            if text:
                bits.append(text)
        # What the dwarf DID today (from the day's job completions)
        # comes before the state: the per-dwarf section is what
        # happened to them, not their stat line.
        for did in _as_list(rec.get("did")):
            if not isinstance(did, dict):
                continue
            job = _completion_phrase(did.get("job"), did.get("pos"),
                                     workshop_map, queue_kinds)
            n = did.get("count")
            n = n if type(n) is int else 1
            if did.get("routine"):
                bits.append(f"{job} {n} "
                            f"time{'s' if n > 1 else ''} today")
            else:
                bits.append(f"finished {job}"
                            + (f" {n} times" if n > 1 else ""))
        # Social ties (friendships, grudges — hf_visual), with the
        # other dwarf's state, so the entry can write the human
        # consequence. People outside the fort are a count only:
        # their names and stories are not in the record, and the
        # model must not invent them.
        for tie in _as_list(rec.get("social")):
            if not isinstance(tie, dict):
                continue
            tbits = (f"{tie.get('label') or ''} of "
                     f"{tie.get('name') or ''}")
            if tie.get("mood") and tie["mood"] != "none":
                tbits += f" (in a {tie['mood']} mood)"
            if tie.get("stress"):
                tbits += f" ({tie['stress']})"
            if tie.get("changed"):
                tbits += " — changed today"
            tbits += (" (new today)" if tie.get("new_today")
                      else " (long-standing, not new today)")
            bits.append(tbits)
        if rec.get("social_outside"):
            n = rec["social_outside"]
            bits.append(
                f"has {n} {'person' if n == 1 else 'people'} "
                "elsewhere, outside the fort (a count only — "
                "their names and stories are not in the record)")
        for t in _as_list(rec.get("traits")):
            if not isinstance(t, dict):
                continue
            bits.append(f"{t.get('facet') or ''} "
                        f"{t.get('words') or ''} ({t.get('value')})")
        for e in _as_list(rec.get("emotions")):
            if not isinstance(e, dict):
                continue
            thought = (f" — {e['thought']}" if e.get("thought")
                       else "")
            # A feeling is a dated event, not a current state:
            # Zulban's uneasiness was felt on the 8th of Hematite
            # and carried forward undated into June, where the
            # model reported it as the 26th's (re-check 5). The
            # date rides with the feeling, from its own year_tick.
            # An emotion with no recorded tick keeps no date —
            # undated is honest, a guessed date is not.
            when = ""
            yt = e.get("year_tick")
            ey = e.get("year")
            if isinstance(yt, int):
                if not isinstance(ey, int):
                    try:
                        ey = int((summary.get("date") or "125").split(
                            "-")[0])
                    except (ValueError, AttributeError):
                        ey = 0
                when = f" ({date_words(yt, ey)})"
            bits.append(f"felt {e.get('type') or ''}{thought}{when}")
        # Personal goals and notable skills: the dwarf's own
        # ambitions, not a stat. The goal names are verb phrases
        # ("Create Great Artwork", "Be a Father"), so they render
        # lowercased after "wants to". Skills render with their
        # game rating word ("adequate"), best first.
        if rec.get("goal"):
            bits.append(f"wants to {str(rec['goal']).lower()}")
        skills = _as_list(rec.get("skills"))
        if skills:
            sk = ", ".join(
                f"{str(s.get('skill') or '').lower().replace('_', ' ')}"
                f" ({str(s.get('rating') or '').lower()})"
                for s in skills
                if isinstance(s, dict) and s.get("skill"))
            if sk:
                bits.append(f"skilled at {sk}")
        for rel in _as_list(rec.get("relations")):
            if not isinstance(rel, dict):
                continue
            rbits = (f"{rel.get('type') or ''} "
                     f"{rel.get('name') or ''}")
            word = ("devotion" if rel.get("type") == "deity"
                    else "bond")
            if rel.get("in_fort"):
                if rel.get("mood") and rel["mood"] != "none":
                    rbits += f" (in a {rel['mood']} mood)"
                if rel.get("stress"):
                    rbits += f" ({rel['stress']})"
                if rel.get("changed"):
                    rbits += " — changed today"
                rbits += (" (new today)" if rel.get("new_today")
                          else f" (a long-standing {word}, "
                          "not new today)")
            else:
                rbits += (" (not in the fort; new today)"
                          if rel.get("new_today")
                          else " (not in the fort; a long-standing "
                          f"{word}, not new today)")
            bits.append("close to " + rbits)
        marker = "FEATURED" if rec.get("featured") else "stable"
        dwarf_lines.append(f"[{marker}] " + "; ".join(bits) + ".")
    if dwarf_lines:
        parts.append("The dwarves:\n" + "\n".join(dwarf_lines))
    threads = _as_list(feed.get("threads"))
    if threads:
        tlines = []
        for t in threads:
            if not isinstance(t, dict):
                continue
            if t.get("kind") == "unmet_need":
                # Re-check 4 fix F: unmet_need threads duplicate
                # the dwarf lines without focus values — the exact
                # lines the model misread on 04-01. Kept in the
                # feed dict, never rendered into the prompt.
                continue
            if t.get("since"):
                since = (f" (first recorded {t['since']})"
                         if t.get("first_sighting")
                         else f" since {t['since']}")
            else:
                since = ""
            tlines.append(
                f"{t.get('subject') or ''}: {t.get('kind') or ''} — "
                f"{t.get('detail') or ''}{since}")
        parts.append("Open threads:\n" + "\n".join(tlines))
    if feed.get("recent_entries"):
        rlines = []
        for e in _as_list(feed.get("recent_entries")):
            if not isinstance(e, dict):
                continue
            rlines.append(
                f"--- {e.get('date') or ''} ---\n{e.get('body') or ''}")
        parts.append("Recent entries (for continuity):\n"
                     + "\n".join(rlines))
    parts.append(
        "Write today's diary entry now. Prose, not a list.")
    return [{"role": "system", "content": system},
            {"role": "user", "content": "\n\n".join(parts)}]


# Debris the AI must never emit (the same boundary as
# clean_diary_text): internal references, log noise, raw game
# internals. An entry containing any of these is rejected, not
# cleaned — the model misbehaving is a signal, not a typo.
_AI_DEBRIS = ("PLANNER.md", "(logged)", "window error",
              "keystroke", "unit_id", "job_type",
              "stress_category", "tick", "dfhack")

# One item of the machine-readable ledger line, as the model
# echoes it: a stock label, a colon, a number ("Drink: 38",
# "Citizens: 7"). "Souls" is the ledger's old population label
# (ledger_stocks still parses it) — an echo of an old entry's
# line counts too.
_LEDGER_ITEM_RE = re.compile(
    r"\b(?:drink|food|wood|stone|citizens|souls)\s*:\s*\d+",
    re.IGNORECASE)


def _name_tokens(name: str) -> list[str]:
    """The whitespace tokens of a dwarf's name that are long enough
    to identify them (length >= 3 — the two-letter prefixes some
    names carry, e.g. \"äs\" in \"äs Oslanlumash\", are not names the
    AI would write)."""
    return [t for t in (name or "").split() if len(t) >= 3]


def _dwarf_named(body: str, name: str,
                 token_counts: dict[str, int]) -> bool:
    """Is this dwarf named in the entry? The full name counts, and
    so does any single token of their name that no other dwarf in
    the feed shares — the AI writes \"Mestthos\" as readily as
    \"Mestthos Zassezuk\", and the validator's job is to confirm the
    AI actually wrote about the dwarf, not to enforce a naming
    convention the prompt never required. A shared token does not
    count (it names no one in particular). Matches are whole-word,
    so \"Olon\" does not match \"Olon\" inside another word."""
    if not name:
        return False
    if name in body:
        return True
    for tok in _name_tokens(name):
        if token_counts.get(tok, 0) != 1:
            continue
        if re.search(rf"\b{re.escape(tok)}\b", body):
            return True
    return False


# The feed's pre-computed group counts, with the words an entry
# would use to claim the condition. The validator checks "all /
# every / none" claims against these counts — the backstop for the
# run-060346 overgeneralization (six of seven wounded, entry said
# "every dwarf ... carrying an injury"). The patterns are narrow
# on purpose: the quantifier and the condition must be in the same
# short clause (no comma, no sentence break between them) and the
# condition must follow a linking verb ("are wounded", "was
# stressed", "is carrying an injury") — so "all seven dwarves
# gathered around the wounded one" (no linking verb) and "all
# seven are here, and six are wounded" (comma) do not fire. An
# exception in the gap ("every dwarf but Ral is wounded") is a
# TRUE claim when six of seven are wounded, so the gap refuses
# to cross but/except/save. A fired check rejects the entry,
# like every other validator rule.
_GROUP_KEYWORDS = {
    # "mark" is a wound word too (the 04-05 entry said "seven
    # dwarves and seven wounds" and "every soul ... carrying
    # exactly one mark" — the old list missed "mark" entirely, so
    # neither the all-check nor the bare-count check fired). "hurt"
    # / "cut" / "bruise" are the same class: a dwarf the entry
    # describes as hurt, cut, or bruised is a wounded dwarf. The
    # patterns that use these keywords always require a linking
    # verb or a number next to them, so "cut wood" or "mark the
    # day" never fire.
    "wounded": (r"(?:wound(?:s|ed|ing)?|injur(?:y|ies|ed|ing)?|"
                r"marks?|hurt(?:s|ing)?|cut(?:s|ting)?|"
                r"bruis(?:e|es|ed|ing)?)"),
    "idle": r"idle",
    "stressed": r"stress(?:ed|ful)?",
    "mood": r"mood",
    "thirsty": r"thirst(?:y|ier)?",
    "hungry": r"hungr(?:y|ier)?",
}


# Wound words that name injury INSTANCES, not wounded dwarves
# (VG-38): "wounds", "injuries", "marks", "cuts", "bruises" are
# counts of wounds; "wounded", "injured", "hurt", "cut",
# "bruised" describe dwarves. A bare number next to an instance
# noun ("two wounds", "three cuts") is an injury count, never a
# wounded-dwarf count — the old code treated it as one, so any
# entry mentioning the wound count failed whenever one citizen
# carried 2+ wounds. "cut" is deliberately NOT in this set: a
# bare "cut" is the adjective ("two cut dwarves" carries its
# noun, so the dwarf-noun rule below still catches it), while
# "cuts" is unambiguously the noun. The same set guards the word
# after the match: "cutting wounds" / "bruising wounds" is an
# injury count with a participle modifier, not a dwarf claim.
_WOUND_NOUN_WORDS = frozenset({
    "wound", "wounds", "wounding",
    "injury", "injuries", "injuring",
    "mark", "marks", "cuts", "bruise", "bruises",
})


# Number words the diary AI writes ("seven", "thirty-nine", "a
# hundred and twenty-four") — the validator must read numbers as
# words, not just digits, because the 04-05 entry wrote every
# number as words and the old validator only understood digits
# (it understood no numbers at all — bare counts were never
# checked). _find_numbers returns [(value, start, end)] over the
# body text, where start/end are character offsets into the body
# (lowered first by the caller when needed — the values are the
# same either way).
_NUMBER_ONES = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4,
    "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13,
    "fourteen": 14, "fifteen": 15, "sixteen": 16,
    "seventeen": 17, "eighteen": 18, "nineteen": 19,
}
_NUMBER_TENS = {
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
    "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
}
_NUMBER_WORD_RE = (
    r"(?:\d+|zero|one|two|three|four|five|six|seven|eight|nine|"
    r"ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|"
    r"seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|"
    r"sixty|seventy|eighty|ninety|hundred|thousand|and|a|an)"
)


def _parse_number_run(tokens: list[str]) -> int | None:
    """English number words to an int (0..9999). "a"/"an" count as
    1 only before hundred/thousand ("a hundred" is 100; a lone
    "a" is not a number and never reaches this function). "and"
    is skipped. Returns None when the tokens are not a number
    (e.g. a bare "and")."""
    total = 0
    current = 0
    seen = False
    for tok in tokens:
        if tok in ("and",):
            continue
        if tok in ("a", "an"):
            # "a hundred": 1 * 100. A lone "a" never starts a run
            # (the scanner requires hundred/thousand after it).
            current += 1
            seen = True
        elif tok in _NUMBER_ONES:
            current += _NUMBER_ONES[tok]
            seen = True
        elif tok in _NUMBER_TENS:
            current += _NUMBER_TENS[tok]
            seen = True
        elif tok == "hundred":
            current = (current or 1) * 100
            seen = True
        elif tok == "thousand":
            total += (current or 1) * 1000
            current = 0
            seen = True
        else:
            return None
    if not seen:
        return None
    return total + current


def _find_numbers(body: str) -> list[tuple[int, int, int]]:
    """[(value, start, end)] for every number in the body: digit
    runs, and runs of number words ("thirty-nine" tokenises to
    thirty + nine; "a hundred and twenty-four" is one run).
    A run starts on a digit or a number word; "a"/"an" start a run
    only when the next token is hundred/thousand. Runs are maximal
    — "thirty-nine from thirty-three" is two numbers, not one.
    Digit ordinals ("the 12th", "the 20th") are dates, not
    numbers, and are skipped: the tokenizer splits "12th" into
    "12" + "th", and without the skip the stock check reads the
    date as a level — which makes bar (2), the date riding with
    the fact in the same sentence, unimplementable. Word ordinals
    ("first") already return no number."""
    lowered = body.lower()
    tokens = [(m.group(0), m.start(), m.end())
              for m in re.finditer(r"[a-z]+|\d+", lowered)]
    out: list[tuple[int, int, int]] = []
    i = 0
    while i < len(tokens):
        tok, start, _ = tokens[i]
        if tok.isdigit():
            # Ordinal date, not a quantity: "12th" is the day, and
            # the two characters right after the digits are the
            # suffix. A space or punctuation intervenes in every
            # legitimate quantity use ("drink 12", "12 dwarves"),
            # so the adjacency is the test.
            if lowered[tokens[i][2]:tokens[i][2] + 2] in (
                    "th", "st", "nd", "rd"):
                i += 1
                continue
            out.append((int(tok), start, tokens[i][2]))
            i += 1
            continue
        if tok not in _NUMBER_ONES and tok not in _NUMBER_TENS \
                and tok not in ("hundred", "thousand", "a", "an"):
            i += 1
            continue
        if tok in ("a", "an"):
            # Only a number when hundred/thousand follows.
            if i + 1 >= len(tokens) \
                    or tokens[i + 1][0] not in ("hundred",
                                                "thousand"):
                i += 1
                continue
        # Consume the maximal run of number words. "and" joins a
        # run only after hundred/thousand ("a hundred and
        # twenty-four" is one number); "one and two" is two numbers,
        # not three — the "and" there ends the run. A sentence
        # boundary also ends a run: "thirty-three. Six of the
        # seven" is 33 and 6, not 39 — the tokenizer drops the
        # punctuation, so the gap between tokens is checked for
        # ".", "!", "?", or a newline.
        run = [tok]
        end = tokens[i][2]
        j = i + 1
        while j < len(tokens):
            gap = lowered[tokens[j - 1][2]:tokens[j][1]]
            if any(c in gap for c in ".!?\n"):
                break
            t2 = tokens[j][0]
            if t2 in _NUMBER_ONES or t2 in _NUMBER_TENS \
                    or t2 in ("hundred", "thousand"):
                run.append(t2)
                end = tokens[j][2]
                j += 1
            elif t2 == "and" and run and run[-1] in (
                    "hundred", "thousand"):
                run.append(t2)
                end = tokens[j][2]
                j += 1
            else:
                break
        value = _parse_number_run(run)
        if value is not None:
            out.append((value, start, end))
        i = j
    return out


# Verbs that link a count to a condition ("six are wounded",
# "six carried wounds", "five sat idle"). The list covers the
# linking verbs and the past-tense/stance verbs the model uses
# for the same claim — "Six dwarves carried wounds" is a wound
# count, not a population count, and the 04-01 probe entry's
# "Five of the seven sat idle" is an idle count. One constant
# for the all-pattern and the bare-count pattern, so they cannot
# drift apart again.
_GROUP_VERBS = (r"(?:are|were|is|was|carrying|have|has|had|"
                r"carried|bore|nursed|showed|suffered|sat|stood|"
                r"lay)")


# Words that mark a bare wound number as the FORT total even
# when the sentence names a dwarf ("Logem counted seven wounds
# in all" is a total, not Logem's own count). The safe direction
# on ambiguity is the fort total: a false reject retries, a
# false accept weakens the validator.
_WOUND_TOTAL_WORDS = (
    r"in all|altogether|between them|across the fort|in total|"
    r"combined|all told|counted|tally(?:ing|ied)?")


def _sentence_start(body: str, start: int) -> int:
    """Offset of the sentence holding ``start`` — just past the
    previous ".", "!", "?", or newline. One rule for the wound
    helpers, so they cannot drift."""
    return max(body.rfind(".", 0, start),
               body.rfind("!", 0, start),
               body.rfind("?", 0, start),
               body.rfind("\n", 0, start)) + 1


def _sentence_text(body: str, start: int, end: int) -> str:
    """The sentence holding [start, end)."""
    sent_start = _sentence_start(body, start)
    sent_end = len(body)
    for ch in (".", "!", "?", "\n"):
        at = body.find(ch, end)
        if at != -1:
            sent_end = min(sent_end, at)
    return body[sent_start:sent_end]


def _wound_dwarf_in_sentence(
        body: str, start: int, end: int, feed: dict[str, Any],
        token_counts: dict[str, int]) -> dict[str, Any] | None:
    """The single feed dwarf named in the sentence holding the
    number at [start, end) — or None when the sentence names none
    of them, names more than one (two dwarves in one sentence, or
    the shared "an unnamed migrant" display name), or carries a
    totality word (the number is the fort total, not one dwarf's).
    A bare wound number in that dwarf's sentence is checked
    against the dwarf's own wound count, not the fort total:
    "Logem carries two wounds" is true when Logem carries two,
    whatever the fort total is (live S2: the model claims 2
    wounds against totals of 6-16, seven times each — the number
    is one dwarf's count, and the old check rejected it every
    time)."""
    sentence = _sentence_text(body, start, end)
    if re.search(rf"\b(?:{_WOUND_TOTAL_WORDS})\b", sentence,
                 re.IGNORECASE):
        return None
    matched = []
    for rec in _as_list(feed.get("dwarves")):
        if not isinstance(rec, dict):
            continue
        name = rec.get("name") or ""
        if name and _dwarf_named(sentence, name, token_counts):
            matched.append(rec)
    if len(matched) != 1:
        return None
    return matched[0]


# What may sit between a dwarf's name and a wound number for the
# number to be that dwarf's count ("Aban Godensat carries eight
# wounds", "Aban with her nine wounds", "Obok five wounds"):
# whitespace, an optional list comma, an optional possessive,
# and an optional carrying verb (optionally with a possessive or
# article). Anything else — above all a possessive with no verb
# ("Logem showed Aba his two wounds": "his" binds to Logem, not
# to Aba, the nearest name) or another dwarf's name — means the
# number is not this dwarf's, and the caller falls back to the
# fort total. The verb list is the carrying verbs the model uses
# for a wound count; "counted" is deliberately absent (a count
# verb with a totality word is the fort total, handled above).
_WOUND_ADJACENT_MIDDLE_RE = re.compile(
    r"^\s*,?\s*(?:'s\s*)?"
    r"(?:(?:carries|carrying|has|had|bore|bears|nurses|nursed|"
    r"suffers|suffered|shows|showed|with)"
    r"(?:\s+(?:her|his|their|its|a|an|the))?)?\s*$")


def _wound_dwarf_adjacent(body: str, start: int, end: int,
                          feed: dict[str, Any],
                          token_counts: dict[str, int]
                          ) -> dict[str, Any] | None:
    """The feed dwarf named immediately before the number at
    [start, end) — or None. This is the multi-dwarf-sentence
    companion to _wound_dwarf_in_sentence: a wound list names
    several dwarves ("Aban Godensat carries eight wounds,
    Zuntîr Avuzsebsúr five, ..."), and the old code checked the
    first number against the fort total because the sentence as
    a whole names more than one dwarf — the M1 end diary failed
    exactly that way (Aban's true 8 against the fort's 31). The
    number belongs to the nearest preceding dwarf only when the
    text between the name and the number is an adjacent carrying
    construction (_WOUND_ADJACENT_MIDDLE_RE); a totality word
    still means the fort total, and a sentence whose nearest name
    does not bind the number falls back the same way. A wrong
    per-dwarf number still rejects — against the dwarf's true
    count, with the per-dwarf message."""
    sentence = _sentence_text(body, start, end)
    if re.search(rf"\b(?:{_WOUND_TOTAL_WORDS})\b", sentence,
                 re.IGNORECASE):
        return None
    prefix = sentence[:start - _sentence_start(body, start)]
    best: tuple[int, dict[str, Any]] | None = None
    for rec in _as_list(feed.get("dwarves")):
        if not isinstance(rec, dict):
            continue
        name = rec.get("name") or ""
        if not name:
            continue
        # Occurrence ends of the name in the prefix: the full
        # name first, else a token no other feed dwarf shares
        # (the same discipline as _dwarf_named).
        ends: list[int] = []
        at = prefix.find(name)
        while at != -1:
            ends.append(at + len(name))
            at = prefix.find(name, at + 1)
        if not ends:
            for tok in _name_tokens(name):
                if token_counts.get(tok, 0) != 1:
                    continue
                for m in re.finditer(rf"\b{re.escape(tok)}\b",
                                     prefix):
                    ends.append(m.end())
        if not ends:
            continue
        name_end = max(ends)
        if not _WOUND_ADJACENT_MIDDLE_RE.match(
                prefix[name_end:]):
            continue
        if best is None or name_end > best[0]:
            best = (name_end, rec)
    return best[1] if best is not None else None


def _check_group_claims(body: str, feed: dict[str, Any]) -> None:
    """Raise ValueError when the entry claims all (or none) of the
    dwarves share a condition the feed's counts contradict."""
    counts: dict[str, dict[str, Any]] = {}
    for g in _as_list(feed.get("group_counts")):
        if isinstance(g, dict) and isinstance(g.get("key"), str):
            counts[g["key"]] = g
    # Name tokens for the per-dwarf wound check below (same
    # uniqueness rule as the featured-dwarf check: a shared token
    # names no one in particular).
    token_counts: dict[str, int] = {}
    for r in _as_list(feed.get("dwarves")):
        if isinstance(r, dict):
            for tok in _name_tokens(r.get("name") or ""):
                token_counts[tok] = token_counts.get(tok, 0) + 1
    if not counts:
        return
    lowered = body.lower()
    # The gap between the quantifier and the verb must not contain
    # an exception ("but Ral", "except Ral", "all but one") —
    # "every dwarf but Ral is wounded" is TRUE when six of seven
    # are wounded, and the corrected 04-01 entry says exactly
    # that. The tempered token refuses to cross but/except/save.
    gap = r"(?:(?!\b(?:but|except|save)\b)[^.!?,\n]){0,45}"
    for key, keyword in _GROUP_KEYWORDS.items():
        g = counts.get(key)
        if g is None:
            continue
        verb = (rf"(?:{_GROUP_VERBS})\s+"
                r"(?:all\s+)?(?:carrying\s+|an?\s+)?"
                # "exactly one mark", "just one cut": an adverb
                # and a number between the verb and the condition
                # is still the same claim.
                r"(?:exactly\s+|just\s+|only\s+|really\s+)?"
                rf"(?:(?:{_NUMBER_WORD_RE})\s+)?")
        count = g.get("count")
        total = g.get("total")
        if not isinstance(count, int) or not isinstance(total, int):
            continue
        if count < total:
            pat = (rf"\b(all|every)\b{gap}\b{verb}"
                   rf"(?:{keyword})\b")
            if re.search(pat, lowered):
                raise ValueError(
                    f"diary AI entry claims all dwarves are "
                    f"{key} but only {count} of {total} "
                    f"are")
        if count > 0:
            pat = (r"\b(none|no dwarf|not a single dwarf|"
                   rf"not one dwarf)\b{gap}\b(?:{keyword})\b")
            m0 = re.search(pat, body, re.IGNORECASE)
            if m0:
                # A day-scoped none claim ("no dwarf was wounded
                # today") is checked against the day's truth, not
                # the all-time count (diary-wound-date-
                # attribution: on a zero day the true sentence
                # "no dwarf was wounded today" was rejected
                # against the all-time 7 — the day's true story
                # had no passing phrasing). Unmarked claims keep
                # the all-time check; a lite day has no day truth
                # and stays unverified, never guessed.
                if key == "wounded":
                    day_marked = re.search(
                        r"\b(?:today|this day)\b",
                        _sentence_text(body, m0.start(), m0.end()),
                        re.IGNORECASE) is not None
                    if day_marked:
                        day_dwarves = \
                            _newly_wounded_dwarf_count(feed)
                        if isinstance(day_dwarves, int):
                            if day_dwarves == 0:
                                continue
                            raise ValueError(
                                f"diary AI entry claims no dwarf "
                                f"was wounded today but the feed "
                                f"says {day_dwarves} newly "
                                f"wounded today")
                        continue
                raise ValueError(
                    f"diary AI entry claims no dwarf is {key} "
                    f"but {count} of {total} are")
    # Bare counts (the 04-05 gap): "seven wounds", "six wounded",
    # "six of the dwarves wounded", "six of my seven dwarves are
    # carrying wounds" — a number next to the condition, with no
    # all/every/none quantifier. The number must equal the feed's
    # count for that condition. The number comes from the scanner
    # (_find_numbers), not a regex, because the entry writes
    # numbers as words ("seven", "thirty-nine"). Guards: the
    # number and the keyword must be in the same short clause (no
    # sentence break, comma, semicolon, or "and" between them —
    # "six dwarves ate, and one was wounded" is not a claim that
    # six are wounded); a number followed by "apiece"/"each" is a
    # per-dwarf distribution ("one wound apiece" means each dwarf
    # has one, not that one dwarf is wounded) and is skipped.
    for value, start, end in _find_numbers(body):
        # Partitive guard (the 04-01 probe): in "Six of the seven
        # are carrying wounds", the SEVEN is the total, not the
        # count — the six before "of the" is the count, and it
        # gets its own check. A number preceded by "<number> of
        # the/my" is the total of a partitive, never a claim.
        before = lowered[max(0, start - 16):start]
        if re.search(rf"(?:{_NUMBER_WORD_RE})\s+of\s+"
                     r"(?:the|my)\s+$", before):
            continue
        after = lowered[end:end + 60]
        # The clause after the number, cut at the first sentence
        # break, comma, semicolon, or "and".
        cut = re.split(r"[.!?,\n;]|\band\b", after, maxsplit=1)[0]
        for key, keyword in _GROUP_KEYWORDS.items():
            g = counts.get(key)
            if g is None or not isinstance(g.get("count"), int):
                continue
            # A newness adjective between the number and the wound
            # noun ("eight new wounds") is a day-scoped claim —
            # the M1 end diary's "eight wounds" was the day's new
            # total, checked against the all-time 31. The same
            # adjective before a dwarf state ("two new wounded
            # dwarves") is a day-scoped DWARF claim — it used to
            # stay unmatched (the day-scoped dwarf count was not
            # the M1 fix's ground truth), and is now checked
            # against the day's newly-wounded dwarf count below.
            if key == "wounded":
                keyword_pat = (
                    rf"(?:{keyword}|(?:new|fresh)\s+"
                    r"(?:wounds?|wounding|injur(?:y|ies|ing)|"
                    r"marks?|cuts|bruis(?:e|es))|"
                    rf"(?:new|fresh|newly)\s+(?:{keyword}))")
            else:
                keyword_pat = rf"(?:{keyword})"
            m = re.match(
                rf"\s*(?:of\s+(?:the|my)\s+)?"
                # The inner total ("six of the SEVEN are ...") —
                # a bare number with no noun after it. It must be
                # consumable on its own: the old form required a
                # citizen noun after the inner number, so "seven
                # are carrying" matched nothing and a wrong "six"
                # in "Six of the seven are carrying wounds"
                # sailed through unchecked.
                rf"(?:(?:{_NUMBER_WORD_RE})\s+)?"
                # "dwarves?" does not match the singular "dwarf"
                # ("dwarve" is not a word) — the old form left
                # "one dwarf was wounded" entirely unchecked, the
                # most natural phrasing for a count of one.
                # "dwarfs?" covers dwarf/dwarfs; "dwarves" the
                # model's usual plural.
                rf"(?:(?:dwarfs?|dwarves|souls?|citizens?)\s+)?"
                rf"(?:(?:{_GROUP_VERBS})\s+"
                rf"(?:all\s+)?(?:carrying\s+|an?\s+)?)?"
                rf"{keyword_pat}\b", cut)
            if not m:
                continue
            # "one wound apiece" / "two cuts each" is per-dwarf.
            tail = cut[m.end():m.end() + 12]
            if re.match(r"\s*(?:apiece|each)\b", tail):
                continue
            if key == "wounded":
                # VG-38: a bare injury count is not a
                # wounded-dwarf count. "two wounds", "three
                # cuts", "carrying two wounds" name wounds, and
                # the feed's wounded count is wounded citizens
                # — comparing the two rejected every entry that
                # mentioned the wound count while one citizen
                # carried 2+ wounds. A number is a dwarf claim
                # only when a dwarf noun or a linking verb joins
                # it to the condition ("two wounded dwarves",
                # "two dwarves are wounded"), or when the word
                # itself is a dwarf state ("six wounded"). A
                # bare instance noun ("two wounds") — or a
                # participle modifying one ("two cutting
                # wounds") — is an injury count: checked
                # against the feed's total wound count when the
                # feed carries one, skipped when it does not
                # (no ground truth, no guess — the rebuild's
                # snapshot counts carry no wound total).
                span = m.group(0)
                has_dwarf = re.search(
                    r"\b(?:dwarfs?|dwarves|souls?|citizens?)\b",
                    span) is not None
                has_verb = re.search(
                    rf"\b(?:{_GROUP_VERBS})\b", span) is not None
                kw = span.rsplit(None, 1)[-1] if span.strip() \
                    else ""
                after_kw = re.match(r"\s*([a-z]+)",
                                    cut[m.end():])
                if (not has_dwarf and not has_verb
                        and (kw in _WOUND_NOUN_WORDS
                             or (after_kw is not None
                                 and after_kw.group(1)
                                 in _WOUND_NOUN_WORDS))):
                    total = g.get("wound_total")
                    dwarf = _wound_dwarf_in_sentence(
                        body, start, end, feed, token_counts)
                    if dwarf is None:
                        # A wound list names several dwarves, so
                        # the single-dwarf rule above returns
                        # None — but the number may still be one
                        # dwarf's own count ("Aban Godensat
                        # carries eight wounds, Zuntîr Avuzsebsúr
                        # five, ..."): the M1 end diary failed
                        # exactly there, Aban's true 8 against
                        # the fort's 31.
                        dwarf = _wound_dwarf_adjacent(
                            body, start, end, feed, token_counts)
                    if dwarf is not None and isinstance(
                            dwarf.get("wounds"), int):
                        # Per-dwarf, not fort-total: the number
                        # sits in this dwarf's sentence, so it is
                        # this dwarf's count — still strict, just
                        # against the right ground truth. A wrong
                        # per-dwarf count fails here, it does not
                        # fall through to the fort total.
                        name = dwarf.get("name") or "a dwarf"
                        if value != dwarf["wounds"]:
                            raise ValueError(
                                f"diary AI entry claims {name} "
                                f"carries {value} wounds but the "
                                f"feed says {name} carries "
                                f"{dwarf['wounds']}")
                        continue
                    # A day-scoped claim ("eight new wounds",
                    # "eight wounds today") is checked against
                    # the day's new-wound total, with the
                    # all-time total as the other true reading:
                    # "thirty-one wounds in total today" is the
                    # all-time number as of today, not a day
                    # claim, and still passes. Totality wins over
                    # the day reading: "eight wounds in all
                    # today" states the fort total, not the day's
                    # new wounds. A day-marked number equal to
                    # neither is wrong under both readings and
                    # fails naming both. No day total in the feed
                    # (a lite day) means no ground truth —
                    # skipped, the same convention as a missing
                    # wound_total below.
                    totality = re.search(
                        rf"\b(?:{_WOUND_TOTAL_WORDS})\b",
                        _sentence_text(body, start, end),
                        re.IGNORECASE) is not None
                    day_marked = (
                        not totality
                        and (re.search(r"\b(?:new|fresh)\b", span)
                             is not None
                             or re.search(
                                 r"\b(?:today|this day)\b",
                                 cut[m.end():]) is not None))
                    new_today = feed.get("wounds_new_today")
                    if day_marked:
                        if isinstance(new_today, int):
                            if value != new_today and (
                                    not isinstance(total, int)
                                    or value != total):
                                detail = (
                                    f" ({total} in total)"
                                    if isinstance(total, int)
                                    else "")
                                raise ValueError(
                                    f"diary AI entry claims "
                                    f"{value} new wounds but the "
                                    f"feed says {new_today} new "
                                    f"today{detail}")
                        continue
                    if isinstance(total, int) \
                            and value != total:
                        raise ValueError(
                            f"diary AI entry claims {value} "
                            f"wounds but the feed says {total}")
                    continue
            if key == "wounded":
                # A day-scoped DWARF claim ("one dwarf was
                # wounded today", "two new wounded dwarves") is
                # checked against the day's newly-wounded dwarf
                # count, with the all-time count as the other
                # true reading — the same shape as the wound-noun
                # branch above (diary-wound-date-attribution,
                # 337-03-09/03-21: the model counted the previous
                # day's first-recorded threads — Edëm, then Etur
                # + Dodók — as "1/2 wounded", and the validator
                # could only check the all-time 7/10). Totality
                # wins over the day reading. A day-marked number
                # equal to neither is wrong under both readings
                # and fails naming both. No day truth in the feed
                # (a lite day) means no ground truth — skipped,
                # the same convention as a missing wound_total
                # above.
                totality = re.search(
                    rf"\b(?:{_WOUND_TOTAL_WORDS})\b",
                    _sentence_text(body, start, end),
                    re.IGNORECASE) is not None
                day_marked = (
                    not totality
                    and (re.search(r"\b(?:new|fresh|newly)\b",
                                   span) is not None
                         or re.search(
                             r"\b(?:today|this day)\b",
                             cut[m.end():]) is not None))
                day_dwarves = _newly_wounded_dwarf_count(feed)
                if day_marked:
                    if isinstance(day_dwarves, int):
                        if value != day_dwarves and (
                                value != g["count"]):
                            raise ValueError(
                                f"diary AI entry claims {value} "
                                f"{'dwarf' if value == 1
                                  else 'dwarves'} newly wounded "
                                f"today but the feed says "
                                f"{day_dwarves} newly wounded "
                                f"today ({g['count']} wounded in "
                                f"total)")
                    continue
            if value != g["count"]:
                raise ValueError(
                    f"diary AI entry claims {value} {key} but "
                    f"the feed says {g['count']} of {g['total']} "
                    f"are")
    # Bare zero: "no wounds", "not a single wound".
    for key, keyword in _GROUP_KEYWORDS.items():
        g = counts.get(key)
        if g is None or not isinstance(g.get("count"), int) \
                or g["count"] == 0:
            continue
        m0 = re.search(
            rf"\b(?:no|not a single)\s+({keyword})\b",
            body, re.IGNORECASE)
        if m0:
            # A day-scoped zero ("no wounds today", "no wounded
            # dwarf today") is checked against the day's truth,
            # not the all-time count (diary-wound-date-
            # attribution: the zero day's true sentence had no
            # passing phrasing). The matched word tells which
            # truth: a wound noun ("wounds") is the day's new
            # wound total, a dwarf state ("wounded") is the
            # day's newly-wounded dwarf count. "No NEW wounds"
            # never reaches here — "new" breaks the pattern —
            # and already passes via the day branch above.
            if key == "wounded":
                sent_start = _sentence_start(body, m0.start())
                sentence = _sentence_text(
                    body, m0.start(), m0.end())
                after_match = sentence[m0.end() - sent_start:]
                if re.search(r"\b(?:today|this day)\b",
                             after_match, re.IGNORECASE):
                    word = (m0.group(1) or "").lower()
                    if word in _WOUND_NOUN_WORDS:
                        day_n = feed.get("wounds_new_today")
                        if isinstance(day_n, int):
                            if day_n == 0:
                                continue
                            raise ValueError(
                                f"diary AI entry claims no new "
                                f"wounds today but the feed says "
                                f"{day_n} new today")
                        continue
                    day_dwarves = \
                        _newly_wounded_dwarf_count(feed)
                    if isinstance(day_dwarves, int):
                        if day_dwarves == 0:
                            continue
                        raise ValueError(
                            f"diary AI entry claims no dwarf was "
                            f"wounded today but the feed says "
                            f"{day_dwarves} newly wounded today")
                    continue
            raise ValueError(
                f"diary AI entry claims no dwarf is {key} but "
                f"{g['count']} of {g['total']} are")


def _queued_job_totals(decisions: list[dict[str, Any]]
                       ) -> tuple[dict[str, int], dict[str, int],
                                  int]:
    """Queued jobs from the feed's decisions: ({job: count},
    {location: count}, grand total). Same source as the prompt's
    "Queued at ..." rendering (same _QUEUE_PHRASE), so the
    validator and the model agree on the numbers. A decision
    whose phrase does not parse is not a queue_job the prompt
    showed — it is skipped, never guessed."""
    per_job: dict[str, int] = {}
    per_loc: dict[str, int] = {}
    total = 0
    for dec in _as_list(decisions):
        if not isinstance(dec, dict):
            continue
        if dec.get("action") != "queue_job":
            continue
        phrase = clean_diary_text(
            dec.get("decision") or dec.get("action") or "")
        m = _QUEUE_PHRASE.match(phrase)
        if not m:
            continue
        job, n, loc = m.group(1), int(m.group(2)), m.group(3)
        per_job[job] = per_job.get(job, 0) + n
        per_loc[loc] = per_loc.get(loc, 0) + n
        total += n
    return per_job, per_loc, total


# Job nouns the entry uses, mapped to the queue_job names the
# feed carries. Only these three are checked: they are the ones
# the 04-01 and 04-05 entries got wrong (beds, barrels, brews).
# Any other job the entry names is not checked — the validator
# does not guess a mapping it was not given.
_JOB_NOUNS = {
    "bed": "make_bed", "beds": "make_bed",
    "barrel": "make_barrel", "barrels": "make_barrel",
    "brew": "brew", "brews": "brew",
    "brewing": "brew", "brewings": "brew",
}

_STOCK_WORDS = ("drink", "food", "wood", "stone")
_CITIZEN_WORDS = ("dwarf", "dwarves", "citizen", "citizens",
                  "soul", "souls")


def _sentence_end(text: str, pos: int) -> int:
    """Index just past the next sentence break at or after pos
    (or pos + 120 when the sentence runs long — the job-context
    check needs the whole sentence, and the number's own clause
    can sit well before the word "queue")."""
    ends = [i for i in (text.find(".", pos), text.find("!", pos),
                        text.find("?", pos), text.find("\n", pos))
            if i != -1]
    end = min(ends) + 1 if ends else len(text)
    return min(end, pos + 120)


def _check_numbers(body: str, feed: dict[str, Any]) -> None:
    """Raise ValueError when the entry states a number the feed
    contradicts. The feed is the ground truth (the same facts the
    model was shown): the ledger's start/end stocks, the group
    counts (already covered by _check_group_claims — this function
    does stocks, population, arrivals, and queued jobs), the
    summary's arrivals, and the queued-job totals. A number the
    feed cannot verify (no ledger value for that metric, no
    queue_job decisions at all) is skipped, never guessed — the
    validator checks stated numbers against given facts, and
    silence where there are no facts. Numbers are read as words
    as well as digits: the 04-05 entry wrote "thirty-nine",
    "thirty-two", "a hundred and twenty-four", and every one of
    them was an old entry's number, not the run's."""
    summary = _as_dict(feed.get("summary"))
    start = _as_dict(summary.get("stocks_start"))
    end = _as_dict(summary.get("stocks_end"))
    lowered = body.lower()

    def _num(v: Any) -> int | None:
        return v if type(v) is int else None

    # -- stocks: a number after a stock word in the same sentence.
    # The marker between the stock word and the number says which
    # end it is: "from" is the day's start, "to"/"at"/"up to" and
    # the rest are the day's end, and a number hard against the
    # stock word ("drink 68") is the end. A number with no marker
    # in the gap is skipped — it may be a mid-day value the feed
    # does not carry, and the validator does not guess.
    for value, num_start, num_end in _find_numbers(body):
        window = lowered[max(0, num_start - 160):num_start]
        # The stock word must be in the same sentence as the
        # number: a sentence break between them means the number
        # belongs to another sentence's claim.
        sent = max(window.rfind("."), window.rfind("!"),
                   window.rfind("?"), window.rfind("\n"))
        window = window[sent + 1:]
        metric = None
        metric_at = -1
        for word in _STOCK_WORDS:
            at = window.rfind(word)
            if at > metric_at:
                metric_at, metric = at, word
        if metric is None:
            continue
        gap = window[metric_at + len(metric):]
        # Last marker in the gap wins ("went from thirty-eight
        # down to thirty-three": the 38 is "from", the 33 is "to").
        markers = [(m.start(), m.group(0)) for m in re.finditer(
            r"\b(from|to|at|holds?|sits?|stands?|remains?|now|"
            r"left|around|about)\b", gap)]
        if not markers:
            if gap.strip(" :") == "":
                # "drink 68": hard against the stock word.
                which = "end"
            else:
                continue
        else:
            which = ("start" if markers[-1][1] == "from"
                     else "end")
        actual = _num((start if which == "start" else end)
                      .get(metric))
        if actual is None:
            continue
        if value != actual:
            raise ValueError(
                f"diary AI entry says {metric} {value} ({which}) "
                f"but the feed says {metric} {actual}")
    # -- stocks: zero claims ("no drink left", "drink ran out").
    for m in re.finditer(
            r"\bno\s+(drink|food|wood|stone)\b(?:\s+left)?"
            r"|\b(drink|food|wood|stone)\s+ran out\b"
            r"|\bran out of\s+(drink|food|wood|stone)\b"
            r"|\bnot a drop of\s+(drink|food|wood|stone)\b",
            lowered):
        metric = next(g for g in m.groups() if g)
        actual = _num(end.get(metric))
        if actual is None:
            continue
        if actual != 0:
            raise ValueError(
                f"diary AI entry says no {metric} left but the "
                f"feed says {metric} {actual}")
    # -- stocks: zero claims phrased with a pronoun ("the last
    # of it ran out", LP-8 129-05-18: the sentence names the
    # stock — "seventeen units of food" — but "it" stands in for
    # it at "ran out", so the adjacent-word regex above never
    # fires and the entry passed with a contradiction in it).
    # A sentence that names a stock and says it ran out is a
    # zero claim about that stock, whatever word does the
    # running out. Strict by design: a same-day "ran out" with
    # a non-zero ledger end is a contradiction, and a reject
    # only skips the day — a false accept writes the lie.
    for m in re.finditer(r"\bran out\b", lowered):
        sent_start = max(lowered.rfind(".", 0, m.start()),
                         lowered.rfind("!", 0, m.start()),
                         lowered.rfind("?", 0, m.start()),
                         lowered.rfind("\n", 0, m.start()))
        sentence = lowered[sent_start + 1:_sentence_end(lowered,
                                                         m.end())]
        for word in _STOCK_WORDS:
            if not re.search(rf"\b{word}\b", sentence):
                continue
            actual = _num(end.get(word))
            if actual is None or actual == 0:
                continue
            raise ValueError(
                f"diary AI entry says {word} ran out but the "
                f"feed says {word} {actual}")
    # -- population: a number hard against a citizen noun.
    # Guard (the 04-01 probe): "Six dwarves carried wounds" is
    # a wound count, not a population count — when a group
    # condition word follows the noun in the same clause, the
    # number belongs to the group check, not this one. Without
    # the guard the population check fires first on a sentence
    # the group check already accepts.
    pop = _num(end.get("population"))
    if pop is None:
        pop = _num(start.get("population"))
    if pop is not None:
        for value, num_start, num_end in _find_numbers(body):
            after = lowered[num_end:num_end + 14]
            m = re.match(r"\s*(dwarf|dwarves|citizen|citizens|"
                         r"soul|souls)\b", after)
            if not m:
                continue
            rest = lowered[num_end + m.end():
                           num_end + m.end() + 40]
            clause = re.split(r"[.!?,\n;]|\band\b", rest,
                              maxsplit=1)[0]
            if any(re.search(rf"\b(?:{kw})\b", clause)
                   for kw in _GROUP_KEYWORDS.values()):
                continue
            if value != pop:
                raise ValueError(
                    f"diary AI entry says {value} "
                    f"{m.group(1)} but the feed says {pop} "
                    f"citizens")
    # -- arrivals: "three new citizens", "three migrants arrived".
    arrivals = summary.get("arrivals")
    if type(arrivals) is int:
        for value, num_start, num_end in _find_numbers(body):
            after = lowered[num_end:num_end + 30]
            m = re.match(
                r"\s*new\s+(?:dwarf|dwarves|citizen|citizens|"
                r"soul|souls|migrant|migrants|newcomer|newcomers)\b"
                r"|\s*(?:dwarf|dwarves|citizen|citizens|soul|souls|"
                r"migrant|migrants|newcomer|newcomers)\s+"
                r"(?:arrived|joined|came)\b", after)
            if m and value != arrivals:
                raise ValueError(
                    f"diary AI entry says {value} new arrivals "
                    f"but the feed says {arrivals}")
    # -- queued jobs: "one job" in a queue context, and per-type
    # counts ("two beds ... in the queue"). The totals are the
    # feed's queue_job decisions (same source as the prompt's
    # "Queued at ..." lines). No queue_job decisions in the feed
    # means no ground truth — skip, do not guess.
    per_job, per_loc, total = _queued_job_totals(
        summary.get("decisions") or [])
    if total:
        for value, num_start, num_end in _find_numbers(body):
            after = lowered[num_end:num_end + 16]
            if not re.match(r"\s*jobs?\b", after):
                continue
            sent_start = max(lowered.rfind(".", 0, num_start),
                             lowered.rfind("!", 0, num_start),
                             lowered.rfind("?", 0, num_start),
                             lowered.rfind("\n", 0, num_start))
            sentence = lowered[sent_start + 1:
                               _sentence_end(lowered, num_end)]
            if not re.search(
                    r"\b(set|put|queued?|started|going)\b",
                    sentence):
                continue
            # A named workshop scopes the claim to that
            # location's total; a generic "one of the workshops"
            # is the grand total.
            expect = total
            for loc, n in per_loc.items():
                if loc.lower() in sentence:
                    expect = n
                    break
            if value != expect:
                raise ValueError(
                    f"diary AI entry says {value} "
                    f"{'job' if value == 1 else 'jobs'} queued "
                    f"but the feed says {expect}")
        for value, num_start, num_end in _find_numbers(body):
            after = lowered[num_end:num_end + 16]
            m = re.match(r"\s*(bed|beds|barrel|barrels|brew|brews|"
                         r"brewing|brewings)\b", after)
            if not m:
                continue
            sent_start = max(lowered.rfind(".", 0, num_start),
                             lowered.rfind("!", 0, num_start),
                             lowered.rfind("?", 0, num_start),
                             lowered.rfind("\n", 0, num_start))
            sentence = lowered[sent_start + 1:
                               _sentence_end(lowered, num_end)]
            if not re.search(r"\bqueue", sentence):
                continue
            job = _JOB_NOUNS[m.group(1)]
            expect = per_job.get(job, 0)
            if value != expect:
                raise ValueError(
                    f"diary AI entry says {value} {m.group(1)} "
                    f"queued but the feed says {job} x{expect}")


def _ledger_echo(body: str) -> str | None:
    """The ledger-formatted stock item in a model's entry, if any:
    a `Label: <number>` item (Drink/Food/Wood/Stone/Citizens/
    Souls) — the machine-readable ledger line ("Drink: 38 -> 35
    Food: 32 Wood: 124 Stone: 0 Citizens: 7"), echoed into the
    prose. Returns the first matched item, else None. The ledger
    line is the WRITER's record: write_ai_entry appends it after
    validation, so a model that writes even one item of it stores
    the line twice (three times when it echoes it twice, as
    129-07-18 did) — and a rewrite can never remove the extra
    copy, since the entry is replaced whole. Rejecting the echo is
    what keeps the stored entry to exactly one ledger line: the
    one emission point is the append in write_ai_entry, and this
    check is its guard, not a dedup filter on rendered text
    (nothing is stripped post-hoc; a bad entry is rejected and
    rewritten). Prose without the colon form ("Drink fell from
    thirty-eight to thirty-five", "Drink 38") never matches: the
    number checks own those. Non-string input returns None (the
    validator already established the body is a string; this is a
    pure text check, never a crash)."""
    if not isinstance(body, str):
        return None
    m = _LEDGER_ITEM_RE.search(body)
    return m.group(0) if m else None


def _split_sentences(body: str) -> list[str]:
    """The body's sentences, split on terminal punctuation. A run
    of . ! ? is one break ("..." ends one sentence, not three).
    Diary prose writes numbers as words and never uses
    abbreviations, so no decimal or abbreviation guard is
    needed. A non-string body returns [] (the validator already
    established the body is a string; this is a pure text check,
    never a crash)."""
    if not isinstance(body, str):
        return []
    return [s.strip() for s in re.split(r"[.!?]+", body)
            if s.strip()]


# Re-check 8 blind spots (R3-P1-4): the validator passed 13/13
# while re-check 8 failed 2/13, because it could not check
# relationship direction, stock-interval dating, or quiet-day
# shape. The three checks below close those gaps, one per blind
# spot. Each fails the entry the way the existing validator
# failures do (a diary_error, day skipped, tick continues).
# Every check skips when its feed signal is absent: no ground
# truth, no guess.

# A "close friend" claim is directional: the feed's social ties
# are one-way (Zulban counts Lor a close friend; Lor counts
# Zulban a friend), so "A and B are close friends" is false
# when either direction is weaker, and "A counts B a close
# friend" is false when A's tie to B is weaker. A kindred spirit
# (love >= 100) is closer than a close friend, so it satisfies
# a close-friend claim. A tie the feed does not carry at all is
# no signal: the feed is lossy, and silence is not a
# contradiction -- only a present-but-weaker label fails.
_CLOSE_LABELS = frozenset({"close friend", "kindred spirit"})


def _mentioned_dwarves(sentence: str, dwarves: list[dict[str, Any]],
                       token_counts: dict[str, int]
                       ) -> list[tuple[dict[str, Any], int, int]]:
    """[(record, start, end)] for every occurrence of each feed
    dwarf named in the lowered sentence, by full name or by a
    single token of their name that no other dwarf in the feed
    shares (the same rule _dwarf_named uses: a shared token names
    no one in particular). All occurrences are returned, not just
    the first: a dwarf can appear twice in one sentence ("Lor
    Mebzuthkin ... who counts Lor a close friend"), and the
    directional patterns need the occurrence in the right span.
    A full name beats its own token at the same spot."""
    out: list[tuple[dict[str, Any], int, int]] = []
    for r in dwarves:
        name = r.get("name") or ""
        if not isinstance(name, str) or not name:
            continue
        low = name.lower()
        spans = [(m.start(), m.end()) for m in re.finditer(
            re.escape(low), sentence)]
        if not spans:
            for tok in _name_tokens(name):
                t = tok.lower()
                if token_counts.get(t, 0) != 1:
                    continue
                spans = [(m.start(), m.end()) for m in re.finditer(
                    rf"\b{re.escape(t)}\b", sentence)]
                if spans:
                    break
        out.extend((r, s, e) for s, e in spans)
    out.sort(key=lambda p: p[1])
    return out


def _tie_label(record: dict[str, Any], target: dict[str, Any],
               token_counts: dict[str, int]) -> str | None:
    """The label of record's social tie to target, or None when
    the feed carries no such tie. A tie names its target by full
    name; a token unique to the target also matches (the feed's
    names and the entry's names are the same strings)."""
    target_name = target.get("name") or ""
    if not isinstance(target_name, str) or not target_name:
        return None
    target_low = target_name.lower()
    unique = {tok.lower() for tok in _name_tokens(target_name)
              if token_counts.get(tok.lower(), 0) == 1}
    for tie in _as_list(record.get("social")):
        if not isinstance(tie, dict):
            continue
        label = tie.get("label")
        if not isinstance(label, str):
            continue
        tname = tie.get("name") or ""
        if not isinstance(tname, str) or not tname:
            continue
        tlow = tname.lower()
        if tlow == target_low:
            return label.lower()
        if any(re.search(rf"\b{re.escape(t)}\b", tlow)
               for t in unique):
            return label.lower()
    return None


def _directional_close_claims(
        sentence: str, mentioned: list[tuple[dict[str, Any], int, int]]
        ) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """(counter, target) pairs for "close friend" claims in the
    lowered sentence whose direction the grammar states: "A
    counts B a close friend", "B, whom A counts a close friend",
    "B, who counts A a close friend", "A's close friend B", and
    "B, a close friend of A". A claim whose counter or target
    cannot be resolved to a feed dwarf is not returned: a
    pronoun counter ("his close friend Rakust") has no
    antecedent the validator can see, so it is uncheckable, not
    a pass and not a fail."""
    claims: list[tuple[dict[str, Any], dict[str, Any]]] = []

    def _nearest_before(pos: int, exclude: Any = None
                        ) -> dict[str, Any] | None:
        before = [r for r, _s, e in mentioned
                  if e <= pos and r is not exclude]
        return before[-1] if before else None

    def _in_span(start: int, end: int, exclude: Any = None
                 ) -> list[dict[str, Any]]:
        return [r for r, s, _e in mentioned
                if s >= start and s < end and r is not exclude]

    for m in re.finditer(r"\bcounts\b", sentence):
        cf = sentence.find("close friend", m.end())
        if cf == -1:
            continue
        counter = _nearest_before(m.start())
        if counter is None:
            continue
        targets = _in_span(m.end(), cf, exclude=counter)
        if not targets:
            # "B, whom A counts a close friend": the target sits
            # before "counts" with the counter (the relative
            # pronoun's antecedent), not after it.
            other = _nearest_before(m.start(), exclude=counter)
            if other is not None:
                targets = [other]
        for t in targets:
            claims.append((counter, t))
    for m in re.finditer(r"'s\s+close friends?\b", sentence):
        owner = _nearest_before(m.start())
        if owner is None:
            continue
        after = _in_span(m.end(), len(sentence), exclude=owner)
        if after:
            claims.append((owner, after[0]))
            continue
        before = _nearest_before(m.start(), exclude=owner)
        if before is not None:
            claims.append((owner, before))
    for m in re.finditer(r"close friends?\s+of\b", sentence):
        target = _nearest_before(m.start())
        if target is None:
            continue
        span_end = len(sentence)
        for stop in (",", ";"):
            at = sentence.find(stop, m.end())
            if at != -1:
                span_end = min(span_end, at)
        counters = _in_span(m.end(), span_end, exclude=target)
        if counters:
            claims.append((counters[0], target))
    return claims


def _check_relationships(body: str, feed: dict[str, Any]) -> None:
    """Raise ValueError when the entry states a close friendship
    the feed's directional ties contradict (re-check 8, 06-22:
    "Lor and Zulban are close friends" passed while the feed has
    Zulban counting Lor a close friend and Lor counting Zulban a
    friend). Mutual claims need both directions close; a stated
    direction needs that direction close. Only "close friend"
    claims are checked: a plain "friends" claim is loose prose,
    and the feed's weaker labels (acquaintance, long-term
    acquaintance) are not friendship claims at all."""
    dwarves = [r for r in _as_list(feed.get("dwarves"))
               if isinstance(r, dict)]
    if not dwarves:
        return
    token_counts: dict[str, int] = {}
    for r in dwarves:
        name = r.get("name") or ""
        if not isinstance(name, str):
            continue
        for tok in _name_tokens(name):
            t = tok.lower()
            token_counts[t] = token_counts.get(t, 0) + 1
    lowered = body.lower() if isinstance(body, str) else ""
    for sentence in _split_sentences(lowered):
        if "close friend" not in sentence:
            continue
        mentioned = _mentioned_dwarves(sentence, dwarves,
                                        token_counts)
        claims = _directional_close_claims(sentence, mentioned)
        if claims:
            for counter, target in claims:
                label = _tie_label(counter, target, token_counts)
                if label is None or label in _CLOSE_LABELS:
                    continue
                raise ValueError(
                    f"diary AI entry says "
                    f"{counter.get('name')} counts "
                    f"{target.get('name')} a close friend but the "
                    f"feed has {counter.get('name')} counting "
                    f"{target.get('name')} a {label}")
            continue
        if "close friends" not in sentence:
            # Singular "close friend" with no resolvable
            # direction (a pronoun counter, a bare mention):
            # uncheckable, not a pass. The mutual form is
            # always plural, so nothing checkable is skipped.
            continue
        named = [r for r, _s, _e in mentioned]
        seen: set[str] = set()
        pairs: list[tuple[dict[str, Any], dict[str, Any]]] = []
        for i, a in enumerate(named):
            for b in named[i + 1:]:
                if a is b:
                    continue
                key = (str(a.get("name")), str(b.get("name")))
                if key in seen:
                    continue
                seen.add(key)
                pairs.append((a, b))
        if not pairs:
            continue
        checked = False
        for a, b in pairs:
            for counter, target in ((a, b), (b, a)):
                label = _tie_label(counter, target, token_counts)
                if label is None:
                    continue
                checked = True
                if label not in _CLOSE_LABELS:
                    raise ValueError(
                        f"diary AI entry says "
                        f"{a.get('name')} and {b.get('name')} are "
                        f"close friends but the feed has "
                        f"{counter.get('name')} counting "
                        f"{target.get('name')} a {label}")
        if not checked:
            # No direction carries a tie in the feed: no signal.
            continue


def _check_pet_owners(body: str, feed: dict[str, Any]) -> None:
    """Raise ValueError when the entry gives a named pet the
    wrong owner. Ground truth: the feed's pet_deaths (owner
    from the pet_owner relation, resolved before the pet
    vanished) plus living dwarves' pet relations. Only the
    explicit "<Owner>'s pet" form naming a known pet in the
    same sentence is checked; a pet the feed does not carry
    is no signal, never a guess."""
    known: dict[str, str] = {}
    for d in _as_list(_as_dict(feed.get("events")).get(
            "pet_deaths")):
        if isinstance(d, dict) and d.get("name") \
                and d.get("owner"):
            known[str(d["name"]).lower()] = str(d["owner"])
    dwarves = [r for r in _as_list(feed.get("dwarves"))
               if isinstance(r, dict)]
    for r in dwarves:
        for rel in _as_list(r.get("relations")):
            if isinstance(rel, dict) \
                    and rel.get("type") == "pet" \
                    and rel.get("name") and r.get("name"):
                known.setdefault(str(rel["name"]).lower(),
                                 str(r["name"]))
    if not known or not isinstance(body, str):
        return
    # Owner candidates: every feed dwarf + every known owner,
    # by full name and by unique first token.
    candidates: dict[str, str] = {}
    names = [str(r["name"]) for r in dwarves if r.get("name")]
    names += list(known.values())
    first_counts: dict[str, int] = {}
    for n in names:
        toks = _name_tokens(n)
        if toks:
            first_counts[toks[0].lower()] = \
                first_counts.get(toks[0].lower(), 0) + 1
    for n in names:
        candidates[n.lower()] = n
        toks = _name_tokens(n)
        if toks and first_counts.get(toks[0].lower()) == 1:
            candidates[toks[0].lower()] = n
    for sentence in _split_sentences(body.lower()):
        pets = [pet for pet in known if pet in sentence]
        if not pets:
            continue
        for m in re.finditer(r"'s\s+pet\b", sentence):
            before = sentence[:m.start()].rstrip()
            claimed = None
            for cand, full in candidates.items():
                if before.endswith(cand):
                    claimed = full
                    break
            if claimed is None:
                continue
            for pet in pets:
                if known[pet].lower() != claimed.lower():
                    raise ValueError(
                        f"diary AI entry calls {pet} "
                        f"{claimed}'s pet but the feed has "
                        f"{known[pet]} as its owner")


# A stock-change sentence ("Drink fell from nine to six") is
# either a same-day change -- the day's events account for it --
# or a ledger interval, which must carry both endpoint dates
# (re-check 8, 06-12: an undated 10-day interval presented as
# the day's change). Exact accounting is impossible from the
# feed: completions are clustered (one drinker can drink three
# times at one barrel and count once) and brews offset the drop
# (04-01: four drinks, drink down one). The checkable form is
# weak accounting: a decrease needs at least one same-day
# completion consuming the stock, an increase at least one
# producing it. Wood and stone have no unambiguous consuming or
# producing job in the feed, so they are not checked -- a
# wood/stone interval is uncheckable offline, not a pass.
_STOCK_CONSUMERS = {
    "drink": frozenset({"drink", "drink2"}),
    "food": frozenset({"eat"}),
}
_STOCK_PRODUCERS = {
    "drink": frozenset({"customreaction"}),
    "food": frozenset({"gatherplants", "fish"}),
}


def _stock_change_pairs(sentence: str
                        ) -> list[tuple[str, int, int, int, int,
                                        int, int]]:
    """[(stock, start, end, start_end, to_pos, end_end, end_pos)]
    for each "from <n> to <m>" stock change in the lowered
    sentence. The stock is the last drink/food word before the
    "from" (a sentence that never names its stock -- "The store
    dropped from thirteen to eleven" -- is unattributed and
    skipped). "none"/"nothing" read as zero ("to none by the
    20th"). Digit ordinals ("the 2nd") are dates, not numbers,
    and _find_numbers already skips them. A non-string sentence
    returns [] (never a crash on model output)."""
    if not isinstance(sentence, str):
        return []
    numbers: list[tuple[int, int, int]] = list(
        _find_numbers(sentence))
    for m in re.finditer(r"\b(?:none|nothing)\b", sentence):
        numbers.append((0, m.start(), m.end()))
    numbers.sort(key=lambda p: p[1])
    pairs: list[tuple[str, int, int, int, int, int, int]] = []
    for m in re.finditer(r"\bfrom\b", sentence):
        window = sentence[:m.start()]
        stock_at = -1
        stock = None
        for word in ("drink", "food"):
            at = window.rfind(word)
            if at > stock_at:
                stock_at, stock = at, word
        if stock is None:
            continue
        after_from = [n for n in numbers if n[1] > m.end()]
        if not after_from:
            continue
        start, start_s, start_e = after_from[0]
        to_m = re.search(r"\bto\b", sentence[start_e:])
        if not to_m:
            continue
        to_pos = start_e + to_m.start()
        after_to = [n for n in numbers if n[1] > to_pos + 2]
        if not after_to:
            continue
        end, end_s, end_e = after_to[0]
        pairs.append((stock, start, end, start_e, to_pos,
                      end_e, end_s))
    return pairs


def _endpoint_dated(sentence: str, num_end: int,
                    bound: int | None) -> bool:
    """Is there a digit ordinal ("2nd", "12th") after the endpoint
    number and before bound (the "to" for a start value, or 25
    characters out for an end value -- "at the end of the 12th"
    puts the ordinal 20 characters out, and a wider window would
    let a stray ordinal from another clause date the endpoint)?
    The date must ride with its own endpoint: an ordinal after
    the end value does not date the start ("from nine to six by
    the 12th" carries one date, not two)."""
    window = sentence[num_end:bound] if bound is not None \
        else sentence[num_end:num_end + 25]
    return re.search(r"\b\d+(?:st|nd|rd|th)\b", window) is not None


def _check_stock_intervals(body: str, feed: dict[str, Any]) -> None:
    """Raise ValueError when the entry states a stock change the
    day's events cannot account for without dating its interval
    (re-check 8, 06-12). A dated interval (both endpoints carry a
    day ordinal) passes whatever the events say; an undated one
    needs a completion moving that stock in that direction inside
    the ledger's window — this day or the next, because the
    ledger's end reaches the next day's end (live 336-05-13:
    drink rose 93 -> 103 on the ledger while the only brew
    completed the next day, diary_error 5532/5533). The values
    themselves are _check_numbers' job -- this check only asks
    whether the change is dated or accounted for."""
    events = feed.get("events")
    if not isinstance(events, dict):
        return
    counts: dict[str, int] = {}
    # The ledger's end reaches a full day past this day (the end
    # sample is the last at or before the NEXT day's end), so a
    # stock move the ledger reports for this day can be produced
    # by a completion on the next day. The feed carries those
    # under completions_next_day (build_diary_feed) and they count
    # here exactly like the day's own: the check still demands a
    # real recorded completion moving the stock in that
    # direction, in the same window the ledger already spans.
    # The prompt never renders them, so the model still narrates
    # this day only.
    for c in (_as_list(events.get("completions"))
              + _as_list(events.get("completions_next_day"))):
        if not isinstance(c, dict):
            continue
        job = c.get("job")
        if not isinstance(job, str):
            continue
        n = c.get("count")
        counts[job.lower()] = counts.get(job.lower(), 0) + (
            n if type(n) is int else 1)
    lowered = body.lower() if isinstance(body, str) else ""
    for sentence in _split_sentences(lowered):
        if "from" not in sentence or " to " not in sentence:
            continue
        for (stock, start, end, start_e, to_pos,
             end_e, _end_s) in _stock_change_pairs(sentence):
            if start == end:
                continue
            if _endpoint_dated(sentence, start_e, to_pos) \
                    and _endpoint_dated(sentence, end_e, None):
                continue
            jobs = (_STOCK_CONSUMERS[stock] if start > end
                    else _STOCK_PRODUCERS[stock])
            if any(counts.get(job, 0) > 0 for job in jobs):
                continue
            if start > end:
                missing = ("no drinking" if stock == "drink"
                           else "no eating")
            else:
                missing = ("no brewing" if stock == "drink"
                           else "no gathering or fishing")
            direction = "fell" if start > end else "rose"
            raise ValueError(
                f"diary AI entry says {stock} {direction} from "
                f"{start} to {end} but {missing} was recorded "
                f"today -- a stock change the day's events "
                f"cannot account for must carry both endpoint "
                f"dates")


def _day_is_quiet(feed: dict[str, Any]) -> bool:
    """Is this a quiet day -- nothing in the feed a sentence
    could be about except the stale record and anonymous routine?
    A day is NOT quiet when it has a report, a decision, distress,
    a death, an arrival or departure, a cancellation, a stock
    alert, or a threat; when a completion names the dwarf who did
    it (a named dwarf doing something today is the day's news,
    re-check 8, 06-12: as ate once today); when a thread
    records a same-day first sighting (re-check 8, 06-02: as's
    wound, first recorded today); or when a fresh per-dwarf
    record carries a featured dwarf (a change inside the day --
    a featured dwarf on a stale record is yesterday's news and
    does not count). Anonymous routine completions
    (drinking, eating, sleeping, gathering by "someone") do not
    make a day eventful: every re-check 8 eventless day carries
    them. has_events is deliberately NOT the gate: it is true
    whenever any completion exists, including anonymous routine
    ones, so it cannot tell a quiet day from an event day. A feed
    with no "events" section at all carries no signal and is not
    quiet (old hand-built feeds keep passing). Weather alone does
    not make a day eventful: it is background, not a deed."""
    events = feed.get("events")
    if not isinstance(events, dict):
        return False
    for key in ("reports", "cancellations", "arrivals",
                "departures", "deaths", "distress",
                "stock_alerts", "threats", "story_beats"):
        if _as_list(events.get(key)):
            return False
    for c in _as_list(events.get("completions")):
        if not isinstance(c, dict):
            continue
        if c.get("name") or _as_list(c.get("workers")):
            return False
    # A fresh per-dwarf record with a featured dwarf is today's
    # news, not a quiet day: featured means the dwarf's top change
    # since the previous sample is notable or major (a wound, a
    # stress move, a newly unmet need, a new relation), and fresh
    # means that change falls inside the day. A featured dwarf on
    # a stale record (re-check 8, 06-22: wounds first recorded
    # the day before) is yesterday's news and does not lift the
    # cap. TestAIWriter's GOOD entry is the live case: Olon's
    # stress rose and a Drink need appeared inside the day, and
    # the entry runs four sentences about it. A feed with no
    # feed_fresh flag carries no signal and stays quiet.
    if feed.get("feed_fresh") is True:
        for r in _as_list(feed.get("dwarves")):
            if isinstance(r, dict) and r.get("featured"):
                return False
    summary = _as_dict(feed.get("summary"))
    if _as_list(summary.get("decisions")):
        return False
    date = summary.get("date")
    if isinstance(date, str):
        for t in _as_list(feed.get("threads")):
            if isinstance(t, dict) and t.get("first_sighting") \
                    and t.get("since") == date:
                return False
    return True


def _check_quiet_day_shape(body: str, feed: dict[str, Any]) -> None:
    """Raise ValueError when a quiet day's entry runs past three
    sentences (re-check 8, 06-22: five sentences on a quiet day).
    The bar is two or three lines, then stop; the machine form is
    three sentences, the count the fixed entries all meet (06-20,
    06-22, 06-25, 06-27, 07-02, 07-04, 07-07 are two or three).
    Event days have no cap: only _day_is_quiet gates this."""
    if not _day_is_quiet(feed):
        return
    if not isinstance(body, str):
        return
    sentences = _split_sentences(body)
    if len(sentences) > 3:
        raise ValueError(
            f"diary AI entry has {len(sentences)} sentences on a "
            f"quiet day (no event, decision, or named deed in "
            f"the feed); a quiet day is two or three lines, "
            f"then stop")


# Diary quality shape (R3-P1-4, second pass): the prompt and
# docs/DIARY.md state three mechanically exact bars the validator
# could not see -- never lead with a stock level or a bare count,
# never repeat a sentence from a recent entry (or within the
# entry), and never close on a summary, a vow about tomorrow, or
# the standing drink-zero / a stock level. Each check is narrow
# on purpose: a stock CHANGE sentence is an event trace, not a
# level (the re-check 9 PASS entry for 125-04-02 closes "Drink
# went from thirty-five to thirty-three"), and a count sentence
# naming the dwarves it counts is dwarf-focus, not a spreadsheet
# (125-06-22 fixed opens with three named wounded dwarves).
_NUM_WORD = (
    r"(?:\d+|zero|one|two|three|four|five|six|seven|eight|"
    r"nine|ten|eleven|twelve|thirteen|fourteen|fifteen|"
    r"sixteen|seventeen|eighteen|nineteen|twenty|thirty|"
    r"forty|fifty|sixty|seventy|eighty|ninety)"
    r"(?:-(?:one|two|three|four|five|six|seven|eight|nine))?")
_STOCK_LEVEL_LEAD_RE = re.compile(
    r"^(?:the\s+|our\s+)?"
    r"(?:drink|food|wood|stone|stocks?|stores?|ledger|"
    r"population)\b[^.!?]*"
    r"\b(?:stands?|stood|sits?|sat|remains?|remained|"
    r"holds?|held)\b"
    r"|^(?:the\s+|our\s+)?"
    r"(?:drink|food|wood|stone|stocks?|stores?|ledger|"
    r"population)\b[^.!?]*"
    r"\b(?:is|was|are|were)\s+"
    r"(?:\d+|zero|one|two|three|four|five|six|seven|eight|"
    r"nine|ten|eleven|twelve|thirteen|fourteen|fifteen|"
    r"sixteen|seventeen|eighteen|nineteen|twenty|thirty|"
    r"forty|fifty|sixty|seventy|eighty|ninety|none|nothing|"
    r"low|high|empty|gone|unchanged|steady)\b",
    re.IGNORECASE)
_STOCK_CHANGE_RE = re.compile(
    r"\b(?:fell|rose|went|dropped|climbed|ran out|"
    r"from\b[^.!?]*\bto)\b", re.IGNORECASE)
_BANNED_CLOSE_RES = (
    (re.compile(r"^that (?:is|was) (?:the whole of )?the day\b",
                re.IGNORECASE),
     "a summary of the day"),
    (re.compile(r"^tomorrow i (?:will|mean|intend|shall)\b",
                re.IGNORECASE),
     "a vow about tomorrow"),
    (re.compile(r"^(?:there is no drink|the fort has no drink|"
                r"no drink (?:is )?(?:left|remains?))\b",
                re.IGNORECASE),
     "the drink-zero fact"),
)


def _normalized_sentence(sentence: str) -> str:
    """Case/punctuation-insensitive sentence form for the verbatim
    repeat check. Non-string input reads as empty."""
    if not isinstance(sentence, str):
        return ""
    return " ".join(re.findall(r"[^\W_]+", sentence.lower(),
                               flags=re.UNICODE))


def _check_entry_shape(body: str, feed: dict[str, Any]) -> None:
    """Raise ValueError on the exact shape bars above. Malformed
    feed sections (recent_entries not a list of dicts, a body that
    is not a string) are skipped, never a crash: the entry is
    untrusted model output and the feed is the ground truth only
    where it is well-formed."""
    if not isinstance(body, str) or not isinstance(feed, dict):
        return
    # A feed with neither an events section nor recent entries
    # is a hand-built partial feed (the number-check fixtures):
    # it carries no shape signal, so it skips -- the same
    # convention as _day_is_quiet. Every real feed from
    # build_diary_feed carries both.
    if not isinstance(feed.get("events"), dict) \
            and not isinstance(feed.get("recent_entries"), list):
        return
    sentences = _split_sentences(body)
    if not sentences:
        return
    first = sentences[0]
    if _STOCK_LEVEL_LEAD_RE.match(first) \
            and not _STOCK_CHANGE_RE.search(first):
        raise ValueError(
            "diary AI entry leads with a stock level -- lead "
            "with a dwarf doing something, something happening "
            "to a dwarf, or a decision, never a stock, a count, "
            "or the ledger")
    # A bare count lead: a number of citizens/dwarves with no
    # named dwarf in the sentence ("seven of the ten had no
    # work" is a spreadsheet, not a day). Naming the counted
    # dwarves makes it dwarf-focus and passes.
    dwarves = [r for r in _as_list(feed.get("dwarves"))
               if isinstance(r, dict)]
    token_counts: dict[str, int] = {}
    for r in dwarves:
        name = r.get("name")
        for tok in _name_tokens(name if isinstance(name, str)
                                else ""):
            token_counts[tok] = token_counts.get(tok, 0) + 1
    named_first = any(
        isinstance(r.get("name"), str) and r["name"]
        and _dwarf_named(first, r["name"],
                                       token_counts)
        for r in dwarves)
    # Static forms only: a numbered event ("four dwarves were
    # wounded today", "three new citizens arrived") is news,
    # not a spreadsheet, and passes.
    bare_count = re.match(
        rf"^{_NUM_WORD}\s+"
        rf"(?:of\s+(?:the\s+)?{_NUM_WORD}\s+)?"
        r"(?:citizens?|dwarves|souls?)\s+"
        r"(?:were|are|was|is|remain(?:ed|s)?)\s+"
        r"(?:in\s+(?:the\s+)?fort|here|idle|with\s+no\s+work)\b"
        rf"|^{_NUM_WORD}\s+of\s+the\s+{_NUM_WORD}\s+"
        r"(?:had\s+no\s+work|were\s+idle)\b"
        rf"|^the\s+fort\s+(?:has|had|holds?)\s+{_NUM_WORD}\s+"
        r"(?:citizens?|dwarves|souls?)\b",
        first, re.IGNORECASE)
    if not named_first and bare_count:
        raise ValueError(
            "diary AI entry leads with a bare count and no "
            "named dwarf -- a count without a name and a deed "
            "behind it is not a sentence")
    # Verbatim repeats: within the entry, and against the recent
    # entries the feed carries for continuity. Six words minimum
    # so a short honest line ("Nothing stirred but the wind")
    # is not a refrain, and the ledger fragment a recent body
    # ends with never counts.
    seen: set[str] = set()
    for sentence in sentences:
        norm = _normalized_sentence(sentence)
        if len(norm.split()) < 6:
            continue
        if norm in seen:
            raise ValueError(
                "diary AI entry repeats a sentence verbatim "
                f"({sentence!r}) -- say each fact once")
        seen.add(norm)
    recent: set[str] = set()
    for entry in _as_list(feed.get("recent_entries")):
        for sentence in _split_sentences(
                _as_dict(entry).get("body")):
            norm = _normalized_sentence(sentence)
            if len(norm.split()) >= 6:
                recent.add(norm)
    for sentence in sentences:
        if _normalized_sentence(sentence) in recent:
            raise ValueError(
                "diary AI entry repeats a sentence verbatim "
                f"from a recent entry ({sentence!r}) -- the "
                "recent entries are there so you know what has "
                "already been said, not so you can say it again")
    last = sentences[-1]
    for pattern, what in _BANNED_CLOSE_RES:
        if pattern.match(last):
            raise ValueError(
                f"diary AI entry closes on {what} -- end on a "
                "fact, not a line")
    if _STOCK_LEVEL_LEAD_RE.match(last) \
            and not _STOCK_CHANGE_RE.search(last):
        raise ValueError(
            "diary AI entry closes on a stock level -- the "
            "ledger line below the entry already carries the "
            "numbers; end on a fact about the dwarves")


def _validate_ai_entry(text: str, feed: dict[str, Any]) -> str:
    """Validate the model's diary prose. Returns the cleaned body.
    Raises ValueError when the output is unusable — the caller logs
    and skips the day rather than writing a bad entry."""
    body = (text or "").strip()
    # GLM Tier 1 diary: the old 120-char minimum rejected the most
    # compliant entry — the prompt says a quiet day is two or three
    # lines, then stop. 40 chars is two terse lines; anything
    # shorter is debris, not an entry.
    if len(body) < 40:
        raise ValueError(
            f"diary AI entry too short ({len(body)} chars)")
    if len(body) > 4000:
        raise ValueError(
            f"diary AI entry too long ({len(body)} chars)")
    lowered = body.lower()
    for pat in _AI_DEBRIS:
        if pat.lower() in lowered:
            raise ValueError(
                f"diary AI entry contains debris: {pat!r}")
    echo = _ledger_echo(body)
    if echo:
        raise ValueError(
            "diary AI entry restates the ledger line "
            f"({echo!r}): the ledger is appended by the writer, "
            "not written in the prose — mention a stock only in a "
            "sentence about a change, with the numbers as words")
    lines = [ln for ln in body.splitlines() if ln.strip()]
    list_lines = sum(
        1 for ln in lines
        if ln.lstrip().startswith(("- ", "* ", "• "))
        or re.match(r"^\d+[.)] ", ln.lstrip()))
    if lines and list_lines / len(lines) > 0.5:
        raise ValueError("diary AI entry reads as a list, not prose")
    featured = [r for r in feed["dwarves"] if r.get("featured")]
    if featured:
        # A token counts only when it belongs to one dwarf in the
        # feed (a shared first name names no one in particular).
        token_counts: dict[str, int] = {}
        for r in feed["dwarves"]:
            for tok in _name_tokens(r.get("name") or ""):
                token_counts[tok] = token_counts.get(tok, 0) + 1
        named = [r for r in featured
                 if r["name"] and _dwarf_named(body, r["name"],
                                               token_counts)]
        if not named:
            raise ValueError(
                "diary AI entry names none of the featured dwarves")
    _check_group_claims(body, feed)
    _check_numbers(body, feed)
    _check_relationships(body, feed)
    _check_pet_owners(body, feed)
    _check_stock_intervals(body, feed)
    _check_quiet_day_shape(body, feed)
    _check_entry_shape(body, feed)
    return body


# Rejected diary entries were never retained anywhere
# (diary-dwarf-form finding, d13ee23f): write_ai_entry kept the
# text in memory only, and the diary_error detail carried just
# the exception + traceback — the next investigation had to
# rebuild feeds from read-only .backup copies to learn what the
# model had claimed. The helpers below retain the rejected text
# in the raised error (which the callers log as the diary_error
# detail), BOUNDED: the failing sentence where the validator
# can name it, else a capped excerpt of the entry. This is
# observability only — the validator accepts exactly what it
# accepted before; nothing here changes a pass/fail.
_REJECTED_TEXT_MAX_CHARS = 500

# Words in a validator error too generic to tie a sentence to
# the failure ("diary", "entry", "claims", "says", "feed").
_REJECTED_STOPWORDS = frozenset({
    "diary", "entry", "claim", "claims", "says", "feed",
    "that", "this", "with", "from", "when", "which", "were",
    "have", "been", "into", "then", "than", "also", "must",
    "only", "after", "before", "today", "there", "here",
})


def _cap_rejected_text(text: str) -> str:
    """Cap a retained sentence/excerpt at
    _REJECTED_TEXT_MAX_CHARS, naming the cut."""
    if len(text) <= _REJECTED_TEXT_MAX_CHARS:
        return text
    return text[:_REJECTED_TEXT_MAX_CHARS].rstrip() \
        + " ... (truncated)"


def _rejected_excerpt(text: str, exc: Exception
                      ) -> tuple[str, str]:
    """(kind, text) retaining a rejected diary entry for the
    diary_error detail. ``kind`` is "sentence" when the
    validator's error names the failing sentence, else
    "excerpt" (the entry's first _REJECTED_TEXT_MAX_CHARS
    chars, whitespace-collapsed).

    A sentence counts as the failing one when the error quotes
    a fragment of it (the ledger echo, debris) or names one of
    its numbers AND shares a topical word with it — a bare
    number alone is not enough (the quiet-day error names "two
    or three" lines, and any sentence mentioning "two" is not
    the failure). A sentence sharing two topical words with the
    error also counts, with no number needed. Anything else
    falls back to the excerpt: no single sentence is the
    failure for a too-short entry, a list, or a quiet day run
    past three sentences."""
    if not isinstance(text, str) or not text.strip():
        return "excerpt", "(empty — no text returned)"
    msg = str(exc)
    lowered_msg = msg.lower()
    quoted = [q for q in
              re.findall(r"'([^']{4,})'", msg)
              + re.findall(r'"([^"]{4,})"', msg)]
    err_numbers = {v for v, _s, _e in _find_numbers(msg)}
    msg_tokens = {t for t in re.findall(r"[a-z]{4,}", lowered_msg)
                  if t not in _REJECTED_STOPWORDS}
    best: tuple[tuple[bool, int], str] | None = None
    for sentence in _split_sentences(text):
        low = sentence.lower()
        overlap = len(msg_tokens
                      & set(re.findall(r"[a-z]{4,}", low)))
        strong = any(q.lower() in low for q in quoted)
        if not strong and err_numbers:
            sent_numbers = {v for v, _s, _e
                            in _find_numbers(sentence)}
            strong = bool(err_numbers & sent_numbers) \
                and overlap >= 1
        key = (strong, overlap)
        if best is None or key > best[0]:
            best = (key, sentence)
    if best is not None:
        (strong, overlap), sentence = best
        if strong or overlap >= 2:
            return "sentence", _cap_rejected_text(sentence)
    collapsed = " ".join(text.split())
    return "excerpt", _cap_rejected_text(collapsed)


def rejected_text_note(exc: Exception, text: str) -> str:
    """One bounded line naming a rejected entry's own text, for the
    diary_error detail: the failing sentence when the validator's
    error points at one, else the first 500 chars.

    Same line shape as the DeepSeek writer's rejection error, so an
    operator reads both paths the same way. The text is bounded and
    the whole entry never lands — the diary keeps prose that passed
    the validator, never prose that failed it.
    """
    kind, excerpt = _rejected_excerpt(text, exc)
    return _rejected_line(str(exc), kind, excerpt)


def _rejected_line(error: str, kind: str, excerpt: str,
                   times: int = 1) -> str:
    """One "Rejected diary entry" line, shared by the writer's
    rejection error and the HAL route's diary_error detail."""
    count = f" x{times}" if times > 1 else ""
    what = ("failing sentence" if kind == "sentence"
            else "first 500 chars")
    return (f"Rejected diary entry{count} ({error}) — "
            f"{what}: {excerpt}")


def _rejected_entry_error(
        last_exc: Exception | None,
        rejected: list[tuple[str, str, str]]) -> ValueError:
    """The error write_ai_entry raises after its last rejection:
    the last validator error first (unchanged, so the gap
    marker's failure_reason — which reads only the first line —
    and every existing message check keep working), then one
    line per distinct rejected text, so the diary_error detail
    carries what the model wrote. Identical repeats collapse
    to one line with a count, keeping the detail bounded: at
    most max_attempts lines of at most ~500 chars of entry
    text each."""
    if last_exc is None:
        return ValueError("diary AI entry produced no output")
    lines = [str(last_exc)]
    counts: dict[tuple[str, str, str], int] = {}
    for item in rejected:
        counts[item] = counts.get(item, 0) + 1
    for (error, kind, excerpt), count in counts.items():
        lines.append(_rejected_line(error, kind, excerpt, count))
    return ValueError("\n".join(lines))


def store_validated_entry(state_dir: str | Path, feed: dict[str, Any],
                          text: str) -> Path:
    """Validate HAL-posted diary prose against the day's feed
    with the SAME validator ``write_ai_entry`` uses for the
    DeepSeek writer (per-dwarf wound counts, day-scoped totals,
    ledger echo, debris, list shape, featured dwarves,
    relationships, stock intervals, quiet-day shape), append
    the day's ledger line, and store the entry. Raises
    ValueError when the prose is unusable — the caller GAPs
    the day instead of landing it. Validating and storing in
    one call means no entry can land unvalidated."""
    body = _validate_ai_entry(text, feed)
    ledger = _ledger_line(feed["summary"])
    if ledger:
        body = body.rstrip() + "\n\n" + ledger
    return write_ai_body(state_dir, feed["summary"], body)


def write_ai_entry(client: Any, feed: dict[str, Any],
                   state_dir: str | Path,
                   max_attempts: int = 3) -> Path:
    """Write today's diary entry with the model. Builds the prompt
    from the feed, calls the model, validates the prose, stores it.
    Raises on model failure or bad output — the caller logs and
    skips the day; a template list is never written instead.

    A rejected entry is retried with a correction, not silently
    dropped: the model is told exactly which number it got wrong
    and is asked to rewrite it from the facts (the 04-05 entry's
    numbers were wrong in every line, and a single attempt would
    have left the day unwritten). At most max_attempts calls; after
    the last rejection the day is skipped, as before.

    The stored body carries the day's ledger line (the same line
    the template renderer writes, from the same summary the
    validator checked) — the machine-readable record, so a later
    rebuild recovers the day's numbers from the entry instead of
    the Store's stale trend sample. The gap marker goes through
    write_ai_body directly and gets no ledger line: its summary's
    stocks are not the day's.

    When every attempt is rejected, the raised error carries the
    rejected text (failing sentence, else a bounded excerpt —
    _rejected_entry_error), so the caller's diary_error detail
    retains what the model wrote instead of only the validator's
    message. A model failure (client.chat raising) carries no
    text and re-raises unchanged.
    """
    messages = diary_prompt(feed)
    last_exc: Exception | None = None
    rejected: list[tuple[str, str, str]] = []
    for _attempt in range(max_attempts):
        text = client.chat(messages)
        try:
            body = _validate_ai_entry(text, feed)
        except ValueError as exc:
            last_exc = exc
            kind, excerpt = _rejected_excerpt(text, exc)
            rejected.append((str(exc), kind, excerpt))
            messages = messages + [
                {"role": "assistant", "content": text},
                {"role": "user",
                 "content": (
                     "Your entry was rejected: "
                     f"{exc}. Rewrite it, keeping every number "
                     "exactly as given in the facts above — do not "
                     "copy numbers from the recent entries.")}]
            continue
        ledger = _ledger_line(feed["summary"])
        if ledger:
            body = body.rstrip() + "\n\n" + ledger
        return write_ai_body(state_dir, feed["summary"], body)
    raise _rejected_entry_error(last_exc, rejected)


def parse_entries(md_text: str) -> list[dict[str, str]]:
    """Parse diary.md into [{date, date_words, body}]."""
    entries: list[dict[str, str]] = []
    current: dict[str, str] | None = None
    for line in md_text.splitlines():
        m = re.match(r"^## (\d+-\d+-\d+) — (.*)$", line)
        if m:
            if current is not None:
                entries.append(current)
            current = {"date": m.group(1),
                       "date_words": m.group(2), "body": ""}
            continue
        if current is not None:
            current["body"] += line + "\n"
    if current is not None:
        entries.append(current)
    for e in entries:
        e["body"] = e["body"].strip() + "\n"
    return entries


# ----------------------------------------------------------------------
# diary.html: one self-contained file, DF-themed.
# ----------------------------------------------------------------------

def render_html(md_path: str | Path, html_path: str | Path,
                fort_name: str = "") -> Path:
    """Generate diary.html from diary.md. One file, no server, no
    external assets: the entries are embedded as JSON, the styling
    is inline, and the reading pane is driven by a small script
    (index click-to-read, prev/next day, jump-to-latest)."""
    md_path = Path(md_path)
    html_path = Path(html_path)
    entries = parse_entries(md_path.read_text()) if md_path.exists() \
        else []
    # Defensive: the file should already be chronological (the
    # store sorts on every write), but a hand-edited file may not
    # be — and the reader's "latest" is the last entry in the
    # list, so sort here too rather than trusting file order.
    entries.sort(key=lambda e: _date_key(e["date"]))
    fort = fort_name or "the fort"
    # Escape "</" after json.dumps (2026-11-27, external review
    # Table 6 row 5): the entries are embedded raw inside a script
    # block, so an entry containing "</script>" broke out of it.
    # "<\/" is the same string in a JS string literal but does not
    # close the script element in HTML parsing.
    data = json.dumps(entries).replace("</", "<\\/")
    p = DF_PALETTE
    html_doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Diary of {html.escape(fort)}</title>
<style>
  :root {{
    --bg: {p['black']}; --panel: #111111; --ink: {p['lightgray']};
    --dim: {p['darkgray']}; --accent: {p['yellow']};
    --border: {p['brown']}; --header: {p['lightgreen']};
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0; background: var(--bg); color: var(--ink);
    font-family: "Courier New", ui-monospace, monospace;
    font-size: 15px; line-height: 1.45;
  }}
  .screen {{ max-width: 1100px; margin: 0 auto; padding: 12px; }}
  .bar {{
    border: 2px solid var(--border); padding: 6px 12px;
    display: flex; justify-content: space-between; gap: 12px;
    color: var(--header); background: var(--panel);
  }}
  .bar b {{ color: var(--accent); }}
  .cols {{ display: flex; gap: 12px; margin-top: 12px; }}
  .index {{
    flex: 0 0 220px; border: 2px solid var(--border);
    background: var(--panel); padding: 8px; max-height: 70vh;
    overflow-y: auto;
  }}
  .index h2 {{ margin: 0 0 8px; font-size: 15px; color: var(--accent); }}
  .index a {{
    display: block; color: var(--ink); text-decoration: none;
    padding: 2px 4px; white-space: nowrap;
  }}
  .index a:hover, .index a.active {{
    background: {p['blue']}; color: {p['white']};
  }}
  .reader {{
    flex: 1; border: 2px solid var(--border);
    background: var(--panel); padding: 12px 16px; min-height: 70vh;
  }}
  .reader h2 {{ margin: 0 0 4px; color: var(--header); font-size: 17px; }}
  .reader .meta {{ color: var(--dim); margin-bottom: 12px; }}
  .reader p {{ margin: 0 0 10px; white-space: pre-wrap; }}
  .nav {{ margin-top: 16px; color: var(--dim); }}
  .nav a {{ color: var(--accent); text-decoration: none; margin-right: 16px; }}
  .nav a:hover {{ text-decoration: underline; }}
  .empty {{ color: var(--dim); }}
</style>
</head>
<body>
<div class="screen">
  <div class="bar">
    <span>Diary of <b>{html.escape(fort)}</b></span>
    <span id="bar-date"></span>
    <span><a href="decisions.html" style="color: var(--accent)">Decisions</a> &middot; <a href="#" id="jump-latest" style="color: var(--accent)">latest</a></span>
  </div>
  <div class="cols">
    <div class="index"><h2>Entries</h2><div id="index"></div></div>
    <div class="reader">
      <h2 id="entry-title"></h2>
      <div class="meta" id="entry-meta"></div>
      <div id="entry-body"></div>
      <div class="nav">
        <a href="#" id="prev">&lt; prev day</a>
        <a href="#" id="next">next day &gt;</a>
        <a href="#" id="latest">jump to latest</a>
      </div>
    </div>
  </div>
</div>
<script>
var ENTRIES = {data};
var cur = ENTRIES.length - 1;
function esc(s) {{
  return s.replace(/&/g, '&amp;').replace(/</g, '&lt;')
          .replace(/>/g, '&gt;');
}}
function show(i) {{
  if (!ENTRIES.length) {{
    document.getElementById('entry-title').textContent = 'No entries yet';
    document.getElementById('entry-body').innerHTML =
      '<p class="empty">The fort has not lived a full day yet.</p>';
    document.getElementById('bar-date').textContent = '';
    return;
  }}
  if (i < 0) i = 0;
  if (i >= ENTRIES.length) i = ENTRIES.length - 1;
  cur = i;
  var e = ENTRIES[i];
  document.getElementById('entry-title').textContent =
    e.date + ' \\u2014 ' + e.date_words;
  document.getElementById('entry-meta').textContent =
    'Entry ' + (i + 1) + ' of ' + ENTRIES.length;
  document.getElementById('bar-date').textContent = e.date;
  var paras = e.body.split(/\\n\\n+/).filter(function (p) {{
    return p.trim().length > 0;
  }});
  document.getElementById('entry-body').innerHTML = paras.map(function (p) {{
    return '<p>' + esc(p.trim()) + '</p>';
  }}).join('');
  var links = document.querySelectorAll('#index a');
  links.forEach(function (a, j) {{
    a.classList.toggle('active', j === i);
  }});
}}
function buildIndex() {{
  var box = document.getElementById('index');
  box.innerHTML = '';
  ENTRIES.forEach(function (e, i) {{
    var a = document.createElement('a');
    a.href = '#';
    a.textContent = e.date;
    a.onclick = function (ev) {{ ev.preventDefault(); show(i); }};
    box.appendChild(a);
  }});
}}
document.getElementById('prev').onclick = function (ev) {{
  ev.preventDefault(); show(cur - 1);
}};
document.getElementById('next').onclick = function (ev) {{
  ev.preventDefault(); show(cur + 1);
}};
document.getElementById('latest').onclick = function (ev) {{
  ev.preventDefault(); show(ENTRIES.length - 1);
}};
document.getElementById('jump-latest').onclick = function (ev) {{
  ev.preventDefault(); show(ENTRIES.length - 1);
}};
buildIndex();
show(ENTRIES.length - 1);
</script>
</body>
</html>
"""
    html_path.write_text(html_doc)
    return html_path
