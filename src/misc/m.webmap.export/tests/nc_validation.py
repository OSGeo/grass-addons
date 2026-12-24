"""Full functional verification of m.webmap.export on the official NC sample dataset."""

import json
import re
import sys
from pathlib import Path

import grass.script as gs

OUT = Path(sys.argv[1]).resolve()

CASES = [
    {
        "name": "01_leaflet_full",
        "vectors": "roadsmajor,hospitals,urbanarea",
        "rasters": "elevation",
        "engine": "leaflet",
        "basemap": "osm",
        "popup_fields": "all",
        "embed": "no",
        "title": "NC Sample - Leaflet Full",
        "attribution": "North Carolina sample dataset (CC BY-SA)",
    },
    {
        "name": "02_openlayers_embed",
        "vectors": "roadsmajor,hospitals",
        "rasters": "elevation,landclass96",
        "engine": "openlayers",
        "basemap": "cartodb",
        "popup_fields": "cat",
        "embed": "yes",
        "title": "NC Sample - OpenLayers Embedded",
    },
    {
        "name": "03_nobasemap_nopopup",
        "vectors": "boundary_county",
        "rasters": "landclass96",
        "engine": "leaflet",
        "basemap": "none",
        "popup_fields": "none",
        "embed": "no",
    },
    {
        "name": "04_vector_only",
        "vectors": "hospitals",
        "engine": "openlayers",
        "basemap": "osm",
        "popup_fields": "cat",
        "embed": "no",
    },
    {
        "name": "05_raster_only",
        "rasters": "elevation",
        "engine": "leaflet",
        "basemap": "cartodb",
        "embed": "yes",
    },
]


def first_coord(coords):
    """Return the first (x, y) pair from arbitrarily nested GeoJSON coordinates."""
    while (
        isinstance(coords, list) and coords and not isinstance(coords[0], (int, float))
    ):
        coords = coords[0]
    return coords[0], coords[1]


print(
    "PROJECT:",
    gs.read_command("g.proj", flags="p").strip().splitlines()[:3],
    flush=True,
)
print(
    "VECTORS:",
    gs.read_command("g.list", type="vector", mapset="PERMANENT").strip().split()[:15],
    flush=True,
)
print(
    "RASTERS:",
    gs.read_command("g.list", type="raster", mapset="PERMANENT").strip().split()[:15],
    flush=True,
)

for case in CASES:
    target = OUT / case["name"]
    params = {k: v for k, v in case.items() if k != "name"}
    params["output"] = str(target)
    gs.run_command("m.webmap.export", **params)
    index = target / "index.html"
    style = target / "style.json"
    assert index.exists(), "missing index.html"
    assert index.stat().st_size > 2000, "index.html too small"
    assert style.exists(), "missing style.json"
    meta = json.loads(style.read_text(encoding="utf-8"))
    html = index.read_text(encoding="utf-8")
    expected_layers = (
        len(case.get("vectors", "").split(",")) if case.get("vectors") else 0
    )
    expected_layers += (
        len(case.get("rasters", "").split(",")) if case.get("rasters") else 0
    )
    assert len(meta["layers"]) == expected_layers, "layer count mismatch"
    assert meta["engine"] == case.get("engine", "leaflet")
    cfg_match = re.search(r"const CFG = (\{.*?\});", html, re.DOTALL)
    assert cfg_match, "CFG missing in HTML"
    cfg = json.loads(cfg_match.group(1))
    assert cfg["basemap"] == case.get("basemap", "osm")
    assert cfg["popup_fields"] == case.get("popup_fields", "all")
    expected_lib = "leaflet" if case.get("engine", "leaflet") == "leaflet" else "ol.js"
    assert expected_lib in html.lower(), "frontend library missing"
    if case.get("basemap") == "none":
        assert "'none'" in html
    for layer in meta["layers"]:
        if layer["type"] == "vector":
            vdata = (
                layer["data"]
                if isinstance(layer["data"], dict)
                else json.loads((target / layer["data"]).read_text(encoding="utf-8"))
            )
            coords = vdata["features"][0]["geometry"]["coordinates"]
            lon, lat = first_coord(coords)
            assert -85 < lon < -75, f"vector longitude reprojection failed: {lon}"
            assert 33 < lat < 37, f"vector latitude reprojection failed: {lat}"
            assert len(vdata["features"]) > 0
        else:
            b = layer["bounds"]
            assert 33 < b[0][0] < 37, f"raster south failed: {b}"
            assert -85 < b[0][1] < -75, f"raster west failed: {b}"
            assert 33 < b[1][0] < 37, f"raster north failed: {b}"
            assert -85 < b[1][1] < -75, f"raster east failed: {b}"
            assert (target / "data" / (layer["name"] + ".png")).exists()
        if case.get("embed") == "yes" and layer["type"] == "vector":
            assert not (target / "data" / (layer["name"] + ".geojson")).exists(), (
                "stale geojson"
            )
    print(
        "PASS {}: layers={} engine={} basemap={} embed={} index={}B".format(
            case["name"],
            len(meta["layers"]),
            meta["engine"],
            cfg["basemap"],
            case.get("embed", "no"),
            index.stat().st_size,
        ),
        flush=True,
    )

print("NC VALIDATION ALL PASSED", flush=True)
