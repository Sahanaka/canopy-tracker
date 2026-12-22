"""Vector patches from per-cell detections (M1.7): labelling, size null, ids, attributes, polygons.

All grids are (y, x) on the 30 m Landsat grid of ADR 0017; stacks are (t, y, x) or (t-1, y, x) for
year pairs. NBR is unitless; year 0 means "no detection". Nothing here reads or writes files.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from affine import Affine
from numpy.typing import NDArray
from scipy import ndimage

from highland import change as ch

Bool = NDArray[np.bool_]
I32 = NDArray[np.int32]

CELL_M = 30.0  # cell edge in metres (ADR 0017)
CELL_HA = 0.09  # cell area in hectares
EPOCH = np.datetime64("2000-01-01")
GROUPINGS = ("year", "any", "pm1")
# flag name in change.FLAG_BITS -> patch share column (0-1)
FLAG_SHARES = {
    "era_boundary": "sh_era",
    "slc_off_only_year": "sh_slcoff",
    "thin_neighbour": "sh_thin_nb",
    "one_year_dip": "sh_dip",
    "season_unconfirmed": "sh_season_unc",
    "rec_truncated": "sh_rec_trunc",
    "grass_both_wc": "sh_grass_wc",
    "shadow_flag_either_year": "sh_shadow",
}


def _structure(connectivity: int) -> Bool:
    if connectivity not in (4, 8):
        raise ValueError(f"connectivity must be 4 or 8, got {connectivity}")
    return ndimage.generate_binary_structure(2, 1 if connectivity == 4 else 2)


def component_sizes(binary: Bool, connectivity: int = 8) -> NDArray[np.int64]:
    """Return the size in cells (>= 1) of each connected component of a (y, x) bool grid."""
    lab, _ = ndimage.label(binary, structure=_structure(connectivity))
    return np.bincount(lab.ravel())[1:].astype(np.int64)


def contacts(labels: I32, connectivity: int = 8) -> dict[int, set[int]]:
    """Return {label: labels of touching components} for a (y, x) label grid (0 = background)."""
    st = _structure(connectivity)
    out: dict[int, set[int]] = {}
    for i, sl in enumerate(ndimage.find_objects(labels), start=1):
        if sl is None:
            continue
        win = tuple(slice(max(s.start - 1, 0), s.stop + 1) for s in sl)
        sub = labels[win]
        own = sub == i
        ring = ndimage.binary_dilation(own, structure=st) & ~own & (sub > 0)
        out[i] = {int(j) for j in np.unique(sub[ring])}
    return out


def label_patches(
    year: NDArray[np.integer], connectivity: int = 8, grouping: str = "year"
) -> NDArray[np.int32]:
    """Return patch labels 1..n (0 = none) of a (y, x) detection-year grid (season-year, 0 = none).

    grouping "year": only same-year cells join (ADR 0027). "any": year-blind. "pm1": as "year",
    then touching y and y+1 components join, earliest y first, each component at most once, so a
    patch spans at most two years (sensitivity only).
    """
    if grouping not in GROUPINGS:
        raise ValueError(f"grouping must be one of {GROUPINGS}, got {grouping!r}")
    st = _structure(connectivity)
    if grouping == "any":
        return ndimage.label(year > 0, structure=st)[0].astype(np.int32)
    out = np.zeros(year.shape, np.int32)
    label_year = [0]
    n = 0
    for y in np.unique(year[year > 0]):
        lab, m = ndimage.label(year == y, structure=st)
        out[lab > 0] = lab[lab > 0] + n
        n += m
        label_year += [int(y)] * m
    if grouping == "year":
        return out
    touch = contacts(out, connectivity)
    claimed: set[int] = set()
    remap = np.arange(n + 1, dtype=np.int32)
    for y in sorted(set(label_year[1:])):
        free = {i for i in range(1, n + 1) if i not in claimed and label_year[i] in (y, y + 1)}
        seen: set[int] = set()
        for i in sorted(free):
            if i in seen:
                continue
            group, todo = {i}, [i]
            while todo:
                for j in touch.get(todo.pop(), set()):
                    if j in free and j not in group and label_year[j] in (y, y + 1):
                        group.add(j)
                        todo.append(j)
            seen |= group
            if len({label_year[j] for j in group}) == 2:
                claimed |= group
                for j in group:
                    remap[j] = min(group)
    merged = remap[out]
    _, inv = np.unique(merged, return_inverse=True)
    inv = inv.reshape(out.shape)
    return (inv if (merged == 0).any() else inv + 1).astype(np.int32)


# ---- size null -----------------------------------------------------------------------------------


def post_drop_mask(drop: Bool, horizon: int = ch.HORIZON_YEARS) -> Bool:
    """Return bool (t-1, y, x): a drop cell occurred in one of the `horizon` year pairs before."""
    out = np.zeros_like(drop)
    for p in range(drop.shape[0]):
        out[p] = drop[max(p - horizon, 0) : p].any(axis=0)
    return out


def pair_component_sizes(
    z_all: NDArray,
    elig: Bool,
    mask: Bool,
    k: float,
    pairs: Sequence[int],
    connectivity: int = 8,
    exclude: Bool | None = None,
) -> tuple[list[NDArray], list[NDArray]]:
    """Return per-pair component sizes (cells) of drops (z >= k) and of rises (z <= -k).

    `z_all` and `elig` are (t-1, y, x), z unitless; `exclude` removes rise cells (same shape).
    """
    drops, rises = [], []
    for p in pairs:
        ok = elig[p] & mask
        with np.errstate(invalid="ignore"):
            d = ok & (z_all[p] >= k)
            r = ok & (z_all[p] <= -k)
        if exclude is not None:
            r &= ~exclude[p]
        drops.append(component_sizes(d, connectivity))
        rises.append(component_sizes(r, connectivity))
    return drops, rises


def null_size_curve(
    z_all: NDArray,
    elig: Bool,
    mask: Bool,
    k: float,
    pairs: Sequence[int],
    connectivity: int = 8,
    exclude: Bool | None = None,
) -> pd.DataFrame:
    """Return the patch-level mirror curve over sizes s (cells) pooled over `pairs`.

    Columns: s, n_drop, n_rise (components >= s), fdr = n_rise / n_drop, se = sqrt(n_rise) / n_drop
    (Poisson), eq_drop, eq_rise (components of exactly s), local (eq_rise / eq_drop), cells_drop,
    cells_rise (cells in components >= s).
    """
    drops, rises = pair_component_sizes(z_all, elig, mask, k, pairs, connectivity, exclude)
    d = np.concatenate([np.zeros(0, np.int64), *drops])
    r = np.concatenate([np.zeros(0, np.int64), *rises])
    top = int(max(d.max(initial=0), r.max(initial=0)))
    rows = []
    for s in range(1, top + 1):
        nd, nr = int((d >= s).sum()), int((r >= s).sum())
        ed, er = int((d == s).sum()), int((r == s).sum())
        rows.append(
            {
                "s": s,
                "n_drop": nd,
                "n_rise": nr,
                "fdr": nr / nd if nd else np.nan,
                "se": float(np.sqrt(nr)) / nd if nd else np.nan,
                "eq_drop": ed,
                "eq_rise": er,
                "local": er / ed if ed else np.nan,
                "cells_drop": int(d[d >= s].sum()),
                "cells_rise": int(r[r >= s].sum()),
            }
        )
    return pd.DataFrame(rows)


def choose_min_cells(curve: pd.DataFrame, q: float) -> int | None:
    """Return the smallest size s (cells) with n_rise / n_drop <= q (0-1); None if none."""
    if curve.empty:
        return None
    ok = curve[(curve.n_drop > 0) & (curve.n_rise <= q * curve.n_drop + 1e-9)]
    return int(ok.s.min()) if len(ok) else None


def resample_min_cells(
    drops: Sequence[NDArray], rises: Sequence[NDArray], q: float, n_draws: int, seed: int
) -> NDArray[np.int64]:
    """Return the rule's minimum size (cells) in `n_draws` resamples of the pairs; 0 = none."""
    top = int(max([a.max(initial=0) for a in (*drops, *rises)])) + 1
    s = np.arange(1, top + 1)
    d = np.array([(a[:, None] >= s).sum(axis=0) for a in drops])
    r = np.array([(a[:, None] >= s).sum(axis=0) for a in rises])
    rng = np.random.default_rng(seed)
    out = np.zeros(n_draws, np.int64)
    for b in range(n_draws):
        i = rng.integers(0, len(drops), len(drops))
        nd, nr = d[i].sum(axis=0), r[i].sum(axis=0)
        ok = np.flatnonzero((nd > 0) & (nr <= q * nd + 1e-9))
        out[b] = s[ok[0]] if ok.size else 0
    return out


