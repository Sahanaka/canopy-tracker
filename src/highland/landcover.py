"""ESA WorldCover land-cover mask: 30 m class counts, tree fraction, rules, shares.

WorldCover is a descriptor of 2020/2021 (ADR 0017); it is never used to remove pixels from the
M1.2/M1.3 products. The start-of-period forest mask for disturbance analysis is ADR 0018.
Classes are only ever resampled or aggregated by nearest or by counting, never interpolated.
"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np
import pandas as pd
from numpy.typing import NDArray

WC_COLLECTION = "esa-worldcover"
# Class codes of the `map` asset (STAC `classification:classes`, PUM v2.0 Table 3); 0 is no data.
WC_CLASSES: dict[int, str] = {
    10: "tree cover",
    20: "shrubland",
    30: "grassland",
    40: "cropland",
    50: "built-up",
    60: "bare / sparse vegetation",
    70: "snow and ice",
    80: "permanent water bodies",
    90: "herbaceous wetland",
    95: "mangroves",
    100: "moss and lichen",
}
WC_VERSION: dict[int, str] = {2020: "1.0.0", 2021: "2.0.0"}  # `esa_worldcover:product_version`
TREE = 10
# Minimum tree pixels out of factor**2 = 9 for a full 30 m cell (ADR 0017); partial cells use
# `tree_mask`, which compares with the valid count instead.
AGG_RULES: dict[str, int] = {"any": 1, "majority": 5, "all": 9}
# ALOS-2/PALSAR-2 forest/non-forest mosaic `C` asset (STAC `classification:classes`); 0 is no data.
FNF_CLASSES: dict[int, str] = {
    1: "forest (>90%)",
    2: "forest (10-90%)",
    3: "non-forest",
    4: "water",
}

U8 = NDArray[np.uint8]
F32 = NDArray[np.float32]
Bool = NDArray[np.bool_]


def _codes(codes: Sequence[int] | None) -> list[int]:
    return sorted(WC_CLASSES) if codes is None else list(codes)


def _blocks(a: NDArray, factor: int, fill: int | float | bool) -> NDArray:
    """Pad the last two axes with `fill` to a multiple of `factor`; return (..., y, f, x, f)."""
    ny, nx = a.shape[-2:]
    py, px = (-ny) % factor, (-nx) % factor
    if py or px:
        pad = [(0, 0)] * (a.ndim - 2) + [(0, py), (0, px)]
        a = np.pad(a, pad, constant_values=fill)
    ny, nx = a.shape[-2:]
    return a.reshape(*a.shape[:-2], ny // factor, factor, nx // factor, factor)


def class_counts(cls: U8, codes: Sequence[int] | None = None, factor: int = 3) -> U8:
    """Count class pixels per factor x factor cell: uint8 (n_codes, y/f, x/f), 0..factor**2 each.

    The array is padded with no-data (0) to a multiple of `factor`; no-data is not a class.
    """
    if factor < 1 or factor * factor > 255:
        raise ValueError("factor must be between 1 and 15.")
    b = _blocks(np.asarray(cls, dtype=np.uint8), factor, 0)
    out = [(b == c).sum(axis=(1, 3)) for c in _codes(codes)]
    return np.stack(out).astype(np.uint8)


def valid_counts(cls: U8, factor: int = 3) -> U8:
    """Count the valid (non-zero class) pixels per factor x factor cell: uint8 0..factor**2."""
    b = _blocks(np.asarray(cls, dtype=np.uint8), factor, 0)
    return (b != 0).sum(axis=(1, 3)).astype(np.uint8)


def tree_fraction(tree_count: NDArray, valid_count: NDArray) -> F32:
    """Return tree / valid pixels per cell (0-1, float32); NaN where a cell has no valid pixel."""
    tc = np.asarray(tree_count, dtype=np.float32)
    vc = np.asarray(valid_count, dtype=np.float32)
    out = np.full(vc.shape, np.nan, dtype=np.float32)
    np.divide(tc, vc, out=out, where=vc > 0)
    return out


def tree_mask(tree_count: NDArray, valid_count: NDArray, rule: str) -> Bool:
    """Return the boolean 30 m tree mask under rule any / majority / all (no-data excluded).

    any: at least 1 tree pixel; majority: more than half of the valid pixels (>= 5 of 9);
    all: every valid pixel is tree. A cell without valid pixels is False.
    """
    tc = np.asarray(tree_count).astype(np.int32)
    vc = np.asarray(valid_count).astype(np.int32)
    if rule == "any":
        m = tc >= 1
    elif rule == "majority":
        m = 2 * tc > vc
    elif rule == "all":
        m = tc == vc
    else:
        raise ValueError(f"Unknown rule {rule!r}; use one of {sorted(AGG_RULES)}.")
    return m & (vc > 0)


def centre_class(cls: U8, factor: int = 3) -> U8:
    """Return the centre-pixel class of each factor x factor cell (odd factor; 0 in padding)."""
    if factor % 2 == 0:
        raise ValueError("factor must be odd to have a centre pixel.")
    b = _blocks(np.asarray(cls, dtype=np.uint8), factor, 0)
    return b[:, factor // 2, :, factor // 2]


def mode_class(counts: U8, centre_cls: U8, codes: Sequence[int] | None = None) -> U8:
    """Return the most frequent class per cell; ties: centre pixel's class, then lowest code."""
    cs = _codes(codes)
    n = len(cs)
    if n > 100 or counts.shape[0] != n:
        raise ValueError("counts must have one band per code.")
    score = counts.astype(np.int64) * 1000
    score += (np.asarray(centre_cls)[None] == np.asarray(cs, dtype=np.uint8)[:, None, None]) * 500
    score += (n - np.arange(n))[:, None, None]  # lower code wins the remaining ties
    best = score.argmax(axis=0)
    out = np.asarray(cs, dtype=np.uint8)[best]
    out[counts.sum(axis=0) == 0] = 0
    return out


