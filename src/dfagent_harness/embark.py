"""Embark module: seeded world gen -> site screening -> embark -> verify.

This is the pre-game setup path, quarantined from the harness API by
design: there is no non-UI way to embark in DFHack 0.47.05-r8, so the
embark screen is driven with xdotool keystrokes sent to the DF window,
exactly like the UI-driven noble/stockpile paths in ui.py. Every step
VERIFIES its effect by re-reading game state through the RPC Lua
helpers afterwards — a keystroke sequence is never trusted on its own.

Proven path (verified live 2026-11-27, region3 and region4, scratch DF):
  generate world (seeded ``-gen``) -> Title -> "Start Playing"
  (first entry on a clean, fort-free copy; a fort-bearing copy is
  refused, see navigate_to_embark_screen) -> the world loads
  (viewscreen_adopt_regionst, a pure loading screen) ->
  ``viewscreen_choose_start_sitest`` directly (no mode selection,
  no extra Return — an extra Return once selected Adventurer) ->
  write the finder profile -> ``embark-assistant fileresult`` (quit
  the overlay first; trust the FILE, not the overlay display) ->
  open the overlay (a), full finder (f), Load (l), Find (f) -> read
  the match grid via ``dfhack.screen.readTile`` -> move the region
  cursor by arrow keys to a match -> position the embark rectangle
  by keys (u/m/h/k) -> ``e`` -> "Play Now!" -> arrival text ->
  fortress mode, verify the fort loaded (dwarves, wagon, stocks).
  "Start Playing" appears on the title screen only when a world
  without a fort exists; generate one first if it is absent.

Hard-won facts (do not re-litigate; all verified live):
  * The embark rectangle and the region cursor are independent; the
    rect does NOT follow the cursor. The rect is what ``e`` embarks.
  * Local-area keys are ``u`` (up), ``m`` (down), ``h`` (left),
    ``k`` (right) — the bottom bar reads "umhk", NOT "u/h/k/l".
    ``l`` does nothing. Each key moves the rect exactly 1 tile.
  * Key registration is flaky at this VM's ~7 FPS (~30-50% of
    presses register). Send in small batches and re-read the rect
    after each batch; never trust a blind count.
  * NEVER write ``region_pos`` (the cursor) via Lua — it crashed the
    game. Move the cursor by arrow keys only (single-step arrows are
    exact; Shift+arrows move an unreliable distance).
  * Writing the rect (``embark_pos_min/max``) via Lua does NOT crash,
    but ``e`` is then silently rejected: the Lua write sets the
    display coords but not the game's internal validation state.
    After a Lua rect set, move the rect one step by keys (``u`` then
    ``m`` back) to re-sync, then ``e`` works. Prefer keys end to end.
  * ``embark-assistant fileresult`` ACTIVATES the overlay (every
    invocation creates the plugin state). A second call fails with
    "already active" until the overlay is quit (``q``). The overlay's
    "Matching World Tiles" count can disagree with the fileresult
    FILE — trust the FILE.
  * The full Site Finder does NOT load the profile on open (it starts
    all N/A). Press ``l`` (Load) in the finder, then ``f`` (Find).
  * Find does NOT move the region cursor to a match. It builds a
    match grid (green X = match, yellow X = preliminary); the driver
    must move the cursor to a green X.
  * ``region_map`` is a ``region_map_entry**`` and does NOT support
    2D indexing from Lua; do not flat-index it and do not dump an
    entry obtained by a suspect access (both crashed the game).
    Read the match grid off the screen with ``readTile`` instead.
"""

from __future__ import annotations

import os
import re
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from dfhack_rpc import DFHackClient, DFHackError

from . import ui
from .actions import _run_helper
from .deblibs import deblibs_ld_library_path

__all__ = [
    "M2_PROFILE", "PROFILE_FIELDS", "EmbarkError", "EmbarkResult",
    "write_profile", "read_profile_civs", "read_profile",
    "run_fileresult", "read_fileresult_file", "probe_embark",
    "read_match_grid", "confirm_embark", "move_cursor_to",
    "move_rect_to", "set_rect",
    "embark", "verify_fort_loaded", "generate_world",
    "navigate_to_embark_screen", "scan_matches", "embark_site",
    "DEFAULT_CIVS", "viewport_for_cursor", "screen_to_world",
    "sweep_centres",
]

#: Default civilizations for a fresh world (region3's set). The driver
#: reuses the civ lines already in the profile file when one exists.
DEFAULT_CIVS = ["ELF", "HUMAN", "GOBLIN", "SKULKING"]

#: The finder profile fields, in the enum order load_profile expects.
#: Each entry is (field name, default value). The value is the display
#: text exactly as the finder shows it (see finder_ui.cpp ui_setup).
PROFILE_FIELDS: list[tuple[str, str]] = [
    ("X Dimension", "4"),
    ("Y Dimension", "4"),
    ("Low Savagery", "N/A"),
    ("Medium Savagery", "N/A"),
    ("High Savagery", "Absent"),
    ("Good", "N/A"),
    ("Neutral", "N/A"),
    ("Evil", "Absent"),
    ("Aquifer", "None"),
    ("Min River", "Brook"),
    ("Max River", "N/A"),
    ("Min Waterfall Drop", "N/A"),
    ("Flat", "N/A"),
    ("Clay", "N/A"),
    ("Sand", "N/A"),
    ("Flux", "Present"),
    ("Coal", "N/A"),
    ("Min Soil", "Shallow"),
    ("Min Soil Everywhere", "All"),
    ("Max Soil", "N/A"),
    ("Freezing", "Never Frozen"),
    ("Blood Rain", "No"),
    ("Syndrome Rain", "No Syndrome"),
    ("Reanimation", "None"),
    ("Min Adamantine", "N/A"),
    ("Max Adamantine", "N/A"),
    ("Min Magma", "N/A"),
    ("Max Magma", "N/A"),
    ("Min Biome Count", "N/A"),
    ("Max Biome Count", "N/A"),
    ("Region Type 1", "N/A"),
    ("Region Type 2", "N/A"),
    ("Region Type 3", "N/A"),
    ("Biome 1", "N/A"),
    ("Biome 2", "N/A"),
    ("Biome 3", "N/A"),
    ("Min Trees", "Woodland"),
    ("Max Trees", "N/A"),
    ("Metal 1", "ZINC"),
    ("Metal 2", "N/A"),
    ("Metal 3", "N/A"),
    ("Economic 1", "N/A"),
    ("Economic 2", "N/A"),
    ("Economic 3", "N/A"),
    ("Mineral 1", "N/A"),
    ("Mineral 2", "N/A"),
    ("Mineral 3", "N/A"),
    ("Min Necro Tower", "N/A"),
    ("Max Necro Tower", "N/A"),
    ("Min Near Civs", "N/A"),
    ("Max Near Civs", "N/A"),
]

#: The M2 site criteria (verified live 2026-11-27: 42 matches on
#: region3). Must-haves: water (Min River Brook), trees (Woodland),
#: soil (Shallow, everywhere), non-evil, temperate (Never Frozen),
#: no aquifer, no savagery, no evil weather, flux present, and a
#: metal the finder can guarantee. IRON gives 0 matches on region3
#: (iron lives in mountains, which lack soil/trees); ZINC gives 42.
M2_PROFILE: dict[str, str] = dict(PROFILE_FIELDS)

#: Name of the profile file DFHack reads (relative to the DF dir).
PROFILE_NAME = "data/init/embark_assistant_profile.txt"
#: Name of the fileresult output file. It is written under
#: ``data/init/`` (verified live 2026-11-27: the file appears at
#: ``data/init/embark_assistant_fileresult.txt``, NOT at the DF root).
FILERESULT_NAME = "embark_assistant_fileresult.txt"


def fileresult_path(df_dir: Path) -> Path:
    """Absolute path of the fileresult output file for a DF dir."""
    return Path(df_dir) / "data" / "init" / FILERESULT_NAME

#: How long fileresult takes to survey a 65x65 world (~20s observed).
FILERESULT_TIMEOUT = 120.0
#: How long to wait for the fileresult file to appear/change.
FILERESULT_POLL = 60.0

#: Viewscreen names used along the embark path.
SCREEN_EMBARK = "viewscreen_choose_start_sitest"
SCREEN_SETUP = "viewscreen_setupdwarfgamest"
SCREEN_ARRIVAL = "viewscreen_textviewerst"
SCREEN_FORT = "viewscreen_dwarfmodest"
SCREEN_OPTIONS = "viewscreen_optionst"

#: The game's own embark-site warning flags
#: (viewscreen_choose_start_sitest.in_embark_*). They are only
#: computed when 'e' is processed — a dump before 'e' shows them
#: all false even on a site that has one — and when any is set,
#: 'e' opens a warning dialog instead of the setup screen. That
#: dialog is the whole 'e' story on S2 gen1 (2026-11-29): 'e' was
#: never swallowed; every finder match opens one (salt at match 1,
#: aquifer at matches 2-6), and the harness never confirmed it.
EMBARK_WARN_KEYS: tuple[str, ...] = (
    "in_embark_aquifer", "in_embark_salt", "in_embark_large",
    "in_embark_narrow", "in_embark_only_warning",
    "in_embark_civ_dying",
)


def forbidden_warnings_for_profile(
        profile: dict[str, str]) -> set[str]:
    """Game-side warning flags a finder profile forbids.

    The finder and the game can disagree about a site (S2 gen1:
    the finder matched 5 sites as Aquifer None that the game
    flags in_embark_aquifer). The game's flags are authoritative
    at confirm time, so a site whose dialog carries a forbidden
    warning is cancelled, never confirmed. Only Aquifer maps today:
    the profile has no salt/large/narrow/civ-dying option, and
    those warnings are confirmed, not skipped.
    """
    forbidden: set[str] = set()
    if profile.get("Aquifer") == "None":
        forbidden.add("in_embark_aquifer")
    return forbidden
