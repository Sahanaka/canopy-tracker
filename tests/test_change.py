"""Unit tests for highland.change on synthetic arrays (offline)."""

from __future__ import annotations

import numpy as np
import pytest

from highland import change as ch


def _stack(t: int = 12, ny: int = 4, nx: int = 5, val: float = 0.6) -> np.ndarray:
    return np.full((t, ny, nx), val, dtype=np.float32)


def test_year_drops_sign_and_nan():
    s = _stack(4)
    s[2] = 0.4  # drop from year idx1 -> idx2
    s[3, 0, 0] = np.nan
    d = ch.year_drops(s, [2010, 2011, 2012, 2013])
    assert d.shape == (3, 4, 5)
    assert d[1, 1, 1] == pytest.approx(0.2)  # positive = loss
    assert d[2, 1, 1] == pytest.approx(-0.2)  # recovery is a negative drop
    assert np.isnan(d[2, 0, 0]) and np.isfinite(d[1, 0, 0])
    assert d.dtype == np.float32


def test_year_drops_rejects_gaps():
    with pytest.raises(ValueError):
        ch.year_drops(_stack(3), [2010, 2011, 2013])


def test_pair_offset_scale_robust_to_outliers():
    rng = np.random.default_rng(0)
    d = rng.normal(0.02, 0.05, size=(2, 200, 200)).astype(np.float32)
    out = rng.random((200, 200)) < 0.10
    d[0][out] += 0.8  # 10 % large outliers
    med, sig, n = ch.pair_offset_scale(d, np.ones((200, 200), bool))
    assert sig[1] == pytest.approx(0.05, rel=0.05)
    assert sig[0] == pytest.approx(0.05, rel=0.25)  # MAD barely moves
    assert med[1] == pytest.approx(0.02, abs=0.002)
    assert n[0] == 40000


def test_pair_offset_scale_empty_mask_is_nan():
    d = np.zeros((1, 3, 3), np.float32)
    med, sig, n = ch.pair_offset_scale(d, np.zeros((3, 3), bool))
    assert np.isnan(med[0]) and np.isnan(sig[0]) and n[0] == 0


def test_standardise_removes_pair_step():
    rng = np.random.default_rng(1)
    d = rng.normal(0, 0.03, size=(3, 100, 100)).astype(np.float32)
    d[1] += 0.07  # a constant sensor step on one pair
    m = np.ones((100, 100), bool)
    med, sig, _ = ch.pair_offset_scale(d, m)
    corr, z = ch.standardise(d, med, sig)
    assert np.median(corr[1]) == pytest.approx(0.0, abs=1e-4)
    assert np.median(z[1]) == pytest.approx(0.0, abs=1e-2)
    assert z.dtype == np.float32 and corr.dtype == np.float32


def test_eligible_pairs_thin_first_year_and_2003_rebuild():
    years = list(range(2000, 2008))
    n = np.full((8, 2, 2), 5, np.uint16)
    n[5, 0, 0] = 2  # 2005 thin
    n[3, 1, 1] = 2  # 2003 thin (e.g. rebuilt from few scenes)
    e = ch.eligible_pairs(years, n, first_drop_year=2004)
    assert e.shape == (7, 2, 2)
    assert not e[:3].any()  # drop years 2001-2003 touch the baseline
    assert e[3, 0, 0]  # 2003 -> 2004
    assert not e[3, 1, 1]  # pre-year 2003 too thin
    assert not e[4, 0, 0] and not e[5, 0, 0]  # 2005 is in both 2004->05 and 2005->06
    assert e[6, 0, 0]


def test_largest_drop_finds_planted_year():
    years = list(range(2000, 2013))
    s = _stack(13, 3, 3, 0.6)
    s[10:] = 0.2  # drop 0.4 at year index 10 (2010)
    d = ch.year_drops(s, years)
    corr, z = d.copy(), d / 0.05
    elig = np.ones(d.shape, bool)
    res = ch.largest_drop(corr, z, elig, k=3.0)
    assert (res["idx"] == 9).all()  # pair 9 = 2009 -> 2010
    assert years[int(res["idx"][0, 0]) + 1] == 2010
    assert res["corr"][0, 0] == pytest.approx(0.4)
    assert res["z_k"][0, 0] == pytest.approx(8.0, rel=1e-5)


