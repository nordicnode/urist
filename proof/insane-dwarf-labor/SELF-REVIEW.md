# SELF-REVIEW — insane-dwarf labor pre-check (pre-push gate)

Read the full diff as a critic, not the author. Branch
`track/insane-dwarf-labor`. Files: `src/dfagent_harness/actions.py`,
`src/dfagent_harness/lua/act_labor.lua`, `tests/test_actions.py`,
`docs/ACTIONS.md`.

## 1. Untrusted input (model replies, HTTP bodies, Lua JSON)

* `_insane_mood_name` reads the citizen record from Lua JSON.
  It type-checks everything: mood must be `int` and not
  `bool`; mood_name must be `str` in the insane set; a
  non-dict record returns None. It never raises — verified by
  the 18-case table (bool/str/float/None moods, non-str
  names, non-dict records all read sane). Fail-open matches
  the `_construction_labor_holders` convention in the same
  file.
* `labor_toggle` formats `target_before.get("name")` into the
  refusal with an f-string — a non-str name stringifies, never
  raises; missing name falls back to `repr(unit)`.
* Lua: the insane branch is entered only for mood 5/6/7, so
  `df.mood_type[insane_target.mood]` always resolves;
  `tostring()` is applied regardless. Output strings are
  ASCII-only (see §5).

## 2. Error paths end the right thing

* The gate raises `_Fail("precondition")` — a refusal, nothing
  written, before any Lua call and before the after-read.
  Verified live: ok=0, error_kind precondition, labors
  unchanged on fresh collects.
* Lua returns `kind = 'precondition'` for the insane-only
  match, same as the old `no such citizen`. The genuinely
  absent dwarf still gets exactly `no such citizen` (pinned
  by `test_helper_unknown_citizen_still_no_such_citizen`).
* Name collision: a sane match wins over an insane same-name
  match; `matches > 1` still returns ambiguous. The insane
  check runs only when `matches == 0`, so it cannot shadow
  a real toggle or a real ambiguity error.
* No tick/run confusion: this is an action-layer refusal,
  not a daemon decision; journal stayed at 0 decision rows
  live.

## 3. Duplication / drift

* Found and fixed in review: `_INSANE_MOODS = (5, 6, 7)` and
  `_INSANE_MOOD_ID_TO_NAME` duplicated the id set. Now the
  dict is the single source — `_INSANE_MOODS` is its keys,
  `_INSANE_MOOD_NAMES` its values. Values re-verified
  programmatically: `(5, 6, 7)`, names Melancholy/Raving/Berserk.
* The test mock duplicates the mood-name map as literals —
  accepted: mocks in this file use literals throughout, and
  the mock must mirror the Lua's `df.mood_type` read, not
  import production constants.
* No duplicated logic blocks. The two layers (Python gate,
  Lua named refusal) intentionally share the rule text; the
  wording is identical in both.

## 4. Stale comments / docs

* Found and fixed in review: the first draft of the
  `_INSANE_MOOD_*` comment claimed the construction-labor
  holder check "both use" the helper — it uses `_INSANE_MOODS`
  directly. Comment corrected to state the actual split.
* `docs/ACTIONS.md` `labor_toggle` section updated: the sane
  precondition and the live evidence now cite this track.
  `labor_toggle` docstring updated. Mock comment updated.
  No other doc mentions this action's preconditions
  (grep: no `no such citizen` in docs/).

## 5. Lua output encoding (caught live)

* First AFTER run: the em-dash in the Lua message came back
  mojibake (`Raving ΓÇö insane...`) — non-ASCII in Lua
  output strings is mangled on the DFHack print path.
  Fixed to ASCII ` - ` in both layers (identical wording),
  re-verified live clean. Comments in the Lua file keep
  em-dashes like the rest of the tree; comments never reach
  output.

## 6. Tests hit the action, not only the mock

* `TestLabor` exercises `actions.act(..., "labor_toggle",
  ...)` end to end through the fake (pre-check → gate →
  helper → re-read). Direct-helper tests call
  `_helper_or_fail` with the real `_load_lua` path, so the
  mock routes by the helper's header line exactly as
  production does. Malformed-input table covers the new
  check (7 subtests in TestLabor + 18 in
  TestInsaneMoodName). No new public endpoint (the
  `/v1/actions/labor_toggle` route is unchanged).

## 7. Residuals (not blockers, stated)

* The Lua ghost/dead liveness guards are live-proven for
  ghosts (Lòr Mebzuthkin → `no such citizen`) but not for a
  dead-not-risen unit by name — no such unit was identifiable
  on the fort. The guard is the same shape as the ghost one
  and unreachable through the Python path (the snapshot
  partitions dead units out of the citizen list), so the
  residual risk is a direct-Lua caller naming a dead dwarf
  and getting the insane message instead of `no such citizen`
  only if that corpse still carried mood 5/6/7 — the `isDead`
  check excludes exactly that.
* If two insane dwarves share a name, the refusal names the
  last match. Vanishingly rare; the message is still true
  (names an insane dwarf who cannot take labors).

## Verdict

No issues remaining. 312 tests in `test_actions.py` pass on
the final code; full offline suite 7433 passed with 1
environmental failure (teardown test, hardcoded ports 8798 /
5013 held by sibling stacks — see PROOF.md); `ruff check`
clean. Push approved by this gate.
