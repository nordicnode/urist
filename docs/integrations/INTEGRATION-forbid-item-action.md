# INTEGRATION — forbid/unforbid item action (VG-35b trigger enabler)

- **Track:** worktree `forbid-item-action`, branch
  `track/forbid-item-action`, base `6d9d53d`. Offline
  implementation only. **No live proof was run, no game mutation
  was made, no daemon was deployed or restarted.** The coordinator
  owns deploy + live proof.
- **Background:** `INTEGRATION-VG35b-trigger-design.md` §4.1 proves
  no safe controlled trigger exists on Udibendok with the deployed
  action set, because there is no forbid/unforbid item action.
  This track builds it.

## What was built

- `src/dfagent_harness/lua/act_item_forbid.lua` — sets/clears
  `item.flags.forbid` on a named item id (`df.item.find`), with a
  read-back verifying the flag stuck. Refuses (`ok=false`,
  `kind='precondition'`) when the item does not exist or is not
  IN_PLAY (membership in
  `df.global.world.items.other.IN_PLAY`, the `probe_picks.lua`
  test). Idempotent: already in the wanted state succeeds
  without writing. Returns the item id, the new state, the
  previous state, and the item type + position.
- `src/dfagent_harness/actions.py` — `set_item_forbidden(item_id,
  enable=True)`, in the `ACTIONS` map. Same validation shape as
  the other item actions: `item_id` must be an int-not-bool and
  non-negative, `enable` must be a bool; malformed input fails
  closed as a precondition, never a crash. The helper's returned
  flag is checked Python-side too: a helper that claims ok while
  the flag reads otherwise is a verification failure.
  Reachable over HTTP with no route change: the registry-name
  fallback in `routes_actions.py` dispatches any `ACTIONS` name.
- `src/dfagent_harness/postcondition.py` — `_check_set_item_forbidden`
  (registered in `_CHECKS`): the honest `unverifiable` shape, like
  `set_farm_crop` — the observe state carries no per-item forbid
  field (the `items` section is aggregate by-type counts), so the
  flag cannot be re-verified from state; the action's own flag
  read-back is the evidence. This is what the coverage test
  (`test_every_action_has_a_check`) requires of every new action.
- `src/dfagent_harness/catalog.py` — `NOTES` entry
  (`set_item_forbidden`), with params, constraints, and example.
  `docs/ACTIONS.md` — matching section after
  `set_kitchen_exclusion`.
- `tests/test_actions.py` — `TestSetItemForbidden` against the
  FakeGame (valid forbid, valid unforbid, idempotency both ways,
  missing item, not-in-play item, helper-ok-but-flag-unset
  verification, malformed id/enable tables). The fake mirrors
  the real helper, including the IN_PLAY refusal.

## Design decision: forbid IN PLACE

The action forbids/unforbids the item wherever it currently is
— on the ground, in a stockpile, held, in a building. That is
the only shape the flag supports: `item.flags.forbid` is a bit
on the item, not a location, and there is no "forbid at a site"
operation in the game. Consequence for the VG-35b trigger: the
trigger still needs a loose item lying on the chosen 3x3
workshop site FIRST, and no action moves an item onto a site
today. Item-hauling is out of scope for this track; the
coordinator's trigger attempt picks a site under an item that
is already loose there (candidates from the live map: armor at
(71,78,50), shoes at (92,93,49)) or accepts that the item must
be dropped there by game means first.

## Live proof owed (coordinator, after deploy)

1. Forbid a loose item lying on a chosen free 3x3 site
   (`set_item_forbidden`, `enable=true`).
2. `build_workshop` craftsdwarf at that site (1 wood).
3. Watch for `construction_suspended` + a blocked decision
   within one tick (rule 1e3).
4. Unforbid the item (`enable=false`); probe reads reachable;
   `resume_job` `ok=1`; the workshop completes.
5. Confirm the flag reads clear on re-read and no stray
   forbid remains (a forgotten forbid strands the item).

## Verification (this track)

- Offline suite green (exact AGENTS.md invocation) + ruff clean;
  see the commit message for counts.
- Pre-push self-review logged in the commit message.
- Live verification is the COORDINATOR's after deploy — this
  track is offline implementation, stated plainly per the
  uniform bar.

## Files changed

- `src/dfagent_harness/lua/act_item_forbid.lua` (new)
- `src/dfagent_harness/actions.py`
- `src/dfagent_harness/catalog.py`
- `src/dfagent_harness/postcondition.py`
- `docs/ACTIONS.md`
- `docs/integrations/INTEGRATION-forbid-item-action.md` (this file)
- `tests/test_actions.py`
- `tests/test_postcondition.py`
