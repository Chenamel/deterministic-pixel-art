<!-- mcp-name: io.github.Chenamel/deterministic-pixel-art -->
<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/brand/header-zh-CN-dark.png">
  <source media="(prefers-color-scheme: light)" srcset="docs/images/brand/header-zh-CN-light.png">
  <img alt="Deterministic Pixel Art — 面向 AI 的像素绘图与精确编辑" src="docs/images/brand/header-zh-CN-light.png" width="540">
</picture>

<br>

**装进 Claude Code、Cursor 或 Codex，用对话让 AI 帮你画像素图、改细节，并直接导出 `.aseprite` 与 Godot `.tres`。**
<br>
<sub>没有独立绘图软件界面，也不需要本机安装 Aseprite —— 你只管在对话框提需求，AI 会自动调用 MCP / Skill 工具把 PNG、可编辑的 <code>.aseprite</code> 工程和引擎配置写进你的项目目录。</sub>

<br><br>

[![最新版本](https://img.shields.io/github/v/release/Chenamel/deterministic-pixel-art?style=flat-square&label=release&labelColor=151C2C&color=38BDF8)](https://github.com/Chenamel/deterministic-pixel-art/releases/latest)
[![CI](https://img.shields.io/github/actions/workflow/status/Chenamel/deterministic-pixel-art/test.yml?branch=main&style=flat-square&label=CI&labelColor=151C2C&color=22C55E)](https://github.com/Chenamel/deterministic-pixel-art/actions/workflows/test.yml)
[![PyPI](https://img.shields.io/pypi/v/deterministic-pixel-art?style=flat-square&label=PyPI&labelColor=151C2C&color=F59E0B)](https://pypi.org/project/deterministic-pixel-art/)
[![DSH npm](https://img.shields.io/npm/v/dsh-skill-deterministic-pixel-art?style=flat-square&label=DSH&labelColor=151C2C&color=38BDF8)](https://www.npmjs.com/package/dsh-skill-deterministic-pixel-art)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-38BDF8?style=flat-square&labelColor=151C2C)](INSTALL.md)
[![MIT](https://img.shields.io/badge/license-MIT-22C55E?style=flat-square&labelColor=151C2C)](LICENSE)

<br>

[English](README.md) &nbsp;·&nbsp; [快速开始](#快速开始) &nbsp;·&nbsp; [实机画廊](#实机画廊) &nbsp;·&nbsp; [配方管线](#游戏资产配方管线) &nbsp;·&nbsp; [AI 安装指南](INSTALL.md) &nbsp;·&nbsp; [版本下载](https://github.com/Chenamel/deterministic-pixel-art/releases) &nbsp;·&nbsp; [更新日志](CHANGELOG.md)

<br>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/dpa-demo-zh-dark.gif">
  <source media="(prefers-color-scheme: light)" srcset="docs/images/dpa-demo-zh-light.gif">
  <img alt="15 秒实机演示：通过对话让 AI 在六件道具图集中仅把提灯玻璃换色为琥珀色，其余道具保持原样" src="docs/images/dpa-demo-zh-light.gif" width="900">
</picture>

<br>
<sub><b>全程由 AI 助手代劳</b> — 对话里说一句把提灯玻璃换成琥珀色，AI 自动调用工具只改这一处，其余五件道具与排版原封不动。</sub>

</div>

## 快速开始

### 一行命令接入 MCP Server（Claude Code / Cursor / Codex / Windsurf）

无需手动 clone、无需付费 Aseprite，通过 `uvx` 直接把 4 个带内联 PNG / 局部 diff 视觉回传的轻量工具（`render_pixel_art`、`patch_pixel_art`、`export_aseprite`、`inspect_pixel_art`）挂载给你的 AI 助手：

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

<sub><b>能力范围：</b>MCP 覆盖 4 个高频核心工具（渲染、JSON 局部补丁、`.aseprite` 导出、图像检查）；Godot `.tres` 自动瓦片、纯 PNG 局部改色及其他 10 套游戏资产配方需安装下方 Claude Code 插件或 Skill / CLI。</sub>

### Claude Code 插件安装

```sh
/plugin marketplace add Chenamel/deterministic-pixel-art
/plugin install deterministic-pixel-art@deterministic-pixel-art
```

> [!TIP]
> **怎么使用** — 本工具没有独立绘图软件界面，装好后直接和 AI 对话即可：
> - *(MCP / Skill)* “帮我画一个 32×32 的黄铜提灯图标，透明背景，同时导出 PNG 和可分图层编辑的 `.aseprite` 文件。”
> - *(MCP / Skill)* “在刚才生成的图集 spec 里，只把提灯玻璃改成琥珀色，其余五件道具保持原样。”
> - *(Skill / CLI — Claude Code 插件已内置)* “生成一套 16×16 的草地 Blob-47 自动瓦片，把 Godot `.tres` 导出到 `assets/tiles/`。”
>
> AI 会在后台自动调用对应的 MCP 工具（`render_pixel_art`、`patch_pixel_art`、`export_aseprite`）或 Skill 配方脚本并把成品写进本地目录。拿到文件后，`.png` / `.tres` 可直接拖进游戏引擎，导出的 `.aseprite` 也可随时用 Aseprite 打开继续手绘精修。

<details>
<summary><b>全部安装渠道（通用 AI Skill 提示词、DSH 插件、SkillHub、本地 CLI / ZIP）</b></summary>

| 安装渠道 | 适用场景 | 安装方式 |
| :--- | :--- | :--- |
| **MCP Server（`uvx`）** | Claude Code、Cursor、Codex、Windsurf | 复制上方 JSON 配置即用（仅 4 个高频工具，默认启用精简 JSON 与内联 PNG/diff 预览回传） |
| **通用 AI 编程助手（Skill）** | Codex、Claude Code、Antigravity、Cursor | 复制下方提示词发送给 AI，或按 [INSTALL.md](INSTALL.md) 配置 `.venv` / `npx skills` |
| **DSH 插件（`0.3.3`）** | DeepSeek Harness，带实时 `Pixel Preview` 与 `[DPA_PIN]` | 通过 npm（`dsh-skill-deterministic-pixel-art@0.3.3`）或 Release 包安装（[DSH 指南](integrations/dsh/README.zh-CN.md)） |
| **SkillHub（`1.6.3`）** | SkillHub 桌面端 / CLI 用户 | 安装 `deterministic-pixel-art`（已绑定 GitHub Release SHA-256 校验） |
| **独立 ZIP / CLI** | 本地脚本、CI 或离线环境 | 从 [最新 Release](https://github.com/Chenamel/deterministic-pixel-art/releases/latest) 下载 `deterministic-pixel-art-v1.7.1.zip` |

**直接把下面这段话发给支持终端与文件读写的 AI 助手：**

> 请读取 <https://github.com/Chenamel/deterministic-pixel-art/blob/main/INSTALL.md>，从最新稳定版安装 deterministic-pixel-art。先确认它支持我要做的任务，再生成一张示例 PNG 确认安装正常。

**本地命令行运行（用于脚本 / CI，Python 3.10+ 与 Pillow `>=10.4,<13`）：**

```sh
git clone https://github.com/Chenamel/deterministic-pixel-art.git
cd deterministic-pixel-art
python -m venv .venv
python -m pip install -r requirements.txt
python -B src/pixel_art.py render --spec examples/gem-16.json --out output/gem.png --preview output/gem-preview.png --compact
```

</details>

## 实机画廊

<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/v16-recipes-showcase.png">
  <source media="(prefers-color-scheme: light)" srcset="docs/images/v16-recipes-showcase-light.png">
  <img alt="v1.6.0 游戏资产配方实机输出：2:1 等距场景、Blob-47 自动瓦片、定点 SDF 有机物精灵、切线空间法线贴图与 OKLCH 色阶、RotSprite 骨骼动画帧" src="docs/images/v16-recipes-showcase-light.png" width="900">
</picture>

<sub><b>AI 可按需调用的游戏素材管线</b> — 2:1 等距场景（<code>iso_scene.py</code>）、Blob-47 地形自动瓦片 + Godot <code>.tres</code>（<code>autotile.py</code>）、有机 SDF 精灵（<code>sdf_organic.py</code>）、法线贴图与重打光（<code>normal_map.py</code> + <code>oklab_palette.py</code>），以及 RotSprite 骨骼动画（<code>anim_rig.py</code>）。</sub>

<br><br>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="demos/travel-kit/assets/overview.png">
  <source media="(prefers-color-scheme: light)" srcset="docs/images/travel-kit-overview-light.png">
  <img alt="原创旅行用品：六件32px物品组合成192x160完整物品栏" src="docs/images/travel-kit-overview-light.png" width="900">
</picture>

<sub><b>成套道具与物品栏 UI</b> — 六件 32×32 道具拼出 192×160 界面，AI 同步保留 JSON 源文件，后续随时可按单件继续修改（<a href="demos/travel-kit/README.md">示例说明</a> · <a href="demos/travel-kit/assets/ui.png">1× 原图</a> · <a href="demos/travel-kit/assets/after.json">JSON 源文件</a>）。</sub>

</div>

## 你能得到什么

| 本地渲染提速 | 省 Agent 上下文 | 输出更省 Token | 长期回归保障 |
| :--- | :--- | :--- | :--- |
| **提速 6×–19×** | **`SKILL.md` 省 65%** | **`--compact` 省 50%–71%** | **502 项单测 · 43 基线** |
| `analyze_advisory` 19.4×、`inspect_image` 19.1× | `~3,734 → ~1,301` tokens | `RLE-Grid` 压缩 2.4×–6.1×、`.pdl` IR 19.2× | 干净硬边与稳定导出 |

- **AI 直接写出可编辑的工程文件，不只是死 PNG**：AI 在输出 1× PNG 的同时保留 JSON 源文件，需要时调用 `export_aseprite` 即可在未安装 Aseprite 的环境下生成真 `.aseprite` 文件（含图层、帧、调色板与标签）。
- **对话式反复修改不返工**：让 AI 换配色、改单个道具或微调界面局部时，不用担心整张图集跟着变形；跨平台 `--patch-dsl` 语法让 AI 在 Windows PowerShell 下也能稳定执行命令。
- **专为 AI 工具调用循环优化**：报错自带单行 `copy_fix` 提示便于 AI 自动纠错；`--compact` 缩减 50%–71% 返回体积；交付前自动检查发灰和对比度不足。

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

<details>
<summary><b>工作流索引、示例与验证边界</b></summary>

| 你的需求 | 从这里开始 |
| :--- | :--- |
| 单件 / 多态 / 图集一站交付与打包 | `recipes/asset_toolkit.py`、[工具包说明](skill/deterministic-pixel-art/references/toolkit.md) |
| 成套物品与多状态 UI 组件 | [旅行用品示例](demos/travel-kit/README.md)、[UI 指南](skill/deterministic-pixel-art/references/ui.md)、[浏览器 UI 演示](demos/pixel-ui/README.md) |
| 对称图标与非对称精灵 | [对称宝石](examples/gem-16.json)、[32×32 飞船](examples/asymmetric-ship-32.json)、[像素画造型指南](skill/deterministic-pixel-art/references/pixel-art.md) |
| 修改已有 PNG 或图集中的某一格 | [导入、单格替换与核验](docs/usage.zh-CN.md#修改命名图集的单格)、[更多命令示例](docs/usage.zh-CN.md) |
| 大场景分块合作绘制 | [分块接缝约定](skill/deterministic-pixel-art/references/chunking.md)、[四块拼接场景](demos/chunk-scene/README.md) |
| 自定义 Python 生成与 Minecraft 风格界面 | [JSON v1 与 Python API](skill/deterministic-pixel-art/references/formats.md)、[Minecraft 专项指南](skill/deterministic-pixel-art/references/minecraft.md) |

- **专攻硬边像素画**：直接编辑 PNG 仅支持静态、单帧、通道位深不超过 8 位的 PNG；建议保留生成的 JSON 源文件或初始原图以便 AI 后续二次修改。
- **自动检查帮你防错，但别跳过缩回 1× 看图**：内置质检能自动拦截越界改动、断块、孤点与明度塌陷，但轮廓识别度和风格观感仍需在原尺寸和真实背景上亲眼确认。
- **详细评测边界与支持环境**：完整基准、Python/Pillow 兼容矩阵与外部模型实测说明见 [验证结果与使用限制](docs/verification.zh-CN.md)。

```sh
python -m pip install -r requirements-dev.txt
python -B tools/check.py
```

运行时源码位于 `src/`，配方位于 `recipes/`，Skill 文稿源文件位于 `skill-content/`。详情见 [贡献指南](CONTRIBUTING.md)、[源码与 Skill 路径映射](CONTRIBUTING.md#source-and-generated-skill) 与 [测试样本来源](docs/PROVENANCE.md)。

</details>

## 问题反馈、贡献与开源协议

遇到报错、安装问题或改进建议，欢迎直接 [提 Issue](https://github.com/Chenamel/deterministic-pixel-art/issues)（附上命令、错误信息、Python/Pillow 版本和最小复现输入），或到 [Discussion #30](https://github.com/Chenamel/deterministic-pixel-art/discussions/30) 交流。

项目代码、原创演示素材与独立 Skill 包均采用 [MIT](LICENSE) 协议；展示图用到的 Silkscreen Regular 与 Fusion Pixel Font 遵循 [SIL OFL 1.1](demos/pixel-ui/fonts/OFL.txt)（另见 [字体声明](assets/brand/font-notices/README.md)），不随 Skill ZIP 分发；Pillow 与开发依赖 PyYAML/Ruff 需通过 pip 另行安装。
