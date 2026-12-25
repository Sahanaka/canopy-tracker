"""GeoTIFF and GeoJSON export; load and validate QField field points (docs/field/form.md).

Field points are read from GeoJSON exports or from the QField GeoPackage's observation layers.
"""

from __future__ import annotations

import argparse
import logging
import math
import re
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NamedTuple

import geopandas as gpd
import numpy as np
import pandas as pd
import pyogrio
import shapely
from affine import Affine
from pyproj import CRS
from shapely.geometry import Point

from highland.aoi import AOI_CRS, SRI_LANKA_BBOX, default_aoi_path, load_aoi

log = logging.getLogger(__name__)

# Vocabulary of the QField form (codes are stored; labels live in the QGIS Value Map). See ADR 0008.
FIELD_CLASSES: tuple[str, ...] = (
    "pine",
    "turpentine",
    "eucalyptus",
    "native_broadleaf",
    "alstonia",
    "tea",
    "grassland",
    "settlement",
    "other",
    "unsure",
)
# Codes that collapse into the single Module B class "other" when M2.3 wants the coarse scheme.
OTHER_GROUP: frozenset[str] = frozenset({"tea", "grassland", "settlement", "other"})
OPENED_VALUES: tuple[str, ...] = ("yes", "no", "unsure")
OPENNESS_METHODS: tuple[str, ...] = ("visual", "glama", "not_measured")
# M1.9 additions (ADR 0037, amends ADR 0008 D3); all optional.
REMOVAL_TYPES: tuple[str, ...] = (
    "clearfell",
    "partial",
    "burnt",
    "landslide",
    "infrastructure",
    "other",
    "unknown",
)
REPLANTED_VALUES: tuple[str, ...] = ("yes", "no", "unsure")
YES_NO_VALUES: tuple[str, ...] = ("yes", "no")
M19_FIELDS: tuple[str, ...] = (
    "target_id",
    "removal_type",
    "replanted",
    "inside_outline",
    "opening_nearby",
    "observer_blind",
)
# Classes usable as reference labels; `unsure` is excluded from training/accuracy, counted apart.
REFERENCE_CLASSES: tuple[str, ...] = tuple(c for c in FIELD_CLASSES if c != "unsure")
REQUIRED_FIELDS: tuple[str, ...] = (
    "point_id",
    "observed_at",
    "observer",
    "class",
    "opened",
    "openness_method",
)
# canopy_open_pct must exist as a column but is required per row only unless openness_method is
# "not_measured" (then it must be empty).
OPENNESS_COLUMN = "canopy_open_pct"
PHOTO_FIELDS: tuple[str, ...] = ("photo_1", "photo_2", "photo_3")
PHOTO_EXTENSIONS: tuple[str, ...] = (".jpg", ".jpeg", ".png")
_KNOWN_FIELDS = frozenset(
    REQUIRED_FIELDS
    + PHOTO_FIELDS
    + M19_FIELDS
    + (
        "position_averaged_count",
        "canopy_open_pct",
        "secondary_class",
        "patch_id",
        "opened_years_ago",
        "gps_accuracy_m",
        "gps_time_utc",
        "position_source",
        "notes",
        "geometry",
    )
)
_FORM_HINT = "see docs/field/form.md"
# Observation layers of the QField GeoPackage (highland.field writes them); the second is private.
GPKG_LAYERS: tuple[str, ...] = ("observations", "observations_private")
PRIVATE_LAYER = "observations_private"
# Gate items of ADR 0037 that only the phone can show (docs/field/dry_run.md holds the same text).
GATE_PHONE_CHECKS: tuple[tuple[int, str], ...] = (
    (
        1,
        "Open every drop-down list, including visit_status in the layer targets, and compare "
        "its codes with the table in docs/field/dry_run.md.",
    ),
    (
        2,
        "Set opened = yes, leave removal_type empty and try to save: the form must refuse. Set "
        "target_id = U01, leave inside_outline empty and try to save: the form must refuse.",
    ),
)
# Form of `observed_at` (gate item 4): seconds and a numeric offset, e.g. 2026-05-01T10:15:00+05:30
_OBSERVED_AT_FORM = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[+-]\d{2}:\d{2}")
# Stored photo path (gate item 5): one file directly in photos/, extension .jpg in any case
_GATE_PHOTO_FORM = re.compile(r"photos/[^/\\]+\.(?i:jpg)")


