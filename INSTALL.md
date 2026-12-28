# Install for an AI agent

Use this guide when asked to install `deterministic-pixel-art`. You need terminal/file access, Python 3.10+, and Pillow (`>=10.4,<13`). Browsing the repository alone does not install the tool.

**What `v1.7.1` gives you:** zero-Aseprite stdio MCP server (`uvx deterministic-pixel-art mcp`) with bounded inline PNG/diff visual previews, crisp hard-edged pixel art, icons, multi-state UI, zero-drift scoped PNG/grid edits (`patch-grid`, `patch-draw`, `--patch-dsl`), token-compact CLI output (`--compact`, `RLE-Grid`), self-healing error hints (`copy_fix`), and 11 zero-dependency game-asset pipelines (`.aseprite`, OKLCH, Blob-47 autotiles, SDF sprites, normal maps, skeletal animation rigs, 2:1 isometric scenes, declarative `.pdl` IR, batch explorer, and local preview studio).

- **Using MCP (`uvx`, Claude Code / Cursor / Codex / Windsurf)?** Add `.mcp.json` with `"command": "uvx"`, `"args": ["deterministic-pixel-art", "mcp"]` for the 4 core tools (`render_pixel_art`, `patch_pixel_art`, `export_aseprite`, `inspect_pixel_art`) with inline PNG / diff-crop previews.
- **Using Claude Code Plugin (MCP + full Skill)?** Run `/plugin marketplace add Chenamel/deterministic-pixel-art` then `/plugin install deterministic-pixel-art@deterministic-pixel-art`.
- **Using DSH (DeepSeek Harness)?** Install `dsh-skill-deterministic-pixel-art@0.3.3` directly via the [DSH quick-start](integrations/dsh/README.md) instead of manual unpacking.
- **Using SkillHub?** Install `deterministic-pixel-art` (`1.6.3`, verified against GitHub Release SHA-256).

## 1. Choose the destination

Prefer a project-local install unless the user requests an all-projects install.

| Environment | Destination |
| --- | --- |
| Current Codex | `<project>/.agents/skills/deterministic-pixel-art`; user-wide: `~/.agents/skills/deterministic-pixel-art` |
| Another agent with Skill support | Its documented Skill directory; do not assume Codex paths |
| Cloud task or agent without Skill discovery | `<task>/tools/deterministic-pixel-art`; read its `SKILL.md` explicitly and invoke its scripts |

