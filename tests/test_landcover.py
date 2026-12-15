"""Unit tests for highland.landcover on small synthetic class rasters (no network)."""

from __future__ import annotations

import numpy as np
import pytest

from highland import landcover as L


def _six() -> np.ndarray:
    a = np.full((6, 6), 30, dtype=np.uint8)
    a[:3, :3] = 10  # block (0,0): all tree
    a[:3, 3:] = [[10, 10, 20]] * 3  # block (0,1): 6 tree, 3 shrub
    a[3:, :3] = 0  # block (1,0): all no data
    a[3, 3:] = 10  # block (1,1): 3 tree, 6 grass
    return a


def test_class_counts_known_blocks() -> None:
    c = L.class_counts(_six(), codes=[10, 20, 30])
    assert c.dtype == np.uint8 and c.shape == (3, 2, 2)
    assert c[0].tolist() == [[9, 6], [0, 3]]
    assert c[1].tolist() == [[0, 3], [0, 0]]
    assert c[2].tolist() == [[0, 0], [0, 6]]
    v = L.valid_counts(_six())
    assert v.tolist() == [[9, 9], [0, 9]]


def test_tree_fraction_and_nodata() -> None:
    a = _six()
    tc = L.class_counts(a, [10])[0]
    vc = L.valid_counts(a)
    f = L.tree_fraction(tc, vc)
    assert f.dtype == np.float32
    assert f[0, 0] == 1.0 and f[0, 1] == pytest.approx(6 / 9) and f[1, 1] == pytest.approx(3 / 9)
    assert np.isnan(f[1, 0])  # no valid pixels


def test_padding_1001_grid() -> None:
    a = np.full((1001, 1001), 10, dtype=np.uint8)
    a[-1, :] = 30
    tc = L.class_counts(a, [10])[0]
    vc = L.valid_counts(a)
    assert tc.shape == vc.shape == (334, 334)
    assert vc[0, 0] == 9 and vc[-1, 0] == 6 and vc[-1, -1] == 4  # padding is no data, not a class
    assert tc[333, 0] == 3 and tc[333, 333] == 2  # row 1000 is grass; rows 999-1000 are valid
    f = L.tree_fraction(tc, vc)
    assert f[0, 0] == 1.0 and f[333, 0] == pytest.approx(3 / 6)
    assert np.isfinite(f).all()


@pytest.mark.parametrize(
    ("n", "any_", "maj", "all_"),
    [
        (0, False, False, False),
        (1, True, False, False),
        (4, True, False, False),
        (5, True, True, False),
        (8, True, True, False),
        (9, True, True, True),
    ],
)
def test_rules_full_cell(n: int, any_: bool, maj: bool, all_: bool) -> None:
    tc, vc = np.array([n]), np.array([9])
    assert L.tree_mask(tc, vc, "any")[0] == any_
    assert L.tree_mask(tc, vc, "majority")[0] == maj
    assert L.tree_mask(tc, vc, "all")[0] == all_
    # the documented minimum counts agree with the rules
    assert L.tree_mask(np.array([L.AGG_RULES["majority"]]), vc, "majority")[0]
    assert not L.tree_mask(np.array([L.AGG_RULES["majority"] - 1]), vc, "majority")[0]


def test_rules_partial_and_empty_cells() -> None:
    tc, vc = np.array([3, 2, 0, 6]), np.array([6, 4, 0, 6])
    assert L.tree_mask(tc, vc, "majority").tolist() == [
        False,
        False,
        False,
        True,
    ]  # 3/6 is not > half
    assert L.tree_mask(tc, vc, "all").tolist() == [False, False, False, True]
    assert L.tree_mask(tc, vc, "any").tolist() == [True, True, False, True]
    with pytest.raises(ValueError):
        L.tree_mask(tc, vc, "most")


