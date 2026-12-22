# ruff: noqa: E501
"""Scripted M1.7 run: vector patches from the M1.6 detections (outputs/M1.7/).

`python -m highland.patches_run [--force] [--min-cells N]` reads outputs/M1.6 (detection year,
layers, flags, forest mask, terrain) and the outputs/M1.5 NBR stack. Stages: inputs, null, patches,
sensitivity, figure, readme. A stage is skipped when its parameters match `meta/<stage>.json` and
its files exist. The minimum size is the D3 rule applied to the size null (ADR 0028) unless
`--min-cells` overrides it.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from highland import change as ch
from highland import disturbance_final as fin
from highland import disturbance_run as dr
from highland import patches as P

log = logging.getLogger(__name__)

SCHEMA = 2
S2_GRASS_NBR_MEDIAN = 0.42  # ADR 0017 (Sentinel-2, one window): context only
CONNECTIVITY = 8  # ADR 0027
N_RESAMPLE = 5000  # resamples of the year pairs, spread of the rule's answer (ADR 0028)
NULL_TRAJECTORY_MIN_CELLS = 12  # rise components listed (ADR 0028)
FLOORS = (1, 2, 3, 6)  # alternative floors reported as sensitivities (6 cells ~ FAO 0.5 ha)
NCOLS = dr.ADR17_SHAPE[1]


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def stage(
    out: Path,
    name: str,
    params: dict[str, Any],
    fn: Callable[[], dict[str, Any]],
    files: tuple[str, ...],
    force: bool,
) -> dict[str, Any]:
    """`disturbance_run.run_stage`, re-run also when any of its output `files` is missing."""
    missing = any(not (out / f).exists() for f in files)
    return dr.run_stage(out, name, params, fn, force or missing)


# ---- loading -------------------------------------------------------------------------------------


def load_context(root: Path) -> dict[str, Any]:
    """Load the M1.5 stack and M1.6 rasters on the ADR 0017 grid."""
    from highland.aoi import load_aoi
    from highland.inventory import aoi_inside_mask

    m15, m16 = root / "outputs" / "M1.5", root / "outputs" / "M1.6"
    gb = dr.load_grid(m15)
    aoi = load_aoi()
    nbr, cnt = dr.load_stack(m15)
    fs, nm, _ = dr.read_bands(m16 / "forest_start.tif")
    lay, ln, _ = dr.read_bands(m16 / "disturbance_layers.tif")
    layers = {k: lay[i] for k, i in ln.items()}
    ter, tn, _ = dr.read_bands(m16 / "terrain_landsat.tif")
    layers["slope_deg"], layers["elevation_m"] = ter[tn["slope_deg"]], ter[tn["elevation_m"]]
    layers["wc_tree"] = fs[nm["wc_union"]] > 0
    year = dr.read_bands(m16 / "disturbance_year.tif")[0][0].astype(np.uint16)
    packed = dr.read_bands(m16 / "disturbance_flags.tif")[0][0]
    fin16 = json.loads((m16 / "run_summary.json").read_text())["final"]
    return {
        "gb": gb,
        "aoi": aoi,
        "inside": aoi_inside_mask(aoi, gb),
        "nbr": nbr,
        "n_obs": cnt["n_obs"],
        "layers": layers,
        "year": year,
        "flags": {n: ch.unpack_flags(packed, n) for n in ch.FLAG_BITS},
        "masks": {
            "primary": fs[nm["forest_start"]] > 0,
            "union": fs[nm["forest_union"]] > 0,
            "intersection": fs[nm["forest_intersection"]] > 0,
        },
        "q": float(fin16["q"]),
        "first_drop_year": int(fin16["first_drop_year"]),
    }


def run_detect(c: dict[str, Any], q: float, mask: str = "primary") -> dict[str, Any]:
    """Re-run the M1.6 detection at FDR level q (0-1) on one forest mask."""
    fin.quiet()
    return fin.detect(
        c["nbr"],
        c["n_obs"],
        dr.YEARS,
        c["masks"][mask],
        c["inside"],
        c["first_drop_year"],
        q=q,
    )


def year_grid(det: dict[str, Any], mask: NDArray) -> NDArray[np.uint16]:
    """Return the detection season-year per cell (0 = none) of a detection result."""
    later = np.asarray(dr.YEARS[1:])[np.clip(det["idx_k"], 0, None)]
    return np.where((det["idx_k"] >= 0) & mask, later, 0).astype(np.uint16)


def null_pairs(first_drop_year: int) -> list[int]:
    """Return indices of the searchable pairs that do not cross a sensor-era boundary."""
    bnd = fin.boundary_pairs(dr.YEARS)
    return [p for p, y in enumerate(dr.YEARS[1:]) if y >= first_drop_year and not bnd[p]]


def rule(
    det: dict[str, Any], mask: NDArray, q: float, first: int, connectivity: int, after_drop: bool
) -> tuple[pd.DataFrame, int | None]:
    """Return (size-null curve, D3 minimum size in cells or None); `after_drop` = variant a2."""
    exclude = None
    if after_drop:
        with np.errstate(invalid="ignore"):
            exclude = P.post_drop_mask(det["elig"] & mask[None] & (det["z_all"] >= det["k"]))
    curve = P.null_size_curve(
        det["z_all"], det["elig"], mask, det["k"], null_pairs(first), connectivity, exclude
    )
    return curve, P.choose_min_cells(curve, q)


# ---- stages --------------------------------------------------------------------------------------


def inputs_stage(root: Path, c: dict[str, Any]) -> dict[str, Any]:
    """Check the detection grid and that the re-run detection equals disturbance_year.tif."""
    det = run_detect(c, c["q"])
    if not np.array_equal(year_grid(det, c["masks"]["primary"]), c["year"]):
        raise RuntimeError("re-run detection differs from outputs/M1.6/disturbance_year.tif")
    return {
        "shape": list(c["gb"].shape),
        "corner": [c["gb"].transform.c, c["gb"].transform.f],
        "q": c["q"],
        "k": det["k"],
        "first_drop_year": c["first_drop_year"],
        "n_detected": int((c["year"] > 0).sum()),
        "m16_run_summary_sha256": _sha(root / "outputs" / "M1.6" / "run_summary.json"),
    }


def null_stage(out: Path, c: dict[str, Any]) -> dict[str, Any]:
    """Write the size-null curves and plot; return the rule's answers and their resampling spread."""
    det = run_detect(c, c["q"])
    mask, q, first = c["masks"]["primary"], c["q"], c["first_drop_year"]
    pairs = null_pairs(first)
    with np.errstate(invalid="ignore"):
        drop = det["elig"] & mask[None] & (det["z_all"] >= det["k"])
        rise = det["elig"] & mask[None] & (det["z_all"] <= -det["k"])
    prior = P.post_drop_mask(drop)
    frames, answers = [], {}
    for conn in (8, 4):
        for var, after in (("a1", False), ("a2", True)):
            curve, s = rule(det, mask, q, first, conn, after)
            curve.insert(0, "variant", var)
            curve.insert(0, "connectivity", conn)
            frames.append(curve)
            d, r = P.pair_component_sizes(
                det["z_all"],
                det["elig"],
                mask,
                det["k"],
                pairs,
                conn,
                prior if after else None,
            )
            boot = P.resample_min_cells(d, r, q, N_RESAMPLE, dr.SEED)
            found = boot[boot > 0]
            at = curve[curve.s == s].iloc[0]
            answers[f"{conn}_{var}"] = {
                "min_cells": s,
                "n_drop": int(at.n_drop),
                "n_rise": int(at.n_rise),
                "fdr": float(at.fdr),
                "se": float(at.se),
                "resample_percentiles_5_25_50_75_95": np.percentile(
                    found, [5, 25, 50, 75, 95]
                ).tolist(),
                "resample_share_none": float((boot == 0).mean()),
                "large_rise_components": {
                    int(dr.YEARS[p + 1]): [int(v) for v in np.sort(a)[::-1] if v >= 4]
                    for p, a in zip(pairs, r, strict=True)
                    if (a >= 4).any()
                },
            }
    expected, seen = 0.0, 0
    for i in pairs:
        ok = det["elig"][i] & mask
        cells = ok & rise[i]
        n, total = int(cells.sum()), int(ok.sum())
        expected += n * (n - 1) / 2 * 8 / (total - 1)
        seen += int((P.component_sizes(cells, CONNECTIVITY) >= 2).sum())
    curves = pd.concat(frames, ignore_index=True)
    curves.to_csv(out / "null_size_curve.csv", index=False)
    plot_curve(curves, q, out / "null_size_curve.png")
    return {
        "n_pairs": len(pairs),
        "n_drop_cells": int(drop[pairs].sum()),
        "n_rise_cells": int(rise[pairs].sum()),
        "n_rise_cells_after_drop": int((rise & prior)[pairs].sum()),
        "n_resample": N_RESAMPLE,
        "seed": dr.SEED,
        "answers": answers,
        "independence_expected_adjacent_pairs": expected,
        "independence_formula": "sum over pairs of n(n-1)/2 * 8/(N-1); n rise cells, "
        "N eligible mask cells; grid edges ignored",
        "n_rise_components_ge2": seen,
    }


