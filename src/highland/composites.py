"""Seasonal (Sentinel-2 L2A, 10 m) and annual (Landsat C2 L2, 30 m) median composites (UTM 44N)."""

from __future__ import annotations

import hashlib
import json
import logging
import warnings
from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path

import dask
import geopandas as gpd
import numpy as np
import pandas as pd
import pystac
import xarray as xr
from numpy.typing import NDArray
from odc.geo.geobox import GeoBox

from highland import stac
from highland.indices import INDEX_NAMES, all_indices, out_of_range_share
from highland.inventory import _meta_row, _window_span, aoi_inside_mask, season_year
from highland.io import write_cog
from highland.masking import (
    M12_KEEP_CAST_SHADOW,
    M12_KEEP_UNCLASSIFIED,
    qa_clear,
    s2_dn_to_reflectance,
    scl_class_shares,
    scl_clear,
)

log = logging.getLogger(__name__)

# Met Department seasons (CLAUDE.md, ADR 0011); December counts toward the following season-year.
SEASONS: dict[str, tuple[int, ...]] = {
    "FIM": (3, 4),
    "SWM": (5, 6, 7, 8, 9),
    "SIM": (10, 11),
    "NEM": (12, 1, 2),
}
REFLECTANCE_BANDS: tuple[str, ...] = tuple(stac.S2_BANDS)  # blue, green, red, nir, nir08, ...
OBS_BANDS: tuple[str, ...] = ("n_obs", "thin", "window_day_median")
OBS_NODATA = 65535
THIN_MAX_OBS = 2  # ADR 0013 (D3): a median rejects a contaminated value only when n_obs >= 3
SCHEMA_VERSION = 1


def season_years(first: int = 2016, last: int = 2026) -> list[tuple[str, int]]:
    """Return (season, season-year) pairs 2016-2026 without the partial SIM 2026 (ADR 0011)."""
    return [(s, y) for y in range(first, last + 1) for s in SEASONS if (s, y) != ("SIM", 2026)]


def window_groups(
    items: Sequence[pystac.Item], season: str, sy: int
) -> dict[str, list[pystac.Item]]:
    """Return acquisitions (key '<platform>_<local date>') of one season-year, in date order."""
    months = SEASONS[season]
    out: dict[str, list[pystac.Item]] = {}
    for key, group in stac.acquisition_groups(items, "s2").items():
        d = stac.local_date(min(i.datetime for i in group if i.datetime is not None))
        if season_year(int(d[:4]), int(d[5:7]), months) == sy:
            out[key] = group
    return out


def items_hash(items: Sequence[pystac.Item]) -> str:
    """Return the sha256 hex digest of the sorted item ids."""
    return hashlib.sha256("\n".join(sorted(i.id for i in items)).encode()).hexdigest()


def scene_stack(
    groups: Mapping[str, Sequence[pystac.Item]],
    geobox: GeoBox,
    keep: tuple[bool, bool] = (M12_KEEP_CAST_SHADOW, M12_KEEP_UNCLASSIFIED),
    season: str | None = None,
    sy: int | None = None,
) -> xr.Dataset:
    """Return lazy (time, y, x) float32 reflectance 0-1, indices, bool 'valid' and uint8 'scl'.

    Reflectance and indices are NaN where the SCL keep-set (keep = keep class 2, keep class 7)
    or any DN-0 band removes the pixel. Coordinates 'window_day' (1 = first day of the window)
    and 'acq_id' are attached on time when season and sy are given.
    """
    if not groups:
        raise ValueError("No acquisitions in this window.")
    scenes = []
    for key, items in groups.items():
        ds = stac.load_s2_acquisition(list(items), geobox)
        bl = str(ds.attrs["baseline"])
        refl = xr.Dataset(
            {
                b: xr.apply_ufunc(
                    s2_dn_to_reflectance,
                    ds[b],
                    kwargs={"baseline": bl},
                    dask="parallelized",
                    output_dtypes=[np.float32],
                )
                for b in REFLECTANCE_BANDS
            }
        )
        clear = xr.apply_ufunc(
            scl_clear,
            ds["scl"],
            kwargs={"keep_cast_shadow": keep[0], "keep_unclassified": keep[1]},
            dask="parallelized",
            output_dtypes=[bool],
        )
        finite = xr.concat([refl[b].notnull() for b in REFLECTANCE_BANDS], dim="b").all("b")
        valid = clear & finite
        refl = refl.where(valid)
        idx = all_indices(refl)
        scene = xr.merge([refl, idx, valid.rename("valid"), ds["scl"]])
        coords: dict[str, tuple[str, list[object]]] = {"acq_id": ("time", [key])}
        if season is not None and sy is not None:
            d = stac.local_date(min(i.datetime for i in items if i.datetime is not None))
            day = (date.fromisoformat(d) - _window_span(SEASONS[season], sy)[0]).days + 1
            coords["window_day"] = ("time", [day])
        scenes.append(scene.assign_coords(coords))
    stack = xr.concat(scenes, dim="time")
    return stack.chunk({"time": -1})


def median_composite(stack: xr.Dataset) -> xr.Dataset:
    """Return per-pixel median reflectance, median of per-scene indices, n_obs, thin, window_day.

    n_obs (uint16) counts valid observations; thin (uint8) is 0 for none, 1 for 1-2, 2 for >= 3.
    window_day_median (uint16, 0 = none) is the median day of the window of the valid observations.
    """
    valid = stack["valid"]
    n_obs = valid.sum("time").astype(np.uint16)
    out: dict[str, xr.DataArray] = {}
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)  # all-NaN slices -> NaN, by design
        for name in (*REFLECTANCE_BANDS, *INDEX_NAMES):
            out[name] = stack[name].median("time", skipna=True).astype(np.float32)
        if "window_day" in stack.coords:
            day = xr.where(valid, stack["window_day"].astype(np.float32), np.nan)
            med = day.median("time", skipna=True)
            out["window_day_median"] = med.fillna(0).round().astype(np.uint16)
    out["n_obs"] = n_obs
    out["thin"] = xr.where(n_obs == 0, 0, xr.where(n_obs <= THIN_MAX_OBS, 1, 2)).astype(np.uint8)
    return xr.Dataset(out)


