#!/usr/bin/env python3
"""rehearse_trade — the one command that runs the live trade proof.

The ten steps are in ``proof/trade-caravan-leg/PROOF.md`` and in
``dfagent_harness.trade_rehearsal``. This script supplies what the
library leaves out: the real display, the real game, the real DFHack
client, and the cleanup.

What it does, in order, and where it stops:

1. **Environment gates** (no game touched): a display with a socket,
   a ``--df-dir`` with an executable ``./dfhack``, ``xdotool`` on
   PATH, a free DFHack port, and the goods named by ``--sell-items``
   / ``--buy-items``. A failure prints one line naming the stage and
   the fix, and exits 2.
2. **Display.** With ``--own-display :N`` it starts ``Xvfb :N`` and
   waits for the socket; without it, it uses ``--display`` or
   ``$DISPLAY``.
3. **Game.** Launches ``./dfhack`` in ``--df-dir`` on that display
   (X11 driver pinned, deblibs library path), then waits for the RPC
   handshake. No RPC within the timeout is a loud failure with the
   last 20 lines of the game log.
4. **Fort.** ``load-save <region>`` through DFHack, then waits for
   the fort (focus ``dwarfmode/Default`` and a working collect) and
   verifies the game is PAUSED. Then the depot gate: one depot, an
   ``AtDepot`` caravan. No caravan is a loud failure — but the
   no-caravan refusal row is written first, because it is a fact.
5. **The ten steps**, each through the real action, each passing only
   on a game read-back. The trader wait and the goods-arrival wait
   run with the clock UNPAUSED (a paused fort delivers neither),
   re-pausing afterwards. A crash (the owner's machine has a known
   ~8-minute DF crash window) is survived once: the game restarts,
   the save reloads, and the run resumes from step 1 (the reload
   undid every earlier step), with a ``crash_restart`` row in the
   result file written only once the restart has happened.
6. **Cleanup on every exit path**: the game this run started is
   killed (by cwd, never a bare pkill), the Xvfb it started is
   stopped, and the lock file is removed. Only what it started.

Result file: one JSON line per gate, step, restart and summary, at
``--out`` (default ``proof/trade-caravan-leg/live-proof.jsonl``).

Usage (a Linux machine with a display, from the repo root):

    .venv/bin/python scripts/rehearse_trade.py --own-display :121 \\
        --df-dir third_party/df_47_05 --save region2-trade-proof \\
        --sell-items 4717 --buy-items 9001:2

Dry run (checks the environment, lists the steps, touches no game):

    .venv/bin/python scripts/rehearse_trade.py --dry-run \\
        --df-dir third_party/df_47_05 --display :0 \\
        --sell-items 4717 --buy-items 9001
"""
import argparse
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Optional

HARNESS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HARNESS / "src"))

import reload_fort as rf  # noqa: E402  (script beside this one)

from dfagent_harness import actions, trade_caravan, trade_rehearsal  # noqa: E402
from dfagent_harness.ui import get_focus  # noqa: E402
from dfhack_rpc import DFHackClient  # noqa: E402

EXIT_OK = 0
EXIT_STEP = 1
EXIT_GATE = 2
EXIT_LOCK = 3

#: Seconds to wait for the RPC handshake after launching the game.
RPC_TIMEOUT_S = 180
#: Seconds to wait for the fort after load-save (a mature fort loads
#: slowly; reload_fort uses the same 300 s).
FORT_TIMEOUT_S = 300


class TransportDead(trade_rehearsal.GameDead):
    """The RPC stopped answering: a crash, not a game refusal."""


class Bridge:
    """The real actions, with a dead RPC raised as GameDead.

    A ``_Fail("transport", ...)`` means the game could not be reached;
    the rehearsal's restart rule is the right answer to it. Any other
    ``_Fail`` is a game refusal and stays a normal exception for the
    step's own read-back to judge.
    """

    def __init__(self, client: DFHackClient) -> None:
        self.client = client

    def _call(self, name: str, *a: Any, **kw: Any) -> Any:
        # The rehearsal steps pass the client themselves (the
        # Ctx.actions contract TestRealActionContract pins: actions
        # is module-like, first arg is the client). Prepending it
        # here too made trade_enter read the client as depot_id
        # (live-found 2026-12-12, step 1).
        func = getattr(actions, name)
        try:
            return func(*a, **kw)
        except actions._Fail as exc:  # noqa: SLF001 - the harness's own
            if getattr(exc, "kind", "") == "transport":
                raise TransportDead(f"{name}: {exc.reason}") from exc
            raise

    def __getattr__(self, name: str) -> Any:
        if name.startswith("trade_"):
            return lambda *a, **kw: self._call(name, *a, **kw)
        raise AttributeError(name)


