#!/usr/bin/env python3
############################################################################
#
# MODULE:       m.webmap.export
# AUTHOR(S):    李东哲 (Dongzhe Li) <2912133411@qq.com>
# AFFILIATION:  赣南师范大学地理与环境规划学院
# ADVISOR(S):   王德辉 (Dehui Wang)
# PURPOSE:      Export GRASS GIS vector and raster maps to a standalone
#               interactive Leaflet or OpenLayers web map
# COPYRIGHT:    (C) 2026 by the GRASS GIS Development Team
#
#               This program is free software under the GNU General Public
#               License (>=v2). Read the file LICENSE that comes with this
#               distribution for details.
#
############################################################################
#
# REQUIREMENTS:  GRASS GIS 8.x, GDAL/OGR (bundled with GRASS)
# NOTES:         This module is designed for submission to OSGeo/grass-addons
#                (branch grass8) under src/misc/m.webmap.export/.
#
############################################################################

"""Export GRASS GIS maps to standalone Leaflet / OpenLayers web maps.

The module reads GRASS vector maps via ``v.out.ogr`` (GeoJSON), raster maps
via ``r.out.gdal`` (PNG), and their color tables via ``r.colors.out`` /
``v.colors.out`` (JSON), then writes a self-contained HTML directory with a
layer switcher, legends, attribute popups and optional online basemaps.

A ``--demo`` mode generates a synthetic sample map without a running GRASS
session, which is useful for continuous integration and documentation.
"""

# %module
# % description: Exports GRASS GIS vector and raster maps to a standalone Leaflet or OpenLayers web map.
# % keyword: misc
# % keyword: web map
# % keyword: leaflet
# % keyword: openlayers
# % keyword: geojson
# %end
# %option
# % key: vectors
# % type: string
# % description: Names of vector maps to export (comma-separated)
# % required: no
# % multiple: yes
# % guisection: Input
# %end
# %option
# % key: rasters
# % type: string
# % description: Names of raster maps to export (comma-separated)
# % required: no
# % multiple: yes
# % guisection: Input
# %end
# %option
# % key: output
# % type: string
# % description: Output directory for the generated web map
# % required: yes
# % gisprompt: new,dir,dir
# % guisection: Output
# %end
# %option
# % key: engine
# % type: string
# % options: leaflet,openlayers
# % answer: leaflet
# % description: Web mapping library used by the generated page
# % guisection: Output
# %end
# %option
# % key: title
# % type: string
# % description: Title shown in the page header
# % answer: GRASS GIS Web Map
# % guisection: Output
# %end
# %option
# % key: basemap
# % type: string
# % options: osm,cartodb,none
# % answer: osm
# % description: Online basemap to include
# % guisection: Appearance
# %end
# %option
# % key: popup_fields
# % type: string
# % description: Attribute fields shown in popups (all, none, or comma-separated names)
# % answer: all
# % guisection: Appearance
# %end
# %option
# % key: embed
# % type: string
# % options: yes,no
# % answer: no
# % description: Embed vector GeoJSON directly into index.html
# % guisection: Output
# %end
# %option
# % key: attribution
# % type: string
# % description: Custom attribution string shown in the header
# % guisection: Appearance
# %end

import argparse
import html
import json
import math
import os
import shutil
import subprocess
import sys
from pathlib import Path

try:
    import grass.script as gs
except ImportError:
    gs = None


MODULE_NAME = "m.webmap.export"
VERSION = "1.0.0"

DEFAULT_VECTOR_COLORS = {
    "point": "#d95f02",
    "line": "#1b9e77",
    "area": "#7570b3",
    "unknown": "#377eb8",
}

BASEMAPS = {
    "osm": {
        "title": "OpenStreetMap",
        "url": "https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png",
        "subdomains": "abc",
        "attribution": "&copy; OpenStreetMap contributors",
        "maxZoom": 19,
    },
    "cartodb": {
        "title": "CartoDB Positron",
        "url": "https://{s}.basemaps.cartocdn.com/light_all/{z}/{x}/{y}{r}.png",
        "subdomains": "abcd",
        "attribution": "&copy; OpenStreetMap contributors &copy; CARTO",
        "maxZoom": 20,
    },
    "none": None,
}


# ---------------------------------------------------------------------------
# Color rule helpers
# ---------------------------------------------------------------------------


def normalize_color_rules(raw):
    """Normalize JSON color rules from r.colors.out / v.colors.out.

    Accepts ``{"table": [{"value": ..., "color": "#rrggbb"}, ...]}`` or a
    plain list of such dicts. Returns a sorted list of numeric stops, plus
    categorical (string-valued) stops kept separately.
    """
    if not raw:
        return []
    if isinstance(raw, dict):
        table = raw.get("table", [])
    elif isinstance(raw, list):
        table = raw
    else:
        return []

    numeric, categorical = [], []
    for entry in table:
        if not isinstance(entry, dict) or "color" not in entry or "value" not in entry:
            continue
        value, color = entry["value"], entry["color"]
        if not isinstance(color, str) or not color.startswith("#"):
            continue
        try:
            numeric.append({"value": float(value), "color": color.lower()})
        except (TypeError, ValueError):
            categorical.append({"value": str(value), "color": color.lower()})
    numeric.sort(key=lambda item: item["value"])
    return numeric + categorical


def hex_to_rgb(value):
    value = value.lstrip("#")
    if len(value) == 3:
        value = "".join(ch * 2 for ch in value)
    return tuple(int(value[i : i + 2], 16) for i in (0, 2, 4))


