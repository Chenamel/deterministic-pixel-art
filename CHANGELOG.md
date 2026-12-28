# Changelog

## 1.7.1 (2026-12-28)

- **Official MCP Registry metadata & automation:** Adds the `mcp-name: io.github.Chenamel/deterministic-pixel-art` verification comment to `README.md` (mirrored in `README.zh-CN.md`), adds a prerelease guard to PyPI publishing, and chains an automated `publish-mcp-registry` job (via `mcp-publisher` `v1.8.46` and GitHub OIDC) after PyPI uploads.

## 1.7.0 (2026-12-28)

- **Zero-dependency stdio MCP server & PyPI (`uvx`) distribution:** Ships `deterministic-pixel-art` on PyPI with one-line `uvx deterministic-pixel-art mcp` (and `dpa-mcp` entry point) plus official MCP Registry `server.json` and `.claude-plugin` marketplace manifests.
- **MCP inline visual feedback & protocol compliance:** `render_pixel_art` (`inline_preview="compact"`), `patch_pixel_art` (`inline_preview="diff"`, changed-bbox crop), and `inspect_pixel_art` (opt-in `inline_preview="compact"` with `region`) return bounded MCP `ImageContent` PNGs with a hard 48 KiB auto-omission guard; adds handshake `instructions`, protocol-gated `ToolAnnotations` (`>=2025-03-26`), and empty-list handlers for `resources/list`, `resources/templates/list`, and `prompts/list`.
- **Recipe & safety hardening:** Adds `--res-prefix` to `recipes/autotile.py`, guards signed 16-bit cel origins (`<= 32767`) in `recipes/export_aseprite.py`, validates MCP preview arguments unconditionally, and aligns `MCP vs CLI` capability routing across docs and `SKILL.md`.
- **Dual-theme bilingual homepage:** Refreshes `README.md` and `README.zh-CN.md` with light/dark `<picture>` demo GIFs, light-mode showcase twins, and GitHub native `[!TIP]` usage examples.

## 1.6.3 (2026-12-14)

- **Rollback of `v1.6.2` (`DPA-Bench` removed — DO NOT USE `v1.6.2` / DSH `0.3.2` / SkillHub `1.6.2`):** Reverts PR `#57` and `#58`, completely removing the experimental `DPA-Bench` script, references, and frontpage documentation from the main Skill package and restoring the clean `v1.6.1` runtime, `SKILL.md`, and docs. Anyone who installed `v1.6.2`, `dsh-skill-deterministic-pixel-art@0.3.2`, or SkillHub `1.6.2` should upgrade immediately to `v1.6.3` / DSH `0.3.3` / SkillHub `1.6.3`.
- **DSH `0.3.3` & SkillHub `1.6.3`:** Repackages the clean `v1.6.3` Skill bundle across GitHub Releases, npm (`dsh-skill-deterministic-pixel-art@0.3.3`, with `0.3.2` deprecated), and SkillHub (`1.6.3`).
- See [docs/releases/v1.6.3.md](docs/releases/v1.6.3.md) ([简体中文](docs/releases/v1.6.3.zh-CN.md)) for the rollback notice, checksums, and package status.

## 1.6.1 (2026-12-13)

- **Documentation & CLI contract alignment:** Fixed `--patch-dsl` examples across `SKILL.md`, `README*.md`, and `docs/usage*.md` to use the real semicolon-separated `op:args=value` syntax (`pal:`, `px:`, `rect:`, `row:`, `sub:`, `swap:`), removed nonexistent `--compact` flags from `INSTALL.md` (`asset_toolkit.py deliver`) and `docs/usage*.md` (`replace-cell`, `verify`), added required `--grid-inline` to `explore.py --preset` examples, and clarified `"rle": true` and 2D `*N` repeats for `RLE-Grid`.
- **Self-healing `--patch-dsl` diagnostics:** Attached `INVALID_PATCH_DSL`, a concise 6-directive `op:args=value` cheat sheet in `fix_hint`, and a one-line `copy_fix` to `parse_patch_dsl_for_grid`, `parse_patch_dsl_for_draw`, and CLI error fallbacks.
- **Standalone Skill recipe portability & hardening:** Fixed `sys.path` bootstrapping in `recipes/scene_ir.py` and `recipes/explore.py` so all 25 packaged recipes run cleanly from an unpacked Skill ZIP without repository `PYTHONPATH`, synced bytecode-free + `--compact` recipe hardening into `skill/`, and added `tests/test_doc_cli_contract.py` to block future doc/CLI drift.
- **Brand & DSH `0.3.1`:** Removed the stale `v1.5` label from `docs/images/brand/social-preview-zh-CN.png` (`MIT 开源`) and bumped the DSH plugin bundle to `0.3.1` (Skill `v1.6.1`) and SkillHub installer to `1.6.1`.
- See [docs/releases/v1.6.1.md](docs/releases/v1.6.1.md) ([简体中文](docs/releases/v1.6.1.zh-CN.md)) for release checksums and package status.

