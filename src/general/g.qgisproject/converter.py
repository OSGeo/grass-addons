"""Project-level bidirectional conversion: ``.qgs/.qgz`` <-> ``.gxw``."""

from __future__ import annotations

import json
import os
import re
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

import styles
from compat import CompatProfile, diagnostic_lines, make_profile
from gxw import GxwLayer, GxwWorkspace, grass_layer_datasource, parse_gxw, render_gxw, validate_gxw
from qgs_reader import QgsLayerData, QgsProjectData, parse_qgs_project, read_qgs_xml

__all__ = ["ConvertOptions", "ConversionItem", "ConversionReport",
           "infer_session_from_qgs", "qgis_to_grass", "grass_to_qgis",
           "merge_categorized_grass_layers"]

_EQ_WHERE = re.compile(
    r'^\s*"?([A-Za-z_][A-Za-z0-9_]*)"?\s*=\s*'
    r"(?:'((?:[^']|'')*)'|([+-]?\d+(?:\.\d+)?))\s*$"
)
_SAFE_MAP_NAME = re.compile(r"[^A-Za-z0-9_.-]+")


@dataclass
class ConvertOptions:
    max_categories: int = 40
    split_categories: bool = True
    emit_color_rules: bool = True
    grass_generation: str = "grass8"
    merge_categorized_on_import: bool = True
    qgis_version: str = "3.34.0"
    strict: bool = False


@dataclass
class ConversionItem:
    source_name: str
    target_name: str
    action: str  # LINK | IMPORT | SPLIT | RULES | ...
    fidelity: str
    notes: List[str] = field(default_factory=list)


@dataclass
class ConversionReport:
    profile: CompatProfile
    source: str
    target: str
    items: List[ConversionItem] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    sidecar_files: List[str] = field(default_factory=list)
    generated_commands: List[str] = field(default_factory=list)
    diagnostics: List[str] = field(default_factory=list)


def _safe_name(name: str) -> str:
    cleaned = _SAFE_MAP_NAME.sub("_", name.strip())
    return cleaned.strip("_.") or "map"


