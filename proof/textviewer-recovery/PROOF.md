# Textviewer recovery — gate first sighting engages, fort advances

Date: 2026-12-06 (scratch runs ~03:33–03:43 UTC). Track:
`track/textviewer-recovery`, worktree
`/home/mikey/urist-worktrees/textviewer-recovery`, base `eb7d10e`
(current `main`). Scratch only; the live S2 daemon/fort (8766/5000)
were read, never touched.

## The defect

The daemon's VG-51 textviewer gate (`dialogs.textviewer_gate_decision`)
ignored a positively identified report textviewer when it had **no
baseline**, treating "baseline=none" as proof the clock was advancing.
The baseline is stored with a wall-clock max age
(`_DIALOG_TICK_MAX_AGE_S`) while a real planner tick takes minutes, so
it is expired on the next tick: every sighting is a "first sighting".
A held textviewer freezes the world, so the fort stays at one game
tick forever while the loop keeps making decisions.

Live S2 evidence (read-only journal, `live-s2-journal.txt`):

- row 7536, 7547, 7552: `gate: ignore — report textviewer held; clock
  advancing with it up; baseline=none poller_tick=136098980/136100640/136100641`
- row 7537 captured the real liaison textviewer (`dwarf_liaison1`).
- row 7544 dismissed that textviewer (`dismissed=True, removed=True`);
  row 7546 resolved the topicmeeting; then a later textviewer was
  ignored again on first sighting.
- Live snapshot (03:48Z): `337-07-18 (tick 222241) paused: True focus:
  textviewer` — unchanged for ~30+ minutes. `live-s2-state.txt`.

## The fix

`dialogs.textviewer_gate_decision` now ignores ONLY when the capture
positively identifies a report **and** a valid integer baseline exists
with `game_tick > baseline` — observed advancement with the screen
held. A first sighting, or a malformed/missing baseline, engages: the
existing `dialogs.advance` path captures, dismisses via the allowlist,
and journals `dialog_dismissed`; the tick then uses the existing VG-46
tick-end unpause/Space guard, not a new mechanism.

Tests updated: the gate table's first-sighting/malformed-baseline rows
now expect engage; the daemon tests construct an explicit advancing
baseline to exercise the ignore path, and the first-sighting test
asserts the advance runs. `tests/test_dialogs.py`,
`tests/test_daemon.py`.

## Live before/after (same scratch save, same screen class, 0 actions)

Scratch DF at `scratch/snapshot-affordance-layer/df`, save
`gen2-region7-00332-0-00337-04-08`, Xvfb `:102`, DFHack RPC 5002.
The textviewer is a real `viewscreen_textviewerst` pushed on the game's
screen stack via DFHack Lua, with report title/text and an empty
`page_filename` (see the limitation below). Daemon state dirs are
fresh; `planner_max_actions=0` and `planner_other_actions=0` isolate
the dialog recovery from fort actions; the poller intervals are parked.

### Before (main code, daemon 8788, `pre-fix-daemon.log`)

```
2026-12-06T03:41:00 dfh planner: report textviewer gate: ignore — report textviewer held; clock advancing with it up; baseline=none poller_tick=135992520
2026-12-06T03:41:00 dfh planner: report textviewer held ('textviewer'); clock advancing with it up; tick continues
2026-12-06T03:42:20 dfh planner: tick 1 done: 13 decision(s), 0 ok, game tick 114120, 80468ms, rss 106MB
2026-12-06T03:42:30 dfh planner: report textviewer held ('textviewer'); clock advancing with it up; tick continues
```

After the tick: focus `textviewer`, paused `True`, `year_tick 114120`
— the second tick ignored it again and the world did not advance.

### After (`track/textviewer-recovery` code, daemon 8787, `post-fix-daemon.log`)

```
2026-12-06T03:38:18 dfh planner: report textviewer gate: engage — first sighting (no valid baseline): no observed advance; baseline=None poller_tick=135991500
2026-12-06T03:38:19 dfh planner: dismissed textviewer dialog programmatically
2026-12-06T03:39:50 dfh planner: tick 1 done: 12 decision(s), 0 ok, game tick 113100, 81183ms, rss 118MB
2026-12-06T03:39:50 dfh actions: set_paused Space fallback suppressed (send_space=False; wanted False, got True)
2026-12-06T03:39:51 dfh actions: set_paused Space fallback fired (wanted False; count 1)
2026-12-06T03:39:51 dfh vg46: Space retry fired and cleared it (no live popup) (newest age 4124 ticks; clock 337/113101; focus dwarfmode/Default; retries 0/3)
```

