"""Unit tests for highland.field on synthetic grids, lines and points (no network)."""

import json
import re
import sqlite3
import time
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

import geopandas as gpd
import numpy as np
import pandas as pd
import pyogrio
import pytest
import shapely
from affine import Affine

from highland import field as F
from highland import io as hio

FIX = Path(__file__).parent / "fixtures" / "field_m19"
X0, Y0 = 490000.0, 752000.0


def _points(xy: list[tuple[float, float]]) -> gpd.GeoSeries:
    return gpd.GeoSeries([shapely.Point(p) for p in xy], crs=32644)


def _roads(lines: list, highway: list[str], access: list | None = None) -> gpd.GeoDataFrame:
    g = gpd.GeoDataFrame(
        {"highway": highway, "access": access or [None] * len(lines)},
        geometry=[shapely.LineString(p) for p in lines],
        crs=32644,
    )
    return g.to_crs(4326)


def test_overpass_query_has_no_metadata() -> None:
    q = F.overpass_query((80.9, 6.8, 81.0, 6.9))
    assert "out geom;" in q and "meta" not in q
    assert "(6.800000,80.900000,6.900000,81.000000)" in q
    assert '[date:"2026-01-01T00:00:00Z"]' in F.overpass_query(
        (80.9, 6.8, 81.0, 6.9), "2026-01-01T00:00:00Z"
    )


def test_parse_overpass_tags_and_eligibility() -> None:
    roads = F.parse_overpass(json.loads((FIX / "overpass.json").read_text()))
    assert list(roads.highway) == ["track", "path", "residential", "construction"]
    assert roads.tracktype.iloc[0] == "grade3"
    assert list(F.eligible_ways(roads).highway) == ["track", "path"]


def test_parse_overpass_raises_on_runtime_error() -> None:
    with pytest.raises(ValueError, match="error"):
        F.parse_overpass({"remark": "runtime error: boom", "elements": []})


def test_road_distance_exact_and_ignores_excluded() -> None:
    roads = _roads(
        [[(X0, Y0), (X0 + 100, Y0)], [(X0, Y0 + 5), (X0 + 100, Y0 + 5)]],
        ["track", "construction"],
    )
    d = F.road_distance(_points([(X0 + 50, Y0 + 20), (X0 + 130, Y0)]), roads)
    assert d.road_dist_m.to_numpy() == pytest.approx([20.0, 30.0], abs=1e-3)
    assert list(d.road_highway) == ["track", "track"]
    assert d.road_x.iloc[1] == pytest.approx(X0 + 100, abs=1e-3)


def test_access_profile_on_tilted_plane() -> None:
    res = 30.0
    transform = Affine(res, 0, X0, 0, -res, Y0 + 30 * res)
    cols = X0 + (np.arange(30) + 0.5) * res
    dem = np.tile(0.25 * (cols - X0), (30, 1))  # rises 0.25 m per metre eastwards
    y = Y0 + 10 * res
    out = F.access_profile((X0 + 500, y), (X0 + 100, y), dem, transform)
    assert out["max_slope_deg"] == pytest.approx(np.degrees(np.arctan(0.25)), abs=1e-6)
    assert out["elev_diff_m"] == pytest.approx(100.0)
    across = F.access_profile((X0 + 100, y + 200), (X0 + 100, y), dem, transform)
    assert across["max_slope_deg"] == pytest.approx(0.0, abs=1e-9)


def _square_patch(n: int, row: int = 3, col: int = 3) -> shapely.Geometry:
    return shapely.box(X0 + col * 30, Y0 - (row + n) * 30, X0 + (col + n) * 30, Y0 - row * 30)


def _units(sizes: list[int], kept: list[bool]) -> gpd.GeoDataFrame:
    geoms = [_square_patch(n, row=3, col=3 + 8 * i) for i, n in enumerate(sizes)]
    cent = [g.centroid for g in geoms]
    return gpd.GeoDataFrame(
        {
            "unit_id": [f"2020-r{i:03d}c000" for i in range(len(sizes))],
            "year": 2020,
            "n_cells": [n * n for n in sizes],
            "kept": kept,
            "x": [c.x for c in cent],
            "y": [c.y for c in cent],
        },
        geometry=geoms,
        crs=32644,
    )


