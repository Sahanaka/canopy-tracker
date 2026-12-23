"""Unit tests for the GeoPackage input and the phone dry run of highland.io (synthetic, offline)."""

from datetime import UTC, datetime
from pathlib import Path

import geopandas as gpd
import pytest
from shapely.geometry import Point

from highland import field
from highland import io as hio
from highland.io import FieldDataError, gate_report, load_field_points, main

AOI_FIX = Path(__file__).parent / "fixtures" / "aoi" / "valid.geojson"
NOW = datetime(2026, 11, 1, tzinfo=UTC)
INSIDE = (80.91, 6.83)
ELSEWHERE = (2.35, 48.86)  # far outside the AOI and Sri Lanka
DOC = Path(__file__).parents[1] / "docs" / "field" / "dry_run.md"


@pytest.fixture(scope="module")
def aoi() -> gpd.GeoDataFrame:
    return gpd.read_file(AOI_FIX)


def point(i: int, at: tuple[float, float] = INSIDE, **over) -> dict:
    """One synthetic observation, as the QField form would store it."""
    return {
        "point_id": f"dry-{i}",
        "observed_at": f"2026-05-01T10:1{i}:00+05:30",
        "observer": "tt",
        "class": "pine",
        "opened": "no",
        "openness_method": "visual",
        "canopy_open_pct": 40,
        "gps_accuracy_m": 4.5,
        "gps_time_utc": f"2026-05-01T04:4{i}:00.000Z",
        "position_source": "internal",
        "geometry": Point(at[0] + 0.001 * i, at[1]),
    } | over


def layer(rows: list[dict]) -> gpd.GeoDataFrame:
    out = field.empty_observations()
    if not rows:
        return out
    data = {c: [r.get(c) for r in rows] for c in field.OBSERVATION_SCHEMA}
    frame = gpd.GeoDataFrame(data, geometry=[r["geometry"] for r in rows], crs="EPSG:4326")
    return frame.astype({c: t for c, t in field.OBSERVATION_SCHEMA.items() if t != "object"})


def gpkg(folder: Path, public: list[dict], private: list[dict] | None = None) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "highland_field.gpkg"
    for name, rows in (("observations", public), ("observations_private", private or [])):
        layer(rows).to_file(
            path, layer=name, driver="GPKG", geometry_type="Point", engine="pyogrio"
        )
    return path


def test_gpkg_layers_and_private_flag(tmp_path: Path, aoi: gpd.GeoDataFrame) -> None:
    f = gpkg(tmp_path, [point(0, opened_years_ago=None)], [point(1, opened="yes")])
    pts = load_field_points(f, aoi=aoi, now=NOW).set_index("point_id")
    assert not pts.loc["dry-0", "private"]
    assert pts.loc["dry-1", "private"]
    assert set(pts["source_file"]) == {"highland_field.gpkg"}
    assert pts.loc["dry-0", "canopy_open_pct"] == 40
    assert pts.loc["dry-0", "observed_at"].isoformat() == "2026-05-01T04:40:00+00:00"


def test_gpkg_in_private_folder_is_all_private(tmp_path: Path, aoi: gpd.GeoDataFrame) -> None:
    f = gpkg(tmp_path / "private", [point(0)])
    assert load_field_points(f, aoi=aoi, now=NOW)["private"].all()


def test_gpkg_empty_layers(tmp_path: Path, aoi: gpd.GeoDataFrame) -> None:
    assert len(load_field_points(gpkg(tmp_path, []), aoi=aoi, now=NOW)) == 0


def test_gpkg_keeps_the_rules(tmp_path: Path, aoi: gpd.GeoDataFrame) -> None:
    f = gpkg(tmp_path, [point(0, canopy_open_pct=120)], [point(1, observed_at="2026-05-01T10:00")])
    with pytest.raises(FieldDataError) as ei:
        load_field_points(f, aoi=aoi, now=NOW)
    text = "\n".join(ei.value.problems)
    assert "[observations], dry-0: 'canopy_open_pct' value 120" in text
    assert "[observations_private], dry-1: 'observed_at'" in text


def test_gpkg_missing_layer_is_a_problem(tmp_path: Path, aoi: gpd.GeoDataFrame) -> None:
    path = tmp_path / "one.gpkg"
    layer([point(0)]).to_file(path, layer="observations", driver="GPKG", engine="pyogrio")
    with pytest.raises(FieldDataError, match="no layer 'observations_private'"):
        load_field_points(path, aoi=aoi, now=NOW)


def test_position_checked_unless_switched_off(tmp_path: Path, aoi: gpd.GeoDataFrame) -> None:
    f = gpkg(tmp_path, [point(0, ELSEWHERE)])
    with pytest.raises(FieldDataError, match="outside the AOI polygon"):
        load_field_points(f, aoi=aoi, now=NOW)
    assert len(load_field_points(f, now=NOW, check_position=False)) == 1


def test_no_position_check_keeps_degree_check(tmp_path: Path) -> None:
    f = gpkg(tmp_path, [point(0, (500000.0, 750000.0))])
    with pytest.raises(FieldDataError, match="not degrees"):
        load_field_points(f, now=NOW, check_position=False)


