"""Harness-side memory of failed placement sites and picked-out
gather areas.

Live evidence (S2, 2026-12-03): decisions 768, 771, 775 failed on
WALL tiles, stale building occupancy, and blocking plants — the
failure text offered a verified alternative site and told the
model to query /v1/sites, and it did neither; it retried the
blocked sites. Decision 777 designate_gather failed "no shrubs
in area" — it re-designated a picked-out gather area. Failure
text alone does not change its behaviour (see also the
mason-workshop loop). So the harness remembers, and acts on the
memory itself:

* :class:`BlockedSites` — a placement site that just failed
  site-not-free is recorded. A repeat build at the same site is
  not re-probed and re-failed: the action layer substitutes a
  verified alternative site and builds there (see actions.act).
  The snapshot's Placement section lists the blocked sites, so
  the model sees them as do-not-retry.
* :class:`PickedOutAreas` — a gather box whose probe found no
  shrubs is recorded. A repeat designate_gather on the same (or
  a contained) box fails fast without touching the game, and the
  snapshot's History section lists the box as picked out.

Both are pure state (no RPC, no game reads) with a wall-clock
TTL: a blocker can clear — a plant gets gathered, a unit walks
off, a deconstructed building's stale occupancy is cleared — so
a record expires and the site may be tried again once; a repeat
failure re-records it. WALL tiles never clear, but the record's
job is loop-breaking within a session, not a permanent ban, and
the action still re-verifies any site it builds on — the memory
never substitutes an unverified site and never refuses a site
the probe says is free.

Malformed input fails loudly (TypeError/ValueError): a memory
that silently accepted a bad key would report "not blocked" for
a site it never understood.
"""

from __future__ import annotations

import time
from typing import Any, Optional

__all__ = ["BlockedSites", "PickedOutAreas",
           "BLOCKED_SITE_TTL_S", "PICKED_OUT_TTL_S",
           "MAX_BLOCKED_SITES", "MAX_PICKED_OUT_AREAS"]

#: A blocked site may be retried after this long (a blocker can
#: clear — plant gathered, unit moved, occupancy cleared). 30
#: minutes of wall clock covers ~60 planner ticks of retry
#: pressure; a repeat failure re-records, so a WALL site costs
#: at most one failed attempt per TTL window.
BLOCKED_SITE_TTL_S = 1800.0

#: A picked-out gather area may be retried after this long
#: (shrubs regrow over seasons; an hour of wall clock is a
#: fraction of a season at ~7 FPS, so a re-probe then is a
#: genuine re-check, not a loop).
PICKED_OUT_TTL_S = 3600.0

#: Bounds: the memories are per-daemon-run and must not grow
#: with the fort. The oldest live record is evicted first.
MAX_BLOCKED_SITES = 64
MAX_PICKED_OUT_AREAS = 32


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _check_pos(pos: Any) -> tuple[int, int, int]:
    if (not isinstance(pos, (list, tuple)) or len(pos) != 3
            or not all(_is_int(v) for v in pos)):
        raise ValueError(f"pos must be 3 ints, got {pos!r}")
    return (pos[0], pos[1], pos[2])


def _check_box(box: Any) -> tuple[int, ...]:
    if (not isinstance(box, (list, tuple)) or len(box) != 6
            or not all(_is_int(v) for v in box)):
        raise ValueError(f"box must be 6 ints, got {box!r}")
    return tuple(box)


def _check_size(value: Any, name: str) -> int:
    if not _is_int(value) or value < 1 or value > 31:
        raise ValueError(f"{name} must be an int in 1..31, "
                         f"got {value!r}")
    return value


def _check_kind(kind: Any) -> str:
    if not isinstance(kind, str) or not kind:
        raise ValueError(f"kind must be a non-empty str, "
                         f"got {kind!r}")
    return kind


def _check_reason(reason: Any) -> str:
    if not isinstance(reason, str):
        raise ValueError(f"reason must be a str, got {reason!r}")
    return reason


def _now_or(now: Optional[float]) -> float:
    if now is None:
        return time.monotonic()
    if not isinstance(now, (int, float)) \
            or isinstance(now, bool):
        raise ValueError(f"now must be a number, got {now!r}")
    return float(now)


