# SELF-REVIEW — dig-ok1-stone (pre-push gate)

Branch `track/dig-ok1-stone`, base `origin/main` `53b7ec7`.
Reviewer = author, re-reading the diff as a critic.
**No `src/`, `scripts/`, or `tests/` code was changed in this
track — the diff is proof scripts + docs only** (4 new files
under `proof/dig-ok1-stone/`, no modifications to existing
files). The gate below therefore covers the new files and
confirms there is no code change to gate.

## Diff contents

- `proof/dig-ok1-stone/start_scratch.py` (new) — scratch DF
  launcher, adapted from the ghost track's proven script.
  Own tree/display/RPC; kills by PID only via
  `reload_fort.kill_df` (cwd-checked); save copied FROM the
  ghost track's scratch copy, never written to; never touches
  `third_party/df_47_05` as a live tree, never the live fort.
- `proof/dig-ok1-stone/probe.py` (new) — HTTP client for the
  scratch daemon (snapshot/dig/journal). Token read from the
  scratch state dir only. No secrets printed.
- `proof/dig-ok1-stone/ground_truth.py` (new) — direct-RPC
  miners/picks/column probes. Retries on RPC-busy; no writes
  except reads. `units.lua` shape handled (dict vs list).
- `proof/dig-ok1-stone/direct_dig.py` (new) — direct `act()`
  dig probe; sanitizes tuple keys before `json.dumps`
  (the exact bug this track found in the HTTP path — the
  probe works around it, does not fix it in `src/`).
- `proof/dig-ok1-stone/PROOF.md` (new) — partial-result
  record; every claim is tied to a live read in the session
  (snapshot text, tile shapes, job dumps, daemon log lines).
  Open items are named as open, not closed.

## Gate checks

- Untrusted input: no new function takes model replies, HTTP
  bodies, or Lua JSON for decisions. The probe scripts parse
  only their own scratch daemon/game responses; malformed
  shapes degrade to prints, never to writes or game actions.
- Error paths: `start_scratch.py` returns nonzero on RPC
  failure / GUARD 1 failure; `direct_dig.py` returns 1 on
  a missing deep-room box. No silent success.
- No duplicated blocks beyond the deliberate ghost-track
  script adaptation (noted in the docstring).
- No stale comments/docs: PROOF.md states PARTIAL up front
  and names the three open items (up-stair stone 0,
  JSON tuple-keys fix, deep_xy-restart hypothesis).
- No new public endpoint: nothing to test offline. No code
  change, so no offline-suite run is owed by this diff;
  PROOF.md says so explicitly rather than claiming a run.
- Root `SELF-REVIEW.md` untouched — this file lives under
  `proof/dig-ok1-stone/` per the brief.
- Process notes: the daemon SIGKILL was by explicit PID
  65959 after `dfh.py stop` hung 180 s and after verifying
  `/proc/65959/cwd` = this worktree; no bare pkill was ever
  issued; the other tracks' stacks (PIDs 48547, 62780,
  64300/64459-adjacent) were never touched. DF 64459's cwd
  verified as this track's scratch dir before any action.
- Live-target turns: none — all live work was on the VM
  scratch fort (:120 / RPC 5020 / HTTP 8805); Mikey's
  machine was asleep throughout and untouched.

## Findings

- None blocking. One correction made during the session:
  `ground_truth.py` initially called a nonexistent
  `DFHackClient.run_helper`; fixed to use
  `actions._run_helper` (the harness's own helper runner).
- The `verify_dig` tuple-key JSON crash is recorded in
  PROOF.md as an open side finding with its fix shape; it
  was deliberately NOT fixed in this track (wind-down: no
  new legs; a `src/` change would need the full offline
  suite + ruff + live re-proof, which the wind-down does
  not allow).

Pre-push review done, no blocking issues.
