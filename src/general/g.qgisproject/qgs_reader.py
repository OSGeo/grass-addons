"""Tolerant QGIS ``.qgs`` / ``.qgz`` project reader (standard library only)."""

from __future__ import annotations

import os
import posixpath
import re
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from compat import Version, detect_qgis_version, normalize_qgis_v1_renderer

__all__ = ["QgsLayerData", "QgsProjectData", "read_qgs_xml", "parse_qgs_project"]

# Real QGIS 3.x GRASS provider URIs (verified against QGIS 3.44.14):
#   raster (grassraster): <gisdbase>/<location>/<mapset>/cellhd/<raster>
#   vector (grass):       <gisdbase>/<location>/<mapset>/<map>/<field>_<geometry>
# The vector URI is logical: "vector/" is a physical mapset directory and is NOT
# part of the provider URI. The physical form and the old shorthand are still
# accepted so that projects produced by older tools remain readable.
GRASS_DATASOURCE = re.compile(
    r"^(?P<db>.+?)[/\\](?P<location>[^/\\]+)[/\\](?P<mapset>[^/\\]+)[/\\]"
    r"(?:(?P<cellhd>cellhd)[/\\](?P<raster_map>[^/\\]+)"
    r"|(?P<vector_dir>vector)[/\\](?P<vector_map>[^/\\]+)(?:[/\\][^/\\]+)?"
    r"|(?P<logical_map>[^/\\]+)[/\\](?P<layer>\d+_(?:point|line|polygon|area|face)"
    r"|topo_(?:point|line|node))"
    r"|(?P<kind>vector|raster)[/\\](?P<legacy_map>[^/\\]+))$",
    re.IGNORECASE,
)


class QgsParseError(ValueError):
    """Malformed or unsupported QGIS project file."""


@dataclass
class QgsLayerData:
    name: str
    layer_type: str  # 'vector' | 'raster' | other
    datasource: str
    raw_datasource: str
    provider: str
    authid: str = ""
    layer_id: str = ""
    geometry_type: str = ""
    renderer: Optional[ET.Element] = None
    opacity: int = 100
    checked: bool = True
    warnings: List[str] = field(default_factory=list)
    # Populated when provider == 'grass' and datasource matches GRASS layout
    grass_db: str = ""
    grass_location: str = ""
    grass_mapset: str = ""
    grass_kind: str = ""
    grass_map: str = ""

    @property
    def is_grass(self) -> bool:
        return bool(self.grass_db and self.grass_location and self.grass_mapset and self.grass_map)


@dataclass
class QgsProjectData:
    version: Optional[Version]
    filename: str
    authid: str
    extent: Optional[Tuple[float, float, float, float]]
    layers: List[QgsLayerData]
    warnings: List[str] = field(default_factory=list)


def read_qgs_xml(path: str) -> Tuple[str, str]:
    """Return ``(qgs_xml, project_dir)`` for a ``.qgs`` or ``.qgz`` file."""
    abs_path = os.path.abspath(path)
    base_dir = os.path.dirname(abs_path)
    if abs_path.lower().endswith(".qgz"):
        with zipfile.ZipFile(abs_path) as archive:
            candidates = [n for n in archive.namelist() if n.lower().endswith(".qgs")]
            if not candidates:
                raise QgsParseError(f".qgz 内未找到 .qgs 文件: {path}")
            stem = os.path.splitext(os.path.basename(abs_path))[0].lower()
            preferred = next((n for n in candidates
                              if os.path.splitext(os.path.basename(n))[0].lower() == stem),
                             candidates[0])
            return archive.read(preferred).decode("utf-8", errors="replace"), base_dir
    with open(abs_path, "r", encoding="utf-8-sig", errors="replace") as handle:
        return handle.read(), base_dir


def _resolve_datasource(raw: str, base_dir: str, project_paths_relative: bool) -> str:
    if not raw:
        return ""
    cleaned = raw.replace("\\", "/")
    # Absolute POSIX path, UNC-like root, or Windows drive path: keep as-is
    if cleaned.startswith("/") or re.match(r"^[A-Za-z]:/", cleaned):
        return cleaned
    if base_dir and (project_paths_relative or cleaned.startswith(("./", "../"))):
        if base_dir.startswith("/"):
            return posixpath.normpath(posixpath.join(base_dir.replace("\\", "/"), cleaned))
        return os.path.normpath(os.path.join(base_dir, cleaned)).replace("\\", "/")
    return cleaned


def _parse_extent(root: ET.Element) -> Optional[Tuple[float, float, float, float]]:
    node = root.find("mapcanvas/extent")
    if node is None:
        return None
    try:
        return (
            float(node.findtext("xmin", "0")),
            float(node.findtext("ymin", "0")),
            float(node.findtext("xmax", "0")),
            float(node.findtext("ymax", "0")),
        )
    except (TypeError, ValueError):
        return None


