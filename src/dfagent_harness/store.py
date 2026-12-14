"""State Store: the world model's system of record (world.db).

Design §9: one SQLite file in the daemon's state dir
(``~/.config/df-agent-harness/world.db``), alongside the planner's
``journal.db`` (which keeps decisions, daemon_events, and goals — no
migration risk). The two are joined by ``tick``. The Store is the
system of record; the agent's context is a cache of it.

Tables (design §9):
- ``snapshots``: last full snapshot per section — the diff baseline
  for the assembler (tick, section, hash, json).
- ``areas``: the spatial model (§3) — one row per area, versioned.
- ``survey``: one row per survey kind (water/magma/veins/soil/
  plants), versioned.
- ``trends``: daily samples of drink/food/wood/stone/population/
  wealth (metric, tick, value). The 7-day slope and days-remaining
  are computed here, never from a single snapshot.
- ``unit_history``: per-citizen daily samples — what the death
  investigation loop reads.
- ``animal_history``: per-animal daily samples (R2-21) — the
  herd's life over time (owner, pasture/cage/restraint,
  training, pregnancy, marks, wounds), same daily cadence as
  citizens; GET /v1/animals/history derives its events.
- ``deaths``: death records with the harness's diagnosis (from the
  unit's history + the reports), not the game's text.
- ``building_history``: one row per building id — subtype, centre,
  first-seen and last-seen tick (R3-P1-1). The diary's workshop
  map reads it: the live snapshot can name today's workshops,
  but a past day's feed needs the workshops that existed then,
  including ones the live loop built (which never reach the M1
  run logs the map used to read).

Everything is timestamped in game time (absolute tick:
``year * 403200 + year_tick``; see clock.py). A day is 1,200
ticks; a season 33,600; a year 403,200. Rows written before the
LP-14 wiring (2026-11-29) carry bare year_ticks (< 403200) with
no recorded year — they age out of every window on their own
and stay readable by the year-local diary/season readers, which
reduce Store ticks modulo 403200.
"""

from __future__ import annotations

import functools
import hashlib
import json
import os
import sqlite3
import threading
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Optional

__all__ = ["Store", "TICKS_PER_DAY", "TICKS_PER_SEASON",
           "TICKS_PER_YEAR", "diagnose_death"]

TICKS_PER_DAY = 1200
TICKS_PER_SEASON = 33600
TICKS_PER_YEAR = 403200

# How far back a trend slope looks (in-game days).
TREND_WINDOW_DAYS = 7

_SCHEMA = """
CREATE TABLE IF NOT EXISTS snapshots (
    section TEXT PRIMARY KEY,
    tick INTEGER NOT NULL,
    hash TEXT NOT NULL,
    json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS areas (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    kind TEXT NOT NULL,
    x0 INTEGER NOT NULL, y0 INTEGER NOT NULL, z0 INTEGER NOT NULL,
    x1 INTEGER NOT NULL, y1 INTEGER NOT NULL, z1 INTEGER NOT NULL,
    purpose TEXT NOT NULL DEFAULT '',
    summary_json TEXT NOT NULL DEFAULT '{}',
    connections_json TEXT NOT NULL DEFAULT '[]',
    derived_at_tick INTEGER NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    stale INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS survey (
    kind TEXT PRIMARY KEY,
    tick INTEGER NOT NULL,
    data_json TEXT NOT NULL,
    hash TEXT NOT NULL,
    stale INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS trends (
    metric TEXT NOT NULL,
    tick INTEGER NOT NULL,
    value REAL NOT NULL,
    PRIMARY KEY (metric, tick)
);
CREATE TABLE IF NOT EXISTS unit_history (
    unit_id INTEGER NOT NULL,
    tick INTEGER NOT NULL,
    pos_json TEXT NOT NULL DEFAULT '[]',
    job TEXT NOT NULL DEFAULT '',
    hunger INTEGER NOT NULL DEFAULT 0,
    thirst INTEGER NOT NULL DEFAULT 0,
    sleepiness INTEGER NOT NULL DEFAULT 0,
    stress INTEGER NOT NULL DEFAULT 0,
    wounds_json TEXT NOT NULL DEFAULT '[]',
    -- Per-dwarf columns (2026-11-27, diary per-dwarf feed): the
    -- observation already collects these (units.lua) but the
    -- recorder dropped them, so the diary could never see the
    -- dwarves. name: the dwarf's name (so a dead dwarf is still
    -- nameable from their last sample). profession: the dwarf's
    -- profession (so the feed can say "Olon, a brewer" — a person,
    -- not just a name). mood: raw df.mood_type (-1 = none).
    -- mood_name: the enum name ('none' when -1).
    -- stress_category: raw getStressCategory int (0 = most
    -- stressed, 6 = least; -1 = unknown). needs_json: [{need,
    -- level, focus}]. relations_json: [{type, name, histfig_id,
    -- unit_id, in_fort, strength}].
    name TEXT NOT NULL DEFAULT '',
    profession TEXT NOT NULL DEFAULT '',
    mood INTEGER NOT NULL DEFAULT -1,
    mood_name TEXT NOT NULL DEFAULT 'none',
    stress_category INTEGER NOT NULL DEFAULT -1,
    needs_json TEXT NOT NULL DEFAULT '[]',
    relations_json TEXT NOT NULL DEFAULT '[]',
    PRIMARY KEY (unit_id, tick)
);

-- Per-animal history (R2-21): one daily sample per tame animal
-- from the daemon's probe_animals read. Booleans are 0/1 ints;
-- owner/pasture/cage/restraint are unit/building ids or NULL.
-- A dead/sold animal simply stops appearing: its last sample
-- stands, and the history route names it gone once later herd
-- samples exist without it.
CREATE TABLE IF NOT EXISTS animal_history (
    unit_id INTEGER NOT NULL,
    tick INTEGER NOT NULL,
    race TEXT NOT NULL DEFAULT '',
    sex INTEGER NOT NULL DEFAULT 0,
    age REAL,
    owner INTEGER,
    pasture INTEGER,
    cage INTEGER,
    restraint INTEGER,
    chained INTEGER NOT NULL DEFAULT 0,
    caged INTEGER NOT NULL DEFAULT 0,
    profession TEXT NOT NULL DEFAULT '',
    training_level INTEGER NOT NULL DEFAULT 7,
    pregnant INTEGER NOT NULL DEFAULT 0,
    marked_slaughter INTEGER NOT NULL DEFAULT 0,
    gelded INTEGER NOT NULL DEFAULT 0,
    marked_gelding INTEGER NOT NULL DEFAULT 0,
    milk_ready INTEGER NOT NULL DEFAULT 0,
    shear_ready INTEGER NOT NULL DEFAULT 0,
    wound_count INTEGER NOT NULL DEFAULT 0,
    pos_json TEXT NOT NULL DEFAULT '[]',
    job TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (unit_id, tick)
);
CREATE TABLE IF NOT EXISTS deaths (
    unit_id INTEGER NOT NULL,
    tick INTEGER NOT NULL,
    cause TEXT NOT NULL,
    history_ref TEXT NOT NULL DEFAULT '',
    -- Fort attribution (2026-12-04): the loaded save-dir name
    -- the death was recorded under (e.g.
    -- "gen2-region7-00332-01-15"). The table is shared across
    -- forts, so without it the diary can only filter deaths by
    -- year — same-year deaths from another fort leak in (live:
    -- 22 deaths on a scratch fort's day 107 were another fort's
    -- year-245 units). '' means unattributed: a row predating
    -- this column, or one recorded while the save dir was
    -- unknown — the diary falls back to the year filter for
    -- those, never drops them.
    fort TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (unit_id, tick)
);
-- Building history (R3-P1-1): one row per building id — the
-- subtype, centre, and the first/last tick it was seen at.
-- Ingest is the daily sampler (_sample_state_at in assembler.py),
-- so a building first seen on one day is in history the next.
-- A demolished building keeps its row (last_seen stops moving),
-- so a past day's diary feed can still name it. Rows are keyed
-- by the game's building id; a row whose type/subtype/centre
-- changes under the same id is a new incarnation (id reuse),
-- so record_buildings restarts its first_seen instead of
-- merging two different buildings.
CREATE TABLE IF NOT EXISTS building_history (
    id INTEGER PRIMARY KEY,
    type TEXT NOT NULL DEFAULT '',
    subtype TEXT NOT NULL DEFAULT '',
    center_json TEXT NOT NULL DEFAULT '[]',
    first_seen_tick INTEGER NOT NULL,
    last_seen_tick INTEGER NOT NULL
);
-- Throughput step E (P9, job age): the first absolute tick each
-- live job id was seen at, so the snapshot can render how long a
-- job has waited. Rows are pruned to the live job set on every
-- note (see job_ages), so the table stays bounded by the live
-- job count and never grows with history.
CREATE TABLE IF NOT EXISTS job_first_seen (
    job_id INTEGER PRIMARY KEY,
    first_tick INTEGER NOT NULL
);
-- Error surfacing M7 (job accounting): per-type tallies of jobs
-- queued vs how they left the queue, since the window opened.
-- The detector records appearances (queued) and disappearances
-- (completed / cancelled-with-text / vanished-no-text) at diff
-- time; the snapshot renders the delta since the last render for
-- types whose live queue is empty, then marks it rendered. Tallies
-- are cumulative (never reset to zero): a job counted as queued
-- while still live must still be in the books when it leaves, or
-- the window's numbers cannot reconcile. Rows are bounded by the
-- number of job types ever seen, never by history.
CREATE TABLE IF NOT EXISTS job_accounting (
    job_type TEXT PRIMARY KEY,
    queued INTEGER NOT NULL DEFAULT 0,
    completed INTEGER NOT NULL DEFAULT 0,
    cancelled INTEGER NOT NULL DEFAULT 0,
    vanished INTEGER NOT NULL DEFAULT 0,
    rendered_queued INTEGER NOT NULL DEFAULT 0,
    rendered_completed INTEGER NOT NULL DEFAULT 0,
    rendered_cancelled INTEGER NOT NULL DEFAULT 0,
    rendered_vanished INTEGER NOT NULL DEFAULT 0
);
-- LP-25: the rewind residue probe (has_future_residue) runs on
-- every planner tick; without tick indexes it full-scans
-- unit_history/trends (their PKs lead with unit/metric).
CREATE INDEX IF NOT EXISTS trends_tick ON trends(tick);
CREATE INDEX IF NOT EXISTS unit_history_tick
    ON unit_history(tick);
CREATE INDEX IF NOT EXISTS animal_history_tick
    ON animal_history(tick);
CREATE INDEX IF NOT EXISTS deaths_tick ON deaths(tick);
CREATE INDEX IF NOT EXISTS building_history_first_seen
    ON building_history(first_seen_tick);
CREATE INDEX IF NOT EXISTS building_history_last_seen
    ON building_history(last_seen_tick);
CREATE INDEX IF NOT EXISTS job_first_seen_first
    ON job_first_seen(first_tick);
"""


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _accounting_key(job_type: Any) -> str:
    """One job-accounting row key for a job type: the type as a
    stripped string, "?" when it is missing or blank. A malformed
    job record must not kill the tick."""
    if isinstance(job_type, str) and job_type.strip():
        return job_type.strip()
    if job_type is None:
        return "?"
    text = str(job_type).strip()
    return text or "?"


