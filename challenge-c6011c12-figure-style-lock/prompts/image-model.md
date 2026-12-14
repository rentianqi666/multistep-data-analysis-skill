# When a generative image model is part of the job

The default path in this skill is deterministic vector output: it is editable,
it cannot silently change a label, and two runs agree. A generative image model
is the right tool only for the part a vector renderer cannot do — a photographic
texture, a rendered 3D structure, an illustrative background.

## The rule that decides it

> If a generated image would contain **text, numbers, node counts or topology**,
> do not generate it. Draw it.

A diffusion model re-spells labels and re-invents counts; both are exactly what
the case asks to preserve. Generate at most a *tile* or a *backdrop*, then place
it behind vector content and keep every label in the vector layer.

## Prompt template

Fill in from `style/tokens.json`; do not improvise values.

```
Scientific illustration of <object>, single object, centred,
flat vector style, uniform 1.6px-equivalent stroke weight,
no text, no letters, no numbers, no labels, no watermark,
palette: <role hexes>, flat fills only, no gradients,
plain white background, high contrast, clean silhouette,
same visual weight as a 24px line icon scaled up
```

Negative prompt (always):

```
text, caption, label, numbers, watermark, signature, gradient, drop shadow,
photorealistic clutter, multiple objects, collage, UI elements
```

## After generation

1. Crop to the object, remove the background to transparent.
2. Verify it reads at the figure's display size (a 40px icon box).
3. If it does not match the series' stroke weight, **do not use it** — an icon
   that looks like a different hand is worse than the default symbol.
4. Record the substitution in `asset-map.json` (`"source": "generated"`) and in
   `result.json.limitations`, so a reviewer knows which element is not vector.

## What this skill does not do

It does not call an image API itself. It prepares the prompt, the palette values
and the placement; the harness supplies the model. If no model is available, the
vector path is complete on its own — that is why it is the default.
