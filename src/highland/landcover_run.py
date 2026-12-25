"""Scripted M1.4 run: WorldCover on the 10 m and 30 m grids, shares, cross-checks (outputs/M1.4/).

`python -m highland.landcover_run [--no-s2]` rebuilds every table and raster from the STAC catalogs.
All numbers the ADRs quote come from `run_summary.json` written here.
"""

from __future__ import annotations

import argparse
import json
import logging
import resource
import time
from collections.abc import Sequence
from datetime import timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from highland import landcover as L
from highland import stac
from highland import terrain as T

log = logging.getLogger(__name__)

# ADR 0015 grid, asserted (not used to build anything): corner (UTM 44N) and 10 m shape.
ADR15_CORNER = (489180.0, 758070.0)
ADR15_SHAPE_10M = (1001, 1001)
ADR15_SHAPE_30M = (334, 334)
GRID_SEARCH = ("2023-06-01", "2023-06-12")  # a short S2 search only to read the M1.2 grid
FNF_YEARS = L.FNF_YEARS  # 2015-2016 hrefs return HTTP 404 (docs/plans/M1.4.md, Step 0)
S2_CHECK = ("FIM", 2021)  # clearest window, ADR 0011
RULES = ("any", "majority", "all")
CHOSEN_RULE = "majority"  # ADR 0017 (D3b)
IQ_BANDS = ("s1_obs_used", "s2_obs_used", "s2_obs_invalid_pct")


def _rss_mb() -> float:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0


def _timed(timings: dict[str, Any], key: str, t0: float) -> None:
    timings[key] = {"seconds": round(time.time() - t0, 2), "maxrss_mb": round(_rss_mb(), 1)}


def weighted_quantile(x: NDArray, w: NDArray, q: Sequence[float]) -> NDArray[np.float64]:
    """Return weighted quantiles (same units as x) of the finite values with positive weight."""
    x = np.asarray(x, dtype=np.float64).ravel()
    w = np.asarray(w, dtype=np.float64).ravel()
    ok = np.isfinite(x) & (w > 0)
    x, w = x[ok], w[ok]
    order = np.argsort(x, kind="stable")
    x, w = x[order], w[order]
    cum = (np.cumsum(w) - 0.5 * w) / w.sum()
    return np.interp(np.asarray(q, dtype=np.float64), cum, x)


def class_by_band(
    cls30: NDArray, values: NDArray, weight: NDArray, edges: Sequence[float], var: str
) -> pd.DataFrame:
    """Return weighted class shares (0-1) of 30 m cells in each band of `values` (descriptive)."""
    rows = []
    e = list(edges)
    for k in range(len(e) - 1):
        lo, hi = e[k], e[k + 1]
        sel = (values >= lo) & ((values < hi) if k < len(e) - 2 else (values <= hi))
        sel &= np.isfinite(values) & (weight > 0) & (cls30 != 0)
        tot = float(weight[sel].sum())
        for code in sorted(np.unique(cls30[sel]).tolist()):
            ws = float(weight[sel & (cls30 == code)].sum())
            rows.append(
                {
                    "variable": var,
                    "band_lo": lo,
                    "band_hi": hi,
                    "band_weight": tot,
                    "code": int(code),
                    "name": L.WC_CLASSES[int(code)],
                    "share": ws / tot,
                }
            )
    return pd.DataFrame(rows)


def long_table(tab: pd.DataFrame, **cols: object) -> pd.DataFrame:
    """Return a joint-share table as long rows (row_code, col_code, share) with constant columns."""
    out = tab.stack().rename("share").reset_index()
    out.columns = ["row_code", "col_code", "share"]
    for k, v in cols.items():
        out.insert(0, k, v)
    return out


def _native_array(item: Any, aoi: Any) -> tuple[NDArray, Any]:
    """Read the native WorldCover window over the AOI bbox: (uint8 array, EPSG:4326 transform)."""
    import planetary_computer
    import rasterio
    from rasterio.windows import from_bounds

    href = planetary_computer.sign(item).assets[L.WC_ASSET].href
    with rasterio.open(href) as src:
        b = aoi.to_crs("EPSG:4326").total_bounds
        win = from_bounds(*b, src.transform).round_offsets(op="floor").round_lengths(op="ceil")
        return src.read(1, window=win), src.window_transform(win)


