# vm-stack-recovery — recover.sh apt hang + supervisor stale save pin

Date: 2026-12-11. Track `track/vm-stack-recovery`, base `493a162`
(main). VM only; no DF/daemon/scratch started, no supervisor
installed, nothing merged or pushed. **Offline proof only —
live handover is owed by the coordinator** (see "Owed" below).
No scratch stack was started, so no teardown applies.

## Defect 1: recover.sh apt step hangs indefinitely

At resume, `sudo apt-get update` sat >7 min and was killed:
`/etc/apt/apt.conf.d` points apt at the egress proxy WITHOUT
credentials, the working authenticated proxy lives only in the
environment, and sudo strips it. Recovery blocked before the
deblibs fallback that already sufficed.

Fix (`scripts/recover.sh`, `_apt_get`): the environment proxy
(`http_proxy`/`https_proxy`, either case) is handed to apt via
a 0600 temp config file (`-c`), never argv and never echoed —
the URL carries credentials. Apt's own waits are capped
(`Acquire::Retries=1`, http/https `Timeout=15`,
`DPkg::Lock::Timeout=10`), and each call is bounded by
`timeout --kill-after=10s` (update 90 s, install 180 s;
`URIST_APT_UPDATE_TIMEOUT_S` / `URIST_APT_INSTALL_TIMEOUT_S`
override). Failure/timeout stays non-fatal: recovery proceeds
to the xdotool/deblibs fallbacks. A proxy value containing a
quote/backslash/newline is skipped rather than mangled into
apt config. The deblibs package list is untouched
(`test_deblibs.py` sync pin still passes).

Tests (`tests/test_recover_sh.py`, 6): stub sudo/apt-get,
script sourced via the `URIST_RECOVER_SOURCE_ONLY=1` seam.
Pins: proxy reaches apt only through the 0600 conf (credential
absent from argv log and stdout/stderr), caps present, no
proxy → no conf, unsafe proxy skipped, hanging apt killed at
the bound (exit 124), failure propagates, exactly one
timeout-wrapped `sudo apt-get` in the script.

## Defect 2: supervisor units pin a stale save

`urist-df-main.service` pinned `gen2-region7-00332-01-15
--exact`; the live fort is the dated backup
`gen2-region7-00332-0-00341-04-05` (state dir
`~/.config/df-agent-harness-scratch-s2`, fort-identity stem
`gen2-region7-00332-01-15`). Installing as-is would roll the
fort back ~9 in-game years against the journal.

### Design: durable live-save pointer

`<state-dir>/live-save.json` —
`{"save", "source", "date", "updated_at"}`
(`src/dfagent_harness/save_pointer.py`, stdlib-only; same
small-JSON precedent as fort-identity.json). Dated-backup
naming reuses the established rule (`<stem>-YYYYY-MM-DD`,
20-char truncated stem, contested-stem drop, H5 denylist,
H6 1 MB torn floor) — no parallel naming invented.

Writers:
- daemon verified quicksave → the new dated backup (or the
  loaded folder when only `world.sav` advanced; the existing
  same-date backup on a VG-44 skip);
- fort_watch crash restore → the restored base folder,
  content-dated by the backup it came from;
- `install-supervisor.sh --save <folder>` → deliberate
  operator choice (`source=manual-install`; older-than-newest
  needs `--allow-older-save`);
- run_df itself when it advances a missing/lagging pointer,
  so the next restart is deterministic.

Resolution (run_df before every supervised reload; unit
reload command is now `reload_fort.py {save} --exact --force`
with `--save-pointer/--fallback-save/--save-dir/--journal-db/
--dead-saves/--request-file` — the request file also moved to
the S2 state dir, matching AGENTS.md/fort-watch):
1. Pointer present: folder must exist with non-empty
   `world.sav`, else REFUSE (run_df exit 2 →
   `RestartPreventExitStatus=2`, loud unit failure, running
   DF left alone). No fallback to the stale base, ever.
2. Pointer lagging a newer intact dated backup that the
   journal proves the fort reached → advance to it.
   A `manual-install` rollback pointer is exempt (respected,
   loudly logged). A backup postdating the journal never
   hijacks.
