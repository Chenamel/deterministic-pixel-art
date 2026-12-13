"""Single-turn Batch Parameter Exploration & Deterministic Top-K Contact Sheet Builder.

Generates up to 32 deterministic pixel-art variants from a `scene-ir` JSON / `.pdl`
base file or an `sdf_organic` preset + a parameter grid JSON, scores each variant on
structural & aesthetic metrics (no isolated specks, no 2x2 double outlines, single
connected component, effective fill ratio, foreground-background contrast, palette
utilization), disqualifies structural violations, and compiles Top-K (default 4)
into a single labeled (A / B / C / D) 1x + 6x nearest-neighbor Contact Sheet PNG
plus a ranked JSON report with full JSON v1 spec paths.

Zero external dependencies beyond Python 3.10+ stdlib and Pillow.
"""
from __future__ import annotations

import sys

if __name__ == '__main__':
    sys.dont_write_bytecode = True

import argparse
from collections import deque
import copy
from itertools import product
import json
import os
from pathlib import Path
import time
from typing import Any

from PIL import Image, ImageDraw, ImageFont

_RECIPES_DIR = Path(__file__).resolve().parent
_REPO_ROOT = _RECIPES_DIR.parent
_RUNTIME_DIR = (
    _REPO_ROOT if (_REPO_ROOT / 'pixelart').is_dir() else (_REPO_ROOT / 'src')
)
if str(_RECIPES_DIR) not in sys.path:
    sys.path.insert(0, str(_RECIPES_DIR))
if (_RUNTIME_DIR / 'pixelart').is_dir() and str(_RUNTIME_DIR) not in sys.path:
    sys.path.insert(0, str(_RUNTIME_DIR))

from pixelart.core import PixelArtError, color as parse_color

MAX_VARIANTS_HARD_LIMIT = 32
_LABELS = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'
_PART_COMMON_FIELDS = frozenset({
    'outline', 'fill', 'fill2', 'hollow', 'mirror', 'step',
    'x', 'y', 'w', 'h', 'dx', 'dy', 'offset_x', 'offset_y', 'z', 'visible',
})
_SDF_DEFAULT_OUTLINE = {
    'rpg_tree': '#141b24',
    'boulder': '#1d202b',
    'slime': '#142338',
}


def expand_param_grid(
    grid: dict[str, Any],
    *,
    max_variants: int = MAX_VARIANTS_HARD_LIMIT,
    truncate: bool = False,
) -> list[dict[str, Any]]:
    """Expand a parameter grid JSON dict into a deterministic list of parameter combos."""
    if not isinstance(grid, dict) or not grid:
        raise PixelArtError('explore: parameter grid must be a non-empty JSON object')
    if max_variants < 1 or max_variants > MAX_VARIANTS_HARD_LIMIT:
        raise PixelArtError(
            f'explore: --max-variants must be in 1..{MAX_VARIANTS_HARD_LIMIT}, got {max_variants}'
        )
    keys = list(grid.keys())
    value_lists: list[list[Any]] = []
    total = 1
    for k in keys:
        vals = grid[k]
        if not isinstance(vals, list):
            vals = [vals]
        if not vals:
            raise PixelArtError(f'explore: parameter {k!r} has an empty value list')
        value_lists.append(vals)
        total *= len(vals)

    if total > max_variants and not truncate:
        raise PixelArtError(
            f'explore: parameter grid produces {total} variants, exceeding limit {max_variants} '
            '(reduce grid dimensions or pass --truncate)'
        )

    combos: list[dict[str, Any]] = []
    for combo in product(*value_lists):
        combos.append(dict(zip(keys, combo)))
        if len(combos) >= max_variants:
            break
    return combos


def _apply_template_text(raw_text: str, params: dict[str, Any]) -> str:
    text = raw_text
    for k, v in params.items():
        placeholder = '{' + str(k) + '}'
        if placeholder in text:
            text = text.replace(placeholder, str(v))
    return text