## 1.6.0 (2026-12-13)

- **Core engine & CLI acceleration:** Replaced full-image Python loops in `core.py`, `edit.py`, `analysis.py`, `review.py`, and `toolkit.py` with Pillow C operations and fixed the $O((W \cdot H)^2)$ `compile_state_set` bottleneck (6×–19× speedups on 64×64–128×128 canvases) plus lazy CLI imports.
- **Token economy & weak-model floor lifting:** Added shell-quoting-proof `--patch-dsl` and stdin `--patch-inline -` (with `SHELL_QUOTE_CORRUPTION` diagnostics), native JSON v1 `RLE-Grid` (`"rle": true`), `--compact` CLI JSON output (-50% to -71% bytes), structured self-healing error payloads (`error_code` + `copy_fix`), OKLab value/topology regression guards (`analyze_value_regression`), and compressed `SKILL.md` to a 3-way railroad entry (-65.2% bytes, ~1,301 tokens).
- **11 new zero-dependency asset recipes:** Added `export_aseprite.py` (native `.aseprite` writer/reader), `oklab_palette.py`, `autotile.py` (Dual-Grid / Blob47 + Godot 4 `.tres` / Tiled `.tsx`), `sdf_organic.py`, `normal_map.py`, `anim_rig.py` (RotSprite / CleanEdge / FK / Verlet / smear), `iso_scene.py`, `scene_ir.py` (declarative `.pdl` with `RAMP`, `patch`, directional arrows, `ui_button`), `pixel_repair.py` (`--auto-repair`, 0-Vision value view), `explore.py` (Top-K batch explorer), and `studio.py` (zero-build local browser preview studio).
- **Cross-platform security & compatibility hardening:** Removed DOM XSS sinks in `studio.py`, added Windows GBK/cp936 `configure_stdio()` across recipe CLIs, enforced `patch-grid --auto-repair` region/alpha/palette bounds, fixed `1×1`/edge Sobel normal maps and dirty-alpha Aseprite verification, and validated Python 3.10+ AST compliance with zero external dependencies beyond Pillow.
- **DSH `0.3.0`:** Bundles Skill `v1.6.0`, relaxes `engines.node` to `>=20.0.0` and `@deepseek-ai/cordis` to `>=4.1.0 <5.0.0`, and adds quoted `[DPA_PIN]` pixel pin-back prompts in `client.js`.
- See [docs/releases/v1.6.0.md](docs/releases/v1.6.0.md) ([简体中文](docs/releases/v1.6.0.zh-CN.md)) for release checksums and package status.

## 1.5.0 (2026-12-04)

- **Workflow folding on `render`:** Added inline contract flags (`--max-colors`, `--binary-alpha`, `--single-component`, `--no-isolated`, `--x-silhouette-symmetric`), expanded `advisory` (`opaque_bbox`, `x_silhouette_symmetric`, `x_color_symmetric`, `unique_visible_rgba_colors`, `semi_transparent_pixels`), and preview receipt metadata (`preview_output`, `preview_size`, `preview_background`) directly in `render` stdout JSON.
- **Scoped atomic `grid` patching (`patch-grid`):** Added `pixel_art.py patch-grid` (and `pixelart.toolkit.patch_grid`) supporting `region_edits`, `row_edits` with 4-hex row hashes (`inspect --grid --row-hashes`), color-normalized `palette_add` collision guards, in-memory boundary/alpha rollback with `sample_violations`, and folded `--render-out` / `--preview` output.
- **Structured `fix_hint` & zero-discovery `SKILL.md`:** Added structured `fix_hint` / `hint_doc` fields on `PixelArtError` / `ContractViolationError` and updated `SKILL.md` with the 1-shot `render` and `patch-grid` workflows.
- **DSH `0.2.0` & `0.2.1`:** `0.2.0` introduced the host-projected 1× Pixel Preview studio; `0.2.1` bundles Skill `v1.5.0` and adds native `pixelArt` projection tracking for `patch-grid` and `--render-out`.
- See [docs/releases/v1.5.0.md](docs/releases/v1.5.0.md) ([简体中文](docs/releases/v1.5.0.zh-CN.md)) for release checksums and package status.

