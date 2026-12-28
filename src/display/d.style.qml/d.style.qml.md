## DESCRIPTION

*d.style.qml* - Bidirectional converter for QGIS QML (singleSymbol, 
categorizedSymbol, graduatedSymbol, RuleRenderer, simple labeling, raster colour
 ramps), OGC SLD 1.0 (simple property filters and symbolizers) and d.style 
JSON/YAML specifications. Direction is inferred from file extensions or set 
explicitly with <b>direction=</b>. Unsupported complex QGIS effects raise an 
explicit error instead of silently degrading.

## DEPENDENCIES

QML / SLD XML

## EXAMPLE

```sh
d.style.qml input=landuse.qml output=landuse.style.json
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
