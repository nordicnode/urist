"""The live trade rehearsal: gates, ten steps, one result file.

This module is the tested half of ``scripts/rehearse_trade.py``. It
never starts a process and never talks to a game by itself: the game,
the display and the DFHack client arrive as an injected ``game``
object, and the ten steps call the real trade actions through
``ctx.actions``. The tests drive fakes (a game that answers, a game
that refuses each gate, a game that dies mid-run) for the ordering,
the gates, the restart rule and the result rows, and drive the
``actions.trade_*`` functions themselves (with a scripted DFHack
client) for the contract the live script depends on: a named refusal
arrives as ``_Fail`` and becomes a ``Refusal``, the probe is the real
parsed depot dump, and the accepted trade passes only on the depot
count read-back. The script supplies the real processes.

Every step follows the same rule as the actions it drives: it passes
only on a game read-back, and a refusal is a fail with the game's own
words in the row. Nothing here writes "assumed ok".

Why ten steps: ``proof/trade-caravan-leg/PROOF.md`` lists the live
steps owed, numbered 1, 2, 3, 4, 5, 7, 8, 9, 10 (its numbering skips
6). Step 4 there is two actions (select for sale, select to buy), so
this module splits it and keeps the doc's order:

1. no-trader refusal (before any trader request)
2. request trader
3. wait for the trader to reach the depot (clock running)
4. move goods to the depot and wait for them to arrive (clock
   running — haulers do not move behind a paused clock)
5. enter the trade screen
6. select ALL caravan goods to take
7. refused offer (nothing for something: the selection matches
   the named offer, so the GAME refuses it, and the screen
   stays up)
8. select ALL fort goods for sale
9. leave the screen
10. accepted offer (re-enter, re-select everything — leaving
    discarded the selection — then the real trade, proven by
    the reply and the moved quantities)

The order is load-bearing: the refused offer must come before
the sell selection (with fort goods selected, an empty-sell
confirm is a harness selection mismatch, never a game refusal),
and the accepted offer must re-enter after the leave.
"""

from __future__ import annotations

import json
import os
import socket
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

RESULT_SCHEMA = 1

#: The result file the PROOF.md live steps name.
DEFAULT_OUT = Path("proof/trade-caravan-leg/live-proof.jsonl")

#: How long step 3 waits for the requested trader to walk to the depot.
#: The broker walks there by the game's own pace; a minute of wall time
#: covers a fort where the broker is a few rooms away, and the step
#: fails loudly after this, naming what the depot showed.
TRADER_WAIT_S = 60.0

#: Poll interval for the trader wait.
TRADER_POLL_S = 2.0

#: How long step 4 waits for the haulers to bring the goods to
#: the depot. Hauling is real game work at the game's pace.
GOODS_WAIT_S = 180.0


class RehearsalError(RuntimeError):
    """A stage that must stop the run, with the stage named.

    ``stage`` is the gate or step key, ``detail`` is what the owner
    must fix, and ``hint`` is the next command or setting that does it.
    """

    def __init__(self, stage: str, detail: str, hint: str = "") -> None:
        self.stage = stage
        self.detail = detail
        self.hint = hint
        super().__init__(self.one_line())

    def one_line(self) -> str:
        text = f"{self.stage}: {self.detail}"
        return f"{text} — {self.hint}" if self.hint else text


class StepFail(Exception):
    """A step's read-back did not prove what the step exists to prove."""

    def __init__(self, detail: str, evidence: Optional[dict] = None
                 ) -> None:
        self.detail = detail
        self.evidence = evidence or {}
        super().__init__(detail)


class GameDead(Exception):
    """The game stopped answering mid-run (a crash, not a refusal).

    The runner treats this as the one recoverable failure: with a
    restart budget left it restarts the game, reloads the save and
    resumes at the step that needs the screen, recording the restart.
    """


@dataclass
class Refusal:
    """A game refusal from a real action, in the result shape.

    The real actions raise ``actions._Fail`` (``kind`` + ``reason``);
    the rehearsal steps want to read a refusal as an answer, not a
    crash. ``Ctx.call`` turns a ``_Fail`` into this object, keeping the
    action's own evidence (the trade reply, the failed count check), so
    a refusal row carries the game's words. A transport failure is
    ``GameDead`` and is never turned into a refusal.
    """

    kind: str
    reason: str
    evidence: dict[str, Any] = field(default_factory=dict)
    ok: bool = False
    detail: dict[str, Any] = field(default_factory=dict)
    after: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class EnvCheck:
    """One environment gate. ``ok`` false stops a real run."""

    name: str
    ok: bool
    detail: str
    hint: str = ""


def _display_socket(display: str) -> Optional[Path]:
    """The X socket for ``":N"`` / ``"host:N"``, or None when unparsable."""
    name = display.strip()
    if ":" not in name:
        return None
    number = name.rsplit(":", 1)[1].split(".", 1)[0]
    if not number.isdigit():
        return None
    return Path(f"/tmp/.X11-unix/X{number}")


