"""STAC catalog search, signing and lazy loading (Planetary Computer, AWS Earth Search)."""

from __future__ import annotations

import dataclasses
import logging
import math
from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import geopandas as gpd
import pandas as pd
import pystac
import pystac_client
import xarray as xr
from affine import Affine
from odc.geo.geobox import GeoBox
from shapely.geometry import shape

from highland.aoi import WORK_CRS

log = logging.getLogger(__name__)

PC_STAC_URL = "https://planetarycomputer.microsoft.com/api/stac/v1"
S2_COLLECTION = "sentinel-2-l2a"
LANDSAT_COLLECTION = "landsat-c2-l2"
LOCAL_TZ = ZoneInfo("Asia/Colombo")  # Sri Lanka local time, for the solar day of an overpass

# Native grid asset per sensor: SCL (20 m) and QA_PIXEL (30 m).
GRID_ASSET = {"s2": "SCL", "landsat": "qa_pixel"}
NATIVE_RESOLUTION_M = {"s2": 20.0, "landsat": 30.0}

# Internal band name -> Planetary Computer asset key (Earth Search mapping is not needed in M1.2).
S2_BANDS: dict[str, str] = {
    "blue": "B02",
    "green": "B03",
    "red": "B04",
    "nir": "B08",
    "nir08": "B8A",
    "swir16": "B11",
    "swir22": "B12",
}
S2_NATIVE_10M = frozenset({"B02", "B03", "B04", "B08"})  # all others (B8A, B11, B12, SCL) are 20 m
S2_SCL_ASSET = "SCL"


def open_client(url: str = PC_STAC_URL) -> pystac_client.Client:
    """Open the Planetary Computer STAC API (no signing; sign assets just before reading)."""
    return pystac_client.Client.open(url)


def search_items(
    collection: str,
    aoi: gpd.GeoDataFrame,
    start: str,
    end: str,
    client: pystac_client.Client | None = None,
) -> list[pystac.Item]:
    """Return all unsigned items intersecting the AOI between two ISO dates (UTC)."""
    client = client or open_client()
    geom = aoi.to_crs("EPSG:4326").geometry.iloc[0]
    search = client.search(
        collections=[collection],
        intersects=geom.__geo_interface__,
        datetime=f"{start}/{end}",
        limit=500,
    )
    items = list(search.items())
    log.info("%s %s..%s: %d items", collection, start, end, len(items))
    return items