# ---- ids and interiors ---------------------------------------------------------------------------


def anchor_pid(labels: NDArray[np.integer]) -> NDArray[np.uint32]:
    """Return (y, x) pid = flat index + 1 of each patch's first row-major cell; 0 = none."""
    flat = labels.ravel()
    idx = np.flatnonzero(flat > 0)
    lab, first = np.unique(flat[idx], return_index=True)
    lut = np.zeros(int(flat.max(initial=0)) + 1, np.uint32)
    lut[lab] = idx[first] + 1
    return lut[labels]


def anchor_cell(pid: int, ncols: int) -> tuple[int, int]:
    """Return the (row, col) of the anchor cell of `pid` on a grid `ncols` cells wide."""
    return divmod(int(pid) - 1, ncols)


def patch_id_string(year: int, pid: int, ncols: int) -> str:
    """Return the stable id "{year}-r{row}c{col}" of a patch (season-year, anchor cell indices)."""
    row, col = anchor_cell(pid, ncols)
    return f"{int(year)}-r{row:03d}c{col:03d}"


def core_cells(labels: NDArray[np.integer]) -> Bool:
    """Return bool (y, x): patch cells whose 8 neighbours are all in the same patch."""
    lo = ndimage.minimum_filter(labels, size=3, mode="constant", cval=0)
    hi = ndimage.maximum_filter(labels, size=3, mode="constant", cval=0)
    return (labels > 0) & (lo == labels) & (hi == labels)


