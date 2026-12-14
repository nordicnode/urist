#!/usr/bin/env python3
"""M1 driver: tend the fort for one in-game day, driven by a real model.

The model knows NOTHING about Dwarf Fortress. All it gets is the
harness protocol: the per-tick assembled snapshot (GET /v1/snapshot),
the self-describing action catalog (GET /v1/catalog), and the goal
hierarchy below. The driver owns the tick loop; the daemon owns the
game clock only in the sense that the driver advances it in measured
game-tick windows (the daemon's rule-based planner loop is paused
for the run, so the model is the sole decision-maker).

Tick: snapshot -> model -> parse actions -> execute (verified) ->
advance the clock by TICK_WINDOW game ticks -> journal. A failed
model call or a failed action ends the TICK, never the run. The run
ends only when one in-game day (1200 ticks) has elapsed from the
start tick, the fort is dead, a hard error occurs, or a human stops
it. A run ending early because the agent stopped is a harness
failure, not a model failure.

Model route: DeepSeek V4.1 Flash via Free Pi (OpenAI-compatible),
JWT from ~/.free-pi/agent/jwt.txt. Use --mock to drive the loop
with the snapshot's own suggestion instead of a model call (plumbing
test only — never a substitute for a real M1 run).

M1 start procedure (guards added 2026-11-26, after the drink-0
incident — a reload loaded the drink-0 backup and the game ran free
unpaused with no driver):
  1. Reload the save EXPLICITLY, naming it with --exact:
         .venv/bin/python scripts/reload_fort.py \\
             region2-00125-04-01 --exact
     Never use a bare region name for an M1 start while the newest
     backup is a bad state. reload_fort.py verifies the game ends
     paused (GUARD 1) and refuses a save with drink < 10 unless
     --force (GUARD 2, exit 3).
  2. Start the daemon, then pause its loop at once:
         .venv/bin/python scripts/dfh.py daemon --port 8766 \\
             --df-port 5000
         curl -X POST .../v1/control/daemon/pause
     The daemon's pause guard (GUARD 4) re-pauses the game within
     one planner interval if the loop is paused but the game is
     running.
  3. Run the driver. A bare run targets the live S2 daemon
     (8766 + the S2 state-dir token); --daemon-url / --state-dir
     point it at a scratch daemon instead. It runs its pre-flight
     (GUARD 3) before the model is consulted: game paused (fresh
     RPC read), drink >= 10, citizens > 0, daemon loop paused.
     Any failure refuses the run (exit 2). On exit — normal, error, or crash — the driver
     re-pauses the game and verifies the pause stuck, waiting out
     a collect in flight. The outcome is reported distinctly —
     verified PAUSED, verified UNPAUSED, or unverifiable — and a
     run that otherwise succeeded exits 1 when the pause is not
     verified, so a caller never mistakes a possibly-running fort
     for a clean finish. It never resumes the daemon loop.

Usage:
    .venv/bin/python scripts/m1_driver.py [--days 1] [--window 150]
        [--max-ticks N] [--mock] [--model ID] [--out logs/m1-<ts>.jsonl]
        [--resume LOG] [--noop] [--scripted] [--guidance-off {a,b,c,d}]
        [--quicksave-every-days N]
        [--provider {freepi,freeinference}]
        [--daemon-url URL] [--token-path PATH] [--state-dir DIR]

Resume mode (--resume LOG, year-tier resume story 2026-12-06): a
long run split across driver restarts (crash, machine sleep) is
ONE run, not several. --resume re-opens LOG, keeps the ORIGINAL
run_start (days_planned, original start_tick) and extends only
the end: no second run_start, no second start_tick record, no
re-logged run-start wealth/citizens. The driver resumes deciding
on the live fort (DF still holds it in memory — a DF crash is
the save-strategy follow-up's problem, not this mode's) and
verifies tick continuity (the
resume snapshot's tick must be >= the previous segment's last
observed tick — a rewind means the fort was reloaded to an older
state, and the resume is refused). --days must match the log's
days_planned (or be omitted); --out must name the same file (or
be omitted). A run that already reached its planned end, or
whose fort died, cannot be resumed. Known limitation: the
diary's run-start per-dwarf sample and opening stocks come from
the resume-time snapshot, not the original run start — the
original full records were never in the log (only the counts
were); the scored fields (wealth_start, citizens_start counts)
are preserved by the no-relog rule.
"""
import argparse
import json
import math
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

HARNESS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HARNESS / "src"))

# The live S2 daemon (2026-12-04): HTTP 8766, token in the S2
# state dir. The old 8765 default is dead — nothing the harness
# runs listens there anymore (dfh.py's 8765 is only its own code
# default). A bare invocation targets LIVE; point at scratch with
# --daemon-url / --token-path / --state-dir.
DAEMON_URL = "http://127.0.0.1:8766"
TOKEN_PATH = (Path.home() / ".config"
              / "df-agent-harness-scratch-s2" / "token")
JWT_PATH = Path.home() / ".free-pi" / "agent" / "jwt.txt"
FREEPI_BASE = "https://api.freepi.ai"
DEFAULT_MODEL = "deepseek-v4.1-flash"
#: qwen3.6-35b: the driver/client default since 2026-11-28
#: (Mikey's call: its comparison day scored v1 92.8 vs
#: deepseek-v4-flash's day-tier mean 89.9, and it is ~5x
#: cheaper per token). glm-5.3-flash was the first pick and
#: was NOT on Mikey's FreeInference key on 2026-11-28 (GET
#: /v1/models then listed only qwen3.6-35b,
#: deepseek-v4-flash, bge-m3; glm chat answered 404) — that
#: limitation is gone: glm has been on the key since
#: 2026-12-03 (see freeinference.py, which carries the full
#: record; the live decider's primary leg is qwen4-35b-a3b
#: since 2026-12-11 18:13 PT, deepseek-v4-flash fallback —
#: neither uses this default).
FREEINFERENCE_DEFAULT_MODEL = "qwen3.6-35b"

TICKS_PER_DAY = 1200
#: Periodic quicksave interval for driver runs
#: (year-run-save-strategy, SCOPE.md §5 item 2): game days
#: between mid-run quicksaves. 7 days: at the pilot-measured
#: ~153 s/day a save is due every ~18 min wall; a quicksave
#: costs 9.7 s on a young scratch fort to ~100 s on mature S2,
#: so 1–9% overhead, and a crash loses at most 7 game days.
#: A 1-day interval would cost up to ~40% overhead on a mature
#: fort; 30 days risks ~76 min wall + ~66 model calls. The
#: daemon's own periodic quicksave (1800 s wall) never fires
#: during a driver run — planner ticks do not run while the
#: loop is paused — so the driver schedules it. 0 disables
#: mid-run quicksaves (the exit quicksave still fires).
DEFAULT_QUICKSAVE_EVERY_DAYS = 7.0


def quicksave_interval_ticks(days: float) -> int:
    """Game ticks between periodic quicksaves for an interval in
    days. 0 (or negative, or non-finite) disables: the caller
    treats 0 as "no mid-run quicksave". Non-numeric input is a
    programming error, never a guessed interval."""
    if not isinstance(days, (int, float)) or isinstance(days, bool):
        raise TypeError(f"quicksave interval must be a number, "
                        f"got {days!r}")
    if not math.isfinite(days) or days <= 0:
        return 0
    return int(days * TICKS_PER_DAY)


DEFAULT_WINDOW = 150  # game ticks advanced per driver tick
# Throughput D (2026-12-01): the driver cap is 6, not 2. The
# driver path has no postcondition full collect (~1 s per action
# via HTTP -> act()), so 6 actions cost ~6 s inside a tick already
# dominated by model latency + the 3 s snapshot collect. The
# system prompt's "At most N actions per turn" line MUST name the
# same number — the test pins them together. The live planner's
# cap is a separate constant (planner_max_actions) and is
# untouched by this change.
MAX_ACTIONS_PER_TICK = 6
STALL_ESCALATE_TICKS = 3   # no actions -> sharper prompt
STALL_FALLBACK_TICKS = 6   # still stalled -> run the suggestion
MODEL_PARSE_RETRIES = 2  # bad JSON -> re-prompt in-tick, then fail
# the tick (Mikey, 2026-11-27: an invalid model reply must not burn
# the turn). Total model calls per tick: 1 + MODEL_PARSE_RETRIES.

#: A single action that ran this long may have advanced the game
#: clock itself: build/task waits unpause the fort while they wait
#: (live 2026-12-06: a build_workshop timeout ran the fort 9,973
#: ticks — 8 game days — and the tick's remaining actions then ran
#: against a world the model never saw; the brew fail-fast was
#: right, the plan was stale). Before running the rest of the
#: tick's plan the driver re-reads the clock and skips the
#: remainder when it moved. Routine actions (a section read plus a
#: queue) take 10-30 s on a mature fort; a wait is 60 s+.
STALE_ACTION_S = 45.0

#: Clock-advance slicing (M1 clock overshoot, 2026-12-06): one
#: open-loop sleep for the whole window overshoots — the rate it
#: is computed from is read off a short, ramp-affected first
#: window (the M1 day run's tick-2 advance slept 1.803 s on an
#: 83/s estimate and ran 218 ticks for a 150 target, +45%;
#: re-measured on scratch with current main, window 2 ran 176
#: for 150, +17.3%). _advance_clock therefore advances in slices
#: of at most CLOCK_SLICE_TICKS, re-reading the tick and
#: recalibrating the rate after each slice, so a bad estimate can
#: only overshoot its own slice, never the whole window. The tail
#: is landed short when the remainder is within tolerance: the
#: endpoint clamps sleep_s to a 0.25 s minimum, so a slice for
#: fewer than one minimum-slice worth of ticks would overshoot the
#: remainder — when the remainder is within tolerance the advance
#: stops (the run loop checks day-complete against the tick each
#: tick, so landing a few ticks short just costs another tick,
#: while landing over ends the day early). A slice can still
#: overshoot its own chunk by a few ticks when the rate jitters
#: between slices; the re-read bounds the total. The tolerance is
#: one minimum slice at the current rate, floored and capped: at
#: tick rates above ~200/s the 0.25 s floor itself is more than a
#: 50-tick slice, so the slice bound degrades there (the endpoint
#: clamp is the binding constraint, not the driver's window math).
#: CLOCK_MAX_SLICES bounds a frozen clock (a slice that advances 0
#: runs the advance check and stops, as before).
CLOCK_SLICE_TICKS = 50
CLOCK_MIN_TOLERANCE_TICKS = 10
CLOCK_MAX_TOLERANCE_TICKS = 25
CLOCK_MAX_SLICES = 40

# The parse-retry prompt, the system prompts, and
# parse_model_reply live in the harness package now
# (dfagent_harness.decision_llm): the live-loop decider shares
# them with the driver, so there is one copy, not two. The
# driver's prompt is unchanged by the move — only the
# definitions moved.
from dfagent_harness.decision_llm import (  # noqa: E402
    _PARSE_RETRY_PROMPT, parse_model_reply, system_prompt_for)
# GUARD 3 — pre-flight drink floor. A run needs ~5 drink/day (measured
# M1 burn); 10 is ~2 days of headroom. Refuse to start below it.
MIN_DRINK = 10

# Guidance-off groups (HARNESS_ROLE.md §8.1, EVALUATION.md Phase 6).
# A: suggestion off — no suggestion in the snapshot; attention,
# catalog, and wiki stay. B: briefings and wiki prefetch off —
# events arrive bare; the wiki stays queryable on demand. The
# driver performs no briefing or wiki prefetch today, so B changes
# nothing in the prompt; it is still a recorded variant (the
# run_start record names it) for the ablation matrix. C: the
# "know nothing" instruction off — the model may use its own DF
# knowledge. D: all guidance off — the bare protocol (snapshot,
# catalog, actions, events).
GUIDANCE_OFF_GROUPS = ("a", "b", "c", "d")
# Snapshot sections stripped from the prompt per group. Only the
# directive sections go: the raw observation sections (header,
# status, stocks, materials, units, entities, buildings, jobs,
# reports, areas, events, history) always stay. Group B strips
# nothing (see above); group C strips nothing either (it only
# changes the system prompt).
_GUIDANCE_STRIP: dict[str, frozenset] = {
    "a": frozenset({"suggestion"}),
    "d": frozenset({"suggestion", "attention", "goals", "placement"}),
}


def guidance_stripped_sections(group: str | None) -> frozenset:
    """Snapshot sections the prompt omits for a guidance-off group
    (empty when guidance is on, or for groups that strip nothing).
    Malformed input (not a group) yields empty, never raises."""
    if not isinstance(group, str):
        return frozenset()
    return _GUIDANCE_STRIP.get(group.lower(), frozenset())




def dropped_actions_note(count: int) -> str:
    """One-line note for the next prompt's outcomes section when
    the model proposed more actions than the per-turn cap. Names
    the dropped count and the cap (from MAX_ACTIONS_PER_TICK, so
    the note can never disagree with the enforced limit) and
    tells the model to re-propose the most important ones. The
    caller only calls this with count >= 1 (dropped non-empty)."""
    if count == 1:
        return ("1 action was not executed (limit "
                f"{MAX_ACTIONS_PER_TICK} per turn); re-propose the "
                "most important one next turn.")
    return (f"{count} actions were not executed (limit "
            f"{MAX_ACTIONS_PER_TICK} per turn); re-propose the "
            "most important ones next turn.")


#: RR4-9 cross-turn repetition (thr-ade M1 run, 2026-12-14): 53%
#: of executed actions failed, all by repetition across turns —
#: task:farm no-crop re-proposed turn 3 after failing turn 1,
#: dig_to_completion entrance-refused re-proposed turn 4 after
#: failing turn 2. Root cause: outcome feedback was single-turn
#: (last_action_results cleared on render) and the observation
#: was byte-identical turns 2-4, so by the repeat turn nothing in
#: the prompt said the action had already failed. The driver now
#: keeps a run-long failure memory: every failed action signature
#: renders in every later prompt, and an unchanged re-proposal
#: inside the suppression window is dropped before execution
#: (logged, and noted in the next outcomes) instead of burning
#: the turn re-failing. The window is bounded so a transient
#: failure (a unit standing on a build site) can be retried
#: later; a deterministic one (no crop this season, a refused
#: entrance) re-fails at most once per window, not every turn.
REPEAT_SUPPRESS_TURNS = 3
#: Distinct failed signatures rendered per prompt (most recent
#: first). Bounds prompt growth on a long run.
FAILURE_MEMORY_LINES = 8


def action_signature(name: Any, kwargs: Any) -> str:
    """Identity of a proposed action for failure memory: name +
    canonical kwargs. A failed attempt's batch ``count`` is
    dropped — the model jitters it turn to turn (task:farm x2
    re-proposed unchanged in thr-ade; loop_detector precedent:
    quantity is not identity, site/job/kind are). Malformed
    kwargs (non-dict, unserialisable) key on their repr, never
    raise: a signature must exist for every proposal."""
    kw = dict(kwargs) if isinstance(kwargs, dict) else {}
    kw.pop("count", None)
    try:
        canon = json.dumps(kw, sort_keys=True, default=str)
    except (TypeError, ValueError):
        canon = repr(kw)
    return f"{name} {canon}"


def failure_memory_lines(memory: Any) -> list[str]:
    """Render the run's failure memory for the prompt: one line
    per distinct failed signature, most recent first, capped.
    Malformed entries are skipped, never raise."""
    if not isinstance(memory, dict):
        return []
    rows = [r for r in memory.values() if isinstance(r, dict)
            and isinstance(r.get("name"), str)]
    rows.sort(key=lambda r: r.get("last_turn")
              if isinstance(r.get("last_turn"), int) else 0,
              reverse=True)
    lines = []
    for r in rows[:FAILURE_MEMORY_LINES]:
        params = r.get("params") or {}
        shown = (f" {json.dumps(params, sort_keys=True, default=str)}"
                 if params else "")
        lines.append(
            f"- {r['name']}{shown} failed x{r.get('failures', 1)} "
            f"(last turn {r.get('last_turn')}): "
            f"{str(r.get('reason') or '')[:180]}")
    return lines


