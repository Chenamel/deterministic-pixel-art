# 命令示例

[English](usage.md) · [首页](../README.zh-CN.md)

按首页步骤准备环境后，在仓库根目录运行以下命令（适用于 `v1.6.2`）。从其他目录运行时请使用绝对路径；如果使用已安装的 Skill，将 `src/pixel_art.py` 替换为 `<skill>/scripts/pixel_art.py`、`examples/` 替换为 `<skill>/assets/`、`recipes/` 替换为 `<skill>/scripts/recipes/`。

## 跨 Shell 免转义局部改图（`--patch-dsl`）

在 Windows PowerShell 或 POSIX Shell 下直接修改网格规格，不再被嵌套 JSON 引号坑到；`patch-grid` 会原子校验边界，越界自动回滚：

```sh
python -B src/pixel_art.py patch-grid --spec examples/gem-16.json --patch-dsl "pal:c=4CE8FF; swap:a=c; px:4,5=h" --out output/gem-edited.json --render-out output/gem-edited.png --preview output/gem-edited-preview.png --compact
```

支持分号分隔的 `op:args=value` 指令：`pal:SYM=RRGGBB|null`、`px:x,y=SYM`、`rect:x,y,w,h=SYM`、`row:y[@hash4]=str`、`sub:x,y=r0/r1` 和 `swap:OLD=NEW`。参数写错时，错误 JSON 会附带单行 `copy_fix` 修复建议。

## 省 Token 极简输出（`--compact`）与 `RLE-Grid`

在 `render`、`inspect`、`patch-grid`、`explore.py`、`scene_ir.py` 及 `v1.6` 资产配方上加上 `--compact`，可将 JSON 标准输出体积缩减 **50%–71%**（路径缩短、剔除冗余字段），生成像素与普通模式完全一致：

```sh
python -B src/pixel_art.py render --spec examples/gem-16.json --out output/gem.png --preview output/gem-preview.png --compact
python -B src/pixel_art.py inspect --image output/gem.png --compact
```

绘制 `32×32`–`128×128` 大网格时，在 `kind: "grid"` 中显式声明 `"rle": true` 即可启用无损游程编码（1D 行内游程如 `"4.2x2."`、2D 整行重复如 `"8.*2"`），可压缩规格文本 `2.4×`–`6.1×`（RLE 模式下调色板符号不能使用数字字符）。

## 修改命名图集的单格

按名称导出图集中的一格，无需手动填写坐标：

```sh
python -B src/pixel_art.py import --image examples/workflows/atlas-before.png --metadata examples/workflows/atlas-before-layout.json --cell transfer --out output/transfer.json
```

编辑 `output/transfer.json` 后替换该格并核验改动边界。要直接跑通示例，可先使用仓库自带替换文件：

```sh
python -B src/pixel_art.py replace-cell --spec examples/workflows/atlas-editable.json --cell transfer --replacement examples/workflows/atlas-replacement.json --out output/candidate.json --image-out output/candidate.png --metadata output/candidate-layout.json
python -B src/pixel_art.py verify --image output/candidate.png --compare examples/workflows/atlas-before.png --allow-region 32 0 16 16 --out output/change.json
```

预期返回 `valid: true`、`changed_inside: 66`、`changed_outside: 0`。也支持导入整张 PNG 并保留解码后的 8 位 RGBA（无法恢复原图层或绘制步骤）。

`verify` 仅接受通道位深不超过 8 位的静态单帧 PNG。内嵌布局记录的序列化上限为 256 KiB；布局较大时省略 `--embed-metadata`，改用 `--metadata` 另存 JSON。完整限制见[精确编辑说明](../skill/deterministic-pixel-art/references/workflows.md)。

## 修改网格的一种颜色

将以下规格保存为 `output/recolor.json`（仓库 `examples/transparent-grid.json` 内容相同）：

```json
{"version":1,"kind":"grid","rows":["....",".xx.",".xx.","...."],"palette":{".":null,"x":"F5C26B"}}
```

把 `"x": "F5C26B"` 改为 `"x": "62D8E8"`，保留 `".": null` 和 `rows`，然后渲染：

```sh
python -B src/pixel_art.py render --spec output/recolor.json --out output/recolor.png --preview output/recolor-preview.png --compact
```

预期得到 `4×4` 原尺寸 PNG（中间 4 像素为青色、边缘透明）与 `32×32`（8× 最近邻）放大预览。

## 检查、修复与批量探索变体

```sh
python -B src/pixel_art.py inspect --image output/gem.png --grid --compact
python -B src/pixel_art.py review --image output/gem.png --out-dir output/gem-review
python -B recipes/pixel_repair.py output/gem.png --diagnose
python -B recipes/explore.py --preset slime --grid-inline '{"seed":[0,1,2,3]}' --out-dir output/explore-slime --top-k 4 --scale 6 --compact
```

`inspect` 输出尺寸、配色、连通分量与 OKLab 明度回归检查；`pixel_repair.py` 负责诊断并显式修复拐角、孤点、二值 Alpha 或对称性；`explore.py` 单轮搜索最多 32 个变体并输出打分后的 Top-K 对比图。详见[评审检查指南](../skill/deterministic-pixel-art/references/review.md)——自动统计不能替代缩回 `1×` 在真实背景上亲眼看图。

## 游戏资产与 UI 配方脚本

```sh
# 经典 UI 与分块场景配方
python -B recipes/icons.py --out-dir output/icons --ink F5C26B
python -B recipes/buttons.py --out-dir output/buttons --width 96 --content 23 4 70 10
python -B recipes/chunk_pair.py --out-dir output/bridge

# v1.6.0 游戏资产管线
python -B recipes/iso_scene.py --demo iso_crate_tower --out-dir output/iso
python -B recipes/autotile.py --mode blob47 --theme grass --tile-size 16 --out-dir output/tiles
python -B recipes/sdf_organic.py --preset slime --size 32 --seed 0 --out-dir output/organic
python -B recipes/normal_map.py --input output/organic/slime.png --out-dir output/lit --palette "#1a1c2c,#3b5dc9,#41a6f6,#73eff7"
python -B recipes/anim_rig.py --demo knight_idle_slash --rotation rotsprite --out-dir output/rig --aseprite output/rig/knight.aseprite
```

全部 11 个进阶模块的一行命令索引见 [advanced-recipes.md](../skill/deterministic-pixel-art/references/advanced-recipes.md)；真实字体与按钮交互检查见 [浏览器 UI 演示](../demos/pixel-ui/README.md)。

## 恢复环境问题

覆盖已有文件必须显式加 `--force`，建议新方案写入独立目录。若挂载文件系统不支持硬链接，可加 `--portable-output` 或在当前终端设置一次环境变量（PowerShell：`$env:PIXELART_PORTABLE_OUTPUT = '1'`；POSIX Shell：`export PIXELART_PORTABLE_OUTPUT=1`；单条命令可用 `--no-portable-output` 关闭）。

安装依赖与运行命令请使用同一个 Python 可执行文件。需要跨环境完全一致的多边形光栅像素时，使用固定的 Pillow `12.3.0` 基线；其他受支持版本（`>=10.4,<13`）在多边形填充上可能存在细微差异。详见[环境恢复说明](../skill/deterministic-pixel-art/references/workflows.md)。
