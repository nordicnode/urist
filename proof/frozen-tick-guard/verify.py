#!/usr/bin/env python3
"""Live proof for the frozen-tick-guard track (before/after).

Same scratch stack throughout (display :113 / RPC 5013 / daemon
8799 / state dir, never the live daemon 8766 or live fort S2):
the rule decider drives the clean-base fort, then the game tick
is genuinely frozen with a real textviewer viewscreen — the live
liaison-stall shape — opened programmatically
(df.viewscreen_textviewerst:new() + dfhack.screen.show, no
keystrokes; proven by probe_textviewer: focus 'textviewer', tick
frozen with the pause flag CLEAR, dismiss_current thaws it).
The dialog gate is held off by the kill-switch (config
dialog_advance=false — this track tests the frozen-tick guard,
not the textviewer gate): with the kill-switch the gate skips
the tick, so decisions stop at the freeze via the gate and the
guard engages at ~600 s as the backstop, journaled and visible
in /v1/health. The guard's own gate is isolated on the thaw
tick, which makes 0 decisions even though the focus is back to
Default. The scratch daemon runs with diary_writer=external:
the default "llm" diary writer burns a 120 s model timeout per
attempt with no provider on scratch and wedges each planner tick
for ~270 s (attempt 1 finding). The MADE_ARTIFACT box was the
brief's freeze and is WRONG for this proof: its pause is
ordinary, the daemon's tick-end unpause sticks through it and
the clock runs (probes probe_freeze/probe_freeze2/probe_freeze3,
attempts 2-3) — it never freezes the tick under the daemon.

Phases (all wall-clock, logged JSONL to verify.jsonl):
  0. preconditions: health ok, loop deciding, tick advancing.
  1. baseline (~4 min): decision rate + tick advance while healthy.
  2. freeze: show the textviewer; confirm focus 'textviewer',
     pause flag clear, tick frozen over two reads 25 s apart.
  3. engage: POST a HAL decision into the inbox (must be dropped
     on engage); poll /v1/health until tick_guard_engaged.
     Expect engagement ~600 s after the last tick advance (+ up
     to 30 s watch cadence). Decisions during the freeze: 0
     (stopped by the dialog gate's kill-switch hold from the
     freeze on; the guard's engagement is the journal event +
     health fields).
  4. thaw: POST a second HAL decision while engaged (must be
     dropped on thaw); dismiss the textviewer programmatically
     (dialogs.dismiss_current — no keystrokes); confirm focus
     back to Default and the tick advancing.
  5. resume (~150 s): the thaw tick itself must make 0 decisions
     (the guard disengages at the tick-end note, after the decide
     step — fail-closed by design; the gate has passed by then,
     so that 0 is the guard's own gate alone); the following
     ticks must decide again. Guard-resumed event + health
     disengaged. The resume window is short on purpose: the
     clean-base save's migrant wave lands ~3k ticks after the
     thaw and the scratch DF aborted at that wave in attempts
     2-3 (known Resetting-textures unpause abort, under
     investigation, not this track's code).
  6. summary to verify-summary.json. The game is left PAUSED;
     teardown is manual (see PROOF.md).

Exit 0 only when every phase's assertion holds. A failure exits
non-zero WITHOUT tearing the stack down, so the state can be
inspected.

Usage (on Mikey's machine, from the worktree, scratch DF +
daemon already up, loop resumed):
  /home/mikey/urist/.venv/bin/python \\
    proof/frozen-tick-guard/verify.py
"""

from __future__ import annotations

import json
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKTREE = HERE.parent.parent
sys.path.insert(0, str(WORKTREE / "src"))

from dfagent_harness import dialogs  # noqa: E402
from dfagent_harness import observe  # noqa: E402
from dfagent_harness.observe import DFHackClient  # noqa: E402

BASE = "http://127.0.0.1:8799"
RPC_PORT = 5013
STATE_DIR = Path("/home/mikey/urist/scratch/frozen-tick-guard/state")
JOURNAL_DB = STATE_DIR / "journal.db"
DAEMON_LOG = STATE_DIR / "daemon.log"
OUT = HERE / "verify.jsonl"
SUMMARY = HERE / "verify-summary.json"

