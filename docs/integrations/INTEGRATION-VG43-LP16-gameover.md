# INTEGRATION — VG-43 game-over capture + LP-16 fort-ended handling

Worktree: `~/workspace/df-agent-harness-worktrees/vg43-lp16-gameover-capture-handling`
Branch: `vg43-lp16-gameover-capture-handling`, rebased onto
`origin/main` @ `cca8e24` (was from `8ce5ff0` before the rebase;
see "Rebase onto cca8e24" below). Offline-only track: no live game
was contacted, no game-over was manufactured, and the fall-17 text
is NOT claimed anywhere — it was never captured and is lost for
good.

Note: this doc lives at `docs/integrations/INTEGRATION-VG43-LP16-gameover.md`
(the repo's per-track location). The root `INTEGRATION.md` path was
deleted on main by `cca8e24` and is not restored.

## Background (the two falls)

- **Fall 17, 2026-11-30 ~21:25 UTC.** Logem Uzolònul (only living
  citizen) went berserk from breaking-point stress and attacked the
  stray cat. ~300 ticks later the game showed the fortress-ending
  textviewer, then the export_region screen, then the main menu (DF
  alive, daemon healthy). The daemon had the kill-switch on
  (`dialog_advance=false`), so nothing dismissed anything and nothing
  captured the ending text — the LP-17 capture lives in
  `dismiss_current`, which never runs while the kill-switch holds.
  The daemon then tick-skipped on `title` every 30 s, and on stop hung
  ~2 min on its stop-time quicksave against the menu-state game until
  systemd SIGKILLed it at TimeoutStopUSec. The only fort-ended
  signals in the journal were `dialog_blocked` (export_region) and
  `save_dir_changed` (world.sav mtime → absent).
- **LP-16's earlier instance, 2026-11-29 ~17:35 UTC.** The daemon
  dismissed a textviewer into `export_region`, then stalled on the
  modal (`dialog_blocked`, "not in the dialog allowlist") while the
  game simulated on to the death. The game reached the title screen
  on its own.
- **Logem went INSANE, not dead.** No `unit_death` event, no Store
  deaths row for unit 5073, last sample alive. The detector below
  therefore never consults deaths at all.

## (a) CAPTURE (VG-43) — the kill-switch path captures the held textviewer

### What changed

- `src/dfagent_harness/dialogs.py`
  - **`capture_held_textviewer(client, focus)` (new).** Read-only
    capture of a held textviewer: returns `read_textviewer(client)`
    when the focus starts with `textviewer`, else `{"ok": False,
    "reason": "focus ... is not a textviewer; no capture
    attempted"}` without touching the game. A failed read returns
    `ok False + reason`. Never raises. No dismiss, no pause, no
    keys, no state change.
  - **`textviewer_capture_detail(tv)` (new).** The journal detail
    for one capture: `textviewer title=<title> page=<file>[static
    ...]; text: <text>` on success, `textviewer capture failed:
    <reason>` on failure. The capture text is untrusted input (Lua
    JSON): non-str title/page/text degrade to `?` / `""`, text
    truncates at 2000 chars, reasons at 500, a non-dict capture
    degrades — never a raise. A static data/announcement page is
    labelled as generic stock text, not an epitaph (LP-23).
  - **`journal_detail(audit)` (refactored, output unchanged).** The
    textviewer half is now built by `textviewer_capture_detail`
    (same format as before); a failed/absent capture still yields
    the plain dismiss line.
- `src/dfagent_harness/daemon.py`
  - **`Daemon._capture_held_dialog(focus)` (new).** Calls
    `dialogs.capture_held_textviewer` and journals the result as
    its own **`dialog_text_captured`** row (paired with the
    `dialog_blocked` row, not folded into it — the `dialog_blocked`
    detail is unchanged, so existing greps/tests keep working).
    Never raises: a capture exception journals its reason and the
    tick goes on.
  - **`Daemon._planner_tick`, kill-switch branch.** On first sight
    of a blocking focus (the existing `_last_dialog_focus` dedup,
    once per focus) the daemon journals `dialog_blocked` as before,
    then calls `_capture_held_dialog(focus)`. A second tick with
    the same focus re-captures nothing. Tick-skip behaviour is
    unchanged.

### Shape decision

Paired `dialog_text_captured` row, not text folded into
`dialog_blocked`: the capture is evidence with its own lifecycle
(title/page/text, or a failure reason), and the blocking row stays
exactly as VG-36d wrote it.

## (b) HANDLING (LP-16) — detect the fort-ended state and stop cleanly

### Detection signals and precedence

`Daemon._handle_fort_ended(signal, focus, game_tick)` journals ONE
`fort_ended` event (deduped on `Daemon._fort_ended` — later signals
in the same run return False and journal nothing) carrying the
evidence: signal, focus, world.sav state (from the VG-36c save-dir
snapshot at detection), last game tick, and that no death is
required or expected. Precedence is evaluation order in
`_planner_tick`:

1. **`world_sav_absent`** — the VG-36c save-dir watch's own signal,
   reused, no second watcher: the baseline had world.sav present and
   this tick's trace snapshot has it absent. Checked right after
   `_vg36c_trace_tick`, on any focus, before the no-fort branch. A
   reload never trips it: while DF is down the focus probe fails and
   the tick returns before the trace, and while a save loads
   world.sav is present on disk.
2. **`export_region`** — the game-over modal, in two shapes:
   - kill-switch branch: the modal is held, not dismissed (fall 17).
   - advance-refusal path: `dialogs.advance` returned `ok False`
     with `blocked_by` starting `export_region` (dismiss failed).
     The fort has fallen whether or not the dismiss took — a failed
     dismiss is a stuck modal, not a live fort.
   - **`export_region_dismissed`** — `advance` returned
     `game_over=True` (the modal was cleared). This is the existing
     LP-16 path; the `game_over` journal row is still written first
     (see below), then `fort_ended`.
3. **`title_no_fort`** — focus `title` AND world.sav absent in the
   current snapshot AND (a fort was seen loaded this run
   `Daemon._fort_seen_loaded`, OR dated backups remain as evidence
   a fort existed). A title screen alone is NOT a fall: a reload
   passes through title with the save present on disk, and a daemon
   started before any fort sits on title legitimately. A fresh title
   with no save and no backups still just skips, as before. The
   backups disjunct covers restart-after-a-fall: the daemon never
   saw the fort loaded, but world.sav is absent while dated backups
   remain.

Deliberately NOT signals: the advance-exception path (the advance
raised — screen state unknown, retry next tick; the title/world.sav
signals cover the DF-died case), and any death event or Store deaths
row (fall 17 had none).

### What changed

- `src/dfagent_harness/daemon.py`
  - **`format_fort_ended_detail(signal, focus, world_sav_mtime,
    game_tick)` (new, module-level).** The `fort_ended` detail
    builder. Malformed inputs degrade, never raise (non-str signal
    prints as repr, non-numeric mtime reads as absent — including a
    bool mtime — non-int tick reads as unknown, including a bool).
  - **`Daemon._handle_fort_ended(signal, focus, game_tick)` (new).**
    Dedupes, journals `fort_ended` (with the tick column when the
    game tick is a real int), prints, and calls
    `set_loop_paused(True)`. Returns True when it fired.
  - **`Daemon._planner_tick`.** Early return when `_fort_ended`;
    captures the save-dir baseline before the VG-36c trace and
    checks signal 1; the no-fort branch checks signal 3;
    `_fort_seen_loaded` is set once a tick runs with a fort loaded;
    the kill-switch branch captures (a) and checks signal 2; the
    advance `game_over` path now calls `_handle_fort_ended` instead
    of `set_loop_paused(True)` directly; the advance-refusal path
    checks signal 2 for a stuck export_region.
  - **`Daemon._planner_loop`.** Breaks out after a tick that set
    `_fort_ended` — the planner thread exits instead of waking
    every interval to skip ticks forever. The daemon process stays
    up (HTTP + journal); `stop()` still runs a clean shutdown.
  - **`Daemon._fort_loaded_now()` (new).** Tri-state stop-time
    check: `(True, focus)` fort loaded, `(False, focus)` menu
    screen (or already fort-ended — no probe needed), `(None, None)`
    probe failed / unknown. A failed probe must NOT read as "no
    fort".
  - **`Daemon.stop()`.** The stop-time quicksave is now gated: when
    `_fort_loaded_now()` is False it journals `quicksave_skipped`
    and never calls `_quicksave_if_due`; otherwise it attempts the
    save exactly as before (including the H4 failure handling).
  - **`Daemon.__init__`.** New state `_fort_ended: bool = False`
    and `_fort_seen_loaded: bool = False`, next to the VG-36c state.

### The `game_over` row is kept — and NOT extended

`fort_reload.py` / `scripts/fort_watch.py` key the resurrection off
the `game_over` journal event, which by design is "written only when
an export_region screen was actually cleared". That contract is
unchanged: only the advance-cleared path writes `game_over` (and
then also `fort_ended`). The new signals write `fort_ended` only:

- A stuck export_region (dismiss failed) writes no `game_over` — a
  stuck screen needs a human, not a supervisor restart into the
  same modal.
- A title/world.sav fall writes no `game_over` — the title signal
  was evaluated and rejected as a watcher route in
  `fort_reload.py` (it cannot distinguish a fall from an eval reload
  or a fresh start), so the watcher must not learn to trust it.
  After such a fall the loop is paused (persisted); a resurrection
  or a fresh load must resume the loop explicitly, exactly as LP-16
  already established for the advance path.

### Stop / clean-exit behaviour

- On detection: one `fort_ended` row, loop paused and persisted
  (`set_loop_paused(True)` — a restart starts paused too), planner
  thread exits. No further planner ticks run — not even cheap
  skips. DF is NOT killed: the title screen is a valid state and
  the supervisor/reload path owns DF.
- The clean stop is a normal stop, not a failure, so the supervisor
  does not relaunch into a missing save (H3's pre-flight already
  refuses a missing save; this exit does not fight it or loop).

### Quicksave-skip condition

`stop()` skips `_quicksave_if_due(force=True)` entirely — no RPC
attempt, no hang — when `_fort_loaded_now()` returns False: the
fort already ended, or the focus probe reports a menu focus
(`title` / `loadgame` / `movieplayer`). It still attempts the save
when the fort is loaded, and when the probe fails (unknown): the
quicksave itself fails fast against a dead game, and a failed probe
must not silently drop a save. `stop()` journals
`quicksave_skipped` on a skip. The in-tick quicksave is untouched:
it only runs on ticks that passed the fort-loaded check.

## Tests

- `tests/test_dialogs.py` (+5 tests): held-textviewer capture
  happy path, non-textviewer reason (read never runs), capture
  failure best-effort, the malformed-input table for
  `textviewer_capture_detail` (12 rows: non-dict, ok-False with
  non-str/missing reason, 600-char reason truncated, ok-True with
  non-str title/page/text, 2500-char text truncated, non-bool
  `static_page` not labelled static, bool `static_page` labelled),
  and `journal_detail` byte-identical through the refactor.
- `tests/test_daemon.py` (+12 tests, 2 updated):
  - `TestFortEnded` (new): capture-on-first-block + dedup,
    non-textviewer reason, capture failure, export_region held
    (no-death: empty Store deaths table, no `unit_death` row),
    title after a loaded fort, title before any fort (skip),
    title with absent save and no backups (skip), title with
    absent save and backups (restart-after-fall), world.sav
    vanishing mid-run (reuses the `save_dir_changed` row),
    planner-loop thread exit after fort_ended, stop-time
    quicksave skip on title, stop-time quicksave still attempted
    when loaded and when the probe fails, malformed-input table
    for `format_fort_ended_detail` (6 rows).
  - `GameOverWiringTests`: the cleared-export_region test now also
    asserts `fort_ended`; the failed-dismiss test is renamed to
    `test_failed_export_region_dismiss_is_fort_ended_not_game_over`
    (see Deviations).
- Full offline suite (AGENTS.md invocation):
  `3267 passed, 2 skipped, 13 deselected, 621 subtests passed`.
  `ruff check` on all four touched files: clean.

## Live-proof bar (coordinator runs this live, not this track)

On the next real fall (or a controlled observation of the same
screens, if one exists without manufacturing the fall), verify:

1. **Capture:** the held dialog's text in the journal — a
   `dialog_text_captured` row carrying the ending textviewer's
   title, page filename, and text (kill-switch on), or the same
   content on the `dialog_dismissed` row (advance on).
2. **Single `fort_ended` row** with the firing signal
   (`export_region`, `export_region_dismissed`, `world_sav_absent`,
   or `title_no_fort`), the focus, the world.sav state, and the
   last game tick — and no second row on later ticks.
3. **The loop stopped:** no further planner ticks after
   `fort_ended` (no `tick done` lines, no 30 s `tick skipped`
   lines — the planner thread has exited), loop paused and
   persisted.
4. **No stop-time quicksave attempt** against the menu-state game:
   a `quicksave_skipped` row on stop, no ~2 min hang, no systemd
   SIGKILL.
5. **No restart churn:** the daemon's clean exit is not followed by
   supervisor relaunches into the missing save; no `game_over` row
   appears for a title/world.sav fall (resurrection stays keyed to
   a genuinely cleared export_region only).

The fall-17 text itself is NOT part of the bar: it was never
captured and cannot be recovered.

## Rebase onto cca8e24

The track was committed on `8ce5ff0` (one commit, `37e1689`); Change C
(`b9d61a2`, no-unpause dialog advance) and the docs move (`cca8e24`)
landed on main in the meantime, so the track was rebased onto
`origin/main` @ `cca8e24` (offline rebase, branch local-only, never
pushed). Conflicts and how each was resolved — both sides kept
throughout, no behaviour changed by the merge itself:

- `src/dfagent_harness/dialogs.py` — merged cleanly by git. Verified
  by inspection: `journal_detail` keeps Change C's tri-state
  `removed` rendering (`None` + dismissed → "pending (verified
  next tick)") AND the track's `textviewer_capture_detail`
  extraction (with the STRICT `tv.get("static_page") is True`
  check). `capture_held_textviewer` / `textviewer_capture_detail`
  kept as the track wrote them.
- `src/dfagent_harness/daemon.py` — one conflict hunk, in
  `__init__` only: Change C's `_dialog_tick_focus` /
  `_dialog_tick_value` / `_dialog_tick_at` block and the track's
  `_fort_ended` / `_fort_seen_loaded` block sat at the same spot;
  both blocks kept, Change C's first. The rest of `_planner_tick`
  merged cleanly: Change C's advance plumbing
  (`prev_tick=self._dialog_prev_tick(focus)`, `_store_dialog_tick`,
  the `dismiss_pending` branch, `_unpause_at_tick_end`,
  `_clear_dialog_tick` on a playable screen) AND all four
  fort-ended signals (`world_sav_absent` baseline check,
  `export_region` held + dismiss-failed, `export_region_dismissed`,
  `title_no_fort`), the kill-switch `_capture_held_dialog` call,
  and the stop-path quicksave skip are all present and in the same
  order as the track wrote them.
- `tests/test_daemon.py` — three conflict hunks, all the same
  cause: both tracks added a test class at the end of the file
  (`TestDialogAdvanceNoUnpause` on main, `TestFortEnded` on the
  track) with near-identical helper scaffolding. Resolved by
  keeping both full classes in sequence (Change C's first, then
  the track's), each with its own `_daemon` / `_close` /
  `_drive_tick` helpers. The rest of the file (including the
  track's renamed `test_failed_export_region_dismiss_is_fort_ended_not_game_over`)
  merged cleanly.
- `tests/test_dialogs.py` — merged cleanly by git. Both sets
  present: Change C's pending-removal test and the track's capture
  / malformed-input tests.
- `docs/DIALOGS.md` — merged cleanly (Change C's version kept; the
  track never touched it).
- Root `INTEGRATION.md` — main deleted it in `cca8e24`; not
  restored. This doc moved to
  `docs/integrations/INTEGRATION-VG43-LP16-gameover.md` (header
  updated to note the rebase and the new location).
- `docs/integrations/INTEGRATION-VG36d.md` — the track's copy of
  the VG-36d doc DROPPED: main already carries the same doc as
  `docs/integrations/INTEGRATION-VG36d-dialog-instrumentation.md`.
  That file was restored byte-identical to main's version (the
  rebase had mis-applied the track's rename onto it).

Verification after the rebase (main repo venv, `PYTHONPATH` at the
worktree's `src`, exact AGENTS.md offline invocation):
`3285 passed, 2 skipped, 13 deselected, 621 subtests passed`
(pre-rebase the track reported 3267 passed; +18 is Change C's
added tests). `ruff check` on all four touched Python files:
clean. No test expectation was changed to fit the merge; no code
behaviour was changed by the merge itself.

## Deviations from the brief (with reasons)

1. **Failed export_region dismiss now ends the fort.** The brief
   lists focus `export_region` as a detection signal without
   qualifying dismiss success; the pre-existing test encoded
   "failed dismiss is not game over". Both are kept true at
   different layers: no `game_over` row (dialogs didn't clear it,
   so the resurrection watcher stays blind to it), but a
   `fort_ended` row and a stopped loop — the modal only appears
   after a fall, so retrying its dismiss forever is stalling on a
   dead fort. The test was renamed and re-asserted accordingly.
2. **Title signal needs world.sav absent, not just "title with no
   fort loaded".** The brief's plain reading would fire on any
   title screen after a fort was loaded — including the supervisor
   reload window, where a fresh DF briefly sits on title while the
   daemon still remembers the old fort (the client reconnects
   transparently). A reload always has world.sav present on disk;
   a fall has it absent (fall-17 evidence). The extra conjunct
   removes that false positive at the cost of one theoretical miss
   (a fall that leaves world.sav present — uncovered by any live
   evidence; the export_region signal is the backstop there).
3. **`static_page` now requires a real `True`.** The old
   `journal_detail` labelled any truthy `static_page` as static.
   `read_textviewer` already normalises it to a real bool, so live
   output is unchanged; only malformed captures are tightened.
   Covered by the malformed-input table.
4. **Two journal rows on the advance-cleared path.** `game_over`
   (kept, for fort_watch) plus `fort_ended` (new, the deduped
   terminal event). "ONE fort_ended event" holds — there is exactly
   one `fort_ended` row — but the fall is recorded twice under two
   kinds, because the two kinds have different consumers (the
   resurrection watcher vs. the terminal stop). Documented above.
5. **`docs/DIALOGS.md` untouched.** Its LP-16 section says
   "implemented, NOT yet proven live"; this track changes the
   daemon side and adds no live proof, so the doc stays true as
   written. The coordinator updates it when the live bar above
   is cleared.
6. **Root `INTEGRATION.md` housekeeping.** The VG-36d track's doc
   already occupied the root path; it was moved unchanged to
   `docs/integrations/INTEGRATION-VG36d.md` so this track's doc
   could take the root path the brief requires. No content was
   lost or edited. (Superseded by the rebase onto `cca8e24`: main
   moved both VG-36d/Change C docs to `docs/integrations/` and
   deleted the root path, so this doc moved to
   `docs/integrations/INTEGRATION-VG43-LP16-gameover.md` and the
   track's duplicate VG-36d copy was dropped — see "Rebase onto
   cca8e24" below.)
