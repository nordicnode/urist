"""Offline tests for the live-save pointer (2026-12-11).

Defect: systemd/urist-df-main.service pinned
gen2-region7-00332-01-15 --exact while the live fort was the
dated backup gen2-region7-00332-0-00341-04-05 — installing
the supervisor would have rolled the fort back ~9 years.
The pin now follows <state-dir>/live-save.json
(dfagent_harness.save_pointer), written by the daemon's
verified quicksave, fort_watch restores, and
install-supervisor.sh --save; run_df resolves {save} from it
and refuses (exit 2) on a missing/torn pointer save instead
of falling back to the stale base.

No game, no systemd: temp save dirs with sparse world.sav
files, a temp journal.db, stubbed systemctl/id for the
install script.
"""
from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "scripts" / "supervisor"))

from dfagent_harness import save_pointer as sp  # noqa: E402
import run_df  # noqa: E402

BASE = "gen2-region7-00332-01-15"
BACKUP_334 = "gen2-region7-00332-0-00334-07-15"
BACKUP_341 = "gen2-region7-00332-0-00341-04-05"
BIG = sp.MIN_BACKUP_SAV_BYTES + 1


def _save(save_dir: Path, name: str, size: int = BIG) -> Path:
    d = save_dir / name
    d.mkdir(parents=True, exist_ok=True)
    with open(d / "world.sav", "wb") as fh:
        fh.truncate(size)
    return d


def _journal(path: Path, year: int, tick: int) -> Path:
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE decisions (id INTEGER PRIMARY "
                 "KEY, at REAL, tick INTEGER, year INTEGER)")
    conn.execute("CREATE TABLE daemon_events (id INTEGER "
                 "PRIMARY KEY, at REAL, tick INTEGER, "
                 "kind TEXT, detail TEXT, year INTEGER)")
    conn.execute("INSERT INTO decisions VALUES (1, 0, ?, ?)",
                 (tick, year))
    # Absolute-tick noise row: must be ignored, not read as
    # a year_tick.
    conn.execute("INSERT INTO daemon_events VALUES "
                 "(1, 0, 137604035, 'x', '', ?)", (year,))
    conn.commit()
    conn.close()
    return path


@pytest.fixture()
def layout(tmp_path):
    save_dir = tmp_path / "save"
    state = tmp_path / "state"
    save_dir.mkdir()
    state.mkdir()
    return save_dir, state, state / sp.POINTER_FILENAME


def _resolve(save_dir, pointer, journal=None, dead=None):
    return sp.resolve_live_save(save_dir, pointer, BASE,
                                journal, dead)


# -- naming / pointer file ------------------------------------

def test_parse_save_date():
    assert sp.parse_save_date(BACKUP_341) == (341, 4, 5)
    assert sp.parse_save_date(BASE) == (332, 1, 15)
    assert sp.parse_save_date("region1") is None
    assert sp.parse_save_date(None) is None
    assert sp.parse_save_date("x-00341-13-01") is None


@pytest.mark.parametrize("bad", ["", None, 3, ".", "..",
                                 "a/b", "a b", "a\\b"])
def test_validate_save_name_rejects(bad):
    with pytest.raises(sp.SavePointerError):
        sp.validate_save_name(bad)


def test_pointer_roundtrip_and_missing(layout):
    _sd, _st, pointer = layout
    assert sp.read_pointer(pointer) is None
    sp.write_pointer(pointer, BACKUP_341, source="test")
    got = sp.read_pointer(pointer)
    assert got == {"save": BACKUP_341, "source": "test",
                   "date": (341, 4, 5)}


@pytest.mark.parametrize("raw", ["not json", "[1]", "{}",
                                 '{"save": "a/b"}',
                                 '{"save": ""}'])
def test_malformed_pointer_refuses(layout, raw):
    save_dir, _st, pointer = layout
    _save(save_dir, BASE)
    pointer.write_text(raw)
    with pytest.raises(sp.SavePointerError):
        _resolve(save_dir, pointer)


# -- resolution ------------------------------------------------

def test_missing_pointer_advances_past_stale_base(layout):
    # The 2026-12-11 live shape: base 332, backups to 341,
    # journal at 341. Resolution must land on 341, never 332.
    save_dir, state, pointer = layout
    _save(save_dir, BASE)
    _save(save_dir, BACKUP_334)
    _save(save_dir, BACKUP_341)
    journal = _journal(state / "journal.db", 341, 113_416)
    save, log = _resolve(save_dir, pointer, journal)
    assert save == BACKUP_341
    assert any("stale" in line for line in log)


