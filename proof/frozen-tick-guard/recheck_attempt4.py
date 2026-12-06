"""Recheck attempt 4's saved artifacts with the corrected assertion.

verify.py attempt 4 proved the guard live (engaged, dropped both HAL
decisions, disengaged, resume) but exited 1 on one assertion bug:
it grepped daemon.log for the guard-skip line with THIS script's
freeze-confirm tick (50518188) instead of the GUARD's frozen tick
(the watch's last noted tick, 50517160, from the engage health).
The line was in the log all along (daemon.log:11). This script
re-validates the saved artifacts (verify-summary.json, daemon.log,
journal.db) with the corrected tick and prints PASS/FAIL per
assertion. It changes nothing; it only re-reads.

Run on Mikey's machine from the worktree. Exit 0 iff every
assertion holds.
"""
import json
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATE_DIR = Path("/home/mikey/urist/scratch/frozen-tick-guard/state")
SUMMARY = HERE / "verify-summary.json"
DAEMON_LOG = STATE_DIR / "daemon.log"
JOURNAL_DB = STATE_DIR / "journal.db"

FAILURES: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'} {name} {detail}", flush=True)
    if not ok:
        FAILURES.append(name)


def main() -> int:
    summary = json.loads(SUMMARY.read_text())
    log_lines = DAEMON_LOG.read_text(
        errors="replace").splitlines()
    con = sqlite3.connect(f"file:{JOURNAL_DB}?mode=ro", uri=True)

    base = summary["baseline"]
    check("baseline decisions > 0",
          base["new_decisions"] > 0,
          f"({base['new_decisions']})")
    check("baseline tick advanced",
          base["tick_end"] > base["tick_start"])

    fr = summary["freeze"]
    check("freeze focus textviewer",
          str(fr["focus"]).startswith("textviewer"), fr["focus"])
    check("freeze pause flag clear", fr["paused"] is False)
    frozen_tick = fr["tick"]

    en = summary["engage"]
    guard_frozen = en["health"].get("tick_guard_frozen_tick")
    check("guard engaged in health",
          en["health"].get("tick_guard_engaged") is True)
    check("guard frozen tick recorded",
          guard_frozen == 50517160, f"({guard_frozen})")
    check("freeze-to-engage ~600 s",
          590 <= en["seconds_freeze_to_engage"] <= 660,
          f"({en['seconds_freeze_to_engage']:.1f} s)")
    check("decisions since freeze == 0",
          en["decisions_since_freeze"] == 0)
    rows = con.execute(
        "SELECT id, tick, detail FROM daemon_events WHERE kind = ?"
        " ORDER BY id", ("tick_stagnant_guard",)).fetchall()
    check("tick_stagnant_guard journal event",
          len(rows) == 1 and rows[0][1] == guard_frozen,
          f"({rows})")
    check("guard event drops HAL #1",
          rows and "dropped 1 waiting HAL decision" in
          (rows[0][2] or ""))
    rows_s = con.execute(
        "SELECT id FROM daemon_events WHERE kind = ?",
        ("tick_stagnant",)).fetchall()
    check("tick_stagnant alert journal event", len(rows_s) == 1)

    th = summary["thaw"]
    check("thaw tick advanced past frozen",
          th["tick"] is not None and th["tick"] > frozen_tick,
          f"({th['tick']})")

    re = summary["resume"]
    rrows = con.execute(
        "SELECT id, tick, detail FROM daemon_events WHERE kind = ?"
        " ORDER BY id",
        ("tick_stagnant_guard_resumed",)).fetchall()
    check("guard resumed journal event",
          len(rrows) == 1, f"({rrows})")
    check("resumed event drops HAL #2",
          rrows and "dropped 1 waiting HAL decision" in
          (rrows[0][2] or ""))
    check("health disengaged after thaw",
          re["health"].get("tick_guard_engaged") is False)
    check("decisions after thaw > 0",
          re["decisions_150s_after_thaw"] > 0,
          f"({re['decisions_150s_after_thaw']})")
    check("0 decisions on frozen tick since freeze",
          re["decisions_on_frozen_tick_since_freeze"] == 0)

    # The guard-gate isolation: the thaw tick itself (absolute
    # 50518229, year_tick 118229) made 0 decisions — the gate had
    # passed (focus Default) so that 0 is the guard's gate alone;
    # the 4 resume decisions landed on a later tick (121238).
    thaw_yt = th["tick"] - 125 * 403200
    n_thaw = con.execute(
        "SELECT COUNT(*) FROM decisions WHERE tick = ?",
        (thaw_yt,)).fetchone()[0]
    check("thaw tick made 0 decisions (guard gate isolation)",
          n_thaw == 0, f"(year_tick {thaw_yt}: {n_thaw})")
    after = con.execute(
        "SELECT id, tick FROM decisions WHERE at > ? ORDER BY id",
        (th["t_thaw"],)).fetchall()
    check("resume decisions on a later tick",
          len(after) == 4 and all(r[1] > thaw_yt for r in after),
          f"({after})")

    skip = [ln for ln in log_lines
            if f"frozen-tick guard engaged (tick {guard_frozen})"
            in ln]
    check("guard-skip line in daemon.log (guard tick)",
          len(skip) == 1, f"({skip})")
    dis = [ln for ln in log_lines
           if "frozen-tick guard disengaged" in ln]
    check("guard-disengaged line in daemon.log",
          len(dis) == 1, f"({dis})")
    eng = [ln for ln in log_lines
           if "frozen-tick guard engaged at tick" in ln]
    check("guard-engaged line in daemon.log (watch)",
          len(eng) == 1, f"({eng})")

    print(f"RECHECK {'PASS' if not FAILURES else 'FAIL'}: "
          f"{len(FAILURES)} failures", flush=True)
    return 1 if FAILURES else 0


if __name__ == "__main__":
    raise SystemExit(main())
