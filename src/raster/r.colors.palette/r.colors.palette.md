## DESCRIPTION

*r.colors.palette* - Provides built-in perceptually ordered and 
colour-blind-friendly palettes (viridis, plasma, blues, greens, set3, 
colorblind), custom HEX lists, resampling, reversal, and export to 
<em>r.colors</em> rules, GMT CPT, GIMP GPL, QGIS QML ramp, JSON or an offline 
HTML preview.

## DEPENDENCIES

r.colors

## EXAMPLE

```sh
r.colors.palette palette=colorblind n=7 apply=elevation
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
