# rr3-5-remainder2 — pre-push self-review

Re-read the full diff as critic before push.

- Untrusted input: net threading (ghost_name,
  engraved_slabs, slab_site, logged/reachable) is
  type-checked or fails closed inside the helpers'
  reads; engraved_slabs validated `type is int` in the
  net (the helper's `> 0` read assumes decide()'s typed
  int); each family isolated in try/except so a
  malformed input degrades to that family staying out,
  never a dead tick. Pinned by
  MalformedInputTests.
- 1d prior list: the net passes `claimed` (model + net
  rows so far) where decide() passes its own list. A
  model brew with a survival goal_key makes 1d abstain
  entirely instead of falling through to gather — same
  outcome as suppression (the model already ordered the
  survival job); a model brew under an llm: key is
  suppressed by family. No double-fire either way.
- Guard boost: guard_reason captured from the 1e0
  family even when the log row itself is blocked or
  suppressed — matches the old net, where the boost was
  computed independently of any log. Relief boost
  unchanged.
- Log volume: 1d2/1e0/1d-held logs journal per model
  tick exactly as per rule tick (no new rate limit
  invented); 1e3 blocked log rate-limited by tick()'s
  existing logged set off the merged list. This is the
  distress precedent, stated in code and proof.
- decide() parity: scripted full-output comparison vs
  origin/main over 8 staged states identical; existing
  LP-21/VG-14/VG-34/VG-35b suites green. The extraction
  moved comments with the blocks; decide() keeps pointer
  comments, no stale rule text left behind. Net
  docstring updated to name the extremis band.
- Error paths: family try/except mirrors the
  trend/death/distress/hospital block; dig_gate failure
  degrades the slab diagnosis to no-plan, never raises.
- No new public endpoint; offline tests hit the net
  directly (24 tests).
- Live proof honesty: 1e3 blocked log and 1d cook/
  gather branches offline-pinned only, named in PROOF;
  staging (Lua placement/suspend/stress/drink metering/
  blood) disclosed per leg.

Findings: none blocking. Pre-push review done.