[Current Codex locations](https://developers.openai.com/codex/skills/) differ from older installations under `~/.codex/skills` or `$CODEX_HOME/skills`. If an existing copy is already discovered, reuse it or report its version; do not create a duplicate or overwrite it silently. Keep update backups outside folders the agent scans for Skills so both versions are not loaded at once.

## 2. Get the latest stable package (`v1.7.1`)

Read `https://api.github.com/repos/Chenamel/deterministic-pixel-art/releases/latest` and select the `deterministic-pixel-art-<tag>.zip` and `SHA256SUMS.txt` assets from that same release. Follow the returned download URLs; do not guess a versioned filename.

Download to a temporary directory, verify the ZIP SHA-256 against its exact entry in `SHA256SUMS.txt`, and extract its single `deterministic-pixel-art` folder to the chosen destination. Reject a hash mismatch, unexpected paths outside that folder, or an existing destination. A same-release checksum detects corruption or mismatched downloads; it is not an independent publisher signature.

Use a repository checkout or prerelease only when explicitly requested: copy that ref's complete `skill/deterministic-pixel-art` folder (never `skill-content/`, which has no runtime) and record the resolved commit.

<details>
<summary>Version capability reference (check before reusing an older local install)</summary>

- **v1.7.1 (current latest)**: Adds the `mcp-name` verification marker for the Official MCP Registry and automates registry publishing alongside PyPI Trusted Publishing.
- **v1.7.0**: Zero-dependency stdio MCP server on PyPI (`uvx deterministic-pixel-art mcp`), bounded inline PNG/diff visual feedback (`48 KiB` cap), MCP protocol compliance (`instructions`, version-gated `ToolAnnotations`, empty `resources/list` & `prompts/list`), official `server.json`, `.claude-plugin` marketplace manifests, `autotile.py --res-prefix`, and 16-bit `.aseprite` cel bounds guards.
- **v1.6.3**: Clean rollback release removing the deprecated `v1.6.2` `DPA-Bench` experiment and restoring the pure `v1.6.1` Skill bundle across GitHub, DSH `0.3.3`, and SkillHub `1.6.3`. **Do not use `v1.6.2` / DSH `0.3.2` / SkillHub `1.6.2`.**
- **v1.6.1**: Fixes `--patch-dsl` docs and self-healing `INVALID_PATCH_DSL` hints, aligns CLI examples with real `argparse`, fixes standalone ZIP `sys.path` bootstrapping for `scene_ir.py` / `explore.py`, and bundles bytecode-free + `--compact` recipe hardening.
- **v1.6.0**: 6×–19× core engine acceleration, shell-safe `--patch-dsl`, `RLE-Grid`, `--compact` CLI output (-50% to -71%), self-healing `copy_fix` errors, OKLab value-regression QA guard, railroad `SKILL.md` (-65% cold-start tokens), and 11 new game-asset recipes (`scene_ir`, `pixel_repair`, `explore`, `autotile`, `sdf_organic`, `normal_map`, `anim_rig`, `iso_scene`, `oklab_palette`, `export_aseprite`, `studio`).
- **v1.5.0**: inline `render` contract flags (`--max-colors`, `--binary-alpha`, `--single-component`, `--no-isolated`, `--x-silhouette-symmetric`), atomic `patch-grid`, and structured `fix_hint`.
- **v1.4.0–v1.4.1**: `asset_toolkit.py` one-step delivery/rebuild, `patch-draw`, expanded `Canvas` helpers, bytecode-free Skill execution.
- **v1.2.0–v1.3.0**: `render`, `preview`, `validate`, `review`, `import`, `inspect`, `replace-cell`, `verify`, `assemble`, `recolor`, paged atlas review, tile-scene and animation export recipes.
- **v1.1.1**: `render`, `preview`, `validate`, `review` only.

Exact `recolor` and `verify` accept only static, single-frame PNGs with channel depth at most 8 bits. Do not report an older install as ready for a task its command set cannot perform.

</details>

## 3. Prepare Python

Reuse a compatible environment, or create `<project>/.venv-pixel-art` with `python -m venv .venv-pixel-art`. Use that environment's Python for both installation and execution:

- Windows: `.venv-pixel-art/Scripts/python.exe`
- macOS/Linux: `.venv-pixel-art/bin/python`

Replace `<python>` with that executable and `<skill>` with the absolute installed folder (quote paths with spaces), then install the Skill's pinned requirements:

```text
<python> -m pip install -r <skill>/requirements.txt
```

Do not require Python 3.14 specifically; Python 3.10+ with Pillow `>=10.4,<13` is supported (Pillow `12.3.0` is pinned for exact reproduction). If the mounted task directory cannot create a venv, create it in local temporary storage. If `pip`/`ensurepip` is unavailable, use an available pip's `--python <venv-python>` or report the blocker without replacing system Python.

## 4. Verify before reporting success

Read the installed `SKILL.md`, then run from the task directory into a fresh output directory:

```text
<python> -B <skill>/scripts/pixel_art.py --help
<python> -B <skill>/scripts/pixel_art.py render --spec <skill>/assets/gem-16.json --out output/pixel-art-install-check/gem.png --preview output/pixel-art-install-check/gem-preview.png --compact
<python> -B <skill>/scripts/recipes/asset_toolkit.py deliver --source <skill>/assets/gem-16.json --out-dir output/pixel-art-install-check/toolkit-gem --pack-zip output/pixel-art-install-check/toolkit-gem.zip
```

Verify with Pillow that `gem.png` is `16×16` RGBA and `gem-preview.png` is a `128×128` nearest-neighbor preview. If a mounted filesystem rejects hard links on output creation, retry with `--portable-output` (or set `PIXELART_PORTABLE_OUTPUT=1`); `--force` does not fix mount support.

Report the installed version/source, Skill folder, Python executable, and verified PNG paths. Distinguish successful script execution from native Skill discovery (check the agent's Skill list if available; Codex may require a restart to detect a new Skill).

## Optional: Node.js `npx skills` CLI

The third-party [skills CLI](https://github.com/vercel-labs/skills) installs **the default-branch repository copy** (which may differ from a tagged release) and does not install Python or Pillow. Tested with `skills@1.7.4` on Node.js `>=22.20`:

```sh
npx --yes skills@1.7.4 add https://github.com/Chenamel/deterministic-pixel-art/tree/main/skill/deterministic-pixel-art --skill deterministic-pixel-art --agent codex --copy --yes
```

Always pass the full `skill/deterministic-pixel-art` subdirectory URL (never `skill-content/`), then complete Steps 3–4.

[Back to README](README.md) · [简体中文入口](README.zh-CN.md)