def observation_text(snap: dict | None, strip: frozenset = frozenset()
                     ) -> str:
    """The observation text the model sees: the snapshot's sections
    in their rendered order, minus the stripped (guidance) ones,
    joined the way the assembler joins them. Falls back to the
    snapshot's pre-rendered text when there are no sections (a
    legacy or minimal snapshot). Malformed input yields the text
    or "", never raises."""
    if not isinstance(snap, dict):
        return ""
    sections = snap.get("sections")
    if isinstance(sections, dict) and sections:
        parts = [str(t) for n, t in sections.items()
                 if n not in strip and t]
        if parts:
            return "\n\n".join(parts)
    text = snap.get("text")
    return text if isinstance(text, str) else ""


def log_line(path: Path, obj: dict) -> None:
    with open(path, "a") as f:
        f.write(json.dumps(obj) + "\n")


def load_resume_state(path: str | Path) -> dict[str, Any]:
    """Read a run log back as resume state for --resume.

    Returns the original run's identity (days_planned, model,
    window, start_tick, end_tick), the last tick the previous
    segment observed, and the counters the resumed segment must
    continue (tick_no, actions_taken, idle_ticks, the diary's
    decision list rebuilt from the log's action records) so the
    joined log parses as ONE run: parse_run_log takes the LAST
    run_start / start_tick, and a resumed log carries exactly
    one of each — the originals.

    Raises ValueError on anything that is not a single resumable
    run: missing/unreadable file, no records, no run_start, more
    than one run_start or start_tick (the file already holds two
    runs), missing/non-numeric days, or no observed tick at all.
    already_complete is True when the run already reached its
    planned end (run_end tick >= end_tick) or the fort died — such
    a run cannot be resumed. Any other run_end (max_ticks, a
    crash-free error end) leaves the run resumable; a killed run
    has no run_end at all. The last tick is the max over run_end
    ticks, noop_tick ticks and clock_advance tick_after values
    (snapshot records carry no tick field), so a killed run's
    last observed tick still counts.
    """
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.readlines()
    except OSError as exc:
        raise ValueError(f"cannot read resume log {path}: {exc}") from exc
    records: list[dict[str, Any]] = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            records.append(obj)
    if not records:
        raise ValueError(f"resume log {path} holds no records")
    run_starts = [r for r in records if r.get("kind") == "run_start"]
    if not run_starts:
        raise ValueError(f"resume log {path} has no run_start record")
    if len(run_starts) > 1:
        raise ValueError(
            f"resume log {path} has {len(run_starts)} run_start "
            "records — it already holds two runs")
    start_ticks = [r for r in records if r.get("kind") == "start_tick"]
    if not start_ticks:
        raise ValueError(f"resume log {path} has no start_tick record")
    if len(start_ticks) > 1:
        raise ValueError(
            f"resume log {path} has {len(start_ticks)} start_tick "
            "records — it already holds two runs")
    days = run_starts[0].get("days")
    if (days is None or isinstance(days, bool)
            or not isinstance(days, (int, float)) or days <= 0):
        raise ValueError(
            f"resume log {path} has no usable days_planned: "
            f"{days!r}")
    start_tick = start_ticks[0].get("start_tick")
    end_tick = start_ticks[0].get("end_tick")
    if (not isinstance(start_tick, int)
            or isinstance(start_tick, bool)
            or not isinstance(end_tick, int)
            or isinstance(end_tick, bool)):
        raise ValueError(
            f"resume log {path} has no usable start/end tick: "
            f"start_tick={start_tick!r} end_tick={end_tick!r}")
    last_tick: int | None = None
    for r in records:
        # Only run_end / noop_tick carry the game tick under
        # "tick" and clock_advance under "tick_after". Snapshot
        # records carry no tick field (analyze_pilot.py), so a
        # run killed mid-model-call reports its last tick from
        # the previous tick's clock_advance — at most one tick
        # behind the true clock, which the >= check below
        # tolerates (the unobserved span is recorded as the
        # resume gap).
        kind = r.get("kind")
        val = None
        if kind in ("run_end", "noop_tick"):
            val = r.get("tick")
        elif kind == "clock_advance":
            val = r.get("tick_after")
        if isinstance(val, int) and not isinstance(val, bool):
            last_tick = val if last_tick is None else max(
                last_tick, val)
    if last_tick is None:
        raise ValueError(
            f"resume log {path} records no observed tick — nothing "
            "to continue from")
    tick_no = 0
    for r in records:
        val = r.get("tick_no")
        if isinstance(val, int) and not isinstance(val, bool):
            tick_no = max(tick_no, val)
    actions_taken = sum(1 for r in records if r.get("kind") == "action")
    idle_ticks = sum(1 for r in records if r.get("kind") == "idle_tick")
    diary_decisions: list[dict[str, Any]] = []
    for r in records:
        if r.get("kind") != "action" or r.get("phrase") is None:
            continue
        diary_decisions.append({
            "decision": r.get("phrase"),
            "reason": r.get("model_reason", ""),
            "action": r.get("name"),
            "ok": bool(r.get("ok")),
            "result": str(r.get("reason") or "")[:300],
        })
    run_end = None
    for r in records:
        if r.get("kind") == "run_end":
            run_end = r
    already_complete = False
    if run_end is not None:
        end_reason = str(run_end.get("reason", "") or "").lower()
        end_tick_seen = run_end.get("tick")
        if (isinstance(end_tick_seen, int)
                and not isinstance(end_tick_seen, bool)
                and end_tick_seen >= end_tick):
            already_complete = True
        elif "fort dead" in end_reason:
            already_complete = True
    return {
        "days_planned": days,
        "model": run_starts[0].get("model"),
        "window": run_starts[0].get("window"),
        "start_tick": start_tick,
        "end_tick": end_tick,
        "last_tick": last_tick,
        "tick_no": tick_no,
        "actions_taken": actions_taken,
        "idle_ticks": idle_ticks,
        "diary_decisions": diary_decisions,
        "run_end": run_end,
        "already_complete": already_complete,
    }


def resolve_target(args) -> tuple[str, Path]:
    """(daemon URL, token path) for a run: explicit flags win;
    --state-dir derives the token (DIR/token); otherwise the live
    defaults (8766 + the S2 state-dir token). An explicit
    --token-path beats --state-dir when both are given. Tolerates
    arg namespaces without the new attributes (tests build them
    by hand)."""
    url = getattr(args, "daemon_url", None) or DAEMON_URL
    token = getattr(args, "token_path", None)
    state_dir = getattr(args, "state_dir", None)
    if token:
        token_path = Path(token)
    elif state_dir:
        token_path = Path(state_dir) / "token"
    else:
        token_path = TOKEN_PATH
    return url, token_path


def resolve_world_db_path(args) -> Path:
    """The Store path for a run: --state-dir derives it
    (DIR/world.db) so a scratch run never reads or writes the
    live store — the driver clears snapshot baselines and reads
    diary threads through it. Otherwise the harness default."""
    state_dir = getattr(args, "state_dir", None)
    if state_dir:
        return Path(state_dir) / "world.db"
    from dfagent_harness.store import default_world_db_path
    return default_world_db_path()


#: Action/task POSTs wait out the daemon's own bounded waits: a
#: build_workshop completes a clothier in ~180 s wall live
#: (13,767 ticks, measured 2026-12-06 on the pristine 337-04-08
#: fort) and the daemon's wall backstop for a build is 600 s
#: (actions.DEFAULT_BUILD_WALL_BACKSTOP_S) — the longest response
#: the daemon can legitimately produce for an action post (every
#: other builder/task wait is <= 120 s). The client timeout must
#: outlast that, with margin for the response to come back:
#: 600 s + 60 s (10%). The 120 s default still applies to every
#: other POST (daemon pause/resume, quicksave): a wedged daemon
#: must fail those fast, and the run's exit path must not hang
#: on them. A timeout that still fires — the daemon wedged past
#: this — ends the tick like any other action error, never the
#: run (the tick loop's except branch + the stale-plan guard).
ACTION_POST_TIMEOUT_S = 660

#: One pause write or pause read. It must outlast a collect in
#: flight: the read (and the write) wait on the daemon's rpc_lock,
#: a poller collect holds it ~17 s and a full snapshot collect
#: 26-63 s (measured live 2026-12-06, scratch fort, default 10 s
#: paused interval; 31.9-79.7 s on the mature scratch fort in
#: proof/run-end-pause-verify). The old 15 s run-end/resume read
#: starved behind exactly that lock, so the exit path could
#: falsely warn
#: "pause could not be verified" on a healthy fort — or, worse,
#: give up retrying while the game was in fact still running.
#: 120 s matches the pre-flight pause read and its sibling fresh
#: reads (stocks, citizens). Every pause verification in this
#: driver uses this one constant, so the sites cannot drift apart
#: again.
PAUSE_TIMEOUT_S = 120

#: Whole run-end pause verification, across every attempt. A
#: working write can wait out a full collect (~80 s worst
#: measured) and the read a following poller collect, still
#: inside this budget with margin; a wedged daemon cannot hold
#: the exit longer than this, because each call gets only the
#: time left in
#: the budget — a retry cannot extend it. When verification
#: succeeds, the exit quicksave's own waits follow; when it does
#: not, the quicksave is skipped exactly as before.
PAUSE_VERIFY_BUDGET_S = 180.0


class _QuicksaveUnverified(Exception):
    """Control flow inside _quicksave_and_verify: the quicksave
    could not be verified (unresolvable paths, failed POST).
    The verdict dict already carries the reason; the run logs it
    and continues."""


