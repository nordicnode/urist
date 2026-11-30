# VG-14 — Ghost exclusion in the collect

Branch `vg14-ghost-exclusion`, from origin/main `96232cd`
(LP-23 diagnosis merge). Offline track: no daemon, no live game,
no RPC, no scenario gens, no live tests. Do not push — the
coordinator gates the commit alone, live-proves after merge, and
pushes.

## Why

LP-23 proved the fort's "21 citizens" were 19 ghosts + Logem
(unit 5073, the sole LIVING citizen, insane) + Atîs (ghost baby).
True living population: 1. The planner's survival decisions were
aimed at a fort of ghosts — it queued gather jobs for a dwarf who
will not eat — and the fort fell a ninth time at tick 219020
(Logem died 219017; game-over by extinction).

Mechanism: the LP-21 fix's `isCitizen(u, true)` counts ghosts.
The `units.lua` comment claiming "a ghost is not a citizen
(isCitizen is false for the dead)" was true for the bare call and
FALSE for the `true` call (pre-fix collect: 0 citizens; post-fix:
21, and the 20 non-Logem entries all have death rows). Most
likely cause: ghosts retain a non-None mood field, so the
sane-only check excludes them and `include_insane=true` lets them
back in.

## The ghost predicate — verified, not guessed

`dfhack.units.isGhost(unit)` exists in the vendored DFHack
0.47.05-r8: the Lua API doc
(`third_party/df_47_05/hack/docs/docs/dev/Lua API.txt`) says "The
unit is a ghost"; `isDead` is "isKilled or isGhost"; `isCitizen`
"wraps the same checks the game uses to decide game-over by
extinction". The symbol `_ZN6DFHack5Units7isGhostEPN2df4unitE` is
present in `hack/libdfhack.so`. This is the predicate used
throughout. Live proof that it returns true for the 20 LP-23
ghosts is still owed — see the live-proof bar.

## What changed

### 1. Ghost exclusion in the collect (P0)

- `src/dfagent_harness/lua/units.lua` — ghosts are partitioned
  into their own `ghosts` / `ghost_count` list with `isGhost`,
  checked BEFORE `isCitizen(u, true)`; `is_host` hoisted to the
  loop top so a hostile unit lands in hostiles only, never twice;
  the citizen block now requires `not is_host` too (a hostile
  ghost cannot fall through into citizens); the neither-branch
  re-checks `isGhost` so a ghost cannot land in visitors;
  reconciliation now sums `#citizens + #ghosts + #hostiles +
  #wildlife + #visitors + #livestock`. The refuted "a ghost is
  not a citizen" comment is replaced with the LP-23 correction.
  `isCitizen(u, true)` call count unchanged (2) — the LP-21 pin
  still holds.
- `src/dfagent_harness/lua/units_lite.lua` — same partition
  (ghost records carry `profession` inline, since its `compact()`
  has none, so the slab route can name them).
- `src/dfagent_harness/lua/status.lua` — `population.ghosts`
  added; `population.citizens` is the LIVING count.
- `src/dfagent_harness/lua/probe_fort_loaded.lua` — `n_ghost`
  counted separately; `ok = n_cit > 0 and wagon >= 1` now
  living-gated: a fort of only ghosts does NOT pass gate 2.