def test_missing_pointer_no_backup_loads_fallback(layout):
    save_dir, _st, pointer = layout
    _save(save_dir, BASE)
    save, _log = _resolve(save_dir, pointer)
    assert save == BASE


def test_missing_pointer_missing_fallback_refuses(layout):
    save_dir, _st, pointer = layout
    with pytest.raises(sp.SavePointerError):
        _resolve(save_dir, pointer)


def test_pointer_save_missing_refuses_no_fallback(layout):
    # Pointer names a gone save; the stale base exists.
    # Loading the base would be the silent rollback.
    save_dir, _st, pointer = layout
    _save(save_dir, BASE)
    sp.write_pointer(pointer, BACKUP_341, source="daemon")
    with pytest.raises(sp.SavePointerError):
        _resolve(save_dir, pointer)


def test_pointer_save_torn_refuses(layout):
    save_dir, _st, pointer = layout
    _save(save_dir, BACKUP_341, size=0)
    sp.write_pointer(pointer, BACKUP_341, source="daemon")
    with pytest.raises(sp.SavePointerError):
        _resolve(save_dir, pointer)


def test_lagging_pointer_advances_to_newer_backup(layout):
    save_dir, state, pointer = layout
    _save(save_dir, BASE)
    _save(save_dir, BACKUP_334)
    _save(save_dir, BACKUP_341)
    sp.write_pointer(pointer, BACKUP_334,
                     source="daemon-quicksave")
    journal = _journal(state / "journal.db", 341, 113_416)
    save, log = _resolve(save_dir, pointer, journal)
    assert save == BACKUP_341
    assert any("lagged" in line for line in log)


def test_manual_pointer_rollback_respected_loudly(layout):
    save_dir, state, pointer = layout
    _save(save_dir, BASE)
    _save(save_dir, BACKUP_341)
    sp.write_pointer(pointer, BASE, source="manual-install")
    journal = _journal(state / "journal.db", 341, 113_416)
    save, log = _resolve(save_dir, pointer, journal)
    assert save == BASE
    assert any("deliberate" in line for line in log)


def test_backup_postdating_journal_does_not_hijack(layout):
    # A future-dated backup the journal never reached must
    # not advance a lagging pointer...
    save_dir, state, pointer = layout
    _save(save_dir, BASE)
    _save(save_dir, BACKUP_334)
    _save(save_dir, BACKUP_341)
    sp.write_pointer(pointer, BACKUP_334,
                     source="daemon-quicksave")
    journal = _journal(state / "journal.db", 334, 100_000)
    save, log = _resolve(save_dir, pointer, journal)
    assert save == BACKUP_334
    assert any("never" in line for line in log)
    # ...and with no pointer at all it refuses to guess.
    pointer.unlink()
    with pytest.raises(sp.SavePointerError):
        _resolve(save_dir, pointer, journal)


def test_denylisted_and_torn_backups_skipped(layout):
    save_dir, state, pointer = layout
    _save(save_dir, BASE)
    _save(save_dir, BACKUP_334)
    _save(save_dir, BACKUP_341)
    dead = state / "dead-saves.txt"
    dead.write_text(f"# dead ends\n{BACKUP_341}\n")
    save, _log = _resolve(save_dir, pointer, dead=dead)
    assert save == BACKUP_334
    # Torn newest (below H6 floor) is skipped the same way.
    dead.write_text("")
    _save(save_dir, BACKUP_341, size=10)
    save, _log = _resolve(save_dir, pointer, dead=dead)
    assert save == BACKUP_334


def test_journal_ahead_of_save_warns_not_refuses(layout):
    # Unsaved play after the last quicksave: journal ahead
    # is normal crash loss, logged loudly, load proceeds.
    save_dir, state, pointer = layout
    _save(save_dir, BASE)
    _save(save_dir, BACKUP_341)
    sp.write_pointer(pointer, BACKUP_341,
                     source="daemon-quicksave")
    journal = _journal(state / "journal.db", 341, 113_416)
    save, log = _resolve(save_dir, pointer, journal)
    assert save == BACKUP_341
    assert any("behind the journal" in line for line in log)


