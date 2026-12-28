## DESCRIPTION

*d.style.raster* - Derives an <em>r.colors</em> rules file from a style 
specification or an existing rules file, applies it to the raster map and draws 
it with <em>d.rast</em>. Can export the colour scheme as OGC SLD, QGIS QML 
colour ramp or a reusable <em>r.colors</em> rules file. A 
<code>raster.default_color</code> entry emits a <code>default R:G:B</code> rule 
so out-of-range values receive a predictable fill instead of GRASS' built-in 
grey ramp. For discrete class rasters, <code>raster.categorical: true</code> 
queries <em>r.category</em> and emits an explicit ascending rule for every 
unlisted class with <code>default_color</code>, preventing GRASS from linearly 
interpolating unmapped categories between stops; <code>raster.legend_style: 
ramp</code> marks continuous ramps for a gradient legend. In headless PNG mode, 
<b>-f</b> fits the region aspect ratio to the canvas; <b>-n</b> performs a dry 
run. The temporary rules file is always removed, including on dry run and error 
paths.

## DEPENDENCIES

r.colors, d.rast

## EXAMPLE

```sh
d.style.raster map=elevation style=examples/raster.style.json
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
