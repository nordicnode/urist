# INTEGRATION.md — LP-19: auto-reload the fort after it falls, with a resurrection-count guard

Track: `track/lp19-auto-reload` (base `c59732c`). Worktree:
`~/workspace/df-agent-harness-worktrees/lp19-auto-reload`.
Status: **implemented + offline tests green; NOT proven live.**
LP-19 stays OPEN in the gap register until the live-proof bar
below runs. Nothing here was live-proven by this track (offline
only, by task constraint) — a real fort fall is required, and
there is no spare fort to kill.

## 1. The problem (proven live 2026-11-29)

When the fort falls (last citizen dies), the DF process does NOT
die — the game sits at the title screen. So `run_df.py`'s pid
watch never fires, the daemon stops itself via the LP-16
`game_over` path (`game_over` journal event → loop paused; it
does NOT kill DF), and nothing restarts the fort until a human
runs `systemctl restart urist-df-main` (which reloads the pinned
129-04-22 save via `reload_fort --exact`). That manual restart
is the manual step to kill: no manual steps anywhere in the
pipeline.

## 2. Design — a separate watcher service, journal detection, supervisor restart

**Mechanism.** A new systemd service, `urist-fort-watch.service`
(`scripts/fort_watch.py`, logic in
`src/dfagent_harness/fort_reload.py`), polls `journal.db` every
60 s for new `game_over` events and, for each one, restarts
`urist-df-main.service` through the supervisor, then verifies
the reload and resumes the planner loop. It is a separate
service, not a daemon hook and not an extension of `run_df.py`:

- Not a daemon hook: the daemon is the thing that stops on a
  fall, and it is stopped (via `Requires=`) by the very restart
  that resurrects the fort — a daemon that restarts its own
  parent unit would be killed mid-call. The watcher is
  independent of both, so it survives the daemon restarting.
- Not in `run_df.py`: that wrapper watches a pid; a fallen fort
  still has a live pid, so the fall is invisible to it, and
  teaching it to poll the journal would conflate "keep this DF
  alive" with "decide the fort is dead".
