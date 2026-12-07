# PROOF — ghost-slab-chain-stone-zero

Track branch: `track/ghost-slab-chain-stone-zero`, base `origin/main`
`d628c4b`. Worktree:
`/home/hatch/workspace/df-agent-harness-worktrees/ghost-slab-chain-stone-zero`.
Scratch: `/home/hatch/workspace/df-agent-harness/scratch/ghost-slab-chain-stone-zero`
(display `:112`, RPC `5015`, HTTP `8800`; DF pid `45523`, then
`55078` after the S2 re-load; Xvfb pid `45507`). Saves copied FROM
the main repo's save dir, never written to. Live daemon/fort
untouched throughout; Mikey's machine asleep.

## The hole (chain analysis)

`slab.next_slab_step` has three in-repo callers. One was fixed by
the merged ghost-slab-stone-zero (`b8da10a`); two kept the old
form — calling it with no `dig_plan` / `dig_ready`, so at stone 0
they returned `None` exactly as before the merge:

| caller | leg | before (old form) |
| --- | --- | --- |
| `planner.decide` rule 4a | decide chain | FIXED by `b8da10a` — control, see below |
| `planner.decide` rule 1d2 (last dwarf insane) | diagnosis text the model reads | logged "no slab route: stone 0u — no slab can be made and no mason's workshop built — the fort is lost" in the same tick rule 4a queued the slab dig (contradiction; the workshop claim is false when a mason's stands, and no dig unblock is named) |
| `assembler._slab_step_suggestion` (via `suggest()`, dying-insane + drink in stock) | model-facing suggestion | returned `None` at stone 0, so `suggest()` fell through to the proactive brew / farm-plot build — the exact wrong step the slab suggestion exists to prevent (live S2 decisions 1435-1441: the model brewed for a dwarf who will not drink) |

Checked, NOT holes:

- `affordances._slab` (mason present + stone 0) already returns
  BLOCKED with the materials-table unblock ("dig for stone first
  (the deep-stone dig …)"). It names the unblock; nothing to fix.
- In-flight `ConstructSlab` job + stone 0: `next_slab_step`
  returns `None`, but `decide()` still queues the generic §5
  `expansion:dig`, so stone arrives and the job can proceed — the
  fort digs, just not under the `slab:dig` name. No stall.
- `decide()` rule 4a itself: the offline probe (Athelunol
  fixture, mason present, stone 0, site on hand) returns the
  `slab:dig` `dig_to_completion` step — the merged fix holds.
  The live S2 probe below re-confirms it (`slab:dig` for Kivish
  Alåthudiz, tick 218906).

The offline leg probe is `proof/ghost-slab-chain-stone-zero/probe_chain.py`
(Athelunol fixture; legs A–D + B2). Before the fix it showed: A
`slab:dig` (control, fixed already); B `suggest()` → farm-plot
build; B2 (farm exists) → proactive `queue_job brew at Still
bldg_99`; C 1d2 gates-passing → "no slab route … no mason's
workshop built" in the same tick `slab:dig` queued; C2
gates-failing → same false text, no unblock named; D in-flight
job → generic `expansion:dig` (covered, see above). After the
fix: B/B2 suggest the concrete `dig_to_completion`
(`box=[97, 97, 175, 97, 97, 175] mode=down-stair`, the §5 plan
kwargs); with no site on hand the suggestion is the held
diagnosis naming the dig; C names the dig as the lever; C2 names
the dig and the true gate blocker.

## The fix

Following the merged precedent (pass the §5 dig plan + gates into
the remaining `next_slab_step` call sites, never re-derive):

1. **`stone_dig.dig_gate(summary, dig_site)` (new)** — the single
   definition of the stone-0 dig gates (able miner via
   `stress.dig_allowed` over the MINE holders, pick in play; a
   missing picks section is unknown, never a hold) plus the §5
   plan. Returns `{"plan", "ready", "allowed", "no_pick",
   "hold_reason"}`. `ready` is True exactly when the gates pass
   — even when no plan can be named, because the slab chain reads
   plan-None + ready-True as the held diagnosis (`slab:dig:held`),
   not silence (the merged shape; a `ready=False` there would
   have re-silenced the no-site case — caught by test, see
   SELF-REVIEW). Never raises; a malformed summary reads as the
   gates failing.
2. **`planner.decide`** — the gate block + plan computation are
   hoisted above rule 1d2 (pure move: they read only the summary
   and the `dig_site` param) and now come from `dig_gate`, so
   1d2, 4a and §5 share one gate. The 1d2 call passes
   `dig_plan`/`dig_ready`; its stone-0 text no longer claims "no
   mason's workshop built" — it names the dig and the gate
   holding it (`_dig_hold_reason`, or "no pick in play").
   Rule 4a's outcome is unchanged (same plan, same gates).
3. **`assembler._slab_step_suggestion` / `suggest()` /
   `assemble()`** — `dig_site` is threaded through
   (`assemble()` already had it in scope) and the step comes
   from `dig_gate`. At stone 0 with the gates passing the
   suggestion is the dig (or the held diagnosis with no site);
   with the gates failing it still returns `None` and the
   fall-through applies, as before (the §5 hold log names that
   blocker).
4. **`slab.py`** — docstring only: every in-repo caller now
   passes both dig args.

## Live evidence

### Fort 1 — S1, region2-00125-04-12-00129-07-03 (the 1d2 leg)

At load (snapshot, tick 204216, 129-07-03, paused): **1 living
citizen — Logem Uzolònul, Raving (insane)** — **11 ghosts**
(äs Oslanlumash Vathezoddom, Olon Medtobalod, Lòr Mebzuthkin,
Zulban Rithgemesh, Mestthos Zassezuk, Litast Aknûnònul, Bomrek
Bêngengkadol, Sazir Zozstukos Ralâthtîrdug, Dastot Thimshurushat,
Catten Tiristkol, Mûthkat Gatizdumat), **stone 0**, drink 25,
food 325, wood 83. **No mason's workshop.** The dig gates fail
live: Logem is the only citizen and at breaking point (stress
category 0), so no able miner exists.

Baseline worktree
`track/ghost-slab-chain-stone-zero-baseline` (at `42ab806` —
3 commits past this track's base, all proof-only/HANDOVER or
no-code-change merges; zero diff on the four slab-chain files),
daemon rule decider, state `state-baseline`, 3 ticks
(204216 / 204217 / 205870), 22 decisions:

- 1d2 row, ticks 204216 + 204217 (identical text):
  > "only 1 living citizen left: Logem Uzolònul is Raving —
  > insane, he will not eat or drink (cancels Eat: Went insane).
  > 11 ghost(s) haunt the fort; **no slab route: stone 0u — no
  > slab can be made and no mason's workshop built — the fort
  > is lost**; it falls when Logem Uzolònul dies."
  Zero `slab:*` rows; `expansion:dig:held` names the gate
  ("no miner able to dig — Logem Uzolònul at breaking point
  (stress category 0)").
- Snapshot (tick 205870, `baseline-snapshot.txt`):
  > "Suggested action: **gather the brewing materials first …
  > Only then run the brew task (POST /v1/tasks/brew)**"
  while Attention [P0] reads "Logem Uzolònul is dying of
  thirst (thirst 61853) — insane: he will not drink reliably
  even with drink in stock, so brewing will not save him."
  The fall-through, live.

Fixed daemon from this worktree, state `state-fixed`, same fort
continued, 2 ticks (207935 / 209687), 15 decisions:

- 1d2 row, tick 209687:
  > "only 1 living citizen left: Logem Uzolònul is Raving —
  > insane, he will not eat or drink (cancels Eat: Went insane).
  > 11 ghost(s) haunt the fort; **no slab route: stone 0u — no
  > slab can be made until the fort digs down for stone (no
  > miner able to dig — Logem Uzolònul at breaking point
  > (stress category 0); waiting on stress recovery or
  > migrants)** — the fort is lost; it falls when Logem
  > Uzolònul dies."
  The false workshop claim is gone; the dig and its true blocker
  are named. (The "no slab route" head stays: with the gates
  failing there is no slab step this tick — the §5 hold log names
  the same blocker.)
- Snapshot (tick 209687, `fixed-snapshot.txt`): the suggestion
  is UNCHANGED (gather + brew). That is the correct
  gates-failing outcome, confirmed live on both legs: with no
  able miner no dig can be claimed, so the suggestion still
  returns `None` and the fall-through applies. The dig-suggestion
  path itself is proved offline (below) — this fort cannot
  present it, because its only citizen is breaking.

### Fort 2 — S2, gen2-region7-00332-0-00334-07-15 (probe)

At load (tick 218906, 334-07-15, paused): **24 citizens**,
**1 ghost (Kivish Alåthudiz)**, **stone 0**, drink 171, food 47,
wood 515. No mason's workshop. Baseline daemon, state
`state-s2-baseline`, 1 tick (218906, 7 decisions, 346 s — the
collect is slow on this fort):

- Row 3: `slab:dig | dig_to_completion | dig down for stone
  (memorial for Kivish Alåthudiz)` — the merged rule-4a fix
  firing live on the S2 fort, mason-missing leg.
- Snapshot (`s2-baseline-snapshot.txt`): suggestion is the cook
  task (food short); no dying-dwarf attention item presents, so
  the suggest leg does not present on this fort either. The
  probe stopped there: a fixed-leg rerun (~6 min a tick) would
  only re-confirm rule 4a, whose outcome the hoist does not
  change.

### What is NOT proved live, stated plainly

- The **workshop-present + stone-0** variant: neither live fort
  has a mason's workshop, and neither can gain one in the probe
  window (Fort 1: no stone, no able miner — terminal; Fort 2:
  the chain would need the full dig → mason → stone-0 run, which
  the merged track already proved live for rule 4a). The
  workshop-present variant is pinned offline for both paths
  (`test_1d2_names_slab_dig_when_gates_pass`,
  `test_dying_dwarf_drink_insane_stone_zero_digs`).
- The **dig suggestion** (gates passing): proved offline only,
  for the same reason — no available save presents a dying
  insane dwarf with drink in stock AND an able miner AND stone
  0. The gates-failing suggestion behaviour IS proved live
  (unchanged before/after, correctly).
- The **no-stone-0 control** (chain takes the old path once
  stone is on hand): offline only
  (`test_1d2_control_stone_present_names_make` and the existing
  `DecideSlabStoneZeroTests`); live, Fort 1 cannot gain stone
  and Fort 2 never reached `make_slab` in the probe window.
  The merged track's live proof already showed the stone-present
  chain reaching `make_slab` (tick 10, building 44).

## Offline verification

- Full suite (exact AGENTS.md invocation, from the worktree):
  **7533 passed, 2 skipped, 13 deselected, 1694 subtests
  passed** in 335.36s.
- Targeted (final code): `DecideSlabStoneZeroTests` +
  `DecideLastDwarfSlabStoneZeroTests` + `TestDigGate` +
  dying-dwarf assembler tests + `TestNextSlabStepStoneZero` —
  **47 passed, 6 subtests passed**.
- `ruff check src scripts tests`: **All checks passed**.
- Baseline check (src stashed, tests kept): **8 failed, 1
  passed** — the pass is the stone-present control (unchanged
  behaviour); the `dig_gate` tests fail at import without the
  fix (`ImportError: cannot import name 'dig_gate'`).
- New tests: 10 `dig_gate` (gates passing / stone present /
  no stocks / no miner / breaking miner / no pick / unknown
  picks / no site / malformed summary / malformed miner
  record), 6 1d2 (gates passing mason-present + mason-missing
  / no miner / no pick / no site / stone-present control),
  3 suggestion (dig with site / held diagnosis without site /
  mason-missing dig). Fixture grounding: Athelunol dump
  (stone 0, MINE holder citizen 15196, stress category 3) and
  the §5 site shape (stairs (97, 97, 175), room
  (94, 94, 174, 100, 100, 174)) — live shapes, not invented
  values.

## Teardown

- Fixed daemon stopped (SIGTERM pid 52208, "dfh daemon:
  stopped" 13:17:39); S2 baseline daemon stopped (SIGTERM pid
  55465, "dfh daemon: stopped" 13:29:00); baseline daemon
  stopped earlier (SIGTERM pid 47744, "dfh daemon: stopped"
  13:09:24 — stop takes ~2 min, the stop-time quicksave).
- `teardown_scratch.py teardown --stack …/stack.json` exit 0:
  daemon already gone, DF pid 55078 SIGKILLed, Xvfb pid 45507
  SIGTERM/exited. `teardown_scratch.py check` exit 0:
  **stack DOWN (all pids gone, ports free)**. Only the recorded
  PIDs were touched (identity-verified by the script); no bare
  pkill was ever issued, and the other tracks' stacks were not
  touched.
- Baseline worktree
  `ghost-slab-chain-stone-zero-baseline` removed at teardown.
  Scratch saves stay in the scratch dir (copies; the main
  repo's saves were never written to).

## Follow-up candidate (not fixed here)

The food branch of `suggest()` (dying dwarf + hunger text +
food in stock) does NOT route to the slab suggestion — it just
`continue`s, the same wrong-step shape the drink branch had.
Out of scope for this brief (the stone-0 make-slab leg); worth
its own track.
