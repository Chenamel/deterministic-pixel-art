---
name: deterministic-pixel-art
license: MIT
description: Create or edit deterministic pixel-art PNG sprites, icons, tiles, UI components and named atlases from editable JSON/PDL specs, integer draw commands or Python masks. Includes atomic scoped patching, boundary verification, text/visual QA, lossless PNG import and optional Minecraft styling. Use vector tools for SVG systems and image generation for photorealistic art.
---

# Deterministic Pixel Art

Exact-grid PNGs at native logical resolution with nearest-neighbor previews. Resolve `scripts/` relative to this skill; run all Python commands with `python -B` (Python 3.10+, Pillow >=10.4,<13; see `requirements.txt`).

**MCP vs CLI:** If the `deterministic-pixel-art` MCP server is connected, prefer its 4 native tools (`render_pixel_art`, `patch_pixel_art`, `export_aseprite`, `inspect_pixel_art`) for core JSON rendering, scoped `grid` patching, `.aseprite` export, and PNG inspection; use the `scripts/` CLI below for PNG-native edits, `asset_toolkit.py deliver`, and advanced recipes (`autotile`, `scene_ir`, `sdf_organic`, `normal_map`, `anim_rig`, etc.).

## Railroad Entry (Choose 1)

1. **New pixel asset** (`kind: grid` / `draw` JSON, or `.pdl` via `scene_ir.py` — single-shot render + inline contract check):
```text
python -B deterministic-pixel-art/scripts/pixel_art.py render --spec asset.json --out asset.png --preview asset-6x.png --preview-background 172033 --scale 6 --max-colors 8 --binary-alpha --single-component --no-isolated --compact
python -B deterministic-pixel-art/scripts/recipes/scene_ir.py render scene.pdl --out asset.png
```
Formal ZIP bundle (`--mode grid` accepts `grid` or `draw`):
```text
python -B deterministic-pixel-art/scripts/recipes/asset_toolkit.py deliver --source asset.json --mode grid --out-dir delivery --pack-zip result.zip --background 172033 --scale 6
```

2. **Local edit on existing `grid` JSON** (never rewrite whole files; `--patch-dsl` is PowerShell-escape-proof and atomic with `0` outside-region writes):
```text
python -B deterministic-pixel-art/scripts/pixel_art.py patch-grid --spec chest.json --patch-dsl "pal:C=4CE8FF; sub:12,14=OOOOOOOO/OCCCCCGO" --allow-region 12 14 8 8 --out chest-edited.json --render-out chest-edited.png --preview chest-edited-6x.png --preview-background 172033 --scale 6 --compact
```
For existing `draw` specs, use `asset_toolkit.py patch-draw` (see [toolkit.md](references/toolkit.md)).

3. **Local edit on existing PNG** (lossless scoped recolor/patch without flattening layers; pass `--allow-alpha-change` only when changing silhouette):
```text
python -B deterministic-pixel-art/scripts/recipes/asset_toolkit.py deliver --mode png-native --source input.png --allow-region 8 10 16 14 --recolor map.json --out-dir delivery --pack-zip result.zip --background 172033 --scale 6
```

## Hard Rules

- **Zero-Reflection Ban:** NEVER run `--help`, `read_file`, or Python `dir()` on anything under `scripts/`. If a command fails, read the stderr JSON and directly copy/run its `copy_fix` (or `fix_hint`). Do not write custom verification scripts when `render` inline flags + `advisory` cover the check.
- **Observation Size Routing:**
  - `<= 24x24`: Text-first (`inspect --grid` or `pixel_repair.py --text-view`), then confirm visually if needed.
  - `32x32`: Global enlarged preview (`--preview`) + local `DIFF(!)` (`pixel_repair.py after.png --diff-with before.png`).
  - `>= 64x64`: NEVER dump full-canvas half-block text; use visual previews (`--preview` / `review`) and cropped `--region X Y W H` checks only.
- **Safety & Hygiene:** Transparency requires explicit `".": null` in `grid` palettes. Rectangles use `x,y,w,h`; unknown symbols and implicit clipping error. Never add `--force` automatically on accepted art; write temp scripts in your working dir, never inside `deterministic-pixel-art/`.

## Reference Routing

| Need | Reference |
| --- | --- |
| JSON v1 (`grid`/`draw`/`atlas`), `".": null`, `Canvas` Python API | [formats.md](references/formats.md) |
| Unified `asset_toolkit.py` (`grid`, `png-native`, `state-set`, `patch-draw`, `rebuild`) | [toolkit.md](references/toolkit.md) |
| 11 advanced `recipes/` (`scene_ir`, `pixel_repair`, `explore`, `autotile`, `sdf_organic`, `normal_map`, `anim_rig`, `iso_scene`, `oklab_palette`, `export_aseprite`, `studio`) | [advanced-recipes.md](references/advanced-recipes.md) |
| Classic recipes (`icons`, `buttons`, `courier128`, `scene256`, `tile_preview`, `tile_scene`, `review_atlas`, `animation_export`) | [recipes.md](references/recipes.md) |
| Named PNG `import`, `replace-cell`, `recolor`, `verify`, `assemble`, portable output | [workflows.md](references/workflows.md) |
| Visual `review` sheets, baseline diffs, intentional specks, contrast & conflict checks | [review.md](references/review.md) |
| Text-only `inspect` coordinates, symbol grids, import/edit/compare loop | [text-workflow.md](references/text-workflow.md) |
| Small flat action icon direction & silhouette clarity | [action-icons.md](references/action-icons.md) |
| Silhouettes, clusters, shading, viewing angle & projection | [pixel-art.md](references/pixel-art.md), [scene-space.md](references/scene-space.md) |
| Pixel UI hierarchy, state language, real-font `label_atlas.py` fit checks | [ui.md](references/ui.md), [consumer-ui.md](references/consumer-ui.md) |
| Multi-chunk seam alignment & coordinated scene revisions | [chunking.md](references/chunking.md), [scene-revision.md](references/scene-revision.md) |
| Optional Minecraft GUI/slot style, external methods & provenance | [minecraft.md](references/minecraft.md), [sources.md](references/sources.md) |
