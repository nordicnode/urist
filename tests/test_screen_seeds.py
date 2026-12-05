"""Offline tests for the screen preset's durable home.

scripts/screen_seeds.py ensures the SMALL REGION 250Y preset exists
in the gen copy's world_gen.txt before generating (the preset is
missing from every stock world_gen.txt, and DF silently falls back
to MEDIUM ISLAND 1050y for an undefined preset name -- found live
2026-12-05). screen_one itself is live-verified by running it.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import screen_seeds as ss  # noqa: E402
from dfagent_harness import embark  # noqa: E402

REPO = Path(__file__).resolve().parent.parent


def _world_gen(path: Path, titles=("SMALL REGION",)) -> Path:
    """A minimal world_gen.txt with the given preset titles."""
    path.parent.mkdir(parents=True, exist_ok=True)
    blocks = "".join(
        f"[WORLD_GEN]\n\t[TITLE:{t}]\n\t[END_YEAR:1050]\n\n"
        for t in titles)
    path.write_text(blocks, encoding="utf-8")
    return path


def test_ensure_appends_block_when_missing(tmp_path):
    wg = _world_gen(tmp_path / "data" / "init" / "world_gen.txt")
    before = wg.read_bytes()
    assert ss.ensure_preset_250y(tmp_path) is True
    after = wg.read_bytes()
    assert after.startswith(before)
    assert after[len(before):] == ss.PRESET_250Y_BLOCK.encode("utf-8")
    assert after.decode("utf-8").count("[TITLE:SMALL REGION 250Y]") == 1


def test_ensure_noop_when_present(tmp_path):
    wg = _world_gen(tmp_path / "data" / "init" / "world_gen.txt")
    assert ss.ensure_preset_250y(tmp_path) is True
    once = wg.read_bytes()
    assert ss.ensure_preset_250y(tmp_path) is False
    assert wg.read_bytes() == once
    assert once.decode("utf-8").count("[TITLE:SMALL REGION 250Y]") == 1


def test_ensure_missing_file_fails_loud(tmp_path):
    with pytest.raises(embark.EmbarkError, match="no world_gen.txt"):
        ss.ensure_preset_250y(tmp_path)


def test_ensure_malformed_file_fails_loud(tmp_path):
    wg = tmp_path / "data" / "init" / "world_gen.txt"
    wg.parent.mkdir(parents=True)
    wg.write_text("this is not a world_gen file\n", encoding="utf-8")
    with pytest.raises(embark.EmbarkError, match="no \\[WORLD_GEN\\]"):
        ss.ensure_preset_250y(tmp_path)


def test_ensure_unreadable_file_fails_loud(tmp_path):
    wg = tmp_path / "data" / "init" / "world_gen.txt"
    wg.parent.mkdir(parents=True)
    wg.write_bytes(b"\xff\xfe not utf-8 \x00\x01")
    with pytest.raises(embark.EmbarkError, match="not UTF-8"):
        ss.ensure_preset_250y(tmp_path)
    # A directory where the file should be is unreadable too.
    wg.unlink()
    wg.mkdir()
    with pytest.raises(embark.EmbarkError, match="cannot read"):
        ss.ensure_preset_250y(tmp_path)


def test_ensure_adds_separator_when_no_trailing_newline(tmp_path):
    wg = tmp_path / "data" / "init" / "world_gen.txt"
    wg.parent.mkdir(parents=True)
    wg.write_bytes(b"[WORLD_GEN]\n\t[TITLE:SMALL REGION]\n\t[END_YEAR:1050]")
    assert ss.ensure_preset_250y(tmp_path) is True
    text = wg.read_text(encoding="utf-8")
    assert "\t[END_YEAR:1050]\n[WORLD_GEN]\n" in text
    assert text.count("[TITLE:SMALL REGION 250Y]") == 1


def test_preset_block_matches_stock_small_region():
    # Grounding check: the constant is the stock SMALL REGION block
    # with TITLE retitled and END_YEAR 1050 -> 250, nothing else.
    # The stock copy is a gitignored extraction, so skip where it
    # is absent (fresh clone) instead of failing the suite.
    stock = (REPO / "third_party" / "df_47_05" / "data" / "init"
             / "world_gen.txt")
    if not stock.is_file():
        pytest.skip("stock DF copy absent (gitignored extraction)")
    lines = stock.read_text(encoding="utf-8").split("\n")
    start = next(i for i, ln in enumerate(lines)
                 if ln.strip() == "[TITLE:SMALL REGION]")
    block = lines[start:start + 95]
    assert len(block) == 95
    assert block[3].strip() == "[END_YEAR:1050]"
    expected = ["[WORLD_GEN]"] + [
        ln.replace("[TITLE:SMALL REGION]", "[TITLE:SMALL REGION 250Y]")
          .replace("[END_YEAR:1050]", "[END_YEAR:250]")
        for ln in block] + [""]
    assert ss.PRESET_250Y_BLOCK == "\n".join(expected) + "\n"
