# INTEGRATION.md — VG-57: the appoint flow strands the game on the Esc menu / nobles list

Track: `track/vg57-option-modal` (base `b226149`, HEAD of
`origin/main`). Worktree:
`~/workspace/df-agent-harness-worktrees/vg57-option-modal`.
Status: **implemented + offline tests green; NOT proven live.**
VG-57 stays OPEN until the live-proof bar below runs (the
coordinator deploys + live-proves; this track does not touch the
live game, daemon, or DF processes).

## 1. Live evidence (verified read-only in the scratch journal)

Scratch journal `~/.config/df-agent-harness-scratch/journal.db`:

- **Daemon event 3347, 2026-12-02 14:16:46 UTC** —
  `dialog_blocked`: "game on blocking focus 'option'; blocking
  modal 'option' is unknown (focus 'option' is not in the dialog
  allowlist; no prior tick to compare (first sighting — assumed
  blocked, no unpause probe)); refusing to dismiss — returning as
  a failure; tick skipped".
- **Decision 4082, 14:15:53 UTC, tick 47310** —
  `ui:appoint_noble` ok=0: "nobles screen did not appoint Minkot
  Seshrakust as manager (read-back: {})".
- **Decision 4083, 14:16:15 UTC, tick 47310** — `queue_job` ok=1
  (same frozen tick as 4082; the clock did not advance past
  47310 until after the live dismiss).
- **Decision 4086, 14:24:04 UTC, tick 48381** —
  `ui:appoint_noble` ok=1: "Minkot Seshrakust appointed manager"
  (the retry after the coordinator's live dismiss).
- **Daemon event 2013, 2026-12-02 03:00:04 UTC** —
  `dialog_blocked`: same shape for focus
  `'layer_noblelist/List'` (the nobles list screen).
- **Decision 2748, 02:58:19 UTC, tick 336510** —
  `ui:appoint_noble` ok=1: "Ducim Kolison appointed manager" (the
  nearest appoint before event 2013 — it SUCCEEDED, so the list
  was not left by a failed appoint's own keys; the opening key
  is unrecorded, a queued/late-processed key from the flow is
  the working hypothesis, not a proven fact). The clock advanced
  across the event (tick 339532 at 02:59:08 → 345028 at
  03:01:18) and the next planner tick ran normally, so 2013 cost
  one skipped tick, not a hard stall — unlike 3347, which stalled
  the loop until the coordinator's live dismiss (tick 12 done
  14:24:16, game tick 48381).

Coordinator's live verification (handoff, 2026-12-02 ~14:16–
14:25 UTC): the coordinator dismissed the `option` screen live
via the proven `dfhack.screen.dismiss` path (VG-50 precedent:
screen identified read-only, default state, no selection made;
dismiss never runs the input handler so nothing is committed;
`viewscreen_optionst` is the live-observed viewscreen class),
the loop resumed, and the appoint retry succeeded.

## 2. Design decisions

- **`option` is dismissable.** `viewscreen_optionst`, the Esc
  main menu, is a plain menu screen, not a scripted conversation:
  its items (Save Game, Abandon the Fortress, ...) act only on an
  explicit menu choice, and `dfhack.screen.dismiss` never runs
  the input handler, so dismissing chooses nothing — no save, no
  abandon, no setting changed — and nothing re-creates it once
  dismissed; underneath it is the map view it was opened from.
  Same reasoning as `export_region`, and unlike
  `export_region` it carries no `game_over` flag (the fort is
  alive under the menu). Live evidence is the strongest in this
  track: stranded (event 3347) + dismissed live by hand the same
  day + loop resumed + retry succeeded. The prefix also covers
  any `"option/..."` sub-screen of the same menu, on the same
  reasoning (a sub-screen of the Esc menu likewise acts only on
  an explicit choice, which a dismiss never makes).
