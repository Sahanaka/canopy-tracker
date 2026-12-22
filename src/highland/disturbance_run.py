# ruff: noqa: E501
"""Scripted M1.6 run: disturbance detection on the 30 m annual NBR stack (outputs/M1.6/).

`python -m highland.disturbance_run [--force]` reads outputs/M1.5 (annual stacks, per-year counts,
baseline, per-scene archives) and outputs/M1.4 (WorldCover 10 m), and writes to outputs/M1.6.
Every stage writes `meta/<stage>.json` with its parameters and result; a stage whose parameters
match is skipped. Phase 1 stages (this file): inputs, forest_mask, pairs, threshold. The numbers
the ADRs quote come from the JSON and CSV tables written here.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import resource
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from highland import change as ch

log = logging.getLogger(__name__)

ADR17_SHAPE = (335, 334)  # Landsat 30 m grid, ADR 0017
ADR17_CORNER = (489165.0, 758085.0)
CRS = "EPSG:32644"
YEARS = list(range(2000, 2027))
REBUILD_AFTER = "2003-05-31"  # last day of the L7 SLC failure date; baseline ends 2003-05-23
BASELINE_YEARS = (2000, 2001, 2002, 2003)  # season-years touched by baseline scenes (ADR 0021)
# Drop years whose pair crosses a sensor-era change (plan D4; composite_summary.csv sensor means).
ERA_BOUNDARY_DROP_YEARS = (2012, 2013, 2014, 2022)
Q_ALT = (0.05, 0.20)  # counts-only sensitivities beside the chosen q
Q_LEVELS = (0.05, 0.10, 0.20)  # candidate FDR levels shown to the owner (owner chooses, plan D3)
K_GRID = tuple(np.round(np.arange(1.0, 25.01, 0.25), 2))  # noise-scale multiples (display grid)
WC_TREE, WC_GRASS = 10, 30
N_BOOT = 1000
SEED = 20261221


def _rss_mb() -> float:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0


def _hash(params: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(params, sort_keys=True, default=str).encode()).hexdigest()


def run_stage(
    out: Path, name: str, params: dict[str, Any], fn: Callable[[], dict[str, Any]], force: bool
) -> dict[str, Any]:
    """Run `fn` unless meta/<name>.json holds the same params hash; return its JSON result."""
    meta = out / "meta" / f"{name}.json"
    h = _hash(params)
    if meta.exists() and not force:
        prev = json.loads(meta.read_text())
        if prev.get("params_hash") == h:
            log.info("stage %s: skipped (params unchanged)", name)
            return prev["result"]
    t0 = time.time()
    res = fn()
    meta.parent.mkdir(parents=True, exist_ok=True)
    timing = {"seconds": round(time.time() - t0, 2), "maxrss_mb": round(_rss_mb(), 1)}
    meta.write_text(
        json.dumps(
            {"params": params, "params_hash": h, "result": res, "timing": timing},
            indent=1,
            default=float,
        )
    )
    log.info("stage %s: %.1f s, maxrss %.0f MB", name, timing["seconds"], timing["maxrss_mb"])
    return res


# ---- inputs --------------------------------------------------------------------------------------


def read_bands(path: Path) -> tuple[NDArray, dict[str, int], Any]:
    """Read all bands of a GeoTIFF: (array, description -> 0-based index, rasterio transform)."""
    import rasterio

    with rasterio.open(path) as src:
        arr = src.read()
        names = {d: i for i, d in enumerate(src.descriptions)}
        return arr, names, src.transform


def load_grid(m15: Path) -> Any:
    """Return the Landsat GeoBox of the M1.5 stack, checked against ADR 0017."""
    import rasterio
    from odc.geo.geobox import GeoBox

    with rasterio.open(m15 / "nbr_none_stack.tif") as src:
        shape, tr, crs = (src.height, src.width), src.transform, str(src.crs)
    if shape != ADR17_SHAPE or (tr.c, tr.f) != ADR17_CORNER or crs != CRS:
        raise RuntimeError(f"M1.5 grid {shape} {(tr.c, tr.f)} {crs} differs from ADR 0017")
    return GeoBox(shape, tr, crs)


def load_stack(m15: Path) -> tuple[NDArray, dict[str, NDArray]]:
    """Return the NBR stack (27, y, x) float32 and per-year count layers (n_obs etc.)."""
    nbr, names, _ = read_bands(m15 / "nbr_none_stack.tif")
    if nbr.shape[0] != len(YEARS) or [names[f"sy{y}"] for y in YEARS] != list(range(len(YEARS))):
        raise RuntimeError("NBR stack bands are not season-years 2000-2026 in order")
    n_obs = np.zeros(nbr.shape, np.uint16)
    year_day = np.full(nbr.shape, np.nan, np.float32)
    sensors: dict[str, NDArray] = {
        s: np.zeros(nbr.shape, np.uint16) for s in ("L5", "L7", "L8", "L9")
    }
    for i, y in enumerate(YEARS):
        a, nm, _ = read_bands(m15 / f"ls_{y}_obs.tif")
        n_obs[i] = a[nm["n_obs"]]
        yd = a[nm["year_day_median"]].astype(np.float32)
        year_day[i] = np.where(a[nm["n_obs"]] > 0, yd, np.nan)
        for s in sensors:
            sensors[s][i] = a[nm[f"n_{s}"]]
    return nbr, {"n_obs": n_obs, "year_day": year_day, **sensors}


def inputs_stage(root: Path, out: Path, m15: Path) -> dict[str, Any]:
    """Check the M1.5 grid and items hash; return summary numbers for the report."""
    from highland.aoi import load_aoi
    from highland.inventory import aoi_inside_mask

    gb = load_grid(m15)
    inside = aoi_inside_mask(load_aoi(), gb)
    rs = json.loads((m15 / "run_summary.json").read_text())
    nbr, _ = load_stack(m15)
    return {
        "shape": list(gb.shape),
        "corner": [gb.transform.c, gb.transform.f],
        "aoi_cells": int(inside.sum()),
        "items_sha256": rs["items"]["items_sha256"],
        "n_years": nbr.shape[0],
        "finite_share_all_years": float(np.isfinite(nbr[:, inside]).mean()),
    }


# ---- forest mask ---------------------------------------------------------------------------------

FOREST_BANDS = (
    "wc_frac_2020",
    "wc_frac_2021",
    "grass_frac_2020",
    "grass_frac_2021",
    "wc_union",
    "baseline_ndvi",
    "early_forest",
    "forest_start",
    "forest_union",
    "forest_intersection",
)


def fetch_fractions(aoi: Any, gb: Any) -> dict[str, NDArray]:
    """Return WorldCover tree and grass fractions (0-1, NaN = no valid native pixel) per cell."""
    from highland import landcover as L

    out: dict[str, NDArray] = {}
    for y in (2020, 2021):
        item = L.worldcover_item(y, aoi)
        out[f"wc_frac_{y}"] = L.tree_fraction_native(item, gb, tree=WC_TREE)
        out[f"grass_frac_{y}"] = L.tree_fraction_native(item, gb, tree=WC_GRASS)
    return out


def pixel_to_cell(
    fine_shape: tuple[int, int], fine_tr: Any, gb: Any
) -> tuple[NDArray, NDArray, NDArray]:
    """Return (rows, cols, inside_grid) 10 m pixel centre -> Landsat cell (ADR 0018)."""
    t, tf = gb.transform, fine_tr
    rows = np.floor((t.f - (tf.f + tf.e * (np.arange(fine_shape[0]) + 0.5))) / abs(t.e)).astype(int)
    cols = np.floor(((tf.c + tf.a * (np.arange(fine_shape[1]) + 0.5)) - t.c) / t.a).astype(int)
    ok = ((rows >= 0) & (rows < gb.shape[0]))[:, None] & ((cols >= 0) & (cols < gb.shape[1]))[
        None, :
    ]
    rr = np.clip(rows, 0, gb.shape[0] - 1)[:, None]
    cc = np.clip(cols, 0, gb.shape[1] - 1)[None, :]
    return rr, cc, ok


def grass_kept(masks: dict[str, NDArray], m14: Path, gb: Any, aoi: Any) -> dict[str, Any]:
    """Return the share (0-1) of 10 m grass-in-both pixels inside each cell mask (ADR 0018)."""
    import rasterio
    from odc.geo.geobox import GeoBox

    from highland.inventory import aoi_inside_mask

    cls = {}
    for y in (2020, 2021):
        with rasterio.open(m14 / f"worldcover_{y}_10m.tif") as src:
            cls[y] = src.read(1)
            tr, shp = src.transform, src.shape
    inside10 = aoi_inside_mask(aoi, GeoBox(shp, tr, CRS))
    both = (cls[2020] == WC_GRASS) & (cls[2021] == WC_GRASS) & inside10
    rr, cc, ok = pixel_to_cell(shp, tr, gb)
    res: dict[str, Any] = {"grass_both_aoi_share": float(both.sum() / inside10.sum())}
    for k, m in masks.items():
        res[k] = float((both & m[rr, cc] & ok).sum() / both.sum())
    return res


def forest_stage(root: Path, out: Path, m15: Path, m14: Path) -> dict[str, Any]:
    """Build forest_start.tif (primary = early_forest) and thresholds; return the ADR 0023 shares."""
    from highland.aoi import load_aoi
    from highland.inventory import aoi_inside_mask
    from highland.io import write_cog

    aoi = load_aoi()
    gb = load_grid(m15)
    inside = aoi_inside_mask(aoi, gb)
    cache = out / "forest_fractions.npz"
    if cache.exists():
        z = np.load(cache)
        fr = {k: z[k] for k in z.files}
    else:
        fr = fetch_fractions(aoi, gb)
        np.savez_compressed(cache, **fr)
    f20, f21 = (
        np.nan_to_num(fr["wc_frac_2020"], nan=0.0),
        np.nan_to_num(fr["wc_frac_2021"], nan=0.0),
    )
    wc_union = (f20 > 0) | (f21 > 0)
    base, nm, _ = read_bands(m15 / "baseline_preslcoff_none.tif")
    ndvi = base[nm["ndvi"]].astype(np.float32)
    use = inside & np.isfinite(ndvi)
    v = ndvi[use]
    thr_gmm, bic1, bic2 = ch.gmm_threshold(v)
    thr_otsu = ch.otsu_threshold(v)
    # label-based cut (option b of D1): pure WorldCover labels, tree in both vs grass in both
    g20, g21 = np.nan_to_num(fr["grass_frac_2020"]), np.nan_to_num(fr["grass_frac_2021"])
    tree_both = (f20 >= 0.999) & (f21 >= 0.999) & use
    grass_both = (g20 >= 0.999) & (g21 >= 0.999) & use
    lab_x = np.concatenate([ndvi[tree_both], ndvi[grass_both]])
    lab_y = np.r_[np.ones(int(tree_both.sum()), bool), np.zeros(int(grass_both.sum()), bool)]
    youden, jstat = ch.youden_threshold(lab_x, lab_y)
    bic_two = bool(bic2 < bic1)
    early = (
        np.where(np.isfinite(thr_gmm), ndvi >= thr_gmm, False) & use
        if bic_two
        else np.zeros_like(use)
    )
    union = wc_union | early
    inter = wc_union & early
    layers = {
        "wc_frac_2020": fr["wc_frac_2020"],
        "wc_frac_2021": fr["wc_frac_2021"],
        "grass_frac_2020": fr["grass_frac_2020"],
        "grass_frac_2021": fr["grass_frac_2021"],
        "wc_union": wc_union & inside,
        "baseline_ndvi": ndvi,
        "early_forest": early,
        "forest_start": early & inside,  # primary mask: early_forest alone (owner, 2026-12-22)
        "forest_union": union & inside,  # ADR 0018 union, sensitivity
        "forest_intersection": inter & inside,  # sensitivity
    }
    write_cog(
        np.stack([np.asarray(layers[b], dtype=np.float32) for b in FOREST_BANDS]),
        out / "forest_start.tif",
        gb.transform,
        CRS,
        float("nan"),
        descriptions=FOREST_BANDS,
        tags={"note": "phase 1 provisional; early_forest set by ch.gmm_threshold if BIC prefers 2"},
    )
    n_in = int(inside.sum())
    shares = {
        "wc_only": wc_union & inside,
        "early_only": early & inside,
        "union": union & inside,
        "intersection": inter & inside,
        "wc_union": wc_union & inside,
        "early_forest": early & inside,
    }
    cell_share = {k: float(m.sum() / n_in) for k, m in shares.items()}
    cell_share["wc_not_early"] = float((wc_union & ~early & inside).sum() / n_in)
    cell_share["early_not_wc"] = float((early & ~wc_union & inside).sum() / n_in)
    kept = grass_kept(
        {
            "wc_union": wc_union,
            "early_forest": early,
            "union": union,
            "intersection": inter,
        },
        m14,
        gb,
        aoi,
    )
    # what the GMM threshold would give anyway (also if BIC prefers one component), for context
    alt = {}
    for lab, thr in (("gmm", thr_gmm), ("otsu", thr_otsu), ("youden", youden)):
        e = (ndvi >= thr) & use if np.isfinite(thr) else np.zeros_like(use)
        alt[lab] = {
            "threshold_ndvi": float(thr),
            "early_share_of_aoi_cells": float(e.sum() / n_in),
            "union_share": float(((wc_union | e) & inside).sum() / n_in),
            "intersection_share": float(((wc_union & e) & inside).sum() / n_in),
            "union_grass_both_kept": grass_kept(
                {"u": wc_union | e, "i": wc_union & e}, m14, gb, aoi
            )
            if lab == "gmm" or lab == "youden"
            else None,
        }
    rows = [
        {
            "method": "gmm_equal_posterior",
            "ndvi": thr_gmm,
            "note": f"bic1={bic1:.1f} bic2={bic2:.1f}",
        },
        {"method": "otsu", "ndvi": thr_otsu, "note": "agreement check"},
        {"method": "youden_wc_labels", "ndvi": youden, "note": f"J={jstat:.3f}; label-biased"},
    ]
    pd.DataFrame(rows).to_csv(out / "forest_mask_thresholds.csv", index=False)
    counts, edges = np.histogram(v, bins=64)
    return {
        "n_aoi_cells": n_in,
        "n_ndvi_cells": int(use.sum()),
        "ndvi_percentiles_1_10_50_90_99": [float(p) for p in np.percentile(v, [1, 10, 50, 90, 99])],
        "bic_1": bic1,
        "bic_2": bic2,
        "bic_prefers_two": bic_two,
        "delta_bic": bic1 - bic2,
        "gmm_threshold": thr_gmm,
        "otsu_threshold": thr_otsu,
        "youden_threshold": youden,
        "youden_j": jstat,
        "n_tree_both_labels": int(tree_both.sum()),
        "n_grass_both_labels": int(grass_both.sum()),
        "tree_both_ndvi_median": float(np.median(ndvi[tree_both])),
        "grass_both_ndvi_median": float(np.median(ndvi[grass_both])),
        "cell_share": cell_share,
        "grass_both_pixels_kept": kept,
        "threshold_variants": alt,
        "ndvi_hist_counts": counts.tolist(),
        "ndvi_hist_edges": [float(e) for e in edges],
    }


# ---- pairs and the sensor-era test ---------------------------------------------------------------


def variogram_range_cells(z: NDArray, mask: NDArray, max_lag: int = 40) -> dict[str, Any]:
    """Fit a spherical model to the pooled empirical semivariogram of `z`; return range (cells).

    `z` is (pairs, y, x) standardised drops, `mask` (y, x) cells in use. Lags 1..max_lag cells along
    rows and columns, pooled over pairs; semivariance = 0.5 * mean((z_i - z_j)^2) over valid pairs.
    """
    from scipy.optimize import curve_fit

    lags = np.arange(1, max_lag + 1)
    gam = np.zeros(len(lags))
    zz = np.where(mask[None], z, np.nan)
    for j, h in enumerate(lags):
        num = den = 0.0
        for a, b in ((zz[:, :-h, :], zz[:, h:, :]), (zz[:, :, :-h], zz[:, :, h:])):
            d = (a - b) ** 2
            f = np.isfinite(d)
            num += float(d[f].sum())
            den += float(f.sum())
        gam[j] = 0.5 * num / den

    def sph(h: NDArray, nug: float, sill: float, rng: float) -> NDArray:
        s = np.where(h < rng, nug + sill * (1.5 * h / rng - 0.5 * (h / rng) ** 3), nug + sill)
        return s

    p0 = [gam[0] * 0.5, max(gam[-1] - gam[0] * 0.5, 1e-6), 5.0]
    popt, _ = curve_fit(
        sph, lags.astype(float), gam, p0=p0, bounds=([0, 0, 0.5], [np.inf, np.inf, 200])
    )
    return {
        "nugget": float(popt[0]),
        "partial_sill": float(popt[1]),
        "range_cells": float(popt[2]),
        "block_cells": int(np.ceil(popt[2])),
        "lags": lags.tolist(),
        "gamma": gam.tolist(),
    }


def block_bootstrap_median(
    d: NDArray, mask: NDArray, block: int, n_boot: int, rng: np.random.Generator
) -> tuple[float, float]:
    """Return the 95 % CI of the median of `d[mask]` (NBR units), resampling square tiles."""
    ny, nx = d.shape
    tiles = []
    for r in range(0, ny, block):
        for c in range(0, nx, block):
            t = d[r : r + block, c : c + block][mask[r : r + block, c : c + block]]
            t = t[np.isfinite(t)]
            if t.size:
                tiles.append(t)
    if not tiles:
        return float("nan"), float("nan")
    meds = np.empty(n_boot)
    for b in range(n_boot):
        pick = rng.integers(0, len(tiles), len(tiles))
        meds[b] = np.median(np.concatenate([tiles[i] for i in pick]))
    return float(np.percentile(meds, 2.5)), float(np.percentile(meds, 97.5))


def build_series(
    m15: Path, years: list[int], nbr: NDArray, cnt: dict[str, NDArray], inside: NDArray
) -> tuple[NDArray, NDArray, dict[str, Any]]:
    """Return (stack, n_obs) with season-year 2003 rebuilt from post-cutoff scenes; coverage."""
    from highland.composites import unpack_landsat_archive

    arch = unpack_landsat_archive(m15 / "scenes" / "ls_2003.npz", methods=["none"])
    r_nbr, r_n = ch.rebuild_year(arch, REBUILD_AFTER)
    i = years.index(2003)
    stack, n_obs = nbr.copy(), cnt["n_obs"].copy()
    n_old = n_obs[i].copy()
    stack[i], n_obs[i] = r_nbr, r_n
    cov = {
        "n_scenes_after_cutoff": int((np.asarray(arch["date_local"]) > REBUILD_AFTER).sum()),
        "n_scenes_2003_all": len(arch["date_local"]),
        "scene_dates_after_cutoff": [d for d in arch["date_local"] if d > REBUILD_AFTER],
        "aoi_cells": int(inside.sum()),
    }
    for m in (1, 2, 3):
        cov[f"share_n_obs_ge_{m}"] = float((r_n[inside] >= m).mean())
        cov[f"share_n_obs_ge_{m}_original_2003"] = float((n_old[inside] >= m).mean())
    cov["max_n_obs"] = int(r_n[inside].max())
    cov["finite_nbr_share"] = float(np.isfinite(r_nbr[inside]).mean())
    return stack, n_obs, cov


def pairs_stage(root: Path, out: Path, m15: Path, force_boot: bool = False) -> dict[str, Any]:
    """Write year_pair_stats.csv and era_step_test.csv; return the variogram and 2003 coverage."""
    from highland.aoi import load_aoi
    from highland.inventory import aoi_inside_mask

    gb = load_grid(m15)
    inside = aoi_inside_mask(load_aoi(), gb)
    nbr, cnt = load_stack(m15)
    fs, nm, _ = read_bands(out / "forest_start.tif")
    forest = fs[nm["forest_start"]] > 0
    stack, n_obs, cov = build_series(m15, YEARS, nbr, cnt, inside)
    drops = ch.year_drops(stack, YEARS)
    med, sig, n = ch.pair_offset_scale(drops, forest)
    corr, z = ch.standardise(drops, med, sig)
    raw_med, raw_sig, _ = ch.pair_offset_scale(ch.year_drops(nbr, YEARS), forest)
    dyears = YEARS[1:]
    # variogram range from non-boundary pairs of the searchable period (data-derived block size)
    ref = [i for i, y in enumerate(dyears) if y >= 2005 and y not in ERA_BOUNDARY_DROP_YEARS]
    vg = variogram_range_cells(z[ref], forest)
    block = vg["block_cells"]
    rng = np.random.default_rng(SEED)
    rows = []
    for i, y in enumerate(dyears):
        lo, hi = block_bootstrap_median(drops[i], forest, block, N_BOOT, rng)
        prev, cur = YEARS.index(y - 1), YEARS.index(y)
        row: dict[str, Any] = {
            "drop_year": y,
            "median_drop": med[i],
            "sigma": sig[i],
            "n_cells": int(n[i]),
            "ci95_lo": lo,
            "ci95_hi": hi,
            "median_drop_raw_2003": raw_med[i],
            "baseline_pair": y <= 2003,
            "era_boundary": y in ERA_BOUNDARY_DROP_YEARS,
            "year_day_prev": float(np.nanmedian(cnt["year_day"][prev][forest])),
            "year_day_cur": float(np.nanmedian(cnt["year_day"][cur][forest])),
            "n_obs_median_prev": float(np.median(n_obs[prev][forest])),
            "n_obs_median_cur": float(np.median(n_obs[cur][forest])),
        }
        for s in ("L5", "L7", "L8", "L9"):
            row[f"{s}_mean_prev"] = float(cnt[s][prev][forest].mean())
            row[f"{s}_mean_cur"] = float(cnt[s][cur][forest].mean())
        rows.append(row)
    tab = pd.DataFrame(rows)
    tab.to_csv(out / "year_pair_stats.csv", index=False)
    # era-step test: boundary pair median against the range of the non-boundary pairs (plan D4)
    nb = tab[(tab.drop_year >= 2005) & ~tab.era_boundary]
    lo_ref, hi_ref = float(nb.median_drop.min()), float(nb.median_drop.max())
    sig_lo, sig_hi = float(nb.sigma.min()), float(nb.sigma.max())
    step = tab[tab.era_boundary | (tab.drop_year == 2004)].copy()
    step["ref_median_min"], step["ref_median_max"] = lo_ref, hi_ref
    step["outside_ref_range"] = (step.median_drop < lo_ref) | (step.median_drop > hi_ref)
    step["ci_excludes_ref_range"] = (step.ci95_hi < lo_ref) | (step.ci95_lo > hi_ref)
    step["sigma_outside_ref"] = (step.sigma < sig_lo) | (step.sigma > sig_hi)
    step["sensors"] = step.drop_year.map(
        {
            2004: "L7 (rebuilt Jun-Nov 2003) -> L5+L7",
            2012: "L5+L7 -> L7 SLC-off only",
            2013: "L7 SLC-off only -> L7+L8",
            2014: "L7+L8 -> L8",
            2022: "L8 -> L8+L9",
        }
    )
    step.to_csv(out / "era_step_test.csv", index=False)
    return {
        "variogram": {k: v for k, v in vg.items() if k not in ("lags", "gamma")},
        "rebuild_2003": cov,
        "ref_median_range": [lo_ref, hi_ref],
        "ref_sigma_range": [sig_lo, sig_hi],
        "n_forest_cells": int(forest.sum()),
        "era_rows": json.loads(step.to_json(orient="records")),
    }


# ---- threshold curve -----------------------------------------------------------------------------


def threshold_stage(root: Path, out: Path, m15: Path, first_drop_year: int) -> dict[str, Any]:
    """Mirror-test FDR curve, k at each q, detected cells, and the Gaussian and Otsu comparisons."""
    from scipy.stats import norm

    from highland.aoi import load_aoi
    from highland.inventory import aoi_inside_mask

    gb = load_grid(m15)
    inside = aoi_inside_mask(load_aoi(), gb)
    nbr, cnt = load_stack(m15)
    fs, nm, _ = read_bands(out / "forest_start.tif")
    forest = fs[nm["forest_start"]] > 0
    stack, n_obs, _ = build_series(m15, YEARS, nbr, cnt, inside)
    drops = ch.year_drops(stack, YEARS)
    med, sig, _ = ch.pair_offset_scale(drops, forest)
    corr, z = ch.standardise(drops, med, sig)
    elig = ch.eligible_pairs(YEARS, n_obs, first_drop_year) & forest[None]
    boundary = np.array([y in ERA_BOUNDARY_DROP_YEARS for y in YEARS[1:]])
    elig_nb = elig & ~boundary[:, None, None]
    zv = z[elig_nb]
    zv = zv[np.isfinite(zv)]
    tab = ch.mirror_fdr(zv, -zv, K_GRID)
    n_forest = int(forest.sum())
    # cell level: cells with any eligible (non-boundary) pair z >= k, against mirror cells z <= -k
    zmax = np.where(elig_nb & np.isfinite(z), z, -np.inf).max(axis=0)
    zmin = np.where(elig_nb & np.isfinite(z), z, np.inf).min(axis=0)
    zmax_all = np.where(elig & np.isfinite(z), z, -np.inf).max(axis=0)
    has = np.isfinite(zmax) & forest
    cells_d = np.array([(zmax[has] >= k).sum() for k in K_GRID])
    cells_r = np.array([(-zmin[has] >= k).sum() for k in K_GRID])
    tab["cells_drop"] = cells_d
    tab["cells_rise"] = cells_r
    tab["fdr_cell"] = np.where(cells_d > 0, cells_r / np.maximum(cells_d, 1), np.nan)
    tab["share_forest_cells"] = cells_d / n_forest
    tab["cells_drop_incl_boundary"] = [int(((zmax_all >= k) & forest).sum()) for k in K_GRID]
    tab["sigma_median_nbr"] = [float(np.nanmedian(k * sig)) for k in K_GRID]
    tab.to_csv(out / "threshold_curve.csv", index=False)

    def at_k(k: float) -> dict[str, Any]:
        r = tab.iloc[int(np.argmin(np.abs(tab.k - k)))]
        return {
            "k_used": float(r.k),
            "fdr_pair": float(r.fdr),
            "fdr_cell": float(r.fdr_cell),
            "cells_detected": int(r.cells_drop),
            "share_forest_cells": float(r.share_forest_cells),
            "cells_incl_boundary": int(r.cells_drop_incl_boundary),
        }

    per_q = {}
    for q in Q_LEVELS:
        k = ch.choose_k(tab, q)
        d = at_k(k) if np.isfinite(k) else {}
        d["k"] = k
        srch = ~boundary & (np.asarray(YEARS[1:]) >= first_drop_year)
        d["nbr_equiv_per_pair_min_max"] = (
            [
                float(k * np.nanmin(sig[srch])),
                float(k * np.nanmax(sig[srch])),
            ]
            if np.isfinite(k)
            else None
        )
        per_q[f"q={q}"] = d
    # (b) Gaussian per-cell false-alarm rate with the per-cell pair count, same alpha values as q
    n_pairs_cell = elig_nb.sum(axis=0)
    gauss = {}
    for a in Q_LEVELS:
        npair = float(np.median(n_pairs_cell[forest]))
        k = float(norm.isf(a / npair))
        gauss[f"alpha={a}"] = {"k": k, "n_pairs_median": npair, **at_k(min(max(k, 1.0), 25.0))}
    # (c) Otsu on per-cell max z
    zm = zmax[has]
    t_otsu = ch.otsu_threshold(zm[(zm > -np.inf)])
    otsu = {"k": t_otsu, **at_k(min(max(t_otsu, 1.0), 25.0))}
    counts, edges = np.histogram(
        zm, bins=60, range=(float(np.percentile(zm, 0.1)), float(np.percentile(zm, 99.9)))
    )
    qs = [0.01, 0.1, 0.5, 0.9, 0.99, 0.999]
    return {
        "first_drop_year": first_drop_year,
        "n_forest_cells": n_forest,
        "n_eligible_pairs_nonboundary": int(elig_nb.sum()),
        "n_eligible_pairs_all": int(elig.sum()),
        "boundary_drop_years_excluded": list(ERA_BOUNDARY_DROP_YEARS),
        "z_percentiles_1_10_50_90_99_99.9": [
            float(p) for p in np.percentile(zv, [1, 10, 50, 90, 99, 99.9])
        ],
        "z_skew_share_gt3_vs_lt-3": [float((zv > 3).mean()), float((zv < -3).mean())],
        "per_q": per_q,
        "gaussian": gauss,
        "otsu_max_z": otsu,
        "max_z_percentiles": {str(q): float(np.percentile(zm, 100 * q)) for q in qs},
        "max_z_hist_counts": counts.tolist(),
        "max_z_hist_edges": [float(e) for e in edges],
    }


def write_readme(out: Path, res: dict[str, Any]) -> Path:
    """Write outputs/M1.6/README.md: how the layers were produced and what each band means."""
    f, fm = res["final"], res["forest_mask"]
    flags = "\n".join(f"  - bit {b}: `{n}`" for n, b in ch.FLAG_BITS.items())
    txt = f"""# M1.6 disturbance detection v1 (30 m, EPSG:32644, Landsat grid of ADR 0017)

