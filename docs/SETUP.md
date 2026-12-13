# DF Agent Harness — Environment Setup (DF 0.47.05 + DFHack)

First verified end-to-end 2026-11-25. A clean-machine rehearsal
(clean directory, only these steps: install from the bundled
tarballs -> embark -> observe -> daemon -> first decisions) was
run end to end 2026-12-13 (see proof/clean-machine-rehearsal/PROOF.md). All paths
below are relative to the clone root (the directory containing
`README.md`), wherever you cloned it. DF 0.47.05 is pinned — never
upgrade to 50.x for this project.

## Versions

| Component | Version | Notes |
|---|---|---|
| Dwarf Fortress | **0.47.05** (Linux, 64-bit) | Bay 12 download below |
| DFHack | **0.47.05-r8** (release, 2022-12-02) | Newest stable built for 0.47.05; r9 does not exist. r5/r6/r7 also exist but are older. |
| Xvfb display | `:99`, 1024x768x24 | `/usr/bin/Xvfb` |

## Downloads (exact URLs + checksums)

| File | URL | Size | SHA-256 |
|---|---|---|---|
| `df_47_05_linux.tar.bz2` | https://www.bay12games.com/dwarves/df_47_05_linux.tar.bz2 | 12,725,420 | `ac74a6dbb7d7d9621f430405080322ab50c35f6632352ff2ea923f6dc5affca3` |
| `dfhack-0.47.05-r8-Linux-64bit-gcc-7.tar.bz2` | https://github.com/DFHack/dfhack/releases/download/0.47.05-r8/dfhack-0.47.05-r8-Linux-64bit-gcc-7.tar.bz2 | 18,139,358 | `2eab7ca38a25eb15e6b2f1005a44968d58fae53f618ea9e4a31e1cd74d31926f` |

**You normally do not download these at all.** Both tarballs are
tracked in git under `third_party/downloads/`, so a fresh clone
already has them (about 30 MB of the clone). The URLs above are the
fallback if they are ever missing; plain `curl` works for both —
the GitHub CLI (`gh release download`) also works but needs `gh`
installed and authenticated, so it is not the documented route.

Verify whichever copies you use before extracting:

```sh
cd third_party/downloads
sha256sum -c <<'EOF'
ac74a6dbb7d7d9621f430405080322ab50c35f6632352ff2ea923f6dc5affca3  df_47_05_linux.tar.bz2
2eab7ca38a25eb15e6b2f1005a44968d58fae53f618ea9e4a31e1cd74d31926f  dfhack-0.47.05-r8-Linux-64bit-gcc-7.tar.bz2
EOF
cd ../..
```

Why the gcc-7 64-bit build: the DF Linux binary (`libs/Dwarf_Fortress`) is a
64-bit ELF, so the 64-bit DFHack build is the match; gcc-7 is the build for
modern distros (gcc-4.8 is the legacy alternative in the same release).

## System packages (apt)

```sh
sudo apt-get update
# The harness itself: git, Python 3.12 with venv, and Xvfb for the
# headless display. Without python3-venv, `python3 -m venv .venv`
# fails; without xvfb there is no display for the game.
sudo apt-get install -y git python3 python3-venv xvfb curl xdotool
# The libraries DF actually needs at launch:
sudo apt-get install -y libsdl1.2debian libsdl-image1.2 libsdl-ttf2.0-0 libgtk2.0-0t64
sudo apt-get install -y libglu1-mesa libgl1          # libGLU.so.1 missing without this
# xdotool above is required, not optional: the embark driver sends
# its pre-game keystrokes with it. Screenshot tools (optional):
sudo apt-get install -y x11-apps imagemagick
```

Package names above are Ubuntu 24.04. On older Ubuntu/Debian the
GTK package is `libgtk2.0-0` (no `t64` suffix); everything else is
the same. Python must be 3.12 (`python3 --version`).

Installed versions observed: libsdl1.2debian 1.2.68-2, libsdl-image1.2
1.2.12-13build4, libsdl-ttf2.0-0 2.0.11-6, libgtk2.0-0t64 2.24.33-4ubuntu1.1,
libglu1-mesa 9.0.2-1.1build1.

## Install from scratch

Clone first (`git clone https://github.com/nordicnode/urist.git`,
then `cd urist` — after the apt list above, which provides git).
From the clone root. The tarballs are already in
`third_party/downloads/` (see above); only download if they are
missing:

```sh
# Only if third_party/downloads/ is empty:
mkdir -p third_party/downloads
curl -fL -o third_party/downloads/df_47_05_linux.tar.bz2 \
  https://www.bay12games.com/dwarves/df_47_05_linux.tar.bz2
curl -fL -o third_party/downloads/dfhack-0.47.05-r8-Linux-64bit-gcc-7.tar.bz2 \
  https://github.com/DFHack/dfhack/releases/download/0.47.05-r8/dfhack-0.47.05-r8-Linux-64bit-gcc-7.tar.bz2
# then run the sha256sum -c check above

cd third_party
# NOTE: use --no-same-owner — the tarball stores uid/gid 1000 and plain tar
# fails with "Cannot change ownership" errors otherwise (files still extract).
tar --no-same-owner -xjf downloads/df_47_05_linux.tar.bz2
mv df_linux df_47_05
tar --no-same-owner -xjf downloads/dfhack-0.47.05-r8-Linux-64bit-gcc-7.tar.bz2 -C df_47_05

# Known fix (also done automatically by the ./dfhack launcher, which renames
# the file to libstdc++.so.6.backup — deleting outright is equivalent here):
rm df_47_05/libs/libstdc++.so.6 df_47_05/libs/libgcc_s.so.1

# Silence sound for headless runs (avoids audio-device errors):
sed -i 's/^\[SOUND:YES\]/[SOUND:NO]/' df_47_05/data/init/init.txt
cd ..
```

`third_party/df_47_05/` is gitignored (see `.gitignore`);
`third_party/downloads/` is tracked on purpose.

Python side, from the clone root:

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

`requirements.txt` mixes one runtime dependency (`protobuf`, the
only thing the harness itself needs) with dev tools (`pytest`,
`ruff`, `grpcio-tools` for regenerating the protobuf stubs).
Installing all of it is the documented route; a runtime-only
install needs just the `protobuf` line.

## Launching headless (Xvfb)

```sh
# Start the virtual display once (left running on :99 after setup):
Xvfb :99 -screen 0 1024x768x24 >/tmp/xvfb99.log 2>&1 &

# IMPORTANT: launch with ./dfhack, NOT ./df.
# ./df runs vanilla DF; ./dfhack sets LD_PRELOAD=./hack/libdfhack.so,
# which is what loads DFHack. (First attempt with ./df ran fine but
# dfhack-run could not connect — no DFHack loaded.)
cd third_party/df_47_05
DISPLAY=:99 ./dfhack
```

DF plays an intro movie (~30 s) before the main menu. `stderr.log` in the
DF dir shows `DFHack is ready. Have a nice day!` and
`DFHack version 0.47.05-r8 (release) on x86_64`.

Stopping: DF ignores SIGTERM, so it needs SIGKILL — but kill it
**by PID, never by process name**. `pkill -9 -x Dwarf_Fortress`
matches every DF on the machine and will kill a fort you meant to
keep (it has done exactly that here). Find the PID, confirm its
working directory is the install you mean to stop, then kill it:

```sh
ls -l /proc/<pid>/cwd    # must point at your third_party/df_47_05
kill -9 <pid>
```
`export TERM=xterm` before launching avoids a harmless `tput: No value for
$TERM` warning from the launcher script.

## DFHack remote access

No config change is needed. The remote server is built into DFHack core and
auto-starts on **TCP 5000** (localhost only; the tarball ships no
`dfhack-config/remote-server.json` — 5000 is DFHack's built-in
default, overridable with the `DFHACK_PORT` env var or by writing
that file as `{"allow_remote": false, "port": 5000}`). If you
write that file (e.g. to move a
scratch copy to another port), keep **both** keys: a file missing
`allow_remote` aborts DF at startup (`Json::throwLogicError` from
`asBool()`); there is no per-key default. (Deleting the file
entirely is safe — DF falls back to the defaults above.)
Docs: `hack/docs/docs/dev/Remote.txt`.

Verify while the game is running (at the main menu is fine):

```sh
cd third_party/df_47_05
./dfhack-run ls                       # lists all DFHack commands
./dfhack-run lua 'print("PROBE-OK df="..dfhack.getDFVersion().." dfhack="..dfhack.getDFHackVersion())'
# => PROBE-OK df=v0.47.05 linux64 dfhack=0.47.05-r8
```