def _design_inputs():
    shape = (20, 60)
    transform = Affine(30, 0, X0, 0, -30, Y0)
    detected = np.zeros(shape, bool)
    for col, n in ((3, 1), (11, 5), (19, 3)):
        detected[3 : 3 + n, col : col + n] = True
    mask = np.ones(shape, bool)
    aoi = shapely.box(X0, Y0 - shape[0] * 30, X0 + shape[1] * 30, Y0)
    units = _units([1, 5, 3], [True, True, False])
    road = _roads([[(X0, Y0 - 30), (X0 + 1800, Y0 - 30)]], ["track"])
    return units, detected, mask, transform, aoi, road


def test_edge_margin_of_one_and_five_cell_patches() -> None:
    units, *_ = _design_inputs()
    units["stratum"], units["visit_order"], units["weak"] = "S1", 1, False
    units["road_dist_m"], units["road_highway"] = 1.0, "track"
    units["frame_n"], units["sample_n"], units["pi"] = 3, 3, 1.0
    t = F.target_points(units)
    assert list(t.edge_margin_m)[:2] == [15.0, 75.0]
    assert t.crs.to_epsg() == 4326


def test_populations_ring_and_access_cut() -> None:
    units, detected, mask, transform, aoi, road = _design_inputs()
    pops, x_max = F.populations(units, detected, mask, transform, aoi, road)
    d = F.road_distance(gpd.GeoSeries(shapely.points(units.x, units.y), crs=32644), road)
    assert x_max == pytest.approx(d.road_dist_m.iloc[:2].max())
    assert len(pops["S1"]) == 2
    ids = {k: set(v.unit_id) for k, v in pops.items()}
    for a in F.STRATA:
        for b in F.STRATA:
            assert a == b or not ids[a] & ids[b]
    # the 1-cell detection at (3, 3) has the 8 neighbours in the ring, none in the interior
    around = {F.control_id(r, c) for r in (2, 3, 4) for c in (2, 3, 4)} - {F.control_id(3, 3)}
    near = {i for i in around if i in ids["S3a"]}
    assert near == around
    assert not around & ids["S3b"]
    assert F.control_id(3, 3) not in ids["S3a"] | ids["S3b"]
    # controls stay half a cell inside the AOI and within X of a way
    for k in ("S3a", "S3b"):
        assert pops[k].road_dist_m.max() <= x_max
        assert shapely.distance(aoi.boundary, shapely.points(pops[k].x, pops[k].y)).min() >= 15


def test_draw_is_reproducible_and_pi_is_n_over_N() -> None:
    units, detected, mask, transform, aoi, road = _design_inputs()
    pops, _ = F.populations(units, detected, mask, transform, aoi, road)
    sizes = {"S1": None, "S2": 1 if len(pops["S2"]) else 0, "S3a": 5, "S3b": 7}
    a = F.draw_all(pops, sizes, seed=1)
    shuffled = {k: v.sample(frac=1, random_state=3) for k, v in pops.items()}
    b = F.draw_all(shuffled, sizes, seed=1)
    assert list(a.unit_id) == list(b.unit_id)
    assert list(a.visit_order) == list(b.visit_order)
    assert list(F.draw_all(pops, sizes, seed=2).unit_id) != list(a.unit_id)
    s3a = a[a.stratum == "S3a"]
    assert s3a.pi.iloc[0] == pytest.approx(5 / len(pops["S3a"]))
    assert sorted(s3a.visit_order) == [1, 2, 3, 4, 5]
    with pytest.raises(ValueError, match="fewer than the planned"):
        F.draw(pops["S1"], 99, 1)


def _targets_layer() -> gpd.GeoDataFrame:
    return gpd.GeoDataFrame(
        {"target_id": ["a"], "stratum": ["S1"], "visit_status": ["not_attempted"],
         "visit_note": [""]},
        geometry=[shapely.Point(80.9, 6.8)],
        crs=4326,
    )  # fmt: skip


def test_bundle_layers_and_schema(tmp_path: Path) -> None:
    path = F.write_qfield_bundle(tmp_path, {"targets": _targets_layer()})
    names = {n for n, _ in pyogrio.list_layers(path)}
    assert names == {"targets", "observations", "observations_private", "layer_styles"}
    for layer in F.OBSERVATION_LAYERS:
        info = pyogrio.read_info(path, layer=layer)
        assert list(info["fields"]) == list(F.OBSERVATION_SCHEMA)
        assert info["features"] == 0 and info["geometry_type"] == "Point"
    loader_fields = hio._KNOWN_FIELDS - {"geometry"}
    assert set(F.OBSERVATION_SCHEMA) == loader_fields


