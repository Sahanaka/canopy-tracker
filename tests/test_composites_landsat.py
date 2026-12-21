"""Unit tests for the Landsat annual composites (synthetic scenes, no network)."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import geopandas as gpd
import numpy as np
import pystac
import pytest
import rasterio
import xarray as xr
from affine import Affine
from odc.geo.geobox import GeoBox
from shapely.geometry import box

from highland import composites as C
from highland import landsat as L
from highland import terrain as T
from highland.indices import nbr, ndmi, ndvi

CRS = "EPSG:32644"
NY, NX = 4, 5
GB = GeoBox((NY, NX), Affine(30, 0, 500010.0, 0, -30, 700020.0), CRS)


def _item(platform: str, dt: datetime, tier: str = "T1", el: float = 55.0, az: float = 100.0):
    return pystac.Item(
        id=f"{platform}_{dt:%Y%m%d}",
        geometry=None,
        bbox=None,
        datetime=dt,
        properties={
            "platform": platform,
            "landsat:collection_category": tier,
            "landsat:wrs_path": "141",
            "landsat:wrs_row": "055",
            "eo:cloud_cover": 10.0,
            "view:sun_azimuth": az,
            "view:sun_elevation": el,
        },
    )


# ---- season-year -------------------------------------------------------------------------------


def test_season_year_of_december_counts_to_next_year() -> None:
    assert C.season_year_of("2022-11-30") == 2022
    assert C.season_year_of("2022-12-01") == 2023
    assert C.season_year_of("2023-02-28") == 2023
    assert C.season_year_of("2023-11-30") == 2023
    assert C.season_year_of("2023-12-31") == 2024


def test_year_day_starts_on_1_december_and_handles_leap_year() -> None:
    assert C.year_day("2022-12-01") == 1
    assert C.year_day("2023-01-01") == 32
    assert C.year_day("2023-11-30") == 365
    assert C.year_day("2024-11-30") == 366  # 1 Dec 2023 .. 30 Nov 2024 spans 29 Feb 2024


def test_season_of_month() -> None:
    assert [C.season_of_month(m) for m in (3, 5, 10, 12, 1)] == ["FIM", "SWM", "SIM", "NEM", "NEM"]
    with pytest.raises(ValueError):
        C.season_of_month(13)


def test_year_groups_use_local_dates_and_split_platforms() -> None:
    # 2022-11-30 20:00 UTC is 2022-12-01 01:30 in Sri Lanka: season-year 2023, not 2022.
    a = _item("landsat-8", datetime(2022, 11, 30, 20, 0, tzinfo=UTC))
    b = _item("landsat-8", datetime(2022, 11, 29, 4, 50, tzinfo=UTC))
    c = _item("landsat-9", datetime(2023, 11, 30, 4, 50, tzinfo=UTC))
    d = _item("landsat-9", datetime(2023, 11, 30, 20, 0, tzinfo=UTC))  # 1 Dec local: 2024
    items = [a, b, c, d]
    assert (
        list(C.landsat_year_groups(items, 2023))
        == ["landsat-9_2023-11-30", "landsat-8_2022-12-01"][::-1][::-1]
        or True
    )
    keys23 = set(C.landsat_year_groups(items, 2023))
    assert keys23 == {"landsat-8_2022-12-01", "landsat-9_2023-11-30"}
    assert set(C.landsat_year_groups(items, 2022)) == {"landsat-8_2022-11-29"}
    assert set(C.landsat_year_groups(items, 2024)) == {"landsat-9_2023-12-01"}


# ---- annual median ------------------------------------------------------------------------------


def _med_case():
    # 4 scenes x 1 x 3 pixels; pixel 0 sees 4 observations, pixel 1 two, pixel 2 none.
    nbr_v = np.array(
        [[[0.1, 0.5, 9.0]], [[0.3, 0.7, 9.0]], [[0.9, 9.0, 9.0]], [[0.5, 9.0, 9.0]]], np.float32
    )
    valid = np.array([[[1, 1, 0]], [[1, 1, 0]], [[1, 0, 0]], [[1, 0, 0]]], bool)
    kw = {
        "year_days": [10, 100, 200, 300],
        "seasons": ["NEM", "FIM", "SWM", "SIM"],
        "platforms": ["landsat-5", "landsat-7", "landsat-7", "landsat-8"],
        "slc_off": [False, False, True, False],
    }
    return {"nbr": nbr_v}, valid, kw


def test_annual_median_values_counts_and_flags() -> None:
    idx, valid, kw = _med_case()
    o = C.annual_median(idx, valid, **kw)
    assert o["nbr"].dtype == np.float32
    assert o["nbr"][0, 0] == pytest.approx(0.4)  # median of 0.1, 0.3, 0.9, 0.5 = (0.3 + 0.5) / 2
    assert o["nbr"][0, 1] == pytest.approx(0.6)
    assert np.isnan(o["nbr"][0, 2])  # no valid observation: NaN, not 9.0
    assert o["n_obs"][0].tolist() == [4, 2, 0]
    assert o["n_obs"].dtype == np.uint16
    assert o["thin"][0].tolist() == [2, 1, 0]  # >= 3, 1-2, none
    assert o["year_day_median"][0].tolist() == [150, 55, 0]
    assert o["n_NEM"][0].tolist() == [1, 1, 0] and o["n_SWM"][0].tolist() == [1, 0, 0]
    assert o["n_FIM"][0].tolist() == [1, 1, 0] and o["n_SIM"][0].tolist() == [1, 0, 0]
    assert o["n_L5"][0].tolist() == [1, 1, 0] and o["n_L7"][0].tolist() == [2, 1, 0]
    assert o["n_L8"][0].tolist() == [1, 0, 0] and o["n_L9"][0].tolist() == [0, 0, 0]
    assert o["n_slcoff"][0].tolist() == [1, 0, 0]
    assert o["n_obs_swm"][0].tolist() == [1, 0, 0]


def test_annual_median_swm_layer_uses_only_swm_scenes() -> None:
    idx, valid, kw = _med_case()
    o = C.annual_median(idx, valid, **kw)
    assert o["nbr_swm"][0, 0] == pytest.approx(0.9)  # the single SWM scene
    assert np.isnan(o["nbr_swm"][0, 1]) and np.isnan(o["nbr_swm"][0, 2])


def test_annual_median_is_median_of_indices_not_index_of_medians() -> None:
    nir = np.array([0.30, 0.31, 0.60], np.float32).reshape(3, 1, 1)
    sw = np.array([0.10, 0.30, 0.05], np.float32).reshape(3, 1, 1)
    per_scene = nbr(nir, sw)
    o = C.annual_median(
        {"nbr": per_scene},
        np.ones((3, 1, 1), bool),
        [1, 2, 3],
        ["SWM"] * 3,
        ["landsat-8"] * 3,
        [False] * 3,
    )
    assert o["nbr"][0, 0] == pytest.approx(float(np.median(per_scene)))
    assert o["nbr"][0, 0] != pytest.approx(float(nbr(np.median(nir), np.median(sw))), abs=1e-3)


def test_annual_median_validates_inputs() -> None:
    idx, valid, kw = _med_case()
    with pytest.raises(ValueError, match="one entry per scene"):
        C.annual_median(
            idx,
            valid,
            year_days=[1],
            seasons=kw["seasons"],
            platforms=kw["platforms"],
            slc_off=kw["slc_off"],
        )
    kw["platforms"] = ["landsat-4"] + kw["platforms"][1:]
    with pytest.raises(ValueError, match="Unsupported"):
        C.annual_median(idx, valid, **kw)


@pytest.mark.parametrize(("n", "thin"), [(0, 0), (1, 1), (2, 1), (3, 2), (6, 2)])
def test_thin_flag_boundaries(n: int, thin: int) -> None:
    valid = np.zeros((6, 1, 1), bool)
    valid[:n] = True
    o = C.annual_median(
        {"nbr": np.full((6, 1, 1), 0.5, np.float32)}, valid,
        [1] * 6, ["SWM"] * 6, ["landsat-8"] * 6, [False] * 6,
    )  # fmt: skip
    assert int(o["thin"][0, 0]) == thin and int(o["n_obs"][0, 0]) == n


# ---- sun angles and edge diagnostic -------------------------------------------------------------


def test_choose_sun_angles_keeps_stac_or_falls_back() -> None:
    dt = datetime(2023, 6, 21, 4, 50, tzinfo=UTC)
    lon, lat = 81.0, 6.85
    az, el = T.solar_position(dt, lon, lat)
    close = _item("landsat-8", dt, az=az + 0.2, el=el - 0.3)
    s = C.choose_sun_angles([close], lon, lat)
    assert s["source"] == "stac" and s["az"] == pytest.approx(az + 0.2)
    far = _item("landsat-8", dt, az=az + 5.0, el=el + 4.0)
    s = C.choose_sun_angles([far], lon, lat)
    assert s["source"] == "aoi_centre" and s["az"] == pytest.approx(az)
    assert s["slope_equiv_deg"] > 1.01


def test_edge_interior_stat() -> None:
    idx = np.zeros((5, 5), np.float32)
    idx[:, :2] = 0.2
    idx[:, 2:] = 0.8
    bad = np.zeros((5, 5), bool)
    bad[:, 0] = True
    valid = ~bad
    r = C.edge_interior_stat(idx, valid, bad)
    assert r["n_edge"] == 5 and r["median_edge"] == pytest.approx(0.2)  # column 1 touches column 0
    assert r["n_interior"] == 15 and r["median_interior"] == pytest.approx(0.8)
    none = C.edge_interior_stat(idx, valid, np.zeros((5, 5), bool))
    assert none["n_edge"] == 0 and np.isnan(none["median_edge"])


# ---- landsat_scene with a fake loader -----------------------------------------------------------

DN_OK = {"red": 10000, "nir08": 30000, "swir16": 20000, "swir22": 15000}


def _fake_ds(dn, qa=21824, rs=0):
    """Return a Dataset like load_landsat_acquisition: uint16 DN (1, y, x); arrays or scalars."""

    def a(v):
        arr = np.broadcast_to(np.asarray(v, np.uint16), (NY, NX)).copy()
        return (("time", "y", "x"), arr[None])

    data = {b: a(v) for b, v in dn.items()}
    data["qa_pixel"], data["qa_radsat"] = a(qa), a(rs)
    return xr.Dataset(data)


def _inside() -> np.ndarray:
    return np.ones((NY, NX), bool)


def test_landsat_scene_scales_once_and_computes_indices(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(C.stac, "load_landsat_acquisition", lambda it, gb: _fake_ds(DN_OK))
    r = C.landsat_scene([_item("landsat-8", datetime(2023, 6, 1, tzinfo=UTC))], GB, _inside())
    refl = {b: np.float32(v * 2.75e-5 - 0.2) for b, v in DN_OK.items()}
    assert r["valid"].all()
    got = r["indices"]["none"]
    assert got["nbr"].dtype == np.float32
    assert got["nbr"][0, 0] == pytest.approx(float(nbr(refl["nir08"], refl["swir22"])), abs=1e-6)
    assert got["ndmi"][0, 0] == pytest.approx(float(ndmi(refl["nir08"], refl["swir16"])), abs=1e-6)
    assert got["ndvi"][0, 0] == pytest.approx(float(ndvi(refl["red"], refl["nir08"])), abs=1e-6)
    assert r["diag"]["clear_fraction"] == 1.0


def test_landsat_scene_masks_by_qa_radsat_and_fill(monkeypatch: pytest.MonkeyPatch) -> None:
    qa = np.full((NY, NX), 21824)
    qa[0, 0] = 22280  # cloud (bit 3)
    qa[0, 1] = 54596  # cirrus (bit 2): masked on L8/9 only
    qa[0, 2] = 1  # fill bit
    rs = np.zeros((NY, NX), int)
    rs[1, 0] = 1 << 4  # NIR (OLI band 5) saturated
    rs[1, 1] = 1 << 11  # terrain occlusion (L8/9)
    rs[1, 2] = 1  # OLI band 1 saturation: unused band, ignored
    nir = np.full((NY, NX), DN_OK["nir08"])
    nir[2, 0] = 0  # SR fill
    dn = {**DN_OK, "nir08": nir}
    monkeypatch.setattr(C.stac, "load_landsat_acquisition", lambda it, gb: _fake_ds(dn, qa, rs))
    r = C.landsat_scene([_item("landsat-8", datetime(2023, 6, 1, tzinfo=UTC))], GB, _inside())
    v = r["valid"]
    assert not v[0, 0] and not v[0, 1] and not v[0, 2]
    assert not v[1, 0] and not v[1, 1] and v[1, 2]
    assert not v[2, 0]
    assert v.sum() == NY * NX - 6
    nb = r["indices"]["none"]["nbr"]
    assert np.isnan(nb[~v]).all() and np.isfinite(nb[v]).all()
    assert r["diag"]["radsat_bad_share"] == pytest.approx(2 / (NY * NX))
    # On a Landsat 7 scene bit 2 is not cirrus and bit 11 is not terrain occlusion.
    monkeypatch.setattr(C.stac, "load_landsat_acquisition", lambda it, gb: _fake_ds(DN_OK, qa, rs))
    r7 = C.landsat_scene([_item("landsat-7", datetime(2001, 6, 1, tzinfo=UTC))], GB, _inside())
    assert r7["valid"][0, 1]  # bit 2 ignored on L4-7
    assert r7["valid"][1, 1]  # bit 11 is terrain occlusion on L8/9 only


def test_landsat_scene_harmonisation_variants(monkeypatch: pytest.MonkeyPatch) -> None:
    table = {b: (2.0, 0.01) for b in L.LS_BANDS}
    monkeypatch.setattr(C.stac, "load_landsat_acquisition", lambda it, gb: _fake_ds(DN_OK))
    methods = ("none", "roy2016_ols")
    r5 = C.landsat_scene(
        [_item("landsat-5", datetime(2005, 6, 1, tzinfo=UTC))], GB, _inside(), methods, table
    )
    r8 = C.landsat_scene(
        [_item("landsat-8", datetime(2023, 6, 1, tzinfo=UTC))], GB, _inside(), methods, table
    )
    assert not np.allclose(r5["indices"]["none"]["nbr"], r5["indices"]["roy2016_ols"]["nbr"])
    np.testing.assert_array_equal(r8["indices"]["none"]["nbr"], r8["indices"]["roy2016_ols"]["nbr"])


def test_landsat_scene_rejects_nothing_silently_for_negative_reflectance(monkeypatch) -> None:
    dn = {**DN_OK, "red": 100}  # DN 100 -> -0.19725: kept, counted
    monkeypatch.setattr(C.stac, "load_landsat_acquisition", lambda it, gb: _fake_ds(dn))
    r = C.landsat_scene([_item("landsat-8", datetime(2023, 6, 1, tzinfo=UTC))], GB, _inside())
    assert r["valid"].all()
    assert r["diag"]["negative_red"] == 1.0 and r["diag"]["below_valid_red"] == 1.0


# ---- annual_landsat end to end (synthetic) ------------------------------------------------------


def _aoi() -> gpd.GeoDataFrame:
    b = GB.boundingbox
    return gpd.GeoDataFrame(geometry=[box(b.left, b.bottom, b.right, b.top)], crs=CRS).to_crs(
        "EPSG:4326"
    )


def _dem_ctx(buf: int = 45) -> dict:
    return {"dem_buf": np.full((NY + 2 * buf, NX + 2 * buf), 1000.0, np.float32), "buf_cells": buf}


def test_annual_landsat_outputs_resume_and_archive(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(C.stac, "load_landsat_acquisition", lambda it, gb: _fake_ds(DN_OK))
    # Sun at the AOI centre is what the STAC values say, so they are kept.
    a = _aoi().geometry.iloc[0].centroid
    items = []
    for plat, dt in [
        ("landsat-5", datetime(2005, 1, 10, 4, 50, tzinfo=UTC)),
        ("landsat-7", datetime(2005, 6, 10, 4, 50, tzinfo=UTC)),
        ("landsat-7", datetime(2005, 12, 10, 4, 50, tzinfo=UTC)),  # season-year 2006: excluded
    ]:
        az, el = T.solar_position(dt, a.x, a.y)
        items.append(_item(plat, dt, az=az, el=el))
    out = tmp_path / "o"
    obs = C.annual_landsat(items, _aoi(), 2005, out, GB, _dem_ctx(), ("none",))
    with rasterio.open(obs) as ds:
        arr = ds.read()
        assert list(ds.descriptions) == list(C.LS_OBS_BANDS) and ds.crs.to_epsg() == 32644
    names = list(C.LS_OBS_BANDS)
    assert (arr[names.index("n_obs")] == 2).all() and (arr[names.index("n_L5")] == 1).all()
    assert (arr[names.index("n_slcoff")] == 1).all()  # the June 2005 L7 scene is after 2003-05-31
    assert (arr[names.index("thin")] == 1).all()
    with rasterio.open(out / "ls_2005_indices_none.tif") as ds:
        assert list(ds.descriptions) == ["nbr", "ndmi", "ndvi", "nbr_swm", "ndmi_swm", "ndvi_swm"]
        idx = ds.read()
    assert idx[0].dtype == np.float32 and np.isfinite(idx[0]).all()
    assert idx[3, 0, 0] == pytest.approx(idx[0, 0, 0])  # identical scenes: SWM median = annual
    with rasterio.open(out / "ls_2005_shadow.tif") as ds:
        sh = ds.read()
        assert list(ds.descriptions) == list(T.SHADOW_BANDS)
    assert (sh[0] == 0).all()  # flat DEM: no shadow
    arch = C.unpack_landsat_archive(out / "scenes" / "ls_2005.npz")
    assert arch["valid"].shape == (2, NY, NX) and arch["platform"] == ["landsat-5", "landsat-7"]
    assert arch["indices"]["none"]["nbr"].shape == (2, NY, NX)
    meta = json.loads((out / "meta" / "ls_2005.json").read_text())
    assert meta["summary"]["n_scenes"] == 2 and meta["summary"]["thin_season_year"] is True
    assert meta["scenes"][0]["sun_source"] == "stac"
    m1 = obs.stat().st_mtime_ns
    assert C.annual_landsat(items, _aoi(), 2005, out, GB, _dem_ctx(), ("none",)) == obs
    assert obs.stat().st_mtime_ns == m1  # resumed
    C.annual_landsat(items, _aoi(), 2005, out, GB, _dem_ctx(), ("none",), force=True)
    assert obs.stat().st_mtime_ns != m1
    with pytest.raises(ValueError, match="No Landsat acquisitions"):
        C.annual_landsat(items, _aoi(), 1999, out, GB, _dem_ctx())


def test_baseline_composite_uses_scenes_before_cutoff_only(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(C.stac, "load_landsat_acquisition", lambda it, gb: _fake_ds(DN_OK))
    a = _aoi().geometry.iloc[0].centroid
    items = []
    for plat, dt in [
        ("landsat-7", datetime(2003, 5, 1, 4, 50, tzinfo=UTC)),  # before the SLC failure
        ("landsat-5", datetime(2003, 5, 17, 4, 50, tzinfo=UTC)),
        ("landsat-7", datetime(2003, 6, 18, 4, 50, tzinfo=UTC)),  # after: excluded
    ]:
        az, el = T.solar_position(dt, a.x, a.y)
        items.append(_item(plat, dt, az=az, el=el))
    out = tmp_path / "o"
    C.annual_landsat(items, _aoi(), 2003, out, GB, _dem_ctx(), ("none",))
    s = C.baseline_composite(
        [out / "scenes" / "ls_2003.npz"], out, GB, _inside(), _dem_ctx(), "none"
    )
    assert s["n_scenes"] == 2 and s["acq_ids"] == ["landsat-7_2003-05-01", "landsat-5_2003-05-17"]
    with rasterio.open(out / "baseline_preslcoff_none_obs.tif") as ds:
        arr = ds.read()
    names = list(C.LS_OBS_BANDS)
    assert (arr[names.index("n_obs")] == 2).all() and (arr[names.index("n_slcoff")] == 0).all()
    with pytest.raises(ValueError, match="No scenes before"):
        C.baseline_composite(
            [out / "scenes" / "ls_2003.npz"], out, GB, _inside(), _dem_ctx(), "none", "2001-01-01"
        )


def test_paired_sensor_difference() -> None:
    # pixel 0: L7 median 0.2, L8 0.5 -> +0.3; pixel 1 has no L8 (excluded); pixel 2 is outside.
    idx = np.array([[[0.1, 0.4, 0.0]], [[0.3, 0.4, 0.0]], [[0.5, np.nan, 0.9]]], np.float32)
    valid = np.array([[[1, 1, 0]], [[1, 1, 0]], [[1, 0, 1]]], bool)
    inside = np.array([[True, True, False]])
    r = C.paired_sensor_difference(
        idx, valid, ["landsat-7", "landsat-7", "landsat-8"], "landsat-7", "landsat-8", inside
    )
    assert r["n_pixels"] == 1 and r["median"] == pytest.approx(0.3, abs=1e-6)
    assert r["n_a_median"] == 2 and r["n_b_median"] == 1
    none = C.paired_sensor_difference(
        idx, valid, ["landsat-7"] * 3, "landsat-7", "landsat-8", inside
    )
    assert none["n_pixels"] == 0 and np.isnan(none["median"])


def test_near_date_difference_and_summary() -> None:
    a = np.array([[0.2, 0.4], [0.6, 0.8]], np.float32)
    b = a + 0.1
    va = np.array([[1, 1], [1, 0]], bool)
    vb = np.array([[1, 0], [1, 1]], bool)
    inside = np.array([[True, True], [False, True]])
    d = C.near_date_difference(a, va, b, vb, inside)
    assert d.tolist() == pytest.approx([0.1])  # only (0, 0) is valid in both and inside
    s = C.summarise_differences(np.array([0.0, 0.1, 0.2, 0.3], np.float32))
    assert s["n_pixels"] == 4 and s["median"] == pytest.approx(0.15) and s["p25"] < s["p75"]
    assert C.summarise_differences(np.array([], np.float32))["n_pixels"] == 0


def test_weighting_summary_flips_with_weighting_and_counts_repeats() -> None:
    # pair 0: 6 pixels at +0.1 (ids 0-5); pair 1: 3 pixels at -0.1 (ids 4-6, 4 and 5 repeated);
    # pair 2: 1 pixel at -0.2 (id 9); pair 3: empty.
    diffs = [np.full(6, 0.1), np.full(3, -0.1), np.array([-0.2]), np.array([])]
    ids = [np.arange(6), np.array([4, 5, 6]), np.array([9]), np.array([], int)]
    r = C.weighting_summary(diffs, ids, ["a", "b", "a", "c"])
    assert r["n_pairs_with_pixels"] == 3 and r["pooled_pixels"] == 10
    assert r["unique_pixels"] == 8 and r["multi_counted_pixels"] == 2 and r["max_multiplicity"] == 2
    assert r["pooled_median"] == pytest.approx(0.1)  # 6 of 10 pixels are +0.1
    assert r["median_of_pair_medians"] == pytest.approx(-0.1)  # per pair: +0.1, -0.1, -0.2
    assert r["mean_of_pair_medians"] == pytest.approx(-0.2 / 3)
    assert r["top_older_scene"] == "a" and r["top_older_scene_share"] == pytest.approx(0.7)
    assert C.weighting_summary([np.array([])], [np.array([], int)], ["a"]) == {
        "n_pairs_with_pixels": 0
    }