Quoting gotcha: `dfhack-run` takes the command as argv[1] and the rest as
separate args, and DFHack's `lua` command treats its argument as raw Lua
code. So pass the Lua snippet as a **separate quoted argument**
(`dfhack-run lua 'print(...)')`. Passing one combined string
(`dfhack-run 'lua print(...)'`) fails with "not a recognized command", and
`lua -e '...'` / `lua /path/script.lua` fail with Lua syntax errors
(`-e` and `/` are not valid Lua).

Port check observed: TCP port 5000 in state `0A` (LISTEN) while DF runs.

## First fort (generate + embark)

The documented route to a playable fort is the embark driver. It
generates a seeded world, launches the game on your Xvfb display,
navigates to the embark screen, picks a site matching the built-in
profile, embarks, and leaves the fort paused and quicksaved:

```sh
Xvfb :99 -screen 0 1024x768x24 &
.venv/bin/python scripts/embark.py --df-dir third_party/df_47_05 \
    --display :99 --port 5000 --region 1 \
    --preset "SMALL REGION 250Y" --full
```

Defaults: seed 20261128, preset `SMALL REGION` (65x65, full
1050-year history — that seed is known to give the profile plenty
of matching sites). The quickstart passes `SMALL REGION 250Y`
instead: the same world with 250 years of history, which generates
far faster, and the same seed gives the profile plenty of matching
sites there too (44 measured live, 2026-12-05). The stock
`world_gen.txt` does not define that preset; `generate_world`
appends the preset block itself when it is asked for, so no manual
edit is needed (and DF never silently falls back to its default
parameter set). World generation is still the slow step: the
full-history preset takes over an hour on a slow CPU
(`--gen-timeout` defaults to 7200 s). `--port` is the
DFHack RPC port the game will listen on; the driver passes it to
the game (as `DFHACK_PORT`, for both the `-gen` process and the
launched fort), so any free port works and the gen never squats
on the fresh-install default 5000. See `docs/EMBARK.md` for how it
works. The manual route below is kept for generating a world
without embarking.

## World generation (small world, manual)

The stock `SMALL REGION` preset (`data/init/world_gen.txt`, 65x65) has
`END_YEAR:1050` — on this VM (~1.5 CPU share) history advances at roughly
8 years/minute, so a full run would take ~2 hours. Instead, generate with
`-gen` and finish the history early:

```sh
cd third_party/df_47_05
DISPLAY=:99 ./dfhack -gen 1 20261125 "SMALL REGION"
# While history is running the screen says "Enter or ESC to pause/finish".
# There is no window manager under Xvfb, so xdotool windowactivate fails;
# send keys directly to the DF window:
WID=$(DISPLAY=:99 xdotool search --name "Dwarf Fortress" | head -1)
DISPLAY=:99 xdotool key --window "$WID" Return   # pauses; prompt appears:
#   u: Use the world as it currently exists / c: Continue / a: Abort
DISPLAY=:99 xdotool key --window "$WID" u        # finalize + save + quit
```

Observed run: paused at **Year 306** (38,725 historical figures, 400,017
events), then "Save World / Offloading units..." and the process exited
cleanly. Total wall time ~15 minutes (mostly history sim).

### Generated world (the 2026-11-25 verification run — historical)

- Save dir: `third_party/df_47_05/data/save/region1/` (42 MB;
  `world.dat` 27 MB, sha256 prefix `3f366a1f6b37b79f`)
- World shown in-game as **"Mitom Kodor, Folder: region1"** (gen screen
  called the planet "The Planets of Dawning"; a dwarven site in it is
  "Asteshzin, The Ivory Mountain")
- Seed: `20261125`, preset `SMALL REGION`, history stopped at year 306
- `-gen` exports in the DF dir root:
  `region1-00306-01-01-world_map.bmp`,
  `region1-00306-01-01-detailed.bmp`,
  `region1-00306-01-01-world_history.txt`,
  `region1-00306-01-01-world_sites_and_pops.txt`,
  `region1-world_gen_param.txt`
- Reproducing it exactly: delete `data/save/region1` and re-run the `-gen`
  command above with the same seed; the early-finish year will differ
  (depends on when you press Return), which is fine — any year ≥ ~100 is
  plenty of history for harness work.

That world was a setup-verification artefact, not a fort to play.
For a playable fort, generate and embark in one step with
`scripts/embark.py --full` (see "First fort" above) — embarking has
been automated since 2026-11-27.

### Scenario generation (benchmark worlds)

The benchmark scenarios (S1–S6, `scenarios/scenarios.json`) are
generated by `scripts/generate_scenario.py` on a disposable copy of
the DF install, so a gen never touches the main fort. Set it up:

```sh
mkdir -p scratch && cp -r third_party/df_47_05 scratch/scenario-gen-df
mkdir -p scratch/scenario-gen-df/data/save
```

`scratch/` is gitignored and absent in a fresh clone, so the first
`mkdir` is required before the copy. `data/save` does not exist in a
freshly extracted DF copy (DF creates it on first launch); the
script tolerates a missing save dir, but the world needs somewhere
to land. Then, on its own Xvfb display (`:97`):

```sh
Xvfb :97 -screen 0 1024x768x24 &
SDL_VIDEODRIVER=x11 TERM=xterm .venv/bin/python scripts/generate_scenario.py \
  --scenario S2 --region 7 --generation 1 --timeout 7200
```

The script sets `SDL_VIDEODRIVER=x11` in the DF launch env itself
(unless already set): SDL2 prefers the Wayland driver when
`WAYLAND_DISPLAY` is set and ignores `DISPLAY`, so on a Wayland
desktop the DF window would otherwise open on the real screen
instead of the Xvfb display. Seed screening (`scripts/screen_seeds.py`,
250y worlds) runs first for each scenario; the registry seed is
accepted only after a full-history gen 1 + gen 2 agree.

## What was verified (2026-11-25, observed output)

1. DF 0.47.05 launches under Xvfb and reaches the main menu — screenshot
   `docs/main-menu.png` shows "DFHack 0.47.05-r8", "Slaves to Armok: God of
   Blood / Chapter II: Dwarf Fortress", v0.47.05.
2. DFHack loads: `stderr.log` contains `DFHack version 0.47.05-r8 (release)
   on x86_64`.
3. DFHack remote works at the main menu: TCP 5000 LISTEN, `dfhack-run ls`
   returns the command list, `dfhack-run lua 'print(...)'` returns
   `PROBE-OK df=v0.47.05 linux64 dfhack=0.47.05-r8`.
4. Small world generated and saved as `region1` (42 MB); re-launched DF,
   Start Playing lists "Mitom Kodor, Folder: region1" — screenshot
   `docs/world-select.png`.
5. Screenshot method for later phases: `DISPLAY=:99 xwd -root -silent
   -out /tmp/x.xwd && convert /tmp/x.xwd out.png`; keystrokes via
   `xdotool key --window <wid> <key>` (no WM, so `windowactivate` fails).

## Daemon, health, and first snapshot

The daemon needs the game already running (fort loaded, DFHack RPC
reachable); if it is not, `dfh.py start` fails and the reason lands
in the state dir's `daemon.log`. Pass `--display` on the first
start: it is persisted to `config.json`, and a daemon that has
never been told its display starts fine but its planner/UI actions
fail with "no display configured" instead of guessing one.

```sh
.venv/bin/python scripts/dfh-observe.py --port 5000 --format text
.venv/bin/python scripts/dfh.py start --display :99   # HTTP 127.0.0.1:8765
curl http://127.0.0.1:8765/v1/health           # no auth needed
.venv/bin/python scripts/dfh.py status
curl -H "Authorization: Bearer $(cat ~/.config/df-agent-harness/token)" \
    http://127.0.0.1:8765/v1/snapshot
.venv/bin/python scripts/dfh.py stop
```

State (config.json, token at mode 0600, journal.db, daemon log,
pid file) lives in `~/.config/df-agent-harness/` by default (or
`$XDG_CONFIG_HOME/df-agent-harness/` when that is set); pass
`--state-dir DIR` (and `--port` / `--df-port` / `--display`) to run
a second, independent stack. Every route except `/v1/health`
requires the bearer token from `<state-dir>/token`.

The defaults above are HTTP 8765 and DFHack RPC 5000; a second
stack beside an existing fort must pick free ports (and a free
display) and pass them to every command.

Fresh-clone defaults: the daemon decides with the rule engine
(`"decider": "rule"`) and its loop starts unpaused, so the fort
plays immediately. For model decisions, put a FreeInference API
key at `~/.freeinference/api_key.txt` (mode 0600), add
`"decider": "llm"` to `config.json`, and restart the daemon —
primary Qwen4 35B A3B (`qwen4-35b-a3b`), fallback DeepSeek V4
Flash, both FreeInference on one shared quota; Free Pi is not in
the live chain. The diary defaults on (`"diary_enabled": true`,
`"diary_writer": "llm"`) and writes via FreeInference at each day
boundary; with no key it records a failure marker per day rather
than an entry. Add `"diary_enabled": false` to `config.json` (and
restart) to pause it — that is how the live fort currently runs.

## Tests

Offline suite (no game needed) — use this exact invocation; the
`-k` list deselects the live classes that live in non-live files,
and a looser filter silently drops real tests:

```sh
.venv/bin/python -m pytest tests/ -q --ignore-glob='tests/*_live.py' \
  -k "not TestBriefingsLive and not TestCatalogLive and not TestDiagnoseLive and not TestSitesLive and not TestTasksLive and not TestWikiLive"
.venv/bin/ruff check src scripts tests   # the CI lint scope;
# `ruff check .` also lints proof/ probe scripts and fails on them
```

The `*_live.py` tests need a running fort and daemon and fail
without them; that is expected, not a regression.

## Wiki export (optional external dependency)

Wiki lookup (`GET /v1/wiki`, the MCP `wiki_search` tool, and the
wiki references on event briefings) shells out to a DF wiki export
that is **not in this repo**: a `dfq.py` query tool plus its SQLite
FTS index (`df-wiki-index.db`), vector index (`df-wiki-vec.db`),
and a `venv/` python with fastembed for the semantic/hybrid modes.
The daemon looks for it at `~/workspace/df-wiki-export` by default;
set `DFH_WIKI_DIR` in the daemon's environment (before it starts —
the path is read at import) when it lives elsewhere.

