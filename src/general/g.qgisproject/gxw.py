"""GRASS wxGUI ``.gxw`` workspace reader/writer following ``grass-gxw.dtd``."""

from __future__ import annotations

import os
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from compat import infer_grass_generation, normalize_grass_legacy_params

__all__ = ["GxwLayer", "GxwWorkspace", "parse_gxw", "render_gxw",
           "validate_gxw", "grass_layer_datasource", "grass_vector_layer_name",
           "grass_vector_layer_candidates", "resolve_vector_layer_name"]


class GxwError(ValueError):
    """Invalid .gxw workspace."""


@dataclass
class GxwLayer:
    name: str
    layer_type: str
    checked: bool = True
    opacity: int = 100
    module: str = "d.vect"
    params: Dict[str, str] = field(default_factory=dict)
    flags: List[str] = field(default_factory=list)


@dataclass
class GxwWorkspace:
    session: Dict[str, str] = field(default_factory=dict)
    layers: List[GxwLayer] = field(default_factory=list)
    extent: Optional[Tuple[float, float, float, float]] = None
    epsg: Optional[str] = None
    projection_wkt: str = ""
    dim: str = ""
    view_mode: str = "2d"
    generation: str = "grass8"
    warnings: List[str] = field(default_factory=list)


def _text(node: Optional[ET.Element]) -> str:
    return (node.text or "").strip() if node is not None else ""


def _parse_params(task: Optional[ET.Element]) -> Tuple[str, Dict[str, str], List[str]]:
    if task is None:
        return "", {}, []
    params: Dict[str, str] = {}
    flags: List[str] = []
    for child in task:
        if child.tag == "flag":
            name = child.get("name", "")
            if name:
                flags.append(name if name.startswith("-") else "-" + name)
        elif child.tag == "parameter":
            val = child.find("value")
            params[child.get("name", "")] = _text(val)
    return task.get("name", ""), normalize_grass_legacy_params(params), flags


def parse_gxw(path_or_xml: str) -> GxwWorkspace:
    if os.path.isfile(path_or_xml):
        tree = ET.parse(path_or_xml)
        root = tree.getroot()
        with open(path_or_xml, "r", encoding="utf-8", errors="replace") as handle:
            raw = handle.read()
    else:
        raw = path_or_xml
        root = ET.fromstring(raw)

    generation = infer_grass_generation(raw)
    gxw = root.find("gxw") if root.tag == "grass-gxw" else root
    if gxw is None or gxw.tag != "gxw":
        raise GxwError("Missing <gxw> element in workspace")

    warnings: List[str] = []
    if generation == "grass7":
        warnings.append("检测到旧式 <gxw> 根结构（无 <grass-gxw> 包裹），按 GRASS 7 兼容读取")

    session_node = gxw.find("session")
    session = {tag: _text(session_node.find(tag))
               for tag in ("database", "location", "mapset")} if session_node is not None else {}

    ls_node = gxw.find("layer_manager")
    dim = ls_node.get("dim", "") if ls_node is not None else ""

    displays = gxw.findall("display")
    if not displays:
        return GxwWorkspace(session=session, dim=dim, generation=generation, warnings=warnings)
    if len(displays) > 1:
        warnings.append(f"工作空间含 {len(displays)} 个 display，仅处理第一个")
    disp = displays[0]

    extent = None
    raw_extent = disp.get("extent", "")
    if raw_extent:
        try:
            nums = [float(x) for x in raw_extent.split(",")]
            if len(nums) == 4:
                extent = (nums[0], nums[1], nums[2], nums[3])
        except ValueError:
            warnings.append(f"无法解析 display extent: {raw_extent}")

    proj = disp.find("projection")
    epsg = proj.get("epsg") or None if proj is not None else None
    wkt = _text(proj.find("value")) if proj is not None else ""

    layers: List[GxwLayer] = []

    def _walk(node: ET.Element) -> None:
        for child in node:
            if child.tag == "group":
                _walk(child)
            elif child.tag == "layer":
                task = child.find("task")
                module, params, flags = _parse_params(task)
                try:
                    opacity = int(float(child.get("opacity", "100")))
                except ValueError:
                    opacity = 100
                layers.append(GxwLayer(
                    name=child.get("name", ""),
                    layer_type=child.get("type", "raster"),
                    checked=child.get("checked", "1") != "0",
                    opacity=max(0, min(100, opacity)),
                    module=module, params=params, flags=flags,
                ))

    _walk(disp)
    return GxwWorkspace(
        session=session, layers=layers, extent=extent, epsg=epsg,
        projection_wkt=wkt, dim=dim,
        view_mode=disp.get("viewMode", "2d"),
        generation=generation, warnings=warnings,
    )