def check_environment(*, display: Optional[str],
                      df_dir: Optional[Path],
                      dfhack_port: int,
                      need_xdotool: bool = True,
                      own_display: bool = False,
                      which: Callable[[str], Optional[str]] = None
                      ) -> list[EnvCheck]:
    """Every environment gate, checked without touching a game.

    Returns the checks in run order; the caller stops at the first
    failure. Nothing here starts or stops anything.
    """
    import shutil
    which = which or shutil.which
    checks: list[EnvCheck] = []

    if not display:
        checks.append(EnvCheck(
            "display", False,
            "no display given (DISPLAY is unset and --display was not "
            "passed)",
            "pass --display :N, or --own-display to start Xvfb :N"))
    elif own_display:
        # ``--own-display :N`` means THIS run starts Xvfb on it, so the
        # socket cannot exist yet: requiring one (found live 2026-12-09)
        # refused every run the docs describe. The gate is Xvfb itself;
        # the runner then refuses a display that already has a socket.
        found = which("Xvfb")
        checks.append(EnvCheck(
            "display", bool(found),
            (f"{display} will be started by this run (Xvfb at {found})"
             if found else
             f"Xvfb is not on PATH, so {display} cannot be started"),
            "" if found else
            "install xvfb, or pass --display with an existing display"))
    else:
        sock = _display_socket(display)
        if sock is None:
            checks.append(EnvCheck(
                "display", False,
                f"cannot parse the display name {display!r}",
                "use the form :N or host:N"))
        elif not sock.exists():
            checks.append(EnvCheck(
                "display", False,
                f"display {display} has no socket ({sock})",
                "start Xvfb on it, or pass --own-display to start one"))
        else:
            checks.append(EnvCheck(
                "display", True, f"display {display} has a socket"))

    if df_dir is None:
        checks.append(EnvCheck(
            "game binary", False, "no --df-dir given",
            "pass --df-dir to a DF 0.47.05 tree with DFHack unpacked"))
    else:
        dfhack = Path(df_dir) / "dfhack"
        if not dfhack.exists():
            checks.append(EnvCheck(
                "game binary", False,
                f"{dfhack} does not exist",
                "unpack DF 0.47.05 and DFHack 0.47.05-r8 into --df-dir"))
        elif not os.access(dfhack, os.X_OK):
            checks.append(EnvCheck(
                "game binary", False, f"{dfhack} is not executable",
                f"chmod +x {dfhack}"))
        else:
            checks.append(EnvCheck("game binary", True,
                                   f"{dfhack} is executable"))

    if need_xdotool:
        found = which("xdotool")
        checks.append(EnvCheck(
            "xdotool", bool(found),
            f"xdotool at {found}" if found else "xdotool is not on PATH",
            "" if found else "install xdotool (the trade screen needs "
                             "keys, not RPC input)"))

    busy = _port_busy(dfhack_port)
    checks.append(EnvCheck(
        "dfhack rpc port", not busy,
        (f"port {dfhack_port} is free" if not busy
         else f"port {dfhack_port} is already listening"),
        "" if not busy else
        f"stop the process on {dfhack_port} or pass --dfhack-port"))

    return checks


def _port_busy(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.2)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def first_failure(checks: list[EnvCheck]) -> Optional[EnvCheck]:
    """The first failed check, or None when every gate passes."""
    for check in checks:
        if not check.ok:
            return check
    return None


@dataclass
class Ctx:
    """What a step may touch: the real actions, a probe, the config."""

    client: Any
    actions: Any
    probe: Any
    config: dict[str, Any] = field(default_factory=dict)
    #: set_paused(bool) for the waits that need the clock running
    #: (the trader walking, the haulers hauling). None in fakes
    #: that model arrival directly; the real game always supplies
    #: it — a paused fort never delivers a trader or a good.
    clock: Optional[Callable[[bool], None]] = None
    sleep: Callable[[float], None] = time.sleep
    now: Callable[[], float] = time.monotonic
    echo: Callable[[str], None] = print

    def items(self, key: str) -> list[dict[str, Any]]:
        value = self.config.get(key)
        if not value:
            raise RehearsalError(
                "config", f"--{key.replace('_', '-')} is required",
                "name the goods by item id: --sell-items 4717[:count], "
                "--buy-items 9001[:count] (the rehearsal never invents "
                "what to trade)")
        return value

    def call(self, name: str, *args: Any, **kwargs: Any) -> Any:
        """Call one action, returning a refusal as an answer.

        The real actions raise ``_Fail`` for a refused gate; a step
        that must judge a refusal (no trader, a bad offer) would
        otherwise crash. Any exception that carries a ``kind`` and a
        ``reason`` is that action's refusal and becomes ``Refusal``.
        ``GameDead`` and every other exception propagate unchanged.
        """
        action = getattr(self.actions, name)
        try:
            return action(*args, **kwargs)
        except GameDead:
            raise
        except Exception as exc:  # noqa: BLE001 - only named refusals
            if (hasattr(exc, "kind") and hasattr(exc, "reason")
                    and isinstance(getattr(exc, "kind"), str)):
                return Refusal(
                    kind=str(exc.kind), reason=str(exc.reason),
                    evidence=dict(getattr(exc, "evidence", None) or {}))
            raise


