"""Real-model leg for diary-wound-date-attribution: rebuild the
live 337-03-09 feed (the zero-new-wound day the model failed
twice over) with the fixed code and let DeepSeek write the entry
for real. One call, live FreeInference key, temp state dir only.

Usage:
  .venv/bin/python proof/diary-wound-date-attribution/run_real.py \
      --src <harness src dir> --out <proof dir>
"""

import argparse
import json
import sys
import tempfile
from pathlib import Path

RECON = Path("/tmp/dwd-recon")
YEAR = 337


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    sys.path.insert(0, args.src)

    from dfagent_harness import diary  # noqa: E402
    from dfagent_harness.freeinference import FreeInferenceClient  # noqa: E402
    from dfagent_harness.planner import Journal  # noqa: E402
    from dfagent_harness.store import Store  # noqa: E402

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    store = Store(RECON / "world.db")
    journal = Journal(RECON / "journal.db")
    feed = diary.build_diary_feed(
        store, journal, 76800, year=YEAR, state_dir=RECON)
    user = diary.diary_prompt(feed)[1]["content"]
    counts_at = user.find("Counts (read these")
    print("prompt Counts line:")
    print(" ", user[counts_at:].splitlines()[1])
    client = FreeInferenceClient("deepseek-v4-flash")
    state = Path(tempfile.mkdtemp(prefix="dwd-real-"))
    try:
        path = diary.write_ai_entry(client, feed, state)
    except ValueError as e:
        print("REAL LEG FAILED:", str(e).splitlines()[0])
        (out / "real-leg.json").write_text(json.dumps(
            {"result": "failed",
             "error_first_line": str(e).splitlines()[0]},
            indent=2))
        raise SystemExit(1)
    text = Path(path).read_text()
    print("REAL LEG WROTE:")
    print(text)
    (out / "after-real-diary.md").write_text(text)
    (out / "real-leg.json").write_text(json.dumps(
        {"result": "wrote", "model": "deepseek-v4-flash",
         "day": "337-03-09"},
        indent=2))
    print("REAL LEG OK")


if __name__ == "__main__":
    main()
