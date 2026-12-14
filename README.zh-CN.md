# Deterministic Pixel Art

[English](README.md) · [版本下载](https://github.com/Chenamel/deterministic-pixel-art/releases) · [AI 安装指南](INSTALL.md) · [DSH 插件](integrations/dsh/README.zh-CN.md) · [更新日志](CHANGELOG.md) · [MIT](LICENSE)

[![最新版本](https://img.shields.io/github/v/release/Chenamel/deterministic-pixel-art?style=flat-square&label=release)](https://github.com/Chenamel/deterministic-pixel-art/releases/latest)
[![main 分支检查](https://github.com/Chenamel/deterministic-pixel-art/actions/workflows/test.yml/badge.svg?branch=main)](https://github.com/Chenamel/deterministic-pixel-art/actions/workflows/test.yml)
[![npm DSH 插件](https://img.shields.io/npm/v/dsh-skill-deterministic-pixel-art?style=flat-square&label=DSH%20npm&color=cb3837)](https://www.npmjs.com/package/dsh-skill-deterministic-pixel-art)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white)](INSTALL.md)
[![MIT 许可证](https://img.shields.io/badge/license-MIT-green?style=flat-square)](LICENSE)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/brand/header-zh-CN-dark.png">
  <source media="(prefers-color-scheme: light)" srcset="docs/images/brand/header-zh-CN-light.png">
  <img alt="Deterministic Pixel Art — 面向 AI 的像素绘图与精确编辑" src="docs/images/brand/header-zh-CN-light.png" width="1152">
</picture>

**让 AI 稳定画出硬边像素图、图标与 UI，并且只改你让改的那一块。**

支持生成游戏道具、角色精灵、物品栏 UI、自动瓦片、法线贴图、骨骼动画与 `.aseprite` 工程文件，同步交付可编辑源文件、原尺寸 PNG 与最近邻放大预览。仅依赖 Python 3.10+ 标准库与 Pillow，无其他运行时依赖。

| 核心引擎速度 | Agent 冷启动成本 | CLI 输出体积 | 确定性验证 |
| :--- | :--- | :--- | :--- |
| **提速 6×–19×** | **`SKILL.md` 省 65%** | **`--compact` 省 50%–71%** | **502 项单测 · 43 基线** |
| `analyze_advisory` 19.4×、`inspect_image` 19.1× | `~3,734 → ~1,301` tokens | `RLE-Grid` 压缩 2.4×–6.1×、`.pdl` IR 19.2× | 二值 Alpha，范围外零像素偏移 |

## 实机效果

<table>
  <tr>
    <td width="50%" valign="top">
      <img alt="原创旅行用品：六件32px物品组合成192x160完整物品栏" src="demos/travel-kit/assets/overview.png" width="100%">
      <br>
      <sub><b>成套图集与物品栏 UI</b> — 六件 32×32 原创道具组合成 192×160 界面，附带可编辑源文件（<a href="demos/travel-kit/README.md">示例说明</a> · <a href="demos/travel-kit/assets/ui.png">1× 原图</a> · <a href="demos/travel-kit/assets/after.json">JSON 源文件</a>）。</sub>
    </td>
    <td width="50%" valign="top">
      <img alt="旅行用品图集修改前后，只替换提灯玻璃配色，并显示准确变更像素蒙版" src="demos/travel-kit/assets/scoped-edit.png" width="100%">
      <br>
      <sub><b>零偏移局部修改</b> — 仅改动提灯玻璃内的 <b>106 个像素</b>，外框、图集坐标与另外五件道具字节级不变（<a href="demos/travel-kit/README.md#replace-one-named-item">单格替换步骤</a> · <a href="docs/usage.zh-CN.md#修改网格的一种颜色">小网格换色</a>）。</sub>
    </td>
  </tr>
</table>

![v1.6.0 游戏资产配方实机输出：2:1 等距场景、Blob-47 自动瓦片、定点 SDF 有机物精灵、切线空间法线贴图与 OKLCH 色阶、RotSprite 骨骼动画帧](docs/images/v16-recipes-showcase.png)

<sub>以上均由 `recipes/` 零外部依赖脚本直接渲染：2:1 等距场景（`iso_scene.py`）、Blob-47 自动瓦片（`autotile.py`）、定点 SDF 精灵（`sdf_organic.py`）、EDT+Sobel 法线贴图与 Bayer 重打光（`normal_map.py` + `oklab_palette.py`），以及 RotSprite 骨骼拖影动画（`anim_rig.py`）。</sub>

## 快速安装

| 安装渠道 | 适用场景 | 安装方式 |
| :--- | :--- | :--- |
| **通用 AI 编程助手** | Codex、Claude Code、Antigravity、Cursor | 复制下方提示词发送给 AI，或按 [INSTALL.md](INSTALL.md) 配置 `.venv` / `npx skills` |
| **DSH 插件（`0.3.2`）** | DeepSeek Harness，带实时 `Pixel Preview` 与 `[DPA_PIN]` | 通过 npm（`dsh-skill-deterministic-pixel-art@0.3.2`）或 Release 包安装（[DSH 指南](integrations/dsh/README.zh-CN.md)） |
| **SkillHub（`1.6.2`）** | SkillHub 桌面端 / CLI 用户 | 安装 `deterministic-pixel-art`（已绑定 GitHub Release SHA-256 校验） |
| **独立 ZIP / CLI** | 本地脚本、CI 或离线环境 | 从 [最新 Release](https://github.com/Chenamel/deterministic-pixel-art/releases/latest) 下载 `deterministic-pixel-art-v1.6.2.zip` |

**直接把下面这段话发给支持终端与文件读写的 AI 助手：**

> 请读取 <https://github.com/Chenamel/deterministic-pixel-art/blob/main/INSTALL.md>，从最新稳定版安装 deterministic-pixel-art。先确认它支持我要做的任务，再生成一张示例 PNG 确认安装正常。

装好后直接用自然语言提需求即可：
- “帮我画一个 32×32 的黄铜指南针图标，透明背景，适配 `#172033` 深色背景，保留可编辑源文件。”
- “生成一套 16×16 的草地 Blob-47 自动瓦片图集，并导出 Godot `.tres` 配置。”
- “只把这张 PNG 里提灯玻璃改成琥珀色，外框和其余区域保持原样。”

<details>
<summary><b>通过命令行本地使用（Python 3.10+ 与 Pillow）</b></summary>

需要 Python 3.10+ 和 Pillow `>=10.4,<13`（`requirements.txt` 固定 Pillow 12.3.0 便于稳定复现）。

```sh
git clone https://github.com/Chenamel/deterministic-pixel-art.git
cd deterministic-pixel-art
python -m venv .venv
```

PowerShell 激活：`.\.venv\Scripts\Activate.ps1`；macOS/Linux 激活：`source .venv/bin/activate`，安装依赖后试跑 16×16 宝石：

```sh
python -m pip install -r requirements.txt
python -B src/pixel_art.py render --spec examples/gem-16.json --out output/gem.png --preview output/gem-preview.png --compact
```

运行后会在 `output/` 下生成 **16×16 原尺寸 PNG** 和 **128×128 最近邻放大预览图**。覆盖已有文件需要显式加上 `--force`。

</details>

## 核心工作流与 Agent 适配

- **原生整数网格与可编辑源文件**：每张 PNG 同步保留 JSON v1 规格（`grid` / `draw` / `atlas` / `RLE-Grid`），最近邻整数倍放大，无 AI 涂抹发糊。
- **范围外零偏移的局部修改**：`patch-grid`、`patch-draw` 与 `png-native` 原子校验编辑边界；跨 Shell 免转义 `--patch-dsl`（`pal:SYM=HEX` / `px:x,y=SYM` / `rect:x,y,w,h=SYM` / `sub:x,y=r0/r1` / `swap:OLD=NEW`）规避 Windows PowerShell 引号破坏。
- **自愈 CLI 与自动质检**：错误载荷自带单行 `copy_fix` 修复建议；`--compact` 缩减 50%–71% 输出体积；OKLab 明度回归守卫会在交付前拦住发灰、缺对比度的问题。

| 你的需求 | 从这里开始 |
| :--- | :--- |
| 单件 / 多态 / 图集一站交付与打包 | `recipes/asset_toolkit.py`、[工具包说明](skill/deterministic-pixel-art/references/toolkit.md) |
| 成套物品与多状态 UI 组件 | [旅行用品示例](demos/travel-kit/README.md)、[UI 指南](skill/deterministic-pixel-art/references/ui.md)、[浏览器 UI 演示](demos/pixel-ui/README.md) |
| 对称图标与非对称精灵 | [对称宝石](examples/gem-16.json)、[32×32 飞船](examples/asymmetric-ship-32.json)、[像素画造型指南](skill/deterministic-pixel-art/references/pixel-art.md) |
| 修改已有 PNG 或图集中的某一格 | [导入、单格替换与核验](docs/usage.zh-CN.md#修改命名图集的单格)、[更多命令示例](docs/usage.zh-CN.md) |
| 大场景分块合作绘制 | [分块接缝约定](skill/deterministic-pixel-art/references/chunking.md)、[四块拼接场景](demos/chunk-scene/README.md) |
| 自定义 Python 生成与 Minecraft 风格界面 | [JSON v1 与 Python API](skill/deterministic-pixel-art/references/formats.md)、[Minecraft 专项指南](skill/deterministic-pixel-art/references/minecraft.md) |

## 游戏资产配方管线

全部 11 个进阶配方的一行命令索引见 [advanced-recipes.md](skill/deterministic-pixel-art/references/advanced-recipes.md)。

| 模块 | 能力说明 |
| :--- | :--- |
| `recipes/scene_ir.py` | 声明式九锚点 `.pdl` / JSON 场景 IR，编译输出 `grid` / `draw` / `atlas` / `state-set` |
| `recipes/pixel_repair.py` | 像素 QA 诊断、显式自动修复（去拐角、去孤点、二值 Alpha、对称修复）与三列 `DIFF(!)` |
| `recipes/explore.py` | 单轮参数网格搜索（≤32 变体），自动打分输出 Top-K `1× + 6×` 候选对比表 |
| `recipes/autotile.py` | Dual-Grid（`5 → 16`）与 Blob-47（`13 → 47`）地形自动瓦片，导出 Godot `.tres` 与 Tiled `.tsx` |
| `recipes/sdf_organic.py` | 定点 2D SDF + `smin` CSG 有机物精灵，支持 Bayer 抖动并输出 PNG + JSON v1 `grid` |
| `recipes/normal_map.py` | 双通道 EDT + Sobel 切线空间法线贴图（支持 `--flip-y` DirectX）与锁色盘 Bayer 重打光 |
| `recipes/anim_rig.py` | 程序化骨骼动画、无糊边旋转（`rotsprite` / `clean_edge`）与拖影帧生成 |
| `recipes/iso_scene.py` | 严格 2:1 像素等距图元与高度图场景构建，输出 PNG + `grid` + 3× 预览 |
| `recipes/oklab_palette.py` | OKLCH 色相偏移色阶生成、无损换色带与前景保护量化 |
| `recipes/export_aseprite.py` | 纯 Python `.aseprite` 二进制导出（图层、Cel、色盘、标签）与往返校验 |
| `recipes/studio.py` | 零构建本地预览工作台（`[DPA_PIN]` 标记反馈）与单文件离线 HTML 预览导出 |

## 适用范围与验证边界

- **专攻硬边像素画**：精确局部编辑仅支持静态、单帧、通道位深不超过 8 位的 PNG；建议随时保留生成的 JSON 源文件或初始原图以便二次修改。
- **自动检查帮你防错，但别跳过缩回 1× 看图**：内置质检能自动拦截越界改动、断块、孤点与明度塌陷，但轮廓识别度和风格观感仍需在原尺寸和真实背景上亲眼确认。
- **详细评测边界与支持环境**：完整基准、Python/Pillow 兼容矩阵与外部模型实测说明见 [验证结果与使用限制](docs/verification.zh-CN.md)。

## AI Agent 基准测试（`DPA-Bench`）

只要安装本 Skill，即可零 API Key、零额外依赖地评测任意 AI 模型或 Coding Agent（Claude、Gemini、GPT、DeepSeek、Qwen 或本地模型）在 6 项真实游戏美术交付物上的表现，全链路源码重渲染验真并内置 7 项反作弊门禁（满分 `100` 分，`S/A/B/C/F` 评级）：

**第一步：生成带随机种子的考题工作区**（若使用已安装的 Skill，将 `recipes/benchmark.py` 替换为 `<skill>/scripts/recipes/benchmark.py`）：

```sh
python -B recipes/benchmark.py init --out-dir ./bench_run --seed 2026 --compact
```

**第二步：把下面这句话直接发给被测 AI Agent：**

> 请使用 `deterministic-pixel-art` 完成 `./bench_run/TASKS.md` 中的全部 6 项像素画交付物，并将所有产出保存到 `./bench_run/submissions/` 下，不要修改 `fixtures/` 或 `manifest.json`。

**第三步：自动阅卷、盲审与多模型横向排行：**

```sh
# 阅卷 -> 生成防篡改 scorecard.json、1120x680 实机拼图 contact-sheet.png 与盲审表 visual-rubric.md
python -B recipes/benchmark.py score --dir ./bench_run --model "MyModel" --compact

# 对比多个模型的成绩单，输出统一 Markdown/JSON 排行榜
python -B recipes/benchmark.py compare --scorecards ./bench_a/scorecard.json ./bench_b/scorecard.json --out ./leaderboard.md --compact

# 一键自检评测器本身（跑通金标参考答案 + 7 项对抗作弊拦截测试）
python -B recipes/benchmark.py self-test --out-dir ./bench_selftest --compact
```

如果你在对话里直接问 AI “这个 Skill 怎么用”或“基准测试怎么跑”，Skill 会按需动态读取 [references/benchmark.md](skill/deterministic-pixel-art/references/benchmark.md) 并给出准确命令，平时画图零额外上下文开销。完整考题权重与反作弊明细见 [DPA-Bench 使用指南](docs/benchmark.zh-CN.md)。

<details>
<summary><b>源码结构与开发检查</b></summary>

```sh
python -m pip install -r requirements-dev.txt
python -B tools/check.py
```

运行时源码位于 `src/`，配方位于 `recipes/`，Skill 文稿源文件位于 `skill-content/`，运行 `tools/package_skill.py` 会重新生成 `skill/` 目录下的独立 Skill 包。详情见 [贡献指南](CONTRIBUTING.md)、[源码与 Skill 路径映射](CONTRIBUTING.md#source-and-generated-skill) 与 [测试样本来源](docs/PROVENANCE.md)。

</details>

## 问题反馈、贡献与开源协议

遇到报错、安装问题或改进建议，欢迎直接 [提 Issue](https://github.com/Chenamel/deterministic-pixel-art/issues)（附上命令、错误信息、Python/Pillow 版本和最小复现输入），或到 [Discussion #30](https://github.com/Chenamel/deterministic-pixel-art/discussions/30) 交流。

项目代码、原创演示素材与独立 Skill 包均采用 [MIT](LICENSE) 协议；展示图用到的 Silkscreen Regular 与 Fusion Pixel Font 遵循 [SIL OFL 1.1](demos/pixel-ui/fonts/OFL.txt)（另见 [字体声明](assets/brand/font-notices/README.md)），不随 Skill ZIP 分发；Pillow 与开发依赖 PyYAML/Ruff 需通过 pip 另行安装。
