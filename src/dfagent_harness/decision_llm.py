"""The live-loop model decider (LLM live play, design §2, step 2).

The model decides inside the live loop; the rule engine is the
per-tick fallback. This module holds everything the live path
needs that used to live in ``scripts/m1_driver.py``:

- :func:`parse_model_reply` (moved verbatim, with its malformed-input
  test table in ``tests/test_decision_llm.py``),
- the system prompts (:data:`SYSTEM_PROMPT`,
  :data:`SYSTEM_PROMPT_KNOWLEDGE`, :func:`system_prompt_for`) — the
  live loop uses the group-C "may use its own DF knowledge" variant,
  plus the live-play addendum below,
- :func:`compact_catalog_text` (the driver's catalog compaction),
- :class:`ModelDecider`: the §2.5 budget / breaker / provider chain.
  Every model-call attempt is timed (provider, kind, leg, wall
  timestamps, duration, outcome) as a daemon log line and a
  ``model_call_timing`` journal event, so the live p90 is
  measurable from the journal — timing never raises and never
  changes the fallback contract.

Budget (design §2.5, enforced here, never by the clients' retry
policy): 90 s total per tick, first call 75 s, one parse retry at
most, 15 s, sharing the budget — raised from 30/20/10 on
2026-12-02 by the runaway guard, which also caps every call at
``MAX_COMPLETION_TOKENS`` output tokens (see the guard block at
:class:`ModelDecider`): a live S1 call streamed 251,400 tokens
over 1501 s under the old 20 s timeout because urlopen's timeout
is per-read and steady streaming defeats it, so the timeout was
never the bound — max_tokens is. Worst case at the cap is ~71 s
at the conservative 115 tok/s, so 75 s covers it with TTFT /
prefill margin. No transport retries inside an attempt — the
clients' ``MAX_ATTEMPTS = 4`` / timeout-180 pattern is the
diary's LP-18 stall pattern and must never run on the decision
path, so the decider makes single-attempt HTTP calls
(:func:`_chat_once`) instead of using ``chat_full``.
"""

from __future__ import annotations

import base64
import hashlib
import http.client
import inspect
import json
import ssl
import threading
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from .actions import ACTIONS
from .assembler import (TARGET_TOKENS, WARNING_TOKENS,
                        TokenAccountant)
from .catalog import TASK_PARAMS, catalog
from .freeinference import API_KEY_PATH, FREEINFERENCE_BASE, USER_AGENT
from .freepi import MAX_COMPLETION_TOKENS
from .planner import Decision
from .spatial import estimate_tokens
from .typed_ids import validate_kwargs

__all__ = [
    "ACTION_DEFAULTS",
    "CATALOG_BUDGET_TOKENS",
    "CATALOG_MAX_CHARS",
    "DIG_ACTIONS",
    "LIVE_PLAY_ADDENDUM",
    "MAX_COMPLETION_TOKENS",
    "EXTERNAL_DECIDER_INBOX",
    "ExternalDecider",
    "ExternalDecisionInbox",
    "HAL_DECISION_INVALID",
    "HAL_DECISION_STALE",
    "HAL_MAX_STALE_LOOP_TICKS",
    "ModelAttempt",
    "ModelCallError",
    "ModelDecider",
    "NO_HAL_DECISION",
    "SYSTEM_PROMPT",
    "SYSTEM_PROMPT_KNOWLEDGE",
    "TASK_DEFAULTS",
    "_PARSE_RETRY_PROMPT",
    "PROMPT_BUDGET_TOKENS",
    "compact_catalog_text",
    "prompt_budget_report",
    "parse_model_reply",
    "system_prompt_for",
    "validate_decision_body",
]

# ----------------------------------------------------------------------
# System prompts (moved from scripts/m1_driver.py — the driver
# imports them back, so there is one copy, not two).
# ----------------------------------------------------------------------

# The specific parse error. It asks for just the valid JSON object —
# the same format as the original prompt — and nothing else.
_PARSE_RETRY_PROMPT = (
    "Your last reply could not be parsed as JSON: {error}. "
    "Reply again with just the valid JSON object in the same format "
    "as before (an object with \"reasoning\" and \"actions\") and "
    "nothing else — no prose, no fences, no extra keys.")

SYSTEM_PROMPT = """You are the overseer of a Dwarf Fortress fort. You know NOTHING about Dwarf Fortress or its mechanics. Do not use any prior knowledge of the game. Everything you need is in the observation below and the action catalog.

HOW THIS WORKS
- Each turn you receive an observation: the fort's state in plain words, what needs attention, and one suggested action for the single most urgent problem.
- You reply with JSON only: {"reasoning": "<one or two sentences>", "actions": [{"action": "<name>", "kwargs": {...}, "reason": "<why, in game terms>"}]}.
- At most 6 actions per turn. You may also reply with zero actions if nothing needs doing — but a fort always has something to do; an empty turn is suspicious.
- Prefer bulk forms over repeated calls: one `queue_job` with `count=N` instead of N `queue_job` calls, one large `designate_dig` box instead of many small ones. The cap counts actions, not work done — a bulk call does more per slot.
- You may also use a "query" action to pull detail the observation only indexes: {"action": "query", "kwargs": {"route": "/v1/column?x=97&y=97"}}. Valid query routes: /v1/slice, /v1/column, /v1/overview, /v1/areas, /v1/area/<id|name>, /v1/path, /v1/survey, /v1/sites?kind=workshop, /v1/unit/<id>, /v1/units, /v1/animals, /v1/memory/why/<unit_id>, /v1/wiki. The result comes back in your next observation. A query does not count toward the 6-action limit, but do not query when the observation already answers the question. To find a place to build, query /v1/sites?kind=<workshop|stockpile|zone|farm_plot|furniture|trap|room>&w=N&h=N — it returns verified-free sites with their coordinates, and a failed build names a verified alternative to use instead of the blocked site. When you do not know how something works or what to do about an event, look it up in the wiki instead of guessing: {"action": "query", "kwargs": {"route": "/v1/wiki?q=how does brewing work"}}. The briefing lines in the observation already name the wiki pages for the event you are facing — read the full page with /v1/wiki/<slug> when the briefing is not enough.
- The harness executes your actions through the real game and reports what happened (ok or failed, with the cause and the fix). A failed action is information, not a reason to stop: change approach next turn.
- NEVER invent coordinates, ids, or values. Use only what the observation and the catalog give you. If a coordinate is not in the observation, ask for it with a query or use the suggested action's parameters.
- Ids are typed: buildings are bldg_<n>, jobs job_<n>, items item_<n>, dwarves unit_<n>, manager orders order_<n>. Copy the typed id exactly as the observation shows it — a bare number is rejected.
- NEVER decide the run is over. The run continues until the harness says so. You decide actions, not whether to keep playing.

PRIORITIES (in order)
1. Survival: no dwarf dies of thirst or hunger. Drink and food come first.
2. Stability: keep dwarves fed, watered, rested, and unstressed; fix what breaks.
3. Growth: only once survival and stability are covered — dig, build, expand.

The catalog below lists every action you can take, with its parameters and legal values. A mistake in a parameter is recoverable: the harness tells you the legal values.
"""

# The guidance-off system prompt (HARNESS_ROLE.md §8.1 group C):
# the model is told it MAY use its own Dwarf Fortress knowledge.
# Built from SYSTEM_PROMPT by replacing only the know-nothing
# paragraph, so the rest of the prompt is byte-identical. If the
# replacement ever fails to match (SYSTEM_PROMPT edited), the
# fallback below keeps the know-nothing text rather than silently
# emitting a half-edited prompt — the test asserts the replacement
# took, so a drift fails loudly in CI, not live.
_SYSTEM_PROMPT_KNOWLEDGE = SYSTEM_PROMPT.replace(
    "You know NOTHING about Dwarf Fortress or its mechanics. "
    "Do not use any prior knowledge of the game. "
    "Everything you need is in the observation below and the action catalog.",
    "You may use your own knowledge of Dwarf Fortress mechanics to "
    "decide what to do. The observation below and the action catalog "
    "are the authoritative record of THIS fort — use them for the "
    "fort's actual state, coordinates, and legal actions, and your "
    "own knowledge for how the game works.",
    1)
SYSTEM_PROMPT_KNOWLEDGE = (
    _SYSTEM_PROMPT_KNOWLEDGE
    if _SYSTEM_PROMPT_KNOWLEDGE != SYSTEM_PROMPT
    else SYSTEM_PROMPT)


def system_prompt_for(group: str | None) -> str:
    """The system prompt for a guidance-off group: the knowledge
    variant for C and D (the model may use its own DF knowledge),
    the standard know-nothing prompt otherwise."""
    if isinstance(group, str) and group.lower() in ("c", "d"):
        return SYSTEM_PROMPT_KNOWLEDGE
    return SYSTEM_PROMPT


# ----------------------------------------------------------------------
# Live-play prompt addendum (design §2.1): the live loop is not the
# M1 driver. The model gets at most 2 actions (the live execute
# loop's cap, not the driver's 6), it cannot query (there is no
# next-tick query feedback in the live loop — the observation
# already carries what it needs), and it cannot run composed
# tasks: the live execute loop runs catalog actions through
# act() and composed ``task:*`` proposals through the daemon's
# task runner (G6 — before that, a task proposal was rejected
# and the whole tick fell back to rule). Every action carries
# priority / domain /
# goal_key, which the driver does not ask for.
# ----------------------------------------------------------------------
LIVE_PLAY_ADDENDUM = """
LIVE PLAY — you are playing the live fort, one decision per tick:
- Reply with at most 2 actions. You may reply with zero actions if nothing needs doing.
- Use ONLY the actions and composed tasks in the catalog below. Do NOT use "query" actions (you cannot query in live play — the observation already has what you need). Prefer a composed task when one exists for the goal (task:brew runs the whole brew and waits; queue_job only queues it): {"action": "task:brew", "kwargs": {"count": 2}}. A task takes only the kwargs its catalog entry lists; an unmet precondition fails with the have/need reason.
- You MAY include "priority" (1-5, 1 = act now), "domain" (threat, needs, nobles, production, expansion), and "goal_key" (a short stable slug like "drink:brew" — reuse the same goal_key when you repeat the same job) on each action, BESIDE "kwargs", never inside it: {"action": "<name>", "kwargs": {...}, "priority": 2, "domain": "needs", "goal_key": "drink:brew", "reason": "<why>"}. "kwargs" holds only the catalog parameters for that action. If you omit them the harness derives them from the action itself, so do not guess them.
- Build ONLY on a site listed in the Placement section of the observation. A site that is not listed is not verified — do not guess coordinates, and do not build on a tile a building, shrub, or dwarf already occupies. A failed build names a verified alternative: use it.
- Ids are typed: buildings are bldg_<n>, jobs job_<n>, items item_<n>, dwarves unit_<n>, manager orders order_<n>. Copy the typed id exactly as the observation shows it — a bare number is rejected. Building ids come ONLY from the Buildings section of the observation. NEVER guess a building id: a workshop, farm plot, or stockpile id you invent does not exist. queue_job needs a workshop id, set_farm_crop needs the farm plot's id.
- Before queueing a workshop job, check the Jobs section's queued counts for that workshop: do NOT queue more of a job that is already queued there — the counts already include your previous ticks' queues. A queued brew already holds 1 empty barrel and 1 brewable plant, so do not count those as available for new brews. Do NOT propose an action the Blocked section lists until its retry time has passed.
- For digging, propose designate_dig (or dig_to_completion) with no box, mode, or site of your own: the Dig section names the derived site the harness will dig, and the harness fills the box and mode from it. If the Dig section says there is no derived site, do NOT propose a dig. Do NOT pass "entrance", "allow_cavern", or "allow_new_entrance".
- The catalog's examples show coordinates from ANOTHER fort (z=175) — they illustrate the FORMAT only. NEVER copy an example's coordinates: any box you propose (designate_chop, designate_gather) must use this fort's level, the z the Buildings, Placement, and Dig sections show.
"""


#: (old, new) string surgery for live_system_prompt(): lines of
#: SYSTEM_PROMPT that contradict the live-play addendum, removed
#: from the live prompt only. The two full-line strips carry
#: their trailing newline so no blank line is left behind.
_LIVE_PROMPT_STRIPS = (
    ("- At most 6 actions per turn. You may also reply with zero "
     "actions if nothing needs doing — but a fort always has "
     "something to do; an empty turn is suspicious.\n", ""),
    ("- You may also use a \"query\" action to pull detail the "
     "observation only indexes: {\"action\": \"query\", \"kwargs\": "
     "{\"route\": \"/v1/column?x=97&y=97\"}}. Valid query routes: "
     "/v1/slice, /v1/column, /v1/overview, /v1/areas, "
     "/v1/area/<id|name>, /v1/path, /v1/survey, "
     "/v1/sites?kind=workshop, /v1/unit/<id>, /v1/units, "
     "/v1/animals, /v1/memory/why/<unit_id>, /v1/wiki. "
     "The result comes back in your next observation. A query does "
     "not count toward the 6-action limit, but do not query when "
     "the observation already answers the question. To find a "
     "place to build, query "
     "/v1/sites?kind=<workshop|stockpile|zone|farm_plot|furniture|"
     "trap|room>&w=N&h=N — it returns verified-free sites with "
     "their coordinates, and a failed build names a verified "
     "alternative to use instead of the blocked site. When you do "
     "not know how something works or what to do about an event, "
     "look it up in the wiki instead of guessing: {\"action\": "
     "\"query\", \"kwargs\": {\"route\": "
     "\"/v1/wiki?q=how does brewing work\"}}. The briefing lines "
     "in the observation already name the wiki pages for the event "
     "you are facing — read the full page with /v1/wiki/<slug> "
     "when the briefing is not enough.\n", ""),
    ("If a coordinate is not in the observation, ask for it with "
     "a query or use the suggested action's parameters.",
     "If a coordinate is not in the observation, use the "
     "suggested action's parameters."),
)


def live_system_prompt() -> str:
    """The live-loop system prompt: the group-C knowledge variant
    plus the live-play addendum, with the M1-driver lines that do
    not apply to live play stripped: the "At most 6 actions" line
    (live play caps at 2, per the addendum) and the "query" action
    paragraph (there is no query feedback in the live loop), plus
    the "ask for it with a query" clause in the NEVER-invent line
    (same reason). SYSTEM_PROMPT / SYSTEM_PROMPT_KNOWLEDGE are
    untouched — the M1 driver's prompt stays byte-identical. Each
    strip is an exact match on the line as written in
    SYSTEM_PROMPT, like the knowledge-variant replacement above:
    if SYSTEM_PROMPT is edited and a strip no longer matches, the
    live prompt keeps the stale line and the test in
    tests/test_decision_llm.py fails loudly instead of silently
    shipping a contradictory prompt."""
    prompt = SYSTEM_PROMPT_KNOWLEDGE
    for old, new in _LIVE_PROMPT_STRIPS:
        prompt = prompt.replace(old, new, 1)
    return prompt + LIVE_PLAY_ADDENDUM