class FieldDataError(ValueError):
    """Field files break the schema; `problems` lists every broken rule, one line each."""

    def __init__(self, problems: list[str]) -> None:
        self.problems = list(problems)
        shown = "\n".join(f"  - {p}" for p in self.problems)
        super().__init__(
            f"{len(self.problems)} problem(s) found in the field data ({_FORM_HINT}):\n{shown}"
        )


def default_field_dir() -> Path:
    """Return the absolute path of data/field/ in the repository (editable install)."""
    return default_aoi_path().parents[1] / "field"


def _is_null(v: Any) -> bool:
    if v is None:
        return True
    if isinstance(v, str):
        return not v.strip()
    try:
        return bool(pd.isna(v))
    except (TypeError, ValueError):
        return False


def _resolve_paths(paths: str | Path | Sequence[str | Path] | None) -> list[Path]:
    """Expand files/directories into a sorted list of GeoJSON files."""
    if paths is None:
        base = default_field_dir()
        found = sorted(base.glob("*.geojson")) + sorted((base / "private").glob("*.geojson"))
        if not found:
            raise FileNotFoundError(
                f"No field files found in {base} (or {base / 'private'}). Export your QField layer "
                f"as GeoJSON into data/field/ ({_FORM_HINT}), or pass the path explicitly."
            )
        return found
    items = [paths] if isinstance(paths, str | Path) else list(paths)
    out: list[Path] = []
    for item in items:
        p = Path(item)
        if p.is_dir():
            out.extend(sorted(p.glob("*.geojson")))
        elif p.exists():
            out.append(p)
        else:
            raise FileNotFoundError(f"Field file not found: {p}")
    return out


def _in_bbox(lon: float, lat: float) -> bool:
    w, s, e, n = SRI_LANKA_BBOX
    return bool(w <= lon <= e and s <= lat <= n)


def _photo_problem(value: str) -> str | None:
    """Return a rule text if a photo path is malformed, else None."""
    v = value.strip()
    if "\\" in v:
        return "use '/' as the folder separator, not '\\'"
    if v.startswith("/") or (len(v) > 1 and v[1] == ":"):
        return "must be a path relative to the project folder, not an absolute path"
    if ".." in v.split("/"):
        return "must not contain '..'"
    if not v.lower().endswith(PHOTO_EXTENSIONS):
        return f"must end with one of {', '.join(PHOTO_EXTENSIONS)}"
    return None