def _fmt_num(value: float) -> str:
    return f"{float(value):.6f}".rstrip("0").rstrip(".")


def render_gxw(workspace: GxwWorkspace) -> str:
    """Emit a DTD-valid ``.gxw`` document."""
    modern = workspace.generation == "grass8"
    root = ET.Element("grass-gxw") if modern else ET.Element("gxw")
    gxw = ET.SubElement(root, "gxw") if modern else root

    session = workspace.session
    if session and all(session.get(k) for k in ("database", "location", "mapset")):
        sess = ET.SubElement(gxw, "session")
        for tag in ("database", "location", "mapset"):
            ET.SubElement(sess, tag).text = session[tag]

    lm_attr = {"dim": workspace.dim} if workspace.dim else {}
    lm = ET.SubElement(gxw, "layer_manager", lm_attr)
    ET.SubElement(lm, "cwd")

    disp_attr = {"render": "1", "viewMode": workspace.view_mode}
    if workspace.extent and len(workspace.extent) == 4:
        disp_attr["extent"] = ",".join(_fmt_num(v) for v in workspace.extent)
    if workspace.dim:
        disp_attr["dim"] = workspace.dim
    display = ET.SubElement(gxw, "display", disp_attr)

    if workspace.epsg or workspace.projection_wkt:
        proj = ET.SubElement(display, "projection",
                             {"epsg": workspace.epsg} if workspace.epsg else {})
        ET.SubElement(proj, "value").text = workspace.projection_wkt or None

    for lyr in workspace.layers:
        attr = {
            "type": lyr.layer_type,
            "name": lyr.name,
            "checked": "1" if lyr.checked else "0",
        }
        if modern and lyr.opacity < 100:
            attr["opacity"] = str(lyr.opacity)
        node = ET.SubElement(display, "layer", attr)
        if not lyr.module:
            lyr.module = "d.vect" if lyr.layer_type == "vector" else "d.rast"
        task = ET.SubElement(node, "task", {"name": lyr.module})
        # DTD order: flag*, parameter*
        for flag in lyr.flags:
            ET.SubElement(task, "flag", {"name": flag.lstrip("-")})
        params = dict(lyr.params)
        params.setdefault("map", lyr.name.split("@")[0])
        for key, value in params.items():
            if value is None or value == "":
                continue
            param = ET.SubElement(task, "parameter", {"name": key})
            ET.SubElement(param, "value").text = str(value)

    ET.indent(root, space="  ")
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n"