def test_bundle_forms_name_real_fields(tmp_path: Path) -> None:
    path = F.write_qfield_bundle(tmp_path, {"targets": _targets_layer()})
    styles = pyogrio.read_dataframe(path, layer="layer_styles")
    assert set(styles.f_table_name) == {"targets", *F.OBSERVATION_LAYERS}
    for r in styles.itertuples():
        fields = set(pyogrio.read_info(path, layer=r.f_table_name)["fields"])
        root = ET.fromstring(r.styleQML)
        assert {f.get("name") for f in root.find("fieldConfiguration")} <= fields
    obs = ET.fromstring(styles.set_index("f_table_name").loc["observations", "styleQML"])
    for field_el in obs.find("fieldConfiguration"):
        if field_el.find("editWidget").get("type") == "ValueMap":
            codes = [o.get("value") for o in field_el.iter("Option") if o.get("value")]
            assert codes == list(F.VALUE_MAPS[field_el.get("name")])


def test_bundle_refuses_to_overwrite_collected_points(tmp_path: Path) -> None:
    path = F.write_qfield_bundle(tmp_path, {"targets": _targets_layer()})
    one = F.empty_observations()
    one.loc[0, "geometry"] = shapely.Point(80.9, 6.8)
    pyogrio.write_dataframe(one.set_crs(4326, allow_override=True), path, layer="observations")
    with pytest.raises(RuntimeError, match="collected points"):
        F.write_qfield_bundle(tmp_path, {"targets": _targets_layer()})


def test_template_references_bundle_layers(tmp_path: Path) -> None:
    template = Path(__file__).parents[1] / "docs" / "field" / "qfield" / "highland_field.qgz"
    if not template.exists():
        pytest.skip("no QGIS template yet; the bundle ships the layer_styles forms (ADR 0037)")
    with zipfile.ZipFile(template) as z:
        qgs = next(n for n in z.namelist() if n.endswith(".qgs"))
        root = ET.fromstring(z.read(qgs))
    sources = [e.text or "" for e in root.iter("datasource") if F.GPKG_NAME in (e.text or "")]
    layers = {s.split("layername=")[1].split("|")[0] for s in sources}
    assert {"targets", *F.OBSERVATION_LAYERS} <= layers


def test_basemap_rgb_marks_no_data() -> None:
    rgb = np.full((3, 2, 2), 0.1, np.float32)
    rgb[:, 0, 0] = np.nan
    shade = np.array([[255.0, 255.0], [0.0, np.nan]])
    img = F.basemap_rgb(rgb, 0.0, 0.2, shade)
    assert img.dtype == np.uint8 and (img[:, 0, 0] == 0).all()
    assert img[0, 0, 1] == 128 and img[0, 1, 0] == 76 and img[0, 1, 1] == 128


def _blinded():
    units, detected, mask, transform, aoi, road = _design_inputs()
    pops, _ = F.populations(units, detected, mask, transform, aoi, road)
    sample = F.draw_all(pops, {"S1": None, "S2": 1, "S3a": 4, "S3b": 6}, seed=1)
    targets = F.target_points(sample)
    targets["elev_diff_m"], targets["max_slope_deg"] = 3.0, 10.0
    blind = F.assign_blind_ids(targets, seed=1)
    neutral = dict(zip(blind.real_id, blind.target_id, strict=True))
    polys = sample[["unit_id", "geometry"]].copy()
    polys["unit_id"] = polys.unit_id.map(neutral)
    return targets, blind, polys, road


def test_blind_ids_are_neutral_and_schedule_interleaves() -> None:
    plain, blind, _, _ = _blinded()
    n = len(plain)
    assert sorted(blind.target_id) == [f"U{k:02d}" for k in range(1, n + 1)]
    assert set(blind.real_id) == set(plain.target_id)
    assert sorted(blind.visit_order) == list(range(1, n + 1))
    again = F.assign_blind_ids(plain.sample(frac=1, random_state=2), seed=1)
    assert list(again.target_id) == list(blind.target_id)
    assert list(again.real_id) == list(blind.real_id)
    assert list(again.visit_order) == list(blind.visit_order)
    sizes = blind.stratum.value_counts()
    ordered = blind.sort_values("visit_order")
    # every prefix keeps each stratum's own order and is close to proportional
    for stop in range(1, n + 1):
        head = ordered.head(stop)
        for name, size in sizes.items():
            got = head[head.stratum == name].stratum_order
            assert sorted(got) == list(range(1, len(got) + 1))
            assert abs(len(got) - stop * size / n) <= 2


