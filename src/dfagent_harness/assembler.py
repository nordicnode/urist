"""Context Assembler + token accountant (world-model design §6, §7).

The per-tick snapshot is TEXT FIRST (the measured text snapshot is
8x smaller than JSON) and a DIFF + INDEX, not a re-dump. It is the
``observe`` tool's return and the daemon's tick input.

Budget (research doc §6, design §6.1): target <=30K tokens,
warning 60K, compaction 100K, never >140K on a 200K window. The
typical snapshot is ~5K, leaving ~25K of headroom for on-demand
pulls inside the same decision (retrieval cap 4K).

Token counting: the accountant is CONSERVATIVE — it over-counts,
never under-counts (design §12 open item 8). The wire cost uses
the measured ~4 chars/token (``spatial.estimate_tokens``); the
accountant enforces the cap at ~3 chars/token, a 33% margin, so a
snapshot the accountant calls 30K is really ~22K.

Scaling invariant (design §6.1): NO section of the per-tick
snapshot may grow linearly with population, items, or map size.
Counts, exceptions, and diffs only. A section that grows linearly
is a bug in the assembler, not a property of the fort.

Cut order (research doc §6), applied when over budget: drop
recent history -> drop old reports -> compact units to counts ->
drop secondary sections. THREATS, ATTENTION, and FAILURE FEEDBACK
are NEVER dropped; ATTENTION is bounded at render time (both
halves capped, identical briefings rendered once) so it cannot
starve the executable core — Stocks, Buildings, Placement, Jobs,
Dig compact under pressure but are never dropped outright.

Diffing (design §7): each section is hashed and compared with the
Store's last snapshot for that section. An unchanged section
renders as a one-liner ("units: unchanged (10 citizens)"). Stable
lists (labors, skills) are sent once and then as diffs only. The
diff is computed from the Store, not by re-reading the game.

Trends (design §7): the Store keeps a daily time series of
headline numbers. Burn rate = slope over the last 7 in-game days;
days-remaining = stock / burn rate. Both are computed by the
harness and pushed in the stocks section. The agent never computes
a burn rate from a single snapshot.
"""

from __future__ import annotations

import os
import re
from typing import Any, Callable, Optional

from .attention import build_attention
from .clock import (absolute_tick_from_state,
                    absolute_tick_from_status, day_index,
                    sample_decision)
from .postcondition import job_spec_name
from .spatial import estimate_tokens
from .store import Store, TICKS_PER_DAY
from .survey import SEASON_TICKS
from .typed_ids import format_id, format_id_value

__all__ = [
    "TokenAccountant", "assemble", "suggest", "sample_daily",
    "sample_daily_days",
    "TARGET_TOKENS", "WARNING_TOKENS", "COMPACTION_TOKENS",
    "NEVER_TOKENS", "MAX_ATTENTION_ITEMS",
    "MAX_HIGH_ATTENTION_ITEMS", "MAX_EXCEPTION_ITEMS",
    "MAX_WORK_QUEUE_ITEMS",
    "MAX_REPORTS", "MAX_EVENTS", "MAX_AREAS", "MAX_HISTORY",
    "MAX_OTHER_BUILDINGS", "MAX_QUEUED_BUILDINGS",
    "MAX_BLOCKED_ENTRIES", "MAX_STUCK_TYPES",
    "MAX_STUCK_IDLE_NAMES",
    "LOOP_PATTERN_THRESHOLD", "LOOP_PATTERN_WINDOW",
    "LOOP_PATTERN_RECENCY", "MAX_LOOP_PATTERNS",
    "MAX_REJECTED_LINES", "MODEL_EVENT_WINDOW",
    "recent_rejected_actions", "previous_tick_fallback",
    "previous_tick_dig_rewrite",
]

# Token budgets (research doc §6).
TARGET_TOKENS = 30000
WARNING_TOKENS = 60000
COMPACTION_TOKENS = 100000
NEVER_TOKENS = 140000

# Section bounds (design §6.1).
# MAX_ATTENTION_ITEMS stays 8 for the P2/P3 half (the P12
# split in _attention_items). The P0/P1 half is capped too
# (snapshot-section-starvation, 2026-12-08): it was uncapped,
# and per-citizen / per-hostile P1 items each repeat the same
# ~700-1000 char briefing, so a threat/stress-heavy fort grew
# the never-cut Attention section without bound (~14K
# accountant tokens for 60 same-briefing items, measured) and
# fit() then compacted/dropped every cuttable section —
# Stocks, Buildings, Placement, Jobs, Dig — trying to reach
# a target the attention floor alone had blown. 16 urgent
# items covers the worst live-proven case whole (the
# 11-ghost fort: 11 ghost items + last-citizen + breaking,
# VG-16) with headroom, and is far more than the decider can
# act on in one tick (max 2 actions); the hidden count is
# named, never silent, and identical briefings render once
# (see _attention_items).
MAX_ATTENTION_ITEMS = 8
MAX_HIGH_ATTENTION_ITEMS = 16
MAX_EXCEPTION_ITEMS = 8
# Throughput step E: top deferred items named per domain in the
# Work queue section (the section stays compact: one line per
# domain, so it never grows with the queue length).
MAX_WORK_QUEUE_ITEMS = 3
MAX_REPORTS = 3
# MAX_EVENTS raised 5 -> 8 on 2026-12-02 (decider information):
# the rule engine sees the last 200 bus events; the snapshot
# showed the 5 most urgent. 8 costs ~3 lines and keeps more of
# the bus window (job cancellations, mandates) in view.
MAX_EVENTS = 8
# Events-section recency window (event-replay contamination):
# a dated bus event older than this — or dated in the fort's
# future — is not current news and never renders, however
# recently it was (re)published. Replayed watch-log history
# and a previous fort's/timeline's rows left in the daemon's
# recent window are past- or future-dated against the loaded
# fort; without this filter they render as P1 deaths the
# decider cites as current (live: decision 649 "three deaths"
# on the embark fort; unit 10280's year-243 death). 14 days
# matches the planner/attention death-recency window
# (planner.DEATH_RECENT_TICKS), so the sections agree on what
# "recent" means. Undated rows (daemon lifecycle, display
# shapes) carry no fort clock and still render.
EVENTS_RECENT_TICKS = 14 * 1200
MAX_AREAS = 15
# MAX_HISTORY raised 2 -> 3 on 2026-12-02 (decider
# information): the daemon already fetches the last 3
# decisions; the renderer dropped the oldest. 3 costs one line
# and is the model's whole cross-tick failure memory.
MAX_HISTORY = 3
# History outcomes are capped at the same bound as the model's
# own reason field (decision_llm.py: reason[:300]): one long
# result must not drown the other history rows (M2, error
# surfacing: decision 640's 7,978-char designate result was
# ~2,687 accountant tokens in a single history line). The
# journal keeps the full text behind /v1/journal — this cap
# is render-time only. A verified-alternative clause is
# promoted to the front before capping
# (_promote_verified_alternative): placement failures name
# the alternative last, so a long problems list pushed it
# past the cap (decision 771: 555-char result, alternative
# at char 463) and the model never saw it.
MAX_HISTORY_OUTCOME_CHARS = 300
# The Buildings section lists every building with its id; a
# large fort has dozens, so the non-workshop / non-plot tail
# is capped (workshops and farm plots are never capped — they
# are the ids queue_job / set_farm_crop need).
MAX_OTHER_BUILDINGS = 10
# The Jobs section's queued-at-workshops line names one part
# per building with queued jobs — capped, so the section cannot
# grow with the fort's workshop count (scaling invariant).
MAX_QUEUED_BUILDINGS = 6
# Blocked goals named per entry in the Blocked section — the
# section must not grow with the planner's failure memory.
MAX_BLOCKED_ENTRIES = 5
# A blocked entry's reason is capped (M5): the verdict/action
# reason can restate the action the entry already names, so a
# long one is cut at the same bound M2 caps history outcomes
# at (~300 chars) — long enough that a postcondition reason
# with its limiting-factor clause (~200 chars) survives whole.
MAX_BLOCKED_REASON_CHARS = 300
# Stuck job types named per entry in the Stuck jobs section —
# the section must not grow with the stuck-job count (S1
# 2026-12-02: 239 GatherPlants stuck at once).
MAX_STUCK_TYPES = 5
# Job-accounting types named per entry in the Jobs section (M7):
# one line per type with churn, same shape as the by-type cap, so
# the section cannot grow with the number of job types.
MAX_ACCOUNTING_TYPES = 8
# Error surfacing M1 (loop-pattern line): a successful-but-futile
# designation repeated. Threshold 3: a single re-mark is ambiguous
# (the first designation may have failed to register, or new
# shrubs grew); at 3 the pattern is established. Grounded live:
# the S1 old gather box [70,70,55,125,125,55] was designated 12
# times ok=1 (decisions 596, 604, 606, 620, 623, 626, 627, 629,
# 632, 640, 654, 662; the brief's "16" also counts 3 failed
# designations at other z levels and one different box, which
# the detector correctly excludes); the S2 same box at z=65
# reached 5 ok=1 by decision 33 (6, 20, 21, 31, 33). The window
# is the journal's recent decisions (the daemon fetches
# LOOP_PATTERN_WINDOW rows); the recency bound keeps the line
# live only while the loop is recurring — the latest designation
# must be within the LOOP_PATTERN_RECENCY most recent decisions,
# so a loop the model already broke out of fades instead of
# nagging for a whole window (the observed re-mark gaps are at
# most 14 decisions: S1 640 -> 654, S2 6 -> 20). One line per
# repeated action, capped like MAX_STUCK_TYPES.
LOOP_PATTERN_THRESHOLD = 3
LOOP_PATTERN_WINDOW = 100
LOOP_PATTERN_RECENCY = 20
MAX_LOOP_PATTERNS = 5
# Error surfacing M3 (rejected-action lines): only the most
# recent tick's rejections render, capped at 2 lines — the
# validator's why already names what was wrong, so two lines
# are enough for the model to correct the shape; older ticks
# are history, not nagging. M4 (fallback notice): one line,
# only when the previous tick fell back.
MAX_REJECTED_LINES = 2
# Journal daemon_events rows the daemon / HTTP route fetch per
# snapshot for M3 + M4 (Journal.recent_events, newest-first).
# Rejections are rare and the previous tick's events are the
# newest few rows; 100 covers ~40 ticks at the observed event
# rate, so the fetch window cannot miss the previous tick.
MODEL_EVENT_WINDOW = 100
# Idle labor holders named per stuck type — the names are the
# evidence the jobs are unreachable, not unstaffed; more than
# three adds nothing.
MAX_STUCK_IDLE_NAMES = 3

# Sections that are never cut, in any order.
NEVER_CUT = ("attention", "header", "status", "suggestion",
             "survival")
# Sections that may compact under budget pressure but must
# never be dropped outright (snapshot-section-starvation,
# 2026-12-08): the decider's executable core. Without Stocks
# it has no food/drink numbers, without Buildings/Placement
# no verified build site (the mason's workshop was
# unexecutable for hours on 2026-12-07 for exactly this),
# without Jobs/Dig no view of work in flight. Their cut forms
# are one-liners (placement: its first lines), so keeping
# them costs tens of tokens, not thousands.
NEVER_DROP = ("stocks", "buildings", "placement", "jobs",
              "dig")