def test_journal_latest_date_ignores_absolute_ticks(tmp_path):
    journal = _journal(tmp_path / "journal.db", 341, 113_416)
    # 113416 ticks = day 94 of the year = month 4, day 11.
    assert sp.journal_latest_date(journal) == (341, 4, 11)
    assert sp.journal_latest_date(tmp_path / "gone.db") is None
    assert sp.journal_latest_date(None) is None


# -- manual --save validation ----------------------------------

def test_check_manual_save_older_needs_allow(layout):
    save_dir, state, _pointer = layout
    _save(save_dir, BASE)
    _save(save_dir, BACKUP_341)
    with pytest.raises(sp.SavePointerError):
        sp.check_manual_save(save_dir, BASE, BASE)
    log = sp.check_manual_save(save_dir, BASE, BASE,
                               allow_older=True)
    assert any("explicitly allowed" in line for line in log)
    sp.check_manual_save(save_dir, BACKUP_341, BASE)
    with pytest.raises(sp.SavePointerError):
        sp.check_manual_save(save_dir, "nope-00341-01-01", BASE)


# -- run_df wiring ----------------------------------------------

def test_run_df_resolves_and_persists_pointer(layout):
    save_dir, _state, pointer = layout
    _save(save_dir, BASE)
    _save(save_dir, BACKUP_341)
    cmd = run_df.resolve_pointer_reload(
        "python reload_fort.py {save} --exact --force",
        pointer=str(pointer), fallback_save=BASE,
        save_dir=str(save_dir))
    assert BACKUP_341 in cmd and "{save}" not in cmd
    assert sp.read_pointer(pointer)["save"] == BACKUP_341
    assert sp.read_pointer(pointer)["source"] == \
        "supervisor-resolve"


def test_run_df_pointer_without_placeholder_refuses(layout):
    save_dir, _state, pointer = layout
    # run_df loads save_pointer by file (no package import),
    # so its exception class is that module's own.
    with pytest.raises(
            run_df._load_save_pointer().SavePointerError):
        run_df.resolve_pointer_reload(
            "python reload_fort.py fixed --exact",
            pointer=str(pointer), fallback_save=BASE,
            save_dir=str(save_dir))


def test_run_df_main_refuses_missing_pointer_save(layout):
    save_dir, state, pointer = layout
    _save(save_dir, BASE)  # stale base must NOT be loaded
    sp.write_pointer(pointer, BACKUP_341, source="daemon")
    df_dir = state / "df"
    df_dir.mkdir()
    r = subprocess.run(
        [sys.executable,
         str(ROOT / "scripts" / "supervisor" / "run_df.py"),
         "--df-dir", str(df_dir), "--display", ":99",
         "--reload-cmd", f"{sys.executable} -c pass {{save}}",
         "--name", "test",
         "--save-pointer", str(pointer),
         "--fallback-save", BASE,
         "--save-dir", str(save_dir)],
        capture_output=True, text=True, timeout=60)
    assert r.returncode == 2
    assert "REFUSING" in r.stdout


# -- daemon + fort_watch writers --------------------------------

def test_daemon_pointer_writer(layout):
    from dfagent_harness.daemon import Daemon, DaemonConfig
    _sd, state, pointer = layout
    d = object.__new__(Daemon)
    d.state_dir = state
    d.df_dir = state / "df"
    d.config = DaemonConfig(live_checkpoint_keep=0)
    events = []
    d.journal = type("J", (), {
        "log_event": lambda self, k, m="": events.append(k)})()
    d._write_live_save_pointer(BACKUP_341, "daemon-quicksave")
    assert sp.read_pointer(pointer)["save"] == BACKUP_341
    assert events == []


