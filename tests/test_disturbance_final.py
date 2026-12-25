"""Offline tests for detection orchestration (highland.disturbance_final) on tiny synthetic data."""

from __future__ import annotations

import numpy as np
import pytest

from highland import disturbance_final as fin
from highland import disturbance_run as dr

YEARS = list(range(2000, 2012))  # 12 years, 6 x 5 grid


def _synthetic(seed: int = 0):
    rng = np.random.default_rng(seed)
    nbr = (0.6 + rng.normal(0, 0.02, (12, 6, 5))).astype(np.float32)
    nbr[8:, 1, 1] -= 0.5  # cell (1,1): drop in 2008, stays low
    nbr[10:, 2, 2] -= 0.5  # cell (2,2): drop in 2010
    nbr[6:, 3, 3] -= 0.5  # cell (3,3): drop in 2006 ...
    nbr[9:, 3, 3] -= 0.4  # ... and a second drop in 2009 (inside the 5-year window)
    n_obs = np.full((12, 6, 5), 5, np.uint16)
    return nbr, n_obs


def test_take_offsets_and_bounds():
    a = np.arange(4, dtype=np.float32)[:, None, None] * np.ones((4, 1, 2), np.float32)
    idx = np.array([[0, -1]])
    assert take_val(a, idx, 0)[0, 0] == 0 and np.isnan(take_val(a, idx, 0)[0, 1])
    assert take_val(a, idx, 3)[0, 0] == 3
    assert np.isnan(take_val(a, idx, 4)[0, 0])  # beyond the series
    assert np.isnan(take_val(a, idx, 1)[0, 1])  # no event never wraps to index 0


def take_val(a, idx, off):
    return fin.take(a, idx, off)


def test_detect_finds_planted_years_and_layers():
    nbr, n_obs = _synthetic()
    mask = np.ones((6, 5), bool)
    inside = mask.copy()
    det = fin.detect(nbr, n_obs, YEARS, mask, inside, first_drop_year=2005, k=8.0)
    assert det["k"] == 8.0
    yr = np.asarray(YEARS[1:])[det["idx_k"]]
    assert yr[1, 1] == 2008 and yr[2, 2] == 2010
    assert det["idx_k"][0, 0] == -1  # noise only
    cos_i = np.full((12, 6, 5), 0.7, np.float32)
    ev = fin.event_layers(nbr, n_obs, YEARS, det, mask, cos_i, np.zeros_like(cos_i))
    assert ev["detected"][1, 1] and not ev["detected"][0, 0]
    assert ev["drop_year"][1, 1] == 2008
    assert ev["pre_nbr"][1, 1] - ev["post_nbr"][1, 1] == pytest.approx(0.5, abs=0.1)
    assert ev["drop_corr"][1, 1] == pytest.approx(0.5, abs=0.1)
    assert ev["truncated"][2, 2] and ev["truncated"][1, 1] is not False  # 2010 + 5 > 2011
    assert ev["n_rec"][2, 2] == 2 and np.isnan(ev["slope_ts"][2, 2])
    assert ev["n_rec"][1, 1] == 4
    assert ev["second_drop"][3, 3] and not ev["second_drop"][1, 1]
    assert not ev["one_year_dip"].any()


def test_one_year_dip_flag():
    nbr, n_obs = _synthetic()
    nbr[:, 4, 4] = 0.6
    nbr[8, 4, 4] = 0.1  # dips in 2008 only, back in 2009
    mask = np.ones((6, 5), bool)
    det = fin.detect(nbr, n_obs, YEARS, mask, mask, 2005, k=8.0)
    ev = fin.event_layers(nbr, n_obs, YEARS, det, mask, np.zeros((12, 6, 5), np.float32),
                          np.zeros((12, 6, 5), np.float32))  # fmt: skip
    assert ev["detected"][4, 4] and ev["one_year_dip"][4, 4]
    assert not ev["one_year_dip"][1, 1]


