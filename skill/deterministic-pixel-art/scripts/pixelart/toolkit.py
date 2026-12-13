"""Unified pixel-asset workflow toolkit built on the deterministic pixelart core.

Provides explicit source-format routing (never forcing all assets into one flat
JSON grid), 3-tier verification (required / contract / advisory), local edit
boundaries, multi-state shared-grid and semantic patch-stack compilation with
local rollback, named atlas and layered component preservation, and deterministic
ZIP packing with isolated rebuild verification.
"""

from copy import deepcopy
from io import BytesIO
import hashlib
import json
from math import isqrt
from pathlib import Path
from pathlib import PureWindowsPath
import re
from struct import unpack_from
import sys
import tempfile
import unicodedata
import zipfile

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps

from .analysis import _components
from .assembly import assemble, load_project, seam_sheet
from .compat import require_pillow
from .context import _box
from .core import (
    MAX_PIXELS,
    MAX_SIDE,
    PixelArtError,
    color,
    dimensions,
    integer,
    make_preview,
)
from .edit import _allowed_mask, recolor_image, replace_cell, verify_edit
from .ingest import image_to_spec
from .jsonio import parse_json, read_json
from .metadata import layout_record, merge_layout, rgba_digest
from .output import encoded, publish
from .spec import decode_rle_rows, fields, render


TOOLKIT_VERSION = '1.0.0'
ZIP_TIMESTAMP = (2026, 1, 1, 0, 0, 0)
SUPPORTED_MODES = (
    'auto',
    'grid',
    'png-native',
    'shared-grid-states',
    'state-set',
    'atlas',
    'assembly',
)


class ContractViolationError(PixelArtError):
    """Raised when a user-declared local contract fails (distinct from schema/IO errors)."""

    def __init__(
        self,
        message,
        report=None,
        *,
        fix_hint=None,
        hint_doc=None,
        error_code: str | None = None,
        copy_fix=None,
    ):
        super().__init__(
            message,
            fix_hint=fix_hint,
            hint_doc=hint_doc,
            error_code=error_code,
            copy_fix=copy_fix,
        )
        self.report = report


def _sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def _state_name_key(name, mode):
    if not isinstance(name, str) or not name:
        raise PixelArtError(f'{mode}: state names must be non-empty filenames')

    normalized = unicodedata.normalize('NFKC', name)
    windows_path = PureWindowsPath(normalized)
    if (
        normalized in ('.', '..')
        or windows_path.is_absolute()
        or windows_path.drive
        or any(unicodedata.category(char) == 'Cc' for char in normalized)
        or any(char in '<>:"/\\|?*' for char in normalized)
        or normalized[-1] in ('.', ' ')
    ):
        raise PixelArtError(f'{mode}: invalid state filename {name!r}')

    device_name = normalized.split('.', 1)[0].rstrip(' .').casefold()
    reserved_names = {'con', 'prn', 'aux', 'nul', 'conin$', 'conout$', 'clock$'}
    reserved_names.update(
        f'{prefix}{number}' for prefix in ('com', 'lpt') for number in range(1, 10)
    )
    if device_name in reserved_names:
        raise PixelArtError(f'{mode}: reserved Windows device name {name!r}')

    return normalized.casefold().rstrip(' .')


def _validate_state_names(states, mode):
    names = {}
    for state_name in states:
        key = _state_name_key(state_name, mode)
        previous = names.get(key)
        if previous is not None:
            raise PixelArtError(
                f'{mode}: state names {previous!r} and {state_name!r} resolve to the same filename'
            )
        names[key] = state_name


def _resolved_path(path):
    try:
        return Path(path).resolve(strict=False)
    except (OSError, RuntimeError) as exc:
        raise PixelArtError(
            f'toolkit: could not resolve output path {path}: {exc}'
        ) from exc


def _path_key(path):
    text = str(_resolved_path(path)).replace('\\', '/')
    return tuple(
        unicodedata.normalize('NFKC', part).casefold().rstrip(' .')
        for part in text.split('/')
        if part
    )


def _path_keys_overlap(first, second):
    shared = min(len(first), len(second))
    return first[:shared] == second[:shared]


def _same_existing_path(first, second):
    try:
        return Path(first).samefile(second)
    except OSError:
        return False


def _check_input_alias(resolved, key, input_paths):
    for input_path in input_paths:
        input_resolved = _resolved_path(input_path)
        if key == _path_key(input_resolved) or _same_existing_path(
            resolved, input_resolved
        ):
            raise PixelArtError(
                f'toolkit: output path {resolved} aliases input path {input_resolved}'
            )


def _publication_artifacts(out_dir, files, pack_zip, input_paths):
    out_root_key = _path_key(out_dir)
    delivery = [(Path(out_dir) / relative, data) for relative, data in files.items()]
    publication = list(delivery)
    if pack_zip is not None:
        publication.append((Path(pack_zip), _pack_zip_bytes(files)))

    resolved_targets = []
    for target, _ in publication:
        resolved = _resolved_path(target)
        key = _path_key(resolved)
        if len(resolved_targets) < len(delivery) and not (
            len(key) > len(out_root_key) and key[: len(out_root_key)] == out_root_key
        ):
            raise PixelArtError(
                f'toolkit: delivery output escapes --out-dir through path resolution: {target}'
            )

        for previous, previous_key in resolved_targets:
            if _path_keys_overlap(key, previous_key) or _same_existing_path(
                resolved, previous
            ):
                raise PixelArtError(
                    f'toolkit: output path conflict between {previous} and {resolved}'
                )
        resolved_targets.append((resolved, key))

        _check_input_alias(resolved, key, input_paths)

    return dict(publication)


def _check_preview_scale(size, scale):
    width, height = size
    maximum = min(
        MAX_SIDE // width, MAX_SIDE // height, isqrt(MAX_PIXELS // (width * height))
    )
    if scale > maximum:
        raise PixelArtError(
            f'toolkit: {scale}x preview exceeds image limits for {width}x{height}; '
            f'use --scale {maximum} or smaller'
        )


def _read_static_png(path):
    """Validate PNG header, <=8-bit depth, static single frame, and return RGBA copy."""
    path = Path(path)
    if not path.is_file():
        raise PixelArtError(f'toolkit: PNG file not found: {path}')
    with path.open('rb') as handle:
        header = handle.read(33)
        if (
            len(header) < 33
            or header[:8] != b'\x89PNG\r\n\x1a\n'
            or header[8:16] != b'\x00\x00\x00\x0dIHDR'
        ):
            raise PixelArtError(f'toolkit: expected a valid PNG input: {path}')
        if header[24] > 8:
            raise PixelArtError(
                f'toolkit: PNG bit depth above 8 ({header[24]}-bit) is not supported: {path}'
            )
        dimensions(unpack_from('>II', header, 16))
        handle.seek(0)
        with Image.open(handle, formats=('PNG',)) as opened:
            if getattr(opened, 'n_frames', 1) != 1:
                raise PixelArtError(
                    f'toolkit: animated or multiframe PNG is unsupported: {path}'
                )
            opened.load()
            return opened.copy()


def route_intent(query):
    """Map a natural-language pixel asset request to a concrete mode and command."""
    text = (query or '').strip()
    lower = text.lower()
    if not text:
        raise PixelArtError(
            'route: provide a non-empty natural-language task description'
        )

    has_png_edit = any(
        k in lower
        for k in (
            '已有png',
            '已有 png',
            '现有png',
            '现有 png',
            '局部修',
            '局部改',
            '局改',
            '改色',
            '掩码',
            '蒙版',
            'mask',
            'recolor',
            'existing png',
            'patch png',
        )
    )
    has_atlas = any(
        k in lower
        for k in (
            '图集',
            'atlas',
            '单格',
            'cell',
            'spritesheet',
            'sprite sheet',
            '格名',
        )
    )
    has_layers = any(
        k in lower
        for k in (
            '图层',
            '组件',
            '分层',
            '拼接',
            'layer',
            'component',
            'assemble',
            'seam',
        )
    )
    has_multistate = any(
        k in lower
        for k in (
            '双态',
            '双状态',
            '多态',
            '多状态',
            '状态',
            '亮暗',
            '点亮',
            '开合',
            '开关',
            '按下',
            'hover',
            'pressed',
            'active',
            'idle',
            'state',
            'variant',
        )
    )
    has_geom_change = any(
        k in lower
        for k in (
            '开合',
            '打开',
            '抬起',
            '位移',
            '变形',
            '改形',
            '轮廓变',
            '几何',
            '补丁',
            '回退',
            'open',
            'shift',
            'geometry',
            'alpha change',
            'rollback',
            'patch',
        )
    )

    if has_layers:
        return {
            'recommended_mode': 'assembly',
            'reason': '保留独立 PNG 图层与组件坐标，支持单组件替换、接缝检查与无损组包复建，避免过早扁平化。',
            'entrypoint': 'python <skill>/scripts/recipes/asset_toolkit.py deliver --mode assembly --source project.json --out-dir out --pack-zip out.zip',
            'fallback': 'python <skill>/scripts/pixel_art.py assemble --project project.json --out asset.png --seams seams.png',
            'warnings': [
                '若当前只有裸 PNG 而无 project.json 清单，需先提供分层 PNG 与 project.json；工具不会凭空猜测图层语义。'
            ],
        }
    if has_atlas:
        return {
            'recommended_mode': 'atlas',
            'reason': '保留图集单元格命名与 layout.json 布局契约，支持单格替换与边界校验。',
            'entrypoint': 'python <skill>/scripts/recipes/asset_toolkit.py deliver --mode atlas --source atlas.json --out-dir out --pack-zip out.zip',
            'fallback': 'python <skill>/scripts/pixel_art.py replace-cell --spec atlas.json --cell <name> --replacement cell.json --out next.json --image-out next.png --metadata layout.json',
            'warnings': [
                '若输入为裸 PNG 图集，必须附带 --metadata layout.json（或内嵌布局块）；裸 PNG 本身不携带缺失的格名语义。'
            ],
        }
    if has_multistate and has_geom_change:
        return {
            'recommended_mode': 'state-set',
            'reason': '几何或 alpha 会跨状态变化（如开合、位移、局部补丁与回退），应使用薄语义补丁栈（分区域 allow_alpha_delta），不可强行使用锁 alpha 的共享网格。',
            'entrypoint': 'python <skill>/scripts/recipes/asset_toolkit.py deliver --mode state-set --source states.json --out-dir out --pack-zip out.zip',
            'fallback': '编译产物 specs/<state>.json 为标准 JSON v1，可随时用 pixel_art.py render 独立重建。',
            'warnings': [
                '在 state-set 中仅对允许轮廓/透明度变化的区域声明 allow_alpha_delta，其余区域自动锁定 alpha。'
            ],
        }
    if has_multistate:
        return {
            'recommended_mode': 'shared-grid-states',
            'reason': '同轮廓、固定 alpha 且以局部换色为主的双态/多态素材，共享语义网格可在渲染前拦截 alpha 错配并收敛跨态改色。',
            'entrypoint': 'python <skill>/scripts/recipes/asset_toolkit.py deliver --mode shared-grid-states --source shared.json --out-dir out --pack-zip out.zip',
            'fallback': '若后续需要改轮廓、加复杂纹理（对偶符号 >24）或分层位移，请切换至 --mode state-set 或独立双源 JSON v1。',
            'warnings': [
                '严格模式默认锁定跨态 alpha；一旦涉及几何变化请改用 state-set。'
            ],
        }
    if has_png_edit:
        return {
            'recommended_mode': 'png-native',
            'reason': '以无损 8-bit PNG 作为像素真相，直接执行区域/蒙版限定补丁或换色并核对掩码外零变更，跳过 PNG->JSON->PNG 往返与 62 色膨胀悬崖。',
            'entrypoint': 'python <skill>/scripts/recipes/asset_toolkit.py deliver --mode png-native --source input.png --allow-region X Y W H --recolor map.json --out-dir out',
            'fallback': 'python <skill>/scripts/pixel_art.py recolor / verify',
            'warnings': [
                '裸 PNG 不保存图层或图集格名；若需保留命名结构请提供 sidecar layout.json 或使用 atlas/assembly 模式。'
            ],
        }
    return {
        'recommended_mode': 'grid',
        'reason': '新建小尺寸像素素材（建议 ≤32×32）使用短行 JSON v1 字符网格或整数绘图指令，易读、易 diff、可逐像素确定性重建。',
        'entrypoint': 'python <skill>/scripts/recipes/asset_toolkit.py deliver --mode grid --source sprite.json --out-dir out --pack-zip out.zip',
        'fallback': 'python <skill>/scripts/pixel_art.py render --spec sprite.json --out asset.png --preview nearest.png',
        'warnings': [
            '网格透明像素需在 palette 中显式声明（如 ".": null）；完成后请人工查看 native.png (1x) 与 nearest.png。'
        ],
    }