def apply_ir_params(ir: dict[str, Any], params: dict[str, Any]) -> dict[str, Any]:
    """Apply a parameter combination onto a deep copy of a scene-ir dict."""
    out = copy.deepcopy(ir)
    palette = out.setdefault('palette', {})
    parts = out.get('parts') or []
    parts_by_name = {
        p['name']: p for p in parts if isinstance(p, dict) and isinstance(p.get('name'), str)
    }

    for key, val in params.items():
        if key in ('bg', 'background'):
            out['background'] = val
            continue
        if key == 'mirror':
            out['mirror'] = val
            continue
        if key.startswith('pal.') or key.startswith('palette.'):
            pkey = key.split('.', 1)[1]
            palette[pkey] = val
            continue
        if key.startswith('part.'):
            rest = key[5:]
            if '.' not in rest:
                raise PixelArtError(f'explore: invalid part parameter {key!r}; expected part.<name>.<field>')
            pname, pfield = rest.split('.', 1)
            if pname not in parts_by_name:
                raise PixelArtError(f'explore: unknown part {pname!r} in parameter {key!r}')
            parts_by_name[pname][pfield] = val
            continue

        # Direct palette key hit (e.g. "outline" when palette defines "outline")
        if key in palette:
            palette[key] = val
            continue

        # Shorthand "<part_name>_<field>" (e.g. "roof_h" -> part "roof", field "h")
        matched_part = False
        if '_' in key:
            for pname, part in sorted(parts_by_name.items(), key=lambda kv: -len(kv[0])):
                prefix = pname + '_'
                if key.startswith(prefix):
                    pfield = key[len(prefix):]
                    if pfield:
                        part[pfield] = val
                        matched_part = True
                        break
        if matched_part:
            continue

        # Common part field broadcast (e.g. "outline": "#181425" updates outlined parts)
        if key in _PART_COMMON_FIELDS:
            targeted = [p for p in parts if isinstance(p, dict) and key in p]
            if targeted:
                for p in targeted:
                    p[key] = val
            elif parts:
                for p in parts:
                    if isinstance(p, dict):
                        p[key] = val
            continue

        # Fallback: set top-level key if present, else add to palette
        if key in out:
            out[key] = val
        else:
            palette[key] = val

    return out


def _recolor_outline_in_result(
    img: Image.Image,
    spec: dict[str, Any],
    old_hex: str,
    new_hex: str,
) -> tuple[Image.Image, dict[str, Any]]:
    old_rgba = parse_color(old_hex)
    new_rgba = parse_color(new_hex)
    if old_rgba == new_rgba:
        return img, spec
    rgba = img.convert('RGBA')
    w, h = rgba.size
    raw = bytearray(rgba.tobytes())
    old_bytes = bytes(old_rgba)
    new_bytes = bytes(new_rgba)
    for i in range(0, len(raw), 4):
        if raw[i : i + 4] == old_bytes:
            raw[i : i + 4] = new_bytes
    new_img = Image.frombytes('RGBA', (w, h), bytes(raw))
    new_spec = copy.deepcopy(spec)
    pal = new_spec.get('palette')
    if isinstance(pal, dict):
        for sym, cval in list(pal.items()):
            if cval is not None and parse_color(cval) == old_rgba:
                r, g, b, a = new_rgba
                pal[sym] = f'#{r:02x}{g:02x}{b:02x}' if a == 255 else f'#{r:02x}{g:02x}{b:02x}{a:02x}'
    return new_img, new_spec


def generate_variant_from_ir(
    raw_text: str,
    fmt: str,
    params: dict[str, Any],
) -> tuple[Image.Image, dict[str, Any]]:
    import scene_ir

    templated = _apply_template_text(raw_text, params)
    ir = scene_ir.load_ir(templated, fmt=fmt)
    modified = apply_ir_params(ir, params)
    compiled = scene_ir.compile_scene_ir(modified, output_kind='grid')
    return compiled['image'], compiled['spec']


def generate_variant_from_preset(
    preset_name: str,
    params: dict[str, Any],
) -> tuple[Image.Image, dict[str, Any]]:
    import sdf_organic

    if preset_name not in sdf_organic.PRESET_GENERATORS:
        raise PixelArtError(
            f'explore: unknown sdf_organic preset {preset_name!r}; '
            f'expected one of {sorted(sdf_organic.PRESET_GENERATORS)}'
        )
    gen_fn, default_size = sdf_organic.PRESET_GENERATORS[preset_name]
    size = int(params.get('size', default_size))
    seed = int(params.get('seed', 0))
    dither_raw = params.get('dither', True)
    if isinstance(dither_raw, str):
        dither = dither_raw.strip().lower() in ('1', 'true', 'yes', 'on')
    else:
        dither = bool(dither_raw)
    img, spec = gen_fn(size=size, seed=seed, dither=dither)

    outline_override = params.get('outline') or params.get('outline_color')
    if outline_override is not None:
        default_outline = _SDF_DEFAULT_OUTLINE.get(preset_name, '#1a1c2c')
        img, spec = _recolor_outline_in_result(img, spec, default_outline, str(outline_override))
    return img, spec