def null_components(
    c: dict[str, Any], det: dict[str, Any], pid: NDArray[np.uint32], ids: dict[int, str]
) -> pd.DataFrame:
    """Return one row per rise component >= 12 cells: extent (cell indices), overlap, yearly NBR.

    `ids` maps the pid of each kept patch to its id; overlap is "patch_id:cells", ";"-joined.
    Columns nbr_<year> hold the median annual NBR (unitless) over the component's cells.
    """
    mask = c["masks"]["primary"]
    rows = []
    for p in null_pairs(c["first_drop_year"]):
        with np.errstate(invalid="ignore"):
            rise = det["elig"][p] & mask & (det["z_all"][p] <= -det["k"])
        labels = P.label_patches(rise.astype(np.uint16), CONNECTIVITY, "any")
        big = [
            i
            for i, n in enumerate(np.bincount(labels.ravel()))
            if i and n >= NULL_TRAJECTORY_MIN_CELLS
        ]
        for i in big:
            cells = labels == i
            r, col = np.nonzero(cells)
            hit, n = np.unique(pid[cells], return_counts=True)
            t = P.trajectories(labels, [i], c["nbr"], c["n_obs"], dr.YEARS)
            rows.append(
                {
                    "rise_year": dr.YEARS[p + 1],
                    "n_cells": int(cells.sum()),
                    "row_min": int(r.min()),
                    "row_max": int(r.max()),
                    "col_min": int(col.min()),
                    "col_max": int(col.max()),
                    "kept_overlap": ";".join(
                        f"{ids[int(a)]}:{int(b)}"
                        for a, b in zip(hit, n, strict=True)
                        if int(a) in ids
                    ),
                    **{f"nbr_{y}": v for y, v in zip(t.year, t.nbr_median, strict=True)},
                }
            )
    return pd.DataFrame(rows).sort_values("n_cells", ascending=False)


