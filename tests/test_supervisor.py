"""Offline tests for the systemd supervisor wrapper (run_df.py).

The safety-critical piece is pid identification: the wrapper must
watch exactly the DF in its own dir, never a bare process-name match
(a bare pkill killed the main fort while targeting the scratch DF on
2026-11-27). These tests build a fake /proc tree, so they need no
game and no systemd.
"""
import os
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent
                       / "scripts" / "supervisor"))

import run_df  # noqa: E402


def _fake_proc(tmp: Path, df_dir: Path, other_dir: Path) -> Path:
    """Fake /proc: a main DF (1234), a scratch DF (1235), an Xvfb
    (1236) sitting in the main dir, and a non-numeric entry."""
    proc = tmp / "proc"
    for pid, comm, cwd in (
            (1234, "Dwarf_Fortress", df_dir),
            (1235, "Dwarf_Fortress", other_dir),
            (1236, "Xvfb", df_dir)):
        d = proc / str(pid)
        d.mkdir(parents=True)
        (d / "comm").write_text(comm + "\n")
        os.symlink(cwd, d / "cwd")
    (proc / "self").mkdir(parents=True)
    return proc


class TestFindDfPid(unittest.TestCase):
    def setUp(self):
        import tempfile
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)
        self.df_dir = self.tmp / "df"
        self.other_dir = self.tmp / "other-df"
        self.df_dir.mkdir()
        self.other_dir.mkdir()
        self.proc = _fake_proc(self.tmp, self.df_dir, self.other_dir)

    def tearDown(self):
        self._td.cleanup()

    def test_finds_df_in_its_dir(self):
        self.assertEqual(run_df.find_df_pid(self.df_dir,
                                            str(self.proc)), 1234)

    def test_finds_the_other_df_by_dir(self):
        self.assertEqual(run_df.find_df_pid(self.other_dir,
                                            str(self.proc)), 1235)

    def test_ignores_non_df_process_in_dir(self):
        # Remove both DFs: only Xvfb (1236) is left in df_dir.
        for pid in ("1234", "1235"):
            (self.proc / pid / "comm").write_text("Xvfb\n")
        self.assertIsNone(run_df.find_df_pid(self.df_dir,
                                             str(self.proc)))

    def test_empty_proc(self):
        empty = self.tmp / "empty-proc"
        empty.mkdir()
        self.assertIsNone(run_df.find_df_pid(self.df_dir, str(empty)))

    def test_missing_proc_root(self):
        self.assertIsNone(run_df.find_df_pid(
            self.df_dir, str(self.tmp / "no-such-proc")))

    def test_unreadable_cwd_skipped(self):
        # A DF pid whose cwd link is broken is never assumed.
        d = self.proc / "1237"
        d.mkdir()
        (d / "comm").write_text("Dwarf_Fortress\n")
        os.symlink(self.tmp / "gone", d / "cwd")
        self.assertEqual(run_df.find_df_pid(self.df_dir,
                                            str(self.proc)), 1234)


class TestReadReloadRequest(unittest.TestCase):
    def setUp(self):
        import tempfile
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)
        self.req = self.tmp / "reload-request"

    def tearDown(self):
        self._td.cleanup()

    def test_missing_file_is_none(self):
        self.assertIsNone(run_df.read_reload_request(self.req))

    def test_valid_request_consumed_once(self):
        cmd = f"{sys.executable} scripts/reload_fort.py S0 --exact"
        self.req.write_text(cmd + "\n")
        self.assertEqual(run_df.read_reload_request(self.req), cmd)
        self.assertFalse(self.req.exists())
        self.assertIsNone(run_df.read_reload_request(self.req))

    def test_stale_request_ignored(self):
        self.req.write_text(f"{sys.executable} x.py\n")
        os.utime(self.req, (0, 0))
        self.assertIsNone(run_df.read_reload_request(self.req))
        self.assertFalse(self.req.exists())

    def test_empty_request_ignored(self):
        self.req.write_text("\n")
        self.assertIsNone(run_df.read_reload_request(self.req))
        self.assertFalse(self.req.exists())

    def test_multiline_request_ignored(self):
        self.req.write_text(f"{sys.executable} a.py\n"
                            f"{sys.executable} b.py\n")
        self.assertIsNone(run_df.read_reload_request(self.req))
        self.assertFalse(self.req.exists())

    def test_shell_metacharacters_ignored(self):
        self.req.write_text(f"{sys.executable} a.py; rm -rf /\n")
        self.assertIsNone(run_df.read_reload_request(self.req))
        self.assertFalse(self.req.exists())

    def test_non_python_command_ignored(self):
        self.req.write_text("/bin/true\n")
        self.assertIsNone(run_df.read_reload_request(self.req))
        self.assertFalse(self.req.exists())


