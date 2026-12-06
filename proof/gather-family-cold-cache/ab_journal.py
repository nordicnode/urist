"""Read gather_box_diag rows from the A/B arm journals."""
import sqlite3

for arm in ("a", "b"):
    path = f"/home/mikey/.config/df-agent-harness-scratch-ab-{arm}/journal.db"
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5.0)
    try:
        cols = [r[1] for r in con.execute("PRAGMA table_info(daemon_events)").fetchall()]
        print(f"===== arm {arm} daemon_events cols: {cols}")
        rows = con.execute(
            "SELECT * FROM daemon_events WHERE kind='gather_box_diag' ORDER BY rowid"
        ).fetchall()
        print(f"gather_box_diag rows: {len(rows)}")
        for r in rows:
            print(" ", r)
        # also any snapshot_error rows mentioning gather/affordance
        errs = con.execute(
            "SELECT * FROM daemon_events WHERE kind='snapshot_error' ORDER BY rowid"
        ).fetchall()
        print(f"snapshot_error rows: {len(errs)}")
        for r in errs:
            print(" ", r)
    finally:
        con.close()
    print()
