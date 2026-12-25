"""Canopy disturbance detection on annual NBR stacks (M1.6).

Pure numpy on (t, y, x) float32 arrays: NBR is unitless (about -1 to 1), years are integer
season-years, a "drop" is NBR(year - 1) - NBR(year) so a positive value is a loss of canopy signal.
NaN marks masked or missing values and propagates; nothing is bridged or filled.
"""

from __future__ import annotations

import warnings
from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np
import pandas as pd
from numpy.typing import NDArray

F32 = NDArray[np.float32]
Bool = NDArray[np.bool_]

MAD_TO_SIGMA = 1.4826  # normal-consistency constant: sigma = 1.4826 * MAD for Gaussian noise
MIN_OBS = 3  # a season-year needs >= 3 clear observations (ADR 0013 logic)
HORIZON_YEARS = 5  # recovery window after the drop year (De Keersmaecker et al. 2022)
MIN_REC_POINTS = 3  # fewer valid years than this give no recovery slope

# Bit order of the `flags` layer (uint16). Documented in outputs/M1.6/README.md.
FLAG_BITS: dict[str, int] = {
    "era_boundary": 0,
    "slc_off_only_year": 1,
    "thin_neighbour": 2,
    "one_year_dip": 3,
    "season_unconfirmed": 4,
    "rec_truncated": 5,
    "second_drop_in_window": 6,
    "shadow_flag_either_year": 7,
    "grass_both_wc": 8,
}


def year_drops(stack: F32, years: Sequence[int]) -> F32:
    """Return drops (t-1, y, x), NBR units: stack[i] - stack[i+1], for drop year years[i+1].

    Positive is a loss. NaN if either year is NaN; years must be consecutive integers.
    """
    if stack.shape[0] != len(years):
        raise ValueError(f"stack has {stack.shape[0]} years, got {len(years)} year labels")
    if np.any(np.diff(np.asarray(years)) != 1):
        raise ValueError("years must be consecutive (no gap bridging)")
    return (stack[:-1] - stack[1:]).astype(np.float32)


def pair_offset_scale(drops: F32, mask: Bool) -> tuple[NDArray, NDArray, NDArray]:
    """Return per-pair (median, sigma, n) over `mask` cells; drops in NBR units, sigma = 1.4826 MAD.

    NaN median and sigma for a pair with no finite value in the mask.
    """
    n_pairs = drops.shape[0]
    med = np.full(n_pairs, np.nan)
    sig = np.full(n_pairs, np.nan)
    cnt = np.zeros(n_pairs, dtype=np.int64)
    for i in range(n_pairs):
        v = drops[i][mask]
        v = v[np.isfinite(v)]
        cnt[i] = v.size
        if v.size:
            m = float(np.median(v))
            med[i] = m
            sig[i] = MAD_TO_SIGMA * float(np.median(np.abs(v - m)))
    return med, sig, cnt


def standardise(drops: F32, med: NDArray, sigma: NDArray) -> tuple[F32, F32]:
    """Return (corr, z): drop minus the pair median (NBR units) and corr / pair sigma (unitless)."""
    corr = (drops - med.astype(np.float32)[:, None, None]).astype(np.float32)
    with np.errstate(invalid="ignore", divide="ignore"):
        z = (corr / sigma.astype(np.float32)[:, None, None]).astype(np.float32)
    return corr, z


def eligible_pairs(
    years: Sequence[int], n_obs: NDArray, first_drop_year: int, min_obs: int = MIN_OBS
) -> Bool:
    """Return bool (t-1, y, x): both years have n_obs >= min_obs and the drop year is searchable.

    `n_obs` is (t, y, x) clear observations per year (count); `first_drop_year` is the first
    season-year allowed as a drop year (earlier pairs touch the pre-SLC-failure baseline).
    """
    ok = n_obs >= min_obs
    pair_ok = ok[:-1] & ok[1:]
    yrs = np.asarray(years)[1:]
    return pair_ok & (yrs >= first_drop_year)[:, None, None]


def largest_drop(corr: F32, z: F32, eligible: Bool, k: float | None = None) -> dict[str, NDArray]:
    """Return the largest eligible drop per cell, unthresholded and (if k) among pairs with z >= k.

    Keys: `idx` (int16 pair index, -1 = none), `corr` (NBR units), `z`; with k also `idx_k`,
    `corr_k`, `z_k`. "Largest" is the maximum of the offset-corrected drop. Ties go to the earliest
    pair; cells with no eligible finite pair give idx -1 and NaN.
    """

    def _argmax(vals: F32, ok: Bool) -> tuple[NDArray, F32, F32]:
        v = np.where(ok & np.isfinite(vals), vals, -np.inf)
        idx = np.argmax(v, axis=0)
        top = np.take_along_axis(v, idx[None], axis=0)[0]
        none = ~np.isfinite(top)
        zz = np.take_along_axis(z, idx[None], axis=0)[0]
        idx = np.where(none, -1, idx).astype(np.int16)
        return idx, np.where(none, np.nan, top).astype(np.float32), np.where(none, np.nan, zz)

    out: dict[str, NDArray] = {}
    out["idx"], out["corr"], out["z"] = _argmax(corr, eligible)
    if k is not None:
        with np.errstate(invalid="ignore"):
            q = eligible & (z >= k)
        out["idx_k"], out["corr_k"], out["z_k"] = _argmax(corr, q)
    return out