def build(
    c: dict[str, Any],
    year: NDArray[np.uint16],
    det: dict[str, Any],
    min_cells: int,
    connectivity: int = CONNECTIVITY,
    grouping: str = "year",
) -> tuple[NDArray[np.int32], NDArray[np.uint32], NDArray[np.int64]]:
    """Return (labels, pid of kept patches, sizes by label) for one variant of the detections."""
    labels = P.label_patches(year, connectivity, grouping)
    sizes = np.bincount(labels.ravel())
    sizes[0] = 0
    pid = P.anchor_pid(labels)
    return labels, np.where(sizes[labels] >= min_cells, pid, 0).astype(np.uint32), sizes


def summarise(sizes: NDArray, labels: NDArray, year: NDArray, min_cells: int) -> dict[str, Any]:
    """Return counts, area (ha) and size spread (cells) of the patches >= min_cells."""
    keep = np.flatnonzero((sizes >= min_cells) & (sizes > 0))
    s = sizes[keep]
    years = {int(year[labels == i].min()) for i in keep}
    return {
        "n_patches": int(s.size),
        "n_cells": int(s.sum()),
        "area_ha": round(float(s.sum()) * P.CELL_HA, 2),
        "median_cells": float(np.median(s)) if s.size else np.nan,
        "max_cells": int(s.max()) if s.size else 0,
        "n_years": len(years),
    }


