#!/usr/bin/env python3
"""Scratch proof: lineage anchor derives from the pointer.

Real copies of the live region6 base + dated backups (read
2026-12-14: pointer gen2-region6-01050-0-01052-11-06,
daemon-quicksave) in a scratch save dir; scratch state dir
with that pointer. Legs:
1. OLD anchor (gen2-region7-00332-01-15): newest intact
   backup search finds NOTHING (the survival defect).
2. install-supervisor.sh --install-only against scratch
   state/save/unit dirs (stub systemctl/id, as in
   tests/test_save_pointer.py): pre-flight resolve derives
   the region6 lineage, installed units carry no save pin.
3. fort_watch main status (no --save): anchor derived =
   gen2-region6-01050-01-15, newest_backup = the region6
   dated backup.
4. Crash shape staged on the scratch copy (pointer folder
   world.dat-only, base loadable-but-stale — the live
   signature): restore via the derived anchor finds the
   region6 backup, base world.sav hash == backup hash,
   pointer repointed at the restored base.
5. prune_backups dry-run with only --save-pointer plans
   against the region6 lineage.
No DF, no daemon, no live units touched.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MAIN = Path.home() / "workspace" / "df-agent-harness"
LIVE_SAVE_DIR = MAIN / "third_party/df_47_05/data/save"
LIVE_STATE = Path.home() / ".config/df-agent-harness-scratch-s2"
SCRATCH = Path.home() / "workspace/urist-scratch/fort-watch-lineage-anchor"
BASE = "gen2-region6-01050-01-15"
BACKUP = "gen2-region6-01050-0-01052-11-06"
OLDER = "gen2-region6-01050-0-01052-10-20"
RETIRED = "gen2-region7-00332-01-15"
PY = str(MAIN / ".venv/bin/python")

sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))
from dfagent_harness import save_pointer as sp  # noqa: E402
import fort_watch as fw  # noqa: E402


def sha(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    pointer_live = json.loads(
        (LIVE_STATE / "live-save.json").read_text())
    print(f"live pointer: {pointer_live}")
    assert pointer_live["save"] == BACKUP, pointer_live
    if SCRATCH.exists():
        shutil.rmtree(SCRATCH)
    save_dir = SCRATCH / "save"
    state = SCRATCH / "state"
    save_dir.mkdir(parents=True)
    state.mkdir(parents=True)
    for name in (BASE, OLDER, BACKUP):
        shutil.copytree(LIVE_SAVE_DIR / name, save_dir / name)
        print(f"copied {name} "
              f"world.sav={ (save_dir/name/'world.sav').stat().st_size }")
    shutil.copy(LIVE_STATE / "live-save.json",
                state / "live-save.json")
    if (LIVE_STATE / "dead-saves.txt").exists():
        shutil.copy(LIVE_STATE / "dead-saves.txt",
                    state / "dead-saves.txt")

    # 1. Old hardcoded anchor finds nothing.
    old = fw.newest_intact_backup(save_dir, RETIRED, log=False)
    print(f"OLD anchor {RETIRED}: newest_intact_backup={old}")
    assert old is None

    # 2. install-supervisor against scratch state.
    harness = SCRATCH / "harness"
    (harness / "scripts").mkdir(parents=True)
    (harness / "systemd").mkdir()
    shutil.copy(ROOT / "scripts/install-supervisor.sh",
                harness / "scripts/install-supervisor.sh")
    for unit in (ROOT / "systemd").glob("urist-*"):
        shutil.copy(unit, harness / "systemd" / unit.name)
    os.symlink(ROOT / "src", harness / "src")
    venv_bin = harness / ".venv/bin"
    venv_bin.mkdir(parents=True)
    os.symlink(PY, venv_bin / "python")
    bindir = SCRATCH / "bin"
    bindir.mkdir()
    for name, body in (
            ("systemctl",
             "#!/bin/sh\ncase \"$1\" in is-active) exit 3;; "
             "*) exit 0;; esac\n"),
            ("id", "#!/bin/sh\necho 0\n")):
        p = bindir / name
        p.write_text(body)
        p.chmod(0o755)
    units = SCRATCH / "units"
    units.mkdir()
    run_dir = SCRATCH / "run-systemd"
    run_dir.mkdir()
    env = dict(os.environ)
    env["PATH"] = str(bindir) + os.pathsep + env["PATH"]
    env["URIST_SYSTEMD_UNIT_DIR"] = str(units)
    env["URIST_SYSTEMD_RUN_DIR"] = str(run_dir)
    env["URIST_STATE_DIR"] = str(state)
    env["URIST_SAVE_DIR"] = str(save_dir)
    r = subprocess.run(
        ["bash", str(harness / "scripts/install-supervisor.sh"),
         "--install-only"], capture_output=True, text=True,
        timeout=120, env=env)
    print("install-supervisor rc=", r.returncode)
    print(r.stdout)
    print(r.stderr, file=sys.stderr)
    assert r.returncode == 0
    assert f"lineage anchor derived from pointer: {BASE}" in r.stdout
    assert f"resolved {BACKUP}" in r.stdout
    for unit in ("urist-df-main.service",
                 "urist-fort-watch.service"):
        execstart = [ln for ln in
                     (units / unit).read_text().splitlines()
                     if ln.startswith("ExecStart=")][0]
        print(f"{unit} ExecStart has no save pin: "
              f"{RETIRED not in execstart and '--fallback-save' not in execstart}")
        assert RETIRED not in execstart
        assert "--fallback-save" not in execstart
    fw_exec = [ln for ln in (units / "urist-fort-watch.service")
               .read_text().splitlines()
               if ln.startswith("ExecStart=")][0]
    assert " --save " not in fw_exec

    # 3. fort_watch status derives the anchor (no --save).
    r = subprocess.run(
        [PY, str(ROOT / "scripts/fort_watch.py"),
         "--state-dir", str(state),
         "--save-dir", str(save_dir), "status"],
        capture_output=True, text=True, timeout=120)
    print("fort_watch status rc=", r.returncode)
    print(r.stdout)
    print(r.stderr, file=sys.stderr)
    assert r.returncode == 0
    status = json.loads(r.stdout[r.stdout.index("{"):])
    assert status["state"]["save"] == BASE, status["state"]
    assert status["crash"]["newest_backup"] == BACKUP

    # 4. Crash shape + restore through the derived anchor.
    fallen = save_dir / BACKUP
    (fallen / "world.sav").rename(fallen / "world.dat")
    print("STAGED crash shape: pointer folder world.dat-only, "
          "base loadable-but-stale (live signature)")
    ctx = fw.WatchContext(state_dir=state, save=RETIRED,
                          df_dir=SCRATCH / "df",
                          save_dir=save_dir)
    anchor = fw.refresh_lineage_anchor(ctx)
    print(f"refresh_lineage_anchor: {RETIRED} -> {anchor}")
    assert anchor == BASE
    backup, error = fw.restore_base_from_newest_backup(
        save_dir, ctx.save, allow_loadable_base=True)
    print(f"restore: backup={backup} error={error}")
    assert error is None and backup == OLDER  # BACKUP fell
    fw.write_restored_pointer(ctx, backup)
    got = sp.read_pointer(state / "live-save.json")
    print(f"pointer after restore: {got}")
    assert got["save"] == BASE
    assert got["source"] == "fort-watch-restore"
    base_hash = sha(save_dir / BASE / "world.sav")
    backup_hash = sha(save_dir / OLDER / "world.sav")
    print(f"restored base world.sav sha256={base_hash}")
    print(f"backup {OLDER} world.sav sha256={backup_hash}")
    assert base_hash == backup_hash
    assert list(save_dir.glob(f"{BASE}-dead-*")), "aside kept"

    # 5. Pruner dry-run derives from the pointer alone.
    r = subprocess.run(
        [PY, str(ROOT / "scripts/prune_backups.py"),
         "--save-dir", str(save_dir),
         "--save-pointer", str(state / "live-save.json")],
        capture_output=True, text=True, timeout=120)
    print("prune_backups rc=", r.returncode)
    print(r.stdout)
    print(r.stderr, file=sys.stderr)
    assert r.returncode == 0
    assert f"lineage anchor derived" in r.stdout
    assert BASE in r.stdout
    print("RIG-OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