def test_daemon_pointer_writer_checkpoints_outside_df_tree(layout):
    """2026-12-13: the pointer write (verified quicksave) also
    schedules a live checkpoint in the state dir; a second
    write of the same save dedupes instead of copying again."""
    from dfagent_harness import checkpoints as cp
    from dfagent_harness.daemon import Daemon, DaemonConfig
    _sd, state, pointer = layout
    df_dir = state.parent / "df"
    _save(df_dir / "data" / "save", BACKUP_341, size=4096)
    d = object.__new__(Daemon)
    d.state_dir = state
    d.df_dir = df_dir
    d.config = DaemonConfig(min_free_disk_bytes=0)
    import threading
    d._live_checkpoint_lock = threading.Lock()
    events = []
    d.journal = type("J", (), {
        "log_event": lambda self, k, m="": events.append((k, m))})()
    d._write_live_save_pointer(BACKUP_341, "daemon-quicksave")
    latest = cp.latest_live_checkpoint(state / "checkpoints")
    assert latest is not None
    path, manifest = latest
    assert manifest["source_save"] == BACKUP_341
    assert cp.verify_checkpoint(path)["name"] == manifest["name"]
    assert [k for k, _m in events] == ["live_checkpoint"]
    d._write_live_save_pointer(BACKUP_341, "daemon-quicksave")
    assert len(cp.list_checkpoints(state / "checkpoints")) == 1
    assert [k for k, _m in events] == ["live_checkpoint"]


def test_fort_watch_effective_save_and_restore(layout):
    import fort_watch as fw
    save_dir, state, pointer = layout
    _save(save_dir, BASE)
    _save(save_dir, BACKUP_334)
    _save(save_dir, BACKUP_341)
    # Loaded folder fell: pointer folder world.dat-only,
    # base loadable-but-stale.
    fallen = save_dir / BACKUP_341
    (fallen / "world.sav").rename(fallen / "world.dat")
    sp.write_pointer(pointer, BACKUP_341,
                     source="daemon-quicksave")
    ctx = fw.WatchContext(state_dir=state, save=BASE,
                          df_dir=state / "df",
                          save_dir=save_dir)
    assert fw.effective_save(ctx) == BACKUP_341
    assert fw.base_save_state(save_dir, BACKUP_341) == \
        "dat_only"
    # Restore over the stale loadable base (preserved aside),
    # then the pointer aims at the restored base.
    backup, error = fw.restore_base_from_newest_backup(
        save_dir, BASE, allow_loadable_base=True)
    assert error is None and backup == BACKUP_334
    fw.write_restored_pointer(ctx, backup)
    got = sp.read_pointer(pointer)
    assert got["save"] == BASE
    assert got["source"] == "fort-watch-restore"
    assert list(save_dir.glob(f"{BASE}-dead-*"))


def test_fort_watch_restore_refuses_loadable_by_default(layout):
    import fort_watch as fw
    save_dir, _state, _pointer = layout
    _save(save_dir, BASE)
    _save(save_dir, BACKUP_341)
    backup, error = fw.restore_base_from_newest_backup(
        save_dir, BASE)
    assert backup is None and "refusing" in error


# -- install-supervisor.sh --save --------------------------------

def _install_harness(tmp_path):
    """Scratch harness: real script + units + src, stub
    systemctl/id, temp unit/state/save dirs."""
    import shutil
    harness = tmp_path / "harness"
    (harness / "scripts").mkdir(parents=True)
    (harness / "systemd").mkdir()
    shutil.copy(ROOT / "scripts" / "install-supervisor.sh",
                harness / "scripts" / "install-supervisor.sh")
    for unit in (ROOT / "systemd").glob("urist-*"):
        shutil.copy(unit, harness / "systemd" / unit.name)
    os.symlink(ROOT / "src", harness / "src")
    venv_bin = harness / ".venv" / "bin"
    venv_bin.mkdir(parents=True)
    os.symlink(sys.executable, venv_bin / "python")
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for name, body in (
            ("systemctl",
             "#!/bin/sh\n"
             "case \"$1\" in is-active) exit 3;; *) exit 0;; esac\n"),
            ("id", "#!/bin/sh\necho 0\n")):
        p = bindir / name
        p.write_text(body)
        p.chmod(0o755)
    units = tmp_path / "units"
    units.mkdir()
    run_dir = tmp_path / "run-systemd"
    run_dir.mkdir()
    state = tmp_path / "state"
    state.mkdir()
    save_dir = tmp_path / "save"
    save_dir.mkdir()
    env = dict(os.environ)
    env["PATH"] = str(bindir) + os.pathsep + env["PATH"]
    env["URIST_SYSTEMD_UNIT_DIR"] = str(units)
    env["URIST_SYSTEMD_RUN_DIR"] = str(run_dir)
    env["URIST_STATE_DIR"] = str(state)
    env["URIST_SAVE_DIR"] = str(save_dir)
    script = harness / "scripts" / "install-supervisor.sh"
    return script, env, state, save_dir


