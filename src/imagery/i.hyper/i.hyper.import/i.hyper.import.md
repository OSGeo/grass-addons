## DESCRIPTION

*i.hyper.import* imports hyperspectral imagery into a 3D raster map
(`raster_3d`).

The module reads supported hyperspectral products and converts their
spectral bands into a single 3D raster map. The vertical (*z*) dimension
of the 3D raster represents the spectral dimension, where each cell
(*voxel*) contains a radiance or reflectance value for a specific spatial
position (*x, y*) and spectral band index.

*i.hyper.import* is part of the **i.hyper** module family designed for
hyperspectral data import, processing, and analysis in GRASS. It is
typically used in combination with
[i.hyper.preproc](i.hyper.preproc.md),
[i.hyper.explore](i.hyper.explore.md),
[i.hyper.composite](i.hyper.composite.md), and
[i.hyper.export](i.hyper.export.md).

The module currently supports the following hyperspectral products:

- **PRISMA** -- PRecursore IperSpettrale della Missione Applicativa
  (ASI)
- **EnMAP** -- Environmental Mapping and Analysis Program (DLR / GFZ)
- **Tanager** -- Planet Labs hyperspectral mission
- **ENVI** -- any ENVI-labelled cube (`.bsq`, `.bil`, `.bip`) described by
  a plain text `.hdr` header, whatever the sensor

During import, the appropriate product library from `i_hyper_lib` is
automatically loaded (for example, `enmap`, `prisma`, or `tanager`).
Metadata are parsed, bands are validated, and the resulting 3D raster
map is created with band metadata (**wavelength**, **FWHM**, **validity**)
and scene radiometric metadata (**radiometric_quantity**,
**radiometric_units**).

The metadata are used by other *i.hyper.\** modules. If metadata writing
fails, the raster import reports a warning because downstream *i.hyper*
modules require `hyper.json`.

The resulting `raster_3d` map can be analysed with standard GRASS 3D
raster tools (`r3.mapcalc`, `r3.stats`, `r3.univar`) or processed
further with the *i.hyper* suite of modules.

## NOTES

### Supported products and values

| Product | Input layout | Output values |
| --- | --- | --- |
| EnMAP L1B | Separate VNIR and SWIR `.TIF` or `.BSQ` images | At-sensor radiance in `W/m^2/sr/nm` |
| EnMAP L1C | Merged `.TIF` or `.BSQ` image | At-sensor radiance in `W/m^2/sr/nm` |
| EnMAP L2A | Merged `.TIF` or `.BSQ` image | Surface reflectance, unitless |
| PRISMA L1 | HDF-EOS5 VNIR and SWIR cubes | TOA radiance in `W/(m^2 sr um)` |
| PRISMA L2C/L2D | HDF-EOS5 VNIR and SWIR cubes | Surface reflectance, unitless |
| Tanager BASIC/ORTHO | HDF5 SWATHS or GRIDS product | Surface reflectance when available, otherwise TOA radiance |
| Generic `envi` | ENVI `.hdr` header with a `.bsq`, `.bil` or `.bip` cube | Values as stored in the file; the header `reflectance scale factor` is recorded, not applied |
| Native `ihyper` | Gzip-compressed native archive | Archived 3D raster and metadata unchanged |

PAN data are not imported from PRISMA products. Tanager bands are sorted
by wavelength. EnMAP and PRISMA require calibration metadata; import stops
instead of assigning physical units to uncalibrated values when required
calibration is missing or invalid.

EnMAP applies the per-band XML conversion
`value = DN * GainOfBand + OffsetOfBand`. PRISMA L1 applies
`radiance = DN / scale_factor`. PRISMA L2C/L2D applies
`reflectance = minimum + DN * (maximum - minimum) / 65535`. Tanager float
values are imported without radiometric rescaling.

### Spatial handling