def recovery(
    stack: F32, years: Sequence[int], idx: NDArray, valid: Bool | None = None
) -> dict[str, NDArray]:
    """Return recovery after the drop year per cell, NBR per year (positive = regrowth).

    `idx` is the pair index from `largest_drop` (drop year = years[idx + 1]; -1 = none). Window is
    drop year y, y+1 ... y+5 (annual values, `valid` False values dropped). Keys: `slope_ts`
    (Theil-Sen, needs >= 3 valid points), `yryr` ((NBR(y+5) - NBR(y)) / 5 as De Keersmaecker et al.
    2022 with single annual values; NaN when y+5 is missing or beyond the series), `n_rec` (valid
    years used, int16), `truncated` (bool, y + 5 beyond the last year).
    """
    t, ny, nx = stack.shape
    h = HORIZON_YEARS
    vals = stack if valid is None else np.where(valid, stack, np.nan).astype(np.float32)
    y0 = idx.astype(np.int64) + 1  # index of the drop year in the stack
    has = idx >= 0
    rows, cols = np.indices((ny, nx))
    win = np.full((h + 1, ny, nx), np.nan, dtype=np.float32)
    for j in range(h + 1):
        tj = y0 + j
        ok = has & (tj < t)
        win[j] = np.where(ok, vals[np.clip(tj, 0, t - 1), rows, cols], np.nan)
    n_rec = np.isfinite(win).sum(axis=0).astype(np.int16)
    slopes = []
    for a in range(h + 1):
        for b in range(a + 1, h + 1):
            slopes.append((win[b] - win[a]) / np.float32(b - a))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        ts = np.nanmedian(np.stack(slopes), axis=0)
    slope = np.where(n_rec >= MIN_REC_POINTS, ts, np.nan).astype(np.float32)
    yryr = ((win[h] - win[0]) / np.float32(h)).astype(np.float32)
    truncated = has & (y0 + h > t - 1)
    return {"slope_ts": slope, "yryr": yryr, "n_rec": n_rec, "truncated": truncated}


def _season_median(valid: Bool, vals: F32, mask: Bool) -> F32:
    """Median over the scenes selected by `mask` of vals where valid; NaN if none (NBR units)."""
    sel = np.where(valid[mask], vals[mask], np.nan)
    if sel.shape[0] == 0:
        return np.full(vals.shape[1:], np.nan, dtype=np.float32)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        return np.nanmedian(sel, axis=0).astype(np.float32)


def season_matched_drop(
    arch_prev: Mapping[str, Any],
    arch_y: Mapping[str, Any],
    index: str = "nbr",
    method: str = "none",
    seasons: Sequence[str] | None = None,
) -> F32:
    """Return the drop in NBR units using only seasons present in both years (y-1 minus y).

    Archives come from `composites.unpack_landsat_archive`. Per season: median of valid per-scene
    values in each year, differenced; the result is the median over seasons (restricted to
    `seasons` if given). NaN where no season is shared or valid in both years.
    """
    sp, sy = np.asarray(arch_prev["season"]), np.asarray(arch_y["season"])
    ip, iy = arch_prev["indices"][method][index], arch_y["indices"][method][index]
    shared = sorted(set(sp) & set(sy))
    if seasons is not None:
        shared = [s for s in shared if s in set(seasons)]
    shape = iy.shape[1:]
    if not shared:
        return np.full(shape, np.nan, dtype=np.float32)
    per = []
    for s in shared:
        a = _season_median(arch_prev["valid"], ip, sp == s)
        b = _season_median(arch_y["valid"], iy, sy == s)
        per.append(a - b)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        return np.nanmedian(np.stack(per), axis=0).astype(np.float32)


def rebuild_year(
    arch: Mapping[str, Any], after: str, index: str = "nbr", method: str = "none"
) -> tuple[F32, NDArray]:
    """Return (median NBR, n_obs) of the scenes dated strictly after `after` (YYYY-MM-DD).

    Used to rebuild season-year 2003 without the pre-SLC-failure baseline scenes. n_obs counts
    valid observations per cell (uint16 range); NBR is NaN where there are none.
    """
    d = np.asarray(arch["date_local"])
    sel = d > after
    valid = arch["valid"][sel]
    vals = arch["indices"][method][index][sel]
    n = valid.sum(axis=0).astype(np.uint16)
    return _season_median(valid, vals, np.ones(valid.shape[0], dtype=bool)), n


