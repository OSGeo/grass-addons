##############################################################################
# SPDX-FileCopyrightText: 2026 LanQi (School of Gannan Normal University)
# SPDX-FileCopyrightText: GRASS Development Team
# SPDX-License-Identifier: GPL-2.0-or-later
##############################################################################
"""Portable GeoTIFF test I/O: rasterio when available, GDAL bindings otherwise.

Official GRASS CI provides ``osgeo.gdal`` but not ``rasterio``; local developer
environments often have the opposite. This shim keeps the test suite runnable
in both without adding a hard dependency on either package.
"""

from __future__ import annotations

import os

import numpy as np

try:
    import rasterio
    from rasterio.crs import CRS
    from rasterio.transform import from_origin

    HAS_RASTERIO = True
except ImportError:  # pragma: no cover - official CI uses GDAL bindings
    rasterio = None
    CRS = None
    from_origin = None
    HAS_RASTERIO = False

try:
    from osgeo import gdal, osr

    HAS_GDAL = True
except ImportError:  # pragma: no cover
    gdal = None
    osr = None
    HAS_GDAL = False

if not HAS_RASTERIO and not HAS_GDAL:
    import pytest

    pytest.skip(
        "either rasterio or osgeo.gdal is required for raster tests",
        allow_module_level=True,
    )


class _Crs:
    """Minimal CRS facade exposing ``to_epsg()``."""

    def __init__(self, epsg):
        self._epsg = epsg

    def to_epsg(self):
        return self._epsg


class _GdalWriter:
    def __init__(
        self,
        path,
        height,
        width,
        count,
        dtype,
        crs,
        transform,
        nodata=None,
        compress=None,
        predictor=None,
    ):
        driver = gdal.GetDriverByName("GTiff")
        gdal_type = (
            gdal.GDT_Float32 if dtype in ("float32", np.float32) else gdal.GDT_Float64
        )
        self._ds = driver.Create(str(path), width, height, count, gdal_type)
        if self._ds is None:
            raise OSError("cannot create GeoTIFF: {}".format(path))
        self._ds.SetGeoTransform(transform)
        if crs is not None:
            srs = osr.SpatialReference()
            epsg = (
                crs.to_epsg()
                if hasattr(crs, "to_epsg")
                else int(str(crs).split(":")[-1])
            )
            srs.ImportFromEPSG(epsg)
            self._ds.SetProjection(srs.ExportToWkt())
        options = []
        if compress:
            options.append("COMPRESS=" + str(compress).upper())
        if predictor:
            options.append("PREDICTOR=" + str(predictor))
        if options:
            self._ds.SetMetadataItem("TIFFTAG_COMPRESSION", str(compress).upper())
        for band in range(1, count + 1):
            b = self._ds.GetRasterBand(band)
            if nodata is not None:
                b.SetNoDataValue(float(nodata))
            if compress:
                b.SetCompressionType(str(compress).upper())
                if predictor:
                    b.SetPredictor(int(predictor))

    def write(self, array, band):
        arr = np.asarray(array)
        self._ds.GetRasterBand(band).WriteArray(arr)

    def update_tags(self, band=None, **tags):
        target = self._ds.GetRasterBand(band) if band is not None else self._ds
        for key, value in tags.items():
            target.SetMetadataItem(str(key), str(value))

    def set_band_description(self, band, desc):
        self._ds.GetRasterBand(band).SetDescription(str(desc))

    def close(self):
        self._ds = None

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()


class _GdalReader:
    def __init__(self, path):
        self._ds = gdal.Open(str(path))
        if self._ds is None:
            raise OSError("cannot open GeoTIFF: {}".format(path))
        self.count = self._ds.RasterCount
        self.dtypes = tuple(
            "float32"
            if self._ds.GetRasterBand(b).DataType == gdal.GDT_Float32
            else "float64"
            for b in range(1, self.count + 1)
        )
        self.descriptions = tuple(
            self._ds.GetRasterBand(b).GetDescription() for b in range(1, self.count + 1)
        )
        self.compression = self._ds.GetRasterBand(1).GetCompressionType()
        proj = self._ds.GetProjection()
        epsg = None
        if proj:
            srs = osr.SpatialReference()
            if srs.ImportFromWkt(proj) == 0:
                srs.AutoIdentifyEPSG()
                epsg = srs.GetAuthorityCode(None)
                epsg = int(epsg) if epsg else None
        self.crs = _Crs(epsg)

    def read(self, band=1):
        return self._ds.GetRasterBand(band).ReadAsArray()

    def tags(self):
        return dict(self._ds.GetMetadata() or {})

    def close(self):
        self._ds = None

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()


def open_raster(path, mode="r", **kwargs):
    """Open a GeoTIFF with a rasterio-compatible subset of attributes."""
    if HAS_RASTERIO:
        return (
            rasterio.open(path, mode, **kwargs) if mode == "w" else rasterio.open(path)
        )
    if mode == "w":
        return _GdalWriter(
            path,
            height=kwargs["height"],
            width=kwargs["width"],
            count=kwargs["count"],
            dtype=kwargs.get("dtype", "float32"),
            crs=kwargs.get("crs"),
            transform=kwargs["transform"],
            nodata=kwargs.get("nodata"),
            compress=kwargs.get("compress"),
            predictor=kwargs.get("predictor"),
        )
    return _GdalReader(path)


def origin_transform(x, y, res):
    """Return a rasterio-style affine transform from upper-left origin."""
    if HAS_RASTERIO:
        return from_origin(x, y, res, res)
    return (x, res, 0.0, y, 0.0, -res)


def crs_from_epsg(code):
    if HAS_RASTERIO:
        return CRS.from_epsg(code)
    return _Crs(code)


def read_band(path, band=1):
    with open_raster(path) as src:
        return np.asarray(src.read(band))


def write_tif(
    path,
    arr,
    origin=(500000.0, 4500000.0),
    res=10.0,
    crs="EPSG:32633",
    nodata=-9999.0,
    desc="",
    tags=None,
    compress=None,
    predictor=None,
):
    """Write a single- or multi-band float32 GeoTIFF for tests."""
    arr = np.asarray(arr, dtype=np.float32)
    if arr.ndim == 2:
        arr = arr[None, ...]
    bands, height, width = arr.shape
    c = (
        crs
        if HAS_RASTERIO
        else (crs_from_epsg(int(str(crs).split(":")[-1])) if crs else None)
    )
    with open_raster(
        path,
        "w",
        driver="GTiff",
        height=height,
        width=width,
        count=bands,
        dtype="float32",
        transform=origin_transform(origin[0], origin[1], res),
        crs=c,
        nodata=nodata,
        compress=compress,
        predictor=predictor,
    ) as dst:
        for b in range(bands):
            dst.write(arr[b], b + 1)
            if desc:
                label = desc if bands == 1 else "{} {}".format(desc, b + 1)
                dst.set_band_description(b + 1, label)
            if tags:
                dst.update_tags(b + 1, **tags)
    return str(path)


def dataset_exists(path):
    return os.path.isfile(path)