# -- the ten steps --------------------------------------------------------

@dataclass(frozen=True)
class Step:
    """One live step: a name, the action it calls, and how it passes."""

    key: str
    number: int
    title: str
    action: str
    run: Callable[[Ctx], dict[str, Any]]


def _demand_ok(res: Any, what: str) -> dict[str, Any]:
    if not getattr(res, "ok", False):
        raise StepFail(
            f"{what} was refused: "
            f"{getattr(res, 'reason', '') or 'no reason given'}",
            {"ok": False, "reason": getattr(res, "reason", "")})
    return {"ok": True}


def depot_view(result: Any) -> dict[str, Any]:
    """The one depot and the traders, from either probe shape.

    ``trade_rehearsal``'s steps are tested against ``{"depot": {...},
    "traders_at_depot": [...]}``, while the real probe returns the
    parsed depot dump (``{"depots": [...], "traders_at_depot":
    [...]}``). Both shapes are normalised here so the step reads the
    game, not a test fixture. Two depots (or none) give ``depot``
    None, which the caller reports with its own words.
    """
    rec = result if isinstance(result, dict) else {}
    if isinstance(rec.get("depot"), dict):
        depot = rec["depot"]
        return {"depot": depot,
                "items": _depot_item_ids(depot.get("items")),
                "traders_at_depot": (rec.get("traders_at_depot")
                                     or depot.get("traders_at_depot")
                                     or [])}
    depots = rec.get("depots") or []
    depot = depots[0] if len(depots) == 1 and isinstance(
        depots[0], dict) else None
    if depot is not None:
        depot = dict(depot)
        depot["trade_flags"] = {
            "trader_requested": bool(depot.get("trader_requested")),
            "anyone_can_trade": bool(depot.get("anyone_can_trade")),
        }
    return {"depot": depot,
            "items": _depot_item_ids((depot or {}).get("items")),
            "traders_at_depot": rec.get("traders_at_depot") or []}


def _depot_item_ids(items: Any) -> list[int]:
    """Item ids at the depot, from either probe shape."""
    out = []
    for row in items or []:
        if isinstance(row, dict):
            value = row.get("id", row.get("item_id"))
        else:
            value = row
        if isinstance(value, int) and not isinstance(value, bool):
            out.append(value)
    return out


def _with_clock_running(ctx: Ctx, fn: Callable[[], Any]) -> Any:
    """Run a wait with the game clock running, then re-pause.

    The fort loads PAUSED and every screen step wants it paused,
    but a trader and haulers only move while the clock runs: a
    wait behind the pause can only ever time out. The re-pause
    is in a finally, so a failed wait still leaves the fort
    paused for whatever reads it next.
    """
    if ctx.clock is None:
        return fn()
    ctx.clock(False)
    try:
        return fn()
    finally:
        ctx.clock(True)


def screen_open(screen: Any) -> bool:
    """Is a trade screen up? Both probe shapes are accepted.

    The real ``probe_screen`` returns ``is_trade_screen``; the
    rehearsal's own fake reads ``open``. A missing field is False
    (no screen proven), never a guessed yes.
    """
    rec = screen if isinstance(screen, dict) else {}
    if "open" in rec:
        return bool(rec.get("open"))
    return bool(rec.get("is_trade_screen"))


def screen_has_traders(screen: Any) -> bool:
    return bool((screen if isinstance(screen, dict) else {})
                .get("has_traders"))


def selected_rows(screen: Any, side: str) -> list[Any]:
    """The selected rows on one side, from either screen shape.

    The real screen dump carries ``broker`` / ``trader`` rows with a
    ``selected`` flag; the rehearsal's fake carries ``broker_selected``
    / ``trader_selected``. ``side`` is ``sell`` (broker) or ``buy``
    (trader).
    """
    rec = screen if isinstance(screen, dict) else {}
    key = "broker" if side == "sell" else "trader"
    rows = rec.get(key)
    if isinstance(rows, list):
        return [r for r in rows
                if isinstance(r, dict) and r.get("selected")]
    fake_key = "broker_selected" if side == "sell" else "trader_selected"
    return list(rec.get(fake_key) or [])


def job_ids(res: Any) -> list[int]:
    """The created hauling job ids from a trade_move_goods result.

    The action reports them in ``after["jobs"]`` (and the raw records
    in ``detail["jobs"]``); older fakes used ``detail["job_ids"]``.
    All three are read so a rename never reads as "no jobs".
    """
    detail = getattr(res, "detail", None) or {}
    after = getattr(res, "after", None) or {}
    ids = list(after.get("jobs") or detail.get("job_ids") or [])
    if not ids:
        ids = [j.get("job_id") for j in (detail.get("jobs") or [])
               if isinstance(j, dict) and j.get("job_id") is not None]
    return [i for i in ids if isinstance(i, int)]


