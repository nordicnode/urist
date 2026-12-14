"""The dfh daemon (phase 4).

One process owns the single DFHack RPC connection and serves all
agents over HTTP (PROTOCOL.md §3): the phase-3 event server extended
with bearer-token auth, the typed action endpoints, the composed
task/goal endpoints, and the autonomous planner loop.

Layout (state dir, default ``~/.config/df-agent-harness``):

* ``config.json`` — ports, poll intervals, thresholds (all optional;
  defaults below).
* ``token`` — bearer token, mode 0600, generated on first start.
  ``DFH_AGENT_TOKEN`` overrides it; ``--no-auth`` disables auth
  (localhost-only still applies).
* ``journal.db`` — SQLite journal (planner decisions, daemon events,
  goals).
* ``events.jsonl`` — event bus journal (SSE replay survives restarts).
* ``drain-offset.json`` — watcher JSONL byte offset (phase-3
  limitation fixed: restarts resume, not replay).
* ``daemon.pid`` / ``daemon.port`` — lifecycle files for ``dfh``.

Lifecycle: ``dfh start`` (background, writes pid file),
``dfh stop`` (SIGTERM -> graceful shutdown: drain + flush journal),
``dfh status``, ``dfh daemon`` (foreground, for debugging).
"""

from __future__ import annotations

import collections
import copy
import faulthandler
import json
import os
import re
import secrets
import shutil
import signal
import threading
import time
import traceback
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Optional

from dfhack_rpc import DFHackClient

from . import checkpoints, farm_plan, observe, save_pointer
from .actions import (act, get_paused, pause_owner, pause_rpc_lock,
                     popup_resolver, repair_itemdef_jobs,
                     repair_workshop_jobs, set_paused,
                     space_fallback_count)
from .blocked_sites import BlockedSites, PickedOutAreas
from .cancel_names import _cancel_names_job, _display_name_from_code
from .death_backfill import (RefutedDeath, journal_refuted_death,
                             journal_refuted_deaths,
                             record_missing_deaths,
                             refuting_sample_tick,
                             resolve_backfill_now_tick,
                             skipped_death_detail)
from .events import (
    EventBus,
    EventPoller,
    WatcherDrainer,
    drain_replay_expected,
    drain_start_offset,
    install_watcher,
    known_arrival_ids_from_journal,
    known_completed_jobs_from_journal,
    make_event,
    same_fort_save,
    watcher_status,
)
# Re-exports (2026-12-05): the parser/reader moved to
# announcement_popup so the Space guard shares them; the names stay
# here because the VG-44 tests and the guard's patch point reference
# daemon._parse_game_date / daemon._read_game_date.
from .announcement_popup import parse_game_date as _parse_game_date  # noqa: F401
from .announcement_popup import read_game_date as _read_game_date
from .announcement_popup import space_recovery_guard
from .history import SeasonTracker
from .planner import Journal, Planner, state_summary
from .server import create_server
from .store import TICKS_PER_DAY, TICKS_PER_YEAR, Store, diagnose_death
from .suspended_job import SuspendedJobDiagnoser
from .ui import appoint_noble as ui_appoint_noble
from .ui import activate_justice as ui_activate_justice
from .ui import create_stockpile as ui_create_stockpile
from .watcher import WatcherContinuity

__all__ = [
    "Daemon",
    "DaemonConfig",
    "default_state_dir",
    "evaluate_goal",
    "load_config",
    "load_or_create_token",
]

DEFAULT_HTTP_PORT = 8765
DEFAULT_DF_PORT = 5000
DEFAULT_DF_HOST = "127.0.0.1"

# VG-36c: a dialog-tick baseline is usable only while fresh. The
# baseline is the tick the previous planner tick read; a planner
# interval is 30 s, so a baseline older than 90 s cannot be from
# the immediately-previous tick (the tick was skipped, the daemon
# restarted, or the focus changed and came back) and is discarded
# — the next modal sighting is a first sighting instead. Fails
# safe: discarding means "assume blocked", never "proceed".
_DIALOG_TICK_MAX_AGE_S = 90.0

# VG-46: consecutive failed Space retries on the tick-end unpause
# path before the retry stops. The live recoveries all needed
# exactly ONE Space (one set_paused(False) with send_space=True
# after a reload), and ACTIONS.md documents SetPauseState failing
# to stick at most twice in a row — so 3 is 3x the observed need
# and still a hard cap: past it the flag genuinely will not stick
# and the tick fails loudly as before, with no further keypress.
VG46_MAX_SPACE_RETRIES = 3

# H10 (reliability hardening): the tick-watch / hang detector fires
# once the game tick has not advanced for longer than this while
# the game is unpaused, the loop is resumed, and no save is in
# flight. 10 minutes: long enough that a map load, the LP-9
# backfill, and a normal save all finish inside it, short enough
# that a genuinely hung fort is noticed the same session. Alert
# only — the detector never kills DF and never pauses the game.
TICK_STAGNANT_AFTER_S = 600.0

# H10: how often the tick-watch thread checks (and the planner
# loop's backstop check runs once per tick attempt, ~30 s). The
# thread is the primary path: live 2026-12-03 a planner tick
# wedged in _derive_sites RPC retries for 12+ min while the game
# was frozen, starving the loop-only check, so the check must not
# depend on the tick it watches.
TICK_WATCH_INTERVAL_S = 30.0

# Region5 stall (2026-12-04): the wall-clock budget for one
# _derive_sites call. The derivation is five sequential
# find_sites searches, each up to two 60 s slice renders and
# twelve 30 s probes — ~40 min worst case with no bound at all,
# which is how a mature fort's tick 1 wedged for 12+ min. The
# budget is generous against the healthy cost (~11 s on
# region5-00245-01-01, ~5 s once slices are shared) and far below
# the 600 s tick-stagnation alert, so a wedged tick 1 completes
# instead of starving the loop. A derivation cut short by the
# budget returns the verified sites found so far (never an
# unverified site) and journals once as derive_sites_deadline.
_DERIVE_SITES_BUDGET_S = 120.0

# Cross-tick derivation caches (tick-collect-latency ranked plan
# items 1+2): _derive_sites (~60-70 s/tick measured on fort 341)
# and _derive_gather_box (~65 s on the measured tick) re-probed
# the same world every planner tick. Both now cache across ticks,
# keyed on collect data that would change the answer (buildings /
# centre / areas / blocked sites; the gather shrub FIELD on
# levels / building count / season, rescored fresh against the
# jobbed set and centre — gather-box-cost) and bounded by
# BOTH a planner-tick
# TTL and a wall-clock TTL — whichever expires first. The wall
# bound is the backstop for callers that never advance the
# planner tick count (the loop-paused snapshot route, where each
# fetch is a decision tick). A hit never refreshes the derivation
# stamps (_sites_cache_at / _placement_cache_at stay at derivation
# time), so freshness readers see the true age. Build and gather
# actions re-verify at action time (probe_site / probe_plants +
# the blocked/picked-out memories, which are themselves in the
# keys), so a within-TTL stale site is a refused action with a
# fix hint, never a bad build. Partial (deadline-cut) or failed
# derivations are never cached, and any malformed key or cache
# entry fails open to a fresh derivation.
DERIVE_SITES_CACHE_TICKS = 5
DERIVE_SITES_CACHE_MAX_AGE_S = 1800.0
GATHER_BOX_CACHE_TICKS = 5
GATHER_BOX_CACHE_MAX_AGE_S = 1800.0


def _cache_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _cache_opt_int(value: Any) -> bool:
    return value is None or _cache_int(value)


def _cache_opt_str(value: Any) -> bool:
    return value is None or isinstance(value, str)


def _cache_pos(value: Any, width: int) -> Optional[tuple[int, ...]]:
    """A width-int position tuple, or None when malformed."""
    if (isinstance(value, (list, tuple)) and len(value) == width
            and all(_cache_int(v) for v in value)):
        return tuple(value)
    return None


def _buildings_fingerprint(state: Any) -> Optional[tuple]:
    """Occupancy/scoring-relevant buildings fingerprint from the
    collect, or None when the section is malformed (the caller
    then does not cache — fail open to deriving every tick, the
    pre-cache behaviour). Count rides along explicitly: the
    ranked plan's invalidation is building-count/centre change,
    and the per-building rows make it strictly stronger (a
    same-count swap, move, resize or stage change also misses).
    Missing optional fields read as None (older collects); a
    present field of the wrong type is malformed, never guessed.
    """
    if not isinstance(state, dict):
        return None
    section = state.get("buildings")
    if not isinstance(section, dict):
        return None
    listed = section.get("list")
    if not isinstance(listed, list):
        return None
    rows = []
    for b in listed:
        if not isinstance(b, dict):
            return None
        centre = b.get("center")
        if centre is not None:
            centre = _cache_pos(centre, 3)
            if centre is None:
                return None
        categories = b.get("categories")
        if categories is not None:
            if not (isinstance(categories, list)
                    and all(isinstance(c, str) for c in categories)):
                return None
            categories = tuple(sorted(categories))
        row = (b.get("id"), b.get("type"), b.get("subtype"),
               b.get("x1"), b.get("y1"), b.get("x2"), b.get("y2"),
               b.get("z"), centre, b.get("zone_kind"),
               b.get("construction_stage"), categories)
        if not (_cache_opt_int(row[0]) and _cache_opt_str(row[1])
                and _cache_opt_str(row[2])
                and all(_cache_opt_int(v) for v in row[3:8])
                and _cache_opt_str(row[9])
                and _cache_opt_int(row[10])):
            return None
        rows.append(row)
    return (len(rows), tuple(sorted(rows, key=repr)))


def _areas_fingerprint(areas: Any) -> Optional[tuple]:
    """Areas fingerprint for the sites key: surface_z plus each
    area's (id, kind, bbox) in list order (order matters —
    spatial.surface_area falls back to the first area). None when
    malformed: no caching, derive as before."""
    if not isinstance(areas, dict):
        return None
    surface_z = areas.get("surface_z")
    if not _cache_opt_int(surface_z):
        return None
    listed = areas.get("areas")
    if not isinstance(listed, list):
        return None
    rows = []
    for a in listed:
        if not isinstance(a, dict):
            return None
        bbox = a.get("bbox")
        if bbox is not None and not isinstance(bbox, dict):
            return None
        box = tuple((bbox or {}).get(k) for k in
                    ("x0", "y0", "z0", "x1", "y1", "z1"))
        if not all(_cache_opt_int(v) for v in box):
            return None
        if not (_cache_opt_str(a.get("id"))
                and _cache_opt_str(a.get("kind"))):
            return None
        rows.append((a.get("id"), a.get("kind"), box))
    return (surface_z, tuple(rows))


def _blocked_fingerprint(memory: Any) -> Optional[tuple]:
    """Live blocked-site records as a key part. A site that
    failed a build since the derivation must not be re-served
    from cache, so the memory is in the key. No memory (offline
    stubs) reads as empty; a broken memory returns None (no
    caching — fail open)."""
    if memory is None:
        return ()
    try:
        records = memory.live()
    except Exception:  # noqa: BLE001 - broken memory: no cache
        return None
    if not isinstance(records, list):
        return None
    rows = []
    for rec in records:
        if not isinstance(rec, dict):
            return None
        pos = _cache_pos(rec.get("pos"), 3)
        if (pos is None or not isinstance(rec.get("kind"), str)
                or not _cache_int(rec.get("width"))
                or not _cache_int(rec.get("height"))):
            return None
        rows.append((rec["kind"], rec["width"], rec["height"], pos))
    return tuple(sorted(rows))


def _gather_jobbed(state: Any) -> Optional[frozenset]:
    """Tiles with a queued GatherPlants job, from the collect's
    jobs section — the derivation's "already designated" signal
    (LP-26), applied fresh against the cached shrub field on
    every call (gather-box-cost: it used to be the cache key,
    which missed every tick while gathering). None when the
    jobs section is missing or malformed (the derivation reads
    that as no jobs, fail open toward gathering). Malformed job
    entries are skipped exactly as the derivation skips them."""
    if not isinstance(state, dict):
        return None
    section = state.get("jobs")
    if not isinstance(section, dict):
        return None
    listed = section.get("list")
    if not isinstance(listed, list):
        return None
    jobbed = set()
    for job in listed:
        if not isinstance(job, dict):
            continue
        if job.get("type") != "GatherPlants":
            continue
        pos = _cache_pos(job.get("pos"), 3)
        if pos is not None:
            jobbed.add(pos)
    return frozenset(jobbed)


def _fell_jobbed(state: Any) -> Optional[frozenset]:
    """Tiles with a queued FellTree job — the chop derivation's
    "already designated" signal, the _gather_jobbed shape for
    trees (wood-supply). None when the jobs section is missing
    or malformed (read as no jobs, fail open toward felling)."""
    if not isinstance(state, dict):
        return None
    section = state.get("jobs")
    if not isinstance(section, dict):
        return None
    listed = section.get("list")
    if not isinstance(listed, list):
        return None
    jobbed = set()
    for job in listed:
        if not isinstance(job, dict):
            continue
        if job.get("type") != "FellTree":
            continue
        pos = _cache_pos(job.get("pos"), 3)
        if pos is not None:
            jobbed.add(pos)
    return frozenset(jobbed)


# Shrub field flags (probe_shrubs.lua): marked / brewable /
# edible / dead bits in the compact field string.
_SHRUB_MARKED = 1
_SHRUB_BREWABLE = 2
_SHRUB_EDIBLE = 4
_SHRUB_DEAD = 8


def _season_key(state: Any) -> Optional[tuple[int, int]]:
    """(year, season index) from the collect's status clock, or
    None when malformed (the gather field then derives but does
    not cache — unknown season is not "same season"). Shrubs
    die/regrow seasonally, so the season is part of the field
    cache key: a season boundary re-probes inside the TTL."""
    if not isinstance(state, dict):
        return None
    status = state.get("status")
    if not isinstance(status, dict):
        return None
    year = status.get("year")
    tick = status.get("year_tick")
    if not _cache_int(year) or not _cache_int(tick):
        return None
    if not 0 <= tick < TICKS_PER_YEAR:
        return None
    return (year, tick // (TICKS_PER_YEAR // 4))


def _parse_shrub_field(
        field: Any, levels: list[int]
        ) -> Optional[tuple[tuple[int, int, int, int], ...]]:
    """Parse probe_shrubs.lua's compact field string
    ("x,y,z,flags;...") into (x, y, z, flags) tuples. None when
    the field is not a string at all (the probe payload is
    distrusted whole); a malformed token is skipped, never
    counted — the same rule the per-shrub JSON probe applied to
    malformed entries. Coordinates must sit in the probed rect
    (0..191) and z in the candidate levels, flags in 0..15."""
    if not isinstance(field, str):
        return None
    wanted = set(levels)
    out: list[tuple[int, int, int, int]] = []
    for token in field.split(";"):
        if not token:
            continue
        parts = token.split(",")
        if len(parts) != 4:
            continue
        vals: list[int] = []
        for part in parts:
            digits = part[1:] if part.startswith("-") else part
            if not digits.isdigit():
                break
            vals.append(int(part))
        if len(vals) != 4:
            continue
        x, y, z, flags = vals
        if not (0 <= x <= 191 and 0 <= y <= 191
                and z in wanted and 0 <= flags <= 15):
            continue
        out.append((x, y, z, flags))
    return tuple(out)


def _valid_shrub_field(
        field: Any, levels: list[int]
        ) -> Optional[tuple[tuple[int, int, int, int], ...]]:
    """A cached shrub field, validated, or None when malformed
    (the caller then re-probes — fail open, never serve a
    guessed field)."""
    if not isinstance(field, (list, tuple)):
        return None
    wanted = set(levels)
    out: list[tuple[int, int, int, int]] = []
    for entry in field:
        pos = _cache_pos(entry, 4)
        if pos is None:
            return None
        x, y, z, flags = pos
        if not (0 <= x <= 191 and 0 <= y <= 191
                and z in wanted and 0 <= flags <= 15):
            return None
        out.append((x, y, z, flags))
    return tuple(out)


def _box_prefix(points: list[tuple[int, int]]) -> list[list[int]]:
    """Integral image over the 192x192 field rect for O(1)
    11x11 box counts (the anchors x pools scan it replaces cost
    1.4-1.6 s on the measured Zokunthob field: 2,005 anchors x
    3 pools)."""
    ps = [[0] * 193 for _ in range(193)]
    for x, y in points:
        ps[y + 1][x + 1] += 1
    for y in range(1, 193):
        row = ps[y]
        above = ps[y - 1]
        running = 0
        for x in range(1, 193):
            running += row[x]
            row[x] = above[x] + running
    return ps


def _prefix_count(ps: list[list[int]], x0: int, y0: int,
                  x1: int, y1: int) -> int:
    return (ps[y1 + 1][x1 + 1] - ps[y0][x1 + 1]
            - ps[y1 + 1][x0] + ps[y0][x0])


def _score_gather_field(
        field: tuple[tuple[int, int, int, int], ...],
        levels: list[int],
        centre: Optional[tuple[int, int]],
        jobbed: set[tuple[int, int, int]],
        ) -> tuple[Optional[tuple[int, ...]], int, list[str]]:
    """Score a shrub field into the gather box: the 11x11 rect
    around the richest cluster of unmarked, unjobbed, live
    edible-or-brewable shrubs, keyed (useful - travel/10,
    edible, brewable, unmarked total, -distance^2) — the exact
    food-chain scoring, with prefix-sum box counts. Dead shrubs
    count in no pool (sterile-shrub gather, 2026-12-05: a dead
    shrub never yields a GatherPlants job). Returns (box,
    brewable_unmarked across levels, per-level diag outcomes).
    Pure: the same field + jobbed + centre always scores the
    same box, which is what makes the field cache honest."""
    best: Optional[tuple[tuple[float, int, int, int, int],
                         tuple[int, ...]]] = None
    outcomes: list[str] = []
    brewable_unmarked = 0
    for surface_z in levels:
        brew: list[tuple[int, int]] = []
        edible: list[tuple[int, int]] = []
        unmarked: list[tuple[int, int]] = []
        total = 0
        dead_n = 0
        for x, y, z, flags in field:
            if z != surface_z:
                continue
            if flags & _SHRUB_DEAD:
                dead_n += 1
                continue
            total += 1
            if (x, y, z) in jobbed:
                continue
            if not flags & _SHRUB_MARKED:
                unmarked.append((x, y))
                if flags & _SHRUB_BREWABLE:
                    brew.append((x, y))
                if flags & _SHRUB_EDIBLE:
                    edible.append((x, y))
        outcomes.append(
            f"z{surface_z}: ok=True total={total} "
            f"unmarked={len(unmarked)} "
            f"brewable_unmarked={len(brew)} "
            f"edible_unmarked={len(edible)} dead={dead_n}")
        brewable_unmarked += len(brew)
        if not brew and not edible:
            continue
        brew_ps = _box_prefix(brew)
        edible_ps = _box_prefix(edible)
        unmarked_ps = _box_prefix(unmarked)
        for ax, ay in set(brew) | set(edible):
            x0, y0 = max(0, ax - 5), max(0, ay - 5)
            x1, y1 = min(191, ax + 5), min(191, ay + 5)
            brew_n = _prefix_count(brew_ps, x0, y0, x1, y1)
            edible_n = _prefix_count(edible_ps, x0, y0, x1, y1)
            total_n = _prefix_count(unmarked_ps, x0, y0, x1, y1)
            d2 = ((ax - centre[0]) ** 2 + (ay - centre[1]) ** 2
                  if centre is not None else 0)
            # Distance is a real cost, not a tie-break: live
            # Zokunthob the richest box held 24 useful shrubs
            # 112 tiles from the fort while a 17-shrub box sat
            # 12 tiles away — starving dwarves walk the extra
            # 100 tiles per job. One useful shrub is worth
            # ~10 tiles of travel.
            key = (edible_n + brew_n - (d2 ** 0.5) / 10.0,
                   edible_n, brew_n, total_n, -d2)
            if best is None or key > best[0]:
                best = (key, (x0, y0, surface_z, x1, y1, surface_z))
    box = best[1] if best is not None else None
    return box, brewable_unmarked, outcomes


def _derivation_cache_fresh(entry: Any, key: Any,
                            planner_tick: Optional[int],
                            now: float, max_ticks: int,
                            max_age_s: float) -> bool:
    """True when a cached derivation entry may be served: exact
    key match, within the planner-tick TTL and the wall TTL.
    Every malformed shape fails open (False — recompute): a
    non-dict entry, a future/NaN stamp, a planner tick that went
    backwards (planner reset / fort change) or is known on only
    one side. Both ticks unknown (offline stubs with no planner)
    leaves the wall bound as the only TTL."""
    if key is None or not isinstance(entry, dict):
        return False
    if entry.get("key") != key:
        return False
    at = entry.get("at")
    if isinstance(at, bool) or not isinstance(at, (int, float)):
        return False
    age = now - at
    if not (0.0 <= age <= max_age_s):
        return False
    stored_tick = entry.get("planner_tick")
    if stored_tick is not None and not _cache_int(stored_tick):
        return False
    if (stored_tick is None) != (planner_tick is None):
        return False
    if stored_tick is not None and planner_tick is not None:
        if not (0 <= planner_tick - stored_tick < max_ticks):
            return False
    return True


def default_state_dir() -> Path:
    """``~/.config/df-agent-harness`` (or ``$XDG_CONFIG_HOME/...``)."""
    base = os.environ.get("XDG_CONFIG_HOME")
    if base:
        return Path(base) / "df-agent-harness"
    return Path.home() / ".config" / "df-agent-harness"


def _rss_mb(status_path: str = "/proc/self/status") -> Optional[int]:
    """This process's resident set size in MiB, from ``VmRSS``.

    R2-8 tick timing: the daemon's RSS rides on the "tick done"
    line so a leak shows up tick to tick. A missing or malformed
    stat degrades to None, never raises — the tick must not fail
    for a missing stat.
    """
    try:
        with open(status_path, "r", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) // 1024
    except (OSError, ValueError, IndexError):
        return None
    return None


def _parse_autosave_request(text: Any) -> Optional[bool]:
    """Parse the ``print(df.global.ui.main.autosave_request)``
    output (VG-36c flag trace).

    The parser for untrusted input (a Lua print): Lua prints
    exactly ``true`` or ``false``. Anything else — empty output,
    a non-string, extra tokens, ``nil``, ``1``/``0``, a
    differently-cased word — is unparseable and returns None
    (unknown), never a guessed value: a guessed False would hide
    a flip, a guessed True would fake one.
    """
    if not isinstance(text, str):
        return None
    token = text.strip()
    if token == "true":
        return True
    if token == "false":
        return False
    return None


#: DF truncates the autobackup stem to this many characters: a
#: save folder longer than this backs up under its first 20
#: chars, not its full name. Live evidence (2026-12-03): S2's
#: folder gen2-region7-00332-01-15 (24 chars) backs up as
#: gen2-region7-00332-0-YYYYY-MM-DD — the first 20 chars, cut
#: mid-token ("01" -> "0"). The same constant lives in
#: reload_fort.py and fort_watch.py; keep the three in sync.
BACKUP_STEM_MAX_LEN = 20


def _backup_stems(save_dir: str) -> tuple[str, ...]:
    """Stems DF may use for ``save_dir``'s autobackups: the full
    folder name, plus its first ``BACKUP_STEM_MAX_LEN`` chars
    when it is longer (DF truncates the stem — see the
    constant). A short name has exactly one stem. The last stem
    is the one DF writes under. Same rule as
    reload_fort._backup_stems and fort_watch._backup_stems;
    keep the three in sync."""
    if len(save_dir) > BACKUP_STEM_MAX_LEN:
        return (save_dir, save_dir[:BACKUP_STEM_MAX_LEN])
    return (save_dir,)


#: The state-dir file holding the loaded fort's save-dir name
#: (``{"fort": "<save_dir>"}``) — the record the next daemon run
#: compares against, so a fort change across a restart is caught
#: even though the detector itself is fresh. Same small-JSON-file
#: precedent as drain-offset.json / watcher-continuity.json.
FORT_IDENTITY_FILE = "fort-identity.json"


def _read_fort_identity(path: Path | str) -> Optional[str]:
    """The fort recorded in an identity file, or None when the
    file is missing, corrupt, or holds no usable name. Best
    effort — a bad file is "unknown", never a dead start."""
    try:
        data = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    name = data.get("fort")
    return name if isinstance(name, str) and name else None


def _write_fort_identity(path: Path | str, name: str) -> None:
    """Record the loaded fort's save-dir name. Best effort — a
    failed write leaves the previous record, never a dead tick."""
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(json.dumps({"fort": name}))
    except OSError:
        pass


def _dated_backup_name(save_dir: str, year: int,
                       year_tick: int) -> str:
    """Dated-backup dir name for a save dir + in-game date (VG-44).

    DF names an autosave backup ``<stem>-<YYYYY>-<MM>-<DD>``
    (five-digit year — see reload_fort._DATE_RE), the date being
    the CURRENT in-game date: 1,200 ticks per day, 28 days per
    month (same math as attention._date_for_tick, which formats
    the year unpadded). ``stem`` is the save-dir name — or its
    first 20 chars when longer (see :func:`_backup_stems`):
    callers must pass the write stem, not the raw dir name, for
    long names. Raises ValueError on a non-str/empty
    save_dir, a non-int half, a bool, ``year < 1``, or a
    year_tick outside 0..403199 — the caller validates with
    _parse_game_date first; a bad input here is a programming
    error, never a guessed name.
    """
    if not isinstance(save_dir, str) or not save_dir:
        raise ValueError(f"save_dir must be a non-empty str, "
                         f"got {save_dir!r}")
    if isinstance(year, bool) or not isinstance(year, int):
        raise ValueError(f"year must be an int, got {year!r}")
    if isinstance(year_tick, bool) or not isinstance(year_tick, int):
        raise ValueError(
            f"year_tick must be an int, got {year_tick!r}")
    if year < 1:
        raise ValueError(f"year must be >= 1, got {year}")
    if year_tick < 0 or year_tick >= TICKS_PER_YEAR:
        raise ValueError(
            f"year_tick must be in 0..{TICKS_PER_YEAR - 1}, "
            f"got {year_tick}")
    day_of_year = year_tick // TICKS_PER_DAY
    month = day_of_year // 28 + 1
    day = day_of_year % 28 + 1
    return f"{save_dir}-{year:05d}-{month:02d}-{day:02d}"


def _backup_sav_mtime(backup_dir: Path) -> Optional[float]:
    """world.sav mtime of a dated backup dir, or None when it has
    no world.sav (a partial backup) or is unreadable. Never
    raises: an unreadable backup is 'unknown', never a dead
    quicksave."""
    try:
        ws = backup_dir / "world.sav"
        return ws.stat().st_mtime if ws.exists() else None
    except OSError:
        return None


def disk_space_ok(path: Path | str, min_free_bytes: int
                  ) -> tuple[bool, int]:
    """H9 disk-space guard: ``(ok, free_bytes)`` for the
    filesystem holding ``path``. ``ok`` is False when free space
    is below ``min_free_bytes`` OR when free space cannot be
    read at all (fail closed — an unreadable disk is not assumed
    to have room; the caller skips the backup and alerts, and
    the game keeps playing). Never raises on a disk error;
    raises ValueError on a bad threshold (a programming error).
    """
    if isinstance(min_free_bytes, bool) or not isinstance(
            min_free_bytes, int):
        raise ValueError(
            f"min_free_bytes must be an int, got "
            f"{min_free_bytes!r}")
    if min_free_bytes < 0:
        raise ValueError(
            f"min_free_bytes must be >= 0, got {min_free_bytes}")
    try:
        free = shutil.disk_usage(str(path)).free
    except OSError:
        return False, -1
    return free >= min_free_bytes, free


def format_fort_ended_detail(
        signal: Any, focus: Any, world_sav_mtime: Any,
        game_tick: Any) -> str:
    """Journal detail for a fort_ended event (VG-43/LP-16).

    ``fort ended; signal=<signal>; focus=<focus>;
    world.sav=<present (mtime N)|absent>; last game tick=<tick>;
    no death required or expected — detection does not depend
    on a unit_death event``

    ``signal`` names which detector fired (see _handle_fort_ended:
    world_sav_absent / export_region / export_region_dismissed /
    title_no_fort). ``world_sav_mtime`` is the VG-36c save-dir
    snapshot's world.sav mtime at detection (None = absent).
    ``game_tick`` is the last known game tick (None = unknown).
    A fall by insanity, not death — Logem went berserk and the
    fort ended with no death at all (fall 17, 2026-11-30) — so
    the detail states explicitly that no death is required or
    expected. Malformed inputs degrade, never raise: a non-str
    signal prints as repr, a non-numeric mtime reads as absent,
    a non-int tick reads as unknown.
    """
    sig = signal if isinstance(signal, str) and signal \
        else f"{signal!r}"
    if isinstance(world_sav_mtime, (int, float)) \
            and not isinstance(world_sav_mtime, bool):
        sav = f"present (mtime {world_sav_mtime})"
    else:
        sav = "absent"
    tick = (str(game_tick) if isinstance(game_tick, int)
            and not isinstance(game_tick, bool) else "unknown")
    return (f"fort ended; signal={sig}; focus={focus!r}; "
            f"world.sav={sav}; last game tick={tick}; no death "
            "required or expected — detection does not depend "
            "on a unit_death event")


def format_dialog_advance_failure(
        focus: Any, exc: Any, flag: Any, mtime: Any,
        space_fallbacks: Any = None, game_tick: Any = None,
        last_report: Any = None, entry_paused: Any = None) -> str:
    """Journal detail for a failed dialogs.advance (VG-36d).

    ``focus '<value>': <step>: <exc> flag=<true|false|unknown>
    world.sav mtime=<mtime|absent> [space_fallbacks=<n>]
    [last_known_tick=<n>] [entry_paused=<true|false>]
    [last_bus_report='<text>']``

    The step comes from the AdvanceStepError the advance raises
    (``exc.step``, e.g. "is_blocking:tick_after"); an exception
    without one prints with no step segment. ``flag`` is the
    autosave_request value sampled AT the failure point: true/false
    means the RPC server was still alive then, unknown means DF was
    already dead (or the sample itself failed). ``mtime`` is the
    world.sav mtime from the same sample (absent when the save file
    is missing). ``space_fallbacks`` is how many set_paused Space
    fallbacks fired during the advance (None omits the segment).
    ``game_tick`` (VG-51) is the last known absolute game tick from
    the poller's state (a non-int omits the segment) — the tick
    the advance never got to read. ``last_report`` (VG-51) is the
    newest bus report text (the textviewer's text when the
    game-side capture never ran); a non-string or empty value
    omits the segment, a long one is truncated at 200 chars.
    ``entry_paused`` (VG-51 follow-up) is the paused_read entry
    pause state stamped on the failure's exception chain (True:
    the game was paused when the tick read started, so a
    "restore" death was the comparison read, not a write; False:
    it was running, so a "restore" death was the restore's
    SetPauseState write); a non-bool omits the segment (an
    entry-phase failure carries no entry stamp — the flag read
    itself died).

    Malformed inputs degrade, never raise: a non-string focus
    prints as repr, a non-bool flag reads as unknown, a
    non-numeric mtime reads as absent, an error whose str()
    fails prints as repr.
    """
    head = f"focus {focus!r}"
    step = getattr(exc, "step", None)
    if isinstance(step, str) and step:
        head += f": {step}"
    try:
        err = str(exc)
    except Exception:  # noqa: BLE001 - repr fallback, never raise
        err = repr(exc)
    head += f": {err}"
    if flag is True:
        flag_s = "true"
    elif flag is False:
        flag_s = "false"
    else:
        flag_s = "unknown"
    if isinstance(mtime, (int, float)) \
            and not isinstance(mtime, bool):
        mtime_s: Any = mtime
    else:
        mtime_s = "absent"
    detail = f"{head} flag={flag_s} world.sav mtime={mtime_s}"
    if isinstance(space_fallbacks, int) \
            and not isinstance(space_fallbacks, bool):
        detail += f" space_fallbacks={space_fallbacks}"
    if isinstance(game_tick, int) and not isinstance(game_tick, bool):
        detail += f" last_known_tick={game_tick}"
    if isinstance(entry_paused, bool):
        detail += f" entry_paused={str(entry_paused).lower()}"
    if isinstance(last_report, str) and last_report:
        text = last_report
        if len(text) > 200:
            text = text[:200] + "… (truncated)"
        detail += f" last_bus_report={text!r}"
    return detail


class _StuckFarmJobs(Exception):
    """Raised out of the farm task's finish-wait predicate when the
    in-rect PlantSeeds job set has not changed for
    FARM_JOB_STALL_S: the remaining jobs are stuck (F2 — a job
    whose seed is off its tile never completes), not merely slow.
    Carries the stuck job dicts so the caller can suspend them by
    id and name them in the failure. Raised through
    _wait_for_paused, whose finally still restores the entry pause
    state — only TransportError is tolerated there, anything else
    propagates."""

    def __init__(self, jobs: list[dict[str, Any]]) -> None:
        super().__init__(
            f"{len(jobs)} PlantSeeds job(s) stuck: "
            f"{[j.get('id') for j in jobs]}")
        self.jobs = jobs


def _siege_unsealed(state: dict[str, Any],
                    hostiles: Any) -> bool:
    """True while siege-scale hostiles (>=3, the planner's
    SHELTER_HOSTILE_COUNT) are on the map and the shelter is
    not sealed: the civilian alert is not up on a Shelter
    burrow, or any door still reads unlocked. Malformed
    sections read as unsealed (short windows are the safe
    side during a siege); no hostiles reads sealed/clear."""
    if not isinstance(hostiles, list) or len(hostiles) < 3:
        return False
    try:
        from .military import doors_in_state, unlocked_doors
        if not doors_in_state(state) or unlocked_doors(state):
            return True
    except Exception:  # noqa: BLE001 - unknown is unsealed
        return True
    section = state.get("burrows") \
        if isinstance(state, dict) else None
    if not isinstance(section, dict):
        return True
    burrows = section.get("burrows")
    alerts = section.get("alerts")
    idx = section.get("civ_alert_idx")
    if not isinstance(burrows, list) \
            or not isinstance(alerts, list) \
            or not isinstance(idx, int) \
            or isinstance(idx, bool):
        return True
    shelter_ids = {b.get("id") for b in burrows
                   if isinstance(b, dict)
                   and b.get("name") == "Shelter"}
    active = alerts[idx] if 0 <= idx < len(alerts) else None
    alert_up = bool(
        isinstance(active, dict)
        and isinstance(active.get("burrows"), list)
        and shelter_ids.intersection(active["burrows"]))
    return not alert_up


@dataclass
class DaemonConfig:
    """Daemon configuration (JSON file + CLI overrides)."""

    http_host: str = "127.0.0.1"
    http_port: int = DEFAULT_HTTP_PORT
    df_host: str = DEFAULT_DF_HOST
    df_port: int = DEFAULT_DF_PORT
    # The daemon's own Xvfb display. NO DEFAULT: the display is a
    # property of the daemon instance (live :99, scratch :98/:97),
    # and a daemon that guessed would send keystrokes to another
    # fort's game — a scratch daemon defaulting to the live :99 is
    # exactly how the farming-follow-through appoint_noble failed
    # ("no Dwarf Fortress window found on display :99" while its
    # DF ran on :97). The live daemon's config supplies :99 (see
    # dfh.py --display / systemd/urist-daemon.service); a daemon
    # started without one fails in start(), below, before it can
    # act. None is the only "unconfigured" value.
    display: Optional[str] = None
    df_dir: str = ""  # default: <repo>/third_party/df_47_05
    allow_raw_actions: bool = False
    no_auth: bool = False
    # Whether the autonomous planner loop starts paused. Persisted
    # (2026-11-27): the loop state used to live only in memory, so
    # every daemon restart silently reset it to "running" and the
    # first planner tick fired immediately — unpausing the game, and
    # DF died on the unpause (Resetting-textures abort) three times
    # in a row during M1 run #12 attempts. A restart must not reset
    # the loop to running; once the driver pauses the loop, restarts
    # start paused. Default False preserves fresh-daemon behaviour.
    # VG-28: only a real JSON bool is honoured. A malformed value
    # ("false", null, 0, []) used to pass through from_dict
    # untouched — falsy shapes silently ran the loop, truthy
    # shapes reported a non-bool status — so __post_init__
    # normalises anything non-bool to True (fail closed: an
    # unclear operator intent must never unpause into a fort).
    loop_paused: bool = False
    # Poll load measured 2026-11-26 (game paused): lite collect
    # ~1.6s every 2.0s + planner ~3s/30s + slow ~5s/30s = ~98% RPC
    # server saturation -> queueing -> 30s timeouts -> stale replies.
    # 6s/60s cuts that to ~40%: the poller is a watcher, not a
    # real-time feed (the planner does its own full collect).
    fast_interval: float = 6.0
    paused_interval: float = 10.0
    slow_interval: float = 60.0
    planner_interval: float = 30.0
    # Advance window (tick-throughput, 2026-12-12): between
    # planner ticks the game must advance a meaningful number of
    # GAME ticks, not merely sit unpaused for planner_interval
    # wall seconds. Live Zokunthob sat at tick 369497 across
    # decisions 597-609: the paused tick body took 200-700 s
    # (collect/probes/derive/planner) and the 30 s unpaused
    # window advanced 0-3 ticks under CPU contention, so
    # GatherPlants jobs never completed and starving dwarves
    # never ate. The window now waits until the game tick has
    # advanced advance_target_ticks (1200 = one in-game day,
    # enough for a gather/eat job to complete), capped at
    # advance_max_seconds wall so siege/dialog responsiveness is
    # bounded; a modal focus, a critical watcher event, a loop
    # pause, a task, or stop breaks it early. The watchdog
    # re-unpauses (guarded, bounded) if the flag flips back
    # while the loop owns the clock, and journals the measured
    # advance either way — a frozen window is never silent.
    # game-tick-waits (2026-12-14): planner_interval is NOT a
    # minimum unpaused window any more. Waiting BOTH interval
    # wall and target ticks meant the interval bound on a fast
    # fort and the window overshot its target by ~10x (live
    # scratch: interval 10 s / target 100 advanced 1,017 ticks
    # at ~100 ticks/s; R2-1 attempt 1 measured 1,006), collapsing
    # decision cadence. The target is the bound; the wall cap
    # is the safety bound. planner_interval still paces the
    # plain-interval exits (loop paused, task in flight, fort
    # ended, unreadable clock) and the first tick after start.
    # Poll 0.5 s (was 2.0): overshoot past the target is at most
    # one poll of game time — ~50 ticks on a 100 ticks/s fort
    # instead of ~200; the clock read is one Lua print.
    advance_target_ticks: int = 1200
    advance_max_seconds: float = 240.0
    advance_poll_seconds: float = 0.5
    # Throughput step B: planner_max_actions is the SURVIVAL
    # budget (threat P1 + needs P1/P2), kept under its old name
    # for backward compatibility — a config.json written before
    # step B still means the same survival cap. The non-survival
    # budget below is new; the effective cap is the sum (3/tick).
    planner_max_actions: int = 2
    # Throughput step B: the non-survival budget — production,
    # nobles, expansion, and lower-priority needs/threat share
    # this many slots per tick, so a low-priority item runs every
    # tick even when the survival budget is full.
    planner_other_actions: int = 1
    # VG-36d kill-switch: when False, the planner tick never calls
    # dialogs.advance — a blocking focus skips the tick instead
    # (journaled once per focus as dialog_blocked). Default True:
    # the advance runs as before. The flag exists for one
    # diagnostic run (does the loop still crash with zero advance
    # traffic?); it changes nothing else, and the fort stalls
    # while a textviewer is up — that is the point of the run.
    # Set in config.json as {"dialog_advance": false}; no CLI
    # change required (from_dict passes known fields through).
    dialog_advance: bool = True
    # Diary kill-switch (Mikey 2026-11-30): when False, the
    # live-loop diary write in _record_snapshot is skipped
    # entirely — no feed build, no model call, no gap marker,
    # no diary_error rows from the diary path. diary.md is
    # left as-is and the read paths (diary.html serving,
    # rebuild_diary.py) are untouched. Temporary and
    # reversible: flipping the flag back to True (or removing
    # it) and restarting re-enables diary writing. Default
    # True preserves current behaviour.
    # Set in config.json as {"diary_enabled": false}; no CLI
    # change required (from_dict passes known fields through).
    diary_enabled: bool = True
    # HAL diary writer (hal-diary-writer): who writes the diary
    # entries. "llm" (default, shipped) means the daemon's own
    # day-boundary trigger writes them via FreeInference, as
    # before. "external" means the daemon never auto-writes and
    # never auto-GAPs — a Muse-agent worker writes through the
    # /v1/diary/* routes instead (see server/routes_diary.py),
    # with zero provider calls anywhere in that path. The
    # routes refuse to run unless this is "external", so the
    # worker can never race the DeepSeek writer. Temporary
    # trial, like the decider: the trial ends by flipping this
    # back to "llm" (and diary_enabled to true) — the provider
    # path stays in the tree, tested, and working. Set in
    # config.json as {"diary_writer": "external"}; no CLI
    # change required (from_dict passes known fields through).
    diary_writer: str = "llm"
    # LLM live play (step 2): who decides the live ticks.
    # "rule" (default, shipped) means the deterministic rule
    # engine decides every tick, exactly as before — the model
    # decider is never constructed. "llm" means the daemon
    # constructs a ModelDecider and the Planner asks it first,
    # falling back to the rule engine per tick on any model
    # failure (design §2.5). The flip to "llm" is human-gated
    # (design §4 step 3) — this flag only makes it possible.
    # "external" means the daemon constructs an ExternalDecider
    # (hal-decider-bridge, Shape B): HAL posts decisions into
    # a one-slot inbox and the decider pops one per tick,
    # never calling a provider — the "llm" path stays intact
    # for the flip back when the HAL trial ends. Set in
    # config.json as {"decider": "external"}.
    # Set in config.json as {"decider": "llm"}; no CLI change
    # required (from_dict passes known fields through).
    decider: str = "rule"
    # Reflection/dreaming (R2-28): the daemon's own thread runs
    # reflection.reflect every reflection_interval_s; a pass
    # only distils when the journal importance since the last
    # watermark reaches reflection_threshold. Outside the
    # planner tick by construction. Set in config.json.
    reflection_interval_s: float = 60.0
    reflection_threshold: int = 20
    # Model-written reflection synthesis (RR4-3): when True
    # AND the decider is "llm", each reflection run makes one
    # model call (decision_llm.synthesize_text) to rewrite
    # the deterministic synthesis; any failure falls back to
    # deterministic with the error named. Rule/external
    # deciders never call a provider from reflection.
    reflection_model_synthesis: bool = True

    def __post_init__(self) -> None:
        if not isinstance(self.loop_paused, bool):
            self.loop_paused = True
        if self.decider not in ("rule", "llm", "external"):
            raise ValueError(
                f"bad decider: {self.decider!r} "
                f"(want 'rule', 'llm' or 'external')")
        if isinstance(self.reflection_interval_s, bool) \
                or not isinstance(
                    self.reflection_interval_s, (int, float)) \
                or not 1.0 <= self.reflection_interval_s <= 86400.0:
            raise ValueError(
                f"bad reflection_interval_s: "
                f"{self.reflection_interval_s!r}")
        if isinstance(self.reflection_threshold, bool) \
                or not isinstance(self.reflection_threshold, int) \
                or not 1 <= self.reflection_threshold <= 100000:
            raise ValueError(
                f"bad reflection_threshold: "
                f"{self.reflection_threshold!r}")
        if not isinstance(self.reflection_model_synthesis,
                          bool):
            raise ValueError(
                f"bad reflection_model_synthesis: "
                f"{self.reflection_model_synthesis!r}")
        if self.diary_writer not in ("llm", "external"):
            raise ValueError(
                f"bad diary_writer: {self.diary_writer!r} "
                f"(want 'llm' or 'external')")
        if isinstance(self.advance_target_ticks, bool) \
                or not isinstance(self.advance_target_ticks, int) \
                or not 0 <= self.advance_target_ticks <= 403200:
            raise ValueError(
                f"bad advance_target_ticks: "
                f"{self.advance_target_ticks!r}")
        for _name, _val, _lo, _hi in (
                ("advance_max_seconds", self.advance_max_seconds,
                 0.1, 3600.0),
                ("advance_poll_seconds", self.advance_poll_seconds,
                 0.01, 60.0)):
            if isinstance(_val, bool) \
                    or not isinstance(_val, (int, float)) \
                    or not _lo <= _val <= _hi:
                raise ValueError(f"bad {_name}: {_val!r}")
        if isinstance(self.live_checkpoint_keep, bool) \
                or not isinstance(self.live_checkpoint_keep, int) \
                or not 0 <= self.live_checkpoint_keep <= 100:
            raise ValueError(
                f"bad live_checkpoint_keep: "
                f"{self.live_checkpoint_keep!r}")
        if isinstance(self.live_checkpoint_interval, bool) \
                or not isinstance(
                    self.live_checkpoint_interval, (int, float)) \
                or not 60.0 <= self.live_checkpoint_interval \
                <= 86400.0:
            raise ValueError(
                f"bad live_checkpoint_interval: "
                f"{self.live_checkpoint_interval!r}")
    backoff_s: float = 180.0
    quicksave_interval: float = 1800.0
    #: Poll budget for one quicksave, from the unpause. A
    #: mature fort's save takes 45-120 s on this hardware
    #: (live S2 2026-12-04: 97-104 s for the 28 MB world.sav;
    #: ~110 s on scratch under load), so the old 90 s poll
    #: expired while the save was still writing and logged a
    #: false QUICKSAVE FAILED — four consecutive stop-time
    #: failures, three of which had in fact saved. 150 s
    #: covers the observed range; the progress extension
    #: below covers the tail. Settable via config.json.
    quicksave_poll_seconds: float = 150.0
    #: Extra wait granted once, only while the staging file
    #: (data/save/current/world.sav) is still growing at the
    #: poll deadline — a growing staging file proves the save
    #: is alive, so cutting it off would report a live save
    #: as failed. Bounded by the stop budget when the caller
    #: passes one (stop()).
    quicksave_progress_extension_seconds: float = 30.0
    #: Grace before the quicksave check declares failure: one
    #: more backup listing after this many seconds, paid ONLY
    #: when the poll's verdict would be a failure (a verified
    #: save never waits for it). Live 2026-12-04,
    #: daemon_error 2772: the dated backup landed ~0.6 s
    #: after the poll's final listing (dir mtime 06:25:34.7,
    #: error 06:25:35.3) and the check false-alarmed on a
    #: save that was never lost — 2 s covers the observed
    #: race with margin, and fits the stop window (the 165 s
    #: stop budget leaves 15 s of the 180 s TimeoutStopSec
    #: for teardown). Settable via config.json.
    quicksave_grace_seconds: float = 2.0
    #: H9 disk-space guard: below this many free bytes on the
    #: save filesystem the daemon skips the quicksave (stops
    #: creating backups) and journals a daemon_error — the game
    #: keeps playing. Grounded 2026-12-03: the live S2 backup
    #: is ~47 MB and the worst-case growth at the 1800 s
    #: interval is ~2.2 GB/day of continuous play, so 10 GiB is
    #: ~4 days of runway; the VM has 111 GiB free and Mikey's
    #: machine 144 GiB, so the guard is far from tripping
    #: today. Settable via config.json (from_dict passes known
    #: fields).
    min_free_disk_bytes: int = 10 * 1024 ** 3
    #: Scheduled live checkpoints (2026-12-13): after every
    #: verified quicksave (and on a periodic pointer check, so
    #: a fresh embark / a quicksave-failure stretch is covered
    #: too) the daemon copies the on-disk save OUTSIDE the DF
    #: tree to <state-dir>/checkpoints, verified against a
    #: sha256 manifest, deduped by world.sav hash, pruned to
    #: the newest live_checkpoint_keep. The live Zokunthob
    #: save was lost when third_party/df_47_05 vanished (VM
    #: replacement / disk-quota churn) because R2-29
    #: checkpoints existed but nothing scheduled one for live.
    #: keep=0 disables scheduling entirely. Settable via
    #: config.json.
    live_checkpoint_keep: int = checkpoints.DEFAULT_LIVE_KEEP
    live_checkpoint_interval: float = 1800.0
    drink_warn: int = 20
    drink_critical: int = 5
    food_warn: int = 15
    food_critical: int = 5

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "DaemonConfig":
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in data.items() if k in known})

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def load_config(state_dir: Path) -> DaemonConfig:
    """Load ``config.json`` from the state dir.

    An absent file is a fresh daemon: plain defaults
    (``loop_paused`` False). A file that exists but cannot be
    honoured — malformed JSON, a non-object document, an
    unreadable file, or a value ``DaemonConfig`` rejects (bad
    ``decider``/``diary_writer``) — falls back to defaults with
    ``loop_paused`` True (VG-28, fail closed). The old fallback
    returned plain defaults, so an operator's explicit
    ``"loop_paused": true`` next to one bad value silently
    became False, and the startup ``save_config`` then wrote
    False over the file: the restart unpaused into the fort.
    """
    path = state_dir / "config.json"
    try:
        raw = path.read_text()
    except FileNotFoundError:
        return DaemonConfig()
    except OSError:
        return DaemonConfig(loop_paused=True)
    try:
        data = json.loads(raw)
        if isinstance(data, dict):
            return DaemonConfig.from_dict(data)
    except ValueError:
        pass
    return DaemonConfig(loop_paused=True)


def save_config(state_dir: Path, config: DaemonConfig) -> None:
    """Write ``config.json`` atomically (temp file + rename).

    A torn write (SIGKILL at the stop timeout landing inside
    ``set_loop_paused``'s save) used to leave truncated JSON
    behind; the next start read it as malformed and reset
    ``loop_paused`` to the default. Rename is atomic on the
    same filesystem, so readers only ever see the old file or
    the new one, never a half-written mix (VG-28).
    """
    state_dir.mkdir(parents=True, exist_ok=True)
    tmp = state_dir / (f".config.json.tmp-{os.getpid()}"
                       f"-{threading.get_ident()}")
    try:
        tmp.write_text(json.dumps(config.to_dict(), indent=2))
        os.replace(tmp, state_dir / "config.json")
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass


def load_or_create_token(state_dir: Path,
                         no_auth: bool = False) -> Optional[str]:
    """Return the bearer token, or None when auth is disabled.

    ``DFH_AGENT_TOKEN`` wins; else the token file (created on first
    run, mode 0600); ``no_auth`` disables auth entirely.
    """
    if no_auth:
        return None
    env = os.environ.get("DFH_AGENT_TOKEN")
    if env:
        return env
    path = state_dir / "token"
    try:
        token = path.read_text().strip()
        if token:
            return token
    except OSError:
        pass
    token = secrets.token_hex(16)
    state_dir.mkdir(parents=True, exist_ok=True)
    path.write_text(token + "\n")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return token


_GOAL_EXPR = re.compile(
    r"^\s*(drink|food|population|idlers|threats|wood|stone|barrels|seeds)"
    r"\s*(>=|<=|==|!=|>|<)\s*(\d+)\s*$")


def evaluate_goal(expression: str, state: dict[str, Any]) -> Optional[bool]:
    """Evaluate a goal expression (``drink >= 40``) over live state.

    Returns None for an unparseable expression. Only the listed
    variables and comparison operators are supported — no ``eval``.
    """
    m = _GOAL_EXPR.match(expression or "")
    if not m:
        return None
    name, op, raw = m.group(1), m.group(2), int(m.group(3))
    s = state_summary(state)
    value = {
        "drink": s["drink"], "food": s["food"],
        "population": s["citizens"], "threats": len(s["hostiles"]),
        "wood": s["wood"], "stone": s["stone"],
        "barrels": s["barrels"], "seeds": s["seeds"],
        "idlers": sum(1 for c in s["citizen_list"]
                     if isinstance(c, dict) and c.get("idle")),
    }[name]
    # An unknown level (a malformed stock reads as None in the
    # summary) has no verdict: comparing None would raise, and
    # "!=" would wrongly report True on an unknown stock.
    if type(value) is not int:
        return None
    return {"==": value == raw, "!=": value != raw,
            ">": value > raw, "<": value < raw,
            ">=": value >= raw, "<=": value <= raw}[op]


# ----------------------------------------------------------------------
# Composed tasks (PROTOCOL.md §4.3): action + end-effect verification
# ----------------------------------------------------------------------

#: task name -> (act name, kwargs builder, end-effect check).
#: The end effect is verified by re-reading state after the job is
#: queued and (bounded) waiting for the queued job to leave the job
#: list — a job that disappears was worked (or cancelled; the
#: cancellation is detected via the newest report).
TASK_DEFS: dict[str, dict[str, Any]] = {
    "brew": {"action": "queue_job", "job": "brew",
             "need": "still", "wait_job": "CustomReaction"},
    # Kitchen. Cook routes through a MANAGER ORDER (PrepareMeal),
    # not queue_job: a direct PrepareMeal job runs its timer and
    # vanishes producing nothing (live 2026-12-04, scratch fort:
    # six direct variants, zero item-level change), while a
    # manager-order PrepareMeal cooks — one raw food stack in, one
    # FOOD stack out, per meal (six meals, live 2026-12-04). The
    # route needs an appointed manager (the order sits
    # unvalidated without one), a kitchen, and a dwarf with the
    # COOK labor. "job" stays the JOB_SPECS key for the shared
    # family/material accounting; "job_type" is the manager-order
    # job type the branch creates.
    "cook": {"action": "manager_order_create", "job": "cook",
             "job_type": "PrepareMeal",
             "need": "kitchen", "wait_job": "PrepareMeal"},
    # Smelter. Smelt routes through a MATERIAL-SPECIFIC manager
    # order (SmeltOre), not queue_job: four direct SmeltOre
    # shapes consumed ore + fuel and produced no bar (r2-20),
    # and a BARE order (no ore named) dispatches as "Smelt
    # unknown material Ore", completes vacuously, and eats 1
    # fuel + 1 arbitrary boulder with no bar. The working job
    # (live 2026-12-04, scratch fort, job #1271 dumped — see
    # docs/ADVANCED_MECHANICS.md §9) is manager-created with
    # mat_type 0 / mat_index the ore's 0-based raws.inorganics
    # index, job_items [BOULDER 0/<ore> x1] + [BAR 7 (COAL) x1],
    # and yields FOUR bars per boulder (gold proven: 1 boulder +
    # 1 charcoal -> 4 gold bars). The route needs an appointed
    # manager WITH an office (orders sit unvalidated without an
    # office on forts with 20+ dwarves — the task ensures the
    # office at runtime), a smelter, ore on hand, and fuel.
    # "job" stays the JOB_SPECS key for the shared family/material
    # accounting; "job_type" is the manager-order job type the
    # branch creates. The task's kwargs carry "ore_token" (the
    # ore to smelt) and "product" (the bar it yields, for the
    # postcondition) — both required, both named, never guessed.
    "smelt_ore": {"action": "manager_order_create", "job": "smelt_ore",
                  "job_type": "SmeltOre",
                  "need": "smelter", "wait_job": "SmeltOre"},
    # make_weapon routes through a NAMED MakeWeapon manager order
    # (live 2026-12-04, job #266): the order names the weapon
    # (item_type WEAPON + item_subtype, e.g. 3 = short sword) and
    # the bar metal (mat_type 0, mat_index the metal's index — 1
    # for GOLD). A bare order is refused by manager_order_create.
    # "job" stays the JOB_SPECS key for the shared family/material
    # accounting; "job_type" is the manager-order job type the
    # branch creates. The task's kwargs carry "mat_token" (the bar
    # metal, e.g. "GOLD"), "product" (the weapon material, for the
    # postcondition), and "item_subtype" (the weapon — required,
    # never guessed). Needs a forge, an appointed manager WITH an
    # office, 1 bar + 1 fuel per weapon, and a forge labor on some
    # dwarf before the job is claimed (the planner's forge rule
    # owns the labor gate; this task does not change the planner).
    "make_weapon": {"action": "manager_order_create",
                    "job": "make_weapon", "job_type": "MakeWeapon",
                    "need": "forge", "wait_job": "MakeWeapon"},
    "make_bed": {"action": "queue_job", "job": "make_bed",
                 "need": "carpenter", "wait_job": "CustomReaction"},
    "make_barrel": {"action": "queue_job", "job": "make_barrel",
                    "need": "carpenter", "wait_job": "CustomReaction"},
    # LP-13: memorial slabs (mason's workshop; the planner rule is
    # the primary route, these let the model run them as tasks).
    "make_slab": {"action": "queue_job", "job": "make_slab",
                  "need": "mason", "wait_job": "ConstructSlab"},
    "engrave_slab": {"action": "queue_job", "job": "engrave_slab",
                     "need": "mason", "wait_job": "EngraveSlab"},
    "gather": {"action": "designate_gather",
               "need": None, "wait_job": "GatherPlants"},
    "farm": {"action": "set_farm_crop",
             "need": None, "wait_job": "PlantSeeds"},
    # R2-14 (flood wiring): the composed drain task. Stateful like
    # farm/gather: it drains the daemon's CURRENT detected flood
    # (the cached detection + response plan from the last planner
    # tick), so it refuses when there is no flood to drain instead
    # of digging a guessed tunnel. The runner is
    # _run_drain_flood_task; the spec's need/wait_job describe it
    # for the catalog (no single workshop; the wait is on Dig
    # jobs). The drain's safety check is flood.drain_check —
    # never check_dig_box (the doc's tension: a deliberate drain
    # tunnel toward water is exactly what that check refuses).
    "drain_flood": {"action": "drain_flood", "need": None,
                    "wait_job": "Dig"},
    # Clothing (R2-19, CLOTHING.md §7/§8): weave at the loom,
    # garments at the clothier's. wait_job is the live job-type
    # name jobs.lua emits (not the fixture's drifted id).
    "weave_cloth": {"action": "queue_job", "job": "weave_cloth",
                    "need": "loom", "wait_job": "WeaveCloth"},
    "make_shoes": {"action": "queue_job", "job": "make_shoes",
                   "need": "clothier", "wait_job": "MakeShoes"},
    "make_shirt": {"action": "queue_job", "job": "make_shirt",
                   "need": "clothier", "wait_job": "MakeArmor"},
    "make_trousers": {"action": "queue_job",
                      "job": "make_trousers",
                      "need": "clothier", "wait_job": "MakePants"},
    "make_gloves": {"action": "queue_job", "job": "make_gloves",
                    "need": "clothier", "wait_job": "MakeGloves"},
    "make_helm": {"action": "queue_job", "job": "make_helm",
                  "need": "clothier", "wait_job": "MakeHelm"},
    # Industries (R2-20): charcoal + ash at the wood furnace.
    # These are the ONLY industry JOB_SPECS proven live (jobs
    # 145/146 on the scratch fort: make_charcoal + make_ash
    # completed in ~37s, wood 122 -> 120, bars 0 -> 2). No
    # smelt / cut / forge / glass / kiln / soap task lands
    # until its JOB_SPEC is proven live — smelt_ore and
    # cut_gems are BLOCKED (they consume inputs and make
    # nothing via the direct job path), so no task for them.
    # wait_job is the live job-type name jobs.lua emits.
    "make_charcoal": {"action": "queue_job", "job": "make_charcoal",
                      "need": "woodfurnace",
                      "wait_job": "MakeCharcoal"},
    "make_ash": {"action": "queue_job", "job": "make_ash",
                 "need": "woodfurnace", "wait_job": "MakeAsh"},
    # Milling furniture (R2-19, CLOTHING.md §9): the quern and
    # millstone are made at the carpenter's (wood) and the
    # mechanisms at the mechanic's; the furniture items are what
    # a quern/millstone workshop build consumes. wait_job is the
    # live job-type name jobs.lua emits.
    "construct_quern": {"action": "queue_job",
                        "job": "construct_quern",
                        "need": "carpenter",
                        "wait_job": "ConstructQuern"},
    "construct_millstone": {"action": "queue_job",
                            "job": "construct_millstone",
                            "need": "carpenter",
                            "wait_job": "ConstructMillstone"},
    "construct_mechanisms": {"action": "queue_job",
                             "job": "construct_mechanisms",
                             "need": "mechanic",
                             "wait_job": "ConstructMechanisms"},
}

#: Multi-step recipes (R3-P0-4, ADVANCED_MECHANICS §0): a task whose
#: spec carries "steps" runs them in order, each step verified, and
#: a failed step stops the recipe with a diagnosis naming the step.
#: The single-action form above stays as a one-step task.
#: "need"/"wait_job" are None for a recipe — no single workshop or
#: job to wait for; each step verifies itself. "action": "recipe"
#: marks the form (the offline TASK_DEFS test requires the keys).
RECIPE_DEFS: dict[str, dict[str, Any]] = {
    # Stock drink: make a barrel at the Carpenter's, then brew at
    # the Still. The first runnable recipe — both steps exist as
    # verified single tasks, and the fort has both workshops. The
    # live-proof vehicle for the framework (R3-P0-4 bar).
    "stock_drink": {"action": "recipe", "need": None,
                    "wait_job": None,
                    "steps": [{"task": "make_barrel"},
                              {"task": "brew"}],
                    "preconditions": [
                        "a Carpenters workshop; 1 wood",
                        "a Still workshop; 1 brewable plant + "
                        "1 empty barrel"]},
    # Shoes from raw thread: weave at the loom, then cut at the
    # clothier's. The second runnable recipe — both steps exist
    # as verified single tasks, and the chain is the one the
    # clean base is stuck on (275 thread, no loom, no clothier).
    # Its own live proof doubles as framework evidence alongside
    # stock_drink (whose end-to-end live proof is still open).
    "make_shoes_from_thread": {"action": "recipe", "need": None,
                               "wait_job": None,
                               "steps": [{"task": "weave_cloth"},
                                         {"task": "make_shoes"}],
                               "preconditions": [
                                   "a Loom workshop; 1 thread",
                                   "a Clothiers workshop; 1 cloth"]},
}

# Recipes live in TASK_DEFS alongside the single-action tasks so
# the catalog, the /v1/tasks routes and run_task see one registry.
TASK_DEFS.update(RECIPE_DEFS)

#: Surface crops the farm task knows live in farm_plan
#: (SURFACE_CANDIDATES — verified live 2026-11-27: depth 0-0,
#: biome flags + seasons from the plant raws; 2026-11-29:
#: brewability from the DF wiki Crop table's [Drink] column).
#: farm_plan.SURFACE_CANDIDATES is the twin of the planner's
#: _FARM_CROPS (same surface set) — the two lists must agree;
#: test_planner pins it.


#: Maximum recipe nesting: a recipe step may run another recipe,
#: but a recipe that (directly or indirectly) contains itself must
#: stop with a named failure, never recurse forever.
_MAX_RECIPE_DEPTH = 3


#: Depot-plan re-probe interval (seconds of wall clock): the depot
#: site derivation (placement slice renders + the Lua wagon-path
#: flood-fill) is the most expensive part of _compute_trading, so a
#: cached plan — buildable or refused — is reused until this long
#: has passed. A re-probe also refreshes the site after a failed
#: build, so a doomed site is not re-proposed forever. 600 s is ~9
#: planner ticks at the live ~60-70 s tick period.
DEPOT_PLAN_REPROBE_S = 600.0

#: Depot site search radius (tiles from the fort centre), passed
#: to ``placement.find_sites`` as ``search_radius``. 20 keeps the
#: search on ground the wagon probe can actually reach from the
#: fort (a depot 30 tiles out needs a 30-tile wagon road before
#: anything else works), and it is the radius every live geometry
#: run covered (depot-plan-radius PROOF: variants A/C at r20). The
#: finder now refuses rather than clamps a radius it cannot honour
#: (map edge, out of range), and the derivation below turns that
#: refusal into a status the model sees — never a silent smaller
#: search. A caller that wants a wider search changes this name,
#: not the call site.
DEPOT_PLAN_RADIUS = 20

#: Farm season-plan re-probe interval (seconds of wall clock):
#: the plan costs ~12 RPC probes (one site probe per plot, one
#: seeds probe, one crop probe per candidate), so a cached plan
#: is reused until this long has passed — the same reasoning as
#: DEPOT_PLAN_REPROBE_S, but shorter: seeds change faster than
#: depot sites (gathering/planting moves them within a season),
#: and a stale plan is what would let the planner's suggestion
#: disagree with the farm task's fresh plan. 120 s is ~2 planner
#: ticks at the live ~60-70 s tick period. The farm task itself
#: always recomputes fresh (see _run_farm_task); this cache is
#: only the planner's suggestion. A re-probe also refreshes the
#: plan after a plot is built, so a new plot is not missing from
#: it forever — and the cache is reused only while it still
#: covers exactly the current built plots (see
#: _derive_farm_plan).
FARM_PLAN_REPROBE_S = 120.0
#: Fishing viability reprobe interval (fishery-route): the
#: probe_fishing map scan measured ~16 s under live-fort
#: contention; water/shore/species change on season timescales.
FISHING_REPROBE_S = 600.0

#: Farm finish-wait stall window (farm-plant-guard, 2026-12-05):
#: the wall seconds with NO change in the in-rect PlantSeeds job
#: set after which the remaining jobs are declared stuck. A
#: healthy job takes ~50 s of continuous game time (spring-239
#: replay watch: one job per ~45-50 s with one planter); the
#: finish wait's 1 s bursts advance the game slower than wall
#: time, so a healthy job can take ~100 s wall — 240 s is ~2x
#: that with margin, and a job whose seed is off its tile (F2:
#: job 179 stuck 500+ s, dwarf standing on the tile, seed on the
#: adjacent tile) never completes at all. The window only bites
#: when the caller's wait exceeds it; with the driver's 120 s
#: default the plain finish timeout still bounds the task.
#: jobs.lua reports worker=None even for a CLAIMED PlantSeeds job
#: (FARMING.md), so the stall signal is the job-id set alone —
#: never the worker.
FARM_JOB_STALL_S = 240.0

#: Farm plant-verification window (farm-plant-guard, 2026-12-05):
#: after the PlantSeeds jobs finish, the task polls the plot rect
#: for plant objects of the crop species for up to this long. A
#: plant object exists the moment its job completes, so 60 s is
#: slack for a tick-boundary lag, not growing time — a crop that
#: needs the full window and still shows nothing has not grown.
FARM_PLANT_VERIFY_S = 60.0

#: Water-scan cadence (R2-14 flood wiring): the fort-bbox water
#: scan runs at most once per this many planner ticks (plus a
#: re-scan after a drain task, plus a forced scan the tick after
#: a dig warning names water) — never per tick, never full-map.
#: 10 ticks is ~10 minutes at the live ~60-70 s tick period; a
#: flood that starts between polls is caught by the next one,
#: and the per-tick detection on the cached scan costs nothing.
WATER_SCAN_EVERY_TICKS = 10

#: Water-scan cadence in GAME ticks (tick-throughput,
#: 2026-12-12): the planner-tick modulo above rescanned on
#: every daemon restart (planner.ticks resets to 0, and
#: 0 % 10 == 0) — live flood probe_ms was 16-19 s on restart
#: ticks that came every 1-2 decisions, pure paused-body waste
#: while the game tick was frozen. The scan is now due when
#: the game tick has advanced this far since the last scan
#: (12000 = 10 advance windows of 1200, the old 10-planner-tick
#: cadence in game time), with the last scan's absolute tick
#: persisted in the state dir so a restart does not rescan a
#: fort whose clock has barely moved. A rewind (current tick
#: below the last scan) is due at once: a new timeline gets a
#: fresh scan. The modulo remains only as the no-clock /
#: never-scanned fallback.
WATER_SCAN_EVERY_GAME_TICKS = 12000

#: Largest fort bbox (tiles) the water scan will cover: the scan
#: reads ~30 us per tile, so this caps it at ~4.5 s of paused
#: game time. A bigger bbox refuses with a journal note instead
#: of wedging DF (the survey's full-map lesson: a full-map
#: per-tile read wedged DF for 180 s+).
WATER_SCAN_MAX_TILES = 150_000

#: Flood event severity mapping (flood severity -> bus severity):
#: make_event only accepts critical / warning / notice / info.
_FLOOD_EVENT_SEVERITY = {"critical": "critical",
                         "danger": "warning",
                         "watch": "notice",
                         "none": "info"}

#: Item-values re-probe interval (seconds of wall clock): the
#: per-item value probe walks every in-play item, so the grouped
#: goods are cached and re-probed at most this often — same
#: reasoning as DEPOT_PLAN_REPROBE_S. The sell LIST itself is
#: rebuilt every tick from the cached goods (stocks change within
#: a season, so a season-only rebuild would go stale); only the
#: probe is cached.
ITEM_VALUES_REPROBE_S = 600.0

#: Failure backoffs (pre-snapshot-latency): a FAILED expensive
#: probe must not re-run every planner tick. Before this, the
#: depot derivation cached only a successful plan (every refusal
#: path -- no rects, no trade stockpile, no entrance, probe
#: error -- re-ran find_sites + the wagon-path probe each tick),
#: the item-values probe re-walked every item each tick after a
#: failure (discarding the stale goods it already held), and a
#: failed nobles probe re-ran up to 4x within one tick (broker,
#: leader, manager, broker-present). Refusals/failures are now
#: cached with the invalidation keys named at each cache site.
# Refusals outlive plans (trading-probe-latency): the live tick
# period is ~276 s, not the 60-70 s the 600 s TTLs were calibrated
# for, so 600 s re-probed every ~3rd tick. A refusal's unblock
# events (trade stockpile named/moved, entrance appearing, centre
# moving) invalidate via the signature; terrain-only unblocks
# (a felled tree opening a rect) wait out the TTL, as they already
# did. 1800 s is ~7 live ticks.
DEPOT_PLAN_REFUSAL_CACHE_S = 1800.0
# Item-values failure backoff base (trading-probe-latency): the
# probe walks every in-play item under a 120 s timeout, and on
# the live fort it costs ~120 s (trading probe_ms 126223 ms,
# 2026-12-11) -- a timeout failure retried at the plain 600 s
# reprobe burned 120 s every ~3rd tick and produced no sell
# list. Consecutive failures double the interval from this base
# (also at least ITEM_VALUES_SLOW_FACTOR x the failed probe's
# duration), capped at ITEM_VALUES_MAX_INTERVAL_S; a slow
# SUCCESS likewise stretches its own reprobe interval to
# SLOW_FACTOR x its duration, so the walk is at most ~1/6 of
# wall time however big the fort grows.
ITEM_VALUES_FAILURE_BACKOFF_S = ITEM_VALUES_REPROBE_S
ITEM_VALUES_MAX_INTERVAL_S = 3600.0
ITEM_VALUES_SLOW_FACTOR = 6.0

#: Thread-reach cache (pre-snapshot-latency): probe_thread_reach
#: walks IN_PLAY + up to 4 canWalkBetween per type/z-level and
#: ran every planner tick. Reachability only changes when
#: textile stock, the anchor, or the layout changes (all in the
#: key) or when digging opens a path (not in the collect -- the
#: tick TTL bounds that staleness; the stairwell rule still
#: carves from the cached levels, and a newly-opened path reads
#: reachable at most THREAD_REACH_CACHE_TICKS ticks late).
THREAD_REACH_CACHE_TICKS = 3
THREAD_REACH_CACHE_MAX_AGE_S = 1800.0

#: Nobles cache (flood-probe-latency): the probe is trivial Lua
#: but cost 5867 ms live (RPC + pause round-trip) and ran every
#: planner tick. Appointments change only via ui:appoint_noble
#: (which invalidates this cache — see _ui_appoint_noble) or a
#: holder dying / leaving, which the tick+wall TTL bounds: a
#: dead manager reads present for at most this many ticks,
#: the same staleness shape as THREAD_REACH_CACHE_*. A FAILED
#: probe is still cached only within its tick (next tick
#: retries), never across ticks.
NOBLES_CACHE_TICKS = 3
NOBLES_CACHE_MAX_AGE_S = 600.0

#: Column classes a dig-site stair tile may stand on (dig-ok1,
#: 2026-12-04): the ground a dwarf stands on to dig a down-stair,
#: or the already-dug stair itself ("passage"). The vocabulary is
#: column.lua's classify(): floor/soil/stone/mineral are solid
#: ground, passage is a stair/ramp. Everything else — air, open
#: space/sky, cavern space, water, magma, aquifer, a plant — is
#: not a stair tile, and an unknown class fails closed the same
#: way: a level is only accepted when its stair tile reads one of
#: these, never on an unrecognised label.
_DIG_STAIRS_GROUND_CLASSES = frozenset((
    "floor", "soil", "stone", "mineral", "passage",
))


def _step_label(step: Any) -> str:
    """One step as a short label ("task:brew", "build_furniture",
    "verify workshop_exists"). Malformed steps label as such — the
    label names the step in the failure, so it must never raise."""
    if not isinstance(step, dict):
        return "malformed step"
    if isinstance(step.get("task"), str):
        return f"task:{step['task']}"
    if isinstance(step.get("action"), str):
        return str(step["action"])
    if isinstance(step.get("verify"), str):
        return f"verify {step['verify']}"
    return "malformed step"


def _step_plan_line(step: Any) -> str:
    """One step as a dry-run plan line (GET /v1/tasks/{name}/plan)."""
    if not isinstance(step, dict):
        return "malformed step (needs exactly one of task/action/verify)"
    if isinstance(step.get("task"), str):
        return (f"run the {step['task']} task (its own end effect "
                "is verified)")
    if isinstance(step.get("action"), str):
        kwargs = step.get("kwargs") or {}
        params = " ".join(f"{k}={v}" for k, v in kwargs.items()
                          if isinstance(kwargs, dict))
        tail = f" {params}" if params else ""
        return f"run action {step['action']}{tail} (verified)"
    if isinstance(step.get("verify"), str):
        return f"verify {step['verify']} (state re-read, no action)"
    return "malformed step (needs exactly one of task/action/verify)"


def _resolve_kwargs(kwargs: Any,
                    params: dict[str, Any]) -> tuple[dict[str, Any],
                                                     str | None]:
    """Resolve a step's "$param" placeholders from the recipe
    call's kwargs. Only top-level string values starting with "$"
    are substituted; anything else passes through unchanged.
    Returns (resolved kwargs, missing parameter name or None).
    A missing parameter is a step failure, never a silent skip."""
    if not isinstance(kwargs, dict):
        return {}, "kwargs"
    resolved: dict[str, Any] = {}
    for key, value in kwargs.items():
        if isinstance(value, str) and value.startswith("$"):
            name = value[1:]
            if name not in params:
                return {}, name
            resolved[key] = params[name]
        else:
            resolved[key] = value
    return resolved, None


def _verify_predicate(name: str, step: dict[str, Any],
                      state: dict[str, Any]) -> tuple[bool, str,
                                                      str | None]:
    """Evaluate one verify step against a fresh state read.
    Returns (ok, reason, fix). A failed check names what was
    expected and what the state actually holds; the fix names the
    corrective action. An unknown predicate fails, never passes —
    a check that cannot be evaluated must not green-light a step."""
    buildings = (state.get("buildings") or {}).get("list") or []
    if name == "workshop_exists":
        subtype = step.get("subtype")
        if not isinstance(subtype, str) or not subtype:
            return (False, "verify workshop_exists needs a "
                    "'subtype' string", None)
        for b in buildings:
            if (isinstance(b, dict) and b.get("type") == "Workshop"
                    and b.get("subtype") == subtype):
                return (True, f"{subtype} workshop exists", None)
        return (False, f"no {subtype} workshop exists",
                f"Fix: build a {subtype} workshop first.")
    if name == "building_exists":
        btype = step.get("type")
        subtype = step.get("subtype")
        if not isinstance(btype, str) or not btype:
            return (False, "verify building_exists needs a "
                    "'type' string", None)
        for b in buildings:
            if not isinstance(b, dict) or b.get("type") != btype:
                continue
            if subtype is not None and b.get("subtype") != subtype:
                continue
            return (True, f"{btype} building exists", None)
        want = btype if subtype is None else f"{subtype} {btype}"
        return (False, f"no {want} building exists",
                f"Fix: build a {want} first.")
    if name == "stock_at_least":
        kind = step.get("kind")
        units = step.get("units")
        if kind not in ("drink", "food", "wood", "stone"):
            return (False, "verify stock_at_least needs kind in "
                    "drink/food/wood/stone", None)
        if not isinstance(units, int) or isinstance(units, bool):
            return (False, "verify stock_at_least needs an integer "
                    "'units'", None)
        have = (state.get("stocks") or {}).get(f"{kind}_units")
        if not isinstance(have, int):
            return (False, f"{kind} stock is unreadable "
                    "(no fresh stocks section)", None)
        if have >= units:
            return (True, f"{kind} stock {have} >= {units}", None)
        return (False, f"{kind} stock {have} < {units} needed",
                f"Fix: get {units - have} more {kind} first.")
    return (False, f"unknown verify predicate {name!r}", None)


def task_plan(name: str) -> dict[str, Any] | None:
    """The dry-run plan for a task (GET /v1/tasks/{name}/plan):
    real steps + preconditions. None when unknown. Steps-form
    tasks render their real steps; legacy single-action tasks
    render the same four lines the route used to fabricate, so
    existing readers see no change."""
    spec = TASK_DEFS.get(name)
    if spec is None:
        return None
    steps = spec.get("steps")
    if isinstance(steps, list) and steps:
        return {"task": name,
                "steps": [_step_plan_line(s) for s in steps],
                "preconditions": list(
                    spec.get("preconditions") or [])}
    if name == "farm":
        return {
            "task": name,
            "steps": [
                "find a built farm plot",
                "pick a crop for the plot's light, biome and "
                "season (dark: plump helmets; light: the "
                "surface crop with the most seeds)",
                "set the crop (verified before writing)",
                "wait (bounded) for PlantSeeds jobs to appear "
                "and finish",
                "report the planted count or a diagnosis",
            ],
            "preconditions": [
                "a built farm plot exists",
                "seeds on hand for a crop that grows there",
            ],
        }
    if name == "drain_flood":
        # R2-14: the plan is the runner's own steps (see
        # _run_drain_flood_task) — the task is stateful, not a
        # static recipe, so its steps cannot live in TASK_DEFS.
        return {
            "task": name,
            "steps": [
                "take the daemon's current detected flood and "
                "its planned drain channel (refuses when there "
                "is no flood, or no executable drain step)",
                "check the channel with drain_check (away from "
                "the fort, toward a safe outlet — never "
                "check_dig_box)",
                "dig a stair for dry access, at the dry path "
                "tile nearest the outlet whose tile above is "
                "FLOOR — a DownStair when the space below is "
                "already open, an UpDownStair when it is solid "
                "rock (the tunnel mouth's only dry neighbour is "
                "a flooded room floor, which the reachability "
                "check's column model does not count)",
                "dig a drainage tunnel through the dry tiles of "
                "the path (wet tiles are skipped — already open "
                "water; a Default dig cannot dig a FLOOR tile), "
                "nearest the stair first so the flood-adjacent "
                "box is dug last and the water enters only at the "
                "end (the stair sits at the outlet end, so "
                "stair-distance order is outlet-first in effect — "
                "but pure outlet-first fails: the outlet boxes "
                "have no open neighbour until the stair-adjacent "
                "box is dug)",
                "dig each tunnel box to completion "
                "(dig_to_completion, mode dig)",
                "re-scan the fort bbox and verify fewer water "
                "tiles in the flooded area",
            ],
            "preconditions": [
                "a flood the daemon has detected on the "
                "slow-cadence water scan",
                "an executable drain step in the flood response "
                "plan (a safe outlet and a drain_check-passing "
                "path)",
            ],
        }
    return {
        "task": name,
        "steps": [
            f"find the {spec['need']} workshop" if spec["need"]
            else "find shrubs to gather",
            f"queue {spec['job']}",
            "wait (bounded) for the job to leave the job list",
            "report completion or cancellation",
        ],
        "preconditions": [
            f"a {spec['need']} workshop exists" if spec["need"]
            else "shrubs exist on the surface",
        ],
    }


def _find_workshop(state: dict[str, Any],
                   subtype: str) -> Optional[dict[str, Any]]:
    # R2-20: furnaces read back as type "Furnace" (buildings.lua),
    # so the Workshop-only match never finds a WoodFurnace or a
    # Smelter. Subtypes are unique across Workshop and Furnace in
    # the catalog, so matching on subtype alone is safe.
    for b in (state.get("buildings") or {}).get("list") or []:
        if b.get("type") in ("Workshop", "Furnace") \
                and b.get("subtype") == subtype:
            return b
    return None


def _food_stacks(state: dict[str, Any]) -> Optional[int]:
    """Prepared-meal (FOOD) stacks in a collected state, or None
    when the items section is missing. The cook task's counter:
    a manager-order meal replaces one raw stack with one FOOD
    stack, so this is the number that moves when cooking works
    (live 2026-12-04)."""
    section = state.get("items") if isinstance(state, dict) else None
    if not isinstance(section, dict):
        return None
    entries = section.get("by_type")
    if not isinstance(entries, list):
        return None
    for entry in entries:
        if (isinstance(entry, dict)
                and str(entry.get("type") or "").upper() == "FOOD"):
            stacks = entry.get("stacks")
            if isinstance(stacks, int) and not isinstance(stacks, bool):
                return stacks
    return 0


def _pending_prepare_meal_orders(state: dict[str, Any]) -> int:
    """amount_left on pending PrepareMeal manager orders (0 when
    the jobs section is missing — the caller treats a missing
    section as no hold, never as a shortage)."""
    jobs = state.get("jobs") if isinstance(state, dict) else None
    if not isinstance(jobs, dict):
        return 0
    total = 0
    for order in jobs.get("manager_orders") or []:
        if not isinstance(order, dict):
            continue
        name = order.get("job_type_name")
        if not isinstance(name, str) or name.lower() != "preparemeal":
            continue
        left = order.get("amount_left")
        if isinstance(left, int) and not isinstance(left, bool):
            total += left
    return total


def _bar_units(state: dict[str, Any], product: str) -> Optional[int]:
    """Units of BAR|INORGANIC:<product> in a collected state, or
    None when the stocks section is missing. The smelt task's
    counter: one ore boulder smelts to four bars (live
    2026-12-04: 1 native-gold boulder + 1 charcoal -> 4 gold
    bars), so this is the number that moves when smelting works.
    by_material rows are {type, material, units}; a missing row
    reads 0 (no bars of that metal on hand), a missing section
    reads None (unknown, not zero)."""
    section = state.get("stocks") if isinstance(state, dict) else None
    if not isinstance(section, dict):
        return None
    entries = section.get("by_material")
    if not isinstance(entries, list):
        return None
    want = "INORGANIC:" + str(product or "").upper()
    for entry in entries:
        if (isinstance(entry, dict) and entry.get("type") == "BAR"
                and entry.get("material") == want):
            units = entry.get("units")
            if isinstance(units, int) and not isinstance(units, bool):
                return units
    return 0


def _weapon_units(state: dict[str, Any], product: str) -> Optional[int]:
    """Units of WEAPON|INORGANIC:<product> in a collected state, or
    None when the stocks section is missing. The make_weapon
    task's counter: one forged weapon lands as one WEAPON unit of
    its metal (live 2026-12-04: a gold short sword forged at the
    forge reads WEAPON|INORGANIC:GOLD). The stocks.lua
    by_material gate carries WEAPON rows for this read; a missing
    row reads 0 (no weapon of that metal on hand), a missing
    section reads None (unknown, not zero)."""
    section = state.get("stocks") if isinstance(state, dict) else None
    if not isinstance(section, dict):
        return None
    entries = section.get("by_material")
    if not isinstance(entries, list):
        return None
    want = "INORGANIC:" + str(product or "").upper()
    for entry in entries:
        if (isinstance(entry, dict) and entry.get("type") == "WEAPON"
                and entry.get("material") == want):
            units = entry.get("units")
            if isinstance(units, int) and not isinstance(units, bool):
                return units
    return 0


def _pending_weapon_orders(state: dict[str, Any]) -> int:
    """amount_left on pending MakeWeapon manager orders (0 when
    the jobs section is missing — the caller treats a missing
    section as no hold, never as a shortage)."""
    jobs = state.get("jobs") if isinstance(state, dict) else None
    if not isinstance(jobs, dict):
        return 0
    total = 0
    for order in jobs.get("manager_orders") or []:
        if not isinstance(order, dict):
            continue
        name = order.get("job_type_name")
        if not isinstance(name, str) or name.lower() != "makeweapon":
            continue
        left = order.get("amount_left")
        if isinstance(left, int) and not isinstance(left, bool):
            total += left
    return total


def _pending_smelt_orders(state: dict[str, Any]) -> int:
    """amount_left on pending SmeltOre manager orders (0 when
    the jobs section is missing — the caller treats a missing
    section as no hold, never as a shortage)."""
    jobs = state.get("jobs") if isinstance(state, dict) else None
    if not isinstance(jobs, dict):
        return 0
    total = 0
    for order in jobs.get("manager_orders") or []:
        if not isinstance(order, dict):
            continue
        name = order.get("job_type_name")
        if not isinstance(name, str) or name.lower() != "smeltore":
            continue
        left = order.get("amount_left")
        if isinstance(left, int) and not isinstance(left, bool):
            total += left
    return total


def _task_cancel_names(spec: dict[str, Any]) -> set[str]:
    """The display names a task's own job can cancel under.

    Derived from the spec alone — the fallback when the live jobs
    list carries no name (see _task_job_names). A reaction job is
    named by its reaction code (JOB_SPECS, keyed by the task's
    "job"); a plain job by its wait_job type name. "CustomReaction"
    itself is never a name: it is generic (a brew and a bed are
    both CustomReaction) and no announcement prints it. The job
    key itself ("make_bed") is never a name either: the game
    prints "Make wooden bed", never "make_bed".
    """
    names: set[str] = set()
    from .actions import JOB_SPECS
    job_key = spec.get("job")
    reaction = None
    if isinstance(job_key, str):
        reaction = (JOB_SPECS.get(job_key) or {}).get("reaction_name")
    if isinstance(reaction, str) and reaction:
        names.add(_display_name_from_code(reaction))
    else:
        wait_job = spec.get("wait_job")
        if isinstance(wait_job, str) and wait_job:
            names.add(_display_name_from_code(wait_job))
    return names


def _task_job_names(client: Any, spec: dict[str, Any],
                    job_ids: set[int]) -> set[str]:
    """Lowercased display names for the task's queued jobs.

    First: the jobs list's "name" field (jobs.lua — a name
    derived from the job's reaction / type / job_items, equal to
    the name the game prints in a cancellation announcement for
    the verified cases; dfhack.job.getName is never called — it
    segfaults nondeterministically, see
    proof/live-df-crash-cluster/PROOF.md). The derived names (see
    _task_cancel_names) are always included, so a missing field or
    a failed read can never leave the task with no name to match
    on — it only ever loses the confirmation.
    """
    names = _task_cancel_names(spec)
    try:
        cur = observe.collect(client, sections=("jobs",))
        for job in (cur.get("jobs") or {}).get("list") or []:
            if isinstance(job, dict) and job.get("id") in job_ids:
                nm = job.get("name")
                if isinstance(nm, str) and nm.strip():
                    names.add(nm.strip().lower())
    except Exception:  # noqa: BLE001 - the derived names stand
        pass
    return names


def _report_after_start(rep: dict[str, Any], start_year: Any,
                        start_tick: Any) -> bool:
    """True when this report postdates the task's start state.

    Reports order by (year, time): ``time`` is the tick within the
    year, so it wraps at the year boundary and a time-only test
    lets a previous year's cancel pass after a wrap (live
    2026-12-05: a brew task started in year 244 failed on a
    year-243 Drink cancel, time 378129 > start_tick ~5000). When
    either year is missing (an old collect), fall back to the
    time-only test. The boundary is <= in both: a report AT the
    start state predates the task, which read its start state
    before queueing the job.
    """
    rep_time = rep.get("time")
    if start_tick is None or rep_time is None:
        return True
    rep_year = rep.get("year")
    if isinstance(rep_year, int) and isinstance(start_year, int):
        return (rep_year, rep_time) > (start_year, start_tick)
    return rep_time > start_tick


def _task_fail(name: str, started: float, msg: str,
               fix: Optional[str] = None,
               evidence: Optional[dict[str, Any]] = None,
               took_ms: Optional[int] = None) -> dict[str, Any]:
    """The standard single-task failure dict (``task:<name>``,
    ok False, reason == detail == msg, optional fix and
    evidence). The manager-order task paths (cook, smelt) share
    it instead of rebuilding the dict at every fail-fast."""
    out: dict[str, Any] = {
        "ok": False, "action": f"task:{name}",
        "reason": msg, "detail": msg, "evidence": evidence,
        "took_ms": took_ms if took_ms is not None else round(
            (time.monotonic() - started) * 1000)}
    if fix:
        out["fix"] = fix
    return out


def _fort_centre(areas: dict[str, Any]) -> Optional[tuple[int, int]]:
    """The fort centre: the Surface area's bbox centre (the embark
    centre, where the wagon lands). NOT the median citizen position
    — the citizens scatter and the median drifts to the map edge
    (verified live: median (53, 9) while the fort is at (97, 97)).
    The area is spatial.surface_area: when no area is labelled
    surface (a fort whose embark surface and dug fort are one
    connected region, labelled by its contents since the
    area-label-lottery fix), the fort's main region stands in —
    its bbox centre is the same ground the old surface warm read
    (S2: (95, 95)), so the dig site survives the label fix.
    Without that fallback the dig site would die with the label
    on S2 (area_0001 labelled stockpile, no surface area)."""
    from .spatial import surface_area
    surface = surface_area(areas)
    if surface is None:
        return None
    b = surface.get("bbox") or {}
    if "x0" in b and "x1" in b and "y0" in b and "y1" in b:
        return ((b["x0"] + b["x1"]) // 2,
                (b["y0"] + b["y1"]) // 2)
    return None


# ----------------------------------------------------------------------
# Flood wiring (R2-14): pure helpers for the daemon's water scan,
# detection, and drain composition. No I/O here — the daemon owns
# the client calls; these are unit-testable on synthetic states.
# ----------------------------------------------------------------------

def _flood_int(value: Any) -> Optional[int]:
    """A JSON int that is not a bool, or None when it is not one."""
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return None


def _building_rects(state: dict[str, Any]) -> list[dict[str, int]]:
    """Precise lived rects: one ``{x1, y1, x2, y2, z}`` per building
    in the buildings section (workshops, stockpiles, zones,
    furniture). These are the rects the flood drain is measured
    from (``drain_check`` clearance + the path-through rule) and
    the rects the lived-room test touches — a building rect is a
    real room, unlike a spatial area bbox, which spans the whole
    map (S2 2026-12-04: area_0001 x0..x191, y0..y191 made the
    drain clearance unpassable and every pocket a flood). A
    malformed rect is skipped, never guessed."""
    rects: list[dict[str, int]] = []
    seen: set[tuple[int, int, int, int, int]] = set()
    for b in (state.get("buildings") or {}).get("list") or []:
        if not isinstance(b, dict):
            continue
        coords = [_flood_int(b.get(k))
                  for k in ("x1", "y1", "x2", "y2", "z")]
        if any(v is None for v in coords):
            continue
        x1, y1, x2, y2, z = coords  # type: ignore[misc]
        if x1 > x2 or y1 > y2:
            continue
        key = (x1, y1, x2, y2, z)
        if key in seen:
            continue
        seen.add(key)
        rects.append({"x1": x1, "y1": y1, "x2": x2, "y2": y2,
                      "z": z})
    return rects


def _fort_area_rects(state: dict[str, Any],
                     areas: Optional[list[dict[str, Any]]] = None
                     ) -> list[dict[str, int]]:
    """Fort-area rects for flood detection: the lived and worked
    rects ``{x1, y1, x2, y2, z}``, one per z level.

    Two sources, unioned: (a) every building's rect from the
    buildings section (workshops, stockpiles, zones — the module's
    own "buildings list + zones"); (b) the spatial cache's
    non-surface areas that hold buildings or citizens — the dug-out
    rooms and corridors themselves, one rect per lived z level in
    the area bbox. Surface areas are excluded: the embark surface
    holds the brook and ponds, and water there is normal water,
    not a flood (a flood at the surface entrance is the known gap
    — a surface room's water would need a named normal-water rect
    to tell it from the brook). Rects are only emitted at z levels
    that hold a building (lived levels): an area bbox spanning the
    whole fort height would otherwise drag the scan bbox across
    levels nobody lives on. A malformed rect is skipped, never
    guessed. These rects are COARSE — an area bbox spans the
    whole map — so they feed the scan bbox only: the scan is
    bounded to the bbox they union to, and the detector
    classifies every scanned cluster by the lived-room test
    (which clusters are real floods) instead of by rect. The
    drain clearance (how far the outlet stands from the fort)
    uses the precise ``_building_rects`` instead; measuring it
    from these bboxes re-creates the S2 false positive
    (2026-12-04).
    """
    rects = _building_rects(state)
    lived_z = {r["z"] for r in rects}
    seen: set[tuple[int, int, int, int, int]] = {
        (r["x1"], r["y1"], r["x2"], r["y2"], r["z"]) for r in rects}

    def _add(x1: int, y1: int, x2: int, y2: int, z: int) -> None:
        if x1 > x2 or y1 > y2:
            return
        key = (x1, y1, x2, y2, z)
        if key in seen:
            return
        seen.add(key)
        rects.append({"x1": x1, "y1": y1, "x2": x2, "y2": y2,
                      "z": z})

    for a in areas or []:
        if not isinstance(a, dict) or a.get("kind") == "surface":
            continue
        contents = a.get("contents") or {}
        if not isinstance(contents, dict):
            continue
        if not (contents.get("buildings")
                or contents.get("units_present")):
            continue
        bbox = a.get("bbox") or {}
        if not isinstance(bbox, dict):
            continue
        bb = [_flood_int(bbox.get(k))
              for k in ("x0", "y0", "x1", "y1", "z0", "z1")]
        if any(v is None for v in bb):
            continue
        x0, y0, x1, y1, z0, z1 = bb  # type: ignore[misc]
        for z in range(z0, z1 + 1):
            if z in lived_z:
                _add(x0, y0, x1, y1, z)
    return rects


def _normal_water_rects(state: dict[str, Any]
                        ) -> list[dict[str, Any]]:
    """Legitimate-water rects (well / brook / reservoir / cistern)
    for the detector's normal-water exclusion: Civzone
    water_source + pit_pond zones, and Well buildings. Each rect
    carries its ``kind`` (the module strips it — the kind is for
    the reader). A malformed rect is skipped, never guessed."""
    rects: list[dict[str, Any]] = []
    for b in (state.get("buildings") or {}).get("list") or []:
        if not isinstance(b, dict):
            continue
        kind = None
        if b.get("type") == "Civzone" \
                and b.get("zone_kind") in ("water_source", "pit_pond"):
            kind = b.get("zone_kind")
        elif b.get("type") == "Well":
            kind = "well"
        if kind is None:
            continue
        coords = [_flood_int(b.get(k))
                  for k in ("x1", "y1", "x2", "y2", "z")]
        if any(v is None for v in coords):
            continue
        x1, y1, x2, y2, z = coords  # type: ignore[misc]
        if x1 > x2 or y1 > y2:
            continue
        rects.append({"x1": x1, "y1": y1, "x2": x2, "y2": y2,
                      "z": z, "kind": kind})
    return rects


def _fort_water_bbox(rects: list[dict[str, int]]
                     ) -> Optional[tuple[int, int, int, int, int, int]]:
    """The bounding box (x1, y1, z1, x2, y2, z2) over fort-area
    rects — the water scan's bbox. None when there are no rects
    (no scan: without a bbox the scan would be full-map)."""
    if not rects:
        return None
    return (min(r["x1"] for r in rects),
            min(r["y1"] for r in rects),
            min(r["z"] for r in rects),
            max(r["x2"] for r in rects),
            max(r["y2"] for r in rects),
            max(r["z"] for r in rects))


def _flood_cluster_signature(cluster: dict[str, Any]
                             ) -> Optional[tuple[Any, ...]]:
    """Stable identity for a flood cluster across ticks: the
    liquid + the cluster's lowest tile (min by (z, y, x)).
    Growth adds tiles around it; the lowest tile stays until the
    flood drains from the bottom, which is a new flood episode
    anyway. None when the cluster has no tiles."""
    tiles = cluster.get("tiles") or []
    if not isinstance(tiles, list) or not tiles:
        return None
    lowest = None
    for t in tiles:
        if not isinstance(t, dict):
            continue
        x = _flood_int(t.get("x"))
        y = _flood_int(t.get("y"))
        z = _flood_int(t.get("z"))
        if x is None or y is None or z is None:
            continue
        key = (z, y, x)
        if lowest is None or key < lowest[0]:
            lowest = (key, (x, y, z))
    if lowest is None:
        return None
    return (cluster.get("liquid"),) + lowest[1]


def _flood_map_size(state: dict[str, Any]
                    ) -> Optional[tuple[int, int, int]]:
    """(max_x, max_y, z_levels) from the observe state, or None
    when the map size is unreadable — the flood plan then owes
    the drain decision with "no safe outlet supplied"."""
    map_s = state.get("map") or {}
    if not isinstance(map_s, dict):
        return None
    size = map_s.get("size_tiles")
    z_levels = _flood_int(map_s.get("z_levels"))
    if not isinstance(size, (list, tuple)) or len(size) != 2 \
            or z_levels is None:
        return None
    mx = _flood_int(size[0])
    my = _flood_int(size[1])
    if mx is None or my is None:
        return None
    return (mx, my, z_levels)


def _flood_outlets(state: dict[str, Any],
                   detection: dict[str, Any]
                   ) -> list[list[int]]:
    """Safe-outlet candidates for the drain: the map-edge midpoints
    at each cluster's z. They are INTENDED outlets, not diggable
    ones: map-edge tiles are undiggable by game rule (proven live
    2026-12-04 on all four edges at reachable fort-level sites,
    Dig and stair — no Dig job is ever created at x=0, and at
    y=0, y=max-1 and x=max-1 the job is claimed then cancelled
    as "Inappropriate dig square"), so ``plan_drain_channel``
    truncates the path to a sump one tile inside the edge and
    says so (``"sump": True``).
    ``drain_check`` enforces the clearance from the fort. []
    when the map size is unreadable — the plan then owes the
    drain decision with "no safe outlet supplied"."""
    map_s = state.get("map") or {}
    if not isinstance(map_s, dict):
        return []
    size = map_s.get("size_tiles")
    if not isinstance(size, (list, tuple)) or len(size) != 2:
        return []
    max_x = _flood_int(size[0])
    max_y = _flood_int(size[1])
    if max_x is None or max_y is None or max_x < 2 or max_y < 2:
        return []
    outlets: list[list[int]] = []
    seen: set[tuple[int, int, int]] = set()
    for c in detection.get("clusters") or []:
        if not isinstance(c, dict):
            continue
        centroid = c.get("centroid")
        if not isinstance(centroid, (list, tuple)) \
                or len(centroid) != 3:
            continue
        cx = _flood_int(centroid[0])
        cy = _flood_int(centroid[1])
        z = _flood_int(centroid[2])
        if cx is None or cy is None or z is None:
            continue
        for o in ((0, cy, z), (max_x - 1, cy, z),
                  (cx, 0, z), (cx, max_y - 1, z)):
            if o not in seen:
                seen.add(o)
                outlets.append([o[0], o[1], o[2]])
    return outlets


def _drain_boxes(path: list[Any],
                 wet: set[tuple[int, int, int]]
                 ) -> list[tuple[int, int, int, int, int, int]]:
    """Group a drain path's dry tiles into 1-layer dig boxes.

    The module track's seam: a drain path starts on a wet tile
    but check_dig_box refuses water — so the path executes minus
    its wet tiles. The dry tiles are grouped in path order into
    maximal straight same-z runs (a run is one 1-wide rect; a
    turn, a z change, or a wet tile closes the run). A run of one
    tile is a 1x1x1 box. Malformed path entries are skipped, never
    guessed — a path that yields no dry box digs nothing.
    """
    dry: list[tuple[int, int, int]] = []
    for p in path or []:
        if not isinstance(p, (list, tuple)) or len(p) != 3:
            continue
        x = _flood_int(p[0])
        y = _flood_int(p[1])
        z = _flood_int(p[2])
        if x is None or y is None or z is None:
            continue
        if (x, y, z) not in wet:
            dry.append((x, y, z))

    def _box_of(run: list[tuple[int, int, int]]
                ) -> tuple[int, int, int, int, int, int]:
        xs = [t[0] for t in run]
        ys = [t[1] for t in run]
        zs = [t[2] for t in run]
        return (min(xs), min(ys), min(zs),
                max(xs), max(ys), max(zs))

    boxes: list[tuple[int, int, int, int, int, int]] = []
    run: list[tuple[int, int, int]] = []
    for tile in dry:
        if not run:
            run = [tile]
            continue
        prev = run[-1]
        step = (tile[0] - prev[0], tile[1] - prev[1],
                tile[2] - prev[2])
        ok = (step[2] == 0
              and abs(step[0]) + abs(step[1]) == 1)
        if ok and len(run) >= 2:
            # The run's established direction: a turn closes it.
            first = (run[1][0] - run[0][0],
                     run[1][1] - run[0][1])
            ok = (step[0], step[1]) == first
        if ok:
            run.append(tile)
        else:
            boxes.append(_box_of(run))
            run = [tile]
    if run:
        boxes.append(_box_of(run))
    return boxes


def _resolve_hospital_step(step: dict[str, Any],
                           summary: dict[str, Any],
                           state: dict[str, Any]
                           ) -> dict[str, Any]:
    """Fill in the executable kwargs of a hospital_next_step dict.

    Returns a new dict (the input is never mutated). A labor step
    gets the recommended dwarf resolved to a unit id: the summary's
    staffing roles name the best candidate by name, and the citizen
    list maps that name to a unit id (the action takes a unit id or
    a name — the id is exact, a name can collide). ``on`` is set
    True: the step exists because the role is uncovered. When no
    candidate can be resolved the kwargs are left as the step gave
    them and the planner rule degrades the step to a held log
    instead of toggling a labor on nobody. A zone step and a log
    step pass through unchanged (the zone site rides separately
    as hospital_zone_site; the site is a placement-cache lookup,
    not a summary lookup).
    """
    out = dict(step)
    kwargs = step.get("kwargs")
    if not isinstance(kwargs, dict):
        return out
    if step.get("action") == "build_furniture":
        # Resolve a free tile inside the hospital zone rect:
        # a rect tile no building centre occupies. The site
        # probe re-verifies (Civzone overlap is exempt since
        # 2026-12-14); a tile the probe refuses backs off
        # like any failed build. No rect / no free tile
        # leaves kwargs bare and the planner holds.
        if not isinstance(summary, dict) \
                or not isinstance(state, dict):
            return out
        hosp = summary.get("hospital")
        zones = (hosp.get("hospital_zones")
                 if isinstance(hosp, dict) else None)
        if not isinstance(zones, list) or not zones:
            return out
        zone = zones[0] if isinstance(zones[0], dict) else {}
        try:
            x1, y1 = int(zone["x1"]), int(zone["y1"])
            x2, y2 = int(zone["x2"]), int(zone["y2"])
            z = int(zone["z"])
        except (KeyError, TypeError, ValueError):
            return out
        buildings = state.get("buildings")
        entries = (buildings.get("list")
                   if isinstance(buildings, dict) else None)
        occupied = set()
        for e in entries or []:
            if not isinstance(e, dict) \
                    or e.get("type") == "Civzone":
                continue
            centre = e.get("center")
            if isinstance(centre, (list, tuple)) \
                    and len(centre) == 3:
                occupied.add(tuple(centre))
            elif all(type(e.get(k)) is int
                     for k in ("x1", "y1", "x2", "y2", "z")):
                for bx in range(e["x1"], e["x2"] + 1):
                    for by in range(e["y1"], e["y2"] + 1):
                        occupied.add((bx, by, e["z"]))
        for ty in range(y1, y2 + 1):
            for tx in range(x1, x2 + 1):
                if (tx, ty, z) not in occupied:
                    out_kwargs = dict(kwargs)
                    out_kwargs["pos"] = [tx, ty, z]
                    out["kwargs"] = out_kwargs
                    return out
        return out
    if step.get("action") != "labor_toggle":
        return out
    if not isinstance(summary, dict) or not isinstance(state, dict):
        return out
    out_kwargs = dict(kwargs)
    staffing = summary.get("staffing")
    roles = (staffing.get("roles") if isinstance(staffing, dict)
             else None)
    if not isinstance(roles, dict):
        roles = {}
    name = None
    # The step names the labor, not the role: match the role by
    # its labor token (hospital_next_step picks gaps[0], but the
    # labor is the contract, the gap order is not).
    labor = kwargs.get("labor")
    if isinstance(roles, dict) and isinstance(labor, str):
        for role in roles.values():
            if (isinstance(role, dict)
                    and role.get("labor") == labor):
                best = role.get("best")
                if isinstance(best, dict):
                    candidate = best.get("name")
                    if isinstance(candidate, str) and candidate:
                        name = candidate
                break
    units = state.get("units")
    citizens = (units.get("citizens")
                if isinstance(units, dict) else None)
    if not isinstance(citizens, list):
        citizens = []
    if name is not None:
        for c in citizens:
            if (isinstance(c, dict) and c.get("name") == name
                    and isinstance(c.get("id"), int)
                    and not isinstance(c.get("id"), bool)):
                out_kwargs["unit"] = c["id"]
                out_kwargs["on"] = True
                break
    if "unit" not in out_kwargs:
        # No skilled candidate (live 2026-12-14 r2212-zok:
        # no DIAGNOSE/SUTURE skill in the fort, so the
        # staffing step held forever and no patient could
        # ever be diagnosed). An unskilled diagnostician
        # still diagnoses — skill affects quality/speed, not
        # whether the job generates. Fall back to a sane,
        # unwounded citizen who does not already hold the
        # labor; the patient themself is never their own
        # doctor here.
        for c in citizens:
            if not isinstance(c, dict):
                continue
            cid = c.get("id")
            if type(cid) is not int:
                continue
            if c.get("mood_name") not in (None, "none"):
                continue
            if type(c.get("wound_count")) is int \
                    and c["wound_count"] > 0:
                continue
            labors = c.get("labors")
            if isinstance(labors, list) and labor in labors:
                continue
            out_kwargs["unit"] = cid
            out_kwargs["on"] = True
            break
    out["kwargs"] = out_kwargs
    return out


class _StartupAborted(Exception):
    """Stop requested during daemon startup; init aborted at a
    checkpoint before poller/planner started (VG-1)."""


class Daemon:
    """Owns the RPC connection, the poller, the planner, the journal
    and the HTTP server. One instance per process."""

    def __init__(self, config: Optional[DaemonConfig] = None,
                 state_dir: Optional[Path] = None,
                 repo_dir: Optional[Path] = None) -> None:
        self.config = config or DaemonConfig()
        self.state_dir = Path(state_dir) if state_dir else default_state_dir()
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.repo_dir = (Path(repo_dir) if repo_dir else
                         Path(__file__).resolve().parent.parent.parent)
        df_dir = (Path(self.config.df_dir) if self.config.df_dir else
                  self.repo_dir / "third_party" / "df_47_05")
        self.df_dir = df_dir
        self.watch_log = df_dir / "dfh-events.jsonl"
        self.token = load_or_create_token(self.state_dir,
                                          self.config.no_auth)
        self.lock = threading.RLock()
        self.client: Optional[DFHackClient] = None
        self.bus: Optional[EventBus] = None
        self.poller: Optional[EventPoller] = None
        self.planner: Optional[Planner] = None
        self.journal = Journal(self.state_dir / "journal.db")
        # Decision-log step 3: the highest decision id the
        # decisions.html refresh has rendered. None until the first
        # refresh — a tick that journalled nothing skips the render
        # (see _refresh_decisions_html).
        self._decisions_html_max_id: Optional[int] = None
        # Spectator GUI phase 1: the (decision id, newest bus
        # event seq) the spectator.html refresh last rendered.
        # None until the first refresh — a tick with no new
        # decision and no new event skips the render (see
        # _refresh_spectator_html).
        self._spectator_html_change_key: Optional[tuple] = None
        # Milestone 5: the State Store (world.db) — the world
        # model's system of record, alongside journal.db. One
        # Store per daemon; the HTTP server reuses it (daemon.store).
        self.store = Store(self.state_dir / "world.db")
        self._deaths_recorded: set[int] = set()
        # Corroboration gate (diary GAP fix, 2026-11-30): false
        # deaths already refused once this run, keyed by the
        # (unit_id, death_tick) pair — so a refuted event still
        # sitting in the 200-event window is journaled once, not
        # once per snapshot, while a LATER genuine death for the
        # same unit (a different tick) is still recordable. Never
        # keyed by unit alone: that would hide a real death.
        self._deaths_refuted: set[tuple[int, int]] = set()
        # LP-13: ghost names seeded from the bus journal at start
        # (report events naming a risen ghost); the live observe
        # state refreshes them each tick. Empty until start().
        self._ghost_names: set[str] = set()
        self._ghosts_cache: list[dict[str, Any]] = []
        self.server = None
        # VG-1 early HTTP bind: startup phase for /v1/health.
        # "not_started" until start() runs; then binding_http ->
        # connecting -> seeding -> starting_planner -> ready (or
        # failed / stopping). Health answers from the bind, long
        # before the startup collect/backfill finishes, and says
        # starting honestly; non-health routes 503 until ready so
        # nothing stale serves as fresh. _startup_done lets a
        # stop() from another thread wait for init to abort at a
        # checkpoint instead of tearing down under it.
        self._startup_phase = "not_started"
        self._startup_error: Optional[str] = None
        self._startup_started_at: Optional[float] = None
        self._startup_done = threading.Event()
        self._startup_done.set()
        self._startup_thread_id: Optional[int] = None
        self._server_thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        # Task-active depth (R2-14): how many run_task calls are
        # currently executing on this daemon (recipes nest, so a
        # counter, not a flag). While > 0 the pause guard stands
        # down — a running task IS the driver, and its dig bursts
        # unpause the game by design; the guard racing a burst
        # unpause kills the dig (proven live 2026-12-04: the
        # drain's tunnel dig died on "pause flag did not stick"
        # in the same second the guard re-paused). Guarded by
        # self.lock on write; the guard reads it unlocked (a
        # stale read only delays the guard one cycle).
        self._task_depth = 0
        # stop() idempotency, separate from _stop: the SIGTERM
        # handler sets _stop BEFORE stop() runs (dfh.py _handle),
        # so guarding stop() on _stop made every SIGTERM shutdown
        # return early and skip the cleanup (history partial
        # record, shutdown quicksave, daemon_stopped) — observed
        # live 2026-11-29: daemon_stopped count 0 across 162
        # starts, no history dir after a restart. _stopped is set
        # only by stop() itself.
        self._stopped = False
        self._planner_thread: Optional[threading.Thread] = None
        # The loop state persists across restarts (DaemonConfig.
        # loop_paused): a restart must not silently reset the loop
        # to running and fire an immediate planner tick that
        # unpauses the game. See the DaemonConfig.loop_paused note.
        self._loop_paused = self.config.loop_paused
        # Itemdef-job repair (2026-12-08 garment crash): pending
        # until a scan of the loaded fort proves no job/order
        # carries the item_subtype -1 shape that aborts DF on
        # unpause. start() pends it and runs the scan before the
        # poller/planner threads exist; a fort change re-pends
        # it. While pending and unproven, _unpause_at_tick_end
        # refuses to unpause. False here: a Daemon that never
        # start()ed has no fort to protect.
        self._itemdef_repair_pending = False
        # Workshop-poison repair (VG-21): pending until a scan of
        # the loaded fort proves no building queue is headed by
        # an unclaimable siege-engine/zombie job. Same lifecycle
        # as the itemdef repair, but never blocks unpause or
        # pauses the loop: poison stalls a workshop, it does not
        # crash the game.
        self._workshop_repair_pending = False
        self.started_at = time.time()
        self._last_quicksave = time.time()
        self._last_live_checkpoint_check = 0.0
        self._live_checkpoint_lock = threading.Lock()
        self._live_checkpoint_thread: Optional[threading.Thread] \
            = None
        # Async quicksave (2026-12-05): the HTTP route used to call
        # _quicksave_if_due under rpc_lock in the request thread, so
        # a save (30-200 s) made every sane client time out with no
        # answer. request_quicksave starts this worker and returns;
        # the worker takes the SAME lock the old route held, so the
        # save still blocks every concurrent RPC reader. The gate is
        # a separate lock (never self.lock): the request must be able
        # to check/dedupe while the worker holds self.lock for the
        # whole save.
        self._quicksave_gate = threading.Lock()
        self._quicksave_worker: Optional[threading.Thread] = None
        self._quicksave_state = "idle"
        self._quicksave_started_at: Optional[float] = None
        self._quicksave_finished_at: Optional[float] = None
        self._quicksave_error: Optional[str] = None
        # LP-18 diary fully async: the planner tick only ENQUEUES
        # a built feed; one FIFO worker thread owns every diary
        # model call, so a slow/streaming writer can never block
        # a tick or daemon stop. Each dated job is persisted to
        # diary-pending/<date>.json BEFORE it queues and deleted
        # only after its entry (or failure marker) lands, so a
        # stop/crash mid-write loses nothing: start() recovers
        # the pending files in date order. _diary_pending_keys
        # dedupes queued + in-flight dates (the store also
        # replaces by date, so an entry can never duplicate).
        self._diary_cond = threading.Condition()
        self._diary_queue: collections.deque = collections.deque()
        self._diary_pending_keys: set[str] = set()
        self._diary_current_key: Optional[str] = None
        self._diary_worker: Optional[threading.Thread] = None
        self._diary_stopping = False
        self._diary_seq = 0
        # LP-24: latest fort date the rewind check proved; a
        # queued/in-flight diary job dated after it is void
        # (the fort was rewound past it) and must not land.
        self._diary_void_after: Optional[str] = None
        # Set when start() could not read the fort clock (rewind
        # check deferred): pending diary recovery then waits
        # for the first tick's rewind check, so a void future
        # day is never written before the bound is known.
        self._diary_recovery_deferred = False
        # NB: initialised to "now", not 0.0 — with 0.0 the first
        # planner tick thinks a quicksave is ~1.7e9 s overdue and
        # fires one immediately (observed live 2026-11-26: a save
        # landed ~30 s after daemon start, and the game died right
        # after it).
        self._recent_events: list[dict[str, Any]] = []
        self._goal_check_at = 0.0
        # Placement cache (kind -> [verified site, ...]): populated
        # by _derive_sites on each planner tick. A site is verified
        # free + reachable (canWalkBetween from the fort centre).
        # None until the first derivation; the snapshot and the
        # /v1/sites route derive on demand when it is missing.
        self._placement_cache: Optional[dict[str, Any]] = None
        self._placement_cache_at = 0.0
        # Harness-side memory of failed placement sites and
        # picked-out gather areas (verified-sites-and-gather):
        # one instance per daemon run, fed through act() on
        # every action the daemon executes (planner tick,
        # run_task steps, the gather task) and read by the
        # snapshot, so a blocked site is substituted and a
        # picked-out area is never re-designated. Per-run, like
        # the diagnoser below: a daemon restart drops it, and a
        # site that is still blocked re-fails once and is
        # recorded again.
        self._blocked_sites = BlockedSites()
        self._picked_out_areas = PickedOutAreas()
        # The derived sites dict (workshop/bed/farm/stockpile
        # sites, from _derive_sites on each planner tick): the
        # snapshot's suggestion reads it for a concrete build
        # coordinate. None until the first derivation; the
        # snapshot renders no site until then, never a guessed
        # one. (Initialized here, not only on first assignment
        # in _planner_tick: _record_snapshot reads it before
        # _derive_sites runs on tick 1.)
        self._sites_cache: Optional[dict[str, Any]] = None
        self._sites_cache_at = 0.0
        # Cross-tick _derive_sites cache entry (ranked plan item
        # 1): {key, planner_tick, at, value, placement,
        # placement_at} from the last full derivation, served
        # while the collect-derived key matches and both TTLs
        # hold (see DERIVE_SITES_CACHE_*). None until the first
        # cacheable derivation; a partial/failed derivation
        # clears it rather than pinning an incomplete answer.
        self._derive_sites_cache_entry: Optional[dict[str, Any]] = None
        # The tick's HTTP snapshot (snapshot-endpoint-intermittent-
        # failure, 2026-12-05): the same tick state assembled a
        # second time in the live=False wording, for GET
        # /v1/snapshot to answer from without a fresh collect —
        # the fresh collect takes 30-40 s on a mature fort, so a
        # 30 s client times out on most attempts while the server
        # is still working. {"snap", "tick", "assembled_at"}
        # (assembled_at is time.monotonic, for the route's age
        # label); None until the first tick records one. One
        # dict assigned whole per tick: the planner thread writes
        # it, HTTP threads read it, and a torn read cannot
        # happen on a single assignment.
        self._last_http_snapshot: Optional[dict[str, Any]] = None
        # The derived dig site (digging.derive_dig_site), cached by
        # _derive_dig_site on each planner tick: the planned
        # entrance, for the §7.2 new-surface gate. The HTTP route
        # injects it into dig actions from here, so the model can
        # never supply (and spoof) its own entrance. None until
        # the first derivation — with no entrance known the gate
        # fails closed. (Initialized here, not only on first
        # assignment in _planner_tick: _record_snapshot reads
        # it before _derive_dig_site runs. Cold-cache warm-up,
        # audit #8 finding 1 dig-site follow-up: on the first
        # tick after a daemon restart _planner_tick derives once
        # before _record_snapshot while the cache is cold, so
        # tick 1 carries the Dig section; later ticks keep the
        # previous-tick convention.)
        self._dig_site: Optional[dict[str, Any]] = None
        # The derived gather box (_derive_gather_box), cached
        # by _planner_tick on each planner tick: the 11x11 rect
        # around the richest cluster of unmarked brewable
        # shrubs. The snapshot is recorded BEFORE planner.tick
        # runs, so it reads the previous tick's box (the same
        # convention as _dig_site) and the LOOP line can name
        # it as the concrete alternative area when the model
        # re-marks one box. None until the first derivation, or
        # when no unmarked brewable shrubs remain — with no box
        # the LOOP line renders without an alternative, never
        # a stale one. (Initialized here, not only on first
        # assignment in _planner_tick: _record_snapshot reads
        # it before _derive_gather_box runs. Cold-cache
        # warm-up, audit #8 finding 1: on the first tick after
        # a daemon restart _planner_tick derives once before
        # _record_snapshot while the cache is cold, so tick 1
        # carries the box; later ticks keep the previous-tick
        # convention.)
        self._gather_box: Optional[tuple[int, ...]] = None
        # The same derivation's field count: total unmarked
        # brewable shrubs across every probed level (see
        # _derive_gather_box). The Stocks head prints it as the
        # ungathered number beside the in-stock stacks, and the
        # brew-failure fix names it. None until the first
        # derivation, or when any level's probe failed (a partial
        # probe would undercount the field — unknown, never a
        # guessed zero).
        self._gather_brewable_unmarked: Optional[int] = None
        # Cross-tick _derive_gather_box FIELD cache entry
        # (gather-box-cost): {key, planner_tick, at, field} from
        # the last probe_shrubs derivation, served while the
        # levels / building-count / season key matches and both
        # TTLs hold (see GATHER_BOX_CACHE_*); the box and count
        # are rescored from the field against the fresh jobbed
        # set and centre on every call, so a cached field whose
        # shrubs are all jobbed correctly derives None.
        self._gather_box_cache_entry: Optional[dict[str, Any]] = None
        # Wood supply (wood-supply): the derived chop box and
        # its tree-field cache entry, the gather pair's shape.
        # Derived only while wood is below WOOD_FLOOR; None
        # otherwise (the planner's wood rule is silent then).
        self._chop_box: Optional[tuple[int, ...]] = None
        self._chop_box_cache_entry: Optional[dict[str, Any]] = None
        # R2-3: one suspended-job diagnoser per daemon run, fed once
        # per planner tick from the full paused collect. Pure state
        # (no I/O), so it lives in __init__ next to the other
        # per-daemon state — not in start(), which the offline tests
        # never call.
        self._suspended_jobs = SuspendedJobDiagnoser()
        # R2-11: last journaled hospital brief (hospital_summary's
        # one-liner). The brief is journaled only when it changes
        # (new patient, new gap, new shortfall, hospital appearing)
        # so the journal carries the change, not a per-tick repeat.
        self._hospital_brief: Optional[str] = None
        # R2-11: cached underground hospital-zone site (see
        # _find_hospital_zone_site). Cleared once a hospital
        # exists; a stale cached site fails the create_zone
        # re-verification and backs off like any other bad site.
        # Shape: (x, y, z, width, height).
        self._hospital_zone_site: Optional[
            tuple[int, int, int, int, int]] = None
        # Part (b) v1 auto-suppress (design §6.5): job id -> the
        # suppression record (job id, type, reaction, cause,
        # workshop, building id, first tick suppressed, pending
        # ticks at suppression). Per-run, like the diagnoser's
        # _first_seen: a daemon restart drops it, and a job still
        # suspended re-ages from the stuck gate; the restart is
        # journaled in start() (job_suppressed_reset) so the gap
        # is visible. Pruned every tick against the live jobs
        # list by _prune_suppressed_jobs.
        self._suppressed_jobs: dict[int, dict[str, Any]] = {}
        # Trap maintenance (R2-13): trap id -> last journaled
        # needs_attention status, so a jammed trap is journaled
        # once per status, not every tick. Dropped when the trap
        # leaves needs_attention, so a recurrence journals again.
        self._last_trap_status: dict[int, str] = {}
        # Flood wiring (R2-14): the last water scan (tiles) + the
        # game tick it was taken at, the previous scan (for
        # diff_scans' rise rate), the latest detection + response
        # plan, and the cluster signatures already fired as
        # events. Per-run: a daemon restart drops them, and the
        # next scan re-fires a flood that is still there (the
        # signature set restarts empty — a still-present flood
        # re-fires once, which is the correct "new to this run"
        # behaviour). _flood_scan_due forces a scan on the next
        # tick (a dig warning named water).
        self._flood_scan: Optional[list[dict[str, Any]]] = None
        self._flood_scan_tick: Optional[int] = None
        self._flood_prev_scan: Optional[list[dict[str, Any]]] = None
        self._flood_prev_scan_tick: Optional[int] = None
        self._flood_scan_bbox: Optional[tuple[int, ...]] = None
        self._flood_detection: Optional[dict[str, Any]] = None
        self._flood_plan: Optional[dict[str, Any]] = None
        self._flood_known_clusters: set[tuple[Any, ...]] = set()
        # Isolated-pocket signatures already journaled as
        # flood_watch (same once-per-signature rule as the flood
        # clusters above — a persisting pocket journals once).
        self._flood_known_isolated: set[tuple[Any, ...]] = set()
        # Tile-level connectivity verdicts, cached per scan: the
        # detector calls the resolver at most once per
        # lived-block-only cluster, but _detect_flood runs every
        # tick on the cached scan — without this cache the probe
        # would re-run every tick. Keyed by cluster signature;
        # _flood_connectivity_scan is the scan list the cache
        # belongs to (a new scan object clears it).
        self._flood_connectivity_cache: dict[
            tuple[Any, ...], Optional[bool]] = {}
        self._flood_connectivity_scan: Optional[
            list[dict[str, Any]]] = None
        self._flood_scan_due: bool = False
        self._flood_no_areas_journaled: bool = False
        self._flood_bbox_refused: set[tuple[int, ...]] = set()
        # Rising/plan caches (flood-probe-latency): _detect_flood
        # runs every tick on the cached scan, but diff_scans over
        # two unchanged scans and plan_response over an unchanged
        # detection are pure recomputation (diff alone measured
        # ~200 ms at 15k tiles). Both entries hold scan refs and
        # compare by identity, so a new scan always misses.
        self._flood_rising_entry: Optional[tuple] = None
        self._flood_plan_entry: Optional[tuple] = None
        # Trading cache (TRADING.md phases 1-3): the buy list, depot
        # state, caravan state, broker, and liaison agreement plan,
        # computed once per planner tick from the full paused collect
        # (_compute_trading) and read by the snapshot Trade section
        # and GET /v1/trading. None until the first compute. The
        # sell list is NOT in the cache: it needs a per-item value
        # read (wealth.lua emits totals only), which does not exist
        # yet — the cache carries an explicit sell_status instead of
        # a faked list. The depot plan IS in the cache: the depot
        # site derivation (wagon-path probe, depot_probe) runs in
        # _compute_trading, cached and re-probed at most once per
        # DEPOT_PLAN_REPROBE_S.
        self._trading_cache: Optional[dict[str, Any]] = None
        # R2-17: the last mood-probe result (lua/mood.lua), from
        # _planner_tick. The HTTP snapshot route assembles fresh
        # (it does not read the tick snapshot), so it reuses this
        # cache — same pattern as _trading_cache — or the route's
        # attention would never show the demanded materials. None
        # when no mood is active or the probe has not run yet;
        # cleared on a failed probe so a stale demand never
        # renders as current.
        self._moods_cache: Optional[dict[str, Any]] = None
        # Thread reachability (clothing-weave-reachability): the
        # last probe_thread_reach result from _planner_tick
        # (reachable thread units + per-level evidence). The HTTP
        # snapshot route assembles fresh (it never sees the tick's
        # state), so it reuses this cache — the same pattern as
        # _moods_cache — or the snapshot's chain line would never
        # see the reach the tick measured. None until the first
        # probe; cleared on a failed probe so a stale reach never
        # renders as current.
        self._thread_reach_cache: Optional[dict[str, Any]] = None
        # Cross-tick thread-reach entry {key, planner_tick, at,
        # probe}: key = (anchor, thread_units, cloth_units,
        # fingerprint); see THREAD_REACH_CACHE_*.
        self._thread_reach_entry: Optional[dict[str, Any]] = None
        # Per-probe timing sink for the running planner tick
        # (pre-snapshot-latency): _planner_tick installs the
        # tick_timing probe_ms dict here so nested probes
        # (nobles, depot, item values, dig, gather) accumulate
        # into it; None outside a tick (probes then record
        # nothing). One dict, planner thread only.
        self._probe_timing_sink: Optional[dict[str, int]] = None
        # Dig-site memo for ONE collect state object (see
        # _derive_dig_site): {state (strong ref), planner_tick,
        # value}. The strong ref prevents id() reuse aliasing a
        # fresh collect onto a stale memo.
        self._dig_site_memo: Optional[dict[str, Any]] = None
        # Gather warm-up runs only until the first derivation
        # completes (pre-snapshot-latency): a legitimately-None
        # box is not a cold cache, and re-warming every tick
        # moved the derivation into pre_snapshot forever. After
        # the first derivation the previous-tick convention
        # applies exactly as it does for a warm box.
        self._gather_derived_once: bool = False
        # The ScoreContext _derive_sites built last tick (threats,
        # buildings, stockpiles, entrance, centre, surface_z):
        # _compute_trading runs BEFORE _derive_sites in the tick,
        # so it reads the previous tick's context — one tick stale
        # at most, the same staleness the dialog path already
        # accepts for the trading cache. None until the first
        # _derive_sites.
        self._score_ctx: Any = None
        # The depot plan _compute_trading derived (plan_depot_from_
        # probe output) + when it was probed (monotonic). A cached
        # plan is reused until DEPOT_PLAN_REPROBE_S have passed,
        # so the probe (slice renders + a Lua flood-fill) does not
        # run every tick. None until the first derivation.
        self._depot_plan: Optional[dict[str, Any]] = None
        self._depot_plan_at: float = 0.0
        # Cached depot REFUSAL (status text) + when + the context
        # signature it was derived under (centre, surface_z,
        # entrance, stockpiles): a refusal is served until
        # DEPOT_PLAN_REFUSAL_CACHE_S or a signature change, so
        # the find_sites/wagon probe does not re-run every tick
        # while no depot can be planned. "No placement context
        # yet" is never cached (it resolves within the tick).
        self._depot_refusal: Optional[str] = None
        self._depot_refusal_at: float = 0.0
        self._depot_refusal_key: Any = None
        # The farm season plan _derive_farm_plan derived
        # (compute_season_plan output) + when it was probed
        # (monotonic). A cached plan is reused until
        # FARM_PLAN_REPROBE_S have passed and only while it still
        # covers exactly the current built plots, so the ~12
        # probes do not run every tick. None until the first
        # derivation; a derivation failure leaves the previous
        # plan in place (the planner then reads the last good
        # one) and returns None to the tick only when no plan
        # has ever been derived.
        self._farm_plan: Optional[dict[Any, Any]] = None
        self._farm_plan_at: float = 0.0
        # The normalised probe_animals payload _derive_animals
        # read this tick (animals.normalize_probe output), for
        # planner rule 2b3 and the snapshot's Animals section
        # (previous-tick convention there). None until the first
        # derivation; a failed probe clears it — a stale herd
        # must never mark a dead animal for slaughter.
        self._animals: Optional[dict[str, Any]] = None
        # The normalised probe_fishing payload (fishing-route):
        # water/shore/species viability for planner rule 2b4 and
        # the outcome fish route. Probed only when food is low
        # (or raw fish sits uncleaned) and cached
        # FISHING_REPROBE_S — the map scan is seconds under
        # contention and shorelines do not move. A failed probe
        # clears it: stale viability must never send a fisher to
        # water that has frozen or fished out.
        self._fishing: Optional[dict[str, Any]] = None
        self._fishing_at: float = float('-inf')
        # The per-item value goods _compute_trading derived
        # (valuation.to_sell_list_goods output) + when they were
        # probed (monotonic). Cached goods are reused until
        # ITEM_VALUES_REPROBE_S have passed, so the probe (a full
        # in-play item walk) does not run every tick; the sell
        # list itself is rebuilt every tick from these goods.
        # None until the first probe.
        self._item_values_goods: Optional[list[dict[str, Any]]] = None
        # VG-5: _item_values_at stamps the last probe ATTEMPT
        # (success or failure), so a failing probe retries at
        # ITEM_VALUES_REPROBE_S, not every tick. _item_values_error
        # carries the last failure while backing off: cached
        # goods from an earlier success ARE served, with the
        # status naming them stale (pre-snapshot-latency; the
        # VG-5 not-served rule discarded a usable list on a
        # transient timeout), sell stays None only when no
        # goods were ever probed, and no further trading_error
        # is journaled until the next attempt.
        self._item_values_at: float = float('-inf')  # never attempted; monotonic() can be < interval after VM replacement
        self._item_values_error: Optional[str] = None
        # Adaptive reprobe interval + consecutive-failure count
        # (trading-probe-latency): see ITEM_VALUES_* above. The
        # interval starts at the plain reprobe; a slow or failed
        # probe stretches it, a fast success resets it.
        self._item_values_interval: float = ITEM_VALUES_REPROBE_S
        self._item_values_failures: int = 0
        # The nobles probe (probe_nobles.lua), cached per planner
        # tick: _manager_present and _compute_trading both read it
        # (manager, broker, expedition leader), and one probe per
        # tick is enough.
        # (-1, None) = never probed: planner ticks are >= 0, so
        # the sentinel can never alias a real tick. A FAILED
        # probe is cached as (tick, None) too
        # (pre-snapshot-latency) -- before, failure was not
        # cached and broker/leader/manager/broker-present each
        # re-ran the identical failed probe within one tick.
        self._nobles_cache: tuple[int, Optional[dict[str, Any]]] = (
            -1, None)
        self._nobles_cache_at: float = 0.0
        # The last surfaced liaison meeting (focus string): a
        # surfaced meeting is journaled once, not every tick it
        # stays up (it blocks the clock until a human acts).
        self._last_liaison_focus: Optional[str] = None
        # VG-50: the last DFHack-menu stall journaled as
        # menu_stalled (focus string): a stall is journaled once
        # per menu focus, not every tick it stays up — the same
        # dedup shape as _last_dialog_focus, but a separate
        # attribute so a menu stall and a dialog refusal do not
        # suppress each other. Reset when the game is back on a
        # playable screen (see _planner_tick).
        self._last_menu_stalled_focus: Optional[str] = None
        # Threat hold (2026-12-02): consecutive held ticks in a
        # row (hostile within 5 tiles of a citizen). Reset on
        # a clear tick; carried in the threat_hold detail so a
        # run of rows reads as one episode, not N mysteries.
        self._threat_hold_streak: int = 0
        # Siege window (shelter-sealing audit): True while a
        # siege-scale hostile count is on the map and the
        # shelter is not yet sealed (alert not up on Shelter,
        # or an unlocked door remains). _advance_window then
        # waits 150 ticks / 5 s instead of 1200 / 30 s: at
        # ~1 tile per 10 ticks a hostile crosses the whole
        # 99-tile Zokunthob spawn distance inside one normal
        # window, so the lock decision landed after entry.
        self._siege_unsealed: bool = False
        # VG-36c: per-tick autosave_request flag trace + save-dir
        # mtime watch (logging only). _vg36c_last_flag is None
        # until the first successful flag read (unknown, not
        # False — a guessed False would hide a flip to True);
        # _vg36c_save_baseline is None until the first save-dir
        # snapshot. _vg36c_save_dir is the last-known live save
        # dir (VG-36e): the failure-path resolver falls back to
        # it when DF is dead, never to the bare "region2" — on a
        # migrated install that is a stale save, not the pinned
        # one. All three live in __init__ next to the other
        # per-daemon state, not in start(), which the offline
        # tests never call.
        self._vg36c_last_flag: Optional[bool] = None
        self._vg36c_save_baseline: Optional[
            tuple[Optional[float], frozenset[str]]] = None
        self._vg36c_save_dir: Optional[str] = None
        # VG-36c: no-unpause dialog advance — the game tick the
        # last advance read, for the next tick's blocked
        # comparison, + the focus it was read under + when
        # (monotonic). A baseline is usable only for the same
        # focus and only while fresh (<= _DIALOG_TICK_MAX_AGE_S);
        # anything else is a first sighting (no baseline — the
        # advance assumes blocked). None / 0.0 until the first
        # advance that reads a tick.
        self._dialog_tick_focus: Optional[str] = None
        self._dialog_tick_value: Optional[int] = None
        self._dialog_tick_at: float = 0.0
        # VG-51: the focus of the last report textviewer the
        # planner ignored (held, clock advancing with it up) —
        # so the capture is journaled once per focus, not once
        # per tick. Cleared when the advance runs on a dialog or
        # the screen becomes playable again.
        self._last_ignored_textviewer_focus: Optional[str] = None
        # VG-51 follow-up: the dedup key of the last journaled
        # VG-51 gate decision (focus + decision + reason) — so
        # the dialog_gate_decision row fires once per distinct
        # decision, not once per tick. Cleared when the screen
        # becomes playable again (see _planner_tick).
        self._last_gate_decision_key: Optional[str] = None
        # VG-43/LP-16: fort-ended terminal state. _fort_ended is
        # True once the detector has fired (one fort_ended
        # journal row, loop stopped); _fort_seen_loaded is True
        # once a tick has run with a fort loaded, so a title
        # screen before any fort (daemon started while DF loads,
        # or a fresh title) is a skip, not a fall — the title
        # signal also needs world.sav absent (see
        # _planner_tick), which a reload never has.
        self._fort_ended: bool = False
        self._fort_seen_loaded: bool = False
        # LP-17: in-dwarfmode announcement popup detector — the
        # stuck-unpause counter plus the last captured announcement
        # key (one daemon run; see announcement_popup.py).
        from .announcement_popup import (
            AnnouncementPopupDetector,
            BoxPopupDetector,
        )
        self._popup_detector = AnnouncementPopupDetector()
        # Box popup (artifact BOX) detector — the popups-queue
        # capture dedup plus the per-text Enter budget. Separate
        # from the LP-17 detector: the box is a different shape
        # (ordinary pause, unpause sticks) with its own dismissal
        # path.
        self._box_detector = BoxPopupDetector()
        self._last_box_blocked_key: Optional[str] = None
        # VG-46: consecutive failed Space retries on the tick-end
        # unpause path (see _unpause_at_tick_end). Reset on any
        # unpause that sticks; past VG46_MAX_SPACE_RETRIES the
        # retry stops and the tick fails loudly.
        self._vg46_space_retries = 0
        # H10: tick-watch / hang detector state. _tw_last_tick is
        # the game tick of the last completed planner collect
        # (None until the first one — startup, backfill, and map
        # load all read as "no tick seen yet", never as a stall);
        # _tw_last_advance_at is the monotonic time that tick was
        # noted (at the tick end, after the unpause — see
        # _tick_watch_note_tick; never the collect time). A
        # reload/rewind that moves the tick also resets it — a
        # changed tick is an advancing tick).
        # _tw_fired marks the current stagnation episode as
        # already journaled, so the event fires once per episode
        # and re-arms only when a tick completes. _tw_last_paused
        # is the pause flag from the most recent successful read
        # (None = never read — the check fails closed on it), and
        # _tw_last_paused_at is when that read happened, so the
        # event can say honestly whether its "unpaused" came from
        # a live read or a stale cached value (a dead RPC leaves
        # only the cache — see _tick_watch_check).
        # _tw_save_in_flight is set around _quicksave_if_due's
        # unpause window so a long save never reads as a hang.
        # _tw_guard_engaged is the frozen-tick guard (run-review
        # 2026-12-06 item 5: 222 decisions on frozen tick 222241
        # for 6h36m while tick_stagnant only alerted): when the
        # check fires it engages as well as alerting — the
        # planner tick then skips its decide+act step until a
        # tick completes on a different game tick (the thaw),
        # which disengages it in _tick_watch_note_tick.
        # _tw_guard_frozen_tick is the tick it engaged on and
        # _tw_guard_engaged_at the monotonic time, so the health
        # endpoint can report both. The guard never kills DF,
        # never touches the save, and never pauses the game: a
        # paused game could never advance its tick, so a guard
        # that paused the game could never disengage on its own.
        # It is in-memory only — a daemon restart clears it and
        # it re-engages within one threshold if still frozen.
        # All three gates live here, not in the health handler:
        # /v1/health must never make an RPC read (see the
        # quicksave test in tests/test_daemon.py), so it reports
        # this cached state.
        self._tw_last_tick: Optional[int] = None
        self._tw_last_advance_at: float = 0.0
        self._tw_fired: bool = False
        self._tw_last_paused: Optional[bool] = None
        self._tw_last_paused_at: float = 0.0
        self._tw_save_in_flight: bool = False
        self._tw_guard_engaged: bool = False
        self._tw_guard_frozen_tick: Optional[int] = None
        self._tw_guard_engaged_at: float = 0.0
        # H10: the fire decision is guarded so the watch thread
        # and the planner loop's backstop check can never both
        # fire one episode. The watch thread itself (started in
        # start(), not __init__ — construction stays thread-free
        # for the offline tests).
        self._tw_lock = threading.Lock()
        self._tick_watch_thread: Optional[threading.Thread] = None
        # Reflection (R2-28): own thread, started in start();
        # last error kept so a corrupt store journals once, not
        # every interval.
        self._reflection_thread: Optional[threading.Thread] = None
        self._reflection_last_error: Optional[str] = None
        self._offerings_last_error: Optional[str] = None
        # Fortress history (docs/HISTORY.md): one season tracker per
        # daemon, the previous season's end stocks/population (the
        # next record's start values), and the last full collect
        # (the run-end partial record's evidence). All three live in
        # __init__ next to the other per-daemon state.
        self._season_tracker = SeasonTracker()
        # Battle play-by-play (R2-30): change-only tracker over
        # each tick's threat assessment, seeded lazily from the
        # journal's persisted battle events on first observe
        # (and reseeded when the fort clock moves backward, so
        # a rewind never resurrects void-future hostiles).
        from .battle import BattleTracker
        self._battle_tracker = BattleTracker()
        self._battle_seeded = False
        self._battle_last_clock: Optional[tuple[int, int]] = None
        self._battle_lock = threading.Lock()
        self._season_start: dict[str, Any] = {}
        self._last_full_state: Optional[dict[str, Any]] = None
        # The fort clock last seen by the rewind check (absolute
        # tick). A clock that moves BACKWARD is a rewind even when
        # no diary/season record exists to void (R2-23): the caches
        # still describe the abandoned timeline.
        self._last_rewind_tick: Optional[int] = None
        # LP-25: whether this run's rewind check has scanned
        # the bus journal file for future residue yet. The
        # first check of a run always scans (a restart after a
        # rewind has no backward-clock memory and the diary/
        # season future may already be voided, leaving Store/
        # bus residue as the only proof); later checks scan
        # only on a proven rewind or ring/store residue, so
        # the file is not re-read every planner tick.
        self._bus_residue_checked = False

    # -- lifecycle -------------------------------------------------------
    #: Phases in which HTTP is bound but init has not finished:
    #: health reports starting and every other route 503s.
    _STARTING_PHASES = frozenset({
        "binding_http", "connecting", "seeding",
        "starting_planner", "stopping", "failed"})

    def startup_status(self) -> dict[str, Any]:
        """Startup state for /v1/health (VG-1). Read-only, no RPC,
        no lock: health must answer while startup holds the RPC
        lock for minutes. ``ready`` only once init finished and
        the planner thread started; ``starting`` while bound but
        not ready (incl. failed/stopping, where routes stay
        gated). A never-started daemon reports not_started —
        a manually created server around one is the caller's
        explicit choice and is not gated (see handler)."""
        phase = self._startup_phase
        elapsed = None
        if self._startup_started_at is not None:
            elapsed = round(
                max(0.0, time.monotonic()
                    - self._startup_started_at), 1)
        return {
            "ready": phase == "ready",
            "starting": phase in self._STARTING_PHASES,
            "phase": phase,
            "error": self._startup_error,
            "elapsed_s": elapsed,
        }

    def _set_startup_phase(self, phase: str) -> None:
        self._startup_phase = phase

    def _check_startup_abort(self) -> None:
        """Abort init at a phase boundary when a stop was
        requested during startup (SIGTERM handler sets _stop).
        Without this the daemon finished the whole backfill,
        started the planner, then served forever despite the
        stop — the Dec 11 stop-timeout shape. A single long
        call (the backfill itself) still runs to its end; the
        abort lands at the next checkpoint, before the poller
        or planner ever start."""
        if self._stop.is_set():
            raise _StartupAborted()

    def _close_http_server(self) -> None:
        """Shut the early-bound HTTP server down and free the
        port (startup failure/abort must not leave a squatter
        answering health for a dead daemon). Safe to call when
        the signal handler already kicked shutdown."""
        server, self.server = self.server, None
        if server is None:
            return
        try:
            server.shutdown()
        except Exception:  # noqa: BLE001 - teardown continues
            pass
        try:
            server.server_close()
        except Exception:  # noqa: BLE001 - teardown continues
            pass
        thread = self._server_thread
        if thread is not None \
                and thread is not threading.current_thread():
            thread.join(timeout=5.0)

    def start(self) -> None:
        """Bind HTTP first, then connect + seed + start planner.

        VG-1: the startup collect/backfill takes ~80-150 s on a
        mature fort; HTTP used to bind only after it, so health
        was empty for minutes and stops timed out blind. Now
        the server binds and serves (on its own thread) before
        any DF contact: /v1/health reports the starting phase
        honestly and every other route 503s DAEMON_STARTING
        until init completes — no route serves pre-init state
        as fresh. The planner thread starts only after init,
        exactly as before. A startup failure closes the port
        again (no zombie squatter) and re-raises; a stop
        requested during startup aborts at the next checkpoint
        and returns, leaving serve_forever/stop to clean up.
        """
        if self.config.display is None:
            # Fail loud before binding or touching the journal,
            # the DF, or the planner: a daemon with no display
            # configured must never run its loop and risk keying
            # another fort's game on a guessed display.
            raise ValueError(
                "daemon: no display configured — add "
                '"display": ":99" (live) or the scratch display '
                f"(:98/:97) to {self.state_dir}/config.json, or "
                "start with dfh.py --display <display>")
        if not self._startup_done.is_set():
            raise RuntimeError("daemon start already in progress")
        if self._startup_phase == "ready":
            raise RuntimeError("daemon already started")
        self._startup_done.clear()
        self._startup_thread_id = threading.get_ident()
        self._startup_started_at = time.monotonic()
        self._startup_error = None
        self._set_startup_phase("binding_http")
        bound_server = None
        try:
            # SIGUSR1 dumps every thread's stack to stderr
            # (daemon.log) without killing the daemon — the
            # diagnostic for a wedged planner/poller loop.
            try:
                faulthandler.register(signal.SIGUSR1)
            except Exception:  # noqa: BLE001 - best-effort
                pass
            # H8: journal AUTOSAVE/AUTOBACKUP from d_init.txt so
            # a config mismatch is visible in the first minute.
            # In start(), not __init__: construction stays
            # journal-clean for the offline tests.
            self._log_d_init_settings()
            # The bus exists before the bind so the server ctx
            # never needs swapping; client/poller are filled in
            # as init creates them (routes are gated until
            # ready, health reads them opportunistically).
            self.bus = EventBus(
                maxlen=1000,
                journal_path=self.state_dir / "events.jsonl")
            self.bus.subscribe(self._remember_event)
            self.server = create_server(
                self.bus, host=self.config.http_host,
                port=self.config.http_port, client=None,
                poller=None, started_at=self.started_at,
                token=self.token,
                allow_raw_actions=self.config.allow_raw_actions,
                lock=self.lock, daemon=self)
            bound_server = self.server
            self._server_thread = threading.Thread(
                target=self.server.serve_forever, daemon=True,
                name="dfh-http")
            self._server_thread.start()
            self._start_after_http_bind()
        except _StartupAborted:
            self._set_startup_phase("stopping")
            if self.server is bound_server:
                self._close_http_server()
            return
        except BaseException as exc:
            self._startup_error = f"{type(exc).__name__}: {exc}"
            self._set_startup_phase("failed")
            # Only this attempt's server: a bind failure must
            # not close some other server already referenced.
            if bound_server is not None \
                    and self.server is bound_server:
                self._close_http_server()
            raise
        finally:
            self._startup_thread_id = None
            self._startup_done.set()

    def _start_after_http_bind(self) -> None:
        """Init proper, with HTTP already answering health.
        Ends ready with poller + planner + tick-watch running.
        Display/faulthandler/d_init/bus/bind happened in start()."""
        self._set_startup_phase("connecting")
        self._check_startup_abort()
        # Scheduled live checkpoints start before any seeding:
        # the fort's only copy may be inside the DF tree right
        # now (fresh embark / post-recovery), and startup +
        # first tick can take many minutes under load.
        if self.config.live_checkpoint_keep > 0:
            self._live_checkpoint_thread = threading.Thread(
                target=self._live_checkpoint_loop, daemon=True,
                name="dfh-live-checkpoint")
            self._live_checkpoint_thread.start()
        self.client = DFHackClient(self.config.df_host,
                                   self.config.df_port, timeout=30.0)
        self.client.connect()
        if self.server is not None:
            self.server.ctx.client = self.client
        self._check_startup_abort()
        try:
            install_watcher(self.client, self.watch_log)
        except Exception as exc:  # noqa: BLE001 - watcher is best-effort
            self.journal.log_event(
                "daemon_error", f"watcher install failed: {exc}")
        # VG-36c: baseline the flag + save dir once at start, so a
        # later flip/change has a 'from'. Best-effort (see
        # _vg36c_baseline_at_start): an unreachable DF leaves the
        # baseline to the first planner tick.
        self._vg36c_baseline_at_start()
        # Heal a save carrying bare garment/weapon jobs BEFORE
        # the poller or planner can unpause into the itemdefs[-1]
        # abort (2026-12-08). Unrepairable/unverifiable leaves
        # the loop paused (in memory only) and the repair pending
        # for the tick-end gate.
        self._itemdef_repair_pending = True
        self._repair_itemdef_jobs()
        # Heal a save carrying a VG-21 poisoned workshop queue
        # before the planner queues behind the unclaimable head.
        self._workshop_repair_pending = True
        self._repair_workshop_jobs()
        self._set_startup_phase("seeding")
        self._check_startup_abort()
        # Events-journal parked-poller fix: a fresh state dir starts
        # the drain at the watch log's current end (see
        # drain_start_offset) instead of replaying a copied DF
        # install's whole watcher history into the journal; a
        # reused state dir keeps the M7 offset-lost replay. The
        # offset file binds to the log file it was saved against,
        # so a df_dir change (or a fresh DF copy) never resumes
        # into another file's history.
        drainer = WatcherDrainer(
            self.watch_log,
            offset_path=self.state_dir / "drain-offset.json",
            initial_offset=drain_start_offset(
                self.watch_log,
                self.state_dir / "drain-offset.json",
                self.state_dir / "events.jsonl"))
        # R2-4: one watcher-continuity tracker per daemon run,
        # persisted to a JSON state file so a restart resumes
        # without replays or skips. Log what it restored on start.
        continuity = WatcherContinuity(
            state_path=self.state_dir / "watcher-continuity.json")
        resume = continuity.resume_report()
        self.journal.log_event(
            "watcher_continuity",
            f"restored={resume['restored']} "
            f"offset={resume['offset']} "
            f"last_tick={resume['last_tick']} "
            f"seen={resume['seen_count']}"
            + (f" state_error={resume['state_error']}"
               if resume["state_error"] else ""))
        # LP-24: rewind check, before the season tracker seeds —
        # a rewind leaves diary entries and season records past
        # the fort's date (live 2026-11-29: diary entries to
        # 129-07-02 and a complete Autumn 129 record while the
        # fort sat at 129-04-22), and seeding the tracker from
        # the stale records would close the wrong season.
        # Best-effort: a failed status read defers to the first
        # planner tick, which re-checks from its full collect.
        # The returned absolute tick is the death backfill's
        # not-future bound below (None when unreadable — the
        # continuity last_tick is the fallback there).
        start_tick = self._check_rewind_at_start()
        # LP-18: recover diary days persisted by a previous run
        # (stop/crash mid-write), after the rewind check so a
        # void future day is dropped, never resurrected. The
        # worker writes them async, oldest first, ahead of any
        # day this run enqueues. Best-effort: recovery failure
        # journals and startup continues.
        if start_tick is None:
            self._diary_recovery_deferred = True
            pending_dir = self._diary_pending_dir()
            if pending_dir.is_dir() and any(
                    pending_dir.glob("*.json")):
                self.journal.log_event(
                    "diary_pending",
                    "diary pending recovery deferred until the "
                    "first tick's rewind check proves the fort "
                    "date")
        else:
            try:
                self._recover_diary_pending()
            except Exception as exc:  # noqa: BLE001 - startup goes on
                self.journal.log_event(
                    "diary_error",
                    f"diary pending recovery failed: {exc}")
        # Fortress history (LP-8): seed the season tracker from
        # the latest partial record, so a restart across a season
        # boundary still closes the ended season on the first
        # observe in the new season.
        self._seed_season_tracker()
        # LP-12: seed the poll-diff arrivals baseline from the bus
        # journal, so a restart cannot re-fire units a previous
        # run already announced as new arrivals — a fresh
        # detector's baseline re-published all 13 present
        # non-citizen units after the 2026-11-29 restart, each
        # 5–7 times across history. (The season-tracker seeding
        # above touches no detector state: the restart is the only
        # arrivals reset path.)
        known_arrivals = known_arrival_ids_from_journal(
            self.state_dir / "events.jsonl")
        self.journal.log_event(
            "arrivals_seeded",
            f"{len(known_arrivals)} known arrival ids from journal")
        # LP-9 follow-up: backfill deaths whose unit_death bus event
        # scrolled out of the 200-event recent window before a
        # snapshot sweep ran (2026-11-29: Shorast 5064, Avuz 5067,
        # Cog 1778). Best-effort: a corrupt journal line must not
        # kill daemon start — the per-snapshot sweep still covers
        # new deaths.
        self._check_startup_abort()
        try:
            refuted: list = []
            skipped: list = []
            # Fort attribution (2026-12-04): the start-time
            # baseline above already resolved the loaded save
            # dir (self._vg36c_save_dir); deaths the journal
            # backfill records belong to it. None when DF was
            # unreachable at start — the backfill records them
            # unattributed and the diary falls back to the year
            # filter, as before.
            # Stale-replay guard (2026-12-04): the journal is
            # shared across forts and its rows carry no fort
            # identity, so the backfill records only deaths
            # attributable to this fort (see death_backfill):
            # not after now (the live start tick, else the
            # previous run's last drained tick), and for a unit
            # the Store sampled alive. The guards stay the
            # second line of defence — this only stops the
            # stale rows being WRITTEN.
            backfilled = record_missing_deaths(
                self.store, self.state_dir / "events.jsonl",
                journal=self.journal, refuted=refuted,
                fort=self._vg36c_save_dir or "",
                now_tick=resolve_backfill_now_tick(
                    start_tick, resume["last_tick"]),
                skipped=skipped)
        except Exception as exc:  # noqa: BLE001 - best-effort backfill
            self.journal.log_event(
                "daemon_error", f"death backfill failed: {exc}")
            backfilled = []
        else:
            self.journal.log_event(
                "deaths_backfilled",
                f"{len(backfilled)} deaths backfilled from journal")
            if refuted:
                self.journal.log_event(
                    "deaths_refuted",
                    f"{len(refuted)} journal death(s) refuted by "
                    f"later Store sample(s) — not recorded: "
                    + ", ".join(
                        f"unit {r.unit_id}@{r.death_tick}"
                        for r in refuted))
            if skipped:
                # One summary event, never one per row: a
                # poisoned restart skips thousands.
                shown = ", ".join(
                    skipped_death_detail(s) for s in skipped[:5])
                self.journal.log_event(
                    "deaths_skipped",
                    f"{len(skipped)} journal death(s) skipped by "
                    f"the backfill — not this fort's, or not yet "
                    f"happened: {shown}"
                    + (" ..." if len(skipped) > 5 else ""))
            # Keep the per-snapshot sweep (_record_recent_deaths)
            # from redundantly re-diagnosing these: _deaths_recorded
            # is per unit id.
            for death in backfilled:
                self._deaths_recorded.add(death.unit_id)
        # LP-13: seed known ghost names from the bus journal (see
        # _seed_ghost_names).
        self._seed_ghost_names()
        # M7 residuals: restart-baseline seed for the job
        # accounting + fort-change reset across the restart (see
        # _accounting_restart_seed). The poller's per-collect
        # fort check is the backstop for a change mid-run.
        self._check_startup_abort()
        fort_name, known_live, known_done = \
            self._accounting_restart_seed()
        self._set_startup_phase("starting_planner")
        self._check_startup_abort()
        self.poller = EventPoller(
            self.client, self.bus, drainer=drainer,
            fast_interval=self.config.fast_interval,
            paused_interval=self.config.paused_interval,
            slow_interval=self.config.slow_interval,
            lock=self.lock,
            continuity=continuity,
            on_continuity=self._on_continuity_report,
            known_arrival_ids=known_arrivals,
            # M7: the Store is the job-accounting sink — the
            # detector records appearances / disappearances at
            # diff time, and the snapshot renders the tallies.
            accounting=self.store,
            known_live_job_ids=known_live,
            known_completed_jobs=known_done,
            fort_name=fort_name,
            on_fort_change=self._on_fort_change,
            on_clock_rewind=self._check_rewind_from_status,
            on_state=self._observe_battle_safe)
        if self.server is not None:
            self.server.ctx.poller = self.poller
        self.planner = Planner(
            self.client, self.journal,
            backoff_s=self.config.backoff_s,
            max_actions_per_tick=self.config.planner_max_actions,
            max_other_actions_per_tick=
            self.config.planner_other_actions,
            display=self.config.display,
            ui_appoint=self._ui_appoint_noble,
            ui_stockpile=ui_create_stockpile,
            ui_justice=ui_activate_justice,
            lock=self.lock,
            # LLM live play (step 2): the model decider, only
            # when the flag says llm — with the flag on rule the
            # Planner is exactly the rule engine it was before.
            model_decider=self._model_decider(),
            # Composed tasks (R2-14 drain, G6 task:*): the
            # planner routes drain_flood / task:<name> decisions
            # to run_task, so the live loop runs what the model
            # proposes instead of answering "unknown action"
            # and falling the whole tick back to rule.
            task_runner=self.run_task)
        self._check_startup_abort()
        self.poller.start()
        self.bus.publish(make_event(
            "daemon_started", "info",
            {"version": "phase4", "pid": os.getpid()},
            source="daemon"))
        self.journal.log_event("daemon_started",
                               f"pid {os.getpid()}")
        # Part (b) v1: the suppression registry is per-run, so a
        # restart drops it — journal the reset so the gap is
        # visible (design §6.5). A job the previous run
        # suspended is still suspended in the game; it re-ages
        # from the stuck gate and suppresses again at 4800.
        self.journal.log_event(
            "job_suppressed_reset",
            "suppression registry reset on daemon start "
            "(per-run record): any job a previous run "
            "suspended re-ages from the stuck gate.")
        # HTTP bound at start() (VG-1); ctx client/poller were
        # filled in above. Routes stay gated until ready below.
        self._check_startup_abort()
        # LP-21: warm the areas once at start, before the planner
        # thread starts, so the first tick is never blind (see
        # _warm_areas). A failed warm journals and the tick-time
        # warm still runs — start itself never fails on it.
        self._warm_areas()
        self._check_startup_abort()
        self._planner_thread = threading.Thread(
            target=self._planner_loop, daemon=True,
            name="dfh-planner")
        self._planner_thread.start()
        # H10: the tick-watch's own thread (see _tick_watch_loop)
        # — the check must keep running when the planner tick is
        # wedged, so it does not live on the planner thread.
        self._tick_watch_thread = threading.Thread(
            target=self._tick_watch_loop, daemon=True,
            name="dfh-tick-watch")
        self._tick_watch_thread.start()
        self._reflection_thread = threading.Thread(
            target=self._reflection_loop, daemon=True,
            name="dfh-reflection")
        self._reflection_thread.start()
        self._set_startup_phase("ready")

    def serve_forever(self) -> None:
        """Serve HTTP until SIGTERM/SIGINT (foreground mode).

        HTTP already serves on its own thread since start()
        bound it early (VG-1); this waits for that thread. The
        signal handler sets _stop and kicks server.shutdown()
        from a helper; the poll loop here also honours a bare
        _stop set. A startup aborted by a stop request closed
        the server already — that is a clean return + stop(),
        not "daemon not started"."""
        if self.server is None:
            if self._startup_phase in ("stopping", "stopped"):
                self.stop()
                return
            raise RuntimeError("daemon not started")
        try:
            thread = self._server_thread
            if thread is not None and thread.is_alive():
                while thread.is_alive():
                    thread.join(timeout=0.5)
                    if self._stop.is_set() and thread.is_alive() \
                            and self.server is not None:
                        self.server.shutdown()
            elif thread is None:
                # Server assigned without start() (manual wiring):
                # serve on this thread, as before.
                self.server.serve_forever()
        finally:
            self.stop()

    # GLM Tier 1: stop() joins the planner + tick-watch threads
    # (bounded — an in-flight tick can run minutes on a dig wait,
    # and systemd SIGKILLs at TimeoutStopSec=180, so the join must
    # leave room for the quicksave + teardown below). Module-level
    # so tests can shrink them.
    _STOP_JOIN_PLANNER_S = 60.0
    _STOP_JOIN_TICK_WATCH_S = 5.0
    # Async quicksave (2026-12-05): stop must let an in-flight
    # endpoint save finish before deciding whether a stop-time save
    # is needed; the save's own poll is bounded by the 165 s stop
    # budget, so this join leaves room for teardown.
    _STOP_JOIN_QUICKSAVE_S = 150.0

    def stop(self) -> None:
        """Graceful shutdown: stop the planner + poller, drain once,
        flush the journal, close the server and the RPC connection."""
        if self._stopped:
            return
        self._stopped = True
        self._stop.set()
        # VG-1: a stop from another thread while startup init
        # is still running must not tear down journal/store/
        # client under it. _stop is set above, so init aborts
        # at its next checkpoint (before poller/planner start)
        # and closes HTTP itself; wait for that, then proceed.
        # Never wait on ourselves (stop from the startup
        # thread) — that would deadlock.
        if not self._startup_done.is_set() \
                and self._startup_thread_id \
                != threading.get_ident():
            self._startup_done.wait()
        # Stop-phase timings (2026-12-03: four stops were
        # SIGKILLed at TimeoutStopSec=120 with no quicksave
        # outcome logged, so the overrun could only be inferred
        # after the fact). The entry row pins the SIGTERM time;
        # the quicksave-start row pins the season-record +
        # fort-probe cost; the quicksave outcome (or
        # daemon_stopped) pins the poll + teardown. A future
        # overrun reads off the journal instead of guessing.
        stop_started = time.monotonic()
        self.journal.log_event("daemon_stopping",
                               "graceful stop started")
        # LP-18: signal the diary worker WITHOUT joining it — a
        # writer call in flight (streaming runaway included)
        # must never delay stop. Outstanding days stay
        # persisted and recover on next start. Signalled before
        # the planner join so a tick racing stop persists its
        # day instead of starting new writer work.
        self._stop_diary_worker()
        # GLM Tier 1: stop() owns the loop it stops. Join the
        # planner + tick-watch threads BEFORE the quicksave, so no
        # in-flight tick can unpause the game after the stop-time
        # pause. An idle loop exits at once (_stop is already set);
        # only a genuinely in-flight tick delays the join, and a
        # timed-out join is journaled and shutdown continues as
        # before (daemon threads die with the process). Never join
        # the current thread: stop() normally runs on the main
        # thread, but a future caller on a worker thread must not
        # self-join.
        for _name, _thread, _timeout in (
                ("planner", self._planner_thread,
                 self._STOP_JOIN_PLANNER_S),
                ("tick-watch", self._tick_watch_thread,
                 self._STOP_JOIN_TICK_WATCH_S),
                ("reflection", self._reflection_thread, 5.0)):
            if _thread is None or _thread is threading.current_thread():
                continue
            _thread.join(timeout=_timeout)
            if _thread.is_alive():
                self.journal.log_event(
                    "daemon_error",
                    f"shutdown: {_name} thread did not exit within "
                    f"{_timeout:.0f}s; shutdown continues")
        # Async quicksave (2026-12-05): an HTTP endpoint may have a
        # save in flight. Join it (bounded) BEFORE the stop-time
        # quicksave: calling _quicksave_if_due now would block on the
        # worker's lock and then duplicate the save. If it is still
        # running at the bound, skip the stop-time save — one is
        # already in flight — and say so; a stuck worker is not made
        # worse by a second one queued behind it.
        with self._quicksave_gate:
            _quick = self._quicksave_worker
        quicksave_busy = False
        if _quick is not None \
                and _quick is not threading.current_thread():
            _quick.join(timeout=self._STOP_JOIN_QUICKSAVE_S)
            quicksave_busy = _quick.is_alive()
            if quicksave_busy:
                self.journal.log_event(
                    "daemon_error",
                    "shutdown: async quicksave still running after "
                    f"{self._STOP_JOIN_QUICKSAVE_S:.0f}s; stop-time "
                    "quicksave skipped (one is already in flight)")
        # Fortress history (wiring point 2): the run-end partial
        # record for the current season, from the last full collect.
        # Best-effort — a failed write never aborts shutdown.
        if self._last_full_state is not None:
            try:
                from .history import season_tick_range
                key = self._season_tracker.current_key()
                state = self._last_full_state
                status = state.get("status") or {}
                tick = status.get("year_tick")
                if key is not None and isinstance(tick, int):
                    first, _last = season_tick_range(tick)
                    self._build_season_record(
                        key[0], key[1], state, tick_start=first,
                        tick_end=tick, partial=True)
            except Exception as exc:  # noqa: BLE001 - shutdown continues
                self.journal.log_event(
                    "history_error",
                    f"run-end partial record failed: {exc}")
        # A stop that aborted startup (phase stopping/failed)
        # never ran a planner tick: no stop-time quicksave —
        # it would burn the stop budget saving a fort this
        # daemon never touched. Manual wiring (not_started)
        # keeps the old behaviour.
        if self.planner is not None and not quicksave_busy \
                and self._startup_phase in ("ready", "not_started"):
            # VG-43/LP-16: skip the stop-time quicksave when no
            # fort is loaded (menu-state game). Fall 17 hung ~2
            # min here: the flag-set + poll against a
            # title-screen game never produces a backup, and
            # systemd SIGKILLed the daemon at TimeoutStopUSec.
            # Unknown (probe failed) still attempts the save —
            # _quicksave_if_due fails fast against a dead game,
            # and a failed probe must not read as "no fort".
            loaded, focus = self._fort_loaded_now()
            if loaded is False:
                focus_s = (f"focus {focus!r}"
                           if focus is not None else "fort ended")
                self.journal.log_event(
                    "quicksave_skipped",
                    "no fort loaded "
                    f"({focus_s}); stop-time quicksave skipped — "
                    "the menu-state game never processes a save")
            else:
                # A failed save must not abort shutdown: the
                # poller, server, and RPC connection still need
                # closing (H4 root cause, 2026-11-27 — the old
                # code let a set_paused failure here escape
                # stop() entirely).
                self.journal.log_event(
                    "daemon_stopping",
                    "stop-time quicksave starting "
                    f"({time.monotonic() - stop_started:.1f}s "
                    "after stop entry)")
                try:
                    # The graceful stop is bounded by systemd
                    # TimeoutStopSec=180: the quicksave poll must
                    # leave room for the teardown below, so the
                    # stop budget caps the poll (see
                    # _quicksave_if_due budget_s).
                    budget_s = 165.0 - (time.monotonic() - stop_started)
                    self._quicksave_if_due(force=True,
                                           budget_s=budget_s)
                except Exception as exc:  # noqa: BLE001 - shutdown continues
                    self.journal.log_event(
                        "daemon_error",
                        f"shutdown quicksave failed: {exc}")
        if self.poller is not None:
            self.poller.stop(timeout=5.0)
        if self.bus is not None:
            self.bus.publish(make_event(
                "daemon_stopped", "info",
                {"version": "phase4", "pid": os.getpid()},
                source="daemon"))
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
        if self.client is not None:
            # A stopped daemon must leave the fort PAUSED, not
            # running (dfh-stop-pauses-game): the stall-retry
            # track watched a scratch fort run free for ~2 min
            # after a clean stop (tick 106289 -> 110544).
            #
            # Why here, and not a pause POST from `dfh stop`
            # before SIGTERM: a pre-stop pause is racy — the
            # planner loop is still alive, and the next (or an
            # in-flight) tick's tail unpauses the game
            # (_unpause_at_tick_end). And only this path covers
            # the supervisor, which SIGTERMs the daemon directly
            # and never goes through `dfh stop`. So the pause
            # lands in the shutdown path, last, after the
            # stop-time quicksave (which needs the game running
            # to process the save) and after the HTTP server is
            # closed (no action request can unpause after it).
            #
            # Two details that make it stick: (1) _loop_paused
            # is set in memory FIRST, so an in-flight tick's
            # tail sees it and skips its unpause
            # (_unpause_at_tick_end returns early on it) — the
            # same race that undoes the quicksave's own
            # re-pause when the save is skipped (same-date
            # backup already exists) or when a tick blocked on
            # the lock during the save runs its tail after the
            # re-pause. It is set on the attribute directly,
            # NOT via set_loop_paused: that persists
            # loop_paused to config.json, and the next start
            # would resume loop-paused instead of playing.
            # (2) Best-effort: a failed pause is journaled and
            # shutdown continues — a dead game must never wedge
            # the stop.
            self._loop_paused = True
            try:
                with self.lock:
                    set_paused(self.client, True)
            except Exception as exc:  # noqa: BLE001 - shutdown continues
                self.journal.log_event("daemon_error", f"shutdown pause failed: {exc}")
            else:
                self.journal.log_event(
                    "daemon_paused",
                    "game paused on shutdown — a stopped daemon "
                    "never leaves the fort running unsupervised",
                )
            try:
                self.client.close()
            except Exception:  # noqa: BLE001 - shutdown is best-effort
                pass
        self.journal.log_event("daemon_stopped", "graceful")
        self.journal.close()
        self.store.close()

    # -- event memory ----------------------------------------------------
    def _remember_event(self, event: dict[str, Any]) -> None:
        self._recent_events.append(event)
        if len(self._recent_events) > 200:
            self._recent_events = self._recent_events[-200:]
        # GLM Tier 1 diary arrivals: the detector's citizen_new /
        # new_arrival events reached the bus and events.jsonl, but
        # nothing ever wrote them to the Journal — so the diary's
        # arrivals ground truth was always 0 and honest entries
        # ("three new citizens arrived") were rejected by the
        # validator. Journal them here, with the journal's
        # year-local tick + year (the bus tick is absolute).
        # Best-effort: a journal failure never breaks the bus.
        if isinstance(event, dict) and event.get("type") in (
                "citizen_new", "new_arrival"):
            try:
                journal = getattr(self, "journal", None)
                if journal is None:
                    return
                from .store import TICKS_PER_YEAR
                tick = event.get("tick")
                year = event.get("year")
                if isinstance(tick, int) and not isinstance(tick, bool):
                    year_local = tick % TICKS_PER_YEAR
                    if not (isinstance(year, int)
                            and not isinstance(year, bool)):
                        year = tick // TICKS_PER_YEAR
                else:
                    year_local = None
                    if not (isinstance(year, int)
                            and not isinstance(year, bool)):
                        year = None
                data = event.get("data") or {}
                name = data.get("name") or ""
                uid = data.get("unit_id")
                detail = (f"{name} arrived"
                          if name else "a newcomer arrived")
                if isinstance(uid, int):
                    detail += f" (unit {uid})"
                journal.log_event(event["type"], detail,
                                  tick=year_local, year=year)
            except Exception:  # noqa: BLE001 - best-effort journaling
                pass

    # -- planner loop ----------------------------------------------------
    def _model_decider(self) -> Any:
        """The live-loop model decider (LLM live play, step 2), or
        None for rule-only ticks. "external" constructs an
        ExternalDecider instead: the HAL inbox decider, which
        makes no provider calls at all. Constructed only when
        the config
        flag says llm; construction reads no credential file (the
        transport reads the key / JWT fresh on every attempt, so a
        rotation picks up without a daemon restart), so a missing
        key file can never fail daemon start — the first tick
        journals the auth failure instead."""
        if self.config.decider == "external":
            from .decision_llm import ExternalDecider
            return ExternalDecider(self.journal)
        if self.config.decider != "llm":
            return None
        from .decision_llm import ModelDecider
        return ModelDecider(self.journal)

    def _pause_guard(self) -> None:
        """GUARD 4 — while the daemon loop is paused, the game must
        be paused. If the loop is paused but the game is running,
        re-pause it at once and log an anomaly. This closes the
        'game running free with no driver' hole (2026-11-26: a
        reload loaded the drink-0 backup and the game ran unpaused
        with no driver). A failed guard read must not kill the loop;
        the next iteration retries. While a task is running the
        guard stands down: a running task IS the driver, and its
        dig bursts unpause the game by design — the guard racing
        a burst unpause kills the dig (R2-14, proven live
        2026-12-04: the drain's tunnel dig died on "pause flag
        did not stick" in the same second the guard re-paused).
        The task's waits restore the entry pause state themselves,
        so the game is paused again when the task ends."""
        if not self._loop_paused or self.client is None:
            return
        if self._task_depth > 0:
            return
        if not self._loop_paused or self.client is None:
            return
        try:
            if not get_paused(self.client):
                with self.lock:
                    set_paused(self.client, True)
                self.journal.log_event(
                    "pause_guard",
                    "loop paused but game was running; re-paused")
                print("dfh pause_guard: game was running while loop "
                      "paused; re-paused", flush=True)
        except Exception as exc:  # noqa: BLE001 - retry next tick
            print(f"dfh pause_guard: check failed: {exc}", flush=True)

    def _advance_window(self) -> dict[str, Any]:
        """Guaranteed game-advance window between planner ticks.

        Replaces the fixed ``planner_interval`` wall wait: the
        tick body runs paused for minutes, so a fixed 30 s
        unpaused window advanced 0-3 game ticks per cycle on the
        live fort under contention (tick 369497 across decisions
        597-609) and jobs never completed. This window waits
        until the game tick has advanced
        ``advance_target_ticks``, capped at
        ``advance_max_seconds`` wall (game-tick-waits:
        ``planner_interval`` is not a minimum unpaused window —
        waiting both made the interval bind on a fast fort and
        overshoot the target ~10x, 1,017 ticks for a 100-tick
        target at interval 10 s live scratch 2026-12-14; the
        interval only paces the plain-interval exits below).
        Decision atomicity is
        untouched: the window runs after the tick's actions, the
        next tick still collects paused, and nothing here reads
        world state while running — only the clock (one Lua
        print of two globals, the measure_fps shape), the pause
        flag (RFR), and, on a stall/flip, the focus probe.

        Watchdog: if the pause flag flips back while the loop
        owns the clock (auto-pause announcement, a queued Space,
        a force-pause that cleared), re-unpause through the same
        guarded tick-end path, at most 3 times; a modal focus
        breaks the window so the next tick's dialog advance owns
        it. A new critical watcher event (invasion/hostile)
        breaks early for siege responsiveness, as do loop-pause,
        an in-flight task (it owns the flag), fort-ended, and
        stop. Every window journals one ``advance_window`` row
        with the measured advance and the exit reason, so a
        frozen fort is diagnosable from the journal alone.
        Never raises.
        """
        cfg = self.config
        interval = max(0.0, float(cfg.planner_interval))
        target = int(cfg.advance_target_ticks)
        if getattr(self, "_siege_unsealed", False):
            # Siege responsiveness: decide again after ~150
            # ticks so alert -> citizens inside -> lock lands
            # before hostiles cross the map (see __init__).
            interval = min(interval, 5.0)
            target = min(target, 150) if target > 0 else target
        # Wall safety cap only — never below the interval, so a
        # config with advance_max_seconds < planner_interval
        # keeps its old worst-case window length.
        cap = max(interval, float(cfg.advance_max_seconds))
        poll = max(0.1, float(cfg.advance_poll_seconds))
        started = time.monotonic()
        stats: dict[str, Any] = {
            "target_ticks": target, "advanced": None,
            "wall_s": 0.0, "reason": "interval",
            "interval_s": interval,
            "reunpauses": 0, "start_tick": None, "end_tick": None,
        }

        def _finish(reason: str) -> dict[str, Any]:
            stats["reason"] = reason
            stats["wall_s"] = round(time.monotonic() - started, 1)
            if stats["start_tick"] is not None \
                    and stats["end_tick"] is not None:
                stats["advanced"] = \
                    stats["end_tick"] - stats["start_tick"]
            # No journal row for a plain interval while the loop
            # is paused: that wait repeats every planner_interval
            # indefinitely and would spam the journal with a
            # non-event. Every window that owned the clock (or
            # tried to) journals its measured advance.
            if not (reason == "interval" and self._loop_paused):
                try:
                    self.journal.log_event(
                        "advance_window",
                        json.dumps(stats, sort_keys=True),
                        tick=(stats["end_tick"] % 403200
                              if stats["end_tick"] is not None
                              else None))
                except Exception:  # noqa: BLE001 - advisory
                    pass
            print(f"dfh advance: {stats['advanced']} ticks in "
                  f"{stats['wall_s']}s ({reason}, "
                  f"reunpauses={stats['reunpauses']})",
                  flush=True)
            return stats

        # Plain-interval exits: the loop does not own the clock
        # (paused loop, task in flight, fort ended, no client,
        # target disabled) — exactly the old wait.
        if self._loop_paused or self._fort_ended \
                or self.client is None or target <= 0 \
                or getattr(self, "_task_depth", 0) > 0:
            self._stop.wait(interval)
            return _finish("interval")
        from .announcement_popup import read_game_date

        def _abs_tick() -> Optional[int]:
            date = read_game_date(self.client)
            if date is None:
                return None
            return date[0] * 403200 + date[1]

        start_tick = _abs_tick()
        if start_tick is None:
            self._stop.wait(interval)
            return _finish("unreadable")
        stats["start_tick"] = start_tick
        stats["end_tick"] = start_tick
        # Only extend past the interval when the game is actually
        # running at window start; a paused/modal game is the
        # next tick's dialog/LP-17 work, and extending here would
        # spin ticks against it. The tick-end unpause already ran
        # (or deliberately did not); one watchdog re-unpause is
        # allowed below if the flag flips mid-window.
        try:
            if get_paused(self.client):
                self._stop.wait(interval)
                stats["end_tick"] = _abs_tick() or start_tick
                return _finish("paused_at_start")
        except Exception:  # noqa: BLE001 - old behaviour
            self._stop.wait(interval)
            return _finish("unreadable")
        events_at_start = len(self._recent_events)
        last_tick = start_tick
        last_advance_at = started
        while True:
            elapsed = time.monotonic() - started
            advanced = last_tick - start_tick
            if advanced >= target:
                return _finish("target")
            if elapsed >= cap:
                return _finish(
                    "cap" if advanced > 0 else "stalled_cap")
            if self._stop.wait(min(poll, max(0.0, cap - elapsed))):
                return _finish("stop")
            if self._loop_paused or self._fort_ended:
                return _finish("loop_paused")
            if getattr(self, "_task_depth", 0) > 0:
                return _finish("task")
            # Critical watcher event since window start: decide
            # now (siege/shelter), do not ride out the window.
            for event in self._recent_events[events_at_start:]:
                if isinstance(event, dict) \
                        and event.get("severity") == "critical":
                    stats["end_tick"] = _abs_tick() or last_tick
                    return _finish("critical_event")
            tick = _abs_tick()
            if tick is None:
                continue
            if tick < start_tick:
                stats["end_tick"] = tick
                return _finish("rewind")
            if tick > last_tick:
                last_tick = tick
                last_advance_at = time.monotonic()
            stats["end_tick"] = last_tick
            try:
                paused = get_paused(self.client)
            except Exception:  # noqa: BLE001 - keep waiting
                paused = False
            stalled = time.monotonic() - last_advance_at > 15.0
            if paused or stalled:
                # A modal freezes the tick (and usually
                # force-pauses): hand it to the next tick's
                # dialog advance instead of fighting it here.
                try:
                    from .ui import get_focus
                    focus = get_focus(
                        self.client, timeout=5.0).get("focus")
                except Exception:  # noqa: BLE001 - unknown focus
                    focus = None
                if focus is not None \
                        and focus != "dwarfmode/Default":
                    return _finish("modal")
                if paused:
                    if stats["reunpauses"] >= 3:
                        return _finish("reunpause_exhausted")
                    stats["reunpauses"] += 1
                    try:
                        self._unpause_at_tick_end()
                    except Exception as exc:  # noqa: BLE001
                        print(f"dfh advance: watchdog re-unpause "
                              f"failed: {exc}", flush=True)
                        return _finish("reunpause_failed")
                    last_advance_at = time.monotonic()
                elif stalled:
                    # Unpaused, map focus, tick not moving: FPS
                    # collapse or a held screen the focus probe
                    # cannot see. Keep the window (the game gets
                    # the CPU; a decision on a frozen state is
                    # worthless) but reset the stall clock so the
                    # focus probe runs at most every 15 s.
                    last_advance_at = time.monotonic()

    def _planner_loop(self) -> None:
        # The first tick waits one full interval after startup: a
        # fresh daemon must not fire a planner tick (which unpauses
        # the game) before a controller has had a chance to pause
        # the loop. Observed live 2026-11-27: the post-restart tick
        # ran within seconds of daemon start, unpaused DF, and the
        # game died on the unpause (Resetting-textures abort) three
        # times in a row during M1 run #12 attempts. Autonomous
        # mode is unaffected — its first tick just lands one
        # interval later.
        self._stop.wait(self.config.planner_interval)
        while not self._stop.is_set():
            try:
                self._pause_guard()
                # Snapshot-cache warming is gated in the route
                # itself (routes_observe.snapshot: while the loop
                # runs and no tick has recorded a snapshot yet,
                # the fresh path 503s) — the planner loop keeps
                # no flag for it. The 97aea38 flag this replaced
                # only covered the window after the first tick
                # started; the route-time gate covers the whole
                # pre-tick window (see
                # proof/snapshot-pre-tick-guard/PROOF.md).
                # The existing LP-17 capture/dismiss resolver is
                # available to every action wait this tick runs: a
                # fresh announcement that blocks SetPauseState(False)
                # is captured and dismissed by the same resolver the
                # tick-end unpause uses, instead of failing the
                # action's wait. Scoped here, not global — concurrent
                # HTTP task/action threads install their own.
                # Tick-collect-latency: suppress background poller
                # collects for the tick (one detector sample per
                # episode still runs; the watcher drain always
                # runs). Without this the poller lite-collected
                # every 10 s through a minutes-long paused tick,
                # queueing on DF's single RPC thread against the
                # tick's own collect/probes/actions.
                _poller = getattr(self, "poller", None)
                _suppress = getattr(
                    _poller, "set_collect_suppressed", None)
                if callable(_suppress):
                    _suppress(True)
                try:
                    with popup_resolver(
                            self._resolve_announcement_popup), \
                            pause_owner("tick"), \
                            pause_rpc_lock(self.lock):
                        self._planner_tick()
                finally:
                    if callable(_suppress):
                        _suppress(False)
            except Exception as exc:  # noqa: BLE001 - loop must not die
                # LP-20 (2026-11-29): the bare "{exc}" hid the
                # failing site — every tick died with "'NoneType'
                # object is not iterable" and no traceback, costing
                # a 40-minute hand-diagnosis to find daemon.py
                # _derive_sites. The full traceback goes in the
                # journal event (same shape as the diary's LP-15
                # diagnostic) so the next tick failure names its
                # site.
                self.journal.log_event(
                    "daemon_error",
                    f"planner tick failed: {exc}\n"
                    f"{traceback.format_exc()}")
            # H10: the tick-watch runs after every tick attempt,
            # success or failure — a hung game shows up as ticks
            # that fail early (probe timeout, failed collect), so
            # a check placed inside _planner_tick would never run
            # for exactly the case it exists to catch. This is the
            # backstop; the tick-watch thread is the primary path
            # (a tick wedged mid-body starves this call — live
            # 2026-12-03). The fire is guarded, so the two callers
            # can never double-fire one episode.
            self._tick_watch_check()
            if self._fort_ended:
                # VG-43/LP-16: the loop ended with the fort — the
                # planner thread exits instead of waking every
                # interval to skip ticks forever. The daemon
                # process stays up (HTTP + journal); stop() still
                # runs a clean shutdown.
                break
            # Advance window (tick-throughput): guarantee game
            # ticks between decisions, not just wall seconds.
            # Never raises; plain interval when the loop does not
            # own the clock.
            try:
                self._advance_window()
            except Exception as exc:  # noqa: BLE001 - loop lives
                print(f"dfh advance: window failed: {exc}",
                      flush=True)
                self._stop.wait(self.config.planner_interval)

    # -- H10 tick-watch / hang detector (alert + frozen-tick guard) ----
    def _tick_watch_note_tick(self, tick: Optional[int], *,
                              now: Optional[float] = None) -> None:
        """Record the game tick of a completed planner tick.

        Called at the tick END, after the tick-end unpause, so the
        timestamp is the last moment the game was left running at
        this tick — never the collect time (the tick body runs
        paused, and counting it would false-fire on a slow tick).
        A tick that differs from the last one seen (forward, or
        back after a reload/rewind) is an advancing tick: it
        resets the stagnation clock and re-arms the detector for
        the next episode. A tick equal to the last one, or an
        unreadable tick (None), changes nothing. A differing tick
        also disengages the frozen-tick guard (the thaw — see
        _tick_watch_check): deciding resumes on the next tick.
        Never raises.
        """
        if tick is None or isinstance(tick, bool) \
                or not isinstance(tick, int):
            return
        if tick == self._tw_last_tick:
            return
        self._tw_last_tick = tick
        self._tw_last_advance_at = (time.monotonic()
                                    if now is None else now)
        self._tw_fired = False
        if self._tw_guard_engaged \
                and tick != self._tw_guard_frozen_tick:
            frozen = self._tw_guard_frozen_tick
            self._tw_guard_engaged = False
            self._tw_guard_frozen_tick = None
            try:
                dropped = self._drop_waiting_external_decision()
                self.journal.log_event(
                    "tick_stagnant_guard_resumed",
                    f"game tick advanced {frozen} -> {tick}; "
                    "frozen-tick guard disengaged, deciding resumes"
                    + ("; dropped 1 waiting HAL decision (based on "
                       "the frozen tick)" if dropped
                       else "; no HAL decision waiting"),
                    tick=tick)
                print(f"dfh tick-watch: frozen-tick guard "
                      f"disengaged (tick {frozen} -> {tick})",
                      flush=True)
            except Exception as exc:  # noqa: BLE001 - never raises
                # The guard is already disengaged (the state
                # change above is the disengage); only the record
                # of it is lost. Never fail the tick on that.
                print(f"dfh tick-watch: guard disengage journal "
                      f"failed: {exc}", flush=True)

    def _tick_watch_check(self, *,
                          now: Optional[float] = None) -> None:
        """H10: fire one ``tick_stagnant`` event when the game tick
        has not advanced for > ``TICK_STAGNANT_AFTER_S`` while the
        gates hold (game unpaused, loop resumed, no save in
        flight), and engage the frozen-tick guard alongside it:
        while the guard is engaged the planner tick skips its
        decide+act step, so no decision is ever made on the
        frozen tick (run-review 2026-12-06 item 5). Called by the
        tick-watch thread every ``TICK_WATCH_INTERVAL_S`` and, as
        a backstop, once per planner-loop iteration after the
        planner tick — so it still runs when the tick itself
        failed early (focus probe timeout, failed collect), which
        is exactly what a hung game looks like from the daemon.
        The thread is the primary path: a tick wedged mid-body
        starves the loop call (live 2026-12-03: 12+ min wedged in
        _derive_sites RPC retries, no event despite 677 s
        stagnant), so the check must not depend on the tick it
        watches.

        The stagnation clock only runs while the gates hold: a
        paused game, a paused loop, or a save in flight refreshes
        the clock instead of counting toward it, so none of those
        can ever fire the event. A pause flag that cannot be read
        (dead RPC, lock held by another thread) falls back to the
        last successful read, and to "do not fire" when no read
        has ever succeeded. The pause read never blocks on the RPC
        lock — it tries it, and on contention uses the cached
        value. Never raises: a detector failure must not kill the
        planner loop.
        """
        try:
            now = time.monotonic() if now is None else now
            if self._loop_paused:
                # A paused loop is a deliberate hold, not a hang:
                # the clock does not run while it lasts.
                self._tw_last_advance_at = now
                return
            if self._tw_save_in_flight:
                # A save freezes the tick legitimately; the clock
                # does not run while one is in flight.
                self._tw_last_advance_at = now
                return
            if self._tw_last_tick is None:
                # No tick ever observed (startup, backfill, map
                # load): nothing to compare against, never a stall.
                return
            paused = self._tw_last_paused
            paused_live = False
            if self.client is not None:
                if self.lock.acquire(blocking=False):
                    try:
                        paused = get_paused(self.client)
                        self._tw_last_paused = paused
                        self._tw_last_paused_at = now
                        paused_live = True
                    except Exception:  # noqa: BLE001 - stale value
                        pass
                    finally:
                        self.lock.release()
            if paused is None:
                # Pause state unknown: fail closed, never fire.
                return
            if paused:
                # A paused game legitimately does not advance: the
                # clock does not run while it lasts.
                self._tw_last_advance_at = now
                return
            stagnant = now - self._tw_last_advance_at
            if stagnant <= TICK_STAGNANT_AFTER_S:
                return
            if paused_live:
                pause_note = "pause flag read live: unpaused"
            else:
                # Dead RPC / contended lock: the flag is the last
                # known value, and the event says so — a dead RPC
                # with no tick advancing is itself the hang signal,
                # but the evidence must not overclaim a live read.
                age = int(now - self._tw_last_paused_at)
                pause_note = ("pause flag unreadable; last known "
                              f"unpaused (read {age}s ago)")
            with self._tw_lock:
                if self._tw_fired:
                    return
                self._tw_fired = True
            self.journal.log_event(
                "tick_stagnant",
                f"game tick {self._tw_last_tick} has not advanced "
                f"for {int(stagnant)}s ({pause_note}; loop resumed, "
                "no save in flight) — alert only: DF was NOT killed "
                "and the game was NOT paused; the frozen-tick guard "
                "engages alongside this alert (H10)",
                tick=self._tw_last_tick)
            print(f"dfh tick-watch: tick {self._tw_last_tick} "
                  f"stagnant {int(stagnant)}s (alert only)",
                  flush=True)
            self._engage_frozen_tick_guard(stagnant, now)
        except Exception as exc:  # noqa: BLE001 - detector never kills loop
            print(f"dfh tick-watch: check failed: {exc}", flush=True)

    def _engage_frozen_tick_guard(self, stagnant: float,
                                  now: float) -> None:
        """Engage the frozen-tick guard for the current episode.

        Called from _tick_watch_check the once per episode it
        fires, under the same gates and the same threshold
        (``TICK_STAGNANT_AFTER_S``) as the alert, so the two can
        never drift apart. While engaged, _planner_tick skips
        its decide+act step — no rule, model, or HAL decision is
        made on the frozen tick — while the tick itself keeps
        running its probe/dialog/collect/unpause cycle, so a
        stalled screen can still clear and the thaw is observed.
        A waiting HAL decision is dropped here (and again on
        thaw): it was based on the frozen tick and must never be
        consumed. Never raises: a guard failure must not kill
        the planner loop or the watch thread.
        """
        if self._tw_guard_engaged:
            return
        try:
            self._tw_guard_engaged = True
            self._tw_guard_frozen_tick = self._tw_last_tick
            self._tw_guard_engaged_at = now
            dropped = self._drop_waiting_external_decision()
            self.journal.log_event(
                "tick_stagnant_guard",
                f"game tick {self._tw_last_tick} has not advanced "
                f"for {int(stagnant)}s — frozen-tick guard "
                "engaged: no decisions will be made until the "
                "tick advances (the planner tick still runs its "
                "probe/dialog/collect so a stalled screen can "
                "clear); DF was NOT killed and the save was NOT "
                "touched"
                + ("; dropped 1 waiting HAL decision (based on "
                   "the frozen tick)" if dropped
                   else "; no HAL decision waiting"),
                tick=self._tw_last_tick)
            print(f"dfh tick-watch: frozen-tick guard engaged at "
                  f"tick {self._tw_last_tick} "
                  f"(stagnant {int(stagnant)}s)", flush=True)
        except Exception as exc:  # noqa: BLE001 - guard never kills loop
            print(f"dfh tick-watch: guard engage failed: {exc}",
                  flush=True)

    def _drop_waiting_external_decision(self) -> bool:
        """Drop the waiting HAL decision, if any; True when one
        was dropped. The daemon's external decider always reads
        the module-level inbox (see _model_decider — it
        constructs ExternalDecider with the default inbox, and
        the POST route writes the same one), so clearing it is
        clearing the daemon's inbox. Never raises: the guard
        paths that call this must not die on it."""
        try:
            from .decision_llm import EXTERNAL_DECIDER_INBOX
            return EXTERNAL_DECIDER_INBOX.clear()
        except Exception:  # noqa: BLE001 - never kill the guard
            return False

    def tick_watch_status(self) -> dict[str, Any]:
        """H10: the cached tick-watch state for ``/v1/health``.

        Read-only and RPC-free by construction — the health
        handler must never make an RPC read or block on the RPC
        lock, so it reports this snapshot, not a fresh probe.
        ``tick_stagnant`` is live state (stagnant right now under
        the gates), not just "the event fired": it clears the
        moment a tick completes, the game pauses, the loop pauses,
        or a save starts. ``stagnant_seconds`` is None until the
        first tick has been observed. ``guard_engaged`` is the
        frozen-tick guard (engaged with the alert, disengaged on
        the first tick that completes on a different game tick);
        ``guard_frozen_tick`` is the tick it engaged on and
        ``guard_engaged_seconds`` how long it has held, both
        None while it is disengaged.
        """
        now = time.monotonic()
        if self._tw_last_tick is None:
            return {"tick_stagnant": False, "stagnant_seconds": None,
                    "last_tick": None, "guard_engaged": False,
                    "guard_frozen_tick": None,
                    "guard_engaged_seconds": None}
        stagnant = now - self._tw_last_advance_at
        currently = (
            not self._loop_paused
            and not self._tw_save_in_flight
            and self._tw_last_paused is False
            and stagnant > TICK_STAGNANT_AFTER_S)
        return {"tick_stagnant": currently,
                "stagnant_seconds": int(stagnant),
                "last_tick": self._tw_last_tick,
                "guard_engaged": self._tw_guard_engaged,
                "guard_frozen_tick": self._tw_guard_frozen_tick,
                "guard_engaged_seconds": (
                    int(now - self._tw_guard_engaged_at)
                    if self._tw_guard_engaged else None)}

    def _tick_watch_loop(self, interval: float = TICK_WATCH_INTERVAL_S
                         ) -> None:
        """H10: the tick-watch's own thread.

        The check must not depend on the planner tick it watches:
        live 2026-12-03 a planner tick wedged in _derive_sites RPC
        retries for 12+ min while the game was frozen, and the
        planner-loop check never ran, so no event fired despite
        677 s of stagnation by the health endpoint's own count.
        This thread checks every ``interval`` whatever the planner
        thread is doing (wedged tick, dead RPC, slow collect).
        Never raises: the check itself never raises, and the loop
        must not die on it.
        """
        while not self._stop.is_set():
            self._tick_watch_check()
            self._stop.wait(interval)

    def _reflection_synthesize_fn(self) -> Any:
        """The model transport for reflection synthesis, or
        None: only under the llm decider with the config flag
        on. Rule/external reflection stays deterministic and
        provider-free."""
        if self.config.decider != "llm" \
                or not self.config.reflection_model_synthesis:
            return None
        from .decision_llm import synthesize_text
        return synthesize_text

    def _reflection_loop(self) -> None:
        """R2-28 reflection on its own thread: periodic,
        importance-triggered, never on the planner tick. A
        pass that is not due writes nothing; a run journals
        reflection_run; an error journals once per distinct
        message and the loop keeps going."""
        from .reflection import reflect
        while not self._stop.is_set():
            self._stop.wait(self.config.reflection_interval_s)
            if self._stop.is_set():
                break
            try:
                result = reflect(
                    self.state_dir,
                    threshold=self.config.reflection_threshold,
                    synthesize_fn=self._reflection_synthesize_fn())
            except Exception as exc:  # noqa: BLE001 - journal, retry
                message = f"{type(exc).__name__}: {exc}"
                if message != self._reflection_last_error:
                    self._reflection_last_error = message
                    try:
                        self.journal.log_event(
                            "reflection_error", message)
                    except Exception:  # noqa: BLE001
                        pass
                continue
            self._reflection_last_error = None
            if result.get("ran"):
                try:
                    self.journal.log_event(
                        "reflection_run",
                        f"run {result['run']} importance "
                        f"{result['importance']} lessons "
                        f"{len(result['lessons'])} "
                        f"(+{len(result['lessons_added'])} new, "
                        f"{len(result['lessons_updated'])} updated; "
                        f"capture minted "
                        f"{result.get('capture', {}).get('minted')} "
                        f"promoted "
                        f"{result.get('capture', {}).get('promoted')}; "
                        f"synthesis "
                        f"{(result.get('synthesis') or {}).get('method')}"
                        + (f" model_error="
                           f"{result['synthesis']['model_error']}"
                           if (result.get('synthesis') or {})
                           .get('model_error') else "")
                        + ")")
                except Exception:  # noqa: BLE001
                    pass

    def _dialog_prev_tick(self, focus: Any) -> Optional[int]:
        """The stored dialog-tick baseline for this focus, or None.

        VG-36c: the baseline is usable only when it was read for
        the SAME focus (a tick read under another screen says
        nothing about this one — a new modal is a first sighting)
        and only while fresh (<= _DIALOG_TICK_MAX_AGE_S — the
        immediately-previous planner tick). Anything else reads
        as no baseline, and the advance then assumes blocked.
        A malformed stored value (never written by this code, but
        the attribute is plain state) degrades to None, never a
        guessed tick.
        """
        if not isinstance(focus, str) or not focus:
            return None
        if self._dialog_tick_focus != focus:
            return None
        value = self._dialog_tick_value
        if isinstance(value, bool) or not isinstance(value, int):
            return None
        if value < 0:
            return None
        if (time.monotonic() - self._dialog_tick_at
                > _DIALOG_TICK_MAX_AGE_S):
            return None
        return value

    def _store_dialog_tick(self, focus: Any, tick: Any) -> None:
        """Store the tick an advance read, as the next tick's
        baseline (VG-36c). A malformed tick (None, a non-int, a
        negative) stores nothing — the baseline keeps its previous
        value, and the next sighting is a first sighting when
        there is none. Never raises.
        """
        if not isinstance(focus, str) or not focus:
            return
        if isinstance(tick, bool) or not isinstance(tick, int):
            return
        if tick < 0:
            return
        self._dialog_tick_focus = focus
        self._dialog_tick_value = tick
        self._dialog_tick_at = time.monotonic()

    def _clear_dialog_tick(self) -> None:
        """Drop the dialog-tick baseline (VG-36c): the game is on
        a playable screen, so the next modal is a first sighting
        even if it carries the same focus string as an old one."""
        self._dialog_tick_focus = None
        self._dialog_tick_value = None
        self._dialog_tick_at = 0.0

    def _repair_itemdef_jobs(self) -> bool:
        """Scan/repair bare itemdef jobs+orders; True when clean.

        Runs at start() (before poller/planner threads) and from
        the tick-end unpause gate while pending (fort loaded after
        start, or a fort change). Clean means the scan ran and
        left nothing unrepairable; repairs/removals are journaled
        with job/order ids. Anything else — helper failure,
        malformed report, unrepairable job — journals loudly,
        pauses the loop in memory only (never persisted: a
        restart must re-scan, not inherit a silent hold), and
        returns False so no caller unpauses. A scan of a fort
        with nothing loaded (0 jobs, 0 orders) does NOT clear
        pending: the fort may load later carrying the poison.
        Never raises.
        """
        if self.client is None:
            return False
        try:
            with self.lock:
                report = repair_itemdef_jobs(self.client)
        except Exception as exc:  # noqa: BLE001 - fail closed
            self._loop_paused = True
            self.journal.log_event(
                "itemdef_repair_failed",
                f"itemdef job repair could not run ({exc}); loop "
                f"paused, game left paused — a bare garment/"
                f"weapon job would abort DF on unpause")
            print(f"dfh itemdef repair failed: {exc}; loop paused",
                  flush=True)
            return False
        repaired = report.get("repaired") or []
        removed = report.get("removed_orders") or []
        unrepairable = report.get("unrepairable") or []
        if repaired or removed:
            self.journal.log_event(
                "itemdef_jobs_repaired",
                f"repaired {len(repaired)} bare itemdef "
                f"job(s)/order(s) "
                f"{[(e.get('kind'), e.get('id'), e.get('job_type')) for e in repaired]}; "
                f"removed {len(removed)} bare MakeWeapon order(s) "
                f"{[e.get('id') for e in removed]}")
        if unrepairable:
            self._loop_paused = True
            self.journal.log_event(
                "itemdef_jobs_unrepairable",
                f"{len(unrepairable)} bare itemdef job(s)/order(s) "
                f"cannot be repaired "
                f"{[(e.get('kind'), e.get('id'), e.get('job_type'), e.get('reason')) for e in unrepairable]}; "
                f"loop paused, game left paused — unpausing would "
                f"abort DF rendering the job name")
            print("dfh itemdef repair: unrepairable bare jobs; "
                  "loop paused", flush=True)
            return False
        if not report.get("scanned_jobs") \
                and not report.get("scanned_orders"):
            # Nothing loaded to scan: stay pending, but do not
            # pause the loop — a daemon started on the title
            # screen is legitimate; the tick-end gate re-scans
            # once a fort (with jobs/orders) is there. A fort
            # with literally zero jobs and zero orders also lands
            # here and simply re-scans each tick-end: one cheap
            # Lua walk, and it can never unpause unproven.
            return True
        self._itemdef_repair_pending = False
        return True

    def _repair_workshop_jobs(self) -> bool:
        """Scan/repair VG-21 poisoned building queues; True clean.

        Runs at start(), at the planner-tick gate, and at the
        tick-end unpause gate while pending (fort loaded after
        start, or a fort change). Unlike the itemdef repair this
        never pauses the loop and never blocks unpause: a
        poisoned queue stalls one workshop, it does not crash
        DF, so a failed scan journals loudly and stays pending
        for the next gate. Removals journal with building/job
        ids. A scan with nothing loaded (0 buildings) does NOT
        clear pending. Never raises.
        """
        if self.client is None:
            return False
        try:
            with self.lock:
                report = repair_workshop_jobs(self.client)
        except Exception as exc:  # noqa: BLE001 - journal, retry
            # Journal once per distinct failure: the gate retries
            # every tick while pending, and a down RPC must not
            # spam the journal at tick rate.
            sig = f"failed:{exc}"
            if getattr(self, "_workshop_repair_sig", None) != sig:
                self._workshop_repair_sig = sig
                self.journal.log_event(
                    "workshop_repair_failed",
                    f"workshop job repair could not run ({exc}); "
                    f"a VG-21 poisoned queue may still block its "
                    f"workshop, retrying at the next gate")
                print(f"dfh workshop repair failed: {exc}",
                      flush=True)
            return False
        removed = report.get("removed") or []
        unrepairable = report.get("unrepairable") or []
        if removed:
            self.journal.log_event(
                "workshop_jobs_repaired",
                f"removed {len(removed)} unclaimable head "
                f"job(s) blocking building queues (VG-21) "
                f"{[(e.get('building_id'), e.get('job_id'), e.get('job_type')) for e in removed]}")
        if unrepairable:
            sig = "unrepairable:" + ",".join(
                str(e.get("job_id")) for e in unrepairable)
            if getattr(self, "_workshop_repair_sig", None) != sig:
                self._workshop_repair_sig = sig
                self.journal.log_event(
                    "workshop_jobs_unrepairable",
                    f"{len(unrepairable)} poisoned building job(s) "
                    f"claimed, left untouched (VG-21) "
                    f"{[(e.get('building_id'), e.get('job_id'), e.get('job_type'), e.get('reason')) for e in unrepairable]}; "
                    f"retrying at the next gate")
            return False
        self._workshop_repair_sig = None
        if not report.get("scanned_buildings"):
            # Nothing loaded to scan: stay pending, do not
            # claim clean (same rule as the itemdef scan).
            return True
        self._workshop_repair_pending = False
        return True

    def _unpause_at_tick_end(self) -> None:
        """Leave the game running between planner ticks.

        Extracted verbatim from the _planner_tick tail (VG-36c —
        the dismiss-pending path needs the same unpause): actions
        re-pause the game after their waits, so without this the
        fort would sit paused for the whole planner interval. A
        tick that started before the loop was paused must NOT
        unpause the game at the end. A refused unpause may be an
        in-dwarfmode announcement popup (LP-17): at threshold it
        is captured then dismissed; unless the resolve clears it
        the exception still propagates to the loop's daemon_error
        log, exactly as the inline tail did.

        Callers own the safety decision: a held tick reaches
        this tail too, by design (the threat hold journals and
        decides, it never skips the tail — the 2026-12-02 S1
        freeze was the old early return skipping it); the
        dismiss-pending caller unpauses without a fresh threat
        read — as the old in-dismiss unpause did — because the
        tick was skipped before the collect that would have
        read one.

        VG-46: the unpause passes ``send_space=False`` (VG-42
        shape). A force-pause textviewer is exactly where
        SetPauseState(False) is known not to stick, and this runs
        after the advance returns — while a textviewer can still
        be held or a fresh announcement can have arrived — so the
        default would send Space into the modal before the LP-17
        refused-unpause path can count/capture it. A flag that
        does not stick fails loudly here instead, and the LP-17
        detector sees a clean refusal. The known post-reload
        flake was first seen at two stuck unpauses in a row, but
        a later live observation was three in a row (live fort,
        2026-12-01), so it is NOT bounded at two: three
        consecutive counted failures on this path can be the
        flake, and the counter cannot tell a flake from a
        force-pause by count alone. (Space-fallback firings
        inside an action's set_paused never reach this counter
        at all — only refusals on this path are counted.)

        VG-46 Space retry (2026-12-03): the post-reload flake
        recurred three times (S3 stand-up, S2 stand-up, VM
        recovery 2026-12-03 ~12:00 UTC, daemon_events row 577)
        with the reports section COMPLETELY EMPTY — no popup
        exists for LP-17 to capture, so the detector could only
        count failures while the game stayed paused. On a refused
        unpause this path now retries ONCE per tick with a Space
        (``set_paused(False, send_space=True)`` — the proven live
        recovery, one Space + one re-set), but ONLY when the
        focus is dwarfmode/Default AND no live announcement popup
        can be up: either the reports section provably holds no
        announcement, or its newest announcement is provably
        STALE — older than the current game clock by more than
        STALE_ANNOUNCEMENT_MIN_AGE_TICKS (a live popup freezes
        the clock at its firing tick, so a stale newest entry
        proves no popup is up for it or for any older entry; see
        ``newest_announcement_is_stale``). A fresh newest
        announcement, a malformed or failed reports read, an
        unreadable game clock, or a non-map focus blocks the
        retry. At most VG46_MAX_SPACE_RETRIES consecutive failed
        Space retries per episode (reset on any unpause that
        sticks); past that the tick fails loudly as before. A
        retry that succeeds resets the LP-17 counter, so a
        recovered flake leaves no counted failures behind.

        VG-46 planner path (2026-12-04): the retry decision is
        logged either way — one ``dfh vg46`` line in the daemon
        log AND one ``vg46_guard`` journal event, carrying the
        guard inputs at decision time (focus, reports empty or
        newest age, clock, retry budget) — so a blocked guard
        never again declines silently. And a block whose reason
        is a FRESH newest announcement routes into the LP-17
        capture/dismiss path AT ONCE, not only at the counter
        threshold: the guard positively identified a live-popup
        candidate, which the post-reload flake (empty/stale
        reports) never is, so a real popup on its first tick is
        captured and dismissed and the tick recovers instead of
        failing loudly with the counter still at 1. Other blocks
        (non-map focus, failed reads, unreadable clock, spent
        budget) keep the old shape: counted, resolved only at
        threshold, loud failure otherwise.

        Race closed 2026-12-06: the early check above is not
        enough. ``set_loop_paused(True)`` sets the flag BEFORE it
        takes ``self.lock`` to pause the game, so a tick that read
        the flag false can still be waiting for the lock while the
        pause request pauses the game; the tick then takes the
        lock and unpauses it, and the paused loop never runs again
        to put it back (the 2026-12-05 scratch fort ran unpaused
        for ~40 minutes after exactly this interleaving). The flag
        is therefore re-read INSIDE the lock: if the pause request
        won the lock first, this read sees the flag set and leaves
        the game alone; if the tick won it first, the pause
        request's own pause runs after and wins. Either order ends
        paused.
        """
        if self._loop_paused:
            return
        with self.lock:
            # The authoritative check: the pause request sets the
            # flag before it waits for this lock (see the docstring
            # race note), so a pause that landed between the early
            # check and here is visible now.
            if self._loop_paused:
                return
            if self._task_depth > 0:
                # Pause-state ownership (daemon-poller-unpause):
                # a task is in flight, and its waits own the
                # pause flag while they run (their
                # _wait_for_paused re-pauses after every
                # burst). Unpausing here would land inside a
                # task's set_paused write -> verify window
                # and fail it as "wanted True, got False"
                # (live 2026-12-06, farm task). The task's
                # own wait restores its entry pause state
                # when it ends, so the game is not left
                # paused by this skip; the next tick-end
                # unpause runs normally.
                print("dfh planner: tick-end unpause skipped "
                      f"({self._task_depth} task(s) in flight; "
                      "the task owns the pause flag)",
                      flush=True)
                return
            if getattr(self, "_itemdef_repair_pending", False):
                # Never unpause into a fort whose itemdef jobs
                # have not been proven clean this fort-load: a
                # bare garment/weapon job aborts DF ~8 s after
                # unpause (2026-12-08). The scan repairs what it
                # can; unrepairable/unverifiable keeps the game
                # paused and pauses the loop.
                if not self._repair_itemdef_jobs():
                    return
            if getattr(self, "_workshop_repair_pending", False):
                # VG-21 scan before unpause (fort loaded after
                # start); non-blocking either way.
                self._repair_workshop_jobs()
            if get_paused(self.client):
                try:
                    set_paused(self.client, False, send_space=False)
                except Exception:
                    # VG-46: the post-reload flake has no popup to
                    # capture (reports empty), so LP-17 alone can
                    # never clear it. Retry once with Space when
                    # the guard proves no modal can be up; the
                    # decision (fired / blocked + which input
                    # blocked it) is logged to the daemon log and
                    # the journal either way, so the next
                    # occurrence is diagnosable from the record
                    # alone (live 2026-12-04: a blocked guard left
                    # no trace of why).
                    outcome = self._vg46_space_retry()
                    if outcome.get("fired"):
                        self._log_vg46_guard(outcome, fired=True)
                        self._popup_detector.note_unpause_success()
                        self._vg46_space_retries = 0
                        return
                    self._log_vg46_guard(outcome, fired=False)
                    # LP-17: a refused unpause may be an
                    # in-dwarfmode announcement popup (force-pause;
                    # focus stays dwarfmode/Default, so
                    # dialogs.advance never sees it). Count it; at
                    # threshold, capture then dismiss. A
                    # guard-blocked FRESH announcement is the same
                    # shape on its first tick — the guard
                    # positively identified a live-popup candidate,
                    # which the post-reload flake (empty/stale
                    # reports) never is — so the resolve is
                    # attempted at once instead of waiting for two
                    # more loud failures (live 2026-12-04, tick
                    # 218906: a fresh mood-claim announcement
                    # blocked the retry and the tick failed with
                    # the counter still at 1). Unless the resolve
                    # clears the popup the exception still
                    # propagates to the loop's daemon_error log.
                    tripped = self._popup_detector.note_unpause_failure()
                    if tripped or outcome.get("blocked") \
                            == "fresh-announcement":
                        if self._resolve_announcement_popup():
                            return
                    raise
                self._popup_detector.note_unpause_success()
                self._vg46_space_retries = 0

    def _vg46_space_retry(self) -> dict[str, Any]:
        """VG-46: one bounded Space retry of the tick-end unpause.

        Returns an outcome dict, never raises: the caller falls
        through to the LP-17 count and the loud raise on any
        failure, so a genuinely stuck flag still fails loudly —
        but the DECISION is now visible (see
        :meth:`_log_vg46_guard`), where the old boolean return
        left a blocked guard silent and the next occurrence
        undiagnosable (live 2026-12-04, tick 218906: the retry
        declined and nothing in the log or the journal said why).

        Keys: ``fired`` (True only when the retry was attempted
        AND the flag now sticks False), ``retry_failed`` (a Space
        was sent but still did not stick — spends one unit of
        the per-episode budget), ``blocked`` (the reason no Space
        was sent, or None: ``no-client``,
        ``budget-spent`` (``_vg46_space_retries`` reached
        ``VG46_MAX_SPACE_RETRIES``), ``focus-read-failed``,
        ``focus`` (not dwarfmode/Default), ``reports-read-failed``,
        ``clock-unreadable``, ``newest-unreadable`` (a
        text-bearing newest announcement with no usable
        year/time), ``fresh-announcement`` (the newest
        announcement is fresh — age at most
        ``STALE_ANNOUNCEMENT_MIN_AGE_TICKS`` — so a popup may
        be up for it)), and the guard inputs at decision time:
        ``focus``, ``reports_empty``, ``newest_age`` (ticks, or
        None), ``now`` (the ``(year, year_tick)`` clock read, or
        None), ``retries`` (budget spent before this call).

        The budget counts only Space retries that were actually
        attempted and failed; a blocked guard costs no budget.
        The clock is read fresh here (``_read_game_date``) rather
        than taken from the poller's last_state, which may predate
        a reload to an older save and so overstate the age.
        """
        outcome: dict[str, Any] = {
            "fired": False, "blocked": None, "retry_failed": False,
            "focus": None, "reports_empty": None, "newest_age": None,
            "now": None, "retries": self._vg46_space_retries,
        }
        if self.client is None:
            outcome["blocked"] = "no-client"
            return outcome
        if self._vg46_space_retries >= VG46_MAX_SPACE_RETRIES:
            outcome["blocked"] = "budget-spent"
            return outcome
        # The decision itself is ONE guard shared with the action
        # wait's burst unpause (announcement_popup.space_recovery_guard,
        # 2026-12-05): focus, the reports log and the clock in one
        # place, so the two callers cannot drift apart. The budget
        # and the logging stay here, where the per-episode record
        # lives. ``read_clock`` is passed so this module's patch
        # point (_read_game_date) still governs the read.
        guard = space_recovery_guard(self.client,
                                     read_clock=_read_game_date)
        outcome["focus"] = guard.get("focus")
        outcome["reports_empty"] = guard.get("reports_empty")
        outcome["newest_age"] = guard.get("newest_age")
        outcome["now"] = guard.get("now")
        if not guard.get("allowed"):
            outcome["blocked"] = guard.get("blocked") or "blocked"
            return outcome
        try:
            set_paused(self.client, False, send_space=True)
        except Exception:  # noqa: BLE001 - the retry did not stick:
            # spend one unit of the per-episode budget, then let
            # the caller count the failure and raise loudly.
            self._vg46_space_retries += 1
            outcome["retry_failed"] = True
            return outcome
        outcome["fired"] = True
        return outcome

    def _vg46_guard_detail(self, outcome: dict[str, Any], *,
                           fired: bool) -> str:
        """One-line record of a VG-46 Space-retry decision.

        The same text goes to the daemon log (print) and the
        journal (``vg46_guard`` event) — a guard that declines
        silently is itself part of the bug (live 2026-12-04:
        the refusal at tick 218906 left no trace of which input
        blocked it). Carries every guard input at decision
        time: the focus, whether the reports log was empty, the
        newest announcement's age, the game clock, and the retry
        budget spent. ``now`` renders as ``year/year_tick``;
        unknown inputs render as ``unknown`` rather than a
        guessed value.
        """
        focus = outcome.get("focus")
        focus_s = focus if isinstance(focus, str) and focus \
            else "unknown"
        now = outcome.get("now")
        if isinstance(now, tuple) and len(now) == 2 \
                and isinstance(now[0], int) \
                and isinstance(now[1], int):
            clock_s = f"{now[0]}/{now[1]}"
        else:
            clock_s = "unknown"
        retries = outcome.get("retries")
        budget_s = (f"{retries}/{VG46_MAX_SPACE_RETRIES}"
                    if isinstance(retries, int) else "unknown")
        if outcome.get("reports_empty") is True:
            reports_s = "reports empty"
        elif outcome.get("reports_empty") is False:
            age = outcome.get("newest_age")
            if isinstance(age, int):
                reports_s = f"newest age {age} ticks"
            else:
                reports_s = "newest unreadable"
        else:
            reports_s = "reports unknown"
        if fired:
            verb = ("Space retry fired and cleared it "
                    "(no live popup)")
        elif outcome.get("retry_failed"):
            # A Space WAS sent and still did not stick: not a
            # block, a spent unit of the retry budget.
            verb = "Space retry fired but did not stick"
        else:
            verb = (f"Space retry blocked: "
                    f"{outcome.get('blocked') or 'unknown'}")
        return (f"{verb} ({reports_s}; clock {clock_s}; "
                f"focus {focus_s}; retries {budget_s})")

    def _log_vg46_guard(self, outcome: dict[str, Any], *,
                        fired: bool) -> None:
        """Print + journal one VG-46 Space-retry decision.

        Best-effort on the journal half: a journal failure must
        never mask the pause refusal the tick is already failing
        on — the print still lands in the daemon log.
        """
        detail = self._vg46_guard_detail(outcome, fired=fired)
        print(f"dfh vg46: {detail}", flush=True)
        try:
            # Gate fix-up: the journal tick column is the ABSOLUTE
            # game tick everywhere else — now[1] is the within-year
            # tick (0-403199), not the absolute tick, so journaling
            # it would mislabel every vg46_guard row.
            from .clock import absolute_tick
            now = outcome.get("now")
            tick = (absolute_tick(now[0], now[1])
                    if isinstance(now, tuple) and len(now) == 2
                    and isinstance(now[0], int)
                    and isinstance(now[1], int) else None)
            self.journal.log_event("vg46_guard", detail, tick=tick)
        except Exception as exc:  # noqa: BLE001 - log already has it
            print(f"dfh vg46: journal write failed: {exc}",
                  flush=True)

    def _planner_tick(self) -> None:
        if self._fort_ended:
            return
        if self._loop_paused or self.poller is None \
                or self.planner is None or self.client is None:
            print("dfh planner: tick skipped (loop paused or not "
                  "ready)", flush=True)
            return
        # Focus first, before any world-state read: a full collect
        # during map load crashed DF twice (2026-11-26, double-free
        # abort at "Resetting textures"). The probe reads GUI state
        # only; the collect below runs only once a fort is loaded.
        from .ui import fort_loaded, fort_loaded_world, get_focus
        try:
            probe = get_focus(self.client, timeout=10.0)
            focus = probe.get("focus") if probe.get("ok") else None
        except Exception as exc:  # noqa: BLE001 - retry next tick
            print(f"dfh planner: focus probe failed: {exc}", flush=True)
            return
        # VG-36c: flag-per-tick trace, BEFORE any dialog handling
        # or collect — the 2026-11-30 crashes hit at the start of
        # a tick, during dialogs.advance, so a trace that ran
        # after the collect would miss the flag value at the
        # crash. Logging-only: a failed read never fails the tick.
        # The game tick comes from the poller's last state (one
        # tick stale at most); None when the poller has none yet.
        try:
            from .clock import absolute_tick_from_state
            _last = (self.poller.last_state
                     if self.poller is not None else None)
            _game_tick = absolute_tick_from_state(_last)
        except Exception:  # noqa: BLE001 - tick unknown, trace anyway
            _game_tick = None
        # VG-43/LP-16: the save-dir baseline BEFORE this tick's
        # trace, so a present -> absent world.sav transition is
        # visible below. No second watcher: this reads the same
        # baseline the VG-36c trace maintains.
        save_before = self._vg36c_save_baseline
        self._vg36c_trace_tick(_game_tick)
        save_after = self._vg36c_save_baseline
        # VG-43/LP-16 signal 1 — world_sav_absent: world.sav was
        # present and is now absent, witnessed by the trace in
        # this tick. The save is gone, so the fort is gone (fall
        # 17: world.sav mtime -> absent right after the
        # export_region screen). Fires on any focus, before the
        # no-fort branch — it needs no death, no focus, and no
        # dialog. A reload never trips it: while DF is down the
        # focus probe above fails and the tick returns before
        # the trace, and while a save loads world.sav is present.
        if (save_before is not None
                and save_before[0] is not None
                and save_after is not None
                and save_after[0] is None):
            self._handle_fort_ended(
                "world_sav_absent", focus, _game_tick)
            print("dfh planner: tick skipped (fort ended; "
                  "world.sav absent)", flush=True)
            return
        # VG-50: a DFHack menu focus is not evidence of no fort —
        # the focus lies (live 2026-12-01: dfhack/lua/hotkeys/menu
        # read as "no fort" for ~8 min while the world was loaded,
        # GAMETYPE=0, 95 units). Probe the world: a loaded world
        # in dwarf mode IS a loaded fort, whatever the focus says.
        # Only for dfhack/lua/* foci: title/loadgame/movieplayer
        # genuinely mean no fort, and world-state reads during map
        # load crashed DF twice (2026-11-26). A failed probe
        # (None) is unknown, not "loaded" — the tick still skips
        # below, with the stall journaled.
        loaded = fort_loaded(focus)
        if not loaded and isinstance(focus, str) \
                and focus.startswith("dfhack/lua/"):
            world = fort_loaded_world(self.client)
            if world is True:
                loaded = True
            else:
                self._journal_menu_stalled(
                    focus,
                    f"menu focus {focus!r} with no fort by focus; "
                    f"world probe: "
                    f"{'not loaded' if world is False else 'failed'}; "
                    f"tick skipped")
        if not loaded:
            # VG-43/LP-16 signal 3 — title_no_fort: the title
            # screen with world.sav absent. A title screen
            # alone is NOT a fall — a reload passes through
            # title with the save present on disk, and a daemon
            # started before any fort sits on title legitimately
            # — so the signal needs world.sav absent AND
            # (a fort seen loaded this run, or dated backups
            # remaining as evidence a fort existed). A fresh
            # title with no save and no backups still just
            # skips, as before.
            if (focus == "title" and save_after is not None
                    and save_after[0] is None
                    and (self._fort_seen_loaded
                         or save_after[1])):
                self._handle_fort_ended(
                    "title_no_fort", focus, _game_tick)
            print(f"dfh planner: tick skipped (no fort loaded; "
                  f"focus {focus!r})", flush=True)
            return
        # A fort is loaded: record it for the title signal (a
        # title screen later this run is a fall, not a load).
        self._fort_seen_loaded = True
        if getattr(self, "_itemdef_repair_pending", False):
            # Before collect/dialogs/actions: any of them can
            # unpause (waits, restores), and a bare itemdef job
            # aborts DF ~8 s after unpause (2026-12-08). Repair
            # first; unrepairable/unverifiable skips the tick
            # with the loop paused (see _repair_itemdef_jobs).
            if not self._repair_itemdef_jobs():
                print("dfh planner: tick skipped (itemdef job "
                      "repair not clean; game left paused)",
                      flush=True)
                return
        if getattr(self, "_workshop_repair_pending", False):
            # VG-21: heal a poisoned workshop queue before
            # collect/actions queue behind its unclaimable head.
            # Never blocks the tick (see _repair_workshop_jobs).
            self._repair_workshop_jobs()
        # A modal dialog freezes the tick even when the pause flag is
        # clear (verified live: the outpost liaison meeting left the
        # fort at tick 225920 for 20+ minutes while the planner kept
        # ticking). Handle it PROGRAMMATICALLY (dialogs.advance):
        # dfhack.screen.dismiss marks the screen for removal, no
        # keystrokes. Mikey rejected the keystroke path (2026-11-26)
        # and flagging dialogs as a limitation — the programmatic
        # route is the only dismissal. A modal outside the allowlist
        # (game-committing or unknown) is named and logged as
        # dialog_blocked, never dismissed. Acting through a dialog
        # fails or, worse, drives the wrong menu, so the tick is
        # skipped either way.
        if focus != "dwarfmode/Default":
            # VG-36d kill-switch (diagnostic): with dialog_advance
            # off, the tick never calls dialogs.advance — the
            # blocking screen stays up, the clock stays blocked,
            # and the tick is skipped. Journaled once per focus
            # (the same _last_dialog_focus dedup as the refusal
            # path below). The loop, poller, watcher, and
            # quicksave path are untouched; the supervisor still
            # restarts DF on a crash. A stalled fort that does not
            # crash is the signal — re-enable afterwards.
            if not self.config.dialog_advance:
                if focus != getattr(self, "_last_dialog_focus", None):
                    self._last_dialog_focus = focus
                    self.journal.log_event(
                        "dialog_blocked",
                        "dialog advance disabled by config; game on "
                        f"blocking focus {focus!r}; tick skipped")
                    print(f"dfh planner: dialog advance disabled "
                          f"by config; game on blocking focus "
                          f"{focus!r}; tick skipped", flush=True)
                    # VG-50: a held menu is a stall too — the
                    # kill-switch journals dialog_blocked, and
                    # the menu gets its own distinct row.
                    if isinstance(focus, str) and focus.startswith(
                            "dfhack/lua/"):
                        self._journal_menu_stalled(
                            focus,
                            f"menu focus {focus!r}; dialog advance "
                            f"disabled by config; tick skipped")
                    # VG-43: the held dialog's text is captured
                    # here — the LP-17 capture in dismiss_current
                    # never runs while the kill-switch holds the
                    # screen, and the text is gone once a human
                    # dismisses it. Read-only; a non-textviewer
                    # focus journals the reason, not text.
                    self._capture_held_dialog(focus)
                    # VG-43/LP-16 signal 2 — export_region: the
                    # game-over modal, held, not dismissed. The
                    # fort has fallen whether or not the screen
                    # is dismissed, so the loop stops now instead
                    # of skipping ticks on a dead fort.
                    if isinstance(focus, str) and focus.startswith(
                            "export_region"):
                        self._handle_fort_ended(
                            "export_region", focus, _game_tick)
                return
            from . import dialogs
            # VG-36d: snapshot the set_paused Space-fallback
            # counter so the failure path can report how many
            # fired during this advance.
            try:
                _fallback_before = space_fallback_count()
            except Exception:  # noqa: BLE001 - omit the count
                _fallback_before = None
            # VG-51: identify a textviewer BEFORE the advance
            # engages it. The advance's tick read dies when DF is
            # already exiting, and the LP-17 capture inside
            # dismiss_current then never runs — the text is lost.
            # A game-over screen (static end3 page) goes through
            # the existing advance/dismiss path; a positively
            # identified report popup is left held ONLY when a
            # VALID baseline proves the poller tick moved with it
            # up. The capture is read-only (no dismiss, no pause,
            # no keys); a failed capture falls through to the
            # existing path. A stale _game_tick (None) also falls
            # through — the old behaviour — never to a stall.
            # VG-51 follow-up: the gate's decision is journaled
            # (dialog_gate_decision, once per distinct decision)
            # BEFORE the advance can die on it — instance 12 left
            # no capture row and no engage reason, so the engage
            # was unknowable. A failed capture is never silent
            # again. The ignore now requires a positively
            # identified report (dialogs.is_report_textviewer):
            # an ok-but-content-free capture is unidentified and
            # engages. First sightings engage too: the dialog-tick
            # baseline ages out (seconds) long before a real
            # planner tick finishes (minutes), so every S2 sighting
            # on 2026-12-06 read baseline=none; treating that as
            # "advancing" held a world-freezing textviewer at tick
            # 222241 for ~30 minutes. Only a valid baseline the
            # poller tick moved past is observed advancement; the
            # gate no longer gives a one-tick grace on no evidence.
            _ignore_textviewer = False
            _held_capture: Optional[dict] = None
            if isinstance(focus, str) and focus.startswith("textviewer"):
                _capture_error: Optional[BaseException] = None
                try:
                    _held_capture = dialogs.capture_held_textviewer(
                        self.client, focus)
                except Exception as exc:  # noqa: BLE001 - engage as before
                    _held_capture = None
                    _capture_error = exc
                _gate_baseline = self._dialog_prev_tick(focus)
                _gate_decision, _gate_reason = (
                    dialogs.textviewer_gate_decision(
                        _held_capture, _capture_error, _game_tick,
                        _gate_baseline))
                _ignore_textviewer = _gate_decision == "ignore"
                if self._journal_gate_decision(
                        focus, _gate_decision, _gate_reason):
                    print(f"dfh planner: report textviewer gate: "
                          f"{_gate_decision} — {_gate_reason}",
                          flush=True)
            try:
                # R2-5: pass the at-depot caravan (from the
                # poller's last collect) so a refused trade screen
                # is named with its state, not just its focus.
                # Trading: pass the depot + leader state from the
                # trading cache (one tick stale at most) so a
                # liaison meeting is surfaced to the agent when the
                # fort has a depot, instead of auto-ended.
                # VG-36c: pass the tick baseline for this focus
                # (None on a first sighting — the advance then
                # assumes blocked). The advance never unpauses.
                trading_cache = self._trading_cache or {}
                if _ignore_textviewer:
                    # VG-51: a report popup, clock advancing —
                    # do NOT engage it. The synthetic result
                    # carries the capture and the poller tick so
                    # the branch below journals it once and falls
                    # through to the full collect instead of
                    # returning (the game advances with it up).
                    res = {"ok": True, "cleared": [],
                           "blocked_by": None,
                           "reason": ("report textviewer held; "
                                      "clock advancing with it up"),
                           "game_over": False,
                           "ignored_textviewer": True,
                           "textviewer": _held_capture,
                           "tick": _game_tick}
                else:
                    res = dialogs.advance(
                        self.client, max_rounds=3,
                        prev_tick=self._dialog_prev_tick(focus),
                        caravan=self._at_depot_caravan(),
                        has_depot=bool(trading_cache.get("depot")),
                        leader_available=bool(
                            trading_cache.get("leader_available")))
                # VG-36c: store the tick this advance read as the
                # next tick's baseline (same focus only — the
                # helper enforces that on read). For an ignored
                # report popup the tick is the poller tick the
                # gate verified against. A failure above leaves
                # the old baseline in place.
                self._store_dialog_tick(focus, res.get("tick"))
            except Exception as exc:  # noqa: BLE001 - retry next tick
                # VG-36b: the focus probe's value is the only clue
                # to which screen DF was on when the advance died
                # (2026-11-30: DF died twice at the START of a
                # planner tick, during this advance, and the
                # unlogged focus left the crash unnamed). VG-36d
                # adds the failing inner step (the advance raises
                # AdvanceStepError carrying it) and samples
                # autosave_request + the save dir AT the failure
                # point — best effort, never raising — so the next
                # crash journals whether the save came through the
                # flag at the moment of death. A false flag means
                # the RPC server was still alive at the failure
                # point; unknown means DF was already dead. The
                # tick is still skipped and retried next tick.
                try:
                    _flag = self._vg36c_read_flag()
                    _mtime, _backups = self._vg36c_snapshot_save_dir()
                except Exception:  # noqa: BLE001 - unknown, not fatal
                    _flag, _mtime = None, None
                try:
                    _fallbacks = (
                        space_fallback_count() - _fallback_before
                        if isinstance(_fallback_before, int) else None)
                except Exception:  # noqa: BLE001 - omit the count
                    _fallbacks = None
                detail = format_dialog_advance_failure(
                    focus, exc, _flag, _mtime,
                    space_fallbacks=_fallbacks,
                    game_tick=_game_tick,
                    last_report=self._last_bus_report_text(),
                    entry_paused=dialogs.paused_read_entry_paused(exc))
                print(f"dfh planner: dialog advance failed: {detail}",
                      flush=True)
                self.journal.log_event("dialog_advance_failed", detail)
                return
            for audit in res.get("cleared") or []:
                # VG-14: the journal line carries the captured
                # textviewer content (title/page/text) when the
                # dismissed screen was one — journal_detail
                # degrades to the plain dismiss line otherwise.
                self.journal.log_event(
                    "dialog_dismissed",
                    dialogs.journal_detail(audit))
                print(f"dfh planner: dismissed {audit.get('focus')} "
                      f"dialog programmatically",
                      flush=True)
            # LP-16: a cleared export_region means the fort has
            # fallen and the game-over flow was dismissed. Stop
            # the loop cleanly instead of spinning no-fort ticks
            # on the title screen. set_loop_paused persists the
            # pause (a restart starts paused too — right for a
            # fallen fort; a resurrection must resume the loop
            # explicitly) and pauses the game. Do NOT kill DF:
            # the title screen is a valid state and the
            # supervisor/reload path owns DF.
            if res.get("game_over"):
                self.journal.log_event(
                    "game_over",
                    "fort has fallen; export_region dismissed, "
                    "title screen reached; stopping the planner "
                    "loop cleanly")
                print("dfh planner: game over; stopping the loop",
                      flush=True)
                # VG-43/LP-16 signal 2 — export_region_dismissed:
                # the same fall, as the deduped fort_ended event.
                # The game_over row above is kept: fort_reload /
                # fort_watch key the resurrection off it, and it
                # is written ONLY when an export_region screen
                # was actually cleared.
                self._handle_fort_ended(
                    "export_region_dismissed", focus, _game_tick)
                return
            # VG-36c: a dismiss (or a resolved meeting) whose
            # removal is still pending. The screen is marked but
            # the game has not entered its event loop yet, so the
            # tick is still skipped (never act through a dialog)
            # — BUT the game must still be unpaused at the end of
            # this tick, or the marked screen would never be
            # removed and every tick would re-dismiss it forever.
            # The tick-end unpause is what lets the removal land;
            # the next tick verifies it.
            if res.get("dismiss_pending"):
                print(f"dfh planner: dialog advance pending: "
                      f"{res.get('reason')}; tick skipped",
                      flush=True)
                # VG-50: the tick was skipped on a menu focus —
                # journal the stall distinctly (once per focus),
                # not just the dialog_dismissed row above.
                if isinstance(focus, str) and focus.startswith(
                        "dfhack/lua/"):
                    self._journal_menu_stalled(
                        focus,
                        f"menu focus {focus!r}; dismiss pending "
                        f"({res.get('reason')}); tick skipped")
                self._unpause_at_tick_end()
                return
            if not res.get("ok"):
                blocked = res.get("blocked_by")
                # A surfaced liaison meeting is journaled once per
                # meeting (it blocks the clock until a human acts),
                # with the agreement plan from the trading cache so
                # the agent sees what to request.
                liaison = res.get("liaison")
                if liaison and blocked != self._last_liaison_focus:
                    self._last_liaison_focus = blocked
                    pres = (self._trading_cache or {}).get(
                        "agreement_presentation") or {}
                    headline = pres.get("headline")
                    opts = [o.get("option") for o in
                            pres.get("options") or []
                            if isinstance(o, dict) and o.get("option")]
                    if headline:
                        agr_text = (f"agreement: {headline}; "
                                    "options: " + ", ".join(opts))
                    else:
                        agr_text = ("agreement: no plan presented "
                                    "(the buy list is not computed)")
                    # R2-31: stamp the journal row with the
                    # year-local tick + year (the diary's day
                    # filter); unstamped, the meeting could
                    # never land in any day's observations.
                    self.journal.log_event(
                        "liaison_meeting",
                        f"{liaison.get('summary')}; {agr_text}",
                        tick=(_game_tick % TICKS_PER_YEAR
                              if isinstance(_game_tick, int)
                              and not isinstance(_game_tick, bool)
                              else None),
                        year=(_game_tick // TICKS_PER_YEAR
                              if isinstance(_game_tick, int)
                              and not isinstance(_game_tick, bool)
                              else None))
                    print(f"dfh planner: liaison meeting surfaced: "
                          f"{liaison.get('summary')}",
                          flush=True)
                if blocked != getattr(self, "_last_dialog_focus", None):
                    self._last_dialog_focus = blocked
                    detail = (f"game on blocking focus {blocked!r}; "
                              f"{res.get('reason')}; tick skipped")
                    # R2-5: a refused trade screen is named with
                    # its state in the journal, not just its focus.
                    trade_state = res.get("trade_state")
                    if trade_state:
                        detail += f"; trade: {trade_state}"
                    self.journal.log_event("dialog_blocked", detail)
                    print(f"dfh planner: blocking focus {blocked!r}; "
                          f"{res.get('reason')}", flush=True)
                    # VG-50: a refused/failed menu dismiss is a
                    # stall too — the distinct row names the menu.
                    if isinstance(blocked, str) and blocked.startswith(
                            "dfhack/lua/"):
                        self._journal_menu_stalled(
                            blocked,
                            f"menu focus {blocked!r}; "
                            f"{res.get('reason')}; tick skipped")
                # VG-43/LP-16 signal 2 — export_region, dismiss
                # failed: the fort has fallen whether or not the
                # dismiss took (a failed dismiss is a stuck modal,
                # not a live fort), so the loop stops instead of
                # retrying the dismiss on a dead fort forever.
                # No game_over row here: that row means an
                # export_region screen was actually cleared, and
                # the resurrection watcher keys off it — a stuck
                # screen needs a human, not a restart.
                if isinstance(blocked, str) and blocked.startswith(
                        "export_region"):
                    self._handle_fort_ended(
                        "export_region", blocked, _game_tick)
            # VG-51: a report textviewer the planner ignored does
            # NOT end the tick — the game advances with it up, so
            # the tick falls through to the full collect below.
            # The capture is journaled once per focus (the held
            # text is the evidence the advance would otherwise
            # lose). Any other outcome returns as before.
            if res.get("ignored_textviewer"):
                if self._last_ignored_textviewer_focus != focus:
                    self._last_ignored_textviewer_focus = focus
                    self.journal.log_event(
                        "dialog_text_captured",
                        dialogs.textviewer_capture_detail(
                            res.get("textviewer")))
                print(f"dfh planner: report textviewer held "
                      f"({focus!r}); clock advancing with it up; "
                      f"tick continues", flush=True)
            else:
                self._last_ignored_textviewer_focus = None
                return
        else:
            # VG-36c: playable screen — drop the tick baseline so
            # the next modal is a first sighting even if it
            # carries the same focus string as an old one.
            self._clear_dialog_tick()
            # VG-50: back on a playable screen — a later menu
            # stall journals again (the dedup resets here).
            self._last_menu_stalled_focus = None
            self._last_ignored_textviewer_focus = None
            # VG-51 follow-up: the gate-decision dedup resets
            # here too, so a new popup episode journals fresh.
            self._last_gate_decision_key = None
            # Box popup (artifact BOX): the box lives under
            # dwarfmode/Default and does not refuse unpause, so
            # neither dialogs.advance nor LP-17 can see it — the
            # game runs on behind the box and the daemon ticks
            # happily underneath it (live 2026-12-04: an artifact
            # box sat up ~2 h while decisions kept landing). Check
            # once per tick, before the full collect; a stuck box
            # journals dialog_blocked (deduped) and the tick
            # CONTINUES — the box never blocks the clock or the
            # daemon's actions, so it must never skip decisions.
            # Never raises: a failed check leaves the box for the
            # next tick, it never kills this one.
            try:
                self._check_box_popup()
            except Exception as exc:  # noqa: BLE001 - best-effort
                print(f"dfh planner: box popup check failed: {exc}",
                      flush=True)
        # No blocking screen: a surfaced liaison meeting is gone
        # (resolved by a human), so the next one journals again.
        self._last_liaison_focus = None
        # The planner decides from a FULL state. The poller's
        # last_state is a lite snapshot (fast sections only: no
        # buildings, no stocks, no items most polls) — deciding from
        # it hallucinates drink 0 / no workshops and re-orders a
        # still on an occupied tile every tick. A full collect costs
        # ~3s per 30s tick; that is the correct price.
        # Read safety (world-model design §8): no world-state read
        # while the game is running. Pause (verified) BEFORE the full
        # collect and stay paused through the whole tick — decide and
        # act happen while paused (the actions re-pause after their
        # own bursts). The game is unpaused only at the end of the
        # tick, below. A refused read (pause unverifiable) skips the
        # tick; the outcome is unknown, never read while running.
        # R2-8 tick timing: the end-to-end tick clock starts here,
        # at the full collect, and ends at the "tick done" print
        # below (after goals + quicksave). The guards above are
        # not timed — a skipped tick prints no duration.
        tick_start = time.monotonic()
        # Tick-collect-latency phase stamps (journaled as
        # tick_timing at the tick-done print): collect /
        # pre_snapshot (flood, trading, mood/thread/stairwell
        # probes, dig/gather warm-up) / snapshot / derive
        # (sites, diagnose, gather, farm) / planner (model +
        # actions) / tail (goals, quicksave). The journal had
        # model_call_timing but nothing splitting the other
        # ~350 s of a fort-341 tick.
        _phase: dict[str, Any] = {}
        _phase_at = tick_start
        # Per-probe split of pre_snapshot (and the derive-phase
        # dig/gather derivations): nested probes accumulate
        # into this dict via _record_probe_ms; it journals
        # inside tick_timing as probe_ms (additive).
        _probe_ms: dict[str, int] = {}
        _phase["probe_ms"] = _probe_ms

        def _stamp(name: str) -> None:
            nonlocal _phase_at
            now = time.monotonic()
            _phase[name] = round((now - _phase_at) * 1000)
            _phase_at = now

        try:
            with self.lock:
                from .read_safety import ReadRefused, paused_read
                try:
                    state = paused_read(
                        self.client,
                        lambda: observe.collect(self.client),
                        restore=False)
                except ReadRefused as exc:
                    print(f"dfh planner: read refused: {exc}",
                          flush=True)
                    return
        except Exception as exc:  # noqa: BLE001 - poll again next tick
            print(f"dfh planner: full collect failed: {exc}",
                  flush=True)
            return
        _stamp("collect_ms")
        self._journal_collect_timing(state)
        if not state.get("status"):
            print(f"dfh planner: tick skipped (no status section); "
                  f"errors={state.get('errors')}",
                  flush=True)
            return
        # Install the sink only once the tick is committed (a
        # refused/failed collect journals no tick_timing, and a
        # stale sink must not absorb between-tick probes).
        self._probe_timing_sink = _probe_ms
        # R2-14 (flood wiring): slow-cadence water scan + per-tick
        # detection on the cached scan, BEFORE the snapshot so the
        # Flood section + the attention flood item carry this
        # tick's detection. Best-effort: a failure degrades to no
        # flood section, never a dead tick.
        try:
            self._probe_timed(
                "flood", lambda: self._detect_flood(state))
        except Exception as exc:  # noqa: BLE001 - never kill the tick
            self.journal.log_event(
                "flood_error", f"flood detection failed: {exc}")
        # H10: capture the game tick of this completed collect —
        # but do NOT note it yet. The note is timestamped at the
        # tick END (after the unpause below): the timestamp is the
        # last moment the game was left running at this tick. A
        # collect-time stamp would count the (paused) tick body
        # toward stagnation — tick 1 on scratch took 158 s paused,
        # so it would have read 139 s stagnant on a healthy fort,
        # and any tick slower than 10 min would false-fire. A tick
        # that fails before the tail notes nothing, so the clock
        # keeps running from the previous tick's end — exactly the
        # stalled case.
        _collect_tick: Optional[int] = None
        try:
            from .clock import absolute_tick_from_status
            _collect_tick = absolute_tick_from_status(
                state.get("status") or {})
        except Exception:  # noqa: BLE001 - the watch is advisory
            pass
        # LP-24: rewind check, tick half — the same check the
        # start half runs, from this tick's full collect. It runs
        # on every tick (idempotent, a no-op on a forward run)
        # so a reload the daemon survived without a restart is
        # still caught, and so a start-time deferral (DF still
        # loading at daemon start) resolves on the first tick
        # with a valid clock. It runs before any snapshot, diary,
        # or season write below, so no write in this tick can
        # land on the void future. Never kills the tick.
        try:
            self._check_rewind_from_status(state.get("status"))
        except Exception as exc:  # noqa: BLE001 - never kill the tick
            self.journal.log_event(
                "rewind_error", f"rewind check failed: {exc}")
        # Battle play-by-play (R2-30): persist spawn/tier/gone/
        # clear/fall changes from this tick's collect, after the
        # rewind check so no row lands on the void future.
        # Best-effort: a failure journals battle_error, never
        # kills the tick.
        try:
            self._observe_battle(state)
        except Exception as exc:  # noqa: BLE001 - never kill the tick
            self.journal.log_event(
                "battle_error", f"battle observe failed: {exc}")
        # Trading (TRADING.md phases 1-3): the buy list, depot
        # state, caravan, broker, and liaison agreement plan, from
        # this tick's full paused collect. Computed before the
        # snapshot so the Trade section carries this tick's list.
        # A failure keeps the previous cache, never kills the tick.
        try:
            self._trading_cache = self._probe_timed(
                "trading", lambda: self._compute_trading(state))
        except Exception as exc:  # noqa: BLE001 - stale cache then
            print(f"dfh planner: trading compute failed: {exc}",
                  flush=True)
        # R2-17: when a dwarf is in a strange mood, read what they
        # claimed and demand (one Lua call, mood.lua) and attach it
        # as state["moods"] BEFORE the snapshot is recorded and the
        # planner decides — both the attention line and the planner
        # rules read it from the state. The result is also cached
        # on self._moods_cache: the HTTP snapshot route assembles
        # fresh (it never sees this tick's state), so it reuses
        # the cache to agree with the tick snapshot. A failed probe
        # is journaled and the tick continues with demands unknown
        # (never a guessed demand list, never a skipped tick); the
        # cache is cleared then, and when no mood is active, so a
        # stale demand never renders as current.
        try:
            from . import moods as _moods
            _active = _moods.detect_moods(
                (state.get("units") or {}).get("citizens") or [])
            if _active:
                _probe = self._probe_timed(
                    "mood", lambda: observe.run_mood_probe(
                        self.client,
                        unit_id=_active[0].get("dwarf_id")))
                if _probe.get("ok"):
                    state["moods"] = _probe["moods"]
                    self._moods_cache = _probe["moods"]
                else:
                    self._moods_cache = None
                    self.journal.log_event(
                        "mood_probe_error",
                        f"mood probe failed: {_probe.get('error')}")
            else:
                self._moods_cache = None
        except Exception as exc:  # noqa: BLE001 - probe is best-effort
            self._moods_cache = None
            self.journal.log_event(
                "mood_probe_error", f"mood probe raised: {exc}")
        # Textile reachability (RR3-1): how much of the stocks
        # thread/cloth headlines a dwarf can actually walk to
        # (probe_thread_reach.lua, ~0.45 s live, so every
        # planner tick). The anchor is the loom when one
        # stands, else a fort building/citizen — the reach is
        # known before a loom exists, so the loom-build rule
        # and the snapshot never read cavern webs as stock.
        # Runs BEFORE the snapshot so the Clothing section and
        # the planner both read this tick's reach, and the
        # result rides on state["stocks"] (the same dict
        # compute_clothing reads) + self._thread_reach_cache
        # (the snapshot route merges it into its fresh collect,
        # the moods-cache pattern). A failed probe leaves the
        # stocks keys absent (unknown, never a guessed count)
        # and clears the cache; the tick never dies on it.
        try:
            from . import thread_reach as _thread_reach
            _anchor = _thread_reach.anchor_position(state)
            _probe = (self._probe_timed(
                "thread_reach",
                lambda: self._measure_thread_reach_cached(
                    state, _anchor))
                if _anchor is not None else None)
            if _probe is not None:
                _thread_reach.apply_to_stocks(
                    state.get("stocks"), _probe)
                self._thread_reach_cache = _probe
            else:
                _thread_reach.mark_unknown(state.get("stocks"))
                self._thread_reach_cache = None
        except Exception as exc:  # noqa: BLE001 - never kill the tick
            from . import thread_reach as _tr_unknown
            _tr_unknown.mark_unknown(state.get("stocks"))
            self._thread_reach_cache = None
            self.journal.log_event(
                "thread_reach_error", f"thread reach probe raised: {exc}")
        # Stairwell extension (clothing-weave-reachability):
        # when the thread is stranded (reachable 0, total > 0),
        # read the entrance stairwell column and name the next
        # single-tile carve (probe_stairwell.lua), so the planner
        # rule can extend the stairwell one level per tick toward
        # the cavern floor. Runs only on the strand (no thread
        # problem, no probe) and only when the reach probe ran
        # (its levels give the read depth). Best-effort: a failed
        # probe or a missing dig site leaves state["stairwell"]
        # absent and the rule abstains, never a dead tick.
        try:
            from .actions import _run_helper as _stair_helper
            _stocks2 = state.get("stocks")
            _reach_ok = (isinstance(_stocks2, dict)
                         and _stocks2.get("thread_reachable_known") is True)
            _reach_n = (_stocks2.get("thread_reachable_units")
                        if isinstance(_stocks2, dict) else None)
            _thread_n = (_stocks2.get("thread_units")
                         if isinstance(_stocks2, dict) else None)
            _levels = (_stocks2.get("thread_reach_levels")
                       if isinstance(_stocks2, dict) else None)
            if (_reach_ok and isinstance(_reach_n, int)
                    and _reach_n == 0 and isinstance(_thread_n, int)
                    and _thread_n > 0 and isinstance(_levels, list)
                    and _levels):
                _site = self._derive_dig_site(state)
                if _site is not None and _site.get("stairs"):
                    _sx, _sy = _site["stairs"][0], _site["stairs"][1]
                    _sz = _site.get("surface_z")
                    _zs = [e.get("z") for e in _levels
                           if isinstance(e, dict)
                           and isinstance(e.get("z"), int)]
                    _zbottom = min(_zs) if _zs else _sz - 15
                    _sprobe = self._probe_timed(
                        "stairwell", lambda: _stair_helper(
                            self.client, "probe_stairwell.lua",
                            {"x": _sx, "y": _sy, "z_top": _sz,
                             "z_bottom": _zbottom}, timeout=60))
                    if isinstance(_sprobe, dict) and _sprobe.get("ok"):
                        state["stairwell"] = {
                            "column": [_sx, _sy],
                            "surface_z": _sz,
                            "bottom_z": _sprobe.get("bottom_z"),
                            "bottom_shape": _sprobe.get("bottom_shape"),
                            "next": _sprobe.get("next"),
                            "pending": bool(_sprobe.get("pending")),
                            "reason": _sprobe.get("reason"),
                        }
        except Exception as exc:  # noqa: BLE001 - never kill the tick
            self.journal.log_event(
                "stairwell_error", f"stairwell probe raised: {exc}")
        # R2-16: mandates ride the planner tick state from the
        # poller's latest slow-cadence read (the tick's own
        # collect has no mandates section — collect_mandates runs
        # on the poller). Without this the justice attention item
        # and planner rule for an expiring mandate would never
        # fire on a tick: they read state["mandates"]. Best-effort:
        # a missing/stale poller read leaves the tick without
        # mandates, never a dead tick — the poller's own mandate
        # event still fires.
        try:
            _last = self.poller.last_state \
                if self.poller is not None else None
            _mandates = _last.get("mandates") \
                if isinstance(_last, dict) else None
            if isinstance(_mandates, list):
                state["mandates"] = _mandates
        except Exception:  # noqa: BLE001 - best-effort attach
            pass
        # Cold-cache warm-up (audit #8 finding 1, dig-site
        # follow-up): _dig_site has the same tick-1 hole Gather
        # had — the snapshot is recorded before planner.tick
        # runs, so it read the previous tick's cached site and
        # the cache starts None. Derive once here, only while
        # the cache is cold, so tick 1 carries the Dig section
        # like every other tick. Later ticks keep the
        # previous-tick convention: the post-snapshot derivation
        # below refreshes the cache for the next tick's
        # snapshot. _dig_warmed_this_tick keeps the derivation
        # count unchanged — the warm-up IS this tick's
        # planner.tick derivation, not an extra one (the
        # _derive_sites call below also derives once per tick,
        # before planner.tick, exactly as before). A None
        # derivation (areas not cached yet, or the site is
        # exhausted) leaves the cache cold and the snapshot
        # renders the fail-closed line, never a guessed dig.
        _dig_warmed_this_tick = False
        if self._dig_site is None:
            self._dig_site = self._derive_dig_site(state)
            _dig_warmed_this_tick = True
        # Cold-cache warm-up (audit #8 finding 1): after a
        # daemon restart the gather cache starts None, so tick
        # 1's snapshot — recorded before planner.tick runs —
        # had no Gather line and the model guessed a box (live
        # decision 11: wrong z, picked-out). Derive once here,
        # only while the cache is cold, so tick 1 carries the
        # line like every other tick. Later ticks keep the
        # previous-tick convention: the post-snapshot derivation
        # below refreshes the cache for the next tick's
        # snapshot. _gather_warmed_this_tick keeps the
        # derivation to one probe set per tick — the warm-up IS
        # this tick's derivation, not an extra one. A None
        # derivation (no unmarked brewable shrubs, or a failed
        # probe) leaves the cache cold and the snapshot renders
        # no Gather line, never a guessed box.
        _gather_warmed_this_tick = False
        if self._gather_box is None \
                and not self._gather_derived_once:
            self._gather_box = self._derive_gather_box(state)
            _gather_warmed_this_tick = True
        # Milestone 5: the per-tick assembled snapshot (design §6)
        # — built from this tick's full paused collect, diffed
        # against the Store, trends + unit history sampled once per
        # in-game day, deaths recorded from UNIT_DEATH events. The
        # snapshot is the observation record the agent decides from;
        # its token count is logged so the budget is visible. The
        # returned text is the model decider's prompt input (LLM
        # live play, step 2) — the decider never re-assembles.
        _stamp("pre_snapshot_ms")
        snapshot_text = self._record_snapshot(state)
        _stamp("snapshot_ms")
        # Threat hold (2026-12-02, S1 freeze): a hostile within
        # 5 tiles of a citizen journals threat_hold and the tick
        # stays paused through decide — but the hold NEVER skips
        # decide or the end-of-tick unpause. The old early return
        # froze the game: paused, the hostile never moved away,
        # the hold re-fired every tick (66 cycles, ~1h at tick
        # 336780, no decisions since 673). The live unpause
        # experiment proved the game recovers when it runs
        # (hostiles 3 -> 72/60 tiles in one ~30s burst, decide
        # resumed at 674). Decide-while-held is safe: the model
        # thinks while paused, actions drive the clock in bursts
        # exactly as on a normal tick, and the next tick
        # re-evaluates the distance — so a held tick ends
        # unpaused like any other tick, below.
        summary = state_summary(state)
        hostiles = summary["hostiles"]
        self._siege_unsealed = _siege_unsealed(state, hostiles)
        held = False
        if hostiles:
            from .planner import _nearest_hostile_distance
            dist = _nearest_hostile_distance(summary)
            if dist is not None and dist <= 5:
                held = True
                self._threat_hold_streak += 1
                with self.lock:
                    if not get_paused(self.client):
                        set_paused(self.client, True)
                self.journal.log_event(
                    "threat_hold",
                    f"hostile {dist} tiles from a citizen; held "
                    f"paused through decide "
                    f"(hold {self._threat_hold_streak} in a row)",
                    tick=summary["tick"])
        if not held:
            self._threat_hold_streak = 0
        # The tick stays paused through decide and act (read safety):
        # _manager_present reads noble assignments and planner.tick
        # runs verified actions, and both must see the game paused.
        # The old code unpaused here so the planner "had anything to
        # do", but the actions drive the clock themselves in bursts
        # (actions._wait_for_paused), and unpausing before the noble
        # probe read assignments while the game ticked. The game is
        # unpaused only at the end of the tick, below.
        manager = self._manager_present()
        broker = self._broker_present()
        # Animal routes (rule 2b3): probe the herd once per tick,
        # before sites (the pasture-site derivation reads the
        # fresh herd) and before planner.tick. A failure is
        # journaled inside and reads as no animal route.
        _animals = self._derive_animals(state)
        _fishing = self._derive_fishing(state, summary)
        sites = self._derive_sites(state)
        # Cache the derived sites for the snapshot route: the
        # snapshot (server._snapshot) cannot trigger a scan, but the
        # M1 model needs a concrete free site coordinate when the
        # suggestion tells it to build a still. The snapshot reads
        # this cache (freshness-checked there); the build probe
        # re-verifies the site at build time, so a stale entry is
        # handled by the fix hint, not a bad build.
        self._sites_cache = sites
        # _sites_cache_at is stamped by _derive_sites at
        # derivation time and deliberately NOT refreshed here:
        # on a cross-tick cache hit the stamp must keep showing
        # the derivation's true age to the snapshot route.
        # R2-3: diagnose suspended/stuck jobs from this tick's full
        # paused collect, before the planner decides (see
        # _diagnose_suspended_jobs). The bus-event window goes
        # with it (VG-35b): a job_cancelled naming a Construct
        # Building job is the signal that a vanished suspended
        # construction was cancelled, and it may have arrived on
        # an earlier tick than the job's disappearance.
        self._diagnose_suspended_jobs(state,
                                      list(self._recent_events))
        # R2-13: trap maintenance sweep from the same collect (see
        # _sweep_traps). buildings.lua now emits trap_type, but
        # not loaded / jammed / contents / prisoner, so
        # arming_state still returns "unknown" and the sweep
        # journals nothing — the unknown list is the read-back
        # gap, not a trap problem.
        self._sweep_traps(state)
        # LP-13: trends for the trend rules (same numbers the
        # snapshot's attention items see — one helper, one source),
        # the ghost name for the slab route (first cached ghost),
        # the engraved-slab count from the journal (items_by_type
        # SLAB cannot tell blank from engraved), and a verified
        # 1x1 furniture site for the memorial (first free bed
        # site — a slab is 1x1 furniture like a bed). All
        # best-effort: a failure degrades to no trend rule / no
        # slab step this tick, never a dead tick.
        try:
            from .assembler import trends_dict
            from .clock import absolute_tick_from_status
            _trends = trends_dict(
                self.store,
                absolute_tick_from_status(state.get("status") or {}),
                state.get("stocks"))
        except Exception:  # noqa: BLE001 - no trends is "no rule"
            _trends = {}
        _ghost_name = None
        for _g in self._ghosts_cache:
            if isinstance(_g, dict) and _g.get("name"):
                _ghost_name = _g["name"]
                break
        _engraved = 0
        try:
            import sqlite3 as _sqlite3
            _con = _sqlite3.connect(
                f"file:{self.state_dir / 'journal.db'}?mode=ro",
                uri=True, timeout=5.0)
            try:
                _row = _con.execute(
                    "SELECT COUNT(*) FROM decisions WHERE "
                    "goal_key = 'slab:engrave' AND ok = 1").fetchone()
                _engraved = _row[0] if _row else 0
            finally:
                _con.close()
        except Exception:  # noqa: BLE001 - 0 is "engrave again"
            _engraved = 0
        _slab_site = None
        try:
            from .planner import _site_occupied
            _bed_sites = (sites or {}).get("bed_sites") or []
            for _cand in _bed_sites:
                if not _site_occupied(state.get("buildings") or [],
                                      tuple(_cand)):
                    _slab_site = tuple(_cand)
                    break
        except Exception:  # noqa: BLE001 - no site is "no place"
            _slab_site = None
        _from = self._placement_cache.get("from") \
            if self._placement_cache else None
        # VG-35b: the resume gate for game-suspended
        # constructions (rule 1e3) — one probe_site call per
        # suspended construction, from a sane citizen to the
        # workshop's footprint; skipped entirely when none is
        # suspended. The set reaches planner.tick as
        # suspended_reachable; an empty set means no resume
        # fires this tick, and the block is still logged.
        suspended_reachable = \
            self._suspended_construction_reachable(state)
        # Gather-box guidance: cache this tick's derived box
        # for the NEXT tick's snapshot (the snapshot is recorded
        # before planner.tick runs) and pass the same value to
        # the rule engine — one derivation, both consumers. A
        # None derivation overwrites the cache, so a box whose
        # shrubs are all marked/jobbed is never suggested again.
        # Skipped when the cold-cache warm-up above already
        # derived this tick: the warm-up IS the derivation.
        if not _gather_warmed_this_tick:
            self._gather_box = self._derive_gather_box(state)
        # Wood supply: the chop box, derived only below the
        # wood floor (the derivation itself gates on the stock
        # read, so a wood-rich tick pays no probe).
        try:
            self._chop_box = self._derive_chop_box(state)
        except Exception:  # noqa: BLE001 - held, never dead tick
            self._chop_box = None
        # The same derivation's field count, stamped on this
        # tick's state so a brew failing later in the tick names
        # the real ungathered number in its fix (diagnose_failure
        # reads state["gather_brewable_unmarked"]): the state
        # dict flows to act() via planner.tick, so the fix sees
        # the fresh count, not the snapshot's one-tick-old one.
        state["gather_brewable_unmarked"] = \
            self._gather_brewable_unmarked
        # R3-P2-2: the deaths the planner's death rule (2d)
        # reads — the Store's diagnosed deaths plus the
        # Journal's durable refutations (death_backfill's
        # tolerant reader: a journal without the rows reads as
        # no refutations, never a raise). Best-effort: a failure
        # degrades to no death rule this tick, never a dead tick.
        try:
            _deaths = self.store.deaths()
        except Exception:  # noqa: BLE001 - no deaths is "no rule"
            _deaths = []
        try:
            _refuted_deaths = journal_refuted_deaths(self.journal)
        except Exception:  # noqa: BLE001 - no refutations is "no rule"
            _refuted_deaths = {}
        # Military seal readiness (R2-10): the seal half of
        # readiness, derived from the buildings collect (a Door
        # with forbidden False is a door the seal can lock).
        # Best-effort: a failure degrades to no readiness, so
        # the threat block holds paused instead of sealing —
        # never a dead tick.
        try:
            from .military import readiness_from_state
            _readiness = readiness_from_state(state)
        except Exception:  # noqa: BLE001 - no seal is "hold"
            _readiness = None
        # R2-11: hospital summary from this tick's full collect —
        # triage, staffing, hospital presence (exact now that
        # buildings.lua emits zone_kind), supplies — and the one
        # next step survival.hospital_next_step returns (zone
        # first, then staffing, then supplies; surgery is never
        # auto-queued upstream). Best-effort: a failure degrades
        # to no hospital step this tick, never a dead tick. The
        # zone site comes from the placement cache's verified 5x5
        # zone sites (set by _derive_sites above), falling back
        # to an underground search one level below the surface
        # (_find_hospital_zone_site) — a built-up fort has no
        # free surface 5x5. A labor step gets the recommended
        # dwarf resolved to a unit id by _resolve_hospital_step. The brief is journaled only
        # when it changes (see _hospital_brief): the journal
        # carries the change, not a per-tick repeat.
        _hospital_step = None
        _hospital_zone_site = None
        try:
            from .hospital import hospital_summary
            from .survival import (hospital_next_step,
                                   wounded_citizens)
            _hsummary = hospital_summary(state)
            _hstep = hospital_next_step(
                wounded_citizens(
                    (state.get("units") or {}).get("citizens")),
                _hsummary)
            if _hstep is not None:
                _hospital_step = _resolve_hospital_step(
                    _hstep, _hsummary, state)
                if _hstep.get("action") == "create_zone":
                    # (a) a verified surface site from the
                    # placement cache, fresh this tick; (b) the
                    # cached underground site; (c) a fresh
                    # underground search (see
                    # _find_hospital_zone_site) — a built-up
                    # fort has no free surface 5x5, and the
                    # hospital step would hold forever on (a)
                    # alone. A cached site is re-verified by
                    # create_zone itself.
                    if self._placement_cache:
                        for _zsite in (self._placement_cache.get(
                                "zone") or []):
                            _pos = _zsite.get("pos") \
                                if isinstance(_zsite, dict) else None
                            if (isinstance(_pos, (list, tuple))
                                    and len(_pos) == 3
                                    and all(isinstance(v, int)
                                            and not isinstance(v, bool)
                                            for v in _pos)):
                                _hospital_zone_site = (
                                    _pos[0], _pos[1], _pos[2], 5, 5)
                                break
                    if _hospital_zone_site is None:
                        _hospital_zone_site = self._hospital_zone_site
                    if _hospital_zone_site is None:
                        _hospital_zone_site = \
                            self._find_hospital_zone_site()
                        if _hospital_zone_site is not None:
                            self._hospital_zone_site = \
                                _hospital_zone_site
            if _hsummary.get("hospital", {}).get(
                    "hospital_present") is True:
                self._hospital_zone_site = None
            _brief = _hsummary.get("brief")
            if (isinstance(_brief, str) and _brief
                    and _brief != self._hospital_brief):
                self.journal.log_event(
                    "hospital", _brief,
                    tick=state_summary(state)["tick"])
                self._hospital_brief = _brief
        except Exception:  # noqa: BLE001 - no step is "no rule"
            _hospital_step = None
            _hospital_zone_site = None
        # The season plan for the planner's farm rule
        # (planner-farm-rule-alignment): the daemon derives it
        # once per tick (cached, see _derive_farm_plan) and
        # threads it into planner.tick, so the rule's suggestion
        # is the plan's crop — the same crop the farm task
        # plants. A derivation failure degrades to None (the
        # rule then only names the need), never a guessed crop
        # or a dead tick.
        try:
            _farm_plan = self._derive_farm_plan(state)
        except Exception as exc:  # noqa: BLE001 - plan is advisory
            self.journal.log_event(
                "farm_plan_error", f"farm plan failed: {exc}")
            _farm_plan = None
        # Frozen-tick guard (run-review 2026-12-06 item 5): while
        # the game tick has not advanced for > TICK_STAGNANT_AFTER_S
        # the loop decides nothing — not the rule engine, not the
        # model, not HAL. The tick itself still runs (probe, dialog
        # advance, collect, unpause, tick note) so a stalled screen
        # can clear and the thaw is observed; only the decide+act
        # step is skipped. The thaw tick itself still skips — the
        # guard disengages at the tick-end note, after this call —
        # and deciding resumes on the next tick. Records stay []
        # so the tail (goals, quicksave, tick-done print, post-tick
        # sample) runs exactly as on a no-decision tick.
        _stamp("derive_ms")
        if self._tw_guard_engaged:
            print(f"dfh planner: frozen-tick guard engaged "
                  f"(tick {self._tw_last_tick}) — no decisions "
                  f"this tick", flush=True)
            records = []
        else:
            records = self.planner.tick(
                state, list(self._recent_events),
                # Skipped when the cold-cache warm-up above already
                # derived this tick: the warm-up IS the derivation.
                manager=manager, broker=broker,
                dig_site=(self._dig_site if _dig_warmed_this_tick
                          else self._derive_dig_site(state)),
                sites=sites,
                gather_box=self._gather_box,
                chop_box=self._chop_box,
                placement=self._placement_cache,
                from_pos=tuple(_from) if _from else None,
                trends=_trends, readiness=_readiness,
                blocked=self._blocked_sites,
                picked_out=self._picked_out_areas,
                ghost_name=_ghost_name,
                engraved_slabs=_engraved, slab_site=_slab_site,
                depot_plan=(self._trading_cache or {}).get(
                    "depot_plan"),
                farm_plan=_farm_plan,
                suspended_reachable=suspended_reachable,
                snapshot_text=snapshot_text,
                suggestion_text=getattr(
                    self, "_tick_suggestion", None),
                deaths=_deaths, refuted_deaths=_refuted_deaths,
                hospital_step=_hospital_step,
                hospital_zone_site=_hospital_zone_site,
                fort_save_dir=self._vg36c_save_dir or "",
                animals=_animals, fishing=_fishing)
        # R2-14: a dig warning named water this tick ("aquifer rock
        # at z{z} — digging here floods the fort" / "water at z{z}
        # — digging here floods the fort") — force the water scan
        # on the next tick instead of waiting for the slow poll.
        # The warning text is the digging module's own (see
        # digging.HAZARD_CLASSES); a refusal whose reason carries
        # it is the trigger, never a guess.
        for _rec in records:
            _reason = _rec.get("result") or _rec.get("reason") or ""
            if isinstance(_reason, str) \
                    and "floods the fort" in _reason:
                self._flood_scan_due = True
                break
        _stamp("planner_ms")
        self._check_goals(state)
        self._quicksave_if_due()
        self._checkpoint_pointer_if_due()
        # R2-8 tick timing: the "tick done" line carries the
        # end-to-end tick time (collect through quicksave check)
        # and the daemon's current RSS. The print sits after
        # goals + quicksave so both are inside the timed span;
        # the unpause below is not timed. An unreadable RSS
        # degrades to "?MB", never a crash.
        _stamp("tail_ms")
        tick_ms = int((time.monotonic() - tick_start) * 1000)
        self._journal_tick_timing(
            _phase, tick_ms,
            # Year-local tick, the decisions.tick unit (not
            # _collect_tick, which is absolute for the watch).
            tick=(state.get("status") or {}).get("year_tick")
            if isinstance(state.get("status"), dict) else None,
            counts={
                "planner_ticks": self.planner.ticks,
                "decisions": len(records),
                "executed": sum(
                    1 for r in records
                    if r.get("status") == "executed"),
                "failed": sum(
                    1 for r in records
                    if r.get("status") == "failed"),
                "deferred": sum(
                    1 for r in records
                    if r.get("status") == "deferred"),
            })
        self._probe_timing_sink = None
        rss = _rss_mb()
        rss_text = f"{rss}MB" if rss is not None else "?MB"
        print(f"dfh planner: tick {self.planner.ticks} done: "
              f"{len(records)} decision(s), "
              f"{sum(1 for r in records if r.get('ok'))} ok, "
              f"game tick {state_summary(state)['tick']}, "
              f"{tick_ms}ms, rss {rss_text}",
              flush=True)
        # Decision-log step 3: regenerate decisions.html after the
        # tick's journal flush, when new decisions landed. After
        # the "tick done" print, so the render is outside the
        # timed span (the proof bar is tick_ms unchanged) and after
        # the tick's work, so a render failure can never kill it.
        self._refresh_decisions_html(state)
        # Spectator GUI phase 1: regenerate spectator.html on
        # the same post-tick, outside-the-timed-span terms — a
        # render failure can never kill the tick.
        self._refresh_spectator_html(state)
        # Post-tick detector sample (PrepareMeal job 540, S3,
        # 2026-12-03): the detector only ever sees the poller's
        # collects — one sample per planner tick — so a job a
        # tick's action creates and that completes before the next
        # tick's collect never appears in any diffed state, and M7
        # accounting counts it nowhere (PrepareMeal: 77 watcher
        # completions in year 332, 71 counted). The tick's actions
        # drive the game in bursts, so jobs can complete mid-tick;
        # the batch collect already takes a post-action sample for
        # postconditions, but it is never fed to the detector. One
        # poller pass now — drain first (so a mid-tick completion
        # is corroborated before the diff sees the job vanish),
        # then collect + diff while still paused — makes the
        # post-action world a detector sample. Only when an action
        # was attempted (a record with ok not None —
        # deferred/blocked rows have ok None and ran nothing, so
        # the world cannot have changed): a tick with no attempted
        # action would diff identical states. Cost: one lite
        # collect per action tick. Best-effort: poll_once raises
        # nothing, and a running game makes it drain-only, so a
        # failure here can never kill the tick.
        self._post_tick_sample(records)
        # Leave the game running between ticks (VG-36c: extracted
        # to _unpause_at_tick_end — the dismiss-pending path needs
        # the same unpause so a marked screen's removal lands).
        self._unpause_at_tick_end()
        # H10: note the collect's tick now, at the tick end (see
        # the capture above for why the timestamp lives here).
        self._tick_watch_note_tick(_collect_tick)

    def _journal_collect_timing(self, state: Any) -> None:
        """Journal one collect's per-section split
        (collect_timing, JSON detail — the model_call_timing
        shape). Best-effort: timing must never kill a tick, and
        a malformed state/meta journals nothing rather than a
        guessed split."""
        try:
            if not isinstance(state, dict):
                return
            meta = state.get("meta")
            if not isinstance(meta, dict):
                return
            section_ms = meta.get("section_ms")
            if not isinstance(section_ms, dict) or not section_ms:
                return
            clean = {str(k): int(v) for k, v in section_ms.items()
                     if isinstance(v, (int, float))
                     and not isinstance(v, bool)}
            if not clean:
                return
            errors = [e.get("section") for e in
                      (state.get("errors") or [])
                      if isinstance(e, dict)]
            # THR measurement pass (2026-12-12): carry the game
            # tick (event column + detail) so a collect split can
            # be joined to the decisions/snapshot of the same
            # tick — every collect_timing/tick_timing row in both
            # live journals had tick NULL, joinable only by
            # timestamp proximity. Year-local (status year_tick),
            # the same unit decisions.tick / snapshot events use;
            # the absolute tick would not join. Malformed status
            # -> None, never a guessed tick.
            status = state.get("status")
            game_tick = status.get("year_tick") \
                if isinstance(status, dict) else None
            if isinstance(game_tick, bool) \
                    or not isinstance(game_tick, int):
                game_tick = None
            self.journal.log_event(
                "collect_timing",
                json.dumps({"took_ms": meta.get("took_ms"),
                            "section_ms": clean,
                            "errors": errors,
                            "game_tick": game_tick},
                           sort_keys=True),
                tick=game_tick)
        except Exception:  # noqa: BLE001 - advisory only
            pass

    def _record_probe_ms(self, name: str, started: float) -> None:
        """Accumulate one probe's wall time into the running
        tick's probe_ms sink (no-op outside a tick). Counts ride
        along as "<name>_calls" so repeated identical probes
        per tick are visible in tick_timing. Advisory only:
        never raises into the tick."""
        try:
            sink = getattr(self, "_probe_timing_sink", None)
            if not isinstance(sink, dict):
                return
            ms = round((time.monotonic() - started) * 1000)
            sink[name] = int(sink.get(name, 0)) + max(ms, 0)
            calls = f"{name}_calls"
            sink[calls] = int(sink.get(calls, 0)) + 1
        except Exception:  # noqa: BLE001 - advisory only
            pass

    def _probe_timed(self, name: str, fn: Any) -> Any:
        """Run fn(), recording its wall time under name."""
        started = time.monotonic()
        try:
            return fn()
        finally:
            self._record_probe_ms(name, started)

    def _journal_tick_timing(self, phase: Any,
                             total_ms: int,
                             tick: Any = None,
                             counts: Any = None) -> None:
        """Journal one planner tick's phase split (tick_timing,
        JSON detail). Best-effort, like _journal_collect_timing.

        THR measurement pass (2026-12-12): ``tick`` is the game
        tick of the tick's collect and ``counts`` the planner
        tick's record counts (planner_ticks / decisions /
        executed / failed / deferred) — both journaled so the
        phase split joins to the tick's decision rows. Before
        this every tick_timing row had tick NULL and no counts,
        so planner_ms could not be attributed to a tick's
        actions except by timestamp proximity, and consecutive
        planner ticks on a frozen game tick were
        indistinguishable in the journal. Malformed tick/counts
        degrade to absent, never a guessed number."""
        try:
            if not isinstance(phase, dict) or not phase:
                return
            clean = {str(k): int(v) for k, v in phase.items()
                     if isinstance(v, (int, float))
                     and not isinstance(v, bool)}
            if not clean:
                return
            # Per-probe split (pre-snapshot-latency, additive):
            # probe_ms maps probe name -> accumulated ms this
            # tick, plus "<name>_calls" counts, so a repeated
            # identical probe is visible as calls > 1. Malformed
            # entries are dropped, never journaled as numbers.
            probes = phase.get("probe_ms")
            if isinstance(probes, dict):
                clean_probes = {
                    str(k): int(v) for k, v in probes.items()
                    if isinstance(v, (int, float))
                    and not isinstance(v, bool) and v >= 0}
                if clean_probes:
                    clean["probe_ms"] = clean_probes  # type: ignore[assignment]
            clean["total_ms"] = int(total_ms)
            game_tick = tick if isinstance(tick, int) \
                and not isinstance(tick, bool) else None
            clean["game_tick"] = game_tick  # type: ignore[assignment]
            if isinstance(counts, dict):
                for _k in ("planner_ticks", "decisions",
                           "executed", "failed", "deferred"):
                    _v = counts.get(_k)
                    if isinstance(_v, int) \
                            and not isinstance(_v, bool) and _v >= 0:
                        clean[_k] = _v
            self.journal.log_event(
                "tick_timing", json.dumps(clean, sort_keys=True),
                tick=game_tick)
        except Exception:  # noqa: BLE001 - advisory only
            pass

    def _post_tick_sample(self, records: Any) -> None:
        """One poller pass after a planner tick, while the game is
        still paused: the post-action world becomes a detector
        sample (see _planner_tick). No-op when no poller exists,
        when nothing was attempted this tick, or when the pass
        itself fails — the tick's unpause must never depend on it.
        """
        poller = getattr(self, "poller", None)
        if poller is None:
            return
        if not isinstance(records, list):
            return
        if not any(isinstance(r, dict) and r.get("ok") is not None
                   for r in records):
            return
        try:
            # force: background collects are suppressed for the
            # tick (tick-collect-latency); this explicit sample
            # is the post-action detector read and always runs.
            poller.poll_once(force=True)
        except Exception as exc:  # noqa: BLE001 - never kill the
            # tick for a post-tick sample.
            print(f"dfh planner: post-tick sample failed: {exc}",
                  flush=True)

    def _refresh_decisions_html(self, state: dict[str, Any]) -> None:
        """Regenerate decisions.html when the journal gained
        decisions since the last refresh. The change check is one
        indexed MAX(id) query, so a tick that journalled nothing
        costs ~nothing; the render itself (latest 500 rows + one
        file write) runs only when something landed. Best-effort:
        a failure is printed, never raised — the page is a view,
        not state, and the tick is already done."""
        try:
            from .decisions import (decisions_html_path,
                                    render_decisions_html)
            latest = self.journal.latest_decision_id()
            if latest == self._decisions_html_max_id:
                return
            fort = (state.get("status") or {}).get("fort_name") or ""
            render_decisions_html(self.journal,
                                  decisions_html_path(self.state_dir),
                                  fort_name=fort)
            # Recorded only after a successful render, so a failed
            # render retries on the next tick instead of being
            # skipped until a new decision lands.
            self._decisions_html_max_id = latest
        except Exception as exc:  # noqa: BLE001 - never kill the tick
            print(f"dfh planner: decisions.html refresh failed: {exc}",
                  flush=True)

    def _refresh_spectator_html(self, state: dict[str, Any]) -> None:
        """Regenerate spectator.html when a new decision or a new
        bus event landed since the last refresh. The change check
        is one indexed MAX(id) query plus a peek at the newest
        bus event's seq, so a quiet tick costs ~nothing; the
        render itself (one file write, data from the tick's
        already-collected state) runs only when something
        landed. Best-effort: a failure is printed, never raised
        — the page is a view, not state, and the tick is already
        done."""
        try:
            from .spectator import (collect_spectator_data,
                                    render_spectator_html,
                                    spectator_html_path)
            latest = self.journal.latest_decision_id()
            recent = getattr(self, "_recent_events", None) or []
            newest = recent[-1] if recent else None
            newest_seq = newest.get("seq") \
                if isinstance(newest, dict) else None
            if not isinstance(newest_seq, int):
                newest_seq = len(recent)
            key = (latest, newest_seq)
            if key == self._spectator_html_change_key:
                return
            fort = (state.get("status") or {}).get("fort_name") or ""
            data = collect_spectator_data(self, state)
            render_spectator_html(
                data, spectator_html_path(self.state_dir),
                fort_name=fort)
            # Recorded only after a successful render, so a failed
            # render retries on the next tick instead of being
            # skipped until a new decision or event lands.
            self._spectator_html_change_key = key
        except Exception as exc:  # noqa: BLE001 - never kill the tick
            print(f"dfh planner: spectator.html refresh failed: {exc}",
                  flush=True)

    def _resolve_announcement_popup(self) -> bool:
        """LP-17: capture-then-dismiss a suspected announcement popup.

        Runs only when the focus is dwarfmode/Default (the popup
        lives inside dwarfmode; any other focus belongs to
        dialogs.advance). Returns True when the popup was captured
        and dismissed and the unpause now sticks.
        """
        from . import dialogs
        from .announcement_popup import resolve_popup
        from .events import make_event
        if self.client is None:
            return False
        try:
            focus = dialogs.current_focus(self.client)
        except Exception:
            return False
        if focus != "dwarfmode/Default":
            return False
        last = self.poller.last_state if self.poller is not None else None
        status = (last or {}).get("status") or {}
        tick = status.get("year_tick")
        year = status.get("year")

        def record(rec):
            # CAPTURE-THEN-DISMISS: this runs BEFORE any Enter is
            # sent (enforced inside resolve_popup). Journal first
            # (durable, verbatim), then the bus (the observation
            # stream the LLM and the diary read).
            detail = (
                f"world announcement (tick {tick}, year "
                f"{rec.get('year')}, time {rec.get('time')}, "
                f"source {rec.get('source')}): {rec['text']}")
            self.journal.log_event(
                "world_announcement", detail,
                tick=tick if isinstance(tick, int) else None)
            if self.bus is not None:
                bus_data: dict[str, Any] = {
                    "text": rec["text"], "pos": None,
                    "announcement": True,
                    "source": "announcement-popup"}
                atype = rec.get("announcement_type")
                if isinstance(atype, str) and atype.strip():
                    bus_data["announcement_type"] = atype
                self.bus.publish(make_event(
                    "report", "notice", bus_data,
                    tick=tick if isinstance(tick, int) else None,
                    year=year if isinstance(year, int) else None,
                    dedup_key=f"report:{rec['key']}"))

        audit = resolve_popup(self.client, record,
                              detector=self._popup_detector)
        if audit.get("ok"):
            self.journal.log_event(
                "dialog_dismissed",
                f"announcement popup -> dwarfmode/Default "
                f"(attempts={audit.get('attempts')}); "
                f"text: {audit['record']['text'][:200]}")
            return True
        self.journal.log_event(
            "dialog_blocked",
            f"announcement popup stuck: {audit.get('reason')}")
        return False

    def _check_box_popup(self) -> None:
        """Box popup (artifact BOX): capture-then-dismiss the
        queued announcement box, once per planner tick.

        Runs only when the focus is dwarfmode/Default (the box
        lives inside dwarfmode; any other focus belongs to
        dialogs.advance). A tick with no box up is a single extra
        Lua read and nothing else — no journal, no keys, no
        decisions skipped. A stuck box journals ``dialog_blocked``
        (deduped by popup key, so it never spams) and the tick
        CONTINUES — the box never blocks the clock or the daemon's
        actions, so it must never skip decisions the way the
        dialog gate does. Kill-switch (``dialog_advance=false``):
        the text is captured (journal ``dialog_text_captured``,
        once per box) and the box is deliberately left up — no
        Enter is sent on that path, ever. Any exception inside
        must never kill the tick; the caller wraps this call.
        """
        from . import dialogs
        from .announcement_popup import resolve_box_popup
        from .events import make_event
        if self.client is None:
            return
        try:
            focus = dialogs.current_focus(self.client)
        except Exception:
            return
        if focus != "dwarfmode/Default":
            return
        last = self.poller.last_state if self.poller is not None else None
        status = (last or {}).get("status") or {}
        tick = status.get("year_tick")
        year = status.get("year")

        def record(rec):
            # CAPTURE-THEN-DISMISS: this runs BEFORE any Enter is
            # sent (enforced inside resolve_box_popup). Journal
            # first (durable, verbatim), then the bus (the
            # observation stream the LLM and the diary read). The
            # box popup carries the FULL text in one popups entry
            # (the poller's reports list splits the same
            # announcement into fragments), so this is the text
            # the diary needs — the poller's fragments alone did
            # not reach it (live 2026-12-04: the artifact
            # fragments evt-33106–33108 never surfaced in the
            # diary).
            detail = (
                f"world announcement (box popup, tick {tick}, "
                f"source {rec.get('source')}): {rec['text']}")
            self.journal.log_event(
                "world_announcement", detail,
                tick=tick if isinstance(tick, int) else None)
            if self.bus is not None:
                bus_data: dict[str, Any] = {
                    "text": rec["text"], "pos": None,
                    "announcement": True,
                    "source": "announcement-popup"}
                self.bus.publish(make_event(
                    "report", "notice", bus_data,
                    tick=tick if isinstance(tick, int) else None,
                    year=year if isinstance(year, int) else None,
                    dedup_key=f"boxpopup:{rec['key']}"))

        audit = resolve_box_popup(
            self.client, record, detector=self._box_detector,
            capture_only=not self.config.dialog_advance)
        if audit.get("empty"):
            # No box up: clear the blocked dedup so a later box
            # with the same text journals fresh if it sticks.
            self._last_box_blocked_key = None
            return
        if audit.get("ok"):
            if audit.get("captured_only"):
                # Kill-switch path: the text is captured, the box
                # is deliberately held. Journal the capture once
                # per box (the record itself is deduped inside
                # the detector; the audit's recorded flag says
                # whether this call recorded it).
                if audit.get("recorded"):
                    self.journal.log_event(
                        "dialog_text_captured",
                        f"box popup text (held; dialog advance "
                        f"disabled): "
                        f"{audit['record']['text'][:500]}")
                return
            self.journal.log_event(
                "dialog_dismissed",
                f"box popup -> dwarfmode/Default "
                f"(attempts={audit.get('attempts')}); "
                f"text: {audit['record']['text'][:200]}")
            print(f"dfh planner: dismissed box popup "
                  f"({audit.get('attempts')} Enter(s))", flush=True)
            self._last_box_blocked_key = None
            return
        # Failed: loud, deduped by popup key (or the reason, when
        # there is no key — a failed read has nothing to key on).
        rec = audit.get("record") or {}
        key = rec.get("key") or audit.get("reason") or "box popup"
        if key != self._last_box_blocked_key:
            self._last_box_blocked_key = key
            self.journal.log_event(
                "dialog_blocked",
                f"box popup stuck: {audit.get('reason')}")
            print(f"dfh planner: box popup stuck: "
                  f"{audit.get('reason')}", flush=True)

    # -- battle play-by-play (R2-30) --------------------------------
    def _observe_battle_safe(self, state: dict[str, Any]) -> None:
        """Poller callback (R2-30): battle observe that never
        raises into the poll; failures journal battle_error."""
        try:
            self._observe_battle(state)
        except Exception as exc:  # noqa: BLE001 - advisory
            try:
                self.journal.log_event(
                    "battle_error",
                    f"battle observe failed: {exc}")
            except Exception:  # noqa: BLE001 - journal gone
                pass

    def _observe_battle(self, state: dict[str, Any]) -> int:
        """Persist this tick's battle changes; returns rows written.

        Seeds the tracker from the journal on first observe and
        reseeds when the fort clock moves backward (rewind):
        only events at or before the current clock seed, so
        void-future hostiles never resurrect. A malformed clock
        records nothing (fail closed, like the rewind check).
        """
        from .clock import parse_clock
        clock = parse_clock(state.get("status"))
        if clock is None:
            return 0
        with self._battle_lock:
            return self._observe_battle_locked(state, clock)

    def _observe_battle_locked(
            self, state: dict[str, Any],
            clock: tuple[int, int]) -> int:
        from .military import assess_threat
        if not self._battle_seeded or (
                self._battle_last_clock is not None
                and clock < self._battle_last_clock):
            self._battle_tracker.seed(
                self.journal.battle_events(), until=clock)
            self._battle_seeded = True
        events = self._battle_tracker.observe(
            clock[0], clock[1], assess_threat(state))
        written = sum(1 for ev in events
                      if self.journal.log_battle_event(ev))
        self._battle_last_clock = clock
        return written

    # -- fortress history (docs/HISTORY.md) --------------------------
    def _season_end_values(self, state: dict[str, Any]
                           ) -> tuple[dict[str, Any], Optional[int]]:
        """Stocks + population at a season's end, from a full state
        collect (the same mapping the diary block uses for
        fresh_end). Missing values stay absent — never 0."""
        stocks = state.get("stocks") or {}
        if not isinstance(stocks, dict):
            stocks = {}
        end: dict[str, Any] = {}
        for key, field in (("drink", "drink_units"),
                           ("food", "food_units"),
                           ("wood", "wood_units")):
            val = stocks.get(field)
            if isinstance(val, int) and not isinstance(val, bool) \
                    and val >= 0:
                end[key] = val
        # Live shape (verified on scratch 2026-12-12): status
        # population is a dict {"citizens": n, ...}, never a bare
        # int — reading it as an int left every season record's
        # population end None ("population unknown") on a fort
        # with 7 citizens. The bare-int form is kept for older
        # fixtures only.
        status = state.get("status")
        pop = status.get("population") \
            if isinstance(status, dict) else None
        if isinstance(pop, dict):
            pop = pop.get("citizens")
        if isinstance(pop, bool) or not isinstance(pop, int) \
                or pop < 0:
            pop = None
        return end, pop

    def _season_dwarf_name(self, uid: int) -> Optional[str]:
        """A dwarf's name from the Store (the diary feed's pattern:
        the last unit-history sample's name), or None."""
        try:
            for sample in reversed(self.store.unit_history(uid)):
                name = sample.get("name")
                if isinstance(name, str) and name:
                    return name
        except Exception:  # noqa: BLE001 - no name, not fatal
            pass
        return None

    # Announcement types (the game's own df.announcement_type
    # names, carried on bus report events) that produce a history
    # event of their own kind. Everything else a report says is
    # either already produced by a typed bus event (caravan,
    # mood start, death, migrant arrival) or is not a history
    # kind -- mapping it again would double-record one happening.
    _SEASON_REPORT_KINDS = {
        "BIRTH_CITIZEN": "birth",
        "LIAISON_ARRIVAL": "liaison",
        "TRADE_DIPLOMAT_ARRIVAL": "liaison",
        "DIPLOMAT_ARRIVAL": "liaison",
    }

    @classmethod
    def _season_report_kind(cls, data: dict[str, Any]
                            ) -> Optional[str]:
        """The history kind a bus ``report`` event produces, or
        None. Type-first: a recognised announcement_type decides
        (BIRTH_ANIMAL is an animal birth, never a citizen birth;
        CARAVAN_ARRIVAL is the caravan event's own news). An
        untyped report (old journals) falls back to the live
        phrasings only: a citizen birth names a girl/boy (an
        animal birth names the animal), the liaison arrival
        names the outpost liaison, and a siege has no game type
        at all (enum 0-338 dumped live 2026-12-03), so its prose
        is the only report signal."""
        atype = data.get("announcement_type")
        if isinstance(atype, str) and atype.strip():
            return cls._SEASON_REPORT_KINDS.get(atype.strip())
        text = data.get("text")
        if not isinstance(text, str):
            return None
        lowered = text.lower()
        if "has given birth to a girl" in lowered \
                or "has given birth to a boy" in lowered:
            return "birth"
        if "outpost liaison" in lowered and "has arrived" in lowered:
            return "liaison"
        if "siege" in lowered:
            return "siege"
        return None

    def _season_bus_events(self, tick_start: int,
                           tick_end: int,
                           year: Optional[int] = None
                           ) -> list[dict[str, Any]]:
        """History events for a tick range, from the daemon's bus
        event journal (state_dir/events.jsonl). Only bus kinds with
        a history equivalent are mapped; deaths come from the Store
        (which holds the cause), never from the bus. A missing or
        unreadable journal means no events — never an invented one.

        Identity is preserved for causal linking (R2-27): a
        completion's ``worker_id`` becomes the event's
        ``unit_id``, a caravan event's caravan ``id`` becomes
        ``caravan_id``, and ``citizen_new`` (a migrant joining the
        fort) maps to ``arrival`` alongside the non-citizen
        ``new_arrival`` -- without it, the citizens whose later
        distress/death the history links had no arrival event at
        all. Bus ticks are year_ticks, so when ``year`` is given
        an event stamped with a different year is skipped: the
        same year_tick in another year is another season's event,
        not this record's (an unstamped event is kept -- old
        journals predate the stamp).

        Producers for the kinds the first causal slice left
        unrecorded (R2-27): ``strange_mood`` -> ``mood`` (its
        ``dwarf_id``/``dwarf_name`` are the identity), a
        ``citizen_new`` baby (profession "Dwarven Baby") ->
        ``birth`` instead of ``arrival`` (the baby is the unit;
        the birth announcement names only the mother), the
        eventful ``invasion`` -> ``siege``, and typed ``report``
        announcements -> ``birth``/``liaison`` (see
        _season_report_kind). One happening, one event: a birth
        announcement within two days of a recorded baby birth is
        that same birth's announcement and is dropped (the baby
        event carries the identity the announcement lacks), and
        a siege report within a day of an ``invasion`` event is
        that invasion's prose. Trade is produced from the
        journal instead (_season_journal_events): no bus event
        says a trade completed.
        """
        path = self.state_dir / "events.jsonl"
        if not path.exists():
            return []
        mapping = {
            "new_arrival": "arrival",
            "citizen_new": "arrival",
            "caravan": "caravan",
            "caravan_departed": "departure",
            "dwarf_distress": "distress",
            "job_cancelled": "cancellation",
            "job_completed": "completion",
            "strange_mood": "mood",
            "invasion": "siege",
        }
        out: list[dict[str, Any]] = []
        try:
            lines = path.read_text().splitlines()
        except OSError:
            return []
        for line in lines:
            try:
                event = json.loads(line)
            except (json.JSONDecodeError, ValueError):
                continue
            if not isinstance(event, dict):
                continue
            data = event.get("data") or {}
            if not isinstance(data, dict):
                data = {}
            etype = event.get("type")
            if etype == "report":
                kind = self._season_report_kind(data)
            else:
                kind = mapping.get(etype)
                if etype == "citizen_new":
                    prof = data.get("profession")
                    if isinstance(prof, str) \
                            and prof.strip().endswith(" Baby"):
                        kind = "birth"
            if kind is None:
                continue
            tick = event.get("tick")
            if not isinstance(tick, int) or isinstance(tick, bool) \
                    or not (tick_start <= tick <= tick_end):
                continue
            if year is not None:
                event_year = event.get("year")
                if isinstance(event_year, int) \
                        and not isinstance(event_year, bool) \
                        and event_year != year:
                    continue
            ev: dict[str, Any] = {"kind": kind, "tick": tick}
            caravan = data.get("caravan")
            if isinstance(caravan, dict):
                cid = caravan.get("id")
                if isinstance(cid, int) \
                        and not isinstance(cid, bool) and cid >= 0:
                    ev["caravan_id"] = cid
            uid = data.get("unit_id")
            if not isinstance(uid, int) or isinstance(uid, bool):
                # job_completed carries the worker as worker_id
                # and strange_mood the dwarf as dwarf_id (live
                # shapes); without them a completion could never
                # link to that dwarf's distress or mood, and a
                # mood could never link to its outcome.
                uid = data.get("worker_id")
            if not isinstance(uid, int) or isinstance(uid, bool):
                uid = data.get("dwarf_id")
            if isinstance(uid, int) and not isinstance(uid, bool) \
                    and uid >= 0:
                ev["unit_id"] = uid
                name = self._season_dwarf_name(uid)
                if name:
                    ev["dwarf"] = name
            if "dwarf" not in ev:
                for field in ("name", "dwarf_name"):
                    dname = data.get(field)
                    if isinstance(dname, str) and dname:
                        ev["dwarf"] = dname
                        break
            for field in ("detail", "summary", "text", "job_type"):
                val = data.get(field)
                if isinstance(val, str) and val:
                    ev["detail"] = val
                    break
            if "detail" not in ev and kind == "mood":
                bits = [data.get("mood_type"), data.get("stage"),
                        data.get("note")]
                detail = " ".join(
                    b for b in bits
                    if isinstance(b, str) and b)
                if detail:
                    ev["detail"] = detail
            if "detail" not in ev and kind == "siege":
                args = data.get("args")
                races = [a for a in args
                         if isinstance(a, str) and a] \
                    if isinstance(args, list) else []
                ev["detail"] = ("invasion: " + ", ".join(races)
                                if races else "invasion")
            out.append(ev)
        # One happening, one event (see docstring): drop a birth
        # announcement that a recorded baby birth already covers
        # (within two days either way -- the announcement and the
        # citizen diff land in the same poll window in practice,
        # the window only absorbs poll lag), and a siege report
        # an invasion event already covers (within a day). The
        # typed/identity-carrying event wins in both cases.
        baby_ticks = [e["tick"] for e in out
                      if e["kind"] == "birth"
                      and "unit_id" in e]
        siege_ticks = [e["tick"] for e in out
                       if e["kind"] == "siege"
                       and str(e.get("detail") or "")
                       .startswith("invasion")]
        if baby_ticks or siege_ticks:
            kept: list[dict[str, Any]] = []
            for e in out:
                if e["kind"] == "birth" and "unit_id" not in e \
                        and any(abs(e["tick"] - t) <= 2400
                                for t in baby_ticks):
                    continue
                if e["kind"] == "siege" \
                        and not str(e.get("detail") or "") \
                        .startswith("invasion") \
                        and any(abs(e["tick"] - t) <= 1200
                                for t in siege_ticks):
                    continue
                kept.append(e)
            out = kept
        return out

    def _season_journal_events(self, tick_start: int,
                               tick_end: int,
                               year: Optional[int] = None
                               ) -> list[dict[str, Any]]:
        """History events from the planner journal: a completed
        trade. No bus event says a trade completed -- the
        journaled ``trade_confirm`` decision does, and its ok
        flag is the game's own read-back (ok=False is a refused
        offer, never a trade). The caravan id is not journaled,
        so a trade links to its caravan by sequence (the causal
        rule's fallback), never by an invented identity. A
        decision stamped with another year is another season's
        trade; an unstamped one is kept, like the bus events.

        R2-30: battle play-by-play events and shelter decision
        steps ride the same producer, so the season record
        replays a siege (spawn/tier/gone/clear/fall + shelter)
        alongside the deaths the Store already supplies. Battle
        rows are year-stamped at write; another year's row is
        another season's battle, never this one's."""
        try:
            decisions = self.journal.decisions_in_range(
                tick_start, tick_end)
        except Exception:  # noqa: BLE001 - no journal, no events
            decisions = []
        out: list[dict[str, Any]] = []
        try:
            battle = self.journal.battle_events()
        except Exception:  # noqa: BLE001 - no journal, no events
            battle = []
        for bev in battle:
            if not (tick_start <= bev["tick"] <= tick_end):
                continue
            if year is not None and bev["year"] != year:
                continue
            detail = (f"{bev['kind']}: tier {bev['tier']}, "
                      f"{bev['hostile_count']} hostile(s)")
            if bev.get("prev_tier"):
                detail += f" (was {bev['prev_tier']})"
            if bev.get("race"):
                detail += f", {bev['race']}"
            if bev.get("nearest_distance") is not None:
                detail += (f", nearest "
                           f"{bev['nearest_distance']} tiles")
            ev = {"kind": "battle", "tick": bev["tick"],
                  "detail": detail}
            if bev.get("unit_id") is not None:
                ev["unit_id"] = bev["unit_id"]
            out.append(ev)
        for d in decisions:
            if not isinstance(d, dict):
                continue
            goal = d.get("goal_key")
            from .battle import SHELTER_GOAL_PREFIXES
            is_shelter = isinstance(goal, str) and goal.startswith(
                SHELTER_GOAL_PREFIXES)
            if not is_shelter and not (
                    d.get("action") == "trade_confirm"
                    and d.get("ok") == 1):
                continue
            tick = d.get("tick")
            if not isinstance(tick, int) \
                    or isinstance(tick, bool) \
                    or not (tick_start <= tick <= tick_end):
                continue
            if year is not None:
                dyear = d.get("year")
                if isinstance(dyear, int) \
                        and not isinstance(dyear, bool) \
                        and dyear != year:
                    continue
            if is_shelter:
                text = d.get("decision")
                ev = {"kind": "shelter", "tick": tick,
                      "detail": (f"{goal}: {text}"
                                 if isinstance(text, str) and text
                                 else str(goal))}
                out.append(ev)
                continue
            ev = {"kind": "trade", "tick": tick,
                  "detail": "trade confirmed"}
            result = d.get("result")
            if isinstance(result, str) and result:
                ev["detail"] = result
            out.append(ev)
        return out

    def _season_jobs_buildings(
            self, tick_start: int, tick_end: int
            ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """Jobs + buildings for a tick range, from the journal's
        planner decisions. Jobs count decisions (completed = ok,
        failed = not ok, by action); buildings count successful
        build actions by action. These are planner decisions, not
        DF job completions — the record's honesty rule (no evidence
        = empty) holds either way.
        """
        decisions = self.journal.decisions_in_range(tick_start,
                                                    tick_end)
        completed = 0
        failed = 0
        by_type: dict[str, int] = {}
        buildings: dict[str, int] = {}
        build_actions = {"build_workshop", "build_farm_plot",
                         "build_furniture", "build_construction"}
        for d in decisions:
            action = d.get("action")
            if not isinstance(action, str) or not action:
                continue
            if d.get("ok") == 1:
                completed += 1
                if action in build_actions:
                    buildings[action] = buildings.get(action, 0) + 1
            elif d.get("ok") == 0:
                failed += 1
            by_type[action] = by_type.get(action, 0) + 1
        jobs = {"completed": completed, "failed": failed,
                "by_type": by_type}
        return jobs, [{"kind": k, "count": v}
                      for k, v in sorted(buildings.items())]

    def _season_start_values(self, year: int, season: str
                             ) -> tuple[dict[str, Any], Optional[int]]:
        """The start values for a season's record: the previous
        season's end, from the daemon's memory, else from the
        previous season's record file. None when neither exists —
        never 0, never invented.
        """
        if self._season_start:
            stocks = self._season_start.get("stocks") or {}
            pop = self._season_start.get("population")
            return stocks, (pop if isinstance(pop, int) else None)
        from .history import SEASONS, read_season_record
        idx = SEASONS.index(season)
        if idx == 0:
            prev_year, prev_season = year - 1, SEASONS[-1]
        else:
            prev_year, prev_season = year, SEASONS[idx - 1]
        try:
            prev = read_season_record(self.state_dir, prev_year,
                                      prev_season)
        except Exception:  # noqa: BLE001 - no previous record
            return {}, None
        if prev is None:
            return {}, None
        stocks = (prev.get("stocks") or {}).get("end") or {}
        pop = (prev.get("population") or {}).get("end")
        return stocks, (pop if isinstance(pop, int) else None)

    def _season_end_closest(
            self, year: int, season: str, boundary_tick: int,
            state: dict[str, Any], stocks_end: dict[str, Any],
            pop_end: Optional[int]) -> tuple[dict[str, Any],
                                              Optional[int]]:
        """End stocks/population for a closing season, from the
        capture closest to the season's end tick.

        The boundary write normally uses the current collect (one
        tick into the new season). After a restart across the
        boundary the current collect is far into the next season,
        while an existing partial record holds values captured
        inside the ended season — those are closer to the boundary
        and win. Missing keys are filled from the other capture.
        No partial, a non-partial record, or an unparseable tick:
        the current collect stands.
        """
        from .history import read_season_record
        try:
            existing = read_season_record(self.state_dir, year,
                                          season)
        except Exception:  # noqa: BLE001 - no partial, use current
            return stocks_end, pop_end
        if existing is None or not existing.get("partial"):
            return stocks_end, pop_end
        partial_end = (existing.get("stocks") or {}).get("end") or {}
        partial_pop = (existing.get("population") or {}).get("end")
        partial_tick = existing.get("tick_end")
        if not isinstance(partial_tick, int):
            return stocks_end, pop_end
        partial_dist = abs(boundary_tick - partial_tick)
        current_tick = (state.get("status") or {}).get("year_tick")
        current_dist = (abs(boundary_tick - current_tick)
                        if isinstance(current_tick, int) else None)
        if current_dist is not None and current_dist < partial_dist:
            return stocks_end, pop_end
        # The partial wins: its captured values stand, the current
        # collect only fills keys the partial lacks.
        merged_stocks = dict(partial_end)
        for key, val in stocks_end.items():
            if key not in merged_stocks:
                merged_stocks[key] = val
        merged_pop = (partial_pop if isinstance(partial_pop, int)
                      else pop_end)
        return merged_stocks, merged_pop

    def _build_season_record(
            self, year: int, season: str, state: dict[str, Any], *,
            tick_start: Optional[int] = None,
            tick_end: Optional[int] = None,
            partial: bool = False) -> Optional[dict[str, Any]]:
        """Build + write one season record from the evidence the
        daemon already has (the season's tick range defaults to the
        full season; a partial run-end record passes the current
        tick as tick_end). Returns the record, or None on failure
        (journaled as history_error, never raised — a failed write
        must not kill the tick or the shutdown).
        """
        from .history import (SEASONS, TICKS_PER_SEASON,
                              build_season_record, season_tick_range,
                              write_season_record)
        try:
            if tick_start is None or tick_end is None:
                first, last = season_tick_range(
                    SEASONS.index(season) * TICKS_PER_SEASON)
                if tick_start is None:
                    tick_start = first
                if tick_end is None:
                    tick_end = last
            stocks_end, pop_end = self._season_end_values(state)
            stocks_start, pop_start = self._season_start_values(
                year, season)
            if not partial:
                # A restart across a boundary closes a season long
                # after it ended (LP-8): the current collect's
                # stocks are from the NEXT season, not the ended
                # one's end. When a partial record for the season
                # already exists, use whichever capture is closest
                # to the season's end tick.
                stocks_end, pop_end = self._season_end_closest(
                    year, season, tick_end, state, stocks_end,
                    pop_end)
            events: list[dict[str, Any]] = []
            # Deaths are matched by year_tick only: the Store
            # records no year with a death, so a record built after
            # a year rollover could include a same-tick death from
            # a prior year. Mitigated in practice — complete records
            # are written at the boundary and never rewritten, and
            # the fort is in its first year — but the Store should
            # record the year with each death (follow-up, not wiring).
            # LP-14 form M: Store ticks are absolute, so the match
            # reduces each one modulo the year (year_tick_of).
            from .clock import year_tick_of
            for death in self.store.deaths():
                dtick = death.get("tick")
                if not isinstance(dtick, int) or not (
                        tick_start <= year_tick_of(dtick) <= tick_end):
                    continue
                uid = death.get("unit_id")
                # The record is year-local: the event tick is the
                # year-local tick, not the Store's absolute one.
                ev: dict[str, Any] = {"kind": "death",
                                      "tick": year_tick_of(dtick)}
                if isinstance(uid, int):
                    ev["unit_id"] = uid
                    name = self._season_dwarf_name(uid)
                    if name:
                        ev["dwarf"] = name
                cause = death.get("cause")
                if isinstance(cause, str) and cause:
                    ev["detail"] = cause
                events.append(ev)
            events.extend(self._season_bus_events(
                tick_start, tick_end, year=year))
            events.extend(self._season_journal_events(
                tick_start, tick_end, year=year))
            jobs, buildings = self._season_jobs_buildings(
                tick_start, tick_end)
            record = build_season_record(
                year, season, tick_start=tick_start,
                tick_end=tick_end, population_start=pop_start,
                population_end=pop_end, stocks_start=stocks_start,
                stocks_end=stocks_end, events=events,
                buildings=buildings, jobs=jobs, partial=partial)
            write_season_record(self.state_dir, record)
            self._season_start = {"stocks": stocks_end,
                                  "population": pop_end}
            self.journal.log_event(
                "history_written",
                f"{season} {year} "
                f"({'partial' if partial else 'complete'}): "
                f"{len(events)} events, "
                f"{record['summary']}")
            return record
        except Exception as exc:  # noqa: BLE001 - never kill the tick
            self.journal.log_event(
                "history_error", f"season record failed: {exc}")
            return None

    def _check_rewind_from_status(
            self, status: Any) -> Optional[dict[str, Any]]:
        """LP-24: void the old run's future when the fort's clock
        sits behind the diary / history. Called at daemon start
        (from a status-only collect), on every planner tick
        (from the full collect), and from the poller when it
        observes the clock move backward between polls (R2-23:
        the daemon survived a DF relaunch on an older save with
        the loop paused, so neither start nor tick had run and
        /v1/snapshot served the void timeline) — all are the
        same check, and all are idempotent: a forward run (fort
        date >= diary's last entry, no season record past the
        fort's season) voids nothing, and a second call after a
        void finds nothing left to void.

        The diary and season checks are independent: a rewind
        can leave stale season records even when the diary's
        last entry predates the fort date (diary writes skipped
        while the seasons completed), and vice versa. Each side
        fails safe on its own — a bad clock voids nothing, a
        corrupt history file blocks only the season side, and
        no failure here ever raises to the caller: the tick and
        start paths must never die on a rewind check.

        When season records were voided the tracker is reset and
        re-seeded from the surviving records, so it never holds
        a season the fort has not reached (a stale seed would
        make the first observe close — and rewrite — the wrong
        season). Returns the report (fort date/season, the
        fort's ABSOLUTE tick, voided diary dates, voided season
        keys), or None when the status clock is missing or
        malformed (deferred: void nothing, the next tick
        re-checks).

        LP-25: the Store and the bus journal are voided on the
        same path. Residue past the fort's clock is itself
        proof of a rewind — a restart after the diary/season
        future was already voided (or with the diary off)
        still finds the run-A samples/events, and they would
        otherwise leak into a re-reached day's diary feed,
        the death backfill and the restart seeds. The Store
        check is a cheap EXISTS probe every call; the bus
        file is scanned on the first check of a run, on any
        proven rewind, and whenever the ring or Store shows
        residue. Each side fails safe on its own and a failed
        void leaves its residue for the next check to retry.
        """
        from .clock import absolute_tick, parse_clock
        from .diary import (date_str as _diary_date_str,
                            last_entry_date, void_entries_after)
        from .history import (season_key as _season_key,
                              void_season_records_after)
        parsed = parse_clock(status)
        if parsed is None:
            return None
        year, year_tick = parsed
        fort_date = _diary_date_str(year_tick, year)
        # LP-18/LP-24: the async diary worker consults this
        # before writing — a queued day after the fort's date
        # is void future and must not land after a rewind.
        # Monotonic within a run only in the sense that each
        # check overwrites it with the fort's current date; a
        # forward run simply moves the bound forward.
        self._diary_void_after = fort_date
        if self._diary_recovery_deferred:
            # First proven fort date after a deferred start:
            # recover persisted diary days now (enqueue only —
            # the worker writes async, this never blocks a tick
            # on the model).
            self._diary_recovery_deferred = False
            try:
                self._recover_diary_pending()
            except Exception as exc:  # noqa: BLE001 - never kill tick
                self.journal.log_event(
                    "diary_error",
                    f"diary pending recovery failed: {exc}")
        fort_season = _season_key(year, year_tick)[1]
        report: dict[str, Any] = {
            "fort_date": fort_date, "fort_season": fort_season,
            "absolute_tick": absolute_tick(year, year_tick),
            "voided_diary": [], "voided_seasons": []}
        try:
            last = last_entry_date(self.state_dir)
            if last is not None and last > fort_date:
                report["voided_diary"] = void_entries_after(
                    self.state_dir, fort_date,
                    f"fort rewound to the {fort_date} save")
        except Exception as exc:  # noqa: BLE001 - season side still runs
            self.journal.log_event(
                "rewind_error", f"diary voiding failed: {exc}")
        try:
            report["voided_seasons"] = void_season_records_after(
                self.state_dir, year, fort_season)
        except Exception as exc:  # noqa: BLE001 - diary side already ran
            self.journal.log_event(
                "rewind_error", f"season voiding failed: {exc}")
        if report["voided_seasons"]:
            try:
                self._season_tracker.reset()
                self._seed_season_tracker()
            except Exception as exc:  # noqa: BLE001 - tracker re-seeds
                self.journal.log_event(
                    "rewind_error",
                    f"season tracker re-seed failed: {exc}")
        abs_tick = report["absolute_tick"]
        last_tick = getattr(self, "_last_rewind_tick", None)
        clock_rewound = last_tick is not None and abs_tick < last_tick
        self._last_rewind_tick = abs_tick
        rewound = bool(
            clock_rewound or report["voided_diary"]
            or report["voided_seasons"])
        # LP-25: Store/bus residue past the fort's clock.
        store_residue = False
        try:
            store_residue = self.store.has_future_residue(abs_tick)
        except Exception as exc:  # noqa: BLE001 - fail safe
            self.journal.log_event(
                "rewind_error",
                f"store residue check failed: {exc}")
        bus = getattr(self, "bus", None)
        ring_residue = False
        if bus is not None:
            try:
                ring_residue = bus.has_future_in_ring(abs_tick)
            except Exception as exc:  # noqa: BLE001 - fail safe
                self.journal.log_event(
                    "rewind_error",
                    f"bus residue check failed: {exc}")
        report["voided_store"] = {}
        report["voided_bus"] = 0
        # Residue past the clock is a proven rewind even if a
        # void side then fails (the failure journals and the
        # residue retries on the next check).
        rewound = rewound or store_residue or ring_residue
        if rewound or store_residue or ring_residue \
                or not getattr(self, "_bus_residue_checked", False):
            try:
                if bus is not None:
                    report["voided_bus"] = bus.void_after(
                        abs_tick, marker_tick=year_tick,
                        marker_year=year)
                else:
                    from .events import void_bus_journal
                    removed, _marker = void_bus_journal(
                        self.state_dir / "events.jsonl", abs_tick,
                        marker_tick=year_tick, marker_year=year)
                    report["voided_bus"] = removed
                self._bus_residue_checked = True
            except Exception as exc:  # noqa: BLE001 - retry next
                self.journal.log_event(
                    "rewind_error",
                    f"bus journal voiding failed: {exc}")
            if report["voided_bus"]:
                rewound = True
            if rewound or store_residue:
                try:
                    report["voided_store"] = \
                        self.store.void_after(abs_tick)
                except Exception as exc:  # noqa: BLE001 - retry
                    self.journal.log_event(
                        "rewind_error",
                        f"store voiding failed: {exc}")
                if any(isinstance(v, int) and v
                       for v in report["voided_store"].values()):
                    rewound = True
                self._prune_rewind_memory(
                    abs_tick, report["voided_store"])
        report["rewound"] = rewound
        if report["rewound"]:
            # R2-23: the caches built on the old timeline are void
            # here too — on ANY rewind, not only one that voided a
            # diary/season record. Each is re-derived on its own
            # next tick or time gate, so clearing them only costs
            # one re-derive and removes a snapshot that would name
            # the future the fort no longer has (a site for the old
            # fort, a trade plan for the old caravan).
            cleared = self._invalidate_timeline_caches()
            report["caches_cleared"] = cleared
            seasons = ", ".join(
                f"{s} {y}" for y, s in report["voided_seasons"]) \
                or "none"
            store_counts = ", ".join(
                f"{k}={v}" for k, v
                in sorted(report["voided_store"].items())
                if isinstance(v, int) and v) or "none"
            self.journal.log_event(
                "rewind_void",
                f"fort rewound to {fort_date} "
                f"({fort_season} {year}): voided diary entries "
                f"{report['voided_diary'] or 'none'}; voided "
                f"season records {seasons}; voided store "
                f"residue {store_counts}; voided bus journal "
                f"rows {report['voided_bus']}; cleared caches "
                f"{', '.join(cleared) or 'none'}")
        return report

    def _prune_rewind_memory(self, abs_tick: int,
                             voided_store: dict[str, Any]) -> None:
        """Drop in-memory state derived from the voided
        Store/bus residue (LP-25), so voiding the files is
        not undone by memory: recent bus events past the
        rewound clock (the snapshot's events section reads
        them), recorded-death unit ids whose death rows were
        voided (a genuine later death for the same unit must
        record — ``_deaths_recorded`` is keyed by unit alone),
        refuted-death pairs dated in the void span, and ghost
        names (re-seeded from the voided journal, so a ghost
        that only rose in run A stops naming the slab route;
        at daemon start the set is still empty and the normal
        seed after the rewind check reads the voided file).
        Best-effort throughout: a failure journals and the
        rewind check still completes.
        """
        try:
            from .events import event_absolute_tick
            self._recent_events = [
                event for event in self._recent_events
                if (dated := event_absolute_tick(event)) is None
                or dated <= abs_tick]
            voided_units = voided_store.get("death_unit_ids") \
                if isinstance(voided_store, dict) else None
            if voided_units:
                surviving = {
                    row.get("unit_id")
                    for row in self.store.deaths()}
                for uid in voided_units:
                    if uid not in surviving:
                        self._deaths_recorded.discard(uid)
            self._deaths_refuted = {
                pair for pair in self._deaths_refuted
                if pair[1] <= abs_tick}
            if self._ghost_names:
                self._ghost_names = set()
                self._seed_ghost_names()
        except Exception as exc:  # noqa: BLE001 - never kill check
            self.journal.log_event(
                "rewind_error",
                f"rewind memory prune failed: {exc}")

    def _invalidate_timeline_caches(self) -> list[str]:
        """Drop every cache derived from the timeline the rewind
        voided (R2-23), and return the names that held something.

        A rewind reloads an older save: the fort's placement, the
        sites, the moods, the ghosts, the nobles probe, the trade
        plan, the flood reach and the thread reach all describe a
        future that no longer exists. The per-tick snapshot cache is
        cleared for the same reason (a 600 s max age would otherwise
        serve the void timeline for up to ten minutes).

        Only caches are cleared here: the diary's season tracker
        re-seeds from the surviving records above, and the Store/
        bus residue is voided scoped to the rewound clock by the
        rewind check itself (LP-25) — the pre-rewind Store
        history stays, it is the year tier's evidence.
        """
        cleared: list[str] = []
        for attr in ("_placement_cache", "_sites_cache", "_moods_cache",
                     "_thread_reach_cache", "_trading_cache",
                     "_last_http_snapshot", "_last_full_state",
                     "_depot_plan", "_farm_plan", "_item_values_goods",
                     "_score_ctx"):
            if getattr(self, attr, None) is not None:
                cleared.append(attr.lstrip("_"))
                setattr(self, attr, None)
        if getattr(self, "_nobles_cache", (0, None))[1] is not None:
            cleared.append("nobles_cache")
        self._nobles_cache = (0, None)
        if getattr(self, "_ghosts_cache", None):
            cleared.append("ghosts_cache")
        self._ghosts_cache = []
        if getattr(self, "_flood_connectivity_cache", None):
            cleared.append("flood_connectivity_cache")
        self._flood_connectivity_cache = {}
        if getattr(self, "_season_start", None):
            cleared.append("season_start")
        self._season_start = {}
        # The reprobe timestamps gate the depot/farm/item-values
        # derivations: leaving them set would serve the old
        # timeline's plan until the interval expired, even with the
        # plan objects cleared above.
        for attr in ("_placement_cache_at", "_sites_cache_at",
                     "_depot_plan_at", "_farm_plan_at"):
            if getattr(self, attr, 0.0):
                cleared.append(attr.lstrip("_"))
            if hasattr(self, attr):
                setattr(self, attr, 0.0)
        # _item_values_at starts at -inf (never attempted), which
        # is truthy: only a finite stamp was actually cleared.
        if getattr(self, "_item_values_at", float("-inf")) \
                not in (0.0, float("-inf")):
            cleared.append("item_values_at")
        if hasattr(self, "_item_values_at"):
            self._item_values_at = float("-inf")
        # The server's spatial cache (areas/scan/survey) is the
        # same timeline's geography; clear it in place so every
        # holder of the dict sees the void.
        server = getattr(self, "server", None)
        spatial = getattr(server, "spatial_cache", None) \
            if server is not None else None
        if isinstance(spatial, dict) and any(
                spatial.get(k) is not None
                for k in ("areas", "scan", "survey")):
            cleared.append("spatial_cache")
        if isinstance(spatial, dict):
            for key in ("areas", "scan", "survey"):
                if key in spatial:
                    spatial[key] = None
        # The tick-watch's last tick is a void-timeline tick:
        # /v1/health would keep naming it (and a frozen-tick
        # guard engaged on it would hold decisions for a tick
        # that no longer exists) until the next planner tick
        # notes a new one. Reset to "no tick seen yet"; the
        # next tick re-notes from the rewound clock. A waiting
        # external decision was based on the void snapshot, so
        # it goes too (the guard-engage path drops it for the
        # same reason).
        if getattr(self, "_tw_last_tick", None) is not None \
                or getattr(self, "_tw_guard_engaged", False):
            cleared.append("tick_watch")
        self._tw_last_tick = None
        self._tw_fired = False
        self._tw_guard_engaged = False
        self._tw_guard_frozen_tick = None
        drop = getattr(self, "_drop_waiting_external_decision",
                       None)
        if callable(drop):
            try:
                if drop():
                    cleared.append("waiting_decision")
            except Exception:  # noqa: BLE001 - never kill the check
                pass
        return cleared

    def _check_rewind_at_start(self) -> Optional[int]:
        """LP-24, start-time half: read the fort's clock with one
        status-only collect and run the rewind check before the
        season tracker seeds. This is the half that covers the
        paused-loop case — the planner tick returns early while
        the loop is paused, so the tick half would not run until
        the loop resumes, while the start half runs on every
        daemon restart. Best-effort throughout: a missing client,
        a failed collect, or an unreadable clock only logs
        ``rewind_deferred`` and the first planner tick re-checks.
        Never raises.

        Returns the fort's ABSOLUTE tick at start (the death
        backfill's not-future bound — see ``start``), or None
        when the clock could not be read.
        """
        if self.client is None:
            return None
        try:
            from . import observe
            state = observe.collect(self.client,
                                    sections=("status",))
        except Exception as exc:  # noqa: BLE001 - defer to first tick
            self.journal.log_event(
                "rewind_deferred",
                f"status read failed at daemon start: {exc}")
            return None
        try:
            report = self._check_rewind_from_status(
                state.get("status") or {})
        except Exception as exc:  # noqa: BLE001 - belt and braces
            self.journal.log_event(
                "rewind_deferred",
                f"rewind check failed at daemon start: {exc}")
            return None
        if report is None:
            self.journal.log_event(
                "rewind_deferred",
                "no valid fort clock at daemon start; "
                "first planner tick re-checks")
            return None
        tick = report.get("absolute_tick")
        return tick if type(tick) is int else None

    def _seed_season_tracker(self) -> None:
        """Seed the season tracker from the EARLIEST partial history
        record (LP-8, 2026-11-29): a restart across a season
        boundary loses the ended season otherwise — the tracker's
        first observe is already in the new season and returns
        None ("no previous season to close"), so the complete
        record is never written and the partial stands forever.
        Earliest, not latest: the old run's stop writes a partial
        for the season it stopped in, so the latest partial is
        usually the CURRENT season (live 2026-11-29: seeding the
        latest seeded Summer 126, and Spring 126 stayed partial).
        Only a partial record seeds: a complete record's season
        already ended and was written, and re-closing it would
        rewrite it with new-season end stocks. Failures are logged,
        never fatal to start.
        """
        try:
            from .history import list_season_records
            records = list_season_records(self.state_dir)
        except Exception as exc:  # noqa: BLE001 - best-effort
            self.journal.log_event(
                "history_error",
                f"season tracker seeding failed: {exc}")
            return
        partials = [r for r in records if r.get("partial")]
        if not partials:
            return
        earliest = partials[0]
        try:
            self._season_tracker.seed(earliest["year"],
                                      earliest["season"])
        except Exception as exc:  # noqa: BLE001 - best-effort
            self.journal.log_event(
                "history_error",
                f"season tracker seeding failed: {exc}")
            return
        self.journal.log_event(
            "history_season",
            f"season tracker seeded from partial record: "
            f"{earliest['season']} {earliest['year']}")

    def _seed_ghost_names(self) -> None:
        """Seed known ghost names from the bus journal (LP-13), so
        the slab route can name the ghost even before the Lua
        profession read (D1) observes it live. Ghost-rise
        announcements are report events ("<name>, Ghostly <job>
        is following ..."); the names come from the game's own
        reports, never a hardcoded string. Best-effort: a corrupt
        journal line must not kill daemon start. A missing
        journal is a fresh state dir — no ghosts exist on a fresh
        fort, so FileNotFoundError is "no ghosts yet", not an
        error (G2: the old code logged it as a daemon_error on
        every first start). Any other failure still logs.
        """
        try:
            from .slab import parse_ghost_announcement
            import json as _json
            with open(self.state_dir / "events.jsonl",
                      encoding="utf-8", errors="replace") as _fh:
                for _line in _fh:
                    try:
                        _ev = _json.loads(_line)
                    except Exception:  # noqa: BLE001 - skip bad line
                        continue
                    if not isinstance(_ev, dict) \
                            or _ev.get("type") != "report":
                        continue
                    _data = _ev.get("data")
                    if not isinstance(_data, dict):
                        # Corrupt line (data is a string/list/
                        # number): skip it like a bad-JSON line.
                        # ``(data or {}).get`` raised
                        # AttributeError here, aborting the
                        # whole seed with a daemon_error and
                        # losing every later ghost (G2 audit).
                        continue
                    _name = parse_ghost_announcement(
                        _data.get("text"))
                    if _name:
                        self._ghost_names.add(_name)
        except FileNotFoundError:
            # Fresh state dir: no journal yet, no ghosts yet.
            return
        except Exception as exc:  # noqa: BLE001 - best-effort seed
            self.journal.log_event(
                "daemon_error", f"ghost seed failed: {exc}")
            return
        if self._ghost_names:
            self.journal.log_event(
                "ghosts_seeded",
                f"{len(self._ghost_names)} ghost name(s) from "
                f"journal: {', '.join(sorted(self._ghost_names))}")

    def _accounting_restart_seed(
            self) -> tuple[Optional[str], Optional[set[int]],
                           Optional[set[tuple[int, str]]]]:
        """Restart-baseline seed for the job accounting (M7
        residuals): ``(fort_name, known_live_ids,
        known_completed_jobs)`` for the detector.

        ``fort_name`` is the loaded save dir the seeds belong
        to: the live read (``_vg36c_save_dir``, set by the
        start-time save-dir baseline) when DF answered, else
        the fort recorded in the identity file. The seeds are
        the previous run's live job ids (the Store's
        job_first_seen table) and the (job_id, job_type) pairs
        it already published as completed (the bus journal).
        A failed Store read degrades to empty seeds — never a
        raise, never a guess: it journals and seeds empty, a
        missing journal seeds empty (the journal reader already
        skips corrupt lines). But a missing/corrupt DRAIN
        OFFSET is different: with no saved offset the first
        drain replays the whole watcher log, and empty seeds
        would count that replay as genuinely new — the log
        lives in the DF dir, shared across forts and state
        dirs, and its rows carry no fort identity, so a
        completion the journal never saw may be this fort's
        downtime work or another fort's history (2026-12-04
        scratch retry: 9,102 stale pairs baked into a fresh
        fort's tallies from an empty-seeded detector). The
        seeds come back as None (unseeded), not empty, and the
        detector corroborates every pre-baseline completion
        until its first baseline. A same-fort restart with an
        intact state dir HAS a saved offset, so this never
        fires there — including a saved offset of 0 (a previous
        drain saw an empty log; the replay is bounded to what
        was appended since).

        Fort change across the restart: when the live fort and
        the recorded fort are both known and are DIFFERENT
        forts (``same_fort_save``), the Store's per-fort tables
        are wiped here — the fresh detector needs no in-memory
        reset, but its seeds would be the old fort's — and the
        reset is journaled. The seeds come back as None
        (unseeded), not empty: the downtime backlog may mix
        old-fort completions (jobs that finished while the
        daemon was down, before the reload) with new-fort ones,
        and no persisted state can tell them apart — so the
        detector corroborates every pre-baseline completion
        until its first baseline, instead of counting a mixed
        backlog as the new fort's. A same-fort reload (base <->
        dated backup) does NOT wipe: the seeds are the same
        fort's. When either side is unknown the fort is assumed
        the same (a first run with the identity file has no
        record to compare against, and the Store holds the
        current fort's data) — the poller's per-collect fort
        check is the backstop: it resets the moment a collect
        shows a different fort loaded. The identity file is
        written whenever the live fort is known and the record
        is missing or different.
        """
        current = self._vg36c_save_dir
        identity_path = self.state_dir / FORT_IDENTITY_FILE
        recorded = _read_fort_identity(identity_path)
        if current is not None and recorded is not None \
                and not same_fort_save(recorded, current):
            try:
                self.store.reset_job_accounting()
            except Exception as exc:  # noqa: BLE001 - the
                # detector still starts clean; the Store side
                # stays stale and is journaled (the poller's fort
                # check cannot retry it — the detector already
                # names the new fort, so no change fires).
                self.journal.log_event(
                    "daemon_error",
                    f"fort-change accounting reset failed: {exc}")
            self.journal.log_event(
                "fort_changed_reset",
                f"fort changed {recorded} -> {current} across "
                f"restart; job accounting reset (baseline, "
                f"counted ids, ages)")
            _write_fort_identity(identity_path, current)
            return current, None, None
        fort = current if current is not None else recorded
        if drain_replay_expected(
                self.state_dir / "drain-offset.json",
                self.watch_log,
                self.state_dir / "events.jsonl"):
            # No saved drain offset for this log file, and the state
            # dir already holds journal history: the first drain
            # replays the whole watcher log (a lost/corrupt offset
            # file, or an offset bound to another file). The seeds
            # below would be empty — or cover only the pairs the
            # journal remembers — and either way a replayed
            # completion the journal never saw is unattributable:
            # this fort's downtime work or another fort's history,
            # and no persisted state can tell them apart. Unseeded,
            # not empty: the detector corroborates every
            # pre-baseline completion until its first baseline,
            # instead of counting a full-log replay as the new
            # fort's. The new fort's own jobs still count from the
            # baseline on. A same-fort restart with an intact state
            # dir has a saved offset (0 counts — a previous drain
            # saw an empty log), so this never fires there. A fresh
            # state dir does NOT replay (drain_start_offset starts
            # it at the log's end), so it seeds below with the empty
            # seeds — correct, since the first drain is a post-start
            # delta and a completion in neither seed is genuinely
            # new.
            if current is not None and recorded is None:
                _write_fort_identity(identity_path, current)
            self.journal.log_event(
                "accounting_unseeded",
                "no saved drain offset for this log file; first "
                "drain replays the whole watcher log, "
                "pre-baseline completions corroborate only")
            return fort, None, None
        try:
            known_live = self.store.known_live_job_ids()
        except Exception as exc:  # noqa: BLE001 - degrade to
            # corroborate-only, never kill start.
            self.journal.log_event(
                "daemon_error",
                f"accounting seed unavailable: {exc}")
            known_live = set()
        known_done = known_completed_jobs_from_journal(
            self.state_dir / "events.jsonl")
        if current is not None and recorded is None:
            _write_fort_identity(identity_path, current)
        self.journal.log_event(
            "accounting_seeded",
            f"{len(known_live)} live job ids, "
            f"{len(known_done)} completed pairs from journal; "
            f"fort {fort or 'unknown'}")
        return fort, known_live, known_done

    def _on_fort_change(self, old: str, new: str) -> None:
        """Fort-change reset, from the poller's per-collect fort
        check (called on the poller thread, under the RPC lock).

        The detector already reset its in-memory per-fort state
        before this runs; this is the Store side — wipe the old
        fort's tallies and live-job seed so the new fort starts
        clean — plus the identity file and the journal row. Never
        raises: the poller calls it mid-poll, and a failing Store
        wipe must not kill the poll or the diff that follows.
        """
        try:
            self.store.reset_job_accounting()
        except Exception as exc:  # noqa: BLE001 - journal it
            # and carry on: the detector is already clean, and
            # the next collect re-seeds the tables from the new
            # fort's baseline.
            self.journal.log_event(
                "daemon_error",
                f"fort-change accounting reset failed: {exc}")
        # A different fort may carry bare itemdef jobs the
        # previous fort's scan never saw: re-pend the repair so
        # the next tick-end unpause re-scans first.
        self._itemdef_repair_pending = True
        self._workshop_repair_pending = True
        _write_fort_identity(
            self.state_dir / FORT_IDENTITY_FILE, new)
        self.journal.log_event(
            "fort_changed_reset",
            f"fort changed {old} -> {new}; job accounting "
            f"reset (baseline, counted ids, ages)")

    def _write_season_if_ended(self, state: dict[str, Any]) -> None:
        """Season-boundary write (wiring point 1): after the full
        state collect, ask the tracker whether a season ended; if
        one did, write its complete record. The stocks/population
        are this tick's (the first collect of the new season) — the
        best available evidence at the boundary.
        """
        status = state.get("status") or {}
        year = status.get("year")
        tick = status.get("year_tick")
        # Strict int + range: a bool year_tick passed the old
        # isinstance check and observe() raised TypeError out of
        # _record_snapshot, killing the tick (and the diary
        # block after it). Malformed clock = no season write.
        if (type(year) is not int or type(tick) is not int
                or not 0 <= tick < TICKS_PER_YEAR):
            return
        ended = self._season_tracker.observe(year, tick)
        if ended is None:
            return
        self._build_season_record(ended[0], ended[1], state)
        # LP-8: a restart can span two boundaries (the old run's
        # stop wrote a partial for each season it ended in), and
        # the tracker closes only one season per observe. Close
        # any other partial whose season ended before the observed
        # one, oldest first, so no unclosed season is left behind.
        self._close_ended_partials(state)

    def _close_ended_partials(self, state: dict[str, Any]) -> None:
        """Complete every partial record for a season that ended
        before the tracker's current season. Oldest first, so
        _season_start ends at the latest closed season. The
        current season's partial is never touched. Failures are
        journaled by _build_season_record, never raised.
        """
        from .history import SEASONS, list_season_records
        current = self._season_tracker.current_key()
        if current is None:
            return
        try:
            records = list_season_records(self.state_dir)
        except Exception:  # noqa: BLE001 - best-effort sweep
            return
        cur_key = (current[0], SEASONS.index(current[1]))
        for rec in records:
            if not rec.get("partial"):
                continue
            rec_key = (rec["year"], SEASONS.index(rec["season"]))
            if rec_key < cur_key:
                self._build_season_record(rec["year"],
                                          rec["season"], state)

    def _record_recent_deaths(
            self, tick: Optional[int],
            year: Optional[int] = None,
            fort: str = "") -> None:
        """Record Store deaths from the recent UNIT_DEATH bus events.

        ``fort`` is the loaded save-dir name the deaths are
        recorded under (the snapshot's collect ``save_dir``);
        '' leaves them unattributed and the diary falls back to
        the year filter. The Store coerces a non-string fort to
        ''.

        LP-9 (2026-11-29): this loop read ev["kind"] while bus
        events built by make_event carry "type" (events.py) — the
        check never matched, so no death was ever recorded (Store
        deaths 0 rows while events.jsonl held 593 unit_death
        events, incl. Olon 126-06-03). The field is "type": the
        assembler's _events and day_events read the same bus
        events by "type", and the diary knew about deaths the
        Store never saw. Idempotent per unit id.

        LP-14: the Store's death ticks are ABSOLUTE ticks. A bus
        event carries both halves (year_tick ``tick`` + calendar
        ``year``), so the recorded tick is the absolute tick of
        the event; the fallback (an event with no tick) uses the
        passed-in year_tick + the state's year. An event with no
        year anywhere keeps its bare year_tick (a pre-fix-style
        row, still readable by the year-local readers).
        """
        from .clock import absolute_tick
        for ev in self._recent_events:
            if ev.get("type") != "unit_death":
                continue
            uid = (ev.get("data") or {}).get("unit_id")
            if not isinstance(uid, int) \
                    or uid in self._deaths_recorded:
                continue
            ev_tick = ev.get("tick")
            ev_year = ev.get("year")
            if isinstance(ev_tick, int) and isinstance(ev_year, int):
                dtick = absolute_tick(ev_year, ev_tick)
            elif isinstance(ev_tick, int) and isinstance(year, int):
                dtick = absolute_tick(year, ev_tick)
            elif isinstance(tick, int) and isinstance(year, int):
                dtick = absolute_tick(year, tick)
            elif isinstance(ev_tick, int):
                dtick = ev_tick
            else:
                dtick = tick or 0
            # Corroboration gate (diary GAP fix, 2026-11-30): the
            # same shared helper as the backfill — a death for a
            # unit with a Store sample AFTER the death tick is
            # refuted, never recorded. The unit is deliberately
            # NOT added to _deaths_recorded here: a later genuine
            # death for the same unit must still record. The
            # refusal is journaled once per (unit, tick) per run
            # (see _deaths_refuted), never silently dropped.
            sample_tick = refuting_sample_tick(self.store, uid, dtick)
            if sample_tick is not None:
                if (uid, dtick) not in self._deaths_refuted:
                    self._deaths_refuted.add((uid, dtick))
                    journal_refuted_death(
                        self.journal,
                        RefutedDeath(uid, dtick, sample_tick))
                continue
            self._deaths_recorded.add(uid)
            history = self.store.unit_history(uid)
            cause, ref = diagnose_death(uid, history)
            self.store.record_death(dtick, uid, cause, ref,
                                    fort=fort)

    # LP-18 diary fully async (supersedes the GLM Tier 2 bounded
    # 120 s tick-thread join, which still froze a planner tick
    # for up to 120 s per ended day and orphaned the writer on
    # timeout): the tick only enqueues the built feed; ONE FIFO
    # worker thread owns every diary model call, in enqueue
    # order (catch-up days enqueue oldest first, recovered
    # pending days sort by date), so ordering is preserved and
    # no two writer calls ever race. A streaming runaway (a
    # live call streamed 1501 s under a 20 s per-read timeout)
    # now stalls only the diary queue — never a tick, never
    # daemon stop (stop() signals and does not join the
    # worker). Durability: a dated job is persisted to
    # diary-pending/<date>.json before it queues and the file
    # is deleted only after the entry — or, on writer failure,
    # the dated failure marker — lands; a stop/crash mid-write
    # therefore loses nothing, start() recovers the pending
    # files, and the store's replace-by-date plus the pending
    # key set mean a recovered day can never duplicate an
    # entry. Failures journal diary_error with the traceback
    # and write the same failure marker the synchronous path
    # wrote; a marker that itself fails keeps the pending file
    # so the next start retries the day instead of losing it.
    _DIARY_SLOW_WARN_S = 300.0
    _DIARY_BACKLOG_WARN = 8

    def _diary_journal(self, kind: str, detail: str) -> None:
        """Journal from the diary worker/enqueue paths. Never
        raises: after stop() closes the journal a late worker
        must still land its entry/marker and clear its pending
        file — a journal error there is not a diary failure."""
        try:
            self.journal.log_event(kind, detail)
        except Exception:  # noqa: BLE001 - journal may be closed
            pass

    @staticmethod
    def _diary_date_key(date: str) -> tuple[int, int, int]:
        parts = date.split("-")
        try:
            return (int(parts[0]), int(parts[1]), int(parts[2]))
        except (ValueError, IndexError):
            return (0, 0, 0)

    def _diary_pending_dir(self) -> Path:
        return self.state_dir / "diary-pending"

    def _persist_diary_job(self, date: str,
                           feed: dict[str, Any]) -> Optional[Path]:
        """Persist one dated feed for restart recovery (atomic
        tmp + rename). Returns the pending path, or None when
        the feed cannot be persisted (not JSON-serializable, or
        the write failed) — the job still queues in memory and
        the failure is journaled, never silent."""
        pending_dir = self._diary_pending_dir()
        path = pending_dir / f"{date}.json"
        try:
            payload = json.dumps({"date": date, "feed": feed})
            pending_dir.mkdir(parents=True, exist_ok=True)
            tmp = pending_dir / f".{date}.tmp"
            tmp.write_text(payload)
            os.replace(tmp, path)
        except Exception as exc:  # noqa: BLE001 - journaled below
            self._diary_journal(
                "diary_error",
                f"diary pending persist failed for {date}: {exc} "
                "(queued in memory only; a restart before the "
                "write lands loses this day to its gap marker "
                "path)")
            return None
        return path

    def _enqueue_diary_entry(self, feed: dict[str, Any],
                             *, persisted: Optional[Path] = None,
                             recovered: bool = False) -> bool:
        """Queue one built feed for the diary worker. Returns
        True when queued (or persisted for the next start while
        stopping), False when the date is already queued or
        in flight — a duplicate enqueue is journaled and
        dropped, never a second writer call for the same day.
        Never blocks on the model: persist (one small file) +
        queue append only."""
        summary = feed.get("summary") \
            if isinstance(feed, dict) else None
        date = summary.get("date") \
            if isinstance(summary, dict) else None
        if not isinstance(date, str) or not date:
            date = None
        with self._diary_cond:
            if date is not None and date in self._diary_pending_keys:
                duplicate = True
                key = date
            else:
                duplicate = False
                if date is not None:
                    key = date
                else:
                    # Undated feed (never a real build_diary_feed
                    # output): no dedupe, no persistence — queue
                    # it under a unique key so it still writes.
                    self._diary_seq += 1
                    key = f"undated-{self._diary_seq}"
                self._diary_pending_keys.add(key)
        if duplicate:
            self._diary_journal(
                "diary_error",
                f"diary write for {date} already queued or in "
                "flight; duplicate enqueue dropped")
            return False
        pending_path = persisted
        if date is not None and pending_path is None:
            pending_path = self._persist_diary_job(date, feed)
        job = {"key": key, "date": date, "feed": feed,
               "pending_path": pending_path}
        with self._diary_cond:
            self._diary_queue.append(job)
            depth = len(self._diary_queue)
            self._diary_cond.notify_all()
            if not self._diary_stopping:
                self._ensure_diary_worker_locked()
        if depth >= self._DIARY_BACKLOG_WARN:
            self._diary_journal(
                "diary_error",
                f"diary queue backlog: {depth} days waiting "
                f"behind the writer (latest {date or key}); "
                "ticks are unaffected, entries land in order")
        if recovered:
            self._diary_journal(
                "diary_recovered",
                f"diary write for {date} recovered from pending "
                "and queued")
        return True

    def _ensure_diary_worker_locked(self) -> None:
        """Start the FIFO worker if it is not running. Caller
        holds _diary_cond."""
        if self._diary_worker is not None \
                and self._diary_worker.is_alive():
            return
        worker = threading.Thread(
            target=self._diary_worker_main, daemon=True,
            name="dfh-diary-write")
        self._diary_worker = worker
        worker.start()

    def _diary_drain(self, timeout: float = 30.0) -> bool:
        """Wait until the queue is empty and no write is in
        flight. Test/shutdown-diagnostic helper only — the tick
        and stop() never call it. Returns True when drained."""
        deadline = time.monotonic() + timeout
        with self._diary_cond:
            while self._diary_queue \
                    or self._diary_current_key is not None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._diary_cond.wait(timeout=remaining)
            return True

    def _diary_pending_count(self) -> int:
        with self._diary_cond:
            return len(self._diary_queue) + (
                1 if self._diary_current_key is not None else 0)

    def _stop_diary_worker(self) -> None:
        """Signal the diary worker to stop WITHOUT joining it:
        a writer call in flight must never delay daemon stop.
        Queued jobs stay persisted for the next start; the
        in-flight job either lands (and clears its pending
        file) or is recovered next start. Journaled when
        anything is outstanding."""
        with self._diary_cond:
            self._diary_stopping = True
            outstanding = len(self._diary_queue) + (
                1 if self._diary_current_key is not None else 0)
            self._diary_cond.notify_all()
        if outstanding:
            self._diary_journal(
                "diary_pending",
                f"daemon stopping with {outstanding} diary "
                "write(s) outstanding; persisted pending days "
                "recover on next start, stop does not wait")

    def _recover_diary_pending(self) -> int:
        """Queue persisted pending diary days from a previous
        run, oldest date first. Called at start() after the
        rewind check. Skipped entirely while the diary is
        disabled or externally written (the pending files are
        left untouched for a later llm-mode start — the daemon
        must never race the external writer). A pending day
        dated after the rewind check's fort date is void: its
        file is deleted and the drop journaled. A corrupt
        pending file is renamed aside (.bad) and journaled,
        never silently dropped and never re-journaled every
        start. Returns how many days queued."""
        pending_dir = self._diary_pending_dir()
        if not pending_dir.is_dir():
            return 0
        files = sorted(
            pending_dir.glob("*.json"),
            key=lambda p: self._diary_date_key(p.stem))
        if not files:
            return 0
        if not self.config.diary_enabled \
                or self.config.diary_writer != "llm":
            self._diary_journal(
                "diary_pending",
                f"{len(files)} persisted diary day(s) left "
                "pending: diary disabled or externally written")
            return 0
        queued = 0
        for path in files:
            date = path.stem
            if self._diary_void_after is not None \
                    and self._diary_date_key(date) \
                    > self._diary_date_key(self._diary_void_after):
                try:
                    path.unlink()
                except OSError:
                    pass
                self._diary_journal(
                    "diary_error",
                    f"pending diary day {date} voided: fort "
                    f"rewound to {self._diary_void_after}")
                continue
            try:
                payload = json.loads(path.read_text())
                feed = payload["feed"]
                if not isinstance(feed, dict) \
                        or payload.get("date") != date \
                        or (feed.get("summary") or {}).get("date") \
                        != date:
                    raise ValueError("pending feed date mismatch")
            except Exception as exc:  # noqa: BLE001 - journaled
                try:
                    os.replace(path, path.with_suffix(".json.bad"))
                except OSError:
                    pass
                self._diary_journal(
                    "diary_error",
                    f"pending diary day {date} unreadable "
                    f"({exc}); renamed aside, day not written")
                continue
            if self._enqueue_diary_entry(
                    feed, persisted=path, recovered=True):
                queued += 1
        return queued

    def _diary_worker_main(self) -> None:
        """The single diary writer thread: FIFO, one model call
        at a time, oldest enqueued day first. Exits when
        stopping (queued jobs stay persisted) or when the queue
        drains and a later enqueue restarts it. Every job ends
        exactly one way: entry landed, failure marker landed,
        voided by a rewind, or pending file kept for recovery —
        never silently lost, never written twice."""
        while True:
            with self._diary_cond:
                while not self._diary_queue \
                        and not self._diary_stopping:
                    self._diary_cond.wait()
                if self._diary_stopping:
                    self._diary_cond.notify_all()
                    return
                job = self._diary_queue.popleft()
                self._diary_current_key = job["key"]
            try:
                self._run_diary_job(job)
            except Exception:  # noqa: BLE001 - worker must live
                # _run_diary_job handles writer/marker failures
                # itself; anything escaping it is journaled by
                # the job path already or is a bug — the worker
                # still clears the job below and takes the next.
                self._diary_journal(
                    "diary_error",
                    f"diary worker error on {job['key']}:\n"
                    f"{traceback.format_exc()}")
            finally:
                with self._diary_cond:
                    self._diary_current_key = None
                    self._diary_pending_keys.discard(job["key"])
                    self._diary_cond.notify_all()

    def _run_diary_job(self, job: dict[str, Any]) -> None:
        date = job["date"]
        # LP-24: a rewind proved the fort is before this day —
        # the entry would resurrect a void future. Drop it
        # (journaled) instead of writing.
        if date is not None and self._diary_void_after is not None \
                and self._diary_date_key(date) \
                > self._diary_date_key(self._diary_void_after):
            self._clear_diary_pending(job)
            self._diary_journal(
                "diary_error",
                f"diary write for {date} voided: fort rewound "
                f"to {self._diary_void_after}")
            return
        warn = threading.Timer(
            self._DIARY_SLOW_WARN_S, self._diary_slow_warn,
            args=(job["key"], date))
        warn.daemon = True
        warn.start()
        try:
            self._write_diary_entry(job["feed"])
        except Exception as exc:  # noqa: BLE001 - per-day failure
            warn.cancel()
            self._diary_journal(
                "diary_error",
                f"diary write failed: {exc}\n"
                f"{traceback.format_exc()}")
            # The dated failure marker is the day's record (the
            # synchronous path's semantics): once it lands the
            # pending file clears. A marker failure keeps the
            # pending file so the next start retries the day.
            try:
                from .diary import (failure_reason,
                                    write_failure_marker)
                write_failure_marker(
                    self.state_dir,
                    job["feed"].get("summary") or {},
                    failure_reason(exc, "write"))
            except Exception as exc2:  # noqa: BLE001
                self._diary_journal(
                    "diary_error",
                    f"gap marker write failed: {exc2}; pending "
                    f"diary day {date or job['key']} kept for "
                    "recovery on next start")
                return
            self._clear_diary_pending(job)
            return
        warn.cancel()
        self._clear_diary_pending(job)

    def _diary_slow_warn(self, key: str,
                         date: Optional[str]) -> None:
        with self._diary_cond:
            if self._diary_current_key != key:
                return
            depth = len(self._diary_queue)
        self._diary_journal(
            "diary_error",
            f"diary write for {date or key} still running after "
            f"{self._DIARY_SLOW_WARN_S:.0f}s; planner tick and "
            f"daemon stop are unaffected, {depth} day(s) queued "
            "behind it in order")

    def _clear_diary_pending(self, job: dict[str, Any]) -> None:
        path = job.get("pending_path")
        if path is None:
            return
        try:
            Path(path).unlink()
        except OSError:
            pass

    def _write_diary_entry(self, feed: dict[str, Any]) -> None:
        """Write one day's AI diary entry (model call + store).
        Runs ONLY on the diary worker thread — never on a
        planner tick, never joined by stop(). Raises the
        writer's exception; _run_diary_job journals it and
        writes the failure marker."""
        from .diary import write_ai_entry
        from .freeinference import FreeInferenceClient
        # Diary model is DeepSeek, not the client's
        # qwen3.6-35b default (Mikey 2026-12-03:
        # re-enabled the diary to see how DeepSeek
        # handles it). It stays deepseek-v4-flash even
        # though the decider's primary leg is now
        # qwen4-35b-a3b (2026-12-11) — a separate
        # choice; note it draws on the same shared
        # $2/day FreeInference quota as both decider
        # legs.
        write_ai_entry(
            FreeInferenceClient("deepseek-v4-flash"),
            feed, self.state_dir)

    def _briefing_offerings(self) -> Optional[dict[str, Any]]:
        """R2-28 briefing fold-in for this tick's snapshot:
        promoted skills / deviation lessons / synthesis lines
        per briefing kind (reflection.briefing_offerings).
        A corrupt store degrades to no offerings and journals
        once per distinct error -- never a dead tick, never
        silent."""
        try:
            from .reflection import briefing_offerings
            offerings = briefing_offerings(self.state_dir)
        except Exception as exc:  # noqa: BLE001 - degrade
            message = f"{type(exc).__name__}: {exc}"
            if message != getattr(
                    self, "_offerings_last_error", None):
                self._offerings_last_error = message
                try:
                    self.journal.log_event(
                        "reflection_error",
                        f"briefing offerings unavailable: "
                        f"{message}")
                except Exception:  # noqa: BLE001
                    pass
            return None
        self._offerings_last_error = None
        return offerings or None

    def _record_snapshot(self, state: dict[str, Any]
                         ) -> Optional[str]:
        """Build the per-tick assembled snapshot (milestone 5) and
        record it in the State Store: diff baselines, daily trend +
        unit-history samples, and deaths from the recent UNIT_DEATH
        events. Areas + survey come from the server's CACHE only —
        a tick never triggers a scan. Failures are logged, never
        fatal to the tick. Returns the assembled snapshot text —
        the model decider builds its prompt from this text (LLM
        live play, step 2), never re-assembling — or None when
        the snapshot failed.
        """
        from .assembler import (LOOP_PATTERN_WINDOW, assemble,
                                detect_loop_patterns,
                                MODEL_EVENT_WINDOW,
                                sample_daily_days,
                                work_queue_summary)
        areas = None
        survey_data = None
        surface_z = None
        cache = getattr(self.server, "spatial_cache", None) \
            if self.server is not None else None
        if cache:
            # The areas cache holds the full derivation dict; the
            # assembler takes the areas LIST (passing the dict made
            # _areas slice a dict: KeyError slice(None, 15, None)).
            areas = (cache.get("areas") or {}).get("areas")
            # LP-10: the assembler needs the pinned surface level
            # for the 'on the surface' attention test — the HTTP
            # route passes it from the same cache, the tick snapshot
            # did not, so _where got None and returned "".
            surface_z = (cache.get("areas") or {}).get("surface_z")
            survey_data = cache.get("survey")
        detector = self.poller.detector if self.poller is not None \
            else None
        # R2-1 intervention: the planner's active loop blocks ride
        # the snapshot (Attention, priority 1) so the model sees
        # what is blocked and why instead of repeating it. The
        # planner may be None before start(); then no loop has been
        # detected and the section is simply absent.
        loops = (self.planner.loop_warnings()
                 if self.planner is not None else None)
        # Throughput step E: the deferred queue rides the
        # snapshot as the Work queue section — the decisions the
        # action cap held back. The snapshot is recorded BEFORE
        # planner.tick runs below, so this is the previous
        # tick's queue, the same convention as the History
        # section's previous ticks' decisions. A missing planner
        # (before start) means no queue has been built and the
        # section renders unavailable, never a failed tick.
        deferred = None
        if self.planner is not None:
            try:
                deferred = self.planner.deferred_queue()
            except Exception:  # noqa: BLE001 - no queue
                deferred = None
        # Decider-queued-backoff (2026-12-02): the planner's
        # backoff rides the snapshot as the Blocked section —
        # the goals the execute loop will refuse with status
        # "backoff", which the model kept proposing because it
        # could not see them (S1 decision 544). Same previous-
        # tick convention as the Work queue: the snapshot is
        # recorded BEFORE planner.tick runs below. A missing
        # planner (before start) means no backoff has been
        # built and the section renders unavailable, never a
        # failed tick.
        blocked = None
        if self.planner is not None:
            try:
                blocked = self.planner.blocked_goals()
            except Exception:  # noqa: BLE001 - no backoff
                blocked = None
        # Stuck-job visibility (2026-12-02): the diagnoser's
        # currently-stuck jobs ride the snapshot as the Stuck
        # jobs section — the model kept re-designating the same
        # gather box (S1 decisions 596/599/604/606) believing
        # the GatherPlants jobs were working, because it could
        # not see job_stuck. Same previous-tick convention as
        # the Work queue and Blocked: the snapshot is recorded
        # BEFORE _diagnose_suspended_jobs runs below, so this
        # is the previous tick's stuck set. A missing diagnoser
        # means no diagnosis has been made and the section
        # renders unavailable, never a failed tick.
        stuck = None
        try:
            stuck = self._suspended_jobs.stuck_now()
        except Exception:  # noqa: BLE001 - no diagnosis
            stuck = None
        # LP-13: ghosts for the snapshot's attention items. Live
        # observation first (find_ghosts, needs the D1 profession
        # read); when it sees nothing, fall back to recent report
        # text, then to the journal-seeded names from start(). The
        # fallback is a fallback, NOT a union: a ghost laid to
        # rest stays in the journal forever, so unioning the
        # seeded names would keep targeting the dead after they
        # are at rest. Cached for the planner tick below.
        try:
            from .slab import find_ghosts, parse_ghost_announcement
            _live_ghosts = find_ghosts(state)
            if _live_ghosts:
                self._ghosts_cache = _live_ghosts
            else:
                _names: list[str] = []
                _seen: set[str] = set()
                for _ev in self._recent_events:
                    if _ev.get("type") != "report":
                        continue
                    _name = parse_ghost_announcement(
                        (_ev.get("data") or {}).get("text"))
                    if _name and _name not in _seen:
                        _names.append(_name)
                        _seen.add(_name)
                if not _names:
                    _names = sorted(self._ghost_names)
                self._ghosts_cache = [
                    {"id": None, "name": _n, "race": None,
                     "pos": None} for _n in _names]
        except Exception:  # noqa: BLE001 - no ghosts is "no item"
            self._ghosts_cache = []
        try:
            # P1 (LLM live play, info-delivery review L1): the
            # snapshot's History and Events sections were dead in
            # production — no caller passed decisions=/events=, so
            # every tick rendered "no decisions recorded yet" /
            # "nothing new" while the journal held every decision
            # with its outcome and the bus held the last 200
            # events. The journal rows are newest-first;
            # _history renders the LAST two, so reverse to
            # chronological first or it would show the two oldest
            # of the three. A journal fetch failure degrades to
            # None (the old empty sections), never to a dead tick.
            # This snapshot is recorded BEFORE planner.tick runs
            # below, so the decisions shown are the previous
            # ticks' — exactly the cross-tick memory the model
            # needs. The planner's decision logic is untouched.
            _decisions = None
            _journal = getattr(self, "journal", None)
            if _journal is not None:
                try:
                    _decisions = list(reversed(
                        _journal.recent_decisions(limit=3)))
                except Exception:  # noqa: BLE001 - empty history
                    _decisions = None
            # M1 (error surfacing): the loop-pattern detector
            # reads a wider journal window than History's 3 rows
            # (the S1 re-mark loop spanned 14+ designations) and
            # the pattern lines ride the History section, so the
            # live decider sees a repeated successful-but-futile
            # designation. A fetch failure degrades to None (no
            # pattern lines), never to a dead tick — the same
            # contract as the history fetch above.
            _patterns = None
            if _journal is not None:
                try:
                    _patterns = detect_loop_patterns(
                        _journal.recent_decisions(
                            limit=LOOP_PATTERN_WINDOW))
                except Exception:  # noqa: BLE001 - no patterns
                    _patterns = None
            # M3 + M4 (error surfacing): the journal's recent
            # daemon events ride the snapshot as the History
            # section's REJECTED lines + fallback notice — the
            # same fetch shape as the decisions above
            # (newest-first, the assembler filters by kind and
            # tick). A fetch failure degrades to None (no
            # lines), never to a dead tick.
            _model_events = None
            if _journal is not None:
                try:
                    _model_events = _journal.recent_events(
                        limit=MODEL_EVENT_WINDOW)
                except Exception:  # noqa: BLE001 - no lines
                    _model_events = None
            _recent = getattr(self, "_recent_events", None)
            _events = list(_recent) if _recent else None
            # Decider information (2026-12-02): the live snapshot
            # used to assemble WITHOUT placement, sites, or the
            # dig site — the HTTP route passed them, the daemon
            # did not, so the live model saw "Placement:
            # unavailable" on every tick, the still-build
            # suggestion had no coordinate, and the model guessed
            # build tiles (the wagon tile, stale occupancy, the
            # FarmPlot #10 overlap) and digs it could not see.
            # The caches below are the previous tick's (this
            # snapshot is recorded before planner.tick runs, the
            # same convention as History and the Work queue):
            # placement is refreshed every tick by _derive_sites
            # and the dig site only changes when digging
            # progresses, so one tick of staleness cannot
            # mislead — and every build action re-verifies its
            # site at build time anyway. live=True makes the
            # suggestion name catalog actions (queue_job) instead
            # of the composed tasks (runnable live since G6).
            # R3-P2-2: the Journal's durable death refutations
            # for the SURVIVAL block's recent-death line (the
            # same reader the planner tick uses below) — a
            # failure degrades to no refutations, never a dead
            # snapshot.
            _refuted = None
            try:
                from .death_backfill import journal_refuted_deaths
                _refuted = journal_refuted_deaths(self.journal)
            except Exception:  # noqa: BLE001 - no refutations
                _refuted = None
            try:
                _manager_present = self._manager_present()
            except Exception:  # noqa: BLE001 - None omits, never fatal
                _manager_present = None
            snap = assemble(state, store=self.store,
                            detector=detector, areas=areas,
                            survey=survey_data,
                            trading=self._trading_cache,
                            loops=loops, surface_z=surface_z,
                            ghosts=self._ghosts_cache,
                            decisions=_decisions, events=_events,
                            deferred=deferred, blocked=blocked,
                            placement=self._placement_cache,
                            sites=self._sites_cache,
                            dig_site=self._dig_site,
                            gather_box=self._gather_box,
                            gather_brewable_unmarked=(
                                self._gather_brewable_unmarked),
                            # Blocked sites + picked-out gather
                            # areas (verified-sites-and-gather):
                            # the memories' live records, so the
                            # snapshot lists what not to retry —
                            # the same previous-tick convention
                            # as the placement cache above.
                            blocked_sites=self._blocked_sites.live(),
                            picked_out=self._picked_out_areas.live(),
                            stuck=stuck,
                            patterns=_patterns,
                            model_events=_model_events,
                            # Part (b) v1: the suppression
                            # registry rides the snapshot as the
                            # Suppressed line, the same
                            # previous-tick convention as stuck
                            # (this snapshot is recorded BEFORE
                            # _diagnose_suspended_jobs runs
                            # below) — the model sees which jobs
                            # the harness suspended and what not
                            # to re-queue.
                            suppressed=self
                            .suppressed_jobs_snapshot(),
                            live=True,
                            fort_save_dir=self._vg36c_save_dir or "",
                            refuted_deaths=_refuted,
                            # Affordances (snapshot-affordance-layer):
                            # the previous tick's season plan (the
                            # same convention as the dig site / sites
                            # caches above — the snapshot is recorded
                            # BEFORE this tick's plan is derived) and
                            # the manager verdict. _manager_present
                            # reads the nobles probe, cached per tick,
                            # so this is the same one probe the
                            # planner tick below reuses — never an
                            # extra probe, and the game is paused
                            # here, which the probe requires. A probe
                            # failure reads as None (the families
                            # omit), never a dead tick.
                            farm_plan=getattr(
                                self, "_farm_plan", None),
                            manager_present=_manager_present,
                            animals=getattr(
                                self, "_animals", None),
                            offerings=self._briefing_offerings())

        except Exception as exc:  # noqa: BLE001 - never kill the tick
            self.journal.log_event("snapshot_error",
                                   f"assemble failed: {exc}")
            self._tick_suggestion = None
            return None
        # R2-28 deviation detection: the suggestion in force this
        # tick, stashed for _planner_tick to pass to planner.tick,
        # which journals it (suggestion_offered) before deciding
        # so deviation is computable from the journal alone. The
        # live=True wording is the one the model reads.
        _suggestion = snap.get("suggestion")
        self._tick_suggestion = (
            _suggestion if isinstance(_suggestion, str)
            and _suggestion.strip() else None)
        # Section guard (assemble-section-guard): a section whose
        # builder raised still assembled — as its unavailable
        # line — and the failure rides the snapshot's
        # section_errors. Journal each one as snapshot_error
        # (the same shape as the whole-snapshot failure above),
        # so a degrading section is visible in the journal, not
        # silent. A journal failure here must not kill the tick
        # the snapshot just saved: the snapshot stands either
        # way.
        try:
            for _err in snap.get("section_errors") or []:
                self.journal.log_event(
                    "snapshot_error",
                    f"assemble section {_err.get('section')} "
                    f"failed: {_err.get('error')}")
        except Exception:  # noqa: BLE001 - journaling never kills the tick
            pass
        # HTTP snapshot cache (snapshot-endpoint-intermittent-
        # failure, 2026-12-05): the same tick state assembled a
        # second time in the live=False wording, so GET
        # /v1/snapshot can answer from the tick instead of a
        # fresh collect — the fresh collect takes 30-40 s on a
        # mature fort (scratch 2026-12-05: items 15 s, stocks
        # 10 s, units 8 s, buildings 8 s; full collect 31-40 s),
        # so a 30 s client times out on most attempts while the
        # server is still working, with no server error. The
        # second assemble costs ~0.02 s — the collect is already
        # paid — and assemble never mutates the state, so the
        # same state object assembles twice cleanly. live=False
        # is the wording the route serves (the task/POST
        # suggestion text the M1 driver's stall fallback parses,
        # and the wiki route lines the live variant drops).
        # Final old-code measurement (scratch, 2026-12-05):
        # 18 of 20 attempts timed out at 30 s (4 of 5 with the
        # loop paused, 14 of 15 in ticks 1-3); the 2 that made
        # it took 23-24 s, and 180 s followups all returned 200
        # in 32-84 s — a timeout, not an error.
        # record_baselines=False: a peek that recorded
        # baselines would render every section "unchanged" on
        # the next tick's decider snapshot; accounting_consume
        # =False so the peek cannot eat the decider's M7 line.
        # A peek failure leaves the previous cache in place
        # (labelled with its age by the route), never a dead
        # tick.
        try:
            snap_http = assemble(state, store=self.store,
                                 detector=detector, areas=areas,
                                 survey=survey_data,
                                 trading=self._trading_cache,
                                 loops=loops, surface_z=surface_z,
                                 ghosts=self._ghosts_cache,
                                 decisions=_decisions, events=_events,
                                 deferred=deferred, blocked=blocked,
                                 placement=self._placement_cache,
                                 sites=self._sites_cache,
                                 dig_site=self._dig_site,
                                 gather_box=self._gather_box,
                                 gather_brewable_unmarked=(
                                     self._gather_brewable_unmarked),
                                 blocked_sites=(
                                     self._blocked_sites.live()),
                                 picked_out=(
                                     self._picked_out_areas.live()),
                                 stuck=stuck,
                                 patterns=_patterns,
                                 model_events=_model_events,
                                 suppressed=self
                                 .suppressed_jobs_snapshot(),
                                 live=False,
                                 fort_save_dir=(
                                     self._vg36c_save_dir or ""),
                                 refuted_deaths=_refuted,
                                 accounting_consume=False,
                                 record_baselines=False,
                                 animals=getattr(
                                     self, "_animals", None),
                                 offerings=(
                                     self._briefing_offerings()))
            # loop_tick: the planner loop tick this snapshot
            # was assembled for — the HAL decider's staleness
            # clock (a decision's base_loop_tick is measured
            # against the decider's own per-decide() count,
            # in lockstep with this). _record_snapshot runs
            # BEFORE planner.tick() increments planner.ticks,
            # so the stamp is ticks + 1: the tick about to
            # run, whose decide() reads the same count. A
            # decision from this snapshot is age 1 when the
            # next tick consumes it, stale at age 3. None
            # before the planner exists.
            self._last_http_snapshot = {
                "snap": snap_http,
                "tick": snap_http.get("tick"),
                "loop_tick": (self.planner.ticks + 1
                             if self.planner is not None else None),
                "assembled_at": time.monotonic(),
            }
        except Exception as exc:  # noqa: BLE001 - stale cache stands
            self.journal.log_event(
                "snapshot_error",
                f"http peek assemble failed: {exc}")
        days = sample_daily_days(state, self.store)
        tick = (state.get("status") or {}).get("year_tick")
        # Diary (GOAL.md step 4): when new days are sampled, each
        # day that just ended gets its entry (LP-8 catch-up: a
        # planner tick spans 2-3 day boundaries, so one tick can
        # end several days). The entry is AI-written from the
        # per-dwarf feed (diary.write_ai_entry) — the template
        # renderer is retired from the write path (Mikey: it reads
        # as a list, not a diary entry). Every claim traces to a
        # recorded Store/Journal row via the feed. On model failure
        # the day gets a dated gap marker naming the failure
        # (diary.write_failure_marker, R3-P2-1 — logged, never
        # fatal to the tick); a template list is never written
        # instead.
        # skipped entirely while the flag is off: no feed build,
        # no model call, no gap marker, no diary_error rows from
        # the diary path. The snapshot/history/events wiring
        # above is untouched. Also skipped entirely when
        # diary_writer is "external" (hal-diary-writer): the HAL
        # worker owns diary writes and GAPs through the
        # /v1/diary/* routes, and the daemon must never race it
        # — in external mode the daemon makes no diary model
        # call at all, which is what stops the second
        # FreeInference consumer in the HAL-decider trial.
        # LP-8: no year_tick gate here. ``tick`` is year-LOCAL, so
        # ``tick >= TICKS_PER_DAY`` silently dropped every ended
        # day when a planner tick spanned the year boundary and
        # landed in day 0 of the new year (year_tick < 1200): the
        # days were sampled, no entry or gap marker was written,
        # and the next call's ended list no longer contained them.
        # ``days`` (absolute starts from sample_daily_days, which
        # already validated the clock) is the only gate needed;
        # the per-day ``_d <= 0`` guard below covers day zero.
        if (self.config.diary_enabled
                and self.config.diary_writer == "llm" and days):
            try:
                from .diary import (TICKS_PER_DAY as _TPD,
                                    build_diary_feed,
                                    date_str as _date_str,
                                    date_words as _date_words,
                                    failure_reason,
                                    feed_gap_detail,
                                    feed_is_writable,
                                    merge_driver_record,
                                    write_failure_marker,
                                    write_gap_marker)
                # Diary (GOAL.md step 4): when a new day is sampled, the day
                # that just ended gets its entry. Written via
                # FreeInference on deepseek-v4-flash (Mikey
                # 2026-12-03; was qwen3.6-35b until then) — Free Pi
                # is avoided (Mikey 2026-11-28); the Free Pi diary
                # writes failed every tick with an SSL
                # WRONG_VERSION_NUMBER error (live, 2026-11-29).
                # The model call itself lives in _write_diary_entry
                # on the async diary worker (LP-18); this block
                # only builds feeds and enqueues them.
                from .clock import year_tick_of
                from .store import TICKS_PER_YEAR
                # LP-8: days are absolute day starts and INCLUDE
                # the current (not yet ended) day. The diary owes
                # an entry for every sampled day that has ended:
                # all sampled days except the current one — AND
                # the day before the first newly sampled day. That
                # day was sampled in a previous call (as that
                # call's current day) and its entry is due now; in
                # steady state (one boundary per call) it is the
                # ONLY write — without it the diary would never
                # write at all (caught by the coordinator before
                # any boundary crossed on the first deploy). A
                # catch-up can cross a year boundary, so each
                # day's year-local start AND year are derived
                # from its absolute start, never from the live
                # status (which is the current year's). The
                # writability guard is the backstop for a pre-day
                # with no data (reload / cap-drop): it is skipped,
                # never invented.
                fort = (state.get("status") or {}).get("fort_name") or ""
                save_dir = (state.get("status") or {}).get("save_dir") or ""
                ended = [days[0] - _TPD] + days[:-1]
                for _i, _d in enumerate(ended):
                    if _d <= 0:
                        continue
                    feed = None
                    prev_start = None
                    year = None
                    try:
                        prev_start = year_tick_of(_d)
                        year = _d // TICKS_PER_YEAR
                        feed = build_diary_feed(
                            self.store, self.journal, prev_start,
                            fort, year, save_dir,
                            state_dir=self.state_dir,
                            watch_log_path=self.watch_log,
                            run_logs_dir=self.repo_dir / "logs")
                        # Fresh stocks from this tick's full paused
                        # collect (audit R8): the trigger has no
                        # driver stocks to merge, so without this
                        # the entry's numbers come from the Store's
                        # single 04-01 trend sample for every later
                        # day. Best-effort: a missing stocks
                        # section leaves the trend in place, and
                        # the writability guard below judges it.
                        # Merge ONLY for the most recent ended day
                        # (the sample at `now` IS that day's end
                        # state). Older catch-up days keep their
                        # backfilled trend rows; merging today's
                        # numbers onto them would misdate the
                        # stocks.
                        if _i == len(ended) - 1:
                            stocks = state.get("stocks") or {}
                            fresh_end: dict[str, Any] = {}
                            for key, field in (
                                    ("drink", "drink_units"),
                                    ("food", "food_units"),
                                    ("wood", "wood_units"),
                                    ("stone", "stone_units")):
                                val = stocks.get(field)
                                if isinstance(val, int):
                                    fresh_end[key] = val
                            pop = (state.get("status") or {}).get(
                                "population")
                            if isinstance(pop, int):
                                fresh_end["population"] = pop
                            if fresh_end:
                                merge_driver_record(
                                    feed["summary"],
                                    stocks_end=fresh_end)
                                feed["summary"]["stocks_source"] = \
                                    "fresh"
                        # Skip, never write from stale (audit R2): a day
                        # with no fresh per-dwarf record, no usable lite
                        # record, no decisions and only trend stocks is
                        # logged and skipped, not handed to the model.
                        writable, why = feed_is_writable(feed)
                        if not writable:
                            self.journal.log_event(
                                "diary_error",
                                f"diary write skipped: {why}")
                            # LP-8: a dated gap marker beats silent
                            # absence — after a restart the feed
                            # goes stale and whole days skip
                            # (diary_errors 3696/3698). The marker
                            # names what was missing; a later real
                            # entry for the date replaces it.
                            write_gap_marker(
                                self.state_dir, feed["summary"],
                                feed_gap_detail(feed))
                        else:
                            # LP-18 fully async: the tick only
                            # enqueues the built feed (persisted
                            # first for restart recovery); the
                            # single FIFO diary worker owns the
                            # model call, so a slow/streaming
                            # writer never blocks this tick.
                            # Writer failures journal + mark on
                            # the worker, exactly as the old
                            # per-day except path did; feed-build
                            # failures still land below.
                            self._enqueue_diary_entry(feed)
                    except Exception as exc:  # noqa: BLE001 - per-day
                        # LP-15: log the traceback, not just the
                        # message — "tuple index out of range"
                        # names no raising site. One day's failure
                        # never kills the later days.
                        self.journal.log_event(
                            "diary_error",
                            f"diary write failed: {exc}\n"
                            f"{traceback.format_exc()}")
                        # R3-P2-1: a failed day leaves a dated gap
                        # marker naming the failure, so the diary's
                        # date sequence stays complete and a reader
                        # can tell a failed day from a quiet one.
                        # Best-effort: a marker write that itself
                        # fails is logged, never fatal to the tick.
                        # write_failure_marker never overwrites an
                        # entry the day already has — a failure
                        # after the entry landed leaves the entry
                        # in place, and a marker already there
                        # stands. A feed that never built has no
                        # summary, so the marker is dated from the
                        # day's own tick instead.
                        try:
                            if prev_start is not None \
                                    and year is not None:
                                if feed is None:
                                    summary = {
                                        "date": _date_str(prev_start,
                                                          year),
                                        "date_words": _date_words(
                                            prev_start, year),
                                        "fort_name": fort}
                                    reason = failure_reason(
                                        exc, "feed")
                                else:
                                    summary = feed["summary"]
                                    reason = failure_reason(
                                        exc, "write")
                                write_failure_marker(
                                    self.state_dir, summary, reason)
                        except Exception as exc2:  # noqa: BLE001
                            # Best-effort marker: log, never kill
                            # the tick.
                            self.journal.log_event(
                                "diary_error",
                                f"gap marker write failed: {exc2}")
            except Exception as exc:  # noqa: BLE001 - never kill tick
                # LP-15: log the traceback, not just the message —
                # "tuple index out of range" names no raising site.
                self.journal.log_event(
                    "diary_error",
                    f"diary write failed: {exc}\n"
                    f"{traceback.format_exc()}")
        try:
            # Fort attribution (2026-12-04): the snapshot's
            # collect carries the loaded save dir — the death's
            # fort. '' when the collect has none (DF loading):
            # the Store records the death unattributed and the
            # diary falls back to the year filter.
            self._record_recent_deaths(
                tick,
                year=(state.get("status") or {}).get("year"),
                fort=(state.get("status") or {}).get("save_dir")
                or "")
        except Exception as exc:  # noqa: BLE001 - never kill tick
            # Death recording killed 8 planner ticks (2026-12-02,
            # daemon_error 2026, 2027, 2193, 2194, 2221, 2222,
            # 2226, 2255): diagnose_death assumed the reports were
            # plain strings (that reports path is gone since the
            # 2026-12-05 cross-unit fix). This method promises
            # failures are
            # logged, never fatal to the tick — a death-recording
            # failure is journaled here (with the traceback,
            # LP-15) and the tick continues.
            self.journal.log_event(
                "death_record_error",
                f"death recording failed: {exc}\n"
                f"{traceback.format_exc()}")
        # Fortress history (wiring point 1): the season-boundary
        # write goes here, after the deaths are recorded (so a death
        # in the ending season is in the record) and after the full
        # collect (so the stocks/population are this tick's). The
        # last full state is kept for the run-end partial write.
        self._last_full_state = state
        self._write_season_if_ended(state)
        self.journal.log_event(
            "snapshot",
            f"tick {tick}: {snap['tokens']} tokens, "
            f"cuts={','.join(snap['cuts']) or 'none'}",
            tick=tick if isinstance(tick, int) else None)
        # THR-E observability (2026-12-14): the rendered Work
        # queue was not journaled, so bar (1) counts-match and
        # bar (2) ages-advance could only be checked by a live
        # snapshot read on the right tick (thr-measure/thr-eb).
        # Journal the rendered queue's shape with the snapshot:
        # pending total, oldest age, per-domain count/oldest.
        # `deferred` is exactly the list the assembler rendered
        # (previous tick's queue); None renders unavailable and
        # journals as null, never as zero pending.
        _wq = work_queue_summary(deferred)
        self.journal.log_event(
            "workqueue_render", json.dumps(_wq),
            tick=tick if isinstance(tick, int) else None)
        # The assembled text, for the model decider (LLM live
        # play, step 2): _planner_tick passes it to planner.tick
        # as snapshot_text. A non-string text reads as no
        # snapshot, never as a guessed one.
        text = snap.get("text")
        return text if isinstance(text, str) else None

    def _ground_levels(
            self, state: dict[str, Any],
            areas: Optional[dict[str, Any]]
            ) -> tuple[Optional[tuple[int, int]], list[int]]:
        """Candidate ground levels, best first, and the fort centre
        for distance scoring — one definition shared by the dig
        site and the gather box, so they cannot drift apart.

        First is placement_anchor's level (the ground building z —
        the highest corroborated building z, spatial
        .ground_building_z); second is the areas' surface_z (the
        same definition, via spatial._surface_z, usually agreeing
        with the anchor — it is kept because the areas cache can
        be newer or older than this tick's state). Third is the
        modal building z: the dug-in level itself stays probed, so
        the gather box's richness comparison arbitrates between
        the levels instead of trusting the first guess blindly —
        if the anchor ever overshoots (a tower above the surface),
        the shrubs at the true surface still get probed and win.
        Fourth is the highest building z: a lone surface building
        cannot corroborate its level (ground_building_z falls back
        to the modal), but its shrubs are still worth probing —
        the gather box picks the richest level, so an extra probe
        costs one probe per tick only when the max differs from
        the anchor. The areas' level alone is not trusted: it is
        pinned by Store.earliest_unit_z, and after a
        clear_timeline reload the unit_history window starts
        mid-game, so it pins whatever level a citizen happened to
        stand on (live 2026-11-29: 170 while the fort lives at
        175, LP-10). A level is validated (int, not bool) before
        it is listed; placement_anchor raising ValueError just
        means no anchor level, never a crash."""
        from . import placement as placement_mod
        from . import spatial as spatial_mod
        centre: Optional[tuple[int, int]] = None
        levels: list[int] = []

        def _add(z: Any) -> None:
            if (isinstance(z, int) and not isinstance(z, bool)
                    and z not in levels):
                levels.append(z)

        try:
            (cx, cy), anchor_z, _from = placement_mod.placement_anchor(
                state, areas)
            centre = (cx, cy)
            _add(anchor_z)
        except ValueError:
            pass
        if isinstance(areas, dict):
            _add(areas.get("surface_z"))
        buildings = ((state.get("buildings") or {}).get("list")) or []
        _add(spatial_mod.modal_building_z(buildings))
        _add(spatial_mod.max_building_z(buildings))
        return centre, levels

    def _derive_dig_site(self, state: dict[str, Any]
                         ) -> Optional[dict[str, Any]]:
        """Memoised dig-site derivation for ONE collect.

        The tick derived the identical site up to 3-4x from the
        same paused collect (stairwell strand check, cold
        warm-up, _derive_sites score context, planner.tick
        argument), each re-running the column-class probes
        (pre-snapshot-latency). The memo is keyed on the state
        OBJECT (strong ref held, so no id reuse) + planner
        tick + an input fingerprint (buildings, citizen
        positions, areas): every same-tick caller passes the
        tick's one collect dict, while a fresh collect (next
        tick, the get_placement route) is a different object
        and always
        re-derives -- tile classes are never served across a
        world advance. Hits return a copy and restore
        self._dig_site to a copy, matching the impl's side
        effect without sharing a mutable dict."""
        planner_tick = self._planner_tick_count()
        # Input fingerprint: the derivation reads buildings,
        # citizen positions (ground levels), and the areas
        # cache. Any of those changing -- including an in-place
        # mutation of the same state dict -- misses. A
        # malformed fingerprint disables the memo entirely
        # (fail open to deriving, the pre-memo behaviour).
        cache = getattr(self.server, "spatial_cache", None) \
            if getattr(self, "server", None) is not None else None
        areas = cache.get("areas") if cache else None
        citizens = (state.get("units") or {}).get("citizens") \
            if isinstance(state, dict) else None
        citizens_fp = None
        if isinstance(citizens, list) and all(
                isinstance(c, dict)
                and _cache_pos(c.get("pos"), 3) is not None
                for c in citizens):
            citizens_fp = tuple(
                _cache_pos(c.get("pos"), 3) for c in citizens)
        key = None
        buildings_fp = _buildings_fingerprint(state)
        areas_fp = _areas_fingerprint(areas) \
            if isinstance(areas, dict) else None
        if (buildings_fp is not None and citizens_fp is not None
                and areas_fp is not None):
            key = (buildings_fp, citizens_fp, areas_fp)
        memo = getattr(self, "_dig_site_memo", None)
        if (key is not None and isinstance(memo, dict)
                and memo.get("state") is state
                and memo.get("planner_tick") == planner_tick
                and memo.get("key") == key):
            value = copy.deepcopy(memo.get("value"))
            self._dig_site = copy.deepcopy(value)
            return value
        started = time.monotonic()
        try:
            value = self._derive_dig_site_uncached(state)
        finally:
            self._record_probe_ms("dig_site", started)
        self._dig_site_memo = {
            "state": state, "planner_tick": planner_tick,
            "key": key, "value": copy.deepcopy(value)} \
            if key is not None else None
        return value

    def _derive_dig_site_uncached(self, state: dict[str, Any]
                                  ) -> Optional[dict[str, Any]]:
        """The planner's dig site, derived from the areas (never
        hardcoded): the Surface area + the fort centre (the median
        citizen position) + the surface z. Returns None when the
        areas are not cached yet — the planner then does not dig
        rather than digging blind. Failures are None, never fatal
        to the tick.

        Ground level: the first candidate from _ground_levels
        (placement_anchor's ground level — the highest
        corroborated building z — areas.surface_z second). The
        areas' level alone is not trusted (LP-10: live
        2026-11-29 it pinned 170 while the fort lives at 175,
        and the gate refused every dig there: "tile at z170 is
        stone, not a floor"). The modal building z was the anchor
        before VG-53 and is the same failure on a dug-in fort
        (live on Udibendok it pinned 49 while the surface is 50);
        the modal now rides only as a later _ground_levels
        candidate for the gather probe, never as the dig level."""
        from . import digging
        from . import spatial as spatial_mod
        cache = getattr(self.server, "spatial_cache", None) \
            if self.server is not None else None
        areas = cache.get("areas") if cache else None
        # An empty areas list is cold, not warm (poisoned
        # 2026-12-06: the start-time warm cached the empty
        # derivation as a truthy dict) — return None early
        # instead of deriving from no areas.
        if not spatial_mod.areas_cache_usable(areas):
            self._dig_site = None
            return None
        _centre, levels = self._ground_levels(state, areas)
        if not levels:
            self._dig_site = None
            return None
        # The fort centre is the Surface area's bbox centre (the
        # embark centre, where the wagon lands) — NOT the median
        # citizen position. The citizens scatter (gathering, fishing)
        # and the median drifts to the map edge: verified live, the
        # median was (53, 9) while the fort is at (97, 97), and the
        # workshop sites derived from it landed on WALL tiles at
        # y=0. The bbox centre is stable and correct.
        centre = _fort_centre(areas)
        if centre is None:
            self._dig_site = None
            return None
        # Ground-level overshoot (dig-ok1, 2026-12-04, live
        # scratch): _ground_levels' first candidate is the
        # highest corroborated building z — on a hilly embark the
        # beds/stockpile on a hill terrace corroborate a level
        # ABOVE the fort centre's ground, so the stair lands in
        # open air and the dig fails every tick forever ("tile at
        # z176 is air", stone 0, zero designations). A ground
        # level is only real at the stair tile itself, so try
        # each candidate level in order and take the first whose
        # stair tile is standable solid ground (floor/soil/stone/
        # mineral, or passage for an already-dug stair). An
        # unreadable column skips the level; when no level
        # validates but one was unreadable, the old first level
        # stands and the site check is the backstop (the pre-fix
        # behaviour). When every level is definitively open or
        # hazardous, there is no dig site: return None instead of
        # emitting a doomed dig every tick — the planner then logs
        # "no derived dig site" and the prerequisite chain holds
        # the build with that reason. The candidate list itself
        # can converge on the wrong level (anchor, areas, modal
        # and max all read 176 once most buildings sit on the
        # hill), so when no candidate validates, the centre
        # column itself is the fallback: the highest ground-class
        # level in the Surface area's z-range at the fort centre
        # is the ground at that tile, whatever the buildings say.
        # G3: the buildings list rides along so the derivation
        # skips tiles a building stands on — the clamped centre
        # is the embark centre, where the wagon lands, and
        # deriving the wagon tile retries a doomed dig forever.
        # A missing / malformed buildings section is None (no
        # building data): the old centre stands.
        _bldgs = state.get("buildings")
        _bldgs = _bldgs.get("list") \
            if isinstance(_bldgs, dict) else None
        site = None
        _site_classes: dict[int, Optional[str]] = {}
        _unreadable = False

        def _try_level(_z: int):
            """(site, classes) for one candidate level, or None
            when the level cannot host the stair. An unreadable
            column marks _unreadable (nonlocal) and skips the
            level; a definitively open/hazardous stair tile just
            fails the level."""
            nonlocal _unreadable
            try:
                _cand = digging.derive_dig_site(
                    areas, centre, _z, buildings=_bldgs)
            except Exception:  # noqa: BLE001 - try the next level
                return None
            try:
                _cls = digging.column_classes_at(
                    self.client, _cand["stairs"][0],
                    _cand["stairs"][1],
                    [_cand["stairs"][2], _cand["room"][2]])
            except Exception:  # noqa: BLE001 - unreadable level
                _unreadable = True
                return None
            _stair_cls = _cls.get(_cand["stairs"][2])
            if _stair_cls is None:
                _unreadable = True
                return None
            if _stair_cls not in _DIG_STAIRS_GROUND_CLASSES:
                return None
            return _cand, _cls

        def _column_ground_level() -> Optional[int]:
            """The highest ground-class level in the Surface
            area's z-range at the fort centre, or None. One
            column read covers the whole range; the column is
            the ground truth for this tile, so it recovers the
            level when every building-derived candidate is
            wrong."""
            _area_list = areas.get("areas") or []
            _surf = next((a for a in _area_list
                          if isinstance(a, dict)
                          and a.get("kind") == "surface"), None)
            if _surf is None:
                return None
            _bbox = _surf.get("bbox") or {}
            _z0, _z1 = _bbox.get("z0"), _bbox.get("z1")
            if (not isinstance(_z0, int) or isinstance(_z0, bool)
                    or not isinstance(_z1, int)
                    or isinstance(_z1, bool) or _z1 < _z0):
                return None
            try:
                _col = digging.column_classes_at(
                    self.client, centre[0], centre[1],
                    list(range(_z0, _z1 + 1)))
            except Exception:  # noqa: BLE001 - no column fallback
                return None
            for _z in range(_z1, _z0 - 1, -1):
                if _col.get(_z) in _DIG_STAIRS_GROUND_CLASSES:
                    return _z
            return None

        for _z in levels:
            _hit = _try_level(_z)
            if _hit is not None:
                site, _site_classes = _hit
                break
        if site is None and not _unreadable:
            _col_z = _column_ground_level()
            if _col_z is not None and _col_z not in levels:
                _hit = _try_level(_col_z)
                if _hit is not None:
                    site, _site_classes = _hit
        if site is None:
            if not _unreadable:
                self._dig_site = None
                return None
            try:
                site = digging.derive_dig_site(
                    areas, centre, levels[0], buildings=_bldgs)
            except Exception:  # noqa: BLE001 - no site is "no dig"
                self._dig_site = None
                return None
        surface_z = site["surface_z"]
        # Cache it: the HTTP route injects the planned entrance
        # into dig actions from here (§7.2 gate).
        # Stage the dig on the live tile classes (LP-10, 2026-11-29):
        # the derivation used to always return the stairs, so once
        # the LP-1 stair was dug at (95, 95, 175) every later dig
        # targeted the same already-dug tile and the gate refused
        # it ("passage, not a floor") while the 7x7 room below sat
        # undug (soil). The sequence is FARMING.md's (verified live
        # 2026-11-27): down-stair, then up-stair on the tile
        # directly below (the miner stands on the down-stair above
        # and carves it), then the room in strips flanking the stair
        # column. One column read at the stairs (x, y) covers both
        # levels: a "floor" stair tile means stage "stairs"; a dug
        # stair ("passage") with solid ground below means stage
        # "upstairs"; a dug stair with the landing open below means
        # stage "room". An unreadable column defaults to "stairs":
        # the gate is the backstop and refuses a wrong guess as a
        # precondition, never a crash.
        # The level loop above already read this column for the
        # accepted level — reuse it instead of reading twice. A
        # fallback site (unreadable columns) reads it here, as
        # before.
        if _site_classes:
            classes = _site_classes
        else:
            try:
                classes = digging.column_classes_at(
                    self.client, site["stairs"][0], site["stairs"][1],
                    [site["stairs"][2], site["room"][2]])
            except Exception:  # noqa: BLE001 - unknown stage is "stairs"
                classes = {}
        stair_cls = classes.get(site["stairs"][2])
        room_cls = classes.get(site["room"][2])
        _open = ("floor", "passage", "air", "open space", "open sky",
                 "cavern space")
        if stair_cls == "passage" and room_cls in _open:
            site["stage"] = "room"
            site["reason"] += ("; stair and landing dug, digging the "
                               "room out next")
            # The room is the largest §7.2-clean rectangle beside
            # the stair (derive_room_box): ~50 gate checks, so it
            # runs once per stage transition and is cached — the map
            # only changes when tiles are dug.
            cached = self._dig_site
            room = None
            if (isinstance(cached, dict)
                    and cached.get("stairs") == site["stairs"]
                    and cached.get("stage") == "room"
                    and isinstance(cached.get("room"), (list, tuple))
                    and len(cached["room"]) == 6):
                room = tuple(cached["room"])
            else:
                try:
                    room = digging.derive_room_box(
                        self.client, site["stairs"], surface_z,
                        entrance=(site["stairs"][0], site["stairs"][1]))
                except Exception:  # noqa: BLE001 - no room is exhausted
                    room = None
            if room is None:
                self._dig_site = None
                return None
            # A dug-out room centre means the site is exhausted: a
            # fully dug room must not be re-designated every tick.
            cx = (room[0] + room[3]) // 2
            cy = (room[1] + room[4]) // 2
            try:
                centre = digging.column_classes_at(
                    self.client, cx, cy, [room[2]]).get(room[2])
            except Exception:  # noqa: BLE001 - unknown is "not done"
                centre = None
            if centre in _open:
                # LP-13 deep-stone dig: the room is dug out,
                # so the shallow site is exhausted — but the stair
                # column is known and the room below (one level
                # down) is undug stone. Mark the site deep and keep
                # returning it; the planner's deep branch takes
                # over. deep_stage is derived fresh every tick from
                # the tile classes at the deep column (see
                # _deep_advance). When the deep room centre reads
                # open the deep site is exhausted for real: return
                # None and clear the cache so a later stone
                # shortage re-derives cleanly.
                site["deep"] = True
                site["room"] = room
                cached = self._dig_site
                if (isinstance(cached, dict)
                        and cached.get("stairs") == site["stairs"]
                        and cached.get("deep") is True):
                    site["deep_stage"] = cached.get("deep_stage")
                    site["deep_room"] = cached.get("deep_room")
                    site["deep_xy"] = cached.get("deep_xy")
                else:
                    site["deep_stage"] = None
                # LP-13 deep-stone fix (2026-11-29, decision
                # 1034): the deep down-stair cannot go on the
                # stair column — the landing reads "passage" and
                # the designation refuses it. It goes on a
                # room-floor tile beside the stair; derive it once
                # (nearest floor tile in the room box) and keep
                # it for the whole deep dig. No floor tile means
                # the deep dig cannot start — exhausted, not blind.
                # Building-occupied room tiles (the underground
                # farm plot above all) are not diggable floor:
                # their tiles read "floor" and the game cancels
                # the designation (live scratch 2026-12-13,
                # FarmPlot #17 over the deep column). A cached
                # deep_xy that a building now stands on is
                # re-derived, never retried.
                _room_z = site["room"][2]
                _occupied = set()
                _bld = state.get("buildings")
                _bld = (_bld.get("list")
                        if isinstance(_bld, dict) else _bld)
                for _b in (_bld or []):
                    if not isinstance(_b, dict) \
                            or _b.get("z") != _room_z:
                        continue
                    try:
                        for _x in range(int(_b["x1"]),
                                        int(_b["x2"]) + 1):
                            for _y in range(int(_b["y1"]),
                                            int(_b["y2"]) + 1):
                                _occupied.add((_x, _y))
                    except (KeyError, TypeError, ValueError):
                        continue
                if site.get("deep_xy") is not None and tuple(
                        site["deep_xy"]) in _occupied:
                    site["deep_xy"] = None
                    site["deep_stage"] = None
                if site.get("deep_xy") is None:
                    from .stone_dig import deep_column_tile

                    def _class_at(x, y, z):
                        try:
                            return digging.column_classes_at(
                                self.client, x, y, [z]).get(z)
                        except Exception:  # noqa: BLE001 - unreadable
                            return None

                    site["deep_xy"] = deep_column_tile(
                        site["room"], site["stairs"], _class_at,
                        occupied=_occupied)
                    if site["deep_xy"] is None:
                        self._dig_site = None
                        return None
                if self._deep_advance(site, state):
                    self._dig_site = None
                    return None
                # Shelter stage is DERIVED, never assumed from
                # deep: the shallow room being dug out says
                # nothing about the shelter doorway/room beside
                # the stair landing. Assuming "dug" here sent
                # the live fort's door build at a WALL tile
                # (96,95,54, decision 548 ok=0) and the route
                # never dug the doorway — a doorless camp with
                # a banned build_door goal.
                self._derive_shelter_geometry(site)
                self._dig_site = site
                return site
            site["room"] = room
        elif stair_cls == "passage":
            site["stage"] = "upstairs"
            site["reason"] += ("; stair dug, carving the up-stair "
                               "below it next")
        else:
            site["stage"] = "stairs"
        if site["stage"] == "room":
            self._derive_shelter_geometry(site)
        self._dig_site = site
        return site

    def _derive_shelter_geometry(self, site: dict[str, Any]) -> None:
        """Sealable-shelter direction + stage on the dig site.

        The planner's shelter route digs a doorway tile beside
        the stair landing, then the 3x3 room behind it; the
        shallow stage ("room") cannot tell those apart, and
        the direction matters: east of the clean-base stair
        the room breaches open sky on the hill slope and the
        dig gate refuses it (live 2026-12-12). Probe each
        direction's doorway+room tiles with the dig gate
        itself (check_dig_site, mode "dig" — already-open
        tiles count as pass, they are dug), first clean
        direction wins, cached on the site like the room box.
        A direction with solid doorway FLANK tiles is
        preferred: the §5 room dug around the doorway leaves
        a walk-around and a door there seals nothing. When
        every dig-clean direction has an open flank, the
        first is taken and the open flank tiles are recorded
        as shelter_flank_open — the planner walls them
        (build_wall) before the door step. Stage from the
        doorway and
        room-centre tile classes:
        doorway solid -> "doorway", doorway open + centre
        solid -> "room", both open -> "dug". No clean
        direction / unreadable -> shelter_stage None and the
        planner abstains rather than digging blind."""
        from . import digging
        from .planner import SHELTER_DIRS, _shelter_geometry
        stairs = site["stairs"]
        cached = self._dig_site
        direction = None
        if isinstance(cached, dict) \
                and cached.get("stairs") == stairs \
                and cached.get("shelter_dir") in SHELTER_DIRS:
            direction = cached["shelter_dir"]
        open_classes = ("floor", "passage", "air", "open space",
                        "open sky", "cavern space")

        def _class(x: int, y: int, z: int) -> Optional[str]:
            try:
                return digging.column_classes_at(
                    self.client, x, y, [z]).get(z)
            except Exception:  # noqa: BLE001 - unreadable
                return None

        def _tiles(name: str):
            doorway, room = _shelter_geometry(stairs, name)
            tiles = [doorway] + [
                (x, y, room[2])
                for x in range(room[0], room[3] + 1)
                for y in range(room[1], room[4] + 1)]
            return doorway, room, tiles

        def _open_flanks(name: str) -> Optional[list]:
            """Open flank tiles, [] when both solid, None
            when a flank will not read."""
            doorway, _room, _t = _tiles(name)
            dx, dy = SHELTER_DIRS[name]
            px, py = abs(dy), abs(dx)
            open_tiles = []
            for sign in (-1, 1):
                pos = (doorway[0] + px * sign,
                       doorway[1] + py * sign, doorway[2])
                cls = _class(*pos)
                if cls is None:
                    return None
                if cls in open_classes:
                    open_tiles.append(list(pos))
            return open_tiles

        def _dig_clean(name: str) -> bool:
            _doorway, _room, tiles = _tiles(name)
            for (x, y, z) in tiles:
                if _class(x, y, z) in open_classes:
                    continue
                try:
                    verdict = digging.check_dig_site(
                        self.client, x, y, z, mode="dig",
                        surface_z=site.get("surface_z"),
                        entrance=(stairs[0], stairs[1]))
                except Exception:  # noqa: BLE001
                    return False
                if not verdict.get("ok"):
                    return False
            return True

        flank_open: Optional[list] = None
        if direction is not None:
            flank_open = _open_flanks(direction)
            if flank_open is None:
                direction = None
        if direction is None:
            fallback = None
            for name in SHELTER_DIRS:
                flanks = _open_flanks(name)
                if flanks is None or not _dig_clean(name):
                    continue
                if not flanks:
                    direction, flank_open = name, []
                    fallback = None
                    break
                if fallback is None:
                    fallback = (name, flanks)
            if direction is None and fallback is not None:
                direction, flank_open = fallback
        if direction is None:
            site["shelter_stage"] = None
            site["shelter_flank_open"] = None
            return
        site["shelter_flank_open"] = flank_open or []
        site["shelter_dir"] = direction
        doorway, room, _tiles_list = _tiles(direction)
        centre = ((room[0] + room[3]) // 2,
                  (room[1] + room[4]) // 2, room[2])
        doorway_cls = _class(*doorway)
        centre_cls = _class(*centre)
        if doorway_cls is None or centre_cls is None:
            site["shelter_stage"] = None
        elif doorway_cls not in open_classes:
            site["shelter_stage"] = "doorway"
        elif centre_cls in open_classes:
            site["shelter_stage"] = "dug"
        else:
            site["shelter_stage"] = "room"

    def _deep_advance(self, site: dict[str, Any],
                      state: dict[str, Any]) -> bool:
        """Advance the deep-dig stage machine (LP-13). Returns True
        when the deep site is exhausted (deep room dug out, or no
        deep room derivable). Mutates site's deep_stage / deep_room
        / deep_room_centre_class in place.

        Stages: "deep_stairs" -> "deep_upstairs" -> "deep_room" ->
        exhausted. The stage is derived fresh every tick from the
        tile classes at the deep column (``deep_xy``), exactly like
        the shallow machine stages on the stair column — it is NOT
        tracked by watching Dig jobs in the snapshot jobs list.

        Why not jobs (G4, S1 live 2026-12-02, decisions
        150/152/158): ``dig_to_completion`` spawns the job and
        waits for completion INSIDE one daemon tick, so the job
        never appears in any snapshot's jobs list. The old machine
        advanced only when a stage's job was SEEN and had since
        left the list, so ``deep_seen`` never set, the stage never
        left "deep_stairs", and every retry failed fast at the site
        check (the tile was already a stair) — a deadlock with no
        new job ever created. On Udibendok the digs were slow
        enough to span ticks, which hid it.

        The classes are unambiguous at the deep column, one read
        of (dx, dy) at [room_z, room_z - 1]:

        - room-level tile "floor" -> the down-stair is not dug yet:
          "deep_stairs" (a designation does not change the shape,
          so a designated-but-undug stair still reads "floor" and
          the plan is simply re-emitted; dig_to_completion dedupes
          on the existing job).
        - room-level "passage", tile below solid ("soil"/"stone"/...)
          -> the down-stair is dug, the up-stair is not:
          "deep_upstairs".
        - both "passage" (or otherwise open) -> both stairs dug:
          "deep_room" (the room box is derived once, like the
          shallow room, and the centre read decides exhaustion).
        - unreadable column (None) -> the stage is left where it
          was; the site check is the backstop, never a blind
          advance. ``state`` is unused (kept for the call shape):
          no job observation happens here any more.
        """
        from . import digging
        stairs = site["stairs"]
        room_z = site["room"][2]
        # The deep column stands on deep_xy (a room-floor tile),
        # never the stair column: the landing reads "passage"
        # and a down-stair designation refuses it (live,
        # decision 1034). No deep_xy means exhausted — never dig
        # blind.
        deep_xy = site.get("deep_xy")
        if (not isinstance(deep_xy, (list, tuple))
                or len(deep_xy) != 2
                or any(not isinstance(v, int)
                       or isinstance(v, bool) for v in deep_xy)):
            return True
        dx, dy = deep_xy
        _open = ("floor", "passage", "air", "open space", "open sky",
                 "cavern space")
        try:
            classes = digging.column_classes_at(
                self.client, dx, dy, [room_z, room_z - 1])
        except Exception:  # noqa: BLE001 - unreadable is "unknown"
            classes = {}
        top = classes.get(room_z)
        below = classes.get(room_z - 1)
        if top == "passage" and below in _open:
            site["deep_stage"] = "deep_room"
            room = site.get("deep_room")
            if not (isinstance(room, (list, tuple))
                    and len(room) == 6):
                # Derive the deep room now (once per stage, like
                # the shallow room above).
                try:
                    room = digging.derive_room_box(
                        self.client,
                        (dx, dy, room_z),
                        site.get("surface_z"),
                        entrance=(stairs[0], stairs[1]))
                except Exception:  # noqa: BLE001 - no room is exhausted
                    room = None
                site["deep_room"] = list(room) if room else None
                if room is None:
                    return True
            # The room is done when its centre reads open; before
            # any room dig the centre is solid, so this cannot
            # fire early.
            cx = (room[0] + room[3]) // 2
            cy = (room[1] + room[4]) // 2
            try:
                centre = digging.column_classes_at(
                    self.client, cx, cy, [room[2]]).get(room[2])
            except Exception:  # noqa: BLE001 - unknown is "not done"
                centre = None
            site["deep_room_centre_class"] = centre
            if centre not in _open:
                return False
            # Centre open is not exhausted when the box still
            # holds solid tiles: derive_room_box's rectangle
            # can overlap an already-dug room (live scratch
            # 2026-12-13: each new deep column's room box
            # centred on the dug z53 room, so the site read
            # exhausted after down+up stairs, columns marched
            # across the room floor, and stone stayed at 3u).
            # Probe the box; any solid tile means dig the
            # remainder. Unreadable tiles prove nothing.
            for _x in range(room[0], room[3] + 1):
                for _y in range(room[1], room[4] + 1):
                    try:
                        _cls = digging.column_classes_at(
                            self.client, _x, _y,
                            [room[2]]).get(room[2])
                    except Exception:  # noqa: BLE001 - skip tile
                        continue
                    if _cls is not None and _cls not in _open:
                        site["deep_room_centre_class"] = _cls
                        return False
            return True
        if top == "passage":
            site["deep_stage"] = "deep_upstairs"
            return False
        if top == "floor":
            site["deep_stage"] = "deep_stairs"
            return False
        # Unknown class (unreadable column, or a tile that is
        # neither floor nor stair): leave the stage where it was.
        return False

    def _warm_areas(self) -> bool:
        """Warm the areas cache once (LP-21): a fresh daemon used
        to start blind — no dig site, no sites, no gather box
        until the on-demand warm in _derive_sites succeeded — and
        that warm failed silently. get_areas() populates the
        server's spatial_cache itself, so one call here means the
        first planner tick already has areas. Best-effort: a
        failure journals (kind + error) and the tick-time warm
        still runs. True when the cache holds areas afterwards.

        Warm means a usable derivation (spatial.
        areas_cache_usable), not a truthy dict: an empty
        areas list cached before any fort loaded is poison,
        not warm (2026-12-06) — fall through and re-warm
        through get_areas, which re-derives once a fort is
        loaded. And when no fort is loaded at all, do not
        warm: a start-time warm against a title screen is
        what writes the poison in the first place (the
        ~19 s scan buys an empty derivation). A failed or
        unknown fort probe does not block the warm — the
        warm's own failure path journals and returns False.
        """
        if self.server is None:
            return False
        from . import spatial as spatial_mod
        cache = getattr(self.server, "spatial_cache", None)
        if cache and spatial_mod.areas_cache_usable(
                cache.get("areas")):
            return True
        try:
            loaded, _focus = self._fort_loaded_now()
        except Exception:  # noqa: BLE001 - probe failed, warm anyway
            loaded = None
        if loaded is False:
            return False
        warm = getattr(self.server, "get_areas", None)
        if warm is None:
            return False
        try:
            areas = warm()
        except Exception as exc:  # noqa: BLE001 - journal + continue
            self.journal.log_event(
                "daemon_error",
                f"areas warm failed at start: {exc}")
            return False
        if not areas:
            self.journal.log_event(
                "daemon_error",
                "areas warm at start returned no areas")
            return False
        _listed = areas.get("areas") if isinstance(areas, dict) else None
        _n = len(_listed) if isinstance(_listed, list) else 0
        self.journal.log_event(
            "areas_warmed", f"{_n} areas cached at start")
        return True

    def _planner_tick_count(self) -> Optional[int]:
        """The planner's tick counter for derivation-cache TTLs,
        or None when there is no planner / the counter is
        malformed (offline stubs). None on both sides of a cache
        entry leaves the wall TTL as the only bound; None on one
        side only is a miss (see _derivation_cache_fresh)."""
        planner = getattr(self, "planner", None)
        ticks = getattr(planner, "ticks", None) \
            if planner is not None else None
        if _cache_int(ticks) and ticks >= 0:
            return ticks
        return None

    def _derive_sites(self, state: dict[str, Any]
                      ) -> Optional[dict[str, Any]]:
        """The planner's workshop/bed/farm/stockpile sites, derived
        from the areas (never hardcoded): the Surface area + the
        fort centre (the Surface bbox centre) + the surface z.
        Returns None when the areas are not cached yet — the planner
        then does not build rather than building blind (the stale
        Athelunol z=42 fallback is removed; see planner.py).
        Failures are None, never fatal to the tick.

        Placement system (2026-11-26): the workshop and stockpile
        sites come from placement.find_sites — verified free AND
        reachable (canWalkBetween from the fort centre) — not from
        fixed offsets. The verified sites are also stored on
        self._placement_cache (kind -> [site, ...]) for the snapshot
        (/v1/snapshot placement section), the /v1/sites query route,
        and the build actions' verified-alternative naming. The
        food_stockpile_box is the first verified 5x5 stockpile site
        (not the fixed offset derive_sites would otherwise use).
        The farm_site is likewise the first verified farm_plot site
        at the surface level (LP-3: the fixed offset lands on WALL
        on a hilly map), and underground_farm_site the first verified
        farm_plot site one level below it, in the dug room. The
        bed_sites are likewise the verified 1x1 furniture sites
        (subtype "bed") — the planner's old bed grid from bed_origin
        proposed a WALL tile (98, 100, 175) live on 2026-11-29, so
        beds come from the probe now, never from a blind grid.

        Cross-tick cache (ranked plan item 1): a full derivation
        is served again while the collect-derived key (buildings
        fingerprint, areas, centre, surface_z, reachability
        origin presence, blocked sites) is unchanged and both
        TTLs hold (DERIVE_SITES_CACHE_TICKS planner ticks,
        DERIVE_SITES_CACHE_MAX_AGE_S wall). Citizens moving (the
        from-point) do not invalidate — reachability was verified
        from inside the fort, and build actions re-verify each
        site at build time. A hit restores the placement cache
        from the derivation (merging any get_placement subtype
        entries added since) and keeps _sites_cache_at at
        derivation time; _score_ctx likewise stays the derivation
        tick's (buildings are key-pinned, threats/entrance age
        within the TTL). Partial or failed derivations are never
        cached. The areas warm + anchor still run on a hit (no
        RPC when areas are warm), so a centre move is seen.
        """
        from . import placement as placement_mod
        from . import sites as sites_mod
        from . import spatial as spatial_mod
        cache = getattr(self.server, "spatial_cache", None) \
            if self.server is not None else None
        areas = cache.get("areas") if cache else None
        # Cold — or poisoned — cache: an empty areas list
        # cached before any fort loaded reads as warm to a
        # truthiness check (2026-12-06), so the warm below
        # must run on an empty list too, not only on None.
        if not spatial_mod.areas_cache_usable(areas):
            # Cold cache after a daemon restart (M1 run #11 tick 1):
            # warm the areas on demand instead of returning None —
            # the scan costs ~10-15 s once per restart and only runs
            # when a site is actually needed. Without this the
            # snapshot's placement section is empty and the model
            # burns an idle tick asking for coordinates.
            warm = getattr(self.server, "get_areas", None) \
                if self.server is not None else None
            if warm is None:
                self._derive_sites_cache_entry = None
                return None
            try:
                areas = warm()
            except Exception as exc:  # noqa: BLE001 - journal, no sites
                # LP-21: the warm used to fail SILENTLY here, so a
                # fresh daemon started blind (no dig site, no sites)
                # and the journal could not say why — the 07-03 runs
                # decided nothing at all. A failed warm is journaled
                # (kind + error) and the tick continues with no sites.
                self.journal.log_event(
                    "daemon_error", f"areas warm failed: {exc}")
                self._derive_sites_cache_entry = None
                return None
            if not areas:
                self.journal.log_event(
                    "daemon_error",
                    "areas warm returned no areas")
                self._derive_sites_cache_entry = None
                return None
        # The anchor: where the fort actually is (buildings first,
        # then citizens) — NOT the Surface bbox centre (the map
        # centre) or the lowest citizen z (the hills). The old
        # derivation gave (95,95,176) and 0 sites (2026-11-27).
        try:
            centre, surface_z, from_pos = \
                placement_mod.placement_anchor(state, areas)
        except ValueError:
            self._derive_sites_cache_entry = None
            return None
        cx, cy = centre
        # Cross-tick cache check (see the docstring). Any
        # malformed fingerprint part makes the key None: derive
        # fresh and do not store, exactly the pre-cache path.
        _buildings_fp = _buildings_fingerprint(state)
        _areas_fp = _areas_fingerprint(areas)
        _blocked_fp = _blocked_fingerprint(
            getattr(self, "_blocked_sites", None))
        _cache_key = None
        if (_buildings_fp is not None and _areas_fp is not None
                and _blocked_fp is not None
                and _cache_pos(centre, 2) is not None
                and _cache_int(surface_z)):
            _cache_key = (_buildings_fp, _areas_fp, tuple(centre),
                          surface_z, from_pos is None, _blocked_fp)
        _planner_tick = self._planner_tick_count()
        _entry = getattr(self, "_derive_sites_cache_entry", None)
        if _derivation_cache_fresh(
                _entry, _cache_key, _planner_tick, time.monotonic(),
                DERIVE_SITES_CACHE_TICKS,
                DERIVE_SITES_CACHE_MAX_AGE_S):
            _value = _entry.get("value")
            _placement = _entry.get("placement")
            _placement_at = _entry.get("placement_at")
            if (isinstance(_value, dict)
                    and isinstance(_placement, dict)
                    and not isinstance(_placement_at, bool)
                    and isinstance(_placement_at, (int, float))):
                # Restore the derivation's placement cache,
                # keeping subtype entries get_placement added
                # since (a refuse search must not be wiped by a
                # sites hit). Both stamps stay at derivation
                # time: get_placement's max_age and the route's
                # freshness check must see the true age of the
                # restored sites, not the hit time (a subtype
                # entry kept from a newer search then simply
                # re-derives on its next query past max_age).
                _restored = copy.deepcopy(_placement)
                _current = getattr(self, "_placement_cache", None)
                if isinstance(_current, dict):
                    for _k, _v in _current.items():
                        if _k not in _restored:
                            _restored[_k] = copy.deepcopy(_v)
                self._placement_cache = _restored
                self._placement_cache_at = float(_placement_at)
                self._sites_cache = copy.deepcopy(_value)
                self._sites_cache_at = float(_entry["at"])
                try:
                    journal = getattr(self, "journal", None)
                    if journal is not None:
                        journal.log_event(
                            "derive_sites_cache",
                            "hit age_s="
                            f"{time.monotonic() - _entry['at']:.0f} "
                            f"planner_tick={_planner_tick} "
                            f"derived_tick={_entry['planner_tick']}")
                except Exception:  # noqa: BLE001 - journal only
                    pass
                return copy.deepcopy(_value)
            # Malformed entry payload: fail open to recompute.
            self._derive_sites_cache_entry = None
        # Score the sites, not just verify them: build the
        # ScoreContext from the state this tick already holds
        # (threats, buildings, noise, traffic, entrance) so the
        # cached sites carry real scores and factor-based whys.
        # A missing piece scores neutral — the builder never
        # raises for absent state.
        _search_failed = False
        try:
            score_ctx = placement_mod.build_score_context(
                state, centre, surface_z, store=self.store,
                dig_site=self._derive_dig_site(state))
        except Exception:  # noqa: BLE001 - neutral context then
            score_ctx = None
            _search_failed = True
        # Cached for _compute_trading (which runs before this
        # method in the tick): the depot derivation needs the
        # entrance, centre, surface_z and stockpiles, and rebuilding
        # the context there would double the work.
        self._score_ctx = score_ctx
        # Region5 stall (2026-12-04): the five searches below
        # share one slice cache and one deadline (see
        # _DERIVE_SITES_BUDGET_S). Without the cache the same
        # z-level rect was rendered once per kind; without the
        # deadline a slow RPC server could wedge tick 1 for 12+
        # min in sequential 30-60 s timeouts. A search cut short
        # by the deadline returns its verified sites so far, and
        # the kinds it hit are journaled below — never an
        # unverified site, never a dead tick.
        _slice_cache: dict = {}
        _deadline = time.monotonic() + _DERIVE_SITES_BUDGET_S
        _deadline_hit_kinds: list[str] = []
        # Workshop sites (3x3) and stockpile sites (5x5), verified
        # free + reachable from the fort centre. A site with no path
        # is not a free site.
        try:
            ws = placement_mod.find_sites(
                self.client, "workshop", 3, 3, centre, surface_z,
                from_pos, limit=8, ctx=score_ctx,
                slice_cache=_slice_cache, deadline=_deadline)
        except Exception:  # noqa: BLE001 - no sites is "no build"
            ws = {"sites": []}
            _search_failed = True
        if ws.get("deadline_hit"):
            _deadline_hit_kinds.append("workshop")
        try:
            sp = placement_mod.find_sites(
                self.client, "stockpile", 5, 5, centre, surface_z,
                from_pos, limit=3, ctx=score_ctx,
                slice_cache=_slice_cache, deadline=_deadline)
        except Exception:  # noqa: BLE001 - no sites is "no build"
            sp = {"sites": []}
            _search_failed = True
        if sp.get("deadline_hit"):
            _deadline_hit_kinds.append("stockpile")
        workshop_sites = [tuple(s["pos"]) for s in ws.get("sites") or []]
        stockpile_sites = [tuple(s["pos"]) for s in sp.get("sites") or []]
        stockpile_size = 5
        if not stockpile_sites:
            # Food storage fallback (food-buffer-rot, live
            # scratch 2026-12-12): the embark fort has NO
            # verified free 5x5 within the search radius
            # (shrubs/saplings/buildings everywhere near the
            # centre) but verified 3x3 sites exist — and a 3x3
            # food pile with barrels stores plenty. Without
            # this, derivation fell through to derive_sites'
            # fixed-offset box, the action rejected it
            # ("site not free: SHRUB / sapling / stale
            # occupancy", twice), and food kept rotting.
            try:
                sp3 = placement_mod.find_sites(
                    self.client, "stockpile", 3, 3, centre,
                    surface_z, from_pos, limit=3, ctx=score_ctx,
                    slice_cache=_slice_cache, deadline=_deadline)
            except Exception:  # noqa: BLE001 - no sites is "no build"
                sp3 = {"sites": []}
                _search_failed = True
            if sp3.get("deadline_hit"):
                _deadline_hit_kinds.append("stockpile:3x3")
            stockpile_sites = [tuple(s["pos"])
                               for s in sp3.get("sites") or []]
            if stockpile_sites:
                stockpile_size = 3
                # The placement cache carries the fallback
                # sites too (snapshot Placement section +
                # alternative-site naming read it).
                sp = sp3
        # Bed sites (LP bed loop, 2026-11-29): the planner's old
        # 5-wide grid from bed_origin was blind to tile class,
        # plants, and pathing — it proposed a WALL tile (98, 100,
        # 175) the tick after the occupied-tile skip fixed
        # (97, 100, 175) (live decision 938, tick 345028). Beds now
        # come from the same verified search as workshops: 1x1
        # "furniture" sites, subtype "bed" — every tile
        # FLOOR/PEBBLES, no plant, no unit, no overlapping
        # building, reachable from the fort centre. A site the
        # search cannot verify is "no build", not a doomed build.
        # The bed affinity factor clusters beds near beds, so the
        # verified list keeps the old grid's dormitory shape.
        bed_sites: list[tuple[int, int, int]] = []
        try:
            bed = placement_mod.find_sites(
                self.client, "furniture", 1, 1, centre, surface_z,
                from_pos, limit=8, ctx=score_ctx, subtype="bed",
                slice_cache=_slice_cache, deadline=_deadline)
            bed_sites = [tuple(s["pos"]) for s in bed.get("sites")
                         or []]
        except Exception:  # noqa: BLE001 - no sites is "no build"
            bed_sites = []
            bed = {"sites": []}
            _search_failed = True
        if bed.get("deadline_hit"):
            _deadline_hit_kinds.append("furniture:bed")
        self._placement_cache = {
            "workshop": ws.get("sites") or [],
            "stockpile": sp.get("sites") or [],
            "zone": sp.get("sites") or [],
            "furniture": bed.get("sites") or [],
            "centre": [cx, cy, surface_z],
            # LP-20 (2026-11-29): placement_anchor returns
            # from_pos=None BY DESIGN when there are no citizen
            # positions — the sole citizen went insane, so
            # dfhack.units.isCitizen no longer counts him and the
            # collect lists 0 citizens. list(None) here killed
            # every planner tick (game frozen at tick 162827)
            # before planner.tick was even called. The find_sites
            # calls above already handle None ("reachability
            # unchecked"), so the cache carries None too and the
            # tick completes with 0 decisions instead of dying.
            "from": list(from_pos) if from_pos is not None else None,
        }
        self._placement_cache_at = time.monotonic()
        # Underground farm site (LP-3): the plump-helmet staple
        # plot lives one level below the surface, in the dug room.
        # Searched only while no underground plot exists (the
        # search costs a slice render + probes per tick). Tight
        # radius: the room is beside the fort centre, and a wide
        # search could return a cavern the fort cannot reach (the
        # reachability check is the backstop, but a tight radius
        # keeps the search on the room). The probe carries the farm
        # summary (soil/light/biome) for the crop decision.
        underground_farm_site = None
        underground_farm_farm = None
        plots = ((state.get("buildings") or {}).get("list")) or []
        has_underground_plot = any(
            isinstance(b, dict) and b.get("type") == "FarmPlot"
            and isinstance(b.get("z"), int)
            and not isinstance(b.get("z"), bool)
            and b["z"] < surface_z for b in plots)
        if not has_underground_plot:
            # Dug-room levels (animal-planner): the old search
            # looked one level below the surface only, but a
            # dug-in fort's rooms sit wherever its buildings
            # are — Zokunthob's core is several levels down, so
            # surface-1 is solid rock and the staple site never
            # derived. Search the building levels below the
            # surface (nearest first, capped) plus surface-1,
            # with the subterranean light gate on (a lit rect
            # grows no plump helmets), and prefer soil: a
            # stone-floor rect needs irrigation before a plot
            # can build on it (R2-21: irrigate muddies it by
            # bucket brigade, mud read back as material
            # spatter), so it is the fallback, never the pick
            # over soil. The chosen rect's farm summary rides
            # along so the planner irrigates stone instead of
            # proposing a plot build the game would cancel.
            _dug_levels = sorted(
                {b["z"] for b in plots
                 if isinstance(b, dict)
                 and isinstance(b.get("z"), int)
                 and not isinstance(b.get("z"), bool)
                 and b["z"] < surface_z},
                reverse=True)[:4]
            _z_levels = tuple(dict.fromkeys(
                _dug_levels + [surface_z - 1]))
            try:
                farm_under = placement_mod.find_sites(
                    self.client, "farm_plot", 3, 3, centre, surface_z,
                    from_pos, limit=8, search_radius=12,
                    z_levels=_z_levels, ctx=score_ctx,
                    subtype="subterranean",
                    slice_cache=_slice_cache, deadline=_deadline)
                found = [f for f in farm_under.get("sites") or []
                         if isinstance(f, dict)
                         and isinstance(f.get("pos"), (list, tuple))
                         and len(f["pos"]) == 3]
                def _soil_rank(f: dict) -> int:
                    farm = f.get("farm")
                    if not isinstance(farm, dict):
                        return 2
                    soil = farm.get("soil_tiles")
                    mud = farm.get("mud_tiles")
                    total = farm.get("total_tiles")
                    if not isinstance(mud, int) \
                            or isinstance(mud, bool):
                        mud = 0
                    # Ready to build: every tile soil or
                    # muddied stone (mud read as spatter).
                    if isinstance(soil, int) \
                            and isinstance(total, int) \
                            and total > 0 \
                            and soil + mud >= total:
                        return 0
                    if isinstance(soil, int) and soil > 0:
                        return 1
                    return 2
                found.sort(key=_soil_rank)
                if found:
                    underground_farm_site = tuple(found[0]["pos"])
                    _farm = found[0].get("farm")
                    underground_farm_farm = _farm \
                        if isinstance(_farm, dict) else None
                if farm_under.get("deadline_hit"):
                    _deadline_hit_kinds.append("farm_plot:underground")
            except Exception:  # noqa: BLE001 - no site is "no build"
                underground_farm_site = None
                underground_farm_farm = None
                _search_failed = True
        # Pasture grass site (animal-planner): only while a
        # grazer has no pasture with room (the fresh herd from
        # _derive_animals, which runs before this derivation).
        # The rect is verified grass by probe_grass_site.lua —
        # a zone site search verifies free+reachable, never
        # grass, and a pasture on stone feeds nobody. 8x8 =
        # 64 tiles: a yak needs ~44, so one zone holds the
        # big grazers; the next tick derives another if the
        # herd still overflows. Failure is no site (the
        # planner's held log names it), never a blind zone.
        pasture_site = None
        _herd = getattr(self, "_animals", None)
        if isinstance(_herd, dict):
            try:
                from . import animals as _animals_mod
                _unpastured = [
                    a for a in _animals_mod._rows(_herd, "animals")
                    if isinstance(a.get("grazer"), int)
                    and not isinstance(a.get("grazer"), bool)
                    and a["grazer"] > 0
                    and a.get("pasture") is None]
                _needs_zone = any(
                    _animals_mod.pasture_choice(_herd, a) is None
                    for a in _unpastured)
            except Exception:  # noqa: BLE001 - no site is held
                _needs_zone = False
            if _needs_zone:
                try:
                    from .actions import _run_helper as _grass_helper
                    # Size fallbacks: a shrub-free all-grass 8x8
                    # may not exist on a glacier/swamp map
                    # (Zokunthob, live 2026-12-12: no 5x5 within
                    # r45, 3x3 at r45); an undersized zone still
                    # pastures a grazer partially (planner
                    # assigns into it rather than zoning forever).
                    for _size, _radius in ((8, 25), (6, 35),
                                           (5, 45), (4, 45),
                                           (3, 45)):
                        _gprobe = _grass_helper(
                            self.client, "probe_grass_site.lua",
                            {"cx": cx, "cy": cy, "cz": surface_z,
                             "radius": _radius, "width": _size,
                             "height": _size,
                             "from_x": from_pos[0]
                             if from_pos else None,
                             "from_y": from_pos[1]
                             if from_pos else None,
                             "from_z": from_pos[2]
                             if from_pos else None},
                            timeout=30.0)
                        _gsites = _gprobe.get("sites") or [] \
                            if _gprobe.get("ok") else []
                        for _cand in _gsites:
                            if not isinstance(_cand, dict):
                                continue
                            _pos = _cand.get("pos")
                            if (isinstance(_pos, (list, tuple))
                                    and len(_pos) == 3 and all(
                                        isinstance(v, int)
                                        and not isinstance(v, bool)
                                        for v in _pos)):
                                pasture_site = {
                                    "pos": list(_pos),
                                    "width": _size,
                                    "height": _size}
                                break
                        if pasture_site is not None:
                            break
                except Exception:  # noqa: BLE001 - held, not fatal
                    pasture_site = None
        # Surface farm site (LP-3): derive_sites' fixed offset
        # lands on WALL on this hilly map — the surface build
        # failed there under the old code too (decisions 239/242)
        # and under the new one (761/770), burning a tick per
        # failure. Override it with the first VERIFIED farm_plot
        # site at the surface level (same pattern as the food
        # stockpile box). No fallback to the unverified offset: a
        # site the search cannot verify is "no build", not a doomed
        # build.
        surface_farm_site = None
        try:
            farm_sur = placement_mod.find_sites(
                self.client, "farm_plot", 3, 3, centre, surface_z,
                from_pos, limit=3, ctx=score_ctx,
                slice_cache=_slice_cache, deadline=_deadline)
            found_sur = farm_sur.get("sites") or []
            if found_sur:
                surface_farm_site = tuple(found_sur[0]["pos"])
            if farm_sur.get("deadline_hit"):
                _deadline_hit_kinds.append("farm_plot:surface")
        except Exception:  # noqa: BLE001 - no site is "no build"
            surface_farm_site = None
            _search_failed = True
        # Well sites (R2-12): open space over water >=3/7 with
        # a clear column — placement.find_sites cannot derive
        # these (its sites are FLOOR rects; a well tile is a
        # hole). Scanned only while no Well exists, bounded
        # radius around the anchor; failure is no sites, never
        # a blind well. UNVERIFIED live (probe shape names).
        well_sites: list[tuple[int, int, int]] = []
        _has_well = any(
            isinstance(b, dict) and b.get("type") == "Well"
            for b in plots)
        if not _has_well:
            try:
                from .actions import _run_helper as _well_helper
                _wprobe = _well_helper(
                    self.client, "probe_well_site.lua",
                    {"cx": cx, "cy": cy, "cz": surface_z,
                     "radius": 20, "limit": 5,
                     "from_x": from_pos[0] if from_pos else None,
                     "from_y": from_pos[1] if from_pos else None,
                     "from_z": from_pos[2] if from_pos else None},
                    timeout=15.0)
                if _wprobe.get("ok"):
                    for _cand in _wprobe.get("sites") or []:
                        _pos = (_cand.get("pos")
                                if isinstance(_cand, dict)
                                else None)
                        if isinstance(_pos, (list, tuple)) \
                                and len(_pos) == 3 and all(
                                    isinstance(v, int)
                                    and not isinstance(v, bool)
                                    for v in _pos):
                            well_sites.append(tuple(_pos))
            except Exception:  # noqa: BLE001 - no sites is held;
                # do not poison the whole sites cache (CI red:
                # derive-sites-cache hits never landed)
                well_sites = []
        # Pump sites (R2-12 breadth): reservoir-fill geometry
        # only (intake >=2/7 below, discharge over an open
        # pit — probe_pump_site.lua scan). Scanned only while
        # no Well and no ScrewPump exist (the automatic route
        # is water security, not a second pump); failure is
        # no sites, never a blind pump.
        pump_sites: list[dict] = []
        _has_pump = any(
            isinstance(b, dict) and b.get("type") == "ScrewPump"
            for b in plots)
        if not _has_well and not _has_pump:
            try:
                from .actions import _run_helper as _pump_helper
                _pprobe = _pump_helper(
                    self.client, "probe_pump_site.lua",
                    {"cx": cx, "cy": cy, "cz": surface_z,
                     "radius": 20, "limit": 5,
                     "from_x": from_pos[0] if from_pos else None,
                     "from_y": from_pos[1] if from_pos else None,
                     "from_z": from_pos[2] if from_pos else None},
                    timeout=15.0)
                if _pprobe.get("ok"):
                    from .pumps import _valid_site as _psite_ok
                    for _cand in _pprobe.get("sites") or []:
                        _v = _psite_ok(_cand)
                        if _v is not None:
                            pump_sites.append(_v)
            except Exception:  # noqa: BLE001 - no sites is held
                pump_sites = []
        try:
            out = sites_mod.derive_sites(areas, centre, surface_z,
                                          floor_rects=workshop_sites)
        except Exception:  # noqa: BLE001 - no sites is "no build"
            self._derive_sites_cache_entry = None
            return None
        # The food stockpile box is the first VERIFIED stockpile
        # site (5x5, else the 3x3 fallback above), never
        # derive_sites' fixed offset: that offset is unverified
        # and the action rejects it on shrub/sapling/occupied
        # ground (live scratch, food-buffer-rot). No verified
        # site = None, and the planner's held log names it.
        if stockpile_sites:
            sx, sy, sz = stockpile_sites[0]
            out["food_stockpile_box"] = (
                sx, sy, sz,
                sx + stockpile_size - 1, sy + stockpile_size - 1, sz)
        else:
            out["food_stockpile_box"] = None
        # Wood stockpile box (wood-supply): the second verified
        # stockpile site when one exists, else the first — the
        # planner never takes it while the food pile is missing
        # and it equals the food box, so the two piles cannot
        # claim one site on the same tick.
        _wood_site = (stockpile_sites[1]
                      if len(stockpile_sites) > 1
                      else stockpile_sites[0]
                      if stockpile_sites else None)
        if _wood_site is not None:
            sx, sy, sz = _wood_site
            out["wood_stockpile_box"] = (
                sx, sy, sz,
                sx + stockpile_size - 1, sy + stockpile_size - 1, sz)
        else:
            out["wood_stockpile_box"] = None
        # Stone stockpile box (stone-supply): the third verified
        # stockpile site when one exists, else the next free
        # candidate — the planner never takes it while the food
        # or wood pile is missing and it equals that pile's box,
        # and claimed positions are honoured, so the three piles
        # cannot claim one site on the same tick.
        _stone_site = (stockpile_sites[2]
                       if len(stockpile_sites) > 2
                       else stockpile_sites[1]
                       if len(stockpile_sites) > 1
                       else stockpile_sites[0]
                       if stockpile_sites else None)
        if _stone_site is not None:
            sx, sy, sz = _stone_site
            out["stone_stockpile_box"] = (
                sx, sy, sz,
                sx + stockpile_size - 1, sy + stockpile_size - 1, sz)
        else:
            out["stone_stockpile_box"] = None
        # Candidate boxes best-first (stone-supply live fix):
        # the planner takes the first that is not a missing
        # food/wood pile's box — pinning stone to the third
        # site put it on the occupied fort centre while the
        # first verified site stood free.
        out["stone_stockpile_boxes"] = [
            (sx, sy, sz, sx + stockpile_size - 1,
             sy + stockpile_size - 1, sz)
            for sx, sy, sz in stockpile_sites]
        out["underground_farm_site"] = underground_farm_site
        out["underground_farm_farm"] = underground_farm_farm
        out["pasture_site"] = pasture_site
        out["surface_z"] = surface_z
        out["farm_site"] = surface_farm_site
        out["bed_sites"] = bed_sites
        out["well_sites"] = well_sites
        out["pump_sites"] = pump_sites
        # Region5 stall: a derivation cut short by the budget is
        # partial, never wrong — every site in it was verified —
        # but the planner must be able to tell "no bed sites
        # found" from "the bed search never ran". The journal row
        # names the kinds that were cut short.
        if _deadline_hit_kinds:
            out["derive_partial"] = True
            self.journal.log_event(
                "derive_sites_deadline",
                "sites derivation hit the "
                f"{_DERIVE_SITES_BUDGET_S:.0f}s budget; cut short: "
                + ", ".join(_deadline_hit_kinds)
                + " — returned sites are verified, missing kinds "
                "read as no build this tick")
        # Cache only a complete, failure-free derivation under a
        # well-formed key; anything else clears the entry so the
        # next tick re-derives instead of pinning a partial or
        # transiently-empty answer for the TTL. The stamp is
        # derivation completion; callers must not refresh it on
        # a hit (the route's freshness check reads it).
        _derived_at = time.monotonic()
        self._sites_cache_at = _derived_at
        if (_cache_key is not None and not _deadline_hit_kinds
                and not _search_failed):
            self._derive_sites_cache_entry = {
                "key": _cache_key,
                "planner_tick": _planner_tick,
                "at": _derived_at,
                "value": copy.deepcopy(out),
                "placement": copy.deepcopy(self._placement_cache),
                "placement_at": self._placement_cache_at,
            }
        else:
            self._derive_sites_cache_entry = None
        return out

    def get_placement(self, kind: str, width: int, height: int,
                      limit: int = 5, max_age: float = 120.0,
                      subtype: Optional[str] = None,
                      ) -> dict[str, Any]:
        """Scored sites for a kind + size, on demand.

        Returns the cached placement for the kind when it is fresh
        (derived within max_age seconds) and has sites of the right
        size; otherwise derives fresh via placement.find_sites (a
        paused read — no game time advances). The result is the
        placement.find_sites dict ({kind, width, height, sites,
        blocked, centre, from}) with sites in SCORE order, each
        carrying its score, its factor-based why, and its factors.
        When the areas are not cached yet (no fort centre /
        surface z), returns {"sites": []} with a "reason" — never
        a guessed site, and the caller says so.

        ``subtype`` is the placement subtype (e.g. "refuse" for a
        stockpile, "bedroom" for a room). The cache is keyed by
        (kind, subtype): a refuse-scored result never serves a
        generic stockpile query, and a generic result never serves
        a refuse query. An unknown subtype raises ValueError (the
        /v1/sites route turns it into a 400).
        """
        from . import placement as placement_mod
        from . import spatial as spatial_mod
        cache_key = kind if subtype is None else f"{kind}:{subtype}"
        cache = self._placement_cache
        if cache and (time.monotonic() - self._placement_cache_at
                      <= max_age):
            sites = [s for s in (cache.get(cache_key) or [])
                     if s.get("width") == width
                     and s.get("height") == height
                     and s.get("reachable") is True]
            if sites:
                return {"kind": kind, "width": width, "height": height,
                        "sites": sites[:limit], "blocked": [],
                        "centre": cache.get("centre"),
                        "from": cache.get("from"), "cached": True}
        # Derive fresh (needs the areas for the centre + surface z,
        # and a fresh state for the anchor — the buildings/citizens,
        # not the map centre).
        spatial = getattr(self.server, "spatial_cache", None) \
            if self.server is not None else None
        areas = spatial.get("areas") if spatial else None
        # Cold — or poisoned — cache (2026-12-06): an empty
        # areas list cached before any fort loaded reads as
        # warm to a truthiness check, so the warm below must
        # run on an empty list too, not only on None.
        if not spatial_mod.areas_cache_usable(areas):
            # Cold cache after a daemon restart (M1 run #11 tick 1):
            # warm the areas on demand instead of returning empty —
            # the scan costs ~10-15 s once per restart and only runs
            # when a site is actually needed.
            warm = getattr(self.server, "get_areas", None) \
                if self.server is not None else None
            if warm is None:
                return {"kind": kind, "width": width, "height": height,
                        "sites": [], "blocked": [],
                        "reason": "areas not cached yet — no fort centre"}
            try:
                areas = warm()
            except Exception as exc:  # noqa: BLE001 - no areas
                return {"kind": kind, "width": width, "height": height,
                        "sites": [], "blocked": [],
                        "reason": f"areas scan failed: {exc}"}
            if not areas:
                return {"kind": kind, "width": width, "height": height,
                        "sites": [], "blocked": [],
                        "reason": "areas not cached yet — no fort centre"}
        # A fresh paused collect for the anchor (buildings +
        # citizens). The poller's last_state is lite (no buildings
        # most polls) and cannot anchor the search.
        try:
            from . import observe
            from .read_safety import paused_read
            state = paused_read(self.client,
                                lambda: observe.collect(self.client))
        except Exception as exc:  # noqa: BLE001 - no state, no sites
            return {"kind": kind, "width": width, "height": height,
                    "sites": [], "blocked": [],
                    "reason": f"state collect failed: {exc}"}
        try:
            centre, surface_z, from_pos = \
                placement_mod.placement_anchor(state, areas)
        except ValueError as exc:
            return {"kind": kind, "width": width, "height": height,
                    "sites": [], "blocked": [], "reason": str(exc)}
        # Score the sites: build the ScoreContext from the state
        # this collect already holds (threats, buildings, noise,
        # traffic, entrance) so the factors that need game state
        # are real, not neutral.
        try:
            score_ctx = placement_mod.build_score_context(
                state, centre, surface_z, store=self.store,
                dig_site=self._derive_dig_site(state))
        except Exception:  # noqa: BLE001 - neutral context then
            score_ctx = None
        try:
            found = placement_mod.find_sites(
                self.client, kind, width, height, centre, surface_z,
                from_pos, limit=limit, ctx=score_ctx, subtype=subtype)
        except ValueError:
            # An unknown subtype is a caller error, not an empty
            # result — let it propagate (the route turns it into
            # a 400) rather than hiding it as "no sites".
            raise
        except Exception as exc:  # noqa: BLE001 - no sites is empty
            return {"kind": kind, "width": width, "height": height,
                    "sites": [], "blocked": [],
                    "reason": f"placement search failed: {exc}"}
        # Warm the placement cache with the fresh result, so the
        # snapshot's placement section and the build actions'
        # verified-alternative naming can use it without waiting
        # for a planner tick to derive sites. Keyed by (kind,
        # subtype) so a subtype-scored result never serves a
        # generic query (or the other way round).
        if self._placement_cache is None:
            self._placement_cache = {}
        self._placement_cache[cache_key] = found.get("sites") or []
        self._placement_cache["centre"] = found.get("centre")
        self._placement_cache["from"] = found.get("from")
        self._placement_cache_at = time.monotonic()
        return found

    def _log_gather_box_diag(
            self, levels: list[int],
            centre: Optional[tuple[int, int]],
            outcomes: list[str],
            box: Optional[tuple[int, ...]]) -> None:
        """One journal row per _derive_gather_box call (kind
        ``gather_box_diag``): the candidate levels, the per-level
        probe outcome, and the returned box — so the live values
        are observable instead of inferred. Diagnostic only: it
        logs what the derivation already computed (no extra
        probes) and must never raise or change the return value,
        so the whole write is guarded."""
        try:
            tick = None
            planner = getattr(self, "planner", None)
            if planner is not None:
                ticks = getattr(planner, "ticks", None)
                if isinstance(ticks, int) and not isinstance(ticks, bool):
                    tick = ticks
            detail = (f"levels={levels!r} centre={centre!r}"
                      + ("; " + "; ".join(outcomes) if outcomes else "")
                      + f"; box={box!r}")
            journal = getattr(self, "journal", None)
            if journal is not None:
                journal.log_event("gather_box_diag", detail, tick=tick)
        except Exception:  # noqa: BLE001 - a logging failure
            # must never kill the tick.
            pass

    def _derive_gather_box(self, state: dict[str, Any]
                           ) -> Optional[tuple[int, ...]]:
        """Timed wrapper: records gather_box probe ms and marks
        the first completed derivation (the warm-up gate)."""
        started = time.monotonic()
        try:
            return self._derive_gather_box_uncached(state)
        finally:
            self._record_probe_ms("gather_box", started)
            self._gather_derived_once = True

    def _derive_gather_box_uncached(
            self, state: dict[str, Any]
            ) -> Optional[tuple[int, ...]]:
        """The planner's gather box, derived from a shrub probe on
        the surface (never the hardcoded GATHER_BOX). The box is the
        11x11 rect around the richest cluster of UNMARKED edible
        or brewable shrubs, scored by useful (edible + brewable)
        count minus travel distance (2026-12-12 food-chain: the
        brewable-only score never targeted edible CABBAGE/LEEK
        while the fort starved gathering inedible brewables)
        — so the planner gathers where the food/drink plants actually
        are instead of re-designating the first shrub in probe order
        (LP-4, 2026-11-29: the old code anchored on shrubs[0] at
        min-citizen-z, re-derived identically every tick, and
        spawned ~11 duplicate designations of the same 6 brewable
        shrubs). Returns None when there are no unmarked edible or
        brewable shrubs, no shrubs, or the probe fails — the planner then
        does not gather rather than designating a stale box.

        Ground level: EVERY candidate level from _ground_levels
        is probed and the richest box wins. The areas' surface_z
        alone is not trusted: it is pinned by
        Store.earliest_unit_z, and after a clear_timeline reload
        the unit_history window starts mid-game, so it pins
        whatever level a citizen happened to stand on (live
        2026-11-29: 170 while the fort lives at 175 — all 10
        buildings at z175, 389 shrubs at z175 vs 10 at z170).
        The first candidate is placement_anchor's level (the
        ground building z — the highest corroborated building z,
        VG-53: the modal building z pinned the dug-in level z49
        on Udibendok while the shrubs are at z50, so the modal
        now rides only as a later candidate and the surface
        shrubs win by richness). With no anchor and no areas, the
        fallback is min-citizen-z. LP-21: with no citizens at all
        the box still anchors — on the building centroid / Surface
        bbox centre, never on a citizen. A paused read, no game
        time advances.

        LP-26 Run B, 2026-12-02: "unmarked" ALSO means "has no
        queued GatherPlants job". The game clears a shrub's gather
        designation when the GatherPlants job spawns (live: 13
        shrubs in one box carried 14 jobs each and all read
        marked=false), so the designation flag alone can never
        mean "already has a job" — reading it alone re-derived
        the same box 12 times and spawned 182 duplicate jobs on
        13 shrubs. The job list (jobs.lua, already in state) is
        the true "already designated" signal: a shrub with a
        queued GatherPlants job at its tile is excluded from the
        candidate pools, and when every brewable shrub is jobbed
        the derivation returns None instead of re-marking them.
        A missing or malformed jobs section reads as no jobs
        (fail open toward gathering, as before — the planner's
        backlog gate is the backstop when jobs data is present).

        Cost (gather-box-cost, 2026-12-12): the probe was
        21-90 s/tick live. Measured on a scratch copy of the
        Zokunthob save (tick 361371, 13,509 plants, 3,449 shrubs
        at z55): one probe_plants call per candidate level, each
        returning a JSON object per shrub — Lua-side JSON
        encoding alone was 19.0 CPU-s of a 40-78 s wall probe
        (z54 another 29 s), classification uncached 0.78 CPU-s,
        tile-block reads 1.02, the scan 0.04, Python scoring
        1.4-1.6 s (anchors x pools). And the cross-tick cache
        keyed on the jobbed set, which changes every tick while
        gathering actually happens — the cache missed exactly
        when it mattered. The fix is three parts, none of which
        changes the scoring semantics: (1) probe_shrubs.lua
        scans plants.all ONCE for all levels and returns the
        field as one compact "x,y,z,flags;" string with the
        species classification and tile blocks cached in Lua;
        (2) the cache stores the FIELD, keyed on what the field
        depends on (candidate levels, building count, season) —
        the jobbed set, centre, and picked-out memory are
        applied fresh in Python on every call, so designating /
        harvesting / centre moves rescore a cached field in
        milliseconds instead of re-probing; (3) scoring counts
        box pools with prefix sums instead of anchors x pools
        scans. What can still be stale within the TTL
        (GATHER_BOX_CACHE_TICKS planner ticks /
        GATHER_BOX_CACHE_MAX_AGE_S wall): a shrub dying,
        regrowing, or being designated-but-not-yet-jobbed
        (designations are not in the collect) — the same bound
        as before, and designate_gather re-probes its box and
        records picked-out on "no shrubs", so the failure mode
        is a refused action, never a duplicate designation of
        jobbed shrubs (the jobbed set is always fresh). A
        missing/malformed season or building count derives but
        never caches (fail open). A hit journals a
        gather_box_diag cache_hit row with the rescored
        per-level outcomes, so the one-row-per-call
        observability is kept."""
        from .actions import _run_helper
        citizens = (state.get("units") or {}).get("citizens") or []
        # LP-21: NO early return on an empty citizen list. The box
        # anchors on the fort centre (placement_anchor: the
        # building centroid first, then the areas' Surface bbox —
        # see _ground_levels) when there is nobody to anchor on.
        # The collect going blind (sole citizen insane) used to
        # kill every gather; the box now survives it. With no
        # anchor at all (no buildings, no areas, no citizens) the
        # level fallback below still returns None.
        cache = getattr(self.server, "spatial_cache", None) \
            if self.server is not None else None
        areas = cache.get("areas") if cache else None
        centre, levels = self._ground_levels(state, areas)
        if not levels:
            zs = [c["pos"][2] for c in citizens
                  if isinstance(c, dict) and c.get("pos")]
            if not zs:
                self._log_gather_box_diag(levels, centre, [], None)
                self._gather_brewable_unmarked = None
                self._gather_box_cache_entry = None
                return None
            levels.append(min(zs))
        if centre is None and isinstance(areas, dict):
            centre = _fort_centre(areas)
        # LP-26 Run B: tiles with a queued GatherPlants job are
        # already designated. Applied fresh on every call (see
        # the docstring) — a missing/malformed jobs section reads
        # as no jobs for the derivation, as before.
        _jobbed_key = _gather_jobbed(state)
        jobbed: set[tuple[int, int, int]] = (
            set(_jobbed_key) if _jobbed_key is not None else set())
        # Field-cache key: what the shrub field itself depends
        # on. Building count: a building placed on the field's
        # shrubs changes what designate_gather will find (count
        # only — construction-stage churn must not miss every
        # tick). Season: shrubs die/regrow seasonally, so a
        # season boundary re-probes even inside the TTL.
        _bldg_section = state.get("buildings") \
            if isinstance(state, dict) else None
        _bldg_list = (_bldg_section.get("list")
                      if isinstance(_bldg_section, dict) else None)
        _bldg_count = (len(_bldg_list)
                       if isinstance(_bldg_list, list) else None)
        _season = _season_key(state)
        _cache_key = None
        if _bldg_count is not None and _season is not None:
            _cache_key = (tuple(levels), _bldg_count, _season)
        _planner_tick = self._planner_tick_count()
        _entry = getattr(self, "_gather_box_cache_entry", None)
        field: Optional[tuple[tuple[int, int, int, int], ...]] = None
        cache_hit = False
        if _derivation_cache_fresh(
                _entry, _cache_key, _planner_tick, time.monotonic(),
                GATHER_BOX_CACHE_TICKS, GATHER_BOX_CACHE_MAX_AGE_S):
            field = _valid_shrub_field(_entry.get("field"), levels)
            if field is not None:
                cache_hit = True
            else:
                # Malformed entry payload: fail open to recompute.
                self._gather_box_cache_entry = None
        if field is None:
            try:
                probe = _run_helper(
                    self.client, "probe_shrubs.lua",
                    {"levels": list(levels), "x0": 0, "y0": 0,
                     "x1": 191, "y1": 191}, timeout=90.0)
            except Exception as exc:  # noqa: BLE001 - no box is
                # "no gather"; a failed probe is never cached and
                # the field count reads unknown, never a guessed
                # zero (a partial field would undercount it).
                self._log_gather_box_diag(
                    levels, centre,
                    [f"error={type(exc).__name__}"], None)
                self._gather_brewable_unmarked = None
                self._gather_box_cache_entry = None
                return None
            if not isinstance(probe, dict) \
                    or probe.get("ok") is not True:
                self._log_gather_box_diag(
                    levels, centre, ["ok=False"], None)
                self._gather_brewable_unmarked = None
                self._gather_box_cache_entry = None
                return None
            field = _parse_shrub_field(probe.get("field"), levels)
            if field is None:
                self._log_gather_box_diag(
                    levels, centre, ["field=malformed"], None)
                self._gather_brewable_unmarked = None
                self._gather_box_cache_entry = None
                return None
            if _cache_key is not None:
                self._gather_box_cache_entry = {
                    "key": _cache_key,
                    "planner_tick": _planner_tick,
                    "at": time.monotonic(),
                    "field": field,
                }
            else:
                self._gather_box_cache_entry = None
        box, brewable_unmarked, outcomes = _score_gather_field(
            field, levels, centre, jobbed)
        # The field count rides with the box (same derivation,
        # same one-tick lag in the snapshot): the total unmarked
        # brewable shrubs across every probed level, jobbed
        # excluded fresh — the number the Stocks head prints as
        # ungathered and the brew failure tail names.
        self._gather_brewable_unmarked = brewable_unmarked
        if box is not None:
            # The field just proved shrubs are in this box, so
            # any picked-out record covering it is stale by
            # definition — clear_containing, not clear: a recorded
            # LARGER box would fail-fast the planner's own
            # designation of a box the probe says is rich. The
            # fail-fast is for model-issued re-designations,
            # never for a box derived from a live probe.
            try:
                self._picked_out_areas.clear_containing(box)
            except (TypeError, ValueError, AttributeError):
                pass
        if cache_hit:
            outcomes = [f"cache_hit age_s="
                        f"{time.monotonic() - _entry['at']:.0f} "
                        f"derived_tick={_entry['planner_tick']}"] \
                + outcomes
        self._log_gather_box_diag(levels, centre, outcomes, box)
        return box


    def _derive_chop_box(self, state: dict[str, Any]
                         ) -> Optional[tuple[int, ...]]:
        """The planner's chop box, derived from a tree probe
        (wood-supply) — the gather box's shape for trees.

        Derived ONLY while wood is known below WOOD_FLOOR: at
        or above the floor (or wood unknown) no probe runs and
        the box is None, so a wood-rich fort pays nothing. The
        field (probe_trees.lua, one compact string — the
        per-tree JSON probe cost 44.9 s wall on the live-save
        scratch copy, 1,392 trees at z55) is cached cross-tick
        on (levels, building count, season) with the gather
        TTLs; the FellTree jobbed set, centre and deficit are
        applied fresh in wood_supply.score_chop_field on every
        call, so designating/felling rescores a cached field
        in milliseconds. A failed probe is never cached and
        derives None — the planner then logs the held felling
        instead of guessing a box. One journal row per call
        (kind ``chop_box_diag``), the gather diag's shape.
        """
        from .actions import _run_helper
        from .wood_supply import WOOD_FLOOR, score_chop_field
        stocks = state.get("stocks") if isinstance(state, dict) \
            else None
        # RR4-4: reachable wood — cavern logs must not
        # suppress the chop box (planner wood is reachable;
        # the box derivation must agree or felling stalls).
        from .thread_reach import reachable_stock as _reach
        wood = _reach(stocks, "wood_units") \
            if isinstance(stocks, dict) else None
        if not _cache_int(wood) or wood >= WOOD_FLOOR:
            return None
        deficit = WOOD_FLOOR - wood
        cache = getattr(self.server, "spatial_cache", None) \
            if getattr(self, "server", None) is not None else None
        areas = cache.get("areas") if cache else None
        centre, levels = self._ground_levels(state, areas)
        if not levels:
            citizens = (state.get("units") or {}).get(
                "citizens") or []
            zs = [c["pos"][2] for c in citizens
                  if isinstance(c, dict) and c.get("pos")]
            if not zs:
                return None
            levels.append(min(zs))
        if centre is None and isinstance(areas, dict):
            centre = _fort_centre(areas)
        _jobbed_key = _fell_jobbed(state)
        jobbed: set[tuple[int, int, int]] = (
            set(_jobbed_key) if _jobbed_key is not None else set())
        _bldg_section = state.get("buildings") \
            if isinstance(state, dict) else None
        _bldg_list = (_bldg_section.get("list")
                      if isinstance(_bldg_section, dict) else None)
        _bldg_count = (len(_bldg_list)
                       if isinstance(_bldg_list, list) else None)
        _season = _season_key(state)
        _cache_key = None
        if _bldg_count is not None and _season is not None:
            _cache_key = (tuple(levels), _bldg_count, _season)
        _planner_tick = self._planner_tick_count()
        _entry = getattr(self, "_chop_box_cache_entry", None)
        field = None
        cache_hit = False
        if _derivation_cache_fresh(
                _entry, _cache_key, _planner_tick, time.monotonic(),
                GATHER_BOX_CACHE_TICKS, GATHER_BOX_CACHE_MAX_AGE_S):
            field = _valid_shrub_field(_entry.get("field"), levels)
            if field is not None:
                cache_hit = True
            else:
                self._chop_box_cache_entry = None
        if field is None:
            try:
                probe = _run_helper(
                    self.client, "probe_trees.lua",
                    {"levels": list(levels), "x0": 0, "y0": 0,
                     "x1": 191, "y1": 191}, timeout=90.0)
            except Exception:  # noqa: BLE001 - no box is held
                self._chop_box_cache_entry = None
                return None
            if not isinstance(probe, dict) \
                    or probe.get("ok") is not True:
                self._chop_box_cache_entry = None
                return None
            field = _parse_shrub_field(probe.get("field"), levels)
            if field is None:
                self._chop_box_cache_entry = None
                return None
            if _cache_key is not None:
                self._chop_box_cache_entry = {
                    "key": _cache_key,
                    "planner_tick": _planner_tick,
                    "at": time.monotonic(),
                    "field": field,
                }
            else:
                self._chop_box_cache_entry = None
        box, outcomes = score_chop_field(
            field, levels, centre, jobbed, deficit)
        try:
            journal = getattr(self, "journal", None)
            if journal is not None:
                journal.log_event(
                    "chop_box_diag",
                    f"wood={wood} deficit={deficit} "
                    f"levels={levels!r} centre={centre!r} "
                    f"cache_hit={cache_hit}; "
                    + "; ".join(outcomes)
                    + f"; box={box!r}",
                    tick=_planner_tick)
        except Exception:  # noqa: BLE001 - diag never kills tick
            pass
        return box

    def _measure_thread_reach_cached(
            self, state: dict[str, Any],
            anchor: tuple[int, int, int]
            ) -> Optional[dict[str, Any]]:
        """Stock reach from the anchor, cached across ticks
        (pre-snapshot-latency; see THREAD_REACH_CACHE_*).

        Key: (anchor, every probed headline, garment slot
        totals, buildings fingerprint) -- stock, anchor
        position, or layout changing misses at once; digging a
        new path is bounded by the tick/wall TTL. RR4-4: the
        key covers wood/stone/blocks/corpse/garments too — a
        felled log or a new corpse must miss at once, not ride
        a textile-only key. All-zero probed stock needs no
        probe at all: reachable is 0 with no levels, exactly
        what the Lua returns for an empty set (an absent
        headline leaves that half unknown, never a guessed
        zero). A failed probe is never cached (unknown stays
        unknown and the next tick retries -- one probe per
        tick, not per reader). A malformed key derives fresh
        and does not store, the fail-open shape of the
        sites/gather caches. Returns a copy so callers cannot
        mutate the cached entry."""
        from . import thread_reach as _thread_reach
        stocks = state.get("stocks") if isinstance(state, dict) \
            else None
        if not isinstance(stocks, dict):
            stocks = {}
        # (headline key, probe kind prefix) — thread fields
        # keep their original unprefixed names.
        _kinds = (("thread_units", ""), ("cloth_units", "cloth"),
                  ("wood_units", "wood"),
                  ("stone_units", "stone"),
                  ("blocks_units", "blocks"),
                  ("corpse_units", "corpse"))
        _vals = {key: stocks.get(key) for key, _p in _kinds}
        _garments = stocks.get("garments")
        _garment_vals = None
        if isinstance(_garments, dict) and all(
                _cache_int(_garments.get(slot))
                for slot in _thread_reach.GARMENT_SLOTS):
            _garment_vals = tuple(
                _garments[slot]
                for slot in _thread_reach.GARMENT_SLOTS)
        if _cache_int(_vals["thread_units"]) \
                and _vals["thread_units"] == 0 and all(
                    _vals[key] is None
                    or (_cache_int(_vals[key])
                        and _vals[key] == 0)
                    for key, _p in _kinds) and (
                    _garment_vals is None
                    or sum(_garment_vals) == 0):
            probe = {"ok": True, "probe": "thread_reach",
                     "loom": list(anchor), "anchor": list(anchor),
                     "total_units": 0, "reachable_units": 0,
                     "levels": []}
            for key, prefix in _kinds[1:]:
                if _cache_int(_vals[key]):
                    probe[f"{prefix}_total_units"] = 0
                    probe[f"{prefix}_reachable_units"] = 0
                    probe[f"{prefix}_levels"] = []
            # Boulder/rough-gem subsets of a zero stone
            # headline are zero by construction.
            if _cache_int(_vals["stone_units"]):
                for prefix in ("boulder", "rough_gem"):
                    probe[f"{prefix}_total_units"] = 0
                    probe[f"{prefix}_reachable_units"] = 0
                    probe[f"{prefix}_levels"] = []
            if _garment_vals is not None:
                probe["garments_reachable"] = {
                    slot: 0
                    for slot in _thread_reach.GARMENT_SLOTS}
                probe["garments_loose_total"] = {
                    slot: 0
                    for slot in _thread_reach.GARMENT_SLOTS}
                probe["garments_reachable_units"] = 0
                probe["garments_loose_total_units"] = 0
            return probe
        key = None
        buildings_fp = _buildings_fingerprint(state)
        _any_stock = any(
            _cache_int(_vals[k]) and _vals[k] > 0
            for k, _p in _kinds) or (
                _garment_vals is not None
                and sum(_garment_vals) > 0)
        if buildings_fp is not None and _any_stock:
            key = (tuple(anchor),
                   tuple(_vals[k] if _cache_int(_vals[k])
                         else None for k, _p in _kinds),
                   _garment_vals,
                   buildings_fp)
        planner_tick = self._planner_tick_count()
        entry = getattr(self, "_thread_reach_entry", None)
        if _derivation_cache_fresh(
                entry, key, planner_tick, time.monotonic(),
                THREAD_REACH_CACHE_TICKS,
                THREAD_REACH_CACHE_MAX_AGE_S):
            probe = entry.get("probe")
            if isinstance(probe, dict) \
                    and _cache_int(probe.get("reachable_units")):
                return copy.deepcopy(probe)
            self._thread_reach_entry = None
        probe = _thread_reach.measure_thread_reach(
            self.client, anchor)
        if probe is not None and key is not None:
            self._thread_reach_entry = {
                "key": key, "planner_tick": planner_tick,
                "at": time.monotonic(),
                "probe": copy.deepcopy(probe)}
        elif probe is None:
            # A failed probe must not leave a stale entry that
            # a later key match could serve as current.
            self._thread_reach_entry = None
        return probe

    def _nobles(self) -> Optional[dict[str, Any]]:
        """The nobles probe (probe_nobles.lua), cached across
        planner ticks (flood-probe-latency; see
        NOBLES_CACHE_*). One probe serves _manager_present
        (manager), _compute_trading (broker, expedition
        leader), and the liaison surfacing. A successful probe
        is reused while both TTLs hold — appointments only
        change via ui:appoint_noble, which invalidates the
        cache (_ui_appoint_noble), or a holder dying/leaving,
        bounded by the TTL. None when the probe failed (the
        caller treats that as unknown, never as "no noble");
        a failure is cached only within its tick."""
        if self.client is None:
            return None
        tick = self.planner.ticks if self.planner is not None else 0
        cached_tick, cached = self._nobles_cache
        if cached_tick == tick:
            # Success AND failure are cached per tick
            # (pre-snapshot-latency): a failed probe reads
            # unknown to every reader this tick instead of
            # re-running identically for broker, leader,
            # manager, and broker-present. The next tick
            # retries. (-1, None) at init never matches.
            return cached
        if cached is not None and cached_tick >= 0 \
                and 0 <= tick - cached_tick < NOBLES_CACHE_TICKS \
                and time.monotonic() - getattr(
                    self, "_nobles_cache_at", 0.0) \
                < NOBLES_CACHE_MAX_AGE_S:
            return cached
        started = time.monotonic()
        try:
            from .actions import nobles as probe_nobles
            with self.lock:
                probe = probe_nobles(self.client)
            if not isinstance(probe, dict) \
                    or not probe.get("ok", False):
                self._nobles_cache = (tick, None)
                return None
            self._nobles_cache = (tick, probe)
            self._nobles_cache_at = time.monotonic()
            return probe
        except Exception:  # noqa: BLE001 - probe failure is "unknown"
            self._nobles_cache = (tick, None)
            return None
        finally:
            self._record_probe_ms("nobles", started)

    def _ui_appoint_noble(self, *args: Any, **kwargs: Any) -> Any:
        """ui:appoint_noble through the daemon, invalidating
        the cross-tick nobles cache: an appointment (or a
        failed attempt that half-wrote one) must be visible to
        the very next nobles read, never TTL-delayed."""
        try:
            return ui_appoint_noble(*args, **kwargs)
        finally:
            self._nobles_cache = (-1, None)
            self._nobles_cache_at = 0.0

    def _manager_present(self) -> Optional[bool]:
        """True when a manager is appointed, False when not, None
        when the probe failed (planner skips noble decisions)."""
        probe = self._nobles()
        if probe is None:
            return None
        return bool((probe.get("nobles") or {})
                    .get("MANAGE_PRODUCTION"))

    def _manager_present_cached(self) -> Optional[bool]:
        """The last cached nobles probe's manager verdict, or None.

        The HTTP snapshot route must not run a nobles probe (it is
        a model-facing read that can happen while the game is
        unpaused); it reads the verdict the planner's last tick
        already paid for, the same previous-tick convention as the
        farm plan and the derived sites. None means unknown — no
        probe has landed yet, or the last one failed — never "no
        manager".
        """
        cached = self._nobles_cache[1]
        if not isinstance(cached, dict):
            return None
        return bool((cached.get("nobles") or {})
                    .get("MANAGE_PRODUCTION"))

    def _broker_present(self) -> Optional[bool]:
        """True when a broker (TRADE noble) is appointed, False
        when not, None when the probe failed (planner skips the
        broker appoint). _broker_name cannot carry this: it
        returns None for both absent and unknown, and appointing
        on an unknown would re-appoint over a sitting broker."""
        probe = self._nobles()
        if probe is None:
            return None
        return bool((probe.get("nobles") or {}).get("TRADE"))

    def _broker_name(self) -> Optional[str]:
        """The broker's name (the TRADE noble), or None when no
        broker is appointed or the probe failed. The broker's
        Appraisal skill is what makes trade values accurate."""
        probe = self._nobles()
        if probe is None:
            return None
        trade = (probe.get("nobles") or {}).get("TRADE") or []
        for entry in trade:
            if isinstance(entry, dict) and entry.get("name"):
                return str(entry["name"])
        return None

    def _leader_available(self) -> bool:
        """True when the expedition leader / mayor the liaison meets
        is alive and present (the MEET_WORKERS noble with a live
        citizen unit). False when the probe failed — a failed probe
        is unknown, and the liaison meeting is ended rather than
        surfaced on an unknown (nothing to gain is the safe call)."""
        probe = self._nobles()
        if probe is None:
            return False
        meet = (probe.get("nobles") or {}).get("MEET_WORKERS") or []
        return any(isinstance(e, dict) and e.get("unit_id") is not None
                   for e in meet)

    def _check_goals(self, state: dict[str, Any]) -> None:
        now = time.time()
        if now - self._goal_check_at < 60.0:
            return
        self._goal_check_at = now
        for goal in self.journal.list_goals():
            if goal["done"]:
                continue
            satisfied = evaluate_goal(goal["expression"], state)
            if satisfied:
                self.journal.mark_goal_done(goal["id"])
                if self.bus is not None:
                    self.bus.publish(make_event(
                        "goal_satisfied", "notice",
                        {"goal_id": goal["id"], "name": goal["name"]},
                        source="daemon"))

    # -- VG-36c flag-per-tick trace ----------------------------------
    def _vg36c_read_flag(self) -> Optional[bool]:
        """One cheap Lua read of ``ui.main.autosave_request``, or
        None when DF is unreachable or the output is unparseable.
        Never raises: a failed read is 'unknown', never a dead
        tick — the next tick retries."""
        if self.client is None:
            return None
        try:
            out = self.client.run_lua(
                "print(df.global.ui.main.autosave_request)",
                timeout=10.0)
        except Exception:  # noqa: BLE001 - unknown, retry next tick
            return None
        return _parse_autosave_request(out)

    def _valid_save_dir_name(self, name: Any) -> bool:
        """True when a Lua-read save-dir name names a real save
        dir: a non-empty plain dir name (no separators, not
        ``.``/``..``) that exists under the save root. The
        guard's purpose is to reject garbage from the Lua read,
        not to whitelist ``region*`` names — a gen2 fort dir is
        a valid save dir, and a name that names nothing on disk
        is not. Never raises: an unreadable or malformed name
        is invalid, never a dead tick."""
        if not isinstance(name, str) or not name:
            return False
        if name in (".", "..") or "/" in name or "\\" in name:
            return False
        try:
            return (self.df_dir / "data" / "save" / name).is_dir()
        except (OSError, ValueError):
            return False

    def _vg36c_resolve_save_dir(self) -> Optional[str]:
        """Loaded region dir (e.g. ``"region2-00125-04-12"``,
        or the S2 fort's ``"gen2-region7-00332-01-15"``)
        from ``cur_savegame.save_dir``; when the read fails (DF
        dead) the last-known dir from when DF was alive, or
        None when no dir was ever read. The live read is
        validated by existence, not by name: the old
        ``startswith("region")`` guard rejected the gen2 dir,
        so the resolver never resolved the S2 fort and the
        quicksave verification watched the stale bare
        ``"region2"`` instead (2026-12-03: 5 attempts, 0
        verified). A name is accepted when it is a real dir
        under the save root — that accepts any genuine fort
        dir and rejects garbage, empty, and missing-dir reads,
        which fall back to the last-known dir. VG-36e: NEVER a
        guessed bare ``"region2"`` — crash-6 journal row 8848
        carried the mtime of the stale migrated
        ``region2/world.sav`` (1795807341.0744312), not the
        pinned save's, because this resolver fell back to
        "region2" when run_lua raised; the same stale mtime
        reappeared in fall-19 row 10354 and fall-20 row 11123.
        On a migrated install "region2" is that stale save; on
        a fresh install it is nothing. Either way a guessed dir
        makes the failure-row mtime describe the wrong save, so
        an unknown dir reads as None and the snapshot reports
        absent. Probed fresh each call (same pattern as
        _quicksave_if_due): a reload can move the fort to
        another region mid-run, so a cached name would watch
        the wrong dir. A successful live read refreshes the
        last-known dir. Never raises."""
        if self.client is not None:
            try:
                out = self.client.run_lua(
                    "print(df.global.world.cur_savegame.save_dir)")
                tokens = (out or "").strip().split()
                name = tokens[-1] if tokens else ""
                if self._valid_save_dir_name(name):
                    self._vg36c_save_dir = name
                    return name
            except Exception:  # noqa: BLE001 - fall to last-known
                pass
        return self._vg36c_save_dir

    def _vg36c_snapshot_save_dir(
            self) -> tuple[Optional[float], frozenset[str]]:
        """``(world.sav mtime, dated backup dir names)`` for the
        loaded region. The mtime is None when world.sav is absent
        — or when no save dir is known at all (DF dead and no
        baseline: VG-36e, never the stale bare-region2 mtime).
        Backup dirs match any stem DF may write under (see
        _backup_stems), not just the full save-dir name — a
        long-named save's dated backups sit under the truncated
        stem. Stat calls only, no walks beyond the
        save_root.iterdir() pattern _quicksave_if_due already
        uses. Never raises: an unreadable save dir is an
        unknown snapshot."""
        try:
            save_dir = self._vg36c_resolve_save_dir()
            if save_dir is None:
                return None, frozenset()
            save_root = self.df_dir / "data" / "save"
            save_path = save_root / save_dir / "world.sav"
            mtime = (save_path.stat().st_mtime
                     if save_path.exists() else None)
            stems = _backup_stems(save_dir)
            backups = frozenset(
                p.name for p in save_root.iterdir()
                if p.is_dir()
                and any(p.name.startswith(s) for s in stems))
            return mtime, backups
        except Exception:  # noqa: BLE001 - unknown snapshot
            return None, frozenset()

    def _vg36c_baseline_at_start(self) -> None:
        """VG-36c start-time baseline: journal the initial
        autosave_request value (``autosave_request_initial``) and
        the save-dir snapshot (``save_dir_baseline``) once, so a
        later flip/change has a 'from' to compare against.
        Best-effort: an unreachable DF journals nothing and the
        first planner tick baselines instead. Never raises, so
        start() can never fail on it."""
        try:
            flag = self._vg36c_read_flag()
            if flag is not None:
                # Journal BEFORE updating state (same reason as in
                # _vg36c_trace_tick): a failed write must not mark
                # the value as known without a journal row.
                self.journal.log_event(
                    "autosave_request_initial",
                    "autosave_request initial value: "
                    f"{str(flag).lower()}")
                self._vg36c_last_flag = flag
            mtime, backups = self._vg36c_snapshot_save_dir()
            self._vg36c_save_baseline = (mtime, backups)
            self.journal.log_event(
                "save_dir_baseline",
                "save dir baseline: world.sav mtime "
                f"{mtime if mtime is not None else 'absent'}; "
                f"backups: {', '.join(sorted(backups)) or 'none'}")
        except Exception as exc:  # noqa: BLE001 - never kill start
            print(f"dfh vg36c: baseline failed: {exc}", flush=True)

    def _vg36c_trace_tick(
            self, game_tick: Optional[int] = None) -> None:
        """VG-36c per-tick trace: read autosave_request once and
        snapshot the save dir; journal ONLY on change. A flip
        journals ``autosave_request_flipped`` (old -> new, with
        the game tick and the planner tick number, so a flip to
        true is unmissable); a moved world.sav mtime or a changed
        backup set journals ``save_dir_changed`` (before/after
        mtimes, added/removed backups). The first successful flag
        read journals as ``autosave_request_initial`` when start()
        never got one; the first snapshot baselines silently.
        Never raises: an RPC failure or a journal failure
        degrades to silence and the tick goes on."""
        try:
            planner_tick = (self.planner.ticks
                            if self.planner is not None else 0)
            flag = self._vg36c_read_flag()
            if flag is not None:
                if self._vg36c_last_flag is None:
                    # Journal BEFORE updating state: if the journal
                    # write fails, the next tick retries the event
                    # instead of silently dropping it.
                    self.journal.log_event(
                        "autosave_request_initial",
                        "autosave_request initial value: "
                        f"{str(flag).lower()}; "
                        f"planner tick {planner_tick}",
                        tick=game_tick)
                    self._vg36c_last_flag = flag
                elif flag != self._vg36c_last_flag:
                    old = self._vg36c_last_flag
                    self.journal.log_event(
                        "autosave_request_flipped",
                        "autosave_request flipped "
                        f"{str(old).lower()} -> {str(flag).lower()}; "
                        f"planner tick {planner_tick}",
                        tick=game_tick)
                    self._vg36c_last_flag = flag
            mtime, backups = self._vg36c_snapshot_save_dir()
            if self._vg36c_save_baseline is None:
                self._vg36c_save_baseline = (mtime, backups)
            elif (mtime, backups) != self._vg36c_save_baseline:
                old_mtime, old_backups = self._vg36c_save_baseline
                added = sorted(backups - old_backups)
                removed = sorted(old_backups - backups)
                self.journal.log_event(
                    "save_dir_changed",
                    "save dir changed: world.sav mtime "
                    f"{old_mtime if old_mtime is not None else 'absent'} "
                    f"-> {mtime if mtime is not None else 'absent'}; "
                    f"backups added: {', '.join(added) or 'none'}; "
                    f"backups removed: {', '.join(removed) or 'none'}; "
                    f"planner tick {planner_tick}",
                    tick=game_tick)
                self._vg36c_save_baseline = (mtime, backups)
        except Exception as exc:  # noqa: BLE001 - never kill the tick
            print(f"dfh vg36c: trace failed: {exc}", flush=True)

    def _log_d_init_settings(self) -> None:
        """H8: read ``data/init/d_init.txt`` once at daemon start
        and journal the AUTOSAVE/AUTOBACKUP settings, so a config
        mismatch is visible in the first minute of every daemon
        log instead of discovered after a crash. Warning only:
        the save itself is unchanged. A missing/unreadable file
        or one with neither setting logs nothing."""
        path = self.df_dir / "data" / "init" / "d_init.txt"
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return
        settings: dict[str, str] = {}
        for line in text.splitlines():
            m = re.match(r"\[(AUTOSAVE|AUTOBACKUP):([^\]]+)\]",
                         line.strip())
            if m:
                settings[m.group(1)] = m.group(2).strip()
        if not settings:
            return
        autosave = settings.get("AUTOSAVE", "unknown")
        autobackup = settings.get("AUTOBACKUP", "unknown")
        detail = (f"AUTOSAVE={autosave} AUTOBACKUP={autobackup} "
                  f"({path})")
        if autobackup != "YES":
            detail += (" — WARNING: AUTOBACKUP is not YES, so "
                       "quicksave writes no dated backup")
        self.journal.log_event("d_init_settings", detail)
        print(f"dfh daemon: d_init {detail}", flush=True)

    def _handle_fort_ended(self, signal: str, focus: Any,
                           game_tick: Optional[int]) -> bool:
        """Record the fort's end, once, and stop the loop (VG-43).

        Journals ONE ``fort_ended`` event (deduped on
        ``_fort_ended`` — later signals in the same run return
        False and journal nothing), carrying the evidence: which
        signal fired, the focus, the world.sav state from the
        VG-36c save-dir snapshot, the last game tick, and that
        no death is required or expected. Then stops the loop
        cleanly: set_loop_paused persists the pause (a restart
        starts paused too — right for a fallen fort; a
        resurrection must resume the loop explicitly, as LP-16
        already established) and pauses the game, and
        _planner_loop breaks out on the flag so no further
        ticks run. Do NOT kill DF: the title screen is a valid
        state and the supervisor/reload path owns DF. A clean
        stop, not a failure, so the supervisor does not
        relaunch into a missing save (H3's pre-flight already
        refuses one). Returns True when this call fired.

        Signals (precedence is evaluation order in
        _planner_tick): ``world_sav_absent`` (witnessed
        present -> absent transition, any focus),
        ``export_region`` (the game-over modal held, or its
        dismiss failed), ``export_region_dismissed`` (the
        modal cleared by dialogs.advance), ``title_no_fort``
        (title screen with world.sav absent).
        """
        if self._fort_ended:
            return False
        self._fort_ended = True
        try:
            _mtime, _backups = self._vg36c_snapshot_save_dir()
        except Exception:  # noqa: BLE001 - absent, not fatal
            _mtime = None
        detail = format_fort_ended_detail(
            signal, focus, _mtime, game_tick)
        tick = (game_tick if isinstance(game_tick, int)
                and not isinstance(game_tick, bool) else None)
        self.journal.log_event("fort_ended", detail, tick=tick)
        print(f"dfh planner: fort ended ({signal}); stopping "
              f"the loop", flush=True)
        self.set_loop_paused(True)
        return True

    def _journal_gate_decision(self, focus: Any, decision: str,
                               reason: str) -> bool:
        """Journal a VG-51 gate decision once per distinct decision
        (VG-51 follow-up).

        The gate's decision inputs (capture outcome,
        classification, baseline vs poller tick) used to be
        invisible: an engage left only the advance's failure row
        (instance 12), and a failed capture left nothing at all.
        A ``dialog_gate_decision`` row names the decision (ignore
        / engage) and the reason, so the next instance is
        diagnosable from the journal alone. Fires once per
        distinct decision — the dedup key is the focus + decision
        + reason, so a repeated tick on the same popup with the
        same inputs stays silent (one row per decision point,
        not per tick); a changed input (a new capture reason, a
        moved tick) journals again. The key clears on a playable
        screen (see _planner_tick), so a new popup episode
        journals fresh. Returns True when a row was written.
        Never raises: a failed journal write must not kill the
        tick.
        """
        if not isinstance(focus, str) or not focus:
            return False
        if not isinstance(decision, str) or not decision:
            return False
        if not isinstance(reason, str) or not reason:
            return False
        key = f"{focus}|{decision}|{reason}"
        if key == self._last_gate_decision_key:
            return False
        detail = (f"textviewer {focus!r} gate: {decision} — {reason}")
        try:
            self.journal.log_event("dialog_gate_decision", detail)
        except Exception:  # noqa: BLE001 - never kill the tick
            # Journal BEFORE updating state: a failed write leaves
            # the dedup unset, so the next tick retries the event
            # instead of silently dropping it.
            return False
        self._last_gate_decision_key = key
        return True

    def _journal_menu_stalled(self, focus: Any, detail: str) -> None:
        """Journal a menu stall once per focus (VG-50).

        The VG-50 stall (2026-12-01, ~8 min) was invisible: the
        loop printed "tick skipped (no fort loaded...)" with no
        journal row. A tick skipped on a DFHack menu focus gets a
        distinct ``menu_stalled`` row naming the focus, once per
        focus value — later ticks on the same menu stay silent
        until the game is back on a playable screen (which resets
        the dedup; see _planner_tick). Never raises: a failed
        journal write must not kill the tick.
        """
        if not isinstance(focus, str) or not focus:
            return
        if focus == self._last_menu_stalled_focus:
            return
        try:
            self.journal.log_event("menu_stalled", detail)
        except Exception:  # noqa: BLE001 - never kill the tick
            # Journal BEFORE updating state: a failed write leaves
            # the dedup unset, so the next tick retries the event
            # instead of silently dropping it.
            return
        self._last_menu_stalled_focus = focus

    def _capture_held_dialog(self, focus: Any) -> None:
        """Capture a held dialog's text (VG-43, kill-switch path).

        Calls dialogs.capture_held_textviewer — read-only: no
        dismiss, no pause, no keys, no state change — and
        journals the result as its own ``dialog_text_captured``
        row (the captured title/page/text, or the reason when
        the focus is not a textviewer or the read failed).
        Never raises: a failed capture journals its reason and
        the tick goes on.
        """
        from . import dialogs

        try:
            capture = dialogs.capture_held_textviewer(
                self.client, focus)
        except Exception as exc:  # noqa: BLE001 - never kill tick
            capture = {"ok": False,
                       "reason": f"capture failed: {exc}"}
        try:
            detail = dialogs.textviewer_capture_detail(capture)
        except Exception:  # noqa: BLE001 - never kill the tick
            detail = "textviewer capture unreadable"
        self.journal.log_event("dialog_text_captured", detail)

    def _last_bus_report_text(self) -> Optional[str]:
        """Newest bus report text (VG-51 failure-row fallback).

        The bus carries the game's announcement reports (the
        poller's report section) independent of the game-side
        capture: when the advance dies before the LP-17 capture
        runs, the last report is the only surviving copy of the
        textviewer's text. Scans _recent_events newest-first for
        a type "report" event with a non-empty string data.text.
        Returns None when there is none. Never raises.
        """
        try:
            for event in reversed(self._recent_events or []):
                if not isinstance(event, dict):
                    continue
                if event.get("type") != "report":
                    continue
                data = event.get("data")
                if not isinstance(data, dict):
                    continue
                text = data.get("text")
                if isinstance(text, str) and text:
                    return text
        except Exception:  # noqa: BLE001 - fallback is best-effort
            return None
        return None

    def _fort_loaded_now(self) -> tuple[Optional[bool], Optional[str]]:
        """Stop-time fort check (VG-43/LP-16): is a fort loaded
        right now? Returns (loaded, focus): True when the focus
        probe says a fort is loaded, False when it says a menu
        screen (or the fort already ended — no probe needed),
        None when the probe fails and the state is unknown. A
        failed probe must NOT read as "no fort": stop() attempts
        the quicksave as before in that case, and
        _quicksave_if_due itself fails fast against a dead game.

        VG-50: a DFHack menu focus is not evidence of no fort —
        the focus lies (live 2026-12-01). Only a CONFIRMED loaded
        world flips a menu focus to True. A failed world probe or
        an unloaded world keeps False: the focus probe itself
        succeeded, so this is not the "unknown" case above — and
        a menu-state game never processes a save, so the stop-time
        quicksave stays skipped rather than burning its poll.
        """
        if self._fort_ended:
            return False, None
        if self.client is None:
            return None, None
        try:
            from .ui import fort_loaded, fort_loaded_world, get_focus
            probe = get_focus(self.client, timeout=10.0)
        except Exception:  # noqa: BLE001 - unknown, not "no fort"
            return None, None
        focus = probe.get("focus") if probe.get("ok") else None
        if focus is None:
            return None, None
        loaded = fort_loaded(focus)
        if loaded is False and isinstance(focus, str) \
                and focus.startswith("dfhack/lua/"):
            if fort_loaded_world(self.client) is True:
                return True, focus
        return loaded, focus

    def _expected_backup_name(self, save_dir: str) -> Optional[str]:
        """Dated-backup name the next autosave would write, or
        None when the in-game date is unreadable (VG-44).

        One Lua read of cur_year/cur_year_tick (same pattern as
        _vg36c_read_flag: ``df.global.cur_year`` and
        ``df.global.cur_year_tick`` are what status.lua already
        reads for the observe clock). Never raises: an
        unreachable DF or an unparseable read is 'unknown' and
        the caller proceeds as before — the post-save tripwire
        in _quicksave_if_due is the backstop for those cases.
        """
        if self.client is None:
            return None
        parsed = _read_game_date(self.client)
        if parsed is None:
            return None
        try:
            # DF writes the backup under the truncated stem when
            # the save-dir name is long (the last stem), the full
            # name otherwise — the full name would name a dir DF
            # never writes, and the collision pre-check would be
            # blind for long-named saves (S2's would be
            # gen2-region7-00332-01-15-...; DF writes
            # gen2-region7-00332-0-...).
            return _dated_backup_name(
                _backup_stems(save_dir)[-1], parsed[0], parsed[1])
        except ValueError:
            return None

    def _quicksave_never_started_cause(self) -> str:
        """Best-effort cause for a quicksave poll that saw no
        save activity at all (no staging writes, no backup, no
        world.sav advance). The game is re-paused by now and
        not saving, so these reads should answer; every read
        is guarded — an unreadable state reports as such
        instead of raising. The current focus is the first
        suspect: a dialog that survived the runway dismiss,
        or one that opened mid-window."""
        try:
            from .ui import get_focus
            probe = get_focus(self.client, timeout=10.0)
            focus = probe.get("focus") if probe.get("ok") else None
        except Exception:  # noqa: BLE001 - unknown, keep diagnosing
            focus = None
        if isinstance(focus, str):
            from . import dialogs
            kind, _ok, _why = dialogs.classify_focus(focus)
            if kind != "non_modal":
                return (f"blocking dialog {focus!r} ({kind}) is "
                        "still open")
        try:
            paused = get_paused(self.client)
        except Exception:  # noqa: BLE001 - unknown, keep diagnosing
            paused = None
        if paused is True:
            return ("the game is still paused — the unpause did "
                    "not take")
        flag = self._vg36c_read_flag()
        if flag is True:
            return ("the autosave flag is still set and the game "
                    "is running, but no save started")
        if flag is False:
            return ("the autosave flag was consumed but no backup "
                    "or world.sav advance appeared")
        return "the game state could not be read (RPC timeout)"

    def _write_live_save_pointer(self, save: str,
                                 source: str) -> None:
        """Record the newest verified saved state for the
        supervisor (live-save pointer, 2026-12-11). The unit
        pin went stale when the fort was played from a dated
        backup; the pointer is what run_df loads. Best
        effort but loud: a failed write is journaled, never
        a dead quicksave — run_df's advance-to-newest-backup
        resolution is the backstop."""
        try:
            save_pointer.write_pointer(
                self.state_dir / save_pointer.POINTER_FILENAME,
                save, source=source)
        except Exception as exc:  # noqa: BLE001 - journal, continue
            self.journal.log_event(
                "daemon_error",
                f"live-save pointer write failed for {save}: "
                f"{exc} — supervisor resolution will advance "
                "to the newest dated backup instead")
        # Scheduled live checkpoint (2026-12-13): the pointer
        # only ever names a verified save, so this is the safe
        # moment to copy it outside the DF tree.
        self._checkpoint_live_save(save, source)
        self._last_live_checkpoint_check = time.time()

    def _checkpoint_live_save(self, save: str,
                              source: str) -> None:
        """Copy the on-disk save outside the DF tree (scheduled
        live checkpoint, 2026-12-13). Best effort but loud,
        exactly like the pointer write: a failed checkpoint is
        journaled, never a dead quicksave/tick — the next
        verified quicksave or periodic check retries. Deduped
        by world.sav hash inside create_live_checkpoint, so
        calling this on every pointer write costs one hash of
        world.sav when nothing changed."""
        keep = self.config.live_checkpoint_keep
        if keep <= 0:
            return
        # The save name comes from the pointer file / quicksave
        # resolution: it must be one path component, never a
        # traversal out of the save root.
        if not save or "/" in save or "\\" in save \
                or save in (".", ".."):
            self.journal.log_event(
                "daemon_error",
                f"live checkpoint refused: bad save name "
                f"{save!r}")
            return
        save_dir = self.df_dir / "data" / "save" / save
        if not (save_dir / "world.sav").is_file():
            return
        disk_ok, free_bytes = disk_space_ok(
            self.state_dir, self.config.min_free_disk_bytes)
        if not disk_ok:
            self.journal.log_event(
                "daemon_error",
                "DISK SPACE LOW: live checkpoint skipped — "
                f"{free_bytes} bytes free, below the "
                f"{self.config.min_free_disk_bytes}-byte "
                "threshold; the fort's only copy is inside the "
                "DF tree until disk is freed")
            return
        try:
            with self._live_checkpoint_lock:
                result = checkpoints.create_live_checkpoint(
                    save_dir, self.state_dir / "checkpoints",
                    keep=keep,
                    note=f"live checkpoint ({source})")
        except Exception as exc:  # noqa: BLE001 - journal, continue
            self.journal.log_event(
                "daemon_error",
                f"live checkpoint failed for {save}: {exc} — "
                "the fort's only copy is inside the DF tree "
                "until the next checkpoint lands")
            return
        if result.get("created"):
            self.journal.log_event(
                "live_checkpoint",
                f"checkpoint {result['name']} of {save} stored "
                f"outside the DF tree at "
                f"{self.state_dir / 'checkpoints'} "
                f"({result['total_bytes']} bytes, verified; "
                f"pruned {result['pruned'] or 'none'})")
        if result.get("kept_corrupt"):
            self.journal.log_event(
                "daemon_error",
                "live checkpoint retention kept corrupt "
                f"checkpoint(s) {result['kept_corrupt']} — "
                "inspect them; they are not counted as "
                "restore points")

    def _live_checkpoint_loop(self) -> None:
        """Scheduled live checkpoints on their own thread.

        The tick tail alone is not a schedule: a planner tick
        body runs 200-700 s on the live fort (and far longer
        under load — scratch proof 2026-12-13: no tick tail
        in ~6 min), so a fresh embark could sit uncheckpointed
        for the whole first tick. This thread checks
        immediately at startup (before seeding/planner) and
        then every live_checkpoint_interval; it touches only
        files (pointer + on-disk save), never RPC, so it
        cannot race the game. The quicksave hook remains the
        primary path; dedupe makes overlap one hash."""
        while not self._stop.is_set():
            try:
                self._checkpoint_pointer_if_due(force=True)
            except Exception as exc:  # noqa: BLE001 - keep going
                self.journal.log_event(
                    "daemon_error",
                    f"live checkpoint loop failed: {exc}")
            self._stop.wait(
                self.config.live_checkpoint_interval)

    def _checkpoint_pointer_if_due(self,
                                   force: bool = False) -> None:
        """Periodic live-checkpoint check: covers
        the stretches the quicksave hook cannot — a fresh
        embark before its first quicksave is due, and a run of
        quicksave failures where the on-disk save is stale but
        still the only copy. Throttled to
        live_checkpoint_interval; dedupe makes a no-change
        check one world.sav hash."""
        if self.config.live_checkpoint_keep <= 0:
            return
        now = time.time()
        if not force and now - self._last_live_checkpoint_check \
                < self.config.live_checkpoint_interval:
            return
        self._last_live_checkpoint_check = now
        pointer = save_pointer.read_pointer(
            self.state_dir / save_pointer.POINTER_FILENAME)
        save = pointer.get("save") if isinstance(pointer, dict) \
            else None
        if isinstance(save, str) and save:
            self._checkpoint_live_save(save, "periodic-check")

    def _quicksave_if_due(self, force: bool = False,
                           budget_s: Optional[float] = None) -> None:
        """Attempt a quicksave when due (or forced).

        ``budget_s`` caps the poll to the seconds the caller has
        left (stop() passes what is left of the systemd stop
        window); None means the configured poll budget governs.
        """
        now = time.time()
        if not force and now - self._last_quicksave < \
                self.config.quicksave_interval:
            return
        if self.client is None:
            return
        self._last_quicksave = now
        # The region is the one CURRENTLY LOADED, not a hardcoded
        # one: the daemon was built for region1 (Athelunol) and the
        # quicksave check kept watching region1/world.sav after the
        # fort moved to region2, so it reported failure even when
        # region2 saved fine — and the save was never verified.
        # The shared VG-36c resolver reads
        # df.global.world.cur_savegame.save_dir and validates the
        # name by existence under the save root (never a
        # startswith("region") whitelist: the S2 fort's
        # gen2-region7-00332-01-15 was rejected by it, so the
        # verification watched the stale bare "region2" and
        # every 2026-12-03 S2 attempt failed unverified). An
        # unknown dir is a loud failure, not a guessed one: no
        # save is attempted against a dir that may not exist,
        # and the poll is not burned on it.
        save_dir = self._vg36c_resolve_save_dir()
        if save_dir is None:
            self.journal.log_event(
                "daemon_error",
                "QUICKSAVE FAILED: save dir unknown — the Lua "
                "probe failed and no save dir was ever read, so "
                "there is no dir to verify a save against; the "
                "save was not attempted")
            return
        save_root = self.df_dir / "data" / "save"
        # H9 disk-space guard: below the threshold, stop
        # creating backups and alert — never fail the game to
        # save disk. The quicksave is skipped outright (the
        # autosave flag is what produces the dated backup, so
        # there is no "save without backing up"); the game keeps
        # playing and the next due quicksave retries. Checked
        # here, after the save dir is known and before any save
        # is attempted, so every caller (periodic tick, forced
        # stop-time save, /v1/control/quicksave) is covered.
        disk_ok, free_bytes = disk_space_ok(
            save_root, self.config.min_free_disk_bytes)
        if not disk_ok:
            self.journal.log_event(
                "daemon_error",
                "DISK SPACE LOW: "
                f"{free_bytes} bytes free on the save "
                f"filesystem, below the "
                f"{self.config.min_free_disk_bytes}-byte "
                f"threshold — quicksave skipped, no backup "
                f"created; the game keeps playing. Free disk "
                f"or prune old backups (scripts/prune_backups.py)")
            return
        save_path = save_root / save_dir / "world.sav"
        before_mtime = (save_path.stat().st_mtime
                        if save_path.exists() else 0.0)
        # Backup dirs match any stem DF may write under (the
        # truncated stem when the name is long — see
        # _backup_stems), not just the full save-dir name.
        stems = _backup_stems(save_dir)
        before_backups = {p.name for p in save_root.iterdir()
                          if p.is_dir()
                          and any(p.name.startswith(s)
                                  for s in stems)}
        # VG-44 tripwire baseline: the world.sav mtime of each
        # pre-existing backup (the base dir itself excluded — its
        # world.sav is MEANT to advance). The old verification
        # only looked for a NEW dir name, so an autosave that
        # wrote INTO an existing same-date dir was invisible —
        # journal rows 9448/9462 (2026-11-30) both read "no new
        # backup appeared (world.sav advanced)" while the save
        # had in fact overwritten the 07-16 backup in place,
        # twice. The tripwire below compares these mtimes.
        before_backup_sav = {
            name: _backup_sav_mtime(save_root / name)
            for name in before_backups if name != save_dir}
        # VG-44: never trigger an autosave the game would land on
        # an existing dated backup. DF names the backup from the
        # CURRENT in-game date, so after a restore the fort sits
        # on the restore point's date and the next quicksave
        # overwrites the very backup it was restored from
        # (2026-11-30: the 07-16 backup, twice — rows 9448/9462).
        # The daemon cannot rename DF's target (the name is DF's
        # choice, not a parameter), so the fix is to not fire at
        # all when the target already holds a complete backup:
        # that backup already IS the date's save, and the next
        # quicksave — after the date rolls over, minutes of play
        # later — saves normally. A failed or unknown probe never
        # blocks the save; the tripwire below is the backstop.
        # (1) No fort loaded: stop() already skips this case, but
        # the /v1/control/quicksave endpoint (the m1 exit
        # quicksave) reaches here directly — guard in the choke
        # point so every caller is covered. Unknown (probe
        # failed) still attempts the save, as in stop().
        loaded, focus = self._fort_loaded_now()
        if loaded is False:
            focus_s = (f"focus {focus!r}"
                       if focus is not None else "fort ended")
            self.journal.log_event(
                "quicksave_skipped",
                "no fort loaded "
                f"({focus_s}); quicksave skipped — "
                "the menu-state game never processes a save")
            return
        # (2) Same-date backup already exists: skip, journal the
        # name, leave the backup byte-identical. A dir without
        # world.sav is a partial backup, not a restore point —
        # the save proceeds and DF overwrites the partial dir.
        expected = self._expected_backup_name(save_dir)
        if expected is not None:
            target = save_root / expected
            if (target.is_dir()
                    and _backup_sav_mtime(target) is not None):
                self.journal.log_event(
                    "quicksave_skipped",
                    f"dated backup {expected} already exists; "
                    "quicksave skipped — the existing backup is "
                    "left untouched")
                # That backup IS the current date's saved
                # state; point the supervisor at it.
                self._write_live_save_pointer(
                    expected, "daemon-quicksave-existing")
                return
        # The staging file DF writes while a save is in flight
        # (data/save/current/world.sav): the base world.sav and
        # the dated backup only land when the whole save is
        # done, so a poll that watches only those two signals
        # cannot tell a slow save from a save that never
        # started. The staging stat below is the live-progress
        # signal: it appears and grows while DF serializes. A
        # stale staging file from an interrupted save has a
        # fixed size/mtime, so progress is a CHANGE against
        # the pre-save snapshot, never the file's mere
        # existence.
        staging_path = save_root / "current" / "world.sav"

        def _staging_stat() -> Optional[tuple[float, int]]:
            try:
                st = staging_path.stat()
                return (st.st_mtime, st.st_size)
            except OSError:
                return None

        staging_before = _staging_stat()
        # (3) A blocking dialog freezes the tick even when the
        # pause flag is clear, and the autosave flag is never
        # consumed while one is up (live 2026-12-04: the
        # noble-list dialog open through a 90 s stop-time
        # window left autosave_request true at the next start;
        # reproduced on scratch: 150 s unpaused with
        # layer_noblelist/List open, tick frozen, flag true, no
        # staging activity — while the same fort without the
        # dialog saved in ~110 s). Clear the runway BEFORE the
        # flag is set: dismiss a dismissable dialog via the
        # tick's own dismiss path (its removal lands when the
        # game loop runs — the unpause below), and refuse to
        # burn the poll on a screen that cannot be dismissed.
        # A failed focus probe is unknown, not "no fort": the
        # save is attempted as before.
        try:
            from .ui import get_focus
            probe = get_focus(self.client, timeout=10.0)
            runway_focus = probe.get("focus") \
                if probe.get("ok") else None
        except Exception:  # noqa: BLE001 - unknown, attempt the save
            runway_focus = None
        if isinstance(runway_focus, str):
            from . import dialogs
            kind, _ok, _why = dialogs.classify_focus(runway_focus)
            if kind in ("dismissable", "dfhack_menu"):
                try:
                    audit = dialogs.dismiss_current(self.client)
                except Exception as exc:  # noqa: BLE001 - don't burn poll
                    self.journal.log_event(
                        "quicksave_blocked",
                        f"blocking dialog {runway_focus!r} could not "
                        f"be dismissed ({exc}); quicksave not "
                        "attempted — the game stays paused")
                    return
                if not audit.get("dismissed"):
                    self.journal.log_event(
                        "quicksave_blocked",
                        f"blocking dialog {runway_focus!r} refused "
                        "dismiss; quicksave not attempted — the "
                        "game stays paused")
                    return
                self.journal.log_event(
                    "dialog_dismissed",
                    dialogs.journal_detail(audit)
                    + " (pre-quicksave runway; removal lands on "
                    "the unpause below)")
            elif kind in ("undismissable", "unknown"):
                self.journal.log_event(
                    "quicksave_blocked",
                    f"blocking dialog {runway_focus!r} ({kind}) is "
                    "open; quicksave not attempted — the autosave "
                    "flag is never consumed while a modal is up")
                return
            # "non_modal" (dwarfmode/Default, ...) proceeds.
        # The save mechanism (verified live 2026-11-27): DFHack's
        # `quicksave` command shows an overlay whose render() sets
        # the autosave flag — but the overlay never renders while
        # the game is paused, so the flag is never set and no save
        # lands (the daemon's quicksave silently did nothing for
        # weeks; phase 4 already noted a quicksave that did not
        # update the save). Set the flag DIRECTLY via Lua
        # (ui.main.autosave_request = true) and UNPAUSE the game so
        # its main loop processes it — the save only happens while
        # the game is running. The autosave updates world.sav AND
        # writes a dated backup folder named from the current
        # in-game date (VG-44: the old comment claimed it did NOT
        # update world.sav — rows 9448/9462 prove it does, and
        # the 22:37 overwrite put the same md5 in both), so the
        # verification looks for a NEW backup folder. The game is
        # re-paused in a finally — a save must never leave it
        # running.
        try:
            with self.lock:
                self.client.run_lua(
                    "df.global.ui.main.autosave_request = true")
        except Exception as exc:  # noqa: BLE001 - save failure is logged
            self.journal.log_event(
                "daemon_error", f"quicksave failed to set the flag: {exc}")
            return
        # H3/H4 (2026-11-27, external review): the unpause window
        # holds daemon.lock — which IS the server's rpc_lock
        # (create_server is called with lock=self.lock) — so no
        # other thread can run RPC reads while the game is running,
        # the reads-while-running pattern the repo documents as a
        # run-killer. `saved` is bound before the try so the publish
        # below can never read an unbound name.
        # H8: the two success signals are tracked separately so
        # the failure log can tell them apart — a save that
        # advanced world.sav but wrote no dated backup (e.g.
        # AUTOBACKUP:NO) is a different failure from a save that
        # did not process at all.
        saved = False
        new_backup = False
        sav_advanced = False
        # Whether the staging file moved at any point during the
        # poll, and when it last moved (poll-clock time): the
        # extension below is granted only while the save is
        # actively writing at the deadline.
        staging_progress = False
        last_progress_at: Optional[float] = None
        staging_prev = staging_before
        # H10: the save is in flight for the whole unpause window
        # below — the tick-watch clock does not run while this is
        # set, so a long save never reads as a hang.
        self._tw_save_in_flight = True
        try:
            # The unpause verification read can time out once the
            # save it triggered starts serializing: the game
            # thread is busy for the whole save (45-200 s),
            # past the 30 s RPC timeout, so a timeout there
            # means the save may already be running — not that
            # the unpause failed (live 2026-12-04: the stop-time
            # quicksave logged "shutdown quicksave failed:
            # timed out after 30.0s" for a save that landed a
            # new backup 2 s later). The poll below is file-only,
            # so it proceeds either way and the end-of-poll
            # diagnosis names the outcome. A verification _Fail
            # is different: the flag did not stick, so the game
            # is still paused and no save can start — that
            # re-raises and aborts the attempt (the game stays
            # paused, which is the safe state).
            try:
                with self.lock:
                    set_paused(self.client, False)
            except Exception as exc:  # noqa: BLE001 - see above
                from dfhack_rpc import TransportError
                if not isinstance(exc, TransportError):
                    raise
                # Timeout only: the save may already be running;
                # the file poll decides.
            with self.lock:
                poll_started = time.time()
                deadline = (poll_started
                            + self.config.quicksave_poll_seconds)
                if budget_s is not None:
                    deadline = min(deadline,
                                   poll_started + budget_s)
                extended_until = (
                    deadline
                    + self.config.quicksave_progress_extension_seconds)
                if budget_s is not None:
                    extended_until = min(extended_until,
                                         poll_started + budget_s)
                extended = False
                while True:
                    time.sleep(5)
                    now_backups = {p.name for p in save_root.iterdir()
                                   if p.is_dir()
                                   and any(p.name.startswith(s)
                                           for s in stems)}
                    after_mtime = (save_path.stat().st_mtime
                                   if save_path.exists() else 0.0)
                    if now_backups - before_backups:
                        new_backup = True
                    if after_mtime > before_mtime:
                        sav_advanced = True
                    if new_backup or sav_advanced:
                        saved = True
                        break
                    cur_staging = _staging_stat()
                    if (cur_staging is not None
                            and cur_staging != staging_prev):
                        staging_progress = True
                        last_progress_at = time.time()
                    staging_prev = cur_staging
                    now = time.time()
                    if now < deadline:
                        continue
                    if (not extended
                            and staging_progress
                            and last_progress_at is not None
                            and now - last_progress_at <= 10.0
                            and extended_until > deadline):
                        deadline = extended_until
                        extended = True
                        continue
                    break
        finally:
            self._tw_save_in_flight = False
            # Re-pause, retrying once: the first attempt can
            # time out while the save is still serializing (the
            # game thread is busy); by the retry the save has
            # usually finished and the RPC answers. A failed
            # re-pause is still best-effort — shutdown
            # continues — but it is now loud: a stopped daemon
            # must never leave the fort running unsupervised,
            # and the supervisor's pause_guard is the only
            # backstop left.
            repause_error: Optional[Exception] = None
            for attempt in (1, 2):
                try:
                    with self.lock:
                        set_paused(self.client, True)
                    repause_error = None
                    break
                except Exception as exc:  # noqa: BLE001 - retry, then loud
                    repause_error = exc
                    if attempt == 1:
                        time.sleep(5)
            if repause_error is not None:
                self.journal.log_event(
                    "daemon_error",
                    f"shutdown re-pause failed after retry: "
                    f"{repause_error} — the game may be left "
                    "running; the supervisor pause_guard is the "
                    "backstop")
        # Grace re-list (2026-12-04, daemon_error 2772): the
        # dated backup can land ~1 s after the poll's final
        # listing — the dir's mtime was 06:25:34.7 and the
        # "no new backup appeared" error 06:25:35.3, for a
        # save that was never lost. When the poll's verdict
        # would be a failure, sleep the configured grace and
        # list once more before declaring it: a backup (or a
        # world.sav advance) that lands in the grace counts
        # exactly as if the poll had seen it. The grace is
        # paid ONLY on the failure path — a verified save, or
        # a correct skip (which returns long before here),
        # never waits for it — and the tripwire, the bus
        # event, and the verdict below all read the re-listed
        # state, so a backup that is genuinely still missing
        # after the grace still fails loud.
        if not saved or not new_backup:
            time.sleep(self.config.quicksave_grace_seconds)
            grace_backups = {p.name for p in save_root.iterdir()
                             if p.is_dir()
                             and any(p.name.startswith(s)
                                     for s in stems)}
            grace_mtime = (save_path.stat().st_mtime
                           if save_path.exists() else 0.0)
            if grace_backups - before_backups:
                new_backup = True
            if grace_mtime > before_mtime:
                sav_advanced = True
            if new_backup or sav_advanced:
                saved = True
        if self.bus is not None:
            self.bus.publish(make_event(
                "save", "info", {"saved": saved},
                source="daemon"))
        # VG-44 tripwire: did the save rewrite a PRE-EXISTING
        # dated backup in place? The new-dir check above is blind
        # to that (a same-date autosave lands on the existing dir
        # name), so compare the pre-save world.sav mtimes. Any
        # change names the backup in a loud daemon_error — a
        # silent overwrite must never happen again. (The base
        # dir's world.sav advancing is the expected signal, not
        # an overwrite, and is excluded from the snapshot.)
        overwritten = sorted(
            name for name, mtime in before_backup_sav.items()
            if _backup_sav_mtime(save_root / name) != mtime)
        if overwritten:
            self.journal.log_event(
                "daemon_error",
                "QUICKSAVE OVERWROTE existing dated backup(s) "
                f"{', '.join(overwritten)} — the backup's "
                "world.sav changed during the quicksave; the "
                "restore point for that date is lost")
        if saved:
            # Live-save pointer (2026-12-11): name the folder
            # holding this verified save — the new dated
            # backup when one landed (newest by date), else
            # the loaded folder whose world.sav advanced.
            # An overwritten same-date backup also holds the
            # new state (tripwire above already screamed).
            try:
                new_names = [
                    q.name for q in save_root.iterdir()
                    if q.is_dir()
                    and q.name not in before_backups
                    and any(q.name.startswith(s)
                            for s in stems)]
            except OSError:
                new_names = []
            dated = [n for n in new_names
                     if save_pointer.parse_save_date(n)]
            if dated:
                self._write_live_save_pointer(
                    max(dated,
                        key=lambda n:
                        save_pointer.parse_save_date(n)),
                    "daemon-quicksave")
            elif overwritten:
                self._write_live_save_pointer(
                    overwritten[-1], "daemon-quicksave")
            elif sav_advanced:
                self._write_live_save_pointer(
                    save_dir, "daemon-quicksave")
        if not saved:
            # H8, split two ways (2026-12-04: four consecutive
            # stop-time failures were two different things).
            # (a) The save was still writing when the poll gave
            # up — do NOT call it failed: the backup may land
            # after shutdown, and the old message sent the
            # coordinator hunting a config fault for a save that
            # had in fact landed. (b) The save never started at
            # all — no staging activity, no backup, no advance:
            # the post-poll probe names the cause (a dialog that
            # survived the runway dismiss, an unpause that did
            # not take, a flag that stayed set).
            if staging_progress:
                self.journal.log_event(
                    "daemon_error",
                    f"QUICKSAVE INCOMPLETE: no new {save_dir} "
                    "backup appeared and world.sav did not advance "
                    "within the poll, but the save was still "
                    "writing (data/save/current/world.sav was "
                    "active) when the poll expired — the backup "
                    "may land after shutdown; verify the dated "
                    "backup before assuming the save is lost")
            else:
                cause = self._quicksave_never_started_cause()
                self.journal.log_event(
                    "daemon_error",
                    f"QUICKSAVE FAILED: the save never started "
                    f"({cause}) — no new {save_dir} backup "
                    "appeared and world.sav did not advance; the "
                    "game was re-paused. Check AUTOBACKUP in "
                    "data/init/d_init.txt (AUTOBACKUP:NO means no "
                    "dated backup is ever written)")
        elif not new_backup and not overwritten:
            # The tripwire above already named the cause when a
            # same-date backup was overwritten in place; without
            # it, this is the genuine dated-backups-off case.
            self.journal.log_event(
                "daemon_error",
                f"quicksave finished but no new {save_dir} backup "
                "appeared (world.sav advanced) — dated backups "
                "are off; check AUTOBACKUP in data/init/d_init.txt")

    # -- composed tasks --------------------------------------------------
    def _season_plan(self, state: dict[str, Any],
                     plots: list[dict[str, Any]]
                     ) -> dict[Any, dict[str, Any]]:
        """The season plan (FARMING_PLAN.md Phase 1) for built plots.

        Fresh collects, no cache: each plot's light/biome from a
        fresh site probe, seeds from probe_seeds, crop facts from
        probe_crop per candidate, the season and days left from
        the state's live clock, workshops from the state's
        buildings. A plot whose probe fails reads light None and
        is skipped by the plan with the reason named. When the
        clock is unreadable the season falls back to the first
        crop probe's cur_season and days_left is None — the plan
        then skips the ripeness check and set_farm_crop enforces
        it live instead.
        """
        from .actions import _run_helper
        plan_plots: list[dict[str, Any]] = []
        plot_biomes: dict[Any, Any] = {}
        for plot in plots:
            pid = plot.get("id")
            if pid is None:
                continue
            x1, y1, z = plot["x1"], plot["y1"], plot["z"]
            width = plot["x2"] - x1 + 1
            height = plot["y2"] - y1 + 1
            site = _run_helper(
                self.client, "probe_site.lua",
                {"x": x1, "y": y1, "z": z, "width": width,
                 "height": height, "farm": True})
            farm = (site.get("farm") or {}) if site.get("ok") else {}
            plan_plots.append({"id": pid, "light": farm.get("light"),
                               "tiles": width * height})
            plot_biomes[pid] = farm.get("biomes") or []
        seeds = _run_helper(self.client, "probe_seeds.lua", {})
        by_plant = (seeds.get("by_plant") or {}) \
            if seeds.get("ok") else {}
        crops: dict[str, Any] = {}
        cur_season: Optional[int] = None
        # Probe the role-table candidates AND every seeded raw:
        # the fort's real seed stock is mostly gathered surface
        # crops outside SURFACE_CANDIDATES (Zokunthob RYE 29 /
        # WHITE_MILLET 25 / QUINOA 21), and a crop the plan never
        # probed can never be planted. farm_plan ranks unlisted
        # seeded crops as variety; their live season/depth/biome
        # facts still gate them (trees carry no season flags).
        _cands = list(farm_plan.UNDERGROUND_CANDIDATES
                      + farm_plan.SURFACE_CANDIDATES)
        for _raw in sorted(by_plant):
            if isinstance(_raw, str) and _raw not in _cands:
                _cands.append(_raw)
        for cand in _cands:
            crop = _run_helper(self.client, "probe_crop.lua",
                               {"crop": cand})
            if not crop.get("ok"):
                continue
            crops[cand] = crop
            if cur_season is None:
                cur = crop.get("cur_season")
                if isinstance(cur, int) and not isinstance(cur, bool):
                    cur_season = cur
        year_tick = (state.get("status") or {}).get("year_tick")
        season = farm_plan.season_of_year_tick(year_tick)
        if season is None:
            season = cur_season
        if season is None:
            return {p["id"]: {"plant": None,
                              "why": "cannot read the current season "
                                     "from the live clock or any crop "
                                     "probe"}
                    for p in plan_plots}
        days_left = farm_plan.days_left_for_season(year_tick, season)
        workshops = {b.get("subtype")
                     for b in (state.get("buildings") or {}).get("list")
                     or []
                     if b.get("type") == "Workshop"
                     and isinstance(b.get("subtype"), str)}
        return farm_plan.compute_season_plan(
            plan_plots, crops, by_plant, season, days_left, workshops,
            plot_biomes=plot_biomes)

    def _derive_animals(
            self, state: dict[str, Any]
            ) -> Optional[dict[str, Any]]:
        """The herd for planner rule 2b3 + the Animals section.

        One probe_animals read per planner tick, normalised by
        animals.normalize_probe (malformed = failure, never a
        guessed herd). A fort with no animals in the status
        population skips the probe and reads as an empty herd.
        Failure journals animals_error, clears the cache, and
        returns None — the animal rules stay silent that tick
        rather than acting on a stale herd.
        """
        status = state.get("status") \
            if isinstance(state, dict) else None
        pop = status.get("population") \
            if isinstance(status, dict) else None
        count = pop.get("animals") \
            if isinstance(pop, dict) else None
        if isinstance(count, int) \
                and not isinstance(count, bool) and count == 0:
            self._animals = {"animals": [], "pastures": [], "nest_boxes": []}
            return self._animals
        try:
            from . import animals as animals_mod
            from .actions import _run_helper
            out = _run_helper(self.client, "probe_animals.lua",
                              {}, timeout=30.0)
            self._animals = animals_mod.normalize_probe(out)
        except Exception as exc:  # noqa: BLE001 - advisory
            self.journal.log_event(
                "animals_error", f"animals probe failed: {exc}")
            self._animals = None
            return self._animals
        # Per-animal history (R2-21): one Store sample per
        # animal per in-game day, the citizens' cadence.
        # Advisory: a history failure journals and never
        # kills the tick or the herd read.
        try:
            from .clock import absolute_tick_from_state
            from .store import TICKS_PER_DAY
            now = absolute_tick_from_state(state)
            if now is not None:
                latest = self.store.latest_animal_tick()
                # now > latest: a rewound clock must not
                # sample into the dead timeline (the daily
                # sampler's clear_timeline owns the wipe).
                if latest is None or (now > latest
                        and latest // TICKS_PER_DAY
                        != now // TICKS_PER_DAY):
                    self.store.record_animal_history(
                        now, self._animals.get("animals"))
        except Exception as exc:  # noqa: BLE001 - advisory
            self.journal.log_event(
                "animal_history_error",
                f"animal history sample failed: {exc}")
        return self._animals

    def _derive_fishing(
            self, state: dict[str, Any],
            summary: dict[str, Any]
            ) -> Optional[dict[str, Any]]:
        """Fishing viability for planner rule 2b4 + outcome fish.

        Probed only when the route could fire: edible food at or
        below warn (max(FOOD_WARN, citizens), the planner's own
        threshold) or raw fish in stock awaiting cleaning. In
        peacetime the cached payload is returned untouched and no
        scan runs. Cached FISHING_REPROBE_S between probes. The
        scan centre is the fort centre (Surface bbox) with the
        modal citizen z; without a centre the first citizen's
        position stands in, and with no citizens there is no
        route to staff anyway (None). Failure journals
        fishing_error, clears the cache, returns None — the rule
        stays silent rather than fishing blind.
        """
        from .planner import FOOD_WARN
        eat_now = summary.get("eat_now") \
            if isinstance(summary, dict) else None
        citizens = summary.get("citizens") \
            if isinstance(summary, dict) else None
        by_type = summary.get("items_by_type") \
            if isinstance(summary, dict) else None
        raw_fish = by_type.get("FISH_RAW") \
            if isinstance(by_type, dict) else None
        warn = max(FOOD_WARN, citizens) \
            if isinstance(citizens, int) \
            and not isinstance(citizens, bool) else FOOD_WARN
        low = isinstance(eat_now, int) \
            and not isinstance(eat_now, bool) and eat_now <= warn
        raw = isinstance(raw_fish, int) \
            and not isinstance(raw_fish, bool) and raw_fish > 0
        if not (low or raw):
            return self._fishing
        now = time.monotonic()
        if self._fishing is not None \
                and now - self._fishing_at < FISHING_REPROBE_S:
            return self._fishing
        citizen_list = summary.get("citizen_list") \
            if isinstance(summary, dict) else None
        positions = [c["pos"] for c in citizen_list
                     if isinstance(c, dict)
                     and isinstance(c.get("pos"), list)
                     and len(c["pos"]) == 3
                     and all(isinstance(v, int)
                             and not isinstance(v, bool)
                             for v in c["pos"])] \
            if isinstance(citizen_list, list) else []
        if not positions:
            return None
        cache = getattr(self.server, "spatial_cache", None) \
            if self.server is not None else None
        areas = cache.get("areas") if cache else None
        centre = _fort_centre(areas) \
            if isinstance(areas, dict) else None
        if centre is None:
            cx, cy = positions[0][0], positions[0][1]
        else:
            cx, cy = centre
        zs = [pos[2] for pos in positions]
        cz = max(set(zs), key=zs.count)
        try:
            from . import fishing as fishing_mod
            from .actions import _run_helper
            out = _run_helper(
                self.client, "probe_fishing.lua",
                {"cx": cx, "cy": cy, "cz": cz, "radius": 60},
                timeout=90.0)
            self._fishing = fishing_mod.normalize_probe(out)
            self._fishing_at = now
        except Exception as exc:  # noqa: BLE001 - advisory
            self.journal.log_event(
                "fishing_error", f"fishing probe failed: {exc}")
            self._fishing = None
            self._fishing_at = now
        return self._fishing

    def _derive_farm_plan(
            self, state: dict[str, Any]
            ) -> Optional[dict[Any, Any]]:
        """The season plan for the planner tick (FARMING_PLAN.md
        Phase 1), threaded to decide() as ``farm_plan`` so the
        planner's farm suggestion is the plan's crop — the same
        crop the farm task plants — never a seed-count guess of
        its own (planner-farm-rule-alignment, 2026-12-04).

        The plan is computed only when a built plot actually
        needs a crop: a plot with a known crop state (crop_index
        present) growing nothing brewable. A fort with no such
        plot pays no probes and gets {} (the rule cannot fire
        without a plot anyway); a fort whose plots all grow
        brewables likewise. A cached plan is reused until
        FARM_PLAN_REPROBE_S have passed, and only while it still
        covers exactly the current built plots — a plot built
        since the cache needs a fresh plan, not a missing entry
        (the rule fails closed on a missing entry). A probe
        failure returns None (the rule then only names the need)
        and is journaled, never fatal to the tick; the previous
        plan stays cached, so a transient failure keeps the
        last good suggestion instead of dropping to no plan.
        """
        from .planner import _FARM_CROPS
        buildings = state.get("buildings")
        if isinstance(buildings, dict):
            buildings = buildings.get("list") or []
        if not isinstance(buildings, list):
            return {}
        built = [b for b in buildings
                 if isinstance(b, dict)
                 and b.get("type") == "FarmPlot"
                 and b.get("construction_stage") in (None, 3)]
        if not built:
            return {}
        needy = [b for b in built
                 if "crop_index" in b
                 and not (isinstance(b.get("crop"), str)
                          and b.get("crop") in _FARM_CROPS)]
        if not needy:
            return {}
        now = time.monotonic()
        if (self._farm_plan is not None
                and now - self._farm_plan_at < FARM_PLAN_REPROBE_S
                and set(self._farm_plan)
                == {b.get("id") for b in built
                    if b.get("id") is not None}):
            return self._farm_plan
        try:
            plan = self._season_plan(state, built)
        except Exception as exc:  # noqa: BLE001 - plan is advisory
            self.journal.log_event(
                "farm_plan_error",
                f"season plan failed: {exc}")
            return None
        self._farm_plan = plan
        self._farm_plan_at = now
        return plan

    def _run_farm_task(self, state: dict[str, Any], started: float,
                       wait: float, kwargs: dict[str, Any]
                       ) -> dict[str, Any]:
        """The farm task (PROTOCOL.md §4.3): plant a crop on a built
        farm plot and prove a plant grew.

        Self-contained: it finds the plot, takes the season plan's
        crop for it (FARMING_PLAN.md Phase 1 — staple first,
        industrial second when the workshop exists, variety third,
        dye last; never without seeds or days left to ripen), and
        lets set_farm_crop enforce every precondition before
        anything is written. A caller may pass building_id /
        plant / season to override the choice; a wrong override
        is refused by the action, not planted.

        Success is plant-verified, never jobs-only: after the
        PlantSeeds jobs finish, the task reads the plot rect back
        (probe_farm_plants.lua) and reports success only when a
        planted SEED item of the crop species (in_building, with
        grow_counter) sits on a plot tile that was not there
        before the crop was set. A farm crop is never a plant
        object — the 2026-12-05 guard waited for one, so it
        could never pass (verified live 2026-12-13, Zokunthob
        plot #5 RYE). Jobs completing with no planted seed is
        an honest failure, not a planting. The finish wait also has
        stall detection: a PlantSeeds job set unchanged for
        FARM_JOB_STALL_S is stuck (F2 — its seed is off its
        tile), so the stuck jobs are suspended (never removed)
        and the task fails with the diagnosis instead of burning
        the whole wait.
        """
        def _fail(msg: str, fix: Optional[str] = None
                  ) -> dict[str, Any]:
            out: dict[str, Any] = {
                "ok": False, "action": "task:farm", "reason": msg,
                "detail": msg, "evidence": None,
                "took_ms": round((time.monotonic() - started) * 1000)}
            if fix:
                out["fix"] = fix
            return out

        from .actions import (_run_helper, _wait_for_paused,
                              wait_bound_text)
        plots = [b for b in (state.get("buildings") or {}).get("list")
                 or [] if b.get("type") == "FarmPlot"]
        # The plan is computed over EVERY built plot (the
        # staple-first rule needs the whole plot list); the
        # building_id override only picks which plot this run
        # plants, never narrows the plan — narrowing it would make
        # every single-plot plan name the staple.
        targets = plots
        if kwargs.get("building_id") is not None:
            targets = [b for b in plots
                       if b.get("id") == kwargs["building_id"]]
            if not targets:
                return _fail(
                    f"no farm plot #{kwargs['building_id']}",
                    "Fix: build a farm plot first (action "
                    "build_farm_plot).")
        if not targets:
            return _fail(
                "no farm plot exists",
                "Fix: build a farm plot first (action "
                "build_farm_plot) — the farm task plants a crop, it "
                "does not build the plot.")
        plot = next((b for b in targets
                     if b.get("construction_stage") in (None, 3)), None)
        if plot is None:
            return _fail(
                "a farm plot exists but is still under construction",
                "Fix: wait for the plot to finish building, then run "
                "the farm task again.")
        # The plot's light/biome, from a fresh probe of its rect.
        x1, y1, z = plot["x1"], plot["y1"], plot["z"]
        width = plot["x2"] - x1 + 1
        height = plot["y2"] - y1 + 1
        site = _run_helper(
            self.client, "probe_site.lua",
            {"x": x1, "y": y1, "z": z, "width": width, "height": height,
             "farm": True})
        farm = (site.get("farm") or {}) if site.get("ok") else {}
        light = farm.get("light")
        if light == "mixed":
            return _fail(
                f"farm plot #{plot['id']} has mixed Light and Dark "
                f"tiles — it will never be fully planted",
                "Fix: deconstruct it and rebuild the plot wholly "
                "above ground or wholly underground.")
        plant = kwargs.get("plant")
        plan_why = None
        if plant is None:
            # The season plan (FARMING_PLAN.md Phase 1), computed
            # over every built plot so the staple-first rule lands
            # on the first plot of each light and the rest take the
            # next-ranked crop. The old choice (dark -> plump
            # helmets; light -> the surface crop with the most
            # seeds) ranked by seed count alone; the plan ranks by
            # need. set_farm_crop still enforces every rule, so a
            # wrong plan entry is refused, never planted.
            built = [b for b in plots
                     if b.get("construction_stage") in (None, 3)]
            plan = self._season_plan(state, built)
            entry = plan.get(plot["id"]) or {}
            plant = entry.get("plant")
            plan_why = entry.get("why")
            if plant is None:
                # The plan entry carries the structured biome
                # reason (farm_plan.compute_season_plan): when
                # the fallow IS the biome, the fix names the
                # biome and the useful action instead of the
                # generic seeds/workshop/season advice — none of
                # which helps a biome-mismatched plot. Any other
                # fallow keeps the generic fix byte-identical.
                # No string parsing: the tuple is the same one
                # the why's biome sentence was built from.
                fix = ("Fix: gather plants to get seeds, build the "
                       "workshop the industrial crop needs, or wait "
                       "for next season.")
                biome_biomes = entry.get("biome_biomes")
                if (isinstance(biome_biomes, (tuple, list))
                        and biome_biomes
                        and all(isinstance(b, str) and b
                                for b in biome_biomes)):
                    fix = (f"Fix: this plot's biome "
                           f"({', '.join(biome_biomes)}) grows none "
                           f"of the seeds on hand — plant on a plot "
                           f"in a biome the seeds grow in, or gather "
                           f"seeds for a crop that grows in this "
                           f"plot's biome.")
                return _fail(
                    f"no crop can be planted on farm plot "
                    f"#{plot['id']} this season: {plan_why}",
                    fix)
        def _crop_plants() -> list[dict[str, Any]]:
            """Crop-species planted seed items on the plot rect
            (probe_farm_plants.lua "planted": SEEDS items
            in_building with grow_counter — the actual growing
            crop). A failed probe raises — the caller decides
            what that means (baseline tolerates it, the verify
            wait retries it, the final read reports it).
            Species-matched, so a previous crop's seeds or wild
            plants on the same tiles never count."""
            out = _run_helper(
                self.client, "probe_farm_plants.lua",
                {"x": x1, "y": y1, "z": z, "width": width,
                 "height": height})
            if not out.get("ok", False):
                raise ValueError(
                    f"farm-plants probe failed: {out.get('error')}")
            return [p for p in (out.get("planted") or [])
                    if isinstance(p, dict)
                    and p.get("species") == plant]

        # Baseline: the crop-species planted seeds already on
        # the plot before anything is set, so last season's crop
        # still in the rect can never satisfy the guard — only
        # NEW planted seeds count. Best effort: a failed baseline
        # leaves the count unknown (None) and the guard falls
        # back to requiring at least one planted seed after.
        baseline: Optional[int] = None
        try:
            baseline = len(_crop_plants())
        except Exception as exc:  # noqa: BLE001 - baseline is advisory
            self.journal.log_event(
                "farm_guard_probe_error",
                f"baseline plant probe failed on plot "
                f"#{plot['id']}: {exc}")
        result = act(self.client, "set_farm_crop",
                     building_id=plot["id"], plant=plant,
                     season=kwargs.get("season"))
        if not result.ok:
            return {**result.to_dict(), "action": "task:farm"}
        # Wait for PlantSeeds jobs to appear, then leave the list.
        # Appearance is the proof the crop is plantable here (seeds
        # reachable, a planter exists); disappearance is the proof
        # the planting was worked (or cancelled — the newest reports
        # name the cause, same check as the generic path). It is
        # NOT proof a plant grew — the guard below reads the plant
        # objects back before reporting success.
        def _seeds_jobs() -> list[dict[str, Any]]:
            cur = observe.collect(self.client, sections=("jobs",))
            # NOTE: jobs.lua puts the NAME in "type" and the numeric
            # id in "job_type" — matching "job_type" against the
            # string "PlantSeeds" never matches.
            # Scoped to THIS plot's tiles: other plots' PlantSeeds
            # jobs must neither satisfy the appear wait nor block
            # the finish wait. Verified live 2026-11-27: plot #2's
            # summer jobs kept the finish wait alive for 350+ s
            # after plot #5's own job had finished, and jobs already
            # pending on plot #2 satisfied the appear wait before
            # plot #5 had any job at all. A job with no pos cannot
            # be placed, so it counts — fail toward waiting, never
            # toward a false appear or finish.
            # Suspended jobs do not count: the game will not work
            # them (the convention actions.py uses for dig/designate
            # waits), so a job this task suspended as stuck — or one
            # a previous run left suspended — must neither satisfy
            # the appear wait nor block the finish wait.
            out = []
            for j in (cur.get("jobs") or {}).get("list") or []:
                if j.get("type") != "PlantSeeds":
                    continue
                if j.get("suspend") is True:
                    continue
                # Only a well-formed numeric 3-pos outside the rect
                # excludes a job: anything else (no pos, wrong shape,
                # non-numeric) counts, so a malformed entry can never
                # fake an appear or a finish.
                pos = j.get("pos")
                if (isinstance(pos, list) and len(pos) == 3
                        and all(isinstance(v, (int, float))
                                for v in pos)
                        and not (x1 <= pos[0] <= x1 + width - 1
                                 and y1 <= pos[1] <= y1 + height - 1
                                 and pos[2] == z)):
                    continue
                out.append(j)
            return out

        appear_wait = min(wait, 60.0)
        appeared = _wait_for_paused(
            self.client, lambda: _seeds_jobs() or None, appear_wait)
        if not appeared:
            return _fail(
                f"crop {plant} set on farm plot #{plot['id']} but no "
                f"PlantSeeds job appeared within {wait_bound_text(appear_wait)}",
                "Diagnosis: the seeds may still be locked in the "
                "wagon (deconstruct it), no dwarf may have the "
                "Farming labor, or the crop may be invalid for this "
                "plot despite the checks. Check the newest reports "
                "for a cancellation.")
        # Finish wait with stall detection (F2): the predicate
        # tracks the in-rect job set, and a set unchanged for
        # FARM_JOB_STALL_S raises _StuckFarmJobs — the remaining
        # jobs are stuck, not slow. The signal is the job-id set
        # alone: jobs.lua reports worker=None even for a CLAIMED
        # PlantSeeds job, so a worker never appears in it, and a
        # job completing (or a new one appearing) resets the
        # clock. The raise propagates through _wait_for_paused,
        # whose finally still restores the entry pause state.
        stall: dict[str, Any] = {"sig": None, "since": None}

        def _finish_predicate() -> Optional[bool]:
            jobs = _seeds_jobs()
            if not jobs:
                return True
            sig = frozenset(
                (j.get("id"),
                 tuple(j["pos"]) if isinstance(j.get("pos"), list)
                 else None)
                for j in jobs)
            now = time.monotonic()
            if sig != stall["sig"]:
                stall["sig"] = sig
                stall["since"] = now
                return None
            if now - stall["since"] >= FARM_JOB_STALL_S:
                raise _StuckFarmJobs(jobs)
            return None

        stuck: list[dict[str, Any]] = []
        try:
            finished = _wait_for_paused(
                self.client, _finish_predicate, wait)
        except _StuckFarmJobs as exc:
            stuck = exc.jobs
            finished = False
        took_ms = round((time.monotonic() - started) * 1000)
        suspended: list[int] = []
        suspend_failed: list[int] = []
        if stuck:
            # Recovery: suspend each stuck job — the established
            # way to stop a job (the dwarf abandons it, the job
            # stays listed and resumable). NEVER removeJob: it
            # does not remove an unclaimed job (VG-21, proven
            # 2026-12-12). act() never raises for a failed action, so
            # a job that finished in the gap just lands in
            # suspend_failed. The task then proceeds to the plant
            # check for whatever did grow, and fails below with
            # the stuck diagnosis even when some tiles grew — the
            # run did not complete cleanly, and the planner's
            # retry plants the remaining tiles with fresh jobs.
            for job in stuck:
                jid = job.get("id")
                if not isinstance(jid, int) or isinstance(jid, bool):
                    continue
                res = act(self.client, "suspend_job", job_id=jid)
                if res.ok:
                    suspended.append(jid)
                else:
                    suspend_failed.append(jid)
            self.journal.log_event(
                "farm_stuck_job",
                f"plot #{plot['id']} {plant}: PlantSeeds jobs "
                f"{[j.get('id') for j in stuck]} unchanged for "
                f"{FARM_JOB_STALL_S:g}s; suspended {suspended}, "
                f"failed {suspend_failed}")
        if not finished and not stuck:
            msg = (f"crop {plant} set on farm plot #{plot['id']} and "
                   f"PlantSeeds jobs started, but they did not finish "
                   f"within {wait_bound_text(wait)}")
            return {"ok": False, "action": "task:farm", "reason": msg,
                    "detail": msg,
                    "evidence": {"building_id": plot["id"],
                                 "plant": plant},
                    "took_ms": took_ms}
        # The guard: a planted seed item of the crop species on
        # a plot tile, new since the baseline — jobs finishing
        # alone is not proof. The poll gives a just-completed
        # planting a tick-boundary of slack; a final direct read
        # tells a broken probe from no planting, so the two
        # failures report differently.
        def _plants_predicate() -> Optional[list[dict[str, Any]]]:
            try:
                found = _crop_plants()
            except Exception:  # noqa: BLE001 - probe retries in-wait
                return None
            new = len(found) - (baseline or 0)
            return found if new >= 1 else None

        plants = _wait_for_paused(
            self.client, _plants_predicate, FARM_PLANT_VERIFY_S)
        if plants is None:
            try:
                plants = _crop_plants()
            except Exception as exc:  # noqa: BLE001 - reported, not raised
                msg = (f"crop {plant} set on farm plot "
                       f"#{plot['id']} and PlantSeeds jobs finished, "
                       f"but the planted-seed verification probe "
                       f"failed: "
                       f"{exc} — growth is unknown, not verified")
                return {"ok": False, "action": "task:farm",
                        "reason": msg, "detail": msg,
                        "evidence": {"building_id": plot["id"],
                                     "plant": plant,
                                     "probe_error": str(exc)},
                        "took_ms": took_ms}
        plants_found = max(0, len(plants or []) - (baseline or 0))
        # Recompute: the verify window above (up to 60 s) is part
        # of the task, so the took_ms the returns carry must cover
        # it, not just the finish wait.
        took_ms = round((time.monotonic() - started) * 1000)
        evidence: dict[str, Any] = {
            "building_id": plot["id"], "plant": plant,
            "plan_why": plan_why,
            "tiles_plantable": result.detail.get("tiles_plantable"),
            "tiles": result.detail.get("tiles"),
            "plants_found": plants_found,
            "plants_baseline": baseline,
            "stuck_job_ids": [j.get("id") for j in stuck],
            "suspended_job_ids": suspended,
            "suspend_failed_job_ids": suspend_failed}
        if stuck:
            msg = (f"crop {plant} set on farm plot #{plot['id']}; "
                   f"PlantSeeds job(s) "
                   f"{[j.get('id') for j in stuck]} stalled — no job "
                   f"finished for {FARM_JOB_STALL_S:g}s — and were "
                   f"suspended {suspended} (failed {suspend_failed}); "
                   f"{plants_found} {plant} plant(s) growing on the "
                   f"plot")
            return {"ok": False, "action": "task:farm", "reason": msg,
                    "detail": msg, "evidence": evidence,
                    "took_ms": took_ms,
                    "fix": ("Re-run task:farm to plant the "
                            "remaining tiles — a fresh job fetches a "
                            "new seed. The stuck job's seed was off "
                            "its tile (F2); suspending it unblocked "
                            "the task, it did not fix the seed.")}
        if plants_found < 1:
            baseline_s = (str(baseline) if baseline is not None
                          else "unknown")
            msg = (f"crop {plant} set on farm plot #{plot['id']} and "
                   f"PlantSeeds jobs finished, but no {plant} seed "
                   f"was planted on the plot within "
                   f"{FARM_PLANT_VERIFY_S:g}s "
                   f"({plants_found} new planted seeds; "
                   f"{baseline_s} already "
                   f"there) — nothing grew")
            self.journal.log_event(
                "farm_no_plant",
                f"plot #{plot['id']} {plant}: PlantSeeds jobs "
                f"finished, {plants_found} new planted seeds "
                f"(baseline {baseline_s}) — task failed honestly")
            return {"ok": False, "action": "task:farm", "reason": msg,
                    "detail": msg, "evidence": evidence,
                    "took_ms": took_ms,
                    "fix": ("Check the newest reports for a "
                            "PlantSeeds cancellation (seeds "
                            "unreachable, no planter labor), then "
                            "re-run task:farm — the crop is set, so "
                            "fresh jobs plant the empty tiles.")}
        msg = (f"farm plot #{plot['id']} planted with {plant} "
               f"({plants_found} of {result.detail.get('tiles')} tiles "
               f"growing)")
        if plan_why:
            msg += f" — {plan_why}"
        return {"ok": True, "action": "task:farm", "reason": msg,
                "detail": msg, "evidence": evidence,
                "took_ms": took_ms}

    def _at_depot_caravan(self) -> Optional[dict[str, Any]]:
        """The at-depot caravan from the poller's last collect
        (R2-5), or None when no caravan is at the depot (or no
        collect has run yet). Used only to name a refused trade
        screen — the screen stays refused either way.
        """
        poller = self.poller
        if poller is None:
            return None
        last = poller.last_state
        if not last:
            return None
        caravans = (last.get("caravans") or {}).get("list") or []
        for car in caravans:
            if isinstance(car, dict) and car.get("state") == "at_depot":
                return car
        return None

    def _compute_trading(self, state: dict[str, Any]
                         ) -> dict[str, Any]:
        """The trading cache (TRADING.md phases 1-3) from this
        tick's full paused collect. Pure logic over the state +
        the spatial cache + the nobles probe; a failure leaves the
        previous cache in place and is journaled, never fatal to
        the tick.

        The buy list is rebuilt every tick: stocks change within a
        season (drink/food consumed, goods produced), so a
        season-only rebuild would go stale. The function is pure
        and cheap (a scan of the stocks dict), so the per-tick
        cost is negligible.

        The sell list IS computed now (trading value-read,
        wired 2026-11-29): _derive_sell_list runs the
        per-item value probe (probe_item_values.lua) at most
        once per adaptive interval and only when a depot or an
        at-depot caravan exists (trading-probe-latency), groups
        the records
        into the goods :func:`trading.build_sell_list`
        consumes, and rebuilds the list every tick from the
        cached goods. A failed probe leaves ``sell`` None +
        a status naming the block, never a faked list.

        The depot build decision IS here now (wired 2026-11-29,
        depot track f32cb13): _derive_depot_plan runs the wagon-path
        probe against verified 5x5 rects from placement.find_sites
        and feeds the candidates to trading.plan_depot. The plan is
        cached and re-probed at most once per DEPOT_PLAN_REPROBE_S
        (the probe is the most expensive part of this method). The
        cache carries ``depot_plan`` (the plan_depot result, or
        None) + ``depot_plan_status`` (its summary, or the reason
        no plan exists) — never a faked site, and a refused plan
        names every block so the model sees why no depot is
        planned.
        """
        from . import trading
        status = state.get("status") or {}
        season = status.get("season")
        race = None
        if isinstance(season, str) and season:
            try:
                race = trading.next_caravan(season).get("race")
            except (ValueError, TypeError):
                race = None
            if race == "none":
                race = None
        cache = getattr(self.server, "spatial_cache", None) \
            if self.server is not None else None
        survey = cache.get("survey") if cache else None
        buy: Optional[dict[str, Any]] = None
        try:
            buy = self._probe_timed(
                "buy_list",
                lambda: trading.build_buy_list(
                    state, survey=survey, next_caravan_race=race))
        except (ValueError, TypeError) as exc:
            self.journal.log_event(
                "trading_error",
                f"buy list failed: {exc}; keeping the previous list")
        buildings = state.get("buildings")
        if isinstance(buildings, dict):
            buildings = buildings.get("list") or []
        depot = any(isinstance(b, dict)
                    and b.get("type") == "TradeDepot"
                    for b in (buildings or []))
        depot_plan, depot_plan_status = self._probe_timed(
            "depot_plan",
            lambda: self._derive_depot_plan(state, depot))
        caravan = self._at_depot_caravan()
        # Cheap gate before the expensive probe
        # (trading-probe-latency): the item-values walk costs
        # ~120 s on the live fort and the sell list is snapshot
        # advice only -- with no depot and no caravan at one,
        # nothing can be sold or hauled, so the probe does not
        # run at all. The depot PLAN still derives (that is how
        # the depot gets built); buy/agreement are pure and cheap.
        sell, sell_status = self._probe_timed(
            "sell_list",
            lambda: self._derive_sell_list(
                state, race,
                trade_possible=depot or caravan is not None))
        broker = self._broker_name()
        leader = self._leader_available()
        agreement = None
        presentation = None
        if buy is not None:
            try:
                agreement = self._probe_timed(
                    "agreement",
                    lambda: trading.plan_agreement(
                        buy, race=race or "dwarf"))
            except (ValueError, TypeError) as exc:
                self.journal.log_event(
                    "trading_error",
                    f"agreement plan failed: {exc}; "
                    "presenting no plan")
                agreement = None
        # The presentation is built even with no buy list: the
        # liaison meeting can still arrive, and "no plan yet, here
        # is the surface-without-plan option" is the honest
        # presentation — a missing presentation reads as "no
        # agreement exists", which is a different claim.
        try:
            presentation = trading.agreement_presentation(
                agreement, race=race or "dwarf")
        except (ValueError, TypeError) as exc:
            self.journal.log_event(
                "trading_error",
                f"agreement presentation failed: {exc}; "
                "presenting none")
        return {
            "buy": buy,
            "sell": sell,
            "sell_status": sell_status,
            "depot": depot,
            "depot_plan": depot_plan,
            "depot_plan_status": depot_plan_status,
            "caravan": caravan,
            "broker": broker,
            "leader_available": leader,
            "season": season,
            "next_caravan_race": race,
            "agreement_plan": agreement,
            "agreement_presentation": presentation,
        }

    def _derive_depot_plan(
            self, state: dict[str, Any], depot_exists: bool
            ) -> tuple[Optional[dict[str, Any]], str]:
        """The depot plan for the trading cache (TRADING.md §8).

        Runs ``depot_probe.plan_depot_from_probe`` against verified
        5x5 rects from ``placement.find_sites(kind="depot")`` and
        returns ``(plan, status)``: the ``trading.plan_depot``
        result (or None) and its summary (or the reason no plan
        exists). Fail closed at every step — a missing placement
        context, an unnamed trade stockpile, an unknown entrance,
        no verified rect, or a probe failure all return None with
        a status naming the block, never a guessed site. A cached
        plan (buildable or refused) is reused until
        DEPOT_PLAN_REPROBE_S have passed, so the probe — slice
        renders + a Lua flood-fill — does not run every tick. A
        failure here never kills the tick: it is journaled as a
        trading_error and the cache carries the status.
        """
        if depot_exists:
            return None, "depot already built"
        now = time.monotonic()
        if (self._depot_plan is not None
                and now - self._depot_plan_at < DEPOT_PLAN_REPROBE_S):
            plan = self._depot_plan
            return plan, str(plan.get("summary") or "depot plan cached")
        ctx = self._score_ctx
        if ctx is None:
            # Never refusal-cached: the context lands later in
            # this same tick (_derive_sites), so next tick must
            # re-derive, not serve a stale wait.
            return None, ("no placement context yet (depot plan waits "
                          "for _derive_sites)")
        # Refusal cache (pre-snapshot-latency): every refusal
        # below used to re-run find_sites + the wagon probe on
        # EVERY tick (only a successful plan was cached, despite
        # the docstring above). A refusal is now served until
        # DEPOT_PLAN_REFUSAL_CACHE_S or the context signature
        # (centre, surface, entrance, stockpiles) changes --
        # the same staleness a cached plan already accepts.
        # Coarse signature (trading-probe-latency): the old key
        # repr'd the exact entrance (the dig site's stairs, which
        # MOVE as digging progresses) and the full stockpile
        # list, so the refusal cache missed whenever the dig
        # site shifted -- plausibly every tick while digging.
        # A refusal only depends on whether an entrance exists
        # and where the trade stockpile is; the exact entrance
        # only shapes the wagon corridor, and a moved entrance
        # inside the TTL is the same staleness a cached plan
        # already accepts.
        try:
            from . import depot_probe as _dp
            _sp = _dp.trade_stockpile_pos(ctx.stockpiles)
            refusal_key = (tuple(ctx.centre), int(ctx.surface_z),
                           ctx.entrance is not None,
                           tuple(_sp) if _sp is not None else None)
        except Exception:  # noqa: BLE001 - malformed ctx: no cache
            refusal_key = None
        if (refusal_key is not None
                and self._depot_refusal is not None
                and self._depot_refusal_key == refusal_key
                and now - self._depot_refusal_at
                < DEPOT_PLAN_REFUSAL_CACHE_S):
            return None, self._depot_refusal

        def _refuse(status: str) -> tuple[None, str]:
            if refusal_key is not None:
                self._depot_refusal = status
                self._depot_refusal_at = now
                self._depot_refusal_key = refusal_key
            return None, status

        try:
            from . import depot_probe, placement as placement_mod
            centre = tuple(ctx.centre)
            surface_z = int(ctx.surface_z)
            cached = self._placement_cache or {}
            _from = cached.get("from")
            if (isinstance(_from, list) and len(_from) == 3
                    and all(isinstance(v, int) for v in _from)):
                from_pos = tuple(_from)
            else:
                from_pos = (centre[0], centre[1], surface_z)
            # Cheap pure checks BEFORE the expensive find_sites
            # (pre-snapshot-latency): a missing stockpile or
            # entrance used to be discovered only after slice
            # renders + probe_site calls. When several blocks
            # hold at once the status now names the cheap one
            # first; the plan outcome (None) is unchanged.
            stockpile_pos = depot_probe.trade_stockpile_pos(
                ctx.stockpiles)
            if stockpile_pos is None:
                return _refuse(
                    "no trade stockpile named (no "
                    "finished-goods stockpile and not "
                    "exactly one stockpile)")
            entrance = ctx.entrance
            if entrance is None:
                return _refuse(
                    "no planned fort entrance yet (depot "
                    "plan waits for the dig site)")
            found = placement_mod.find_sites(
                self.client, "depot", 5, 5, centre, surface_z,
                from_pos, limit=5, search_radius=DEPOT_PLAN_RADIUS,
                ctx=ctx)
            if not found.get("radius_honored", True):
                # The refusal is a PLAN (cached, served, summarised
                # like any other), built by plan_depot itself from
                # the finder's own verdict — not a side status that
                # leaves the cache claiming no plan exists, and
                # never a hardcoded radius_honored=True downstream.
                from . import trading as trading_mod
                plan = trading_mod.plan_depot(
                    state, [], radius=DEPOT_PLAN_RADIUS,
                    radius_honored=False,
                    radius_clipped=found.get("radius_clipped") or {})
                self._depot_plan = plan
                self._depot_plan_at = now
                return plan, str(plan.get("summary")
                                 or "depot radius refused")
            rects = depot_probe.rects_from_placement_sites(
                found.get("sites") or [])
            if not rects:
                return _refuse(
                    f"no verified 5x5 depot rects within "
                    f"{DEPOT_PLAN_RADIUS} tiles of the fort centre "
                    f"(searched radius {DEPOT_PLAN_RADIUS}; nothing "
                    "beyond it is searched)")
            corridor = [list(entrance),
                        [centre[0], centre[1], surface_z]]
            out = depot_probe.plan_depot_from_probe(
                self.client, state, rects,
                stockpile_pos=stockpile_pos, corridor=corridor,
                radius=DEPOT_PLAN_RADIUS,
                radius_honored=bool(found.get("radius_honored", True)),
                radius_clipped=found.get("radius_clipped") or {})
        except Exception as exc:  # noqa: BLE001 - a failed probe
            # is a status, never a dead tick
            self.journal.log_event(
                "trading_error", f"depot plan failed: {exc}")
            return _refuse(f"depot probe failed: {exc}")
        plan = out.get("plan") if isinstance(out, dict) else None
        if not isinstance(plan, dict):
            return _refuse("depot probe returned no plan")
        self._depot_plan = plan
        self._depot_plan_at = now
        self._depot_refusal = None
        self._depot_refusal_key = None
        return plan, str(plan.get("summary") or "depot plan derived")

    def _derive_sell_list(
            self, state: dict[str, Any], race: Optional[str],
            trade_possible: bool = True
            ) -> tuple[Optional[dict[str, Any]], str]:
        """The sell list for the trading cache (trading value-read).

        Runs ``observe.run_item_values_dump`` (probe_item_values.lua)
        at most once per adaptive interval (ITEM_VALUES_REPROBE_S,
        stretched by slow/failed probes -- see ITEM_VALUES_*) and
        groups the records into the goods
        :func:`trading.build_sell_list` consumes; the list itself
        is rebuilt every tick from the cached goods, so it tracks
        stocks. Fail closed at every step — a probe failure with
        no goods ever probed, an unparseable probe, or a build
        failure all return None with a status naming the block,
        never a faked list. A failure WITH goods held builds
        from the stale goods and the status names the staleness
        (a 120 s timeout must not discard a usable list). A
        failure here never kills the tick: it is journaled as a
        trading_error and the cache carries the status.

        ``trade_possible`` False (no depot, no caravan at one --
        trading-probe-latency) skips the probe entirely and
        stamps nothing, so the first tick with a depot probes
        immediately; the sell list is snapshot advice and
        nothing can be sold or hauled without a depot.

        Goods with ``can_trade`` False are filtered before
        :func:`trading.build_sell_list` — DFHack itself says the
        item cannot be traded, and ``trade_screen.sellable`` has
        no refusal slot for it yet (see docs/integrations/INTEGRATION.md §5).
        """
        from . import trading
        from .trade_screen import ELF_BANNED_TOKENS
        from .valuation import to_sell_list_goods
        if not trade_possible:
            return None, ("no trade depot or caravan yet "
                          "(sell list waits; item-values probe "
                          "skipped)")
        now = time.monotonic()
        goods = self._item_values_goods
        interval = getattr(self, "_item_values_interval",
                           ITEM_VALUES_REPROBE_S)
        if not isinstance(interval, (int, float)) \
                or isinstance(interval, bool) or interval <= 0:
            interval = ITEM_VALUES_REPROBE_S
        stale_status: Optional[str] = None
        # VG-5: due is keyed on the last ATTEMPT stamp alone.
        # _item_values_at starts -inf, so the first probe is
        # immediate.
        if now - self._item_values_at >= interval:
            if self.client is None:
                # No probe attempted: do not stamp, so the
                # probe runs as soon as a client exists.
                return None, "no DFHack client (sell list waits for DF)"
            from .observe import run_item_values_dump
            # Stamp the attempt BEFORE probing: success or
            # failure, the next attempt is one interval out, and
            # exactly one trading_error is journaled per interval
            # under a persistent failure.
            self._item_values_at = now
            started = time.monotonic()
            try:
                dump = run_item_values_dump(self.client)
                if not isinstance(dump, dict) or not dump.get("ok"):
                    error = (dump.get("error", "unknown error")
                             if isinstance(dump, dict)
                             else f"malformed probe reply {dump!r}")
                    raise ValueError(
                        f"item-values probe failed: {error}")
                goods = to_sell_list_goods(
                    dump["records"],
                    banned_tokens=ELF_BANNED_TOKENS)
            except Exception as exc:  # noqa: BLE001 - a failed
                # probe is a status, never a dead tick
                duration = time.monotonic() - started
                failures = getattr(self, "_item_values_failures", 0)
                failures = failures + 1 \
                    if isinstance(failures, int) else 1
                self._item_values_failures = failures
                self._item_values_interval = min(
                    ITEM_VALUES_MAX_INTERVAL_S,
                    max(ITEM_VALUES_FAILURE_BACKOFF_S
                        * (2 ** min(failures - 1, 3)),
                        ITEM_VALUES_SLOW_FACTOR * duration))
                self._item_values_error = str(exc)
                self.journal.log_event(
                    "trading_error", f"sell list probe failed: {exc}")
                if goods is None:
                    return None, f"sell list probe failed: {exc}"
                stale_status = (
                    f"sell list from stale item-values goods "
                    f"(probe failed: {exc}; retry in "
                    f"{self._item_values_interval:.0f}s)")
            else:
                duration = time.monotonic() - started
                self._item_values_failures = 0
                self._item_values_interval = min(
                    ITEM_VALUES_MAX_INTERVAL_S,
                    max(ITEM_VALUES_REPROBE_S,
                        ITEM_VALUES_SLOW_FACTOR * duration))
                self._item_values_goods = goods
                self._item_values_error = None
            finally:
                self._record_probe_ms("item_values", started)
        elif self._item_values_error is not None:
            # Backing off after a failed attempt: journal
            # nothing; build from stale goods when held (status
            # names the staleness), else report the failure.
            retry_s = max(0.0, interval
                          - (now - self._item_values_at))
            if goods is None:
                return None, (
                    f"sell list probe failed: "
                    f"{self._item_values_error} "
                    f"(retry in {retry_s:.0f}s)")
            stale_status = (
                f"sell list from stale item-values goods "
                f"(probe failed: {self._item_values_error}; "
                f"retry in {retry_s:.0f}s)")
        sellable_goods = [g for g in (goods or [])
                          if g.get("can_trade") is not False]
        try:
            sell = trading.build_sell_list(state, sellable_goods,
                                           race=race)
        except Exception as exc:  # noqa: BLE001 - a failed build
            # is a status, never a dead tick
            self.journal.log_event(
                "trading_error", f"sell list build failed: {exc}")
            return None, f"sell list build failed: {exc}"
        return sell, (stale_status or
                      "sell list derived from the item-values probe")

    def _watcher_needs_reinstall(self) -> bool:
        """True when the game says the watcher is gone — or when
        the probe fails (fail safe to a reinstall, the old
        behaviour). False only when the game positively reports
        the watcher still installed (VG-48: a quiet fort is not a
        dead watcher). Runs on the poller thread under the RPC
        lock, like ``install_watcher``."""
        try:
            status = watcher_status(self.client)
        except Exception as exc:  # noqa: BLE001 - a failed probe
            # must not block the reinstall it was checking.
            self.journal.log_event(
                "watcher_verify_failed", str(exc))
            return True
        if not isinstance(status, dict):
            return True
        installed = status.get("installed")
        if not isinstance(installed, bool):
            return True
        return not installed

    def _on_continuity_report(self, report: dict[str, Any]) -> None:
        """Act on a watcher-continuity report (R2-4).

        Called by the poller (on its thread, under the RPC lock)
        after every drain. A report that needs a reinstall
        re-installs the watcher and journals it; a truncated log
        or dropped duplicates are journaled as a gap so the
        operator knows the replay was caught. An ok report does
        nothing. A failed reinstall is journaled, not raised —
        the poll-diff detector keeps running as the fallback.
        """
        if report.get("needs_reinstall"):
            # VG-48: verify against the game before reinstalling.
            # A stall verdict can mean a quiet fort, not a dead
            # watcher (one melancholy dwarf emits almost no
            # records), and a tick_regression can already have
            # been handled by the in-game reload hook — blindly
            # reinstalling on every verdict churns the journal and
            # re-baselines the Lua replay suppression each time.
            # A failed probe fails safe to a reinstall (the old
            # behaviour): reinstalling is idempotent.
            if not self._watcher_needs_reinstall():
                if report.get("kind") == "tick_regression":
                    note = ("watcher already reinstalled by the "
                            "in-game reload hook — no daemon "
                            "reinstall needed")
                else:
                    note = ("watcher still installed — quiet fort, "
                            "no reinstall")
                self.journal.log_event(
                    "watcher_gap",
                    f"{report.get('kind')}: {note}: "
                    f"{report.get('detail')}")
            else:
                try:
                    install_watcher(self.client, self.watch_log)
                except Exception as exc:  # noqa: BLE001 - reinstall
                    # is best-effort; the diff detector is the
                    # fallback.
                    self.journal.log_event(
                        "watcher_reinstall_failed", str(exc))
                    return
                self.journal.log_event(
                    "watcher_reinstalled",
                    f"{report.get('kind')}: {report.get('detail')}")
        if report.get("kind") == "log_truncated" or \
                report.get("duplicates_dropped", 0) > 0:
            self.journal.log_event(
                "watcher_gap", report.get("detail", ""))

    def _find_hospital_zone_site(
            self) -> Optional[tuple[int, int, int, int, int]]:
        """One hospital-zone search (R2-11).

        The placement cache's zone sites are surface 5x5s; a
        built-up fort has none, so the hospital step would hold
        forever. A hospital belongs indoors: search one level
        below the surface first, in the dug room (the same
        level the underground farm search uses), tight radius,
        5x5 then 3x3 — the dug rooms are narrow (verified live
        on Udibendok/region5: the z=49 rooms are 3-wide floor
        strips, so no 5x5 fits but two 3x3 sites verify). Then
        the surface itself at 3x3: a surface fort with no dug
        room (r2212-zok, live 2026-12-14: no free 3x3 at z=54
        near the wagon, verified 3x3s at z=55) otherwise holds
        the zone step forever. Returns (x, y, z, width,
        height). Runs only while a wounded dwarf needs a
        hospital and no cached site exists; the caller caches
        the hit. Best-effort: any failure reads as no site,
        never a dead tick.
        """
        cache = self._placement_cache
        if not cache or self.client is None:
            return None
        centre = cache.get("centre")
        from_pos = cache.get("from")
        if (not isinstance(centre, (list, tuple))
                or len(centre) < 3
                or not all(isinstance(v, int)
                           and not isinstance(v, bool)
                           for v in centre[:3])
                or not isinstance(from_pos, (list, tuple))
                or len(from_pos) < 3
                or not all(isinstance(v, int)
                           and not isinstance(v, bool)
                           for v in from_pos[:3])):
            return None
        for z_level, sizes in (
                (centre[2] - 1, ((5, 5), (3, 3))),
                (centre[2], ((3, 3),))):
            for width, height in sizes:
                try:
                    from . import placement as placement_mod
                    found = placement_mod.find_sites(
                        self.client, "zone", width, height,
                        (centre[0], centre[1]), centre[2],
                        (from_pos[0], from_pos[1], from_pos[2]),
                        limit=3, search_radius=10,
                        z_levels=(z_level,),
                        ctx=getattr(self, "_score_ctx", None),
                        subtype="hospital")
                except Exception:  # noqa: BLE001 - try the next size
                    continue
                if not isinstance(found, dict):
                    continue
                sites = found.get("sites") or []
                if not sites or not isinstance(sites[0], dict):
                    continue
                pos = sites[0].get("pos")
                if (isinstance(pos, (list, tuple)) and len(pos) == 3
                        and all(isinstance(v, int)
                                and not isinstance(v, bool)
                                for v in pos)):
                    return (pos[0], pos[1], pos[2], width, height)
        return None

    def _diagnose_suspended_jobs(self, state: dict[str, Any],
                                 recent_events: Optional[
                                     list[dict[str, Any]]] = None
                                 ) -> None:
        """Diagnose suspended/stuck jobs from a full state (R2-3).

        observe() returns only new or changed diagnoses, so a stuck
        job is journaled once per cause, not every tick. The daemon
        does NOT act on the diagnosis (no auto-resume, no
        auto-cancel): it names the cause and the fix, and the model
        decides. A diagnosis failure must not skip the tick — log
        it and let the planner decide from the state as collected.

        VG-35b: a suspended ConstructBuilding job is journaled
        under its own kind, ``construction_suspended`` (job id,
        building id, position, cause in the detail — not only as
        a one-off ``job_stuck`` diagnosis), and its ending is
        journaled too: ``construction_suspended_cleared`` when
        the flag clears or the job completes, and
        ``construction_suspended_aborted`` when the job is
        cancelled. The abort signal is the bus ``job_cancelled``
        text naming the Construct Building job (audit §4.2: the
        game-side cancel reads "Logem cancels Construct
        Building"); without a cancel text, a vanished job with
        the building still standing reads as completed (the
        ``_wait_construction`` convention: job gone + building
        remains = done), and a vanished job with no building at
        its position reads as cancelled/deconstructed.
        ``recent_events`` is the daemon's bus-event window (the
        last 200, as passed to planner.tick) — the cancel
        announcement and the job's disappearance may land on
        different ticks, so the window, not one tick, is the
        signal source.

        Part (b) v1 auto-suppress (design §6): after the
        diagnosis, the registry is pruned against this tick's
        jobs list and the oldest eligible stuck jobs are
        suspended (see :meth:`_auto_suppress_stuck_jobs`). The
        diagnoser is handed the suppressed id set so
        ``stuck_now()`` excludes them, and a suppressed job's
        diagnosis is never journaled as ``job_stuck`` again —
        one job, one line, never two. If the diagnoser is
        unavailable (the observe raises), suppression is skipped
        for the tick — never act on a diagnosis that was not
        produced.

        Stuck-brew-jobs (2026-12-06): before observe, the
        reachability probe runs (see
        :meth:`_stuck_job_reachability`) and its sets reach
        observe as ``reachable`` / ``probed`` — a ``not_taken``
        verdict now needs a probe behind it. A ``queue_wait``
        diagnosis journals under its own kind,
        ``job_queue_wait``, never as ``job_stuck``.
        """
        diagnosed = True
        try:
            reachable, probed = self._stuck_job_reachability(state)
            for diagnosis in self._suspended_jobs.observe(
                    state, reachable=reachable, probed=probed,
                    suppressed=set(self._suppressed_jobs)):
                if diagnosis.get("job_id") in self._suppressed_jobs:
                    # A suppressed job's cause changed: it is not
                    # stuck any more, it is suppressed — the
                    # registry (and the snapshot's Suppressed
                    # line) owns it, so it journals nothing here.
                    continue
                if (diagnosis.get("job_type") == "ConstructBuilding"
                        and diagnosis.get("cause") == "suspended"):
                    self.journal.log_event(
                        "construction_suspended",
                        diagnosis["detail"],
                        tick=state["status"]["year_tick"])
                elif diagnosis.get("cause") == "queue_wait":
                    # A queue wait is not stuck: it journals under
                    # its own kind, never as job_stuck.
                    self.journal.log_event(
                        "job_queue_wait", diagnosis["detail"],
                        tick=state["status"]["year_tick"])
                else:
                    self.journal.log_event(
                        "job_stuck", diagnosis["detail"],
                        tick=state["status"]["year_tick"])
            for clearance in self._suspended_jobs \
                    .suspended_construction_clearances():
                self._journal_construction_clearance(
                    state, clearance, recent_events)
        except Exception as exc:  # noqa: BLE001 - diagnosis is
            # advisory; a bad state must not end the tick.
            print(f"dfh planner: suspended-job diagnosis failed: "
                  f"{exc}", flush=True)
            diagnosed = False
        if not diagnosed:
            # No diagnosis was produced this tick: never act on
            # one that was not produced (design §6.3.5).
            return
        try:
            self._prune_suppressed_jobs(state)
        except Exception as exc:  # noqa: BLE001 - pruning is
            # advisory; a bad state must not end the tick.
            print(f"dfh planner: suppressed-job prune failed: "
                  f"{exc}", flush=True)
        try:
            self._janitor_ancient_suspended(state)
        except Exception as exc:  # noqa: BLE001 - janitor
            # is advisory; a bad state must not end the tick.
            print(f"dfh planner: ancient-suspended janitor "
                  f"failed: {exc}", flush=True)
        try:
            self._auto_suppress_stuck_jobs(state)
        except Exception as exc:  # noqa: BLE001 - suppression
            # is advisory; a bad state must not end the tick.
            print(f"dfh planner: auto-suppress failed: {exc}",
                  flush=True)

    def _janitor_ancient_suspended(self, state: dict[str, Any]
                                   ) -> None:
        """Resume-or-cancel ancient orphan suspended jobs
        (suspended-job-churn, 2026-12-13).

        Live shape: GatherPlants #625/#847/#872 eat-suspended,
        eat-resumed, never re-taken, auto-suppressed; the
        per-run suppression registry died with each daemon
        restart and the jobs re-presented as plain suspended,
        so the model burned decisions 880/885/886/888/890
        clearing flags on 214k-276k-tick-old jobs, deferred by
        the non-survival budget cap. Flag-clearing is janitorial,
        not a decision: an orphan suspended job older than
        ANCIENT_SUSPENDED_AFTER_TICKS (Store first-seen age) is
        handled here, paused, before the planner decides —
        resumed when a viable holder and a not-known-dead
        target exist, cancelled by clearing its designation
        when stale (no holder, dead/gone target, workshop
        gone), quarantined into the suppression registry when
        stale with no safe cancel route (never removeJob,
        VG-21). Planner-owned suspensions (eat/drink/
        construction maps, VG-35), ConstructBuilding (rule
        1e3), already-quarantined jobs, and dwarf-side-blocked
        jobs (VG-49) are never touched; with no planner to
        prove ownership the janitor fails closed. At most
        MAX_ANCIENT_PER_TICK per tick, oldest first; every
        action journals ``job_ancient_resumed`` /
        ``job_ancient_cancelled`` / ``job_ancient_quarantined``
        / ``job_ancient_failed``. Never raises."""
        from .clock import absolute_tick_from_status
        from .suspended_job import (
            ancient_suspended_verdict, select_ancient_suspended)
        status = state.get("status") or {}
        if not isinstance(status, dict) \
                or status.get("paused") is not True:
            return
        if self.client is None or self.planner is None:
            return
        tick = status.get("year_tick")
        if not isinstance(tick, int) or isinstance(tick, bool):
            return
        abs_tick = absolute_tick_from_status(status)
        if abs_tick is None:
            return
        jobs = state.get("jobs") or {}
        job_list = jobs.get("list") if isinstance(jobs, dict) \
            else None
        if not isinstance(job_list, list):
            return
        try:
            ages = self.store.job_ages(
                abs_tick,
                [j.get("id") for j in job_list
                 if isinstance(j, dict)])
            owned = self.planner.suspended_owned_job_ids()
        except Exception:  # noqa: BLE001 - no ages/ownership,
            return  # no janitor: never guess either.
        candidates = select_ancient_suspended(
            state, ages, owned_ids=owned,
            suppressed_ids=set(self._suppressed_jobs))
        live = {j["id"]: j for j in job_list
                if isinstance(j, dict)
                and isinstance(j.get("id"), int)
                and not isinstance(j.get("id"), bool)}
        for cand in candidates:
            job_id = cand["job_id"]
            job = live.get(job_id)
            if job is None:
                continue
            # Target probe for plant designation jobs: a dead
            # or gone shrub/tree makes the job stale even with
            # idle holders (resuming it can never be worked).
            if cand["verdict"] == "resume" and cand["pos"] \
                    and cand["job_type"] in ("GatherPlants",
                                             "FellTree"):
                viable = self._plant_target_viable(cand)
                if viable is False:
                    recheck = ancient_suspended_verdict(
                        job, state, cand["age_ticks"],
                        owned_ids=owned,
                        suppressed_ids=set(self._suppressed_jobs),
                        target_viable=False)
                    if recheck is not None:
                        cand = recheck
            label = cand["job_type"] + (
                f" / {cand['reaction']}" if cand["reaction"]
                else "")
            head = (f"Ancient suspended job {job_id} ({label}) "
                    f"age {cand['age_ticks']} ticks at "
                    f"{cand['pos']}: {cand['reason']}")
            if cand["verdict"] == "resume":
                result = act(self.client, "resume_job",
                             job_id=job_id, state=state)
                if result.ok:
                    self.journal.log_event(
                        "job_ancient_resumed",
                        f"{head} — harness resumed it "
                        f"deterministically; the game "
                        f"re-dispatches it, no model decision "
                        f"spent.", tick=tick)
                else:
                    self.journal.log_event(
                        "job_ancient_failed",
                        f"{head} — resume failed "
                        f"({result.error_kind}): {result.reason}",
                        tick=tick)
                    break
                continue
            if cand["verdict"] == "cancel":
                result = self._cancel_designation_job(cand, state)
                if result is not None and result.ok:
                    remaining = (result.detail or {}).get(
                        "remaining_jobs") or []
                    if remaining:
                        # Designation cleared but the game
                        # keeps the job listed (FellTree/Dig
                        # shape): quarantine-adopt it so the
                        # snapshot hides the inert remainder
                        # until the game clears it.
                        self._adopt_suppressed(cand, job, state,
                                               tick)
                    self.journal.log_event(
                        "job_ancient_cancelled",
                        f"{head} — harness cancelled it by "
                        f"clearing its designation "
                        f"({result.reason}); no model decision "
                        f"spent.", tick=tick)
                    continue
                # Cancel route failed (e.g. the plant is gone,
                # so unmark has nothing to clear): fall through
                # to quarantine — inert and hidden beats
                # re-presenting it to the model every restart.
                reason = result.reason if result is not None \
                    else "no cancel route"
                head = f"{head}; cancel failed: {reason}"
            self._adopt_suppressed(cand, job, state, tick)
            self.journal.log_event(
                "job_ancient_quarantined",
                f"{head} — no safe cancel route (removeJob "
                f"does not remove an unclaimed job, VG-21), so "
                f"the harness quarantined it in the suppression "
                f"registry with its suspend flag left set; it "
                f"will not be re-presented as stuck.",
                tick=tick)

    def _adopt_suppressed(self, cand: dict[str, Any],
                          job: dict[str, Any],
                          state: dict[str, Any], tick: int) -> None:
        """Adopt a job into the suppression registry (the
        janitor's quarantine): same record shape auto-suppress
        writes, cause ``ancient_suspended``."""
        from .suspended_job import suppression_site
        site = suppression_site(job, state)
        self._suppressed_jobs[cand["job_id"]] = {
            "job_id": cand["job_id"],
            "job_type": cand["job_type"],
            "reaction": cand["reaction"],
            "cause": "ancient_suspended",
            "workshop": site["workshop"],
            "building_id": site["building_id"],
            "first_suppressed_tick": tick,
            "pending_ticks_at_suppression": cand["age_ticks"],
        }

    def _plant_target_viable(self, cand: dict[str, Any]
                             ) -> Optional[bool]:
        """True when a live plant stands at the job's tile,
        False when none does or all are dead, None when the
        probe could not read (unknown never cancels)."""
        from .actions import _run_helper
        x, y, z = cand["pos"]
        kind = "shrub" if cand["job_type"] == "GatherPlants" \
            else "tree"
        try:
            out = _run_helper(
                self.client, "probe_plants.lua",
                {"x0": x, "y0": y, "z0": z, "x1": x, "y1": y,
                 "z1": z, "kind": kind, "mark": True},
                timeout=30.0)
        except Exception:  # noqa: BLE001 - unknown target
            return None
        if not isinstance(out, dict) or not out.get("ok"):
            return None
        plants = [p for p in out.get("plants") or []
                  if isinstance(p, dict)]
        if not plants:
            return False
        return any(p.get("dead") is not True for p in plants)

    def _cancel_designation_job(self, cand: dict[str, Any],
                                state: dict[str, Any]) -> Any:
        """Clear a stale designation job's designation at its
        tile via the harness action for its family, or None
        when the type has no such route. Plant unmarks wait
        only briefly for the game's job cleanup; a remainder
        is reported in detail and quarantine-adopted by the
        caller."""
        x, y, z = cand["pos"]
        box = (x, y, z, x, y, z)
        if cand["job_type"] == "GatherPlants":
            return act(self.client, "designate_gather", box=box,
                       mark=False, job_timeout=5.0, state=state)
        if cand["job_type"] == "FellTree":
            return act(self.client, "designate_chop", box=box,
                       mark=False, job_timeout=5.0, state=state)
        return act(self.client, "designate_dig", box=box,
                   mode="clear", state=state)

    def suppressed_jobs_snapshot(self) -> list[dict[str, Any]]:
        """The suppression registry as snapshot rows (part (b)
        v1, design §6.4): one dict per suppressed job — job id,
        type, reaction, cause, workshop, building id, first
        tick suppressed, pending ticks at suppression. Copies:
        the assembler must never mutate the registry. A
        malformed registry row (a bug, or a hand-built daemon)
        degrades to its job id; the assembler degrades further,
        never raises."""
        rows: list[dict[str, Any]] = []
        for job_id, record in self._suppressed_jobs.items():
            row = dict(record) if isinstance(record, dict) else {}
            row.setdefault("job_id", job_id)
            rows.append(row)
        return rows

    def _prune_suppressed_jobs(self, state: dict[str, Any]) -> None:
        """Drop suppression records the game has ended (part (b)
        v1, design §6.5): a suppressed job that leaves the jobs
        list journals ``job_suppressed_cleared`` with outcome
        ``gone``; one whose suspend flag reads clear while still
        listed journals it with outcome ``resumed`` (the model
        resumed it via ``resume_job``). A clearance the journal
        cannot write is a lost row, not a dead tick."""
        from .suspended_job import prune_suppressed
        jobs = state.get("jobs") or {}
        job_list = jobs.get("list") if isinstance(jobs, dict) else None
        kept, clearances = prune_suppressed(self._suppressed_jobs,
                                            job_list)
        self._suppressed_jobs = kept
        tick = (state.get("status") or {}).get("year_tick")
        tick = tick if isinstance(tick, int) \
            and not isinstance(tick, bool) else None
        for clearance in clearances:
            job_id = clearance.get("job_id")
            job_type = clearance.get("job_type")
            job_type = job_type if isinstance(job_type, str) \
                and job_type else "?"
            reaction = clearance.get("reaction")
            label = job_type
            if isinstance(reaction, str) and reaction:
                label += f" / {reaction}"
            cause = clearance.get("cause")
            cause_txt = f" (cause {cause})" \
                if isinstance(cause, str) and cause else ""
            site = self._suppressed_site_text(clearance)
            outcome = clearance.get("outcome")
            if outcome == "resumed":
                detail = (f"Suppressed job {job_id} ({label}) at "
                          f"{site}{cause_txt}: suspension cleared "
                          f"at tick {tick} — the flag reads clear, "
                          "so the model resumed it (resume_job); "
                          "suppression record dropped.")
            else:
                detail = (f"Suppressed job {job_id} ({label}) at "
                          f"{site}{cause_txt}: job left the jobs "
                          f"list at tick {tick} — the game cleared "
                          "it; suppression record dropped.")
            try:
                self.journal.log_event("job_suppressed_cleared",
                                       detail, tick=tick)
            except Exception as exc:  # noqa: BLE001 - a lost
                # row is not a dead tick.
                print(f"dfh planner: suppressed clearance journal "
                      f"failed: {exc}", flush=True)

    @staticmethod
    def _suppressed_site_text(record: dict[str, Any]) -> str:
        """The site text for a suppression record: "Still #5"
        when the workshop and building id are both known, the
        workshop alone, or "unknown site". Never raises."""
        workshop = record.get("workshop")
        workshop = workshop if isinstance(workshop, str) \
            and workshop else None
        building_id = record.get("building_id")
        building_id = building_id if isinstance(building_id, int) \
            and not isinstance(building_id, bool) else None
        if workshop is not None and building_id is not None:
            return f"{workshop} #{building_id}"
        if workshop is not None:
            return workshop
        return "unknown site"

    def _auto_suppress_stuck_jobs(self, state: dict[str, Any]
                                  ) -> None:
        """Suspend the oldest eligible stuck jobs (part (b) v1,
        design §6).

        Eligibility: cause ``not_taken`` or ``unknown``,
        pending at least ``AUTO_SUPPRESS_AFTER_TICKS`` (4800),
        never a ``ConstructBuilding``, never a job with a worker
        — see :func:`suspended_job.select_suppressions`. At most
        3 per tick, oldest first.

        Interlocks (design §6.3): the game must read paused in
        this tick's state (the tick runs paused for the
        decision; never write the flag while the game runs
        unpaused); each candidate is re-verified from this
        tick's state immediately before writing (the job still
        listed, still unworked, still the same eligible cause —
        the game is paused, so the collect is fresh); each
        suppression is its own :func:`actions.suspend_job` call
        via :func:`actions.act`, which re-verifies from fresh
        reads (VG-26) and verifies the flag on re-read. A
        precondition failure (the job vanished) is a clean skip;
        any other failure journals ``job_suppress_failed`` and
        stops this tick's suppressions. Every suppression
        journals ``job_suppressed`` (job id, type, reaction,
        cause, pending ticks, workshop/building, tick) and is
        recorded in ``_suppressed_jobs``. No suppression while
        the client is missing. Never raises.
        """
        from .suspended_job import (
            SUPPRESSIBLE_CAUSES, diagnose_job, select_suppressions,
            suppression_site)
        status = state.get("status") or {}
        if not isinstance(status, dict):
            return
        # Interlock 3 — paused only.
        if status.get("paused") is not True:
            return
        if self.client is None:
            return
        tick = status.get("year_tick")
        if not isinstance(tick, int) or isinstance(tick, bool):
            return
        candidates = select_suppressions(
            self._suspended_jobs.stuck_now())
        if not candidates:
            return
        jobs = state.get("jobs") or {}
        job_list = jobs.get("list") if isinstance(jobs, dict) \
            else []
        live = {}
        if isinstance(job_list, list):
            for job in job_list:
                if not isinstance(job, dict):
                    continue
                job_id = job.get("id")
                if isinstance(job_id, int) \
                        and not isinstance(job_id, bool) \
                        and job_id not in live:
                    live[job_id] = job
        for diagnosis in candidates:
            job_id = diagnosis["job_id"]
            job = live.get(job_id)
            if job is None:
                # Vanished between diagnose and suppress (the
                # re-mark churn: re-designating spawns fresh ids
                # and the game cancels the old ones) — a clean
                # skip, never a write.
                continue
            if job.get("suspend") is True \
                    or job.get("suspended") is True:
                # Already suspended — the model or the game got
                # there first. Record nothing; the diagnoser
                # will report it as suspended next tick.
                continue
            # Interlock 1 — re-verify from this tick's state
            # immediately before writing: still unworked, still
            # the same eligible cause. A recheck that raises
            # (a malformed job record) is a clean skip, never a
            # write and never a dead tick.
            try:
                recheck = diagnose_job(
                    job, state, diagnosis["pending_ticks"])
            except Exception:  # noqa: BLE001 - a bad record
                continue
            if recheck is None \
                    or recheck.get("cause") not in SUPPRESSIBLE_CAUSES:
                continue
            # The journal rows below must never raise on a
            # malformed reaction (a suppression with no journal
            # row is a bug, design §6.3.4): degrade to no
            # reaction suffix.
            _reaction = diagnosis.get("reaction")
            reaction_txt = f" / {_reaction}" \
                if isinstance(_reaction, str) and _reaction else ""
            result = act(self.client, "suspend_job", job_id=job_id,
                         state=state)
            if not result.ok:
                if result.error_kind == "precondition":
                    # VG-26 stale race: the job finished or was
                    # cancelled between the decision and the
                    # action — flag NOT written, clean skip.
                    continue
                # A failed postcondition (or an unknown
                # outcome): journal it and stop this tick's
                # suppressions — never write blind past a
                # failure.
                self.journal.log_event(
                    "job_suppress_failed",
                    f"Suppression of job {job_id} "
                    f"({diagnosis['job_type']}{reaction_txt}) "
                    f"failed ({result.error_kind}): "
                    f"{result.reason} — stopping this tick's "
                    f"suppressions; the flag was not verified "
                    f"set.", tick=tick)
                break
            site = suppression_site(job, state)
            self._suppressed_jobs[job_id] = {
                "job_id": job_id,
                "job_type": diagnosis["job_type"],
                "reaction": diagnosis.get("reaction"),
                "cause": diagnosis["cause"],
                "workshop": site["workshop"],
                "building_id": site["building_id"],
                "first_suppressed_tick": tick,
                "pending_ticks_at_suppression":
                    diagnosis["pending_ticks"],
            }
            self.journal.log_event(
                "job_suppressed",
                f"Job {job_id} ({diagnosis['job_type']}"
                f"{reaction_txt}) "
                f"suppressed after "
                f"{diagnosis['pending_ticks']} ticks (cause "
                f"{diagnosis['cause']}) at "
                f"{self._suppressed_site_text(self._suppressed_jobs[job_id])} "
                f"— the harness suspended it; the game remains "
                f"the only thing that ever frees the job.",
                tick=tick)

    def _journal_construction_clearance(
            self, state: dict[str, Any], clearance: dict[str, Any],
            recent_events: Optional[list[dict[str, Any]]] = None
            ) -> None:
        """Journal one suspended-construction clearance (VG-35b).

        ``clearance`` is a SuspendedJobDiagnoser record
        (``suspended_construction_clearances``): job id, building
        id, pos, first tick seen suspended, outcome ``resumed``
        (flag cleared, job still listed) or ``gone`` (job left
        the list). A ``gone`` clearance is disambiguated here:
        a bus ``job_cancelled`` naming the Construct Building
        job is an abort (the #5953 shape — the dwarf cancelled
        it, so the workshop needs a NEW construction job); a
        building still standing at the job's position with no
        cancel text is a completion; no building at the position
        is a cancel/deconstruct. Never raises: a clearance the
        journal cannot write is a lost row, not a dead tick.
        """
        try:
            job_id = clearance.get("job_id")
            building_id = clearance.get("building_id")
            pos = clearance.get("pos")
            first_tick = clearance.get("first_tick")
            tick = clearance.get("tick")
            outcome = clearance.get("outcome")
            building_txt = (f"workshop building {building_id}"
                            if isinstance(building_id, int)
                            and not isinstance(building_id, bool)
                            else "workshop building unknown")
            if outcome == "resumed":
                worker_id = clearance.get("worker_id")
                worker_txt = (f"worker unit {worker_id} on it"
                              if isinstance(worker_id, int)
                              and not isinstance(worker_id, bool)
                              else "no worker on it yet")
                self.journal.log_event(
                    "construction_suspended_cleared",
                    f"Construction job {job_id} at {pos} "
                    f"({building_txt}): suspension cleared at tick "
                    f"{tick} (first seen suspended tick "
                    f"{first_tick}) — the flag is clear, "
                    f"{worker_txt}; the construction can be worked "
                    f"again.", tick=tick)
                return
            # Outcome "gone": the job left the jobs list.
            cancel_text = self._construction_cancel_text(
                recent_events)
            if cancel_text is not None:
                self.journal.log_event(
                    "construction_suspended_aborted",
                    f"Construction job {job_id} at {pos} "
                    f"({building_txt}): job gone — cancelled: "
                    f"{cancel_text!r} (first seen suspended tick "
                    f"{first_tick}). The workshop needs a NEW "
                    f"construction job; nothing in the loop "
                    f"re-queues it.", tick=tick)
                return
            if self._workshop_at_pos(state, pos) is not None:
                self.journal.log_event(
                    "construction_suspended_cleared",
                    f"Construction job {job_id} at {pos} "
                    f"({building_txt}): job gone, building stands "
                    f"— completed (no cancel announcement seen; "
                    f"treated as completed per _wait_construction: "
                    f"job gone + building remains = done). First "
                    f"seen suspended tick {first_tick}.", tick=tick)
                return
            self.journal.log_event(
                "construction_suspended_aborted",
                f"Construction job {job_id} at {pos} "
                f"({building_txt}): job gone and no building "
                f"stands at its position — cancelled or "
                f"deconstructed (no cancel announcement seen). "
                f"First seen suspended tick {first_tick}.",
                tick=tick)
        except Exception as exc:  # noqa: BLE001 - a clearance
            # the journal cannot write is a lost row, not a dead
            # tick.
            print(f"dfh planner: construction clearance journal "
                  f"failed: {exc}", flush=True)

    @staticmethod
    def _construction_cancel_text(
            recent_events: Optional[list[dict[str, Any]]]
            ) -> Optional[str]:
        """The most recent bus job_cancelled text naming a
        Construct Building job, or None.

        The game-side cancel reads "Logem cancels Construct
        Building" (audit §4.2, events.jsonl seq 13326) — the
        text names the job type, so "construct building" (not
        bare "cancels") is the match: a "cancels Construct
        Slab" must not abort a workshop's clearance. The bus
        event's text lives in ``data.text`` (make_event)."""
        if not isinstance(recent_events, list):
            return None
        for event in reversed(recent_events):
            if not isinstance(event, dict):
                continue
            if event.get("type") != "job_cancelled":
                continue
            data = event.get("data")
            text = data.get("text") \
                if isinstance(data, dict) else None
            if isinstance(text, str) \
                    and "construct building" in text.lower():
                return text
        return None

    @staticmethod
    def _workshop_at_pos(state: dict[str, Any],
                         pos: Any) -> Optional[dict[str, Any]]:
        """The Workshop building whose center is pos, or None.

        The same center match survival.pending_workshop_
        constructions uses (delegated to survival's one
        implementation, not re-implemented here): a building
        standing at the job's position means the job's
        disappearance was a completion, not a cancellation."""
        buildings = state.get("buildings") or {}
        records = buildings.get("list") \
            if isinstance(buildings, dict) else None
        if not isinstance(records, list):
            return None
        # Deferred import (the survival module is imported
        # lazily elsewhere in this file for the same reason):
        # the center match lives in exactly one place.
        from .survival import _workshop_at_center
        return _workshop_at_center(records, pos)

    def _stuck_job_reachability(
            self, state: dict[str, Any]
            ) -> tuple[set[int], set[int]]:
        """(reachable, probed) job ids for the stuck-job probe
        (stuck-brew-jobs, 2026-12-06).

        For each probe candidate this tick's diagnoser reports
        (``SuspendedJobDiagnoser.probe_candidates``: past the age
        gate, unassigned, attributable labor, at least one idle
        sane holder), run probe_site once per idle sane holder, from the
        holder's pos to the job's workshop footprint (the
        building rect when it resolves, else 1x1 at the job pos),
        stopping at the first success. ``reachable`` is the job
        ids with a path from at least one idle sane holder;
        ``probed`` is the job ids probed from EVERY idle sane holder
        with no path found — the only jobs that may receive the
        diagnoser's ``not_taken`` verdict. A probe failure (or a
        holder with no path AND a failed probe for another
        holder) degrades to "not probed": the job is in neither
        set, so the diagnoser reads ``unknown`` — never a false
        no-path, never a dead tick. No candidates, no client, or
        a malformed state reads as (set(), set()): the common
        case costs zero RPC. Never raises.
        """
        try:
            candidates = self._suspended_jobs.probe_candidates(state)
            if not candidates or self.client is None:
                return set(), set()
            from .actions import _run_helper
            reachable: set[int] = set()
            probed: set[int] = set()
            for cand in candidates:
                try:
                    job_id = cand.get("job_id")
                    footprint = cand.get("footprint")
                    holders = cand.get("holders")
                    if not isinstance(job_id, int) \
                            or isinstance(job_id, bool):
                        continue
                    if not isinstance(footprint, dict):
                        continue
                    if not isinstance(holders, list) or not holders:
                        continue
                    x = footprint.get("x")
                    y = footprint.get("y")
                    z = footprint.get("z")
                    width = footprint.get("width")
                    height = footprint.get("height")
                    if not all(isinstance(v, int)
                               and not isinstance(v, bool)
                               for v in (x, y, z, width, height)):
                        continue
                    if width < 1 or height < 1:
                        continue
                    all_probed = True
                    for holder in holders:
                        if not isinstance(holder, dict):
                            all_probed = False
                            continue
                        pos = holder.get("pos")
                        if (not isinstance(pos, (list, tuple))
                                or len(pos) != 3
                                or not all(isinstance(v, int)
                                           and not isinstance(v, bool)
                                           for v in pos)):
                            all_probed = False
                            continue
                        try:
                            probe = _run_helper(
                                self.client, "probe_site.lua",
                                {"x": x, "y": y, "z": z,
                                 "width": width, "height": height,
                                 "from_x": pos[0],
                                 "from_y": pos[1],
                                 "from_z": pos[2]})
                        except Exception:  # noqa: BLE001 - one
                            # bad probe never blocks the others,
                            # and an unknown path never counts as
                            # probed.
                            all_probed = False
                            continue
                        if not isinstance(probe, dict):
                            all_probed = False
                            continue
                        found = probe.get("reachable")
                        if found is True:
                            reachable.add(job_id)
                            break
                        if found is not False:
                            # No definitive answer (missing or
                            # non-bool): this holder was not
                            # probed.
                            all_probed = False
                            continue
                        # False: no path from this holder; try
                        # the next one.
                    if job_id in reachable:
                        continue
                    if all_probed:
                        probed.add(job_id)
                except Exception:  # noqa: BLE001 - one bad
                    # candidate never blocks the others.
                    continue
            return reachable, probed
        except Exception as exc:  # noqa: BLE001 - the probe is
            # advisory; a broken read degrades to no probe this
            # tick, never a dead tick.
            print(f"dfh planner: stuck-job reachability probe "
                  f"failed: {exc}", flush=True)
            return set(), set()

    def _suspended_construction_reachable(
            self, state: dict[str, Any]) -> set[int]:
        """Job ids of game-suspended constructions a path exists
        to again (VG-35b, rule 1e3's resume gate).

        For each game-suspended workshop construction this
        tick's state reports (``survival.
        suspended_workshop_constructions``), run probe_site
        with from_* = the first sane citizen's position (the
        probe origin is any sane citizen — it is a reachability
        check, not the worker; VG-55 scoped: any sane citizen
        can take a craftsdwarf's build, but a mapped kind's
        builder is its own-labor holder) and the rect = the
        workshop's footprint (x1/y1/x2/y2/z from the buildings
        section). A job counts only when the probe reads
        ``reachable`` True (canWalkBetween from the dwarf to the
        site centre — verified live on the scratch fort
        2026-12-02: a standing workshop's centre reads
        reachable from a citizen, 7/7 workshops). Unknown state
        never resumes: no suspended construction, no sane
        citizen (or no valid pos), a malformed footprint, or a
        failed probe all read as not reachable. One Lua call per
        suspended construction per tick; no call at all when
        none is suspended. Never raises: a probe failure
        degrades to that job not reachable, never a dead tick.
        """
        try:
            from .survival import (
                suspended_workshop_constructions,
                _workshop_at_center)
            from .moods import is_insane as _is_mood_insane
            summary = state_summary(state)
            suspended = suspended_workshop_constructions(
                summary["citizen_list"], summary["jobs"],
                summary["buildings"])
            if not suspended or self.client is None:
                return set()
            from_pos: Optional[tuple[int, int, int]] = None
            for citizen in summary["citizen_list"]:
                if not isinstance(citizen, dict):
                    continue
                if _is_mood_insane(citizen):
                    continue
                pos = citizen.get("pos")
                if (isinstance(pos, (list, tuple))
                        and len(pos) == 3
                        and all(isinstance(v, int)
                                and not isinstance(v, bool)
                                for v in pos)):
                    from_pos = (pos[0], pos[1], pos[2])
                    break
            if from_pos is None:
                return set()
            from .actions import _run_helper
            reachable: set[int] = set()
            for job in suspended:
                try:
                    building = _workshop_at_center(
                        summary["buildings"], job.get("pos"))
                    if building is None:
                        continue
                    x1 = building.get("x1")
                    y1 = building.get("y1")
                    x2 = building.get("x2")
                    y2 = building.get("y2")
                    z = building.get("z")
                    if not all(isinstance(v, int)
                               and not isinstance(v, bool)
                               for v in (x1, y1, x2, y2, z)):
                        continue
                    if x2 < x1 or y2 < y1:
                        continue
                    probe = _run_helper(
                        self.client, "probe_site.lua",
                        {"x": x1, "y": y1, "z": z,
                         "width": x2 - x1 + 1,
                         "height": y2 - y1 + 1,
                         "from_x": from_pos[0],
                         "from_y": from_pos[1],
                         "from_z": from_pos[2]})
                    if isinstance(probe, dict) \
                            and probe.get("reachable") is True:
                        job_id = job.get("id")
                        if isinstance(job_id, int) \
                                and not isinstance(job_id, bool):
                            reachable.add(job_id)
                except Exception:  # noqa: BLE001 - one bad
                    # probe never blocks the others, and an
                    # unknown path never counts as reachable.
                    continue
            return reachable
        except Exception as exc:  # noqa: BLE001 - the resume
            # gate is advisory; a broken read degrades to no
            # resume this tick, never a dead tick.
            print(f"dfh planner: suspended-construction reachability "
                  f"probe failed: {exc}", flush=True)
            return set()

    def _sweep_traps(self, state: dict[str, Any]) -> None:
        """Trap maintenance sweep from a full state (R2-13).

        Collects the Trap buildings, runs traps.maintenance_sweep,
        and journals each needs_attention diagnosis once per trap
        + status (a jammed trap is journaled once, not every tick;
        when it clears, the entry is dropped so a recurrence
        journals again). The daemon does NOT act on the diagnosis
        (no auto re-arm, no auto-clean): a prisoner_held diagnosis
        is a decision owed to the model, and a re-arm that would
        send a mechanic near a hostile is urgent, never
        auto-sent. The "unknown" diagnoses are never journaled —
        they are the buildings.lua read-back gap, not a trap
        problem. A sweep failure must not skip the tick.
        """
        try:
            from . import traps
            buildings = state.get("buildings") or {}
            records = [b for b in (buildings.get("list") or [])
                       if isinstance(b, dict)
                       and b.get("type") == "Trap"]
            hostiles = (state.get("units") or {}).get("hostiles") or []
            threats = [h.get("pos") for h in hostiles
                       if isinstance(h, dict) and h.get("pos")]
            sweep = traps.maintenance_sweep(records, state,
                                            threats=threats or None)
            seen: set[int] = set()
            for diag in sweep["needs_attention"]:
                trap_id = diag.get("trap_id")
                status = diag.get("status")
                if trap_id is None or status is None:
                    continue
                seen.add(trap_id)
                if self._last_trap_status.get(trap_id) == status:
                    continue
                self._last_trap_status[trap_id] = status
                detail = diag["detail"]
                if diag.get("urgent"):
                    detail += " (URGENT: do not send the mechanic)"
                self.journal.log_event(
                    "trap_attention", detail,
                    tick=state["status"]["year_tick"])
            for trap_id in [t for t in self._last_trap_status
                            if t not in seen]:
                del self._last_trap_status[trap_id]
        except Exception as exc:  # noqa: BLE001 - sweep is advisory
            print(f"dfh planner: trap sweep failed: {exc}",
                  flush=True)

    # -- flood wiring (R2-14) ---------------------------------------
    def _spatial_areas(self) -> tuple[
            Optional[list[dict[str, Any]]], Optional[int]]:
        """The server's cached spatial areas + surface_z (None, None
        when unwarmed). The same read _record_snapshot makes — the
        tick never triggers a scan here."""
        cache = getattr(self.server, "spatial_cache", None) \
            if self.server is not None else None
        if not cache:
            return None, None
        areas = (cache.get("areas") or {}).get("areas")
        surface_z = (cache.get("areas") or {}).get("surface_z")
        return areas, surface_z

    def _spatial_lived_blocks(self) -> tuple[
            Optional[set[int]], Optional[tuple[int, int]]]:
        """The cached derivation's lived blocks + block dimensions
        (None, None when the cache is cold, malformed, or predates
        the lived-blocks field). The detector degrades gracefully
        without them (building rects + citizens only), so a cold
        cache never kills a tick — it only narrows the lived test
        to what the state alone can prove."""
        cache = getattr(self.server, "spatial_cache", None) \
            if self.server is not None else None
        if not cache:
            return None, None
        deriv = cache.get("areas") or {}
        if not isinstance(deriv, dict):
            return None, None
        raw = deriv.get("lived_blocks")
        xb = _flood_int(deriv.get("x_blocks"))
        yb = _flood_int(deriv.get("y_blocks"))
        if not isinstance(raw, list) or xb is None or yb is None \
                or xb < 1 or yb < 1:
            return None, None
        blocks: set[int] = set()
        for b in raw:
            v = _flood_int(b)
            if v is None or v < 0:
                return None, None
            blocks.add(v)
        return blocks, (xb, yb)

    def _connectivity_for(
            self, cluster: dict[str, Any],
            rects: list[dict[str, int]],
            citizens: list[tuple[int, int, int]]
            ) -> Optional[bool]:
        """Tile-level connectivity verdict for one cluster (the
        ``connectivity`` resolver the detector calls, 2026-12-04).

        Runs the FLOOD_CONNECTIVITY_LUA probe once per cluster
        per scan (cached by cluster signature — _detect_flood
        runs every tick on the cached scan) and returns True
        (the fill reached a building tile or a citizen tile),
        False (the fill exhausted — sealed off), or None
        (unknown: no signature, no client, probe failure, or a
        capped fill — the detector fail-safes None to a flood).
        Best-effort: a probe failure journals once per cluster
        per scan and never kills the tick.
        """
        if not isinstance(cluster, dict):
            return None
        sig = _flood_cluster_signature(cluster)
        if sig is None:
            return None
        if self._flood_connectivity_scan \
                is not self._flood_scan:
            self._flood_connectivity_cache = {}
            self._flood_connectivity_scan = self._flood_scan
        if sig in self._flood_connectivity_cache:
            return self._flood_connectivity_cache[sig]
        verdict: Optional[bool] = None
        starts: list[list[int]] = []
        for t in cluster.get("tiles") or []:
            if not isinstance(t, dict):
                continue
            x = _flood_int(t.get("x"))
            y = _flood_int(t.get("y"))
            z = _flood_int(t.get("z"))
            if x is None or y is None or z is None:
                continue
            starts.append([x, y, z])
        if not starts or self.client is None:
            self._flood_connectivity_cache[sig] = None
            return None
        try:
            from . import observe
            from .read_safety import ReadRefused, paused_read
            with self.lock:
                out = paused_read(
                    self.client,
                    lambda: observe.run_flood_connectivity(
                        self.client, starts, rects,
                        [list(c) for c in citizens]))
        except ReadRefused as exc:
            self.journal.log_event(
                "flood_scan_failed",
                f"connectivity probe refused: {exc}")
            out = None
        except Exception as exc:  # noqa: BLE001 - probe is advisory
            self.journal.log_event(
                "flood_scan_failed",
                f"connectivity probe failed: {exc}")
            out = None
        if isinstance(out, dict) and out.get("ok"):
            connected = out.get("connected")
            verdict = connected if isinstance(connected, bool) \
                else None
        elif isinstance(out, dict):
            self.journal.log_event(
                "flood_scan_failed",
                f"connectivity probe failed: "
                f"{out.get('error', 'unknown error')}")
        self._flood_connectivity_cache[sig] = verdict
        return verdict

    def _run_water_scan(self, state: dict[str, Any],
                        bbox: tuple[int, ...]
                        ) -> Optional[list[dict[str, Any]]]:
        """Run the bounded fort-bbox water scan NOW (paused read)
        and shift the scan cache (current -> previous, new ->
        current). Returns the tiles, or None when the scan failed
        (the previous scan stays cached — a stale detection beats
        none, and the next slow poll retries). The caller owns the
        cadence decision; this only runs.
        """
        try:
            from .clock import absolute_tick_from_status
            scan_tick = absolute_tick_from_status(
                state.get("status") or {})
        except Exception:  # noqa: BLE001 - the tick is advisory
            scan_tick = None
        try:
            from .read_safety import ReadRefused, paused_read
            with self.lock:
                scanned = paused_read(
                    self.client,
                    lambda: observe.collect(
                        self.client, sections=("water",),
                        water_bbox=bbox))
        except ReadRefused as exc:
            self.journal.log_event(
                "flood_scan_failed", f"read refused: {exc}")
            return None
        except Exception as exc:  # noqa: BLE001 - scan is advisory
            self.journal.log_event(
                "flood_scan_failed", f"scan failed: {exc}")
            return None
        water = scanned.get("water") if isinstance(scanned, dict) \
            else None
        if not isinstance(water, dict) \
                or not isinstance(water.get("tiles"), list):
            errors = scanned.get("errors") if isinstance(
                scanned, dict) else None
            detail = ""
            if isinstance(errors, list) and errors:
                first = errors[0]
                detail = (f": {first.get('error')}"
                          if isinstance(first, dict)
                          else f": {first!r}")
            self.journal.log_event(
                "flood_scan_failed",
                f"water section missing from collect{detail}")
            return None
        self._flood_prev_scan = self._flood_scan
        self._flood_prev_scan_tick = self._flood_scan_tick
        self._flood_scan = water["tiles"]
        self._flood_scan_tick = scan_tick
        self._flood_scan_bbox = bbox
        # Persist the scan tick so a daemon restart does not
        # rescan while the game clock has barely moved
        # (tick-throughput: planner.ticks resets to 0 and
        # 0 % WATER_SCAN_EVERY_TICKS == 0 made every restart
        # tick pay the 16-19 s scan). Best-effort: a failed
        # write only costs a rescan after restart.
        if scan_tick is not None:
            try:
                path = self.state_dir / "flood-scan.json"
                tmp = path.with_suffix(".json.tmp")
                tmp.write_text(json.dumps(
                    {"abs_tick": scan_tick}), encoding="utf-8")
                tmp.replace(path)
            except Exception:  # noqa: BLE001 - advisory
                pass
        return water["tiles"]

    def _persisted_flood_scan_tick(self) -> Optional[int]:
        """Last scan's absolute tick from the state dir, or None.

        Malformed/missing reads as None (never scanned), never a
        guessed tick."""
        try:
            data = json.loads(
                (self.state_dir / "flood-scan.json").read_text(
                    encoding="utf-8"))
        except Exception:  # noqa: BLE001 - absent is normal
            return None
        if not isinstance(data, dict):
            return None
        tick = data.get("abs_tick")
        if isinstance(tick, bool) or not isinstance(tick, int) \
                or tick < 0:
            return None
        return tick

    def _maybe_water_scan(self, state: dict[str, Any]) -> bool:
        """The slow-cadence water scan (R2-14 wiring point 1).

        Runs FORT_WATER_SCAN_LUA over the fort bbox (derived from
        the fort-area rects) at most once per WATER_SCAN_EVERY_TICKS
        planner ticks, or on the next tick after a dig warning named
        water (_flood_scan_due) — never per tick, never full-map.
        Stores the last scan + tick in the daemon state so
        diff_scans can compute the rise rate. Returns True when a
        scan ran. A refused scan (no fort areas, bbox too large,
        probe failure) journals once per cause and keeps the
        previous scan — the tick never dies on it.
        """
        ticks = self.planner.ticks if self.planner is not None else 0
        due = self._flood_scan_due
        self._flood_scan_due = False
        if not due:
            # Game-tick cadence (tick-throughput): due when the
            # clock has advanced WATER_SCAN_EVERY_GAME_TICKS
            # since the last scan — in-memory, or persisted
            # across a restart — or on a rewind. Only when no
            # scan tick is known at all does the old
            # planner-tick modulo decide.
            try:
                from .clock import absolute_tick_from_status
                current = absolute_tick_from_status(
                    state.get("status") or {})
            except Exception:  # noqa: BLE001 - clock advisory
                current = None
            last = self._flood_scan_tick
            if last is None:
                last = self._persisted_flood_scan_tick()
            if current is not None and last is not None:
                if 0 <= current - last \
                        < WATER_SCAN_EVERY_GAME_TICKS:
                    return False
            elif ticks % WATER_SCAN_EVERY_TICKS != 0:
                return False
        areas, _surface_z = self._spatial_areas()
        rects = _fort_area_rects(state, areas)
        if not rects:
            if not self._flood_no_areas_journaled:
                self._flood_no_areas_journaled = True
                self.journal.log_event(
                    "flood_scan_failed",
                    "no fort-area rects — cannot tell a flood from "
                    "normal water; scan skipped")
            return False
        self._flood_no_areas_journaled = False
        bbox = _fort_water_bbox(rects)
        if bbox is None:  # unreachable: rects non-empty above
            return False
        volume = ((bbox[3] - bbox[0] + 1) * (bbox[4] - bbox[1] + 1)
                  * (bbox[5] - bbox[2] + 1))
        if volume > WATER_SCAN_MAX_TILES:
            if bbox not in self._flood_bbox_refused:
                self._flood_bbox_refused.add(bbox)
                self.journal.log_event(
                    "flood_scan_failed",
                    f"fort bbox {list(bbox)} is {volume} tiles — "
                    f"over the {WATER_SCAN_MAX_TILES} cap; scan "
                    f"skipped rather than wedging DF")
            return False
        return self._run_water_scan(state, bbox) is not None

    def _flood_plan_cached(
            self, detection: dict[str, Any],
            state: dict[str, Any],
            outlets: list[list[int]],
            map_size: Optional[tuple[int, int, int]],
            normal: list[dict[str, Any]]) -> dict[str, Any]:
        """plan_response, cached across ticks on an unchanged
        scan (flood-probe-latency).

        plan_response revalidates every cluster tile twice
        (identify_source + plan_drain_channel) — ~90 ms at a
        5.7k-tile cluster, every tick, for a plan that cannot
        change while its inputs hold. The key is everything the
        plan reads: the scan object (identity — cluster tile
        sets are a deterministic function of scan + normal
        rects), each lived cluster's signature + tile count,
        the normal rects, the building rects (drain clearance),
        floodgate/hatch/grate ids (isolate step), outlets,
        map_size, and the detection's severity/summary +
        in-flood dwarf ids (rescue step) — the citizen-varying
        parts, so a dwarf entering the water still re-plans the
        same tick. Any malformed key part computes fresh and
        does not store (fail open, the sites/gather shape).
        Returns a copy: callers hold the plan on state and the
        drain task reads it; the cached entry must not mutate.
        ValueError propagates exactly as plan_response raises.
        """
        from .flood import plan_response
        building_rects = _building_rects(state)
        key = None
        try:
            clusters = detection.get("clusters") or []
            sigs = tuple(
                (_flood_cluster_signature(c), c.get("tile_count"))
                for c in clusters if isinstance(c, dict))
            if len(sigs) != len(clusters) \
                    or any(sig is None for sig, _n in sigs):
                raise ValueError("unkeyable cluster")
            gates = tuple(
                b.get("id")
                for b in (state.get("buildings") or {}).get(
                    "list") or []
                if isinstance(b, dict) and b.get("type") in (
                    "Floodgate", "Hatch", "Grate"))
            at_risk = detection.get("at_risk") or {}
            in_flood = tuple(
                d.get("id") for d in at_risk.get("dwarves") or []
                if isinstance(d, dict)
                and d.get("status") == "in_flood")
            key = (
                sigs,
                tuple((r["x1"], r["y1"], r["x2"], r["y2"], r["z"])
                      for r in normal),
                tuple((r["x1"], r["y1"], r["x2"], r["y2"], r["z"])
                      for r in building_rects),
                gates,
                tuple(tuple(o) for o in outlets),
                map_size,
                detection.get("severity"),
                detection.get("summary"),
                in_flood,
            )
            hash(key)
        except (ValueError, KeyError, TypeError, AttributeError):
            key = None
        entry = getattr(self, "_flood_plan_entry", None)
        if key is not None and entry is not None \
                and entry[0] is self._flood_scan \
                and entry[1] == key:
            return copy.deepcopy(entry[2])
        plan = plan_response(
            detection, state=state, outlets=outlets or None,
            fort_areas=building_rects, map_size=map_size)
        if key is not None:
            self._flood_plan_entry = (
                self._flood_scan, key, copy.deepcopy(plan))
        return plan

    def _detect_flood(self, state: dict[str, Any]) -> None:
        """Per-tick flood detection (R2-14 wiring points 2 + 3).

        Runs the slow-cadence scan when due, then calls
        detect_flood on the cached scan (cheap pure-dict work) and
        stores the detection + response plan on the state (the
        snapshot's Flood section and the attention flood item read
        them) and on the daemon (the drain task reads them). On a
        flood, plan_response's steps go in the journal and its
        decisions_owed go to the model as decisions (snapshot +
        attention) — never auto-executed. A NEW cluster (a
        signature the daemon has not fired on) publishes the flood
        event to the bus; a persisting flood fires nothing new.
        Best-effort: a failure degrades to no flood section, never
        a dead tick.
        """
        from .flood import detect_flood, diff_scans, flood_event
        from .planner import state_summary
        try:
            self._maybe_water_scan(state)
        except Exception as exc:  # noqa: BLE001 - no scan, no detect
            self.journal.log_event(
                "flood_error", f"water scan failed: {exc}")
            return
        if self._flood_scan is None:
            self._flood_detection = None
            self._flood_plan = None
            return
        areas, _surface_z = self._spatial_areas()
        rects = _fort_area_rects(state, areas)
        normal = _normal_water_rects(state)
        summary = state_summary(state)
        game_tick = summary.get("tick")
        rising = False
        if self._flood_prev_scan is not None \
                and self._flood_prev_scan_tick is not None \
                and self._flood_scan_tick is not None:
            # The scan ticks are absolute (never the year tick,
            # which wraps yearly), so the span is the honest
            # between-scans distance for the rise rate.
            span = self._flood_scan_tick - self._flood_prev_scan_tick
            if isinstance(span, int) and span > 0:
                entry = getattr(self, "_flood_rising_entry", None)
                if entry is not None \
                        and entry[0] is self._flood_prev_scan \
                        and entry[1] is self._flood_scan \
                        and entry[2] == span:
                    rising = entry[3]
                else:
                    try:
                        rising = diff_scans(
                            self._flood_prev_scan, self._flood_scan,
                            ticks=span)["rising"]
                    except Exception:  # noqa: BLE001
                        rising = False
                    self._flood_rising_entry = (
                        self._flood_prev_scan, self._flood_scan,
                        span, rising)
        try:
            lived_blocks, map_blocks = \
                self._spatial_lived_blocks()
            # The connectivity resolver: the tile-level verdict
            # the lived-block clause is gated on (2026-12-04).
            # Building rects + citizen positions are the probe's
            # targets; the daemon passes them once per detection
            # and the resolver caches one verdict per cluster per
            # scan, so a persisting pocket costs one probe per
            # scan, never one per tick.
            probe_rects = _building_rects(state)
            probe_citizens: list[tuple[int, int, int]] = []
            for citizen in (state.get("units") or {}).get(
                    "citizens") or []:
                if not isinstance(citizen, dict):
                    continue
                pos = citizen.get("pos")
                if (isinstance(pos, (list, tuple))
                        and len(pos) == 3):
                    xyz = [_flood_int(v) for v in pos]
                    if all(v is not None for v in xyz):
                        probe_citizens.append(
                            (xyz[0], xyz[1], xyz[2]))  # type: ignore[misc]
            detection = detect_flood(
                self._flood_scan, fort_areas=rects,
                normal_water=normal, state=state, tick=game_tick,
                rising=rising, lived_blocks=lived_blocks,
                map_blocks=map_blocks,
                connectivity=lambda cluster: (
                    self._connectivity_for(
                        cluster, probe_rects, probe_citizens)))
        except ValueError as exc:
            self.journal.log_event(
                "flood_error", f"detect_flood failed: {exc}")
            return
        if not detection.get("ok", False):
            # Refusal (no fort areas): the snapshot carries the
            # failure line; journal once per run so the gap is
            # visible without spamming every tick.
            state["flood"] = detection
            self._flood_detection = detection
            self._flood_plan = None
            if not self._flood_no_areas_journaled:
                self._flood_no_areas_journaled = True
                self.journal.log_event(
                    "flood_error",
                    f"detection refused: "
                    f"{detection.get('error')}")
            return
        self._flood_no_areas_journaled = False
        self._flood_detection = detection
        state["flood"] = detection
        # Isolated pockets: no event, no plan — but journal once
        # per new pocket signature, so a pocket is visible in the
        # log without sitting in attention as a P1. This runs
        # whether or not a flood is also active: a pocket that
        # appears while the rooms are flooded is still worth one
        # log line, and the snapshot names it every tick once the
        # flood clears. The detail names the NEW pockets (not the
        # detection summary — when a flood is active that summary
        # describes the flood, not the pocket).
        iso_sigs: list[tuple[Any, dict[str, Any]]] = []
        for cluster in detection.get("isolated_clusters") or []:
            if not isinstance(cluster, dict):
                continue
            sig = _flood_cluster_signature(cluster)
            if sig is not None:
                iso_sigs.append((sig, cluster))
        new_iso = [(sig, c) for sig, c in iso_sigs
                   if sig not in self._flood_known_isolated]
        self._flood_known_isolated = {sig for sig, _ in iso_sigs}
        if new_iso:
            parts = []
            for _sig, c in new_iso:
                centroid = c.get("centroid") or (0, 0, 0)
                parts.append(
                    f"isolated water pocket: "
                    f"{c.get('tile_count', '?')} tiles, max depth "
                    f"{c.get('max_depth', '?')}, at "
                    f"({centroid[0]}, {centroid[1]}, "
                    f"z{centroid[2]}) — no lived room threatened.")
            self.journal.log_event(
                "flood_watch", "; ".join(parts),
                tick=game_tick if isinstance(game_tick, int)
                else None)
        if not detection.get("flood"):
            if self._flood_known_clusters:
                # R2-31: year-local tick + year, like arrivals —
                # the absolute tick never matched the diary's
                # day range, so the beat was invisible to it.
                self.journal.log_event(
                    "flood_cleared",
                    "no water touching a lived room on the latest "
                    "scan — the flood is gone",
                    tick=(game_tick % TICKS_PER_YEAR
                          if isinstance(game_tick, int)
                          and not isinstance(game_tick, bool)
                          else None),
                    year=(game_tick // TICKS_PER_YEAR
                          if isinstance(game_tick, int)
                          and not isinstance(game_tick, bool)
                          else None))
                self._flood_known_clusters = set()
            self._flood_plan = None
            return
        # A flood: plan the response (outlets = map-edge
        # midpoints at each cluster's z — intended outlets, which
        # plan_drain_channel truncates to a sump because the edge
        # tiles themselves are undiggable; map_size for the source
        # heuristics and the edge rule) and put the steps in the
        # journal. The drain is measured from the precise building
        # rects, not the coarse area rects — the clearance from a
        # whole-map bbox can never pass (S2 2026-12-04).
        outlets = _flood_outlets(state, detection)
        map_size = _flood_map_size(state)
        try:
            plan = self._flood_plan_cached(
                detection, state, outlets, map_size, normal)
        except ValueError as exc:
            self.journal.log_event(
                "flood_error", f"plan_response failed: {exc}")
            return
        self._flood_plan = plan
        state["flood_plan"] = plan
        sigs = set()
        for cluster in detection.get("clusters") or []:
            if not isinstance(cluster, dict):
                continue
            sig = _flood_cluster_signature(cluster)
            if sig is not None:
                sigs.add(sig)
        new = sigs - self._flood_known_clusters
        self._flood_known_clusters = sigs
        if not new:
            return
        # A NEW cluster: journal the plan + fire the event (once
        # per cluster, not on every tick the flood persists).
        steps_txt = "; ".join(
            f"{s.get('task')}"
            f"{'' if s.get('executable') else ' (decision owed)'}"
            for s in plan.get("steps") or []
            if isinstance(s, dict) and s.get("task"))
        owed_txt = "; ".join(
            f"{d.get('step')}: {d.get('reason')}"
            for d in plan.get("decisions_owed") or []
            if isinstance(d, dict) and d.get("step"))
        self.journal.log_event(
            "flood_detected", detection.get("summary", ""),
            tick=(game_tick % TICKS_PER_YEAR
                  if isinstance(game_tick, int)
                  and not isinstance(game_tick, bool) else None),
            year=(game_tick // TICKS_PER_YEAR
                  if isinstance(game_tick, int)
                  and not isinstance(game_tick, bool) else None))
        self.journal.log_event(
            "flood_plan",
            (f"steps: {steps_txt}"
             + (f"; decisions owed: {owed_txt}" if owed_txt else "")),
            tick=game_tick if isinstance(game_tick, int) else None)
        event = flood_event(detection)
        if event is None or self.bus is None:
            return
        severity = _FLOOD_EVENT_SEVERITY.get(
            detection.get("severity"), "warning")
        clusters = []
        for c in detection.get("clusters") or []:
            if not isinstance(c, dict):
                continue
            clusters.append({
                "id": c.get("id"), "liquid": c.get("liquid"),
                "tile_count": c.get("tile_count"),
                "max_depth": c.get("max_depth"),
                "centroid": list(c["centroid"])
                if isinstance(c.get("centroid"), (list, tuple))
                else None,
                "bbox": c.get("bbox")})
        first_new = sorted(new)[0]
        self.bus.publish(make_event(
            "flood", severity,
            data={"severity": detection.get("severity"),
                  "summary": detection.get("summary"),
                  "clusters": clusters,
                  "decisions_owed": [
                      d.get("step") for d in
                      plan.get("decisions_owed") or []
                      if isinstance(d, dict) and d.get("step")]},
            tick=game_tick if isinstance(game_tick, int) else None,
            dedup_key="flood:" + ":".join(str(v) for v in first_new)))

    def _run_drain_flood_task(self, state: dict[str, Any],
                              started: float, wait: float,
                              kwargs: dict[str, Any]
                              ) -> dict[str, Any]:
        """The drain_flood composed task (R2-14 wiring point 6).

        Drains the daemon's CURRENT detected flood: the cached
        detection + response plan from the last planner tick. The
        executable drain step becomes a drainage TUNNEL along
        the returned path via designate_dig (mode "dig") +
        dig_to_completion, verified by a re-scan showing fewer
        water tiles.

        The mode is a deliberate deviation from the brief's
        "Channel" (and from the module track's Channel-at-z+1
        execution): a Channel needs FLOOR tiles one level above
        the path, and this flood's 84-tile path to the west map
        edge crosses 17 non-FLOOR surface tiles (5 SHRUB, 5
        SAPLING, 5 PEBBLES, a surface WALL, and a BOULDER on the
        outlet itself — probed live 2026-12-04) with no clearing
        route: saplings, pebbles, boulders, and surface rock
        cannot be cleared by any harness action, and a gap
        plugs the drain. The tunnel digs the path rock itself
        (all 84 dry tiles are WALL) at the path's level, so it
        executes on any path the module plans. The daemon calls
        drain_check for this — never check_dig_box (a deliberate
        drain toward water is exactly what that check refuses);
        dig_to_completion's own per-box check still runs on the
        DRY boxes only, since the path executes minus its wet
        tiles (the module track's seam — a wet tile is already
        open water, and a Default dig cannot dig a FLOOR tile
        anyway).

        The tunnel needs access at its own level (the
        reachability check demands an open neighbour tile a
        dwarf can stand on). The check's column model does not
        count a flooded room floor, but the shape fallback in
        digging does — a shallow-flooded floor (depth below
        DROWNING_DEPTH 4) is standable, so miners can stand in
        the flooded room and dig from the flood end. The
        composition still digs a stair first when a diggable
        site exists near the outlet, at the dry path tile
        nearest the outlet: it gives dry access, and the tunnel
        boxes are then dug nearest the stair first,
        flood-adjacent last, so the water enters only at the
        end. (Pure outlet-first ordering fails: the outlet
        boxes have no open neighbour until the stair-adjacent
        box is dug.) The MODE follows the tile ABOVE the stair
        (the designated tile): FLOOR above + open space below
        takes a DownStair (it carves just the roof and opens
        into the space — an UpDownStair there is purged by the
        game, proven live 2026-12-04: jobs 1681/1691 at
        (2,82,50) vanished unclaimed in ~10 s, while the
        DownStair job 1694 at the same tile was claimed in
        15 s); WALL above takes an UpDownStair (it carves the
        rock above — job 1697 over solid rock survived 120 s
        unclaimed). FLOOR above + solid rock below has no
        diggable mode — an UpDownStair designated on open floor
        is removed by the game and never dug (proven live on
        the scratch fort: job 2588 at (1,85,50) was cancelled,
        and a second designation at (40,85,50) drew no job in
        60 s), and a lone down-stair over SOLID below is a
        stair to nowhere (proven live 2026-12-04, the (1,82)
        down-stair left (1,82,49) WALL). When no diggable stair
        site exists, the tunnel is dug without a stair if it is
        reachable at its own level (flood-end first, each box
        dug from the open ground of the last), and the drain
        refuses when it is not. Map-edge tiles are never stair
        sites: a down-stair designated at x=0 never spawned a
        job (proven live 2026-12-04).
        The flood's max depth is 2, below DROWNING_DEPTH 4,
        so the wading at the end is safe.
        A refused drain, a failed dig, or a re-scan that does
        not show fewer water tiles fails with the reason named
        — a drain that only equalizes (source still open) is
        reported as such, never as "drained".
        """
        def _fail(msg: str, fix: Optional[str] = None
                  ) -> dict[str, Any]:
            out: dict[str, Any] = {
                "ok": False, "action": "task:drain_flood",
                "reason": msg, "detail": msg, "evidence": None,
                "took_ms": round((time.monotonic() - started) * 1000)}
            if fix:
                out["fix"] = fix
            return out

        from .actions import designate_dig, dig_to_completion
        from .flood import drain_check
        if self.client is None:
            return _fail("daemon has no DFHack client")
        detection = self._flood_detection
        plan = self._flood_plan
        if not isinstance(detection, dict) \
                or not detection.get("flood"):
            return _fail(
                "no current flood detected — the drain task only "
                "runs on a flood the daemon has detected",
                "Fix: wait for the next slow-cadence water scan "
                "(every "
                f"{WATER_SCAN_EVERY_TICKS} planner ticks) and "
                "re-run the task.")
        drain_step = None
        for step in (plan.get("steps") or []) \
                if isinstance(plan, dict) else []:
            if isinstance(step, dict) \
                    and step.get("task") == "drain the flood" \
                    and step.get("executable") is True:
                drain_step = step
                break
        if drain_step is None:
            return _fail(
                "the current flood has no executable drain step",
                "Fix: see the Flood section's decisions owed — "
                "the drain was refused (no safe outlet, or the "
                "path failed its check) and needs a decision, "
                "not a dig.")
        try:
            action = drain_step.get("action") or {}
            path = action.get("path")
            outlet = action.get("outlet")
            if not isinstance(path, list) or not path \
                    or not isinstance(outlet, list):
                raise ValueError(
                    "drain step carries no path/outlet")
            # Every entry must be a 3-int tile: the stair
            # search indexes tile[2] and the box order reads
            # path indices, so a short or non-int entry would
            # crash the task instead of refusing it.
            path = [list(p) for p in path]
            for p in path:
                if len(p) != 3 or not all(
                        isinstance(v, int) for v in p):
                    raise ValueError(
                        "drain step path entry is not a 3-int tile")
        except (ValueError, TypeError, AttributeError) as exc:
            return _fail(
                f"drain step is malformed: {exc}",
                "Fix: wait for the next detection — a malformed "
                "cached plan refuses, never digs.")
        _areas, surface_z = self._spatial_areas()
        # The drain is re-checked here against the PRECISE building
        # rects, like the plan was — the coarse area rects would
        # refuse every outlet on a fort whose area bbox spans the
        # map (S2 2026-12-04). (The flood-edge-outlet track owns
        # drain_check's outlet model; this change is only the
        # rects it is measured from.)
        # map_size: the edge rule — a path ending on a map-edge
        # tile is refused (undiggable by game rule), so a drain
        # planned to a sump end passes and an edge-ending one
        # fails here with the rule named, never dug anyway.
        check = drain_check(path, fort_areas=_building_rects(state),
                            outlets=[outlet],
                            map_size=_flood_map_size(state))
        if not check.get("ok", False):
            return _fail(
                f"drain refused: {check.get('reason')}",
                check.get("fix"))
        # The flooded area's water count before the dig (the
        # detection's clusters, on the cached scan).
        before = sum(
            c.get("tile_count", 0)
            for c in detection.get("clusters") or []
            if isinstance(c, dict)
            and isinstance(c.get("tile_count"), int))
        wet = set()
        for t in self._flood_scan or []:
            if isinstance(t, dict):
                x = _flood_int(t.get("x"))
                y = _flood_int(t.get("y"))
                z = _flood_int(t.get("z"))
                if x is not None and y is not None and z is not None:
                    wet.add((x, y, z))
        boxes = _drain_boxes(path, wet)
        if not boxes:
            return _fail(
                "drain path is entirely wet — nothing dry to dig",
                "Fix: the flood covers the whole planned path; "
                "wait for the water to settle or pick a different "
                "outlet.")
        buildings = (state.get("buildings") or {}).get("list")
        # A dig that fails because no miner claimed the job is
        # retried (bounded): the job stays posted, and the
        # dig_to_completion dedupe waits on the EXISTING job
        # instead of re-designating (LP-13). A claim can be slow
        # when the one pick-holder is busy (live 2026-12-02: a
        # pick-holding miner took 15-25k ticks to claim a posted
        # down-stair while busy farming) — the pick-held claim
        # failure "does not block and the dig is retried next
        # tick", and this task is its own tick loop (the planner
        # loop is paused while it runs). Other failures (a
        # refusal, a completion timeout) fail at once — retrying
        # a refused or stuck dig only burns the tick. Three
        # attempts, each with a 2-minute claim window.
        def _dig_retry(box: tuple[int, ...], mode: str,
                       allow_new_entrance: bool = False,
                       accept_water: bool = False
                       ) -> Any:
            # Exceptions propagate to the call sites' handlers
            # (they name the failure); only the claim failure
            # retries here.
            last = None
            for _attempt in range(3):
                res = dig_to_completion(
                    self.client, box, mode=mode,
                    complete_timeout=wait,
                    claim_timeout=120.0,
                    surface_z=surface_z,
                    buildings=buildings,
                    allow_new_entrance=allow_new_entrance,
                    accept_water=accept_water)
                last = res
                if res.ok:
                    return res
                if "was not claimed by any miner" in (
                        res.reason or ""):
                    continue
                return res
            return last
        # Stair-assisted tunnel (see the docstring): the tunnel
        # needs dry access at its own level, and the only open
        # neighbour of the flood-adjacent mouth is a flooded
        # room floor — which the reachability check's column
        # model does not count (the shape fallback in digging
        # does). So dig a stair first, at the dry path tile
        # nearest the outlet with a diggable site — unless the
        # tunnel is already reachable at its own level (the
        # shape fallback counts the flooded room floor), in
        # which case no stair is dug and the tunnel is dug from
        # the flood end. The MODE follows the tile ABOVE the
        # stair (the designated tile): FLOOR above + open space
        # below takes a DownStair, which carves just the roof
        # tile and opens into it (proven live: the DownStair
        # job 1694 at (2,82,50) was claimed in 15 s, while the
        # UpDownStair jobs 1681/1691 at the same tile vanished
        # unclaimed in ~10 s); WALL above takes an UpDownStair,
        # which carves the rock above (and below) into a stair
        # (proven live: job 1697 over solid rock survived 120 s
        # unclaimed). FLOOR above + solid rock below has no
        # diggable mode — an UpDownStair designated on open
        # floor is removed by the game and never dug (proven
        # live on the scratch fort: job 2588 at (1,85,50) was
        # cancelled, and a second designation at (40,85,50)
        # drew no job in 60 s), and a DownStair over rock is a
        # stair to nowhere (proven live 2026-12-04, the (1,82)
        # down-stair left (1,82,49) WALL).
        # The shapes of every path tile at its own level and
        # one above come from one batch probe: the stair search
        # and the already-open skip set both read it, so no
        # per-candidate RPC. A tile whose own shape is already
        # open (floor/ramp/stair) needs no TUNNEL digging — it
        # joins the wet tiles in the skip set — but it is still
        # a stair candidate: a dry open floor tile below is
        # exactly what a DownStair needs (its roof is the tile
        # above). Only WET tiles are excluded from the search
        # (a miner must not wade to dig the stair). A tile the
        # probe could not read stays diggable (fail honestly at
        # designation, never silently skipped).
        # Map-edge tiles are skipped outright as stair sites:
        # a down-stair designated at x=0 never spawned a job
        # (proven live 2026-12-04 — designation set, no
        # CarveDownwardStaircase job in 60 s), and the edge is
        # the one place the game will not send a miner to dig.
        from .digging import (
            _box_has_standable_neighbour, _STANDABLE_SHAPES,
            tile_shapes)
        probe_tiles: list[tuple[int, int, int]] = []
        for p in path:
            if isinstance(p, (list, tuple)) and len(p) == 3:
                probe_tiles.append((p[0], p[1], p[2]))
                probe_tiles.append((p[0], p[1], p[2] + 1))
        shapes = tile_shapes(self.client, probe_tiles)
        skip = set(wet)
        for (x, y, z), (shape, _depth) in shapes.items():
            if shape in _STANDABLE_SHAPES:
                skip.add((x, y, z))
        max_x = max_y = None
        map_s = state.get("map") or {}
        if isinstance(map_s, dict):
            size = map_s.get("size_tiles")
            if isinstance(size, (list, tuple)) and len(size) == 2:
                max_x = _flood_int(size[0])
                max_y = _flood_int(size[1])
        stair = None
        stair_exists = False
        stair_mode = "up-down-stair"
        stair_checked = 0
        for tile in reversed(path):
            if stair_checked >= 10:
                break
            tx, ty, tz = tile[0], tile[1], tile[2]
            if tx == 0 or ty == 0:
                continue
            if max_x is not None and tx >= max_x - 1:
                continue
            if max_y is not None and ty >= max_y - 1:
                continue
            at_shape = shapes.get((tx, ty, tz), (None, 0))[0]
            if at_shape in ("STAIR_UP", "STAIR_DOWN",
                            "STAIR_UPDOWN", "RAMP"):
                # A stair/ramp already exists here (a previous
                # drain attempt dug it) — reuse it instead of
                # digging a second stair one tile over. (A lone
                # down-stair does NOT count: it leaves the level
                # below WALL, so its at-z shape is WALL, not a
                # stair — the reuse only fires on a stair that
                # actually opens this level.) This check runs
                # BEFORE the wet check below: a stair tile under
                # shallow water would be skipped as wet, and
                # skipping it would miss the reuse.
                stair = (tx, ty, tz)
                stair_exists = True
                break
            above_shape = shapes.get(
                (tx, ty, tz + 1), (None, 0))[0]
            if above_shape in ("STAIR_UP", "STAIR_DOWN",
                               "STAIR_UPDOWN", "RAMP") \
                    and at_shape in _STANDABLE_SHAPES:
                # A stair already exists in the tile ABOVE this
                # path tile (a previous drain attempt dug it),
                # and the space below it is open — so it already
                # gives access into this level. Reuse it. (The
                # at-shape must be open: a stair over SOLID
                # below is a stair to nowhere — the (1,82)
                # down-stair — and reusing it would strand the
                # tunnel with no way down.)
                stair = (tx, ty, tz)
                stair_exists = True
                break
            if (tx, ty, tz) in wet:
                continue
            stair_checked += 1
            if above_shape == "FLOOR" \
                    and at_shape in _STANDABLE_SHAPES:
                # DownStair: carve the open roof tile down into
                # the open space below (proven live: job 1694 at
                # (2,82,50) was claimed in 15 s).
                stair = (tx, ty, tz)
                stair_mode = "down-stair"
                break
            if above_shape == "WALL":
                # UpDownStair: carve the rock above (and the rock
                # below) into a stair (proven live: job 1697 over
                # solid rock survived 120 s unclaimed).
                stair = (tx, ty, tz)
                stair_mode = "up-down-stair"
                break
            # Above FLOOR + below rock: no diggable stair here.
            # An UpDownStair designated on open floor is removed
            # by the game and never dug (proven live on the
            # scratch fort: job 2588 at (1,85,50) was cancelled,
            # and a second designation at (40,85,50) drew no job
            # in 60 s), and a DownStair over rock is a stair to
            # nowhere (proven live: the (1,82) down-stair left
            # (1,82,49) WALL). Keep searching.
        if stair is None:
            # No diggable stair near the outlet. The tunnel may
            # still be reachable at its own level — the R2-14
            # shape fallback counts a shallow-flooded floor as
            # standable, so miners can stand in the flooded room
            # and dig from the flood end (proven live on the
            # scratch fort: the (1,85,49)-(81,85,49) box reads
            # reachable that way). Only when the tunnel is
            # unreachable does the drain genuinely need a stair.
            _boxes = _drain_boxes(path, skip)
            if not _boxes or not _box_has_standable_neighbour(
                    self.client, _boxes[0]):
                return _fail(
                    "no stair site for the drain tunnel: no dry "
                    "path tile near the outlet has a diggable "
                    "stair site, and the tunnel is not reachable "
                    "at its own level",
                    "Fix: the tunnel cannot be reached from dry "
                    "ground or from the flooded room; the drain "
                    "needs a different outlet or a surface route "
                    "(see the Flood section's decisions owed).")
        if stair is not None:
            sx, sy, sz = stair
        else:
            sx = sy = sz = None
        if stair is not None and not stair_exists:
            try:
                res = _dig_retry((sx, sy, sz + 1, sx, sy, sz + 1),
                                 stair_mode,
                                 allow_new_entrance=True)
            except Exception as exc:  # noqa: BLE001 - named failure
                return _fail(
                    f"drain stair dig failed at {(sx, sy, sz + 1)}: "
                    f"{exc}")
            if not res.ok:
                return _fail(
                    f"drain stair dig failed at {(sx, sy, sz + 1)}: "
                    f"{res.reason}")
        # The stair tile at path level is open now: exclude it
        # from the tunnel boxes (it is the tunnel's access, not
        # a tile to dig). The boxes are ordered by distance from
        # the stair (nearest first) — see _box_order below.
        boxes = _drain_boxes(path, skip)
        if not boxes:
            return _fail(
                "drain path has no diggable tiles — every path "
                "tile is already open or wet",
                "Fix: the planned route is already open ground, "
                "so there is no tunnel to dig; the water needs a "
                "downhill route, not a level channel (see the "
                "Flood section's decisions owed).")
        path_index = {}
        for i, p in enumerate(path):
            if isinstance(p, (list, tuple)) and len(p) == 3:
                path_index[(p[0], p[1], p[2])] = i

        def _box_order(box: tuple[int, ...]) -> int:
            # Dig nearest the stair first, flood-adjacent last:
            # each box is dug from already-open ground (the stair
            # and the boxes dug before it), and the water enters
            # only when the flood-adjacent box goes last. The
            # stair sits at the outlet end by construction (the
            # search picks the candidate nearest the outlet), so
            # the flood-adjacent box is farthest from it and
            # sorts last. Pure outlet-first ordering fails here:
            # the outlet boxes (0,83,49)/(0,84,49) have no open
            # neighbour until the stair-adjacent box is dug
            # (proven live 2026-12-04 — the naive outlet-first
            # order was refused for exactly that), so distance
            # from the stair, not distance from the outlet, is
            # the order that keeps every box reachable.
            stair_idx = path_index.get((sx, sy, sz))
            x1, y1, z1, x2, y2, z2 = box
            best = None
            for x in range(x1, x2 + 1):
                for y in range(y1, y2 + 1):
                    idx = path_index.get((x, y, z1))
                    if idx is None:
                        continue
                    # No stair: dig from the flood end
                    # outward (the flood-adjacent box is reachable
                    # from the flooded room, and each box dug opens
                    # the next). With a stair: nearest the stair
                    # first, flood-adjacent last.
                    dist = (abs(idx - stair_idx)
                            if stair_idx is not None else idx)
                    if best is None or dist < best:
                        best = dist
            if best is None:
                return 1 << 30
            return best

        boxes = sorted(boxes, key=_box_order)
        # Designate every dry box first (paused, verified per
        # box), then dig each to completion in path order. The
        # boxes are the path's own level (a Default tunnel
        # through the path rock — see the docstring for why the
        # brief's Channel does not execute on this terrain).
        for box in boxes:
            try:
                res = designate_dig(self.client, box,
                                    mode="dig")
            except Exception as exc:  # noqa: BLE001 - named failure
                return _fail(
                    f"tunnel designation failed at {list(box)}: "
                    f"{exc}")
            if not res.ok:
                return _fail(
                    f"tunnel designation failed at {list(box)}: "
                    f"{res.reason}")
        for box in boxes:
            try:
                # allow_new_entrance: the tunnel deliberately
                # opens a new entrance to the surface at the
                # map-edge outlet (drain_check approved the
                # outlet); without it the §7.2 gate refuses the
                # outlet box (proven live 2026-12-04).
                # accept_water: the tunnel fills as it is dug —
                # a dug tile reading "water" is the drain working,
                # not a breach (the strict check timed out at 120 s
                # on a fully dug 81-tile tunnel, live 2026-12-04).
                res = _dig_retry(box, "dig",
                                 allow_new_entrance=True,
                                 accept_water=True)
            except Exception as exc:  # noqa: BLE001 - named failure
                return _fail(
                    f"tunnel dig failed at {list(box)}: {exc}")
            if not res.ok:
                return _fail(
                    f"tunnel dig failed at {list(box)}: "
                    f"{res.reason}")
        # Verify: re-scan the same bbox and count the water left
        # in the flooded area (the old cluster tiles).
        cluster_pos = set()
        for c in detection.get("clusters") or []:
            if not isinstance(c, dict):
                continue
            for t in c.get("tiles") or []:
                if not isinstance(t, dict):
                    continue
                x = _flood_int(t.get("x"))
                y = _flood_int(t.get("y"))
                z = _flood_int(t.get("z"))
                if x is not None and y is not None and z is not None:
                    cluster_pos.add((x, y, z))
        bbox = self._flood_scan_bbox
        if bbox is None:
            return _fail(
                "drain dug but no scan bbox is cached — the "
                "verification re-scan cannot run, so drainage "
                "is unknown, never claimed")
        after_tiles = self._run_water_scan(state, bbox)
        if after_tiles is None:
            return _fail(
                "drain dug but the verification re-scan failed — "
                "drainage is unknown, never claimed")
        after = sum(
            1 for t in after_tiles
            if isinstance(t, dict)
            and (_flood_int(t.get("x")), _flood_int(t.get("y")),
                 _flood_int(t.get("z"))) in cluster_pos)
        took_ms = round((time.monotonic() - started) * 1000)
        if after >= before:
            return _fail(
                f"drain dug but the water did not drop "
                f"({before} -> {after} tiles in the flooded area) "
                f"— the source is still open; closing it is "
                f"decision-owed, not a dig failure",
                "Fix: close the floodgate or wall off the source "
                "(see the Flood section's decisions owed), then "
                "re-run the drain.")
        reason = (f"drain_flood: tunnel dug ({len(boxes)} boxes, "
                  f"{len(path)} path tiles) and the flooded area "
                  f"dropped {before} -> {after} water tiles")
        sump = False
        try:
            sump = bool((drain_step.get("action") or {}).get("sump"))
        except AttributeError:
            sump = False
        if sump:
            # The drain ends in a sump, not off the map — say so
            # in the outcome, never claim it empties.
            reason += (" — the drain ends in a sump one tile "
                       "inside the map edge (the edge outlet is "
                       "undiggable by game rule); it holds water "
                       "out of the rooms but cannot empty off the "
                       "map")
        return {"ok": True, "action": "task:drain_flood",
                "reason": reason, "detail": reason,
                "evidence": {"boxes": [list(b) for b in boxes],
                             "water_before": before,
                             "water_after": after,
                             "sump": sump},
                "took_ms": took_ms}

    def _verify_task_postcondition(self, name: str,
                                   kwargs: dict[str, Any],
                                   state_before: dict[str, Any]
                                   ) -> Optional[Any]:
        """Verify a completed task's claimed effect (R2-2).

        Collects a fresh PAUSED state right after the task and
        checks the effect against the task's start state. Returns
        the Verdict, or None when verification could not run (read
        refused, malformed input) — the caller treats None as
        unverifiable, never as a failure.
        """
        try:
            from . import observe
            from .postcondition import verify as verify_postcondition
            from .read_safety import paused_read
            with self.lock:
                state_after = paused_read(
                    self.client,
                    lambda: observe.collect(self.client))
            return verify_postcondition(name, kwargs,
                                        state_before, state_after)
        except Exception:  # noqa: BLE001 - verification is advisory;
            # a failed check must not turn a good task bad, and a
            # refused read means the effect is simply unverifiable.
            return None

    def run_task(self, name: str, wait: float = 120.0,
                 count: int = 1, _depth: int = 0,
                 **kwargs: Any) -> dict[str, Any]:
        """Run a composed task (PROTOCOL.md §4.3): queue the work,
        then wait (bounded) for the queued job to leave the job list
        — disappearance means it was worked (or cancelled, which the
        newest report reveals). Returns an action envelope.

        A spec with "steps" (a recipe, R3-P0-4) runs its steps in
        order instead: each step is a sub-task, a raw action, or a
        state check, each verified, and a failed step stops the
        recipe with a diagnosis naming the step. A spec without
        steps takes the legacy single-action path below
        (:meth:`_run_single_task`), unchanged in behavior.
        ``count`` is ignored for recipes (a recipe runs once).
        ``_depth`` is the recipe-nesting guard (private): a recipe
        deeper than _MAX_RECIPE_DEPTH fails naming the nesting,
        never recurses forever.

        The envelope carries "reason" (the human-readable outcome,
        the standard field every action envelope and the driver read)
        alongside "detail" (kept for backward compatibility — the
        HTTP API returns this dict verbatim and existing readers
        take the message from "detail"). A failed task MUST name
        its reason: the mock runs of 2026-11-27 drove task:brew
        three times and the run log recorded reason "None", because
        these returns had no "reason" key at all.

        The daemon's existing LP-17 resolver is installed for the
        whole task (``actions.popup_resolver``): a wait blocked by a
        fresh announcement popup now captures/dismisses that popup
        and proceeds, instead of failing the task on the frozen
        game-tick age. The resolver records the announcement text
        before Enter; no second dismiss mechanism is introduced.
        """
        started = time.monotonic()
        spec = TASK_DEFS.get(name)
        if spec is None:
            return {"ok": False, "action": f"task:{name}",
                    "reason": f"unknown task {name!r}",
                    "detail": f"unknown task {name!r}",
                    "evidence": None,
                    "took_ms": 0}
        if self.client is None:
            return {"ok": False, "action": f"task:{name}",
                    "reason": "daemon has no DFHack client",
                    "detail": "daemon has no DFHack client",
                    "evidence": None,
                    "took_ms": 0}
        steps = spec.get("steps")
        # The pause guard stands down while a task runs (see
        # _pause_guard): a running task is the driver, and its
        # dig bursts unpause the game by design. The counter
        # (not a flag) survives recipe nesting — a sub-task's
        # run_task must not clear the outer task's cover.
        with self.lock:
            self._task_depth += 1
        with popup_resolver(self._resolve_announcement_popup), \
                pause_owner("task"), pause_rpc_lock(self.lock):
            try:
                if steps is not None:
                    if _depth > _MAX_RECIPE_DEPTH:
                        msg = (f"recipe {name!r} nests deeper than "
                               f"{_MAX_RECIPE_DEPTH} levels")
                        return {"ok": False, "action": f"task:{name}",
                                "reason": msg, "detail": msg,
                                "evidence": None,
                                "took_ms": round(
                                    (time.monotonic() - started) * 1000)}
                    if not isinstance(steps, list) or not steps:
                        msg = f"task {name!r} has no steps"
                        return {"ok": False, "action": f"task:{name}",
                                "reason": msg, "detail": msg,
                                "evidence": None, "took_ms": 0}
                    return self._run_steps(name, steps, started, wait,
                                           kwargs, _depth)
                return self._run_single_task(name, spec, started, wait,
                                             count, kwargs)
            finally:
                with self.lock:
                    self._task_depth -= 1

    def _run_steps(self, name: str, steps: list[Any],
                   started: float, wait: float,
                   recipe_kwargs: dict[str, Any],
                   depth: int) -> dict[str, Any]:
        """Run a recipe's steps in order (R3-P0-4). Each step is
        verified by its own end effect (a sub-task's run, an
        action's read-back, or an explicit state check). A failed
        step stops the recipe at once: the later steps never run,
        and the envelope names the failed step, why it failed, and
        the fix. Returns an action envelope with the per-step
        outcomes as evidence."""
        outcomes: list[dict[str, Any]] = []
        for i, step in enumerate(steps, 1):
            label = _step_label(step)
            res = self._run_step(step, started, wait, recipe_kwargs,
                                 depth)
            outcomes.append({"step": i, "label": label,
                             "ok": bool(res.get("ok")),
                             "reason": str(res.get("reason") or "")})
            if not res.get("ok"):
                msg = (f"step {i}/{len(steps)} ({label}) failed: "
                       f"{res.get('reason')}")
                out: dict[str, Any] = {
                    "ok": False, "action": f"task:{name}",
                    "reason": msg, "detail": msg,
                    "evidence": {"failed_step": i, "steps": outcomes},
                    "took_ms": round((time.monotonic() - started)
                                     * 1000)}
                if res.get("fix"):
                    out["fix"] = res["fix"]
                return out
        reason = (f"recipe {name}: " + "; ".join(
            f"step {o['step']} ({o['label']}): {o['reason']}"
            for o in outcomes))
        return {"ok": True, "action": f"task:{name}",
                "reason": reason, "detail": reason,
                "evidence": {"steps": outcomes},
                "took_ms": round((time.monotonic() - started) * 1000)}

    def _run_step(self, step: Any, started: float, wait: float,
                  recipe_kwargs: dict[str, Any],
                  depth: int) -> dict[str, Any]:
        """Run one recipe step. Exactly one of "task", "action" or
        "verify" must be present; anything else fails naming the
        step, never silently passes or runs the wrong thing.
        Step kwargs support "$param" placeholders resolved from
        the recipe call's kwargs (a missing parameter fails the
        step naming it)."""
        took = lambda: round((time.monotonic() - started) * 1000)
        if not isinstance(step, dict):
            msg = "malformed step (not an object)"
            return {"ok": False, "action": "step",
                    "reason": msg, "detail": msg,
                    "evidence": None, "took_ms": took()}
        kinds = [k for k in ("task", "action", "verify")
                 if step.get(k) is not None]
        if len(kinds) != 1:
            msg = ("malformed step: needs exactly one of "
                   "task/action/verify")
            return {"ok": False, "action": "step",
                    "reason": msg, "detail": msg,
                    "evidence": None, "took_ms": took()}
        kind = kinds[0]
        raw_kwargs = step.get("kwargs")
        if raw_kwargs is None:
            raw_kwargs = {}
        resolved, missing = _resolve_kwargs(raw_kwargs, recipe_kwargs)
        if missing is not None:
            msg = (f"step needs recipe parameter ${missing}, "
                   "which the caller did not pass")
            return {"ok": False, "action": "step",
                    "reason": msg, "detail": msg,
                    "evidence": None, "took_ms": took()}
        if kind == "task":
            task_name = step.get("task")
            if not isinstance(task_name, str) or not task_name:
                msg = "task step needs a task name string"
                return {"ok": False, "action": "step",
                        "reason": msg, "detail": msg,
                        "evidence": None, "took_ms": took()}
            return self.run_task(task_name, wait=wait,
                                 _depth=depth + 1, **resolved)
        if kind == "action":
            action_name = step.get("action")
            if not isinstance(action_name, str) or not action_name:
                msg = "action step needs an action name string"
                return {"ok": False, "action": "step",
                        "reason": msg, "detail": msg,
                        "evidence": None, "took_ms": took()}
            try:
                with self.lock:
                    from .read_safety import ReadRefused, paused_read
                    state = paused_read(
                        self.client,
                        lambda: observe.collect(self.client))
            except ReadRefused as exc:
                msg = f"read refused: {exc}"
                return {"ok": False, "action": action_name,
                        "reason": msg, "detail": msg,
                        "evidence": None, "took_ms": took()}
            try:
                # Placement-aware steps get the daemon's
                # verified-site cache + walkable origin + the
                # blocked-sites / picked-out memories, like the
                # planner tick and the HTTP route: a recipe step
                # that builds on a blocked site substitutes the
                # verified alternative instead of failing again,
                # and a step that gathers a picked-out area
                # fails fast.
                _cache = self._placement_cache
                _from = _cache.get("from") if _cache else None
                result = act(self.client, action_name, state=state,
                             placement=_cache,
                             from_pos=tuple(_from) if _from else None,
                             blocked=self._blocked_sites,
                             picked_out=self._picked_out_areas,
                             **resolved)
            except ValueError as exc:
                msg = str(exc)
                return {"ok": False, "action": action_name,
                        "reason": msg, "detail": msg,
                        "evidence": None, "took_ms": took()}
            return result.to_dict()
        # kind == "verify": a state check with no side effect.
        pred = step.get("verify")
        if not isinstance(pred, str) or not pred:
            msg = "verify step needs a predicate name string"
            return {"ok": False, "action": "step",
                    "reason": msg, "detail": msg,
                    "evidence": None, "took_ms": took()}
        try:
            with self.lock:
                from .read_safety import ReadRefused, paused_read
                state = paused_read(
                    self.client,
                    lambda: observe.collect(self.client))
        except ReadRefused as exc:
            msg = f"read refused: {exc}"
            return {"ok": False, "action": f"verify:{pred}",
                    "reason": msg, "detail": msg,
                    "evidence": None, "took_ms": took()}
        ok, reason, fix = _verify_predicate(pred, step, state)
        out: dict[str, Any] = {
            "ok": ok, "action": f"verify:{pred}",
            "reason": reason, "detail": reason,
            "evidence": None, "took_ms": took()}
        if fix:
            out["fix"] = fix
        return out

    def _run_cook_task(self, name: str, state: dict[str, Any],
                       started: float, wait: float, count: int,
                       kwargs: dict[str, Any]) -> dict[str, Any]:
        """The manager-order cook path for task:cook.

        Creates a PrepareMeal manager order (amount ``count``) and
        waits — bounded, burst pattern — for the meals to land.
        A manager-order meal consumes ONE raw food stack (live
        2026-12-04, scratch fort: six meals, one raw stack each,
        meal stack size = the consumed stack's size), so the
        material check is 1 raw food stack per meal, counting
        stacks already held by queued PrepareMeal jobs and
        pending PrepareMeal orders. It reads raw_food_stacks,
        NOT food_stacks — food_stacks counts prepared meals too,
        so a fort on 6 meals and 1 raw stack would read as 7
        cookable and over-order (a collect predating the key
        falls back to food_stacks, the old number). Verification
        is FOOD stacks in stock (postcondition task:cook), not
        food_units — the unit total is flat across real cooking.
        The order is only worked with an appointed manager WITH
        an office — the dispatch branch fail-fasts on no manager,
        and this task ensures the office (ensure_manager_office)
        before creating the order, because an order with no
        office sits unvalidated on forts with 20+ dwarves (same
        manager-order mechanism as smelt, live 2026-12-04).

        The wait ends when the meals are in stock or the order is
        done (gone, or amount_left 0). A meal cooked and then
        eaten before the final read still counts: the wait records
        the peak FOOD stacks it observed, and the peak overrides
        a postcondition fail that only says the meals are gone
        now. A cancellation (reports naming Prepare Meal after
        the task started) fails, like the generic path.
        """
        from . import materials as _materials_mod
        from .actions import _wait_for_paused, wait_bound_text

        stocks = state.get("stocks") or {}
        # Cookable first (2026-12-12): raw_food_stacks counts
        # process-only/rotten plants (live Zokunthob raw 1 =
        # inedible RYE); orders created against it pend forever
        # (amount_left 12 held against raw 1, cook blocked at
        # "-11 free"). Fallbacks keep old collects working.
        stacks = stocks.get("cookable_stacks")
        if not isinstance(stacks, int) or isinstance(stacks, bool):
            stacks = stocks.get("raw_food_stacks")
        if not isinstance(stacks, int) or isinstance(stacks, bool):
            stacks = stocks.get("food_stacks")
        if not isinstance(stacks, int) or isinstance(stacks, bool):
            msg = ("cannot cook: food stocks unreadable "
                   "(no raw_food_stacks or food_stacks in state)")
            return {"ok": False, "action": f"task:{name}",
                    "reason": msg, "detail": msg, "evidence": None,
                    "took_ms": round((time.monotonic() - started)
                                     * 1000)}
        held = (_materials_mod.queued_count(
                    state.get("jobs"), 115, None)
                + _pending_prepare_meal_orders(state))
        available = stacks - held
        if available < count:
            msg = (f"cannot cook: need {count} cookable food "
                   f"stack(s), have {available} free of {stacks} "
                   f"({held} held by queued meals)")
            return {"ok": False, "action": f"task:{name}",
                    "reason": msg, "detail": msg,
                    "fix": ("Fix: gather edible plants first "
                            "(designate_gather / task:gather), "
                            "then retry the cook."),
                    "evidence": None,
                    "took_ms": round((time.monotonic() - started)
                                     * 1000)}
        office = act(self.client, "ensure_manager_office")
        if not office.ok:
            msg = (f"cannot cook: the manager has no office — "
                   f"{office.reason}")
            return {"ok": False, "action": f"task:{name}",
                    "reason": msg, "detail": msg,
                    "fix": office.fix,
                    "evidence": None,
                    "took_ms": round((time.monotonic() - started)
                                     * 1000)}
        before_food = _food_stacks(state)
        if before_food is None:
            before_food = 0
        result = act(self.client, "manager_order_create",
                     job_type="PrepareMeal", amount=count)
        if not result.ok:
            return {**result.to_dict(), "action": f"task:{name}"}
        order_id = (result.detail or {}).get("order_id")
        peak = [before_food]

        def _order_done() -> bool:
            cur = observe.collect(self.client,
                                  sections=("jobs", "items"))
            food = _food_stacks(cur)
            if food is not None:
                peak[0] = max(peak[0], food)
                if food >= before_food + count:
                    return True
            orders = (cur.get("jobs") or {}).get("manager_orders") or []
            mine = [o for o in orders
                    if isinstance(o, dict)
                    and o.get("id") == order_id]
            if not mine:
                return True
            return all((o.get("amount_left") or 0) == 0 for o in mine)

        finished = _wait_for_paused(self.client, _order_done, wait)
        took_ms = round((time.monotonic() - started) * 1000)
        if not finished:
            msg = (f"manager order #{order_id} for PrepareMeal "
                   f"x{count} did not finish within {wait_bound_text(wait)} "
                   f"(FOOD stacks {before_food} -> {peak[0]}, "
                   f"order still pending)")
            return {"ok": False, "action": f"task:{name}",
                    "reason": msg, "detail": msg,
                    "evidence": {"order_id": order_id},
                    "took_ms": took_ms}
        try:
            cur = observe.collect(self.client, sections=("reports",))
            reports = (cur.get("reports") or {}).get("reports") or []
            start_tick = (state.get("status") or {}).get("year_tick")
            for rep in reports:
                text = str(rep.get("text") or "")
                lowered = text.lower()
                if "cancel" not in lowered:
                    continue
                if "prepare" not in lowered and "meal" not in lowered:
                    continue
                if start_tick is not None and rep.get("time") is not None \
                        and rep["time"] <= start_tick:
                    continue
                msg = (f"the PrepareMeal order was cancelled: {text}")
                return {"ok": False, "action": f"task:{name}",
                        "reason": msg, "detail": msg,
                        "evidence": {"order_id": order_id},
                        "took_ms": took_ms}
        except Exception:  # noqa: BLE001 - a failed report read must
            # not turn completed meals into a failure; the order
            # finished, so report it as completed.
            pass
        verdict = self._verify_task_postcondition(
            f"task:{name}",
            {"count": count, "order_id": order_id, **kwargs}, state)
        if verdict is not None and verdict.outcome == "fail":
            if peak[0] >= before_food + count:
                # The meals landed (the wait saw them) and were
                # eaten before the final read: the cook happened,
                # the postcondition only says the meals are gone
                # now. Pass, naming both facts.
                return {"ok": True, "action": f"task:{name}",
                        "reason": (
                            f"cook x{count} completed via manager "
                            f"order #{order_id} (FOOD stacks peaked "
                            f"at {peak[0]} during the run, then "
                            f"eaten before the final read)"),
                        "detail": (
                            f"cook x{count} completed via manager "
                            f"order #{order_id}"),
                        "evidence": {"order_id": order_id},
                        "took_ms": took_ms}
            msg = (f"task {name} reported success but the effect "
                   f"is absent: {verdict.reason}")
            self.journal.log_event("postcondition_failed", msg)
            return {"ok": False, "action": f"task:{name}",
                    "reason": msg, "detail": msg,
                    "evidence": {"order_id": order_id},
                    "took_ms": took_ms}
        return {"ok": True, "action": f"task:{name}",
                "reason": (f"cook x{count} completed via manager "
                           f"order #{order_id} (FOOD stacks "
                           f"{before_food} -> {peak[0]})"),
                "detail": (f"cook x{count} completed via manager "
                           f"order #{order_id}"),
                "evidence": {"order_id": order_id},
                "took_ms": took_ms}

    def _run_smelt_task(self, name: str, state: dict[str, Any],
                        started: float, wait: float, count: int,
                        kwargs: dict[str, Any]) -> dict[str, Any]:
        """The manager-order smelt path for task:smelt_ore.

        Creates a MATERIAL-SPECIFIC SmeltOre manager order
        (amount ``count``, ore named by ``ore_token``) and waits —
        bounded, burst pattern — for the bars to land. One ore
        boulder burns one fuel and yields FOUR bars of its metal
        (live 2026-12-04, scratch fort: 1 native-gold boulder +
        1 charcoal -> 4 gold bars, "Smelt native gold Ore (1)
        has been completed"), so the material check is 1 boulder
        + 1 fuel per smelt, counting boulders/fuel already held by
        queued SmeltOre jobs and pending SmeltOre orders. The
        order is only worked with an appointed manager WITH an
        office — the dispatch branch fail-fasts on no manager,
        and this task ensures the office (ensure_manager_office)
        before creating the order, because an order with no
        office sits unvalidated on forts with 20+ dwarves (live
        2026-12-04: SmeltOre + MakeCharcoal orders sat 13+ game
        days until the office was assigned, then dispatched
        within ~30 s). ``ore_token`` and ``product`` are both
        required kwargs, and the product is cross-checked against
        industries.smelt_product — a mismatch fails before any
        ore is burned, because the wrong product name would make
        the postcondition unprovable.

        The wait ends when the bars are in stock or the order is
        done (gone, or amount_left 0). Bars smelted and then
        consumed before the final read still count: the wait
        records the peak BAR units it observed, and the peak
        overrides a postcondition fail that only says the bars
        are gone now (the cook shape). A cancellation (reports
        naming Smelt after the task started) fails, like the
        generic path.
        """
        from . import materials as _materials_mod
        from .actions import _wait_for_paused, wait_bound_text
        from .industries import (fuel_have_need as _ind_fuel,
                                 ore_on_hand as _ind_ore,
                                 smelt_product as _ind_smelt)

        ore_token = kwargs.get("ore_token")
        product = kwargs.get("product")
        if not isinstance(ore_token, str) or not ore_token:
            msg = ("cannot smelt: ore_token is required — a "
                   "SmeltOre order with no ore named dispatches as "
                   "\"Smelt unknown material Ore\" and produces no "
                   "bar (live 2026-12-04)")
            return {**_task_fail(name, started, msg)}
        if not isinstance(product, str) or not product:
            msg = ("cannot smelt: product is required — the "
                   "postcondition needs the bar the ore yields "
                   f"({ore_token}) to verify against")
            return {**_task_fail(name, started, msg)}
        expected = _ind_smelt(ore_token)
        if expected is None or expected.get("product") != product:
            msg = (f"cannot smelt: {ore_token} does not smelt to "
                   f"{product} "
                   f"({expected.get('product') if expected else 'no known product'}) — refusing to burn ore on a "
                   f"mismatched product")
            return {**_task_fail(name, started, msg)}
        stocks = state.get("stocks") or {}
        ore = _ind_ore(stocks)
        have_ore = (ore.get("ore") or {}).get(ore_token)
        if not isinstance(have_ore, int) or isinstance(have_ore, bool):
            msg = (f"cannot smelt: {ore_token} ore unreadable "
                   f"({ore.get('reason') or 'no BOULDER row'})")
            return {**_task_fail(name, started, msg)}
        jobs_list = (state.get("jobs") or {}).get("list") or []
        fuel = _ind_fuel(stocks, jobs_list)
        have_fuel = fuel.get("have")
        if not isinstance(have_fuel, int) or isinstance(have_fuel, bool):
            msg = ("cannot smelt: fuel unreadable "
                   f"({fuel.get('reason') or 'no fuel row'})")
            return {**_task_fail(name, started, msg)}
        held = (_materials_mod.queued_count(
                    state.get("jobs"), 90, None)
                + _pending_smelt_orders(state))
        free_ore = have_ore - held
        free_fuel = have_fuel - held
        if free_ore < count or free_fuel < count:
            msg = (f"cannot smelt: need {count} {ore_token} "
                   f"boulder(s) + {count} fuel, have {free_ore} "
                   f"free boulder(s) of {have_ore} and {free_fuel} "
                   f"free fuel of {have_fuel} ({held} held by "
                   f"queued smelts)")
            return {**_task_fail(name, started, msg,
                                 fix=("Fix: mine more " + ore_token +
                                      " ore or make more charcoal "
                                      "first, then retry the smelt."))}
        office = act(self.client, "ensure_manager_office")
        if not office.ok:
            msg = (f"cannot smelt: the manager has no office — "
                   f"{office.reason}")
            return {**_task_fail(name, started, msg,
                                 fix=office.fix)}
        before_bars = _bar_units(state, product)
        if before_bars is None:
            before_bars = 0
        result = act(self.client, "manager_order_create",
                     job_type="SmeltOre", amount=count,
                     ore_token=ore_token)
        if not result.ok:
            return {**result.to_dict(), "action": f"task:{name}"}
        order_id = (result.detail or {}).get("order_id")
        peak = [before_bars]

        def _order_done() -> bool:
            cur = observe.collect(self.client,
                                  sections=("jobs", "stocks"))
            bars = _bar_units(cur, product)
            if bars is not None:
                peak[0] = max(peak[0], bars)
                if bars >= before_bars + count * 4:
                    return True
            orders = (cur.get("jobs") or {}).get("manager_orders") or []
            mine = [o for o in orders
                    if isinstance(o, dict)
                    and o.get("id") == order_id]
            if not mine:
                return True
            return all((o.get("amount_left") or 0) == 0 for o in mine)

        finished = _wait_for_paused(self.client, _order_done, wait)
        took_ms = round((time.monotonic() - started) * 1000)
        if not finished:
            msg = (f"manager order #{order_id} for SmeltOre "
                   f"x{count} ({ore_token}) did not finish within "
                   f"{wait_bound_text(wait)} ({product} bars {before_bars} -> "
                   f"{peak[0]}, order still pending)")
            return {**_task_fail(name, started, msg,
                                 evidence={"order_id": order_id},
                                 took_ms=took_ms)}
        try:
            cur = observe.collect(self.client, sections=("reports",))
            reports = (cur.get("reports") or {}).get("reports") or []
            start_tick = (state.get("status") or {}).get("year_tick")
            for rep in reports:
                text = str(rep.get("text") or "")
                lowered = text.lower()
                if "cancel" not in lowered:
                    continue
                if "smelt" not in lowered:
                    continue
                if start_tick is not None and rep.get("time") is not None \
                        and rep["time"] <= start_tick:
                    continue
                msg = (f"the SmeltOre order was cancelled: {text}")
                return {**_task_fail(name, started, msg,
                                     evidence={"order_id": order_id},
                                     took_ms=took_ms)}
        except Exception:  # noqa: BLE001 - a failed report read must
            # not turn completed smelts into a failure; the order
            # finished, so report it as completed.
            pass
        verdict = self._verify_task_postcondition(
            f"task:{name}",
            {"count": count, "order_id": order_id, **kwargs}, state)
        if verdict is not None and verdict.outcome == "fail":
            if peak[0] >= before_bars + count * 4:
                # The bars landed (the wait saw them) and were
                # consumed before the final read: the smelt
                # happened, the postcondition only says the bars
                # are gone now. Pass, naming both facts.
                return {"ok": True, "action": f"task:{name}",
                        "reason": (
                            f"smelt x{count} {ore_token} completed "
                            f"via manager order #{order_id} "
                            f"({product} bars peaked at {peak[0]} "
                            f"during the run, then consumed before "
                            f"the final read)"),
                        "detail": (
                            f"smelt x{count} {ore_token} completed "
                            f"via manager order #{order_id}"),
                        "evidence": {"order_id": order_id},
                        "took_ms": took_ms}
            msg = (f"task {name} reported success but the effect "
                   f"is absent: {verdict.reason}")
            self.journal.log_event("postcondition_failed", msg)
            return {**_task_fail(name, started, msg,
                                 evidence={"order_id": order_id},
                                 took_ms=took_ms)}
        return {"ok": True, "action": f"task:{name}",
                "reason": (f"smelt x{count} {ore_token} completed "
                           f"via manager order #{order_id} "
                           f"({product} bars {before_bars} -> "
                           f"{peak[0]})"),
                "detail": (f"smelt x{count} {ore_token} completed "
                           f"via manager order #{order_id}"),
                "evidence": {"order_id": order_id},
                "took_ms": took_ms}

    def _run_make_weapon_task(self, name: str, state: dict[str, Any],
                              started: float, wait: float, count: int,
                              kwargs: dict[str, Any]) -> dict[str, Any]:
        """The manager-order make_weapon path for task:make_weapon.

        Creates a NAMED MakeWeapon manager order (amount ``count``,
        bar metal named by ``mat_token``, weapon named by
        ``item_subtype``) and waits — bounded, burst pattern — for
        the weapon(s) to land. One bar burns one fuel and yields
        ONE weapon (live 2026-12-04, scratch fort: 1 gold bar + 1
        charcoal -> 1 gold short sword, job #266, ~25 s), so the
        material check is 1 bar + 1 fuel per weapon, counting bars
        and fuel already held by queued MakeWeapon jobs and pending
        MakeWeapon orders. The order is only worked with an
        appointed manager WITH an office — the dispatch branch
        fail-fasts on no manager, and this task ensures the office
        (ensure_manager_office) before creating the order, because
        an order with no office sits unvalidated on forts with 20+
        dwarves (live 2026-12-04: SmeltOre + MakeCharcoal orders
        sat 13+ game days until the office was assigned, then
        dispatched within ~30 s). ``mat_token``, ``product`` and
        ``item_subtype`` are all required kwargs: the bar metal
        (e.g. "GOLD"), the weapon material (the same metal, for
        the postcondition), and the weapon itself (e.g. 3 = short
        sword — resolved live, never guessed). A MakeWeapon order
        with no weapon named is refused by manager_order_create,
        and this task fail-fasts on a missing item_subtype before
        any bar is burned. The bar metal resolves through
        ore_index.lua (any inorganic id: GOLD -> 1, the gold bar's
        own mat_index, live 2026-12-04). A forge labor must be on
        some dwarf before the job is claimed — the planner's forge
        rule owns that gate; this task does not change the planner.

        The wait ends when the weapons are in stock or the order
        is done (gone, or amount_left 0). Weapons forged and then
        picked up before the final read still count: the wait
        records the peak WEAPON units it observed, and the peak
        overrides a postcondition fail that only says the weapon
        is gone now (the cook shape). A cancellation (reports
        naming Make Weapon after the task started) fails, like the
        generic path.
        """
        from . import materials as _materials_mod
        from .actions import _wait_for_paused, wait_bound_text
        from .industries import fuel_have_need as _ind_fuel

        mat_token = kwargs.get("mat_token")
        product = kwargs.get("product")
        item_subtype = kwargs.get("item_subtype")
        item_type = kwargs.get("item_type") or "WEAPON"
        if not isinstance(mat_token, str) or not mat_token:
            msg = ("cannot forge a weapon: mat_token is required — "
                   "the bar metal (e.g. 'GOLD'); a MakeWeapon order "
                   "with no metal named cannot name its bar")
            return {**_task_fail(name, started, msg)}
        if not isinstance(product, str) or not product:
            msg = ("cannot forge a weapon: product is required — "
                   "the weapon material (e.g. 'GOLD'); the "
                   "postcondition needs it to verify against")
            return {**_task_fail(name, started, msg)}
        if (not isinstance(item_subtype, int)
                or isinstance(item_subtype, bool)
                or item_subtype < 0):
            msg = ("cannot forge a weapon: item_subtype is required "
                   "— the weapon to forge (e.g. 3 = short sword); "
                   "a MakeWeapon order with no weapon named is "
                   "refused (live 2026-12-04)")
            return {**_task_fail(name, started, msg)}
        stocks = state.get("stocks") or {}
        bars = _bar_units(state, mat_token)
        if bars is None:
            msg = (f"cannot forge a weapon: {mat_token} bars "
                   f"unreadable (no stocks section)")
            return {**_task_fail(name, started, msg)}
        jobs_list = (state.get("jobs") or {}).get("list") or []
        fuel = _ind_fuel(stocks, jobs_list)
        have_fuel = fuel.get("have")
        if not isinstance(have_fuel, int) or isinstance(have_fuel, bool):
            msg = ("cannot forge a weapon: fuel unreadable "
                   f"({fuel.get('reason') or 'no fuel row'})")
            return {**_task_fail(name, started, msg)}
        held = (_materials_mod.queued_count(
                    state.get("jobs"), 97, None)
                + _pending_weapon_orders(state))
        free_bars = bars - held
        free_fuel = have_fuel - held
        if free_bars < count or free_fuel < count:
            msg = (f"cannot forge a weapon: need {count} {mat_token} "
                   f"bar(s) + {count} fuel, have {free_bars} free "
                   f"bar(s) of {bars} and {free_fuel} free fuel of "
                   f"{have_fuel} ({held} held by queued weapons)")
            return {**_task_fail(name, started, msg,
                                 fix=("Fix: smelt more " + mat_token +
                                      " bars or make more charcoal "
                                      "first, then retry the forge."))}
        office = act(self.client, "ensure_manager_office")
        if not office.ok:
            msg = (f"cannot forge a weapon: the manager has no "
                   f"office — {office.reason}")
            return {**_task_fail(name, started, msg,
                                 fix=office.fix)}
        before_weapons = _weapon_units(state, product)
        if before_weapons is None:
            before_weapons = 0
        result = act(self.client, "manager_order_create",
                     job_type="MakeWeapon", amount=count,
                     ore_token=mat_token, item_type=item_type,
                     item_subtype=item_subtype)
        if not result.ok:
            return {**result.to_dict(), "action": f"task:{name}"}
        order_id = (result.detail or {}).get("order_id")
        peak = [before_weapons]

        def _order_done() -> bool:
            cur = observe.collect(self.client,
                                  sections=("jobs", "stocks"))
            weapons = _weapon_units(cur, product)
            if weapons is not None:
                peak[0] = max(peak[0], weapons)
                if weapons >= before_weapons + count:
                    return True
            orders = (cur.get("jobs") or {}).get("manager_orders") or []
            mine = [o for o in orders
                    if isinstance(o, dict)
                    and o.get("id") == order_id]
            if not mine:
                return True
            return all((o.get("amount_left") or 0) == 0 for o in mine)

        finished = _wait_for_paused(self.client, _order_done, wait)
        took_ms = round((time.monotonic() - started) * 1000)
        if not finished:
            msg = (f"manager order #{order_id} for MakeWeapon "
                   f"x{count} ({mat_token}, subtype "
                   f"{item_subtype}) did not finish within "
                   f"{wait_bound_text(wait)} ({product} weapons {before_weapons} -> "
                   f"{peak[0]}, order still pending)")
            return {**_task_fail(name, started, msg,
                                 evidence={"order_id": order_id},
                                 took_ms=took_ms)}
        try:
            cur = observe.collect(self.client, sections=("reports",))
            reports = (cur.get("reports") or {}).get("reports") or []
            start_tick = (state.get("status") or {}).get("year_tick")
            for rep in reports:
                text = str(rep.get("text") or "")
                lowered = text.lower()
                if "cancel" not in lowered:
                    continue
                if "weapon" not in lowered:
                    continue
                if start_tick is not None and rep.get("time") is not None \
                        and rep["time"] <= start_tick:
                    continue
                msg = (f"the MakeWeapon order was cancelled: {text}")
                return {**_task_fail(name, started, msg,
                                     evidence={"order_id": order_id},
                                     took_ms=took_ms)}
        except Exception:  # noqa: BLE001 - a failed report read must
            # not turn completed weapons into a failure; the order
            # finished, so report it as completed.
            pass
        verdict = self._verify_task_postcondition(
            f"task:{name}",
            {"count": count, "order_id": order_id, **kwargs}, state)
        if verdict is not None and verdict.outcome == "fail":
            if peak[0] >= before_weapons + count:
                # The weapon landed (the wait saw it) and was
                # picked up before the final read: the forge
                # happened, the postcondition only says the weapon
                # is gone now. Pass, naming both facts.
                return {"ok": True, "action": f"task:{name}",
                        "reason": (
                            f"forge x{count} {mat_token} weapon "
                            f"(subtype {item_subtype}) completed "
                            f"via manager order #{order_id} "
                            f"({product} weapons peaked at {peak[0]} "
                            f"during the run, then picked up before "
                            f"the final read)"),
                        "detail": (
                            f"forge x{count} {mat_token} weapon "
                            f"via manager order #{order_id}"),
                        "evidence": {"order_id": order_id},
                        "took_ms": took_ms}
            msg = (f"task {name} reported success but the effect "
                   f"is absent: {verdict.reason}")
            self.journal.log_event("postcondition_failed", msg)
            return {**_task_fail(name, started, msg,
                                 evidence={"order_id": order_id},
                                 took_ms=took_ms)}
        return {"ok": True, "action": f"task:{name}",
                "reason": (f"forge x{count} {mat_token} weapon "
                           f"(subtype {item_subtype}) completed via "
                           f"manager order #{order_id} "
                           f"({product} weapons {before_weapons} -> "
                           f"{peak[0]})"),
                "detail": (f"forge x{count} {mat_token} weapon "
                           f"via manager order #{order_id}"),
                "evidence": {"order_id": order_id},
                "took_ms": took_ms}

    def _run_single_task(self, name: str, spec: dict[str, Any],
                         started: float, wait: float, count: int,
                         kwargs: dict[str, Any]) -> dict[str, Any]:
        """The legacy single-action task path (PROTOCOL.md §4.3):
        read state, run the one action (or the gather/farm special
        case), wait for the job to leave the list, check for a
        cancellation. Unchanged in behavior — the steps form above
        dispatches here for specs without "steps"."""
        # Read safety (world-model design §8): pause (verified)
        # before the initial collect; a refused read fails the task
        # (outcome unknown), never reads while running.
        with self.lock:
            from .read_safety import ReadRefused, paused_read
            try:
                state = paused_read(
                    self.client,
                    lambda: observe.collect(self.client))
            except ReadRefused as exc:
                return {"ok": False, "action": f"task:{name}",
                        "reason": f"read refused: {exc}",
                        "detail": f"read refused: {exc}",
                        "evidence": None,
                        "took_ms": round((time.monotonic() - started)
                                         * 1000)}
        if name == "gather":
            # The gather box is the planner's derived box
            # (_derive_gather_box: richest unmarked edible+
            # brewable cluster, dead/jobbed shrubs excluded,
            # every ground level probed) — never the first
            # shrub in probe order. The old task path anchored
            # on shrubs[0] (live Zokunthob: box [60,38,55,
            # 70,48,55], 8 marked / 4 jobs, repeatedly, while
            # the verified box held 18-24 jobs and 643 edible
            # cabbage/leek shrubs stood ungathered) and ignored
            # the probe's dead/marked/brewable flags entirely.
            # The derivation is the single box definition; the
            # task and the planner can no longer disagree.
            box = self._derive_gather_box(state)
            if box is None:
                msg = ("no unmarked edible or brewable shrubs "
                       "on the surface — nothing to gather")
                return {"ok": False, "action": f"task:{name}",
                        "reason": msg, "detail": msg,
                        "fix": ("Fix: plant a farm plot (action "
                                "build_farm_plot, underground "
                                "for plump helmets), fish, or "
                                "butcher livestock instead of "
                                "gathering."),
                        "evidence": None,
                        "took_ms": round(
                            (time.monotonic() - started) * 1000)}
            result = act(self.client, "designate_gather",
                         box=tuple(box),
                         picked_out=self._picked_out_areas)
            return {**result.to_dict(), "action": f"task:{name}",
                    "box": list(box)}
        if name == "farm":
            # Self-contained: find a built farm plot, pick a crop
            # for its light/biome/season, set it (the action
            # verifies every precondition before writing), then wait
            # (bounded) for PlantSeeds jobs to appear and finish.
            # The caller may pass building_id / plant / season to
            # override the choice; the action still enforces the
            # rules, so a wrong override is refused, not planted.
            return self._run_farm_task(state, started, wait,
                                       kwargs)
        if name == "drain_flood":
            # R2-14: self-contained like farm — drain the daemon's
            # current detected flood (see _run_drain_flood_task).
            # The cached detection + plan come from the last
            # planner tick, so a run with no flood refuses instead
            # of digging a guessed tunnel.
            return self._run_drain_flood_task(state, started, wait,
                                              kwargs)
        need = spec["need"]
        subtype = {"still": "Still", "kitchen": "Kitchen",
                   "carpenter": "Carpenters",
                   "mason": "Masons", "mechanic": "Mechanics",
                   "loom": "Loom", "clothier": "Clothiers",
                   "woodfurnace": "WoodFurnace",
                   # Smelter is a Furnace, not a Workshop —
                   # _find_workshop matches both (R2-20), so the
                   # smelt task's need lookup finds it here and
                   # the smelt branch below runs after it.
                   "smelter": "Smelter",
                   # Forge is a Workshop (MetalsmithsForge) — the
                   # make_weapon task's need lookup finds it here
                   # and the make_weapon branch below runs after
                   # it (live 2026-12-04: forge #12, stage 3).
                   "forge": "MetalsmithsForge"}[need]
        workshop = _find_workshop(state, subtype)
        if workshop is None:
            return {"ok": False, "action": f"task:{name}",
                    "reason": f"no {need} workshop exists",
                    "detail": f"no {need} workshop exists",
                    "evidence": None,
                    "took_ms": round((time.monotonic() - started) * 1000)}
        # The causal chain, checked before queuing (layer 2): a brew
        # needs an empty barrel AND a brewable plant, not just a
        # still. Without them the job is queued and then cancelled,
        # and the task would have reported a false success. The
        # planner checks the same conditions before deciding to
        # brew; the task re-checks them so it is self-contained.
        # The check is the shared materials table (empty barrels,
        # not total barrels — the fort had 15 barrels with only 3
        # empty, 2026-11-27), so the task, the action fail-fast and
        # the snapshot can never disagree about what brewing needs.
        if name == "brew":
            from . import materials as _materials_mod
            stocks = state.get("stocks") or {}
            buildings = state.get("buildings") or {}
            # Brews already held hold a barrel + plant each —
            # queued AND in flight (a claimed brew stays in the
            # world job list until it starts, so the queued-only
            # count missed it: run #12 queued 4 brews against 2
            # empty barrels; 2026-12-05 queued 6 more against 6
            # stacks with 6 brews in flight — and the plain sum
            # double-counts a claimed-but-not-started brew, so
            # brews_held dedupes by job id). The single
            # brews_held count every brew-availability number
            # uses — the planner, the snapshot, the fail-fast.
            already_held = _materials_mod.brews_held(state)
            shortages = _materials_mod.check_job(
                "brew", stocks, count=count, buildings=buildings,
                already_queued=already_held)
            if shortages:
                detail = "; ".join(
                    _materials_mod.format_shortage(s)
                    for s in shortages)
                msg = (f"cannot brew: material shortage "
                       f"— {detail}")
                return {"ok": False, "action": f"task:{name}",
                        "reason": msg,
                        "detail": msg,
                        "fix": f"Fix: {detail}.",
                        "evidence": None,
                        "took_ms": round((time.monotonic() - started)
                                         * 1000)}
        if name == "cook":
            # Manager-order cook (live 2026-12-04): create a
            # PrepareMeal order and wait for the meals to land.
            # The order is only worked with an appointed manager,
            # so a missing manager fails fast here instead of
            # creating an order that sits unvalidated forever —
            # the planner appoints one (ui:appoint_noble) on the
            # same tick it holds the cook. The office is ensured
            # inside the task (ensure_manager_office): on forts
            # with 20+ dwarves an order with no office sits
            # unvalidated too.
            manager = self._manager_present()
            if manager is False:
                msg = ("cannot cook: no manager appointed — "
                       "manager orders are never worked without "
                       "one (verified live); appoint a manager "
                       "first (ui:appoint_noble)")
                return {"ok": False, "action": f"task:{name}",
                        "reason": msg, "detail": msg,
                        "fix": "Fix: appoint a manager "
                               "(ui:appoint_noble), then retry "
                               "the cook.",
                        "evidence": None,
                        "took_ms": round((time.monotonic() - started)
                                         * 1000)}
            if manager is None:
                msg = ("cannot cook: could not determine whether "
                       "a manager is appointed (nobles probe "
                       "failed) — refusing to create a manager "
                       "order blind")
                return {"ok": False, "action": f"task:{name}",
                        "reason": msg, "detail": msg,
                        "evidence": None,
                        "took_ms": round((time.monotonic() - started)
                                         * 1000)}
            return self._run_cook_task(name, state, started,
                                       wait, count, kwargs)
        if name == "smelt_ore":
            # Manager-order smelt (live 2026-12-04): create a
            # material-specific SmeltOre order and wait for the
            # bars to land. The order is only worked with an
            # appointed manager, so a missing manager fails fast
            # here instead of creating an order that sits
            # unvalidated forever — the planner appoints one
            # (ui:appoint_noble) on the same tick it holds the
            # smelt. The office is ensured inside the task
            # (ensure_manager_office): on forts with 20+ dwarves
            # an order with no office sits unvalidated too.
            manager = self._manager_present()
            if manager is False:
                msg = ("cannot smelt: no manager appointed — "
                       "manager orders are never worked without "
                       "one (verified live); appoint a manager "
                       "first (ui:appoint_noble)")
                return {**_task_fail(name, started, msg,
                                     fix="Fix: appoint a manager "
                                     "(ui:appoint_noble), then retry "
                                     "the smelt.")}
            if manager is None:
                msg = ("cannot smelt: could not determine whether "
                       "a manager is appointed (nobles probe "
                       "failed) — refusing to create a manager "
                       "order blind")
                return {**_task_fail(name, started, msg)}
            return self._run_smelt_task(name, state, started,
                                        wait, count, kwargs)
        if name == "make_weapon":
            # Manager-order make_weapon (live 2026-12-04): create a
            # NAMED MakeWeapon order and wait for the weapon to
            # land. The order is only worked with an appointed
            # manager, so a missing manager fails fast here instead
            # of creating an order that sits unvalidated forever —
            # the planner appoints one (ui:appoint_noble) on the
            # same tick it holds the forge. The office is ensured
            # inside the task (ensure_manager_office): on forts
            # with 20+ dwarves an order with no office sits
            # unvalidated too. A bare order is refused by
            # manager_order_create; the runner fail-fasts on a
            # missing item_subtype before any bar is burned.
            manager = self._manager_present()
            if manager is False:
                msg = ("cannot forge a weapon: no manager appointed "
                       "— manager orders are never worked without "
                       "one (verified live); appoint a manager "
                       "first (ui:appoint_noble)")
                return {**_task_fail(name, started, msg,
                                     fix="Fix: appoint a manager "
                                     "(ui:appoint_noble), then retry "
                                     "the forge.")}
            if manager is None:
                msg = ("cannot forge a weapon: could not determine "
                       "whether a manager is appointed (nobles "
                       "probe failed) — refusing to create a "
                       "manager order blind")
                return {**_task_fail(name, started, msg)}
            return self._run_make_weapon_task(name, state, started,
                                              wait, count, kwargs)
        job_name = spec["job"]
        result = act(self.client, "queue_job",
                     building_id=workshop["id"], job=job_name, count=count)
        if not result.ok:
            return {**result.to_dict(), "action": f"task:{name}"}
        job_ids = set(result.detail.get("job_ids") or [])
        # The display names of the jobs this task queued: a
        # cancellation only fails the task when it names one of
        # these (see _task_job_names). Read live off the jobs list
        # right after queueing, while the game is still paused —
        # queue_job just verified the ids are listed.
        job_names = _task_job_names(self.client, spec, job_ids)
        # Read safety (world-model design §8): the job-completion
        # wait reads the jobs list, so it uses the burst pattern
        # (actions._wait_for_paused) — unpause briefly, pause
        # (verified), read while paused — never a 5s sleep + a read
        # while the game ticks.
        from .actions import _Fail, _wait_for_paused, wait_bound_text

        def _jobs_done() -> bool:
            cur = observe.collect(self.client, sections=("jobs",))
            live = {j.get("id") for j in
                    (cur.get("jobs") or {}).get("list") or []}
            return not (job_ids & live)

        try:
            finished = _wait_for_paused(self.client, _jobs_done, wait)
        except _Fail as exc:
            # The wait's own pause control failed (a modal held the
            # pause and the no-keypress rule refused to press Space).
            # That is a task-step failure with a reason the caller can
            # act on — NOT a transport error: unhandled, it reached
            # the HTTP net and read "502 handler failed at the
            # transport" while the game and RPC were healthy (affordance
            # Arm B tick 1, 2026-12-05, a pristine PAUSE_ON_LOAD game).
            msg = (f"queued {job_name} x{count} on building "
                   f"#{workshop['id']} but the completion wait failed: "
                   f"{exc}")
            return _task_fail(
                name, started, msg, evidence={"job_ids": sorted(job_ids)},
                fix=("the game is held paused by a dialog or a stuck "
                     "pause flag; the planner's dialog advance clears a "
                     "modal on the next tick — re-read the state and "
                     "retry the task then"))
        took_ms = round((time.monotonic() - started) * 1000)
        if not finished:
            msg = (f"queued {job_name} x{count} on "
                   f"building #{workshop['id']} but the job "
                   f"did not finish within {wait_bound_text(wait)}")
            return {"ok": False, "action": f"task:{name}",
                    "reason": msg,
                    "detail": msg,
                    "evidence": {"job_ids": sorted(job_ids)},
                    "took_ms": took_ms}
        # The job left the list — but disappearance means it was
        # worked OR cancelled. A cancelled job is a FAILURE, not a
        # success (the old code reported ok=True for a cancelled
        # brew). Check the newest reports for a cancellation after
        # the task started — but only a cancellation NAMING this
        # task's own job (matched on its display name, see
        # _task_job_names). Any cancel after start_tick used to
        # fail the task, whatever it named: live 2026-12-05 a brew
        # completed (job 13529, drink 9->24) and the task still
        # failed on Minkot's unrelated go-drink cancellation, and
        # the failure memory then reasoned about a failure that
        # never happened. A cancellation's text names the job and
        # the cause (e.g. "cancels Brew drink from plant: Needs
        # unrotten DRINK_MAT-producing plants"). Reports order by
        # (year, time) — see _report_after_start — not by time
        # alone: time is the tick within the year and wraps at the
        # year boundary, so a time-only test lets a previous year's
        # cancel pass after a wrap. The boundary is <=, not <: the
        # task reads its start state while the game is paused,
        # BEFORE queueing the job, so a report AT the start state
        # predates the task — the job did not exist yet. The game
        # sits paused at that tick between runs, so a previous
        # run's cancellation lands exactly on it (found live
        # 2026-11-27, P0-4 attempt 3: attempt 2's brew
        # cancellation at time=168635 was blamed on attempt 3's
        # make_barrel, whose start_tick was also 168635, even
        # though the barrel completed and the cancellation named a
        # different job and dwarf).
        ignored: list[str] = []
        try:
            cur = observe.collect(self.client, sections=("reports",))
            reports = (cur.get("reports") or {}).get("reports") or []
            start_tick = (state.get("status") or {}).get("year_tick")
            start_year = (state.get("status") or {}).get("year")
            for rep in reports:
                text = str(rep.get("text") or "")
                if "cancel" not in text.lower():
                    continue
                if not _report_after_start(rep, start_year, start_tick):
                    continue
                if not _cancel_names_job(text, job_names):
                    # Not this task's job — another dwarf's Drink,
                    # a tantrum Clean, another workshop's job. It
                    # is not this task's failure, and it must not
                    # enter the failure memory as one. Record it
                    # as ignored and keep looking: a same-job
                    # cancel later in the list still fails.
                    ignored.append(text)
                    continue
                return {"ok": False, "action": f"task:{name}",
                        "reason": f"the {job_name} job was cancelled: "
                                  f"{text}",
                        "detail": f"the {job_name} job was cancelled: "
                                  f"{text}",
                        "evidence": {"job_ids": sorted(job_ids)},
                        "took_ms": took_ms}
        except Exception:  # noqa: BLE001 - a failed report read must
            # not turn a completed job into a failure; the job did
            # leave the list, so report it as completed.
            pass
        # R2-2: verify the claimed effect against a fresh paused
        # state. A fail means the task reported success but its
        # effect is absent — journal it and report the task as
        # failed instead of a false success. A pass or
        # unverifiable leaves the success standing.
        verdict = self._verify_task_postcondition(
            f"task:{name}", kwargs, state)
        if verdict is not None and verdict.outcome == "fail":
            msg = (f"task {name} reported success but the effect "
                   f"is absent: {verdict.reason}")
            self.journal.log_event("postcondition_failed", msg)
            return {"ok": False, "action": f"task:{name}",
                    "reason": msg, "detail": msg,
                    "evidence": {"job_ids": sorted(job_ids)},
                    "took_ms": took_ms}
        return {"ok": True, "action": f"task:{name}",
                "reason": f"{job_name} x{count} completed on building "
                          f"#{workshop['id']}",
                "detail": f"{job_name} x{count} completed on building "
                          f"#{workshop['id']}",
                "evidence": {"job_ids": sorted(job_ids),
                             **({"ignored_cancels": ignored}
                                if ignored else {})},
                "took_ms": took_ms}

    def request_quicksave(self) -> dict[str, Any]:
        """Accept a forced quicksave and run it on a worker thread.

        The HTTP route calls this and returns at once; the worker
        calls :meth:`_quicksave_if_due` under ``self.lock`` (the
        server's ``rpc_lock``), so the save still blocks every other
        RPC reader exactly as the old synchronous route did. A
        second request while one is running is deduped — it returns
        ``already_running`` instead of queueing a second save (a
        second save would block on the lock and then duplicate the
        work).
        """
        with self._quicksave_gate:
            worker = self._quicksave_worker
            if worker is not None and worker.is_alive():
                return {"accepted": True, "already_running": True,
                        "state": "running",
                        "started_at": self._quicksave_started_at}
            self._quicksave_state = "running"
            self._quicksave_started_at = time.time()
            self._quicksave_finished_at = None
            self._quicksave_error = None
            worker = threading.Thread(
                target=self._quicksave_worker_main,
                name="dfh-quicksave", daemon=True)
            self._quicksave_worker = worker
            try:
                worker.start()
            except Exception as exc:  # noqa: BLE001 - a worker that
                # never started must not read as "running" forever:
                # the route 503s, and the status says error.
                self._quicksave_state = "error"
                self._quicksave_error = (
                    f"quicksave worker failed to start: {exc}")
                self._quicksave_finished_at = time.time()
                raise
            return {"accepted": True, "already_running": False,
                    "state": "running",
                    "started_at": self._quicksave_started_at}

    def _quicksave_worker_main(self) -> None:
        """The async quicksave worker: hold the RPC lock, save,
        record the outcome. Never raises into the thread."""
        try:
            with self.lock:
                self._quicksave_if_due(force=True)
        except Exception as exc:  # noqa: BLE001 - worker must not die
            with self._quicksave_gate:
                self._quicksave_state = "error"
                self._quicksave_error = str(exc)
                self._quicksave_finished_at = time.time()
            try:
                self.journal.log_event(
                    "daemon_error", f"async quicksave failed: {exc}")
            except Exception:
                pass
            return
        with self._quicksave_gate:
            self._quicksave_state = "done"
            self._quicksave_finished_at = time.time()

    def quicksave_status(self) -> dict[str, Any]:
        """The async quicksave's state, for `/v1/control/daemon`.

        ``running`` is derived from the thread being alive, not from
        a flag written at start, so a worker that died unexpectedly
        can never read as still running. ``state`` is one of idle /
        running / done / error; ``error`` carries the worker's
        failure text (None otherwise).
        """
        with self._quicksave_gate:
            worker = self._quicksave_worker
            running = worker is not None and worker.is_alive()
            return {"state": ("running" if running
                              else self._quicksave_state),
                    "started_at": self._quicksave_started_at,
                    "finished_at": self._quicksave_finished_at,
                    "error": self._quicksave_error}

    # -- status ----------------------------------------------------------
    def status(self) -> dict[str, Any]:
        return {
            "uptime_s": round(time.time() - self.started_at, 1),
            "df_reachable": self.client is not None,
            "loop_paused": self._loop_paused,
            "poll_count": self.poller.poll_count if self.poller else 0,
            "last_poll_ms": self.poller.last_poll_ms if self.poller else None,
            "event_seq": self.bus.latest_seq if self.bus else 0,
            "events_buffered": len(self.bus) if self.bus else 0,
            "planner": self.planner.status() if self.planner else None,
            "quicksave": self.quicksave_status(),
            # The loaded save-dir name (year-run-save-strategy):
            # the driver's mid-run quicksave verification needs
            # to name the save dir without guessing it (VG-36e:
            # a guessed bare "region2" once made failure rows
            # carry a stale save's mtime). The daemon's own
            # last-known live dir, refreshed by every quicksave
            # resolve; None until the first successful read.
            "save_dir": self._vg36c_save_dir,
            "journal_decisions": self.journal.decision_counts(),
            "startup": self.startup_status(),
        }

    def set_loop_paused(self, paused: bool) -> None:
        # VG-28: a non-bool is a malformed request, not a resume.
        # The HTTP routes pass literal True/False, so this only
        # guards internal callers; fail closed (pause), matching
        # the config normalisation in DaemonConfig.__post_init__.
        if not isinstance(paused, bool):
            paused = True
        self._loop_paused = paused
        # Persist the loop state: a daemon restart must start with
        # the same loop state it stopped with (see the
        # DaemonConfig.loop_paused note). Best-effort — a config
        # write failure must never break the pause itself.
        self.config.loop_paused = paused
        try:
            save_config(self.state_dir, self.config)
        except Exception:
            pass
        # Pausing the loop also pauses the game at once: otherwise a
        # pause request leaves the fort running until the next tick
        # (which is skipped while paused, so nothing re-pauses it).
        if paused and self.client is not None:
            try:
                with self.lock:
                    if not get_paused(self.client):
                        set_paused(self.client, True)
            except Exception:
                pass
        self.journal.log_event(
            "daemon_loop_paused" if paused else "daemon_loop_resumed",
            f"loop_paused={paused}")
