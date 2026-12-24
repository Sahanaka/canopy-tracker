"""M1.11 write-up: number markers and the blinding check (synthetic text, no network)."""

import json
import re
from pathlib import Path

import pytest

from highland import field as F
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
        "northing 762,500",
        "unit u7",
        "unit U 12",
        "unit u-07",
        "U07_note",
        "2031-R001C002",
        "CTL-R001C002",
        "6°48'12\" north",
        "6.76N",
        "N 6.76",
        "latitude 6.80",
        "latitude 6.858",
    ],
)
def test_blinding_catches_ids_and_coordinates(text: str) -> None:
    assert M.blinding_problems(text)


def test_blinding_leaves_ordinary_numbers() -> None:
    text = (
        "110,889 cells, 78,028 in the mask, 74,520 controls, NDVI 0.6629, 104.76 ha, Landsat "
        "5, 7, 8 and 9, ADRs 0024 and 0038, 10.5066/P9IAXOVV, 100 km², about 1,700 ha, "
        "0.60 NBR, 8.7 times, 9.13 m, 6.99 m, 16 of 22."
    )
    assert M.blinding_problems(text) == []


def test_unmarked_numbers() -> None:
    md = (
        "3D view of 22<!--n:a.kept--> patches, 5 more (ADRs 0024, 0025 and 0028; Landsat 5, 7 "
        "and 8; [x](docs/0001.md), `python 3`).\n1. step\n## Credits\n2014-2018"
    )
    assert M.unmarked_numbers(md) == ["5"]


def test_compare_numbers() -> None:
    old = {"a": {"text": "1", "source": {}, "sha256": "x"}}
    assert M.compare_numbers(old, old) == ([], [])
    problems, notes = M.compare_numbers(old, {"a": old["a"] | {"sha256": "y"}})
    assert problems == [] and len(notes) == 1
    problems, _ = M.compare_numbers(old, {"a": old["a"] | {"text": "2"}, "b": old["a"]})
    assert problems == ["a: numbers.json '1', now '2'", "b: not in numbers.json"]


ROOT = M.ROOT
PAGE = (ROOT / M.DOCUMENT).read_text(encoding="utf-8")
RAW = (ROOT / M.NUMBERS).read_text(encoding="utf-8")
RESULTS = ROOT / M.FIGURE_DIR / "field_results.json"


def test_committed_page_matches_numbers_and_adrs() -> None:
    numbers = json.loads(RAW)
    assert M.check_document(PAGE, numbers) == []
    assert M.unmarked_numbers(PAGE) == []
    assert set(M.MARKER.findall(PAGE)) == set(numbers)


def test_draft_is_blind_and_reports_no_field_result() -> None:
    if RESULTS.exists():
        pytest.skip("field results are committed (Stage B)")
    assert M.blinding_problems(PAGE) == []
    assert M.blinding_problems(RAW) == []
    adr = M.adr_path(ROOT / M.DECISIONS, "0039")
    assert M.blinding_problems(adr.read_text(encoding="utf-8")) == []
    assert "**Draft: not yet checked in the field.**" in PAGE
    section = PAGE.split("## Agreement with field points")[1].split("\n## ")[0]
    plain = " ".join(M.MARKER.sub("", section).split())
    assert (
        "Not available yet. No field visit has been made, so this page gives no accuracy figure."
        in plain
    )
    assert "tested on synthetic points only" in plain
    percents = re.findall(r"([\d.]+) ?(?:%|per ?cent)", plain)
    assert set(percents) == {"95"}  # the level of the limits, not a result
    for banned in ("overall accuracy", "omission", "producer"):
        assert banned not in PAGE.lower()


def test_quoted_notices_equal_the_viewer_manifest() -> None:
    about = json.loads((ROOT / "viewer/data/manifest.json").read_text(encoding="utf-8"))["about"]
    for notice in about[:3]:
        assert f"- {notice}\n" in PAGE


def test_figures_are_within_the_size_limits() -> None:
    sizes = [p.stat().st_size for p in (ROOT / M.FIGURE_DIR).glob("*.png")]
    assert len(sizes) == 2
    assert max(sizes) <= M.FIGURE_MAX_BYTES and sum(sizes) <= M.FIGURES_MAX_BYTES


@pytest.mark.parametrize("name", [M.DOCUMENT.as_posix(), "README.md", "viewer/README.md"])
def test_relative_links_resolve(name: str) -> None:
    page = ROOT / name
    links = re.findall(r"\]\(([^)#]+)(?:#[^)]*)?\)", page.read_text(encoding="utf-8"))
    local = [link for link in links if "://" not in link]
    assert [link for link in local if not (page.parent / link).exists()] == []


def test_committed_numbers_match_the_outputs() -> None:
    needed = ["outputs/M1.6/run_summary.json", "outputs/M1.7/run_summary.json"]
    if not all((ROOT / n).exists() for n in needed):
        pytest.skip("outputs/ absent")
    problems, _ = M.compare_numbers(json.loads(RAW), M.collect_numbers(ROOT))
    assert problems == []


def test_value_must_round_to_the_printed_text() -> None:
    entry = {"text": "1,700", "value": 1700, "source": {"file": "f", "field": "x"}}
    assert M.check_document("", {"a": entry}) == []
    assert M.check_document("", {"a": entry | {"value": 1800}}) == [
        "a: value 1800 is not printed '1,700'"
    ]


def test_design_numbers_are_recomputed_without_outputs() -> None:
    committed = json.loads(RAW)
    fresh = M.design_numbers(ROOT)
    assert M.compare_numbers({k: committed[k] for k in fresh}, fresh)[0] == []


def test_adr_stop_equals_the_code_constant() -> None:
    assert M.ADR_NUMBERS["visit.units"][1] == str(F.PLANNED_STOP)


def test_check_reports_a_gone_quote_and_an_unmarked_number(tmp_path: Path) -> None:
    for name in (M.DOCUMENT, M.NUMBERS, Path(M.DESIGN)):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_bytes((ROOT / name).read_bytes())
    (tmp_path / M.DECISIONS).mkdir(parents=True)
    for adr in (ROOT / M.DECISIONS).glob("*.md"):
        (tmp_path / M.DECISIONS / adr.name).write_bytes(adr.read_bytes())
    assert M.check(tmp_path)[0] == []
    adr = M.adr_path(tmp_path / M.DECISIONS, "0028")
    adr.write_text(adr.read_text(encoding="utf-8").replace("13 cells (1.17 ha)", "13 cells"))
    page = tmp_path / M.DOCUMENT
    page.write_text(page.read_text(encoding="utf-8").replace("## What works", "## What 77 works"))
    problems = M.check(tmp_path)[0]
    assert "floor.ha: quote not found in ADR 0028" in problems
    assert "unmarked number: 77" in problems