- **`layer_noblelist/List` is dismissable.** `viewscreen_noblest`,
  the nobles list screen: closing it without choosing commits
  nothing — an appointment only commits on the chooser Return,
  and when the focus reads the list (topmost screen) no chooser
  is open, so dismissing the list selects nobody. It is the
  screen the harness itself opens with `n` and its designed exit
  is Escape. It is not a scripted conversation (no dipscript),
  so nothing re-creates it once dismissed; underneath it is the
  map view. **The key is the full observed focus string, not the
  `layer_noblelist` prefix**: no other `layer_noblelist`
  sub-focus has been observed live, and an unobserved sub-focus
  (e.g. the unit chooser, whose focus string is unknown) stays
  unknown/refused by default — the safety rule forbids guessing.
  Live dismiss proof for this exact screen is still owed (the
  2013 event is a stranding, not a dismiss); the test pins the
  routing only, and the doc says so.
- **No daemon change.** The daemon routes any non-map focus
  through `dialogs.advance` (`daemon.py`, `_planner_tick`), and
  `advance()` already routes the `dismissable` kind through the
  proven `dismiss_current` path with the VG-36c pending-removal
  semantics. Classifying both foci as dismissable is the whole
  wiring change; no new branch, no new Lua, no new flag.
- **`appoint_noble` guards (the root-cause fix).** Two focus
  probes inside the key sequence: (1) after `n`, verify the
  nobles screen actually opened (focus starting with
  `layer_noblelist`) before sending any navigation key — this is
  the 4082 shape (keys into a textviewer while the nobles screen
  never opened); (2) after the chooser Return, probe before the
  trailing Escape and skip it when already on the map view —
  Escape from dwarfmode opens the Esc menu. A failed probe
  refuses (ok False + reason), never guesses; the caller retries
  next tick. Any other non-map focus after the chooser Return
  still gets exactly one Escape — that is what the
  `ensure_map_view` backstop below would send anyway. The
  `ensure_map_view` guards are unchanged and remain the backstop.
- **Not done (deliberate scope cut).** `create_stockpile` and
  `remove_stockpile` share the blind-trailing-Escape pattern; they
  are out of scope for this track. Follow-up: apply the same
  probe-before-Escape guard there (or lift it into a helper) in a
  later track — no behaviour change here, no claim made about
  them.

## 3. What changed

- `src/dfagent_harness/dialogs.py` — `ALLOWLIST` gains
  `"option"` (dismissable) and `"layer_noblelist/List"`
  (dismissable), each with a comment citing the live evidence
  (events 3347 / 2013, the coordinator's live dismiss, the
  dismiss semantics). The header comment documents both screens
  in the established style.
- `src/dfagent_harness/ui.py` — `appoint_noble`: focus probe
  after `n` (refuse unless the nobles screen opened), focus
  probe after the chooser Return (skip the trailing Escape when
  already on the map view). No signature change; no change to
  `ensure_map_view`, `dismiss_dialog`, or the stockpile flows.
- `docs/DIALOGS.md` — allowlist table rows for both screens, and
  a new VG-57 section (incident, both events with the journal
  cross-check, the dismiss reasoning, the appoint-flow hardening,
  the live-proof bar, marked UNVERIFIED for the nobles list).
- `tests/test_dialogs.py` — `test_classify_option_dismissable`,
  `test_classify_noblelist_dismissable` (incl. the boundary that
  the bare `layer_noblelist` prefix stays unknown),
  `test_advance_dismisses_option`,
  `test_advance_dismisses_noblelist` (both mirror the
  export_region / dfhack_menu advance tests; both assert
  `game_over` is False).
