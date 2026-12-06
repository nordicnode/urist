"""Reproduction + before/after proof for diary-wound-date-attribution.

Rebuilds the live 337-03-09 / 03-21 / 03-20 / 03-10 feeds from
read-only copies of the live S2 state (/tmp/dwd-recon) with the
real build_diary_feed, then runs stub entries through
write_ai_entry with a stub client. Only the code under test
changes between the BEFORE run (base worktree src) and the AFTER
run (this worktree's src): same feed, same stub text, same call.

Usage:
  .venv/bin/python proof/diary-wound-date-attribution/run_repro.py \
      --src <harness src dir> --out <results dir>

The script reads ONLY the /tmp/dwd-recon copies (never the live
DBs) and writes diary.md files ONLY into fresh temp dirs. It
never touches the live daemon, the live fort, or port 8766.
"""

import argparse
import json
import sys
import tempfile
from pathlib import Path

RECON = Path("/tmp/dwd-recon")
YEAR = 337
FILLER = (" Aban Godensat sat by the still through the long "
          "evening, watching the fort hold together in silence, "
          "and said nothing at all.")


def ytick(month: int, day: int) -> int:
    return (month - 1) * 28 * 1200 + (day - 1) * 1200


# (label, month, day, stub text, after-expect, before-expect)
# expect: ("write",) or ("reject", <substring of the error>)
CASES = [
    # The 03-09 failure, naming the dwarf: BEFORE is the exact
    # live error (journal id=7102); AFTER names the day truth.
    ("mar09-day", 3, 9,
     "Edëm Ulzesttulon was the one wounded dwarf today.",
     ("reject", "claims 1 dwarf newly wounded today"),
     ("reject",
      "claims 1 wounded but the feed says 7 of 26 are")),
    # The singular hole (G0): "one dwarf was wounded" went
    # entirely unchecked on base code — it WROTE. AFTER it is
    # checked, and rejects naming the day truth.
    ("mar09-singular-hole", 3, 9, "One dwarf was wounded today.",
     ("reject", "claims 1 dwarf newly wounded today"),
     ("write",)),
    ("mar09-none", 3, 9, "No dwarf was wounded today.",
     ("write",),
     ("reject",
      "claims no dwarf is wounded but 7 of 26 are")),
    # The 03-21 failure (journal id=7147), same shape.
    ("mar21-day", 3, 21, "Two dwarves were wounded today.",
     ("reject", "claims 2 dwarves newly wounded today"),
     ("reject",
      "claims 2 wounded but the feed says 10 of 26 are")),
    ("mar21-none", 3, 21, "No dwarf was wounded today.",
     ("write",),
     ("reject",
      "claims no dwarf is wounded but 10 of 26 are")),
    ("mar20-day-true", 3, 20, "Four dwarves were wounded today.",
     ("write",),
     ("reject",
      "claims 4 wounded but the feed says 10 of 26 are")),
    ("mar10-three", 3, 10, "Three dwarves were wounded today.",
     ("write",),
     ("reject",
      "claims 3 wounded but the feed says 8 of 26 are")),
    ("mar10-twelve", 3, 10,
     "Twelve dwarves were wounded today.",
     ("reject", "claims 12 dwarves newly wounded today"),
     ("reject",
      "claims 12 wounded but the feed says 8 of 26 are")),
]

# The rebuilt feeds' ground truth, asserted so a stale copy fails
# loudly instead of proving something about another fort.
EXPECTED_FEEDS = {
    (3, 9): {"count": 7, "total": 26, "wound_total": 22,
             "new_today": 0, "new_dwarves": 0},
    (3, 21): {"count": 10, "total": 26, "wound_total": 30,
              "new_today": 0, "new_dwarves": 0},
    (3, 20): {"count": 10, "total": 26, "wound_total": 30,
              "new_today": 4, "new_dwarves": 4},
    (3, 10): {"count": 8, "total": 26, "wound_total": 32,
              "new_today": 12, "new_dwarves": 3},
}


class StubClient:
    """Returns the same fixed entry text on every call."""

    def __init__(self, text: str) -> None:
        self.text = text

    def chat(self, messages, timeout=180, max_tokens=None):
        return self.text


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--before", action="store_true",
                    help="check against the BEFORE expectations")
    args = ap.parse_args()
    sys.path.insert(0, args.src)

    from dfagent_harness import diary  # noqa: E402
    from dfagent_harness.planner import Journal  # noqa: E402
    from dfagent_harness.store import Store  # noqa: E402

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    store = Store(RECON / "world.db")
    journal = Journal(RECON / "journal.db")
    feeds: dict[tuple[int, int], dict] = {}
    results: dict[str, dict] = {}
    for (m, d), want in EXPECTED_FEEDS.items():
        feed = diary.build_diary_feed(
            store, journal, ytick(m, d), year=YEAR, state_dir=RECON)
        group = {g["key"]: g for g in feed.get("group_counts", [])
                 if isinstance(g, dict)}["wounded"]
        # The distinct newly-wounded-dwarf count, computed here
        # from the feed's wound_new changes (not via the helper
        # under test — base code has no helper).
        new_dwarves = sum(
            1 for r in diary._as_list(feed.get("dwarves"))
            if isinstance(r, dict)
            and any(isinstance(c, dict)
                    and c.get("kind") == "wound_new"
                    for c in diary._as_list(r.get("changes"))))
        got = {"count": group.get("count"),
               "total": group.get("total"),
               "wound_total": group.get("wound_total"),
               "new_today": feed.get("wounds_new_today"),
               "new_dwarves": new_dwarves}
        assert got == want, f"337-{m:02d}-{d:02d}: {got} != {want}"
        feeds[(m, d)] = feed
        user = diary.diary_prompt(feed)[1]["content"]
        counts_at = user.find("Counts (read these")
        counts = user[counts_at:] if counts_at != -1 else ""
        end = counts.find("\n\n")
        counts = counts[:end] if end != -1 else counts
        lines = counts.splitlines()
        counts_line = lines[1] if len(lines) > 1 else "(no Wounded line)"
        print(f"337-{m:02d}-{d:02d} feed OK: {got}")
        print(f"  prompt: {counts_line}")
        results[f"feed-337-{m:02d}-{d:02d}"] = {
            "feed": got, "counts_line": counts_line}
    for label, m, d, text, after, before in CASES:
        want = before if args.before else after
        feed = feeds[(m, d)]
        state = Path(tempfile.mkdtemp(prefix="dwd-proof-"))
        try:
            path = diary.write_ai_entry(
                StubClient(text + FILLER), feed, state)
            outcome = {"result": "wrote",
                       "diary": Path(path).read_text()}
            print(f"{label}: WROTE {path}")
        except ValueError as e:
            outcome = {"result": "rejected",
                       "error_first_line": str(e).splitlines()[0]}
            print(f"{label}: REJECTED: {outcome['error_first_line']}")
        results[label] = outcome
        kind = want[0]
        if kind == "write":
            assert outcome["result"] == "wrote", \
                f"{label}: expected write, got {outcome}"
        else:
            assert outcome["result"] == "rejected", \
                f"{label}: expected reject, got {outcome}"
            assert want[1] in outcome["error_first_line"], \
                (f"{label}: expected {want[1]!r} in "
                 f"{outcome['error_first_line']!r}")
    (out / "results.json").write_text(
        json.dumps(results, indent=2, ensure_ascii=False))
    print("ALL CASES MATCH EXPECTATIONS "
          f"({'BEFORE' if args.before else 'AFTER'})")


if __name__ == "__main__":
    main()