Produced by `python -m highland.disturbance_run` (stages cached in `meta/`; `--force` reruns).
Inputs: `outputs/M1.5` (annual NBR stack, harmonisation `none`, ADR 0020/0021) and `outputs/M1.4`.
Generated files are git-ignored; every number in ADRs 0023-0026 comes from `run_summary.json`.

Method in one paragraph: drop = NBR(year-1) - NBR(year) for consecutive season-years (Dec-Nov), NaN
if either is missing. Each year pair is offset-corrected by its median over the forest mask and
scaled by sigma = 1.4826 MAD (z). Only pairs with n_obs >= 3 in both years and drop years
{f["first_drop_year"]}-2026 are searched. The largest corrected drop qualifies if z >= k, where k = {f["k"]}
is the smallest multiple of the noise scale with a mirror-test FDR <= q = {f["q"]} (owner decision).
Detections: {f["n_detected"]} cells ({f["area_ha"]:.1f} ha, {100 * f["share_of_mask_cells"]:.2f} % of mask cells).
No accuracy is claimed; this is a detector with an estimated false-discovery rate, not validated in the field.
It finds stand-replacing or burn-type events only (NBR drop of {f["nbr_equiv_k_sigma_min_max"][0]:.2f} to {f["nbr_equiv_k_sigma_min_max"][1]:.2f}); thinning is below detection at q = {f["q"]}.

