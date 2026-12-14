# DF Agent Harness — Dialog handling

Mikey's directive (2026-11-26): "There MUST be a way to properly
handle dialogs. This is a roadblock, not a hard blocker. Figure it
out." He rejected both the keystroke exception and flagging dialogs
as a limitation. So there are no keystrokes for game actions and no
punting: a modal is handled programmatically or it is named as a
failure.

## The programmatic route (proven live 2026-11-26)

DFHack's Lua API (0.47.05-r6 docs):

- `dfhack.screen.dismiss(screen[,to_first])` — "Marks the screen to
  be removed when the game enters its event loop. If `to_first` is
  true, all screens up to the first one will be deleted."
- `dfhack.screen.isDismissed(screen)` — "Checks if the screen is
  already marked for removal."
- `dfhack.gui.getCurViewscreen([skip_dismissed])` — topmost
  viewscreen. `dfhack.gui.getCurFocus([skip_dismissed])` — its focus
  string. `dfhack.gui.getViewscreenByType(type[, depth])` and
  `dfhack.gui.getDFViewscreen(...)` — find a screen by type / the
  topmost non-DFHack screen.

Proven live on a native `viewscreen_textviewerst`:

1. Created and showed it (`dfhack.screen.show` returned true); focus
   changed to `textviewer`.
2. `dfhack.screen.dismiss(vs)`; `isDismissed` returned true.
3. After the game entered its event loop (a short unpause-and-
   repause), the stack came back clean: topmost screen
   `viewscreen_dwarfmodest`, focus `dwarfmode/Default`, no
   textviewer in the parent chain.

The removal happens when the game enters its event loop, so a
dismiss is verified on the NEXT planner tick, after the tick-end
unpause has let the game run — VG-36c: the advance itself never
unpauses the game (crash 6 died in the dismiss's unpause window,
2026-11-30, and the kill-switch run did not crash with the advance
off). The `removed` field of the dismiss audit is tri-state: True
(gone at the re-read), False (dismiss refused), None (marked for
removal, verified next tick).

## Detection

`dialogs.is_blocking(client, prev_tick=None)`: reads the focus
string and the game tick ONCE (a paused collect — the game is never
unpaused) and compares that tick with `prev_tick`, the tick the
previous planner tick read for the same focus (stored by the
daemon; None on a first sighting, which is assumed blocked). A
modal is blocking when the focus is not a playable screen AND the
tick did not advance since the baseline. The tick comparison is on
absolute ticks, so a year boundary between the two reads is a +1
advance, never a wrap to 0. The tick read is a paused collect (read
safety): it pauses (verified) and restores the entry pause state
through `paused_read`. VG-42: that read passes `send_space=False`,
so a pause flag that will not stick inside the advance fails loudly
instead of reaching the `set_paused` Space fallback — no keypress
is ever sent on the dialog path. The focus probe reads GUI state only
(safe while running). VG-51: a failure of the tick read is step-named
with the paused_read phase that died
(`is_blocking:tick_after:entry|pause|read|restore`), so the journal
row names the exact inner call — a death on "entry" means the RPC
server was already gone before the read touched anything. A failure
with no phase keeps the plain `is_blocking:tick_after` step.

## The advance check