def save_items(items: Sequence[pystac.Item], path: str | Path) -> Path:
    """Cache items as an ItemCollection JSON file so reruns skip the search; return the path."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    pystac.ItemCollection(list(items)).save_object(str(p))
    return p


def load_items(path: str | Path) -> list[pystac.Item]:
    """Load items cached by save_items."""
    return list(pystac.ItemCollection.from_file(str(path)))


def parse_baseline(s: str) -> tuple[int, int]:
    """Parse a Sentinel-2 processing baseline such as '05.10' to (5, 10); never as a float."""
    parts = str(s).strip().split(".")
    if len(parts) != 2 or not all(p.isdigit() for p in parts):
        raise ValueError(f"Cannot parse processing baseline {s!r}; expected 'NN.NN'.")
    return int(parts[0]), int(parts[1])


def s2_processing_time(item: pystac.Item) -> str:
    """Return the processing time (YYYYMMDDTHHMMSS, UTC) from the last field of a S2 item id."""
    last = item.id.split("_")[-1]
    if len(last) != 15 or last[8] != "T":
        gen = item.properties.get("s2:generation_time")
        if gen:  # fall back to the STAC property when the id suffix cannot be parsed
            return datetime.fromisoformat(str(gen).replace("Z", "+00:00")).strftime("%Y%m%dT%H%M%S")
        raise ValueError(f"Item id {item.id!r} does not end in a YYYYMMDDTHHMMSS processing time.")
    return last


def _dt_key(item: pystac.Item) -> str:
    if item.datetime is None:
        raise ValueError(f"Item {item.id} has no datetime.")
    return item.datetime.astimezone(UTC).isoformat()


def dedupe_s2(items: Sequence[pystac.Item]) -> tuple[list[pystac.Item], pd.DataFrame]:
    """Drop reprocessed S2 duplicates per (datetime, MGRS tile); return kept, dropped table."""
    groups: dict[tuple[str, str], list[pystac.Item]] = defaultdict(list)
    for it in items:
        groups[(_dt_key(it), str(it.properties["s2:mgrs_tile"]))].append(it)

    def rank(it: pystac.Item) -> tuple[tuple[int, int], str]:
        return parse_baseline(it.properties["s2:processing_baseline"]), s2_processing_time(it)

    kept: list[pystac.Item] = []
    dropped: list[dict[str, object]] = []
    for (dt, tile), members in groups.items():
        members = sorted(members, key=rank, reverse=True)
        best = members[0]
        kept.append(best)
        for other in members[1:]:
            same_bl = rank(other)[0] == rank(best)[0]
            dropped.append(
                {
                    "dropped_id": other.id,
                    "kept_id": best.id,
                    "datetime": dt,
                    "mgrs_tile": tile,
                    "dropped_baseline": other.properties["s2:processing_baseline"],
                    "kept_baseline": best.properties["s2:processing_baseline"],
                    "reason": "older_processing_time" if same_bl else "lower_baseline",
                }
            )
    kept.sort(key=lambda i: (_dt_key(i), str(i.properties["s2:mgrs_tile"])))

    # Same tile, orbit and platform on one day but different datetimes: logged, never merged.
    by_day: dict[tuple[object, ...], set[str]] = defaultdict(set)
    for it in kept:
        day = _dt_key(it)[:10]
        k = (
            day,
            it.properties["s2:mgrs_tile"],
            it.properties.get("sat:relative_orbit"),
            it.properties.get("platform"),
        )
        by_day[k].add(_dt_key(it))
    near = [k for k, v in by_day.items() if len(v) > 1]
    if near:
        log.warning(
            "%d same-day S2 tile/orbit/platform groups with differing datetimes: %s",
            len(near),
            near[:5],
        )

    cols = [
        "dropped_id",
        "kept_id",
        "datetime",
        "mgrs_tile",
        "dropped_baseline",
        "kept_baseline",
        "reason",
    ]
    return kept, pd.DataFrame(dropped, columns=cols)


def item_table(items: Sequence[pystac.Item], aoi: gpd.GeoDataFrame | None = None) -> pd.DataFrame:
    """Return one row per item: platform, tile/row, baseline (S2), tier (Landsat), AOI cover 0-1."""
    aoi_geom = aoi.to_crs(WORK_CRS).geometry.iloc[0] if aoi is not None else None
    rows = []
    for it in items:
        p = it.properties
        cover = float("nan")
        if aoi_geom is not None and it.geometry:
            g = gpd.GeoSeries([shape(it.geometry)], crs="EPSG:4326").to_crs(WORK_CRS).iloc[0]
            cover = float(g.intersection(aoi_geom).area / aoi_geom.area)
        rows.append(
            {
                "id": it.id,
                "platform": str(p.get("platform")).lower(),
                "datetime": it.datetime,
                "tile": p.get("s2:mgrs_tile")
                or f"{p.get('landsat:wrs_path')}/{p.get('landsat:wrs_row')}",
                "baseline": p.get("s2:processing_baseline"),
                "collection_category": p.get("landsat:collection_category"),
                "aoi_cover_frac": cover,
            }
        )
    return pd.DataFrame(
        rows,
        columns=[
            "id",
            "platform",
            "datetime",
            "tile",
            "baseline",
            "collection_category",
            "aoi_cover_frac",
        ],
    )


def local_date(dt: datetime) -> str:
    """Return the Sri Lanka local calendar date (YYYY-MM-DD) of a timezone-aware datetime."""
    return dt.astimezone(LOCAL_TZ).date().isoformat()


def acquisition_groups(items: Sequence[pystac.Item], sensor: str) -> dict[str, list[pystac.Item]]:
    """Group items of one pass by (platform, local solar day); key '<platform>_<YYYY-MM-DD>'."""
    if sensor not in GRID_ASSET:
        raise ValueError(f"sensor must be 's2' or 'landsat', got {sensor!r}")
    groups: dict[str, list[pystac.Item]] = defaultdict(list)
    for it in items:
        if it.datetime is None:
            raise ValueError(f"Item {it.id} has no datetime.")
        platform = str(it.properties["platform"]).lower()
        groups[f"{platform}_{local_date(it.datetime)}"].append(it)
    return dict(sorted(groups.items(), key=lambda kv: kv[0].split("_", 1)[1]))


def native_grid(item: pystac.Item, asset: str) -> tuple[str, Affine]:
    """Return (CRS string, affine transform) of an item's asset grid from STAC metadata."""
    a = item.assets[asset].extra_fields
    props = item.properties
    tr = a.get("proj:transform") or props.get("proj:transform")
    code = a.get("proj:code") or props.get("proj:code")
    if code is None:
        epsg = a.get("proj:epsg") or props.get("proj:epsg")
        code = f"EPSG:{epsg}" if epsg else None
    if tr is None or code is None:
        raise ValueError(f"Item {item.id} asset {asset} lacks proj:transform or proj:code/epsg.")
    return str(code), Affine(*tr[:6])


