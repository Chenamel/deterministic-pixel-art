---
name: deterministic-pixel-art
description: Bilingual installer for Deterministic Pixel Art v1.6.3 (clean rollback of v1.6.2; verified online install with retries or offline local ZIP mode). Installs the deterministic pixel sprite, tile, UI, and lossless PNG editing Skill with SHA-256 verification.
slug: deterministic-pixel-art
version: 1.6.3
displayName: Deterministic Pixel Art
summary: Install Deterministic Pixel Art v1.6.3 (do not use deprecated v1.6.2; supports retryable online download and verified offline --archive ZIP install) for sprites, UI, scenes, and scoped PNG/grid/draw edits.
license: MIT
homepage: https://github.com/Chenamel/deterministic-pixel-art
tags: [pixel-art, image-editing, python, deterministic, sprites]
---

# Deterministic Pixel Art 安装指南 / Installer (`v1.6.3`)

> **版本回滚公告 / Rollback Notice：** 请勿使用 `v1.6.2`（及 DSH `0.3.2` / SkillHub `1.6.2`）。`v1.6.3` 已回滚 `v1.6.2` 引入的实验性基准模块，恢复纯净稳定版，请直接安装或升级至 `v1.6.3`。

本 SkillHub 入口只包含纯文本安装说明（`SKILL.md`）与校验安装脚本（[install.py](install.py)），用于在安全校验后部署完整的 **Deterministic Pixel Art v1.6.3**（含渲染与局部编辑 CLI、标准工作流配方和示例素材，[GitHub Release v1.6.3](https://github.com/Chenamel/deterministic-pixel-art/releases/tag/v1.6.3)）。

This SkillHub package is a text-only verified installer containing this guide and [install.py](install.py). It verifies and deploys the full `v1.6.3` Skill archive (`SHA-256: d35a24b4522b84325ab9f746888abef157158b0b2c0f78ce33c6126b0d2973ec`).

---

## 适用场景与核心能力 / When to use

适合在以下日常开发与素材制作任务中调用本 Skill：

- **确定性像素图创作**：生成 16×16 / 32×32 游戏图标、道具、角色、`grid` / `draw` 矢量绘图、UI 面板、多状态按钮、瓦片场景与精灵图集（严格硬边像素，无抗锯齿混色）。
- **无损局部修改（不破坏已有画面）**：
  - `pixel_art.py replace-cell` / `recolor`：按坐标网格或限定区域精确替换已有静态 PNG 颜色与局部单元格，周边像素与 Alpha 透明通道保持字节级不变；
  - `asset_toolkit.py patch-draw`：按标签、索引或 tag 局部修改 `asset_toolkit.json` 的绘制指令，无需重写整份定义。
- **一键打包交付与防呆自检**：用 `asset_toolkit.py deliver` 与 `rebuild` 输出包含源文件、1× 原图、放大预览与 `REBUILD.md` 的交付压缩包，并自动检查 8-连通断块、4-邻域孤立像素点及零 `__pycache__` 污染。

Best suited for game icons, character sprites, UI panels, tile scenes, non-destructive scoped PNG color/cell edits, `patch-draw` instruction updates, and reproducible `deliver`/`rebuild` asset bundles.

---

## 运行前置条件与安全边界 / Requirements & security guarantees

- **运行环境**：`Python >= 3.10`，安装后按需使用 `Pillow>=10.4,<13`（记录在目标目录的 `requirements.txt`）。
- **安全与可靠性约束**：
  - **严格校验固定 SHA-256**（`d35a24b4522b84325ab9f746888abef157158b0b2c0f78ce33c6126b0d2973ec`）；校验失败立刻中止。
  - **路径与大小防呆**：限制压缩包与解压总量各不超过 16 MiB，拒绝 `..` 路径穿越、反斜杠穿越、绝对路径与符号链接，也不覆盖已存在目录。
  - **内置网络重试 + 离线兜底**：默认最多重试 3 次；同时提供 `--archive` 参数支持读取本地已下载压缩包完全离线校验安装（不会偷偷请求未授权第三方域名）。

---

## 安装步骤 / Installation

### 1A. 在线安装（默认自动重试 3 次）/ Online install with automatic retries

```text
python install.py --destination ./skills/deterministic-pixel-art
```

如需调高重试次数或自定义超时：

```text
python install.py --destination ./skills/deterministic-pixel-art --retries 5 --timeout 45
```

### 1B. 国内网络受限或离线环境安装（推荐兜底）/ Offline install via `--archive`

如果当前环境访问 GitHub 超时，可先通过浏览器或已有网络渠道从官方 Release 下载 `deterministic-pixel-art-v1.6.3.zip`，再传入 `--archive` 离线安装（脚本仍会严格核对相同的官方 `ARCHIVE_SHA256`）：

```text
python install.py --archive ./deterministic-pixel-art-v1.6.3.zip --destination ./skills/deterministic-pixel-art
```

若使用你信任的 HTTPS 镜像地址，也可显式通过 `--url https://...` 指定，安装器仍会在解压前核验同一官方 SHA-256，绝不放行被篡改的压缩包。

### 2. 安装 Python 运行依赖 / Install runtime dependency

```text
python -m pip install -r ./skills/deterministic-pixel-art/requirements.txt
```

---

## 安装后快速上手示例 / Quick-start examples after install

设 `<skill>` 为刚安装完成的 `./skills/deterministic-pixel-art` 目录。安装完成后可立即运行以下三类典型任务：

### 示例 1：从 JSON 渲染像素图标并检查孤立像素

```text
python <skill>/scripts/pixel_art.py render --spec <skill>/assets/gem-16.json --out ./out/gem.png --preview ./out/gem-preview.png
```

### 示例 2：一键生成可追溯交付包并校验像素级重建

```text
python <skill>/scripts/recipes/asset_toolkit.py deliver --source <skill>/assets/gem-16.json --out-dir ./out/toolkit-gem --pack-zip ./out/toolkit-gem.zip
python <skill>/scripts/recipes/asset_toolkit.py rebuild --input ./out/toolkit-gem.zip --out-dir ./out/toolkit-rebuilt
```

### 示例 3：按区域无损改色或局部修补 `grid` / `draw` 指令

```text
python <skill>/scripts/pixel_art.py patch-grid --spec chest.json --patch patch.json --allow-region 12 14 8 8 --out chest-edited.json --render-out chest-edited.png --preview chest-edited-6x.png --preview-background 172033 --scale 6
python <skill>/scripts/pixel_art.py recolor --help
python <skill>/scripts/recipes/asset_toolkit.py patch-draw --help
```

完整文档、规范格式与更多示例请在安装后查看 `<skill>/SKILL.md` 及 `<skill>/references/formats.md`、`<skill>/references/toolkit.md`、`<skill>/references/workflows.md`。

---

## 日常对话触发示例 / Natural-language trigger examples

安装完整 Skill 后，可在对话中直接用自然语言触发（适合需要像素级精准控制而非 AI 模糊生图的场景）：

1. **小图标创作**：“画一个 16×16 透明背景像素风红药水瓶，软木塞、红色药液、左上高光，颜色数 ≤ 8、二值 alpha、左右轮廓对称、单连通体、无孤立杂点。”
2. **斜向武器精灵**：“画一个 24×24 斜 45° 铁剑图标，银色剑刃、金色护手、棕色缠柄、深色描边，输出原图与 `#172033` 背景 6× 预览。”
3. **`grid` JSON 局部改图**：“只把 `chest.json` 里 `x=[12..19], y=[14..21]` 的锁改成青色水晶锁，区域外保持一像素不变（使用 `patch-grid`）。”
4. **现有 PNG 局部改色**：“只把这张提灯 PNG 玻璃区域改成琥珀色，外框和透明背景保持字节级不变（使用 `recolor`）。”
5. **多道具 UI 图集组装**：“制作 6 个 32×32 旅行道具并组装成 192×160 命名物品栏面板，附带可编辑源文件。”
6. **规范化交付打包**：“把做好的 `asset.json` 用 `deliver` 打包成可离线重建的 `result.zip`，并用 `rebuild` 验证像素一致。”

---

## 实用技巧与常见反模式 / Practical tips & anti-patterns

- **一条龙 `render` 内联契约**：生成图标后直接在 `render` 中加 `--max-colors N --binary-alpha --single-component --no-isolated --x-silhouette-symmetric`，无需额外手写校验脚本或重复调用 `inspect` / `validate`。
- **局部改图优先用 `patch-grid` / `recolor`**：对 32×32 及以上 `grid` JSON 做局部修改时，使用 `patch-grid --allow-region X Y W H --render-out ... --preview ...` 一次完成补丁、防越界原子回滚与预览渲染，切勿整文件重写。
- **不要自动加 `--force`**：若输出文件已存在，优先另存新候选版本（如 `v02`）再对比，避免误覆盖已验收产物。
- **数字校验必须配合视觉看图**：即使 `contract.passed` 为 `true`，也应打开生成的最近邻放大预览图确认轮廓、比例与可读性。

---

## 常见问题解答 / Troubleshooting FAQ

- **Q1：国内安装时提示 `Download failed` / 连接超时怎么办？**
  - 先尝试 `--retries 5 --timeout 60`；若仍不通，手动下载 `deterministic-pixel-art-v1.6.3.zip` 后使用 `python install.py --archive ./deterministic-pixel-art-v1.6.3.zip --destination <目标目录>`，可免外网并保留完整 SHA-256 安全校验。
- **Q2：提示 `Destination already exists`（目标目录已存在）？**
  - 为防止误删已有自定义修改，安装器拒绝覆盖非空/已存在目录。请更换新的 `--destination` 路径，或自行备份清理旧目录后重试。
- **Q3：运行 Skill 脚本时提示 `No module named 'PIL'`？**
  - 本安装包为保证轻量化和零环境侵入，不会擅自改动系统 Python 包。请在运行 `<skill>/scripts/pixel_art.py` 使用的同一个 Python/venv 中执行 `python -m pip install -r <skill>/requirements.txt`。
- **Q4：提示 `SHA-256 mismatch` 校验失败？**
  - 通常是下载中断导致的截断文件或错误压缩包。请删除残缺文件并确认来源为 [GitHub v1.6.3 Release](https://github.com/Chenamel/deterministic-pixel-art/releases/tag/v1.6.3)（预期摘要 `d35a24b4522b84325ab9f746888abef157158b0b2c0f78ce33c6126b0d2973ec`）。
- **Q5：安装后运行会在项目里留下 `__pycache__` 吗？**
  - 不会。`v1.6.3` 的 `pixel_art.py`、`asset_toolkit.py` 与全部 25 个配方脚本作为 CLI 启动时都会自动关闭字节码写入。
