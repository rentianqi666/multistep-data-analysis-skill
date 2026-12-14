#!/usr/bin/env python3
"""pgstyle.py - shared style engine for the figure-series style lock skill.

The module is dependency-free (Python 3.8+ standard library only) so it can run
inside an evaluation container that has no third-party packages.

It provides four things:

1. token loading and colour-role resolution (``load_tokens``, ``resolve_role``)
2. SVG restyling that keeps geometry, ids and text intact (``restyle_svg``)
3. a stable style fingerprint for cross-figure consistency checks
4. small geometry helpers shared by the builders

Everything that changes a figure is expressed as a change of a documented token
value, so a re-run produces byte-identical output (the module never reads the
clock, the locale or the network).
"""

from __future__ import annotations

import colorsys
import hashlib
import json
import math
import re
import xml.etree.ElementTree as ET
from pathlib import Path

SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"

ET.register_namespace("", SVG_NS)
ET.register_namespace("xlink", XLINK_NS)

INK = "ink"
SURFACE = "surface"

PAINT_PROPS = ("fill", "stroke", "stop-color", "flood-color", "color")
SKIP_PAINTS = {"none", "transparent", "currentcolor", "inherit", ""}


# --------------------------------------------------------------------------
# tokens
# --------------------------------------------------------------------------


def find_tokens(explicit: str | None = None) -> Path:
    """Return the token file: explicit path, $PGSTYLE_TOKENS, or ../style/tokens.json."""
    if explicit:
        return Path(explicit).expanduser()
    import os

    env = os.environ.get("PGSTYLE_TOKENS")
    if env:
        return Path(env).expanduser()
    here = Path(__file__).resolve().parent
    for candidate in (
        here.parent / "style" / "tokens.json",
        Path.cwd() / "style" / "tokens.json",
        Path("/skills/weekly-skill/style/tokens.json"),
    ):
        if candidate.is_file():
            return candidate
    raise SystemExit("pgstyle: cannot locate style/tokens.json (pass --tokens)")


def load_tokens(path: str | None = None) -> dict:
    with open(find_tokens(path), "r", encoding="utf-8") as handle:
        tokens = json.load(handle)
    tokens.setdefault("_source", str(find_tokens(path)))
    return tokens


def roles(tokens: dict) -> dict:
    return tokens["palette"]["roles"]


def role_hex(tokens: dict, role: str) -> str:
    palette = roles(tokens)
    if role not in palette:
        raise KeyError("unknown colour role %r (known: %s)" % (role, ", ".join(sorted(palette))))
    return palette[role]


def tint(tokens: dict, role: str, ratio: float = 0.88) -> str:
    """The documented light fill for a role: role mixed into the surface colour."""
    return mix(role_hex(tokens, role), roles(tokens)["surface"], ratio)


def allowed_colors(tokens: dict) -> set:
    """Every solid colour a figure may use: palette roles plus their tints."""
    palette = roles(tokens)
    colors = {value.upper() for value in palette.values()}
    for role in palette:
        colors.add(tint(tokens, role).upper())
    return colors


def icon_stroke(tokens: dict) -> float:
    return float(tokens.get("geometry", {}).get("icon_stroke", 1.6))


def tokens_digest(tokens: dict) -> str:
    """Stable digest of the visual configuration, ignoring loader metadata."""
    clean = {key: value for key, value in tokens.items() if not str(key).startswith("_")}
    body = json.dumps(clean, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(body.encode("utf-8")).hexdigest()[:16]


# --------------------------------------------------------------------------
# colour helpers
# ---------------------------------------------------------------------------


def parse_hex(value: str) -> tuple[int, int, int] | None:
    text = value.strip().lower()
    if text.startswith("#"):
        text = text[1:]
    if len(text) == 3:
        text = "".join(ch * 2 for ch in text)
    if len(text) != 6 or not re.fullmatch(r"[0-9a-f]{6}", text):
        return None
    return int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16)


def to_hex(rgb) -> str:
    return "#%02X%02X%02X" % tuple(max(0, min(255, int(round(v)))) for v in rgb)