class Probe:
    """The game read-backs the steps need, and the depot gate."""

    def __init__(self, client: DFHackClient) -> None:
        self.client = client

    def depot(self) -> dict[str, Any]:
        try:
            return actions._trade_depot_state(self.client)  # noqa: SLF001
        except actions._Fail as exc:  # noqa: SLF001
            raise TransportDead(f"depot probe: {exc.reason}") from exc
        except Exception as exc:  # noqa: BLE001 - RPC death
            raise TransportDead(f"depot probe: {exc}") from exc

    def screen(self) -> dict[str, Any]:
        try:
            out = actions._trade_op(self.client, "probe_screen")  # noqa: SLF001
        except Exception as exc:  # noqa: BLE001 - RPC death
            raise TransportDead(f"screen probe: {exc}") from exc
        if not out.get("ok", False):
            raise TransportDead(
                f"screen probe failed: {out.get('error')!r}")
        try:
            return trade_caravan.parse_screen_dump(out)
        except (TypeError, ValueError) as exc:
            raise trade_rehearsal.RehearsalError(
                "probe", f"the screen probe returned malformed data: {exc}",
                "this is a harness bug or a changed game struct; read the "
                "raw probe output in the log") from exc


class RealGame:
    """Everything this run starts, and nothing else."""

    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.df_dir = args.df_dir.expanduser().resolve()
        self.display = args.display
        self.client: Optional[DFHackClient] = None
        self.probe: Optional[Probe] = None
        self.actions: Optional[Bridge] = None
        self._xvfb: Optional[subprocess.Popen] = None
        self.fort: dict[str, Any] = {}
        self._owned_display = False
        self._started_game = False
        self._log_path = HARNESS / "logs" / "trade-rehearsal-df.log"

    # -- display ---------------------------------------------------
    def _start_display(self) -> None:
        if not self.args.own_display:
            return
        number = self.display.lstrip(":")
        socket = Path(f"/tmp/.X11-unix/X{number}")
        if socket.exists():
            raise trade_rehearsal.RehearsalError(
                "display", f"display {self.display} already has a socket",
                "another X server is there; pass a free --own-display :N")
        xvfb = shutil.which("Xvfb")
        if not xvfb:
            raise trade_rehearsal.RehearsalError(
                "display", "Xvfb is not on PATH",
                "install xvfb, or pass --display with an existing display")
        # A fresh checkout has no logs/ (gitignored); the xvfb log is
        # opened before _launch makes the directory, so make it here.
        self._log_path.parent.mkdir(parents=True, exist_ok=True)
        log = open(self._log_path.with_name(
            self._log_path.name + ".xvfb"), "ab")
        self._xvfb = subprocess.Popen(
            [xvfb, self.display, "-screen", "0", "1280x1024x24"],
            stdout=log, stderr=subprocess.STDOUT,
            start_new_session=True)
        self._owned_display = True
        deadline = time.time() + 20
        while time.time() < deadline:
            if socket.exists():
                return
            if self._xvfb.poll() is not None:
                raise trade_rehearsal.RehearsalError(
                    "display",
                    f"Xvfb {self.display} exited with "
                    f"{self._xvfb.returncode}",
                    f"read {self._log_path.with_name(self._log_path.name + '.xvfb')}")
            time.sleep(0.5)
        raise trade_rehearsal.RehearsalError(
            "display", f"Xvfb {self.display} did not create {socket} in 20s",
            "check the xvfb log named in the previous line")

    # -- game ------------------------------------------------------
    def _launch(self) -> None:
        if not (self.df_dir / "dfhack").is_file():
            raise trade_rehearsal.RehearsalError(
                "game binary", f"no ./dfhack in {self.df_dir}",
                "pass --df-dir to a DF 0.47.05 tree with DFHack unpacked")
        env = rf.launch_env(self.display)
        self._log_path.parent.mkdir(parents=True, exist_ok=True)
        log = open(self._log_path, "ab")

        def _detach() -> None:
            signal.signal(signal.SIGHUP, signal.SIG_IGN)

        subprocess.Popen(["./dfhack"], cwd=self.df_dir, env=env,
                         stdin=subprocess.DEVNULL, stdout=log,
                         stderr=subprocess.STDOUT,
                         start_new_session=True, preexec_fn=_detach)
        self._started_game = True

    def _wait_rpc(self) -> DFHackClient:
        try:
            return rf.wait_rpc(timeout=RPC_TIMEOUT_S,
                               df_port=self.args.dfhack_port)
        except Exception as exc:  # noqa: BLE001 - the gate, with evidence
            tail = ""
            try:
                lines = self._log_path.read_text(
                    errors="replace").splitlines()[-20:]
                tail = "\n".join(lines)
            except OSError:
                pass
            raise trade_rehearsal.RehearsalError(
                "rpc",
                f"DFHack RPC on port {self.args.dfhack_port} did not "
                f"answer within {RPC_TIMEOUT_S}s: {exc}",
                f"game log tail:\n{tail}") from exc

    def start(self) -> None:
        self._start_display()
        self._launch()
        self.client = self._wait_rpc()
        self.probe = Probe(self.client)
        self.actions = Bridge(self.client)

    def load_save(self) -> None:
        """Load the save and verify the fort is up and PAUSED."""
        region = self.args.save
        assert self.client is not None
        try:
            rf.send_space(self.client)
            time.sleep(2)
            self.client.run_command("load-save", region)
            state = rf.wait_fort(self.client, timeout=FORT_TIMEOUT_S)
        except Exception as exc:  # noqa: BLE001 - loud gate
            raise trade_rehearsal.RehearsalError(
                "fort", f"save {region} did not load: {exc}",
                "check --save names a save folder in "
                f"{self.df_dir / 'data' / 'save'}") from exc
        status = state.get("status") or {}
        if status.get("paused") is not True:
            try:
                from dfagent_harness.actions import get_paused, set_paused
                set_paused(self.client, True)
                paused = get_paused(self.client)
            except Exception as exc:  # noqa: BLE001 - the gate
                raise trade_rehearsal.RehearsalError(
                    "fort", f"the fort loaded but could not be paused: {exc}",
                    "the rehearsal never trades with the clock running") \
                    from exc
            if not paused:
                raise trade_rehearsal.RehearsalError(
                    "fort", "the fort loaded but the pause flag did not "
                            "stick",
                    "reload the save by hand and retry")
        population = (status.get("population") or {}).get("citizens")
        if not population:
            raise trade_rehearsal.RehearsalError(
                "fort", "the loaded save shows no citizens",
                "check --save names a fort save, not an empty world")
        # The fort facts the gate rows carry, so a refused run still says
        # which real fort it read (the result file has no other row for
        # the load).
        self.fort = {"save": region, "date": status.get("date"),
                     "citizens": population, "paused": True}
        self._check_depot_gate()

    def _check_depot_gate(self) -> None:
        """One depot, a caravan at it; write the no-caravan row if not."""
        assert self.probe is not None
        dump = self.probe.depot()
        depot, depot_why = trade_caravan.the_depot(dump)
        caravan, caravan_why = trade_caravan.the_caravan(dump)
        read = (f" (fort {self.fort.get('save')} at {self.fort.get('date')}, "
                f"{self.fort.get('citizens')} citizens, paused; the probe "
                f"read {len(dump.get('depots') or [])} depot(s), "
                f"{len(dump.get('caravans') or [])} caravan(s), "
                f"{len(dump.get('traders_at_depot') or [])} trader(s) "
                "at the depot)")
        if depot is None:
            raise trade_rehearsal.RehearsalError(
                "depot gate", f"no usable trade depot: {depot_why}{read}",
                "build the depot on this save (run the daemon's depot "
                "plan, or build it by hand) and retry")
        if caravan is None:
            raise trade_rehearsal.RehearsalError(
                "caravan gate", f"no caravan can be traded with: "
                                f"{caravan_why}{read}",
                "run this when a caravan is AT the depot; the row above "
                "records the refusal, which is itself a live fact")

    def set_paused(self, paused: bool) -> None:
        """The rehearsal's clock: unpause for the waits, re-pause
        after. Verified by read-back; a dead RPC is GameDead."""
        assert self.client is not None
        try:
            from dfagent_harness.actions import get_paused, set_paused
            if not paused:
                # A liaison/announcement modal blocks the clock
                # behind it; advance dialogs first (the daemon's
                # route), then unpause.
                try:
                    from dfagent_harness import dialogs
                    dialogs.advance(self.client)
                except Exception:  # noqa: BLE001 - best effort
                    pass
            set_paused(self.client, paused)
            actual = get_paused(self.client)
        except Exception as exc:  # noqa: BLE001 - RPC death
            raise TransportDead(
                f"set_paused({paused}) failed: {exc}") from exc
        if actual is not paused:
            raise trade_rehearsal.RehearsalError(
                "clock",
                f"the pause flag did not stick at {paused} "
                f"(read back {actual})",
                "the waits need the clock running and the screen "
                "steps need it paused; fix the pause path first")

    def alive(self) -> bool:
        if self.client is None:
            return False
        try:
            probe = get_focus(self.client, timeout=10.0)
            return bool(probe.get("ok"))
        except Exception:  # noqa: BLE001 - dead is dead
            return False

    def restart(self) -> None:
        """Stop what we started, start it again (one crash, one retry)."""
        self.stop()
        self.client = None
        self.probe = None
        self.actions = None
        self.start()

    def stop(self) -> None:
        """Kill only the game and display this run started."""
        if self._started_game:
            try:
                killed = rf.kill_df(self.df_dir)
                print(f"rehearse: stopped DF pids {killed}",
                      flush=True)
            except Exception as exc:  # noqa: BLE001 - cleanup, reported
                print(f"rehearse: WARNING stop DF failed: {exc}",
                      flush=True)
            self._started_game = False
        if self._owned_display and self._xvfb is not None:
            for sig in (signal.SIGTERM, signal.SIGKILL):
                if self._xvfb.poll() is not None:
                    break
                try:
                    self._xvfb.send_signal(sig)
                except ProcessLookupError:
                    break
                try:
                    self._xvfb.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    continue
            self._xvfb = None
            self._owned_display = False
            sock = Path(f"/tmp/.X11-unix/X{self.display.lstrip(':')}")
            lock = Path(f"/tmp/.X{self.display.lstrip(':')}-lock")
            for path in (sock, lock):
                try:
                    path.unlink()
                except OSError:
                    pass


