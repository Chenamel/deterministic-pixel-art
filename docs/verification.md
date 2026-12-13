# Verification and limits

[中文](verification.zh-CN.md) · [README](../README.md)

## Engineering evidence (`v1.6.0`)

The `v1.6.0` release (and `DSH 0.3.0` / `SkillHub 1.6.0`) passed the following deterministic verification gates:

| Check | Result | Scope |
| --- | --- | --- |
| Source unit test suite | **500 passed**, 0 failed (2 platform-conditional skipped) | Core engine, CLI, `RLE-Grid`, `--patch-dsl`, `--compact`, all 11 new recipes, security/encoding edge cases |
| Isolated Skill package tests | **110 / 110 passed** | Standalone Skill ZIP unpacked in clean workspace without repo `PYTHONPATH` (`125` packaged files) |
| Deterministic image baselines | **43 / 43 verified** | 40 byte-identical RGBA, 3 intentional updates; reproducible packaging manifest SHA-256 verified |
| DSH plugin suite (`tools/check_dsh.py`) | **9 / 9 passed** | Archive layout, host compatibility (`0.2.2-rc.1`–`rc.5`, `0.2.3-alpha.1`), `pixelArt` projection, `[DPA_PIN]` |
| Weak-model floor suite (`Weak-Floor-6`) | **6 / 6 passed** (`600/600`) | Shell-safe `--patch-dsl`, self-healing `copy_fix`, OKLab value-regression QA, compact output |
| Adversarial & static checks | **10 / 10 passed**, Ruff **0 warnings** | DOM XSS escaping in `studio.py`, Windows GBK stdio, 1×1 normal map, dirty-alpha `.aseprite`, Windows 8.3 short paths, Python 3.10+ AST syntax |
| GitHub Actions `main` CI | **26 / 26 jobs passed** | Ubuntu & Windows across Python `3.10`–`3.14` and Pillow `10.4`, `11.3`, `12.1`, `12.3` |

See the [v1.6.0 release notes](releases/v1.6.0.md) and live [GitHub Actions runs](https://github.com/Chenamel/deterministic-pixel-art/actions). PNG compatibility checks decoded RGBA pixel equality rather than PNG compression byte identity. The fixed reproduction baseline is Pillow `12.3.0`; other supported Pillow versions (`>=10.4,<13`) may differ slightly in polygon rasterization.

## Measured performance & token efficiency (`v1.6.0` vs `v1.5.0`)

- **Core engine micro-benchmarks (pure Python/Pillow, excluding process startup):** `analyze_advisory` **19.4×** (`45.43ms → 2.34ms`), `compile_state_set` **18.0×–19.3×**, `inspect_image` **19.1×**, `verify_edit` **8.4×–13.9×**, `validate` **6.3×**.
- **End-to-end `tools/evaluate.py` benchmarks:** `panel_128x48` **8.82×**, `block_front_16x16` **2.96×**, `mode_atlas_80x16` **1.20×**.
- **Context & payload token reduction (measured byte/token counts):**
  - `SKILL.md` cold start: `14,939 B (~3,734 tok)` → `5,204 B (~1,301 tok)` (**-65.2%**).
  - `--compact` CLI stdout: `render` **-49.7%**, `patch-grid --text-view` **-62.5%**, `inspect` **-70.7%**, `explore.py` **-54.8%**.
  - Representation density: `RLE-Grid` **2.4×–6.14×** lossless compression on `32×32`–`128×128` grids; declarative `.pdl` IR **19.24×** on a `64×64` dual-state asset.

## External trials & historical records

Historical external agent trials (from `v1.2.0`) covered icons, sprites, material variants, generic UI, text placement, environment recovery, Minecraft-style panels, and `256×256` chunk composition. Different agents and environments ran different tasks, so those records are not a controlled model ranking.

Known limitations from those earlier records remain documented verbatim: LT04's initial submission had reversed horizontal orientation and missing early revisions (later repaired by the maintainer, not model self-correction); LT08's final pixels and observed workflow were verified, but its earliest claimed failure revisions were not fully preserved. See [LT04 record](lt04-results-20261029.zh-CN.md), [LT08 record](lt08-results-20261030.zh-CN.md), and the [v1.2.0 preparation record](releases/v1.2.0-preparation.zh-CN.md).

## Explicit limits (what is NOT claimed)

- **No live multi-LLM human-blind visual A/B on `v1.6.0` yet:** All deterministic, benchmark, token, compatibility, and `Weak-Floor-6` checks are verified, and all 43 baselines show zero unintended regression, but live multi-LLM visual A/B comparisons between `v1.6.0` and `v1.5.0` have not been run.
- **End-to-end wall-clock latency:** Engine speedups and shorter prompts/outputs reduce local compute and context overhead, while total task duration in agent workflows remains dominated by remote LLM inference latency and round-trip count.
- **Automated checks do not replace 1× visual review:** Pixel geometry, palette, alpha, component, and OKLab value-regression checks catch technical defects, but silhouette readability, artistic quality, and semantic state clarity still require inspecting the native `1×` PNG on its real target background.
- **Scope boundaries:** Exact `recolor` and `verify` require static, single-frame PNGs up to 8-bit channel depth. Direct `512×512` freehand pixel authoring, in-game Minecraft runtime integration, arbitrary third-party fonts, and multi-agent chunk coordination remain unverified or out of scope.

Historical study archives remain available: [initial optimization (Chinese)](optimization-report.zh-CN.md), [authored visual study](quality-report.md), [workflow report](workflow-report.md), and [usability costs](usability-20261029.md).