#: The failed-mood ids/names (moods.INSANE_MOOD_IDS, same
#: values): a dwarf in one of these is insane, not moody — he
#: will not eat or drink, however much is in stock. The names
#: stay lowercase here on purpose (lp21-shared-helper): this
#: module's _insane_mood_name lowercases its output for the
#: diagnosis strings, and matches mood_name case-insensitively
#: because the collect's spelling varies in case — a different
#: convention from the exact title-case moods.is_insane, so
#: this copy is NOT migrated. diagnose_death reads the last
#: sample's mood so an insanity death is never diagnosed as a
#: supply failure (Stukos Unollorbam, live S2: died melancholy
#: with thirst 73909 and drink 29 in stock; on scratch Stukos
#: died melancholy with thirst 74184 and a verified walkable
#: path to the still).
_INSANE_MOOD_IDS = frozenset({5, 6, 7})
_INSANE_MOOD_NAMES = frozenset({"melancholy", "raving", "berserk"})
_INSANE_MOOD_ID_NAMES = {5: "melancholy", 6: "raving", 7: "berserk"}


def _insane_mood_name(last: dict[str, Any]) -> Optional[str]:
    """The insane mood name of a last sample, or None when sane.

    Either labelling counts (the collect carries both ``mood``
    int and ``mood_name`` str); a missing or malformed mood reads
    as sane — the same fail-open direction as
    moods.is_insane, so an unreadable record never invents
    insanity. The name is lowercased: the collect's spelling
    varies in case.
    """
    mood = last.get("mood")
    if type(mood) is int and mood in _INSANE_MOOD_IDS:
        name = last.get("mood_name")
        if isinstance(name, str) and name.strip():
            return name.strip().lower()
        return _INSANE_MOOD_ID_NAMES[mood]
    name = last.get("mood_name")
    if (isinstance(name, str) and name.strip().lower()
            in _INSANE_MOOD_NAMES):
        return name.strip().lower()
    return None