def rgb_to_hex(rgb):
    return "#{:02x}{:02x}{:02x}".format(*(max(0, min(255, int(round(c)))) for c in rgb))


def color_for_value(rules, value):
    """Return a hex color for *value* using exact match or linear interpolation."""
    if not rules or value is None:
        return None
    numeric = [r for r in rules if isinstance(r["value"], float)]
    categorical = [r for r in rules if isinstance(r["value"], str)]
    for item in categorical:
        if item["value"] == str(value):
            return item["color"]
    if not numeric:
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if num <= numeric[0]["value"]:
        return numeric[0]["color"]
    if num >= numeric[-1]["value"]:
        return numeric[-1]["color"]
    for i in range(len(numeric) - 1):
        left, right = numeric[i], numeric[i + 1]
        lo, hi = left["value"], right["value"]
        if lo <= num <= hi:
            t = 0.0 if hi == lo else (num - lo) / (hi - lo)
            c1, c2 = hex_to_rgb(left["color"]), hex_to_rgb(right["color"])
            return rgb_to_hex(
                tuple(a + (b - a) * t for a, b in zip(c1, c2, strict=True))
            )
    return numeric[-1]["color"]


def legend_from_rules(rules, label, min_value=None, max_value=None):
    """Turn color rules into a renderable legend descriptor."""
    numeric = [r for r in rules if isinstance(r["value"], float)]
    categorical = [r for r in rules if isinstance(r["value"], str)]
    if categorical:
        return {
            "type": "discrete",
            "label": label,
            "items": [{"label": r["value"], "color": r["color"]} for r in categorical],
        }
    if numeric:
        stops = []
        for item in numeric:
            stops.append(
                {"label": format_number(item["value"]), "color": item["color"]}
            )
        return {
            "type": "gradient",
            "label": label,
            "min": format_number(
                min_value if min_value is not None else numeric[0]["value"]
            ),
            "max": format_number(
                max_value if max_value is not None else numeric[-1]["value"]
            ),
            "items": stops,
        }
    return None


def format_number(value):
    try:
        num = float(value)
    except (TypeError, ValueError):
        return str(value)
    if abs(num - round(num)) < 1e-9:
        return str(int(round(num)))
    return "{:.4g}".format(num)


# ---------------------------------------------------------------------------
# CRS reprojection (GeoJSON geometry coordinates -> EPSG:4326)
# ---------------------------------------------------------------------------


def make_transformer(source_wkt):
    """Return a function (x, y) -> (lon, lat), or None if unavailable."""
    if not source_wkt:
        return None
    try:
        from osgeo import osr  # GDAL Python bindings ship with GRASS GIS
    except ImportError:
        osr = None
    if osr is not None:
        try:
            src = osr.SpatialReference()
            src.ImportFromWkt(source_wkt)
            dst = osr.SpatialReference()
            dst.ImportFromEPSG(4326)
            if hasattr(src, "SetAxisMappingStrategy"):
                src.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
                dst.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
            transform = osr.CoordinateTransformation(src, dst)

            def transform_osr(x, y):
                lon, lat, _ = transform.TransformPoint(x, y)
                return lon, lat

            return transform_osr
        except Exception:
            pass
    try:
        from pyproj import Transformer

        transform = Transformer.from_crs(source_wkt, "EPSG:4326", always_xy=True)

        def transform_pyproj(x, y):
            return transform.transform(x, y)

        return transform_pyproj
    except Exception:
        return None


def walk_coordinates(coords, func):
    """Recursively apply *func* to coordinate pairs in a GeoJSON geometry."""
    if not coords:
        return coords
    if isinstance(coords[0], (int, float)):
        return list(func(coords[0], coords[1])) + list(coords[2:])
    return [walk_coordinates(item, func) for item in coords]


def reproject_geojson(data, transformer):
    """Reproject all geometries of a GeoJSON FeatureCollection to WGS84."""
    if transformer is None or not isinstance(data, dict):
        return data
    result = json.loads(json.dumps(data))
    features = result.get("features", [])
    for feature in features:
        geom = feature.get("geometry")
        if geom and "coordinates" in geom:
            geom["coordinates"] = walk_coordinates(geom["coordinates"], transformer)
    return result


def reproject_bounds(bounds, transformer):
    """Reproject [[south, west], [north, east]] to WGS84, densifying edges."""
    if transformer is None:
        return bounds
    south, west = bounds[0]
    north, east = bounds[1]
    corners = []
    steps = 8
    for i in range(steps + 1):
        x = west + (east - west) * i / steps
        corners.append(transformer(x, south))
    for i in range(steps + 1):
        y = south + (north - south) * i / steps
        corners.append(transformer(east, y))
    for i in range(steps + 1):
        x = east - (east - west) * i / steps
        corners.append(transformer(x, north))
    for i in range(steps + 1):
        y = north - (north - south) * i / steps
        corners.append(transformer(west, y))
    lons = [p[0] for p in corners]
    lats = [p[1] for p in corners]
    return [[min(lats), min(lons)], [max(lats), max(lons)]]


# ---------------------------------------------------------------------------
# HTML builders
# ---------------------------------------------------------------------------


def safe_json(obj):
    """Serialize JSON safely for embedding inside a <script> tag."""
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).replace(
        "</", "<\\/"
    )


