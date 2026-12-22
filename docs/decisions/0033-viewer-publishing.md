# 0033 — Viewer publishing, third-party files and browser test

- **Status:** proposed; the Pages workflow is **not yet written** (see below)
- **Date:** 2026-12-22
- **Task:** M1.8

## Context

The roadmap asks for GitHub Pages publishing by a workflow, pinned versions, no keys or server, and a local Playwright
test. `outputs/` is git-ignored and needs the network to make, so CI cannot build the viewer data. `main` is never
merged into (ADR 0006).

## Decision

- `viewer/data/` is committed (3.86 MB; the whole `viewer/` is 3.89 MB; limit 100 MB).
- A `pages.yml` workflow runs on pushes to `task/M0.0-kit-setup` that touch `viewer/**`, and on `workflow_dispatch`;
  it uploads the committed `viewer/` after checking the size and that `data/manifest.json` exists; job permissions
  `contents: read`, `pages: write`, `id-token: write`; environment `github-pages`; actions SHA-pinned (ADR 0006).
  **Not written:** the release commits of `actions/configure-pages`, `actions/upload-pages-artifact` and
  `actions/deploy-pages` could not be looked up from the implementing session (GitHub access to those repositories was
  refused), and they are not guessed.
- Owner settings: Pages source "GitHub Actions"; add `task/M0.0-kit-setup` to the `github-pages` deployment branches.
- Third-party files from unpkg only: MapLibre GL JS 6.23.1 (ES module, worker, CSS; needs WebGL2) and PMTiles 4.5.0
  (`dist/pmtiles.js`; its ES module imports `fflate` by bare name). Their sha256 are in `viewer.py` and the manifest.
  The page itself does not check them (no subresource integrity); the browser test does, against the cached copies.
- Browser test: `pytest -m viewer`, local only, Playwright 1.65.3 (`environment-3d.yml`) with the browser path from
  `HIGHLAND_CHROMIUM`; CDN requests are answered from a checksummed cache and any other request off localhost fails it.

## Consequences

- unpkg sees each visitor's IP address; it is the only third party.
- A viewer rebuild adds binary files to the git history (about 4 MB each time the data changes).
- Range requests on GitHub Pages are untested until the first deploy.