def _paths(out_dir: Path, season: str, sy: int) -> dict[str, Path]:
    stem = f"s2_{sy}_{season}"
    return {
        "indices": out_dir / f"{stem}_indices.tif",
        "reflectance": out_dir / f"{stem}_reflectance.tif",
        "obs": out_dir / f"{stem}_obs.tif",
        "masks": out_dir / "clear_masks" / f"{stem}.npz",
        "meta": out_dir / "meta" / f"{stem}.json",
    }


def _params(
    items: Sequence[pystac.Item], geobox: GeoBox, keep: tuple[bool, bool], aoi_sha: str
) -> dict[str, object]:
    t = geobox.transform
    return {
        "schema": SCHEMA_VERSION,
        "items_sha256": items_hash(items),
        "keep_cast_shadow": keep[0],
        "keep_unclassified": keep[1],
        "thin_max_obs": THIN_MAX_OBS,
        "shape": [int(v) for v in geobox.shape],
        "transform": [float(t.a), float(t.b), float(t.c), float(t.d), float(t.e), float(t.f)],
        "aoi_sha256": aoi_sha,
    }


def is_done(out_dir: Path, season: str, sy: int, params: Mapping[str, object]) -> bool:
    """Return True if all outputs of a window-year exist and carry the same parameters."""
    paths = _paths(out_dir, season, sy)
    if not all(p.exists() for p in paths.values()):
        return False
    try:
        meta = json.loads(paths["meta"].read_text())
    except (OSError, ValueError):
        return False
    return meta.get("params") == json.loads(json.dumps(params))


def _plain(x: object) -> object:
    if isinstance(x, (np.floating, np.integer)):
        return x.item()
    return x


def _summarise(
    season: str,
    sy: int,
    n_obs: NDArray[np.integer],
    idx: Mapping[str, NDArray[np.floating]],
    inside: NDArray[np.bool_],
    scenes: Sequence[Mapping[str, object]],
) -> dict[str, object]:
    n = n_obs[inside].astype(np.int64)
    row: dict[str, object] = {
        "season": season,
        "season_year": sy,
        "n_scenes": len(scenes),
        "n_scenes_with_clear": sum(1 for s in scenes if float(s["clear_fraction"]) > 0.0),  # type: ignore[arg-type]
        "baselines": ",".join(sorted({str(s["baseline"]) for s in scenes})),
        "n_obs_median": float(np.median(n)),
        "n_obs_p10": float(np.percentile(n, 10)),
        "n_obs_max": int(n.max()),
        "share_zero_obs": float((n == 0).mean()),
        "share_thin_1_2": float(((n >= 1) & (n <= THIN_MAX_OBS)).mean()),
        "share_le2_obs": float((n <= THIN_MAX_OBS).mean()),
        "share_ge3_obs": float((n >= 3).mean()),
        "scl2_share_mean": float(np.mean([s["scl_share_2"] for s in scenes])),  # type: ignore[arg-type]
        "scl7_share_mean": float(np.mean([s["scl_share_7"] for s in scenes])),  # type: ignore[arg-type]
        "thin_season_year": bool(np.median(n) <= THIN_MAX_OBS),
    }
    for name, a in idx.items():
        v = a[inside]
        f = v[np.isfinite(v)]
        row[f"{name}_finite_share"] = float(f.size / v.size)
        row[f"{name}_out_of_range_share"] = out_of_range_share(v)
        if f.size:
            q = np.percentile(f, [1, 50, 99])
            row.update({f"{name}_p01": float(q[0]), f"{name}_p50": float(q[1])})
            row.update({f"{name}_p99": float(q[2]), f"{name}_min": float(f.min())})
            row[f"{name}_max"] = float(f.max())
    return row


def composite_window(
    items: Sequence[pystac.Item],
    aoi: gpd.GeoDataFrame,
    season: str,
    sy: int,
    out_dir: str | Path,
    keep: tuple[bool, bool] = (M12_KEEP_CAST_SHADOW, M12_KEEP_UNCLASSIFIED),
    geobox: GeoBox | None = None,
    num_workers: int = 4,
    force: bool = False,
) -> Path:
    """Write the COGs, clear masks and metadata of one season-year; resumable; return obs path."""
    out = Path(out_dir)
    groups = window_groups(items, season, sy)
    sel = [i for g in groups.values() for i in g]
    geobox = geobox or stac.aoi_geobox(aoi, items, "s2", asset="B02", resolution=10.0)
    from highland.inventory import aoi_hash

    params = _params(sel, geobox, keep, aoi_hash(aoi))
    paths = _paths(out, season, sy)
    if not force and is_done(out, season, sy, params):
        log.info("%s %d: up to date, skipped", season, sy)
        return paths["obs"]

    stack = scene_stack(groups, geobox, keep, season, sy)
    comp = median_composite(stack)
    bundle = xr.merge([comp, stack["valid"], stack["scl"]])
    with dask.config.set(scheduler="threads", num_workers=num_workers):
        res = bundle.compute()
    inside = aoi_inside_mask(aoi, geobox)

    valid = res["valid"].values  # (time, y, x) bool
    scl = res["scl"].values
    acq_ids = [str(a) for a in res["acq_id"].values]
    scenes: list[dict[str, object]] = []
    for t, (key, items_t) in enumerate(groups.items()):
        row = _meta_row("s2", key, items_t)
        shares = scl_class_shares(scl[t], inside)
        scenes.append(
            {
                "acq_id": key,
                "season": season,
                "season_year": sy,
                "item_ids": ";".join(i.id for i in items_t),
                "date_local": row["date_local"],
                "baseline": row["baseline_max"],
                "sun_azimuth_deg": row["sun_azimuth_deg"],
                "sun_elevation_deg": row["sun_elevation_deg"],
                "window_day": int(res["window_day"].values[t]),
                "clear_fraction": float(valid[t][inside].mean()),
                **{f"scl_share_{c}": shares[c] for c in (0, 2, 7)},
            }
        )
    assert acq_ids == list(groups)

    tags = {
        "season": season,
        "season_year": str(sy),
        "n_scenes": str(len(groups)),
        "items_sha256": str(params["items_sha256"]),
        "scl_keep_cast_shadow": str(keep[0]),
        "scl_keep_unclassified": str(keep[1]),
        "terrain_flag": "not applied (M1.3)",
        "reflectance": "float32 0-1; per-band median; offset by baseline (DN-1000 if >= 04.00)",
        "indices": "median of per-scene indices; zero denominator -> NaN; no clipping",
    }
    t_, crs = geobox.transform, str(geobox.crs)

    def masked(name: str) -> NDArray[np.float32]:
        a = res[name].values.astype(np.float32)
        a[~inside] = np.nan
        return a

    idx = {n: masked(n) for n in INDEX_NAMES}
    refl = {n: masked(n) for n in REFLECTANCE_BANDS}
    write_cog(
        np.stack([idx[n] for n in INDEX_NAMES]),
        paths["indices"],
        t_,
        crs,
        np.nan,
        INDEX_NAMES,
        tags,
    )
    write_cog(
        np.stack([refl[n] for n in REFLECTANCE_BANDS]),
        paths["reflectance"],
        t_,
        crs,
        np.nan,
        REFLECTANCE_BANDS,
        tags,
    )
    obs = np.stack([res[n].values.astype(np.uint16) for n in OBS_BANDS])
    obs[:, ~inside] = OBS_NODATA
    write_cog(obs, paths["obs"], t_, crs, OBS_NODATA, OBS_BANDS, tags)
    paths["masks"].parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        paths["masks"],
        packed=np.packbits(valid, axis=-1),
        shape=np.array(valid.shape),
        acq_ids=np.array(acq_ids),
        sun_azimuth_deg=np.array([s["sun_azimuth_deg"] for s in scenes], dtype=np.float32),
        sun_elevation_deg=np.array([s["sun_elevation_deg"] for s in scenes], dtype=np.float32),
    )
    summary = _summarise(season, sy, res["n_obs"].values, idx, inside, scenes)
    paths["meta"].parent.mkdir(parents=True, exist_ok=True)
    paths["meta"].write_text(
        json.dumps(
            {"params": params, "summary": summary, "scenes": scenes}, default=_plain, indent=1
        )
    )
    return paths["obs"]