def build_legend_html(layers):
    parts = []
    for layer in layers:
        legend = layer.get("legend")
        if not legend:
            continue
        parts.append(
            '<div class="legend-block"><div class="legend-title">{}</div>'.format(
                html.escape(str(legend.get("label") or layer.get("title", "")))
            )
        )
        if legend.get("type") == "gradient":
            colors = ", ".join(item["color"] for item in legend.get("items", []))
            parts.append(
                '<div class="legend-gradient" style="background:linear-gradient(to right,{})"></div>'
                '<div class="legend-range"><span>{}</span><span>{}</span></div>'.format(
                    colors,
                    html.escape(str(legend.get("min", ""))),
                    html.escape(str(legend.get("max", ""))),
                )
            )
        elif legend.get("type") == "discrete":
            for item in legend.get("items", []):
                parts.append(
                    '<div class="legend-item"><span class="swatch" style="background:{}"></span>'
                    "<span>{}</span></div>".format(
                        html.escape(str(item["color"])), html.escape(str(item["label"]))
                    )
                )
        else:
            color = legend.get("color", DEFAULT_VECTOR_COLORS["unknown"])
            parts.append(
                '<div class="legend-item"><span class="swatch" style="background:{}"></span>'
                "<span>{}</span></div>".format(
                    html.escape(str(color)), html.escape(str(layer.get("title", "")))
                )
            )
        parts.append("</div>")
    return "\n".join(parts)


def common_css(config):
    return """
    html, body { margin: 0; padding: 0; height: 100%; font-family: system-ui, -apple-system, "Segoe UI", sans-serif; }
    #header { position: absolute; top: 0; left: 0; right: 0; z-index: 900;
              background: rgba(255,255,255,0.94); border-bottom: 1px solid #d8dee4;
              padding: 10px 16px; display: flex; align-items: baseline; gap: 12px; }
    #header h1 { margin: 0; font-size: 16px; font-weight: 600; color: #1f2937; }
    #header .sub { font-size: 12px; color: #6b7280; }
    #map { position: absolute; top: 46px; bottom: 0; width: 100%; }
    #legend { position: absolute; bottom: 20px; left: 20px; z-index: 800;
              background: rgba(255,255,255,0.95); border: 1px solid #d8dee4;
              border-radius: 6px; padding: 10px 12px; max-width: 260px; max-height: 45%;
              overflow-y: auto; font-size: 12px; color: #374151; }
    .legend-block { margin-bottom: 10px; }
    .legend-block:last-child { margin-bottom: 0; }
    .legend-title { font-weight: 600; margin-bottom: 5px; }
    .legend-item { display: flex; align-items: center; gap: 7px; margin: 3px 0; }
    .swatch { display: inline-block; width: 13px; height: 13px; border-radius: 2px;
              border: 1px solid rgba(0,0,0,0.18); flex: none; }
    .legend-gradient { height: 12px; border-radius: 2px; border: 1px solid rgba(0,0,0,0.15); }
    .legend-range { display: flex; justify-content: space-between; margin-top: 3px; font-size: 11px; }
    .ol-popup { position: absolute; background: white; padding: 10px 12px;
                border: 1px solid #d8dee4; border-radius: 6px; box-shadow: 0 1px 4px rgba(0,0,0,0.15);
                font-size: 12px; max-width: 280px; }
    .ol-popup table { border-collapse: collapse; }
    .ol-popup th, .ol-popup td { text-align: left; padding: 2px 8px 2px 0; vertical-align: top; }
    .ol-popup th { color: #6b7280; font-weight: 500; }
    """


def compute_view(layers):
    """Compute initial center/zoom from layer bounds (WGS84)."""
    lats, lons = [], []
    for layer in layers:
        bounds = layer.get("bounds")
        if not bounds and isinstance(layer.get("data"), dict):
            for feature in layer.get("data", {}).get("features", []):
                geom = feature.get("geometry") or {}
                if geom.get("type") == "Point":
                    x, y = geom.get("coordinates", [None, None])[:2]
                    if x is not None:
                        lons.append(x)
                        lats.append(y)
        if bounds:
            lats.extend([bounds[0][0], bounds[1][0]])
            lons.extend([bounds[0][1], bounds[1][1]])
    if not lats or not lons:
        return [0.0, 0.0], 2, [[-60, -180], [80, 180]]
    south, north, west, east = min(lats), max(lats), min(lons), max(lons)
    center = [(south + north) / 2.0, (west + east) / 2.0]
    span = max(north - south, east - west, 0.001)
    zoom = max(1, min(14, int(math.log2(360.0 / span))))
    return (
        [round(center[0], 5), round(center[1], 5)],
        zoom,
        [[south, west], [north, east]],
    )