def aoi_weight_30m(inside10: Bool, factor: int = 3) -> F32:
    """Return the share (0-1) of a cell's factor**2 fine pixels whose centre is inside the AOI."""
    b = _blocks(np.asarray(inside10, dtype=bool), factor, False)
    return (b.sum(axis=(1, 3)) / float(factor * factor)).astype(np.float32)


def class_shares(cls: NDArray, weight: NDArray | None = None) -> pd.DataFrame:
    """Return weighted class shares (0-1) of valid pixels: code, name, weight_sum, share.

    `weight` is 0/1 or fractional (AOI membership); pixels with class 0 are excluded from the
    denominator and reported on a final row (code 0, share of all weight).
    """
    c = np.asarray(cls)
    w = (
        np.ones(c.shape, dtype=np.float64)
        if weight is None
        else np.asarray(weight, dtype=np.float64)
    )
    if w.shape != c.shape:
        raise ValueError("weight and cls must have the same shape.")
    valid = c != 0
    total = float(w[valid].sum())
    rows = []
    for code in sorted(np.unique(c[valid & (w > 0)]).tolist()):
        s = float(w[c == code].sum())
        rows.append(
            (int(code), WC_CLASSES.get(int(code), str(code)), s, s / total if total else np.nan)
        )
    nod = float(w[~valid].sum())
    rows.append((0, "no data", nod, nod / (total + nod) if total + nod else np.nan))
    return pd.DataFrame(rows, columns=["code", "name", "weight_sum", "share"])


def crosstab_shares(a: NDArray, b: NDArray, weight: NDArray | None = None) -> pd.DataFrame:
    """Return weighted joint shares (0-1, pixels valid in both) of two class rasters (rows a).

    Pixels with code 0 in either raster are dropped; row and column sums are the marginal shares.
    """
    a = np.asarray(a)
    b = np.asarray(b)
    if a.shape != b.shape:
        raise ValueError("a and b must have the same shape.")
    w = (
        np.ones(a.shape, dtype=np.float64)
        if weight is None
        else np.asarray(weight, dtype=np.float64)
    )
    ok = (a != 0) & (b != 0)
    ra, rb, rw = a[ok], b[ok], w[ok]
    rows = sorted(np.unique(ra).tolist())
    cols = sorted(np.unique(rb).tolist())
    tab = pd.DataFrame(0.0, index=rows, columns=cols)
    for i in rows:
        for j in cols:
            tab.loc[i, j] = float(rw[(ra == i) & (rb == j)].sum())
    total = float(rw.sum())
    return tab / total if total else tab * np.nan
