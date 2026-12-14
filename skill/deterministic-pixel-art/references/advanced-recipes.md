# Advanced Recipes Index

High-density CLI index for all 12 advanced modules under `scripts/recipes/`. Run with `python -B`; replace `<r>` with `deterministic-pixel-art/scripts/recipes`.

| Module | Best For | One-Line Command |
| --- | --- | --- |
| `scene_ir` | Declarative 9-anchor `.pdl`/JSON layout, surface clipping & multi-variant compilation to JSON v1 or PNG | `python -B <r>/scene_ir.py render scene.pdl --out asset.png` (`compile ... --output-format grid\|draw\|atlas\|state-set --out spec.json`) |
| `pixel_repair` | Pixel QA diagnosis, explicit auto-repair (`de-corner`, `de-stray`, `clamp-binary-alpha`, `fix-symmetry`), ASCII text view & 3-col `DIFF(!)` | `python -B <r>/pixel_repair.py sprite.png --auto-repair de-corner,de-stray --out fixed.png` (`--diagnose`, `--text-view`, `--diff-with before.png`) |
| `explore` | Single-turn parameter grid search (<=32 variants) scored into a Top-K (A/B/C/D) 1x+6x contact sheet | `python -B <r>/explore.py --base scene.pdl --grid params.json --out-dir out --top-k 4 --scale 6` (`--preset rpg_tree\|boulder\|slime --grid-inline '{"seed":[0,1,2,3]}'`) |
| `autotile` | Deterministic Dual-Grid (5->16) & Blob47 (13->47) terrain atlases + Godot `.tres` & Tiled `.tsx` | `python -B <r>/autotile.py --mode blob47 --theme grass --tile-size 16 --out-dir tiles` (`--mode dual_grid`, `--theme stone`) |
| `sdf_organic` | Fixed-point 2D SDF + `smin` CSG organic sprites with optional Bayer dithering -> PNG + JSON v1 `grid` | `python -B <r>/sdf_organic.py --preset slime --size 32 --seed 0 --out-dir organic` (`--preset rpg_tree\|boulder\|slime\|all`) |
| `normal_map` | Dual-channel EDT + Sobel tangent-space normal map (`normal.png`) & palette-locked Bayer relighter (`relit.png`) | `python -B <r>/normal_map.py --input sprite.png --out-dir lit --palette "#1a1c2c,#3b5dc9,#41a6f6,#73eff7"` (`--flip-y` for DirectX) |
| `anim_rig` | Procedural skeletal animation, pixel-perfect rotation (`rotsprite`/`clean_edge`) & smear frames -> PNGs + `animation.json` | `python -B <r>/anim_rig.py --demo knight_idle_slash --rotation rotsprite --out-dir rig --aseprite knight.aseprite` |
| `iso_scene` | Strict 2:1 pixel-art isometric primitives & heightmap scenes -> PNG + JSON v1 `grid` + 3x preview | `python -B <r>/iso_scene.py --demo iso_crate_tower --out-dir iso` |
| `oklab_palette` | OKLCH hue-shifted ramps (`ramp`), lossless ramp swap (`swap`) & foreground-protected color quantization (`quantize`) | `python -B <r>/oklab_palette.py ramp --base "#3B8C4A" --steps 5` (`swap --in a.png --out b.png --src ... --dst ...`; `quantize --in a.png --out q.png --max-colors 8`) |
| `export_aseprite` | Pure-Python `.aseprite` binary exporter (layers, cels, palette, tags) with round-trip verification & JSON inspector | `python -B <r>/export_aseprite.py --spec asset.json --out asset.aseprite` (`--png`, `--animation`, or `--inspect asset.aseprite`) |
| `studio` | Zero-build local Preview Studio server (`[DPA_PIN]` feedback) or self-contained offline HTML preview export | `python -B <r>/studio.py --dir out --export-html preview.html` (or `--dir out --port 0` for local HTTP server) |
| `benchmark` | DPA-Bench: seed-locked 6-task AI agent deliverable benchmark with anti-cheat re-render verifier, `contact-sheet.png` & leaderboard | `python -B <r>/benchmark.py init --out-dir bench` (`score --dir bench --model MyModel`, `compare --scorecards a.json b.json`, `self-test --out-dir st`) |