class TestRequestedReloadMain(unittest.TestCase):
    def test_requested_command_overrides_reload_cmd(self):
        # --reload-cmd is "false" (would fail); the request says
        # "python -c pass" (succeeds, then no DF is found). If the
        # request is honored, the output names it and the failure
        # is the missing DF, not the reload.
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            df_dir = Path(d) / "df"
            df_dir.mkdir()
            req = Path(d) / "reload-request"
            req.write_text(f"{sys.executable} -c pass\n")
            r = subprocess.run(
                [sys.executable,
                 str(Path(__file__).resolve().parent.parent
                     / "scripts" / "supervisor" / "run_df.py"),
                 "--df-dir", str(df_dir), "--display", ":99",
                 "--reload-cmd", "false", "--name", "test",
                 "--request-file", str(req)],
                capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 1)
            self.assertIn("using requested reload", r.stdout)
            self.assertIn("reload ok but no DF found", r.stdout)
            self.assertNotIn("reload failed", r.stdout)
            self.assertFalse(req.exists())


class TestWrapperExitCodes(unittest.TestCase):
    def test_failed_reload_exits_one(self):
        # A reload that fails must exit nonzero so systemd restarts
        # it — never silently sit at the title screen. 'false' is
        # the whole reload here; no game involved.
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            df_dir = Path(d) / "df"
            df_dir.mkdir()
            r = subprocess.run(
                [sys.executable,
                 str(Path(__file__).resolve().parent.parent
                     / "scripts" / "supervisor" / "run_df.py"),
                 "--df-dir", str(df_dir), "--display", ":99",
                 "--reload-cmd", "false", "--name", "test"],
                capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 1)
            self.assertIn("reload failed", r.stdout)

    def _run_wrapper(self, reload_cmd):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            df_dir = Path(d) / "df"
            df_dir.mkdir()
            return subprocess.run(
                [sys.executable,
                 str(Path(__file__).resolve().parent.parent
                     / "scripts" / "supervisor" / "run_df.py"),
                 "--df-dir", str(df_dir), "--display", ":99",
                 "--reload-cmd", reload_cmd, "--name", "test"],
                capture_output=True, text=True, timeout=60)

    def test_missing_save_exit_two_propagates(self):
        # H3: reload_fort exits 2 on a missing --exact save; the
        # wrapper must pass that code through so systemd's
        # RestartPreventExitStatus=2 can fail the unit at once
        # instead of burning the restart burst.
        r = self._run_wrapper(
            f"{sys.executable} -c \"import sys; sys.exit(2)\"")
        self.assertEqual(r.returncode, 2)
        self.assertIn("reload failed (exit 2)", r.stdout)

    def test_guard_two_exit_three_propagates(self):
        # Propagation is general, not special-cased to 2: a GUARD 2
        # refusal (exit 3) also reaches systemd unchanged.
        r = self._run_wrapper(
            f"{sys.executable} -c \"import sys; sys.exit(3)\"")
        self.assertEqual(r.returncode, 3)
        self.assertIn("reload failed (exit 3)", r.stdout)