def _relative_luminance(rgb: tuple[int, int, int]) -> float:
    def _lin(ch: int) -> float:
        s = ch / 255.0
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4

    return 0.2126 * _lin(rgb[0]) + 0.7152 * _lin(rgb[1]) + 0.0722 * _lin(rgb[2])


def _contrast_ratio(rgb_a: tuple[int, int, int], rgb_b: tuple[int, int, int]) -> float:
    la = _relative_luminance(rgb_a)
    lb = _relative_luminance(rgb_b)
    hi, lo = (la, lb) if la >= lb else (lb, la)
    return (hi + 0.05) / (lo + 0.05)


def _count_8_components(alpha_bytes: bytes, w: int, h: int) -> int:
    visited = bytearray(w * h)
    comps = 0
    for y in range(h):
        row_off = y * w
        for x in range(w):
            idx = row_off + x
            if alpha_bytes[idx] == 0 or visited[idx]:
                continue
            comps += 1
            visited[idx] = 1
            q = deque([(x, y)])
            while q:
                cx, cy = q.popleft()
                for dy in (-1, 0, 1):
                    ny = cy + dy
                    if ny < 0 or ny >= h:
                        continue
                    nrow = ny * w
                    for dx in (-1, 0, 1):
                        if dx == 0 and dy == 0:
                            continue
                        nx = cx + dx
                        if 0 <= nx < w:
                            nidx = nrow + nx
                            if alpha_bytes[nidx] > 0 and not visited[nidx]:
                                visited[nidx] = 1
                                q.append((nx, ny))
    return comps


def _count_dark_2x2_blocks(
    w: int, h: int, pixels: list[tuple[int, int, int, int]]
) -> int:
    """Count exact-color dark (max(r,g,b)<=48) opaque 2x2 blocks."""
    count = 0
    for y in range(h - 1):
        row0 = y * w
        row1 = (y + 1) * w
        for x in range(w - 1):
            p00 = pixels[row0 + x]
            if p00[3] == 0 or max(p00[0], p00[1], p00[2]) > 48:
                continue
            if (
                pixels[row0 + x + 1] == p00
                and pixels[row1 + x] == p00
                and pixels[row1 + x + 1] == p00
            ):
                count += 1
    return count


