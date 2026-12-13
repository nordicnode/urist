"""Offline tests for the embark module (no game needed).

Covers the pure parts: profile formatting and round-trip, fileresult
file parsing, the overlay viewport math (shared with the Lua helper),
screen-to-world conversion, and the scan sweep positions. The live
embark path is tested in tests/test_embark_live.py.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import embark  # noqa: E402


def test_profile_has_all_fields_in_order(tmp_path):
    path = embark.write_profile(tmp_path, dict(embark.M2_PROFILE))
    lines = path.read_text().splitlines()
    # 51 fields + 4 civ lines (region3's set).
    assert len(lines) == len(embark.PROFILE_FIELDS) + 4
    fields = [ln[1:ln.index(":")] for ln in lines[:len(embark.PROFILE_FIELDS)]]
    assert fields == [f for f, _ in embark.PROFILE_FIELDS]
    # Every line is [Field:Value] with no stray whitespace.
    for ln in lines:
        assert ln.startswith("[") and ln.endswith("]")
        assert ": " not in ln


def test_profile_m2_values(tmp_path):
    embark.write_profile(tmp_path, dict(embark.M2_PROFILE))
    got = embark.read_profile(tmp_path)
    assert got["Metal 1"] == "ZINC"
    assert got["X Dimension"] == "4"
    assert got["Y Dimension"] == "4"
    assert got["Min River"] == "Brook"
    assert got["Aquifer"] == "None"
    assert got["Flux"] == "Present"
    assert got["Min Soil"] == "Shallow"
    assert got["Min Soil Everywhere"] == "All"
    assert got["Freezing"] == "Never Frozen"
    assert got["Min Trees"] == "Woodland"
    assert got["High Savagery"] == "Absent"
    assert got["Evil"] == "Absent"
    assert got["Reanimation"] == "None"
    # Civ lines present.
    assert got["ELF"] == "N/A"
    assert got["HUMAN"] == "N/A"
    assert got["GOBLIN"] == "N/A"
    assert got["SKULKING"] == "N/A"


def test_profile_reuses_existing_civs(tmp_path):
    # A profile saved by the finder on another world keeps its civs.
    existing = tmp_path / embark.PROFILE_NAME
    existing.parent.mkdir(parents=True)
    existing.write_text("[X Dimension:4]\n[DWARF:N/A]\n[ELF:N/A]\n")
    civs = embark.read_profile_civs(tmp_path)
    assert civs == ["DWARF", "ELF"]
    embark.write_profile(tmp_path, dict(embark.M2_PROFILE))
    got = embark.read_profile(tmp_path)
    assert got["DWARF"] == "N/A"
    assert got["ELF"] == "N/A"
    assert "SKULKING" not in got


def test_profile_overrides_a_field(tmp_path):
    prof = dict(embark.M2_PROFILE)
    prof["Metal 1"] = "COPPER"
    embark.write_profile(tmp_path, prof)
    assert embark.read_profile(tmp_path)["Metal 1"] == "COPPER"


def test_read_fileresult_file(tmp_path):
    # The file lives under data/init/ (verified live 2026-11-27),
    # not at the DF root.
    assert embark.read_fileresult_file(tmp_path) is None
    (tmp_path / "data" / "init").mkdir(parents=True)
    (tmp_path / "data" / "init" / embark.FILERESULT_NAME).write_text("42\n")
    assert embark.read_fileresult_file(tmp_path) == 42
    (tmp_path / "data" / "init" / embark.FILERESULT_NAME).write_text("Matching: 0\n")
    assert embark.read_fileresult_file(tmp_path) == 0


def test_viewport_centre_80x50():
    # Cursor (28,42) on an 80x50 grid, 65x65 world (the live case).
    vp = embark.viewport_for_cursor(28, 42, 80, 50, 65, 65)
    assert vp["left_x"] == 20  # 28 - 8
    assert vp["top_y"] == 22   # 42 - 20
    assert vp["right_x"] == 35  # 20 + 15
    assert vp["bottom_y"] == 62  # 22 + 40
    assert vp["span_x"] == 15
    assert vp["span_y"] == 40


def test_viewport_clamps_at_origin():
    vp = embark.viewport_for_cursor(0, 0, 80, 50, 65, 65)
    assert vp["left_x"] == 0
    assert vp["top_y"] == 0
    assert vp["right_x"] == 15
    assert vp["bottom_y"] == 40


def test_viewport_clamps_at_far_edge():
    # Cursor at the far corner: the viewport slides back so the
    # right/bottom edge stays inside the world.
    vp = embark.viewport_for_cursor(64, 64, 80, 50, 65, 65)
    assert vp["right_x"] == 64
    assert vp["left_x"] == 49  # 64 - 15
    assert vp["bottom_y"] == 64
    assert vp["top_y"] == 24  # 64 - 40


def test_screen_to_world_round_trip():
    # The live match: screen (35,35) with cursor (28,42) mapped to
    # world (35,55). Region view origin is (18, 2) on screen.
    vp = embark.viewport_for_cursor(28, 42, 80, 50, 65, 65)
    # World (25,55) is the top-left of the target match; it sits at
    # screen (25 - 20 + 18, 55 - 22 + 2) = (23, 35).
    assert embark.screen_to_world(23, 35, vp) == (25, 55)
    assert embark.screen_to_world(18, 2, vp) == (20, 22)
    assert embark.screen_to_world(33, 42, vp) == (35, 62)


def test_sweep_centres_65x65():
    # 65-wide world, span 16: centres tile the axis, last tile added.
    assert embark.sweep_centres(65, 16) == [8, 24, 40, 56, 64]
    # Span 41: [20, 61] already covers to the edge after clamping,
    # but the append is a safe over-approximation (one redundant
    # read) that guarantees the last tile is covered.
    assert embark.sweep_centres(65, 41) == [20, 61, 64]
    # Exact tiling lands on the last tile already.
    assert embark.sweep_centres(64, 16) == [8, 24, 40, 56, 63]


def test_rect_key_mapping():
    # The rect keys (u/m/h/k) and their directions, as the module
    # uses them in move_rect_to: k=+x, h=-x, m=+y, u=-y.
    # (Exercised here as documentation of the learned mapping;
    # the live test proves it against the game.)
    mapping = {"u": (0, -1), "m": (0, 1), "h": (-1, 0), "k": (1, 0)}
    assert mapping["u"] == (0, -1)
    assert mapping["m"] == (0, 1)
    assert mapping["h"] == (-1, 0)
    assert mapping["k"] == (1, 0)
    # 'l' is NOT a rect key.
    assert "l" not in mapping


def test_fileresult_path_is_under_data_init(tmp_path):
    # Verified live 2026-11-27: the file is at data/init/, not the DF root.
    assert embark.fileresult_path(tmp_path) == (
        tmp_path / "data" / "init" / embark.FILERESULT_NAME)


def test_read_match_grid_normalises_dict_matches(monkeypatch):
    # The Lua JSON encoder returns a Lua array as an object with
    # string numeric keys ({"1": {x, y}, ...}); read_match_grid must
    # normalise it to a list (verified live 2026-11-27, region4).
    fake = {"ok": True, "count": 2,
            "matches": {"2": {"x": 14, "y": 50},
                        "1": {"x": 10, "y": 41}}}
    monkeypatch.setattr(embark, "_run_helper",
                        lambda *a, **k: fake)
    res = embark.read_match_grid(None)
    assert res["matches"] == [{"x": 10, "y": 41}, {"x": 14, "y": 50}]
    assert res["count"] == 2


def test_confirm_embark_runs_lua_helper(monkeypatch):
    # confirm_embark must feed the embark key through the Lua helper
    # (embark_confirm.lua), not through an X11 key.
    seen = {}

    def fake_run_helper(client, name, params, timeout=30.0):
        seen["name"] = name
        return {"ok": True, "fed": "SETUP_EMBARK"}

    monkeypatch.setattr(embark, "_run_helper", fake_run_helper)
    res = embark.confirm_embark(None)
    assert seen["name"] == "embark_confirm.lua"
    assert res == {"ok": True, "fed": "SETUP_EMBARK"}


def test_probe_embark_state_runs_lua_helper(monkeypatch):
    # probe_embark_state must read the screen through its own Lua
    # helper (probe_embark_state.lua) and pass the dict through.
    seen = {}

    def fake_run_helper(client, name, params, timeout=30.0):
        seen["name"] = name
        return {"ok": True, "page": 0, "in_embark_aquifer": False,
                "in_embark_civ_dying": False, "civ_idx": 0,
                "available_civs_count": 3, "finder_state": -1}

    monkeypatch.setattr(embark, "_run_helper", fake_run_helper)
    res = embark.probe_embark_state(None)
    assert seen["name"] == "probe_embark_state.lua"
    assert res["page"] == 0
    assert res["civ_idx"] == 0


def test_probe_embark_state_helper_file_exists():
    # The Lua helper the wrapper names must exist in the repo and
    # dump the fields the probe reads (a missing file would fail
    # only live, at the moment the probe needs it). Field names are
    # the DF 0.47.05 ones: the warnings are six in_embark_* bools,
    # the civ is civ_idx over available_civs, the vanilla finder
    # lives under finder.* (the 50.x warn_flags/zoomed_in names do
    # not exist in 0.47.05 and killed the first probe's dumps).
    # civs carries each available civ's entity_raw code.
    from pathlib import Path

    helper = (Path(embark.__file__).parent / "lua"
              / "probe_embark_state.lua")
    text = helper.read_text()
    for field in ("in_embark_aquifer", "in_embark_salt",
                  "in_embark_large", "in_embark_narrow",
                  "in_embark_only_warning", "in_embark_civ_dying",
                  "civ_idx", "available_civs", "finder_state", "page",
                  "civs", "entity_raw", "embark_biome_rgn"):
        assert field in text, field
    for gone in ("vs.warn_flags", "vs.zoomed_in",
                 "vs.doing_site_finder", "vs.selected_civ",
                 "vs.start_civ"):
        assert gone not in text, gone


def test_set_embark_civ_runs_lua_helper(monkeypatch):
    # set_embark_civ must select the civ through its own Lua
    # helper (set_embark_civ.lua) and pass the index through.
    seen = {}

    def fake_run_helper(client, name, params, timeout=30.0):
        seen["name"] = name
        seen["params"] = params
        return {"ok": True, "civ_idx": params["index"]}

    monkeypatch.setattr(embark, "_run_helper", fake_run_helper)
    res = embark.set_embark_civ(None, 0)
    assert seen["name"] == "set_embark_civ.lua"
    assert seen["params"] == {"index": 0}
    assert res["civ_idx"] == 0


def test_set_embark_civ_helper_file_exists():
    # The Lua helper the wrapper names must exist in the repo
    # (a missing file would fail only live, when the probe
    # tries to switch civs).
    from pathlib import Path

    helper = (Path(embark.__file__).parent / "lua"
              / "set_embark_civ.lua")
    text = helper.read_text()
    assert "civ_idx" in text
    assert "PARAMS.index" in text


def test_forbidden_warnings_for_profile():
    # M2_PROFILE says Aquifer None, so a site the game flags
    # in_embark_aquifer is cancelled, never confirmed. A profile
    # that allows aquifers forbids nothing.
    assert embark.forbidden_warnings_for_profile(
        dict(embark.M2_PROFILE)) == {"in_embark_aquifer"}
    assert embark.forbidden_warnings_for_profile(
        {"Aquifer": "Present"}) == set()
    assert embark.forbidden_warnings_for_profile({}) == set()


def _mock_settle(monkeypatch, state):
    # Patch the four calls _settle_embark_warning makes, recording
    # the keys it sends and faking the setup screen after a
    # confirm ('e' + Return). Returns the recorded keys.
    keys = []

    def fake_state(client, timeout=30.0):
        return dict(state)

    def fake_keys_one(wid, display, key, delay=0.0):
        keys.append(key)

    def fake_wait(client, want, timeout=30.0):
        return want

    def fake_screen(client, timeout=30.0):
        return embark.SCREEN_EMBARK

    monkeypatch.setattr(embark, "probe_embark_state", fake_state)
    monkeypatch.setattr(embark, "_keys_one", fake_keys_one)
    monkeypatch.setattr(embark, "_wait_screen", fake_wait)
    monkeypatch.setattr(embark, "_screen_name", fake_screen)
    return keys


def test_settle_embark_warning_confirms_allowed(monkeypatch):
    # A salt dialog (not forbidden by M2_PROFILE) is confirmed
    # with 'e' + Return and reaches setup; the warning is named.
    keys = _mock_settle(monkeypatch, {
        "ok": True, "in_embark_salt": True,
        "in_embark_aquifer": False})
    res = embark._settle_embark_warning(
        None, "wid", ":97", {"in_embark_aquifer"})
    assert res["embarked"] is True
    assert res["warnings"] == ["in_embark_salt"]
    assert res["cancelled"] is False
    assert keys == ["e", "Return"]


def test_settle_embark_warning_cancels_forbidden(monkeypatch):
    # An aquifer dialog under M2_PROFILE (Aquifer None) is
    # cancelled with Escape, never confirmed; setup is never
    # waited for.
    keys = _mock_settle(monkeypatch, {
        "ok": True, "in_embark_aquifer": True,
        "in_embark_salt": False})
    res = embark._settle_embark_warning(
        None, "wid", ":97", {"in_embark_aquifer"})
    assert res["embarked"] is False
    assert res["cancelled"] is True
    assert res["warnings"] == ["in_embark_aquifer"]
    assert keys == ["Escape"]


def test_settle_embark_warning_no_dialog(monkeypatch):
    # No warnings set means no dialog is open, so 'e' was not
    # processed at all; nothing is pressed and the caller retries
    # or fails on its own terms.
    keys = _mock_settle(monkeypatch, {
        "ok": True, "in_embark_aquifer": False,
        "in_embark_salt": False})
    res = embark._settle_embark_warning(
        None, "wid", ":97", {"in_embark_aquifer"})
    assert res == {"embarked": False, "warnings": [],
                   "cancelled": False}
    assert keys == []


def test_keys_fast_chunks_long_key_lists(monkeypatch):
    # A 60-tile cursor move is 60 Lefts in one call; a single
    # xdotool call with a very long key list failed with exit 1
    # on a desktop Xvfb (2026-11-28), while shorter calls worked.
    # Keys go out in batches of at most 20.
    import subprocess

    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout=b"",
                                           stderr=b"")

    monkeypatch.setattr(embark.subprocess, "run", fake_run)
    embark._keys_fast("4194358", ":97", *(["Left"] * 25))
    assert len(calls) == 2
    assert calls[0].count("Left") == 20
    assert calls[1].count("Left") == 5


def test_keys_fast_reports_xdotool_stderr(monkeypatch):
    # A failed xdotool call must name the window, the display and
    # the real error (e.g. BadWindow for a stale window id),
    # instead of a bare exit status.
    import subprocess

    def fake_run(cmd, **kwargs):
        return subprocess.CompletedProcess(
            cmd, 1, stdout=b"",
            stderr=b"X Error of failed request:  BadWindow\n")

    monkeypatch.setattr(embark.subprocess, "run", fake_run)
    with pytest.raises(subprocess.CalledProcessError) as excinfo:
        embark._keys_fast("4194358", ":97", "Left")
    err = excinfo.value.stderr
    assert "4194358" in err
    assert ":97" in err
    assert "BadWindow" in err


def _world_gen_with_preset(tmp_path, preset="SMALL REGION"):
    """A minimal world_gen.txt defining the given preset title."""
    path = tmp_path / "data" / "init" / "world_gen.txt"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"[WORLD_GEN]\n\t[TITLE:{preset}]\n\t[END_YEAR:1050]\n",
                    encoding="utf-8")
    return path


def test_generate_world_reuse_skips_regen(monkeypatch, tmp_path):
    # A complete world.dat + reuse_world=True must not run -gen at all:
    # the timeout that orphaned the generating DF is the live case
    # (S1 gen 1, 2026-11-28: -gen timed out at 1800 s, the DF finished
    # the world afterwards, and the re-run must reuse it, not delete
    # it and start over).
    world_dat = tmp_path / "data" / "save" / "region6" / "world.dat"
    world_dat.parent.mkdir(parents=True)
    world_dat.write_bytes(b"WORLD")
    monkeypatch.setattr(embark.subprocess, "run",
                        lambda *a, **k: (_ for _ in ()).throw(
                            AssertionError("must not run -gen")))
    res = embark.generate_world(tmp_path, 6, 20261127, reuse_world=True)
    assert res["ok"] is True and res["reused"] is True
    assert res["world_dat"] == str(world_dat)
    assert world_dat.is_file()


def test_generate_world_no_reuse_deletes_partial_and_runs(monkeypatch,
                                                         tmp_path):
    # Without reuse_world, a partial region dir (no world.dat) is
    # deleted first and -gen runs with the given timeout.
    partial = tmp_path / "data" / "save" / "region6"
    (partial / "stray").mkdir(parents=True)
    _world_gen_with_preset(tmp_path)
    calls = {}

    class FakeProc:
        returncode = 0
        stdout = ""
        stderr = ""

    def fake_run(cmd, **kwargs):
        calls["cmd"] = cmd
        calls["timeout"] = kwargs.get("timeout")
        calls["env"] = kwargs.get("env", {})
        # -gen recreates the region dir it was deleted from.
        partial.mkdir(parents=True, exist_ok=True)
        (partial / "world.dat").write_bytes(b"WORLD")
        return FakeProc()

    monkeypatch.setattr(embark.subprocess, "run", fake_run)
    res = embark.generate_world(tmp_path, 6, 20261127, timeout=3600.0,
                                display=":98")
    assert calls["env"]["DISPLAY"] == ":98"
    assert res["ok"] is True and res["reused"] is False
    assert calls["cmd"][:4] == ["./dfhack", "-gen", "6", "20261127"]
    assert calls["timeout"] == 3600.0
    assert not (partial / "stray").exists()


def test_generate_world_250y_preset_ensured_on_stock_world_gen(
        monkeypatch, tmp_path):
    # Clean-machine quickstart: the stock world_gen.txt defines
    # SMALL REGION but not SMALL REGION 250Y. Asking generate_world
    # for 250Y must append the preset block (idempotently) instead
    # of failing loud or letting DF fall back to its default set.
    wg = _world_gen_with_preset(tmp_path, preset="SMALL REGION")
    before = wg.read_bytes()
    region = tmp_path / "data" / "save" / "region1"

    class FakeProc:
        returncode = 0
        stdout = ""
        stderr = ""

    def fake_run(cmd, **kwargs):
        assert cmd[-1] == "SMALL REGION 250Y"
        # The preset must already be defined when -gen starts.
        assert "[TITLE:SMALL REGION 250Y]" in wg.read_text(
            encoding="utf-8")
        region.mkdir(parents=True, exist_ok=True)
        (region / "world.dat").write_bytes(b"WORLD")
        return FakeProc()

    monkeypatch.setattr(embark.subprocess, "run", fake_run)
    res = embark.generate_world(tmp_path, 1, 20261128,
                                preset=embark.PRESET_250Y,
                                display=":134")
    assert res["ok"] is True and res["preset"] == "SMALL REGION 250Y"
    after = wg.read_bytes()
    assert after.startswith(before)
    assert after.count(b"[TITLE:SMALL REGION 250Y]") == 1
    # Second ensure is a no-op: never duplicates the block.
    assert embark.ensure_preset_250y(tmp_path) is False
    assert wg.read_bytes() == after


def test_generate_world_250y_malformed_world_gen_fails_loud(
        monkeypatch, tmp_path):
    # A world_gen.txt that is not a world_gen file at all must
    # raise before -gen runs, never append blindly.
    path = tmp_path / "data" / "init" / "world_gen.txt"
    path.parent.mkdir(parents=True)
    path.write_text("not a world gen file\n", encoding="utf-8")
    monkeypatch.setattr(embark.subprocess, "run",
                        lambda *a, **k: (_ for _ in ()).throw(
                            AssertionError("must not run -gen")))
    with pytest.raises(embark.EmbarkError, match="no \\[WORLD_GEN\\]"):
        embark.generate_world(tmp_path, 1, 20261128,
                              preset=embark.PRESET_250Y,
                              display=":134")


def _make_region(tmp_path, name="world.dat", extra=2):
    """A fake region dir with a world file and a few extra files."""
    region = tmp_path / "data" / "save" / "region6"
    region.mkdir(parents=True)
    (region / name).write_bytes(b"WORLD")
    for i in range(extra):
        (region / f"feature-{i}.dat").write_bytes(b"F")
    return region


def test_generate_world_reuse_accepts_world_sav(monkeypatch, tmp_path):
    # A save renames world.dat to world.sav, so reuse must accept
    # world.sav too — otherwise every post-save re-run regenerates.
    _make_region(tmp_path, name="world.sav")
    monkeypatch.setattr(embark.subprocess, "run",
                        lambda *a, **k: (_ for _ in ()).throw(
                            AssertionError("must not run -gen")))
    res = embark.generate_world(tmp_path, 6, 20261127, reuse_world=True)
    assert res["ok"] is True and res["reused"] is True
    assert res["world_file"].endswith("world.sav")


def test_backup_world_copies_whole_region_dir(tmp_path):
    _make_region(tmp_path, name="world.dat", extra=3)
    backup_root = tmp_path / "backups"
    res = embark.backup_world(tmp_path, 6, 20261128, backup_root)
    dest = backup_root / "region6-seed20261128"
    assert res["ok"] is True and res["files"] == 4
    assert res["world_file"] == "world.dat"
    assert (dest / "world.dat").read_bytes() == b"WORLD"
    assert len(list(dest.iterdir())) == 4
    assert not list(backup_root.glob(".region6-seed20261128.tmp-*"))


def test_backup_world_sav_state(tmp_path):
    # A post-save world (world.sav, no world.dat) backs up whole —
    # a world.dat-only backup would be empty after any save.
    _make_region(tmp_path, name="world.sav", extra=1)
    backup_root = tmp_path / "backups"
    res = embark.backup_world(tmp_path, 6, 20261128, backup_root)
    assert res["world_file"] == "world.sav"
    assert (backup_root / "region6-seed20261128"
            / "world.sav").is_file()


def test_backup_world_refuses_partial_and_keeps_previous(tmp_path):
    # No world file in the source: refuse, and the previous good
    # backup stays exactly as it was.
    region = _make_region(tmp_path, name="world.dat", extra=0)
    backup_root = tmp_path / "backups"
    embark.backup_world(tmp_path, 6, 20261128, backup_root)
    (region / "world.dat").unlink()
    (region / "stray.dat").write_bytes(b"X")
    import pytest
    with pytest.raises(embark.EmbarkError):
        embark.backup_world(tmp_path, 6, 20261128, backup_root)
    dest = backup_root / "region6-seed20261128"
    assert (dest / "world.dat").read_bytes() == b"WORLD"
    assert len(list(dest.iterdir())) == 1


def test_backup_world_replaces_only_after_verify(tmp_path):
    # A second backup replaces the first, and no temp dir is left
    # behind — the swap happens only after the new copy verifies.
    region = _make_region(tmp_path, name="world.dat", extra=0)
    backup_root = tmp_path / "backups"
    embark.backup_world(tmp_path, 6, 20261128, backup_root)
    (region / "world.dat").write_bytes(b"WORLD2")
    res = embark.backup_world(tmp_path, 6, 20261128, backup_root)
    dest = backup_root / "region6-seed20261128"
    assert (dest / "world.dat").read_bytes() == b"WORLD2"
    assert res["files"] == 1
    assert not list(backup_root.glob(".region6-seed20261128.tmp-*"))
    assert not list(backup_root.glob(".region6-seed20261128.old"))


def test_restore_world_restores_missing_region(tmp_path):
    region = _make_region(tmp_path, name="world.sav", extra=2)
    backup_root = tmp_path / "backups"
    embark.backup_world(tmp_path, 6, 20261128, backup_root)
    import shutil
    shutil.rmtree(region)
    assert not region.exists()
    res = embark.restore_world(tmp_path, 6, 20261128, backup_root)
    assert res["restored"] is True and res["files"] == 3
    assert res["world_file"] == "world.sav"
    assert (region / "world.sav").is_file()
    assert len(list(region.iterdir())) == 3


def test_restore_world_never_clobbers_good_world(tmp_path):
    region = _make_region(tmp_path, name="world.dat", extra=0)
    backup_root = tmp_path / "backups"
    embark.backup_world(tmp_path, 6, 20261128, backup_root)
    (region / "world.dat").write_bytes(b"KEEP-ME")
    res = embark.restore_world(tmp_path, 6, 20261128, backup_root)
    assert res["restored"] is False
    assert res["reason"] == "world already present"
    assert (region / "world.dat").read_bytes() == b"KEEP-ME"


def test_restore_world_missing_backup_returns_false(tmp_path):
    region = _make_region(tmp_path, name="world.dat", extra=0)
    import shutil
    shutil.rmtree(region)
    res = embark.restore_world(tmp_path, 6, 20261128,
                               tmp_path / "backups")
    assert res["restored"] is False
    assert res["reason"] == "no backup"
    assert not region.exists()


def test_restore_world_replaces_partial_dir(tmp_path):
    # A partial region dir (no world file) is removed, not kept
    # alongside the restored world.
    _make_region(tmp_path, name="world.sav", extra=1)
    backup_root = tmp_path / "backups"
    embark.backup_world(tmp_path, 6, 20261128, backup_root)
    region = tmp_path / "data" / "save" / "region6"
    import shutil
    shutil.rmtree(region)
    region.mkdir(parents=True)
    (region / "stray.dat").write_bytes(b"X")
    res = embark.restore_world(tmp_path, 6, 20261128, backup_root)
    assert res["restored"] is True
    assert not (region / "stray.dat").exists()
    assert (region / "world.sav").is_file()


def _nav_mocks(monkeypatch, wait_either, screen_names):
    """Mock the screen/key helpers behind navigate_to_embark_screen.

    ``wait_either`` is a list: each call pops an entry — None means
    the adopt/embark screen was reached, "raise" means it timed out.
    ``screen_names`` is the list _screen_name returns in order.
    Returns the recorded key presses and escape calls.
    """
    keys = []
    escapes = []
    monkeypatch.setattr(
        embark, "_wait_screen", lambda *a, **k: embark.SCREEN_TITLE)
    it = iter(wait_either)

    def fake_wait_either(client, wants, timeout=30.0, poll=1.0):
        nxt = next(it)
        if nxt == "raise":
            raise embark.EmbarkError("timed out")
        return nxt

    monkeypatch.setattr(embark, "_wait_either_screen", fake_wait_either)
    names = iter(screen_names)
    monkeypatch.setattr(embark, "_screen_name",
                        lambda *a, **k: next(names))
    monkeypatch.setattr(embark, "_keys_one",
                        lambda wid, display, key, delay=0.5:
                        keys.append(key))
    monkeypatch.setattr(embark, "_escape_to_title",
                        lambda *a, **k: escapes.append(1) or True)
    return keys, escapes


def test_screen_name_parses_lua_output_and_walks_parents():
    # The Lua walks up through generic `viewscreen` wrappers (the
    # load screen's top is generic; its parent is
    # viewscreen_loadgamest — live 2026-12-08) and prints the
    # first specific viewscreen_* name. Pin the parent walk in
    # the sent code and the Python-side parsing of its output.
    class FakeClient:
        def __init__(self, out):
            self.out = out
            self.code = None

        def run_lua(self, code, timeout=30.0):
            self.code = code
            return self.out

    cases = [
        ("viewscreen_titlest\n", "viewscreen_titlest"),
        ("viewscreen_loadgamest\n", "viewscreen_loadgamest"),
        ("viewscreen_choose_start_sitest\n", embark.SCREEN_EMBARK),
        ("viewscreen\n", "viewscreen"),
        ("garbage", "garbage"),
        ("", ""),
    ]
    for out, want in cases:
        fake = FakeClient(out)
        assert embark._screen_name(fake) == want
        assert "vs = vs.parent" in fake.code


def test_nav_no_saves_return_only(monkeypatch):
    # No fort saves: "Start Playing" is already selected, so a bare
    # Return reaches adopt. No Down must be pressed (Down overshoots
    # to "Create New World" — the S1 gen-1 failure, 2026-11-28).
    keys, escapes = _nav_mocks(
        monkeypatch, ["viewscreen_adopt_regionst"], [])
    res = embark.navigate_to_embark_screen(object(), "1", ":97")
    assert res == {"ok": True, "screen": embark.SCREEN_EMBARK}
    assert keys == ["Return"]
    assert escapes == []


def test_nav_with_saves_refuses_at_load_screen(monkeypatch):
    # Fort saves exist: Return lands on the load screen ("Continue
    # Playing" was selected). The guard Escapes back to the title
    # and refuses with a named reason — it never presses Down past
    # "Continue Playing" and never selects a saved fort
    # (clear-other-regions finding 3).
    keys, escapes = _nav_mocks(
        monkeypatch, ["raise"], [embark.SCREEN_LOAD])
    import pytest
    with pytest.raises(embark.EmbarkError) as exc:
        embark.navigate_to_embark_screen(object(), "1", ":97")
    assert "refusing fort-bearing" in str(exc.value)
    assert "Continue Playing" in str(exc.value)
    assert keys == ["Return"]
    assert len(escapes) == 1


def _save_dir(tmp_path, name, world_file=None):
    d = tmp_path / "data" / "save" / name
    d.mkdir(parents=True)
    if world_file:
        (d / world_file).write_bytes(b"X")
    return d


def test_nav_df_dir_fort_bearing_refuses_before_keys(monkeypatch,
                                                     tmp_path):
    # df_dir given + a world.sav anywhere (incl. current/): refuse
    # before waiting on the title or pressing a single key, naming
    # the fort save dirs.
    _save_dir(tmp_path, "region6", "world.dat")
    _save_dir(tmp_path, "gen2-region7-00332-01-15", "world.sav")
    _save_dir(tmp_path, "current", "world.sav")
    keys, escapes = _nav_mocks(monkeypatch, [], [])
    monkeypatch.setattr(
        embark, "_wait_screen",
        lambda *a, **k: (_ for _ in ()).throw(
            AssertionError("must refuse before waiting")))
    import pytest
    with pytest.raises(embark.EmbarkError) as exc:
        embark.navigate_to_embark_screen(
            object(), "1", ":97", df_dir=tmp_path)
    msg = str(exc.value)
    assert "refusing fort-bearing" in msg
    assert "gen2-region7-00332-01-15" in msg
    assert "current" in msg
    assert keys == [] and escapes == []


def test_nav_df_dir_clean_copy_navigates(monkeypatch, tmp_path):
    # Clean copy: only a pristine world.dat (+ empty current/) —
    # the guard passes and navigation proceeds as before.
    _save_dir(tmp_path, "region6", "world.dat")
    _save_dir(tmp_path, "current")
    keys, escapes = _nav_mocks(
        monkeypatch, ["viewscreen_adopt_regionst"], [])
    res = embark.navigate_to_embark_screen(
        object(), "1", ":97", df_dir=str(tmp_path))
    assert res == {"ok": True, "screen": embark.SCREEN_EMBARK}
    assert keys == ["Return"] and escapes == []


def test_nav_df_dir_no_save_dir_navigates(monkeypatch, tmp_path):
    # Fresh copy, DF has not created data/save yet: no fort saves.
    keys, _ = _nav_mocks(
        monkeypatch, ["viewscreen_adopt_regionst"], [])
    res = embark.navigate_to_embark_screen(
        object(), "1", ":97", df_dir=tmp_path)
    assert res["ok"] is True and keys == ["Return"]


def test_nav_df_dir_malformed_refuses(monkeypatch, tmp_path):
    # A guard that cannot inspect its target must not wave it
    # through: wrong type and missing dir both refuse by name.
    keys, _ = _nav_mocks(monkeypatch, [], [])
    import pytest
    for bad in (123, ["x"], "", tmp_path / "nope"):
        with pytest.raises(embark.EmbarkError) as exc:
            embark.navigate_to_embark_screen(
                object(), "1", ":97", df_dir=bad)
        assert "df_dir" in str(exc.value)
    assert keys == []


def test_nav_lost_key_retries_return(monkeypatch):
    # Return lost (still on the title): retry Return, never Down —
    # Down from "Start Playing" would overshoot to Create New World.
    keys, escapes = _nav_mocks(
        monkeypatch, ["raise", "viewscreen_adopt_regionst"],
        [embark.SCREEN_TITLE])
    res = embark.navigate_to_embark_screen(object(), "1", ":97")
    assert res == {"ok": True, "screen": embark.SCREEN_EMBARK}
    assert keys == ["Return", "Return"]
    assert len(escapes) == 1


def test_nav_gives_up_after_three_rounds(monkeypatch):
    keys, escapes = _nav_mocks(
        monkeypatch, ["raise"] * 3,
        [embark.SCREEN_TITLE] * 3)
    import pytest
    with pytest.raises(embark.EmbarkError) as exc:
        embark.navigate_to_embark_screen(object(), "1", ":97")
    assert "after 3 tries" in str(exc.value)
    assert keys == ["Return"] * 3


def test_escape_to_title_escapes_until_title(monkeypatch):
    # Escape from the load screen may land on Options first; the
    # helper Escapes until the title is confirmed (max 3).
    keys = []
    screens = iter(["viewscreen_loadgamest", "viewscreen_optionst",
                    "viewscreen_titlest"])
    monkeypatch.setattr(embark, "_screen_name",
                        lambda *a, **k: next(screens))
    monkeypatch.setattr(embark, "_keys_one",
                        lambda wid, display, key, delay=0.5:
                        keys.append(key))
    assert embark._escape_to_title(object(), "1", ":97") is True
    assert keys == ["Escape", "Escape"]


def test_escape_to_title_gives_up(monkeypatch):
    keys = []
    monkeypatch.setattr(embark, "_screen_name",
                        lambda *a, **k: "viewscreen_optionst")
    monkeypatch.setattr(embark, "_keys_one",
                        lambda wid, display, key, delay=0.5:
                        keys.append(key))
    assert embark._escape_to_title(object(), "1", ":97") is False
    assert keys == ["Escape"] * 3


def test_generate_world_sets_deblibs_ld_library_path(monkeypatch,
                                                     tmp_path):
    # -gen needs libSDL from the extracted deblibs. The path is now
    # built at launch time from the package list in
    # dfagent_harness.deblibs — never from a hand-written ldpath
    # file, which went stale and omitted libglu1-mesa + libgl1
    # (2026-12-04: a relaunch died on libGLU.so.1). Hermetic: the
    # fake deblibs tree lives in tmp_path, and the module's root
    # resolution is pointed at it — no skip, runs on CI too.
    from dfagent_harness import deblibs

    for pkg in deblibs.DEBLIB_PACKAGES:
        (tmp_path / "scratch" / "deblibs" / pkg / "usr" / "lib"
         / "x86_64-linux-gnu").mkdir(parents=True)
    monkeypatch.setattr(deblibs, "harness_root", lambda: tmp_path)
    _world_gen_with_preset(tmp_path)
    partial = tmp_path / "data" / "save" / "region6"
    calls = {}

    class FakeProc:
        returncode = 0
        stdout = ""
        stderr = ""

    def fake_run(cmd, **kwargs):
        calls["env"] = kwargs.get("env", {})
        partial.mkdir(parents=True, exist_ok=True)
        (partial / "world.dat").write_bytes(b"WORLD")
        return FakeProc()

    monkeypatch.setattr(embark.subprocess, "run", fake_run)
    monkeypatch.delenv("LD_LIBRARY_PATH", raising=False)
    res = embark.generate_world(tmp_path, 6, 20261128, display=":98")
    assert res["ok"] is True
    assert calls["env"]["DISPLAY"] == ":98"
    ld = calls["env"]["LD_LIBRARY_PATH"]
    for pkg in deblibs.DEBLIB_PACKAGES:
        assert str(tmp_path / "scratch" / "deblibs" / pkg
                   / "usr" / "lib" / "x86_64-linux-gnu") in ld
    # libglu1-mesa + libgl1 are the two the stale file omitted.
    assert "libglu1-mesa" in ld
    assert "libgl1" in ld


def test_generate_world_forces_x11_video_driver(monkeypatch, tmp_path):
    # SDL2 prefers the Wayland driver when WAYLAND_DISPLAY is set
    # and ignores DISPLAY — on a Wayland desktop the DF window
    # would open on the real screen instead of the Xvfb display
    # (found 2026-11-28). The launch env must force X11 unless
    # the caller set a driver explicitly.
    partial = tmp_path / "data" / "save" / "region6"
    calls = {}

    class FakeProc:
        returncode = 0
        stdout = ""
        stderr = ""

    def fake_run(cmd, **kwargs):
        calls["env"] = kwargs.get("env", {})
        partial.mkdir(parents=True, exist_ok=True)
        (partial / "world.dat").write_bytes(b"WORLD")
        return FakeProc()

    monkeypatch.setattr(embark.subprocess, "run", fake_run)
    monkeypatch.delenv("SDL_VIDEODRIVER", raising=False)
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-1")
    _world_gen_with_preset(tmp_path)
    res = embark.generate_world(tmp_path, 6, 20261128, display=":98")
    assert res["ok"] is True
    assert calls["env"]["DISPLAY"] == ":98"
    assert calls["env"]["SDL_VIDEODRIVER"] == "x11"


def test_generate_world_keeps_explicit_video_driver(monkeypatch,
                                                    tmp_path):
    # An explicitly set SDL_VIDEODRIVER is respected, not
    # overridden by the x11 default.
    partial = tmp_path / "data" / "save" / "region6"
    calls = {}

    class FakeProc:
        returncode = 0
        stdout = ""
        stderr = ""

    def fake_run(cmd, **kwargs):
        calls["env"] = kwargs.get("env", {})
        partial.mkdir(parents=True, exist_ok=True)
        (partial / "world.dat").write_bytes(b"WORLD")
        return FakeProc()

    monkeypatch.setattr(embark.subprocess, "run", fake_run)
    monkeypatch.setenv("SDL_VIDEODRIVER", "wayland")
    _world_gen_with_preset(tmp_path)
    res = embark.generate_world(tmp_path, 6, 20261128, display=":98")
    assert res["ok"] is True
    assert calls["env"]["DISPLAY"] == ":98"
    assert calls["env"]["SDL_VIDEODRIVER"] == "wayland"


def _embark_site_mocks(monkeypatch, matches, embark_side_effect):
    """Mock the helpers behind embark_site: fileresult, finder keys,
    scan, cursor/rect moves, and the embark itself."""
    monkeypatch.setattr(embark, "run_fileresult",
                        lambda *a, **k: 6)
    monkeypatch.setattr(embark, "_keys_one",
                        lambda *a, **k: None)
    monkeypatch.setattr(embark, "scan_matches",
                        lambda *a, **k: list(matches))
    moved = []

    def fake_move_cursor(client, wid, display, x, y, timeout=30.0):
        moved.append((x, y))
        return {"ok": True, "cursor": {"x": x, "y": y}}

    monkeypatch.setattr(embark, "move_cursor_to", fake_move_cursor)
    monkeypatch.setattr(embark, "set_rect",
                        lambda *a, **k: {"ok": True})
    calls = {"n": 0, "forbidden": []}

    def fake_embark(client, wid, display, timeout=30.0,
                    forbidden_warnings=None):
        calls["n"] += 1
        calls["forbidden"].append(set(forbidden_warnings or set()))
        effect = embark_side_effect[calls["n"] - 1]
        if isinstance(effect, Exception):
            raise effect
        return effect

    monkeypatch.setattr(embark, "embark", fake_embark)
    monkeypatch.setattr(embark.time, "sleep", lambda s: None)
    return moved, calls


def test_embark_site_retries_next_match(monkeypatch, tmp_path):
    # S2 gen1 run 10 (2026-11-28, local): matches[0] at (34,23) was
    # rejected by both the Lua feed and 'e' with no reason given.
    # embark_site must try the next match instead of dying. The
    # profile's forbidden warnings (Aquifer None) ride along into
    # embark() so a warned site is cancelled, not confirmed.
    matches = [{"x": 34, "y": 23}, {"x": 35, "y": 24},
               {"x": 36, "y": 25}]
    moved, calls = _embark_site_mocks(
        monkeypatch, matches,
        [embark.EmbarkError("rejected"),
         {"ok": True, "citizens": 7}])
    fort = embark.embark_site(None, tmp_path, "1", ":97")
    assert fort["target"] == {"x": 35, "y": 24}
    assert fort["matches"] == 6
    assert fort["scanned"] == 3
    assert moved == [(34, 23), (35, 24)]
    assert calls["n"] == 2
    assert calls["forbidden"] == [{"in_embark_aquifer"},
                                  {"in_embark_aquifer"}]


def test_embark_site_all_matches_rejected_raises(monkeypatch, tmp_path):
    # Every match rejected: the error must name how many were tried
    # and carry the last rejection, not just the first.
    matches = [{"x": 34, "y": 23}, {"x": 35, "y": 24}]
    moved, calls = _embark_site_mocks(
        monkeypatch, matches,
        [embark.EmbarkError("rejected 1"),
         embark.EmbarkError("rejected 2")])
    with pytest.raises(embark.EmbarkError) as excinfo:
        embark.embark_site(None, tmp_path, "1", ":97")
    assert "all 2 matches rejected" in str(excinfo.value)
    assert "rejected 2" in str(excinfo.value)
    assert moved == [(34, 23), (35, 24)]
    assert calls["n"] == 2


def test_generate_world_fails_loud_on_missing_preset(monkeypatch, tmp_path):
    # DF silently falls back to the default parameter set for an
    # undefined preset name (SMALL REGION 250Y screens generated
    # MEDIUM ISLAND 1050y worlds, 2026-12-05) -- generate_world must
    # refuse before -gen runs, not after a wasted gen. (250Y itself
    # is now ensured by generate_world; any other undefined preset
    # still fails loud.)
    _world_gen_with_preset(tmp_path, preset="SMALL REGION")
    monkeypatch.setattr(embark.subprocess, "run",
                        lambda *a, **k: (_ for _ in ()).throw(
                            AssertionError("must not run -gen")))
    with pytest.raises(embark.EmbarkError, match="not defined"):
        embark.generate_world(tmp_path, 6, 20261127,
                              preset="SMALL REGION 999Y")


def test_generate_world_no_display_fails_loud(monkeypatch, tmp_path):
    # No display anywhere (no arg, no DISPLAY in env) is a loud
    # refusal, not a silent :99: a gen that guessed would open
    # the game on the live fort's display.
    _world_gen_with_preset(tmp_path)
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.setattr(embark.subprocess, "run",
                        lambda *a, **k: (_ for _ in ()).throw(
                            AssertionError("must not run -gen")))
    with pytest.raises(embark.EmbarkError, match="no display"):
        embark.generate_world(tmp_path, 6, 20261127)


def test_generate_world_missing_world_gen_file_fails_loud(monkeypatch,
                                                          tmp_path):
    # No world_gen.txt at all is the same failure, before -gen.
    monkeypatch.setattr(embark.subprocess, "run",
                        lambda *a, **k: (_ for _ in ()).throw(
                            AssertionError("must not run -gen")))
    with pytest.raises(embark.EmbarkError, match="no world_gen.txt"):
        embark.generate_world(tmp_path, 6, 20261127)


def test_generate_world_reuse_skips_preset_check(monkeypatch, tmp_path):
    # The reuse path runs no generation, so a world file present for
    # the region is returned even with no world_gen.txt at all.
    world_dat = tmp_path / "data" / "save" / "region6" / "world.dat"
    world_dat.parent.mkdir(parents=True)
    world_dat.write_bytes(b"WORLD")
    monkeypatch.setattr(embark.subprocess, "run",
                        lambda *a, **k: (_ for _ in ()).throw(
                            AssertionError("must not run -gen")))
    res = embark.generate_world(tmp_path, 6, 20261127, reuse_world=True)
    assert res["ok"] is True and res["reused"] is True


# --- scripts/embark.py launch env (SDL x11 pin, 2026-12-06 root
# cause: WAYLAND_DISPLAY makes SDL2 ignore DISPLAY, DF never maps
# an X window, df_window_id() returns None) ---

def _load_embark_script():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "embark_script",
        Path(__file__).resolve().parent.parent / "scripts" / "embark.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_embark_script_launch_env_pins_x11_despite_wayland(monkeypatch):
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-1")
    monkeypatch.delenv("SDL_VIDEODRIVER", raising=False)
    env = _load_embark_script()._launch_env(":123", 5033)
    assert env["DISPLAY"] == ":123"
    assert env["SDL_VIDEODRIVER"] == "x11"


def test_embark_script_launch_env_respects_explicit_driver(monkeypatch):
    monkeypatch.setenv("SDL_VIDEODRIVER", "dummy")
    env = _load_embark_script()._launch_env(":123", 5033)
    assert env["SDL_VIDEODRIVER"] == "dummy"


def test_move_rect_to_fails_fast_when_rect_stuck(monkeypatch):
    # Live-grounded (R2-33, 2026-12-12): rect at (12,12), rect_max
    # (15,15) — the key-movement cap. m/k never moved it in 40
    # rounds; u/h and the return trip worked. The helper must call
    # that stuck (naming overlay/cap) instead of burning 40 rounds.
    state = {"ok": True, "rect_min": {"x": 12, "y": 12},
             "rect_max": {"x": 15, "y": 15}}
    sent = []
    monkeypatch.setattr(embark, "probe_embark",
                        lambda client, timeout=30.0: dict(state))
    monkeypatch.setattr(embark, "_keys_fast",
                        lambda wid, display, *keys: sent.extend(keys))
    monkeypatch.setattr(embark.time, "sleep", lambda s: None)
    with pytest.raises(embark.EmbarkError, match="rect stuck at \\(12,12\\)"):
        embark.move_rect_to(object(), "1", ":133", 12, 13)
    assert 0 < len(sent) <= embark.RECT_STALL_ROUNDS + 1
    assert set(sent) == {"m"}


def test_move_rect_to_converges_after_flaky_keys(monkeypatch):
    # Rect moves only on the third key batch (flaky registration):
    # no stall error, converges and reports the target.
    pos = {"x": 12, "y": 12}
    batches = {"n": 0}

    def fake_probe(client, timeout=30.0):
        return {"ok": True, "rect_min": dict(pos),
                "rect_max": {"x": pos["x"] + 3, "y": pos["y"] + 3}}

    def fake_keys(wid, display, *keys):
        batches["n"] += 1
        if batches["n"] >= 3:
            pos["y"] = 11

    monkeypatch.setattr(embark, "probe_embark", fake_probe)
    monkeypatch.setattr(embark, "_keys_fast", fake_keys)
    monkeypatch.setattr(embark.time, "sleep", lambda s: None)
    res = embark.move_rect_to(object(), "1", ":133", 12, 11)
    assert res["ok"] is True
    assert res["rect_min"] == {"x": 12, "y": 11}
def test_embark_script_launch_sets_rpc_port_env(monkeypatch, tmp_path):
    # Clean-machine rehearsal: a fresh DF install listens on RPC
    # 5000, so scripts/embark.py --full --port N must launch DF with
    # DFHACK_PORT=N or it waits forever on a port nothing answers.
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "embark_script",
        Path(__file__).resolve().parent.parent / "scripts" / "embark.py")
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    captured = {}

    class FakePopen:
        def __init__(self, argv, **kwargs):
            captured["argv"] = argv
            captured.update(kwargs)

    monkeypatch.setattr(script.subprocess, "Popen", FakePopen)
    monkeypatch.delenv("SDL_VIDEODRIVER", raising=False)
    script._launch_df(tmp_path, ":134", 5033)
    assert captured["argv"] == ["./dfhack"]
    assert captured["cwd"] == tmp_path
    assert captured["env"]["DISPLAY"] == ":134"
    assert captured["env"]["DFHACK_PORT"] == "5033"
    assert captured["env"]["SDL_VIDEODRIVER"] == "x11"


def _fake_gen_run(monkeypatch, tmp_path, calls):
    partial = tmp_path / "data" / "save" / "region6"

    class FakeProc:
        returncode = 0
        stdout = ""
        stderr = ""

    def fake_run(cmd, **kwargs):
        calls["env"] = kwargs.get("env", {})
        partial.mkdir(parents=True, exist_ok=True)
        (partial / "world.dat").write_bytes(b"WORLD")
        return FakeProc()

    monkeypatch.setattr(embark.subprocess, "run", fake_run)


def test_generate_world_port_sets_dfhack_port_env(monkeypatch, tmp_path):
    # The -gen DF binds an RPC port even though nobody uses it:
    # without DFHACK_PORT it binds the install's remote-server.json
    # port (5000 fresh), colliding with a live fort while the
    # caller's stack is on --port (rehearsal 2026-12-08). An
    # explicit port must also override an inherited DFHACK_PORT.
    _world_gen_with_preset(tmp_path)
    calls = {}
    _fake_gen_run(monkeypatch, tmp_path, calls)
    monkeypatch.setenv("DFHACK_PORT", "5000")
    res = embark.generate_world(tmp_path, 6, 20261128,
                                display=":98", port=5033)
    assert res["ok"] is True
    assert calls["env"]["DFHACK_PORT"] == "5033"


def test_generate_world_no_port_respects_inherited_env(monkeypatch,
                                                       tmp_path):
    _world_gen_with_preset(tmp_path)
    calls = {}
    _fake_gen_run(monkeypatch, tmp_path, calls)
    monkeypatch.setenv("DFHACK_PORT", "5017")
    res = embark.generate_world(tmp_path, 6, 20261128, display=":98")
    assert res["ok"] is True
    assert calls["env"]["DFHACK_PORT"] == "5017"


@pytest.mark.parametrize("bad_port", [0, -1, 65536, "5033", 50.5, True])
def test_generate_world_malformed_port_fails_loud(monkeypatch, tmp_path,
                                                  bad_port):
    _world_gen_with_preset(tmp_path)
    monkeypatch.setattr(embark.subprocess, "run",
                        lambda *a, **k: (_ for _ in ()).throw(
                            AssertionError("must not run -gen")))
    with pytest.raises(embark.EmbarkError, match="port must be"):
        embark.generate_world(tmp_path, 6, 20261128,
                              display=":98", port=bad_port)


def _load_embark_script():
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "embark_script",
        Path(__file__).resolve().parent.parent / "scripts" / "embark.py")
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    return script


@pytest.mark.parametrize("argv", [
    ["--port", "0"], ["--port", "65536"], ["--port", "-5"],
    ["--region", "0"], ["--region", "-1"],
    ["--gen-timeout", "0"], ["--gen-timeout", "-10"],
    ["--gen-timeout", "nan"],
])
def test_embark_script_rejects_malformed_args(tmp_path, argv):
    script = _load_embark_script()
    with pytest.raises(SystemExit) as excinfo:
        script.main(["--df-dir", str(tmp_path), "--full", *argv])
    assert excinfo.value.code == 2
