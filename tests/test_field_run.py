"""Comparison on synthetic field points through the loader, and the run helpers (no network)."""

import hashlib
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
        rows.append((uid, stratum, weak, year, x + 45, Y0 - 45, 45.0, i + 1))
    names = ["target_id", "stratum", "weak", "year", "x", "y", "edge_margin_m", "visit_order"]
    targets = pd.DataFrame(rows, columns=names)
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
        "inside_outline": "yes",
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
    v = F.unit_verdicts(m, pts, targets, 2005, 2026)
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


def test_wilson_and_zone_share() -> None:
    lo, hi = F.wilson(0, 25)
    assert lo == 0 and hi == pytest.approx(0.1332, abs=1e-4)
    est = pd.DataFrame(
        {
            "N": [100, 900],
            "n_eval": [10, 10],
            "share": [0.5, 0.0],
            "ci_lo": [0.2, 0.0],
            "ci_hi": [0.8, 0.3],
            "bound_none": [0.4, 0.0],
            "bound_all": [0.6, 0.1],
        },
        index=["S3a", "S3b"],
    )
    z = F.zone_opened(est)
    assert z["share"] == pytest.approx(0.05)
    assert z["se"] == pytest.approx(0.1 * np.sqrt(0.25 / 9))
    assert z["hi"] == pytest.approx(0.35) and z["bound_all"] == pytest.approx(0.15)


def test_zone_precision_figure() -> None:
    p = F.zone_precision({"S3a": 1909, "S3b": 74520}, {"S3a": 25, "S3b": 25}, 104.8)
    assert p["upper_ha_if_none_opened"] == pytest.approx(916.1, abs=0.1)
    assert p["ratio"] == pytest.approx(8.74, abs=0.01)


def test_target_rule_at_its_boundaries(tmp_path: Path) -> None:
    targets, units = _design()
    targets["edge_margin_m"] = 15.0
    pts = _load(
        tmp_path,
        [
            _feature("at-margin", 0, dx=15.0),
            _feature("too-far", 1, dx=16.0),
            _feature("no-tick", 2, inside_outline="no"),
            _feature("blank", 3, inside_outline=None),
            _feature("hand", 4, gps_accuracy_m=None),
            _feature("hand2", 5, position_source="manual"),
            _feature("out", 6, dx=60.0),
            _feature("coarse", 6, dx=1.0, gps_accuracy_m=60.0),
        ],
    )
    m = F.match_points(pts, targets, units).set_index("point_id")
    assert m.status.to_dict() == {
        "at-margin": "usable",
        "too-far": "far",
        "no-tick": "not_ticked",
        "blank": "not_ticked",
        "hand": "manual",
        "hand2": "manual",
        "out": "outside",
        "coarse": "usable",  # the accuracy margin is only a sensitivity rule
    }
    rej = F.rejections(m.reset_index(), pts, targets, 2005, 2026)
    assert rej.points.sum() == 5 and set(rej.would_be) == {"not_opened"}
    acc = F.match_points(pts, targets, units, rule="accuracy").set_index("point_id")
    assert acc.loc["coarse", "status"] == "margin"
    assert acc.loc["no-tick", "status"] == "usable"
    edge = _load(tmp_path, [_feature("e1", 0, dx=40.0), _feature("e2", 1, dx=40.5)])
    old = F.match_points(edge, targets, units, rule="accuracy")
    assert list(old.status) == ["usable", "margin"]
    floored = F.match_points(edge, targets, units, rule="accuracy", drms_m=6.99)
    assert list(floored.status) == ["margin", "margin"]
    v = F.unit_verdicts(m.reset_index(), pts, targets, 2005, 2026)
    assert v.verdict.eq("not_opened").sum() == 2
    assert v.set_index("target_id").loc["2022-r002c002", "reason"] == "no_usable_point"
    w = F.unit_verdicts(m.reset_index(), pts, targets, 2005, 2026, include_manual=True)
    assert w.verdict.eq("not_opened").sum() == 4


@pytest.mark.parametrize(
    ("field_year", "slack", "verdict"),
    [
        (2003, 1, "outside_period"),
        (2004, 1, "confirmed"),
        (2003, 2, "confirmed"),
        (2026, 1, "confirmed"),
        (2027, 1, "after_period"),
    ],
)
def test_period_bounds(tmp_path: Path, field_year: int, slack: int, verdict: str) -> None:
    targets, units = _design()
    pts = _load(
        tmp_path, [_feature("a", 0, **_yes("clearfell", opened_years_ago=2027 - field_year))]
    )
    m = F.match_points(pts, targets, units)
    v = F.unit_verdicts(m, pts, targets, 2005, 2026, slack=slack)
    assert v.verdict.iloc[0] == verdict