# ----------------------------------------------------------------------
# parse_model_reply (moved from scripts/m1_driver.py, verbatim).
# ----------------------------------------------------------------------

#: Decision-envelope keys: they ride BESIDE "kwargs" on each
#: action object ({"action": ..., "kwargs": {...},
#: "priority": ..., "domain": ..., "goal_key": ...}), never
#: inside kwargs, which holds only the action's own catalog
#: parameters.
ENVELOPE_KEYS = ("priority", "domain", "goal_key")


def _promote_envelope_keys(entry: dict) -> dict:
    """One action object with envelope keys lifted out of kwargs.

    Live 2026-12-11, first qwen4-35b-a3b primary tick: the model
    put domain / goal_key / priority INSIDE kwargs
    (``labor_toggle: unknown parameter(s): domain, goal_key,
    priority``), every proposed action was invalid, and the tick
    fell back to the rule engine — the prompt's "on each action"
    did not say beside-vs-inside. The prompt now spells the
    shape out, and this is the parse-path tolerance for a model
    that still nests them: an envelope key found in kwargs is
    removed from kwargs (never passed to action validation) and
    promoted to the envelope when the envelope lacks it. When
    both places carry the key the ENVELOPE value wins and the
    kwargs copy is discarded — one consistent rule, and the
    envelope is the documented home. Promoted values ride raw:
    _validate derives + journals a wrong-typed priority /
    domain / goal_key, so promotion must not pre-validate (or
    silently fix) them here.

    Exception: a key that is a genuine parameter of the named
    action stays in kwargs — pull_lever's ``priority`` (bool,
    pull at high priority) is a catalog parameter, not decision
    metadata, and stripping it would silently change the pull.
    Unknown actions / tasks / query / drain_flood have no
    signature to consult, so their envelope keys promote; the
    validator still rejects the action itself where it must,
    and any OTHER unknown kwargs key still rejects as before.

    The input (untrusted model output, possibly shared with
    the caller's structures) is never mutated; when nothing
    needs lifting the entry itself is returned. Idempotent, so
    _validate can re-apply it to actions that
    never went through parse_model_reply (the external/HAL
    decider's inbox path)."""
    if not isinstance(entry, dict):
        return entry
    kwargs = entry.get("kwargs")
    if not isinstance(kwargs, dict):
        return entry
    if not any(key in kwargs for key in ENVELOPE_KEYS):
        return entry
    name = entry.get("action")
    legal: set[str] = set()
    if isinstance(name, str) and name in ACTIONS:
        legal = set(inspect.signature(ACTIONS[name]).parameters)
    out = dict(entry)
    clean_kwargs = dict(kwargs)
    for key in ENVELOPE_KEYS:
        if key in clean_kwargs and key not in legal:
            value = clean_kwargs.pop(key)
            if key not in out:
                out[key] = value
    out["kwargs"] = clean_kwargs
    return out


def parse_model_reply(text: str, on_drop=None) -> tuple[str, list[dict]]:
    """Parse the model's JSON reply. Returns (reasoning, actions).

    A junk entry (non-dict, or no "action" key) is skipped, not
    a parse failure — one confused entry must not lose the
    tick's valid actions. The skip is not silent, though
    (R3-P2-11): ``on_drop(why)`` fires per dropped entry so the
    caller can journal/log it; without a callback the drop
    leaves no trace, which is how a proposed action used to
    vanish with no rejection reason anywhere."""
    text = text.strip()
    # Tolerate a fenced code block.
    if text.startswith("```"):
        text = text.strip("`").strip()
        if text.lower().startswith("json"):
            text = text[4:].strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        # Tolerate prose around the JSON: take the first {...} block.
        start, end = text.find("{"), text.rfind("}")
        if start < 0 or end <= start:
            raise ValueError(f"model reply is not JSON: {text[:300]}")
        data = json.loads(text[start:end + 1])
    if not isinstance(data, dict):
        raise ValueError(f"model reply is not an object: {text[:300]}")
    reasoning = str(data.get("reasoning", ""))[:500]
    actions = data.get("actions", [])
    if not isinstance(actions, list):
        raise ValueError("model reply 'actions' is not a list")
    clean = []
    for a in actions:
        if not isinstance(a, dict) or "action" not in a:
            if on_drop is not None:
                on_drop(
                    "malformed action entry dropped: "
                    + ("not an object" if not isinstance(a, dict)
                       else "no 'action' key")
                    + f" ({str(a)[:120]})")
            continue
        # Validate the whole action: a non-string name or a
        # non-dict kwargs must fail the parse, never reach the run
        # loop — a list kwargs once reached the query route
        # extraction outside its try and killed the whole run with
        # an AttributeError (2026-11-27, external review C5). A
        # ValueError here is retried in-tick by _model_decide
        # (bounded re-prompt with the parse error); it ends the
        # tick through the model-failure path only when the
        # retries are exhausted.
        if not isinstance(a["action"], str):
            raise ValueError(
                "model reply action name is not a string: "
                f"{str(a['action'])[:200]}")
        kwargs = a.get("kwargs") or {}
        if not isinstance(kwargs, dict):
            raise ValueError(
                "model reply action kwargs is not an object: "
                f"{str(kwargs)[:200]}")
        entry = {"action": a["action"],
                 "kwargs": kwargs,
                 "reason": str(a.get("reason", ""))[:300]}
        # Live-play fields (design §2.1): carried through raw
        # when present; the decider validates them (defaults on
        # bad values). Absent fields stay absent — the driver's
        # exact-equality tests rely on the three-key shape above.
        for _key in ENVELOPE_KEYS:
            if _key in a:
                entry[_key] = a[_key]
        # Envelope keys nested inside kwargs (the qwen shape,
        # 2026-12-11) promote to the envelope / are stripped —
        # see _promote_envelope_keys for the exact rule.
        clean.append(_promote_envelope_keys(entry))
    return reasoning, clean


# ----------------------------------------------------------------------
# Catalog compaction (moved from M1Driver._catalog).
# ----------------------------------------------------------------------

#: The compact catalog must always fit whole: the measured compact
#: size is 42,411 chars at 31 actions / 23 tasks (2026-12-04 —
#: R2-19 added 7 clothing tasks + 3 milling-furniture tasks,
#: R2-14 added drain_flood; R2-20 added make_charcoal + make_ash
#: and trimmed the catalog prose + task notes to 40,439; this
#: track added the dig_to_completion accept_water parameter and
#: the drain_flood snapshot wording, landing at 40,631; the
#: smelt-ore track added ensure_manager_office + task:smelt_ore
#: and the SmeltOre manager-order notes, landing at 42,411 after
#: tightening its own prose — the predicted breach, re-measured
#: rather than trimmed further, since the new prose is the
#: teaching content the model needs to smelt at all), so
#: 43300 (re-measured 2026-12-05, horizontal-surface-dig-vanishing:
#: the tree-trunk warning is teaching the model needs — a dig on a
#: tree trunk vanishes into a chop job — and the compact catalog
#: measured 43,212 after tightening that prose; the cap moves one
#: +100 step rather than trimming the warning to a nub);
#: labor-toggle-catalog-plant re-measured 2026-12-06 at 43,388
#: (PLANT note added, its prose tightened; live 37,433, omitted []);
#: the cap moves 43300 -> 43400.
#: build-farm-plot-plant re-measured 2026-12-06 at 43,516
#: (same PLANT note added to build_farm_plot; live 37,561,
#: omitted []); the note is 123 chars but 128 serialized (the
#: em dash escapes as \u2014 in JSON), so one +100 step to
#: 43,500 still breaches by 16 — the cap moves two +100 steps,
#: 43400 -> 43600.
#: The live catalog (no tasks, no query routes) measures
#: 36,772. The live decider refuses to play on a truncated
#: catalog — see ModelDecider.decide — and the offline
#: completeness test pins the measurement, so a catalog that
#: outgrows the cap fails loudly instead of silently dropping
#: queue_job / set_farm_crop again (info-delivery review L3).
# Re-measured 2026-12-09: the caravan-leg trade feature added seven
# actions (trade_request_trader, trade_move_goods, trade_enter,
# trade_leave, trade_sell, trade_buy, trade_confirm): 47,341 chars,
# cap 47,500. The appoint_noble catalog route then added its note
# (position names, the display rule, the screen read-back): 48,220
# chars, so the cap moves 47,500 -> 48,400 and no action is omitted
# (the completeness tests pin both measurements).
# R2-21 animal handling (2026-12-12) added assign_pasture /
# unassign_pasture / mark_slaughter + milk/shear/slaughter job
# rows: full catalog measures 49,548 / live (tasks, no
# query routes) 48,725
# chars with nothing omitted, so the cap moves 48,400 -> 49,600.
# Shelter-sealing (2026-12-13) added retarget_burrow +
# build_wall + remove_wall: live catalog 50,120 with
# nothing omitted at cap 51,200.
# R2-16 remainder (2026-12-13) added designate_jail (prose
# tightened): full catalog 51,332 / live 50,509, nothing
# omitted, so the cap moves 51,200 -> 51,400.
# R2-21 remainder (2026-12-13) added mark_gelding +
# set_fertilize + make_nest_box/geld_animal/
# make_potash_from_ash + construct_blocks_wood job rows;
# rebased onto r2-16-remainder (designate_jail): full
# catalog 52,694 / live 51,871, nothing omitted; cap
# 51,400 -> 52,800.
# R2-21 remainder2 (2026-12-13) added assign_training +
# assign_cage + unassign_cage + forbid_clutch: full
# catalog 55,042 / live 54,219, nothing omitted; cap
# 52,800 -> 55,200.
# R2-21 remainder3 added make_lye job row: full catalog
# 55,090 / live 54,267, nothing omitted; cap unchanged.
# R2-21 irrigation (2026-12-14) added irrigate + create_zone
# is_pond/water-source notes: full catalog 56,975 / live
# 56,152, nothing omitted; cap 55,200 -> 57,100.
# RR4-7 catalog budget guard (2026-12-14): the cap had been
# raised repeatedly (51,400 -> 52,800 -> 55,200 -> 57,100)
# with no tie to what the catalog costs in the prompt beside
# the snapshot. Measured at 57,100: live catalog 56,152
# chars = 18,717 accountant tokens (assembler.TokenAccountant,
# ~3 chars/token) / 14,038 wire (~4 chars/token) — 62% of the
# snapshot TARGET_TOKENS (30,000) before any snapshot text,
# and system + catalog + a target-size snapshot = 50,352
# accountant tokens against the 60,000 WARNING threshold.
# The budget below ties catalog growth to the snapshot
# ladder generally, so a future cap raise must re-derive
# against it instead of just moving the number:
# - CATALOG_BUDGET_TOKENS: the static catalog, repeated
#   every tick, may cost at most 60% of the snapshot target
#   (the state the model decides on stays the majority of
#   the prompt). The cap itself must fit inside it — the
#   test pins count("x" * CATALOG_MAX_CHARS), so raising the
#   cap past the budget fails without touching this guard.
# - PROMPT_BUDGET_TOKENS: system + catalog + snapshot
#   accountant tokens must stay under the assembler's
#   WARNING threshold; ModelDecider.decide and the decider
#   prompt route refuse (catalog_over_budget) rather than
#   silently sending an over-budget prompt, the same loud
#   failure as an omitted action.
# Safe trims in compact_catalog_text (full /v1/catalog stays
# truthful): harness wait-bound params (timeout/*_timeout,
# on all 57 actions — never a model lever), required:false
# and default:null entries, and ensure_ascii=False (62
# \uXXXX escapes). Full 56,975 -> 50,427 / live 56,152 ->
# 49,609, nothing omitted; cap lowered 57,100 -> 51,000.
# R2-21 work/restraint (2026-12-14) added assign_restraint +
# unassign_restraint + assign_work_animal (prose tightened):
# full 51,734 / live 50,916, nothing omitted. Re-derived
# against the budget, not just moved: cap 51,800 = 17,267
# accountant tokens, inside CATALOG_BUDGET_TOKENS 18,000
# (57.6% of the 30,000 snapshot target); system + catalog +
# target snapshot = ~48,900, inside WARNING 60,000.
# R2-16 remainder4 (2026-12-14) added activate_justice +
# interrogate (prose tightened): full 52,599 / live 51,781,
# nothing omitted. Re-derived: cap 52,700 = 17,567
# accountant tokens, inside 18,000 (58.6% of target);
# system + catalog + target snapshot = ~49,200, inside
# WARNING 60,000.
CATALOG_MAX_CHARS = 52700
CATALOG_BUDGET_TOKENS = TARGET_TOKENS * 3 // 5
PROMPT_BUDGET_TOKENS = WARNING_TOKENS


def prompt_budget_report(catalog_text: str,
                         snapshot_text: str = "",
                         system_text: str | None = None
                         ) -> dict[str, Any]:
    """Token cost of one decider prompt, by part (RR4-7).

    Accountant tokens (assembler.TokenAccountant, ~3
    chars/token, the conservative count the snapshot ladder
    enforces) decide the budgets; wire tokens
    (spatial.estimate_tokens, ~4 chars/token) are reported
    alongside as the measured-cost estimate. ``system_text``
    defaults to the live system prompt. Non-string input is
    a TypeError — a budget computed on a coerced value would
    be a silent lie."""
    if system_text is None:
        system_text = live_system_prompt()
    for label, value in (("catalog_text", catalog_text),
                         ("snapshot_text", snapshot_text),
                         ("system_text", system_text)):
        if not isinstance(value, str):
            raise TypeError(
                f"{label} must be str, got "
                f"{type(value).__name__}")
    parts = {}
    for label, value in (("system", system_text),
                         ("catalog", catalog_text),
                         ("snapshot", snapshot_text)):
        parts[label] = {
            "chars": len(value),
            "accountant_tokens": TokenAccountant.count(value)
            if value else 0,
            "wire_tokens": estimate_tokens(value) if value else 0,
        }
    total_acct = sum(p["accountant_tokens"]
                     for p in parts.values())
    catalog_acct = parts["catalog"]["accountant_tokens"]
    return {
        "parts": parts,
        "total_accountant_tokens": total_acct,
        "total_wire_tokens": sum(p["wire_tokens"]
                                 for p in parts.values()),
        "catalog_budget_tokens": CATALOG_BUDGET_TOKENS,
        "prompt_budget_tokens": PROMPT_BUDGET_TOKENS,
        "snapshot_target_tokens": TARGET_TOKENS,
        "catalog_share_of_snapshot_target": round(
            catalog_acct / TARGET_TOKENS, 4),
        "within_catalog_budget":
            catalog_acct <= CATALOG_BUDGET_TOKENS,
        "within_prompt_budget":
            total_acct <= PROMPT_BUDGET_TOKENS,
    }


