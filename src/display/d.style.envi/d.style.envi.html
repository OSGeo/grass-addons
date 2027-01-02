## DESCRIPTION

*d.style.envi* - Bidirectional colour-table converter between GRASS raster
colour tables, ENVI header colour tables, ArcGIS colour map files (.clr), and
d.style JSON/YAML raster specifications. It is the 3.0 extension of the
*d.style* suite for cross-software colour interoperability.

The source is either a GRASS raster map (**map=**), whose ``colr`` file is read
directly, or an input file (**input=**) in ``.json``, ``.yaml``, ``.hdr`` or
``.clr`` format. The target format is inferred from the output extension or set
with **format=**:

- ``envi_color_table`` (``.hdr``): ENVI ``color table = {...}`` with 768 byte
  values in IDL (3, 256) column-major order, i.e. all 256 red values, then
  green, then blue. Continuous ramps are sampled linearly to 256 levels.
- ``envi_gui_color_table`` (``.hdr``): ENVI 5.6 GUI-compatible
  ``color table = {...}`` with 256 interleaved R, G, B triples (768 bytes).
  Append this fragment to a ``.dat`` header to display the colours directly in
  the ENVI graphical interface; see NOTES for the planar/interleaved split.
- ``envi_class_lookup``: ENVI classification ``class lookup = {...}`` with
  interleaved R, G, B triples, preserving discrete class values when the input
  is already a discrete ``.clr`` or ``class lookup`` table.
- ``arcgis_clr`` (``.clr``): ArcGIS colour map file with one space-separated
  ``pixel_value red green blue`` record per line, consecutive inclusive values.
- ``style`` (``.json``/``.yaml``): d.style raster specification, which can be
  compiled back to GRASS native ``r.colors`` rules or exported to QGIS QML and
  OGC SLD with *d.style.qml*.

Use **-p** to print the resulting colour list or style specification to stdout.

## DEPENDENCIES

GRASS 8.x raster ``colr`` files; ENVI ``.hdr`` and ArcGIS ``.clr`` are plain
ASCII text. No third-party Python packages are required.

## EXAMPLE

Export the colour table of a GRASS raster to ENVI and ArcGIS formats:

```sh
d.style.envi map=elevation output=elevation.hdr
d.style.envi map=landclass96 format=envi_class_lookup output=landclass96.hdr
d.style.envi map=elevation output=elevation.clr
```

Import an ArcGIS colour map into a d.style specification and print the colours:

```sh
d.style.envi input=landuse.clr output=landuse.style.json -p
```

## NOTES

Part of the *d.style* add-on suite: a declarative style layer that compiles to
GRASS native display modules. It does not modify the GRASS core, display driver,
or wxGUI. Requires GRASS 8.x and Python 3. The shared library `d_style_core.py`
is installed alongside each module and has no non-standard dependencies (PyYAML
is optional for YAML style specifications).

ENVI ``color table`` (768 bytes) and ``class lookup`` (interleaved RGB triples)
are distinct layouts and must be selected with **format=**. Real ENVI 5.6.2
GUI testing showed a cross-software detail: the ENVI GUI reads ``color table``
as 256 interleaved ``R,G,B`` triples, while GDAL's ENVI driver and the ENVI
Task Engine read the same keyword as planar ``R[0..255],G[0..255],B[0..255]``
(IDL ``(3, 256)`` column-major). Therefore:

- Use **format=envi_class_lookup** for the canonical ``.dat``/``.hdr`` pair:
  ENVI 5.6.2 Task Engine loads all 256/256 entries exactly and GDAL's ENVI
  driver parses it as a raster colour table; the GUI shows greyscale for
  ``ENVI Standard`` files with this field.
- Use **format=envi_gui_color_table** to write a GUI-facing header fragment
  (interleaved ``color table``) when the goal is direct visual display inside
  ENVI 5.6 GUI; a planar ``color table`` renders as near-white speckles there.

On import, a 256-entry ``color table`` is treated as a continuous ramp while a
shorter ``class lookup`` or ``.clr`` is kept discrete so original pixel values
and ``class names`` labels survive round trips. UTF-8 BOM-prefixed headers and
colour maps are accepted. In-application verification has been performed in
GeoScene Pro 6.1 / ArcGIS Pro 11.5 (trial licence; development verification
only and not cited as thesis evidence).

## SEE ALSO

*[d.rast](https://grass.osgeo.org/grass-stable/manuals/d.rast.html)*,
*[d.style.qml](https://grass.osgeo.org/grass-stable/manuals/d.style.qml.html)*,
*[d.style.raster](https://grass.osgeo.org/grass-stable/manuals/d.style.raster.html)*,
*[g.extension](https://grass.osgeo.org/grass-stable/manuals/g.extension.html)*,
*[r.colors](https://grass.osgeo.org/grass-stable/manuals/r.colors.html)*,
*[r.colors.palette](https://grass.osgeo.org/grass-stable/manuals/r.colors.palette.html)*

## AUTHOR

Xu Jian (徐健), Gannan Normal University (赣南师范大学); Advisor: Wang Dehui (王德辉)
