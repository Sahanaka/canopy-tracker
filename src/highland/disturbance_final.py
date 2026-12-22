"""M1.6 phase 2: detection at the owner-chosen FDR level, layers, flags, sensitivity, terrain.

All functions are numpy on (t, y, x) NBR stacks (unitless) so they can be tested on tiny arrays.
`final_stage` wires them to outputs/M1.5 and writes outputs/M1.6.
"""

from __future__ import annotations

import warnings
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from highland import change as ch
from highland import disturbance_run as dr

HA_PER_CELL = 0.09  # 30 m x 30 m cell, hectares
SHADOW_FLAG_SHARE = 0.5  # ADR 0022 binary flag: shadow_share >= 0.5
F32 = NDArray[np.float32]
Bool = NDArray[np.bool_]


def boundary_pairs(years: list[int]) -> NDArray[np.bool_]:
    """Return bool (t-1,): True where the drop year crosses a sensor-era boundary."""
    return np.array([y in dr.ERA_BOUNDARY_DROP_YEARS for y in years[1:]])


def curve_table(z: F32, elig_curve: Bool, mask: Bool, sig: NDArray) -> pd.DataFrame:
    """Return the mirror-test table (pair and cell level) on eligible pairs inside `mask`."""
    zv = z[elig_curve]
    zv = zv[np.isfinite(zv)]
    tab = ch.mirror_fdr(zv, -zv, dr.K_GRID)
    ok = elig_curve & np.isfinite(z)
    zmax = np.where(ok, z, -np.inf).max(axis=0)
    zmin = np.where(ok, z, np.inf).min(axis=0)
    has = np.isfinite(zmax) & mask
    cd = np.array([(zmax[has] >= k).sum() for k in dr.K_GRID])
    cr = np.array([(-zmin[has] >= k).sum() for k in dr.K_GRID])
    tab["cells_drop"], tab["cells_rise"] = cd, cr
    tab["fdr_cell"] = np.where(cd > 0, cr / np.maximum(cd, 1), np.nan)
    tab["share_mask_cells"] = cd / max(int(mask.sum()), 1)
    tab["sigma_median_nbr"] = [float(np.nanmedian(k * sig)) for k in dr.K_GRID]
    return tab


def detect(
    nbr: F32,
    n_obs: NDArray,
    years: list[int],
    mask: Bool,
    inside: Bool,
    first_drop_year: int,
    q: float | None = None,
    k: float | None = None,
    exclude_boundary: bool = False,
) -> dict[str, Any]:
    """Offset-correct, find the mirror-test k for `q` (or use `k`), and the largest qualifying drop.

    Offsets and noise scales are taken over `mask` cells. Returns arrays (idx, corr, z, idx_k,
    corr_k, z_k from `change.largest_drop`; drops, corr_all, z_all (t-1, y, x); elig), the table
    and k. Cells with no qualifying pair have idx_k = -1. Era-boundary pairs are never used to set
    k; they take part in detection unless `exclude_boundary`.
    """
    drops = ch.year_drops(nbr, years)
    med, sig, _ = ch.pair_offset_scale(drops, mask)
    corr, z = ch.standardise(drops, med, sig)
    bnd = boundary_pairs(years)
    elig = ch.eligible_pairs(years, n_obs, first_drop_year) & inside[None]
    table = curve_table(z, elig & mask[None] & ~bnd[:, None, None], mask, sig)
    if k is None:
        if q is None:
            raise ValueError("give q or k")
        k = ch.choose_k(table, q)
    elig_det = elig & ~bnd[:, None, None] if exclude_boundary else elig
    res = ch.largest_drop(corr, z, elig_det, k)
    res.update(
        {
            "k": k,
            "table": table,
            "med": med,
            "sig": sig,
            "drops": drops,
            "corr_all": corr,
            "z_all": z,
            "elig": elig,
        }
    )
    return res


def take(a: NDArray, idx: NDArray, off: int = 0, fill: float = np.nan) -> NDArray:
    """Return a[idx + off] along axis 0 per cell; `fill` where idx < 0 or idx + off is out of range."""  # noqa: E501
    t = a.shape[0]
    j = idx + off
    ok = (idx >= 0) & (j >= 0) & (j < t)
    out = np.take_along_axis(a, np.clip(j, 0, t - 1)[None].astype(np.int64), axis=0)[0]
    return np.where(ok, out, fill).astype(a.dtype if a.dtype.kind == "f" else np.float32)


