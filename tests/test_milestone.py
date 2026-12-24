"""M1.11 write-up: number markers and the blinding check (synthetic text, no network)."""

from pathlib import Path

import pytest

from highland import milestone as M

QUOTE = "kept **22 patches** in all"
NUMBERS = {
    "a.kept": {"text": "22", "source": {"adr": "0001", "quote": QUOTE}},
    "a.ha": {"text": "1.17", "source": {"file": "f.json", "field": "x"}},
}


@pytest.fixture
def decisions(tmp_path: Path) -> Path:
    (tmp_path / "0001-x.md").write_text("# 0001\n\nWe kept **22\npatches** in all.\n")
    return tmp_path


def test_markers_that_match(decisions: Path) -> None:
    md = "Kept 22<!--n:a.kept--> patches of 1.17<!--n:a.ha--> ha or more."
    assert M.check_document(md, NUMBERS, decisions) == []


@pytest.mark.parametrize("printed", ["23", "122", "1,22", "2"])
def test_marker_with_wrong_text(decisions: Path, printed: str) -> None:
    problems = M.check_document(f"{printed}<!--n:a.kept-->", NUMBERS, decisions)
    assert len(problems) == 1 and problems[0].startswith("a.kept: page prints")


def test_unknown_key_and_missing_quote(decisions: Path) -> None:
    assert M.check_document("5<!--n:a.none-->", NUMBERS, decisions) == ["a.none: unknown key"]
    bad = {"a.kept": {"text": "22", "source": {"adr": "0001", "quote": "kept 22 stands"}}}
    assert M.check_document("", bad, decisions) == ["a.kept: quote not found in ADR 0001"]
    bad["a.kept"]["source"]["adr"] = "0002"
    assert M.check_document("", bad, decisions) == ["a.kept: quote not found in ADR 0002"]
    wrong = {"a.kept": {"text": "21", "source": {"adr": "0001", "quote": QUOTE}}}
    assert M.check_document("", wrong, decisions) == ["a.kept: '21' is not in its quote"]


@pytest.mark.parametrize(
    "text",
    [
        "go to U07 first",
        "patch 2031-r001c002 is weak",
        "control ctl-r001c002",
        "cell r001c002",
        "at 80.9021 E",
        "at 6.7676, then north",
        "at 6.76 ° N",
        "easting 489185",
        "northing 758 064",
    ],
)
def test_blinding_catches_ids_and_coordinates(text: str) -> None:
    assert M.blinding_problems(text)


def test_blinding_leaves_ordinary_numbers() -> None:
    text = (
        "110,889 cells, 78,028 in the mask, 74,520 controls, NDVI 0.6629, 104.76 ha, Landsat "
        "5, 7, 8 and 9, ADRs 0024 and 0038, 10.5066/P9IAXOVV, 100 km², about 1,700 ha."
    )
    assert M.blinding_problems(text) == []


def test_unmarked_numbers() -> None:
    md = (
        "3D view of 22<!--n:a.kept--> patches, 5 more (ADRs 0024, 0025 and 0028; Landsat 5, 7 "
        "and 8; [x](docs/0001.md), `python 3`).\n## Credits\n2014-2018"
    )
    assert M.unmarked_numbers(md) == ["5"]


def test_compare_numbers() -> None:
    old = {"a": {"text": "1", "source": {}, "sha256": "x"}}
    assert M.compare_numbers(old, old) == ([], [])
    problems, notes = M.compare_numbers(old, {"a": old["a"] | {"sha256": "y"}})
    assert problems == [] and len(notes) == 1
    problems, _ = M.compare_numbers(old, {"a": old["a"] | {"text": "2"}, "b": old["a"]})
    assert problems == ["a: numbers.json '1', now '2'", "b: not in numbers.json"]
