## DESCRIPTION

*d.style.arcgis* - Bidirectional converter between d.style declarative style
specifications and ArcGIS Pro CIM layer files (.lyrx) / colour map files (.clr).
It is the 3.0 extension of the *d.style* suite for ArcGIS interoperability.

The source is either a GRASS raster map (**map=**), whose ``colr`` file is read
directly, or an input file (**input=**) in ``.json``, ``.yaml``, ``.lyrx``,
``.clr`` or ``.hdr`` format. The target format is inferred from the output
extension or set with **format=**:

- ``arcgis_lyrx`` (``.lyrx``): ArcGIS Pro Cartographic Information Model
  (``CIMLayerDocument``, version 3.2.0). Raster specs become a
  ``CIMRasterLayer`` with a ``CIMRasterClassifyColorizer`` and explicit
  ``classBreaks``; vector specs become a ``CIMFeatureLayer`` with
  ``CIMSimpleRenderer``, ``CIMUniqueValueRenderer`` or
  ``CIMClassBreaksRenderer``. Column-based labels are written as
  ``CIMLabelClass`` entries using Arcade ``$feature.COLUMN`` expressions.
- ``arcgis_clr`` (``.clr``): ArcGIS colour map file with one space-separated
  ``pixel_value red green blue`` record per line, consecutive inclusive values.
  This format is supported natively by ArcGIS Pro's Colormap raster function.
- ``style`` (``.json``/``.yaml``): d.style specification, importable from
  ``.lyrx`` and compilable back to GRASS native commands or convertible to QGIS
  QML and OGC SLD with *d.style.qml*.
- ``envi_color_table`` / ``envi_class_lookup`` (``.hdr``): ENVI colour layouts
  forwarded through the shared core for multi-format export.

Use **geometry=** to select ``polygon``, ``line`` or ``point`` when generating
vector CIM symbol layers. Use **-p** to print the resulting specification.

## DEPENDENCIES

GRASS 8.x raster ``colr`` files; ArcGIS ``.clr`` and ``.lyrx`` are plain text
(UTF-8 JSON for CIM). No third-party Python packages are required.

## EXAMPLE

Export a GRASS raster colour table to ArcGIS Pro CIM and colour map:

```sh
d.style.arcgis map=elevation output=elevation.lyrx
d.style.arcgis map=elevation output=elevation.clr
```

Convert a d.style vector specification to an ArcGIS Pro layer file:

```sh
d.style.arcgis input=landuse.style.json output=landuse.lyrx geometry=polygon
```

Import an ArcGIS Pro layer file back into a d.style specification:

```sh
d.style.arcgis input=landuse.lyrx output=landuse.style.json -p
```

## NOTES

Part of the *d.style* add-on suite: a declarative style layer that compiles to
GRASS native display modules. It does not modify the GRASS core, display driver,
or wxGUI. Requires GRASS 8.x and Python 3. The shared library `d_style_core.py`
is installed alongside each module and has no non-standard dependencies (PyYAML
is optional for YAML style specifications).

In-application verification: GeoScene Pro 6.1 / ArcGIS Pro 11.5 (ArcInfo) loads
all generated ``.lyrx`` files via ``arcpy.mp.LayerFile`` with exact classBreak
upperBound/label/RGB fidelity, and applies every ``.clr`` via
``arcpy.management.AddColormap(in_raster, None, clr_file)`` with MAE 0.000
against the GRASS source colour table (74/74 checks, 9/9 stability checks;
trial-licence measurements are development debugging only). CIM ``CIMRGBColor``
uses alpha 100 for full opacity,
the opposite of the UI transparency percentage. Continuous GRASS colour tables
are represented as discrete ``classBreaks`` (one per rule stop) because
``CIMRasterClassifyColorizer`` is a classified colorizer. Rule-based vector
specs have no direct CIM equivalent and are rejected explicitly rather than
silently degraded; complex Arcade expressions and QGIS-specific rendering
effects are not translated automatically. When reading a discrete ``.clr`` or
``class lookup`` table, original pixel values are preserved on export instead
of being resampled to 0..255. CIM raster ``classBreaks`` are sorted by
``upperBound`` and duplicate or non-finite break values are rejected. UTF-8
BOM-prefixed inputs are accepted.

## SEE ALSO

*[d.rast](https://grass.osgeo.org/grass-stable/manuals/d.rast.html)*,
*[d.style.envi](https://grass.osgeo.org/grass-stable/manuals/d.style.envi.html)*,
*[d.style.qml](https://grass.osgeo.org/grass-stable/manuals/d.style.qml.html)*,
*[d.style.raster](https://grass.osgeo.org/grass-stable/manuals/d.style.raster.html)*,
*[g.extension](https://grass.osgeo.org/grass-stable/manuals/g.extension.html)*,
*[r.colors](https://grass.osgeo.org/grass-stable/manuals/r.colors.html)*

## AUTHOR

Xu Jian (徐健), Gannan Normal University (赣南师范大学); Advisor: Wang Dehui (王德辉)