def event_layers(
    nbr: F32,
    n_obs: NDArray,
    years: list[int],
    det: dict[str, Any],
    mask: Bool,
    cos_i: F32,
    shadow_share: F32,
) -> dict[str, NDArray]:
    """Return per-cell event layers for the event pair (qualifying largest drop, else largest).

    Keys include idx_f (pair index, -1 none), detected (bool), drop_year (float, NaN none),
    drop_corr/drop_raw/z (NBR units / unitless), pre/post/next NBR, recovery layers
    (`slope_ts`, `yryr`, `n_rec`, `truncated`), `one_year_dip`, `second_drop`, `thin_neighbour`,
    terrain layers and counts.
    """
    k, z, elig = det["k"], det["z_all"], det["elig"]
    detected = (det["idx_k"] >= 0) & mask
    idx_f = np.where(det["idx_k"] >= 0, det["idx_k"], det["idx"]).astype(np.int64)
    has = idx_f >= 0
    yi = idx_f + 1
    t = len(years)
    out: dict[str, NDArray] = {"idx_f": idx_f, "detected": detected, "has": has}
    yarr = np.asarray(years, dtype=np.float32)
    out["drop_year"] = np.where(has, yarr[np.clip(yi, 0, t - 1)], np.nan).astype(np.float32)
    out["drop_corr"] = take(det["corr_all"], idx_f)
    out["drop_raw"] = take(det["drops"], idx_f)
    out["z"] = take(z, idx_f)
    out["pre_nbr"] = take(nbr, idx_f)  # nbr index idx_f = year before the drop year
    out["post_nbr"] = take(nbr, idx_f, 1)
    out["nbr_next"] = take(nbr, idx_f, 2)
    rec = ch.recovery(nbr, years, idx_f.astype(np.int16), valid=n_obs >= ch.MIN_OBS)
    out.update(rec)
    # one-year dip: the next pair is a significant rise (mirror of the detection rule, z <= -k)
    zj = take(z, idx_f, 1)
    ej = take(elig.astype(np.float32), idx_f, 1, 0.0) > 0
    out["one_year_dip"] = has & ej & (zj <= -k)
    second = np.zeros_like(has)
    for off in range(1, ch.HORIZON_YEARS + 1):
        ok = has & (take(elig.astype(np.float32), idx_f, off, 0.0) > 0)
        second |= ok & (take(z, idx_f, off) >= k)
    out["second_drop"] = second
    nxt = np.clip(yi + 1, 0, t - 1)
    out["thin_neighbour"] = has & ((yi + 1 >= t) | (np.take_along_axis(n_obs, nxt[None], 0)[0] < 3))
    out["n_valid_years"] = (n_obs >= ch.MIN_OBS).sum(axis=0).astype(np.int16)
    out["n_eligible_pairs"] = elig.sum(axis=0).astype(np.int16)
    out["d_cos_i"] = take(cos_i, idx_f, 1) - take(cos_i, idx_f)
    out["cos_i_post"] = take(cos_i, idx_f, 1)
    out["shadow_pre"] = take(shadow_share, idx_f)
    out["shadow_post"] = take(shadow_share, idx_f, 1)
    return out


def season_pair_layers(
    m15: Path, years: list[int], mask: Bool, first_drop_year: int
) -> dict[str, NDArray]:
    """Return season-matched and SWM-only drops per pair (t-1, y, x), NBR units, NaN if none.

    Only drop years >= `first_drop_year` are computed (archives are read two years at a time).
    Also gives standardised versions: offset and noise scale over `mask` cells, per pair.
    """
    from highland.composites import unpack_landsat_archive

    n_pairs = len(years) - 1
    sm = np.full((n_pairs,) + mask.shape, np.nan, np.float32)
    swm = sm.copy()
    prev = None
    for i, y in enumerate(years):
        if y < first_drop_year - 1:
            continue
        cur = unpack_landsat_archive(m15 / "scenes" / f"ls_{y}.npz", methods=["none"])
        if prev is not None:
            sm[i - 1] = ch.season_matched_drop(prev, cur)
            swm[i - 1] = ch.season_matched_drop(prev, cur, seasons=["SWM"])
        prev = cur
    out: dict[str, NDArray] = {"sm": sm, "swm": swm}
    for name, arr in (("sm", sm), ("swm", swm)):
        md, sg, _ = ch.pair_offset_scale(arr, mask)
        c, z = ch.standardise(arr, md, sg)
        out[f"{name}_corr"], out[f"{name}_z"] = c, z
    return out


def counts_by_year(year_of_detection: NDArray, years: list[int]) -> pd.DataFrame:
    """Return detections per season-year: cells and hectares (30 m cells, 0.09 ha); year 0 = none."""  # noqa: E501
    rows = []
    for y in years:
        n = int((year_of_detection == y).sum())
        rows.append({"year": y, "n_cells": n, "area_ha": n * HA_PER_CELL})
    return pd.DataFrame(rows)


def share_table(det_year: NDArray, flags: dict[str, Bool], years: list[int]) -> pd.DataFrame:
    """Return per-flag detection counts and shares (0-1) of detected cells, overall."""
    d = det_year > 0
    n = int(d.sum())
    rows = [{"flag": "detected", "n_cells": n, "share_of_detected": 1.0 if n else float("nan")}]
    for k, m in flags.items():
        c = int((m & d).sum())
        rows.append({"flag": k, "n_cells": c, "share_of_detected": c / n if n else float("nan")})
    return pd.DataFrame(rows)


