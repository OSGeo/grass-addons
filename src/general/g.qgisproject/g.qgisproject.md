---
title: g.qgisproject
---

# g.qgisproject

## DESCRIPTION

*g.qgisproject* converts whole projects between QGIS and GRASS GIS: a QGIS
project (`.qgs`/`.qgz`) becomes a GRASS workspace (`.gxw`), and a workspace
can be turned back into a QGIS project. It works at project level (layer tree,
drawing order, datasource references and symbology), not at single-map level.

Vector renderers (single, categorized, graduated, rule-based) are mapped to
multiple `d.vect` layers with `where` conditions; raster colour ramps become
`r.colors` rules sidecar files. QGIS 2.x/3.x and GRASS 7/8 formats are
normalized, and every layer is reported with fidelity and pending commands.

## NOTES

Pure Python: only the standard library and `grass.script` are needed. PyQGIS
is not required. Maps are linked, not copied, so the target GRASS session must
already contain the referenced maps.

## EXAMPLES

```sh
g.qgisproject action=to-grass qgs=project.qgz gxw=project.gxw
g.qgisproject action=to-qgis gxw=project.gxw qgs=back.qgs sidecars=project.colors
g.qgisproject action=diagnose qgs=project.qgs
```

## SEE ALSO

*g.extension*, *d.vect*, *d.rast*, *r.colors*

## AUTHOR

g.qgisproject contributors