def test_detect_exclude_boundary_and_mask():
    nbr, n_obs = _synthetic()
    mask = np.ones((6, 5), bool)
    mask[1, 1] = False
    nbr[:, 5, 4] = 0.6
    nbr[7:, 5, 4] -= 0.5  # drop year 2007 (not a boundary year in this range)
    d = fin.detect(nbr, n_obs, YEARS, mask, np.ones((6, 5), bool), 2005, k=8.0)
    ev = fin.event_layers(nbr, n_obs, YEARS, d, mask, np.zeros((12, 6, 5), np.float32),
                          np.zeros((12, 6, 5), np.float32))  # fmt: skip
    assert not ev["detected"][1, 1]  # outside the mask: never counted as a detection
    assert d["idx_k"][1, 1] >= 0  # but still computed for the layers file


def test_boundary_pairs_and_q_required():
    b = fin.boundary_pairs(list(range(2010, 2024)))
    yrs = list(range(2011, 2024))
    assert [y for y, v in zip(yrs, b, strict=True) if v] == [2012, 2013, 2014, 2022]
    nbr, n_obs = _synthetic()
    m = np.ones((6, 5), bool)
    with pytest.raises(ValueError):
        fin.detect(nbr, n_obs, YEARS, m, m, 2005)


def test_rank_auc():
    assert fin.rank_auc(np.array([3.0, 4.0]), np.array([1.0, 2.0])) == 1.0
    assert fin.rank_auc(np.array([1.0]), np.array([1.0])) == 0.5
    assert np.isnan(fin.rank_auc(np.array([np.nan]), np.array([1.0])))


def test_quintile_table_and_cos_regression():
    rng = np.random.default_rng(1)
    x = rng.random((50, 50)).astype(np.float32)
    mask = np.ones((50, 50), bool)
    det = (x > 0.9) & (rng.random((50, 50)) > 0.5)
    qt = fin.quintile_table(x, mask, det, np.zeros_like(x), np.zeros_like(det))
    assert qt.n_cells.sum() == 2500 and len(qt) == 5
    assert qt.n_detected.iloc[-1] > qt.n_detected.iloc[0]
    cos = rng.random((4, 50, 50)).astype(np.float32)
    corr = 2.0 * (cos[1:] - cos[:-1])  # perfectly linear in d_cos_i
    tab = fin.cos_regression(corr, cos, mask, [2005, 2006, 2007, 2008], 2005)
    assert (tab.r2 > 0.999).all() and tab.slope.iloc[0] == pytest.approx(2.0, rel=1e-3)


def test_stratified_sample_seeded_and_even():
    yr = np.zeros((40, 40), np.uint16)
    strata = np.zeros((40, 40), int)
    yr[:10] = 2010
    strata[:5] = 1
    yr[10:12] = 2015  # small stratum
    strata[10:12] = 2
    a = fin.stratified_sample(yr, strata, 30, seed=1)
    b = fin.stratified_sample(yr, strata, 30, seed=1)
    assert (a == b).all() and len(a) == 30 and len(set(a)) == 30
    assert (yr.ravel()[a] > 0).all()
    assert (strata.ravel()[a] == 2).sum() == 10  # 30 // 3 per stratum, the small one has 80


def test_counts_by_year_and_share_table():
    d = np.array([[0, 2010, 2010], [2012, 0, 0]], np.uint16)
    t = fin.counts_by_year(d, [2010, 2011, 2012])
    assert t.n_cells.tolist() == [2, 0, 1]
    assert t.area_ha.iloc[0] == pytest.approx(0.18)
    s = fin.share_table(d, {"f": d == 2010}, [2010])
    assert s.n_cells.tolist() == [3, 2] and s.share_of_detected.iloc[1] == pytest.approx(2 / 3)