def rank_auc(case: NDArray, control: NDArray) -> float:
    """Return P(case > control) + 0.5 P(tie) (0-1) by ranks; NaN if either group is empty."""
    from scipy.stats import rankdata

    a, b = case[np.isfinite(case)], control[np.isfinite(control)]
    if a.size == 0 or b.size == 0:
        return float("nan")
    r = rankdata(np.concatenate([a, b]))
    return float((r[: a.size].sum() - a.size * (a.size + 1) / 2) / (a.size * b.size))


def quintile_table(
    x: NDArray, mask: Bool, detected: Bool, drop_corr: NDArray, shadow_flag: Bool
) -> pd.DataFrame:
    """Return detection rates by quintile of `x` over `mask` cells (edges from the data).

    Columns: quintile, x range, n mask cells, n detected, rate (0-1) and rate without
    shadow-flagged cells.
    """
    ok = mask & np.isfinite(x)
    edges = np.percentile(x[ok], [0, 20, 40, 60, 80, 100])
    rows = []
    for q in range(5):
        lo, hi = edges[q], edges[q + 1]
        m = ok & (x >= lo) & ((x < hi) if q < 4 else (x <= hi))
        ns = m & ~shadow_flag
        rows.append(
            {
                "quintile": q + 1,
                "x_lo": float(lo),
                "x_hi": float(hi),
                "n_cells": int(m.sum()),
                "n_detected": int((m & detected).sum()),
                "rate": float((m & detected).sum() / max(m.sum(), 1)),
                "rate_without_shadow_flag": float((ns & detected).sum() / max(ns.sum(), 1)),
                "median_drop_corr": float(np.nanmedian(drop_corr[m])) if m.any() else float("nan"),
            }
        )
    return pd.DataFrame(rows)


def cos_regression(
    corr: F32, cos_i: F32, mask: Bool, years: list[int], first_drop_year: int
) -> pd.DataFrame:
    """Return per-pair R^2 (0-1) and slope (NBR per unit cos i) of drop_corr on d_cos_i."""
    rows = []
    for p, y in enumerate(years[1:]):
        if y < first_drop_year:
            continue
        d = cos_i[p + 1] - cos_i[p]
        m = mask & np.isfinite(d) & np.isfinite(corr[p])
        x, v = d[m].astype(np.float64), corr[p][m].astype(np.float64)
        if x.size < 10:
            continue
        r = np.corrcoef(x, v)[0, 1]
        slope = float(np.polyfit(x, v, 1)[0])
        rows.append({"drop_year": y, "n": int(m.sum()), "r2": float(r**2), "slope": slope})
    return pd.DataFrame(rows)