class TestCrashRecord(unittest.TestCase):
    """Durable crash counting (live-df-crash-cluster): every watched
    DF death gets one JSON line in logs/df-crashes.jsonl."""

    # Trimmed real `coredumpctl info` for the 04:19 Dec 6 crash
    # (pid 2586523): the getName abort chain, then the main thread's
    # block — the parser must take the FIRST block only.
    SAMPLE_INFO = """\
           PID: 2586523 (Dwarf_Fortress)
        Signal: 6 (ABRT) si_code: SI_TKILL
     Timestamp: Sun 2026-12-06 04:19:25 PST (6h ago)
                Stack trace of thread 2587697:
                #0  0x00007ffff62aeb4b pthread_kill (libc.so.6 + 0xaeb4b)
                #1  0x00007ffff6244d48 raise (libc.so.6 + 0x44d48)
                #2  0x00007ffff62257c1 abort (libc.so.6 + 0x257c1)
                #3  0x00007fffb742d297 rb_bug (/home/mikey/urist/third_party/df_47_05/hack/libruby.so + 0x2d297)
                #4  0x00007fffb7495dcf n/a (/home/mikey/urist/third_party/df_47_05/hack/libruby.so + 0x95dcf)
                #6  0x00007ffff672e7eb _ZNSs6appendERKSs (libstdc++.so.6 + 0x12e7eb)
                #7  0x0000000000d29106 n/a (Dwarf_Fortress + 0x929106)
                #9  0x00007ffff7909e98 _ZN6DFHack3Job7getNameEPN2df3jobE (/home/mikey/urist/third_party/df_47_05/hack/libdfhack.so + 0x709e98)

                Stack trace of thread 2586523:
                #0  0x00007ffff62b59e2 n/a (libc.so.6 + 0xb59e2)
                #5  0x00007ffff6a49655 _ZN9enablerst10async_waitEv (libgraphics.so + 0x49655)
"""

    def setUp(self):
        import tempfile
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    def test_parse_signal_and_crashing_thread_only(self):
        signal, frames = run_df.parse_coredump_info(self.SAMPLE_INFO)
        self.assertEqual(signal, 6)
        # First block only: 8 frames, no main-thread frame.
        self.assertEqual(len(frames), 8)
        self.assertIn("_ZN6DFHack3Job7getNameEPN2df3jobE", frames[-1])
        self.assertFalse(any("async_wait" in f for f in frames))
        # Unnamed frames render by library, not by address.
        self.assertIn("n/a [/home/mikey/urist/third_party/df_47_05/"
                      "hack/libruby.so + 0x95dcf]", frames)

    def test_parse_no_stack_block(self):
        signal, frames = run_df.parse_coredump_info(
            "Signal: 11 (SEGV)\nno stacks here\n")
        self.assertEqual(signal, 11)
        self.assertEqual(frames, [])

    def test_parse_garbage_never_raises(self):
        self.assertEqual(run_df.parse_coredump_info(""), (None, []))
        self.assertEqual(run_df.parse_coredump_info("Signal: x\n"),
                         (None, []))

    def test_stack_hash_stable_and_shape_sensitive(self):
        _, frames = run_df.parse_coredump_info(self.SAMPLE_INFO)
        h1 = run_df.crash_stack_hash(frames)
        h2 = run_df.crash_stack_hash(list(frames))
        self.assertEqual(h1, h2)
        self.assertEqual(len(h1), 16)
        self.assertNotEqual(h1, run_df.crash_stack_hash(frames[1:]))
        self.assertEqual(run_df.crash_stack_hash([]), "")

    def test_stack_hash_path_independent(self):
        # The same abort in a scratch checkout (different install
        # dir) must hash the same as live: the 2026-12-06 scratch
        # reproduction (pid 2978750) is the identical getName
        # stack with scratch paths, and it must collapse into
        # the live cluster, not open a second one.
        _, frames = run_df.parse_coredump_info(self.SAMPLE_INFO)
        scratch = [f.replace(
            "/home/mikey/urist/third_party/df_47_05/",
            "/home/mikey/urist/scratch/live-df-crash-cluster/")
            for f in frames]
        self.assertNotEqual(scratch, frames)
        self.assertEqual(run_df.crash_stack_hash(scratch),
                         run_df.crash_stack_hash(frames))

    def _fake_runner(self, stdout, returncode=0):
        class _Proc:
            pass
        proc = _Proc()
        proc.stdout = stdout
        proc.returncode = returncode

        def run(cmd, **kwargs):
            self.assertEqual(cmd[:3],
                             ["coredumpctl", "info", "2586523"])
            return proc
        return run

    def test_record_appends_one_json_line(self):
        import json
        rec = run_df.record_df_crash(
            self.tmp, name="main", df_dir="/x/df", pid=2586523,
            reason="died", runner=self._fake_runner(self.SAMPLE_INFO),
            now=1796580000.0)
        self.assertEqual(rec["signal"], 6)
        self.assertEqual(rec["pid"], 2586523)
        self.assertEqual(rec["reason"], "died")
        self.assertEqual(len(rec["stack_hash"]), 16)
        self.assertTrue(rec["ts"].startswith("2026-12-06T"))
        lines = (self.tmp / "logs" / "df-crashes.jsonl"
                 ).read_text().splitlines()
        self.assertEqual(len(lines), 1)
        self.assertEqual(json.loads(lines[0]), rec)

    def test_record_survives_missing_coredumpctl(self):
        # The count must not depend on the coredump store: a
        # missing coredumpctl still logs the death, signal null.
        def boom(cmd, **kwargs):
            raise FileNotFoundError("no coredumpctl")
        rec = run_df.record_df_crash(
            self.tmp, name="main", df_dir="/x/df", pid=123,
            reason="replaced", runner=boom, now=1796580000.0)
        self.assertIsNone(rec["signal"])
        self.assertIsNone(rec["stack_hash"])
        self.assertIn("coredump_error", rec)
        lines = (self.tmp / "logs" / "df-crashes.jsonl"
                 ).read_text().splitlines()
        self.assertEqual(len(lines), 1)

    def test_record_append_failure_returns_none(self):
        # repo_root is a file, so logs/ cannot be created: the
        # call returns None instead of raising (the restart must
        # never be blocked by the logging).
        blocker = self.tmp / "blocker"
        blocker.write_text("x")
        rec = run_df.record_df_crash(
            blocker, name="main", df_dir="/x/df", pid=123,
            reason="died", runner=self._fake_runner(self.SAMPLE_INFO),
            now=1796580000.0)
        self.assertIsNone(rec)