def test_a_trailing_gap_inside_the_stop_is_non_response(tmp_path: Path) -> None:
    targets, units = _design()
    # positions 1 and 3 attempted, stop at 5: 2, 4 and 5 are missing answers, 6 and 7 are outside
    pts = _load(tmp_path, [_feature("a", 0, **_yes("clearfell")), _feature("c", 2)])
    m = F.match_points(pts, targets, units)
    v = F.unit_verdicts(m, pts, targets, 2005, 2026, planned_stop=5)
    assert list(v.verdict) == [
        "confirmed",
        "not_visited",
        "not_opened",
        "not_visited",
        "not_visited",
        "not_reached",
        "not_reached",
    ]
    assert not v.extra_visit.any()
    est = F.stratum_estimates(v, FRAME)
    assert est.loc["S2", ["n_sampled", "nonresponse", "n_eval"]].tolist() == [1, 1, 0]
    assert est.loc["S3a", ["n_sampled", "nonresponse"]].tolist() == [1, 1]
    assert est.loc["S3b", ["n_sampled", "nonresponse"]].tolist() == [0, 0]
    assert est.loc["S2", "pi"] == pytest.approx(1 / 135)
    assert est.loc["S3a", ["bound_none", "bound_all"]].tolist() == [0.0, 1.0]
    assert est.loc["S1", ["bound_none", "bound_all"]].tolist() == [
        pytest.approx(1 / 3),
        pytest.approx(2 / 3),
    ]
    visits = pd.DataFrame({"target_id": ["ctl-r004c004"], "visit_status": ["no_access"]})
    w = F.unit_verdicts(m, pts, targets, 2005, 2026, visits, planned_stop=5)
    assert w.set_index("target_id").loc["ctl-r004c004", "reason"] == "no_access"


def test_a_visit_beyond_the_stop_does_not_stretch_the_sample(tmp_path: Path) -> None:
    targets, units = _design()
    pts = _load(
        tmp_path,
        [
            _feature("a", 0),
            _feature("f", 5, **_yes("clearfell", opened_years_ago=7), opening_nearby="yes"),
            _feature("g", 6, dx=200.0),
        ],
    )
    m = F.match_points(pts, targets, units)
    v = F.unit_verdicts(m, pts, targets, 2005, 2026, planned_stop=3)
    assert list(v.verdict)[3:] == ["not_reached"] * 4
    assert list(v.extra_visit) == [False] * 5 + [True, False]
    assert v.extra_verdict.iloc[5] == "confirmed" and pd.isna(v.point_id.iloc[5])
    est = F.stratum_estimates(v, FRAME)
    assert est.loc["S3b", ["n_sampled", "confirmed"]].tolist() == [0, 0]
    assert est.loc["S1", "n_sampled"] == 3 and est.loc["S2", "n_sampled"] == 0
    res = F.compare_results(pts, targets, units, [], FRAME, 2005, 2026, planned_stop=3)
    assert (res["planned_stop"], res["n_units_in_sample"], res["n_extra_visits"]) == (3, 3, 1)
    assert res["years"]["n"] == 0 and res["estimates"]["S3b"]["confirmed"] == 0
    text, _ = F.compare_report(pts, targets, units, [], FRAME, 2005, 2026, planned_stop=3)
    assert "Visits beyond the planned stop" in text
    assert "3 in the planned sample (schedule positions 1 to 3" in text


def test_default_stop_keeps_every_position_up_to_43(tmp_path: Path) -> None:
    targets, units = _design()
    targets["visit_order"] = [1, 2, 3, 41, 42, 43, 44]
    pts = _load(tmp_path, [_feature("a", 0)])
    v = F.unit_verdicts(F.match_points(pts, targets, units), pts, targets, 2005, 2026)
    assert F.PLANNED_STOP == 43
    assert list(v.verdict) == ["not_opened"] + ["not_visited"] * 5 + ["not_reached"]


def test_bounds_and_nearby_footprint(tmp_path: Path) -> None:
    targets, units = _design()
    pts = _load(
        tmp_path,
        [
            _feature("a", 0, **_yes("clearfell")),
            _feature("b", 1, **_yes("unknown")),
            _feature("d", 3, opening_nearby="yes"),
            _feature("e", 4, opening_nearby="no"),
        ],
    )
    v = F.unit_verdicts(F.match_points(pts, targets, units), pts, targets, 2005, 2026)
    est = F.stratum_estimates(v, FRAME)
    s1 = est.loc["S1"]
    assert (s1.n_eval, s1.opened_other, s1.nonresponse) == (1, 1, 1)
    assert (s1.bound_none, s1.bound_all) == (pytest.approx(1 / 3), 1.0)
    assert est.loc["S2", ["share", "share_nearby"]].tolist() == [0.0, 1.0]
    assert np.isnan(est.loc["S3a", "share_nearby"])
    text, _ = F.compare_report(pts, targets, units, [], FRAME, 2005, 2026)
    assert "0 of 1 with a counting point (expected: adjacent" in text
    assert "30 m footprint" not in text


