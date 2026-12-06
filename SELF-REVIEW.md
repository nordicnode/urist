# SELF-REVIEW — labor-toggle-catalog-plant (pre-push gate)

Re-read the full diff as a critic (4 files, +26/-4). Branch
`track/labor-toggle-catalog-plant` @ origin/main `5355be9`.

## What the diff does

- `catalog.py`: one catalog string gains the PLANT parenthetical
  in the `labor_toggle` labor param. No code, no signature, no
  action path touched.
- `decision_llm.py`: `CATALOG_MAX_CHARS` 43300 -> 43400, plus
  the re-measurement history line. No logic change (the
  truncation loop is untouched).
- `tests/test_catalog.py`: one new offline pin test.
- `tests/test_decision_llm.py`: size pin 43300 -> 43400, plus
  the re-measurement history line.

## Critic checks

- **Untrusted input:** nothing here parses model replies, HTTP
  bodies, or Lua JSON. The catalog string is a static literal;
  the cap is an int constant. No validation gap introduced.
- **Error paths:** none changed. The compactor still drops whole
  actions from the end and marks `omitted_actions`; the live
  decider still refuses a truncated catalog. No 400/502 or
  tick-vs-run surface touched.
- **Duplication:** none. The PLANT note is one parenthetical;
  the HERBALIST note is untouched and still adjacent.
- **Stale comments/docs:** the cap history in both files now
  records the 2026-12-06 re-measurement with exact sizes
  (driver 43,388, live 37,433, omitted []). The older
  "live catalog measures 36,772" line in `decision_llm.py`
  was already a dated measurement before this change (the test
  comment had live at 37,257 on 2026-12-05); the living record
  is the test comment, which this change updates. No other
  43300 reference remains outside history lines (grepped).
- **Scope:** no labor audit, no action-path change, no
  build_farm_plot change (flagged as a follow-up, not snuck in).
  The tightened note drops only the date citation from the
  first draft; every behavior-changing teaching bit is kept.
- **Tests:** the new pin test asserts all three phrases
  (PLANT, not FARMING/FARMER, HERBALIST note retained). The
  cap pin is the re-measured value, not a silent keep — the
  comment says what was measured and why the cap moved, in the
  repo's established form.
- **Live proof:** the served catalog was read from a scratch
  daemon running this worktree's code (cmdline-verified), not
  from a unit test alone. Proof responses saved under
  proof/labor-toggle-catalog-plant/.

## Findings

None. No issues found; nothing changed as a result of the
review. Pre-push review done.
