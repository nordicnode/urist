"""Offline tests for the H9 backup pruner (scripts/prune_backups.py).

No game, no live save dir: every test builds a scratch save dir
in tmp. Fixture backup NAMES and in-game dates are the real live
ones (S2's truncated-stem backups, 2026-12-03 listing); the
world.sav files are tiny stubs — size is irrelevant to pruning
(only presence + mtime matter), so no live-sized fixtures are
needed. The delete path is exercised here, on scratch copies
only; the track never runs --delete against real data.
"""

import json
import os
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import prune_backups as pb  # noqa: E402

SAVE = "gen2-region7-00332-01-15"
STEM = "gen2-region7-00332-0"
NOW = 1_800_000_000.0
OLD = NOW - 30 * 86400.0
YOUNG = NOW - 3600.0

#: Real S2 dated-backup names (live listing 2026-12-03), used
#: for the stem-matching tests.
REAL_00332 = [
    "gen2-region7-00332-0-00332-04-27",
    "gen2-region7-00332-0-00332-08-01",
    "gen2-region7-00332-0-00332-11-21",
    "gen2-region7-00332-0-00332-12-06",
]
#: In-game dates spanning three in-game weeks (DF week = 7
#: days): 01-01..01-03 are week 0, 01-08..01-09 week 1, 01-15
#: week 2.
WEEK_DATES = [
    "00332-01-01",
    "00332-01-02",
    "00332-01-03",
    "00332-01-08",
    "00332-01-09",
    "00332-01-15",
]


def _make_save_dir(tmp: Path, names, mtimes=None, save=SAVE):
    """Scratch save dir holding the pinned folder plus one
    dated-backup dir per name (each with a stub world.sav).
    ``mtimes`` maps name -> world.sav mtime (default OLD)."""
    save_dir = tmp / "save"
    (save_dir / save).mkdir(parents=True)
    (save_dir / save / "world.sav").write_bytes(b"x")
    for name in names:
        folder = save_dir / name
        folder.mkdir()
        (folder / "world.sav").write_bytes(b"x")
        mtime = (mtimes or {}).get(name, OLD)
        os.utime(folder / "world.sav", (mtime, mtime))
    return save_dir


class TestStemMatching(unittest.TestCase):
    def test_truncated_stem_backups_listed(self):
        with tempfile.TemporaryDirectory() as tmp:
            save_dir = _make_save_dir(Path(tmp), REAL_00332)
            plan = pb.plan_prune(
                save_dir, SAVE, keep_newest=24, min_age_days=0, now=NOW
            )
            self.assertEqual([e["name"] for e in plan["backups"]], REAL_00332)

    def test_other_stem_backups_never_mixed_in(self):
        # A region2 backup sharing the dir must not appear in
        # the S2 plan, nor vice versa.
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            names = REAL_00332 + ["region2-00125-04-12-00129-01-01"]
            save_dir = _make_save_dir(tmp, names)
            (save_dir / "region2-00125-04-12").mkdir()
            (save_dir / "region2-00125-04-12" / "world.sav").write_bytes(b"x")
            s2 = pb.plan_prune(save_dir, SAVE, keep_newest=24, min_age_days=0, now=NOW)
            self.assertEqual([e["name"] for e in s2["backups"]], REAL_00332)
            r2 = pb.plan_prune(
                save_dir, "region2-00125-04-12", keep_newest=24, min_age_days=0, now=NOW
            )
            self.assertEqual(
                [e["name"] for e in r2["backups"]], ["region2-00125-04-12-00129-01-01"]
            )

    def test_contested_truncated_stem_lists_nothing(self):
        # A same-stem sibling save's dated backup makes the
        # truncated stem ambiguous: the shared rule then lists
        # nothing rather than risking the wrong dir.
        with tempfile.TemporaryDirectory() as tmp:
            names = REAL_00332 + ["gen2-region7-00332-01-16-00333-01-01"]
            save_dir = _make_save_dir(Path(tmp), names)
            plan = pb.plan_prune(
                save_dir, SAVE, keep_newest=24, min_age_days=0, now=NOW
            )
            self.assertEqual(plan["backups"], [])
            self.assertEqual(plan["to_delete"], [])