def _step_no_trader(ctx: Ctx) -> dict[str, Any]:
    """A trade screen cannot open with no trader, and leaves nothing up."""
    res = ctx.call("trade_enter", ctx.client)
    screen = ctx.probe.screen()
    evidence = {"reason": getattr(res, "reason", ""),
                "kind": getattr(res, "kind", ""),
                "screen_open": screen_open(screen)}
    if getattr(res, "ok", False):
        ctx.call("trade_leave", ctx.client)
        raise StepFail(
            "trade_enter opened the screen with no trader at the depot: "
            "the no-trader gate is gone", evidence)
    if screen_open(screen):
        ctx.call("trade_leave", ctx.client)
        raise StepFail(
            "trade_enter refused but left a screen up, which would block "
            "the clock", evidence)
    if "trade_request_trader" not in str(evidence["reason"]):
        raise StepFail(
            "the refusal does not name trade_request_trader as the fix: "
            f"{evidence['reason']!r}", evidence)
    return evidence


def _step_request_trader(ctx: Ctx) -> dict[str, Any]:
    res = ctx.call("trade_request_trader", ctx.client)
    evidence = _demand_ok(res, "trade_request_trader")
    detail = getattr(res, "detail", None) or {}
    view = depot_view(ctx.probe.depot())
    flags = (view.get("depot") or {}).get("trade_flags") or {}
    evidence["trade_flags"] = flags
    evidence["detail"] = detail
    if not (flags.get("trader_requested") or flags.get("anyone_can_trade")):
        raise StepFail(
            "the request returned ok but the depot flags do not read back: "
            f"{flags}", evidence)
    return evidence


def _step_wait_for_trader(ctx: Ctx) -> dict[str, Any]:
    def wait() -> dict[str, Any]:
        waited = 0.0
        deadline = ctx.config.get("trader_wait_s", TRADER_WAIT_S)
        step = ctx.config.get("trader_poll_s", TRADER_POLL_S)
        while waited <= deadline:
            # Announcement auto-pauses stall a wait that only
            # unpaused once (live-verified 2026-12-12: rain
            # paused the trader wait for minutes).
            if ctx.clock is not None:
                ctx.clock(False)
            traders = depot_view(ctx.probe.depot()).get(
                "traders_at_depot") or []
            if traders:
                return {"traders_at_depot": traders,
                        "waited_s": round(waited, 1)}
            ctx.sleep(step)
            waited += step
        raise StepFail(
            f"no trader reached the depot within {deadline:.0f}s "
            "of the request; the broker may be unreachable or "
            "asleep")
    return _with_clock_running(ctx, wait)


def _step_move_goods(ctx: Ctx) -> dict[str, Any]:
    items = ctx.items("sell_items")
    # Moving hauls whole stacks; a count is for the confirm, and
    # the move action refuses one.
    move_items = [{"item_id": i["item_id"]} for i in items]
    res = ctx.call("trade_move_goods", ctx.client, move_items)
    evidence = _demand_ok(res, "trade_move_goods")
    ids = job_ids(res)
    evidence["job_ids"] = ids
    if not ids:
        raise StepFail(
            "the move returned ok with no hauling job ids in its "
            f"result: {getattr(res, 'detail', None)!r}", evidence)
    # Marked is not arrived: the sell selection needs the goods
    # AT the depot, so wait (clock running) until the depot
    # read-back lists every one of them.
    wanted = [i["item_id"] for i in items]

    def wait() -> dict[str, Any]:
        waited = 0.0
        deadline = ctx.config.get("goods_wait_s", GOODS_WAIT_S)
        step = ctx.config.get("trader_poll_s", TRADER_POLL_S)
        while waited <= deadline:
            if ctx.clock is not None:
                ctx.clock(False)
            at = depot_view(ctx.probe.depot()).get("items") or []
            if all(i in at for i in wanted):
                return {"arrived": wanted,
                        "waited_s": round(waited, 1)}
            ctx.sleep(step)
            waited += step
        at = depot_view(ctx.probe.depot()).get("items") or []
        raise StepFail(
            f"goods {wanted} did not reach the depot within "
            f"{deadline:.0f}s (depot holds {at}); the haulers may "
            "be unreachable or the jobs unclaimed", evidence)
    evidence.update(_with_clock_running(ctx, wait))
    return evidence


