# STATE — track/typed-ids-macros (wind-down stopping point, 2026-12-05)

## Status: COMPLETE, ready for the coordinator's merge gate.

- Branch: `track/typed-ids-macros`, HEAD ed66d9a, rebased onto
  origin/main 7406932 (clean rebase, no conflicts).
- One commit (5962042, rebased as ed66d9a): the citizen_ids fix
  + 9 tests + derived audit test. 3 files, +129/-4.
- Pushed: (see report — push step runs after this file is
  committed).

## What was done

1. Audited the already-merged typed-ids + lock_door work
   (acd0d38, 2026-12-03) against the brief — it satisfies
   Parts 1 and 2 as specified.
2. Found the one gap: `create_burrow.citizen_ids` missing from
   the typed-id audit table; fixed it (code + catalog + tests).
3. Offline suite green (exact invocation) + ruff clean, on the
   rebased HEAD.
4. Live scratch proof 14/14 (door lock/unlock incl. refusals,
   typed burrow creation, validator against live state).
   Evidence in /tmp/typed-ids-proof/ on Mikey's machine
   (proof.json, proof.py, build_door.log, load*.log,
   suite-rebased.log, ruff-rebased.log).

## What is NOT done

- Nothing outstanding in this track. Live-loop proof (model
  proposes typed ids on the live fort; siege lock) is
  coordinator-owned post-merge by design.
- Compact catalog headroom is 40 chars (43,260/43,300) —
  flagged for the queue.

## Resume point (if the pause lifts and this is not yet merged)

- Branch is merge-ready; coordinator runs the merge gate
  (suite + ruff already green on ed66d9a).
- If main moves again, `git fetch origin && git rebase
  origin/main` from the worktree, re-run the suite with the
  exact invocation in AGENTS.md, then merge.
- To re-run live proof: rebuild a scratch DF from
  `third_party/df_47_05` (excluding data/save) + copy a
  region5 save; the 243-12-18 save has no doors — build one
  first via `make_door` at Carpenters bldg_7 + build_furniture
  (see SELF-REVIEW.md). Scratch scripts used:
  /tmp/typed-ids-proof/*.py (may be gone after reboot — /tmp).

## Teardown (wind-down)

- Scratch DF (PID 1683536, :91 / RPC 5011) SIGKILLed,
  Xvfb :91 stopped, /tmp/.X11-unix/X91 + /tmp/.X91-lock
  removed, scratch tree
  /home/mikey/urist/scratch/typed-ids-macros/df removed.
  No scratch daemon was ever started (proof used direct RPC).
  Live daemon / live fort untouched throughout.
