# INTEGRATION.md — LP-16: daemon cannot dismiss the game-over `export_region` modal

Track: `track/lp16-export-region` (base `22cba42`). Worktree:
`~/workspace/df-agent-harness-worktrees/lp16-export-region`.
Status: **implemented + offline tests green; NOT proven live.**
LP-16 stays OPEN in the gap register until the live-proof bar below
runs. Do NOT manufacture a game-over to prove it — there is no spare
fort to kill (the live fort has 1 citizen; the scratch fort is
reserved for the R2-5 probe).

## 1. Research findings — what `export_region` is

- **Class / focus.** `viewscreen_export_regionst`, DFHack focus
  string `export_region`. Confirmed present in the installed DFHack
  0.47.05-r8 build: `libdfhack.so` carries its vtable plus a
  `T_state` enum and a `T_units_progress` substruct — i.e. the
  screen is a state machine (prompt → exporting, with per-unit
  progress → done), not a static prompt.
- **When it appears.** Only in the game-over flow, after the fall
  announcement. The incident sequence matches exactly: the daemon
  dismissed a textviewer (the fall announcement, event 2810) and
  the next focus was `export_region` (event 2811). The fall is
  decided before this screen opens; the screen cannot un-fall a
  fort.
- **What it asks.** Whether to write the region's Legends export
  files — world history, sites & pops, and map bitmaps. The
  `region1-00306-01-01-world_*.txt/.bmp` files in the DF install
  root are that export's output.
- **What `dfhack.screen.dismiss` does to it.** Only marks the
  screen for removal when the game enters its event loop; it never
  runs the screen's input/feed handler, so it never chooses
  "export" — dismissing is declining the export. The screen is
  not a scripted conversation (unlike topicmeeting/dipscript), so
  nothing re-creates it once dismissed. Underneath it is the title
  screen (focus `title`, already a `NON_MODAL` prefix) — exactly
  where the incident observed the game ending up on its own.
- **What happens if it is left alone.** The incident shows the
  game eventually reached the title screen on its own — but that
  is an observation, not a mechanism the harness controls. Left
  alone, the daemon stalls on it: `advance()` refuses it as
  unknown, every tick logs `dialog_blocked` and skips, and the
  daemon cannot act while the game-over flow is pending.
- **Does the export have value to the harness? No.** Nothing in
  the harness reads the export files (no code consumes
  `world_history.txt`, `world_sites_and_pops.txt`, or the map
  bitmaps); the diary and journal already record the fort's story
  from live state. The export is also regenerable: the save
  folder's `world.sav` retains all world data, and Legends-mode
  `exportlegends` regenerates the same class of files from it.
  Skipping the export is a documented trade-off, not a loss.
- **Safety under the dialog rule.** The rule is that a modal whose
  only option is game-committing must be NAMED and returned as a
  failure, never chosen for the player. Dismissing export_region
  chooses nothing about the fort — the fort is already dead. The
  only thing at stake is the optional export files (above).
- **Residual risk (stated, not hidden).** The export only starts
  on an explicit menu choice and no harness path ever makes that
  choice, so in the autonomous flow the daemon can only meet this
  screen in its prompt state, where dismiss is a plain decline.
  If a human chose Export first and the daemon then met the screen
  mid-export, a dismiss could leave partial export files on disk
  (the save itself is untouched — the export writes separate
  files). That case is outside the autonomous flow.

## 2. Design choice — (a) dismiss + `game_over` flag, not pure (b)

Implemented: **(a) dismissable**, with a `game_over` hook flag.

- Pure **(b)** — stop the loop on seeing export_region without
  dismissing — was rejected: it leaves the modal up and relies on
  "the game eventually reached the title screen on its own", which
  is incident evidence, not a mechanism; and it needs daemon-side
  changes this track must not make, so it would deliver no behavior
  change at all from this track.
- Plain **(a)** alone was also rejected: dismissing without a
  signal fixes the stall but leaves the daemon spinning no-fort
  ticks on the title screen forever (`title` is in `NO_FORT_FOCI`,
  so every tick prints "no fort loaded" and skips).
- The hybrid dismisses by the proven textviewer mechanism (the
  same `dismiss_current` code path, no new Lua, no keypress) and
  `advance()` returns `game_over=true` whenever an export_region
  screen was actually cleared, so the daemon can log a `game_over`
  event and stop the loop cleanly. The flag is set only on a
  successful clear (dismissed and removed) — a failed dismiss is
  a stuck modal, not a game over, and the flag stays False.

## 3. What changed, per file

- **`src/dfagent_harness/dialogs.py`**
  - `ALLOWLIST`: `"export_region": (True, ...)` — dismissable, with
    the reason naming the game-over context and the `game_over` flag.
  - Module docstring: allowlist comment block documents the
    research (class, export files, dismiss-is-decline, no harness
    consumer, regenerable, mid-export caveat, flag).
  - `classify_focus()`: now returns `("unknown", False, ...)` for
    any non-string focus (hardening for untrusted Lua JSON; the
    prefix match below is str-only). `None`/`""` behavior is
    unchanged.
  - `advance()`: new `game_over` key in **every** return dict
    (False by default, True only when an export_region dismiss
    cleared the screen). No other behavior changed; the daemon's
    tick loop was NOT touched.
