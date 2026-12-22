"""Comparison on synthetic field points through the loader, and the run helpers (no network)."""

import json
from datetime import UTC, datetime
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
import shapely

from highland import field as F
from highland import field_run as R
from highland.io import load_field_points

X0, Y0 = 490000.0, 752000.0  # inside the Sri Lanka box and the synthetic AOI below
AOI = gpd.GeoDataFrame(
    geometry=[shapely.box(X0 - 100, Y0 - 3000, X0 + 3000, Y0 + 100)], crs=32644
).to_crs(4326)
# id, stratum, weak, label year; every unit is a 3 x 3 cell (90 m) square, 200 m apart
UNITS = [
    ("2020-r001c001", "S1", False, 2020),
    ("2019-r009c110", "S1", True, 2019),
    ("2022-r002c002", "S1", False, 2022),
    ("2024-r003c003", "S2", False, 2024),
    ("ctl-r004c004", "S3a", False, None),
    ("ctl-r005c005", "S3b", False, None),
    ("ctl-r006c006", "S3b", False, None),
]
FRAME = {"S1": 3, "S2": 135, "S3a": 100, "S3b": 900}


def _design() -> tuple[pd.DataFrame, gpd.GeoDataFrame]:
    geoms, rows = [], []
    for i, (uid, stratum, weak, year) in enumerate(UNITS):
        x = X0 + 200 * i
        geoms.append(shapely.box(x, Y0 - 90, x + 90, Y0))
        rows.append((uid, stratum, weak, year, x + 45, Y0 - 45))
    targets = pd.DataFrame(rows, columns=["target_id", "stratum", "weak", "year", "x", "y"])
    targets["year"] = targets.year.astype("Int16")
    units = gpd.GeoDataFrame({"unit_id": targets.target_id}, geometry=geoms, crs=32644)
    return targets, units


def _feature(pid: str, unit: int, dx: float = 0.0, **over: object) -> dict:
    x, y = X0 + 200 * unit + 45 + dx, Y0 - 45
    p = gpd.GeoSeries([shapely.Point(x, y)], crs=32644).to_crs(4326).iloc[0]
    props = {
        "point_id": pid,
        "observed_at": f"2027-01-10T10:{len(pid) % 60:02d}:00+05:30",
        "observer": "AB",
        "class": "pine",
        "opened": "no",
        "canopy_open_pct": None,
        "openness_method": "not_measured",
        "gps_accuracy_m": 5.0,
        "position_source": "internal",
    } | over
    return {
        "type": "Feature",
        "properties": props,
        "geometry": {"type": "Point", "coordinates": [p.x, p.y]},
    }


def _load(tmp_path: Path, features: list[dict], private: list[dict] | None = None):
    files = []
    for folder, name, feats in ((tmp_path, "pub", features), (tmp_path / "private", "p", private)):
        if not feats:
            continue
        folder.mkdir(exist_ok=True)
        f = folder / f"{name}.geojson"
        f.write_text(json.dumps({"type": "FeatureCollection", "features": feats}))
        files.append(f)
    return load_field_points(files, aoi=AOI, now=datetime(2027, 2, 1, tzinfo=UTC))


def _yes(removal: str, **over: object) -> dict:
    return {"opened": "yes", "removal_type": removal} | over


def test_known_confusion_counts_and_estimates(tmp_path: Path) -> None:
    targets, units = _design()
    pts = _load(
        tmp_path,
        [
            _feature("a", 0, **_yes("clearfell", opened_years_ago=7)),
            _feature("b", 1, opened="unsure"),
            _feature("c", 2, **_yes("partial")),
            _feature("d", 4, **_yes("burnt", opened_years_ago=30)),  # before 2005
            _feature("e", 5),
            _feature("f", 6, **_yes("unknown")),
        ],
    )
    m = F.match_points(pts, targets, units)
    v = F.unit_verdicts(m, pts, targets, 2005)
    assert list(v.verdict) == [
        "confirmed",
        "unsure",
        "partial",
        "not_visited",
        "outside_period",
        "not_opened",
        "opened_other",
    ]
    t = F.confusion_table(v)
    assert t.loc["kept_non_weak", ["confirmed", "partial"]].tolist() == [1, 1]
    assert t.loc["kept_weak", "unsure"] == 1
    assert t.loc["below_floor", "not_visited_not_attempted"] == 1
    assert t.loc["buffer_control", "outside_period"] == 1
    assert t.loc["interior_control", ["not_opened", "opened_other"]].tolist() == [1, 1]
    assert t.total.sum() == len(UNITS)
    two = F.two_by_two(v, ["S1"])
    assert two.iloc[0].tolist() == [1, 1, 1] and two.iloc[1].tolist() == [0, 1, 0]
    est = F.stratum_estimates(v, FRAME)
    assert est.loc["S1", ["n_eval", "confirmed"]].tolist() == [2, 1]
    assert est.loc["S1", "share"] == 0.5
    assert est.loc["S2", "nonresponse"] == 1


