"""Network test: a small Overpass query inside the AOI."""

import json

import geopandas as gpd
import pytest

from highland import field as F
from highland.aoi import load_aoi, to_utm
from highland.field_run import fetch_overpass


@pytest.mark.network
def test_small_overpass_query_parses() -> None:
    c = to_utm(load_aoi()).geometry.iloc[0].centroid
    box = gpd.GeoSeries([c.buffer(250).envelope], crs=32644).to_crs(4326).total_bounds
    try:
        body, _, status = fetch_overpass(F.overpass_query(box), attempts=(1, 4), wait_s=30)
    except RuntimeError as exc:
        pytest.skip(f"Overpass unavailable or refused: {exc}")
    js = json.loads(body)
    assert status == 200
    assert js["osm3s"]["timestamp_osm_base"]
    assert len(F.parse_overpass(js)) >= 1
