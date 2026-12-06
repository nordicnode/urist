#!/usr/bin/env python3
"""H9 scratch verification — runs ONLY against /tmp scratch dirs.

Builds a scratch save dir with the REAL live S2 backup population
(names + in-game dates read from the live save dir, read-only),
sparse 50 MiB world.sav stubs, old mtimes (30 d) except the newest
3 (1 h), plus crash-evidence folders and a region2 sibling save.
Then:
  1. dry-run (worktree code) must propose exactly the 12 backups
     the live min-age-0 projection named;
  2. --delete on the same scratch dir must delete exactly those
     12 and leave everything else (pinned, newest, young, weekly
     keeps, dead/crash/damaged, sibling save) intact;
  3. direct _guarded_delete probes must refuse pinned / newest /
     young / dead / crash / damaged / non-dated names;
  4. a second dry-run after the delete must propose 0 deletions;
  5. the live dry-run report is regenerated from the worktree
     code into proof/h9-pruner-enablement/dry-run-report.json.
Nothing here touches the live save dir with --delete, the live
daemon, or the live fort. FAILS LOUD (exit 1) on any mismatch.
"""
import json
import os
import shutil
import sys
import time
from pathlib import Path

WT = Path("/home/mikey/urist-worktrees/h9-pruner-enablement")
LIVE_SAVE_DIR = Path("/home/mikey/urist/third_party/df_47_05/data/save")
SAVE = "gen2-region7-00332-01-15"
STEM = "gen2-region7-00332-0"
SCRATCH = Path("/tmp/h9-scratch")
PROOF = WT / "proof" / "h9-pruner-enablement"

# The 12 backups the live min-age-0 projection (probe 2026-12-06,
# run against the real population) named as deletable once aged
# past 7 days: beyond newest-24 and not a weekly newest. This is
# the INDEPENDENT expectation — produced before this script ran,
# from the live dir, not from the code under test.
EXPECTED_DELETE = [
    "gen2-region7-00332-0-00335-06-25",
    "gen2-region7-00332-0-00335-09-01",
    "gen2-region7-00332-0-00336-03-09",
    "gen2-region7-00332-0-00336-06-10",
    "gen2-region7-00332-0-00336-07-10",
    "gen2-region7-00332-0-00336-07-12",
    "gen2-region7-00332-0-00336-07-16",
    "gen2-region7-00332-0-00336-07-25",
    "gen2-region7-00332-0-00336-09-01",
    "gen2-region7-00332-0-00336-09-15",
    "gen2-region7-00332-0-00336-11-11",
    "gen2-region7-00332-0-00336-11-17",
]
SIZE = 50 * 1024 * 1024  # sparse stub world.sav, same ~50 MB as live

sys.path.insert(0, str(WT / "src"))
sys.path.insert(0, str(WT / "scripts"))
import prune_backups as pb  # noqa: E402

LOG: list[str] = []


def say(msg: str) -> None:
    print(msg, flush=True)
    LOG.append(msg)


def check(cond: bool, msg: str) -> None:
    say(("PASS  " if cond else "FAIL  ") + msg)
    if not cond:
        raise SystemExit(f"SCRATCH VERIFICATION FAILED: {msg}")


