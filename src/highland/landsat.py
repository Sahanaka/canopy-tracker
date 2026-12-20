"""Landsat Collection 2 Level-2 scaling, QA_RADSAT and sensor harmonisation (30 m, EPSG:32644).

Sources (USGS Landsat Collection 2 Level-2 Science Product Guides):
- LSDS-1618 v4.0 (L4-7): Table 5-1 (SR scale, offset, fill, valid range), Table 5-7 (QA_RADSAT).
- LSDS-1619 v6.0 (L8-9): Table 6-1 (same SR numbers), Table 6-4 (QA_RADSAT).
QA_PIXEL bits live in `highland.masking` (`qa_clear`).
"""

from __future__ import annotations

import csv
from collections.abc import Iterable, Mapping
from pathlib import Path

import numpy as np
from numpy.typing import NDArray

F32 = NDArray[np.float32]

# Bands the indices need (NDVI: red, nir08; NDMI: nir08, swir16; NBR: nir08, swir22). Blue and green
# are not loaded (EVI is not produced, ADR 0013 D6), so they cannot cause a mask.
LS_BANDS: tuple[str, ...] = ("red", "nir08", "swir16", "swir22")
LS_ASSETS: tuple[str, ...] = (*LS_BANDS, "qa_pixel", "qa_radsat")

# LSDS-1618 Table 5-1 / LSDS-1619 Table 6-1: reflectance = DN * 0.0000275 - 0.2, DN 0 is fill.
SR_SCALE = 2.75e-5
SR_OFFSET = -0.2
SR_FILL = 0
SR_VALID: tuple[int, int] = (7273, 43636)  # documented valid DN range (not applied as a mask, D5)

L47_PLATFORMS = frozenset({"landsat-4", "landsat-5", "landsat-7"})
L89_PLATFORMS = frozenset({"landsat-8", "landsat-9"})

# QA_RADSAT bit of the saturation flag of each band used (Table 5-7 L4-7: bits 0-6 are bands 1-7;
# Table 6-4 L8-9: bits 0-6 are bands 1-7, so OLI blue B2 is bit 1, red B4 bit 3, NIR B5 bit 4,
# SWIR1 B6 bit 5, SWIR2 B7 bit 6).
RADSAT_BAND_BIT: dict[str, dict[str, int]] = {
    "tm_etm": {"blue": 0, "green": 1, "red": 2, "nir08": 3, "swir16": 4, "swir22": 6},
    "oli": {"blue": 1, "green": 2, "red": 3, "nir08": 4, "swir16": 5, "swir22": 6},
}
RADSAT_DROPPED_L47 = 9  # Table 5-7: dropped pixel ("no data"), L4-7 only
RADSAT_TERRAIN_OCCL_L89 = 11  # Table 6-4: terrain occlusion, L8-9 only


def sensor_family(platform: str) -> str:
    """Return 'tm_etm' for landsat-4/5/7 and 'oli' for landsat-8/9; raise on anything else."""
    p = platform.lower()
    if p in L47_PLATFORMS:
        return "tm_etm"
    if p in L89_PLATFORMS:
        return "oli"
    raise ValueError(f"Unknown Landsat platform {platform!r}; expected landsat-4/5/7/8/9.")


def sr_dn_to_reflectance(dn: NDArray[np.integer]) -> F32:
    """Convert Collection 2 SR uint16 DN to float32 reflectance (about 0-1); DN 0 -> NaN.

    Values outside the USGS valid DN range 7273-43636 are kept (negative reflectance included).
    """
    arr = np.asarray(dn)
    if arr.dtype.kind not in "ui":
        raise TypeError(f"SR DN must be an integer array, got {arr.dtype} (already scaled?)")
    # Cast to float32 BEFORE the affine: uint16 arithmetic must never wrap.
    x = arr.astype(np.float32)
    out = (x * np.float32(SR_SCALE) + np.float32(SR_OFFSET)).astype(np.float32)
    out[arr == SR_FILL] = np.nan
    return out


def sr_range_shares(dn: NDArray[np.integer], inside: NDArray[np.bool_] | None = None) -> dict:
    """Return shares (0-1) of non-fill DN below/above the USGS valid range and the fill share.

    `inside` restricts the count to pixels inside the AOI; shares are of the pixels counted.
    """
    a = np.asarray(dn)
    if inside is not None:
        a = a[np.asarray(inside, dtype=bool)]
    n = a.size
    if n == 0:
        raise ValueError("No pixels to count.")
    fill = a == SR_FILL
    data = ~fill
    nd = max(int(data.sum()), 1)
    return {
        "fill_share": float(fill.sum() / n),
        "below_valid_share": float(((a < SR_VALID[0]) & data).sum() / nd),
        "above_valid_share": float(((a > SR_VALID[1]) & data).sum() / nd),
    }


