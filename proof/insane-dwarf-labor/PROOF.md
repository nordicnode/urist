# PROOF — insane-dwarf labor pre-check mismatch

Branch: `track/insane-dwarf-labor`, base `origin/main`
(2bfdb3f). Worktree:
`/home/hatch/workspace/df-agent-harness-worktrees/insane-dwarf-labor`.
Do NOT merge — coordinator gates and merges. Deploy waits for wake.

## The hole (labor-token-guard PROOF.md §5)

* `lua/units.lua:118` — observe lists citizens with
  sanity-ignoring `dfhack.units.isCitizen(u, true)`, so an insane
  dwarf IS in the snapshot's citizen list, and Python's
  `_find_citizen` finds him.
* `lua/act_labor.lua:16` — the toggle used sane-only
  `dfhack.units.isCitizen(u)`, so the same dwarf matched zero
  targets and the helper returned `no such citizen`
  (precondition).

The snapshot promised a dwarf the action layer could not act
on. Live precedent on S2 (coordinator log, craft-toggle track):
decisions 1713/1715/1719/1724/1726 enabling WOOD_CRAFT on Udib
Kinrigòth (Melancholy) all failed `no such citizen`, while the
same labor on sane Catten Titthalnil (decision 1734) landed
ok=1 — the mechanism worked, the dwarf differed.

## Layer decision — Python owns the sanity rule for this action

* **Snapshot: unchanged.** LP-21 deliberately lists insane
  dwarves (the citizen list is sanity-ignoring so the survival
  rules can see the sole citizen go insane), and the record
  already states why the dwarf is unusable: `mood` 5/6/7 plus
  `mood_name` Melancholy/Raving/Berserk. That satisfies the
  brief's condition for a named failure — the model is never
  told a dwarf exists and then failed on him with a surprise;
  the snapshot itself carries the reason.
* **Python `labor_toggle`: the gate.** After `_find_citizen`
  succeeds, `_insane_mood_name` (LP-21 rule: mood id 5/6/7 or
  mood_name Melancholy/Raving/Berserk; malformed reads sane,
  fail open, never raises) refuses with a precondition naming
  the dwarf and the mood, before any Lua call. This is the
  noble-appointment-insane pattern (fail fast, name the reason,
  zero keys / zero Lua calls).
* **Helper `act_labor.lua`: names it too.** The helper keeps
  sane-only matching — game truth, since an insane dwarf can
  never work, so a "successful" toggle would be a no-op flag
  flip that also clears futility blocks (the reason the
  craft-toggle track rejected `isCitizen(u, true)` here). But
  it now tracks insane-only matches separately: a sane match
  wins (a name collision with a sane dwarf still toggles the
  sane one), an insane-only match returns the same named
  refusal instead of lying `no such citizen`. Ghosts and
  dead-not-risen also pass `isCitizen(u, true)` (VG-14/VG-15),
  so the insane branch additionally requires living
  (`not isGhost`, `not isDead`) and mood 5/6/7 — they still
  read as `no such citizen`.
* **Rejected:** excluding insane dwarves from the snapshot
  (LP-21 put them there; the coordinator already rejected this
  in the craft-toggle track) and making the helper accept them
  (no-op toggle, same rejection).

## Live proof — scratch fort, real insane dwarf

