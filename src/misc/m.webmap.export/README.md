# m.webmap.export — GRASS GIS to Leaflet / OpenLayers web map exporter

A GRASS GIS 8.x addon that fills the web-map export gap compared with QGIS
`qgis2web`. It converts GRASS vector maps, raster maps and their color tables
into a standalone static web map.

## Features

- Two rendering engines: **Leaflet 1.9.4** and **OpenLayers 10.6.1**
- Vector export to GeoJSON with attributes via `v.out.ogr`, automatic
  reprojection to EPSG:4326 (GDAL `osgeo.osr` or `pyproj`)
- Raster export to georeferenced PNG via `r.out.gdal` + `r.info -g`
- Color table preservation from `v.colors.out` and `r.colors.out`
  (JSON rules → continuous gradient / discrete legend)
- Interactive attribute popups, layer switcher, optional OSM / CartoDB basemap
- Two distribution modes: external `data/` files or single-file `embed=yes`
- No server-side runtime: output can be hosted on GitHub Pages, Nginx, S3, etc.
- Built-in `--demo` and `--test` modes for CI and documentation

## Installation

Inside a GRASS GIS 8.x session:

```sh
g.extension extension=m.webmap.export url=/path/to/m.webmap.export
```

Or from the official repository once merged:

```sh
g.extension extension=m.webmap.export
```

GUI: *Settings → Addons extension → Install → m.webmap.export*.

## Usage

```sh
m.webmap.export vectors=roads,rivers rasters=elevation \
    output=/tmp/webmap title="Study area" engine=leaflet
```

```sh
m.webmap.export vectors=bridges output=/tmp/bridges_map \
    engine=openlayers basemap=cartodb embed=yes
```

Offline demo and unit tests (no GRASS session needed):

```sh
python3 m.webmap.export.py --demo /tmp/demo_map --engine leaflet
python3 m.webmap.export.py --test
```

## Output structure

```text
output/
  index.html     # interactive map (Leaflet or OpenLayers)
  style.json     # machine-readable layer and style metadata
  README.md      # hosting instructions
  data/          # GeoJSON / PNG (only when embed=no)
```

## Requirements

- GRASS GIS 8.x (Python 3)
- GDAL/OGR (included with GRASS; `osgeo.osr` used for CRS transformation)
- Optional: `pyproj` fallback for CRS transformation
- Browser internet access for the Leaflet/OpenLayers CDN and basemap tiles

## Limitations

- Raster overlays are placed by an axis-aligned WGS84 bounding box; for
  strict projection fidelity of large projected rasters, serve them via WMS/WMTS.
- Very large vector datasets should be generalized or tiled before export.

## License

GNU General Public License v2 or later — see `LICENSE`.

## Citation

See `CITATION.cff` and `SUBMISSION.md`.