def _run_install(script, env, *argv):
    return subprocess.run(["bash", str(script), *argv],
                          capture_output=True, text=True,
                          timeout=60, env=env)


def test_install_save_sets_pointer_install_only(tmp_path):
    script, env, state, save_dir = _install_harness(tmp_path)
    _save(save_dir, BASE)
    _save(save_dir, BACKUP_341)
    r = _run_install(script, env, "--install-only",
                     "--save", BACKUP_341)
    assert r.returncode == 0, r.stderr
    pointer = state / sp.POINTER_FILENAME
    assert sp.read_pointer(pointer)["save"] == BACKUP_341
    assert sp.read_pointer(pointer)["source"] == \
        "manual-install"


def test_install_save_older_refused_without_allow(tmp_path):
    script, env, state, save_dir = _install_harness(tmp_path)
    _save(save_dir, BASE)
    _save(save_dir, BACKUP_341)
    r = _run_install(script, env, "--install-only",
                     "--save", BASE)
    assert r.returncode == 7
    assert not (state / sp.POINTER_FILENAME).exists()
    r = _run_install(script, env, "--install-only",
                     "--save", BASE, "--allow-older-save")
    assert r.returncode == 0, r.stderr
    assert sp.read_pointer(
        state / sp.POINTER_FILENAME)["save"] == BASE


def test_install_preflight_refuses_broken_pointer(tmp_path):
    script, env, state, save_dir = _install_harness(tmp_path)
    _save(save_dir, BASE)
    sp.write_pointer(state / sp.POINTER_FILENAME, BACKUP_341,
                     source="daemon-quicksave")
    r = _run_install(script, env, "--install-only")
    assert r.returncode == 7
    assert "REFUSING" in r.stderr or "refus" in r.stderr


def test_install_preflight_no_pointer_refuses_to_guess(tmp_path):
    # No pointer, dated backups on disk (2026-12-14): there
    # is no lineage to derive and no hardcoded anchor to
    # fall back on, so install REFUSES and names --save
    # instead of guessing which fort is live. --save then
    # bootstraps the pointer every consumer derives from.
    script, env, state, save_dir = _install_harness(tmp_path)
    _save(save_dir, BASE)
    _save(save_dir, BACKUP_341)
    r = _run_install(script, env, "--install-only")
    assert r.returncode == 7
    assert "--save" in r.stderr
    assert not (state / sp.POINTER_FILENAME).exists()
    r = _run_install(script, env, "--install-only",
                     "--save", BACKUP_341)
    assert r.returncode == 0, r.stderr
    assert sp.read_pointer(
        state / sp.POINTER_FILENAME)["save"] == BACKUP_341


def test_install_unknown_arg_refused(tmp_path):
    script, env, _state, _sd = _install_harness(tmp_path)
    r = _run_install(script, env, "--bogus")
    assert r.returncode == 2


def test_pruner_never_deletes_pointer_folder(layout):
    import prune_backups as pb
    save_dir, state, pointer = layout
    _save(save_dir, BASE)
    old = _save(save_dir, BACKUP_334)
    _save(save_dir, BACKUP_341)
    # Age everything past the min-age floor; keep-newest=1
    # and weekly keeps would otherwise expose BACKUP_334.
    import time as _time
    past = _time.time() - 30 * 86400
    for d in save_dir.iterdir():
        os.utime(d / "world.sav", (past, past))
    sp.write_pointer(pointer, BACKUP_334,
                     source="manual-install")
    plan = pb.run_prune(save_dir, BASE, keep_newest=1,
                        min_age_days=7, delete=False,
                        log=lambda *a: None,
                        save_pointer=pointer)
    assert BACKUP_334 not in plan["to_delete"]
    entry = next(e for e in plan["backups"]
                 if e["name"] == BACKUP_334)
    assert "live-save-pointer" in entry["keep_reasons"]
    with pytest.raises(ValueError):
        pb._guarded_delete(
            save_dir, BASE, BACKUP_334, BACKUP_341, 7,
            protected_names=frozenset({BACKUP_334}))
    assert old.is_dir()


def test_install_preflight_skips_partial_save_dir(tmp_path):
    # Save dir exists (other tests create region folders in
    # it) but neither fallback nor pointer: nothing to
    # resolve yet, install proceeds; run_df refuses at boot
    # if it stays that way.
    script, env, _state, save_dir = _install_harness(tmp_path)
    (save_dir / "region5").mkdir()
    r = _run_install(script, env, "--install-only")
    assert r.returncode == 0, r.stderr