class TestWeekKey(unittest.TestCase):
    def test_week_boundaries(self):
        self.assertEqual(pb._week_key((332, 1, 1)), pb._week_key((332, 1, 7)))
        self.assertNotEqual(pb._week_key((332, 1, 7)), pb._week_key((332, 1, 8)))
        # Weeks run continuously across the year boundary.
        self.assertEqual(pb._week_key((332, 12, 28)) + 1, pb._week_key((333, 1, 1)))


class TestSelection(unittest.TestCase):
    def _week_plan(self, keep_newest, min_age_days=0):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        names = [f"{STEM}-{d}" for d in WEEK_DATES]
        save_dir = _make_save_dir(Path(tmp.name), names)
        return pb.plan_prune(
            save_dir, SAVE, keep_newest=keep_newest, min_age_days=min_age_days, now=NOW
        )

    def test_keep_newest_n_plus_weekly(self):
        plan = self._week_plan(keep_newest=2)
        # Newest 2 (01-15, 01-09) + weekly newest per week
        # (01-03, 01-09, 01-15) -> delete the rest.
        self.assertEqual(
            plan["to_delete"],
            [f"{STEM}-00332-01-01", f"{STEM}-00332-01-02", f"{STEM}-00332-01-08"],
        )
        self.assertEqual(
            plan["kept"],
            [f"{STEM}-00332-01-03", f"{STEM}-00332-01-09", f"{STEM}-00332-01-15"],
        )

    def test_larger_n_keeps_more(self):
        plan = self._week_plan(keep_newest=3)
        self.assertEqual(
            plan["to_delete"], [f"{STEM}-00332-01-01", f"{STEM}-00332-01-02"]
        )

    def test_newest_never_deleted(self):
        plan = self._week_plan(keep_newest=1)
        newest = f"{STEM}-00332-01-15"
        self.assertNotIn(newest, plan["to_delete"])
        self.assertIn(
            "newest",
            [e for e in plan["backups"] if e["name"] == newest][0]["keep_reasons"],
        )

    def test_young_never_deleted(self):
        with tempfile.TemporaryDirectory() as tmp:
            names = [f"{STEM}-{d}" for d in WEEK_DATES]
            save_dir = _make_save_dir(
                Path(tmp), names, mtimes={n: YOUNG for n in names}
            )
            plan = pb.plan_prune(
                save_dir, SAVE, keep_newest=1, min_age_days=7.0, now=NOW
            )
            self.assertEqual(plan["to_delete"], [])
            self.assertTrue(all("young" in e["keep_reasons"] for e in plan["backups"]))

    def test_age_unknown_is_kept(self):
        # A backup whose mtimes cannot be read is kept, never
        # deleted on an unknown age.
        self.assertIsNone(pb._backup_age_days(Path("/nonexistent-dir"), "nope", NOW))