- It never fights the supervisor: the restart goes through the
  supervisor's own unit (`systemctl restart
  urist-df-main.service`), and `run_df.py` still owns the reload
  sequence (stale-DF kill, pinned-save load, pause verification,
  pid watch). The watcher never kills DF itself and never
  touches the game.

**Detection route, decided: the `game_over` journal event ONLY.**
The journal event is the daemon's authoritative fall signal —
written only when an `export_region` screen was actually cleared
(LP-16) — and reading it needs no RPC and no game interaction,
so the watcher works even if the daemon died right after
logging it. The title-screen focus read was evaluated and
rejected: it needs a live RPC connection to a DF that may be
mid-shutdown, it duplicates the daemon's own focus read, and it
cannot distinguish "title screen because the fort fell" from
"title screen because the eval suite just loaded another save /
a human reloaded / DF just started". Title-screen corroboration
remains a possible future enhancement, not v1 — the watcher
must never restart on a title screen alone.

**Why the resume step is part of this track.** After the
restart the daemon comes back fresh with `loop_paused`
persisted True by the LP-16 stop (LP-16's own comment: "a
resurrection must resume the loop explicitly"). Restarting DF
without resuming the loop would leave a reloaded fort sitting
paused forever — a restart that changes nothing. So the watcher,
after the restart, verifies in order: `GET /v1/health` reports
DF reachable → `GET /v1/status` shows citizens > 0 (a fort is
loaded with living citizens; this is the live read, not the
stale-cache case AGENTS.md warns about) → `POST
/v1/control/daemon/resume` → `GET /v1/control/daemon` shows
`loop_paused` false. Only then is the fall marked handled. This
uses only existing public endpoints; no daemon code changed and
the LP-16 semantics (daemon stops, DF stays alive) are
untouched.

## 3. The design decision owed — N = 3, and what happens at the guard

**N = 3 resurrections from the same save; the 4th fall trips the
guard.** Reasoning:

- A reload replays from the pinned save (129-04-22), an earlier
  state — not the death state — so each resurrection is a
  genuine second chance at the same stretch of history, not a
  respawn at the death point.
- N = 1 would end the run on a single fluke (one bad siege, one
  mistake), which defeats the point of autonomy.
- A fort that dies three times from the same save has
  demonstrated a structural cause, not bad luck: the same
  stretch kills it repeatedly, and each replay costs hours of
  wall-clock game time (~7 FPS).
- Three restarts is far below the supervisor's StartLimitBurst
  (20/30 min), and falls are hours apart, so this guard — not
  systemd's burst limit — is the binding stop.
- There is no time-based auto-reset: a decaying count would let
  a structurally doomed fort loop forever on a slow schedule.

**Escalation when the guard is hit.** The 4th fall gets no
restart. The watcher writes one loud, named journal event,
kind `fort_resurrection_guard`, whose detail names the save,
the fall count, the max (3), and the reset command — and then
takes no further restart action for that save. The event is
written exactly once per trip (later falls from the same save
are advanced past silently, so the journal is not spammed every
poll). The coordinator sees it in the journal / event feed the
same way as any other daemon event, and in the watcher state
file (below). A guard-tripped save also never retries: the
guard is the terminal state until reset.

**Reset is deliberate, by command only:**

```
.venv/bin/python scripts/fort_watch.py reset --save region2-00125-04-12
```

It zeroes the count, clears the guard, writes a
`fort_resurrection_reset` journal event, and preserves
`last_handled_event_id` — already-seen falls stay seen, so a
reset never re-fires an old fall. A different save gets its own
count automatically (the state file is per-save), so loading a
new save after a fall does not inherit the old save's count.

**Durability.** The count lives in
`~/.config/df-agent-harness/fort-resurrection-<save>.json`
(versioned, atomically written temp + rename), not in memory:
it must survive the fall itself (which restarts DF, not the
daemon) and a daemon restart. `~/.config` survives VM
replacements (unlike `/etc` and `/tmp`). A corrupt / wrong-
version / other-save state file starts fresh and says so (the
watcher logs it); it never silently trusts a half-written file.

**Failure handling (so a broken reload cannot loop).** A
restart is recorded as *pending* when issued; `last_handled`
advances only after restart + recovery fully succeed. If the
`systemctl` call fails or recovery times out (10 min), the
watcher writes a `fort_resurrection_failed` journal event and
retries the same fall only after an 1800 s backoff — never
every 60 s poll, and never on top of systemd's own
Restart=on-failure loop. A retry of the same pending event
does NOT count as another resurrection: one fall costs one
count however many attempts its reload takes.

**First-run baseline.** When no state file exists — or the
existing one is unreadable (corrupt, wrong version, other
save) — the watcher records the newest existing `game_over` id
as handled and resurrects nothing: falls that predate the
watcher were already handled by hand, and a corrupt state file
must not resurrect the whole past (that would spend up to 3
resurrections on old falls, then trip the guard).

**Eval runs.** Stop the watcher first (`systemctl stop
urist-fort-watch.service`): an eval anchor fall must not be
resurrected or counted against the pinned save. Backstop: the
watcher skips any poll while a reload-request file exists
(eval-directed restart in flight). Re-enable it when the eval
run ends (`systemctl start urist-fort-watch.service`).

## 4. What changed, per file

- **`src/dfagent_harness/fort_reload.py`** (new) — pure logic,
  no systemctl, no sleeps, no game calls: `MAX_RESURRECTIONS =
  3`; `ResurrectionState` (load/save_to, strict parse, atomic
  write); `state_path` (per-save file); `validate_save_name`
  (rejects path traversal / shell-hostile names);
  `find_unhandled_game_over_events` / `max_game_over_id`
  (read-only SQLite, malformed rows raise);
  `append_journal_event` (best-effort — observability must
  never block a restart; returns None on failure);
  `decide` (restart / guard_trip / skip_guarded, pure, retry
  does not recount); `reset_state`; `is_fort_loaded` /
  `daemon_resumed` (malformed status bodies read as "not
  ready", never raise); `should_skip_poll`;
  `http_get_json` / `http_post_json` (malformed 2xx JSON raises,
  non-2xx returns the parsed body or None).
- **`scripts/fort_watch.py`** (new) — service entrypoint:
  `run` (flock so two watchers can never double-restart a fall;
  `--once` for checks), `reset`, `status` (state + unhandled
  falls as JSON). `handle_event` (journal intent first, then
  systemctl, then recovery gates), `recover_after_restart`
  (health → citizens > 0 → resume → verify), `poll_once`
  (baseline, reload-request skip, backoff). Own
  `default_state_dir` (same rule as the daemon's) so the
  watchdog does not share its watched process's import chain.
- **`systemd/urist-fort-watch.service`** (new) — `Type=simple`,
  `Restart=on-failure`, `PartOf=urist-stack.target`, runs
  `fort_watch.py --save region2-00125-04-12 run` as root with
  `HOME=/home/hatch`.
- **`systemd/urist-stack.target`** — watcher added to `Wants`
  and `After`, so it comes up and goes down with the stack.
- **`scripts/install-supervisor.sh`** — watcher unit added to
  the install loop and to the final `is-active` check.
- **`docs/DAEMON.md`** — short section pointing at the watcher
  (no daemon behavior changed).
- **`tests/test_fort_reload.py`** (new, 45 tests, all offline)
  — save-name malformed table; state round-trip / corrupt /
  wrong-version / wrong-type / other-save; unhandled-event
  filtering, bad `after_id`, malformed journal row; decide
  table (three restarts, 4th trips guard, guarded skips,
  retry does not recount); reset preserves handled ids;
  journal append / missing DB / bad kind; status-predicate
  tables (`is_fort_loaded`, `daemon_resumed`); HTTP helpers
  against a local `http.server` (good JSON, malformed JSON,
  non-object JSON, error-with-body, error-empty, POST);
  `handle_event` with fakes (success, restart failure,
  recovery failure, guard never calls the restarter, resume
  failure); `poll_once` (first-run baseline, new fall after
  baseline, backoff, reload-request skip); `reset`/`status`
  commands.

Not touched, deliberately: `src/dfagent_harness/daemon.py`
(LP-16 semantics untouched), `scripts/supervisor/run_df.py`,
`systemd/urist-df-main.service` (no unit change — the watcher
restarts the existing unit as-is), any Lua helper, any live
test, dfkit.

## 5. Wiring the coordinator must do

1. **Install the units** (after a VM replacement, `recover.sh`
   first, as usual):
   ```
   bash scripts/install-supervisor.sh
   ```
   This copies `urist-fort-watch.service`, reloads systemd,
   enables the target, and — on a handover — starts the target,
   which now Wants the watcher. Verify:
   ```
   systemctl is-active urist-fort-watch.service
   systemctl status urist-fort-watch.service --no-pager | head -20
   ```
   The watcher logs to the systemd journal (`journalctl -u
   urist-fort-watch.service`); expect `watching save=...` and,
   on first run, `first run: baselined last_handled_event_id=N`.
   If the watcher exits immediately with "another fort_watch is
   already running", a manual `fort_watch.py run` is holding the
   flock — stop it; never run a manual watcher alongside the
   supervised one.
2. **No daemon or DF change is needed.** The watcher reads the
   journal the daemon already writes and restarts the unit that
   already exists. Do not add a daemon-side hook: the watcher
   is the hook.
3. **Eval runs:** `systemctl stop urist-fort-watch.service`
   before the run, `systemctl start urist-fort-watch.service`
   after. (The reload-request backstop covers only the window
   between the suite writing the request and run_df consuming
   it.)
4. **Guard tripped:** read the `fort_resurrection_guard` journal
   event (or `fort_watch.py status --save
   region2-00125-04-12`), investigate why the fort keeps dying
   from the pinned save, and only then reset deliberately:
   ```
   .venv/bin/python scripts/fort_watch.py reset --save region2-00125-04-12
   ```
   Never reset the count to "see if it works this time" without
   investigating — that is exactly the loop the guard exists to
   stop.

## 6. Live-proof bar (UNVERIFIED — coordinator's call)

Against a **real** fort fall (do NOT manufacture one — there is
no spare fort to kill; wait for a genuine fall, e.g. the live
fort's end, or a fall on a fort the coordinator explicitly
designates expendable). All of the following must hold, in
order:

1. The daemon logs `game_over` and stops the loop (LP-16
   behavior, unchanged) with DF alive at the title screen.
2. Within ~60 s the watcher logs the resurrection (journal:
   `fort_resurrected` with `resurrection 1/3`, state file
   shows `resurrections: 1`).
3. `urist-df-main` restarts via the supervisor (run_df reloads
   the pinned save; no human runs systemctl).
4. `GET /v1/status` shows citizens > 0 and the watcher logs
   `RESURRECTED-OK`; the planner loop resumes (`GET
   /v1/control/daemon` shows `loop_paused: false`) and the fort
   plays on from the pinned save with no human action.
5. The state file survives the restart (count still 1 after
   the daemon comes back).

Guard proof (needs three more genuine falls from the same save,
so it will take a while — do not fake falls to rush it):

6. After the 3rd resurrection the 4th fall writes exactly one
   `fort_resurrection_guard` journal event, `urist-df-main`
   is NOT restarted, and the watcher takes no further restart
   action on later polls.
7. A deliberate `fort_watch.py reset` clears the count (state
   file shows 0, guard false, `fort_resurrection_reset` in the
   journal) and the next genuine fall resurrects again.

Until (1)–(5) run, LP-19 stays OPEN and this doc stays marked
UNVERIFIED. A unit test alone is not verification (repo rule).

## 7. Follow-ups / known limitations

- **Coordinator:** §5 wiring + live proof (§6) + close LP-19
  in the gap register with the proof cited.
- **The pinned save is the resurrection point.** The watcher
  reloads whatever `urist-df-main.service` pins
  (`region2-00125-04-12` today). If the pinned save changes,
  the `--save` in `urist-fort-watch.service` must change with
  it, or the count will be keyed to the wrong save. The state
  file is per-save, so a stale `--save` starts a fresh count
  rather than inheriting — safe, but the doc must name the save.
- **No title-screen corroboration (v1).** Detection is the
  journal event alone (see §2 for why the focus read was
  rejected). If a `game_over` event is ever observed without a
  fall, or a fall without the event, that is a new gap item
  with its own evidence — not a silent extension of this one.

## 8. VG-10 addendum — the fall without the event (2026-11-29)

The §7 case happened, live, 2026-11-29 23:09:54–23:10:12 UTC:
the fort fell, DF died on map unload, the daemon's RPC died
with it, no `game_over` was ever written, and the watcher
stayed idle while `urist-df-main` loop-failed 20 times on the
missing `world.sav` (base folder `world.dat`-only) to
start-limit-hit. VG-10 closes it with a second trigger in the
watcher alone (`scripts/fort_watch.py`): DF-death evidence from
the watcher's own observations (df-main unit `failed`, or DF
absent a full poll interval under an active/activating unit) +
base save `world.dat`-only + last known live fort (newest
ticked journal row within 24 h) → preserve evidence, preserve
the fallen save aside, restore the base from the newest dated
backup, `reset-failed`, restart, verify the post-restore guards
(paused; drink ≥ 10) before resuming. The N=3 guard is shared
with the `game_over` path; a deliberate `systemctl stop`
(unit `inactive`) never fires. Full detail, exact trigger
conditions, and the live-proof bar are in
`INTEGRATION-VG10.md`. `fort_reload.py`'s "journal event ONLY"
statement in §2 / its module docstring is superseded for the
watcher by VG-10; the LP-19 `game_over` path itself is
unchanged.
- **Recovery uses the daemon HTTP API with the state-dir
  token.** If the daemon's auth setup changes (token rotation,
  `--no-auth`), the watcher's resume step must be re-checked;
  a failed resume is a `fort_resurrection_failed` event with
  stage `resume`, not a silent success.
- **The watcher does not diagnose why the fort fell.** That is
  the diary/death-investigation loop's job; the guard only
  stops the loop from hiding a structural cause behind
  resurrections.
