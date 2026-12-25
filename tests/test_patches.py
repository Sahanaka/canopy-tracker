"""Offline tests for M1.7 patches on tiny synthetic grids."""

from __future__ import annotations

import json

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
import shapely
from affine import Affine

from highland import change as ch
from highland import patches as P
from highland.io import write_geojson

TR = Affine(30.0, 0.0, 489165.0, 0.0, -30.0, 758085.0)


def _grid(cells, shape=(8, 8), value=1):
    a = np.zeros(shape, np.uint16)
    for r, c in cells:
        a[r, c] = value
    return a


def test_connectivity_on_a_diagonal_pair():
    y = _grid([(1, 1), (2, 2)], value=2010)
    assert P.label_patches(y, 8).max() == 1
    assert P.label_patches(y, 4).max() == 2
    assert sorted(P.component_sizes(y > 0, 4).tolist()) == [1, 1]
    with pytest.raises(ValueError):
        P.label_patches(y, 6)


def test_year_grouping_and_pm1_span():
    y = np.zeros((3, 6), np.uint16)
    y[1, 1:4] = [2010, 2011, 2012]
    assert P.label_patches(y, 8, "year").max() == 3
    assert P.label_patches(y, 8, "any").max() == 1
    pm = P.label_patches(y, 8, "pm1")
    assert pm.max() == 2 and pm[1, 1] == pm[1, 2] != pm[1, 3]  # no chaining to 2012
    two = y.copy()
    two[1, 3] = 0
    assert P.label_patches(two, 8, "pm1").max() == 1


def _planted_z():
    """3 pairs, 20x20: one 3x3 drop block and two single drops and rises per pair."""
    z = np.zeros((3, 20, 20), np.float32)
    for p in range(3):
        z[p, 2:5, 2:5] = 10
        for r, c in [(10, 10), (15, 3)]:
            z[p, r, c] = 10
        for r, c in [(8, 16), (17, 17)]:
            z[p, r, c] = -10
    return z


def test_null_curve_and_rule_return_the_known_size():
    z = _planted_z()
    elig, mask = np.ones(z.shape, bool), np.ones((20, 20), bool)
    t = P.null_size_curve(z, elig, mask, 5.0, [0, 1, 2])
    assert t.loc[t.s == 1, ["n_drop", "n_rise"]].values.tolist() == [[9, 6]]
    assert t.loc[t.s == 2, ["n_drop", "n_rise"]].values.tolist() == [[3, 0]]
    assert P.choose_min_cells(t, 0.10) == 2
    d, r = P.pair_component_sizes(z, elig, mask, 5.0, [0, 1, 2])
    assert (P.resample_min_cells(d, r, 0.10, 50, 0) == 2).all()


def test_rule_is_inclusive_at_q_and_none_when_symmetric():

    t = pd.DataFrame({"s": [1, 2], "n_drop": [30, 20], "n_rise": [9, 2]})
    assert P.choose_min_cells(t, 0.10) == 2  # 2 / 20 equals q
    z = np.zeros((1, 10, 10), np.float32)
    z[0, 1:3, 1:3] = 10
    z[0, 6:8, 6:8] = -10
    sym = P.null_size_curve(z, np.ones(z.shape, bool), np.ones((10, 10), bool), 5.0, [0])
    assert P.choose_min_cells(sym, 0.10) is None


def test_null_curve_uses_only_the_listed_pairs_and_exclude():
    z = _planted_z()
    elig, mask = np.ones(z.shape, bool), np.ones((20, 20), bool)
    assert P.null_size_curve(z, elig, mask, 5.0, [0]).n_drop.iloc[0] == 3  # boundary pairs left out
    t = P.null_size_curve(z, elig, mask, 5.0, [0, 1], exclude=np.ones(z.shape, bool))
    assert t.n_rise.sum() == 0
    drop = np.zeros((8, 1, 1), bool)
    drop[1] = True
    assert P.post_drop_mask(drop)[:, 0, 0].tolist() == [False] * 2 + [True] * 5 + [False]