def build_leaflet_html(config, layers):
    center, zoom, _ = compute_view(layers)
    payload = {
        "basemap": config.get("basemap", "osm"),
        "attribution": config.get("attribution", "GRASS GIS | m.webmap.export"),
        "popup_fields": config.get("popup_fields", "all"),
        "layers": layers,
        "center": center,
        "zoom": zoom,
    }
    legend = build_legend_html(layers)
    return """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css">
<style>{css}</style>
</head>
<body>
<div id="header"><h1>{title}</h1><span class="sub">Exported with GRASS GIS {module} v{version}</span></div>
<div id="map"></div>
<div id="legend">{legend}</div>
<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
<script>
const CFG = {cfg};
const map = L.map('map', {{ preferCanvas: true }}).setView(CFG.center, CFG.zoom);
const baseLayers = {{}};
const base = CFG.basemap === 'osm'
  ? L.tileLayer('https://{{s}}.tile.openstreetmap.org/{{z}}/{{x}}/{{y}}.png',
      {{ maxZoom: 19, attribution: '&copy; OpenStreetMap contributors' }})
  : CFG.basemap === 'cartodb'
  ? L.tileLayer('https://{{s}}.basemaps.cartocdn.com/light_all/{{z}}/{{x}}/{{y}}{{r}}.png',
      {{ maxZoom: 20, attribution: '&copy; OpenStreetMap contributors &copy; CARTO' }})
  : null;
if (base) {{ base.addTo(map); baseLayers['Basemap'] = base; }}

function hexToRgb(h) {{
  h = h.replace('#','');
  if (h.length === 3) h = h.split('').map(c => c+c).join('');
  return [parseInt(h.slice(0,2),16), parseInt(h.slice(2,4),16), parseInt(h.slice(4,6),16)];
}}
function rgbToHex(rgb) {{
  return '#' + rgb.map(c => Math.max(0, Math.min(255, Math.round(c))).toString(16).padStart(2,'0')).join('');
}}
function colorFor(rules, value) {{
  if (!rules || !rules.length || value === null || value === undefined) return null;
  const nums = rules.filter(r => typeof r.value === 'number').sort((a,b) => a.value - b.value);
  const cats = rules.filter(r => typeof r.value === 'string');
  for (const c of cats) if (c.value === String(value)) return c.color;
  const v = Number(value);
  if (!nums.length || isNaN(v)) return null;
  if (v <= nums[0].value) return nums[0].color;
  if (v >= nums[nums.length-1].value) return nums[nums.length-1].color;
  for (let i = 0; i < nums.length - 1; i++) {{
    const a = nums[i], b = nums[i+1];
    if (v >= a.value && v <= b.value) {{
      const t = b.value === a.value ? 0 : (v - a.value) / (b.value - a.value);
      const c1 = hexToRgb(a.color), c2 = hexToRgb(b.color);
      return rgbToHex(c1.map((c,j) => c + (c2[j]-c) * t));
    }}
  }}
  return nums[nums.length-1].color;
}}
function featureColor(layer, feature) {{
  const prop = feature.properties || {{}};
  if (layer.color_rules && layer.color_rules.length) {{
    const column = layer.color_column;
    const val = column ? prop[column] : prop.cat;
    const c = colorFor(layer.color_rules, val);
    if (c) return c;
  }}
  return layer.default_color;
}}
function escapeHtml(s) {{
  return String(s).replace(/[&<>"']/g, c => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[c]));
}}
function popupHtml(layer, props) {{
  let fields = CFG.popup_fields;
  let keys = fields === 'none' ? [] : Object.keys(props || {{}});
  if (Array.isArray(fields)) keys = keys.filter(k => fields.includes(k));
  if (!keys.length) return null;
  let rows = keys.map(k => '<tr><th>' + escapeHtml(k) + '</th><td>' + escapeHtml(props[k]) + '</td></tr>').join('');
  return '<div style="font-weight:600;margin-bottom:6px">' + escapeHtml(layer.title) + '</div><table>' + rows + '</table>';
}}
function styleFor(layer, feature) {{
  const color = featureColor(layer, feature);
  const type = (feature.geometry && feature.geometry.type) || '';
  const isLine = type.includes('LineString');
  const isPoint = type.includes('Point');
  return isPoint
    ? {{ radius: 6, fillColor: color, color: '#222', weight: 1, fillOpacity: 0.9 }}
    : {{ color: color, weight: isLine ? 3 : 2, fillColor: color, fillOpacity: isLine ? 0 : 0.35 }};
}}
const overlays = {{}};
let bounds = null;
CFG.layers.forEach(function(layer) {{
  let item = null;
  if (layer.type === 'vector' && layer.data) {{
    item = L.geoJSON(layer.data, {{
      style: f => styleFor(layer, f),
      pointToLayer: (f, latlng) => L.circleMarker(latlng, styleFor(layer, f)),
      onEachFeature: (f, l) => {{
        const content = popupHtml(layer, f.properties);
        if (content) l.bindPopup(content);
      }}
    }});
    const b = item.getBounds();
    if (b && b.isValid()) bounds = bounds ? bounds.extend(b) : b;
  }} else if (layer.type === 'raster' && layer.url && layer.bounds) {{
    item = L.imageOverlay(layer.url, layer.bounds, {{ opacity: layer.opacity || 0.85 }});
    bounds = bounds ? bounds.extend(layer.bounds) : L.latLngBounds(layer.bounds);
  }}
  if (item) {{ item.addTo(map); overlays[layer.title] = item; }}
}});
if (bounds && bounds.isValid()) map.fitBounds(bounds, {{ padding: [24, 24], maxZoom: 15 }});
L.control.layers(baseLayers, overlays, {{ collapsed: false, position: 'topright' }}).addTo(map);
L.control.scale().addTo(map);
document.getElementById('header').insertAdjacentHTML('beforeend',
  '<span class="sub">' + escapeHtml(CFG.attribution) + '</span>');
</script>
</body>
</html>
""".format(
        title=html.escape(str(config.get("title", "GRASS GIS Web Map"))),
        css=common_css(config),
        legend=legend,
        cfg=safe_json(payload),
        module=MODULE_NAME,
        version=VERSION,
    )


