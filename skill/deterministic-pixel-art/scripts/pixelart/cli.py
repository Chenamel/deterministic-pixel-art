"""Portable CLI; invalid specs/rules fail before output creation. Errors are JSON."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import string
import sys


_PIXEL_REPAIR_MOD = None
_HEX64_RE = re.compile(r'^[0-9a-f]{64}$')
_COMPACT_DROP_KEYS = frozenset({'version', 'mode', 'limitations', 'note'})
_COMPACT_PATH_KEYS = frozenset(
    {'output', 'render_output', 'preview_output', 'image', 'out_dir', 'source', 'zip'}
)
_COMPACT_HASH_KEYS = frozenset({'rgba_sha256', 'base_sha256', 'output_sha256'})


def _shorten_path(val, cwd):
    try:
        p = Path(val)
        if p.is_absolute():
            rel = os.path.relpath(str(p.resolve()), str(Path(cwd).resolve()))
            if len(rel) < len(val):
                return rel.replace('\\', '/')
    except (OSError, ValueError):
        pass
    return val


def _compact_value(obj, *, cwd):
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if k in _COMPACT_DROP_KEYS:
                continue
            if v is None or v is False or v == 0 or v == [] or v == {}:
                continue
            if isinstance(v, str):
                if k in _COMPACT_PATH_KEYS:
                    v = _shorten_path(v, cwd)
                elif k in _COMPACT_HASH_KEYS and _HEX64_RE.match(v):
                    v = v[:12]
                out[k] = v
            else:
                cv = _compact_value(v, cwd=cwd)
                if cv is None or cv is False or cv == 0 or cv == [] or cv == {}:
                    continue
                out[k] = cv
        return out
    if isinstance(obj, list):
        return [_compact_value(item, cwd=cwd) for item in obj]
    return obj


def _dump_json(payload, *, compact=False, indent=None):
    if compact:
        return json.dumps(
            _compact_value(payload, cwd=Path.cwd()),
            ensure_ascii=False,
            separators=(',', ':'),
        )
    return json.dumps(payload, ensure_ascii=False, indent=indent)


def _constrain_repairs(
    orig_img,
    current_img,
    raw_repaired_img,
    raw_repairs,
    *,
    regions=None,
    allow_alpha_change=False,
):
    """Restrict auto-repair pixel writes to allowed regions and preserve alpha lock."""
    from PIL import Image

    orig_rgba = orig_img.convert('RGBA')
    cur_rgba = current_img.convert('RGBA')
    rep_rgba = raw_repaired_img.convert('RGBA')
    width, height = cur_rgba.size
    orig_raw = orig_rgba.tobytes()
    cur_raw = cur_rgba.tobytes()
    rep_raw = rep_rgba.tobytes()
    out_raw = bytearray(cur_raw)

    def _in_regions(x, y):
        if not regions:
            return True
        return any(
            rx <= x < rx + rw and ry <= y < ry + rh for rx, ry, rw, rh in regions
        )

    allowed_changed = set()
    for y in range(height):
        for x in range(width):
            off = (y * width + x) * 4
            if rep_raw[off : off + 4] == cur_raw[off : off + 4]:
                continue
            if not _in_regions(x, y):
                continue
            if not allow_alpha_change:
                if rep_raw[off + 3] != orig_raw[off + 3]:
                    continue
                if regions and rep_raw[off + 3] != cur_raw[off + 3]:
                    continue
            out_raw[off : off + 4] = rep_raw[off : off + 4]
            allowed_changed.add((x, y))

    filtered_repairs = []
    for item in raw_repairs or []:
        coord = item.get('coord') if isinstance(item, dict) else None
        if isinstance(coord, (list, tuple)) and len(coord) == 2:
            if (int(coord[0]), int(coord[1])) in allowed_changed:
                filtered_repairs.append(item)
    return Image.frombytes('RGBA', (width, height), bytes(out_raw)), filtered_repairs


def _remap_repaired_grid_spec(patched_spec, current_img, repaired_img):
    """Update patched grid rows while preserving original palette semantic symbols."""
    from .core import color

    cur_rgba = current_img.convert('RGBA')
    rep_rgba = repaired_img.convert('RGBA')
    width, height = rep_rgba.size
    cur_raw = cur_rgba.tobytes()
    rep_raw = rep_rgba.tobytes()

    palette = dict(patched_spec.get('palette') or {})
    rgba_to_sym = {}
    for sym, val in palette.items():
        rgba_val = color(val)
        if rgba_val not in rgba_to_sym:
            rgba_to_sym[rgba_val] = sym

    pool = [
        ch
        for ch in string.ascii_uppercase
        + string.ascii_lowercase
        + string.digits
        + '!@#$%^&*+-=~'
        if ch not in palette
    ]
    pool_idx = 0

    rows = [list(r) for r in patched_spec['rows']]
    for y in range(height):
        for x in range(width):
            off = (y * width + x) * 4
            if rep_raw[off : off + 4] == cur_raw[off : off + 4]:
                continue
            px = (rep_raw[off], rep_raw[off + 1], rep_raw[off + 2], rep_raw[off + 3])
            sym = rgba_to_sym.get(px)
            if sym is None:
                if pool_idx >= len(pool):
                    from .core import PixelArtError

                    raise PixelArtError(
                        'patch-grid --auto-repair: palette symbol pool exhausted during reverse mapping'
                    )
                sym = pool[pool_idx]
                pool_idx += 1
                if px[3] == 0:
                    palette[sym] = None
                elif px[3] == 255:
                    palette[sym] = f'#{px[0]:02X}{px[1]:02X}{px[2]:02X}'
                else:
                    palette[sym] = f'#{px[0]:02X}{px[1]:02X}{px[2]:02X}{px[3]:02X}'
                rgba_to_sym[px] = sym
            rows[y][x] = sym

    repaired_spec = {k: v for k, v in patched_spec.items() if k != 'rle'}
    repaired_spec['palette'] = palette
    repaired_spec['rows'] = [''.join(r) for r in rows]
    return repaired_spec


def _has_regression_warnings(guard_result):
    if not guard_result:
        return False
    if isinstance(guard_result, dict):
        if guard_result.get('warnings') or guard_result.get('alerts'):
            return True
        if guard_result.get('regressed') or guard_result.get('has_regression'):
            return True
        if guard_result.get('status') in ('warn', 'warning', 'fail', 'regressed'):
            return True
        return False
    if isinstance(guard_result, list):
        return len(guard_result) > 0
    return bool(guard_result)


def _load_pixel_repair():
    """Lazily load recipes/pixel_repair.py without adding startup cost to normal CLI calls."""
    global _PIXEL_REPAIR_MOD
    if _PIXEL_REPAIR_MOD is not None:
        return _PIXEL_REPAIR_MOD
    import importlib.util

    here = Path(__file__).resolve()
    candidates = (
        here.parents[2] / 'recipes' / 'pixel_repair.py',
        here.parents[1] / 'recipes' / 'pixel_repair.py',
    )
    for target in candidates:
        if target.is_file():
            spec = importlib.util.spec_from_file_location('_dpa_pixel_repair', target)
            if spec is not None and spec.loader is not None:
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                _PIXEL_REPAIR_MOD = mod
                return mod
    from .core import PixelArtError

    raise PixelArtError('pixel_repair module not found under recipes/pixel_repair.py')


def _parse_repair_rules(raw):
    rules = [part.strip() for part in str(raw).split(',') if part.strip()]
    if not rules:
        from .core import PixelArtError

        raise PixelArtError(
            '--auto-repair requires at least one comma-separated rule name'
        )
    return rules


def _add_output_options_light(parser):
    """Mirror pixelart.output.add_output_options without importing PIL/core at --help time."""
    options = parser.add_mutually_exclusive_group()
    options.add_argument(
        '--portable-output',
        dest='portable_output',
        action='store_true',
        help='Exclusive new files without hard links; files may be visible while writing. '
        'Overrides PIXELART_PORTABLE_OUTPUT (1=portable, 0=default). Never implies --force.',
    )
    options.add_argument(
        '--no-portable-output',
        dest='portable_output',
        action='store_false',
        help='Use default hard-link publication even when PIXELART_PORTABLE_OUTPUT=1.',
    )
    parser.set_defaults(portable_output=None)


def _reject_json_constant(token):
    from .core import PixelArtError

    raise PixelArtError(f'invalid JSON constant {token!r}')


def _components_8_light(mask, width, height):
    """Lightweight 8-connected component stats matching analysis._components."""
    count = mask.count(1)
    if not count:
        return {'count': 0, 'largest': []}
    if count == width * height:
        return {
            'count': 1,
            'largest': [{'pixels': count, 'bbox': [0, 0, width, height]}],
        }
    parent, pixels, x0s, y0s, x1s, y1s = [], [], [], [], [], []

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    prev_runs = []
    for y in range(height):
        row = mask[y * width : (y + 1) * width]
        curr_runs = []
        pos = row.find(1)
        while pos != -1:
            end = row.find(0, pos + 1)
            if end == -1:
                end = width
            rid = len(parent)
            parent.append(rid)
            pixels.append(end - pos)
            x0s.append(pos)
            y0s.append(y)
            x1s.append(end)
            y1s.append(y + 1)
            curr_runs.append((pos, end, rid))
            pos = row.find(1, end + 1) if end < width else -1
        if prev_runs and curr_runs:
            pi, pn = 0, len(prev_runs)
            for cs, ce, crid in curr_runs:
                c_lo, c_hi = cs - 1, ce + 1
                while pi < pn and prev_runs[pi][1] <= c_lo:
                    pi += 1
                j = pi
                while j < pn and prev_runs[j][0] < c_hi:
                    ra, rb = find(prev_runs[j][2]), find(crid)
                    if ra != rb:
                        if pixels[ra] < pixels[rb]:
                            ra, rb = rb, ra
                        parent[rb] = ra
                        pixels[ra] += pixels[rb]
                        if x0s[rb] < x0s[ra]:
                            x0s[ra] = x0s[rb]
                        if y0s[rb] < y0s[ra]:
                            y0s[ra] = y0s[rb]
                        if x1s[rb] > x1s[ra]:
                            x1s[ra] = x1s[rb]
                        if y1s[rb] > y1s[ra]:
                            y1s[ra] = y1s[rb]
                    j += 1
        prev_runs = curr_runs
    total = 0
    largest = []
    for i, p in enumerate(parent):
        if p == i:
            total += 1
            largest.append(
                {
                    'pixels': pixels[i],
                    'bbox': [x0s[i], y0s[i], x1s[i] - x0s[i], y1s[i] - y0s[i]],
                }
            )
    largest.sort(key=lambda c: (-c['pixels'], c['bbox']))
    if len(largest) > 16:
        largest = largest[:16]
    return {'count': total, 'largest': largest}


def _lightweight_advisory(image):
    """Compute render advisory facts without importing pixelart.toolkit/analysis/assembly."""
    from PIL import Image, ImageChops, ImageFilter, ImageOps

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
    alpha_shift = 24 if sys.byteorder == 'little' else 0
    if opaque:
        unique_u32 = set(memoryview(raw).cast('I'))
        unique_colors = sum(1 for v in unique_u32 if (v >> alpha_shift) & 0xFF)
    else:
        unique_colors = 0

    nz_lut = [0] + [255] * 255
    one_lut = [0] + [1] * 255
    zero_lut = [255] + [0] * 255
    dark48_lut = [255] * 49 + [0] * 207

    alpha_bin = alpha_ch.point(nz_lut)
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

    alpha_01 = alpha_ch.point(one_lut)
    if opaque:
        kernel_4 = ImageFilter.Kernel(
            (3, 3), (0, 1, 0, 1, 0, 1, 0, 1, 0), scale=1, offset=0
        )
        padded = ImageOps.expand(alpha_01, border=1, fill=0)
        nbr_count = padded.filter(kernel_4).crop((1, 1, width + 1, height + 1))
        isolated = ImageChops.subtract(alpha_01, nbr_count).histogram()[1]
    else:
        isolated = 0

    double_blocks = 0
    if width >= 2 and height >= 2 and opaque >= 4:
        max_rgb = ImageChops.lighter(ImageChops.lighter(r_ch, g_ch), b_ch)
        dark_opaque = ImageChops.darker(max_rgb.point(dark48_lut), alpha_bin)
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
            eq_mask = any_d.point(zero_lut)
            dark_c00 = dark_opaque.crop((0, 0, width - 1, height - 1))
            double_blocks = ImageChops.darker(dark_c00, eq_mask).histogram()[255]

    components = _components_8_light(alpha_01.tobytes(), width, height)
    component_count = components['count']
    largest = components['largest']
    component_sizes = [component['pixels'] for component in largest]

    spikes = []
    if width >= 4 and height >= 4:

        def _op(x, y):
            return raw[(y * width + x) * 4 + 3] > 0

        for name, flags, span in (
            ('top', [_op(x, 0) for x in range(width)], width),
            ('bottom', [_op(x, height - 1) for x in range(width)], width),
            ('left', [_op(0, y) for y in range(height)], height),
            ('right', [_op(width - 1, y) for y in range(height)], height),
        ):
            cnt = sum(flags)
            if 0 < cnt <= max(2, span // 16):
                spikes.append({'edge': name, 'pixels': cnt, 'span': span})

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
        'components_8conn_count': component_count,
        'components_8conn_sizes': component_sizes,
        'components_8conn_bboxes': [component['bbox'] for component in largest],
        'isolated_pixels_4conn': isolated,
        'dark_exact_2x2_blocks': double_blocks,
        'perimeter_edge_spikes': spikes,
        'hints': hints,
        'human_visual_check_required': True,
        'note': 'Advisory heuristics only; never blocks valid multi-component or stylized pixel art. Inspect 1x and nearest-neighbor previews on target background.',
    }


def _evaluate_inline_contract_light(facts, contract_opts):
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


def check_alias(inputs, outputs):
    from .core import PixelArtError

    inputs = {Path(p).resolve() for p in inputs if p is not None}
    outputs = [Path(p).resolve() for p in outputs if p is not None]
    if len(set(outputs)) != len(outputs) or inputs & set(outputs):
        raise PixelArtError('output paths must be distinct and must not replace inputs')


def read_image(path):
    from PIL import Image
    from .core import dimensions

    with Image.open(path) as opened:
        dimensions(opened.size)
        return opened.copy()


def _read_edit_png(path, operation):
    """Reject unsupported source/mask formats before copying away frame info."""
    from PIL import Image
    from .core import PixelArtError, dimensions

    with path.open('rb') as handle:
        header = handle.read(33)
    if (
        len(header) < 33
        or header[:8] != b'\x89PNG\r\n\x1a\n'
        or header[12:16] != b'IHDR'
    ):
        raise PixelArtError(f'{operation}: expected a PNG input')
    if header[24] > 8:
        raise PixelArtError(f'{operation}: PNG bit depth above 8 is not supported')
    with Image.open(path) as opened:
        dimensions(opened.size)
        if getattr(opened, 'n_frames', 1) != 1:
            raise PixelArtError(
                f'{operation}: animated/multiframe PNG is not supported'
            )
        return opened.copy()


def main(argv=None):
    # JSON and Unicode paths have a stable wire encoding even on legacy Windows locales.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(
        description='Deterministic pixel asset renderer (JSON v1 / DSL).'
    )
    commands = parser.add_subparsers(dest='command', required=True)
    draw = commands.add_parser('render')
    draw.add_argument('--spec', type=Path, required=True)
    draw.add_argument('--out', type=Path, required=True)
    draw.add_argument('--preview', type=Path)
    draw.add_argument(
        '--preview-background',
        default='checker',
        help='Background for --preview: checker, transparent or RRGGBB.',
    )
    draw.add_argument('--metadata', type=Path)
    draw.add_argument('--embed-metadata', action='store_true')
    draw.add_argument('--scale', type=int, default=8)
    draw.add_argument('--rules', type=Path)
    draw.add_argument('--force', action='store_true')
    draw.add_argument('--max-colors', type=int)
    draw.add_argument('--binary-alpha', action='store_true')
    draw.add_argument('--single-component', action='store_true')
    draw.add_argument('--no-isolated', action='store_true')
    draw.add_argument('--x-silhouette-symmetric', action='store_true')
    draw.add_argument(
        '--text-view',
        action='store_true',
        help='Include compact ASCII/half-block text view (and diff view when repaired) in stdout JSON.',
    )
    draw.add_argument(
        '--auto-repair',
        default=None,
        help='Comma-separated explicit pixel repair rules (e.g. de-corner,de-stray,clamp-binary-alpha).',
    )
    draw.add_argument(
        '--compact',
        action='store_true',
        help='Emit token-compressed single-line JSON output (omits empty/constant fields, shortens paths/hashes).',
    )
    preview = commands.add_parser('preview')
    preview.add_argument('--image', type=Path, required=True)
    preview.add_argument('--out', type=Path, required=True)
    preview.add_argument('--scale', type=int, default=8)
    preview.add_argument('--background', default='checker')
    preview.add_argument('--force', action='store_true')
    check = commands.add_parser('validate')
    check.add_argument('--image', type=Path, required=True)
    check.add_argument('--rules', type=Path)
    review_cmd = commands.add_parser(
        'review',
        help='Advisory contact sheet and contextual warnings; never edits the input.',
    )
    review_cmd.add_argument('--image', type=Path, required=True)
    review_cmd.add_argument('--out-dir', type=Path, required=True)
    review_cmd.add_argument('--context', type=Path)
    review_cmd.add_argument('--compare', type=Path)
    review_cmd.add_argument('--metadata', type=Path)
    review_cmd.add_argument('--force', action='store_true')
    inspect_cmd = commands.add_parser(
        'inspect', help='Bounded pixel facts and optional exact symbol grid.'
    )
    inspect_cmd.add_argument('--image', type=Path, required=True)
    inspect_cmd.add_argument('--context', type=Path)
    inspect_cmd.add_argument('--metadata', type=Path)
    inspect_cmd.add_argument('--compare', type=Path)
    scope = inspect_cmd.add_mutually_exclusive_group()
    scope.add_argument('--region', type=int, nargs=4, metavar=('X', 'Y', 'W', 'H'))
    scope.add_argument('--cell')
    inspect_cmd.add_argument('--grid', action='store_true')
    inspect_cmd.add_argument('--row-hashes', action='store_true')
    inspect_cmd.add_argument(
        '--compact',
        action='store_true',
        help='Emit token-compressed single-line JSON output.',
    )
    inspect_cmd.add_argument('--out', type=Path)
    inspect_cmd.add_argument('--force', action='store_true')
    patch_grid_cmd = commands.add_parser(
        'patch-grid',
        help='Atomic scoped local edit on a JSON v1 grid spec with boundary rollback and optional render.',
    )
    patch_grid_cmd.add_argument('--spec', type=Path, required=True)
    patch_src = patch_grid_cmd.add_mutually_exclusive_group(required=True)
    patch_src.add_argument('--patch', type=Path)
    patch_src.add_argument(
        '--patch-inline',
        dest='patch_inline',
        help='Inline JSON patch string (or "-" to read JSON from stdin).',
    )
    patch_src.add_argument(
        '--patch-stdin',
        dest='patch_stdin',
        action='store_true',
        help='Read JSON patch payload from stdin.',
    )
    patch_src.add_argument(
        '--patch-dsl',
        dest='patch_dsl',
        help='Quote-free patch DSL (semicolon-separated: pal:SYM=RRGGBB|null;px:x,y=SYM;rect:x,y,w,h=SYM;row:y[@hash4]=str;sub:x,y=r0/r1;swap:OLD=NEW).',
    )
    patch_grid_cmd.add_argument('--out', type=Path, required=True)
    patch_grid_cmd.add_argument(
        '--allow-region',
        type=int,
        nargs=4,
        action='append',
        metavar=('X', 'Y', 'W', 'H'),
    )
    patch_grid_cmd.add_argument('--allow-alpha-change', action='store_true')
    patch_grid_cmd.add_argument('--render-out', type=Path)
    patch_grid_cmd.add_argument('--preview', type=Path)
    patch_grid_cmd.add_argument('--preview-background', default='checker')
    patch_grid_cmd.add_argument('--scale', type=int, default=8)
    patch_grid_cmd.add_argument('--max-colors', type=int)
    patch_grid_cmd.add_argument('--binary-alpha', action='store_true')
    patch_grid_cmd.add_argument('--single-component', action='store_true')
    patch_grid_cmd.add_argument('--no-isolated', action='store_true')
    patch_grid_cmd.add_argument('--x-silhouette-symmetric', action='store_true')
    patch_grid_cmd.add_argument(
        '--text-view',
        action='store_true',
        help='Include compact local BEFORE/AFTER/DIFF view (and full text_view unless --compact; use --text-view-full to force full text_view).',
    )
    patch_grid_cmd.add_argument(
        '--text-view-full',
        action='store_true',
        help='Include full-canvas text_view in addition to local diff_view.',
    )
    patch_grid_cmd.add_argument(
        '--auto-repair',
        default=None,
        help='Comma-separated explicit pixel repair rules applied after patching.',
    )
    patch_grid_cmd.add_argument(
        '--compact',
        action='store_true',
        help='Emit token-compressed single-line JSON output (and omit full text_view unless --text-view-full).',
    )
    patch_grid_cmd.add_argument('--force', action='store_true')
    ingest_cmd = commands.add_parser(
        'import', help='Lossless decoded 8-bit PNG to an editable JSON v1 spec.'
    )
    ingest_cmd.add_argument('--image', type=Path, required=True)
    ingest_cmd.add_argument('--out', type=Path, required=True)
    ingest_scope = ingest_cmd.add_mutually_exclusive_group()
    ingest_scope.add_argument(
        '--region', type=int, nargs=4, metavar=('X', 'Y', 'W', 'H')
    )
    ingest_scope.add_argument(
        '--cell',
        help='Import one named cell using verified sidecar, embedded or in-memory layout.',
    )
    ingest_cmd.add_argument(
        '--metadata',
        type=Path,
        help='Verified layout: import editable named cells with exact RGBA copy assembly.',
    )
    ingest_cmd.add_argument('--force', action='store_true')
    replace_cmd = commands.add_parser(
        'replace-cell',
        help='Replace one named atlas cell; optionally render PNG and fresh metadata.',
    )
    replace_cmd.add_argument('--spec', type=Path, required=True)
    replace_cmd.add_argument('--cell', required=True)
    replace_cmd.add_argument('--replacement', type=Path, required=True)
    replace_cmd.add_argument(
        '--out', type=Path, required=True, help='Editable candidate JSON.'
    )
    replace_cmd.add_argument('--image-out', type=Path)
    replace_cmd.add_argument(
        '--metadata', type=Path, help='Output layout for --image-out.'
    )
    replace_cmd.add_argument('--force', action='store_true')
    recolor_cmd = commands.add_parser(
        'recolor',
        help='Replace exact RGBA colors inside declared regions/mask; never infer objects.',
    )
    recolor_cmd.add_argument('--image', type=Path, required=True)
    recolor_cmd.add_argument(
        '--map',
        dest='mapping',
        nargs=2,
        action='append',
        required=True,
        metavar=('FROM', 'TO'),
        help='Repeat for simultaneous original-pixel mappings. Colors are RRGGBB or RRGGBBAA.',
    )
    recolor_cmd.add_argument(
        '--allow-region',
        type=int,
        nargs=4,
        action='append',
        metavar=('X', 'Y', 'W', 'H'),
    )
    recolor_cmd.add_argument('--allow-mask', type=Path)
    recolor_cmd.add_argument(
        '--metadata', type=Path, help='Verified source layout; not an output path.'
    )
    recolor_cmd.add_argument(
        '--out',
        type=Path,
        required=True,
        help='Candidate PNG with fresh embedded layout/digest.',
    )
    recolor_cmd.add_argument('--report', type=Path)
    recolor_cmd.add_argument(
        '--metadata-out', type=Path, help='Optional fresh candidate layout sidecar.'
    )
    recolor_cmd.add_argument('--force', action='store_true')
    verify_cmd = commands.add_parser(
        'verify',
        help='Check that RGBA edits stay within declared regions or mask; not an aesthetic test.',
    )
    verify_cmd.add_argument('--image', type=Path, required=True)
    verify_cmd.add_argument('--compare', type=Path, required=True)
    verify_cmd.add_argument(
        '--allow-region',
        type=int,
        nargs=4,
        action='append',
        metavar=('X', 'Y', 'W', 'H'),
    )
    verify_cmd.add_argument('--allow-mask', type=Path)
    verify_cmd.add_argument('--out', type=Path)
    verify_cmd.add_argument('--force', action='store_true')
    assemble_cmd = commands.add_parser(
        'assemble',
        help='Assemble bounded PNG components with explicit copy/over, overlap and coverage contracts.',
    )
    assemble_cmd.add_argument('--project', type=Path, required=True)
    assemble_cmd.add_argument('--out', type=Path, required=True)
    assemble_cmd.add_argument('--report', type=Path)
    assemble_cmd.add_argument('--seams', type=Path)
    assemble_cmd.add_argument('--preview', type=Path)
    assemble_cmd.add_argument('--scale', type=int, default=2)
    assemble_cmd.add_argument('--preview-background', default='checker')
    assemble_cmd.add_argument('--force', action='store_true')
    commands.add_parser(
        'mcp',
        help='Start the zero-dependency stdio MCP server (same as dpa-mcp).',
    )
    for writer in (
        draw,
        preview,
        review_cmd,
        inspect_cmd,
        patch_grid_cmd,
        ingest_cmd,
        replace_cmd,
        recolor_cmd,
        verify_cmd,
        assemble_cmd,
    ):
        _add_output_options_light(writer)
    args = parser.parse_args(argv)
    if args.command == 'mcp':
        from .mcp_server import main as mcp_main

        return mcp_main()
    try:
        from PIL import Image, UnidentifiedImageError
        from .compat import require_pillow
        from .core import PixelArtError, make_preview, validate
        from .jsonio import parse_json, read_json
        from .output import publish, resolve_portable_output
        from .spec import render

        require_pillow()
        # Read-only commands do not depend on an output environment setting.
        if args.command != 'validate' and (
            args.command not in ('inspect', 'verify') or args.out
        ):
            args.portable_output = resolve_portable_output(args.portable_output)
        if args.command == 'assemble':
            from .assembly import load_project, assemble, seam_sheet

            project, sources, paths = load_project(args.project)
            check_alias(
                [args.project, *paths],
                [args.out, args.report, args.seams, args.preview],
            )
            image, report = assemble(project, sources)
            artifacts = {args.out: image}
            if args.seams:
                artifacts[args.seams] = seam_sheet(image, report)
            if args.preview:
                artifacts[args.preview] = make_preview(
                    image,
                    args.scale,
                    None
                    if args.preview_background == 'transparent'
                    else args.preview_background,
                )
            if args.report:
                artifacts[args.report] = report
            publish(artifacts, force=args.force, portable=args.portable_output)
            print(
                json.dumps(
                    dict(
                        output=str(args.out.resolve()),
                        parts=len(report['parts']),
                        uncovered_pixels=report['uncovered_pixels'],
                        rgba_sha256=report['rgba_sha256'],
                    )
                )
            )
            return 0
        if args.command == 'verify':
            from .edit import verify_edit

            check_alias([args.image, args.compare, args.allow_mask], [args.out])
            report = verify_edit(
                _read_edit_png(args.image, 'verify.image'),
                _read_edit_png(args.compare, 'verify.compare'),
                regions=args.allow_region,
                mask=_read_edit_png(args.allow_mask, 'verify.mask')
                if args.allow_mask
                else None,
            )
            if args.out:
                publish(
                    {args.out: report}, force=args.force, portable=args.portable_output
                )
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0 if report['valid'] else 1
        if args.command == 'recolor':
            from copy import deepcopy
            from .context import _context
            from .edit import recolor_image, verify_edit
            from .metadata import encode_png, layout_record, merge_layout

            check_alias(
                [args.image, args.allow_mask, args.metadata],
                [args.out, args.report, args.metadata_out],
            )
            source = _read_edit_png(args.image, 'recolor')
            mask = (
                _read_edit_png(args.allow_mask, 'recolor') if args.allow_mask else None
            )
            context, layout_verification = merge_layout(
                source, metadata=read_json(args.metadata) if args.metadata else None
            )
            _context(context, source.size)
            image, report = recolor_image(
                source, args.mapping, regions=args.allow_region, mask=mask
            )
            report['verification'] = verify_edit(
                image, source, regions=args.allow_region, mask=mask
            )
            if 'atlas' in context:
                image.info['pixelart'] = deepcopy(context['atlas'])
            fresh = layout_record(image)
            report.update(
                output=str(args.out.resolve()),
                rgba_sha256=fresh['rgba_sha256'],
                source_layout_verification=layout_verification,
            )
            artifacts = {args.out: encode_png(image, fresh)}
            if args.report:
                artifacts[args.report] = report
            if args.metadata_out:
                artifacts[args.metadata_out] = fresh
            publish(artifacts, force=args.force, portable=args.portable_output)
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0
        if args.command == 'replace-cell':
            from .edit import replace_cell
            from .ingest import spec_bytes
            from .metadata import layout_record

            check_alias(
                [args.spec, args.replacement], [args.out, args.image_out, args.metadata]
            )
            if args.metadata and not args.image_out:
                raise PixelArtError('replace-cell: --metadata requires --image-out')
            spec = replace_cell(
                read_json(args.spec), args.cell, read_json(args.replacement)
            )
            artifacts = {args.out: spec_bytes(spec)}
            if args.image_out:
                image = render(spec)
                artifacts[args.image_out] = image
                if args.metadata:
                    artifacts[args.metadata] = layout_record(image)
            publish(artifacts, force=args.force, portable=args.portable_output)
            print(
                json.dumps(
                    dict(output=str(args.out.resolve()), cell=args.cell),
                    ensure_ascii=False,
                )
            )
            return 0
        if args.command == 'patch-grid':
            import tempfile
            from .toolkit import parse_patch_dsl_for_grid, patch_grid

            contract_opts = {
                'max_colors': args.max_colors,
                'binary_alpha': args.binary_alpha,
                'single_component': args.single_component,
                'no_isolated': args.no_isolated,
                'x_silhouette_symmetric': args.x_silhouette_symmetric,
            }
            orig_spec = read_json(args.spec)
            orig_img = (
                render(orig_spec)
                if (args.text_view or args.text_view_full or args.auto_repair)
                else None
            )
            if args.patch is not None:
                report = patch_grid(
                    args.spec,
                    args.patch,
                    args.out,
                    regions=args.allow_region,
                    allow_alpha_change=args.allow_alpha_change,
                    force=args.force,
                    portable=args.portable_output,
                    render_out=args.render_out,
                    preview_out=args.preview,
                    preview_background=args.preview_background,
                    scale=args.scale,
                    contract_opts=contract_opts,
                )
            else:
                if args.patch_dsl is not None:
                    parsed_patch = parse_patch_dsl_for_grid(
                        args.patch_dsl, orig_spec, regions=args.allow_region
                    )
                else:
                    if args.patch_inline == '-' or args.patch_stdin:
                        raw_patch = sys.stdin.read()
                    else:
                        raw_patch = args.patch_inline
                    if not raw_patch or not raw_patch.strip():
                        raise PixelArtError(
                            'patch-grid: inline/stdin patch payload is empty'
                        )
                    try:
                        parsed_patch = parse_json(
                            raw_patch, parse_constant=_reject_json_constant
                        )
                    except json.JSONDecodeError as exc:
                        raise PixelArtError(
                            f'patch-grid: invalid inline JSON ({exc.msg} at col {exc.colno}); '
                            'in PowerShell 5.1, double quotes inside --patch-inline are stripped by native argument parsing.',
                            fix_hint='Use quote-free --patch-dsl, pipe JSON via --patch-inline - / --patch-stdin, or pass --patch <file.json>.',
                            error_code='SHELL_QUOTE_CORRUPTION',
                            copy_fix='--patch-inline -',
                        ) from exc
                if not isinstance(parsed_patch, dict):
                    raise PixelArtError('patch-grid: patch must be a JSON object')
                with tempfile.TemporaryDirectory(prefix='dpa_patch_') as tmpdir:
                    tmp_patch = Path(tmpdir) / 'patch.json'
                    tmp_patch.write_text(
                        json.dumps(parsed_patch, ensure_ascii=False, allow_nan=False),
                        encoding='utf-8',
                    )
                    report = patch_grid(
                        args.spec,
                        tmp_patch,
                        args.out,
                        regions=args.allow_region,
                        allow_alpha_change=args.allow_alpha_change,
                        force=args.force,
                        portable=args.portable_output,
                        render_out=args.render_out,
                        preview_out=args.preview,
                        preview_background=args.preview_background,
                        scale=args.scale,
                        contract_opts=contract_opts,
                    )

            final_img = None
            if args.auto_repair:
                from .edit import verify_edit
                from .metadata import layout_record
                from .toolkit import _alpha_diff_stats

                repair_mod = _load_pixel_repair()
                rules = _parse_repair_rules(args.auto_repair)
                patched_spec = read_json(args.out)
                current_img = (
                    read_image(args.render_out)
                    if args.render_out is not None
                    else render(patched_spec)
                )
                if orig_img is None:
                    orig_img = render(orig_spec)
                raw_repaired_img, raw_repairs = repair_mod.repair_image(
                    current_img, rules=rules
                )
                repaired_img, repairs_applied = _constrain_repairs(
                    orig_img,
                    current_img,
                    raw_repaired_img,
                    raw_repairs,
                    regions=args.allow_region,
                    allow_alpha_change=args.allow_alpha_change,
                )
                final_img = repaired_img
                report['repairs_applied'] = repairs_applied
                report['repairs_count'] = len(repairs_applied)
                if repairs_applied:
                    repaired_spec = _remap_repaired_grid_spec(
                        patched_spec, current_img, repaired_img
                    )
                    out_bytes = (
                        json.dumps(
                            repaired_spec,
                            ensure_ascii=False,
                            indent=2,
                            allow_nan=False,
                        )
                        + '\n'
                    ).encode('utf-8')
                    updated_artifacts = {args.out: out_bytes}
                    if args.render_out is not None:
                        updated_artifacts[args.render_out] = repaired_img
                    if args.preview is not None:
                        repaired_prev = make_preview(
                            repaired_img,
                            args.scale,
                            None
                            if args.preview_background == 'transparent'
                            else args.preview_background,
                        )
                        updated_artifacts[args.preview] = repaired_prev
                        report['preview_size'] = list(repaired_prev.size)
                    publish(
                        updated_artifacts, force=True, portable=args.portable_output
                    )
                    report['output_sha256'] = hashlib.sha256(out_bytes).hexdigest()
                    if args.allow_region:
                        boundary = verify_edit(
                            repaired_img, orig_img, regions=args.allow_region
                        )
                        report['changed_rgba_pixels'] = boundary['changed_rgba_pixels']
                        report['changed_pixels'] = boundary['changed_rgba_pixels']
                        report['changed_inside'] = boundary['changed_inside']
                        report['changed_outside'] = boundary['changed_outside']
                    else:
                        orig_raw = orig_img.convert('RGBA').tobytes()
                        rep_raw = repaired_img.convert('RGBA').tobytes()
                        changed_px = sum(
                            1
                            for i in range(0, len(orig_raw), 4)
                            if orig_raw[i : i + 4] != rep_raw[i : i + 4]
                        )
                        report['changed_rgba_pixels'] = changed_px
                        report['changed_pixels'] = changed_px
                    report['alpha_changed_pixels'] = _alpha_diff_stats(
                        orig_img, repaired_img
                    )['alpha_changed_pixels']
                    metadata = layout_record(repaired_img)
                    facts = _lightweight_advisory(repaired_img)
                    report.update(metadata)
                    report['advisory'] = facts
                    if any(
                        v is not None and v is not False for v in contract_opts.values()
                    ):
                        report['contract'] = _evaluate_inline_contract_light(
                            facts, contract_opts
                        )

            try:
                guard_mod = _load_pixel_repair()
            except Exception:
                guard_mod = None
            guard_fn = getattr(guard_mod, 'analyze_value_regression', None)
            if callable(guard_fn):
                if orig_img is None:
                    orig_img = render(orig_spec)
                if final_img is None:
                    final_img = (
                        read_image(args.render_out)
                        if args.render_out is not None
                        else render(read_json(args.out))
                    )
                guard_result = guard_fn(orig_img, final_img)
                if _has_regression_warnings(guard_result):
                    report['regression_guard'] = guard_result

            if args.text_view or args.text_view_full:
                repair_mod = _load_pixel_repair()
                if orig_img is None:
                    orig_img = render(orig_spec)
                if final_img is None:
                    final_img = (
                        read_image(args.render_out)
                        if args.render_out is not None
                        else render(read_json(args.out))
                    )
                if args.text_view_full or (args.text_view and not args.compact):
                    report['text_view'] = repair_mod.render_text_view(final_img)
                if orig_img is not None and orig_img.size == final_img.size:
                    report['diff_view'] = repair_mod.render_diff_view(
                        orig_img, final_img
                    )

            print(_dump_json(report, compact=args.compact))
            return 0
        if args.command == 'inspect':
            from .analysis import inspect_image

            check_alias(
                [args.image, args.context, args.metadata, args.compare], [args.out]
            )
            report = inspect_image(
                read_image(args.image),
                read_json(args.context) if args.context else None,
                region=args.region,
                cell=args.cell,
                grid=args.grid,
                comparison=read_image(args.compare) if args.compare else None,
                metadata=read_json(args.metadata) if args.metadata else None,
            )
            if (
                args.row_hashes
                and isinstance(report.get('grid'), dict)
                and isinstance(report['grid'].get('rows'), list)
            ):
                from .toolkit import _row_hash4

                report['row_hashes'] = [
                    f'{idx:02d}:{_row_hash4(r)}'
                    for idx, r in enumerate(report['grid']['rows'])
                ]
            if args.out:
                publish(
                    {args.out: report}, force=args.force, portable=args.portable_output
                )
                print(
                    _dump_json(
                        dict(output=str(args.out.resolve()), advisory=True),
                        compact=args.compact,
                    )
                )
            else:
                print(_dump_json(report, compact=args.compact, indent=2))
            return 0
        if args.command == 'import':
            from .ingest import image_to_spec, spec_bytes

            check_alias([args.image, args.metadata], [args.out])
            with args.image.open('rb') as handle:
                header = handle.read(33)
            if (
                len(header) < 33
                or header[:8] != b'\x89PNG\r\n\x1a\n'
                or header[12:16] != b'IHDR'
            ):
                raise PixelArtError('import: expected a PNG input')
            if header[24] > 8:
                raise PixelArtError('import: PNG bit depth above 8 is not supported')
            with Image.open(args.image) as opened:
                spec = image_to_spec(
                    opened,
                    region=args.region,
                    metadata=read_json(args.metadata) if args.metadata else None,
                    cell=args.cell,
                )
                imported_size = spec.get('size', list(opened.size))
            publish(
                {args.out: spec_bytes(spec)},
                force=args.force,
                portable=args.portable_output,
            )
            print(
                json.dumps(
                    dict(
                        output=str(args.out.resolve()),
                        kind=spec['kind'],
                        size=imported_size,
                        lossless_rgba=True,
                    )
                )
            )
            return 0
        if args.command == 'review':
            # Keep the optional review module out of existing render/validate startup.
            from .review import review

            source = read_image(args.image)
            comparison = None
            if args.compare:
                comparison = read_image(args.compare)
            report, sheet, difference = review(
                source,
                read_json(args.context) if args.context else None,
                comparison,
                metadata=read_json(args.metadata) if args.metadata else None,
            )
            artifacts = {'report.json': report, 'review.png': sheet}
            if difference is not None:
                artifacts['difference.png'] = difference
            inputs = {
                p.resolve()
                for p in (args.image, args.context, args.compare, args.metadata)
                if p
            }
            destinations = {name: (args.out_dir / name).resolve() for name in artifacts}
            if inputs & set(destinations.values()):
                raise PixelArtError('review outputs must not replace inputs')
            if not args.force and any(p.exists() for p in destinations.values()):
                raise PixelArtError(
                    'review output already exists; choose another directory or use --force'
                )
            publish(
                {destinations[name]: artifact for name, artifact in artifacts.items()},
                force=args.force,
                portable=args.portable_output,
            )
            print(
                json.dumps(
                    {
                        'advisory': True,
                        'warnings': len(report['warnings']),
                        'outputs': {k: str(v) for k, v in destinations.items()},
                    },
                    ensure_ascii=False,
                )
            )
            return 0
        outputs = [
            p.resolve()
            for p in (
                getattr(args, 'out', None),
                getattr(args, 'preview', None),
                getattr(args, 'metadata', None),
            )
            if p
        ]
        inputs = [
            p.resolve()
            for p in (
                getattr(args, 'spec', None),
                getattr(args, 'image', None),
                getattr(args, 'rules', None),
            )
            if p
        ]
        if len(set(outputs)) != len(outputs) or set(outputs) & set(inputs):
            raise PixelArtError(
                'output paths must be distinct and must not replace inputs'
            )
        if not getattr(args, 'force', False) and any(p.exists() for p in outputs):
            raise PixelArtError(
                'output already exists; choose another path or use --force'
            )
        if args.command == 'render':
            spec = (
                args.spec.read_text(encoding='utf-8-sig')
                if args.spec.suffix.lower() == '.dsl'
                else read_json(args.spec)
            )
            image = render(spec)
            before_repair_img = None
            repairs_applied = None
            if args.auto_repair:
                repair_mod = _load_pixel_repair()
                rules = _parse_repair_rules(args.auto_repair)
                before_repair_img = image.copy()
                image, repairs_applied = repair_mod.repair_image(image, rules=rules)
            report = validate(image, read_json(args.rules) if args.rules else None)
            if not report['valid']:
                print(json.dumps(report, ensure_ascii=False))
                return 1
            enlarged = (
                make_preview(
                    image,
                    args.scale,
                    None
                    if args.preview_background == 'transparent'
                    else args.preview_background,
                )
                if args.preview
                else None
            )
            from .metadata import layout_record, encode_png

            metadata = layout_record(image)
            advisory = _lightweight_advisory(image)
            contract = None
            contract_opts = {
                'max_colors': args.max_colors,
                'binary_alpha': args.binary_alpha,
                'single_component': args.single_component,
                'no_isolated': args.no_isolated,
                'x_silhouette_symmetric': args.x_silhouette_symmetric,
            }
            if any(v is not None and v is not False for v in contract_opts.values()):
                contract = _evaluate_inline_contract_light(advisory, contract_opts)
            artifacts = {
                args.out: encode_png(image, metadata) if args.embed_metadata else image
            }
            if enlarged:
                artifacts[args.preview] = enlarged
            if args.metadata:
                artifacts[args.metadata] = metadata
            publish(artifacts, force=args.force, portable=args.portable_output)
            payload = {
                'output': str(args.out.resolve()),
                **metadata,
                'advisory': advisory,
            }
            if enlarged is not None:
                payload['preview_output'] = str(args.preview.resolve())
                payload['preview_size'] = list(enlarged.size)
                payload['preview_background'] = args.preview_background
            if contract is not None:
                payload['contract'] = contract
            if repairs_applied is not None:
                payload['repairs_applied'] = repairs_applied
                payload['repairs_count'] = len(repairs_applied)
            if args.text_view:
                repair_mod = _load_pixel_repair()
                payload['text_view'] = repair_mod.render_text_view(image)
                if before_repair_img is not None:
                    payload['diff_view'] = repair_mod.render_diff_view(
                        before_repair_img, image
                    )
            print(_dump_json(payload, compact=args.compact))
        else:
            with Image.open(args.image) as opened:
                image = opened.copy()
            if args.command == 'validate':
                report = validate(image, read_json(args.rules) if args.rules else None)
                print(json.dumps(report, ensure_ascii=False))
                return 0 if report['valid'] else 1
            image = make_preview(
                image,
                args.scale,
                None if args.background == 'transparent' else args.background,
            )
            publish({args.out: image}, force=args.force, portable=args.portable_output)
            print(
                json.dumps(
                    {'output': str(args.out.resolve()), 'size': list(image.size)},
                    ensure_ascii=False,
                )
            )
        return 0
    except Exception as exc:
        if not (
            isinstance(exc, (OSError, ValueError))
            or type(exc).__name__
            in ('PixelArtError', 'ContractViolationError', 'UnidentifiedImageError')
        ):
            raise
        msg = str(exc)
        err = {'error': msg}
        error_code = getattr(exc, 'error_code', None)
        copy_fix = getattr(exc, 'copy_fix', None)
        fix_hint = getattr(exc, 'fix_hint', None)
        hint_doc = getattr(exc, 'hint_doc', None)
        if fix_hint is None:
            low = msg.lower()
            if (
                'refusing to overwrite' in low
                or 'output already exists' in low
                or 'use --force' in low
            ):
                fix_hint = 'Use a new candidate output filename, or pass --force if replacement is explicitly intended.'
            elif (
                'hard link' in low
                or 'cross-device' in low
                or ('link' in low and 'portable' in low)
            ):
                fix_hint = 'Pass --portable-output (or set PIXELART_PORTABLE_OUTPUT=1) on filesystems that reject hard links.'
                hint_doc = hint_doc or 'references/workflows.md'
            elif 'unknown' in low and ('symbol' in low or 'palette' in low):
                fix_hint = 'Ensure every character in rows exists in palette (use null for transparent, e.g. ".": null).'
                hint_doc = hint_doc or 'references/formats.md'
            elif 'row' in low and ('length' in low or 'width' in low or 'same' in low):
                fix_hint = (
                    'Ensure every string in rows has the exact same character count.'
                )
                hint_doc = hint_doc or 'references/formats.md'
            elif 'patch-dsl:' in low:
                error_code = error_code or 'INVALID_PATCH_DSL'
                fix_hint = (
                    'Use semicolon-separated op:args=value directives: '
                    'pal:SYM=RRGGBB|null; px:x,y=SYM; rect:x,y,w,h=SYM; '
                    'row:y[@hash4]=str; sub:x,y=r0/r1; swap:OLD=NEW.'
                )
                if copy_fix is None:
                    copy_fix = '--patch-dsl "pal:C=4CE8FF; sub:0,0=CC/CC; swap:a=C"'
            elif 'palette' in low or 'version' in low or 'kind' in low:
                hint_doc = hint_doc or 'references/formats.md'
        if error_code:
            err['error_code'] = error_code
        if fix_hint:
            err['fix_hint'] = fix_hint
        if hint_doc:
            err['hint_doc'] = hint_doc
        if copy_fix is not None:
            err['copy_fix'] = copy_fix
        print(json.dumps(err, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == '__main__' and not __package__:
    _pkg_parent = str(Path(__file__).resolve().parents[1])
    if _pkg_parent not in sys.path:
        sys.path.insert(0, _pkg_parent)
    __package__ = 'pixelart'


if __name__ == '__main__':
    raise SystemExit(main())
