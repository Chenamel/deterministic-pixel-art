"""Declarative Semantic Anchor IR (M3) and Surface Clipping Compiler.

Compiles structured ``scene-ir`` JSON or ultra-compact ``.pdl`` text into
standard DPA JSON v1 specifications (``grid``, ``draw``, ``atlas``) or
``state-set`` specifications with zero external dependencies beyond Python
3.10+ stdlib and Pillow.
"""
from __future__ import annotations

import argparse
from collections.abc import Mapping, Sequence
import copy
from functools import cmp_to_key
import heapq
import json
from pathlib import Path
import re
import shlex
import sys

sys.dont_write_bytecode = True
from typing import Any

from PIL import Image

_RECIPES_DIR = Path(__file__).resolve().parent
_REPO_ROOT = _RECIPES_DIR.parent
_RUNTIME_DIR = (
    _REPO_ROOT if (_REPO_ROOT / 'pixelart').is_dir() else (_REPO_ROOT / 'src')
)
if str(_RECIPES_DIR) not in sys.path:
    sys.path.insert(0, str(_RECIPES_DIR))
if (_RUNTIME_DIR / 'pixelart').is_dir() and str(_RUNTIME_DIR) not in sys.path:
    sys.path.insert(0, str(_RUNTIME_DIR))

from pixelart.core import (
    Canvas,
    PixelArtError,
    _ellipse_points,
    _interior_border,
    _outline_validated,
    color as parse_color,
    dimensions,
)
from pixelart.ingest import image_to_spec
from pixelart.spec import render as render_v1

ANCHOR_NAMES = ('tl', 'tc', 'tr', 'ml', 'c', 'mr', 'bl', 'bc', 'br')
SHAPES = (
    'rect',
    'ellipse',
    'polygon',
    'line',
    'checker',
    'dots',
    'arrow',
    'chevron',
    'triangle',
    'ui_button',
)
CARDINAL_DIRS = ('up', 'down', 'left', 'right')
UI_BUTTON_STATES = ('normal', 'hover', 'pressed', 'disabled')
MAX_POLY_SPAN = 4096
MAX_POLY_AREA = 1_048_576

_HEX_LITERAL_RE = re.compile(
    r'^#(?:[0-9A-Fa-f]{3}|[0-9A-Fa-f]{4}|[0-9A-Fa-f]{6}|[0-9A-Fa-f]{8})(?=\s|$)'
)

_NEIGHBORS_4 = ((-1, 0), (1, 0), (0, -1), (0, 1))
_NEIGHBORS_8 = tuple(
    (dx, dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1) if (dx, dy) != (0, 0)
)

_ATTACH_RE = re.compile(
    r'^\s*([A-Za-z_][A-Za-z0-9_-]*)\.([a-z]{1,2})'
    r'(?:\s*([+-])\s*(?:\[\s*(-?\d+)\s*,\s*(-?\d+)\s*\]|(-?\d+)\s*,\s*(-?\d+)))?\s*$'
)
_CLIP_ERODE_RE = re.compile(
    r'^(!?)@([A-Za-z_][A-Za-z0-9_-]*)(?:\.(interior|erode\((\d+)\)))?$'
)


def compute_anchors(bbox: tuple[int, int, int, int]) -> dict[str, list[int]]:
    """Compute the 9 semantic anchors for an inclusive-extent ``[x, y, w, h]`` bbox."""
    x0, y0, w, h = bbox
    x1 = x0 + max(w, 1) - 1
    y1 = y0 + max(h, 1) - 1
    cx = (x0 + x1) // 2
    cy = (y0 + y1) // 2
    return {
        'tl': [x0, y0],
        'tc': [cx, y0],
        'tr': [x1, y0],
        'ml': [x0, cy],
        'c': [cx, cy],
        'mr': [x1, cy],
        'bl': [x0, y1],
        'bc': [cx, y1],
        'br': [x1, y1],
    }


def _bbox_from_points(pts: set[tuple[int, int]]) -> tuple[int, int, int, int] | None:
    if not pts:
        return None
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    x0, x1 = min(xs), max(xs)
    y0, y1 = min(ys), max(ys)
    return (x0, y0, x1 - x0 + 1, y1 - y0 + 1)


def _erode_mask(mask: set[tuple[int, int]], steps: int = 1) -> set[tuple[int, int]]:
    """4-connected morphological erosion of a pixel set by ``steps`` pixels."""
    if steps <= 0:
        return set(mask)
    current = set(mask)
    for _ in range(steps):
        if not current:
            break
        current = {
            (x, y)
            for x, y in current
            if all((x + dx, y + dy) in current for dx, dy in _NEIGHBORS_4)
        }
    return current


def _resolve_color(value: Any, palette: Mapping[str, Any]) -> tuple[int, int, int, int] | None:
    if value is None:
        return None
    if isinstance(value, str):
        low = value.strip().lower()
        if low in ('none', 'null', 'transparent', '.'):
            return None
        if value in palette:
            target = palette[value]
            return None if target is None else parse_color(target)
    return parse_color(value)


def _parse_attach_expr(expr: str) -> tuple[str, str, int, int]:
    """Parse ``part.anchor``, ``part.anchor + [dx, dy]``, or ``part.anchor+dx,dy``."""
    m = _ATTACH_RE.match(expr)
    if not m:
        raise PixelArtError(f'scene-ir: invalid attach_to expression {expr!r}')
    part_name, anchor, sign, bx, by, px, py = m.groups()
    if anchor not in ANCHOR_NAMES:
        raise PixelArtError(f'scene-ir: unknown anchor {anchor!r} in {expr!r}')
    dx = dy = 0
    if sign is not None:
        raw_x = int(bx if bx is not None else px)
        raw_y = int(by if by is not None else py)
        mult = 1 if sign == '+' else -1
        dx, dy = mult * raw_x, mult * raw_y
    return part_name, anchor, dx, dy


def _parse_pair_str(token: str) -> list[int]:
    parts = token.split(',')
    if len(parts) != 2:
        raise PixelArtError(f'pdl: expected x,y coordinate pair, got {token!r}')
    return [int(parts[0]), int(parts[1])]


def _parse_bool_str(val: str) -> bool:
    low = val.strip().lower()
    if low in ('true', '1', 'yes', 'on'):
        return True
    if low in ('false', '0', 'no', 'off'):
        return False
    raise PixelArtError(f'pdl: expected boolean, got {val!r}')


def _strip_pdl_comment(raw_line: str) -> str:
    """Strip full-line or inline `#` comments without swallowing `#RRGGBB` hex literals."""
    stripped = raw_line.lstrip()
    if not stripped or stripped.startswith('#'):
        return ''
    quote: str | None = None
    escaped = False
    for idx, ch in enumerate(raw_line):
        if escaped:
            escaped = False
            continue
        if ch == '\\' and quote is not None:
            escaped = True
            continue
        if quote is not None:
            if ch == quote:
                quote = None
            continue
        if ch in ('"', "'"):
            quote = ch
            continue
        if ch == '#' and (idx == 0 or raw_line[idx - 1].isspace()):
            if _HEX_LITERAL_RE.match(raw_line[idx:]):
                continue
            return raw_line[:idx].strip()
    return raw_line.strip()


def _parse_int_tuple(token: str, allowed_lens: tuple[int, ...] = (2, 4)) -> list[int]:
    parts = [p.strip() for p in token.split(',')]
    if len(parts) not in allowed_lens:
        raise PixelArtError(f'pdl: expected {allowed_lens} comma-separated ints, got {token!r}')
    return [int(p) for p in parts]


def _configure_streams() -> None:
    """Force UTF-8 only on non-TTY redirected streams to avoid GBK TTY garbling."""
    for stream in (sys.stdout, sys.stderr):
        is_tty = bool(hasattr(stream, 'isatty') and stream.isatty())
        if not is_tty and hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8')