def deepest_cell(labels: NDArray[np.integer]) -> dict[int, tuple[int, int]]:
    """Return {label: (row, col)} of the cell farthest (Euclidean, cells) from the patch edge.

    Ties go to the lowest row-major index.
    """
    ids = [int(i) for i in np.unique(labels) if i > 0]
    ny, nx = labels.shape
    out: dict[int, tuple[int, int]] = {}
    for i in ids:
        rows, cols = np.nonzero(labels == i)
        r0, c0 = rows.min(), cols.min()
        win = np.zeros((rows.max() - r0 + 3, cols.max() - c0 + 3), bool)
        win[rows - r0 + 1, cols - c0 + 1] = True
        dist = ndimage.distance_transform_edt(win)[rows - r0 + 1, cols - c0 + 1]
        j = int(np.argmax(dist))  # nonzero() is row-major, argmax takes the first
        out[i] = (int(rows[j]), int(cols[j]))
    return out


# ---- attributes ----------------------------------------------------------------------------------


def _finite(a: NDArray) -> NDArray:
    return a[np.isfinite(a)]


def _stat(a: NDArray, fn: Any) -> float:
    v = _finite(a)
    return float(fn(v)) if v.size else float("nan")


def _date(days: float) -> str | None:
    return str(EPOCH + np.timedelta64(int(np.floor(days)), "D")) if np.isfinite(days) else None