## Files
- `disturbance_year.tif` uint16, season-year of the qualifying largest drop; 0 = none/outside mask/outside AOI.
- `disturbance_magnitude.tif` float32 (NaN = none): bands `drop_corr` (offset-corrected, NBR units),
  `drop_raw` (NBR units), `z` (unitless).
- `disturbance_layers.tif` float32, all AOI cells, unthresholded: the event pair is the qualifying largest drop,
  else the largest eligible drop. Bands: detected, drop_year, drop_corr, z, pre_nbr, post_nbr, nbr_next,
  season_matched_drop, season_matched_z, swm_drop, swm_z, slope_ts (NBR/yr, Theil-Sen over y..y+5),
  yryr (De Keersmaecker et al. 2022, (NBR(y+5)-NBR(y))/5), n_rec, n_valid_years, n_eligible_pairs, d_cos_i,
  shadow_share_pre, shadow_share_post, cos_i_mean_post, first_low_days_since_2000, first_low_season_year,
  n_low_scenes (see the dating rule below).
- `disturbance_flags.tif` uint16 bitfield (separate file because the dtype differs):
{flags}
  Event flags are set only for detected cells; `shadow_flag_either_year` for cells with an event pair;
  `grass_both_wc` for every AOI cell (WorldCover grass fraction >= 0.5 in both 2020 and 2021).