def test_mode_class_ties() -> None:
    codes = [10, 20, 30]
    # 4 tree, 4 grass, 1 shrub; centre pixel (row 1, col 1) is grass -> grass wins
    a = np.array([[10, 10, 10], [10, 30, 30], [30, 30, 20]], dtype=np.uint8)
    cnt = L.class_counts(a, codes)
    assert cnt[:, 0, 0].tolist() == [4, 1, 4]
    assert L.mode_class(cnt, L.centre_class(a), codes)[0, 0] == 30
    # centre is tree -> tree wins the same tie
    b = a.copy()
    b[1, 1] = 10
    cnt = L.class_counts(b, codes)
    assert cnt[:, 0, 0].tolist() == [5, 1, 3]  # not a tie any more: 5 tree
    # centre is the shrub: 4-4-1 tie between tree and grass, lowest code wins
    c = np.array([[10, 10, 10], [10, 20, 30], [30, 30, 30]], dtype=np.uint8)
    cnt = L.class_counts(c, codes)
    assert cnt[:, 0, 0].tolist() == [4, 1, 4]
    assert L.mode_class(cnt, L.centre_class(c), codes)[0, 0] == 10
    # no valid pixel -> 0
    z = np.zeros((3, 3), dtype=np.uint8)
    assert L.mode_class(L.class_counts(z, codes), L.centre_class(z), codes)[0, 0] == 0


def test_aoi_weight_partial_polygon() -> None:
    inside = np.zeros((7, 7), dtype=bool)
    inside[:3, :3] = True  # full cell
    inside[:3, 3:6] = np.eye(3, dtype=bool)  # 3 of 9
    inside[6, 6] = True  # one pixel in a padded cell
    w = L.aoi_weight_30m(inside)
    assert w.shape == (3, 3) and w.dtype == np.float32
    assert w[0, 0] == 1.0 and w[0, 1] == pytest.approx(3 / 9) and w[2, 2] == pytest.approx(1 / 9)
    assert w[1, 1] == 0.0


def test_class_shares_sum_and_nodata() -> None:
    a = np.array([[10, 10, 30], [30, 0, 40]], dtype=np.uint8)
    w = np.array([[1, 1, 1], [0.5, 1, 1]])
    s = L.class_shares(a, w)
    valid = s[s.code != 0]
    assert valid.share.sum() == pytest.approx(1.0)
    assert valid.set_index("code").weight_sum.to_dict() == {10: 2.0, 30: 1.5, 40: 1.0}
    nod = s[s.code == 0].iloc[0]
    assert nod.weight_sum == 1.0 and nod.share == pytest.approx(1 / 5.5)
    assert set(valid.name) == {"tree cover", "grassland", "cropland"}


def test_crosstab_marginals_equal_shares() -> None:
    rng = np.random.default_rng(0)
    a = rng.choice([10, 30, 40], size=(20, 20)).astype(np.uint8)
    b = rng.choice([10, 30, 50], size=(20, 20)).astype(np.uint8)
    w = rng.random((20, 20))
    x = L.crosstab_shares(a, b, w)
    assert x.to_numpy().sum() == pytest.approx(1.0)
    sa = L.class_shares(a, w).set_index("code").share
    for code, v in x.sum(axis=1).items():  # all pixels valid in both, so marginals are the shares
        assert v == pytest.approx(sa[code])
    b0 = b.copy()
    b0[0, :] = 0  # code 0 in one raster drops the pixel from both marginals
    x0 = L.crosstab_shares(a, b0, w)
    assert x0.to_numpy().sum() == pytest.approx(1.0)


# ---- loaders (offline) ----------------------------------------------------------------------


def _fake_item(id_: str, version: str | None, href: str = "file:///none.tif"):
    import pystac

    props = {"esa_worldcover:product_version": version} if version else {}
    props["start_datetime"] = "2021-01-01T00:00:00Z"  # datetime stays null, as on PC
    props["end_datetime"] = "2021-12-31T23:59:59Z"
    item = pystac.Item(id_, None, None, None, props)
    item.add_asset("map", pystac.Asset(href=href))
    return item