Stack (all free at start, verified by inventory): Xvfb :108,
DF RPC 5011, daemon HTTP 8796, DF dir
`scratch/insane-dwarf-labor/df`, daemon state dir
`scratch/insane-dwarf-labor/state`. Neighbouring stacks left
untouched: hal-decider-worker-timeout (:112/5012/8798);
queue-wait-live-proof (:107/5010/8795) tore itself down
mid-run. Live S2 daemon/fort and the year-run-336 stack (both
on Mikey's asleep machine) never touched.

Fort: `region2-00125-04-12-00129-07-03`, copied FROM the main
tree's save dir (never written to). **Why not the brief's
first candidate:** the S2 backup `gen2-region7-00332-0-00336-04-18`
is not on this VM — the VM save dir tops out at
00334-07-15, and no 336-10-28 backup (the craft-toggle /
noble tracks' fort) exists on the VM either; both live only
on Mikey's asleep machine. The 129-07-03 fort holds a live
insane dwarf verified on load: **Logem Uzolònul, id 5073,
mood 6, mood_name "Raving"**, idle, stress 100000/category 0,
labors [BREWER, HERBALIST, MINE, PLANT] (fresh observe
collect), sole living citizen of 91 active units, reconciled.
The ghost-mason audit track independently observed the same
dwarf Raving on this save.

### BEFORE (unfixed base, `verify_insane_labor.py --phase before`)

Through the model's path (`POST /v1/actions/labor_toggle`):

| Step | Result |
|---|---|
| Toggle MINE on, by id 5073 | ok=0, precondition, `no such citizen`, took_ms 2592 |
| Toggle MINE on, by name "Logem Uzolònul" | ok=0, precondition, `no such citizen`, took_ms 2886 |
| Direct `act_labor.lua` call (bypasses Python) | `_Fail` precondition, `no such citizen` |
| Snapshot at the time | lists Logem as a citizen, mood Raving |
| Game state at end | still paused; labors untouched |

The mismatch reproduced exactly: listed in the snapshot,
unresolvable at the helper.

### AFTER (fixed)

Same script, `--phase after`, final run:

| Step | Result |
|---|---|
| Toggle MINE on, by id 5073 | ok=0, precondition, `Logem Uzolònul is Raving - insane dwarves cannot take labors`, took_ms 1127 |
| Toggle MINE on, by name | ok=0, precondition, same named reason, took_ms 1043 |
| Direct `act_labor.lua` call | `_Fail` precondition, same named reason, clean ASCII |
| Fresh collect after | labors [BREWER, HERBALIST, MINE, PLANT] — identical, `labors_unchanged: true`; mood still Raving |
| Game state at end | still paused; journal 0 decision rows (loop paused, nothing decided) |

**No-Lua-call legs** (same shape as the labor-token-guard
proof): (1) the reason text is the Python gate's — the
offline table asserts `act_labor.lua` is never called for an
insane target; (2) timing: before = 2592/2886 ms (units
collect + Lua helper + re-read collect), after = 1043/1127 ms
(one units collect only — the gate raises before the helper
and before the re-read); (3) the direct-helper call proves
the Lua layer independently names the insanity, so the Python
refusal is not masking a helper that would have succeeded.

**Mojibake caught live, fixed:** the first AFTER run used
an em-dash in the Lua message and it came back as
`Raving ΓÇö insane...` (UTF-8 bytes misdecoded on the Lua
output path). Lua output strings are ASCII-only from now on:
the message uses ` - ` in both layers (identical wording
Python-side and Lua-side). Re-verified clean in the final
run above.

**Correction, stated honestly:** the first verify runs read
Logem's labors from `/v1/units`, which returns a REDUCED
citizen record with no `labors` key at all — those rows'
`labors: []` were void, not evidence. The script was fixed
to read labors from a fresh `observe.collect` (the
labor-token-guard approach); the final AFTER run's baseline
and after-state labors are fresh collects. The `before`
phase's refusal evidence (the `no such citizen` strings)
was never affected.

### Sane control (clean base, same stack)

Reloaded the pristine clean base `region2-00125-04-01`
(copy FROM `saves-clean`, never written to): 7 citizens,
all sane (mood -1/none), reconciled. On äs Oslanlumash
(id 5407, the labor-token-guard track's dwarf):

| Step | Result |
|---|---|
| MINE off | ok=1, `labor MINE disabled on äs Oslanlumash`; fresh collect 18 labors, MINE absent |
| MINE on | ok=1, `labor MINE enabled on äs Oslanlumash`; fresh collect 19 labors, MINE present |

The normal path still lands in both directions, and the
fort ends at its pristine 19-labor default. (The first
sane-control attempt's ON calls were no-ops — MINE is a
default embark labor, already on — so the enable proof is
the off→on roundtrip above, not those calls.)

Full responses in `scratch/insane-dwarf-labor/verify.jsonl`;
starter in `scratch/insane-dwarf-labor/start_scratch.py`.
Two starter fixes found live and kept: the deblibs
`LD_LIBRARY_PATH` resolves from the worktree (no
`scratch/deblibs` there) so the starter points it at the
main repo root explicitly; `scratch_daemon init` requires a
`region5` save dir, so the starter copies the real one from
the m2-embark tree (same as the labor-token-guard stack
had). Neither touches the fix.

Ghost guard, live: a direct `act_labor.lua` call by ghost
name ("Lòr Mebzuthkin", id 5410, 129-07-03 fort) returns
`no such citizen` — the ghost is not misread as insane.
Logem re-confirmed on the final code in the same session:
named refusal.

## Verification

* Offline suite (exact AGENTS.md invocation): 7433 passed, 2
  skipped, 13 deselected, 1662 subtests, plus 1 environmental
  failure — `test_teardown_scratch.py::TestEndToEnd::
  test_teardown_stops_all_three` fails because its hardcoded
  ports 8798/5013 are held by live sibling stacks (daemon pid
  30853 on 8798, DF pid 33321 on 5013; the test's own fake
  processes all stopped). Same failure mode the
  labor-token-guard track documented; this diff touches no
  teardown file (`git diff --stat` clean for `scripts/` and
  that test). Re-run of `tests/test_actions.py` on the exact
  final code: 312 passed, 84 subtests.
* `ruff check` clean on both touched files (the `ruff
  format --check` drift is pre-existing in
  `WORKSHOP_CATALOG`, untouched by this change; CI runs
  `ruff check` only).
* New tests (tests/test_actions.py): 7 in TestLabor (insane
  by id, by name, mood_name-only, mood id-only, malformed
  mood reads sane [7 subtests], direct-helper naming,
  unknown citizen still `no such citizen`) plus
  TestInsaneMoodName (18-case table: both legs +
  malformed input — bool/str/float/None moods, non-str
  names, non-dict records — all read sane, never raise).
  Fixture values are the live ones: Logem 5073, mood 6 /
  "Raving". The mock `act_labor.lua` mirrors the real
  helper's two-pass match (including the strict-int mood
  read — a float 6.0 fixture is malformed, not insane,
  caught by the first run of the malformed table).
* Pre-push self-review: SELF-REVIEW.md in the worktree.

## Teardown verification

`teardown_scratch.py teardown --stack
scratch/insane-dwarf-labor/stack.json` exit 0: daemon 38783
SIGTERM/graceful, DF 38318 SIGKILLed, Xvfb 13883 SIGTERM.
Follow-up `check` exit 0 — all PIDs gone, ports 5011/8796
free, :108 socket gone. Neighbouring stacks left running
untouched (hal-decider-worker-timeout on :112/5012/8798,
quicksave-probe-guard on :113, DF 33321 on 5013).

## Open items / notes for the coordinator

* Branch is 12 commits behind `origin/main` at push time
  (labor-token-guard, hal-decider-worker-timeout,
  queue-wait-live-proof merges landed while this track ran).
  A test merge was run and aborted: `actions.py`
  auto-merges cleanly (the token guard's
  `_validate_labor_token` call and this track's insane gate
  compose — guard first, then the units read, then the
  insane gate). Two trivial both-additions conflicts remain
  for the coordinator's merge: (1) `docs/ACTIONS.md`
  `labor_toggle` Preconditions bullet — keep BOTH sentences
  (theirs: unknown token fails fast naming closest legal
  values; mine: insane citizen refused naming the mood);
  (2) `tests/test_actions.py` TestLabor — keep BOTH test
  blocks after `test_unknown_citizen_is_precondition`
  (theirs: `test_unit_labors_matches_runtime_fixture`,
  `test_malformed_labor_token_table`; mine: the 7 insane
  tests + `TestInsaneMoodName`). No rebase done — merge is
  the coordinator's call.
* Deploy waits for wake, per the brief (Python + Lua change;
  Lua helpers are read from disk per call, so no daemon
  restart is needed for the Lua half once deployed).
* Same-class exposure, noted not fixed: the planner's other
  selection-side emitters were already covered by the
  craft-toggle track (stress_relief skips insane) and the
  noble-appointment track; `labor_toggle`'s own pre-check was
  the last misleading `no such citizen` on this path.