def unpack_clear_masks(path: str | Path) -> tuple[NDArray[np.bool_], list[str]]:
    """Return the (time, y, x) bool clear masks and acquisition ids saved by composite_window."""
    z = np.load(path)
    shape = tuple(int(v) for v in z["shape"])
    bits = np.unpackbits(z["packed"], axis=-1, count=shape[-1]).astype(bool)
    return bits, [str(a) for a in z["acq_ids"]]


def collect_summaries(out_dir: str | Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Read the per-window meta files; return (composite_summary, scenes_used) tables."""
    metas = sorted((Path(out_dir) / "meta").glob("s2_*.json"))
    summ, scenes = [], []
    for m in metas:
        d = json.loads(m.read_text())
        row = {k: v for k, v in d["summary"].items() if k != "n_scenes_with_data"}
        row["n_scenes_with_clear"] = sum(1 for sc in d["scenes"] if sc["clear_fraction"] > 0)
        summ.append(row)
        scenes.extend(d["scenes"])
    order = {s: i for i, s in enumerate(SEASONS)}
    s_df = pd.DataFrame(summ)
    if len(s_df):
        s_df = s_df.sort_values(
            ["season_year", "season"], key=lambda c: c.map(order) if c.name == "season" else c
        )
    return s_df.reset_index(drop=True), pd.DataFrame(scenes)


# --------------------------------------------------------------------------------------------
# Landsat annual composites (M1.5; ADR 0019-0022)
# --------------------------------------------------------------------------------------------

LS_INDEX_NAMES: tuple[str, ...] = ("nbr", "ndmi", "ndvi")
LS_OBS_BANDS: tuple[str, ...] = (
    "n_obs",
    "thin",
    "year_day_median",
    "n_FIM",
    "n_SWM",
    "n_SIM",
    "n_NEM",
    "n_L5",
    "n_L7",
    "n_L8",
    "n_L9",
    "n_slcoff",
    "n_obs_swm",
)
LS_PLATFORM_COL = {
    "landsat-5": "n_L5",
    "landsat-7": "n_L7",
    "landsat-8": "n_L8",
    "landsat-9": "n_L9",
}
LS_SCHEMA_VERSION = 1
SWM_ONLY = "SWM"  # the clearest Landsat window outside Uva's Oct-Feb main rains (plan D4)
BASELINE_CUTOFF = "2003-05-31"  # Landsat 7 SLC failure (inventory.SLC_OFF_START); scenes before it


def season_of_month(month: int) -> str:
    """Return the Met Department season code (FIM, SWM, SIM, NEM) of a calendar month 1-12."""
    for name, months in SEASONS.items():
        if month in months:
            return name
    raise ValueError(f"month must be 1-12, got {month}.")


def season_year_of(d: date | str) -> int:
    """Return the season-year of a local date: Dec(y-1)-Nov(y) is season-year y (ADR 0011)."""
    dd = date.fromisoformat(d) if isinstance(d, str) else d
    return dd.year + 1 if dd.month == 12 else dd.year


def year_day(d: date | str) -> int:
    """Return the day of the season-year, 1 = 1 December of the previous year (1-366)."""
    dd = date.fromisoformat(d) if isinstance(d, str) else d
    return (dd - date(season_year_of(dd) - 1, 12, 1)).days + 1


def landsat_year_groups(items: Sequence[pystac.Item], sy: int) -> dict[str, list[pystac.Item]]:
    """Return one season-year of Landsat acquisitions (key platform_localdate), in date order."""
    out: dict[str, list[pystac.Item]] = {}
    for key, group in stac.acquisition_groups(items, "landsat").items():
        d = stac.local_date(min(i.datetime for i in group if i.datetime is not None))
        if season_year_of(d) == sy:
            out[key] = group
    return out


def choose_sun_angles(
    items: Sequence[pystac.Item], lon: float, lat: float, tol_deg: float = 1.01
) -> dict[str, object]:
    """Return the sun angles (deg) to use for one acquisition and the check behind the choice.

    The STAC scene-centre view:sun_azimuth/elevation (mean over the items) is kept when it
    differs from the NOAA solar position at (lon, lat) and the item time by a slope-equivalent
    of less than tol_deg (ADR 0016: 1.01 deg); otherwise the computed AOI-centre values are used.
    """
    from highland import terrain as T

    az = float(np.mean([i.properties["view:sun_azimuth"] for i in items]))
    el = float(np.mean([i.properties["view:sun_elevation"] for i in items]))
    t0 = min(i.datetime for i in items if i.datetime is not None)
    caz, cel = T.solar_position(t0, lon, lat)
    d = T.sun_angle_difference(az, el, caz, cel)
    keep = d["slope_equiv_deg"] < tol_deg
    return {
        "az": az if keep else caz,
        "elev": el if keep else cel,
        "source": "stac" if keep else "aoi_centre",
        "stac_az": az,
        "stac_elev": el,
        "calc_az": caz,
        "calc_elev": cel,
        **d,
    }


def edge_interior_stat(
    index: NDArray[np.floating], valid: NDArray[np.bool_], masked_cloud: NDArray[np.bool_]
) -> dict[str, float]:
    """Return median index of valid pixels next to a cloud-masked pixel (8-neighbours) vs the rest.

    Diagnostic for the absence of extra dilation (plan D2): the unitless index of 'edge' and
    'interior' valid pixels, with their counts; NaN medians when a group is empty.
    """
    pad = np.pad(masked_cloud, 1)
    near = np.zeros_like(masked_cloud)
    for dy in (0, 1, 2):
        for dx in (0, 1, 2):
            if (dy, dx) != (1, 1):
                near |= pad[dy : dy + masked_cloud.shape[0], dx : dx + masked_cloud.shape[1]]
    edge, interior = valid & near, valid & ~near
    out: dict[str, float] = {"n_edge": int(edge.sum()), "n_interior": int(interior.sum())}
    out["median_edge"] = float(np.median(index[edge])) if edge.any() else float("nan")
    out["median_interior"] = float(np.median(index[interior])) if interior.any() else float("nan")
    return out


def landsat_scene(
    items: Sequence[pystac.Item],
    geobox: GeoBox,
    inside: NDArray[np.bool_],
    methods: Sequence[str] = ("none",),
    table: Mapping[str, tuple[float, float]] | None = None,
) -> dict[str, object]:
    """Load one acquisition and return its valid mask, per-method NBR/NDMI/NDVI and diagnostics.

    Scaling happens here, once (landsat.sr_dn_to_reflectance), then harmonisation per method,
    then the indices (unitless, float32, NaN where not valid). valid = QA_PIXEL clear (bits 0, 1,
    3, 4, 5; 2 on L8/9) and QA_RADSAT ok for the four bands and all four DN != 0 and every index
    finite. Diagnostic shares are fractions (0-1) of the inside-AOI pixels.
    """
    from highland import indices as I
    from highland import landsat as L
    from highland.masking import qa_flags

    platform = str(items[0].properties["platform"]).lower()
    ds = stac.load_landsat_acquisition(items, geobox).compute(scheduler="synchronous")
    dn = {b: np.asarray(ds[b].isel(time=0).values) for b in L.LS_BANDS}
    qa = np.asarray(ds["qa_pixel"].isel(time=0).values)
    rs = np.asarray(ds["qa_radsat"].isel(time=0).values)
    refl = {b: L.sr_dn_to_reflectance(v) for b, v in dn.items()}
    flags = qa_flags(qa, platform)
    clear = qa_clear(qa, platform)
    rad_ok = L.radsat_ok(rs, platform, L.LS_BANDS)
    finite = np.logical_and.reduce([np.isfinite(r) for r in refl.values()])
    base = clear & rad_ok & finite
    per_method: dict[str, dict[str, NDArray[np.float32]]] = {}
    for m in methods:
        h = L.harmonise(refl, platform, m, table)
        per_method[m] = {
            "nbr": I.nbr(h["nir08"], h["swir22"]),
            "ndmi": I.ndmi(h["nir08"], h["swir16"]),
            "ndvi": I.ndvi(h["red"], h["nir08"]),
        }
    valid = base.copy()
    for idx in per_method.values():
        for a in idx.values():
            valid &= np.isfinite(a)
    for idx in per_method.values():
        for k in idx:
            idx[k] = np.where(valid, idx[k], np.float32(np.nan)).astype(np.float32)

    n_in = int(inside.sum())

    def share(m: NDArray[np.bool_]) -> float:
        return float((m & inside).sum() / n_in)

    diag: dict[str, float] = {
        "clear_fraction": share(valid),
        "qa_clear_share": share(clear),
        "dn_fill_share": share(~finite),
        "radsat_bad_share": share(~rad_ok),
        **{f"qa_{k}_share": share(v) for k, v in flags.items()},
    }
    for b in L.LS_BANDS:
        sh = L.sr_range_shares(dn[b], inside)
        diag[f"below_valid_{b}"] = sh["below_valid_share"]
        diag[f"above_valid_{b}"] = sh["above_valid_share"]
        r = refl[b][inside]
        diag[f"negative_{b}"] = (
            float((r[np.isfinite(r)] < 0).mean()) if np.isfinite(r).any() else 0.0
        )
    # Range shares among the observations that are kept (valid & inside): D5 of the M1.5 plan.
    vin = valid & inside
    for b in L.LS_BANDS:
        n_v = max(int(vin.sum()), 1)
        diag[f"valid_below_{b}"] = float(((dn[b] < L.SR_VALID[0]) & vin).sum() / n_v)
        diag[f"valid_above_{b}"] = float(((dn[b] > L.SR_VALID[1]) & vin).sum() / n_v)
        diag[f"valid_negative_{b}"] = float(((refl[b] < 0) & vin).sum() / n_v)
    # What masking thin cirrus (L8/9 bit 2) costs: valid share if it were kept.
    keep_cirrus = qa_clear(qa, platform, mask_cirrus=False) & rad_ok & finite
    diag["clear_fraction_if_cirrus_kept"] = share(keep_cirrus)
    first = per_method[methods[0]]["nbr"]
    cloud_bad = flags["cloud"] | flags["dilated"] | flags["shadow"]
    diag.update(
        {f"edge_nbr_{k}": v for k, v in edge_interior_stat(first, valid, cloud_bad).items()}
    )
    return {"valid": valid, "indices": per_method, "diag": diag, "platform": platform}


def annual_median(
    indices: Mapping[str, NDArray[np.floating]],
    valid: NDArray[np.bool_],
    year_days: Sequence[int],
    seasons: Sequence[str],
    platforms: Sequence[str],
    slc_off: Sequence[bool],
) -> dict[str, NDArray]:
    """Return per-pixel annual medians and counts from (t, y, x) per-scene indices and valid masks.

    Median of per-scene indices over valid scenes (ADR 0013 D2 analogue), plus '<name>_swm'
    (SWM scenes only), n_obs, thin (0 none, 1 for 1-2, 2 for >= 3 observations), year_day_median
    (day of the season-year, 0 = none), per-season counts n_FIM..n_NEM, per-platform n_L5..n_L9,
    n_slcoff (L7 observations after the scan-line corrector failure) and n_obs_swm.
    """
    nt = valid.shape[0]
    if not (len(year_days) == len(seasons) == len(platforms) == len(slc_off) == nt):
        raise ValueError("Per-scene attributes must have one entry per scene.")
    unknown = sorted(set(platforms) - set(LS_PLATFORM_COL))
    if unknown:
        raise ValueError(f"Unsupported platforms {unknown}.")
    seas, plat = np.asarray(seasons), np.asarray(platforms)
    swm = (seas == SWM_ONLY)[:, None, None]
    out: dict[str, NDArray] = {}
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)  # all-NaN slices -> NaN, by design
        for name, a in indices.items():
            v = np.where(valid, a, np.nan)
            out[name] = np.nanmedian(v, axis=0).astype(np.float32)
            out[f"{name}_swm"] = np.nanmedian(np.where(swm, v, np.nan), axis=0).astype(np.float32)
        yd = np.where(valid, np.asarray(year_days, np.float32)[:, None, None], np.nan)
        med = np.nanmedian(yd, axis=0)
    n_obs = valid.sum(axis=0)
    out["n_obs"] = n_obs.astype(np.uint16)
    out["thin"] = np.where(n_obs == 0, 0, np.where(n_obs <= THIN_MAX_OBS, 1, 2)).astype(np.uint8)
    out["year_day_median"] = np.rint(np.nan_to_num(med, nan=0.0)).astype(np.uint16)
    for s in SEASONS:
        out[f"n_{s}"] = (valid & (seas == s)[:, None, None]).sum(axis=0).astype(np.uint16)
    for p, col in LS_PLATFORM_COL.items():
        out[col] = (valid & (plat == p)[:, None, None]).sum(axis=0).astype(np.uint16)
    slc = np.asarray(slc_off, dtype=bool)[:, None, None]
    out["n_slcoff"] = (valid & slc).sum(axis=0).astype(np.uint16)
    out["n_obs_swm"] = (valid & swm).sum(axis=0).astype(np.uint16)
    return out


def _ls_paths(out_dir: Path, sy: int | str, methods: Sequence[str]) -> dict[str, Path]:
    stem = f"ls_{sy}"
    paths = {f"indices_{m}": out_dir / f"{stem}_indices_{m}.tif" for m in methods}
    paths.update(
        obs=out_dir / f"{stem}_obs.tif",
        shadow=out_dir / f"{stem}_shadow.tif",
        scenes=out_dir / "scenes" / f"{stem}.npz",
        meta=out_dir / "meta" / f"{stem}.json",
    )
    return paths


def landsat_params(
    items: Sequence[pystac.Item],
    methods: Sequence[str],
    table: Mapping[str, tuple[float, float]] | None,
    geobox: GeoBox,
    aoi_sha: str,
    dem_sha: str,
    buf_cells: int,
) -> dict[str, object]:
    """Return the parameter dict that identifies one Landsat annual run (for resuming)."""
    t = geobox.transform
    return {
        "schema": LS_SCHEMA_VERSION,
        "items_sha256": items_hash(items),
        "methods": list(methods),
        "table": {k: list(v) for k, v in table.items()} if table else None,
        "thin_max_obs": THIN_MAX_OBS,
        "shape": [int(v) for v in geobox.shape],
        "transform": [float(t.a), float(t.b), float(t.c), float(t.d), float(t.e), float(t.f)],
        "aoi_sha256": aoi_sha,
        "dem_sha256": dem_sha,
        "buf_cells": buf_cells,
    }


def landsat_is_done(
    out_dir: Path, sy: int | str, methods: Sequence[str], params: Mapping[str, object]
) -> bool:
    """Return True if all outputs of a Landsat year exist and carry the same parameters."""
    paths = _ls_paths(out_dir, sy, methods)
    if not all(p.exists() for p in paths.values()):
        return False
    try:
        meta = json.loads(paths["meta"].read_text())
    except (OSError, ValueError):
        return False
    return meta.get("params") == json.loads(json.dumps(params))


def unpack_landsat_archive(path: str | Path, methods: Sequence[str] | None = None) -> dict:
    """Load an annual per-scene archive: bool 'valid' (t, y, x), per-scene attributes, indices."""
    z = np.load(path, allow_pickle=False)
    shape = tuple(int(v) for v in z["shape"])
    out: dict[str, object] = {
        "valid": np.unpackbits(z["packed"], axis=-1, count=shape[-1]).astype(bool),
        "acq_ids": [str(a) for a in z["acq_ids"]],
        "platform": [str(a) for a in z["platform"]],
        "season": [str(a) for a in z["season"]],
        "date_local": [str(a) for a in z["date_local"]],
        "year_day": z["year_day"].astype(int),
        "slc_off": z["slc_off"].astype(bool),
        "az": z["sun_azimuth_deg"].astype(np.float64),
        "elev": z["sun_elevation_deg"].astype(np.float64),
    }
    pref = "idx_"
    idx: dict[str, dict[str, NDArray[np.float32]]] = {}
    for k in z.files:
        if k.startswith(pref):
            m, name = k[len(pref) :].rsplit("_", 1)
            if methods is None or m in methods:
                idx.setdefault(m, {})[name] = z[k]
    out["indices"] = idx
    return out


def summarise_landsat(
    sy: int | str,
    comp: Mapping[str, NDArray],
    inside: NDArray[np.bool_],
    scenes: Sequence[Mapping[str, object]],
    methods: Sequence[str],
) -> dict[str, object]:
    """Return one summary row for a year: counts of scenes/observations and index statistics."""
    n = comp["n_obs"][inside].astype(np.int64)
    row: dict[str, object] = {
        "season_year": sy,
        "n_scenes": len(scenes),
        "n_scenes_with_clear": sum(1 for s in scenes if float(s["clear_fraction"]) > 0),  # type: ignore[arg-type]
        "n_obs_median": float(np.median(n)),
        "n_obs_p10": float(np.percentile(n, 10)),
        "n_obs_max": int(n.max()),
        "share_zero_obs": float((n == 0).mean()),
        "share_thin_1_2": float(((n >= 1) & (n <= THIN_MAX_OBS)).mean()),
        "share_le2_obs": float((n <= THIN_MAX_OBS).mean()),
        "share_ge3_obs": float((n >= 3).mean()),
        "thin_season_year": bool(np.median(n) <= THIN_MAX_OBS),
        "slc_off_only": bool(
            len(scenes) > 0 and all(s["platform"] == "landsat-7" and s["slc_off"] for s in scenes)  # type: ignore[index]
        ),
    }
    for col in ("n_FIM", "n_SWM", "n_SIM", "n_NEM", *LS_PLATFORM_COL.values(), "n_slcoff"):
        row[f"{col}_mean"] = float(comp[col][inside].mean())
        row[f"{col}_zero_share"] = float((comp[col][inside] == 0).mean())
    row["n_obs_swm_zero_share"] = float((comp["n_obs_swm"][inside] == 0).mean())
    row["year_day_median_aoi"] = float(
        np.median(comp["year_day_median"][inside][n > 0]) if (n > 0).any() else np.nan
    )
    for m in methods:
        for name in LS_INDEX_NAMES:
            for suffix in ("", "_swm"):
                v = comp[f"{m}:{name}{suffix}"][inside]
                f = v[np.isfinite(v)]
                key = f"{m}:{name}{suffix}"
                row[f"{key}_finite_share"] = float(f.size / v.size)
                if not suffix:
                    row[f"{key}_out_of_range_share"] = out_of_range_share(v)
                if f.size:
                    q = np.percentile(f, [1, 50, 99])
                    row[f"{key}_p01"], row[f"{key}_p50"], row[f"{key}_p99"] = (float(x) for x in q)
    return row


def annual_landsat(
    items: Sequence[pystac.Item],
    aoi: gpd.GeoDataFrame,
    sy: int,
    out_dir: str | Path,
    geobox: GeoBox,
    dem_ctx: Mapping[str, object],
    methods: Sequence[str] = ("none",),
    table: Mapping[str, tuple[float, float]] | None = None,
    workers: int = 4,
    force: bool = False,
) -> Path:
    """Write the annual Landsat COGs, shadow layers, per-scene archive and metadata of one year.

    `items` are the T1 items of the whole record (this function selects season-year `sy`);
    `dem_ctx` holds 'dem_buf' (m), 'buf_cells' and 'z_min' (see landsat_run.dem_context).
    Resumable via the parameter dict. Returns the observation-count COG path.
    """
    import resource
    import time
    from concurrent.futures import ThreadPoolExecutor

    from highland import terrain as T
    from highland.inventory import aoi_hash

    t_start = time.time()
    out = Path(out_dir)
    groups = landsat_year_groups(items, sy)
    if not groups:
        raise ValueError(f"No Landsat acquisitions in season-year {sy}.")
    sel = [i for g in groups.values() for i in g]
    dem_buf = np.asarray(dem_ctx["dem_buf"])
    buf_cells = int(dem_ctx["buf_cells"])  # type: ignore[call-overload]
    dem_sha = hashlib.sha256(np.ascontiguousarray(dem_buf, np.float32).tobytes()).hexdigest()
    params = landsat_params(sel, methods, table, geobox, aoi_hash(aoi), dem_sha, buf_cells)
    paths = _ls_paths(out, sy, methods)
    if not force and landsat_is_done(out, sy, methods, params):
        log.info("Landsat %s: up to date, skipped", sy)
        return paths["obs"]

    inside = aoi_inside_mask(aoi, geobox)
    keys = list(groups)
    with ThreadPoolExecutor(max_workers=workers) as ex:
        res = list(ex.map(lambda k: landsat_scene(groups[k], geobox, inside, methods, table), keys))
    valid = np.stack([r["valid"] for r in res])  # type: ignore[misc]
    c = aoi.to_crs("EPSG:4326").geometry.iloc[0].centroid
    scenes: list[dict[str, object]] = []
    for k, r in zip(keys, res, strict=True):
        its = groups[k]
        row = _meta_row("landsat", k, its)
        sun = choose_sun_angles(its, c.x, c.y)
        d = str(row["date_local"])
        scenes.append(
            {
                "acq_id": k,
                "season_year": sy,
                "item_ids": ";".join(i.id for i in its),
                "platform": row["platform"],
                "tier": row["collection_category"],
                "date_local": d,
                "season": season_of_month(int(d[5:7])),
                "year_day": year_day(d),
                "slc_off": bool(row["slc_off"]),
                "eo_cloud_cover": row["eo_cloud_cover_mean"],
                "sun_azimuth_deg": sun["az"],
                "sun_elevation_deg": sun["elev"],
                "sun_source": sun["source"],
                "sun_slope_equiv_deg": sun["slope_equiv_deg"],
                **{
                    f"sun_{k}": sun[k]
                    for k in ("stac_az", "stac_elev", "calc_az", "calc_elev", "d_az", "d_elev")
                },
                **r["diag"],  # type: ignore[arg-type]
            }
        )
    attrs = {
        "year_days": [s["year_day"] for s in scenes],
        "seasons": [s["season"] for s in scenes],
        "platforms": [s["platform"] for s in scenes],
        "slc_off": [s["slc_off"] for s in scenes],
    }
    comp: dict[str, NDArray] = {}
    for m in methods:
        stack = {n: np.stack([r["indices"][m][n] for r in res]) for n in LS_INDEX_NAMES}  # type: ignore[index]
        part = annual_median(stack, valid, **attrs)
        for k, v in part.items():
            if k in LS_OBS_BANDS:
                comp[k] = v
            else:
                comp[f"{m}:{k}"] = v
    shadow, shadow_stats = T.stack_shadow(
        valid,
        [s["sun_azimuth_deg"] for s in scenes],  # type: ignore[misc]
        [s["sun_elevation_deg"] for s in scenes],  # type: ignore[misc]
        dem_buf,
        buf_cells,
        inside,
        res=30.0,
    )
    for s, st in zip(scenes, shadow_stats, strict=True):
        s.update({f"shadow_{k}": v for k, v in st.items()})

    tags = {
        "season_year": str(sy),
        "season_year_definition": "Dec(y-1)-Nov(y), local dates (ADR 0011)",
        "n_scenes": str(len(scenes)),
        "items_sha256": str(params["items_sha256"]),
        "reflectance": "DN*2.75e-5-0.2 once, float32; fill DN 0 -> NaN; no clipping",
        "indices": "median of per-scene indices; QA_PIXEL clear + QA_RADSAT ok; no land-cover mask",
        "year_day": "day of the season-year, 1 = 1 December of the previous year",
    }
    t_, crs = geobox.transform, str(geobox.crs)

    def fmasked(a: NDArray) -> NDArray[np.float32]:
        b = np.asarray(a, np.float32).copy()
        b[~inside] = np.nan
        return b

    sw = tuple(f"{n}_swm" for n in LS_INDEX_NAMES)
    for m in methods:
        names = (*LS_INDEX_NAMES, *sw)
        write_cog(
            np.stack([fmasked(comp[f"{m}:{n}"]) for n in names]),
            paths[f"indices_{m}"],
            t_,
            crs,
            np.nan,
            names,
            {**tags, "harmonisation": m},
        )
    obs = np.stack([comp[n].astype(np.uint16) for n in LS_OBS_BANDS])
    obs[:, ~inside] = OBS_NODATA
    write_cog(obs, paths["obs"], t_, crs, OBS_NODATA, LS_OBS_BANDS, tags)
    write_cog(
        shadow,
        paths["shadow"],
        t_,
        crs,
        np.nan,
        T.SHADOW_BANDS,
        {**tags, "terrain_flag": "per-scene self+cast shadow on the Landsat grid (ADR 0022)"},
    )
    paths["scenes"].parent.mkdir(parents=True, exist_ok=True)
    arrays = {
        f"idx_{m}_{n}": np.stack([r["indices"][m][n] for r in res]).astype(np.float32)  # type: ignore[index]
        for m in methods
        for n in LS_INDEX_NAMES
    }
    np.savez_compressed(
        paths["scenes"],
        packed=np.packbits(valid, axis=-1),
        shape=np.array(valid.shape),
        acq_ids=np.array(keys),
        platform=np.array(attrs["platforms"]),
        season=np.array(attrs["seasons"]),
        date_local=np.array([s["date_local"] for s in scenes]),
        year_day=np.array(attrs["year_days"], dtype=np.int32),
        slc_off=np.array(attrs["slc_off"], dtype=bool),
        sun_azimuth_deg=np.array([s["sun_azimuth_deg"] for s in scenes], dtype=np.float32),
        sun_elevation_deg=np.array([s["sun_elevation_deg"] for s in scenes], dtype=np.float32),
        **arrays,
    )
    summary = summarise_landsat(sy, comp, inside, scenes, methods)
    n_in = int(inside.sum())
    flagged = T.shadow_flag(shadow[0]) & inside
    summary["share_shadow_flag_ge_half"] = float(flagged.sum() / n_in)
    summary["cos_i_mean_p01"] = float(np.nanpercentile(shadow[2][inside], 1))
    summary["cos_i_mean_p50"] = float(np.nanpercentile(shadow[2][inside], 50))
    paths["meta"].parent.mkdir(parents=True, exist_ok=True)
    paths["meta"].write_text(
        json.dumps(
            {
                "params": params,
                "summary": summary,
                "scenes": scenes,
                "timing": {
                    "seconds": round(time.time() - t_start, 1),
                    "maxrss_mb": round(
                        resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1
                    ),
                },
            },
            default=_plain,
            indent=1,
        )
    )
    return paths["obs"]


def baseline_composite(
    archives: Sequence[str | Path],
    out_dir: str | Path,
    geobox: GeoBox,
    inside: NDArray[np.bool_],
    dem_ctx: Mapping[str, object],
    method: str,
    cutoff: str = BASELINE_CUTOFF,
) -> dict[str, object]:
    """Write the start-of-period baseline composite (D7a) from per-scene archives; return a summary.

    Uses every valid observation dated before `cutoff` (YYYY-MM-DD, local; default the Landsat 7
    SLC failure) from the given annual archives: NBR, NDMI, NDVI medians, n_obs, thin, platform
    and season counts, and the ADR 0022 shadow layers computed from the stored sun angles.
    """
    from highland import terrain as T

    parts = [unpack_landsat_archive(a, [method]) for a in archives]
    picks = [
        (p, [i for i, d in enumerate(p["date_local"]) if d < cutoff])  # type: ignore[attr-defined]
        for p in parts
    ]
    if not any(ks for _, ks in picks):
        raise ValueError(f"No scenes before {cutoff} in the archives.")

    def sel(key: str) -> list:
        return [p[key][i] for p, ks in picks for i in ks]

    valid = np.stack(sel("valid"))
    idx = {
        n: np.stack([p["indices"][method][n][i] for p, ks in picks for i in ks])  # type: ignore[index]
        for n in LS_INDEX_NAMES
    }
    comp = annual_median(
        idx, valid, sel("year_day"), sel("season"), sel("platform"), sel("slc_off")
    )
    az, el = sel("az"), sel("elev")
    shadow, stats = T.stack_shadow(
        valid,
        az,
        el,
        np.asarray(dem_ctx["dem_buf"]),
        int(dem_ctx["buf_cells"]),
        inside,
        30.0,  # type: ignore[call-overload]
    )
    out = Path(out_dir)
    t_, crs = geobox.transform, str(geobox.crs)
    names = (*LS_INDEX_NAMES, *(f"{n}_swm" for n in LS_INDEX_NAMES))
    arr = np.stack([np.where(inside, comp[n], np.nan) for n in names]).astype(np.float32)
    tif = write_cog(
        arr, out / f"baseline_preslcoff_{method}.tif", t_, crs, np.nan, names,
        {"cutoff": cutoff, "harmonisation": method, "role": "ADR 0018 early-period baseline"},
    )  # fmt: skip
    obs = np.stack([comp[n].astype(np.uint16) for n in LS_OBS_BANDS])
    obs[:, ~inside] = OBS_NODATA
    write_cog(obs, out / f"baseline_preslcoff_{method}_obs.tif", t_, crs, OBS_NODATA, LS_OBS_BANDS)
    write_cog(
        shadow, out / f"baseline_preslcoff_{method}_shadow.tif", t_, crs, np.nan, T.SHADOW_BANDS
    )
    n = comp["n_obs"][inside].astype(np.int64)
    return {
        "path": str(tif),
        "cutoff": cutoff,
        "method": method,
        "n_scenes": int(valid.shape[0]),
        "acq_ids": sel("acq_ids"),
        "n_obs_median": float(np.median(n)),
        "n_obs_p10": float(np.percentile(n, 10)),
        "share_zero_obs": float((n == 0).mean()),
        "share_le2_obs": float((n <= THIN_MAX_OBS).mean()),
        "share_ge3_obs": float((n >= 3).mean()),
        "n_L5_mean": float(comp["n_L5"][inside].mean()),
        "n_L7_mean": float(comp["n_L7"][inside].mean()),
        "shadow_valid_shadowed_share_max": max(
            (s["valid_shadowed_share"] or 0.0)
            for s in stats  # type: ignore[type-var]
        ),
        "nbr_aoi_median": float(np.nanmedian(comp["nbr"][inside])),
    }


def paired_sensor_difference(
    index: NDArray[np.floating],
    valid: NDArray[np.bool_],
    platforms: Sequence[str],
    a: str,
    b: str,
    inside: NDArray[np.bool_],
) -> dict[str, float]:
    """Return the median paired difference (b - a, unitless) of per-pixel sensor medians.

    `index` and `valid` are (t, y, x); the medians of platform a and platform b scenes are taken
    per pixel and compared only where both have at least one valid observation inside the AOI.
    Returns n_pixels, median, p25, p75 of the difference and the median counts per sensor.
    """
    plat = np.asarray(platforms)
    ma, mb = (plat == a)[:, None, None] & valid, (plat == b)[:, None, None] & valid
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        med_a = np.nanmedian(np.where(ma, index, np.nan), axis=0)
        med_b = np.nanmedian(np.where(mb, index, np.nan), axis=0)
    both = inside & (ma.sum(0) > 0) & (mb.sum(0) > 0)
    out: dict[str, float] = {"n_pixels": int(both.sum())}
    if not both.any():
        return {**out, "median": float("nan"), "p25": float("nan"), "p75": float("nan")}
    d = (med_b - med_a)[both]
    q = np.percentile(d, [25, 50, 75])
    out.update({"median": float(q[1]), "p25": float(q[0]), "p75": float(q[2])})
    out["n_a_median"] = float(np.median(ma.sum(0)[both]))
    out["n_b_median"] = float(np.median(mb.sum(0)[both]))
    return out


def near_date_difference(
    index_a: NDArray[np.floating],
    valid_a: NDArray[np.bool_],
    index_b: NDArray[np.floating],
    valid_b: NDArray[np.bool_],
    inside: NDArray[np.bool_],
) -> NDArray[np.float32]:
    """Return b - a (unitless) of two single-scene indices at pixels valid in both, inside the AOI.

    The two scenes are meant to be near-coincident (see landsat_run.near_date_diagnostic), so the
    difference is not confounded by season; it still mixes sensor, processor and date effects.
    """
    both = valid_a & valid_b & inside
    return (np.asarray(index_b)[both] - np.asarray(index_a)[both]).astype(np.float32)


def summarise_differences(d: NDArray[np.floating]) -> dict[str, float]:
    """Return n, median, p25 and p75 of a 1-D difference array (NaN statistics when empty)."""
    if d.size == 0:
        return {"n_pixels": 0, "median": float("nan"), "p25": float("nan"), "p75": float("nan")}
    q = np.percentile(d, [25, 50, 75])
    return {"n_pixels": int(d.size), "median": float(q[1]), "p25": float(q[0]), "p75": float(q[2])}


def weighting_summary(
    diffs: Sequence[NDArray[np.floating]],
    pixel_ids: Sequence[NDArray[np.integer]],
    scene_keys: Sequence[str],
) -> dict[str, object]:
    """Return how the choice of weighting changes the summary of several pair-difference sets.

    `diffs[k]` are the differences (unitless) of pair k at flat pixel indices `pixel_ids[k]`, and
    `scene_keys[k]` names the older scene of the pair. Reports the pooled median (every pixel of
    every pair), the median and the mean of the per-pair medians (pairs with pixels only), the
    unique pixel count, how many pixels are counted more than once (and the maximum multiplicity),
    and the share of pooled pixels contributed by the most frequent older scene. It does not
    choose a weighting.
    """
    keep = [k for k in range(len(diffs)) if len(diffs[k]) > 0]
    if not keep:
        return {"n_pairs_with_pixels": 0}
    d = np.concatenate([diffs[k] for k in keep])
    ids = np.concatenate([pixel_ids[k] for k in keep])
    meds = np.array([np.median(diffs[k]) for k in keep])
    _, counts = np.unique(ids, return_counts=True)
    by_scene: dict[str, int] = {}
    for k in keep:
        by_scene[scene_keys[k]] = by_scene.get(scene_keys[k], 0) + len(diffs[k])
    top = max(by_scene, key=lambda s: by_scene[s])
    return {
        "n_pairs_with_pixels": len(keep),
        "pooled_pixels": int(d.size),
        "unique_pixels": int(counts.size),
        "multi_counted_pixels": int((counts > 1).sum()),
        "max_multiplicity": int(counts.max()),
        "pooled_median": float(np.median(d)),
        "median_of_pair_medians": float(np.median(meds)),
        "mean_of_pair_medians": float(np.mean(meds)),
        "pair_median_min": float(meds.min()),
        "pair_median_max": float(meds.max()),
        "top_older_scene": top,
        "top_older_scene_share": float(by_scene[top] / d.size),
    }
