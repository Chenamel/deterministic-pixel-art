"""Deterministic 2:1 pixel-art isometric primitives and heightmap scene builder.

Zero external dependencies beyond Python 3.10+ stdlib and Pillow.
Enforces strict 2:1 pixel-art staircases (2px horizontal per 1px vertical), zero
non-standard slope jaggies, zero isolated pixels, and direct export to DPA JSON v1
(`kind: "grid"`) + PNG.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
from collections.abc import Callable, Mapping, Sequence
import hashlib
import json
from pathlib import Path

_RECIPES_DIR = Path(__file__).resolve().parent
if str(_RECIPES_DIR) not in sys.path:
    sys.path.insert(0, str(_RECIPES_DIR))

from PIL import Image
from _common import PixelArtError, configure_stdio, entry, make_preview
from pixelart.core import Canvas, color as parse_dpa_color

RGBA = tuple[int, int, int, int]
TRANSPARENT: RGBA = (0, 0, 0, 0)

# Deterministic single-character symbol alphabet for DPA JSON v1 `grid` export
_GRID_ALPHABET = (
    'ABCDEFGHIJKLMNOPQRSTUVWXYZ'
    'abcdefghijklmnopqrstuvwxyz'
    '0123456789'
    '!@#$%^&*()-_=+[]{}|;:<>?/~'
)


def _as_image(canvas: Canvas | Image.Image) -> Image.Image:
    if isinstance(canvas, Canvas):
        return canvas.image
    if isinstance(canvas, Image.Image):
        return canvas
    raise PixelArtError(f'expected pixelart.Canvas or PIL.Image.Image, got {type(canvas).__name__}')


def _put_clipped(img: Image.Image, coords: Sequence[tuple[int, int]], rgba: RGBA) -> None:
    if rgba[3] == 0:
        return
    w, h = img.size
    px = img.load()
    for x, y in coords:
        if 0 <= x < w and 0 <= y < h:
            px[x, y] = rgba


def _diamond_scanlines(cx: int, cy: int, wx: int, wy: int) -> list[tuple[int, int, int]]:
    """Return exact 2:1 parallelogram/diamond scanlines `(y, x_left, x_right)`.

    Every edge moves strictly by 2px horizontal per 1px vertical.
    Top tip is 2px wide `[tx - 1, tx]`, bottom tip is 2px wide.
    For a symmetric tile (`wx == wy == s`), total width is `4*s - 2` and height is `2*s`,
    centered at `(cx, cy)` with `top_y = cy - s`, achieving 100% gap-free tessellation
    on grid step `(2*s, s)`.
    """
    if wx < 1 or wy < 1:
        raise PixelArtError(f'iso dimensions must be >= 1, got wx={wx}, wy={wy}')
    tx = cx
    ty = cy - ((wx + wy) // 2)
    total_rows = wx + wy
    lines: list[tuple[int, int, int]] = []
    for dy in range(total_rows):
        if dy < wy:
            x_left = tx - 1 - 2 * dy
        else:
            x_left = tx - 2 * wy + 1 + 2 * (dy - wy)

        if dy < wx:
            x_right = tx + 2 * dy
        else:
            x_right = tx + 2 * wx - 2 - 2 * (dy - wx)

        lines.append((ty + dy, x_left, x_right))
    return lines


def iso_tile(
    canvas: Canvas | Image.Image,
    cx: int,
    cy: int,
    rx: int,
    ry: int,
    fill: RGBA | str,
    outline: RGBA | str | None = None,
) -> set[tuple[int, int]]:
    """Draw an exact 2:1 isometric diamond floor tile centered at `(cx, cy)`.

    Enforces strict 2:1 ratio (`rx == 2 * ry`, with `ry >= 1`).
    Returns the set of painted integer pixel coordinates.
    """
    if ry < 1 or rx != 2 * ry:
        raise PixelArtError(
            f'iso_tile requires strict 2:1 ratio rx == 2 * ry with ry >= 1; got rx={rx}, ry={ry}'
        )
    img = _as_image(canvas)
    fill_rgba = parse_dpa_color(fill)
    outline_rgba = parse_dpa_color(outline) if outline is not None else None

    lines = _diamond_scanlines(cx, cy, ry, ry)
    body: set[tuple[int, int]] = set()
    border: set[tuple[int, int]] = set()

    n_rows = len(lines)
    for idx, (y, x0, x1) in enumerate(lines):
        for x in range(x0, x1 + 1):
            body.add((x, y))
        if outline_rgba is not None:
            if idx == 0 or idx == n_rows - 1:
                for x in range(x0, x1 + 1):
                    border.add((x, y))
            else:
                # Exact 2px horizontal steps on both left and right edges
                border.add((x0, y))
                border.add((x0 + 1, y))
                border.add((x1 - 1, y))
                border.add((x1, y))

    _put_clipped(img, sorted(body), fill_rgba)
    if outline_rgba is not None:
        _put_clipped(img, sorted(border), outline_rgba)
    return body


def iso_box(
    canvas: Canvas | Image.Image,
    cx: int,
    cy: int,
    wx: int,
    wy: int,
    h: int,
    top_color: RGBA | str,
    left_color: RGBA | str,
    right_color: RGBA | str,
    outline: RGBA | str | None = None,
    shadow_color: RGBA | str | None = None,
    *,
    inner_edge_color: RGBA | str | None = None,
    shadow_offset: tuple[int, int] = (2, 1),
) -> set[tuple[int, int]]:
    """Draw a 3-face 2:1 isometric box with optional 1px outline and ground contact shadow.

    Parameters:
      - `(cx, cy)`: Center of the box's TOP face.
      - `wx`: Extent in 2:1 steps along the down-right (+X) iso axis (each step = +2x, +1y).
      - `wy`: Extent in 2:1 steps along the down-left (+Y) iso axis (each step = -2x, +1y).
      - `h`: Vertical height in integer pixels (>= 1).
      - `top_color`, `left_color`, `right_color`: Face fill colors.
      - `outline`: Optional 1px outer silhouette outline color.
      - `shadow_color`: Optional ground contact shadow color (drawn beneath base before box).
      - `inner_edge_color`: Optional subtle 1px crease along the inner Y-junction ridges.
    """
    if wx < 1 or wy < 1 or h < 1:
        raise PixelArtError(f'iso_box requires wx, wy, h >= 1; got ({wx}, {wy}, {h})')

    img = _as_image(canvas)
    c_top = parse_dpa_color(top_color)
    c_left = parse_dpa_color(left_color)
    c_right = parse_dpa_color(right_color)
    c_outline = parse_dpa_color(outline) if outline is not None else None
    c_inner = parse_dpa_color(inner_edge_color) if inner_edge_color is not None else None
    c_shadow = parse_dpa_color(shadow_color) if shadow_color is not None else None

    lines = _diamond_scanlines(cx, cy, wx, wy)
    ty = lines[0][0]
    tx = cx

    # Optional ground contact shadow at base (shifted by shadow_offset)
    if c_shadow is not None:
        sox, soy = shadow_offset
        shadow_pts: list[tuple[int, int]] = []
        for y, x0, x1 in lines:
            sy = y + h + soy
            for x in range(x0 + sox, x1 + sox + 1):
                shadow_pts.append((x, sy))
        _put_clipped(img, shadow_pts, c_shadow)

    top_pts: set[tuple[int, int]] = set()
    for y, x0, x1 in lines:
        for x in range(x0, x1 + 1):
            top_pts.add((x, y))

    # Front spine splits the 2px front tip `[front_x_left, front_x_right]` cleanly:
    # left face gets up to front_x_left, right face starts at front_x_right.
    front_x_left = tx + 2 * wx - 2 * wy - 1
    front_x_right = front_x_left + 1

    left_pts: set[tuple[int, int]] = set()
    for s in range(wx):
        col_x0 = tx - 2 * wy + 1 + 2 * s
        col_x1 = col_x0 + 1
        y_start = ty + wy + s + 1
        cols = (col_x0,) if col_x0 == front_x_left else (col_x0, col_x1)
        for dy in range(h):
            for x in cols:
                left_pts.add((x, y_start + dy))

    right_pts: set[tuple[int, int]] = set()
    for r in range(wy):
        col_x1 = tx + 2 * wx - 2 - 2 * r
        col_x0 = col_x1 - 1
        y_start = ty + wx + r + 1
        cols = (col_x1,) if col_x1 == front_x_right else (col_x0, col_x1)
        for dy in range(h):
            for x in cols:
                right_pts.add((x, y_start + dy))

    all_pts = top_pts | left_pts | right_pts

    _put_clipped(img, sorted(top_pts), c_top)
    _put_clipped(img, sorted(left_pts), c_left)
    _put_clipped(img, sorted(right_pts), c_right)

    # Optional inner Y-junction ridge highlight/crease
    if c_inner is not None:
        inner_pts: set[tuple[int, int]] = set()
        # Top-to-left & top-to-right bottom border of top face
        for y, x0, x1 in lines:
            if y >= ty + wy:
                inner_pts.add((x0, y))
                if x0 + 1 <= front_x_left:
                    inner_pts.add((x0 + 1, y))
            if y >= ty + wx:
                inner_pts.add((x1, y))
                if x1 - 1 >= front_x_right:
                    inner_pts.add((x1 - 1, y))
        # Central vertical spine (left side of spine)
        spine_y0 = ty + wx + wy
        for dy in range(h):
            inner_pts.add((front_x_left, spine_y0 + dy))
        _put_clipped(img, sorted(inner_pts & all_pts), c_inner)

    # Outer 1px silhouette outline (exact 4-connected interior boundary of the box silhouette)
    if c_outline is not None:
        outer_pts: list[tuple[int, int]] = []
        for x, y in sorted(all_pts):
            if (
                (x - 1, y) not in all_pts
                or (x + 1, y) not in all_pts
                or (x, y - 1) not in all_pts
                or (x, y + 1) not in all_pts
            ):
                outer_pts.append((x, y))
        _put_clipped(img, outer_pts, c_outline)

    return all_pts


def iso_grid_to_screen(
    origin_x: int,
    origin_y: int,
    gx: int,
    gy: int,
    gz: int = 0,
    *,
    tile_ry: int = 4,
    unit_h: int = 4,
) -> tuple[int, int]:
    """Project integer 3D grid coordinates `(gx, gy, gz)` to 2:1 screen pixel center."""
    sx = origin_x + (gx - gy) * (2 * tile_ry)
    sy = origin_y + (gx + gy) * tile_ry - gz * unit_h
    return sx, sy


def iso_prism(
    canvas: Canvas | Image.Image,
    origin_x: int,
    origin_y: int,
    footprint: Sequence[tuple[int, int]],
    h: int,
    top_color: RGBA | str,
    left_color: RGBA | str,
    right_color: RGBA | str,
    outline: RGBA | str | None = None,
    shadow_color: RGBA | str | None = None,
    *,
    tile_ry: int = 4,
    z_base: int = 0,
    unit_h: int = 4,
) -> set[tuple[int, int]]:
    """Extrude a 2D isometric grid footprint into a prism in deterministic painter's order."""
    painted: set[tuple[int, int]] = set()
    # Back-to-front painter's order: ascending (gx + gy), then gx, gy
    ordered = sorted(set(footprint), key=lambda p: (p[0] + p[1], p[0], p[1]))
    for gx, gy in ordered:
        sx, sy = iso_grid_to_screen(
            origin_x, origin_y, gx, gy, z_base, tile_ry=tile_ry, unit_h=unit_h
        )
        # Shift sy upward by h so the prism sits cleanly on z_base
        painted |= iso_box(
            canvas,
            sx,
            sy - h,
            tile_ry,
            tile_ry,
            h,
            top_color,
            left_color,
            right_color,
            outline=outline,
            shadow_color=shadow_color,
        )
    return painted