`dialogs.advance(client, max_rounds=5, prev_tick=None)` — the harness
equivalent of dfkit's `advance`. While time is not moving, check the
current viewscreen; if a blocking screen is present, dismiss it
programmatically (per the allowlist) and re-check. Returns a dict:
`ok`, `cleared` (one audit dict per screen dismissed, with
focus_before / focus_after / dismissed / removed), `blocked_by`
(the focus string that could not be cleared, or None), `reason`,
`tick` (the freshest game tick read in this call, for the next
tick's baseline). A blocking screen that cannot be cleared is NAMED
in a zero-tick failure instead of timing out quietly. A dismiss
whose removal is still pending returns `ok` False with
`dismiss_pending` True: the caller must still let the game run (the
daemon's tick-end unpause) so the removal lands, and must not act
through the dialog this tick. A resolved liaison meeting returns
`dismiss_pending` the same way — its bye textviewer appears only
once the game runs.

Wired in:

- **Daemon** (`daemon.py`, `_planner_tick`): when the focus is not
  `dwarfmode/Default`, the tick runs `dialogs.advance` instead of
  the old keystroke `dismiss_dialog`, passing the stored tick
  baseline for that focus (`prev_tick`) and storing the tick the
  advance read for the next tick. Cleared screens are journalled
  as `dialog_dismissed` (with the audit); a refused screen is
  journalled as `dialog_blocked` and the tick is skipped. When
  `advance()` returns `dismiss_pending=true`, the tick is still
  skipped but the game IS unpaused at the tick's end, so the
  marked screen's removal lands and the next tick verifies it.
  When `advance()` returns `game_over=true` (an export_region screen was
  cleared — LP-16), the daemon logs a `game_over` event and stops
  the loop cleanly instead of ticking on (VG-43).
  VG-51: before the advance engages a textviewer, the daemon
  captures it (read-only) and classifies it
  (`dialogs.is_game_over_textviewer`: `page_filename` is
  `data/announcement/end3` or the title is `Withered`). A game-over
  screen goes through the advance/dismiss path as before. Any other
  textviewer is a report popup: the game advances with it up, so
  while the poller's clock proves it is advancing the daemon leaves
  it held — the capture is journalled once per focus as
  `dialog_text_captured` and the tick falls through to the full
  collect instead of returning. The advance only engages a report
  popup when the clock stalls against it (or the capture fails, or
  the poller tick is stale — all three degrade to the old engage
  path, never to a stall). The HTTP advance endpoint does NOT get
  this gate: it calls `dialogs.advance` directly, so a report popup
  advanced that way is still dismissed, not ignored.
  VG-51 follow-up: the gate's decision is journalled
  (`dialog_gate_decision`, once per distinct decision — focus +
  decision + reason) BEFORE the advance can die on it, so the
  next instance names why it engaged (capture failed + reason,
  game-over classification, clock stalled with baseline vs
  poller tick, stale tick). A failed capture is never silent
  again — including a capture that RAISES (previously swallowed
  to None). The ignore now requires a positively identified
  report (`dialogs.is_report_textviewer`: ok, not game-over,
  and carrying a non-empty title, page, or text); an ok-but-
  content-free capture is unidentified and engages. The ignore
  ALSO requires a VALID baseline the poller tick moved past —
  observed advancement with the screen held. A first sighting,
  or a malformed/missing baseline, now engages: the dialog-tick
  baseline ages out in seconds (`_DIALOG_TICK_MAX_AGE_S`) while
  a real planner tick takes minutes, so in practice every
  sighting is a first sighting. The live S2 fort was held at
  one tick behind a liaison textviewer for ~30 min on
  2026-12-06 (journal gate rows 7536/7547/7552, all
  `baseline=none` and `ignore`); first-sighting engage is the
  fix, proved live on scratch (`proof/textviewer-recovery/`).
  A failed `dialog_advance_failed` row also carries
  `entry_paused=`
  (the paused_read entry pause state: True means a "restore"
  death was the comparison read, False means it was the
  restore's SetPauseState write). The older VG-51 premise (a
  report popup left held while the poller proves the game is
  advancing) is superseded; see
  docs/integrations/INTEGRATION-VG51-followup.md for the
  force-pause clock semantics and the open live probe.
  This replaces the `DIALOG_KEYS` keystroke path entirely.
- **HTTP** (`POST /v1/control/advance`): runs the advance check on
  the daemon's client and returns the result dict; cleared/refused
  screens are journalled the same way.
- **M1 driver** (`scripts/m1_driver.py`, `_advance_clock`): when the
  clock does not move during a window, the driver calls
  `POST /v1/control/advance` and logs the result, so a modal can
  never stall a run silently.

## Safety rules / allowlist

Not every modal may be dismissed. A modal whose only option is
game-committing must be NAMED and returned as a failure, never
chosen for the player. The allowlist (`dialogs.ALLOWLIST`) is built
from live evidence; anything outside it is REFUSED by default — an
unknown modal is never dismissed.

| Focus (prefix) | Dismissable | Reason |
|---|---|---|
| `textviewer` | yes | Announcement/help text; closing it commits nothing. Proven live. |
| `topicmeeting` | **no** (plain dismiss) — resolvable via `resolve_topicmeeting()` | Liaison meeting; plain `screen.dismiss` re-creates it every tick. Resolved programmatically by jumping the dipscript to its farewell step (see below). Proven live 2026-11-27; no keypress used. |
| `announcelist` | yes | Announcements list; closing it commits nothing. |
| `export_region` | yes | Game-over region-export prompt; the fort is already dead, dismissing skips the optional Legends export files and commits nothing about the fort. `advance()` also returns `game_over=true` when it clears one, so the daemon can stop the loop cleanly (LP-16, not yet proven live — see below). |
| `option` | yes | Esc main menu (`viewscreen_optionst`); a plain menu whose items act only on an explicit choice, which `screen.dismiss` never makes — dismissing chooses nothing (no save, no abandon). Stranded live 2026-12-02 (daemon event 3347) and dismissed live the same day by the coordinator via the proven `screen.dismiss` path; the loop resumed and the appoint retry succeeded (VG-57, see below). |
| `layer_noblelist/List` | yes | Nobles list screen (`viewscreen_noblest`); closing it without choosing commits nothing — an appointment only commits on the chooser Return, and with this focus topmost no chooser is open. Stranded live 2026-12-02 (daemon event 2013). Live dismiss proof for this exact screen still owed (VG-57, see below). |
| `dfhack/lua/*` (except `load_screen`) | yes — **not** via the allowlist | **VG-50 (offline; live proof owed):** a DFHack Lua menu over a loaded fort (e.g. `dfhack/lua/hotkeys/menu`, live 2026-12-01). It is not a game dialog — there is no game text to capture — so it classifies as its own kind (`dfhack_menu`, not `dismissable`) and `advance()` routes it through the same `screen.dismiss` path with no capture. `is_blocking` treats it as blocked regardless of tick movement: the menu throttles the sim (~244 ticks/min) without freezing it, so the tick comparison alone would read "advancing". The `load_screen` overlay stays refused (it is DFHack's loading screen, not a menu). |
| anything else | **no** | Unknown or game-committing; named and returned as a failure. |

Verified live 2026-11-26:

- **Dismiss:** a native textviewer was shown, `advance` detected
  it as blocking, dismissed it programmatically, and the focus
  returned to `dwarfmode/Default` with the clock advancing.
  Audit: `focus_before=textviewer, focus_after=dwarfmode/Default,
  dismissed=true, removed=true`.
- **Capture (VG-14, offline; live proof owed):** `dismiss_current`
  reads the textviewer BEFORE dismissing it
  (`lua/read_textviewer.lua`: title, `page_filename`, and the
  page text from `src_text` values) and attaches the capture to
  the audit; both journal call sites log it via
  `dialogs.journal_detail`. The fall page is a STATIC generic
  extinction page (`data/announcement/end3`, title "  Withered  ")
  — not a personalized epitaph, and its text cannot name a cause
  of death (LP-23 correction), so the journal line labels it as
  such and never claims otherwise.
- **Refusal:** a trade screen (`tradegoods/NoTraders`, not in the
  allowlist) was shown; `advance` returned `ok=false`,
  `blocked_by="tradegoods/NoTraders"`, with the reason naming the
  screen and the allowlist. The screen was NOT dismissed (focus
  stayed on it until the test cleaned it up by hand).
- **dismiss_current guards itself (live root cause 2026-12-14):**
  `advance()` classified before dismissing, but `dismiss_current`
  had no allowlist check of its own — a direct caller on playable
  `dwarfmode/Default` dismissed `viewscreen_dwarfmodest` itself
  (`dismissed=true, removed=true`) and DF died on the next
  unpause. This killed three scratch DFs on the
  vg49-lp26-claim-mood track and the lp26-vg49-relief claim leg
  before it (misattributed then to memory pressure).
  `dismiss_current` now classifies `focus_before` via
  `classify_focus` and refuses anything not dismissable: no Lua
  runs, audit returns `refused=true` with kind and reason.
  Proof: `proof/vg49-lp26-claim-mood/PROOF.md`.

## The meeting screen (verified live 2026-11-27)

The meeting screen is the proven blocking case: DeepSeek's dfkit
showed the live meeting screen ignored LEAVESCREEN and only closed
with its menu key, and the outpost liaison meeting left a fort at
tick 225920 for 20+ minutes. It was first written into the allowlist
as dismissable (dismiss = end the meeting with no agreement) on
the assumption that the dismiss mechanism proven on native
viewscreens would apply — the live case below proves it does NOT,
and gives the resolution that does apply instead.

**Live verification on a REAL meeting screen: DONE 2026-11-27 — and it
CORRECTS the allowlist.** The scratch fort (region5, 238-07-18) was
found frozen at tick 222278 with the outpost liaison meeting open —
screenshot showed "The Fisherdwarf Urvad Takûsthututh meets with the
outpost liaison Reg Mng..." / "Reg Mengokol: I am your liaison from
the Mountainhomes. Let's discuss your situation." The FIRST screen
was a `viewscreen_textviewerst` (focus `textviewer`); `advance`
dismissed it in one round (focus `textviewer` ->
`dwarfmode/Default`, clock advancing 222278 -> 222287). But the
meeting then re-presented as a genuine `viewscreen_topicmeetingst`
(focus `topicmeeting`) — the peek view: "There is much to share...
<Information added to Civilizations/World Info>" with the single
option "a - Finish peeking in on conversation." **That screen does
NOT dismiss.** Five live experiments, all on the same meeting:
(1) dismiss the topicmeeting child — marked dismissed, but a NEW
topicmeeting appeared (different address; the parent re-creates the
child); (2) dismiss the parent meetingst — marked dismissed, child
stayed, tick frozen; (3) dismiss child + parent together — both
marked, game ticked exactly +1, then the screen re-appeared;
(4) write `option_key_pressed = 97` ('a') on the topicmeeting —
field set (read-back 97), screen ignored it (the field is only read
inside feed(), which runs on input events, not ticks);
(5) write `popup.flags.close_screen = true` — ignored. Also
established: `feed()` cannot express the letter 'a' —
`df.interface_key` (1615 entries, enumerated numerically) has no
single-letter key (SELECT=1, LEAVESCREEN=6); letter-key menu options
are raw SDL keysyms, not interface keys. Structure found live:
stack dwarfmodest -> meetingst (parent) -> topicmeetingst (child);
`meeting_diplomat_info` (civ 68, diplomat 4275, cur_step 3, topics
[8,6,5], no agreement yet); no flaggable "peek" state in the
meeting/popup flags. **So `topicmeeting` is UNDISMISSABLE by plain
`screen.dismiss` in `dialogs.ALLOWLIST` (not dismissable as
previously written): the meeting is a scripted conversation
(dipscript) that only ends when the player makes the menu choice,
and no dismiss route can make it.**

**RESOLVED programmatically 2026-11-27 — no keypress was ever
needed.** Mikey's decision (same day): programmatic routes first,
thoroughly; the 'a' keypress only as an absolute last resort. The
route found: the dipscript itself is the state machine, and its
state is writable from Lua. The meeting's `dipscript_info` (code
`DWARF_LIAISON`, script file `data/dipscript/dwarf_liaison`) holds
5 steps: 0 textviewer (`dwarf_liaison1`, next 1), 1 topic
discussion (next 2), 2 diphistory `SHORT` (next 3), 3 topic
discussion (next 4), 4 textviewer (`dwarf_liaison_bye`,
next -1 = script end). The live meeting was at `cur_step` 3.
Writing `meeting.cur_step = 4` (the farewell step) and dismissing
the topicmeeting child + parent meetingst in one Lua call made the
next tick present the bye textviewer; `advance` dismissed it by
the proven textviewer route; the game set `cur_step` to -1 (its
own done marker), the liaison left the map, the popup vector
emptied, and the clock ran 6000+ ticks over 60 s with focus
`dwarfmode/Default` and no re-presentation. Citizens stayed 11.
The jump skips only the remaining discussion DISPLAY: by the time
the peek view is showing, the discussion steps' state effects
(topic list built, history recorded) have already happened; the
farewell text is still shown. No agreement is made (there is none
in this script) and the liaison returns next year. This is
implemented as `dialogs.resolve_topicmeeting()` (`lua/
resolve_meeting.lua`, which refuses unless the last step is a
farewell textviewer with `next_step_idx == -1`) and `advance()`
routes a blocking topicmeeting to it. The 'a' keypress Mikey
allowed as a last resort was never used — the route is fully
programmatic. Ending the peek commits NOTHING (no agreement, no
trade; the NPCs keep talking off-screen and the meeting concludes
on its own). The scratch fort, frozen at tick 222291 before the
resolution, is unblocked (tick 228925 after verification, paused).
The 07-18 backup preserves the pre-resolution state.

Two corrections to the earlier (2026-11-26) reasoning, both from
this live case:
- The liaison does NOT need a trade depot to meet: this fort has no
  depot and the liaison still arrived in autumn and opened the
  meeting. A depot is needed for TRADE, not for the meeting itself.
- A frozen clock with 0 jobs over a long watch is the signature of
  a blocking modal, not a job-creation failure: the autumn farm
  watches that showed "0 PlantSeeds jobs in 600 s" ran against this
  frozen clock. **Every watch must verify the tick advances; a
  0-job reading with a frozen tick proves nothing.** See
  docs/FARMING.md and the coordinator log (2026-11-27).

## The game-over export screen (LP-16 — implemented, NOT yet proven live)

Found live 2026-11-29 ~17:35 UTC, at the fort's fall. Daemon
events 2810/2811: it dismissed a textviewer into focus
`export_region`, then logged `dialog_blocked` — "blocking modal
'export_region' is unknown (focus 'export_region' is not in the
dialog allowlist)". The game-over flow opens export_region and the
dialog handler had no route for it, so the tick loop stalled on the
modal (last completed tick 158848; the game kept simulating to the
death at 164456 while the daemon could not act). The game
eventually reached the title screen on its own.

**What it is.** `viewscreen_export_regionst`, focus
`export_region` — confirmed present in the installed DFHack
0.47.05-r8 build (`libdfhack.so` vtable plus its `T_state` enum
and `T_units_progress` substruct). It is the screen the game-over
flow opens after the fall announcement (the textviewer the daemon
had just dismissed): a state machine (prompt → exporting, with
per-unit progress → done) that offers to write the region's
Legends export files — world history, sites & pops, and map
bitmaps (the `region1-00306-01-01-world_*.txt/.bmp` files in the
DF root are that export's output). It appears only once the fort
has fallen: the fall is decided before the screen opens.

**What dismiss does.** `dfhack.screen.dismiss` only marks the
screen for removal when the game enters its event loop; it never
runs the screen's input/feed handler, so it never chooses
"export" — dismissing is declining the export. The screen is not
a scripted conversation (unlike topicmeeting/dipscript), so
nothing re-creates it once dismissed; underneath it is the title
screen (focus `title`, already a NON_MODAL prefix), which is
exactly where the incident observed the game ending up on its own.

**Why dismissing is safe under the dialog rule.** The rule is
that a modal whose only option is game-committing must be NAMED
and returned as a failure, never chosen for the player.
Dismissing export_region chooses nothing about the fort — the
fort is already dead. The only thing at stake is the optional
export files, and those have no harness consumer: the diary and
journal record the fort's story from live state, and no harness
code reads `world_history.txt`, `world_sites_and_pops.txt`, or
the map bitmaps. The export is also regenerable: the save
folder's `world.sav` keeps all world data, and Legends-mode
`exportlegends` regenerates the same class of files from it.
Skipping the export is therefore a documented trade-off, not a
game-committing choice.

**Caveat (residual risk, stated, not hidden).** The export only
starts on an explicit menu choice, and no harness path ever makes
that choice — so in the autonomous flow the daemon can only meet
this screen in its prompt state, where dismiss is a plain
decline. If a human chose Export first and the daemon then met
the screen mid-export, a dismiss could leave partial export
files on disk (the save itself is untouched — the export writes
separate files). That case is outside the autonomous flow; the
live-proof bar below checks the title screen is reached, which
is the prompt-state outcome.

**Design choice: (a) dismiss + `game_over` flag, not (b) stop
on sight.** Pure (b) — treat the game-over flow as terminal and
stop the loop when export_region is seen, without dismissing —
was rejected: it leaves the modal up and relies on the incident's
observation that "the game eventually reached the title screen
on its own", which is evidence, not a mechanism the harness
controls; and it would need daemon-side changes this track must
not make, so it would deliver no behavior change at all. Plain
(a) alone was also rejected: dismissing without a signal fixes
the stall but leaves the daemon spinning no-fort ticks on the
title screen forever (`title` is in `NO_FORT_FOCI`, so every
tick prints "no fort loaded" and skips). The implemented hybrid
dismisses by the proven textviewer mechanism (same code path, no
new Lua, no keypress) and returns `game_over=true` from
`advance()` whenever an export_region screen was cleared, so the
daemon can log a `game_over` event and stop the loop cleanly.
The daemon wiring is the coordinator's — see
`docs/integrations/INTEGRATION-lp16-export-region.md`.

**Live-proof bar (UNVERIFIED — the coordinator's call, against
a real game-over screen; do NOT manufacture one — there is no
spare fort to kill).** With the daemon running against a fort
that genuinely falls: the daemon dismisses export_region, the
focus reaches the title screen, the journal carries a
`game_over` event (after the coordinator's daemon wiring), and
the daemon stops ticking instead of logging `dialog_blocked` or
spinning no-fort ticks. Until that runs, LP-16 stays OPEN and
this section stays marked UNVERIFIED.

## The Esc main menu and the nobles list (VG-57 — implemented, live proof OWED for the nobles list)

Found live 2026-12-02 on the VM scratch stack (Udibendok /
region5). Two stalls, one root cause — the planner's appoint flow
(`ui.appoint_noble`, decision 4082, 14:15:53 UTC):

- **Event 3347 (14:16:46 UTC).** The appoint flow left the game on
  the Esc main menu: `dialog_blocked` — "game on blocking focus
  'option'; blocking modal 'option' is unknown (focus 'option' is
  not in the dialog allowlist...)". The appointment never registered
  (read-back `{}` — "nobles screen did not appoint Minkot
  Seshrakust as manager"). The daemon refused to dismiss by design
  and stalled the loop (no planner tick completed) until the
  coordinator dismissed the screen live via the proven
  `dfhack.screen.dismiss` path (VG-50 precedent: screen identified
  read-only, default state, no selection made; dismiss never runs
  the input handler so nothing is committed). Verified: tick 12
  done 14:24:16, game tick 48381 — the loop resumed — and the
  appoint retry (decision 4086, 14:24:04) succeeded
  ("Minkot Seshrakust appointed manager").
- **Event 2013 (03:00:04 UTC, same day).** The SAME appoint flow
  stranded the game on the nobles list screen instead:
  `dialog_blocked` — "game on blocking focus
  'layer_noblelist/List'; blocking modal 'layer_noblelist/List' is
  unknown...".

**How the appoint flow strands the game.** `appoint_noble` sent
its keys blind after the opening `ensure_map_view`. The
coordinator's reconstruction of decision 4082: the keys went out
while a textviewer was up (e.g. a berserk announcement), so the
nobles screen never opened, the navigation keys landed elsewhere,
and the trailing Escape — sent unconditionally — landed on the map
view, where Escape OPENS the Esc main menu. The appointment never
registered (read-back `{}`), and the game was left on the menu:
the next planner tick (14:16:46) found focus `option`, logged
`dialog_blocked`, and skipped, and the loop stalled on the frozen
tick 47310 until the coordinator dismissed the screen live. The
03:00 case is the same screen reached another way: the nearest
appoint decision (2748, 02:58:19, "Ducim Kolison appointed
manager") had SUCCEEDED, no ui action in the journal opened the
list afterwards, and the clock kept advancing across the event
(tick 339532 at 02:59:08 → 345028 at 03:01:18) with the next
planner tick running normally — so that one cost a single skipped
tick, not a hard stall, and how the list closed is not in the
journal (no `dialog_dismissed` row). The opening key is
unrecorded; a queued/late-processed key from the appoint flow is
the working hypothesis, not a proven fact. Either way the
allowlist decision does not depend on which key opened the
screen — it depends on the screen's nature (below) — and the
appoint-flow hardening (below) closes the blind-keys hole that
produced the 4082 case.

**What `option` is.** `viewscreen_optionst`, focus `option` — the
Esc main menu. It is a plain menu screen, not a scripted
conversation: its items (Save Game, Abandon the Fortress, ...)
act only on an explicit menu choice, and `dfhack.screen.dismiss`
never runs the input handler, so dismissing it chooses nothing —
no save, no abandon, no setting changed — and nothing re-creates
it once dismissed; underneath it is the map view it was opened
from. Dismissable on the same reasoning as `export_region`, and
unlike `export_region` it carries no `game_over` flag: the fort is
alive under the menu.

**What `layer_noblelist/List` is.** `viewscreen_noblest`, focus
`layer_noblelist/List` — the nobles list screen, the screen the
harness itself opens with `n` in `appoint_noble`, whose designed
exit is Escape. Closing it without choosing commits nothing: an
appointment only commits on the chooser Return, and when the
focus reads the list (topmost screen) no chooser is open, so
dismissing the list selects nobody. It is not a scripted
conversation (no dipscript), so nothing re-creates it once
dismissed; underneath it is the map view. The allowlist key is the
full observed focus string, not the `layer_noblelist` prefix: no
other `layer_noblelist` sub-focus has been observed live, and an
unobserved sub-focus (e.g. the unit chooser, whose focus string is
unknown) stays unknown/refused by default — the safety rule
forbids guessing.

**The appoint-flow hardening (same track).** `appoint_noble` now
probes the focus twice inside the key sequence: after `n` it
verifies the nobles screen actually opened (focus starting with
`layer_noblelist`) before sending any navigation key, refusing
loudly when it did not — the 4082 shape, keys into a textviewer —
and after the chooser Return it probes before the trailing Escape
and skips the Escape when already on the map view. A failed probe
refuses rather than guessing. The `ensure_map_view` guards are
unchanged and remain the backstop. The stockpile flows
(`create_stockpile`, `remove_stockpile`) share the blind-trailing-
Escape pattern; they are out of scope for this track and are
noted as a follow-up in
`docs/integrations/INTEGRATION-vg57-option-modal.md`.

**Live-proof bar (UNVERIFIED — the coordinator's call).** With the
daemon running against the scratch fort: (a) a blocking `option`
focus is dismissed by the daemon and the loop resumes (the
coordinator has already dismissed `option` live by hand, so this
bar is the daemon doing it on its own); (b) a blocking
`layer_noblelist/List` focus is dismissed by the daemon and the
loop resumes — no live dismiss of this exact screen exists yet;
(c) an appoint attempt no longer strands the game on either
screen. Until that runs, VG-57 stays OPEN and this section stays
marked UNVERIFIED for the nobles list.

## The in-dwarfmode announcement popup (LP-17 — implemented, proven live 2026-12-04; capture-text identity still open)

Proven live 2026-12-04 08:45 PT (S2): a mood-claim announcement
blocked the VG-46 Space retry as fresh, the LP-17 path captured
it from reports and dismissed it with 1 Enter
(`dialog_dismissed` "announcement popup -> dwarfmode/Default
(attempts=1)"). What is still open is the section's question
below — whether the captured reports text IS the popup's text —
and, since probe6 (see the box section), whether that
dismissal's Enter did anything at all: a non-BOX announcement
fired through the game's own announcement path creates no
popups-vector entry and does not refuse unpause, so the 08:45
refusal's cause is unexplained (a no-op Enter on a merely
paused game is possible; the game's own event path may also
differ from `showAutoAnnouncement`).

Found live 2026-11-29: a world-event announcement popup froze
the fort for ~1.5 h. The popup text was "The hamlet of
Metfevries, a half day's travel to the northeast, has been
conquered and now looks to your thriving economy for its future
prosperity. Press Enter to close window." While it is up the game
is force-paused and SetPauseState(False) cannot stick (70
`daemon_error` "pause flag did not stick" events). The daemon
could not see it: the focus reads `dwarfmode/Default` with the
popup up — it is drawn inside dwarfmode, not a viewscreen — so
the focus check passes and `advance` has nothing to dismiss. The
coordinator cleared it live with one Enter via RFR
PassKeyboardEvent (sym 13); after dismissal the unpause stuck
and the game resumed at ~3000 ticks/min.

**This popup is not a viewscreen, so none of the machinery above
applies to it.** `dfhack.screen.dismiss` has no screen to
dismiss. (The "no DFHack API exposes the in-dwarfmode
announcement window" claim below is superseded for BOX
announcements — see the box section: `world.status.popups` IS
the window data for them. Whether the force-pause popup is also
in the vector is still open.) It is handled by its own module,
`announcement_popup.py` (full design + daemon wiring in
`docs/integrations/INTEGRATION-lp17-announcement-popup.md`):

- **Detection:** a stuck-unpause counter — 3 consecutive ticks
  where the daemon wanted unpaused but the pause flag read True.
  A deliberate pause never produces one (only a REQUESTED
  unpause that was REFUSED counts); 3 is past the known reload
  flake, which fails at most twice in a row.
- **Capture:** the newest announcement from
  `df.global.world.status.announcements` (the existing
  `reports.lua`) — exact DFHack text, no OCR (no tesseract on
  the VM, and an OCR guess would hand the LLM garbled text as
  fact).
- **Standing rule (Mikey, 2026-11-29, non-negotiable):
  capture-then-dismiss.** The text is journalled as
  `world_announcement` (verbatim, + tick + in-game date +
  source) and published to the event bus as a `report` event —
  the same path other announcements take to the LLM and the
  diary — BEFORE any Enter is sent. `resolve_popup` enforces
  the order structurally: if recording raises, no Enter is
  sent. **No event data is ever silently discarded.** A
  dismissal that drops the text is a bug, not a fix.
- **Dismissal:** Enter via RFR PassKeyboardEvent (sym 13) — the
  popup's own close key, PROVEN live 2026-11-29. A narrow,
  Mikey-directed exception to the no-keystrokes rule: Enter only,
  only for this popup, only after the text is recorded, capped
  at 3 attempts. After dismissal the module verifies the focus
  is still `dwarfmode/Default` and the pause flag now sticks
  False (raw RFR calls, no Space fallback). A failed dismissal
  is a loud, named `dialog_blocked` failure, never a silent
  retry loop.
- **Diary feed:** `day_events._KEEP_SUBSTRINGS` gained
  `"conquered"` — without it the feed drops the Metfevries text
  as unrecognised noise and the diary never sees the conquest.

**Open question (UNVERIFIED):** it is unproven that the popup's
text is the newest entry in `world.status.announcements` while
the popup is up. The live-proof bar in the INTEGRATION doc
checks exactly this; if a live popup's text is not there, the
capture route is wrong and must be revisited — do not dismiss on
a stale capture.

Unlike an ordinary dialog dismissal (machinery the model is
told nothing about — see Model presentation below), a captured
announcement DOES reach the model: it is a world event, and it
arrives as a `report` event plus the snapshot's existing
Announcements line, like any other announcement.

## The announcement BOX (artifact box — implemented, proven on scratch 2026-12-04; live proof owed)

Found live 2026-12-04 (S2 Mörulethad, year 335): an
artifact-creation announcement box sat up ~2 h while the daemon
ticked happily underneath it — decisions kept landing, no
`dialog_dismissed` / `dialog_gate_decision` / `vg46_guard` row,
nothing in the journal at all about the box. The box was Kib
Rakustzim's artifact: "Kib Rakustzim, Carpenter has created
Kánakir Litast Tathtat, a almond wood hatch cover! He claims it
as an heirloom in the name of the family ancestor Mistûm
Worshiphalls." Mikey saw the modal on his screen and pressed
Enter himself; the daemon never saw it.

**This is a third modal shape — not the dialog gate's
viewscreen, and not the LP-17 force-pause popup.** An
announcement whose `announcements.txt` entry carries BOX
(`MADE_ARTIFACT`, `NAMED_ARTIFACT`) is shown in a box over
dwarfmode with "Press Enter to close window", and it pauses the
game — but it is NOT a force-pause: the pause is an ordinary
pause flag, so `SetPauseState(False)` STICKS while the box is up
and the clock runs on behind it (~100 ticks/s on scratch with
the box up). The focus stays `dwarfmode/Default`. Both existing
detectors are blind to it: the dialog gate only engages
non-dwarfmode foci, and the LP-17 stuck-unpause counter only
counts REFUSED unpauses — a box never refuses one. The game runs
on behind the box indefinitely; only a human watching the screen
can see it.

**The signal is `df.global.world.status.popups`** — one entry
per queued box, in display order, each carrying the FULL text in
one entry (the reports list splits the same announcement into
line fragments, so the popups vector — not reports — is the box
capture source). One Enter advances the queue by one box; the
vector drains to empty, which is the "box gone" signal. Proven
on scratch 2026-12-04 by firing the game's own announcement
path (`dfhack.gui.showAutoAnnouncement(MADE_ARTIFACT, ...)`):
focus `dwarfmode/Default`, pause flag set but unpause sticks,
clock advancing with the box up, popups vector count 1 with the
full text, 1 Enter -> 0 popups, game running again. A screenshot
of the scratch display confirmed the box visually; the live
display reads black via `import`, so the fix and its
verification rest on the DFHack reads (focus / pause-flag /
reports / popups), not pixels.

Handled in `announcement_popup.py` (`resolve_box_popup`,
`BoxPopupDetector`, `read_popups.lua`), wired into the daemon as
`Daemon._check_box_popup`, checked once per planner tick on a
playable screen (focus `dwarfmode/Default`), before the full
collect:

- **Capture-then-dismiss (same standing rule):** the head's full
  text is journalled as `world_announcement` ("world
  announcement (box popup, tick ..., source dfhack-popups):
  ...") and published to the event bus as a `report` event
  (dedup `boxpopup:<text>`) BEFORE any Enter is sent. If
  recording raises, no Enter is sent. A head that appears after
  an Enter (the queue advanced) is recorded before ITS Enter the
  same way.
- **Dismissal:** Enter via RFR PassKeyboardEvent (sym 13), one
  per box, capped at 3 attempts per call, with a per-text budget
  of 3 failed Enters in `BoxPopupDetector` — past it the box is
  stuck beyond Enter and a human decides, never a silent retry
  loop. After the queue drains the module verifies the focus is
  still `dwarfmode/Default` and the unpause sticks (re-paused
  afterwards).
- **A stuck box never skips the tick:** the box never blocks the
  clock or the daemon's actions, so a failed resolve journals
  `dialog_blocked` (deduped by popup key) and the tick CONTINUES
  — unlike the dialog gate, which returns/skips the tick.
- **Kill-switch (`dialog_advance=false`):** the text is captured
  (journal `dialog_text_captured`, once per box) and the box is
  deliberately held — no Enter is sent on that path, ever.
- **VG-46 is untouched:** the box path sends Enter only, never
  Space. (Note: the VG-46 fresh-announcement route into LP-17
  may Enter a box as a side effect with fragment capture; the
  full-text capture then happens on the next tick if the box is
  still up.)

**Non-BOX announcements do NOT land in the vector (probe6,
2026-12-04):** `showAutoAnnouncement(MOOD_BUILDING_CLAIMED)`
puts the text in reports only — popups empty, no box visible on
the screenshot (just the ticker line), unpause sticks, clock
advancing. So the box check correctly ignores non-BOX
announcements, and the LP-17 tick-end path stays the handler for
the force-pause shape. The two paths cannot double-fire: LP-17
only runs when the tick-end unpause is REFUSED, and a dismissed
box lets the unpause stick. Open question (UNVERIFIED): whether
the force-pause popup itself is also in `status.popups`, and
what refused the unpause at the live 08:45 mood claim (see the
LP-17 header) — probe6 rules out the announcement path as the
cause, so it may have been a transient or a no-op Enter.

**Live proof owed:** the next real BOX announcement on S2
dismissed by the daemon with no human keypress — journal
`world_announcement` (box popup) BEFORE `dialog_dismissed`,
popups empty, game running, decisions landing again. Do not
manufacture a mood on S2. Scratch proof (this track): two forced
MADE_ARTIFACT boxes on the scratch fort, daemon running worktree
code — journal rows 21/22 `world_announcement` (box popup, tick
121419, source dfhack-popups, both full texts) then row 23
`dialog_dismissed` (attempts=2), popups empty, decisions landing
again at tick 124457, zero `vg46_guard` rows.

## What did NOT work (recorded so it is not retried)

- **Keystrokes** (`xdotool`, `gui.simulateInput`, RFR
  `PassKeyboardEvent`) for game actions: rejected by Mikey. The
  pause-state Space fallback is the only keypress precedent and it
  is for pause state only.
- **`force` via RPC `run_command`**: `force Diplomat` / `force
  Caravan` returned empty (no error) but inserted no timed event.
  Inserting the event directly in Lua
  (`df.timed_event:new()`, set type/season/season_ticks/entity,
  `df.global.timed_events:insert`) works and the event fires.
- **Creating a meeting viewscreen directly**: `df.meeting` is not
  exposed in the Lua API, so a meeting object cannot be constructed
  from scratch; a real meeting needs a real liaison.
- **Two RPC clients**: the daemon owns the one RPC connection. A
  second direct `DFHackClient` alongside the running daemon made DF
  crash within ~10 s of unpaused running (three "Resetting textures
  / Aborted" deaths). With the daemon stopped and a single client,
  DF ran stably for 150+ windows. Live dialog work uses one client
  at a time.

## Model presentation

This section is required by the 2026-11-27 presentation constraint
(GOAL.md, coordinator log 2026-11-27 ~17:47 PT): every new system
must state how its information reaches the model, what it costs,
and what it deliberately does not push. The snapshot stays an
index: counts, exceptions, and diffs only, about 4,700 tokens
typical, never a replacement for full state. Budgets hold (target
30K, warning 60K, compaction 100K, hard cap 140K on a 200K
window), enforced by the assembler's token accountant with its
cut order. No system bolts its own dump onto the snapshot.

### Snapshot: a blocking dialog is a failure, not a section

Dialogs reach the model as failure feedback, never as a snapshot
section. When a dialog blocks the game, the harness names the
modal and returns it as a failure (the advance check, §The
advance check): the model is told what is blocking, in plain
words, and the run does not proceed past it. When a dialog is
dismissed programmatically (the proven route, §The programmatic
route), the model is told nothing: the dismissal is harness
machinery, not game state. The meeting screen is the exception
with a rule of its own: once trade exists, a liaison meeting is
surfaced to the agent instead of auto-ended (§The meeting
screen), because a fort with a depot can use the trade
agreement. Until trade exists, the meeting is ended by the
dipscript jump, because it freezes the clock and there is
nothing to gain from it.

**Token cost.** At 7 dwarves and at 50 dwarves alike, the dialog
layer costs 0 tokens in the snapshot: there is no dialog section
to render. A blocking dialog costs one failure-feedback line
when it happens, and nothing when it does not. The cost does not
grow with population, because dialogs do not multiply with
dwarves.

### Query route: POST /v1/control/advance (live)

POST /v1/control/advance dismisses a dismissable screen through
`dfhack.screen.dismiss`, wired into the daemon and the M1 driver
clock-advance. The route returns whether the advance worked and,
when it did not, what blocks it (`blocked_by`). The model never
calls this route directly: the daemon owns the advance check.
The route exists for the driver and the operator, not for the
playing model.

### Briefing: none from this layer

Dialogs do not brief. A game-committing modal (the trade screen
is the proven case) is named and returned as a failure, never
chosen for the player. A briefing is for something the model
needs to understand right now; a modal is something the model
must not decide, and the harness says so in one line.

### Opportunities: none from this layer

Dialogs are not opportunities. A dismissable screen is
machinery; a blocking screen is a failure. Neither is a fact
about the fort the model can act on.

### What the system deliberately does NOT push, and why

- **The dialog contents.** The model never sees a dialog's
  text, options, or buttons. It sees the failure line naming
  what blocks. Showing the options would invite the model to
  choose on a screen the harness refuses to choose on. The one
  exception is the LP-17 announcement popup: its text IS a world
  event, so the captured text reaches the model as a `report`
  event plus the snapshot's Announcements line — the popup is
  recorded, then dismissed, never silently dropped (see §The
  in-dwarfmode announcement popup (LP-17)).
- **Keystrokes.** The harness never pushes a keystroke to the
  model, and the model never sends one. The programmatic route
  (DFHack Lua screen dismissal) is the only dismissal — with one
  narrow, Mikey-directed exception: the LP-17 announcement popup
  has no viewscreen and no Lua dismissal route, so its own close
  key, Enter, is the dismissal there (see §The in-dwarfmode
  announcement popup (LP-17)). Key press is otherwise the
  absolute last resort, only after all programmatic routes
  genuinely fail, and it is never presented as a normal option.
- **The allowlist.** The safety rules and allowlist (§Safety
  rules / allowlist) are harness policy. The model sees the
  outcome (dismissed, or blocked with a reason), never the
  list.