def test_infrastructure_confirms_with_a_row_without_it(tmp_path: Path) -> None:
    targets, units = _design()
    pts = _load(tmp_path, [_feature("a", 0, **_yes("infrastructure"))])
    v = F.unit_verdicts(F.match_points(pts, targets, units), pts, targets, 2005, 2026)
    assert v.verdict.iloc[0] == "confirmed"
    text, _ = F.compare_report(pts, targets, units, [], FRAME, 2005, 2026)
    assert "| primary | 1/1 |" in text
    assert "| confirmed excluding infrastructure | 0/0 |" in text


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
    v = F.unit_verdicts(m.reset_index(), pts, targets, 2005, 2026).set_index("target_id")
    assert v.loc["2020-r001c001", ["verdict", "point_id", "other_points"]].tolist() == [
        "not_opened",
        "near",
        "far",
    ]
    visits = pd.DataFrame({"target_id": ["2024-r003c003"], "visit_status": ["unsafe"]})
    v = F.unit_verdicts(m.reset_index(), pts, targets, 2005, 2026, visits).set_index("target_id")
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
    v = F.unit_verdicts(F.match_points(pts, targets, units), pts, targets, 2005, 2026)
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
    text, table = F.compare_report(pts, targets, units, [], FRAME, 2005, 2026)
    assert "1 on private land" in text and "house of X" not in text
    for geom in pts[pts.private].geometry:
        for value in (geom.x, geom.y):
            assert f"{value:.4f}" not in text
    assert table.total.sum() == len(UNITS)
    assert "not estimable" in text and "nan" not in text
    assert "| primary | 1/2 |" in text
    assert "do not compute accuracy" in text and "omission rate" not in text.lower()


def test_query_bbox_contains_aoi() -> None:
    w, s, e, n = R.query_bbox(AOI)
    b = AOI.total_bounds
    assert w < b[0] and s < b[1] and e > b[2] and n > b[3]


def test_compare_without_field_files_is_polite(tmp_path: Path) -> None:
    (tmp_path / "data" / "field" / "design").mkdir(parents=True)
    result = R.compare_stage(tmp_path / "out", tmp_path, visits_finished=True)
    assert result == {"status": "no_field_files"}