def _check_row(
    row: pd.Series,
    label: str,
    now: datetime,
    inside: Any,
    problems: list[str],
    photo_root: Path | None,
    check_position: bool = True,
) -> dict[str, Any] | None:
    """Validate one feature; append problems; return parsed values (None if unusable)."""
    n0 = len(problems)

    def bad(rule: str) -> None:
        problems.append(f"{label}: {rule}")

    for f in REQUIRED_FIELDS:
        if f in row.index and _is_null(row[f]):
            bad(f"required field '{f}' is empty")

    def text(f: str) -> str | None:
        v = row.get(f)
        return None if _is_null(v) else str(v).strip()

    geom = row.geometry
    pt: Point | None = None
    if geom is None or geom.is_empty:
        bad("geometry is empty; every field record needs a point")
    elif geom.geom_type != "Point":
        bad(f"geometry is {geom.geom_type}; expected a single Point")
    else:
        pt = shapely.force_2d(geom)
        lon, lat = pt.x, pt.y
        if not (-180 <= lon <= 180 and -90 <= lat <= 90):
            bad(f"coordinates ({lon:.6g}, {lat:.6g}) are not degrees (look projected)")
            pt = None
        elif inside is not None and not inside(pt):
            hint = " (lon/lat look swapped: GeoJSON order is longitude, then latitude)"
            swapped = inside(Point(lat, lon)) if -180 <= lat <= 180 and -90 <= lon <= 90 else False
            bad(
                f"point ({lon:.6f}, {lat:.6f}) is outside the AOI polygon"
                + (hint if swapped else "")
            )
            pt = None
        elif check_position and inside is None and not _in_bbox(lon, lat):
            hint = " (lon/lat look swapped: GeoJSON order is longitude, then latitude)"
            bad(
                f"point ({lon:.6f}, {lat:.6f}) is outside Sri Lanka's bounding box"
                + (hint if _in_bbox(lat, lon) else "")
            )
            pt = None

    vocab = {
        "class": FIELD_CLASSES,
        "secondary_class": FIELD_CLASSES,
        "opened": OPENED_VALUES,
        "openness_method": OPENNESS_METHODS,
        "removal_type": REMOVAL_TYPES,
        "replanted": REPLANTED_VALUES,
        "inside_outline": YES_NO_VALUES,
        "opening_nearby": YES_NO_VALUES,
        "observer_blind": YES_NO_VALUES,
    }
    clean: dict[str, Any] = {}
    for f in ("point_id", "observer", "patch_id", "target_id", "position_source", "notes"):
        clean[f] = text(f)
    for f, allowed in vocab.items():
        v = text(f)
        clean[f] = v
        if v is not None and v not in allowed:
            bad(f"'{f}' value '{row.get(f)}' is not allowed; use one of {', '.join(allowed)}")
            clean[f] = None
    cls, sec = clean["class"], clean["secondary_class"]
    if sec is not None and sec == cls:
        bad(
            f"'secondary_class' repeats 'class' ('{sec}'); leave it empty or name another component"
        )
    if sec == "unsure":
        bad("'secondary_class' cannot be 'unsure'; leave it empty")

    if clean["removal_type"] is not None and clean["opened"] != "yes":
        bad("'removal_type' is only allowed when 'opened' is yes")
    elif clean["opened"] == "yes" and _is_null(row.get("removal_type")):
        # a warning, not an error: points made before the field existed must still load
        log.warning("%s: 'opened' is yes but 'removal_type' is empty", label)

    def whole(f: str, v: Any) -> int | None:
        try:
            x = float(v)
            if not x.is_integer():
                raise ValueError
            return int(x)
        except (TypeError, ValueError):
            bad(f"'{f}' value '{v}' is not a whole number")
            return None

    pct = row.get(OPENNESS_COLUMN)
    pct_val: int | None = None
    if clean["openness_method"] == "not_measured":
        if not _is_null(pct):
            bad("'canopy_open_pct' must be empty when 'openness_method' is not_measured")
    elif clean["openness_method"] in OPENNESS_METHODS:
        if _is_null(pct):
            bad("'canopy_open_pct' is empty; enter 0-100 or set openness_method to not_measured")
        else:
            pct_val = whole(OPENNESS_COLUMN, pct)
            if pct_val is not None and not 0 <= pct_val <= 100:
                bad(f"'canopy_open_pct' value {pct_val} is outside 0-100")
                pct_val = None

    yrs = row.get("opened_years_ago")
    yrs_val: int | None = None
    if not _is_null(yrs):
        yrs_val = whole("opened_years_ago", yrs)
        if yrs_val is not None and yrs_val < 0:
            bad(f"'opened_years_ago' value {yrs_val} must be 0 or more (whole years)")
            yrs_val = None
        if clean["opened"] != "yes":
            bad("'opened_years_ago' is only allowed when 'opened' is yes")
            yrs_val = None

    gps_time: pd.Timestamp | None = None
    graw = row.get("gps_time_utc")
    if not _is_null(graw):
        try:
            g = datetime.fromisoformat(str(graw).strip())
            if g.tzinfo is None:
                raise ValueError
            gps_time = pd.Timestamp(g).tz_convert("UTC")
        except ValueError:
            bad(f"'gps_time_utc' value '{graw}' is not an ISO 8601 date-time with offset (or Z)")

    acc = row.get("gps_accuracy_m")
    acc_val = float("nan")
    if not _is_null(acc):
        try:
            acc_val = float(acc)
            if acc_val < 0 or math.isinf(acc_val):
                raise ValueError
        except (TypeError, ValueError):
            bad(f"'gps_accuracy_m' value '{acc}' must be a number >= 0 (metres) or empty")
            acc_val = float("nan")

    when: pd.Timestamp | None = None
    raw = row.get("observed_at")
    if not _is_null(raw):
        try:
            if not isinstance(raw, str):
                raise ValueError("not text")
            parsed = datetime.fromisoformat(raw.strip())
        except ValueError:
            bad(
                f"'observed_at' value '{raw}' is not an ISO 8601 date-time such as "
                "2026-05-01T10:15:00+05:30"
            )
        else:
            if parsed.tzinfo is None:
                bad(
                    f"'observed_at' value '{raw}' has no UTC offset; add +05:30 for Sri Lanka "
                    "local time (naive times are not guessed)"
                )
            elif parsed > now:
                bad(f"'observed_at' value '{raw}' is in the future; check the phone clock")
            else:
                when = pd.Timestamp(parsed).tz_convert("UTC")

    photos: list[str] = []
    for f in PHOTO_FIELDS:
        v = row.get(f)
        if f in row.index and not _is_null(v):
            v = str(v).strip()
            why = _photo_problem(v)
            if why:
                bad(f"'{f}' value '{v}' {why}")
            elif photo_root is not None and not (photo_root / v).is_file():
                bad(f"'{f}' file '{v}' not found under {photo_root}")
            else:
                photos.append(v)

    if len(problems) > n0 or pt is None or when is None:
        return None
    return {
        **clean,
        "geometry": pt,
        "observed_at": when,
        "pct": pct_val,
        "yrs": yrs_val,
        "gps_time": gps_time,
        "acc": acc_val,
        "photos": photos,
    }