def detect_source_mode(source, metadata=None):
    """Detect source mode explicitly from file type and schema; refuse ambiguous guesses."""
    source = Path(source)
    if not source.exists():
        raise PixelArtError(f'toolkit: source not found: {source}')
    suffix = source.suffix.lower()
    if suffix == '.png':
        opened = _read_static_png(source)
        meta_val = read_json(metadata) if metadata is not None else None
        merged, _ = merge_layout(opened, metadata=meta_val)
        if 'atlas' in merged:
            return 'atlas'
        return 'png-native'
    if suffix == '.json':
        data = read_json(source)
        if not isinstance(data, dict):
            raise PixelArtError(
                'toolkit: expected a JSON object as source specification'
            )
        kind = data.get('kind')
        if kind == 'shared-grid-states':
            return 'shared-grid-states'
        if kind == 'state-set':
            return 'state-set'
        if kind == 'atlas':
            return 'atlas'
        if kind in ('grid', 'draw'):
            return 'grid'
        if 'parts' in data and 'size' in data:
            return 'assembly'
        raise PixelArtError(
            f'toolkit: cannot infer source mode for JSON kind={kind!r}; '
            'specify --mode explicitly or use a supported schema '
            '(grid, draw, atlas, shared-grid-states, state-set, assembly project)'
        )
    raise PixelArtError(
        f'toolkit: unsupported source extension {suffix!r}; expected .json or .png'
    )


_ALPHA_SHIFT = 24 if sys.byteorder == 'little' else 0
_NZ_LUT = [0] + [255] * 255
_ONE_LUT = [0] + [1] * 255
_ZERO_LUT = [255] + [0] * 255
_DARK48_LUT = [255] * 49 + [0] * 207
_KERNEL_4 = ImageFilter.Kernel((3, 3), (0, 1, 0, 1, 0, 1, 0, 1, 0), scale=1, offset=0)


def _count_rgba_diff(img_a, img_b):
    dr, dg, db, da = ImageChops.difference(img_a, img_b).split()
    any_diff = ImageChops.lighter(
        ImageChops.lighter(dr, dg), ImageChops.lighter(db, da)
    )
    return sum(any_diff.histogram()[1:])


def _connected_components_8(rgba_bytes, width, height):
    foreground = bytes(1 if alpha else 0 for alpha in rgba_bytes[3::4])
    return _components(foreground, width, height, 8, (0, 0))