## 1.4.1 (2026-11-29)

- **Scoped `draw` patching:** Added `asset_toolkit.py patch-draw` and `pixelart.toolkit.patch_draw` to edit or replace draw operations in `asset_toolkit.json` by label, index, or tag without rewriting the full spec, plus top-level Python helper re-exports on `pixel_art`.
- **Expanded `Canvas` helpers & quick-starts:** Added deterministic `set`, `fill_ellipse`, `mirror_horizontal`, `flip_vertical`, and `to_spec` methods on `Canvas` alongside copyable `SKILL.md` quick-reference snippets and a Canvas starter template.
- **Bytecode-free Skill CLIs:** `pixel_art.py` and `asset_toolkit.py` suppress `__pycache__` generation when invoked directly, and `SKILL.md` standardizes quick-start helper commands on `python -B`.
- **DSH `0.1.6`:** Packages Skill `v1.4.1` with the same `engines.dsh: "*"` compatibility across DSH `0.2.2-rc.1`–`rc.5` and `0.2.3-alpha.1` (Node `>=24.9.0`, Python `3.10+`, Pillow `>=10.4,<13`).
- See [docs/releases/v1.4.1.md](docs/releases/v1.4.1.md) ([简体中文](docs/releases/v1.4.1.zh-CN.md)) for release checksums and package status.

## 1.4.0 (2026-11-25)

- **Unified asset delivery & rebuild (`recipes/asset_toolkit.py`):** Package a single pixel asset along with its editable source (`grid` or `draw` JSON, existing PNG, state variants, named atlas, or layered assembly project), 1× native preview, enlarged nearest-neighbor preview, `REBUILD.md`, and `result.zip`, and verify pixel-identical ZIP reconstruction via `rebuild`.
- **Faster agent workflows:** Added copyable quick-start `render`, `deliver`, and `rebuild` commands directly in `SKILL.md` and clarified that `--mode grid` accepts both `kind: grid` and `kind: draw` sources, reducing unnecessary source-code lookups before drawing.
- **Built-in topology & speck feedback:** `render` now reports 8-connected component counts/sizes/bounding boxes, 4-connected isolated pixels, and advisory dark `2×2` block hints inline; `review` also warns on disconnected regions in sprites and named atlas cells.
- **Check & packaging hygiene:** Added `tools/check.py --isolated` for clean-directory verification and normalized LF line endings across 19 workflow example JSON files for byte-identical packaging.
- **DSH `0.1.5`:** Removed the old `0.2.2-rc.3` core upper bound via `engines.dsh: "*"` and wildcard peer ranges, tested across DSH `0.2.2-rc.1`–`rc.5` and `0.2.3-alpha.1` (requires Node `>=24.9.0`, Python `3.10+`, Pillow `>=10.4,<13`).

## 1.3.0 (2026-11-15)

- **Scoped PNG recoloring:** Added `recolor` to swap exact RGBA colors inside declared rectangles or PNG masks while preserving pixels and alpha outside scope; works alongside `verify` for pixel-exact diff checks.
- **Paged atlas review & tile previews:** Added `recipes/review_atlas.py` (1:1 paginated inspection for large named atlases), `recipes/tile_preview.py`, and `recipes/tile_scene.py` (seam and layout assembly previews).
- **PNG animation export & DSH source bundle:** Added `recipes/animation_export.py` to organize existing frame PNGs with optional GIF previews, introduced `integrations/dsh/`, and updated the `demos/travel-kit` showcase.
- See [docs/releases/v1.3.0.md](docs/releases/v1.3.0.md) for full details and reliability boundaries.

