# Live trade rehearsal — one command to the live proof

The ten trade steps in `proof/trade-caravan-leg/PROOF.md` are offline-
proven only. This page is the exact route to the live proof: one
script, run once on a Linux machine with a display and a DF 0.47.05 +
DFHack install with a fort save. It starts the game itself, drives the
real actions, and writes a row per step that says what the game read
back.

The logic (gates, the ten steps, the pass rules, the result file, the
restart rule) is `src/dfagent_harness/trade_rehearsal.py`, tested
offline against fake games. `scripts/rehearse_trade.py` is the thin
adapter that supplies the real display, the real game, and the cleanup.

## The command

From the repo root, on the machine with the display:

```
.venv/bin/python scripts/rehearse_trade.py --own-display :121 \
    --df-dir third_party/df_47_05 --save <fort-save> \
    --sell-items <ids> --buy-items <ids>
```

- `--own-display :121` starts `Xvfb :121` for this run and stops it on
  exit. On a desktop, pass `--display :0` (or nothing and set
  `$DISPLAY`) instead.
- `--df-dir` is a DF 0.47.05 tree with DFHack unpacked (`./dfhack`
  present). Default `third_party/df_47_05`.
- `--save` is the save folder to load (`data/save/<name>` under
  `--df-dir`). The save must have a fort, a built trade depot, and a
  caravan at the depot when you run it.
- `--sell-items` / `--buy-items` name the goods by game item id
  (`4717`, or `4717:2` for a count). Required: the rehearsal never
  invents goods. Run `probe_depot` by hand (or read the harness's
  trading page) to get ids.
- `--out` defaults to `proof/trade-caravan-leg/live-proof.jsonl`.
- `--max-restarts` defaults to 1 (see the crash window below).

Dry run, touching no game:

```
.venv/bin/python scripts/rehearse_trade.py --dry-run \
    --df-dir third_party/df_47_05 --display :0 --sell-items 4717 --buy-items 9001
```

## What happens at each stage

Each stage fails loudly with one line naming the stage and the fix, and
a gate row is in the result file. Exit 2 is a gate, exit 1 is a step
failure, exit 3 is a lock, 0 is a pass.

1. **Gates** (no game touched): a display with a socket in
   `/tmp/.X11-unix`, `./dfhack` present and executable, `xdotool` on
   PATH (the embark path needs it), a free DFHack port, and both
   `--sell-items` and `--buy-items` given. In a dry run every gate is
   checked and the ten steps are listed as `planned`.
2. **Display.** With `--own-display` it starts Xvfb, waits for the
   socket, and names the Xvfb log at `logs/trade-rehearsal-df.log.xvfb`
   if the server dies.
3. **Game.** Launches `./dfhack` in `--df-dir` on that display with
   `SDL_VIDEODRIVER=x11` and the deblibs library path (the same
   `launch_env` the reload script uses), then waits up to 180 s for the
   RPC handshake. No RPC is a loud failure with the last 20 lines of
   `logs/trade-rehearsal-df.log`.
4. **Fort.** Skips the intro, `load-save <name>`, waits up to 300 s for
   the fort (focus `dwarfmode/Default` and a working collect), then
   verifies the game is PAUSED and has citizens. Then the depot gate:
   exactly one usable depot, and an `AtDepot` caravan. No caravan is a
   refusal that names the caravan's own state, and it is written as a
   row — that refusal is itself a live fact.
5. **The ten steps**, in this order. Each passes only on a game
   read-back; a missing read-back is a fail, never an "assumed ok".
   The steps call the real actions, whose refusals arrive as
   exceptions; the rehearsal turns a named refusal into a row (with the
   action's own evidence, such as the game's `trade_reply`) and keeps a
   dead RPC as a crash to restart. The accepted trade passes only when
   the depot counts prove the sold and bought quantities moved.