def patch_attributes(
    pid: NDArray[np.uint32],
    layers: Mapping[str, NDArray],
    flags: Mapping[str, Bool],
    inside: Bool,
    mask: Bool,
    nbr: NDArray,
    n_obs: NDArray,
    years: Sequence[int],
    sigma: NDArray,
    k: float,
) -> pd.DataFrame:
    """Return one row per patch (sorted by pid); columns are listed in outputs/M1.7/README.md.

    `layers` (y, x): drop_year, drop_corr (NBR), z, pre_nbr, post_nbr, slope_ts (NBR/yr), yryr,
    d_cos_i, shadow_share_pre/post (0-1), first_low_days_since_2000, slope_deg, elevation_m,
    wc_tree (bool). `flags`: bool grids for FLAG_SHARES. `inside` (AOI) and `mask` (forest, ADR
    0023) are bool (y, x); a patch touching a cell outside either is flagged. `low_by` / `low_med`
    are the first / cell-median date a cell was seen below the level. `nbr`, `n_obs` (t, y, x);
    `sigma` (t-1,)
    NBR per year pair; k unitless. Areas are n_cells x 0.09 ha. NaN values are skipped.
    `sh_above_lvl_{h}y`: cells with NBR(y+h) >= pre_nbr - k x sigma_pair among those with
    n_obs >= 3 in y+h (the level can be <= 0 NBR; not evidence of vegetation).
    """
    core = core_cells(pid)
    deep = deepest_cell(pid)
    near_outside = _near(~inside)
    near_unmasked = _near(~mask)
    touch = contacts(_dense(pid), 8)
    ids = [int(i) for i in np.unique(pid) if i > 0]
    year_of = {i: int(layers["drop_year"][pid == i][0]) for i in ids}
    ncols = pid.shape[1]
    sid = {i: patch_id_string(year_of[i], i, ncols) for i in ids}
    index = {y: t for t, y in enumerate(years)}
    rows = []
    for n, i in enumerate(ids, start=1):
        m = pid == i
        y = year_of[i]
        if np.any(layers["drop_year"][m] != y):
            raise ValueError(f"patch {sid[i]} mixes drop years")
        v = {key: np.asarray(a)[m] for key, a in layers.items()}
        cells = int(m.sum())
        days = _finite(v["first_low_days_since_2000"])
        shadow = np.fmax(v["shadow_share_pre"], v["shadow_share_post"])
        adj = sorted(sid[ids[j - 1]] for j in touch.get(n, set()) if _adjacent(year_of, ids, j, y))
        row: dict[str, Any] = {
            "patch_id": sid[i],
            "pid": i,
            "year": y,
            "year_from": y - 1,
            "year_to": y,
            "low_by": _date(days.min()) if days.size else None,
            "low_med": _date(float(np.median(days))) if days.size else None,
            "n_cells": cells,
            "area_ha": round(cells * CELL_HA, 2),
            "n_core": int((core & m).sum()),
            "drop_mean": _stat(v["drop_corr"], np.mean),
            "drop_max": _stat(v["drop_corr"], np.max),
            "z_median": _stat(v["z"], np.median),
            "pre_nbr": _stat(v["pre_nbr"], np.median),
            "post_nbr": _stat(v["post_nbr"], np.median),
            "slope_mean": _stat(v["slope_deg"], np.mean),
            "slope_core": _stat(np.asarray(layers["slope_deg"])[core & m], np.mean),
            "elev_mean": _stat(v["elevation_m"], np.mean),
            "shadow_share": _stat(shadow, np.mean),
            "d_cos_i": _stat(v["d_cos_i"], np.mean),
            "rec_slope": _stat(v["slope_ts"], np.median),
            "n_rec_cells": int(np.isfinite(v["slope_ts"]).sum()),
            "yryr": _stat(v["yryr"], np.median),
        }
        for name, col in FLAG_SHARES.items():
            row[col] = float(np.asarray(flags[name])[m].mean())
        row["sh_wc_tree"] = float(v["wc_tree"].astype(bool).mean())
        t = index[y]
        thr = v["pre_nbr"] - k * sigma[t - 1]
        for h in (1, 2):
            if t + h < len(years):
                later = nbr[t + h][m]
                ok = (n_obs[t + h][m] >= ch.MIN_OBS) & np.isfinite(later) & np.isfinite(thr)
            else:
                later, ok = np.full(cells, np.nan), np.zeros(cells, bool)
            row[f"n_above_lvl_{h}y"] = int(ok.sum())
            row[f"sh_above_lvl_{h}y"] = float((later[ok] >= thr[ok]).mean()) if ok.any() else np.nan
        post = _finite(v["post_nbr"])
        row["sh_post_neg"] = float((post < 0).mean()) if post.size else float("nan")
        row["at_aoi_edge"] = bool((near_outside & m).any())
        row["at_mask_edge"] = bool((near_unmasked & m).any())
        row["adj_year_ids"] = ";".join(adj)
        row["row"], row["col"] = deep[i]
        rows.append(row)
    return pd.DataFrame(rows)