def iso_extrude(
    canvas: Canvas | Image.Image,
    origin_x: int,
    origin_y: int,
    heightmap: Sequence[Sequence[int]],
    *,
    tile_ry: int = 4,
    unit_h: int = 4,
    top_color: RGBA | str = '#D4A56A',
    left_color: RGBA | str = '#A87943',
    right_color: RGBA | str = '#7A532B',
    outline: RGBA | str | None = '#221B18',
    shadow_color: RGBA | str | None = None,
    inner_edge_color: RGBA | str | None = None,
    color_fn: Callable[[int, int, int], tuple[RGBA | str, RGBA | str, RGBA | str]] | None = None,
) -> set[tuple[int, int]]:
    """Stack and render a 2D integer heightmap in strict back-to-front painter's order.

    Each cell `heightmap[gy][gx] = level` stacks `level` cubes of height `unit_h`
    from `gz = 0` to `level - 1`.
    """
    cells: list[tuple[int, int, int]] = []
    for gy, row in enumerate(heightmap):
        for gx, level in enumerate(row):
            if level > 0:
                cells.append((gx, gy, int(level)))

    # Painter's sort: back-to-front by (gx + gy), then gx, gy
    cells.sort(key=lambda item: (item[0] + item[1], item[0], item[1]))
    painted: set[tuple[int, int]] = set()
    for gx, gy, level in cells:
        for gz in range(level):
            sx, sy = iso_grid_to_screen(
                origin_x, origin_y, gx, gy, gz, tile_ry=tile_ry, unit_h=unit_h
            )
            if color_fn is not None:
                c_top, c_left, c_right = color_fn(gx, gy, gz)
            else:
                c_top, c_left, c_right = top_color, left_color, right_color
            painted |= iso_box(
                canvas,
                sx,
                sy - unit_h,
                tile_ry,
                tile_ry,
                unit_h,
                c_top,
                c_left,
                c_right,
                outline=outline,
                shadow_color=shadow_color if gz == 0 else None,
                inner_edge_color=inner_edge_color,
            )
    return painted