def test_anchor_pid_is_stable_and_label_order_free():
    lab = np.zeros((5, 6), np.int32)
    lab[2:4, 2:4] = 1
    lab[0, 5] = 2
    a = P.anchor_pid(lab)
    swapped = np.where(lab == 1, 7, np.where(lab == 2, 3, 0))
    assert np.array_equal(a, P.anchor_pid(swapped))
    assert a[2, 2] == 2 * 6 + 2 + 1
    assert np.array_equal(P.anchor_pid(np.where(lab == 2, 0, lab))[2:4, 2:4], a[2:4, 2:4])
    assert P.patch_id_string(2010, int(a[2, 2]), 6) == "2010-r002c002"


def test_core_and_deepest_cell():
    lab = np.zeros((9, 9), np.int32)
    lab[1:6, 1:6] = 1
    core = P.core_cells(lab)
    assert core.sum() == 9 and core[3, 3]
    assert P.deepest_cell(lab)[1] == (3, 3)
    ell = np.zeros((6, 6), np.int32)
    ell[0:4, 0] = 1
    ell[3, 0:4] = 1
    assert P.core_cells(ell).sum() == 0
    assert P.deepest_cell(ell)[1] == (0, 0)  # all cells on the edge: first row-major


def _inputs():
    years = list(range(2000, 2006))
    shape = (6, 6)
    pid = np.zeros(shape, np.uint32)
    pid[1, 1:3] = 8  # anchor (1, 1)
    pid[4, 4] = 29
    dy = np.full(shape, np.nan, np.float32)
    dy[pid == 8], dy[pid == 29] = 2003, 2004
    nan = np.full(shape, np.nan, np.float32)
    layers = {
        k: nan.copy()
        for k in (
            "drop_corr z pre_nbr post_nbr slope_ts yryr d_cos_i shadow_share_pre "
            "shadow_share_post first_low_days_since_2000 slope_deg elevation_m"
        ).split()
    }
    layers["drop_year"] = dy
    layers["drop_corr"][1, 1:3] = [0.4, 0.6]
    layers["pre_nbr"][1, 1:3] = [0.7, 0.7]
    layers["post_nbr"][1, 1:3] = [-0.1, 0.2]
    layers["slope_deg"][1, 1] = 20.0  # second cell NaN is skipped
    layers["first_low_days_since_2000"][1, 1:3] = [1100, 1096]
    layers["shadow_share_pre"][1, 1:3] = [0.0, 0.2]
    layers["shadow_share_post"][1, 1:3] = [0.4, 0.0]
    layers["slope_ts"][1, 1] = 0.05
    layers["wc_tree"] = np.zeros(shape, bool)
    layers["wc_tree"][1, 1] = True
    season = np.zeros(shape, bool)
    season[1, 2] = True
    packed = ch.pack_flags(season_unconfirmed=season)
    flags = {name: ch.unpack_flags(packed, name) for name in P.FLAG_SHARES}
    nbr = np.full((6,) + shape, 0.1, np.float32)
    nbr[4, 1, 1] = 0.6  # y + 1 for the 2003 patch: above the level
    n_obs = np.full((6,) + shape, 5, np.uint16)
    n_obs[5, 1, 2] = 1  # y + 2 thin for one cell
    return pid, layers, flags, nbr, n_obs, years


def test_patch_attributes_against_hand_values():
    pid, layers, flags, nbr, n_obs, years = _inputs()
    inside = np.ones(pid.shape, bool)
    inside[4, 5] = False
    mask = np.ones(pid.shape, bool)
    mask[0, 2] = False  # touches patch 8 only
    t = P.patch_attributes(
        pid, layers, flags, inside, mask, nbr, n_obs, years, np.full(5, 0.05), 5.0
    ).set_index("pid")
    a = t.loc[8]
    assert a.patch_id == "2003-r001c001" and a.year_from == 2002 and a.year_to == 2003
    assert a.low_by == "2003-01-01" and a.low_med == "2003-01-03"
    assert a.n_cells == 2 and a.area_ha == 0.18 and a.n_core == 0
    assert a.drop_mean == pytest.approx(0.5) and a.drop_max == pytest.approx(0.6)
    assert a.slope_mean == 20.0 and np.isnan(a.slope_core)
    assert a.shadow_share == pytest.approx(0.3)
    assert a.sh_season_unc == 0.5 and a.sh_dip == 0.0 and a.sh_wc_tree == 0.5
    assert a.rec_slope == pytest.approx(0.05) and a.n_rec_cells == 1
    assert a.n_above_lvl_1y == 2 and a.sh_above_lvl_1y == 0.5  # threshold 0.7 - 5 x 0.05 = 0.45
    assert a.n_above_lvl_2y == 1 and a.sh_above_lvl_2y == 0.0
    assert a.sh_post_neg == 0.5 and not a.at_aoi_edge and a.at_mask_edge
    b = t.loc[29]
    assert b.at_aoi_edge and not b.at_mask_edge and pd.isna(b.low_by) and b.n_above_lvl_2y == 0
    assert np.isnan(b.sh_above_lvl_2y)  # y + 2 is beyond the series


