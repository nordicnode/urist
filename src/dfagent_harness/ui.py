"""UI-keystroke actions for the DF Agent Harness (phase 4).

Some things have no Lua/RPC API at all in DFHack 0.47.05-r8 and can
only be done through the game's own menus: noble appointments and
stockpile creation. This module drives those menus with xdotool
keystrokes sent to the DF window on the Xvfb display (the proven
path from SETUP.md: ``xdotool key --window <wid> <key>``; there is
no window manager, so ``windowactivate`` fails and keys go straight
to the window).

Every function here VERIFIES its effect by re-reading game state
through the observation layer afterwards — a keystroke sequence is
never trusted on its own. A mismatch is reported honestly, never
silently accepted. Screenshots are saved to the daemon log dir when
``screenshot_dir`` is given, for debugging a failed sequence.

These functions need the game window to be at dwarfmode (the main
fortress view) on entry, and they leave it there on exit.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Optional

from dfhack_rpc import DFHackClient

from . import observe
from .actions import _run_helper, nobles as probe_nobles
from .moods import (INSANE_MOOD_ID_TO_NAME, INSANE_MOOD_NAMES,
                    is_insane as _is_insane)

__all__ = ["appoint_noble", "create_stockpile", "set_cursor", "get_cursor",
           "ensure_map_view", "get_focus", "df_window_id", "dismiss_dialog",
           "activate_justice", "interrogate",
           "DIALOG_KEYS", "NO_FORT_FOCI", "fort_loaded", "fort_loaded_world"]

log = logging.getLogger(__name__)

#: xdotool key names for the nobles/stockpile menus.
_KEY_DELAY = 0.35

#: DFHack focus string of the main fortress view.
_MAP_FOCUS = "dwarfmode/Default"

#: Modal dialogs the daemon may dismiss on its own, and the key that
#: closes each (verified live 2026-11-26: the outpost liaison meeting
#: opens as textviewer (greeting) then topicmeeting ("a - Finish
#: peeking in on conversation") and freezes the tick while it is up).
#: Anything else is left alone and logged — a wrong key on an
#: unknown screen can do real damage (confirm a trade, abandon the
#: fort), so only these are ever auto-dismissed.
DIALOG_KEYS: dict[str, str] = {
    "topicmeeting": "a",
    "textviewer": "Return",
    # The liaison's trade-request list ("ESC: Done" in the footer).
    # ESC returns to the topic screen, where "a" finishes the meeting.
    "topicmeeting_takerequests": "Escape",
    # The trade agreement list ("ESC: Done" in the footer). All
    # priorities are 0, so ESC agrees to supply nothing.
    "requestagreement": "Escape",
}


#: Focus strings that mean no fort is loaded (title / load / movie).
#: While the game is on one of these, the world is absent or
#: mid-rebuild and world-state Lua reads are unsafe — verified live
#: 2026-11-26: full collects during map load crashed DF twice
#: (double-free abort at "Resetting textures"). The poller and the
#: planner probe the focus first and skip the cycle while the game
#: is on one of these; getCurFocus itself reads GUI state only.
NO_FORT_FOCI = frozenset({"movieplayer", "title", "loadgame",
                          "dfhack/lua"})


def fort_loaded(focus: Optional[str]) -> bool:
    """True when a fort is loaded (world state is safe to read)."""
    if not focus:
        return False
    if focus in NO_FORT_FOCI:
        return False
    if focus.startswith("dfhack/lua/"):
        return False
    return True


def fort_loaded_world(client: DFHackClient,
                      timeout: float = 10.0) -> Optional[bool]:
    """Is a dwarf-mode world loaded, whatever the focus says? (VG-50)

    Runs ``probe_world_state.lua``: ``dfhack.isWorldLoaded()`` plus
    the gametype. True only when the world is loaded AND the
    gametype is DWARF_MAIN (fortress mode — the exact string live
    DFHack returns for ``df.game_type[df.global.gametype]``; the
    bare "DWARF" string is not a real gametype and must never
    match); False when the probe ran and says otherwise (no world,
    or adventure/legends mode); None when
    the probe failed or the reply is malformed — unknown, never a
    guessed value. Never raises: a failed probe is the caller's
    "unknown", not a crash.

    Only two globals are read (no world walk): the 2026-11-26
    map-load crashes came from full collects, and this probe is
    deliberately not one. Callers still only run it on dfhack/lua/*
    foci, never on title/loadgame/movieplayer — those genuinely mean
    no fort.
    """
    from .actions import _run_helper

    try:
        out = _run_helper(client, "probe_world_state.lua", {},
                          timeout=timeout)
    except Exception:  # noqa: BLE001 - unknown, not "no fort"
        return None
    if not isinstance(out, dict) or not out.get("ok"):
        return None
    loaded = out.get("world_loaded")
    gametype = out.get("gametype")
    if not isinstance(loaded, bool) or not isinstance(gametype, str):
        return None
    return loaded and gametype == "DWARF_MAIN"


def dismiss_dialog(client: DFHackClient, display: str,
                   timeout: float = 10.0) -> dict[str, Any]:
    """Dismiss a known modal dialog (liaison meeting) and return to
    the map view. Sends at most 3 keys, re-probing focus after each,
    and stops as soon as the focus reads dwarfmode/Default. Returns
    ``{"ok", "focus", "steps"}``; ok is False for an unknown dialog
    (left alone) or a failed probe/keystroke.

    ``display`` is required (no default): the display is a property
    of the daemon instance, and a guessed display could send keys
    to another fort's game (a scratch daemon must never fall back
    to the live :99). Pass the daemon's own display explicitly.

    The probe timeout is short (10s, not the usual 30s): a probe
    slower than that means the RPC server is busy, and failing fast
    so the daemon retries next tick beats burning 30s per probe
    while the meeting waits.
    """
    wid = df_window_id(display)
    if wid is None:
        return {"ok": False, "focus": "no DF window", "steps": []}
    steps: list[str] = []
    for _ in range(3):
        try:
            focus = get_focus(client, timeout=timeout).get("focus")
        except Exception as exc:  # noqa: BLE001 - probe failed
            return {"ok": False,
                    "focus": f"focus probe failed: {exc}", "steps": steps}
        if focus == _MAP_FOCUS:
            return {"ok": True, "focus": focus, "steps": steps}
        key = DIALOG_KEYS.get(str(focus))
        if key is None:
            return {"ok": False, "focus": str(focus), "steps": steps}
        try:
            _keys(wid, display, key)
        except subprocess.CalledProcessError as exc:
            return {"ok": False, "focus": f"xdotool failed: {exc}",
                    "steps": steps}
        steps.append(f"{focus}:{key}")
        time.sleep(0.5)
    try:
        focus = get_focus(client, timeout=timeout).get("focus")
    except Exception as exc:  # noqa: BLE001 - probe failed
        return {"ok": False, "focus": f"focus probe failed: {exc}",
                "steps": steps}
    return {"ok": focus == _MAP_FOCUS, "focus": str(focus),
            "steps": steps}


def get_focus(client: DFHackClient,
              timeout: float = 30.0) -> dict[str, Any]:
    """Current DFHack GUI focus string (``dwarfmode/Default`` is the
    main map view). A sub-screen freezes the tick even when the pause
    flag is clear — every UI helper checks this before and after
    sending keys."""
    from .actions import _run_helper
    return _run_helper(client, "probe_focus.lua", {}, timeout=timeout)


def ensure_map_view(client: DFHackClient, wid: str, display: str,
                    timeout: float = 30.0) -> tuple[bool, str]:
    """Get the game back to the main map view, if it is not there.

    ``display`` is required (no default) — see dismiss_dialog.

    Probes the focus; while it is not ``dwarfmode/Default`` (and not
    already failing), sends Escape and re-probes, up to 3 times.
    Returns ``(True, focus)`` on the map view, else ``(False, focus)``
    — the caller must not send menu keys in that case. Escape from
    the map view opens the Options menu, so this stops as soon as the
    focus reads Default and never sends a blind extra Escape.
    """
    for _ in range(4):
        try:
            focus = get_focus(client, timeout=timeout).get("focus")
        except Exception as exc:  # noqa: BLE001 - probe failed
            return False, f"focus probe failed: {exc}"
        if focus == _MAP_FOCUS:
            return True, focus
        try:
            _keys(wid, display, "Escape")
        except subprocess.CalledProcessError as exc:
            return False, f"xdotool failed: {exc}"
        time.sleep(0.5)
    try:
        focus = get_focus(client, timeout=timeout).get("focus")
    except Exception as exc:  # noqa: BLE001 - probe failed
        return False, f"focus probe failed: {exc}"
    return focus == _MAP_FOCUS, str(focus)


def df_window_id(display: str) -> Optional[str]:
    """X window id of the Dwarf Fortress window, or None.

    ``display`` is required (no default) — see dismiss_dialog.

    Searched by WM_CLASS, not by name. The game window's WM_NAME
    is UTF-8-typed once DFHack's title-start-rename tweak runs, and
    xdotool --name only sees STRING-typed names, so a --name query
    is blind to the real window (verified 2026-11-28: --name
    "Dwarf Fortress" returned nothing on :99, :98 and :97 while
    the game was up on all three). The 10x10 unmapped helper
    window carries the STRING name "Dwarf_Fortress" (underscore),
    which --name "Dwarf Fortress" does not match either. --class
    finds both windows; --onlyvisible excludes the unmapped helper
    and leaves exactly the viewable game window.

    That class search is only the first step. On the scratch fort
    (:98) the class search can find nothing while the game is up:
    the game window 2097153 is 10x10 unmapped (class
    Dwarf_Fortress), so --onlyvisible filters it out, and 2097154
    is a 1x1 helper with no class. When the class search finds
    nothing, the lookup falls back to listing every visible
    window (``--class ".*"`` matches classless windows too,
    verified live on :98) and picking the largest one at least
    100x100 — the helpers are 10x10 and 1x1, so geometry is what
    tells them apart. The X root window must never be that pick:
    --onlyvisible lists it (it is always "visible"), it fills
    the 1024x768 screen, and keys sent to it are silently lost.
    (Verified live 2026-12-02: window 935 is the root, no
    WM_CLASS, no WM_NAME, no key masks; ``xdotool key --window
    935 n`` changed nothing. The mapped game window took no X
    keys either — a DF/SDL problem no lookup can fix — so the
    lookup must fail loud instead of keying the root.) The
    fallback therefore requires each candidate to report an
    owning process (``getwindowpid``, _NET_WM_PID, which SDL sets
    on the game window whatever its class is); the root has none
    and is skipped. A window id is only ever a digit string from
    xdotool's own output; anything else is ignored.

    xdotool is resolved from the caller's PATH (shutil.which), not
    from a hardcoded PATH: after a VM replacement apt may be locked
    and recover.sh falls back to an extracted xdotool under
    scratch/tools, which a hardcoded PATH=/usr/bin:/bin can never
    see. A hardcoded PATH made this lookup silently return None
    even while DF was up (observed 2026-11-28: the S3 screening
    failed "no DF window on :97" with the game running and a
    visible window, because xdotool only existed in scratch/tools).
    Callers that drive DF after a replacement source
    scratch/tools-env.sh so the extracted xdotool is on PATH.
    """
    xdotool = shutil.which("xdotool")
    if xdotool is None:
        return None
    # Inherit the caller's environment (like _keys), overriding
    # only DISPLAY: the extracted scratch/tools xdotool needs
    # LD_LIBRARY_PATH to load libxdo at all, and a stripped
    # env made every lookup return None with the game up
    # (live scratch 2026-12-08: manager + broker appoints
    # failed "no Dwarf Fortress window" on a display where
    # xdotool search found the window from the shell).
    env = dict(os.environ)
    env["DISPLAY"] = display
    try:
        out = subprocess.run(
            [xdotool, "search", "--onlyvisible", "--class",
             "Dwarf_Fortress"],
            capture_output=True, text=True, timeout=10, env=env,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    lines = [ln.strip() for ln in out.stdout.splitlines() if ln.strip()]
    # Return the LAST match: a stale window from a previous run can
    # linger (its process killed but the X window not yet reaped),
    # and the newest window is the live DF. Returning the first
    # match picked the stale one and every key send failed with
    # BadWindow (observed 2026-11-28 on a desktop Xvfb).
    ids = [ln for ln in lines if ln.isdigit()]
    if ids:
        return ids[-1]
    return _largest_visible_window(xdotool, display, env)


#: Minimum game-window side for the geometry fallback in
#: :func:`df_window_id`. The game window fills the 1024x768 Xvfb
#: screen; the DF helper windows are 10x10 and 1x1. Anything below
#: this cannot be the game, whatever its class or name says.
_MIN_GAME_WINDOW_SIDE = 100


def _parse_geometry_shell(text: str) -> Optional[tuple[int, int]]:
    """Parse ``xdotool getwindowgeometry --shell`` output to
    ``(width, height)``, or None when it is missing or malformed.

    The output is ``KEY=value`` lines (WINDOW, X, Y, WIDTH,
    HEIGHT, SCREEN). Only WIDTH/HEIGHT matter here; anything else
    is ignored. A non-integer, negative, or absent WIDTH/HEIGHT
    makes the whole result unusable — never a guessed size, since
    a wrong size could make the fallback pick a helper window.
    """
    width: Optional[int] = None
    height: Optional[int] = None
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("WIDTH="):
            try:
                width = int(line.split("=", 1)[1].strip())
            except ValueError:
                return None
        elif line.startswith("HEIGHT="):
            try:
                height = int(line.split("=", 1)[1].strip())
            except ValueError:
                return None
    if width is None or height is None:
        return None
    if width < 0 or height < 0:
        return None
    return (width, height)


def _largest_visible_window(xdotool: str, display: str,
                            env: dict[str, str]) -> Optional[str]:
    """Fallback for :func:`df_window_id`: the largest visible
    window at least 100x100 with an owning process, or None.

    Used when the ``--class Dwarf_Fortress`` search finds nothing
    — a classless game window can never match a class query.
    ``--class ".*"`` lists every visible window (xdotool treats
    a missing class as an empty string, which ``.*`` matches —
    verified live on :98), and each candidate is measured with
    ``getwindowgeometry``. Helpers (10x10, 1x1) fall below the
    minimum side and are excluded; the game window (1024x768)
    wins on area. On an area tie the later-listed window wins,
    mirroring the last-match rule of the class search. A window
    whose geometry cannot be read (raced away, malformed output)
    is skipped, never trusted.

    The X root window is listed too and fills the screen, so it
    would win on area — and keys sent to it are silently lost
    (verified live 2026-12-02 on :98: window 935 is the root;
    ``xdotool key --window 935 n`` changed nothing). The root
    has no owning process, so every candidate must also report
    one via ``getwindowpid`` (_NET_WM_PID, which SDL sets on the
    game window whatever its class is); a window with no pid is
    skipped. Failing loud ("no DF window") beats keying the
    root.
    """
    try:
        out = subprocess.run(
            [xdotool, "search", "--onlyvisible", "--class", ".*"],
            capture_output=True, text=True, timeout=10, env=env,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    best: Optional[str] = None
    best_area = 0
    for line in out.stdout.splitlines():
        wid = line.strip()
        if not wid.isdigit():
            continue
        try:
            geo = subprocess.run(
                [xdotool, "getwindowgeometry", "--shell", wid],
                capture_output=True, text=True, timeout=10, env=env,
            )
        except (OSError, subprocess.SubprocessError):
            continue
        size = _parse_geometry_shell(geo.stdout)
        if size is None:
            continue
        width, height = size
        if (width < _MIN_GAME_WINDOW_SIDE
                or height < _MIN_GAME_WINDOW_SIDE):
            continue
        # The X root window is listed by --onlyvisible (it is
        # always "visible") and fills the screen, so it would win
        # on area every time — and keys sent to it are silently
        # lost, the game never sees them (verified live 2026-12-02
        # on :98: window 935 is the root, 1024x768, no WM_CLASS,
        # no WM_NAME, no key masks; xdotool keys to it changed
        # nothing). The root has no owning process, so a candidate
        # must report one via getwindowpid (_NET_WM_PID, which SDL
        # sets on the game window whatever its class is). A window
        # with no pid is skipped, never trusted — better to fail
        # loud ("no DF window") than to key the root.
        try:
            pid = subprocess.run(
                [xdotool, "getwindowpid", wid],
                capture_output=True, text=True, timeout=10, env=env,
            )
        except (OSError, subprocess.SubprocessError):
            continue
        if not pid.stdout.strip().isdigit():
            continue
        if width * height >= best_area:
            best, best_area = wid, width * height
    return best


def _keys(wid: str, display: str, *keys: str,
          delay: float = _KEY_DELAY) -> None:
    """Send keys to the DF window, one xdotool call per key."""
    import os
    env = dict(os.environ)
    env["DISPLAY"] = display
    for key in keys:
        subprocess.run(
            ["xdotool", "key", "--window", wid, key],
            capture_output=True, timeout=10, env=env, check=True)
        if delay:
            time.sleep(delay)


def _screenshot(display: str, path: Path) -> bool:
    """Save a screenshot of the display; True iff a PNG was written.

    Diagnostics only, so this never raises into the appoint /
    stockpile sequence — but it must not silently no-op either
    (appoint incidentals): the old version shelled out to ``xwd``
    + ``convert`` and swallowed every failure, so on a machine
    without ``xwd`` (Mikey's) it produced nothing and said
    nothing, and a nonzero exit from either tool was ignored
    even where both exist. Now it tries, in order, ``xwd`` +
    ``convert``, ImageMagick ``import`` (present on Mikey's
    machine, where the appoint track used it by hand), and
    ``scrot``; each attempt must exit 0 and leave a non-empty
    file. If no route works it logs a warning naming what was
    tried and returns False.
    """
    env = dict(os.environ)
    env["DISPLAY"] = display
    search_path = env.get("PATH")

    def _run(argv: list[str]) -> str | None:
        """Run one tool; None on success, else why it failed."""
        try:
            proc = subprocess.run(argv, capture_output=True,
                                  timeout=15, env=env)
        except Exception as exc:  # noqa: BLE001 - reported, not raised
            return f"{argv[0]}: {exc}"
        if proc.returncode != 0:
            detail = proc.stderr.decode(errors="replace").strip()
            return (f"{argv[0]} exited {proc.returncode}"
                    + (f": {detail[:200]}" if detail else ""))
        return None

    def _written() -> bool:
        try:
            return path.is_file() and path.stat().st_size > 0
        except OSError:
            return False

    failures: list[str] = []
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        # A stale file from an earlier call must not count as
        # this call's success.
        path.unlink(missing_ok=True)
    except OSError as exc:
        log.warning("screenshot %s failed: cannot prepare %s: %s",
                    path, path.parent, exc)
        return False
    # xwd + convert (the original route; both must exist).
    if shutil.which("xwd", path=search_path) and \
            shutil.which("convert", path=search_path):
        xwd = path.with_suffix(".xwd")
        err = _run(["xwd", "-root", "-silent", "-out", str(xwd)])
        if err is None:
            err = _run(["convert", str(xwd), str(path)])
        if err is None and _written():
            return True
        failures.append(err or "xwd+convert wrote no file")
    else:
        failures.append("xwd/convert not on PATH")
    # ImageMagick import writes PNG directly, no xwd needed.
    if shutil.which("import", path=search_path):
        err = _run(["import", "-window", "root", str(path)])
        if err is None and _written():
            return True
        failures.append(err or "import wrote no file")
    else:
        failures.append("import not on PATH")
    if shutil.which("scrot", path=search_path):
        err = _run(["scrot", "-o", str(path)])
        if err is None and _written():
            return True
        failures.append(err or "scrot wrote no file")
    else:
        failures.append("scrot not on PATH")
    log.warning("screenshot %s failed on display %s: %s",
                path, display, "; ".join(failures))
    return False


def set_cursor(client: DFHackClient, x: int, y: int, z: int,
               timeout: float = 30.0) -> dict[str, Any]:
    """Move the map cursor (``df.global.cursor`` — verified live:
    it reads -30000 when unset and holds a written value)."""
    prelude = (Path(__file__).resolve().parent / "lua" / "json.lua"
               ).read_text()
    code = (f"df.global.cursor.x = {x}\n"
            f"df.global.cursor.y = {y}\n"
            f"df.global.cursor.z = {z}\n"
            f"result = {{ok = true, cursor = dfh_arr({{"
            f"df.global.cursor.x, df.global.cursor.y, "
            f"df.global.cursor.z}})}}\n"
            f"dfh_print(result)\n")
    return client.run_lua_json(prelude + "\n" + code, timeout=timeout)


def get_cursor(client: DFHackClient,
               timeout: float = 30.0) -> dict[str, Any]:
    """Read the map cursor."""
    code = ("result = {ok = true, cursor = dfh_arr({"
            "df.global.cursor.x, df.global.cursor.y, "
            "df.global.cursor.z})}\n"
            "dfh_print(result)\n")
    prelude = (Path(__file__).resolve().parent / "lua" / "json.lua"
               ).read_text()
    return client.run_lua_json(prelude + "\n" + code, timeout=timeout)


def _adult_citizens(client: DFHackClient,
                    timeout: float = 30.0) -> list[dict[str, Any]]:
    """Citizens in observe order, excluding children (children cannot
    hold noble positions — they do not appear in the chooser list)."""
    state = observe.collect(client, sections=("units",), timeout=timeout)
    return [c for c in (state.get("units") or {}).get("citizens") or []
            if c.get("profession") != "Dwarven Child"]


def _insane_label(citizen: dict[str, Any]) -> str:
    """'Melancholy' / 'Raving' / 'Berserk' for an insane citizen,
    'insane' when the mood cannot be named. The name-first
    order is kept from the pre-unification copy (see
    planner._insane_mood_label): on a record whose id and name
    disagree, the name wins. The sets/map are the canonical
    moods ones (lp21-shared-helper)."""
    name = citizen.get("mood_name")
    if isinstance(name, str) and name in INSANE_MOOD_NAMES:
        return name
    mood = citizen.get("mood")
    if isinstance(mood, int) and not isinstance(mood, bool):
        return INSANE_MOOD_ID_TO_NAME.get(mood, "insane")
    return "insane"


def _chooser_dismissed_note(client: DFHackClient, wid: str,
                            display: str,
                            timeout: float = 30.0) -> str:
    """Dismiss an open chooser back to the map view and name the
    outcome. Every failure exit after the chooser is confirmed
    open goes through here: a chooser left open blocks the
    planner loop (live 2026-12-05 — an insane target never
    appears in the chooser, the navigation gave up after 21
    advances, and the open Appoint screen stalled everything
    after it until a manual ensure_map_view)."""
    on_map, focus = ensure_map_view(client, wid, display,
                                    timeout=timeout)
    if on_map:
        return "; chooser dismissed, game back on the map view"
    return (f"; chooser dismissal failed (focus {focus!r}) — "
            "game may still be on the Appoint screen")


#: Lua for :func:`_chooser_selected_unit`: the unit id currently
#: selected in a choose-unit screen (``dfhack.gui.getSelectedUnit``),
#: or no ``selected`` key when nothing is selected ("Leave Vacant").
#: DFHack also prints "No unit is selected in the UI." to the
#: console first in that case, so callers must read the RAW text,
#: not ``run_lua_json`` — the console line precedes the JSON object.
_CHOOSER_SELECTION_LUA = """
local u = dfhack.gui.getSelectedUnit()
if u == nil then
  result = {ok = true, selected = nil}
else
  result = {ok = true, selected = u.id}
end
dfh_print(result)
"""


def _chooser_selected_unit(client: DFHackClient,
                           timeout: float = 30.0
                           ) -> tuple[Optional[int], Optional[str]]:
    """Unit id selected in the noble chooser, or None for 'Leave
    Vacant'. Returns ``(selected, error)``: ``error`` is None on
    success. A read failure is an error, never a guess — the caller
    refuses rather than keying blind.
    """
    prelude = (Path(__file__).resolve().parent / "lua" / "json.lua"
               ).read_text()
    try:
        text = client.run_lua(prelude + "\n" + _CHOOSER_SELECTION_LUA,
                              timeout=timeout)
    except Exception as exc:  # noqa: BLE001 - read failed
        return None, f"chooser selection read failed: {exc}"
    if "No unit is selected in the UI." in text:
        return None, None
    for line in reversed(text.strip().splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            data = json.loads(line)
        except ValueError:
            return None, ("chooser selection read unparsable: "
                          f"{text!r}")
        sel = data.get("selected")
        if sel is None:
            return None, None
        if isinstance(sel, int) and not isinstance(sel, bool):
            return sel, None
        return None, f"chooser selection not a unit id: {sel!r}"
    return None, f"chooser selection read gave no JSON: {text!r}"


#: Harness position -> noble-screen position codes. A fort's
#: expedition leader becomes its mayor at population 50 and its
#: sheriff becomes captain of the guard, so the leader/sheriff
#: rows change code (verified live 2026-12-06: S2's screen lists
#: MAYOR / CAPTAIN_OF_THE_GUARD where the pre-mayor fort lists
#: EXPEDITION_LEADER / SHERIFF). The other positions keep their
#: code on both forts. The rows are read off the live screen by
#: probe_noble_screen.lua — no order is hardcoded anywhere.
_NOBLE_POSITION_CODES: dict[str, tuple[str, ...]] = {
    "expedition_leader": ("EXPEDITION_LEADER", "MAYOR"),
    "militia_commander": ("MILITIA_COMMANDER",),
    "sheriff": ("SHERIFF", "CAPTAIN_OF_THE_GUARD"),
    "hammerer": ("HAMMERER",),
    "manager": ("MANAGER",),
    "chief_medical_dwarf": ("CHIEF_MEDICAL_DWARF",),
    "broker": ("BROKER",),
    "bookkeeper": ("BOOKKEEPER",),
}


def _noble_screen(client: DFHackClient,
                  timeout: float = 30.0) -> dict[str, Any]:
    """Run probe_noble_screen.lua; return its parsed JSON object.

    Transport/parse failures raise (the caller refuses); a helper
    that ran and reports ok=false returns its dict unchanged.
    """
    return _run_helper(client, "probe_noble_screen.lua", {},
                       timeout=timeout)


def _parse_noble_screen(out: dict[str, Any]
                        ) -> tuple[list[dict[str, Any]], int]:
    """Validate a probe_noble_screen.lua result.

    The json.lua prelude encodes Lua sequences as objects with
    1-based string keys ("1", "2", ...), so ``rows`` arrives as a
    dict, not a list. Every row carries its own 0-based display
    index (``row``) — that is the navigation target, not the key.
    Raises ValueError on any malformed shape: the caller refuses
    rather than navigating on a guessed row.
    """
    rows_raw = out.get("rows")
    if not isinstance(rows_raw, dict) or not rows_raw:
        raise ValueError(
            f"nobles rows not a non-empty object: {rows_raw!r:.200}")
    try:
        by_index = {int(k): v for k, v in rows_raw.items()}
    except (TypeError, ValueError):
        raise ValueError(
            "nobles row keys not integers: "
            f"{list(rows_raw)[:8]!r}") from None
    keys = sorted(by_index)
    if keys != list(range(1, len(keys) + 1)):
        raise ValueError(f"nobles row keys not 1..n: {keys!r}")
    rows: list[dict[str, Any]] = []
    for i, key in enumerate(keys):
        row = by_index[key]
        if not isinstance(row, dict):
            raise ValueError(
                f"nobles row {key} not an object: {row!r:.200}")
        for field in ("row", "position_id", "assignment_id",
                      "precedence"):
            value = row.get(field)
            if not isinstance(value, int) or isinstance(value, bool):
                raise ValueError(
                    f"nobles row {key} field {field!r} not an int: "
                    f"{value!r}")
        code = row.get("code")
        if not isinstance(code, str) or not code:
            raise ValueError(
                f"nobles row {key} code not a string: {code!r}")
        if row["row"] != i:
            raise ValueError(
                f"nobles row {key} index {row['row']} != {i}")
        rows.append(row)
    cursor = out.get("cursor")
    if not isinstance(cursor, int) or isinstance(cursor, bool):
        raise ValueError(f"nobles cursor not an int: {cursor!r}")
    if not 0 <= cursor < len(rows):
        raise ValueError(
            f"nobles cursor {cursor} out of range for "
            f"{len(rows)} rows")
    return rows, cursor


def _noble_row(rows: list[dict[str, Any]],
               position: str) -> Optional[int]:
    """Display row of a harness position, or None when the screen
    has no row for it. The first code match wins (a position maps
    to one code per fort — e.g. sheriff is SHERIFF pre-mayor,
    CAPTAIN_OF_THE_GUARD after)."""
    codes = _NOBLE_POSITION_CODES.get(position)
    if codes is None:
        return None
    for row in rows:
        if row["code"] in codes:
            return row["row"]
    return None


def appoint_noble(client: DFHackClient, position: str, unit_id: int,
                  display: str,
                  screenshot_dir: Optional[Path] = None,
                  timeout: float = 30.0) -> dict[str, Any]:
    """Appoint a citizen to a noble position via the nobles screen.

    ``position`` is one of ``manager`` / ``broker`` / ``bookkeeper``
    (also ``militia_commander`` / ``sheriff`` / ``hammerer`` /
    ``chief_medical_dwarf`` work — same screen, same mechanism).
    Verified live 2026-11-26: the Lua-write path does NOT register
    (nobles screen stays VACANT), the UI path does. The chooser
    list is "Leave Vacant" first, then the adult citizens — but
    NOT in observe order: the game sorts dwarves with skill in
    the position's relevant set to the top by skill total
    (manager: ORGANIZATION — Litast, the only dwarf with any,
    sorts first; broker: the social-skill sum), ties in observe
    order (verified live 2026-12-04 on the 21-citizen smelt-played
    fort). A blind Down-count from the observe index therefore
    appoints the wrong dwarf whenever any dwarf outranks the
    target (smelt: Lòr 5410 -> Olon 5409). The chooser is
    navigated closed-loop instead: the selection is read back
    (``dfhack.gui.getSelectedUnit``) after every Down, and the
    loop stops on the target — no ordering is assumed.

    The position list is navigated the same closed-loop way: the
    rows are read off the live screen (probe_noble_screen.lua)
    and the target row is found by position code, never by a
    hardcoded index — the order changes when the expedition
    leader becomes mayor (population >= 50): the pre-mayor fort
    lists expedition leader / militia commander / sheriff /
    hammerer / manager / ... while S2 lists mayor / captain of
    the guard / dungeon master / militia commander / hammerer /
    manager / ... (verified live 2026-12-06). The hardcoded
    order sent 4 Downs to the hammerer row on S2 and appointed
    Kib Rakustzim hammerer twice (decisions 2999/3046) while
    the manager read-back stayed []. The cursor is re-read
    after every Down/Up and the loop stops on the target row,
    refusing on a stall; a position with no row on this fort
    refuses rather than navigating blind.

    On an occupied seat Return views the holder (focus 'unit')
    instead of opening the chooser: the call then replaces via
    'r' — Escape back to the nobles list, 'r' to open the
    chooser, then the same closed-loop navigation (verified live
    2026-12-04: Escape from the holder view lands on
    layer_noblelist/List with the cursor still on the position;
    'r' opens layer_noblelist/Appoint on Leave Vacant, on both
    occupied and vacant seats). The read-back verifies the new
    holder is in the seat and the old holder is out of it.

    Returns ``{"ok": bool, "reason": str, "appointed": {...}|None}``.

    ``display`` is required (no default) — see dismiss_dialog.
    """
    pos_key = {"manager": "MANAGE_PRODUCTION",
               "broker": "TRADE",
               "bookkeeper": "ACCOUNTING"}.get(position)
    if position not in _NOBLE_POSITION_CODES:
        return {"ok": False,
                "reason": f"unknown noble position {position!r}",
                "appointed": None}
    wid = df_window_id(display)
    if wid is None:
        return {"ok": False,
                "reason": "no Dwarf Fortress window found on "
                          f"display {display}",
                "appointed": None}
    # Never send menu keys into an unknown screen: a stuck sub-screen
    # freezes the tick, and keys meant for the nobles menu would
    # navigate whatever is actually open instead.
    on_map, focus = ensure_map_view(client, wid, display, timeout=timeout)
    if not on_map:
        return {"ok": False,
                "reason": f"game is not on the main view (focus "
                          f"{focus!r}) — refusing to send menu keys",
                "appointed": None}
    try:
        adults = _adult_citizens(client, timeout=timeout)
    except Exception as exc:  # noqa: BLE001 - game read failed
        return {"ok": False, "reason": f"could not read citizens: {exc}",
                "appointed": None}
    target = next((c for c in adults if c.get("id") == unit_id), None)
    if target is None:
        return {"ok": False,
                "reason": f"no adult citizen with id {unit_id}",
                "appointed": None}
    if _is_insane(target):
        # Fail fast BEFORE opening the nobles screen: an insane
        # dwarf never appears in the appoint chooser, so opening
        # it can only end in the never-selected failure below —
        # and that failure used to leave the Appoint screen open
        # and block the planner loop (live 2026-12-05, Udib
        # Melancholy). The planner skips insane candidates too;
        # this is the backstop for a model-proposed appointment.
        return {"ok": False,
                "reason": f"{target.get('name')} is "
                          f"{_insane_label(target)} — insane dwarves "
                          "never appear in the appoint chooser; "
                          "refusing to open it",
                "appointed": None}
    try:
        _keys(wid, display, "n")
        time.sleep(0.8)
        # VG-57: verify the nobles screen actually opened before
        # sending navigation keys. Decision 4082 (2026-12-02):
        # keys went out while a textviewer (e.g. a berserk
        # announcement) was up, the nobles screen never opened,
        # and the navigation keys + trailing Escape landed
        # elsewhere — the game ended on the Esc main menu (focus
        # 'option', daemon event 3347) and the appointment never
        # registered (read-back {}).
        # The nobles list focus is 'layer_noblelist/List'
        # (live-observed, daemon event 2013). A probe failure is a
        # refusal, never a guess — the caller retries next tick.
        try:
            opened = get_focus(client, timeout=timeout).get("focus")
        except Exception as exc:  # noqa: BLE001 - probe failed
            return {"ok": False,
                    "reason": f"nobles screen focus probe failed "
                              f"after 'n': {exc}",
                    "appointed": None}
        if not (isinstance(opened, str)
                and opened.startswith("layer_noblelist")):
            return {"ok": False,
                    "reason": f"'n' did not open the nobles screen "
                              f"(focus {opened!r}) — refusing to send "
                              f"navigation keys",
                    "appointed": None}
        # The position row is read off the live screen, never
        # assumed: the order changes when the expedition leader
        # becomes mayor (population >= 50) — the hardcoded order
        # sent 4 Downs to the hammerer row on S2 and appointed
        # Kib Rakustzim hammerer twice (decisions 2999/3046,
        # 2026-12-06) while the manager read-back stayed [].
        # The probe returns the rows in display order plus the
        # list cursor; navigation is closed-loop like the
        # chooser below — one Down/Up per cursor read, stopping
        # on the target row, refusing on a stall.
        try:
            screen = _noble_screen(client, timeout=timeout)
        except Exception as exc:  # noqa: BLE001 - probe failed
            return {"ok": False,
                    "reason": f"nobles screen probe failed: {exc}",
                    "appointed": None}
        if not screen.get("ok"):
            return {"ok": False,
                    "reason": "nobles screen probe refused: "
                              f"{screen.get('error')}",
                    "appointed": None}
        try:
            rows, cursor = _parse_noble_screen(screen)
        except ValueError as exc:
            return {"ok": False,
                    "reason": f"nobles screen probe malformed: {exc}",
                    "appointed": None}
        target_row = _noble_row(rows, position)
        if target_row is None:
            _codes = ", ".join(r["code"] for r in rows)
            return {"ok": False,
                    "reason": f"no {position} row on the nobles "
                              f"screen (rows: {_codes}) — refusing "
                              "to navigate blind",
                    "appointed": None}
        _stalls = 0
        _steps = 0
        while cursor != target_row:
            if _steps >= len(rows) + 2:
                return {"ok": False,
                        "reason": "nobles navigation did not reach "
                                  f"row {target_row} after {_steps} "
                                  "keys — refusing to press Return "
                                  "on the wrong row",
                        "appointed": None}
            _keys(wid, display,
                  "Down" if cursor < target_row else "Up")
            time.sleep(0.35)
            try:
                screen = _noble_screen(client, timeout=timeout)
            except Exception as exc:  # noqa: BLE001 - probe failed
                return {"ok": False,
                        "reason": "nobles screen probe failed "
                                  f"during navigation: {exc}",
                        "appointed": None}
            if not screen.get("ok"):
                return {"ok": False,
                        "reason": "nobles screen probe refused "
                                  f"during navigation: "
                                  f"{screen.get('error')}",
                        "appointed": None}
            try:
                rows, _cursor2 = _parse_noble_screen(screen)
            except ValueError as exc:
                return {"ok": False,
                        "reason": "nobles screen probe malformed "
                                  f"during navigation: {exc}",
                        "appointed": None}
            _target2 = _noble_row(rows, position)
            if _target2 is None:
                return {"ok": False,
                        "reason": f"the {position} row vanished "
                                  "from the nobles screen during "
                                  "navigation — refusing to press "
                                  "Return on the wrong row",
                        "appointed": None}
            target_row = _target2
            if _cursor2 == cursor:
                _stalls += 1
                if _stalls >= 3:
                    return {"ok": False,
                            "reason": "nobles cursor did not advance "
                                      f"after {_stalls} keys — "
                                      "refusing to press Return "
                                      "blind",
                            "appointed": None}
            else:
                _stalls = 0
            cursor = _cursor2
            _steps += 1
        _keys(wid, display, "Return")
        time.sleep(0.8)
        # The chooser must actually be open before any Down goes
        # out: on an occupied seat Return views the holder (focus
        # 'unit') instead of opening the chooser, and Downs sent
        # there would navigate the unit view, not the candidate
        # list — that focus is the replace branch below, not a
        # refusal. Same VG-57 rule as above: probe, refuse, retry.
        try:
            choosing = get_focus(client, timeout=timeout).get("focus")
        except Exception as exc:  # noqa: BLE001 - probe failed
            return {"ok": False,
                    "reason": f"chooser focus probe failed after "
                              f"position Return: {exc}",
                    "appointed": None}
        replaced = False
        if choosing == "unit":
            # Occupied seat: Return viewed the holder. Replace via
            # 'r': Escape returns to the nobles list with the
            # cursor still on the position, and 'r' opens the
            # chooser on Leave Vacant (verified live 2026-12-04 —
            # see the docstring). Probe after each key: the
            # Escape must land on the list and 'r' must open the
            # chooser, or refuse rather than keying blind.
            replaced = True
            _keys(wid, display, "Escape")
            time.sleep(0.5)
            try:
                back = get_focus(client, timeout=timeout).get("focus")
            except Exception as exc:  # noqa: BLE001 - probe failed
                return {"ok": False,
                        "reason": f"focus probe failed after Escape "
                                  f"from holder view: {exc}",
                        "appointed": None}
            if back != "layer_noblelist/List":
                return {"ok": False,
                        "reason": f"Escape from holder view did not "
                                  f"return to the nobles list (focus "
                                  f"{back!r}) — refusing to send 'r' "
                                  f"blind",
                        "appointed": None}
            _keys(wid, display, "r")
            time.sleep(0.8)
            try:
                choosing = get_focus(client, timeout=timeout).get("focus")
            except Exception as exc:  # noqa: BLE001 - probe failed
                return {"ok": False,
                        "reason": f"chooser focus probe failed after "
                                  f"'r': {exc}",
                        "appointed": None}
            if choosing != "layer_noblelist/Appoint":
                return {"ok": False,
                        "reason": f"'r' did not open the replace "
                                  f"chooser (focus {choosing!r}) — "
                                  f"refusing to send navigation keys",
                        "appointed": None}
        elif choosing != "layer_noblelist/Appoint":
            return {"ok": False,
                    "reason": f"position Return did not open the "
                              f"chooser (focus {choosing!r}) — "
                              f"refusing to send navigation keys",
                    "appointed": None}
        # Closed-loop chooser navigation (see the docstring): read
        # the game's own selection after every Down and stop on
        # the target — the list order is the game's skill sort,
        # not the observe order, so no count is ever trusted.
        selected, sel_err = _chooser_selected_unit(client,
                                                   timeout=timeout)
        if sel_err is not None:
            return {"ok": False,
                    "reason": sel_err
                    + _chooser_dismissed_note(client, wid, display,
                                              timeout),
                    "appointed": None}
        if selected != unit_id:
            # The list wraps (Up from Leave Vacant reaches the
            # last dwarf, verified live), so len(adults)+1 advances
            # cover every line from any starting cursor. A Down
            # that does not advance the selection is a lost key —
            # three in a row means the chooser is stuck, and the
            # call refuses rather than keying blind.
            advances = 0
            stalls = 0
            while advances <= len(adults):
                previous = selected
                _keys(wid, display, "Down")
                selected, sel_err = _chooser_selected_unit(
                    client, timeout=timeout)
                if sel_err is not None:
                    return {"ok": False,
                            "reason": sel_err
                            + _chooser_dismissed_note(
                                client, wid, display, timeout),
                            "appointed": None}
                if selected == unit_id:
                    break
                if selected == previous:
                    stalls += 1
                    if stalls >= 3:
                        return {"ok": False,
                                "reason": "chooser selection did not "
                                          "advance after 3 Downs — "
                                          "refusing to key blind"
                                          + _chooser_dismissed_note(
                                              client, wid, display,
                                              timeout),
                                "appointed": None}
                    continue
                stalls = 0
                advances += 1
            else:
                return {"ok": False,
                        "reason": f"{target.get('name')} never "
                                  f"selected in the chooser "
                                  f"({len(adults) + 1} advances)"
                                  + _chooser_dismissed_note(
                                      client, wid, display, timeout),
                        "appointed": None}
        _keys(wid, display, "Return")
        time.sleep(0.8)
        # VG-57: the trailing Escape must not land on the map view
        # — Escape from dwarfmode opens the Esc main menu (focus
        # 'option', daemon event 3347), stranding the game. After
        # the chooser Return the game is usually back on the nobles
        # list (Escape closes it to the map), but the keys may
        # already have closed everything: probe first, and skip the
        # Escape when already on the map. Any other focus still gets
        # one Escape — that is what the ensure_map_view backstop
        # below would send anyway.
        try:
            after = get_focus(client, timeout=timeout).get("focus")
        except Exception as exc:  # noqa: BLE001 - probe failed
            return {"ok": False,
                    "reason": f"focus probe failed after chooser "
                              f"Return: {exc}",
                    "appointed": None}
        if after != _MAP_FOCUS:
            _keys(wid, display, "Escape")
            time.sleep(0.5)
    except subprocess.CalledProcessError as exc:
        return {"ok": False, "reason": f"xdotool failed: {exc}",
                "appointed": None}
    # Confirm the game is back on the map view — a stuck sub-screen
    # freezes the tick even with the pause flag clear (seen live
    # 2026-11-26: the game sat on a unit screen for minutes).
    on_map, focus = ensure_map_view(client, wid, display, timeout=timeout)
    if not on_map:
        return {"ok": False,
                "reason": f"keys sent but the game did not return to "
                          f"the main view (focus {focus!r})",
                "appointed": None}
    if screenshot_dir is not None:
        _screenshot(display, screenshot_dir / "nobles-after-appoint.png")
    # Verify by re-reading the appointments (Lua probe).
    try:
        probe = probe_nobles(client, timeout=timeout)
    except Exception as exc:  # noqa: BLE001 - verification read failed
        return {"ok": False,
                "reason": f"appointment sent but verification read "
                          f"failed: {exc}",
                "appointed": None}
    if not probe.get("ok", False):
        return {"ok": False,
                "reason": f"noble probe failed: {probe.get('error')}",
                "appointed": None}
    if pos_key is not None:
        # probe_nobles returns each responsibility as a dict keyed by
        # assignment id ({"1": {...}}), not a list.
        raw = (probe.get("nobles") or {}).get(pos_key) or {}
        entries = raw.values() if isinstance(raw, dict) else raw
        got = next((a for a in entries
                    if a.get("unit_id") == unit_id), None)
        if got is None:
            return {"ok": False,
                    "reason": f"nobles screen did not appoint "
                              f"{target.get('name')} as {position} "
                              f"(read-back: "
                              f"{(probe.get('nobles') or {}).get(pos_key)})",
                    "appointed": None}
        if replaced:
            # A seat holds one dwarf: the read-back must show the
            # new holder in the seat AND the old holder out of it.
            others = [a for a in entries
                      if a.get("unit_id") != unit_id]
            if others:
                return {"ok": False,
                        "reason": f"replacement landed for "
                                  f"{target.get('name')} but the old "
                                  f"holder is still in the {position} "
                                  f"seat (read-back: {others})",
                        "appointed": None}
        reason = f"{target.get('name')} appointed {position}"
        if replaced:
            reason += " (replaced previous holder)"
        return {"ok": True, "reason": reason, "appointed": got}
    # Positions without a responsibility mapping (e.g. militia
    # commander) are verified by the screen only — report the probe.
    return {"ok": True,
            "reason": f"keys sent for {target.get('name')} as {position}; "
                      f"no responsibility mapping to verify against",
            "appointed": {"unit_id": unit_id,
                          "name": target.get("name")}}



# -- justice screen (R2-16 remainder, 2026-12-14) -------------------
#
# The flip, isolated live on a fresh fort (proof/r2-16-remainder4):
# appointing a sheriff on the nobles screen does NOT set
# df.global.ui.justice_active, and neither do lua row-fill
# appointments + histfig links over ~35k ticks (r2-16-rest) — the
# flag stayed false through every harness appointment, which is
# why mandate violations produced no crime until earlier proofs
# set the flag by lua. Opening the z status screen with a sheriff
# seated flips it false->true in the same paused tick; opening z
# with no officer leaves it false. The status screen recomputes
# crimes_active from officer presence on open. In real play a
# human opens z sooner or later; the harness never did.
#
# Interrogation, live the same track: with an open (discovered,
# needs_trial) case, z -> Justice tab (page value 7) -> Enter ->
# 'i' lists interrogate_choices (the accused first, then
# citizens, then animals); Enter on a choice posts an
# InterrogateSubject job (job_type 242) on the captain of the
# guard, who meets the subject and the job clears; a
# non-conspiracy crime yields no counterintelligence information
# ('c' screen: "There is no counterintelligence information
# yet"). Whether a sheriff alone (no captain) can interrogate is
# UNVERIFIED — the sheriff in that fort was dead before the
# first attempt, so only the captain route is proven.

#: viewscreen_overallstatusst page value of the Justice tab
#: (live enum: 0 Animals, 1 Kitchen, 2 Stone, 3 Stocks,
#: 4 Health, 5 Prices, 6 Currency, 7 Justice).
_JUSTICE_PAGE = 7

#: viewscreen_justicest cur_column of the interrogate list
#: (0 is the main case column; live after 'i').
_JUSTICE_COLUMN_INTERROGATE = 3


def _justice_screen(client: DFHackClient,
                    timeout: float = 30.0) -> dict[str, Any]:
    """Run probe_justice_screen.lua; return its parsed JSON."""
    return _run_helper(client, "probe_justice_screen.lua", {},
                       timeout=timeout)


def _parse_justice_screen(out: dict[str, Any]) -> dict[str, Any]:
    """Validate a probe_justice_screen.lua result.

    Raises ValueError on any malformed shape: navigation is
    closed-loop off this probe, so a guessed field could send
    keys into the wrong screen. Lists arrive as dicts with
    1-based string keys (the json.lua prelude) or, when empty
    via dfh_arr, as lists — both are normalised here.
    """
    if not isinstance(out, dict) or out.get("ok") is not True:
        raise ValueError(
            f"justice screen probe refused: "
            f"{(out or {}).get('error') if isinstance(out, dict) else out!r}")

    def _int(field: str, *, required: bool = True) -> Optional[int]:
        value = out.get(field)
        if value is None and not required:
            return None
        if not isinstance(value, int) or isinstance(value, bool):
            raise ValueError(
                f"justice screen {field} not an int: {value!r}")
        return value

    def _int_list(field: str) -> list[int]:
        raw = out.get(field)
        if raw is None:
            return []
        if isinstance(raw, dict):
            try:
                raw = [raw[k] for k in sorted(raw, key=int)]
            except (TypeError, ValueError):
                raise ValueError(
                    f"justice screen {field} keys not integers: "
                    f"{list(raw)[:8]!r}") from None
        if not isinstance(raw, list):
            raise ValueError(
                f"justice screen {field} not a list: {raw!r:.120}")
        values = []
        for value in raw:
            if not isinstance(value, int) or isinstance(value, bool):
                raise ValueError(
                    f"justice screen {field} entry not an int: "
                    f"{value!r}")
            values.append(value)
        return values

    focus = out.get("focus")
    if not isinstance(focus, str) or not focus:
        raise ValueError(f"justice screen focus not a string: {focus!r}")
    active = out.get("justice_active")
    if not isinstance(active, bool):
        raise ValueError(
            f"justice screen justice_active not a bool: {active!r}")
    on_justice = out.get("on_justice")
    if not isinstance(on_justice, bool):
        raise ValueError(
            f"justice screen on_justice not a bool: {on_justice!r}")
    cases_raw = out.get("cases")
    if isinstance(cases_raw, dict):
        try:
            cases_raw = [cases_raw[k]
                         for k in sorted(cases_raw, key=int)]
        except (TypeError, ValueError):
            raise ValueError(
                "justice screen cases keys not integers") from None
    cases: list[dict[str, int]] = []
    if cases_raw is not None:
        if not isinstance(cases_raw, list):
            raise ValueError(
                f"justice screen cases not a list: {cases_raw!r:.120}")
        for row in cases_raw:
            if not isinstance(row, dict):
                raise ValueError(
                    f"justice screen case not an object: {row!r:.120}")
            case = {}
            for field in ("id", "mode", "criminal"):
                value = row.get(field)
                if not isinstance(value, int) \
                        or isinstance(value, bool):
                    raise ValueError(
                        f"justice screen case {field} not an int: "
                        f"{value!r}")
                case[field] = value
            cases.append(case)
    return {
        "focus": focus,
        "justice_active": active,
        "on_justice": on_justice,
        "page_cursor": _int("page_cursor", required=False),
        "visible_pages": _int_list("visible_pages"),
        "cur_column": _int("cur_column", required=False),
        "cursor_right": _int("cursor_right", required=False),
        "jails_present": _int("jails_present", required=False),
        "jails_needed": _int("jails_needed", required=False),
        "cases": cases,
        "interrogate_choices": _int_list("interrogate_choices"),
    }


def _justice_state(client: DFHackClient,
                   timeout: float) -> dict[str, Any]:
    return _parse_justice_screen(
        _justice_screen(client, timeout=timeout))


def _open_status_screen(client: DFHackClient, wid: str,
                        display: str,
                        timeout: float) -> dict[str, Any]:
    """Map view -> z status screen; return the parsed state.

    Raises ValueError with the refusal reason on any mismatch —
    callers turn it into their {ok: False} result and must not
    send further menu keys.
    """
    on_map, focus = ensure_map_view(client, wid, display,
                                    timeout=timeout)
    if not on_map:
        raise ValueError(
            f"game is not on the main view (focus {focus!r}) — "
            f"refusing to send menu keys")
    _keys(wid, display, "z")
    time.sleep(0.8)
    state = _justice_state(client, timeout)
    if state["focus"] != "dfhack/lua/status_overlay" \
            or state["page_cursor"] is None:
        raise ValueError(
            f"'z' did not open the status screen (focus "
            f"{state['focus']!r}) — refusing to send navigation keys")
    return state


def _open_justice_screen(client: DFHackClient, wid: str,
                         display: str,
                         timeout: float) -> dict[str, Any]:
    """Map view -> z -> Justice tab -> justice screen.

    The tab is found closed-loop: Right moves page_cursor
    through visible_pages (wrapping), and navigation stops when
    the selected page VALUE is Justice (7) — never a hardcoded
    Right count, because the visible pages vary by fort and the
    cursor persists between openings (live 2026-12-14: four
    Rights opened Animals on one opening and Justice on the
    next). Raises ValueError on any mismatch.
    """
    state = _open_status_screen(client, wid, display, timeout)
    for _ in range(10):
        pages = state["visible_pages"]
        cursor = state["page_cursor"]
        if cursor is not None and 0 <= cursor < len(pages) \
                and pages[cursor] == _JUSTICE_PAGE:
            break
        if _JUSTICE_PAGE not in pages:
            raise ValueError(
                f"no Justice tab on the status screen (visible "
                f"pages {pages}) — refusing to navigate blind")
        _keys(wid, display, "Right")
        time.sleep(0.5)
        state = _justice_state(client, timeout)
        if state["focus"] != "dfhack/lua/status_overlay":
            raise ValueError(
                f"status screen lost during tab navigation "
                f"(focus {state['focus']!r})")
    else:
        raise ValueError(
            "Justice tab never selected after 10 Rights — "
            "refusing to press Enter blind")
    _keys(wid, display, "Return")
    time.sleep(0.8)
    state = _justice_state(client, timeout)
    if not state["on_justice"] or state["focus"] != "justice":
        raise ValueError(
            f"Enter did not open the justice screen (focus "
            f"{state['focus']!r})")
    return state


def _leave_to_map(client: DFHackClient, wid: str, display: str,
                  timeout: float) -> bool:
    """Escape back to the map view; True iff it is reached."""
    on_map, _focus = ensure_map_view(client, wid, display,
                                     timeout=timeout)
    return on_map


def activate_justice(client: DFHackClient, display: str,
                     timeout: float = 30.0) -> dict[str, Any]:
    """Activate the justice system by opening the status screen.

    justice_active flips when the z status screen opens with a
    sheriff or captain seated (live 2026-12-14); appointment
    alone never flips it. Already active is a no-op success
    (no keys sent). With no officer seated the screen opens and
    the flag stays false — reported as a refusal naming the
    missing officer, never silently accepted.

    Returns {"ok", "reason", "justice_active"}.
    """
    wid = df_window_id(display)
    if wid is None:
        return {"ok": False,
                "reason": "no Dwarf Fortress window found on "
                          f"display {display}",
                "justice_active": None}
    try:
        state = _justice_state(client, timeout)
    except Exception as exc:  # noqa: BLE001 - probe failure is a result
        return {"ok": False,
                "reason": f"justice screen probe failed: {exc}",
                "justice_active": None}
    if state["justice_active"]:
        return {"ok": True,
                "reason": "justice already active",
                "justice_active": True}
    try:
        state = _open_status_screen(client, wid, display, timeout)
    except Exception as exc:  # noqa: BLE001 - refusal is a result
        return {"ok": False, "reason": str(exc),
                "justice_active": False}
    active = state["justice_active"]
    if not _leave_to_map(client, wid, display, timeout):
        return {"ok": False,
                "reason": "status screen opened but the game did "
                          "not return to the map view",
                "justice_active": active}
    if not active:
        return {"ok": False,
                "reason": "status screen opened and justice "
                          "stayed inactive — no sheriff or "
                          "captain of the guard is seated "
                          "(appoint one first, then activate)",
                "justice_active": False}
    return {"ok": True,
            "reason": "justice activated (status screen opened "
                      "with an officer seated)",
            "justice_active": True}


def interrogate(client: DFHackClient, unit_id: int, display: str,
                timeout: float = 30.0) -> dict[str, Any]:
    """Order an interrogation of ``unit_id`` via the justice screen.

    Needs an open case (the 'i' list only exists then) and, on
    the proven route, a captain of the guard: Enter on the
    choice posts the InterrogateSubject job on the captain.
    The choice list is navigated closed-loop off cursor_right;
    a target not in the list refuses before any Enter. Success
    is the screen accepting the order (cur_column returns to
    the main column) — the job itself runs on game time and
    its outcome (confession / counterintelligence) is read
    from the justice section and the 'c' screen afterwards,
    never claimed here.

    Returns {"ok", "reason", "target", "cases"}.
    """
    wid = df_window_id(display)
    if wid is None:
        return {"ok": False,
                "reason": "no Dwarf Fortress window found on "
                          f"display {display}",
                "target": unit_id, "cases": []}
    try:
        state = _open_justice_screen(client, wid, display, timeout)
    except Exception as exc:  # noqa: BLE001 - refusal is a result
        return {"ok": False, "reason": str(exc),
                "target": unit_id, "cases": []}
    cases = state["cases"]
    if not cases:
        _leave_to_map(client, wid, display, timeout)
        return {"ok": False,
                "reason": "no open case on the justice screen — "
                          "interrogation needs an open case first",
                "target": unit_id, "cases": []}
    try:
        _keys(wid, display, "i")
        time.sleep(0.8)
        state = _justice_state(client, timeout)
        if state["cur_column"] != _JUSTICE_COLUMN_INTERROGATE:
            raise ValueError(
                f"'i' did not open the interrogate list "
                f"(cur_column {state['cur_column']!r})")
        choices = state["interrogate_choices"]
        if unit_id not in choices:
            raise ValueError(
                f"unit {unit_id} is not in the interrogate "
                f"list ({len(choices)} choices) — refusing to "
                f"select blind")
        target_row = choices.index(unit_id)
        for _ in range(len(choices) + 2):
            cursor = state["cursor_right"]
            if cursor == target_row:
                break
            if cursor is None:
                raise ValueError(
                    "interrogate cursor unreadable — refusing "
                    "to navigate blind")
            _keys(wid, display,
                  "Down" if cursor < target_row else "Up")
            time.sleep(0.4)
            state = _justice_state(client, timeout)
            if state["cur_column"] != _JUSTICE_COLUMN_INTERROGATE:
                raise ValueError(
                    "interrogate list lost during navigation "
                    f"(cur_column {state['cur_column']!r})")
        else:
            raise ValueError(
                f"interrogate cursor never reached row "
                f"{target_row} — refusing to press Enter blind")
        _keys(wid, display, "Return")
        time.sleep(0.8)
        state = _justice_state(client, timeout)
        if not state["on_justice"] or state["cur_column"] != 0:
            raise ValueError(
                "Enter did not return to the main justice "
                f"column (focus {state['focus']!r}, cur_column "
                f"{state['cur_column']!r}) — the interrogation "
                "order was not accepted")
    except Exception as exc:  # noqa: BLE001 - refusal is a result
        _leave_to_map(client, wid, display, timeout)
        return {"ok": False, "reason": str(exc),
                "target": unit_id, "cases": cases}
    if not _leave_to_map(client, wid, display, timeout):
        return {"ok": False,
                "reason": "interrogation ordered but the game "
                          "did not return to the map view",
                "target": unit_id, "cases": cases}
    return {"ok": True,
            "reason": f"interrogation of unit {unit_id} ordered "
                      f"({len(cases)} open case(s)); the captain "
                      f"of the guard carries it out on game time",
            "target": unit_id, "cases": cases}


def create_stockpile(client: DFHackClient, box: tuple[int, ...],
                     category: str = "f",
                     *, display: str,
                     screenshot_dir: Optional[Path] = None,
                     timeout: float = 30.0) -> dict[str, Any]:
    """Create a stockpile via the 'p' menu (no Lua API exists —
    ``dfhack.buildings.constructAbstract`` CRASHED the game live
    2026-11-26 and must never be used; see docs/PLANNER.md).

    ``box`` is (x0, y0, z0, x1, y1, z1) inclusive, one z-level.
    ``category`` is the menu letter for the stockpile kind (``f`` =
    Food, the default; ``w`` = Wood, ``s`` = Stone, ``r`` = Refuse).
    Flow: set the map cursor to the first corner (Lua), open 'p',
    press the category letter, Enter to anchor, arrow-key to the
    opposite corner, Enter to create. The category step is required:
    'p' opens a category list first — pressing Enter there selects
    nothing (found by screenshot 2026-11-26). Verified by the
    buildings list afterwards (a new Stockpile building). A fresh
    stockpile's category settings are left at the game default
    (verified separately — see docs).

    ``display`` is required (no default) — see dismiss_dialog.
    """
    if len(box) != 6:
        return {"ok": False, "reason": f"bad box: {box!r}",
                "building_id": None}
    x0, y0, z0, x1, y1, z1 = box
    if z0 != z1 or x0 > x1 or y0 > y1:
        return {"ok": False,
                "reason": f"box must be a flat x/y rectangle: {box!r}",
                "building_id": None}
    wid = df_window_id(display)
    if wid is None:
        return {"ok": False,
                "reason": "no Dwarf Fortress window found on "
                          f"display {display}",
                "building_id": None}
    on_map, focus = ensure_map_view(client, wid, display, timeout=timeout)
    if not on_map:
        return {"ok": False,
                "reason": f"game is not on the main view (focus "
                          f"{focus!r}) — refusing to send menu keys",
                "building_id": None}
    before = observe.collect(client, sections=("buildings",),
                             timeout=timeout)
    before_ids = {b.get("id") for b in
                  (before.get("buildings") or {}).get("list") or []}
    try:
        # Open 'p' FIRST, then set the cursor: opening the menu resets
        # df.global.cursor to the menu's remembered position (verified
        # live 2026-11-26: a Lua write before 'p' was discarded and
        # three stockpiles landed at the map's southwest corner), but
        # a write while the menu is open sticks.
        _keys(wid, display, "p")
        time.sleep(0.8)
        set_cursor(client, x0, y0, z0, timeout=timeout)
        _keys(wid, display, category)
        time.sleep(0.5)
        _keys(wid, display, "Return")
        time.sleep(0.5)
        # Arrow-key from the first corner to the opposite corner.
        moves: list[str] = []
        moves += ["Right"] * (x1 - x0)
        moves += ["Down"] * (y1 - y0)
        if moves:
            _keys(wid, display, *moves, delay=0.12)
        _keys(wid, display, "Return")
        time.sleep(0.8)
        _keys(wid, display, "Escape")
        time.sleep(0.5)
    except subprocess.CalledProcessError as exc:
        return {"ok": False, "reason": f"xdotool failed: {exc}",
                "building_id": None}
    on_map, focus = ensure_map_view(client, wid, display, timeout=timeout)
    if not on_map:
        return {"ok": False,
                "reason": f"keys sent but the game did not return to "
                          f"the main view (focus {focus!r})",
                "building_id": None}
    if screenshot_dir is not None:
        _screenshot(display,
                    screenshot_dir / "stockpile-after-create.png")
    after = observe.collect(client, sections=("buildings",),
                            timeout=timeout)
    new = [b for b in (after.get("buildings") or {}).get("list") or []
           if b.get("id") not in before_ids
           and b.get("type") == "Stockpile"]
    if not new:
        return {"ok": False,
                "reason": "no new Stockpile building after the 'p' "
                          "keystroke sequence",
                "building_id": None}
    return {"ok": True,
            "reason": f"stockpile #{new[0]['id']} created at {list(box)}",
            "building_id": new[0]["id"]}


def remove_stockpile(client: DFHackClient, building_id: int,
                     display: str,
                     timeout: float = 30.0) -> dict[str, Any]:
    """Remove a stockpile via the 'p' menu (``x``: Remove Designation).

    ``building_id`` is looked up first so the cursor goes to a tile
    inside that stockpile. Same cursor rule as create_stockpile:
    open 'p', then set the cursor while the menu is open. Verified
    by the buildings list afterwards.

    ``display`` is required (no default) — see dismiss_dialog.
    """
    state = observe.collect(client, sections=("buildings",),
                            timeout=timeout)
    target = next((b for b in (state.get("buildings") or {}).get("list")
                   or [] if b.get("id") == building_id), None)
    if target is None:
        return {"ok": False,
                "reason": f"no building #{building_id}",
                "building_id": None}
    if target.get("type") != "Stockpile":
        return {"ok": False,
                "reason": f"building #{building_id} is a "
                          f"{target.get('type')}, not a stockpile",
                "building_id": None}
    wid = df_window_id(display)
    if wid is None:
        return {"ok": False,
                "reason": "no Dwarf Fortress window found on "
                          f"display {display}",
                "building_id": None}
    on_map, focus = ensure_map_view(client, wid, display, timeout=timeout)
    if not on_map:
        return {"ok": False,
                "reason": f"game is not on the main view (focus "
                          f"{focus!r}) — refusing to send menu keys",
                "building_id": None}
    cx, cy, cz = target["x1"], target["y1"], target["z"]
    ox, oy = target["x2"], target["y2"]
    try:
        # 'x' enters remove-selection mode (same anchor + drag +
        # Enter as creation — a bare 'x' does nothing, verified
        # live 2026-11-26).
        _keys(wid, display, "p")
        time.sleep(0.8)
        set_cursor(client, cx, cy, cz, timeout=timeout)
        _keys(wid, display, "x")
        time.sleep(0.5)
        _keys(wid, display, "Return")
        time.sleep(0.5)
        moves: list[str] = []
        moves += ["Right"] * (ox - cx)
        moves += ["Down"] * (oy - cy)
        if moves:
            _keys(wid, display, *moves, delay=0.12)
        _keys(wid, display, "Return")
        time.sleep(0.8)
        _keys(wid, display, "Escape")
        time.sleep(0.5)
    except subprocess.CalledProcessError as exc:
        return {"ok": False, "reason": f"xdotool failed: {exc}",
                "building_id": None}
    on_map, focus = ensure_map_view(client, wid, display, timeout=timeout)
    if not on_map:
        return {"ok": False,
                "reason": f"keys sent but the game did not return to "
                          f"the main view (focus {focus!r})",
                "building_id": None}
    after = observe.collect(client, sections=("buildings",),
                            timeout=timeout)
    gone = all(b.get("id") != building_id
               for b in (after.get("buildings") or {}).get("list") or [])
    if not gone:
        return {"ok": False,
                "reason": f"stockpile #{building_id} still present "
                          f"after the 'x' keystroke",
                "building_id": None}
    return {"ok": True,
            "reason": f"stockpile #{building_id} removed",
            "building_id": building_id}
