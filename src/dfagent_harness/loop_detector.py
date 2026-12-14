"""Loop detector (R2-1, harness-level).

Detects when the planner keeps taking the same action for the same
reason without making progress, and says what to do about it.

The gap register's proof bar (R2-1): "detect repeated
same-action+same-reason across ticks, escalate or change". This module
is the detection half: pure logic over the stream of executed
attempts, no DFHack/RPC calls, no game state. The daemon calls
:func:`LoopDetector.observe` once per executed action and acts on the
verdict; the wiring lives in docs/integrations/INTEGRATION.md (the coordinator does it
at merge time).

What counts as a loop — three shapes, checked in this order:

``repeat``
    The same action (same name, same kwargs, same normalised reason)
    on consecutive ticks. The planner's backoff (180s, ~6 ticks at
    the 30s planner interval) blocks a *failing* goal, so a
    consecutive repeat is almost always a *succeeding* action whose
    effect is not changing the state it complains about — e.g. queue
    a brew every tick while drink stays 0 because the job never
    completes. Threshold: 3 in a row. Rationale: 2 in a row is
    normal (one retry, or a two-step rule firing twice); 3 in a row
    with the reason unchanged means the state is not moving.

``recurring``
    The same action failing again and again with gaps between
    attempts — the backoff shape. A failing action cannot repeat on
    consecutive ticks, so this counts failures of the same key inside
    a window instead: 3 failures of the same action+reason within
    the last 12 attempts. Only failed attempts count: a succeeding
    action recurring with gaps is ordinary production (brewing every
    few ticks is the fort working, not stuck).

``cycle``
    A short cycle of distinct actions repeating, e.g. A, B, A, B or
    A, B, C, A, B, C. Period 2 or 3, seen twice in full. A cycle
    means each action's failure (or success) hands off to the next
    without progress.

Normalisation: the planner feeds a failed action's FAILURE reason (the cause) and a succeeding action's rationale — a failure keys on what went wrong, never on the model's prose about it. Reasons embed numbers
("drink 0, no still", "drink 2, no still"), so reasons are compared
with digit runs replaced by ``#`` — the same complaint at a different
count is the same reason. Transient occupancy is stripped too: a
``site not free`` failure names every unit standing on the tile
("unit at 97,100"), and the count varies tick to tick as dwarves
walk past, so the same blocked site would otherwise hash to a
different key per unit count and never reach the recurring
threshold. Which units stand on a tile says nothing about the
failure — the site being occupied is the cause — so the clauses
are removed before comparing. Plants on the tile are stripped
the same way ("plant at 97,96"): a blocking plant gets
gathered, so which plants are listed varies tick to tick while
the site stays the same blocked site. A quoted multi-word
value is stripped too ("got 'Aban Godensat'"): in practice a
dwarf's name, and which dwarf a failure names says nothing
about the failure. A quoted single word is kept — it is a
category, not a name ("read-back section 'units'") — so two
failures naming different categories still key apart. The
advice tail is stripped for the
same reason: everything from "Fix:" on is advice derived from
the problems (which hint, which verified alternative site), so it
varies with the same transient state and is not part of the
failure's identity. Kwargs are compared as canonical JSON
(sorted keys), so key order does not matter. A failed
attempt's batch ``count`` is dropped from the key: the model
jitters it tick to tick (live task:cook x6/x5/x3, task:brew
x3/x4/x5, scratch R2-1 cook x3 then x2 — same action, same
failure cause, different count), so keying on it splits one
loop into several sub-threshold keys and the block never
fires, the same jitter shape as the goal_key/rationale split
above. Quantity is not identity; site/job/kind still are. A
succeeding attempt keeps its count — production batches of
different sizes are different work, not a loop.

Escalation: a verdict carries ``severity``. The first time a key is
detected it is 1 ("log a warning and watch"); if the same key is
detected again after the loop cleared, severity rises — the loop
recurred after the last warning, so the suggestion hardens to
blocking the goal for a cooldown and forcing a different action.
``note_intervention`` lets the daemon record that it acted, so a
detection that follows an intervention is already an escalation.
And a loop that never clears escalates on its own: severity also
rises by 1 for every ``ESCALATION_EVERY`` verdicts inside one open
episode (3), so an unbroken streak reaches severity 2 at its 4th
verdict — repeat streak 6, recurring window-count 6 — and keeps
rising while it persists. Without this a key failing tick after
tick with no different key in between never closes an episode, so
its verdicts stay severity 1 forever and the planner never blocks
it (live S2: nobles:manager at streak 24, severity 1).

Malformed input fails loudly: a missing/empty action name, a
non-dict or non-JSON-serialisable kwargs, or a wrong-typed field
raises instead of silently passing — a detector that swallows bad
input would report "no loop" for a stream it never understood.
"""