Journal rows (post run): `dialog_gate_decision` engage first sighting;
`dialog_dismissed` `textviewer -> dwarfmode/Default (dismissed=True,
removed=True)`. After: focus `dwarfmode/Default`, paused `False`,
`year_tick 113359` — the clock advanced **113100 → 113359** and DF
stayed alive (the daemon log has the successful Space recovery line).
This is the live proof: the daemon cleared the textviewer and the fort
resumed, with no human keypress.

## Limitation / honesty notes

- The first post-fix attempt used `page_filename =
  "data/announcement/report"`, which does not exist. DF logged
  `Text generation failed: data/announcement/report` and aborted
  (`pre-fix-first-attempt.log`); that abort is a missing-page render
  crash, not the gate fix. The proof run uses an empty `page_filename`
  so the game renders the supplied `src_text`; the screen class and
  the dismissal path are the same. A real game-created liaison
  textviewer is the live S2 instance documented above.
- The fix was **deployed by the user's systemd supervisor restart**
  after the live DF crash: daemon 2133323 started at 19:51:47 PT,
  after the fix merge `e7e5d74` (19:49:34 PT), so the live daemon runs
  the fixed gate (see the post-proof section). Mikey's Escape
  instruction for the live window still stands: this proof did not
  restart the live daemon or fort.
- The pre-fix and post-fix runs are on the same save but different
  loads (the post-fix run advanced the clock); both start from a
  paused map with the same real textviewer shape.

## Post-load announcement-age check (same pass, not fixed)

The queued post-load defect (HANDOVER line 310) says the Space guard's
`newest_age` is in game ticks and freezes while paused, so a fresh
announcement can block the Space retry forever. This pass checked it
while the fixed run was unpausing: the guard read
`newest age 4124 ticks` (stale) and fired, so the **fresh-age frozen**
case was not reproduced here. It is **not the same root cause** as the
textviewer gate: the gate's baseline is a wall-clock max age
(`_DIALOG_TICK_MAX_AGE_S`), while the announcement guard ages in game
ticks. The announcement row stays queued; this fix does not claim it.
The successful recovery used the existing guard, and the guard's
"stale" branch is what fired.

## Gate

- Offline suite (exact AGENTS.md invocation): **6865 passed, 2
  skipped, 13 deselected, 1506 subtests passed**.
- Ruff: `ruff check src/ tests/ scripts/` — **all checks passed**.
- Pre-push self-review: diff reviewed as critic; docs/DIALOGS.md and
  the VG-51 integration record updated where they stated the old
  first-sighting-ignore behaviour. No duplicated blocks, no new public
  endpoint, no malformed-input surface added (the gate is pure and its
  table covers malformed baselines/ticks/captures).

## Post-proof live update: the live S2 DF crashed, 19:49:37 PT

This is not part of the fix and is not claimed by it. While this proof
was being written, the live S2 DF (pid 25808) aborted:

- coredump `core.Dwarf_Fortress.1000.7dde52929e2d48089500b4fdf9461b30.25808.1796528977000000.zst`
  (2.23 GB decompressed), generated at 19:49:37 PT.
- `SIGABRT`; thread 1 stack: `pthread_kill` → `raise` → `abort` →
  `rb_bug` from `third_party/df_47_05/hack/libruby.so`; the Ruby
  plugin thread (`ruby.plug.so`, `df_rubythread`) is in the same core.
  This is a DFHack Ruby-plugin abort, not a dialog/advance crash.
- The live daemon's next planner tick logged `could not connect to
  DFHack RPC at 127.0.0.1:5000: [Errno 111] Connection refused`
  (journal row 7819); at 19:50:29 it logged `daemon_stopping`, failed
  the stop-time quicksave (row 7823), and `daemon_stopped: graceful`
  (row 7825).
- The **user** systemd supervisor (`systemctl --user`, `urist-*`
  units; the system-level manager has none) restarted the stack: DF
  `2132383` at 19:50:32 reloaded `gen2-region7-00332-01-15` (337-07-18,
  paused, 46 citizens, drink 849, food 93); daemon `2133323` started
  at 19:51:47, **after** the fix merge `e7e5d74` (19:49:34), so the
  live daemon runs the fixed gate. Health `ok:true` /
  `df_reachable:true` / `busy:false`; ports 5000/8766 listen. No live
  textviewer has appeared since the restart, so the scratch proof
  remains the fix's live evidence.
- Live health read `df_reachable:true` at 19:48:01, one minute before
  the crash. I did not kill or restart any live process; the scratch
  teardown named only scratch PIDs whose cwd was confirmed. The
  crash's cause (libruby) is separate from this fix and is queued in
  HANDOVER for follow-up.
