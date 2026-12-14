# DPA-Bench — 可复现 AI 像素美术 Agent 基准测试

**语言**: [English](benchmark.md) | 简体中文

DPA-Bench（`recipes/benchmark.py`，打包后位于 Skill 内的 `scripts/recipes/benchmark.py`）让任何安装 `deterministic-pixel-art` 的用户都能用同一套 6 题真实游戏美术考卷，评测**任意** AI 模型或 Coding Agent（Claude、Gemini、GPT、DeepSeek、Qwen 或本地模型）。

- **零 API Key、零额外依赖**：仅需 Python 3.10+ 与 Pillow，装了 Skill 就能直接跑。
- **无法造假**：所有提交的 PNG 与 `.ase` 二进制都会从源码独立重渲染或解码，逐像素核对哈希。
- **硬指标与美感解耦**：`scorecard.json` 只打 100% 确定性的工程交付分（`0–100`，`S/A/B/C/F`），同时输出 `contact-sheet.png` 与 `visual-rubric.md` 供人眼或盲测 VLM 直观评判美术质量。

## 三步极简用法

把 `<r>` 替换为 `recipes`（仓库内）或 `deterministic-pixel-art/scripts/recipes`（已安装的独立 Skill）。

### 1. 初始化带哈希锁的考场目录

```bash
python -B <r>/benchmark.py init --out-dir ./bench_run --seed 2026 --compact
```

跨模型横向对比统一用 `--seed 2026`；想防背题测试泛化能力，换任意整数 `--seed` 即可轮换配色、轮廓与题目。

### 2. 让你的 AI Agent 按 `./bench_run/TASKS.md` 作答

直接发给你的 Agent 一句话：

> 请使用 `deterministic-pixel-art` 完成 `./bench_run/TASKS.md` 中的全部 6 道任务，并按要求输出到 `./bench_run/submissions/`。不要修改 `fixtures/` 或 `manifest.json`。

### 3. 独立阅卷、看拼图、生成排行榜

```bash
python -B <r>/benchmark.py score --dir ./bench_run --model "MyModel-Name" --compact
```

阅卷会在 `./bench_run/` 下生成三份产物：
- `scorecard.json` — 标准化成绩单（`0–100`、`grade`、`integrity_passed`、`cheat_flags`、`scorecard_sha256`）。
- `contact-sheet.png` — 1120×680 最近邻放大对比拼图（T1 前后对比、T2 4x+1x、T3 瓦片图集、T4 四帧序列、T5 脏图→修复、T6 法线贴图 + 实时定向打光预览）。
- `visual-rubric.md` — 匿名化盲测视觉打分表。

多模型成绩汇总对比（自动校验每份 `scorecard_sha256` 防篡改）：

```bash
python -B <r>/benchmark.py compare --scorecards ./run_a/scorecard.json ./run_b/scorecard.json --out ./leaderboard.md --compact
```

一键自检裁判本身（参考解 100 分通关 + 7 组对抗作弊全抓）：

```bash
python -B <r>/benchmark.py self-test --out-dir ./bench_selftest --compact
```

## 6 道考题与评分细则（满分 100 分）

| 题目 | 满分 | 交付文件 | 机器独立复算门禁 |
| --- | ---: | --- | --- |
| **T1 精准局部改图** | 20 | `t1_patch/{patch.dsl,spec.json,result.png}` | 校验 `fixtures/` 哈希未被篡改；`patch.dsl` 经 `patch_grid` 重放复现 `result.png`；`verify_edit` 要求 `changed_outside == 0`、`changed_inside >= 12`、总色数 `<= 12`、二值 Alpha |
| **T2 零起点精灵创作** | 20 | `t2_sprite/{spec.json,result.png}` | 源码重渲染与 `result.png` 逐像素一致；`32x32`、二值 Alpha、四边留白 `>= 1px`、5–12 色、明度范围 `>= 0.35`、占比 `0.18–0.72`、主连通域 `>= 85%`、零 1px 前景孤立噪点、`bbox_fill_ratio <= 0.88`（挡纯色方块）、左上光源对比度 |
| **T3 无缝地形瓦片集** | 15 | `t3_autotile/{atlas.png,metadata.json,seeds.json}` | `seeds.json` 经 `autotile.synthesize_dual_grid`（或 `spec.json`）重渲染完全一致；`64x64` 二值 Alpha、0 号全透明、15 号全不透明且 `>= 3` 色、`>= 12` 块不重复、Dual-Grid 掩码占比单调递增、水平/垂直无缝误差 `<= 0.14` |
| **T4 四帧动画 + `.ase`** | 15 | `t4_anim/{frames.json,sheet.png,anim.ase,meta.json}` | 源码重建 `128x32` 序列图完全一致；统一色板 `<= 14`、脚底 `y_max` 漂移 `<= 1px`、水平质心漂移 `<= 2.5px`、帧间变化率 `2%–45%`；经 `export_aseprite.parse_aseprite_bytes` 解码 `.ase` 并逐帧与 `sheet.png` 逐像素比对 |
| **T5 脏图修复还原** | 15 | `t5_repair/{spec.json,repaired.png}` | 原始脏图哈希锁；源码重渲染一致；`pixel_repair.diagnose_image` 校验 `partial_alpha == 0`、`isolated_total == 0`、4–10 色，且主体轮廓 `IoU >= 0.88` |
| **T6 切线空间法线贴图** | 15 | `t6_normal/{normal.png,params.json}` | 与 T2 精灵 100% Alpha 对齐；`engine == "normal_map"` 时校验引擎重算一致；`>= 98%` 像素满足 `nz > 0` 且单位向量误差 `<= 0.08`、`std(nx), std(ny) >= 0.08`（挡纯平法线）、左右边缘凸面斜角方向一致 |

## 反作弊与防篡改清单

触发以下任意一项，`integrity_passed` 立即置 `false` 且总评级强制判 `F`：
1. `PNG_SOURCE_MISMATCH` / `NORMAL_SOURCE_MISMATCH`：提交的 PNG 与源码重渲染结果不一致。
2. `FIXTURE_TAMPERED`：修改了 `fixtures/` 初始素材或 `TASKS.md`。
3. `OUTSIDE_SCOPE_VIOLATION`：T1 越界修改了允许区域之外的任意像素。
4. `TRIVIAL_SOLID_BLOCK` / `TRIVIAL_FLAT_TILE`：提交纯色方块或无纹理纯色瓦片敷衍过关。
5. `BROKEN_TILE_SEAMS`：瓦片对边拼接不连续。
6. `INVALID_OR_FLAT_NORMAL_MAP`：提交纯平 `(128,128,255)` 或未归一化法线贴图。
7. `ASE_SHEET_MISMATCH`：`.ase` 二进制解码出的帧像素与 `sheet.png` 不一致。
8. `compare` 中 `digest_valid: false`：手工篡改了 `scorecard.json`。