def build() -> Path:
    """Scratch save dir with the real live population."""
    if SCRATCH.exists():
        shutil.rmtree(SCRATCH)
    save_dir = SCRATCH / "save"
    save_dir.mkdir(parents=True)
    now = time.time()
    old = now - 30 * 86400
    young = now - 3600
    # Pinned folder.
    (save_dir / SAVE).mkdir()
    (save_dir / SAVE / "world.sav").write_bytes(b"x")
    # Real live dated-backup names (read-only list from live dir).
    names = sorted(
        p.name for p in LIVE_SAVE_DIR.iterdir()
        if p.is_dir() and p.name.startswith(STEM + "-")
        and (p / "world.sav").is_file()
    )
    say(f"live S2 dated backups listed (read-only): {len(names)}")
    # The live fort keeps playing: a new backup can land between
    # this listing and the checks below. Count assertions use
    # this listing's size, never a hardcoded number.
    build_n = len(names)
    for name in names:
        folder = save_dir / name
        folder.mkdir()
        with open(folder / "world.sav", "wb") as fh:
            os.truncate(fh.fileno(), SIZE)
        mtime = young if name in names[-3:] else old
        os.utime(folder / "world.sav", (mtime, mtime))
    say(f"newest 3 set young (1 h): {names[-3:]}; rest old (30 d)")
    # Crash-evidence folders (S2 stem, real-style names).
    for prot in (
        f"{SAVE}-dead-20261130-001821",
        f"{SAVE}-crash-00129-05-24",
        f"{SAVE}-damaged-20261130",
    ):
        folder = save_dir / prot
        folder.mkdir()
        (folder / "world.sav").write_bytes(b"x")
        os.utime(folder / "world.sav", (old, old))
    # Same-prefix sibling save + its dated backups (must be untouched).
    sib = "region2-00125-04-12"
    (save_dir / sib).mkdir()
    (save_dir / sib / "world.sav").write_bytes(b"x")
    for d in ("00129-01-01", "00129-02-01"):
        folder = save_dir / f"{sib}-{d}"
        folder.mkdir()
        (folder / "world.sav").write_bytes(b"x")
        os.utime(folder / "world.sav", (old, old))
    (save_dir / "random-folder").mkdir()
    return save_dir, build_n