def compact_catalog_text(cat: dict[str, Any] | None = None, *,
                         include_tasks: bool = True,
                         include_query_routes: bool = True
                         ) -> tuple[str, list[str]]:
    """The compact catalog text the model receives, plus the list
    of actions omitted for size (empty when the whole catalog
    fits). Compact: drop each action's full 'detail' docstring
    (the 'about' first line + constraints carry the meaning)
    and the RR4-7 safe trims (wait-bound params,
    required:false / default:null).
    Truncation drops whole actions from the end, never mid-string,
    and the result is verified as closed JSON before returning.
    Mutates the passed catalog dict (drops 'detail'), like the
    driver's old inline version; pass a fresh catalog() when the
    original must survive.

    ``include_tasks`` / ``include_query_routes`` scope the
    catalog to the consumer. The M1 driver needs both (the
    composed tasks are its preferred route and queries are its
    detail channel). The LIVE loop runs composed tasks too
    (G6: the validator accepts catalog task:* and the planner
    routes it to daemon.run_task, so a task proposal executes
    or fails with its have/need reason instead of rejecting
    the whole tick to rule — 12 rule rows over decisions
    390-394 and 401-407 before), but it still cannot query, so
    the live decider passes include_tasks=True,
    include_query_routes=False. Dropping the tasks (kept for
    callers that cannot run them) also drops the catalog
    note's "Prefer a composed task" line and the how_to_call
    task paragraph."""
    if cat is None:
        cat = catalog()
    for a in cat.get("actions", []):
        a.pop("detail", None)
        # RR4-7 safe trims (compact rendering only; the full
        # /v1/catalog keeps every param): harness wait-bound
        # params are never a model lever, and required:false /
        # default:null restate the absence the note names.
        params = a.get("params")
        if isinstance(params, dict):
            for pname in list(params):
                if pname == "timeout" or \
                        pname.endswith("_timeout"):
                    del params[pname]
            for param in params.values():
                if isinstance(param, dict):
                    if param.get("required") is False:
                        param.pop("required", None)
                    if param.get("default") is None:
                        param.pop("default", None)
    if not include_tasks:
        cat.pop("tasks", None)
        cat["note"] = (
            "This catalog is built from the harness code itself "
            "(parameter names, types and defaults are the real "
            "ones). If a parameter's legal values are listed in "
            "'constraints', use exactly those. Use the catalog "
            "action directly for every goal — there are no "
            "composed tasks in live play.")
        cat["how_to_call"] = (
            "POST /v1/actions/<name> with a JSON body of the "
            "parameters (the 'client' parameter is not yours — "
            "the harness supplies it). Every action returns "
            "{ok, reason, error_kind, fix, before, after, "
            "took_ms}. A failed action carries 'fix': the "
            "corrective action + what it needs.")
    if not include_query_routes:
        cat.pop("query_routes", None)
    note = cat.get("note")
    if isinstance(note, str):
        cat["note"] = note + (
            " Params without 'required' are optional; "
            "harness wait-bound params (timeout) are not "
            "listed.")
    text = json.dumps(cat, separators=(",", ":"),
                      ensure_ascii=False)
    omitted: list[str] = []
    actions = cat.get("actions", [])
    while actions and len(text) > CATALOG_MAX_CHARS:
        omitted.append(actions.pop()["name"])
        text = json.dumps(cat, separators=(",", ":"),
                          ensure_ascii=False)
    if omitted:
        cat["omitted_actions"] = sorted(omitted)
        # Live play has no query route, so the live omitted-note
        # must not point at /v1/catalog — the listed actions are
        # the whole live catalog.
        cat["omitted_note"] = (
            "These actions were omitted for size; use only the "
            "actions listed above."
            if not include_query_routes else
            "These actions were omitted for size; query "
            "/v1/catalog for their details.")
        text = json.dumps(cat, separators=(",", ":"),
                          ensure_ascii=False)
    # The catalog the model receives must be valid, closed JSON —
    # verify before returning it.
    json.loads(text)
    return text, omitted


# ----------------------------------------------------------------------
# The model call: one attempt, classified, no retries.
# ----------------------------------------------------------------------

#: The decision domains (planner.Journal.DECISION_DOMAINS, kept
#: here so the validator does not import the Journal).
DECISION_DOMAINS = ("threat", "needs", "nobles", "production",
                    "expansion")

#: Domain rank for the decide() sort tiebreak (planner.DOMAIN_RANK,
#: duplicated so this module stays importable without the planner's
#: decide machinery — the two must agree; the sort test pins it).
_DOMAIN_RANK = {"threat": 0, "needs": 1, "production": 2,
                "nobles": 3, "expansion": 4}

#: Priority / domain per action, derived in code when the model
#: omits them — the demand failed, measured live: 30
#: ``model_validation`` events on the S1 flip, every one a model
#: that did not supply priority/domain despite the prompt
#: demanding them. Asking again in different words is not a fix;
#: derivation is deterministic. Each row is the rule engine's own
#: (priority, domain) for that action, censused from
#: planner.decide() + survival.py (2026-12-02): queue_job is
#: (1, needs) x5 / (3, needs) x2 for brew/cook and (4,
#: production) for the rest; build_workshop is (1, needs) x2 /
#: (2, needs) for a Still and (4, production) for the rest;
#: build_farm_plot is (5, expansion); dig_to_completion is
#: (2, needs) since stone-supply;
#: set_farm_crop is (2, needs) (LP-2); designate_gather is
#: (1, needs) x3 / (2, needs) / (3, needs) x2; labor_toggle is
#: (2, needs) x2; set_kitchen_exclusion is (2, needs) /
#: (3, needs) x2; suspend/resume_job are (1-2, needs);
#: build_furniture is (4, production); build_depot is
#: (5, needs); create_stockpile is (5, expansion). Actions the
#: rule engine never emits (chop, traps, levers, manager orders,
#: deconstruct, zones, item-forbid) take the domain their purpose
#: implies at the mid priority — the test pins every ACTIONS
#: name to a row, so a new action without a row fails loudly
#: instead of silently falling back to 3/production. A model
#: that DOES supply a valid priority/domain keeps its own
#: values; derivation only fills what it did not give.
ACTION_DEFAULTS: dict[str, tuple[str, int]] = {
    # queue_job's row is the routine default; the survival
    # jobs (brew/cook) refine to (needs, 2) in
    # _derive_priority_domain below.
    "queue_job": ("production", 3),
    "designate_gather": ("needs", 2),
    # Wood supply (wood-supply): felling is the barrel/bed/
    # door input, needs P2 like designate_gather — at
    # production P4 a model chop deferred behind aged
    # production while barrel making stalled on wood.
    "designate_chop": ("needs", 2),
    # Stone supply (stone-supply): digging is the mason/
    # smelter/forge/wood-furnace/slab input, needs P2 like
    # designate_chop — at expansion P5 a model dig deferred
    # behind aged production while those builds stalled at
    # stone 0 (live decisions 900/901).
    "designate_dig": ("needs", 2),
    "designate_smooth": ("expansion", 5),
    "designate_engrave": ("expansion", 5),
    "dig_to_completion": ("needs", 2),
    "build_workshop": ("production", 4),
    "build_farm_plot": ("expansion", 5),
    # Irrigation precedes the plot build on stone (planner:
    # P2 needs when the staple is urgent, P5 expansion else;
    # the model-omitted default is the expansion row, like
    # the build it enables).
    "irrigate": ("expansion", 5),
    "set_farm_crop": ("needs", 2),
    "set_kitchen_exclusion": ("needs", 3),
    "labor_toggle": ("needs", 2),
    "suspend_job": ("needs", 2),
    "resume_job": ("needs", 2),
    "build_furniture": ("production", 4),
    "build_depot": ("needs", 5),
    "build_trap": ("threat", 3),
    "build_lever": ("threat", 3),
    "pull_lever": ("threat", 3),
    "link_lever": ("threat", 3),
    "manager_order_create": ("production", 4),
    "manager_order_remove": ("production", 4),
    # The manager's office is a production prerequisite (a
    # manager order sits unvalidated without one, live
    # 2026-12-04) — same row as the order it enables.
    "ensure_manager_office": ("production", 4),
    "set_item_forbidden": ("needs", 2),
    "lock_door": ("threat", 2),
    "unlock_door": ("threat", 2),
    "deconstruct_building": ("production", 4),
    "create_stockpile": ("expansion", 5),
    "create_zone": ("expansion", 5),
    # R2-21 animal handling: pasture/slaughter are food
    # survival (grazers starve, slaughter is meat now).
    "assign_pasture": ("needs", 2),
    "unassign_pasture": ("needs", 3),
    "mark_slaughter": ("needs", 2),
    "mark_gelding": ("needs", 3),
    "assign_training": ("needs", 3),
    "assign_cage": ("needs", 3),
    "unassign_cage": ("needs", 3),
    "assign_restraint": ("threat", 3),
    "unassign_restraint": ("needs", 3),
    "assign_work_animal": ("threat", 3),
    "forbid_clutch": ("needs", 3),
    "set_fertilize": ("needs", 3),
    # G1/VG-37: enabling burial is ghost prevention (needs).
    "set_coffin_burial": ("needs", 3),
    # R2-16: designating a jail cell is the presumed-necessary
    # preparation step (needs, like burial); sentencing honour
    # still unproven.
    "designate_jail": ("needs", 3),
    "build_well": ("needs", 2),
    "build_pump": ("needs", 2),
    "operate_pump": ("needs", 2),
    # Caravan leg: trading is an economic errand, so production
    # at the mid priority. trade_confirm is the game-committing
    # step and inherits the same row (the planner's approval
    # gate, not the priority, is its guard).
    "trade_request_trader": ("production", 4),
    "trade_move_goods": ("production", 4),
    "trade_enter": ("production", 4),
    "trade_leave": ("production", 4),
    "trade_sell": ("production", 4),
    "trade_buy": ("production", 4),
    "trade_confirm": ("production", 4),
    # Seating a noble is a management errand at the same priority the
    # planner's broker/manager rules use (rule 3b, P3). The action is
    # key-driven, so it needs a display; the refusal is in the action.
    "appoint_noble": ("needs", 3),
    "activate_justice": ("needs", 2),
    "interrogate": ("needs", 3),
    # R2-15: shelter actions. create_burrow is preparation
    # (mid priority); set_civilian_alert is the emergency
    # switch — the live equivalent of locking a door.
    "create_burrow": ("threat", 3),
    "retarget_burrow": ("threat", 3),
    "build_wall": ("threat", 3),
    "remove_wall": ("threat", 3),
    "set_civilian_alert": ("threat", 2),
    # R2-14: the flood drain is the emergency response to
    # water in the fort — a threat at the door's priority.
    # It is not an act() name (the planner routes it to the
    # daemon's drain task), but it still needs a row: the
    # validator derives priority/domain from this table.
    "drain_flood": ("threat", 2),
}

#: Priority / domain per composed task (G6), same derivation
#: contract as ACTION_DEFAULTS: drink/food tasks are survival
#: (needs, 2) like their queue_job forms, slab tasks are ghost
#: prevention (needs, 3, like set_coffin_burial), the drain is
#: the threat row, the rest routine production. The test pins
#: every daemon.TASK_DEFS name to a row, so a new task without
#: one fails loudly in CI instead of silently taking the
#: neutral default live.
TASK_DEFAULTS: dict[str, tuple[str, int]] = {
    "brew": ("needs", 2),
    "cook": ("needs", 2),
    "stock_drink": ("needs", 2),
    "farm": ("needs", 2),
    "gather": ("needs", 2),
    "drain_flood": ("threat", 2),
    "make_slab": ("needs", 3),
    "engrave_slab": ("needs", 3),
    "smelt_ore": ("production", 3),
    "make_weapon": ("production", 3),
    "make_bed": ("production", 4),
    "make_barrel": ("needs", 2),
    "weave_cloth": ("production", 4),
    "make_shoes": ("production", 4),
    "make_shirt": ("production", 4),
    "make_trousers": ("production", 4),
    "make_gloves": ("production", 4),
    "make_helm": ("production", 4),
    "make_shoes_from_thread": ("production", 4),
    "make_charcoal": ("production", 3),
    "make_ash": ("production", 4),
    "construct_quern": ("production", 4),
    "construct_millstone": ("production", 4),
    "construct_mechanisms": ("production", 4),
}

#: Largest count one composed-task proposal may ask for. The
#: task waits (bounded) for the whole count to finish inside
#: the tick, so an unbounded model count is a tick-length
#: denial of service; 20 is past any single-tick need (the
#: next tick can propose more). A malformed / out-of-range
#: count is dropped with a journal note and the task runs
#: once — never a whole-tick rejection (G6).
TASK_COUNT_MAX = 20


def _known_task(name: Any) -> str | None:
    """The task name for a ``task:<name>`` proposal naming a
    catalog task, else None. The registry is daemon.TASK_DEFS
    (the catalog is built from it, so the two cannot disagree);
    the import is lazy like catalog.describe_task's — daemon is
    heavy and imports this module's consumers."""
    if not isinstance(name, str) or not name.startswith("task:"):
        return None
    task = name[len("task:"):]
    from .daemon import TASK_DEFS
    return task if task in TASK_DEFS else None


