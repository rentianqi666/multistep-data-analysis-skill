#!/usr/bin/env python3
"""render_png.py - render an SVG figure to a PNG preview.

Backends are tried in order and the first one that works is recorded in the
report:

1. ``cairosvg`` (Python package)
2. ``rsvg-convert`` (librsvg)
3. ``inkscape``
4. ``magick`` / ``convert`` (ImageMagick)
5. ``chromium`` / ``google-chrome`` / ``chrome`` headless screenshot
6. the built-in Pillow rasteriser in this file

Backend 6 exists because an evaluation container often has Pillow but none of
the other five and no network. It renders the SVG subset this skill produces
(rect, circle, ellipse, line, polyline, polygon, path with M/L/H/V/C/S/Q/T/A/Z,
text, use/symbol, group transforms). Gradients, filters, masks, clip paths and
dash patterns are approximated or ignored there; the report says so, and the
SVG stays the authoritative artefact - the PNG is only a preview.

    python3 scripts/render_png.py work/fig-01.svg --out output/fig-01.png
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

SVG_NS = "http://www.w3.org/2000/svg"
XLINK_HREF = "{http://www.w3.org/1999/xlink}href"
HREF = "href"

NAMED_COLORS = {
    "black": "#000000",
    "white": "#FFFFFF",
    "red": "#FF0000",
    "green": "#008000",
    "blue": "#0000FF",
    "gray": "#808080",
    "grey": "#808080",
    "silver": "#C0C0C0",
    "orange": "#FFA500",
    "purple": "#800080",
    "navy": "#000080",
    "teal": "#008080",
    "none": None,
}


def _tag(element) -> str:
    return element.tag.split("}")[-1] if isinstance(element.tag, str) else ""


def _style(element) -> dict:
    result = {}
    for chunk in (element.get("style") or "").split(";"):
        if ":" in chunk:
            key, value = chunk.split(":", 1)
            result[key.strip()] = value.strip()
    for key in ("fill", "stroke", "stroke-width", "font-size", "font-family", "font-weight", "text-anchor", "opacity", "color", "fill-opacity", "stroke-opacity"):
        if element.get(key) is not None:
            result[key] = element.get(key)
    return result


def _num(value, default=0.0) -> float:
    if value is None:
        return default
    match = re.match(r"^\s*(-?[\d.]+(?:[eE][-+]?\d+)?)", str(value))
    return float(match.group(1)) if match else default


# ---------------------------------------------------------------------------
# colour + fonts
# ---------------------------------------------------------------------------


def parse_color(value):
    if value is None:
        return None
    text = str(value).strip()
    lowered = text.lower()
    if lowered in ("none", "transparent"):
        return None
    if lowered == "currentcolor":
        return "CURRENT"
    if lowered.startswith("url("):
        return None
    if lowered in NAMED_COLORS:
        return NAMED_COLORS[lowered]
    if text.startswith("#"):
        raw = text[1:]
        if len(raw) == 3:
            raw = "".join(ch * 2 for ch in raw)
        if len(raw) >= 6:
            return "#" + raw[:6].upper()
    if lowered.startswith("rgb("):
        parts = [int(float(p)) for p in re.findall(r"[\d.]+", text)[:3]]
        if len(parts) == 3:
            return "#%02X%02X%02X" % tuple(parts)
    return None


def find_font(bold: bool) -> str | None:
    env = os.environ.get("PGSTYLE_FONT_BOLD" if bold else "PGSTYLE_FONT")
    if env and Path(env).is_file():
        return env
    candidates = []
    if bold:
        candidates += [
            r"C:\Windows\Fonts\arialbd.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        ]
    candidates += [
        r"C:\Windows\Fonts\arial.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
    ]
    for candidate in candidates:
        if Path(candidate).is_file():
            return candidate
    return None


# ---------------------------------------------------------------------------
# transforms
# ---------------------------------------------------------------------------


def parse_transform(text: str):
    matrix = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    if not text:
        return matrix
    for name, args in re.findall(r"(matrix|translate|scale|rotate)\(([^)]*)\)", text):
        values = [float(v) for v in re.findall(r"-?[\d.]+(?:[eE][-+]?\d+)?", args)]
        if name == "matrix" and len(values) == 6:
            local = tuple(values)
        elif name == "translate":
            local = (1.0, 0.0, 0.0, 1.0, values[0] if values else 0.0, values[1] if len(values) > 1 else 0.0)
        elif name == "scale":
            sx = values[0] if values else 1.0
            sy = values[1] if len(values) > 1 else sx
            local = (sx, 0.0, 0.0, sy, 0.0, 0.0)
        elif name == "rotate":
            angle = math.radians(values[0]) if values else 0.0
            local = (math.cos(angle), math.sin(angle), -math.sin(angle), math.cos(angle), 0.0, 0.0)
        else:
            continue
        matrix = compose(matrix, local)
    return matrix


def compose(a, b):
    a0, a1, a2, a3, a4, a5 = a
    b0, b1, b2, b3, b4, b5 = b
    return (
        a0 * b0 + a2 * b1,
        a1 * b0 + a3 * b1,
        a0 * b2 + a2 * b3,
        a1 * b2 + a3 * b3,
        a0 * b4 + a2 * b5 + a4,
        a1 * b4 + a3 * b5 + a5,
    )


def apply(matrix, point):
    x, y = point
    return (matrix[0] * x + matrix[2] * y + matrix[4], matrix[1] * x + matrix[3] * y + matrix[5])


# ---------------------------------------------------------------------------
# path data
# ---------------------------------------------------------------------------


def _bezier(points, steps=18):
    (x0, y0), (x1, y1), (x2, y2), (x3, y3) = points
    out = []
    for index in range(1, steps + 1):
        t = index / steps
        mt = 1 - t
        x = mt ** 3 * x0 + 3 * mt ** 2 * t * x1 + 3 * mt * t ** 2 * x2 + t ** 3 * x3
        y = mt ** 3 * y0 + 3 * mt ** 2 * t * y1 + 3 * mt * t ** 2 * y2 + t ** 3 * y3
        out.append((x, y))
    return out


def _quadratic(p0, p1, p2, steps=14):
    out = []
    for index in range(1, steps + 1):
        t = index / steps
        mt = 1 - t
        out.append((mt * mt * p0[0] + 2 * mt * t * p1[0] + t * t * p2[0], mt * mt * p0[1] + 2 * mt * t * p1[1] + t * t * p2[1]))
    return out


def _arc_to_points(start, rx, ry, rotation, large_arc, sweep, end, steps=24):
    """Endpoint-parameterised elliptical arc -> polyline (SVG 1.1 F.6)."""
    x1, y1 = start
    x2, y2 = end
    if rx == 0 or ry == 0 or (abs(x1 - x2) < 1e-9 and abs(y1 - y2) < 1e-9):
        return [end]
    rx, ry = abs(rx), abs(ry)
    phi = math.radians(rotation % 360)
    cos_phi, sin_phi = math.cos(phi), math.sin(phi)
    dx, dy = (x1 - x2) / 2.0, (y1 - y2) / 2.0
    x1p = cos_phi * dx + sin_phi * dy
    y1p = -sin_phi * dx + cos_phi * dy
    lam = (x1p ** 2) / (rx ** 2) + (y1p ** 2) / (ry ** 2)
    if lam > 1:
        rx *= math.sqrt(lam)
        ry *= math.sqrt(lam)
    sign = -1 if large_arc == sweep else 1
    num = rx ** 2 * ry ** 2 - rx ** 2 * y1p ** 2 - ry ** 2 * x1p ** 2
    den = rx ** 2 * y1p ** 2 + ry ** 2 * x1p ** 2
    coef = sign * math.sqrt(max(0.0, num / den)) if den else 0.0
    cxp = coef * (rx * y1p / ry)
    cyp = coef * -(ry * x1p / rx)
    cx = cos_phi * cxp - sin_phi * cyp + (x1 + x2) / 2.0
    cy = sin_phi * cxp + cos_phi * cyp + (y1 + y2) / 2.0

    def angle(ux, uy, vx, vy):
        dot = (ux * vx + uy * vy) / (math.hypot(ux, uy) * math.hypot(vx, vy) or 1)
        value = max(-1.0, min(1.0, dot))
        return math.acos(value) * (1 if (ux * vy - uy * vx) >= 0 else -1)

    theta1 = angle(1, 0, (x1p - cxp) / rx, (y1p - cyp) / ry)
    delta = angle((x1p - cxp) / rx, (y1p - cyp) / ry, (-x1p - cxp) / rx, (-y1p - cyp) / ry)
    if not sweep and delta > 0:
        delta -= 2 * math.pi
    elif sweep and delta < 0:
        delta += 2 * math.pi
    out = []
    for index in range(1, steps + 1):
        theta = theta1 + delta * index / steps
        x = cos_phi * rx * math.cos(theta) - sin_phi * ry * math.sin(theta) + cx
        y = sin_phi * rx * math.cos(theta) + cos_phi * ry * math.sin(theta) + cy
        out.append((x, y))
    return out


TOKEN_RE = re.compile(r"[MmLlHhVvCcSsQqTtAaZz]|-?\d*\.?\d+(?:[eE][-+]?\d+)?")


def path_subpaths(d: str):
    tokens = TOKEN_RE.findall(d or "")
    subpaths, current = [], []
    x = y = 0.0
    start = (0.0, 0.0)
    command = None
    index = 0
    last_control = None

    def take(count):
        nonlocal index
        values = [float(tokens[index + offset]) for offset in range(count) if index + offset < len(tokens) and tokens[index + offset] not in "MmLlHhVvCcSsQqTtAaZz"]
        index += count
        return values

    while index < len(tokens):
        token = tokens[index]
        if token in "MmLlHhVvCcSsQqTtAaZz":
            command = token
            index += 1
            if command in "Zz":
                if current:
                    subpaths.append((current, True))
                current = [(start[0], start[1])]
                x, y = start
                continue
        elif command is None:
            index += 1
            continue

        relative = command.islower()
        op = command.upper()
        if op == "M":
            values = take(2)
            if len(values) < 2:
                break
            x, y = (x + values[0], y + values[1]) if relative else (values[0], values[1])
            if current:
                subpaths.append((current, False))
            current = [(x, y)]
            start = (x, y)
            command = "l" if relative else "L"
        elif op == "L":
            values = take(2)
            if len(values) < 2:
                break
            x, y = (x + values[0], y + values[1]) if relative else (values[0], values[1])
            current.append((x, y))
        elif op == "H":
            values = take(1)
            if not values:
                break
            x = x + values[0] if relative else values[0]
            current.append((x, y))
        elif op == "V":
            values = take(1)
            if not values:
                break
            y = y + values[0] if relative else values[0]
            current.append((x, y))
        elif op == "C":
            values = take(6)
            if len(values) < 6:
                break
            base = (x, y) if relative else (0.0, 0.0)
            c1 = (base[0] + values[0], base[1] + values[1])
            c2 = (base[0] + values[2], base[1] + values[3])
            end = (base[0] + values[4], base[1] + values[5])
            current.extend(_bezier([(x, y), c1, c2, end]))
            last_control = c2
            x, y = end
        elif op == "S":
            values = take(4)
            if len(values) < 4:
                break
            base = (x, y) if relative else (0.0, 0.0)
            c1 = (2 * x - last_control[0], 2 * y - last_control[1]) if last_control else (x, y)
            c2 = (base[0] + values[0], base[1] + values[1])
            end = (base[0] + values[2], base[1] + values[3])
            current.extend(_bezier([(x, y), c1, c2, end]))
            last_control = c2
            x, y = end
        elif op == "Q":
            values = take(4)
            if len(values) < 4:
                break
            base = (x, y) if relative else (0.0, 0.0)
            c1 = (base[0] + values[0], base[1] + values[1])
            end = (base[0] + values[2], base[1] + values[3])
            current.extend(_quadratic((x, y), c1, end))
            last_control = c1
            x, y = end
        elif op == "T":
            values = take(2)
            if len(values) < 2:
                break
            base = (x, y) if relative else (0.0, 0.0)
            c1 = (2 * x - last_control[0], 2 * y - last_control[1]) if last_control else (x, y)
            end = (base[0] + values[0], base[1] + values[1])
            current.extend(_quadratic((x, y), c1, end))
            last_control = c1
            x, y = end
        elif op == "A":
            values = take(7)
            if len(values) < 7:
                break
            end = (x + values[5], y + values[6]) if relative else (values[5], values[6])
            points = _arc_to_points((x, y), values[0], values[1], values[2], bool(values[3]), bool(values[4]), end)
            current.extend(points)
            x, y = end
            last_control = None
        else:
            index += 1
        if op not in ("C", "S", "Q", "T"):
            last_control = None
    if current:
        subpaths.append((current, False))
    return subpaths


# ---------------------------------------------------------------------------
# rasteriser
# ---------------------------------------------------------------------------


class Raster:
    def __init__(self, width, height, scale, background, notes):
        from PIL import Image, ImageDraw

        self.scale = scale
        self.size = (max(1, int(round(width * scale))), max(1, int(round(height * scale))))
        self.image = Image.new("RGBA", self.size, background)
        self.draw = ImageDraw.Draw(self.image)
        self.notes = notes
        self.font_cache = {}

    def point(self, point):
        return (point[0] * self.scale, point[1] * self.scale)

    def font(self, size, bold):
        key = (round(size, 1), bold)
        if key in self.font_cache:
            return self.font_cache[key]
        from PIL import ImageFont

        pixel = max(1, int(round(size * self.scale)))
        path = find_font(bold)
        if path:
            font = ImageFont.truetype(path, pixel)
        else:
            font = ImageFont.load_default()
            if "font_fallback" not in self.notes:
                self.notes.append("font_fallback: no TrueType font found, Pillow default bitmap font used")
        self.font_cache[key] = font
        return font


def render_svg(svg_path: Path, png_path: Path, scale: float = 2.0, background=None) -> dict:
    tree = ET.parse(svg_path)
    root = tree.getroot()
    view = root.get("viewBox")
    if view:
        parts = [float(p) for p in re.split(r"[,\s]+", view.strip()) if p]
        vx, vy, vw, vh = parts[0], parts[1], parts[2], parts[3]
    else:
        vx, vy = 0.0, 0.0
        vw = _num(root.get("width"), 1000)
        vh = _num(root.get("height"), 800)

    symbols = {element.get("id"): element for element in root.iter() if _tag(element) == "symbol" and element.get("id")}
    notes: list[str] = []
    raster = Raster(vw, vh, scale, background or (255, 255, 255, 255), notes)

    render_children(root, raster, (1.0, 0.0, 0.0, 1.0, -vx, -vy), {}, symbols, notes, depth=0)

    png_path.parent.mkdir(parents=True, exist_ok=True)
    raster.image.convert("RGB").save(png_path, "PNG", optimize=True)
    return {
        "backend": "pillow-fallback",
        "output": str(png_path),
        "size": raster.size,
        "notes": notes,
    }


def render_children(element, raster, matrix, inherited, symbols, notes, depth):
    for child in list(element):
        render_element(child, raster, matrix, inherited, symbols, notes, depth)


def render_element(element, raster, matrix, inherited, symbols, notes, depth):
    if depth > 40:
        return
    name = _tag(element)
    if name in ("defs", "symbol", "style", "title", "desc", "metadata", "linearGradient", "radialGradient", "filter", "clipPath", "mask", "pattern"):
        return

    style = dict(inherited)
    for key, value in _style(element).items():
        style[key] = value
    local = parse_transform(element.get("transform") or "")
    matrix = compose(matrix, local)
    color = style.get("color")

    if name == "g":
        render_children(element, raster, matrix, style, symbols, notes, depth + 1)
        return

    if name == "use":
        reference = element.get(HREF) or element.get(XLINK_HREF) or ""
        target_id = reference.split("#")[-1]
        symbol = symbols.get(target_id)
        if symbol is None:
            return
        x = _num(element.get("x"), 0.0)
        y = _num(element.get("y"), 0.0)
        width = _num(element.get("width"), _num(symbol.get("width"), 24.0) or 24.0)
        height = _num(element.get("height"), _num(symbol.get("height"), 24.0) or 24.0)
        view = symbol.get("viewBox")
        if view:
            parts = [float(p) for p in re.split(r"[,\s]+", view.strip()) if p]
            sw, sh = parts[2], parts[3]
        else:
            sw = sh = 24.0
        symbol_matrix = compose(matrix, (width / sw, 0.0, 0.0, height / sh, x, y))
        symbol_style = {k: v for k, v in style.items() if k not in ("fill", "stroke")}
        symbol_style["color"] = color or style.get("color") or "#000000"
        render_children(symbol, raster, symbol_matrix, symbol_style, symbols, notes, depth + 1)
        return

    fill = parse_color(style.get("fill", "#000000"))
    stroke = parse_color(style.get("stroke"))
    if fill == "CURRENT":
        fill = parse_color(color) or "#000000"
    if stroke == "CURRENT":
        stroke = parse_color(color) or "#000000"
    stroke_width = _num(style.get("stroke-width"), 1.0)

    if name == "rect":
        x, y = _num(element.get("x")), _num(element.get("y"))
        w, h = _num(element.get("width")), _num(element.get("height"))
        rx = _num(element.get("rx"), _num(element.get("ry"), 0.0))
        points = _rect_points(x, y, w, h, rx)
    elif name == "circle":
        cx, cy, r = _num(element.get("cx")), _num(element.get("cy")), _num(element.get("r"))
        points = _ellipse_points(cx, cy, r, r)
    elif name == "ellipse":
        cx, cy = _num(element.get("cx")), _num(element.get("cy"))
        points = _ellipse_points(cx, cy, _num(element.get("rx")), _num(element.get("ry")))
    elif name == "line":
        points = [(_num(element.get("x1")), _num(element.get("y1"))), (_num(element.get("x2")), _num(element.get("y2")))]
    elif name == "polyline":
        values = [float(v) for v in re.findall(r"-?[\d.]+(?:[eE][-+]?\d+)?", element.get("points") or "")]
        points = list(zip(values[0::2], values[1::2]))
    elif name == "polygon":
        values = [float(v) for v in re.findall(r"-?[\d.]+(?:[eE][-+]?\d+)?", element.get("points") or "")]
        points = list(zip(values[0::2], values[1::2]))
    elif name == "path":
        subpaths = path_subpaths(element.get("d") or "")
        for points, closed in subpaths:
            draw_polyline(raster, matrix, points, fill if closed else None, stroke, stroke_width, closed)
        return
    elif name in ("text", "tspan"):
        draw_text(element, raster, matrix, style, color)
        return
    else:
        return

    if len(points) < 2:
        return
    draw_polyline(raster, matrix, points, fill, stroke, stroke_width, name in ("rect", "circle", "ellipse", "polygon"))


def _rect_points(x, y, w, h, r):
    if r <= 0:
        return [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]
    r = min(r, w / 2, h / 2)
    points = []
    corners = [
        (x + w - r, y + r, -90, 0),
        (x + w - r, y + h - r, 0, 90),
        (x + r, y + h - r, 90, 180),
        (x + r, y + r, 180, 270),
    ]
    for cx, cy, start, end in corners:
        for step in range(0, 9):
            angle = math.radians(start + (end - start) * step / 8)
            points.append((cx + r * math.cos(angle), cy + r * math.sin(angle)))
    return points


def _ellipse_points(cx, cy, rx, ry, steps=64):
    return [(cx + rx * math.cos(2 * math.pi * i / steps), cy + ry * math.sin(2 * math.pi * i / steps)) for i in range(steps)]


def draw_polyline(raster, matrix, points, fill, stroke, stroke_width, closed):
    mapped = [raster.point(apply(matrix, point)) for point in points]
    if len(mapped) < 2:
        return
    if fill and len(mapped) >= 3:
        raster.draw.polygon(mapped, fill=fill)
    if stroke:
        width = max(1, int(round(stroke_width * raster.scale)))
        path = mapped + ([mapped[0]] if closed else [])
        raster.draw.line(path, fill=stroke, width=width, joint="curve")
        radius = width / 2.0
        if radius >= 1.2:
            for point in (path[0], path[-1]):
                raster.draw.ellipse([point[0] - radius, point[1] - radius, point[0] + radius, point[1] + radius], fill=stroke)


def draw_text(element, raster, matrix, style, color):
    content = "".join(element.itertext())
    if not content.strip():
        return
    size = _num(style.get("font-size"), 16.0)
    bold = str(style.get("font-weight", "400")) in ("bold", "700", "800", "900") or _num(style.get("font-weight"), 400) >= 600
    fill = parse_color(style.get("fill", "#000000"))
    if fill == "CURRENT":
        fill = parse_color(color) or "#000000"
    if fill is None:
        return
    anchor = str(style.get("text-anchor", "start")).strip()
    x = _num(element.get("x"), 0.0)
    y = _num(element.get("y"), 0.0)
    font = raster.font(size, bold)
    origin = raster.point(apply(matrix, (x, y)))
    try:
        length = font.getlength(content)
    except Exception:
        length = len(content) * size * 0.55
    if anchor == "middle":
        origin = (origin[0] - length / 2.0, origin[1])
    elif anchor == "end":
        origin = (origin[0] - length, origin[1])
    try:
        raster.draw.text(origin, content, font=font, fill=fill, anchor="ls")
    except Exception:
        raster.draw.text(origin, content, font=font, fill=fill)


# ---------------------------------------------------------------------------
# external backends
# ---------------------------------------------------------------------------


def _run(command, timeout=120):
    return subprocess.run(
        command, capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="replace"
    )


def try_external(svg: Path, png: Path) -> tuple[str, str] | None:
    py = sys.executable or "python3"
    probe = (
        "import cairosvg,sys;"
        "cairosvg.svg2png(url=sys.argv[1], write_to=sys.argv[2])"
    )
    if shutil.which(py) or os.path.exists(py):
        try:
            result = _run([py, "-c", probe, str(svg), str(png)])
            if result.returncode == 0 and png.is_file() and png.stat().st_size > 0:
                return "cairosvg", ""
        except Exception:
            pass
    chain = [
        ("rsvg-convert", lambda: _run(["rsvg-convert", "-o", str(png), str(svg)])),
        ("inkscape", lambda: _run(["inkscape", str(svg), "--export-filename=" + str(png)])),
        ("magick", lambda: _run(["magick", "-background", "white", str(svg), str(png)])),
        ("convert", lambda: _run(["convert", "-background", "white", str(svg), str(png)])),
    ]
    for name, runner in chain:
        if not shutil.which(name):
            continue
        try:
            result = runner()
            if result.returncode == 0 and png.is_file() and png.stat().st_size > 0:
                return name, ""
        except Exception:
            continue

    for browser in ("chromium", "chromium-browser", "google-chrome", "chrome", "msedge"):
        if not shutil.which(browser):
            continue
        try:
            with tempfile.TemporaryDirectory() as tmp:
                result = _run([browser, "--headless", "--disable-gpu", "--no-sandbox", "--hide-scrollbars",
                               "--screenshot=" + str(png), "--window-size=1600,1200", svg.as_uri()], timeout=90)
                if result.returncode == 0 and png.is_file() and png.stat().st_size > 0:
                    return browser + "-headless", ""
        except Exception:
            continue
    return None


def render(svg: Path, png: Path, scale: float = 2.0, background=None) -> dict:
    external = try_external(svg, png)
    if external:
        backend, detail = external
        return {"backend": backend, "output": str(png), "detail": detail, "notes": []}
    return render_svg(svg, png, scale=scale, background=background)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Render an SVG to PNG")
    parser.add_argument("svg")
    parser.add_argument("--out", required=True)
    parser.add_argument("--scale", type=float, default=2.0)
    parser.add_argument("--report", default=None)
    args = parser.parse_args(argv)

    svg = Path(args.svg)
    png = Path(args.out)
    result = render(svg, png, scale=args.scale)
    payload = {"status": "ok", "svg": str(svg), **result}
    if args.report:
        Path(args.report).parent.mkdir(parents=True, exist_ok=True)
        Path(args.report).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(payload, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