def _edge_spikes(rgba_bytes, width, height):
    """Detect thin 1px edge spikes on the image perimeter (for optional contract checks)."""
    spikes = []
    if width < 4 or height < 4:
        return spikes

    def opaque(x, y):
        return rgba_bytes[(y * width + x) * 4 + 3] > 0

    edges = [
        ('top', [opaque(x, 0) for x in range(width)], width),
        ('bottom', [opaque(x, height - 1) for x in range(width)], width),
        ('left', [opaque(0, y) for y in range(height)], height),
        ('right', [opaque(width - 1, y) for y in range(height)], height),
    ]
    for name, flags, span in edges:
        count = sum(flags)
        if 0 < count <= max(2, span // 16):
            spikes.append({'edge': name, 'pixels': count, 'span': span})
    return spikes


def analyze_advisory(image):
    """Compute non-blocking visual heuristic diagnostics (never auto-fails valid art)."""
    rgba = image if image.mode == 'RGBA' else image.convert('RGBA')
    width, height = rgba.size
    r_ch, g_ch, b_ch, alpha_ch = rgba.split()
    a_hist = alpha_ch.histogram()
    opaque = width * height - a_hist[0]
    semi = opaque - a_hist[255]
    bbox = alpha_ch.getbbox()
    opaque_bbox = (
        [bbox[0], bbox[1], bbox[2] - bbox[0], bbox[3] - bbox[1]] if bbox else None
    )

    raw = rgba.tobytes()
    if opaque:
        unique_u32 = set(memoryview(raw).cast('I'))
        unique_colors = sum(1 for v in unique_u32 if (v >> _ALPHA_SHIFT) & 0xFF)
    else:
        unique_colors = 0

    alpha_bin = alpha_ch.point(_NZ_LUT)
    x_silhouette_symmetric = (
        ImageChops.difference(
            alpha_bin, alpha_bin.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
        ).getbbox()
        is None
    )
    if x_silhouette_symmetric:
        rgba_vis = Image.new('RGBA', (width, height), (0, 0, 0, 0))
        rgba_vis.paste(rgba, (0, 0), alpha_bin)
        x_color_symmetric = (
            ImageChops.difference(
                rgba_vis, rgba_vis.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
            ).getbbox()
            is None
        )
    else:
        x_color_symmetric = False

    alpha_01 = alpha_ch.point(_ONE_LUT)
    if opaque:
        padded = ImageOps.expand(alpha_01, border=1, fill=0)
        nbr_count = padded.filter(_KERNEL_4).crop((1, 1, width + 1, height + 1))
        isolated = ImageChops.subtract(alpha_01, nbr_count).histogram()[1]
    else:
        isolated = 0

    double_blocks = 0
    if width >= 2 and height >= 2 and opaque >= 4:
        max_rgb = ImageChops.lighter(ImageChops.lighter(r_ch, g_ch), b_ch)
        dark_opaque = ImageChops.darker(max_rgb.point(_DARK48_LUT), alpha_bin)
        if dark_opaque.getbbox() is not None:
            c00 = rgba.crop((0, 0, width - 1, height - 1))
            c10 = rgba.crop((1, 0, width, height - 1))
            c01 = rgba.crop((0, 1, width - 1, height))
            c11 = rgba.crop((1, 1, width, height))
            d_all = ImageChops.lighter(
                ImageChops.lighter(
                    ImageChops.difference(c00, c10), ImageChops.difference(c00, c01)
                ),
                ImageChops.difference(c00, c11),
            )
            dr, dg, db, da = d_all.split()
            any_d = ImageChops.lighter(
                ImageChops.lighter(dr, dg), ImageChops.lighter(db, da)
            )
            eq_mask = any_d.point(_ZERO_LUT)
            dark_c00 = dark_opaque.crop((0, 0, width - 1, height - 1))
            double_blocks = ImageChops.darker(dark_c00, eq_mask).histogram()[255]

    components = _components(alpha_01.tobytes(), width, height, 8, (0, 0))
    component_count = components['count']
    largest = components['largest']
    component_sizes = [component['pixels'] for component in largest]
    spikes = _edge_spikes(raw, width, height)
    hints = []
    if isolated:
        hints.append(
            f'{isolated} isolated 4-connected pixel(s) detected; verify whether intentional sparks/specks.'
        )
    if double_blocks:
        hints.append(
            f'{double_blocks} exact-color dark 2x2 block(s) detected; check for unintentional double-thick outlines.'
        )
    if component_count > 1:
        hints.append(
            f'{component_count} 8-connected opaque components '
            f'({component_sizes[:6]}); multi-component art is valid when intentional.'
        )
    if spikes:
        hints.append(
            f'Perimeter thin edge contact(s) detected: {spikes}; inspect at 1x to ensure no stray edge pixel.'
        )
    return {
        'size': [width, height],
        'opaque_pixels': opaque,
        'semi_transparent_pixels': semi,
        'unique_visible_rgba_colors': unique_colors,
        'opaque_bbox': opaque_bbox,
        'x_silhouette_symmetric': x_silhouette_symmetric,
        'x_color_symmetric': x_color_symmetric,
        'isolated_pixels_4conn': isolated,
        'dark_exact_2x2_blocks': double_blocks,
        'components_8conn_count': component_count,
        'components_8conn_sizes': component_sizes,
        'components_8conn_bboxes': [component['bbox'] for component in largest],
        'perimeter_edge_spikes': spikes,
        'hints': hints,
        'human_visual_check_required': True,
        'note': 'Advisory heuristics only; never blocks valid multi-component or stylized pixel art. Inspect 1x and nearest-neighbor previews on target background.',
    }


def check_declared_contract(image, contract):
    """Evaluate optional user-declared structural contract rules; returns (passed, failures, details)."""
    if not contract:
        return True, [], {'declared': False}
    if not isinstance(contract, dict):
        raise PixelArtError('contract: expected a JSON object')
    rgba = image.convert('RGBA')
    width, height = rgba.size
    raw = rgba.tobytes()
    failures = []
    details = {'declared': True}

    if 'size' in contract:
        expected = contract['size']
        if list(rgba.size) != list(expected):
            failures.append(
                f'size mismatch: expected {expected}, got {[width, height]}'
            )
        details['size'] = [width, height]

    if contract.get('binary_alpha'):
        bad_alpha = sum(1 for i in range(3, len(raw), 4) if raw[i] not in (0, 255))
        details['non_binary_alpha_pixels'] = bad_alpha
        if bad_alpha:
            failures.append(
                f'binary_alpha violated: {bad_alpha} semi-transparent pixel(s)'
            )

    if 'max_colors' in contract:
        max_colors = integer(contract['max_colors'], 'contract.max_colors', 1)
        vis = {raw[i : i + 4] for i in range(0, len(raw), 4) if raw[i + 3] > 0}
        details['visible_colors'] = len(vis)
        if len(vis) > max_colors:
            failures.append(f'max_colors violated: {len(vis)} > {max_colors}')

    if 'transparent_margin' in contract:
        margin = integer(
            contract['transparent_margin'], 'contract.transparent_margin', 0
        )
        if margin > 0:
            bbox = rgba.getchannel('A').getbbox()
            if bbox is not None:
                x0, y0, x1, y1 = bbox
                if (
                    x0 < margin
                    or y0 < margin
                    or (width - x1) < margin
                    or (height - y1) < margin
                ):
                    failures.append(
                        f'transparent_margin={margin} violated: opaque bbox {[x0, y0, x1 - x0, y1 - y0]}'
                    )
            details['transparent_margin'] = margin

    if 'max_components' in contract:
        max_comp = integer(contract['max_components'], 'contract.max_components', 1)
        comps = _connected_components_8(raw, width, height)
        count = comps['count']
        details['components_8conn'] = count
        if count > max_comp:
            sizes = [component['pixels'] for component in comps['largest'][:6]]
            failures.append(
                f'max_components violated: {count} components ({sizes}) > {max_comp}'
            )

    if contract.get('no_edge_spikes'):
        spikes = _edge_spikes(raw, width, height)
        details['edge_spikes'] = spikes
        if spikes:
            failures.append(f'no_edge_spikes violated: {spikes}')

    return len(failures) == 0, failures, details


def _alpha_diff_stats(before_img, after_img, allowed_regions=None):
    """Compare alpha channels between two same-size RGBA images, optionally with allowed regions."""
    a_img = before_img if before_img.mode == 'RGBA' else before_img.convert('RGBA')
    b_img = after_img if after_img.mode == 'RGBA' else after_img.convert('RGBA')
    if a_img.size != b_img.size:
        raise PixelArtError('alpha comparison: image dimensions must match')
    width, height = a_img.size
    allowed_mask = None
    if allowed_regions is not None and allowed_regions != 'all' and allowed_regions:
        allowed_mask = _allowed_mask(
            (width, height), allowed_regions, None, 'alpha_contract'
        )

    diff_a = ImageChops.difference(a_img.getchannel('A'), b_img.getchannel('A'))
    total_diff = sum(diff_a.histogram()[1:])
    if total_diff == 0 or allowed_regions is None or allowed_regions == 'all':
        return {
            'alpha_changed_pixels': total_diff,
            'alpha_changed_outside': 0,
            'outside_samples': [],
        }

    diff_mask = diff_a.point(_NZ_LUT)
    outside_mask = (
        ImageChops.subtract(diff_mask, allowed_mask)
        if allowed_mask is not None
        else diff_mask
    )
    outside_diff = outside_mask.histogram()[255]
    outside_samples = []
    if outside_diff:
        bbox = outside_mask.getbbox()
        if bbox is not None:
            bx0, by0, bx1, by1 = bbox
            bw = bx1 - bx0
            crop_bytes = outside_mask.crop(bbox).tobytes()
            for ry in range(by1 - by0):
                row = crop_bytes[ry * bw : (ry + 1) * bw]
                pos = row.find(255)
                while pos != -1:
                    outside_samples.append([bx0 + pos, by0 + ry])
                    if len(outside_samples) >= 32:
                        break
                    pos = row.find(255, pos + 1)
                if len(outside_samples) >= 32:
                    break
    return {
        'alpha_changed_pixels': total_diff,
        'alpha_changed_outside': outside_diff,
        'outside_samples': outside_samples,
    }


def _make_diff_image(before_img, after_img):
    """Build an RGBA highlight image showing unchanged pixels dimmed and changed pixels bright."""
    a = before_img.convert('RGBA')
    b = after_img.convert('RGBA')
    w, h = a.size
    raw_a = a.tobytes()
    raw_b = b.tobytes()
    out = bytearray(len(raw_b))
    for i in range(0, len(raw_b), 4):
        if raw_a[i : i + 4] != raw_b[i : i + 4]:
            # Magenta highlight for changed RGBA, yellow if alpha changed
            if raw_a[i + 3] != raw_b[i + 3]:
                out[i : i + 4] = bytes((255, 210, 60, 255))
            else:
                out[i : i + 4] = bytes((255, 70, 170, 255))
        else:
            out[i : i + 4] = bytes(
                (
                    raw_b[i] // 3,
                    raw_b[i + 1] // 3,
                    raw_b[i + 2] // 3,
                    255 if raw_b[i + 3] else 40,
                )
            )
    return Image.frombytes('RGBA', (w, h), bytes(out))


def _make_strip(labeled_images, scale, background):
    """Render a side-by-side nearest-neighbor comparison strip for multi-state assets."""
    if not labeled_images:
        raise PixelArtError(
            'toolkit: cannot build comparison strip for empty state list'
        )
    gap = 8
    header = 16 if scale >= 2 else 0
    cards = [
        make_preview(img, scale, background).convert('RGBA')
        for _, img in labeled_images
    ]
    total_w = sum(c.width for c in cards) + gap * (len(cards) - 1) + 2 * gap
    max_h = max(c.height for c in cards)
    bg_rgba = color('172033') if background == 'checker' else color(background)
    strip = Image.new('RGBA', (total_w, max_h + header + 2 * gap), bg_rgba)
    draw = ImageDraw.Draw(strip)
    x = gap
    for (label, _), card in zip(labeled_images, cards):
        if header:
            draw.text((x, gap // 2), str(label)[:20], fill=(240, 244, 248, 255))
        strip.paste(card, (x, gap + header))
        x += card.width + gap
    return strip


def _reject_json_constant(value):
    raise PixelArtError(f'patch-draw: invalid JSON constant {value}')


def _read_draw_source(path):
    data = Path(path).read_bytes()
    spec = parse_json(data.decode('utf-8-sig'), parse_constant=_reject_json_constant)
    if not isinstance(spec, dict) or spec.get('kind') != 'draw':
        raise PixelArtError('patch-draw: source must be a JSON v1 draw object')
    fields(
        spec,
        ('kind', 'size', 'operations'),
        ('version', 'background', 'palette', 'preset'),
    )
    version = spec.get('version', 1)
    if type(version) is not int or version != 1:
        raise PixelArtError('patch-draw: source must be version 1')
    dimensions(spec['size'])
    if not isinstance(spec['operations'], list):
        raise PixelArtError('patch-draw: source operations must be a list')
    return spec, _sha256_bytes(data)


def inspect_draw_ops(source, *, offset=0, limit=50):
    """Read a draw source snapshot and summarize a page of operation indices."""
    offset = integer(offset, 'offset', 0)
    limit = integer(limit, 'limit', 1)
    if limit > 200:
        raise PixelArtError('limit: maximum is 200')
    spec, digest = _read_draw_source(source)
    operations = spec['operations']
    if offset > len(operations):
        raise PixelArtError('offset: exceeds operation count')
    summaries = []
    for index, op in enumerate(operations[offset : offset + limit], start=offset):
        if not isinstance(op, dict) or not isinstance(op.get('op'), str):
            raise PixelArtError(
                f'operations[{index}]: expected an operation object with an op name'
            )
        summary = {'index': index, 'op': op['op']}
        for key in (
            'x',
            'y',
            'w',
            'h',
            'color',
            'tl',
            'br',
            'outline',
            'state',
            'clip',
        ):
            if key in op:
                summary[key] = op[key]
        if isinstance(op.get('points'), list):
            summary.update(
                point_count=len(op['points']), points_sample=op['points'][:4]
            )
        summaries.append(summary)
    end = offset + len(summaries)
    return {
        'file_sha256': digest,
        'size': spec['size'],
        'operation_count': len(operations),
        'next_offset': end if end < len(operations) else None,
        'operations': summaries,
    }


def patch_draw(
    source,
    patch_path,
    out,
    *,
    regions=None,
    mask=None,
    allow_alpha_change=False,
    force=False,
    portable=False,
):
    """Publish a draw spec with one operation slice edited within a pixel scope."""
    require_pillow()
    out = _resolved_path(out)
    inputs = [source, patch_path]
    if mask is not None:
        inputs.append(mask)
    _check_input_alias(out, _path_key(out), inputs)
    if not regions and mask is None:
        raise PixelArtError('patch-draw: declare --allow-region or --mask')

    spec, digest = _read_draw_source(source)
    patch = parse_json(
        Path(patch_path).read_text(encoding='utf-8-sig'),
        parse_constant=_reject_json_constant,
    )
    fields(patch, ('version', 'base_sha256', 'at', 'remove', 'insert'))
    if type(patch['version']) is not int or patch['version'] != 1:
        raise PixelArtError('patch-draw: patch version must be integer 1')
    expected = patch['base_sha256']
    if not isinstance(expected, str) or not re.fullmatch(r'[0-9a-f]{64}', expected):
        raise PixelArtError(
            'patch-draw: base_sha256 must be 64 lowercase hexadecimal digits'
        )
    if expected != digest:
        raise PixelArtError(
            'patch-draw: base_sha256 mismatch; re-run --inspect-ops on the source',
            fix_hint='Replace base_sha256 in your patch with the current live digest.',
            error_code='STALE_BASE_SHA256',
            copy_fix={'base_sha256': digest},
        )

    at = integer(patch['at'], 'at', 0)
    remove = integer(patch['remove'], 'remove', 0)
    insert = patch['insert']
    if not isinstance(insert, list):
        raise PixelArtError('patch-draw: insert must be a list')
    if not remove and not insert:
        raise PixelArtError('patch-draw: declare at least one insertion or removal')
    operations = spec['operations']
    if at + remove > len(operations):
        raise PixelArtError('patch-draw: slice exceeds source operations')
    for index, op in enumerate(insert):
        if not isinstance(op, dict) or op.get('op') not in (
            'rect',
            'points',
            'line',
            'polygon',
            'mask',
        ):
            raise PixelArtError(
                f'patch-draw: insert[{index}] must be a rect, points, line, polygon or mask operation'
            )
        if '_line' in op:
            raise PixelArtError(f'patch-draw: insert[{index}] cannot specify _line')

    candidate = {
        **spec,
        'operations': operations[:at] + insert + operations[at + remove :],
    }
    original_image = render(spec)
    edited_image = render(candidate)
    mask_image = _read_static_png(mask) if mask is not None else None
    boundary = verify_edit(
        edited_image, original_image, regions=regions, mask=mask_image
    )
    alpha_changed = _alpha_diff_stats(original_image, edited_image)[
        'alpha_changed_pixels'
    ]
    report = {
        'version': 1,
        'base_sha256': digest,
        'at': at,
        'removed': remove,
        'inserted': len(insert),
        'operation_count': len(candidate['operations']),
        'changed_rgba_pixels': boundary['changed_rgba_pixels'],
        'boundary': boundary,
        'alpha_changed_pixels': alpha_changed,
    }
    failures = []
    if not boundary['valid']:
        failures.append(
            f'edit boundary violated: {boundary["changed_outside"]} RGBA pixel(s) outside allowed scope'
        )
    if alpha_changed and not allow_alpha_change:
        failures.append(
            f'alpha lock violated: {alpha_changed} pixel(s) changed alpha; use --allow-alpha-change'
        )
    if failures:
        raise ContractViolationError(' | '.join(failures), report=report)

    data = json.dumps(candidate, ensure_ascii=False, indent=2, allow_nan=False) + '\n'
    publish({out: data.encode('utf-8')}, force=force, portable=portable)
    return {**report, 'output': str(out)}


_PATCH_DSL_SYNTAX_HINT = (
    'Use semicolon-separated op:args=value directives: '
    'pal:SYM=RRGGBB|null; px:x,y=SYM; rect:x,y,w,h=SYM; '
    'row:y[@hash4]=str; sub:x,y=r0/r1; swap:OLD=NEW.'
)
_PATCH_DSL_COPY_FIX = '--patch-dsl "pal:C=4CE8FF; sub:0,0=CC/CC; swap:a=C"'


def _patch_dsl_error(message, *, copy_fix=_PATCH_DSL_COPY_FIX):
    return PixelArtError(
        message,
        fix_hint=_PATCH_DSL_SYNTAX_HINT,
        error_code='INVALID_PATCH_DSL',
        copy_fix=copy_fix,
    )


def _parse_dsl_color_value(raw_val, *, context):
    token = raw_val.strip()
    if token.lower() in ('null', 'none'):
        return None
    color(token)
    cleaned = token.lstrip('#').upper()
    return f'#{cleaned}'


def _parse_dsl_int(raw_val, name, minimum=0):
    try:
        val = int(raw_val.strip())
    except ValueError as exc:
        raise PixelArtError(
            f'patch-dsl: {name} must be an integer, got {raw_val!r}'
        ) from exc
    if val < minimum:
        raise PixelArtError(f'patch-dsl: {name} must be >= {minimum}, got {val}')
    return val


def parse_patch_dsl_for_grid(dsl_text, spec, *, regions=None):
    """Translate quote-free --patch-dsl statements into a standard patch_grid payload."""
    if not isinstance(dsl_text, str) or not dsl_text.strip():
        raise PixelArtError('patch-dsl: DSL payload is empty')
    if not isinstance(spec, dict) or spec.get('kind') != 'grid':
        raise PixelArtError('patch-dsl: source must be a JSON v1 kind: grid spec')
    raw_rows = spec.get('rows') or []
    if spec.get('rle'):
        raw_rows = decode_rle_rows(raw_rows)
    if not raw_rows or not all(isinstance(r, str) for r in raw_rows):
        raise PixelArtError(
            'patch-dsl: source rows must be a non-empty list of strings'
        )
    working = [list(r) for r in raw_rows]
    height = len(working)
    width = len(working[0])

    palette_add = {}
    region_edits = []
    row_edits = []

    statements = [part.strip() for part in dsl_text.split(';') if part.strip()]
    if not statements:
        raise _patch_dsl_error('patch-dsl: DSL payload contains no statements')

    for stmt in statements:
        if ':' not in stmt or '=' not in stmt:
            raise _patch_dsl_error(
                f'patch-dsl: invalid statement {stmt!r}; expected op:args=value'
            )
        op, rest = stmt.split(':', 1)
        op = op.strip().lower()
        if '=' not in rest:
            raise _patch_dsl_error(
                f'patch-dsl: invalid statement {stmt!r}; missing "=" separator'
            )
        lhs, rhs = rest.split('=', 1)
        lhs = lhs.strip()

        if op == 'pal':
            if len(lhs) != 1:
                raise PixelArtError(
                    f'patch-dsl: pal symbol {lhs!r} must be 1 character'
                )
            palette_add[lhs] = _parse_dsl_color_value(rhs, context='pal')
        elif op == 'px':
            coords = lhs.split(',')
            if len(coords) != 2:
                raise PixelArtError(f'patch-dsl: px expects x,y=SYM, got {stmt!r}')
            x = _parse_dsl_int(coords[0], 'px.x', 0)
            y = _parse_dsl_int(coords[1], 'px.y', 0)
            if len(rhs) != 1:
                raise PixelArtError(f'patch-dsl: px symbol {rhs!r} must be 1 character')
            region_edits.append({'x': x, 'y': y, 'rows': [rhs]})
            if 0 <= x < width and 0 <= y < height:
                working[y][x] = rhs
        elif op == 'rect':
            coords = lhs.split(',')
            if len(coords) != 4:
                raise PixelArtError(
                    f'patch-dsl: rect expects x,y,w,h=SYM, got {stmt!r}'
                )
            x = _parse_dsl_int(coords[0], 'rect.x', 0)
            y = _parse_dsl_int(coords[1], 'rect.y', 0)
            w = _parse_dsl_int(coords[2], 'rect.w', 1)
            h = _parse_dsl_int(coords[3], 'rect.h', 1)
            if len(rhs) != 1:
                raise PixelArtError(
                    f'patch-dsl: rect symbol {rhs!r} must be 1 character'
                )
            rect_rows = [rhs * w] * h
            region_edits.append({'x': x, 'y': y, 'rows': rect_rows})
            for dy in range(h):
                for dx in range(w):
                    if 0 <= x + dx < width and 0 <= y + dy < height:
                        working[y + dy][x + dx] = rhs
        elif op == 'row':
            expect_hash = None
            if '@' in lhs:
                y_part, expect_hash = lhs.split('@', 1)
                expect_hash = expect_hash.strip()
            else:
                y_part = lhs
            y = _parse_dsl_int(y_part, 'row.y', 0)
            entry = {'y': y, 'row': rhs}
            if expect_hash:
                entry['expect_hash'] = expect_hash
            row_edits.append(entry)
            if 0 <= y < height and len(rhs) == width:
                working[y] = list(rhs)
        elif op == 'sub':
            coords = lhs.split(',')
            if len(coords) != 2:
                raise PixelArtError(
                    f'patch-dsl: sub expects x,y=r0/r1/..., got {stmt!r}'
                )
            x = _parse_dsl_int(coords[0], 'sub.x', 0)
            y = _parse_dsl_int(coords[1], 'sub.y', 0)
            sub_rows = rhs.split('/')
            if not sub_rows or any(not r for r in sub_rows):
                raise PixelArtError(
                    f'patch-dsl: sub rows must be non-empty in {stmt!r}'
                )
            region_edits.append({'x': x, 'y': y, 'rows': sub_rows})
            for dy, rtext in enumerate(sub_rows):
                for dx, ch in enumerate(rtext):
                    if 0 <= x + dx < width and 0 <= y + dy < height:
                        working[y + dy][x + dx] = ch
        elif op == 'swap':
            if len(lhs) != 1 or len(rhs) != 1:
                raise PixelArtError(
                    f'patch-dsl: swap expects single-character OLD=NEW, got {stmt!r}'
                )
            old_sym, new_sym = lhs, rhs
            if regions:
                for rx, ry, rw, rh in regions:
                    x0 = max(0, rx)
                    y0 = max(0, ry)
                    x1 = min(width, rx + rw)
                    y1 = min(height, ry + rh)
                    if x0 >= x1 or y0 >= y1:
                        continue
                    sub_rows = []
                    for yy in range(y0, y1):
                        row_chars = [
                            new_sym if working[yy][xx] == old_sym else working[yy][xx]
                            for xx in range(x0, x1)
                        ]
                        working[yy][x0:x1] = row_chars
                        sub_rows.append(''.join(row_chars))
                    region_edits.append({'x': x0, 'y': y0, 'rows': sub_rows})
            else:
                changed_any = False
                for yy in range(height):
                    if old_sym in working[yy]:
                        working[yy] = [
                            new_sym if ch == old_sym else ch for ch in working[yy]
                        ]
                        row_edits.append({'y': yy, 'row': ''.join(working[yy])})
                        changed_any = True
                if not changed_any and not region_edits and not row_edits:
                    row_edits.append({'y': 0, 'row': ''.join(working[0])})
        else:
            raise _patch_dsl_error(
                f'patch-dsl: unknown directive {op!r}; expected pal, px, rect, row, sub or swap'
            )

    payload = {}
    if palette_add:
        payload['palette_add'] = palette_add
    if region_edits:
        payload['region_edits'] = region_edits
    if row_edits:
        payload['row_edits'] = row_edits
    return payload


def parse_patch_dsl_for_draw(dsl_text, spec, base_sha256, *, regions=None):
    """Translate quote-free --patch-dsl statements into a standard patch_draw payload."""
    if not isinstance(dsl_text, str) or not dsl_text.strip():
        raise PixelArtError('patch-dsl: DSL payload is empty')
    if not isinstance(spec, dict) or spec.get('kind') != 'draw':
        raise PixelArtError('patch-dsl: source must be a JSON v1 kind: draw spec')
    spec_palette = dict(spec.get('palette') or {})
    dsl_palette = {}

    def _resolve_draw_color(sym):
        if sym in dsl_palette:
            return dsl_palette[sym]
        if sym in spec_palette:
            return sym
        if sym.lower() in ('null', 'none'):
            return None
        return _parse_dsl_color_value(sym, context='draw')

    def _row_to_rects(x0, y0, row_text):
        ops_out = []
        i = 0
        n = len(row_text)
        while i < n:
            ch = row_text[i]
            j = i + 1
            while j < n and row_text[j] == ch:
                j += 1
            ops_out.append(
                {
                    'op': 'rect',
                    'x': x0 + i,
                    'y': y0,
                    'w': j - i,
                    'h': 1,
                    'color': _resolve_draw_color(ch),
                }
            )
            i = j
        return ops_out

    statements = [part.strip() for part in dsl_text.split(';') if part.strip()]
    if not statements:
        raise _patch_dsl_error('patch-dsl: DSL payload contains no statements')

    ops = deepcopy(spec.get('operations') or [])
    replaced_all = False
    new_ops = []

    for stmt in statements:
        if ':' not in stmt or '=' not in stmt:
            raise _patch_dsl_error(
                f'patch-dsl: invalid statement {stmt!r}; expected op:args=value'
            )
        op, rest = stmt.split(':', 1)
        op = op.strip().lower()
        if '=' not in rest:
            raise _patch_dsl_error(
                f'patch-dsl: invalid statement {stmt!r}; missing "=" separator'
            )
        lhs, rhs = rest.split('=', 1)
        lhs = lhs.strip()

        if op == 'pal':
            if not lhs:
                raise PixelArtError(
                    f'patch-dsl: pal symbol must be non-empty in {stmt!r}'
                )
            dsl_palette[lhs] = _parse_dsl_color_value(rhs, context='pal')
        elif op == 'px':
            coords = lhs.split(',')
            if len(coords) != 2:
                raise PixelArtError(f'patch-dsl: px expects x,y=SYM, got {stmt!r}')
            x = _parse_dsl_int(coords[0], 'px.x', 0)
            y = _parse_dsl_int(coords[1], 'px.y', 0)
            new_ops.append(
                {
                    'op': 'rect',
                    'x': x,
                    'y': y,
                    'w': 1,
                    'h': 1,
                    'color': _resolve_draw_color(rhs.strip()),
                }
            )
        elif op == 'rect':
            coords = lhs.split(',')
            if len(coords) != 4:
                raise PixelArtError(
                    f'patch-dsl: rect expects x,y,w,h=SYM, got {stmt!r}'
                )
            x = _parse_dsl_int(coords[0], 'rect.x', 0)
            y = _parse_dsl_int(coords[1], 'rect.y', 0)
            w = _parse_dsl_int(coords[2], 'rect.w', 1)
            h = _parse_dsl_int(coords[3], 'rect.h', 1)
            new_ops.append(
                {
                    'op': 'rect',
                    'x': x,
                    'y': y,
                    'w': w,
                    'h': h,
                    'color': _resolve_draw_color(rhs.strip()),
                }
            )
        elif op == 'row':
            y_part = lhs.split('@', 1)[0]
            y = _parse_dsl_int(y_part, 'row.y', 0)
            new_ops.extend(_row_to_rects(0, y, rhs))
        elif op == 'sub':
            coords = lhs.split(',')
            if len(coords) != 2:
                raise PixelArtError(
                    f'patch-dsl: sub expects x,y=r0/r1/..., got {stmt!r}'
                )
            x = _parse_dsl_int(coords[0], 'sub.x', 0)
            y = _parse_dsl_int(coords[1], 'sub.y', 0)
            sub_rows = rhs.split('/')
            if not sub_rows or any(not r for r in sub_rows):
                raise PixelArtError(
                    f'patch-dsl: sub rows must be non-empty in {stmt!r}'
                )
            for dy, rtext in enumerate(sub_rows):
                new_ops.extend(_row_to_rects(x, y + dy, rtext))
        elif op == 'swap':
            old_col = _resolve_draw_color(lhs)
            new_col = _resolve_draw_color(rhs.strip())
            old_rgba = color(
                spec_palette[old_col] if old_col in spec_palette else old_col
            )
            for item in ops:
                if 'color' in item:
                    cur = item['color']
                    cur_rgba = color(spec_palette[cur] if cur in spec_palette else cur)
                    if cur == old_col or cur_rgba == old_rgba:
                        item['color'] = new_col
                        replaced_all = True
            for item in new_ops:
                if 'color' in item:
                    cur = item['color']
                    cur_rgba = color(spec_palette[cur] if cur in spec_palette else cur)
                    if cur == old_col or cur_rgba == old_rgba:
                        item['color'] = new_col
        else:
            raise PixelArtError(
                f'patch-dsl: unknown directive {op!r}; expected pal, px, rect, row, sub or swap'
            )

    if replaced_all:
        return {
            'version': 1,
            'base_sha256': base_sha256,
            'at': 0,
            'remove': len(spec.get('operations') or []),
            'insert': ops + new_ops,
        }
    return {
        'version': 1,
        'base_sha256': base_sha256,
        'at': len(spec.get('operations') or []),
        'remove': 0,
        'insert': new_ops,
    }


def _row_hash4(row_text):
    return hashlib.sha256(row_text.encode('utf-8')).hexdigest()[:4]


def _evaluate_inline_contract(facts, contract_opts):
    """Evaluate inline render/patch-grid contract flags against analyze_advisory facts."""
    failures = []
    max_colors = contract_opts.get('max_colors')
    if max_colors is not None and facts['unique_visible_rgba_colors'] > max_colors:
        failures.append(
            f'unique_visible_rgba_colors={facts["unique_visible_rgba_colors"]} exceeds --max-colors {max_colors}'
        )
    if contract_opts.get('binary_alpha') and facts['semi_transparent_pixels'] > 0:
        failures.append(
            f'semi_transparent_pixels={facts["semi_transparent_pixels"]} violates --binary-alpha'
        )
    if contract_opts.get('single_component') and facts['components_8conn_count'] != 1:
        failures.append(
            f'components_8conn_count={facts["components_8conn_count"]} violates --single-component'
        )
    if contract_opts.get('no_isolated') and facts['isolated_pixels_4conn'] > 0:
        failures.append(
            f'isolated_pixels_4conn={facts["isolated_pixels_4conn"]} violates --no-isolated'
        )
    if (
        contract_opts.get('x_silhouette_symmetric')
        and not facts['x_silhouette_symmetric']
    ):
        failures.append(
            'x_silhouette_symmetric=false violates --x-silhouette-symmetric'
        )
    return {'passed': not failures, 'failures': failures}


def patch_grid(
    source,
    patch_path,
    out,
    *,
    regions=None,
    allow_alpha_change=False,
    force=False,
    portable=False,
    render_out=None,
    preview_out=None,
    preview_background='checker',
    scale=8,
    contract_opts=None,
):
    """Apply atomic region_edits/row_edits to a grid JSON v1 spec with boundary rollback & optional folded render."""
    import string

    require_pillow()
    source_path = Path(source)
    out = _resolved_path(out)
    outputs = [out]
    inputs = [source_path, Path(patch_path)]
    if render_out is not None:
        render_out = _resolved_path(render_out)
        outputs.append(render_out)
    if preview_out is not None:
        preview_out = _resolved_path(preview_out)
        outputs.append(preview_out)
    for target in outputs:
        _check_input_alias(target, _path_key(target), inputs)

    raw_source = source_path.read_bytes()
    source_sha = _sha256_bytes(raw_source)
    spec = parse_json(
        raw_source.decode('utf-8-sig'), parse_constant=_reject_json_constant
    )
    if (
        not isinstance(spec, dict)
        or spec.get('version') != 1
        or spec.get('kind') != 'grid'
    ):
        raise PixelArtError(
            'patch-grid: source must be a JSON v1 kind: grid spec',
            hint_doc='references/formats.md',
        )
    raw_rows = spec.get('rows') or []
    if spec.get('rle'):
        rows = decode_rle_rows(raw_rows)
    else:
        rows = list(raw_rows)
    if not rows or not all(isinstance(r, str) for r in rows):
        raise PixelArtError(
            'patch-grid: source rows must be a non-empty list of strings'
        )
    height = len(rows)
    width = len(rows[0])
    if any(len(r) != width for r in rows):
        raise PixelArtError('patch-grid: source rows have inconsistent lengths')

    patch = parse_json(
        Path(patch_path).read_text(encoding='utf-8-sig'),
        parse_constant=_reject_json_constant,
    )
    if not isinstance(patch, dict):
        raise PixelArtError('patch-grid: patch must be a JSON object')

    palette = dict(spec.get('palette') or {})
    palette_add = patch.get('palette_add')
    if palette_add is not None:
        if not isinstance(palette_add, dict):
            raise PixelArtError('patch-grid: palette_add must be a JSON object')
        unused_pool = [
            c
            for c in string.ascii_uppercase + string.ascii_lowercase + string.digits
            if c not in palette
        ]
        for sym, val in palette_add.items():
            if not isinstance(sym, str) or len(sym) != 1:
                raise PixelArtError(
                    f'patch-grid: palette_add key {sym!r} must be a 1-char symbol'
                )
            if sym in palette:
                existing_rgba = None if palette[sym] is None else color(palette[sym])
                incoming_rgba = None if val is None else color(val)
                if existing_rgba != incoming_rgba:
                    suggested = unused_pool[0] if unused_pool else None
                    raise PixelArtError(
                        f'patch-grid: rolled_back=true palette_add symbol {sym!r} already exists in palette '
                        f'({palette[sym]!r}); pick an unused 1-char symbol from {unused_pool[:8]} '
                        'so existing pixels outside your edit region are not recolored.',
                        fix_hint=f'Pick an unused 1-char symbol from {unused_pool[:8]} in palette_add.',
                        error_code='PALETTE_KEY_COLLISION',
                        copy_fix={'palette_add': {suggested: val}}
                        if suggested
                        else None,
                    )
            palette[sym] = val

    grid_rows = [list(r) for r in rows]
    applied_regions = 0
    applied_rows = 0

    for idx, redit in enumerate(patch.get('region_edits') or []):
        if not isinstance(redit, dict):
            raise PixelArtError(f'patch-grid: region_edits[{idx}] must be an object')
        rx = integer(redit.get('x'), f'region_edits[{idx}].x', 0)
        ry = integer(redit.get('y'), f'region_edits[{idx}].y', 0)
        erows = redit.get('rows')
        if (
            not isinstance(erows, list)
            or not erows
            or not all(isinstance(r, str) for r in erows)
        ):
            raise PixelArtError(
                f'patch-grid: region_edits[{idx}].rows must be a non-empty list of strings'
            )
        rw = len(erows[0])
        rh = len(erows)
        if any(len(r) != rw for r in erows):
            raise PixelArtError(
                f'patch-grid: region_edits[{idx}].rows must all have equal length'
            )
        if rx + rw > width or ry + rh > height:
            raise PixelArtError(
                f'patch-grid: region_edits[{idx}] ({rx},{ry},{rw},{rh}) exceeds canvas {width}x{height}'
            )
        expect_rows = redit.get('expect_rows')
        if expect_rows is not None:
            if not isinstance(expect_rows, list) or len(expect_rows) != rh:
                raise PixelArtError(
                    f'patch-grid: region_edits[{idx}].expect_rows height mismatch'
                )
            for dy in range(rh):
                actual_slice = ''.join(grid_rows[ry + dy][rx : rx + rw])
                if actual_slice != expect_rows[dy]:
                    raise PixelArtError(
                        f'patch-grid: rolled_back=true expect_rows mismatch at y={ry + dy}: '
                        f'expected {expect_rows[dy]!r}, found {actual_slice!r}',
                        fix_hint='Re-read the current target region before building region_edits.',
                    )
        for dy, rtext in enumerate(erows):
            for dx, ch in enumerate(rtext):
                if ch not in palette:
                    raise PixelArtError(
                        f'patch-grid: rolled_back=true unknown symbol {ch!r} at ({rx + dx},{ry + dy}); '
                        f'valid palette keys: {sorted(palette.keys())}',
                        fix_hint='Add missing symbol to palette_add or use an existing palette key.',
                    )
                grid_rows[ry + dy][rx + dx] = ch
        applied_regions += 1

    for idx, row_edit in enumerate(patch.get('row_edits') or []):
        if not isinstance(row_edit, dict):
            raise PixelArtError(f'patch-grid: row_edits[{idx}] must be an object')
        ry = integer(row_edit.get('y'), f'row_edits[{idx}].y', 0)
        if ry >= height:
            raise PixelArtError(
                f'patch-grid: row_edits[{idx}].y={ry} exceeds height {height}'
            )
        rtext = row_edit.get('row')
        if not isinstance(rtext, str) or len(rtext) != width:
            raise PixelArtError(
                f'patch-grid: row_edits[{idx}].row must be a string of length {width}'
            )
        exp_hash = row_edit.get('expect_hash')
        if exp_hash is not None:
            cur_hash = _row_hash4(''.join(grid_rows[ry]))
            if str(exp_hash).lower() != cur_hash:
                raise PixelArtError(
                    f'patch-grid: rolled_back=true expect_hash mismatch at y={ry}: '
                    f'expected {exp_hash!r}, current {cur_hash!r}',
                    fix_hint='Re-run inspect --grid --row-hashes to obtain current row hashes.',
                )
        for dx, ch in enumerate(rtext):
            if ch not in palette:
                raise PixelArtError(
                    f'patch-grid: rolled_back=true unknown symbol {ch!r} at ({dx},{ry}); '
                    f'valid palette keys: {sorted(palette.keys())}',
                    fix_hint='Add missing symbol to palette_add or use an existing palette key.',
                )
            grid_rows[ry][dx] = ch
        applied_rows += 1

    if applied_regions == 0 and applied_rows == 0:
        raise PixelArtError(
            'patch-grid: declare at least one entry in region_edits or row_edits'
        )

    candidate = {k: v for k, v in spec.items() if k != 'rle'}
    candidate['palette'] = palette
    candidate['rows'] = [''.join(r) for r in grid_rows]
    original_image = render(spec)
    edited_image = render(candidate)

    changed_inside = None
    changed_outside = None
    if regions:
        boundary = verify_edit(edited_image, original_image, regions=regions)
        changed_rgba_pixels = boundary['changed_rgba_pixels']
        changed_inside = boundary['changed_inside']
        changed_outside = boundary['changed_outside']
        alpha_changed_pixels = _alpha_diff_stats(original_image, edited_image)[
            'alpha_changed_pixels'
        ]
        if not boundary['valid']:
            orig_raw = original_image.convert('RGBA').tobytes()
            edit_raw = edited_image.convert('RGBA').tobytes()
            bad_coords = []
            for y in range(height):
                for x in range(width):
                    off = (y * width + x) * 4
                    if orig_raw[off : off + 4] != edit_raw[off : off + 4] and not any(
                        rx <= x < rx + rw and ry <= y < ry + rh
                        for rx, ry, rw, rh in regions
                    ):
                        bad_coords.append([x, y])
                        if len(bad_coords) >= 3:
                            break
                if len(bad_coords) >= 3:
                    break
            raise ContractViolationError(
                f'patch-grid: rolled_back=true edit boundary violated: {boundary["changed_outside"]} pixel(s) '
                f'outside allowed region(s); sample_violations={bad_coords}',
                report=boundary,
                fix_hint='Keep all region_edits coordinates/sizes strictly inside --allow-region.',
            )
        if alpha_changed_pixels and not allow_alpha_change:
            raise ContractViolationError(
                f'patch-grid: rolled_back=true alpha lock violated: {alpha_changed_pixels} pixel(s) changed alpha; pass --allow-alpha-change if intended',
                fix_hint='Keep alpha unchanged or pass --allow-alpha-change if silhouette changes are intended.',
            )
    else:
        orig_raw = original_image.convert('RGBA').tobytes()
        edit_raw = edited_image.convert('RGBA').tobytes()
        changed_rgba_pixels = sum(
            1
            for i in range(0, len(orig_raw), 4)
            if orig_raw[i : i + 4] != edit_raw[i : i + 4]
        )
        alpha_changed_pixels = _alpha_diff_stats(original_image, edited_image)[
            'alpha_changed_pixels'
        ]

    out_bytes = (
        json.dumps(candidate, ensure_ascii=False, indent=2, allow_nan=False) + '\n'
    ).encode('utf-8')
    output_sha = _sha256_bytes(out_bytes)
    artifacts = {out: out_bytes}
    facts = analyze_advisory(edited_image)
    metadata = layout_record(edited_image)
    if render_out is not None:
        artifacts[render_out] = edited_image
    preview_img = None
    if preview_out is not None:
        preview_img = make_preview(
            edited_image,
            scale,
            None if preview_background == 'transparent' else preview_background,
        )
        artifacts[preview_out] = preview_img
    publish(artifacts, force=force, portable=portable)

    result = {
        'status': 'ok',
        'rolled_back': False,
        'base_sha256': source_sha,
        'output_sha256': output_sha,
        'output': str(out),
        'applied_regions': applied_regions,
        'applied_rows': applied_rows,
        'changed_rgba_pixels': changed_rgba_pixels,
        'changed_pixels': changed_rgba_pixels,
        'alpha_changed_pixels': alpha_changed_pixels,
        **metadata,
        'advisory': dict(facts),
    }
    if changed_inside is not None:
        result['changed_inside'] = changed_inside
        result['changed_outside'] = changed_outside
    if render_out is not None:
        result['render_output'] = str(render_out)
    if preview_img is not None:
        result['preview_output'] = str(preview_out)
        result['preview_size'] = list(preview_img.size)
        result['preview_background'] = preview_background
    if contract_opts and any(
        contract_opts.get(k) is not None and contract_opts.get(k) is not False
        for k in (
            'max_colors',
            'binary_alpha',
            'single_component',
            'no_isolated',
            'x_silhouette_symmetric',
        )
    ):
        result['contract'] = _evaluate_inline_contract(facts, contract_opts)
    return result


def _apply_png_patch(base_image, patch_spec, *, regions=None, mask=None):
    """Apply explicit pixel/rect patches inside declared regions/mask with preflight checks."""
    if not isinstance(patch_spec, dict) or not isinstance(patch_spec.get('ops'), list):
        raise PixelArtError('patch: expected a JSON object with an "ops" list')
    rgba = base_image.convert('RGBA')
    width, height = rgba.size
    allowed = _allowed_mask((width, height), regions, mask, 'patch')
    perm = allowed.tobytes()
    raw = bytearray(rgba.tobytes())
    orig = bytes(raw)

    rejected = []
    noop_ops = 0
    applied_pixels = 0

    for idx, op in enumerate(patch_spec['ops']):
        if not isinstance(op, dict):
            raise PixelArtError(f'patch.ops[{idx}]: expected an operation object')
        kind = op.get('op', 'pixel')
        rgba_val = bytes(color(op.get('color')))
        coords = []
        if kind == 'pixel':
            x, y = op.get('x'), op.get('y')
            if type(x) is not int or type(y) is not int:
                raise PixelArtError(f'patch.ops[{idx}]: pixel requires integer x and y')
            coords = [(x, y)]
        elif kind == 'points':
            pts = op.get('points')
            if not isinstance(pts, list) or not pts:
                raise PixelArtError(
                    f'patch.ops[{idx}]: points requires a non-empty list'
                )
            for p in pts:
                if (
                    not isinstance(p, (list, tuple))
                    or len(p) != 2
                    or type(p[0]) is not int
                    or type(p[1]) is not int
                ):
                    raise PixelArtError(f'patch.ops[{idx}]: invalid point {p!r}')
                coords.append((p[0], p[1]))
        elif kind == 'rect':
            x, y, w, h = _box(
                [op.get('x'), op.get('y'), op.get('w'), op.get('h')],
                (width, height),
                f'patch.ops[{idx}]',
            )
            coords = [(cx, cy) for cy in range(y, y + h) for cx in range(x, x + w)]
        else:
            raise PixelArtError(
                f'patch.ops[{idx}]: unsupported op {kind!r}; use pixel, points or rect'
            )

        op_changed = 0
        for cx, cy in coords:
            if not (0 <= cx < width and 0 <= cy < height):
                rejected.append(
                    {'op_index': idx, 'coord': [cx, cy], 'reason': 'out_of_bounds'}
                )
                continue
            if not perm[cy * width + cx]:
                rejected.append(
                    {
                        'op_index': idx,
                        'coord': [cx, cy],
                        'reason': 'outside_allowed_scope',
                    }
                )
                continue
            off = (cy * width + cx) * 4
            if raw[off : off + 4] != rgba_val:
                raw[off : off + 4] = rgba_val
                op_changed += 1
                applied_pixels += 1
        if op_changed == 0 and not rejected:
            noop_ops += 1

    if rejected:
        raise ContractViolationError(
            f'patch preflight rejected {len(rejected)} pixel write(s) outside allowed bounds/mask '
            f'(first: {rejected[0]})',
            report={'rejected': rejected[:32], 'rejected_count': len(rejected)},
        )

    candidate = Image.frombytes('RGBA', (width, height), bytes(raw))
    changed_total = _count_rgba_diff(rgba, candidate)
    return candidate, {
        'applied_pixel_writes': applied_pixels,
        'changed_rgba_pixels': changed_total,
        'noop_ops': noop_ops,
        'rejected_count': 0,
    }


def compile_shared_grid_states(spec):
    """Validate and compile a shared-grid-states spec into standard JSON v1 grid specs."""
    if not isinstance(spec, dict) or spec.get('kind') != 'shared-grid-states':
        raise PixelArtError('shared-grid-states: expected kind="shared-grid-states"')
    rows = spec.get('rows')
    if (
        not isinstance(rows, list)
        or not rows
        or not all(isinstance(r, str) and r for r in rows)
    ):
        raise PixelArtError(
            'shared-grid-states: rows must be a non-empty list of equal-length strings'
        )
    width = len(rows[0])
    if any(len(r) != width for r in rows):
        raise PixelArtError('shared-grid-states: all rows must have identical width')
    dimensions((width, len(rows)))

    base_palette = spec.get('base_palette', {})
    if not isinstance(base_palette, dict):
        raise PixelArtError('shared-grid-states: base_palette must be an object')
    states = spec.get('states')
    if not isinstance(states, dict) or not states:
        raise PixelArtError('shared-grid-states: states must be a non-empty object')
    _validate_state_names(states, 'shared-grid-states')
    allow_alpha_diff = bool(spec.get('allow_alpha_diff', False))

    used_symbols = sorted({ch for row in rows for ch in row})
    if len(used_symbols) > 88:
        raise PixelArtError(
            f'shared-grid-states: {len(used_symbols)} symbols exceeds safe ASCII grid limit (88); '
            'use --mode state-set or independent JSON v1 specs instead'
        )

    compiled = {}
    symbol_alphas = {}
    for state_name, overrides in states.items():
        if not isinstance(overrides, dict):
            raise PixelArtError(
                f'shared-grid-states: state {state_name!r} palette must be an object'
            )
        merged_palette = {**base_palette, **overrides}
        missing = [sym for sym in used_symbols if sym not in merged_palette]
        if missing:
            raise PixelArtError(
                f'shared-grid-states: state {state_name!r} missing palette symbol(s): {missing}'
            )
        for sym in used_symbols:
            rgba = color(merged_palette[sym])
            alpha = rgba[3]
            if sym not in symbol_alphas:
                symbol_alphas[sym] = (state_name, alpha)
            elif not allow_alpha_diff and symbol_alphas[sym][1] != alpha:
                first_state, first_alpha = symbol_alphas[sym]
                raise ContractViolationError(
                    f'shared-grid-states preflight: symbol {sym!r} alpha changed '
                    f'({first_state}={first_alpha} -> {state_name}={alpha}); '
                    'for geometry/alpha changes use --mode state-set instead of relaxing shared-grid alpha lock',
                    report={
                        'symbol': sym,
                        'first_state': first_state,
                        'first_alpha': first_alpha,
                        'conflict_state': state_name,
                        'conflict_alpha': alpha,
                    },
                )
        compiled[state_name] = {
            'version': 1,
            'kind': 'grid',
            'size': [width, len(rows)],
            'palette': {sym: merged_palette[sym] for sym in used_symbols},
            'rows': list(rows),
        }

    warnings = []
    if len(used_symbols) > 24:
        warnings.append(
            f'shared-grid-states uses {len(used_symbols)} symbols (>24); consider --mode state-set for complex texture divergence.'
        )
    return compiled, {
        'used_symbols': len(used_symbols),
        'allow_alpha_diff': allow_alpha_diff,
        'warnings': warnings,
    }


def compile_state_set(spec, *, disabled_patches=None):
    """Compile a thin semantic state-set IR to standard JSON v1 specs + rendered images.

    Order of operations per state (invariant):
    1. Apply enabled patches in declared order (supporting local rollback via enabled=false or --disable-patch).
    2. Apply region_recolor after patches so recolor covers patched geometry consistently.
    3. Verify per-region allow_alpha_delta against base image.
    """
    if not isinstance(spec, dict) or spec.get('kind') != 'state-set':
        raise PixelArtError('state-set: expected kind="state-set"')
    base_spec = spec.get('base')
    if not isinstance(base_spec, dict):
        raise PixelArtError('state-set: base must be a valid JSON v1 spec')
    base_img = render(base_spec).convert('RGBA')
    width, height = base_img.size

    regions_decl = spec.get('regions', {})
    if not isinstance(regions_decl, dict):
        raise PixelArtError(
            'state-set: regions must be a mapping of name -> [x, y, w, h]'
        )
    validated_regions = {}
    for rname, rect in regions_decl.items():
        validated_regions[rname] = list(
            _box(rect, (width, height), f'state-set.regions.{rname}')
        )

    states = spec.get('states')
    if not isinstance(states, dict) or not states:
        raise PixelArtError('state-set: states must be a non-empty object')
    _validate_state_names(states, 'state-set')

    disabled_set = set(disabled_patches or [])
    compiled_specs = {}
    rendered_images = {}
    state_reports = {}

    for state_name, state_cfg in states.items():
        if not isinstance(state_cfg, dict):
            raise PixelArtError(f'state-set: state {state_name!r} must be an object')
        img = base_img.copy()
        applied_patch_ids = []
        skipped_patch_ids = []

        # Step 1: Patches first
        for pidx, patch in enumerate(state_cfg.get('patches', [])):
            if not isinstance(patch, dict):
                raise PixelArtError(
                    f'state-set.{state_name}.patches[{pidx}]: expected object'
                )
            pid = str(patch.get('id', f'patch_{pidx}'))
            if patch.get('enabled', True) is False or pid in disabled_set:
                skipped_patch_ids.append(pid)
                continue
            rname = patch.get('region')
            if rname is not None:
                if rname not in validated_regions:
                    raise PixelArtError(
                        f'state-set.{state_name}.patches[{pidx}]: unknown region {rname!r}'
                    )
                scope = [validated_regions[rname]]
            else:
                scope = [[0, 0, width, height]]
            img, _ = _apply_png_patch(img, {'ops': patch.get('ops', [])}, regions=scope)
            applied_patch_ids.append(pid)

        # Recolor patched pixels along with the original pixels in each region.
        for ridx, rc in enumerate(state_cfg.get('region_recolor', [])):
            if not isinstance(rc, dict):
                raise PixelArtError(
                    f'state-set.{state_name}.region_recolor[{ridx}]: expected object'
                )
            rnames = rc.get('regions') or ([rc['region']] if 'region' in rc else None)
            if rnames is None:
                scope = [[0, 0, width, height]]
            else:
                scope = []
                for rn in rnames:
                    if rn not in validated_regions:
                        raise PixelArtError(
                            f'state-set.{state_name}.region_recolor[{ridx}]: unknown region {rn!r}'
                        )
                    scope.append(validated_regions[rn])
            mapping = rc.get('map')
            if not mapping:
                raise PixelArtError(
                    f'state-set.{state_name}.region_recolor[{ridx}]: map is required'
                )
            img, _ = recolor_image(img, mapping, regions=scope)

        # Step 3: Per-region alpha delta contract
        alpha_decl = state_cfg.get('allow_alpha_delta', [])
        if alpha_decl is True:
            alpha_scope = 'all'
        elif alpha_decl is False or alpha_decl is None:
            alpha_scope = []
        elif isinstance(alpha_decl, list):
            alpha_scope = []
            for rn in alpha_decl:
                if rn not in validated_regions:
                    raise PixelArtError(
                        f'state-set.{state_name}.allow_alpha_delta: unknown region {rn!r}'
                    )
                alpha_scope.append(validated_regions[rn])
        else:
            raise PixelArtError(
                f'state-set.{state_name}.allow_alpha_delta: expected list of region names or boolean'
            )

        alpha_stats = _alpha_diff_stats(base_img, img, allowed_regions=alpha_scope)
        if alpha_stats['alpha_changed_outside'] > 0:
            raise ContractViolationError(
                f'state-set contract failed for state {state_name!r}: '
                f'{alpha_stats["alpha_changed_outside"]} alpha change(s) outside declared allow_alpha_delta '
                f'regions {alpha_decl!r} (samples: {alpha_stats["outside_samples"][:5]})',
                report={'state': state_name, **alpha_stats},
            )

        # Compile to standard JSON v1 so user can always fall back to pixel_art.py render
        v1_spec = image_to_spec(img)
        if render(v1_spec).tobytes() != img.tobytes():
            raise PixelArtError(
                f'state-set: compiled JSON v1 for state {state_name!r} failed exact RGBA rebuild'
            )

        diff_count = _count_rgba_diff(base_img, img)
        compiled_specs[state_name] = v1_spec
        rendered_images[state_name] = img
        state_reports[state_name] = {
            'applied_patches': applied_patch_ids,
            'skipped_patches': skipped_patch_ids,
            'changed_rgba_from_base': diff_count,
            'alpha_changed_from_base': alpha_stats['alpha_changed_pixels'],
            'alpha_changed_outside_declared': alpha_stats['alpha_changed_outside'],
            'rgba_sha256': rgba_digest(img),
        }

    return compiled_specs, rendered_images, state_reports


def _pack_zip_bytes(file_map):
    """Build deterministic ZIP bytes and verify CRC immediately."""
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        for rel_name in sorted(file_map):
            info = zipfile.ZipInfo(rel_name, date_time=ZIP_TIMESTAMP)
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(
                info, file_map[rel_name], compress_type=zipfile.ZIP_DEFLATED
            )
    data = buffer.getvalue()
    with zipfile.ZipFile(BytesIO(data), 'r') as verify_arc:
        bad = verify_arc.testzip()
        if bad is not None:
            raise PixelArtError(
                f'toolkit: ZIP CRC verification failed on member {bad!r}'
            )
    return data


def _rebuild_guide(mode, primary_cmd, *, primary_note=None):
    note = f'{primary_note}\n\n' if primary_note else ''
    return (
        f'# Rebuild Guide ({mode})\n\n'
        'This bundle contains the editable source(s), delivered RGBA PNG(s), '
        '1x and integer nearest-neighbor previews, and SHA-256 manifest.\n\n'
        '## Verify & Independently Rebuild with Toolkit\n\n'
        '```text\n'
        'python "<skill>/scripts/recipes/asset_toolkit.py" rebuild --input . --out-dir rebuilt-check\n'
        '```\n\n'
        '## Native Core Fallback (Zero Toolkit Lock-In)\n\n'
        f'{note}'
        f'```text\n{primary_cmd}\n```\n'
    ).encode('utf-8')


def deliver_asset(
    source,
    out_dir,
    *,
    mode='auto',
    metadata=None,
    baseline=None,
    allow_regions=None,
    mask=None,
    recolor_path=None,
    patch_path=None,
    allow_alpha_change=False,
    replace_cell_name=None,
    replacement_path=None,
    disabled_patches=None,
    contract_path=None,
    scale=4,
    background='checker',
    pack_zip=None,
    extra_files=None,
    force=False,
    portable=False,
):
    """Execute end-to-end delivery for any supported source mode with 3-tier verification."""
    require_pillow()
    source = Path(source)
    out_dir = Path(out_dir)
    integer(scale, 'scale', 1)
    if background != 'checker':
        color(background)
    if mode not in SUPPORTED_MODES:
        raise PixelArtError(
            f'toolkit: unsupported mode {mode!r}; choose from {SUPPORTED_MODES}'
        )

    input_paths = [source]
    input_paths.extend(
        path
        for path in (
            baseline,
            metadata,
            mask,
            recolor_path,
            patch_path,
            replacement_path,
            contract_path,
            *(extra_files or []),
        )
        if path is not None
    )

    resolved_mode = (
        detect_source_mode(source, metadata=metadata) if mode == 'auto' else mode
    )
    contract = read_json(contract_path) if contract_path is not None else None

    files = {}
    required_checks = {
        'pillow_compatible': True,
        'rgba_8bit': True,
        'rebuild_verified': False,
    }
    contract_checks = {'passed': True, 'failures': [], 'details': {}}
    advisory_report = {}
    manifest = {
        'toolkit_version': TOOLKIT_VERSION,
        'mode': resolved_mode,
        'source_name': source.name,
        'outputs': {},
    }

    if resolved_mode == 'grid':
        spec = read_json(source)
        if not isinstance(spec, dict) or spec.get('kind') not in ('grid', 'draw'):
            raise PixelArtError('grid mode: expected a JSON v1 grid or draw spec')
        image = render(spec).convert('RGBA')
        _check_preview_scale(image.size, scale)
        # Independent rebuild check
        rebuilt = render(json.loads(json.dumps(spec))).convert('RGBA')
        if rebuilt.tobytes() != image.tobytes():
            raise PixelArtError('grid mode: independent rebuild mismatch')
        required_checks['rebuild_verified'] = True
        passed, failures, cdet = check_declared_contract(image, contract)
        contract_checks = {'passed': passed, 'failures': failures, 'details': cdet}
        if not passed:
            raise ContractViolationError('; '.join(failures), report=contract_checks)
        advisory_report = analyze_advisory(image)
        files['asset.json'] = encoded(spec)
        files['asset.png'] = encoded(image)
        files['native.png'] = encoded(make_preview(image, 1, background))
        files['nearest.png'] = encoded(make_preview(image, scale, background))
        files['REBUILD.md'] = _rebuild_guide(
            'grid',
            'python "<skill>/scripts/pixel_art.py" render --spec asset.json --out rebuilt.png',
        )
        manifest['rgba_sha256'] = {'asset.png': rgba_digest(image)}

    elif resolved_mode == 'png-native':
        opened = _read_static_png(source)
        meta_val = read_json(metadata) if metadata is not None else None
        merged_layout, _ = merge_layout(opened, metadata=meta_val)
        if 'atlas' in merged_layout:
            raise PixelArtError(
                'png-native: named atlas metadata detected; use --mode atlas to preserve cell names'
            )
        src_rgba = opened.convert('RGBA')
        _check_preview_scale(src_rgba.size, scale)
        mask_img = _read_static_png(mask) if mask is not None else None

        edited = False
        edit_report = {}
        base_img = (
            _read_static_png(baseline).convert('RGBA')
            if baseline is not None
            else src_rgba
        )
        candidate = src_rgba

        if recolor_path is not None and patch_path is not None:
            raise PixelArtError(
                'png-native: choose either --recolor or --patch per step, not both'
            )
        if recolor_path is not None:
            mapping = read_json(recolor_path)
            candidate, edit_report = recolor_image(
                src_rgba, mapping, regions=allow_regions, mask=mask_img
            )
            edited = True
        elif patch_path is not None:
            patch_spec = read_json(patch_path)
            candidate, edit_report = _apply_png_patch(
                src_rgba, patch_spec, regions=allow_regions, mask=mask_img
            )
            edited = True
        elif baseline is not None:
            edited = True

        # Boundary & alpha contract check whenever edited or baseline provided
        contract_failures = []
        contract_details = {'edit_operation': edit_report or None}
        if edited:
            if allow_regions or mask_img is not None:
                vrep = verify_edit(
                    candidate, base_img, regions=allow_regions, mask=mask_img
                )
                contract_details['boundary'] = vrep
                if not vrep['valid']:
                    contract_failures.append(
                        f'edit boundary violated: {vrep["changed_outside"]} RGBA pixel(s) changed outside '
                        f'allowed region/mask (bbox={vrep["outside_bbox"]}, samples={vrep["outside_samples"][:5]})'
                    )
            alpha_stats = _alpha_diff_stats(base_img, candidate)
            contract_details['alpha'] = alpha_stats
            if not allow_alpha_change and alpha_stats['alpha_changed_pixels'] > 0:
                contract_failures.append(
                    f'alpha lock violated: {alpha_stats["alpha_changed_pixels"]} pixel(s) changed alpha; '
                    'pass --allow-alpha-change if contour/transparency changes are intended'
                )

        c_ok, c_fail, c_det = check_declared_contract(candidate, contract)
        contract_failures.extend(c_fail)
        contract_details['declared_contract'] = c_det
        contract_checks = {
            'passed': len(contract_failures) == 0,
            'failures': contract_failures,
            'details': contract_details,
        }
        if not contract_checks['passed']:
            raise ContractViolationError(
                '; '.join(contract_failures), report=contract_checks
            )

        # PNG-native round-trip check (encode -> decode RGBA exact match, no JSON grid forced!)
        png_bytes = encoded(candidate)
        with Image.open(BytesIO(png_bytes), formats=('PNG',)) as rt:
            if rt.convert('RGBA').tobytes() != candidate.tobytes():
                raise PixelArtError('png-native: PNG encode/decode RGBA mismatch')
        required_checks['rebuild_verified'] = True
        advisory_report = analyze_advisory(candidate)
        advisory_report['png_native_note'] = (
            'Bare PNG does not store atlas cell names or layers; keep sidecar layout.json or project.json if structural semantics are required.'
        )

        files['asset.png'] = png_bytes
        files['native.png'] = encoded(make_preview(candidate, 1, background))
        files['nearest.png'] = encoded(make_preview(candidate, scale, background))
        if edited:
            files['baseline.png'] = encoded(base_img)
            files['edit-diff.png'] = encoded(
                make_preview(_make_diff_image(base_img, candidate), scale, '172033')
            )
        if metadata is not None:
            files['sidecar-metadata.json'] = encoded(meta_val)
        verify_command = (
            'python "<skill>/scripts/recipes/asset_toolkit.py" verify --image asset.png'
        )
        if edited:
            verify_command += ' --baseline baseline.png'
            if allow_alpha_change:
                verify_command += ' --allow-alpha-change'
            for region in allow_regions or []:
                verify_command += ' --allow-region ' + ' '.join(
                    str(value) for value in region
                )
            if mask is not None:
                files['edit-mask.png'] = Path(mask).read_bytes()
                verify_command += ' --mask edit-mask.png'
            if allow_regions or mask is not None:
                verify_note = (
                    'This compares asset.png with baseline.png and checks that edits stay within '
                    'the declared region or the bundled edit mask.'
                )
            else:
                verify_note = (
                    'This compares asset.png with baseline.png and enforces the alpha-change '
                    'contract. No spatial edit boundary was declared.'
                )
        else:
            verify_note = (
                'This checks the delivered PNG. Pixel comparison requires a baseline.'
            )
        if contract_path is not None:
            files['contract.json'] = json.dumps(
                contract, ensure_ascii=False, indent=2
            ).encode('utf-8')
            verify_command += ' --contract contract.json'
            verify_note += ' This also checks the bundled structure contract.'
        files['REBUILD.md'] = _rebuild_guide(
            'png-native', verify_command, primary_note=verify_note
        )
        manifest['rgba_sha256'] = {'asset.png': rgba_digest(candidate)}
        manifest['edited'] = edited

    elif resolved_mode == 'shared-grid-states':
        raw_spec = read_json(source)
        compiled, info = compile_shared_grid_states(raw_spec)
        labeled = []
        state_hashes = {}
        state_advisories = {}
        contract_failures = []
        for sname, v1_spec in compiled.items():
            img = render(v1_spec).convert('RGBA')
            _check_preview_scale(img.size, scale)
            rebuilt = render(json.loads(json.dumps(v1_spec))).convert('RGBA')
            if rebuilt.tobytes() != img.tobytes():
                raise PixelArtError(
                    f'shared-grid-states: state {sname!r} rebuild mismatch'
                )
            c_ok, c_fail, _ = check_declared_contract(img, contract)
            if not c_ok:
                contract_failures.extend([f'{sname}: {msg}' for msg in c_fail])
            files[f'specs/{sname}.json'] = encoded(v1_spec)
            files[f'states/{sname}.png'] = encoded(img)
            state_hashes[f'states/{sname}.png'] = rgba_digest(img)
            state_advisories[sname] = analyze_advisory(img)
            labeled.append((sname, img))

        if contract_failures:
            raise ContractViolationError(
                '; '.join(contract_failures), report={'failures': contract_failures}
            )

        required_checks['rebuild_verified'] = True
        contract_checks = {'passed': True, 'failures': [], 'details': info}
        advisory_report = {
            'states': state_advisories,
            'compiler_warnings': info['warnings'],
        }
        files['source-shared.json'] = encoded(raw_spec)
        files['comparison-1x.png'] = encoded(_make_strip(labeled, 1, background))
        files['comparison-nearest.png'] = encoded(
            _make_strip(labeled, scale, background)
        )
        files['REBUILD.md'] = _rebuild_guide(
            'shared-grid-states',
            'python "<skill>/scripts/pixel_art.py" render --spec specs/<state>.json --out rebuilt-<state>.png',
        )
        manifest['states'] = list(compiled.keys())
        manifest['rgba_sha256'] = state_hashes

    elif resolved_mode == 'state-set':
        raw_spec = read_json(source)
        compiled, rendered, sreports = compile_state_set(
            raw_spec, disabled_patches=disabled_patches
        )
        labeled = []
        state_hashes = {}
        state_advisories = {}
        contract_failures = []
        for sname, v1_spec in compiled.items():
            img = rendered[sname]
            _check_preview_scale(img.size, scale)
            rebuilt = render(json.loads(json.dumps(v1_spec))).convert('RGBA')
            if rebuilt.tobytes() != img.tobytes():
                raise PixelArtError(f'state-set: state {sname!r} rebuild mismatch')
            c_ok, c_fail, _ = check_declared_contract(img, contract)
            if not c_ok:
                contract_failures.extend([f'{sname}: {msg}' for msg in c_fail])
            files[f'specs/{sname}.json'] = encoded(v1_spec)
            files[f'states/{sname}.png'] = encoded(img)
            state_hashes[f'states/{sname}.png'] = rgba_digest(img)
            state_advisories[sname] = analyze_advisory(img)
            labeled.append((sname, img))

        if contract_failures:
            raise ContractViolationError(
                '; '.join(contract_failures), report={'failures': contract_failures}
            )

        required_checks['rebuild_verified'] = True
        contract_checks = {'passed': True, 'failures': [], 'details': sreports}
        advisory_report = {'states': state_advisories}
        files['source-states.json'] = encoded(raw_spec)
        files['comparison-1x.png'] = encoded(_make_strip(labeled, 1, background))
        files['comparison-nearest.png'] = encoded(
            _make_strip(labeled, scale, background)
        )
        files['REBUILD.md'] = _rebuild_guide(
            'state-set',
            'python "<skill>/scripts/pixel_art.py" render --spec specs/<state>.json --out rebuilt-<state>.png',
        )
        manifest['states'] = list(compiled.keys())
        manifest['disabled_patches'] = sorted(disabled_patches or [])
        manifest['rgba_sha256'] = state_hashes

    elif resolved_mode == 'atlas':
        if source.suffix.lower() == '.png':
            opened = _read_static_png(source)
            meta_val = read_json(metadata) if metadata is not None else None
            merged_layout, _ = merge_layout(opened, metadata=meta_val)
            if 'atlas' not in merged_layout:
                raise PixelArtError(
                    'atlas mode: PNG lacks named atlas metadata; pass --metadata <layout.json> '
                    '(a bare PNG does not carry missing cell names)'
                )
            atlas_spec = image_to_spec(opened, metadata=meta_val)
        else:
            atlas_spec = read_json(source)
            if not isinstance(atlas_spec, dict) or atlas_spec.get('kind') != 'atlas':
                raise PixelArtError(
                    'atlas mode: expected a JSON v1 atlas spec or PNG + layout metadata'
                )

        before_img = render(atlas_spec).convert('RGBA')
        final_spec = atlas_spec
        replace_report = None
        if replace_cell_name is not None:
            if replacement_path is None:
                raise PixelArtError(
                    'atlas mode: --replace-cell requires --replacement <spec.json>'
                )
            rep_spec = read_json(replacement_path)
            final_spec = replace_cell(atlas_spec, replace_cell_name, rep_spec)
            after_img = render(final_spec).convert('RGBA')
            layout_after = layout_record(after_img)
            cell_entry = next(
                c
                for c in layout_after['atlas']['cells']
                if c['name'] == replace_cell_name
            )
            if 'rect' in cell_entry:
                cell_rect = cell_entry['rect']
            elif 'x' in cell_entry:
                cell_rect = [
                    cell_entry['x'],
                    cell_entry['y'],
                    cell_entry['w'],
                    cell_entry['h'],
                ]
            else:
                cell_w, cell_h = layout_after['atlas']['cell_size']
                cell_rect = [cell_entry['at'][0], cell_entry['at'][1], cell_w, cell_h]
            vrep = verify_edit(after_img, before_img, regions=[cell_rect])
            if not vrep['valid']:
                raise ContractViolationError(
                    f'atlas replace-cell violated cell boundary: {vrep["changed_outside"]} outside pixel(s)',
                    report=vrep,
                )
            replace_report = {
                'cell': replace_cell_name,
                'cell_rect': cell_rect,
                'verify': vrep,
            }
        else:
            after_img = before_img

        _check_preview_scale(after_img.size, scale)
        rebuilt = render(json.loads(json.dumps(final_spec))).convert('RGBA')
        if rebuilt.tobytes() != after_img.tobytes():
            raise PixelArtError('atlas mode: independent rebuild mismatch')
        layout_after = layout_record(after_img)
        cell_names = [c['name'] for c in layout_after['atlas']['cells']]
        c_ok, c_fail, c_det = check_declared_contract(after_img, contract)
        if not c_ok:
            raise ContractViolationError(
                '; '.join(c_fail), report={'failures': c_fail, 'details': c_det}
            )

        required_checks['rebuild_verified'] = True
        contract_checks = {
            'passed': True,
            'failures': [],
            'details': {
                'cell_names': cell_names,
                'replace_cell': replace_report,
                'declared_contract': c_det,
            },
        }
        advisory_report = analyze_advisory(after_img)
        files['atlas.json'] = encoded(final_spec)
        files['asset.png'] = encoded(after_img)
        files['layout.json'] = encoded(layout_after)
        files['native.png'] = encoded(make_preview(after_img, 1, background))
        files['nearest.png'] = encoded(make_preview(after_img, scale, background))
        if replace_report is not None:
            files['edit-diff.png'] = encoded(
                make_preview(_make_diff_image(before_img, after_img), scale, '172033')
            )
        files['REBUILD.md'] = _rebuild_guide(
            'atlas',
            'python "<skill>/scripts/pixel_art.py" render --spec atlas.json --out rebuilt.png --metadata rebuilt-layout.json',
        )
        manifest['cell_names'] = cell_names
        manifest['rgba_sha256'] = {'asset.png': rgba_digest(after_img)}

    elif resolved_mode == 'assembly':
        project, sources, layer_paths = load_project(source)
        input_paths.extend(layer_paths)
        assembled, asm_report = assemble(project, sources)
        _check_preview_scale(assembled.size, scale)
        seams_img = seam_sheet(assembled, asm_report)

        # Build self-contained relocatable layers/ directory preserving layer names & files
        relocated_project = deepcopy(project)
        name_map = {}
        used_rel = set()
        for part in relocated_project['parts']:
            orig_rel = part['image']
            if orig_rel not in name_map:
                safe_name = Path(orig_rel).name
                while safe_name in used_rel:
                    safe_name = 'layer_' + safe_name
                used_rel.add(safe_name)
                name_map[orig_rel] = safe_name
                files[f'layers/{safe_name}'] = encoded(sources[orig_rel])
            part['image'] = name_map[orig_rel]
        files['layers/project.json'] = encoded(relocated_project)

        # Independent rebuild from relocated project & layer bytes
        rebuilt_sources = {
            safe: Image.open(BytesIO(files[f'layers/{safe}'])).convert('RGBA')
            for safe in name_map.values()
        }
        rebuilt_img, _ = assemble(relocated_project, rebuilt_sources)
        if rebuilt_img.tobytes() != assembled.tobytes():
            raise PixelArtError('assembly mode: independent relocated rebuild mismatch')

        c_ok, c_fail, c_det = check_declared_contract(assembled, contract)
        if not c_ok:
            raise ContractViolationError(
                '; '.join(c_fail), report={'failures': c_fail, 'details': c_det}
            )

        required_checks['rebuild_verified'] = True
        contract_checks = {
            'passed': True,
            'failures': [],
            'details': {
                'part_names': [p['name'] for p in relocated_project['parts']],
                'layer_files': sorted(name_map.values()),
                'seam_count': asm_report['seam_count'],
                'declared_contract': c_det,
            },
        }
        advisory_report = analyze_advisory(assembled)
        files['asset.png'] = encoded(assembled)
        files['assembly-report.json'] = encoded(asm_report)
        files['seams.png'] = encoded(seams_img)
        files['native.png'] = encoded(make_preview(assembled, 1, background))
        files['nearest.png'] = encoded(make_preview(assembled, scale, background))
        files['REBUILD.md'] = _rebuild_guide(
            'assembly',
            'python "<skill>/scripts/pixel_art.py" assemble --project layers/project.json --out rebuilt.png --seams rebuilt-seams.png',
        )
        manifest['part_names'] = [p['name'] for p in relocated_project['parts']]
        manifest['layer_files'] = sorted(name_map.values())
        manifest['rgba_sha256'] = {'asset.png': rgba_digest(assembled)}

    # Optional extra files (e.g., PLAN.md, brief, notes)
    for extra in extra_files or []:
        epath = Path(extra)
        if not epath.is_file():
            raise PixelArtError(f'toolkit: --extra-file not found: {epath}')
        dest_key = f'extras/{epath.name}'
        if dest_key in files:
            raise PixelArtError(f'toolkit: duplicate extra file name: {epath.name}')
        files[dest_key] = epath.read_bytes()

    report = {
        'version': 1,
        'toolkit_version': TOOLKIT_VERSION,
        'mode': resolved_mode,
        'tiers': {
            'required': required_checks,
            'contract': contract_checks,
            'advisory': advisory_report,
        },
    }
    files['report.json'] = encoded(report)

    # Finalize manifest with SHA-256 of every file (excluding manifest.json itself)
    manifest['files_sha256'] = {
        name: _sha256_bytes(data) for name, data in sorted(files.items())
    }
    files['manifest.json'] = encoded(manifest)

    zip_out = Path(pack_zip) if pack_zip is not None else None
    artifacts = _publication_artifacts(out_dir, files, zip_out, input_paths)

    publish(artifacts, force=force, portable=portable)
    return {
        'mode': resolved_mode,
        'out_dir': str(out_dir.resolve()),
        'files': sorted(files.keys()),
        'zip': str(zip_out.resolve()) if zip_out is not None else None,
        'tiers': report['tiers'],
    }


def rebuild_and_verify(bundle_input, out_dir, *, force=False, portable=False):
    """Unpack (if ZIP), verify CRC & SHA-256 manifest, and independently rebuild delivered PNG(s)."""
    require_pillow()
    bundle_input = Path(bundle_input)
    out_dir = Path(out_dir)
    if not bundle_input.exists():
        raise PixelArtError(f'rebuild: input not found: {bundle_input}')

    with tempfile.TemporaryDirectory(prefix='pixelart_rebuild_') as tmp:
        work_root = Path(tmp)
        crc_ok = None
        if bundle_input.is_file() and bundle_input.suffix.lower() == '.zip':
            with zipfile.ZipFile(bundle_input, 'r') as archive:
                bad = archive.testzip()
                if bad is not None:
                    raise PixelArtError(f'rebuild: ZIP CRC failure at {bad!r}')
                crc_ok = True
                for member in archive.namelist():
                    dest = (work_root / member).resolve()
                    if not dest.is_relative_to(work_root.resolve()):
                        raise PixelArtError(
                            f'rebuild: unsafe archive member path {member!r}'
                        )
                archive.extractall(work_root)
            source_dir = work_root
        elif bundle_input.is_dir():
            source_dir = bundle_input
        else:
            raise PixelArtError(
                f'rebuild: expected a delivery directory or .zip bundle: {bundle_input}'
            )

        manifest_path = source_dir / 'manifest.json'
        if not manifest_path.is_file():
            raise PixelArtError(f'rebuild: missing manifest.json in {bundle_input}')
        manifest = read_json(manifest_path)

        # Verify every listed file's SHA-256
        for rel, expected_hash in manifest.get('files_sha256', {}).items():
            fpath = (source_dir / rel).resolve()
            if not fpath.is_relative_to(source_dir.resolve()) or not fpath.is_file():
                raise PixelArtError(f'rebuild: missing manifest member {rel!r}')
            actual_hash = _sha256_bytes(fpath.read_bytes())
            if actual_hash != expected_hash:
                raise PixelArtError(f'rebuild: SHA-256 mismatch for {rel!r}')

        mode = manifest.get('mode')
        rebuilt_artifacts = {}
        verified_targets = []

        if mode == 'grid':
            rebuilt = render(read_json(source_dir / 'asset.json')).convert('RGBA')
            delivered = _read_static_png(source_dir / 'asset.png').convert('RGBA')
            if rebuilt.tobytes() != delivered.tobytes():
                raise PixelArtError('rebuild: grid asset.png mismatch')
            rebuilt_artifacts[out_dir / 'asset.png'] = encoded(rebuilt)
            verified_targets.append('asset.png')

        elif mode == 'png-native':
            delivered = _read_static_png(source_dir / 'asset.png').convert('RGBA')
            expected_rgba = manifest['rgba_sha256']['asset.png']
            if rgba_digest(delivered) != expected_rgba:
                raise PixelArtError('rebuild: png-native RGBA digest mismatch')
            rebuilt_artifacts[out_dir / 'asset.png'] = encoded(delivered)
            verified_targets.append('asset.png')

        elif mode in ('shared-grid-states', 'state-set'):
            for sname in manifest.get('states', []):
                rebuilt = render(read_json(source_dir / f'specs/{sname}.json')).convert(
                    'RGBA'
                )
                delivered = _read_static_png(
                    source_dir / f'states/{sname}.png'
                ).convert('RGBA')
                if rebuilt.tobytes() != delivered.tobytes():
                    raise PixelArtError(f'rebuild: state {sname!r} PNG mismatch')
                rebuilt_artifacts[out_dir / f'states/{sname}.png'] = encoded(rebuilt)
                verified_targets.append(f'states/{sname}.png')

        elif mode == 'atlas':
            rebuilt = render(read_json(source_dir / 'atlas.json')).convert('RGBA')
            delivered = _read_static_png(source_dir / 'asset.png').convert('RGBA')
            if rebuilt.tobytes() != delivered.tobytes():
                raise PixelArtError('rebuild: atlas asset.png mismatch')
            layout_data = read_json(source_dir / 'layout.json')
            rebuilt_layout = layout_record(rebuilt)
            if [c['name'] for c in rebuilt_layout['atlas']['cells']] != manifest.get(
                'cell_names'
            ):
                raise PixelArtError(
                    'rebuild: atlas cell names did not survive round-trip'
                )
            if [c['name'] for c in layout_data['atlas']['cells']] != manifest.get(
                'cell_names'
            ):
                raise PixelArtError('rebuild: layout.json cell names mismatch')
            rebuilt_artifacts[out_dir / 'asset.png'] = encoded(rebuilt)
            rebuilt_artifacts[out_dir / 'layout.json'] = encoded(rebuilt_layout)
            verified_targets.append('asset.png')

        elif mode == 'assembly':
            project, sources, _ = load_project(source_dir / 'layers/project.json')
            rebuilt, _ = assemble(project, sources)
            delivered = _read_static_png(source_dir / 'asset.png').convert('RGBA')
            if rebuilt.tobytes() != delivered.tobytes():
                raise PixelArtError('rebuild: assembly asset.png mismatch')
            if [p['name'] for p in project['parts']] != manifest.get('part_names'):
                raise PixelArtError(
                    'rebuild: assembly part names did not survive round-trip'
                )
            rebuilt_artifacts[out_dir / 'asset.png'] = encoded(rebuilt)
            verified_targets.append('asset.png')

        else:
            raise PixelArtError(f'rebuild: unknown manifest mode {mode!r}')

        summary = {
            'verified': True,
            'mode': mode,
            'crc_checked': crc_ok,
            'manifest_files_checked': len(manifest.get('files_sha256', {})),
            'rebuilt_targets': verified_targets,
            'preserved_cell_names': manifest.get('cell_names'),
            'preserved_part_names': manifest.get('part_names'),
            'preserved_layer_files': manifest.get('layer_files'),
        }
        rebuilt_artifacts[out_dir / 'rebuild-verification.json'] = encoded(summary)
        publish(rebuilt_artifacts, force=force, portable=portable)
        return summary
