"""Network tests: odc-stac returns raw Landsat DN, equal to a rasterio read (M1.5 Step 0)."""

from __future__ import annotations

import numpy as np
import pytest
import rasterio
from rasterio.windows import from_bounds

from highland import landsat as L
from highland import stac
from highland.aoi import default_aoi_path, load_aoi
from highland.masking import qa_clear

pytestmark = pytest.mark.network

# One acquisition per sensor state; dates are in the cached search of docs/plans/M1.5.md.
CASES = {
    "L5": ("landsat-5", "2005-09-25"),
    "L7_slc_on": ("landsat-7", "2001-12-11"),
    "L7_slc_off": ("landsat-7", "2008-12-30"),
    "L8": ("landsat-8", "2023-10-29"),
    "L9": ("landsat-9", "2023-11-06"),
}


@pytest.fixture(scope="module")
def aoi():
    path = default_aoi_path()
    if not path.exists():
        pytest.skip(f"AOI file {path} not found")
    return load_aoi(path)


@pytest.fixture(scope="module")
def items(aoi):
    its = stac.search_items(stac.LANDSAT_COLLECTION, aoi, "2000-01-01", "2023-12-31")
    return stac.filter_tier(its)[0]


def test_grid_is_adr_0017(aoi, items) -> None:
    gb = stac.aoi_geobox(aoi, items, "landsat")
    assert tuple(gb.shape) == (335, 334)
    t = gb.transform
    assert (t.c, t.f, t.a, t.e) == (489165.0, 758085.0, 30.0, -30.0)
    assert str(gb.crs) == "EPSG:32644"


@pytest.mark.parametrize("name", list(CASES))
def test_odc_equals_rasterio_raw_dn(name, aoi, items) -> None:
    import planetary_computer

    platform, day = CASES[name]
    grp = stac.acquisition_groups(items, "landsat")[f"{platform}_{day}"]
    gb = stac.aoi_geobox(aoi, items, "landsat")
    ds = stac.load_landsat_acquisition(grp, gb).compute()
    with rasterio.open(planetary_computer.sign(grp[0]).assets["red"].href) as src:
        win = from_bounds(*gb.boundingbox.bbox, src.transform).round()
        raw = src.read(1, window=win, boundless=True, fill_value=0)
    got = ds["red"].isel(time=0).values
    assert got.dtype == np.uint16  # no scale or offset applied by odc-stac
    np.testing.assert_array_equal(got, raw)
    refl = L.sr_dn_to_reflectance(got)
    ok = got > 0
    np.testing.assert_allclose(
        refl[ok], got[ok].astype(np.float64) * 2.75e-5 - 0.2, rtol=0, atol=2e-6
    )
    assert np.isnan(refl[~ok]).all()
    # Fill in SR is fill (bit 0) in QA_PIXEL.
    qa = ds["qa_pixel"].isel(time=0).values
    assert not qa_clear(qa, platform)[~ok].any()
    if name == "L7_slc_off":
        assert (~ok).sum() > 1000  # the SLC-off gaps are fill