def test_adjacent_year_ids_are_listed():
    pid, layers, flags, nbr, n_obs, years = _inputs()
    pid[2, 2] = 15
    layers["drop_year"][2, 2] = 2004
    t = P.patch_attributes(
        pid,
        layers,
        flags,
        np.ones(pid.shape, bool),
        np.ones(pid.shape, bool),
        nbr,
        n_obs,
        years,
        np.full(5, 0.05),
        5.0,
    ).set_index("pid")
    assert t.loc[8].adj_year_ids == "2004-r002c002"
    assert t.loc[15].adj_year_ids == "2003-r001c001"


def test_vectorise_area_hole_and_multipolygon():
    ring = np.zeros((5, 5), np.uint32)
    ring[1:4, 1:4] = 7
    ring[2, 2] = 0
    g = P.vectorise(ring, TR, "EPSG:32644")
    assert g.area.iloc[0] == 8 * 900 and len(g.geometry.iloc[0].interiors) == 1
    assert g.crs.to_epsg() == 32644 and g.total_bounds[0] == 489165 + 30
    diag = np.zeros((4, 4), np.uint32)
    diag[0, 0] = diag[1, 1] = 100000  # above uint16
    g = P.vectorise(diag, TR, "EPSG:32644")
    assert g.geometry.iloc[0].geom_type == "MultiPolygon" and g.is_valid.all()
    assert g.pid.iloc[0] == 100000 and g.area.iloc[0] == 1800


def test_write_geojson_round_trip_within_positional_tolerance(tmp_path):
    pid = np.zeros((6, 6), np.uint32)
    pid[1, 1] = 8
    pid[3:5, 3:5] = 22
    g = P.vectorise(pid, TR, "EPSG:32644")
    g["n_cells"] = [1, 4]
    g["slope_core"] = [np.nan, 12.5]
    path = write_geojson(g, tmp_path / "patches.geojson")
    raw = json.loads(path.read_text())
    assert raw["features"][0]["properties"] == {"pid": 8, "n_cells": 1, "slope_core": None}
    assert isinstance(raw["features"][0]["properties"]["n_cells"], int)
    xy = shapely.get_coordinates(gpd.read_file(path).geometry.values)
    assert np.allclose(xy, np.round(xy, 6), rtol=0, atol=1e-9)
    assert 79 < xy[:, 0].min() < 82  # degrees
    back = gpd.read_file(path).to_crs(32644)
    # 6 decimals of a degree: at most about 0.08 m from the true vertex
    d = shapely.hausdorff_distance(back.geometry.values, g.geometry.values)
    assert d.max() < 0.1


def test_trajectories_give_yearly_medians_per_label():
    labels = np.zeros((2, 3), np.int32)
    labels[0] = [5, 5, 5]
    nbr = np.zeros((2, 2, 3), np.float32)
    nbr[0, 0] = [0.1, 0.2, 0.9]
    nbr[1, 0] = [np.nan, 0.4, 0.6]
    n_obs = np.full((2, 2, 3), 7, np.uint16)
    n_obs[1, 0] = [1, 3, 4]
    t = P.trajectories(labels, [5], nbr, n_obs, [2004, 2005])
    assert t.year.tolist() == [2004, 2005] and t.n_cells.tolist() == [3, 3]
    assert t.nbr_median.tolist() == pytest.approx([0.2, 0.5])
    assert t.n_obs_median.tolist() == [7, 3] and t.n_obs_min.tolist() == [7, 1]
