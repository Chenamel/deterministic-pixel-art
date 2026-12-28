<!-- mcp-name: io.github.Chenamel/deterministic-pixel-art -->
<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/brand/header-en-dark.png">
  <source media="(prefers-color-scheme: light)" srcset="docs/images/brand/header-en-light.png">
  <img alt="Deterministic Pixel Art — editable pixels, exact changes" src="docs/images/brand/header-en-light.png" width="540">
</picture>

<br>

**Tell Claude Code, Cursor, or Codex what pixel art you need — it generates, edits, and exports `.aseprite` & Godot `.tres` for you.**
<br>
<sub>No standalone GUI and no paid Aseprite required. Just describe what you want in chat; your AI agent runs the MCP / Skill tools and writes ready-to-use files straight into your project.</sub>

<br><br>

[![Release](https://img.shields.io/github/v/release/Chenamel/deterministic-pixel-art?style=flat-square&label=release&labelColor=151C2C&color=38BDF8)](https://github.com/Chenamel/deterministic-pixel-art/releases/latest)
[![CI](https://img.shields.io/github/actions/workflow/status/Chenamel/deterministic-pixel-art/test.yml?branch=main&style=flat-square&label=CI&labelColor=151C2C&color=22C55E)](https://github.com/Chenamel/deterministic-pixel-art/actions/workflows/test.yml)
[![PyPI](https://img.shields.io/pypi/v/deterministic-pixel-art?style=flat-square&label=PyPI&labelColor=151C2C&color=F59E0B)](https://pypi.org/project/deterministic-pixel-art/)
[![DSH npm](https://img.shields.io/npm/v/dsh-skill-deterministic-pixel-art?style=flat-square&label=DSH&labelColor=151C2C&color=38BDF8)](https://www.npmjs.com/package/dsh-skill-deterministic-pixel-art)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-38BDF8?style=flat-square&labelColor=151C2C)](INSTALL.md)
[![MIT](https://img.shields.io/badge/license-MIT-22C55E?style=flat-square&labelColor=151C2C)](LICENSE)

<br>

[简体中文](README.zh-CN.md) &nbsp;·&nbsp; [Quick Start](#quick-start) &nbsp;·&nbsp; [Showcase](#showcase) &nbsp;·&nbsp; [Pipelines](#game-asset-pipelines) &nbsp;·&nbsp; [AI Install Guide](INSTALL.md) &nbsp;·&nbsp; [Releases](https://github.com/Chenamel/deterministic-pixel-art/releases) &nbsp;·&nbsp; [Changelog](CHANGELOG.md)

<br>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/dpa-demo-dark.gif">
  <source media="(prefers-color-scheme: light)" srcset="docs/images/dpa-demo-light.gif">
  <img alt="15-second demo: ask your AI agent to recolor the lantern glass to amber in a 6-item game sheet without disturbing the other items" src="docs/images/dpa-demo-light.gif" width="900">
</picture>

<br>
<sub><b>Driven entirely by your AI agent</b> — Ask in plain language to recolor the lantern glass to amber; your agent patches only that cell while the other five items and layout stay intact.</sub>

</div>

## Quick Start

### 1-Command MCP Server (Claude Code, Cursor, Codex, Windsurf)

Zero clone, zero paid Aseprite — connect 4 tools (`render_pixel_art`, `patch_pixel_art`, `export_aseprite`, `inspect_pixel_art`) with inline PNG / diff-crop visual feedback directly to your AI agent via `uvx`:

```json
{
  "mcpServers": {
    "deterministic-pixel-art": {
      "command": "uvx",
      "args": ["deterministic-pixel-art", "mcp"]
    }
  }
}
```

<sub><b>Scope:</b> MCP covers the 4 core tools (`render`, `patch-grid`, `.aseprite` export, `inspect`). For Godot `.tres` autotiles, PNG-native edits, and the other 10 recipes, install the Claude Code Plugin below or the Skill / CLI.</sub>

### Claude Code Plugin

```sh
/plugin marketplace add Chenamel/deterministic-pixel-art
/plugin install deterministic-pixel-art@deterministic-pixel-art
```

> [!TIP]
> **How you use it** — there is no separate GUI; just chat with your AI agent once installed:
> - *(MCP / Skill)* *"Draw a 32×32 brass lantern icon on a transparent background, and export both a PNG and an editable `.aseprite` file."*
> - *(MCP / Skill)* *"In the generated sprite sheet spec, recolor only the lantern glass to amber and leave the other five items untouched."*
> - *(Skill / CLI — included in Claude Code Plugin)* *"Build a 16×16 grass Blob-47 autotile sheet and export Godot `.tres` metadata into `assets/tiles/`."*
>
> Your agent runs the matching MCP tools (`render_pixel_art`, `patch_pixel_art`, `export_aseprite`) or Skill recipes automatically and writes files straight to disk. Drop `.png` / `.tres` into your engine, or open `.aseprite` in Aseprite to polish by hand later.

<details>
<summary><b>All install channels (AI Skill prompt, DSH Plugin, SkillHub, CLI / ZIP)</b></summary>

| Channel | Best For | Setup |
| :--- | :--- | :--- |
| **MCP Server (`uvx`)** | Claude Code, Cursor, Codex, Windsurf | Add the `.mcp.json` snippet above (4 lightweight tools, compact JSON + inline PNG/diff preview enabled automatically) |
| **AI Coding Agents (Skill)** | Codex, Claude Code, Antigravity, Cursor | Paste the prompt below, or see [INSTALL.md](INSTALL.md) for `.venv` and `npx skills` |
| **DSH Plugin (`0.3.3`)** | DeepSeek Harness with live `Pixel Preview` & `[DPA_PIN]` | Install `dsh-skill-deterministic-pixel-art@0.3.3` via npm or archive ([DSH guide](integrations/dsh/README.md)) |
| **SkillHub (`1.6.3`)** | SkillHub desktop/CLI users | Install `deterministic-pixel-art` (verified against GitHub Release SHA-256) |
| **Standalone ZIP / CLI** | Local scripts, CI, offline workflows | Download `deterministic-pixel-art-v1.7.1.zip` from [Latest Release](https://github.com/Chenamel/deterministic-pixel-art/releases/latest) |

**Paste into any AI agent with terminal and file access:**

> Read <https://github.com/Chenamel/deterministic-pixel-art/blob/main/INSTALL.md> and install deterministic-pixel-art from the latest stable release. Check that it supports my task, then generate a small sample PNG to confirm the setup works.

**Local CLI (for scripts / CI, Python 3.10+ & Pillow `>=10.4,<13`):**

```sh
git clone https://github.com/Chenamel/deterministic-pixel-art.git
cd deterministic-pixel-art
python -m venv .venv
python -m pip install -r requirements.txt
python -B src/pixel_art.py render --spec examples/gem-16.json --out output/gem.png --preview output/gem-preview.png --compact
```

</details>

## Showcase

<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/v16-recipes-showcase.png">
  <source media="(prefers-color-scheme: light)" srcset="docs/images/v16-recipes-showcase-light.png">
  <img alt="Deterministic v1.6.0 game-asset recipes: isometric 2:1 tower, Blob-47 autotile atlas, fixed-point SDF organic sprites, tangent-space normal map with OKLCH palette ramp, and RotSprite skeletal animation frames" src="docs/images/v16-recipes-showcase-light.png" width="900">
</picture>

<sub><b>Game assets your agent can generate on demand</b> — 2:1 isometric scenes (<code>iso_scene.py</code>), Blob-47 terrain atlases + Godot <code>.tres</code> (<code>autotile.py</code>), organic SDF sprites (<code>sdf_organic.py</code>), normal maps &amp; palette relighting (<code>normal_map.py</code> + <code>oklab_palette.py</code>), and RotSprite skeletal animations (<code>anim_rig.py</code>).</sub>

<br><br>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="demos/travel-kit/assets/overview.png">
  <source media="(prefers-color-scheme: light)" srcset="docs/images/travel-kit-overview-light.png">
  <img alt="Original travel kit: six 32px items composed into a 192x160 inventory panel" src="docs/images/travel-kit-overview-light.png" width="900">
</picture>

<sub><b>Complete item sets &amp; inventory UI</b> — Six 32×32 sprites composed into a 192×160 panel, with JSON specs kept alongside so your agent can revise individual items later (<a href="demos/travel-kit/README.md">walkthrough</a> · <a href="demos/travel-kit/assets/ui.png">1× PNG</a> · <a href="demos/travel-kit/assets/after.json">JSON spec</a>).</sub>

</div>

## What You Get

| Fast Local Engine | Light on Agent Context | Compact Output | Battle-Tested |
| :--- | :--- | :--- | :--- |
| **6×–19× faster** | **-65% `SKILL.md`** | **-50% to -71% `--compact`** | **502 tests · 43 baselines** |
| `analyze_advisory` 19.4×, `inspect_image` 19.1× | `~3,734 → ~1,301` tokens | `RLE-Grid` 2.4×–6.1×, `.pdl` IR 19.2× | Clean binary alpha & reliable exports |

- **Editable files written straight to your repo:** Your agent saves JSON source specs alongside 1× PNGs and can call `export_aseprite` to write real `.aseprite` files (layers, cels, palettes, tags) without Aseprite installed.
- **Ask for tweaks without breaking previous work:** Tell your agent to recolor one part or swap one tile in a sheet without re-rolling the rest. Cross-shell `--patch-dsl` keeps agent commands reliable even in Windows PowerShell.
- **Built for AI tool loops:** Error payloads return a one-line `copy_fix` hint so agents self-correct; `--compact` trims tool output by 50%–71%; contrast guards catch muddy shading before the agent hands files back.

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

<details>
<summary><b>Workflow guides, examples &amp; scope boundaries</b></summary>

| Goal | Start Here |
| :--- | :--- |
| One-step delivery & packaging bundle | `recipes/asset_toolkit.py`, [toolkit guide](skill/deterministic-pixel-art/references/toolkit.md) |
| Item sets & inventory UI | [Travel kit demo](demos/travel-kit/README.md), [UI guide](skill/deterministic-pixel-art/references/ui.md), [browser UI demo](demos/pixel-ui/README.md) |
| Icons & asymmetric sprites | [Mirrored gem](examples/gem-16.json), [32×32 ship](examples/asymmetric-ship-32.json), [pixel-art guide](skill/deterministic-pixel-art/references/pixel-art.md) |
| Edit an existing PNG or atlas cell | [Import, replace-cell & verify](docs/usage.md#edit-a-named-atlas-cell), [more CLI examples](docs/usage.md) |
| Multi-chunk large scenes | [Chunk contracts](skill/deterministic-pixel-art/references/chunking.md), [four-part bridge demo](demos/chunk-scene/README.md) |
| Custom Python generators & Minecraft UI | [Format reference](skill/deterministic-pixel-art/references/formats.md), [Minecraft guide](skill/deterministic-pixel-art/references/minecraft.md) |

- **Built for hard-edged pixel art:** Direct PNG editing targets static, single-frame PNGs up to 8-bit channel depth. Keep the JSON spec or original PNG so your agent can revise it cleanly later.
- **Inspect at 1×:** Built-in checks catch unintended edits, disconnected bits, stray specks, and low contrast; silhouette readability on your target background still calls for a quick visual check at native scale.
- **Verification matrix:** Supported Python/Pillow versions, baseline coverage, and agent trial notes live in [Verification details & limits](docs/verification.md).

```sh
python -m pip install -r requirements-dev.txt
python -B tools/check.py
```

Runtime source lives in `src/`, asset pipelines in `recipes/`, and Skill authoring files in `skill-content/`. See [Contributing](CONTRIBUTING.md), [source-to-Skill map](CONTRIBUTING.md#source-and-generated-skill), and [fixture provenance](docs/PROVENANCE.md).

</details>

## Help, Contribute & License

Found a bug or workflow gap? [Open an issue](https://github.com/Chenamel/deterministic-pixel-art/issues) with the command, error message, Python/Pillow versions, and a minimal input, or join [Discussion #30](https://github.com/Chenamel/deterministic-pixel-art/discussions/30).

Code, original artwork, and the standalone Skill are licensed under [MIT](LICENSE). Repository previews use Silkscreen Regular ([SIL OFL 1.1](demos/pixel-ui/fonts/OFL.txt)) and Fusion Pixel Font ([SIL OFL 1.1](assets/brand/font-notices/README.md)), which are not bundled in the Skill ZIP. Pillow and development-only PyYAML/Ruff are installed separately via pip.