def test_daemon_checkpoint_refuses_traversal_save_name(layout):
    from dfagent_harness.daemon import Daemon, DaemonConfig
    _sd, state, _pointer = layout
    d = object.__new__(Daemon)
    d.state_dir = state
    d.df_dir = state.parent / "df"
    d.config = DaemonConfig(min_free_disk_bytes=0)
    d._live_checkpoint_lock = __import__("threading").Lock()
    events = []
    d.journal = type("J", (), {
        "log_event": lambda self, k, m="": events.append((k, m))})()
    for bad in ("../escape", "a/b", "..", ""):
        d._checkpoint_live_save(bad, "test")
    assert len(events) == 4
    assert all(k == "daemon_error" for k, _m in events)
    assert not (state / "checkpoints").exists()


# -- lineage anchor derivation (2026-12-14) ---------------------
# Live shape that day: pointer gen2-region6-01050-0-01052-11-06
# (daemon-quicksave), base gen2-region6-01050-01-15 on disk,
# while every hardcoded anchor still named the retired
# gen2-region7-00332-01-15 — a crash restore would have
# searched a lineage with no backups in it.

LIVE_BASE = "gen2-region6-01050-01-15"
LIVE_BACKUP = "gen2-region6-01050-0-01052-11-06"
LIVE_BACKUP_NEWER = "gen2-region6-01050-0-01052-12-01"


def test_derive_anchor_from_live_pointer_shape(layout):
    save_dir, _state, _pointer = layout
    _save(save_dir, LIVE_BASE)
    _save(save_dir, LIVE_BACKUP)
    # A stale pinned anchor from another lineage does not
    # win over the derived one.
    assert sp.derive_lineage_anchor(
        save_dir, LIVE_BACKUP, pinned=BASE) == LIVE_BASE
    # A base-folder pointer is its own anchor, even with a
    # same-prefix raw region folder beside it.
    (save_dir / "gen2-region6").mkdir()
    assert sp.derive_lineage_anchor(
        save_dir, LIVE_BASE) == LIVE_BASE
    # Full-name stem (base <= 20 chars): region2 shape.
    _save(save_dir, "region2-00125-04-12")
    _save(save_dir, "region2-00125-04-12-00129-07-03")
    assert sp.derive_lineage_anchor(
        save_dir, "region2-00125-04-12-00129-07-03") == \
        "region2-00125-04-12"


def test_derive_anchor_asides_and_missing_base(layout):
    save_dir, _state, _pointer = layout
    _save(save_dir, LIVE_BASE)
    _save(save_dir, LIVE_BACKUP)
    # Crash-evidence asides share the truncated stem; they
    # are never anchor candidates (no ambiguity from them).
    _save(save_dir, f"{LIVE_BASE}-dead-20261214-000000")
    _save(save_dir, f"{LIVE_BASE}-crash-01052-11-06")
    assert sp.derive_lineage_anchor(
        save_dir, LIVE_BACKUP) == LIVE_BASE
    # Base gone: the loaded folder itself is the anchor
    # (restore into it), never a different fort.
    import shutil
    shutil.rmtree(save_dir / LIVE_BASE)
    assert sp.derive_lineage_anchor(
        save_dir, LIVE_BACKUP) == LIVE_BACKUP


def test_derive_anchor_ambiguous_refuses(layout):
    save_dir, _state, _pointer = layout
    # Two bases sharing the 20-char truncated stem.
    _save(save_dir, LIVE_BASE)
    _save(save_dir, "gen2-region6-01050-02-01")
    _save(save_dir, LIVE_BACKUP)
    with pytest.raises(sp.SavePointerError):
        sp.derive_lineage_anchor(save_dir, LIVE_BACKUP)
    # An explicit pin disambiguates.
    assert sp.derive_lineage_anchor(
        save_dir, LIVE_BACKUP, pinned=LIVE_BASE) == LIVE_BASE


