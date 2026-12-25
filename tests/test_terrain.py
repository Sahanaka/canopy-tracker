"""Offline tests for highland.terrain on synthetic surfaces."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from affine import Affine
from odc.geo.geobox import GeoBox

from highland import terrain as T

RES = 30.0


def plane(p: float, q: float, shape: tuple[int, int] = (9, 11), z0: float = 1000.0) -> np.ndarray:
    """z = z0 + p*x_east + q*y_north on a 30 m grid, rows north to south."""
    ny, nx = shape
    x = (np.arange(nx) * RES)[None, :]
    y = ((ny - 1 - np.arange(ny)) * RES)[:, None]
    return (z0 + p * x + q * y).astype(np.float64)


@pytest.mark.parametrize("p,q", [(0.3, 0.0), (0.0, -0.7), (0.25, 0.4), (-1.0, 0.5)])
def test_slope_on_plane(p: float, q: float) -> None:
    s = T.slope_deg(plane(p, q), RES)
    assert np.allclose(s[1:-1, 1:-1], np.degrees(np.arctan(np.hypot(p, q))), atol=1e-5)


@pytest.mark.parametrize(
    "p,q,expected",
    [
        (-0.5, 0.0, 90.0),  # descends to the east
        (0.5, 0.0, 270.0),  # descends to the west
        (0.0, 0.5, 180.0),  # rises to the north, descends south
        (0.0, -0.5, 0.0),  # descends north
        (-0.5, -0.5, 45.0),
        (-0.5, 0.5, 135.0),
        (0.5, 0.5, 225.0),
        (0.5, -0.5, 315.0),
    ],
)
def test_aspect_on_plane(p: float, q: float, expected: float) -> None:
    a = T.aspect_deg(plane(p, q), RES)
    assert np.allclose(a[1:-1, 1:-1], expected, atol=1e-4)


def test_flat_ground_and_ring() -> None:
    z = np.full((6, 7), 500.0)
    s, a = T.slope_deg(z, RES), T.aspect_deg(z, RES)
    assert np.all(s[1:-1, 1:-1] == 0) and np.all(np.isnan(a))
    z = plane(0.2, 0.1)
    s = T.slope_deg(z, RES)
    ring = np.ones(z.shape, bool)
    ring[1:-1, 1:-1] = False
    assert np.isnan(s[ring]).all() and np.isfinite(s[~ring]).all()
    assert s.dtype == np.float32


def test_row_order_sign() -> None:
    # Row 0 is north: elevation increasing with the row index means descending northwards.
    z = np.tile(np.arange(6, dtype=float)[:, None] * 30.0, (1, 6))
    dzdx, dzdy = T.horn_gradient(z, RES)
    assert np.allclose(dzdy[1:-1, 1:-1], -1.0) and np.allclose(dzdx[1:-1, 1:-1], 0.0)


def test_horn_needs_3x3() -> None:
    with pytest.raises(ValueError):
        T.horn_gradient(np.zeros((2, 5)), RES)


def test_cos_incidence_cases() -> None:
    # Facet normal to the sun: slope 30 deg facing az 135 with the sun at elevation 60.
    slope = 30.0
    t = np.tan(np.radians(slope))
    # Facing az 135 (SE): downslope vector (E, N) = (sin135, cos135).
    p, q = -t * np.sin(np.radians(135)), -t * np.cos(np.radians(135))
    ci = T.cos_incidence(plane(p, q), RES, 135.0, 60.0)
    assert np.allclose(ci[1:-1, 1:-1], 1.0, atol=1e-6)
    # Flat: sin(elev).
    flat = T.cos_incidence(np.full((5, 5), 10.0), RES, 77.0, 52.4)
    assert np.allclose(flat[1:-1, 1:-1], np.sin(np.radians(52.4)), atol=1e-6)
    # Facing directly away: cos i = cos(zenith + slope) < 0 once slope > elevation.
    el = 55.0
    t = np.tan(np.radians(el + 1))
    p, q = t * np.sin(np.radians(45)), t * np.cos(np.radians(45))  # descends to az 225, sun at 45
    ci = T.cos_incidence(plane(p, q), RES, 45.0, el)
    assert np.all(ci[1:-1, 1:-1] < 0)
    t = np.tan(np.radians(el - 1))
    p, q = t * np.sin(np.radians(45)), t * np.cos(np.radians(45))
    assert np.all(T.cos_incidence(plane(p, q), RES, 45.0, el)[1:-1, 1:-1] > 0)
    # Sun at the zenith: cos i = cos(slope).
    ci = T.cos_incidence(plane(0.4, 0.3), RES, 10.0, 90.0)
    assert np.allclose(ci[1:-1, 1:-1], np.cos(np.arctan(0.5)), atol=1e-6)


def test_cos_incidence_matches_aspect_formula() -> None:
    rng = np.random.default_rng(1)
    z = np.cumsum(np.cumsum(rng.normal(0, 3, (30, 30)), 0), 1)
    az, el = 140.0, 52.0
    ci = T.cos_incidence(z, RES, az, el)
    s, a = np.radians(T.slope_deg(z, RES).astype(float)), np.radians(T.aspect_deg(z, RES))
    zen = np.radians(90 - el)
    ref = np.cos(zen) * np.cos(s) + np.sin(zen) * np.sin(s) * np.cos(np.radians(az) - a)
    ok = np.isfinite(ref)
    assert np.allclose(ci[ok], ref[ok], atol=1e-5)


def test_hillshade_range_and_dtype() -> None:
    rng = np.random.default_rng(2)
    z = np.cumsum(rng.normal(0, 8, (20, 20)), 0)
    h = T.hillshade(z, RES)
    assert h.dtype == np.uint8 and h.min() >= 0 and h.max() <= 255
    flat = T.hillshade(np.zeros((5, 5)), RES, 315.0, 45.0)
    assert flat[2, 2] == round(255 * np.sin(np.radians(45)))


def test_terrain_stack_shape() -> None:
    st = T.terrain_stack(plane(0.2, 0.1))
    assert st.shape == (4, 9, 11) and st.dtype == np.float32
    assert np.isnan(st[3, 0, 0])


def test_nested_geobox_corners() -> None:
    fine = GeoBox((1001, 1001), Affine(10.0, 0, 489180.0, 0, -10.0, 758070.0), "EPSG:32644")
    c = T.nested_geobox(fine)
    assert c.shape == (334, 334)
    assert (c.transform.c, c.transform.f, c.transform.a) == (489180.0, 758070.0, 30.0)
    cb = T.nested_geobox(fine, buffer_m=1130.0)  # ceil(1130/30) = 38 cells
    assert cb.shape == (334 + 76, 334 + 76)
    assert cb.transform.c == 489180.0 - 38 * 30.0 and cb.transform.f == 758070.0 + 38 * 30.0
    # Every fine pixel falls in exactly one coarse cell: fine pixel k -> coarse k // 3.
    assert (cb.transform.c - fine.transform.c) % 30.0 == 0
    assert T.buffer_cells(1130.0) == 38
    with pytest.raises(ValueError):
        T.nested_geobox(fine, buffer_m=-1)


# ---------------------------------------------------------------------------------------------
# Shadow
# ---------------------------------------------------------------------------------------------


def _half_plane(n: int, x0: int, height: float, east: bool = True) -> np.ndarray:
    z = np.zeros((n, n))
    if east:
        z[:, x0:] = height
    else:
        z[:, : x0 + 1] = height
    return z


@pytest.mark.parametrize("az", [90.0, 135.0])
def test_cast_shadow_length_east_wall(az: float) -> None:
    n, x0, h, el = 120, 80, 100.0, 40.0
    z = _half_plane(n, x0, h)
    sh = T.cast_shadow(z, RES, az, el)
    length = h / np.tan(np.radians(el))  # along the sun direction
    # the edge is hit after dx / sin(az); the shadow reaches length * sin(az) west of it
    expected_cells = length * np.sin(np.radians(az)) / RES
    row = sh[60]
    cols = np.flatnonzero(row[:x0])
    assert cols.size > 0
    extent = x0 - cols.min()
    assert abs(extent - expected_cells) <= 1.0 + 0.5  # one cell for the bilinear ramp + one step
    assert not row[x0:].any()  # the plateau itself is not shaded


def test_cast_shadow_west_wall() -> None:
    n, x0, h, el = 120, 40, 90.0, 35.0
    z = _half_plane(n, x0, h, east=False)
    sh = T.cast_shadow(z, RES, 270.0, el)
    expected = h / np.tan(np.radians(el)) / RES
    cols = np.flatnonzero(sh[60, x0 + 1 :])
    assert abs((cols.max() + 1) - expected) <= 1.5


def test_cast_shadow_high_sun_none_and_no_wrap() -> None:
    z = _half_plane(60, 40, 100.0)
    assert not T.cast_shadow(z, RES, 90.0, 89.9).any()
    # A tall column at the west edge must not shade the east edge when the sun is in the east.
    z = np.zeros((20, 20))
    z[:, 0] = 5000.0
    sh = T.cast_shadow(z, RES, 90.0, 20.0)
    assert not sh[:, -3:].any()
    # ...but it does shade the cells just east of it when the sun is in the west.
    assert T.cast_shadow(z, RES, 270.0, 20.0)[10, 1]


def test_cast_shadow_zcap_matches_uncapped() -> None:
    rng = np.random.default_rng(3)
    z = np.cumsum(np.cumsum(rng.normal(0, 4, (80, 80)), 0), 1)
    z -= z.min()
    inner = (slice(20, 60), slice(20, 60))
    a = T.cast_shadow(z, RES, 120.0, 25.0, inner, z_cap=float(z.max()))
    b = T.cast_shadow(z, RES, 120.0, 25.0, inner, z_cap=None)
    assert a.shape == (40, 40) and np.array_equal(a, b)


def test_cast_shadow_step_converges() -> None:
    n, x0, h, el = 120, 80, 100.0, 40.0
    z = _half_plane(n, x0, h)
    a = T.cast_shadow(z, RES, 90.0, el, step_frac=1.0).sum()
    b = T.cast_shadow(z, RES, 90.0, el, step_frac=0.25).sum()
    assert abs(int(a) - int(b)) <= n  # at most one column of 120 cells


def test_horizon_buffer() -> None:
    assert T.horizon_buffer_m(1044.0, 52.4, 2527.0) == pytest.approx(
        (2527.0 - 1044.0) / np.tan(np.radians(52.4))
    )
    assert T.horizon_buffer_m(3000.0, 50.0) == 0.0
    with pytest.raises(ValueError):
        T.horizon_buffer_m(0.0, 0.0)


def test_scene_shadow_keys_and_crop() -> None:
    z = _half_plane(60, 40, 100.0)
    out = T.scene_shadow(z, RES, 90.0, 40.0, buf_cells=5, z_cap=100.0)
    assert out["any"].shape == (50, 50) and out["cos_i"].dtype == np.float32
    assert np.array_equal(out["any"], out["self"] | out["cast"])
    assert out["cast"].any()
    with pytest.raises(ValueError):
        T.scene_shadow(z, RES, 90.0, 40.0, buf_cells=0, z_cap=100.0)


def test_scene_shadow_self_on_steep_slope() -> None:
    t = np.tan(np.radians(60.0))  # 60 deg slope descending to the west, sun in the east at 50 deg
    z = plane(t, 0.0, shape=(20, 20))  # rises to the east: faces west, away from an eastern sun
    out = T.scene_shadow(z, RES, 90.0, 50.0, buf_cells=2, check_buffer=False)
    assert out["self"].all()


# ---------------------------------------------------------------------------------------------
# MTD_TL
# ---------------------------------------------------------------------------------------------

FIXTURE = Path(__file__).parent / "fixtures" / "terrain" / "MTD_TL_44NMN_20230601.xml"


def test_parse_sun_grid_fixture() -> None:
    g = T.parse_sun_grid(FIXTURE.read_bytes())
    assert g["crs"] == "EPSG:32644" and (g["ulx"], g["uly"], g["step"]) == (399960, 800040, 5000)
    assert g["zenith"].shape == g["azimuth"].shape == (23, 23)
    assert g["mean_zenith"] == pytest.approx(26.2283670328994)
    # the AOI centre is close to the tile mean (within the grid's total spread)
    az, zen = T.sun_angles_at(g, 494185.0, 753065.0)
    assert abs(zen - g["mean_zenith"]) < 1.0 and abs(az - g["mean_azimuth"]) < 2.0
    # at a node, interpolation returns the node value
    az0, zen0 = T.sun_angles_at(g, 399960 + 5000 * 3, 800040 - 5000 * 2)
    assert zen0 == pytest.approx(g["zenith"][2, 3]) and az0 == pytest.approx(g["azimuth"][2, 3])
    with pytest.raises(ValueError):
        T.sun_angles_at(g, 1.0, 1.0)
    d = T.sun_grid_delta(g, [(489180.0, 758070.0), (499190.0, 748060.0)])
    assert d["spread_zen"] >= 0 and d["slope_equiv_deg"] >= d["d_zen_max"]


# ---------------------------------------------------------------------------------------------
# Aggregation
# ---------------------------------------------------------------------------------------------


def test_shadow_share_counts() -> None:
    for n in range(0, 5):
        valid = np.ones((max(n, 1), 1, 1), bool)
        if n == 0:
            valid[:] = False
        for k in range(0, n + 1):
            sh = np.zeros_like(valid)
            sh[:k] = True
            n_sh, share = T.shadow_share(valid, sh)
            assert n_sh.dtype == np.uint16 and share.dtype == np.float32
            if n == 0:
                assert np.isnan(share).all() and n_sh[0, 0] == 0
            else:
                assert n_sh[0, 0] == k and share[0, 0] == pytest.approx(k / n)


def test_shadow_ignores_invalid_observations() -> None:
    valid = np.array([True, False, True, False]).reshape(4, 1, 1)
    sh = np.array([True, True, False, True]).reshape(4, 1, 1)
    n_sh, share = T.shadow_share(valid, sh)
    assert n_sh[0, 0] == 1 and share[0, 0] == 0.5


def test_flag_cut_at_even_n() -> None:
    # n=2: 1 of 2 shadowed -> flagged (>= 0.5); n=3: 1 of 3 no, 2 of 3 yes; n=4: 2 of 4 yes.
    share = np.array([1 / 2, 1 / 3, 2 / 3, 2 / 4, 0.0, np.nan], dtype=np.float32)
    assert T.shadow_flag(share).tolist() == [True, False, True, True, False, False]


def test_mean_min_over_valid() -> None:
    valid = np.array([[[True]], [[False]], [[True]]])
    x = np.array([[[0.5]], [[-1.0]], [[0.9]]], dtype=np.float32)
    assert T.mean_over_valid(valid, x)[0, 0] == pytest.approx(0.7)
    assert T.min_over_valid(valid, x)[0, 0] == pytest.approx(0.5)
    none = np.zeros((2, 1, 1), bool)
    assert (
        np.isnan(T.mean_over_valid(none, x[:2])).all()
        and np.isnan(T.min_over_valid(none, x[:2])).all()
    )


def test_to_fine_1001() -> None:
    a = np.arange(334 * 334, dtype=np.float32).reshape(334, 334)
    f = T.to_fine(a, 3, (1001, 1001))
    assert f.shape == (1001, 1001)
    assert f[0, 0] == f[2, 2] == a[0, 0] and f[3, 3] == a[1, 1] and f[1000, 1000] == a[333, 333]
    assert T.to_fine(np.ones((2, 4, 4)), 3, (10, 11)).shape == (2, 10, 11)


def test_composite_shadow_roundtrip(tmp_path: Path) -> None:
    import rasterio

    n_fine, nb = 30, 3
    fine = GeoBox((n_fine, n_fine), Affine(10.0, 0, 489180.0, 0, -10.0, 758070.0), "EPSG:32644")
    coarse = T.nested_geobox(fine, 3, buffer_m=nb * RES)
    z = _half_plane(coarse.shape[0], coarse.shape[0] // 2 + 4, 120.0)
    rng = np.random.default_rng(0)
    valid = rng.random((3, n_fine, n_fine)) > 0.3
    packed = np.packbits(valid, axis=-1)
    npz = tmp_path / "s2_2020_SWM.npz"
    np.savez_compressed(
        npz,
        packed=packed,
        shape=np.array(valid.shape),
        acq_ids=np.array(["a", "b", "c"]),
        sun_azimuth_deg=np.array([90.0, 90.0, 270.0], np.float32),
        sun_elevation_deg=np.array([30.0, 60.0, 30.0], np.float32),
    )
    inside = np.ones((n_fine, n_fine), bool)
    inside[:, :2] = False
    tif = T.composite_shadow(
        npz, z, nb, fine, inside, tmp_path / "out", z_cap=120.0, check_buffer=False
    )
    with rasterio.open(tif) as ds:
        assert ds.count == 4 and ds.crs.to_epsg() == 32644 and ds.res == (10.0, 10.0)
        assert ds.transform == fine.transform
        assert list(ds.descriptions) == list(T.SHADOW_BANDS)
        a = ds.read()
    assert np.isnan(a[:, :, :2]).all()
    n_obs = (valid & inside).sum(0)
    assert np.array_equal(np.isnan(a[0]) & inside, (n_obs == 0) & inside)
    assert np.nanmax(a[0]) <= 1.0 and np.nanmax(a[1]) <= 3
    mtime = tif.stat().st_mtime_ns
    assert (
        T.composite_shadow(
            npz, z, nb, fine, inside, tmp_path / "out", z_cap=120.0, check_buffer=False
        )
        == tif
    )
    assert tif.stat().st_mtime_ns == mtime  # resumed, not recomputed
    T.composite_shadow(
        npz, z + 1.0, nb, fine, inside, tmp_path / "out", z_cap=121.0, check_buffer=False
    )
    assert tif.stat().st_mtime_ns != mtime  # DEM changed -> recomputed
    with pytest.raises(ValueError):
        T.composite_shadow(
            npz,
            z,
            nb,
            GeoBox((20, 20), fine.transform, "EPSG:32644"),
            inside[:20, :20],
            tmp_path / "o2",
        )


def test_scene_shadow_raises_when_buffer_too_narrow() -> None:
    z = np.full((200, 200), 1044.0)
    z[:, 140:] = 1300.0
    # needed at 52.38 deg: (2527 - 1044) / tan = 1142 m -> 39 cells; 38 cells is too few.
    with pytest.raises(ValueError, match="narrower"):
        T.scene_shadow(z, RES, 143.0, 52.38, buf_cells=38)
    # a lower sun (44 deg, Landsat winter) needs about 1535 m = 52 cells
    assert T.horizon_buffer_m(1044.0, 44.0) == pytest.approx(1535.0, abs=1.0)
    big = np.full((260, 260), 1044.0)
    with pytest.raises(ValueError, match="narrower"):
        T.scene_shadow(big, RES, 143.0, 44.0, buf_cells=39)
    T.scene_shadow(big, RES, 143.0, 44.0, buf_cells=52)  # enough
    # z_cap=None uses the DEM maximum: no raise for a flat plate
    T.scene_shadow(z, RES, 143.0, 52.38, buf_cells=7, z_cap=None)
    T.scene_shadow(z, RES, 143.0, 52.38, buf_cells=39)  # 1170 m >= 1142 m: fine


def test_scene_shadow_z_min_argument() -> None:
    z = np.full((200, 200), 1044.0)
    z[100, 100] = 1000.0  # inside the computed interior
    # interior minimum 1000 m needs 1263 m = 43 cells at 52.38 deg; z_min 1044 m needs 39 cells
    with pytest.raises(ValueError, match="narrower"):
        T.scene_shadow(z, RES, 143.0, 52.38, buf_cells=39)
    T.scene_shadow(z, RES, 143.0, 52.38, buf_cells=39, z_min=1044.0)


def test_z_min_aoi_includes_partial_edge_cells() -> None:
    inside = np.zeros((10, 10), bool)  # 4 x 4 cells of 3 px, the last cell only 1 px wide/high
    inside[:, :] = True
    inside[9, 9] = True
    dem = np.full((4, 4), 1100.0)
    dem[3, 3] = 1008.0  # partial corner cell (centre would be outside the 10 x 10 pixel grid)
    assert T.z_min_aoi(dem, inside) == 1008.0
    inside[9, :] = False
    inside[:, 9] = False
    assert T.z_min_aoi(dem, inside) == 1100.0  # corner cell no longer contains an AOI pixel
    with pytest.raises(ValueError):
        T.z_min_aoi(np.zeros((5, 5)), inside)


def _stack_case(nb: int = 3, n30: int = 10):
    fine = GeoBox((3 * n30, 3 * n30), Affine(10.0, 0, 489180.0, 0, -10.0, 758070.0), "EPSG:32644")
    coarse = T.nested_geobox(fine, 3, buffer_m=nb * RES)
    z = _half_plane(coarse.shape[0], coarse.shape[0] // 2 + 4, 120.0)
    rng = np.random.default_rng(1)
    valid30 = rng.random((3, n30, n30)) > 0.3
    inside30 = np.ones((n30, n30), bool)
    inside30[:, :2] = False
    return fine, z, valid30, inside30


def test_stack_shadow_equals_composite_shadow_on_nested_grid(tmp_path: Path) -> None:
    import rasterio

    nb = 3
    fine, z, valid30, inside30 = _stack_case(nb)
    az, el = [90.0, 90.0, 270.0], [30.0, 60.0, 30.0]
    bands, stats = T.stack_shadow(
        valid30, az, el, z, nb, inside30, RES, z_cap=120.0, check_buffer=False
    )
    assert bands.shape == (4, 10, 10) and bands.dtype == np.float32 and len(stats) == 3
    valid_f = T.to_fine(valid30, 3)
    npz = tmp_path / "w.npz"
    np.savez_compressed(
        npz,
        packed=np.packbits(valid_f, axis=-1),
        shape=np.array(valid_f.shape),
        acq_ids=np.array(["a", "b", "c"]),
        sun_azimuth_deg=np.array(az, np.float32),
        sun_elevation_deg=np.array(el, np.float32),
    )
    tif = T.composite_shadow(
        npz, z, nb, fine, T.to_fine(inside30, 3), tmp_path / "o", z_cap=120.0, check_buffer=False
    )
    with rasterio.open(tif) as ds:
        ref = ds.read()
    np.testing.assert_allclose(ref[:, ::3, ::3], bands, equal_nan=True, atol=1e-6)
    assert np.isnan(bands[:, :, :2]).all()


def test_stack_shadow_checks_shapes_and_buffer() -> None:
    _, z, valid30, inside30 = _stack_case(3)
    with pytest.raises(ValueError, match="one sun azimuth|One sun"):
        T.stack_shadow(valid30, [90.0], [30.0], z, 3, inside30, RES)
    with pytest.raises(ValueError, match="grid"):
        T.stack_shadow(valid30, [90.0] * 3, [30.0] * 3, z, 2, inside30, RES)
    # default guard: this DEM is far too shallow a buffer for a 44 deg sun and z_cap 2527 m
    with pytest.raises(ValueError, match="narrower"):
        T.stack_shadow(valid30, [90.0] * 3, [44.0] * 3, z, 3, inside30, RES)


# Reference values from pvlib 0.16.2 (NREL SPA, Reda & Andreas 2004, get_solarposition with
# method="nrel_numpy"), geometric elevation = its `elevation` column; computed 2026-12-20.
SPA_REF = [
    ("2003-12-25T04:50:00+00:00", 6.85, 81.0, 140.3207, 50.2185),
    ("2023-06-21T04:50:00+00:00", 6.85, 81.0, 54.4107, 59.2727),
    ("2013-03-20T04:55:00+00:00", 6.85, 81.0, 103.3143, 62.0605),
]


@pytest.mark.parametrize(("when", "lat", "lon", "az", "el"), SPA_REF)
def test_solar_position_matches_nrel_spa(when: str, lat: float, lon: float, az: float, el: float):
    from datetime import datetime

    a, e = T.solar_position(datetime.fromisoformat(when), lon, lat)
    assert a == pytest.approx(az, abs=0.05)
    assert e == pytest.approx(el, abs=0.05)


def test_solar_position_invariants_and_naive_time() -> None:
    from datetime import UTC, datetime

    # Equinox at the equator: the sun is due east in the morning and due west in the afternoon.
    a, e = T.solar_position(datetime(2023, 3, 20, 9, 0, tzinfo=UTC), 0.0, 0.0)
    assert 80 < a < 100 and 0 < e < 50  # equinox morning, near the equator: due east, rising
    a, e = T.solar_position(datetime(2023, 3, 20, 15, 0, tzinfo=UTC), 0.0, 0.0)
    assert 260 < a < 280 and 0 < e < 50
    with pytest.raises(ValueError):
        T.solar_position(datetime(2023, 3, 20, 9, 0), 0.0, 0.0)


def test_sun_angle_difference_wraps_azimuth() -> None:
    d = T.sun_angle_difference(359.5, 50.0, 0.5, 50.5)
    assert d["d_az"] == pytest.approx(-1.0)
    assert d["d_elev"] == pytest.approx(-0.5)
    assert d["slope_equiv_deg"] == pytest.approx(max(0.5, 1.0 * np.cos(np.radians(50.5))))