| Product | Spatial handling | GRASS project requirement |
| --- | --- | --- |
| EnMAP L1B | Separate detectors are converted to north-up images and combined in native sensor geometry; the result is not map-projected or orthorectified | Only XY location (sensor geometry cannot be imported into a map-projected location) |
| EnMAP L1C/L2A | Existing product map grid is used directly | Project CRS must match the EnMAP image CRS |
| PRISMA L1/L2C | Per-pixel latitude/longitude is transformed to the current project CRS and assigned to an importer-derived grid using nearest-cell assignment | Current project CRS is the target CRS |
| PRISMA L2D | Existing product grid is used directly | Project CRS must match the PRISMA product CRS |
| Tanager BASIC | Per-pixel latitude/longitude is projected onto the `Planet_Ortho_Framing` grid using bilinear forward assignment | Project CRS must match the framing EPSG |
| Tanager ORTHO | Existing product grid is used directly | Project CRS must match the product EPSG |
| Generic `envi` | North-up grid declared by the header `map info` field is used directly | Project CRS must match the CRS declared in the header; XY project when the header has no `map info` |

Products in local/sensor geometry (EnMAP L1B) are supported only in an
`XY` location (created with `grass -c XY`). Import into a map-projected
location will fail with an error.

The importer does not generally reproject already gridded products into a
different GRASS project CRS. Use the `-p` flag to check the product CRS
before import and create or select a matching GRASS project. CRS
compatibility is not checked for all direct-grid imports, so a mismatch may
produce an incorrectly located map.
PRISMA nearest-cell assignment can leave unassigned cells as NULL. Tanager
BASIC uses a limited local gap fill when SciPy is available; remaining
unvisited or nodata cells stay NULL.

### Generic ENVI import (`product=envi`)

`product=envi` imports any hyperspectral cube that comes with an ENVI
header, with no sensor-specific assumption. Either the `.hdr` or the
binary file may be given as `input`; the other one is found next to it
(the binary is expected as the header name without `.hdr`, or with a
`.bsq`, `.bil`, `.bip`, `.img`, `.dat`, `.raw` or `.bin` suffix).

The header is the only source of information. These keys are read:

| Header key | Use |
| --- | --- |
| `samples`, `lines`, `bands` | Cube dimensions; required |
| `data type` | Cell type (1, 2, 3, 4, 5, 12, 13, 14, 15; complex types are rejected) |
| `interleave` | `BSQ`, `BIL` or `BIP` |
| `byte order` | 0 = little endian, 1 = big endian |
| `header offset` | Bytes skipped before the first cell |
| `map info` | North-up map grid (tie point, pixel size, UTM zone, datum) |
| `coordinate system string` | CRS of the output, reported as an EPSG code when it can be identified |
| `wavelength`, `wavelength units` | Band centres, converted to nanometres |
| `fwhm` | Band widths, converted to nanometres |
| `bbl` | Bad band list, written as band validity |
| `band names`, `sensor type`, `description`, `acquisition time` | Metadata only |
| `reflectance scale factor` | Recorded in the metadata, **not** applied |
| `data ignore value`, `background` | Candidate NULL values |

Values are imported exactly as stored. When the header declares a
`reflectance scale factor`, the cube keeps the scaled integers and the
factor is written to `extended_metadata.radiometry.scale_factor`; divide
the cube by it with *r3.mapcalc* if physical reflectance is needed.

The `data ignore value` of the header is set to NULL. Further values,
such as a PARGE/ATCOR `background` of -1, are set to NULL only when they
are listed in the `nodata` option, for example `nodata=15000,-1`;
`nodata=none` imports every value as data. Each value after the first
costs one extra pass over the cube.

A band-sequential cube with no header offset is streamed straight into
the 3D raster by *r3.in.bin*, so cubes far larger than the available
memory import without an intermediate copy. BIL, BIP and offset cubes are
read band by band through a memory-mapped view of the file. Note that the
output 3D raster is a float map: a 16-bit input cube needs twice its own
size on disk.