def test_worldcover_version_filter() -> None:
    a, b = _fake_item("v100", "1.0.0"), _fake_item("v200", "2.0.0")
    assert L.select_by_version([b, a], 2020).id == "v100"
    assert L.select_by_version([b, a], 2021).id == "v200"
    with pytest.raises(RuntimeError):
        L.select_by_version([a], 2021)  # zero matches
    with pytest.raises(RuntimeError):
        L.select_by_version([a, _fake_item("dup", "1.0.0")], 2020)  # two matches
    with pytest.raises(RuntimeError):
        L.select_by_version([_fake_item("x", None)], 2020)


def test_fine_for_nests_and_roundtrips() -> None:
    from affine import Affine
    from odc.geo.geobox import GeoBox

    coarse = GeoBox((334, 334), Affine(30.0, 0, 489180.0, 0, -30.0, 758070.0), "EPSG:32644")
    fine = L.fine_for(coarse)
    assert tuple(fine.shape) == (1002, 1002)
    assert (
        fine.transform.a == 10.0 and fine.transform.c == 489180.0 and fine.transform.f == 758070.0
    )
    assert str(fine.crs) == "EPSG:32644"


def test_tree_fraction_native_matches_counts_on_nested_grid(tmp_path) -> None:
    import rasterio
    from affine import Affine
    from odc.geo.geobox import GeoBox

    rng = np.random.default_rng(1)
    native = rng.choice([0, 10, 20, 30], size=(30, 36), p=[0.1, 0.4, 0.2, 0.3]).astype(np.uint8)
    tr = Affine(1 / 12000, 0, 80.9, 0, -1 / 12000, 6.9)
    path = tmp_path / "wc.tif"
    with rasterio.open(
        path, "w", driver="GTiff", height=30, width=36, count=1, dtype="uint8",
        crs="EPSG:4326", transform=tr, nodata=0,
    ) as dst:  # fmt: skip
        dst.write(native, 1)
    coarse = GeoBox((10, 12), Affine(3 / 12000, 0, 80.9, 0, -3 / 12000, 6.9), "EPSG:4326")
    item = _fake_item("local", "2.0.0", href=str(path))
    got = L.tree_fraction_native(item, coarse)
    want = L.tree_fraction(L.class_counts(native, [10])[0], L.valid_counts(native))
    assert got.dtype == np.float32 and got.shape == want.shape
    both_nan = np.isnan(got) & np.isnan(want)
    assert np.allclose(got[~both_nan], want[~both_nan], atol=1e-5)
    assert (np.isnan(got) == np.isnan(want)).all()


# ---- run helpers (offline) ------------------------------------------------------------------


def test_weighted_quantile_and_class_by_band() -> None:
    from highland import landcover_run as R

    x = np.arange(10, dtype=float)
    assert R.weighted_quantile(x, np.ones(10), [0.0, 1.0]).tolist() == [0.0, 9.0]
    assert R.weighted_quantile(x, np.r_[np.zeros(5), np.ones(5)], [0.0])[0] == 5.0
    cls = np.array([[10, 10], [30, 30]], dtype=np.uint8)
    v = np.array([[1.0, 2.0], [3.0, 4.0]])
    t = R.class_by_band(cls, v, np.ones((2, 2)), [1.0, 2.5, 4.0], "elev")
    first = t[t.band_lo == 1.0].set_index("code").share
    assert first[10] == 1.0 and 30 not in first.index
    second = t[t.band_lo == 2.5].set_index("code").share
    assert second[30] == pytest.approx(1.0)  # 3.0 and 4.0 (upper edge included in the last band)


def test_long_table_roundtrip() -> None:
    from highland import landcover_run as R

    x = L.crosstab_shares(np.array([[10, 30]], np.uint8), np.array([[10, 10]], np.uint8))
    lt = R.long_table(x, year=1)
    assert lt.share.sum() == pytest.approx(1.0) and set(lt.columns) >= {
        "row_code",
        "col_code",
        "year",
    }