class TokenAccountant:
    """Conservative token counting + cap enforcement.

    ``count`` over-counts (3 chars/token) so a snapshot the
    accountant calls 30K is really ~22K. ``fit`` applies the cut
    order and returns the sections that survive, in order, plus
    the list of cuts applied.
    """

    def __init__(self, target: int = TARGET_TOKENS):
        self.target = target

    @staticmethod
    def count(text: str) -> int:
        """Conservative token estimate: ~3 chars per token."""
        return max(1, len(text) // 3)

    @staticmethod
    def wire_count(text: str) -> int:
        """The measured wire estimate (~4 chars/token)."""
        return estimate_tokens(text)

    def fit(self, sections: list[dict[str, Any]]
            ) -> tuple[list[dict[str, Any]], list[str]]:
        """Apply the cut order until the total is under target.

        ``sections`` is a list of {"name", "text", "priority",
        "cut"} where ``cut`` is a callable returning the compacted
        text (or "" to drop the section) and priority is the cut
        order (lower = cut first). Returns (surviving, cuts).
        Never-cut sections are never passed a cut.

        The token ladder (GLM Tier 2): the WARNING / COMPACTION /
        NEVER thresholds existed as constants but nothing enforced
        them — a snapshot of any size sailed through fit() with
        only the target cut order. Now the pre-cut total picks a
        stage, and the stage is recorded in ``cuts`` (the daemon
        journals the cuts list, so an oversize snapshot is visible
        in the journal, not silent):
        - total > WARNING_TOKENS: a WARNING entry names the
          oversize; the normal cut order still runs.
        - total > COMPACTION_TOKENS: aggressive compaction — every
          cuttable section is dropped outright (no compacted
          forms), except the NEVER_DROP core (stocks, buildings,
          placement, jobs, dig), which keeps its compact form:
          the decider without food/drink numbers or a verified
          build site cannot act at all, and the compact forms
          cost tens of tokens.
        - total > NEVER_TOKENS: the same result, marked NEVER.
        After the cut loop, if the total is still over target, a
        second pass drops the remaining cuttable sections entirely
        (NEVER_DROP sections excepted — they compact, never drop):
        a compacted form that still leaves the snapshot over
        target is not a fit. The never-cut sections are the floor:
        they alone can keep the total over target, and that is
        accepted — they are never cut by design, and Attention
        is bounded at render time (_attention_items caps both
        halves and dedupes briefings) so the floor cannot grow
        with the fort.
        """
        total = sum(self.count(s["text"]) for s in sections)
        cuts: list[str] = []
        if total <= self.target:
            return sections, cuts
        if total > WARNING_TOKENS:
            cuts.append(f"WARNING: snapshot {total} tokens exceeds "
                        f"warning threshold ({WARNING_TOKENS})")
        if total > NEVER_TOKENS:
            cuts.append(f"NEVER: snapshot {total} tokens exceeds "
                        f"never threshold ({NEVER_TOKENS}); sent "
                        "never-cut core plus compacted "
                        "never-drop sections only")
        aggressive = total > COMPACTION_TOKENS
        if aggressive:
            cuts.append(f"COMPACTION: snapshot {total} tokens "
                        f"exceeds compaction threshold "
                        f"({COMPACTION_TOKENS}); dropped every "
                        "cuttable section except the compacted "
                        "never-drop core")
        # Cut in priority order (lowest priority first).
        ordered = sorted(
            (s for s in sections if s["name"] not in NEVER_CUT),
            key=lambda s: s["priority"])
        for s in ordered:
            if total <= self.target:
                break
            old = self.count(s["text"])
            protected = s["name"] in NEVER_DROP
            if aggressive and not protected:
                new_text = ""
            elif s.get("cut") is not None:
                new_text = s["cut"]()
            else:
                # A cuttable section with no cut callable: drop it
                # rather than crash fit() (the suggestion section
                # has no cut; previously reaching it raised).
                new_text = ""
            if protected and not new_text:
                # Never-drop: a cut that returns "" (or no cut at
                # all) keeps the section's first line — the
                # headline the decider acts on — instead of
                # starving the section out entirely.
                new_text = s["text"].split("\n")[0]
            if not new_text:
                cuts.append(f"dropped {s['name']} "
                            f"({old} tokens)")
                s["text"] = ""
                s["dropped"] = True
                total -= old
            else:
                new = self.count(new_text)
                if new < old:
                    cuts.append(f"compacted {s['name']} "
                                f"({old} -> {new} tokens)")
                    s["text"] = new_text
                    total -= (old - new)
        if total > self.target:
            # Second pass: a compacted form that still leaves the
            # snapshot over target is not a fit — drop what
            # remains, in the same order. Only when the never-cut
            # floor itself fits the target: when the floor alone
            # exceeds it (a tiny test budget, or a huge attention
            # section), no dropping reaches the target, and the
            # second pass would only destroy the compacted forms
            # the design keeps (history's short form, the jobs
            # failure feedback) for nothing.
            _floor = sum(self.count(s["text"]) for s in sections
                         if s["name"] in NEVER_CUT)
            if _floor <= self.target:
                for s in ordered:
                    if total <= self.target:
                        break
                    if not s.get("text") \
                            or s["name"] in NEVER_DROP:
                        continue
                    old = self.count(s["text"])
                    cuts.append(f"dropped {s['name']} "
                                f"({old} tokens)")
                    s["text"] = ""
                    s["dropped"] = True
                    total -= old
        return [s for s in sections if s.get("text")], cuts


def _section(name: str, text: str, short: str,
             priority: int, cut=None) -> dict[str, Any]:
    return {"name": name, "text": text, "short": short,
            "priority": priority, "cut": cut}


# Display names for the degraded ("unavailable") rendering of a
# section whose builder raised: the name the model sees before
# the colon. Each matches the section's natural first line
# ("Stocks:", "Jobs:", "Work queue:", "Stuck jobs:", ...) or,
# where a section has no natural label, its section name.
_SECTION_DISPLAY = {
    "header": "Header",
    "attention": "Attention",
    "goals": "Goals",
    "status": "Status",
    "stocks": "Stocks",
    "gather": "Gather",
    "kitchen": "Kitchen",
    "materials": "Materials",
    "units": "Units",
    "entities": "Entities",
    "buildings": "Buildings",
    "dig": "Dig",
    "jobs": "Jobs",
    "stuck": "Stuck jobs",
    "blocked": "Blocked",
    "workqueue": "Work queue",
    "reports": "Reports",
    "areas": "Areas",
    "placement": "Placement",
    "trade": "Trade",
    "military": "Military",
    "levers": "Levers",
    "burrows": "Burrows",
    "flood": "Flood",
    "opportunities": "Opportunities",
    "affordances": "Affordances",
    "events": "Events",
    "history": "History",
}


def _unavailable_line(display: str, exc: Exception
                      ) -> tuple[str, str]:
    """The degraded rendering for a section whose builder raised:
    named as unavailable, never a silent empty section and never
    invented content — the same "<Name>: unavailable (<reason>)."
    shape the per-section paths already return (Stocks, Jobs,
    Kitchen, Trade, ...). The exception is named so the model
    can see why the section is blind; the message is capped so
    one long repr cannot drown the snapshot. The full
    "Type: message" goes to section_errors (journalled by the
    daemon as snapshot_error)."""
    detail = f"{type(exc).__name__}: {exc}"
    return (f"{display}: unavailable (section failed to render: "
            f"{detail[:200]}).", "unavailable")


def _cut_or_first(build: Callable[[], str], text: str) -> str:
    """A section's cut fallback: try the compact re-render; on a
    raise, fall back to the built text's first line (the
    unavailable line when the section degraded) — a cut must
    never raise out of the token accounting. The failure is not
    recorded in section_errors: the section itself rendered, so
    there is nothing degraded to journal; only its compaction
    fell back to the first line."""
    try:
        return build()
    except Exception:  # noqa: BLE001 - the cut is a compaction, never fatal
        return text.split("\n")[0]


def _jobs_cut_text(jobs_text: str) -> str:
    """The Jobs section's cut form: first line + the
    Blocked/cancelled block. The old cut kept the first line only
    ("Jobs: N active.") and dropped the failure feedback the
    comment above _jobs calls never-dropped — the model lost the
    blocked jobs' reasons exactly when the snapshot was under
    pressure. The block is the section's tail, so slicing from
    its header keeps it whole (its entries are already capped at
    MAX_EXCEPTION_ITEMS in the full text)."""
    lines = jobs_text.split("\n")
    head = lines[0] if lines else "Jobs: unavailable."
    for i, line in enumerate(lines):
        if line.strip().startswith("Blocked/cancelled:"):
            return "\n".join([head] + lines[i:])
    return head


def _header(state: dict[str, Any]) -> tuple[str, str]:
    status = state.get("status") or {}
    fort = (status.get("fort_name") or status.get("save_dir")
            or "Fort")
    date = status.get("date") or "unknown date"
    tick = status.get("year_tick")
    paused = status.get("paused")
    focus = status.get("focus")
    fps = (state.get("meta") or {}).get("fps")
    tick_txt = f"tick {tick}" if isinstance(tick, int) else "tick ?"
    parts = [f"{fort}, {date} ({tick_txt})",
             f"paused: {paused}" if paused is not None else None,
             f"focus: {focus}" if focus else None,
             f"FPS: {fps}" if fps is not None else None]
    text = " ".join(p for p in parts if p) + "."
    return text, f"{fort}, {date}"


def _attention_priority(item: dict[str, Any]) -> int:
    """An attention item's priority as an int, or 2 (low) when
    the item carries none — a malformed item degrades to the
    capped half, never to the always-shown half, and never to
    a raise."""
    priority = item.get("priority")
    if isinstance(priority, bool):
        return 2
    if isinstance(priority, int):
        return priority
    return 2


def _attention_items(items: list[dict[str, Any]],
                     live: bool = False
                     ) -> tuple[str, str]:
    """Render an already-built attention list.

    P12 (info-delivery review L12): the 8-item cap applies to
    P2/P3, so a threat-heavy tick cannot push the survival
    items out with arrivals. The P0/P1 half is capped at
    MAX_HIGH_ATTENTION_ITEMS, ranked P0 first
    (snapshot-section-starvation, 2026-12-08): uncapped, the
    per-citizen/per-hostile P1 items — each repeating the same
    briefing — grew this never-cut section without bound and
    fit() starved Stocks/Buildings/Placement/Jobs/Dig out of
    the snapshot entirely. Hidden items are named by the
    trailing count line, so the model knows the list was cut
    instead of complete; the planner's own rules still see
    the full list (this cap is render-only).

    An item with a ``briefing`` carries it inline (the situation
    briefing + its wiki references) — a few lines under its item,
    never a separate section, so a tick with no briefed items
    costs nothing. An identical briefing renders once, under
    the first item that carries it: twenty hostiles share one
    hostile briefing, and repeating it twenty times taught the
    model nothing the first copy did not. ``live`` drops the
    briefing's wiki route line (live play cannot query, and
    the briefing prose is the inlined fact the page would
    have carried).
    """
    items = [it for it in items if isinstance(it, dict)] \
        if isinstance(items, list) else []
    high = sorted(
        (it for it in items if _attention_priority(it) <= 1),
        key=_attention_priority)
    low = [it for it in items if _attention_priority(it) >= 2]
    shown_high = high[:MAX_HIGH_ATTENTION_ITEMS]
    shown = shown_high + low[:MAX_ATTENTION_ITEMS]
    hidden = len(items) - len(shown)
    hidden_high = len(high) - len(shown_high)
    if not shown:
        return "Attention: nothing needs acting on.", "0 items"
    lines = ["Attention (most urgent first):"]
    seen_briefings: set[tuple[Any, ...]] = set()
    for it in shown:
        lines.append(f"  [P{_attention_priority(it)}] "
                     f"{it.get('text') or '?'}")
        briefing = it.get("briefing")
        signature = _briefing_signature(briefing)
        if signature is not None:
            if signature in seen_briefings:
                continue
            seen_briefings.add(signature)
        lines.extend(_briefing_lines(briefing, live=live))
    if hidden_high:
        lines.append(f"  (+{hidden} more items not shown, "
                     f"including {hidden_high} urgent)")
    elif hidden:
        lines.append(f"  (+{hidden} lower-priority items not shown)")
    return "\n".join(lines), f"{len(shown)} items"


def _briefing_signature(briefing: Any) -> Optional[tuple[Any, ...]]:
    """A hashable identity for a briefing dict, or None when
    there is no briefing to dedupe. The kind names it when
    present (brief_for stamps it); otherwise the rendered
    fields + wiki slugs are the identity. Malformed values
    degrade to their repr, never a raise — a weird briefing
    renders (or not) exactly as _briefing_lines handles it,
    it just may not dedupe."""
    if not isinstance(briefing, dict) or not briefing:
        return None
    kind = briefing.get("kind")
    if isinstance(kind, str) and kind:
        # Offerings ride the briefing; two briefings of one
        # kind with different offerings must not dedupe away
        # the second offering.
        offering = briefing.get("offering")
        names: tuple[Any, ...] = ()
        if isinstance(offering, dict):
            names = tuple(
                x.get("name") for x in
                (offering.get("skills") or [])
                if isinstance(x, dict)) + tuple(
                x.get("summary") for x in
                (offering.get("lessons") or [])
                if isinstance(x, dict))
        return ("kind", kind, names)
    parts: list[Any] = []
    for key in ("what", "matters", "options", "cost"):
        value = briefing.get(key)
        parts.append(value if isinstance(value, str) else None)
    refs = briefing.get("wiki")
    slugs = tuple(
        r.get("slug") for r in refs
        if isinstance(r, dict) and isinstance(r.get("slug"), str)
    ) if isinstance(refs, list) else ()
    if not any(parts) and not slugs:
        return None
    return ("fields", *parts, slugs)


def _briefing_lines(briefing: Any,
                     live: bool = False) -> list[str]:
    """One briefed item's briefing as indented lines: what it is,
    why it matters, the options, the cost of ignoring it, and the
    wiki pages for it (slugs + the route to the full page). Empty
    when the item has no briefing. ``live`` drops the wiki route
    line: live play cannot query, and the briefing prose above it
    is the inlined fact the page would have carried.
    """
    if not isinstance(briefing, dict):
        return []
    out = []
    for label, key in (("Briefing", "what"),
                       ("Why it matters", "matters"),
                       ("Options", "options"),
                       ("Cost of ignoring", "cost")):
        text = briefing.get(key)
        if isinstance(text, str) and text:
            out.append(f"    {label}: {text}")
    offering = briefing.get("offering")
    if isinstance(offering, dict):
        for skill in offering.get("skills") or []:
            if not isinstance(skill, dict):
                continue
            steps = ", ".join(
                str(step.get("action"))
                + (f" {step.get('params')}"
                   if step.get("params") else "")
                for step in skill.get("sequence") or []
                if isinstance(step, dict))
            evidence = ""
            if skill.get("metric") and \
                    skill.get("before") is not None and \
                    skill.get("after") is not None:
                evidence = (f"; {skill['metric']} "
                            f"{skill['before']} -> "
                            f"{skill['after']}")
            out.append(
                f"    Verified skill (option, not an "
                f"instruction): {skill.get('name')} -- "
                f"{steps[:200]}"
                f" ({skill.get('successes')} live successes"
                f"{evidence})")
        for lesson in offering.get("lessons") or []:
            if isinstance(lesson, dict) and isinstance(
                    lesson.get("summary"), str):
                out.append(f"    Lesson: {lesson['summary']}")
        for line in offering.get("synthesis") or []:
            if isinstance(line, str) and line:
                out.append(f"    Synthesis: {line}")
    refs = briefing.get("wiki")
    slugs = [r.get("slug") for r in refs
             if isinstance(r, dict)
             and isinstance(r.get("slug"), str) and r.get("slug")] \
        if isinstance(refs, list) else []
    if slugs and not live:
        first = slugs[0]
        listed = ", ".join(slugs)
        out.append(
            f"    Wiki: {listed} — full page: /v1/wiki/{first} "
            f"(or search: /v1/wiki?q=<question>)")
    elif not slugs:
        # The export did not answer: say so, instead of the
        # missing Wiki line reading as "no relevant page". The
        # full verdict (which piece is missing) rides on the
        # briefing dict; the snapshot line stays one short line.
        unavailable = briefing.get("wiki_unavailable")
        if isinstance(unavailable, str) and unavailable:
            out.append(
                "    Wiki: unavailable — the local wiki export "
                "did not answer, so no wiki pages are attached; "
                "do not guess DF mechanics from memory")
    return out


def _attention(state: dict[str, Any], detector: Any,
               surface_z: Optional[int],
               loops: Optional[list[dict[str, Any]]] = None,
               trends: Optional[dict[str, Any]] = None,
               ghosts: Optional[list[dict[str, Any]]] = None,
               live: bool = False,
               offerings: Optional[dict[str, Any]] = None
               ) -> tuple[str, str]:
    items = build_attention(state, detector, surface_z=surface_z,
                            loops=loops, trends=trends, ghosts=ghosts,
                            live=live, offerings=offerings)
    return _attention_items(items, live=live)


def _survival_section(state: dict[str, Any],
                      store: Optional[Store],
                      abs_tick: Optional[int],
                      deaths: list[dict[str, Any]],
                      refuted_deaths: Any,
                      fort_save_dir: str,
                      suggestion: Optional[str]
                      ) -> tuple[str, str]:
    """The SURVIVAL block (survival-escalation, 2026-12-04):
    the one survival need the model must answer first, or ("",
    "") when nothing is survival-critical. Built from the same
    numbers the planner's rules read (state_summary, the Store
    trends, the recent diagnosed deaths with the Journal's
    refutations) so the block and the escalation ladder never
    disagree about the need. A failure degrades to no block
    (the _guard caller renders it as an unavailable line),
    never a dead snapshot."""
    from .planner import (_distressed, recent_death_needs,
                          state_summary)
    from .survival import survival_block_text
    summary = state_summary(state)
    status = state.get("status") or {}
    year = status.get("year")
    death_needs = recent_death_needs(
        deaths, refuted_deaths, abs_tick, year, fort_save_dir)
    text = survival_block_text(
        summary, trends_dict(store, abs_tick, state.get("stocks")),
        _distressed(summary), death_needs, suggestion)
    if not text:
        return "", ""
    return text, "survival emergency"


def _dying_drink_low(state: dict[str, Any]) -> bool:
    """True when drink is low enough that a dying-thirst item
    is a supply case (suggest the brew/still): at or below the
    attention warn line (20). Above it the dwarf's thirst is a
    breaking-dwarf case, not a supply case (Fikod: thirst
    65190, drink 85 in stock), and the suggestion must not
    point at brewing. A malformed stock reads as not low."""
    n = (state.get("stocks") or {}).get("drink_units")
    return type(n) is int and n <= 20


def _is_drink_item(kind: Any, text: Any) -> bool:
    """Is this attention item a drink-SUPPLY case (brew/still)?

    Keyed on the item's kind, never on a substring of its text
    (2026-12-05). The P2 distress item's own text says "check
    drink/food stocks first (the usual cause)", so a substring
    match sent a fort with 828 drink to brew on every tick — the
    live snapshot read "Suggested action: run the brew task … the
    fort is short on drink" while its own Stocks line said drink
    828 (affordance Arm B tick 2; the same item text was in Arm A).
    Only a real low-drink item, or a dying dwarf whose item names
    thirst, is a supply case. A dying dwarf with drink in stock is
    a breaking-dwarf case and keeps its own route in the caller
    (the _dying_drink_low check and the slab step) — so it still
    enters this branch, which is why it stays kind-gated here
    rather than drink-level-gated.
    """
    if kind == "low_drink":
        return True
    if kind != "dying_dwarf" or not isinstance(text, str):
        return False
    low = text.lower()
    return "drink" in low or "thirst" in low


def _is_food_item(kind: Any, text: Any) -> bool:
    """Is this attention item a food-SUPPLY case (cook/kitchen)?

    The food half of :func:`_is_drink_item`, with the same reason:
    the distress item's text mentions "drink/food stocks", and the
    old substring match made every distressed fort a cook case.
    """
    if kind == "low_food":
        return True
    if kind != "dying_dwarf" or not isinstance(text, str):
        return False
    low = text.lower()
    return "food" in low or "hunger" in low


def _dying_food_low(state: dict[str, Any]) -> bool:
    """True when edible food is low enough that a starving item
    is a supply case (suggest the cook/kitchen): at or below
    the attention warn line (15, on the eat-now count — VG-17).
    Above it the dwarf's hunger is a breaking-dwarf case, not
    a supply case. A malformed stock reads as not low."""
    from .materials import eat_now_units
    n = eat_now_units(state.get("stocks") or {},
                      state.get("items"))
    return type(n) is int and n <= 15


def _goals(goals: Optional[list[dict[str, Any]]]) -> tuple[str, str]:
    if not goals:
        return ("Goals: none recorded yet.",
                "0 goals")
    lines = ["Goals:"]
    for g in goals:
        name = g.get("name", "?")
        done = "done" if g.get("done") else "open"
        lines.append(f"  - {name} ({done}, priority "
                     f"{g.get('priority', '?')})")
    return "\n".join(lines), f"{len(goals)} goals"


def _status(state: dict[str, Any]) -> tuple[str, str]:
    status = state.get("status") or {}
    units = state.get("units") or {}
    citizens = units.get("citizens") or []
    hostiles = units.get("hostiles") or []
    # VG-14: the structural ghosts list (units.ghosts) — a
    # non-list value reads as no ghosts, never a raise. VG-15:
    # the structural dead-not-risen list (units.dead), same rule.
    ghosts = units.get("ghosts")
    ghosts = ghosts if isinstance(ghosts, list) else []
    dead = units.get("dead")
    dead = dead if isinstance(dead, list) else []
    pop = status.get("population")
    pop = pop if isinstance(pop, dict) else {}
    idle = sum(1 for c in citizens if c.get("idle"))
    # The count uses wound_count — the same field describe_unit
    # renders ("wounded (N wound(s))") — so the Population count and
    # the Units exception list can never disagree even if a record
    # carries a stale wounds list. (Run #12's review flagged a
    # count/list mismatch; the jsonl snapshots agree everywhere, so
    # the hardening is the fix: one predicate, one field.)
    wounded = sum(
        1 for c in citizens
        if (c.get("wound_count")
            if isinstance(c.get("wound_count"), int)
            and not isinstance(c.get("wound_count"), bool)
            else len(c.get("wounds") or [])) > 0)
    total = (units.get("total_active_units")
             or len(citizens) + len(ghosts) + len(dead) + len(hostiles)
             + len(units.get("wildlife") or [])
             + len(units.get("visitors") or [])
             + len(units.get("livestock") or []))
    if ghosts or dead:
        # VG-14: the citizens number is living-only (the collect
        # partitions ghosts out), and the ghosts are reported as
        # a separate count — never a single blended number a
        # ghost can inflate. VG-15: the same for the dead-not-risen.
        # The "living" qualifier appears exactly when ghosts OR
        # dead exist (it is what disambiguates the count); with
        # neither, the line is byte-identical to before. Each
        # non-empty class gets its own segment (a zero class is
        # omitted, so the VG-14 line is byte-identical when
        # there are ghosts but no dead).
        ghost_seg = f", {len(ghosts)} ghosts" if ghosts else ""
        dead_seg = f", {len(dead)} dead" if dead else ""
        text = (f"Population: {len(citizens)} living citizens "
                f"({idle} idle, {wounded} wounded)"
                f"{ghost_seg}{dead_seg}, "
                f"{pop.get('animals', 0)} animals, "
                f"{len(hostiles)} hostiles, {total} active units "
                f"(reconciled).")
        return text, (f"{len(citizens)} living citizens"
                      f"{ghost_seg}{dead_seg}, {len(hostiles)} "
                      f"hostiles")
    text = (f"Population: {len(citizens)} citizens "
            f"({idle} idle, {wounded} wounded), "
            f"{pop.get('animals', 0)} animals, "
            f"{len(hostiles)} hostiles, {total} active units "
            f"(reconciled).")
    return text, (f"{len(citizens)} citizens, {len(hostiles)} "
                  f"hostiles")


def _materials(state: dict[str, Any]) -> tuple[str, str]:
    """Exact have/need for the jobs the fort needs next (general
    material awareness, 2026-11-27; reinforced the same day): what
    each considered job/build needs, how much is on hand, and the
    exact gathering fix when short — so the model sees the numbers
    BEFORE it acts, instead of learning them from a failure. A
    line is emitted for the action being considered whether the
    material is covered or short; empty only when there is no
    next job to consider or nothing is known (the section then
    costs no tokens at all). The counts come from the same fresh
    collect as the rest of the snapshot. The table lives in
    materials.py; this only renders it."""
    from . import materials as _materials_mod
    lines = _materials_mod.requirements_for_state(state)
    if not lines:
        return "", ""
    text = "Materials (have / need for the next jobs):\n" + \
        "\n".join(f"  - {line}" for line in lines)
    return text, f"{len(lines)} requirement(s)"


def trends_dict(store: Optional[Store], tick: Optional[int],
                stocks: Any) -> dict[str, dict[str, Any]]:
    """Burn-rate trends for the four stocks, in the shape
    survival.parse_trends validates: {metric: {"level",
    "burn_rate", "days_left"}}. One copy, used by assemble()
    (attention) and the daemon's planner tick (trend rules) — the
    same numbers drive both, so the trend decision and the trend
    attention item never disagree. A Store failure degrades to {}
    (no trend rule fires, no trend item), never a crash. The
    current snapshot's stock value is passed as ``current`` (same
    rule as _stocks: a stale zero sample must not print "0.0 days
    left" while the real stock is positive)."""
    trends: dict[str, dict[str, Any]] = {}
    if store is None or not isinstance(tick, int):
        return trends
    stocks = stocks if isinstance(stocks, dict) else {}
    for metric, key in (("drink", "drink_units"),
                        ("food", "food_units"),
                        ("wood", "wood_units"),
                        ("stone", "stone_units")):
        try:
            rate = store.burn_rate(metric, tick)
            # RR4-4: days-left from REACHABLE wood/stone —
            # stranded stock does not extend the runway.
            # (Trend sampling stays headline: history series.)
            from .thread_reach import REACH_KEYS, reachable_stock
            current = (reachable_stock(stocks, key)
                       if key in REACH_KEYS
                       else stocks.get(key))
            current = (float(current)
                       if isinstance(current, (int, float))
                       and not isinstance(current, bool) else None)
            days = store.days_remaining(metric, tick, current=current)
        except Exception:  # noqa: BLE001 - no trend is "no rule"
            continue
        trends[metric] = {"level": current, "burn_rate": rate,
                          "days_left": days}
    return trends


def _stocks(state: dict[str, Any], store: Optional[Store],
            tick: Optional[int],
            gather_brewable_unmarked: Optional[int] = None,
            gather_box: Optional[Any] = None) -> tuple[str, str]:
    stocks = state.get("stocks") or {}
    if "stocks" not in state:
        return ("Stocks: unavailable (section failed to collect).",
                "unavailable")
    drink = stocks.get("drink_units")
    food = stocks.get("food_units")
    wood = stocks.get("wood_units")
    stone = stocks.get("stone_units")
    lines = []
    head = []
    # Audit #13: the food number is the usable TOTAL
    # (process-only plants included; rotten/forbidden excluded
    # by stocks.lua since 2026-12-13) and edible raw is the
    # eat-now subset of it
    # — printed as ONE entry so the two numbers' relationship is
    # stated, not left for the model to guess. "food N total"
    # alone (old collect, no edible_raw key) is still the total.
    # VG-17: the eat-now number rides in the head line so it
    # survives compaction — food_units counts process-only
    # plants and is NOT what a dwarf can eat. Only present on
    # collects new enough to carry it.
    edible_raw = stocks.get("edible_raw_units")
    edible_raw = (edible_raw if isinstance(edible_raw, int)
                  and not isinstance(edible_raw, bool) else None)
    for label, val in (("drink", drink), ("food", food),
                       ("wood", wood), ("stone", stone)):
        if val is None:
            continue
        if label == "food":
            entry = f"food {val} total"
            if edible_raw is not None:
                entry += f" (edible raw {edible_raw})"
            head.append(entry)
        elif label in ("wood", "stone"):
            # RR4-4: name stranded stock separately — the
            # bare headline read as usable reserve.
            from .thread_reach import unreachable_stock
            _unreach = unreachable_stock(
                stocks, f"{label}_units")
            if _unreach:
                head.append(
                    f"{label} {val} ({val - _unreach} "
                    f"reachable, {_unreach} unreachable)")
            else:
                head.append(f"{label} {val}")
        else:
            head.append(f"{label} {val}")
    # Brewable plants, in the head line so it survives compaction:
    # the model needs the count to decide about brewing without a
    # query turn (M1 tick 6: three brewers enabled, no brew queued,
    # no check of whether plants existed to brew). The stacks are
    # the binding number — one brew consumes one whole stack (DF
    # wiki Still page, 2026-12-03) — so they LEAD ("brewable
    # plants 9 stacks (11 plants; 1 stack = 1 brew)"): the old
    # units-first form ("brewable plants 11 (9 stacks)") made the
    # model read 11 plants as 11 brews and ask for 6 brews
    # against 9 stacks with 6 already queued (scratch decision
    # 15, tick 14966). An old collect without the stacks key
    # prints the units alone, exactly as before. The brews
    # already queued hold one stack each, so the remaining brews
    # are the fort-wide number (min(stacks, empty barrels) -
    # queued, floored at 0) — the model read the Materials
    # line's "enough for 3 more brews" per-still and doubled it
    # ("using the second Still doubles brewing capacity", same
    # decision). The ungathered field count rides here too: the
    # model never saw the ~1,029 brewable shrubs in the gather
    # box (they lived only in the daemon's gather_box_diag
    # journal rows), so a brew shortage never read as "gather".
    # The count is the daemon's live shrub probe
    # (_derive_gather_box, previous tick's — the same one-tick
    # lag the gather box itself already has); None (no probe
    # yet, or a probe error) omits the clause, never a guess.
    stacks = _brewable_plant_stacks(stocks)
    if stacks is not None:
        units = _brewable_plants(stocks)
        head.append(f"brewable plants {stacks} stacks "
                    f"({units} plants; 1 stack = 1 brew)")
        # Rotten/forbidden brewable stacks are NOT brewable (the
        # game cancels their brew with "Needs unrotten ...") and
        # no longer count in the stacks above (2026-12-05) — but
        # the model still needs to see them, or 0 brewable reads
        # as "nothing to brew from, ever" instead of "rotten
        # stock — gather fresh plants". Only present on collects
        # new enough to carry the keys.
        unusable = []
        for key, label in (("brewable_rotten_stacks", "rotten"),
                           ("brewable_forbidden_stacks", "forbidden"),
                           ("brewable_excluded_stacks",
                            "kitchen brew-forbidden")):
            val = stocks.get(key)
            if (isinstance(val, int) and not isinstance(val, bool)
                    and val > 0):
                unusable.append(f"{val} {label}")
        if unusable:
            head.append("unusable brewable stacks: "
                        + ", ".join(unusable)
                        + " — gather fresh plants or clear "
                          "the kitchen ban "
                          "(set_kitchen_exclusion enable=false)")
        from . import materials as _materials
        # Queued OR in progress (brews_held): a claimed brew
        # stays in the world job list until it starts, so the
        # queued count alone understated the held stock and the
        # model over-brewed (2026-12-05: 6 more brews against 6
        # in flight) — brews_held dedupes the claimed ones by
        # job id, so the count here is one per real brew.
        queued_brews = _materials.brews_held(state)
        barrels = stocks.get("empty_barrels")
        cap = stacks if not isinstance(barrels, int) \
            or isinstance(barrels, bool) else min(stacks, barrels)
        remaining = max(0, cap - queued_brews)
        if queued_brews:
            head.append(
                f"{queued_brews} brews already queued or in "
                f"progress — "
                f"{remaining} more brews possible (fort-wide)")
        else:
            head.append(
                f"{remaining} more brews possible (fort-wide)")
        if (isinstance(gather_brewable_unmarked, int)
                and not isinstance(gather_brewable_unmarked, bool)):
            if gather_brewable_unmarked > 0:
                clause = ("brewable ungathered in the field: "
                          f"{gather_brewable_unmarked} shrubs "
                          "across the map")
                if (isinstance(gather_box, (list, tuple))
                        and len(gather_box) == 6
                        and all(isinstance(v, int)
                                and not isinstance(v, bool)
                                for v in gather_box)):
                    box_txt = "[" + ", ".join(
                        str(v) for v in gather_box) + "]"
                    clause += (f" (gather box {box_txt} is one "
                               "11x11 patch of it, scored for "
                               "edible+brewable shrubs)")
                head.append(clause)
            elif isinstance(gather_box, (list, tuple)) \
                    and len(gather_box) == 6:
                head.append(
                    "brewable ungathered in the field: 0 "
                    "shrubs — the gather box holds edible "
                    "shrubs instead (gather for food)")
            else:
                head.append("brewable ungathered in the field: "
                            "0 shrubs — nothing left to gather")
    else:
        head.append(f"brewable plants {_brewable_plants(stocks)}")
    # Empty barrels and food stacks, same reason (reinforced
    # 2026-11-27): the barrel count is the brew bottleneck and the
    # stack count is what cooking needs (1 raw food stack per
    # meal — live 2026-12-04) — both are exact stock the model
    # needs before it acts, not a shortage flag. stocks.lua counts
    # both since 2026-11-27.
    empty_barrels = stocks.get("empty_barrels")
    if isinstance(empty_barrels, int):
        head.append(f"empty barrels {empty_barrels}")
    food_stacks = stocks.get("food_stacks")
    if isinstance(food_stacks, int):
        head.append(f"food stacks {food_stacks}")
    raw_stacks = stocks.get("raw_food_stacks")
    if isinstance(raw_stacks, int) and not isinstance(raw_stacks,
                                                      bool):
        head.append(f"raw food stacks {raw_stacks}")
    # VG-17 / audit #13: the edible-raw number now rides
    # inside the food entry above ("food N total (edible raw M)"),
    # not as a separate head entry — do not re-add it here.
    lines.append("Stocks: " + (", ".join(head) if head else "none")
                 + ".")
    # Stocks walk self-verification (stocks-probe-timeout): the
    # Lua flag fast path samples itself against the full trader
    # walk; a mismatch means the flag invariant broke and some
    # trader goods may have counted as the fort's before the
    # fast path disabled itself. Surface it — never silent.
    # Old collects without walk, and clean walks, render
    # nothing extra.
    walk = stocks.get("walk")
    mismatches = walk.get("fast_path_mismatches") \
        if isinstance(walk, dict) else None
    if (isinstance(mismatches, int)
            and not isinstance(mismatches, bool)
            and mismatches > 0):
        lines.append(
            f"  Stocks walk warning: {mismatches} sampled "
            "item(s) classified as fort stock were trader-held; "
            "stock counts this collect may include trader goods.")
    # Burn rates + days-remaining from the Store's trends. The
    # agent never computes a burn rate from a single snapshot. The
    # days-remaining uses the CURRENT snapshot's stock value, not
    # the last trend sample (a stale zero sample used to print
    # "0.0 days left" while the real stock was 39).
    if store is not None and isinstance(tick, int):
        stock_keys = {"drink": "drink_units", "food": "food_units",
                      "wood": "wood_units", "stone": "stone_units"}
        for metric, label in (("drink", "drink"),
                              ("food", "food"),
                              ("wood", "wood"),
                              ("stone", "stone")):
            rate = store.burn_rate(metric, tick)
            from .thread_reach import REACH_KEYS, reachable_stock
            _skey = stock_keys[metric]
            current = (reachable_stock(stocks, _skey)
                       if _skey in REACH_KEYS
                       else stocks.get(_skey))
            current = (float(current)
                       if isinstance(current, (int, float)) else None)
            days = store.days_remaining(metric, tick, current=current)
            if rate is None:
                continue
            if rate > 0:
                days_txt = (f", {days:.1f} days left"
                            if days is not None else
                            ", days left unknown")
                lines.append(f"  {label} is falling "
                             f"{rate:.1f}/day{days_txt}.")
            else:
                lines.append(f"  {label} is rising "
                             f"{-rate:.1f}/day.")
    by_mat = stocks.get("by_material") or []
    if by_mat:
        top = sorted(by_mat, key=lambda e: e.get("units", 0),
                     reverse=True)[:8]
        lines.append("  By material: " + ", ".join(
            f"{e.get('material')} {e.get('units')}" for e in top)
        + ".")
    short = ", ".join(head) if head else "no stocks"
    return "\n".join(lines), short


def _gather(gather_box: Any,
            gather_brewable_unmarked: Optional[int] = None
            ) -> tuple[str, str]:
    """The Gather line: the daemon's cached derived gather box,
    named every tick it exists — the box the model is supposed
    to gather from (audit finding #8).

    The Stocks head already names the box, but only inside the
    stacks-led clause: an old collect without the brewable_stacks
    key, or a partial shrub probe (count unknown), silences the
    whole clause including the box — while the planner still
    gathers from the derived box. This line is gated on the box
    itself, never on the stacks key or the count, so the box is
    named whenever the derivation says unmarked brewable shrubs
    exist. A missing or malformed box renders nothing (no line,
    no tokens), never a guessed box; an unknown or zero count
    names the box without a count claim (zero with a box is the
    partial-probe edge — the count is unknown, not zero).
    The short form is the line without its label, so a diffed
    (unchanged) section still names the box in its one-liner.
    """
    if (not isinstance(gather_box, (list, tuple))
            or len(gather_box) != 6
            or not all(isinstance(v, int)
                       and not isinstance(v, bool)
                       for v in gather_box)):
        return "", ""
    box_txt = "[" + ", ".join(str(v) for v in gather_box) + "]"
    body = f"gather plants at {box_txt} (designate_gather)"
    if (isinstance(gather_brewable_unmarked, int)
            and not isinstance(gather_brewable_unmarked, bool)
            and gather_brewable_unmarked > 0):
        body += (f" — {gather_brewable_unmarked} unmarked "
                 "brewable shrubs there.")
    else:
        body += (" — unmarked brewable shrubs there (field "
                 "count unknown).")
    return f"Gather: {body}", body


def _animals_section(animals: Any) -> tuple[str, str]:
    """The Animals section: herd + the food routes it offers.

    ``animals`` is the daemon's normalised probe_animals
    payload (previous tick's, the dig_site convention), or
    None before the first probe — None/malformed renders
    nothing, never "no animals, all fine". The lines are
    animals.summarize's guidance (grazers unpastured,
    milk/shear-ready, marked, over-capacity, surplus
    slaughter candidates), so the snapshot, GET /v1/animals
    and planner rule 2b3 all name the same routes. A herd
    with nothing actionable renders one count line.
    """
    from . import animals as _animals
    if not isinstance(animals, dict) or "animals" not in animals:
        return "", ""
    try:
        summary = _animals.summarize(animals)
    except Exception:  # noqa: BLE001 - malformed cache, no section
        return "", ""
    by_race = summary.get("by_race") or {}
    herd = ", ".join(f"{race.lower()} x{n}"
                     for race, n in sorted(by_race.items()))
    head = (f"Animals: {summary['count']} tame"
            + (f" ({herd})" if herd else "")
            + f", {summary['pasture_count']} pasture(s).")
    lines = [head] + [f"  {g}" for g in summary["guidance"]]
    short = (f"{summary['count']} tame, "
             f"{len(summary['grazers_unpastured'])} grazer(s) "
             f"unpastured, {len(summary['milk_ready'])} "
             f"milk-ready, "
             f"{len(summary['slaughter_candidates'])} surplus")
    return "\n".join(lines), short


def _ghost_line(ghosts: Any) -> str:
    """The snapshot's ghost line: count + names (VG-14).

    Ghosts are named in the snapshot itself — the attention list
    caps at 8 items, so per-ghost attention items alone cannot
    name twenty ghosts. Names are capped at 20 so a many-ghost
    fort cannot grow the section without bound. A malformed or
    empty list is "" (no line), never a raise.
    """
    if not isinstance(ghosts, list) or not ghosts:
        return ""
    names = [g.get("name") for g in ghosts
             if isinstance(g, dict)
             and isinstance(g.get("name"), str) and g["name"]]
    shown = ", ".join(names[:20])
    extra = len(names) - 20
    if extra > 0:
        shown += f", and {extra} more"
    if shown:
        return f"Ghosts ({len(ghosts)}): {shown}."
    return f"Ghosts ({len(ghosts)})."


def _dead_line(dead: Any) -> str:
    """The snapshot's dead-not-risen line: count + names (VG-15).

    The mirror of :func:`_ghost_line` for the killed citizens who
    have not risen as ghosts yet: they are dead, they are not
    citizens, and they will become ghosts — the model needs their
    names (the slab route names ghosts, and these are its next
    customers) without them ever reading as living. Same 20-name
    cap, same malformed/empty rule: "" (no line), never a raise.
    """
    if not isinstance(dead, list) or not dead:
        return ""
    names = [d.get("name") for d in dead
             if isinstance(d, dict)
             and isinstance(d.get("name"), str) and d["name"]]
    shown = ", ".join(names[:20])
    extra = len(names) - 20
    if extra > 0:
        shown += f", and {extra} more"
    if shown:
        return f"Dead — not yet risen ({len(dead)}): {shown}."
    return f"Dead — not yet risen ({len(dead)})."


def _units(state: dict[str, Any]) -> tuple[str, str]:
    from .attention import describe_unit
    if "units" not in state:
        return ("Units: unavailable (section failed to collect).",
                "unavailable")
    units = state.get("units") or {}
    citizens = units.get("citizens") or []
    ghosts = units.get("ghosts")
    ghosts = ghosts if isinstance(ghosts, list) else []
    # VG-15: the structural dead-not-risen list (units.dead) —
    # a non-list value reads as no dead, never a raise.
    dead = units.get("dead")
    dead = dead if isinstance(dead, list) else []
    # G1/VG-37 burial line: counts only, one line, only when
    # dead await burial or loose corpses exist. Built from the
    # raw sections (malformed-safe in burial.py); a failure
    # degrades to no line, never a dead snapshot.
    try:
        from .burial import burial_snapshot_line
        from .thread_reach import (reachable_stock,
                                   unreachable_stock)
        _stocks = state.get("stocks")
        _stocks = _stocks if isinstance(_stocks, dict) else {}
        _bldgs = state.get("buildings")
        _jobs = state.get("jobs")
        _burial_line = burial_snapshot_line({
            "dead_count": len(dead),
            # RR4-4 reachable corpses + stranded named.
            "corpse_units": reachable_stock(
                _stocks, "corpse_units"),
            "corpse_total": _stocks.get("corpse_units"),
            "corpse_unreachable": unreachable_stock(
                _stocks, "corpse_units"),
            "coffin_units": _stocks.get("coffin_units"),
            "buildings": (_bldgs.get("list")
                          if isinstance(_bldgs, dict) else []),
            "jobs": (_jobs.get("list")
                     if isinstance(_jobs, dict) else []),
            "manager_orders": (_jobs.get("manager_orders")
                               if isinstance(_jobs, dict)
                               else []),
        })
    except Exception:  # noqa: BLE001
        _burial_line = ""
    # R2-12 well line: urgent water security only.
    try:
        from .planner import state_summary as _summary_fn
        from .wells import well_snapshot_line
        _well_line = well_snapshot_line(_summary_fn(state))
    except Exception:  # noqa: BLE001
        _well_line = ""
    # R2-12 pump line: urgent, no well/pump only (pumps.py).
    try:
        from .planner import state_summary as _summary_fn2
        from .pumps import pump_snapshot_line
        _pump_line = pump_snapshot_line(_summary_fn2(state))
    except Exception:  # noqa: BLE001
        _pump_line = ""
    if not citizens:
        ghost_line = _ghost_line(ghosts)
        dead_line = _dead_line(dead)
        lines = [l for l in (ghost_line, dead_line,
                             _burial_line) if l]
        if lines:
            shorts = []
            if ghosts:
                shorts.append(f"{len(ghosts)} ghosts")
            if dead:
                shorts.append(f"{len(dead)} dead")
            return (f"Units: no living citizens. {' '.join(lines)}",
                    f"0 citizens, {', '.join(shorts)}")
        return "Units: no citizens.", "0 citizens"
    # Exception list only: distressed, wounded, or idle with a
    # problem — max 8, compact. The full citizen list is NEVER
    # pushed (it grows linearly with population).
    # Per-value coercion (events per-value track): a malformed
    # counters / stress dict reads as empty, a non-int counter or
    # stress level reads as 0 — one bad value drops only that
    # citizen from the exceptions list, never the snapshot.
    # Bool is not an int.
    def _counter(counters: dict[str, Any], key: str) -> int:
        value = counters.get(key, 0)
        return (value if isinstance(value, int)
                and not isinstance(value, bool) else 0)

    exceptions = []
    for c in citizens:
        counters = c.get("counters")
        if not isinstance(counters, dict):
            counters = {}
        stress = c.get("stress")
        stress = (stress.get("level", 0) if isinstance(stress, dict)
                  else 0)
        if not (isinstance(stress, int)
                and not isinstance(stress, bool)):
            stress = 0
        wounds = c.get("wounds") or []
        if (stress >= 10000 or wounds
                or _counter(counters, "thirst") >= 15000
                or _counter(counters, "hunger") >= 30000
                or _counter(counters, "sleepiness") >= 40000):
            exceptions.append(c)
    lines = [f"Units: {len(citizens)} citizens."]
    ghost_line = _ghost_line(ghosts)
    if ghost_line:
        lines.append("  " + ghost_line)
    dead_line = _dead_line(dead)
    if dead_line:
        lines.append("  " + dead_line)
    if _burial_line:
        lines.append("  " + _burial_line)
    if _well_line:
        lines.append("  " + _well_line)
    if _pump_line:
        lines.append("  " + _pump_line)
    if exceptions:
        lines.append("  Exceptions (distressed / wounded / needy):")
        for c in exceptions[:MAX_EXCEPTION_ITEMS]:
            lines.append("  - " + describe_unit(c))
        if len(exceptions) > MAX_EXCEPTION_ITEMS:
            lines.append(f"  ... and {len(exceptions) - MAX_EXCEPTION_ITEMS} more.")
    else:
        lines.append("  No citizen is distressed, wounded, or "
                     "dangerously needy.")
    # Counts by profession (bounded: top 8 professions).
    prof: dict[str, int] = {}
    for c in citizens:
        prof[c.get("profession") or "?"] = \
            prof.get(c.get("profession") or "?", 0) + 1
    top = sorted(prof.items(), key=lambda kv: -kv[1])[:8]
    lines.append("  By profession: " + ", ".join(
        f"{k} {v}" for k, v in top) + ".")
    return "\n".join(lines), (f"{len(citizens)} citizens, "
                              f"{len(exceptions)} exceptions")


def _entities(state: dict[str, Any]) -> tuple[str, str]:
    if "units" not in state:
        return ("Entities: unavailable (section failed to collect).",
                "unavailable")
    units = state.get("units") or {}
    lines = []
    # Per-race counts come per class (wildlife_by_race,
    # livestock_by_race); combine them for the summary. The live
    # collect emits them as a list of {race, count} records (sorted
    # by count); accept a dict too, for offline fixtures.
    counts: dict[str, int] = {}
    for key in ("wildlife_by_race", "livestock_by_race"):
        raw = units.get(key) or []
        pairs = ([(r.get("race"), r.get("count", 0)) for r in raw]
                 if isinstance(raw, list)
                 else raw.items())
        for race, n in pairs:
            if race:
                counts[race] = counts.get(race, 0) + (n or 0)
    total = units.get("total_active_units")
    if counts:
        lines.append("Entities by race: " + ", ".join(
            f"{k} {v}" for k, v in
            sorted(counts.items(), key=lambda kv: -kv[1])[:12])
            + ".")
    if total is not None:
        lines.append(f"  Total active units: {total} (reconciled).")
    hostiles = units.get("hostiles") or []
    if hostiles:
        lines.append("  Hostiles (in full):")
        for h in hostiles:
            pos = h.get("pos") or []
            lines.append(f"    - {h.get('race')} at "
                         f"({pos[0] if len(pos) > 0 else '?'}, "
                         f"{pos[1] if len(pos) > 1 else '?'}, "
                         f"z{pos[2] if len(pos) > 2 else '?'})")
    else:
        lines.append("  No hostiles.")
    return "\n".join(lines), (f"{total} active units, "
                              f"{len(hostiles)} hostiles")


def _building_pos(b: dict[str, Any]) -> str:
    """One building's position as "(x,y,z)": the centre when
    the collect carries it, the footprint corner otherwise,
    "(?)" when neither is readable — never a guessed tile."""
    center = b.get("center")
    if (isinstance(center, (list, tuple)) and len(center) == 3
            and all(isinstance(v, int)
                    and not isinstance(v, bool) for v in center)):
        return f"({center[0]},{center[1]},{center[2]})"
    x1, y1, z = b.get("x1"), b.get("y1"), b.get("z")
    if all(isinstance(v, int) and not isinstance(v, bool)
           for v in (x1, y1, z)):
        return f"({x1},{y1},{z})"
    return "(?)"


def _building_state(b: dict[str, Any]) -> str:
    """'built' / 'under construction' from construction_stage
    (>= 2 is built — the live Carpenter's is 3, the fake's
    completed build is 2; 0/1 is under construction), or ""
    when the collect carries no stage (stockpiles have none)."""
    stage = b.get("construction_stage")
    if not isinstance(stage, int) or isinstance(stage, bool):
        return ""
    return "built" if stage >= 2 else "under construction"


def _buildings(state: dict[str, Any]) -> tuple[str, str]:
    if "buildings" not in state:
        return ("Buildings: unavailable (section failed to collect).",
                "unavailable")
    buildings = state.get("buildings") or {}
    summary = buildings.get("summary") or []
    lst = buildings.get("list") or []
    if not summary and not lst:
        return "Buildings: none.", "0 buildings"
    # The building MAP (decider information, 2026-12-02): every
    # building the fort has, with the verified id, type, and
    # location the model needs to act on it — and nothing
    # invented. The old rendering listed workshops with ids but
    # every other type as a bare count ("Stockpile x1"), so a
    # farm plot's id never appeared anywhere in the observation
    # and the model guessed #1-#4 for set_farm_crop (S1: #1 is
    # a Stockpile, #2-#4 do not exist, the real plot is #10).
    # Workshops and farm plots are never capped — they carry
    # the ids queue_job / set_farm_crop need; the remaining
    # types are capped at MAX_OTHER_BUILDINGS with a "+N more"
    # line. The summary counts stay (a type can appear in the
    # summary with no entries in the list — e.g. beds — and the
    # count is still true). The Still and the Kitchen are named
    # explicitly when absent, so the model never has to guess
    # whether brewing or cooking is possible. The id is carried
    # because queue_job needs a building_id — M1 run #10 stalled
    # for three idle ticks ("I need the building ids for the
    # carpenter and still before I can queue bed-making or
    # brewing") because the list named the workshops but not
    # their ids. (The old return joined its single line with a
    # literal backslash-n — invisible with one line, wrong with
    # several; the join here is a real newline.)
    workshops = [b for b in lst if b.get("type") == "Workshop"]
    plots = [b for b in lst if b.get("type") == "FarmPlot"]
    others = [b for b in lst
              if b.get("type") not in ("Workshop", "FarmPlot")]
    parts: list[str] = []
    for b in workshops:
        sub = b.get("subtype") or "?"
        state_txt = _building_state(b)
        bid = b.get("id")
        label = (f"{sub} {format_id('bldg', bid)}"
                 if isinstance(bid, int) else sub)
        if state_txt:
            label += f" ({state_txt})"
        label += f" at {_building_pos(b)}"
        parts.append(label)
    if not any(b.get("subtype") == "Still" for b in workshops):
        parts.append("Still: none")
    if not any(b.get("subtype") == "Kitchen" for b in workshops):
        parts.append("Kitchen: none")
    lines = ["Buildings: " + ", ".join(parts) + "."]
    # Farm plots: id, footprint, crop — the crop is what
    # set_farm_crop needs to know (a fallow plot grows
    # nothing; the wrong crop is a wasted season). The
    # footprint (not just the centre) is the plot's extent.
    plot_parts: list[str] = []
    for b in plots:
        bid = b.get("id")
        label = (f"FarmPlot {format_id('bldg', bid)}"
                 if isinstance(bid, int) else "FarmPlot")
        state_txt = _building_state(b)
        if state_txt:
            label += f" ({state_txt})"
        x1, y1, x2, y2, z = (b.get("x1"), b.get("y1"),
                            b.get("x2"), b.get("y2"), b.get("z"))
        if all(isinstance(v, int) and not isinstance(v, bool)
               for v in (x1, y1, x2, y2, z)):
            label += f" at ({x1},{y1},{z})-({x2},{y2},{z})"
        else:
            label += f" at {_building_pos(b)}"
        crop = b.get("crop")
        label += (f", crop: {crop}"
                  if isinstance(crop, str) and crop
                  else ", crop: fallow")
        plot_parts.append(label)
    if plot_parts:
        lines.append("  Farm plots: " + ", ".join(plot_parts) + ".")
    # Other building types with their ids and positions, capped.
    other_parts: list[str] = []
    for b in others[:MAX_OTHER_BUILDINGS]:
        bid = b.get("id")
        btype = b.get("type") or "?"
        # A Civzone names its kind when the collect carries it
        # (buildings.lua zone_kind): the model must be able to
        # tell a meeting area from a pen without guessing.
        zone_kind = b.get("zone_kind")
        if btype == "Civzone" and isinstance(zone_kind, str) \
                and zone_kind:
            btype = f"Civzone ({zone_kind})"
        label = (f"{btype} {format_id('bldg', bid)}"
                 if isinstance(bid, int)
                 else f"{btype}")
        # A locked door is marked (buildings.lua's forbidden
        # field): the model must be able to tell a locked door
        # from an open one when it plans a siege defence.
        if (b.get("type") == "Door"
                and b.get("forbidden") is True):
            label += " (locked)"
        label += f" at {_building_pos(b)}"
        other_parts.append(label)
    if other_parts:
        tail = (f" ... and {len(others) - MAX_OTHER_BUILDINGS} "
                f"more" if len(others) > MAX_OTHER_BUILDINGS
                else "")
        lines.append("  Other: " + ", ".join(other_parts)
                     + tail + ".")
    # Counts by type (workshops are listed above, so the
    # Workshop summary count is not repeated).
    count_parts = []
    for e in [e for e in summary if e.get("type") != "Workshop"][:12]:
        count_parts.append(f"{e.get('type')} x{e.get('count')}")
    if count_parts:
        lines.append("  Counts: " + ", ".join(count_parts) + ".")
    # The short form is what the diffed one-liner shows when the
    # section is unchanged ("buildings: unchanged (SHORT)"). It
    # must carry the workshop subtypes, the farm plot ids and
    # their crops — not just a count: M1 run #7 tick 6 regressed
    # to asking "what the one existing building is" because the
    # one-liner said only "1 buildings" and the model had lost
    # the subtype. Positions stay out of the short (the full
    # text carries them on a changed tick).
    short_parts: list[str] = []
    for b in workshops:
        sub = b.get("subtype") or "?"
        state_txt = _building_state(b)
        bid = b.get("id")
        label = (f"{sub} {format_id('bldg', bid)}"
                 if isinstance(bid, int) else sub)
        if state_txt:
            label += f" ({state_txt})"
        short_parts.append(label)
    if not any(b.get("subtype") == "Still" for b in workshops):
        short_parts.append("Still: none")
    if not any(b.get("subtype") == "Kitchen" for b in workshops):
        short_parts.append("Kitchen: none")
    for b in plots:
        bid = b.get("id")
        label = (f"FarmPlot {format_id('bldg', bid)}"
                 if isinstance(bid, int) else "FarmPlot")
        crop = b.get("crop")
        label += (f" ({crop})"
                  if isinstance(crop, str) and crop else " (fallow)")
        short_parts.append(label)
    return "\n".join(lines), ", ".join(short_parts)


def _brewable_plants(stocks: dict[str, Any]) -> int:
    """Brewable plant units in stock — see materials.brewable_plants.
    The rule lives there so it cannot drift across the three copies
    again (2026-11-27, external review C3); surfaced in the snapshot
    so the model can decide about brewing without a query turn."""
    from . import materials as _materials
    return _materials.brewable_plants(stocks)


def _brewable_plant_stacks(stocks: dict[str, Any]) -> Optional[int]:
    """Brewable plant stacks in stock — see
    materials.brewable_plant_stacks. None on an old collect
    without the key (unknown, never zero)."""
    from . import materials as _materials
    return _materials.brewable_plant_stacks(stocks)


def _is_job_id(value: Any) -> bool:
    """A usable job id: an int, never a bool (bool is an int
    subclass — a True id would alias job 1 in the ages map)."""
    return isinstance(value, int) and not isinstance(value, bool)


def _job_ages(state: dict[str, Any], store: Optional[Store],
              tick: Optional[int]) -> dict[int, int]:
    """Ages (in game ticks) for the state's live jobs, keyed by
    job id. First-seen tracking lives in the Store (P9): the
    Store notes this tick's live ids and returns each id's age.
    No Store (or no parseable clock) means no ages — the jobs
    section renders without them, never a raise."""
    if store is None or not isinstance(tick, int):
        return {}
    jobs = state.get("jobs")
    if not isinstance(jobs, dict):
        return {}
    lst = jobs.get("list")
    if not isinstance(lst, list):
        return {}
    try:
        return store.job_ages(
            tick, [j.get("id") for j in lst
                   if isinstance(j, dict)])
    except Exception:  # noqa: BLE001 - ages are advisory
        return {}


def _building_maps(state: dict[str, Any]
                   ) -> tuple[dict[tuple[int, int, int], str],
                              dict[int, str]]:
    """Building lookups over the buildings list, from the same
    collect the snapshot was assembled from: by centre tile
    (the join a workshop job's pos needs) and by id (the join
    a decision's building_id needs). Labels are "Still bldg_10"
    (subtype, or type when there is none). A building with no
    readable id or centre is skipped, never guessed — a caller
    that finds nothing renders its id bare instead."""
    by_center: dict[tuple[int, int, int], str] = {}
    by_id: dict[int, str] = {}
    buildings = state.get("buildings")
    if not isinstance(buildings, dict):
        return by_center, by_id
    for b in buildings.get("list") or []:
        if not isinstance(b, dict):
            continue
        bid = b.get("id")
        if not isinstance(bid, int) or isinstance(bid, bool):
            continue
        sub = b.get("subtype") or b.get("type") or "building"
        label = f"{sub} {format_id('bldg', bid)}"
        by_id[bid] = label
        center = b.get("center")
        if (isinstance(center, (list, tuple)) and len(center) == 3
                and all(isinstance(v, int)
                        and not isinstance(v, bool) for v in center)):
            by_center[(center[0], center[1], center[2])] = label
    return by_center, by_id


def _queued_at_workshops(state: dict[str, Any]
                         ) -> tuple[str, str]:
    """Per-workshop queued JOB_SPECS jobs, from the jobs collect
    the daemon already has — no second collect. A workshop job's
    pos is its building's centre (act_job.lua sets it so), so
    the join is pos == building centre; a job whose pos matches
    no centre stays in the By-type line only, never
    misattributed. Returns (line, short-fragment): the line is
    "" when nothing is queued at a workshop, else "  Queued at
    workshops: Still bldg_10: brew x15; Kitchen bldg_9: cook x9." — the
    counts the model needs to stop double-queueing (S1
    2026-12-02: brew x20/x10/x18 and cook x3/x3/x3 in quick
    succession, each invisible because the By-type line lumps
    every CustomReaction together and names no building). The
    short fragment is the same content without the prefix, so
    the diffed one-liner keeps it (the same fix the Buildings
    short form got). Capped at MAX_QUEUED_BUILDINGS buildings,
    largest queues first."""
    jobs = state.get("jobs")
    if not isinstance(jobs, dict):
        return "", ""
    lst = jobs.get("list")
    if not isinstance(lst, list):
        return "", ""
    by_center, _by_id = _building_maps(state)
    if not by_center:
        return "", ""
    # Building label -> {job name: count}.
    queued: dict[str, dict[str, int]] = {}
    for j in lst:
        if not isinstance(j, dict):
            continue
        name = job_spec_name(j.get("job_type"), j.get("reaction"))
        if name is None:
            continue
        pos = j.get("pos")
        if (not isinstance(pos, (list, tuple)) or len(pos) != 3
                or not all(isinstance(v, int)
                           and not isinstance(v, bool) for v in pos)):
            continue
        label = by_center.get((pos[0], pos[1], pos[2]))
        if label is None:
            continue
        queued.setdefault(label, {})
        queued[label][name] = queued[label].get(name, 0) + 1
    if not queued:
        return "", ""
    parts = []
    for label, counts in sorted(
            queued.items(),
            key=lambda kv: (-sum(kv[1].values()), kv[0])):
        jobs_txt = ", ".join(
            f"{name} x{n}"
            for name, n in sorted(counts.items(),
                                  key=lambda kv: (-kv[1], kv[0])))
        parts.append(f"{label}: {jobs_txt}")
    total_buildings = len(parts)
    if total_buildings > MAX_QUEUED_BUILDINGS:
        parts = parts[:MAX_QUEUED_BUILDINGS]
        parts.append(f"{total_buildings - MAX_QUEUED_BUILDINGS} "
                     f"more workshops with queued jobs")
    fragment = "; ".join(parts)
    return f"  Queued at workshops: {fragment}.", fragment


def _job_accounting_lines(state: dict[str, Any],
                          store: Any = None,
                          consume: bool = True) -> list[str]:
    """M7 accounting lines for the Jobs section: one line per job
    type whose live queue is empty and whose tallies moved since
    the last render — queued vs completed vs cancelled-with-text
    vs vanished-no-text, which reconcile (queued = completed +
    cancelled + vanished) because the window only closes once
    every queued job has left. A type with live jobs renders
    nothing (its window is still open). The Store's take marks
    the returned deltas rendered when ``consume`` is true (the
    live decider's snapshot — the line fires once per window);
    a peek (consume=False, the HTTP snapshot route) renders the
    same delta without marking it, so it cannot eat the live
    decider's line. No store, or no delta, means no lines. Never
    raises: a Store failure degrades to no lines, never a dead
    snapshot."""
    if store is None:
        return []
    take = getattr(store, "take_job_accounting", None)
    if take is None:
        return []
    jobs = state.get("jobs")
    lst = jobs.get("list") if isinstance(jobs, dict) else None
    if not isinstance(lst, list):
        lst = []
    live_types = [j.get("type") for j in lst
                  if isinstance(j, dict)]
    try:
        deltas = take(live_types, consume=consume)
    except Exception:  # noqa: BLE001 - never kill the snapshot
        return []
    if not isinstance(deltas, dict):
        return []
    ordered = sorted(
        deltas.items(),
        key=lambda kv: (-_accounting_count(kv[1], "vanished"),
                        -_accounting_count(kv[1], "queued"),
                        str(kv[0])))
    lines = []
    for key, d in ordered[:MAX_ACCOUNTING_TYPES]:
        if not isinstance(d, dict):
            continue
        q = _accounting_count(d, "queued")
        c = _accounting_count(d, "completed")
        x = _accounting_count(d, "cancelled")
        v = _accounting_count(d, "vanished")
        line = (f"  Job accounting (since the queue last emptied): "
                f"{key}: {q} queued, {c} completed, "
                f"{x} cancelled with text, {v} left the queue "
                f"with no cancel announcement")
        if v:
            line += (" — do not assume queued work completes; "
                     "re-queue or verify")
        line += "."
        lines.append(line)
    return lines


def _accounting_count(delta: Any, field: str) -> int:
    """One accounting count as a non-negative int; a malformed
    delta degrades to 0, never a raise."""
    if not isinstance(delta, dict):
        return 0
    val = delta.get(field)
    if isinstance(val, bool):
        return 0
    if isinstance(val, int):
        return max(0, val)
    return 0


def _age_for(ages: dict[int, int], jid: Any) -> Optional[int]:
    """A live job's age in ticks, or None when it carries none
    usable — a bool id (bool is an int subclass, so a True id
    would alias job 1 in the ages map), a missing or string id,
    or a non-int age all mean age unknown, never a raise and
    never a guessed number. Ages are advisory: the section
    renders without them. (Pinned by
    TestJobAges.test_bool_or_string_job_id_has_no_age.)"""
    if not _is_job_id(jid):
        return None
    age = ages.get(jid)
    if isinstance(age, bool) or not isinstance(age, int):
        return None
    return age


_JOBS_UNAVAILABLE = ("Jobs: unavailable (section failed to "
                      "collect).", "unavailable")


def _jobs(state: dict[str, Any],
          job_ages: Optional[dict[int, int]] = None,
          store: Any = None,
          accounting_consume: bool = True
          ) -> tuple[str, str]:
    """The Jobs section. A malformed jobs section degrades to
    the unavailable line (the same shape the missing-section
    path returns), never a raise: the live collect never
    produces these shapes (jobs come from jobs.lua), so a
    malformed state dict means the collect itself is suspect
    and the counts cannot be trusted. One bad entry poisons
    the whole section rather than rendering counts over half
    a list — the snapshot degrades, never dies. A non-dict
    ``jobs``, a non-list ``list``, a non-dict entry, or a
    non-string type (an unhashable one would crash the
    By-type grouping) all degrade the section. Id and age
    values are different: they are advisory, so a bool or
    string id, a missing id, or a non-int age degrades only
    that job's age to unknown (see _age_for) — the section
    still renders, as the futility filter and the pinned
    bool/string-id test already require."""
    if "jobs" not in state:
        return _JOBS_UNAVAILABLE
    jobs = state.get("jobs")
    if not isinstance(jobs, dict):
        return _JOBS_UNAVAILABLE
    lst = jobs.get("list")
    if not isinstance(lst, list):
        return _JOBS_UNAVAILABLE
    ages = job_ages if isinstance(job_ages, dict) else {}
    for j in lst:
        if not isinstance(j, dict):
            return _JOBS_UNAVAILABLE
        jtype = j.get("type")
        if not isinstance(jtype, str) or not jtype:
            return _JOBS_UNAVAILABLE
    by_type: dict[str, int] = {}
    oldest_by_type: dict[str, int] = {}
    for j in lst:
        key = j.get("type") or "?"
        by_type[key] = by_type.get(key, 0) + 1
        age = _age_for(ages, j.get("id"))
        if age is not None:
            oldest_by_type[key] = max(age,
                                      oldest_by_type.get(key, 0))
    lines = [f"Jobs: {len(lst)} active."]
    if by_type:
        parts = []
        for k, v in sorted(by_type.items(), key=lambda kv: -kv[1])[:8]:
            part = f"{k} {v}"
            if k in oldest_by_type:
                part += (f" (oldest "
                         f"{oldest_by_type[k]} ticks)")
            parts.append(part)
        lines.append("  By type: " + ", ".join(parts) + ".")
    # Queued workshop jobs per building (decider-queued-backoff,
    # 2026-12-02): the By-type line above cannot tell a brew from
    # a bed, so the model could not do the arithmetic — this line
    # is what stops the double-queueing.
    queued_line, queued_short = _queued_at_workshops(state)
    if queued_line:
        lines.append(queued_line)
    # M7 job accounting: one line per type whose queue emptied
    # since the last render, with reconciling numbers (queued =
    # completed + cancelled + vanished). Rides this section — no
    # new section, per the design doc's §6.
    lines.extend(_job_accounting_lines(
        state, store, consume=accounting_consume))
    # Failure feedback (never dropped): blocked/cancelled jobs
    # with their reason. The planner's decide() surfaces these;
    # the snapshot carries the count + the first few.
    # jobs.lua emits "suspend" (job.flags.suspend); "suspended" is
    # honoured too in case another path ever enriches the records.
    # (R2-3: the old check read only "suspended", a field jobs.lua
    # never emits, so this section could never fire.)
    blocked = [j for j in lst
               if (j.get("suspend") or j.get("suspended")
                   or j.get("cancelled") or j.get("blocked"))]
    if blocked:
        lines.append(f"  Blocked/cancelled: {len(blocked)}.")
        for j in blocked[:MAX_EXCEPTION_ITEMS]:
            reason = (j.get("reason") or j.get("cancel_reason")
                      or "no reason given")
            # P9: the blocked list carries age first — a job that
            # has sat blocked for 8,843 ticks reads differently
            # from one blocked this tick (VG-18: the looping job
            # was invisible until a probe was built to see it).
            age = _age_for(ages, j.get("id"))
            ident = f"{j.get('type')}"
            if _is_job_id(j.get("id")):
                ident += f" ({format_id('job', j.get('id'))})"
            if age is not None:
                lines.append(f"    - {ident}, {age} ticks old "
                             f"({reason})")
            else:
                lines.append(f"    - {ident} ({reason})")
    # The short form is what the diffed one-liner shows when the
    # section is unchanged ("jobs: unchanged (SHORT)"). It must
    # carry the queued-at-workshops counts, not just a total: a
    # tick that changes nothing still hides the counts the model
    # needs unless the one-liner names them (the Buildings short
    # form learned the same lesson).
    short = f"{len(lst)} jobs"
    if queued_short:
        short += f"; {queued_short}"
    return "\n".join(lines), short


def _work_queue_item_text(entry: dict[str, Any]) -> str:
    """One deferred decision as short text: its imperative plus
    its priority. A malformed entry degrades to "?" with no
    priority, never a raise."""
    text = entry.get("decision") or entry.get("summary") \
        or entry.get("action") or "?"
    text = str(text).strip() or "?"
    priority = entry.get("priority")
    if isinstance(priority, int) and not isinstance(priority, bool):
        return f"{text} (P{priority})"
    return text


def _work_queue(deferred: Optional[list[dict[str, Any]]]
                ) -> tuple[str, str]:
    """The pending-work queue (throughput design Option E): the
    decisions the action cap held back this tick, compacted to
    one line per domain — counts, oldest age, top 3 items — not
    forty individual items. Ages are game ticks since the goal
    key was first seen deferred (Planner.deferred_queue); the
    list arrives in decide() order, so the top 3 per domain are
    the highest-priority ones. Bounded by construction: at most
    one line per domain (5 domains), so the section cannot grow
    with the queue length (assembler scaling invariant).
    None means no planner queue was on hand (unknown, not
    empty); an empty list means this tick deferred nothing."""
    if deferred is None:
        return ("Work queue: unavailable (no planner queue on "
                "hand).", "unavailable")
    rows = [d for d in deferred if isinstance(d, dict)]
    if not rows:
        return ("Work queue: nothing pending — every decision "
                "this tick was executed or logged.",
                "0 pending")
    by_domain: dict[str, list[dict[str, Any]]] = {}
    for d in rows:
        domain = d.get("domain")
        domain = str(domain).strip() if domain is not None else ""
        domain = domain or "?"
        by_domain.setdefault(domain, []).append(d)
    total = len(rows)
    oldest = max((_work_queue_age(d) for d in rows), default=0)
    lines = [f"Work queue: {total} pending across "
             f"{len(by_domain)} domains "
             f"(oldest {oldest} ticks)."]
    for domain, items in by_domain.items():
        age = max((_work_queue_age(d) for d in items), default=0)
        top = ", ".join(_work_queue_item_text(d)
                        for d in items[:MAX_WORK_QUEUE_ITEMS])
        lines.append(f"  {domain}: {len(items)} pending, oldest "
                     f"{age} ticks — {top}")
    return "\n".join(lines), f"{total} pending"


def work_queue_summary(
        deferred: Optional[list[dict[str, Any]]]
        ) -> Optional[dict[str, Any]]:
    """The rendered Work queue's shape, for journaling (THR-E,
    2026-12-14): pending total, oldest age, per-domain
    count/oldest — exactly what _work_queue renders from the
    same list, so a journal row can be cross-checked against
    the deferred decision rows without a live snapshot read.
    None (no queue on hand, renders unavailable) stays None,
    never zero pending. Malformed rows age from 0 and an
    unnamed domain reads "?", matching the renderer."""
    if deferred is None:
        return None
    domains: dict[str, dict[str, int]] = {}
    for row in deferred:
        if not isinstance(row, dict):
            continue
        domain = row.get("domain")
        domain = str(domain).strip() if domain is not None else ""
        entry = domains.setdefault(
            domain or "?", {"pending": 0, "oldest": 0})
        entry["pending"] += 1
        entry["oldest"] = max(entry["oldest"],
                              _work_queue_age(row))
    return {"pending": sum(e["pending"] for e in domains.values()),
            "oldest_age_ticks": max(
                (e["oldest"] for e in domains.values()), default=0),
            "domains": domains}


def _work_queue_age(entry: dict[str, Any]) -> int:
    """A deferred entry's age in game ticks, or 0 when it
    carries none (a malformed or hand-built row ages from now,
    never from a negative or string age)."""
    age = entry.get("age_ticks")
    if isinstance(age, int) and not isinstance(age, bool) \
            and age >= 0:
        return age
    return 0


def _blocked_entry_text(entry: dict[str, Any],
                        by_id: dict[int, str]) -> Optional[str]:
    """One backoff entry as the model can act on it: the action
    that failed, in the model's own terms, plus when it may be
    retried — and, when the failure recorded one, why (M5: the
    postcondition verdict's reason, carrying the M6 limiting
    factor, or the action's own reason). The goal_key alone is
    opaque for model decisions (the decider derives
    ``queue_job:<digest>`` when the model omits one), so the
    entry carries the action + kwargs that failed — the goal_key
    is never shown. A queue_job names its job, count, and
    workshop ("queue_job cook x3 at Kitchen bldg_9 — retry in 42s
    (expected 2 new cook job(s)...)"); any other action names
    itself with its kwargs compacted. The reason is capped at
    MAX_BLOCKED_REASON_CHARS (a verdict reason with its
    limiting-factor clause fits whole; longer reasons cut with
    an ellipsis; a verified alternative is promoted to the
    front before capping (finding #3)). A malformed entry
    returns None (skipped),
    never a raise; an entry with no reason renders exactly as
    before, with no empty parens."""
    action = entry.get("action")
    if not isinstance(action, str) or not action.strip():
        return None
    action = action.strip()
    retry = entry.get("retry_in_s")
    retry_txt = ""
    if isinstance(retry, int) and not isinstance(retry, bool) \
            and retry > 0:
        retry_txt = f" — retry in {retry}s"
    kwargs = entry.get("kwargs")
    if not isinstance(kwargs, dict):
        kwargs = {}
    if action == "queue_job":
        job = kwargs.get("job")
        if isinstance(job, str) and job.strip():
            detail = f"queue_job {job.strip()}"
            count = kwargs.get("count")
            if isinstance(count, int) \
                    and not isinstance(count, bool) and count > 0:
                detail += f" x{count}"
            bid = kwargs.get("building_id")
            if isinstance(bid, int) and not isinstance(bid, bool):
                label = by_id.get(bid)
                detail += (f" at {label}" if label is not None
                           else f" at building {format_id('bldg', bid)}")
            text = detail + retry_txt
        else:
            text = None
    else:
        text = None
    if text is None:
        # Generic: the action with its kwargs compacted (values
        # are rendered, never trusted as identifiers — a list or
        # dict kwarg truncates with the rest). Id kwargs render
        # in their typed form (bldg_10, job_5754), so the model
        # never sees a bare number to copy into its next reply.
        kv = ", ".join(
            f"{k}={format_id_value(action, k, v)}"
            for k, v in sorted(kwargs.items())
            if isinstance(k, str))[:80]
        if kv:
            text = f"{action} ({kv}){retry_txt}"
        else:
            text = f"{action}{retry_txt}"
    reason = entry.get("reason")
    if isinstance(reason, str) and reason.strip():
        # Same cut as History (finding #3): promote a verified
        # alternative to the front before capping, or a blocked
        # placement entry hides the site the model should use.
        reason_txt = _promote_verified_alternative(reason.strip())
        if len(reason_txt) > MAX_BLOCKED_REASON_CHARS:
            reason_txt = (reason_txt[:MAX_BLOCKED_REASON_CHARS - 3]
                          .rstrip() + "...")
        text += f" ({reason_txt})"
    return text


def _blocked(blocked: Optional[list[dict[str, Any]]],
             state: dict[str, Any]) -> tuple[str, str]:
    """The planner's backoff, for the snapshot (decider-queued-
    backoff, 2026-12-02): the goals the execute loop will refuse
    with status "backoff" — the model kept proposing them
    because it could not see them (S1 decision 544: queue_job
    cook came back "backoff", the same goal having failed 179s
    earlier). ``blocked`` is Planner.blocked_goals(): one entry
    per goal still inside its 180s backoff, with the action +
    kwargs that failed, the reason it failed when known (M5),
    and the seconds until retry. None means
    no planner backoff was on hand (unknown, not empty); an
    empty list means nothing is in backoff. Loop blocks
    (Planner._failed) are NOT repeated here — they ride the
    Attention section at priority 1 already. Capped at
    MAX_BLOCKED_ENTRIES, soonest-retry first (the planner
    sorts)."""
    if blocked is None:
        return ("Blocked: unavailable (no planner backoff on "
                "hand).", "unavailable")
    rows = [e for e in blocked if isinstance(e, dict)]
    if not rows:
        return "Blocked: nothing in backoff.", "0 blocked"
    _by_center, by_id = _building_maps(state)
    parts = []
    for e in rows[:MAX_BLOCKED_ENTRIES]:
        text = _blocked_entry_text(e, by_id)
        if text is not None:
            parts.append(text)
    if not parts:
        return (f"Blocked: {len(rows)} in backoff.",
                f"{len(rows)} blocked")
    if len(rows) > MAX_BLOCKED_ENTRIES:
        parts.append(f"{len(rows) - MAX_BLOCKED_ENTRIES} more")
    return ("Blocked: " + "; ".join(parts) + ".",
            f"{len(rows)} blocked")


def _stuck_pending(entry: dict[str, Any]) -> int:
    """A stuck-job diagnosis's pending ticks, or 0 when it
    carries none (a malformed or hand-built row ages from now,
    never from a negative or string age)."""
    pending = entry.get("pending_ticks")
    if isinstance(pending, int) and not isinstance(pending, bool) \
            and pending >= 0:
        return pending
    return 0


def _suppressed_work_label(job_type: Any, reaction: Any) -> str:
    """The work noun for a suppressed group ("brews",
    "meals") — what the model must not re-queue at the dead
    site. Falls back to "<type> jobs", never a raise."""
    if isinstance(reaction, str):
        if reaction.startswith("BREW_"):
            return "brews"
        if reaction.startswith("MAKE WOODEN"):
            return "wooden goods"
    if job_type == "PrepareMeal":
        return "meals"
    if job_type == "MakeBarrel":
        return "barrels"
    if job_type == "GatherPlants":
        return "gather jobs"
    if job_type == "FellTree":
        return "fell jobs"
    if job_type == "Dig":
        return "dig jobs"
    if isinstance(job_type, str) and job_type:
        return f"{job_type} jobs"
    return "jobs"


def _suppressed_lines(rows: list[dict[str, Any]]
                      ) -> tuple[list[str], int]:
    """The Suppressed lines for the snapshot's Stuck jobs
    section (part (b) v1, design §6.4): one line per
    (type, reaction, workshop, building) group, largest
    first, capped at MAX_STUCK_TYPES, naming the triple, the
    cause, the site, what NOT to do (do not re-queue at that
    site), and how to undo it (``resume_job``). Returns
    (lines, total suppressed jobs). A malformed entry degrades
    to its type (or "?") with an unknown site, never a raise."""
    if not rows:
        return [], 0
    by_key: dict[tuple[str, Optional[str], Optional[str],
                       Optional[int]], list[dict[str, Any]]] = {}
    for entry in rows:
        job_type = entry.get("job_type")
        job_type = job_type if isinstance(job_type, str) \
            and job_type else "?"
        reaction = entry.get("reaction")
        reaction = reaction if isinstance(reaction, str) else None
        workshop = entry.get("workshop")
        workshop = workshop if isinstance(workshop, str) \
            and workshop else None
        building_id = entry.get("building_id")
        building_id = building_id \
            if isinstance(building_id, int) \
            and not isinstance(building_id, bool) else None
        key = (job_type, reaction, workshop, building_id)
        by_key.setdefault(key, []).append(entry)
    ordered = sorted(by_key.items(),
                     key=lambda kv: (-len(kv[1]),
                                     kv[0][0], kv[0][1] or "",
                                     kv[0][2] or "",
                                     kv[0][3] if kv[0][3] is not None
                                     else -1))
    lines = []
    for (job_type, reaction, workshop, building_id), entries in \
            ordered[:MAX_STUCK_TYPES]:
        label = job_type
        if reaction:
            label += f" / {reaction}"
        causes = sorted({str(e.get("cause")) for e in entries
                         if isinstance(e.get("cause"), str)})
        cause_txt = (f" ({', '.join(causes)})" if causes else "")
        if workshop is not None and building_id is not None:
            site = f"{workshop} {format_id('bldg', building_id)}"
        elif workshop is not None:
            site = workshop
        else:
            site = "unknown site"
        work = _suppressed_work_label(job_type, reaction)
        at_site = f" at {site}" if site != "unknown site" else ""
        lines.append(
            f"Suppressed (harness): {len(entries)} {label} jobs"
            f"{at_site}{cause_txt} — the harness suspended them; "
            f"do not re-queue {work}{at_site} until the site is "
            f"reachable. Resume with resume_job if you fix the "
            f"site.")
    if len(ordered) > MAX_STUCK_TYPES:
        rest = sum(len(entries)
                   for _key, entries in ordered[MAX_STUCK_TYPES:])
        lines.append(f"  ... and {len(ordered) - MAX_STUCK_TYPES} "
                     f"more suppressed group(s) ({rest} jobs).")
    return lines, len(rows)


def _stuck_jobs(stuck: Optional[list[dict[str, Any]]],
                state: dict[str, Any],
                suppressed: Optional[list[dict[str, Any]]] = None
                ) -> tuple[str, str]:
    """The stuck jobs, for the snapshot (stuck-job visibility,
    2026-12-02): the jobs the diagnoser says no dwarf has taken
    past the stuck threshold, grouped by type with count, oldest
    age, cause, and the idle labor that could work them. ``stuck``
    is SuspendedJobDiagnoser.stuck_now(): one diagnosis dict per
    currently-stuck job (job_id, job_type, reaction, cause,
    detail, pending_ticks — see suspended_job.diagnose_job).
    None means no diagnosis was on hand (unknown, not empty);
    an empty list means nothing is stuck. The model kept
    re-designating the same gather box (S1 decisions 596/599/
    604/606) believing \"the existing GatherPlants jobs are
    working\" — they were not: 239 GatherPlants sat unassigned
    up to 9914 ticks while three herbalists stood idle, and
    the snapshot carried no trace of it. The idle-labor clause
    is the point: a stuck job with idle holders is unreachable,
    not unstaffed, so re-designating the same area cannot fix
    it. Capped at MAX_STUCK_TYPES, largest first; idle names
    capped at MAX_STUCK_IDLE_NAMES per type. A malformed entry
    degrades to its type (or \"?\") with no age, never a raise.
    ``suppressed`` is the daemon's suppression registry
    (part (b) v1, daemon.suppressed_jobs_snapshot): one dict
    per suppressed job. A suppressed job is never counted in
    the "Stuck jobs: N" total (U-7) — a job in both inputs
    renders once, under Suppressed — and the section gains a
    Suppressed line naming the (type, workshop, reaction)
    triple, the cause, the site, what not to re-queue, and how
    to undo it (``resume_job``). None means no suppression
    record was on hand; an empty list means nothing is
    suppressed, and no line renders."""
    if stuck is None:
        return ("Stuck jobs: unavailable (no stuck-job diagnosis "
                "on hand).", "unavailable")
    rows = [e for e in stuck if isinstance(e, dict)]
    suppressed_rows = [e for e in suppressed
                       if isinstance(e, dict)] \
        if isinstance(suppressed, (list, tuple)) else []
    suppressed_ids = {e.get("job_id") for e in suppressed_rows
                      if isinstance(e.get("job_id"), int)
                      and not isinstance(e.get("job_id"), bool)}
    # U-7: one job, one line — a suppressed job never counts
    # as stuck, even if the caller passed both unfiltered.
    rows = [e for e in rows
            if e.get("job_id") not in suppressed_ids]
    suppressed_text, suppressed_total = _suppressed_lines(
        suppressed_rows)
    short_suffix = (f", {suppressed_total} suppressed"
                    if suppressed_total else "")
    if not rows:
        return ("\n".join(
            ["Stuck jobs: none — no job has sat unassigned "
             "past the stuck threshold."] + suppressed_text),
            "0 stuck" + short_suffix)
    from .suspended_job import _labor_for, _labor_holders
    by_type: dict[tuple[str, Optional[str]], list[dict[str, Any]]] = {}
    for entry in rows:
        job_type = entry.get("job_type")
        job_type = job_type if isinstance(job_type, str) \
            and job_type else "?"
        reaction = entry.get("reaction")
        reaction = reaction if isinstance(reaction, str) else None
        by_type.setdefault((job_type, reaction), []).append(entry)
    total = len(rows)
    oldest = max((_stuck_pending(e) for e in rows), default=0)
    lines = [f"Stuck jobs: {total} stuck across "
             f"{len(by_type)} type(s) (oldest {oldest} ticks)."]
    ordered = sorted(by_type.items(),
                     key=lambda kv: (-len(kv[1]),
                                     kv[0][0], kv[0][1] or ""))
    for (job_type, reaction), entries in \
            ordered[:MAX_STUCK_TYPES]:
        label = job_type
        if reaction:
            label += f" / {reaction}"
        causes = sorted({str(e.get("cause")) for e in entries
                         if isinstance(e.get("cause"), str)})
        cause_txt = (f" ({', '.join(causes)})" if causes else "")
        age = max((_stuck_pending(e) for e in entries), default=0)
        line = (f"  {label}: {len(entries)} stuck, oldest "
                f"{age} ticks{cause_txt}")
        labor = _labor_for({"type": job_type,
                            "reaction": reaction})
        if labor is not None:
            holders = _labor_holders(labor, state)
            idle = [h for h in holders if h.get("idle")]
            if not holders:
                line += (f" — no citizen has the {labor} labor "
                         f"enabled")
            elif idle:
                names = ", ".join(
                    str(h.get("name") or h.get("id"))
                    for h in idle[:MAX_STUCK_IDLE_NAMES])
                if len(idle) > MAX_STUCK_IDLE_NAMES:
                    names += (f" +{len(idle) - MAX_STUCK_IDLE_NAMES} "
                              f"more")
                line += f" — {names} idle with {labor}"
            else:
                line += (f" — {len(holders)} with {labor}, "
                         f"none idle")
        lines.append(line + ".")
    if len(ordered) > MAX_STUCK_TYPES:
        rest = sum(len(entries)
                   for _key, entries in ordered[MAX_STUCK_TYPES:])
        lines.append(f"  ... and {len(ordered) - MAX_STUCK_TYPES} "
                     f"more stuck type(s) ({rest} jobs).")
    lines.append("These jobs are not running — do not re-designate "
                 "the same area expecting them to run; re-site the "
                 "job somewhere reachable, or unmark the area.")
    lines.extend(suppressed_text)
    return "\n".join(lines), f"{total} stuck{short_suffix}"


def _dig(dig_site: Optional[dict[str, Any]]) -> tuple[str, str]:
    """The derived dig site (decider information, 2026-12-02):
    what the harness will dig next — stage, stair, room box,
    deep stage — in the model's own terms. The model never saw
    this before: the snapshot had no dig section, so decision
    416's designate_dig ("Clear a 3x3 area to prepare for a
    farm plot") was a guess — the harness rewrote it to the
    derived single down-stair at (92,94,54) and the model's
    reason described work that never happened. The dig was
    well-executed but not well-informed: the model said "dig"
    and the harness chose the site, the box, and the mode.
    With the site in view the model can judge whether digging
    is the right move now, and what the dig will actually do.
    None means no site has been derived (areas not cached yet,
    or the site is exhausted) — then the model must not
    propose a dig: the validator rejects a dig with no site.
    The section is built from the daemon's cached site (the
    previous tick's, the same convention as History) — the
    stage only changes when digging progresses, so one tick of
    staleness cannot mislead it; the one exception is tick 1
    after a daemon restart, where the cold-cache warm-up
    derives before the snapshot so the first tick carries the
    site. A malformed site degrades to
    its reason string, never a raise."""
    if not isinstance(dig_site, dict):
        return ("Dig: no derived dig site — the harness has not "
                "derived one (or the site is exhausted). Do not "
                "propose a dig.", "no site")

    def _pos3(value: Any) -> str | None:
        if (isinstance(value, (list, tuple)) and len(value) == 3
                and all(isinstance(v, int)
                        and not isinstance(v, bool)
                        for v in value)):
            return f"({value[0]},{value[1]},{value[2]})"
        return None

    def _box6(value: Any) -> str | None:
        if (isinstance(value, (list, tuple)) and len(value) == 6
                and all(isinstance(v, int)
                        and not isinstance(v, bool)
                        for v in value)):
            return (f"({value[0]}..{value[3]}, "
                    f"{value[1]}..{value[4]}, z{value[2]})")
        return None

    stairs = _pos3(dig_site.get("stairs"))
    room = _box6(dig_site.get("room"))
    stage = dig_site.get("stage")
    if dig_site.get("deep") is True:
        deep_stage = dig_site.get("deep_stage")
        deep_xy = dig_site.get("deep_xy")
        xy = None
        if (isinstance(deep_xy, (list, tuple))
                and len(deep_xy) == 2):
            xy = f"({deep_xy[0]},{deep_xy[1]})"
        if deep_stage == "deep_room":
            deep_room = _box6(dig_site.get("deep_room"))
            what = (f"dig the deep room {deep_room}"
                    if deep_room else "dig the deep room")
            short = "deep room"
        elif deep_stage == "deep_upstairs":
            what = (f"up-stair at {xy} one level below the "
                    f"deep room" if xy else "up-stair below "
                    "the deep room")
            short = "deep up-stair"
        elif deep_stage == "deep_stairs":
            what = (f"down-stair at {xy} into the stone below "
                    f"the dug room" if xy else "down-stair "
                    "into the stone below the dug room")
            short = "deep down-stair"
        else:
            what = ("deep dig: the shallow room is dug out, "
                    "digging for stone below it")
            short = "deep (stage unknown)"
        text = (f"Dig (deep): {what} — the shallow room is dug "
                f"out, so the fort digs deeper for stone. "
                f"To dig, propose designate_dig with no box or "
                f"mode — the harness digs this site.")
        return text, short
    if stage == "upstairs":
        below = None
        if stairs is not None:
            parts = stairs.strip("()").split(",")
            below = f"({parts[0]},{parts[1]},{int(parts[2]) - 1})"
        what = (f"up-stair at {below} below the dug down-stair"
                if below else "up-stair below the dug down-stair")
        short = "up-stair"
    elif stage == "room":
        what = (f"dig the room {room}"
                if room else "dig the room below the stair")
        short = "room"
    else:
        what = (f"down-stair at {stairs}"
                if stairs else "down-stair on the surface")
        short = "down-stair"
    text = (f"Dig: {what} — the derived dig site. "
            f"To dig, propose designate_dig with no box or "
            f"mode — the harness digs this site.")
    reason = dig_site.get("reason")
    if isinstance(reason, str) and reason.strip():
        text += f" ({reason.strip()})"
    return text, short


#: Blocked-site / picked-out lines in the snapshot, capped —
#: the memories are bounded, but a fort that keeps failing
#: builds could still fill the section; five lines name the
#: recent blocks and the rest stay behind the memory.
MAX_BLOCKED_LINES = 5
MAX_PICKED_OUT_LINES = 5


def _placement(placement: Optional[dict[str, Any]],
               blocked_sites: Optional[list[dict[str, Any]]] = None,
               live: bool = False
               ) -> tuple[str, str]:
    """Compact placement section: verified free + reachable sites.

    The placement cache is {kind: [site, ...]} where a site is
    {pos, kind, width, height, reachable, why}. Renders a few named
    options per kind with what makes each one good (format_compact),
    token-light — the full detail (checks, blocked reasons) lives
    behind GET /v1/sites. Returns ("", short) when there are no
    verified sites, so the section is omitted, not rendered empty.
    When the cache is missing, the section says the placement is
    unavailable rather than implying no site exists.

    ``blocked_sites`` is the blocked-sites memory's live records:
    each renders as a Blocked line (site, kind, size, why it
    failed) AFTER the verified sites — the model sees what not
    to retry and builds on a verified site above instead. A
    malformed record renders nothing, never a raise.
    """
    if placement is None:
        return ("Placement: unavailable (no placement cache yet).",
                "unavailable")
    from .placement import PLACEMENT_KINDS, format_compact
    # Only real placement kinds — the cache also carries "centre"
    # and "from" (lists of ints), which are not site lists; passing
    # them to format_compact breaks it ('int' has no .get).
    by_kind = {k: v for k, v in placement.items()
               if k in PLACEMENT_KINDS
               and isinstance(v, list) and v}
    text = format_compact(by_kind)
    if not text:
        # Live play cannot query: the line names the lack and
        # nothing else — the next tick's placement refresh is the
        # live-legal route to sites, not a query.
        if live:
            return ("Placement: no verified sites on hand yet.",
                    "no verified sites")
        return ("Placement: no verified sites on hand — query "
                "/v1/sites?kind=<kind> to search.",
                "no verified sites")
    for rec in (blocked_sites or [])[:MAX_BLOCKED_LINES]:
        if not isinstance(rec, dict):
            continue
        pos = rec.get("pos") or []
        if (not isinstance(pos, (list, tuple)) or len(pos) != 3
                or not all(isinstance(v, int)
                           and not isinstance(v, bool) for v in pos)):
            continue
        kind = rec.get("kind")
        kind_txt = f" {kind}" if isinstance(kind, str) and kind \
            else ""
        width = rec.get("width")
        height = rec.get("height")
        size_txt = (f" {width}x{height}"
                    if isinstance(width, int)
                    and not isinstance(width, bool)
                    and isinstance(height, int)
                    and not isinstance(height, bool) else "")
        reason = rec.get("reason")
        reason_txt = (f" — {str(reason)[:100]}"
                      if isinstance(reason, str) and reason else "")
        text += (f"\n  Blocked — do not retry: ({pos[0]},{pos[1]},"
                 f"{pos[2]}){kind_txt}{size_txt}{reason_txt}. "
                 "Build on a verified site above.")
    # The short form is what the diffed one-liner shows when the
    # section is unchanged ("placement: unchanged (SHORT)"). A
    # bare count ("16 verified sites") loses the coordinates, and
    # M1 run #10 ticks 3 and 6 stalled asking for verified free
    # sites the model had already been given on tick 1. Carry the
    # first site per kind, compactly — the full list is in the
    # section text on a changed tick and behind /v1/sites.
    short_parts = []
    for kind in PLACEMENT_KINDS:
        sites = by_kind.get(kind) or []
        if not sites:
            continue
        p = (sites[0].get("pos") or [])
        if len(p) == 3:
            short_parts.append(f"{kind} ({p[0]},{p[1]},{p[2]})")
    short = "; ".join(short_parts) if short_parts else \
        f"{sum(len(v) for v in by_kind.values())} verified sites"
    return text, short


def _military(state: dict[str, Any]) -> tuple[str, str]:
    """Compact Military section (MILITARY.md §15.1): readiness,
    threat, wounded. Readiness is None until the phase-2
    observation lands, so the first line says the state is
    unknown, never zero. Capped by construction (3 squads, 1
    threat clause, 1 exception line). A failure in the lines is a
    short error line, never a crash — the section is advisory, the
    tick must not die on it.
    """
    from .military import military_snapshot_lines, readiness_from_state
    try:
        # The seal half of readiness, derived from the same
        # state the planner reads (readiness_from_state), so the
        # snapshot and the planner agree on whether a seal is
        # possible. Squads/forge/stocks stay unknown until the
        # phase-2 observation lands.
        lines = military_snapshot_lines(
            state, readiness=readiness_from_state(state))
    except (ValueError, TypeError) as exc:
        return (f"Military: unavailable ({exc}).", "unavailable")
    short = lines[0] if lines else "no military info"
    return "\n".join(lines), short


def _levers(state: dict[str, Any]) -> tuple[str, str]:
    """Compact Lever section (LEVER-1 wiring): one line per
    lever, capped at 5 by levers.lever_snapshot_lines (a summary
    line names the rest). A state with no levers renders as no
    levers, never a guessed state; a lever record that lacks a
    field names it unknown. A failure in the lines is a short
    error line, never a crash — the section is advisory, the
    tick must not die on it.
    """
    from .levers import lever_snapshot_lines
    try:
        lines = lever_snapshot_lines(state)
    except (ValueError, TypeError) as exc:
        return (f"Levers: unavailable ({exc}).", "unavailable")
    if not lines:
        return ("Levers: none built yet.", "no levers")
    return "\n".join(lines), lines[0]


def _burrows(state: dict[str, Any]) -> tuple[str, str]:
    """Compact Burrows section (R2-15): one line per burrow
    (capped at 3 by burrows.burrow_snapshot_lines) plus one
    line for the civilian alert — raised or none. A state
    with no burrows section renders as unavailable, never as
    "none defined" — a failed collect must not make the model
    create a shelter burrow it cannot see. A failure in the
    lines is a short error line, never a crash — the section
    is advisory, the tick must not die on it.
    """
    from .burrows import burrow_snapshot_lines
    try:
        lines = burrow_snapshot_lines(state)
    except (ValueError, TypeError) as exc:
        return (f"Burrows: unavailable ({exc}).", "unavailable")
    return "\n".join(lines), lines[0]


def _flood(state: dict[str, Any]) -> tuple[str, str]:
    """Compact Flood section (R2-14 wiring): the daemon's latest
    flood detection, via flood.flood_snapshot_lines (capped at 3
    lines by the module, per the scaling invariant). A state with
    no detection yet renders as no scan yet, never as "no flood"
    — the first slow-cadence scan has not run, so "no flood"
    would be a claim without a read. A failed detection names
    the failure. A failure in the lines is a short error line,
    never a crash — the section is advisory, the tick must not
    die on it.
    """
    from .flood import flood_snapshot_lines
    detection = state.get("flood") if isinstance(state, dict) else None
    if detection is None:
        return ("Flood: no water scan yet (the first slow-cadence "
                "scan has not run).", "no scan yet")
    try:
        lines = flood_snapshot_lines(detection)
    except (ValueError, TypeError) as exc:
        return (f"Flood: unavailable ({exc}).", "unavailable")
    if not lines:
        return ("Flood: no water in fort areas.", "no flood")
    return "\n".join(lines), lines[0]


def _kitchen(state: dict[str, Any]) -> tuple[str, str]:
    """Compact Kitchen section (VG-52): which brewable plants are
    Cook/Brew-forbidden, from the kitchen observe section.

    A state with no kitchen section renders as unavailable, never
    as \"nothing forbidden\" — a failed collect must not make the
    planner re-fire exclusions it cannot see. The brewable lists
    are capped at 8 names each (a fort could forbid many species);
    the seed-cooking ban is one number (the vanilla default is
    ~110 Cook-on-SEEDS rows). Each listed name carries its
    in-stock units from the stocks section — exclusion rows
    outlive the stock that justified them (live 2026-12-07:
    MUSHROOM_HELMET_PLUMP stayed listed after all 12u were
    forbidden), so a name with no stock reads "(0u — none in
    stock)" instead of looking live. When the stocks section is
    missing or malformed the names render bare, as before — an
    unknown stock must never invent a zero. A malformed section
    degrades to the unavailable line, never a raise — the section
    is advisory, the tick must not die on it.
    """
    if "kitchen" not in state:
        return ("Kitchen: unavailable (section failed to collect).",
                "unavailable")
    kitchen = state.get("kitchen") or {}
    if not isinstance(kitchen, dict):
        return ("Kitchen: unavailable (malformed section).",
                "unavailable")
    count = kitchen.get("count")
    count_txt = (str(count) if isinstance(count, int)
                 and not isinstance(count, bool) else "?")
    seed_ban = kitchen.get("seed_cook_ban")
    seed_txt = (f", {seed_ban} Cook on seeds (the vanilla "
                f"seed-cooking ban)"
                if isinstance(seed_ban, int)
                and not isinstance(seed_ban, bool) else "")
    other = kitchen.get("other")
    other_txt = (f", {other} other"
                 if isinstance(other, int)
                 and not isinstance(other, bool) and other else "")
    lines = [f"Kitchen: {count_txt} exclusions{seed_txt}{other_txt}."]
    brewable = kitchen.get("brewable")
    if not isinstance(brewable, list):
        brewable = []
    names_by_type = {}
    for exc_type in ("cook", "brew"):
        names_by_type[exc_type] = [
            str(e.get("plant")) for e in brewable
            if isinstance(e, dict)
            and str(e.get("type") or "").lower() == exc_type
            and isinstance(e.get("plant"), str)]
    # In-stock units per brewable species, from the stocks
    # section (materials.brewable_plant_units — the same
    # population the planner counts, so the annotation can never
    # contradict the brew reasons). A missing or malformed
    # stocks section reads as unknown: the names render bare,
    # as before, never with an invented zero.
    from . import materials as _materials
    stocks = state.get("stocks")
    if isinstance(stocks, dict) and isinstance(
            stocks.get("by_material"), list):
        units_by_plant = _materials.brewable_plant_units(
            stocks, include_excluded=True)
    else:
        units_by_plant = None

    def _annotated(name: str, verbose: bool) -> str:
        if units_by_plant is None:
            return name
        units = units_by_plant.get(name, 0)
        if units == 0 and verbose:
            return f"{name} (0u — none in stock)"
        return f"{name} ({units}u)"

    for exc_type, label in (("cook", "Cook-forbidden brewables"),
                            ("brew", "Brew-forbidden brewables")):
        names = names_by_type[exc_type]
        if names:
            shown = ", ".join(_annotated(n, True) for n in names[:8])
            more = (f" (+{len(names) - 8} more)"
                    if len(names) > 8 else "")
            lines.append(f"  {label}: {shown}{more}.")
        else:
            lines.append(f"  {label}: none.")
    cook_names = names_by_type["cook"]
    short = (f"{count_txt} exclusions"
             + (f", cook-forbidden: "
                f"{', '.join(_annotated(n, False) for n in cook_names[:4])}"
                if cook_names else ", no brewable forbidden"))
    return "\n".join(lines), short


def _clothing(state: dict[str, Any]) -> tuple[str, str]:
    """Compact Clothing section (CLOTHING.md §14.1).

    Built from the fresh collect by clothing.compute_clothing:
    cloth/thread/leather/dye counts, coverage counts with at
    most 3 named exceptions, the garment need by slot, the chain
    bottleneck in one line, which clothing workshops exist. A
    missing stocks or units section renders as unavailable,
    never as zeros — a failed collect must not read as a fort
    with no clothes. A malformed section degrades to the
    unavailable line, never a raise — the section is advisory,
    the tick must not die on it.
    """
    from .clothing import clothing_snapshot_lines, compute_clothing
    try:
        lines = clothing_snapshot_lines(compute_clothing(state))
    except (ValueError, TypeError) as exc:
        return (f"Clothing: unavailable ({exc}).", "unavailable")
    short = lines[0] if lines else "no clothing info"
    # Real newlines, not the escaped form: the cut for this
    # section splits on "\n" for the first line, and a literal
    # backslash-n made the cut a no-op (the whole 4-line text
    # survived every cut) and rendered as one line of
    # backslashes in the snapshot.
    return ("\n".join(lines), short)


def _trade(state: dict[str, Any],
           trading: Optional[dict[str, Any]]) -> tuple[str, str]:
    """Compact Trade section (TRADING.md §13.1): depot / caravan /
    broker; top 3 buy items; sell readiness.

    ``trading`` is the daemon's trading cache (buy list, sell list,
    caravan, broker, depot plan — see daemon._compute_trading), or
    None before the first compute. The buy list is the
    build_buy_list dict's ``buy`` list; the sell list is the
    build_sell_list dict's ``sell`` list, or None when uncomputed
    (the per-item value read does not exist yet — the line then
    says uncomputed, never a faked readiness). The depot plan is
    the plan_depot result from the depot derivation, or None when
    no plan exists (the line then names why, never a guessed
    site). A None cache renders as the uncomputed line,
    never as no depot. The three lines come from
    trading.trade_snapshot_lines, joined. A failure in the
    snapshot lines is a short error line, never a crash — the
    section is advisory, the tick must not die on it.
    """
    if trading is None:
        return ("Trade: uncomputed (no trading cache yet).",
                "uncomputed")
    from .trading import trade_snapshot_lines
    buy = trading.get("buy")
    buy_list = buy.get("buy") if isinstance(buy, dict) else buy
    sell = trading.get("sell")
    sell_list = sell.get("sell") if isinstance(sell, dict) else sell
    try:
        lines = trade_snapshot_lines(
            state, buy=buy_list, sell=sell_list,
            caravan=trading.get("caravan"),
            broker=trading.get("broker"),
            depot_plan=trading.get("depot_plan"),
            agreement=trading.get("agreement_presentation"))
    except (ValueError, TypeError) as exc:
        return (f"Trade: unavailable ({exc}).", "unavailable")
    short = lines[0] if lines else "no trade info"
    return "\n".join(lines), short


def _report_line(entry: Any) -> str:
    """One announcement/combat report as one line of text.

    The collect dumps the raw DFHack struct (unk_v40_1, zoom_type,
    pos, ...) alongside the named fields — printing the dict
    wastes tokens and noise. Format: [y125 t100800] It is now
    summer. A plain string is returned as-is.
    """
    if isinstance(entry, str):
        return entry
    if not isinstance(entry, dict):
        return str(entry)
    text = entry.get("text") or ""
    year = entry.get("year")
    time = entry.get("time")
    if year is not None and time is not None:
        return f"[y{year} t{time}] {text}"
    if time is not None:
        return f"[t{time}] {text}"
    return str(text)


def _report_key(entry: Any) -> tuple:
    """Identity of one report entry for dedupe: (year, time, text).
    A plain string keys on its text alone."""
    if isinstance(entry, str):
        return (None, None, entry)
    if isinstance(entry, dict):
        return (entry.get("year"), entry.get("time"),
                entry.get("text") or "")
    return (None, None, str(entry))


# Weather / season announcements are not combat. They already print
# as plain announcement lines; world.status.reports carries them too,
# so without this filter the same rain prints twice — once plain,
# once as "combat:" (run #12: "combat: [y125 t68350] It has started
# raining."). Matched on the announcement's opening words.
_WEATHER_PREFIXES = (
    "It has started raining", "It has stopped raining",
    "The weather has cleared",
    "It is now spring", "It is now summer",
    "It is now autumn", "It is now winter",
    "It has started snowing", "It has stopped snowing",
)


def _is_weather(text: str, announcement_type: Any = None) -> bool:
    """True for a weather/season announcement. The game's type
    decides when present (WEATHER_* / SEASON_* — the same names
    day_events.report_kind maps to "weather"); the opening words
    are the fallback for old collects and malformed rows."""
    if isinstance(announcement_type, str):
        name = announcement_type.strip()
        if name.startswith(("WEATHER_", "SEASON_")):
            return True
        if name:
            return False
    return any(text.startswith(p) for p in _WEATHER_PREFIXES)


def _reports(state: dict[str, Any]) -> tuple[str, str]:
    if "reports" not in state:
        return ("Reports: unavailable (section failed to collect).",
                "unavailable")
    reports = state.get("reports") or {}
    anns = reports.get("announcements") or []
    # The Lua helper names the combat reports "reports", not
    # "combat" — read the real field (the old key never fired).
    combat = reports.get("reports") or reports.get("combat") or []
    if not anns and not combat:
        return "Reports: nothing new.", "0 reports"
    lines = ["Reports:"]
    shown = {_report_key(a) for a in anns[-MAX_REPORTS:]}
    for a in anns[-MAX_REPORTS:]:
        lines.append(f"  - {_report_line(a)}")
    for c in combat[-2:]:
        # A combat line that duplicates an announcement line, or
        # that IS a weather/season announcement, is not combat —
        # skip it instead of printing the rain twice.
        if _report_key(c) in shown:
            continue
        if _is_weather(
                (c.get("text") or "") if isinstance(c, dict) else str(c),
                c.get("announcement_type") if isinstance(c, dict)
                else None):
            continue
        lines.append(f"  - combat: {_report_line(c)}")
    return "\n".join(lines), f"{len(anns)} announcements"


def _areas_list(areas: Any) -> Optional[list[dict[str, Any]]]:
    """Normalise the areas argument to a list (or None).

    Callers pass the areas list, but the spatial cache holds the
    full derivation dict (areas + graph + surface_blocks + ...);
    accepting the dict here too means a caller that passes the
    cache dict cannot break the snapshot with a KeyError from
    slicing a dict (2026-11-26).
    """
    if areas is None:
        return None
    if isinstance(areas, dict):
        return areas.get("areas")
    return areas


def _survey_age_note(survey: Optional[dict[str, Any]],
                     tick: Optional[int]) -> str:
    """"(surveyed N ticks ago)" for the survey line, or "" when no
    honest age exists: no survey, no current tick, a missing or
    non-integer derived_at_tick, or a survey derived in the future
    (a stale clock after a reload to an older save). The age is
    computed at assemble time against the snapshot's current tick,
    never stored at survey time — so it grows as the fort advances
    without a re-survey. Older than a season is marked stale, on
    the codebase's own staleness bar (survey.SEASON_TICKS — the
    same bar the server's cached-survey staleness check uses,
    server/context.py). No age claim beats a wrong one."""
    if not isinstance(survey, dict) or not isinstance(tick, int) \
            or isinstance(tick, bool):
        return ""
    derived = survey.get("derived_at_tick")
    if not isinstance(derived, int) or isinstance(derived, bool):
        return ""
    age = tick - derived
    if age < 0:
        return ""
    if age > SEASON_TICKS:
        return f" (surveyed {age} ticks ago, stale)"
    return f" (surveyed {age} ticks ago)"


def _areas(areas: Optional[list[dict[str, Any]]],
           survey: Optional[dict[str, Any]],
           tick: Optional[int] = None) -> tuple[str, str]:
    areas = _areas_list(areas)
    if areas is None:
        return ("Areas: unavailable (not derived yet).",
                "unavailable")
    lines = [f"Areas ({len(areas)}):"]
    for a in areas[:MAX_AREAS]:
        b = a["bbox"]
        lines.append(f"  - {a['name']} ({a['kind']}): "
                     f"x{b['x0']}..x{b['x1']}, y{b['y0']}..y{b['y1']}, "
                     f"z{b['z0']}..z{b['z1']}.")
    if len(areas) > MAX_AREAS:
        lines.append(f"  ... and {len(areas) - MAX_AREAS} more.")
    if isinstance(survey, dict):
        summary = survey.get("summary") or []
        if summary:
            lines.append("  Survey"
                         + _survey_age_note(survey, tick) + ": "
                         + " ".join(summary[:3]))
    else:
        lines.append("  Survey: not surveyed yet.")
    return "\n".join(lines), f"{len(areas)} areas"


# Bus-event severity -> snapshot Events priority (P0 first).
# The renderers below accept both the display shape
# ({priority, type, text}) and the raw shapes the producers
# emit: bus events ({severity, urgency, type, data}) and
# journal decision rows ({decision, reason, action, ok,
# result}). The design doc's P1 said the _history/_events
# renderers "already exist — they are just never fed": true for
# the section plumbing, not for the row shapes. Passing raw
# journal/bus rows to the old renderers printed "None: <result>"
# history lines and "[P?] <type>: " event lines with no text,
# so the renderers normalize both shapes here instead of
# requiring every caller to adapt.
_SEVERITY_PRIORITY = {"critical": 0, "warning": 1,
                      "notice": 2, "info": 3}
_URGENCY_PRIORITY = {"immediate": 0, "soon": 1,
                     "routine": 2, "low": 3}


def _event_priority(event: dict[str, Any]) -> int:
    """P0-first priority for one event row: an explicit
    ``priority`` wins, else the bus severity, else urgency."""
    priority = event.get("priority")
    if isinstance(priority, int) and not isinstance(priority, bool):
        return priority
    severity = event.get("severity")
    if isinstance(severity, str) and severity in _SEVERITY_PRIORITY:
        return _SEVERITY_PRIORITY[severity]
    urgency = event.get("urgency")
    if isinstance(urgency, str) and urgency in _URGENCY_PRIORITY:
        return _URGENCY_PRIORITY[urgency]
    return 99


def _event_text(event: dict[str, Any],
                  deaths_by_unit: Optional[dict[int, str]] = None
                  ) -> str:
    """One-line text for one event row. Display rows carry
    ``text`` directly; bus rows carry it in ``data`` (report /
    job_cancelled events) or as structured fields (job_completed,
    stock_low, new_arrival, mandate), which render as compact
    ``k=v`` pairs. Nested values are skipped, not stringified —
    a mandate's full dict lives behind /v1/journal.

    ``deaths_by_unit`` maps a unit id to the Store's diagnosed
    cause for that unit's death: a ``unit_death`` row renders
    its cause (``cause=<diagnosis>``) so the model learns WHY
    the dwarf died. A death with no Store row renders exactly
    as before — an undiagnosed death never invents a cause —
    and a malformed row or map degrades to the current line,
    never a raise.
    """
    text = event.get("text")
    if isinstance(text, str) and text.strip():
        return text.strip()[:200]
    data = event.get("data")
    if isinstance(data, dict):
        for key in ("text", "summary", "detail"):
            val = data.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()[:200]
        parts = []
        for key, val in data.items():
            if isinstance(val, (str, int, float, bool)) \
                    and val is not None:
                parts.append(f"{key}={val}")
        if event.get("type") == "unit_death" \
                and isinstance(deaths_by_unit, dict):
            uid = data.get("unit_id")
            cause = deaths_by_unit.get(uid) \
                if type(uid) is int else None
            if isinstance(cause, str) and cause.strip():
                parts.append(f"cause={cause.strip()}")
        if parts:
            return ", ".join(parts)[:200]
    return ""


def _events(events: Optional[list[dict[str, Any]]],
            deaths_by_unit: Optional[dict[int, str]] = None,
            now_abs_tick: Optional[int] = None
            ) -> tuple[str, str]:
    if not events:
        return "Events: nothing new.", "0 events"
    rows = [e for e in events if isinstance(e, dict)]
    if type(now_abs_tick) is int:
        from .events import event_absolute_tick
        rows = [e for e in rows
                if (dated := event_absolute_tick(e)) is None
                or 0 <= now_abs_tick - dated
                <= EVENTS_RECENT_TICKS]
    if not rows:
        return "Events: nothing new.", "0 events"
    # P0 first (priority ascending), most recent first.
    from .events import event_absolute_tick as _abs_tick
    ordered = sorted(
        rows, key=lambda e: (_event_priority(e),
                             -(_abs_tick(e) or 0)))[:MAX_EVENTS]
    lines = ["Events (most urgent first):"]
    for e in ordered:
        lines.append(f"  [P{_event_priority(e)}] "
                     f"{e.get('type')}: "
                     f"{_event_text(e, deaths_by_unit)}")
    return "\n".join(lines), f"{len(events)} events"


def _decision_summary(decision: dict[str, Any]) -> str:
    """One-line name for one decision row: the display shape
    carries ``summary``/``name``; a journal row carries the
    short imperative in ``decision`` (and the action name as
    the last resort)."""
    for key in ("summary", "name", "decision", "action"):
        val = decision.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return "?"


def _promote_verified_alternative(text: str) -> str:
    """Move a verified-alternative clause to the front of text
    before a length cap is applied.

    Placement failures name their verified alternative LAST
    (actions.py: "site not free: <problems>. <fix hint>.
    Verified alternative site: ..."), so a long problems list
    pushes it past the cap and the model never sees the site
    it is supposed to use (live decision 771: 555-char result,
    alternative at char 463). Promoting the clause first keeps
    the coords visible while the cap still bounds the line —
    one long result still cannot drown the section. Only the
    positive "Verified alternative site: (x,y,z)" clause is
    promoted: the "No verified alternative ..." text is a
    pointer to /v1/sites, not a site to use. Text without the
    clause, or with it already first, passes through
    unchanged. The clause is the tail of every producer, so
    everything from the marker to the end of the text is the
    clause.
    """
    marker = "Verified alternative site: ("
    idx = text.find(marker)
    if idx <= 0:
        return text
    alt = text[idx:].strip()
    rest = text[:idx].strip()
    if not rest:
        return alt
    return alt + " " + rest


def _decision_outcome(decision: dict[str, Any]) -> str:
    """One-line outcome for one decision row: the display shape
    carries ``outcome``; a journal row carries ``result`` (or
    just the ok flag when no result text was recorded)."""
    outcome = decision.get("outcome") or decision.get("result")
    if isinstance(outcome, str) and outcome.strip():
        # Render-time backstop (M2): cap each outcome at the
        # reason-field bound so one long result cannot drown
        # the history section. The journal row keeps the full
        # text; only the snapshot line is cut. A verified
        # alternative is promoted to the front before capping
        # (finding #3): it is the actionable part of a
        # placement failure, and capping the raw text cut it
        # off (decision 771).
        return _promote_verified_alternative(
            outcome.strip())[:MAX_HISTORY_OUTCOME_CHARS]
    ok = decision.get("ok")
    # The journal stores ok as INTEGER 1/0 (log_decision writes
    # `1 if ok else 0`; sqlite3 returns int, never bool), so the
    # flag test must accept ints as well as bools.
    if ok is True or ok == 1:
        return "ok"
    if ok is False or ok == 0:
        return "failed"
    return "unknown"


def detect_loop_patterns(
        decisions: Optional[list[dict[str, Any]]]
        ) -> list[dict[str, Any]]:
    """Repeated successful-but-futile designations (M1, error
    surfacing) in recent journal rows.

    Pure logic over journal decision rows, newest-first (the
    shape ``Journal.recent_decisions`` returns). Returns pattern
    dicts, most-repeated first, capped at MAX_LOOP_PATTERNS:
    {"action", "box", "count", "first_tick", "last_tick",
    "decision_ids"}.

    A pattern is one ``designate_*`` action marking the same x/y
    footprint at least LOOP_PATTERN_THRESHOLD times with ok=1.
    The grouping is the footprint (x0, y0, x1, y1), not the raw
    kwargs: live, the same area was designated at adjacent z
    levels (S1: z=54 and z=55) and with and without an explicit
    ``mark`` flag (the catalog default is mark=True), so
    raw-kwargs grouping splits one loop into four groups of
    2-4. The dig mode rides the key (a down-stair and a channel
    on one tile are different work). Only successful markings
    count: a failed designation is already surfaced by the loop
    detector / backoff, and an unmark (mark=False) is the
    opposite action. The latest designation must be within the
    LOOP_PATTERN_RECENCY most recent rows, so a loop the model
    already broke out of fades instead of nagging for a whole
    window. Malformed rows are skipped, never a raise — a bad
    journal row must not kill the tick's snapshot.
    """
    if not decisions:
        return []
    groups: dict[tuple[Any, ...], dict[str, Any]] = {}
    for idx, row in enumerate(decisions):
        if not isinstance(row, dict):
            continue
        action = row.get("action")
        if not isinstance(action, str) \
                or not action.startswith("designate_"):
            continue
        kwargs = row.get("kwargs")
        if not isinstance(kwargs, dict):
            continue
        # Only a marking counts: mark defaults True in the
        # catalog (designate_gather(box, mark=True)), so a row
        # without the flag is a mark; mark=False is an unmark.
        if kwargs.get("mark", True) is not True:
            continue
        ok = row.get("ok")
        if not (ok is True or ok == 1):
            continue
        box = kwargs.get("box")
        if (not isinstance(box, (list, tuple)) or len(box) != 6
                or any(not isinstance(v, int)
                       or isinstance(v, bool) for v in box)):
            continue
        mode = kwargs.get("mode")
        if mode is not None and not isinstance(mode, str):
            continue
        key = (action, box[0], box[1], box[3], box[4], mode)
        tick = row.get("tick")
        tick = (tick if isinstance(tick, int)
                and not isinstance(tick, bool) else None)
        row_id = row.get("id")
        row_id = (row_id if isinstance(row_id, int)
                  and not isinstance(row_id, bool) else None)
        entry = groups.get(key)
        if entry is None:
            # Newest-first order: the first row seen for a group
            # IS its latest designation, so the box and the
            # recency index are set here and never updated.
            entry = {"action": action,
                     "box": [int(v) for v in box],
                     "count": 0, "first_tick": tick,
                     "last_tick": tick, "decision_ids": [],
                     "_latest_idx": idx}
            groups[key] = entry
        entry["count"] += 1
        if tick is not None:
            if entry["first_tick"] is None \
                    or tick < entry["first_tick"]:
                entry["first_tick"] = tick
            if entry["last_tick"] is None \
                    or tick > entry["last_tick"]:
                entry["last_tick"] = tick
        if row_id is not None:
            entry["decision_ids"].append(row_id)
    patterns = []
    for entry in groups.values():
        if entry["count"] < LOOP_PATTERN_THRESHOLD:
            continue
        if entry["_latest_idx"] >= LOOP_PATTERN_RECENCY:
            continue
        entry["decision_ids"] = list(
            reversed(entry["decision_ids"]))
        del entry["_latest_idx"]
        patterns.append(entry)
    patterns.sort(key=lambda p: (-p["count"],
                                 -(p["last_tick"] or 0)))
    return patterns[:MAX_LOOP_PATTERNS]


# Per-action guidance for a loop-pattern line: what the
# re-designation cannot fix, and the correct thing, in the
# model's own terms. For designate_gather the snapshot can
# now name a concrete alternative: the daemon's cached
# derived box (the richest unmarked brewable shrubs — see
# _loop_pattern_line's gather_box), so "a different area"
# is a coordinate, not a guess. The other actions keep the
# generic advice — there is no derived alternative for
# them.
_LOOP_PATTERN_GUIDANCE = {
    "designate_gather": ("The shrubs there are already marked — "
                         "re-designating the same area adds no new "
                         "plants. Gather in a different area, or "
                         "wait for the current jobs."),
    "designate_chop": ("The trees there are already marked — "
                       "re-designating the same area adds no new "
                       "wood. Chop in a different area, or wait "
                       "for the current jobs."),
    "designate_dig": ("That site is already designated — "
                      "re-designating it adds no new work. Dig a "
                      "different site, or wait for the current "
                      "jobs."),
}


def _loop_pattern_line(pattern: dict[str, Any],
                         gather_box: Any = None) -> str:
    """One LOOP line for one detected pattern: what (the repeated
    designation + count), why (the area is already marked — a
    re-mark adds nothing), and the correct thing (a different
    area, or wait). A malformed pattern renders as "" (skipped
    by _history), never a raise.

    ``gather_box`` is the daemon's cached derived gather box
    (the previous tick's _derive_gather_box — the richest
    unmarked brewable shrubs). For a designate_gather pattern
    it names the concrete alternative area, so the model has
    coordinates to use instead of re-marking the same box
    while claiming "a new area" (live S2 decisions 505/507/
    508/510). It renders only when it is a well-formed 6-int
    box DIFFERENT from the looped box: None (no derivation
    yet, or no unmarked brewable shrubs), malformed, or equal
    to the looped box renders the generic guidance with no
    alternative — never a stale box, never a guess. Other
    actions never get a gather alternative."""
    action = pattern.get("action")
    box = pattern.get("box")
    count = pattern.get("count")
    if (not isinstance(action, str) or not action
            or not isinstance(box, list) or len(box) != 6
            or any(not isinstance(v, int)
                   or isinstance(v, bool) for v in box)
            or not isinstance(count, int)
            or isinstance(count, bool) or count < 1):
        return ""
    first_tick = pattern.get("first_tick")
    since = (f" since tick {first_tick}"
             if isinstance(first_tick, int)
             and not isinstance(first_tick, bool) else "")
    guidance = _LOOP_PATTERN_GUIDANCE.get(
        action,
        "That area is already designated — re-designating it "
        "adds no new work. Try a different area, or wait for "
        "the current jobs.")
    box_text = "[" + ", ".join(str(v) for v in box) + "]"
    line = (f"  LOOP: {action} {box_text} has been designated "
            f"{count} times{since}. {guidance}")
    if action == "designate_gather" and isinstance(
            gather_box, (list, tuple)) and len(gather_box) == 6 \
            and all(isinstance(v, int)
                    and not isinstance(v, bool)
                    for v in gather_box) \
            and list(gather_box) != box:
        alt_text = "[" + ", ".join(str(v) for v in gather_box) + "]"
        line += (f" Try {alt_text} instead — the richest "
                 f"unmarked brewable shrubs are there.")
    return line


#: Designate action -> the DF job type it spawns (jobs.lua
#: renders ``type`` as ``df.job_type[...]``, so these are the
#: enum names). Gather/chop from ``actions._PLANT_JOBS``
#: ({"tree": "FellTree", "shrub": "GatherPlants"}); dig
#: spawns Dig jobs. An action with no entry here has no
#: measurable futility half and never renders a line —
#: production repeats (queue_job brew) stay out by
#: construction. Ported from B's render-time evaluation
#: (error-surfacing-m1 worktree, _pattern_lines); the
#: detector, the line format, and the daemon wiring stay A's.
SPAWNED_JOB_TYPE = {
    "designate_gather": "GatherPlants",
    "designate_chop": "FellTree",
    "designate_dig": "Dig",
}


def _futile_loop_patterns(
        patterns: Optional[list[dict[str, Any]]],
        state: dict[str, Any],
        job_ages: Optional[dict[int, int]] = None
        ) -> list[dict[str, Any]]:
    """The patterns that are actually futile: the render-time
    futility half (M1 follow-up). A pattern renders only when
    its spawned job type (``SPAWNED_JOB_TYPE``) has live jobs
    whose oldest age is past ``STUCK_AFTER_TICKS`` — the same
    stale bar the Stuck section uses, so the two sections can
    never disagree about what "not draining" means. A pattern
    with no spawned mapping (a production repeat like
    ``queue_job`` brew) renders nothing: a count alone cannot
    tell a loop from production. A pattern whose queue drained
    (no live jobs of that type, or all young) renders nothing:
    the repeats worked. No live jobs list, or no ages, means
    no evidence — no line, never a guessed one. Never raises:
    a failure degrades to no lines, never a dead snapshot.
    ``job_ages`` is the same first-seen ages ``assemble``
    computes once for the Jobs section, so the check reads the
    same collect the snapshot was assembled from."""
    try:
        from .suspended_job import STUCK_AFTER_TICKS
        if not patterns:
            return []
        jobs = state.get("jobs")
        lst = jobs.get("list") if isinstance(jobs, dict) else None
        if not isinstance(lst, list):
            return []
        ages = job_ages or {}
        live: dict[str, list[int]] = {}
        for j in lst:
            if not isinstance(j, dict):
                continue
            jtype = j.get("type")
            if not isinstance(jtype, str) or not jtype:
                continue
            if _is_job_id(j.get("id")):
                live.setdefault(jtype, []).append(j.get("id"))
        futile = []
        for p in patterns:
            if not isinstance(p, dict):
                continue
            action = p.get("action")
            if not isinstance(action, str) or not action:
                continue
            job_type = SPAWNED_JOB_TYPE.get(action)
            if job_type is None:
                continue
            ids = live.get(job_type) or []
            if not ids:
                continue
            known = [a for a in (ages.get(i) for i in ids)
                     if isinstance(a, int)
                     and not isinstance(a, bool)]
            oldest = max(known) if known else 0
            if oldest <= STUCK_AFTER_TICKS:
                continue
            futile.append(p)
        return futile[:MAX_LOOP_PATTERNS]
    except Exception:  # noqa: BLE001 - never kill the snapshot
        return []


def recent_rejected_actions(
        events: Optional[list[dict[str, Any]]],
        tick: Any) -> list[dict[str, Any]]:
    """The previous tick's rejected model actions (M3, error
    surfacing), parsed from journal daemon_events rows.

    ``events`` is ``Journal.recent_events`` output
    (newest-first); ``tick`` is the previous tick — the latest
    decision row's tick, per the previous-tick convention
    (design §6). Returns [{"action", "why", "tick"}] for the
    ``model_action_rejected`` rows at exactly that tick, in
    chronological order, capped at MAX_REJECTED_LINES (the
    last ones — the design's "last 1-2"). A rejection from
    any older tick renders nothing: a stale error never nags.
    The event detail is the validator's own string
    ("{action}: {why}", decision_llm._reject) — parsed here,
    never re-decided. Malformed rows are skipped, never a
    raise — a bad journal row must not kill the tick's
    snapshot.
    """
    if (not events or not isinstance(tick, int)
            or isinstance(tick, bool)):
        return []
    out: list[dict[str, Any]] = []
    for ev in events:
        if not isinstance(ev, dict):
            continue
        if ev.get("kind") != "model_action_rejected":
            continue
        ev_tick = ev.get("tick")
        if (not isinstance(ev_tick, int)
                or isinstance(ev_tick, bool) or ev_tick != tick):
            continue
        detail = ev.get("detail")
        if not isinstance(detail, str) or not detail.strip():
            continue
        action, sep, why = detail.partition(": ")
        if not sep or not action.strip() or not why.strip():
            continue
        out.append({"action": action.strip(),
                    "why": why.strip(), "tick": tick})
    out.reverse()
    return out[-MAX_REJECTED_LINES:]


def previous_tick_fallback(
        decisions: Optional[list[dict[str, Any]]],
        events: Optional[list[dict[str, Any]]]
        ) -> Optional[dict[str, Any]]:
    """The previous tick's model failure (M4, error surfacing),
    or None when the previous tick did not fall back.

    The anchor is the latest decision row: decider "rule" with
    a fallback_reason that is a model-failure error class
    proves the tick fell back from the model (a "decider_rule"
    row means the rule engine is the configured decider and
    the model was never attempted — not a failure, no notice;
    a "safety_net" row means a rule guardrail fired alongside
    a successful model tick — not a failure either; an
    "llm:..." row means the model decided). The detail
    comes from the tick-matched ``model_failure`` event
    ("{error_class}: {detail}", decision_llm._fail); when no
    event matches (fetch window, or a tick the journal never
    logged), the class from the decision row still renders —
    the row alone proves the fallback, the detail is a
    nice-to-have. Malformed rows are skipped, never a raise.
    """
    rows = ([d for d in decisions if isinstance(d, dict)]
            if decisions else [])
    if not rows:
        return None
    latest = rows[-1]
    if latest.get("decider") != "rule":
        return None
    reason = latest.get("fallback_reason")
    if (not isinstance(reason, str) or not reason.strip()
            or reason in ("decider_rule", "safety_net")):
        return None
    tick = latest.get("tick")
    detail = ""
    if (events and isinstance(tick, int)
            and not isinstance(tick, bool)):
        for ev in events:
            if not isinstance(ev, dict):
                continue
            if ev.get("kind") != "model_failure":
                continue
            ev_tick = ev.get("tick")
            if (not isinstance(ev_tick, int)
                    or isinstance(ev_tick, bool)
                    or ev_tick != tick):
                continue
            raw = ev.get("detail")
            if not isinstance(raw, str) or not raw.strip():
                break
            cls, sep, det = raw.strip().partition(": ")
            if sep and cls.strip() == reason:
                detail = det.strip()
            break
    return {"error_class": reason, "detail": detail, "tick": tick}


def previous_tick_dig_rewrite(
        events: Optional[list[dict[str, Any]]],
        tick: Any) -> Optional[dict[str, Any]]:
    """The previous tick's dig rewrite (M10, error surfacing),
    or None when the previous tick's dig was not rewritten.

    ``events`` is ``Journal.recent_events`` output
    (newest-first); ``tick`` is the previous tick — the
    latest decision row's tick, the same anchor M3/M4 use.
    Returns {"action", "site", "mode", "tick"} for the
    ``dig_rewritten`` row at exactly that tick, or None. The
    event detail is the validator's own string
    ("{action} re-sited to {site} ({mode})",
    decision_llm._validate) — parsed here, never re-decided.
    A rewrite from any older tick renders nothing: a stale
    note never nags. Malformed rows are skipped, never a
    raise — a bad journal row must not kill the tick's
    snapshot.
    """
    if (not events or not isinstance(tick, int)
            or isinstance(tick, bool)):
        return None
    for ev in events:
        if not isinstance(ev, dict):
            continue
        if ev.get("kind") != "dig_rewritten":
            continue
        ev_tick = ev.get("tick")
        if (not isinstance(ev_tick, int)
                or isinstance(ev_tick, bool) or ev_tick != tick):
            continue
        detail = ev.get("detail")
        if not isinstance(detail, str) or not detail.strip():
            continue
        action, sep, rest = detail.strip().partition(
            " re-sited to ")
        if not sep or not action.strip() or not rest.strip():
            continue
        if not rest.endswith(")"):
            continue
        site, _, mode = rest[:-1].rpartition(" (")
        if not site.strip() or not mode.strip():
            continue
        return {"action": action.strip(), "site": site.strip(),
                "mode": mode.strip(), "tick": tick}
    return None


def _dig_rewrite_line(rewrite: dict[str, Any]) -> str:
    """The one-line dig-rewrite note (M10): what happened
    (the model's dig was re-sited), why (the harness owns
    the dig plan), and the correct form (propose
    designate_dig with no box, read the Dig section). The
    derived site rides the line so the model can see what
    WILL happen — the same site the Dig section shows. A
    malformed rewrite renders as "" (skipped by assemble),
    never a raise.
    """
    if not isinstance(rewrite, dict):
        return ""
    site = rewrite.get("site")
    mode = rewrite.get("mode")
    if (not isinstance(site, str) or not site.strip()
            or not isinstance(mode, str) or not mode.strip()):
        return ""
    return (f"  Your dig was re-sited to the derived site "
            f"{site.strip()} ({mode.strip()}) — the harness "
            f"owns the dig plan; propose designate_dig with "
            f"no box and read the Dig section.")


#: A wrong-building rejection's why, as the validator writes it
#: (decision_llm._bad_building_id): "building bldg_<n> is a
#: {type}, not a {want}".
_BUILDING_REJECTION_RE = re.compile(
    r"^building (bldg_\d+) is a (.+), not a (.+)$")


def _rejected_guidance(why: str,
                       buildings: Any) -> str:
    """The correct-form clause for one rejection why (M3): what
    the model should do instead, in the snapshot's own terms.
    Most validator whys already carry their correct form
    ("use the catalog action", "use an id from the snapshot's
    Buildings section") and get nothing appended; the ones that
    only state the problem get the fix. A wrong-building why
    names the correct id when the fort has exactly one building
    of the wanted type (the S1 shape: set_farm_crop on #1, a
    Stockpile, while the only FarmPlot is #10) — with several
    candidates, or none, it points at the Buildings section
    instead of guessing. An unrecognised why gets "" — the why
    renders verbatim, never a guessed fix.
    """
    match = _BUILDING_REJECTION_RE.match(why)
    if match is not None:
        want = match.group(3)
        ids: list[int] = []
        if isinstance(buildings, list):
            for b in buildings:
                if not isinstance(b, dict):
                    continue
                if b.get("type") != want:
                    continue
                bid = b.get("id")
                if isinstance(bid, int) and not isinstance(
                        bid, bool):
                    ids.append(bid)
        if len(ids) == 1:
            return f"; the {want} is {format_id('bldg', ids[0])}. Use that id."
        return (f" — use a {want} id from the Buildings "
                f"section.")
    if why.startswith(
            "query actions are not available in live play"):
        return " Use a catalog action instead."
    if why.startswith("unknown composed task"):
        return (" Use a task name from the catalog tasks "
                "list, e.g. task:brew.")
    if why == "unknown action":
        return (" Use only the catalog actions listed in the "
                "prompt.")
    if why.startswith("unknown parameter(s)"):
        return (" Use only the parameters the catalog lists "
                "for this action.")
    if why.startswith("missing required parameter(s)"):
        return (" Include the missing parameter(s) from the "
                "catalog entry for this action.")
    if (why.startswith("no derived dig site")
            or why.startswith("derived dig site has no")
            or why.startswith("deep dig site has no")):
        return (" Dig only when the Dig section shows a derived "
                "site; propose designate_dig with no box.")
    return ""


def _rejected_action_line(rejected: dict[str, Any],
                          buildings: Any = None) -> str:
    """One REJECTED line for one rejected action (M3): what
    (the action), why (the validator's why), and the correct
    form (the guidance clause). A malformed rejection renders
    as "" (skipped by _history), never a raise.
    """
    if not isinstance(rejected, dict):
        return ""
    action = rejected.get("action")
    why = rejected.get("why")
    if (not isinstance(action, str) or not action.strip()
            or not isinstance(why, str) or not why.strip()):
        return ""
    why_text = why.strip()
    guidance = _rejected_guidance(why_text, buildings)
    # Sentence guidance (" Use a catalog action instead.")
    # needs a full stop after the why; clause guidance ("; the
    # FarmPlot is bldg_10 ...", " — use a FarmPlot id ...")
    # attaches directly to it.
    if (guidance.startswith(" ")
            and not guidance.startswith(" —")
            and not why_text.endswith((".", "!", "?", "—"))):
        why_text += "."
    return (f"  REJECTED: {action.strip()} — {why_text}"
            f"{guidance}")


def _fallback_notice_line(fallback: dict[str, Any]) -> str:
    """The one-line fallback notice (M4): what happened last
    tick, why, and the correct form. A parse failure or an
    all-actions-invalid tick is the model's own error, so the
    line tells it the reply shape to fix; a transport / auth /
    harness-side failure is not the model's fault, so the line
    says so — the model must not try to "fix" a reply that
    was never the problem. A malformed fallback renders as ""
    (skipped by _history), never a raise.
    """
    if not isinstance(fallback, dict):
        return ""
    error_class = fallback.get("error_class")
    if (not isinstance(error_class, str)
            or not error_class.strip()):
        return ""
    detail = fallback.get("detail")
    detail = detail.strip() if isinstance(detail, str) else ""
    if error_class == "parse_failure":
        what = "your reply failed to parse"
        if detail:
            what += f" ({detail})"
        return (f"  Last tick fell back to the rule engine: "
                f"{what}. Reply with {{reasoning, actions}} "
                f"as JSON.")
    if error_class == "all_actions_invalid":
        what = "all of your proposed actions were rejected"
        if detail:
            what += f" ({detail})"
        return (f"  Last tick fell back to the rule engine: "
                f"{what}. Reply with only catalog actions and "
                f"their listed parameters.")
    what = f"the model call failed ({error_class}"
    if detail:
        what += f": {detail}"
    what += ")"
    return (f"  Last tick fell back to the rule engine: {what}. "
            f"Nothing to fix in your reply — decide normally "
            f"next tick.")


def _history_short_form(
        decisions: Optional[list[dict[str, Any]]]) -> str:
    """The one-line History short form (M9, error surfacing):
    what fit() keeps when the full History section is cut.

    History is priority 30 — the lowest, cut first — and the
    old cut dropped the section entirely, so under pressure
    the model lost its whole failure memory, the section this
    track depends on. The short form keeps the ok/failed
    counts over the same last MAX_HISTORY rows the full
    section shows, plus the most recent failure's outcome
    (the cause the model needs to not repeat it — leading
    with a verified alternative site when the failure names
    one, since that is the move to make next). One line,
    capped: the outcome parenthetical is at most 100 chars.
    No rows renders "none recorded"; a row with no ok flag
    counts in neither column. Malformed rows are skipped,
    never a raise.
    """
    rows = ([d for d in decisions if isinstance(d, dict)]
            if decisions else [])[-MAX_HISTORY:]
    if not rows:
        return "Recent decisions: none recorded."
    ok_n = sum(1 for d in rows
               if d.get("ok") is True or d.get("ok") == 1)
    failed_n = sum(1 for d in rows
                   if d.get("ok") is False or d.get("ok") == 0)
    text = (f"Recent decisions: {ok_n} ok, {failed_n} failed")
    for d in reversed(rows):
        if d.get("ok") is False or d.get("ok") == 0:
            outcome = _decision_outcome(d)
            if outcome not in ("failed", "unknown", "ok"):
                text += f" ({outcome[:100]})"
            break
    return text + "."


def _history(decisions: Optional[list[dict[str, Any]]],
             patterns: Optional[list[dict[str, Any]]] = None,
             gather_box: Any = None,
             rejected: Optional[list[dict[str, Any]]] = None,
             fallback: Optional[dict[str, Any]] = None,
             buildings: Any = None,
             picked_out: Optional[list[dict[str, Any]]] = None
             ) -> tuple[str, str]:
    rows = ([d for d in decisions if isinstance(d, dict)]
            if decisions else [])
    rejected_lines = []
    for r in (rejected or []):
        line = _rejected_action_line(r, buildings)
        if line:
            rejected_lines.append(line)
    fallback_line = (_fallback_notice_line(fallback)
                     if fallback else "")
    if (not rows and not patterns and not rejected_lines
            and not fallback_line and not picked_out):
        return "Recent history: no decisions recorded yet.", "0"
    lines = ["Recent decisions (did they work?):"]
    for d in rows[-MAX_HISTORY:]:
        lines.append(f"  - {_decision_summary(d)}: "
                     f"{_decision_outcome(d)}")
    # M4 (error surfacing): the fallback notice explains the
    # latest row when it is a rule fallback — it goes first,
    # before the rejected actions that (for an all-invalid
    # tick) are the reason it fell back.
    if fallback_line:
        lines.append(fallback_line)
    # M3 (error surfacing): the previous tick's rejected
    # actions — the validator dropped them, so without these
    # lines the model never learns what it proposed wrong.
    # Capped at MAX_REJECTED_LINES by recent_rejected_actions;
    # they render even when the three-row fetch failed, like
    # the LOOP lines below.
    lines.extend(rejected_lines)
    # M1 (error surfacing): the loop-pattern lines ride the
    # History section — the pattern IS cross-tick history, a
    # summary over the recent decisions the three rows above
    # cannot show (the S1 re-mark loop spanned 14+ designations
    # while History holds 3). One line per repeated action,
    # capped at MAX_LOOP_PATTERNS; the lines are diffed with the
    # section, so a settled pattern renders as "unchanged" until
    # the next re-mark. The patterns render even when the
    # three-row fetch failed — they come from a separate,
    # wider journal fetch.
    if patterns:
        for pattern in patterns:
            if isinstance(pattern, dict):
                line = _loop_pattern_line(pattern, gather_box)
                if line:
                    lines.append(line)
    # Picked-out gather areas (verified-sites-and-gather): the
    # memory's live records ride the History section with the
    # LOOP lines — the area IS cross-tick history, and a box
    # with no shrubs left must be visible before the model
    # re-designates it, not only after it has looped three
    # times. A malformed record renders nothing, never a raise.
    for rec in (picked_out or [])[:MAX_PICKED_OUT_LINES]:
        if not isinstance(rec, dict):
            continue
        box = rec.get("box") or []
        if (not isinstance(box, (list, tuple)) or len(box) != 6
                or not all(isinstance(v, int)
                           and not isinstance(v, bool) for v in box)):
            continue
        box_text = "[" + ", ".join(str(v) for v in box) + "]"
        lines.append(
            f"  PICKED OUT: gather {box_text} has no shrubs left "
            "— do not re-designate it. Gather in a different "
            "area (the LOOP line names the richest unmarked "
            "shrubs when one is known) or wait for regrowth.")
    return "\n".join(lines), \
        f"{len(decisions) if decisions else 0} decisions"


def _has_workshop(state: dict[str, Any], subtype: str) -> bool:
    """True if a workshop of the given subtype exists in state.

    Buildings in the snapshot state are type=="Workshop" with a
    subtype (e.g. "Still", "Carpenters"). Used by suggest() so the
    low-drink suggestion can name the still build when no still
    exists, instead of pointing at the brew task (which fails
    without one).
    """
    buildings = state.get("buildings") or {}
    lst = buildings.get("list") or []
    return any(
        b.get("type") == "Workshop" and b.get("subtype") == subtype
        for b in lst)


def _workshop_id(state: dict[str, Any], subtype: str
                 ) -> Optional[int]:
    """The id of a workshop of the given subtype — a built one
    first (queue_job cannot run on a workshop still under
    construction), any one otherwise; None when there is none
    or no id is readable. The live suggestion names the id so
    the model can queue the job without guessing it."""
    lst = (state.get("buildings") or {}).get("list") or []
    found: Optional[int] = None
    for b in lst:
        if (b.get("type") == "Workshop"
                and b.get("subtype") == subtype):
            bid = b.get("id")
            if not isinstance(bid, int) or isinstance(bid, bool):
                continue
            if found is None:
                found = bid
            if _building_state(b) == "built":
                return bid
    return found


def _free_workshop_site(
        sites: Optional[dict[str, Any]]) -> Optional[tuple[int, int, int]]:
    """First probe-verified free workshop site, or None.

    The daemon's derived sites dict has "workshop_sites": a list
    of (x, y, z) 3x3 origins. The suggestion names the first one
    so the model has a concrete build coordinate.
    """
    if not sites:
        return None
    for pos in sites.get("workshop_sites") or []:
        if isinstance(pos, (list, tuple)) and len(pos) == 3:
            return (int(pos[0]), int(pos[1]), int(pos[2]))
    return None


def _cookable_stacks(state: dict[str, Any]) -> Optional[int]:
    """Stacks a meal can be cooked from, or None when unknown.

    A meal needs one cookable stack (materials, live 2026-12-04).
    The count is the game's own raw-edible stacks
    (``edible_raw_stacks`` — plants/fruit a dwarf can eat raw,
    which a cook can also cook; stocks.lua filters prepared
    meals out of ANY_EDIBLE_RAW, which contains them) PLUS the
    animal-product stacks (MEAT/FISH/CHEESE/EGG from
    items.by_type — cookable but not edible raw).

    Deliberately NOT ``raw_food_stacks``: that counts every raw
    PLANT stack, including process-only plants the game refuses
    as meal ingredients (live S2 336-03-07: 2 raw stacks — red
    spinach + root hide — while the cook cancelled daily with
    "Needs unrotten cookable solid item" and eat-now was 2).
    A missing key reads as unknown (None), never zero — an old
    collect must not invent a shortage.
    """
    stocks = state.get("stocks")
    if not isinstance(stocks, dict):
        return None
    # stocks.lua cookable_stacks (2026-12-12) is the exact
    # count: edible-raw minus cook-excluded species plus
    # unrotten meat/fish/cheese/egg. The derivation below is
    # the fallback for collects predating the key (it cannot
    # see cook exclusions or rotten meat).
    exact = stocks.get("cookable_stacks")
    if isinstance(exact, int) and not isinstance(exact, bool):
        return exact
    raw = stocks.get("edible_raw_stacks")
    if not isinstance(raw, int) or isinstance(raw, bool):
        return None
    items = state.get("items")
    if not isinstance(items, dict):
        return None
    by_type = items.get("by_type")
    if not isinstance(by_type, list):
        return None
    total = raw
    for entry in by_type:
        if not isinstance(entry, dict):
            continue
        if entry.get("type") in ("MEAT", "FISH", "CHEESE", "EGG"):
            # Usable stacks: rotten/forbidden meat is not a
            # meal ingredient (stocks-forbidden-audit).
            n = entry.get("usable_stacks", entry.get("stacks"))
            if isinstance(n, int) and not isinstance(n, bool):
                total += n
    return total


def _cook_blocker_suggestion(state: dict[str, Any],
                             live: bool = False) -> Optional[str]:
    """The gathering fix as a suggestion, when cooking is blocked
    because nothing cookable is on hand — so the suggestion never
    points at a cook job the fort cannot run (the cook cancels
    "Needs unrotten cookable solid item" and the fort keeps
    starving). Returns None when a meal can be cooked (or when
    the stock is unknown). The gather wording is the brew
    blocker's plant-gather text: the same designate_gather route
    brings in plants that are both edible and brewable.
    """
    n = _cookable_stacks(state)
    if n is None or n > 0:
        return None
    tail = ("Only then queue_job cook at the Kitchen."
            if live else
            "Only then run the cook task "
            "(POST /v1/tasks/cook).")
    return (f"Suggested action: gather food first — no cookable "
            f"food is in stock (nothing edible raw, no meat, fish, "
            f"cheese, or eggs), so a cook job would cancel. "
            f"Gather plants first (designate_gather on a "
            f"shrub-rich box — needs a dwarf with the HERBALIST "
            f"labor). {tail}")


def _slab_step_suggestion(state: dict[str, Any],
                          sites: Optional[dict[str, Any]] = None,
                          live: bool = False,
                          dig_site: Optional[dict[str, Any]] = None
                          ) -> Optional[str]:
    """The slab route as a suggestion, or None when it is not
    available. Used when a dwarf is dying insane with drink/food
    in stock: brewing/cooking will not save him, and the ghost
    haunting the fort is the lever the snapshot already briefs —
    but suggest() never surfaced it, so the model brewed instead
    (live S2 decisions 1435-1441). The step comes from
    slab.next_slab_step (build mason -> make slab -> engrave ->
    place), which returns None when the route is blocked (no
    ghost named, no site) — then the caller falls through to the
    existing fallbacks. Stone 0 does NOT block the suggestion
    (ghost-slab-chain-stone-zero): the step is the dig for stone
    (stone_dig.dig_gate — the same gates and §5 plan rule 4a
    uses, never re-derived here), or the held diagnosis when
    the gates pass but no site can be named, so the model is
    told to dig instead of falling through to a brew/farm for a
    dwarf the slab route could save. With the gates failing it
    still returns None and the fall-through applies (the §5 hold
    log names that blocker that tick). ``dig_site`` is the
    daemon's derived dig site (assemble() passes it); None
    means no plan can be named, so the step is the diagnosis.
    A failure here degrades to None, never a dead suggestion.
    """
    try:
        ghosts = ((state.get("units") or {}).get("ghosts") or [])
        ghost_name = None
        for g in ghosts:
            if isinstance(g, dict):
                name = g.get("name")
                if isinstance(name, str) and name:
                    ghost_name = name
                    break
        if ghost_name is None:
            return None
        from .planner import state_summary as _state_summary_fn
        from .slab import next_slab_step as _slab_step_fn
        from .stone_dig import dig_gate as _dig_gate_fn
        summary = _state_summary_fn(state)
        workshop_sites = []
        if isinstance(sites, dict):
            for pos in sites.get("workshop_sites") or []:
                if isinstance(pos, (list, tuple)) and len(pos) == 3:
                    workshop_sites.append(
                        (int(pos[0]), int(pos[1]), int(pos[2])))
        _gate = _dig_gate_fn(summary, dig_site)
        step = _slab_step_fn(
            summary, ghost_name, summary.get("jobs"),
            summary.get("items_by_type"), workshop_sites,
            dig_plan=_gate["plan"], dig_ready=_gate["ready"])
        if not isinstance(step, dict):
            return None
        decision = step.get("decision")
        reason = step.get("reason")
        if not isinstance(decision, str) or not decision:
            return None
        if live:
            action = step.get("action")
            kwargs = step.get("kwargs")
            if isinstance(action, str) and action \
                    and isinstance(kwargs, dict):
                args = " ".join(
                    f"{k}={v}" for k, v in kwargs.items())
                return (f"Suggested action: {action} {args} — "
                        f"{decision} ({reason})")
            return (f"Suggested action: {decision} ({reason})")
        return (f"Suggested action: {decision} ({reason}) — the "
                f"slab route lays the ghost to rest; brewing or "
                f"cooking will not save a dwarf who will not eat "
                f"or drink.")
    except Exception:  # noqa: BLE001 - no slab step, never a dead tick
        return None


def _material_blocker_suggestion(
        state: dict[str, Any], what: str, live: bool = False
        ) -> Optional[str]:
    """The gathering fix as a suggestion, when the action ``what``
    ("brew" or "still") is blocked by a material shortage — so the
    suggestion never points at a job the fort cannot run. Returns
    None when the materials are covered (or unknown).
    General material awareness (2026-11-27): the model must know it
    needs more materials BEFORE it acts, not after a failure.
    ``live`` names the catalog action (queue_job) instead of
    the composed task (both run in live play since G6; the
    suggestion keeps the explicit workshop form)."""
    from . import materials as _materials_mod
    stocks = state.get("stocks")
    buildings = state.get("buildings")
    if not isinstance(stocks, dict):
        return None
    if not isinstance(buildings, dict):
        buildings = {}
    if what == "brew":
        # Brews already queued or in progress hold a barrel +
        # plant each (run #12: 4 brews against 2 empty barrels;
        # 2026-12-05: 6 in flight invisible to the queued count)
        # — the suggestion must not point at a brew the fort
        # cannot run.
        already_queued = _materials_mod.brews_held(state)
        shortages = _materials_mod.check_job(
            "brew", stocks, count=1, buildings=buildings,
            already_queued=already_queued)
        if not shortages:
            return None
        fixes = "; ".join(_materials_mod.format_shortage(s)
                          for s in shortages)
        tail = ("Only then queue_job brew at the still."
                if live else
                "Only then run the brew task "
                "(POST /v1/tasks/brew).")
        return (f"Suggested action: gather the brewing materials "
                f"first — {fixes}. {tail}")
    if what == "still":
        shortages = _materials_mod.check_workshop(
            "still", stocks, buildings)
        if not shortages:
            return None
        fixes = "; ".join(_materials_mod.format_shortage(s)
                          for s in shortages)
        return (f"Suggested action: gather building material first "
                f"— {fixes}. Only then build the still.")
    return None


def _has_farm_plot(state: dict[str, Any]) -> bool:
    """True when a FarmPlot building exists (built or building)."""
    for b in (state.get("buildings") or {}).get("list") or []:
        if b.get("type") == "FarmPlot":
            return True
    return False


def _still_build_suggestion(
        sites: Optional[dict[str, Any]], live: bool = False
        ) -> str:
    """The still-build suggestion text (shared by the low-drink
    branch and the proactive fallback). Names a concrete free site
    when one is known. ``live`` names the catalog action
    (queue_job) after the build instead of the composed task
    (both run in live play since G6)."""
    site = _free_workshop_site(sites)
    at = (f" at {site[0]}, {site[1]}, {site[2]}"
          if site else "")
    tail = ("Only then queue_job brew at the new still."
            if live else "Only then run the brew task.")
    return ("Suggested action: NO STILL EXISTS, so "
            "brewing is impossible until you build one. "
            "Build a still FIRST: build_workshop "
            f"kind=still{at} (a probe-verified free 3x3 "
            "site). If the build reports 'site not free', "
            "gather the blocking plant or use the next "
            f"free site. {tail}")


# Opportunities (gap R3-P2-3, HARNESS_ROLE.md §7(e)): facts about
# what the fort COULD do next — the unexploited resource, the idle
# capacity, the job nobody has queued. The snapshot tells the
# model what is wrong (Attention) and what happened (Events);
# this section tells it what is available. It never carries a
# suggestion, never names an action, never pauses the game, and
# ignoring one costs nothing: no score component, no attention
# escalation, no diary note. At most MAX_OPPORTUNITIES items,
# one line each: what it is, where/what it needs, and why it
# matters. Every number in a line is also printed by another
# section of the same snapshot (Stocks, Jobs, Buildings, Areas),
# so the model can check the opportunity from the snapshot's own
# numbers instead of taking the harness's word for it.
#
# Three kinds, each fail-open: unknown or malformed input means
# the kind does not fire, never a raise and never an invented
# opportunity. One kind raising cannot kill the others (each
# detector catches its own failure) and cannot kill the
# snapshot (assemble's section guard degrades the section).
#   brew — brewable plant stacks in stock, a built Still, no
#     brew queued, and a brew runnable right now (the materials
#     check_job("brew") is empty: a stack, a plant, a barrel).
#   cook — raw food stacks in stock, a built Kitchen, no
#     cook queued, and a cook runnable (1 raw food stack —
#     live 2026-12-04, one stack per meal).
#   vein — the survey's nearest mineral vein reachable from the
#     surface, on a survey no older than a season (the same
#     staleness bar _survey_age_note uses: a stale survey may
#     name a vein already mined out).
# Follow-ups, NOT built here: idle citizens with unqueued work
# available; a fallow farm plot in growing season; an empty
# workshop with a queueable job; a surplus to trade while a
# caravan is at the depot.
MAX_OPPORTUNITIES = 3


def _built_workshop_id(state: dict[str, Any], subtype: str
                       ) -> Optional[int]:
    """The id of a BUILT workshop of the given subtype, or None.

    Built means construction_stage >= 2 (the same bar
    _building_state uses) — a brew cannot run on a still still
    under construction, and a workshop whose stage the collect
    does not carry reads as not built, never as a guess. A
    malformed buildings section reads as no workshop, never a
    raise."""
    buildings = state.get("buildings")
    if not isinstance(buildings, dict):
        return None
    lst = buildings.get("list")
    if not isinstance(lst, list):
        return None
    for b in lst:
        if not isinstance(b, dict):
            continue
        if b.get("type") != "Workshop":
            continue
        if b.get("subtype") != subtype:
            continue
        if _building_state(b) != "built":
            continue
        bid = b.get("id")
        if isinstance(bid, int) and not isinstance(bid, bool):
            return bid
    return None


def _opportunity_items(state: dict[str, Any],
                       survey: Optional[dict[str, Any]],
                       tick: Optional[int] = None
                       ) -> list[dict[str, str]]:
    """The opportunity items for this snapshot, in kind order
    (brew, cook, vein), each {"text", "short"} — the full line
    and its one-phrase compact form. Capped at
    MAX_OPPORTUNITIES. A non-dict state reads as no
    opportunities, never a raise."""
    if not isinstance(state, dict):
        return []
    items: list[dict[str, str]] = []
    for item in (_brew_opportunity(state),
                 _cook_opportunity(state),
                 _vein_opportunity(survey, tick)):
        if item is not None:
            items.append(item)
    return items[:MAX_OPPORTUNITIES]


def _brew_opportunity(state: dict[str, Any]
                      ) -> Optional[dict[str, str]]:
    """Brewable plants sitting unbrewed: stacks in stock, a built
    Still, no brew queued, and a brew runnable right now. The
    stack count is the binding number (one brew consumes one
    whole stack) and must be known — an old collect without the
    key reads as unknown, never as zero. The barrel check rides
    materials.check_job("brew") (empty barrels, already-queued
    brews holding one each), so a fort with plants but no barrel
    to brew them in fires nothing. Checkable: Stocks prints the
    brewable plants (units + stacks) and the empty barrels,
    Buildings prints the Still, Jobs prints the queued brews
    (or their absence at the Still)."""
    try:
        from . import materials as _materials_mod
        stocks = state.get("stocks")
        if not isinstance(stocks, dict):
            return None
        stacks = _materials_mod.brewable_plant_stacks(stocks)
        if stacks is None or stacks < 1:
            return None
        still_id = _built_workshop_id(state, "Still")
        if still_id is None:
            return None
        brews = _materials_mod.brews_held(state)
        if brews > 0:
            return None
        buildings = state.get("buildings")
        if not isinstance(buildings, dict):
            buildings = {}
        if _materials_mod.check_job(
                "brew", stocks, count=1, buildings=buildings,
                already_queued=brews):
            return None
        plants = _materials_mod.brewable_plants(stocks)
        return {
            "text": (f"Brewable plants: {stacks} stack(s) "
                     f"({plants} plants) in stock, Still "
                     f"{format_id('bldg', still_id)} has no brew "
                     f"queued."),
            "short": (f"brewable plants {stacks} stacks, "
                      f"no brew queued"),
        }
    except Exception:  # noqa: BLE001 - no opportunity, never a dead tick
        return None


def _cook_opportunity(state: dict[str, Any]
                      ) -> Optional[dict[str, str]]:
    """Food stacks sitting uncooked: at least 1 raw food stack
    (one meal needs 1 — live 2026-12-04), a built Kitchen, no
    cook queued, and a cook runnable right now
    (materials.check_job("cook") is empty). Checkable: Stocks
    prints the raw food stacks, Buildings prints the Kitchen,
    Jobs prints the queued cooks (or their absence at the
    Kitchen)."""
    try:
        from . import materials as _materials_mod
        stocks = state.get("stocks")
        if not isinstance(stocks, dict):
            return None
        raw = stocks.get("cookable_stacks")
        if not (isinstance(raw, int)
                and not isinstance(raw, bool)):
            raw = stocks.get("raw_food_stacks")
        if (isinstance(raw, int) and not isinstance(raw, bool)):
            food_stacks = raw
        else:
            # A collect predating the key falls back to
            # food_stacks, the old number.
            food_stacks = stocks.get("food_stacks")
        if (not isinstance(food_stacks, int)
                or isinstance(food_stacks, bool)
                or food_stacks < 1):
            return None
        kitchen_id = _built_workshop_id(state, "Kitchen")
        if kitchen_id is None:
            return None
        cooks = _materials_mod.queued_count(state.get("jobs"), 115)
        if cooks > 0:
            return None
        buildings = state.get("buildings")
        if not isinstance(buildings, dict):
            buildings = {}
        if _materials_mod.check_job(
                "cook", stocks, count=1, buildings=buildings,
                already_queued=cooks):
            return None
        return {
            "text": (f"Cookable food stacks: {food_stacks} "
                     f"in stock, "
                     f"Kitchen {format_id('bldg', kitchen_id)} "
                     f"has no cook queued."),
            "short": (f"cookable food stacks {food_stacks}, "
                      f"no cook queued"),
        }
    except Exception:  # noqa: BLE001 - no opportunity, never a dead tick
        return None


def _vein_opportunity(survey: Optional[dict[str, Any]],
                      tick: Optional[int] = None
                      ) -> Optional[dict[str, str]]:
    """The survey's nearest mineral vein reachable from the
    surface. Reachable is the survey's own adjacency verdict (a
    vein block face-adjacent to open ground can be mined from
    the surface); the ore identity is not in the rock, so the
    line never names one. A vein present in the survey is
    unmined by construction — a mined-out vein is not in the
    survey — but only on a fresh survey: older than a season
    (or derived in the future, a reload artifact) the survey
    may name a vein already mined out, so it fires nothing.
    Checkable: Areas prints the survey's nearest vein with the
    same tiles, position, distance, and reachable note."""
    try:
        if not isinstance(survey, dict):
            return None
        if isinstance(tick, int) and not isinstance(tick, bool):
            derived = survey.get("derived_at_tick")
            if (isinstance(derived, int)
                    and not isinstance(derived, bool)):
                age = tick - derived
                if age < 0 or age > SEASON_TICKS:
                    return None
        veins = survey.get("mineral_veins")
        if not isinstance(veins, list):
            return None
        best: Optional[tuple[int, int, tuple[int, int, int]]] = None
        for v in veins:
            if not isinstance(v, dict):
                continue
            if v.get("reachable") is not True:
                continue
            tiles = v.get("tiles")
            if (not isinstance(tiles, int)
                    or isinstance(tiles, bool) or tiles < 1):
                continue
            nearest = v.get("nearest")
            if not isinstance(nearest, dict):
                continue
            pos = nearest.get("pos")
            if (not isinstance(pos, (list, tuple))
                    or len(pos) != 3
                    or not all(isinstance(p, int)
                               and not isinstance(p, bool)
                               for p in pos)):
                continue
            dist = nearest.get("distance_tiles")
            if (not isinstance(dist, int)
                    or isinstance(dist, bool) or dist < 0):
                continue
            if best is None or dist < best[0]:
                best = (dist, tiles, (pos[0], pos[1], pos[2]))
        if best is None:
            return None
        dist, tiles, pos = best
        return {
            "text": (f"Mineral vein: {tiles} mineral tiles at "
                     f"({pos[0]}, {pos[1]}, z{pos[2]}), "
                     f"{dist} tiles away, reachable from the "
                     f"surface."),
            "short": (f"mineral vein {tiles} tiles, "
                      f"{dist} away, reachable"),
        }
    except Exception:  # noqa: BLE001 - no opportunity, never a dead tick
        return None


def _opportunities(state: dict[str, Any],
                   survey: Optional[dict[str, Any]],
                   tick: Optional[int] = None
                   ) -> tuple[str, str]:
    """The Opportunities section: at most MAX_OPPORTUNITIES
    one-line facts about what the fort could do next (see the
    block comment above MAX_OPPORTUNITIES). No opportunities
    is the one-line empty state, never a crash and never an
    invented one."""
    items = _opportunity_items(state, survey, tick)
    if not items:
        return "Opportunities: none identified.", "none identified"
    lines = [f"Opportunities ({len(items)}):"]
    lines.extend(f"  - {it['text']}" for it in items)
    noun = ("opportunity" if len(items) == 1
            else "opportunities")
    return "\n".join(lines), f"{len(items)} {noun}"


def _opportunities_compact(state: dict[str, Any],
                           survey: Optional[dict[str, Any]],
                           tick: Optional[int] = None) -> str:
    """Opportunities reduced to one line (the cut-order
    compaction): the short form of each item, semicolon-joined,
    so the count and the facts survive under pressure."""
    items = _opportunity_items(state, survey, tick)
    if not items:
        return "Opportunities: none identified."
    return "Opportunities: " + "; ".join(
        it["short"] for it in items) + "."


def suggest(state: dict[str, Any],
            attention_items: list[dict[str, Any]],
            sites: Optional[dict[str, Any]] = None,
            live: bool = False,
            dig_site: Optional[dict[str, Any]] = None
            ) -> Optional[str]:
    """The ONE suggested action for the single most urgent problem.

    Names the exact tool + parameters + the reason in game terms.
    A default, not an instruction: the agent may accept, modify,
    or reject it. No suggestion when nothing is urgent. The mapping
    is explicit and small — it only suggests actions the harness
    can actually do (the daemon's tasks + the query tools).

    Scans the attention list in priority order and returns the
    first actionable item: the top item alone is not enough, since
    a non-actionable item (e.g. a new arrival) can sit above a
    critical one (e.g. low drink) and mask it.

    ``sites`` (the daemon's derived sites, probe-verified free
    workshop sites) supplies a concrete build coordinate when the
    suggestion is to build a still. Without one the model stalls:
    M1 run #6, "the observation gives no free ground
    coordinates".

    ``live`` is the live-loop variant (decider information,
    2026-12-02): the suggestion names catalog actions
    (queue_job brew/cook at the workshop's id, set_farm_crop
    on the new plot) instead of the composed tasks, and never
    names a query — live play has no query route. Composed
    tasks DO run in live play since G6 (the catalog lists
    them and the validator accepts them); the suggestion
    keeps the explicit catalog form. The M1 driver keeps the
    task/POST text (live=False): its stall fallback parses
    "run the X task" and its query route exists.

    ``dig_site`` is the daemon's derived dig site, passed
    through to the slab-step suggestion so a stone-0 fort
    suggests the dig for stone instead of falling through to
    a brew/farm (ghost-slab-chain-stone-zero). None means no
    plan can be named (the suggestion is the held diagnosis).
    """
    for item in attention_items or []:
        kind = item.get("kind")
        text = item.get("text", "")
        # A hostile is the most urgent problem: look at it first.
        # Live play has no query route and no attack action, so
        # the live text says what the harness itself does about
        # it (the threat hold) instead of pointing at a query.
        if kind == "threat" and item.get("unit_id") is not None:
            if live:
                return (f"Suggested action: none for this — a "
                        f"hostile is near ({text}). The harness "
                        f"keeps the game paused while deciding "
                        f"if it comes within 5 tiles of a "
                        f"citizen, then lets the game run until "
                        f"the next tick, and there is no attack "
                        f"action in the catalog.")
            return (f"Suggested action: query unit {item['unit_id']} "
                    f"to see what it is and where it is going — "
                    f"{text}")
        # Flood (R2-14): water in the fort. The drain is the
        # drain_flood action — the live loop routes it to the
        # daemon's drain task, and the driver runs the task
        # itself. An explicit branch, not a fall-through: a
        # flood item must suggest the flood response, never a
        # drink/food branch.
        if kind == "flood":
            if live:
                return ("Suggested action: decide the flood "
                        "response in the Flood section (isolate "
                        "the source, move dwarves out of the "
                        "water) — and propose the drain_flood "
                        "action to dig the drain channel.")
            return ("Suggested action: run the drain_flood task "
                    "(POST /v1/tasks/drain_flood) — it channels "
                    "the flood to a safe outlet and verifies the "
                    "water drops; the Flood section names the "
                    "decisions owed alongside.")
        # Low drink: brew — BUT the brew task needs a still to
        # already exist (it fails "no still workshop exists" without
        # one). M1 run #4 proved the gap: the model enabled brewers
        # and gathered plants but never built the still, because the
        # suggestion only ever said "run the brew task". So when no
        # still exists, the suggestion must name the still build
        # itself, first, and only then the brew task.
        if _is_drink_item(kind, text):
            # A dying-dwarf item is a supply case only when
            # drink itself is low (see _dying_drink_low): a
            # thirsty dwarf with drink in stock is breaking,
            # not thirsty for want of a brew — skip the item
            # so a later item (e.g. the hunger half, or the
            # trend item) can suggest instead.
            if kind == "dying_dwarf" \
                    and not _dying_drink_low(state):
                # Insane with drink in stock: brewing will not
                # save him — route to the slab step for the
                # haunting ghost instead of falling through to
                # the proactive brew. When the slab route is
                # blocked (no ghost named, no site, or the dig
                # gates failing) this returns None and the
                # fall-through below applies as before — stone 0
                # alone no longer blocks it: the step is the dig
                # for stone (ghost-slab-chain-stone-zero).
                slab = _slab_step_suggestion(
                    state, sites, live=live, dig_site=dig_site)
                if slab is not None:
                    return slab
                continue
            if not _has_workshop(state, "Still"):
                blocked = _material_blocker_suggestion(
                    state, "still", live=live)
                if blocked is not None:
                    return blocked
                return _still_build_suggestion(sites, live=live)
            blocked = _material_blocker_suggestion(
                state, "brew", live=live)
            if blocked is not None:
                return blocked
            if live:
                still_id = _workshop_id(state, "Still")
                at = (f" at Still {format_id('bldg', still_id)}"
                      if still_id is not None else " at the Still")
                return (f"Suggested action: queue_job brew{at} — "
                        f"the fort is short on drink and brewing "
                        f"turns plants into drink.")
            return ("Suggested action: run the brew task "
                    "(POST /v1/tasks/brew) — the fort is short on "
                    "drink and brewing turns plants into drink.")
        if _is_food_item(kind, text):
            # Same breaking-vs-supply gate as the drink branch
            # above (see _dying_food_low): a starving dwarf
            # with food in stock is breaking, not hungry for
            # want of a cook — route to the slab step for the
            # haunting ghost instead of skipping the item, so
            # the suggestion surfaces the slab route rather
            # than falling through to the proactive cook. When
            # the slab route is blocked (no ghost named, no
            # site, or the dig gates failing) this returns
            # None and the fall-through below applies as
            # before — stone 0 alone no longer blocks it: the
            # step is the dig for stone
            # (ghost-slab-chain-stone-zero).
            if kind == "dying_dwarf" \
                    and not _dying_food_low(state):
                slab = _slab_step_suggestion(
                    state, sites, live=live, dig_site=dig_site)
                if slab is not None:
                    return slab
                continue
            if live:
                # Live: the cook needs a Kitchen to exist, and
                # the suggestion must name its id — the old text
                # pointed at the cook task with no kitchen check
                # at all.
                if not _has_workshop(state, "Kitchen"):
                    site = _free_workshop_site(sites)
                    at = (f" at {site[0]}, {site[1]}, {site[2]}"
                          if site else "")
                    return ("Suggested action: NO KITCHEN EXISTS, "
                            "so cooking is impossible until you "
                            "build one. Build a kitchen FIRST: "
                            "build_workshop "
                            f"kind=Kitchen{at} (a probe-verified "
                            f"free 3x3 site). Only then queue_job "
                            f"cook at the new kitchen.")
                blocked = _cook_blocker_suggestion(
                    state, live=live)
                if blocked is not None:
                    return blocked
                kitchen_id = _workshop_id(state, "Kitchen")
                at = (f" at Kitchen {format_id('bldg', kitchen_id)}"
                      if kitchen_id is not None
                      else " at the Kitchen")
                return (f"Suggested action: queue_job cook{at} — "
                        f"the fort is short on food.")
            blocked = _cook_blocker_suggestion(
                state, live=live)
            if blocked is not None:
                return blocked
            return ("Suggested action: run the cook task "
                    "(POST /v1/tasks/cook) — the fort is short on food.")
    # Proactive fallback: no attention item fired, but there is no
    # still and drink is finite. A fort with no still can never
    # make more drink, so building one is the top priority well
    # before drink hits the attention warn threshold (20): M1 run
    # #7 tick 1 stalled at drink 32 with no suggestion and no site
    # coordinate. The 50 bound is ~10 days at the measured ~5/day
    # burn — enough lead time to build + gather + brew before
    # drink runs out. Threats and low-drink/food items above take
    # precedence; this only fires when nothing else did.
    if not _has_workshop(state, "Still"):
        drink = (state.get("stocks") or {}).get("drink_units")
        if isinstance(drink, int) and drink < 50:
            blocked = _material_blocker_suggestion(
                state, "still", live=live)
            if blocked is not None:
                return blocked
            return _still_build_suggestion(sites, live=live)
    # Proactive brew: a still exists, but drink is finite and
    # falling, and no low-drink attention item fired (drink is
    # above the attention warn threshold of 20). Without this the
    # model builds the still and then drifts — M1 runs #15 and
    # #16b both built the still, queued barrels and beds, and
    # never brewed, while drink fell 38 -> 34. The same 50 bound
    # as the still fallback: ~10 days at ~5/day burn. Only fires
    # when another brew is actually possible (the blocker check
    # accounts for brews already queued, so it never points at a
    # brew the fort cannot run). Once drink is >= 50 the
    # suggestion stops and the model is free for other work.
    if _has_workshop(state, "Still"):
        drink = (state.get("stocks") or {}).get("drink_units")
        if isinstance(drink, int) and drink < 50:
            blocked = _material_blocker_suggestion(
                state, "brew", live=live)
            if blocked is not None:
                return blocked
            if live:
                still_id = _workshop_id(state, "Still")
                at = (f" at Still {format_id('bldg', still_id)}"
                      if still_id is not None else " at the Still")
                return (f"Suggested action: queue_job brew{at} — "
                        f"the still is built and drink is finite; "
                        f"brewing turns plants into drink before "
                        f"the stock runs out.")
            return ("Suggested action: run the brew task "
                    "(POST /v1/tasks/brew) — the still is built "
                    "and drink is finite; brewing turns plants "
                    "into drink before the stock runs out.")
    # Proactive food storage (food-buffer-rot): no food
    # stockpile means every gathered plant / meal rots where it
    # falls — the live fort reached tick 267926 with none, food
    # hovering 12-14u with 10-13 rotten stacks while gather/cook
    # cycled. The safety net executes this on model ticks
    # regardless; the suggestion names it so the model does not
    # spend its own slots re-gathering what storage would keep.
    # Unknown category (old collect) abstains, like the planner.
    from .planner import food_stockpile_state as _sp_state
    _buildings = state.get("buildings")
    if isinstance(_buildings, dict) and _sp_state(
            _buildings.get("list")) is False:
        _box = sites.get("food_stockpile_box") if sites else None
        _at = ""
        if isinstance(_box, (list, tuple)) and len(_box) == 6 \
                and all(isinstance(v, int)
                        and not isinstance(v, bool) for v in _box):
            _at = (f" at {_box[0]}, {_box[1]}, {_box[2]}"
                   f" ({_box[3] - _box[0] + 1}x"
                   f"{_box[4] - _box[1] + 1})")
        return ("Suggested action: NO FOOD STOCKPILE EXISTS, so "
                "gathered food rots where it falls. Create one "
                f"FIRST: create_stockpile category=food{_at} "
                "(food never spoils in a stockpile; haulers "
                "bring plants and meals in from the gather "
                "sites). Then gather/cook/brew as usual.")
    # Proactive farm: no farm plot exists, but the fort holds seeds.
    # category_stacks.SEEDS is the raw game-category count — it
    # includes seeds still in the wagon, unlike seeds_stacks, so
    # this fires on a fresh fort too. A fort that only gathers will
    # run out of plants; a farm grows plump helmets underground and
    # surface crops in the sun. Fires only when nothing more urgent
    # did — farming is growth, not survival. The farm_site
    # coordinate is area-derived, not probe-verified; the build
    # action re-verifies the site and names a verified alternative
    # when it is not free.
    if not _has_farm_plot(state):
        seeds = ((state.get("stocks") or {}).get("category_stacks")
                 or {}).get("SEEDS")
        if isinstance(seeds, int) and seeds > 0:
            farm_site = None
            if sites:
                fs = sites.get("farm_site")
                if isinstance(fs, (list, tuple)) and len(fs) == 3:
                    farm_site = (int(fs[0]), int(fs[1]), int(fs[2]))
            at = (f" at {farm_site[0]}, {farm_site[1]}, {farm_site[2]}"
                  if farm_site else "")
            if live:
                return ("Suggested action: NO FARM PLOT EXISTS, so the "
                        "fort cannot grow its own food. Build a farm "
                        "plot FIRST: build_farm_plot"
                        f"{at} (3x3; the build verifies the site and "
                        "names a verified alternative when it is not "
                        "free). Then set_farm_crop on the new plot — "
                        "pick a crop whose light matches the plot "
                        "(the build result names it) and for which "
                        "seeds are in stock.")
            return ("Suggested action: NO FARM PLOT EXISTS, so the "
                    "fort cannot grow its own food. Build a farm "
                    "plot FIRST: build_farm_plot"
                    f"{at} (3x3; the build verifies the site and "
                    "names a verified alternative when it is not "
                    "free). Then run the farm task "
                    "(POST /v1/tasks/farm) — it picks a crop for the "
                    "plot's light and biome and plants it.")
    return None


def _affordances(state: dict[str, Any],
                 sites: Optional[dict[str, Any]] = None,
                 gather_box: Any = None,
                 gather_brewable_unmarked: Optional[int] = None,
                 dig_site: Optional[dict[str, Any]] = None,
                 farm_plan: Optional[dict[Any, Any]] = None,
                 manager_present: Optional[bool] = None,
                 trading: Optional[dict[str, Any]] = None,
                 surface_z: Optional[int] = None
                 ) -> tuple[str, str]:
    """The Affordances section (snapshot-affordance-layer,
    2026-12-05): per action family, AVAILABLE or BLOCKED with
    the blocker and the step that would unblock it — computed
    from this tick's live state by affordances.affordance_items
    (the one mechanism; the module's docstring carries the
    evidence and the families it cannot decide). The section
    is diffed like the others, so an unchanged affordance set
    renders as a one-liner."""
    from .affordances import affordance_items, render_affordances
    items = affordance_items(
        state, sites=sites, gather_box=gather_box,
        gather_brewable_unmarked=gather_brewable_unmarked,
        dig_site=dig_site, farm_plan=farm_plan,
        manager_present=manager_present, trading=trading,
        surface_z=surface_z)
    return render_affordances(items)


def _affordances_compact(state: dict[str, Any],
                         sites: Optional[dict[str, Any]] = None,
                         gather_box: Any = None,
                         gather_brewable_unmarked: Optional[int] = None,
                         dig_site: Optional[dict[str, Any]] = None,
                         farm_plan: Optional[dict[Any, Any]] = None,
                         manager_present: Optional[bool] = None,
                         trading: Optional[dict[str, Any]] = None,
                         surface_z: Optional[int] = None
                         ) -> str:
    """Affordances reduced to one line (the cut-order
    compaction): ready names, then each blocked family with
    its short blocker."""
    from .affordances import (affordance_items,
                              render_affordances_compact)
    items = affordance_items(
        state, sites=sites, gather_box=gather_box,
        gather_brewable_unmarked=gather_brewable_unmarked,
        dig_site=dig_site, farm_plan=farm_plan,
        manager_present=manager_present, trading=trading,
        surface_z=surface_z)
    return render_affordances_compact(items)

def assemble(state: dict[str, Any],
             store: Optional[Store] = None,
             detector: Any = None,
             goals: Optional[list[dict[str, Any]]] = None,
             decisions: Optional[list[dict[str, Any]]] = None,
             events: Optional[list[dict[str, Any]]] = None,
             deferred: Optional[list[dict[str, Any]]] = None,
             surface_z: Optional[int] = None,
             areas: Optional[list[dict[str, Any]]] = None,
             survey: Optional[dict[str, Any]] = None,
             sites: Optional[dict[str, Any]] = None,
             placement: Optional[dict[str, Any]] = None,
             trading: Optional[dict[str, Any]] = None,
             loops: Optional[list[dict[str, Any]]] = None,
             ghosts: Optional[list[dict[str, Any]]] = None,
             dig_site: Optional[dict[str, Any]] = None,
             blocked: Optional[list[dict[str, Any]]] = None,
             stuck: Optional[list[dict[str, Any]]] = None,
             patterns: Optional[list[dict[str, Any]]] = None,
             gather_box: Optional[Any] = None,
             gather_brewable_unmarked: Optional[int] = None,
             blocked_sites: Optional[list[dict[str, Any]]] = None,
             picked_out: Optional[list[dict[str, Any]]] = None,
             suppressed: Optional[list[dict[str, Any]]] = None,
             model_events: Optional[list[dict[str, Any]]] = None,
             live: bool = False,
             fort_save_dir: str = "",
             refuted_deaths: Any = None,
             accountant: Optional[TokenAccountant] = None,
             accounting_consume: bool = True,
             diff_only: bool = False,
             record_baselines: bool = True,
             farm_plan: Optional[dict[Any, Any]] = None,
             manager_present: Optional[bool] = None,
             animals: Optional[dict[str, Any]] = None,
             offerings: Optional[dict[str, Any]] = None
             ) -> dict[str, Any]:
    """Build the per-tick snapshot (text first, diff + index).

    Renders each section, diffs it against the Store's last
    snapshot for that section (an unchanged section renders as a
    one-liner), enforces the token cap with the cut order, and
    stores each section's full text as the next baseline. Returns
    {"text", "sections", "tokens", "wire_tokens", "tick", "cuts",
    "suggestion", "cost", "section_errors"}.

    A section builder raising degrades that section to its
    unavailable line (named as such — the model is told it
    cannot see the section, never a silent empty section and
    never invented content), and the rest of the snapshot still
    assembles; the failure is recorded in "section_errors"
    ([{"section", "error"}] — the daemon journals each entry
    as snapshot_error). The guard wraps ONLY the section
    builders (and the suggestion, which is a section): the
    assemble call itself, the diffing, and the token
    accounting stay outside, so a raise there still fails
    loud. A degraded section keeps its priority slot and cut
    order.

    ``trading`` is the daemon's trading cache (buy list, sell
    list, caravan, broker — see daemon._compute_trading), or None
    before the first compute. The Trade section is capped at three
    buy items by trading.trade_snapshot_lines and must not grow
    with population, buy-list size, or trade-stockpile size.
    ``loops`` is the planner's active loop blocks
    (Planner.loop_warnings, R2-1 intervention): they surface in
    the Attention section at priority 1 so the model sees what is
    blocked and why instead of repeating it.
    ``deferred`` is the planner's deferred queue
    (Planner.deferred_queue, throughput step E): the decisions
    the action cap held back, rendered as the compact per-domain
    Work queue section. None means no queue was on hand.
    ``dig_site`` is the daemon's derived dig site (the cached
    one, previous tick's — the same convention as History):
    the Dig section renders it, or "no derived dig site"
    when there is none. ``blocked`` is the planner's backoff
    (Planner.blocked_goals, the previous tick's — the same
    convention as History and the Work queue): the Blocked
    section lists the goals the execute loop will refuse, so
    the model stops proposing them. ``stuck`` is the
    diagnoser's currently-stuck jobs
    (SuspendedJobDiagnoser.stuck_now, the previous tick's —
    the same convention as History, the Work queue, and
    Blocked: the snapshot is assembled before the daemon
    diagnoses this tick's state): the Stuck jobs section
    groups them by type with count, oldest age, cause, and
    the idle labor that could work them, so the model stops
    re-designating an area whose jobs are unreachable.
    ``patterns`` is the M1 loop-pattern list
    (detect_loop_patterns over the journal's recent decisions,
    the previous tick's — the same convention as History): the
    pattern lines ride the History section, so the model sees
    a repeated successful-but-futile designation instead of
    re-running it. Only the futile ones render
    (_futile_loop_patterns, against this same collect's live
    jobs + first-seen ages): a pattern whose spawned jobs are
    draining, or which has no spawned-job mapping, renders
    nothing — a count alone cannot tell a loop from
    production, and the Stuck section's stale bar
    (STUCK_AFTER_TICKS) is the bar here too.
    ``gather_box`` is the daemon's cached derived gather box
    (daemon._gather_box, the previous tick's
    _derive_gather_box — the snapshot is assembled before
    planner.tick runs, the same convention as dig_site; the
    one exception is tick 1 after a daemon restart, where the
    cold-cache warm-up derives before the snapshot so the
    first tick is not empty): the
    LOOP line for a designate_gather pattern names it as the
    concrete alternative area. None (no derivation yet, or no
    unmarked brewable shrubs) renders the line without an
    alternative, never a guessed box. The Gather section names
    the box every tick it exists, with the unmarked count when
    the probe knows it (audit finding #8: the Stocks head
    alone names it only when the stacks key and a full probe
    are present).
    ``gather_brewable_unmarked`` is the same derivation's count
    of unmarked brewable shrubs in the field (daemon.
    _gather_brewable_unmarked, the previous tick's probe — the
    same one-tick lag as the box): the Stocks head prints it as
    the ungathered number beside the in-stock stacks. None (no
    probe yet, or a probe error) omits the clause, never a
    guessed count.
    ``blocked_sites`` is the blocked-sites memory's live records
    (daemon._blocked_sites.live(), the previous tick's — the same
    convention as placement): the Placement section lists them
    as do-not-retry, so the model stops proposing a site that
    just failed and builds on a verified site instead.
    ``picked_out`` is the picked-out-areas memory's live records
    (daemon._picked_out_areas.live(), the previous tick's):
    the History section lists them as PICKED OUT lines, so the
    model stops re-designating a gather area with no shrubs
    left. Both are None when the daemon has no memory yet —
    the sections render without the lines, never a guess.
    ``suppressed`` is the daemon's suppression registry
    (daemon.suppressed_jobs_snapshot, part (b) v1, same
    previous-tick convention): the Stuck jobs section gains a
    Suppressed line per suppressed group, and a suppressed job
    is never counted in the stuck total (U-7).
    ``model_events`` is the journal's recent daemon_events rows
    (Journal.recent_events, newest-first, the previous tick's
    events among the newest few): M3 reads the
    model_action_rejected rows — the previous tick's rejected
    actions render as REJECTED lines in History, capped at
    MAX_REJECTED_LINES; M4 reads the model_failure rows — when
    the previous tick's decision row is a rule fallback, the
    tick-matched failure renders as the one-line fallback
    notice; M10 reads the dig_rewritten rows — when the
    previous tick's dig was re-sited, the tick-matched rewrite
    renders as a one-line note in the Dig section. All three
    are pure functions over these rows
    (recent_rejected_actions, previous_tick_fallback,
    previous_tick_dig_rewrite), so a fetch failure degrades
    to no lines, never a dead tick — the same contract as the
    decisions fetch.
    ``live`` is the live-loop variant:
    the suggestion names catalog actions instead of composed
    tasks (both runnable since G6) and never names a query —
    the M1 driver keeps live=False.
    ``farm_plan`` is the daemon's season plan
    (farm_plan.compute_season_plan output, the previous tick's
    — the same convention as dig_site): the Affordances
    section's farm family reads it, so the model sees which
    crop a plot can take this season instead of proposing a
    crop the season cannot ripen. None (not derived yet)
    omits the family, never a guessed crop.
    ``manager_present`` is the nobles probe's manager verdict
    (True / False / None when the probe failed): the
    Affordances section's cook and manager-order families
    read it. None omits both families, never a guessed
    verdict — the HTTP snapshot route does not probe for it,
    so its snapshots omit the families while the live tick
    snapshot (which probes once per tick, cached) carries
    them.
    ``fort_save_dir`` is the loaded save-dir name the deaths
    are attributed to (the daemon passes its resolved save
    dir): the death attention items are filtered to this fort,
    the same rule the planner's death rule uses. '' means
    unknown — the year + recency guards still apply.
    ``refuted_deaths`` is the Journal's durable death
    refutations (death_backfill's tolerant reader, or None):
    the SURVIVAL block's recent-death line reads only
    unrefuted diagnosed deaths, the same rule the planner's
    death rule uses — a refuted death must not keep the block
    firing for 14 days.
    ``accounting_consume`` (M7): when true (the daemon's tick
    snapshot — the model decider's prompt input) rendering a job
    accounting line marks its tallies rendered, so the line fires
    once per queue-emptying window. False renders the same delta
    as a peek without marking it (the HTTP snapshot route), so a
    read cannot eat the live decider's line.

    ``record_baselines``: when true (the default) each section's
    full text is stored as the Store's next diff baseline, so a
    later assemble of unchanged state renders the section as a
    one-liner. False renders the full sections without reading
    or writing baselines — a peek (the daemon's per-tick HTTP
    snapshot: the same tick state assembled a second time in
    the live=False wording for GET /v1/snapshot). A peek that
    recorded baselines would render every section "unchanged"
    on the very next assemble of the same state, including the
    next tick's decider snapshot; a peek that diffed without
    recording would render the peek itself as one-liners. Unlike
    ``diff_only`` (which still diffs, rendering one-liners, and
    only skips the recording), ``record_baselines=False`` skips
    the diffing entirely, so the peek renders the full sections.
    """
    acct = accountant or TokenAccountant()
    status = state.get("status") or {}
    tick = status.get("year_tick")
    tick = tick if isinstance(tick, int) else 0
    # LP-14: the burn-rate windows run on the ABSOLUTE tick, not
    # the year tick — a year_tick window excludes last year's rows
    # for the first week of each year and the stocks section prints
    # no burn rate every January. One computation, used by both
    # trends_dict and _stocks (never two different conversions).
    # None when the clock is unparseable: trends_dict degrades to
    # {} and _stocks skips its burn-rate lines (its isinstance
    # guard), never a crash.
    abs_tick = absolute_tick_from_status(status)

    # Per-section guard (assemble-section-guard): one section
    # builder raising degrades that section to its unavailable
    # line, never the tick. Every degradation is recorded in
    # section_errors (returned with the snapshot; the daemon
    # journals each entry as snapshot_error), so a blind
    # section is visible, not silent. A degraded section keeps
    # its priority slot and its cut order: the cut lambdas
    # below fall back to the built text's first line (the
    # unavailable line) when the compact re-render raises.
    section_errors: list[dict[str, str]] = []

    def _note(name: str, exc: Exception) -> None:
        section_errors.append(
            {"section": name,
             "error": f"{type(exc).__name__}: {exc}"})

    def _guard(name: str, build: Callable[[], tuple[str, str]]
               ) -> tuple[str, str]:
        try:
            return build()
        except Exception as exc:  # noqa: BLE001 - the guard IS the backstop
            _note(name, exc)
            return _unavailable_line(_SECTION_DISPLAY[name], exc)

    # The attention items are computed once and shared by the
    # attention section and the suggestion. Always built — the
    # threats + stocks checks need no detector; only the arrivals
    # need one (and are skipped without it). LP-13: the trend
    # dict (same numbers the planner's trend rules see) and the
    # ghost list ride the same call, so the trend/distress/ghost
    # items agree with the trend decisions.
    # Death diagnoses, read once and shared by the Events
    # section (the cause on the death line) and Attention (the
    # death item): the Store's diagnosed deaths, or [] when
    # there is no Store or the read fails — no deaths is "no
    # death lines", never a dead snapshot. The death item also
    # carries the dwarf's name when one is resolvable (the dead
    # unit is gone from the living lists, so the Store row
    # alone has no name): first the death event's resolution,
    # then the state's own dead / ghost / citizen lists.
    try:
        _deaths = store.deaths() if store is not None else []
    except Exception:  # noqa: BLE001 - no deaths is "no death lines"
        _deaths = []
    try:
        from .events import same_fort_save as _same_fort_save
    except Exception:  # noqa: BLE001 - no filter is "fail open"
        _same_fort_save = None
    _deaths_by_unit: dict[int, str] = {}
    _deaths_for_attention: list[dict[str, Any]] = []
    if isinstance(_deaths, list):
        for _d in _deaths:
            if not isinstance(_d, dict):
                continue
            if type(_d.get("unit_id")) is int \
                    and isinstance(_d.get("cause"), str):
                # A row from another fort never supplies the cause
                # for this fort's death line (unit ids repeat
                # across forts); unattributed rows fail open, the
                # same rule the planner's death rule uses.
                _fort = _d.get("fort")
                _other_fort = (
                    _same_fort_save is not None
                    and isinstance(_fort, str) and _fort
                    and isinstance(fort_save_dir, str)
                    and fort_save_dir
                    and not _same_fort_save(_fort, fort_save_dir))
                if not _other_fort:
                    _deaths_by_unit[_d["unit_id"]] = _d["cause"]
            _deaths_for_attention.append(dict(_d))
    _death_names: dict[int, str] = {}
    if isinstance(events, (list, tuple)):
        for _ev in events:
            if not isinstance(_ev, dict) \
                    or _ev.get("type") != "unit_death":
                continue
            _data = _ev.get("data")
            if not isinstance(_data, dict):
                continue
            _uid = _data.get("unit_id")
            _nm = _data.get("name")
            if type(_uid) is int and isinstance(_nm, str) \
                    and _nm.strip():
                _death_names.setdefault(_uid, _nm.strip())
    _units_state = state.get("units") \
        if isinstance(state, dict) else None
    if isinstance(_units_state, dict):
        for _key in ("citizens", "dead", "ghosts"):
            _lst = _units_state.get(_key)
            if not isinstance(_lst, list):
                continue
            for _rec in _lst:
                if not isinstance(_rec, dict):
                    continue
                _uid = _rec.get("id")
                _nm = _rec.get("name")
                if type(_uid) is int and isinstance(_nm, str) \
                        and _nm.strip():
                    _death_names.setdefault(_uid, _nm.strip())
    for _row in _deaths_for_attention:
        _nm = _death_names.get(_row.get("unit_id"))
        if _nm:
            _row["name"] = _nm
    # A raise here degrades the Attention section: the items are
    # [] on that path, never a stale or partial list, so the
    # suggestion falls back to its state-derived defaults
    # instead of one built on half-seen items.
    try:
        att_items = build_attention(
            state, detector, surface_z=surface_z, loops=loops,
            trends=trends_dict(store, abs_tick, state.get("stocks")),
            ghosts=ghosts, deaths=_deaths_for_attention,
            fort_save_dir=fort_save_dir, live=live,
            offerings=offerings)
        att_text, att_short = _attention_items(att_items, live=live)
    except Exception as exc:  # noqa: BLE001 - attention degrades, never kills
        _note("attention", exc)
        att_items = []
        att_text, att_short = _unavailable_line("Attention", exc)
    header_text, header_short = _guard("header",
                                       lambda: _header(state))
    goals_text, goals_short = _guard("goals",
                                     lambda: _goals(goals))
    status_text, status_short = _guard("status",
                                       lambda: _status(state))
    stocks_text, stocks_short = _guard(
        "stocks", lambda: _stocks(
            state, store, abs_tick,
            gather_brewable_unmarked=gather_brewable_unmarked,
            gather_box=gather_box))
    gather_text, gather_short = _guard(
        "gather", lambda: _gather(
            gather_box,
            gather_brewable_unmarked=gather_brewable_unmarked))
    kitchen_text, kitchen_short = _guard("kitchen",
                                         lambda: _kitchen(state))
    animals_text, animals_short = _guard(
        "animals", lambda: _animals_section(animals))
    clothing_text, clothing_short = _guard(
        "clothing", lambda: _clothing(state))
    materials_text, materials_short = _guard(
        "materials", lambda: _materials(state))
    units_text, units_short = _guard("units",
                                     lambda: _units(state))
    entities_text, entities_short = _guard(
        "entities", lambda: _entities(state))
    buildings_text, buildings_short = _guard(
        "buildings", lambda: _buildings(state))
    # Job ages once, shared by the Jobs section and the M1
    # loop-pattern futility check (both read the same
    # first-seen ages from the same collect — one call, never
    # two different ages for one tick).
    ages = _job_ages(state, store, abs_tick)
    jobs_text, jobs_short = _guard(
        "jobs",
        lambda: _jobs(state, job_ages=ages, store=store,
                      accounting_consume=accounting_consume))
    # Throughput step E: the pending-work queue — the deferred
    # decisions from the daemon's own decide() output (the
    # previous tick's, since this snapshot is assembled before
    # planner.tick runs, the same convention as History).
    work_queue_text, work_queue_short = _guard(
        "workqueue", lambda: _work_queue(deferred))
    reports_text, reports_short = _guard("reports",
                                         lambda: _reports(state))
    areas_text, areas_short = _guard(
        "areas", lambda: _areas(areas, survey, tick))
    events_text, events_short = _guard("events",
                                       lambda: _events(
                                           events, _deaths_by_unit,
                                           abs_tick))
    # M1 futility half: the count-only patterns are gated on
    # the live jobs + ages from this same collect before they
    # reach History — a draining queue renders no line.
    # M3 + M4 (error surfacing): the previous tick is the
    # latest decision row's tick — the same anchor History
    # itself uses, so a rejection or failure from any older
    # tick renders nothing. The buildings list rides the
    # REJECTED lines so a wrong-building why can name the
    # correct id (the S1 shape: the only FarmPlot is #10).
    # A malformed decisions value cannot raise here: a bad
    # anchor degrades to None (no tick-matched lines), and
    # the History build below — guarded — degrades the
    # section instead of the snapshot.
    try:
        _latest_rows = ([d for d in decisions
                         if isinstance(d, dict)] if decisions else [])
        _prev_tick = (_latest_rows[-1].get("tick")
                      if _latest_rows else None)
    except Exception:  # noqa: BLE001 - no anchor, no tick-matched lines
        _prev_tick = None

    def _build_history() -> tuple[str, str]:
        _rejected = recent_rejected_actions(model_events, _prev_tick)
        _fallback = previous_tick_fallback(decisions, model_events)
        _bldg_state = (state.get("buildings")
                       if isinstance(state, dict) else None)
        _bldg_list = (_bldg_state.get("list")
                      if isinstance(_bldg_state, dict) else None)
        return _history(
            decisions,
            _futile_loop_patterns(patterns, state, ages),
            gather_box, rejected=_rejected, fallback=_fallback,
            buildings=_bldg_list, picked_out=picked_out)

    history_text, history_short = _guard("history", _build_history)
    # Placement (verified free + reachable sites, compact): a few
    # named options per kind with what makes each one good — not a
    # dump of every free tile. The full detail lives behind
    # GET /v1/sites. The section is diffed like the others, so an
    # unchanged placement renders as a one-liner.
    placement_text, placement_short = _guard(
        "placement",
        lambda: _placement(placement, blocked_sites, live=live))

    # Military (readiness / threat / wounded, MILITARY.md §15.1).
    # Readiness is None until the phase-2 observation lands, so
    # the first line says the state is unknown, never zero. The
    # section is capped by construction (3 squads, 1 threat clause,
    # 1 exception line) and must not grow with population, hostile
    # count, or stockpile size.
    military_text, military_short = _guard(
        "military", lambda: _military(state))

    # Levers (LEVER-1 wiring): one line per lever, capped at 5
    # by levers.lever_snapshot_lines — which way each stands,
    # what each controls, whether a pull is pending. A fort with
    # no levers renders as none, never a guessed state.
    levers_text, levers_short = _guard("levers",
                                       lambda: _levers(state))

    # Burrows (R2-15): burrow list + civilian alert state, one
    # line per burrow (capped at 3) plus the alert line. A fort
    # with no burrows renders as none defined, never a guessed
    # state; a missing section renders as unavailable.
    burrows_text, burrows_short = _guard(
        "burrows", lambda: _burrows(state))

    # Flood (R2-14 wiring): the daemon's latest detection, or the
    # no-scan-yet line before the first slow-cadence scan. Capped
    # at 3 lines by flood_snapshot_lines, per the scaling
    # invariant — the section cannot grow with the flood.
    flood_text, flood_short = _guard("flood",
                                     lambda: _flood(state))

    # Trade (depot / caravan / broker; top 3 buy items; sell
    # readiness). The daemon feeds its trading cache (buy list,
    # caravan, broker); the section is capped at three buy items by
    # trading.trade_snapshot_lines and never grows with population,
    # buy-list size, or trade-stockpile size. A None cache (before
    # the first compute) renders as uncomputed, never as no depot.
    trade_text, trade_short = _guard(
        "trade", lambda: _trade(state, trading))

    # The dig site (decider information, 2026-12-02): the
    # daemon's derived site, or "no derived dig site" when
    # there is none. The model decides whether to dig from
    # this, not from a guess. M10 (error surfacing): when
    # the previous tick's dig was re-sited (the validator
    # replaced the model's box/mode with the derived site),
    # a one-line note names the derived site — the Dig
    # section already shows what WILL happen, the note says
    # the model's proposal was replaced, and why.
    dig_text, dig_short = _guard("dig", lambda: _dig(dig_site))
    # The rewrite note is advisory: a raise in the lookup
    # drops the note, never the Dig section (the section
    # itself rendered — the note is one line on it).
    try:
        _dig_rewrite = previous_tick_dig_rewrite(model_events,
                                                 _prev_tick)
    except Exception:  # noqa: BLE001 - no note, never a dead tick
        _dig_rewrite = None
    if _dig_rewrite is not None:
        _rewrite_line = _dig_rewrite_line(_dig_rewrite)
        if _rewrite_line:
            dig_text += "\n" + _rewrite_line

    # The backoff (decider-queued-backoff, 2026-12-02): the
    # goals in their 180s backoff, or "nothing in backoff".
    blocked_text, blocked_short = _guard(
        "blocked", lambda: _blocked(blocked, state))

    # The stuck jobs (stuck-job visibility, 2026-12-02): the
    # diagnoser's currently-stuck jobs, or "none" when nothing
    # is stuck. Part (b) v1: the daemon's suppression registry
    # rides the same section as the Suppressed line.
    stuck_text, stuck_short = _guard(
        "stuck",
        lambda: _stuck_jobs(stuck, state, suppressed=suppressed))

    # The opportunities (gap R3-P2-3): what the fort could do
    # next, as facts — the unexploited resource, the idle
    # capacity, the job nobody has queued. Never a suggestion,
    # never an action, never a pause. Derived only from data
    # the assembler already has (survey, stocks, jobs,
    # buildings); no new game reads.
    opp_text, opp_short = _guard(
        "opportunities",
        lambda: _opportunities(state, survey, tick))

    # The affordances (snapshot-affordance-layer, 2026-12-05):
    # per action family, AVAILABLE or BLOCKED with the blocker
    # and the unblock step — the model reads it before
    # proposing, so a futile proposal never spends a call.
    # Same previous-tick convention as dig_site / sites /
    # gather_box for the derived inputs (farm_plan,
    # manager_present): the snapshot is assembled before the
    # daemon derives this tick's.
    #
    # The farm family's light rule needs the surface z. The
    # caller's surface_z comes from the areas cache, which is
    # empty whenever no planner tick has run (a paused loop, the
    # HTTP route on a fresh daemon) — the exact case the farm
    # line exists for. Fall back to the same LP-10/VG-53
    # definition the areas derive from: the highest corroborated
    # building z, read off this state's own building list (no
    # probe, no pause). Still None on an unreadable list, and
    # the family then omits rather than guesses.
    _afford_surface_z = surface_z
    if _afford_surface_z is None:
        try:
            from .spatial import ground_building_z
            _afford_surface_z = ground_building_z(
                (state.get("buildings") or {}).get("list") or [])
        except Exception:  # noqa: BLE001 - no surface, farm omits
            _afford_surface_z = None
    afford_text, afford_short = _guard(
        "affordances",
        lambda: _affordances(
            state, sites=sites, gather_box=gather_box,
            gather_brewable_unmarked=gather_brewable_unmarked,
            dig_site=dig_site, farm_plan=farm_plan,
            manager_present=manager_present, trading=trading,
            surface_z=_afford_surface_z))

    # The suggestion comes from the top attention item. The sites
    # (probe-verified free workshop sites, derived by the daemon)
    # give it a concrete build coordinate when it recommends a
    # still — without one the model stalls ("the observation gives
    # no free ground coordinates", M1 run #6). A raise here
    # degrades to no suggestion (the Attention section above
    # still shows the urgent items), never a dead tick.
    try:
        suggestion = suggest(state, att_items, sites=sites,
                             live=live, dig_site=dig_site)
    except Exception as exc:  # noqa: BLE001 - no suggestion, never a dead tick
        _note("suggestion", exc)
        suggestion = None

    # The SURVIVAL block (survival-escalation, 2026-12-04):
    # the one survival need, ahead of everything else. Built
    # after the suggestion so the block can name the exact
    # first action ("DO THIS FIRST: ...") — the suggestion is
    # the action, the block is the reason it cannot be skipped.
    # An empty block (nothing survival-critical) renders as
    # nothing: the section drops out of the text join.
    survival_text, survival_short = _guard(
        "survival",
        lambda: _survival_section(
            state, store, abs_tick, _deaths_for_attention,
            refuted_deaths, fort_save_dir, suggestion))

    sections = [
        _section("header", header_text, header_short, 99),
        _section("survival", survival_text, survival_short, 99),
        _section("attention", att_text, att_short, 99),
        _section("affordances", afford_text, afford_short, 90,
                 cut=lambda: _cut_or_first(
                     lambda: _affordances_compact(
                         state, sites=sites, gather_box=gather_box,
                         gather_brewable_unmarked=(
                             gather_brewable_unmarked),
                         dig_site=dig_site, farm_plan=farm_plan,
                         manager_present=manager_present,
                         trading=trading,
                         surface_z=_afford_surface_z),
                     afford_text)),
        _section("opportunities", opp_text, opp_short, 45,
                 cut=lambda: _cut_or_first(
                     lambda: _opportunities_compact(
                         state, survey, tick),
                     opp_text)),
        _section("goals", goals_text, goals_short, 80,
                 cut=lambda: ""),
        _section("status", status_text, status_short, 99),
        _section("stocks", stocks_text, stocks_short, 70,
                 cut=lambda: _cut_or_first(
                     lambda: _stocks(
                         state, None, tick,
                         gather_brewable_unmarked=(
                             gather_brewable_unmarked),
                         gather_box=gather_box)[0].split("\n")[0],
                     stocks_text)),
        _section("gather", gather_text, gather_short, 65,
                 cut=lambda: gather_text.split("\n")[0]),
        _section("kitchen", kitchen_text, kitchen_short, 65,
                 cut=lambda: kitchen_text.split("\n")[0]),
        _section("animals", animals_text, animals_short, 70,
                 cut=lambda: animals_text.split("\n")[0]),
        _section("clothing", clothing_text, clothing_short, 65,
                 cut=lambda: clothing_text.split("\n")[0]),
        _section("materials", materials_text, materials_short, 65,
                 cut=lambda: ""),
        _section("units", units_text, units_short, 60,
                 cut=lambda: _cut_or_first(
                     lambda: _units_compact(state), units_text)),
        _section("entities", entities_text, entities_short, 65,
                 cut=lambda: _cut_or_first(
                     lambda: _entities_compact(state),
                     entities_text)),
        _section("buildings", buildings_text, buildings_short, 50,
                 cut=lambda: _cut_or_first(
                     lambda: _buildings(state)[0].split("\n")[0],
                     buildings_text)),
        _section("dig", dig_text, dig_short, 50,
                 cut=lambda: dig_text.split("\n")[0]),
        _section("jobs", jobs_text, jobs_short, 55,
                 cut=lambda: _cut_or_first(
                     lambda: _jobs_cut_text(jobs_text),
                     jobs_text)),
        _section("stuck", stuck_text, stuck_short, 60,
                 cut=lambda: stuck_text.split("\n")[0]),
        _section("blocked", blocked_text, blocked_short, 85,
                 cut=lambda: blocked_text.split("\n")[0]),
        _section("workqueue", work_queue_text, work_queue_short, 50,
                 cut=lambda: work_queue_text.split("\n")[0]),
        _section("reports", reports_text, reports_short, 40,
                 cut=lambda: _cut_or_first(
                     lambda: _reports_trimmed(state), reports_text)),
        _section("areas", areas_text, areas_short, 45,
                 cut=lambda: _cut_or_first(
                     lambda: _areas_compact(areas, survey, tick),
                     areas_text)),
        # Placement is never-drop and already bounded (<=3 sites
        # per kind, 8 kinds): its cut form is itself. The old
        # cut=lambda: "" dropped the verified sites first under
        # pressure — the exact section a build decision needs.
        _section("placement", placement_text, placement_short, 55,
                 cut=lambda: placement_text),
        _section("trade", trade_text, trade_short, 55,
                 cut=lambda: trade_text.split("\n")[0]),
        _section("military", military_text, military_short, 75,
                 cut=lambda: military_text.split("\n")[0]),
        _section("levers", levers_text, levers_short, 75,
                 cut=lambda: levers_text.split("\n")[0]),
        _section("burrows", burrows_text, burrows_short, 75,
                 cut=lambda: burrows_text.split("\n")[0]),
        _section("flood", flood_text, flood_short, 80,
                 cut=lambda: flood_text.split("\n")[0]),
        _section("events", events_text, events_short, 75,
                 cut=lambda: ""),
        # M9 (error surfacing): History is the lowest-priority
        # section, cut first — but the cut keeps a one-line
        # short form (ok/failed counts + the latest failure's
        # outcome) instead of dropping the section entirely,
        # so the failure memory survives under pressure. The
        # cut order and History's priority are unchanged.
        _section("history", history_text, history_short, 30,
                 cut=lambda: _cut_or_first(
                     lambda: _history_short_form(decisions),
                     history_text)),
    ]

    # DFH_NO_AFFORDANCES=1 (affordance A/B re-run, 2026-12-05):
    # the control arm omits the section entirely — the same code
    # with the section off, so the only rendered difference
    # between arms is the section itself. Filtered here, after
    # the list is built: the _affordances computation above is
    # pure (state in, text out — no probes, no store writes),
    # so computing it and dropping the entry costs nothing, and
    # no baseline is recorded for it while disabled (re-enabling
    # renders the section in full, never a stale "unchanged"
    # one-liner). Read in assemble() so every call site — tick
    # path, HTTP peek, routes — honors it the same way.
    if os.environ.get("DFH_NO_AFFORDANCES") == "1":
        sections = [s for s in sections
                    if s["name"] != "affordances"]

    # Diffing: an unchanged section renders as a one-liner. The
    # full text is still stored as the next baseline. Threats,
    # attention, survival, and failure feedback are never diffed
    # away — the attention section is always rendered in full,
    # and the survival block must re-appear every tick the need
    # persists, not collapse to "unchanged" while a dwarf dies.
    rendered: list[dict[str, Any]] = []
    for s in sections:
        full = s["text"]
        if (record_baselines and store is not None
                and s["name"] not in ("attention", "survival")):
            prev = store.get_snapshot(s["name"])
            if prev is not None and prev["text"] == full:
                s["text"] = (f"{s['name']}: unchanged "
                             f"({s['short']}).")
                s["diffed"] = True
            else:
                s["diffed"] = False
            # GLM Tier 2: a read-only assemble (GET /v1/snapshot)
            # diffs against the baseline but must not move it —
            # two concurrent GETs interleaved baseline read/writes,
            # and a read moved the live decider's baseline. The
            # tick path (diff_only=False) still records.
            if not diff_only:
                store.record_snapshot(tick, s["name"], full)
        else:
            s["diffed"] = False
        rendered.append(s)

    # Suggestion goes after attention, before the rest.
    if suggestion:
        rendered.insert(2, _section("suggestion", suggestion,
                                    "1 suggestion", 99))

    kept, cuts = acct.fit(rendered)
    text = "\n\n".join(s["text"] for s in kept if s.get("text"))
    tokens = acct.count(text)
    return {
        "text": text,
        "sections": {s["name"]: s["text"] for s in kept
                     if s.get("text")},
        "tokens": tokens,
        "wire_tokens": acct.wire_count(text),
        "tick": tick,
        # The in-game calendar date (e.g. "125-04-01"), as a field:
        # the M1 driver used to take it from the status section
        # text, which starts with "Population: ..." — the wrong
        # line (2026-11-26). A section's text is never a date.
        "date": (status.get("date") or "unknown date"),
        "cuts": cuts,
        "suggestion": suggestion,
        "section_errors": section_errors,
        "cost": {"tokens": tokens,
                 "wire_tokens": acct.wire_count(text),
                 "ms": 0},
    }


def _units_compact(state: dict[str, Any]) -> str:
    """Units reduced to counts only (the cut-order compaction)."""
    units = state.get("units") or {}
    citizens = units.get("citizens") or []
    ghosts = units.get("ghosts")
    ghosts = ghosts if isinstance(ghosts, list) else []
    dead = units.get("dead")
    dead = dead if isinstance(dead, list) else []
    if ghosts or dead:
        parts = [f"{len(citizens)} living citizens"]
        if ghosts:
            parts.append(f"{len(ghosts)} ghosts")
        if dead:
            parts.append(f"{len(dead)} dead")
        return (f"Units: {', '.join(parts)} "
                "(compacted to counts).")
    return f"Units: {len(citizens)} citizens (compacted to counts)."


def _entities_compact(state: dict[str, Any]) -> str:
    """Entities reduced to counts only."""
    units = state.get("units") or {}
    total = units.get("total_active_units")
    hostiles = units.get("hostiles") or []
    return (f"Entities: {total} active units, "
            f"{len(hostiles)} hostiles (compacted to counts).")


def _reports_trimmed(state: dict[str, Any]) -> str:
    """Reports reduced to the single newest announcement."""
    reports = state.get("reports") or {}
    anns = reports.get("announcements") or []
    if not anns:
        return "Reports: nothing new."
    return f"Reports: {_report_line(anns[-1])}"


def _areas_compact(areas: Optional[list[dict[str, Any]]],
                   survey: Optional[dict[str, Any]],
                   tick: Optional[int] = None) -> str:
    """Areas reduced to the count + the survey summary line."""
    areas = _areas_list(areas)
    if areas is None:
        return "Areas: unavailable (not derived yet)."
    out = f"Areas: {len(areas)} areas (compacted to the count)."
    if isinstance(survey, dict):
        summary = survey.get("summary") or []
        if summary:
            out += " Survey" + _survey_age_note(survey, tick) + ": " \
                + " ".join(summary[:2])
    else:
        out += " Survey: not surveyed yet."
    return out


# LP-8: how many missed days one planner tick may catch up. A
# tick spans 2-3 day boundaries in normal play (the game runs
# ~33 ticks/sec, a day ~36s, vs planner ticks ~75-90s); a longer
# gap means the daemon was down while the game ran on. Past a
# week there is no distinct observation left to attribute per
# day — the stamped state would be this tick's state carried
# back across weeks, which fabricates a history — so the oldest
# days stay unwritten (as they were before the catch-up) and
# only the most recent week is caught up.
MAX_CATCHUP_DAYS = 7


def _sample_state_at(state: dict[str, Any], store: Store,
                     tick: int,
                     known_uids: set[int] | None = None) -> None:
    """Sample the state's trends + unit history at ``tick``: the
    metrics (drink, food, wood, stone, population) and one row
    per citizen (dwarves.record_citizens is the single mapping
    from a live citizen record to a Store sample). The last
    sampled day is the max trend tick across ALL metrics, not
    drink alone (2026-11-27, external review Table 4 row 1):
    if the stocks section fails, no drink sample lands and a
    drink-only gate never blocks — unit history rewrites every
    tick, trends grow unbounded, and the per-day diary write
    fires every tick. Any metric landing proves a sample was
    taken that day."""
    # Malformed sections read as empty, never raise: the state
    # is Lua JSON, and a str status/stocks/units or a non-list
    # citizens must sample nothing for that section.
    status = state.get("status")
    status = status if isinstance(status, dict) else {}
    stocks = state.get("stocks")
    stocks = stocks if isinstance(stocks, dict) else {}
    units = state.get("units")
    units = units if isinstance(units, dict) else {}
    citizens = units.get("citizens")
    citizens = citizens if isinstance(citizens, list) else []
    if known_uids is not None:
        # LP-8 catch-up back-stamp: a missed day is stamped with
        # the state first observed after it ended, but a citizen
        # first seen in that observation (a migrant/baby who
        # arrived during the gap) was not necessarily alive on
        # the missed day — stamping them there listed them in
        # the fort before they arrived. Only citizens already
        # sampled before the gap are back-stamped; a newcomer
        # first appears on the current day's real sample (their
        # arrival still reaches the missed day via the events
        # feed). Malformed ids never match the known set.
        citizens = [c for c in citizens
                    if isinstance(c, dict)
                    and type(c.get("id")) is int
                    and c["id"] in known_uids]
    pop = status.get("population") or {}
    metrics = {
        "drink": stocks.get("drink_units"),
        "food": stocks.get("food_units"),
        "wood": stocks.get("wood_units"),
        "stone": stocks.get("stone_units"),
        # A back-stamped day's population is the back-stamped
        # citizens, never today's headcount carried backwards.
        "population": (len(citizens) if known_uids is not None
                       else len(citizens) or pop.get("citizens")),
    }
    for metric, val in metrics.items():
        if isinstance(val, (int, float)):
            store.sample_trend(tick, metric, float(val))
    # One sample per citizen (the diary write uses the same
    # function to capture the run-end state, since no samples are
    # taken while the loop is paused).
    from .dwarves import record_citizens
    record_citizens(store, tick, citizens)
    # Building history (R3-P1-1): the same daily sample records
    # the live buildings list — one identity per building id, so
    # the diary's workshop map can name a past day's workshops
    # from the Store instead of the M1 run logs (which never see
    # a live-loop build). A missing buildings section (a failed
    # collect) records nothing — a failed read must never mark
    # live buildings demolished. Malformed entries fail open
    # inside record_buildings, never crash the sample.
    buildings = state.get("buildings")
    # Same back-stamp rule: a building first observed after the
    # gap must not gain a first-seen tick on a missed day.
    if known_uids is None and isinstance(buildings, dict):
        store.record_buildings(tick, buildings.get("list") or [])


def sample_daily_days(state: dict[str, Any], store: Store
                      ) -> list[int]:
    """Sample trends + unit history once per in-game day, and
    return the ABSOLUTE day-start ticks newly sampled in this
    call (``[]`` when nothing was sampled).

    Called every tick; samples only when the absolute day number
    has advanced past the last sampled day (LP-14: the clock is
    the ABSOLUTE tick, ``year * 403200 + year_tick`` — the old
    year_tick comparison fired the reload check at EVERY year
    boundary, when the year tick wraps 403199 -> 0, and
    ``Store.clear_timeline`` wiped trends, unit history and
    deaths). An unparseable clock samples nothing and clears
    nothing (fail closed — never wipe on bad input).

    LP-8 catch-up: a planner tick can span several day
    boundaries, and the old code sampled only the latest day, so
    a tick spanning two boundaries silently dropped the
    intermediate day's diary entry (no error) — entries landed
    ~1 in 3 days. Every day from the day after the last sampled
    day through the current day is sampled now, so the daemon
    can write an entry for each ended day. A missed day's stamp
    is its last tick, carrying the state as first observed after
    the day ended — the same convention the old code already used
    for the latest day (it sampled at ``now``, inside the new
    day, and the diary wrote the day that just ended from it).
    The current day keeps its real observation tick. Consecutive
    missed days stamped with the same state diff to no changes,
    which is honest: nothing was observed to change. The day's
    events, deaths and decisions still come from the Journal /
    Store by tick, so a missed day with real events gets a real
    entry — and a missed day with nothing in any source gets no
    entry, because feed_is_writable refuses a feed with no fresh
    per-dwarf record, no usable lite record, no decisions and
    only trend stocks. The catch-up can never invent an event
    for a day with no feed data; it can only surface the feed
    the day already has.
    """
    now = absolute_tick_from_state(state)
    if now is None:
        return []
    # Reload check: if the current tick is BEHIND the last sampled
    # tick, the game was reloaded to an earlier save and the old
    # timeline is dead. Its samples would corrupt every burn rate
    # (the least-squares slope mixes two timelines — verified live
    # 2026-11-27: drink samples from the drink-0 timeline gave a
    # 0.3/day rate and "0.0 days left" while the real stock was 39)
    # and freeze sampling entirely (the day number went backwards,
    # so the day-advance check below never fires). Drop the whole
    # timeline — trends, unit history and deaths — and start fresh
    # (2026-11-27, external review Table 4 row 8: clearing only
    # the trends left the dead timeline's unit history and deaths
    # behind, so post-reload death diagnosis read future samples
    # from a timeline the fort no longer has). The year boundary
    # is NOT a reload: the absolute tick keeps moving forward
    # across it (LP-14).
    last = store.latest_sample_tick()
    decision = sample_decision(last, now)
    if decision == "reload":
        store.clear_timeline()
        last = None
    elif decision == "skip":
        return []
    first_day = (day_index(last) + 1 if last is not None
                 else day_index(now))
    now_day = day_index(now)
    days = list(range(first_day, now_day + 1))
    if len(days) > MAX_CATCHUP_DAYS:
        days = days[-MAX_CATCHUP_DAYS:]
    known_uids: set[int] | None = None
    if len(days) > 1 and last is not None:
        # Citizens sampled at or before the last sampled tick —
        # the only ones a missed day may be back-stamped with
        # (see _sample_state_at). Computed before any catch-up
        # row lands, so a newcomer's current-day sample cannot
        # make them "known" for the missed days.
        known_uids = set()
        for uid in store.unit_ids():
            if type(uid) is not int:
                continue
            if any(isinstance(s, dict)
                   and type(s.get("tick")) is int
                   and s["tick"] <= last
                   for s in store.unit_history(uid)):
                known_uids.add(uid)
    for day in days:
        tick = (now if day == now_day
                else (day + 1) * TICKS_PER_DAY - 1)
        _sample_state_at(
            state, store, tick,
            known_uids=None if day == now_day else known_uids)
    return [day * TICKS_PER_DAY for day in days]


def sample_daily(state: dict[str, Any], store: Store) -> bool:
    """Sample trends + unit history once per in-game day (see
    ``sample_daily_days`` for the catch-up). Returns True when a
    sample was taken."""
    return bool(sample_daily_days(state, store))
