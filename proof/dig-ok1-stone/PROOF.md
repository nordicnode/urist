# PROOF — dig-ok1-stone (COMPLETE, 2026-12-08)

Track branch: `track/dig-ok1-stone`, rebased onto `origin/main`
`eb8a50f` (code changes made on `6485fc7`, suite re-run
after the final rebase). Worktree:
`/home/hatch/workspace/df-agent-harness-worktrees/dig-ok1-stone`.
Scratch: `/home/hatch/workspace/df-agent-harness/scratch/dig-ok1-stone`
(display `:122`, RPC `5020`, HTTP `8805`). Save: S2
`gen2-region7-00332-0-00334-07-15` copied from the ghost track's
scratch copy, never the live fort. Mikey's machine untouched, no
deploy, no FreeInference key. Other tracks' scratch DFs on the VM
were identified by cwd and never touched.

**Verdict: the (92,96,64) ok=1 / stone-0 was never a false ok.**
Every stage of the deep sequence was run live this session with
item-level stone accounting. Stair carves yield no boulder — down
*or* up — and only the deep room yields stone. The real defects
were two side findings, both proven live and fixed: the HTTP
tuple-key serialization crash, and `deep_xy` resetting on daemon
restart (the mechanism that carved ten soil-floor down-stairs
into the S2 room floor).

## Leg 1 — up-stair stone accounting (was OPEN, now explained)

Fresh scratch restore, baseline census (`stone_accounting.py`:
every BOULDER/ROUGH/BLOCKS item in IN_PLAY + `stocks.lua`
stone_units): stone 0; items = 1 in-building boulder + 2 blocks
at pos (-30000,-30000,-30000). (92,96,64) FLOOR, (92,96,63) WALL.

- Down-stair (92,96,64) direct `act(dig_to_completion)`: ok,
  2.9 s, job 6516, FLOOR → STAIR_DOWN, stone 0. (SoilStairD,
  mat=SOIL — the 2026-12-07 result, re-confirmed.)
- Up-stair (92,96,63): ok, 4.8 s, job 6517, WALL → STAIR_UP,
  stone 0. Tile reads `StoneStairU`, mat=STONE — a genuine
  stone carve. Census immediately after: **identical** (same 3
  items, no new boulder anywhere). Census again after 30 s
  unpaused: identical. No boulder spawned, no stocks lag, no
  uncounted ground item — **an up-stair carve yields nothing**,
  same as the down-stair. That closes the 2026-12-07 open item.

## Leg 2 — deep room (was NOT run, now run)

`derive_room_box` off (92,96,64) → box (89,93,63)-(91,99,63),
21 stone tiles. First `dig_to_completion` designated all 21 but
timed out at 60 s with no Dig job: the liaison topicmeeting had
frozen the clock again (focus `topicmeeting`). Meeting resolved
via `dialogs.resolve_topicmeeting` + dismiss of the farewell
textviewer; designations then dug out 21 → 6 → 0 and **stone
0 → 3**: three new boulders on the ground in the room
(id 23110 at (89,95,63), 23113 at (91,98,63), 23114 at
(89,98,63)), `stone_units=3, stone_stacks=3`. A repeat room
call returned ok "already dug". The full deep sequence
(down → up → room) yields stone; the first two stages alone
cannot. Decision 1504's ok=1/stone-0 is stage 1 of 3 working
as designed.

Note: an earlier scratch DF in this session was lost when
`dismiss_current` was called with focus already
`dwarfmode/Default` (dismissed dwarfmode itself, DF exited).
Restarted from a fresh save restore; `resolve_meeting.py` now
refuses to dismiss dwarfmode. No other impact.

## Leg 3 — HTTP tuple-key crash (proven live, fixed, re-proven)

Before fix, HTTP `dig_to_completion` down-stair (92,96,64) on
the scratch daemon: 86 s, client got `RPC_ERROR` "handler
failed at the transport"; daemon log 2026-12-08T20:29:15
`TypeError: keys must be str, int, float, bool or None, not
tuple` in `server/helpers.py` `_json` — the exact 2026-12-07
crash, on current main. (That call's claim watch had timed out
under the meeting freeze; every terminal path embeds the verify
dict, so all of them crashed.)

Fix (`digging.verify_dig`): `result["shapes"]` keys are now
`"x,y,z"` strings, not `(x, y, z)` tuples. The only consumer
(`actions._dig_flip_pending`) reads `.values()`. Regression
test `test_stair_shapes_are_json_serializable` pins the string
keys + full json round-trip; the two `test_actions.py` flip
fixtures updated to the live shape.