def _write_native(path, native: np.ndarray, lon0: float, lat0: float) -> None:
    import rasterio
    from affine import Affine

    with rasterio.open(
        path, "w", driver="GTiff", height=native.shape[0], width=native.shape[1], count=1,
        dtype="uint8", crs="EPSG:4326", transform=Affine(1 / 12000, 0, lon0, 0, -1 / 12000, lat0),
        nodata=0,
    ) as dst:  # fmt: skip
        dst.write(native, 1)


def test_tree_fraction_native_half_pixel_shift(tmp_path) -> None:
    """A target grid shifted by half a native pixel averages two columns: tree / valid = 0.5."""
    from affine import Affine
    from odc.geo.geobox import GeoBox

    native = np.tile(np.array([10, 30], dtype=np.uint8), (24, 20))  # columns alternate tree / grass
    _write_native(tmp_path / "wc.tif", native, 80.9, 6.9)
    px = 1 / 12000
    shifted = GeoBox((8, 10), Affine(px, 0, 80.9 + 4.5 * px, 0, -px, 6.9 - 4.0 * px), "EPSG:4326")
    got = L.tree_fraction_native(_fake_item("shift", "2.0.0", str(tmp_path / "wc.tif")), shifted)
    assert np.allclose(got, 0.5, atol=1e-4)
    # a quarter-pixel shift gives 0.75 / 0.25 on alternating columns (known area weights)
    q = GeoBox((8, 10), Affine(px, 0, 80.9 + 4.25 * px, 0, -px, 6.9 - 4.0 * px), "EPSG:4326")
    g = L.tree_fraction_native(_fake_item("q", "2.0.0", str(tmp_path / "wc.tif")), q)
    assert np.allclose(g[:, 0::2], 0.75, atol=1e-4) and np.allclose(g[:, 1::2], 0.25, atol=1e-4)


def test_tree_fraction_native_reprojected_edge(tmp_path) -> None:
    """On a 30 m UTM grid a vertical tree / grass edge gives the area share of each cell."""
    from affine import Affine
    from odc.geo.geobox import GeoBox
    from pyproj import Transformer

    lon0, lat0 = 80.95, 6.82
    native = np.full((120, 120), 30, dtype=np.uint8)
    native[:, :60] = 10  # tree west of lon0 + 60 px
    _write_native(tmp_path / "wc.tif", native, lon0, lat0)
    tf = Transformer.from_crs("EPSG:4326", "EPSG:32644", always_xy=True)
    x_edge, y_mid = tf.transform(lon0 + 60 / 12000, lat0 - 60 / 12000)
    x_left = x_edge - 315.0  # the edge falls in the middle of cell 10
    gb = GeoBox((20, 20), Affine(30.0, 0, x_left, 0, -30.0, y_mid + 300), "EPSG:32644")
    got = L.tree_fraction_native(_fake_item("utm", "2.0.0", str(tmp_path / "wc.tif")), gb)
    left = x_left + 30.0 * np.arange(20)
    want = np.clip((x_edge - left) / 30.0, 0.0, 1.0)
    assert np.isfinite(got).all()
    assert np.abs(got - want[None, :]).max() < 0.05
    assert abs(got[:, 10] - 0.5).max() < 0.05  # a nearest-style read would give 0 or 1 here


def test_fnf_year_and_coding_guards() -> None:
    with pytest.raises(ValueError, match="not supported"):
        L.fnf_item(2016, None)  # no network needed: rejected before the search
    item = _fake_item("old", None, "https://x/alos_fnf_mosaic/N07E080_16_C_F02DAR.tif")
    item.assets["C"] = item.assets["map"]
    with pytest.raises(ValueError, match="4-class"):
        L.load_fnf(item, None)