TV_TITLE = "FROZEN-TICK-GUARD-PROBE"

FAILURES: list[str] = []


def log(obj: dict) -> None:
    obj["t_wall"] = time.time()
    with OUT.open("a") as f:
        f.write(json.dumps(obj, default=str) + "\n")
    print(json.dumps(obj, default=str)[:600], flush=True)


def fail(msg: str) -> None:
    log({"phase": "FAIL", "msg": msg})
    FAILURES.append(msg)


def token() -> str:
    return (STATE_DIR / "token").read_text().strip()


def req(method: str, path: str, body: dict | None = None,
        timeout: float = 30.0) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(
        BASE + path, data=data, method=method,
        headers={"Authorization": f"Bearer {token()}",
                 "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        return {"_http_error": exc.code,
                "body": exc.read().decode("utf-8", "replace")}


def health() -> dict:
    r = urllib.request.Request(BASE + "/v1/health")
    with urllib.request.urlopen(r, timeout=10) as resp:
        return json.loads(resp.read())


def journal_query(sql: str, args: tuple = ()) -> list:
    last: Exception | None = None
    for _ in range(5):
        try:
            con = sqlite3.connect(f"file:{JOURNAL_DB}?mode=ro",
                                  uri=True, timeout=5.0)
            try:
                return con.execute(sql, args).fetchall()
            finally:
                con.close()
        except Exception as exc:  # noqa: BLE001 - retry on lock
            last = exc
            time.sleep(1)
    raise RuntimeError(f"journal query failed: {last}")


def decision_count() -> tuple[int, int]:
    """(decision rows, max decision id)."""
    rows = journal_query(
        "SELECT COUNT(*), COALESCE(MAX(id), 0) FROM decisions")
    return int(rows[0][0]), int(rows[0][1])


def decisions_since(mark_id: int) -> list:
    return journal_query(
        "SELECT id, at, tick, decision, action, ok FROM decisions "
        "WHERE id > ? ORDER BY id", (mark_id,))


def events(kind: str) -> list:
    return journal_query(
        "SELECT id, at, tick, detail FROM daemon_events "
        "WHERE kind = ? ORDER BY id", (kind,))


def tick(client) -> tuple:
    st = observe.collect(client, sections=("status",))
    s = (st.get("status") or {}) if isinstance(st, dict) else {}
    year = s.get("year")
    yt = s.get("year_tick")
    absolute = (year * 403200 + yt
                if isinstance(year, int) and isinstance(yt, int)
                else None)
    return year, yt, absolute, s.get("paused")


def inbox_waiting() -> bool | None:
    try:
        snap = req("GET", "/v1/decider/prompt", timeout=60.0)
    except Exception:  # noqa: BLE001 - prompt may 503 early
        return None
    if "_http_error" in snap:
        return None
    return bool(snap.get("inbox_waiting"))


def post_hal(tick_value: int) -> dict:
    return req("POST", "/v1/decider/decision", {
        "base_snapshot_tick": tick_value,
        "base_loop_tick": None,
        "actions": [],
        "reasoning": "ftg-probe: frozen-tick guard inbox probe"})


def daemon_log_lines(needle: str) -> list[str]:
    if not DAEMON_LOG.exists():
        return []
    return [ln.rstrip("\n") for ln in
            DAEMON_LOG.read_text(errors="replace").splitlines()
            if needle in ln]


def main() -> int:
    if OUT.exists():
        OUT.unlink()
    t0 = time.time()
    summary: dict = {"t_start": t0}

    client = DFHackClient(port=RPC_PORT)

    # -- phase 0: preconditions -----------------------------------
    h = health()
    log({"phase": "preconditions", "health": h})
    if not h.get("tick_stagnant") is False:
        fail("health tick_stagnant not False at start")
    if h.get("tick_guard_engaged"):
        fail("guard already engaged at start")
    n_dec, max_id = decision_count()
    y, yt, absolute, paused = tick(client)
    log({"phase": "preconditions", "decisions": n_dec,
         "max_id": max_id, "tick": absolute, "paused": paused})
    if absolute is None:
        fail("no game tick readable at start")
        return 1
    summary["tick_start"] = absolute

    # -- phase 1: baseline (~4 min) -------------------------------
    base_mark = max_id
    base_tick = absolute
    log({"phase": "baseline", "start_tick": base_tick,
         "start_decisions": n_dec})
    time.sleep(240)
    n_dec, max_id = decision_count()
    y, yt, absolute, paused = tick(client)
    base_rows = decisions_since(base_mark)
    log({"phase": "baseline", "end_tick": absolute,
         "end_decisions": n_dec,
         "new_decisions": len(base_rows),
         "tick_advanced": (absolute - base_tick
                           if absolute is not None else None),
         "paused": paused})
    summary["baseline"] = {
        "seconds": 240, "new_decisions": len(base_rows),
        "tick_start": base_tick, "tick_end": absolute}
    if not base_rows:
        fail("baseline: rule decider made ZERO decisions in 4 min "
             "— cannot prove resume-after-thaw")
    if absolute is None or absolute <= base_tick:
        fail("baseline: game tick did not advance")

    # -- phase 2: freeze ------------------------------------------
    # Show a real textviewer viewscreen (the live liaison-stall
    # shape). Fire only while the game is running so the freeze
    # is crisp: poll for an unpaused window first (the tick body
    # pauses for ~30-60 s per tick; between ticks the game runs).
    # The textviewer freezes the tick with the pause flag CLEAR —
    # that is the modal shape, and the confirm below asserts it.
    # No re-fire: showing a second textviewer on top of the first
    # would leave one behind at the thaw.
    def _wait_running(timeout_s: float) -> bool:
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            try:
                y, yt, absolute, paused = tick(client)
            except Exception:  # noqa: BLE001 - DF down reads as no
                return False
            if paused is False:
                return True
            time.sleep(5)
        return False

    def _read_state() -> tuple | None:
        """(focus, absolute tick, paused), or None when the RPC
        link is down (DF died — the known Resetting-textures
        unpause abort hit attempts 2-3)."""
        try:
            f = dialogs.current_focus(client)
            y, yt, absolute, paused = tick(client)
            return f, absolute, paused
        except Exception:  # noqa: BLE001 - DF down reads as None
            return None

    if not _wait_running(180):
        fail("freeze: game never unpaused in 180 s — cannot fire "
             "while running")
        return 1
    lua = (
        "local tv = df.viewscreen_textviewerst:new()\n"
        f"tv.title = '{TV_TITLE}'\n"
        "dfhack.screen.show(tv)\n"
        "print('TEXTVIEWER-FREEZE focus=' .. "
        "dfhack.gui.getFocusString())\n"
    )
    res = client.run_lua(lua, timeout=15.0)
    t_fire = time.time()
    log({"phase": "freeze", "fire": res})
    frozen_tick = None
    f0 = None
    seen_at = None
    freeze_deadline = t_fire + 180
    while time.time() < freeze_deadline:
        read = _read_state()
        if read is None:
            fail("freeze: DF RPC lost — DF died (see dfhack log)")
            return 1
        f, absolute, paused = read
        if isinstance(f, str) and f.startswith("textviewer") \
                and absolute is not None:
            # First sighting of this tick (or a new tick after
            # the modal rose): start the 25 s freeze clock over.
            if frozen_tick is None or absolute != frozen_tick:
                frozen_tick, f0, seen_at = absolute, f, time.time()
            elif time.time() - seen_at >= 25:
                # Same tick, textviewer up, 25+ s apart:
                # genuinely frozen.
                break
        time.sleep(5)
    read = _read_state()
    if read is None:
        fail("freeze: DF RPC lost — DF died (see dfhack log)")
        return 1
    f1, frozen_tick2, paused1 = read
    log({"phase": "freeze", "focus": f0,
         "focus_after": f1, "tick": frozen_tick,
         "tick_after": frozen_tick2, "paused": paused1})
    summary["freeze"] = {
        "tick": frozen_tick, "focus": f0, "paused": paused1,
        "t_fire": t_fire}
    if f0 is None or not f0.startswith("textviewer"):
        fail("freeze: textviewer did not rise (focus stayed "
             f"{f0!r})")
        return 1
    if paused1:
        fail("freeze: game paused with the textviewer up — the "
             "freeze would be a plain pause, not the modal shape; "
             "abort")
        return 1
    if frozen_tick is None or frozen_tick2 != frozen_tick:
        fail("freeze: tick advanced after the modal — not frozen")
        return 1
    freeze_mark = decision_count()[1]
    t_frozen = time.time()
    summary["freeze"]["t_confirmed"] = t_frozen

    # -- phase 3: engage ------------------------------------------
    # HAL decision #1, posted while frozen but before engagement:
    # the engage must drop it.
    post1 = post_hal(frozen_tick)
    log({"phase": "engage", "post_hal_1": post1,
         "inbox_waiting": inbox_waiting()})
    if post1.get("ok") is not True:
        fail(f"engage: HAL post #1 rejected: {post1}")
    engage_deadline = t_frozen + 900
    engaged_at = None
    while time.time() < engage_deadline:
        h = health()
        if h.get("tick_guard_engaged"):
            engaged_at = time.time()
            break
        time.sleep(30)
    h = health()
    log({"phase": "engage", "health": h,
         "engaged_at": engaged_at})
    summary["engage"] = {"health": h, "engaged_at": engaged_at}
    if engaged_at is None:
        fail("engage: guard did not engage within 900 s of freeze")
        return 1
    summary["engage"]["seconds_freeze_to_engage"] = (
        engaged_at - t_frozen)
    summary["engage"]["stagnant_seconds_at_engage"] = (
        h.get("tick_stagnant_seconds"))
    guard_rows = events("tick_stagnant_guard")
    stagnant_rows = events("tick_stagnant")
    log({"phase": "engage", "guard_events": guard_rows,
         "stagnant_events": stagnant_rows})
    if not guard_rows:
        fail("engage: no tick_stagnant_guard journal event")
    elif "dropped 1 waiting HAL decision" not in (
            guard_rows[-1][3] or ""):
        fail("engage: guard event does not report dropping the "
             "waiting HAL decision #1")
    if not stagnant_rows:
        fail("engage: no tick_stagnant alert event")
    # Decisions during the freeze (from freeze confirm to engage):
    # 0 is expected — the dialog gate's kill-switch hold skips
    # every tick while the textviewer is up, so the guard is the
    # backstop here, not the first stop. The guard's own proof is
    # the journal event + health fields below, and the thaw tick's
    # 0 in the resume phase (the gate has passed by then, so that
    # 0 is the guard's gate alone).
    frozen_rows = [r for r in decisions_since(freeze_mark)]
    log({"phase": "engage",
         "decisions_since_freeze": len(frozen_rows)})
    summary["engage"]["decisions_since_freeze"] = len(frozen_rows)
    if frozen_rows:
        fail(f"engage: {len(frozen_rows)} decisions made while "
             "frozen")
    if inbox_waiting() is not False:
        fail("engage: inbox still waiting after engage-drop")

    # HAL decision #2, posted while engaged: the thaw must drop it.
    post2 = post_hal(frozen_tick)
    log({"phase": "engage", "post_hal_2": post2,
         "inbox_waiting": inbox_waiting()})
    if post2.get("ok") is not True:
        fail(f"engage: HAL post #2 rejected: {post2}")
    if inbox_waiting() is not True:
        fail("engage: inbox not waiting after HAL post #2")

    # -- phase 4: thaw --------------------------------------------
    audit = dialogs.dismiss_current(client)
    t_thaw = time.time()
    log({"phase": "thaw", "dismiss": audit})
    thaw_tick = None
    thaw_deadline = t_thaw + 300
    while time.time() < thaw_deadline:
        read = _read_state()
        if read is None:
            fail("thaw: DF RPC lost — DF died (see dfhack log)")
            return 1
        f, absolute, paused = read
        if f == "dwarfmode/Default" and absolute is not None \
                and absolute != frozen_tick:
            thaw_tick = absolute
            break
        time.sleep(15)
    log({"phase": "thaw", "focus": f, "tick": absolute,
         "thaw_tick": thaw_tick, "paused": paused})
    summary["thaw"] = {"tick": thaw_tick, "t_thaw": t_thaw}
    if thaw_tick is None:
        fail("thaw: tick did not advance within 300 s of dismiss")
        return 1

    # -- phase 5: resume (~150 s) ---------------------------------
    # The thaw tick itself must make 0 decisions (the guard
    # disengages at the tick-end note, after the decide step —
    # fail-closed by design) and the following ticks must decide
    # again. Tick-anchored checks: no decision ever lands on the
    # frozen tick after the freeze, and decisions resume after
    # the thaw. The guard-skip line in daemon.log is the thaw
    # tick's own evidence: during the freeze the tick never
    # reaches the decide gate (the kill-switch returns early),
    # so a skip line can only be the thaw tick. The window is
    # 150 s on purpose (see the module docstring: the migrant
    # wave lands ~3k ticks after the thaw).
    time.sleep(150)
    resumed_rows = events("tick_stagnant_guard_resumed")
    h = health()
    log({"phase": "resume", "resumed_events": resumed_rows,
         "health": h})
    summary["resume"] = {"resumed_events": resumed_rows,
                         "health": h}
    if not resumed_rows:
        fail("resume: no tick_stagnant_guard_resumed event")
    elif "dropped 1 waiting HAL decision" not in (
            resumed_rows[-1][3] or ""):
        fail("resume: resumed event does not report dropping the "
             "waiting HAL decision #2")
    if h.get("tick_guard_engaged"):
        fail("resume: health still shows guard engaged")
    # A None here means the daemon could not answer the prompt
    # endpoint (e.g. DF died at the migrant wave after the thaw);
    # only an explicit True fails — the journal evidence below
    # is the resume proof either way.
    if inbox_waiting() is True:
        fail("resume: inbox still waiting after thaw-drop")
    h = health()
    after_thaw = journal_query(
        "SELECT id, at, tick, decision, action, ok FROM decisions "
        "WHERE at > ? ORDER BY id", (t_thaw,))
    on_frozen = journal_query(
        "SELECT id, at, tick FROM decisions "
        "WHERE tick = ? AND at > ? ORDER BY id",
        (frozen_tick, t_frozen))
    # The skip line names the GUARD's frozen tick (the watch's
    # last noted tick, from the engage health) — not this script's
    # freeze-confirm tick: the game advanced ~1k ticks between
    # the watch's last collect and the freeze, so the two differ
    # (attempt 4: guard 50517160 vs script 50518188; grepping for
    # the script's tick missed a line that was there).
    guard_frozen = summary["engage"]["health"].get(
        "tick_guard_frozen_tick")
    skip_lines = daemon_log_lines(
        f"frozen-tick guard engaged (tick {guard_frozen})")
    log({"phase": "resume",
         "decisions_since_thaw": len(after_thaw),
         "decisions_on_frozen_tick_since_freeze": len(on_frozen),
         "guard_skip_log_lines": skip_lines,
         "health": h})
    summary["resume"].update({
        "decisions_150s_after_thaw": len(after_thaw),
        "decisions_on_frozen_tick_since_freeze": len(on_frozen),
        "guard_skip_log_lines": skip_lines,
        "thaw_tick": thaw_tick})
    if on_frozen:
        fail(f"resume: {len(on_frozen)} decisions landed on the "
             "frozen tick after the freeze")
    if not after_thaw:
        fail("resume: ZERO decisions in 150 s after thaw — the "
             "loop did not resume deciding")
    if not skip_lines:
        fail("resume: no guard-skip line in daemon.log for the "
             "thaw tick (the tick that reaches decide while the "
             "guard is still engaged)")

    # -- phase 6: leave paused, summarize -------------------------
    try:
        from dfagent_harness import actions
        actions.set_paused(client, True)
    except Exception as exc:  # noqa: BLE001 - report, don't fail
        log({"phase": "wrap", "pause_failed": str(exc)})
    summary["t_end"] = time.time()
    summary["failures"] = FAILURES
    SUMMARY.write_text(json.dumps(summary, indent=2, default=str))
    log({"phase": "summary", "failures": FAILURES})
    return 1 if FAILURES else 0


if __name__ == "__main__":
    raise SystemExit(main())