def _srgb_to_lab(rgb) -> tuple[float, float, float]:
    def linear(channel: float) -> float:
        channel = channel / 255.0
        return channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4

    r, g, b = (linear(v) for v in rgb)
    x = r * 0.4124 + g * 0.3576 + b * 0.1805
    y = r * 0.2126 + g * 0.7152 + b * 0.0722
    z = r * 0.0193 + g * 0.1192 + b * 0.9505
    xn, yn, zn = 0.95047, 1.0, 1.08883

    def f(t: float) -> float:
        return t ** (1 / 3) if t > 0.008856 else (7.787 * t) + (16 / 116)

    fx, fy, fz = f(x / xn), f(y / yn), f(z / zn)
    return (116 * fy) - 16, 500 * (fx - fy), 200 * (fy - fz)


def lab_distance(first, second) -> float:
    a = _srgb_to_lab(first)
    b = _srgb_to_lab(second)
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)))


def resolve_role(tokens: dict, color: str) -> tuple[str, str] | None:
    """Map a paint value to a palette role.

    Returns ``(role, hex)`` or ``None`` when the value is not a solid colour we
    are allowed to touch (``none``, ``url(#gradient)``, ``currentColor``).
    """
    if color is None:
        return None
    text = str(color).strip()
    if not text or text.lower() in SKIP_PAINTS or text.startswith("url("):
        return None
    palette = roles(tokens)
    alias = tokens["palette"].get("aliases", {})
    key = text.lower() if text.startswith("#") else "#" + text.lower()
    if key in alias:
        role = alias[key]
        return role, palette[role]
    rgb = parse_hex(text)
    if rgb is None:
        return None
    for role, hex_value in palette.items():
        target = parse_hex(hex_value)
        if target == rgb:
            return role, hex_value
    for role in palette:
        target = parse_hex(tint(tokens, role))
        if target == rgb:
            return role + "-tint", tint(tokens, role)

    hue, lightness, saturation = colorsys.rgb_to_hls(*[channel / 255.0 for channel in rgb])
    chromatic = [role for role in palette if role not in ("ink", "muted", "rule", "surface", "panel", "neutral")]

    # A coloured value keeps its hue: a light blue stays blue (as the blue role's
    # tint), never collapses into the grey "rule" role just because both are light.
    if saturation >= 0.12 and chromatic:
        def hue_distance(role: str) -> float:
            role_hue = colorsys.rgb_to_hls(*[channel / 255.0 for channel in parse_hex(palette[role])])[0]
            delta = abs(hue - role_hue)
            return min(delta, 1.0 - delta)

        best = min(chromatic, key=hue_distance)
        if lightness >= 0.80:
            return best + "-tint", tint(tokens, best)
        return best, palette[best]

    # Achromatic values are ranked by lightness, which is what tells text from rules.
    if lightness < 0.25:
        return "ink", palette["ink"]
    if lightness < 0.55:
        return "muted", palette["muted"]
    if lightness < 0.82:
        return "neutral", palette["neutral"]
    if lightness < 0.97:
        return "rule", palette["rule"]
    return "surface", palette["surface"]


# --------------------------------------------------------------------------
# SVG plumbing
# --------------------------------------------------------------------------


def _tag(element) -> str:
    return element.tag.split("}")[-1] if isinstance(element.tag, str) else ""


def _style_map(element) -> dict:
    raw = element.get("style") or ""
    result = {}
    for chunk in raw.split(";"):
        if ":" in chunk:
            key, value = chunk.split(":", 1)
            result[key.strip().lower()] = value.strip()
    return result


def _set_prop(element, name: str, value: str) -> None:
    element.set(name, value)
    style = _style_map(element)
    if name in style and style[name] != value:
        style[name] = value
        element.set("style", ";".join("%s:%s" % item for item in style.items()))


def _get_prop(element, name: str):
    style = _style_map(element)
    if name in style:
        return style[name]
    return element.get(name)


def _float(value, default=None):
    if value is None:
        return default
    text = str(value).strip().replace("px", "")
    try:
        return float(text)
    except ValueError:
        return default


def parse_svg(text: str):
    return ET.fromstring(text)


def serialize_svg(root) -> str:
    body = ET.tostring(root, encoding="unicode")
    if not body.startswith("<?xml"):
        body = '<?xml version="1.0" encoding="UTF-8"?>\n' + body
    return body if body.endswith("\n") else body + "\n"