def patches_stage(out: Path, c: dict[str, Any], min_cells: int) -> dict[str, Any]:
    """Write patches.geojson, patches.csv, patch_id.tif and patch_by_year.csv."""
    from highland.io import write_cog, write_geojson

    det = run_detect(c, c["q"])
    gb, year = c["gb"], c["year"]
    labels = P.label_patches(year, CONNECTIVITY, "year")
    pid = P.anchor_pid(labels)
    attrs = P.patch_attributes(
        pid,
        c["layers"],
        c["flags"],
        c["inside"],
        c["masks"]["primary"],
        c["nbr"],
        c["n_obs"],
        dr.YEARS,
        det["sig"],
        det["k"],
    )
    centre_x = gb.transform.c + (attrs.col + 0.5) * gb.transform.a
    centre_y = gb.transform.f + (attrs.row + 0.5) * gb.transform.e
    lonlat = _to_lonlat(centre_x.to_numpy(), centre_y.to_numpy())
    attrs["lon"], attrs["lat"] = np.round(lonlat[0], 6), np.round(lonlat[1], 6)
    attrs = attrs.drop(columns=["row", "col"])
    kept = attrs.n_cells >= min_cells
    table = attrs.copy()
    table["kept"] = kept
    table["reason"] = np.where(kept, "", f"n_cells < {min_cells}")
    table.to_csv(out / "patches.csv", index=False)
    kept_pid = np.where(np.isin(pid, attrs.pid[kept]), pid, 0).astype(np.uint32)
    write_cog(
        kept_pid,
        out / "patch_id.tif",
        gb.transform,
        dr.CRS,
        0,
        descriptions=["pid"],
        tags={"note": f"pid of kept patches (>= {min_cells} cells); 0 = none; see patches.csv"},
    )
    gdf = P.vectorise(kept_pid, gb.transform, dr.CRS).merge(
        attrs[kept], on="pid", how="left", validate="1:1"
    )
    cols = ["patch_id", "pid"] + [k for k in attrs.columns if k not in ("patch_id", "pid")]
    write_geojson(gdf[cols + ["geometry"]], out / "patches.geojson")

    noshadow = P.anchor_pid(
        P.label_patches(np.where(c["flags"]["shadow_flag_either_year"], 0, year), CONNECTIVITY)
    )
    u, n = np.unique(noshadow[noshadow > 0], return_counts=True)
    ns_year = {int(p): int(year.ravel()[p - 1]) for p in u}
    rows = []
    for y in dr.YEARS[1:]:
        if y < c["first_drop_year"]:
            continue
        a = attrs[attrs.year == y]
        big = [int(m) for p, m in zip(u, n, strict=True) if ns_year[int(p)] == y and m >= min_cells]
        rows.append(
            {
                "year": y,
                "n_components": len(a),
                "n_patches": int((a.n_cells >= min_cells).sum()),
                "area_ha": round(float(a.n_cells[a.n_cells >= min_cells].sum()) * P.CELL_HA, 2),
                "n_patches_without_shadow_flag": len(big),
                "area_ha_without_shadow_flag": round(sum(big) * P.CELL_HA, 2),
            }
        )
    by_year = pd.DataFrame(rows)
    by_year.to_csv(out / "patch_by_year.csv", index=False)

    k = attrs[kept]
    ids = {int(i): str(s) for i, s in zip(k.pid, k.patch_id, strict=True)}
    traj = P.trajectories(kept_pid, list(ids), c["nbr"], c["n_obs"], dr.YEARS)
    traj = traj.rename(columns={"label": "pid"})
    traj.insert(0, "patch_id", traj.pid.map(ids))
    traj.to_csv(out / "patch_trajectories.csv", index=False)
    null_components(c, det, kept_pid, ids).to_csv(
        out / "null_components_trajectories.csv", index=False
    )
    level = c["layers"]["pre_nbr"] - det["k"] * det["sig"][np.clip(det["idx_k"], 0, None)]
    levels = {}
    for name, cells in (("detected", year > 0), ("kept", kept_pid > 0)):
        v = level[cells]
        v = v[np.isfinite(v)]
        levels[name] = {
            "n_cells": int(v.size),
            "min": float(v.min()),
            "median": float(np.median(v)),
            "max": float(v.max()),
            "share_below_s2_grass_median": float((v < S2_GRASS_NBR_MEDIAN).mean()),
        }
    slope, core = c["layers"]["slope_deg"], P.core_cells(pid)
    diff = (k.slope_mean - k.slope_core).dropna()
    numeric = [
        x for x in k.select_dtypes("number").columns if x not in ("pid", "year", "year_from")
    ]
    numeric = [x for x in numeric if x not in ("year_to", "lon", "lat")]
    stats = k[numeric].agg(["count", "min", "median", "mean", "max"]).T
    stats.to_csv(out / "attribute_summary.csv", index_label="attribute")
    return {
        "min_cells": min_cells,
        "detection_level_nbr": levels,
        "slope_deg": {
            "edge_cells_mean": float(np.nanmean(slope[(kept_pid > 0) & ~core])),
            "core_cells_mean": float(np.nanmean(slope[(kept_pid > 0) & core])),
            "patch_mean_minus_core": {
                "n": int(diff.size),
                "min": float(diff.min()),
                "median": float(diff.median()),
                "max": float(diff.max()),
            },
        },
        "n_at_mask_edge": int(k.at_mask_edge.sum()),
        "n_components": len(attrs),
        "n_kept": int(kept.sum()),
        "n_dropped": int((~kept).sum()),
        "cells_kept": int(k.n_cells.sum()),
        "cells_dropped": int(attrs.n_cells[~kept].sum()),
        "area_ha_kept": round(float(k.n_cells.sum()) * P.CELL_HA, 2),
        "sizes_kept_cells": sorted(int(v) for v in k.n_cells),
        "patches_by_year": {
            int(r.year): int(r.n_patches) for r in by_year.itertuples() if r.n_patches
        },
        "attributes": json.loads(stats.to_json(orient="index")),
        "n_with_core": int((k.n_core > 0).sum()),
        "n_at_aoi_edge": int(k.at_aoi_edge.sum()),
        "n_with_adjacent_year": int((k.adj_year_ids != "").sum()),
        "n_majority_season_unconfirmed": int((k.sh_season_unc > 0.5).sum()),
        "n_cells_shadow_flag": int(c["flags"]["shadow_flag_either_year"][kept_pid > 0].sum()),
        "geojson_bytes": (out / "patches.geojson").stat().st_size,
        "geometry_types": gdf.geom_type.value_counts().to_dict(),
    }


def _to_lonlat(x: NDArray, y: NDArray) -> tuple[NDArray, NDArray]:
    from pyproj import Transformer

    return Transformer.from_crs(dr.CRS, "EPSG:4326", always_xy=True).transform(x, y)