class TestDfUnitPreflightConfig(unittest.TestCase):
    """H3: both DF units must not restart on a missing-save exit 2."""

    def test_units_prevent_restart_on_exit_two(self):
        systemd = (Path(__file__).resolve().parent.parent / "systemd")
        for unit in ("urist-df-main.service",
                     "urist-df-scratch.service"):
            text = (systemd / unit).read_text()
            self.assertIn("RestartPreventExitStatus=2 4", text,
                          f"{unit} must prevent restart on exit 2 "
                          "(missing save) and exit 4 (clean DF exit)")


class TestClassifyDfDeath(unittest.TestCase):
    """Clean-exit classification (2026-12-12 fort-falls loop): a
    Withered game-over unloads the map and DF exits cleanly; the
    supervisor must not reload the fallen save. Log shapes are the
    preserved 2026-12-12 tails: stderr.log ends with the
    onMapUnload script block, dfhack.log ends with the dfhack
    script's tput escape and no shell notice."""

    CLEAN_STDERR = (
        "Loading script: dfhack-config/init/default.onMapUnload.init\n"
        "Invoking: script hack/init/onMapUnload.default.init\n"
        "Loading script: hack/init/onMapUnload.default.init\n"
        "Loading script: dfhack-config/init/onMapUnload.init\n"
        "In RPC server: could not read handshake header.\n")
    CLEAN_DFHACK = "Resetting textures\n\x1b(B\x1b[m\n"

    def test_clean_exit(self):
        c = run_df.classify_df_death(self.CLEAN_STDERR,
                                     self.CLEAN_DFHACK)
        self.assertEqual(c["exit_class"], "clean_exit")
        self.assertEqual(c["signal"], 0)

    def test_signal_notices(self):
        for notice, sig in (("Killed", 9), ("Aborted", 6),
                            ("Aborted (core dumped)", 6),
                            ("Segmentation fault", 11),
                            ("Segmentation fault (core dumped)", 11),
                            ("Bus error (core dumped)", 7)):
            c = run_df.classify_df_death(
                "some stderr\n", f"Resetting textures\n{notice}\n")
            self.assertEqual((c["exit_class"], c["signal"]),
                             ("signal", sig), notice)

    def test_signal_wins_over_onmapunload(self):
        # A crash during/after unload is still a crash.
        c = run_df.classify_df_death(self.CLEAN_STDERR, "Killed\n")
        self.assertEqual((c["exit_class"], c["signal"]),
                         ("signal", 9))

    def test_signal_notice_in_stderr_tail(self):
        c = run_df.classify_df_death("Aborted\n", "")
        self.assertEqual((c["exit_class"], c["signal"]),
                         ("signal", 6))

    def test_unknown_when_no_evidence(self):
        c = run_df.classify_df_death("Loading script: x\n",
                                     "Resetting textures\n")
        self.assertEqual(c["exit_class"], "unknown")
        self.assertIsNone(c["signal"])

    def test_notice_must_be_its_own_line(self):
        # Fort text mentioning a kill is not a shell notice.
        c = run_df.classify_df_death(
            "Urist Killed the goblin\n", "the fort was Aborted?\n")
        self.assertEqual(c["exit_class"], "unknown")

    def test_malformed_tails_never_raise(self):
        for stderr, dfhack in ((None, None), (123, object()),
                               (b"\xff\xfe binary", b"Killed\n"),
                               ("", ""), (["x"], {"y": 1})):
            c = run_df.classify_df_death(stderr, dfhack)
            self.assertIn(c["exit_class"],
                          ("clean_exit", "signal", "unknown"))
        # Bytes tails still classify.
        c = run_df.classify_df_death(b"onMapUnload\n", b"")
        self.assertEqual(c["exit_class"], "clean_exit")