def test_compare_refuses_before_the_visits_are_finished(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert R.compare_stage(tmp_path / "out", tmp_path) == {"status": "visits_not_finished"}
    monkeypatch.setattr(R, "load_aoi", lambda: AOI)
    assert R.main(["compare", "--root", str(tmp_path)]) == 1
    assert not list(tmp_path.rglob("field_check_*")) and not list(tmp_path.rglob("*.json"))


def _leaves(value: object) -> list[object]:
    if isinstance(value, dict):
        return [x for k, v in value.items() for x in [k, *_leaves(v)]]
    if isinstance(value, list):
        return [x for v in value for x in _leaves(v)]
    return [value]


def test_results_equal_the_report_and_hold_no_id_or_coordinate(tmp_path: Path) -> None:
    targets, units = _design()
    pts = _load(
        tmp_path,
        [
            _feature("pointa", 0, **_yes("clearfell", opened_years_ago=7), observer_blind="yes"),
            _feature("pointc", 2, **_yes("partial")),
            _feature("pointe", 5),
            _feature("pointg", 6, dx=200.0),
        ],
        private=[_feature("secret", 4, opening_nearby="yes", notes="house of X")],
    )
    res = F.compare_results(pts, targets, units, [], FRAME, 2005, 2026)
    text, table = F.compare_report(pts, targets, units, [], FRAME, 2005, 2026)
    v = F.unit_verdicts(F.match_points(pts, targets, units), pts, targets, 2005, 2026)
    est = F.stratum_estimates(v, FRAME)
    assert res["table"] == table.to_dict(orient="index")
    assert res["estimates"]["S1"]["share"] == est.loc["S1", "share"] == 0.5
    assert res["estimates"]["S1"]["ci_lo"] == F.wilson(1, 2)[0]
    assert res["estimates"]["S3a"]["pi"] == 0.01
    assert res["estimates"]["S3a"]["share_nearby"] is None
    assert res["zone_opened"]["share"] == F.zone_opened(est)["share"]
    assert res["s3a_nearby"] == {"with_opening": 1, "with_point": 1}
    assert res["years"] == {"n": 1, "strict": 1, "lenient": 1, "field_minus_label": {"0": 1}}
    assert res["n_private_points"] == 1
    assert res["observer_blind_points"] == {"not_recorded": 4, "yes": 1}
    assert res["verdict_by_class"]["pine"]["confirmed"] == 1 and res["disclosure_note"]
    assert (res["planned_stop"], res["n_extra_visits"]) == (43, 0)
    primary = res["sensitivity"][0]
    assert primary["S1"] == {"confirmed": 1, "evaluable": 2} and "| primary | 1/2 |" in text
    assert res["sensitivity"][-1]["rule"] == "confirmed excluding infrastructure"
    json.dumps(res, allow_nan=False)
    ids = {*targets.target_id, *pts.point_id, "house of X"}
    assert not ids & {x for x in _leaves(res) if isinstance(x, str)}
    raw = json.dumps(res)
    assert not any(i in raw for i in ids)
    for geom in [*pts.geometry, *pts.to_crs(32644).geometry]:
        for value in (geom.x, geom.y):
            assert f"{value:.3f}" not in raw and str(int(value)) not in raw.split('"')


def test_compare_stage_writes_aggregates_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    targets, units = _design()
    pts = _load(tmp_path, [_feature("pointa", 0)])
    field = tmp_path / "data" / "field"
    (field / "design").mkdir(parents=True)
    (field / "private").mkdir()
    (field / "pub.geojson").write_text("{}")
    (field / "private" / "home-of-x.geojson").write_text("{}")
    strata = {k: {"N": n} for k, n in FRAME.items()}
    design = {"strata": strata, "first_drop_year": 2005, "last_drop_year": 2026}
    (field / "design" / "design.json").write_text(json.dumps(design))
    (field / "design" / "targets_M1.9.geojson").write_text("{}")
    (tmp_path / "outputs" / "M1.7").mkdir(parents=True)
    (tmp_path / "outputs" / "M1.7" / "patches.csv").write_text("patch_id\nq\n")
    monkeypatch.setattr("highland.io.load_field_points", lambda files: pts)
    targets["real_id"] = targets.target_id
    monkeypatch.setattr(R, "committed_targets", lambda *a: targets)
    monkeypatch.setattr(R, "sample_polygons", lambda *a: units)
    monkeypatch.setattr(F, "unit_caveats", lambda patches, ids: [""] * len(targets))
    out = tmp_path / "outputs" / "M1.9"
    assert R.compare_stage(out, tmp_path, visits_finished=True)["status"] == "ok"
    res = json.loads((out / "field_results.json").read_text())
    assert (out / "confusion.csv").exists() and len(list(out.glob("field_check_*.md"))) == 1
    assert res["n_points"] == 1 and res["inputs_sha256"]["private_files"] == 1
    assert "home-of-x" not in json.dumps(res)
    assert "data/field/pub.geojson" in res["inputs_sha256"]["files"]


def test_cached_osm_is_never_fetched_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    query = F.overpass_query(R.query_bbox(AOI))
    osm = tmp_path / "outputs" / "M1.9" / "osm"
    osm.mkdir(parents=True)
    (osm / "overpass.json").write_bytes(b"{}")
    meta = {"query": query, "retrieved_utc": "x", "sha256": hashlib.sha256(b"{}").hexdigest()}
    (osm / "meta.json").write_text(json.dumps(meta))
    monkeypatch.setattr(R, "load_aoi", lambda: AOI)

    def no_network(*a: object, **k: object) -> None:
        raise AssertionError("tried to fetch")

    monkeypatch.setattr(R, "fetch_overpass", no_network)
    monkeypatch.setattr(R, "SCHEMA", R.SCHEMA + 1)
    assert R.run(tmp_path, ["osm"], force=True)["osm"]["query"] == query
    # a changed file, a changed query or a missing meta.json: refuse, never overwrite
    for name, content in (("overpass.json", b"{ }"), ("meta.json", None)):
        if content is None:
            (osm / name).unlink()
        else:
            (osm / name).write_bytes(content)
        with pytest.raises(RuntimeError, match="--refresh-osm"):
            R.run(tmp_path, ["osm"])
    assert (osm / "overpass.json").read_bytes() == b"{ }"
    with pytest.raises(RuntimeError, match="--refresh-osm"):
        R.osm_stage(tmp_path / "outputs" / "M1.9", query)
