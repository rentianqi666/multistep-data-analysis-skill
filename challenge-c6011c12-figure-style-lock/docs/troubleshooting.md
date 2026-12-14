# Troubleshooting

Failures seen while building this skill, with the fix that actually worked.

## `spawn EPERM` / `spawn UNKNOWN` from a CLI wrapper

A sandboxed process may not open the pipes a child process needs. Two separate
things produce this:

- the agent sandbox forbidding piped `spawn` — run the command with the wider
  permission, or call the tool directly instead of through a wrapper;
- an operating-system application-control policy (Smart App Control, WDAC,
  AppLocker) refusing to start an unsigned binary — no permission change helps,
  the binary itself is blocked.

Symptom of the second: the error names the file, and running the `.exe`
directly prints "An Application Control policy has blocked this file". Check
`HKLM\SYSTEM\CurrentControlSet\Control\CI\Policy\VerifiedAndReputablePolicyState`
(`1` = Smart App Control enforcing). Fix: use a machine that does not block it,
or a signed build. Do not disable a system policy to get one dataset.

## `unicodeDecodeError: 'gbk' codec can't decode byte ...`

A `subprocess.run(..., text=True)` on a Chinese-locale Windows decodes child
output as GBK. Always pass `encoding="utf-8", errors="replace"`. Done in
`render_png.py`.

## The PNG looks wrong but the SVG is right

Almost always the fallback rasteriser: gradients, filters, masks, clip paths,
dash patterns and `foreignObject` are approximated or skipped there. Check
`work/reports/<figure>.render.json` for `"backend": "pillow-fallback"` and the
`notes` list. Install `cairosvg` (`pip install cairosvg`) or `librsvg` and
re-render; the SVG does not change.

## A colour that should be blue came out grey

The role resolver ranks chromatic values by hue and achromatic ones by
lightness. A very desaturated blue (`#dfe6ee`) reads as light grey and lands on
`rule`. If that is wrong for a case, add the exact value to
`palette.aliases`: `"#dfe6ee": "primary"`. An alias always wins.

## `content_preserved: false`

The restyler added the style block and the background rectangle; the checker
excludes both. A `false` therefore means the source used something the pass
could not carry:

- `<foreignObject>` (HTML inside SVG) — keep it, restyle around it;
- `<image>` (an embedded raster) — the raster stays, note it in `limitations`;
- pattern/gradient fills — replaced by the gradient's mean colour; if the
  gradient *is* the data (a heat map), exclude that element from the pass and
  note it.

## `series_palette_diverges`

Two figures share less than half their colour roles. Usually one figure kept an
old palette because it was copied in rather than restyled. Restyle it, or record
the extra roles in `asset-map.json` so the divergence is intentional and
visible.

## `contract_fields_missing`

`result.json` lacks a field the contract names. Open the contract, fill the
field by hand, and record in `unresolved` how it was derived. A null field and a
`partial` status is the honest fallback.

## The same object got two icons

The keyword matcher takes the longest matching keyword. `T cell` matches
`sym-cell`; `cell cluster` matches `sym-cell-cluster`. When an object is still
ambiguous, write the mapping explicitly in `asset-map.json` and re-run — the map
is authoritative, the matcher only proposes.

## Two runs produce different files

Every script is deterministic: no clock, no randomness, no locale-dependent
formatting. If output differs, something read the environment — usually a temp
path in a report, or `PGSTYLE_*` variables. Diff the two runs' `checks.json`
fingerprints first; they localise the divergence to a figure.