def nearest_coverage(item: Any, geobox: Any) -> dict[str, float]:
    """Return the share (0-1) of native pixels over the grid that a nearest warp ever reads."""
    import planetary_computer
    import rasterio
    from rasterio.warp import Resampling, reproject, transform_bounds
    from rasterio.windows import from_bounds

    href = planetary_computer.sign(item).assets[L.WC_ASSET].href
    with rasterio.open(href) as src:
        b = transform_bounds(str(geobox.crs), src.crs, *geobox.boundingbox.bbox)
        px = abs(src.transform.a)
        b = (b[0] - 2 * px, b[1] - 2 * px, b[2] + 2 * px, b[3] + 2 * px)  # cover every target pixel
        win = from_bounds(*b, src.transform).round_offsets(op="floor").round_lengths(op="ceil")
        tr = src.window_transform(win)
        ids = np.arange(win.height * win.width, dtype=np.float32).reshape(win.height, win.width)
        crs = src.crs
    hit = np.full(tuple(geobox.shape), -1, dtype=np.float32)
    reproject(
        ids,
        hit,
        src_transform=tr,
        src_crs=crs,
        dst_transform=geobox.transform,
        dst_crs=str(geobox.crs),
        resampling=Resampling.nearest,
        src_nodata=-1,
        dst_nodata=-1,
    )
    read = np.unique(hit[hit >= 0]).size
    return {
        "native_pixels_in_window": int(ids.size),
        "native_pixels_read": int(read),
        "share_read": read / ids.size,
        "target_pixels": int(hit.size),
    }


def any_union_cost(
    cls10: dict[int, NDArray], inside: NDArray[np.bool_], union10: NDArray[np.bool_]
) -> dict[str, Any]:
    """Return what the 'any' union (2020 or 2021, 30 m cells) keeps of non-forest pixels (0-1).

    `union10` is the union mask replicated to 10 m. Reports, for 2021 grass, crop, built-up and
    for grass in both years, the share inside union cells, the AOI share outside them, and how
    much of the grass-in-both pixels inside union cells lies in 8-connected blocks of >= 50 pixels
    (0.5 ha at 10 m, the FAO area; the M1.7 minimum patch is not yet decided).
    """
    from highland.terrain_checks import label_components

    c20, c21 = cls10[2020], cls10[2021]
    out: dict[str, Any] = {"aoi_outside_union": float((~union10)[inside].mean())}
    sets = {
        "grass_2021": c21 == 30,
        "crop_2021": c21 == 40,
        "built_2021": c21 == 50,
        "grass_both": (c20 == 30) & (c21 == 30),
    }
    for k, m in sets.items():
        m = m & inside
        out[k] = {
            "aoi_share": float(m.sum() / inside.sum()),
            "inside_union": float((m & union10).sum() / m.sum()),
        }
    kept = sets["grass_both"] & inside & union10
    comps = label_components(kept)
    big = sum(len(c) for c in comps if len(c) >= 50)
    out["grass_both_kept_blocks"] = {
        "n_blocks": len(comps),
        "n_blocks_ge_50px": sum(1 for c in comps if len(c) >= 50),
        "share_of_kept_pixels_in_blocks_ge_50px": big / max(int(kept.sum()), 1),
    }
    return out