def aoi_geobox(
    aoi: gpd.GeoDataFrame,
    items: Sequence[pystac.Item],
    sensor: str,
    asset: str | None = None,
    resolution: float | None = None,
) -> GeoBox:
    """Return the EPSG:32644 GeoBox of the AOI bbox snapped outward to an asset grid (m).

    Defaults to the sensor's native grid asset (S2 SCL 20 m, Landsat QA_PIXEL 30 m); pass
    asset="B02", resolution=10.0 for the 10 m Sentinel-2 grid.
    """
    if not items:
        raise ValueError("No items to take a native grid from.")
    asset = asset or GRID_ASSET[sensor]
    res = resolution or NATIVE_RESOLUTION_M[sensor]
    grids = [native_grid(i, asset) for i in items]
    crs0, t0 = grids[0]
    for it, (_, t) in zip(items, grids, strict=True):
        if abs(t.a) != res or abs(t.e) != res:
            raise ValueError(
                f"{sensor}: item {it.id} {asset} grid is {abs(t.a)} x {abs(t.e)} m, "
                f"expected {res} m; refusing to resample silently."
            )
    if crs0 != WORK_CRS:
        log.warning("First item CRS is %s, not %s; reads will resample (nearest).", crs0, WORK_CRS)
    offsets = {(round(t.c % res, 6), round(t.f % res, 6)) for _, t in grids}
    if len(offsets) > 1 or any(c != crs0 for c, _ in grids):
        log.warning(
            "Items differ in CRS or grid origin (%s); odc-stac will resample with nearest.", offsets
        )
    x0, y0 = t0.c, t0.f
    minx, miny, maxx, maxy = aoi.to_crs(WORK_CRS).total_bounds
    left = x0 + math.floor((minx - x0) / res) * res
    right = x0 + math.ceil((maxx - x0) / res) * res
    bottom = y0 + math.floor((miny - y0) / res) * res
    top = y0 + math.ceil((maxy - y0) / res) * res
    nx = round((right - left) / res)
    ny = round((top - bottom) / res)
    return GeoBox((ny, nx), Affine(res, 0.0, left, 0.0, -res, top), WORK_CRS)


def s2_10m_geobox(
    aoi: gpd.GeoDataFrame, start: str, end: str, client: pystac_client.Client | None = None
) -> GeoBox:
    """Return the M1.2 10 m EPSG:32644 GeoBox (ADR 0015 grid) from one short S2 search (dates)."""
    items, _ = dedupe_s2(search_items(S2_COLLECTION, aoi, start, end, client))
    if not items:
        raise RuntimeError(f"No Sentinel-2 items between {start} and {end} to take the grid from.")
    return aoi_geobox(aoi, items[:1], "s2", asset="B02", resolution=10.0)


class _SrcNodataZeroReader:
    """Wrap an odc reader so every source is read with source nodata 0 (S2 DN 0 / SCL 0)."""

    def __init__(self, inner: object) -> None:
        self._inner = inner

    def read(self, cfg, dst_geobox, **kw):  # type: ignore[no-untyped-def]
        """Read with src_nodata_override = 0, whatever the file declares (or omits)."""
        return self._inner.read(dataclasses.replace(cfg, src_nodata_override=0), dst_geobox, **kw)  # type: ignore[attr-defined]


def _s2_reader_driver():  # type: ignore[no-untyped-def]
    """Return an odc-stac rasterio driver that forces source nodata 0 for every asset.

    Uses the private odc.loader._rio.RioDriver and assumes odc calls only reader.read(cfg,
    dst_geobox, **kw); checked against the exact pin odc-loader==0.6.5 in environment.yml.
    Re-check on any upgrade (tests/test_stac.py covers the wrapper offline). _Driver is local,
    so it does not pickle: fine for the threaded dask scheduler, not for dask.distributed.
    """
    from odc.loader._rio import RioDriver

    class _Driver(RioDriver):
        def open(self, src, ctx):  # type: ignore[no-untyped-def]
            return _SrcNodataZeroReader(super().open(src, ctx))

    return _Driver()


