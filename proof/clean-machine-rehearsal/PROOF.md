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

## Offline pickup (2026-12-11, rebased onto main 493a162)

Rebased clean (no conflicts) onto 493a162; proof files kept.
Offline only — no DF/daemon/scratch started in this phase, so no
scratch stack exists to tear down. Critic review of the diff
against the code found and fixed:

- **generate_world DFHACK_PORT collision (the parked finding),
  fixed at the root.** `generate_world` now takes `port=` and
  hands it to the -gen DF as `DFHACK_PORT`, overriding the
  install's `dfhack-config/remote-server.json`, DFHack's built-in
  5000 (the tarball ships no such file — SETUP.md claimed it did;
  corrected), and any inherited `DFHACK_PORT`. All three CLI
  callers pass their stack port: `scripts/embark.py --port`,
  `generate_scenario.py --port`, `screen_seeds.py` port. With
  `port=None` an inherited `DFHACK_PORT` is respected (documented;
  callers beside another DF must pass `port`). Malformed ports
  (0/-1/65536/str/float/bool) raise EmbarkError before -gen runs.
- **Daemon `--display` was never documented.** README/SETUP ran
  bare `dfh.py start`: the daemon starts, but with no display ever
  persisted its planner/UI actions fail "no display configured"
  (daemon.py). Both docs now start with `--display :99` and say
  it persists to config.json. Also documented: state dir is
  `$XDG_CONFIG_HOME/df-agent-harness/` when that is set (token
  path in the curl examples assumes it is not), and RPC-unreachable
  start failure reason lands in `daemon.log` (not "fails fast and
  says so" on stdout).
- SETUP header overclaimed the 2026-12-08 rehearsal as re-run;
  now states embark->observe->daemon is not yet re-proven.
  "First fort" cross-ref direction fixed (above, not below).
  Clone step added to SETUP; README quickstart now says install
  the apt list first. README Status dropped the unverifiable
  "now in year 340".
- `scripts/embark.py` rejects malformed `--port` (outside
  1..65535), `--region` (<1), `--gen-timeout` (<=0/NaN) with
  exit 2 before any gen or RPC wait.

Literal doc-vs-code verification (offline): tarballs tracked in
git, sha256sums match SETUP table exactly, tarball contents
contain `df_linux/libs/libstdc++.so.6`, `libgcc_s.so.1`,
`data/init/init.txt`, `dfhack`, `dfhack-run` (and no
remote-server.json); clone URL matches origin; embark defaults
(seed 20261128, SMALL REGION, --gen-timeout 7200) match argparse;
dfh-observe `--port/--format text`, dfh `--state-dir/--port/
--df-port/--display`, defaults HTTP 8765 / DF 5000, token 0600,
health unauthenticated, m1_driver `--provider/--model`,
`DFH_WIKI_DIR` + 503 WIKI_UNAVAILABLE, requirements runtime/dev
split, .gitignore `third_party/df_47_05/`, generate_scenario
defaults (:97/5002/scratch/scenario-gen-df) — all match.

Tests: focused `tests/test_embark.py` 72 passed (16 new:
gen port env override/inherited, 6 malformed ports, 8 malformed
CLI arg sets); ruff clean on changed Python. Full offline suite
(exact AGENTS invocation, DFH_WIKI_DIR=/nonexistent): 7816 passed, 2 skipped, 13 deselected, 1770 subtests, rc=0 (363s).

## Live rehearsal still owed (coordinator, VM scratch, serial)

Not proven: embark -> observe -> daemon end to end from a fresh
clone following only README/SETUP. Exact steps, on free scratch
display/ports/state-dir (record stack.json first per AGENTS.md;
never :99/5000/8766 or the live state dir):

1. Fresh clone of this branch tip into scratch; follow README
   Quickstart literally, substituting scratch display/port for
   :99/5000 in the Xvfb, embark, observe, and dfh commands
   (`dfh.py start --display :<n> --port <http> --df-port <rpc>
   --state-dir <scratch state>`). Time each leg; world gen
   (`--full`, SMALL REGION full history) is the long pole
   (~1h+ on this VM; --gen-timeout default 7200 s). During gen,
   confirm the -gen DF listens on the scratch RPC port, NOT 5000
   (the fix above; teardown_scratch must not refuse it).
2. After embark: fort paused in fortress mode, quicksaved
   (embark.py output). Run documented observe
   (`dfh-observe.py --port <rpc> --format text`) — record output.
3. `dfh.py start --display :<n> ...` as above; then
   `curl /v1/health` (no auth), `dfh.py status --state-dir ...`,
   authed `curl /v1/snapshot` with the scratch token. Record all.
4. `dfh.py stop --state-dir ...`; teardown_scratch teardown;
   verify PIDs gone, ports/display free; append results here and
   drop PARKED only when 1-3 pass as documented.

## Rebase onto main 932b83e (2026-12-11, offline only)

Rebased 23b93b2 (3 commits, base 493a162, 60 behind) onto main
932b83e. One conflict, twice: README Status — main's current
decider (Qwen4 35B A3B primary, DeepSeek V4 Flash fallback, both
FreeInference, shared quota; Free Pi out) merged with the branch's
S2/S1/S3 fort history, stale year dropped. No scratch DF/daemon/
Xvfb started this phase (trade track holds the scratch slot), so
no scratch stack exists to tear down.

Doc-vs-code audit against current code found and fixed:

- README/SETUP never documented fresh-clone daemon defaults:
  decider `"rule"` (daemon.py default), loop unpaused, diary on
  (`diary_enabled`/`diary_writer: "llm"`, writes via FreeInference
  at day boundary, failure marker with no key). Both now state
  them, how to enable the model decider (`~/.freeinference/
  api_key.txt` 0600 + `"decider": "llm"` in config.json + restart;
  qwen4-35b-a3b primary / deepseek-v4-flash fallback), and how to
  pause the diary (`"diary_enabled": false`, as the live fort
  runs). README's model paragraph pointed at m1_driver
  --provider (whose default is still Free Pi); now names the
  daemon loop as live and m1_driver as the separate older loop.
  `--display` start, ports 8765/5000 defaults, and second-stack
  port/display substitution were already documented and verified
  against dfh.py/embark.py (unchanged since 493a162 except dfh
  health-ready wait).
- SETUP told fresh clones to run `ruff check .`, which fails
  (42 errors in proof/ probe scripts, inherited from main). CI
  runs `ruff check src scripts tests`; SETUP now says that.
- **install-supervisor tests were not hermetic** (found by the
  suite below): TestInstallSupervisorStep2 never seamed
  URIST_STATE_DIR/URIST_SAVE_DIR, so install-supervisor.sh read
  the real S2 live-save pointer against the checkout's saves —
  green only in the main checkout, exit 7 in any worktree or
  fresh clone. Fixed at the root in the test (empty temp state/
  save dirs = documented offline pre-flight skip; no guard
  weakened). A fresh clone's offline suite now passes this file.

Verification: focused tests/test_embark.py 72 passed;
tests/test_install_supervisor.py + TestStalePid 23 passed;
ruff check src scripts tests clean. Full offline suite (exact
AGENTS.md invocation, DFH_WIKI_DIR=/nonexistent): first run
8127 passed / 9 failed (8 install-supervisor above + 1
test_dfh stale-pid, which passes focused — live-daemon pid churn
under load); after the hermetic fix, **8136 passed, 2 skipped,
13 deselected, 1843 subtests, rc=0** (349s).

## Live rehearsal sequence (ready to run when coordinator frees a slot)

Scratch-only substitutions from the README literal text, recorded
up front: free display :<D>, RPC <R>, HTTP <H>, state dir <S>
(never :99/5000/8766 or the live state dir); apt list already
installed on this VM (record, don't reinstall); diary paused in
the scratch config (below) so the rehearsal makes no provider
calls — decider stays the documented rule default.

```sh
# 0. Pick free D/R/H; confirm free (ss -ltn, ls /tmp/.X11-unix).
# 1. Fresh clone of this branch tip; follow README Quickstart.
git clone ~/workspace/df-agent-harness scratch/rehearsal-live/urist
cd scratch/rehearsal-live/urist
git checkout track/clean-machine-rehearsal
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cd third_party
tar --no-same-owner -xjf downloads/df_47_05_linux.tar.bz2
mv df_linux df_47_05
tar --no-same-owner -xjf downloads/dfhack-0.47.05-r8-Linux-64bit-gcc-7.tar.bz2 -C df_47_05
rm df_47_05/libs/libstdc++.so.6 df_47_05/libs/libgcc_s.so.1
sed -i 's/^\[SOUND:YES\]/[SOUND:NO]/' df_47_05/data/init/init.txt
cd ..
# 2. Display + embark --full (long pole: ~1h+ world gen).
Xvfb :<D> -screen 0 1024x768x24 &
.venv/bin/python scripts/embark.py --df-dir third_party/df_47_05 \
    --display :<D> --port <R> --region 1 --full
#    During gen: -gen DF must listen on <R>, NOT 5000 (ss -ltnp).
#    Record stack.json (teardown_scratch record) once DF/Xvfb PIDs
#    are known; daemon PID added after step 4 (re-record).
# 3. Documented observe (fort paused, fortress mode, quicksaved).
.venv/bin/python scripts/dfh-observe.py --port <R> --format text
# 4. Daemon: scratch state dir, diary paused before first start.
mkdir -p <S> && printf '{"diary_enabled": false}\n' > <S>/config.json
.venv/bin/python scripts/dfh.py start --display :<D> \
    --port <H> --df-port <R> --state-dir <S>
curl http://127.0.0.1:<H>/v1/health
.venv/bin/python scripts/dfh.py status --state-dir <S>
curl -H "Authorization: Bearer $(cat <S>/token)" \
    http://127.0.0.1:<H>/v1/snapshot
#    Expect: health ready, snapshot of the embarked fort; loop
#    unpaused by default, so tick advances between snapshots.
# 5. Stop + teardown, verify PIDs gone and D/R/H free.
.venv/bin/python scripts/dfh.py stop --state-dir <S>
.venv/bin/python scripts/teardown_scratch.py teardown \
    --stack <scratch dir>/stack.json
```

Append timings/outputs here; drop PARKED only when steps 1-5
pass as documented.