def sensitivity_stage(out: Path, c: dict[str, Any], min_cells: int) -> dict[str, Any]:
    """Write sensitivity.csv (and by-year areas): one row per choice changed from the primary."""
    q0, first = c["q"], c["first_drop_year"]
    det = run_detect(c, q0)
    year = c["year"]
    rows, by_year = [], []

    def add(
        name: str,
        yr: NDArray,
        d: dict[str, Any],
        mc: int,
        conn: int = CONNECTIVITY,
        grouping: str = "year",
        q: float = q0,
        mask: str = "primary",
        after: bool = False,
    ) -> None:
        labels, _, sizes = build(c, yr, d, mc, conn, grouping)
        s = summarise(sizes, labels, yr, mc)
        answer = rule(d, c["masks"][mask], q, first, conn, after)[1]
        rows.append(
            {
                "variant": name,
                "connectivity": conn,
                "grouping": grouping,
                "mask": mask,
                "q": q,
                "k": d["k"],
                "min_cells": mc,
                **s,
                "rule_min_cells": answer,
            }
        )
        big = np.where(sizes[labels] >= mc, yr, 0)
        for y in dr.YEARS[1:]:
            if y >= first:
                by_year.append(
                    {
                        "variant": name,
                        "year": y,
                        "area_ha": round(float((big == y).sum()) * P.CELL_HA, 2),
                    }
                )

    add("primary", year, det, min_cells)
    for f in FLOORS:
        add(f"floor_{f}", year, det, f)
    add("conn4_same_floor", year, det, min_cells, conn=4)
    conn4 = rule(det, c["masks"]["primary"], q0, first, 4, False)[1]
    add("conn4_own_rule", year, det, conn4, conn=4)
    a2 = rule(det, c["masks"]["primary"], q0, first, 8, True)[1]
    add("null_a2_own_rule", year, det, a2, after=True)
    add("year_blind", year, det, min_cells, grouping="any")
    add("merge_pm1", year, det, min_cells, grouping="pm1")
    for name, flag in (
        ("season_confirmed_cells_only", "season_unconfirmed"),
        ("excl_shadow_flag", "shadow_flag_either_year"),
        ("excl_thin_neighbour", "thin_neighbour"),
        ("excl_grass_both", "grass_both_wc"),
        ("excl_era_boundary", "era_boundary"),
    ):
        add(name, np.where(c["flags"][flag], 0, year).astype(np.uint16), det, min_cells)
    for q in dr.Q_ALT:
        d = run_detect(c, q)
        add(f"q_{q:.2f}", year_grid(d, c["masks"]["primary"]), d, min_cells, q=q)
    for m in ("union", "intersection"):
        d = run_detect(c, q0, m)
        add(f"mask_{m}", year_grid(d, c["masks"][m]), d, min_cells, mask=m)
    sens = pd.DataFrame(rows)
    sens["rule_min_cells"] = sens.rule_min_cells.astype("Int64")
    sens.to_csv(out / "sensitivity.csv", index=False)
    pd.DataFrame(by_year).to_csv(out / "sensitivity_by_year.csv", index=False)
    return {"rows": json.loads(sens.to_json(orient="records"))}


# ---- figures -------------------------------------------------------------------------------------


def plot_curve(curves: pd.DataFrame, q: float, path: Path) -> None:
    """Plot patch-level mirror FDR (+-1 Poisson SE) against minimum size in cells."""
    import matplotlib

    matplotlib.use("Agg", force=False)
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(1, 2, figsize=(10, 3.8), sharey=True)
    for ax, conn in zip(axes, (8, 4), strict=True):
        for var, label, col in (
            ("a1", "all rises (used)", "#0072B2"),
            ("a2", "without rises after a drop", "#E69F00"),
        ):
            t = curves[(curves.connectivity == conn) & (curves.variant == var) & (curves.s <= 24)]
            ax.plot(t.s, t.fdr, marker="o", ms=3, color=col, label=label)
            ax.fill_between(t.s, t.fdr - t.se, t.fdr + t.se, color=col, alpha=0.15)
        ax.axhline(q, color="0.3", ls="--", lw=1, label=f"q = {q:.2f}")
        ax.set_title(f"{conn}-connected")
        ax.set_xlabel("minimum size s (30 m cells)")
    axes[0].set_ylabel("rise / drop components >= s")
    axes[0].legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


