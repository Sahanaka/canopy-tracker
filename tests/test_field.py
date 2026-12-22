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