def build_openlayers_html(config, layers):
    center, zoom, _ = compute_view(layers)
    payload = {
        "basemap": config.get("basemap", "osm"),
        "attribution": config.get("attribution", "GRASS GIS | m.webmap.export"),
        "popup_fields": config.get("popup_fields", "all"),
        "layers": layers,
        "center": center,
        "zoom": zoom,
    }
    legend = build_legend_html(layers)
    return """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/ol@10.6.1/ol.css">
<style>{css}</style>
</head>
<body>
<div id="header"><h1>{title}</h1><span class="sub">Exported with GRASS GIS {module} v{version}</span></div>
<div id="map"></div>
<div id="legend">{legend}</div>
<div id="popup" class="ol-popup" style="display:none"></div>
<script src="https://cdn.jsdelivr.net/npm/ol@10.6.1/dist/ol.js"></script>
<script>
const CFG = {cfg};
function hexToRgb(h) {{
  h = h.replace('#','');
  if (h.length === 3) h = h.split('').map(c => c+c).join('');
  return [parseInt(h.slice(0,2),16), parseInt(h.slice(2,4),16), parseInt(h.slice(4,6),16)];
}}
function rgbToHex(rgb) {{
  return '#' + rgb.map(c => Math.max(0, Math.min(255, Math.round(c))).toString(16).padStart(2,'0')).join('');
}}
function colorFor(rules, value) {{
  if (!rules || !rules.length || value === null || value === undefined) return null;
  const nums = rules.filter(r => typeof r.value === 'number').sort((a,b) => a.value - b.value);
  const cats = rules.filter(r => typeof r.value === 'string');
  for (const c of cats) if (c.value === String(value)) return c.color;
  const v = Number(value);
  if (!nums.length || isNaN(v)) return null;
  if (v <= nums[0].value) return nums[0].color;
  if (v >= nums[nums.length-1].value) return nums[nums.length-1].color;
  for (let i = 0; i < nums.length - 1; i++) {{
    const a = nums[i], b = nums[i+1];
    if (v >= a.value && v <= b.value) {{
      const t = b.value === a.value ? 0 : (v - a.value) / (b.value - a.value);
      const c1 = hexToRgb(a.color), c2 = hexToRgb(b.color);
      return rgbToHex(c1.map((c,j) => c + (c2[j]-c) * t));
    }}
  }}
  return nums[nums.length-1].color;
}}
function featureColor(layer, feature) {{
  const prop = feature.getProperties();
  if (layer.color_rules && layer.color_rules.length) {{
    const c = colorFor(layer.color_rules, layer.color_column ? prop[layer.color_column] : prop.cat);
    if (c) return c;
  }}
  return layer.default_color;
}}
function escapeHtml(s) {{
  return String(s).replace(/[&<>"']/g, c => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[c]));
}}
function popupHtml(layer, props) {{
  let fields = CFG.popup_fields;
  let keys = fields === 'none' ? [] : Object.keys(props || {{}});
  if (Array.isArray(fields)) keys = keys.filter(k => fields.includes(k) && k !== 'geometry');
  if (!keys.length) return null;
  return '<div style="font-weight:600;margin-bottom:6px">' + escapeHtml(layer.title) + '</div><table>' +
    keys.map(k => '<tr><th>' + escapeHtml(k) + '</th><td>' + escapeHtml(props[k]) + '</td></tr>').join('') +
    '</table>';
}}
const olLayers = [];
let baseLayer = null;
if (CFG.basemap === 'osm') {{
  baseLayer = new ol.layer.Tile({{ source: new ol.source.OSM() }});
  olLayers.push(baseLayer);
}} else if (CFG.basemap === 'cartodb') {{
  baseLayer = new ol.layer.Tile({{ source: new ol.source.XYZ({{
    url: 'https://a.basemaps.cartocdn.com/light_all/{{z}}/{{x}}/{{y}}.png',
    attributions: '&copy; OpenStreetMap contributors &copy; CARTO'
  }}) }});
  olLayers.push(baseLayer);
}}
const view = new ol.View({{ center: ol.proj.fromLonLat(CFG.center), zoom: CFG.zoom }});
const map = new ol.Map({{ target: 'map', layers: olLayers, view: view }});
let extent = null;
CFG.layers.forEach(function(layer) {{
  let olLayer = null;
  if (layer.type === 'vector' && layer.data) {{
    const features = new ol.format.GeoJSON().readFeatures(layer.data, {{
      dataProjection: 'EPSG:4326', featureProjection: 'EPSG:3857'
    }});
    olLayer = new ol.layer.Vector({{
      source: new ol.source.Vector({{ features: features }}),
      style: function(f) {{
        const color = featureColor(layer, f);
        const isPoint = f.getGeometry().getType().includes('Point');
        const isLine = f.getGeometry().getType().includes('LineString');
        return new ol.style.Style({{
          stroke: new ol.style.Stroke({{ color: color, width: isLine ? 3 : 2 }}),
          fill: new ol.style.Fill({{ color: color + '59' }}),
          image: isPoint ? new ol.style.Circle({{
            radius: 6, fill: new ol.style.Fill({{ color: color }}),
            stroke: new ol.style.Stroke({{ color: '#222222', width: 1 }})
          }}) : undefined
        }});
      }}
    }});
    olLayer.getSource().getFeatures().forEach(f => {{
      const e = f.getGeometry().getExtent();
      extent = extent ? ol.extent.extend(extent, e) : e.slice();
    }});
  }} else if (layer.type === 'raster' && layer.url && layer.bounds) {{
    const b = layer.bounds;
    olLayer = new ol.layer.Image({{
      source: new ol.source.ImageStatic({{
        url: layer.url,
        imageExtent: ol.proj.transformExtent([b[0][1], b[0][0], b[1][1], b[1][0]], 'EPSG:4326', 'EPSG:3857'),
        projection: 'EPSG:3857'
      }}),
      opacity: layer.opacity || 0.85
    }});
    const e = ol.proj.transformExtent([b[0][1], b[0][0], b[1][1], b[1][0]], 'EPSG:4326', 'EPSG:3857');
    extent = extent ? ol.extent.extend(extent, e) : e.slice();
  }}
  if (olLayer) {{ olLayer.set('title', layer.title); olLayers.push(olLayer); }}
}});
if (extent) view.fit(extent, {{ padding: [30, 30, 30, 30], maxZoom: 15 }});
const popup = document.getElementById('popup');
const overlay = new ol.Overlay({{ element: popup, autoPan: true }});
map.addOverlay(overlay);
map.on('singleclick', function(evt) {{
  const feature = map.forEachFeatureAtPixel(evt.pixel, f => f);
  if (!feature) {{ popup.style.display = 'none'; return; }}
  const props = feature.getProperties();
  const layer = olLayers.find(l => l.getSource && l.getSource().getFeatures &&
    l.getSource().getFeatures().includes(feature));
  const layerCfg = CFG.layers.find(c => c.title === (layer && layer.get('title'))) || {{ title: 'Feature' }};
  const content = popupHtml(layerCfg, props);
  if (!content) {{ popup.style.display = 'none'; return; }}
  popup.innerHTML = content;
  popup.style.display = 'block';
  overlay.setPosition(evt.coordinate);
}});
const switcher = document.createElement('div');
switcher.style.cssText = 'position:absolute;top:60px;right:12px;z-index:800;background:rgba(255,255,255,.95);' +
  'border:1px solid #d8dee4;border-radius:6px;padding:8px 12px;font-size:12px;';
switcher.innerHTML = '<div style="font-weight:600;margin-bottom:5px">Layers</div>';
olLayers.forEach(function(l, idx) {{
  const label = document.createElement('label');
  label.style.cssText = 'display:flex;align-items:center;gap:6px;margin:3px 0;';
  const box = document.createElement('input');
  box.type = 'checkbox'; box.checked = true;
  box.onchange = () => l.setVisible(box.checked);
  label.appendChild(box);
  label.appendChild(document.createTextNode(l.get('title') || (idx === 0 ? 'Basemap' : 'Layer ' + idx)));
  switcher.appendChild(label);
}});
document.body.appendChild(switcher);
document.getElementById('header').insertAdjacentHTML('beforeend',
  '<span class="sub">' + escapeHtml(CFG.attribution) + '</span>');
</script>
</body>
</html>
""".format(
        title=html.escape(str(config.get("title", "GRASS GIS Web Map"))),
        css=common_css(config),
        legend=legend,
        cfg=safe_json(payload),
        module=MODULE_NAME,
        version=VERSION,
    )