class TestClassifyFromLogs(unittest.TestCase):
    """On-disk tails + watch-start offsets: dfhack.log is
    append-mode, so a previous launch's Killed must not classify
    this launch's clean exit (the preserved-log trap)."""

    def setUp(self):
        import tempfile
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)
        self.df_dir = self.tmp / "df"
        self.df_dir.mkdir()
        (self.tmp / "logs").mkdir()

    def tearDown(self):
        self._td.cleanup()

    def test_offset_excludes_previous_launch_notice(self):
        dfhack = self.tmp / "logs" / "dfhack.log"
        dfhack.write_text("Killed\n")  # previous launch's death
        offsets = run_df.snapshot_log_offsets(self.tmp, self.df_dir)
        (self.df_dir / "stderr.log").write_text(
            "Loading script: dfhack-config/init/onMapUnload.init\n")
        with open(dfhack, "a") as fh:
            fh.write("Resetting textures\n\x1b(B\x1b[m\n")
        c = run_df.classify_from_logs(self.tmp, self.df_dir, offsets)
        self.assertEqual((c["exit_class"], c["signal"]),
                         ("clean_exit", 0))
        # Without offsets the stale notice is in the tail window.
        c = run_df.classify_from_logs(self.tmp, self.df_dir)
        self.assertEqual((c["exit_class"], c["signal"]),
                         ("signal", 9))

    def test_preserved_log_shape_classifies_clean(self):
        # The preserved 2026-12-12 dfhack.log: 25 lines, the
        # previous launch's Killed at line 8, then two clean
        # launch blocks. Even without offsets the short dfhack
        # window must not resurrect the stale notice.
        block = ("Loading bindings from data/init/interface.txt\n"
                 "New window size: 640x300\nFont size: 8x12\n"
                 "Resizing grid to 80x25\nResizing font to 8x12\n"
                 "\nResetting textures\n\x1b(B\x1b[m\n")
        (self.tmp / "logs" / "dfhack.log").write_text(
            "x\n" * 7 + "Killed\n" + block + block)
        (self.df_dir / "stderr.log").write_text(
            "Invoking: script hack/init/onMapUnload.default.init\n"
            "Loading script: dfhack-config/init/onMapUnload.init\n")
        c = run_df.classify_from_logs(self.tmp, self.df_dir)
        self.assertEqual((c["exit_class"], c["signal"]),
                         ("clean_exit", 0))

    def test_missing_and_malformed_logs(self):
        c = run_df.classify_from_logs(self.tmp, self.df_dir)
        self.assertEqual(c["exit_class"], "unknown")
        (self.df_dir / "stderr.log").write_bytes(b"\xff\x00" * 5000)
        c = run_df.classify_from_logs(self.tmp, self.df_dir,
                                      {"stderr": "junk"})
        self.assertEqual(c["exit_class"], "unknown")
        self.assertEqual(run_df.read_log_tail(
            self.tmp / "nope.log"), "")


