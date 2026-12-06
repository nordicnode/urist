"""Journal kind census for the A/B arm journals + decisions sample."""
import sqlite3

for arm in ("a", "b"):
    path = f"/home/mikey/.config/df-agent-harness-scratch-ab-{arm}/journal.db"
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5.0)
    try:
        print(f"===== arm {arm} =====")
        total = con.execute("SELECT COUNT(*) FROM daemon_events").fetchone()[0]
        print("daemon_events total:", total)
        for kind, n in con.execute(
            "SELECT kind, COUNT(*) FROM daemon_events GROUP BY kind ORDER BY COUNT(*) DESC"
        ).fetchall():
            print(f"  {kind}: {n}")
        dtotal = con.execute("SELECT COUNT(*) FROM decisions").fetchone()[0]
        print("decisions total:", dtotal)
        for r in con.execute(
            "SELECT id, tick, domain, decision, action, ok FROM decisions ORDER BY id LIMIT 8"
        ).fetchall():
            print("  decision:", r)
    finally:
        con.close()
    print()