- `src/dfagent_harness/assembler.py` — `_status` reports "N
  living citizens, M ghosts" when ghosts exist (byte-identical
  format when none); the total fallback sums ghosts in; new
  `_ghost_line()` (count + up to 20 names + "and N more");
  `_units` names ghosts and handles ghosts-only ("Units: no
  living citizens. Ghosts (20): …"); `_units_compact` includes
  ghosts when present.
- `src/dfagent_harness/slab.py` — `find_ghosts` reads the
  structural `units.ghosts` list FIRST; the profession scan
  stays only as the fallback for pre-VG-14 states. (The scan
  alone was probed live 2026-11-29 and CANNOT work: the "Ghostly "
  prefix exists only in announcement text.)
- `src/dfagent_harness/survival.py` — `survival_attention_items`
  emits "Only 1 living citizen left" as a P0 item FIRST (kind
  `last_living_citizen`, priority 1), so it survives the
  snapshot's 8-item attention cap even with 20 ghost items
  behind it. Names the dwarf, flags insane ("will not eat or
  drink"), gives the ghost count. Malformed summary → no item,
  never a raise.
- `src/dfagent_harness/briefings.py` — new `last_living_citizen`
  briefing (what / matters / options / cost). `wiki.py` maps it
  to "ghost slab memorial engrave".
- `/v1/status` population and `is_fort_loaded` needed no code
  change: they read `len(citizen_list)` / the status population,
  so the Lua fix flows through automatically.
- Docs: `docs/OBSERVE.md` (population + units rows), and
  `docs/LP13_FORT_SURVIVAL.md` — the D1 entry ("no Lua change
  fixes it", 2026-11-29) is marked SUPERSEDED by VG-14: the
  profession-prefix route stays impossible, the `isGhost` route
  is the new path, live proof owed.

### 2. Planner survival rules key on living citizens (P0)

- `src/dfagent_harness/planner.py` — new **rule 1d2** ("last
  dwarf insane", priority-1 `log`, goal
  `survival:last-dwarf-insane`): fires only when exactly 1
  living citizen and he is mood-insane. Names the dwarf, his
  mood, and the ghost count. If `next_slab_step` returns a step
  → "the slab route is the lever" (rule 4a queues it this tick);
  elif a ConstructSlab/EngraveSlab job is already queued → "the
  route is in progress"; else → "no slab route: <reason> — the
  fort is lost" (no ghost known / stone < 1 / no workshop site /
  engraved slab but no place site / blocked). Rule 1d2 REPLACES
  rule 1d for this state and gates rules 2 (drink critical +
  warn + second-still), 2b (food critical + warn), and 2b2
  (trend actions): no survival rule queues food or drink for a
  dwarf who will not eat or drink. `decide()` rebinds the
  effective ghost name from the state's own ghosts list when the
  caller passes none, so 1d2 and rule 4a never disagree about
  whether a ghost is known. `_summary` carries `ghosts` /
  `ghost_count` (non-list reads as []).
- This supersedes LP-21's "stands for the next migrant wave"
  rationale for the sole-insane-citizen state: the live 07-03
  replay proved the gather jobs complete as the fort dies,
  useless to an insane dwarf, and no migrant wave came. The
  LP-21 tests for that state are updated accordingly (see
  Tests); the other LP-21 behaviours are unchanged (a breaking
  sole citizen still gathers, two unable citizens still gather,
  an empty fort stays silent).

### 3. Capture the fall textviewer text (LP-17 dialog advance)

- New `src/dfagent_harness/lua/read_textviewer.lua` — reads the
  current textviewer: `title`, `page_filename`, and the page
  text from `src_text[].value` (df2utf-decoded); flags
  `static_page` when the filename starts
  `data/announcement/`.
- `src/dfagent_harness/dialogs.py` — new `read_textviewer`
  (validates/normalizes the Lua result; non-dict → ok False)
  and `journal_detail` (dismiss line + captured title/page/text,
  truncated at 2000 chars). `dismiss_current` captures via
  `read_textviewer` BEFORE dismissing when the focus starts with
  "textviewer" and attaches the capture as `audit["textviewer"]`;
  a capture failure never blocks the dismiss. Both journal call
  sites (`daemon.py`, `server/routes_events.py`) now log via
  `journal_detail` — this also removes the duplicated dismiss
  format string that lived in both places.
- The LP-23 correction is baked in: the fall page is a STATIC
  generic extinction page (`data/announcement/end3`, title
  "  Withered  "), not a personalized epitaph, and its text
  cannot name a cause of death — the journal line labels it as
  such and never claims otherwise. The killing blow
  (thirst/starvation vs ghost-battering wounds) stays open; the
  deliberate replay experiment is a separate coordinator call.

## Tests

- New `tests/test_vg14_ghost_exclusion.py` (43 tests, 6
  subtests): Lua collect pins (isGhost call counts 2/2/1/1,
  isCitizen counts unchanged, ghost-before-citizen order,
  ghosts list + reconciliation, status/probe ghosts fields,
  refuted comment gone); `find_ghosts` (structural-first,
  structural-wins-over-scan, profession fallback, empty,
  malformed); snapshot (population "1 living citizens / 20
  ghosts", no-ghosts byte-identical, Units ghost names,
  ghosts-only, `_ghost_line` malformed/cap, `state_summary`
  living/ghost counts + malformed); gate 2 (population 0 fails,
  1 passes, malformed fails); planner last-dwarf (accept-lost,
  slab-is-lever with stone 1 + ghost name, ghost-name-from-state
  rebind, slab-in-progress, two-living control, sane-sole
  control, malformed ghosts); attention (P0 first, 21 items,
  sane variant, two/zero living, malformed summary, briefing
  exists); dialogs (fake client; `read_textviewer` normalize +
  malformed; `dismiss_current` capture-before-dismiss ordering,
  no-capture off textviewer, capture failure doesn't block;
  `journal_detail` carries capture / plain / truncation).
  Regression tests fail without the fix by construction: a
  collect fixture with ghost units lists 0 living citizens for
  them; a snapshot fixture with 1 living + N ghosts reports
  them separately; gate 2 fails on ghosts-only.
- Updated (intentional behaviour change):
  `tests/test_lp21_diagnosis.py` (insane sole citizen now
  expects `survival:last-dwarf-insane`, no gather/queue_job),
  `tests/test_lp21_fix.py` (same four tests renamed/updated),
  `tests/test_attention.py` (7 arrival/threat/loop tests now
  pass a 2-citizen fixture so their assertions stay about their
  subject).

## Gate

- Offline suite (exact AGENTS.md invocation, main repo's
  `.venv`, cwd=worktree):
  `.venv/bin/python -m pytest tests/ -q
  --ignore-glob='tests/*_live.py' -k "not TestBriefingsLive and
  not TestCatalogLive and not TestDiagnoseLive and not
  TestSitesLive and not TestTasksLive and not TestWikiLive"`
  — **2691 passed, 2 skipped, 13 deselected, 339 subtests
  passed in 132.94s** on the final tree (run twice: once before
  and once after the self-review hardening edits below — same
  numbers both times).
- `ruff check src tests` — **All checks passed** (repo-wide).
  `ruff format --check` is NOT part of the gate: `ruff.toml`
  selects only F rules and the CI lint job runs `ruff check`
  and nothing more — untouched files fail `format --check` too.

### Pre-push self-review gate (Mikey 2026-11-27, standing)

Re-read the full diff as critic. Findings (2, both fixed
before commit):

1. **Hostile-ghost fall-through (units.lua, units_lite.lua).**
   The citizen branch was `elseif isCitizen(u, true)` after
   `if isGhost(u) and not is_host` — a ghost that is also
   opposed to life would skip the ghost branch and could land
   in citizens if `isCitizen` is true for it. Practically
   unreachable (a fort ghost is never opposed to life), but the
   partition should be airtight. Fixed: citizen branch now
   `elseif not is_host and isCitizen(u, true)`. The static pin
   test was updated to the new line shape; call counts
   unchanged.
2. **`journal_detail` took title/page unvalidated.** `title =
   tv.get("title") or "?"` would print a non-str value raw if a
   caller passed an unnormalized audit. Fixed: both fields are
   str-checked, else "?". (`read_textviewer` already normalizes;
   this hardens the direct-call path.)

Checked and clean: every function taking untrusted input
validates types (Lua JSON consumers, `find_ghosts`,
`_summary`, `survival_attention_items`, `read_textviewer`,
`journal_detail`, `_ghost_line` — all with malformed-input
tests); every error path ends the right thing (capture failure
never blocks dismiss; malformed summary → no attention item,
never a dead section; malformed ghosts → [] / no line); no
duplicated blocks (the two journal format strings are now one
helper); no stale comments/docs (refuted units.lua comment
replaced, LP-13 D1 superseded, OBSERVE/DIALOGS/LP13 updated,
LP-21 test docstrings updated); every new path has an OFFLINE
test (`read_textviewer` + `journal_detail` + `dismiss_current`
capture, the new attention kind + briefing, the 1d2 branch,
gate 2 on ghosts-only). No push on this track — gate logged
here, not in the coordinator log.

## How to verify (offline)

- `.venv/bin/python -m pytest tests/test_vg14_ghost_exclusion.py tests/test_lp21_fix.py tests/test_lp21_diagnosis.py tests/test_attention.py tests/test_lp13_survival.py tests/test_dialogs.py -q` — 149 passed.
- Full suite + `ruff check src tests` as under Gate.

## Live-proof bar (coordinator, after merge, on the 04-22-restored fort)

1. Snapshot shows living citizens = 1 (Logem) and ghosts = 20,
   named (Rakust, Olon, Lòr, Zulban, Mestthos, Ral, Cog,
   Moldath, Amost, Bomrek, Kogan, Dastot, Solon, Catten, Olon,
   Avuz, Mûthkat, Shorast, Atîs, Kikrost).
2. `/v1/status` population reads the LIVING count (1).
3. Gate 2 passes on living > 0; a ghosts-only fort would fail
   it (offline-proved; live ghosts-only is not expected to
   occur).
4. Planner's survival branch fires the "last dwarf insane"
   path (slab-or-accept-lost) instead of ghost-aimed gather
   jobs; if stone is still 0 and no slab is queued, the log
   says the fort is lost, plainly.
5. `isGhost` live-proved: the 20 ghosts above appear in
   `units.ghosts` and NOT in `units.citizens` — this is the one
   step no offline test can do (the predicate is verified
   against the vendored r8 docs/symbols only).
6. Textviewer capture: on the next fall (or any textviewer
   dismiss), the journal's `dialog_dismissed` line carries
   title + page filename + text, with the static-page label
   when the page is `data/announcement/*`.

## Residual uncertainties / open questions

- **Dead-but-not-risen edge (unprobed offline).** Could
  `isCitizen(u, true)` count a dead non-ghost unit lingering in
  the active list (e.g. a corpse not yet risen, or a unit whose
  ghost_info is not yet set)? `isGhost` only catches risen
  ghosts. If such a unit exists, it would still inflate the
  citizen count. The LP-23 data shows all 20 non-Logem entries
  are ghosts, so this edge did not bite there — but it is
  unprobed, and worth one live check when the coordinator reads
  the restored fort's unit list.
- **Hostile-ghost ordering** is a judgment call, now airtight
  by construction (hostiles win over ghosts win over citizens);
  no live case is known.
- The kitchen/carpenter production rules still build for an
  insane sole dwarf (build_workshop, not a food/drink queue) —
  out of scope: 1d2 gates survival rules only, and a kitchen
  build is infrastructure, not a gather/brew/cook. Flagging in
  case the coordinator wants production gated too.