def test_largest_drop_threshold_ignores_subk_and_all_nan_and_ties():
    corr = np.zeros((4, 2, 2), np.float32)
    z = np.zeros_like(corr)
    corr[:, 0, 0], z[:, 0, 0] = [0.5, 0.1, 0.5, 0.0], [2.0, 1.0, 2.0, 0.0]  # tie, sub-k
    corr[:, 0, 1], z[:, 0, 1] = [0.9, 0.3, 0.0, 0.0], [2.5, 4.0, 0.0, 0.0]  # larger but sub-k first
    corr[:, 1, 0] = np.nan
    z[:, 1, 0] = np.nan
    elig = np.ones(corr.shape, bool)
    elig[:, 1, 1] = False
    r = ch.largest_drop(corr, z, elig, k=3.0)
    assert r["idx"][0, 0] == 0  # tie -> earliest
    assert r["idx_k"][0, 0] == -1  # nothing reaches k
    assert r["idx"][0, 1] == 0 and r["idx_k"][0, 1] == 1  # larger sub-k drop ignored
    assert r["idx"][1, 0] == -1 and np.isnan(r["corr"][1, 0])
    assert r["idx"][1, 1] == -1  # nothing eligible


def test_recovery_linear_ramp_and_yryr():
    years = list(range(2000, 2012))
    s = _stack(12, 2, 2, 0.5)
    for j in range(6):  # dropped at idx 3, then +0.05 per year
        s[3 + j] = 0.1 + 0.05 * j
    idx = np.full((2, 2), 2, np.int16)  # pair 2 -> drop year idx 3
    r = ch.recovery(s, years, idx)
    assert r["slope_ts"][0, 0] == pytest.approx(0.05, abs=1e-6)
    assert r["yryr"][0, 0] == pytest.approx(0.05, abs=1e-6)
    assert r["n_rec"][0, 0] == 6 and not r["truncated"].any()


def test_recovery_outlier_year_and_hand_yryr():
    years = list(range(2000, 2012))
    s = _stack(12, 1, 1, 0.5)
    for j in range(6):
        s[3 + j] = 0.1 + 0.05 * j
    s[6, 0, 0] = 0.0  # one cloudy-year outlier
    r = ch.recovery(s, years, np.array([[2]], np.int16))
    assert r["slope_ts"][0, 0] == pytest.approx(0.05, abs=0.01)
    assert r["yryr"][0, 0] == pytest.approx((0.35 - 0.1) / 5, abs=1e-6)  # (f(y+5) - f(y)) / 5


def test_recovery_truncation_and_too_few_points():
    years = list(range(2015, 2027))  # 12 years
    s = _stack(12, 1, 2, 0.5)
    idx = np.array([[8, 10]], np.int16)  # drop years 2024 (idx 9) and 2026 (idx 11)
    r = ch.recovery(s, years, idx)
    assert r["truncated"][0, 0] and r["truncated"][0, 1]
    assert r["n_rec"][0, 0] == 3 and np.isfinite(r["slope_ts"][0, 0])  # 2024, 2025, 2026
    assert r["n_rec"][0, 1] == 1 and np.isnan(r["slope_ts"][0, 1])  # fewer than 3
    assert np.isnan(r["yryr"][0, 0])  # y + 5 not available
    valid = np.ones(s.shape, bool)
    valid[10, 0, 0] = False  # thin year inside the window
    r2 = ch.recovery(s, years, idx, valid=valid)
    assert r2["n_rec"][0, 0] == 2 and np.isnan(r2["slope_ts"][0, 0])


def _arch(seasons, vals, valid=None):
    t, (ny, nx) = len(seasons), vals[0].shape
    v = np.stack(vals).astype(np.float32)
    return {
        "season": seasons,
        "valid": np.ones((t, ny, nx), bool) if valid is None else valid,
        "indices": {"none": {"nbr": v}},
        "date_local": ["2003-01-01"] * t,
    }


def test_season_matched_drop_shared_and_disjoint():
    f = lambda a: np.full((2, 2), a, np.float32)  # noqa: E731
    prev = _arch(["FIM", "SWM", "SWM"], [f(0.6), f(0.5), f(0.7)])  # SWM median 0.6
    cur = _arch(["SWM", "NEM"], [f(0.4), f(0.9)])
    d = ch.season_matched_drop(prev, cur)
    assert d[0, 0] == pytest.approx(0.2)  # only SWM shared: 0.6 - 0.4
    other = _arch(["NEM"], [f(0.3)])
    assert np.isnan(ch.season_matched_drop(prev, other)).all()
    assert ch.season_matched_drop(prev, cur, seasons=["FIM"]).shape == (2, 2)
    assert np.isnan(ch.season_matched_drop(prev, cur, seasons=["FIM"])).all()