def parse_pdl(text: str) -> dict[str, Any]:
    """Parse compact line-based ``.pdl`` text into a ``scene-ir`` JSON dict."""
    size: list[int] | None = None
    background: Any = None
    global_mirror: str = 'none'
    palette: dict[str, Any] = {}
    parts: list[dict[str, Any]] = []
    variants: dict[str, dict[str, Any]] = {}

    for lineno, raw_line in enumerate(text.splitlines(), 1):
        line = _strip_pdl_comment(raw_line)
        if not line:
            continue
        try:
            tokens = shlex.split(line)
        except ValueError as exc:
            raise PixelArtError(f'pdl line {lineno}: {exc}') from exc
        if not tokens:
            continue
        cmd = tokens[0].upper()
        args = tokens[1:]

        try:
            if cmd in ('SIZE', 'CANVAS'):
                if len(args) != 2:
                    raise PixelArtError(f'{cmd} requires 2 integer arguments')
                size = [int(args[0]), int(args[1])]
            elif cmd == 'BG':
                if len(args) != 1:
                    raise PixelArtError('BG requires 1 argument')
                low = args[0].lower()
                background = None if low in ('none', 'null', 'transparent', '.') else args[0]
            elif cmd == 'MIRROR':
                if len(args) != 1 or args[0] not in ('none', 'x', 'y', 'xy'):
                    raise PixelArtError('MIRROR requires none, x, y, or xy')
                global_mirror = args[0]
            elif cmd == 'PAL':
                if not args:
                    raise PixelArtError('PAL requires at least one KEY=COLOR entry')
                for item in args:
                    if '=' not in item:
                        raise PixelArtError(f'PAL entry must be KEY=COLOR, got {item!r}')
                    k, v = item.split('=', 1)
                    palette[k] = None if v.lower() in ('none', 'null', 'transparent') else v
            elif cmd == 'RAMP':
                if len(args) < 2:
                    raise PixelArtError('RAMP requires <prefix> <#RRGGBB> [steps=4]')
                prefix, base_hex = args[0], args[1]
                steps = 4
                for tok in args[2:]:
                    if '=' in tok:
                        rk, rv = tok.split('=', 1)
                        if rk.lower() == 'steps':
                            steps = int(rv)
                        else:
                            raise PixelArtError(f'unknown RAMP option {rk!r}')
                    else:
                        steps = int(tok)
                import oklab_palette

                ramp_colors = oklab_palette.generate_ramp(base_hex, steps=steps)
                suffixes = oklab_palette._SEMANTIC_NAMES_BY_STEPS.get(steps)
                for idx, hex_color in enumerate(ramp_colors):
                    suffix = suffixes[idx] if suffixes is not None else str(idx)
                    palette[f'{prefix}_{suffix}'] = hex_color
            elif cmd == 'PART':
                if len(args) < 2:
                    raise PixelArtError('PART requires <name> <shape> ...')
                name, shape = args[0], args[1].lower()
                if shape not in SHAPES:
                    raise PixelArtError(f'unknown shape {shape!r}')
                pos_args: list[str] = []
                kv: dict[str, str] = {}
                for tok in args[2:]:
                    if '=' in tok:
                        k, v = tok.split('=', 1)
                        kv[k.lower()] = v
                    else:
                        pos_args.append(tok)

                part: dict[str, Any] = {'name': name, 'shape': shape}
                if shape in ('rect', 'ellipse', 'checker', 'arrow', 'chevron', 'triangle', 'ui_button'):
                    if len(pos_args) == 4:
                        part['x'], part['y'], part['w'], part['h'] = map(int, pos_args)
                    elif len(pos_args) == 2:
                        part['w'], part['h'] = map(int, pos_args)
                    elif len(pos_args) == 0 and shape == 'checker':
                        pass
                    else:
                        raise PixelArtError(
                            f'{shape} expects 4 (x y w h) or 2 (w h) positional args, got {len(pos_args)}'
                        )
                elif shape in ('polygon', 'line'):
                    if not pos_args:
                        raise PixelArtError(f'{shape} expects x,y point coordinates')
                    part['points'] = [_parse_pair_str(p) for p in pos_args]
                elif shape == 'dots':
                    if pos_args and all(',' in p for p in pos_args):
                        part['points'] = [_parse_pair_str(p) for p in pos_args]
                    elif len(pos_args) == 4:
                        part['x'], part['y'], part['w'], part['h'] = map(int, pos_args)
                    elif len(pos_args) == 2:
                        part['w'], part['h'] = map(int, pos_args)
                    elif len(pos_args) != 0:
                        raise PixelArtError(
                            'dots expects x,y points or (x y w h) / (w h) region'
                        )

                # Map keyword options
                for k, v in kv.items():
                    if k in ('fill', 'color'):
                        part['fill'] = v
                    elif k == 'fill2':
                        part['fill2'] = None if v.lower() in ('none', 'null', 'transparent') else v
                    elif k == 'outline':
                        part['outline'] = None if v.lower() in ('none', 'null') else v
                    elif k in ('outline_nb', 'outline_neighborhood'):
                        part['outline_neighborhood'] = int(v)
                    elif k == 'outline_mode':
                        part['outline_mode'] = v
                    elif k in ('at', 'attach_to'):
                        part['attach_to'] = v
                    elif k == 'anchor':
                        part['anchor'] = v
                    elif k in ('clip', 'clip_to'):
                        part['clip_to'] = v.split('&') if '&' in v else v
                    elif k == 'mirror':
                        part['mirror'] = v
                    elif k == 'step':
                        part['step'] = int(v)
                    elif k == 'dx':
                        part['dx'] = int(v)
                    elif k == 'dy':
                        part['dy'] = int(v)
                    elif k == 'offset_x':
                        part['offset_x'] = int(v)
                    elif k == 'offset_y':
                        part['offset_y'] = int(v)
                    elif k == 'hollow':
                        part['hollow'] = _parse_bool_str(v)
                    elif k == 'visible':
                        part['visible'] = _parse_bool_str(v)
                    elif k == 'x':
                        part['x'] = int(v)
                    elif k == 'y':
                        part['y'] = int(v)
                    elif k == 'w':
                        part['w'] = int(v)
                    elif k == 'h':
                        part['h'] = int(v)
                    elif k == 'z':
                        part['z'] = int(v)
                    elif k in ('dir', 'direction'):
                        part['dir'] = v.lower()
                    elif k == 'thickness':
                        part['thickness'] = int(v)
                    elif k == 'state':
                        part['state'] = v.lower()
                    elif k == 'press_dy':
                        part['press_dy'] = int(v)
                    elif k == 'content_box':
                        part['content_box'] = _parse_int_tuple(v, (2, 4))
                    elif k in ('hover_fill', 'disabled_fill', 'bevel_light', 'bevel_dark'):
                        part[k] = None if v.lower() in ('none', 'null', 'transparent') else v
                    else:
                        raise PixelArtError(f'unknown PART option {k!r}')

                parts.append(part)
            elif cmd == 'VARIANT':
                if not args:
                    raise PixelArtError('VARIANT requires a variant name')
                vname = args[0]
                vcfg = variants.setdefault(vname, {})
                for tok in args[1:]:
                    if '=' not in tok:
                        raise PixelArtError(f'VARIANT override must be key=val, got {tok!r}')
                    k, v = tok.split('=', 1)
                    if k == 'bg' or k == 'background':
                        vcfg['background'] = None if v.lower() in ('none', 'null', 'transparent') else v
                    elif k.startswith('pal.'):
                        pkey = k[4:]
                        vcfg.setdefault('palette', {})[pkey] = (
                            None if v.lower() in ('none', 'null', 'transparent') else v
                        )
                    elif k.startswith('part.'):
                        rest = k[5:]
                        if '.' not in rest:
                            raise PixelArtError(f'VARIANT part override must be part.<name>.<field>=val, got {tok!r}')
                        pname, pfield = rest.split('.', 1)
                        val: Any = v
                        if pfield in ('visible', 'hollow'):
                            val = _parse_bool_str(v)
                        elif pfield in (
                            'x', 'y', 'w', 'h', 'step', 'dx', 'dy',
                            'offset_x', 'offset_y', 'z', 'press_dy', 'thickness',
                            'outline_neighborhood',
                        ):
                            val = int(v)
                        elif pfield == 'content_box':
                            val = _parse_int_tuple(v, (2, 4))
                        elif v.lower() in ('none', 'null', 'transparent') and pfield in (
                            'fill', 'fill2', 'outline', 'hover_fill', 'disabled_fill',
                            'bevel_light', 'bevel_dark',
                        ):
                            val = None
                        vcfg.setdefault('parts', {}).setdefault(pname, {})[pfield] = val
                    else:
                        raise PixelArtError(f'unknown VARIANT override key {k!r}')
            else:
                raise PixelArtError(f'unknown PDL directive {cmd!r}')
        except (ValueError, PixelArtError) as exc:
            if isinstance(exc, PixelArtError) and str(exc).startswith('pdl line '):
                raise
            raise PixelArtError(f'pdl line {lineno}: {exc}') from exc

    if size is None:
        raise PixelArtError('pdl: SIZE directive is required')

    ir: dict[str, Any] = {
        'version': 1,
        'kind': 'scene-ir',
        'size': size,
        'palette': palette,
        'parts': parts,
    }
    if background is not None:
        ir['background'] = background
    if global_mirror != 'none':
        ir['mirror'] = global_mirror
    if variants:
        ir['variants'] = variants
    return ir


def load_ir(text: str, *, fmt: str = 'auto') -> dict[str, Any]:
    """Load a ``scene-ir`` dict from either JSON or ``.pdl`` text."""
    stripped = text.lstrip()
    if fmt == 'json' or (fmt == 'auto' and stripped.startswith('{')):
        data = json.loads(text)
        if not isinstance(data, dict) or data.get('kind') != 'scene-ir':
            raise PixelArtError('scene-ir: expected JSON object with kind="scene-ir"')
        return data
    if fmt in ('pdl', 'auto'):
        return parse_pdl(text)
    raise PixelArtError(f'scene-ir: unknown input format {fmt!r}')