class TestRecordLogFallback(unittest.TestCase):
    """record_df_crash signal fallback when coredumpctl is
    missing/unhelpful (absent on the VM since 2026-12-12)."""

    def setUp(self):
        import tempfile
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)
        self.df_dir = self.tmp / "df"
        self.df_dir.mkdir()

    def tearDown(self):
        self._td.cleanup()

    @staticmethod
    def _no_coredumpctl(cmd, **kwargs):
        raise FileNotFoundError("coredumpctl")

    def test_clean_exit_recorded_without_coredumpctl(self):
        (self.df_dir / "stderr.log").write_text(
            "Loading script: dfhack-config/init/onMapUnload.init\n")
        rec = run_df.record_df_crash(
            self.tmp, name="main", df_dir=self.df_dir, pid=42,
            reason="died", runner=self._no_coredumpctl,
            now=1796580000.0)
        self.assertEqual(rec["exit_class"], "clean_exit")
        self.assertEqual(rec["signal"], 0)
        self.assertEqual(rec["signal_source"], "log_tail")
        self.assertIn("coredump_error", rec)

    def test_killed_recorded_without_coredumpctl(self):
        (self.tmp / "logs").mkdir()
        (self.tmp / "logs" / "dfhack.log").write_text("Killed\n")
        rec = run_df.record_df_crash(
            self.tmp, name="main", df_dir=self.df_dir, pid=42,
            reason="died", runner=self._no_coredumpctl,
            now=1796580000.0)
        self.assertEqual((rec["exit_class"], rec["signal"]),
                         ("signal", 9))

    def test_coredump_signal_overrides_clean_logs(self):
        (self.df_dir / "stderr.log").write_text("onMapUnload\n")

        class _Proc:
            stdout = "Signal: 6 (ABRT) si_code: SI_TKILL\n"
            returncode = 0
        rec = run_df.record_df_crash(
            self.tmp, name="main", df_dir=self.df_dir, pid=42,
            reason="died", runner=lambda cmd, **kw: _Proc(),
            now=1796580000.0)
        self.assertEqual((rec["exit_class"], rec["signal"],
                          rec["signal_source"]),
                         ("signal", 6, "coredump"))

    def test_replaced_gets_no_log_fallback(self):
        (self.df_dir / "stderr.log").write_text("onMapUnload\n")
        rec = run_df.record_df_crash(
            self.tmp, name="main", df_dir=self.df_dir, pid=42,
            reason="replaced", runner=self._no_coredumpctl,
            now=1796580000.0)
        self.assertEqual(rec["exit_class"], "unknown")
        self.assertIsNone(rec["signal"])


class TestDeathExitCode(unittest.TestCase):
    def test_clean_exit_is_four_others_one(self):
        clean = {"exit_class": "clean_exit", "signal": 0}
        self.assertEqual(run_df.death_exit_code(None, clean),
                         run_df.EXIT_CLEAN_DF)
        self.assertEqual(run_df.EXIT_CLEAN_DF, 4)
        for cls in ("signal", "unknown"):
            self.assertEqual(
                run_df.death_exit_code(
                    None, {"exit_class": cls, "signal": 9}), 1)
        # A coredump-proven signal record overrides clean logs.
        self.assertEqual(
            run_df.death_exit_code({"exit_class": "signal"}, clean),
            1)


if __name__ == "__main__":
    unittest.main()
