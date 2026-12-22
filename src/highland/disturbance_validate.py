"""M1.6 validation without field data: trajectory sample, ALOS FNF check, Sentinel-2 windows.

Descriptive only: none of these produce an accuracy figure (M1.9 and M1.10 validate in the field).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from highland import disturbance_final as df
from highland import disturbance_run as dr

SAMPLE_N = 60
SAMPLE_SEED = 20261221
S2_WINDOWS = (("FIM", 2017), ("FIM", 2025))  # owner-approved (plan D6), ADR 0011 FIM window
FNF_START, FNF_END = 2017, 2020
S2_DROP_RANGE = (2018, 2024)  # drop years strictly between the two FIM windows


def read_outputs(out: Path) -> dict[str, NDArray]:
    """Return detection year (uint16), flags (uint16) and the layer bands as arrays from `out`."""
    yr, _, _ = dr.read_bands(out / "disturbance_year.tif")
    fl, _, _ = dr.read_bands(out / "disturbance_flags.tif")
    lay, nm, _ = dr.read_bands(out / "disturbance_layers.tif")
    res = {"year": yr[0], "flags": fl[0]}
    res.update({k: lay[i] for k, i in nm.items()})
    return res


def sample_stage(out: Path, m15: Path, q: float) -> dict[str, Any]:
    """Write validation_sample.csv (annual NBR) and per-scene points around the drop."""
    from highland import change as ch
    from highland.composites import unpack_landsat_archive

    o = read_outputs(out)
    nbr, _ = dr.load_stack(m15)
    gb = dr.load_grid(m15)
    year, fl = o["year"], o["flags"]
    seg = np.digitize(year, [2012, 2015, 2022])  # era segments: <=2011, 2012-14, 2015-21, >=2022
    names = ["season_unconfirmed", "one_year_dip", "grass_both_wc", "thin_neighbour"]
    names += ["shadow_flag_either_year"]
    flagged = np.zeros(year.shape, bool)
    for n in names:
        flagged |= ch.unpack_flags(fl, n)
    strata = seg * 2 + flagged
    pick = df.stratified_sample(year, strata, SAMPLE_N, SAMPLE_SEED)
    r, c = np.unravel_index(pick, year.shape)
    t = gb.transform
    rows = []
    for i, (rr, cc) in enumerate(zip(r, c, strict=True)):
        row: dict[str, Any] = {
            "id": i,
            "row": int(rr),
            "col": int(cc),
            "x_utm44n": t.c + t.a * (cc + 0.5),
            "y_utm44n": t.f + t.e * (rr + 0.5),
            "stratum_era_segment": int(seg[rr, cc]),
            "stratum_flagged": bool(flagged[rr, cc]),
            "drop_year": int(year[rr, cc]),
            "drop_corr": float(o["drop_corr"][rr, cc]),
            "z": float(o["z"][rr, cc]),
            "flags_packed": int(fl[rr, cc]),
        }
        for n in ch.FLAG_BITS:
            row[n] = bool(ch.unpack_flags(fl[rr, cc], n))
        for j, y in enumerate(dr.YEARS):
            row[f"nbr_{y}"] = float(nbr[j, rr, cc])
        rows.append(row)
    tab = pd.DataFrame(rows)
    tab.to_csv(out / "validation_sample.csv", index=False)
    pts = []
    cache: dict[int, Any] = {}
    for y in sorted(set(tab.drop_year)):
        for yy in range(y - 2, y + 3):
            if yy in dr.YEARS and yy not in cache:
                cache[yy] = unpack_landsat_archive(m15 / "scenes" / f"ls_{yy}.npz", ["none"])
    for row in rows:
        for yy in range(row["drop_year"] - 2, row["drop_year"] + 3):
            if yy not in cache:
                continue
            a = cache[yy]
            v = a["valid"][:, row["row"], row["col"]]
            val = a["indices"]["none"]["nbr"][:, row["row"], row["col"]]
            for s in np.flatnonzero(v):
                pts.append(
                    {
                        "id": row["id"],
                        "season_year": yy,
                        "date": a["date_local"][s],
                        "platform": a["platform"][s],
                        "season": a["season"][s],
                        "nbr": float(val[s]),
                    }
                )
    pd.DataFrame(pts).to_csv(out / "validation_sample_scenes.csv", index=False)
    return {
        "n_sample": len(tab),
        "seed": SAMPLE_SEED,
        "strata_counts_available": {
            int(k): int(v)
            for k, v in zip(*np.unique(strata[year > 0], return_counts=True), strict=True)
        },
        "strata_counts_sampled": {
            int(k): int(v)
            for k, v in zip(*np.unique(strata[r, c], return_counts=True), strict=True)
        },
        "n_scene_points": len(pts),
    }


def fnf_stage(out: Path, m15: Path) -> dict[str, Any]:
    """Descriptive ALOS FNF 2017 -> 2020 loss check for detections with drop years 2018-2020."""
    from highland import landcover as L
    from highland.aoi import load_aoi

    aoi = load_aoi()
    gb = dr.load_grid(m15)
    o = read_outputs(out)
    fnf = {y: L.load_fnf(L.fnf_item(y, aoi), gb).values for y in (FNF_START, FNF_END)}
    forest0 = np.isin(fnf[FNF_START], (1, 2))
    loss = forest0 & (fnf[FNF_END] == 3)
    fs, nm, _ = dr.read_bands(out / "forest_start.tif")
    mask = fs[nm["forest_start"]] > 0
    year = o["year"]
    case = (year >= 2018) & (year <= 2020)
    control = mask & (year == 0) & forest0
    rows = []
    for y in (2018, 2019, 2020):
        m = year == y
        rows.append(
            {
                "drop_year": y,
                "n": int(m.sum()),
                "fnf_forest_2017": int((m & forest0).sum()),
                "fnf_loss_2017_2020": int((m & loss).sum()),
            }
        )
    pd.DataFrame(rows).to_csv(out / "fnf_agreement.csv", index=False)
    return {
        "n_case": int(case.sum()),
        "case_share_fnf_forest_2017": float((case & forest0).sum() / max(case.sum(), 1)),
        "case_share_fnf_loss": float((case & loss).sum() / max(case.sum(), 1)),
        "case_share_fnf_loss_of_fnf_forest": float(
            (case & loss).sum() / max((case & forest0).sum(), 1)
        ),
        "control_n": int(control.sum()),
        "control_share_fnf_loss": float((control & loss).sum() / max(control.sum(), 1)),
        "all_mask_share_fnf_loss_of_forest_2017": float(
            (mask & loss).sum() / max((mask & forest0).sum(), 1)
        ),
        "per_year": rows,
    }


def to_cells(arr10: NDArray, valid10: NDArray, fine: Any, gb: Any) -> NDArray:
    """Return the area mean (0-1 NBR) of valid 10 m pixels per Landsat cell; NaN if none."""
    from rasterio.warp import Resampling, reproject

    num = np.zeros(gb.shape, np.float32)
    den = np.zeros(gb.shape, np.float32)
    for src, dst in (
        (np.where(valid10, arr10, 0).astype(np.float32), num),
        (valid10.astype(np.float32), den),
    ):
        reproject(
            src,
            dst,
            src_transform=fine.transform,
            src_crs=str(fine.crs),
            dst_transform=gb.transform,
            dst_crs=str(gb.crs),
            resampling=Resampling.average,
        )
    out = np.full(gb.shape, np.nan, np.float32)
    np.divide(num, den, out=out, where=den > 1e-6)
    return out


def s2_window(
    out: Path, aoi: Any, fine: Any, gb: Any, season: str, sy: int
) -> tuple[NDArray, NDArray]:
    """Composite one S2 window and return (NBR, n_obs) averaged to the Landsat grid."""
    from datetime import timedelta

    import rasterio

    from highland import composites as C
    from highland import stac

    one = timedelta(days=1)
    start, end = C._window_span(C.SEASONS[season], sy)
    items, _ = stac.dedupe_s2(
        stac.search_items(stac.S2_COLLECTION, aoi, str(start - one), str(end + one), None)
    )
    sdir = out / "s2_windows"
    C.composite_window(items, aoi, season, sy, sdir, geobox=fine)
    paths = C._paths(sdir, season, sy)
    with rasterio.open(paths["indices"]) as r:
        nbr10 = r.read(list(r.descriptions).index("nbr") + 1)
    with rasterio.open(paths["obs"]) as r:
        n10 = r.read(1).astype(np.float32)
    ok = np.isfinite(nbr10)
    return to_cells(nbr10, ok, fine, gb), to_cells(n10, np.ones_like(ok), fine, gb)


def s2_stage(out: Path, m15: Path) -> dict[str, Any]:
    """Direction agreement of 2018-2024 Landsat drops with the S2 FIM 2017 -> 2025 change."""
    from highland import stac
    from highland.aoi import load_aoi

    aoi = load_aoi()
    gb = dr.load_grid(m15)
    fine = stac.s2_10m_geobox(aoi, "2023-06-01", "2023-06-12")
    nb, nobs = {}, {}
    for season, sy in S2_WINDOWS:
        nb[sy], nobs[sy] = s2_window(out, aoi, fine, gb, season, sy)
    loss = nb[2017] - nb[2025]  # positive = canopy signal lost between the windows
    o = read_outputs(out)
    fs, nm, _ = dr.read_bands(out / "forest_start.tif")
    mask = fs[nm["forest_start"]] > 0
    year = o["year"]
    case = (year >= S2_DROP_RANGE[0]) & (year <= S2_DROP_RANGE[1])
    control = mask & (year == 0)
    thick = (nobs[2017] >= 3) & (nobs[2025] >= 3)

    def summ(m: NDArray) -> dict[str, Any]:
        v = loss[m & np.isfinite(loss)]
        return {
            "n": int(m.sum()),
            "n_finite": int(v.size),
            "share_loss_positive": float((v > 0).mean()) if v.size else float("nan"),
            "median_loss": float(np.median(v)) if v.size else float("nan"),
        }

    res = {
        "windows": [list(w) for w in S2_WINDOWS],
        "drop_range": list(S2_DROP_RANGE),
        "case": summ(case),
        "control": summ(control),
        "case_n_obs_ge3_both": summ(case & thick),
        "control_n_obs_ge3_both": summ(control & thick),
        "auc_case_vs_control": df.rank_auc(loss[case], loss[control]),
        "auc_case_vs_control_n_obs_ge3": df.rank_auc(loss[case & thick], loss[control & thick]),
        "n_obs_median_fim2017_mask": float(np.nanmedian(nobs[2017][mask])),
        "n_obs_median_fim2025_mask": float(np.nanmedian(nobs[2025][mask])),
        "share_mask_n_obs_ge3_fim2017": float((nobs[2017][mask] >= 3).mean()),
        "share_mask_finite_nbr": {str(y): float(np.isfinite(nb[y][mask]).mean()) for y in nb},
    }
    from scipy.ndimage import label

    # effective N: 8-connected clusters of case cells (valid S2 change), not 30 m cells
    use = case & np.isfinite(loss)
    lab, n_cl = label(use, structure=np.ones((3, 3)))
    sizes = np.bincount(lab.ravel())[1:]
    cl_loss = np.array([np.median(loss[lab == i]) for i in range(1, n_cl + 1)])
    cl_year = np.array(
        [np.bincount(year[lab == i].astype(int)).argmax() for i in range(1, n_cl + 1)]
    )
    res["clusters"] = {
        "n_clusters": int(n_cl),
        "largest_cluster_cells": int(sizes.max()) if n_cl else 0,
        "cluster_sizes_sorted_top5": sorted(sizes.tolist(), reverse=True)[:5],
        "share_clusters_loss_positive": float((cl_loss > 0).mean()) if n_cl else float("nan"),
        "per_year": {
            int(y): {
                "n_clusters": int((cl_year == y).sum()),
                "share_loss_positive": float((cl_loss[cl_year == y] > 0).mean()),
            }
            for y in np.unique(cl_year)
        },
    }
    rows = []
    for y in range(S2_DROP_RANGE[0], S2_DROP_RANGE[1] + 1):
        d = summ(year == y)
        d["drop_year"] = y
        rows.append(d)
    pd.DataFrame(rows).to_csv(out / "s2_agreement.csv", index=False)
    res["per_year"] = rows
    return res