def _bresenham_line(x0: int, y0: int, x1: int, y1: int) -> list[tuple[int, int]]:
    """Pure-integer Bresenham line rasterizer (zero Pillow version drift)."""
    pts: list[tuple[int, int]] = []
    dx = abs(x1 - x0)
    dy = abs(y1 - y0)
    sx = 1 if x0 < x1 else -1
    sy = 1 if y0 < y1 else -1
    err = dx - dy
    x, y = x0, y0
    while True:
        pts.append((x, y))
        if x == x1 and y == y1:
            break
        e2 = 2 * err
        if e2 > -dy:
            err -= dy
            x += sx
        if e2 < dx:
            err += dx
            y += sy
    return pts


def _clip_segment_to_box(
    x0: int,
    y0: int,
    x1: int,
    y1: int,
    x_lo: int,
    y_lo: int,
    x_hi: int,
    y_hi: int,
) -> tuple[int, int, int, int] | None:
    """Cohen-Sutherland clipping to prevent huge loops on extreme out-of-bounds segments."""
    INSIDE, LEFT, RIGHT, BOTTOM, TOP = 0, 1, 2, 4, 8

    def _code(x: float, y: float) -> int:
        c = INSIDE
        if x < x_lo:
            c |= LEFT
        elif x > x_hi:
            c |= RIGHT
        if y < y_lo:
            c |= TOP
        elif y > y_hi:
            c |= BOTTOM
        return c

    fx0, fy0, fx1, fy1 = float(x0), float(y0), float(x1), float(y1)
    c0 = _code(fx0, fy0)
    c1 = _code(fx1, fy1)
    for _ in range(16):
        if not (c0 | c1):
            return (int(round(fx0)), int(round(fy0)), int(round(fx1)), int(round(fy1)))
        if c0 & c1:
            return None
        cout = c0 if c0 else c1
        if cout & TOP:
            nx = fx0 + (fx1 - fx0) * (y_lo - fy0) / (fy1 - fy0)
            ny = float(y_lo)
        elif cout & BOTTOM:
            nx = fx0 + (fx1 - fx0) * (y_hi - fy0) / (fy1 - fy0)
            ny = float(y_hi)
        elif cout & RIGHT:
            ny = fy0 + (fy1 - fy0) * (x_hi - fx0) / (fx1 - fx0)
            nx = float(x_hi)
        else:
            ny = fy0 + (fy1 - fy0) * (x_lo - fx0) / (fx1 - fx0)
            nx = float(x_lo)
        if cout == c0:
            fx0, fy0 = nx, ny
            c0 = _code(fx0, fy0)
        else:
            fx1, fy1 = nx, ny
            c1 = _code(fx1, fy1)
    return None


def _cmp_frac(a: tuple[int, int], b: tuple[int, int]) -> int:
    lhs = a[0] * b[1]
    rhs = b[0] * a[1]
    return -1 if lhs < rhs else (1 if lhs > rhs else 0)