class TestGuards(unittest.TestCase):
    def test_pinned_save_refused(self):
        self.assertTrue(pb._is_protected(SAVE, SAVE))
        with tempfile.TemporaryDirectory() as tmp:
            save_dir = _make_save_dir(Path(tmp), REAL_00332)
            with self.assertRaises(ValueError):
                pb._guarded_delete(
                    save_dir, SAVE, SAVE, newest=REAL_00332[-1], min_age_days=0, now=NOW
                )
            self.assertTrue((save_dir / SAVE).is_dir())

    def test_dead_crash_damaged_refused(self):
        names = [
            f"{SAVE}-dead-20261130-001821",
            f"{SAVE}-dead2-00129-07-15",
            f"{SAVE}-crash-00129-05-24",
            f"{SAVE}-crash2-00129-05-24",
            f"{SAVE}-damaged-20261130",
        ]
        for name in names:
            self.assertTrue(pb._is_protected(name, SAVE), name)
        with tempfile.TemporaryDirectory() as tmp:
            save_dir = _make_save_dir(Path(tmp), [])
            for name in names:
                (save_dir / name).mkdir()
                (save_dir / name / "world.sav").write_bytes(b"x")
                with self.assertRaises(ValueError):
                    pb._guarded_delete(
                        save_dir, SAVE, name, newest=None, min_age_days=0, now=NOW
                    )
                self.assertTrue((save_dir / name).is_dir(), name)

    def test_newest_refused_at_delete_time(self):
        with tempfile.TemporaryDirectory() as tmp:
            save_dir = _make_save_dir(Path(tmp), REAL_00332)
            with self.assertRaises(ValueError):
                pb._guarded_delete(
                    save_dir,
                    SAVE,
                    REAL_00332[-1],
                    newest=REAL_00332[-1],
                    min_age_days=0,
                    now=NOW,
                )
            self.assertTrue((save_dir / REAL_00332[-1]).is_dir())

    def test_non_dated_name_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            save_dir = _make_save_dir(Path(tmp), [])
            (save_dir / "random-folder").mkdir()
            with self.assertRaises(ValueError):
                pb._guarded_delete(
                    save_dir,
                    SAVE,
                    "random-folder",
                    newest=None,
                    min_age_days=0,
                    now=NOW,
                )
            self.assertTrue((save_dir / "random-folder").is_dir())

    def test_stale_plan_cannot_delete_newly_young(self):
        # Plan built when a backup was old; it is touched fresh
        # before the delete runs -> the delete-time age check
        # refuses and the folder survives.
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            names = [f"{STEM}-{d}" for d in WEEK_DATES]
            save_dir = _make_save_dir(tmp, names)
            plan = pb.plan_prune(
                save_dir, SAVE, keep_newest=2, min_age_days=7.0, now=NOW
            )
            victim = plan["to_delete"][0]
            os.utime(save_dir / victim / "world.sav", (NOW, NOW))
            with self.assertRaises(ValueError):
                pb._guarded_delete(
                    save_dir,
                    SAVE,
                    victim,
                    newest=f"{STEM}-00332-01-15",
                    min_age_days=7.0,
                    now=NOW,
                )
            self.assertTrue((save_dir / victim).is_dir())


class TestDeletePathOnScratch(unittest.TestCase):
    def test_delete_removes_exactly_the_planned_set(self):
        with tempfile.TemporaryDirectory() as tmp:
            names = [f"{STEM}-{d}" for d in WEEK_DATES]
            save_dir = _make_save_dir(Path(tmp), names)
            lines: list[str] = []
            plan = pb.run_prune(
                save_dir,
                SAVE,
                keep_newest=2,
                min_age_days=0,
                delete=True,
                now=NOW,
                log=lines.append,
            )
            want_gone = [
                f"{STEM}-00332-01-01",
                f"{STEM}-00332-01-02",
                f"{STEM}-00332-01-08",
            ]
            self.assertEqual(plan["deleted"], want_gone)
            for name in want_gone:
                self.assertFalse((save_dir / name).exists(), name)
            for name in plan["kept"]:
                self.assertTrue((save_dir / name).is_dir(), name)
            self.assertTrue((save_dir / SAVE).is_dir())
            self.assertTrue(any(l.startswith("DELETED ") for l in lines))
            self.assertGreater(plan["freed_bytes"], 0)

    def test_dry_run_deletes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            names = [f"{STEM}-{d}" for d in WEEK_DATES]
            save_dir = _make_save_dir(Path(tmp), names)
            plan = pb.run_prune(
                save_dir,
                SAVE,
                keep_newest=2,
                min_age_days=0,
                delete=False,
                now=NOW,
                log=lambda *a: None,
            )
            self.assertEqual(plan["deleted"], [])
            for name in names:
                self.assertTrue((save_dir / name).is_dir(), name)
            self.assertEqual(
                plan["to_delete"],
                [f"{STEM}-00332-01-01", f"{STEM}-00332-01-02", f"{STEM}-00332-01-08"],
            )


