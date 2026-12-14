#!/usr/bin/env python3
"""emit_result.py - write the result.json the platform reads.

The platform requires `case_id` plus every field the case's `output_contract`
declares. This script builds a complete default result and then, for each
required field the contract names, fills it from the artefact list instead of
inventing a value. A required field it cannot fill is written as null and
reported in `unresolved`, so the checker (and a human) sees the gap.

    python3 scripts/emit_result.py --case-id demo --figures work/figures.json \
        --output output --tokens style/tokens.json --checks work/checks.json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pgstyle  # noqa: E402

GENERIC_FILLERS = {
    "figures": lambda ctx: ctx["figures"],
    "figure": lambda ctx: ctx["figures"],
    "outputs": lambda ctx: ctx["artifacts"],
    "artifacts": lambda ctx: ctx["artifacts"],
    "files": lambda ctx: ctx["artifacts"],
    "assets": lambda ctx: ctx["assets"],
    "asset_map": lambda ctx: "asset-map.json",
    "asset_mapping": lambda ctx: ctx["assets"],
    "style": lambda ctx: "style.json",
    "style_config": lambda ctx: "style.json",
    "case_id": lambda ctx: ctx["case_id"],
    "status": lambda ctx: ctx["status"],
}


def required_fields(contract) -> list[str]:
    if not isinstance(contract, dict):
        return []
    for key in ("required_fields", "required", "fields", "must_have"):
        value = contract.get(key)
        if isinstance(value, list):
            return [str(item) for item in value]
        if isinstance(value, dict):
            return [str(item) for item in value]
    return []


def build_result(
    case_id: str,
    figures: list[dict],
    assets: list[dict],
    tokens: dict,
    checks: dict | None,
    status: str,
    limitations: list[str],
    contract: dict | None = None,
    extra: dict | None = None,
) -> dict:
    artifacts = []
    for figure in figures:
        for key in ("svg", "png"):
            if figure.get(key):
                artifacts.append(figure[key])
    artifacts += ["style.json", "asset-map.json", "result.json"]

    result = {
        "schema_version": "pgstyle/result@1",
        "case_id": case_id,
        "status": status,
        "summary": "%d figure(s) emitted with one locked style; %d asset mapping(s) recorded."
        % (len(figures), len(assets)),
        "figures": figures,
        "assets": assets,
        "style": "style.json",
        "style_digest": pgstyle.tokens_digest(tokens),
        "checks": "checks.json",
        "artifacts": sorted(set(artifacts)),
        "limitations": list(limitations),
        "unresolved": [],
    }

    context = {
        "figures": figures,
        "assets": assets,
        "artifacts": sorted(set(artifacts)),
        "case_id": case_id,
        "status": status,
    }
    for field in required_fields(contract):
        if field in result:
            continue
        filler = GENERIC_FILLERS.get(field.lower())
        if filler is not None:
            result[field] = filler(context)
        else:
            result[field] = None
            result["unresolved"].append("contract field %r has no known filler" % field)

    if extra:
        for key, value in extra.items():
            result.setdefault(key, value)

    if checks is not None:
        result["checks_status"] = checks.get("status")
        result["violations"] = [item.get("code") for item in checks.get("violations", [])]
        if not result["violations"]:
            result.pop("violations", None)
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Emit result.json")
    parser.add_argument("--case-id", required=True)
    parser.add_argument("--figures", required=True, help="JSON list of figure records")
    parser.add_argument("--output", required=True)
    parser.add_argument("--tokens", default=None)
    parser.add_argument("--checks", default=None)
    parser.add_argument("--contract", default=None, help="case.json (for the output contract)")
    parser.add_argument("--status", default="success")
    args = parser.parse_args(argv)

    tokens = pgstyle.load_tokens(args.tokens)
    figures = json.loads(Path(args.figures).read_text(encoding="utf-8"))
    checks = json.loads(Path(args.checks).read_text(encoding="utf-8")) if args.checks and Path(args.checks).is_file() else None
    contract = {}
    if args.contract and Path(args.contract).is_file():
        case = json.loads(Path(args.contract).read_text(encoding="utf-8"))
        for key in ("output_contract", "outputContract", "contract"):
            if isinstance(case.get(key), dict):
                contract = case[key]
                break
    result = build_result(args.case_id, figures, [], tokens, checks, args.status, [], contract)
    out = Path(args.output) / "result.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"status": "ok", "result": str(out), "unresolved": result["unresolved"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
