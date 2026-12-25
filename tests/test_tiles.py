import math

import geopandas as gpd
import numpy as np
import pyogrio
import pytest
from affine import Affine
from pmtiles.reader import MmapSource, Reader
from pmtiles.tile import TileType
from shapely.geometry import box

from highland import tiles as T


def test_zoom0_covers_the_world():
    w, s, e, n = T.tile_bounds_3857(0, 0, 0)
    assert (w, s, e, n) == pytest.approx((-T.ORIGIN_M, -T.ORIGIN_M, T.ORIGIN_M, T.ORIGIN_M))
    assert T.tile_range((-180, -85, 180, 85), 0) == [(0, 0)]


def test_known_tile_bounds():
    # zoom 1, x=1, y=0 is the north-east quadrant
    assert T.tile_bounds_3857(1, 1, 0) == pytest.approx((0, 0, T.ORIGIN_M, T.ORIGIN_M))


def test_tiny_box_is_one_tile_and_order_is_xyz():
    assert len(T.tile_range((80.9001, 6.8001, 80.9002, 6.8002), 14)) == 1
    north = T.tile_range((80.9, 7.0, 80.9001, 7.0001), 10)[0]
    south = T.tile_range((80.9, 6.0, 80.9001, 6.0001), 10)[0]
    assert north[1] < south[1]  # y grows southwards


def test_native_maxzoom():
    assert T.native_maxzoom(10.0, 6.8) == 14  # Sentinel-2
    assert T.native_maxzoom(30.9, 6.8) == 13  # GLO-30


def test_terrarium_round_trip():
    h = np.linspace(-100, 3000, 1000).reshape(20, 50)
    out = T.decode_terrarium(T.encode_terrarium(h))
    assert np.abs(out - h).max() <= 1 / 256
    with pytest.raises(ValueError):
        T.encode_terrarium(np.array([[np.nan]]))


def test_render_tile_places_data_and_leaves_outside_nan():
    # 1 km square of 10 m pixels in UTM 44N, value = column index
    arr = np.tile(np.arange(100, dtype=np.float32), (100, 1))
    tr = Affine(10, 0, 490000, 0, -10, 752000)
    bounds = T.raster_bounds_lonlat(arr.shape, tr, "EPSG:32644")
    (x, y), *_ = T.tile_range(bounds, 12)
    tile = T.render_tile(arr, tr, "EPSG:32644", 12, x, y)
    ok = np.isfinite(tile)
    assert 0 < ok.sum() < tile.size
    assert np.nanmin(tile) >= 0 and np.nanmax(tile) <= 99
    row = np.flatnonzero(ok.any(axis=1))[ok.any(axis=1).sum() // 2]
    vals = tile[row][ok[row]]
    assert np.all(np.diff(vals) >= 0)  # increases eastwards


def test_raster_pmtiles_round_trip(tmp_path):
    img = T.encode_webp(np.zeros((256, 256, 3), np.uint8))
    path = T.write_raster_pmtiles(
        {(11, 1484, 984): img, (10, 742, 492): img},
        tmp_path / "a.pmtiles",
        TileType.WEBP,
        (80.9, 6.7, 81.0, 6.9),
        {"name": "t"},
    )
    with path.open("rb") as f:
        r = Reader(MmapSource(f))
        assert (r.header()["min_zoom"], r.header()["max_zoom"]) == (10, 11)
        assert r.get(11, 1484, 984) == img


def test_vector_pmtiles_layers_and_determinism(tmp_path):
    a = gpd.GeoDataFrame({"year": [2019]}, geometry=[box(80.95, 6.8, 80.951, 6.801)], crs=4326)
    b = gpd.GeoDataFrame({"name": ["x"]}, geometry=[box(80.9, 6.7, 81.0, 6.9)], crs=4326)
    p1 = T.write_vector_pmtiles({"patches": a, "aoi": b}, tmp_path / "1.pmtiles", 10, 14)
    p2 = T.write_vector_pmtiles({"patches": a, "aoi": b}, tmp_path / "2.pmtiles", 10, 14)
    assert p1.read_bytes() == p2.read_bytes()
    assert [r[0] for r in pyogrio.list_layers(p1)] == ["patches", "aoi"]
    got = pyogrio.read_dataframe(p1, layer="patches").to_crs(4326)
    assert got.year.tolist() == [2019]
    assert got.total_bounds == pytest.approx(a.total_bounds, abs=math.degrees(2 / 6378137))