def _env_checks(args: argparse.Namespace) -> list[trade_rehearsal.EnvCheck]:
    checks = trade_rehearsal.check_environment(
        display=args.display, df_dir=args.df_dir,
        dfhack_port=args.dfhack_port,
        need_xdotool=not args.dry_run,
        own_display=bool(args.own_display))
    for key, label in (("sell_items", "--sell-items"),
                       ("buy_items", "--buy-items")):
        value = getattr(args, key)
        checks.append(trade_rehearsal.EnvCheck(
            key, bool(value),
            f"{label} {len(value or [])} item(s) named"
            if value else f"{label} was not given",
            "" if value else "name the goods by id, e.g. "
                             f"{label} 4717 or {label} 4717:2"))
    return checks


def _port_type(value: str) -> int:
    port = int(value)
    if not 1024 <= port <= 65535:
        raise argparse.ArgumentTypeError("port must be 1024..65535")
    return port


def _display_type(value: str) -> str:
    text = value if value.startswith(":") else f":{value}"
    if not text[1:].isdigit():
        raise argparse.ArgumentTypeError("display must look like :99")
    return text


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        description="Run the live trade proof (the ten PROOF.md steps) "
                    "against a real Dwarf Fortress, on this branch.")
    ap.add_argument("--df-dir", type=Path, default=None,
                    help="DF 0.47.05 tree with DFHack unpacked")
    ap.add_argument("--display", type=_display_type,
                    default=os.environ.get("DISPLAY") or None,
                    help="X display to run on (default $DISPLAY)")
    ap.add_argument("--own-display", type=_display_type, default=None,
                    metavar=":N",
                    help="start Xvfb :N and stop it on exit")
    ap.add_argument("--dfhack-port", type=_port_type, default=5000,
                    help="DFHack RPC port (default 5000)")
    ap.add_argument("--save", default=None,
                    help="save folder to load (e.g. region2-trade-proof)")
    ap.add_argument("--sell-items", default=None,
                    help="fort goods to sell, as ids: 4717,4718:2")
    ap.add_argument("--buy-items", default=None,
                    help="caravan goods to take, as ids: 9001:2")
    ap.add_argument("--out", type=Path,
                    default=HARNESS / trade_rehearsal.DEFAULT_OUT,
                    help="result file (JSON Lines)")
    ap.add_argument("--state-dir", type=Path, default=None,
                    help="where the lock file lives (default: the DF "
                         "dir's parent scratch dir)")
    ap.add_argument("--trader-wait-s", type=float,
                    default=trade_rehearsal.TRADER_WAIT_S,
                    help="how long step 3 waits for the trader "
                         f"(default {trade_rehearsal.TRADER_WAIT_S:.0f}s)")
    ap.add_argument("--goods-wait-s", type=float,
                    default=trade_rehearsal.GOODS_WAIT_S,
                    help="how long step 4 waits for the goods to "
                         "reach the depot "
                         f"(default {trade_rehearsal.GOODS_WAIT_S:.0f}s)")
    ap.add_argument("--max-restarts", type=int, default=1,
                    help="restarts allowed after a crash (default 1)")
    ap.add_argument("--dry-run", action="store_true",
                    help="check the environment and list the steps; "
                         "touch no game")
    args = ap.parse_args(argv)

    if args.own_display:
        args.display = args.own_display
    if not args.display:
        env_display = os.environ.get("DISPLAY")
        if env_display:
            args.display = env_display
    if args.df_dir is None:
        args.df_dir = HARNESS / "third_party" / "df_47_05"

    for key in ("sell_items", "buy_items"):
        raw = getattr(args, key)
        setattr(args, key,
                trade_rehearsal.parse_items(raw) if raw else [])

    config = {"sell_items": args.sell_items,
              "buy_items": args.buy_items,
              "trader_wait_s": args.trader_wait_s,
              "goods_wait_s": args.goods_wait_s}
    checks = _env_checks(args)
    if args.save is None and not args.dry_run:
        checks.append(trade_rehearsal.EnvCheck(
            "save", False, "--save was not given",
            "name the fort save to load, e.g. --save region2-trade-proof"))
    elif args.save is None:
        checks.append(trade_rehearsal.EnvCheck(
            "save", True, "dry run: --save not given (a real run needs it)"))

    state_dir = (args.state_dir or args.df_dir.parent)
    lock = trade_rehearsal.LockFile(Path(state_dir) / "rehearse-trade.lock")
    note = lock.acquire()
    if note:
        print(f"rehearse: {note}", flush=True)

    game = RealGame(args)
    try:
        if args.dry_run:
            result = trade_rehearsal.run_rehearsal(
                game, out_path=args.out, config=config, dry_run=True,
                env_checks=checks, echo=lambda _m: None)
            for row in result.rows:
                if row["kind"] == "step":
                    print(f"{row['number']:2d}. {row['title']} "
                          f"({row['action']})")
                elif row["kind"] == "gate":
                    mark = "ok  " if row["status"] == "pass" else "FAIL"
                    print(f"[{mark}] {row['name']}: {row['detail']}")
            print(f"rehearse: dry run — {len(result.rows)} rows in "
                  f"{args.out}; nothing was started or touched")
            return EXIT_OK if result.ok else EXIT_GATE

        if trade_rehearsal.first_failure(checks) is not None:
            # The runner records the gate rows and the failed summary
            # before it touches the game, so this is the whole file.
            trade_rehearsal.run_rehearsal(
                game, out_path=args.out, config=config,
                env_checks=checks, echo=lambda _m: None)
            bad = trade_rehearsal.first_failure(checks)
            assert bad is not None
            print(f"rehearse: FAILED at gate {bad.name}: {bad.detail}"
                  + (f" — {bad.hint}" if bad.hint else ""), file=sys.stderr)
            return EXIT_GATE

        result = trade_rehearsal.run_rehearsal(
            game, out_path=args.out, config=config,
            max_restarts=args.max_restarts, env_checks=checks)
        if result.ok:
            print(f"rehearse: PASSED — {len([r for r in result.rows if r['kind'] == 'step' and r['status'] == 'pass'])} steps, "
                  f"{result.restarts} restart(s); result file {args.out}")
            return EXIT_OK
        print(f"rehearse: FAILED at {result.failed_step}: "
              f"{result.detail}", file=sys.stderr)
        print(f"rehearse: rows are in {args.out}", file=sys.stderr)
        return EXIT_STEP
    except trade_rehearsal.RehearsalError as exc:
        print(f"rehearse: FAILED at {exc.stage}: {exc.detail}"
              + (f" — {exc.hint}" if exc.hint else ""), file=sys.stderr)
        print(f"rehearse: rows are in {args.out}", file=sys.stderr)
        return EXIT_GATE
    finally:
        game.stop()
        lock.release()


if __name__ == "__main__":
    sys.exit(main())