- **`tests/test_dialogs.py`** (5 new tests, all offline, monkeypatched)
  - `test_classify_export_region_dismissable`: allowlist entry,
    prefix inheritance.
  - `test_classify_focus_malformed_inputs`: table of 8 bad inputs
    (`None`, `""`, `123`, `["export_region"]`,
    `{"focus": "export_region"}`, `"EXPORT_REGION"`,
    `" export_region"`, `"export_region\n"`) → all `unknown`,
    never raising; valid forms still classify.
  - `test_advance_dismisses_export_region_and_flags_game_over`:
    one dismiss round (`export_region` → `title`), `ok` True,
    `game_over` True.
  - `test_advance_export_region_dismiss_failure_is_not_game_over`:
    failed dismiss → `ok` False, `blocked_by` set, flag False.
  - `test_advance_textviewer_dismiss_is_not_game_over`: ordinary
    dismiss leaves the flag False, so a live fort never trips the
    clean-stop path.
- **`docs/DIALOGS.md`**
  - Allowlist table: `export_region` row.
  - New section "The game-over export screen (LP-16 — implemented,
    NOT yet proven live)" with the research, the safety argument,
    the design justification, the caveat, and the live-proof bar.
  - "Wired in / Daemon" bullet notes the pending `game_over` wiring.
- **`INTEGRATION-lp16-export-region.md`** (this file — the
  pre-existing combined `INTEGRATION.md` in the worktree root
  already exists for the R2 tracks, so this track's note follows
  the per-track `INTEGRATION-<track>.md` convention).

Not touched, deliberately: `src/dfagent_harness/daemon.py` (the
tick loop and any stop logic are the coordinator's), `ui.py`,
any Lua helper, any live test.

## 4. Wiring the coordinator must do

In `daemon.py`, `_planner_tick`, where the `dialogs.advance()`
result is handled (after the `dialog_dismissed` journal loop,
next to the existing `if not res.get("ok"):` block):

```python
if res.get("game_over"):
    self.journal.log_event(
        "game_over",
        "fort has fallen; export_region dismissed, title screen "
        "reached; stopping the planner loop cleanly")
    print("dfh planner: game over; stopping the loop", flush=True)
    # Stop the planner loop cleanly here (however the daemon
    # stops its tick loop — e.g. set the loop-paused/stop flag
    # the run loop checks — do NOT kill DF: the title screen is
    # a valid state and the supervisor/reload path owns DF).
    return
```

Notes for the wiring:
- Place it **before** the `if not res.get("ok"):` handling or
  make it independent of `ok`: a successful game-over dismiss
  returns `ok=True`, so the existing failure branch will not
  fire for it.
- The `dialog_dismissed` audit for `export_region` is already
  journalled by the existing loop — the `game_over` event is in
  addition to it, not instead of it.
- Do not add a `game_over` journal event type to any allowlist
  that would filter it out — check `diary.py` / `routes_events.py`
  event-type lists if the event does not show up (both already
  list `dialog_dismissed` / `dialog_blocked`; confirm `game_over`
  passes the same filters).
- No M1-driver change is needed: the driver calls
  `POST /v1/control/advance`, which returns the result dict
  including `game_over`; the driver may surface it, but the
  daemon is the owner of the stop.

## 5. Live-proof bar (UNVERIFIED — coordinator's call)

Against a **real** game-over screen (do NOT manufacture one —
there is no spare fort to kill; wait for a genuine fall, e.g.
the live fort's end, or a fall on a fort the coordinator
explicitly designates expendable):

1. The daemon dismisses `export_region` (journal:
   `dialog_dismissed` with `export_region -> title`,
   `dismissed=true, removed=true`).
2. The focus reaches the title screen (focus `title`).
3. The journal carries a `game_over` event (requires §4 wiring).
4. The daemon stops ticking instead of logging `dialog_blocked`
   or spinning "no fort loaded" ticks.
5. No partial export files are left behind beyond the prompt-state
   expectation (no `region*-world_*` files mid-write; the save
   folder itself is untouched).

All five must hold. Until then LP-16 stays OPEN and the DIALOGS.md
section stays marked UNVERIFIED. A unit test alone is not
verification (repo rule).

## 6. Follow-ups

- **Coordinator:** §4 daemon wiring + live proof (§5) + close
  LP-16 in the gap register with the proof cited.
- **Mid-export edge case:** if a human ever chooses Export while
  the daemon is running, the daemon could meet the screen
  mid-export; the prompt-state argument (§1) does not cover that
  case. If that ever matters, the fix is a Lua state probe
  (`viewscreen_export_regionst.state` via df-structures) before
  dismissing — not attempted here because the field layout was
  not verifiable offline (symbols.xml carries only the vtable
  address). Leave as a known limitation, not a gap item, unless
  it is ever observed live.
- **No other game-over screens are covered.** If the fall flow
  ever presents a different focus (e.g. a `gameover` focus), it
  will still refuse as unknown by design — that is the safe
  default, and it would arrive as a new gap item with its own
  evidence, not a silent extension of this one.
