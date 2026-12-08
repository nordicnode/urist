"""Offline proof: diary quality shape checks (R3-P1-4).

Purely offline because the code path is feed -> validator: no
game state is read by _validate_ai_entry. The feed is built by
the real build_diary_feed from the repo's 125-04-01 Olon
fixture (tests/test_diary_feed.py _olons: drink 38 -> 35, Olon
featured/thirsty), with a real prior diary entry on disk so
recent_entries is carried by the builder, not hand-inserted.
Each degraded entry is the fixture's GOOD entry with one
quality bar broken; before this track every degraded case
passed validation (recorded in PROOF.md).
"""
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from dfagent_harness import diary  # noqa: E402
from test_diary_feed import FakeJournal, TestAIWriter, _olons  # noqa: E402

GOOD = TestAIWriter.GOOD
RECENT = ("Olon Medtobalod watched the empty barrels all "
          "afternoon and said nothing to anyone.")

with tempfile.TemporaryDirectory() as tmp:
    state = Path(tmp)
    (state / "diary.md").write_text(
        "# Diary\n\n## 125-03-28 — 28th of Obsidian, 125\n\n"
        + RECENT + "\n\nDrink: 40 -> 38 Food: 32 Wood: 124 "
        "Stone: 0 Citizens: 7\n")
    feed = diary.build_diary_feed(
        _olons(), FakeJournal(), 100800, "Erushtathtat", 125,
        state_dir=state)
    print("feed date:", feed["summary"]["date"])
    print("recent_entries:", [e["date"]
                              for e in feed["recent_entries"]])
    print("threads:", [(t["kind"], t["subject"])
                        for t in feed["threads"]])
    print("featured:", [d["name"] for d in feed["dwarves"]
                         if d.get("featured")])

    cases = {
        "good (fixture entry)": GOOD,
        "stock-level lead": "Drink stands at thirty-five. " + GOOD,
        "bare-count lead":
            "Seven citizens were in the fort. " + GOOD,
        "verbatim recent sentence": RECENT + " " + GOOD,
        "verbatim self repeat":
            GOOD + " " + GOOD.split(". ")[0] + ".",
        "summary close": GOOD + " That is the whole of the day.",
        "vow close":
            GOOD + " Tomorrow I will find him a drink.",
        "stock-level close":
            GOOD + " Drink stands at thirty-five.",
    }
    failures = 0
    for name, body in cases.items():
        try:
            diary._validate_ai_entry(body, feed)
            verdict = "PASS"
        except ValueError as exc:
            verdict = f"REJECT: {exc}"
        want_pass = name.startswith("good")
        ok = (verdict == "PASS") == want_pass
        failures += 0 if ok else 1
        print(f"{'OK ' if ok else 'BAD'} {name}: {verdict}")
    print("RESULT:", "all as expected" if not failures
          else f"{failures} unexpected")
    raise SystemExit(1 if failures else 0)