def _read_layers(path: Path) -> tuple[list[tuple[str | None, gpd.GeoDataFrame]], list[str]]:
    """Read a field file as (layer name or None, table) pairs plus missing GeoPackage layers."""
    if path.suffix.lower() != ".gpkg":
        return [(None, pyogrio.read_dataframe(path, datetime_as_string=True))], []
    present = {str(name) for name in pyogrio.list_layers(path)[:, 0]}
    layers = [
        (name, pyogrio.read_dataframe(path, layer=name, datetime_as_string=True))
        for name in GPKG_LAYERS
        if name in present
    ]
    return layers, [name for name in GPKG_LAYERS if name not in present]


def load_field_points(
    paths: str | Path | Sequence[str | Path] | None = None,
    *,
    aoi: gpd.GeoDataFrame | None = None,
    photo_root: str | Path | None = None,
    now: datetime | None = None,
    check_position: bool = True,
) -> gpd.GeoDataFrame:
    """Load field points (GeoJSON or .gpkg) as EPSG:4326 (deg), UTC times, openness 0-100 %."""
    files = _resolve_paths(paths)
    if check_position and aoi is None and default_aoi_path().exists():
        aoi = load_aoi()
    inside = None
    if not check_position:
        log.warning("Position checks (AOI polygon, Sri Lanka bounding box) are skipped.")
    elif aoi is not None:
        area = shapely.union_all(aoi.to_crs(AOI_CRS).geometry.values)
        inside = area.covers
    else:
        log.warning(
            "No AOI file found; checking field points against Sri Lanka's bounding box only. "
            "Add data/aoi/aoi.geojson for a stricter check."
        )
    now = now or datetime.now(UTC)
    root = Path(photo_root) if photo_root is not None else None
    wgs84 = CRS.from_user_input(AOI_CRS).datum

    problems: list[str] = []
    rows: list[dict[str, Any]] = []
    seen_ids: dict[str, str] = {}
    field_dir = default_field_dir().resolve()
    seen_geo: dict[tuple[bytes, pd.Timestamp], str] = {}
    for p in files:
        try:
            layers, missing_layers = _read_layers(p)
        except Exception as exc:  # GDAL raises several types for unreadable files
            kind = "GeoPackage" if p.suffix.lower() == ".gpkg" else "GeoJSON"
            again = (
                "Copy it from the phone again"
                if kind == "GeoPackage"
                else "Re-export it from QGIS as GeoJSON"
            )
            problems.append(
                f"{p.name}: cannot read as {kind} ({type(exc).__name__}); it may be empty or "
                f"malformed. {again}."
            )
            continue
        for name in missing_layers:
            problems.append(f"{p.name}: GeoPackage has no layer '{name}' ({_FORM_HINT})")
        for layer, gdf in layers:
            where = p.name if layer is None else f"{p.name} [{layer}]"
            if gdf.crs is None or not gdf.crs.is_geographic or gdf.crs.datum != wgs84:
                found = gdf.crs.to_string() if gdf.crs is not None else "missing"
                problems.append(
                    f"{where}: CRS is {found}, expected {AOI_CRS}. Re-export with CRS EPSG:4326; "
                    "it is not reprojected silently."
                )
                continue
            in_private_folder = p.resolve().parent.name == "private"
            private = in_private_folder or layer == PRIVATE_LAYER
            try:
                source = p.resolve().relative_to(field_dir).as_posix()
            except ValueError:
                source = f"private/{p.name}" if in_private_folder else p.name
            extra = sorted(set(gdf.columns) - _KNOWN_FIELDS)
            if extra:
                log.info("%s: keeping extra properties %s", where, extra)
            if len(gdf) == 0:
                log.info("%s: no features", where)
                continue
            missing = [f for f in (*REQUIRED_FIELDS, OPENNESS_COLUMN) if f not in gdf.columns]
            if missing:
                problems.append(
                    f"{where}: required column(s) missing: {', '.join(missing)}. "
                    "Check the layer fields against docs/field/form.md."
                )
                continue
            for i, (_, row) in enumerate(gdf.iterrows(), start=1):
                pid = None if _is_null(row.get("point_id")) else str(row["point_id"]).strip()
                label = f"{where}, {pid if pid else f'row {i}'}"
                parsed = _check_row(row, label, now, inside, problems, root, check_position)
                if pid:
                    if pid in seen_ids:
                        problems.append(
                            f"{label}: point_id is not unique (already used in {seen_ids[pid]})"
                        )
                        continue
                    seen_ids[pid] = where
                if parsed is None:
                    continue
                key = (shapely.to_wkb(parsed["geometry"]), parsed["observed_at"])
                if key in seen_geo:
                    problems.append(
                        f"{label}: same location and time as {seen_geo[key]}; remove the duplicate"
                    )
                    continue
                seen_geo[key] = label
                rows.append(
                    {
                        **row.drop(labels=["geometry", *PHOTO_FIELDS], errors="ignore").to_dict(),
                        **parsed,
                        "source_file": source,
                        "private": private,
                    }
                )

    if problems:
        raise FieldDataError(problems)

    cols = [
        *REQUIRED_FIELDS,
        "secondary_class",
        "patch_id",
        "target_id",
        "removal_type",
        "replanted",
        "inside_outline",
        "opening_nearby",
        "observer_blind",
        "position_source",
        "notes",
    ]
    handled = {"geometry", "pct", "yrs", "gps_time", "acc", "photos", "observed_at"}
    handled |= {"source_file", "private", OPENNESS_COLUMN, "opened_years_ago", "gps_accuracy_m"}
    handled |= {"gps_time_utc"}
    extras = sorted({k for r in rows for k in r} - set(cols) - handled)
    data: dict[str, Any] = {}
    for c in cols + extras:
        if c == "observed_at":
            continue
        data[c] = [None if _is_null(r.get(c)) else r.get(c) for r in rows]
    out = gpd.GeoDataFrame(data, geometry=[r["geometry"] for r in rows], crs=AOI_CRS)
    out["observed_at"] = pd.to_datetime([r["observed_at"] for r in rows], utc=True)
    out["canopy_open_pct"] = pd.array([r["pct"] for r in rows], dtype="Int16")
    out["gps_accuracy_m"] = pd.array([r["acc"] for r in rows], dtype="Float32")
    out["photos"] = [r["photos"] for r in rows]
    out["opened_years_ago"] = pd.array([r["yrs"] for r in rows], dtype="Int16")
    out["gps_time_utc"] = pd.to_datetime([r["gps_time"] for r in rows], utc=True)
    out["source_file"] = [r["source_file"] for r in rows]
    out["private"] = pd.array([r["private"] for r in rows], dtype=bool)
    for c, cats in (
        ("class", FIELD_CLASSES),
        ("secondary_class", FIELD_CLASSES),
        ("opened", OPENED_VALUES),
        ("openness_method", OPENNESS_METHODS),
        ("removal_type", REMOVAL_TYPES),
        ("replanted", REPLANTED_VALUES),
        ("inside_outline", YES_NO_VALUES),
        ("opening_nearby", YES_NO_VALUES),
        ("observer_blind", YES_NO_VALUES),
    ):
        out[c] = pd.Categorical(out[c], categories=list(cats))
    for c in ("class", "opened", "openness_method"):
        if out[c].isna().any():  # safety net: a required code must never become NaN silently
            raise FieldDataError([f"'{c}' has values that could not be matched to the vocabulary"])
    return out