def write_webmap(config, layers, output_dir):
    """Write the web map directory and return the path to index.html."""
    out = Path(output_dir)
    data_dir = out / "data"
    out.mkdir(parents=True, exist_ok=True)
    if not config.get("embed", True):
        data_dir.mkdir(parents=True, exist_ok=True)

    prepared = []
    for layer in layers:
        item = dict(layer)
        item["title"] = item.get("title") or item.get("name", "Layer")
        item.setdefault(
            "default_color", DEFAULT_VECTOR_COLORS.get(item.get("geometry", "unknown"))
        )
        item.setdefault("opacity", 0.85)
        item.setdefault("color_rules", [])
        if item.get("type") == "vector" and not config.get("embed", True):
            data_path = data_dir / (item["name"] + ".geojson")
            with open(data_path, "w", encoding="utf-8") as handle:
                json.dump(item["data"], handle, ensure_ascii=False)
            item["data"] = "data/" + data_path.name
        elif item.get("type") == "raster":
            if config.get("embed", True) and item.get("data_uri"):
                item["url"] = item["data_uri"]
            else:
                item["url"] = "data/" + Path(item.get("file", "")).name
        prepared.append(item)

    engine = config.get("engine", "leaflet")
    page = (
        build_leaflet_html(config, prepared)
        if engine == "leaflet"
        else build_openlayers_html(config, prepared)
    )
    index_path = out / "index.html"
    with open(index_path, "w", encoding="utf-8") as handle:
        handle.write(page)

    with open(out / "style.json", "w", encoding="utf-8") as handle:
        json.dump(
            {"version": VERSION, "engine": engine, "layers": prepared},
            handle,
            ensure_ascii=False,
            indent=2,
        )

    readme = [
        "# " + str(config.get("title", "GRASS GIS Web Map")),
        "",
        "Generated by GRASS GIS `{}` v{} ({} engine).".format(
            MODULE_NAME, VERSION, engine
        ),
        "",
        "Open `index.html` in a browser, or upload this directory to any static web host",
        "(GitHub Pages, Nginx, S3, etc.). No server-side runtime is required.",
        "",
        "External CDN resources:",
        "- Leaflet 1.9.4 (unpkg.com)"
        if engine == "leaflet"
        else "- OpenLayers 10.6.1 (cdn.jsdelivr.net)",
        "- Basemap tiles (if enabled)",
        "",
        "Attribution: " + str(config.get("attribution", "GRASS GIS")),
    ]
    with open(out / "README.md", "w", encoding="utf-8") as handle:
        handle.write("\n".join(readme) + "\n")
    return index_path


# ---------------------------------------------------------------------------
# GRASS GIS integration
# ---------------------------------------------------------------------------


def run_grass_command(module, **kwargs):
    if gs is None:
        raise RuntimeError("GRASS GIS Python bindings (grass.script) are not available")
    return gs.run_command(module, **kwargs)


def read_grass_command(module, **kwargs):
    if gs is None:
        raise RuntimeError("GRASS GIS Python bindings (grass.script) are not available")
    return gs.read_command(module, **kwargs)