SCREEN_TITLE = "viewscreen_titlest"
SCREEN_LOAD = "viewscreen_loadgamest"

#: xdotool delay (seconds) between keys in a fast batch. The cursor
#: arrows are exact at 0.08; the rect keys need re-reads regardless.
KEY_DELAY = 0.08
#: Max keys per rect-move batch (registration is flaky; re-read after
#: each batch and send only the remaining delta).
RECT_BATCH = 5
#: Consecutive no-movement rounds before move_rect_to calls the
#: rect stuck (overlay intercept / key-movement cap) rather than
#: flaky. At 30-50% registration, 12 silent rounds is not chance.
RECT_STALL_ROUNDS = 12


class EmbarkError(Exception):
    """A step of the embark failed (message names the step and why)."""


@dataclass
class EmbarkResult:
    """Outcome of one embark step or the whole run."""
    ok: bool
    step: str
    detail: str = ""
    data: dict[str, Any] = field(default_factory=dict)


def viewport_for_cursor(cx: int, cy: int, width: int, height: int,
                        dim_x: int, dim_y: int) -> dict[str, int]:
    """Overlay region-view viewport for a cursor position.

    The overlay's own math (plugins/embark-assistant/overlay.cpp,
    render): the region view is drawn at screen (i - left_x + 18,
    k - top_y + 2). span_x = width/2 - 7 - 18, span_y = height - 8
    - 2. All divisions are integer (floor — all values here are
    non-negative, so floor == C++ truncation). Kept as a pure
    function so the sweep and the tests share it with the Lua
    helper (read_match_grid.lua implements the same math).
    """
    span_x = width // 2 - 7 - 18
    span_y = height - 8 - 2
    left_x = cx - (width // 2 - 7 - 18 + 1) // 2
    top_y = cy - (height - 8 - 2 + 1) // 2
    if left_x < 0:
        left_x = 0
    if top_y < 0:
        top_y = 0
    right_x = left_x + span_x
    bottom_y = top_y + span_y
    if right_x >= dim_x:
        right_x = dim_x - 1
        left_x = right_x - span_x
    if bottom_y >= dim_y:
        bottom_y = dim_y - 1
        top_y = bottom_y - span_y
    if left_x < 0:
        left_x = 0
    if top_y < 0:
        top_y = 0
    return {"left_x": left_x, "top_y": top_y,
            "right_x": right_x, "bottom_y": bottom_y,
            "span_x": span_x, "span_y": span_y}


def screen_to_world(sx: int, sy: int,
                    viewport: dict[str, int]) -> tuple[int, int]:
    """World tile for a region-view screen cell (the inverse draw)."""
    return (sx - 18 + viewport["left_x"],
            sy - 2 + viewport["top_y"])


def sweep_centres(dim: int, span: int) -> list[int]:
    """Cursor positions whose viewports tile one axis of the world.

    Centres are span//2, span//2 + span, ... with the last world
    tile appended when the tiling does not land on it. For a 65-wide
    world with span 16: [8, 24, 40, 56, 64].
    """
    centres = list(range(span // 2, dim, span))
    if not centres or centres[-1] != dim - 1:
        centres.append(dim - 1)
    return centres


def _screen_name(client: DFHackClient,
                 timeout: float = 30.0) -> str:
    """Current top viewscreen, as a short name (no pointer suffix).

    The load screen's top viewscreen is a generic ``viewscreen``
    wrapper whose parent is the real ``viewscreen_loadgamest``
    (verified live 2026-12-08: tostring(vs) was
    "<viewscreen: 0x...>", vs.parent "<viewscreen_loadgamest:
    0x...>" — so SCREEN_LOAD never matched the top screen alone).
    Walk up through generic wrappers to the first specific
    viewscreen_* type; a specific top screen is returned as-is,
    never its parent.
    """
    code = ("local vs = dfhack.gui.getCurViewscreen()\n"
            "while vs do\n"
            "  local name = tostring(vs._type):match('viewscreen_[%w_]+')\n"
            "  if name then print(name) return end\n"
            "  vs = vs.parent\n"
            "end\n"
            "print('viewscreen')\n")
    out = client.run_lua(code, timeout=timeout)
    match = re.search(r"viewscreen_\w+", out)
    if match:
        return match.group(0)
    return out.strip().split(":")[0].strip().strip("<>")


def _wait_screen(client: DFHackClient, want: str,
                 timeout: float = 30.0, poll: float = 1.0) -> str:
    """Poll until the top viewscreen contains ``want``; return its name.

    Raises EmbarkError on timeout. ``want`` is a substring so the
    pointer suffix in tostring() does not matter.
    """
    deadline = time.time() + timeout
    last = ""
    while time.time() < deadline:
        try:
            last = _screen_name(client, timeout=10.0)
        except Exception as exc:  # noqa: BLE001 - probe failed, retry
            last = f"probe failed: {exc}"
        if want in last:
            return last
        time.sleep(poll)
    raise EmbarkError(
        f"timed out waiting for screen {want!r} (last: {last!r})")


def _wait_either_screen(client: DFHackClient, wants: tuple[str, ...],
                        timeout: float = 30.0, poll: float = 1.0) -> str:
    """Poll until the top viewscreen contains any of ``wants``.

    Returns the screen name. Raises EmbarkError on timeout. Used
    where a screen is transient (the adopt loading screen may
    already have given way to the embark screen by the time we
    look).
    """
    deadline = time.time() + timeout
    last = ""
    while time.time() < deadline:
        try:
            last = _screen_name(client, timeout=10.0)
        except Exception as exc:  # noqa: BLE001 - probe failed, retry
            last = f"probe failed: {exc}"
        for want in wants:
            if want in last:
                return last
        time.sleep(poll)
    raise EmbarkError(
        f"timed out waiting for one of {wants!r} (last: {last!r})")


def _keys_fast(wid: str, display: str, *keys: str,
               delay: float = KEY_DELAY) -> None:
    """Send several keys in ONE xdotool call (fast, for cursor moves).

    The cursor arrows are exact at delay 0.08 (verified live); the
    rect keys are flaky at any delay, so rect moves always re-read
    and send only the remaining delta (see move_rect_to).

    Keys are sent in batches of at most 20: a single xdotool call
    with a very long key list (a 60-tile cursor move is 60 Lefts)
    failed on a desktop Xvfb with exit 1, while shorter calls
    worked. The failure's stderr is included in the error so the
    cause (e.g. BadWindow for a stale window id) is visible.
    """
    if not keys:
        return
    env = dict(os.environ)
    env["DISPLAY"] = display
    for i in range(0, len(keys), 20):
        batch = keys[i:i + 20]
        cmd = ["xdotool", "key", "--delay", str(int(delay * 1000)),
               "--window", wid, *batch]
        res = subprocess.run(cmd, capture_output=True, timeout=60,
                             env=env)
        if res.returncode != 0:
            err = res.stderr.decode("utf-8", "replace").strip()
            raise subprocess.CalledProcessError(
                res.returncode, cmd, output=res.stdout,
                stderr=(f"xdotool failed for window {wid} on "
                        f"{display}: {err}"))


def _keys_one(wid: str, display: str, key: str,
              delay: float = 0.35) -> None:
    """Send a single key via ui._keys (one xdotool call, slow delay)."""
    ui._keys(wid, display, key, delay=delay)


# ----------------------------------------------------------------------
# Finder profile
# ----------------------------------------------------------------------

def write_profile(df_dir: Path, profile: dict[str, str],
                  civs: Optional[list[str]] = None) -> Path:
    """Write ``embark_assistant_profile.txt`` in the learned format.

    One ``[Field:Value]`` line per field in PROFILE_FIELDS order,
    then one ``[<CIV>:N/A]`` line per civilization. ``load_profile``
    validates strictly, so field names and value texts must be exact.
    ``civs`` defaults to the civ lines already in the file (if any),
    else DEFAULT_CIVS.
    """
    df_dir = Path(df_dir)
    if civs is None:
        civs = read_profile_civs(df_dir) or list(DEFAULT_CIVS)
    lines: list[str] = []
    for fname, _default in PROFILE_FIELDS:
        value = profile.get(fname, "N/A")
        lines.append(f"[{fname}:{value}]")
    for civ in civs:
        lines.append(f"[{civ}:N/A]")
    path = df_dir / PROFILE_NAME
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n")
    return path


def read_profile_civs(df_dir: Path) -> list[str]:
    """Civilization lines already in the profile file (or [] if none).

    The civ set depends on the world; reusing the lines the finder
    itself saved keeps load_profile happy on a fresh world.
    """
    path = Path(df_dir) / PROFILE_NAME
    if not path.is_file():
        return []
    civs: list[str] = []
    for line in path.read_text().splitlines():
        m = re.match(r"\[([A-Z_]+):N/A\]$", line.strip())
        if m and m.group(1) not in dict(PROFILE_FIELDS):
            civs.append(m.group(1))
    return civs


def read_profile(df_dir: Path) -> dict[str, str]:
    """Parse the profile file back into a field dict (for tests)."""
    path = Path(df_dir) / PROFILE_NAME
    out: dict[str, str] = {}
    for line in path.read_text().splitlines():
        m = re.match(r"\[([^:\]]+):([^\]]*)\]$", line.strip())
        if m:
            out[m.group(1)] = m.group(2)
    return out


# ----------------------------------------------------------------------
# fileresult screening
# ----------------------------------------------------------------------

def read_fileresult_file(df_dir: Path) -> Optional[int]:
    """Match count from ``embark_assistant_fileresult.txt`` (or None)."""
    path = fileresult_path(df_dir)
    if not path.is_file():
        return None
    text = path.read_text().strip()
    m = re.search(r"(\d+)", text)
    return int(m.group(1)) if m else None


def run_fileresult(client: DFHackClient, df_dir: Path,
                   wid: Optional[str] = None, *, display: str,
                   timeout: float = FILERESULT_TIMEOUT) -> int:
    """Screen the world with ``embark-assistant fileresult``.

    ``display`` is required (no default): the display is a property
    of the caller's DF, and a guessed display could key another
    fort's game — see ui.dismiss_dialog.

    Returns the match count from the fileresult FILE (never the
    overlay display — the two can disagree; the file is the truth).
    Every fileresult call ACTIVATES the overlay, so a second call
    fails with "already active" until the overlay is quit (``q``);
    this retries once after quitting it. The caller must be on the
    embark screen. The fileresult file takes ~20s to appear for a
    65x65 world; this polls for it.
    """
    df_dir = Path(df_dir)
    fpath = fileresult_path(df_dir)
    before = fpath.stat().st_mtime if fpath.is_file() else 0.0

    def _run_once() -> str:
        # Use the Lua route, not client.run_command("embark-assistant",
        # "fileresult"): the direct RPC RunCommand does not deliver
        # the "fileresult" argument to this plugin command (it comes
        # back CR_WRONG_USAGE / the help text), while the in-game Lua
        # dfhack.run_command parses it correctly (verified live
        # 2026-11-27: Lua route writes the file, RPC route does not).
        try:
            out = client.run_lua(
                'dfhack.run_command("embark-assistant", "fileresult")',
                timeout=timeout)
        except DFHackError as exc:
            return str(exc)
        return str(out or "")

    out = _run_once()
    if "already active" in out:
        # The overlay is up from a previous fileresult; quit it (q)
        # and retry once. The overlay is not a viewscreen, so the
        # error text is the only detector.
        if wid is None:
            raise EmbarkError(
                "fileresult: overlay already active and no window id "
                "given to quit it (pass wid/display)")
        _keys_one(wid, display, "q", delay=0.5)
        time.sleep(2.0)
        out = _run_once()
        if "already active" in out:
            raise EmbarkError(
                "fileresult: overlay still active after quitting it "
                f"(output: {out!r:.200})")
    # Poll for the file to be (re)written.
    deadline = time.time() + FILERESULT_POLL
    while time.time() < deadline:
        if fpath.is_file() and fpath.stat().st_mtime > before:
            count = read_fileresult_file(df_dir)
            if count is not None:
                return count
        time.sleep(2.0)
    # Fall back to whatever the file holds now (it may predate us).
    count = read_fileresult_file(df_dir)
    if count is None:
        raise EmbarkError(
            "fileresult: no count file after "
            f"{FILERESULT_POLL:.0f}s (output: {out!r:.200})")
    return count


# ----------------------------------------------------------------------
# Embark screen state (Lua helpers)
# ----------------------------------------------------------------------

def probe_embark(client: DFHackClient,
                 timeout: float = 30.0) -> dict[str, Any]:
    """Current embark-screen state (cursor, rect, biome index)."""
    return _run_helper(client, "probe_embark.lua", {}, timeout=timeout)


def probe_embark_state(client: DFHackClient,
                       timeout: float = 30.0) -> dict[str, Any]:
    """Full embark-screen state (warnings/civ/finder/page).

    For the 'e' failure (2026-11-28, S2 gen1): tells whether the
    screen shows a warning (in_embark_aquifer/salt/large/narrow/
    only_warning/civ_dying), no civilization is available or
    selected (available_civs_count 0 / civ_idx < 0), the vanilla
    finder is still active (finder_state, under finder.*), or the
    screen is on another tab (page; 0 is Biome). Field names are
    the DF 0.47.05 ones — the 50.x warn_flags/zoomed_in names do
    not exist here. The cursor/rect ride along so one dump answers
    both the state and the selection question.
    """
    return _run_helper(client, "probe_embark_state.lua", {},
                       timeout=timeout)


def set_embark_civ(client: DFHackClient, index: int,
                   timeout: float = 30.0) -> dict[str, Any]:
    """Select a civilization on the embark screen (civ_idx write).

    The player changes civ on the Civilization tab; this is the
    same selection made programmatically, for the probe that tests
    whether 'e' fails only under the default civ (civ_idx 1 of 2
    in S2 gen1, 2026-11-29). Returns the helper dict (ok, civ_idx).
    """
    return _run_helper(client, "set_embark_civ.lua",
                       {"index": index}, timeout=timeout)


def read_match_grid(client: DFHackClient,
                    timeout: float = 30.0) -> dict[str, Any]:
    """Matching world tiles visible in the overlay's region view.

    Returns the helper dict: ok, matches [{x, y}], count, cursor,
    viewport, grid. The overlay must be open and Find run; a count
    of 0 means no green X is visible in the current viewport (the
    caller distinguishes overlay-off / Find-not-run / no match here
    by its own state). Yellow X (preliminary) is never returned.
    The Lua JSON encoder returns a Lua array as an object with
    string numeric keys ({"1": {...}, "2": {...}}) rather than a
    JSON array, so the matches are normalised to a list here.
    """
    res = _run_helper(client, "read_match_grid.lua", {},
                      timeout=timeout)
    m = res.get("matches")
    if isinstance(m, dict):
        res["matches"] = [m[k] for k in sorted(m, key=lambda k: int(k))]
    return res


def confirm_embark(client: DFHackClient,
                   timeout: float = 30.0) -> dict[str, Any]:
    """Feed SETUP_EMBARK to the embark screen via DFHack (no X11 key).

    Delivers the interface key straight to the viewscreen through
    DFHack's simulateInput, bypassing xdotool and SDL entirely.
    Returns the helper dict (ok, fed).
    """
    return _run_helper(client, "embark_confirm.lua", {}, timeout=timeout)


# ----------------------------------------------------------------------
# Cursor and rect movement (keys only — the game-native path)
# ----------------------------------------------------------------------

def move_cursor_to(client: DFHackClient, wid: str, display: str,
                   tx: int, ty: int,
                   timeout: float = 30.0) -> dict[str, Any]:
    """Move the region cursor to (tx, ty) by single-step arrow keys.

    Single-step arrows are exact (verified live); Shift+arrows move
    an unreliable distance and are never used. Verifies via
    probe_embark after the move and retries the remaining delta
    (up to 3 rounds). NEVER writes region_pos via Lua (it crashed
    the game).
    """
    for attempt in range(3):
        state = probe_embark(client, timeout=timeout)
        if not state.get("ok"):
            raise EmbarkError(
                f"move_cursor_to: {state.get('error', state)}")
        cur = state["cursor"]
        dx = tx - int(cur["x"])
        dy = ty - int(cur["y"])
        if dx == 0 and dy == 0:
            return {"ok": True, "cursor": {"x": tx, "y": ty},
                    "attempts": attempt + 1}
        keys: list[str] = []
        keys += ["Right"] * dx if dx > 0 else ["Left"] * (-dx)
        keys += ["Down"] * dy if dy > 0 else ["Up"] * (-dy)
        _keys_fast(wid, display, *keys)
        time.sleep(0.5)
    state = probe_embark(client, timeout=timeout)
    cur = state.get("cursor", {})
    raise EmbarkError(
        f"move_cursor_to: cursor at ({cur.get('x')},{cur.get('y')}) "
        f"after 3 attempts, wanted ({tx},{ty})")


def move_rect_to(client: DFHackClient, wid: str, display: str,
                 tx: int, ty: int,
                 timeout: float = 30.0) -> dict[str, Any]:
    """Move the embark rectangle's top-left to (tx, ty) by keys.

    Uses u (up), m (down), h (left), k (right) — one tile per key.
    Registration is flaky (~30-50% at 7 FPS), so this sends at most
    RECT_BATCH keys, re-reads the rect, and sends only the remaining
    delta, until the rect is at the target (max 40 rounds). Raises
    EmbarkError if it does not converge. The rect size is unchanged
    (X/Y Dimension from the profile, normally 4x4).

    A rect that does not move at all for RECT_STALL_ROUNDS rounds
    is not flakiness — it is stuck: the embark-assistant overlay
    intercepts the rect keys while open, and key movement is
    capped at rect_max 15 (rect_min 12 for a 4x4 rect; verified
    live 2026-12-12, R2-33: m/k at (12,12) never moved, u/h/m/k
    round-trip inside the cap worked). Fail fast naming that,
    instead of burning all 40 rounds.
    """
    last_pos: tuple[int, int] | None = None
    stall_rounds = 0
    for _round in range(40):
        state = probe_embark(client, timeout=timeout)
        if not state.get("ok"):
            raise EmbarkError(
                f"move_rect_to: {state.get('error', state)}")
        mn = state["rect_min"]
        pos = (int(mn["x"]), int(mn["y"]))
        dx = tx - pos[0]
        dy = ty - pos[1]
        if dx == 0 and dy == 0:
            return {"ok": True,
                    "rect_min": {"x": tx, "y": ty},
                    "rect_max": state["rect_max"]}
        if pos == last_pos:
            stall_rounds += 1
            if stall_rounds >= RECT_STALL_ROUNDS:
                raise EmbarkError(
                    f"move_rect_to: rect stuck at ({pos[0]},{pos[1]}) "
                    f"for {stall_rounds} rounds, wanted ({tx},{ty}) "
                    f"— overlay intercepting the rect keys, or the "
                    f"target is past the key-movement cap "
                    f"(rect_max 15); quit the overlay (q) or use "
                    f"set_rect")
        else:
            stall_rounds = 0
            last_pos = pos
        keys: list[str] = []
        keys += ["k"] * dx if dx > 0 else ["h"] * (-dx)
        keys += ["m"] * dy if dy > 0 else ["u"] * (-dy)
        _keys_fast(wid, display, *keys[:RECT_BATCH])
        time.sleep(0.5)
    state = probe_embark(client, timeout=timeout)
    mn = state.get("rect_min", {})
    raise EmbarkError(
        f"move_rect_to: rect at ({mn.get('x')},{mn.get('y')}) after "
        f"40 rounds, wanted ({tx},{ty})")


def set_rect(client: DFHackClient, wid: str, display: str,
             x: int, y: int, w: int = 4, h: int = 4,
             timeout: float = 30.0) -> dict[str, Any]:
    """Set the embark rectangle via Lua, then re-sync by keys.

    The Lua write alone does NOT crash, and on region4 ``e`` worked
    immediately after a Lua-only write (verified live 2026-11-27) —
    the u/m round-trip that region3 seemed to need is NOT reliably
    required. The rect keys (u/m/h/k) do NOT move the rect at all
    after a Lua write in region4 (verified: 8 keypresses, no movement
    in any direction), so the round-trip is best-effort only: try it,
    but never fail on it — the ``e`` press in embark() is the real
    test of whether the rect is accepted. Prefer this over
    move_rect_to (keys end to end) for any long move; the keys-only
    path stalls part-way (rect stuck at y=12 after 40 rounds).
    """
    code = (
        f"local vs = dfhack.gui.getCurViewscreen()\n"
        f"local loc = vs.location\n"
        f"loc.embark_pos_min.x = {x}\n"
        f"loc.embark_pos_min.y = {y}\n"
        f"loc.embark_pos_max.x = {x + w - 1}\n"
        f"loc.embark_pos_max.y = {y + h - 1}\n"
        f"print('RECT-SET')\n")
    client.run_lua(code, timeout=timeout)
    state = probe_embark(client, timeout=timeout)
    if not state.get("ok"):
        raise EmbarkError(f"set_rect: {state.get('error', state)}")
    mn = state["rect_min"]
    if (int(mn["x"]), int(mn["y"])) != (x, y):
        raise EmbarkError(
            f"set_rect: Lua write did not take (rect at "
            f"({mn['x']},{mn['y']}), wanted ({x},{y}))")
    # Best-effort re-sync: one key step up, then back. Each step is
    # verified; a dropped key is retried a few times, then we proceed
    # anyway — ``e`` is the real acceptance test, and on region4 it
    # passed with no round-trip at all.
    synced = False
    for _ in range(3):
        _keys_fast(wid, display, "u")
        time.sleep(0.5)
        s = probe_embark(client, timeout=timeout)
        if int(s["rect_min"]["y"]) == y - 1:
            synced = True
            break
    if synced:
        for _ in range(3):
            _keys_fast(wid, display, "m")
            time.sleep(0.5)
            s = probe_embark(client, timeout=timeout)
            if (int(s["rect_min"]["x"]), int(s["rect_min"]["y"])) == (x, y):
                break
    return {"ok": True, "rect_min": {"x": x, "y": y},
            "rect_max": {"x": x + w - 1, "y": y + h - 1},
            "resynced": synced}


# ----------------------------------------------------------------------
# The embark itself
# ----------------------------------------------------------------------

def _settle_embark_warning(client: DFHackClient, wid: str,
                           display: str, forbidden: set[str],
                           timeout: float = 30.0) -> dict[str, Any]:
    """Settle the warning dialog an 'e' may have opened.

    Called after an 'e' (Lua feed or key) that did not reach the
    setup screen. Reads the game's own warnings: when any
    in_embark_* flag is set, 'e' opened the warning dialog instead
    of embarking, and the cursor keys are swallowed until it is
    settled (that is what "the cursor would not move" meant in run
    11 and in probe #4). Returns {"embarked", "warnings",
    "cancelled"}:
    - embarked True: the dialog was confirmed ('e' + Return, the
      sequence proven live on S2 gen1 2026-11-29, with a Return
      fallback) and the setup screen is up; "warnings" names what
      was confirmed.
    - cancelled True: the dialog carried a forbidden warning, so
      it was closed with Escape (a second Escape returns from the
      options screen if that opened instead) and the screen is back
      on the embark screen; the caller should try the next match.
    - both False: no dialog was open (no warnings set), so 'e'
      was not processed at all — the cursor was not on the site.
      Nothing was pressed; the caller retries or fails.
    """
    try:
        st = probe_embark_state(client, timeout=timeout)
    except Exception as exc:  # noqa: BLE001 - diagnostic only
        print(f"embark: warning read failed: {exc}", flush=True)
        return {"embarked": False, "warnings": [], "cancelled": False}
    if not st.get("ok"):
        return {"embarked": False, "warnings": [], "cancelled": False}
    warns = [k for k in EMBARK_WARN_KEYS if st.get(k)]
    if not warns:
        return {"embarked": False, "warnings": [], "cancelled": False}
    print(f"embark: warning dialog open, warnings={warns}", flush=True)
    if set(warns) & set(forbidden):
        _keys_one(wid, display, "Escape", delay=0.5)
        time.sleep(1.0)
        try:
            if _screen_name(client) == SCREEN_OPTIONS:
                _keys_one(wid, display, "Escape", delay=0.5)
                time.sleep(1.0)
        except Exception:  # noqa: BLE001 - best-effort return
            pass
        print(f"embark: warning dialog cancelled (forbidden: "
              f"{sorted(set(warns) & set(forbidden))})", flush=True)
        return {"embarked": False, "warnings": warns, "cancelled": True}
    # Confirm: 'e' + Return (proven live), then Return alone.
    for keys in (("e", "Return"), ("Return",)):
        for key in keys:
            _keys_one(wid, display, key, delay=0.5)
            time.sleep(1.0)
        try:
            _wait_screen(client, SCREEN_SETUP, timeout=10.0)
            print(f"embark: warning dialog confirmed, "
                  f"warnings={warns}", flush=True)
            return {"embarked": True, "warnings": warns,
                    "cancelled": False}
        except EmbarkError:
            continue
    # Neither confirm worked; close the dialog so the next match
    # starts clean instead of fighting a swallowed cursor.
    _keys_one(wid, display, "Escape", delay=0.5)
    time.sleep(1.0)
    try:
        if _screen_name(client) == SCREEN_OPTIONS:
            _keys_one(wid, display, "Escape", delay=0.5)
            time.sleep(1.0)
    except Exception:  # noqa: BLE001 - best-effort return
        pass
    print(f"embark: warning dialog would not confirm, "
          f"warnings={warns}", flush=True)
    return {"embarked": False, "warnings": warns, "cancelled": False}


def embark(client: DFHackClient, wid: str, display: str,
           timeout: float = 30.0,
           forbidden_warnings: Optional[set[str]] = None) -> dict[str, Any]:
    """Press ``e`` and walk through to fortress mode.

    e -> viewscreen_setupdwarfgamest ("Prepare for the Journey") ->
    Return on "Play Now!" -> viewscreen_textviewerst (arrival text) ->
    Return -> viewscreen_dwarfmodest (fortress mode). Each screen is
    verified before the next key. Returns the fort verification dict.

    'e' does not always go straight to setup: when the site carries
    a game-side warning (aquifer, salt water, ...), 'e' opens a
    warning dialog and the screen stays on the embark screen. The
    dialog is confirmed ('e' + Return) unless it carries a warning
    in ``forbidden_warnings`` (from the profile — Aquifer None
    forbids in_embark_aquifer), in which case it is cancelled with
    Escape and EmbarkError is raised so the caller can try the next
    match. Warnings confirmed on the way are recorded in the
    returned dict as "warnings_confirmed".
    """
    _wait_screen(client, SCREEN_EMBARK, timeout=timeout)
    # The overlay swallows 'e' while it is open, so close it and
    # verify it is gone. The overlay draws the green X, so an empty
    # match grid with the cursor on a known match means it is
    # closed. 'q' is the overlay's quit key; retry it, then Escape.
    overlay_closed = False
    for _ in range(3):
        try:
            grid = read_match_grid(client, timeout=timeout)
            if grid.get("ok") and int(grid.get("count", 0)) == 0:
                overlay_closed = True
                break
        except Exception:  # noqa: BLE001 - best-effort check
            pass
        _keys_one(wid, display, "q", delay=0.5)
        time.sleep(1.0)
    if not overlay_closed:
        _keys_one(wid, display, "Escape", delay=0.5)
        time.sleep(1.0)
        try:
            grid = read_match_grid(client, timeout=timeout)
            overlay_closed = bool(grid.get("ok")) and int(
                grid.get("count", 0)) == 0
        except Exception:  # noqa: BLE001 - best-effort check
            overlay_closed = False
    print(f"embark: overlay closed: {overlay_closed}", flush=True)
    # Diagnostic: log the cursor + rect + screen before the embark
    # confirm, so a rejected match shows exactly what the game
    # thought the selection was. The cursor must be ON the site:
    # 'e' acts on the tile under the cursor, and with the cursor
    # elsewhere it does nothing at all (probes #2/#3, 2026-11-29:
    # cursor at (64,64), rect at (34,23), 'e' left no trace).
    # And a site the game flags opens a warning dialog instead of
    # embarking — that is the normal path, settled below, not a
    # swallowed key (S2 gen1 run 10's "swallowed 'e'" was the salt
    # dialog at (34,23), never confirmed).
    try:
        _pre = probe_embark(client, timeout=timeout)
        if _pre.get("ok"):
            print(f"embark: pre-confirm cursor={_pre.get('cursor')} "
                  f"rect_min={_pre.get('rect_min')} "
                  f"screen={_screen_name(client)!r}", flush=True)
    except Exception:  # noqa: BLE001 - diagnostic only
        pass
    # Embark by feeding the interface key straight to the viewscreen
    # (DFHack simulateInput): no X11 key, so the sdl12-compat path
    # cannot swallow it. Fall back to the xdotool 'e' (which works
    # under real SDL 1.2) if the feed does not reach the setup screen.
    # After each attempt that misses setup, settle the warning
    # dialog it may have opened (_settle_embark_warning): a dialog
    # carrying a forbidden warning is cancelled and raises, so the
    # caller tries the next match; any other dialog is confirmed.
    forbidden = set(forbidden_warnings or set())
    embarked = False
    confirmed_warnings: list[str] = []
    for _ in range(3):
        try:
            res = confirm_embark(client, timeout=timeout)
            if not res.get("ok"):
                print(f"embark: Lua confirm refused: "
                      f"{res.get('error', res.get('reason'))}", flush=True)
                break
        except Exception as exc:  # noqa: BLE001 - fall back to keys
            print(f"embark: Lua confirm failed: {exc}", flush=True)
            break
        try:
            _wait_screen(client, SCREEN_SETUP, timeout=10.0)
            print("embark: reached setup screen via Lua confirm",
                  flush=True)
            embarked = True
            break
        except EmbarkError:
            pass
        outcome = _settle_embark_warning(
            client, wid, display, forbidden, timeout=timeout)
        if outcome["embarked"]:
            embarked = True
            confirmed_warnings = outcome["warnings"]
            break
        if outcome["cancelled"]:
            raise EmbarkError(
                "embark: site refused by the profile: warnings "
                f"{outcome['warnings']} include a forbidden one "
                f"({sorted(forbidden)})")
    if not embarked:
        for _ in range(3):
            _keys_fast(wid, display, "e")
            try:
                _wait_screen(client, SCREEN_SETUP, timeout=10.0)
                embarked = True
                break
            except EmbarkError:
                pass
            outcome = _settle_embark_warning(
                client, wid, display, forbidden, timeout=timeout)
            if outcome["embarked"]:
                embarked = True
                confirmed_warnings = outcome["warnings"]
                break
            if outcome["cancelled"]:
                raise EmbarkError(
                    "embark: site refused by the profile: warnings "
                    f"{outcome['warnings']} include a forbidden one "
                    f"({sorted(forbidden)})")
            try:
                last = _screen_name(client)
            except Exception as exc:  # noqa: BLE001 - diagnostic only
                last = f"probe failed: {exc}"
            try:
                st = probe_embark(client, timeout=timeout)
                rect = st.get("rect_min") if st.get("ok") else st.get("error")
            except Exception as exc:  # noqa: BLE001 - diagnostic only
                rect = f"probe failed: {exc}"
            print(f"embark: 'e' try failed, screen now: {last!r}, "
                  f"rect_min: {rect!r}", flush=True)
    if not embarked:
        raise EmbarkError(
            "embark: 'e' did not reach the setup screen after 3 tries "
            "(if the rect was set by Lua, re-sync it by keys first)")
    # "Play Now!" is the default selection: Return embarks with the
    # default dwarves and supplies (no prepare-carefully customising).
    _keys_one(wid, display, "Return", delay=0.5)
    _wait_screen(client, SCREEN_ARRIVAL, timeout=60.0)
    _keys_one(wid, display, "Return", delay=0.5)
    _wait_screen(client, SCREEN_FORT, timeout=60.0)
    time.sleep(2.0)
    fort = verify_fort_loaded(client, timeout=timeout)
    if confirmed_warnings:
        fort["warnings_confirmed"] = confirmed_warnings
    return fort


def verify_fort_loaded(client: DFHackClient,
                       timeout: float = 30.0) -> dict[str, Any]:
    """Verify the fort loaded: citizens, wagon, drink, date, paused."""
    return _run_helper(client, "probe_fort_loaded.lua", {},
                       timeout=timeout)


# ----------------------------------------------------------------------
# World generation
# ----------------------------------------------------------------------

#: Short-history preset name (see PRESET_250Y_BLOCK). The stock
#: world_gen.txt does not define it; generate_world ensures it
#: before -gen so a caller asking for it (the README quickstart's
#: first fort, seed screening) never hits DF's silent fallback to
#: the default parameter set. Same 65x65 world as SMALL REGION,
#: 250 years of history instead of 1050.
PRESET_250Y = "SMALL REGION 250Y"
#: The SMALL REGION 250Y preset block, appended to a gen copy's
#: ``data/init/world_gen.txt`` when it is missing (see
#: ``ensure_preset_250y``). Grounded in the stock SMALL REGION block
#: (``third_party/df_47_05/data/init/world_gen.txt:487``): an exact
#: copy with TITLE retitled and END_YEAR 1050 -> 250, nothing else
#: changed. LF endings: DF reads them fine (proved live by the S5
#: track's worktree-local fix, 2026-12-05), and the existing file
#: bytes are preserved untouched -- only this block is appended.
PRESET_250Y_BLOCK = """[WORLD_GEN]
	[TITLE:SMALL REGION 250Y]
	[DIM:65:65]
	[EMBARK_POINTS:1504]
	[END_YEAR:250]
	[BEAST_END_YEAR:100:80]
	[REVEAL_ALL_HISTORY:1]
	[CULL_HISTORICAL_FIGURES:0]
	[ELEVATION:1:400:202:202]
	[RAINFALL:0:100:101:101]
	[TEMPERATURE:25:75:101:101]
	[DRAINAGE:0:100:101:101]
	[VOLCANISM:0:100:101:101]
	[SAVAGERY:0:100:101:101]
	[ELEVATION_FREQUENCY:1:1:1:1:1:1]
	[RAIN_FREQUENCY:1:1:1:1:1:1]
	[DRAINAGE_FREQUENCY:1:1:1:1:1:1]
	[TEMPERATURE_FREQUENCY:1:1:1:1:1:1]
	[SAVAGERY_FREQUENCY:1:1:1:1:1:1]
	[VOLCANISM_FREQUENCY:1:1:1:1:1:1]
	[POLE:NORTH_AND_OR_SOUTH]
	[MINERAL_SCARCITY:2500]
	[MEGABEAST_CAP:4]
	[SEMIMEGABEAST_CAP:9]
	[TITAN_NUMBER:3]
	[TITAN_ATTACK_TRIGGER:80:0:100000]
	[DEMON_NUMBER:22]
	[NIGHT_TROLL_NUMBER:11]
	[BOGEYMAN_NUMBER:11]
	[NIGHTMARE_NUMBER:11]
	[VAMPIRE_NUMBER:11]
	[WEREBEAST_NUMBER:11]
	[WEREBEAST_ATTACK_TRIGGER:50:5000:50000]
	[SECRET_NUMBER:22]
	[REGIONAL_INTERACTION_NUMBER:22]
	[DISTURBANCE_INTERACTION_NUMBER:22]
	[EVIL_CLOUD_NUMBER:11]
	[EVIL_RAIN_NUMBER:11]
	[GENERATE_DIVINE_MATERIALS:1]
	[ALLOW_DIVINATION:1]
	[ALLOW_DEMONIC_EXPERIMENTS:1]
	[ALLOW_NECROMANCER_EXPERIMENTS:1]
	[ALLOW_NECROMANCER_LIEUTENANTS:1]
	[ALLOW_NECROMANCER_GHOULS:1]
	[ALLOW_NECROMANCER_SUMMONS:1]
	[GOOD_SQ_COUNTS:6:63:127]
	[EVIL_SQ_COUNTS:6:63:127]
	[PEAK_NUMBER_MIN:3]
	[PARTIAL_OCEAN_EDGE_MIN:1]
	[COMPLETE_OCEAN_EDGE_MIN:0]
	[VOLCANO_MIN:1]
	[REGION_COUNTS:SWAMP:66:0:0]
	[REGION_COUNTS:DESERT:66:0:0]
	[REGION_COUNTS:FOREST:264:0:0]
	[REGION_COUNTS:MOUNTAINS:528:0:0]
	[REGION_COUNTS:OCEAN:528:0:0]
	[REGION_COUNTS:GLACIER:0:0:0]
	[REGION_COUNTS:TUNDRA:0:0:0]
	[REGION_COUNTS:GRASSLAND:528:0:0]
	[REGION_COUNTS:HILLS:528:0:0]
	[EROSION_CYCLE_COUNT:250]
	[RIVER_MINS:25:25]
	[PERIODICALLY_ERODE_EXTREMES:1]
	[OROGRAPHIC_PRECIPITATION:1]
	[SUBREGION_MAX:2750]
	[CAVERN_LAYER_COUNT:3]
	[CAVERN_LAYER_OPENNESS_MIN:0]
	[CAVERN_LAYER_OPENNESS_MAX:100]
	[CAVERN_LAYER_PASSAGE_DENSITY_MIN:0]
	[CAVERN_LAYER_PASSAGE_DENSITY_MAX:100]
	[CAVERN_LAYER_WATER_MIN:0]
	[CAVERN_LAYER_WATER_MAX:100]
	[HAVE_BOTTOM_LAYER_1:1]
	[HAVE_BOTTOM_LAYER_2:1]
	[LEVELS_ABOVE_GROUND:15]
	[LEVELS_ABOVE_LAYER_1:5]
	[LEVELS_ABOVE_LAYER_2:1]
	[LEVELS_ABOVE_LAYER_3:1]
	[LEVELS_ABOVE_LAYER_4:1]
	[LEVELS_ABOVE_LAYER_5:2]
	[LEVELS_AT_BOTTOM:1]
	[CAVE_MIN_SIZE:5]
	[CAVE_MAX_SIZE:25]
	[MOUNTAIN_CAVE_MIN:6]
	[NON_MOUNTAIN_CAVE_MIN:12]
	[ALL_CAVES_VISIBLE:0]
	[SHOW_EMBARK_TUNNEL:2]
	[TOTAL_CIV_NUMBER:10]
	[TOTAL_CIV_POPULATION:15000]
	[SITE_CAP:264]
	[PLAYABLE_CIVILIZATION_REQUIRED:1]
	[ELEVATION_RANGES:528:1056:528]
	[RAIN_RANGES:264:528:264]
	[DRAINAGE_RANGES:264:528:264]
	[SAVAGERY_RANGES:264:528:264]
	[VOLCANISM_RANGES:264:528:264]

"""


def ensure_preset_250y(df_dir: Path) -> bool:
    """Ensure the SMALL REGION 250Y preset exists in the gen copy's
    ``world_gen.txt``, appending ``PRESET_250Y_BLOCK`` when it is
    missing. Returns True when the block was appended, False when
    it was already present (idempotent -- a second run never
    duplicates the block). Raises EmbarkError when the file is
    missing, unreadable, or not a world_gen file at all: a screen
    run whose preset is missing must fail loud here, not fall back
    to MEDIUM ISLAND and screen a 1050y world. The existing file
    bytes are preserved exactly; only the block is appended (with
    a newline separator when the file does not end with one).
    """
    path = Path(df_dir) / "data" / "init" / "world_gen.txt"
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        raise EmbarkError(
            f"ensure_preset_250y: no world_gen.txt in {path}") from None
    except OSError as exc:
        raise EmbarkError(
            f"ensure_preset_250y: cannot read {path}: {exc}") from exc
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise EmbarkError(
            f"ensure_preset_250y: {path} is not UTF-8: {exc}") from exc
    if "[WORLD_GEN]" not in text:
        raise EmbarkError(
            f"ensure_preset_250y: {path} has no [WORLD_GEN] block "
            "(not a world_gen.txt?)")
    if "[TITLE:SMALL REGION 250Y]" in text:
        return False
    block = PRESET_250Y_BLOCK.encode("utf-8")
    if raw and not raw.endswith(b"\n"):
        block = b"\n" + block
    path.write_bytes(raw + block)
    return True


def world_gen_preset_defined(df_dir: Path, preset: str) -> bool:
    """True when ``[TITLE:<preset>]`` is defined in the target
    ``world_gen.txt``.

    Raises EmbarkError when the file is missing, unreadable, or
    not a world_gen file at all (no ``[WORLD_GEN]`` block). A named
    preset that is not defined makes DF silently fall back to the
    default parameter set (found live 2026-12-05: screens asked
    for SMALL REGION 250Y, which no world_gen.txt defined, and DF
    generated MEDIUM ISLAND 1050y worlds instead), so a missing
    definition must fail loud here, never pass silently. The match
    is the exact bracketed title, so ``SMALL REGION`` never
    matches ``SMALL REGION 250Y``.
    """
    path = Path(df_dir) / "data" / "init" / "world_gen.txt"
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise EmbarkError(
            "world_gen_preset_defined: no world_gen.txt in "
            f"{path}") from None
    except (OSError, UnicodeDecodeError) as exc:
        raise EmbarkError(
            f"world_gen_preset_defined: cannot read {path}: "
            f"{exc}") from exc
    if "[WORLD_GEN]" not in text:
        raise EmbarkError(
            f"world_gen_preset_defined: {path} has no [WORLD_GEN] "
            "block (not a world_gen.txt?)")
    return f"[TITLE:{preset}]" in text


def generate_world(df_dir: Path, region_num: int, seed: int,
                   preset: str = "SMALL REGION",
                   timeout: float = 1800.0,
                   reuse_world: bool = False,
                   display: Optional[str] = None,
                   port: Optional[int] = None) -> dict[str, Any]:
    """Generate a world with ``./dfhack -gen <n> <seed> "<preset>"``.

    A partial ``data/save/region<N>`` left by an aborted -gen makes
    later -gen runs abort, so a stale partial dir is deleted first.
    -gen generates the world and exits; it does NOT land on the
    embark screen. World gen is slow on this VM: measured ~56 min
    CPU (~86 min wall) for SMALL REGION with history (END_YEAR
    1050) on 1.5 CPUs, so the 1800 s default can time out even on
    a quiet box — pass a longer ``timeout`` for a fresh generation
    instead of re-running and hoping. With ``reuse_world`` and a complete
    world already present for the region, the -gen step is skipped
    and the existing world is returned (``reused: True``): world gen
    is deterministic for a fixed seed, and an interrupted gen leaves
    no region dir at all, so a present world file means a completed
    world. Either world file counts for the reuse CHECK:
    ``world.dat`` (pristine, before any embark) or ``world.sav``
    (embarked and saved — a save renames world.dat to world.sav in
    the region dir, so reuse would otherwise be single-use per
    generation). But only a pristine world is EMBARKABLE through the
    script's navigation: the title screen offers "Start Playing"
    only for a world without a fort (verified live 2026-11-27, and
    by the restore proof 2026-11-28), so generate_scenario refuses
    a reused world.sav world before launching DF. A restored
    world.sav backup still preserves the world + fort for Continue
    Playing; the reuse path that avoids a regen is the backup taken
    right after -gen, while the world is still world.dat. Never
    pass ``reuse_world`` for a generation whose purpose is to prove
    determinism (a gen-2 comparison run must regenerate from the
    same seed, or the agreement is vacuous).

    A named preset that is not defined in the target
    ``world_gen.txt`` fails loud (EmbarkError) before -gen runs:
    DF would otherwise silently fall back to the default parameter
    set (found live 2026-12-05: SMALL REGION 250Y screens
    generated MEDIUM ISLAND 1050y worlds). The check is skipped
    on the reuse path, where no generation happens.

    ``display`` is the Xvfb display the gen runs on (the caller's
    DF's display — the gen display :97, never the live :99). It
    falls back to the DISPLAY environment variable; with neither
    it fails loud (EmbarkError) instead of defaulting to :99.

    ``port`` is the DFHack RPC port the -gen DF listens on. The
    gen DF serves no RPC the caller uses, but DFHack still binds
    a port: without this it binds whatever the install's
    ``dfhack-config/remote-server.json`` says — or DFHack's
    built-in 5000 when the file is absent, as on a fresh
    install — colliding with a live fort on that port while the
    caller believes its stack is on ``--port`` (clean-machine
    rehearsal, 2026-12-08: teardown refused the gen DF for
    listening on the live 5000). Pass the stack's RPC port; it is
    handed to DF as DFHACK_PORT, overriding both the config file
    and any inherited DFHACK_PORT. With ``port=None`` an inherited
    DFHACK_PORT is respected and otherwise the config file (or
    the built-in 5000) wins
    — callers running beside another DF must pass ``port``.
    """
    if port is not None and (isinstance(port, bool)
                             or not isinstance(port, int)
                             or not 1 <= port <= 65535):
        raise EmbarkError(
            f"generate_world: port must be an int in 1..65535, "
            f"got {port!r}")
    df_dir = Path(df_dir)
    world_dat = df_dir / "data" / "save" / f"region{region_num}" / "world.dat"
    world_sav = df_dir / "data" / "save" / f"region{region_num}" / "world.sav"
    if reuse_world:
        for candidate in (world_dat, world_sav):
            if candidate.is_file():
                return {"ok": True, "region": region_num, "seed": seed,
                        "preset": preset, "world_dat": str(world_dat),
                        "world_file": str(candidate),
                        "reused": True}
    if preset == PRESET_250Y:
        ensure_preset_250y(df_dir)
    if not world_gen_preset_defined(df_dir, preset):
        raise EmbarkError(
            f"generate_world: preset {preset!r} is not defined in "
            f"{df_dir}/data/init/world_gen.txt -- DF would silently "
            "fall back to the default parameter set")
    partial = df_dir / "data" / "save" / f"region{region_num}"
    if partial.is_dir():
        # A partial region dir aborts -gen; remove it first.
        import shutil
        shutil.rmtree(partial)
    # The display is the caller's DF's Xvfb display — never a
    # hardcoded fallback: a gen that guessed :99 would open the
    # game on the live fort's display.
    display = display or os.environ.get("DISPLAY")
    if not display:
        raise EmbarkError(
            "generate_world: no display: pass display= or set "
            "DISPLAY in the environment; refusing to default to :99")
    env = dict(os.environ)
    env["DISPLAY"] = display
    if port is not None:
        env["DFHACK_PORT"] = str(port)
    # Same as the generate_scenario.py launch env: SDL2 prefers
    # Wayland when WAYLAND_DISPLAY is set and ignores DISPLAY, so
    # force X11 unless the caller set a driver explicitly.
    env.setdefault("SDL_VIDEODRIVER", "x11")
    # libSDL lives in the extracted deblibs; the path is built from
    # the package list in dfagent_harness.deblibs (single source of
    # truth) — never from a hand-written ldpath file, which went
    # stale and omitted libglu1-mesa + libgl1 (2026-12-04).
    ld = deblibs_ld_library_path()
    if ld:
        env["LD_LIBRARY_PATH"] = ld
    cmd = ["./dfhack", "-gen", str(region_num), str(seed), preset]
    proc = subprocess.run(cmd, cwd=df_dir, capture_output=True,
                          text=True, timeout=timeout, env=env)
    if proc.returncode != 0 or not world_dat.is_file():
        raise EmbarkError(
            f"generate_world: -gen failed (rc={proc.returncode}, "
            f"world.dat present={world_dat.is_file()}). "
            f"stdout tail: {proc.stdout[-500:]!r} "
            f"stderr tail: {proc.stderr[-500:]!r}")
    return {"ok": True, "region": region_num, "seed": seed,
            "preset": preset, "world_dat": str(world_dat),
            "world_file": str(world_dat),
            "reused": False}


def world_backup_dir(backup_root: Path, region: int, seed: int) -> Path:
    """Backup dir for one generated world: <root>/region<N>-seed<S>."""
    return Path(backup_root) / f"region{region}-seed{seed}"


def _world_file(region_dir: Path) -> Path | None:
    """The world file in a region dir: world.dat (pristine) or
    world.sav (embarked and saved). None when neither is present —
    a partial -gen, never a complete world."""
    for name in ("world.dat", "world.sav"):
        candidate = region_dir / name
        if candidate.is_file():
            return candidate
    return None


def _count_files(d: Path) -> int:
    return sum(1 for _ in d.rglob("*") if _.is_file())


def backup_world(df_dir: Path, region: int, seed: int,
                 backup_root: Path | None = None) -> dict[str, Any]:
    """Copy the WHOLE region dir to the backup location.

    The backup lives outside the scratch DF tree (default
    ``scratch/scenario-world-backups/``, gitignored; home survives
    VM replacements), so a lost or clobbered gen copy never takes
    the backup with it. A save renames world.dat to world.sav, so
    the backup is the whole dir, never just world.dat — a
    world.dat-only backup is empty after any save.

    Standing rule: never rebuild in place. The copy is built in a
    temp dir, verified (same file count as the source and a world
    file present), and only then swapped into place: the previous
    good backup is kept until the new one is verified, then moved
    aside and removed. A source with no world file (a partial -gen)
    is refused, never backed up.
    """
    import shutil

    df_dir = Path(df_dir)
    if backup_root is None:
        backup_root = (Path(__file__).resolve().parent.parent.parent
                       / "scratch" / "scenario-world-backups")
    backup_root = Path(backup_root)
    source = df_dir / "data" / "save" / f"region{region}"
    if _world_file(source) is None:
        raise EmbarkError(
            f"backup_world: no world file in {source} (partial -gen?)")
    backup_root.mkdir(parents=True, exist_ok=True)
    dest = world_backup_dir(backup_root, region, seed)
    tmp = backup_root / f".region{region}-seed{seed}.tmp-{os.getpid()}"
    if tmp.exists():
        shutil.rmtree(tmp)
    try:
        shutil.copytree(source, tmp)
        src_count = _count_files(source)
        if _world_file(tmp) is None or _count_files(tmp) != src_count:
            raise EmbarkError(
                f"backup_world: temp copy failed verification "
                f"({tmp}, source files={src_count})")
        if dest.exists():
            old = backup_root / f".region{region}-seed{seed}.old"
            if old.exists():
                shutil.rmtree(old)
            dest.rename(old)
            try:
                tmp.rename(dest)
            except Exception:
                old.rename(dest)
                raise
            shutil.rmtree(old)
        else:
            tmp.rename(dest)
    finally:
        if tmp.exists():
            shutil.rmtree(tmp)
    return {"ok": True, "region": region, "seed": seed,
            "backup": str(dest), "files": src_count,
            "world_file": _world_file(dest).name}


def restore_world(df_dir: Path, region: int, seed: int,
                  backup_root: Path | None = None) -> dict[str, Any]:
    """Restore a backed-up world into the DF tree.

    Returns ``{"restored": False}`` when there is nothing to do: no
    backup for this (region, seed), or the region dir already holds
    a world file — a good world is never clobbered. A partial region
    dir (no world file) is removed first. The copy goes through a
    temp dir and is verified before the rename, so a failed restore
    never leaves a half region dir behind. The caller still passes
    ``reuse_world=True`` to generate_world afterwards: the restored
    world must be reused, not regenerated over. Note the restored
    world is only EMBARKABLE when it is pre-save (world.dat): a
    restored world.sav world preserves the world + fort for
    Continue Playing, but the title screen offers no fresh embark
    on a fort-bearing world (generate_scenario refuses it before
    launching DF — verified live by the restore proof 2026-11-28).
    """
    import shutil

    df_dir = Path(df_dir)
    if backup_root is None:
        backup_root = (Path(__file__).resolve().parent.parent.parent
                       / "scratch" / "scenario-world-backups")
    backup_root = Path(backup_root)
    backup = world_backup_dir(backup_root, region, seed)
    if _world_file(backup) is None:
        return {"restored": False, "reason": "no backup",
                "backup": str(backup)}
    target = df_dir / "data" / "save" / f"region{region}"
    if _world_file(target) is not None:
        return {"restored": False, "reason": "world already present",
                "target": str(target)}
    tmp = target.parent / f".region{region}.restore-{os.getpid()}"
    if tmp.exists():
        shutil.rmtree(tmp)
    try:
        shutil.copytree(backup, tmp)
        src_count = _count_files(backup)
        if _world_file(tmp) is None or _count_files(tmp) != src_count:
            raise EmbarkError(
                f"restore_world: temp copy failed verification "
                f"({tmp}, backup files={src_count})")
        if target.exists():
            shutil.rmtree(target)
        tmp.rename(target)
    finally:
        if tmp.exists():
            shutil.rmtree(tmp)
    return {"restored": True, "region": region, "seed": seed,
            "backup": str(backup), "target": str(target),
            "files": src_count,
            "world_file": _world_file(target).name}


# ----------------------------------------------------------------------
# Navigation: title -> embark screen
# ----------------------------------------------------------------------

def _escape_to_title(client: DFHackClient, wid: str,
                     display: str) -> bool:
    """Escape back to the title screen and verify we are there.

    A single Escape from the load-screen wrapper lands on Options,
    not the title, so Escape up to 3 times, checking the screen
    after each. Returns True when the title is confirmed.
    """
    for _ in range(3):
        try:
            cur = _screen_name(client, timeout=10.0)
        except Exception:  # noqa: BLE001 - probe failed, retry
            cur = "?"
        if SCREEN_TITLE in cur:
            return True
        _keys_one(wid, display, "Escape", delay=0.5)
        time.sleep(1.0)
    try:
        return SCREEN_TITLE in _screen_name(client, timeout=10.0)
    except Exception:  # noqa: BLE001 - probe failed at the end
        return False


def _fort_save_dirs(df_dir: Path | str) -> list[str]:
    """Names of save dirs under ``df_dir`` holding a fort (world.sav).

    A save renames world.dat to world.sav, so world.sav is the
    ground truth for "this copy bears a fort" — the same signal
    _clear_other_regions (scripts/generate_scenario.py) clears by.
    A fresh copy with no data/save dir yet has no fort saves.
    Raises EmbarkError when df_dir is not a path or does not exist:
    a guard that cannot inspect its target must not wave it through.
    """
    if not isinstance(df_dir, (str, Path)) or not str(df_dir):
        raise EmbarkError(
            "navigate_to_embark_screen: df_dir must be a path, "
            f"got {df_dir!r}")
    root = Path(df_dir)
    if not root.is_dir():
        raise EmbarkError(
            "navigate_to_embark_screen: df_dir does not exist, "
            f"cannot verify it is fort-free: {root}")
    save_dir = root / "data" / "save"
    if not save_dir.is_dir():
        return []
    try:
        return sorted(child.name for child in save_dir.iterdir()
                      if child.is_dir()
                      and (child / "world.sav").is_file())
    except OSError as exc:
        raise EmbarkError(
            "navigate_to_embark_screen: cannot inspect "
            f"{save_dir}, cannot verify it is fort-free: {exc}"
        ) from exc


def navigate_to_embark_screen(client: DFHackClient, wid: str,
                              display: str,
                              timeout: float = 60.0,
                              df_dir: Path | str | None = None,
                              ) -> dict[str, Any]:
    """Title -> Start Playing -> Dwarf Fortress -> embark screen.

    Return on "Start Playing" loads the world (viewscreen_adopt_
    regionst) and lands on viewscreen_choose_start_sitest. Keys
    sometimes do not register on first press (and the first keypress
    after a relaunch can hit a black/loading screen and be lost), so
    every step is verified by the screen name before the next key,
    with retries. "Continue Playing" only loads saved forts; it is
    never the embark path.

    Fort-bearing copies are refused, never navigated into. The
    established contract is that script callers clear fort saves
    from their disposable gen copy before launching DF
    (_clear_other_regions in scripts/generate_scenario.py, also
    used by scripts/screen_seeds.py); this function does not delete
    saves itself — it does not know which region to keep, and DF is
    already running on the copy. Two guards enforce the contract
    here, at the function, so a hand-launched DF on a dirty copy
    fails honestly instead of hitting "Continue Playing" first
    (clear-other-regions finding 3): when ``df_dir`` is given, any
    save dir holding world.sav refuses before a single key is
    pressed, naming the dirs; and if a probe Return still lands on
    the load screen (df_dir omitted, or saves appeared after the
    check), it Escapes back to the title and refuses with the same
    named reason instead of pressing Down past "Continue Playing"
    — that layout is exactly the unsupported dirty-copy case that
    broke nav twice on 2026-12-05.

    On a clean copy "Continue Playing" is absent and "Start
    Playing" is already selected — Down overshoots to "Create New
    World" (verified live 2026-11-28: the S1 gen DF, region6 with
    no fort, showed exactly that menu, and three Down+Return tries
    all landed on viewscreen_new_regionst). So each round presses
    Return first and reads the resulting screen: adopt/embark means
    done; the load screen means fort-bearing (refuse, above); still
    on the title means the key was lost, so retry Return.

    "Start Playing" appears on the title screen only when a world
    without a fort exists (verified live 2026-11-27: it was absent
    while region1/region3 both had forts, and appeared once region4
    was generated). If no such world exists, generate one first
    (generate_world) — do not press keys expecting Start Playing.
    """
    if df_dir is not None:
        fort_saves = _fort_save_dirs(df_dir)
        if fort_saves:
            raise EmbarkError(
                "navigate_to_embark_screen: refusing fort-bearing "
                f"DF copy {df_dir}: fort save(s) {fort_saves} put "
                "'Continue Playing' first on the title screen. "
                "Clear fort saves from the disposable copy first "
                "(_clear_other_regions) or use a clean copy; "
                "navigation never loads a saved fort.")
    _wait_screen(client, SCREEN_TITLE, timeout=timeout)
    time.sleep(2.0)  # let the title screen finish rendering
    # The adopt screen is transient — the world may already be on
    # the embark screen, or on the intermediate update_regionst, by
    # the time we look — so accept any of them here.
    _ADOPT_OR_EMBARK = ("viewscreen_adopt_regionst",
                        "viewscreen_update_regionst", SCREEN_EMBARK)
    last = ""
    for _ in range(3):
        _keys_one(wid, display, "Return", delay=0.5)
        try:
            _wait_either_screen(
                client, _ADOPT_OR_EMBARK, timeout=30.0)
            break
        except EmbarkError:
            pass
        try:
            last = _screen_name(client, timeout=10.0)
        except Exception:  # noqa: BLE001 - probe failed, retry
            last = "?"
        if SCREEN_LOAD in last:
            # "Continue Playing" was selected: this copy bears a
            # fort. Escape back to the title (never select a saved
            # fort) and refuse with the named reason.
            back = _escape_to_title(client, wid, display)
            raise EmbarkError(
                "navigate_to_embark_screen: refusing fort-bearing "
                "DF copy: 'Continue Playing' is first on the title "
                "screen (probe Return landed on the load screen; "
                f"escaped back to title: {back}). Clear fort saves "
                "from the disposable copy first "
                "(_clear_other_regions) or use a clean copy; "
                "navigation never loads a saved fort.")
        # Otherwise still on the title (Return lost) or somewhere
        # unexpected: Escape back to the title and retry Return.
        _escape_to_title(client, wid, display)
    else:
        raise EmbarkError(
            "navigate_to_embark_screen: could not leave the title "
            f"screen via Start Playing after 3 tries (last: {last!r})")
    # World/mode selection: "Start Playing" loads the (only) world
    # without a fort. The adopt screen (viewscreen_adopt_regionst)
    # is purely a world-LOADING screen (cur_step/progress, no mode
    # fields) — it transitions via viewscreen_update_regionst to the
    # embark screen on its own once loading finishes. Do NOT press
    # Return after adopt: an extra Return once selected Adventurer
    # (viewscreen_setupadventurest) instead. So: wait for the embark
    # screen directly, with a long timeout for the world load.
    _wait_screen(client, SCREEN_EMBARK, timeout=180.0)
    return {"ok": True, "screen": SCREEN_EMBARK}


# ----------------------------------------------------------------------
# Match scanning
# ----------------------------------------------------------------------

def scan_matches(client: DFHackClient, wid: str, display: str,
                 timeout: float = 30.0) -> list[dict[str, int]]:
    """All matching world tiles, by sweeping the cursor over the world.

    The overlay's region view is 16 wide (x) by 41 tall (y) around
    the cursor, so the cursor is stepped through viewport centres
    (x in 8,24,40,56,64; y in 20,61 for a 65x65 world) and the
    region view is read at each stop. Matches are deduplicated.
    The overlay must be open and Find already run.
    """
    state = probe_embark(client, timeout=timeout)
    if not state.get("ok"):
        raise EmbarkError(f"scan_matches: {state.get('error', state)}")
    # World dimensions from the first grid read.
    first = read_match_grid(client, timeout=timeout)
    if not first.get("ok"):
        raise EmbarkError(f"scan_matches: {first.get('error', first)}")
    grid = first["grid"]
    dim_x, dim_y = int(grid["dim_x"]), int(grid["dim_y"])
    # Viewport span for this grid size (80x50 -> 16 wide, 41 tall).
    vp = viewport_for_cursor(0, 0, int(grid["w"]), int(grid["h"]),
                             dim_x, dim_y)
    xs = sweep_centres(dim_x, vp["span_x"])
    ys = sweep_centres(dim_y, vp["span_y"])
    found: dict[tuple[int, int], dict[str, int]] = {}
    for cy in ys:
        for cx in xs:
            move_cursor_to(client, wid, display, cx, cy,
                           timeout=timeout)
            time.sleep(0.5)
            res = read_match_grid(client, timeout=timeout)
            if not res.get("ok"):
                continue
            for m in res.get("matches", []):
                found[(int(m["x"]), int(m["y"]))] = {
                    "x": int(m["x"]), "y": int(m["y"])}
    return sorted(found.values(), key=lambda m: (m["y"], m["x"]))


# ----------------------------------------------------------------------
# End-to-end driver
# ----------------------------------------------------------------------

def embark_site(client: DFHackClient, df_dir: Path, wid: str,
                display: str, profile: Optional[dict[str, str]] = None,
                civs: Optional[list[str]] = None,
                timeout: float = 30.0) -> dict[str, Any]:
    """Full embark: profile -> fileresult -> pick a match -> embark.

    Assumes the game is already on the embark screen
    (viewscreen_choose_start_sitest) for the target world. Returns
    the fort verification dict. Steps:
      1. Write the finder profile.
      2. fileresult screen (quit the overlay first if active);
         require a nonzero count.
      3. The overlay is already active (fileresult activated it);
         open the full finder (f), Load (l), Find (f) — the finder
         dismisses and the overlay shows the match grid.
      4. Scan for matches; pick the first (topmost, then leftmost).
      5. Move the cursor to it, move the rect to it (keys).
      6. Embark (e -> Play Now! -> arrival -> fort) and verify.
    """
    df_dir = Path(df_dir)
    profile = dict(profile) if profile is not None else dict(M2_PROFILE)
    write_profile(df_dir, profile, civs=civs)
    count = run_fileresult(client, df_dir, wid=wid, display=display)
    if count <= 0:
        raise EmbarkError(
            "embark_site: fileresult found 0 matches for the profile "
            "(loosen a criterion and retry)")
    # The overlay is already active: run_fileresult activates it (every
    # embark-assistant invocation does), so do NOT press "a" here — it
    # would toggle the overlay off. Go straight to the full finder.
    _keys_one(wid, display, "f", delay=0.5)  # overlay f -> full finder
    time.sleep(1.0)
    _keys_one(wid, display, "l", delay=0.5)  # finder l -> Load profile
    time.sleep(1.0)
    _keys_one(wid, display, "f", delay=0.5)  # finder f -> Find
    time.sleep(2.0)
    # The Find runs async and only paints green X once it finishes;
    # on a slow frame rate the first sweep can read an empty grid
    # even though fileresult (the file) already counted matches.
    # Re-sweep a few times so the Find can finish, instead of
    # failing on a still-running search.
    matches: list[dict[str, int]] = []
    for _attempt in range(3):
        matches = scan_matches(client, wid, display, timeout=timeout)
        if matches:
            break
        print(f"embark_site: match grid empty (attempt {_attempt + 1}/3), "
              "waiting for Find to finish", flush=True)
        time.sleep(10.0)
    if not matches:
        raise EmbarkError(
            "embark_site: fileresult said "
            f"{count} matches but the match grid showed none "
            "(overlay/Find state — retry after re-opening the finder)")
    # Quit the overlay before moving the rect: with the overlay open
    # the u/m/h/k rect keys are intercepted (the rect stalls part-way
    # — verified live 2026-11-27: rect stuck at (12,12) after 40
    # rounds with the overlay up). Arrow keys still move the cursor
    # with the overlay open, but the rect keys do not.
    _keys_one(wid, display, "q", delay=0.5)
    time.sleep(1.0)
    # Try matches in order (up to 3): the embark screen can reject a
    # match — 'e' opens a warning dialog for a site the game flags
    # (salt, aquifer, ...), and a dialog carrying a warning the
    # profile forbids (Aquifer None) is cancelled, never confirmed
    # (see _settle_embark_warning). A rejected match is not a failed
    # run; the next match may embark fine. Each attempt re-moves the
    # cursor and re-sets the rect, so a stale rect from a failed
    # match cannot leak into the next try.
    forbidden = forbidden_warnings_for_profile(profile)
    last_err: Optional[Exception] = None
    fort: Optional[dict[str, Any]] = None
    target: Optional[dict[str, int]] = None
    for _attempt, _target in enumerate(matches[:3]):
        target = _target
        print(f"embark_site: trying match {_attempt + 1}/"
              f"{min(3, len(matches))} at "
              f"({target['x']},{target['y']})", flush=True)
        try:
            move_cursor_to(client, wid, display, target["x"],
                           target["y"], timeout=timeout)
            # Position the rect by Lua (set_rect): the keys-only
            # move_rect_to stalls on long moves (the rect keys do not
            # move the rect after a Lua write / over distance —
            # verified live 2026-11-27). The Lua write is verified by
            # probe, and ``e`` in embark() is the real acceptance
            # test.
            set_rect(client, wid, display, target["x"], target["y"],
                     timeout=timeout)
            fort = embark(client, wid, display, timeout=timeout,
                          forbidden_warnings=forbidden)
            break
        except EmbarkError as exc:
            print(f"embark_site: match at ({target['x']},"
                  f"{target['y']}) rejected: {exc}", flush=True)
            last_err = exc
            continue
    if fort is None or target is None:
        raise EmbarkError(
            f"embark_site: all {min(3, len(matches))} matches "
            f"rejected (last: {last_err})")
    fort["matches"] = count
    fort["target"] = target
    fort["scanned"] = len(matches)
    return fort