def landsat_grid_rules(
    aoi: Any,
    items: dict[int, Any],
    fine: Any,
    cls10: dict[int, NDArray],
    inside10: NDArray[np.bool_],
    frac_counts: dict[int, NDArray],
    native21: NDArray,
) -> dict[str, Any]:
    """Return 2021 tree-rule shares on the real Landsat 30 m grid (not nested) and flip shares.

    Fractions come from `tree_fraction_native` (area average). 'any' is fraction > 0 (and > 0.01),
    'majority' > 0.5, 'all' >= 0.999; cells are those whose centre is inside the AOI. Also gives
    the share of nested-grid cells (AOI weight > 0) whose majority flips between the count
    fraction and the native-area fraction. `union_cost` repeats `any_union_cost` with the union
    (fraction > eps in 2020 or 2021) taken on this grid, each 10 m pixel assigned by its centre.
    """
    from highland.inventory import aoi_inside_mask

    ls = stac.search_items(stac.LANDSAT_COLLECTION, aoi, "2023-06-01", "2023-06-30")
    gb = stac.aoi_geobox(aoi, ls[:1], "landsat")
    f21 = f = L.tree_fraction_native(items[2021], gb)
    ins = aoi_inside_mask(aoi, gb) & np.isfinite(f)
    v = f[ins]
    f20 = L.tree_fraction_native(items[2020], gb)
    t, tf = gb.transform, fine.transform
    rows = np.floor((t.f - (tf.f + tf.e * (np.arange(fine.shape[0]) + 0.5))) / abs(t.e)).astype(int)
    cols = np.floor(((tf.c + tf.a * (np.arange(fine.shape[1]) + 0.5)) - t.c) / t.a).astype(int)
    inside_grid = ((rows >= 0) & (rows < gb.shape[0]))[:, None] & (
        (cols >= 0) & (cols < gb.shape[1])
    )[None, :]
    rr, cc = np.clip(rows, 0, gb.shape[0] - 1)[:, None], np.clip(cols, 0, gb.shape[1] - 1)[None, :]
    cost: dict[str, Any] = {}
    for eps in (0.0, 0.01, 0.1):
        union = (np.nan_to_num(f21, nan=0.0) > eps) | (np.nan_to_num(f20, nan=0.0) > eps)
        u10 = union[rr, cc] & inside_grid
        c = any_union_cost(cls10, inside10, u10)
        c["union_cell_share"] = float(union[ins].mean())
        cost[f"gt_{eps:g}"] = c
    ok = np.isfinite(native21) & np.isfinite(frac_counts[2021])
    flips = ((native21 > 0.5) != (frac_counts[2021] > 0.5))[ok]
    return {
        "grid_shape": list(gb.shape),
        "grid_corner": [float(gb.transform.c), float(gb.transform.f)],
        "grid_right_edge_x": float(t.c + t.a * gb.shape[1]),
        "fine_right_edge_x": float(tf.c + tf.a * fine.shape[1]),
        "aoi_pixels_outside_grid": int((inside10 & ~inside_grid).sum()),
        "union_cost": cost,
        "n_cells": int(ins.sum()),
        "any_gt0": float((v > 0).mean()),
        "any_gt_0.01": float((v > 0.01).mean()),
        "majority": float((v > 0.5).mean()),
        "all": float((v >= 0.999).mean()),
        "mean_fraction": float(v.mean()),
        "nested_majority_flip_share": float(flips.mean()),
        "nested_native_vs_counts_any_gt0": [
            float((native21[ok] > 0).mean()),
            float((frac_counts[2021][ok] > 0).mean()),
        ],
    }


def native_shares(item: Any, aoi: Any) -> pd.DataFrame:
    """Return class shares (0-1) of native 1/12000 degree pixels whose centre is inside the AOI."""
    from rasterio.features import geometry_mask

    arr, tr = _native_array(item, aoi)
    geom = aoi.to_crs("EPSG:4326").geometry.iloc[0]
    inside = ~geometry_mask([geom], out_shape=arr.shape, transform=tr)
    return L.class_shares(arr, inside.astype(float))


def input_quality(item: Any, geobox: Any, inside: NDArray[np.bool_]) -> pd.DataFrame:
    """Summarise WorldCover `input_quality` bands (60 m, nearest to the 10 m grid) in the AOI."""
    import planetary_computer
    import rasterio
    from rasterio.warp import Resampling, reproject

    asset = planetary_computer.sign(item).assets["input_quality"]
    href = asset.href
    desc = [b.get("description") for b in asset.extra_fields["raster:bands"]]
    dst = np.full((3, *geobox.shape), -1, dtype=np.int16)
    with rasterio.open(href) as src:
        reproject(
            rasterio.band(src, [1, 2, 3]),
            dst,
            dst_transform=geobox.transform,
            dst_crs=str(geobox.crs),
            src_nodata=-1,
            dst_nodata=-1,
            resampling=Resampling.nearest,
        )
    rows = []
    for k, name in enumerate(IQ_BANDS):
        v = dst[k][inside]
        ok = v[v >= 0]
        q = np.percentile(ok, [5, 50, 95]) if ok.size else [np.nan] * 3
        rows.append(
            {
                "band": name,
                "source_description": desc[k],
                "n_valid_share": ok.size / v.size,
                "min": float(ok.min()) if ok.size else np.nan,
                "p05": float(q[0]),
                "median": float(q[1]),
                "p95": float(q[2]),
                "max": float(ok.max()) if ok.size else np.nan,
                "mean": float(ok.mean()) if ok.size else np.nan,
            }
        )
    return pd.DataFrame(rows)


