## DESCRIPTION

**i.rsprep.suite** is a single, unified GRASS GIS module for full-chain optical
remote-sensing preprocessing. Six internal Python libraries and 50 controlled
sensor configurations are shipped with the module; use **steps=** to restrict
the chain when only a subset of steps is needed.

The caller supplies only raw data and a result directory. The module performs
CRS adaptation (creating a temporary GRASS Location when projections differ),
controlled scene discovery across 12 data-source groups (49 presets, 3 generic
fallbacks and 386 aliases), radiometric calibration, cloud/shadow/snow QA,
geometric correction, APDA water vapour and DDV AOT retrieval, 6S/MODTRAN-style
physical atmospheric correction, cirrus and optional adjacency handling,
topographic correction, pan-sharpening, mosaicking, and research-grade lossless
float32 GeoTIFF export with 25 scientific metadata tags and QA reports.

## NOTES

Optional Python dependencies are **NumPy**, **SciPy** and **rasterio**
(Python >= 3.9). GRASS provides NumPy; install the remaining packages in the
GRASS Python environment with:

```sh
pip install numpy scipy rasterio
```

These packages are imported only after the GRASS parser interface is
initialized, so `--help` and `--interface-description` work even when they are
missing. When a required package is absent during execution, the module stops
with an explicit installation hint.

**quality=fast|standard|research** (default **research**) selects the precision
and delivery profile. **outputs=both|geotiff|grass** (default **both**) selects
delivery targets. **target_crs=session|source|EPSG:xxxx** controls the
projection of delivered GeoTIFFs. Missing DEM, pan, RPC, QA band or metadata
never aborts the run; every fallback is recorded in the provenance JSON and
`manifest.json` in the output directory. All QA, provenance and quality reports
are written directly into the delivery directory, leaving the working
directory untouched.

## EXAMPLES

Run the full zero-touch chain on a Sentinel-2 SAFE product inside a GRASS
session, delivering research-grade float32 GeoTIFFs and GRASS rasters:

```sh
grass ~/grassdata/nc_spm_08_grass7/PERMANENT --exec \
  i.rsprep.suite input=/data/S2A_MSIL1C_20240823T025925_T50RNU/ \
  output=/results/scene01 quality=research outputs=both
```

Preview the automatic sensor/provenance plan without processing pixels:

```sh
i.rsprep.suite -d input=/data/S2A_MSIL1C_20240823T025925_T50RNU/ \
  output=/results/scene01
```

Deliver GeoTIFF only in a specific UTM zone with bilinear reprojection:

```sh
i.rsprep.suite input=/data/scene.tif output=/results/out \
  target_crs=EPSG:32650 resampling=bilinear outputs=geotiff
```

## REFERENCES

- Vermote, E. F., Tanre, D., Deuze, J. L., Herman, M., & Morcette, J.-J. (1997).
  Second simulation of the satellite signal in the solar spectrum, 6S: An
  overview. *IEEE Transactions on Geoscience and Remote Sensing*, 35(3),
  675-686.
- Berk, A., Anderson, G. P., Acharya, P. K., et al. (1998). MODTRAN4 radiative
  transfer modeling for atmospheric correction. *SPIE Proceedings*, 3481,
  348-353.
- Kaufman, Y. J., Tanre, D., & Boucher, O. (1997). A satellite view of aerosols
  in the climate system. *Nature*, 388, 215-223.
- Bernstein, L. S., Adler-Golden, S. M., Richtsmeier, S. C., et al. (2012).
  Quick Atmospheric Correction (QUAC) for visible and near-infrared spectra.
  *SPIE Proceedings*, 8390, 83900C.
- Muller-Wilm, U., Louis, J., Richter, R., Gascon, F., & Niezette, M. (2019).
  Sentinel-2 Level 2A prototype processor: Algorithm and validation.
  *IEEE Journal of Selected Topics in Applied Earth Observations and Remote
  Sensing*, 12(6), 2029-2039.

## SEE ALSO

*[i.atcorr](i.atcorr.md), [r.in.gdal](r.in.gdal.md), [r.proj](r.proj.md)*

## AUTHORS

LanQi - School of Gannan Normal University

Associate Professor Wang Dehui from Gannan Normal University

Acknowledgement: Thanks to Associate Professor Wang Dehui from Gannan Normal
University for the guidance of this work.

Copyright (C) 2026 LanQi (School of Gannan Normal University）. Version 1.0.0.
SPDX-License-Identifier: GPL-2.0-or-later (see LICENSE).
