#!/usr/bin/env python3
"""Diary state check for hal-diary-writer verification.

Read-only against the SCRATCH state dir only
(/home/mikey/urist/scratch/hal-diary-writer/state): prints
the diary.md entries (date + GAP-or-real + first line), the
diary_entry / diary_error journal events, and the pending
days as the daemon reports them (via hal_diary.py pending).

Usage: /home/mikey/urist/.venv/bin/python \\
    proof/hal-diary-writer/diary_check.py
"""
import json
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

STATE_DIR = Path("/home/mikey/urist/scratch/hal-diary-writer/state")
WORKTREE = Path("/home/mikey/urist-worktrees/hal-diary-writer")


def main() -> int:
    md = STATE_DIR / "diary.md"
    if md.exists():
        text = md.read_text()
        # [^\n]* for the heading words: with re.S, .* would
        # swallow whole entries and the check would report one
        # merged entry (caught live 2026-12-06).
        entries = re.findall(
            r"^## (\d+-\d+-\d+) — ([^\n]*)$\n\n(.*?)(?=\n## |\Z)",
            text, re.M | re.S)
        print(f"diary.md: {len(entries)} entries")
        for date, words, body in entries:
            first = body.strip().splitlines()[0][:160] \
                if body.strip() else "(empty)"
            kind = "GAP" if body.strip().startswith("GAP —") \
                else "REAL"
            print(f"  {date} [{kind}] {first}")
        html = STATE_DIR / "diary.html"
        print(f"diary.html exists: {html.exists()}"
              + (f" ({html.stat().st_size} bytes)"
                 if html.exists() else ""))
    else:
        print("diary.md: missing")
    db = STATE_DIR / "journal.db"
    if db.exists():
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            rows = con.execute(
                "SELECT tick, kind, detail FROM daemon_events "
                "WHERE kind IN ('diary_entry', 'diary_error') "
                "ORDER BY id").fetchall()
        finally:
            con.close()
        print(f"diary journal events: {len(rows)}")
        for tick, kind, detail in rows:
            print(f"  tick={tick} {kind}: {detail[:220]}")
    else:
        print("journal.db: missing")
    out = subprocess.run(
        ["/home/mikey/urist/.venv/bin/python",
         str(WORKTREE / "scripts" / "hal_diary.py"), "pending",
         "--daemon-url", "http://127.0.0.1:8796",
         "--state-dir", str(STATE_DIR)],
        capture_output=True, text=True, timeout=60)
    print("pending (hal_diary.py):")
    print(out.stdout.strip() or out.stderr.strip())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