def run_all(
    root: str | Path, out_dir: str | Path | None = None, with_s2: bool = True
) -> dict[str, Any]:
    """Run M1.4 end to end; write rasters and tables to out_dir; return timings and key numbers."""
    from highland.aoi import load_aoi
    from highland.inventory import aoi_inside_mask
    from highland.io import write_cog

    root = Path(root)
    out = Path(out_dir) if out_dir else root / "outputs" / "M1.4"
    out.mkdir(parents=True, exist_ok=True)
    timings: dict[str, Any] = {}
    res: dict[str, Any] = {}

    # ---- grids -------------------------------------------------------------------------------
    t0 = time.time()
    aoi = load_aoi()
    fine = stac.s2_10m_geobox(aoi, *GRID_SEARCH)
    assert tuple(fine.shape) == ADR15_SHAPE_10M, fine.shape
    assert (fine.transform.c, fine.transform.f) == ADR15_CORNER, fine.transform
    coarse = T.nested_geobox(fine, 3)
    assert tuple(coarse.shape) == ADR15_SHAPE_30M, coarse.shape
    fine_pad = L.fine_for(coarse)
    inside10 = aoi_inside_mask(aoi, fine)
    w30 = L.aoi_weight_30m(inside10)
    res["grid"] = {
        "shape_10m": list(fine.shape),
        "shape_30m": list(coarse.shape),
        "shape_fine_padded": list(fine_pad.shape),
        "corner": list(ADR15_CORNER),
        "aoi_pixels_10m": int(inside10.sum()),
        "aoi_weight_sum_cells": float(w30.sum()),
        "cells_with_any_aoi": int((w30 > 0).sum()),
    }
    _timed(timings, "grids", t0)

    # ---- load both versions (1002 x 1002, cropped to 1001 for the 10 m products) --------------
    t0 = time.time()
    items = {y: L.worldcover_item(y, aoi) for y in L.WC_VERSION}
    pad = {y: L.load_worldcover(items[y], fine_pad).values for y in items}
    cls10 = {y: pad[y][:1001, :1001] for y in pad}
    res["items"] = {y: items[y].id for y in items}
    _timed(timings, "load_worldcover", t0)

    t, crs = fine.transform, str(fine.crs)
    for y in sorted(cls10):
        write_cog(
            np.where(inside10, cls10[y], 0).astype(np.uint8),
            out / f"worldcover_{y}_10m.tif",
            t,
            crs,
            0,
            [f"worldcover_{y}"],
            {"item": items[y].id, "version": L.WC_VERSION[y], "resampling": "nearest"},
        )
    tree10 = np.stack([np.where(inside10, cls10[y] == L.TREE, 255) for y in (2021, 2020)])
    write_cog(
        tree10.astype(np.uint8),
        out / "tree_mask_10m.tif",
        t,
        crs,
        255,
        ["tree_2021", "tree_2020"],
        {"definition": "WorldCover class 10; 255 outside the AOI polygon"},
    )

    res["nearest_sampling"] = nearest_coverage(items[2021], fine)

    # ---- class shares: 10 m pixels, 30 m mode, native pixels ---------------------------------
    t0 = time.time()
    shares = []
    for y in sorted(cls10):
        s10 = L.class_shares(cls10[y], inside10.astype(float)).assign(year=y, scale="10m_pixels")
        shares.append(s10)
        shares.append(native_shares(items[y], aoi).assign(year=y, scale="native_pixels"))
        cnt = L.class_counts(pad[y], sorted(L.WC_CLASSES))
        mode = L.mode_class(cnt, L.centre_class(pad[y]), sorted(L.WC_CLASSES))
        shares.append(L.class_shares(mode, w30).assign(year=y, scale="30m_mode"))
    sh = pd.concat(shares, ignore_index=True)
    sh = sh[["year", "scale", "code", "name", "weight_sum", "share"]]
    sh.to_csv(out / "class_shares.csv", index=False)
    res["class_shares"] = sh.to_dict("records")
    _timed(timings, "class_shares", t0)

    # ---- 30 m counts, fractions, masks -------------------------------------------------------
    t0 = time.time()
    codes = sorted(L.WC_CLASSES)
    tc, vc, frac = {}, {}, {}
    for y in sorted(pad):
        tc[y] = L.class_counts(pad[y], [L.TREE])[0]
        vc[y] = L.valid_counts(pad[y])
        frac[y] = L.tree_fraction(tc[y], vc[y])
    cnt21 = L.class_counts(pad[2021], codes)
    mode21 = L.mode_class(cnt21, L.centre_class(pad[2021]), codes)
    mode20 = L.mode_class(L.class_counts(pad[2020], codes), L.centre_class(pad[2020]), codes)
    t30, crs30 = coarse.transform, str(coarse.crs)
    write_cog(
        cnt21,
        out / "class_counts_30m_2021.tif",
        t30,
        crs30,
        None,
        [f"n_{c}_{L.WC_CLASSES[c].replace(' ', '_').replace('/', '')}" for c in codes],
        {"note": "pixels of each class per 30 m cell (0-9) on the 1002 x 1002 fine grid"},
    )
    write_cog(
        np.stack([mode21, mode20]),
        out / "class_mode_30m.tif",
        t30,
        crs30,
        0,
        ["mode_2021", "mode_2020"],
        {"rule": "mode; ties: centre pixel, then lowest code (ADR 0017)"},
    )
    native21 = L.tree_fraction_native(items[2021], coarse)
    write_cog(
        np.stack([frac[2021], frac[2020], native21, w30]).astype(np.float32),
        out / "tree_fraction_30m.tif",
        t30,
        crs30,
        np.nan,
        ["frac_2021", "frac_2020", "frac_2021_native", "aoi_weight"],
        {"note": "tree/valid pixels per 30 m cell; aoi_weight = AOI share of the 9 pixels"},
    )
    masks = {r: L.tree_mask(tc[2021], vc[2021], r) for r in RULES}
    stack = np.stack([masks[CHOSEN_RULE], *(masks[r] for r in RULES)]).astype(np.uint8)
    stack[:, w30 == 0] = 255
    write_cog(
        stack,
        out / "tree_mask_30m.tif",
        t30,
        crs30,
        255,
        [f"chosen_{CHOSEN_RULE}", *RULES],
        {
            "year": "2021",
            "rules": "any: >=1 of 9; majority: >half of valid; all: every valid pixel",
        },
    )
    mask_rows = []
    for y in sorted(pad):
        for r in RULES:
            m = L.tree_mask(tc[y], vc[y], r)
            mask_rows.append(
                {
                    "year": y,
                    "rule": r,
                    "aoi_share": float(w30[m].sum() / w30[vc[y] > 0].sum()),
                    "cells_weight": float(w30[m].sum()),
                }
            )
    mask_rows.append(
        {
            "year": 2021,
            "rule": "10m_pixels",
            "aoi_share": float((cls10[2021][inside10] == L.TREE).mean()),
            "cells_weight": float(inside10.sum()),
        }
    )
    pd.DataFrame(mask_rows).to_csv(out / "tree_mask_shares.csv", index=False)
    res["tree_mask_shares"] = mask_rows
    ok = (w30 > 0) & np.isfinite(frac[2021]) & np.isfinite(native21)
    d = (frac[2021] - native21)[ok]
    res["native_vs_counts_30m"] = {
        "mean_frac_counts": float(np.average(frac[2021][ok], weights=w30[ok])),
        "mean_frac_native": float(np.average(native21[ok], weights=w30[ok])),
        "mean_abs_diff": float(np.abs(d).mean()),
        "p95_abs_diff": float(np.percentile(np.abs(d), 95)),
        "max_abs_diff": float(np.abs(d).max()),
    }
    _timed(timings, "aggregate_30m", t0)

    # ---- 2020 vs 2021 ------------------------------------------------------------------------
    x = L.crosstab_shares(cls10[2020], cls10[2021], inside10.astype(float))
    long_table(x, year_rows=2020, year_cols=2021).to_csv(
        out / "crosstab_2020_2021.csv", index=False
    )
    res["crosstab_2020_2021"] = {
        "table": {int(r): {int(c): float(v) for c, v in row.items()} for r, row in x.iterrows()},
        "agree_share": float(sum(x.loc[c, c] for c in x.index if c in x.columns)),
        "tree_2020_not_2021": float(x.loc[10].drop(10).sum()) if 10 in x.index else 0.0,
        "tree_2021_not_2020": float(x[10].drop(10).sum()) if 10 in x.columns else 0.0,
    }

    # ---- union and intersection of the two versions (ADR 0018) ---------------------------------
    t20, t21 = cls10[2020] == L.TREE, cls10[2021] == L.TREE
    res["union_10m"] = {
        "tree_2021": float(t21[inside10].mean()),
        "tree_2020": float(t20[inside10].mean()),
        "union": float((t20 | t21)[inside10].mean()),
        "intersection": float((t20 & t21)[inside10].mean()),
        "only_2020": float((t20 & ~t21)[inside10].mean()),
        "only_2021": float((t21 & ~t20)[inside10].mean()),
    }
    ok30 = vc[2021] > 0
    den = float(w30[ok30].sum())
    any20, any21 = (L.tree_mask(tc[y], vc[y], "any") for y in (2020, 2021))
    maj20, maj21 = (L.tree_mask(tc[y], vc[y], "majority") for y in (2020, 2021))
    res["union_30m"] = {
        "any_union": float(w30[any20 | any21].sum() / den),
        "any_2021": float(w30[any21].sum() / den),
        "majority_union": float(w30[maj20 | maj21].sum() / den),
        "majority_2021": float(w30[maj21].sum() / den),
        "any_union_not_majority_2021": float(w30[(any20 | any21) & ~maj21].sum() / den),
    }

    t0 = time.time()
    res["any_union_cost"] = any_union_cost(
        cls10, inside10, T.to_fine(any20 | any21, 3, (1001, 1001))
    )
    res["landsat_grid"] = landsat_grid_rules(aoi, items, fine, cls10, inside10, frac, native21)
    _timed(timings, "union_cost_landsat_grid", t0)

    # ---- input quality -----------------------------------------------------------------------
    t0 = time.time()
    iq = pd.concat(
        [input_quality(items[y], fine, inside10).assign(year=y) for y in sorted(items)],
        ignore_index=True,
    )
    iq.to_csv(out / "input_quality.csv", index=False)
    res["input_quality"] = iq.to_dict("records")
    _timed(timings, "input_quality", t0)

    # ---- ALOS FNF cross-check ----------------------------------------------------------------
    t0 = time.time()
    fnf_rows, fnf_sum = [], []
    fnf_counts: dict[int, dict[int, int]] = {}
    for fy in FNF_YEARS:
        fnf = L.load_fnf(L.fnf_item(fy, aoi), fine).values
        fnf_counts[fy] = {
            int(k): int(v)
            for k, v in zip(*np.unique(fnf[inside10], return_counts=True), strict=True)
        }
        for wy in (2020, 2021):
            xt = L.crosstab_shares(cls10[wy], fnf, inside10.astype(float))
            fnf_rows.append(long_table(xt, wc_year=wy, fnf_year=fy))
            forest = np.isin(fnf, (1, 2))
            tree = cls10[wy] == L.TREE
            m = inside10 & (fnf > 0) & (fnf != 4)
            fnf_sum.append(
                {
                    "wc_year": wy,
                    "fnf_year": fy,
                    "wc_tree_share": float(tree[m].mean()),
                    "fnf_forest_share": float(forest[m].mean()),
                    "fnf_forest_gt90_share": float((fnf == 1)[m].mean()),
                    "wc_tree_fnf_nonforest": float((~forest & tree)[m].sum() / tree[m].sum()),
                    "fnf_forest_wc_nottree": float((forest & ~tree)[m].sum() / forest[m].sum()),
                    "agreement": float((forest == tree)[m].mean()),
                    "n_pixels": int(m.sum()),
                }
            )
    pd.concat(fnf_rows, ignore_index=True).to_csv(out / "fnf_crosstab.csv", index=False)
    pd.DataFrame(fnf_sum).to_csv(out / "fnf_summary.csv", index=False)
    res["fnf_summary"] = fnf_sum
    res["fnf_class_counts"] = fnf_counts
    _timed(timings, "fnf", t0)

    # ---- class by elevation and slope (descriptive; the DEM is a DSM, ADR 0015) ---------------
    t0 = time.time()
    buf = T.nested_geobox(fine, 3, buffer_m=30.0)
    dem = T.load_cop_dem(aoi, buf)
    st = T.terrain_stack(dem.values, T.TERRAIN_RES_M)[:, 1:-1, 1:-1]
    elev, slope = st[0], st[1]
    assert elev.shape == tuple(coarse.shape)
    qs = [0, 0.2, 0.4, 0.6, 0.8, 1.0]
    tables = []
    res["terrain_bands"] = {}
    for name, v in (("elevation_m", elev), ("slope_deg", slope)):
        edges = weighted_quantile(v, w30, qs)
        res["terrain_bands"][name] = [float(e) for e in edges]
        tables.append(class_by_band(mode21, v, w30, edges, name))
    pd.concat(tables, ignore_index=True).to_csv(out / "class_by_terrain.csv", index=False)
    res["terrain_check"] = {
        "elevation_min_m": float(np.nanmin(elev[w30 > 0])),
        "elevation_max_m": float(np.nanmax(elev[w30 > 0])),
        "slope_p01_p50_p99_deg": [
            float(v) for v in weighted_quantile(slope, w30, [0.01, 0.5, 0.99])
        ],
        "slope_max_deg": float(np.nanmax(slope[w30 > 0])),
        "tree_share_by_slope_gt_30": float(
            w30[(slope > 30) & (mode21 == L.TREE)].sum() / w30[slope > 30].sum()
        ),
    }
    _timed(timings, "terrain", t0)

    # ---- one S2 window, labelled non-independent (D5c) ---------------------------------------
    if with_s2:
        t0 = time.time()
        res["s2_check"] = _s2_index_by_class(aoi, fine, cls10[2021], inside10, out)
        _timed(timings, "s2_check", t0)

    res["timings"] = timings
    (out / "run_summary.json").write_text(json.dumps(res, indent=1, default=float))
    return res