def test_sheet_and_layers_do_not_reveal_the_stratum(tmp_path: Path) -> None:
    _, blind, polys, road = _blinded()
    base = (np.full((3, 60, 180), 100, np.uint8), Affine(10, 0, X0, 0, -10, Y0))
    bounds = (X0, Y0 - 600, X0 + 1800, Y0)
    page = F.render_sheet(blind, polys, road, base, bounds, tmp_path).read_text()
    text = re.sub(r"data:image/png;base64,[^\"]+", "", page)
    for r in blind.itertuples():
        assert r.target_id in text and f"{r.lat:.6f}, {r.lon:.6f}" in text
        assert (tmp_path / "maps" / f"{r.target_id}.png").exists()
        assert r.real_id not in text
    for word in ("S1", "S2", "S3a", "S3b", "control", "kept patch", "below-floor", "Map says",
                 "no detection", "event in", "weak", "tea", "ctl-", " ha<"):  # fmt: skip
        assert not re.search(rf"(?<![A-Za-z]){re.escape(word)}(?![A-Za-z])", text), word
    assert F.OSM_CREDIT in page and "incur any liability" in page
    assert "inside the outline in QField: yes / no" in page


def test_caveats_for_the_report_only() -> None:
    patches = pd.DataFrame(
        {"patch_id": ["2024-r243c313", "b", "c"], "sh_grass_wc": [0.0, 0.9, 0.4]}
    )
    notes = F.unit_caveats(patches, ["2024-r243c313", "b", "c", "ctl-r001c001"])
    assert "tea" in notes[0] and "grass" in notes[1] and notes[2:] == ["", ""]


def test_gps_rejection_table() -> None:
    t = F.gps_rejection_table([1.5096 * 5, 20.0], [15.0]).set_index("r68_m")
    row = t.iloc[0]
    assert row.sigma_m == pytest.approx(5.0)
    assert row.target_rule_margin_15m == pytest.approx(np.exp(-4.5))
    assert t.loc[20.0, "accuracy_rule_cell"] == 1.0


def test_forms_constrain_and_label(tmp_path: Path) -> None:
    path = F.write_qfield_bundle(tmp_path, {"targets": _targets_layer()})
    styles = pyogrio.read_dataframe(path, layer="layer_styles").set_index("f_table_name")
    root = ET.fromstring(styles.loc["observations", "styleQML"])
    required = {c.get("field") for c in root.find("constraintExpressions")}
    assert required == {"removal_type", "inside_outline"}
    assert not any(d.get("field") == "observer" for d in root.find("defaults"))
    labels = {a.get("field"): a.get("name") for a in root.find("aliases")}
    assert "not your name" in labels["observer"]


def test_bundle_is_byte_identical_and_credits_osm(tmp_path: Path) -> None:
    roads = _roads([[(X0, Y0), (X0 + 100, Y0)]], ["track"])
    layers = {"targets": _targets_layer(), "roads_osm": roads}
    a = F.write_qfield_bundle(tmp_path / "a", layers, "2026-01-01T00:00:00Z")
    time.sleep(1.1)
    b = F.write_qfield_bundle(tmp_path / "b", layers, "2026-01-01T00:00:00Z")
    assert a.read_bytes() == b.read_bytes()
    assert "Open Database License" in _description(a, "roads_osm")


def _description(path: Path, layer: str) -> str:
    with sqlite3.connect(path) as db:
        query = "SELECT description FROM gpkg_contents WHERE table_name = ?"
        return db.execute(query, (layer,)).fetchone()[0]


def test_area_labels() -> None:
    assert F.area_labels(np.array([1, 50, 99]), np.array([99, 50, 1]), (0, 0, 100, 100)) == [
        "NW",
        "C",
        "SE",
    ]


def test_targets_layer_holds_no_osm_field(tmp_path: Path) -> None:
    _, blind, _, _ = _blinded()
    blind["road_dist_m"], blind["road_highway"] = 12.0, "track"
    layer = F.targets_layer(blind)
    want = [*F.TARGET_LAYER_COLUMNS, "visit_status", "visit_note"]
    assert [c for c in layer.columns if c != "geometry"] == want
    path = F.write_qfield_bundle(tmp_path, {"targets": layer})
    fields = list(pyogrio.read_info(path, layer="targets")["fields"])
    assert fields == want
    assert not [f for f in fields if any(w in f for w in ("road", "highway", "osm", "access"))]