def radsat_ok(
    radsat: NDArray[np.integer], platform: str, bands: Iterable[str] = LS_BANDS
) -> NDArray[np.bool_]:
    """Return True where no used band is saturated and the pixel is not dropped/terrain-occluded.

    `radsat` is the QA_RADSAT uint16 bit field. A saturated band that is not in `bands` is ignored.
    The dropped-pixel bit (9) applies to L4-7 only and the terrain-occlusion bit (11) to L8-9 only.
    """
    q = np.asarray(radsat)
    if q.dtype.kind not in "ui":
        raise TypeError(f"QA_RADSAT must be an integer array, got {q.dtype}")
    fam = sensor_family(platform)
    q = q.astype(np.uint32)  # widen so shifts never wrap
    bad = np.zeros(q.shape, dtype=bool)
    for b in bands:
        if b not in RADSAT_BAND_BIT[fam]:
            raise ValueError(f"No QA_RADSAT bit known for band {b!r}.")
        bad |= ((q >> RADSAT_BAND_BIT[fam][b]) & 1).astype(bool)
    extra = RADSAT_DROPPED_L47 if fam == "tm_etm" else RADSAT_TERRAIN_OCCL_L89
    bad |= ((q >> extra) & 1).astype(bool)
    return ~bad


# --------------------------------------------------------------------------------------------
# Harmonisation (ADR 0020)
# --------------------------------------------------------------------------------------------

HARMONISE_METHODS = ("none", "roy2016_ols")
ROY_TABLE_COLUMNS = ("band", "slope", "intercept")


ROY_TABLE_PATH = "data/harmonisation/roy2016_table2.csv"  # committed location; not shipped
ROY_PROVENANCE_KEYS = ("paper", "table", "regression", "direction")


def load_roy_table(path: str | Path) -> dict[str, tuple[float, float]]:
    """Load the Roy et al. (2016) ETM+ -> OLI surface-reflectance transform from a CSV file.

    Columns band,slope,intercept (reflectance 0-1; OLI = intercept + slope * ETM+). The numbers
    must be copied from the paper, never typed from memory; there are no defaults in the code.
    The file must start with provenance comment lines `# paper: ...`, `# table: ...`,
    `# regression: OLS` (RMA is refused) and `# direction: ETM+ to OLI`; a missing key, a
    regression other than OLS or another direction raises. Also raises on a missing column or
    on a band of LS_BANDS without a row.
    """
    with open(path, newline="") as f:
        lines = f.read().splitlines()
    prov = {}
    for ln in lines:
        if ln.lstrip().startswith("#") and ":" in ln:
            k, v = ln.lstrip("# ").split(":", 1)
            prov[k.strip().lower()] = v.strip()
    missing_prov = [k for k in ROY_PROVENANCE_KEYS if not prov.get(k)]
    if missing_prov:
        raise ValueError(f"{path}: missing provenance comment lines {missing_prov}.")
    if prov["regression"].upper() != "OLS":
        raise ValueError(
            f"{path}: regression must be OLS (the approved variant), got {prov['regression']!r}."
        )
    if prov["direction"].replace(" ", "").lower() not in ("etm+tooli", "etm+->oli", "etm+→oli"):
        raise ValueError(f"{path}: direction must be 'ETM+ to OLI', got {prov['direction']!r}.")
    rows = list(csv.DictReader(ln for ln in lines if not ln.lstrip().startswith("#")))
    if not rows or any(c not in rows[0] for c in ROY_TABLE_COLUMNS):
        raise ValueError(f"{path}: expected columns {ROY_TABLE_COLUMNS}.")
    table = {r["band"].strip(): (float(r["slope"]), float(r["intercept"])) for r in rows}
    missing = [b for b in LS_BANDS if b not in table]
    if missing:
        raise ValueError(f"{path}: no coefficients for {missing}.")
    return table


def harmonise(
    refl: Mapping[str, NDArray[np.floating]],
    platform: str,
    method: str = "none",
    table: Mapping[str, tuple[float, float]] | None = None,
) -> dict[str, F32]:
    """Return per-band float32 reflectance (0-1) after harmonising TM/ETM+ to OLI; NaN stays NaN.

    method 'none' is the identity; 'roy2016_ols' applies OLI = intercept + slope * x to L4/5/7
    (TM is treated as ETM+, an assumption) and leaves L8/L9 unchanged. `table` maps band to
    (slope, intercept), see load_roy_table.
    """
    if method not in HARMONISE_METHODS:
        raise ValueError(f"method must be one of {HARMONISE_METHODS}, got {method!r}.")
    fam = sensor_family(platform)
    out = {b: np.asarray(v, dtype=np.float32) for b, v in refl.items()}
    if method == "none" or fam == "oli":
        return out
    if table is None:
        raise ValueError("method 'roy2016_ols' needs the coefficient table (load_roy_table).")
    res: dict[str, F32] = {}
    for b, v in out.items():
        slope, icpt = table[b]
        res[b] = (np.float32(icpt) + np.float32(slope) * v).astype(np.float32)
    return res
