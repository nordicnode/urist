# SELF-REVIEW \u2014 build-farm-plot-plant (pre-push gate)

Re-read the full diff as a critic (4 files, +40/-10). Branch
`track/build-farm-plot-plant` @ origin/main `7c97652`.

## What the diff does

- `catalog.py`: one catalog string gains the PLANT parenthetical
  in the `build_farm_plot` constraints, plus a reflow of the
  following lines (same words, same order). No code, no signature,
  no action path touched.
- `decision_llm.py`: `CATALOG_MAX_CHARS` 43400 -> 43600, plus the
  re-measurement history line. No logic change (the truncation
  loop is untouched).
- `tests/test_catalog.py`: one new offline pin test.
- `tests/test_decision_llm.py`: driver size pin 43400 -> 43600
  plus the re-measurement history line; live size pin
  37500 -> 37600 plus its history line.

## Critic checks

- **Truth, not a guess.** PLANT is the farming labor per the
  labor-toggle-stale-names proof (all 5 A/B failures are
  `(lua command):426: unknown labor: FARMING/FARMER`; the model
  guessed FARMING/FARMER from the UI name). The note reuses the
  exact `labor_toggle` wording, so the two entries cannot drift
  into different claims.
- **Reflow check.** The reflowed constraint was verified as one
  string: the served entry (proof JSON) reads identically to the
  base text plus the parenthetical \u2014 no word dropped, no
  word reordered. The constraint delta is exactly 123 chars
  (measured in Python, not eyeballed).
- **Cap honesty.** The cap did NOT move by silent keeping or by
  trimming the note: the driver was re-measured untruncated
  (43,516, omitted []) by patching the cap to a huge value in a
  throwaway measurement, and the live catalog re-measured at
  37,561. The two-step driver move is justified in the comment
  (one +100 step to 43,500 still breaches by 16) and the +5
  JSON-escaping difference (123 chars -> 128 serialized) is
  named, so the next reader is not surprised by it. The live pin
  move (37500 -> 37600) is a test-only pin, not a decider
  constant \u2014 the live catalog is truncated only by
  CATALOG_MAX_CHARS, which it fits with room; the pin exists to
  fail loudly if live outgrows its budget, and it now records the
  new measurement.
- **Untrusted input:** nothing here parses model replies, HTTP
  bodies, or Lua JSON. The catalog string is a static literal;
  the caps are int constants. No validation gap introduced.
- **Error paths:** none changed. The compactor still drops whole
  actions from the end and marks `omitted_actions`; the live
  decider still refuses a truncated catalog. No 400/502 or
  tick-vs-run surface touched.
- **Duplication:** none. The PLANT note now appears in exactly
  two entries (`labor_toggle`, `build_farm_plot`) with identical
  wording \u2014 the brief's follow-up-1 scope, not a third copy.
- **Stale comments/docs:** the cap history in both files now
  records the 2026-12-06 re-measurement with exact sizes
  (driver 43,516, live 37,561, omitted []). The older "live
  catalog measures 36,772" line in `decision_llm.py` was already
  a dated measurement before this change (the labor-toggle track
  noted the same); the living record is the test comment, which
  this change updates. The `test_catalog.py` 37500 mention
  (manager-order test comment) describes a past decision, not
  the current pin \u2014 left untouched. No other 43400/37500
  reference remains outside history lines (grepped).
- **Scope:** no catalog audit, no action-path change, no other
  entry touched. The `set_farm_crop` entry (same family, plant
  raw ids) was checked and left alone \u2014 its ids are real
  raw ids, not UI names.
- **Tests:** the new pin test asserts both phrases ("farming
  labor is PLANT", "not FARMING or FARMER") in the
  `build_farm_plot` constraints. The cap pins are the
  re-measured values, not silent keeps.
- **Live proof:** the served catalog was read from a scratch
  daemon running this worktree's code (cmdline-verified), not
  from a unit test alone. Proof responses saved under
  proof/build-farm-plot-plant/.

## Findings

None. No issues found; nothing changed as a result of the
review. Pre-push review done.
