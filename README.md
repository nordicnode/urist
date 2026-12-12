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
FreeInference (both legs share the one account quota).

The live fort is S2, Mörulethad, an aquifer site in year 334: two dozen
dwarves, a still built on the first day. S1 fell in year 1053: a human
invasion and the reanimated dead killed all 20 of its dwarves. Its
replacement, S3, fell the same day in year 677: the dead rose as
zombies and overran the fort. The diary is written by the model each
in-game day.

The model has played a full in-game day end to end before (built a still,
brewed drink that completed and raised drink stock). Trading, military,
traps, and fortress history are written but not yet proven live.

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

Requirements: Linux, Python 3.12, Dwarf Fortress 0.47.05, DFHack
0.47.05-r8, and Xvfb. Full setup, with exact download URLs and
checksums, is in [docs/SETUP.md](docs/SETUP.md).

```sh
git clone https://github.com/nordicnode/urist.git
cd urist
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

Put a DF 0.47.05 install with DFHack r8 in `third_party/df_47_05/`
(see [docs/SETUP.md](docs/SETUP.md)), then:

```sh
# Observe the fort once
.venv/bin/python scripts/dfh-observe.py

# Start the daemon (HTTP API on 127.0.0.1:8765)
.venv/bin/python scripts/dfh.py start

# Check it
.venv/bin/python scripts/dfh.py status
```

Any model can drive it. Pick a provider and model with the driver's
`--provider` and `--model` flags (see `.venv/bin/python
scripts/m1_driver.py --help`); nothing in the harness depends on one
provider.

Full API and internals: [docs/PROTOCOL.md](docs/PROTOCOL.md),
[docs/DAEMON.md](docs/DAEMON.md), [docs/PLANNER.md](docs/PLANNER.md).

## License

MIT. See [LICENSE](LICENSE).

## Links

- [Dwarf Fortress](https://www.bay12games.com/dwarves/) — the game, by Bay 12 Games
- [DFHack](https://github.com/DFHack/dfhack) — the modding API this harness drives
- [Dwarf Fortress Wiki](https://dwarffortresswiki.org/) — the game's documentation
- [FreeInference](https://freeinference.org) — the live model runs through FreeInference, a free OpenAI-compatible API run by Harvard SEAS MadSys Lab
