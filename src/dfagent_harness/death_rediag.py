"""Re-diagnose stale need-death rows through the live ``diagnose_death``.

Four S2 deaths were recorded before ``diagnose_death`` learned
about insanity (merged 2026-12-04): their last samples show the
dwarf Raving or Melancholy with thirst at threshold, yet the
recorded strings say "no drink available" — a supply failure the
fort did not have. Under the current ``diagnose_death`` these
diagnose as "while insane" and score mood instead of preventable
in evals (``scoring.classify_death``).

This module is the smallest tool that re-runs the LIVE diagnosis
on already-recorded rows — the same function the daemon's
per-snapshot sweep calls (``daemon._record_recent_deaths``), via
the same ``store.record_death`` upsert on ``(unit_id, tick)`` the
backfill uses. Nothing is hand-rolled: the new cause string is
whatever the current ``diagnose_death`` returns for the unit's
stored history.

Scope guard (the coordinator's bound, enforced here, not by
convention): only a row whose recorded cause is a supply-failure
need-death ("no drink available" / "no food available") is a
candidate, and it is rewritten ONLY when the fresh diagnosis
differs AND names insanity ("while insane"). Everything else is
left exactly as recorded:

* a sane last sample re-diagnoses to the identical string —
  unchanged, no write;
* a world-history row ("unknown — no history recorded") or a
  combat/wounds cause is not a need-death — never a candidate;
* a need-death whose history has since vanished (rewind-clear)
  re-diagnoses to "unknown — ..." — HELD, never rewritten, so a
  good cause is never clobbered with an unknown.

``reports`` is None: the need branches (thirst / hunger / wounds
/ sleepiness) are all decided before the reports branch in
``diagnose_death``, so no announcements are consulted for any
candidate — and a re-diagnosis that WOULD need reports cannot
contain "while insane", so it is held, never rewritten. Passing
no reports can therefore never cause a wrong rewrite.

Dry-run by default (``apply=False``): the before/after is
computed and reported, nothing is written. Idempotent: a
rewritten cause no longer contains a need-death marker, so a
second run finds nothing left to rewrite.
"""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from .store import diagnose_death

if TYPE_CHECKING:
    from .store import Store

__all__ = ["Rediagnosis", "is_need_death", "rediag_stale_deaths"]

# The supply-failure claim the pre-insanity diagnosis wrote into a
# need-death cause. A row carrying one of these is a candidate for
# re-diagnosis; any other cause string is out of scope.
NEED_DEATH_MARKERS = ("no drink available", "no food available")


def is_need_death(cause: object) -> bool:
    """Whether ``cause`` is a recorded supply-failure need-death.

    A non-string cause (a malformed row) is never a candidate —
    it cannot carry the marker, so it is skipped, never guessed
    at.
    """
    return (isinstance(cause, str)
            and any(m in cause for m in NEED_DEATH_MARKERS))


@dataclass(frozen=True)
class Rediagnosis:
    """One candidate row's before/after.

    ``status`` is "rewritten" (the fresh diagnosis named insanity
    and the row was updated, when ``apply``), "unchanged" (the
    fresh diagnosis is the recorded string — a sane last sample),
    or "held" (the fresh diagnosis differs but does not name
    insanity — e.g. the history has vanished — so the row was
    left alone). ``history_ref`` is the fresh diagnosis's ref;
    ``fort`` is the row's recorded fort, preserved verbatim on a
    rewrite.
    """
    unit_id: int
    tick: int
    old_cause: str
    new_cause: str
    history_ref: str
    fort: str
    status: str


def rediag_stale_deaths(store: "Store",
                        apply: bool = False) -> list[Rediagnosis]:
    """Re-diagnose every stale need-death row in ``store``.

    For each recorded death whose cause is a supply-failure
    need-death, re-run the live :func:`store.diagnose_death` on
    the unit's stored history and — only when the fresh cause
    differs and names insanity — re-record it with
    ``store.record_death`` (upsert on ``(unit_id, tick)``), keeping
    the row's fort. Returns one :class:`Rediagnosis` per candidate
    row, in tick order; non-candidates never appear. With
    ``apply=False`` nothing is written and every would-be rewrite
    still reports as "rewritten".
    """
    results: list[Rediagnosis] = []
    for row in store.deaths():
        old_cause = row.get("cause", "")
        if not is_need_death(old_cause):
            continue
        unit_id = row["unit_id"]
        tick = row["tick"]
        fort = row.get("fort", "") or ""
        history = store.unit_history(unit_id)
        new_cause, ref = diagnose_death(unit_id, history, None)
        if new_cause == old_cause:
            status = "unchanged"
        elif "while insane" in new_cause:
            status = "rewritten"
            if apply:
                store.record_death(tick, unit_id, new_cause, ref,
                                   fort=fort)
        else:
            status = "held"
        results.append(Rediagnosis(
            unit_id=unit_id, tick=tick, old_cause=old_cause,
            new_cause=new_cause, history_ref=ref, fort=fort,
            status=status))
    return results