def _step_enter(ctx: Ctx) -> dict[str, Any]:
    res = ctx.call("trade_enter", ctx.client)
    evidence = _demand_ok(res, "trade_enter")
    screen = ctx.probe.screen()
    evidence["screen"] = {"open": screen_open(screen),
                          "has_traders": screen_has_traders(screen),
                          "depot_id": (screen or {}).get("depot_id")}
    if not screen_open(screen):
        raise StepFail("trade_enter returned ok but the screen does not "
                       "read as open", evidence)
    if not screen_has_traders(screen):
        raise StepFail("the trade screen is up but reports no traders",
                       evidence)
    return evidence


def _selected_ids(rows: list[Any]) -> list[int]:
    out = []
    for row in rows:
        if isinstance(row, dict):
            value = row.get("id", row.get("item_id"))
        else:
            value = row
        if isinstance(value, int) and not isinstance(value, bool):
            out.append(value)
    return out


def _step_select(ctx: Ctx, action: str, key: str, side: str,
                 evidence_key: str) -> dict[str, Any]:
    # ALL the named goods, not the first: the confirm approves
    # the whole list, and a first-item-only selection can never
    # match it.
    items = ctx.items(key)
    res = ctx.call(action, ctx.client, items)
    evidence = _demand_ok(res, action)
    screen = ctx.probe.screen()
    chosen = selected_rows(screen, side)
    evidence[evidence_key] = chosen
    wanted = sorted(i["item_id"] for i in items)
    if sorted(_selected_ids(chosen)) != wanted:
        raise StepFail(
            f"{action} returned ok but the screen's {side} "
            f"selection {_selected_ids(chosen)} does not read back "
            f"as {wanted}", evidence)
    return evidence


def _step_select_sell(ctx: Ctx) -> dict[str, Any]:
    return _step_select(ctx, "trade_sell", "sell_items", "sell",
                        "broker_selected")


def _step_select_buy(ctx: Ctx) -> dict[str, Any]:
    return _step_select(ctx, "trade_buy", "buy_items", "buy",
                        "trader_selected")


def _step_refused_offer(ctx: Ctx) -> dict[str, Any]:
    """A bad offer (nothing for something) must be refused by the game."""
    buy = ctx.items("buy_items")
    res = ctx.call("trade_confirm", ctx.client, sell=[], buy=buy,
                   offer_approved=True)
    detail = getattr(res, "detail", None) or {}
    evidence = {
        "reply": (getattr(res, "evidence", None) or {}).get(
            "trade_reply")
        or detail.get("trade_reply") or detail.get("reply"),
        "reason": getattr(res, "reason", ""),
        "kind": getattr(res, "kind", ""),
        "screen_open": screen_open(ctx.probe.screen())}
    if getattr(res, "ok", False):
        raise StepFail(
            "the game accepted an offer of nothing for something; record "
            "this, it should not happen", evidence)
    if not evidence["reply"]:
        raise StepFail(
            "the refusal named no trade_reply string; the real reply is "
            f"what the fix needs: {evidence['reason']!r}", evidence)
    if not evidence["screen_open"]:
        raise StepFail("a refused offer closed the screen", evidence)
    return evidence


def _step_leave(ctx: Ctx) -> dict[str, Any]:
    res = ctx.call("trade_leave", ctx.client)
    evidence = _demand_ok(res, "trade_leave")
    screen = ctx.probe.screen()
    evidence["screen_open"] = screen_open(screen)
    if screen_open(screen):
        raise StepFail("trade_leave returned ok but the screen is still "
                       "up", evidence)
    return evidence


def _step_accepted_offer(ctx: Ctx) -> dict[str, Any]:
    """The real trade, proven by the reply AND the moved quantities.

    Step 9 left the screen, discarding the selection, so this
    step re-enters and re-selects everything before confirming.
    """
    sell = ctx.items("sell_items")
    buy = ctx.items("buy_items")
    _demand_ok(ctx.call("trade_enter", ctx.client), "trade_enter")
    _step_select_sell(ctx)
    _step_select_buy(ctx)
    res = ctx.call("trade_confirm", ctx.client, sell=sell, buy=buy,
                   offer_approved=True)
    detail = getattr(res, "detail", None) or {}
    evidence = {
        "reply": (detail.get("trade_reply") or detail.get("reply")
                  or (getattr(res, "after", None) or {}).get("reply")),
        "reason": getattr(res, "reason", ""),
        "effect": detail.get("effect") or {},
        "reentered": True,
    }
    if not getattr(res, "ok", False):
        raise StepFail(
            "the accepted offer failed: "
            f"{evidence['reason'] or 'no reason given'}", evidence)
    if evidence["reply"] != "TradeAccepted":
        raise StepFail(
            f"ok came back with reply {evidence['reply']!r}, not "
            "TradeAccepted", evidence)
    effect = evidence["effect"]
    if not effect:
        raise StepFail(
            "trade_confirm returned ok without the post-trade quantity "
            "read-back; the trade is not proven", evidence)
    if not effect.get("ok"):
        raise StepFail(
            "the trade was accepted but the depot counts do not show the "
            "approved quantities: "
            + "; ".join(effect.get("mismatches") or []), evidence)
    if not effect.get("sold") or not effect.get("bought"):
        raise StepFail(
            "the quantity read-back has an empty sold or bought side; "
            "both were asked for", evidence)
    return evidence