def stratified_sample(det_year: NDArray, strata: NDArray, n: int, seed: int) -> NDArray[np.int64]:
    """Return flat indices of up to `n` detected cells, drawn evenly across `strata`.

    Quota per stratum is n // n_strata (remainder to the largest strata); small strata give all.
    """
    rng = np.random.default_rng(seed)
    flat = np.flatnonzero(det_year.ravel() > 0)
    lab = strata.ravel()[flat]
    levels, counts = np.unique(lab, return_counts=True)
    quota = {lv: n // len(levels) for lv in levels}
    for lv in levels[np.argsort(-counts)][: n - sum(quota.values())]:
        quota[lv] += 1
    pick: list[int] = []
    short = 0
    for lv in levels:
        pool = flat[lab == lv]
        take_n = min(quota[lv], pool.size)
        short += quota[lv] - take_n
        pick.extend(rng.choice(pool, take_n, replace=False).tolist())
    if short:  # fill the shortfall from cells not yet drawn
        rest = np.setdiff1d(flat, np.array(pick))
        pick.extend(rng.choice(rest, min(short, rest.size), replace=False).tolist())
    return np.array(sorted(pick), dtype=np.int64)


def quiet() -> None:
    """Silence all-NaN slice warnings from nan-aware reductions."""
    warnings.simplefilter("ignore", RuntimeWarning)


EPOCH = np.datetime64("2000-01-01")


def first_low_scene(
    m15: Path, years: list[int], drop_year: NDArray, thr: F32
) -> dict[str, NDArray]:
    """Return the first scene falling below `thr` (NBR) in the window [start of y-1, end of y].

    `drop_year` (y, per cell, 0 = none) and `thr` (NBR, pre-drop level minus k x sigma_pair).
    The window is the two season-years y-1 and y of the per-scene archive (Dec to Nov). Keys:
    `days` (float32, days since 2000-01-01 of the first valid scene below thr, NaN none),
    `season_year` (float32, y-1 or y of that scene), `n_low` (int16, scenes below thr).
    """
    from highland.composites import unpack_landsat_archive

    shape = drop_year.shape
    days = np.full(shape, np.nan, np.float32)
    sy_out = np.full(shape, np.nan, np.float32)
    n_low = np.zeros(shape, np.int16)
    for y in sorted(int(v) for v in np.unique(drop_year) if v > 0):
        cells = drop_year == y
        arcs = [
            unpack_landsat_archive(m15 / "scenes" / f"ls_{yy}.npz", ["none"]) for yy in (y - 1, y)
        ]
        d = np.concatenate([np.asarray(a["date_local"], dtype="datetime64[D]") for a in arcs])
        sy = np.concatenate(
            [np.full(len(a["date_local"]), yy) for a, yy in zip(arcs, (y - 1, y), strict=True)]
        )
        val = np.concatenate([a["indices"]["none"]["nbr"][:, cells] for a in arcs])
        ok = np.concatenate([a["valid"][:, cells] for a in arcs])
        low = ok & (val < thr[cells][None])
        first = np.argmax(low, axis=0)
        anyl = low.any(axis=0)
        days[cells] = np.where(anyl, (d[first] - EPOCH).astype(np.float32), np.nan)
        sy_out[cells] = np.where(anyl, sy[first], np.nan)
        n_low[cells] = low.sum(axis=0)
    return {"days": days, "season_year": sy_out, "n_low": n_low}


def severity_summary(drop_corr: NDArray, pre: NDArray, post: NDArray) -> dict[str, float]:
    """Return the severity of detected drops (NBR units): drop_corr and post-drop NBR levels."""
    return {
        "drop_corr_min": float(np.nanmin(drop_corr)),
        "drop_corr_median": float(np.nanmedian(drop_corr)),
        "pre_nbr_median": float(np.nanmedian(pre)),
        "post_nbr_min": float(np.nanmin(post)),
        "post_nbr_median": float(np.nanmedian(post)),
        "post_nbr_p10_p90": [float(v) for v in np.nanpercentile(post, [10, 90])],
        "share_post_nbr_below_0": float(np.mean(post[np.isfinite(post)] < 0)),
        "share_post_nbr_below_0.1": float(np.mean(post[np.isfinite(post)] < 0.1)),
    }


def fdr_uncertainty(table: pd.DataFrame, k: float, step: float = 0.25) -> dict[str, float]:
    """Return the Poisson error of the FDR at k and its values at k -/+ one grid step."""
    r = table[np.isclose(table.k, k)].iloc[0]
    out = {
        "n_drop": int(r.n_drop),
        "n_rise": int(r.n_rise),
        "fdr": float(r.fdr),
        "fdr_poisson_se": float(np.sqrt(r.n_rise) / r.n_drop),
    }
    for lab, kk in (("k_minus_step", k - step), ("k_plus_step", k + step)):
        m = table[np.isclose(table.k, kk)]
        out[f"fdr_{lab}"] = float(m.fdr.iloc[0]) if len(m) else float("nan")
        out[f"n_drop_{lab}"] = int(m.n_drop.iloc[0]) if len(m) else 0
    return out


# ---- orchestration -------------------------------------------------------------------------------


def load_shadow(m15: Path, years: list[int]) -> tuple[F32, F32]:
    """Return (shadow_share, cos_i_mean) stacks (t, y, x) from the M1.5 per-year shadow layers."""
    sh, ci = [], []
    for y in years:
        a, nm, _ = dr.read_bands(m15 / f"ls_{y}_shadow.tif")
        sh.append(a[nm["shadow_share"]])
        ci.append(a[nm["cos_i_mean"]])
    return np.stack(sh).astype(np.float32), np.stack(ci).astype(np.float32)


def terrain_layers(out: Path, aoi: Any, gb: Any) -> tuple[F32, F32]:
    """Return (elevation m, slope deg) on the Landsat grid; cached in terrain_landsat.tif."""
    from highland import terrain as T
    from highland.io import write_cog

    path = out / "terrain_landsat.tif"
    if path.exists():
        a, _, _ = dr.read_bands(path)
        return a[0], a[1]
    dem = T.load_cop_dem(aoi, T.nested_geobox(gb, 1, buffer_m=30.0))
    st = T.terrain_stack(dem.values, 30.0)[:, 1:-1, 1:-1]
    if st.shape[1:] != tuple(gb.shape):
        raise RuntimeError(f"terrain shape {st.shape} != grid {gb.shape}")
    write_cog(
        st[:2],
        path,
        gb.transform,
        dr.CRS,
        float("nan"),
        descriptions=["elevation_m", "slope_deg"],
        tags={"note": "Copernicus GLO-30 DSM bilinear to 30 m, Horn slope; ADR 0015"},
    )
    return st[0], st[1]


def final_stage(
    root: Path, out: Path, m15: Path, q: float, first_drop_year: int, q_alt: tuple[float, ...]
) -> dict[str, Any]:
    """Run detection at `q`, write the rasters and tables, and return the numbers for the ADRs."""
    from highland.aoi import load_aoi
    from highland.inventory import aoi_inside_mask
    from highland.io import write_cog

    quiet()
    aoi = load_aoi()
    gb = dr.load_grid(m15)
    inside = aoi_inside_mask(aoi, gb)
    years = dr.YEARS
    nbr, cnt = dr.load_stack(m15)
    n_obs = cnt["n_obs"]
    fs, nm, _ = dr.read_bands(out / "forest_start.tif")
    primary, union = fs[nm["forest_start"]] > 0, fs[nm["forest_union"]] > 0
    inter, wc_u = fs[nm["forest_intersection"]] > 0, fs[nm["wc_union"]] > 0
    gf = [np.nan_to_num(fs[nm[f"grass_frac_{y}"]]) for y in (2020, 2021)]
    grass_both = (gf[0] >= 0.5) & (gf[1] >= 0.5) & inside  # majority in both WorldCover versions
    grass_pure = (gf[0] >= 0.999) & (gf[1] >= 0.999) & inside
    shadow_share, cos_i = load_shadow(m15, years)
    elev, slope = terrain_layers(out, aoi, gb)
    summ = pd.read_csv(m15 / "composite_summary.csv").set_index("season_year")
    slc_only = np.array([bool(summ.loc[y, "slc_off_only"]) for y in years])

    det = detect(nbr, n_obs, years, primary, inside, first_drop_year, q=q)
    k = det["k"]
    ev = event_layers(nbr, n_obs, years, det, primary, cos_i, shadow_share)
    det_mask = ev["detected"]
    idx_f = ev["idx_f"]
    yi = np.clip(idx_f + 1, 0, len(years) - 1)

    sp = season_pair_layers(m15, years, primary, first_drop_year)
    sm_corr, sm_z = take(sp["sm_corr"], idx_f), take(sp["sm_z"], idx_f)
    swm_z = take(sp["swm_z"], idx_f)
    sm_raw, swm_raw = take(sp["sm"], idx_f), take(sp["swm"], idx_f)
    season_unconf = det_mask & np.isfinite(sm_z) & (sm_z < k)
    swm_unconf = det_mask & np.isfinite(swm_z) & (swm_z < k)

    dy = np.where(det_mask, ev["drop_year"], 0).astype(np.uint16)
    bnd_year = np.isin(ev["drop_year"], dr.ERA_BOUNDARY_DROP_YEARS)
    sh_flag = (np.nan_to_num(ev["shadow_pre"]) >= SHADOW_FLAG_SHARE) | (
        np.nan_to_num(ev["shadow_post"]) >= SHADOW_FLAG_SHARE
    )
    flags = {
        "era_boundary": det_mask & bnd_year,
        "slc_off_only_year": det_mask & (slc_only[yi] | slc_only[np.clip(yi - 1, 0, None)]),
        "thin_neighbour": det_mask & ev["thin_neighbour"],
        "one_year_dip": det_mask & ev["one_year_dip"],
        "season_unconfirmed": season_unconf,
        "rec_truncated": det_mask & ev["truncated"],
        "second_drop_in_window": det_mask & ev["second_drop"],
        "shadow_flag_either_year": ev["has"] & sh_flag,
        "grass_both_wc": grass_both,
    }
    packed = ch.pack_flags(**flags)

    # first low scene: threshold = pre-drop annual NBR - k x sigma_pair
    thr = (
        ev["pre_nbr"]
        - k * take(np.broadcast_to(det["sig"][:, None, None], det["z_all"].shape), idx_f)
    ).astype(np.float32)
    fl = first_low_scene(m15, years, np.where(det_mask, ev["drop_year"], 0).astype(np.int64), thr)

    # ---- rasters --------------------------------------------------------------------------------
    desc_mag = ["drop_corr", "drop_raw", "z"]
    write_cog(
        dy,
        out / "disturbance_year.tif",
        gb.transform,
        dr.CRS,
        0,
        descriptions=["year"],
        tags={"note": "season-year (Dec-Nov) of the qualifying largest drop; 0 = none"},
    )
    mag = np.stack([np.where(det_mask, ev[v], np.nan) for v in ("drop_corr", "drop_raw", "z")])
    write_cog(
        mag.astype(np.float32),
        out / "disturbance_magnitude.tif",
        gb.transform,
        dr.CRS,
        float("nan"),
        descriptions=desc_mag,
        tags={"note": f"NBR units (drop_corr, drop_raw) and unitless z; q={q}, k={k}"},
    )
    lay = {
        "detected": det_mask, "drop_year": ev["drop_year"], "drop_corr": ev["drop_corr"],
        "z": ev["z"], "pre_nbr": ev["pre_nbr"], "post_nbr": ev["post_nbr"],
        "nbr_next": ev["nbr_next"], "season_matched_drop": sm_raw, "season_matched_z": sm_z,
        "swm_drop": swm_raw, "swm_z": swm_z, "slope_ts": ev["slope_ts"], "yryr": ev["yryr"],
        "n_rec": ev["n_rec"], "n_valid_years": ev["n_valid_years"],
        "n_eligible_pairs": ev["n_eligible_pairs"], "d_cos_i": ev["d_cos_i"],
        "shadow_share_pre": ev["shadow_pre"], "shadow_share_post": ev["shadow_post"],
        "cos_i_mean_post": ev["cos_i_post"],
        "first_low_days_since_2000": fl["days"], "first_low_season_year": fl["season_year"],
        "n_low_scenes": fl["n_low"],
    }  # fmt: skip
    names = list(lay)
    write_cog(np.stack([np.asarray(lay[n], np.float32) for n in names]),
              out / "disturbance_layers.tif", gb.transform, dr.CRS, float("nan"),
              descriptions=names,
              tags={"note": "all AOI cells, unthresholded; event pair = qualifying largest drop, "
                    "else the unthresholded largest drop; NaN outside the AOI"})  # fmt: skip
    write_cog(packed, out / "disturbance_flags.tif", gb.transform, dr.CRS, None,
              descriptions=["flags"], tags={"bits": str(ch.FLAG_BITS)})  # fmt: skip

    # ---- tables ---------------------------------------------------------------------------------
    hist = counts_by_year(dy, years[1:])
    thin_share = []
    boundary = boundary_pairs(years)
    for p, y in enumerate(years[1:]):
        m = primary
        e = det["elig"][p]
        thin_share.append(float(1 - (e & m).sum() / m.sum()) if y >= first_drop_year else np.nan)
    hist["share_mask_cells_pair_ineligible"] = thin_share
    hist["era_boundary_year"] = boundary
    hist["share_of_detections"] = hist.n_cells / max(int(det_mask.sum()), 1)
    hist["n_grass_both"] = [int(((dy == y) & grass_both).sum()) for y in years[1:]]
    for nme in ("season_unconfirmed", "one_year_dip", "thin_neighbour", "rec_truncated"):
        hist[f"n_{nme}"] = [int(((dy == y) & flags[nme]).sum()) for y in years[1:]]
    hist.to_csv(out / "year_histogram.csv", index=False)
    fl_tab = share_table(dy, flags, years)
    conf = {
        "n_detected": int(det_mask.sum()),
        "no_shared_season": int((det_mask & ~np.isfinite(sm_z)).sum()),
        "sm_z_ge_k": int((det_mask & (sm_z >= k)).sum()),
        "sm_z_0_to_k": int((det_mask & (sm_z > 0) & (sm_z < k)).sum()),
        "sm_z_le_0": int((det_mask & (sm_z <= 0)).sum()),
        "swm_not_available": int((det_mask & ~np.isfinite(swm_z)).sum()),
        "swm_z_ge_k": int((det_mask & (swm_z >= k)).sum()),
        "swm_z_0_to_k": int((det_mask & (swm_z > 0) & (swm_z < k)).sum()),
        "swm_z_le_0": int((det_mask & (swm_z <= 0)).sum()),
        "sm_median_corr_detected": float(np.nanmedian(sm_corr[det_mask])),
        "swm_unconfirmed": int(swm_unconf.sum()),
    }
    fl_tab.to_csv(out / "flag_shares.csv", index=False)

    # sensitivity (counts only for q alternatives)
    sens = []

    def add(name: str, kk: float, yr: NDArray) -> None:
        t = counts_by_year(yr, years[1:])
        t.insert(0, "k", kk)
        t.insert(0, "variant", name)
        sens.append(t)

    add("primary_q0.10", k, dy)
    for qa in q_alt:
        d2 = detect(nbr, n_obs, years, primary, inside, first_drop_year, q=qa)
        ev2 = np.where(
            (d2["idx_k"] >= 0) & primary, np.asarray(years[1:])[np.clip(d2["idx_k"], 0, None)], 0
        )
        add(f"primary_q{qa:.2f}", d2["k"], ev2)
    d3 = detect(nbr, n_obs, years, primary, inside, first_drop_year, q=q, exclude_boundary=True)
    yr3 = np.where(
        (d3["idx_k"] >= 0) & primary, np.asarray(years[1:])[np.clip(d3["idx_k"], 0, None)], 0
    )
    add("primary_excl_boundary_years", d3["k"], yr3)
    d4 = detect(nbr, n_obs, years, union, inside, first_drop_year, q=q)
    yr4 = np.where(
        (d4["idx_k"] >= 0) & union, np.asarray(years[1:])[np.clip(d4["idx_k"], 0, None)], 0
    )
    add("union_mask_q0.10", d4["k"], yr4)
    d4["table"].to_csv(out / "threshold_curve_union.csv", index=False)
    d5 = detect(nbr, n_obs, years, inter, inside, first_drop_year, q=q)
    yr5 = np.where(
        (d5["idx_k"] >= 0) & inter, np.asarray(years[1:])[np.clip(d5["idx_k"], 0, None)], 0
    )
    add("intersection_mask_q0.10", d5["k"], yr5)
    d5["table"].to_csv(out / "threshold_curve_intersection.csv", index=False)
    add("primary_excl_shadow_flag", k, np.where(flags["shadow_flag_either_year"], 0, dy))
    add("primary_season_confirmed_only", k, np.where(season_unconf, 0, dy))
    add("primary_excl_thin_neighbour", k, np.where(flags["thin_neighbour"], 0, dy))
    add("primary_excl_grass_both", k, np.where(grass_both, 0, dy))
    add("primary_excl_era_boundary_detections", k, np.where(flags["era_boundary"], 0, dy))
    sens_df = pd.concat(sens, ignore_index=True)
    sens_df.to_csv(out / "sensitivity.csv", index=False)
    totals = sens_df.groupby("variant", sort=False).agg(
        k=("k", "first"), n_cells=("n_cells", "sum")
    )
    totals["area_ha"] = totals.n_cells * HA_PER_CELL

    # terrain
    ok_ev = primary & ev["has"]
    qt = quintile_table(
        ev["cos_i_post"], ok_ev, det_mask, ev["drop_corr"], flags["shadow_flag_either_year"]
    )
    qt.to_csv(out / "terrain_by_cos_i.csv", index=False)
    cr = cos_regression(det["corr_all"], cos_i, primary, years, first_drop_year)
    cr.to_csv(out / "terrain_regression.csv", index=False)
    ter = {
        "n_detected": int(det_mask.sum()),
        "n_detected_without_shadow_flag": int((det_mask & ~flags["shadow_flag_either_year"]).sum()),
        "n_cells_shadow_flag_in_mask": int((flags["shadow_flag_either_year"] & primary).sum()),
        "slope_deg_median_detected": float(np.nanmedian(slope[det_mask])),
        "slope_deg_median_mask": float(np.nanmedian(slope[primary])),
        "elevation_m_median_detected": float(np.nanmedian(elev[det_mask])),
        "elevation_m_median_mask": float(np.nanmedian(elev[primary])),
        "r2_drop_vs_dcos_median": float(cr.r2.median()),
        "r2_drop_vs_dcos_max": float(cr.r2.max()),
    }

    rec_d = det_mask & np.isfinite(ev["slope_ts"])
    recovery_summary = {
        "n_detected": int(det_mask.sum()),
        "n_with_slope": int(rec_d.sum()),
        "slope_ts_median_nbr_per_yr": float(np.nanmedian(ev["slope_ts"][rec_d])),
        "slope_ts_p10_p90": [float(v) for v in np.nanpercentile(ev["slope_ts"][rec_d], [10, 90])],
        "share_slope_positive": float((ev["slope_ts"][rec_d] > 0).mean()),
        "yryr_n": int((det_mask & np.isfinite(ev["yryr"])).sum()),
        "yryr_median": float(np.nanmedian(ev["yryr"][det_mask])),
        "n_truncated": int((det_mask & ev["truncated"]).sum()),
        "n_rec_hist": {int(v): int(((ev["n_rec"] == v) & det_mask).sum()) for v in range(7)},
        "drop_corr_median": float(np.nanmedian(ev["drop_corr"][det_mask])),
        "drop_corr_min_max": [
            float(np.nanmin(ev["drop_corr"][det_mask])),
            float(np.nanmax(ev["drop_corr"][det_mask])),
        ],
    }
    differ = det_mask & (det["idx"] != det["idx_k"])
    srch = ~boundary & (np.asarray(years[1:]) >= first_drop_year)
    # regions of the start-of-period mask against the qualifying drop (primary k)
    qual = det["idx_k"] >= 0
    regions = {}
    for name, m in (
        ("early_and_wc", primary & wc_u),
        ("early_not_wc", primary & ~wc_u),
        ("wc_not_early", wc_u & ~primary & inside),
        ("neither", ~wc_u & ~primary & inside),
    ):
        regions[name] = {
            "n_cells": int(m.sum()),
            "n_qualifying": int((m & qual).sum()),
            "share_qualifying": float((m & qual).sum() / max(m.sum(), 1)),
        }
    # dating: first low scene against the drop season-year
    fl_det = det_mask & np.isfinite(fl["days"])
    prev_y = fl_det & (fl["season_year"] == ev["drop_year"] - 1)
    lag_rows = []
    for y in years[1:]:
        m = det_mask & (dy == y)
        if not m.any():
            continue
        dd = fl["days"][m & np.isfinite(fl["days"])]
        lag_rows.append(
            {
                "drop_year": y,
                "n": int(m.sum()),
                "n_first_low_found": int(dd.size),
                "n_first_low_in_prev_season_year": int((m & prev_y).sum()),
                "first_low_min": str(EPOCH + np.timedelta64(int(dd.min()), "D")) if dd.size else "",
                "first_low_median": str(EPOCH + np.timedelta64(int(np.median(dd)), "D"))
                if dd.size
                else "",
                "first_low_max": str(EPOCH + np.timedelta64(int(dd.max()), "D")) if dd.size else "",
                "median_n_low_scenes": float(np.median(fl["n_low"][m])),
            }
        )
    lag = pd.DataFrame(lag_rows)
    lag.to_csv(out / "first_low_by_year.csv", index=False)
    sev = severity_summary(
        ev["drop_corr"][det_mask], ev["pre_nbr"][det_mask], ev["post_nbr"][det_mask]
    )
    # late events (drop years 2019-2021): per-scene description
    late = []
    t_idx = {y: i for i, y in enumerate(years)}
    for y in (2019, 2020, 2021):
        m = det_mask & (dy == y)
        if not m.any():
            continue
        row = {"drop_year": y, "n": int(m.sum()), "n_grass_both_wc": int((m & grass_both).sum())}
        for off in (-1, 0, 1, 2, 3):
            row[f"median_annual_nbr_y{off:+d}"] = float(np.nanmedian(nbr[t_idx[y] + off][m]))
        row["n_low_scenes_median"] = float(np.median(fl["n_low"][m]))
        row["share_ge2_low_scenes"] = float((fl["n_low"][m] >= 2).mean())
        for off in (1, 2):
            if t_idx[y] + off < len(years):
                row[f"share_back_above_thr_y{off:+d}"] = float(
                    (nbr[t_idx[y] + off][m] >= thr[m]).mean()
                )
        dd = fl["days"][m & np.isfinite(fl["days"])]
        row["first_low_min"] = str(EPOCH + np.timedelta64(int(dd.min()), "D")) if dd.size else ""
        row["first_low_max"] = str(EPOCH + np.timedelta64(int(dd.max()), "D")) if dd.size else ""
        row["first_low_in_prev_season_year"] = int((m & prev_y).sum())
        late.append(row)
    pd.DataFrame(late).to_csv(out / "late_events_2019_2021.csv", index=False)
    no_mirror = det_mask & ~(take(det["elig"].astype(np.float32), idx_f, 1, 0.0) > 0)
    return {
        "q": q,
        "k": k,
        "first_drop_year": first_drop_year,
        "n_mask_cells": int(primary.sum()),
        "n_union_cells": int(union.sum()),
        "n_detected": int(det_mask.sum()),
        "share_of_mask_cells": float(det_mask.sum() / primary.sum()),
        "area_ha": float(det_mask.sum() * HA_PER_CELL),
        "event_pair_differs_from_largest": int(differ.sum()),
        "outside_mask_with_qualifying_drop": int(((det["idx_k"] >= 0) & ~primary & inside).sum()),
        "sigma_by_pair_min_max": [float(np.nanmin(det["sig"][srch])), float(np.nanmax(det["sig"][srch]))],  # noqa: E501
        "nbr_equiv_k_sigma_min_max": [float(k * np.nanmin(det["sig"][srch])), float(k * np.nanmax(det["sig"][srch]))],  # noqa: E501
        "sigma_covers": "non-boundary pairs, drop years 2005-2026 minus 2012, 2013, 2014, 2022",
        "n_searchable_nonboundary_pairs": int(srch.sum()),
        "regions": regions,
        "first_low": {
            "n_found": int(fl_det.sum()),
            "n_in_prev_season_year": int(prev_y.sum()),
            "n_in_drop_season_year": int((fl_det & ~prev_y).sum()),
            "by_year": json_records(lag),
        },
        "severity": sev,
        "late_events": json_records(pd.DataFrame(late)),
        "fdr_uncertainty": fdr_uncertainty(det["table"], k),
        "n_detected_no_mirror_possible": int(no_mirror.sum()),
        "nbr_max_aoi_all_years": float(np.nanmax(nbr[:, inside])),
        "n_inter_cells": int(inter.sum()),
        "year_histogram": {int(r.year): int(r.n_cells) for r in hist.itertuples() if r.n_cells},
        "flags": json_records(fl_tab),
        "confirmation": conf,
        "recovery": recovery_summary,
        "terrain": ter,
        "sensitivity_totals": json_records(totals.reset_index()),
        "grass_both_majority_share_of_mask": float((grass_both & primary).sum() / primary.sum()),
        "grass_both_pure_share_of_mask": float((grass_pure & primary).sum() / primary.sum()),
        "grass_both_pure_share_of_detected": float((grass_pure & det_mask).sum() / max(det_mask.sum(), 1)),  # noqa: E501
        "table_curve_rows_at_q": json_records(det["table"][np.isclose(det["table"].k, k)]),
    }  # fmt: skip


def json_records(df: pd.DataFrame) -> list[dict[str, Any]]:
    """Return the rows of `df` as plain dicts of Python scalars (for JSON)."""
    import json

    return json.loads(df.to_json(orient="records"))
