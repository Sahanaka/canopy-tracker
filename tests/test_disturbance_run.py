"""Offline tests for the helpers and the resume logic of highland.disturbance_run."""

from __future__ import annotations

import json

import numpy as np
import pytest
from affine import Affine

from highland import disturbance_run as dr


def test_run_stage_resumes_on_same_params_and_reruns_on_change(tmp_path):
    calls = []

    def fn():
        calls.append(1)
        return {"x": len(calls)}

    a = dr.run_stage(tmp_path, "s", {"p": 1}, fn, force=False)
    b = dr.run_stage(tmp_path, "s", {"p": 1}, fn, force=False)
    assert a == b == {"x": 1} and len(calls) == 1
    c = dr.run_stage(tmp_path, "s", {"p": 2}, fn, force=False)
    assert c == {"x": 2}
    d = dr.run_stage(tmp_path, "s", {"p": 2}, fn, force=True)
    assert d == {"x": 3}
    meta = json.loads((tmp_path / "meta" / "s.json").read_text())
    assert meta["params"] == {"p": 2} and "seconds" in meta["timing"]


def test_pixel_to_cell_assigns_by_centre():
    class GB:
        shape = (4, 4)
        transform = Affine(30, 0, 1000, 0, -30, 2000)

    fine_tr = Affine(10, 0, 1000, 0, -10, 2000)
    rr, cc, ok = dr.pixel_to_cell((12, 14), fine_tr, GB())
    assert rr[0, 0] == 0 and rr[2, 0] == 0 and rr[3, 0] == 1
    assert cc[0, 2] == 0 and cc[0, 3] == 1
    assert ok[:, :12].all() and not ok[:, 12:].any()  # columns 12, 13 fall outside 4 cells


def test_variogram_range_recovers_correlation_length():
    rng = np.random.default_rng(5)
    from scipy.ndimage import gaussian_filter

    z = np.stack([gaussian_filter(rng.normal(size=(150, 150)), 4) for _ in range(3)])
    z = z / z.std()
    vg = dr.variogram_range_cells(z, np.ones((150, 150), bool), max_lag=30)
    assert 5 < vg["range_cells"] < 30 and vg["block_cells"] == int(np.ceil(vg["range_cells"]))


def test_block_bootstrap_median_brackets_true_median():
    rng = np.random.default_rng(6)
    d = rng.normal(0.1, 0.05, (60, 60)).astype(np.float32)
    lo, hi = dr.block_bootstrap_median(d, np.ones((60, 60), bool), 6, 200, rng)
    assert lo < 0.1 < hi and hi - lo < 0.02


def test_block_bootstrap_empty_mask_is_nan():
    d = np.zeros((10, 10), np.float32)
    lo, hi = dr.block_bootstrap_median(d, np.zeros((10, 10), bool), 5, 10, np.random.default_rng(0))
    assert np.isnan(lo) and np.isnan(hi)


def test_era_boundary_years_are_the_adr_0020_boundaries():
    assert dr.ERA_BOUNDARY_DROP_YEARS == (2012, 2013, 2014, 2022)
    assert dr.Q_LEVELS == pytest.approx((0.05, 0.10, 0.20))