Writing a large cube also needs a usable 3D tile cache. The RASTER3D
library fills a cube one *z* slice at a time while a tile spans several
depths, so a whole layer of tiles in *x* and *y* stays live; the library
defaults (`RASTER3D_DEFAULT_CACHE_SIZE` of 1000 tiles, capped again by a
`RASTER3D_MAX_CACHE_SIZE` of 16 MB) hold a fraction of a percent of that
layer on a large map, and every tile is then compressed, evicted, re-read
and decompressed once per tile row of every slice. The module therefore
sets both variables to one layer of tiles, bounded by half of the
available memory, and warns when a layer still does not fit. Set either
variable yourself to override it.

A rotated `map info` grid is rejected; resample such a product to a
north-up grid before importing it. A header without `map info` describes
a cube in sensor geometry, which can only be imported into an XY project.

### Band validity

Only bands retained by product-specific filtering are added to the output
cube. EnMAP uses wavelength metadata, expected channel lists, and available
valid-pixel statistics. PRISMA applies its wavelength flags before import.
Tanager removes bands without any finite pixels after nodata masking.
Generic ENVI import uses the header bad band list (`bbl`) when it is
present and keeps all bands otherwise.

The `-p` flag prints dataset spatial reference information together with
*i.hyper.import* behavior and GRASS project requirements, then exits
without importing.

Imported cubes preserve the full physical spectral axis. Bands rejected by the
provider or containing no usable data are written as all-NULL slices and marked
as invalid in `bands.validity`. Consequently, `bands.count` always matches the
output cube depth, while `bands.count_valid` records the number of usable bands.

The `-u` flag updates the computational region to match the imported 3D
raster after a successful import. Without `-u`, the original region is
restored after import.

Imported datasets are written with metadata key `derived=false`. Datasets
produced later by processing modules (for example *i.hyper.preproc*) are
written as `derived=true`.

Extended metadata are written under unified branches
(`extended_metadata.acquisition`, `geometry`, `radiometry`, `atmosphere`,
`quality`, `processing`, `uncertainty`) and product-native provenance
branches (`extended_metadata.enmap`, `prisma`, `tanager`). Unified and
product-native keys may contain the same value when a unified key is
derived directly from a source product key.

Composite channels use the nearest retained wavelengths and are created only
when *composites* or *composites_custom* is specified. *composites_custom*
must contain exactly three wavelengths. Temporary rasters are removed after a
successful import.

During import, *i.hyper.import* temporarily adjusts the computational
region to match the input data, ensuring consistent alignment between
imported bands. On successful completion, the previous region is restored
unless `-u` is used.

*i.hyper.import* can also restore hyperspectral data directly from a
native GRASS archive with `product=ihyper`. The input must be a
gzip-compressed tar archive containing a valid `manifest.json`; its filename
suffix is not significant. Native archives are unpacked into the current
mapset and restore the native `raster_3d`, `hyper.json`, and manifest-listed
composite support files. The archived map name is restored as-is, `output`
and other processing options are ignored, and restore fails if that 3D map
already exists in the current mapset.

## EXAMPLES

::: code

    # EnMAP example for a product in UTM Zone 32N. Use the CRS reported
    # for your own product when creating the GRASS project.
    grass -c EPSG:32632 -e ~/grassdata/hyper_32N

    # Initialize and enter the new project (PERMANENT Mapset)
    grass ~/grassdata/hyper_32N/PERMANENT
:::

::: code

    # Inspect a PRISMA L2D product's CRS and spatial information before import
    i.hyper.import -p input=/data/PRISMA.he5 product=prisma

    # PRISMA L2D example
    i.hyper.import input=/data/PRISMA.he5 \
                   product=prisma \
                   output=prisma \
                   composites='rgb,cir,swir_agriculture,swir_geology'

    # Console output:
    Importing product: PRISMA
    Loading floating point  data with 4  bytes ...  (1254x1222x234)
    Created 3D raster map with all bands: prisma (234 bands).
    Generated composite raster: prisma_rgb
    Generated composite raster: prisma_cir
    Generated composite raster: prisma_swir_agriculture
    Generated composite raster: prisma_swir_geology
    (Fri Nov  5 13:12:00 2025) Command finished (1 min 23 sec)
:::