def score_variant(
    img: Image.Image,
    spec: dict[str, Any],
    *,
    ref_bg: tuple[int, int, int] = (20, 24, 36),
) -> dict[str, Any]:
    """Compute deterministic structural + aesthetic score (0..100) and violations."""
    import pixel_repair

    rgba = img.convert('RGBA')
    w, h = rgba.size
    total_px = w * h
    raw = rgba.tobytes()
    pixels = [
        (raw[i], raw[i + 1], raw[i + 2], raw[i + 3])
        for i in range(0, len(raw), 4)
    ]
    alpha_bytes = raw[3::4]

    opaque_pixels = 0
    semi_transparent = 0
    used_colors: set[tuple[int, int, int, int]] = set()
    sum_r = sum_g = sum_b = 0
    for px in pixels:
        a = px[3]
        if a > 0:
            opaque_pixels += 1
            used_colors.add(px)
            sum_r += px[0]
            sum_g += px[1]
            sum_b += px[2]
            if a < 255:
                semi_transparent += 1

    # 1) Isolated 4-connected foreground pixels
    isolated_4 = 0
    for y in range(h):
        row_off = y * w
        for x in range(w):
            idx = row_off + x
            if alpha_bytes[idx] == 0:
                continue
            has_nb = (
                (x > 0 and alpha_bytes[idx - 1] > 0)
                or (x + 1 < w and alpha_bytes[idx + 1] > 0)
                or (y > 0 and alpha_bytes[idx - w] > 0)
                or (y + 1 < h and alpha_bytes[idx + w] > 0)
            )
            if not has_nb:
                isolated_4 += 1

    # 2) Double-outline inner corners + dark 2x2 blocks
    _, inner_corners = pixel_repair._find_double_outline_coords(w, h, pixels, max_coords=16)
    dark_2x2 = _count_dark_2x2_blocks(w, h, pixels)
    double_outline_total = inner_corners + dark_2x2

    # 3) Connected components (8-connected)
    components = _count_8_components(alpha_bytes, w, h)

    # 4) Effective fill ratio
    fill_ratio = opaque_pixels / total_px if total_px else 0.0

    # 5) Foreground-background contrast (WCAG 2.1)
    if opaque_pixels > 0:
        avg_rgb = (
            int(round(sum_r / opaque_pixels)),
            int(round(sum_g / opaque_pixels)),
            int(round(sum_b / opaque_pixels)),
        )
        fg_bg_contrast = _contrast_ratio(avg_rgb, ref_bg)
    else:
        fg_bg_contrast = 1.0

    # 6) Palette utilization
    declared_pal = spec.get('palette') if isinstance(spec, dict) else None
    if isinstance(declared_pal, dict):
        declared_colors = sum(1 for v in declared_pal.values() if v is not None)
    else:
        declared_colors = len(used_colors)
    used_count = len(used_colors)
    palette_util = min(1.0, used_count / declared_colors) if declared_colors > 0 else 0.0

    # Structural violations (hard disqualifiers)
    violations: list[str] = []
    if opaque_pixels == 0:
        violations.append('empty_image')
    if semi_transparent > 0:
        violations.append(f'semi_transparent_pixels={semi_transparent}')
    if isolated_4 > 0:
        violations.append(f'isolated_pixels={isolated_4}')
    if double_outline_total > 0:
        violations.append(
            f'double_outline_blocks={double_outline_total} (inner_corners={inner_corners}, dark_2x2={dark_2x2})'
        )
    if components != 1:
        violations.append(f'connected_components={components}')
    if fill_ratio < 0.03 or fill_ratio > 0.96:
        violations.append(f'fill_ratio_out_of_range={fill_ratio:.3f}')

    # Sub-scores (sum to 100.0)
    s_isolated = max(0.0, 20.0 - isolated_4 * 5.0)
    s_double = max(0.0, 20.0 - double_outline_total * 2.5)
    s_comp = 20.0 if components == 1 else max(0.0, 20.0 - abs(components - 1) * 7.0)

    # Fill ratio: ideal band [0.18, 0.78], peak around 0.45
    if 0.18 <= fill_ratio <= 0.78:
        dist = abs(fill_ratio - 0.45) / 0.33
        s_fill = 15.0 * (1.0 - 0.25 * dist)
    elif fill_ratio < 0.18:
        s_fill = 15.0 * max(0.0, fill_ratio / 0.18) * 0.75
    else:
        s_fill = 15.0 * max(0.0, (1.0 - fill_ratio) / 0.22) * 0.75

    # Contrast: 1.0 -> 0 pts, >= 4.5 -> 15 pts
    s_contrast = 15.0 * min(1.0, max(0.0, (fg_bg_contrast - 1.0) / 3.5))

    # Palette utilization: 0..10 pts (mild penalty above 16 colors for clean pixel economy)
    color_economy = 1.0 if used_count <= 16 else max(0.5, 1.0 - (used_count - 16) * 0.03)
    s_palette = 10.0 * palette_util * color_economy

    total_score = round(s_isolated + s_double + s_comp + s_fill + s_contrast + s_palette, 2)

    return {
        'score': total_score,
        'disqualified': len(violations) > 0,
        'violations': violations,
        'metrics': {
            'size': [w, h],
            'opaque_pixels': opaque_pixels,
            'semi_transparent_pixels': semi_transparent,
            'isolated_pixels': isolated_4,
            'double_outline_blocks': double_outline_total,
            'double_outline_inner_corners': inner_corners,
            'dark_2x2_blocks': dark_2x2,
            'connected_components': components,
            'fill_ratio': round(fill_ratio, 4),
            'fg_bg_contrast': round(fg_bg_contrast, 3),
            'used_colors': used_count,
            'declared_colors': declared_colors,
            'palette_utilization': round(palette_util, 4),
        },
        'subscores': {
            'no_isolated': round(s_isolated, 2),
            'no_double_outline': round(s_double, 2),
            'single_component': round(s_comp, 2),
            'fill_ratio': round(s_fill, 2),
            'fg_bg_contrast': round(s_contrast, 2),
            'palette_utilization': round(s_palette, 2),
        },
    }


