## DESCRIPTION

*d.style.label* - Evaluates a safe label expression (concat, lower, upper,
coalesce, arithmetic, CASE WHEN) into a temporary attribute column, then
delegates collision avoidance to GRASS' own *v.label.sa* (simulated
annealing) and draws with *d.labels*. Label **size=** is
auto-estimated from the current region when omitted; **size_px=** instead
accepts an on-screen pixel height and converts it to map units using the active
canvas. Style `label.color`, `background`,
`border`, `opaque`, `hcolor` and
`hwidth` are forwarded to *v.label.sa* and the generated
paint-label file is normalised before *d.labels* draws, so text stays
legible on dark fills. Conditional display uses SQL CASE WHEN yielding NULL text
 rather than an unsupported where= parameter of v.label.sa; **where=** now
also takes effect when labelling from an existing **column=**. If
*v.label.sa* produces an empty paint-label file or only a few labels
exist, the module falls back to *v.label* (without avoidance). Use
**-c** to drop the temporary column.

## DEPENDENCIES

v.label.sa, v.label, d.labels, db.execute

## EXAMPLE

```sh
d.style.label map=landuse expression="concat(name, ' (', pop, ')')" -c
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