def test_resolve_derives_lineage_without_fallback(layout):
    # Lagging region6 pointer + newer region6 backup, NO
    # fallback anchor passed (the unit shape after the fix):
    # resolution advances within the pointer's own lineage.
    save_dir, state, pointer = layout
    _save(save_dir, LIVE_BASE)
    _save(save_dir, LIVE_BACKUP)
    _save(save_dir, LIVE_BACKUP_NEWER)
    _save(save_dir, BASE)  # retired fort also on disk
    sp.write_pointer(pointer, LIVE_BACKUP,
                     source="daemon-quicksave")
    journal = _journal(state / "journal.db", 1052, 380_000)
    save, log = sp.resolve_live_save(save_dir, pointer, None,
                                     journal)
    assert save == LIVE_BACKUP_NEWER
    assert any(LIVE_BASE in line for line in log)


def test_resolve_missing_pointer_no_fallback_refuses(layout):
    save_dir, _state, pointer = layout
    _save(save_dir, LIVE_BASE)
    _save(save_dir, LIVE_BACKUP)
    with pytest.raises(sp.SavePointerError) as exc:
        sp.resolve_live_save(save_dir, pointer)
    assert "--save" in str(exc.value)


def test_check_manual_save_uses_own_lineage(layout):
    # Choosing the live region6 base while a NEWER region7
    # backup exists must not be blocked by the retired
    # fort; choosing it while a newer region6 backup exists
    # is a rollback and needs --allow-older-save.
    save_dir, _state, _pointer = layout
    _save(save_dir, LIVE_BASE)
    _save(save_dir, BASE)
    _save(save_dir, BACKUP_341)
    sp.check_manual_save(save_dir, LIVE_BASE)
    _save(save_dir, LIVE_BACKUP)
    with pytest.raises(sp.SavePointerError):
        sp.check_manual_save(save_dir, LIVE_BASE)


def test_fort_watch_anchor_follows_pointer_lineage(layout):
    import fort_watch as fw
    save_dir, state, pointer = layout
    _save(save_dir, LIVE_BASE)
    _save(save_dir, LIVE_BACKUP)
    sp.write_pointer(pointer, LIVE_BACKUP,
                     source="daemon-quicksave")
    # Watcher started with the stale retired anchor (the
    # pre-fix unit pin): one refresh follows the pointer.
    ctx = fw.WatchContext(state_dir=state, save=BASE,
                          df_dir=state / "df",
                          save_dir=save_dir)
    assert fw.refresh_lineage_anchor(ctx) == LIVE_BASE
    assert ctx.save == LIVE_BASE
    # The restore search now finds the region6 backup.
    assert fw.newest_intact_backup(
        save_dir, ctx.save) == LIVE_BACKUP
    # An explicitly pinned --save stays pinned.
    ctx2 = fw.WatchContext(state_dir=state, save=BASE,
                           save_pinned=True,
                           df_dir=state / "df",
                           save_dir=save_dir)
    assert fw.refresh_lineage_anchor(ctx2) == BASE


def test_fort_watch_main_derives_anchor(layout, capsys):
    import fort_watch as fw
    save_dir, state, pointer = layout
    _save(save_dir, LIVE_BASE)
    _save(save_dir, LIVE_BACKUP)
    sp.write_pointer(pointer, LIVE_BACKUP,
                     source="daemon-quicksave")
    r = fw.main(["--state-dir", str(state),
                 "--save-dir", str(save_dir), "status"])
    assert r == 0
    assert LIVE_BASE in capsys.readouterr().out
    # No pointer and no --save: refuse, never guess.
    pointer.unlink()
    r = fw.main(["--state-dir", str(state),
                 "--save-dir", str(save_dir), "status"])
    assert r == 2


def test_pruner_derives_anchor_from_pointer(layout):
    import prune_backups as pb
    save_dir, _state, pointer = layout
    _save(save_dir, LIVE_BASE)
    _save(save_dir, LIVE_BACKUP)
    _save(save_dir, LIVE_BACKUP_NEWER)
    sp.write_pointer(pointer, LIVE_BACKUP,
                     source="daemon-quicksave")
    plan = pb.run_prune(save_dir, None, keep_newest=24,
                        min_age_days=7, delete=False,
                        log=lambda *a: None,
                        save_pointer=pointer)
    assert plan["save"] == LIVE_BASE
    assert {e["name"] for e in plan["backups"]} == \
        {LIVE_BACKUP, LIVE_BACKUP_NEWER}
    # Neither --save nor pointer: refuse.
    with pytest.raises(sp.SavePointerError):
        pb.run_prune(save_dir, None, log=lambda *a: None)