class BlockedSites:
    """Recently failed placement sites, keyed by
    (kind, width, height, pos).

    One instance per daemon run (the daemon owns it; the action
    layer reads it through act()). ``record`` stores the
    failure; ``lookup`` answers whether a site is currently
    blocked; ``live`` lists the live records, most recent
    first, for the snapshot. Expired records are pruned lazily
    on every access, so a stale record can never block a site
    whose blocker cleared.
    """

    def __init__(self) -> None:
        self._records: dict[
            tuple[str, int, int, tuple[int, int, int]],
            dict[str, Any]] = {}

    def __len__(self) -> int:
        self._prune()
        return len(self._records)

    def record(self, kind: str, width: int, height: int,
               pos: Any, reason: str,
               now: Optional[float] = None) -> dict[str, Any]:
        """Record a site-not-free failure. Returns the record
        (a copy). Re-recording the same site refreshes its TTL
        and reason — a repeat failure is a fresh failure, not a
        stale one."""
        kind = _check_kind(kind)
        width = _check_size(width, "width")
        height = _check_size(height, "height")
        pos = _check_pos(pos)
        reason = _check_reason(reason)
        at = _now_or(now)
        self._prune(at)
        key = (kind, width, height, pos)
        rec = {"kind": kind, "width": width, "height": height,
               "pos": [pos[0], pos[1], pos[2]], "reason": reason,
               "at": at}
        self._records[key] = rec
        while len(self._records) > MAX_BLOCKED_SITES:
            oldest = min(self._records,
                         key=lambda k: self._records[k]["at"])
            del self._records[oldest]
        return dict(rec)

    def lookup(self, kind: str, width: int, height: int,
               pos: Any,
               now: Optional[float] = None) -> Optional[dict[str, Any]]:
        """The live record for this exact site, or None (never
        recorded, or expired). A copy — callers must not mutate
        the memory through it."""
        kind = _check_kind(kind)
        width = _check_size(width, "width")
        height = _check_size(height, "height")
        pos = _check_pos(pos)
        at = _now_or(now)
        self._prune(at)
        rec = self._records.get((kind, width, height, pos))
        return dict(rec) if rec is not None else None

    def clear(self, kind: str, width: int, height: int,
              pos: Any) -> None:
        """Forget a site (it built successfully, so whatever
        blocked it is gone). A no-op when it was never recorded."""
        kind = _check_kind(kind)
        width = _check_size(width, "width")
        height = _check_size(height, "height")
        pos = _check_pos(pos)
        self._records.pop((kind, width, height, pos), None)

    def live(self, now: Optional[float] = None
             ) -> list[dict[str, Any]]:
        """Live records, most recent first, as copies."""
        at = _now_or(now)
        self._prune(at)
        return [dict(r) for r in sorted(
            self._records.values(), key=lambda r: r["at"],
            reverse=True)]

    def _prune(self, now: Optional[float] = None) -> None:
        at = _now_or(now)
        dead = [k for k, r in self._records.items()
                if at - r["at"] > BLOCKED_SITE_TTL_S]
        for k in dead:
            del self._records[k]


class PickedOutAreas:
    """Gather boxes whose shrub probe found no shrubs left.

    One instance per daemon run. ``record`` stores a picked-out
    box; ``lookup`` matches the exact box or a box contained in
    a recorded one on the same z-level — a sub-box of an area
    with no shrubs has no shrubs either, so it is picked out
    too. A box that merely overlaps a recorded one is NOT a
    match: it may still hold shrubs outside the recorded area.
    ``live`` lists the live records, most recent first, for the
    snapshot.
    """

    def __init__(self) -> None:
        self._records: dict[tuple[int, ...], dict[str, Any]] = {}

    def __len__(self) -> int:
        self._prune()
        return len(self._records)

    def record(self, box: Any,
               now: Optional[float] = None) -> dict[str, Any]:
        """Record a picked-out gather box. Returns the record
        (a copy). Re-recording refreshes its TTL."""
        box = _check_box(box)
        at = _now_or(now)
        self._prune(at)
        rec = {"box": list(box), "at": at}
        self._records[box] = rec
        while len(self._records) > MAX_PICKED_OUT_AREAS:
            oldest = min(self._records,
                         key=lambda k: self._records[k]["at"])
            del self._records[oldest]
        return dict(rec)

    def lookup(self, box: Any,
               now: Optional[float] = None) -> Optional[dict[str, Any]]:
        """The live record covering this box, or None. Exact
        match first, then a recorded box containing it on the
        same z-level. A copy — callers must not mutate the
        memory through it."""
        box = _check_box(box)
        at = _now_or(now)
        self._prune(at)
        rec = self._records.get(box)
        if rec is not None:
            return dict(rec)
        for key, rec in self._records.items():
            if (box[2] == key[2] and box[5] == key[5]
                    and box[0] >= key[0] and box[1] >= key[1]
                    and box[3] <= key[3] and box[4] <= key[4]):
                return dict(rec)
        return None

    def clear(self, box: Any) -> None:
        """Forget a box (shrubs were marked there, so it is not
        picked out). A no-op when it was never recorded. Only
        the exact box clears — a contained box does not clear
        its container: other parts of the container may still
        be picked out."""
        box = _check_box(box)
        self._records.pop(box, None)

    def clear_containing(self, box: Any,
                         now: Optional[float] = None) -> int:
        """Forget every record whose box contains this box on
        the same z-level (exact included). Returns the count
        cleared. For the derivation sites only: a live probe
        just proved shrubs ARE in this box, so any recorded
        box covering it is stale by definition — keeping it
        would fail-fast the planner's own designation of a box
        the probe says is rich. A record merely contained IN
        this box is NOT cleared: its sub-area may still be
        picked out (the shrubs the probe found may be
        elsewhere in this box), and the action's own probe
        re-records it if it is truly empty."""
        box = _check_box(box)
        at = _now_or(now)
        self._prune(at)
        dead = [k for k in self._records
                if (box[2] == k[2] and box[5] == k[5]
                    and box[0] >= k[0] and box[1] >= k[1]
                    and box[3] <= k[3] and box[4] <= k[4])]
        for k in dead:
            del self._records[k]
        return len(dead)

    def live(self, now: Optional[float] = None
             ) -> list[dict[str, Any]]:
        """Live records, most recent first, as copies."""
        at = _now_or(now)
        self._prune(at)
        return [dict(r) for r in sorted(
            self._records.values(), key=lambda r: r["at"],
            reverse=True)]

    def _prune(self, now: Optional[float] = None) -> None:
        at = _now_or(now)
        dead = [k for k, r in self._records.items()
                if at - r["at"] > PICKED_OUT_TTL_S]
        for k in dead:
            del self._records[k]
