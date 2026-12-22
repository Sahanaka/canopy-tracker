"""Unit tests for highland.field on synthetic grids, lines and points (no network)."""

import json
from pathlib import Path

import geopandas as gpd
import numpy as np
import pytest
import shapely
from affine import Affine

from highland import field as F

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