class TestMalformedInputs(unittest.TestCase):
    def test_bad_save_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            save_dir = Path(tmp) / "save"
            save_dir.mkdir()
            for bad in ["../escape", "a/b", "", "has space", "bad;name", 123, None]:
                with self.assertRaises(ValueError, msg=repr(bad)):
                    pb.plan_prune(save_dir, bad, now=NOW)

    def test_bad_policy_numbers(self):
        with tempfile.TemporaryDirectory() as tmp:
            save_dir = _make_save_dir(Path(tmp), [])
            for kwargs in (
                {"keep_newest": 0},
                {"keep_newest": -1},
                {"keep_newest": True},
                {"keep_newest": "3"},
                {"min_age_days": -1},
                {"min_age_days": True},
                {"min_age_days": "7"},
            ):
                with self.assertRaises(ValueError, msg=repr(kwargs)):
                    pb.plan_prune(save_dir, SAVE, now=NOW, **kwargs)

    def test_missing_dirs_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            with self.assertRaises(FileNotFoundError):
                pb.plan_prune(tmp / "nope", SAVE, now=NOW)
            save_dir = tmp / "save"
            save_dir.mkdir()  # dir exists, pinned folder absent
            with self.assertRaises(FileNotFoundError):
                pb.plan_prune(save_dir, SAVE, now=NOW)

    def test_empty_save_dir_plans_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            save_dir = _make_save_dir(Path(tmp), [])
            plan = pb.plan_prune(save_dir, SAVE, now=NOW)
            self.assertEqual(plan["backups"], [])
            self.assertEqual(plan["to_delete"], [])
            self.assertEqual(plan["would_free_bytes"], 0)


class TestDiskHelpers(unittest.TestCase):
    def test_disk_free_bytes_on_tmp(self):
        with tempfile.TemporaryDirectory() as tmp:
            free = pb.disk_free_bytes(Path(tmp))
            self.assertGreater(free, 0)

    def test_disk_free_bytes_unreadable(self):
        self.assertEqual(pb.disk_free_bytes("/nonexistent-dir"), -1)


class TestCli(unittest.TestCase):
    def test_json_output_shape(self):
        with tempfile.TemporaryDirectory() as tmp:
            names = [f"{STEM}-{d}" for d in WEEK_DATES]
            old = time.time() - 30 * 86400.0
            save_dir = _make_save_dir(Path(tmp), names, mtimes={n: old for n in names})
            out = StringIO()
            with redirect_stdout(out):
                rc = pb.main(
                    [
                        "--save",
                        SAVE,
                        "--save-dir",
                        str(save_dir),
                        "--keep-newest",
                        "2",
                        "--min-age-days",
                        "0",
                        "--json",
                    ]
                )
            self.assertEqual(rc, 0)
            plan = json.loads(out.getvalue())
            self.assertEqual(plan["save"], SAVE)
            self.assertEqual(len(plan["backups"]), 6)
            self.assertEqual(len(plan["to_delete"]), 3)
            self.assertIn("would_free_bytes", plan)
            self.assertIn("free_bytes", plan)
            self.assertIn("disk_ok", plan)
            entry = plan["backups"][0]
            self.assertEqual(
                set(entry),
                {"name", "date", "size", "age_days", "keep_reasons", "delete"},
            )

    def test_cli_refuses_bad_save(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = StringIO()
            err = StringIO()
            with redirect_stdout(out):
                import contextlib

                with contextlib.redirect_stderr(err):
                    rc = pb.main(["--save", "../escape", "--save-dir", tmp])
            self.assertEqual(rc, 2)


if __name__ == "__main__":
    unittest.main()