def validate_gxw(xml_text: str) -> List[str]:
    """Check the generated document against key ``grass-gxw.dtd`` constraints."""
    errors: List[str] = []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        return [f"XML 解析失败: {exc}"]
    if root.tag == "grass-gxw":
        children = list(root)
        if len(children) != 1 or children[0].tag != "gxw":
            errors.append("grass-gxw 必须且只能包含一个 gxw 子元素")
        gxw = children[0] if children else None
    elif root.tag == "gxw":
        gxw = root
    else:
        return [f"根节点必须是 grass-gxw 或 gxw，实际为 {root.tag}"]

    if gxw is None:
        return errors
    order = [c.tag for c in gxw]
    known = {"session", "layer_manager", "display"}
    if any(t not in known for t in order):
        errors.append(f"gxw 包含未知子元素: {[t for t in order if t not in known]}")
    if order != sorted(order, key=lambda t: ["session", "layer_manager", "display"].index(t)):
        errors.append("gxw 子元素顺序不符合 DTD (session?, layer_manager?, display*)")

    for display in gxw.findall("display"):
        tags = [c.tag for c in display]
        if any(t not in ("projection", "group", "layer", "nviz_state") for t in tags):
            errors.append("display 包含未知子元素")
        for layer in display.findall("layer"):
            if not layer.get("type") or not layer.get("name") or layer.get("checked") not in ("0", "1"):
                errors.append("layer 缺少 DTD 必填属性 type/name/checked")
            task = layer.find("task")
            if task is not None:
                tags = [c.tag for c in task]
                if tags != sorted(tags, key=lambda t: 0 if t == "flag" else 1):
                    errors.append("task 子元素必须先 flag* 后 parameter*")
                for param in task.findall("parameter"):
                    if param.find("value") is None:
                        errors.append("parameter 缺少 value 子元素")
    return errors


def grass_vector_layer_name(geometry_type: str = "") -> str:
    """Map a QGIS/GRASS geometry hint to a QGIS GRASS vector layer suffix."""
    g = (geometry_type or "").lower()
    if "polygon" in g or "area" in g or "centroid" in g:
        return "1_polygon"
    if "line" in g or "boundary" in g:
        return "1_line"
    if "face" in g:
        return "1_face"
    return "1_point"


def grass_vector_layer_candidates(geometry_type: str = "") -> List[str]:
    """Preferred-first list of layer suffixes accepted by the GRASS provider."""
    order = ["1_point", "1_line", "1_polygon", "1_face"]
    preferred = grass_vector_layer_name(geometry_type)
    return [preferred] + [name for name in order if name != preferred]


def resolve_vector_layer_name(session: Dict[str, str], map_name: str,
                              geometry_type: str = "") -> str:
    """Pick a layer suffix the real GRASS provider can open, when PyQGIS is available.

    A GRASS vector map can contain points, lines and areas at the same time, and the
    QGIS provider only opens one of them per URI. The ``.gxw`` d.vect ``type=`` hint
    is the first guess; inside QGIS we verify it against the actual provider.
    """
    default = grass_vector_layer_name(geometry_type)
    try:
        from qgis.core import QgsVectorLayer  # noqa: F401  (QGIS runtime only)
    except ImportError:
        return default
    parts = [session.get(k, "") for k in ("database", "location", "mapset")]
    if not all(parts):
        return default
    bare = map_name.split("@")[0]
    for suffix in grass_vector_layer_candidates(geometry_type):
        uri = "/".join([*parts, bare, suffix])
        try:
            layer = QgsVectorLayer(uri, "_grass_bridge_probe_", "grass")
            if layer.isValid():
                return suffix
            layer.deleteLater()
        except Exception:
            continue
    return default


def grass_layer_datasource(
    session: Dict[str, str],
    layer_type: str,
    map_name: str,
    geometry_type: str = "",
) -> str:
    """Build a real QGIS 3.x GRASS provider datasource URI.

    Raster: ``<gisdbase>/<location>/<mapset>/cellhd/<map>`` (provider ``grassraster``)
    Vector: ``<gisdbase>/<location>/<mapset>/<map>/<field>_<geometry>`` (provider ``grass``)

    The vector URI is a *logical* GRASS path: ``vector/`` is a physical directory
    inside a mapset and must NOT appear in the provider URI. Verified against
    QGIS 3.44.14 (``QgsGrassProvider`` parses four path levels after gisdbase).
    """
    parts = [session.get(k, "") for k in ("database", "location", "mapset")]
    if not all(parts):
        return ""
    bare = map_name.split("@")[0]
    if layer_type == "vector":
        suffix = resolve_vector_layer_name(session, map_name, geometry_type)
        return "/".join([*parts, bare, suffix])
    return "/".join([*parts, "cellhd", bare])