:::::::::: {align="center" style="margin: 10px"}
::: {align="center" style="margin: 10px"}
![PRISMA SWIR-geology composite example](import_example.jpg){width="600"
height="600" border="0"}\
*Figure: PRISMA SWIR-geology composite generated with i.hyper.import*\
[*Data source: PRISMA Product © Italian Space Agency (ASI), used under
ASI License to Use.*]{.small}
:::
::::::::::

::: code

    # Import an EnMAP L2A product and create RGB and CIR composites
    i.hyper.import input=/data/EnMAP_data_folder/ \
                   product=enmap \
                   output=enmap \
                   composites='cir,swir_agriculture' \
                   composites_custom='650,1650,2200'
:::

::::::: {align="center" style="margin: 10px"}
::: {align="center" style="margin: 10px"}
![EnMAP SWIR-agriculture composite
example](import_example2.jpg){width="600" height="600" border="0"}\
*Figure: EnMAP SWIR-agriculture composite generated with
i.hyper.import*\
[*Data source: Copyright © 2012-2025 EnMAP at Earth Observation Center
EOC of DLR.*]{.small}
:::
:::::::

::: code

    # Tanager BASIC radiance example
    i.hyper.import input=/data/Tanager.h5 \
                   product=tanager \
                   output=tanager \
                   composites='rgb'
:::

:::: {align="center" style="margin: 10px"}
::: {align="center" style="margin: 10px"}
![Tanager-1 RGB composite example](import_example3.jpg){width="600"
height="600" border="0"}\
*Figure: Tanager-1 RGB composite generated with i.hyper.import*\
[*Data source: Planet Labs - Open Data, CC-BY-4.0.*]{.small}
:::
::::

::: code

    # Inspect a generic ENVI cube before import: CRS, extent and grid
    i.hyper.import -p input=/data/airborne_cube.hdr product=envi

    # Console output:
    SRID: EPSG:32631
    west: 500000.000000
    south: 4800000.000000
    east: 500300.000000
    north: 4800240.000000
    rows: 240
    cols: 300
    ewres: 1.000000
    nsres: 1.000000
    Layout: grid

    # Import the cube, with the ATCOR background value set to NULL as well
    i.hyper.import input=/data/airborne_cube.bsq \
                   product=envi \
                   output=airborne \
                   nodata=15000,-1 \
                   composites='rgb,swir_geology'
:::

::: code

    # Restore a native hyperspectral archive into the current mapset
    i.hyper.import input=/data/hyperspectral_data.ihyper \
                   product=ihyper \
                   output=ignored_name
:::

For native archive restore, the archived map name is restored as-is and
the `output` option is ignored.

## SEE ALSO

[EnMAP Example Data
Products](https://www.enmap.org/data_tools/exampledata/), Tanager Core
Imagery,
[i.hyper.preproc](i.hyper.preproc.md),
[i.hyper.metadata](i.hyper.metadata.md),
[i.hyper.explore](i.hyper.explore.md),
[i.hyper.composite](i.hyper.composite.md),
[i.hyper.export](i.hyper.export.md),
[r3.stats](https://grass.osgeo.org/grass-stable/manuals/r3.stats.html),
[r3.univar](https://grass.osgeo.org/grass-stable/manuals/r3.univar.html)

## DEPENDENCIES

- **NumPy** -- Core numerical operations and array manipulation.
- **h5py** -- Interface for reading and writing `.h5` (HDF5)
  hyperspectral data products such as PRISMA and Tanager.
- **pyproj** -- Coordinate reference system and geospatial
  transformation library.
- **Rasterio** -- EnMAP raster and band metadata access.
- **GDAL command-line tools** -- `gdalwarp` for EnMAP L1B north-up
  preprocessing.
- **SciPy** -- Optional local geometric-gap filling for Tanager BASIC
  products.
- **GDAL Python bindings** (`osgeo.osr`) -- Optional identification of the
  EPSG code of an ENVI `coordinate system string`; without them the CRS is
  derived from the header `map info` field.

## AUTHORS

Alen Mangafić and Tomaž Žagar, Geodetic Institute of Slovenia