def image_to_dpa_grid_spec(img: Image.Image) -> dict:
    """Convert an RGBA image into a deterministic DPA JSON v1 `grid` specification."""
    rgba_img = img.convert('RGBA')
    w, h = rgba_img.size
    raw = rgba_img.tobytes()

    color_to_sym: dict[RGBA, str] = {}
    palette: dict[str, str | None] = {}
    sym_idx = 0

    rows: list[str] = []
    for y in range(h):
        row_chars: list[str] = []
        base = y * w * 4
        for x in range(w):
            off = base + x * 4
            rgba = (raw[off], raw[off + 1], raw[off + 2], raw[off + 3])
            if rgba[3] == 0:
                if '.' not in palette:
                    palette['.'] = None
                row_chars.append('.')
                continue
            sym = color_to_sym.get(rgba)
            if sym is None:
                if sym_idx >= len(_GRID_ALPHABET):
                    raise PixelArtError(
                        f'image_to_dpa_grid_spec: exceeds {_GRID_ALPHABET!r} symbol capacity'
                    )
                sym = _GRID_ALPHABET[sym_idx]
                sym_idx += 1
                color_to_sym[rgba] = sym
                if rgba[3] == 255:
                    palette[sym] = f'#{rgba[0]:02X}{rgba[1]:02X}{rgba[2]:02X}'
                else:
                    palette[sym] = f'#{rgba[0]:02X}{rgba[1]:02X}{rgba[2]:02X}{rgba[3]:02X}'
            row_chars.append(sym)
        rows.append(''.join(row_chars))

    return {
        'version': 1,
        'kind': 'grid',
        'size': [w, h],
        'palette': palette,
        'rows': rows,
    }