class GateResult(NamedTuple):
    """One gate item: number (3-5), title, status PASS / FAIL / NOT TESTED and detail lines."""

    item: int
    title: str
    status: str
    details: list[str]


def _raw_records(files: Sequence[Path]) -> tuple[list[tuple[str, pd.Series]], dict[str, int]]:
    """Return unvalidated (label, row) pairs and the row count per file or layer."""
    records: list[tuple[str, pd.Series]] = []
    counts: dict[str, int] = {}
    for p in files:
        try:
            layers, _ = _read_layers(p)
        except Exception:  # unreadable files are reported by load_field_points
            continue
        for layer, gdf in layers:
            where = p.name if layer is None else f"{p.name} [{layer}]"
            counts[where] = len(gdf)
            for i, (_, row) in enumerate(gdf.iterrows(), start=1):
                pid = None if _is_null(row.get("point_id")) else str(row["point_id"]).strip()
                records.append((f"{where}, {pid if pid else f'row {i}'}", row))
    return records, counts


def _gate_result(
    item: int, title: str, tested: int, failures: list[str], notes: list[str]
) -> GateResult:
    """Build a gate result: any failure is FAIL, nothing tested is NOT TESTED."""
    status = "FAIL" if failures else "PASS" if tested else "NOT TESTED"
    return GateResult(item, title, status, failures + notes)