- `forest_start.tif` one band per mask component: wc_frac_2020/2021, grass_frac_2020/2021, wc_union,
  baseline_ndvi, early_forest (baseline NDVI >= {fm["gmm_threshold"]:.4f}), forest_start (primary = early_forest
  alone, owner decision 2026-12-22), forest_union (wc_union OR early_forest) and forest_intersection (both), the last two sensitivities.
- `terrain_landsat.tif` elevation (m, Copernicus DSM) and slope (degrees, Horn) on this grid, for M1.7.
- Tables: year_pair_stats, era_step_test, threshold_curve (primary), threshold_curve_union and _intersection,
  first_low_by_year, late_events_2019_2021,
  forest_mask_thresholds, sensitivity, year_histogram, flag_shares, terrain_by_cos_i, terrain_regression,
  validation_sample (+ _scenes), fnf_agreement, s2_agreement; `run_summary.json`, `meta/`.
- `environment.explicit.txt` the package list of the run.

## Dating rule (M1.7 and the M1.8 time slider must use it)
The year is a season-year (December to November) with a **+-1 season-year uncertainty**. The annual value is
a median over the clear scenes of the season-year, so an event after the middle of that year's valid scenes
leaves its median unchanged and is dated to the following season-year. Read a detection labelled y as "between
about mid season-year y-1 and the end of y". `first_low_days_since_2000` / `first_low_season_year` give the
first valid scene in [start of y-1, end of y] with NBR below pre-drop NBR minus k x sigma_pair (same k as the
detection). It bounds the date the cell reached about the post-drop level, **not the onset** (in the 2011
clusters roughly 4 to 6 months later). The label is never earlier than the event, so +-1 means the event was in
y-1 or y. The 31.7 % of detections that are first low in y-1 is a lower bound on the share of events that began
in y-1 (under a halfway rule it is 61.8 %, a sensitivity only). `season_unconfirmed` misfires for mid-year
events and is not evidence that a detection is false.

