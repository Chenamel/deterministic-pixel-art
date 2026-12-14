# DPA-Bench — On-Demand Guide (AI Agent Benchmark)

Load this reference **only** when the user asks how to benchmark AI models/agents, asks for a full capability/usage overview that includes testing model performance, or asks how to run `DPA-Bench`.

## 3-Step Usage (Zero API Keys, Works With Any Model)

Replace `<skill>` with the installed `deterministic-pixel-art` directory path:

1. **Create a seed-locked exam workspace** (`--seed 2026` for canonical leaderboard comparability; any integer seed to rotate themes/palettes against memorization):
```text
python -B <skill>/scripts/recipes/benchmark.py init --out-dir ./bench_run --seed 2026 --compact
```

2. **Have any AI agent solve `./bench_run/TASKS.md`** (copy-paste prompt for the user):
> Complete all 6 tasks in `./bench_run/TASKS.md` using `deterministic-pixel-art` and save outputs under `./bench_run/submissions/`. Do not edit `fixtures/` or `manifest.json`.

3. **Independently score and inspect deliverables**:
```text
python -B <skill>/scripts/recipes/benchmark.py score --dir ./bench_run --model "Model-Name" --compact
```
Outputs inside `./bench_run/`:
- `scorecard.json`: deterministic `0–100` score, Grade `S/A/B/C/F`, `integrity_passed`, `cheat_flags`, and tamper-evident `scorecard_sha256`.
- `contact-sheet.png`: 1120×680 nearest-neighbor visual proof sheet (all 6 deliverables + live directional relit preview of T6 normal map).
- `visual-rubric.md`: anonymized rubric for optional blinded human/VLM aesthetic scoring.

### Compare Multiple Models & Self-Test
```text
python -B <skill>/scripts/recipes/benchmark.py compare --scorecards ./run_a/scorecard.json ./run_b/scorecard.json --out ./leaderboard.md --compact
python -B <skill>/scripts/recipes/benchmark.py self-test --out-dir ./bench_selftest --compact
```

## 6 Tasks (100 Points) & 7 Anti-Cheat Gates

| Task | Pts | Core Requirement | Key Verification Gates |
| --- | ---: | --- | --- |
| **T1** `t1_patch` | 20 | Scoped `--patch-dsl` visor edit | Fixture SHA-256 lock, DSL replay exact match, `changed_outside == 0`, `changed_inside >= 12` |
| **T2** `t2_sprite` | 20 | 32×32 from-scratch game asset | Source-to-PNG exact match, 5–12 colors, luma range `>= 0.35`, margins `>= 1px`, zero 1px foreground strays, `bbox_fill_ratio <= 0.88` |
| **T3** `t3_autotile` | 15 | 16-tile Dual-Grid atlas (64×64) | Seed re-synthesis exact match, binary alpha, `>= 12` distinct tiles, bitmask occupancy monotonicity, seamless H/V wrap |
| **T4** `t4_anim` | 15 | 4-frame 32×32 animation + `.ase` | Source-to-sheet match, foot drift `<= 1px`, cyclic diff `2%–45%`, pixel-for-pixel `.ase` frame decode match |
| **T5** `t5_repair` | 15 | Clean corrupted 32×32 fixture | Fixture lock, zero partial alpha & zero strays, 4–10 colors, silhouette `IoU >= 0.88` |
| **T6** `t6_normal` | 15 | Tangent-space normal map for T2 | 100% alpha match with T2, `>= 98%` unit vectors (`nz > 0`), non-flat relief, convex bevel sign coherence |

Any integrity violation (`PNG_SOURCE_MISMATCH`, `FIXTURE_TAMPERED`, `OUTSIDE_SCOPE_VIOLATION`, `TRIVIAL_SOLID_BLOCK`, `BROKEN_TILE_SEAMS`, `INVALID_OR_FLAT_NORMAL_MAP`, `ASE_SHEET_MISMATCH`) sets `integrity_passed: false` and forces Grade `F`.
