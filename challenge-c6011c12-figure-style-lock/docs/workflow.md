# Workflow

The pipeline is one command, but the decisions inside it are the part that
matters. This document spells them out in the order the agent has to take them.

```
/input/task.md + /input/case.json
        |
        v
 [1] read the task        task.md wins over every generic rule
        |
        v
 [2] intake.py            brief.json: figures, assets, style, contract, unresolved
        |
        v
 [3] per figure: which path?
        |                        \
   has SVG                  has only a description
        |                        \
   restyle (keep geometry)   build from a spec
        |                        /
        v                       v
 [4] render_png.py       SVG -> PNG (six backends)
        |
        v
 [5] asset-map.json + style.json
        |
        v
 [6] result.json (case_id + contract fields, nulls listed, nothing invented)
        |
        v
 [7] check_outputs.py  --violations--> fix the token/spec, re-run
        |
        v
 [8] hand in: success / partial / failed, with limitations
```

## Step 1 - read the task first

`task.md` carries the case's own vocabulary: which figure is "the reference",
which objects must keep their count, which labels must not change. When it
contradicts this skill, the task wins; when it is silent, this skill applies.

Record three things before running anything:

- the **deliverable list** (file names, formats, one folder?);
- the **preservation list** (node counts, panel order, labels, arrows);
- the **style source** (explicit rules, or the existing figures, or defaults).

## Step 2 - normalise an unfamiliar case

```bash
python3 scripts/intake.py --input /input --work /app/work
```

`brief.json` is deliberately verbose: it keeps the JSON path of every value it
found, so a wrong guess is easy to trace. `unresolved` is the to-do list.

If the case JSON nests its figures somewhere unusual, add the case-specific
reading to `docs/case-schema.md` as a worked example - future runs of the same
case family then go through intake unchanged.

## Step 3 - pick the path per figure

Three cases, three answers:

| What the case gives | Path | Why |
| --- | --- | --- |
| an SVG of the figure | `restyle_svg.py` | geometry survives, so the science cannot drift |
| text/prose describing the figure | `build_figure.py` from a spec | there is nothing to preserve but the content, which the spec restates |
| a raster image only | see SKILL.md "Raster inputs" | tracing by eye is the one thing worse than saying you cannot |

**Never restyle a figure by rewriting its paths.** If the restyler reports
`content_preserved: false`, the file uses a construct the style pass cannot
carry (a `foreignObject`, a pattern fill, an embedded image). Keep that
construct, style around it, and note it in `limitations`.

## Step 4 - render previews

The PNG is a rendering of the same SVG, never a second drawing. That is why the
preview cannot disagree with the vector output. Backend order and the fallback's
limits are in `scripts/render_png.py` and in SKILL.md "Limits".

## Step 5 - the two reusable artefacts

`asset-map.json` answers "which icon is this object, and in which colour".
`style.json` answers "what does the series look like". A next case reuses both;
a human reviewer uses them to check that two figures agree.

Both are generated. Edit the map only to correct a mapping, then re-run: the
figures read the same map, so the correction propagates.

## Step 6 - the result

`result.json` is what the platform reads. `case_id` is mandatory, and so is
every field named by the case's `output_contract`. Fields this skill does not
recognise are written as `null` and listed in `unresolved`; they are never
guessed, and `status` is never `success` while the list is non-empty.

## Step 7 - the gate

```bash
python3 scripts/check_outputs.py --output /app/output --case /input/case.json \
    --report /app/work/checks.json
```

Exit 0 only. Every violation names the file and the rule; fix the input, not the
output.

## Step 8 - close honestly

- `success`: every figure produced, checks pass, nothing unresolved.
- `partial`: some figures produced; the rest listed with the reason.
- `failed`: nothing usable produced; the reason is in `limitations`.

A `partial` with an accurate reason scores better than a `success` that hides a
missing figure, because the verifier renders the files that exist.