def iter_elements(root):
    for element in root.iter():
        yield element


def view_box(root) -> tuple[float, float, float, float]:
    raw = root.get("viewBox")
    if raw:
        parts = [float(p) for p in re.split(r"[,\s]+", raw.strip()) if p]
        if len(parts) == 4:
            return parts[0], parts[1], parts[2], parts[3]
    width = _float(root.get("width"), 0) or 0
    height = _float(root.get("height"), 0) or 0
    return 0.0, 0.0, width, height


# --------------------------------------------------------------------------
# restyling
# --------------------------------------------------------------------------


def _snap(value: float, choices) -> float:
    return min(choices, key=lambda candidate: abs(candidate - value))


def font_size_plan(root, tokens: dict) -> dict:
    """Map a figure's own type sizes onto the token scale by hierarchy.

    Snapping each size to the nearest token size independently lets two figures
    keep different hierarchies (a 27px title in one, a 34px title in the other).
    Anchoring the median text size to the token ``label`` size and scaling the
    rest by the same ratio keeps the relative hierarchy while putting every
    figure's body text on the same size.
    """
    sizes = []
    for element in iter_elements(root):
        if _tag(element) in ("text", "tspan"):
            value = _float(_get_prop(element, "font-size"))
            if value and value > 0:
                sizes.append(value)
    if not sizes:
        return {}
    ordered = sorted(sizes)
    anchor = ordered[len(ordered) // 2]
    if anchor <= 0:
        return {}
    label_size = float(tokens["typography"]["sizes"]["label"])
    allowed = [float(v) for v in tokens["typography"]["sizes"].values()]
    plan = {}
    for size in {round(value, 2) for value in sizes}:
        plan[size] = _snap(size * (label_size / anchor), allowed)
    return plan


def _rewrite_gradient_fills(root, tokens: dict) -> list[str]:
    """Replace ``fill="url(#grad)"`` with the role hex of the gradient's mean stop."""
    gradients = {}
    for element in iter_elements(root):
        if _tag(element) in ("linearGradient", "radialGradient") and element.get("id"):
            gradients[element.get("id")] = element
    warnings = []
    if not gradients:
        return warnings
    for element in iter_elements(root):
        for prop in ("fill", "stroke"):
            value = _get_prop(element, prop)
            if not value or not str(value).startswith("url("):
                continue
            match = re.search(r"url\(#([^)]+)\)", str(value))
            if not match:
                continue
            gradient = gradients.get(match.group(1))
            if gradient is None:
                continue
            stops = [s for s in gradient.iter() if _tag(s) == "stop"]
            if not stops:
                continue
            averages = []
            for stop in stops:
                color = _get_prop(stop, "stop-color") or stop.get("stop-color")
                rgb = parse_hex(color) if color else None
                if rgb:
                    averages.append(rgb)
            if not averages:
                continue
            mean = tuple(sum(channel) / len(averages) for channel in zip(*averages))
            resolved = resolve_role(tokens, to_hex(mean))
            if resolved:
                _set_prop(element, prop, resolved[1])
                warnings.append("%s %s gradient -> %s" % (_tag(element), prop, resolved[0]))
    return warnings


def restyle_svg(text: str, tokens: dict, *, keep_geometry: bool = True) -> tuple[str, dict]:
    """Apply the style lock to an existing SVG.

    Geometry, ids, text content and grouping are preserved; only paint values,
    type and stroke attributes change. Returns ``(svg_text, report)``.
    """
    root = parse_svg(text)
    palette = roles(tokens)
    allowed_widths = [float(v) for v in tokens["stroke"]["widths"].values()]
    allowed_sizes = [float(v) for v in tokens["typography"]["sizes"].values()]
    size_plan = font_size_plan(root, tokens)
    report = {
        "colors_mapped": {},
        "colors_left_alone": [],
        "font_sizes_snapped": {},
        "stroke_widths_snapped": {},
        "texts": 0,
        "gradient_rewrites": [],
        "root": None,
    }

    report["gradient_rewrites"] = _rewrite_gradient_fills(root, tokens)

    for element in iter_elements(root):
        name = _tag(element)
        if name in ("linearGradient", "radialGradient", "pattern", "filter", "mask"):
            continue
        for prop in PAINT_PROPS:
            value = _get_prop(element, prop)
            if value is None:
                continue
            resolved = resolve_role(tokens, value)
            if resolved is None:
                if str(value).strip().lower() not in SKIP_PAINTS and not str(value).startswith("url("):
                    report["colors_left_alone"].append(str(value))
                continue
            role, hex_value = resolved
            if str(value).strip().upper() != hex_value.upper():
                _set_prop(element, prop, hex_value)
                report["colors_mapped"][role] = report["colors_mapped"].get(role, 0) + 1
            if prop in ("fill", "stroke"):
                opacity = _get_prop(element, prop + "-opacity")
                if opacity is None and prop == "stroke" and _get_prop(element, "stroke") == hex_value:
                    element.set("stroke-opacity", "1")

        if name in ("path", "line", "polyline", "polygon", "rect", "circle", "ellipse"):
            _set_prop(element, "stroke-linecap", tokens["stroke"]["caps"])
            _set_prop(element, "stroke-linejoin", tokens["stroke"]["joins"])
            width = _float(_get_prop(element, "stroke-width"))
            if width is not None:
                snapped = _snap(width, allowed_widths)
                if abs(snapped - width) > 1e-6:
                    _set_prop(element, "stroke-width", ("%g" % snapped))
                    report["stroke_widths_snapped"]["%g" % width] = "%g" % snapped

        if name in ("text", "tspan"):
            report["texts"] += 1
            _set_prop(element, "font-family", tokens["typography"]["family_stack"])
            size = _float(_get_prop(element, "font-size"))
            if size is not None:
                snapped = size_plan.get(round(size, 2)) or _snap(size, allowed_sizes)
                if abs(snapped - size) > 1e-6:
                    _set_prop(element, "font-size", "%g" % snapped)
                    key = "%g" % size
                    report["font_sizes_snapped"][key] = "%g" % snapped
            weight = _get_prop(element, "font-weight")
            if weight is not None and str(weight) not in ("normal", "bold"):
                numeric = _float(weight)
                if numeric is not None:
                    _set_prop(element, "font-weight", "700" if numeric >= 600 else "400")

    _ensure_root_style(root, tokens)
    _ensure_background(root, tokens)
    report["root"] = {"viewBox": root.get("viewBox"), "width": root.get("width"), "height": root.get("height")}
    report["colors_used"] = sorted({_get_prop(e, p) for e in iter_elements(root) for p in ("fill", "stroke")
                                    if _get_prop(e, p) and str(_get_prop(e, p)).startswith("#")})
    return serialize_svg(root), report


def _ensure_root_style(root, tokens: dict) -> None:
    """Add a scoped <style> block so class-based renderers keep the same fonts."""
    for child in list(root):
        if _tag(child) == "style" and (child.get("id") or "") == "pgstyle":
            root.remove(child)
    style = ET.Element("{%s}style" % SVG_NS)
    style.set("id", "pgstyle")
    style.set("type", "text/css")
    family = tokens["typography"]["family_stack"]
    style.text = (
        "text,tspan{font-family:%s;}" % family
        + "text{font-kerning:normal;text-rendering:geometricPrecision;}"
        + ".pg-rule{stroke:%s;stroke-width:%g;}"
        % (role_hex(tokens, "rule"), float(tokens["stroke"]["widths"]["hairline"]))
    )
    root.insert(0, style)


def _ensure_background(root, tokens: dict) -> None:
    """Guarantee an opaque background so PNG previews share one canvas colour."""
    width, height = view_box(root)[2], view_box(root)[3]
    for child in list(root):
        if _tag(child) == "rect" and (child.get("id") or "") == "pgstyle-bg":
            root.remove(child)
    background = ET.Element("{%s}rect" % SVG_NS)
    background.set("id", "pgstyle-bg")
    background.set("x", "0")
    background.set("y", "0")
    background.set("width", "%g" % width)
    background.set("height", "%g" % height)
    background.set("fill", role_hex(tokens, tokens["figure"]["background"]))
    root.insert(1 if len(root) else 0, background)


# --------------------------------------------------------------------------
# fingerprint
# --------------------------------------------------------------------------


def fingerprint(svg_text: str, tokens: dict) -> dict:
    """Describe the style surface a grader can see, independent of content.

    Symbol definitions inside <defs> are skipped: their 1.6px icon stroke is
    part of the icon grid, not part of the figure's stroke scale, and counting
    it would make a figure that uses icons look inconsistent with one that has
    no icons at all.
    """
    root = parse_svg(svg_text)
    palette = roles(tokens)
    role_by_hex = {value.upper(): role for role, value in palette.items()}
    for role in palette:
        role_by_hex.setdefault(tint(tokens, role).upper(), role + "-tint")
    skip = set()
    for element in iter_elements(root):
        if _tag(element) in ("defs", "symbol"):
            for descendant in element.iter():
                if descendant is not element:
                    skip.add(id(descendant))
    colors = set()
    families = set()
    sizes = set()
    widths = set()
    for element in iter_elements(root):
        if id(element) in skip:
            continue
        for prop in ("fill", "stroke"):
            value = _get_prop(element, prop)
            if value and str(value).startswith("#"):
                colors.add(role_by_hex.get(str(value).upper(), str(value).upper()))
        if _tag(element) in ("text", "tspan"):
            family = _get_prop(element, "font-family") or ""
            if family:
                families.add(re.sub(r"\s+", " ", str(family)).strip())
            size = _float(_get_prop(element, "font-size"))
            if size:
                sizes.add("%g" % size)
        if _tag(element) in ("path", "line", "polyline", "polygon", "rect", "circle", "ellipse"):
            width = _float(_get_prop(element, "stroke-width"))
            if width:
                widths.add("%g" % width)
    body = json.dumps(
        {"colors": sorted(colors), "families": sorted(families), "sizes": sorted(sizes, key=float), "widths": sorted(widths, key=float)},
        sort_keys=True,
    )
    return {
        "colors": sorted(colors),
        "font_families": sorted(families),
        "font_sizes": sorted(sizes, key=float),
        "stroke_widths": sorted(widths, key=float),
        "digest": hashlib.sha256(body.encode("utf-8")).hexdigest()[:16],
    }


# --------------------------------------------------------------------------
# geometry helpers shared by the builders
# --------------------------------------------------------------------------


def escape_text(value: str) -> str:
    return (
        str(value)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def rounded_rect_path(x, y, w, h, r) -> str:
    r = max(0.0, min(r, w / 2, h / 2))
    return (
        "M %(x).2f %(y0).2f H %(x1).2f A %(r).2f %(r).2f 0 0 1 %(x1).2f %(y1r).2f "
        "V %(y1).2f A %(r).2f %(r).2f 0 0 1 %(x1r).2f %(y1).2f H %(x0r).2f "
        "A %(r).2f %(r).2f 0 0 1 %(x0).2f %(y1r).2f V %(y0r).2f A %(r).2f %(r).2f 0 0 1 %(xr).2f %(y0).2f Z"
    ) % {
        "x": x,
        "y0": y,
        "x1": x + w,
        "y1": y + h,
        "xr": x + r,
        "x0": x,
        "y0r": y + r,
        "y1r": y + h - r,
        "x1r": x + w - r,
        "x0r": x,
        "r": r,
    }


def arrow_head_path(x, y, angle_deg, size) -> str:
    angle = math.radians(angle_deg)
    wing = math.radians(28)
    left = (x - size * math.cos(angle - wing), y - size * math.sin(angle - wing))
    right = (x - size * math.cos(angle + wing), y - size * math.sin(angle + wing))
    return "M %.2f %.2f L %.2f %.2f L %.2f %.2f Z" % (x, y, left[0], left[1], right[0], right[1])


def luminance(hex_color: str) -> float:
    rgb = parse_hex(hex_color) or (0, 0, 0)
    return 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]


def readable_ink(background_hex: str) -> str:
    return "#FFFFFF" if luminance(background_hex) < 140 else "#1F2328"


def mix(first: str, second: str, ratio: float) -> str:
    a = parse_hex(first) or (0, 0, 0)
    b = parse_hex(second) or (0, 0, 0)
    return to_hex([a[i] * (1 - ratio) + b[i] * ratio for i in range(3)])
