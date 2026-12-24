# m.webmap.export

## DESCRIPTION

*m.webmap.export* exports GRASS GIS vector and raster maps to a standalone,
interactive web map based on **Leaflet** or **OpenLayers**. The generated
output directory contains `index.html`, a style description (`style.json`)
and a short hosting note (`README.md`), and can be opened directly in a
browser or uploaded to any static web host without a server-side GIS runtime.

Vector maps are exported with *v.out.ogr* to GeoJSON including their attribute
table. Raster maps are exported with *r.out.gdal* to PNG and georeferenced
using the map region from *r.info*. Color tables are read from
*v.colors.out* and *r.colors.out* in JSON format and reproduced in the web map
as continuous gradients or discrete categories, together with an interactive
legend. Attribute popups, a layer switcher, an optional online basemap and a
scale bar are included.

## OPTIONS

- **vectors**: comma-separated vector map names
- **rasters**: comma-separated raster map names
- **engine**: `leaflet` (default) or `openlayers`
- **output**: output directory (required)
- **title**: map title in the page header
- **basemap**: `osm` (default), `cartodb`, or `none`
- **popup_fields**: `all` (default), `none`, or comma-separated attribute names
- **embed**: `no` (default, GeoJSON files in `data/`) or `yes` (inline data)
- **attribution**: custom attribution string

## EXAMPLES

```sh
m.webmap.export vectors=roads,rivers rasters=elevation \
    output=/tmp/webmap title="Study area" engine=leaflet
```

```sh
m.webmap.export vectors=bridges output=/tmp/bridges_map \
    engine=openlayers basemap=cartodb embed=yes
```

Offline demo and unit tests (no GRASS session required):

```sh
python3 m.webmap.export.py --demo /tmp/demo_map --engine leaflet
python3 m.webmap.export.py --test
```

## NOTES

Vector geometries are transformed to EPSG:4326 using GDAL Python bindings
(`osgeo.osr`) or `pyproj` when available; otherwise the module warns and keeps
the project CRS. Raster PNGs are georeferenced as axis-aligned bounding boxes
in EPSG:4326, which is an approximation for projected CRS. The generated page
loads Leaflet/OpenLayers and optional basemap tiles from public CDNs.

## SEE ALSO

*v.out.ogr*, *r.out.gdal*, *v.colors.out*, *r.colors.out*, *m.printws*

## AUTHORS

李东哲 (Dongzhe Li) <2912133411@qq.com>

School of Geography and Environmental Planning, Gannan Normal University
(赣南师范大学地理与环境规划学院)

Supervisor: 王德辉 (Dehui Wang)