from __future__ import annotations

import json
import re
from collections import deque
from dataclasses import dataclass
from typing import Any

# Thresholds (see the module docstring for the rationale of each).
REPEAT_THRESHOLD = 3  # same key on this many consecutive ticks
RECURRING_WINDOW = 12  # attempts; window for recurring failures
RECURRING_THRESHOLD = 3  # failures of one key inside the window
# Verdicts in one open episode per +1 severity (within-episode
# escalation): the first three verdicts of an episode stay at the
# recurrence base, the 4th-6th rise one level, the 7th-9th another.
# So a repeat reaches severity 2 at streak 6 (2x REPEAT_THRESHOLD)
# and a recurring loop at window-count 6 (2x RECURRING_THRESHOLD).
# Grounded in the live S2 journal (executed/failed stream):
# legitimate streaks top out at 3 — the scratch gather re-marking
# (3x, same box) and every live drink:brew repeat event is
# count=3 — while stuck loops run far past it unbroken:
# nobles:manager ui:appoint_noble repeated 24 ticks, kitchen
# set_kitchen_exclusion 69 executions, drink:brew queue_job 14
# — all at severity 1, because no different key ever intervened
# to close the episode (backoff refusals and log rows are never
# fed to the detector, so the gaps are invisible to it).
ESCALATION_EVERY = 3
MAX_CYCLE_PERIOD = 3  # longest cycle period detected (2 or 3)
CYCLE_REPEATS = 2  # a period must repeat this many times in full
HISTORY = 24  # attempts retained; bounds memory, covers 2 windows

_DIGITS = re.compile(r"\d+")
# A unit standing on the tile, as probe_site.lua reports it
# ("unit at 97,100"). Transient: dwarves walk on and off the tile
# between ticks, so the clause's presence — and how many times it
# appears — varies while the failure stays the same.
_UNIT_AT = re.compile(r"unit at \d+\s*,\s*\d+")
# A plant standing on the tile, as probe_site.lua reports it
# ("plant at 97,96"). Transient like "unit at": the blocking
# plant gets gathered (the failure's own Fix advice says so),
# so its presence — and how many are listed — varies tick to
# tick while the failure stays the same site-not-free failure.
_PLANT_AT = re.compile(r"plant at \d+\s*,\s*\d+")
# A quoted multi-word value — in practice a dwarf's name
# ("unit must be an int or None, got 'Aban Godensat'"). Which
# dwarf a failure names says nothing about the failure: the same
# malformed-unit refusal names whoever the decision passed.
# A quoted single word is a category, not a name ("read-back
# section 'units'"), so only a quoted run containing a space
# collapses, to "'?'".
_QUOTED_NAME = re.compile(r"'[^']*\s[^']*'")
# The advice tail of a failure message ("Fix: wait for the unit
# to move ..." / "Fix: gather the blocking plant(s) first ...").
# It is derived from the problems, not part of the failure's
# identity, and it varies with the same transient state (the hint
# changes when a unit is present; the verified alternative site
# changes with the placement cache).
_FIX_TAIL = re.compile(r"(?:^|\s)fix:.*$")
# Separator runs left behind when a clause is stripped out of a
# "; "-joined problem list ("a; unit at 97,100; b" -> "a; ; b").
_SEPARATOR_RUN = re.compile(r"(?:\s*;\s*){2,}")


def _normalise_reason(reason: str | None) -> str:
    """Collapse a planner reason to its shape: numbers become ``#``.

    "drink 0, no still" and "drink 2, no still" are the same
    complaint at a different count, so they must match. Transient
    occupancy mentions are stripped first: "unit at 97,100"
    appears 0, 1 or 2 times in the same failure depending on how
    many units happen to stand on the tile that tick, and the
    "Fix:" advice tail varies with it (a unit present flips the
    hint to "wait for the unit to move"). Neither is the cause —
    the site being occupied is — so both go. "plant at 97,96"
    goes the same way: a blocking plant gets gathered, so which
    plants are listed varies tick to tick while the site stays
    the same blocked site. A quoted multi-word value goes too
    ("got 'Aban Godensat'") — a dwarf's name, not a failure
    category; a quoted single word is kept ("read-back section
    'units'"), so failures naming different categories still key
    apart. The separators the stripped clauses leave behind are
    tidied, before the digits collapse. A reason that was only
    advice normalises to "".
    """
    if reason is None:
        return ""
    s = " ".join(reason.lower().split())
    s = _FIX_TAIL.sub("", s)
    s = _UNIT_AT.sub("", s)
    s = _PLANT_AT.sub("", s)
    s = _QUOTED_NAME.sub("'?'", s)
    s = _SEPARATOR_RUN.sub("; ", s)
    s = re.sub(r":\s*;", ":", s)
    s = re.sub(r";\s*\.", ".", s)
    s = re.sub(r"\s*;\s*$", "", s)
    return _DIGITS.sub("#", " ".join(s.split()))


