## DESCRIPTION

*d.style.rules* - Reads a JSON/YAML style specification and compiles single, 
categorized, graduated or rule-based rendering rules into a sequence of native 
<em>d.vect</em> calls. Supports rule priority, else branches, scale-dependent 
rules, layering by command order, and approximate opacity pre-blended onto 
white. Colour values are emitted in GRASS native R:G:B notation. A symbol may 
set <code>width_unit: mm</code> so <code>width=</code> is converted from 
millimetres to pixels using the active canvas DPI (QGIS-compatible line weight);
 categorized styles may set <code>include_other: true</code> to draw the default
 symbol for unmatched features before the category fills. The <b>-n</b> flag 
prints the generated commands without drawing; <b>output=</b> saves them as 
JSON. In headless PNG mode, <b>-f</b> trims the longer axis of the computational
 region to match the canvas aspect ratio, eliminating blank side margins without
 distorting the map.

## DEPENDENCIES

d.vect

## EXAMPLE

```sh
d.style.rules map=landuse style=examples/landuse.style.json -n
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
