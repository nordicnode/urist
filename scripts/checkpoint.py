#!/usr/bin/env python3
"""checkpoint — save checkpoints outside the DF save dir (R2-29).

    .venv/bin/python scripts/checkpoint.py create \\
        --save-dir <df>/data/save/<save> \\
        --root <state-dir>/checkpoints --name before-siege
    .venv/bin/python scripts/checkpoint.py list --root <...>
    .venv/bin/python scripts/checkpoint.py verify \\
        --checkpoint <root>/before-siege
    .venv/bin/python scripts/checkpoint.py restore \\
        --checkpoint <root>/before-siege \\
        --dest <df>/data/save/<save> --overwrite

Create copies the ON-DISK save: quicksave first to checkpoint
the fort as it stands. Restore verifies before touching the
destination. JSON on stdout; refusals exit 2 with the reason.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.checkpoints import (  # noqa: E402
    DEFAULT_LIVE_KEEP, CheckpointError, create_checkpoint,
    create_live_checkpoint, list_checkpoints,
    prune_live_checkpoints, restore_checkpoint,
    restore_latest_live_checkpoint, verify_checkpoint)


def _summary(manifest: dict) -> dict:
    return {k: manifest.get(k) for k in (
        "name", "created_at", "source_save", "note",
        "file_count", "total_bytes")}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("create")
    p.add_argument("--save-dir", required=True)
    p.add_argument("--root", required=True)
    p.add_argument("--name", required=True)
    p.add_argument("--note")
    p = sub.add_parser("list")
    p.add_argument("--root", required=True)
    p = sub.add_parser("verify")
    p.add_argument("--checkpoint", required=True)
    p = sub.add_parser("restore")
    p.add_argument("--checkpoint", required=True)
    p.add_argument("--dest", required=True)
    p.add_argument("--overwrite", action="store_true")
    # Scheduled live checkpoints (2026-12-13): the daemon runs
    # create-live itself after verified quicksaves; these are
    # the operator/recovery handles on the same mechanism.
    p = sub.add_parser("create-live")
    p.add_argument("--save-dir", required=True)
    p.add_argument("--root", required=True)
    p.add_argument("--keep", type=int, default=DEFAULT_LIVE_KEEP)
    p.add_argument("--note")
    p = sub.add_parser("restore-latest")
    p.add_argument("--root", required=True)
    p.add_argument("--dest", required=True)
    p.add_argument("--overwrite", action="store_true")
    p = sub.add_parser("prune-live")
    p.add_argument("--root", required=True)
    p.add_argument("--keep", type=int, default=DEFAULT_LIVE_KEEP)
    args = parser.parse_args(argv)
    try:
        if args.cmd == "create":
            out: object = _summary(create_checkpoint(
                Path(args.save_dir), Path(args.root), args.name,
                note=args.note))
        elif args.cmd == "list":
            out = list_checkpoints(Path(args.root))
        elif args.cmd == "verify":
            out = {"ok": True, **_summary(
                verify_checkpoint(Path(args.checkpoint)))}
        elif args.cmd == "create-live":
            out = create_live_checkpoint(
                Path(args.save_dir), Path(args.root),
                keep=args.keep, note=args.note)
        elif args.cmd == "restore-latest":
            out = {"restored": True, **_summary(
                restore_latest_live_checkpoint(
                    Path(args.root), Path(args.dest),
                    overwrite=args.overwrite))}
        elif args.cmd == "prune-live":
            out = prune_live_checkpoints(
                Path(args.root), keep=args.keep)
        else:
            out = {"restored": True, **_summary(restore_checkpoint(
                Path(args.checkpoint), Path(args.dest),
                overwrite=args.overwrite))}
    except CheckpointError as exc:
        print(f"checkpoint refused: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(out, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