def build_iso_crate_tower() -> Image.Image:
    """Build the built-in `iso_crate_tower` 2:1 isometric diorama (96x96)."""
    cv = Canvas(96, 96, background=None)
    origin_x, origin_y = 48, 46
    tile_ry = 5
    unit_h = 8

    # 1. 4x4 stone courtyard floor using exact tessellated 2:1 tiles
    for gy in range(4):
        for gx in range(4):
            sx, sy = iso_grid_to_screen(
                origin_x, origin_y, gx, gy, 0, tile_ry=tile_ry, unit_h=unit_h
            )
            fill = '#5D6B7E' if (gx + gy) % 2 == 0 else '#515E70'
            iso_tile(cv, sx, sy, 2 * tile_ry, tile_ry, fill=fill, outline='#323B48')

    # 2. Stacked crate & stone tower heightmap
    heightmap = [
        [2, 1, 0, 0],
        [3, 2, 1, 0],
        [1, 1, 0, 0],
        [0, 0, 0, 0],
    ]

    def material_colors(gx: int, gy: int, gz: int) -> tuple[str, str, str]:
        if gz == 0:
            # Stone plinth base
            return ('#94A3B8', '#64748B', '#475569')
        if gz == 2:
            # Reinforced golden-banded top crate
            return ('#F2C96B', '#C9963B', '#8E6220')
        # Classic wooden crate
        return ('#D6A164', '#A6723C', '#744B24')

    iso_extrude(
        cv,
        origin_x,
        origin_y,
        heightmap,
        tile_ry=tile_ry,
        unit_h=unit_h,
        outline='#1D191E',
        shadow_color='#2C3440',
        inner_edge_color='#E6C38E',
        color_fn=material_colors,
    )
    return cv.image