def diagnose_death(unit_id: int,
                   history: list[dict[str, Any]]) -> tuple[str, str]:
    """Diagnose why a citizen died, from its own history only.

    The harness's diagnosis, not the game's text. The last sample
    before death is what matters: a dwarf that died with thirst at
    the drink threshold died of thirst; one with untreated wounds
    died of its wounds. Returns (cause, history_ref) where
    history_ref is the tick of the last sample used.

    An insane dwarf (Melancholy/Raving/Berserk, mood ids 5/6/7)
    will not eat or drink, however much is in stock — a need
    counter at threshold on such a dwarf is an insanity death,
    never a supply failure, so the diagnosis names the insanity
    and drops the "no drink/food available" claim (and points at
    the slab route instead). recent_death_needs reads the "while
    insane" marker and never counts it toward a supply failure.

    The cause comes from THIS unit's own evidence only — its own
    needs, wounds, mood, history. The collect's announcements
    are never consulted: they are fort-global, carry no unit
    id, and the old fallback attached the first "died"/"dead"
    line it found to whatever dwarf died next — live S2,
    2026-12-05: Cog Kêshshakkilrud (unit 14183, no need at
    threshold, no wounds) died 63 ticks after Bëmbul
    Libashuzol (unit 10358, 3 wounds) and was recorded as
    "unknown cause — last report: Bëmbul Libashuzol, Hunter
    has been found dead." — another dwarf's announcement as
    Cog's cause. A unit with no own evidence gets the plain
    "unknown cause — no need at threshold..." below, never
    another dwarf's announcement. Name-gating the fallback
    was considered and rejected: the announcements carry no
    unit id, DF names repeat, and a matching line would still
    only restate "unknown cause" — the announcement adds no
    causal information the death itself does not already
    carry.
    """
    if not history:
        return ("unknown — no history recorded for this dwarf", "")
    last = history[-1]
    ref = str(last.get("tick", ""))
    thirst = last.get("thirst", 0) or 0
    hunger = last.get("hunger", 0) or 0
    sleepiness = last.get("sleepiness", 0) or 0
    wounds = last.get("wounds") or last.get("wounds_json") or []
    if isinstance(wounds, str):
        try:
            wounds = json.loads(wounds)
        except (ValueError, TypeError):
            wounds = []
    # Measured thresholds (phase 1, verified live): thirst drinks
    # at ~20,000, hunger eats at ~40,000, sleepiness sleeps at
    # ~50,000. A dwarf that died with a counter at or above its
    # threshold died of that need.
    insane = _insane_mood_name(last)
    if thirst >= 20000:
        if insane is not None:
            return (f"died of thirst while insane ({insane}; "
                    f"thirst {thirst}, drinks at 20,000 — would "
                    f"not drink; not a supply failure; lay a "
                    f"slab)", ref)
        return (f"died of thirst (thirst counter {thirst}, "
                f"drinks at 20,000; no drink available)", ref)
    if hunger >= 40000:
        if insane is not None:
            return (f"died of hunger while insane ({insane}; "
                    f"hunger {hunger}, eats at 40,000 — would "
                    f"not eat; not a supply failure; lay a "
                    f"slab)", ref)
        return (f"died of hunger (hunger counter {hunger}, "
                f"eats at 40,000; no food available)", ref)
    if wounds:
        n = len(wounds)
        return (f"died of wounds ({n} wound{'s' if n != 1 else ''} "
                f"in the last sample)", ref)
    if sleepiness >= 50000:
        return (f"died while exhausted (sleepiness {sleepiness}, "
                f"sleeps at 50,000)", ref)
    # No need at threshold and no wounds: the cause is unknown
    # and it stays plain — never another dwarf's announcement
    # (Cog/Bëmbul, live S2, 2026-12-05; the old reports
    # fallback that did this is gone, and with it the
    # 2026-12-02 tick-kill where .lower() on a dict
    # announcement killed 8 planner ticks).
    return ("unknown cause — no need at threshold, no wounds in "
            "the last sample", ref)


def default_world_db_path() -> Path:
    """``~/.config/df-agent-harness/world.db`` (or
    ``$XDG_CONFIG_HOME/df-agent-harness/world.db``) — the same
    directory the daemon uses as its state dir."""
    base = os.environ.get("XDG_CONFIG_HOME")
    if base:
        return Path(base) / "df-agent-harness" / "world.db"
    return Path.home() / ".config" / "df-agent-harness" / "world.db"


def _locked(fn):
    """Run a Store method under the instance lock (the planner
    thread and the HTTP threads share one Store)."""

    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        with self._lock:
            return fn(self, *args, **kwargs)

    return wrapper


