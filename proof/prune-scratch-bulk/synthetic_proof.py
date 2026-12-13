#!/usr/bin/env python3
"""Synthetic --delete proof for prune_scratch save thinning.

Builds a scratch root in the real layout shapes sampled
2026-12-12 (scratch/<track>/{df,state,stack.json,
results.json}, df/data/save/<dated backups>, current with
no world.sav, dead-marker save, hardlinked DF binary,
checkpoints/ in a state dir, ~/.config scratch state dirs
incl. the live s2 dir), runs the CLI with --delete against
it, and verifies guards + bytes reclaimed. Never touches
the real scratch root.
"""
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
ROOT = REPO / "scratch" / "prune-scratch-bulk-proof"
NOW = time.time()
MB = 1024 * 1024


def save(df, name, age_days, mb=5):
    folder = df / "data" / "save" / name
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "world.sav").write_bytes(b"w" * mb * MB)
    (folder / "art_image-0.dat").write_bytes(b"a" * MB)
    when = NOW - age_days * 86400
    os.utime(folder / "world.sav", (when, when))
    return folder


def tree(path, age_days, mb=1):
    path.mkdir(parents=True, exist_ok=True)
    (path / "blob.bin").write_bytes(b"x" * mb * MB)
    when = NOW - age_days * 86400
    os.utime(path / "blob.bin", (when, when))
    os.utime(path, (when, when))
    return path


def du(path):
    total = 0
    for dirpath, _dirs, files in os.walk(path):
        for name in files:
            st = os.lstat(os.path.join(dirpath, name))
            if st.st_nlink == 1:
                total += st.st_blocks * 512
    return total


def main():
    if ROOT.exists():
        shutil.rmtree(ROOT)
    scratch = ROOT / "scratch"
    config = ROOT / "config"
    live_state = config / "df-agent-harness-scratch-s2"
    tree(live_state, 30)
    (live_state / "checkpoints").mkdir()
    (live_state / "checkpoints" / "manifest.json") \
        .write_text("{}")
    live_df = ROOT / "third_party" / "df_47_05"
    tree(live_df, 30)

    # Young df tree (newest save 4d) with inherited backups.
    entry = scratch / "recent-track"
    df = entry / "df"
    df.mkdir(parents=True)
    save(df, "gen2-region7-00332-01-15", 4)
    save(df, "gen2-region7-00332-0-00341-04-05", 5)
    save(df, "food-zok-20261212", 6)
    for i, name in enumerate([
            "gen2-region7-00332-0-00334-07-15",
            "region4-00440-01-15", "region4", "region1",
            "region5", "lpvg-clean-00125-04-01"]):
        save(df, name, 8 + i)
    save(df, "region2-00125-04-12-dead-00129-05-26", 20)
    current = df / "data" / "save" / "current"
    current.mkdir(parents=True)
    (current / "art_image-8.dat").write_bytes(b"a" * MB)
    # Hardlinked binary shared with another copy.
    shared = ROOT / "shared" / "Dwarf_Fortress"
    shared.parent.mkdir(parents=True)
    shared.write_bytes(b"b" * 10 * MB)
    (df / "libs").mkdir()
    os.link(shared, df / "libs" / "Dwarf_Fortress")
    (entry / "results.json").write_text("{}")
    (entry / "stack.json").write_text("{}")
    tree(entry / "state", 4)

    # Occupied tree: a live process with cwd inside its df/.
    occ = scratch / "running-track" / "df"
    occ.mkdir(parents=True)
    save(occ, "region4", 9)
    save(occ, "region4-00440-01-15", 10)
    save(occ, "region1", 11)
    save(occ, "region5", 12)
    sleeper = subprocess.Popen(
        ["sleep", "60"], cwd=occ)

    # Protected entry: never thinned, never whole-pruned.
    prot = scratch / "scenario-gen-df" / "df"
    prot.mkdir(parents=True)
    for i in range(6):
        save(prot, f"region{i}", 20 + i)

    # Old df tree (whole-prune), old state w/ checkpoints.
    tree(scratch / "old-track" / "df", 30, mb=3)
    ckpt_state = tree(scratch / "ckpt-track" / "state", 30)
    (ckpt_state / "checkpoints").mkdir()
    (ckpt_state / "checkpoints" / "manifest.json") \
        .write_text("{}")
    tree(config / "df-agent-harness-scratch-oldtrack", 30)
    tree(config / "df-agent-harness-scratch-s2"
         ".retired-morulethad-20261211", 30)

    before = du(ROOT)
    try:
        proc = subprocess.run(
            [sys.executable,
             str(REPO / "scripts" / "prune_scratch.py"),
             "--scratch-root", str(scratch),
             "--config-root", str(config),
             "--live-state-dir", str(live_state),
             "--live-df-dir", str(live_df),
             "--delete", "--json"],
            capture_output=True, text=True, timeout=120)
    finally:
        sleeper.terminate()
        sleeper.wait()
    print(proc.stdout)
    assert proc.returncode == 0, proc.stderr
    result = json.loads(proc.stdout)
    after = du(ROOT)
    save_root = df / "data" / "save"
    checks = {
        "young tree kept": df.is_dir(),
        "newest 3 saves kept": all(
            (save_root / n).is_dir() for n in (
                "gen2-region7-00332-01-15",
                "gen2-region7-00332-0-00341-04-05",
                "food-zok-20261212")),
        "6 old backups thinned": all(
            not (save_root / n).exists() for n in (
                "gen2-region7-00332-0-00334-07-15",
                "region4-00440-01-15", "region4", "region1",
                "region5", "lpvg-clean-00125-04-01")),
        "current kept": current.is_dir(),
        "dead-marker save kept": (
            save_root
            / "region2-00125-04-12-dead-00129-05-26").is_dir(),
        "evidence kept": (entry / "results.json").is_file()
        and (entry / "stack.json").is_file(),
        "young state kept": (entry / "state").is_dir(),
        "hardlinked binary intact": shared.is_file()
        and (df / "libs" / "Dwarf_Fortress").is_file(),
        "occupied tree untouched": len(list(
            (occ / "data" / "save").iterdir())) == 4,
        "protected entry untouched": len(list(
            (prot / "data" / "save").iterdir())) == 6,
        "old df tree pruned": not (
            scratch / "old-track" / "df").exists(),
        "checkpoints state kept": ckpt_state.is_dir(),
        "old config state pruned": not (
            config / "df-agent-harness-scratch-oldtrack")
        .exists(),
        "retired archive kept": (
            config / "df-agent-harness-scratch-s2"
            ".retired-morulethad-20261211").is_dir(),
        "live state kept": live_state.is_dir(),
        "live df kept": live_df.is_dir(),
    }
    for name, ok in checks.items():
        print(f"{'PASS' if ok else 'FAIL'} {name}")
    assert all(checks.values())
    print(f"reclaimable_bytes reported: "
          f"{result['reclaimable_bytes']} "
          f"({result['reclaimable_bytes'] / MB:.1f} MiB)")
    print(f"allocated bytes before={before} after={after} "
          f"reclaimed={before - after} "
          f"({(before - after) / MB:.1f} MiB)")
    # 6 saves x 6 MiB + old df 3 MiB + old config 1 MiB.
    assert result["reclaimable_bytes"] == 40 * MB
    assert before - after >= 39 * MB
    print("SYNTHETIC PROOF OK")


if __name__ == "__main__":
    main()