def _clean_task_kwargs(task: str, kwargs: dict[str, Any]
                       ) -> tuple[dict[str, Any], list[str]]:
    """One composed task's kwargs, normalised for the runner.

    Returns (clean kwargs, notes). Only ``count`` plus the
    task's catalog TASK_PARAMS survive; anything else (a
    guessed building_id, a reserved wait/_depth, an envelope
    straggler) is dropped with a note, like drain_flood's
    model kwargs — the task picks its own workshop, so a
    model-supplied one is never trusted. A malformed value
    (count not an int in 1..TASK_COUNT_MAX, a blank/non-string
    token, a negative item_subtype) is dropped the same way.
    A MISSING required kwarg (smelt_ore's ore_token) is NOT
    invented or rejected here: the Decision stands and the
    runner fails fast naming it, journaled — rejecting it in
    the validator would send the whole tick to rule fallback,
    which is the G6 failure this path exists to end."""
    legal = {"count"} | set(TASK_PARAMS.get(task, {}))
    clean: dict[str, Any] = {}
    notes: list[str] = []
    for key in sorted(kwargs):
        value = kwargs[key]
        if key not in legal:
            notes.append(
                f"task:{task} ignores kwarg {key}={value!r} — "
                f"legal kwargs: {', '.join(sorted(legal))}")
            continue
        if key == "count":
            if (isinstance(value, int)
                    and not isinstance(value, bool)
                    and 1 <= value <= TASK_COUNT_MAX):
                clean[key] = value
            else:
                notes.append(
                    f"task:{task} count {value!r} invalid "
                    f"(want int 1-{TASK_COUNT_MAX}), runs once")
            continue
        if key == "item_subtype":
            if (isinstance(value, int)
                    and not isinstance(value, bool)
                    and value >= 0):
                clean[key] = value
            else:
                notes.append(
                    f"task:{task} item_subtype {value!r} "
                    f"invalid (want int >= 0), dropped")
            continue
        # Token kwargs (ore_token / product / mat_token): a
        # non-empty string or dropped — the runner cross-checks
        # the pairing and fails naming a mismatch, so no
        # case-folding or guessing happens here.
        if isinstance(value, str) and value.strip():
            clean[key] = value
        else:
            notes.append(
                f"task:{task} {key} {value!r} invalid "
                f"(want a non-empty string), dropped")
    return clean, notes

#: queue_job jobs that are survival (drink/food) rather than
#: routine production — the derivation refines by job, not just
#: by action: brew/cook/make_barrel are (needs, 2), everything
#: else takes the table's (production, 3). make_barrel is the
#: drink chain's barrel link (brew-warn-priority): at
#: production P3 a model barrel order deferred behind aged
#: production on the non-survival budget while the brew it
#: unblocks sat at needs P2. The job names are JOB_SPECS
#: keys, the same values the catalog lists.
_SURVIVAL_JOBS = frozenset({"brew", "cook", "make_barrel"})

#: build_workshop kinds that are survival (a Still is drink
#: supply) rather than routine production — the derivation
#: refines by kind: Still is (needs, 2), the rest take the
#: table's (production, 4).
_SURVIVAL_WORKSHOPS = frozenset({"Still"})


def _derive_priority_domain(name: str, kwargs: dict[str, Any]
                            ) -> tuple[str, int]:
    """The (domain, priority) for one action, from the table
    above, refined by the kwargs the model itself supplied:
    queue_job brew/cook, a manager-order PrepareMeal, and a
    Still build are survival, the rest are routine. An action with no row degrades to the
    old neutral default (production, 3) instead of raising —
    a new action must not kill every model tick until its row
    lands; the test pins every ACTIONS name to a row, so the
    gap fails loudly in CI, not live. A composed task derives
    from TASK_DEFAULTS by its bare task name."""
    if isinstance(name, str) and name.startswith("task:"):
        return TASK_DEFAULTS.get(name[len("task:"):],
                                 ("production", 3))
    row = ACTION_DEFAULTS.get(name)
    if row is None:
        return "production", 3
    domain, priority = row
    if name == "queue_job" and kwargs.get("job") in _SURVIVAL_JOBS:
        return "needs", 2
    if name == "queue_job":
        return "production", 3
    if (name == "manager_order_create"
            and kwargs.get("job_type") == "PrepareMeal"):
        # The cook route (live 2026-12-04): a model PrepareMeal
        # order is survival, like a queue_job brew — not routine
        # production. Any other manager order keeps the table's
        # (production, 4).
        return "needs", 2
    if (name == "build_workshop"
            and kwargs.get("kind") in _SURVIVAL_WORKSHOPS):
        return "needs", 2
    if (name == "create_stockpile"
            and kwargs.get("category")
            in ("food", "wood", "stone")):
        # Food storage is survival (food-buffer-rot): food
        # rots outside a stockpile and never inside one; the
        # expansion-P5 derivation deferred every proposal on
        # the live fort. Wood storage is the same shape
        # (wood-supply): felled logs hauled to one pile feed
        # the barrel chain. Stone storage is the same shape
        # (stone-supply): mined boulders hauled to one pile
        # feed the mason. Other categories stay expansion.
        return "needs", 2
    return domain, priority

#: Dig actions: the site (box, mode, entrance) always comes from
#: the daemon's derived dig site, never from the model.
DIG_ACTIONS = ("dig_to_completion", "designate_dig")

#: Model kwargs that collide with the tick's own act() call
#: (tick passes state=/placement=/from_pos= itself, and act()
#: derives known_jobs from state) — daemon-owned, stripped
#: from every model action, never rejected over. known_jobs
#: is the stale-suspend evidence: a model value would forge the
#: already-gone reclassification, so it is stripped here and
#: dropped again in act().
_DAEMON_KWARGS = ("state", "placement", "from_pos",
                  "known_jobs", "known_unit_jobs")

#: The fallback_reason for a tick the rule engine decided because
#: the decider flag is rule (the model was never attempted). The
#: silent-fallback audit exempts this value: it is a configured
#: rule tick, not a failed model tick.
DECIDER_RULE_REASON = "decider_rule"


def _ints(value: Any, length: int) -> tuple[int, ...] | None:
    """A tuple/list of exactly ``length`` ints (bools are not
    ints), or None. Malformed input fails closed, never raises —
    the same shape as stone_dig._ints, local so _rewrite_dig
    validates every site coordinate through one helper instead
    of repeating the isinstance/len/all block per field."""
    if not isinstance(value, (list, tuple)) or len(value) != length:
        return None
    if any(not isinstance(v, int) or isinstance(v, bool)
           for v in value):
        return None
    return tuple(value)


def _derived_site_label(box: Any) -> str:
    """The derived dig site as the model reads it (M10, error
    surfacing): "(x,y,z)" for a single-tile designation, the
    room range "(x0..x1, y0..y1, z)" for a room box — the same
    shapes assembler._dig renders. A malformed box degrades
    to "the derived site", never a raise."""
    site = _ints(box, 6)
    if site is None:
        return "the derived site"
    if site[0] == site[3] and site[1] == site[4] \
            and site[2] == site[5]:
        return f"({site[0]},{site[1]},{site[2]})"
    return (f"({site[0]}..{site[3]}, {site[1]}..{site[4]}, "
            f"z{site[2]})")


#: (action, id kwarg, required building type or None for
#: "any type, must exist") for the building-id check in
#: _validate. pull_lever's lever and link_lever's lever end
#: must be Traps; the target end of a link must only exist
#: (Door, Floodgate, Hatch, Grate, Bars, Bridge, Support,
#: Cage, GearAssembly, or a trap). lock_door's building must
#: be a Door — a Workshop id on lock_door is the same class
#: of mistake as a Stockpile id on set_farm_crop.
_BUILDING_ID_CHECKS: dict[str, list[tuple[str, str | None]]] = {
    "queue_job": [("building_id", "Workshop")],
    "set_farm_crop": [("building_id", "FarmPlot")],
    "assign_pasture": [("building_id", "Civzone")],
    "assign_cage": [("building_id", "Cage")],
    "assign_restraint": [("building_id", "Chain")],
    "forbid_clutch": [("building_id", "NestBox")],
    "set_fertilize": [("building_id", "FarmPlot")],
    "deconstruct_building": [("building_id", None)],
    "lock_door": [("building_id", "Door")],
    "unlock_door": [("building_id", "Door")],
    "pull_lever": [("lever_id", "Trap")],
    "link_lever": [("lever_id", "Trap"), ("target_id", None)],
}


def _building_by_id(buildings: Any) -> dict[int, dict[str, Any]] \
        | None:
    """id -> building entry from the state's buildings section,
    or None when the section is missing / malformed — the id
    check is then skipped, never a rejection on unreadable
    state. The section is the same collect the snapshot was
    assembled from, so an id the prompt showed is in it."""
    if not isinstance(buildings, dict):
        return None
    lst = buildings.get("list")
    if not isinstance(lst, list):
        return None
    out: dict[int, dict[str, Any]] = {}
    for b in lst:
        if not isinstance(b, dict):
            continue
        bid = b.get("id")
        if isinstance(bid, int) and not isinstance(bid, bool):
            out[bid] = b
    return out


def _bad_building_id(name: str, kwargs: dict[str, Any],
                     buildings: Any) -> str | None:
    """Why a model action's building id is unusable, or None
    when it checks out. The action takes no building id, the
    id does not exist, or the building is the wrong type for
    the action (a FarmPlot id on queue_job, a Stockpile id on
    set_farm_crop — the S1 failure, where #1 is a Stockpile
    and #2-#4 do not exist while the real plot is #10). The
    validator has already normalised the typed id to its bare
    int (typed_ids.validate_kwargs), so the non-int branch is
    a backstop for callers that skip it — the messages name
    the typed form either way, so the model sees bldg_<id>
    everywhere, never a bare number to copy."""
    checks = _BUILDING_ID_CHECKS.get(name)
    if not checks:
        return None
    by_id = _building_by_id(buildings)
    if by_id is None:
        return None
    for key, want in checks:
        bid = kwargs.get(key)
        if (not isinstance(bid, int)
                or isinstance(bid, bool)):
            return (f"{key} {bid!r} is not a typed building "
                    f"id — use a bldg_<id> from the snapshot's "
                    f"Buildings section")
        entry = by_id.get(bid)
        if entry is None:
            return (f"no building bldg_{bid} exists — use an "
                    f"id from the snapshot's Buildings section")
        if want is not None and entry.get("type") != want:
            return (f"building bldg_{bid} is a "
                    f"{entry.get('type') or '?'}, not a {want}")
    return None


def _bad_job_id(name: str, kwargs: dict[str, Any],
                jobs: Any) -> str | None:
    """Why a model action's job id is unusable, or None when
    it checks out. Only suspend_job / resume_job carry a
    job_id, and only an existence check applies (a job has no
    type the action could mismatch). A missing / malformed
    jobs state skips the check, never a rejection on unreadable
    state — the action layer is the backstop, as for
    buildings."""
    if name not in ("suspend_job", "resume_job"):
        return None
    if not isinstance(jobs, dict):
        return None
    lst = jobs.get("list")
    if not isinstance(lst, list):
        return None
    jid = kwargs.get("job_id")
    if not isinstance(jid, int) or isinstance(jid, bool):
        return None
    if not any(isinstance(j, dict) and j.get("id") == jid
               for j in lst):
        return (f"no job job_{jid} exists — use a job id from "
                f"the snapshot's Jobs section")
    return None


class ModelCallError(Exception):
    """One failed model call, classified for the fallback contract
    (design §2.5).

    ``error_class`` is the journal / fallback_reason value
    (``timeout``, ``network``, ``http_500``, ``http_429``,
    ``http_429_concurrent``, ``http_401``, ``http_4xx``,
    ``no_content``, ``parse_failure``, ``all_actions_invalid``,
    ``no_snapshot``, ``catalog_incomplete``, ``decider_error``,
    ``circuit_breaker_open``, ``model_mismatch``). ``breaker`` is
    which contract rule
    applies: ``transport`` (counts toward the 3-strike breaker),
    ``rate_limited`` (FreeInference allowance — switch legs),
    ``auth`` (hard error, no retry), ``model`` (the provider is up
    but the model misbehaved — no breaker).
    """

    def __init__(self, error_class: str, breaker: str,
                 detail: str = "") -> None:
        super().__init__(f"{error_class}: {detail}"[:300])
        self.error_class = error_class
        self.breaker = breaker
        self.detail = detail


class _ParseFailure(ValueError):
    """A model reply that failed to parse, carrying the raw text
    so the caller can re-prompt with it (the parse-retry leg).
    Raised by :meth:`ModelDecider._call_and_parse` only."""

    def __init__(self, exc: ValueError, text: str) -> None:
        super().__init__(str(exc))
        self.parse_exc = exc
        self.text = text


@dataclass(frozen=True)
class _Provider:
    """One leg of the provider chain (design §2.4). Providers are
    dev-only; the harness stays provider-agnostic — the chain is
    data, not a hardcoded client."""
    name: str
    model: str
    base: str
    key_path: Path
    user_agent: str | None
    decider: str  # the journal decider label, e.g. llm:deepseek-v4-flash


#: Primary live-loop provider (FreeInference). Switched
#: 2026-12-02 from qwen3.6-35b to deepseek-v4-flash on Mikey's
#: call (reliability test): FreeInference's own uptime logs show
#: DeepSeek at 99%+ while Qwen was barely 50%, which reframes
#: the day-2 qwen bad period as Qwen-endpoint flakiness, not
#: just the scratch-daemon contention. The qwen day-2 audit is
#: cut short here; the DeepSeek day starts at the switch.
#: Switched 2026-12-03 from deepseek-v4-flash to glm-5.3-flash
#: on Mikey's call: glm is on his key now (GET /v1/models
#: 2026-12-03 lists glm-5.3-flash, qwen3.6-35b,
#: deepseek-v4-flash, bge-m3 — the 2026-11-28 "not on his key"
#: limitation is gone) and its 1.0M-token context window is the
#: reason for the switch. Switched BACK the same day, 2026-12-03
#: ~15:31 PT, on Mikey's call ("if GLM is very slow, switch
#: back"): GLM was consistently ~20x DeepSeek, not a cold start
#: — 9 first-call samples 22.8–64.3 s (median ~42 s) over ~35
#: min, plus a 64 s parse_failure and a 15 s parse_retry timeout
#: at 23:06–23:07 UTC; DeepSeek over the same period ran
#: 1.3–2.9 s per call.
#:
#: Fallback leg switched 2026-12-11 on Mikey's call: Free Pi
#: (deepseek-v4.1-flash-1017) is OUT of the live chain; the
#: fallback became FreeInference qwen4-35b-a3b (context
#: 1,048,576; rates in freeinference.RATES). Do not
#: reintroduce Free Pi here.
#:
#: Roles swapped later the same day (Mikey, 2026-12-11
#: 18:13 PT): qwen4-35b-a3b is now the PRIMARY leg and
#: deepseek-v4-flash the FALLBACK. Basis: ~330 calls/day at
#: ~13k prompt tokens/call prices qwen4 at ~$0.44/day
#: uncached (~$0.23/day with a cached prefix) against
#: deepseek's ~$2.32/day, on the one shared $2/day
#: FreeInference quota — deepseek as primary could exhaust
#: the quota alone, qwen4 cannot. CAVEAT, recorded not
#: fixed: that same arithmetic means a day served by the
#: deepseek fallback leg runs at a ~$2.32/day pace and will
#: likely exhaust the shared quota and quota-suspend before
#: 00:05 UTC. The fix is NOT reintroducing Free Pi.
#: CAVEAT: both legs share the one account quota, so a
#: quota 429 takes out BOTH legs — the fallback is not an
#: independent allowance. ModelDecider handles that
#: honestly: a primary (qwen4) 429 tries the deepseek leg
#: once (the limit may be model-specific), suspends qwen4
#: until 00:05 UTC so ticks start on deepseek, and a 429
#: from both legs suspends model calls until 00:05 UTC
#: (rule ticks journal http_429) instead of burning a
#: doomed call every tick. HANDOVER note for the
#: coordinator: record the swap and the fallback-pace
#: caveat there at merge; this comment is the in-code
#: record until then.
PRIMARY_PROVIDER = _Provider(
    "freeinference", "qwen4-35b-a3b", FREEINFERENCE_BASE,
    API_KEY_PATH,
    USER_AGENT, "llm:qwen4-35b-a3b")