## 1.2.2 (2026-11-02)

- Include the optional action-icon card and scene-space/revision guides already merged in the repository. They help with direction, connected forms, surface-bounded fills, patterns and changes to related parts; user references remain the starting point.
- Add the separately packaged full-size Pixel Anchor logo kit, including light/dark and monochrome appearances with editable specifications.
- Add a reproducible SkillHub upload adapter that derives platform metadata from the complete Skill and records its source commit. The generic Skill keeps its existing frontmatter.
- Keep rendering behavior, commands, JSON v1, Python APIs, recipes, example pixels and dependency requirements unchanged. Pillow 13 remains an experimental compatibility result, outside this release's supported range.

## 1.2.1 (2026-10-31)

- Include the previously reviewed Chinese and English wording corrections in the downloadable Skill, including concrete explanations of output files, report limits and application checks.
- Include the Pixel Anchor 32px/128px icons and the Skill display metadata already present in the repository. README headers and fonts remain repository-only.
- Keep runtime behavior, commands, JSON v1, Python APIs and example pixels unchanged. The only runtime-source change from v1.2.0 is the version constant.
- Retain v1.2.0 as published. Release notes are readable online; download attachments contain the ZIP, per-file manifest, verification record and checksums.

## 1.2.0 (2026-10-30)

- Add image analysis with limits on report size and lossless static 8-bit PNG import. Preserve hidden RGB values and select named atlas cells using a checked layout.
- Add single-cell replacement, exact RGBA change checks and PNG component assembly with coverage checks and seam previews. Keep JSON v1, existing API defaults and drawing/compositing behavior unchanged.
- Ship editable Python examples for icons, button states, a 128×128 sprite and component scenes. A two-chunk bridge example aligns repeating textures across the join. Guides cover small edits, text inspection, visual review and checks in the target application.
- Allow portable output to be selected once per terminal session or overridden for one command. Improve Python environment recovery and guidance for inspecting pixels and reviewing images. Runtime dependencies remain Python and Pillow.
- Publish versioned packages with SHA-256 checksums and per-file manifests. Keep external trial failures and incomplete records documented. Passing usability checks does not establish general improvements in image quality, task time or token use.

## 1.2.0-rc.5 (local candidate)

- Independently audit all three external P1 submissions against frozen task inputs, exact RGBA, layouts and command records; retain the distinction between external logs, coordinator reproduction and visual judgment.
- Add optional `import --cell NAME` and `image_to_spec(..., cell=NAME)` to export one exact named grid/draw through a verified sidecar, embedded or in-memory atlas layout. Preserve existing full-atlas/flat import defaults.
- Clarify candidate directories, atlas replacement metadata, grid symbol remapping and future task direction/recorder instructions. Keep published task packages and earlier candidate ZIPs intact; do not promote stable from three uncontrolled follow-ups.

## 1.2.0-rc.4 (local candidate)

- Add on-demand guidance for real-font content fitting, combined UI states and consumer checks, drawing on the repository's actual browser study.
- Ship a minimal two-owner native64x32 bridge recipe with separately runnable local sources, a global six-pixel material phase and exact24-pixel flag edits. Keep the native256 repository demonstration unchanged.
- Defer native512 artwork until an actual consumer/detail/editing requirement warrants it. No new core commands or rendering semantics; keep stable/local v1.1.1 and frozen rc.2/rc.3 packages intact.

## Repository independent-chunk example (no Skill version change)

- Freeze a shared edge/style contract before four separately runnable 128px drawings; assemble a native256 scene without a finished-image input or post-assembly painting.
- Check explicit material/phase anchors alongside geometric ownership; retain coordinate seam/native/grayscale views and a precise84-pixel single-chunk edit rehearsal.
- Add isolated-source and drift/no-overwrite regression checks; keep frozen Skill contents and installed stable unchanged. Native512 remains conditional and untested.

## Repository consumer demonstration (no Skill version change)

