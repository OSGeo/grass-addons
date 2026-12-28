## DESCRIPTION

*d.legend.auto* - Reads the same style specification used for rendering and
derives legend entries (label, colour, symbol), so the legend never drifts from
the map. Both vector renderers and raster colour ramps (including
`default_color`) are supported. Use **extra_style=**
(semicolon-separated files) to include overlay layer styles, each under its own
group heading. The main style may declare `legend.subgroup` (a string
or list of strings) for bold subgroup headings beneath the legend
title, matching QGIS layer and band headings. Text output formats are
JSON, a valid ps.map custom legend block
built from rectangle and text instructions (GRASS 8.6 ps.map has no legend
instruction), and *d.legend.vect* hints. The **-d** flag draws
cartographic annotations directly onto the active headless PNG canvas
(`GRASS_RENDER_FILE`): a legend card positioned by **at=** (corner
 name or x,y percent) with fill swatches, line strokes, continuous colour ramps
(`raster.legend_style: ramp`) and group headings; a full-width opaque
 **map_title=** banner; a four-segment **scalebar=** in map units with
**scalebar_unit=**; and with **-n** a hollow north arrow. Call
*d.legend.auto -d* last, after all map layers have been drawn.

## DEPENDENCIES

d.legend, d.legend.vect, ps.map, Pillow (optional, -d)

## EXAMPLE

```sh
d.legend.auto style=examples/landuse.style.json -d -n map_title='Land use' scalebar=5000
```

## NOTES

Part of the *d.style* add-on suite: a declarative style layer that compiles to
GRASS native display modules. It does not modify the GRASS core, display driver,
 or wxGUI. Requires GRASS 8.x and Python 3. The shared library `d_style_core.py`
 is installed alongside each module and has no non-standard dependencies (PyYAML
 is optional for YAML style specifications).

## SEE ALSO

*[d.vect](https://grass.osgeo.org/grass-stable/manuals/d.vect.html)*,
*[d.rast](https://grass.osgeo.org/grass-stable/manuals/d.rast.html)*,
*[d.legend](https://grass.osgeo.org/grass-stable/manuals/d.legend.html)*,
*[d.legend.vect](https://grass.osgeo.org/grass-stable/manuals/d.legend.vect.html)*,
 *[v.label.sa](https://grass.osgeo.org/grass-stable/manuals/v.label.sa.html)*,
*[d.labels](https://grass.osgeo.org/grass-stable/manuals/d.labels.html)*,
*[r.colors](https://grass.osgeo.org/grass-stable/manuals/r.colors.html)*,
*[g.extension](https://grass.osgeo.org/grass-stable/manuals/g.extension.html)*

## AUTHOR

Xu Jian (徐健), Gannan Normal University (赣南师范大学); Advisor: Wang Dehui (王德辉)