def mirror_fdr(z_drop: NDArray, z_rise: NDArray, ks: Sequence[float]) -> pd.DataFrame:
    """Return the mirror-null table: per k (multiples of the noise scale) drops, rises, FDR.

    `z_drop` holds standardised drops of every eligible (cell, pair) and `z_rise` the same values
    sign-flipped (so a rise is a positive entry). FDR(k) = #(z_rise >= k) / #(z_drop >= k); NaN
    when there are no drops. The estimate is conservative where recovery adds rises.
    """
    zd = np.asarray(z_drop)[np.isfinite(z_drop)]
    zr = np.asarray(z_rise)[np.isfinite(z_rise)]
    rows = []
    for k in ks:
        nd, nr = int((zd >= k).sum()), int((zr >= k).sum())
        rows.append(
            {"k": float(k), "n_drop": nd, "n_rise": nr, "fdr": nr / nd if nd else float("nan")}
        )
    return pd.DataFrame(rows)


def choose_k(table: pd.DataFrame, q: float) -> float:
    """Return the smallest k (noise-scale multiple) in `table` whose FDR <= q; NaN if none."""
    ok = table[(table["fdr"] <= q) & table["fdr"].notna()]
    return float(ok["k"].min()) if len(ok) else float("nan")


def otsu_threshold(x: NDArray, bins: int = 256) -> float:
    """Return the Otsu threshold of `x` (same units as x): maximises between-class variance."""
    v = np.asarray(x, dtype=np.float64)
    v = v[np.isfinite(v)]
    hist, edges = np.histogram(v, bins=bins)
    mid = 0.5 * (edges[:-1] + edges[1:])
    w = hist.astype(np.float64)
    w0 = np.cumsum(w)
    w1 = w0[-1] - w0
    m0 = np.cumsum(w * mid) / np.where(w0 > 0, w0, 1)
    m1 = (np.sum(w * mid) - np.cumsum(w * mid)) / np.where(w1 > 0, w1, 1)
    between = w0 * w1 * (m0 - m1) ** 2
    return float(mid[int(np.argmax(between))])


def gmm_threshold(x: NDArray, seed: int = 0) -> tuple[float, float, float]:
    """Return (threshold, bic_1, bic_2): equal-posterior point of a 2-Gaussian fit to `x`.

    Threshold is in x units, between the two component means (NaN if the fit has one component
    degenerate). BIC is the Bayesian information criterion of 1 and 2 components; lower is better.
    """
    from sklearn.mixture import GaussianMixture

    v = np.asarray(x, dtype=np.float64)
    v = v[np.isfinite(v)][:, None]
    g1 = GaussianMixture(1, random_state=seed).fit(v)
    g2 = GaussianMixture(2, n_init=3, random_state=seed).fit(v)
    order = np.argsort(g2.means_[:, 0])
    lo, hi = g2.means_[order, 0]
    grid = np.linspace(lo, hi, 4001)[:, None]
    p = g2.predict_proba(grid)[:, order]
    cross = np.where(np.diff(np.sign(p[:, 0] - p[:, 1])) != 0)[0]
    thr = float(grid[cross[0], 0]) if len(cross) else float("nan")
    return thr, float(g1.bic(v)), float(g2.bic(v))


def youden_threshold(x: NDArray, positive: NDArray) -> tuple[float, float]:
    """Return (cut, J): value of `x` maximising sensitivity + specificity - 1 for `positive` labels.

    A cell is called positive when x >= cut. x in its own units, J in 0-1.
    """
    v = np.asarray(x, dtype=np.float64)
    lab = np.asarray(positive, dtype=bool)
    ok = np.isfinite(v)
    v, lab = v[ok], lab[ok]
    order = np.argsort(v)
    v, lab = v[order], lab[order]
    n_pos, n_neg = lab.sum(), (~lab).sum()
    # cut between v[i-1] and v[i]: negatives below, positives at or above
    tp = n_pos - np.concatenate([[0], np.cumsum(lab)[:-1]])
    tn = np.concatenate([[0], np.cumsum(~lab)[:-1]])
    j = tp / n_pos + tn / n_neg - 1
    i = int(np.argmax(j))
    return float(v[i]), float(j[i])


def pack_flags(**flags: NDArray) -> NDArray[np.uint16]:
    """Pack named bool arrays into a uint16 bitfield using FLAG_BITS (unknown names raise)."""
    unknown = set(flags) - set(FLAG_BITS)
    if unknown:
        raise KeyError(f"unknown flags {sorted(unknown)}")
    out = None
    for name, arr in flags.items():
        bit = (np.asarray(arr, dtype=bool).astype(np.uint16)) << np.uint16(FLAG_BITS[name])
        out = bit if out is None else out | bit
    if out is None:
        raise ValueError("no flags given")
    return out.astype(np.uint16)


def unpack_flags(packed: NDArray, name: str) -> Bool:
    """Return the bool array of flag `name` from a packed uint16 bitfield."""
    return ((packed.astype(np.uint16) >> np.uint16(FLAG_BITS[name])) & 1).astype(bool)
