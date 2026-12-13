<p align="center">
  <img src="assets/logo.png" alt="Urist logo: a dwarf face from Kruggsmash's Dwarf Fortress tileset" width="220">
</p>

<p align="center"><sub>Logo glyphs from <a href="https://i.imgur.com/SVAmWwD.png">Kruggsmash's tileset</a>; built by <code>assets/build-logo.py</code>.</sub></p>

# Urist

Urist lets an AI play Dwarf Fortress fortress mode. It reads the fort's
state, turns it into structured JSON and readable text, lets the AI act
through an API, and reports events as they happen. The AI has no vision
and no keystrokes: everything goes through the harness.

Pinned to **Dwarf Fortress 0.47.05** with **DFHack 0.47.05-r8**.

## What it does

- **Observe** — the full fort as JSON and readable text: dwarves, stocks,
  buildings, jobs, reports, map, designations.
- **Act** — dig, chop, gather, build, manager orders, labors, drain a
  flood. Every action is checked before and after it runs.
- **Events** — a watcher inside the game fires on deaths, job completions,
  reports, invasions, and arrivals, and streams them to the AI.
- **Plan** — a daemon drives the loop tick after tick, and every decision
  is journaled with its reason and outcome.
- **Decisions page** — every decision the loop makes, in plain English, at
  `GET /v1/decisions.html`.
- **Spectator dashboard** — the fort at a glance (stocks, attention, events,
  dwarfs) at `GET /v1/spectator.html`. Read-only snapshot page, refresh to
  update.
- **Wiki lookup** — the AI can ask the Dwarf Fortress wiki during a run.
- **Embark** — seeded world generation to a verified fort
  (`scripts/embark.py`, `docs/EMBARK.md`).
- **Scoring** — runs are scored on survival, lives, wealth, needs, growth,
  competence, and threats (`docs/SCORING.md`).
- **MCP server** — the same API as six tools (observe, act, query, catalog,
  wiki_search, journal) over stdio (`docs/MCP.md`).

## How it does it

A daemon owns the game loop: observe, decide, act, verify, repeat. The
model decides every tick; a deterministic rule engine is the fallback
that takes any tick the model fails. Goals are ordered survival first.
The game pauses while the model thinks, then runs until the next tick.

```
+----------------------------+
| DF 0.47.05 + DFHack        |
+-------------+--------------+
              ^
              | DFHack RPC: game state out, actions in
              v
+-------------+--------------+
| Urist HTTP/MCP Daemon      |
+-------------+--------------+
              ^
              | HTTP: snapshot out, decisions in
              v
+-------------+--------------+
| LLM Driver / Rule Fallback |
+----------------------------+
```

The AI never touches the game directly. It has no vision and no
keystrokes: everything goes through the harness API.

## Why it does it

Dwarf Fortress has no API for an AI to play it. Urist is that API — so a
model can actually play the game, models can be run and compared on the
same fort, and a fort can one day play itself end to end with no
intervention. That last part is the goal, and it is not done yet.

## Status

The model plays a live fort: it decides every tick; the rule engine is
only the fallback. The live model is Qwen4 35B A3B through
FreeInference, falling back to DeepSeek V4 Flash, also through
FreeInference (both legs share the one account quota). The live
fort is S2, Mörulethad, an aquifer site. S1 fell in
year 1053: a human invasion and the reanimated dead killed all 20 of
its dwarves. Its replacement, S3, fell the same day in year 677: the
dead rose as zombies and overran the fort.

The model has played a full in-game day end to end before (built a
still, brewed drink that completed and raised drink stock). Trading,
military, traps, and fortress history are written but not yet proven
live.

## S1, the first live fort

![S1 in fortress mode: Dwarf Fortress running under the harness, year 1053, with an announcement up](docs/live-fort.png)

## The model at work

Real decisions from the live journal (S1, all decided by
`llm:deepseek-v4-flash`), from the fight to seal the fort against the
human invasion. Reasons quoted as recorded; failures included.

| # | Reason | Action | Outcome |
| --- | --- | --- | --- |
| 671 | Produce a door item so it can be placed at the entrance to seal the fort against the hostile humans. | `queue_job` | ok — queued make_door x1 on building #14 (jobs [4717]) |
| 672 | Forbid the door item so it stays available for placement at the entrance to seal the fort against the hostiles. | `set_item_forbidden` | failed — item #4717 is not in play |
| 676 | Place a door at a verified furniture site on the main level to seal the entrance against the hostile humans, preventing them from reaching dwarves inside. | `build_furniture` | ok — Door #19 built at [93, 89, 55] |
| 687 | Forbid Door #19 to seal the fort entrance and keep dwarves from going outside toward the hostile at (84,15,z54). | `set_item_forbidden` | failed — item #19 is not in play |
| 692 | Drink is low (16 units) and there are 26 brewable plants and 30 empty barrels; queueing 5 brews at the Still will produce 25 drink, covering the shortage. | `queue_job` | ok — queued brew x5 on building #5 (jobs [5098, 5099, 5100, 5101, 5102]) |

