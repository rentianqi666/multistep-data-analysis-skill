#!/usr/bin/env python3
"""pipeline.py - run the whole figure-series style lock for one case.

    python3 scripts/pipeline.py --input /input --work /app/work --output /app/output

It reads the case, restyles every figure that already exists as SVG (the
content-preserving path), builds the figures that only have a spec, renders the
PNG previews, writes `asset-map.json` and `style.json`, emits `result.json`
and finally runs the checker.

When a figure has neither an SVG source nor a spec, the run is `partial`: the
figure is listed in `unresolved`, every other figure is still produced, and the
exit code is 4. That is the honest outcome, and the caller can then author the
missing spec in `work/specs/<figure_id>.json` and re-run.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import build_figure  # noqa: E402
import check_outputs  # noqa: E402
import emit_result  # noqa: E402
import intake  # noqa: E402
import pgstyle  # noqa: E402
import render_png  # noqa: E402
import restyle_svg  # noqa: E402


def safe_name(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", str(value)).strip("-")
    return cleaned or "figure"


def load_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def match_symbol(name: str, registry: dict) -> str:
    text = str(name).lower()
    best, best_length = None, 0
    for symbol in registry.get("symbols", []):
        for keyword in symbol.get("keywords", []):
            if str(keyword).lower() in text and len(str(keyword)) > best_length:
                best, best_length = symbol["id"], len(str(keyword))
    return best or registry.get("default", "sym-sample")


def symbols_used(svg_text: str) -> list[str]:
    return sorted(set(re.findall(r'#(sym-[A-Za-z0-9_-]+)', svg_text)))


def figure_spec_path(work: Path, input_dir: Path, figure_id: str) -> Path | None:
    for candidate in (
        work / "specs" / (safe_name(figure_id) + ".json"),
        input_dir / "specs" / (safe_name(figure_id) + ".json"),
        work / "specs" / (safe_name(figure_id) + ".figure.json"),
    ):
        if candidate.is_file():
            return candidate
    return None


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Run the figure-series style lock pipeline")
    parser.add_argument("--input", required=True)
    parser.add_argument("--work", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--case", default=None)
    parser.add_argument("--tokens", default=None)
    parser.add_argument("--scale", type=float, default=2.0)
    parser.add_argument("--skip-check", action="store_true")
    args = parser.parse_args(argv)

    input_dir = Path(args.input)
    work = Path(args.work)
    output = Path(args.output)
    (work / "figures").mkdir(parents=True, exist_ok=True)
    (work / "reports").mkdir(parents=True, exist_ok=True)
    output.mkdir(parents=True, exist_ok=True)

    tokens = pgstyle.load_tokens(args.tokens)
    symbols_dir = HERE.parent / "symbols"
    registry = load_json(symbols_dir / "index.json", {"symbols": [], "default": "sym-sample"})

    intake.main(["--input", str(input_dir), "--work", str(work)] + (["--case", args.case] if args.case else []))
    brief = load_json(work / "brief.json", {}) or {}
    case = load_json(Path(brief.get("case_path"))) if brief.get("case_path") else {}
    case = case or {}
    case_id = brief.get("case_id") or case.get("case_id") or "unknown-case"

    figures: list[dict] = []
    unresolved: list[str] = []
    limitations: list[str] = []
    # An optional work/mapping.json lets a case dictate the deliverable paths:
    #   {"fig-01": "figures/fig-01.svg", "@style": "config/style.json",
    #    "@asset_map": "config/asset-map.json"}
    # Everything not named there keeps the default <figure_id>.svg layout.
    layout = load_json(work / "mapping.json", {}) or {}

    def target_for(figure_id: str, name: str) -> Path:
        relative = layout.get(figure_id) or layout.get(name) or (name + ".svg")
        relative = str(relative)
        if not relative.lower().endswith(".svg"):
            relative = relative.rstrip("/") + "/" + name + ".svg"
        return output / relative

    for entry in brief.get("figures", []):
        figure_id = str(entry.get("figure_id"))
        name = safe_name(figure_id)
        source_svg = None
        for source in entry.get("sources", []):
            resolved = source.get("resolved")
            if resolved and resolved.lower().endswith(".svg"):
                source_svg = Path(resolved)
                break

        record = {"figure_id": figure_id, "source": None, "svg": None, "png": None, "path": None}

        if source_svg is not None:
            source_text = source_svg.read_text(encoding="utf-8", errors="replace")
            restyled, report = pgstyle.restyle_svg(source_text, tokens)
            target = target_for(figure_id, name)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(restyled, encoding="utf-8")
            census_before = restyle_svg.content_signature(source_text)
            census_after = restyle_svg.content_signature(restyled)
            preserved = (
                census_before["texts"] == census_after["texts"]
                and census_before["ids"] == census_after["ids"]
                and all(
                    census_before["census"].get(key, 0) == census_after["census"].get(key, 0)
                    for key in ("path", "line", "polyline", "polygon", "rect", "circle", "ellipse")
                )
            )
            (work / "reports" / (name + ".restyle.json")).write_text(
                json.dumps({"preservation": {"content_preserved": preserved, "texts": census_before["texts"] == census_after["texts"]},
                            "restyle": {k: v for k, v in report.items() if k != "colors_used"}}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            record.update({"source": str(source_svg), "svg": str(target.relative_to(output)), "path": str(target), "mode": "restyle", "content_preserved": preserved})
        else:
            spec_path = figure_spec_path(work, input_dir, figure_id)
            if spec_path is not None:
                spec = load_json(spec_path, {}) or {}
                spec.setdefault("figure_id", figure_id)
                svg_text, manifest = build_figure.build(spec, tokens, symbols_dir / "symbols.svg")
                target = target_for(figure_id, name)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(svg_text, encoding="utf-8")
                (work / "reports" / (name + ".build.json")).write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
                record.update({"source": str(spec_path), "svg": str(target.relative_to(output)), "path": str(target), "mode": "build", "node_count": manifest.get("node_count")})
            else:
                unresolved.append("%s: no SVG source and no spec at work/specs/%s.json" % (figure_id, name))
                limitations.append("%s was not produced: the case names no SVG source for it and no spec was authored" % figure_id)
                figures.append(record)
                continue

        png_path = Path(record["path"]).with_suffix(".png")
        render = render_png.render(Path(record["path"]), png_path, scale=args.scale)
        record["png"] = str(png_path.relative_to(output))
        if render.get("notes"):
            limitations.extend("%s: %s" % (name, note) for note in render["notes"])
        (work / "reports" / (name + ".render.json")).write_text(json.dumps(render, ensure_ascii=False, indent=2), encoding="utf-8")
        record["render_backend"] = render.get("backend")
        figures.append(record)

    # asset map -----------------------------------------------------------
    # The role recorded for an object is the role the figures actually paint it
    # with (read back from the <use color="...">), never an arbitrary cycle:
    # a map that disagrees with the figures would be worse than no map.
    use_re = re.compile(r'<use[^>]*href="#(sym-[A-Za-z0-9_-]+)"[^>]*color="(#[0-9A-Fa-f]{6})"')
    role_by_hex = {value.upper(): role for role, value in pgstyle.roles(tokens).items()}
    used: dict[str, list[str]] = {}
    symbol_roles: dict[str, dict[str, int]] = {}
    for record in figures:
        if not record.get("path"):
            continue
        text = Path(record["path"]).read_text(encoding="utf-8", errors="replace")
        for symbol in symbols_used(text):
            used.setdefault(symbol, []).append(record["figure_id"])
        for symbol, hex_value in use_re.findall(text):
            role = role_by_hex.get(hex_value.upper())
            if role:
                counter = symbol_roles.setdefault(symbol, {})
                counter[role] = counter.get(role, 0) + 1
    mappings = []
    for asset in brief.get("assets", []):
        symbol = match_symbol(asset.get("name", ""), registry)
        mappings.append({"object": asset.get("name"), "symbol": symbol, "source": asset.get("value"), "figures": sorted(set(used.get(symbol, [])))})
    for symbol, figure_ids in sorted(used.items()):
        if not any(item["symbol"] == symbol for item in mappings):
            label = next((item.get("label", symbol) for item in registry.get("symbols", []) if item["id"] == symbol), symbol)
            mappings.append({"object": label, "symbol": symbol, "source": "symbol-library", "figures": sorted(set(figure_ids))})
    order = tokens["palette"]["order"]
    for index, mapping in enumerate(mappings):
        observed = symbol_roles.get(mapping.get("symbol"), {})
        mapping["role"] = max(observed.items(), key=lambda item: item[1])[0] if observed else order[index % len(order)]

    asset_map = {
        "schema_version": "pgstyle/asset-map@1",
        "case_id": case_id,
        "grid": registry.get("grid", 24),
        "stroke_width": registry.get("stroke_width", 1.6),
        "mappings": mappings,
        "rules": [
            "One object always keeps the same symbol and the same colour role across the whole series.",
            "A new object is matched by the longest keyword in symbols/index.json; no match uses the default symbol and must carry its own label.",
            "Changing a mapping here and re-running the pipeline is the supported way to replace an object's icon.",
        ],
    }
    (output / "asset-map.json").write_text(json.dumps(asset_map, ensure_ascii=False, indent=2), encoding="utf-8")

    style = {
        "schema_version": "pgstyle/style-config@1",
        "case_id": case_id,
        "tokens": {key: value for key, value in tokens.items() if not key.startswith("_")},
        "resolved": {
            "palette_roles": pgstyle.roles(tokens),
            "font_family": tokens["typography"]["family_stack"],
            "stroke_widths": tokens["stroke"]["widths"],
            "icon_grid": tokens["geometry"]["icon_grid"],
        },
        "digest": pgstyle.tokens_digest(tokens),
        "reuse": "Copy style/tokens.json and symbols/ into the next case, then run the pipeline again; the fingerprints must match.",
    }
    (output / "style.json").write_text(json.dumps(style, ensure_ascii=False, indent=2), encoding="utf-8")

    figures_payload = []
    for record in figures:
        item = {"figure_id": record.get("figure_id"), "svg": record.get("svg"), "png": record.get("png"), "mode": record.get("mode")}
        if record.get("content_preserved") is not None:
            item["content_preserved"] = record["content_preserved"]
        if record.get("node_count") is not None:
            item["node_count"] = record["node_count"]
        figures_payload.append(item)

    status = "success" if not unresolved else ("partial" if figures_payload else "failed")
    contract = {}
    for key in ("output_contract", "outputContract", "contract"):
        if isinstance(case.get(key), dict):
            contract = case[key]
            break

    result = emit_result.build_result(case_id, figures_payload, mappings, tokens, None, status, limitations, contract)
    (output / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    checks_path = work / "checks.json"
    code = 0
    if not args.skip_check:
        check_args = ["--output", str(output), "--tokens", args.tokens or "", "--report", str(checks_path)]
        if brief.get("case_path"):
            check_args += ["--case", str(brief["case_path"])]
        code = check_outputs.main(check_args)
        checks = load_json(checks_path, {}) or {}
        if checks_path.is_file():
            shutil.copyfile(checks_path, output / "checks.json")
        result = emit_result.build_result(case_id, figures_payload, mappings, tokens, checks, status, limitations, contract)
        (output / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    summary = {
        "status": status,
        "case_id": case_id,
        "figures": len(figures_payload),
        "unresolved": unresolved,
        "checks": "pass" if code == 0 else "fail",
        "output": str(output),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if status == "failed":
        return 2
    if unresolved:
        return 4
    return 0 if code == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