FALLBACK_PROVIDER = _Provider(
    "freeinference", "deepseek-v4-flash", FREEINFERENCE_BASE,
    API_KEY_PATH,
    USER_AGENT, "llm:deepseek-v4-flash")

#: The sampling temperature sent on every decision call, same as
#: both clients (0.2) so live decisions stay comparable with M1.
TEMPERATURE = 0.2


def _proxy_for(host: str) -> tuple[str, int, str | None] | None:
    """The env proxy for one origin host, or None for a direct
    connection. Mirrors urllib's proxy handling
    (``getproxies_environment`` + ``proxy_bypass_environment``),
    so the harness keeps honouring ``https_proxy`` / ``no_proxy``
    exactly as before — only the request itself moves off
    urllib (see :func:`_chat_once`). Returns (proxy host, proxy
    port, ``Proxy-Authorization`` value or None). Only
    ``http://`` proxies are supported: that is what the VM's
    egress is, and an ``https://`` CONNECT proxy cannot be
    spoken by http.client — a different scheme is a network
    error, never a silent direct connection. Raises
    ModelCallError, never a raw parsing exception."""
    proxies = urllib.request.getproxies_environment()
    proxy_url = proxies.get("https")
    if not proxy_url:
        return None
    if urllib.request.proxy_bypass_environment(host):
        return None
    try:
        parsed = urllib.parse.urlsplit(proxy_url)
        proxy_host = parsed.hostname
        proxy_port = parsed.port or 80
    except ValueError as exc:
        raise ModelCallError(
            "network", "transport",
            f"malformed proxy URL: {exc}") from exc
    if parsed.scheme != "http":
        raise ModelCallError(
            "network", "transport",
            f"unsupported proxy scheme {parsed.scheme!r} "
            f"for {host}")
    if not proxy_host:
        raise ModelCallError(
            "network", "transport",
            f"proxy URL has no host: {proxy_url!r}")
    auth: str | None = None
    if parsed.username is not None:
        user = urllib.parse.unquote(parsed.username)
        password = urllib.parse.unquote(parsed.password or "")
        auth = "Basic " + base64.b64encode(
            f"{user}:{password}".encode()).decode()
    return proxy_host, proxy_port, auth


def _chat_once(provider: _Provider, messages: list[dict],
               timeout: float) -> tuple[str, str | None]:
    """One chat completion against one provider: a single HTTP
    attempt, no retries, no backoff. The credential file is read
    fresh on every call, so a key rotation picks up without a
    daemon restart (design §2.5, 401 row). Returns (content,
    response id): the id is the provider-log key — the next
    provider-log anomaly matches an exact local call by id
    instead of by duration (the 2026-12-02 runaway had to be
    matched by duration because the client discarded it) — or
    None when the API omits it. The body carries
    ``max_tokens`` (:data:`freepi.MAX_COMPLETION_TOKENS`): the
    runaway guard. Raises ModelCallError, classified — never a
    raw transport exception, never a retry.

    The request goes through :mod:`http.client` directly, NOT
    :mod:`urllib.request`: urllib unconditionally adds
    ``Connection: close`` to every request (stdlib, "we don't
    support persistent connections yet"), and Cloudflare
    honours it by closing the TCP connection after the
    response — the close races the chunked body read and lands
    mid-body as ``IncompleteRead`` (2026-12-03: 27% of live
    FreeInference calls failed this way, 57% in the last hour;
    direct probes the same day: urllib failed all 5 long-body
    attempts with a known outcome, while curl and raw
    http.client succeeded 9 of 9 over the same egress proxy,
    same endpoint, same prompt).
    http.client sends no ``Connection`` header, the server
    answers keep-alive, and the chunked terminator ends the
    read. The proxy handling is urllib's own env logic (see
    :func:`_proxy_for`), so ``https_proxy`` / ``no_proxy``
    keep working; only the request construction changed."""
    try:
        token = provider.key_path.read_text().strip()
    except OSError as exc:
        raise ModelCallError(
            "http_401", "auth",
            f"credential file unreadable: {provider.key_path}: {exc}"
            ) from exc
    if not token:
        raise ModelCallError(
            "http_401", "auth",
            f"credential file is empty: {provider.key_path}")
    body = {"model": provider.model, "messages": messages,
            "temperature": TEMPERATURE,
            "max_tokens": MAX_COMPLETION_TOKENS}
    data = json.dumps(body).encode()
    base = urllib.parse.urlsplit(provider.base)
    host = base.hostname or ""
    port = base.port or 443
    if not host:
        raise ModelCallError(
            "network", "transport",
            f"provider base has no host: {provider.base!r}")
    proxy = _proxy_for(host)
    context = ssl.create_default_context()
    try:
        # NOTE: the timeout is per-read, not a total deadline —
        # steady token streaming defeats it (a live call
        # streamed 251,400 tokens over 1501 s under a 20 s
        # timeout, 2026-12-02). max_tokens in the body above is
        # the bound that makes a streaming runaway impossible;
        # the timeout only bounds a stalled read. Do not rely on
        # the timeout alone, and do not add a threaded
        # hard-deadline read unless a provider is verified to
        # ignore max_tokens (FreeInference honours it — probe
        # 2026-12-02: max_tokens=10 truncates with
        # finish_reason "length").
        if proxy is None:
            conn = http.client.HTTPSConnection(
                host, port, timeout=timeout, context=context)
        else:
            proxy_host, proxy_port, proxy_auth = proxy
            conn = http.client.HTTPSConnection(
                proxy_host, proxy_port, timeout=timeout,
                context=context)
            tunnel_headers: dict[str, str] = {}
            if proxy_auth is not None:
                tunnel_headers["Proxy-Authorization"] = proxy_auth
            conn.set_tunnel(host, port, headers=tunnel_headers)
        try:
            # putrequest adds Host + Accept-Encoding: identity;
            # no Connection header is sent (see the docstring).
            conn.putrequest("POST", "/v1/chat/completions")
            conn.putheader("content-type", "application/json")
            conn.putheader("authorization", f"Bearer {token}")
            if provider.user_agent:
                conn.putheader("user-agent", provider.user_agent)
            conn.putheader("content-length", str(len(data)))
            conn.endheaders(data)
            resp = conn.getresponse()
            raw = resp.read()
            status = resp.status
        finally:
            conn.close()
    except TimeoutError as exc:
        raise ModelCallError("timeout", "transport",
                             str(exc)[:200]) from exc
    except http.client.HTTPException as exc:
        # Dropped connection mid-response (IncompleteRead,
        # RemoteDisconnected): resp.read() raises these, never
        # wrapped in URLError.
        raise ModelCallError("network", "transport",
                             str(exc)[:200]) from exc
    except OSError as exc:
        # Connect / DNS / TLS failures (urllib used to wrap
        # these in URLError; http.client raises them bare).
        # TimeoutError is an OSError subclass but is caught by
        # the clause above, so this is a genuine network error.
        raise ModelCallError("network", "transport",
                             str(exc)[:200]) from exc
    if status != 200:
        detail = raw.decode(errors="replace")[:300]
        if status == 401:
            raise ModelCallError("http_401", "auth", detail)
        if status == 429:
            if "concurrent" in detail.lower():
                raise ModelCallError(
                    "http_429_concurrent", "transport",
                    detail)
            # Both live legs are FreeInference (2026-12-11), so
            # a non-concurrent 429 is the account/model
            # allowance: rate_limited, the leg-switch signal.
            raise ModelCallError("http_429", "rate_limited",
                                 detail)
        if status in (500, 502, 503, 504):
            raise ModelCallError(f"http_{status}", "transport",
                                 detail)
        raise ModelCallError(f"http_{status}", "model",
                             detail)
    try:
        payload = json.loads(raw.decode())
    except (ValueError, UnicodeDecodeError) as exc:
        raise ModelCallError("no_content", "model",
                             f"reply is not JSON: {exc}") from exc
    # No wrong-model-serve check here: that guard was Free
    # Pi-only (2026-12-06: Free Pi serving
    # deepseek-v4-flash-0731 for deepseek-v4.1-flash-1017), and
    # Free Pi left the live chain 2026-12-11. The FreeInference
    # legs' served-id shape is unverified, so a served id is
    # never failed on a mismatch here; freepi's own client
    # keeps its mismatch guard for the M1/eval paths.
    choices = payload.get("choices") \
        if isinstance(payload, dict) else None
    if not isinstance(choices, list) or not choices:
        raise ModelCallError("no_content", "model",
                             f"no choices in {str(payload)[:200]}")
    first = choices[0]
    content = (first.get("message") or {}).get("content") \
        if isinstance(first, dict) else None
    if not isinstance(content, str):
        raise ModelCallError("no_content", "model",
                             "reply has no text content")
    response_id = payload.get("id") \
        if isinstance(payload, dict) else None
    return content, response_id if isinstance(response_id, str) \
        else None


@dataclass
class ModelAttempt:
    """The outcome of one decide() call. ``decisions`` is None
    when the tick falls back to the rule engine; then
    ``decider`` is ``rule`` and ``fallback_reason`` names the
    model-failure error class. When the model (or HAL)
    decided, ``fallback_reason`` is None (an LLM or HAL row
    with a fallback reason is a data bug, like a rule row
    without one)."""
    decisions: list[Decision] | None
    decider: str
    fallback_reason: str | None
    provider: str | None = None
    model: str | None = None


def synthesize_text(prompt: str,
                    timeout: float = 60.0) -> tuple[str, str]:
    """One model call for reflection synthesis (RR4-3).

    The reflection thread's transport: primary provider, one
    fallback attempt on a non-auth failure, single-attempt
    HTTP each (:func:`_chat_once`, runaway max_tokens guard
    included). Auth failure is hard (no second leg -- same
    credential). Returns (reply text, model label); raises
    ModelCallError on failure, which reflection turns into
    the deterministic fallback with the error named. Never
    called on the planner tick."""
    if not isinstance(prompt, str) or not prompt.strip():
        raise ModelCallError("parse_failure", "model",
                             "empty synthesis prompt")
    messages = [{"role": "user", "content": prompt}]
    try:
        text, _rid = _chat_once(PRIMARY_PROVIDER, messages,
                                timeout)
        return text, PRIMARY_PROVIDER.decider
    except ModelCallError as exc:
        if exc.breaker == "auth":
            raise
        text, _rid = _chat_once(FALLBACK_PROVIDER, messages,
                                timeout)
        return text, FALLBACK_PROVIDER.decider


