"""Version detection, capability matrix and legacy-format normalization.

QGIS .qgs/.qgz and GRASS .gxw formats have changed across major versions:

* QGIS 2.x uses ``<renderer>`` (v1) for some vector styles, QGIS 3.x uses
  ``<renderer-v2>`` with ``<symbols>/<symbol>/<layer>/<Option>``. Raster
  renderer XML also differs in where ``<rasterrenderer>`` is nested
  (direct child of ``<renderer-v2>`` vs inside ``<pipe>``).
* GRASS 8.x workspaces follow ``grass-gxw.dtd`` (``<grass-gxw><gxw>`` root,
  ``<layer opacity=...>``, ``<task><flag name=.../>``). Older workspaces may
  lack the ``<grass-gxw>`` wrapper or use the legacy ``fcolor`` alias.

This module isolates those differences so the style mapper consumes one
normalized shape.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

__all__ = [
    "Version",
    "CompatProfile",
    "parse_version",
    "detect_qgis_version",
    "infer_grass_generation",
    "make_profile",
    "capability_matrix",
    "diagnostic_lines",
    "normalize_qgis_v1_renderer",
    "normalize_grass_legacy_params",
]

_VERSION_RE = re.compile(r"(\d+)\.(\d+)(?:\.(\d+))?")


@dataclass(frozen=True, order=True)
class Version:
    major: int
    minor: int = 0
    patch: int = 0

    def __str__(self) -> str:
        return f"{self.major}.{self.minor}.{self.patch}"

    @property
    def series(self) -> Tuple[int, int]:
        return (self.major, self.minor)


def parse_version(text: Optional[str]) -> Optional[Version]:
    """Parse '3.34.0-Maidan' / '8.4' -> Version; return None if absent."""
    if not text:
        return None
    m = _VERSION_RE.search(str(text))
    if not m:
        return None
    return Version(int(m.group(1)), int(m.group(2)), int(m.group(3) or 0))


def detect_qgis_version(qgs_xml: str) -> Optional[Version]:
    try:
        root = ET.fromstring(qgs_xml)
    except ET.ParseError:
        return None
    return parse_version(root.get("version"))


def infer_grass_generation(gxw_text: str) -> str:
    """Classify workspace structure as ``grass8`` (modern DTD) or ``grass7`` (legacy)."""
    try:
        root = ET.fromstring(gxw_text)
    except ET.ParseError:
        return "grass8"
    if root.tag == "grass-gxw":
        return "grass8"
    return "grass7"


@dataclass
class CompatProfile:
    qgis_version: Optional[Version] = None
    grass_generation: str = "grass8"  # 'grass7' | 'grass8'
    # When True, unknown/newer structures raise explicit degradation notes
    # instead of silently dropping styles.
    strict: bool = False
    notes: List[str] = field(default_factory=list)


def make_profile(
    qgs_xml: Optional[str] = None,
    gxw_text: Optional[str] = None,
    qgis_version: Optional[Version] = None,
    grass_generation: Optional[str] = None,
) -> CompatProfile:
    qv = qgis_version or (detect_qgis_version(qgs_xml) if qgs_xml else None)
    gen = grass_generation or (infer_grass_generation(gxw_text) if gxw_text else "grass8")
    if gen not in ("grass7", "grass8"):
        raise ValueError(f"Unknown GRASS generation: {gen}")
    notes: List[str] = []
    if qv is not None:
        if qv < Version(2, 0):
            notes.append(f"QGIS {qv} 使用 SLD/v1 渲染器，仅能提取基础颜色")
        elif qv < Version(3, 0):
            notes.append(f"QGIS {qv} 可能包含 v1 渲染器，已启用自动升级")
        elif qv >= Version(3, 40):
            notes.append(f"QGIS {qv} 较新：新渲染器类型将降级并给出提示")
    if gen == "grass7":
        notes.append("目标为 GRASS 7 工作空间结构：不写 opacity 属性，使用兼容层命令参数")
    return CompatProfile(qv, gen, notes=notes)


def capability_matrix(profile: CompatProfile) -> Dict[str, Tuple[bool, str]]:
    """Return feature -> (supported, explanation) for the current version pair."""
    qv = profile.qgis_version
    q2 = qv is None or qv >= Version(2, 0)
    q3 = qv is None or qv >= Version(3, 0)
    modern = profile.grass_generation == "grass8"
    return {
        "qgis_renderer_v2": (q2, "renderer-v2 解析（QGIS 2.0+）"),
        "qgis_v1_upgrade": (True, "v1 <renderer> 尽力升级为统一结构"),
        "qgis_layer_tree_order": (q3, "按 <layer-tree-group> 还原绘制顺序"),
        "grass_modern_dtd": (modern, "<grass-gxw><gxw> 现代 DTD 结构" if modern else "旧式 <gxw> 根结构"),
        "grass_layer_opacity": (modern, "GRASS 8 支持 <layer opacity>；GRASS 7 无图层透明度"),
        "grass_task_flags": (modern, "GRASS 8 支持 <task><flag name=.../>"),
        "grass_d_vect_fill_color": (True, "fill_color / color / width / size / icon 正式参数"),
        "grass_r_colors_rules": (True, "r.colors rules 文件生成与反向解析"),
        "grass_categorized_split": (True, "分类/分级渲染拆分为多个 d.vect where 图层"),
    }


def diagnostic_lines(profile: CompatProfile) -> List[str]:
    lines = [
        f"QGIS 源版本: {profile.qgis_version or '未识别（按 3.x 兼容模式处理）'}",
        f"GRASS 目标结构: {'8.x (grass-gxw.dtd)' if profile.grass_generation == 'grass8' else '7.x 兼容 (<gxw>)'}",
    ]
    features = capability_matrix(profile)
    for key, (ok, desc) in features.items():
        lines.append(f"  [{'OK' if ok else 'NO'}] {desc}")
    for note in profile.notes:
        lines.append("NOTE: " + note)
    return lines


def _option_map(option_node: ET.Element) -> Dict[str, str]:
    result: Dict[str, str] = {}
    for opt in option_node.findall("Option"):
        name = opt.get("name")
        if name:
            result[name] = opt.get("value", "")
    return result


def normalize_qgis_v1_renderer(renderer: ET.Element) -> ET.Element:
    """Upgrade a QGIS 2.x v1 ``<renderer>`` into a v2-shaped element.

    Only the semantically lossless subset (type, attribute, single/category/ranges
    symbol colours) is lifted; anything else is flagged via ``data-v1-degraded``.
    """
    kind = (renderer.findtext("type") or "singleSymbol").strip()
    v2 = ET.Element("renderer-v2", {"type": kind})
    v2.set("data-v1-upgraded", "1")

    attr = (renderer.findtext("classificationAttribute")
            or renderer.findtext("classificationField") or "").strip()
    if attr:
        v2.set("attr", attr)

    symbols = ET.SubElement(v2, "symbols")

    def _lift_symbol(src: Optional[ET.Element], name: str) -> None:
        sym = ET.SubElement(symbols, "symbol", {"name": name})
        if src is None:
            return
        for child in src:
            if child.tag.lower().endswith("symbol") and child.get("class"):
                layer = ET.SubElement(sym, "layer", {"class": child.get("class", "")})
                for prop in child:
                    if prop.tag in ("Option", "option"):
                        layer.append(prop)
                    elif prop.text is not None:
                        ET.SubElement(layer, "Option", {
                            "name": prop.tag, "type": "QString", "value": prop.text.strip(),
                        })
                break

    low = renderer.find("symbol")
    if low is not None:
        _lift_symbol(low.find("lowSymbol") or low.find("symbol") or low, "0")

    cats = renderer.find("categories")
    if cats is not None and kind == "categorizedSymbol":
        cat_parent = ET.SubElement(v2, "categories")
        for idx, cat in enumerate(cats.findall("category")):
            value = cat.findtext("value") or cat.get("value") or ""
            label = cat.findtext("label") or cat.get("label") or value
            node = ET.SubElement(cat_parent, "category", {
                "value": value, "label": label, "symbol": str(idx),
            })
            sym_src = cat.find("symbol")
            _lift_symbol(sym_src, str(idx))
    elif kind == "graduatedSymbol":
        # v1 graduated renderers store a continuous ramp; downgrade to single
        # colour with an explicit note rather than fabricate ranges.
        v2.set("data-v1-degraded", "graduatedSymbol ramp requires QGIS 3.x renderer-v2")
        v2.set("type", "singleSymbol")
    elif kind not in ("singleSymbol", "categorizedSymbol"):
        v2.set("data-v1-degraded", f"unsupported v1 renderer '{kind}'")
        v2.set("type", "singleSymbol")

    return v2


_GRASS_PARAM_ALIASES = {
    "fcolor": "fill_color",
    "lcolor": "color",
    "rgbcol": "rgb_column",
    "sizecol": "size_column",
    "widthcol": "width_column",
}


def normalize_grass_legacy_params(params: Dict[str, str]) -> Dict[str, str]:
    """Translate deprecated d.vect aliases into current GRASS 8 parameter names."""
    out: Dict[str, str] = {}
    for key, value in params.items():
        if key in _GRASS_PARAM_ALIASES and _GRASS_PARAM_ALIASES[key] not in params:
            out[_GRASS_PARAM_ALIASES[key]] = value
        else:
            out[key] = value
    return out
