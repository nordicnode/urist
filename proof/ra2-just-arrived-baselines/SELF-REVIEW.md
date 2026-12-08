# Self-review — ra2-just-arrived-baselines

Pre-push critic read of the full diff (attention.py, tests,
proof scripts):

- Untrusted input: arrival records/status are Lua-derived.
  `_arrival_age` strict-int checks ticks and years (bool is not
  a tick); malformed values return None = undatable, kept as
  before, never raise. Malformed table in tests (bool/str/None
  tick, str year).
- Error paths: no new raises; describe/build degrade exactly as
  before for undatable records. Future-dated records drop from
  attention but stay in the detector/journal, so a transient
  stale state hiding one is self-healing when state catches up.
- API change: `describe_arrival(year=...)` now means arrival
  year; sole in-repo caller updated, `now_year` appended after
  `count` so positional callers are unaffected. No other caller
  in src/tests/scripts (grep).
- Duplication: one `_arrival_age` used by both window and
  wording; TICKS_PER_YEAR local constant matches clock/store
  (403200) — attention already avoids importing clock at module
  level (deferred imports inside build_attention).
- Residuals, stated: (1) a record with no year (status malformed
  at emission) still ages by bare year_tick and can wrap — no
  year exists to do better with; (2) attention sort is still by
  year_tick, so cross-year cohorts order oldest-first within a
  priority — ordering only, text/window correct; (3) citizens
  arriving while the daemon is down baseline silently
  (citizen_new is diff-only) — pre-existing shape, not RA-2,
  named in PROOF.md map.
- No HANDOVER/README/docs change: behaviour fix to match the
  already-documented wording; README freshness unaffected.
- Proof scripts: scratch-only ports/display, kill by PID with
  cmdline check in demo restart leg, teardown via recorded
  stack.json rc 0.

Verdict: no blocking issues.
