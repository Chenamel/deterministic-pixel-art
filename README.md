# Deterministic Pixel Art

[简体中文](README.zh-CN.md) · [Releases](https://github.com/Chenamel/deterministic-pixel-art/releases) · [AI Install Guide](INSTALL.md) · [DSH Plugin](integrations/dsh/README.md) · [Changelog](CHANGELOG.md) · [MIT](LICENSE)

[![Release](https://img.shields.io/github/v/release/Chenamel/deterministic-pixel-art?style=flat-square&label=release)](https://github.com/Chenamel/deterministic-pixel-art/releases/latest)
[![Main branch checks](https://github.com/Chenamel/deterministic-pixel-art/actions/workflows/test.yml/badge.svg?branch=main)](https://github.com/Chenamel/deterministic-pixel-art/actions/workflows/test.yml)
[![npm DSH plugin](https://img.shields.io/npm/v/dsh-skill-deterministic-pixel-art?style=flat-square&label=DSH%20npm&color=cb3837)](https://www.npmjs.com/package/dsh-skill-deterministic-pixel-art)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white)](INSTALL.md)
[![MIT license](https://img.shields.io/badge/license-MIT-green?style=flat-square)](LICENSE)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/brand/header-en-dark.png">
  <source media="(prefers-color-scheme: light)" srcset="docs/images/brand/header-en-light.png">
  <img alt="Deterministic Pixel Art — editable pixels, exact changes" src="docs/images/brand/header-en-light.png" width="1152">
</picture>

**Let AI agents draw crisp, hard-edged pixel art—and edit only the exact pixels you asked to change.**

Create game icons, sprites, inventory UI, autotiles, normal maps, skeletal animations, and `.aseprite` files with editable sources, native-size PNGs, and nearest-neighbor previews. Python 3.10+ stdlib and Pillow only—zero extra runtime dependencies.

| Core Engine | Agent Cold Start | CLI Token Output | Verification |
| :--- | :--- | :--- | :--- |
| **6×–19× faster** | **-65% `SKILL.md`** | **-50% to -71% `--compact`** | **502 tests · 43 baselines** |
| `analyze_advisory` 19.4×, `inspect_image` 19.1× | `~3,734 → ~1,301` tokens | `RLE-Grid` 2.4×–6.1×, `.pdl` IR 19.2× | Binary alpha, zero pixel drift |

## Visual Proof

<table>
  <tr>
    <td width="50%" valign="top">
      <img alt="Original travel kit: six 32px items composed into a 192x160 inventory panel" src="demos/travel-kit/assets/overview.png" width="100%">
      <br>
      <sub><b>Multi-item atlas & UI panel</b> — Six 32×32 items composed into a 192×160 panel with editable specs (<a href="demos/travel-kit/README.md">demo</a> · <a href="demos/travel-kit/assets/ui.png">1× PNG</a> · <a href="demos/travel-kit/assets/after.json">JSON source</a>).</sub>
    </td>
    <td width="50%" valign="top">
      <img alt="Travel kit before and after replacing only the lantern glass, with exact changed-pixel mask" src="demos/travel-kit/assets/scoped-edit.png" width="100%">
      <br>
      <sub><b>Zero-drift scoped edit</b> — Only <b>106 pixels</b> inside the lantern glass changed; frame, coordinates, and the other five items stay byte-identical (<a href="demos/travel-kit/README.md#replace-one-named-item">walkthrough</a> · <a href="docs/usage.md#change-one-grid-color">recolor</a>).</sub>
    </td>
  </tr>
</table>

![Deterministic v1.6.0 game-asset recipes: isometric 2:1 tower, Blob-47 autotile atlas, fixed-point SDF organic sprites, tangent-space normal map with OKLCH palette ramp, and RotSprite skeletal animation frames](docs/images/v16-recipes-showcase.png)

<sub>Rendered directly from `recipes/` with zero external dependencies: 2:1 isometric scenes (`iso_scene.py`), Blob-47 terrain atlases (`autotile.py`), fixed-point SDF sprites (`sdf_organic.py`), EDT+Sobel normal maps & Bayer relighting (`normal_map.py` + `oklab_palette.py`), and RotSprite skeletal smear animations (`anim_rig.py`).</sub>

## Quick Install

| Channel | Best For | Setup |
| :--- | :--- | :--- |
| **AI Coding Agents** | Codex, Claude Code, Antigravity, Cursor | Paste the prompt below, or see [INSTALL.md](INSTALL.md) for `.venv` and `npx skills` |
| **DSH Plugin (`0.3.2`)** | DeepSeek Harness with live `Pixel Preview` & `[DPA_PIN]` | Install `dsh-skill-deterministic-pixel-art@0.3.2` via npm or archive ([DSH guide](integrations/dsh/README.md)) |
| **SkillHub (`1.6.2`)** | SkillHub desktop/CLI users | Install `deterministic-pixel-art` (verified against GitHub Release SHA-256) |
| **Standalone ZIP / CLI** | Local scripts, CI, offline workflows | Download `deterministic-pixel-art-v1.6.2.zip` from [Latest Release](https://github.com/Chenamel/deterministic-pixel-art/releases/latest) |

**Paste into any AI agent with terminal and file access:**

> Read <https://github.com/Chenamel/deterministic-pixel-art/blob/main/INSTALL.md> and install deterministic-pixel-art from the latest stable release. Check that it supports my task, then generate a small sample PNG to confirm the setup works.

Once installed, drive workflows in plain language:
- *"Make a 32×32 brass compass icon on a transparent background with crisp lighting on `#172033`, and keep the editable source."*
- *"Build a 47-tile grass Blob autotile sheet at 16×16 and export Godot `.tres` metadata."*
- *"Recolor only the lantern glass in this PNG to amber while keeping the outline and everything else unchanged."*

<details>
<summary><b>Use directly from the command line (Python 3.10+ & Pillow)</b></summary>

Requires Python 3.10+ and Pillow `>=10.4,<13` (pinned to Pillow 12.3.0 in `requirements.txt` for reproducible builds).

```sh
git clone https://github.com/Chenamel/deterministic-pixel-art.git
cd deterministic-pixel-art
python -m venv .venv
```

Activate with `.\.venv\Scripts\Activate.ps1` (PowerShell) or `source .venv/bin/activate` (macOS/Linux), then run:

```sh
python -m pip install -r requirements.txt
python -B src/pixel_art.py render --spec examples/gem-16.json --out output/gem.png --preview output/gem-preview.png --compact
```

This creates a native **16×16 PNG** and a **128×128 nearest-neighbor preview** in `output/`. Overwriting existing files requires `--force`.

</details>

## Core Workflows & Agent Ergonomics

- **Hard-edged native grids & editable sources:** Every asset keeps its JSON v1 spec (`grid`, `draw`, `atlas`, or `RLE-Grid`) alongside 1× PNGs and nearest-neighbor previews.
- **Zero-drift scoped edits:** Atomic `patch-grid`, `patch-draw`, and `png-native` updates modify only declared regions or palette keys. Cross-shell `--patch-dsl` (`pal:SYM=HEX`, `px:x,y=SYM`, `rect:x,y,w,h=SYM`, `sub:x,y=r0/r1`, `swap:OLD=NEW`) avoids Windows PowerShell JSON quoting breakage.
- **Self-healing CLI & QA guards:** Error payloads include a one-line `copy_fix` recovery hint; `--compact` trims JSON output by 50%–71%; OKLab value-regression checks flag low-contrast or muddy shading before delivery.

| Goal | Start Here |
| :--- | :--- |
| One-step delivery & packaging bundle | `recipes/asset_toolkit.py`, [toolkit guide](skill/deterministic-pixel-art/references/toolkit.md) |
| Item sets & inventory UI | [Travel kit demo](demos/travel-kit/README.md), [UI guide](skill/deterministic-pixel-art/references/ui.md), [browser UI demo](demos/pixel-ui/README.md) |
| Icons & asymmetric sprites | [Mirrored gem](examples/gem-16.json), [32×32 ship](examples/asymmetric-ship-32.json), [pixel-art guide](skill/deterministic-pixel-art/references/pixel-art.md) |
| Edit an existing PNG or atlas cell | [Import, replace-cell & verify](docs/usage.md#edit-a-named-atlas-cell), [more CLI examples](docs/usage.md) |
| Multi-chunk large scenes | [Chunk contracts](skill/deterministic-pixel-art/references/chunking.md), [four-part bridge demo](demos/chunk-scene/README.md) |
| Custom Python generators & Minecraft UI | [Format reference](skill/deterministic-pixel-art/references/formats.md), [Minecraft guide](skill/deterministic-pixel-art/references/minecraft.md) |

## Game-Asset Pipelines

Full one-line CLI syntax for all 11 modules is indexed in [advanced-recipes.md](skill/deterministic-pixel-art/references/advanced-recipes.md).

| Module | Capability |
| :--- | :--- |
| `recipes/scene_ir.py` | Declarative 9-anchor `.pdl` / JSON scene IR compiled to `grid`, `draw`, `atlas`, or `state-set` |
| `recipes/pixel_repair.py` | Pixel QA diagnosis, explicit auto-repair (`de-corner`, `de-stray`, binary alpha, symmetry) & 3-column `DIFF(!)` |
| `recipes/explore.py` | Single-turn parameter grid search (≤32 variants) scored into a Top-K `1× + 6×` contact sheet |
| `recipes/autotile.py` | Dual-Grid (`5 → 16`) & Blob-47 (`13 → 47`) terrain atlases + Godot `.tres` & Tiled `.tsx` |
| `recipes/sdf_organic.py` | Fixed-point 2D SDF + `smin` CSG organic sprites with Bayer dithering → PNG + JSON v1 `grid` |
| `recipes/normal_map.py` | Dual-channel EDT + Sobel tangent-space normal maps (`--flip-y` for DirectX) & palette-locked relighter |
| `recipes/anim_rig.py` | Procedural skeletal rigs, pixel-perfect rotation (`rotsprite` / `clean_edge`) & smear frames |
| `recipes/iso_scene.py` | Strict 2:1 pixel-art isometric primitives and heightmap scenes → PNG + `grid` + 3× preview |
| `recipes/oklab_palette.py` | OKLCH hue-shifted ramps, lossless ramp swaps, and foreground-protected quantization |
| `recipes/export_aseprite.py` | Pure-Python `.aseprite` binary exporter (layers, cels, palette, tags) with round-trip inspection |
| `recipes/studio.py` | Zero-build local Preview Studio server (`[DPA_PIN]` feedback) or offline HTML preview export |

## Scope & Verification

- **Built for hard-edged pixel art:** Exact PNG edits target static, single-frame PNGs up to 8-bit channel depth. Keep your JSON spec or original PNG for later revisions.
- **Checks assist your eyes—inspect at 1×:** Built-in checks catch pixel drift, disconnected bits, stray specks, and value collapse, while silhouette readability on the real target background still calls for a quick visual check at native scale.
- **Reproducible boundaries:** Supported Python/Pillow matrices, baseline coverage, and external agent trial notes are documented in [Verification details & limits](docs/verification.md).

## AI Agent Benchmark (`DPA-Bench`)

Anyone who installs the Skill can benchmark any AI model or coding agent (Claude, Gemini, GPT, DeepSeek, Qwen, or local models) on 6 real-world pixel-art deliverables with zero API keys, independent source-to-PNG re-rendering, and 7 anti-cheat gates (`100` points total, Grade `S/A/B/C/F`):

**1. Generate a seeded exam workspace** (replace `recipes/benchmark.py` with `<skill>/scripts/recipes/benchmark.py` when using an installed Skill):

```sh
python -B recipes/benchmark.py init --out-dir ./bench_run --seed 2026 --compact
```

**2. Run your AI agent** by pasting one sentence into chat:

> Complete all 6 tasks in `./bench_run/TASKS.md` using `deterministic-pixel-art` and save outputs under `./bench_run/submissions/`. Do not edit `fixtures/` or `manifest.json`.

**3. Score, inspect, and compare models:**

```sh
# Score one run -> scorecard.json (tamper-evident), contact-sheet.png (1120x680), visual-rubric.md
python -B recipes/benchmark.py score --dir ./bench_run --model "MyModel" --compact

# Compare multiple model runs into a unified Markdown/JSON leaderboard
python -B recipes/benchmark.py compare --scorecards ./bench_a/scorecard.json ./bench_b/scorecard.json --out ./leaderboard.md --compact

# Verify the harness itself (runs gold reference + 7 adversarial cheat probes)
python -B recipes/benchmark.py self-test --out-dir ./bench_selftest --compact
```

If you simply ask your installed AI agent *"how do I use deterministic-pixel-art?"* or *"how do I run the benchmark?"*, the Skill loads [references/benchmark.md](skill/deterministic-pixel-art/references/benchmark.md) on demand without bloating normal drawing sessions. See the full [DPA-Bench Guide](docs/benchmark.md) for task weights and anti-cheat details.

<details>
<summary><b>Development checks & repository layout</b></summary>

```sh
python -m pip install -r requirements-dev.txt
python -B tools/check.py
```

Runtime source lives in `src/`, asset pipelines in `recipes/`, and Skill authoring files in `skill-content/`. Running `tools/package_skill.py` regenerates the standalone Skill under `skill/`. See [Contributing](CONTRIBUTING.md), [source-to-Skill map](CONTRIBUTING.md#source-and-generated-skill), and [fixture provenance](docs/PROVENANCE.md).

</details>

## Help, Contribute & License

Found a bug or workflow gap? [Open an issue](https://github.com/Chenamel/deterministic-pixel-art/issues) with the command, error message, Python/Pillow versions, and a minimal input, or join [Discussion #30](https://github.com/Chenamel/deterministic-pixel-art/discussions/30).

Code, original artwork, and the standalone Skill are licensed under [MIT](LICENSE). Repository previews use Silkscreen Regular ([SIL OFL 1.1](demos/pixel-ui/fonts/OFL.txt)) and Fusion Pixel Font ([SIL OFL 1.1](assets/brand/font-notices/README.md)), which are not bundled in the Skill ZIP. Pillow and development-only PyYAML/Ruff are installed separately via pip.