def test_cli_normal_mode_rejects_gpkg_outside_aoi(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main([str(gpkg(tmp_path, [point(0, ELSEWHERE)]))]) == 1
    assert "outside" in capsys.readouterr().out


def results(path: Path, photo_root: Path | None = None) -> dict[int, hio.GateResult]:
    return {r.item: r for r in gate_report(path, photo_root)[0]}


def test_gate_all_pass(tmp_path: Path) -> None:
    (tmp_path / "photos").mkdir()
    (tmp_path / "photos" / "a.jpg").write_bytes(b"x")
    f = gpkg(tmp_path, [point(0, photo_1="photos/a.jpg")], [point(1)])
    got = results(f, tmp_path)
    assert [got[i].status for i in (3, 4, 5)] == ["PASS", "PASS", "PASS"]


@pytest.mark.parametrize(
    "over",
    [
        {"gps_accuracy_m": None},
        {"gps_time_utc": None},
        {"gps_time_utc": "2026-05-01 04:40:00"},
    ],
)
def test_gate_item3_fail(over: dict, tmp_path: Path) -> None:
    got = results(gpkg(tmp_path, [point(0, **over), point(1)]))
    assert got[3].status == "FAIL"
    assert any("dry-0" in line for line in got[3].details)
    assert not any("dry-1" in line for line in got[3].details)


def test_gate_item3_hand_placed_is_not_tested(tmp_path: Path) -> None:
    f = gpkg(
        tmp_path,
        [point(0, position_source="manual", gps_accuracy_m=None, gps_time_utc=None)],
    )
    got = results(f)
    assert got[3].status == "NOT TESTED"
    assert "1 hand-placed" in got[3].details[0]


@pytest.mark.parametrize(
    "value",
    [None, "2026-05-01T10:10:00", "2026-05-01 10:10:00+05:30", "2026-05-01T04:40:00Z"],
)
def test_gate_item4_fail(value: str | None, tmp_path: Path) -> None:
    assert results(gpkg(tmp_path, [point(0, observed_at=value)]))[4].status == "FAIL"


@pytest.mark.parametrize(
    "value",
    ["DCIM/a.jpg", "a.jpg", "photos/sub/a.jpg", "/x/photos/a.jpg", "photos/a.png"],
)
def test_gate_item5_fail_path(value: str, tmp_path: Path) -> None:
    assert results(gpkg(tmp_path, [point(0, photo_1=value)]))[5].status == "FAIL"


def test_gate_item5_missing_file(tmp_path: Path) -> None:
    f = gpkg(tmp_path, [point(0, photo_2="photos/gone.jpg")])
    assert results(f)[5].status == "PASS"
    assert "not checked" in results(f)[5].details[0]
    got = results(f, tmp_path)[5]
    assert got.status == "FAIL"
    assert "not found" in got.details[0]


def test_gate_not_tested(tmp_path: Path) -> None:
    got = results(gpkg(tmp_path / "a", [point(0)]))
    assert got[5].status == "NOT TESTED"
    empty = results(gpkg(tmp_path / "b", []))
    assert [empty[i].status for i in (3, 4, 5)] == ["NOT TESTED"] * 3


def test_cli_dry_run_ok(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    f = gpkg(tmp_path, [point(0, ELSEWHERE)], [point(1, ELSEWHERE)])
    assert main(["--dry-run", str(f)]) == 0
    out = capsys.readouterr().out
    assert "SKIPPED" in out
    assert "observations_private]: 1" in out
    assert "1. CHECK ON THE PHONE" in out and "2. CHECK ON THE PHONE" in out
    assert "3. PASS" in out and "4. PASS" in out and "5. NOT TESTED" in out
    assert "2 valid point(s)" in out


def test_cli_dry_run_reports_despite_invalid_points(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    f = gpkg(tmp_path, [point(0, ELSEWHERE, gps_time_utc="2026-05-01 04:40:00")])
    assert main(["--dry-run", str(f)]) == 1
    out = capsys.readouterr().out
    assert "3. FAIL" in out and "4. PASS" in out
    assert "'gps_time_utc' value" in out


def test_cli_dry_run_no_points_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--dry-run", str(gpkg(tmp_path, []))]) == 1
    assert "no points recorded" in capsys.readouterr().out


@pytest.mark.parametrize("how", ["file", "folder", "symlink", "photo_root", "no_path"])
def test_cli_dry_run_refuses_field_dir(
    how: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    field_dir = tmp_path / "data" / "field"
    monkeypatch.setattr(hio, "default_field_dir", lambda: field_dir)
    inside = gpkg(field_dir / "private", [point(0)])
    outside = gpkg(tmp_path / "phone", [point(0)])
    link = tmp_path / "link.gpkg"
    link.symlink_to(inside)
    args = {
        "file": [str(inside)],
        "folder": [str(field_dir)],
        "symlink": [str(link)],
        "photo_root": [str(outside), "--photo-root", str(field_dir)],
        "no_path": [],
    }[how]
    assert main(["--dry-run", *args]) == 1
    out = capsys.readouterr().out
    assert "ERROR" in out
    assert "DRY RUN:" not in out


def test_procedure_holds_the_phone_checks_and_codes() -> None:
    text = " ".join(DOC.read_text().split())
    for _, check in hio.GATE_PHONE_CHECKS:
        assert check in text
    for codes in field.VALUE_MAPS.values():
        assert ", ".join(f"`{c}`" for c in codes) in text