def load_s2_acquisition(
    items: Sequence[pystac.Item], geobox: GeoBox, bands: Sequence[str] = tuple(S2_BANDS)
) -> xr.Dataset:
    """Lazily load one S2 acquisition as raw uint16 DN (bands, 10 m grid) plus uint8 'scl'.

    Variables are named by internal band name (S2_BANDS keys) and 'scl'; 20 m bands are resampled
    bilinearly, SCL and 10 m bands with nearest. No scale or offset is applied (see
    masking.s2_dn_to_reflectance). Dataset attr 'baseline' is the single processing baseline.
    """
    import odc.stac
    import planetary_computer

    unknown = [b for b in bands if b not in S2_BANDS]
    if unknown:
        raise ValueError(f"Unknown S2 bands {unknown}; expected some of {list(S2_BANDS)}.")
    baselines = {str(i.properties["s2:processing_baseline"]) for i in items}
    if len(baselines) != 1:
        raise ValueError(f"Items of one acquisition differ in processing baseline: {baselines}.")
    assets = [S2_BANDS[b] for b in bands]
    cfg = {
        "*": {
            "assets": {
                **{a: {"data_type": "uint16", "nodata": 0} for a in assets},
                S2_SCL_ASSET: {"data_type": "uint8", "nodata": 0},
            }
        }
    }
    resampling = {a: ("nearest" if a in S2_NATIVE_10M else "bilinear") for a in assets}
    resampling[S2_SCL_ASSET] = "nearest"  # class codes: never interpolate
    signed = [planetary_computer.sign(i) for i in items]  # sign just before reading (SAS expiry)
    ds = odc.stac.load(
        signed,
        bands=[*assets, S2_SCL_ASSET],
        geobox=geobox,
        groupby="solar_day",
        resampling=resampling,
        stac_cfg=cfg,
        chunks={"x": 512, "y": 512},
        fail_on_error=True,
        driver=_s2_reader_driver(),
    )
    if ds.sizes["time"] != 1:
        raise RuntimeError(f"Expected 1 time slice for one acquisition, got {ds.sizes['time']}.")
    ds = ds.rename({a: b for b, a in S2_BANDS.items() if a in assets} | {S2_SCL_ASSET: "scl"})
    ds.attrs["baseline"] = baselines.pop()
    return ds


LANDSAT_SR_BANDS = ("red", "nir08", "swir16", "swir22")  # same asset keys on every Landsat sensor
LANDSAT_QA_ASSETS = ("qa_pixel", "qa_radsat")
LANDSAT_TIERS_DEFAULT = ("T1",)  # D1 of docs/plans/M1.5.md: USGS time-series tier only


def filter_tier(
    items: Sequence[pystac.Item], tiers: Sequence[str] = LANDSAT_TIERS_DEFAULT
) -> tuple[list[pystac.Item], list[pystac.Item]]:
    """Split Landsat items by `landsat:collection_category`; return (kept, dropped) lists.

    An item without the property is dropped (never assumed T1).
    """
    keep = {t.upper() for t in tiers}
    kept, dropped = [], []
    for it in items:
        tier = str(it.properties.get("landsat:collection_category", "")).upper()
        (kept if tier in keep else dropped).append(it)
    return kept, dropped


def load_landsat_acquisition(
    items: Sequence[pystac.Item], geobox: GeoBox, bands: Sequence[str] = LANDSAT_SR_BANDS
) -> xr.Dataset:
    """Lazily load one Landsat acquisition as raw uint16 SR DN, 'qa_pixel' and 'qa_radsat' (30 m).

    Nearest resampling (an identity copy on the native grid). No scale or offset is applied:
    odc-stac 0.5.3 returns the raw DN even though raster:bands declares them (checked in the M1.5
    probe); see landsat.sr_dn_to_reflectance. Raises if any variable is not uint16 (scaling
    already applied elsewhere) or an item is not on EPSG:32644.
    """
    import odc.stac
    import planetary_computer

    unknown = [b for b in bands if b not in LANDSAT_SR_BANDS]
    if unknown:
        raise ValueError(f"Unknown Landsat bands {unknown}; expected some of {LANDSAT_SR_BANDS}.")
    for it in items:
        crs, _ = native_grid(it, GRID_ASSET["landsat"])
        if crs != WORK_CRS:
            raise ValueError(f"Item {it.id} is on {crs}, not {WORK_CRS}.")
    cfg = {
        "*": {
            "assets": {
                **{b: {"data_type": "uint16", "nodata": 0} for b in bands},
                "qa_pixel": {"data_type": "uint16", "nodata": 1},  # outside the scene = fill bit
                "qa_radsat": {"data_type": "uint16", "nodata": 0},
            }
        }
    }
    signed = [planetary_computer.sign(i) for i in items]  # sign just before reading (SAS expiry)
    ds = odc.stac.load(
        signed,
        bands=[*bands, *LANDSAT_QA_ASSETS],
        geobox=geobox,
        groupby="solar_day",
        resampling="nearest",
        stac_cfg=cfg,
        chunks={"x": 512, "y": 512},
        fail_on_error=True,
    )
    # Partly circular: the config above asks for uint16, so this only catches a silent change in
    # odc-stac's dtype handling. The real proof that no scale/offset is applied is the network
    # test tests/test_landsat_network.py (odc array == rasterio read).
    bad = {v: str(ds[v].dtype) for v in ds.data_vars if ds[v].dtype != "uint16"}
    if bad:
        raise RuntimeError(f"Expected raw uint16 DN from odc-stac, got {bad} (scaled already?).")
    if ds.sizes["time"] != 1:
        raise RuntimeError(f"Expected 1 time slice for one acquisition, got {ds.sizes['time']}.")
    return ds