def figure_stage(out: Path, c: dict[str, Any], min_cells: int) -> dict[str, Any]:
    """Write patches_map.png (EPSG:32644): hillshade, patches by year, AOI, scale bar, areas."""
    import matplotlib

    matplotlib.use("Agg", force=False)
    import matplotlib.pyplot as plt
    from matplotlib.colors import BoundaryNorm, ListedColormap
    from matplotlib.lines import Line2D

    from highland import terrain as T

    gb = c["gb"]
    labels = P.label_patches(c["year"], CONNECTIVITY)
    sizes = np.bincount(labels.ravel())
    sizes[0] = 0
    big = (sizes[labels] >= min_cells) & (labels > 0)
    small = (labels > 0) & ~big
    first, last = c["first_drop_year"], dr.YEARS[-1]
    cmap = ListedColormap(matplotlib.colormaps["viridis"](np.linspace(0, 1, last - first + 1)))
    norm = BoundaryNorm(np.arange(first - 0.5, last + 1), cmap.N)
    x0, y0 = gb.transform.c, gb.transform.f
    ny, nx = gb.shape
    ext = (x0, x0 + nx * P.CELL_M, y0 - ny * P.CELL_M, y0)

    fig, (ax, bar) = plt.subplots(
        1, 2, figsize=(13, 8.6), gridspec_kw={"width_ratios": [3.1, 1]}, layout="constrained"
    )
    hs = T.hillshade(c["layers"]["elevation_m"], P.CELL_M).astype(float)
    hs[[0, -1], :] = np.nan
    hs[:, [0, -1]] = np.nan
    ax.imshow(hs, cmap="gray", extent=ext, vmin=0, vmax=255, alpha=0.75, interpolation="nearest")
    im = ax.imshow(
        np.where(big, c["year"], np.nan),
        cmap=cmap,
        norm=norm,
        extent=ext,
        interpolation="nearest",
    )
    anchors = P.anchor_pid(labels)
    for cells, colour in ((small, "#595959"), (big, "black")):
        if cells.any():
            pid = np.where(cells, anchors, 0).astype(np.uint32)
            edges = P.vectorise(pid, gb.transform, dr.CRS).boundary
            edges.plot(ax=ax, color=colour, linewidth=0.6)
    c["aoi"].to_crs(dr.CRS).boundary.plot(ax=ax, color="#CC79A7", linewidth=1.6, linestyle="--")
    sx, sy = ext[0] + 500, ext[2] + 450
    ax.plot([sx, sx + 1000], [sy, sy], color="black", lw=5, solid_capstyle="butt")
    ax.plot([sx, sx + 1000], [sy, sy], color="white", lw=2, solid_capstyle="butt")
    ax.text(sx + 500, sy + 130, "1 km", ha="center", fontsize=9, backgroundcolor="white")
    nx_, ny_ = ext[1] - 500, ext[3] - 900
    ax.annotate(
        "N (grid)",
        xy=(nx_, ny_ + 600),
        xytext=(nx_, ny_),
        ha="center",
        fontsize=9,
        arrowprops={"arrowstyle": "-|>", "color": "black"},
        bbox={"fc": "white", "ec": "none", "alpha": 0.8},
    )
    ax.set_xlim(ext[0] - 150, ext[1] + 150)
    ax.set_ylim(ext[2] - 150, ext[3] + 150)
    ax.set_aspect("equal")
    ax.set_xlabel("easting, m (EPSG:32644)")
    ax.set_ylabel("northing, m")
    ax.ticklabel_format(style="plain")
    ax.legend(
        handles=[
            Line2D([], [], color="black", lw=1, label=f"patch >= {min_cells} cells (fill = year)"),
            Line2D(
                [], [], color="#595959", lw=1, label=f"detections < {min_cells} cells (not kept)"
            ),
            Line2D([], [], color="#CC79A7", lw=1.6, ls="--", label="AOI"),
        ],
        loc="upper center",
        bbox_to_anchor=(0.5, -0.08),
        ncols=3,
        fontsize=8,
        frameon=False,
    )
    cb = fig.colorbar(
        im, ax=ax, orientation="horizontal", shrink=0.85, ticks=range(first, last + 1, 3)
    )
    cb.set_label(
        "season-year label (event in y-1 or y)\n"
        "adjacent years look alike: read the year from the patch attribute"
    )
    years = np.arange(first, last + 1)
    area = [float((big & (c["year"] == y)).sum()) * P.CELL_HA for y in years]
    bar.barh(years, area, color=cmap(norm(years)), edgecolor="black", linewidth=0.4)
    for y, a in zip(years, area, strict=True):
        n = len(np.unique(labels[big & (c["year"] == y)]))
        if n:
            bar.text(a, y, f" {n}", va="center", fontsize=8)
    bar.invert_yaxis()
    bar.set_yticks(years)
    bar.tick_params(axis="y", labelsize=8)
    bar.set_xlabel("kept area, ha (number = patches)")
    bar.margins(x=0.12)
    ax.set_title(
        f"Severe NBR drops (stand-replacing or burn-type), patches >= {min_cells} cells ({min_cells * P.CELL_HA:.2f} ha)",
        fontsize=10,
    )
    fig.savefig(out / "patches_map.png", dpi=160)
    plt.close(fig)
    return {"file": "patches_map.png", "area_ha_plotted": round(sum(area), 2)}


# ---- readme and environment ----------------------------------------------------------------------


def export_environment(path: Path) -> str:
    """Write the explicit conda package list to `path`; return how it was made."""
    exe = shutil.which("micromamba") or shutil.which("conda")
    if exe is None:
        return "not written: no micromamba or conda on PATH"
    import sys

    cmd = [exe, "env", "export", "--explicit", "-p", sys.prefix]
    if exe.endswith("conda"):
        cmd = [exe, "list", "--explicit", "-p", sys.prefix]
    res = subprocess.run(cmd, capture_output=True, text=True, check=True)
    lines = res.stdout.splitlines()
    start = next(i for i, ln in enumerate(lines) if ln.startswith(("#", "@EXPLICIT")))
    keep = [ln for ln in lines[start:] if ln.startswith(("#", "@", "http", "file"))]
    path.write_text("\n".join(keep) + "\n")
    return f"{Path(exe).name} explicit export, {sum(ln.startswith('http') for ln in keep)} packages"