def _tree_layer_order(root: ET.Element) -> List[str]:
    """Collect layer IDs in QGIS layer-tree order (top of panel first)."""
    order: List[str] = []
    groups = root.findall("layer-tree-group") or root.findall("legend")
    for group in groups:
        for elem in group.iter():
            if elem.tag in ("layer-tree-layer", "layer"):
                lid = elem.get("id")
                if lid and lid not in order:
                    order.append(lid)
    return order


def _grass_fields(provider: str, datasource: str) -> Dict[str, str]:
    if provider.lower() not in ("grass", "grassraster", ""):
        return {}
    m = GRASS_DATASOURCE.search(datasource.replace("\\", "/"))
    if not m:
        return {}
    if m.group("cellhd"):
        kind, map_name = "raster", m.group("raster_map")
    elif m.group("vector_dir"):
        kind, map_name = "vector", m.group("vector_map")
    elif m.group("logical_map"):
        kind, map_name = "vector", m.group("logical_map")
    else:
        kind, map_name = m.group("kind").lower(), m.group("legacy_map")
    return {
        "grass_db": m.group("db").rstrip("/"),
        "grass_location": m.group("location"),
        "grass_mapset": m.group("mapset"),
        "grass_kind": kind,
        "grass_map": map_name.split("/")[0],
    }


def parse_qgs_project(xml_text: str, filename: str = "") -> QgsProjectData:
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise QgsParseError(f"无法解析 .qgs XML: {exc}") from exc

    version = detect_qgis_version(xml_text)
    warnings: List[str] = []
    authid = ((root.findtext("projectCrs/authid") or "")
              or (root.findtext("projectCRS/authid") or "")).strip()
    extent = _parse_extent(root)
    if filename and filename.startswith("/"):
        base_dir = os.path.dirname(filename)
    else:
        base_dir = os.path.dirname(os.path.abspath(filename)) if filename else ""
    abs_prop = root.findtext("properties/Paths/Absolute")
    paths_relative = (abs_prop or "").strip().lower() in ("false", "0")

    container = root.find("projectlayers") or root.find("maplayers") or root
    by_id: Dict[str, QgsLayerData] = {}
    raw_layers: List[QgsLayerData] = []
    for node in container.findall("maplayer"):
        ltype = node.get("type", "")
        name = (node.findtext("layername") or "").strip()
        raw_ds = (node.findtext("datasource") or "").strip()
        provider = (node.findtext("provider") or "").strip()
        ds = _resolve_datasource(raw_ds, base_dir, paths_relative)
        layer_warnings: List[str] = []

        renderer = node.find("renderer-v2")
        if renderer is None and node.find("pipe") is not None:
            # Real QGIS raster layers store <rasterrenderer> inside <pipe>
            renderer = node.find("pipe")
        if renderer is None and node.find("renderer") is not None:
            renderer = normalize_qgis_v1_renderer(node.find("renderer"))
            layer_warnings.append("QGIS v1 渲染器已自动升级解析")

        opacity = 100
        try:
            opacity = max(0, min(100, int(round(float(node.get("opacity", "1")) * 100))))
        except ValueError:
            pass

        grass_info = _grass_fields(provider, ds)
        if provider.lower() in ("grass", "grassraster") and not grass_info:
            layer_warnings.append(
                "GRASS 图层数据源不符合 QGIS 实际格式 "
                "(栅格 .../cellhd/<map>，矢量 .../<map>/<field>_<geometry>)")

        layer = QgsLayerData(
            name=name, layer_type=ltype, datasource=ds, raw_datasource=raw_ds,
            provider=provider, authid=(node.findtext("srs/authid") or "").strip(),
            layer_id=(node.findtext("id") or "").strip(),
            geometry_type=(node.findtext("geometryType") or "").strip(),
            renderer=renderer, opacity=opacity,
            checked=(node.get("checked", "Qt::Checked") != "Qt::Unchecked"),
            warnings=layer_warnings, **grass_info,
        )
        raw_layers.append(layer)
        if layer.layer_id:
            by_id[layer.layer_id] = layer

    order = _tree_layer_order(root)
    ordered: List[QgsLayerData] = [by_id[lid] for lid in order if lid in by_id]
    seen = {id(x) for x in ordered}
    ordered.extend(x for x in raw_layers if id(x) not in seen)
    warnings.append(f"共读取 {len(ordered)} 个图层；绘制顺序按 {'图层树' if order else 'projectlayers'} 还原")

    return QgsProjectData(version=version, filename=filename, authid=authid,
                          extent=extent, layers=ordered, warnings=warnings)