def _gate_gps(records: list[tuple[str, pd.Series]]) -> GateResult:
    """Gate item 3: gps_accuracy_m (metres, >= 0) and gps_time_utc (with Z or offset) filled."""
    tested, manual = 0, 0
    failures: list[str] = []
    for label, row in records:
        source = row.get("position_source")
        if not _is_null(source) and str(source).strip() == "manual":
            manual += 1
            continue
        tested += 1
        acc = row.get("gps_accuracy_m")
        if _is_null(acc):
            failures.append(f"{label}: gps_accuracy_m is empty")
        else:
            try:
                ok = 0 <= float(acc) < math.inf
            except (TypeError, ValueError):
                ok = False
            if not ok:
                failures.append(f"{label}: gps_accuracy_m '{acc}' is not a number >= 0")
        stamp = row.get("gps_time_utc")
        if _is_null(stamp):
            failures.append(f"{label}: gps_time_utc is empty")
            continue
        try:
            has_offset = datetime.fromisoformat(str(stamp).strip()).tzinfo is not None
        except ValueError:
            has_offset = False
        if not has_offset:
            failures.append(f"{label}: gps_time_utc '{stamp}' is not a time with Z or an offset")
    notes = [f"{manual} hand-placed point(s) (position_source = manual) not counted"]
    title = "gps_accuracy_m and gps_time_utc filled by default"
    return _gate_result(3, title, tested, failures, notes if manual else [])


