## DESCRIPTION

*d.legend.auto* - Reads the same style specification used for rendering and 
derives legend entries (label, colour, symbol), so the legend never drifts from 
the map. Both vector renderers and raster colour ramps (including 
<code>default_color</code>) are supported. Use <b>extra_style=</b> 
(semicolon-separated files) to include overlay layer styles, each under its own 
group heading. Text output formats are JSON, a valid ps.map custom legend block 
built from rectangle and text instructions (GRASS 8.6 ps.map has no legend 
instruction), and <em>d.legend.vect</em> hints. The <b>-d</b> flag draws 
cartographic annotations directly onto the active headless PNG canvas 
(<code>GRASS_RENDER_FILE</code>): a legend card positioned by <b>at=</b> (corner
 name or x,y percent) with fill swatches, line strokes, continuous colour ramps 
(<code>raster.legend_style: ramp</code>) and group headings; a full-width opaque
 <b>map_title=</b> banner; a four-segment <b>scalebar=</b> in map units with 
<b>scalebar_unit=</b>; and with <b>-n</b> a hollow north arrow. Call 
<em>d.legend.auto -d</em> last, after all map layers have been drawn.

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