def infer_session_from_qgs(project: QgsProjectData,
                           override: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    session = {"database": "", "location": "", "mapset": ""}
    for lyr in project.layers:
        if lyr.is_grass:
            session = {
                "database": lyr.grass_db,
                "location": lyr.grass_location,
                "mapset": lyr.grass_mapset,
            }
            break
    if override:
        for key in session:
            if override.get(key):
                session[key] = override[key]
    return session


def _same_session(layer: QgsLayerData, session: Dict[str, str]) -> bool:
    if not layer.grass_db or not all(session.values()):
        return False
    db = layer.grass_db.replace("\\", "/").rstrip("/").lower()
    target_db = session["database"].replace("\\", "/").rstrip("/").lower()
    return (db == target_db
            and layer.grass_location.lower() == session["location"].lower()
            and layer.grass_mapset.lower() == session["mapset"].lower())


def _import_command(layer: QgsLayerData, grass_map: str) -> str:
    ds = layer.datasource.replace("\\", "/")
    if layer.grass_db:
        mod = "v.proj" if layer.grass_kind == "vector" else "r.proj"
        return f'{mod} location={layer.grass_location} mapset={layer.grass_mapset} input={layer.grass_map} output={grass_map}'
    mod = "v.import" if layer.layer_type == "vector" else "r.import"
    return f'{mod} input="{ds}" output={grass_map}'


def qgis_to_grass(
    qgs_path: str,
    session: Optional[Dict[str, str]] = None,
    output_path: Optional[str] = None,
    options: Optional[ConvertOptions] = None,
) -> Tuple[str, ConversionReport]:
    """Convert a QGIS project into a GRASS ``.gxw`` workspace + style sidecars."""
    opt = options or ConvertOptions()
    xml_text, _ = read_qgs_xml(qgs_path)
    project = parse_qgs_project(xml_text, qgs_path)
    profile = make_profile(qgs_xml=xml_text, grass_generation=opt.grass_generation)
    report = ConversionReport(profile=profile, source=qgs_path, target=output_path or "",
                              diagnostics=diagnostic_lines(profile))
    report.warnings.extend(project.warnings)

    effective_session = infer_session_from_qgs(project, session)
    if not all(effective_session.values()):
        report.warnings.append("未完整指定 GISDBASE/Location/Mapset：.gxw 将不含 session，且无法判断哪些图层可直连")

    ws = GxwWorkspace(
        session=effective_session,
        extent=project.extent,
        epsg=project.authid or None,
        generation=opt.grass_generation,
    )

    out_dir = os.path.dirname(os.path.abspath(output_path)) if output_path else ""
    stem = os.path.splitext(os.path.basename(output_path or qgs_path))[0]
    color_dir = os.path.join(out_dir, stem + ".colors") if out_dir else ""

    for layer in project.layers:
        report.warnings.extend(f"{layer.name}: {w}" for w in layer.warnings)
        if layer.layer_type not in ("vector", "raster"):
            report.warnings.append(f"跳过不支持的图层类型 '{layer.layer_type}': {layer.name}")
            report.items.append(ConversionItem(layer.name, "", "SKIP", "degraded",
                                               ["仅支持 vector / raster 图层"]))
            continue

        linked = _same_session(layer, effective_session)
        common_notes: List[str] = []
        if linked:
            raw_map = layer.grass_map
            grass_map = raw_map if "@" in raw_map else f"{raw_map}@{effective_session['mapset']}"
            action = "LINK"
            common_notes.append("已直连目标 GRASS 位置中的现有地图")
        else:
            grass_map = _safe_name(layer.grass_map if layer.is_grass else
                                   os.path.splitext(os.path.basename(layer.datasource))[0] or layer.name)
            action = "IMPORT"
            import_cmd = _import_command(layer, grass_map)
            report.generated_commands.append(import_cmd)
            common_notes.append("GRASS 图层属于不同 Location，需 v.proj/r.proj 重投影"
                                if layer.is_grass else "外部数据源需先导入 GRASS mapset")
            common_notes.append("导入命令: " + import_cmd)

        if layer.layer_type == "vector":
            rendered = styles.qgis_vector_style(
                layer.renderer, layer.name, grass_map,
                geometry_type=layer.geometry_type,
                max_categories=opt.max_categories,
            )
            if not opt.split_categories and len(rendered) > 1:
                rendered = rendered[:1]
                rendered[0].notes.append("分类拆分已关闭，仅保留首类样式")
                rendered[0].fidelity = "degraded"
            if len(rendered) > 1:
                common_notes.append(f"拆分为 {len(rendered)} 个 d.vect where 图层")
        else:
            rendered = styles.qgis_raster_style(layer.renderer, layer.name, grass_map)

        for idx, item in enumerate(rendered):
            gxw_lyr = GxwLayer(
                name=grass_map,
                layer_type=item.layer_type,
                checked=item.checked,
                opacity=item.opacity,
                module=item.module,
                params=item.params,
                flags=item.flags,
            )
            ws.layers.append(gxw_lyr)
            notes = (list(common_notes) if idx == 0 else []) + list(item.notes)

            if opt.emit_color_rules and item.color_rules:
                rules_name = (item.color_rules_name or _safe_name(grass_map)) + ".colors"
                if color_dir:
                    os.makedirs(color_dir, exist_ok=True)
                    rules_path = os.path.join(color_dir, rules_name)
                    with open(rules_path, "w", encoding="utf-8") as handle:
                        handle.write(item.color_rules)
                    report.sidecar_files.append(rules_path)
                rules_ref = (f"{os.path.basename(color_dir)}/{rules_name}"
                             if color_dir else rules_name)
                cmd = f"r.colors map={grass_map} rules={rules_ref}"
                report.generated_commands.append(cmd)
                notes.append("色表命令: " + cmd)
            for cmd in item.post_commands:
                # r.colors is emitted above with the correct sidecar subdirectory
                if cmd.startswith("r.colors "):
                    continue
                if cmd not in report.generated_commands:
                    report.generated_commands.append(cmd)
                    notes.append("建议命令: " + cmd)

            label = layer.name if len(rendered) == 1 else f"{layer.name} [{idx + 1}]"
            report.items.append(ConversionItem(
                label, grass_map, action if idx == 0 else "STYLE",
                item.fidelity, notes,
            ))

    gxw_text = render_gxw(ws)
    dtd_errors = validate_gxw(gxw_text)
    report.warnings.extend("DTD: " + e for e in dtd_errors)
    if output_path:
        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
        with open(output_path, "w", encoding="utf-8") as handle:
            handle.write(gxw_text)
        manifest = {
            "qgis_version": str(project.version or ""),
            "grass_generation": opt.grass_generation,
            "session": effective_session,
            "commands": report.generated_commands,
            "diagnostics": report.diagnostics,
            "items": [
                {"source": i.source_name, "target": i.target_name,
                 "action": i.action, "fidelity": i.fidelity, "notes": i.notes}
                for i in report.items
            ],
        }
        manifest_path = os.path.splitext(output_path)[0] + ".bridge.json"
        with open(manifest_path, "w", encoding="utf-8") as handle:
            json.dump(manifest, handle, ensure_ascii=False, indent=2)
        report.sidecar_files.append(manifest_path)
    return gxw_text, report


def merge_categorized_grass_layers(layers: Sequence[GxwLayer]) -> Optional[ET.Element]:
    """Detect ``d.vect where="<attr> = <value>"`` groups and rebuild a categorized renderer."""
    if len(layers) < 2:
        return None
    parsed: List[Tuple[str, str, GxwLayer]] = []
    for lyr in layers:
        where = lyr.params.get("where", "")
        m = _EQ_WHERE.match(where)
        if not m:
            return None
        attr, quoted, numeric = m.group(1), m.group(2), m.group(3)
        value = quoted.replace("''", "'") if quoted is not None else (numeric or "")
        parsed.append((attr, value, lyr))
    attrs = {a for a, _, _ in parsed}
    if len(attrs) != 1:
        return None
    attr = attrs.pop()
    values = [v for _, v, _ in parsed]
    if len(values) != len(set(values)):
        return None

    renderer = ET.Element("renderer-v2", {"type": "categorizedSymbol",
                                          "attr": attr, "symbollevels": "0"})
    symbols = ET.SubElement(renderer, "symbols")
    categories = ET.SubElement(renderer, "categories")
    for idx, (_, value, lyr) in enumerate(parsed):
        color = lyr.params.get("fill_color") or lyr.params.get("color") or "0:103:204"
        rgba = styles.parse_color(color) or (0, 103, 204, 255)
        outline = styles.parse_color(lyr.params.get("color")) if lyr.params.get("fill_color") else None
        xml_single = styles._qgis_vector_renderer_xml(
            "fill" if lyr.params.get("fill_color") else "line",
            rgba, outline,
            width_px=int(float(lyr.params.get("width", "0") or 0)),
            size_px=int(float(lyr.params.get("size", "5") or 5)),
            icon=lyr.params.get("icon", "basic/x"),
            opacity=lyr.opacity,
        )
        single = ET.fromstring(xml_single)
        sym = single.find("symbols/symbol")
        if sym is not None:
            sym.set("name", str(idx))
            symbols.append(sym)
        ET.SubElement(categories, "category", {
            "value": value,
            "label": lyr.params.get("legend_label") or value,
            "symbol": str(idx),
        })
    return renderer


def _build_qgs_xml(
    ws: GxwWorkspace,
    groups: Sequence[Tuple[str, str, List[GxwLayer], Optional[ET.Element], List[str]]],
    qgis_version: str,
) -> str:
    root = ET.Element("qgis", {"version": qgis_version})
    ET.SubElement(root, "projectname").text = ""
    if ws.epsg:
        ET.SubElement(root, "projectCrs").append(ET.Element("authid"))
        root.find("projectCrs/authid").text = ws.epsg
    canvas = ET.SubElement(root, "mapcanvas")
    if ws.extent:
        ext = ET.SubElement(canvas, "extent")
        for tag, val in zip(("xmin", "ymin", "xmax", "ymax"), ws.extent):
            ET.SubElement(ext, tag).text = f"{val:g}"
    layers_root = ET.SubElement(root, "projectlayers")
    tree = ET.SubElement(root, "layer-tree-group", {"name": ""})

    session = ws.session
    for idx, (name, layer_type, src_layers, renderer_el, _) in enumerate(groups):
        if renderer_el is None:
            renderer_el = ET.Element("renderer-v2", {"type": "singleSymbol"})
        lid = f"grass_bridge_{idx + 1:03d}"
        qgis_provider = "grass" if layer_type == "vector" else "grassraster"
        geom_hint = (src_layers[0].params.get("type") or "") if layer_type == "vector" else ""
        ds = grass_layer_datasource(session, layer_type, src_layers[0].name, geom_hint)
        node = ET.SubElement(layers_root, "maplayer", {
            "type": layer_type,
            "checked": "Qt::Checked" if any(l.checked for l in src_layers) else "Qt::Unchecked",
        })
        ET.SubElement(node, "id").text = lid
        ET.SubElement(node, "layername").text = name or src_layers[0].name.split("@")[0]
        ET.SubElement(node, "datasource").text = ds
        ET.SubElement(node, "provider").text = qgis_provider
        if ws.epsg:
            ET.SubElement(ET.SubElement(node, "srs"), "authid").text = ws.epsg
        node.append(renderer_el)
        ET.SubElement(tree, "layer-tree-layer", {
            "id": lid, "name": name or src_layers[0].name.split("@")[0],
            "providerKey": qgis_provider,
            "checked": "Qt::Checked" if any(l.checked for l in src_layers) else "Qt::Unchecked",
        })
    ET.indent(root, space="  ")
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n"


def grass_to_qgis(
    gxw_path: str,
    output_path: Optional[str] = None,
    options: Optional[ConvertOptions] = None,
    sidecar_dir: Optional[str] = None,
) -> Tuple[str, ConversionReport]:
    """Convert a GRASS ``.gxw`` workspace into a QGIS ``.qgs`` / ``.qgz`` project."""
    opt = options or ConvertOptions()
    ws = parse_gxw(gxw_path)
    with open(gxw_path, "r", encoding="utf-8", errors="replace") as handle:
        raw_gxw = handle.read()
    profile = make_profile(gxw_text=raw_gxw, grass_generation=ws.generation)
    report = ConversionReport(profile=profile, source=gxw_path, target=output_path or "",
                              diagnostics=diagnostic_lines(profile))
    report.warnings.extend(ws.warnings)
    if not all(ws.session.values()):
        report.warnings.append(".gxw 缺少完整 session，生成的 GRASS 图层 URI 可能不可用")

    base = os.path.abspath(gxw_path)
    gxw_dir = os.path.dirname(base)
    stem = os.path.splitext(os.path.basename(base))[0]
    search_dirs = [sidecar_dir, os.path.join(gxw_dir, stem + ".colors"), gxw_dir]
    rules_by_map: Dict[str, str] = {}
    for directory in search_dirs:
        if not directory or not os.path.isdir(directory):
            continue
        for fname in os.listdir(directory):
            if fname.lower().endswith(".colors"):
                key = fname[:-7]
                rules_by_map.setdefault(key, os.path.join(directory, fname))

    # Group consecutive layers referring to the same map (order matters in GRASS)
    consecutive: List[List[GxwLayer]] = []
    for lyr in ws.layers:
        bare = lyr.name.split("@")[0]
        if (consecutive and consecutive[-1][0].name.split("@")[0] == bare
                and consecutive[-1][0].layer_type == lyr.layer_type):
            consecutive[-1].append(lyr)
        else:
            consecutive.append([lyr])

    groups: List[Tuple[str, str, List[GxwLayer], Optional[ET.Element], List[str]]] = []
    for bucket in consecutive:
        first = bucket[0]
        bare = first.name.split("@")[0]
        ltype = first.layer_type
        notes: List[str] = []
        renderer_el: Optional[ET.Element] = None
        label = first.params.get("legend_label") or bare

        if opt.merge_categorized_on_import and ltype == "vector" and len(bucket) > 1:
            renderer_el = merge_categorized_grass_layers(bucket)
            if renderer_el is not None:
                notes.append(f"已将 {len(bucket)} 个 where 图层还原为 categorizedSymbol 渲染器")
                report.items.append(ConversionItem(
                    bare, bare, "MERGE_CATEGORIZED", "exact", notes,
                ))
                groups.append((label, ltype, bucket, renderer_el, notes))
                continue

        if ltype == "vector":
            xml_text, vnotes = styles.grass_vector_to_qgis_renderer(
                first.params, first.opacity)
            notes.extend(vnotes)
            renderer_el = ET.fromstring(xml_text)
        else:
            rules_path = (rules_by_map.get(first.name.replace("@", "_"))
                          or rules_by_map.get(bare.replace("@", "_"))
                          or rules_by_map.get(bare))
            rules_text = None
            if rules_path:
                with open(rules_path, "r", encoding="utf-8", errors="replace") as handle:
                    rules_text = handle.read()
                report.sidecar_files.append(rules_path)
            xml_text, rnotes = styles.grass_color_rules_to_qgis_renderer(
                rules_text, first.opacity)
            notes.extend(rnotes)
            if xml_text:
                renderer_el = ET.fromstring(xml_text)
            if not rules_text:
                report.warnings.append(f"{bare}: 未找到 r.colors 色表文件，栅格样式将降级")
        report.items.append(ConversionItem(bare, bare, "LINK", "partial" if notes else "exact", notes))
        groups.append((label, ltype, bucket, renderer_el, notes))

    qgs_text = _build_qgs_xml(ws, groups, opt.qgis_version)
    if output_path:
        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
        if output_path.lower().endswith(".qgz"):
            stem_out = os.path.splitext(os.path.basename(output_path))[0]
            with zipfile.ZipFile(output_path, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.writestr(stem_out + ".qgs", qgs_text)
                archive.writestr(stem_out + ".qgd", "")
        else:
            with open(output_path, "w", encoding="utf-8") as handle:
                handle.write(qgs_text)
    return qgs_text, report