- `tests/test_ui.py` — new `TestAppointNoble` (6 tests) using the
  existing ui-module seams (`df_window_id`, `get_focus`, `_keys`,
  `_adult_citizens`, `probe_nobles` — no new fake harness):
  happy path (one trailing Escape from the list), the 4082
  regression (no Escape when already on the map), nobles screen
  never opens (only `n` sent, no navigation keys, no probe),
  probe failure after `n`, probe failure after the chooser Return,
  unexpected non-map focus after the chooser Return (exactly one
  Escape). Fixtures use only live-observed values: foci
  `dwarfmode/Default`, `layer_noblelist/List` (event 2013),
  `textviewer`; the citizen name Minkot Seshrakust (decisions
  4082/4086); the viewscreen class `viewscreen_optionst`
  (coordinator's probe). No assumed focus string is encoded.

## 4. Test results

Offline suite (AGENTS.md invocation, main repo `.venv`):
`.venv/bin/python -m pytest tests/ -q
--ignore-glob='tests/*_live.py' -k "not TestBriefingsLive and not
TestCatalogLive and not TestDiagnoseLive and not TestSitesLive and
not TestTasksLive and not TestWikiLive"` — **3930 passed, 2
skipped, 13 deselected, 887 subtests passed in 174.90 s**.
Targeted files first: `tests/test_dialogs.py tests/test_ui.py`
— **107 passed, 16 subtests passed**.
`ruff check src scripts tests` — **all checks passed**.

## 5. Live proof still owed (coordinator deploys + live-proves)

With the daemon running against the scratch fort:

1. (a) A blocking `option` focus is dismissed by the DAEMON
   (not by hand — the coordinator has already dismissed it live
   by hand) and the loop resumes.
2. (b) A blocking `layer_noblelist/List` focus is dismissed by
   the daemon and the loop resumes — no live dismiss of this
   exact screen exists yet.
3. (c) An appoint attempt no longer strands the game on either
   screen (the guards hold under a live textviewer interruption
   if one occurs; the happy-path appoint still verifies by
   read-back).

Until that runs, VG-57 stays OPEN and the DIALOGS.md section
stays marked UNVERIFIED for the nobles list. Do NOT manufacture
a stranding (e.g. by forcing a textviewer) to prove it — wait
for the real cases.

## 6. Pre-push self-review (standing gate, AGENTS.md)

Re-read the full diff as a critic before commit:

- **Untrusted input.** New allowlist entries flow through the
  existing str-only prefix match in `classify_focus`; a
  non-string focus is still "unknown". The new `appoint_noble`
  probes validate with `isinstance(..., str)`; a missing /
  non-str focus refuses, and a probe that raises (including a
  non-dict `.get` failure — the `.get` is inside the try) is
  caught by the inner `except Exception` and returns ok False.
  No new parsing of Lua JSON.
- **Error paths.** Every new return in `appoint_noble` is ok
  False with a named reason; nothing new can raise out of the
  function (the outer `except CalledProcessError` still covers
  the key sends). `advance()` is unchanged — the new kinds flow
  through the existing dismissable branch with VG-36c
  pending-removal semantics, and neither screen sets
  `game_over` (asserted in tests).
- **No duplicated blocks.** The two probe blocks in
  `appoint_noble` are near-twins but differ in reason text and
  follow-up action; the file's style is explicit sequential
  blocks, and a shared helper would add indirection for two
  uses. The tests share one `_run` helper.
- **No stale comments/docs.** The `dialogs.py` header, the
  DIALOGS.md table + VG-57 section, and the test docstrings all
  cite the same events (3347 / 2013 / 4082 / 4086 / 2748) and
  agree on what is proven vs. owed.
- **Findings (fixed before commit).** (1) The first draft of
  the DIALOGS.md reconstruction claimed the trailing
  `ensure_map_view` in decision 4082 had closed the Esc menu
  again — contradicted by the journal (the game was still on
  `option` at event 3347, 53 s after the decision); rewritten to
  the verified sequence. (2) The first draft said the SAME
  appoint flow stranded the game on the list in the 03:00 case
  and that the backstop Escapes failed — contradicted by the
  journal (the nearest appoint, 2748, succeeded; the clock
  advanced across the event; no ui action opened the list);
  rewritten with the journal cross-check, the transient nature
  of the stall, and the opening key marked unknown (queued-key
  hypothesis, not fact). (3) The textviewer cause in 4082 is the
  coordinator's reconstruction ("e.g. a berserk announcement"),
  not a journal-proven fact — hedged as such in code, tests,
  and docs.
- **Verdict: PASS** — no open issues; the diff is safe to hand
  over. (Live proof is owed by design, not a review failure.)

## 7. Follow-ups (not this track)

- Same probe-before-Escape guard for `create_stockpile` /
  `remove_stockpile` (shared blind-trailing-Escape pattern).
- The 2013 opening key is unrecorded: if a later incident shows
  a queued/late-processed key re-opening a menu after a UI flow
  returns, that is a separate investigation (key delivery while
  paused vs. tick-end processing).
