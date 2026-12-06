"""Shared cancellation-name matching for the harness.

A cancellation report names the job it cancels — ``"<Dwarf>,
<Profession> cancels <JobName>: <reason>"`` — and the harness
must match a cancellation to a job by that name, never by timing
alone. Two consumers share this logic (one copy, no second
convention):

* :mod:`dfagent_harness.daemon` — ``_run_single_task`` fails a
  task only on a cancellation naming the task's own job
  (brew-cancel fix, 2026-12-05: a brew completed and the task
  still failed on an unrelated go-drink cancellation).
* :mod:`dfagent_harness.events` — ``DiffDetector._diff_jobs``
  counts a vanished job ``cancelled`` only when a cancellation
  in the same batch names that job; anything else is
  ``vanished``.

The helpers used to live in ``daemon.py``; they moved here
because ``daemon`` imports ``events`` and ``events`` needs
them too — importing them from ``daemon`` would be circular.
"""

from __future__ import annotations

import re
from typing import Any, Optional

__all__ = [
    "_cancel_job_name",
    "_cancel_names_job",
    "_display_name_from_code",
    "_job_cancel_names",
]

_CANCEL_NAME_RE = re.compile(r"cancels\s+(.+?)\s*:", re.IGNORECASE)


def _cancel_job_name(text: str) -> Optional[str]:
    """The job name a cancellation report names, or None.

    A cancellation reads "<Dwarf>, <Profession> cancels <JobName>:
    <reason>" — the job name is the segment between "cancels " and
    the next colon, lowercased for comparison. A report that does
    not parse (no "cancels <name>:" shape) names no job.
    """
    m = _CANCEL_NAME_RE.search(text or "")
    if m is None:
        return None
    name = m.group(1).strip().lower()
    return name or None


def _display_name_from_code(code: str) -> str:
    """A job display name from its CamelCase type or UPPER code.

    The game renders a job's name from its type/reaction code with
    the first letter capped and the rest lower, words separated by
    spaces ("MakeCharcoal" -> "make charcoal", "MAKE WOODEN BED"
    -> "make wooden bed", "BREW_DRINK_FROM_PLANT" -> "brew drink
    from plant") — verified live 2026-12-05: dfhack.job.getName
    reads "Brew drink from plant" / "Make wooden bed", and the
    cancel announcements print the same names. Lowercased here:
    the comparison is case-insensitive.
    """
    spaced = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", str(code))
    spaced = spaced.replace("_", " ")
    spaced = re.sub(r"\s+", " ", spaced).strip()
    return spaced.lower()


def _cancel_names_job(text: str, job_names: set[str]) -> bool:
    """Does this cancellation report name one of the given jobs?

    The job name is the "cancels <Name>:" segment (see
    _cancel_job_name): it must EQUAL one of the display names.
    Equality, not substring — "brew drink from plant" is a
    substring of "brew drink from plant growth", and a growth
    brew's cancellation is not this brew's failure. A report with
    no parseable segment falls back to a substring match on the
    whole text, so a malformed same-job cancel still counts as a
    cancellation instead of a silent vanishing: a malformed
    report names no job, so the choice is between attributing it
    to a job whose name it contains and attributing it to none —
    and a same-job cancel misread as "vanished" hides the failure
    the model needs to see.
    """
    if not job_names:
        return False
    named = _cancel_job_name(text)
    if named is not None:
        return named in job_names
    lowered = text.lower()
    return any(nm in lowered for nm in job_names)


def _job_cancel_names(job: Any) -> set[str]:
    """The lowercased display names one job record can cancel under.

    First: the jobs list's "name" field (jobs.lua — derived from
    the job's reaction / type / job_items, equal to the name the
    game prints in a cancellation announcement for the verified
    cases; dfhack.job.getName is never called — it segfaults
    nondeterministically, see
    proof/live-df-crash-cluster/PROOF.md). Derived next: the
    reaction code (a brew is CustomReaction +
    BREW_DRINK_FROM_PLANT, named "brew drink from plant") and
    the job type code ("ConstructBuilding" -> "construct
    building"). "CustomReaction" itself is never a name: it is
    generic (a brew and a bed are both CustomReaction) and no
    announcement prints it. A record with no usable field yields
    no names, so a cancellation can never be attributed to it —
    it counts as vanished, never as cancelled on a guess. Never
    raises: a malformed record degrades to an empty set.
    """
    names: set[str] = set()
    if not isinstance(job, dict):
        return names
    live = job.get("name")
    if isinstance(live, str) and live.strip():
        names.add(live.strip().lower())
    reaction = job.get("reaction")
    if isinstance(reaction, str) and reaction.strip():
        names.add(_display_name_from_code(reaction))
    job_type = job.get("type")
    if isinstance(job_type, str) and job_type.strip():
        derived = _display_name_from_code(job_type)
        if derived != "custom reaction":
            names.add(derived)
    return names