def _gate_observed_at(records: list[tuple[str, pd.Series]]) -> GateResult:
    """Gate item 4: observed_at has the form YYYY-MM-DDTHH:MM:SS+HH:MM."""
    failures: list[str] = []
    for label, row in records:
        raw = row.get("observed_at")
        if _is_null(raw):
            failures.append(f"{label}: observed_at is empty")
            continue
        text = str(raw).strip()
        ok = _OBSERVED_AT_FORM.fullmatch(text) is not None
        if ok:
            try:
                datetime.fromisoformat(text)
            except ValueError:
                ok = False
        if not ok:
            failures.append(f"{label}: observed_at '{raw}' is not like 2026-05-01T10:15:00+05:30")
    title = "observed_at like 2026-05-01T10:15:00+05:30"
    return _gate_result(4, title, len(records), failures, [])


def _gate_photos(records: list[tuple[str, pd.Series]], photo_root: Path | None) -> GateResult:
    """Gate item 5: photos stored as photos/<name>.jpg, and present under photo_root if given."""
    tested = 0
    failures: list[str] = []
    for label, row in records:
        for f in PHOTO_FIELDS:
            value = row.get(f)
            if _is_null(value):
                continue
            tested += 1
            v = str(value).strip()
            if _GATE_PHOTO_FORM.fullmatch(v) is None or _photo_problem(v):
                failures.append(f"{label}: {f} '{v}' is not photos/<name>.jpg")
            elif photo_root is not None and not (photo_root / v).is_file():
                failures.append(f"{label}: {f} file '{v}' not found under {photo_root}")
    if not tested:
        notes = ["no photo recorded: take one and run again"]
    elif photo_root is None:
        notes = ["path form only; file presence not checked (give --photo-root)"]
    else:
        notes = []
    return _gate_result(5, "photo stored as photos/<name>.jpg", tested, failures, notes)


def gate_report(
    paths: str | Path | Sequence[str | Path], photo_root: str | Path | None = None
) -> tuple[list[GateResult], dict[str, int]]:
    """Judge ADR 0037 gate items 3-5 on raw points; return results and point counts per layer."""
    records, counts = _raw_records(_resolve_paths(paths))
    root = Path(photo_root) if photo_root is not None else None
    results = [_gate_gps(records), _gate_observed_at(records), _gate_photos(records, root)]
    return results, counts


def write_cog(
    array: np.ndarray,
    path: str | Path,
    transform: Affine,
    crs: str | CRS,
    nodata: float | int | None,
    descriptions: Sequence[str] | None = None,
    tags: dict[str, str] | None = None,
) -> Path:
    """Write a (bands, y, x) or (y, x) array as a deflate-compressed COG; NaN/ints per dtype."""
    import tempfile

    import rasterio
    import rasterio.shutil

    arr = np.asarray(array)
    if arr.ndim == 2:
        arr = arr[None]
    if arr.ndim != 3:
        raise ValueError(f"array must be (bands, y, x) or (y, x), got shape {arr.shape}")
    if descriptions is not None and len(descriptions) != arr.shape[0]:
        raise ValueError(f"{len(descriptions)} descriptions for {arr.shape[0]} bands")
    dst = Path(path)
    dst.parent.mkdir(parents=True, exist_ok=True)
    predictor = 3 if arr.dtype.kind == "f" else 2
    with tempfile.TemporaryDirectory(dir=dst.parent) as tmp:
        src_path = Path(tmp) / "src.tif"
        with rasterio.open(
            src_path,
            "w",
            driver="GTiff",
            height=arr.shape[1],
            width=arr.shape[2],
            count=arr.shape[0],
            dtype=arr.dtype,
            crs=CRS.from_user_input(crs),
            transform=transform,
            nodata=nodata,
        ) as out:
            out.write(arr)
            for i, d in enumerate(descriptions or [], start=1):
                out.set_band_description(i, d)
            if tags:
                out.update_tags(**{k: str(v) for k, v in tags.items()})
        tmp_dst = dst.with_suffix(".tmp.tif")
        rasterio.shutil.copy(
            src_path, tmp_dst, driver="COG", compress="DEFLATE", predictor=predictor, blocksize=512
        )
        tmp_dst.replace(dst)
    return dst