README = """# outputs/M1.7: disturbance patches

Made by `python -m highland.patches_run` from `outputs/M1.6/` (detections, layers, flags, forest
mask, terrain) and the NBR stack in `outputs/M1.5/`. Rebuild with `--force`. Grid: ADR 0017 (30 m,
EPSG:32644). q = {q}, k = {k}; 8-connected, same-year cells only (ADR 0027); minimum size
**{min_cells} cells ({min_ha:.2f} ha)** (ADR 0028). Kept: **{n_kept} patches, {area:.2f} ha**;
{n_dropped} smaller components ({cells_dropped} cells) are not kept.

## Read this before using the patches

- **Severe openings only** (stand-replacing or burn-type, ADR 0025). Thinning and partial opening are not mapped.
- **Year** is a season-year label with +-1 uncertainty: the event lies in `year_from` or `year_to`
  (ADR 0024). `low_by` is the first date any cell was seen below the level (a single scene, so
  sensitive to one missed cloud or shadow); `low_med` is the median of the cells' first such dates.
  Neither is the onset.
- **The minimum size is weakly supported.** At {min_cells} cells the mirror FDR is {n_rise}/{n_drop} = {fdr:.3f}
  (Poisson SE {se:.3f}); resampling the year pairs gives 5th/50th/95th percentile sizes of
  {p5:g}/{p50:g}/{p95:g} cells. Smaller openings are not shown to be false; see `patches.csv`.
- **The shadow-flag comparison has no power here.** The Landsat flag hardly ever fires in this AOI
  (9 cells in 27 years, ADR 0022) and on no detected cell (the 2000 and 2003 cells fall in season-years with no searchable drop); {n_shadow} kept cells are flagged, so
  results with and without it are identical ({shadow_note}; `patch_by_year.csv`). This does not show
  that illumination has no effect; `d_cos_i` is the informative term (ADR 0022).
- **2026 patches have no following year pair**, so no mirror rise is possible and the test is
  anti-conservative for them (ADR 0025).
- **Slope** comes from a surface model (GLO-30 DSM): a canopy step at a clearing edge can inflate it.
  `slope_core` uses interior cells only and is empty where a patch has none. Edge cells average
  {edge:.1f} and core cells {core:.1f} degrees over the kept patches; per patch `slope_mean - slope_core`
  runs {dmin:.1f} to {dmax:.1f} degrees. No ground-slope claim.
- **Area** is n_cells x 0.09 ha. Patches touching the AOI edge (`at_aoi_edge`) or the forest mask (`at_mask_edge`) are lower bounds.
- `sh_above_lvl_*` means NBR is back above the detection level (as low as {lvl_min:.2f} NBR; **not
  evidence of vegetation**). No patch is classified as burned (ADR 0029).
- **Map colours:** viridis cannot separate adjacent years; read the year from the attribute or the
  side panel.

## Weakly supported patches (valid for the 13-cell floor)

Kept, but check them before relying on them (counts are cells; yearly NBR and observation counts in
`patch_trajectories.csv`; ADR 0029):

- `2019-r009c110`: 16 of 17 cells majority grass in both WorldCover years; 17 of 17 season-unconfirmed.
- `2026-r256c262`: 12 of 15 cells grass in both years; 14 of 15 season-unconfirmed; final year, so
  no following pair and no mirror.
- `2005-r327c126`: 15 of 23 cells one-year dip; 23 of 23 season-unconfirmed; the 2005 composite has a
  median of 4 observations; touches the AOI edge.

## Files

- `patches.geojson`: kept patches, EPSG:4326 (RFC 7946, 6 decimals, about 0.1 m); pixel edges, holes kept.
- `patches.csv`: every component, with `kept` and `reason`.
- `patch_id.tif`: uint32 `pid` of **kept** patches only (0 = none). Unkept components are not written
  here; their `pid` in `patches.csv` is (row x {ncols} + col + 1) of their north-west-most cell.
- `patch_trajectories.csv`: median annual NBR and median / minimum clear observations per kept patch
  and season-year. `null_components_trajectories.csv`: the rise components of 12 cells or more
  in the size null, with extent, overlap with kept patches and yearly median NBR (ADR 0028).
- `patch_by_year.csv`, `attribute_summary.csv`, `sensitivity.csv`, `sensitivity_by_year.csv`,
  `null_size_curve.csv`, `null_size_curve.png`, `patches_map.png`, `run_summary.json`,
  `environment.explicit.txt` ({env}), `meta/`.

## Attributes

| name | meaning |
|---|---|
| `patch_id`, `pid` | `{{year}}-r{{row:03d}}c{{col:03d}}` (zero-padded) of the first cell in row-major order; integer of the same cell |
| `year`, `year_from`, `year_to` | season-year label (Dec to Nov); `year - 1`; `year` |
| `low_by`, `low_med` | first date any cell was seen below the level / median over cells of that date (ISO) |
| `n_cells`, `area_ha`, `n_core` | 30 m cells; ha; cells whose 8 neighbours are in the patch |
| `drop_mean`, `drop_max`, `z_median` | offset-corrected NBR drop; drop / pair noise scale |
| `pre_nbr`, `post_nbr` | median annual NBR before and at the drop year |
| `slope_mean`, `slope_core`, `elev_mean` | degrees (all cells; core cells); metres |
| `shadow_share`, `sh_shadow` | mean over cells of the larger pre/post shadowed-observation share; share flagged |
| `d_cos_i` | mean change of cos(solar incidence) across the pair |
| `rec_slope`, `n_rec_cells`, `yryr` | median Theil-Sen NBR/yr after the drop and cells used; median 5-year ratio |
| `sh_era`, `sh_slcoff`, `sh_thin_nb`, `sh_dip`, `sh_season_unc`, `sh_rec_trunc`, `sh_grass_wc` | share of cells with the M1.6 flag (0-1) |
| `sh_wc_tree` | share with any WorldCover tree cover 2020/21 |
| `sh_above_lvl_1y`, `sh_above_lvl_2y`, `n_above_lvl_1y`, `n_above_lvl_2y` | share back above the detection level pre_nbr - k x sigma in year y+1 (y+2), over the n cells with >= 3 observations; not evidence of vegetation |
| `sh_post_neg` | share of cells with post-drop NBR < 0 |
| `at_aoi_edge`, `at_mask_edge` | touches a cell outside the AOI / outside the forest mask (8 neighbours) |
| `adj_year_ids` | `;`-joined ids of touching components labelled y - 1 or y + 1 (may be unkept: see `patches.csv`) |
| `lon`, `lat` | centre of the cell deepest inside the patch |
"""