The two failures are the same mistake twice: the model used a job id
(4717) and then door numbers (#19) where an item id was needed. The
door still got built — decision 676.

![The decisions page: every decision the loop makes, with its reason and outcome](docs/decisions.png)

## Quickstart

Requirements: Linux (x86_64), Python 3.12 with `venv`, Xvfb, `xdotool`
(the embark driver sends its pre-game keystrokes with it), and the
system libraries Dwarf Fortress needs (SDL 1.2, GTK 2, OpenGL — the
exact apt list is in [docs/SETUP.md](docs/SETUP.md)). You do not need
to download Dwarf Fortress or DFHack separately: the exact tarballs
are in the clone, under `third_party/downloads/`. On a fresh
machine, install the apt packages in [docs/SETUP.md](docs/SETUP.md)
first — the steps below assume `git`, Python 3.12 with `venv`, and
Xvfb are already present.

```sh
git clone https://github.com/nordicnode/urist.git
cd urist
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

Install the game from the bundled tarballs (checksums and the
download fallback are in [docs/SETUP.md](docs/SETUP.md)):

```sh
cd third_party
tar --no-same-owner -xjf downloads/df_47_05_linux.tar.bz2
mv df_linux df_47_05
tar --no-same-owner -xjf downloads/dfhack-0.47.05-r8-Linux-64bit-gcc-7.tar.bz2 -C df_47_05
rm df_47_05/libs/libstdc++.so.6 df_47_05/libs/libgcc_s.so.1
sed -i 's/^\[SOUND:YES\]/[SOUND:NO]/' df_47_05/data/init/init.txt
cd ..
```

Start a virtual display, then generate a world and embark. This
launches the game itself and leaves it running, paused, in fortress
mode. World generation is the slow step, so the quickstart uses the
`SMALL REGION 250Y` preset (the same 65x65 world with 250 years of
history instead of 1050; the driver adds the preset to the game's
`world_gen.txt` itself). The default seed is known to give the
embark profile plenty of matching sites at 250 years. Drop
`--preset` for a full-history world instead — that can take an hour
or more on a slow CPU.

```sh
Xvfb :99 -screen 0 1024x768x24 &
.venv/bin/python scripts/embark.py --df-dir third_party/df_47_05 \
    --display :99 --port 5000 --region 1 \
    --preset "SMALL REGION 250Y" --full
```

Now observe the fort once, and start the daemon:

```sh
# Observe the fort once (read-only)
.venv/bin/python scripts/dfh-observe.py --port 5000 --format text

# Start the daemon (HTTP API on 127.0.0.1:8765). --display tells it
# which Xvfb display the game is on; it is saved to config.json, so
# later starts do not need it — but without it ever being set, the
# planner/UI actions fail with "no display configured".
.venv/bin/python scripts/dfh.py start --display :99

# Check it: health needs no auth; everything else needs the token
curl http://127.0.0.1:8765/v1/health
.venv/bin/python scripts/dfh.py status
curl -H "Authorization: Bearer $(cat ~/.config/df-agent-harness/token)" \
    http://127.0.0.1:8765/v1/snapshot
```

The daemon keeps its config, token, journal, and log in
`~/.config/df-agent-harness/` (or `$XDG_CONFIG_HOME/df-agent-harness/`
when that is set; override with `--state-dir`). It will not start
until the game is running — if DFHack RPC is not reachable,
`dfh.py start` fails; the reason is in the state dir's
`daemon.log`. Stop it with
`.venv/bin/python scripts/dfh.py stop`. The game itself ignores
SIGTERM: stop it by PID (`kill -9 <pid>` after checking
`/proc/<pid>/cwd` is your `third_party/df_47_05`), never by process
name, which would kill every Dwarf Fortress on the machine.

Out of the box the daemon decides with the deterministic rule
engine (`"decider": "rule"`, the default) and its loop starts
running, so the fort plays as soon as the daemon is up. To let the
model decide instead, put a FreeInference API key at
`~/.freeinference/api_key.txt` (mode 0600), add `"decider": "llm"`
to the state dir's `config.json`, and restart the daemon: the
primary leg is Qwen4 35B A3B (`qwen4-35b-a3b`), falling back to
DeepSeek V4 Flash, both through FreeInference on the one account
quota (Free Pi is not in the live chain). The AI diary is also on
by default and writes through FreeInference at each day boundary;
without a key it records a failure marker instead of an entry —
add `"diary_enabled": false` to `config.json` to pause it.
`scripts/m1_driver.py` is a separate, older driver loop with its
own `--provider` / `--model` flags; the daemon loop above is the
live one.

Wiki lookup is optional: without the external wiki export the
harness still runs and the wiki routes answer `503
WIKI_UNAVAILABLE` (see [docs/SETUP.md](docs/SETUP.md)).

Run the offline test suite (no game needed) with:

```sh
.venv/bin/python -m pytest tests/ -q --ignore-glob='tests/*_live.py' \
  -k "not TestBriefingsLive and not TestCatalogLive and not TestDiagnoseLive and not TestSitesLive and not TestTasksLive and not TestWikiLive"
```

Full API and internals: [docs/PROTOCOL.md](docs/PROTOCOL.md),
[docs/DAEMON.md](docs/DAEMON.md), [docs/PLANNER.md](docs/PLANNER.md).

## License

MIT. See [LICENSE](LICENSE).

## Links

- [Dwarf Fortress](https://www.bay12games.com/dwarves/) — the game, by Bay 12 Games
- [DFHack](https://github.com/DFHack/dfhack) — the modding API this harness drives
- [Dwarf Fortress Wiki](https://dwarffortresswiki.org/) — the game's documentation
- [FreeInference](https://freeinference.org) — the live model runs through FreeInference, a free OpenAI-compatible API run by Harvard SEAS MadSys Lab
