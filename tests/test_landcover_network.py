"""Network smoke tests for the WorldCover and ALOS FNF loaders (ADR 0017)."""

from __future__ import annotations

import numpy as np
import pytest
import rasterio
from rasterio.warp import Resampling, reproject

from highland import landcover as L
from highland import stac
from highland import terrain as T
from highland.aoi import default_aoi_path, load_aoi

pytestmark = pytest.mark.network


@pytest.fixture(scope="module")
def aoi():
    path = default_aoi_path()
    if not path.exists():
        pytest.skip(f"AOI file {path} not found")
    return load_aoi(path)


@pytest.fixture(scope="module")
def fine(aoi):
    return stac.s2_10m_geobox(aoi, "2023-06-01", "2023-06-12")


@pytest.fixture(scope="module")
def item21(aoi):
    return L.worldcover_item(2021, aoi)


def test_two_items_with_versions(aoi) -> None:
    client = stac.open_client()
    items = list(client.search(collections=[L.WC_COLLECTION], bbox=L._bbox(aoi)).items())
    assert sorted(i.properties["esa_worldcover:product_version"] for i in items) == [
        "1.0.0",
        "2.0.0",
    ]
    assert L.worldcover_item(2020, aoi).properties["esa_worldcover:product_version"] == "1.0.0"


def test_native_asset_grid(item21) -> None:
    import planetary_computer

    with rasterio.open(planetary_computer.sign(item21).assets["map"].href) as r:
        assert r.dtypes[0] == "uint8" and r.nodata == 0 and r.crs.to_epsg() == 4326
        assert r.transform.a == pytest.approx(1 / 12000) and r.shape == (36000, 36000)


def test_s2_10m_grid_matches_adr_0015(fine) -> None:
    assert tuple(fine.shape) == (1001, 1001)
    assert (fine.transform.c, fine.transform.f) == (489180.0, 758070.0)
    assert str(fine.crs) == "EPSG:32644"
    coarse = T.nested_geobox(fine, 3)
    assert tuple(coarse.shape) == (334, 334)
    assert tuple(L.fine_for(coarse).shape) == (1002, 1002)


def test_odc_nearest_equals_rasterio_nearest(item21, fine) -> None:
    import planetary_computer

    da = L.load_worldcover(item21, fine)
    assert da.dtype == np.uint8 and da.shape == tuple(fine.shape)
    assert set(np.unique(da.values).tolist()) <= {0, *L.WC_CLASSES}
    with rasterio.open(planetary_computer.sign(item21).assets["map"].href) as src:
        ref = np.zeros(fine.shape, dtype=np.uint8)
        reproject(
            rasterio.band(src, 1),
            ref,
            dst_transform=fine.transform,
            dst_crs=str(fine.crs),
            resampling=Resampling.nearest,
        )
    assert (da.values != ref).mean() < 0.001  # the transform approximation may flip edge pixels


def test_tree_fraction_native_close_to_counts(item21, fine) -> None:
    coarse = T.nested_geobox(fine, 3)
    f = L.tree_fraction_native(item21, coarse)
    assert f.shape == tuple(coarse.shape) and np.nanmin(f) >= 0 and np.nanmax(f) <= 1
    cls = L.load_worldcover(item21, L.fine_for(coarse)).values
    c = L.tree_fraction(L.class_counts(cls, [L.TREE])[0], L.valid_counts(cls))
    assert abs(np.nanmean(f) - np.nanmean(c)) < 0.02


def test_fnf_item_covers_aoi(aoi, fine) -> None:
    item = L.fnf_item(2020, aoi)
    da = L.load_fnf(item, fine)
    assert da.dtype == np.uint8
    assert set(np.unique(da.values).tolist()) <= {0, *L.FNF_CLASSES}
    assert (da.values > 0).mean() > 0.99