def _s2_index_by_class(
    aoi: Any, fine: Any, cls: NDArray, inside: NDArray[np.bool_], out: Path
) -> dict[str, Any]:
    """Composite one window and tabulate index percentiles per WorldCover 2021 class."""
    import rasterio

    from highland import composites as C
    from highland.indices import INDEX_NAMES

    season, sy = S2_CHECK
    one_day = timedelta(days=1)
    start, end = C._window_span(C.SEASONS[season], sy)
    items, _ = stac.dedupe_s2(
        stac.search_items(stac.S2_COLLECTION, aoi, str(start - one_day), str(end + one_day), None)
    )
    sdir = out / "s2_check"
    C.composite_window(items, aoi, season, sy, sdir, geobox=fine)
    paths = C._paths(sdir, season, sy)
    with rasterio.open(paths["indices"]) as r:
        arr = r.read()
        names = list(r.descriptions)
    with rasterio.open(paths["obs"]) as r:
        n_obs = r.read(1)
    rows = []
    for code in sorted(np.unique(cls[inside]).tolist()):
        m = inside & (cls == code)
        for k, n in enumerate(names):
            v = arr[k][m]
            v = v[np.isfinite(v)]
            if v.size:
                q = np.percentile(v, [10, 25, 50, 75, 90])
                rows.append(
                    {
                        "code": int(code),
                        "name": L.WC_CLASSES[int(code)],
                        "index": n,
                        "n_pixels": int(m.sum()),
                        "n_finite": int(v.size),
                        "p10": q[0],
                        "p25": q[1],
                        "p50": q[2],
                        "p75": q[3],
                        "p90": q[4],
                    }
                )
    pd.DataFrame(rows).to_csv(out / "index_by_class.csv", index=False)
    meta = json.loads(paths["meta"].read_text())
    return {
        "window": f"{season} {sy}",
        "n_scenes": len(meta["scenes"]),
        "items_sha256": meta["params"]["items_sha256"],
        "index_names": [n for n in INDEX_NAMES],
        "median_n_obs_inside": float(np.median(n_obs[inside])),
    }


def main(argv: list[str] | None = None) -> int:
    """Command line entry: python -m highland.landcover_run [--no-s2] [--root DIR]."""
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", default=".", help="repository root (default: cwd)")
    p.add_argument("--no-s2", action="store_true", help="skip the optional S2 window (D5c)")
    a = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO)
    res = run_all(a.root, with_s2=not a.no_s2)
    print(json.dumps(res["timings"], indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