def test_pipeline_stage_resumes_on_tiny_inputs(tmp_path):
    """Params-hash resume of a stage that reads a tiny fake input file and writes an output."""
    nbr, n_obs = _synthetic()
    src = tmp_path / "in.npz"
    np.savez(src, nbr=nbr, n_obs=n_obs)
    calls = []

    def stage():
        z = np.load(src)
        m = np.ones((6, 5), bool)
        d = fin.detect(z["nbr"], z["n_obs"], YEARS, m, m, 2005, k=8.0)
        calls.append(1)
        return {"n": int((d["idx_k"] >= 0).sum())}

    params = {"src": dr._hash({"v": 1}), "k": 8.0}
    r1 = dr.run_stage(tmp_path, "tiny", params, stage, force=False)
    r2 = dr.run_stage(tmp_path, "tiny", params, stage, force=False)
    assert r1 == r2 and len(calls) == 1 and r1["n"] >= 3
    dr.run_stage(tmp_path, "tiny", {**params, "k": 9.0}, stage, force=False)
    assert len(calls) == 2


def _write_archive(path, dates, nbr, valid=None):
    t, ny, nx = nbr.shape
    v = np.ones(nbr.shape, bool) if valid is None else valid
    np.savez(
        path,
        packed=np.packbits(v, axis=-1),
        shape=np.array(nbr.shape),
        acq_ids=np.array([f"a{i}" for i in range(t)]),
        platform=np.array(["landsat-8"] * t),
        season=np.array(["SWM"] * t),
        date_local=np.array(dates),
        year_day=np.zeros(t, int),
        slc_off=np.zeros(t, bool),
        sun_azimuth_deg=np.zeros(t),
        sun_elevation_deg=np.zeros(t),
        idx_none_nbr=nbr.astype(np.float32),
    )


def test_first_low_scene_dates_and_season_year(tmp_path):
    sc = tmp_path / "scenes"
    sc.mkdir()
    hi, lo = 0.6, 0.0
    # year 2009 (window start) and 2010 (drop year); cell (0,0) drops in 2009, cell (0,1) in 2010
    a09 = np.full((3, 1, 2), hi, np.float32)
    a09[2, 0, 0] = lo
    a10 = np.full((2, 1, 2), hi, np.float32)
    a10[:, 0, 0] = lo
    a10[1, 0, 1] = lo
    _write_archive(sc / "ls_2009.npz", ["2009-01-10", "2009-06-10", "2009-11-10"], a09)
    _write_archive(sc / "ls_2010.npz", ["2010-03-10", "2010-09-10"], a10)
    # make the module look in tmp_path / scenes: m15 / "scenes"
    drop_year = np.array([[2010, 2010]])
    thr = np.full((1, 2), 0.3, np.float32)
    r = fin.first_low_scene(tmp_path, YEARS, drop_year, thr)
    d0 = (np.datetime64("2009-11-10") - fin.EPOCH).astype(int)
    d1 = (np.datetime64("2010-09-10") - fin.EPOCH).astype(int)
    assert r["days"][0, 0] == d0 and r["season_year"][0, 0] == 2009  # event before the drop year
    assert r["days"][0, 1] == d1 and r["season_year"][0, 1] == 2010
    assert r["n_low"][0, 0] == 3 and r["n_low"][0, 1] == 1
    none = fin.first_low_scene(tmp_path, YEARS, np.array([[0, 0]]), thr)
    assert np.isnan(none["days"]).all()


def test_severity_and_fdr_uncertainty():
    post = np.array([-0.05, 0.05, 0.2, 0.3], np.float32)
    sev = fin.severity_summary(np.array([0.4, 0.5, 0.6, 0.7]), np.full(4, 0.65), post)
    assert sev["share_post_nbr_below_0"] == 0.25 and sev["share_post_nbr_below_0.1"] == 0.5
    assert sev["drop_corr_min"] == pytest.approx(0.4)
    import pandas as pd

    tab = pd.DataFrame({"k": [1.0, 1.25, 1.5], "n_drop": [100, 80, 50], "n_rise": [40, 16, 4]})
    tab["fdr"] = tab.n_rise / tab.n_drop
    u = fin.fdr_uncertainty(tab, 1.25)
    assert u["fdr"] == pytest.approx(0.2) and u["fdr_poisson_se"] == pytest.approx(0.05)
    assert u["fdr_k_minus_step"] == pytest.approx(0.4) and u["fdr_k_plus_step"] == pytest.approx(
        0.08
    )
