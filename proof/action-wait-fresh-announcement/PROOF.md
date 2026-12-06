# action-wait fresh announcement -> LP-17 resolver (live proof)

Date: 2026-12-06. Track `track/action-wait-fresh-announcement`, base
`09310f3`. Scratch fort only: `gen2-region7-00332-0-00336-05-02` on
RPC 5002 / Xvfb :102. The live S2 fort and daemon were not touched.

## The defect

`actions.unpause_with_guard` (merged with `90d23e8`) recovers the
post-load unpause flake behind `announcement_popup.space_recovery_guard`,
but a `fresh-announcement` block re-raised the original `_Fail`. The
guard's freshness is measured in **game ticks**, and a paused game does
not advance them: a report that is fresh when the game pauses stays
fresh for the whole wait. The result was the precise failure the
farm-wait track recorded on this save — guard
`{allowed: false, blocked: 'fresh-announcement', newest_age: 5}` while
paused, then `unpause_with_guard` re-raised
`pause flag did not stick: wanted False, got True`, and the farm/brew
task failed even though the daemon's own tick-end path already knows
how to capture and dismiss that popup.

## The fix

`actions.popup_resolver(...)` installs the daemon's existing LP-17
capture-then-dismiss callback (`Daemon._resolve_announcement_popup`,
which calls `announcement_popup.resolve_popup`) in a ContextVar for the
duration of:

- `Daemon.run_task` (so every task/recipe wait has it),
- `Daemon._planner_loop` around `_planner_tick`, and
- the direct `POST /v1/actions/...` route.

When the guard names `fresh-announcement`, `unpause_with_guard` calls
that resolver, retries the plain `set_paused(False, send_space=False)`
once, and re-raises the original failure if the resolver returns False.
The capture records the announcement text **before** Enter
(`world_announcement`), then Enter clears the popup, and the existing
`verify_cleared` check proves the unpause sticks. No second dismiss
mechanism, no wall-clock age rule, no change to `set_paused`'s
semantics. Outside a resolver scope (plain CLI, direct unit calls) the
old loud failure is unchanged.

## Live state (identical for both arms)

`run_arm.py` restarts only the scratch DF (selected by
`/proc/<pid>/cwd`), loads the 05-02 save, and then:

```
loaded: focus=dwarfmode/Default date=336-05-11 paused=True tick=146775
raw SetPauseState(False) -> paused=True tick=146776
fresh announcement at the paused tick -> age=0
guard before task: {allowed: False, blocked: 'fresh-announcement',
                    focus: 'dwarfmode/Default', reports_empty: False,
                    newest_age: 0, now: (336, 146776)}
```

The loaded save's own force-pause is real: the raw unpause advances the
clock one tick and the game re-pauses, exactly the shape that used to
fail a task wait. The fresh announcement is fired through the game's
own `dfhack.gui.showAnnouncement` at the frozen tick, so its age cannot
go stale while the game is paused. That is the trap the old guard could
not escape.

The task is `POST /v1/tasks/gather` on a daemon whose planner and
poller are parked (`loop_paused=true`, all intervals 86400), with the
arm's code on `PYTHONPATH`; the request is the real HTTP surface.

## Arm A — pre-fix (main, no resolver)

`proof/action-wait-fresh-announcement/pre/response.json`:

```json
{"http_status": 200, "took_s": 33.2,
 "body": {"ok": false, "action": "task:gather",
  "reason": "pause flag did not stick: wanted False, got True (Space fallback disabled on this path)",
  "error_kind": "verification", "took_ms": 548,
  "box": [15, 19, 65, 25, 29, 65]}}
```

Journal kinds: **none** (`journal.json` is `[]`). The guard still read
`fresh-announcement` after the task (`newest_age: 1`), the game stayed
paused, and the gather designation never produced a job. This is the
reproduction of the failure the real farm/brew tasks hit.

## Arm B — post-fix (worktree, resolver routed in)

`proof/action-wait-fresh-announcement/post/response.json`:

```json
{"http_status": 200, "took_s": 33.6,
 "body": {"ok": true, "action": "task:gather",
  "before": {"total": 3, "marked": 0}, "after": {"total": 3, "marked": 3},
  "reason": "marked 3 shrub(s) in [15, 19, 65, 25, 29, 65]; 2 GatherPlants job(s) spawned",
  "detail": {"job_evidence": {"jobs": [
     {"id": 11368, "type": "GatherPlants", "pos": [20, 24, 65]},
     {"id": 11369, "type": "GatherPlants", "pos": [25, 22, 65]}]}},
  "took_ms": 2245}}
```

`journal.json`, in order:

```
world_announcement: world announcement (tick 146776, year 336, time 146776,
  source dfhack-announcements): capture-then-dismiss must clear this.
dialog_dismissed: announcement popup -> dwarfmode/Default (attempts=1);
  text: capture-then-dismiss must clear this.
```

The text is recorded before Enter; one Enter clears the force-pause;
the wait retries the plain unpause and the action proceeds. After the
task the guard is `{allowed: true, blocked: null, newest_age: 105,
now: (336, 146881)}` — the clock advanced 105 ticks during the action,
proving the game was genuinely unpaused, then re-paused. Focus is
`dwarfmode/Default`; the game is paused with no modal.

## What this proves, and its limits

- Proved live on the real game through the real HTTP surface: the same
  force-paused, fresh-announcement state fails the task wait pre-fix
  and recovers, records the text first, and completes the action
  post-fix.
- Proved the routing is the existing LP-17 resolver (journal
  `world_announcement` then `dialog_dismissed`, one Enter), not a new
  mechanism and not a changed age rule.
- Limit: the announcement is a real game announcement fired through
  `showAnnouncement`, not a popped native window; the force-pause is
  the loaded save's own state (cleared by Enter). The fix's branch is
  the guard's `fresh-announcement` block, which is exactly what a popup
  and the frozen-tick age both produce; the popup's visual identity is
  irrelevant to the routing, but no live S2 popup was available.
- Not deployed to S2. The live fort/daemon were untouched; the scratch
  DF was stopped after the run.

Artifacts: `pre/` and `post/` (state-before.json, response.json,
journal.json, daemon.log, summary.json), driver `run_arm.py`.
