from pathlib import Path

import geopandas as gpd
import numpy as np
import pytest
from odc.geo.geobox import GeoBox
from shapely.geometry import box

from highland import terrain as T

ROOT = Path(__file__).resolve().parents[1]
TERRAIN = ROOT / "outputs" / "M1.6" / "terrain_landsat.tif"


@pytest.mark.network
@pytest.mark.skipif(not TERRAIN.exists(), reason="outputs/M1.6/terrain_landsat.tif not present")
def test_dem_load_matches_terrain_landsat():
    import rasterio
    from rasterio.windows import Window

    with rasterio.open(TERRAIN) as r:
        window = Window(150, 150, 40, 40)
        band = list(r.descriptions).index("elevation_m") + 1
        want = r.read(band, window=window)
        tr = r.window_transform(window)
    geobox = GeoBox((40, 40), tr, "EPSG:32644")
    inner = box(tr.c + 300, tr.f - 900, tr.c + 900, tr.f - 300)
    aoi = gpd.GeoDataFrame(geometry=[inner], crs="EPSG:32644").to_crs(4326)
    got = T.load_cop_dem(aoi, geobox).values
    assert np.abs(got - want).max() < 1.0  # ADR 0015 load tolerance, m
