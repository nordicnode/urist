# appoint-incidentals — pre-push self-review

Re-read the full diff as critic before push.

- `ui._screenshot`: no untrusted input (display/path come from
  daemon config and fixed filenames). Subprocess argv are lists,
  no shell. Every failure path ends in a logged warning +
  `False`, never an exception into appoint/stockpile and never
  a silent no-op; success requires exit 0 AND a non-empty file
  written by this call (stale file unlinked first). PATH is
  taken from the same env passed to the tools, so `which` and
  exec cannot disagree. `scrot -o` (not `--overwrite`, which
  this scrot build does not accept) verified against
  `scrot -h` on the VM. Timeout per tool unchanged (15 s);
  worst case three routes ≈ 45 s+ only if every tool hangs —
  acceptable for a diagnostics call after the verified action,
  and strictly better than the old silent failure.
- Return type `None -> bool`: both callers
  (`appoint_noble`, `create_stockpile`) ignore the return;
  no other callers in `src/`/`scripts/`/`tests/`.
- Docs (PROTOCOL.md, SETUP.md): claims match the live proof
  exactly — present-but-missing-key aborts (rc 134 observed;
  the `throwLogicError`/`asBool` mechanism is attributed to the
  appoint track finding, not claimed as observed here, since
  the abort string was not in the captured logs); absent file
  uses defaults (observed); DFHACK_PORT precedence over a
  present file's port was NOT tested and is not claimed.
- `m1_driver.py`: comment only, no behaviour change; wording
  matches `freeinference.py`'s record (glm on key since
  2026-12-03, decider explicit deepseek-v4-flash).
- Tests: malformed/failure table for the new logic is in
  `TestScreenshot` (missing tools, nonzero exits, exit-0-no-
  file). No new endpoint, so no endpoint test owed.
- No duplicated blocks; no stale comments left in touched
  areas (`allow_remote: false` "(default)" → "(the shipped
  value)" in PROTOCOL.md).
- Proof artifacts: `shots/normal-path.xwd` (3 MB intermediate)
  removed; PNGs, `prove_live.py`, and outputs kept (raw
  `*.log` files are gitignored, as elsewhere in `proof/`).

Verdict: no issues found; ready for coordinator gate.