def test_season_matched_drop_ignores_invalid_scenes():
    f = lambda a: np.full((1, 2), a, np.float32)  # noqa: E731
    valid = np.array([[[True, False]], [[True, True]]])
    prev = _arch(["SWM", "SWM"], [f(0.8), f(0.6)], valid)
    cur = _arch(["SWM"], [f(0.5)])
    d = ch.season_matched_drop(prev, cur)
    assert d[0, 0] == pytest.approx(0.7 - 0.5)  # median of 0.8 and 0.6
    assert d[0, 1] == pytest.approx(0.6 - 0.5)  # first scene invalid there


def test_rebuild_year_uses_only_scenes_after_cutoff():
    f = lambda a: np.full((2, 2), a, np.float32)  # noqa: E731
    a = _arch(["FIM", "SWM", "SIM"], [f(0.9), f(0.5), f(0.3)])
    a["date_local"] = ["2003-05-23", "2003-09-28", "2003-11-15"]
    a["valid"][2, 0, 0] = False
    nbr, n = ch.rebuild_year(a, "2003-05-31")
    assert nbr[0, 0] == pytest.approx(0.5) and n[0, 0] == 1
    assert nbr[1, 1] == pytest.approx(0.4) and n[1, 1] == 2
    assert n.dtype == np.uint16


def test_mirror_fdr_recovers_planted_crossing():
    rng = np.random.default_rng(2)
    null = rng.normal(0, 1, 200_000)
    tail = rng.normal(6.0, 0.7, 4_000)  # one-sided signal in drops only
    z = np.concatenate([null, tail])
    tab = ch.mirror_fdr(z, -z, [1, 2, 3, 4, 5])
    assert tab["fdr"].is_monotonic_decreasing
    assert tab.loc[tab.k == 5, "fdr"].iloc[0] < 0.01
    assert tab.loc[tab.k == 1, "fdr"].iloc[0] > 0.5
    # null tail count ~ 200k * (1 - Phi(k)): 270 at k=3 (fdr 0.063 > 0.05), 6 at k=4 (0.0015)
    assert ch.choose_k(tab, 0.05) == 4.0
    assert np.isnan(ch.choose_k(tab[tab.k < 4], 0.01))  # never reaches q on this range


def test_otsu_and_gmm_on_two_gaussians_and_unimodal():
    rng = np.random.default_rng(3)
    x = np.concatenate([rng.normal(0.3, 0.05, 20000), rng.normal(0.7, 0.05, 20000)])
    assert ch.otsu_threshold(x) == pytest.approx(0.5, abs=0.02)
    thr, bic1, bic2 = ch.gmm_threshold(x)
    assert thr == pytest.approx(0.5, abs=0.02) and bic2 < bic1
    u = rng.normal(0.5, 0.1, 20000)
    _, b1, b2 = ch.gmm_threshold(u)
    assert b1 <= b2  # BIC favours one component


def test_youden_threshold():
    rng = np.random.default_rng(4)
    x = np.concatenate([rng.normal(0.4, 0.05, 5000), rng.normal(0.7, 0.05, 5000)])
    lab = np.r_[np.zeros(5000, bool), np.ones(5000, bool)]
    cut, j = ch.youden_threshold(x, lab)
    assert cut == pytest.approx(0.55, abs=0.03) and j > 0.9


def test_pack_flags_roundtrip():
    a = np.array([[True, False], [True, True]])
    b = np.array([[False, False], [True, False]])
    p = ch.pack_flags(era_boundary=a, grass_both_wc=b)
    assert p.dtype == np.uint16
    assert (ch.unpack_flags(p, "era_boundary") == a).all()
    assert (ch.unpack_flags(p, "grass_both_wc") == b).all()
    assert not ch.unpack_flags(p, "one_year_dip").any()
    assert p[1, 0] == (1 << ch.FLAG_BITS["era_boundary"]) | (1 << ch.FLAG_BITS["grass_both_wc"])
    with pytest.raises(KeyError):
        ch.pack_flags(nope=a)
    assert len(set(ch.FLAG_BITS.values())) == len(ch.FLAG_BITS) <= 16