STEPS: list[Step] = [
    Step("no_trader_refusal", 1,
         "a trade screen cannot open with no trader",
         "trade_enter (expect a refusal)", _step_no_trader),
    Step("request_trader", 2, "request a trader at the depot",
         "trade_request_trader", _step_request_trader),
    Step("wait_for_trader", 3, "wait for the trader to reach the depot",
         "probe_depot (clock running until a trader is there)",
         _step_wait_for_trader),
    Step("move_goods", 4,
         "move the goods to the depot and wait for arrival",
         "trade_move_goods + probe_depot (clock running)",
         _step_move_goods),
    Step("enter", 5, "open the trade screen", "trade_enter", _step_enter),
    Step("select_buy", 6, "select caravan goods to take", "trade_buy",
         _step_select_buy),
    Step("refused_offer", 7,
         "a bad offer is refused by the game, screen stays up",
         "trade_confirm (expect a game refusal)",
         _step_refused_offer),
    Step("select_sell", 8, "select fort goods for sale", "trade_sell",
         _step_select_sell),
    Step("leave", 9, "close the trade screen", "trade_leave", _step_leave),
    Step("accepted_offer", 10,
         "re-enter, re-select, and the real trade completes",
         "trade_enter + trade_sell + trade_buy + "
         "trade_confirm (accepted)", _step_accepted_offer),
]


def step_index(key: str, steps: list[Step]) -> int:
    for i, step in enumerate(steps):
        if step.key == key:
            return i
    raise RehearsalError("config", f"no step named {key!r}",
                         f"choose from {[s.key for s in steps]}")


@dataclass
class Result:
    """The rehearsal's outcome and the rows it wrote."""

    rows: list[dict[str, Any]] = field(default_factory=list)
    restarts: int = 0
    ok: bool = False
    failed_step: str = ""
    detail: str = ""


def _stamp(now: Callable[[], float]) -> str:
    return datetime.fromtimestamp(now(), tz=timezone.utc).isoformat(
        timespec="seconds")


def _row(kind: str, *, status: str, now: Callable[[], float],
         **fields: Any) -> dict[str, Any]:
    row = {"schema": RESULT_SCHEMA, "ts": _stamp(now), "kind": kind,
           "status": status}
    row.update(fields)
    return row