## What the detector finds (severity limit)
At q = 0.10 it finds stand-replacing or burn-type events only: the NBR drop must exceed {f["nbr_equiv_k_sigma_min_max"][0]:.2f} to {f["nbr_equiv_k_sigma_min_max"][1]:.2f} NBR
(k x sigma_pair over the searchable non-boundary pairs). Thinning and partial canopy opening are below detection;
the unthresholded layers and q = 0.20 (k = 8.75) show smaller drops at a higher estimated false discovery rate.

3D is not used. Openings in 2000-2004 and before are not searched (baseline scenes, 2003 rebuild infeasible).
"""
    p = out / "README.md"
    p.write_text(txt)
    return p


def main(argv: list[str] | None = None) -> int:
    """Command-line entry point: run the phase 1 stages into outputs/M1.6."""
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=".", type=Path)
    ap.add_argument("--force", action="store_true")
    ap.add_argument(
        "--first-drop-year", type=int, default=2005, help="2005 = plan D2 option (b), 2004 = (a)"
    )
    ap.add_argument("--q", type=float, default=0.10, help="FDR level (owner decision)")
    ap.add_argument("--skip-network-validation", action="store_true")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    root = a.root.resolve()
    out = root / "outputs" / "M1.6"
    out.mkdir(parents=True, exist_ok=True)
    m15, m14 = root / "outputs" / "M1.5", root / "outputs" / "M1.4"
    base = {
        "schema": 1,
        "m15_items": json.loads((m15 / "run_summary.json").read_text())["items"]["items_sha256"],
    }
    res: dict[str, Any] = {}
    res["inputs"] = run_stage(out, "inputs", base, lambda: inputs_stage(root, out, m15), a.force)
    fp = {**base, "bands": FOREST_BANDS, "youden_label_fraction": 0.999, "seed": 0}
    res["forest_mask"] = run_stage(
        out, "forest_mask", fp, lambda: forest_stage(root, out, m15, m14), a.force
    )
    pp = {
        **fp,
        "mask": _hash(res["forest_mask"]),
        "n_boot": N_BOOT,
        "seed": SEED,
        "rebuild_after": REBUILD_AFTER,
        "era": ERA_BOUNDARY_DROP_YEARS,
    }
    res["pairs"] = run_stage(out, "pairs", pp, lambda: pairs_stage(root, out, m15), a.force)
    tp = {**pp, "q": Q_LEVELS, "k_grid": K_GRID, "first_drop_year": a.first_drop_year}
    res["threshold"] = run_stage(
        out, "threshold", tp, lambda: threshold_stage(root, out, m15, a.first_drop_year), a.force
    )
    from highland import disturbance_final as fin
    from highland import disturbance_validate as val

    up = {"mask": _hash(res["forest_mask"]), "m15": base["m15_items"]}
    fpar = {**up, "q": a.q, "first_drop_year": a.first_drop_year, "q_alt": Q_ALT, "k_grid": K_GRID}
    res["final"] = run_stage(
        out, "final", fpar,
        lambda: fin.final_stage(root, out, m15, a.q, a.first_drop_year, Q_ALT), a.force,
    )  # fmt: skip
    vpar = {**fpar, "final": _hash(res["final"])}
    res["sample"] = run_stage(out, "sample", vpar, lambda: val.sample_stage(out, m15, a.q), a.force)
    if not a.skip_network_validation:
        res["fnf"] = run_stage(out, "fnf", vpar, lambda: val.fnf_stage(out, m15), a.force)
        res["s2"] = run_stage(out, "s2", vpar, lambda: val.s2_stage(out, m15), a.force)
    res["timings"] = {
        n: json.loads((out / "meta" / f"{n}.json").read_text())["timing"]
        for n in ("inputs", "forest_mask", "pairs", "threshold", "final", "sample", "fnf", "s2")
        if (out / "meta" / f"{n}.json").exists()
    }
    res["peak_rss_mb"] = _rss_mb()
    res["disk_mb"] = sum(f.stat().st_size for f in out.rglob("*") if f.is_file()) / 1e6
    (out / "run_summary.json").write_text(json.dumps(res, indent=1, default=float))
    write_readme(out, res)
    log.info("peak RSS %.0f MB", _rss_mb())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
