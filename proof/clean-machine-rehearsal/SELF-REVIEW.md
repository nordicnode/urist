# Self-review — clean-machine-rehearsal pickup (2026-12-11)

Critic pass over the full diff vs main 493a162 (parked commits +
offline pickup), per AGENTS.md pre-push gate. No push/merge by
this track; coordinator owns live rehearsal and merge.

Checked:
- Untrusted input: generate_world `port` type/range validated
  (bool rejected explicitly — bool is an int subclass) before any
  subprocess or partial-region deletion... note: validation runs
  before the reuse check too, so a malformed port fails even on a
  reuse call; deliberate (fail loud on a caller bug).
  embark.py CLI --port/--region/--gen-timeout validated pre-gen;
  NaN timeout rejected via `not > 0`.
- Error paths: EmbarkError for bad port (same channel as missing
  preset/display); parser.error exit 2 for bad CLI args (argparse
  convention, matches dfh.py bad-flags exit).
- Duplication: DFHACK_PORT env-setting now in three launch sites
  (_launch_df, generate_world, generate_scenario/screen_seeds
  launch) — each is one line in an existing env block; no shared
  helper extracted because the env blocks themselves differ
  (display/SDL/deblibs) and already duplicate that shape.
- Stale docs/comments: remote-server.json "shipped" claim was
  wrong (tarball has none) — fixed in SETUP, scripts/embark.py,
  embark.py docstring. generate_scenario's _set_rpc_port comment
  still describes its copied-tree case accurately. SETUP header
  no longer overclaims the rehearsal.
- Offline tests for new behaviour: gen port env (override +
  inherited), malformed port table, malformed CLI table. No new
  public endpoint. Existing generate_world tests (no port) still
  pass — port=None path unchanged except inherited env respected,
  which was already true via dict(os.environ).
- Behaviour change risk: generate_scenario/screen_seeds gens now
  bind their stack port (5002 default) during -gen instead of the
  copied tree's remote-server.json port. Nothing connects to the
  gen DF's RPC; _set_rpc_port still runs before the real launch.
  This removes a collision, cannot create one unless the caller
  passes a port another DF owns — which is the caller's stack
  port by construction.
- Docs literalness: every command/path/port/env var in the
  changed README/SETUP sections checked against argparse/code/
  tarball contents (list in PROOF.md). Remaining unverifiable
  offline: apt package sufficiency on a truly fresh machine
  (proven 2026-12-08 for launch), gen duration, embark nav,
  observe/daemon legs — all in the owed live rehearsal.

Findings fixed in this pass: generate_world port collision,
undocumented daemon --display, XDG state-dir caveat, SETUP
overclaim + cross-ref, README apt-first + stale year, malformed
CLI args. No open findings offline; live leg owed (PROOF.md).
