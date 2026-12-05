"""Re-diagnose stale need-death rows in a world.db.

One-off migration for the 2026-12-04 insanity-aware ``diagnose_death``:
four S2 deaths were recorded while the diagnosis still blamed the
supply ("no drink available") for dwarves whose last samples show
them Raving or Melancholy. This re-runs the LIVE diagnosis on the
already-recorded rows and rewrites only the ones that now name
insanity — see ``dfagent_harness.death_rediag`` for the scope guard.

Dry-run by default: prints every candidate's before/after and a
summary, and writes nothing. ``--apply`` performs the rewrites.

The ``--db`` path must already exist — the Store would silently
create an empty database at a mistyped path. Point it at a COPY
for verification; the coordinator applies it to the live Store in
a serialized live-target turn.
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.death_rediag import (  # noqa: E402
    rediag_stale_deaths)
from dfagent_harness.store import Store  # noqa: E402


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Re-diagnose stale need-death rows in a world.db.")
    parser.add_argument("--db", required=True,
                        help="path to the world.db to re-diagnose")
    parser.add_argument("--apply", action="store_true",
                        help="rewrite the rows (default is a dry run)")
    args = parser.parse_args(argv)

    db = Path(args.db)
    if not db.is_file():
        print(f"error: no such world.db: {db}", file=sys.stderr)
        return 2
    if args.apply:
        print(f"APPLY — rewriting rows in {db}")
    else:
        print(f"DRY RUN — nothing written in {db}")

    store = Store(db)
    try:
        results = rediag_stale_deaths(store, apply=args.apply)
    finally:
        store.close()

    counts = {"rewritten": 0, "unchanged": 0, "held": 0}
    for r in results:
        counts[r.status] += 1
        print(f"\nunit {r.unit_id} @ tick {r.tick}: {r.status}")
        print(f"  before: {r.old_cause}")
        print(f"  after:  {r.new_cause}")
        print(f"  history_ref={r.history_ref} fort={r.fort!r}")
    print(f"\ncandidates: {len(results)}; rewritten: "
          f"{counts['rewritten']}; unchanged: {counts['unchanged']}; "
          f"held: {counts['held']}")
    if not args.apply and counts["rewritten"]:
        print("Re-run with --apply to write these rewrites.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
