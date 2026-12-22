"""Offline tests for M1.7 patches on tiny synthetic grids."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from highland import patches as P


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
