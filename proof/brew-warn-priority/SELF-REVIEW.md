# Pre-push self-review — brew-warn-priority

Re-read the full diff as critic before push.

Checked:
- Untrusted input: `_barrel_step` validates empty-barrel count
  (int, not bool; unknown abstains), job entries dict-checked,
  site via `_first_free_site` (verified-or-None, never guessed).
  `metric_values` total_barrels via `_int_or_none`, malformed
  reads None (tests pin). `classify` malformed-safe as before.
  stocks.lua stockpile rects read building fields directly
  inside the existing pcall; a malformed building would error
  the whole stocks section — same exposure as neighbouring
  building walks in that file, accepted.
- Error paths: barrel step returns None (floor met / unknown /
  no carpenter+site) and every caller handles None; death
  branch falls through to the held log; outcome route returns
  named unavailable reason; trend top-up dedups on goal key.
- Duplication: one `_barrel_step` for warn/critical/trend/
  death/outcome; goal keys unchanged (`drink:barrels`) for
  aging/backoff continuity, `:death` suffix follows the
  existing death-route convention.
- Fixtures grounded live: queued barrel shape is the live
  CustomReaction/MAKE WOODEN BARREL (jobs 893-895), corrected
  after the first fixture invented a MakeBarrel type; stocks
  pin names barrel 10387 / pile #15; outcome metric corrected
  after live false-failure (available empties peak 1).
- Priority scope: every P3→P2 is a warn drink-chain link with
  measured deferral/absence; no threshold changed.
- Stale docs: PLANNER.md priority table + drink bullet +
  K1 priority updated; survival docstring updated.
- No scratch/log/symlink artifacts in git status (deblibs
  symlink is gitignored); only intended source, docs, tests,
  HANDOVER, proof files.

Findings fixed during the run (live): queued-barrel job shape,
food-pile barrel claim in empty_barrels, outcome barrels
route + total-barrels metric.

Suite 8812 passed, 2 skipped, 13 deselected, 1961 subtests
(exact AGENTS invocation); ruff clean. Scratch stack DOWN
verified (check rc=0, ports free).