Without the export the harness still runs: wiki routes answer
`503 WIKI_UNAVAILABLE` naming the missing piece (tool, venv, or
index), briefings carry a `wiki_unavailable` verdict instead of
wiki references, and `mode=search` (FTS only) keeps working when
only the venv/vector index is absent. Nothing silently returns
empty results for a missing export. The offline test suite does
not need the export — it runs against the repo-local fixture in
`tests/fixtures/wiki/`.

## Layout

```
third_party/
  downloads/            # original tarballs (tracked in git)
  df_47_05/             # DF + DFHack install (gitignored)
    df / dfhack         # launchers — ALWAYS use ./dfhack
    dfhack-run          # remote CLI client
    data/save/region<N>/  # generated worlds / forts
docs/
  SETUP.md              # this file
  main-menu.png         # main-menu screenshot (verification evidence)
  world-select.png      # generated world listed in Start Playing
```

## Model presentation

This section is required by the 2026-11-27 presentation constraint
(GOAL.md, coordinator log 2026-11-27 ~17:47 PT): every new system
must state how its information reaches the model, what it costs,
and what it deliberately does not push. The snapshot stays an
index: counts, exceptions, and diffs only, about 4,700 tokens
typical, never a replacement for full state. Budgets hold (target
30K, warning 60K, compaction 100K, hard cap 140K on a 200K
window), enforced by the assembler's token accountant with its
cut order. No system bolts its own dump onto the snapshot.

