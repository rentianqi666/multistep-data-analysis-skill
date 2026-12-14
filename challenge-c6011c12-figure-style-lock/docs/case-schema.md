# Reading an unfamiliar case.json

Test cases change shape. The rule is: **never assume a schema, always record
where a value came from.** `scripts/intake.py` implements that; this document is
how to finish the job when intake cannot.

## What intake recognises

| Concept | Accepted keys (case-insensitive, anywhere in the tree) |
| --- | --- |
| case id | `case_id`, `caseId`, `id`, `task_id` |
| figure list | a list under `figures`, `panels`, `items`, `plates`; or any object with `figure_id` / `figureId` / `fig_id` |
| figure source | any string ending `.svg` / `.png` / `.jpg` / `.webp` / `.pdf` under that figure |
| figure spec | a string ending `.json` under a key containing `spec` |
| assets | a list under `assets` / `materials` / `resources` |
| style | keys containing `style`, `palette`, `color`, `font`, `typography`, `样式`, `配色`, `字体` |
| contract | keys containing `output_contract`, `contract`, `deliverable`, `输出`, `交付` |

Everything else is preserved verbatim in `brief.json.style_material` and
`brief.json.output_contract` for the agent to read.

## Worked shapes

### A. Explicit figure list (the common one)

```json
{
  "case_id": "c-01",
  "figures": [
    {"figure_id": "fig-01", "source_svg": "figures/fig-01.svg"},
    {"figure_id": "fig-02", "spec": "specs/fig-02.json"}
  ],
  "assets": [{"name": "T cell", "file": "assets/tcell.svg"}],
  "output_contract": {"required_fields": ["case_id", "figures"]}
}
```

Handled with no extra work.

### B. Panels inside one plate

```json
{"case_id": "c-02", "plate": {"panels": [
  {"id": "A", "svg": "a.svg"}, {"id": "B", "svg": "b.svg"}]}}
```

`panels` is a recognised list; each item has an `id`, so both become figures.
Their `figure_id` is `A` and `B`.

### C. Prose only, no files

```json
{"case_id": "c-03", "description": "Figure 1: four nodes, T cell -> cytokine -> T cell -> ECM."}
```

Intake finds no figure. Read the description, write
`work/specs/fig-01.json` by hand (schema in `templates/`), and re-run the
pipeline. The spec *is* the record that the content came from the prose.

### D. Contract lists literal deliverable paths

```json
{"output_contract": {"artifacts": ["out/fig-01.svg", "out/fig-01.png"]}}
```

Write `work/mapping.json` first:

```json
{"fig-01": "out/fig-01.svg", "@style": "out/style.json", "@asset_map": "out/asset-map.json"}
```

The pipeline writes the SVG there and the PNG next to it.

## When the contract names fields you do not know

`result.json` gets the field as `null` and `unresolved` names it. Fill it by
hand if the meaning is clear from the case, or leave it and report `partial`.
Guessing a field's meaning is worse than a visible null: the verifier reads
`null` as "missing", a wrong value as "wrong".

## Recording a new case family

After handling a new shape, add a short section here with the JSON skeleton and
the intake change it needed. That is how the next run gets cheaper.
