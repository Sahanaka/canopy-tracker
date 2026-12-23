# 0033 — Viewer publishing, third-party files and browser test

- **Status:** accepted by the owner on 2026-12-22. **Publishing is deferred** by the owner (2026-12-22): roadmap item M1.8b. The viewer is not
  deployed.
- **Date:** 2026-12-22
- **Task:** M1.8

## Context

The roadmap asks for GitHub Pages publishing by a workflow, pinned versions, no keys or server, and a local Playwright
test. `outputs/` is git-ignored and needs the network to make, so CI cannot build the viewer data. `main` is never
merged into (ADR 0006).

## Decision

- `viewer/data/` is committed. `build()` records the sizes in `viewer_size` of `outputs/M1.8/run_summary.json`
  (`data_bytes` 3866384, `viewer_bytes` 3890139 at this build; limit 100 MB) and the total of the data files other
  than the manifest as `files_bytes` in `viewer/data/manifest.json` (3859073).
- **Owner decision, 2026-12-22: skip GitHub Pages for now.** The publishing clause moved from M1.8 to M1.8b.
- Planned for M1.8b, not written: a `pages.yml` workflow that runs on pushes to `task/M0.0-kit-setup` touching
  `viewer/**`, and on `workflow_dispatch`; it uploads the committed `viewer/` after checking the size and that
  `data/manifest.json` exists; job permissions `contents: read`, `pages: write`, `id-token: write`; environment
  `github-pages`; actions SHA-pinned (ADR 0006). The release commits of `actions/configure-pages`,
  `actions/upload-pages-artifact` and `actions/deploy-pages` could not be looked up from the implementing session
  (access refused) and are not guessed.
- Owner settings for M1.8b: Pages source "GitHub Actions"; the `github-pages` environment must allow
  `task/M0.0-kit-setup`.
- Third-party files from unpkg only: MapLibre GL JS 6.23.1 (ES module, worker, CSS; needs WebGL2) and PMTiles 4.5.0
  (`dist/pmtiles.js`; its ES module imports `fflate` by bare name). Their sha256 are in `viewer.py` and the manifest.
  The page itself does not check them (no subresource integrity); the browser test does, against the cached copies.
- Browser test: `pytest -m viewer`, local only, Playwright 1.65.3 (`environment-3d.yml`) with the browser path from
  `HIGHLAND_CHROMIUM`; CDN requests are answered from a checksummed cache and any other request off localhost fails it.

## Consequences

- unpkg sees each visitor's IP address; it is the only third party.
- A viewer rebuild adds the changed binary files to the git history (at most `files_bytes` each time).
- Range requests on GitHub Pages work: the first deploy (2026-12-23, `pages` run 51273147399) answered PMTiles range requests with HTTP 206 for all three layers.

## Amendment (accepted by the owner on 2026-12-23, M1.8b)

The accepted text above is unchanged. `.github/workflows/pages.yml` implements the planned workflow. The three
actions are pinned to the commits of their latest release tags, read with `git ls-remote --tags` from
https://github.com/actions/configure-pages, https://github.com/actions/upload-pages-artifact and
https://github.com/actions/deploy-pages on 2026-12-23:

- `actions/configure-pages` v6.0.0 = `45bfe0192ca1faeb007ade9deae92b16b8254a0d`
- `actions/upload-pages-artifact` v5.0.1 = `184611a949513b20f61dfa428290541c8711cfdf` (its own `upload-artifact`
  step is pinned by SHA inside the action)
- `actions/deploy-pages` v5.0.1 = `368f82528645a54fb793d4d04e342629a3f51346`

The build job checks that `viewer/index.html` and `viewer/data/manifest.json` exist and that `viewer/` is under
100 MB (CLAUDE.md), then uploads `viewer/` as is. The viewer uses relative paths only, so it works under the
project path `/canopy-tracker/`. The site would be https://sahanaka.github.io/canopy-tracker/ (GitHub's default for a
project site; deployed 2026-12-23).