class ModelDecider:
    """The live-loop model decider (design §2.1 + §2.5).

    Owns the provider chain, the per-tick budget, the parse
    retry, and the circuit breaker. Stateless per tick except
    for the breaker / provider-switch / misbehaviour counters,
    which are the contract's memory. The daemon constructs one
    (when ``DaemonConfig.decider`` is ``llm``) and the Planner
    calls :meth:`decide` once per tick with the tick's
    already-assembled snapshot text — the decider never
    re-assembles or re-fetches.

    ``transport`` is the single-attempt chat callable
    ``(provider, messages, timeout) -> (str, str | None)`` —
    (reply text, response id); the default is :func:`_chat_once`.
    Tests inject a fake — offline tests never make a real model
    call. ``clock`` / ``utcnow`` are the same seam for the
    breaker / provider-switch timing.
    """

    #: --- The runaway guard (2026-12-02): one block, every
    #: number the guard needs. A live S1 decider call streamed
    #: 251,400 output tokens over 1501 s because nothing
    #: bounded the generation — urlopen's timeout is per-read,
    #: so steady streaming defeats it, and the budget below is
    #: only consulted between calls. The bound is the output
    #: cap, not the timeout:
    #:
    #: * ``MAX_COMPLETION_TOKENS`` (imported from freepi, where
    #:   it is defined once for both standalone clients and
    #:   this decider — decision_llm imports freepi, so the
    #:   definition cannot live here without a cycle): 8192
    #:   output tokens — a reasoning trace of ~7000 plus a
    #:   ~1000-token reply reserve, thinking ON. A trace longer
    #:   than ~7000 eats the reply (finish_reason "length",
    #:   truncated JSON) -> parse_failure -> capped retry ->
    #:   rule fallback for one tick. That is the intended
    #:   fail-safe, not a bug.
    #: * ``TOTAL_BUDGET_S`` / ``FIRST_CALL_TIMEOUT_S`` /
    #:   ``PARSE_RETRY_TIMEOUT_S`` below: 90 / 75 / 15 s.
    #:   Worst case at the cap is ~71 s at the conservative
    #:   115 tok/s, so 75 s covers a full-cap generation with
    #:   TTFT / prefill margin; the 15 s retry shares the 90 s
    #:   budget. Do not lower the first-call timeout below
    #:   the cap's worst case, or a legitimately long reasoning
    #:   call times out after the server already did the work.
    #:   No threaded hard-deadline read: FreeInference was
    #:   verified live to honour max_tokens (2026-12-02 probe,
    #:   max_tokens=10 truncates with finish_reason "length").
    #:   If it ever stops honouring it, that is when a hard
    #:   deadline earns its complexity — not before.
    #:   The cap reaches both call paths: this decider's
    #:   :func:`_chat_once` and the standalone clients'
    #:   ``chat_full`` (freepi / freeinference, which the M1
    #:   driver and diary use) — same constant, same value, on
    #:   the qwen4 primary leg and the deepseek fallback
    #:   leg alike.
    #:
    #: Total budget per tick (design §2.5, raised from 30 on
    #: 2026-12-02 by the runaway guard): the whole attempt,
    #: first call + parse retry, must fit inside it. The old
    #: 30 s was raised from 15/10/5 on 2026-12-02 so a
    #: reasoning model (~20 s/call) fits instead of timing out
    #: every tick; the guard raises it again because a
    #: full-cap call legitimately takes ~71 s. The fallback
    #: contract itself is untouched: one parse retry, no
    #: transport retries, breaker / 429 / 401 as §2.5. A
    #: healthy qwen tick costs nothing extra (calls return in
    #: ~3 s); a timed-out tick now costs at most 75 s before
    #: the rule fallback.
    TOTAL_BUDGET_S = 90.0
    #: First-call timeout: a full-cap generation (~71 s at the
    #: conservative 115 tok/s) plus TTFT / prefill margin.
    FIRST_CALL_TIMEOUT_S = 75.0
    #: Parse-retry timeout, sharing the total budget.
    PARSE_RETRY_TIMEOUT_S = 15.0
    #: Consecutive transport failures that open the breaker.
    TRANSPORT_BREAKER_STRIKES = 3
    #: How long the breaker holds the model off (then one probe).
    TRANSPORT_BREAKER_S = 600.0
    #: Consecutive parse/all-invalid ticks that journal
    #: model_misbehaving.
    MISBEHAVE_STRIKES = 5
    #: Minimum remaining budget worth spending on a provider
    #: switch inside the same attempt (below this, fall back).
    MIN_SWITCH_REMAINING_S = 2.0

    def __init__(
            self, journal: Any = None, *,
            transport: Callable[
                [_Provider, list[dict], float],
                tuple[str, str | None]] | None = None,
            clock: Callable[[], float] | None = None,
            utcnow: Callable[[], datetime] | None = None,
            catalog_text: str | None = None,
            catalog_omitted: list[str] | None = None) -> None:
        self.journal = journal
        self._transport = transport or _chat_once
        self._clock = clock or time.monotonic
        self._utcnow = utcnow or (lambda: datetime.now(timezone.utc))
        self._catalog_text = catalog_text
        self._catalog_omitted = catalog_omitted
        self._transport_failures = 0
        self._breaker_until: float | None = None
        self._primary_suspended_until: datetime | None = None
        self._quota_suspended_until: datetime | None = None
        self._misbehave_strikes = 0

    # -- prompt ------------------------------------------------------

    def _catalog(self) -> tuple[str, list[str]]:
        """The compact catalog text + omitted list, built once
        and cached (the catalog is static per code version).
        Live-scoped (G6): composed tasks included (the live
        loop runs them via the task runner), no query routes
        (no query feedback in live play). The M1 driver builds
        its own catalog from compact_catalog_text() with the
        defaults, so its task:* / query routes are untouched."""
        if self._catalog_text is None:
            text, omitted = compact_catalog_text(
                include_tasks=True, include_query_routes=False)
            self._catalog_text = text
            self._catalog_omitted = omitted
        return self._catalog_text, self._catalog_omitted or []

    def _prompt(self, catalog_text: str,
                snapshot_text: str, tick: Any) -> list[dict]:
        """[system, user] for one tick: the live system prompt,
        the full catalog, the tick's snapshot text."""
        tick_note = (f" (game tick {tick})"
                     if isinstance(tick, int) else "")
        return [
            {"role": "system", "content": live_system_prompt()},
            {"role": "user",
             "content": (
                 f"--- ACTION CATALOG ---\n{catalog_text}\n\n"
                 f"--- OBSERVATION{tick_note} ---\n{snapshot_text}")},
        ]

    # -- provider chain ----------------------------------------------

    def _refresh_suspensions(self) -> None:
        """Clear any suspension whose 00:05 UTC re-probe time
        has arrived (the allowance renews 00:00 UTC)."""
        now = self._utcnow()
        if (self._primary_suspended_until is not None
                and now >= self._primary_suspended_until):
            self._primary_suspended_until = None
        if (self._quota_suspended_until is not None
                and now >= self._quota_suspended_until):
            self._quota_suspended_until = None

    def _primary_provider(self) -> _Provider:
        """The leg to start a tick on: qwen4-35b-a3b unless
        a 429 suspended it for the day, then deepseek-v4-flash.
        Both legs are FreeInference on the one account quota
        (see PRIMARY_PROVIDER); when both legs have 429'd the
        quota suspension short-circuits decide() before this
        is consulted for a call."""
        self._refresh_suspensions()
        if self._primary_suspended_until is not None:
            return FALLBACK_PROVIDER
        return PRIMARY_PROVIDER

    def _next_reprobe_utc(self) -> datetime:
        """The next 00:05 UTC (allowance renews 00:00 UTC)."""
        now = self._utcnow()
        target = now.replace(hour=0, minute=5, second=0,
                             microsecond=0)
        if target <= now:
            target += timedelta(days=1)
        return target

    def _suspend_primary(self) -> None:
        """429 on the primary (qwen4) leg: start ticks on the
        deepseek fallback leg for the rest of the day;
        re-probe qwen4 at 00:05 UTC. A fallback-serving day
        runs at deepseek's ~$2.32/day pace against the shared
        $2/day quota, so it will likely quota-suspend before
        then — recorded at PRIMARY_PROVIDER, not fixed here."""
        self._primary_suspended_until = self._next_reprobe_utc()

    def _suspend_quota(self) -> None:
        """429 from both legs: the shared account quota is
        spent. Suspend model calls entirely until 00:05 UTC —
        rule ticks journal http_429 without burning a doomed
        call every tick."""
        target = self._next_reprobe_utc()
        self._primary_suspended_until = target
        self._quota_suspended_until = target

    # -- one provider attempt ----------------------------------------

    def _record_timing(self, provider: _Provider, kind: str,
                       leg: str, started: float,
                       started_at: datetime, outcome: str,
                       timeout: float, tick: Any,
                       response_id: str | None = None) -> None:
        """Record one timed model call: a daemon log line and a
        ``model_call_timing`` journal event (JSON detail, so a
        p90 over durations can be computed from the journal
        later). ``response_id`` is the provider's response id
        for the call (None when the call never got one): the
        provider-log key, so the next provider-log anomaly
        matches an exact local call by id instead of by
        duration. Timing never raises — a failed call still
        records its timing, and a journal failure never kills
        the tick."""
        try:
            ended = self._clock()
            duration_ms = max(
                0, int(round((ended - started) * 1000)))
            detail = json.dumps({
                "provider": provider.name,
                "model": provider.model,
                "kind": kind,
                "leg": leg,
                "started_at": started_at.isoformat(),
                "ended_at": self._utcnow().isoformat(),
                "duration_ms": duration_ms,
                "timeout_s": timeout,
                "outcome": outcome,
                "response_id": response_id,
            }, sort_keys=True)
            print(f"dfh model_call_timing: {detail}", flush=True)
            self._log_event("model_call_timing", detail, tick)
        except Exception:  # noqa: BLE001 - timing never raises
            pass

    def _call_and_parse(
            self, provider: _Provider, messages: list[dict],
            timeout: float, kind: str, leg: str,
            tick: Any) -> tuple[tuple[str, list[dict]], str]:
        """One timed transport call plus its parse: returns
        ((reasoning, actions), raw text). Records a timing event
        for the call whatever happens — outcome ``ok`` when the
        reply parsed, the :class:`ModelCallError` error class
        when the transport failed, ``parse_failure`` when the
        reply did not parse. Transport failures propagate as
        ModelCallError; parse failures as _ParseFailure."""
        started = self._clock()
        started_at = self._utcnow()
        outcome = "ok"
        response_id: str | None = None
        try:
            try:
                text, response_id = self._transport(
                    provider, messages, timeout)
            except ModelCallError as exc:
                outcome = exc.error_class
                raise
            except Exception as exc:
                # Out of contract (the real transport only
                # raises ModelCallError): still record the call
                # truthfully, then let it propagate as before.
                outcome = f"error:{type(exc).__name__}"
                raise
            try:
                # Junk entries the parser skips are journaled as
                # rejections (R3-P2-11), same event + feedback
                # line as a validator rejection — never a silent
                # drop. "<malformed>" is the action name the
                # assembler's "{action}: {why}" parse renders.
                parsed = parse_model_reply(
                    text,
                    on_drop=lambda why: self._reject(
                        "<malformed>", why, tick))
            except ValueError as exc:
                outcome = "parse_failure"
                raise _ParseFailure(exc, text) from exc
            return parsed, text
        finally:
            self._record_timing(provider, kind, leg, started,
                                started_at, outcome, timeout,
                                tick, response_id)

    def _attempt(self, provider: _Provider, messages: list[dict],
                 deadline: float, tick: Any = None,
                 leg: str = "primary"
                 ) -> tuple[str, list[dict]]:
        """One provider attempt: first call + at most one parse
        retry (only on a malformed reply), sharing the deadline.
        Returns (reasoning, parsed actions). Raises
        ModelCallError on any failure — transport, auth, or a
        second parse failure. ``leg`` is ``primary`` for the
        first provider in the chain and ``fallback`` for the
        provider-switch leg, so each leg's calls are timed under
        their own kind (``first`` / ``parse_retry`` on the
        primary leg, ``fallback`` / ``fallback_parse_retry``
        on the switch leg)."""
        now = self._clock()
        first_timeout = min(self.FIRST_CALL_TIMEOUT_S,
                            max(0.5, deadline - now))
        first_kind = "first" if leg == "primary" else "fallback"
        retry_kind = ("parse_retry" if leg == "primary"
                      else "fallback_parse_retry")
        try:
            parsed, text = self._call_and_parse(
                provider, messages, first_timeout, first_kind,
                leg, tick)
            return parsed
        except _ParseFailure as exc:
            remaining = deadline - self._clock()
            if remaining <= 0.5:
                raise ModelCallError("parse_failure", "model",
                                     str(exc.parse_exc)[:200]
                                     ) from exc
            retry_timeout = min(self.PARSE_RETRY_TIMEOUT_S, remaining)
            retry_messages = messages + [
                {"role": "assistant", "content": exc.text},
                {"role": "user",
                 "content": _PARSE_RETRY_PROMPT.format(
                     error=str(exc.parse_exc)[:300])},
            ]
            try:
                parsed, _text2 = self._call_and_parse(
                    provider, retry_messages, retry_timeout,
                    retry_kind, leg, tick)
                return parsed
            except _ParseFailure as exc2:
                raise ModelCallError("parse_failure", "model",
                                     str(exc2.parse_exc)[:200]
                                     ) from exc2

    # -- failure bookkeeping -----------------------------------------

    def _fail(self, exc: ModelCallError,
              tick: Any, count: bool = True) -> ModelAttempt:
        """Record one failed attempt (journal + counters) and
        return the rule-fallback attempt. ``count`` is False for
        a breaker-open tick: the model was never called, so the
        tick journals its model_failure (the audit needs one per
        rule tick) but touches no counter and extends nothing."""
        now = self._clock()
        if not count:
            self._log_event("model_failure",
                            f"{exc.error_class}: {exc.detail}"[:300],
                            tick)
            return ModelAttempt(decisions=None, decider="rule",
                                fallback_reason=exc.error_class)
        if (self._breaker_until is not None
                and now >= self._breaker_until
                and exc.breaker != "transport"):
            # A probe call that reached the provider (and failed
            # on the model, not the transport): the provider is
            # up, so the transport breaker closes.
            self._breaker_until = None
        if exc.breaker == "transport":
            self._misbehave_strikes = 0
            if (self._breaker_until is not None
                    and now >= self._breaker_until):
                # Probe call failed: re-open for another 10 min.
                self._breaker_until = now + self.TRANSPORT_BREAKER_S
                self._transport_failures = 0
            else:
                self._transport_failures += 1
                if (self._transport_failures
                        >= self.TRANSPORT_BREAKER_STRIKES):
                    self._breaker_until = (
                        now + self.TRANSPORT_BREAKER_S)
                    self._transport_failures = 0
        elif exc.breaker == "auth":
            # Hard error: journal it, surface it, do not retry.
            # No breaker, no provider switch — the next tick
            # re-reads the credential file, so a rotation picks
            # up without a daemon restart.
            print(f"dfh model decider: auth failure: {exc.detail}",
                  flush=True)
        elif exc.error_class in ("parse_failure",
                                 "all_actions_invalid"):
            self._transport_failures = 0
            self._misbehave_strikes += 1
            if self._misbehave_strikes >= self.MISBEHAVE_STRIKES:
                self._log_event(
                    "model_misbehaving",
                    f"{self._misbehave_strikes} consecutive "
                    f"misbehaving model ticks "
                    f"(last: {exc.error_class})",
                    tick)
                self._misbehave_strikes = 0
        else:
            self._transport_failures = 0
            self._misbehave_strikes = 0
        self._log_event("model_failure",
                        f"{exc.error_class}: {exc.detail}"[:300],
                        tick)
        return ModelAttempt(decisions=None, decider="rule",
                            fallback_reason=exc.error_class)

    def _log_event(self, kind: str, detail: str,
                   tick: Any) -> None:
        if self.journal is None:
            return
        try:
            self.journal.log_event(kind, detail, tick=tick)
        except Exception:  # noqa: BLE001 - journaling never kills
            pass

    # -- validation ----------------------------------------------------

    def _reject(self, name: str, why: str, tick: Any) -> None:
        """One dropped model action: a model_action_rejected
        journal event, never a silent drop."""
        self._log_event("model_action_rejected",
                        f"{name}: {why}"[:300], tick)

    def _note(self, detail: str, tick: Any) -> None:
        """One defaulted model field (priority / domain): a
        model_validation journal event, so the default is visible
        instead of silently applied."""
        self._log_event("model_validation", detail[:300], tick)

    def _rewrite_dig(self, name: str, kwargs: dict[str, Any],
                     dig_site: dict[str, Any] | None,
                     buildings: Any) -> tuple[dict[str, Any] | None,
                                              str]:
        """The dig site from the daemon's derived dig site, never
        from the model. Returns (kwargs, "") or (None, why) when
        the dig cannot run: no site, a malformed site, or a deep
        site with no known deep_stage.

        Deep sites (G5) map deep_stage to the stage-appropriate
        designation, mirroring stone_dig.deep_dig_plan's boxes
        exactly — the stage machine still owns the stage (the
        daemon derives deep_stage fresh every tick from the tile
        classes at deep_xy), the model only digs the designation
        the stage calls for: deep_stairs -> down-stair at deep_xy
        room_z, deep_upstairs -> up-stair at deep_xy room_z - 1,
        deep_room -> dig the deep_room box. An unknown or missing
        deep_stage holds (like the stage machine's unreadable-
        column hold), never a blind advance."""
        # One mapping, shared with the HTTP action route, so the
        # snapshot's "propose designate_dig with no box" sentence
        # resolves to the same designation everywhere.
        from .digging import designation_for_site
        box, mode, why = designation_for_site(dig_site)
        if box is None:
            return None, why
        stairs = _ints(dig_site.get("stairs"), 3)
        if stairs is None:
            return None, "derived dig site has no stairs"
        out = dict(kwargs)
        out["box"] = box
        out["mode"] = mode
        # The site metadata rides only on the actions that accept
        # it: dig_to_completion takes surface_z / entrance /
        # buildings, designate_dig takes only box + mode — stuffing
        # the extras onto it would fail the validator's own
        # unknown-parameter check below.
        params = inspect.signature(ACTIONS[name]).parameters
        if "surface_z" in params:
            out["surface_z"] = dig_site.get("surface_z")
        # The planned entrance is the stair (x, y): the dig joins
        # it from below / digs through it, never a new hole to
        # open sky (§7.2). The model's entrance, if any, is
        # dropped here — act() would pop it anyway, but the
        # decider is the gate, not the action layer.
        if "entrance" in params:
            out["entrance"] = [stairs[0], stairs[1]]
        out.pop("allow_cavern", None)
        out.pop("allow_new_entrance", None)
        if buildings is not None and "buildings" in params:
            out["buildings"] = buildings
        return out, ""

    def _validate(self, parsed: list[dict], tick: Any,
                  dig_site: dict[str, Any] | None,
                  buildings: Any,
                  jobs: Any = None) -> list[Decision]:
        """Parsed model actions into Decision objects. A
        catalog composed task (task:brew) validates like
        drain_flood: it is not an act() name, its kwargs are
        normalised by _clean_task_kwargs, and the planner
        routes it to the daemon's task runner — it executes or
        fails with the runner's have/need reason, never a
        whole-tick rule fallback for the proposal itself (G6).
        Unknown actions, unknown / missing kwargs, dig actions with no
        site, and building ids that do not exist (or are the
        wrong type for the action) are dropped with a
        model_action_rejected event; priority / domain are
        kept when valid and derived in code when absent
        (ACTION_DEFAULTS), goal_key is derived when absent.
        The live execute loop calls act() directly, so a bad
        action name or kwarg here would kill the tick — the
        validator is the gate that keeps untrusted model output
        out of act(). Sorted like decide(): (priority, domain)."""
        decisions: list[Decision] = []
        for raw in parsed:
            # Envelope keys nested in kwargs promote/strip here
            # too: parse_model_reply already did it for model
            # replies, but the external decider's inbox actions
            # reach _validate without parsing, and they must not
            # fail the unknown-parameter check for the same
            # nesting. Idempotent — a parsed action is unchanged.
            raw = _promote_envelope_keys(raw)
            name = raw["action"]
            kwargs = dict(raw.get("kwargs") or {})
            reason = raw.get("reason", "") or ""
            task_name = _known_task(name)
            if task_name is not None:
                # G6: a catalog composed task is runnable in
                # the live loop (planner -> daemon.run_task).
                # Kwargs normalise (unknown/malformed dropped
                # with a note, never a rejection); a missing
                # required kwarg reaches the runner, which
                # fails fast naming it. The rest of validation
                # below (priority/domain/goal_key derivation)
                # applies unchanged; the act()-only checks
                # (params, typed ids, building/job ids) are
                # skipped via the params={} path below.
                kwargs, _notes = _clean_task_kwargs(
                    task_name, kwargs)
                for _note_text in _notes:
                    self._note(_note_text, tick)
            elif name == "drain_flood":
                # The flood drain IS runnable in the live loop:
                # the planner routes it to the daemon's drain
                # task (the cached detection + planned channel).
                # It is not an act() name, so it skips the
                # ACTIONS check — and it takes no model
                # coordinates: any model-supplied kwargs are
                # dropped, never trusted (the drain runs on the
                # daemon's detected flood, and a refused drain
                # fails loud with the plan's reason). The rest
                # of the validation below still applies
                # (priority/domain derive from its
                # ACTION_DEFAULTS row).
                if kwargs:
                    self._note(
                        f"drain_flood ignores model kwargs "
                        f"{kwargs!r} — the drain runs on the "
                        f"daemon's detected flood, never on "
                        f"model coordinates",
                        tick)
                    kwargs = {}
            elif name not in ACTIONS:
                if name == "query":
                    why = ("query actions are not available in "
                           "live play")
                elif (isinstance(name, str)
                        and name.startswith("task:")):
                    why = (f"unknown composed task {name!r} — "
                           f"use a task from the catalog tasks "
                           f"list")
                else:
                    why = "unknown action"
                self._reject(name, why, tick)
                continue
            # Daemon-owned kwargs collide with tick's own act()
            # call (state=/placement=/from_pos=) — strip them.
            for key in _DAEMON_KWARGS:
                kwargs.pop(key, None)
            if name in DIG_ACTIONS:
                rewritten, why = self._rewrite_dig(
                    name, kwargs, dig_site, buildings)
                if rewritten is None:
                    self._reject(name, why, tick)
                    continue
                # M10 (error surfacing): _rewrite_dig replaces
                # the model's box/mode with the derived site —
                # silently, so the model's reason can describe
                # work that never happened (decision 416
                # precedent). When the model actually proposed
                # a box or mode and it was replaced by something
                # different, journal it: the next snapshot's Dig
                # section names the derived site. Proposing no
                # box/mode is the instructed form (the harness
                # fills it in), and proposing the derived site
                # itself is not a rewrite — neither logs.
                _model_box = kwargs.get("box")
                _model_mode = kwargs.get("mode")
                if (_model_box is not None
                        or _model_mode is not None):
                    _box_diff = False
                    if _model_box is not None:
                        _box = (list(_model_box)
                                if isinstance(
                                    _model_box, (list, tuple))
                                else _model_box)
                        _box_diff = _box != rewritten["box"]
                    _mode_diff = (
                        _model_mode is not None
                        and _model_mode != rewritten["mode"])
                    if _box_diff or _mode_diff:
                        self._log_event(
                            "dig_rewritten",
                            (f"{name} re-sited to "
                             f"{_derived_site_label(rewritten['box'])} "
                             f"({rewritten['mode']})")[:300],
                            tick)
                kwargs = rewritten
            else:
                # The entrance / buildings gates belong to dig
                # actions only — a model value on any other
                # action is dropped, never forwarded.
                kwargs.pop("entrance", None)
                kwargs.pop("buildings", None)
            # Kwarg names must be the action's own parameters:
            # an unknown key would raise TypeError inside act()
            # and kill the tick, so it rejects the action here.
            # act() itself pops state/placement/from_pos/
            # entrance/buildings before calling the function,
            # so those are legal keys too. drain_flood and a
            # composed task have no act() signature — their
            # kwargs were already normalised above — so there
            # is nothing to check.
            params = ({} if name == "drain_flood"
                      or task_name is not None else
                      inspect.signature(ACTIONS[name]).parameters)
            legal = {p for p in params if p != "client"} | {
                "state", "placement", "from_pos", "entrance",
                "buildings"}
            if task_name is not None:
                # The cleaned task kwargs are the legal set —
                # _clean_task_kwargs already dropped (with a
                # note) everything outside count + TASK_PARAMS.
                legal |= set(kwargs)
            unknown = sorted(set(kwargs) - legal)
            if unknown:
                self._reject(
                    name,
                    f"unknown parameter(s): {', '.join(unknown)}",
                    tick)
                continue
            required = [p for p, v in params.items()
                        if p != "client" and v.default
                        is inspect.Parameter.empty]
            missing = [p for p in required if p not in kwargs]
            if missing:
                self._reject(
                    name,
                    f"missing required parameter(s): "
                    f"{', '.join(missing)}",
                    tick)
                continue
            # Typed ids (typed_ids): every id kwarg must arrive
            # in its typed form — bldg_<n>, job_<n>, item_<n>,
            # unit_<n>, order_<n> — and is normalised to its
            # bare int here, before the Decision is built. A
            # bare int is rejected (it carries no domain: a
            # building id where a job id belongs would otherwise
            # reach the game), a wrong-domain prefix is rejected
            # naming the expected prefix AND the id actually
            # given ("Expected item_<id>, got bldg_19"), so the
            # model can fix the reply next tick. The normalise
            # step is what keeps the rule engine and the model
            # path from disagreeing: downstream (planner
            # targets, postcondition, act(), the journal) sees
            # ints exactly as it always did. Building ids come
            # from the snapshot's building map (assembler.
            # _buildings), never from the model guessing: a
            # queue_job on a FarmPlot, a set_farm_crop on a
            # Stockpile, or any id that does not exist at all
            # is rejected here with the reason, instead of
            # failing inside act() (S1: set_farm_crop on #1-#4,
            # where #1 is a Stockpile and #2-#4 do not exist,
            # while the real plot is #10; S2 decision 60 is the
            # same shape live). The check reads the same collect
            # the snapshot was assembled from, so an id the
            # prompt showed is in the list; a missing /
            # malformed buildings state skips the check and the
            # action layer is the backstop. Job ids get the same
            # existence check against the jobs collect.
            kwargs, why = validate_kwargs(name, kwargs)
            if why is not None:
                self._reject(name, why, tick)
                continue
            bad_id = _bad_building_id(name, kwargs, buildings)
            if bad_id is not None:
                self._reject(name, bad_id, tick)
                continue
            bad_job = _bad_job_id(name, kwargs, jobs)
            if bad_job is not None:
                self._reject(name, bad_job, tick)
                continue
            # Priority / domain are DERIVED in code when the
            # model omits them (ACTION_DEFAULTS, from the rule
            # engine's own census) — the prompt's demand was
            # measured live to fail (30 model_validation events,
            # S1 flip) and is no longer made. A valid supplied
            # value is kept; a supplied-but-invalid one is
            # derived too, and only that case journals a
            # model_validation note — an absent field is the
            # designed path now, not a validation event.
            derived_domain, derived_priority = \
                _derive_priority_domain(name, kwargs)
            priority = raw.get("priority")
            if (isinstance(priority, int)
                    and not isinstance(priority, bool)
                    and 1 <= priority <= 5):
                pass
            else:
                if "priority" in raw:
                    self._note(
                        f"priority {priority!r} for {name} "
                        f"invalid, derived {derived_priority}",
                        tick)
                priority = derived_priority
            domain = raw.get("domain")
            if domain not in DECISION_DOMAINS:
                if "domain" in raw:
                    self._note(
                        f"domain {domain!r} for {name} invalid, "
                        f"derived {derived_domain}", tick)
                domain = derived_domain
            goal_key = raw.get("goal_key")
            if (not isinstance(goal_key, str)
                    or not goal_key.strip()):
                digest = hashlib.sha1(
                    json.dumps(kwargs, sort_keys=True,
                               default=str).encode()
                    ).hexdigest()[:8]
                goal_key = f"{name}:{digest}"
                if "goal_key" in raw:
                    # Present-but-invalid (incl. a wrong-typed
                    # value promoted out of kwargs) journals
                    # like priority/domain above; absent stays
                    # silent — derivation is the designed path.
                    self._note(
                        f"goal_key {raw.get('goal_key')!r} for "
                        f"{name} invalid, derived {goal_key}",
                        tick)
            decision_text = (reason[:120] if reason.strip()
                             else name)
            decisions.append(Decision(
                priority=priority, domain=domain,
                decision=decision_text, reason=reason[:300],
                action=name, kwargs=kwargs, goal_key=goal_key))
        decisions.sort(key=lambda d: (
            d.priority, _DOMAIN_RANK.get(d.domain, 99)))
        # Dedup identical actions (same act + kwargs), like
        # decide(): the first (highest-priority) copy wins.
        seen: set[tuple[str, str]] = set()
        deduped: list[Decision] = []
        for d in decisions:
            key = (d.action, json.dumps(d.kwargs, sort_keys=True,
                                        default=str))
            if key in seen:
                # A dropped proposal, journaled like every other
                # rejection (R3-P2-11) — the first copy runs, so
                # the why says exactly that instead of reading
                # as a refusal of the action itself.
                self._reject(
                    d.action,
                    "duplicate proposal this tick — identical "
                    "action+kwargs already accepted, this copy "
                    "dropped", tick)
                continue
            seen.add(key)
            deduped.append(d)
        return deduped

    # -- the tick ------------------------------------------------------

    def decide(self, snapshot_text: str | None, *,
               tick: Any = None,
               dig_site: dict[str, Any] | None = None,
               buildings: Any = None,
               jobs: Any = None) -> ModelAttempt:
        """Decide one tick from the tick's already-assembled
        snapshot text. Returns a ModelAttempt: the model's
        decisions with decider ``llm:<model>``, or ``decisions``
        None for a rule fallback (the Planner runs decide()).
        Never raises for a model-side failure — every failure
        path returns a fallback attempt with the error class.
        An empty model reply is an idle tick (the model decided
        nothing), not a failure: the tick executes nothing and
        the next tick asks again."""
        if (not isinstance(snapshot_text, str)
                or not snapshot_text.strip()):
            return self._fail(
                ModelCallError("no_snapshot", "model",
                               "no snapshot text for this tick"),
                tick)
        now = self._clock()
        if (self._breaker_until is not None
                and now < self._breaker_until):
            return self._fail(
                ModelCallError("circuit_breaker_open", "transport",
                               "breaker open; rule tick"),
                tick, count=False)
        self._refresh_suspensions()
        if self._quota_suspended_until is not None:
            return self._fail(
                ModelCallError(
                    "http_429", "rate_limited",
                    "FreeInference account quota spent (both "
                    "legs 429); model calls suspended until "
                    f"{self._quota_suspended_until.isoformat()}"),
                tick, count=False)
        catalog_text, omitted = self._catalog()
        if omitted:
            return self._fail(
                ModelCallError(
                    "catalog_incomplete", "model",
                    f"catalog omits {', '.join(sorted(omitted))}"),
                tick)
        budget = prompt_budget_report(catalog_text,
                                      snapshot_text)
        if not (budget["within_catalog_budget"]
                and budget["within_prompt_budget"]):
            return self._fail(
                ModelCallError(
                    "catalog_over_budget", "model",
                    "prompt over budget: catalog "
                    f"{budget['parts']['catalog']['accountant_tokens']}"
                    " accountant tokens "
                    f"(budget {CATALOG_BUDGET_TOKENS}), total "
                    f"{budget['total_accountant_tokens']} "
                    f"(budget {PROMPT_BUDGET_TOKENS})"),
                tick)
        messages = self._prompt(catalog_text, snapshot_text, tick)
        deadline = now + self.TOTAL_BUDGET_S
        provider = self._primary_provider()
        try:
            _reasoning, actions = self._attempt(
                provider, messages, deadline, tick=tick,
                leg="primary")
        except ModelCallError as exc:
            if exc.breaker != "rate_limited":
                return self._fail(exc, tick)
            if provider is FALLBACK_PROVIDER:
                # The fallback leg 429'd as the tick's starting
                # leg (qwen4 already suspended): both legs have
                # now hit the limit, so the shared account
                # quota is spent.
                self._suspend_quota()
                return self._fail(exc, tick)
            # Primary (qwen4) 429: suspend it for the day and
            # try the deepseek leg once in this same attempt
            # while the budget allows (the limit may be
            # model-specific; if it is the shared quota, the
            # deepseek 429 suspends both).
            self._suspend_primary()
            if deadline - self._clock() \
                    < self.MIN_SWITCH_REMAINING_S:
                return self._fail(exc, tick)
            try:
                _reasoning, actions = self._attempt(
                    FALLBACK_PROVIDER, messages, deadline,
                    tick=tick, leg="fallback")
                provider = FALLBACK_PROVIDER
            except ModelCallError as exc2:
                if exc2.breaker == "rate_limited":
                    self._suspend_quota()
                return self._fail(exc2, tick)
        decisions = self._validate(actions, tick, dig_site,
                                   buildings, jobs)
        if not decisions and actions:
            # Every proposed action was rejected: a model
            # failure (no breaker — the provider is up).
            return self._fail(
                ModelCallError(
                    "all_actions_invalid", "model",
                    f"{len(actions)} proposed, all rejected"),
                tick)
        # A successful model tick resets both counters — the
        # provider answered and the model behaved. A probe
        # success closes the breaker too.
        self._transport_failures = 0
        self._misbehave_strikes = 0
        self._breaker_until = None
        return ModelAttempt(decisions=decisions,
                            decider=provider.decider,
                            fallback_reason=None,
                            provider=provider.name,
                            model=provider.model)