def _canonical_kwargs(kwargs: dict[str, Any],
                      *, drop_count: bool = False) -> str:
    """Canonical JSON for kwargs, so key order does not matter.

    ``drop_count`` removes the batch ``count`` key (failed
    attempts only — see the module docstring's normalisation
    note): the count is model-jittered quantity, not loop
    identity. The caller's dict is never mutated.

    Raises ValueError for values JSON cannot represent (a set, an
    arbitrary object): such kwargs cannot be compared reliably, and
    silently stringifying them would merge distinct actions.
    """
    if drop_count and "count" in kwargs:
        kwargs = {k: v for k, v in kwargs.items() if k != "count"}
    try:
        return json.dumps(kwargs, sort_keys=True)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"kwargs are not JSON-serialisable: {exc}") from exc


@dataclass(frozen=True)
class _Attempt:
    """One executed action, reduced to what loop detection needs."""

    tick: int | None
    action: str
    goal_key: str
    kwargs: str  # canonical JSON
    reason: str  # normalised
    ok: bool | None

    @property
    def key(self) -> tuple[str, str, str]:
        """Loop identity: action + kwargs + reason (goal_key rides
        along for reporting but is NOT part of the key — the same
        action taken for the same reason from two rules is one
        loop, not two)."""
        return (self.action, self.kwargs, self.reason)


