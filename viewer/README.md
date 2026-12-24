# viewer/: static 3D web viewer (M1.8)

A MapLibre GL JS page showing the M1.7 patches over Copernicus GLO-30 terrain and a Sentinel-2
true-colour image. **3D is for viewing, never for measuring**: every number comes from the 2D
outputs (`outputs/M1.7`). Vertical exaggeration is 1x unless changed, and is always shown.

It is deployed at https://sahanaka.github.io/canopy-tracker/. Run it locally with `serve` (below).
**Field observers: do not open it before your visits.**

## Regenerate `data/`

`data/` is written only by `highland.viewer.build()`. Never edit it by hand.

```
python -m highland.viewer_run      # network: DEM and Sentinel-2 drape into outputs/M1.8/
python -m highland.viewer build    # offline: outputs/M1.6, M1.7, M1.8 -> viewer/data/
python -m highland.viewer_checks   # offline: tile checks into outputs/M1.8/
python -m highland.viewer serve    # http://127.0.0.1:8000/
```

`outputs/M1.6` and `outputs/M1.7` come from the earlier tasks. The same inputs and library builds
give byte-identical files.

Use `serve`, not `python -m http.server`: PMTiles needs HTTP Range requests, which the latter
ignores.

| file | holds |
|---|---|
| `terrain.pmtiles` | GLO-30 as Terrarium WebP, z10-13 (terrain and hillshade) |
| `s2_truecolour.pmtiles` | Sentinel-2 drape, lossless WebP, z10-14 |
| `vectors.pmtiles` | `patches`, `below_floor`, `aoi`, `dem_outside` (mask), z10-14 |
| `patches_index.json` | popup and list attributes, unchanged from M1.7 |
| `manifest.json` | legends, versions, checksums, sources |

The total size limit is 100 MB; `build()` raises above it.

## Browser test (local only)

```
micromamba install -n highland -f environment-3d.yml
python -m highland.viewer vendor   # once, network: pinned CDN files into .cache/
pytest -m viewer
```

If Playwright's own browser is not installed, point `HIGHLAND_CHROMIUM` at a Chromium or headless
shell executable.

## Publishing

`.github/workflows/pages.yml` publishes the committed `viewer/` to GitHub Pages on a push to
`task/M0.0-kit-setup` that changes `viewer/` or the workflow file itself, or when started by hand (ADR 0033).

## Third parties, licences and privacy

- MapLibre GL JS 6.23.1 (BSD-3-Clause) and PMTiles 4.5.0 (BSD-3-Clause), loaded from unpkg.com.
  unpkg sees each visitor's IP address. There are no other third-party requests, no tracking and
  no cookies.
- Terrain: produced using Copernicus WorldDEM-30 (c) DLR e.V. 2010-2014 and (c) Airbus Defence and
  Space GmbH 2014-2018 provided under COPERNICUS by the European Union and ESA; all rights
  reserved. The organisations in charge of the Copernicus programme by law or by delegation do not
  incur any liability for any use of the Copernicus WorldDEM-30.
- Imagery: contains modified Copernicus Sentinel data 2026.