### Snapshot: nothing from this doc enters it

This doc is the human-facing setup guide: versions, downloads,
system packages, install from scratch, headless launch, DFHack
remote access, world generation, and what was verified. It is
read by the person setting up the harness, not by the playing
model. Nothing from it enters the per-tick snapshot. The model
plays the fort; it never sees how the fort was installed.

**Token cost.** At 7 dwarves and at 50 dwarves alike, this doc
costs 0 tokens in the snapshot: there is nothing to render. The
cost does not grow with population, because nothing is pushed at
any population.

### Query route: none

There is no setup query route. Setup is done once, by a human,
before play. The daemon's health route (GET /v1/health) says
whether the stack is up; it is not a setup route.

### Briefing: none

Setup does not brief. A briefing is for something the model
needs to understand right now during play; setup is over before
play begins.

### Opportunities: none

Setup carries no opportunities entries. The opportunities
section is for facts about the fort the model can act on; an
install step is not one of them.

### What the system deliberately does NOT push, and why

- **Install details.** Versions, URLs, checksums, apt packages,
  and launch commands are human concerns. The model never sees
  them.
- **The verified layout.** The directory layout and the
  verified outputs are operator knowledge. The model sees the
  fort through the API, not the filesystem.
- **World-gen parameters.** The world was generated before play.
  The seed and profile are recorded in the run log for
  reproducibility (EMBARK.md), never presented to the model as
  something to use or change.
