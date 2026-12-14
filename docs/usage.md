# Command examples

[中文](usage.zh-CN.md) · [README](../README.md)

Run these from the repository root after the README setup (applies to `v1.6.2`). From another working directory, use absolute paths. For an installed Skill, replace `src/pixel_art.py` with `<skill>/scripts/pixel_art.py`, `examples/` with `<skill>/assets/`, and `recipes/` with `<skill>/scripts/recipes/`.

## Shell-safe scoped edits (`--patch-dsl`)

Patch a grid spec without nested JSON quoting issues in Windows PowerShell or POSIX shells. `patch-grid` validates boundaries atomically and rolls back if any edit escapes the declared region:

```sh
python -B src/pixel_art.py patch-grid --spec examples/gem-16.json --patch-dsl "pal:c=4CE8FF; swap:a=c; px:4,5=h" --out output/gem-edited.json --render-out output/gem-edited.png --preview output/gem-edited-preview.png --compact
```

Supported semicolon-separated `op:args=value` directives are `pal:SYM=RRGGBB|null`, `px:x,y=SYM`, `rect:x,y,w,h=SYM`, `row:y[@hash4]=str`, `sub:x,y=r0/r1`, and `swap:OLD=NEW`. When a command fails, the JSON error payload includes a one-line `copy_fix` hint.

## Token-compact CLI & `RLE-Grid`

Add `--compact` to `render`, `inspect`, `patch-grid`, `explore.py`, `scene_ir.py`, or the `v1.6` asset recipes to cut JSON stdout volume by **50%–71%** (shorter paths, stripped redundant fields) without changing any rendered pixels:

```sh
python -B src/pixel_art.py render --spec examples/gem-16.json --out output/gem.png --preview output/gem-preview.png --compact
python -B src/pixel_art.py inspect --image output/gem.png --compact
```

For larger `32×32`–`128×128` grid specs, set `"rle": true` on `kind: "grid"` to enable lossless 1D run-length encoding (`"4.2x2."` instead of `"....xx.."`) and 2D row repeats (`"8.*2"`), shrinking spec text by `2.4×`–`6.1×` (digit palette symbols are disallowed in RLE mode).

## Edit a named atlas cell

Export one named cell without hand-copying layout coordinates:

```sh
python -B src/pixel_art.py import --image examples/workflows/atlas-before.png --metadata examples/workflows/atlas-before-layout.json --cell transfer --out output/transfer.json
```

Edit `output/transfer.json`, then replace that cell and verify the allowed change region. For a ready-to-run check, use the supplied replacement:

```sh
python -B src/pixel_art.py replace-cell --spec examples/workflows/atlas-editable.json --cell transfer --replacement examples/workflows/atlas-replacement.json --out output/candidate.json --image-out output/candidate.png --metadata output/candidate-layout.json
python -B src/pixel_art.py verify --image output/candidate.png --compare examples/workflows/atlas-before.png --allow-region 32 0 16 16 --out output/change.json
```

Expect `valid: true`, `changed_inside: 66`, and `changed_outside: 0`. Full-image import is also supported and preserves decoded 8-bit RGBA (original layers and drawing steps are not recovered).

`verify` requires static, single-frame PNGs at up to 8-bit channel depth for candidate, baseline, and optional mask. Embedded layout records have a 256 KiB serialized limit; for larger layouts, omit `--embed-metadata` and keep a separate `--metadata` JSON file. See [exact edit limits](../skill/deterministic-pixel-art/references/workflows.md).

## Change one grid color

Save this spec as `output/recolor.json` (also available at `examples/transparent-grid.json`):

```json
{"version":1,"kind":"grid","rows":["....",".xx.",".xx.","...."],"palette":{".":null,"x":"F5C26B"}}
```

Change `"x": "F5C26B"` to `"x": "62D8E8"`, leave `".": null` and `rows` unchanged, then render:

```sh
python -B src/pixel_art.py render --spec output/recolor.json --out output/recolor.png --preview output/recolor-preview.png --compact
```

Expect a `4×4` PNG with four cyan center pixels and a transparent border, plus a `32×32` (8× nearest-neighbor) preview.

## Inspect, repair & explore variants

```sh
python -B src/pixel_art.py inspect --image output/gem.png --grid --compact
python -B src/pixel_art.py review --image output/gem.png --out-dir output/gem-review
python -B recipes/pixel_repair.py output/gem.png --diagnose
python -B recipes/explore.py --preset slime --grid-inline '{"seed":[0,1,2,3]}' --out-dir output/explore-slime --top-k 4 --scale 6 --compact
```

`inspect` reports dimensions, colors, components, and OKLab value-regression checks. `pixel_repair.py` diagnoses and explicitly repairs corners, stray pixels, binary alpha, or symmetry. `explore.py` sweeps up to 32 variants into a scored Top-K contact sheet. See [review guide](../skill/deterministic-pixel-art/references/review.md) for visual checks—automated stats never replace inspecting `1×` on the target background.

## Game-asset & UI recipes

```sh
# Classic UI & scene recipes
python -B recipes/icons.py --out-dir output/icons --ink F5C26B
python -B recipes/buttons.py --out-dir output/buttons --width 96 --content 23 4 70 10
python -B recipes/chunk_pair.py --out-dir output/bridge

# v1.6.0 game-asset pipelines
python -B recipes/iso_scene.py --demo iso_crate_tower --out-dir output/iso
python -B recipes/autotile.py --mode blob47 --theme grass --tile-size 16 --out-dir output/tiles
python -B recipes/sdf_organic.py --preset slime --size 32 --seed 0 --out-dir output/organic
python -B recipes/normal_map.py --input output/organic/slime.png --out-dir output/lit --palette "#1a1c2c,#3b5dc9,#41a6f6,#73eff7"
python -B recipes/anim_rig.py --demo knight_idle_slash --rotation rotsprite --out-dir output/rig --aseprite output/rig/knight.aseprite
```

See [advanced-recipes.md](../skill/deterministic-pixel-art/references/advanced-recipes.md) for all 11 modules (`scene_ir`, `oklab_palette`, `export_aseprite`, `studio`, etc.), and the [browser UI demo](../demos/pixel-ui/README.md) for real font and hover-state checks.

## Recover from environment problems

Overwriting existing outputs requires `--force`; prefer writing new iterations to a fresh directory. If a mounted filesystem rejects hard links, pass `--portable-output` or set it once per shell (`$env:PIXELART_PORTABLE_OUTPUT = '1'` in PowerShell, `export PIXELART_PORTABLE_OUTPUT=1` in POSIX shells; `--no-portable-output` overrides a single command).

Keep the same Python executable for pip install and script execution. Use the pinned Pillow `12.3.0` baseline for byte-identical polygon rasterization; other supported Pillow versions (`>=10.4,<13`) may differ slightly in polygon fill. See [environment recovery](../skill/deterministic-pixel-art/references/workflows.md).