def get_source_wkt():
    """Fetch the WKT of the current GRASS project CRS."""
    try:
        return read_grass_command("g.proj", flags="w").strip()
    except Exception:
        return None


def get_color_rules(module, map_name):
    try:
        raw = read_grass_command(
            module, map=map_name, format="json", color_format="hex"
        )
        return normalize_color_rules(json.loads(raw))
    except Exception:
        return []


def parse_key_values(text):
    result = {}
    for line in (text or "").splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            result[key.strip()] = value.strip()
    return result


def export_vector(map_name, config, transformer, target_dir):
    out_file = target_dir / "data" / (map_name + ".geojson")
    run_grass_command(
        "v.out.ogr",
        input=map_name,
        output=str(out_file),
        format="GeoJSON",
        overwrite=True,
        quiet=True,
    )
    with open(out_file, "r", encoding="utf-8") as handle:
        data = json.load(handle)
    data = reproject_geojson(data, transformer)
    # Keep the on-disk GeoJSON identical to the reprojected in-memory data
    with open(out_file, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False)

    info = parse_key_values(read_grass_command("v.info", flags="t", map=map_name))
    if info.get("areas") and int(float(info["areas"])) > 0:
        geometry = "area"
    elif info.get("lines") and int(float(info["lines"])) > 0:
        geometry = "line"
    elif info.get("points") and int(float(info["points"])) > 0:
        geometry = "point"
    else:
        geometry = "unknown"

    columns = []
    try:
        cols_text = read_grass_command("v.info", flags="c", map=map_name)
        columns = [
            line.split("|")[1].strip()
            for line in cols_text.splitlines()
            if "|" in line and not line.startswith("|")
        ]
    except Exception:
        pass

    fields = config.get("popup_fields", "all")
    if fields == "all":
        popup_fields = "all"
    elif fields == "none":
        popup_fields = "none"
    else:
        popup_fields = [f.strip() for f in fields.split(",") if f.strip()]

    rules = get_color_rules("v.colors.out", map_name)
    color_column = None
    if rules and columns:
        for candidate in columns:
            values = set()
            for feature in data.get("features", [])[:200]:
                val = (feature.get("properties") or {}).get(candidate)
                if val is not None:
                    values.add(val)
            if values and all(color_for_value(rules, v) is not None for v in values):
                color_column = candidate
                break

    layer = {
        "name": map_name,
        "title": map_name,
        "type": "vector",
        "geometry": geometry,
        "data": data,
        "popup_fields": popup_fields,
        "color_rules": rules,
        "color_column": color_column,
        "default_color": DEFAULT_VECTOR_COLORS[geometry],
    }
    if rules:
        layer["legend"] = legend_from_rules(
            rules, map_name + (" (" + color_column + ")" if color_column else "")
        )
    else:
        layer["legend"] = {
            "type": "simple",
            "label": map_name,
            "color": layer["default_color"],
        }
    return layer


def export_raster(map_name, config, transformer, target_dir):
    out_file = target_dir / "data" / (map_name + ".png")
    run_grass_command(
        "r.out.gdal",
        input=map_name,
        output=str(out_file),
        format="PNG",
        overwrite=True,
        quiet=True,
    )
    region = parse_key_values(read_grass_command("r.info", flags="g", map=map_name))
    bounds = [
        [float(region["south"]), float(region["west"])],
        [float(region["north"]), float(region["east"])],
    ]
    bounds = reproject_bounds(bounds, transformer)

    try:
        stats = parse_key_values(read_grass_command("r.info", flags="r", map=map_name))
        min_val, max_val = float(stats["min"]), float(stats["max"])
    except Exception:
        min_val = max_val = None

    rules = get_color_rules("r.colors.out", map_name)
    layer = {
        "name": map_name,
        "title": map_name,
        "type": "raster",
        "file": out_file.name,
        "bounds": bounds,
        "opacity": 0.85,
        "color_rules": rules,
        "legend": legend_from_rules(rules, map_name, min_val, max_val),
    }
    return layer


def export_from_grass(options, flags):
    target_dir = Path(options["output"]).expanduser().resolve()
    (target_dir / "data").mkdir(parents=True, exist_ok=True)

    config = {
        "title": options.get("title") or "GRASS GIS Web Map",
        "engine": options.get("engine") or "leaflet",
        "basemap": options.get("basemap") or "osm",
        "popup_fields": options.get("popup_fields") or "all",
        "embed": options.get("embed", "no") == "yes",
        "attribution": options.get("attribution")
        or "Generated with GRASS GIS " + MODULE_NAME,
    }
    transformer = make_transformer(get_source_wkt())
    if transformer is None and options.get("vectors"):
        gs.warning("Cannot load CRS transformation; GeoJSON will keep the project CRS")

    layers = []
    for name in [
        n.strip() for n in (options.get("rasters") or "").split(",") if n.strip()
    ]:
        layers.append(export_raster(name, config, transformer, target_dir))
    for name in [
        n.strip() for n in (options.get("vectors") or "").split(",") if n.strip()
    ]:
        layers.append(export_vector(name, config, transformer, target_dir))
    if not layers:
        raise ValueError("At least one of vectors= or rasters= must be specified")

    # Remove embedded vector files (and empty data/ directory) to avoid
    # shipping duplicate or unreferenced GeoJSON alongside index.html
    data_dir = target_dir / "data"
    if config["embed"] and data_dir.exists():
        for geojson in data_dir.glob("*.geojson"):
            geojson.unlink()
        if not any(data_dir.iterdir()):
            data_dir.rmdir()

    return write_webmap(config, layers, target_dir)