3. Pointer missing: `--fallback-save` is a lineage anchor,
   not a pin — advance to the newest intact dated backup
   newer than the base (the 341-vs-332 case); refuse to guess
   if that backup postdates the journal.
4. Journal (`journal.db` latest year/year_tick, read offline,
   absolute-tick rows filtered) never refuses by itself —
   unsaved play ahead of the last save is normal crash loss —
   but a load behind the journal is logged loudly, never
   silent.

`install-supervisor.sh` pre-flights the same resolve (or
validates `--save`) and refuses with exit 7 before installing
a supervisor that would roll back; the `--save` write is
timed after the handover daemon stop-quicksave so it cannot
overwrite the operator's choice. fort_watch crash detection
now checks the pointer folder (a dated backup played directly
leaves it `world.dat`-only while the base is
loadable-but-stale), restores into the base preserving the
stale base aside, and repoints the pointer before restarting.
The backup pruner gained `--save-pointer`: the pointer folder
is never pruned (a deliberate rollback pointer is not the
newest backup). AGENTS.md supervisor section, df-main and
fort-watch unit comments (incl. the stale "known limitation"
— the stem rule did learn S2), and docs/DAEMON.md updated.

### Offline evidence

- Live-state read-only resolve (no writes; pointer file still
  absent afterwards): resolves
  `gen2-region7-00332-0-00341-04-05`, warning that it is
  behind the journal's latest date 00341-04-11 (newest saved
  state on disk; coordinator to note the 04-05 save vs
  04-11 journal gap at handover).
- `tests/test_save_pointer.py` (40): naming/validation,
  malformed-pointer refusal, missing-pointer advance past
  stale base, missing/torn pointer save refusal with no
  fallback, lagging-pointer advance, manual rollback
  respected, journal-postdating backup no-hijack (and refusal
  with no pointer), denylist/torn skip, journal-ahead warning,
  `--save` older validation, run_df resolve+persist, run_df
  main exit 2 on missing pointer save, daemon writer,
  fort_watch effective-save/restore-over-stale-base, pruner
  guard, install `--save`/pre-flight wiring against stubbed
  systemctl/id with the real helper.
- `tests/test_supervisor_s2.py` updated to pin the pointer
  wiring (no folder pin in the reload command; fallback sync
  between unit and install script).
- Focused: test_save_pointer + test_recover_sh +
  test_deblibs + test_supervisor + test_supervisor_s2 +
  test_install_supervisor + test_fort_watch green;
  test_daemon `-k quicksave` 38 passed.
- Full offline suite (exact AGENTS invocation,
  `DFH_WIKI_DIR=/nonexistent`): **7845 passed, 2 skipped,
  13 deselected, 1770 subtests passed** (6m02s). Earlier
  runs surfaced one `test_dfh.TestStalePid` flake (passes
  alone, untouched code) and a real pre-flight overreach
  (partial save dir with neither fallback nor pointer now
  skips, pinned by test) — both resolved before this run.
- ruff clean on all touched Python files; `bash -n` clean on
  both scripts.

## Owed (coordinator, live)

1. Merge, then handover: manual stack is up (Xvfb :99, DF
   paused 341-04-05, daemon 8766 loop_paused). Either
   `install-supervisor.sh` (pre-flight resolve advances to
   341; daemon stop-quicksave writes the pointer) or
   `--save gen2-region7-00332-0-00341-04-05` explicitly.
   Verify: df-main loads 341-04-05 (or the stop-quicksave's
   newer backup), daemon healthy on 8766, pointer file
   contents, citizens/drink/pause.
2. recover.sh apt step live: next VM replacement/recovery —
   apt either succeeds via the env proxy or times out bounded
   and recovery proceeds via deblibs. Not run live here
   (would touch the running stack's environment).
3. Note the journal (341-04-11) vs save (341-04-05) gap
   before handover: the stop-quicksave should close most of
   it if DF is at 04-11; if DF really is paused at 04-05,
   ~6 in-game days exist only in the journal.