def write_rows(path: Path, rows: list[dict[str, Any]]) -> None:
    """Write the rows as JSON Lines, one row per line, atomically."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text("".join(json.dumps(r, sort_keys=True) + "\n"
                           for r in rows), encoding="utf-8")
    tmp.replace(path)


def run_rehearsal(game: Any, *, out_path: Path = DEFAULT_OUT,
                  steps: Optional[list[Step]] = None,
                  config: dict[str, Any] | None = None,
                  dry_run: bool = False,
                  max_restarts: int = 1,
                  env_checks: Optional[list[EnvCheck]] = None,
                  now: Callable[[], float] = time.time,
                  echo: Callable[[str], None] = print) -> Result:
    """Run the gates and the ten steps, writing a row per step.

    Order and failure rules:

    - A failed environment check writes a ``gate`` row and stops
      before the game is touched (``dry_run`` stops here by design).
    - A step that fails its read-back writes a ``fail`` row, and the
      run stops: the next step's read-back depends on this one.
    - A ``GameDead`` with restart budget left restarts the game
      (``game.restart()`` + reload) and only THEN writes a passing
      ``crash_restart`` row, resuming from step 1: the reload
      restores the save, so every earlier step's state (trader
      requested, goods hauled, screen open) is gone and resuming
      mid-sequence would run against a fort that never did them.
      The interrupted step's row is ``interrupted``, not ``fail``.
    - The summary passes only when every step passed, no row
      failed, and cleanup succeeded; it is always the last row.
    - ``game.stop()`` runs on every exit path, including failures, so
      nothing the rehearsal started is left behind.
    """
    steps = list(steps if steps is not None else STEPS)
    config = dict(config or {})
    result = Result()
    ctx = Ctx(client=getattr(game, "client", None),
              actions=getattr(game, "actions", None),
              probe=getattr(game, "probe", None),
              config=config, echo=echo)

    def record(row: dict[str, Any]) -> None:
        result.rows.append(row)
        write_rows(out_path, result.rows)

    def bind() -> None:
        """Re-read the game's live handles from the started game.

        ``Ctx`` is built before ``game.start()``, so its client, its
        actions and its probe are None until the game fills them in
        (found live 2026-12-09: step 1 raised ``'NoneType' object has
        no attribute 'trade_enter'``). A restart builds new ones.
        """
        ctx.client = getattr(game, "client", None)
        ctx.actions = getattr(game, "actions", None)
        ctx.probe = getattr(game, "probe", None)
        clock = getattr(game, "set_paused", None)
        ctx.clock = clock if callable(clock) else None

    checks = env_checks if env_checks is not None else []
    for check in checks:
        record(_row("gate", status="pass" if check.ok else "fail",
                    now=now, name=check.name, detail=check.detail,
                    hint=check.hint))
    bad = first_failure(checks)
    if bad is not None:
        result.ok = False
        result.failed_step = bad.name
        result.detail = f"{bad.detail} — {bad.hint}" if bad.hint \
            else bad.detail

    if dry_run:
        # A dry run still lists the steps when a gate fails: the point
        # of the mode is to show what would run AND what is missing.
        for step in steps:
            record(_row("step", status="planned", now=now,
                        step=step.key, number=step.number,
                        title=step.title, action=step.action,
                        evidence={}))
        if bad is not None:
            record(_row("summary", status="fail", now=now, restarts=0,
                        steps_run=0,
                        detail=f"dry run: gate {bad.name} fails "
                               f"({result.detail}); no game was touched"))
            return result
        result.ok = True
        record(_row("summary", status="pass", now=now, restarts=0,
                    steps_run=0, detail="dry run: no game was touched"))
        return result

    if bad is not None:
        record(_row("summary", status="fail", now=now, restarts=0,
                    steps_run=0, detail=result.detail))
        return result

    restarts_left = max(0, int(max_restarts))
    pending: Optional[RehearsalError] = None
    cleanup_failed = False
    try:
        game.start()
        # The run loads the fort itself: the script's RealGame owns the
        # display, the RPC, load-save, the pause check and the depot
        # gate, and nothing else called it (found live 2026-12-09: the
        # steps ran against the title screen).
        loader = getattr(game, "load_save", None)
        if callable(loader):
            loader()
        bind()
        index = 0
        while index < len(steps):
            step = steps[index]
            echo(f"[{step.number}/10] {step.title} — {step.action}")
            try:
                evidence = step.run(ctx)
            except GameDead as exc:
                if restarts_left <= 0:
                    record(_row("step", status="fail", now=now,
                                step=step.key, number=step.number,
                                title=step.title, action=step.action,
                                evidence={}, detail=f"game died: {exc}"))
                    result.failed_step = step.key
                    result.detail = (
                        f"the game died at step {step.number} "
                        f"({step.key}) and the restart budget is spent: "
                        f"{exc}")
                    break
                restarts_left -= 1
                resume = steps[0].key
                echo(f"  game died at step {step.number}: restarting "
                     f"and resuming from {resume}")
                try:
                    game.restart()
                    game.load_save()
                    bind()
                except RehearsalError as restart_exc:
                    record(_row(
                        "crash_restart", status="fail", now=now,
                        step=step.key, number=step.number,
                        restarts=result.restarts,
                        resume_at=resume,
                        detail="the game stopped answering mid-run "
                               f"({exc}) and the restart failed: "
                               f"{restart_exc.detail}"))
                    raise
                except Exception as restart_exc:  # noqa: BLE001
                    result.failed_step = step.key
                    result.detail = (f"the game died at step "
                                     f"{step.number} ({step.key}) and "
                                     f"the restart failed: "
                                     f"{restart_exc}")
                    record(_row(
                        "crash_restart", status="fail", now=now,
                        step=step.key, number=step.number,
                        restarts=result.restarts,
                        resume_at=resume, detail=result.detail))
                    record(_row("step", status="fail", now=now,
                                step=step.key, number=step.number,
                                title=step.title, action=step.action,
                                evidence={}, detail=result.detail))
                    break
                # The pass row is written only once the restart and
                # reload have actually happened.
                result.restarts += 1
                record(_row("crash_restart", status="pass", now=now,
                            step=step.key, number=step.number,
                            restarts=result.restarts,
                            resume_at=resume,
                            detail="the game stopped answering "
                                   "mid-run (the owner's machine "
                                   "has a known ~8-minute crash "
                                   "window); restarted, save "
                                   "reloaded, resuming from step 1"))
                record(_row("step", status="interrupted", now=now,
                            step=step.key, number=step.number,
                            title=step.title, action=step.action,
                            evidence={},
                            detail=f"interrupted by the game's "
                                   f"death: {exc}; resumed from "
                                   f"{resume} after the reload"))
                index = 0
                continue
            except StepFail as exc:
                record(_row("step", status="fail", now=now,
                            step=step.key, number=step.number,
                            title=step.title, action=step.action,
                            evidence=exc.evidence, detail=exc.detail))
                result.failed_step = step.key
                result.detail = exc.detail
                break
            except RehearsalError:
                raise
            except Exception as exc:  # noqa: BLE001 - transport/step crash
                raise RehearsalError(
                    step.key, f"the step raised {type(exc).__name__}: "
                              f"{exc}",
                    "this is a harness bug or a dead RPC, not a game "
                    "refusal; read the traceback") from exc
            record(_row("step", status="pass", now=now, step=step.key,
                        number=step.number, title=step.title,
                        action=step.action, evidence=evidence))
            index += 1
        else:
            result.ok = True
    except RehearsalError as exc:
        result.ok = False
        result.failed_step = result.failed_step or exc.stage
        result.detail = result.detail or exc.one_line()
        # A stage that stops the run is a gate, and docs/
        # LIVE_TRADE_REHEARSAL.md promises a gate row for it (display,
        # RPC, fort, depot, caravan). Found live 2026-12-09: the depot
        # refusal reached only the summary, so the result file did not
        # carry the reason as its own row.
        if not any(r["kind"] == "gate" and r.get("name") == exc.stage
                   for r in result.rows):
            record(_row("gate", status="fail", now=now, name=exc.stage,
                        detail=exc.detail, hint=exc.hint))
        pending = exc
    finally:
        try:
            game.stop()
        except Exception as exc:  # noqa: BLE001 - cleanup never masks
            cleanup_failed = True
            record(_row("cleanup", status="fail", now=now,
                        detail=f"stop failed: {exc}"))

    # The summary is the last row and passes only on a clean sheet:
    # every step passed (unique keys — a restart re-runs them), no
    # failed row of any kind, and cleanup succeeded. A summary
    # "pass" above a fail row would be a lie in the proof file.
    passed_steps = {r["step"] for r in result.rows
                    if r["kind"] == "step" and r["status"] == "pass"}
    any_fail = any(r["status"] == "fail" for r in result.rows)
    if cleanup_failed:
        result.ok = False
        result.detail = (result.detail + "; " if result.detail
                         else "") + "cleanup stop failed"
    if result.ok and (any_fail or len(passed_steps) != len(steps)):
        result.ok = False
        result.detail = (
            "the run finished with failed rows or unpassed steps "
            f"({sorted(passed_steps)} of "
            f"{[s.key for s in steps]})")
    record(_row("summary",
                status="pass" if result.ok else "fail", now=now,
                restarts=result.restarts,
                steps_run=len(passed_steps),
                detail=("live trade rehearsal passed"
                        + (" (one restart survived)"
                           if result.restarts else ""))
                if result.ok else result.detail))
    if pending is not None:
        raise pending
    return result


class LockFile:
    """One rehearsal at a time, and no lock left behind.

    ``acquire`` refuses when another live pid holds the lock and
    removes a stale one (its pid is gone), so a crash never wedges the
    next run. ``release`` is safe to call twice and never raises.
    """

    def __init__(self, path: Path, *, pid: Optional[int] = None) -> None:
        self.path = Path(path)
        self.pid = os.getpid() if pid is None else pid
        self.held = False

    def acquire(self) -> Optional[str]:
        """Take the lock; return a note when a stale lock was removed."""
        note = None
        if self.path.exists():
            try:
                other = int(self.path.read_text().strip())
            except (OSError, ValueError):
                other = -1
            if other > 0 and _pid_alive(other):
                raise RehearsalError(
                    "lock",
                    f"another rehearsal holds {self.path} (pid {other})",
                    "stop it, or wait; if you are sure it is dead, "
                    f"remove {self.path}")
            note = (f"removed a stale lock at {self.path} "
                    f"(pid {other} is gone)")
            self.path.unlink(missing_ok=True)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(str(self.pid), encoding="utf-8")
        self.held = True
        return note

    def release(self) -> None:
        if not self.held:
            return
        try:
            if self.path.exists() and \
                    self.path.read_text().strip() == str(self.pid):
                self.path.unlink()
        except OSError:
            pass
        finally:
            self.held = False


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def parse_items(text: str) -> list[dict[str, Any]]:
    """"4717, 9001:2" -> [{"item_id": 4717}, {"item_id": 9001, "count": 2}].

    A refusal (not a guess) on anything else: the rehearsal never
    invents a count or an id.
    """
    items: list[dict[str, Any]] = []
    for raw in str(text).split(","):
        piece = raw.strip()
        if not piece:
            continue
        item_id, _, count = piece.partition(":")
        if not item_id.strip().isdigit():
            raise RehearsalError(
                "config", f"bad item id {item_id!r} in {text!r}",
                "write ids as 4717 or 4717:2")
        if any(i["item_id"] == int(item_id) for i in items):
            raise RehearsalError(
                "config", f"item {item_id} is listed twice in "
                          f"{text!r}",
                "name each stack once")
        item: dict[str, Any] = {"item_id": int(item_id)}
        if count.strip():
            if not count.strip().isdigit() or int(count) < 1:
                raise RehearsalError(
                    "config", f"bad count {count!r} in {text!r}",
                    "a count is a whole number of at least 1")
            item["count"] = int(count)
        items.append(item)
    if not items:
        raise RehearsalError("config", f"no items in {text!r}",
                             "write ids as 4717 or 4717:2")
    return items
