#!/usr/bin/env python3
"""restyle_svg.py - bring an existing figure SVG onto the locked style.

This is the preferred path whenever the case supplies the figure itself: the
geometry, ids, groups, text and reading order are kept byte-for-byte, and only
paint, type and stroke attributes change. Nothing is re-drawn, so the original
scientific content cannot drift.

    python3 scripts/restyle_svg.py input.svg --out work/fig-01.svg --report work/fig-01.report.json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pgstyle  # noqa: E402


INJECTED_IDS = {"pgstyle", "pgstyle-bg"}


def content_signature(svg_text: str) -> dict:
    """Census of the *content* only: the restyler's own style block and the
    background rect it adds are excluded, so "preserved" means the original
    nodes, labels and ids, not "nothing was added"."""
    root = pgstyle.parse_svg(svg_text)
    for parent in list(root.iter()):
        for child in list(parent):
            tag = child.tag.split("}")[-1] if isinstance(child.tag, str) else ""
            if tag == "style" or (child.get("id") in INJECTED_IDS):
                parent.remove(child)
    census: dict[str, int] = {}
    for element in pgstyle.iter_elements(root):
        name = element.tag.split("}")[-1] if isinstance(element.tag, str) else ""
        census[name] = census.get(name, 0) + 1
    texts = [("".join(e.itertext()).strip()) for e in pgstyle.iter_elements(root) if e.tag.split("}")[-1] in ("text", "tspan")]
    ids = [e.get("id") for e in pgstyle.iter_elements(root) if e.get("id")]
    return {"census": census, "texts": texts, "ids": ids}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Restyle an SVG onto the locked style")
    parser.add_argument("input")
    parser.add_argument("--out", required=True)
    parser.add_argument("--tokens", default=None)
    parser.add_argument("--report", default=None)
    args = parser.parse_args(argv)

    tokens = pgstyle.load_tokens(args.tokens)
    source = Path(args.input).read_text(encoding="utf-8")
    before = content_signature(source)
    restyled, report = pgstyle.restyle_svg(source, tokens)
    after = content_signature(restyled)

    preserved = {
        "texts_identical": before["texts"] == after["texts"],
        "ids_identical": before["ids"] == after["ids"],
        "geometry_counts_identical": {
            key: (before["census"].get(key, 0), after["census"].get(key, 0))
            for key in ("path", "line", "polyline", "polygon", "rect", "circle", "ellipse")
        },
    }
    preserved["geometry_preserved"] = all(a == b for a, b in preserved["geometry_counts_identical"].values())

    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(restyled, encoding="utf-8")

    result = {
        "status": "ok",
        "input": str(args.input),
        "output": str(args.out),
        "preservation": preserved,
        "restyle": {k: v for k, v in report.items() if k != "colors_used"},
        "fingerprint": pgstyle.fingerprint(restyled, tokens),
    }
    if args.report:
        Path(args.report).parent.mkdir(parents=True, exist_ok=True)
        Path(args.report).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"status": "ok", "output": str(args.out), "preservation": preserved, "fingerprint": result["fingerprint"]}, ensure_ascii=False))
    return 0 if preserved["texts_identical"] and preserved["ids_identical"] and preserved["geometry_preserved"] else 3


if __name__ == "__main__":
    raise SystemExit(main())
