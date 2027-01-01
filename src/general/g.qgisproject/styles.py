"""Bidirectional style semantics mapping between QGIS renderers and GRASS d.*.

Design principle: prefer *faithful structural mapping* over colour hints.

* ``singleSymbol``          -> one ``d.vect`` command
* ``categorizedSymbol``     -> one ``d.vect where="<attr> = <value>"`` layer per category
* ``graduatedSymbol``       -> one ``d.vect where="..."`` layer per range
* ``rule-based`` (SQL only) -> one ``d.vect where="..."`` layer per rule
* ``singlebandpseudocolor`` -> ``r.colors`` rules file (sidecar) + ``d.rast``
* ``singlebandgray``        -> 2-stop grey ``r.colors`` rules file

GRASS ``d.vect`` has no continuous alpha or SVG markers, and ``d.rast`` has no
RGB band compositing; those cases are explicitly reported as ``partial`` or
``degraded`` rather than silently dropped.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from compat import normalize_grass_legacy_params

__all__ = [
    "RGBA",
    "ColorRule",
    "SymbolProps",
    "RenderedLayer",
    "parse_color",
    "to_grass_rgb",
    "to_qgis_rgba",
    "to_hex",
    "sql_where_equal",
    "sql_where_range",
    "qgis_vector_style",
    "qgis_raster_style",
    "grass_vector_to_qgis_renderer",
    "grass_color_rules_to_qgis_renderer",
    "parse_grass_color_rules",
    "render_grass_color_rules",
]

RGBA = Tuple[int, int, int, int]

_NAMED_COLORS: Dict[str, RGBA] = {
    "black": (0, 0, 0, 255), "white": (255, 255, 255, 255),
    "red": (255, 0, 0, 255), "green": (0, 128, 0, 255),
    "blue": (0, 0, 255, 255), "yellow": (255, 255, 0, 255),
    "cyan": (0, 255, 255, 255), "magenta": (255, 0, 255, 255),
    "gray": (128, 128, 128, 255), "grey": (128, 128, 128, 255),
    "orange": (255, 165, 0, 255), "purple": (128, 0, 128, 255),
    "brown": (165, 42, 42, 255), "navy": (0, 0, 128, 255),
    "transparent": (0, 0, 0, 0),
}

_MM_TO_PX = 96.0 / 25.4  # approximate QGIS mm -> GRASS display pixels

_QGIS_TO_GRASS_ICON = {
    "circle": "basic/circle", "ellipse": "basic/circle",
    "square": "basic/box", "rectangle": "basic/box",
    "diamond": "basic/diamond", "triangle": "basic/triangle",
    "star": "basic/star", "x": "basic/x",
    "cross": "basic/cross1", "cross2": "basic/cross2",
    "cross1": "basic/cross1", "hexagon": "basic/hexagon",
    "octagon": "basic/octagon", "arrow": "basic/arrow",
    "arrowhead": "basic/arrow", "pin": "basic/pin",
    "pushpin": "basic/pushpin", "point": "basic/point",
}
_GRASS_TO_QGIS_ICON = {v: k for k, v in _QGIS_TO_GRASS_ICON.items()}

_NUMERIC_RE = re.compile(r"^[+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?$")
_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_UNSAFE_SQL_RE = re.compile(r";|(?:/\*)|(?:--)|(?:\$\w)|(?:!)")
_UNSAFE_LITERAL_RE = re.compile(r";|(?:/\*)|(?:--)|(?:\$\w)|(?:!)|[()]")


@dataclass
class ColorRule:
    value: Optional[float] = None
    percent: Optional[float] = None
    rgb: RGBA = (0, 0, 0, 255)
    special: Optional[str] = None  # 'nv' | 'default'
    label: str = ""


@dataclass
class SymbolProps:
    class_name: str = ""
    symbol_type: str = ""
    color: Optional[RGBA] = None
    outline_color: Optional[RGBA] = None
    width: Optional[float] = None
    outline_width: Optional[float] = None
    size: Optional[float] = None
    marker_name: str = ""
    data_defined: List[str] = field(default_factory=list)


@dataclass
class RenderedLayer:
    """One GRASS display layer, plus any style side-effects needed to render it."""

    source_name: str
    name: str
    layer_type: str  # 'vector' | 'raster'
    module: str = "d.vect"
    params: Dict[str, str] = field(default_factory=dict)
    flags: List[str] = field(default_factory=list)
    opacity: int = 100
    checked: bool = True
    color_rules: Optional[str] = None  # r.colors rules file content
    color_rules_name: Optional[str] = None  # suggested filename stem
    post_commands: List[str] = field(default_factory=list)
    fidelity: str = "exact"  # 'exact' | 'partial' | 'degraded'
    notes: List[str] = field(default_factory=list)


def _clamp(v: float) -> int:
    return max(0, min(255, int(round(v))))


def parse_color(text: Optional[str]) -> Optional[RGBA]:
    """Parse QGIS ('r,g,b,a', '#RRGGBB') or GRASS ('R:G:B') colour strings."""
    if not text:
        return None
    raw = str(text).strip()
    if raw.lower() in _NAMED_COLORS:
        return _NAMED_COLORS[raw.lower()]
    if raw.startswith("#"):
        hex_part = raw[1:]
        if len(hex_part) in (6, 8) and re.fullmatch(r"[0-9a-fA-F]+", hex_part):
            n = int(hex_part, 16)
            if len(hex_part) == 6:
                return ((n >> 16) & 255, (n >> 8) & 255, n & 255, 255)
            return ((n >> 24) & 255, (n >> 16) & 255, (n >> 8) & 255, n & 255)
        return None
    sep = ":" if ":" in raw else ("," if "," in raw else None)
    if sep is None:
        return None
    parts = [p.strip() for p in raw.split(sep)]
    if len(parts) < 3:
        return None
    try:
        rgb = [_clamp(float(x)) for x in parts[:3]]
        alpha = _clamp(float(parts[3])) if len(parts) >= 4 else 255
        return (rgb[0], rgb[1], rgb[2], alpha)
    except ValueError:
        return None


def to_grass_rgb(color: Optional[RGBA]) -> Optional[str]:
    return None if color is None else f"{color[0]}:{color[1]}:{color[2]}"


def to_qgis_rgba(color: RGBA) -> str:
    return f"{color[0]},{color[1]},{color[2]},{color[3]}"


def to_hex(color: RGBA) -> str:
    return "#{:02x}{:02x}{:02x}".format(color[0], color[1], color[2])


def _quote_ident(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def _sql_literal(value: str) -> str:
    text = str(value).strip()
    if _UNSAFE_LITERAL_RE.search(text):
        raise ValueError(f"Unsafe SQL literal: {text!r}")
    if _NUMERIC_RE.fullmatch(text):
        return text
    return "'" + text.replace("'", "''") + "'"


def sql_where_equal(attr: str, value: str) -> str:
    if not _IDENT_RE.fullmatch(attr.strip()):
        raise ValueError(f"Unsupported attribute name for SQL: {attr!r}")
    return f"{_quote_ident(attr.strip())} = {_sql_literal(value)}"


def sql_where_range(attr: str, lower: Optional[str], upper: Optional[str], last: bool = False) -> str:
    if not _IDENT_RE.fullmatch(attr.strip()):
        raise ValueError(f"Unsupported attribute name for SQL: {attr!r}")
    ident = _quote_ident(attr.strip())
    clauses = []
    if lower is not None and str(lower).strip() != "":
        clauses.append(f"{ident} >= {_sql_literal(str(lower))}")
    if upper is not None and str(upper).strip() != "":
        op = "<=" if last else "<"
        clauses.append(f"{ident} {op} {_sql_literal(str(upper))}")
    if not clauses:
        raise ValueError("Empty graduated range")
    return " AND ".join(clauses)


def _option_dict(node: Optional[ET.Element]) -> Dict[str, str]:
    if node is None:
        return {}
    return {o.get("name", ""): o.get("value", "")
            for o in node.findall("Option") if o.get("name")}


def _extract_symbol_props(symbol_node: Optional[ET.Element]) -> Tuple[SymbolProps, List[str]]:
    notes: List[str] = []
    props = SymbolProps()
    if symbol_node is None:
        return props, notes
    props.symbol_type = symbol_node.get("type", "")
    layers = symbol_node.findall("layer")
    if not layers:
        return props, notes
    if len(layers) > 1:
        notes.append("符号由多个子图层组成，仅保留首个子图层的样式")
    first = layers[0]
    props.class_name = first.get("class", "")
    opts = _option_dict(first)
    for key, val in opts.items():
        if val.startswith("expr:"):
            props.data_defined.append(key)
    props.color = parse_color(opts.get("color") or opts.get("line_color"))
    props.outline_color = parse_color(opts.get("outline_color") or opts.get("stroke_color"))
    props.marker_name = opts.get("name", "")

    def _num(key: str) -> Optional[float]:
        try:
            return float(opts[key]) if key in opts else None
        except ValueError:
            return None

    props.width = _num("width") or _num("line_width")
    props.outline_width = _num("outline_width") or _num("stroke_width")
    props.size = _num("size")
    return props, notes


def _symbol_node(renderer: ET.Element, name: str) -> Optional[ET.Element]:
    for sym in renderer.findall(".//symbols/symbol"):
        if sym.get("name") == name:
            return sym
    return None


def _opacity_from_rgba(color: Optional[RGBA], props: SymbolProps) -> int:
    alphas = [c[3] for c in (props.color, props.outline_color) if c is not None]
    if color is not None:
        alphas.append(color[3])
    if not alphas:
        return 100
    return max(0, min(100, int(round(min(alphas) / 255.0 * 100))))


def _apply_vector_symbol(
    layer: RenderedLayer,
    props: SymbolProps,
    symbol_type: str,
    opacity: int,
    notes: List[str],
) -> None:
    """Translate one QGIS symbol into real GRASS ``d.vect`` parameters."""
    kind = (symbol_type or props.symbol_type or props.class_name).lower()
    p = layer.params
    p.setdefault("map", layer.name)

    if props.data_defined:
        notes.append(f"数据定义样式 {','.join(props.data_defined)} 无等价 d.vect 参数，已忽略")

    if "marker" in kind:
        if props.color:
            p["fill_color"] = to_grass_rgb(props.color) or "none"
        if props.outline_color:
            p["color"] = to_grass_rgb(props.outline_color) or "none"
        elif props.color:
            p["color"] = to_grass_rgb(props.color) or "none"
        if props.size is not None:
            p["size"] = str(max(1, min(100, int(round(props.size * _MM_TO_PX)))))
            notes.append("点符号尺寸由 QGIS mm 近似换算为 GRASS 像素")
        icon = _QGIS_TO_GRASS_ICON.get(props.marker_name.lower())
        if icon:
            p["icon"] = icon
        elif props.marker_name:
            notes.append(f"无法映射 QGIS 标记 '{props.marker_name}'，使用 GRASS 默认 basic/x")
            p["icon"] = "basic/x"
    elif "fill" in kind or "polygon" in kind:
        if props.color:
            p["fill_color"] = to_grass_rgb(props.color) or "none"
        if props.outline_color:
            p["color"] = to_grass_rgb(props.outline_color) or "none"
        elif props.color:
            p["color"] = "none"  # QGIS 无描边时 GRASS 不应画出默认蓝边
        if props.outline_width is not None:
            p["width"] = str(max(0, int(round(props.outline_width * _MM_TO_PX))))
    else:  # line
        color = props.color or props.outline_color
        if color:
            p["color"] = to_grass_rgb(color) or "none"
        if props.width is not None:
            p["width"] = str(max(0, int(round(props.width * _MM_TO_PX))))

    if opacity < 100:
        layer.opacity = opacity
        notes.append(f"QGIS 透明度 {100 - opacity}% 写入 .gxw layer opacity（GRASS 7 不支持）")


def qgis_vector_style(
    renderer: Optional[ET.Element],
    layer_name: str,
    grass_map: str,
    geometry_type: str = "",
    max_categories: int = 40,
) -> List[RenderedLayer]:
    """Map a QGIS vector ``<renderer-v2>`` to one or more GRASS display layers."""
    base = RenderedLayer(source_name=layer_name, name=grass_map, layer_type="vector",
                         module="d.vect", params={"map": grass_map})
    if renderer is None:
        base.fidelity = "degraded"
        base.notes.append("缺少渲染器定义，使用 GRASS 默认样式")
        return [base]

    kind = renderer.get("type", "singleSymbol")
    comments: List[str] = []
    if renderer.get("data-v1-degraded"):
        comments.append("QGIS 2.x v1 渲染器降级: " + renderer.get("data-v1-degraded", ""))

    if kind == "singleSymbol":
        sym = _symbol_node(renderer, "0") or renderer.find(".//symbols/symbol")
        props, notes = _extract_symbol_props(sym)
        _apply_vector_symbol(base, props, sym.get("type", "") if sym is not None else geometry_type,
                             _opacity_from_rgba(None, props), comments)
        comments.extend(notes)
        if renderer.get("data-v1-upgraded"):
            base.fidelity = "partial" if base.params.get("color") else "degraded"
        return [_finalize(base, comments)]

    if kind == "categorizedSymbol":
        attr = renderer.get("attr", "")
        cats = renderer.findall(".//categories/category")
        if not attr or not cats:
            return [_finalize(_fallback_single(renderer, base, "分类渲染缺少属性或分类项"), comments)]
        out: List[RenderedLayer] = []
        for idx, cat in enumerate(cats[:max_categories]):
            sym_name = cat.get("symbol", str(idx))
            sym = _symbol_node(renderer, sym_name)
            props, notes = _extract_symbol_props(sym)
            try:
                where = sql_where_equal(attr, cat.get("value", ""))
            except ValueError as exc:
                comments.append(f"跳过不安全分类值: {exc}")
                continue
            item = RenderedLayer(
                source_name=layer_name, name=grass_map, layer_type="vector",
                module="d.vect",
                params={"map": grass_map, "where": where,
                        "legend_label": cat.get("label") or cat.get("value", "")},
                checked=(cat.get("render", "1") != "0"),
                fidelity="exact",
                notes=list(notes),
            )
            _apply_vector_symbol(item, props, sym.get("type", "") if sym is not None else geometry_type,
                                 _opacity_from_rgba(None, props), item.notes)
            out.append(_finalize(item, []))
        if not out:
            return [_finalize(_fallback_single(renderer, base, "所有分类值均不安全或无效"), comments)]
        if len(cats) > max_categories:
            comments.append(f"分类数 {len(cats)} 超过上限 {max_categories}，已截断")
            out[-1].fidelity = "partial"
        comments.append(f"分类字段 '{attr}' 拆分为 {len(out)} 个 d.vect where 图层")
        return _attach_note(out, comments)

    if kind == "graduatedSymbol":
        attr = renderer.get("attr", "")
        ranges = renderer.findall(".//ranges/range")
        if not attr or not ranges:
            return [_finalize(_fallback_single(renderer, base, "分级渲染缺少属性或区间"), comments)]
        out = []
        for idx, rng in enumerate(ranges[:max_categories]):
            sym = _symbol_node(renderer, rng.get("symbol", str(idx)))
            props, notes = _extract_symbol_props(sym)
            try:
                where = sql_where_range(attr, rng.get("lower"), rng.get("upper"),
                                        last=(idx == len(ranges) - 1))
            except ValueError as exc:
                comments.append(f"跳过无效分级区间: {exc}")
                continue
            item = RenderedLayer(
                source_name=layer_name, name=grass_map, layer_type="vector",
                module="d.vect",
                params={"map": grass_map, "where": where,
                        "legend_label": rng.get("label", "")},
                fidelity="exact", notes=list(notes),
            )
            _apply_vector_symbol(item, props, sym.get("type", "") if sym is not None else geometry_type,
                                 _opacity_from_rgba(None, props), item.notes)
            out.append(_finalize(item, []))
        if not out:
            return [_finalize(_fallback_single(renderer, base, "所有分级区间均无效"), comments)]
        if len(ranges) > max_categories:
            comments.append(f"分级数 {len(ranges)} 超过上限 {max_categories}，已截断")
        comments.append(f"分级字段 '{attr}' 拆分为 {len(out)} 个 d.vect where 图层")
        return _attach_note(out, comments)

    if kind in ("ruleBasedRendererV2", "rule-based"):
        rules = renderer.findall(".//rules/rule")
        out = []
        for rule in rules[:max_categories]:
            filt = (rule.get("filter") or "").strip()
            if not filt or _UNSAFE_SQL_RE.search(filt):
                comments.append(f"跳过非 SQL 规则: {filt[:60]!r}")
                continue
            sym = _symbol_node(renderer, rule.get("symbol", "0"))
            props, notes = _extract_symbol_props(sym)
            item = RenderedLayer(
                source_name=layer_name, name=grass_map, layer_type="vector",
                module="d.vect",
                params={"map": grass_map, "where": filt,
                        "legend_label": rule.get("label", "")},
                fidelity="partial", notes=list(notes),
            )
            _apply_vector_symbol(item, props, sym.get("type", "") if sym is not None else geometry_type,
                                 _opacity_from_rgba(None, props), item.notes)
            out.append(_finalize(item, []))
        if not out:
            return [_finalize(_fallback_single(renderer, base, "规则渲染器没有可映射的 SQL 规则"), comments)]
        comments.append(f"规则渲染器拆分为 {len(out)} 个 d.vect where 图层（仅 SQL 规则）")
        return _attach_note(out, comments)

    return [_finalize(_fallback_single(renderer, base, f"渲染器 '{kind}' 无 GRASS 等价语义"), comments)]


def _fallback_single(renderer: ET.Element, base: RenderedLayer, reason: str) -> RenderedLayer:
    sym = _symbol_node(renderer, "0") or renderer.find(".//symbols/symbol")
    props, _ = _extract_symbol_props(sym)
    _apply_vector_symbol(base, props, sym.get("type", "") if sym is not None else "", 100, [])
    base.fidelity = "degraded"
    base.notes.append(reason)
    return base


def _finalize(layer: RenderedLayer, notes: Iterable[str]) -> RenderedLayer:
    for note in notes:
        if note and note not in layer.notes:
            layer.notes.append(note)
    if layer.notes and layer.fidelity == "exact":
        if any("无法映射" in n or "降级" in n or "近似" in n or "不支持" in n
               or "忽略" in n or "超过上限" in n for n in layer.notes):
            layer.fidelity = "partial"
    layer.params = normalize_grass_legacy_params(layer.params)
    return layer


def _attach_note(layers: Sequence[RenderedLayer], notes: Iterable[str]) -> List[RenderedLayer]:
    for note in notes:
        for lyr in layers:
            if note and note not in lyr.notes:
                lyr.notes.append(note)
    return [_finalize(lyr, []) for lyr in layers]


def parse_grass_color_rules(text: str) -> List[ColorRule]:
    """Parse ``r.colors`` rules file: ``value|percent% R:G:B``, ``nv``, ``default``, ``end``."""
    rules: List[ColorRule] = []
    for line in text.splitlines():
        clean = line.split("#", 1)[0].strip()
        if not clean or clean.lower() == "end":
            continue
        parts = clean.split(None, 1)
        if len(parts) < 2:
            continue
        head, color_text = parts[0], parts[1].strip()
        rgb = parse_color(color_text)
        if rgb is None:
            continue
        low = head.lower()
        if low == "nv":
            rules.append(ColorRule(rgb=rgb, special="nv"))
        elif low == "default":
            rules.append(ColorRule(rgb=rgb, special="default"))
        elif low.endswith("%"):
            try:
                rules.append(ColorRule(percent=float(low[:-1]), rgb=rgb))
            except ValueError:
                continue
        else:
            try:
                rules.append(ColorRule(value=float(head), rgb=rgb))
            except ValueError:
                continue
    rules.sort(key=lambda r: (r.value is None, r.value if r.value is not None else 0.0,
                              r.percent is not None, r.percent or 0.0))
    return rules


def render_grass_color_rules(rules: Sequence[ColorRule]) -> str:
    lines: List[str] = []
    for r in rules:
        rgb = to_grass_rgb(r.rgb) or "0:0:0"
        if r.special in ("nv", "default"):
            lines.append(f"{r.special} {rgb}")
        elif r.percent is not None:
            pct = f"{r.percent:g}"
            lines.append(f"{pct}% {rgb}")
        elif r.value is not None:
            val = f"{r.value:g}"
            lines.append(f"{val} {rgb}")
    # NOTE: GRASS r.colors rules= reads plain "value R:G:B" lines; "end" is only
    # used to terminate interactive stdin, and is rejected as a syntax error in a file.
    return "\n".join(lines) + "\n"


def qgis_raster_style(
    renderer: Optional[ET.Element],
    layer_name: str,
    grass_map: str,
    min_value: float = 0.0,
    max_value: float = 255.0,
) -> List[RenderedLayer]:
    """Map QGIS raster renderer to ``d.rast`` + an ``r.colors`` rules sidecar."""
    base = RenderedLayer(source_name=layer_name, name=grass_map, layer_type="raster",
                         module="d.rast", params={"map": grass_map})
    if renderer is None:
        base.fidelity = "degraded"
        base.notes.append("缺少栅格渲染器定义，使用 GRASS 默认色表")
        return [base]

    kind = renderer.get("type") or ""
    raster_renderer = renderer.find("rasterrenderer") or renderer.find(".//pipe/rasterrenderer")
    if raster_renderer is not None:
        kind = kind or raster_renderer.get("type", "")
        for k in ("classificationMin", "classificationMax"):
            try:
                if k == "classificationMin":
                    min_value = float(raster_renderer.get(k, min_value))
                else:
                    max_value = float(raster_renderer.get(k, max_value))
            except ValueError:
                pass
        try:
            opacity = float(raster_renderer.get("opacity", "1"))
            base.opacity = max(0, min(100, int(round(opacity * 100))))
        except ValueError:
            pass

    shader = renderer.find(".//colorrampshader")
    if shader is not None:
        for k in ("min", "max"):
            try:
                if k == "min":
                    min_value = float(shader.get("min", min_value))
                else:
                    max_value = float(shader.get("max", max_value))
            except ValueError:
                pass

    if kind in ("singlebandpseudocolor", "singlebandgray", "paletted") and shader is not None:
        items = []
        for item in shader:
            if item.tag.lower() != "item":
                continue
            try:
                val = float(item.get("value", ""))
            except ValueError:
                continue
            color = parse_color(item.get("color"))
            if color is None:
                continue
            items.append((val, color))
        items.sort(key=lambda pair: pair[0])
        if not items:
            base.fidelity = "degraded"
            base.notes.append("色带为空，使用 GRASS 默认色表")
            return [base]

        interp = (shader.get("colorRampType") or "Interpolated").lower()
        rules: List[ColorRule] = []
        if interp == "discrete" and len(items) > 1:
            # GRASS interpolates between colour stops; add a pre-stop before the
            # next value to approximate QGIS discrete (step) colouring.
            for idx, (val, color) in enumerate(items):
                rules.append(ColorRule(value=val, rgb=color))
                if idx + 1 < len(items):
                    nxt = items[idx + 1][0]
                    if nxt > val:
                        eps = max((nxt - val) * 1e-6, 1e-9)
                        rules.append(ColorRule(value=val + eps * 0.5, rgb=color))
            base.notes.append("Discrete 色带以相邻阶跃点近似，GRASS 色表本质为线性插值")
            base.fidelity = "partial"
        elif interp == "exact":
            rules = [ColorRule(value=val, rgb=color) for val, color in items]
            base.notes.append("Exact 色带无 GRASS 等价模式（r.colors 会插值），已保留控制点")
            base.fidelity = "partial"
        else:
            rules = [ColorRule(value=val, rgb=color) for val, color in items]

        if base.opacity < 100:
            base.notes.append(f"栅格整体透明度 {100 - base.opacity}% 写入 .gxw layer opacity")
        base.color_rules = render_grass_color_rules(rules)
        base.color_rules_name = grass_map.replace("@", "_")
        base.post_commands = [
            f"r.colors map={grass_map} rules={base.color_rules_name}.colors"
        ]
        base.notes.append(f"已生成 r.colors 规则（{len(rules)} 个色标）")
        return [_finalize(base, [])]

    if kind in ("singlebandgray", "singlebandpseudocolor"):
        ramp = shader.find("colorRamp") if shader is not None else None
        opts = _option_dict(ramp)
        c1 = parse_color(opts.get("color1")) or (0, 0, 0, 255)
        c2 = parse_color(opts.get("color2")) or (255, 255, 255, 255)
        rules = [ColorRule(value=min_value, rgb=c1), ColorRule(value=max_value, rgb=c2)]
        base.color_rules = render_grass_color_rules(rules)
        base.color_rules_name = grass_map.replace("@", "_")
        base.post_commands = [f"r.colors map={grass_map} rules={base.color_rules_name}.colors"]
        base.fidelity = "exact"
        base.notes.append("灰度拉伸已转换为两端点 r.colors 规则")
        return [_finalize(base, [])]

    if kind == "multibandcolor":
        r = (raster_renderer or renderer).find("redBand")
        g = (raster_renderer or renderer).find("greenBand")
        b = (raster_renderer or renderer).find("blueBand")
        rb = r.findtext("band") if r is not None else "1"
        gb = g.findtext("band") if g is not None else "2"
        bb = b.findtext("band") if b is not None else "3"
        base.fidelity = "degraded"
        base.notes.append("d.rast 不支持多波段 RGB 合成；建议先执行 r.composite")
        base.post_commands = [
            f"r.composite red={rb} green={gb} blue={bb} output={grass_map}_rgb"
        ]
        return [_finalize(base, [])]

    base.fidelity = "degraded"
    base.notes.append(f"栅格渲染器 '{kind or 'unknown'}' 无直接等价，使用 GRASS 默认色表")
    return [_finalize(base, [])]


def _qgis_vector_renderer_xml(
    symbol_type: str,
    color: RGBA,
    outline: Optional[RGBA],
    width_px: int = 0,
    size_px: int = 5,
    icon: str = "basic/x",
    opacity: int = 100,
) -> str:
    alpha = int(round(opacity / 100.0 * color[3]))
    fill = to_qgis_rgba((color[0], color[1], color[2], alpha))
    outline_val = to_qgis_rgba(outline) if outline else "35,35,35,255"
    width_mm = round(width_px / _MM_TO_PX, 3)
    size_mm = round(size_px / _MM_TO_PX, 3)

    r = ET.Element("renderer-v2", {"type": "singleSymbol", "symbollevels": "0"})
    syms = ET.SubElement(r, "symbols")
    sym = ET.SubElement(syms, "symbol", {"name": "0", "type": symbol_type})
    if symbol_type == "fill":
        lyr = ET.SubElement(sym, "layer", {"class": "SimpleFill", "pass": "0"})
        ET.SubElement(lyr, "Option", {"name": "color", "type": "QString", "value": fill})
        ET.SubElement(lyr, "Option", {"name": "outline_color", "type": "QString", "value": outline_val})
        ET.SubElement(lyr, "Option", {"name": "outline_width", "type": "double", "value": str(width_mm)})
        ET.SubElement(lyr, "Option", {"name": "outline_width_unit", "type": "QString", "value": "MM"})
    elif symbol_type == "marker":
        lyr = ET.SubElement(sym, "layer", {"class": "SimpleMarker", "pass": "0"})
        ET.SubElement(lyr, "Option", {"name": "name", "type": "QString",
                                      "value": _GRASS_TO_QGIS_ICON.get(icon, "circle")})
        ET.SubElement(lyr, "Option", {"name": "color", "type": "QString", "value": fill})
        ET.SubElement(lyr, "Option", {"name": "outline_color", "type": "QString", "value": outline_val})
        ET.SubElement(lyr, "Option", {"name": "size", "type": "double", "value": str(size_mm)})
        ET.SubElement(lyr, "Option", {"name": "size_unit", "type": "QString", "value": "MM"})
    else:
        lyr = ET.SubElement(sym, "layer", {"class": "SimpleLine", "pass": "0"})
        ET.SubElement(lyr, "Option", {"name": "line_color", "type": "QString", "value": fill})
        ET.SubElement(lyr, "Option", {"name": "line_width", "type": "double", "value": str(width_mm)})
        ET.SubElement(lyr, "Option", {"name": "line_width_unit", "type": "QString", "value": "MM"})
    return ET.tostring(r, encoding="unicode")


def grass_vector_to_qgis_renderer(
    params: Dict[str, str], opacity: int = 100
) -> Tuple[str, List[str]]:
    """Reverse-map a ``d.vect`` parameter dict to a QGIS ``<renderer-v2>`` XML."""
    params = normalize_grass_legacy_params(params)
    notes: List[str] = []
    color = parse_color(params.get("color")) or (0, 103, 204, 255)
    fill_color = parse_color(params.get("fill_color")) if params.get("fill_color") not in (None, "", "none") else None
    alpha = int(round(opacity / 100.0 * 255))
    color = (color[0], color[1], color[2], alpha)
    width = 0
    try:
        width = int(float(params.get("width", "0")))
    except ValueError:
        pass
    size = 5
    try:
        size = int(float(params.get("size", "5")))
    except ValueError:
        pass

    if fill_color is not None:
        symbol_type = "fill"
        primary = fill_color
        outline = None if params.get("color") == "none" else color
        notes.append("GRASS fill_color/color 已映射为 QGIS SimpleFill 填充/描边")
    elif "icon" in params or "size" in params:
        symbol_type = "marker"
        primary = color
        outline = color
        notes.append("GRASS icon/size 已近似映射为 QGIS SimpleMarker")
    else:
        symbol_type = "line"
        primary = color
        outline = None
    xml_text = _qgis_vector_renderer_xml(
        symbol_type, primary, outline, width, size,
        params.get("icon", "basic/x"), opacity,
    )
    return xml_text, notes


def grass_color_rules_to_qgis_renderer(
    rules_text: Optional[str], opacity: int = 100,
    min_value: float = 0.0, max_value: float = 255.0,
) -> Tuple[str, List[str]]:
    """Reverse-map ``r.colors`` rules text to QGIS singlebandpseudocolor XML."""
    notes: List[str] = []
    if not rules_text:
        return "", ["未找到 r.colors 色表文件，QGIS 将使用默认灰度渲染"]

    rules = parse_grass_color_rules(rules_text)
    numeric = [r for r in rules if r.value is not None]
    percent = [r for r in rules if r.percent is not None]
    if len(numeric) < 2 and not percent:
        return "", ["r.colors 规则不足两个色标，无法还原色带"]

    render_rules: List[ColorRule] = list(numeric)
    for p in percent:
        val = min_value + (max_value - min_value) * (p.percent or 0.0) / 100.0
        render_rules.append(ColorRule(value=val, rgb=p.rgb))
    if not render_rules:
        return "", ["无法解析 r.colors 色标"]
    render_rules.sort(key=lambda r: r.value if r.value is not None else 0.0)

    r = ET.Element("renderer-v2", {"type": "singlebandpseudocolor", "symbollevels": "0"})
    rr = ET.SubElement(r, "rasterrenderer", {
        "opacity": f"{max(0.0, min(1.0, opacity / 100.0)):g}",
        "alpha": "1", "band": "1", "type": "singlebandpseudocolor",
        "classificationMin": f"{min_value:g}", "classificationMax": f"{max_value:g}",
    })
    shader = ET.SubElement(rr, "rastershader")
    ramp = ET.SubElement(shader, "colorrampshader", {
        "colorRampType": "Interpolated", "classificationMode": "1", "clip": "0",
        "min": f"{min_value:g}", "max": f"{max_value:g}",
    })
    for rule in render_rules:
        c = rule.rgb
        ET.SubElement(ramp, "item", {
            "alpha": str(c[3]), "value": f"{rule.value:g}",
            "label": f"{rule.value:g}", "color": to_hex(c),
        })
    ET.SubElement(rr, "rasterTransparency")
    if percent:
        notes.append("百分比色标按 min/max 区间换算为 QGIS 数值色标")
    if any(r.special for r in rules):
        notes.append("r.colors 的 nv/default 项在 QGIS 色带中无直接对应，已忽略")
    return ET.tostring(r, encoding="unicode"), notes
