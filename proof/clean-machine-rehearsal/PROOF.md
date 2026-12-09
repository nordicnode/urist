# Clean-machine rehearsal — proof (PARKED at wind-down, 2026-12-08)

State: docs/code fixes committed and suite-green; the after-rehearsal
was stopped mid-world-gen by Mikey's wind-down order. The embark ->
observe -> daemon health/snapshot leg is NOT yet proven end to end.
Exact next step at the bottom.

Scratch: display :134, RPC 5033, HTTP 8809 (all free before/after).
Clones under `scratch/rehearsal-before/` and `scratch/rehearsal-after/`
in this worktree (gitignored, left in place).

## Before (origin/main 5e1f2e8, fresh clone, README as written)

- Clone + `python3 -m venv .venv` + pip install: OK (protobuf 7.36.2).
- Fresh clone already contains both DF/DFHack tarballs in
  `third_party/downloads/` (tracked in git, checksums match SETUP.md
  table exactly) — docs never said so; SETUP told you to re-download,
  via `gh` (undocumented auth) for DFHack.
- README Quickstart then said "put a DF install in third_party/…
  observe the fort": no Xvfb, world-gen, embark, or game-launch step
  before observe. `dfh-observe.py` with nothing running: rc=1,
  `could not connect to DFHack RPC … Connection refused` (run against
  scratch port 5033; the documented default 5000 is whatever DF is
  already on the machine).
- `dfh.py start` with no game: rc=1, daemon log `failed to start:
  could not connect to DFHack RPC … Connection refused`. Honest
  failure, but README documented neither this, the state dir
  (`~/.config/df-agent-harness`), the token, nor health/snapshot.
- SETUP.md hardcoded `~/workspace/df-agent-harness` paths (README
  clones into `urist/`), told you to stop DF with
  `pkill -9 -x Dwarf_Fortress` (contradicts AGENTS.md kill-by-PID),
  omitted git/python3-venv/xvfb/curl from apt list, gave checksums
  with no verify step, and described stale state (region1, "no
  embark yet") as current. Test invocation existed only in
  AGENTS.md; requirements.txt mixes runtime+dev unexplained.
- README Status stale (S2 "year 334", old model/provider, diary
  claim). Wiki leg was already honest (503 WIKI_UNAVAILABLE).

## Fixes (commit 6a25fb8 + apt-update line in the parked commit)

- README Quickstart: bundled tarballs, install commands, Xvfb,
  `embark.py --full` (gen+embark, slow-gen warning), observe,
  daemon start, health (no auth), status, snapshot with token,
  state dir, stop-by-PID warning, wiki-optional note, exact offline
  test invocation. Status updated (S2 year 340, no stale claims).
- SETUP.md: clone-relative paths, bundled-tarballs-first with curl
  fallback URLs for both + `sha256sum -c` verify step, full apt
  list incl. `apt-get update` (found necessary live: empty lists ->
  "Unable to locate package"), libgtk t64 = Ubuntu 24.04 note,
  kill-by-PID stopping, 2026-11-25 region1 labelled historical,
  First-fort / daemon-health-snapshot / tests sections,
  requirements runtime-vs-dev note.
- Code: `scripts/embark.py --full` launched DF without DFHACK_PORT,
  so any `--port` other than the fresh-install default 5000 waited
  forever; now sets DFHACK_PORT + SDL_VIDEODRIVER=x11 + TERM, with
  offline test `test_embark_script_launch_sets_rpc_port_env`.
  `--gen-timeout` added (default 7200s; generate_world's 1800s cap
  cannot finish a full-history SMALL REGION gen).

## After (fresh clone of track branch, new docs, scratch ports)

- Clone, venv, pip: OK. `sha256sum -c`: both OK.
- DF install from bundled tarballs exactly as documented: OK
  (`[SOUND:NO]` applied, dfhack/dfhack-run present).
- First embark attempt failed rc=127: `libSDL-1.2.so.0: cannot open
  shared object file` — this VM had none of the documented apt libs
  (it normally uses extracted deblibs). Installed exactly the
  documented apt list (after `apt-get update`): OK, libSDL/libGLU
  present. This proves the apt list is load-bearing and sufficient
  for launch; docs now say to run it first.
- Xvfb :134 + `embark.py --df-dir third_party/df_47_05 --display :134
  --port 5033 --region 1 --full`: world gen started and ran
  (seed 20261128, SMALL REGION) until wind-down killed it at
  ~12 min wall / 9m19s DF CPU. Gen not finished, no embark, so
  observe/health/snapshot against the rehearsal fort are unproven.
- Finding while tearing down: the `-gen` DF process listens on RPC
  5000 regardless of `--port` (generate_world sets no DFHACK_PORT),
  so teardown_scratch refused (rc=3, "listens on TCP 5000 (live
  stack)"). Harmless on a clean machine, but on a machine with a
  live fort the gen DF would collide with it. Fix candidate:
  set DFHACK_PORT in generate_world's env like _launch_df now does.

## Suite / lint

- Exact AGENTS.md offline invocation: **7784 passed, 2 skipped,
  13 deselected, 1758 subtests, rc=0** (401.96s, run during gen).
- ruff on changed Python: clean.

## Teardown

- Recorded stack.json (:134/5033/8809, df 5496, xvfb 5466).
- teardown_scratch teardown: rc=3 refused (gen DF on 5000, above) —
  nothing killed by the tool.
- Manual kill by PID after cwd check
  (`/proc/5496/cwd` -> scratch rehearsal df_47_05): DF and Xvfb
  gone, ports 5000/5033/8809 free, display socket gone. No daemon
  was ever started in the after leg. S2 untouched.

## Exact next step (Mikey's local AI)

1. In a fresh clone of this branch, follow README Quickstart
   literally (apt list first), let `embark.py --full` finish gen
   (~1h on slow CPU; or `--preset "SMALLER REGION"` for a faster,
   unproven-profile gen), then run the documented observe +
   `dfh.py start` + health + snapshot commands and record output.
2. Consider the generate_world DFHACK_PORT fix above + test.
3. Then this proof can drop PARKED and the track can merge.