class Store:
    """The world.db State Store.

    Thread-safe: the daemon's planner thread and the HTTP server's
    request threads share one Store (daemon.store), so every method
    takes the instance lock and the connection is opened with
    ``check_same_thread=False``.
    """

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(str(self.path),
                                    check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(_SCHEMA)
        self.conn.commit()
        # unit_history gained per-dwarf columns (2026-11-27, diary
        # per-dwarf feed). CREATE TABLE IF NOT EXISTS does not add
        # columns to an existing table, so an existing DB gets them
        # here. Idempotent — a column already present is skipped;
        # old rows keep the column defaults (unknown/empty).
        cols = {r[1] for r in self.conn.execute(
            "PRAGMA table_info(unit_history)")}
        for col, ddl in (
                ("name", "TEXT NOT NULL DEFAULT ''"),
                ("profession", "TEXT NOT NULL DEFAULT ''"),
                ("mood", "INTEGER NOT NULL DEFAULT -1"),
                ("mood_name", "TEXT NOT NULL DEFAULT 'none'"),
                ("stress_category", "INTEGER NOT NULL DEFAULT -1"),
                ("needs_json", "TEXT NOT NULL DEFAULT '[]'"),
                ("relations_json", "TEXT NOT NULL DEFAULT '[]'"),
                ("social_json", "TEXT NOT NULL DEFAULT '[]'"),
                ("traits_json", "TEXT NOT NULL DEFAULT '[]'"),
                ("emotions_json", "TEXT NOT NULL DEFAULT '[]'"),
                ("goal_json", "TEXT NOT NULL DEFAULT '{}'"),
                ("skills_json", "TEXT NOT NULL DEFAULT '[]'")):
            if col not in cols:
                self.conn.execute(
                    f"ALTER TABLE unit_history ADD COLUMN {col} {ddl}")
        # deaths gained the fort column (2026-12-04, fort
        # attribution). Same pattern as unit_history above: an
        # existing DB gets it here; old rows keep the default
        # ('', unattributed) and the diary's year filter covers
        # them.
        cols = {r[1] for r in self.conn.execute(
            "PRAGMA table_info(deaths)")}
        if "fort" not in cols:
            self.conn.execute(
                "ALTER TABLE deaths ADD COLUMN "
                "fort TEXT NOT NULL DEFAULT ''")
        self.conn.commit()

    def close(self) -> None:
        with self._lock:
            self.conn.close()

    # -- snapshots (the assembler's diff baseline) -------------------
    @_locked
    def record_snapshot(self, tick: int, section: str,
                        text: str) -> str:
        """Store the last full text of one snapshot section.
        Returns the section hash."""
        h = _hash(text)
        self.conn.execute(
            "INSERT INTO snapshots (section, tick, hash, json) "
            "VALUES (?, ?, ?, ?) "
            "ON CONFLICT(section) DO UPDATE SET tick=excluded.tick,"
            " hash=excluded.hash, json=excluded.json",
            (section, tick, h, text))
        self.conn.commit()
        return h

    @_locked
    def get_snapshot(self, section: str
                     ) -> Optional[dict[str, Any]]:
        row = self.conn.execute(
            "SELECT tick, hash, json FROM snapshots WHERE section=?",
            (section,)).fetchone()
        if row is None:
            return None
        return {"tick": row["tick"], "hash": row["hash"],
                "text": row["json"]}

    @_locked
    def clear_snapshots(self) -> int:
        """Delete all per-section diff baselines. The next snapshot
        renders every section in full. Used at the start of an M1/M2
        run so the model's first observation is the whole fort, not
        "unchanged" one-liners left over from earlier sessions."""
        n = self.conn.execute(
            "SELECT COUNT(*) FROM snapshots").fetchone()[0]
        self.conn.execute("DELETE FROM snapshots")
        self.conn.commit()
        return n

    # -- areas ----------------------------------------------------------
    @_locked
    def record_areas(self, tick: int, areas: list[dict[str, Any]],
                     graph: Optional[dict[str, list[str]]] = None
                     ) -> None:
        """Replace the area set (one version per derivation)."""
        graph = graph or {}
        self.conn.execute("DELETE FROM areas")
        for a in areas:
            b = a["bbox"]
            self.conn.execute(
                "INSERT INTO areas (id, name, kind, x0, y0, z0, "
                "x1, y1, z1, purpose, summary_json, "
                "connections_json, derived_at_tick, version, stale) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 0)",
                (a["id"], a["name"], a["kind"],
                 b["x0"], b["y0"], b["z0"], b["x1"], b["y1"], b["z1"],
                 a.get("purpose", ""),
                 json.dumps({"blocks": a.get("blocks"),
                             "description": a.get("description", "")}),
                 json.dumps(graph.get(a["id"], [])),
                 tick))
        self.conn.commit()

    @_locked
    def get_areas(self) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM areas ORDER BY id").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["summary"] = json.loads(d.pop("summary_json") or "{}")
            d["connections"] = json.loads(
                d.pop("connections_json") or "[]")
            out.append(d)
        return out

    # -- survey ---------------------------------------------------------
    @_locked
    def record_survey(self, tick: int, kind: str,
                      data: dict[str, Any]) -> str:
        text = json.dumps(data, sort_keys=True)
        h = _hash(text)
        self.conn.execute(
            "INSERT INTO survey (kind, tick, data_json, hash, stale) "
            "VALUES (?, ?, ?, ?, 0) "
            "ON CONFLICT(kind) DO UPDATE SET tick=excluded.tick,"
            " data_json=excluded.data_json, hash=excluded.hash,"
            " stale=0",
            (kind, tick, text, h))
        self.conn.commit()
        return h

    @_locked
    def get_survey(self, kind: str) -> Optional[dict[str, Any]]:
        row = self.conn.execute(
            "SELECT tick, data_json, hash, stale FROM survey "
            "WHERE kind=?", (kind,)).fetchone()
        if row is None:
            return None
        return {"tick": row["tick"],
                "data": json.loads(row["data_json"]),
                "hash": row["hash"], "stale": bool(row["stale"])}

    # -- trends ---------------------------------------------------------
    @_locked
    def sample_trend(self, tick: int, metric: str,
                     value: float) -> None:
        """One daily sample. Same (metric, tick) overwrites.
        ``tick`` is an ABSOLUTE tick (LP-14)."""
        self.conn.execute(
            "INSERT INTO trends (metric, tick, value) VALUES (?, ?, ?)"
            " ON CONFLICT(metric, tick) DO UPDATE SET "
            "value=excluded.value",
            (metric, tick, value))
        self.conn.commit()

    @_locked
    def trend_samples(self, metric: str,
                      since_tick: Optional[int] = None,
                      until_tick: Optional[int] = None
                      ) -> list[tuple[int, float]]:
        rows = self.conn.execute(
            "SELECT tick, value FROM trends WHERE metric=? "
            "ORDER BY tick", (metric,)).fetchall()
        out = [(r["tick"], r["value"]) for r in rows]
        if since_tick is not None:
            out = [p for p in out if p[0] >= since_tick]
        if until_tick is not None:
            out = [p for p in out if p[0] <= until_tick]
        return out

    @_locked
    def latest_sample_tick(self) -> Optional[int]:
        """Max ABSOLUTE tick across EVERY trend metric (or None
        when no sample exists). The daily-sample gate keys on
        this, not on drink alone (2026-11-27, external review
        Table 4 row 1):
        when the stocks section fails, no drink sample lands and a
        drink-only gate never blocks — unit history rewrites every
        tick, trends grow unbounded, and the per-day diary write
        fires every tick. Any metric landing is proof a sample was
        taken that day."""
        row = self.conn.execute(
            "SELECT MAX(tick) AS m FROM trends").fetchone()
        return row["m"] if row is not None else None

    @_locked
    def clear_trends(self) -> None:
        """Drop every trend sample. Used when the game was reloaded
        to an earlier tick: the old timeline is dead, and its
        samples would corrupt every burn rate (the least-squares
        slope mixes two timelines) and freeze sampling (the day
        number went backwards, so no new sample is ever taken)."""
        self.conn.execute("DELETE FROM trends")
        self.conn.commit()

    @_locked
    def clear_timeline(self) -> None:
        """Drop every time-series record: trends, unit_history,
        deaths, and building_history. A clock-going-backwards
        reload kills the whole timeline, not just the trends
        (2026-11-27, external review Table 4 row 8): unit_history
        and deaths from the dead timeline would otherwise survive,
        so post-reload death diagnosis reads future samples from a
        timeline the fort no longer has — and building_history
        from the dead timeline would misdate every building on
        the new one. The snapshot baselines are NOT cleared — they
        are diff state, not history."""
        self.conn.execute("DELETE FROM trends")
        self.conn.execute("DELETE FROM unit_history")
        self.conn.execute("DELETE FROM animal_history")
        self.conn.execute("DELETE FROM deaths")
        self.conn.execute("DELETE FROM building_history")
        self.conn.commit()

    @staticmethod
    def _require_absolute_tick(absolute_tick: Any) -> int:
        if isinstance(absolute_tick, bool) \
                or not isinstance(absolute_tick, int):
            raise TypeError(
                "absolute_tick must be an int, got "
                f"{type(absolute_tick).__name__}")
        if absolute_tick < 0:
            raise ValueError(
                f"absolute_tick must be >= 0, got {absolute_tick}")
        return absolute_tick

    @_locked
    def has_future_residue(self, absolute_tick: int) -> bool:
        """True when a tick-stamped Store row sits past
        ``absolute_tick`` — residue of a timeline the fort no
        longer has (LP-25). The daemon's rewind check consults
        this so residue alone proves a rewind even when the
        diary/season records were already voided (or never
        existed) and the in-memory backward-clock memory is
        gone (daemon restart). Only the absolute-tick tables
        are consulted: snapshots/areas/survey carry year-local
        ticks and job_accounting carries no tick, so none of
        them can prove a future on their own — ``void_after``
        clears them once a rewind is proven some other way.
        Pre-LP-14 rows (bare year_ticks, < 403200) sit below
        any real absolute tick and never read as residue:
        their year is unrecorded, so no future can be proven
        from them. A malformed tick raises — voiding on bad
        input is never an option, and the caller fails safe.
        """
        tick = self._require_absolute_tick(absolute_tick)
        row = self.conn.execute(
            "SELECT EXISTS(SELECT 1 FROM trends WHERE tick > ?) "
            "OR EXISTS(SELECT 1 FROM unit_history WHERE tick > ?) "
            "OR EXISTS(SELECT 1 FROM animal_history "
            "          WHERE tick > ?) "
            "OR EXISTS(SELECT 1 FROM deaths WHERE tick > ?) "
            "OR EXISTS(SELECT 1 FROM building_history "
            "          WHERE first_seen_tick > ? "
            "             OR last_seen_tick > ?) "
            "OR EXISTS(SELECT 1 FROM job_first_seen "
            "          WHERE first_tick > ?)",
            (tick, tick, tick, tick, tick, tick, tick)).fetchone()
        return bool(row[0]) if row is not None else False

    @_locked
    def void_after(self, absolute_tick: int) -> dict[str, Any]:
        """Void the Store residue of a rewound timeline (LP-25).

        A rewind to ``absolute_tick`` abandons every fact dated
        after it: trend/unit samples, deaths, buildings first
        seen in the void span, and job first-seen rows from it
        are deleted. Rows AT or before the tick are the shared
        ancestor timeline and stay — unlike ``clear_timeline``
        (the sample path's safety net), the scoped void keeps
        the pre-rewind history the diary, the death diagnosis
        and the year tier still read. A building first seen
        before the tick but last seen after it keeps its row
        with ``last_seen_tick`` clamped to the tick: it existed
        in the ancestor timeline, and the next daily sample
        re-extends it if the rewound fort still has it.

        The single-row caches go whole: snapshot baselines,
        areas and survey carry year-local ticks (no absolute
        comparison is possible) and describe the void fort's
        geography/text, and job_accounting is cumulative with
        no tick at all — its unrendered delta is run-A jobs,
        and only a reset lets the rewound baseline re-seed
        live types so the window reconciles. All four are
        re-derived/re-seeded on the next tick; none is
        history evidence.

        Returns per-table counts (``building_history_clamped``
        for the clamped rows, ``death_unit_ids`` for the units
        whose death rows were voided, so the daemon can drop
        them from its in-memory recorded set). The tick-scoped
        deletes are idempotent at the same tick; the cache
        tables clear on every call, so callers invoke this
        only on a proven rewind/residue, never per tick. A
        malformed tick raises and voids nothing.
        """
        tick = self._require_absolute_tick(absolute_tick)
        counts: dict[str, Any] = {}
        death_units = [r[0] for r in self.conn.execute(
            "SELECT DISTINCT unit_id FROM deaths WHERE tick > ?",
            (tick,)).fetchall()]
        for table, where in (
                ("trends", "tick > ?"),
                ("unit_history", "tick > ?"),
                ("animal_history", "tick > ?"),
                ("deaths", "tick > ?"),
                ("building_history", "first_seen_tick > ?"),
                ("job_first_seen", "first_tick > ?")):
            cur = self.conn.execute(
                f"DELETE FROM {table} WHERE {where}", (tick,))
            counts[table] = cur.rowcount
        cur = self.conn.execute(
            "UPDATE building_history SET last_seen_tick = ? "
            "WHERE last_seen_tick > ?", (tick, tick))
        counts["building_history_clamped"] = cur.rowcount
        for table in ("snapshots", "areas", "survey",
                      "job_accounting"):
            cur = self.conn.execute(f"DELETE FROM {table}")
            counts[table] = cur.rowcount
        self.conn.commit()
        counts["death_unit_ids"] = death_units
        return counts

    @_locked
    def earliest_unit_z(self) -> Optional[int]:
        """Lowest citizen z at the earliest sampled tick (or None
        when nothing was ever sampled). The embark level: on the
        fort's first day every citizen stands at the wagon, so the
        earliest samples pin the ground level the fort started on.
        The fallback pin for surface_z (2026-11-27, external review
        Table 5 row 8): the minimum citizen z drifts down as soon
        as any miner works below the surface, but the embark level
        never moves. Since LP-10 (2026-11-29) _surface_z trusts
        the live building level first — this pin is only consulted
        when the fort has no buildings yet. Caveat: valid when
        sampling started at embark (the normal case — the daemon
        samples from the fort's first day); a fort whose daemon
        started mid-game pins whatever its first samples saw,
        which is still no worse than the live minimum it
        replaces. After a clear_timeline wipe the window starts
        mid-game, so a stale value here must never outrank the
        live building level (live 2026-11-29: 170 while the fort
        lives at 175)."""
        rows = self.conn.execute(
            "SELECT pos_json FROM unit_history "
            "WHERE tick = (SELECT MIN(tick) FROM unit_history)"
            ).fetchall()
        zs = []
        for r in rows:
            try:
                pos = json.loads(r["pos_json"] or "[]")
            except (ValueError, TypeError):
                continue
            if isinstance(pos, list) and len(pos) == 3 \
                    and isinstance(pos[2], int):
                zs.append(pos[2])
        return min(zs) if zs else None

    @_locked
    def burn_rate(self, metric: str, tick: int,
                  days: int = TREND_WINDOW_DAYS) -> Optional[float]:
        """Slope (units per in-game day) over the last ``days`` days.

        Least-squares over the samples in the window. Positive
        means the stock is FALLING (burning). None when fewer than
        two samples or no time span. The window is capped at the
        current tick: samples from a later tick belong to a dead
        timeline (a reload moved the clock backwards) and must not
        pollute the slope.
        """
        since = tick - days * TICKS_PER_DAY
        pts = self.trend_samples(metric, since_tick=since,
                                until_tick=tick)
        if len(pts) < 2:
            return None
        xs = [(t - pts[0][0]) / TICKS_PER_DAY for t, _ in pts]
        ys = [v for _, v in pts]
        n = len(pts)
        mx = sum(xs) / n
        my = sum(ys) / n
        den = sum((x - mx) ** 2 for x in xs)
        if den == 0:
            return None
        slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den
        # Slope is change per day; falling stock has negative
        # slope — burn rate is the positive fall.
        return -slope

    @_locked
    def days_remaining(self, metric: str, tick: int,
                       days: int = TREND_WINDOW_DAYS,
                       current: Optional[float] = None
                       ) -> Optional[float]:
        """Stock / burn rate, in in-game days. None when the stock
        is not falling, or there is no slope to compute from.

        ``current`` is the stock value RIGHT NOW (the snapshot's
        value). It must be passed by callers that have it — the
        last trend sample is stale by definition (it is from a
        previous day, and after a reload it can be a zero from a
        dead timeline while the real stock is positive, which used
        to print "0.0 days left" and panic the model). When current
        is None the last sample is used. A positive current always
        gives a positive answer; 0.0 is returned only when the
        stock genuinely is 0.
        """
        rate = self.burn_rate(metric, tick, days=days)
        if rate is None or rate <= 0:
            return None
        if current is None:
            pts = self.trend_samples(metric, until_tick=tick)
            if not pts:
                return None
            current = pts[-1][1]
        if current <= 0:
            return 0.0
        return current / rate

    # -- unit history ---------------------------------------------------
    @_locked
    def record_unit_history(self, tick: int, unit_id: int,
                            pos: Optional[list[int]] = None,
                            job: str = "",
                            hunger: int = 0, thirst: int = 0,
                            sleepiness: int = 0, stress: int = 0,
                            wounds: Optional[list] = None,
                            name: str = "",
                            profession: str = "",
                            mood: int = -1,
                            mood_name: str = "none",
                            stress_category: int = -1,
                            needs: Optional[list] = None,
                            relations: Optional[list] = None,
                            social: Optional[list] = None,
                            traits: Optional[list] = None,
                            emotions: Optional[list] = None,
                            goal: Optional[dict] = None,
                            skills: Optional[list] = None) -> None:
        """One per-citizen sample. ``tick`` is an ABSOLUTE tick
        (LP-14)."""
        self.conn.execute(
            "INSERT INTO unit_history (unit_id, tick, pos_json, job,"
            " hunger, thirst, sleepiness, stress, wounds_json,"
            " name, profession, mood, mood_name, stress_category,"
            " needs_json, relations_json, social_json, traits_json,"
            " emotions_json, goal_json, skills_json) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,"
            " ?, ?, ?, ?, ?) "
            "ON CONFLICT(unit_id, tick) DO UPDATE SET "
            "pos_json=excluded.pos_json, job=excluded.job,"
            " hunger=excluded.hunger, thirst=excluded.thirst,"
            " sleepiness=excluded.sleepiness,"
            " stress=excluded.stress,"
            " wounds_json=excluded.wounds_json,"
            " name=excluded.name, profession=excluded.profession,"
            " mood=excluded.mood, mood_name=excluded.mood_name,"
            " stress_category=excluded.stress_category,"
            " needs_json=excluded.needs_json,"
            " relations_json=excluded.relations_json,"
            " social_json=excluded.social_json,"
            " traits_json=excluded.traits_json,"
            " emotions_json=excluded.emotions_json,"
            " goal_json=excluded.goal_json,"
            " skills_json=excluded.skills_json",
            (unit_id, tick, json.dumps(pos or []), job,
             hunger, thirst, sleepiness, stress,
             json.dumps(wounds or []), name, profession, mood,
             mood_name, stress_category, json.dumps(needs or []),
             json.dumps(relations or []),
             json.dumps(social or []),
             json.dumps(traits or []),
             json.dumps(emotions or []),
             json.dumps(goal or {}),
             json.dumps(skills or [])))
        self.conn.commit()

    @_locked
    def unit_ids(self) -> list[int]:
        """Distinct unit ids with any unit_history sample."""
        rows = self.conn.execute(
            "SELECT DISTINCT unit_id FROM unit_history").fetchall()
        return [r[0] for r in rows]

    @_locked
    def earliest_unit_tick(self) -> int | None:
        """The earliest unit_history sample tick, None when the
        Store has never sampled a unit (the fort has not lived a
        sampled day yet)."""
        row = self.conn.execute(
            "SELECT MIN(tick) FROM unit_history").fetchone()
        return row[0] if row and row[0] is not None else None

    @_locked
    def unit_history(self, unit_id: int,
                     limit: Optional[int] = None
                     ) -> list[dict[str, Any]]:
        # A limit means the MOST RECENT N samples (2026-11-27,
        # external review Table 4 row 7): ORDER BY tick with a
        # positive LIMIT used to return the EARLIEST N, the opposite
        # of recent history. Order descending, limit, then reverse
        # so the returned rows are still oldest-first.
        q = ("SELECT * FROM unit_history WHERE unit_id=? "
             "ORDER BY tick DESC")
        args: tuple = (unit_id,)
        if limit is not None:
            q += " LIMIT ?"
            args = (unit_id, limit)
        rows = self.conn.execute(q, args).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["pos"] = json.loads(d.pop("pos_json") or "[]")
            d["wounds"] = json.loads(d.pop("wounds_json") or "[]")
            d["needs"] = json.loads(d.pop("needs_json") or "[]")
            d["relations"] = json.loads(
                d.pop("relations_json") or "[]")
            d["social"] = json.loads(d.pop("social_json") or "[]")
            d["traits"] = json.loads(d.pop("traits_json") or "[]")
            d["emotions"] = json.loads(
                d.pop("emotions_json") or "[]")
            d["goal"] = json.loads(d.pop("goal_json") or "{}")
            d["skills"] = json.loads(d.pop("skills_json") or "[]")
            out.append(d)
        out.reverse()
        return out


    # -- animal history (R2-21) -------------------------------------
    @_locked
    def record_animal_history(self, tick: int,
                              rows: Any) -> int:
        """Record one daily herd sample: ``rows`` are normalised
        probe_animals animal dicts (animals.normalize_probe
        output). Malformed rows are skipped, never raise — a bad
        row must not kill the planner tick; the count recorded
        is returned. ``tick`` is an ABSOLUTE tick (LP-14)."""
        if not isinstance(rows, list):
            return 0
        recorded = 0
        for row in rows:
            if not isinstance(row, dict):
                continue
            uid = row.get("id")
            if not isinstance(uid, int) \
                    or isinstance(uid, bool) or uid < 0:
                continue
            def _int_or_none(key: str) -> Optional[int]:
                value = row.get(key)
                return value if isinstance(value, int) \
                    and not isinstance(value, bool) else None
            def _flag(key: str) -> int:
                return 1 if row.get(key) is True else 0
            age = row.get("age")
            if not isinstance(age, (int, float)) \
                    or isinstance(age, bool):
                age = None
            pos = row.get("pos")
            if not (isinstance(pos, list) and len(pos) == 3
                    and all(isinstance(v, int)
                            and not isinstance(v, bool)
                            for v in pos)):
                pos = []
            race = row.get("race")
            profession = row.get("profession")
            job = row.get("job")
            sex = row.get("sex")
            training = row.get("training_level")
            wounds = row.get("wound_count")
            self.conn.execute(
                "INSERT INTO animal_history (unit_id, tick, race,"
                " sex, age, owner, pasture, cage, restraint,"
                " chained, caged, profession, training_level,"
                " pregnant, marked_slaughter, gelded,"
                " marked_gelding, milk_ready, shear_ready,"
                " wound_count, pos_json, job) VALUES"
                " (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,"
                " ?, ?, ?, ?, ?, ?) ON CONFLICT(unit_id, tick)"
                " DO UPDATE SET race=excluded.race,"
                " sex=excluded.sex, age=excluded.age,"
                " owner=excluded.owner,"
                " pasture=excluded.pasture, cage=excluded.cage,"
                " restraint=excluded.restraint,"
                " chained=excluded.chained,"
                " caged=excluded.caged,"
                " profession=excluded.profession,"
                " training_level=excluded.training_level,"
                " pregnant=excluded.pregnant,"
                " marked_slaughter=excluded.marked_slaughter,"
                " gelded=excluded.gelded,"
                " marked_gelding=excluded.marked_gelding,"
                " milk_ready=excluded.milk_ready,"
                " shear_ready=excluded.shear_ready,"
                " wound_count=excluded.wound_count,"
                " pos_json=excluded.pos_json, job=excluded.job",
                (uid, tick,
                 race if isinstance(race, str) else "",
                 sex if sex in (0, 1) else 0, age,
                 _int_or_none("owner"), _int_or_none("pasture"),
                 _int_or_none("cage"), _int_or_none("restraint"),
                 _flag("chained"), _flag("caged"),
                 profession if isinstance(profession, str)
                 else "",
                 training if isinstance(training, int)
                 and not isinstance(training, bool) else 7,
                 _flag("pregnant"), _flag("marked_slaughter"),
                 _flag("gelded"), _flag("marked_gelding"),
                 _flag("milk_ready"), _flag("shear_ready"),
                 wounds if isinstance(wounds, int)
                 and not isinstance(wounds, bool) else 0,
                 json.dumps(pos),
                 job if isinstance(job, str) else ""))
            recorded += 1
        self.conn.commit()
        return recorded

    @_locked
    def animal_ids(self) -> list[int]:
        """Distinct unit ids with any animal_history sample."""
        rows = self.conn.execute(
            "SELECT DISTINCT unit_id FROM animal_history"
        ).fetchall()
        return [r[0] for r in rows]

    @_locked
    def animal_history_index(self) -> list[dict[str, Any]]:
        """One row per sampled animal: unit_id, race (latest
        sample), sample count, first/last tick — the history
        route's list shape, one aggregate query."""
        rows = self.conn.execute(
            "SELECT unit_id, COUNT(*) AS samples,"
            " MIN(tick) AS first_tick, MAX(tick) AS last_tick"
            " FROM animal_history GROUP BY unit_id"
            " ORDER BY unit_id").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            race = self.conn.execute(
                "SELECT race FROM animal_history"
                " WHERE unit_id=? ORDER BY tick DESC LIMIT 1",
                (d["unit_id"],)).fetchone()
            d["race"] = race[0] if race else ""
            out.append(d)
        return out

    @_locked
    def latest_animal_tick(self) -> Optional[int]:
        """The latest animal_history sample tick, None when the
        herd has never been sampled."""
        row = self.conn.execute(
            "SELECT MAX(tick) FROM animal_history").fetchone()
        return row[0] if row and row[0] is not None else None

    @_locked
    def animal_history(self, unit_id: int,
                       limit: Optional[int] = None
                       ) -> list[dict[str, Any]]:
        """One animal's daily samples, oldest first. A limit
        means the most recent N (the unit_history rule).
        Boolean columns read back as bools, pos as a list."""
        q = ("SELECT * FROM animal_history WHERE unit_id=? "
             "ORDER BY tick DESC")
        args: tuple = (unit_id,)
        if limit is not None:
            q += " LIMIT ?"
            args = (unit_id, limit)
        rows = self.conn.execute(q, args).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["pos"] = json.loads(d.pop("pos_json") or "[]")
            except (ValueError, TypeError):
                d["pos"] = []
            for key in ("chained", "caged", "pregnant",
                        "marked_slaughter", "gelded",
                        "marked_gelding", "milk_ready",
                        "shear_ready"):
                d[key] = bool(d.get(key))
            out.append(d)
        out.reverse()
        return out

    # -- deaths ---------------------------------------------------------
    @_locked
    def record_death(self, tick: int, unit_id: int, cause: str,
                     history_ref: str = "", fort: str = "") -> None:
        """One death. ``tick`` is an ABSOLUTE tick (LP-14).

        ``fort`` is the loaded save-dir name the death was
        recorded under (the daemon passes the collect's
        ``save_dir``; the backfill the daemon's resolved save
        dir). '' is unattributed — a pre-column row, or a
        record made while the save dir was unknown — and the
        diary falls back to the year filter for those. A
        non-string fort is stored as '' (a malformed caller
        must not poison the row). A re-record with an empty
        fort never clobbers a recorded one: the upsert keeps
        the old fort, so a start that could not resolve the
        save dir cannot strip attribution a live sweep wrote.
        """
        fort = fort if isinstance(fort, str) else ""
        self.conn.execute(
            "INSERT INTO deaths (unit_id, tick, cause, history_ref,"
            " fort) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(unit_id, tick) DO UPDATE SET "
            "cause=excluded.cause, history_ref=excluded.history_ref,"
            " fort=CASE WHEN excluded.fort <> '' "
            "THEN excluded.fort ELSE deaths.fort END",
            (unit_id, tick, cause, history_ref, fort))
        self.conn.commit()

    @_locked
    def deaths(self) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM deaths ORDER BY tick").fetchall()
        return [dict(r) for r in rows]

    # -- building history (R3-P1-1) ----------------------------------
    @_locked
    def record_buildings(self, tick: int,
                         buildings: Any) -> int:
        """Record the live buildings list at ``tick``: one row per
        building id — type, subtype, centre, first-seen and
        last-seen tick. A building seen again keeps its first_seen
        and moves last_seen; a row whose type/subtype/centre
        changed under the same id is a new incarnation (id reuse),
        so it restarts first_seen instead of merging two different
        buildings. Fail open, never crash ingest: a non-int tick
        records nothing; a non-list input records nothing; a
        malformed entry (not a dict, no int id) is skipped; a
        building with an unreadable centre still records, with
        an empty centre (its identity is real — only the
        position join is impossible, and the map reader skips
        it). Returns the number of rows recorded."""
        if isinstance(tick, bool) or not isinstance(tick, int):
            return 0
        if not isinstance(buildings, list):
            return 0
        n = 0
        for b in buildings:
            if not isinstance(b, dict):
                continue
            bid = b.get("id")
            if isinstance(bid, bool) or not isinstance(bid, int):
                continue
            btype = b.get("type")
            btype = btype if isinstance(btype, str) else ""
            subtype = b.get("subtype")
            subtype = subtype if isinstance(subtype, str) else ""
            center = b.get("center")
            if (isinstance(center, (list, tuple))
                    and len(center) == 3
                    and all(isinstance(v, int)
                            and not isinstance(v, bool)
                            for v in center)):
                center_json = json.dumps(list(center))
            else:
                center_json = "[]"
            row = self.conn.execute(
                "SELECT type, subtype, center_json, first_seen_tick "
                "FROM building_history WHERE id=?",
                (bid,)).fetchone()
            if row is None:
                self.conn.execute(
                    "INSERT INTO building_history (id, type, subtype,"
                    " center_json, first_seen_tick, last_seen_tick)"
                    " VALUES (?, ?, ?, ?, ?, ?)",
                    (bid, btype, subtype, center_json, tick, tick))
            elif (row["type"] != btype
                    or row["subtype"] != subtype
                    or row["center_json"] != center_json):
                self.conn.execute(
                    "UPDATE building_history SET type=?, subtype=?,"
                    " center_json=?, first_seen_tick=?,"
                    " last_seen_tick=? WHERE id=?",
                    (btype, subtype, center_json, tick, tick, bid))
            else:
                self.conn.execute(
                    "UPDATE building_history SET last_seen_tick=?"
                    " WHERE id=?", (tick, bid))
            n += 1
        self.conn.commit()
        return n

    @_locked
    def buildings_in_range(self, tick_start: int,
                           tick_end: int) -> list[dict[str, Any]]:
        """Buildings alive at any point in [``tick_start``,
        ``tick_end``]: first_seen <= tick_end and last_seen >=
        tick_start. A demolished building stays in history, so a
        past day's feed can still name it; a building first seen
        after the range is excluded. Each row carries id, type,
        subtype, center (a [x, y, z] list, [] when unreadable),
        first_seen_tick and last_seen_tick, oldest first. A
        non-int bound reads as an empty range, never an error."""
        if (isinstance(tick_start, bool)
                or not isinstance(tick_start, int)
                or isinstance(tick_end, bool)
                or not isinstance(tick_end, int)):
            return []
        rows = self.conn.execute(
            "SELECT id, type, subtype, center_json, first_seen_tick,"
            " last_seen_tick FROM building_history"
            " WHERE first_seen_tick <= ? AND last_seen_tick >= ?"
            " ORDER BY first_seen_tick, id",
            (tick_end, tick_start)).fetchall()
        out = []
        for r in rows:
            try:
                center = json.loads(r["center_json"] or "[]")
            except (ValueError, TypeError):
                center = []
            if not isinstance(center, list):
                center = []
            out.append({"id": r["id"], "type": r["type"],
                        "subtype": r["subtype"], "center": center,
                        "first_seen_tick": r["first_seen_tick"],
                        "last_seen_tick": r["last_seen_tick"]})
        return out

    # -- job first-seen (throughput step E, P9 job age) ----------------
    @_locked
    def job_ages(self, tick: int,
                 job_ids: list[Any]) -> dict[int, int]:
        """Ages (in game ticks) for the live job ids, keyed by id.

        Records ``tick`` as the first-seen tick for any id not yet
        known, prunes ids no longer live (so the table stays
        bounded by the live job count, never grows with history),
        and returns ``{job_id: tick - first_seen}``. ``tick`` is
        an ABSOLUTE tick (LP-14): a year-local tick would go
        negative at every year boundary. A reload to an earlier
        save re-bases a first-seen tick forward (MIN on
        conflict) instead of reporting a negative age, and ages
        are clamped at 0. Non-int ids are ignored, never a
        raise — a malformed job record must not kill the tick.
        """
        ids = {j for j in job_ids
               if isinstance(j, int) and not isinstance(j, bool)}
        if ids:
            self.conn.executemany(
                "INSERT INTO job_first_seen (job_id, first_tick) "
                "VALUES (?, ?) "
                "ON CONFLICT(job_id) DO UPDATE SET "
                "first_tick=MIN(first_tick, excluded.first_tick)",
                [(j, tick) for j in sorted(ids)])
        stale = [r[0] for r in self.conn.execute(
            "SELECT job_id FROM job_first_seen").fetchall()
            if r[0] not in ids]
        if stale:
            self.conn.executemany(
                "DELETE FROM job_first_seen WHERE job_id=?",
                [(j,) for j in stale])
        self.conn.commit()
        rows = self.conn.execute(
            "SELECT job_id, first_tick FROM job_first_seen"
            ).fetchall()
        return {r[0]: max(0, tick - r[1]) for r in rows
                if r[0] in ids}

    @_locked
    def known_live_job_ids(self) -> set[int]:
        """Job ids live at the last sample (the job_first_seen
        table, unpruned): the restart-baseline seed the detector
        judges pre-baseline watcher completions against — a job
        the previous run saw live may already be counted queued,
        so its downtime completion corroborates only. Never
        raises on a missing/empty table (a fresh Store seeds an
        empty set); a corrupt database raises, and the daemon
        catches that at start and seeds empty instead.
        """
        rows = self.conn.execute(
            "SELECT job_id FROM job_first_seen").fetchall()
        return {r[0] for r in rows if type(r[0]) is int}

    # -- job accounting (error surfacing M7) ------------------------
    @_locked
    def record_job_queued(self, job_type: Any, n: int = 1) -> None:
        """Count ``n`` jobs of ``job_type`` as queued.

        A malformed type degrades to "?" — a bad job record must
        not kill the tick. Non-positive counts are ignored.
        """
        key = _accounting_key(job_type)
        if n <= 0:
            return
        self.conn.execute(
            "INSERT INTO job_accounting (job_type, queued) "
            "VALUES (?, ?) "
            "ON CONFLICT(job_type) DO UPDATE SET "
            "queued=queued+excluded.queued",
            (key, n))
        self.conn.commit()

    @_locked
    def record_job_outcome(self, job_type: Any,
                           kind: str) -> None:
        """Count one job of ``job_type`` leaving the queue as
        ``kind`` — "completed" (watcher-corroborated: an eventful
        JOB_COMPLETED arrived for the id), "cancelled" (a cancels
        report arrived in the same batch), or "vanished" (left
        with no cancel text and no corroborated completion).
        Manager orders are not tallied here — their spawned unit
        jobs are tallied when they appear / leave, and counting
        the order too would double-count. An unknown kind is
        ignored, never a raise.
        """
        if kind not in ("completed", "cancelled", "vanished"):
            return
        key = _accounting_key(job_type)
        self.conn.execute(
            "INSERT INTO job_accounting "
            f"(job_type, {kind}) VALUES (?, 1) "
            "ON CONFLICT(job_type) DO UPDATE SET "
            f"{kind}={kind}+1",
            (key,))
        self.conn.commit()

    @_locked
    def record_job_completions(self, counts: Mapping[Any, int]) -> None:
        """Count many watcher-corroborated completions in ONE
        transaction.

        ``counts`` maps a job type to how many of its jobs
        completed; each completion counts queued + completed
        together (the event path only ever counts a job whose
        completion is already known, so the window stays
        reconciled — the same tallies the per-event pair
        (record_job_queued + record_job_outcome) would write, in
        one executemany + one commit instead of two commits per
        completion). A malformed type degrades to "?" via
        _accounting_key, a non-int or non-positive count is
        ignored, an empty batch is a no-op (no transaction).

        The batch exists because the per-event pair turned a
        watcher-log replay into a daemon stall: on a fresh state
        dir the first poll replays the whole log (10,554
        JOB_COMPLETED, 9,102 distinct pairs on the 2026-12-04
        scratch retry) — ~18,000 commits inside one poller pass,
        12+ minutes holding the daemon lock, no health, no tick.

        Whether that replay counts at all is the daemon's call,
        not this method's: with no saved drain offset the
        detector is unseeded and the replay corroborates only
        (see ``Daemon._accounting_restart_seed``) — this method
        only ever counts what the detector hands it.
        """
        if not isinstance(counts, Mapping):
            return
        rows = []
        for job_type, n in counts.items():
            if not isinstance(n, int) or isinstance(n, bool) or n <= 0:
                continue
            key = _accounting_key(job_type)
            rows.append((key, n, n))
        if not rows:
            return
        self.conn.executemany(
            "INSERT INTO job_accounting (job_type, queued, completed) "
            "VALUES (?, ?, ?) "
            "ON CONFLICT(job_type) DO UPDATE SET "
            "queued=queued+excluded.queued, "
            "completed=completed+excluded.completed",
            rows)
        self.conn.commit()

    @_locked
    def seed_job_accounting(self, job_type: Any, n: int) -> None:
        """Opening balance for a type with no row yet: ``n`` jobs
        live at the first poll (daemon start). INSERT OR IGNORE —
        a type that already has a row keeps its tallies, so a
        daemon restart mid-window never double-counts the jobs
        still live (their queued counts are already in the books).
        """
        if n <= 0:
            return
        key = _accounting_key(job_type)
        self.conn.execute(
            "INSERT OR IGNORE INTO job_accounting "
            "(job_type, queued) VALUES (?, ?)",
            (key, n))
        self.conn.commit()

    @_locked
    def reset_job_accounting(self) -> None:
        """Fort-change reset: wipe the per-fort job accounting.

        Job ids are not unique across forts, so when a DIFFERENT
        fort loads, the old fort's tallies (job_accounting) and
        its live-job seed (job_first_seen) would corrupt the new
        fort's windows — the old tallies would render into them,
        and the old live ids would corroborate the new fort's
        genuinely new completions. Both tables are wiped in one
        transaction; the new fort's baseline re-seeds them from
        its first sample. The old fort's unrendered windows are
        lost with the wipe — the fort is gone, so they can never
        close. Only ever called on a confirmed fort change (the
        detector's note_fort / the daemon's start-time identity
        check), never on a same-fort reload or a restart.
        """
        self.conn.execute("DELETE FROM job_accounting")
        self.conn.execute("DELETE FROM job_first_seen")
        self.conn.commit()

    @_locked
    def take_job_accounting(
            self, live_types: Any,
            consume: bool = True
            ) -> dict[str, dict[str, int]]:
        """Deltas since the last render, for types with no live
        jobs: ``{type: {queued, completed, cancelled, vanished}}``.

        Only types whose live queue is empty render — the window
        is closed, so every job counted as queued has left and the
        numbers reconcile (queued = completed + cancelled +
        vanished). A type with no delta renders nothing. When
        ``consume`` is true the returned deltas are marked
        rendered (rendered_* := current tallies) in the same
        transaction, so the line fires once per window; a peek
        (consume=False, the HTTP snapshot route) renders the same
        delta without marking it, so it cannot eat the live
        decider's line. ``live_types`` may be any iterable of job
        type names (or None for none live); malformed entries are
        ignored.
        """
        live: set[str] = set()
        if live_types is not None:
            try:
                for t in live_types:
                    live.add(_accounting_key(t))
            except TypeError:
                live = set()
        rows = self.conn.execute(
            "SELECT job_type, queued, completed, cancelled, "
            "vanished, rendered_queued, rendered_completed, "
            "rendered_cancelled, rendered_vanished "
            "FROM job_accounting").fetchall()
        out: dict[str, dict[str, int]] = {}
        for r in rows:
            key = r[0]
            if key in live:
                continue
            delta = {
                "queued": r[1] - r[5],
                "completed": r[2] - r[6],
                "cancelled": r[3] - r[7],
                "vanished": r[4] - r[8],
            }
            if not any(delta.values()):
                continue
            out[key] = delta
        if consume and out:
            self.conn.executemany(
                "UPDATE job_accounting SET "
                "rendered_queued=queued, "
                "rendered_completed=completed, "
                "rendered_cancelled=cancelled, "
                "rendered_vanished=vanished "
                "WHERE job_type=?",
                [(k,) for k in out])
            self.conn.commit()
        return out
