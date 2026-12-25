"""M1.11 write-up: checkable numbers, a blinding check and the two non-spatial figures.

Each number in `docs/milestone-1.md` is followed by an invisible marker (`22<!--n:key-->`) that
names its entry in `docs/milestone-1/numbers.json`. An entry comes from an output file, from the
committed field design (aggregates only), from a small computation on it, or from a quoted
sentence of an ADR. `collect` and the full `check` need `outputs/`; `check_document` does not.
Nothing here touches the network.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import logging
import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from highland import field as F
from highland.aoi import load_aoi

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[2]
DOCUMENT = Path("docs/milestone-1.md")
FIGURE_DIR = Path("docs/milestone-1")
NUMBERS = FIGURE_DIR / "numbers.json"
DECISIONS = Path("docs/decisions")
DESIGN = "data/field/design/design.json"

FIGURE_MAX_BYTES = 500_000  # per PNG (ADR 0039)
FIGURES_MAX_BYTES = 1_500_000  # all PNGs together (ADR 0039)
CELL_HA = 0.09  # one 30 m cell
SHADOW_FLAG = 0.5  # share of clear observations in shadow that flags a cell (ADR 0022)

M16 = "outputs/M1.6/run_summary.json"
M17 = "outputs/M1.7/run_summary.json"
PAIRS = "outputs/M1.6/year_pair_stats.csv"
SHADOWS = "outputs/M1.5/ls_*_shadow.tif"
TARGETS = "data/field/design/targets_M1.9.geojson"

# key: (file, dotted field, format, unit). Lists are indexed by number.
FILE_NUMBERS: dict[str, tuple[str, str, str, str]] = {
    "m16.cells": (M16, "final.n_detected", "{:,}", "cells"),
    "m16.ha": (M16, "final.area_ha", "{:.2f}", "ha"),
    "m16.k": (M16, "final.k", "{:g}", "multiples of year-pair noise"),
    "m16.nbr_lo": (M16, "final.nbr_equiv_k_sigma_min_max.0", "{:.2f}", "NBR"),
    "m16.nbr_hi": (M16, "final.nbr_equiv_k_sigma_min_max.1", "{:.2f}", "NBR"),
    "m16.mask_cells": (M16, "final.n_mask_cells", "{:,}", "cells"),
    "m16.no_mirror": (M16, "final.n_detected_no_mirror_possible", "{:,}", "cells"),
    "m17.kept": (M17, "patches.n_kept", "{:,}", "patches"),
    "m17.kept_ha": (M17, "patches.area_ha_kept", "{:.2f}", "ha"),
    "m17.dropped": (M17, "patches.n_dropped", "{:,}", "components"),
    "m17.min_cells": (M17, "patches.min_cells", "{:,}", "cells"),
    "m16.n_drop": (M16, "final.fdr_uncertainty.n_drop", "{:,}", "cells"),
    "m17.at_mask_edge": (M17, "patches.n_at_mask_edge", "{:,}", "patches"),
}

# Entries from the committed field design alone, so that CI can recompute them.
DESIGN_NUMBERS: dict[str, tuple[str, str, str, str]] = {
    "design.upper_ha": (DESIGN, "precision.upper_ha_if_none_opened", "{:,.0f}", "ha"),
    "design.upper_ratio": (DESIGN, "precision.ratio", "{:.1f}", "times"),
    "design.mapped_ha": (DESIGN, "precision.mapped_ha", "{:.1f}", "ha"),
}

# key: (ADR number, printed text, unit, quoted text of that ADR)
ADR_NUMBERS: dict[str, tuple[str, str, str, str]] = {
    "aoi.km2": ("0009", "100", "km²", "reports 100.0 km²"),
    "grid.res_m": ("0027", "30", "m", "touch diagonally on a 30 m grid"),
    "grid.cells": ("0023", "110,889", "cells", "335 x 334 grid of ADR 0017 (110,889 cells"),
    "ls.scenes": ("0019", "662", "acquisitions", "give 662 T1 and **30 T2 acquisitions dropped**"),
    "ls.no_valid": (
        "0019",
        "153",
        "acquisitions",
        "**153 of 662 scenes (23.1 %) have no valid pixel**",
    ),
    "ls.first_year": ("0021", "2000", "season-year", "2000 to 2026 (27 composites"),
    "ls.last_year": ("0021", "2026", "season-year", "2000 to 2026 (27 composites"),
    "ls.baseline_first": (
        "0021",
        "2000",
        "season-year",
        "The baseline covers season-years 2000-2003",
    ),
    "ls.baseline_last": (
        "0021",
        "2003",
        "season-year",
        "The baseline covers season-years 2000-2003",
    ),
    "ls.min_median_obs": (
        "0021",
        "4",
        "observations",
        "The lowest AOI medians are 4 (2000 and 2003)",
    ),
    "drop.first_year": ("0023", "2005", "season-year", "drop years 2005-2026"),
    "drop.unsearched_year": (
        "0023",
        "2004",
        "season-year",
        "Openings in 2004 and earlier are not searched",
    ),
    "mask.share": ("0023", "70.37", "% of AOI cells", "**70.37 %** (78,028 cells)"),
    "mask.grass_kept": (
        "0023",
        "52.81",
        "% of grass pixels",
        "52.81 % of grass-in-both-years pixels stay in the mask",
    ),
    "mask.tree_unsearched": (
        "0023",
        "23.82",
        "% of AOI cells",
        "(26,412 cells, 23.82 % of the AOI) are not searched",
    ),
    "fdr.percent": ("0025", "9", "%", "An estimated FDR of about 9 %"),
    "era.step_year": ("0024", "2013", "season-year", "Only 2013 shows a step"),
    "ls.slc_off_year": (
        "0021",
        "2012",
        "season-year",
        "2012 is flagged `slc_off_only` (L7 SLC-off alone)",
    ),
    "floor.ha": ("0028", "1.17", "ha", "Minimum size 13 cells (1.17 ha)"),
    "floor.rises": ("0028", "2", "components", "2 rise components against 20 drop components"),
    "floor.drops": ("0028", "20", "components", "2 rise components against 20 drop components"),
    "weak.n": ("0034", "3", "patches", "The draw holds 3 weak kept patches"),
    "unconfirmed.n": (
        "0029",
        "7",
        "patches",
        "7 of 22 patches have most cells season-unconfirmed",
    ),
    "viewer.exaggeration": ("0032", "1", "×", "**Exaggeration:** 1x (default)"),
    "stats.level": ("0038", "95", "%", "with Wilson 95 % limits"),
    "visit.units": ("0039", "43", "units", "the realised sample is schedule positions 1-43"),
    "visit.kept": ("0039", "10", "patches", "about 10 kept patches"),
    "visit.ctl_lo": ("0039", "11", "units", "11 or 12 units in each control stratum"),
    "visit.ctl_hi": ("0039", "12", "units", "11 or 12 units in each control stratum"),
}

MARKER = re.compile(r"<!--n:([\w.]+)-->")

# Forms that would let a reader tie a unit or a place to the map (ADR 0034).
_START = r"(?<![A-Za-z0-9])"
BLINDING_PATTERNS: dict[str, re.Pattern[str]] = {
    "unit id": re.compile(_START + r"[Uu][ -]?\d{1,3}(?![A-Za-z0-9])"),
    "patch id": re.compile(_START + r"\d{4}-r\d{3}c\d{3}(?!\d)", re.IGNORECASE),
    "control id": re.compile(_START + r"ctl-r\d{3}c\d{3}(?!\d)", re.IGNORECASE),
    "cell index": re.compile(r"(?<![-A-Za-z0-9])r\d{3}c\d{3}(?!\d)", re.IGNORECASE),
    "longitude or latitude": re.compile(
        r"(?<![\d.])(?:(?:79|8[0-2])\.\d{3,}|[5-9]\.\d{4,})(?!\d)"
        r"|\d+\.\d+\s?°?\s?[NSEW](?![A-Za-z0-9])"
        r"|(?<![A-Za-z0-9])[NSEW]\s?°?\s?\d{1,3}\.\d+"
        r"|\d{1,3}\s?°\s?\d{1,2}\s?['′]"
    ),
    "UTM coordinate": re.compile(r"(?<![\d.,])(?:4[89]\d|7[4-6]\d)[ ,]?\d{3}(?![\d,])"),
}
_SHORT_DEGREES = re.compile(r"(?<![\d.,])[5-9]\.\d{2,3}(?!\d)")
AOI_MARGIN_DEG = 0.01


def blinding_problems(text: str) -> list[str]:
    """Return one line per unit, patch or control id or coordinate found in the text (no units).

    A number with 2 or 3 decimals counts as a latitude if it lies within AOI_MARGIN_DEG (degrees)
    of the latitudes of data/aoi/aoi.geojson.
    """
    found = [
        f"{name}: {m.group(0)}"
        for name, pattern in BLINDING_PATTERNS.items()
        for m in pattern.finditer(text)
    ]
    _, south, _, north = load_aoi().total_bounds
    found += [
        f"latitude in the AOI range: {m.group(0)}"
        for m in _SHORT_DEGREES.finditer(text)
        if south - AOI_MARGIN_DEG <= float(m.group(0)) <= north + AOI_MARGIN_DEG
    ]
    return found


def _flat(text: str) -> str:
    return " ".join(text.split())


def adr_path(decisions: Path, number: str) -> Path | None:
    """Return the ADR file "NNNN-*.md" in the decisions folder, or None (no units)."""
    found = sorted(decisions.glob(f"{number}-*.md"))
    return found[0] if found else None


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _lookup(data: Any, dotted: str) -> Any:
    for part in dotted.split("."):
        data = data[int(part)] if isinstance(data, list) else data[part]
    return data


def _entry(value: Any, fmt: str, unit: str, source: dict[str, str], sha: str) -> dict[str, Any]:
    # three decimals keep the file free of long digit strings; the printed text uses the full value
    return {
        "value": round(value, 3) if isinstance(value, float) else value,
        "text": fmt.format(value),
        "unit": unit,
        "source": source,
        "sha256": sha,
    }


def _cached_json(root: Path) -> Any:
    cache: dict[str, Any] = {}

    def load(name: str) -> Any:
        if name not in cache:
            cache[name] = json.loads((root / name).read_text(encoding="utf-8"))
        return cache[name]

    return load


def _from_files(root: Path, table: dict[str, tuple[str, str, str, str]]) -> dict[str, dict]:
    load = _cached_json(root)
    out = {}
    for key, (name, dotted, fmt, unit) in table.items():
        source = {"file": name, "field": dotted}
        out[key] = _entry(_lookup(load(name), dotted), fmt, unit, source, _sha(root / name))
    return out


def design_numbers(root: Path) -> dict[str, dict]:
    """Return the entries computed from the committed design aggregates alone (ha, units)."""
    out = _from_files(root, DESIGN_NUMBERS)
    design, sha = _cached_json(root)(DESIGN), _sha(root / DESIGN)
    strata = design["strata"]

    def add(key: str, value: Any, unit: str, how: str) -> None:
        out[key] = _entry(value, "{:,}", unit, {"file": DESIGN, "field": how}, sha)

    add("design.units", sum(v["n"] for v in strata.values()), "units", "sum of strata.*.n")
    controls = strata["S3a"]["n"] + strata["S3b"]["n"]
    add("design.controls", controls, "units", "strata.S3a.n + strata.S3b.n")
    frame = {k: v["N"] for k, v in strata.items()}
    for key, n in (("visit.upper_ha_lo", 12), ("visit.upper_ha_hi", 11)):
        ha = F.zone_precision(frame, {"S3a": n, "S3b": n}, design["precision"]["mapped_ha"])
        add(
            key,
            int(round(ha["upper_ha_if_none_opened"], -2)),
            "ha",
            f"highland.field.zone_precision with strata.*.N and n = {n} per control stratum, "
            "rounded to 100 ha",
        )
    return out


def shadow_at_targets(root: Path) -> tuple[int, int, str]:
    """Return (flagged targets, season-years, sha256) of the yearly shadow layers at the targets.

    A target (count, 0 to the number of sampled units) is flagged if its cell has a share of
    shadowed clear observations of at least SHADOW_FLAG (0-1) in any season-year. Only the two
    counts leave this function.
    """
    import geopandas as gpd
    import numpy as np
    import rasterio

    paths = sorted(root.glob(SHADOWS))
    if not paths:
        raise FileNotFoundError(SHADOWS)
    targets = gpd.read_file(root / TARGETS)
    flagged = np.zeros(len(targets), dtype=bool)
    for path in paths:
        with rasterio.open(path) as src:
            points = targets.to_crs(src.crs).geometry
            band = src.descriptions.index("shadow_share") + 1
            share = np.array(
                [v[0] for v in src.sample(zip(points.x, points.y, strict=True), indexes=band)]
            )
        flagged |= share >= SHADOW_FLAG
    joined = "".join(_sha(p) for p in [*paths, root / TARGETS])
    return int(flagged.sum()), len(paths), hashlib.sha256(joined.encode()).hexdigest()


def output_numbers(root: Path) -> dict[str, dict]:
    """Return the entries that need outputs/M1.5 to M1.7 (cells, ha, NBR, %, counts)."""
    out = _from_files(root, FILE_NUMBERS)
    load = _cached_json(root)

    def add(key: str, value: Any, fmt: str, unit: str, name: str, how: str, sha: str) -> None:
        out[key] = _entry(value, fmt, unit, {"file": name, "field": how}, sha)

    add(
        "m17.dropped_ha",
        round(_lookup(load(M17), "patches.cells_dropped") * CELL_HA, 2),
        "{:.2f}",
        "ha",
        M17,
        f"patches.cells_dropped x {CELL_HA} ha",
        _sha(root / M17),
    )
    final = load(M16)["final"]
    add(
        "m16.fdr_target", round(100 * final["q"]), "{}", "%", M16, "100 x final.q", _sha(root / M16)
    )
    with (root / PAIRS).open(encoding="utf-8", newline="") as f:
        sigma = max(
            float(r["sigma"])
            for r in csv.DictReader(f)
            if r["era_boundary"] == "True" and int(r["drop_year"]) >= final["first_drop_year"]
        )
    add(
        "m16.nbr_boundary_hi",
        final["k"] * sigma,
        "{:.2f}",
        "NBR",
        PAIRS,
        "final.k x largest sigma of the searched era_boundary pairs",
        _sha(root / PAIRS),
    )
    flagged, years, sha = shadow_at_targets(root)
    how = f"at the points of {TARGETS}: "
    add(
        "shadow.flagged",
        flagged,
        "{}",
        "targets",
        SHADOWS,
        how + f"targets with shadow_share >= {SHADOW_FLAG} in any season-year",
        sha,
    )
    add("shadow.years", years, "{}", "season-years", SHADOWS, "number of layers", sha)
    return out


def adr_numbers(root: Path) -> dict[str, dict]:
    """Return the ADR entries whose quote is still in its ADR (check_document reports the rest)."""
    out = {}
    for key, (number, text, unit, quote) in ADR_NUMBERS.items():
        path = adr_path(root / DECISIONS, number)
        if path is None or quote not in _flat(path.read_text(encoding="utf-8")):
            continue
        out[key] = {
            "value": int(text.replace(",", "")) if "." not in text else float(text),
            "text": text,
            "unit": unit,
            "source": {"adr": number, "quote": quote},
            "sha256": _sha(path),
        }
    return out


def collect_numbers(root: Path) -> dict[str, dict]:
    """Return every number of the write-up with its printed text, unit, source and source sha256.

    Areas are in ha, shares in percent. Needs outputs/M1.5 to M1.7 under `root`; reads only
    aggregates of the field design. Raises ValueError if an ADR quote has gone.
    """
    adr = adr_numbers(root)
    gone = sorted(ADR_NUMBERS.keys() - adr.keys())
    if gone:
        raise ValueError(f"ADR quote not found for: {', '.join(gone)}")
    return dict(sorted((output_numbers(root) | design_numbers(root) | adr).items()))


def _agrees(text: str, value: Any) -> bool:
    """Return True if the value rounds to the printed text (same unit)."""
    shown = text.replace(",", "")
    decimals = len(shown.partition(".")[2])
    return abs(float(value) - float(shown)) <= 0.5 * 10**-decimals + 1e-9


def check_document(md: str, numbers: dict, decisions: Path = ROOT / DECISIONS) -> list[str]:
    """Return the problems of the marked numbers in a page (empty if none; no units).

    Problems: a marker with an unknown key, printed text that differs from the entry, a value
    that does not round to its printed text, an ADR quote that is not in that ADR, or a printed
    text that is not in its own quote.
    """
    problems = []
    for m in MARKER.finditer(md):
        key = m.group(1)
        if key not in numbers:
            problems.append(f"{key}: unknown key")
            continue
        text = numbers[key]["text"]
        before = md[: m.start()]
        head = before[: -len(text)]
        if not before.endswith(text) or re.search(r"(\d|\d[.,])$", head):
            shown = re.search(r"[\d.,]*$", before).group(0)
            problems.append(f"{key}: page prints {shown!r}, numbers.json says {text!r}")
    for key, entry in numbers.items():
        if "value" in entry and not _agrees(entry["text"], entry["value"]):
            problems.append(f"{key}: value {entry['value']} is not printed {entry['text']!r}")
        source = entry["source"]
        if "adr" not in source:
            continue
        path = adr_path(decisions, source["adr"])
        quote = _flat(source["quote"])
        if path is None or quote not in _flat(path.read_text(encoding="utf-8")):
            problems.append(f"{key}: quote not found in ADR {source['adr']}")
        if not re.search(rf"(?<![\d,]){re.escape(entry['text'])}(?!\d)", quote):
            problems.append(f"{key}: {entry['text']!r} is not in its quote")
    return problems


# Digits that name something rather than count or measure it.
_NAMES = (
    r"<!--.*?-->",
    r"```.*?```",
    r"(?m:^\s*\d+\. )",
    r"`[^`]*`",
    r"\]\([^)]*\)",
    r"https?://\S+",
    r"ADRs? \d{4}(?:(?:, | and )\d{4})*",
    r"\b00\d\d\b",
    r"Landsat \d(?:(?:, | and )\d)*",
    r"Milestone \d",
    r"\bM\d\.\d+\b",
    r"\b[23]D\b",
)


def unmarked_numbers(md: str) -> list[str]:
    """Return the digits of a page that carry no marker, for the reviewer (no units).

    Identifiers (ADR, sensor, milestone and task numbers), links, code and the quoted notices of
    the "Credits" section are left out.
    """
    text = md.split("\n## Credits")[0]
    text = re.sub(r"\d[\d,]*(?:\.\d+)?<!--n:[\w.]+-->", "", text)
    for pattern in _NAMES:
        text = re.sub(pattern, " ", text, flags=re.DOTALL)
    return re.findall(r"\d[\d,.]*\d|\d", text)


def compare_numbers(committed: dict, fresh: dict) -> tuple[list[str], list[str]]:
    """Return (problems, hash notes) between the committed and freshly collected numbers."""
    problems = [f"{k}: not in numbers.json" for k in fresh.keys() - committed.keys()]
    problems += [f"{k}: no longer collected" for k in committed.keys() - fresh.keys()]
    notes = []
    for key in sorted(fresh.keys() & committed.keys()):
        a, b = committed[key], fresh[key]
        if a["text"] != b["text"] or a["source"] != b["source"]:
            problems.append(f"{key}: numbers.json {a['text']!r}, now {b['text']!r}")
        elif a["sha256"] != b["sha256"]:
            notes.append(f"{key}: source file changed, printed value did not")
    return sorted(problems), notes


def plot_figures(root: Path, dest: Path) -> list[Path]:
    """Write the two non-spatial PNGs from outputs/M1.5 and M1.6 into `dest`; return the paths.

    clear_observations.png: clear Landsat observations per AOI cell (count) per season-year.
    false_discovery.png: estimated false-discovery rate (%) against the threshold k.
    """
    from matplotlib.figure import Figure
    from matplotlib.ticker import MaxNLocator

    def rows(name: str) -> list[dict[str, str]]:
        with (root / name).open(encoding="utf-8", newline="") as f:
            return list(csv.DictReader(f))

    ink, grey, blue, orange = "#222222", "#DDDDDD", "#0072B2", "#D55E00"  # Okabe-Ito

    def axes() -> tuple[Any, Any]:
        fig = Figure(figsize=(7.5, 3.6), dpi=150, layout="constrained")
        ax = fig.add_subplot()
        ax.spines[["top", "right"]].set_visible(False)
        ax.grid(axis="y", color=grey, linewidth=0.8)
        ax.set_axisbelow(True)
        return fig, ax

    dest.mkdir(parents=True, exist_ok=True)
    paths = [dest / "clear_observations.png", dest / "false_discovery.png"]

    obs = rows("outputs/M1.5/composite_summary.csv")
    year = [int(r["season_year"]) for r in obs]
    fig, ax = axes()
    median = [float(r["n_obs_median"]) for r in obs]
    p10 = [float(r["n_obs_p10"]) for r in obs]
    ax.bar(year, median, width=0.7, color=blue, label="median cell")
    ax.plot(year, p10, "o", color=orange, markeredgecolor="white", label="10th percentile cell")
    ax.set_xlabel("season-year (December to November)")
    ax.set_ylabel("clear observations per cell (count)")
    ax.set_xticks(year[::2])
    ax.yaxis.set_major_locator(MaxNLocator(integer=True))
    ax.tick_params(axis="x", labelrotation=45)
    ax.legend(frameon=False, loc="upper left")
    fig.savefig(paths[0])

    curve = [r for r in rows("outputs/M1.6/threshold_curve.csv") if r["fdr"]]  # "" if no drops
    final = json.loads((root / M16).read_text(encoding="utf-8"))["final"]
    k = [float(r["k"]) for r in curve]
    fdr = [100 * float(r["fdr"]) for r in curve]
    fig, ax = axes()
    ax.plot(k, fdr, color=blue, linewidth=2)
    ax.axhline(100 * final["q"], color=ink, linestyle=":", linewidth=1)
    ax.axvline(final["k"], color=orange, linestyle="--", linewidth=1.5)
    ax.annotate(f"target {100 * final['q']:g} %", (k[-1], 100 * final["q"] + 2), ha="right")
    ax.annotate(f"threshold used, k = {final['k']:g}", (final["k"] + 0.4, 60), color=ink)
    ax.set_xlabel("threshold k (NBR fall, in multiples of the year-pair noise; unitless)")
    ax.set_ylabel("estimated false-discovery rate (%)\n(assumes symmetric noise)")
    ax.set_ylim(0, 100)
    ax.set_xlim(k[0], k[-1])
    fig.savefig(paths[1])
    return paths


def check(root: Path) -> tuple[list[str], list[str]]:
    """Return (problems, notes) of the committed page and numbers under `root` (no units)."""
    md = (root / DOCUMENT).read_text(encoding="utf-8")
    raw = (root / NUMBERS).read_text(encoding="utf-8")
    numbers = json.loads(raw)
    problems = check_document(md, numbers, root / DECISIONS)
    problems += blinding_problems(md) + blinding_problems(raw)
    problems += [f"unmarked number: {n}" for n in unmarked_numbers(md)]
    fresh = design_numbers(root) | adr_numbers(root)
    skip = ADR_NUMBERS.keys() - fresh.keys()  # a gone quote is already a problem
    notes: list[str] = []
    if all((root / name).exists() for name in (M16, M17, PAIRS)) and list(root.glob(SHADOWS)):
        fresh |= output_numbers(root)
    else:
        skip |= {k for k, v in numbers.items() if v["source"].get("file", "").startswith("out")}
        notes.append("outputs/ absent: only the design and ADR numbers were recomputed")
    committed = {k: v for k, v in numbers.items() if k not in skip}
    more, hashes = compare_numbers(committed, fresh)
    return problems + more, notes + hashes


def main(argv: Sequence[str] | None = None) -> int:
    """Collect the numbers, draw the figures or check the page; return the exit code."""
    ap = argparse.ArgumentParser(prog="python -m highland.milestone", description=__doc__)
    ap.add_argument("command", choices=("collect", "figures", "check"))
    ap.add_argument("--root", default=".", help="repository root")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(name)s: %(message)s")
    root = Path(args.root)
    if args.command == "collect":
        numbers = collect_numbers(root)
        (root / NUMBERS).parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(numbers, indent=1, ensure_ascii=False) + "\n"
        (root / NUMBERS).write_text(text, encoding="utf-8")
        log.info("wrote %d numbers to %s", len(numbers), NUMBERS)
        return 0
    if args.command == "figures":
        for path in plot_figures(root, root / FIGURE_DIR):
            log.info("wrote %s (%d bytes)", path, path.stat().st_size)
        return 0
    problems, notes = check(root)
    for line in notes:
        log.info("note: %s", line)
    for line in problems:
        log.error("%s", line)
    log.info("%d problem(s)", len(problems))
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