def _checker_bg(w: int, h: int, cell: int = 4) -> Image.Image:
    bg = Image.new('RGBA', (w, h), (38, 44, 58, 255))
    draw = ImageDraw.Draw(bg)
    for y in range(0, h, cell):
        for x in range(0, w, cell):
            if ((x // cell) + (y // cell)) % 2 == 1:
                draw.rectangle([x, y, x + cell - 1, y + cell - 1], fill=(50, 58, 74, 255))
    return bg


def _composite_on_bg(img: Image.Image, bg_rgba: tuple[int, int, int, int] | None) -> Image.Image:
    w, h = img.size
    base = _checker_bg(w, h, cell=max(2, min(8, w // 8 or 2))) if bg_rgba is None else Image.new('RGBA', (w, h), bg_rgba)
    base.alpha_composite(img.convert('RGBA'))
    return base


def _format_params_short(params: dict[str, Any], max_len: int = 38) -> str:
    parts = [f'{k}={v}' for k, v in params.items()]
    text = ', '.join(parts)
    return text if len(text) <= max_len else text[: max_len - 3] + '...'


def build_contact_sheet(
    winners: list[dict[str, Any]],
    *,
    scale: int = 6,
    bg_color: str = '#141824',
) -> Image.Image:
    """Compose Top-K winners into one labeled (A / B / C / D) 1x + Nx nearest-neighbor PNG."""
    if not winners:
        raise PixelArtError('explore: cannot build contact sheet with 0 variants')
    if scale < 1 or scale > 16:
        raise PixelArtError(f'explore: --scale must be in 1..16, got {scale}')

    bg_rgba = parse_color(bg_color)
    max_w = max(item['image'].size[0] for item in winners)
    max_h = max(item['image'].size[1] for item in winners)
    scaled_w = max_w * scale
    scaled_h = max_h * scale

    pad = 12
    gap = 12
    header_h = 34
    footer_h = 20
    # Card layout: [1x native] + gap + [scale x nearest]
    card_w = max(220, pad + max_w + gap + scaled_w + pad)
    card_h = header_h + max(max_h + 16, scaled_h) + footer_h + pad

    n = len(winners)
    cols = 2 if n == 4 else min(n, 4)
    rows = (n + cols - 1) // cols

    outer_pad = 16
    title_h = 28
    sheet_w = outer_pad * 2 + cols * card_w + (cols - 1) * gap
    sheet_h = outer_pad * 2 + title_h + rows * card_h + (rows - 1) * gap

    sheet = Image.new('RGBA', (sheet_w, sheet_h), bg_rgba)
    draw = ImageDraw.Draw(sheet)

    try:
        font_title = ImageFont.load_default(size=14)
        font_badge = ImageFont.load_default(size=16)
        font_meta = ImageFont.load_default(size=11)
    except TypeError:
        font_title = font_badge = font_meta = ImageFont.load_default()

    draw.text(
        (outer_pad, outer_pad),
        f'EXPLORE TOP-{n} CONTACT SHEET (1x native + {scale}x nearest)',
        fill=(233, 237, 242, 255),
        font=font_title,
    )

    for idx, item in enumerate(winners):
        label = item['label']
        img = item['image'].convert('RGBA')
        iw, ih = img.size
        col = idx % cols
        row = idx // cols
        cx = outer_pad + col * (card_w + gap)
        cy = outer_pad + title_h + row * (card_h + gap)

        # Card panel background + border
        border_col = (88, 196, 114, 255) if not item['disqualified'] else (224, 110, 82, 255)
        draw.rectangle(
            [cx, cy, cx + card_w - 1, cy + card_h - 1],
            fill=(26, 32, 46, 255),
            outline=border_col,
            width=1,
        )

        # Badge box with big letter A / B / C / D
        badge_w, badge_h = 26, 24
        draw.rectangle(
            [cx + 6, cy + 5, cx + 6 + badge_w, cy + 5 + badge_h],
            fill=border_col,
        )
        draw.text(
            (cx + 13, cy + 7),
            label,
            fill=(16, 20, 28, 255),
            font=font_badge,
        )

        status_tag = 'PASS' if not item['disqualified'] else 'FALLBACK'
        draw.text(
            (cx + 40, cy + 9),
            f'Score {item["score"]:.2f} [{status_tag}]',
            fill=(233, 237, 242, 255),
            font=font_meta,
        )

        # 1x native preview
        nx = cx + pad
        ny = cy + header_h + (scaled_h - ih) // 2
        native_comp = _composite_on_bg(img, None)
        draw.rectangle(
            [nx - 1, ny - 1, nx + iw, ny + ih],
            outline=(110, 124, 150, 255),
            width=1,
        )
        sheet.paste(native_comp, (nx, ny))
        draw.text((nx, ny + ih + 2), '1x', fill=(160, 174, 198, 255), font=font_meta)

        # Nx nearest-neighbor preview
        sx = cx + pad + max_w + gap
        sy = cy + header_h + (scaled_h - ih * scale) // 2
        enlarged = img.resize((iw * scale, ih * scale), resample=Image.Resampling.NEAREST)
        enlarged_comp = _composite_on_bg(enlarged, None)
        draw.rectangle(
            [sx - 1, sy - 1, sx + iw * scale, sy + ih * scale],
            outline=(110, 124, 150, 255),
            width=1,
        )
        sheet.paste(enlarged_comp, (sx, sy))

        # Parameter summary footer
        draw.text(
            (cx + pad, cy + card_h - footer_h + 2),
            _format_params_short(item['params']),
            fill=(186, 198, 218, 255),
            font=font_meta,
        )

    return sheet


def _configure_streams() -> None:
    """Force UTF-8 only on non-TTY redirected streams to avoid GBK TTY garbling."""
    for stream in (sys.stdout, sys.stderr):
        is_tty = bool(hasattr(stream, 'isatty') and stream.isatty())
        if not is_tty and hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8')


def _short_rel_path(path: Path | str | None, *, base_dir: Path | None = None) -> str | None:
    if path is None:
        return None
    target = Path(path).resolve()
    ref = Path.cwd().resolve() if base_dir is None else Path(base_dir).resolve()
    try:
        return os.path.relpath(str(target), str(ref))
    except ValueError:
        return str(target)


def format_text_report(
    winners: list[dict[str, Any]],
    report: dict[str, Any],
) -> str:
    """Build a 0-Vision text report with a structural comparison table and 2x2 value thumbnails."""
    import pixel_repair

    k = report.get('top_k', len(winners))
    total = report.get('total_variants', len(winners))
    qual = report.get('qualified_count', 0)
    lines: list[str] = [
        f'# EXPLORE TEXT REPORT (Top-{k} / {total}, qualified={qual}, report={report.get("report_path")})',
        '',
        '| Label | Score | Status | Iso | DblOut | Comp | Fill | Contrast | PalUtil | Params |',
        '| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |',
    ]
    for item in winners:
        m = item['metrics']
        status = 'PASS' if not item['disqualified'] else 'FALLBACK'
        params_str = _format_params_short(item['params'], max_len=48)
        lines.append(
            f"| {item['label']} | {item['score']:.2f} | {status} | "
            f"{m['isolated_pixels']} | {m['double_outline_blocks']} | {m['connected_components']} | "
            f"{m['fill_ratio']:.3f} | {m['fg_bg_contrast']:.2f} | {m['palette_utilization']:.2f} | "
            f"{params_str} |"
        )

    for idx, item in enumerate(winners):
        status = 'PASS' if not item['disqualified'] else 'FALLBACK'
        img = item['image']
        step = 2 if (img.size[0] >= 4 and img.size[1] >= 4) else 1
        thumb = pixel_repair.render_text_view(
            img,
            mode='value',
            downsample=step,
            legend=(idx == 0),
        )
        lines.append('')
        lines.append(
            f"## Variant {item['label']} (score={item['score']:.2f}, status={status}, "
            f"params={_format_params_short(item['params'], max_len=64)})"
        )
        lines.append(thumb)
    return '\n'.join(lines)


def run_explore(
    *,
    base_path: Path | None = None,
    base_format: str = 'auto',
    preset: str | None = None,
    grid: dict[str, Any],
    out_dir: Path,
    top_k: int = 4,
    max_variants: int = MAX_VARIANTS_HARD_LIMIT,
    truncate: bool = False,
    scale: int = 6,
    bg_color: str = '#141824',
    force: bool = False,
    compact: bool = False,
    text_report: bool = False,
) -> dict[str, Any]:
    """Run deterministic batch parameter exploration, ranking, and Contact Sheet output."""
    t0 = time.perf_counter()
    if (base_path is None) == (preset is None):
        raise PixelArtError('explore: specify exactly one of --base or --preset')
    if top_k < 1 or top_k > len(_LABELS):
        raise PixelArtError(f'explore: --top-k must be in 1..{len(_LABELS)}, got {top_k}')

    out_dir = Path(out_dir).resolve()
    contact_sheet_path = out_dir / 'contact_sheet.png'
    report_path = out_dir / 'report.json'
    if not force and (contact_sheet_path.exists() or report_path.exists()):
        raise PixelArtError(
            f'explore: output already exists in {out_dir}; choose another directory or pass --force'
        )

    combos = expand_param_grid(grid, max_variants=max_variants, truncate=truncate)
    raw_base_text = base_path.read_text(encoding='utf-8-sig') if base_path is not None else None
    ref_bg_rgba = parse_color(bg_color)
    ref_bg_rgb = (ref_bg_rgba[0], ref_bg_rgba[1], ref_bg_rgba[2])

    evaluated: list[dict[str, Any]] = []
    for idx, params in enumerate(combos):
        if raw_base_text is not None:
            img, spec = generate_variant_from_ir(raw_base_text, base_format, params)
        else:
            img, spec = generate_variant_from_preset(str(preset), params)
        scored = score_variant(img, spec, ref_bg=ref_bg_rgb)
        evaluated.append({
            'variant_index': idx,
            'params': params,
            'image': img,
            'spec': spec,
            **scored,
        })

    # Deterministic ranking: qualified first, then highest score, then original combo index
    ranked = sorted(
        evaluated,
        key=lambda item: (item['disqualified'], -item['score'], item['variant_index']),
    )
    qualified_count = sum(1 for item in ranked if not item['disqualified'])
    k = min(top_k, len(ranked))
    winners = ranked[:k]
    fallback_used = any(w['disqualified'] for w in winners)

    out_dir.mkdir(parents=True, exist_ok=True)
    variants_dir = out_dir / 'variants'
    variants_dir.mkdir(parents=True, exist_ok=True)

    def _fmt_path(p: Path | None) -> str | None:
        if p is None:
            return None
        return _short_rel_path(p) if compact else str(p.resolve())

    winner_records: list[dict[str, Any]] = []
    for rank_idx, item in enumerate(winners):
        label = _LABELS[rank_idx]
        item['label'] = label
        spec_path = variants_dir / f'{label}.json'
        png_path = variants_dir / f'{label}.png'
        spec_path.write_text(
            json.dumps(item['spec'], ensure_ascii=False, indent=2) + '\n',
            encoding='utf-8',
            newline='\n',
        )
        item['image'].convert('RGBA').save(png_path, format='PNG', compress_level=9, optimize=False)
        winner_records.append({
            'label': label,
            'rank': rank_idx + 1,
            'variant_index': item['variant_index'],
            'score': item['score'],
            'disqualified': item['disqualified'],
            'violations': item['violations'],
            'params': item['params'],
            'metrics': item['metrics'],
            'subscores': item['subscores'],
            'spec_path': _fmt_path(spec_path),
            'png_path': _fmt_path(png_path),
        })

    sheet = build_contact_sheet(winners, scale=scale, bg_color=bg_color)
    sheet.save(contact_sheet_path, format='PNG', compress_level=9, optimize=False)

    all_summary = [
        {
            'rank': i + 1,
            'variant_index': item['variant_index'],
            'score': item['score'],
            'disqualified': item['disqualified'],
            'violations': item['violations'],
            'params': item['params'],
            'metrics': item['metrics'],
        }
        for i, item in enumerate(ranked)
    ]

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    report: dict[str, Any] = {
        'version': 1,
        'source_mode': 'scene-ir' if base_path is not None else 'sdf_organic',
        'base': _fmt_path(base_path) if base_path is not None else None,
        'preset': preset,
        'total_variants': len(ranked),
        'qualified_count': qualified_count,
        'disqualified_count': len(ranked) - qualified_count,
        'top_k': k,
        'fallback_used': fallback_used,
        'scale': scale,
        'contact_sheet': _fmt_path(contact_sheet_path),
        'report_path': _fmt_path(report_path),
        'elapsed_ms': elapsed_ms,
        'winners': winner_records,
    }
    if not compact:
        report['all_variants'] = all_summary

    if compact:
        report_path.write_text(
            json.dumps(report, ensure_ascii=False, separators=(',', ':')) + '\n',
            encoding='utf-8',
            newline='\n',
        )
    else:
        report_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + '\n',
            encoding='utf-8',
            newline='\n',
        )

    if text_report:
        report['text_report'] = format_text_report(winners, report)
    return report


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description='Single-turn batch parameter exploration & deterministic Top-K Contact Sheet builder.'
    )
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument('--base', type=Path, help='Base scene-ir JSON or .pdl file.')
    src.add_argument(
        '--preset',
        choices=('rpg_tree', 'boulder', 'slime'),
        help='Built-in sdf_organic preset name.',
    )
    p.add_argument(
        '--format',
        choices=('auto', 'json', 'pdl'),
        default='auto',
        help='Input format for --base (default: auto).',
    )
    grid_src = p.add_mutually_exclusive_group(required=True)
    grid_src.add_argument('--grid', type=Path, help='Parameter grid JSON file.')
    grid_src.add_argument(
        '--grid-inline',
        dest='grid_inline',
        help='Inline parameter grid JSON string, or "-" to read JSON from stdin.',
    )
    p.add_argument('--out-dir', type=Path, required=True, help='Output directory for contact sheet, specs, and report.')
    p.add_argument('--top-k', type=int, default=4, help='Number of top winners to select (default: 4).')
    p.add_argument(
        '--max-variants',
        type=int,
        default=MAX_VARIANTS_HARD_LIMIT,
        help=f'Maximum variants to evaluate (1..{MAX_VARIANTS_HARD_LIMIT}, default: {MAX_VARIANTS_HARD_LIMIT}).',
    )
    p.add_argument(
        '--truncate',
        action='store_true',
        help='Deterministically cap parameter grid expansion at --max-variants instead of failing.',
    )
    p.add_argument('--scale', type=int, default=6, help='Nearest-neighbor enlargement factor on Contact Sheet (default: 6).')
    p.add_argument('--bg', default='#141824', help='Contact Sheet & contrast reference background hex color (default: #141824).')
    p.add_argument('--force', action='store_true', help='Allow replacing existing outputs in --out-dir.')
    p.add_argument(
        '--compact',
        action='store_true',
        help='Zero-indent JSON output, omit all_variants, and use short relative paths.',
    )
    p.add_argument(
        '--text-report',
        action='store_true',
        help='Print Top-K 2x2 value thumbnails and structural score comparison table to stdout.',
    )
    return p


def _parse_grid_json(args: argparse.Namespace) -> dict[str, Any]:
    if args.grid is not None:
        return json.loads(args.grid.read_text(encoding='utf-8-sig'))
    raw_inline = args.grid_inline
    if raw_inline.strip() == '-':
        raw_inline = sys.stdin.read()
    try:
        return json.loads(raw_inline)
    except json.JSONDecodeError as exc:
        raise PixelArtError(
            f'explore: invalid --grid-inline JSON ({exc}). '
            'PowerShell 5.1 tip: Windows PowerShell 5.1 strips double quotes from inline JSON arguments; '
            'pipe JSON via stdin using `--grid-inline -` or pass a JSON file via `--grid <file.json>`.'
        ) from exc


def main(argv: list[str] | None = None) -> int:
    _configure_streams()
    args = build_parser().parse_args(argv)
    try:
        grid_data = _parse_grid_json(args)
        report = run_explore(
            base_path=args.base,
            base_format=args.format,
            preset=args.preset,
            grid=grid_data,
            out_dir=args.out_dir,
            top_k=args.top_k,
            max_variants=args.max_variants,
            truncate=args.truncate,
            scale=args.scale,
            bg_color=args.bg,
            force=args.force,
            compact=args.compact,
            text_report=args.text_report,
        )
        if args.text_report:
            print(report['text_report'])
        elif args.compact:
            print(json.dumps(report, ensure_ascii=False, separators=(',', ':')))
        else:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    except (PixelArtError, OSError, ValueError, json.JSONDecodeError) as exc:
        print(json.dumps({'error': str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