- Load actual named PNG atlas cells and a separately OFL-licensed local font in a dependency-free browser demo; implement native mouse/keyboard controls, six states and integer scaling.
- Retain the 64px text-overflow baseline and a 96px recipe/layout correction, with actual-font bounds, screenshots and a further parameter-edit rehearsal. Do not claim general aesthetic or in-game gains.
- Rebuild the demo in portable checks; retain the frozen rc.3 Skill ZIP and stable/local v1.1.1 unchanged.

## 1.2.0-rc.3 (local candidate)

- Ship standalone editable Python recipes for named icons, six-state buttons with text reservations, the native128 courier and256 component scene. Defaults match frozen rc.2 pixels at Pillow12.3.0.
- Reuse recipe geometry in the repository generator; re-render components before scene assembly. Keep JSONv1 and all prior command/API semantics.
- Verify scoped color/state edits, standalone spec reproduction, grouped no-overwrite and fresh component assembly from the extracted Skill. No model-token, timing or general aesthetic gains are claimed.

## 1.2.0-rc.2

- Fix invisible silhouettes on light primary backgrounds; expose native views for each background and existing per-cell geometry summaries.
- Add explicit preview backgrounds and opt-in no-hard-link output; preserve no-overwrite and disclose weaker new-file visibility.
- Preserve named PNG atlas cells through lossless import; add `replace-cell` and raw-RGBA `verify` with allowed rectangles or masks.
- Add opt-in copy/sparse atlas assembly while retaining old source-over defaults.
- Add bounded file-based `assemble`, explicit component crops/overlaps/coverage and coordinate-labeled seam views.
- Include original native 128×128 and 256×256 examples, editable sources and executable exact-copy controls.
- Keep stable v1.1.1 and the existing local installation; exploratory external feedback is not the controlled release gate or proof of general aesthetic gains.

## 1.2.0-rc.1

- Add bounded `inspect` facts: geometry, alpha locations, palette frequencies, 4/8-neighbor components, symmetry and exact local grids.
- Add lossless static 8-bit PNG `import` into JSON v1 grids or row-run rectangles, preserving hidden RGBA bytes without quantization.
- Share analysis with `review`; reuse sidecar layouts and optionally embed deterministic, content-bound layout records in PNGs.
- Route small edits, text-only inspection and visual review separately; provide paired external-agent evaluation packages.
- Remains a candidate until the agreed external workflow gate passes. No general aesthetic or token-saving claim is made.

## 1.1.1

- Fix null mask outlines, contextual background selection and bounded wide-image review sheets.
- Stage output groups, reserve concurrent writers and roll back normal commit failures; preserve single-file atomic publication.
- Improve bounds/DSL/deep-JSON errors and missing-Pillow guidance; retain replace versus source-over semantics.
- Support the Pillow 10.4/11.3/12.1 compatibility matrix alongside the 12.3 baseline, and preserve POSIX virtualenv interpreter paths.
- These are reliability improvements; no new general aesthetic-quality claim is made.

## 1.1.0

- Promote the verified release candidate without changing its artwork or review behavior.
- Distribute the standalone Skill ZIP, SHA-256 sums, per-file manifest and bilingual quality report through GitHub Releases.
- Verify the downloaded candidate artifact and cross-platform CI before promotion.

## 1.1.0-rc.1

- Add optional pixel-art, UI and Minecraft art direction with a short task brief and bounded revisions.
- Add advisory `review`: contextual backgrounds, grayscale, sprite silhouettes, named atlas cells, declared contrast checks, isolated-pixel hints and visible-pixel comparisons.
- Add eight original editable studies, four paired sheets, frozen baselines and transparent author self-review records: six preferred, two unchanged, no independent blind or in-game evaluation.
- Preserve all 43 stable migration outputs, JSON v1 and existing Python/CLI behavior. Runtime dependencies remain Python and Pillow.
- Maintain skill instructions in `skill-content/`; include all new resources in reproducible, hash-manifested packages.
- Verify 33 unit tests and 37 isolated package scenarios, including malformed contexts and refusal to overwrite inputs.

## 1.0.0

- Freeze the previously verified deterministic renderer and 17-file standalone skill.
- Provide grid, integer drawing, mask/outline, atlas, preview and contract-validation workflows.
- Preserve 40 historical outputs and document three intentional legacy fixes. See the earlier optimization report for performance gains and regressions.