class LoopDetector:
    """Track executed actions and flag loops. One instance per run.

    Feed it with :meth:`observe` once per executed action, in tick
    order. It returns a verdict dict when the latest attempt
    completes a loop, else ``None``. Verdict shape::

        {"loop": True, "kind": "repeat" | "recurring" | "cycle",
         "action": <action name>, "goal_key": <goal_key>,
         "reason": <normalised reason>,
         "count": <streak | window count | cycle length>,
         "ticks": [<game tick, ...>],
         "severity": <1 on first detection, higher on recurrence
                      or on sustained repetition in one episode>,
         "suggestion": <what the daemon should do>}
    """

    def __init__(self) -> None:
        self._history: deque[_Attempt] = deque(maxlen=HISTORY)
        # Episodes per key: how many times this key's loop has
        # ended after being detected. Drives severity on recurrence.
        self._episodes: dict[tuple[str, str, str], int] = {}
        # Keys currently in a detected loop (their streak has not
        # broken yet). A key leaves this set when a different key
        # is observed — that ends the episode.
        self._open: set[tuple[str, str, str]] = set()
        # Verdicts issued per key inside its current open episode.
        # Drives within-episode escalation: a loop that never
        # breaks must still harden. Reset when the episode closes.
        self._detections: dict[tuple[str, str, str], int] = {}

    def __len__(self) -> int:
        return len(self._history)

    def reset(self) -> None:
        """Clear all state: history, episodes, open loops."""
        self._history.clear()
        self._episodes.clear()
        self._open.clear()
        self._detections.clear()

    def export_state(self) -> dict[str, Any]:
        """The detector's whole failure memory as plain JSON-able
        data, for persistence across daemon restarts.

        The journal cannot rebuild this state: ``loop_detected``
        rows carry neither the kwargs nor the normalised reason
        that key a loop, and decision rows carry the rationale,
        not the failure cause the detector keyed on. So the
        planner snapshots this state to the state dir after
        every observation and restores it at construction —
        history (a streak split by a restart still completes),
        episode counts (severity on recurrence), open loops and
        within-episode detection counts.
        """
        return {
            "history": [
                {"tick": a.tick, "action": a.action,
                 "goal_key": a.goal_key, "kwargs": a.kwargs,
                 "reason": a.reason, "ok": a.ok}
                for a in self._history],
            "episodes": [[list(k), v]
                         for k, v in self._episodes.items()],
            "open": [list(k) for k in self._open],
            "detections": [[list(k), v]
                           for k, v in self._detections.items()],
        }

    def import_state(self, state: Any) -> bool:
        """Restore a state from :meth:`export_state`.

        The snapshot file is untrusted input (a torn write, a
        hand edit, an older format): anything malformed restores
        nothing and returns False — the detector starts fresh,
        exactly as it did before persistence, never half-loaded
        with a guessed key. Counts must be positive ints (bools
        are not ints); history is capped at HISTORY, newest
        kept.
        """
        def _key(raw: Any) -> tuple[str, str, str] | None:
            if (isinstance(raw, list) and len(raw) == 3
                    and all(isinstance(x, str) for x in raw)
                    and raw[0]):
                return (raw[0], raw[1], raw[2])
            return None

        def _counts(raw: Any) -> dict | None:
            if not isinstance(raw, list):
                return None
            out: dict[tuple[str, str, str], int] = {}
            for entry in raw:
                if not (isinstance(entry, list)
                        and len(entry) == 2):
                    return None
                key = _key(entry[0])
                if key is None or type(entry[1]) is not int \
                        or entry[1] < 1:
                    return None
                out[key] = entry[1]
            return out

        if not isinstance(state, dict):
            return False
        history_raw = state.get("history")
        if not isinstance(history_raw, list):
            return False
        history: list[_Attempt] = []
        for entry in history_raw:
            if not isinstance(entry, dict):
                return False
            tick, ok = entry.get("tick"), entry.get("ok")
            if tick is not None and type(tick) is not int:
                return False
            if ok is not None and not isinstance(ok, bool):
                return False
            if not (isinstance(entry.get("action"), str)
                    and entry["action"]
                    and isinstance(entry.get("goal_key"), str)
                    and isinstance(entry.get("kwargs"), str)
                    and isinstance(entry.get("reason"), str)):
                return False
            history.append(_Attempt(
                tick=tick, action=entry["action"],
                goal_key=entry["goal_key"],
                kwargs=entry["kwargs"], reason=entry["reason"],
                ok=ok))
        episodes = _counts(state.get("episodes"))
        detections = _counts(state.get("detections"))
        open_raw = state.get("open")
        if episodes is None or detections is None \
                or not isinstance(open_raw, list):
            return False
        open_keys: set[tuple[str, str, str]] = set()
        for raw in open_raw:
            key = _key(raw)
            if key is None:
                return False
            open_keys.add(key)
        self._history = deque(history[-HISTORY:], maxlen=HISTORY)
        self._episodes = episodes
        self._open = open_keys
        self._detections = detections
        return True

    def note_intervention(self, goal_key: str) -> None:
        """Record that the daemon acted on a loop (blocked the goal,
        forced a different action). The next detection of any key
        from that goal is an escalation, not a first warning.

        Implemented by closing the open episodes for the goal: the
        loop is treated as ended by the intervention, so a
        recurrence counts as a new episode.
        """
        if not isinstance(goal_key, str):
            raise TypeError("goal_key must be a str")
        for attempt in list(self._history):
            if attempt.goal_key == goal_key and attempt.key in self._open:
                self._close_episode(attempt.key)

    def observe(self, action: str, kwargs: dict[str, Any],
                reason: str | None, *, ok: bool | None = None,
                tick: int | None = None,
                goal_key: str = "") -> dict[str, Any] | None:
        """Record one executed action; return a verdict if it
        completes a loop, else None.

        ``action`` is the act() name (e.g. "queue_job"); ``kwargs``
        its arguments; ``reason`` the failure reason when the action
        failed (why it failed — the loop key), the decision's
        rationale otherwise; ``ok`` whether the action succeeded
        (None when unknown);
        ``tick`` the game tick; ``goal_key`` the planner's backoff
        identity (e.g. "drink:brew").
        """
        if not isinstance(action, str):
            raise TypeError("action must be a str")
        if not action:
            raise ValueError("action must be a non-empty string")
        if not isinstance(kwargs, dict):
            raise TypeError("kwargs must be a dict")
        if reason is not None and not isinstance(reason, str):
            raise TypeError("reason must be a str or None")
        if ok is not None and not isinstance(ok, bool):
            raise TypeError("ok must be a bool or None")
        if tick is not None and not isinstance(tick, int):
            raise TypeError("tick must be an int or None")
        if not isinstance(goal_key, str):
            raise TypeError("goal_key must be a str")
        attempt = _Attempt(
            tick=tick, action=action, goal_key=goal_key,
            kwargs=_canonical_kwargs(kwargs,
                                     drop_count=ok is False),
            reason=_normalise_reason(reason), ok=ok)
        self._history.append(attempt)
        self._end_episodes_for_other_keys(attempt.key)
        verdict = (self._check_repeat(attempt)
                   or self._check_cycle(attempt)
                   or self._check_recurring(attempt))
        if verdict is not None:
            self._open.add(attempt.key)
        return verdict

    def recent(self, n: int = 10) -> list[dict[str, Any]]:
        """Last ``n`` attempts as plain dicts (debugging/status)."""
        return [{"tick": a.tick, "action": a.action,
                 "goal_key": a.goal_key, "reason": a.reason,
                 "ok": a.ok} for a in list(self._history)[-n:]]

    # -- internals -----------------------------------------------------

    def _close_episode(self, key: tuple[str, str, str]) -> None:
        self._episodes[key] = self._episodes.get(key, 0) + 1
        self._open.discard(key)
        self._detections.pop(key, None)

    def _end_episodes_for_other_keys(
            self, current: tuple[str, str, str]) -> None:
        """A different key breaks every open loop: its episode ends
        (so a later recurrence escalates) and its streak resets."""
        for key in list(self._open):
            if key != current:
                self._close_episode(key)

    def _severity(self, key: tuple[str, str, str]) -> int:
        return self._episodes.get(key, 0) + 1

    def _verdict(self, kind: str, attempt: _Attempt, count: int,
                 ticks: list[int | None]) -> dict[str, Any]:
        key = attempt.key
        detections = self._detections.get(key, 0) + 1
        self._detections[key] = detections
        severity = (self._severity(key)
                    + (detections - 1) // ESCALATION_EVERY)
        who = attempt.goal_key or attempt.action
        if self._episodes.get(key, 0) > 0:
            tail = "and the loop recurred after the last warning"
        else:
            tail = ("and the loop has kept going without a break "
                    "since the first warning")
        if severity >= 2:
            if kind == "repeat":
                suggestion = (
                    f"block {who} for a cooldown and force a "
                    "different action — the same action keeps "
                    "succeeding without changing the state it "
                    f"complains about, {tail}")
            elif kind == "recurring":
                suggestion = (
                    f"block {who} until the underlying state "
                    "changes — the same action keeps failing and "
                    f"its fix hint is not being applied, {tail}")
            else:  # cycle
                suggestion = (
                    "break the cycle by forcing an action outside "
                    "it — each step hands off to the next without "
                    f"progress, {tail}")
        elif kind == "repeat":
            suggestion = (
                f"log a loop warning for {who} and watch the next "
                "tick — the same action keeps succeeding without "
                "changing the state it complains about")
        elif kind == "recurring":
            suggestion = (
                f"log a loop warning for {who} and watch the next "
                "tick — the same action keeps failing")
        else:  # cycle
            suggestion = (
                f"log a loop warning for {who} and watch the next "
                "tick — the actions are cycling without progress")
        return {"loop": True, "kind": kind, "action": attempt.action,
                "goal_key": attempt.goal_key, "reason": attempt.reason,
                "count": count, "ticks": ticks, "severity": severity,
                "suggestion": suggestion}

    def _check_repeat(
            self, attempt: _Attempt) -> dict[str, Any] | None:
        """Same key on consecutive ticks, past the threshold."""
        streak = 0
        ticks: list[int | None] = []
        for past in reversed(self._history):
            if past.key != attempt.key:
                break
            streak += 1
            ticks.append(past.tick)
        if streak >= REPEAT_THRESHOLD:
            return self._verdict("repeat", attempt, streak,
                                 list(reversed(ticks)))
        return None

    def _check_cycle(
            self, attempt: _Attempt) -> dict[str, Any] | None:
        """A short period repeating in full, e.g. A, B, A, B."""
        keys = [a.key for a in self._history]
        for period in (2, 3):
            need = period * CYCLE_REPEATS
            if len(keys) < need:
                continue
            window = keys[-need:]
            if all(window[i] == window[i + period]
                   for i in range(period)):
                # All-identical windows are the repeat case, not a
                # cycle (period 1 in disguise).
                if len(set(window)) == 1:
                    continue
                ticks = [a.tick for a in list(self._history)[-need:]]
                return self._verdict("cycle", attempt, need, ticks)
        return None

    def _check_recurring(
            self, attempt: _Attempt) -> dict[str, Any] | None:
        """Same key failing repeatedly inside the window.

        Only failed attempts count: a succeeding action recurring
        with gaps is ordinary production. The attempt that just
        arrived must itself be a failure.
        """
        if attempt.ok is not False:
            return None
        window = list(self._history)[-RECURRING_WINDOW:]
        hits = [a for a in window
                if a.key == attempt.key and a.ok is False]
        if len(hits) >= RECURRING_THRESHOLD:
            return self._verdict(
                "recurring", attempt, len(hits),
                [a.tick for a in hits])
        return None