def _scanline_polygon_fill(
    pts: list[tuple[int, int]],
    *,
    clip_bounds: tuple[int, int, int, int] | None = None,
) -> set[tuple[int, int]]:
    """Pure-integer scanline polygon fill (even-odd rule + Bresenham edges)."""
    n = len(pts)
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)

    if clip_bounds is not None:
        x_lo, y_lo, x_hi, y_hi = clip_bounds
        scan_x0 = max(min_x, x_lo)
        scan_x1 = min(max_x, x_hi)
        scan_y0 = max(min_y, y_lo)
        scan_y1 = min(max_y, y_hi)
    else:
        scan_x0, scan_y0, scan_x1, scan_y1 = min_x, min_y, max_x, max_y

    if scan_x1 < scan_x0 or scan_y1 < scan_y0:
        return set()

    filled: set[tuple[int, int]] = set()
    edges: list[tuple[int, int, int, int]] = []
    for i in range(n):
        ax, ay = pts[i]
        bx, by = pts[(i + 1) % n]
        clipped = _clip_segment_to_box(ax, ay, bx, by, scan_x0, scan_y0, scan_x1, scan_y1)
        if clipped is not None:
            for p in _bresenham_line(*clipped):
                if scan_x0 <= p[0] <= scan_x1 and scan_y0 <= p[1] <= scan_y1:
                    filled.add(p)
        if ay != by:
            if ay < by:
                edges.append((ax, ay, bx, by))
            else:
                edges.append((bx, by, ax, ay))

    for y in range(scan_y0, scan_y1 + 1):
        intersections: list[tuple[int, int]] = []
        for x0, y0, x1, y1 in edges:
            if y0 <= y < y1:
                den = y1 - y0
                num = x0 * den + (y - y0) * (x1 - x0)
                intersections.append((num, den))
        if len(intersections) < 2:
            continue
        intersections.sort(key=cmp_to_key(_cmp_frac))
        for i in range(0, len(intersections) - 1, 2):
            nl, dl = intersections[i]
            nr, dr = intersections[i + 1]
            # Exact integer ceil(nl/dl) and floor(nr/dr) with dl, dr > 0
            x_start = max(scan_x0, -((-nl) // dl))
            x_end = min(scan_x1, nr // dr)
            for px in range(x_start, x_end + 1):
                filled.add((px, y))
    return filled


def _triangle_points(x: int, y: int, w: int, h: int, direction: str) -> set[tuple[int, int]]:
    pts: set[tuple[int, int]] = set()
    if direction in ('up', 'down'):
        denom = max(1, 2 * max(1, h - 1))
        for row in range(h):
            step = (h - 1 - row) if direction == 'up' else row
            margin = 0 if h == 1 else (step * (w - 1)) // denom
            for px in range(x + margin, x + w - margin):
                pts.add((px, y + row))
    else:
        denom = max(1, 2 * max(1, w - 1))
        for col in range(w):
            step = (w - 1 - col) if direction == 'left' else col
            margin = 0 if w == 1 else (step * (h - 1)) // denom
            for py in range(y + margin, y + h - margin):
                pts.add((x + col, py))
    return pts


def _arrow_points(x: int, y: int, w: int, h: int, direction: str) -> set[tuple[int, int]]:
    pts: set[tuple[int, int]] = set()
    if direction in ('left', 'right'):
        head_w = max(2, (w + 1) // 2)
        shaft_w = max(1, w - head_w)
        shaft_h = max(1, h // 3)
        if (h - shaft_h) % 2 != 0 and shaft_h + 1 < h:
            shaft_h += 1
        shaft_y = y + (h - shaft_h) // 2
        if direction == 'right':
            pts |= _triangle_points(x + shaft_w, y, head_w, h, 'right')
            for py in range(shaft_y, shaft_y + shaft_h):
                for px in range(x, x + shaft_w):
                    pts.add((px, py))
        else:
            pts |= _triangle_points(x, y, head_w, h, 'left')
            for py in range(shaft_y, shaft_y + shaft_h):
                for px in range(x + head_w, x + w):
                    pts.add((px, py))
    else:
        head_h = max(2, (h + 1) // 2)
        shaft_h = max(1, h - head_h)
        shaft_w = max(1, w // 3)
        if (w - shaft_w) % 2 != 0 and shaft_w + 1 < w:
            shaft_w += 1
        shaft_x = x + (w - shaft_w) // 2
        if direction == 'down':
            pts |= _triangle_points(x, y + shaft_h, w, head_h, 'down')
            for py in range(y, y + shaft_h):
                for px in range(shaft_x, shaft_x + shaft_w):
                    pts.add((px, py))
        else:
            pts |= _triangle_points(x, y, w, head_h, 'up')
            for py in range(y + head_h, y + h):
                for px in range(shaft_x, shaft_x + shaft_w):
                    pts.add((px, py))
    return pts


def _chevron_points(
    x: int, y: int, w: int, h: int, direction: str, thickness: int
) -> set[tuple[int, int]]:
    pts: set[tuple[int, int]] = set()
    t = max(1, thickness)
    if direction in ('left', 'right'):
        max_d2 = max(1, h - 1)
        span = max(0, w - t)
        for row in range(h):
            d2 = abs(2 * row - (h - 1))
            offset = (d2 * span) // max_d2
            if direction == 'right':
                lead = x + w - 1 - offset
                lo = max(x, lead - t + 1)
                for px in range(lo, lead + 1):
                    pts.add((px, y + row))
            else:
                lead = x + offset
                hi = min(x + w - 1, lead + t - 1)
                for px in range(lead, hi + 1):
                    pts.add((px, y + row))
    else:
        max_d2 = max(1, w - 1)
        span = max(0, h - t)
        for col in range(w):
            d2 = abs(2 * col - (w - 1))
            offset = (d2 * span) // max_d2
            if direction == 'down':
                lead = y + h - 1 - offset
                lo = max(y, lead - t + 1)
                for py in range(lo, lead + 1):
                    pts.add((x + col, py))
            else:
                lead = y + offset
                hi = min(y + h - 1, lead + t - 1)
                for py in range(lead, hi + 1):
                    pts.add((x + col, py))
    return pts


def _adjust_rgba_brightness(
    rgba: tuple[int, int, int, int], delta: int
) -> tuple[int, int, int, int]:
    r, g, b, a = rgba
    return (
        max(0, min(255, r + delta)),
        max(0, min(255, g + delta)),
        max(0, min(255, b + delta)),
        a,
    )


def _desaturate_rgba(rgba: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    r, g, b, a = rgba
    gray = int(round(0.299 * r + 0.587 * g + 0.114 * b))
    return (
        (r + gray * 2) // 3,
        (g + gray * 2) // 3,
        (b + gray * 2) // 3,
        a,
    )


def _validate_and_resolve_ui_button(
    part: Mapping[str, Any],
) -> tuple[dict[tuple[int, int], str], tuple[int, int, int, int], list[int]]:
    name = str(part['name'])
    x = int(part.get('x', 0))
    y = int(part.get('y', 0))
    w = int(part['w'])
    h = int(part['h'])
    if w < 4 or h < 4:
        raise PixelArtError(f'part {name!r}: ui_button requires w >= 4 and h >= 4, got {w}x{h}')
    state = str(part.get('state', 'normal')).lower()
    if state not in UI_BUTTON_STATES:
        raise PixelArtError(
            f'part {name!r}: ui_button state must be one of {UI_BUTTON_STATES}, got {state!r}'
        )
    press_dy = int(part.get('press_dy', 1))
    if press_dy < 0:
        raise PixelArtError(f'part {name!r}: ui_button press_dy must be >= 0, got {press_dy}')

    dy_shift = press_dy if state == 'pressed' else 0
    inner_x0 = x + 1
    inner_y0 = y + 1
    inner_x1 = x + w - 1  # exclusive
    inner_y1 = y + h - 1  # exclusive

    raw_cb = part.get('content_box')
    if raw_cb is not None:
        if not isinstance(raw_cb, (list, tuple)) or len(raw_cb) not in (2, 4):
            raise PixelArtError(
                f'part {name!r}: ui_button content_box must be [w, h] or [x, y, w, h]'
            )
        if len(raw_cb) == 2:
            cb_w, cb_h = int(raw_cb[0]), int(raw_cb[1])
            cb_x = x + (w - cb_w) // 2
            cb_y = y + (h - cb_h) // 2
        else:
            cb_x, cb_y, cb_w, cb_h = map(int, raw_cb)
        if cb_w < 1 or cb_h < 1:
            raise PixelArtError(f'part {name!r}: ui_button content_box size must be >= 1')
        eff_y = cb_y + dy_shift
        if state == 'pressed' and (
            cb_x < inner_x0
            or cb_x + cb_w > inner_x1
            or eff_y < inner_y0
            or eff_y + cb_h > inner_y1
            or cb_h + press_dy > h - 2
        ):
            raise PixelArtError(
                f'PRESSED_MARGIN_OVERFLOW: part {name!r} content_box [{cb_x},{cb_y},{cb_w},{cb_h}] '
                f'with press_dy={press_dy} overflows button interior [{inner_x0},{inner_y0},{w - 2},{h - 2}]'
            )
        resolved_cb = [cb_x, eff_y, cb_w, cb_h]
    else:
        if state == 'pressed' and press_dy >= h - 2:
            raise PixelArtError(
                f'PRESSED_MARGIN_OVERFLOW: part {name!r} press_dy={press_dy} leaves no interior in height {h}'
            )
        avail_h = max(1, (h - 2) - dy_shift)
        resolved_cb = [inner_x0, inner_y0 + dy_shift, max(1, w - 2), avail_h]

    roles: dict[tuple[int, int], str] = {}
    face_y0 = y + dy_shift
    face_y1 = y + h  # exclusive
    base_role = (
        'hover_fill' if state == 'hover'
        else ('disabled_fill' if state == 'disabled' else 'fill')
    )
    for py in range(face_y0, face_y1):
        for px in range(x, x + w):
            if state in ('normal', 'hover') and py == face_y0 + 1 and x < px < x + w - 1:
                roles[(px, py)] = 'bevel_light'
            elif state == 'normal' and py == face_y1 - 2 and x < px < x + w - 1:
                roles[(px, py)] = 'bevel_dark'
            elif state == 'pressed' and py == face_y0 + 1 and x < px < x + w - 1:
                roles[(px, py)] = 'bevel_dark'
            else:
                roles[(px, py)] = base_role
    return roles, (x, face_y0, w, max(1, face_y1 - face_y0)), resolved_cb


def _rasterize_local_geometry(
    part: Mapping[str, Any],
    canvas_size: tuple[int, int],
    clip_bbox: tuple[int, int, int, int] | None,
) -> tuple[dict[tuple[int, int], str], tuple[int, int, int, int]]:
    """Rasterize a part's local geometry before attach_to translation.

    Returns ``(pixel_role_map, local_bbox)`` where role is ``'fill'`` or ``'fill2'``
    (or button bevel/state roles for ``ui_button``).
    """
    shape = part['shape']
    cw, ch = canvas_size
    roles: dict[tuple[int, int], str] = {}

    if shape == 'rect':
        x = int(part.get('x', 0))
        y = int(part.get('y', 0))
        w = int(part['w'])
        h = int(part['h'])
        if w < 1 or h < 1:
            raise PixelArtError(f"part {part['name']!r}: rect w and h must be >= 1")
        hollow = bool(part.get('hollow', False))
        for py in range(y, y + h):
            for px in range(x, x + w):
                if not hollow or px in (x, x + w - 1) or py in (y, y + h - 1):
                    roles[(px, py)] = 'fill'
        return roles, (x, y, w, h)

    if shape == 'ellipse':
        x = int(part.get('x', 0))
        y = int(part.get('y', 0))
        w = int(part['w'])
        h = int(part['h'])
        if w < 1 or h < 1:
            raise PixelArtError(f"part {part['name']!r}: ellipse w and h must be >= 1")
        body = _ellipse_points(x, y, w, h)
        if part.get('hollow', False):
            edge, _ = _interior_border(body, _NEIGHBORS_4, 1)
            pts = edge
        else:
            pts = body
        for p in pts:
            roles[p] = 'fill'
        return roles, (x, y, w, h)

    if shape in ('polygon', 'line'):
        raw_pts = part.get('points')
        if not isinstance(raw_pts, list) or len(raw_pts) < (3 if shape == 'polygon' else 2):
            raise PixelArtError(
                f"part {part['name']!r}: {shape} requires at least {3 if shape == 'polygon' else 2} points"
            )
        pts = [(int(p[0]), int(p[1])) for p in raw_pts]
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        min_x, max_x = min(xs), max(xs)
        min_y, max_y = min(ys), max(ys)
        bw = max_x - min_x + 1
        bh = max_y - min_y + 1

        if part.get('attach_to') is None:
            clip_bounds: tuple[int, int, int, int] | None = (-2, -2, cw + 1, ch + 1)
        else:
            if bw > MAX_POLY_SPAN or bh > MAX_POLY_SPAN or bw * bh > MAX_POLY_AREA:
                raise PixelArtError(
                    f"part {part['name']!r}: {shape} bounding box {bw}x{bh} exceeds safety limit "
                    f'({MAX_POLY_SPAN} span / {MAX_POLY_AREA} area)'
                )
            clip_bounds = None

        if shape == 'polygon':
            raw_body = _scanline_polygon_fill(pts, clip_bounds=clip_bounds)
            if part.get('hollow', False):
                edge, _ = _interior_border(raw_body, _NEIGHBORS_4, 1)
                for p in edge:
                    roles[p] = 'fill'
            else:
                for p in raw_body:
                    roles[p] = 'fill'
        else:
            for i in range(len(pts) - 1):
                ax, ay = pts[i]
                bx, by = pts[i + 1]
                if clip_bounds is not None:
                    clipped = _clip_segment_to_box(ax, ay, bx, by, *clip_bounds)
                    if clipped is None:
                        continue
                    seg_pts = _bresenham_line(*clipped)
                else:
                    seg_pts = _bresenham_line(ax, ay, bx, by)
                for p in seg_pts:
                    roles[p] = 'fill'

        eff_bbox = _bbox_from_points(set(roles.keys())) or (min_x, min_y, bw, bh)
        if clip_bounds is not None:
            return roles, eff_bbox
        return roles, (min_x, min_y, bw, bh)

    if shape in ('arrow', 'chevron', 'triangle'):
        direction = part.get('dir', part.get('direction'))
        if not isinstance(direction, str) or direction.lower() not in CARDINAL_DIRS:
            raise PixelArtError(
                f"part {part['name']!r}: {shape} requires dir in {CARDINAL_DIRS}, got {direction!r}"
            )
        direction = direction.lower()
        x = int(part.get('x', 0))
        y = int(part.get('y', 0))
        w = int(part['w'])
        h = int(part['h'])
        if w < 1 or h < 1:
            raise PixelArtError(f"part {part['name']!r}: {shape} w and h must be >= 1")
        if shape == 'triangle':
            body = _triangle_points(x, y, w, h, direction)
        elif shape == 'arrow':
            body = _arrow_points(x, y, w, h, direction)
        else:
            thickness = int(part.get('thickness', max(1, min(w, h) // 4)))
            body = _chevron_points(x, y, w, h, direction, thickness)
        if part.get('hollow', False):
            edge, _ = _interior_border(body, _NEIGHBORS_4, 1)
            body = edge
        for p in body:
            roles[p] = 'fill'
        return roles, (x, y, w, h)

    if shape == 'ui_button':
        btn_roles, btn_bbox, _ = _validate_and_resolve_ui_button(part)
        return btn_roles, btn_bbox

    if shape == 'checker':
        explicit_origin = 'w' in part and 'h' in part
        if explicit_origin:
            x = int(part.get('x', 0))
            y = int(part.get('y', 0))
            w = int(part['w'])
            h = int(part['h'])
        elif clip_bbox is not None:
            x, y, w, h = clip_bbox
        else:
            x, y, w, h = 0, 0, cw, ch
        phase_x = x if explicit_origin else 0
        phase_y = y if explicit_origin else 0
        step = max(1, int(part.get('step', 1)))
        ox = int(part.get('offset_x', 0))
        oy = int(part.get('offset_y', 0))
        has_fill2 = part.get('fill2') is not None
        for py in range(y, y + h):
            for px in range(x, x + w):
                cell = (((px - phase_x + ox) // step) + ((py - phase_y + oy) // step)) % 2
                if cell == 0:
                    roles[(px, py)] = 'fill'
                elif has_fill2:
                    roles[(px, py)] = 'fill2'
        return roles, (x, y, w, h)

    if shape == 'dots':
        if 'points' in part:
            pts = [(int(p[0]), int(p[1])) for p in part['points']]
            for p in pts:
                roles[p] = 'fill'
            bbox = _bbox_from_points(set(pts)) or (0, 0, 1, 1)
            return roles, bbox
        if 'w' in part and 'h' in part:
            x = int(part.get('x', 0))
            y = int(part.get('y', 0))
            w = int(part['w'])
            h = int(part['h'])
        elif clip_bbox is not None:
            x, y, w, h = clip_bbox
        else:
            x, y, w, h = 0, 0, cw, ch
        dx = max(1, int(part.get('dx', part.get('step', 2))))
        dy = max(1, int(part.get('dy', part.get('step', 2))))
        ox = int(part.get('offset_x', 0))
        oy = int(part.get('offset_y', 0))
        for py in range(y + oy, y + h, dy):
            for px in range(x + ox, x + w, dx):
                if x <= px < x + w and y <= py < y + h:
                    roles[(px, py)] = 'fill'
        return roles, (x, y, w, h)

    raise PixelArtError(f"part {part['name']!r}: unsupported shape {shape!r}")


def _resolve_clip_mask(
    clip_spec: Any,
    part_masks: Mapping[str, set[tuple[int, int]]],
    canvas_size: tuple[int, int],
) -> tuple[set[tuple[int, int]], tuple[int, int, int, int] | None]:
    """Evaluate a ``clip_to`` expression (or list of expressions) into an exact pixel mask."""
    cw, ch = canvas_size
    exprs = [clip_spec] if isinstance(clip_spec, str) else list(clip_spec)
    result: set[tuple[int, int]] | None = None
    primary_bbox: tuple[int, int, int, int] | None = None

    for expr in exprs:
        if not isinstance(expr, str):
            raise PixelArtError(f'scene-ir: clip_to item must be string, got {expr!r}')
        m = _CLIP_ERODE_RE.match(expr.strip())
        if not m:
            raise PixelArtError(f'scene-ir: invalid clip_to expression {expr!r}')
        neg, target, mod, erode_n = m.groups()
        if target == 'canvas':
            base = {(x, y) for y in range(ch) for x in range(cw)}
        elif target in part_masks:
            base = set(part_masks[target])
        else:
            raise PixelArtError(f'scene-ir: clip_to references unknown part {target!r}')

        if mod == 'interior':
            mask = _erode_mask(base, 1)
        elif mod and mod.startswith('erode('):
            mask = _erode_mask(base, int(erode_n))
        else:
            mask = base

        if neg == '!':
            all_canvas = {(x, y) for y in range(ch) for x in range(cw)}
            mask = all_canvas - mask
        elif primary_bbox is None:
            primary_bbox = _bbox_from_points(mask)

        result = mask if result is None else (result & mask)

    return (result if result is not None else set()), primary_bbox


def _mirror_point_map(
    pixel_map: dict[tuple[int, int], tuple[int, int, int, int]],
    axis: str,
    canvas_size: tuple[int, int],
) -> dict[tuple[int, int], tuple[int, int, int, int]]:
    cw, ch = canvas_size
    out = dict(pixel_map)
    if 'x' in axis:
        for (px, py), rgba in list(out.items()):
            mx = cw - 1 - px
            if 0 <= mx < cw:
                out.setdefault((mx, py), rgba)
    if 'y' in axis:
        for (px, py), rgba in list(out.items()):
            my = ch - 1 - py
            if 0 <= my < ch:
                out.setdefault((px, my), rgba)
    return out


def _apply_variant_override(
    ir: Mapping[str, Any], variant_name: str
) -> dict[str, Any]:
    variants = ir.get('variants') or {}
    if variant_name not in variants:
        raise PixelArtError(f'scene-ir: unknown variant {variant_name!r}')
    override = variants[variant_name] or {}
    merged = copy.deepcopy(dict(ir))
    merged.pop('variants', None)

    if 'background' in override:
        merged['background'] = override['background']
    if 'mirror' in override:
        merged['mirror'] = override['mirror']
    if 'palette' in override:
        pal = dict(merged.get('palette', {}))
        pal.update(override['palette'])
        merged['palette'] = pal

    part_overrides = override.get('parts') or {}
    if part_overrides:
        by_name = {p['name']: p for p in merged.get('parts', [])}
        for pname, fields in part_overrides.items():
            if pname not in by_name:
                raise PixelArtError(
                    f'scene-ir: variant {variant_name!r} references unknown part {pname!r}'
                )
            by_name[pname].update(fields)

    if 'add_parts' in override:
        merged.setdefault('parts', []).extend(copy.deepcopy(override['add_parts']))

    return merged


def _extract_part_dependencies(part: Mapping[str, Any]) -> set[str]:
    """Return part names referenced via ``attach_to`` or ``clip_to`` (excluding ``'canvas'``)."""
    deps: set[str] = set()
    if part.get('attach_to') is not None:
        parent_name, _, _, _ = _parse_attach_expr(str(part['attach_to']))
        if parent_name != 'canvas':
            deps.add(parent_name)
    clip_spec = part.get('clip_to')
    if clip_spec is not None:
        exprs = [clip_spec] if isinstance(clip_spec, str) else list(clip_spec)
        for expr in exprs:
            if not isinstance(expr, str):
                raise PixelArtError(f'scene-ir: clip_to item must be string, got {expr!r}')
            m = _CLIP_ERODE_RE.match(expr.strip())
            if not m:
                raise PixelArtError(f'scene-ir: invalid clip_to expression {expr!r}')
            _, target, _, _ = m.groups()
            if target != 'canvas':
                deps.add(target)
    return deps


def _topo_sort_parts(
    raw_parts: list[Any],
) -> list[tuple[int, Mapping[str, Any]]]:
    """Deterministically topologically sort parts by ``attach_to`` / ``clip_to`` dependencies."""
    parts_by_name: dict[str, tuple[int, Mapping[str, Any]]] = {}
    for idx, part in enumerate(raw_parts):
        if not isinstance(part, Mapping) or 'name' not in part or 'shape' not in part:
            raise PixelArtError('scene-ir: each part requires "name" and "shape"')
        name = str(part['name'])
        if name == 'canvas' or name in parts_by_name:
            raise PixelArtError(f'scene-ir: duplicate or reserved part name {name!r}')
        parts_by_name[name] = (idx, part)

    in_degree: dict[str, int] = {name: 0 for name in parts_by_name}
    dependents: dict[str, list[str]] = {name: [] for name in parts_by_name}

    for name, (_, part) in parts_by_name.items():
        deps = _extract_part_dependencies(part)
        for dep in deps:
            if dep == name:
                raise PixelArtError(f'scene-ir: cyclic dependency: part {name!r} references itself')
            if dep not in parts_by_name:
                raise PixelArtError(
                    f'scene-ir: part {name!r} references unknown part {dep!r}'
                )
            dependents[dep].append(name)
            in_degree[name] += 1

    ready: list[tuple[int, str]] = [
        (parts_by_name[name][0], name)
        for name, deg in in_degree.items()
        if deg == 0
    ]
    heapq.heapify(ready)
    ordered: list[tuple[int, Mapping[str, Any]]] = []

    while ready:
        idx, name = heapq.heappop(ready)
        ordered.append((idx, parts_by_name[name][1]))
        for child in dependents[name]:
            in_degree[child] -= 1
            if in_degree[child] == 0:
                heapq.heappush(ready, (parts_by_name[child][0], child))

    if len(ordered) != len(parts_by_name):
        cycle_names = sorted(name for name, deg in in_degree.items() if deg > 0)
        raise PixelArtError(
            f'scene-ir: cyclic attach_to/clip_to dependency detected among {cycle_names}'
        )
    return ordered


def compile_scene_ir(
    ir: Mapping[str, Any],
    *,
    variant: str | None = None,
    output_kind: str = 'auto',
) -> dict[str, Any]:
    """Compile a single ``scene-ir`` (or one named variant) into DPA JSON v1.

    Returns a dictionary containing:
    - ``spec``: standard DPA JSON v1 specification (100% compatible with ``pixelart.spec.render``)
    - ``image``: rendered RGBA ``PIL.Image.Image``
    - ``anchors``: dict of ``part_name -> {"bbox": [x, y, w, h], "anchors": {...}, "pixel_count": int}``
    """
    if not isinstance(ir, Mapping) or ir.get('kind') != 'scene-ir':
        raise PixelArtError('scene-ir: expected mapping with kind="scene-ir"')

    effective = _apply_variant_override(ir, variant) if variant is not None else dict(ir)
    cw, ch = dimensions(effective['size'])
    palette = effective.get('palette', {})
    if not isinstance(palette, Mapping):
        raise PixelArtError('scene-ir: palette must be an object')

    bg_rgba = _resolve_color(effective.get('background'), palette)
    canvas = Canvas(cw, ch, bg_rgba)
    img = canvas.image
    px_access = img.load()

    part_masks: dict[str, set[tuple[int, int]]] = {}
    part_meta: dict[str, dict[str, Any]] = {
        'canvas': {
            'bbox': [0, 0, cw, ch],
            'anchors': compute_anchors((0, 0, cw, ch)),
            'pixel_count': cw * ch,
        }
    }

    raw_parts = effective.get('parts', [])
    if not isinstance(raw_parts, list):
        raise PixelArtError('scene-ir: parts must be a list')

    # Phase 1: Resolve all geometry, clips, and anchors in topological dependency order
    # (decoupled from render z-order so z=-1 shadows can attach to z=0 bodies).
    topo_parts = _topo_sort_parts(raw_parts)
    compositing_queue: list[tuple[int, int, Mapping[str, Any], dict[tuple[int, int], tuple[int, int, int, int]]]] = []

    for decl_idx, part in topo_parts:
        name = str(part['name'])

        # Resolve clip mask first so pattern shapes can inherit clip bbox
        clip_mask: set[tuple[int, int]] | None = None
        clip_bbox: tuple[int, int, int, int] | None = None
        if part.get('clip_to') is not None:
            clip_mask, clip_bbox = _resolve_clip_mask(part['clip_to'], part_masks, (cw, ch))

        resolved_cb: list[int] | None = None
        if part['shape'] == 'ui_button':
            local_roles, local_bbox, resolved_cb = _validate_and_resolve_ui_button(part)
        else:
            local_roles, local_bbox = _rasterize_local_geometry(part, (cw, ch), clip_bbox)

        # Resolve attach_to relative positioning
        shift_x = shift_y = 0
        if part.get('attach_to') is not None:
            parent_name, parent_anchor, dx, dy = _parse_attach_expr(str(part['attach_to']))
            if parent_name not in part_meta:
                raise PixelArtError(
                    f'scene-ir: part {name!r} attaches to unknown part {parent_name!r}'
                )
            tx, ty = part_meta[parent_name]['anchors'][parent_anchor]
            tx += dx
            ty += dy
            self_anchor = str(part.get('anchor', 'tl'))
            if self_anchor not in ANCHOR_NAMES:
                raise PixelArtError(f'scene-ir: unknown anchor {self_anchor!r} on part {name!r}')
            local_anchors = compute_anchors(local_bbox)
            alx, aly = local_anchors[self_anchor]
            shift_x = tx - alx
            shift_y = ty - aly

        translated_roles = {
            (px + shift_x, py + shift_y): role for (px, py), role in local_roles.items()
        }
        translated_bbox = (
            local_bbox[0] + shift_x,
            local_bbox[1] + shift_y,
            local_bbox[2],
            local_bbox[3],
        )

        # Apply outline before clipping (interior border by default, matching Canvas.ellipse)
        fill_rgba = _resolve_color(part.get('fill', part.get('color')), palette)
        fill2_rgba = _resolve_color(part.get('fill2'), palette)
        outline_rgba = _resolve_color(part.get('outline'), palette)
        outline_nb = int(part.get('outline_neighborhood', 4))
        if outline_nb not in (4, 8):
            raise PixelArtError(
                f'scene-ir: part {name!r} outline_neighborhood must be 4 or 8, got {outline_nb}'
            )
        outline_mode = str(part.get('outline_mode', 'interior'))
        if outline_mode not in ('interior', 'exterior'):
            raise PixelArtError(
                f'scene-ir: part {name!r} outline_mode must be "interior" or "exterior"'
            )

        hover_rgba = _resolve_color(part.get('hover_fill'), palette) or (
            fill2_rgba if fill2_rgba is not None else (
                _adjust_rgba_brightness(fill_rgba, 22) if fill_rgba is not None else None
            )
        )
        disabled_rgba = _resolve_color(part.get('disabled_fill'), palette) or (
            _desaturate_rgba(fill_rgba) if fill_rgba is not None else None
        )
        bevel_light_rgba = _resolve_color(part.get('bevel_light'), palette) or (
            _adjust_rgba_brightness(fill_rgba, 28) if fill_rgba is not None else None
        )
        bevel_dark_rgba = _resolve_color(part.get('bevel_dark'), palette) or (
            _adjust_rgba_brightness(fill_rgba, -28) if fill_rgba is not None else None
        )

        role_colors = {
            'fill': fill_rgba,
            'fill2': fill2_rgba,
            'hover_fill': hover_rgba,
            'disabled_fill': disabled_rgba,
            'bevel_light': bevel_light_rgba,
            'bevel_dark': bevel_dark_rgba,
        }

        body_pts = set(translated_roles.keys())
        colored: dict[tuple[int, int], tuple[int, int, int, int]] = {}
        for pt, role in translated_roles.items():
            rgba = role_colors.get(role)
            if rgba is not None:
                colored[pt] = rgba

        if outline_rgba is not None and body_pts:
            offsets = _NEIGHBORS_4 if outline_nb == 4 else _NEIGHBORS_8
            if outline_mode == 'interior':
                edge, _ = _interior_border(body_pts, offsets, 1)
                for pt in edge:
                    colored[pt] = outline_rgba
            else:
                edge = _outline_validated(body_pts, outline_nb, 1)
                for pt in edge:
                    colored[pt] = outline_rgba
                body_pts = body_pts | edge

        # Per-part mirror
        part_mirror = str(part.get('mirror', 'none'))
        if part_mirror not in ('none', 'x', 'y', 'xy'):
            raise PixelArtError(f'scene-ir: part {name!r} invalid mirror {part_mirror!r}')
        if part_mirror != 'none':
            colored = _mirror_point_map(colored, part_mirror, (cw, ch))
            body_pts = set(colored.keys())

        # Surface clipping + canvas bounds clamping
        if clip_mask is not None:
            colored = {pt: c for pt, c in colored.items() if pt in clip_mask}
            final_mask = {pt for pt in body_pts if pt in clip_mask and 0 <= pt[0] < cw and 0 <= pt[1] < ch}
        else:
            colored = {pt: c for pt, c in colored.items() if 0 <= pt[0] < cw and 0 <= pt[1] < ch}
            final_mask = {pt for pt in body_pts if 0 <= pt[0] < cw and 0 <= pt[1] < ch}

        # Record mask & semantic anchors even if visible=False (useful for layout guides)
        part_masks[name] = final_mask
        actual_bbox = _bbox_from_points(final_mask) or translated_bbox
        meta_entry: dict[str, Any] = {
            'bbox': list(actual_bbox),
            'anchors': compute_anchors(actual_bbox),
            'pixel_count': len(final_mask),
        }
        if resolved_cb is not None:
            meta_entry['content_box'] = [
                resolved_cb[0] + shift_x,
                resolved_cb[1] + shift_y,
                resolved_cb[2],
                resolved_cb[3],
            ]
        part_meta[name] = meta_entry

        compositing_queue.append((int(part.get('z', 0)), decl_idx, part, colored))

    # Phase 2: Render & composite strictly by (z, decl_index)
    compositing_queue.sort(key=lambda item: (item[0], item[1]))
    for _, _, part, colored in compositing_queue:
        if not bool(part.get('visible', True)):
            continue
        for (px, py), rgba in colored.items():
            px_access[px, py] = rgba

    # Global mirror
    global_mirror = str(effective.get('mirror', 'none'))
    if global_mirror not in ('none', 'x', 'y', 'xy'):
        raise PixelArtError(f'scene-ir: invalid global mirror {global_mirror!r}')
    if global_mirror != 'none':
        canvas.mirror(global_mirror)

    # Export to standard DPA JSON v1
    v1_spec = _image_to_v1_spec(img, output_kind=output_kind)
    # Round-trip determinism guarantee
    rebuilt = render_v1(v1_spec)
    if rebuilt.tobytes() != img.tobytes():
        raise PixelArtError('scene-ir: compiled JSON v1 failed exact RGBA round-trip verification')

    return {
        'spec': v1_spec,
        'image': img,
        'anchors': part_meta,
    }


def _image_to_v1_spec(img: Image.Image, *, output_kind: str = 'auto') -> dict[str, Any]:
    if output_kind in ('auto', 'grid'):
        spec = image_to_spec(img)
        if output_kind == 'grid' and spec['kind'] != 'grid':
            raise PixelArtError(
                'scene-ir: image exceeds 62 colors and cannot be represented as kind="grid"'
            )
        return spec
    if output_kind == 'draw':
        w, h = img.size
        raw = img.tobytes()
        operations: list[dict[str, Any]] = []
        for y in range(h):
            x = 0
            while x < w:
                c = raw[(y * w + x) * 4 : (y * w + x + 1) * 4]
                end = x + 1
                while end < w and raw[(y * w + end) * 4 : (y * w + end + 1) * 4] == c:
                    end += 1
                if c != b'\x00\x00\x00\x00':
                    operations.append(
                        dict(op='rect', x=x, y=y, w=end - x, h=1, color=c.hex().upper())
                    )
                x = end
        return dict(version=1, kind='draw', size=[w, h], operations=operations)
    raise PixelArtError(f'scene-ir: unknown output_kind {output_kind!r}')


def compile_variants(
    ir: Mapping[str, Any],
    *,
    output_format: str = 'grid',
    columns: int | None = None,
) -> dict[str, Any]:
    """Compile all variants of a ``scene-ir`` into standard DPA JSON v1 specs.

    ``output_format`` supports:
    - ``"grid"``: dict mapping each variant name to a JSON v1 ``grid`` (or ``draw``) spec
    - ``"atlas"``: single JSON v1 ``atlas`` spec containing one cell per variant
    - ``"state-set"``: DPA ``state-set`` IR spec (base + regions + per-state patches)
    """
    variants = ir.get('variants')
    if not isinstance(variants, Mapping) or not variants:
        compiled = compile_scene_ir(ir)
        return {
            'output_format': output_format,
            'variants': {'default': compiled['spec']},
            'images': {'default': compiled['image']},
            'anchors': {'default': compiled['anchors']},
            'silhouette_consistent': True,
        }

    compiled_specs: dict[str, dict[str, Any]] = {}
    images: dict[str, Image.Image] = {}
    anchors: dict[str, dict[str, Any]] = {}
    silhouettes: list[bytes] = []

    for vname in variants:
        res = compile_scene_ir(ir, variant=vname, output_kind='grid' if output_format == 'grid' else 'auto')
        compiled_specs[vname] = res['spec']
        images[vname] = res['image']
        anchors[vname] = res['anchors']
        sil = bytes(1 if b > 0 else 0 for b in res['image'].getchannel('A').tobytes())
        silhouettes.append(sil)

    silhouette_consistent = all(s == silhouettes[0] for s in silhouettes[1:])

    if output_format == 'atlas':
        cols = columns if columns is not None else len(compiled_specs)
        atlas_spec = {
            'version': 1,
            'kind': 'atlas',
            'columns': max(1, min(cols, len(compiled_specs))),
            'cells': [{'name': name, 'spec': sp} for name, sp in compiled_specs.items()],
        }
        return {
            'output_format': 'atlas',
            'spec': atlas_spec,
            'variants': compiled_specs,
            'images': images,
            'anchors': anchors,
            'silhouette_consistent': silhouette_consistent,
        }

    if output_format == 'state-set':
        first_name = next(iter(compiled_specs))
        base_img = images[first_name]
        w, h = base_img.size
        base_raw = base_img.tobytes()
        regions = {
            pname: meta['bbox']
            for pname, meta in anchors[first_name].items()
            if pname != 'canvas' and meta['pixel_count'] > 0
        }
        states: dict[str, Any] = {}
        for vname, img in images.items():
            raw = img.tobytes()
            by_color: dict[str, list[list[int]]] = {}
            alpha_changed = False
            for y in range(h):
                for x in range(w):
                    off = (y * w + x) * 4
                    b_px = base_raw[off : off + 4]
                    v_px = raw[off : off + 4]
                    if b_px != v_px:
                        if b_px[3] != v_px[3]:
                            alpha_changed = True
                        by_color.setdefault(v_px.hex().upper(), []).append([x, y])
            ops = [
                {'op': 'points', 'points': pts, 'color': hex_col}
                for hex_col, pts in sorted(by_color.items())
            ]
            state_entry: dict[str, Any] = {
                'patches': [{'id': f'variant_{vname}', 'ops': ops}] if ops else [],
                'allow_alpha_delta': alpha_changed,
            }
            states[vname] = state_entry
        state_set_spec = {
            'version': 1,
            'kind': 'state-set',
            'base': compiled_specs[first_name],
            'regions': regions,
            'states': states,
        }
        return {
            'output_format': 'state-set',
            'spec': state_set_spec,
            'variants': compiled_specs,
            'images': images,
            'anchors': anchors,
            'silhouette_consistent': silhouette_consistent,
        }

    return {
        'output_format': 'grid',
        'variants': compiled_specs,
        'images': images,
        'anchors': anchors,
        'silhouette_consistent': silhouette_consistent,
    }


def _coerce_patch_value(field: str, raw_val: str) -> Any:
    low = raw_val.strip().lower()
    if field in ('visible', 'hollow'):
        return _parse_bool_str(raw_val)
    if field in (
        'x', 'y', 'w', 'h', 'step', 'dx', 'dy',
        'offset_x', 'offset_y', 'z', 'press_dy', 'thickness',
        'outline_neighborhood',
    ):
        return int(raw_val)
    if field == 'content_box':
        return _parse_int_tuple(raw_val, (2, 4))
    if field == 'points':
        return [_parse_pair_str(tok) for tok in raw_val.split()]
    if low in ('none', 'null', 'transparent') and field in (
        'fill', 'fill2', 'outline', 'hover_fill', 'disabled_fill',
        'bevel_light', 'bevel_dark', 'background', 'bg',
    ):
        return None
    return raw_val


def patch_ir(
    ir: Mapping[str, Any],
    ops: str | Sequence[str],
) -> dict[str, Any]:
    """Apply semicolon-separated incremental patch operations to a ``scene-ir`` dict.

    Supported operations:
    - ``SET pal.<key>=<val>`` / ``SET palette.<key>=<val>``
    - ``SET part.<name>.<field>=<val>``
    - ``SET bg=<val>`` / ``SET background=<val>`` / ``SET mirror=<val>`` / ``SET size=<w>,<h>``
    - ``DEL pal.<key>`` / ``DEL part.<name>`` / ``DEL part.<name>.<field>``
    """
    out = copy.deepcopy(dict(ir))
    palette = out.setdefault('palette', {})
    parts = out.setdefault('parts', [])
    parts_by_name = {
        p['name']: p for p in parts if isinstance(p, dict) and isinstance(p.get('name'), str)
    }

    if isinstance(ops, str):
        raw_ops = [chunk.strip() for chunk in re.split(r'[;\n]+', ops) if chunk.strip()]
    else:
        raw_ops = [str(chunk).strip() for chunk in ops if str(chunk).strip()]

    if not raw_ops:
        raise PixelArtError('patch: --ops must contain at least one operation')

    for op_str in raw_ops:
        tokens = shlex.split(op_str)
        if len(tokens) < 2:
            raise PixelArtError(f'patch: invalid operation {op_str!r}')
        verb = tokens[0].upper()
        target = ' '.join(tokens[1:])

        if verb == 'SET':
            if '=' not in target:
                raise PixelArtError(f'patch: SET requires key=value, got {op_str!r}')
            key, val = target.split('=', 1)
            key = key.strip()
            val = val.strip()
            if key in ('bg', 'background'):
                out['background'] = _coerce_patch_value('background', val)
            elif key == 'mirror':
                if val not in ('none', 'x', 'y', 'xy'):
                    raise PixelArtError(f'patch: invalid mirror {val!r}')
                out['mirror'] = val
            elif key == 'size':
                sep = 'x' if 'x' in val.lower() and ',' not in val else ','
                dims = [int(p.strip()) for p in val.lower().split(sep)]
                if len(dims) != 2:
                    raise PixelArtError(f'patch: size must be w,h or wxh, got {val!r}')
                out['size'] = dims
            elif key.startswith('pal.') or key.startswith('palette.'):
                pkey = key.split('.', 1)[1]
                palette[pkey] = None if val.lower() in ('none', 'null', 'transparent') else val
            elif key.startswith('part.'):
                rest = key[5:]
                if '.' not in rest:
                    raise PixelArtError(f'patch: expected part.<name>.<field>=val, got {op_str!r}')
                pname, pfield = rest.split('.', 1)
                if pname not in parts_by_name:
                    raise PixelArtError(f'patch: unknown part {pname!r}')
                parts_by_name[pname][pfield] = _coerce_patch_value(pfield, val)
            else:
                raise PixelArtError(f'patch: unsupported SET target {key!r}')
        elif verb == 'DEL':
            key = target.strip()
            if key.startswith('pal.') or key.startswith('palette.'):
                pkey = key.split('.', 1)[1]
                palette.pop(pkey, None)
            elif key.startswith('part.'):
                rest = key[5:]
                if '.' in rest:
                    pname, pfield = rest.split('.', 1)
                    if pname not in parts_by_name:
                        raise PixelArtError(f'patch: unknown part {pname!r}')
                    parts_by_name[pname].pop(pfield, None)
                else:
                    pname = rest
                    if pname not in parts_by_name:
                        raise PixelArtError(f'patch: unknown part {pname!r}')
                    parts[:] = [p for p in parts if p.get('name') != pname]
                    parts_by_name.pop(pname, None)
            else:
                raise PixelArtError(f'patch: unsupported DEL target {key!r}')
        else:
            raise PixelArtError(f'patch: unsupported operation verb {verb!r}; expected SET or DEL')

    return out


def _read_input(path: Path | None, use_stdin: bool) -> str:
    if use_stdin:
        return sys.stdin.read()
    if path is None:
        raise PixelArtError('scene-ir: provide an input file path or --stdin')
    return path.read_text(encoding='utf-8')


def _dump_json(payload: Any, *, compact: bool = False) -> str:
    if compact:
        return json.dumps(payload, ensure_ascii=False, separators=(',', ':'))
    return json.dumps(payload, ensure_ascii=False, indent=2)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description='Declarative Semantic Anchor IR (M3) & Surface Clipping Compiler.'
    )
    sub = p.add_subparsers(dest='command', required=True)

    for cmd_name in ('compile', 'render'):
        sp = sub.add_parser(cmd_name, help=f'{cmd_name.title()} a scene-ir JSON or .pdl file')
        sp.add_argument('input', nargs='?', type=Path, help='Input .json or .pdl file')
        sp.add_argument('--stdin', action='store_true', help='Read IR text from stdin')
        sp.add_argument(
            '--format',
            choices=('auto', 'json', 'pdl'),
            default='auto',
            help='Input format (default: auto)',
        )
        sp.add_argument('--variant', default=None, help='Compile/render a single named variant')
        sp.add_argument(
            '--output-format',
            choices=('grid', 'draw', 'atlas', 'state-set'),
            default='grid',
            help='Compiled output format (default: grid)',
        )
        sp.add_argument('--out', type=Path, default=None, help='Output JSON or PNG path')
        sp.add_argument(
            '--emit-anchors',
            action='store_true',
            help='Include resolved part bboxes and 9-anchor metadata (compile only)',
        )
        sp.add_argument(
            '--compact',
            action='store_true',
            help='Emit zero-indent compact JSON output',
        )
        if cmd_name == 'render':
            sp.add_argument(
                '--auto-repair',
                nargs='?',
                const='de-corner,de-stray,clamp-binary-alpha',
                default=None,
                help='Optional comma-separated pixel_repair rules applied before saving PNG',
            )
            sp.add_argument(
                '--text-view',
                action='store_true',
                help='Print text-view of rendered image to stdout',
            )
            sp.add_argument(
                '--view-mode',
                choices=('auto', 'ascii', 'half-block', 'value'),
                default='auto',
                help='Text view mode when --text-view is set (default: auto)',
            )

    pp = sub.add_parser('patch', help='Incrementally patch a scene-ir JSON or .pdl file and recompile')
    pp.add_argument('input', nargs='?', type=Path, help='Input .json or .pdl file')
    pp.add_argument('--in', dest='input_in', type=Path, default=None, help='Input .json or .pdl file')
    pp.add_argument('--stdin', action='store_true', help='Read IR text from stdin')
    pp.add_argument(
        '--ops',
        required=True,
        help='Semicolon-separated patch ops, e.g. "SET pal.R=#112233;SET part.roof.h=10"',
    )
    pp.add_argument(
        '--format',
        choices=('auto', 'json', 'pdl'),
        default='auto',
        help='Input format (default: auto)',
    )
    pp.add_argument('--variant', default=None, help='Compile/render a single named variant')
    pp.add_argument(
        '--output-format',
        choices=('grid', 'draw', 'atlas', 'state-set'),
        default='grid',
        help='Compiled output format (default: grid)',
    )
    pp.add_argument('--out', type=Path, default=None, help='Output compiled JSON or PNG path')
    pp.add_argument('--out-png', type=Path, default=None, help='Optional PNG render output path')
    pp.add_argument('--out-ir', type=Path, default=None, help='Optional patched scene-ir JSON output path')
    pp.add_argument('--emit-anchors', action='store_true', help='Include resolved anchor metadata')
    pp.add_argument('--compact', action='store_true', help='Emit zero-indent compact JSON output')
    pp.add_argument(
        '--auto-repair',
        nargs='?',
        const='de-corner,de-stray,clamp-binary-alpha',
        default=None,
        help='Optional comma-separated pixel_repair rules when rendering PNG',
    )
    pp.add_argument('--text-view', action='store_true', help='Print text-view of rendered image')
    return p


def main(argv: list[str] | None = None) -> int:
    _configure_streams()
    args = build_parser().parse_args(argv)
    try:
        input_path = getattr(args, 'input_in', None) or args.input
        raw_text = _read_input(input_path, args.stdin)
        ir = load_ir(raw_text, fmt=args.format)

        if args.command == 'patch':
            ir = patch_ir(ir, args.ops)
            if args.out_ir is not None:
                args.out_ir.parent.mkdir(parents=True, exist_ok=True)
                args.out_ir.write_text(_dump_json(ir, compact=args.compact), encoding='utf-8')
            if args.variant is not None or not ir.get('variants'):
                res = compile_scene_ir(
                    ir,
                    variant=args.variant,
                    output_kind='draw' if args.output_format == 'draw' else 'grid',
                )
                payload: Any = (
                    {'spec': res['spec'], 'anchors': res['anchors']}
                    if args.emit_anchors
                    else res['spec']
                )
                img = render_v1(res['spec'])
            else:
                res = compile_variants(ir, output_format=args.output_format)
                payload = res['spec'] if 'spec' in res else {
                    'variants': res['variants'],
                    'silhouette_consistent': res['silhouette_consistent'],
                }
                if args.emit_anchors:
                    payload = {'result': payload, 'anchors': res['anchors']}
                img = render_v1(res['spec']) if 'spec' in res else next(iter(res['images'].values()))

            repairs_count = 0
            if args.auto_repair:
                import pixel_repair

                rules = [r.strip() for r in args.auto_repair.split(',') if r.strip()]
                img, repairs = pixel_repair.repair_image(img, rules=rules)
                repairs_count = len(repairs)

            if args.out_png is not None:
                args.out_png.parent.mkdir(parents=True, exist_ok=True)
                img.save(args.out_png)

            if args.out is not None and args.out.suffix.lower() == '.png':
                args.out.parent.mkdir(parents=True, exist_ok=True)
                img.save(args.out)
                summary: dict[str, Any] = {'out': str(args.out), 'size': list(img.size)}
                if args.auto_repair:
                    summary['repairs_count'] = repairs_count
                print(_dump_json(summary, compact=args.compact))
            elif args.out is not None:
                args.out.parent.mkdir(parents=True, exist_ok=True)
                args.out.write_text(_dump_json(payload, compact=args.compact), encoding='utf-8')
                print(_dump_json({'out': str(args.out), 'size': list(img.size)}, compact=args.compact))
            else:
                print(_dump_json(payload, compact=args.compact))

            if args.text_view:
                import pixel_repair

                print(pixel_repair.render_text_view(img))
            return 0

        if args.command == 'compile':
            if args.variant is not None or not ir.get('variants'):
                res = compile_scene_ir(
                    ir,
                    variant=args.variant,
                    output_kind='draw' if args.output_format == 'draw' else 'grid',
                )
                payload = (
                    {'spec': res['spec'], 'anchors': res['anchors']}
                    if args.emit_anchors
                    else res['spec']
                )
            else:
                res = compile_variants(ir, output_format=args.output_format)
                payload = res['spec'] if 'spec' in res else {
                    'variants': res['variants'],
                    'silhouette_consistent': res['silhouette_consistent'],
                }
                if args.emit_anchors:
                    payload = {'result': payload, 'anchors': res['anchors']}
            text_out = _dump_json(payload, compact=args.compact)
            if args.out is not None:
                args.out.parent.mkdir(parents=True, exist_ok=True)
                args.out.write_text(text_out, encoding='utf-8')
            else:
                print(text_out)
            return 0

        # render
        if args.out is None:
            raise PixelArtError('render: --out <path.png> is required')
        if args.variant is not None or not ir.get('variants'):
            res = compile_scene_ir(ir, variant=args.variant)
            img = render_v1(res['spec'])
        else:
            res = compile_variants(ir, output_format='atlas')
            img = render_v1(res['spec'])

        render_summary: dict[str, Any] = {'out': str(args.out), 'size': list(img.size)}
        if args.auto_repair:
            import pixel_repair

            rules = [r.strip() for r in args.auto_repair.split(',') if r.strip()]
            img, repairs = pixel_repair.repair_image(img, rules=rules)
            render_summary['auto_repair'] = rules
            render_summary['repairs_count'] = len(repairs)

        args.out.parent.mkdir(parents=True, exist_ok=True)
        img.save(args.out)
        print(_dump_json(render_summary, compact=args.compact))
        if args.text_view:
            import pixel_repair

            print(pixel_repair.render_text_view(img, mode=args.view_mode))
        return 0
    except (OSError, ValueError) as exc:
        print(json.dumps({'error': str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