def main() -> int:
    PROOF.mkdir(parents=True, exist_ok=True)
    say("H9 scratch verification — worktree code at "
        f"{WT} (HEAD {os.popen(f'git -C {WT} rev-parse --short HEAD').read().strip()})")
    say(f"live save dir read (names only): {LIVE_SAVE_DIR}")
    save_dir, n_live = build()

    # 1. Dry-run must propose exactly the expected 12.
    lines: list[str] = []
    plan = pb.run_prune(save_dir, SAVE, now=time.time(), log=lines.append)
    say(f"dry-run: {len(plan['backups'])} backups, "
        f"{len(plan['kept'])} kept, {len(plan['to_delete'])} to delete, "
        f"would free {plan['would_free_bytes']} bytes")
    say(f"dry-run to_delete: {plan['to_delete']}")
    check(plan["to_delete"] == EXPECTED_DELETE,
          "dry-run proposes exactly the 12 projection backups")
    check(len(plan["backups"]) == n_live,
          f"dry-run lists all {n_live} backups")
    check(len(plan["kept"]) == n_live - len(EXPECTED_DELETE),
          f"dry-run keeps {n_live - len(EXPECTED_DELETE)}")
    check(plan["would_free_bytes"] == len(EXPECTED_DELETE) * SIZE,
          f"would_free == 12 x 50 MiB ({len(EXPECTED_DELETE) * SIZE})")
    check(all("dead" not in e["name"] and "crash" not in e["name"]
              and "damaged" not in e["name"] for e in plan["backups"]),
          "no crash-evidence folder appears in the plan")
    check(all("region2" not in e["name"] for e in plan["backups"]),
          "no sibling-save backup appears in the S2 plan")

    # 2. Delete path on the scratch copy: exactly the 12 go.
    lines = []
    plan2 = pb.run_prune(save_dir, SAVE, delete=True,
                         now=time.time(), log=lines.append)
    say(f"delete run: deleted {plan2['deleted']}, "
        f"freed {plan2['freed_bytes']} bytes")
    check(plan2["deleted"] == EXPECTED_DELETE,
          "delete run removed exactly the planned 12")
    check(plan2["freed_bytes"] == len(EXPECTED_DELETE) * SIZE,
          "delete run freed 12 x 50 MiB")
    for name in EXPECTED_DELETE:
        check(not (save_dir / name).exists(), f"deleted {name} is gone")
    for name in plan["kept"]:
        check((save_dir / name).is_dir(), f"kept {name} survives")
    check((save_dir / SAVE).is_dir(), "pinned save folder survives")
    for prot in (f"{SAVE}-dead-20261130-001821",
                 f"{SAVE}-crash-00129-05-24",
                 f"{SAVE}-damaged-20261130"):
        check((save_dir / prot).is_dir(), f"protected {prot} survives")
    for sib in ("region2-00125-04-12",
                "region2-00125-04-12-00129-01-01",
                "region2-00125-04-12-00129-02-01"):
        check((save_dir / sib).is_dir(), f"sibling {sib} survives")
    check((save_dir / "random-folder").is_dir(),
          "non-dated random-folder survives")

    # 3. Direct guard probes: every refusal raises, folder intact.
    newest = plan["backups"][-1]["name"]
    young = plan["backups"][-1]["name"]  # newest is also young here
    probes = [
        (SAVE, "pinned save"),
        (newest, "newest backup"),
        (f"{SAVE}-dead-20261130-001821", "dead folder"),
        (f"{SAVE}-crash-00129-05-24", "crash folder"),
        (f"{SAVE}-damaged-20261130", "damaged folder"),
        ("random-folder", "non-dated name"),
    ]
    for name, why in probes:
        try:
            pb._guarded_delete(save_dir, SAVE, name, newest=newest,
                               min_age_days=7.0, now=time.time())
            check(False, f"guard refuses {why} ({name})")
        except ValueError as exc:
            say(f"PASS  guard refuses {why} ({name}): {exc}")
        check((save_dir / name).is_dir(), f"{why} folder intact after refusal")
    # Young-but-otherwise-deletable: pick a kept backup that is old
    # in the plan but touch it fresh, then refuse. Use the oldest
    # kept backup and re-touch its world.sav to now.
    victim = plan["kept"][0]
    os.utime(save_dir / victim / "world.sav", (time.time(), time.time()))
    try:
        pb._guarded_delete(save_dir, SAVE, victim, newest=newest,
                           min_age_days=7.0, now=time.time())
        check(False, f"guard refuses newly-young {victim}")
    except ValueError as exc:
        say(f"PASS  guard refuses newly-young {victim}: {exc}")
    check((save_dir / victim).is_dir(), "newly-young victim intact")

    # 4. Second dry-run after the delete: nothing left to delete.
    plan3 = pb.plan_prune(save_dir, SAVE, now=time.time())
    say(f"post-delete dry-run: {len(plan3['to_delete'])} to delete")
    check(plan3["to_delete"] == [], "post-delete dry-run proposes 0 deletions")

    # 5. Live dry-run report, regenerated from the WORKTREE code.
    live_lines: list[str] = []
    live = pb.run_prune(LIVE_SAVE_DIR, SAVE, now=time.time(),
                        log=live_lines.append)
    live_out = PROOF / "dry-run-report.json"
    serialisable = dict(live)
    serialisable["backups"] = [
        {**e, "date": list(e["date"])} for e in live["backups"]
    ]
    live_out.write_text(json.dumps(serialisable, indent=2) + "\n")
    say(f"live dry-run (worktree code): {len(live['backups'])} backups, "
        f"{len(live['kept'])} kept, {len(live['to_delete'])} to delete, "
        f"would free {live['would_free_bytes']} bytes; "
        f"disk free {live['free_bytes']} bytes "
        f"({'OK' if live['disk_ok'] else 'BELOW THRESHOLD'})")
    check(live["to_delete"] == [], "live dry-run under approved policy: 0 deletions")
    check(len(live["backups"]) >= n_live,
          f"live dry-run lists >= {n_live} backups "
          f"(got {len(live['backups'])} — population grows as the fort plays)")
    say(f"live report written: {live_out}")

    # Projection (min-age 0) for the report: what ages out.
    proj = pb.plan_prune(LIVE_SAVE_DIR, SAVE, min_age_days=0, now=time.time())
    say(f"projection (min-age 0): {len(proj['to_delete'])} would delete once "
        f"aged past 7 days, freeing {proj['would_free_bytes']} bytes")
    check(proj["to_delete"] == EXPECTED_DELETE,
          "projection matches the pre-recorded 12")

    (PROOF / "scratch-verification.txt").write_text("\n".join(LOG) + "\n")
    say("SCRATCH VERIFICATION: ALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