# ---------------------------------------------------------------------------
# Demo / self-test data (no GRASS session required)
# ---------------------------------------------------------------------------


def make_demo_layers():
    """Create synthetic GRASS-like layers for tests and documentation."""
    rivers = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {"cat": 1, "name": "North Fork", "order": 3},
                "geometry": {
                    "type": "LineString",
                    "coordinates": [
                        [116.20, 39.90],
                        [116.28, 39.96],
                        [116.36, 40.03],
                        [116.45, 40.08],
                    ],
                },
            },
            {
                "type": "Feature",
                "properties": {"cat": 2, "name": "South Creek", "order": 1},
                "geometry": {
                    "type": "LineString",
                    "coordinates": [
                        [116.22, 39.82],
                        [116.31, 39.88],
                        [116.42, 39.92],
                        [116.45, 40.08],
                    ],
                },
            },
        ],
    }
    stations = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {"cat": 1, "station": "Station A", "elev_m": 120},
                "geometry": {"type": "Point", "coordinates": [116.28, 39.96]},
            },
            {
                "type": "Feature",
                "properties": {"cat": 2, "station": "Station B", "elev_m": 340},
                "geometry": {"type": "Point", "coordinates": [116.36, 40.03]},
            },
            {
                "type": "Feature",
                "properties": {"cat": 3, "station": "Station C", "elev_m": 580},
                "geometry": {"type": "Point", "coordinates": [116.45, 40.08]},
            },
        ],
    }
    basins = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {"cat": 1, "basin": "Upper Basin", "area_km2": 42.6},
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [
                        [
                            [116.18, 39.80],
                            [116.47, 39.80],
                            [116.47, 40.12],
                            [116.18, 40.12],
                            [116.18, 39.80],
                        ]
                    ],
                },
            }
        ],
    }
    elev_rules = normalize_color_rules(
        {
            "table": [
                {"value": 100, "color": "#00bfbf"},
                {"value": 250, "color": "#00ff00"},
                {"value": 400, "color": "#ffff00"},
                {"value": 600, "color": "#ff7f00"},
            ]
        }
    )
    return [
        {
            "name": "elevation_dem",
            "title": "Elevation (m)",
            "type": "raster",
            "url": "",
            "bounds": [[39.80, 116.18], [40.12, 116.47]],
            "opacity": 0.45,
            "color_rules": elev_rules,
            "legend": legend_from_rules(elev_rules, "Elevation (m)", 100, 600),
        },
        {
            "name": "basins",
            "title": "Basins",
            "type": "vector",
            "geometry": "area",
            "data": basins,
            "popup_fields": "all",
            "color_rules": [],
            "default_color": "#7570b3",
            "legend": {"type": "simple", "label": "Basins", "color": "#7570b3"},
        },
        {
            "name": "rivers",
            "title": "Streams",
            "type": "vector",
            "geometry": "line",
            "data": rivers,
            "popup_fields": "all",
            "color_rules": [],
            "default_color": "#1b9e77",
            "legend": {"type": "simple", "label": "Streams", "color": "#1b9e77"},
        },
        {
            "name": "stations",
            "title": "Stations (elev_m)",
            "type": "vector",
            "geometry": "point",
            "data": stations,
            "popup_fields": "all",
            "color_rules": elev_rules,
            "color_column": "elev_m",
            "default_color": "#d95f02",
            "legend": legend_from_rules(elev_rules, "Station elevation (m)", 100, 600),
        },
    ]


def generate_demo(output_dir, engine="leaflet"):
    config = {
        "title": "GRASS GIS Sample Web Map (m.webmap.export)",
        "engine": engine,
        "basemap": "cartodb",
        "popup_fields": "all",
        "embed": True,
        "attribution": "Synthetic demo data | GRASS GIS m.webmap.export",
    }
    return write_webmap(config, make_demo_layers(), output_dir)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def standalone_parser():
    parser = argparse.ArgumentParser(
        prog=MODULE_NAME,
        description="Export GRASS GIS maps to Leaflet/OpenLayers web maps (standalone/demo mode)",
    )
    parser.add_argument(
        "--demo", metavar="DIR", help="Generate a synthetic demo web map in DIR"
    )
    parser.add_argument(
        "--engine", choices=["leaflet", "openlayers"], default="leaflet"
    )
    parser.add_argument("--test", action="store_true", help="Run built-in self tests")
    parser.add_argument("--version", action="version", version=VERSION)
    return parser


def main():
    argv = sys.argv[1:]
    if "--demo" in argv or "--test" in argv or gs is None:
        args = standalone_parser().parse_args(argv)
        if args.test:
            import unittest

            sys.path.insert(0, str(Path(__file__).resolve().parent / "tests"))
            suite = unittest.defaultTestLoader.discover(
                str(Path(__file__).resolve().parent / "tests"), pattern="test_*.py"
            )
            result = unittest.TextTestRunner(verbosity=2).run(suite)
            return 0 if result.wasSuccessful() else 1
        if args.demo:
            index = generate_demo(args.demo, args.engine)
            print("Demo web map written to: {}".format(index))
            return 0
        if gs is None:
            standalone_parser().error(
                "Not running inside GRASS GIS. Use --demo DIR or --test, "
                "or launch this module from a GRASS session / g.extension."
            )

    options, flags = gs.parser()
    index = export_from_grass(options, flags)
    print("Web map written to: {}".format(index))
    return 0


if __name__ == "__main__":
    sys.exit(main())
