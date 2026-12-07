#!/usr/bin/env python3
"""Take a pre-suspend checkpoint of the scratch fort.

Triggers a daemon quicksave (POST /v1/control/quicksave), waits
for it to finish (GET /v1/control/daemon quicksave state), then
copies the on-disk save dir to the checkpoint dir. The game has
AUTOSAVE:NONE, so the on-disk save only moves on a quicksave —
the copy is the game state at the quicksave, not at load.

Usage (on Mikey's machine, from the worktree):
  /home/mikey/urist/.venv/bin/python \
    proof/edem-rebuild-restore/checkpoint.py [STATE_DIR] [DEST]
Defaults: state = .../edem-rebuild-restore/state,
dest = .../edem-rebuild-restore/presuspend-save
"""
import json
import shutil
import sys
import time
import urllib.request
from pathlib import Path

SCRATCH = Path("/home/mikey/urist/scratch/edem-rebuild-restore")
SAVE = SCRATCH / "df" / "data" / "save" / "region2-00125-04-01"
BASE = "http://127.0.0.1:8801"


def _token(state_dir: Path) -> str:
    return (state_dir / "token").read_text().strip()


def call(method: str, path: str, token: str, body=None):
    req = urllib.request.Request(
        BASE + path, method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": "Bearer " + token,
                 "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read())


def _save_root() -> Path:
    return SCRATCH / "df" / "data" / "save"


def _world_sav_mtime() -> float:
    p = SAVE / "world.sav"
    return p.stat().st_mtime if p.exists() else 0.0


def _backup_dirs() -> set[str]:
    root = _save_root()
    return {p.name for p in root.iterdir()
            if p.is_dir() and p.name != SAVE.name
            and p.name != "current"} if root.is_dir() else set()


def main(argv) -> int:
    state_dir = Path(argv[1]) if len(argv) > 1 else SCRATCH / "state"
    dest = Path(argv[2]) if len(argv) > 2 else SCRATCH / "presuspend-save"
    token = _token(state_dir)
    # A quicksave that reports "done" may have done nothing:
    # the worker returns done even when _quicksave_if_due bails
    # early (live: save-dir-unknown, daemon_error event 142 —
    # a worktree daemon's df_dir defaults to the worktree's
    # nonexistent third_party/df_47_05, so the resolver cannot
    # validate the region dir). Verify the save LANDED — the
    # region world.sav must advance and a new dated backup dir
    # must appear — or fail loudly instead of checkpointing a
    # stale save.
    before_mtime = _world_sav_mtime()
    before_backups = _backup_dirs()
    print("requesting quicksave ...", flush=True)
    print(call("POST", "/v1/control/quicksave", token, {}), flush=True)
    for _ in range(60):
        st = call("GET", "/v1/control/daemon", token)
        qs = st.get("quicksave") or {}
        print(f"quicksave state: {qs.get('state')}", flush=True)
        if qs.get("state") == "done":
            break
        if qs.get("state") == "error":
            print(f"quicksave failed: {qs.get('error')}",
                  file=sys.stderr)
            return 1
        time.sleep(5)
    else:
        print("quicksave did not finish in 300 s", file=sys.stderr)
        return 1
    after_mtime = _world_sav_mtime()
    new_backups = _backup_dirs() - before_backups
    if after_mtime <= before_mtime and not new_backups:
        print("quicksave reported done but NO save landed: "
              f"world.sav mtime {before_mtime} -> {after_mtime}, "
              f"no new backup dir — check the journal for "
              "daemon_error/quicksave_skipped (likely df_dir: "
              "the daemon config must point df_dir at the "
              "scratch DF tree)", file=sys.stderr)
        return 1
    print(f"save landed: world.sav mtime {before_mtime} -> "
          f"{after_mtime}, new backup dirs: {sorted(new_backups)}",
          flush=True)
    # The checkpoint is the NEW dated backup (a snapshot), not
    # the region dir (whose world.sav advances on every save).
    src = None
    if new_backups:
        src = _save_root() / sorted(new_backups)[-1]
    if src is None or not src.is_dir():
        print("no new dated backup dir to copy", file=sys.stderr)
        return 1
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(src, dest)
    print(f"checkpoint copied: {src} -> {dest}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
