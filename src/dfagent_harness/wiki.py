"""Wiki lookup as a runtime tool (GOAL.md step 5, guidance layer 6).

The agent knows nothing about Dwarf Fortress; the harness is the
teacher. When the agent needs DF knowledge (how brewing works, what
a strange mood is, why a dwarf is unhappy), it asks the harness, and
the harness answers from the local DF wiki export — never from the
agent's memory, never from a prompt that only works for one model.

The wiki export is the full DF wiki as markdown (4,485 pages) with
two indexes: an SQLite FTS5 index (fast keyword search, 6-20 ms)
and a semantic vector index (bge-small-en-v1.5). The query tool
``dfq.py`` fuses both (hybrid = FTS top 20 + semantic top 20 via
RRF, k=60) — hybrid is the best default for vague questions, and
plain FTS search is the fast fallback. The semantic model must be
loaded with the NO_PROXY fix (the VM's default NO_PROXY contains
bare IPv6 entries that crash httpx/huggingface_hub) and the venv
python (fastembed lives there).

This module shells out to dfq.py (it is a standalone tool, not a
library) and returns the parsed JSON. A failed lookup is a
transport error, never an empty answer — the agent must know the
wiki did not answer, not guess.

The export is an external dependency: it is not in this repo, so
on a fresh machine some or all of it (dfq.py, the FTS/vector
indexes, the venv python semantic modes need) may be absent.
Every such failure — missing tool, missing interpreter, missing
or malformed index (dfq.py exits nonzero), timeout, unparsable
or wrongly-shaped output — raises :class:`WikiUnavailableError`
with the missing piece named. Callers surface that verdict
(the daemon route answers 503 ``WIKI_UNAVAILABLE``; briefings
carry a ``wiki_unavailable`` field); none of them may dress it
up as an empty result, which would read as "no page matches".
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any


class WikiUnavailableError(RuntimeError):
    """The wiki export did not answer: a piece of it is missing,
    malformed, or too slow. A RuntimeError subclass so existing
    ``except RuntimeError`` callers keep working."""

# The wiki export lives next to the harness workspace; override
# with DFH_WIKI_DIR when it lives elsewhere (a fresh clone on a
# machine whose export is somewhere else, or CI). The default is
# the author's layout, so existing setups need no change.
WIKI_DIR = Path(os.environ.get(
    "DFH_WIKI_DIR", Path.home() / "workspace" / "df-wiki-export"))
DFQ = WIKI_DIR / "dfq.py"
VENV_PYTHON = WIKI_DIR / "venv" / "bin" / "python"
SYSTEM_PYTHON = "python3"

# Modes dfq.py supports. Hybrid is the best default for vague
# questions (FTS + semantic fused); search is the fast keyword
# fallback (~70 ms, no model load).
MODES = ("search", "semantic", "hybrid", "title")

# The VM's default NO_PROXY breaks httpx/huggingface_hub (bare IPv6
# entries -> "InvalidURL: Invalid port"). Override it for the
# embedding-model load (see AGENTS.md).
NO_PROXY_ENV = {
    "NO_PROXY": "localhost,127.0.0.1",
    "no_proxy": "localhost,127.0.0.1",
}

# FastEmbed defaults its model cache to tempfile.gettempdir()
# (/tmp/fastembed_cache), which the VM wipes on every replacement
# and exec-service restart. After a wipe the next hybrid call has
# to re-download the model from the HF Hub — and the daemon has no
# proxy vars, so the download fails and hybrid 503s until a shell
# with proxy env warms it (observed live 2026-11-27: hybrid 503,
# then 200 after a manual dfq.py run warmed the cache). Pin the
# cache to the home dir so it survives replacements; the model
# (65 MB) is already there.
FASTEMBED_CACHE = Path.home() / ".cache" / "fastembed"
WIKI_ENV = {
    **NO_PROXY_ENV,
    "FASTEMBED_CACHE_PATH": str(FASTEMBED_CACHE),
}


def _require_dfq() -> None:
    if not Path(DFQ).exists():
        raise WikiUnavailableError(
            f"wiki query tool not found: {DFQ} (the DF wiki export "
            f"is missing; rebuild it, or set DFH_WIKI_DIR to its "
            f"location, before using wiki lookup)")


def _run_dfq(args: list[str], timeout: int,
             what: str) -> subprocess.CompletedProcess[str]:
    """Run dfq.py, converting every spawn/timeout failure into
    WikiUnavailableError. A missing interpreter or working
    directory raises OSError from subprocess.run (not a
    RuntimeError), and a hung dfq.py raises TimeoutExpired —
    both used to escape past the route's 503 handler as a 502
    "handler failed" and crash the briefing prefetch."""
    env = dict(os.environ)
    env.update(WIKI_ENV)
    try:
        proc = subprocess.run(args, capture_output=True, text=True,
                              timeout=timeout, env=env,
                              cwd=str(WIKI_DIR))
    except subprocess.TimeoutExpired:
        raise WikiUnavailableError(
            f"dfq.py {what} timed out after {timeout}s "
            f"(wiki export at {WIKI_DIR} did not answer)") from None
    except OSError as exc:
        raise WikiUnavailableError(
            f"could not run dfq.py {what} with {args[0]!r}: {exc} "
            f"(wiki export at {WIKI_DIR} is incomplete)") from None
    if proc.returncode != 0:
        # dfq.py's own named failures land here: missing FTS index
        # ("No index found at ..."), missing vector index,
        # fastembed not installed, no such page, and sqlite errors
        # from a malformed index (traceback tail in stderr).
        # Tail, not head: a malformed index dies with a traceback
        # whose named error (sqlite3.DatabaseError: ...) is the
        # last line, not the first.
        raise WikiUnavailableError(
            f"dfq.py {what} failed (exit {proc.returncode}): "
            f"{proc.stderr.strip()[-300:]}")
    return proc


# dfq.py title prints plain lines, no --json/--limit:
#   Alcohol  [alcohol]  (2,913 words)
# or, rc 0, `No page titled "<query>".` when nothing matches.
_TITLE_LINE = re.compile(
    r"^(?P<title>.+?)\s{2}\[(?P<slug>[^\]]+)\]\s{2}"
    r"\((?P<words>[\d,]+) words\)$")


def _parse_title_output(query: str, stdout: str,
                        limit: int) -> dict[str, Any]:
    results = []
    for line in stdout.splitlines():
        line = line.strip()
        if not line or line.startswith('No page titled "'):
            continue
        match = _TITLE_LINE.match(line)
        if match is None:
            raise WikiUnavailableError(
                f"dfq.py title returned an unparsable line: "
                f"{line[:200]!r}")
        results.append({
            "slug": match.group("slug"),
            "title": match.group("title"),
            "words": int(match.group("words").replace(",", "")),
        })
    return {"query": query,
            "results": results[:max(0, limit)]}


def wiki_search(query: str, mode: str = "hybrid",
                limit: int = 5) -> dict[str, Any]:
    """Search the DF wiki. Returns dfq.py's parsed JSON
    (``query``, ``ms``, ``results`` with slug/title/words/snippet;
    title mode returns ``query`` + ``results`` with
    slug/title/words). Raises WikiUnavailableError when any piece
    of the export is missing or fails, and ValueError for an
    unknown mode. An empty ``results`` list means the wiki
    answered and nothing matched — never a failure in disguise."""
    if mode not in MODES:
        raise ValueError(
            f"unknown wiki mode {mode!r}; legal values: "
            + ", ".join(MODES))
    _require_dfq()
    # Semantic modes need the venv python (fastembed); plain FTS
    # search runs on the system python. Name a missing venv up
    # front instead of letting the spawn fail unnamed — and say
    # which mode still works without it.
    if mode in ("semantic", "hybrid") and not Path(VENV_PYTHON).exists():
        raise WikiUnavailableError(
            f"wiki venv python not found: {VENV_PYTHON} "
            f"({mode} mode needs the export's venv for fastembed; "
            f"mode=search works without it, or rebuild the export "
            f"at {WIKI_DIR})")
    python = str(VENV_PYTHON) if mode in ("semantic", "hybrid") \
        else SYSTEM_PYTHON
    if mode == "title":
        # The real dfq.py title subcommand takes neither --limit
        # nor --json (argparse exits 2 on them); parse its plain
        # lines into the same shape the other modes return.
        proc = _run_dfq([python, str(DFQ), "title", query],
                        timeout=60, what="title")
        return _parse_title_output(query, proc.stdout, limit)
    proc = _run_dfq(
        [python, str(DFQ), mode, query, "--limit", str(limit),
         "--json"],
        timeout=120, what=mode)
    try:
        result = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise WikiUnavailableError(
            f"dfq.py {mode} returned unparsable JSON: {exc}") \
            from None
    if not isinstance(result, dict) \
            or not isinstance(result.get("results"), list) \
            or not all(isinstance(r, dict)
                       for r in result["results"]):
        raise WikiUnavailableError(
            f"dfq.py {mode} returned malformed output (expected a "
            f"JSON object with a results list, got "
            f"{str(result)[:200]!r}); the wiki index at {WIKI_DIR} "
            f"may be malformed — rebuild it")
    return result


def wiki_page(slug: str, lines: int = 0) -> dict[str, Any]:
    """Dump a whole wiki page's markdown by slug. Returns
    ``{slug, text}`` (the page subcommand prints plain markdown,
    not JSON). Raises WikiUnavailableError when dfq.py is missing
    or fails (e.g. no such page, missing/malformed index)."""
    _require_dfq()
    args = [SYSTEM_PYTHON, str(DFQ), "page", slug]
    if lines:
        args += ["--lines", str(lines)]
    proc = _run_dfq(args, timeout=60, what=f"page {slug!r}")
    if not proc.stdout.strip():
        raise WikiUnavailableError(
            f"dfq.py page {slug!r} returned no text; the wiki "
            f"index at {WIKI_DIR} may be malformed — rebuild it")
    return {"slug": slug, "text": proc.stdout}


def prefetch_for_event(event_kind: str, detail: str = "") -> list[dict[str, Any]]:
    """Pre-fetch relevant wiki context for an event (guidance layer
    6: relevant wiki context pre-fetched on events). Maps the event
    kind to a query; returns the top results (or [] when the kind
    has no mapping, or the wiki answered with no match). Raises
    WikiUnavailableError when the export did not answer — the
    caller surfaces that verdict on the briefing instead of an
    empty list that reads as "no relevant page". The caller folds
    the results into the event's briefing."""
    queries = {
        "strange_mood": "strange mood",
        "invasion": "siege goblin invasion defense",
        "hostile_spawn": "hostile creature combat",
        # The kinds the attention system actually emits (2026-11-27):
        # "hostile" is the briefing key for threat items, and
        # low_drink/low_food are the fort's most common killers.
        # Before this mapping all three returned [] — no wiki
        # context was ever pre-fetched for the events the model
        # faces every run.
        "hostile": "hostile creature combat defense",
        "threat": "hostile creature combat defense",
        "low_drink": "brewing drink still alcohol",
        "low_food": "cooking food kitchen meal",
        "ghost": "ghost slab memorial engrave",
        "last_living_citizen": "ghost slab memorial engrave",
        "distress": "stress dwarf unhappy health care",
        "citizen_new": "migrant wave",
        "unit_death": "dwarf death cause",
        "new_arrival": "migrant visitor",
        "cavern_creature": "cavern creature demon troll",
        # R2-14: the flood briefing's wiki refs (flooding, water,
        # aquifer, drainage).
        "flood": "flood water aquifer drain",
        # R2-16: the justice briefings' wiki refs.
        "crime": "justice crime punishment sheriff",
        "punishment_downgrade": "justice punishment jail hammering",
        "mandate_expiring": "mandate noble demand",
        "no_sheriff": "sheriff captain of the guard justice",
        "jail_short": "dungeon jail restraint chain",
    }
    query = queries.get(event_kind)
    if not query:
        return []
    result = wiki_search(query, mode="search", limit=3)
    return result["results"]