# ----------------------------------------------------------------------
# HAL external decider (hal-decider-bridge, Shape B — async inbox).
#
# TEMPORARY trial (Mikey 2026-12-06 ~08:45 PT, "just for a while"):
# HAL drives the live loop himself instead of the FreeInference
# provider chain. This block is PURELY ADDITIVE: the
# provider chain above (ModelDecider, _chat_once, freeinference)
# stays in the tree, tested, and working, and the trial
# ends by flipping config ``decider`` back to ``"llm"`` with no
# code restoration. Nothing here imports or calls either provider.
#
# Shape B: the loop never waits on HAL. The daemon keeps ticking
# on the rule engine; HAL steers it when a fresh HAL decision is
# waiting in the one-slot inbox below. The decider implements the
# SAME interface as ModelDecider.decide (same args, same
# ModelAttempt return) so the planner needs zero changes:
#
# - inbox empty -> rule fallback, reason ``no_hal_decision``;
# - decision older than HAL_MAX_STALE_LOOP_TICKS loop ticks (its
#   ``base_loop_tick`` against this decider's own loop-tick
#   counter, one count per decide() call) -> dropped, a
#   ``hal_decision_stale`` journal event, rule fallback, reason
#   ``hal_decision_stale``;
# - every proposed action rejected by the SAME _validate path the
#   model uses -> rule fallback, reason ``hal_decision_invalid``
#   (the all_actions_invalid shape, with a HAL reason);
# - valid -> ModelAttempt(decisions, decider="hal").
#
# One decision is consumed at most once (pop on read). A daemon
# restart drops the inbox: it lives only in this process's
# memory. An empty HAL decision (actions []) is an idle HAL
# tick, exactly like an empty model reply — not a failure.
#
# Why decide() RETURNS a fallback attempt instead of raising
# (the brief's first draft said "raise"): planner.tick() catches
# a raising decider and collapses every failure to the single
# reason "decider_error", which would destroy the distinct
# no_hal_decision / hal_decision_stale / hal_decision_invalid
# reasons the brief also requires. Returning the attempt is the
# ModelDecider contract ("never raises for a model-side
# failure") and preserves the distinct reasons in the journal.
# ----------------------------------------------------------------------