def export_iso_scene(
    img: Image.Image,
    out_dir: str | Path,
    name: str = 'iso_crate_tower',
    *,
    force: bool = False,
) -> dict:
    """Export an isometric scene as deterministic PNG + DPA JSON v1 `grid` + 3x preview."""
    target = Path(out_dir)
    if target.exists() and not force:
        raise PixelArtError(f'output directory already exists: {target}; pass --force to overwrite')
    target.mkdir(parents=True, exist_ok=True)

    png_path = target / f'{name}.png'
    json_path = target / f'{name}.json'
    preview_path = target / 'preview.png'

    img.convert('RGBA').save(png_path, format='PNG', compress_level=9)
    spec_dict = image_to_dpa_grid_spec(img)
    json_bytes = (json.dumps(spec_dict, indent=2, ensure_ascii=False) + '\n').encode('utf-8')
    json_path.write_bytes(json_bytes)
    make_preview(img, 3, '243449').save(preview_path, format='PNG', compress_level=9)

    return {
        'out_dir': str(target.resolve()),
        'png': str(png_path.resolve()),
        'json': str(json_path.resolve()),
        'preview': str(preview_path.resolve()),
        'size': list(img.size),
        'palette_size': len(spec_dict['palette']),
        'sha256': {
            f'{name}.png': hashlib.sha256(png_path.read_bytes()).hexdigest(),
            f'{name}.json': hashlib.sha256(json_bytes).hexdigest(),
        },
    }


def build_parser() -> argparse.ArgumentParser:
    cli = argparse.ArgumentParser(
        description='Deterministic 2:1 pixel-art isometric primitives and scene builder.'
    )
    cli.add_argument(
        '--demo',
        choices=('iso_crate_tower',),
        default='iso_crate_tower',
        help='Built-in isometric scene demo to generate.',
    )
    cli.add_argument('--out-dir', type=Path, required=True, help='Output directory.')
    cli.add_argument('--force', action='store_true', help='Overwrite existing outputs.')
    cli.add_argument('--compact', action='store_true', help='Emit compact single-line JSON output.')
    return cli


def main(argv: Sequence[str] | None = None) -> None:
    configure_stdio()
    cli = build_parser()
    args = cli.parse_args(argv)
    img = build_iso_crate_tower()
    report = export_iso_scene(img, args.out_dir, name=args.demo, force=args.force)
    print(json.dumps(report, ensure_ascii=False, separators=(',', ':') if args.compact else None))


if __name__ == '__main__':
    entry(main)