| # | Step | Action | Passes on |
|---|---|---|---|
| 1 | a trade screen cannot open with no trader | `trade_enter` | the game's refusal naming `trade_request_trader` |
| 2 | request a trader | `trade_request_trader` | `trade_flags.trader_requested` read back |
| 3 | wait for the trader | `probe_depot`, clock running | `traders_at_depot` non-empty (polls up to `--trader-wait-s`, default 60 s; re-paused after) |
| 4 | move the goods and wait for arrival | `trade_move_goods` + `probe_depot`, clock running | the created hauling job ids **and** every sell id in the depot read-back (polls up to `--goods-wait-s`, default 180 s; re-paused after) |
| 5 | open the trade screen | `trade_enter` | `tradegoods` screen up with `has_traders`, for this depot/caravan |
| 6 | select caravan goods | `trade_buy` (all named) | `trader_selected` reads back exactly the ids |
| 7 | a bad offer is refused by the game | `trade_confirm(sell=[], buy=all)` | a `Refused*` / counteroffer reply, screen still up (before the sell selection, so the selection matches the named offer and the game — not the harness — refuses) |
| 8 | select fort goods | `trade_sell` (all named) | `broker_selected` reads back exactly the ids |
| 9 | close the screen | `trade_leave` | the focus left the screen |
| 10 | re-enter, re-select, real trade | `trade_enter` + `trade_sell` + `trade_buy` + `trade_confirm(sell, buy, offer_approved=True)` | `TradeAccepted` **and** the depot counts show exactly every sold quantity left and every bought quantity arrived (`effect.ok`, with `sold`/`bought` rows in the evidence) |

5. **Cleanup on every exit path.** The game this run started is killed
   by cwd (`kill_df`, never a bare `pkill`), the Xvfb it started is
   stopped and its socket and lock removed, and the lock file is
   deleted. Nothing that was already running is touched.

## The crash window and the restart

The owner's machine has a known **~8-minute DF crash window** (SIGABRT;
the supervisor reloads the game). The rehearsal survives it once: when a
probe or action dies with the RPC gone, it kills the game it started,
launches and loads again, and only then writes the passing
`crash_restart` row (a restart that fails writes a fail row instead).
It resumes from step 1: the reload restores the save, so the trader
request, the hauling and the open screen are all gone. The interrupted
step is recorded as an `interrupted` row with the reason, and the
summary says "one restart survived" — the result file states the restart
in its own row, never hides it. A second crash in the same run is a loud
failure: the restart budget is spent, the file says so, and nothing more
runs. `--max-restarts 0` disables the restart.

## The result file

JSON Lines, one row per gate, step, restart and the summary, written
after every row so a crash leaves what happened so far:

```json
{"schema": 1, "kind": "step", "status": "pass", "step": "request_trader",
 "number": 2, "title": "request a trader at the depot",
 "action": "trade_request_trader",
 "evidence": {"trade_flags": {"trader_requested": true}},
 "ts": "2026-12-09T11:20:03+00:00"}
```

`kind` is `gate`, `step`, `crash_restart`, `summary` or `cleanup`.
`status` is `pass`, `fail`, `interrupted` (the step a crash killed,
re-run after the reload) or `planned` (dry run). The summary is the
last row and passes only when every step passed, no row failed, and
cleanup succeeded. `evidence` is the
game read-back, verbatim enough to check by hand. The final `summary`
row carries `steps_run`, `restarts` and one line of detail.

## Re-running

The lock file (`rehearse-trade.lock` beside `--df-dir`, or
`--state-dir`) holds the PID of the run that owns it. A second run
refuses while that PID is alive; a stale lock (dead PID, or garbage) is
removed with a note in the output, so a hard kill never blocks the next
run. A crash or Ctrl-C leaves no game (killed by cwd), no display (the
Xvfb this run started is stopped) and no lock.

## What this still cannot prove without a display

Run here, in this cloud VM, it stops at the display gate: Xvfb dies for
lack of `/usr/bin/xkbcomp` and there is no root to install it, and
without a window no fort can be embarked. So the ten steps stay
**live-unproven** until someone runs the command above on a machine
with a display and a fort save. Everything up to and including the
gates, the step logic, the pass rules, the restart and the cleanup is
proven offline against fake games in `tests/test_trade_rehearsal.py`.