#: How many loop ticks old a HAL decision may be, counted in
#: planner loop ticks from the snapshot it was decided from
#: (``base_loop_tick``) to the tick that consumes it. A decision
#: read from the current tick's snapshot is consumed by the next
#: tick at age 1, or age 2 when it lands mid-tick; age 3 means
#: the worker took more than two ticks to decide and the fort
#: has moved on. Tunable; the design's "at most 2 loop-ticks
#: old".
HAL_MAX_STALE_LOOP_TICKS = 2

#: Distinct fallback reasons for HAL ticks. Never overloaded
#: onto the model-failure classes.
NO_HAL_DECISION = "no_hal_decision"
HAL_DECISION_STALE = "hal_decision_stale"
HAL_DECISION_INVALID = "hal_decision_invalid"


def validate_decision_body(body: Any) -> dict[str, Any]:
    """Validate a POST /v1/decider/decision body (malformed-input
    rule: a bad body is a 400, never a crash, never a half-stored
    decision). Returns the normalised decision dict
    ``{base_snapshot_tick, base_loop_tick, actions, reasoning}``.
    Raises ValueError naming the first bad field.

    ``base_snapshot_tick`` (the game tick of the snapshot the
    decision was made from) is required; ``base_loop_tick`` (the
    planner loop tick of that snapshot, from GET /v1/snapshot's
    ``loop_tick`` — the staleness clock) is optional but the
    worker always sends it, and a decision without it skips the
    staleness check. ``actions`` is the same shape the model
    returns: a list of ``{"action": name, "kwargs": {...},
    "reason": ...}`` dicts. ``reasoning`` is free text.
    """
    if not isinstance(body, dict):
        raise ValueError("decision body must be a JSON object")
    tick = body.get("base_snapshot_tick")
    if (not isinstance(tick, int) or isinstance(tick, bool)):
        raise ValueError(
            "bad base_snapshot_tick: want an integer game tick")
    loop_tick = body.get("base_loop_tick")
    if (loop_tick is not None
            and (not isinstance(loop_tick, int)
                 or isinstance(loop_tick, bool))):
        raise ValueError("bad base_loop_tick: want an integer or null")
    actions = body.get("actions")
    if not isinstance(actions, list):
        raise ValueError("bad actions: want a list")
    for i, raw in enumerate(actions):
        if not isinstance(raw, dict):
            raise ValueError(f"bad actions[{i}]: want an object")
        name = raw.get("action")
        if (not isinstance(name, str) or not name.strip()):
            raise ValueError(
                f"bad actions[{i}].action: want a non-empty string")
        kwargs = raw.get("kwargs")
        if kwargs is not None and not isinstance(kwargs, dict):
            raise ValueError(
                f"bad actions[{i}].kwargs: want an object")
    reasoning = body.get("reasoning")
    if reasoning is not None and not isinstance(reasoning, str):
        raise ValueError("bad reasoning: want a string")
    return {
        "base_snapshot_tick": tick,
        "base_loop_tick": loop_tick,
        "actions": actions,
        "reasoning": reasoning,
    }


class ExternalDecisionInbox:
    """The one-slot HAL decision inbox: in-memory, lock-guarded,
    newest wins, consumed at most once, dropped on restart.

    ``submit`` overwrites an older unconsumed decision and
    reports whether it replaced one. ``pop`` takes the slot (or
    None) — a decision is never executed twice. The loop-tick
    counter is advanced by the decider, once per decide() call,
    and is the staleness clock: a decision's ``base_loop_tick``
    is measured against it at consume time.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._slot: dict[str, Any] | None = None
        self._loop_tick = 0

    @property
    def loop_tick(self) -> int:
        """Loop ticks seen (decide() calls) since daemon start."""
        with self._lock:
            return self._loop_tick

    def note_tick(self) -> int:
        """Record one loop tick (one decide() call); returns the
        new count. Called by ExternalDecider.decide, never by
        the POST route — the route stamps nothing, so a decision
        cannot look fresh just because it arrived recently."""
        with self._lock:
            self._loop_tick += 1
            return self._loop_tick

    def submit(self, entry: dict[str, Any]) -> bool:
        """Store ``entry`` (already normalised by
        validate_decision_body). Returns True when it replaced
        an older unconsumed decision."""
        return self.submit_replacing(entry) is not None

    def submit_replacing(
            self, entry: dict[str, Any]) -> dict[str, Any] | None:
        """Store ``entry``; return the unconsumed decision it
        replaced, or None. The replaced decision never runs and
        its proposals would otherwise vanish with only a
        ``replaced: true`` flag to the submitter (R3-P2-11) —
        the POST route journals what was dropped from this."""
        with self._lock:
            replaced, self._slot = self._slot, entry
            return replaced

    def pop(self) -> dict[str, Any] | None:
        """Take the waiting decision, or None when the inbox is
        empty. Consume-once: a second pop returns None."""
        with self._lock:
            entry, self._slot = self._slot, None
            return entry

    def clear(self) -> bool:
        """Drop the waiting decision, if any; True when one was
        dropped. The frozen-tick guard calls this on engage and
        on thaw: a decision whose base snapshot is a frozen tick
        is stale by definition and must never be consumed, and
        HAL re-posts on its next poll — dropping one decision
        costs a poll cycle, consuming a frozen one can queue
        futile actions on thawed state."""
        with self._lock:
            dropped = self._slot is not None
            self._slot = None
            return dropped

    def waiting(self) -> bool:
        """True when a decision is waiting unconsumed."""
        with self._lock:
            return self._slot is not None


#: The daemon's inbox. Module-level on purpose: the POST route
#: (server/routes_decider.py) and the decider share it, and a
#: daemon restart rebuilds the module — dropping the slot, by
#: design. Tests construct their own inbox per decider instead.
EXTERNAL_DECIDER_INBOX = ExternalDecisionInbox()


class ExternalDecider(ModelDecider):
    """The HAL decider: ModelDecider's interface, no provider.

    Subclasses ModelDecider only to reuse its validator
    (``_validate``), its prompt assembly (``_prompt`` /
    ``_catalog``, for the prompt endpoint's parity) and its
    journal helpers — the transport, breaker, and provider
    chain are inherited but NEVER called: decide() below pops
    the inbox and validates, and makes zero outbound calls.
    ``journal`` is the daemon journal (None in tests, where a
    FakeJournal records the events).
    """

    def __init__(self, journal: Any = None, *,
                 inbox: ExternalDecisionInbox | None = None,
                 **kw: Any) -> None:
        # **kw passes transport / clock / utcnow through to
        # ModelDecider (tests inject a transport that fails
        # if ever called — the zero-provider-calls proof).
        # decide() never uses them.
        super().__init__(journal, **kw)
        self._inbox = inbox or EXTERNAL_DECIDER_INBOX

    def _fail_hal(self, reason: str, detail: str,
                  tick: Any) -> ModelAttempt:
        """One failed HAL tick: a ``model_failure`` journal event
        carrying the distinct HAL reason (so the assembler's
        previous-tick-fallback line still surfaces it, exactly
        as for a model failure), and the rule-fallback attempt.
        The model-failure counters / breaker are NOT touched —
        HAL failing is not a provider misbehaving."""
        self._log_event("model_failure",
                        f"{reason}: {detail}"[:300], tick)
        return ModelAttempt(decisions=None, decider="rule",
                            fallback_reason=reason)

    def decide(self, snapshot_text: str | None, *,
               tick: Any = None,
               dig_site: dict[str, Any] | None = None,
               buildings: Any = None,
               jobs: Any = None) -> ModelAttempt:
        """Decide one tick from the inbox. Never raises for a
        HAL-side failure — every failure path returns a
        rule-fallback attempt with its distinct reason (see the
        module note for why raising would collapse them all to
        "decider_error"). An unexpected internal error is the
        one exception-shaped path, and it still returns a
        fallback attempt (reason "decider_error", the planner's
        own label for a raising decider) instead of escaping.
        The snapshot text is not needed here: HAL already
        decided from the snapshot the worker read, and the
        decision carries its own base tick."""
        try:
            loop_tick = self._inbox.note_tick()
            entry = self._inbox.pop()
            if entry is None:
                return self._fail_hal(
                    NO_HAL_DECISION, "no HAL decision waiting", tick)
            base_loop = entry.get("base_loop_tick")
            if (isinstance(base_loop, int)
                    and not isinstance(base_loop, bool)):
                age = loop_tick - base_loop
                if age > HAL_MAX_STALE_LOOP_TICKS:
                    detail = (
                        f"base snapshot loop tick {base_loop}, "
                        f"now {loop_tick} "
                        f"(age {age} > {HAL_MAX_STALE_LOOP_TICKS})")
                    self._log_event(HAL_DECISION_STALE, detail, tick)
                    return self._fail_hal(
                        HAL_DECISION_STALE, detail, tick)
            actions = entry.get("actions") or []
            try:
                decisions = self._validate(
                    actions, tick, dig_site, buildings, jobs)
            except Exception as exc:  # noqa: BLE001 - invalid HAL input
                return self._fail_hal(
                    HAL_DECISION_INVALID,
                    f"validation failed: {exc}"[:200], tick)
            if not decisions and actions:
                # Every proposed action was rejected: the same
                # failure shape as all_actions_invalid, with the
                # HAL reason instead of the model class.
                return self._fail_hal(
                    HAL_DECISION_INVALID,
                    f"{len(actions)} proposed, all rejected", tick)
            return ModelAttempt(decisions=decisions, decider="hal",
                                fallback_reason=None)
        except Exception as exc:  # noqa: BLE001 - never kill the tick
            self._log_event(
                "model_failure", f"decider_error: {exc}"[:300], tick)
            return ModelAttempt(decisions=None, decider="rule",
                                fallback_reason="decider_error")