class DaemonClient:
    """HTTP client for the harness daemon (bearer token)."""

    def __init__(self, base: str = DAEMON_URL,
                 token_path: Path | str = TOKEN_PATH):
        self.base = base.rstrip("/")
        self.token = Path(token_path).read_text().strip()

    def _req(self, method: str, path: str, body=None,
             timeout: float = 120) -> dict:
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(
            self.base + path, data=data, method=method,
            headers={"content-type": "application/json",
                     "authorization": f"Bearer {self.token}"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode())
        except urllib.error.HTTPError as e:
            detail = e.read().decode()[:500]
            raise RuntimeError(f"{method} {path} -> HTTP {e.code}: {detail}")

    def get(self, path: str, timeout: float = 120) -> dict:
        return self._req("GET", path, timeout=timeout)

    def post(self, path: str, body: dict | None = None,
             timeout: float = 120) -> dict:
        return self._req("POST", path, body=body or {},
                         timeout=timeout)

    def snapshot(self, fresh: bool = False) -> dict:
        path = "/v1/snapshot?fresh=1" if fresh else "/v1/snapshot"
        return self.get(path, timeout=180)

    def catalog(self) -> dict:
        return self.get("/v1/catalog", timeout=30)

    def units_citizens(self) -> list[dict]:
        """Full citizen records from a fresh collect
        (GET /v1/units?kind=citizens&fresh=1). The poller's cached
        units are the cheap lite records (no needs, wounds list,
        relations, labors, skills, sex, age, goals) — not enough
        for a per-dwarf sample.
        The diary's run-start/run-end samples come from here."""
        res = self.get("/v1/units?kind=citizens&fresh=1", timeout=120)
        units = res.get("units") or []
        return [u for u in units if isinstance(u, dict)]

    def wealth(self) -> dict:
        """Fortress value from a fresh collect (GET /v1/wealth).
        On-demand only — a per-run measurement, not a per-tick
        signal. See lua/wealth.lua for the definition."""
        return self.get("/v1/wealth", timeout=120)

    def stocks_fresh(self) -> dict:
        """Stocks from a fresh collect (GET /v1/stocks). The
        poller's cached stocks (via /v1/status) go stale after a
        daemon restart (lite zeros) — a gate that decides whether
        a run starts must never read them. See _preflight."""
        return self.get("/v1/stocks", timeout=120)

    def status(self) -> dict:
        return self.get("/v1/status", timeout=15)

    def do_action(self, name: str, kwargs: dict,
                  timeout: float = ACTION_POST_TIMEOUT_S) -> dict:
        return self.post(f"/v1/actions/{name}", kwargs,
                         timeout=timeout)

    def run_task(self, name: str,
                 kwargs: dict | None = None) -> dict:
        # The model's task kwargs ride along (count, and the
        # smelt/weapon tokens the catalog lists) — dropping
        # them made task:smelt_ore / task:make_weapon refuse
        # for a missing kwarg the model did supply (G6 audit).
        # The server validates types (400 on malformed).
        body = kwargs if isinstance(kwargs, dict) else {}
        return self.post(f"/v1/tasks/{name}", body,
                         timeout=ACTION_POST_TIMEOUT_S)

    def memory_summary(self) -> dict:
        """Run-start re-grounding data (R3-P0-3): deaths, trends,
        recent decisions/events and failures from the journal +
        store. No game read — works while the game is paused."""
        return self.get("/v1/memory/summary", timeout=30)

    def goals_list(self) -> dict:
        """Open goals from the journal (R3-P0-3): {"goals": [...]}."""
        return self.get("/v1/goals", timeout=30)

    def pause_daemon_loop(self) -> dict:
        return self.post("/v1/control/daemon/pause")

    def resume_daemon_loop(self) -> dict:
        return self.post("/v1/control/daemon/resume")

    def daemon_control(self) -> dict:
        return self.get("/v1/control/daemon", timeout=15)

    def set_paused(self, paused: bool,
                   timeout: float = PAUSE_TIMEOUT_S) -> dict:
        # A control action, not a game action: the daemon normally
        # answers it fast, but the write waits on rpc_lock behind
        # any collect in flight, so it gets the one pause timeout
        # (PAUSE_TIMEOUT_S) — never the 660 s action ceiling, so
        # the run's exit path cannot hang that long on a wedged
        # daemon. The exit verification passes the time left in
        # its whole-sequence budget instead.
        return self.do_action("pause", {"paused": paused},
                              timeout=timeout)

    def query(self, route: str) -> dict:
        if not route.startswith("/v1/"):
            raise ValueError(f"query route must start with /v1/: {route!r}")
        # The model writes the route as plain text ("...?q=how does
        # brewing work"), spaces and all. urllib rejects a URL with
        # control characters, so the query string is percent-encoded
        # before the request (run #14: the model's first wiki query
        # died on "URL can't contain control characters"). The path
        # itself is left alone — only the ?query part is encoded.
        if "?" in route:
            from urllib.parse import quote
            path, _, qs = route.partition("?")
            route = path + "?" + quote(qs, safe="=&%")
        return self.get(route, timeout=120)


def clock_moved(decision_tick: Any, fresh: Any) -> int | None:
    """The fresh tick when it has moved off the decision tick, else None.

    The stale-plan guard's predicate. An action that unpauses the
    game (a build/task wait) advances the clock past the snapshot
    the model decided on; the rest of that tick's plan is then
    planned against a world that no longer exists (live 2026-12-06:
    build_workshop ran the fort 9,973 ticks; the following brew was
    then refused on a truthful 0-plant state). A tick this driver
    cannot read — missing, None, a string, a bool, zero — never
    reports a move: the guard fails open, so a failed snapshot read
    can never silently drop a real action.
    """
    if not isinstance(fresh, dict):
        return None
    now = fresh.get("tick")
    if not isinstance(now, int) or isinstance(now, bool) or now <= 0:
        return None
    if not isinstance(decision_tick, int) \
            or isinstance(decision_tick, bool) or decision_tick <= 0:
        return None
    return now if now != decision_tick else None


# FreePiClient lives in the package now (dfagent_harness.freepi)
# so the daemon's diary writer can use the same model.
from dfagent_harness.freepi import (  # noqa: E402
    FreePiClient, ModelMismatchError)
from dfagent_harness.freeinference import (  # noqa: E402
    API_KEY_PATH, FreeInferenceClient, cost_usd as fi_cost_usd)
# The evaluation manifest reads these off the run log; the driver
# is the only thing that can record them at run time.
from dfagent_harness.evaluation import (  # noqa: E402
    PROTOCOL_VERSION, current_harness_commit)


def parse_suggestion(text: str | None) -> tuple | None:
    """Parse the snapshot's free-text suggestion into something the
    driver can run. Returns ("task", name), ("query", route),
    ("action", name, kwargs), or None when the suggestion names
    nothing runnable.

    Only the suggestion's PRIMARY action counts: the one the
    leading "Suggested action:" clause names first. A later
    subordinate mention must never be mistaken for the action —
    the still-build suggestion ends "Only then run the brew task.",
    and the old unanchored regex matched that trailing clause and
    drove task:brew on a fort with no still (the mock runs of
    2026-11-27, three times). An explicit raw action WITH its
    parameters in the primary clause ("build_workshop kind=still
    at 94, 107, 175") IS runnable — without it the scripted
    baseline could never start S0 (no still, suggestion always
    the build, route idled every tick: live 2026-12-14, 26 idle
    ticks, zero actions). The same action WITHOUT a site is not
    runnable (build_workshop requires pos) and returns None, as
    does a gathering fix — a missed action is visible in the log;
    a wrong one silently drives a dead end.
    """
    if not text:
        return None
    import re
    head = text
    prefix = "Suggested action:"
    if prefix in text:
        head = text.split(prefix, 1)[1]
    head = head.strip()
    m = re.match(r"run the (\w+) task", head)
    if m:
        return ("task", m.group(1))
    m = re.match(r"query unit (\d+)", head)
    if m:
        return ("query", f"/v1/unit/{m.group(1)}")
    primary = head.split("Only then", 1)[0]
    # Explicit primary actions with all required params named in
    # the suggestion text (live-observed shapes, 2026-12-14):
    # build_workshop kind=still at x, y, z /
    # create_stockpile category=food at x, y, z (5x5) /
    # build_farm_plot at x, y, z. Anything less explicit (no
    # site, gathering prose) stays None.
    m = re.search(r"build_workshop kind=([a-z_]+) at "
                  r"(-?\d+), (-?\d+), (-?\d+)", primary)
    if m:
        return ("action", "build_workshop",
                {"kind": m.group(1),
                 "pos": [int(m.group(2)), int(m.group(3)),
                         int(m.group(4))]})
    m = re.search(r"create_stockpile category=([a-z_]+) at "
                  r"(-?\d+), (-?\d+), (-?\d+)", primary)
    if m:
        return ("action", "create_stockpile",
                {"category": m.group(1),
                 "pos": [int(m.group(2)), int(m.group(3)),
                         int(m.group(4))]})
    m = re.search(r"build_farm_plot at "
                  r"(-?\d+), (-?\d+), (-?\d+)", primary)
    if m:
        # build_farm_plot takes x/y/z, not pos (live transport
        # failure 2026-12-14 when pos was sent).
        return ("action", "build_farm_plot",
                {"x": int(m.group(1)), "y": int(m.group(2)),
                 "z": int(m.group(3))})
    return None


def fallback_succeeded(kind: str, res: object) -> bool:
    """Whether a stall-fallback result counts as progress (R2-25).

    A task fallback succeeds only on an explicit boolean
    ``ok: True``: ``ok: False`` means the task ran but its
    verification failed, so nothing was achieved and resetting
    the stall counter would hide the stall exactly as an errored
    fallback did. A malformed result (non-dict, missing ``ok``,
    or a non-boolean ``ok`` such as ``1``/``"true"``) is not
    evidence of progress either. A query fallback carries no
    ``ok`` field — its result is the queried record — so a
    completed dict result is the success signal there; anything
    else is malformed.
    """
    if not isinstance(res, dict):
        return False
    if kind in ("task", "action"):
        return res.get("ok") is True
    if kind == "query":
        return True
    return False


def diary_decision_text(name: str, kwargs: dict,
                        workshop_kind: str | None = None
                        ) -> str | None:
    """One model action as a diary decision phrase ("build a Still
    at (95, 108, 175)"). Plain words, not the action name — the
    diary renders "I decided to <phrase>." Every current action is
    mapped here; an unmapped action returns None and the caller
    skips it (a diary phrase must be a clean action phrase — the
    old fallback of "name k=v" leaked raw kwargs into the diary).
    A None return is a signal to add the mapping, not to patch
    around it. ``workshop_kind`` (from the queue_job result
    detail, e.g. "Carpenters") names the workshop the job was
    queued at — the feed groups queued jobs by workshop, and a
    bare "building #7" is not a workshop the diary can name.
    Without it the phrase falls back to "building #N"."""
    kind = str(kwargs.get("kind", ""))
    pos = kwargs.get("pos")
    pos_txt = f" at {tuple(pos)}" if pos else ""
    if name == "build_workshop":
        return f"build a {kind or 'workshop'}{pos_txt}"
    if name == "queue_job":
        count = kwargs.get("count", 1)
        if workshop_kind:
            at = (f"the {workshop_kind} workshop "
                  f"#{kwargs.get('building_id', '?')}")
        else:
            at = f"building #{kwargs.get('building_id', '?')}"
        return (f"queue {kwargs.get('job', 'a job')} "
                f"x{count} at {at}")
    if name == "labor_toggle":
        on = kwargs.get("on", True)
        return (f"{'enable' if on else 'disable'} "
                f"{kwargs.get('labor', 'a labor')} labor on "
                f"{kwargs.get('unit_name', 'a dwarf')}")
    if name == "create_stockpile":
        return (f"create a {kwargs.get('category', 'food')} "
                f"stockpile{pos_txt}")
    if name == "create_zone":
        return (f"create a {kwargs.get('zone_type', 'meeting_area')} "
                f"zone{pos_txt}")
    if name == "designate_gather":
        return "gather plants"
    if name == "designate_chop":
        return "chop trees"
    if name == "designate_dig":
        box = kwargs.get("box") or []
        at = f" at {tuple(box[:3])}" if len(box) >= 3 else ""
        mode = kwargs.get("mode", "")
        if mode in ("", "dig"):
            return f"dig{at}".strip()
        return f"dig a {mode}{at}".strip()
    if name == "dig_to_completion":
        box = kwargs.get("box") or []
        at = f" at {tuple(box[:3])}" if len(box) >= 3 else ""
        return f"dig a {kwargs.get('mode', '')}{at}".strip()
    if name == "build_furniture":
        return f"build {kind or 'furniture'}{pos_txt}"
    if name == "build_farm_plot":
        if not pos_txt and kwargs.get("x") is not None:
            pos_txt = (f" at ({kwargs.get('x')}, "
                       f"{kwargs.get('y')}, {kwargs.get('z')})")
        return f"build a farm plot{pos_txt}"
    if name == "deconstruct_building":
        return (f"deconstruct building "
                f"#{kwargs.get('building_id', '?')}")
    if name == "manager_order_create":
        return (f"order {kwargs.get('job_type', 'an order')} "
                f"x{kwargs.get('amount', 1)} from the manager")
    if name == "manager_order_remove":
        return (f"remove manager order "
                f"#{kwargs.get('order_id', '?')}")
    if name.startswith("task:"):
        return f"run the {name[len('task:'):]} task"
    return None


def decision_phrase_from_log(rec: dict) -> str | None:
    """A log action record's diary phrase, for the retry path.
    Prefers the phrase the driver logged (future logs carry it);
    a log without one rebuilds from params; a queue_job with
    neither rebuilds from the result reason ("queued make_barrel
    x4 on building #7 (jobs [89, 90, 91, 92])"), because the
    bare-params rebuild loses the job, the count, and the
    workshop and renders every queue_job as the same degenerate
    "queue a job x1 at building #?" (run 064517: four different
    jobs deduped to one beat, entry wrote "queued a single
    job"). The kind name is lost in that fallback — the building
    number is the grouping key, and the live path still names
    the workshop."""
    phrase = rec.get("phrase")
    if isinstance(phrase, str) and phrase:
        return phrase
    name = rec.get("name", "")
    params = rec.get("params") or {}
    if name == "queue_job" and not params:
        import re as _re
        m = _re.search(r"queued (\S+) x(\d+) on building #(\d+)",
                       str(rec.get("reason") or ""))
        if m:
            job, count, bid = m.groups()
            return f"queue {job} x{count} at building #{bid}"
    return diary_decision_text(name, params)


def _stocks_from_text(text: str) -> dict:
    """The stocks/population numbers out of rendered text. One
    core for both parsers below (they were two copies of the same
    regexes). The numbers live in the 'Stocks: drink 38, food 32,
    wood 124, stone 0, ...' line and the 'N citizens' line; the
    diffed 'stocks: unchanged (drink 35, ...)' one-liner matches
    the same regex. Missing values stay absent (never guessed)."""
    import re as _re
    out: dict = {}
    if not text:
        return out
    m = _re.search(r"drink (\d+), food (\d+), wood (\d+), "
                   r"stone (\d+)", text)
    if m:
        for key, val in zip(("drink", "food", "wood", "stone"),
                            m.groups()):
            out[key] = int(val)
    m = _re.search(r"(\d+) citizens", text)
    if m:
        out["population"] = int(m.group(1))
    return out


def parse_snapshot_stocks(sections: dict | None) -> dict:
    """Start/end stocks from a snapshot's sections (the diary's
    opening/closing numbers). The sections carry the numbers in
    both forms — the full "Stocks: drink 35, food 32, ..." line and
    the diffed "stocks: unchanged (drink 35, ...)" one-liner — so
    one regex covers both. Population comes from the status section
    the same way."""
    if not sections:
        return {}
    stocks = str((sections or {}).get("stocks", ""))
    status = str((sections or {}).get("status", ""))
    return _stocks_from_text(stocks + "\n" + status)


def parse_snapshot_stocks_text(text: str) -> dict:
    """Stocks from a snapshot's rendered text. The run log's
    snapshot records carry only the text (no sections), so the
    retry path cannot use parse_snapshot_stocks — it posted {}
    and the feed fell back to a stale trend sample for the
    opening number (run 064517: the retry's entry said "drink
    down to 33 from 39" when the live run-start number was 38)."""
    return _stocks_from_text(text)


def parse_snapshot_stocks_any(snap: dict | None) -> dict:
    """Stocks from a snapshot by whatever it carries: the rendered
    text first, the sections as fallback. The live path and the
    retry path both use this, so they read the same numbers the
    same way — the retry used to inline this text-or-sections
    choice and the live path used sections only, which is how the
    two drifted apart."""
    if not snap:
        return {}
    return (parse_snapshot_stocks_text(snap.get("text") or "")
            or parse_snapshot_stocks((snap or {}).get("sections")))


def parse_fort_name(snap: dict | None) -> str:
    """The fort name from a snapshot ("Erushtathtat, 125-04-02 ..."
    in the header line, or "header: unchanged (Erushtathtat,
    125-04-02)." when diffed). Empty when it cannot be found."""
    import re as _re
    if not snap:
        return ""
    text = str(snap.get("text", "")) or str(
        (snap.get("sections") or {}).get("header", ""))
    m = _re.search(r"([A-Z][\w ]*?),\s*\d+-\d+-\d+", text)
    return m.group(1).strip() if m else ""


def render_regrounding(summary: Any, goals: Any,
                       threads: Any) -> str:
    """Run-start re-grounding, rendered for the tick-1 prompt
    (R3-P0-3). Names the previous run's open problems and recent
    failures, pulled from the journal/store — so the run does not
    start amnesiac. All three inputs are server/store data, so
    every shape is validated defensively: a wrong type renders as
    "nothing there", never raises. Each group is capped at 5 lines
    (with an "and N more" tail) so a long history cannot flood the
    prompt. An empty grounding still renders one line — it proves
    the pull happened and tells the model there is no baggage."""
    def _short(value: Any, limit: int = 150) -> str:
        return str(value or "")[:limit].strip()

    def _items(value: Any) -> list[dict]:
        if not isinstance(value, list):
            return []
        return [v for v in value if isinstance(v, dict)]

    lines = ["--- WHERE THE LAST RUN LEFT OFF (re-grounding) ---",
             "What the journal and the store say about the fort "
             "before this run started. Treat this as prior context, "
             "not as today's news: do not re-report it as something "
             "that just happened, and check the observation before "
             "acting on a problem — it may already be fixed."]
    shown = 0

    # Open problems: goals the journal still lists as not done.
    open_goals = [g for g in _items(goals) if not g.get("done")]
    if open_goals:
        lines.append("Open problems (goals not done):")
        for g in open_goals[:5]:
            name = _short(g.get("name") or "unnamed goal")
            expr = _short(g.get("expression") or "")
            task = _short(g.get("task") or "")
            tail = f" — {expr}" if expr else ""
            tail += f" (task: {task})" if task else ""
            lines.append(f"- {name}{tail}")
            shown += 1
        if len(open_goals) > 5:
            lines.append(f"- ...and {len(open_goals) - 5} more")

    # Recent failures: decisions the journal records as not ok.
    failures = []
    if isinstance(summary, dict):
        failures = _items(summary.get("failures"))
    if failures:
        lines.append("Recent failures (last run):")
        for f in failures[:5]:
            decision = _short(f.get("decision") or f.get("action")
                              or "a decision")
            result = _short(f.get("result") or "")
            tail = f" — {result}" if result else ""
            lines.append(f"- {decision}{tail}")
            shown += 1
        if len(failures) > 5:
            lines.append(f"- ...and {len(failures) - 5} more")

    # Recent deaths, from the store.
    deaths = []
    if isinstance(summary, dict):
        deaths = _items(summary.get("deaths"))
    if deaths:
        lines.append("Recent deaths:")
        for d in deaths[:5]:
            who = _short(d.get("name") or
                         f"unit {d.get('unit_id', '?')}")
            cause = _short(d.get("cause") or "unknown cause")
            lines.append(f"- {who}: {cause}")
            shown += 1
        if len(deaths) > 5:
            lines.append(f"- ...and {len(deaths) - 5} more")

    # Trends running out: a stock with <= 2 days left at the
    # current burn is an open problem, not background.
    trends = {}
    if isinstance(summary, dict):
        raw = summary.get("trends")
        trends = raw if isinstance(raw, dict) else {}
    low = []
    for metric, vals in trends.items():
        if not isinstance(vals, dict):
            continue
        days = vals.get("days_remaining")
        if isinstance(days, (int, float)) and days <= 2:
            low.append((str(metric), vals.get("latest"), days))
    if low:
        lines.append("Running low:")
        for metric, latest, days in sorted(low)[:5]:
            lines.append(f"- {metric}: {latest} left, "
                         f"~{days} day(s) at current burn")
            shown += 1

    # Active threads: wounded / stressed / strange-mood dwarves
    # and unmet needs, from the store's per-dwarf samples.
    thread_items = _items(threads)
    if thread_items:
        lines.append("Open threads:")
        for t in thread_items[:5]:
            subject = _short(t.get("subject") or "a dwarf")
            kind = _short(t.get("kind") or "")
            detail = _short(t.get("detail") or "")
            since = _short(t.get("since") or "")
            tail = f" — {detail}" if detail else ""
            if since:
                when = ("first recorded " if t.get("first_sighting")
                        else "since ")
                tail += f" ({when}{since})"
            lines.append(f"- {subject}: {kind}{tail}")
            shown += 1
        if len(thread_items) > 5:
            lines.append(f"- ...and {len(thread_items) - 5} more")

    if shown == 0:
        lines.append("Nothing open: no unfinished goals, no recent "
                     "failures, no recent deaths, no open threads. "
                     "The last run left the fort clean.")
    return "\n".join(lines)


def build_diary_body(*, start_tick: int, year: int, fort_name: str,
                     decisions: list, stocks_start: dict,
                     stocks_end: dict, citizens: list,
                     citizens_start: list) -> dict:
    """The POST /v1/control/diary body — the single source of
    truth for it. The live driver (_write_diary) and the retry
    script (retry_diary.py) both build this body; they used to
    each carry their own copy of the dict literal, and the copies
    had already diverged (the live path gained the fresh-citizens
    fix, the retry path did not; the retry gained the text-first
    stocks fallback, the live path did not). The callers differ
    only in where their inputs come from — live state versus a
    reconstructed run log — so every input is a parameter and the
    assembly lives here exactly once. ``day_start_tick`` is the
    day boundary the run started on (start_tick floored to the
    day), which is the date the entry is filed under."""
    return {
        "day_start_tick": (start_tick // TICKS_PER_DAY * TICKS_PER_DAY),
        "year": year,
        "fort_name": fort_name,
        "decisions": decisions,
        "stocks_start": stocks_start,
        "stocks_end": stocks_end,
        "citizens": citizens,
        "citizens_start": citizens_start,
        "tick_start": start_tick,
    }


def _snapshot_citizens(snap: dict | None) -> list[dict]:
    """The citizen records from a snapshot's units section
    (sections['units']['citizens']), for the diary feed's
    per-dwarf samples. [] when the snapshot carries none (the
    units section may be diffed away on a later tick)."""
    if not snap:
        return []
    units = (snap.get("sections") or {}).get("units") or {}
    # A diffed-away section is a STRING ("unchanged ..."), not a
    # dict — .get on it raises AttributeError and killed the diary
    # write at the end of run #15 (the run itself had completed
    # the day). A non-dict units section carries no citizens.
    if not isinstance(units, dict):
        return []
    citizens = units.get("citizens") or []
    return [c for c in citizens if isinstance(c, dict)]


class M1Driver:
    def __init__(self, args):
        self.args = args
        url, token_path = resolve_target(args)
        self.daemon = DaemonClient(base=url, token_path=token_path)
        # No model client for --mock or --scripted: neither route
        # calls a model (mock runs the suggestion as a plumbing
        # test; scripted runs it as the baseline).
        provider = getattr(args, "provider", "freepi")
        if args.mock or getattr(args, "scripted", False):
            self.model = None
        elif provider == "freeinference":
            # --model still defaults to the Free Pi model id; on
            # this provider that means "not specified", so use the
            # FreeInference default (qwen3.6-35b). An explicit
            # --model is respected as given. args.model is written
            # back so the run-start record and the model fallback
            # in _call_model log the model that actually ran.
            model = (FREEINFERENCE_DEFAULT_MODEL
                     if args.model == DEFAULT_MODEL else args.model)
            args.model = model
            self.model = FreeInferenceClient(model)
        else:
            self.model = FreePiClient(args.model)
        self.out = Path(args.out)
        self.out.parent.mkdir(parents=True, exist_ok=True)
        self.start_tick: int | None = None
        self.end_tick: int | None = None
        self.tick_no = 0
        # The first tick_no this run decides on: 1 for a fresh
        # run, the continued tick_no + 1 for a --resume run (the
        # re-grounding text renders on the run's FIRST tick, not
        # tick 1 of the log). Set in run(); 1 until then.
        self._first_tick_no = 1
        # True once run() has taken the --resume branch: the
        # run-start wealth/citizens samples are not re-logged.
        self._resumed = False
        self.stall_ticks = 0
        self.consecutive_model_failures = 0
        self.consecutive_snapshot_failures = 0
        self.query_results: list[str] = []
        self.catalog_text: str | None = None
        self.actions_taken = 0
        self.idle_ticks = 0
        # FreeInference spend for this run (Mikey, 2026-11-28:
        # per-run, per-model cost, FreeInference only). Accrued
        # per model call in _model_call; printed at exit.
        self._fi_cost_usd = 0.0
        # The run's own record for the diary (POST /v1/control/diary
        # at day-complete run end): the model's decisions in order,
        # each with its reason and outcome, plus the start snapshot
        # (for the day's opening stocks + fort name). The daemon's
        # planner loop is paused during M1 runs, so these decisions
        # are not in the Journal and no trend samples are taken for
        # the run's day — without this record the diary entry would
        # say 'a quiet day' for a day the model acted on.
        self.diary_decisions: list[dict] = []
        self.snap0: dict | None = None
        # The run-start citizens from a fresh full collect (fetched
        # in run() once pre-flight passes, while the game is paused).
        # The snapshot's units section is usually diffed away by run
        # end, and snap0's can be stale — the fresh collect is the
        # diary feed's run-start per-dwarf sample. None until fetched.
        self.citizens_start_fresh: list[dict] | None = None
        # Outcomes of the previous tick's actions, fed back to the
        # model in the next prompt so it learns from failures (a
        # wrong action name, a missing parameter, a verification
        # failure) instead of repeating them blind.
        self.last_action_results: list[str] = []
        # Throughput D: when the model proposes more than the cap,
        # the dropped tail is logged per action and this note is
        # appended to the next prompt's outcomes section (rendered
        # by _prompt, cleared there). Empty when nothing was
        # dropped — the model is never told about a drop that did
        # not happen.
        self.dropped_action_note: str = ""
        # RR4-9: run-long failure memory, signature -> record
        # (name, params, reason, failures, last_turn). Rendered
        # in every prompt (except guidance-off D) and consulted
        # before execution to drop unchanged repeats inside
        # REPEAT_SUPPRESS_TURNS. A success clears its signature.
        self.failure_memory: dict[str, dict] = {}
        # Run-start re-grounding text (R3-P0-3): rendered once in
        # run() from the journal/store, shown to the model only on
        # tick 1. None until _reground() runs.
        self.regrounding_text: str | None = None
        # Calibrated game-tick rate (ticks per wall second), used by
        # _advance_clock. Starts at a measured-typical 200/s and is
        # re-estimated from every window actually run. The old
        # initial value (50/s) was far below the real rate
        # (~265-350/s on this fort), so the FIRST window overshot
        # ~10x and M1 run #9 ended after a single action tick
        # (100800 -> 102392 for a 150-tick window). The cap was
        # raised to 400, then to 1000: M1 run #11 advanced ~409
        # ticks per 150-tick window, so the real rate on this fort
        # is ~550/s and a 400 cap can never learn it. The minimum
        # sleep is 0.25 s (was 0.5 s) — at 550/s a 0.5 s floor alone
        # is a ~275-tick window.
        self._tick_rate = 400.0
        # Periodic quicksave (year-run-save-strategy): the game
        # tick the next mid-run quicksave is due at, set in run()
        # once the start tick is known (start + interval). None
        # disables mid-run quicksaves (interval 0). Verdicts of
        # every quicksave this run attempted, for the run log.
        self._next_quicksave_tick: int | None = None
        self.quicksaves: list[dict] = []

    def _log(self, kind: str, **fields) -> None:
        rec = {"ts": datetime.now(timezone.utc).isoformat(),
               "tick_no": self.tick_no, "kind": kind, **fields}
        log_line(self.out, rec)
        print(f"[m1 tick {self.tick_no} {kind}] "
              + json.dumps(fields)[:300], flush=True)

    def _fetch_fresh_citizens(self, when: str) -> list[dict]:
        """Full citizen records from a fresh collect, for the diary
        feed's per-dwarf samples. Best-effort: a failed fetch logs
        and returns [] (the caller falls back to the snapshot's
        citizens, which are usually empty when the units section is
        diffed away). Never raises — a diary sample must not fail
        the run."""
        try:
            citizens = self.daemon.units_citizens()
        except Exception as exc:  # noqa: BLE001 - best-effort
            self._log("diary_citizens", when=when, error=str(exc)[:200])
            return []
        self._log("diary_citizens", when=when, count=len(citizens))
        return citizens

    def _fetch_wealth(self, when: str) -> dict | None:
        """Fortress value from a fresh collect, for the scoring
        system (GOAL.md item 15). Best-effort: a failed fetch logs
        and returns None (the score's wealth dimension is neutral
        without both readings, and the CLI accepts explicit
        --wealth-start / --wealth-end). Never raises — a wealth
        sample must not fail the run."""
        try:
            res = self.daemon.wealth()
        except Exception as exc:  # noqa: BLE001 - best-effort
            self._log("wealth", when=when, error=str(exc)[:200])
            return None
        self._log("wealth", when=when,
                  fortress_value=res.get("fortress_value"),
                  created_value=res.get("created_value"),
                  item_count=res.get("item_count"))
        return res

    def _write_diary(self, snap: dict) -> None:
        """Write the diary entry for the completed day (POST
        /v1/control/diary). The daemon's planner loop is paused
        during M1 runs, so its day-boundary trigger never fires —
        without this call no diary.md entry is ever written for an
        M1 day (2026-11-27: zero entries existed). Best-effort: a
        failed diary write is logged, never fatal to the run. Mock
        runs skip it (their decisions are the harness's, not the
        model's)."""
        if getattr(self.args, "noop", False):
            self._log("diary", skipped="noop run")
            return
        if getattr(self.args, "scripted", False):
            # A scripted run takes real actions but no model is
            # involved; the diary writer is a model call, so a
            # scripted baseline stays model-free end to end.
            self._log("diary", skipped="scripted run")
            return
        if self.args.mock:
            self._log("diary", skipped="mock run")
            return
        if self.start_tick is None:
            self._log("diary", error="no start tick recorded")
            return
        date = (self.snap0 or {}).get("date") or ""
        try:
            year = int(str(date).split("-")[0])
        except (ValueError, IndexError):
            year = 0
        # The run-end citizens and the run-start citizens are
        # the feed's per-dwarf samples: the server records them
        # so the diary feed can diff what changed for each dwarf
        # across the run's day. They come from a fresh full
        # units collect, NOT the snapshot: the final snapshot's
        # units section is usually diffed to a one-liner string
        # ("unchanged ..."), which carries no citizens — and
        # snap0's can be stale from a previous daemon instance.
        # With no samples the feed has no dwarf facts for the
        # day and the AI fills the gap from old entries (run
        # #17: Olon credited as the brewer; the brewer is
        # Mestthos). The snapshot citizens are only a fallback
        # when the fresh fetch fails.
        body = build_diary_body(
            start_tick=self.start_tick,
            year=year,
            fort_name=parse_fort_name(self.snap0),
            decisions=self.diary_decisions,
            stocks_start=parse_snapshot_stocks_any(self.snap0),
            stocks_end=parse_snapshot_stocks_any(snap),
            citizens=(self._fetch_fresh_citizens("end")
                      or _snapshot_citizens(snap)),
            citizens_start=(self.citizens_start_fresh
                            if self.citizens_start_fresh is not None
                            else _snapshot_citizens(self.snap0)),
        )
        try:
            res = self.daemon.post("/v1/control/diary", body)
            self._log("diary", ok=res.get("ok"), date=res.get("date"),
                      path=res.get("path"))
        except Exception as exc:
            self._log("diary", error=str(exc)[:300])

    # The catalog cap: the compact catalog (no full docstrings)
    # is ~27.7K chars for 22 actions plus the composed tasks
    # (measured 2026-11-30 at base f2375ba). The old 20000 cap
    # silently dropped EIGHT actions from the end of the
    # alphabetically sorted list — suspend_job, set_farm_crop,
    # resume_job, queue_job, pull_lever, manager_order_remove,
    # manager_order_create, link_lever — while the prompt still
    # claimed the catalog was complete (info-delivery review L3).
    # The cap is a safety net, not a target: the offline suite
    # asserts the emitted catalog contains every action in
    # ACTIONS, so the cap dropping one is a test failure, not a
    # silent omission. If the catalog ever outgrows the cap, whole
    # actions are dropped (never a mid-string cut), and the
    # omitted actions are named so the model can query for them.
    # The tasks section is never dropped: it is small, and a task
    # is the preferred way to act.
    # The cap lives in dfagent_harness.decision_llm (shared with
    # the live-loop decider); the measured compact size is 37,072
    # chars at 30 actions (2026-12-04), so 38800 leaves ~1.7K
    # headroom. The live decider refuses to play on a truncated
    # catalog; the driver names the omissions instead. (This
    # mirror is dead — _catalog() calls compact_catalog_text(),
    # which reads decision_llm.CATALOG_MAX_CHARS — but it is kept
    # in step so the next reader is not misled.)
    CATALOG_MAX_CHARS = 41000

    def _catalog(self) -> str:
        if self.catalog_text is None:
            from dfagent_harness.decision_llm import (
                compact_catalog_text)
            # One compaction for driver and live loop: the compact
            # catalog, verified as closed JSON inside.
            text, _omitted = compact_catalog_text(
                self.daemon.catalog())
            self.catalog_text = text
        return self.catalog_text

    def _reground(self) -> None:
        """Fetch run-start re-grounding (R3-P0-3): the previous
        run's open problems and recent failures, pulled from the
        journal/store and rendered for the tick-1 prompt. The three
        sources are independent — a failed fetch logs and leaves
        that source empty, never refuses the run (preflight already
        passed). The rendered text is logged whole as a
        "regrounding" record: that record is the auditable proof
        the first tick named the open problems and failures."""
        summary: dict = {}
        goals: list = []
        threads: list = []
        try:
            res = self.daemon.memory_summary()
            if isinstance(res, dict):
                summary = res
        except Exception as exc:  # noqa: BLE001 - best-effort
            self._log("regrounding",
                      error=f"memory summary failed: {exc}"[:200])
        try:
            res = self.daemon.goals_list()
            if isinstance(res, dict) and isinstance(
                    res.get("goals"), list):
                goals = res["goals"]
        except Exception as exc:  # noqa: BLE001 - best-effort
            self._log("regrounding",
                      error=f"goals failed: {exc}"[:200])
        try:
            from dfagent_harness.diary import open_threads
            from dfagent_harness.store import Store
            date = (self.snap0 or {}).get("date") or ""
            try:
                year = int(str(date).split("-")[0])
            except (ValueError, IndexError):
                year = 0
            day_start = 0
            if self.start_tick is not None:
                day_start = (self.start_tick // TICKS_PER_DAY
                             * TICKS_PER_DAY)
            res = open_threads(
                Store(resolve_world_db_path(self.args)),
                day_start, year)
            if isinstance(res, list):
                threads = res
        except Exception as exc:  # noqa: BLE001 - best-effort
            self._log("regrounding",
                      error=f"open threads failed: {exc}"[:200])
        self.regrounding_text = render_regrounding(
            summary, goals, threads)
        self._log("regrounding", text=self.regrounding_text,
                  open_goals=len([g for g in goals
                                  if isinstance(g, dict)
                                  and not g.get("done")]),
                  failures=len(summary.get("failures") or [])
                  if isinstance(summary, dict) else 0,
                  threads=len(threads))

    def _guidance_off(self) -> str | None:
        """The guidance-off group for this run (None = guidance on).
        Read with getattr so older call sites that build an args
        namespace without the flag still work."""
        group = getattr(self.args, "guidance_off", None)
        return group if isinstance(group, str) else None

    def _suggestion_available(self) -> bool:
        """False when the guidance-off group strips the suggestion
        (A or D): the model never sees it, so the stall escalation
        and fallback (both of which point at it) must not run
        either — they would smuggle the ablated guidance back in."""
        return ("suggestion" not in guidance_stripped_sections(
            self._guidance_off()))

    def _record_outcome(self, name: str, kwargs: Any, ok: Any,
                        reason: Any) -> None:
        """RR4-9: fold one executed action's outcome into the
        failure memory. Failure records/refreshes the signature;
        success clears it (the blocking condition evidently
        changed). Never raises on malformed input."""
        memory = getattr(self, "failure_memory", None)
        if not isinstance(memory, dict):
            memory = self.failure_memory = {}
        sig = action_signature(name, kwargs)
        if ok:
            memory.pop(sig, None)
            return
        params = dict(kwargs) if isinstance(kwargs, dict) else {}
        params.pop("count", None)
        row = memory.get(sig) or {"name": name, "params": params,
                                  "failures": 0}
        row["reason"] = str(reason or "")[:300]
        row["failures"] = int(row.get("failures") or 0) + 1
        row["last_turn"] = self.tick_no
        memory[sig] = row

    def _repeat_of_failure(self, name: str, kwargs: Any) -> dict | None:
        """The failure-memory row when this proposal is an
        unchanged repeat of a failure inside the suppression
        window, else None. Guidance-off D disables suppression
        with the rest of the guidance (ablation integrity: the
        bare protocol must stay bare)."""
        if self._guidance_off() == "d":
            return None
        memory = getattr(self, "failure_memory", None)
        if not isinstance(memory, dict):
            return None
        row = memory.get(action_signature(name, kwargs))
        if not isinstance(row, dict):
            return None
        last = row.get("last_turn")
        if not isinstance(last, int):
            return None
        if self.tick_no - last <= REPEAT_SUPPRESS_TURNS:
            return row
        return None

    def _prompt(self, snap: dict) -> list[dict]:
        group = self._guidance_off()
        strip = guidance_stripped_sections(group)
        snap_text = observation_text(snap, strip)
        user_parts = [
            f"--- ACTION CATALOG ---\n{self._catalog()}",
            f"--- OBSERVATION (game tick {snap.get('tick')}) ---\n"
            f"{snap_text}"]
        # Group D is all guidance off: no re-grounding, no query
        # results, no last-turn outcomes, no stall escalation —
        # the bare protocol (snapshot, catalog, actions, events).
        # The other groups keep the driver-added guidance that
        # is not the ablated layer (A strips only the suggestion).
        if group != "d":
            if self.tick_no == getattr(self, "_first_tick_no", 1) \
                    and self.regrounding_text:
                user_parts.append(self.regrounding_text)
            if self.query_results:
                user_parts.append(
                    "--- QUERY RESULTS (from your last turn) ---\n"
                    + "\n".join(self.query_results[-3:]))
                self.query_results = []
            # getattr: offline tests build the driver with __new__
            # and never run __init__, so the note may not exist
            # yet — it is "" (no drop) until run() sets it.
            note = getattr(self, "dropped_action_note", "")
            if self.last_action_results or note:
                # Throughput D: the outcome feedback matches the
                # cap (the last MAX_ACTIONS_PER_TICK lines, one per
                # executed action), and the dropped-actions note
                # rides along as an extra line so the model hears
                # about the drop it cannot see in the outcomes.
                # Group D strips this whole section (see the guard
                # above), so the note never smuggles guidance into
                # the ablated group.
                lines = list(self.last_action_results[
                    -MAX_ACTIONS_PER_TICK:])
                if note:
                    lines.append(note)
                    self.dropped_action_note = ""
                user_parts.append(
                    "--- LAST TURN'S ACTION OUTCOMES ---\n"
                    + "\n".join(lines))
                self.last_action_results = []
            # RR4-9: failure memory renders every turn, not once —
            # the single-turn outcomes above are exactly what the
            # thr-ade repeats fell out of. getattr: offline tests
            # build the driver with __new__ and may not set it.
            mem_lines = failure_memory_lines(
                getattr(self, "failure_memory", None))
            if mem_lines:
                user_parts.append(
                    "--- FAILED ACTIONS THIS RUN — DO NOT REPEAT "
                    "UNCHANGED ---\n"
                    "These already failed. Do not propose the same "
                    "action with the same parameters again: it will "
                    "be dropped without executing. Change the "
                    "parameters to address the failure reason, do "
                    "the unblock step the reason names, or pick a "
                    "different action.\n"
                    + "\n".join(mem_lines))
        if (self.stall_ticks >= STALL_ESCALATE_TICKS
                and self._suggestion_available()):
            user_parts.append(
                "--- ESCALATION ---\n"
                f"You have returned no actions for {self.stall_ticks} "
                "turns in a row. That is not acceptable: a fort always "
                "has something to do. Look at the observation's "
                "suggestion — it names the single most urgent problem "
                "and the exact action to take. Do that action now, "
                "with the parameters the suggestion gives.")
        return [{"role": "system", "content": system_prompt_for(group)},
                {"role": "user", "content": "\n\n".join(user_parts)}]

    def _preflight(self, snap: dict) -> list[str]:
        """GUARD 3 — pre-flight check. Before a run starts, verify:
        game paused, drink >= MIN_DRINK, citizens > 0, daemon loop
        paused. Returns the list of failures (empty = pass). A run
        must never start on a drink-0 or running fort (2026-11-26:
        the game ran free unpaused on drink 0 with no driver).

        Drink and citizens are decided on FRESH collects, never on
        the snapshot text or the /v1/status lite cache. Run #17
        (2026-11-27) was refused on a healthy fort ("drink 0 < 10
        floor" + "citizens 0") because snap0 was assembled against
        stale store baselines from the previous daemon instance and
        the fallback to /v1/status returned the poller's lite zeros
        — the fort was actually drink 38, 7 citizens, paused. A
        gate that decides whether a run starts must read fresh
        state; a fresh collect that fails is reported as
        "unreadable", never as a floor failure on stale data. The
        fresh citizen list is stashed as the diary's run-start
        sample (run() reuses it instead of collecting twice).
        """
        failures: list[str] = []
        # Paused: fresh RPC read via GET /v1/pause. The snapshot
        # cannot answer this — paused_read restores the entry pause
        # state after the collect — and /v1/status is the poller's
        # cached state, which only updates while paused. Both would
        # lie about a running game.
        # The timeout must outlast a collect in flight: the read
        # waits on rpc_lock, and a poller collect holds it ~17 s
        # while a full snapshot collect holds it 26-63 s (measured
        # live 2026-12-06, scratch fort, default 10 s paused
        # interval). The old 15 s timeout starved 5/20 natural
        # reads and 3/3 reads fired inside a collect, refusing a
        # healthy fort as "game not paused (paused=None)". 120 s
        # matches the sibling fresh reads in this function
        # (stocks, citizens); the read still holds rpc_lock, so
        # its freshness semantics are unchanged — it only waits
        # longer for the lock. A genuinely wedged daemon still
        # reports "pause flag unreadable", on the failure path.
        try:
            paused = self.daemon.get(
                "/v1/pause", timeout=PAUSE_TIMEOUT_S).get("paused")
        except Exception as exc:
            failures.append(f"pause flag unreadable: {exc}")
            paused = None
        if paused is not True:
            failures.append(f"game not paused (paused={paused})")
        # Drink: fresh stocks collect (GET /v1/stocks).
        drink: int | None = None
        drink_error: str | None = None
        try:
            drink = self.daemon.stocks_fresh().get("drink_units")
        except Exception as exc:  # noqa: BLE001 - reported, not raised
            drink_error = str(exc)[:200]
        if drink is None:
            failures.append("drink unreadable (fresh stocks collect "
                            f"failed: {drink_error})")
        elif drink < MIN_DRINK:
            failures.append(
                f"drink {drink} < {MIN_DRINK} floor (fresh collect)")
        # Citizens: fresh full units collect.
        citizens: int | None = None
        citizens_error: str | None = None
        try:
            fresh = self.daemon.units_citizens()
            citizens = len(fresh)
            self.citizens_start_fresh = fresh
        except Exception as exc:  # noqa: BLE001 - reported, not raised
            citizens_error = str(exc)[:200]
        if citizens is None:
            failures.append("citizens unreadable (fresh units collect "
                            f"failed: {citizens_error})")
        elif citizens == 0:
            failures.append("citizens 0 (fort dead/empty; fresh collect)")
        if not failures:
            self._log("preflight_fresh", drink=drink,
                      citizens=citizens)
        try:
            loop_paused = self.daemon.daemon_control().get("loop_paused")
        except Exception as exc:
            failures.append(f"daemon loop state unreadable: {exc}")
            loop_paused = None
        if loop_paused is not True:
            failures.append(f"daemon loop not paused "
                            f"(loop_paused={loop_paused})")
        return failures

    def _model_call(self, messages: list[dict]) -> str:
        """One model call attempt, timed and logged as a
        ``model_call`` record (EVALUATION.md driver emission spec):
        prompt/completion/cached tokens from the API's usage
        field, latency, model, requested model, temperature,
        response id. The
        record is per ATTEMPT — a parse retry is a second call
        with its own record. The usage counts are the API's
        (verified live 2026-11-27); when the API omits usage the
        tokens are None, never invented. ``cached_tokens`` is the
        FreeInference usage count (top-level, or under
        ``prompt_tokens_details``); a provider that does not
        report it logs None. On FreeInference the call's $ cost
        is accrued into ``self._fi_cost_usd`` (Mikey, 2026-11-28:
        per-run cost, FreeInference only). A transport error
        raises (the caller's model-failure path) and no record
        is logged for it. A ModelMismatchError from chat_full is
        logged as a distinct ``model_mismatch`` record and
        re-raised, so run() ends the tick through the existing
        model-failure path (the ``model_failure`` record's error
        string starts with ``model_mismatch:``, which scoring
        classifies distinctly)."""
        started = time.monotonic()
        # The Free Pi route streams (freepi.chat_full stream=True)
        # so a wrong-model serve aborts on the first chunk instead
        # of burning the full completion budget (2026-12-06: a
        # mismatched tick-1 call burned 8192 tokens over 157 s
        # before returning no text). FreeInference keeps the
        # non-streaming call — its client has no streaming path.
        try:
            if (getattr(self.args, "provider", "freepi")
                    == "freeinference"):
                res = self.model.chat_full(messages)
            else:
                res = self.model.chat_full(messages, stream=True)
        except ModelMismatchError as exc:
            latency = time.monotonic() - started
            self._log("model_mismatch",
                      requested_model=self.args.model,
                      served_model=exc.served,
                      response_id=exc.response_id,
                      completion_tokens=exc.completion_tokens,
                      latency_s=round(latency, 3))
            raise
        latency = time.monotonic() - started
        usage = res.get("usage") if isinstance(res, dict) else None
        prompt_tokens = completion_tokens = cached_tokens = None
        if isinstance(usage, dict):
            try:
                prompt_tokens = int(usage["prompt_tokens"])
            except (KeyError, TypeError, ValueError):
                prompt_tokens = None
            try:
                completion_tokens = int(usage["completion_tokens"])
            except (KeyError, TypeError, ValueError):
                completion_tokens = None
            try:
                cached_tokens = int(usage["cached_tokens"])
            except (KeyError, TypeError, ValueError):
                cached_tokens = None
            if cached_tokens is None:
                details = usage.get("prompt_tokens_details")
                if isinstance(details, dict):
                    try:
                        cached_tokens = int(details["cached_tokens"])
                    except (KeyError, TypeError, ValueError):
                        cached_tokens = None
        model_id = None
        if isinstance(res, dict):
            model_id = res.get("model") or self.args.model
        temperature = None
        if isinstance(res, dict):
            temperature = res.get("temperature")
        # The response id: the provider-log key, so a later
        # provider-log anomaly matches this exact call by id
        # instead of by duration (runaway guard, 2026-12-02).
        response_id = None
        if isinstance(res, dict):
            response_id = res.get("id")
        self._log("model_call",
                  model=model_id, requested_model=self.args.model,
                  temperature=temperature,
                  response_id=response_id,
                  prompt_tokens=prompt_tokens,
                  completion_tokens=completion_tokens,
                  cached_tokens=cached_tokens,
                  latency_s=round(latency, 3))
        if getattr(self.args, "provider", "freepi") == "freeinference":
            call_cost = fi_cost_usd(model_id, prompt_tokens,
                                    completion_tokens, cached_tokens)
            if call_cost is not None:
                self._fi_cost_usd += call_cost
        content = res.get("content") if isinstance(res, dict) else None
        if not isinstance(content, str):
            raise RuntimeError(
                "model call returned no text content")
        return content

    def _model_decide(self, snap: dict) -> tuple[str, list[dict]]:
        if self.args.mock or getattr(self.args, "scripted", False):
            # Plumbing test only (--mock) / scripted baseline
            # (--scripted): run the snapshot's suggestion (a task or
            # a query), never a raw action. If there is no
            # suggestion, take no action. The scripted baseline is
            # the harness's own checklist applied in order (the
            # suggestion is the attention system's top item each
            # tick), with no model: the floor for "plays the game
            # competently without a model" (EVALUATION.md). The
            # reason string names which route this is, so a run log
            # shows whether the suggestion was run by the mock or
            # by the scripted baseline.
            route = ("scripted" if getattr(self.args, "scripted",
                                            False) else "mock")
            # Under guidance-off A/D the suggestion is stripped
            # from the prompt, so there is nothing to run — the
            # route idles, like a model that was never told what
            # to do.
            if not self._suggestion_available():
                return f"{route}: no suggestion (guidance off)", []
            parsed = parse_suggestion(snap.get("suggestion"))
            if parsed is None:
                return f"{route}: no suggestion", []
            kind, name = parsed[0], parsed[1]
            if kind == "action":
                return f"{route}: suggestion action", [
                    {"action": name, "kwargs": parsed[2],
                     "reason": f"{route} suggestion"}]
            if kind == "task":
                return f"{route}: suggestion task", [
                    {"action": f"task:{name}", "kwargs": {},
                     "reason": f"{route} suggestion"}]
            return f"{route}: suggestion query", [
                {"action": "query", "kwargs": {"route": name},
                 "reason": f"{route} suggestion"}]
        messages = self._prompt(snap)
        text = self._model_call(messages)
        attempts = 0
        while True:
            try:
                # Junk entries the parser skips land in the run
                # log (R3-P2-11), like action_dropped below —
                # never a silent drop.
                reasoning, actions = parse_model_reply(
                    text,
                    on_drop=lambda why: self._log(
                        "action_dropped", name="<malformed>",
                        reason=why[:200], params={}))
            except ValueError as exc:
                # A malformed reply must not burn the turn (Mikey,
                # 2026-11-27): re-prompt in the SAME tick with the
                # specific parse error and ask for just the valid
                # JSON. Bounded: MODEL_PARSE_RETRIES re-prompts,
                # then the ValueError escapes and run() ends the
                # tick through the existing model-failure path.
                # Only a parse error retries here — a transport
                # error from chat() is not caught, so it takes the
                # existing path unchanged.
                attempts += 1
                self._log("model_retry", attempt=attempts,
                          error=str(exc)[:300])
                if attempts > MODEL_PARSE_RETRIES:
                    raise
                messages = messages + [
                    {"role": "assistant", "content": text},
                    {"role": "user", "content":
                        _PARSE_RETRY_PROMPT.format(
                            error=str(exc)[:300])}]
                text = self._model_call(messages)
                continue
            if attempts:
                # A parse that failed and then recovered still
                # counts as a model failure for scoring (score_run
                # counts "model_failure" records), but it does NOT
                # count toward the consecutive-failure cap: the
                # tick succeeded, so run() resets the counter.
                self._log("model_failure",
                          error="parse failed then recovered",
                          recovered=True, attempts=attempts)
            return reasoning, actions

    def _advance_clock(self, target_tick: int, current_tick: int) -> int:
        """Advance the clock to target_tick in slices, re-pausing
        and re-reading the tick between slices. Returns the tick
        reached.

        The advance is a series of server-side calls (POST
        /v1/control/advance-clock), each holding the daemon's RPC
        lock across its whole unpause — no other thread can make
        an RPC call while the game is running. The old three-call
        advance (unpause, sleep client-side, re-pause) left the
        unpause window open, and the poller/guard's RFR reads
        landing in it crashed DF twice (runs #12/#13, double-free
        abort in the DFHack RPC server).

        One open-loop sleep for the whole window overshoots: the
        rate the sleep is computed from is read off a short,
        ramp-affected first window (M1 day run, 2026-12-06: the
        tick-2 advance slept 1.803 s on an 83/s estimate and the
        game ran 218 ticks for a 150 target, +45%; re-measured
        2026-12-06 on scratch with current main: window 2 ran 176
        for 150, +17.3%, while later windows settled at +1-5%).
        Slicing bounds the damage to one slice: each slice is at
        most CLOCK_SLICE_TICKS, the tick is re-read after every
        slice, and the rate is recalibrated per slice, so a bad
        estimate can only overshoot its own slice, never the
        whole window. The tail is landed short when the remainder
        is within one minimum slice (see the CLOCK_* constants
        above); a slice can still overshoot its own chunk by a few
        ticks when the rate jitters, but the re-read bounds the
        total.

        Windows are measured in game ticks, but the tick CANNOT be
        read while the game is running: /v1/status returns the
        poller's cached last_state, and the poller only collects
        while the game is already paused (read safety, world-model
        design §8). Polling /v1/status during the window therefore
        returns the stale pre-unpause tick forever and the loop
        waits the whole deadline — that is what ran the fort 19
        in-game days and hit drink 0 on 2026-11-26. So: estimate
        the wall time from a calibrated tick rate, advance, and
        read the tick from the endpoint's response.
        """
        window = target_tick - current_tick
        if window <= 0:
            return current_tick
        # One minimum slice's worth of ticks at the current rate
        # (rate / 4, rounded up on the truncated rate — a 0.25 s
        # minimum slice), floored and capped: below this remainder
        # a further slice would spend the endpoint's 0.25 s floor
        # and overshoot the tail.
        tolerance = min(CLOCK_MAX_TOLERANCE_TICKS,
                        max(CLOCK_MIN_TOLERANCE_TICKS,
                            (int(self._tick_rate) + 3) // 4))
        reached = current_tick
        first_before = current_tick
        total_sleep = 0.0
        total_unpaused = 0.0
        total_advanced = 0
        slices = 0
        stuck = False
        while reached < target_tick and slices < CLOCK_MAX_SLICES:
            remaining = target_tick - reached
            if remaining <= tolerance:
                break
            chunk = min(remaining, CLOCK_SLICE_TICKS)
            sleep_s = chunk / self._tick_rate
            sleep_s = max(0.25, min(sleep_s, 30.0))
            res = self.daemon.post("/v1/control/advance-clock",
                                   {"sleep_s": sleep_s})
            # The response is untrusted input (an HTTP body): coerce
            # defensively. A non-int advanced counts as 0, which
            # takes the stuck path below (advance check, stop) —
            # the old single-window code did the same. A non-int
            # tick_after cannot be chained: the slice is not
            # counted and the advance stops here, so a lying
            # response can never drive the loop through all 40
            # slices while the game actually runs.
            advanced = res.get("advanced", 0)
            if not isinstance(advanced, int) \
                    or isinstance(advanced, bool):
                advanced = 0
            tick_after = res.get("tick_after", reached)
            if not isinstance(tick_after, int) \
                    or isinstance(tick_after, bool):
                self._log("clock_advance_bad_tick",
                          tick_after=repr(tick_after)[:100])
                break
            # Calibrate the tick rate on the UNPAUSED span, not the
            # sleep: the set_paused round trips run while the game
            # ticks, so advanced / sleep_s overstates the rate (run
            # #12's first window: 803 ticks for a 150 target, rate
            # read as 2141/s and capped at 1000). The server returns
            # unpaused_s; older servers lack it — fall back to sleep_s.
            unpaused_s = res.get("unpaused_s")
            if not isinstance(unpaused_s, (int, float)) \
                    or unpaused_s <= 0:
                unpaused_s = sleep_s
            if advanced > 0 and unpaused_s > 0:
                rate = advanced / unpaused_s
                self._tick_rate = max(10.0, min(1000.0, rate))
            # The server returns its own fresh pre-unpause tick. Logging
            # the driver's `current_tick` instead mixed a pre-action tick
            # with a post-action delta: the M1 run's record read
            # tick_before 109773 + advanced 218 -> tick_after 119964,
            # because a build wait had already moved the fort to 119746.
            # The server's tick_before makes the record consistent.
            raw_before = res.get("tick_before")
            logged_before = (raw_before if isinstance(raw_before, int)
                             and not isinstance(raw_before, bool)
                             else reached)
            if slices == 0:
                first_before = logged_before
            self._log("clock_advance_slice",
                      sleep_s=round(sleep_s, 3),
                      unpaused_s=round(unpaused_s, 3),
                      tick_before=logged_before,
                      tick_after=tick_after,
                      advanced=advanced,
                      rate=round(self._tick_rate, 1))
            total_sleep += sleep_s
            total_unpaused += unpaused_s
            total_advanced += advanced
            slices += 1
            reached = tick_after
            if advanced <= 0:
                # The clock did not move during the slice. A modal
                # dialog freezes the tick even when the pause flag is
                # clear — run the advance check (POST /v1/control/
                # advance): it dismisses a blocking screen
                # programmatically (per the allowlist) or names the
                # blocking screen as a failure, so a modal can never
                # stall a run silently.
                stuck = True
                try:
                    res = self.daemon.post("/v1/control/advance", {})
                    self._log("advance", result=res)
                    print(f"m1: advance check: {res}", flush=True)
                except Exception as exc:
                    self._log("advance_error", error=str(exc)[:300])
                break
        # Every advance is logged (sleep, unpaused span, ticks,
        # rate) so a run-log review can verify the accounting
        # instead of inferring it from snapshot ticks. One summary
        # record per call, with the same fields the single-window
        # record had, plus the slice count and whether a slice
        # stuck — the per-slice records above carry the detail.
        self._log("clock_advance", sleep_s=round(total_sleep, 3),
                  unpaused_s=round(total_unpaused, 3),
                  tick_before=first_before, tick_after=reached,
                  advanced=total_advanced,
                  rate=round(self._tick_rate, 1),
                  slices=slices, stuck=stuck)
        return reached

    # -- periodic quicksave (year-run-save-strategy) --------------
    def _quicksave_and_verify(self, reason: str,
                              tick: int | None = None) -> dict:
        """Request a quicksave and verify it on disk + journal.db.

        The daemon performs the save (POST /v1/control/quicksave,
        as the exit path already does); the verification is the
        driver's own, from ``quicksave_verify``: world.sav mtime
        + the dated backup set on disk, plus the journal.db rows
        since the request. The quicksave status field is never
        the verdict — it is recorded only as ``status_field``
        (informational): the pilot proved it reports ``done``
        while the journal holds the failure. Never raises and
        never ends the run: a failed or unverified save is logged
        loudly and the run continues (ending the run on a save
        failure would itself orphan progress). Returns the
        verdict dict."""
        from dfagent_harness import quicksave_verify as qv

        started = time.monotonic()
        posted_state: Any = None
        verdict: dict[str, Any] = {"verdict": "unverified",
                                    "reason": "",
                                    "new_backup": None,
                                    "world_sav_advanced": False,
                                    "took_s": 0.0}
        try:
            state_dir = getattr(self.args, "state_dir", None)
            if not state_dir:
                verdict["reason"] = (
                    "no --state-dir: df_dir and journal.db cannot "
                    "be resolved, so the quicksave cannot be "
                    "verified")
                raise _QuicksaveUnverified
            state_path = Path(state_dir)
            df_dir_s = qv.read_df_dir_from_state_dir(state_path)
            if not df_dir_s:
                verdict["reason"] = (
                    "df_dir missing or empty in state-dir "
                    "config.json — the pilot's \"\" default "
                    "pointed at a nonexistent worktree path, so "
                    "an empty df_dir reads as unknown, never "
                    "defaulted")
                raise _QuicksaveUnverified
            save_root = Path(df_dir_s) / "data" / "save"
            save_dir = None
            try:
                control = self.daemon.daemon_control()
                if isinstance(control, dict):
                    candidate = control.get("save_dir")
                    if isinstance(candidate, str) and candidate:
                        save_dir = candidate
            except Exception:  # noqa: BLE001 - fallback below
                save_dir = None
            if save_dir is None:
                save_dir = qv.read_save_dir_from_state_dir(
                    state_path)
            if not save_dir:
                verdict["reason"] = (
                    "save dir unknown: daemon status and "
                    "fort-identity.json both silent — refusing "
                    "to verify against a guessed dir (VG-36e)")
                raise _QuicksaveUnverified
            journal_db = state_path / "journal.db"
            before = qv.snapshot_save_state(save_root, save_dir)
            since_wall = time.time()
            try:
                posted = self.daemon.post(
                    "/v1/control/quicksave", {})
            except Exception as exc:  # noqa: BLE001 - verdict below
                verdict["reason"] = (
                    f"quicksave POST failed: {exc}")
                raise _QuicksaveUnverified from exc
            if isinstance(posted, dict):
                posted_state = posted.get("state")
            after, _seen = qv.wait_for_save_signal(
                save_root, save_dir, before,
                journal_db=journal_db, since_wall=since_wall)
            verdict = qv.verify_quicksave(
                save_root, save_dir, journal_db, before, after,
                since_wall)
            # The status field, recorded only as informational:
            # it is never the verdict (it once reported "done"
            # for a save that never landed).
            verdict["status_field"] = posted_state
            verdict["took_s"] = round(time.monotonic() - started, 1)
        except _QuicksaveUnverified:
            verdict["took_s"] = round(time.monotonic() - started, 1)
        except Exception as exc:  # noqa: BLE001 - never kill the run
            verdict = {"verdict": "unverified",
                       "reason": f"verification crashed: {exc}",
                       "new_backup": None,
                       "world_sav_advanced": False,
                       "took_s": round(time.monotonic() - started, 1)}
        self.quicksaves.append(verdict)
        self._log("quicksave", reason=reason, tick=tick,
                  verdict=verdict.get("verdict"),
                  new_backup=verdict.get("new_backup"),
                  world_sav_advanced=verdict.get(
                      "world_sav_advanced"),
                  detail=str(verdict.get("reason", ""))[:300],
                  took_s=verdict.get("took_s"))
        print(f"m1: quicksave [{reason}] verdict="
              f"{verdict.get('verdict')} "
              f"backup={verdict.get('new_backup')} "
              f"took={verdict.get('took_s')}s "
              f"{verdict.get('reason', '')}"[:500], flush=True)
        return verdict

    def run(self) -> int:
        # The daemon loop is paused so the rule-based planner does
        # not also act; the model is the sole decision-maker.
        self.daemon.pause_daemon_loop()
        # Resume mode (--resume LOG): the log is read back BEFORE
        # anything is written to it, and the run is refused
        # (exit 2, nothing appended) when the log is not a single
        # resumable run, the run already ended, or --days disagrees
        # with the log's days_planned. main() already validated
        # the same conditions; run() re-checks because the file
        # may have changed since, and because tests call run()
        # directly. A killed driver never runs its exit path, so
        # the game may be left unpaused mid-advance — resume is
        # recovery, so it pauses the game first and verifies the
        # pause stuck before preflight gates as usual.
        resume_state = None
        resume_path = getattr(self.args, "resume", None)
        if resume_path:
            try:
                resume_state = load_resume_state(resume_path)
            except ValueError as exc:
                print(f"m1: RESUME REFUSED — {exc}", flush=True)
                return 2
            if resume_state["already_complete"]:
                print("m1: RESUME REFUSED — the run in "
                      f"{resume_path} already ended "
                      f"({resume_state['run_end'].get('reason')}); "
                      "nothing left to resume", flush=True)
                return 2
            if self.args.days != resume_state["days_planned"]:
                print("m1: RESUME REFUSED — --days "
                      f"{self.args.days} != the resumed run's "
                      "days_planned "
                      f"{resume_state['days_planned']}",
                      flush=True)
                return 2
            # Same verification as run end (verify_exit_pause):
            # the pause write + read wait out a collect in flight
            # under one budget, with one re-pause retry. The old
            # single 15 s read starved behind rpc_lock exactly
            # like the run-end read did, refusing a healthy resume.
            verdict = verify_exit_pause(self.daemon)
            if verdict["verdict"] != "verified_paused":
                print("m1: RESUME REFUSED — could not verify the "
                      "game paused after the crash "
                      f"({verdict['verdict']}: {verdict['detail']}); "
                      "refusing to resume on a possibly running "
                      "fort", flush=True)
                return 2
            print("m1: resume — game paused after crash, "
                  f"continuing {resume_path}", flush=True)
        # Clear the snapshot diff baselines so the model's FIRST
        # observation is the whole fort in full, not "unchanged"
        # one-liners left over from earlier sessions. Later ticks
        # diff normally.
        try:
            from dfagent_harness.store import Store
            n = Store(resolve_world_db_path(self.args)).clear_snapshots()
            print(f"m1: cleared {n} snapshot baselines", flush=True)
        except Exception as exc:
            print(f"m1: baseline clear failed (continuing): {exc}",
                  flush=True)
        if resume_state is None:
            # The run manifest's reproducibility record
            # (EVALUATION.md driver emission spec): the harness
            # commit and protocol version the run actually ran
            # under, plus the variant (noop / guidance-off group)
            # so a baseline or ablation run is attributable from
            # the log alone. The commit is best-effort (None when
            # git cannot answer); it is never inferred from the
            # checkout at scoring time. A resumed run writes NO
            # second run_start: parse_run_log takes the LAST
            # run_start, and the original is the run's identity.
            self._log("run_start", days=self.args.days,
                      window=self.args.window, model=self.args.model,
                      mock=self.args.mock,
                      noop=getattr(self.args, "noop", False),
                      scripted=getattr(self.args, "scripted", False),
                      guidance_off=self._guidance_off(),
                      harness_commit=current_harness_commit(),
                      protocol_version=PROTOCOL_VERSION,
                      quicksave_every_days=getattr(
                          self.args, "quicksave_every_days",
                          DEFAULT_QUICKSAVE_EVERY_DAYS))
        try:
            snap0 = self.daemon.snapshot(fresh=True)  # cached peek freezes while loop paused (live 2026-12-14)
        except Exception as exc:
            self._log("fatal", error=f"first snapshot failed: {exc}")
            return 2
        self.snap0 = snap0
        if resume_state is not None:
            # Tick continuity: the resumed fort must not have gone
            # backwards (a reload to an older save loses ticks).
            # Forward is expected — the game may have run
            # unobserved between the kill and the re-pause — and
            # the gap is recorded, not hidden. The ORIGINAL
            # start/end ticks stand: the run is scored from them.
            resume_tick = snap0.get("tick") or 0
            if resume_tick < resume_state["last_tick"]:
                print("m1: RESUME REFUSED — tick went backwards: "
                      f"previous segment ended at "
                      f"{resume_state['last_tick']}, the fort now "
                      f"reads {resume_tick} (reloaded to an older "
                      "state?)", flush=True)
                return 2
            self._resumed = True
            self.start_tick = resume_state["start_tick"]
            self.end_tick = resume_state["end_tick"]
            self.tick_no = resume_state["tick_no"]
            self._first_tick_no = resume_state["tick_no"] + 1
            self.actions_taken = resume_state["actions_taken"]
            self.idle_ticks = resume_state["idle_ticks"]
            self.diary_decisions = list(
                resume_state["diary_decisions"])
            self._log("run_resume",
                      resumed_from=str(resume_path),
                      prev_last_tick=resume_state["last_tick"],
                      resume_tick=resume_tick,
                      tick_gap=resume_tick
                      - resume_state["last_tick"],
                      days_planned=resume_state["days_planned"],
                      start_tick=self.start_tick,
                      end_tick=self.end_tick,
                      model=resume_state["model"])
            print(f"m1: resumed — original start_tick "
                  f"{self.start_tick}, end_tick {self.end_tick}, "
                  f"tick continuity {resume_state['last_tick']} -> "
                  f"{resume_tick} "
                  f"(gap {resume_tick - resume_state['last_tick']})",
                  flush=True)
        else:
            self.start_tick = snap0.get("tick") or 0
            self.end_tick = (self.start_tick
                             + int(self.args.days * TICKS_PER_DAY))
            self._first_tick_no = 1
        # Periodic quicksave (year-run-save-strategy): the first
        # one is due one interval after the start tick; each
        # fired save schedules the next from the tick it fired
        # at. 0 disables mid-run quicksaves (the exit quicksave
        # still fires). On a resume the ORIGINAL start tick
        # stands, so the due tick is usually already past and
        # the first post-resume tick saves at once — right for
        # a run that just lost its process to a crash.
        _interval_ticks = quicksave_interval_ticks(
            getattr(self.args, "quicksave_every_days",
                    DEFAULT_QUICKSAVE_EVERY_DAYS))
        self._next_quicksave_tick = (
            self.start_tick + _interval_ticks if _interval_ticks
            else None)
        # snap0 itself stores a fresh baseline, so the tick-1
        # snapshot would diff against it and come back mostly
        # "unchanged" one-liners (the model stalled on exactly that,
        # 2026-11-26). Clear again so tick 1 is full too.
        try:
            from dfagent_harness.store import Store
            n = Store(resolve_world_db_path(self.args)).clear_snapshots()
            print(f"m1: cleared {n} snapshot baselines (post-snap0)",
                  flush=True)
        except Exception as exc:
            print(f"m1: post-snap0 baseline clear failed "
                  f"(continuing): {exc}", flush=True)
        # GUARD 3 — pre-flight. Refuse to start unless the game is
        # paused, drink >= MIN_DRINK, citizens > 0, and the daemon
        # loop is paused. Say which check failed. The game is left
        # paused; the run does not start.
        failures = self._preflight(snap0)
        if failures:
            self._log("preflight_refused", failures=failures)
            print(f"m1: PRE-FLIGHT REFUSED — {'; '.join(failures)}",
                  flush=True)
            return 2
        print("m1: pre-flight OK — game paused, drink >= "
              f"{MIN_DRINK}, citizens > 0, daemon loop paused",
              flush=True)
        # R3-P0-3 — run-start re-grounding: pull the previous run's
        # open problems and recent failures from the journal/store
        # and put them in the tick-1 prompt, so the run does not
        # start amnesiac. Best-effort inside _reground (a failed
        # fetch logs and leaves no section); preflight already
        # passed, so a grounding failure never refuses the run.
        # A noop run has no model to ground, so it skips this; a
        # scripted run has no model either (it follows the
        # suggestion, never the prompt).
        if not getattr(self.args, "noop", False) and not getattr(
                self.args, "scripted", False):
            self._reground()
        # The diary feed's run-start per-dwarf sample: a fresh full
        # units collect now, while the game is paused at the run's
        # start tick. (The snapshot's units section is diffed away
        # by run end, and snap0's can be stale — neither is a
        # reliable sample. See _write_diary.) _preflight already
        # fetched it (the fresh collect that gates the run); reuse
        # it instead of collecting twice. A noop run writes no
        # diary entry, so it takes no sample either — but the
        # scoring system's run-start fortress value is still
        # fetched: the no-op baseline's score needs it.
        if not self.args.mock and not getattr(self.args, "noop", False) \
                and not getattr(self.args, "scripted", False):
            if (self.citizens_start_fresh is None
                    and not getattr(self, "_resumed", False)):
                self.citizens_start_fresh = self._fetch_fresh_citizens(
                    "start")
        if not self.args.mock and not getattr(self, "_resumed", False):
            # The scoring system's run-start fortress value: a fresh
            # collect now, while the game is paused at the run's
            # start tick (same moment as the citizen sample). A
            # noop run still fetches it: the no-op baseline's score
            # needs the wealth change. A resumed run does NOT
            # re-fetch it: parse_run_log takes the LAST "start"
            # wealth, and a mid-run value would overwrite the
            # run's true start wealth.
            self._fetch_wealth("start")
        # getattr: offline tests build the driver with __new__
        # and never run __init__, so _resumed may not exist yet
        # — it is False (a fresh run) until run() sets it.
        if not getattr(self, "_resumed", False):
            # A resumed run writes NO second start_tick record:
            # parse_run_log takes the LAST one, and the original
            # is the run's identity. The run_resume record above
            # carries the resume tick instead.
            self._log("start_tick", start_tick=self.start_tick,
                      end_tick=self.end_tick,
                      date=snap0.get("date"))
        while True:
            self.tick_no += 1
            if (self.args.max_ticks and
                    self.tick_no > self.args.max_ticks):
                self._log("run_end", reason="max_ticks reached")
                return 0
            try:
                snap = self.daemon.snapshot(fresh=True)  # see snap0: non-fresh cache never advances under a paused loop, run never ends
                self.consecutive_snapshot_failures = 0
            except Exception as exc:
                # Mirror the model-failure rule (H1, 2026-11-27):
                # if DF dies while the daemon stays up, every
                # snapshot fails and the old code retried forever
                # (max-ticks is disabled by default). Five
                # consecutive failures end the run non-zero.
                self.consecutive_snapshot_failures += 1
                self._log("tick_error",
                          error=f"snapshot failed: {exc}",
                          consecutive=self.consecutive_snapshot_failures)
                if self.consecutive_snapshot_failures >= 5:
                    self._log("run_end",
                              reason="snapshot failed 5 ticks in a row")
                    return 2
                time.sleep(5)
                continue
            # The observation is logged in full (snapshot text +
            # suggestion) so a run-log review can verify what the
            # model actually saw — M1 run #11 tick 1 idled on "no
            # verified coordinates" and the logs could not say
            # whether the snapshot really lacked them, because only
            # the model's reasoning was recorded.
            self._log("snapshot", text=snap.get("text", ""),
                      suggestion=snap.get("suggestion"))
            tick = snap.get("tick") or 0
            if tick >= self.end_tick:
                self._log("run_end", reason="day complete",
                          tick=tick, end_tick=self.end_tick,
                          actions_taken=self.actions_taken,
                          idle_ticks=self.idle_ticks)
                # The scoring system's run-end fortress value: a
                # fresh collect now, while the game is paused at the
                # run's end tick (same moment as the diary's
                # run-end citizen sample).
                if not self.args.mock:
                    self._fetch_wealth("end")
                self._write_diary(snap)
                return 0
            # Periodic quicksave (year-run-save-strategy): fire
            # mid-run at the stated game-day interval, verified
            # on disk + journal.db. The daemon's periodic path
            # only fires on planner ticks, which never run while
            # the loop is paused for a driver run. A failed or
            # unverified save is logged, never fatal — the loop
            # continues and the next interval retries.
            if self._next_quicksave_tick is not None and \
                    tick >= self._next_quicksave_tick:
                self._quicksave_and_verify("periodic", tick=tick)
                _interval_ticks = quicksave_interval_ticks(
                    getattr(self.args, "quicksave_every_days",
                            DEFAULT_QUICKSAVE_EVERY_DAYS))
                self._next_quicksave_tick = (
                    tick + _interval_ticks if _interval_ticks else None)
            # Fort dead check: parse the citizen count out of the
            # status section. (A plain substring check for
            # "0 citizens" false-positives on "10 citizens".)
            import re as _re
            status = (snap.get("sections") or {}).get("status", "")
            _m = _re.search(r"(\d+) citizens", status)
            if _m is not None and int(_m.group(1)) == 0:
                self._log("run_end", reason="fort dead", tick=tick)
                return 1
            if getattr(self.args, "noop", False):
                # The no-op baseline: never call the model, never
                # act. The fort runs on its own for the day; the
                # score is what happens when nothing is done. The
                # tick still advances the clock like any other.
                self.idle_ticks += 1
                self._log("noop_tick", tick=tick)
                try:
                    self._advance_clock(tick + self.args.window, tick)
                except Exception as exc:
                    self._log("run_end",
                              reason="game unreachable during clock "
                                     f"advance: {exc}")
                    return 1
                continue
            try:
                reasoning, actions = self._model_decide(snap)
                self.consecutive_model_failures = 0
            except Exception as exc:
                self.consecutive_model_failures += 1
                self._log("model_failure",
                          error=str(exc)[:300],
                          consecutive=self.consecutive_model_failures)
                if self.consecutive_model_failures >= 5:
                    self._log("run_end",
                              reason="model failed 5 ticks in a row")
                    return 2
                # A failed model call ends the TICK, not the run:
                # advance the clock a little and try again.
                try:
                    self._advance_clock(tick + self.args.window, tick)
                except Exception as exc:
                    # DF died mid-run (observed 2026-11-26: the
                    # driver crashed with an unhandled RuntimeError
                    # from _advance_clock when DF died). A dead game
                    # ends the RUN cleanly (exit 1); the finally in
                    # main() still re-pauses best-effort.
                    self._log("run_end",
                              reason="game unreachable during clock "
                                     f"advance: {exc}")
                    return 1
                continue
            # Split queries from real actions; queries run first and
            # their results join the next prompt.
            real, queries = [], []
            for a in actions:
                (queries if a["action"] == "query" else real).append(a)
            # Queries past the cap are dropped proposals too:
            # log them like the action cap's tail (R3-P2-11).
            for q in queries[3:]:
                self._log("action_dropped", name="query",
                          reason=("query cap reached (3 per tick); "
                                  + str(q.get("reason", "")))[:200],
                          params=q.get("kwargs") or {})
            for q in queries[:3]:
                route = ""
                try:
                    # Inside the try: the route extraction itself
                    # can raise (a non-dict kwargs once called
                    # .get on a list here, outside the try, and
                    # the AttributeError escaped run() and killed
                    # the run — 2026-11-27, external review C5).
                    # parse_model_reply now validates kwargs, so
                    # this is defence in depth.
                    route = (q.get("kwargs") or {}).get("route", "")
                    res = self.daemon.query(route)
                    self.query_results.append(
                        f"{route} -> {json.dumps(res)[:2000]}")
                    self._log("query", route=route,
                              result=json.dumps(res)[:2000])
                except Exception as exc:
                    self.query_results.append(
                        f"{route} -> ERROR {exc}"[:500])
                    self._log("query", route=route,
                              error=str(exc)[:300])
            # The decision-log window's per-turn record (decision-log
            # design §4.2, step 4): one row per model turn carrying
            # the model's overall reasoning plus the names of the
            # actions this turn attempted (post-cap — what was
            # actually executed, not what was proposed). The
            # per-action model_reason survives on the action
            # records; the top-level reasoning was discarded on
            # action ticks before this. A turn with no reasoning
            # logs "" — never an invented one. Idle turns get the
            # same record with no actions, so the log has a
            # reasoning value on EVERY model turn. The record's
            # tick_no comes from _log (the 1-based turn counter,
            # the same key the snapshot / action / model_call
            # records of this turn carry).
            # Throughput D: the cap slices the model's list. The
            # dropped tail is never silent: each dropped action
            # gets its own action_dropped record (name, reason,
            # params — the same fields the executed actions log),
            # and the count goes into the next prompt's outcomes
            # section as a one-line note, so the model can adapt
            # instead of wondering why nothing happened. The
            # model_turn record below names the executed actions
            # only (post-cap), as before.
            executed = real[:MAX_ACTIONS_PER_TICK]
            dropped = real[MAX_ACTIONS_PER_TICK:]
            for a in dropped:
                self._log("action_dropped", name=a["action"],
                          reason=a.get("reason", "")[:200],
                          params=a.get("kwargs") or {})
            if dropped:
                self.dropped_action_note = dropped_actions_note(
                    len(dropped))
            self._log("model_turn",
                      reasoning=reasoning[:200],
                      actions=[a["action"] for a in executed])
            if not real:
                self.stall_ticks += 1
                self.idle_ticks += 1
                self._log("idle_tick", reasoning=reasoning[:200],
                          stall_ticks=self.stall_ticks)
                if (self.stall_ticks >= STALL_FALLBACK_TICKS
                        and self._suggestion_available()):
                    # Fallback: run the snapshot's suggestion.
                    # Skipped when the suggestion is stripped
                    # (guidance-off A/D): running it would smuggle
                    # the ablated guidance back into the run.
                    parsed = parse_suggestion(snap.get("suggestion"))
                    if parsed is not None:
                        kind, name = parsed[0], parsed[1]
                        self._log("fallback", task_kind=kind, name=name)
                        try:
                            if kind == "task":
                                res = self.daemon.run_task(name)
                            elif kind == "action":
                                res = self.daemon.do_action(
                                    name, parsed[2])
                            else:
                                res = self.daemon.query(name)
                            succeeded = fallback_succeeded(kind, res)
                            res_ok = (res.get("ok")
                                      if isinstance(res, dict)
                                      else None)
                            reason = (str(res.get("reason")
                                          or res.get("detail", ""))
                                      if isinstance(res, dict)
                                      else f"malformed result: {res!r}")
                            self._log("action", name=f"{kind}:{name}",
                                      ok=res_ok,
                                      reason=reason[:200])
                            self.last_action_results.append(
                                f"{kind}:{name} -> "
                                f"{'OK' if succeeded else 'FAILED'}: "
                                f"{reason[:200]}")
                            self._record_outcome(
                                f"{kind}:{name}", {}, succeeded,
                                reason)
                            # The reset fires only when the
                            # fallback actually achieved something
                            # (fallback_succeeded): a task whose
                            # verification failed (ok: False), a
                            # malformed result, or an attempt that
                            # raised all ran nothing useful —
                            # resetting on any of them hid the
                            # stall: the counter restarted at 0,
                            # the escalation vanished for three
                            # turns, and the fallback was not
                            # retried for six more idle ticks
                            # (R2-25). On failure the counter keeps
                            # counting, so the fallback is retried
                            # on the next idle turn and the
                            # escalation stays on. actions_taken
                            # likewise counts only successes.
                            if succeeded:
                                self.actions_taken += 1
                                self.stall_ticks = 0
                        except Exception as exc:
                            self._log("action_error",
                                      name=f"{kind}:{name}",
                                      error=str(exc)[:300])
                            self.last_action_results.append(
                                f"{kind}:{name} -> ERROR: {str(exc)[:200]}")
                            self._record_outcome(
                                f"{kind}:{name}", {}, False, str(exc))
            else:
                self.stall_ticks = 0
                attempted = 0
                for done_count, a in enumerate(executed):
                    # RR4-9: an unchanged repeat of a recent failure
                    # is dropped, not re-executed. Checked here, not
                    # at proposal time, so a duplicate later in the
                    # same turn (first copy just failed) drops too.
                    repeat = self._repeat_of_failure(
                        a["action"], a.get("kwargs") or {})
                    if repeat is not None:
                        self._log(
                            "action_dropped_repeat", name=a["action"],
                            reason=(f"unchanged repeat of a failure "
                                    f"on turn {repeat.get('last_turn')}"
                                    f": {repeat.get('reason', '')}"
                                    )[:300],
                            params=a.get("kwargs") or {})
                        self.last_action_results.append(
                            f"{a['action']} -> DROPPED: unchanged "
                            f"repeat of the turn "
                            f"{repeat.get('last_turn')} failure "
                            f"({str(repeat.get('reason') or '')[:150]}"
                            f") — change the parameters or pick a "
                            f"different action")
                        continue
                    attempted += 1
                    action_started = time.monotonic()
                    try:
                        if a["action"].startswith("task:"):
                            res = self.daemon.run_task(
                                a["action"][len("task:"):],
                                a.get("kwargs") or {})
                        else:
                            res = self.daemon.do_action(
                                a["action"], a.get("kwargs") or {})
                        # The run's diary record: the model's
                        # decisions in order, with reason + outcome.
                        # The daemon's Journal never sees M1 actions
                        # (its loop is paused), so without this the
                        # diary entry for the day would be empty.
                        # An action with no clean diary phrase is
                        # skipped here (logged, so the mapping gap
                        # is visible) rather than rendered as raw
                        # name + kwargs. The phrase is computed
                        # BEFORE the log below, so the log record
                        # carries it: a retry rebuilds the day's
                        # decisions from the log, and rebuilding
                        # from bare params lost the job, the count,
                        # and the workshop — four different queue_job
                        # actions all rendered as "queue a job x1
                        # at building #?", deduped to one beat, and
                        # the entry wrote "queued a single job"
                        # (run 064517).
                        phrase = diary_decision_text(
                            a["action"], a.get("kwargs") or {},
                            workshop_kind=(
                                (res.get("detail") or {}).get(
                                    "building_kind")
                                if a["action"] == "queue_job"
                                else None))
                        self._log("action", name=a["action"],
                                  ok=res.get("ok"),
                                  reason=str(res.get("reason"))[:300],
                                  model_reason=a.get("reason", "")[:200],
                                  params=a.get("kwargs") or {},
                                  phrase=phrase)
                        if phrase is None:
                            self._log("diary_no_phrase",
                                      name=a["action"])
                        else:
                            self.diary_decisions.append({
                                "decision": phrase,
                                "reason": a.get("reason", ""),
                                "action": a["action"],
                                "ok": bool(res.get("ok")),
                                "result": str(res.get("reason") or "")[:300],
                            })
                        self.last_action_results.append(
                            f"{a['action']} -> "
                            f"{'OK' if res.get('ok') else 'FAILED'}: "
                            f"{str(res.get('reason') or res.get('detail', '') or res.get('fix', ''))[:250]}")
                        self._record_outcome(
                            a["action"], a.get("kwargs") or {},
                            res.get("ok"),
                            res.get("reason") or res.get("detail", "")
                            or res.get("fix", ""))
                        self.actions_taken += 1
                    except Exception as exc:
                        self._log("action_error", name=a["action"],
                                  error=str(exc)[:300])
                        self.last_action_results.append(
                            f"{a['action']} -> ERROR: {str(exc)[:250]}")
                        self._record_outcome(
                            a["action"], a.get("kwargs") or {},
                            False, str(exc))
                    # Stale-plan guard: a long action may itself have
                    # advanced the clock (build/task waits unpause the
                    # fort). The remaining actions were planned against
                    # the snapshot the model saw; run them only if the
                    # world has not moved. A failed fresh read fails
                    # open (clock_moved returns None).
                    if done_count >= len(executed) - 1:
                        continue
                    elapsed = time.monotonic() - action_started
                    if elapsed < STALE_ACTION_S:
                        continue
                    moved = None
                    try:
                        fresh = self.daemon.snapshot(fresh=True)
                        moved = clock_moved(tick, fresh)
                    except Exception as exc:
                        self._log("stale_check_error",
                                  error=str(exc)[:300])
                    if moved is None:
                        continue
                    skipped = [x.get("action")
                               for x in executed[done_count + 1:]]
                    self._log("stale_tick", decision_tick=tick,
                              moved_tick=moved, after=a.get("action"),
                              elapsed_s=round(elapsed, 1),
                              skipped=skipped)
                    for x in executed[done_count + 1:]:
                        self._log(
                            "action_skipped", name=x.get("action"),
                            reason=(f"clock moved {tick} -> {moved} "
                                    f"while {a.get('action')} ran — the "
                                    "action was planned against the "
                                    "old state"))
                    self.last_action_results.append(
                        f"{len(skipped)} action(s) skipped: clock moved "
                        f"{tick} -> {moved} during {a.get('action')}")
                    break
                if executed and attempted == 0:
                    # Every proposal was an unchanged repeat: the
                    # turn did no work, so it counts toward the
                    # stall escalation/fallback like an idle turn
                    # instead of resetting it forever.
                    self.stall_ticks += 1
                    self.idle_ticks += 1
            try:
                self._advance_clock(tick + self.args.window, tick)
            except Exception as exc:
                # Same as the model-failure branch above: a DF death
                # ends the run cleanly, never crashes the driver.
                self._log("run_end",
                          reason="game unreachable during clock "
                                 f"advance: {exc}")
                return 1
        # unreachable
        return 0


def verify_exit_pause(daemon,
                      budget_s: float = PAUSE_VERIFY_BUDGET_S,
                      *, now=time.monotonic) -> dict:
    """GUARD 3 at run end (and on resume): pause the game, read
    the flag back fresh, retry the whole write+read once.

    The driver owns the pause state for the run — the daemon loop
    is paused and the driver advanced the clock — so a read that
    comes back unpaused earns a re-pause attempt, never a shrug.
    Every call waits out a collect in flight (PAUSE_TIMEOUT_S
    outlasts the measured ~80 s rpc_lock hold), and the whole
    sequence shares one deadline: each call gets only the time
    left in ``budget_s``, so a retry cannot extend the time a
    wedged daemon holds the exit.

    Returns a verdict dict — the three outcomes are distinct and
    never conflated:

    - ``verified_paused``: a fresh read said ``paused is True``.
      The only outcome that lets the exit quicksave run.
    - ``verified_unpaused``: the last fresh read said
      ``paused is False`` after the final re-pause attempt. The
      game IS still running; say so.
    - ``unverifiable``: no fresh read could be trusted (transport
      error, timeout, a non-bool ``paused``, or the budget ran
      out). The game MAY still be running; say that instead.

    ``attempts`` counts write+read attempts started, ``paused``
    is the last verified bool read (None when none was), and
    ``detail`` names the deciding evidence. A pause write that
    raises does not skip the read: the read is the evidence, and
    a verified-paused read after a failed write is still verified
    (the write error is kept in ``detail``).
    """
    if isinstance(budget_s, bool) \
            or not isinstance(budget_s, (int, float)) \
            or not math.isfinite(budget_s) or budget_s <= 0:
        raise ValueError(f"pause verify budget must be a positive "
                         f"number of seconds, got {budget_s!r}")
    deadline = now() + budget_s
    attempts = 0
    last_paused: bool | None = None
    verdict = "unverifiable"
    detail = "no pause attempt ran"
    for _ in range(2):
        remaining = deadline - now()
        if remaining <= 0:
            detail = (f"pause verify budget ({budget_s:g} s) "
                      "exhausted before a re-pause attempt")
            verdict = "unverifiable"
            break
        attempts += 1
        write_error = None
        try:
            daemon.set_paused(
                True, timeout=min(PAUSE_TIMEOUT_S, remaining))
        except Exception as exc:  # noqa: BLE001 - read still runs
            write_error = str(exc)[:200]
        remaining = deadline - now()
        if remaining <= 0:
            detail = (f"pause verify budget ({budget_s:g} s) "
                      "exhausted during the pause write; the flag "
                      "was never read back")
            if write_error:
                detail += f"; pause write failed: {write_error}"
            verdict = "unverifiable"
            break
        try:
            resp = daemon.get(
                "/v1/pause",
                timeout=min(PAUSE_TIMEOUT_S, remaining))
        except Exception as exc:  # noqa: BLE001 - verdict, not raise
            verdict = "unverifiable"
            detail = f"pause read failed: {str(exc)[:200]}"
            if write_error:
                detail += f"; pause write failed: {write_error}"
            if last_paused is False:
                detail += ("; last verified read was unpaused, "
                           "so the game may still be running")
            continue
        paused = resp.get("paused") if isinstance(resp, dict) \
            else None
        if paused is True:
            last_paused = True
            verdict = "verified_paused"
            detail = "fresh pause read returned paused=True"
            if write_error:
                detail += (f" (pause write reported: "
                           f"{write_error})")
            break
        if paused is False:
            last_paused = False
            verdict = "verified_unpaused"
            detail = ("fresh pause read returned paused=False "
                      "after a pause write")
            if write_error:
                detail += f"; pause write failed: {write_error}"
            continue
        verdict = "unverifiable"
        detail = (f"pause read returned a non-bool paused "
                  f"value: {paused!r}")
        if write_error:
            detail += f"; pause write failed: {write_error}"
        if last_paused is False:
            detail += ("; last verified read was unpaused, "
                       "so the game may still be running")
    return {"verdict": verdict, "attempts": attempts,
            "paused": last_paused, "detail": detail}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=float, default=None)
    # Periodic quicksave (year-run-save-strategy, SCOPE.md §5
    # item 2): game days between mid-run quicksaves, verified on
    # disk + journal.db. Default 7 (pilot-measured: ~18 min wall
    # between saves, 1–9% overhead, at most 7 days lost to a
    # crash). 0 disables mid-run quicksaves; the exit quicksave
    # still fires.
    ap.add_argument("--quicksave-every-days", type=float,
                    default=DEFAULT_QUICKSAVE_EVERY_DAYS)
    ap.add_argument("--window", type=int, default=DEFAULT_WINDOW)
    ap.add_argument("--max-ticks", type=int, default=0)
    ap.add_argument("--mock", action="store_true")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    # Which model provider to call: freepi (DeepSeek via Free Pi,
    # the default) or freeinference (FreeInference, key at
    # ~/.freeinference/api_key.txt). --model still defaults to the
    # Free Pi model id; on freeinference that resolves to
    # qwen3.6-35b unless --model is given explicitly.
    ap.add_argument("--provider", default="freepi",
                    choices=["freepi", "freeinference"])
    ap.add_argument("--out", default=None)
    # Resume mode (year-tier resume story): re-open an existing
    # run log and continue it as ONE run — the original run_start
    # (days_planned, start_tick) stands, only the end extends.
    # --out must name the same file (or be omitted: it defaults
    # to the resume log). --days must match the log (or be
    # omitted: it defaults to the log's days_planned).
    ap.add_argument("--resume", default=None)
    # The no-op baseline (EVALUATION.md): never call the model,
    # never act — the fort runs on its own for the day. Takes
    # precedence over --mock (a mock that never acts is a noop).
    ap.add_argument("--noop", action="store_true")
    # The scripted baseline (EVALUATION.md): no model — each tick
    # runs the snapshot's suggestion, the harness's own checklist
    # applied in order. Takes precedence over --mock for the
    # reason string; --noop still wins over both (it never acts).
    ap.add_argument("--scripted", action="store_true")
    # Guidance ablation (EVALUATION.md Phase 6, HARNESS_ROLE.md
    # §8.1): a = suggestion off, b = briefings/wiki prefetch off
    # (recorded; the driver prefetches neither, so no prompt
    # change), c = "know nothing" off (the model may use its own
    # DF knowledge), d = all guidance off (the bare protocol).
    ap.add_argument("--guidance-off", default=None,
                    choices=list(GUIDANCE_OFF_GROUPS))
    # Which daemon to drive: the live S2 daemon by default (8766 +
    # the S2 state-dir token). Point at scratch with --daemon-url
    # plus --token-path, or --state-dir (derives the token, and
    # the world.db the driver clears/reads, from DIR/token and
    # DIR/world.db). An explicit --token-path beats --state-dir.
    ap.add_argument("--daemon-url", default=None)
    ap.add_argument("--token-path", default=None)
    ap.add_argument("--state-dir", default=None)
    args = ap.parse_args()
    if args.resume is not None:
        # --resume appends to the existing log: --out must name
        # the same file, and --days must match the log (an
        # explicit --days that disagrees is a refusal, not a
        # silent override). Validated here, before the driver
        # starts, and again in run(). An omitted --days means
        # "the log's days_planned", so the default is resolved
        # AFTER this block.
        if args.out is not None and Path(args.out) != Path(
                args.resume):
            print("m1: --resume and --out name different files — "
                  "a resume appends to its own log; pass --out "
                  f"{args.resume} or omit --out", file=sys.stderr)
            return 2
        args.out = str(args.resume)
        try:
            _resume_state = load_resume_state(args.resume)
        except ValueError as exc:
            print(f"m1: cannot resume {args.resume}: {exc}",
                  file=sys.stderr)
            return 2
        if _resume_state["already_complete"]:
            print(f"m1: cannot resume {args.resume}: the run "
                  "already ended "
                  f"({_resume_state['run_end'].get('reason')})",
                  file=sys.stderr)
            return 2
        if (args.days is not None
                and args.days != _resume_state["days_planned"]):
            print(f"m1: --days {args.days} != the resumed run's "
                  "days_planned "
                  f"{_resume_state['days_planned']} — omit --days "
                  "to resume the run as planned", file=sys.stderr)
            return 2
        args.days = _resume_state["days_planned"]
    if args.days is None:
        args.days = 1.0
    if args.out is None:
        ts = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        args.out = str(HARNESS / "logs" / f"m1-{ts}.jsonl")
    if not args.mock and not args.scripted:
        if args.provider == "freeinference" \
                and not API_KEY_PATH.exists():
            print(f"m1: no API key at {API_KEY_PATH} — save your "
                  "FreeInference key there first (0600)",
                  file=sys.stderr)
            return 2
        if args.provider == "freepi" and not JWT_PATH.exists():
            print(f"m1: no JWT at {JWT_PATH} — run the Free Pi device "
                  "flow first", file=sys.stderr)
            return 2
    _, token_path = resolve_target(args)
    if not token_path.exists():
        print(f"m1: no daemon token at {token_path} — start the "
              "daemon first (dfh start)", file=sys.stderr)
        return 2
    driver = M1Driver(args)
    rc = 1
    try:
        rc = driver.run()
    finally:
        # Do NOT resume the daemon loop and do NOT leave the game
        # running. An unattended run burns drink fast: on 2026-11-26
        # a mock run's exit resumed the loop and the fort ran 19
        # in-game days to drink 0 before anyone noticed. Leave the
        # game paused and the loop paused; the parent decides when
        # to resume. GUARD 3 — verify the pause stuck (read it back
        # via GET /v1/pause), waiting out a collect in flight
        # under one budget, with one re-pause retry. The three
        # outcomes are reported distinctly: verified PAUSED,
        # verified UNPAUSED (the game IS still running), and
        # unverifiable (it MAY be). A run that otherwise
        # succeeded does not exit 0 on an unverified pause — a
        # caller (eval_run, a supervisor) must not read a
        # possibly-running fort as a clean finish. An already
        # non-zero rc (refusal, dead fort) is kept, not masked.
        verdict = verify_exit_pause(driver.daemon)
        paused_ok = verdict["verdict"] == "verified_paused"
        if paused_ok:
            print("m1: exit — game verified PAUSED "
                  f"(attempt {verdict['attempts']})", flush=True)
        elif verdict["verdict"] == "verified_unpaused":
            print("m1: exit — WARNING: game verified UNPAUSED "
                  f"after {verdict['attempts']} pause attempts; "
                  "it is still running "
                  f"({verdict['detail']})", flush=True)
        else:
            print("m1: exit — WARNING: pause could not be "
                  f"verified after {verdict['attempts']} pause "
                  "attempts; the game may still be running "
                  f"({verdict['detail']})", flush=True)
        if rc == 0 and not paused_ok:
            rc = 1
        if driver.args.provider == "freeinference" \
                and driver._fi_cost_usd:
            print(f"m1: exit — FreeInference cost "
                  f"${driver._fi_cost_usd:.4f} "
                  f"({driver.args.model})", flush=True)
        # Persist the run's progress. DF dies often (the
        # Resetting-textures abort) and every death wipes the
        # in-memory progress — runs #9/#10 built a still and a
        # stockpile, then a death reloaded the clean 04-01 state
        # and the model had to rebuild them. A successful run end
        # (day complete / max_ticks) saves the fort so the next run
        # starts from the progressed state, not from 04-01. Only
        # on rc 0: a dead or refused run must not overwrite the
        # good save with a bad state. Best-effort — a failed save
        # never changes the exit code.
        if rc == 0 and paused_ok:
            # The exit quicksave, verified on disk + journal.db
            # like the mid-run ones (year-run-save-strategy) —
            # the old bare POST reported success while the pilot
            # proved the save had silently done nothing.
            # Best-effort — a failed save never changes the exit
            # code.
            try:
                driver._quicksave_and_verify("exit")
            except Exception as exc:  # noqa: BLE001 - best-effort
                print(f"m1: exit — WARNING: quicksave failed: {exc}",
                      flush=True)
    return rc


if __name__ == "__main__":
    sys.exit(main())
