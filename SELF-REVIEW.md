# SELF-REVIEW — affordance-own-labor-gate

Pre-push self-review gate (AGENTS.md, Mikey 2026-11-27). Re-read the
full diff as a critic, not as the author. Diff: +102 lines in
`src/dfagent_harness/affordances.py` (one new helper, the `_build`
split, docstring lines), +147 in `tests/test_affordances.py` (5 new
TestBuild tests, new TestOwnLabor, fixture labor change), +12 in
`tests/test_assembler.py` (pin re-measurement). No other files
changed. The fail-fast gate, the labor map, the build path, and the
catalog are untouched.

## Gate checklist

- **Untrusted input:** the new code takes none. It reads the
  snapshot state dict (`state["units"]["citizens"]`, each
  citizen's `labors` list and `mood` int) and a module-level
  map. No HTTP body, query, model reply, or Lua JSON is parsed.
  Every read is guarded: non-dict state → None, non-dict units
  → None, non-list citizens → None, non-dict citizen skipped,
  `labors` read via `(c.get("labors") or [])`, mood checked with
  `isinstance(mood, int) and not isinstance(mood, bool)`.
  A malformed citizen can never raise out of the layer — the
  worst case is a skipped holder, which fails open (no line),
  never a wrong BLOCKED.
- **Error paths end the right thing:** the lazy
  `from .actions import WORKSHOP_CONSTRUCTION_LABORS` is wrapped
  in `except Exception: return None` (same pattern as
  `_free_site`'s lazy import) — no map, no verdict, never a
  raise. Unknown pool → None (family stays as it was), never a
  guessed BLOCKED. The `_build` tail preserves the old
  `if not ready and not groups: return None` shape, extended
  with `and not labor_blocked` — an all-unknown state still
  stays out of the layer.
- **Fail-open parity with the gate:** checked line by line
  against `actions._construction_labor_holders`: unmapped kind
  → no verdict; unknown pool → no verdict; insane moods 5/6/7
  excluded; missing mood → sane; first labor (`labors[0]`) is
  the one the unblock names. The one deliberate divergence is
  the input: snapshot state instead of a fresh units read — that
  IS the point (per-tick truth, no extra RPC), and the live
  proof shows the snapshot's full collect carries the same
  labors the gate's read sees (same Bembul, same id 13525).
- **No duplicated blocks:** the insane-mood tuple is re-declared
  (`_INSANE_MOODS = (5, 6, 7)`) rather than imported — the
  gate's is private (`actions._INSANE_MOODS`). Importing a
  private name across modules would couple the layer to the
  action's internals; the comment cites the source (planner
  LP-21, VG-14) so a future mood change has two places to
  update and a grep for the tuple finds both. The holder scan
  itself is 10 lines, not a copy of the gate's function — the
  gate returns names, this returns a verdict tuple; merging
  them would couple the pure layer to the RPC client.
- **No stale comments or docs:** the module docstring's build
  evidence line now records the gate; the FAMILIES comment
  names the labor clause; `_build`'s docstring states the
  material-ready-only rule and the unreachable-with-current-map
  branch. No doc claims a behaviour the code does not have. No
  docs/ change was needed: no doc describes the Affordances
  section (grep), and the catalog already names the gate.
- **New public endpoint:** none. The renderers are unchanged;
  the clause rides the existing build detail.
- **Malformed-input rule:** no fixture encodes a game value as
  true that was not live-observed. The mapped labors come from
  the real map (imported, not copied). The one stubbed test
  (`test_only_labor_blocked_is_blocked`) stubs the HELPER's
  verdict, not any labor mapping, and its comment says so —
  it asserts wiring, not that any kind is gated. The insane
  moods 5/6/7 are the live-grounded VG-14 values, already in
  the codebase.
- **Catalog pins:** not moved and not breached — full 43570
  (< 43600), live 37615 (< 37700), measured live, identical to
  d67d48c. The TokenAccountant pin (1490 → 1569) is a measured
  total, re-measured with the deliberate-addition comment per
  the test's own precedent — not a cap that was dodged.

## Critic's findings (and what was done)

1. **First verify run failed its own census on `/v1/state`.**
   The poller's lite state carries no `labors` key — I had
   assumed "citizen labors are in state" without distinguishing
   lite from full state. The fix was in the PROOF script (census
   via direct-RPC full collect), not in the product code: the
   affordance layer reads the full collect, which does carry
   labors. The diagnosis in STATE.md now records the
   lite-vs-full distinction explicitly so the next track does
   not repeat the assumption.
2. **First verify run's strict before/after comparison failed.**
   `live_matches_in_process` was False — but only on the
   verified-site note: the daemon's placement cache was cold
   while `/v1/sites` scores live. I did not weaken the
   comparison to a substring check; I identified the differing
   input (sites), reproduced the daemon's effective input
   (sites=None), and the lines then matched character for
   character. `verify.py` was fixed the same way and the
   standalone `verify_before_after.py` re-proves it (OK). The
   correction is recorded in PROOF.md, not hidden.
3. **The forge labor clause never appears on the pristine
   fort.** Stone 0 means the forge is material-blocked, so by
   design the labor check (material-ready kinds only) never
   fires for it live. The forge text is proved offline
   (`test_forge_labor_blocked`, `test_no_holder`) and the
   gate-case fort state for it would need stone on hand — the
   clothier case is the live proof, the forge case is the
   offline proof, and STATE.md says which is which instead of
   implying both were live.
4. **The first daemon start ran the planner loop.**
   `loop_paused` defaulted to false, so the scratch daemon
   played the fort for ~4 minutes before I caught it (busy
   health, `/v1/pause` timeout). I killed it (SIGKILL — SIGTERM
   did not stop it), set `loop_paused: true` in the state-dir
   config, re-restored the pristine save, and restarted. The
   loop's actions in that window touched only the scratch fort,
   which was re-restored pristine afterwards; the proof ran on
   the clean restore. Lesson recorded here, not in code: check
   `loop_paused` in the state-dir config BEFORE starting a
   scratch daemon.
5. **The `_state` fixture in `test_assembler.py` has citizens
   with empty labors.** That is why the pin moved +79 (both
   mapped kinds labor-blocked on that fixture). I did NOT
   change that fixture to hide the delta — the pin measures the
   real cost of the new text on a labor-less fort, which is the
   honest number, and the comment says so.

## Verdict

Ship it. Affordance text only, gate untouched, live before/after
on the same pristine fort with the holder-present control, catalog
pins unmoved, suite green, ruff clean. The two live-proof
corrections (lite-vs-full state, site-note-only mismatch) are
documented in the proof rather than smoothed over.