def readme_stage(out: Path, res: dict[str, Any]) -> dict[str, Any]:
    """Write README.md and environment.explicit.txt from the run results."""
    env = export_environment(out / "environment.explicit.txt")
    p, a = res["patches"], res["null"]["answers"]["8_a1"]
    pc = a["resample_percentiles_5_25_50_75_95"]
    identical = "checked, same patches and areas"
    by = pd.read_csv(out / "patch_by_year.csv")
    if not (by.area_ha == by.area_ha_without_shadow_flag).all():
        identical = "NOT identical here: compare the two columns"
    (out / "README.md").write_text(
        README.format(
            q=res["inputs"]["q"],
            k=res["inputs"]["k"],
            min_cells=p["min_cells"],
            min_ha=p["min_cells"] * P.CELL_HA,
            n_kept=p["n_kept"],
            area=p["area_ha_kept"],
            n_dropped=p["n_dropped"],
            cells_dropped=p["cells_dropped"],
            n_rise=a["n_rise"],
            n_drop=a["n_drop"],
            fdr=a["fdr"],
            se=a["se"],
            p5=pc[0],
            p50=pc[2],
            p95=pc[4],
            n_shadow=p["n_cells_shadow_flag"],
            shadow_note=identical,
            ncols=NCOLS,
            edge=p["slope_deg"]["edge_cells_mean"],
            core=p["slope_deg"]["core_cells_mean"],
            dmin=p["slope_deg"]["patch_mean_minus_core"]["min"],
            dmax=p["slope_deg"]["patch_mean_minus_core"]["max"],
            lvl_min=p["detection_level_nbr"]["detected"]["min"],
            env=env,
        )
    )
    return {"environment": env}


# ---- orchestration -------------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    """Command-line entry point: run all stages into outputs/M1.7."""
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=".", type=Path)
    ap.add_argument("--force", action="store_true")
    ap.add_argument(
        "--min-cells", type=int, default=None, help="override the D3 rule (30 m cells, >= 1)"
    )
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    root = a.root.resolve()
    out = root / "outputs" / "M1.7"
    out.mkdir(parents=True, exist_ok=True)
    c = load_context(root)
    base = {
        "schema": SCHEMA,
        "m16": _sha(root / "outputs" / "M1.6" / "run_summary.json"),
        "layers": _sha(root / "outputs" / "M1.6" / "disturbance_layers.tif"),
        "year": _sha(root / "outputs" / "M1.6" / "disturbance_year.tif"),
    }
    res: dict[str, Any] = {}
    res["inputs"] = stage(out, "inputs", base, lambda: inputs_stage(root, c), (), a.force)
    res["null"] = stage(
        out,
        "null",
        {**base, "n": N_RESAMPLE, "seed": dr.SEED},
        lambda: null_stage(out, c),
        ("null_size_curve.csv", "null_size_curve.png"),
        a.force,
    )
    derived = res["null"]["answers"][f"{CONNECTIVITY}_a1"]["min_cells"]
    min_cells = a.min_cells if a.min_cells is not None else derived
    if min_cells is None or min_cells < 1:
        raise SystemExit("the size null gives no minimum size; pass --min-cells (owner decision)")
    mp = {**base, "min_cells": min_cells, "connectivity": CONNECTIVITY}
    res["patches"] = stage(
        out,
        "patches",
        mp,
        lambda: patches_stage(out, c, min_cells),
        (
            "patches.geojson",
            "patches.csv",
            "patch_id.tif",
            "patch_by_year.csv",
            "attribute_summary.csv",
            "patch_trajectories.csv",
            "null_components_trajectories.csv",
        ),
        a.force,
    )
    res["sensitivity"] = stage(
        out,
        "sensitivity",
        {**mp, "floors": FLOORS, "q_alt": dr.Q_ALT},
        lambda: sensitivity_stage(out, c, min_cells),
        ("sensitivity.csv", "sensitivity_by_year.csv"),
        a.force,
    )
    res["figure"] = stage(
        out,
        "figure",
        mp,
        lambda: figure_stage(out, c, min_cells),
        ("patches_map.png",),
        a.force,
    )
    res["readme"] = stage(
        out,
        "readme",
        {**mp, "results": dr._hash(res)},
        lambda: readme_stage(out, res),
        ("README.md", "environment.explicit.txt"),
        a.force,
    )
    res["min_cells_from_rule"] = derived
    res["timing"] = {
        p.stem: json.loads(p.read_text())["timing"] for p in sorted((out / "meta").glob("*.json"))
    }
    (out / "run_summary.json").write_text(json.dumps(res, indent=1, default=float))
    log.info("done: %d patches, %.2f ha", res["patches"]["n_kept"], res["patches"]["area_ha_kept"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