def test_wilson_and_zone_omission() -> None:
    lo, hi = F.wilson(0, 25)
    assert lo == 0 and hi == pytest.approx(0.1332, abs=1e-4)
    est = pd.DataFrame(
        {
            "N": [100, 900],
            "n_eval": [10, 10],
            "share": [0.5, 0.0],
            "ci_lo": [0.2, 0.0],
            "ci_hi": [0.8, 0.3],
        },
        index=["S3a", "S3b"],
    )
    z = F.zone_omission(est)
    assert z["share"] == pytest.approx(0.05)
    assert z["se"] == pytest.approx(0.1 * np.sqrt(0.25 / 9))
    assert z["bound_hi"] == pytest.approx(0.35)


def test_gps_rule_at_its_boundaries(tmp_path: Path) -> None:
    targets, units = _design()
    pts = _load(
        tmp_path,
        [
            _feature("edge-ok", 0, dx=40.0),  # 5 m from the edge, accuracy 5 m
            _feature("edge-bad", 1, dx=40.5),
            _feature("hand", 2, gps_accuracy_m=None),
            _feature("hand2", 3, position_source="manual"),
            _feature("out", 4, dx=60.0),
        ],
    )
    m = F.match_points(pts, targets, units).set_index("point_id")
    assert list(m.status) == ["usable", "margin", "manual", "manual", "outside"]
    floored = F.match_points(pts, targets, units, drms_m=6.99).set_index("point_id")
    assert floored.loc["edge-ok", "status"] == "margin"
    v = F.unit_verdicts(m.reset_index(), pts, targets, 2005)
    assert v.verdict.eq("not_opened").sum() == 1
    assert v.set_index("target_id").loc["2022-r002c002", "reason"] == "no_usable_point"
    w = F.unit_verdicts(m.reset_index(), pts, targets, 2005, include_manual=True)
    assert w.verdict.eq("not_opened").sum() == 3


def test_nearest_point_decides_and_ids_are_checked(tmp_path: Path) -> None:
    targets, units = _design()
    pts = _load(
        tmp_path,
        [
            _feature("far", 0, dx=20.0, **_yes("clearfell")),
            _feature("near", 0, dx=2.0, target_id="2022-r002c002"),
            _feature("odd", 1, patch_id="P-99"),
        ],
    )
    m = F.match_points(pts, targets, units).set_index("point_id")
    assert bool(m.loc["near", "id_mismatch"]) and not bool(m.loc["odd", "declared_known"])
    v = F.unit_verdicts(m.reset_index(), pts, targets, 2005).set_index("target_id")
    assert v.loc["2020-r001c001", ["verdict", "point_id", "other_points"]].tolist() == [
        "not_opened",
        "near",
        "far",
    ]
    visits = pd.DataFrame({"target_id": ["2024-r003c003"], "visit_status": ["unsafe"]})
    v = F.unit_verdicts(m.reset_index(), pts, targets, 2005, visits).set_index("target_id")
    assert v.loc["2024-r003c003", "reason"] == "unsafe"


def test_year_agreement(tmp_path: Path) -> None:
    targets, units = _design()
    pts = _load(
        tmp_path,
        [
            _feature("a", 0, **_yes("clearfell", opened_years_ago=8)),  # 2019, label 2020: strict
            _feature("b", 1, **_yes("clearfell", opened_years_ago=7)),  # 2020, label 2019: lenient
            _feature("c", 2, **_yes("clearfell", opened_years_ago=1)),  # 2026, label 2022: neither
        ],
    )
    v = F.unit_verdicts(F.match_points(pts, targets, units), pts, targets, 2005)
    y = F.year_agreement(v)
    assert y["diff"].tolist() == [-1, 1, 4]
    assert y.strict.tolist() == [True, False, False]
    assert y.lenient.tolist() == [True, True, False]


def test_clock_flags_at_30_minutes(tmp_path: Path) -> None:
    pts = _load(
        tmp_path,
        [
            _feature("a", 0, gps_time_utc="2027-01-10T05:01:00Z"),  # observed 04:31Z
            _feature("bb", 1, gps_time_utc="2027-01-10T05:01:00Z"),  # observed 04:32Z
            _feature("ccc", 2),
        ],
    )
    assert F.clock_check(pts).point_id.tolist() == ["a"]


def test_report_has_no_coordinates_of_private_points(tmp_path: Path) -> None:
    targets, units = _design()
    pts = _load(
        tmp_path,
        [_feature("pub", 0)],
        private=[_feature("secret", 1, **_yes("clearfell"), notes="house of X")],
    )
    text, table = F.compare_report(pts, targets, units, [], FRAME, 2005)
    assert "1 on private land" in text and "house of X" not in text
    for geom in pts[pts.private].geometry:
        for value in (geom.x, geom.y):
            assert f"{value:.4f}" not in text
    assert table.total.sum() == len(UNITS)
    assert "not estimable" in text and "nan" not in text
    assert "| reported accuracy | 1/2 |" in text


def test_query_bbox_contains_aoi() -> None:
    w, s, e, n = R.query_bbox(AOI)
    b = AOI.total_bounds
    assert w < b[0] and s < b[1] and e > b[2] and n > b[3]


def test_compare_without_field_files_is_polite(tmp_path: Path) -> None:
    (tmp_path / "data" / "field" / "design").mkdir(parents=True)
    assert R.compare_stage(tmp_path / "out", tmp_path) == {"status": "no_field_files"}
