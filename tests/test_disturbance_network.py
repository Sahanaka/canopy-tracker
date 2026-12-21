"""Network test: WorldCover tree fraction on the Landsat grid reproduces ADR 0018 (M1.6)."""

from __future__ import annotations

import numpy as np
import pytest

from highland import landcover as L
from highland import stac
from highland.aoi import default_aoi_path, load_aoi
from highland.disturbance_run import ADR17_CORNER, ADR17_SHAPE
from highland.inventory import aoi_inside_mask

pytestmark = pytest.mark.network


def test_union_share_on_landsat_grid_matches_adr_0018() -> None:
    path = default_aoi_path()
    if not path.exists():
        pytest.skip(f"AOI file {path} not found")
    aoi = load_aoi(path)
    ls = stac.search_items(stac.LANDSAT_COLLECTION, aoi, "2023-06-01", "2023-06-30")
    gb = stac.aoi_geobox(aoi, ls[:1], "landsat")
    assert tuple(gb.shape) == ADR17_SHAPE
    assert (gb.transform.c, gb.transform.f) == ADR17_CORNER
    inside = aoi_inside_mask(aoi, gb)
    f = {
        y: np.nan_to_num(L.tree_fraction_native(L.worldcover_item(y, aoi), gb))
        for y in (2020, 2021)
    }
    union = (f[2020] > 0) | (f[2021] > 0)
    assert union[inside].mean() == pytest.approx(0.9138, abs=5e-5)  # ADR 0018: 91.38 %