def _near(outside: Bool) -> Bool:
    """Return cells 8-adjacent to (or in) `outside`, plus the outer ring of the grid."""
    out = ndimage.binary_dilation(outside, structure=_structure(8))
    out[[0, -1], :] = True
    out[:, [0, -1]] = True
    return out


def trajectories(
    labels: NDArray[np.integer],
    ids: Sequence[int],
    nbr: NDArray,
    n_obs: NDArray,
    years: Sequence[int],
) -> pd.DataFrame:
    """Return one row per (label in `ids`, year): median NBR and clear observations over its cells.

    `labels` is (y, x); `nbr` (unitless, NaN skipped) and `n_obs` (count) are (t, y, x). Columns:
    label, year, n_cells, nbr_median, n_obs_median, n_obs_min.
    """
    rows = []
    for i in ids:
        m = labels == i
        for t, y in enumerate(years):
            obs = n_obs[t][m]
            rows.append(
                {
                    "label": int(i),
                    "year": int(y),
                    "n_cells": int(m.sum()),
                    "nbr_median": _stat(nbr[t][m], np.median),
                    "n_obs_median": float(np.median(obs)),
                    "n_obs_min": int(obs.min()),
                }
            )
    return pd.DataFrame(rows)


def _dense(pid: NDArray[np.uint32]) -> I32:
    """Relabel pid to 1..n in ascending pid order (0 stays 0)."""
    u, inv = np.unique(pid, return_inverse=True)
    inv = inv.reshape(pid.shape)
    return (inv if u.size and u[0] == 0 else inv + 1).astype(np.int32)


def _adjacent(year_of: Mapping[int, int], ids: Sequence[int], j: int, y: int) -> bool:
    return abs(year_of[ids[j - 1]] - y) == 1


# ---- vectors -------------------------------------------------------------------------------------


def vectorise(pid: NDArray[np.uint32], transform: Affine, crs: str) -> gpd.GeoDataFrame:
    """Return one (Multi)Polygon per pid along pixel edges, in `crs` (metres), sorted by pid.

    No smoothing; holes are interior rings; diagonal-only links give a MultiPolygon. Raises if an
    area differs from n_cells x cell area.
    """
    from rasterio.features import shapes

    a = pid.astype(np.int32)
    parts: dict[int, list] = {}
    for geom, value in shapes(a, mask=a > 0, connectivity=4, transform=transform):
        parts.setdefault(int(value), []).append(shapely.geometry.shape(geom))
    ids = sorted(parts)
    gdf = gpd.GeoDataFrame(
        {"pid": np.asarray(ids, np.int64)},
        geometry=[shapely.union_all(parts[i]) for i in ids],
        crs=crs,
    )
    if ids:
        cells = np.bincount(a.ravel())[ids]
        area = cells * abs(transform.a * transform.e)
        if not (np.allclose(gdf.area.values, area, rtol=0, atol=1e-3) and gdf.is_valid.all()):
            raise RuntimeError("patch polygons do not match the cell counts or are invalid")
    return gdf
