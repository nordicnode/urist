# INTEGRATION.md — VG-10: LP-19 watcher fires when DF dies with the daemon

Track: `vg10-watcher-trigger` (base `7bdd0f0`). Worktree:
`~/workspace/df-agent-harness-worktrees/vg10-watcher-trigger`.
Status: **implemented + offline tests green; NOT proven live.**
LP-19 stays OPEN in the gap register until the live-proof bar
below runs. Nothing here was live-proven by this track (offline
only, by task constraint) — a real DF-death fall is required,
and there is no spare fort to kill.

## 1. The finding (proven live 2026-11-29 23:09:54–23:10:12 UTC)

The fort fell (Logem Uzolònul, unit 5073, the last citizen, died
~tick 219017; the game was on the `export_region` viewscreen at
tick 219020 — DF's game-over flow). DF died on map unload at
23:09:56, the daemon's RPC died with it, and systemd stopped
the daemon at 23:10:12 via `Requires=`. No `game_over` was ever
written to `journal.db` (the daemon was dead before it could
journal one), and no `unit_death:5073` event reached
`events.jsonl` either. `scripts/fort_watch.py` polled
`journal.db` for `game_over` events ONLY, so the watcher stayed
idle (resurrections: 0, guard not tripped,
`last_handled_event_id` null) while `urist-df-main`
auto-restarted and loop-failed 20 times on `load-save: Can't
find save: region2-00125-04-12` — the base folder had `world.dat`
but no `world.sav` (DF renames `world.sav` to `world.dat` on
load, and a fall/crash leaves no `world.sav`) — ending failed
(start-limit-hit, 23:18:47). The fall happened and LP-19's live
proof was there for the taking, but the trigger was blind to it.

The coordinator recovered manually (proven pattern, 4th time):
preserve the fallen save aside, copy the newest dated backup
into the base folder, `reset-failed`, restart `df-main`, verify
guards. This track automates exactly that pattern.

## 2. The new trigger — exact conditions

The watcher fires the DF-death (crash) path on a poll iff ALL of
these hold:

1. **Configured.** The watcher was started with a DF dir / save
   dir (the service entrypoint always does this; a
   default-constructed `WatchContext` has none and the crash
   check is off — this keeps the LP-19 `game_over` tests from
   ever observing the live save dir or unit).
2. **No eval in flight.** No reload-request file exists (the
   same backstop as the `game_over` path).
3. **Death evidence — one of:**
   - (a) `systemctl show urist-df-main.service ActiveState` ==
     `failed` (systemd gave up after StartLimitBurst=20; in the
     incident this took ~9 min from DF death to failed), OR
   - (b) the DF process has been absent from the DF dir
     continuously across two consecutive polls (≥ 60 s) while
     the unit reports `active`/`activating`. A healthy restart
     leaves DF absent for seconds only, so this cannot fire on
     one.
4. **Base save `world.dat`-only** (or the base folder missing
   entirely, in which case there is nothing to preserve aside).
   A `world.sav` present means a blind `load-save` could work
   and the crash path must not fire.
5. **Last known live fort:** the newest *ticked* journal row is
   within 24 h. The daemon stops writing ticked rows the moment
   it dies, so this freezes at the fall; un-ticked rows
   (`daemon_started`, the watcher's own appends) do not count —
   they prove the daemon ran, not that a fort was live.
6. **This crash not already handled** (signature differs from
   `last_handled_crash_signature`) **and not inside the 1800 s
   retry backoff** for a pending crash.
7. **Shared N=3 guard:** `resurrections < 3` — or this fall was
   already counted (a pending `game_over` event for the same
   fall, or a pending crash retry), in which case a retry does
   not count again. At 3, the guard trips and escalates (one
   loud `fort_resurrection_guard` journal event, no restart)
   instead of looping. The count and the guard are the SAME
   `ResurrectionState` the `game_over` path uses: a fall costs
   one resurrection however it was detected.

Then, in order: journal the intent → preserve crash evidence
(`logs/df-crashes/*`, exactly as `reload_fort.py` does) →
preserve the fallen save aside as
`<save>-dead-<UTC timestamp>` (UTC wall time — the watcher
cannot know the fallen save's in-game date; the manual pattern
used the in-game date, e.g.
`region2-00125-04-12-dead-00129-07-15`) → copy the newest dated
backup (newest by in-game date suffix, NOT mtime) into the base
folder — **the supervisor pin keeps pointing at the base
folder; a backup folder is NEVER loaded as-is** → `systemctl
reset-failed` (the proven manual pattern; best-effort, the
restart is still attempted if it fails) → `systemctl restart
urist-df-main` → verify recovery INCLUDING the post-restore
guards (**game paused; drink ≥ 10**, read live from `GET
/v1/status`) → resume the loop. Only then is the crash marked
handled.

### What happens when there is nothing to restore

If no dated backup with a `world.sav` exists, the watcher logs
`CRASH-NO-BACKUP` loudly, writes one `fort_resurrection_failed`
journal event, and marks the crash handled **without
restarting and without counting a resurrection**. Backups only
appear from gameplay and DF is dead, so no backup can appear
later; the check happens before the count/decision, so a
backup-less crash never spends a resurrection or trips the
guard.

### What happens when a post-restore guard fails

- **Drink < 10 or game unpaused:** the restore+reload worked
  but the loaded save fails the guard. This is terminal for
  this crash — the same backup would fail the same guard — so
  the crash is marked handled, the failure is logged loudly
  (`CRASH-GUARD-FAILED`) and journaled, the loop is NOT
  resumed, and the fort is left paused for a human. No retry,
  no loop.
- **Status unreadable until the deadline:** transient; the
  crash stays pending and retries after the backoff.
- **Any other recovery failure** (health / fort-loaded /
  resume): the crash stays pending and retries after the
  1800 s backoff, without counting again.

### Retry mechanics (the restore consumes its own trigger)

The fresh-crash trigger (base `world.dat`-only) is consumed by
the restore itself — after a successful restore the base is
loadable, so a failed restart/recovery could never be retried
on the fresh trigger. The pending-crash record therefore
carries the restore (`restored_backup` + the restored
`world.sav`'s mtime_ns/size, recorded at restore time). The
watcher retries a pending resurrection as a **restart-only**
retry when: the backoff has elapsed, the unit is still
`failed`, and the base folder's `world.sav` still matches the
recorded stat — proving nobody has since loaded a different
save into the base. If the base no longer matches, the retry
does not fire (the stale record simply never matches again).
A retry after a *failed restore* (base still `world.dat`-only)
re-runs the whole restore under the same signature, also
without recounting.

### Deliberate-stop distinction

A deliberate `systemctl stop urist-df-main` leaves the unit
`inactive`, never `failed`, and never sustains DF-absence
under an active unit — so neither death branch fires. The
`deactivating` state is not an accepted state either. The
only way the crash path fires is a unit systemd gave up on,
or a full poll interval of DF absence while the supervisor
claims the unit should be running.

### Game_over / crash interplay

`poll_once` still handles `game_over` events first, then the
crash check. If the blind `game_over` reload fails (DF dead,
base `world.dat`-only), the crash path takes over the SAME
fall in the same poll: the pending `game_over` event makes
the crash `already_counted`, so the restore costs no second
resurrection, and on success the pending event is advanced
past (the fall is handled via the crash path). A `game_over`
retry after a crash restore succeeds reloads the restored
save normally.

## 3. What was deliberately NOT done

- **No early trigger on daemon-down or DF-absent alone.**
  During a healthy manual restart the daemon is down for
  minutes and DF is briefly absent — either signal alone
  would false-fire and rewind a healthy fort to an older
  backup. The failed-state trigger fires deterministically
  (~9 min in the incident); the sustained-absent branch is
  the only DF-absence signal, and it needs a full poll
  interval. The latency is documented, not hidden.
- **No `run_df.py` change.** The watcher restores BEFORE
  restarting, so `run_df`'s `--exact` pinned reload then
  loads a base folder that has a `world.sav` again. The
  restore path genuinely needed no change there.
- **No `fort_reload.py` change.** The shared count/guard live
  there and are untouched; the crash-path decision
  (`decide_crash`) is the watcher's own twin of `decide`,
  and the watcher's continuity file is its own record.
  `fort_reload.py`'s module docstring still says "the journal
  event ONLY" for LP-19 v1 detection — that statement is now
  superseded by this track for the watcher; the docstring
  itself was not edited (not an owned file) and the
  supersession is recorded here and in the LP-19 doc's VG-10
  addendum.
- **No daemon change (LP-16 untouched).** The watcher works
  from its own observations (unit state, DF process, save
  folder, its continuity file, the journal's frozen ticked
  rows) precisely because the daemon may be dead.
- **No title-screen / focus read.** The LP-19 decision stands:
  a focus read needs a live RPC to a DF that may be
  mid-shutdown and cannot distinguish a fall from a reload.
- **Duplicated, not imported:** the dated-backup scan, the
  crash-evidence copy, and the (process name, cwd) DF
  identification are small mirrors of `reload_fort.py` /
  `run_df.py` logic — except the DF identification, which
  reuses `run_df.find_df_pid` by import (stdlib-only at
  import time). The mirrors exist so the watcher stays
  import-independent of `reload_fort` (which pulls the
  harness/DFHack chain at import time); if either side
  changes, the other must be kept in sync — noted at each
  site.

## 4. What changed, per file

- **`scripts/fort_watch.py`** (only production file changed)
  — crash trigger + restore + guards, all in the watcher:
  `unit_active_state` (`systemctl show … ActiveState`, None
  on any failure), `reset_failed_unit`, `default_df_alive`
  (via `run_df.find_df_pid`, None = unknown),
  `latest_ticked_journal_row`, `base_save_state`
  (`dat_only`/`loadable`/`missing`/`both`),
  `newest_dated_backup` (in-game date, not mtime),
  `crash_signature` (fallen `world.dat` mtime/size + last
  live tick; journal max id deliberately excluded — the
  watcher's own appends would turn a retry into a "new"
  crash), `preserve_crash_evidence` (mirror of
  `reload_fort`'s), `restore_base_from_newest_backup`
  (aside + copy + rollback on copy failure),
  `Continuity` (strict parse, atomic save; fields:
  last live at/tick, `df_absent_since`, `pending_crash`
  with `restored_backup` + restored-save stat,
  last handled crash signature), `decide_crash` (shared
  N=3 semantics), `verify_post_restore_guards` (terminal
  `not_paused`/`drink_low`, transient `status_timeout`),
  `recover_after_restart(..., post_restore_guards=...)`
  (extra gate only for the crash path; the `game_over` path
  is byte-identical), `detect_crash` (branches A
  restart-only retry / B fresh crash), `handle_crash`,
  `_poll_crash` (wired into `poll_once` after the
  `game_over` loop; unconfigured contexts skip it entirely),
  `cmd_status` gains a best-effort `crash` block,
  `--df-dir`/`--save-dir` CLI options (defaults: the repo's
  `third_party/df_47_05` and its `data/save`), `main()`
  wires them. `DRINK_FLOOR = 10` (mirrors reload_fort
  GUARD 2), `LIVE_WINDOW_S = 24 h`.
- **`tests/test_fort_watch.py`** (new, 52 tests, all offline)
  — save-state table + malformed save names; newest backup
  by in-game date not mtime; restore (aside preserved,
  newest copied, backup untouched, missing base, loadable
  refusal, no backup, copy-failure rollback); crash
  signature stability; evidence preservation; continuity
  round-trip + malformed table; newest ticked row (ignores
  un-ticked rows, malformed raises); `decide_crash` table
  (first restart, retry no recount, retry allowed at max,
  4th trips guard, guarded skips, bad signature); poll
  tests — (a) failed unit + dat-only + live fort restores
  from newest backup, (b) deliberate stop never resurrects,
  (c) guard trips at 3 and escalates (one guard event),
  (d) drink < 10 → no resume, loud log, no loop; unpaused
  → guard failure; (e) `game_over` path unchanged +
  `game_over` failure escalating to a shared-count crash
  restore; sustained-absent under an active unit fires on
  the 2nd poll; deactivating/unknown/garbage unit state
  never fires; stale last-live never fires; loadable base
  never fires; no backup logs once without restart/count;
  restart/recovery failure retries after the backoff
  without recounting (restart-only, no second aside);
  retry skipped when the base no longer matches the
  restore; reload-request skips the crash check;
  unconfigured context never runs it; `status` reports the
  crash inputs; guard verifier table (pass, not_paused /
  drink_low fail fast, unreadable times out);
  `systemctl show`/`reset-failed` parsing + failure table.
- **`INTEGRATION-lp19-auto-reload.md`** — short VG-10
  addendum (§8): the §7 "fall without the event" case is
  now the trigger this track closes; points here.
- **`INTEGRATION-VG10.md`** (this file).

Not touched, deliberately: `src/dfagent_harness/fort_reload.py`
(shared logic reused, not modified),
`scripts/supervisor/run_df.py` (no change needed — the
restore happens before the restart),
`src/dfagent_harness/daemon.py` (LP-16 untouched),
`systemd/*` (no unit change — the shipped
`urist-fort-watch.service` passes no `--df-dir`, so the
defaults apply and the crash trigger is on with no wiring
work), any Lua helper, any live test, dfkit.

## 5. Wiring the coordinator must do

1. **Nothing, for the code.** No unit change is needed: the
   shipped `urist-fort-watch.service` runs
   `fort_watch.py --save region2-00125-04-12 run` from the
   repo root, and the new `--df-dir` default resolves to the
   repo's `third_party/df_47_05`. After the merge, deploy as
   usual (the watcher picks the new code up on its next
   restart) and verify the startup line reads
   `crash_trigger=on (df_dir=…/third_party/df_47_05)` in
   `journalctl -u urist-fort-watch.service`.
2. **Check the trigger state:** `fort_watch.py status --save
   region2-00125-04-12` now prints a `crash` block:
   continuity (last live at/tick), `base_save_state`,
   `newest_backup`, `df_unit_state`.
3. **Guard tripped (either path):** same as LP-19 — read the
   `fort_resurrection_guard` journal event (or `status`),
   investigate why the fort keeps dying from the pinned
   save, and only then reset deliberately:
   `.venv/bin/python scripts/fort_watch.py reset --save
   region2-00125-04-12`. Never reset to "see if it works
   this time" without investigating.
4. **Eval runs:** unchanged — stop the watcher first; the
   reload-request backstop also covers the crash path.

## 6. Live-proof bar (UNVERIFIED — coordinator's call)

Against a **real** DF-death fall (do NOT manufacture one —
there is no spare fort to kill; wait for a genuine fall,
e.g. the live fort's end, or a fall on a fort the
coordinator explicitly designates expendable). All of the
following must hold, in order:

1. DF dies with the daemon (fall + map-unload abort, or
   crash); no `game_over` is written; the base folder is
   `world.dat`-only.
2. Within ~10 min the watcher logs the crash (journal:
   `fort_resurrected` with `resurrection 1/3` and the crash
   signature; state file shows `resurrections: 1`;
   continuity shows the handled signature).
3. The fallen save is preserved aside as
   `<save>-dead-<UTC ts>` and the base folder holds the
   newest dated backup's `world.sav` (the backup folder
   itself untouched).
4. `urist-df-main` restarts via the supervisor (after a
   `reset-failed`); no human runs systemctl.
5. `GET /v1/status` shows citizens > 0, paused, drink ≥ 10,
   and the watcher logs `RESURRECTED-OK-CRASH`; the planner
   loop resumes (`loop_paused: false`) and the fort plays on
   from the restored backup with no human action.
6. The state + continuity files survive the restart (count
   still 1 after the daemon comes back).

Guard proof (needs three more genuine DF-death falls from
the same save, so it will take a while — do not fake falls
to rush it):

7. After the 3rd resurrection the 4th fall writes exactly
   one `fort_resurrection_guard` journal event,
   `urist-df-main` is NOT restarted, and the watcher takes
   no further restart action on later polls.
8. A deliberate `fort_watch.py reset` clears the count and
   the next genuine fall resurrects again.

Until (1)–(6) run, LP-19 stays OPEN and this doc stays
marked UNVERIFIED. A unit test alone is not verification
(repo rule).

## 7. Follow-ups / known limitations

- **Latency to `failed`.** The primary trigger waits for
  systemd to give up (~9 min in the incident). The
  sustained-absent branch can fire earlier, but only when
  polls align with the brief DF-absent gaps between
  `run_df` attempts (DF is alive at the title screen for
  most of each attempt). A faster deterministic signal was
  evaluated and rejected: daemon-down false-fires on every
  healthy manual restart (the daemon is down for minutes
  while the reload runs), and a bare DF-absent read is
  seconds wide. The 9-minute wait is the price of zero
  false positives; the incident's alternative was a human
  noticing hours later.
- **Resume-stage recovery failure does not retry.** If the
  restart+load succeed but only the resume step fails, the
  fort is loaded and paused and the unit is `active` — the
  restart-only retry requires a `failed` unit (it must not
  fight a supervisor that owns a live process), so the
  watcher leaves a loaded, paused fort for a human to
  resume. The `game_over` path retries this case (its
  trigger persists); the asymmetry is intentional.
- **A `game_over` retry can still blind-reload a
  drink-floor-failing restore.** If the crash path marks a
  drink-low restore handled while a `game_over` event for
  the same fall is still pending, that event retries its
  blind reload every 30 min (pre-existing `game_over`
  retry semantics — a retry costs no count, and the game
  stays paused). It cannot loop the count; it can only
  re-attempt a load the GUARD 2 refusal will reject. Not
  fixed here: changing the `game_over` retry semantics was
  out of scope.
- **A corrupt continuity file loses handled-crash memory.**
  The dangerous state (count/guard) lives in
  `ResurrectionState`, not continuity, so a refire after
  corruption can only re-log (guarded → skip, no-backup →
  log once) or re-decide — never silently spend a
  resurrection. The continuity file is strict-parsed and
  atomically written like the state file.
- **The watcher does not diagnose why the fort fell.** That
  is the diary/death-investigation loop's job; the guard
  only stops the loop from hiding a structural cause behind
  resurrections.