def write_geojson(gdf: gpd.GeoDataFrame, path: str | Path, precision: int = 6) -> Path:
    """Write an RFC 7946 GeoJSON in EPSG:4326 with `precision` decimals (degrees; 6 is ~0.1 m)."""
    if gdf.crs is None:
        raise ValueError("GeoDataFrame has no CRS; cannot reproject to EPSG:4326")
    dst = Path(path)
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.stem + ".tmp.geojson")
    tmp.unlink(missing_ok=True)
    pyogrio.write_dataframe(
        gdf.to_crs(AOI_CRS),
        tmp,
        driver="GeoJSON",
        layer=dst.stem,
        layer_options={"RFC7946": "YES", "COORDINATE_PRECISION": str(precision)},
    )
    tmp.replace(dst)
    return dst


def _under_field_dir(path: str | Path) -> bool:
    """Return True if `path`, with symlinks resolved, is data/field/ or lies inside it."""
    return Path(path).resolve().is_relative_to(default_field_dir().resolve())


def _print_counts(pts: gpd.GeoDataFrame) -> None:
    """Print the number of valid points, by class and by `opened`."""
    print(f"{len(pts)} valid point(s) from {pts['source_file'].nunique()} file(s)")
    for column, heading in (("class", "by class:"), ("opened", "opened:")):
        print(heading)
        for k, v in pts[column].value_counts().items():
            if v:
                print(f"  {k}: {v}")


def _dry_run(paths: list[str], photo_root: str | None) -> int:
    """Print the gate report and the validation of phone test points; return 0 or 1."""
    if not paths:
        print("ERROR: --dry-run needs the file to check, e.g. highland_field.gpkg")
        return 1
    given = [*paths, *([photo_root] if photo_root is not None else [])]
    given += _resolve_paths(paths)
    refused = sorted({str(p) for p in given if _under_field_dir(p)})
    if refused:
        print(
            f"ERROR: --dry-run refuses paths under {default_field_dir()}: {', '.join(refused)}. "
            "Keep dry-run test points outside the repository's field data."
        )
        return 1
    print("DRY RUN: the position checks (AOI polygon and Sri Lanka bounding box) are SKIPPED.")
    print("Every other rule applies. Do not copy these test points into data/field/.\n")
    results, counts = gate_report(paths, photo_root)
    print("points read:")
    for name, n in counts.items():
        print(f"  {name}: {n}")
    print("\ngate (ADR 0037):")
    for item, check in GATE_PHONE_CHECKS:
        print(f"  {item}. CHECK ON THE PHONE: {check}")
    for r in results:
        print(f"  {r.item}. {r.status}: {r.title}")
        for line in r.details:
            print(f"       {line}")
    print("\nvalidation (all other loader rules):")
    valid = False
    try:
        pts = load_field_points(paths, photo_root=photo_root, check_position=False)
    except FieldDataError as exc:
        print(f"ERROR: {exc}")
    else:
        valid = len(pts) > 0
        if valid:
            _print_counts(pts)
            print("OK")
        else:
            print("ERROR: no points recorded")
    return 0 if valid and not any(r.status == "FAIL" for r in results) else 1


def main(argv: list[str] | None = None) -> int:
    """Validate field files from the command line; return exit code 0 (OK) or 1."""
    ap = argparse.ArgumentParser(prog="python -m highland.io", description=__doc__)
    ap.add_argument(
        "paths",
        nargs="*",
        help="field GeoJSON or QField .gpkg files, or folders of GeoJSON (default: data/field/)",
    )
    ap.add_argument("--photo-root", default=None, help="folder the photo paths are relative to")
    ap.add_argument(
        "--dry-run",
        action="store_true",
        help="check phone test points: skip the position checks and print the gate report",
    )
    args = ap.parse_args(argv)
    try:
        if args.dry_run:
            return _dry_run(args.paths, args.photo_root)
        pts = load_field_points(args.paths or None, photo_root=args.photo_root)
    except FieldDataError as exc:
        print(f"ERROR: {exc}")
        return 1
    except FileNotFoundError as exc:
        print(f"ERROR: {exc}")
        return 1
    _print_counts(pts)
    print("OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
