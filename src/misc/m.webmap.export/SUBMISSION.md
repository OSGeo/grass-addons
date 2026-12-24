# Submission guide

This directory is ready to be submitted as a new addon to the official
[OSGeo/grass-addons](https://github.com/OSGeo/grass-addons) repository
(branch `grass8`) and used as the software artifact of a journal submission.

## 1. Directory placement

Copy this entire directory into a fork of `grass-addons`:

```text
src/misc/m.webmap.export/
  CMakeLists.txt
  Makefile
  LICENSE
  README.md
  CITATION.cff
  m.webmap.export.py
  m.webmap.export.html
  m.webmap.export.md
  SUBMISSION.md
  tests/test_m_webmap_export.py
```

## 2. Pre-submission checks (verified)

Executed with GRASS GIS 8.6.0 (conda-forge, isolated environment):

```sh
python3 m.webmap.export.py --test
python3 m.webmap.export.py --demo /tmp/demo_map --engine leaflet
python3 m.webmap.export.py --demo /tmp/demo_map_ol --engine openlayers
```

Real GRASS session end-to-end verification (EPSG:3857 project, synthetic
raster `elevation` with elevation color table and vector `stations` with
viridis color table):

```sh
grass --tmp-project EPSG:3857 --exec python tests/e2e_verify.py m.webmap.export.py /tmp/e2e_out
```

Verified results:

- `engine=leaflet`, `embed=no`: 19 vector color rules, 6 raster color rules,
  coordinates reprojected from EPSG:3857 to WGS84
  (`[[40.234, 8.983], [40.916, 9.881]]`), GeoJSON/PNG written to `data/`.
- `engine=openlayers`, `embed=yes`: same color rules and reprojection,
  vector data embedded in `index.html`, no stale GeoJSON left in `data/`.
- Generated JavaScript passed `node --check` for both engines.
- Official lint gates passed: `ruff check` and `ruff format --check` with
  the `grass-addons` `pyproject.toml` configuration, plus `flake8` with the
  repository `.flake8` configuration.

Optional additional check with the NC Spatio-temporal sample dataset:

```sh
g.extension extension=m.webmap.export url=/path/to/src/misc/m.webmap.export
m.webmap.export vectors=roadsmajor rasters=elevation output=/tmp/nc_webmap
m.webmap.export vectors=roadsmajor output=/tmp/nc_webmap_ol engine=openlayers embed=yes
```

Verify in a browser: layer switcher, popups, legend gradient, basemap,
and zoom-to-extent.

> Windows note: `g.extension` on MS-Windows requires `url` to point to a ZIP
> archive and expects the precompiled addon layout (`bin/`, `scripts/`,
> `docs/`). The source layout in this directory installs directly with
> `g.extension url=<directory>` on Linux/macOS, and becomes installable on
> Windows via the official precompiled package after merge.

## 3. Pull request to OSGeo/grass-addons

Following `CONTRIBUTING.md` in that repository:

1. Fork `OSGeo/grass-addons`, switch to `grass8`, rebase onto `upstream/grass8`.
2. Create a feature branch, e.g. `git switch -c m.webmap.export`.
3. Add the directory under `src/misc/`, commit with a message starting with the
   module name: `m.webmap.export: add Leaflet/OpenLayers web map exporter`.
4. Push to your fork and open a PR against `grass8`.
5. Install `pre-commit` and `identify` (`pip3 install -U pre-commit identify`)
   and run `pre-commit run --all-files` if requested by CI.
6. Address maintainer review; the PR is usually squashed on merge.
7. After merge, the module becomes installable via
   `g.extension extension=m.webmap.export` and appears in the online Addons
   manual.

## 4. Journal / software paper submission

For journals such as *Journal of Open Source Software* (JOSS), *SoftwareX*, or
*Earth Science Informatics*:

- Tag a release on GitHub/Zenodo to obtain a DOI, and add it to `CITATION.cff`.
- Include the demo screenshots, the command-line examples, and the test suite
  as supplementary material.
- Suggested contribution statement: fills the qgis2web-equivalent web map
  export gap in GRASS GIS by reusing native GRASS color tables and OGR/GDAL
  exporters, requiring no server-side component.

### Author information

Authorship is set to 李东哲 (Dongzhe Li) <2912133411@qq.com>,
School of Geography and Environmental Planning, Gannan Normal University
(赣南师范大学地理与环境规划学院), with supervisor 王德辉 (Dehui Wang),
in the Python header, both manual pages, `CITATION.cff`, and the PR
description. Optionally add an ORCID to `CITATION.cff` before a journal
submission.

## 5. Attribution

The module is licensed under GPL-2.0-or-later, matching the GRASS GIS codebase.
CDN scripts (Leaflet, OpenLayers) and basemap tiles retain their own licenses
and attributions, which are shown in the generated map.

## 6. AI assistance disclosure

Per `AGENTS.md` and the GRASS core `AI use policy`, disclose in the PR
description (in your own words) that substantial parts of the initial
implementation and documentation were generated with AI assistance, and
confirm that the code was reviewed and verified before submission. GRASS
requires the same quality, testing and maintenance standards regardless of
how the code was produced.
