"""End-to-end verification of m.webmap.export inside a real GRASS 8.6 session."""

import json
import subprocess
import sys
from pathlib import Path

import grass.script as gs

MODULE = Path(sys.argv[1]).resolve()
OUT = Path(sys.argv[2]).resolve()

# 1. Create synthetic vector + raster data in EPSG:3857
gs.run_command(
    "g.region", n=5000000, s=4900000, w=1000000, e=1100000, res=2000, flags="a"
)
gs.run_command(
    "r.mapcalc",
    expression="elevation = 100 + row() * 2 + col() / 10.0",
    overwrite=True,
)
gs.run_command("r.colors", map="elevation", color="elevation")

points = "\n".join(
    "{},{},{},{}".format(
        1000000 + i * 20000,
        4900000 + i * 15000,
        chr(64 + i),
        100 + i * 25,
    )
    for i in range(1, 20)
)
gs.write_command(
    "v.in.ascii",
    input="-",
    format="point",
    separator="comma",
    columns="x double precision,y double precision,name varchar(30),elev_m double precision",
    output="stations",
    stdin=points,
    overwrite=True,
)
gs.run_command("v.colors", map="stations", color="viridis", column="elev_m")
print("SETUP OK: elevation (raster), stations (vector) with color tables", flush=True)

# 2. Run the addon through its normal GRASS parameter parser
cases = [
    ("leaflet", "no", OUT / "leaflet"),
    ("openlayers", "yes", OUT / "openlayers"),
]
for engine, embed, target in cases:
    cmd = [
        sys.executable,
        str(MODULE),
        "vectors=stations",
        "rasters=elevation",
        "output=" + str(target),
        "title=E2E {}".format(engine),
        "engine=" + engine,
        "basemap=osm",
        "popup_fields=all",
        "embed=" + embed,
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    print("CASE {} embed={} rc={}".format(engine, embed, result.returncode), flush=True)
    if result.stdout.strip():
        print("  stdout:", result.stdout.strip()[:400], flush=True)
    if result.stderr.strip():
        print("  stderr:", result.stderr.strip()[:600], flush=True)
    if result.returncode != 0:
        sys.exit(1)
    index = target / "index.html"
    style = target / "style.json"
    assert index.exists()
    assert index.stat().st_size > 1000
    assert style.exists()
    meta = json.loads(style.read_text(encoding="utf-8"))
    assert len(meta["layers"]) == 2
    vlayer = [x for x in meta["layers"] if x["type"] == "vector"][0]
    rlayer = [x for x in meta["layers"] if x["type"] == "raster"][0]
    assert len(vlayer["color_rules"]) > 0, "vector color rules lost"
    assert len(rlayer["color_rules"]) > 0, "raster color rules lost"
    assert len(rlayer["bounds"]) == 2
    assert 8 < rlayer["bounds"][0][1] < 10, "reprojection to WGS84 failed"
    assert (target / "data" / "stations.geojson").exists() or embed == "yes"
    assert (target / "data" / "elevation.png").exists()
    if embed == "yes":
        vdata = vlayer["data"]
        assert not (target / "data" / "stations.geojson").exists(), (
            "stale GeoJSON left behind"
        )
    else:
        vdata = json.loads(
            (target / "data" / "stations.geojson").read_text(encoding="utf-8")
        )
    assert len(vdata["features"]) == 19
    lon, lat = vdata["features"][0]["geometry"]["coordinates"]
    assert 8 < lon < 10, "vector longitude reprojection failed"
    assert 40 < lat < 41, "vector latitude reprojection failed"
    print(
        "  VERIFIED: vector color rules={}, raster color rules={}, "
        "raster bounds={}, index.html={} bytes".format(
            len(vlayer["color_rules"]),
            len(rlayer["color_rules"]),
            rlayer["bounds"],
            index.stat().st_size,
        ),
        flush=True,
    )

print("E2E ALL PASSED", flush=True)
