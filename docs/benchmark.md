# DPA-Bench — Reproducible AI Agent Benchmark for Pixel Art

**Language**: English | [简体中文](benchmark.zh-CN.md)

DPA-Bench (`recipes/benchmark.py`, bundled inside the portable Skill as `scripts/recipes/benchmark.py`) lets anyone who installs `deterministic-pixel-art` evaluate **any** AI model or coding agent (Claude, Gemini, GPT, DeepSeek, Qwen, or local models) on 6 real-world pixel-art and game-asset deliverables.

- **Zero API keys or extra dependencies**: Runs offline with Python 3.10+ and Pillow only.
- **Impossible to fake**: Every submitted PNG and `.ase` binary is independently re-rendered or decoded from source and verified pixel-for-pixel.
- **Decoupled scoring**: `scorecard.json` measures 100% deterministic engineering correctness (`0–100`, Grade `S/A/B/C/F`), while `contact-sheet.png` and `visual-rubric.md` expose visual aesthetics side by side for human or blinded VLM inspection.

## 3-Step Quickstart

Replace `<r>` with `recipes` (in a repo checkout) or `deterministic-pixel-art/scripts/recipes` (in an installed Skill).

### 1. Initialize a seed-locked exam workspace

```bash
python -B <r>/benchmark.py init --out-dir ./bench_run --seed 2026 --compact
```

Use `--seed 2026` for canonical cross-model comparison, or pass any integer seed to rotate sprite themes, palettes, and prompts against memorization.

### 2. Have your AI agent complete `./bench_run/TASKS.md`

Give your agent one prompt:

> Complete all 6 tasks in `./bench_run/TASKS.md` using `deterministic-pixel-art` and save outputs under `./bench_run/submissions/`. Do not edit `fixtures/` or `manifest.json`.

### 3. Score, inspect, and compare models

```bash
python -B <r>/benchmark.py score --dir ./bench_run --model "MyModel-Name" --compact
```

This generates inside `./bench_run/`:
- `scorecard.json` — canonical breakdown (`0–100`, `grade`, `integrity_passed`, `cheat_flags`, `scorecard_sha256`).
- `contact-sheet.png` — 1120×680 nearest-neighbor visual proof sheet (T1 before/after, T2 4x+1x, T3 atlas, T4 strip, T5 dirty→clean, T6 normal map + live directional relit preview).
- `visual-rubric.md` — anonymized rubric for optional blinded aesthetic rating.

To rank multiple models (verifying every `scorecard_sha256` against tampering):

```bash
python -B <r>/benchmark.py compare --scorecards ./run_a/scorecard.json ./run_b/scorecard.json --out ./leaderboard.md --compact
```

To verify the benchmark engine itself (100/100 reference pass + 7 adversarial cheat probes):

```bash
python -B <r>/benchmark.py self-test --out-dir ./bench_selftest --compact
```

## Task Breakdown (100 Points)

| Task | Points | Deliverable | Deterministic Verification Gates |
| --- | ---: | --- | --- |
| **T1 — Surgical Scoped Patch** | 20 | `t1_patch/{patch.dsl,spec.json,result.png}` | Fixture SHA-256 lock; `patch.dsl` replays via `patch_grid`; `verify_edit` enforces `changed_outside == 0`, `changed_inside >= 12`, palette `<= 12`, binary alpha |
| **T2 — From-Scratch Game Asset** | 20 | `t2_sprite/{spec.json,result.png}` | Exact source-to-PNG re-render; `32x32`, binary alpha, `>= 1px` margins, `5–12` colors, luminance range `>= 0.35`, occupancy `0.18–0.72`, primary component `>= 85%`, zero 1px foreground stray dots, `bbox_fill_ratio <= 0.88` (blocks solid rectangles), directional lighting contrast |
| **T3 — Seamless Dual-Grid Autotile** | 15 | `t3_autotile/{atlas.png,metadata.json,seeds.json}` | Exact re-synthesis via `autotile.synthesize_dual_grid` (or `spec.json`); `64x64` binary alpha, tile 0 transparent, tile 15 opaque with `>= 3` colors, `>= 12` distinct tiles, Dual-Grid bitmask occupancy monotonicity, seamless H/V wrap delta `<= 0.14` |
| **T4 — 4-Frame Animation + `.ase`** | 15 | `t4_anim/{frames.json,sheet.png,anim.ase,meta.json}` | Exact source-to-sheet re-render; `128x32`, unified palette `<= 14`, foot-line `y_max` drift `<= 1px`, horizontal centroid drift `<= 2.5px`, cyclic inter-frame diff `2%–45%`, and pixel-for-pixel `.ase` frame decode match via `export_aseprite.parse_aseprite_bytes` |
| **T5 — Pixel Repair & Cleanup** | 15 | `t5_repair/{spec.json,repaired.png}` | Fixture SHA-256 lock; exact source-to-PNG match; `pixel_repair.diagnose_image` verifies `partial_alpha == 0` and `isolated_total == 0`, `4–10` colors, and core silhouette `IoU >= 0.88` |
| **T6 — Tangent-Space Normal Map** | 15 | `t6_normal/{normal.png,params.json}` | Exact `32x32` and 100% alpha-mask alignment with T2 sprite; engine re-render check when `engine == "normal_map"`; `>= 98%` unit vectors with `nz > 0`, non-flat relief (`std(nx), std(ny) >= 0.08`), and convex left/right bevel sign coherence |

## Anti-Cheat & Integrity Guarantees

Any integrity violation sets `integrity_passed: false` and forces `grade: "F"`:
1. `PNG_SOURCE_MISMATCH` / `NORMAL_SOURCE_MISMATCH`: submitted PNG does not match deterministic re-rendering from source.
2. `FIXTURE_TAMPERED`: starting fixture or `TASKS.md` modified relative to `manifest.json`.
3. `OUTSIDE_SCOPE_VIOLATION`: any pixel modified outside T1's allowed bounding box.
4. `TRIVIAL_SOLID_BLOCK` / `TRIVIAL_FLAT_TILE`: lazy solid-color rectangle or flat tile submission.
5. `BROKEN_TILE_SEAMS`: autotile opposite edges fail seamless wrap continuity.
6. `INVALID_OR_FLAT_NORMAL_MAP`: flat `(128,128,255)` or unnormalized normal map.
7. `ASE_SHEET_MISMATCH`: `.ase` binary frames do not decode pixel-for-pixel to `sheet.png`.
8. `digest_valid: false` in `compare`: `scorecard.json` edited after scoring.