After fix, daemon restarted on the new code, HTTP up-stair
(93,93,63): **ok=true in 6 s over HTTP**, response carries
`"verify": {..., "shapes": {"93,93,63": "STAIR_UP"}}`. No
RPC_ERROR.

## Leg 4 — deep_xy restart hypothesis (proven live, fixed, re-proven)

- Baseline daemon snapshot (fresh save): "Dig (deep):
  down-stair at (92,96)".
- After legs 1–2 (column (92,96) complete, room dug, stone 3)
  and a daemon restart, snapshot read: "Dig (deep): down-stair
  at **(93,93)**" — a brand-new soil-floor column, stage reset
  to deep_stairs, exactly the hypothesized mechanism:
  `deep_xy` is memory-only, re-derivation picked the nearest
  "floor" and skipped every dug "passage" column.
- Live room map at that point (z64/z63 classes) showed the
  churn debris: passage/stone columns at (93,95), (94,96),
  (93,94), (93,96), (94,93) — down-stairs dug, up-stairs never
  carved — beside completed columns and fresh floors.

Fix (`stone_dig.deep_column_tile`): resume before starting
over. Nearest-first within tiers: (1) passage with solid tile
below (deep_upstairs), (2) passage with open tile below and
solid neighbours below (deep_room, room unstarted), (3) floor
(fresh column). A completed column (open neighbours below) is
never re-picked, so a later stone shortage still digs a new
column instead of deriving an exhausted site. Three new tests
pin the tiers, grounded in the live room map above.

Live re-proof: daemon restarted on the fixed code against the
same fort; snapshot read "Dig (deep): **up-stair at (93,95)**
one level below the deep room" — the nearest unfinished
column, stage deep_upstairs, exactly as predicted from the
room map. No new soil down-stair.

## Offline verification

- Full offline suite, exact AGENTS.md invocation
  (`--ignore-glob='tests/*_live.py'` + the six named live
  classes deselected), after rebase onto `origin/main`
  `eb8a50f`: **7669 passed, 2 skipped, 13 deselected, 1708 subtests** (304 s; 7647 on the pre-rebase base).
- Ruff clean on `src/ tests/ proof/dig-ok1-stone/`.
- New tests: 1 in `test_digging.py` (json-serializable
  shapes), 3 in `test_lp13_stone_dig.py` (resume tiers).
  Malformed-input coverage: `deep_column_tile` malformed table
  already existed and still passes; the new tiers only read
  classes through the same fail-closed `_cls` wrapper
  (unreadable → None → tier skipped).

## Teardown

Stack recorded at startup and re-recorded on each daemon/DF
restart (`scratch/dig-ok1-stone/stack.json`; final: daemon
33228, DF 23159, Xvfb 20849, display :122, RPC 5020, HTTP
8805). Teardown at end of session:

```
teardown_scratch: daemon pid 33228: SIGTERM, exited gracefully
teardown_scratch: df pid 23159: SIGKILLed
teardown_scratch: xvfb pid 20849: SIGTERM, exited
teardown_scratch: stack 'dig-ok1-stone' is DOWN (all pids gone, ports free)
```

rc=0. (Two earlier `dfh.py stop` calls hung past 60 s and the
daemon exited on its own shortly after — same slow-stop shape
as 2026-12-07; no bare pkill was ever used, kills by recorded
PID / teardown script only.)

## Files (this worktree, `proof/dig-ok1-stone/`)

- `PROOF.md` (this file), `SELF-REVIEW.md`
- `start_scratch.py` — scratch DF launcher (now :122 / RPC 5020)
- `probe.py` — snapshot / dig / journal client (HTTP 8805)
- `ground_truth.py` — direct-RPC miners / picks / column probes
- `direct_dig.py` — direct `act()` dig probe (down / up / room)
- `stone_accounting.py` — new: BOULDER/ROUGH/BLOCKS census +
  stocks stone + tile shapes, labelled snapshots
- `resolve_meeting.py` — new: topicmeeting resolution via the
  harness route, refuses to dismiss dwarfmode

Code changes: `src/dfagent_harness/digging.py` (shapes keys),
`src/dfagent_harness/stone_dig.py` (deep column resume tiers),
tests in `tests/test_digging.py`, `tests/test_lp13_stone_dig.py`,
`tests/test_actions.py` (fixtures).
