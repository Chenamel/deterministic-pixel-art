"""Procedural pixel-art skeletal animation, pixel-perfect rotation, secondary motion, and smear frames.

Zero external dependencies beyond Python 3.10+ stdlib and Pillow.
Guarantees:
  - 100% integer pixel grid snapping and binary alpha (0 or 255).
  - Pixel-perfect rotation via Fast RotSprite (3x Scale3x -> fixed-point nearest rotate -> 1x)
    and CleanEdge (45-deg / 2:1 slope detection with high-priority outline protection).
  - Strictly zero off-palette colors and byte-for-byte cross-run determinism.
  - Direct export of numbered PNG frames + `animation.json` compatible with both
    `recipes/animation_export.py` and `recipes/export_aseprite.py`.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
from array import array
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
import hashlib
import json
import math
from pathlib import Path

_RECIPES_DIR = Path(__file__).resolve().parent
if str(_RECIPES_DIR) not in sys.path:
    sys.path.insert(0, str(_RECIPES_DIR))

from PIL import Image
from _common import PixelArtError, configure_stdio, entry
from pixelart.core import color as parse_dpa_color

RGBA = tuple[int, int, int, int]
TRANSPARENT: RGBA = (0, 0, 0, 0)

_FP_SHIFT = 16
_FP_ONE = 1 << _FP_SHIFT
_FP_HALF = 1 << (_FP_SHIFT - 1)


def _pack_rgba(rgba: RGBA) -> int:
    r, g, b, a = rgba
    if a < 128:
        return 0
    return r | (g << 8) | (b << 16) | (255 << 24)


def _unpack_rgba(val: int) -> RGBA:
    if (val >> 24) == 0:
        return TRANSPARENT
    return (val & 0xFF, (val >> 8) & 0xFF, (val >> 16) & 0xFF, 255)


def _binarize_rgba_image(img: Image.Image) -> tuple[array, int, int]:
    """Convert an RGBA image into a flat uint32 array with strict binary alpha."""
    rgba = img.convert('RGBA')
    w, h = rgba.size
    raw = bytearray(rgba.tobytes())
    # Enforce binary alpha in-place (a < 128 -> 0,0,0,0; a >= 128 -> r,g,b,255)
    for i in range(0, len(raw), 4):
        if raw[i + 3] < 128:
            raw[i] = 0
            raw[i + 1] = 0
            raw[i + 2] = 0
            raw[i + 3] = 0
        else:
            raw[i + 3] = 255
    pixels = array('I')
    pixels.frombytes(raw)
    if sys.byteorder != 'little':
        pixels.byteswap()
    return pixels, w, h


def _pixels_to_image(pixels: array, w: int, h: int) -> Image.Image:
    if sys.byteorder != 'little':
        out = array('I', pixels)
        out.byteswap()
        return Image.frombytes('RGBA', (w, h), out.tobytes())
    return Image.frombytes('RGBA', (w, h), pixels.tobytes())


def _normalize_angle(angle_deg: float) -> float:
    angle = float(angle_deg) % 360.0
    if abs(angle - 360.0) < 1e-9 or abs(angle) < 1e-9:
        return 0.0
    return angle


def _exact_cardinal_rotate(
    pixels: array, w: int, h: int, angle_deg: float
) -> tuple[array, int, int] | None:
    """Lossless exact 0/90/180/270 degree clockwise rotation."""
    angle = _normalize_angle(angle_deg)
    if abs(angle) < 1e-7:
        return array('I', pixels), w, h
    if abs(angle - 90.0) < 1e-7:
        # Clockwise 90: (x, y) -> (h - 1 - y, x)
        out = array('I', [0]) * (w * h)
        for y in range(h):
            row_off = y * w
            dst_x = h - 1 - y
            for x in range(w):
                out[x * h + dst_x] = pixels[row_off + x]
        return out, h, w
    if abs(angle - 180.0) < 1e-7:
        out = array('I', [0]) * (w * h)
        total = w * h
        for i in range(total):
            out[total - 1 - i] = pixels[i]
        return out, w, h
    if abs(angle - 270.0) < 1e-7:
        # Clockwise 270 (CCW 90): (x, y) -> (y, w - 1 - x)
        out = array('I', [0]) * (w * h)
        for y in range(h):
            row_off = y * w
            for x in range(w):
                out[(w - 1 - x) * h + y] = pixels[row_off + x]
        return out, h, w
    return None


def _scale3x_pixels(pixels: array, w: int, h: int) -> tuple[array, int, int]:
    """Pure-Python AdvMAME3x / Scale3x upscaler (zero off-palette colors)."""
    w3 = w * 3
    h3 = h * 3
    out = array('I', [0]) * (w3 * h3)

    for y in range(h):
        ym1 = y - 1
        yp1 = y + 1
        row_u = ym1 * w if ym1 >= 0 else -1
        row_m = y * w
        row_d = yp1 * w if yp1 < h else -1

        out_r0 = (y * 3) * w3
        out_r1 = out_r0 + w3
        out_r2 = out_r1 + w3

        for x in range(w):
            xm1 = x - 1
            xp1 = x + 1

            e = pixels[row_m + x]
            b = pixels[row_u + x] if row_u >= 0 else 0
            h_px = pixels[row_d + x] if row_d >= 0 else 0
            d = pixels[row_m + xm1] if xm1 >= 0 else 0
            f = pixels[row_m + xp1] if xp1 < w else 0

            ox = x * 3
            if b != h_px and d != f:
                a = pixels[row_u + xm1] if (row_u >= 0 and xm1 >= 0) else 0
                c = pixels[row_u + xp1] if (row_u >= 0 and xp1 < w) else 0
                g = pixels[row_d + xm1] if (row_d >= 0 and xm1 >= 0) else 0
                i_px = pixels[row_d + xp1] if (row_d >= 0 and xp1 < w) else 0

                e0 = d if d == b else e
                e1 = b if ((d == b and e != c) or (b == f and e != a)) else e
                e2 = f if b == f else e
                e3 = d if ((d == b and e != g) or (d == h_px and e != a)) else e
                e4 = e
                e5 = f if ((b == f and e != i_px) or (h_px == f and e != c)) else e
                e6 = d if d == h_px else e
                e7 = h_px if ((d == h_px and e != i_px) or (h_px == f and e != g)) else e
                e8 = f if h_px == f else e
            else:
                e0 = e1 = e2 = e3 = e4 = e5 = e6 = e7 = e8 = e

            out[out_r0 + ox] = e0
            out[out_r0 + ox + 1] = e1
            out[out_r0 + ox + 2] = e2
            out[out_r1 + ox] = e3
            out[out_r1 + ox + 1] = e4
            out[out_r1 + ox + 2] = e5
            out[out_r2 + ox] = e6
            out[out_r2 + ox + 1] = e7
            out[out_r2 + ox + 2] = e8

    return out, w3, h3


def _rotated_dimensions(w: int, h: int, angle_deg: float, expand: bool) -> tuple[int, int]:
    if not expand:
        return w, h
    rad = math.radians(_normalize_angle(angle_deg))
    c = abs(math.cos(rad))
    s = abs(math.sin(rad))
    out_w = max(1, int(math.ceil(w * c + h * s)))
    out_h = max(1, int(math.ceil(w * s + h * c)))
    return out_w, out_h


def rotate_fast_rotsprite(
    img: Image.Image,
    angle_deg: float,
    *,
    expand: bool = True,
) -> Image.Image:
    """Pixel-perfect Fast RotSprite rotation (clockwise positive, degrees).

    Pipeline:
      1. Binarize alpha (zero semi-transparent pixels).
      2. Exact transpose/flip for cardinal angles (0/90/180/270).
      3. 3x Scale3x/EPX upscale into flat uint32 buffer.
      4. Fixed-point center-offset integer nearest-neighbor inverse rotation
         sampled at 3x resolution and downsampled cleanly to 1x.
    """
    pixels, w, h = _binarize_rgba_image(img)
    cardinal = _exact_cardinal_rotate(pixels, w, h, angle_deg)
    if cardinal is not None:
        rot_px, rw, rh = cardinal
        if expand or (rw == w and rh == h):
            return _pixels_to_image(rot_px, rw, rh)
        # Center-crop/pad into (w, h) when expand=False
        canvas = Image.new('RGBA', (w, h), TRANSPARENT)
        src_img = _pixels_to_image(rot_px, rw, rh)
        canvas.paste(src_img, ((w - rw) // 2, (h - rh) // 2))
        return canvas

    scaled, w3, h3 = _scale3x_pixels(pixels, w, h)
    out_w, out_h = _rotated_dimensions(w, h, angle_deg, expand)

    rad = math.radians(_normalize_angle(angle_deg))
    # Fixed-point 16.16 cos/sin for strict cross-platform integer determinism
    cos_fp = int(round(math.cos(rad) * _FP_ONE))
    sin_fp = int(round(math.sin(rad) * _FP_ONE))

    # Source center in 3x space (in half-pixel fixed-point: (w3 - 1) / 2)
    scx_fp = ((w3 - 1) * _FP_ONE) >> 1
    scy_fp = ((h3 - 1) * _FP_ONE) >> 1
    # Destination center in 1x space, scaled by 3 into 3x space
    dcx_2 = out_w - 1  # 2 * dcx
    dcy_2 = out_h - 1  # 2 * dcy

    out = array('I', [0]) * (out_w * out_h)

    for y in range(out_h):
        # dy3 in half-units = 3 * (2*y - dcy_2) / 2
        dy3_half = 3 * (2 * y - dcy_2)
        base_sx = scx_fp + ((dy3_half * sin_fp) >> 1) + _FP_HALF
        base_sy = scy_fp + ((dy3_half * cos_fp) >> 1) + _FP_HALF
        row_off = y * out_w

        for x in range(out_w):
            dx3_half = 3 * (2 * x - dcx_2)
            # Inverse clockwise rotation:
            # sx = scx + dx*cos + dy*sin
            # sy = scy - dx*sin + dy*cos
            sx = (base_sx + ((dx3_half * cos_fp) >> 1)) >> _FP_SHIFT
            sy = (base_sy - ((dx3_half * sin_fp) >> 1)) >> _FP_SHIFT
            if 0 <= sx < w3 and 0 <= sy < h3:
                out[row_off + x] = scaled[sy * w3 + sx]

    return _pixels_to_image(out, out_w, out_h)


def _color_priority(val: int, highest_packed: int | None) -> tuple[int, int, int]:
    """Priority key for CleanEdge outline preservation (higher tuple wins).

    Transparent pixels have lowest priority. If `highest_packed` is set, it wins.
    Otherwise darker opaque colors (typically outlines) outrank lighter fills.
    """
    if (val >> 24) == 0:
        return (0, 0, 0)
    if highest_packed is not None and val == highest_packed:
        return (3, 0, val)
    r = val & 0xFF
    g = (val >> 8) & 0xFF
    b = (val >> 16) & 0xFF
    # Integer luminance approximation (lower luminance -> higher priority)
    luma = 77 * r + 150 * g + 29 * b
    return (2, -luma, -val)


def _higher_color(a: int, b: int, highest_packed: int | None) -> bool:
    if a == b:
        return False
    return _color_priority(a, highest_packed) > _color_priority(b, highest_packed)


def rotate_clean_edge(
    img: Image.Image,
    angle_deg: float,
    *,
    expand: bool = True,
    highest_color: RGBA | str | None = None,
    slope_enabled: bool = True,
) -> Image.Image:
    """Pixel-perfect CleanEdge rotation with 45-deg & 2:1 slope slicing and outline protection.

    Every output pixel is strictly sampled from the original input palette (zero blending,
    zero semi-transparency, deterministic fixed-point coordinates).
    """
    pixels, w, h = _binarize_rgba_image(img)
    cardinal = _exact_cardinal_rotate(pixels, w, h, angle_deg)
    if cardinal is not None:
        rot_px, rw, rh = cardinal
        if expand or (rw == w and rh == h):
            return _pixels_to_image(rot_px, rw, rh)
        canvas = Image.new('RGBA', (w, h), TRANSPARENT)
        src_img = _pixels_to_image(rot_px, rw, rh)
        canvas.paste(src_img, ((w - rw) // 2, (h - rh) // 2))
        return canvas

    highest_packed: int | None = None
    if highest_color is not None:
        highest_packed = _pack_rgba(parse_dpa_color(highest_color))

    out_w, out_h = _rotated_dimensions(w, h, angle_deg, expand)
    rad = math.radians(_normalize_angle(angle_deg))
    cos_fp = int(round(math.cos(rad) * _FP_ONE))
    sin_fp = int(round(math.sin(rad) * _FP_ONE))

    # Continuous center coordinates in fixed-point (pixel (ix, iy) spans [ix, ix+1) x [iy, iy+1))
    scx_fp = (w * _FP_ONE) >> 1
    scy_fp = (h * _FP_ONE) >> 1
    dcx_2 = out_w - 1
    dcy_2 = out_h - 1

    def get_px(ix: int, iy: int) -> int:
        if 0 <= ix < w and 0 <= iy < h:
            return pixels[iy * w + ix]
        return 0

    out = array('I', [0]) * (out_w * out_h)

    for y in range(out_h):
        dy_half = 2 * y - dcy_2
        base_u = scx_fp + ((dy_half * sin_fp) >> 1)
        base_v = scy_fp + ((dy_half * cos_fp) >> 1)
        row_off = y * out_w

        for x in range(out_w):
            dx_half = 2 * x - dcx_2
            u_fp = base_u + ((dx_half * cos_fp) >> 1)
            v_fp = base_v - ((dx_half * sin_fp) >> 1)

            ix = u_fp >> _FP_SHIFT
            iy = v_fp >> _FP_SHIFT
            if ix < -1 or ix > w or iy < -1 or iy > h:
                continue

            # Fractional position inside pixel [0, _FP_ONE)
            fx = u_fp - (ix << _FP_SHIFT)
            fy = v_fp - (iy << _FP_SHIFT)

            center = get_px(ix, iy)

            # Determine active quadrant and orient local axes (sx_dir, sy_dir) toward corner
            if fx < _FP_HALF:
                sx_dir = -1
                lx = fx  # in [0, 0.5)
            else:
                sx_dir = 1
                lx = _FP_ONE - 1 - fx

            if fy < _FP_HALF:
                sy_dir = -1
                ly = fy  # in [0, 0.5)
            else:
                sy_dir = 1
                ly = _FP_ONE - 1 - fy

            # Cardinal neighbors toward the active corner:
            # hor = horizontal neighbor in sx_dir, ver = vertical neighbor in sy_dir
            hor = get_px(ix + sx_dir, iy)
            ver = get_px(ix, iy + sy_dir)

            if hor == ver and hor != center:
                diag = get_px(ix + sx_dir, iy + sy_dir)
                # Outline/priority guard: only slice corner if diag doesn't form a higher-priority
                # crossing line with center
                allow_slice = (center != diag) or _higher_color(hor, center, highest_packed)
                if allow_slice:
                    picked = center
                    if slope_enabled:
                        # Check 2:1 shallow slope (extends horizontally past corner)
                        hor_outer = get_px(ix - sx_dir, iy + sy_dir)
                        # Check 2:1 steep slope (extends vertically past corner)
                        ver_outer = get_px(ix + sx_dir, iy - sy_dir)
                        is_shallow = (ver == hor_outer) and (hor != diag)
                        is_steep = (hor == ver_outer) and (ver != diag)
                        if is_shallow and not is_steep:
                            # Shallow 2:1 line: lx + 2 * ly < 0.75
                            if lx + (ly << 1) < ((_FP_ONE * 3) >> 2):
                                picked = hor
                        elif is_steep and not is_shallow:
                            # Steep 2:1 line: 2 * lx + ly < 0.75
                            if (lx << 1) + ly < ((_FP_ONE * 3) >> 2):
                                picked = hor
                        else:
                            # Standard 45-degree diagonal slice: lx + ly < 0.5
                            if lx + ly < _FP_HALF:
                                picked = hor
                    else:
                        if lx + ly < _FP_HALF:
                            picked = hor
                    out[row_off + x] = picked
                    continue

            out[row_off + x] = center

    return _pixels_to_image(out, out_w, out_h)


# ---------------------------------------------------------------------------
# Skeletal Rigging, Keyframes, Secondary Motion & Automatic Smear Frames
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SmearConfig:
    """Automatic smear-frame synthesis settings for fast-moving bones."""

    palette: tuple[RGBA, ...]
    angle_threshold_deg: float = 25.0
    speed_threshold_px: float = 4.0
    substeps: int = 6


@dataclass
class Bone:
    """Single pixel-art sprite attached to a skeletal hierarchy."""

    name: str
    sprite: Image.Image
    pivot: tuple[int, int]
    parent: str | None = None
    local_pos: tuple[float, float] = (0.0, 0.0)
    local_angle: float = 0.0
    z_index: int = 0
    rotation_mode: str = 'rotsprite'
    smear: SmearConfig | None = None


@dataclass(frozen=True)
class BonePose:
    """Per-bone keyframe offset/angle override."""

    dx: float = 0.0
    dy: float = 0.0
    angle: float = 0.0
    visible: bool = True
    z_offset: int = 0


@dataclass(frozen=True)
class Keyframe:
    """Keyframe at a 0-based frame index with per-bone poses and easing."""

    frame: int
    poses: Mapping[str, BonePose]
    easing: str = 'linear'


@dataclass
class VerletChain:
    """Deterministic Verlet particle chain for capes, scarves, or antennae."""

    name: str
    parent_bone: str
    attach_offset: tuple[float, float]
    segments: int
    segment_length: float
    color: RGBA
    outline_color: RGBA | None = None
    width_px: int = 3
    taper: bool = True
    z_index: int = -1
    gravity: tuple[float, float] = (0.0, 1.4)
    wind: tuple[float, float] = (-0.6, 0.0)
    damping: float = 0.82
    iterations: int = 5
    wind_fn: Callable[[int], tuple[float, float]] | None = None


@dataclass
class SpringSecondary:
    """Lightweight damped spring driving integer offset or squash-and-stretch."""

    name: str
    target_bone: str
    stiffness: float = 0.35
    damping: float = 0.65
    max_offset: float = 3.0


def _apply_easing(t: float, easing: str) -> float:
    t = max(0.0, min(1.0, t))
    if easing == 'linear':
        return t
    if easing == 'step':
        return 0.0 if t < 1.0 else 1.0
    if easing == 'ease_in':
        return t * t
    if easing == 'ease_out':
        return 1.0 - (1.0 - t) * (1.0 - t)
    if easing == 'ease_in_out':
        return 2.0 * t * t if t < 0.5 else 1.0 - ((-2.0 * t + 2.0) ** 2) * 0.5
    raise PixelArtError(f'unknown easing mode: {easing!r}')


def _rotate_point(x: float, y: float, angle_deg: float) -> tuple[float, float]:
    rad = math.radians(angle_deg)
    c = math.cos(rad)
    s = math.sin(rad)
    return (x * c - y * s, x * s + y * c)


def _rotate_sprite_with_pivot(
    sprite: Image.Image,
    pivot: tuple[int, int],
    angle_deg: float,
    mode: str,
) -> tuple[Image.Image, int, int]:
    """Rotate sprite and return (rotated_image, rotated_pivot_x, rotated_pivot_y)."""
    w, h = sprite.size
    px, py = pivot
    if mode == 'rotsprite':
        rotated = rotate_fast_rotsprite(sprite, angle_deg, expand=True)
    elif mode == 'clean_edge':
        rotated = rotate_clean_edge(sprite, angle_deg, expand=True)
    else:
        raise PixelArtError(f'unknown rotation_mode: {mode!r}')

    rw, rh = rotated.size
    # Pivot offset relative to sprite center
    rel_x = px - (w - 1) * 0.5
    rel_y = py - (h - 1) * 0.5
    rot_rx, rot_ry = _rotate_point(rel_x, rel_y, angle_deg)
    new_px = int(round((rw - 1) * 0.5 + rot_rx))
    new_py = int(round((rh - 1) * 0.5 + rot_ry))
    return rotated, new_px, new_py


def _blit_binary_rgba(
    dst: Image.Image,
    src: Image.Image,
    ox: int,
    oy: int,
) -> None:
    """Blit opaque pixels of `src` onto `dst` at integer `(ox, oy)` with zero blending."""
    dw, dh = dst.size
    sw, sh = src.size
    src_px, _, _ = _binarize_rgba_image(src)
    dst_px = dst.load()
    x_start = max(0, -ox)
    y_start = max(0, -oy)
    x_end = min(sw, dw - ox)
    y_end = min(sh, dh - oy)
    for sy in range(y_start, y_end):
        row_off = sy * sw
        dy = oy + sy
        for sx in range(x_start, x_end):
            val = src_px[row_off + sx]
            if val >> 24:
                dst_px[ox + sx, dy] = _unpack_rgba(val)


def _draw_bresenham_thick(
    pixels_set: set[tuple[int, int]],
    x0: int,
    y0: int,
    x1: int,
    y1: int,
    radius: int,
) -> None:
    """Rasterize an integer Bresenham segment with integer disk thickness."""
    dx = abs(x1 - x0)
    dy = -abs(y1 - y0)
    sx = 1 if x0 < x1 else -1
    sy = 1 if y0 < y1 else -1
    err = dx + dy
    cx, cy = x0, y0
    r2 = radius * radius
    while True:
        if radius <= 0:
            pixels_set.add((cx, cy))
        else:
            for oy in range(-radius, radius + 1):
                for ox in range(-radius, radius + 1):
                    if ox * ox + oy * oy <= r2:
                        pixels_set.add((cx + ox, cy + oy))
        if cx == x1 and cy == y1:
            break
        e2 = 2 * err
        if e2 >= dy:
            err += dy
            cx += sx
        if e2 <= dx:
            err += dx
            cy += sy


def _render_verlet_chain(
    canvas: Image.Image,
    nodes: Sequence[tuple[float, float]],
    chain: VerletChain,
) -> None:
    """Render Verlet particle chain onto canvas with strict binary alpha and optional outline."""
    w, h = canvas.size
    body: set[tuple[int, int]] = set()
    n = len(nodes)
    for i in range(n - 1):
        x0, y0 = int(round(nodes[i][0])), int(round(nodes[i][1]))
        x1, y1 = int(round(nodes[i + 1][0])), int(round(nodes[i + 1][1]))
        if chain.taper:
            # Slightly wider toward the tail for cape silhouette
            frac = i / max(1, n - 2)
            rad = max(0, int(round((chain.width_px * (0.6 + 0.5 * frac)) * 0.5)))
        else:
            rad = max(0, chain.width_px // 2)
        _draw_bresenham_thick(body, x0, y0, x1, y1, rad)

    px = canvas.load()
    if chain.outline_color is not None:
        outline: set[tuple[int, int]] = set()
        for bx, by in body:
            for ox, oy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                nb = (bx + ox, by + oy)
                if nb not in body:
                    outline.add(nb)
        oc = parse_dpa_color(chain.outline_color)
        for ox, oy in sorted(outline):
            if 0 <= ox < w and 0 <= oy < h:
                px[ox, oy] = oc

    fc = parse_dpa_color(chain.color)
    for bx, by in sorted(body):
        if 0 <= bx < w and 0 <= by < h:
            px[bx, by] = fc


@dataclass
class Rig:
    """Hierarchical integer-snapped pixel-art skeletal rig."""

    width: int
    height: int
    bones: dict[str, Bone] = field(default_factory=dict)
    chains: list[VerletChain] = field(default_factory=list)
    springs: list[SpringSecondary] = field(default_factory=list)

    def add_bone(self, bone: Bone) -> None:
        if bone.name in self.bones:
            raise PixelArtError(f'duplicate bone name: {bone.name!r}')
        self.bones[bone.name] = bone

    def add_chain(self, chain: VerletChain) -> None:
        self.chains.append(chain)

    def add_spring(self, spring: SpringSecondary) -> None:
        self.springs.append(spring)

    def _topological_order(self) -> list[str]:
        order: list[str] = []
        visiting: set[str] = set()
        visited: set[str] = set()

        def visit(name: str) -> None:
            if name in visited:
                return
            if name in visiting:
                raise PixelArtError(f'cyclic bone hierarchy at {name!r}')
            visiting.add(name)
            bone = self.bones[name]
            if bone.parent is not None:
                if bone.parent not in self.bones:
                    raise PixelArtError(
                        f'bone {name!r} references missing parent {bone.parent!r}'
                    )
                visit(bone.parent)
            visiting.remove(name)
            visited.add(name)
            order.append(name)

        for bone_name in sorted(self.bones):
            visit(bone_name)
        return order

    def _interpolate_poses(
        self, keyframes: Sequence[Keyframe], frame_index: int
    ) -> dict[str, BonePose]:
        if not keyframes:
            return {name: BonePose() for name in self.bones}
        sorted_kfs = sorted(keyframes, key=lambda k: k.frame)
        result: dict[str, BonePose] = {}
        for name in self.bones:
            # Find surrounding keyframes that specify this bone (or default)
            prev_kf = None
            next_kf = None
            for kf in sorted_kfs:
                if name in kf.poses:
                    if kf.frame <= frame_index:
                        prev_kf = kf
                    if kf.frame >= frame_index and next_kf is None:
                        next_kf = kf
            if prev_kf is None and next_kf is None:
                result[name] = BonePose()
            elif prev_kf is None:
                result[name] = next_kf.poses[name]
            elif next_kf is None or prev_kf.frame == next_kf.frame:
                result[name] = prev_kf.poses[name]
            else:
                p0 = prev_kf.poses[name]
                p1 = next_kf.poses[name]
                raw_t = (frame_index - prev_kf.frame) / (next_kf.frame - prev_kf.frame)
                t = _apply_easing(raw_t, prev_kf.easing)
                result[name] = BonePose(
                    dx=p0.dx + (p1.dx - p0.dx) * t,
                    dy=p0.dy + (p1.dy - p0.dy) * t,
                    angle=p0.angle + (p1.angle - p0.angle) * t,
                    visible=p0.visible if t < 1.0 else p1.visible,
                    z_offset=p0.z_offset if t < 0.5 else p1.z_offset,
                )
        return result

    def _solve_fk(
        self, order: Sequence[str], poses: Mapping[str, BonePose]
    ) -> dict[str, tuple[float, float, float]]:
        """Return world (wx, wy, world_angle_deg) for every bone."""
        world: dict[str, tuple[float, float, float]] = {}
        for name in order:
            bone = self.bones[name]
            pose = poses[name]
            lx = bone.local_pos[0] + pose.dx
            ly = bone.local_pos[1] + pose.dy
            la = bone.local_angle + pose.angle
            if bone.parent is None:
                world[name] = (lx, ly, la)
            else:
                px, py, pa = world[bone.parent]
                rx, ry = _rotate_point(lx, ly, pa)
                world[name] = (px + rx, py + ry, pa + la)
        return world

    def _synthesize_smear(
        self,
        bone: Bone,
        prev_world: tuple[float, float, float],
        curr_world: tuple[float, float, float],
    ) -> Image.Image | None:
        """Synthesize a palette-locked binary-alpha smear frame between prev and curr poses."""
        cfg = bone.smear
        if cfg is None or not cfg.palette:
            return None
        px0, py0, pa0 = prev_world
        px1, py1, pa1 = curr_world
        d_angle = abs(pa1 - pa0)
        d_pos = math.hypot(px1 - px0, py1 - py0)
        # Approximate tip displacement using furthest sprite corner from pivot
        w, h = bone.sprite.size
        piv_x, piv_y = bone.pivot
        max_r = max(
            math.hypot(cx - piv_x, cy - piv_y)
            for cx in (0, w - 1)
            for cy in (0, h - 1)
        )
        tip_arc = max_r * math.radians(d_angle)
        if d_angle < cfg.angle_threshold_deg and (d_pos + tip_arc) < cfg.speed_threshold_px:
            return None

        substeps = max(2, int(cfg.substeps))
        # Map each canvas pixel -> highest substep index (recency) that touched it
        coverage: dict[tuple[int, int], int] = {}
        for s in range(substeps):
            # Sample strictly before final crisp frame (t in [0.15, 0.90])
            frac = 0.15 + 0.75 * (s / max(1, substeps - 1))
            wx = int(round(px0 + (px1 - px0) * frac))
            wy = int(round(py0 + (py1 - py0) * frac))
            ang = pa0 + (pa1 - pa0) * frac
            rot_img, rpx, rpy = _rotate_sprite_with_pivot(
                bone.sprite, bone.pivot, ang, bone.rotation_mode
            )
            ox = wx - rpx
            oy = wy - rpy
            rot_arr, rw, rh = _binarize_rgba_image(rot_img)
            for sy in range(rh):
                dy = oy + sy
                if not (0 <= dy < self.height):
                    continue
                row_off = sy * rw
                for sx in range(rw):
                    dx = ox + sx
                    if 0 <= dx < self.width and (rot_arr[row_off + sx] >> 24):
                        coverage[(dx, dy)] = s

        if not coverage:
            return None

        # Map recency (substeps - 1 = newest -> palette[0] highlight; 0 = oldest -> palette[-1] trail)
        ramp = [parse_dpa_color(c) for c in cfg.palette]
        n_colors = len(ramp)
        smear_img = Image.new('RGBA', (self.width, self.height), TRANSPARENT)
        smear_px = smear_img.load()
        for (dx, dy), s_idx in coverage.items():
            # Oldest (s_idx=0) -> ramp[-1]; Newest (s_idx=substeps-1) -> ramp[0]
            decay = 1.0 - (s_idx / max(1, substeps - 1))
            ci = min(n_colors - 1, int(decay * n_colors))
            color_val = ramp[ci]
            if color_val[3] >= 128:
                smear_px[dx, dy] = (color_val[0], color_val[1], color_val[2], 255)
        return smear_img

    def render_frames(
        self,
        keyframes: Sequence[Keyframe],
        frame_count: int,
    ) -> list[Image.Image]:
        """Render `frame_count` deterministic integer-snapped RGBA frames."""
        if frame_count < 1:
            raise PixelArtError('frame_count must be >= 1')
        order = self._topological_order()

        # Initialize Verlet chain states deterministically at frame 0
        poses0 = self._interpolate_poses(keyframes, 0)
        world0 = self._solve_fk(order, poses0)
        chain_pos: dict[str, list[list[float]]] = {}
        chain_prev: dict[str, list[list[float]]] = {}
        for chain in self.chains:
            px, py, pa = world0[chain.parent_bone]
            rx, ry = _rotate_point(chain.attach_offset[0], chain.attach_offset[1], pa)
            ax, ay = px + rx, py + ry
            pts = [
                [ax + i * chain.wind[0] * 0.5, ay + i * chain.segment_length]
                for i in range(chain.segments)
            ]
            chain_pos[chain.name] = [list(p) for p in pts]
            chain_prev[chain.name] = [list(p) for p in pts]

        # Initialize damped spring states
        spring_disp: dict[str, list[float]] = {s.name: [0.0, 0.0] for s in self.springs}
        spring_vel: dict[str, list[float]] = {s.name: [0.0, 0.0] for s in self.springs}

        frames: list[Image.Image] = []
        prev_world: dict[str, tuple[float, float, float]] | None = None

        for frame_idx in range(frame_count):
            poses = self._interpolate_poses(keyframes, frame_idx)
            world = self._solve_fk(order, poses)

            # Update damped springs driven by target bone velocity
            if prev_world is not None:
                for sp in self.springs:
                    if sp.target_bone not in world:
                        continue
                    vx_b = world[sp.target_bone][0] - prev_world[sp.target_bone][0]
                    vy_b = world[sp.target_bone][1] - prev_world[sp.target_bone][1]
                    disp = spring_disp[sp.name]
                    vel = spring_vel[sp.name]
                    for axis, impulse in ((0, -vx_b * 0.5), (1, -vy_b * 0.5)):
                        force = -sp.stiffness * disp[axis] + impulse
                        vel[axis] = (vel[axis] + force) * sp.damping
                        disp[axis] = max(
                            -sp.max_offset, min(sp.max_offset, disp[axis] + vel[axis])
                        )
                    wx, wy, wa = world[sp.target_bone]
                    world[sp.target_bone] = (wx + disp[0], wy + disp[1], wa)

            # Update Verlet chains
            for chain in self.chains:
                px, py, pa = world[chain.parent_bone]
                rx, ry = _rotate_point(chain.attach_offset[0], chain.attach_offset[1], pa)
                ax, ay = px + rx, py + ry
                pts = chain_pos[chain.name]
                prev_pts = chain_prev[chain.name]
                wind = chain.wind_fn(frame_idx) if chain.wind_fn is not None else chain.wind
                gx = chain.gravity[0] + wind[0]
                gy = chain.gravity[1] + wind[1]

                # Pin root node 0
                pts[0][0], pts[0][1] = ax, ay
                prev_pts[0][0], prev_pts[0][1] = ax, ay

                for i in range(1, chain.segments):
                    cx, cy = pts[i]
                    vx = (cx - prev_pts[i][0]) * chain.damping
                    vy = (cy - prev_pts[i][1]) * chain.damping
                    prev_pts[i][0], prev_pts[i][1] = cx, cy
                    pts[i][0] = cx + vx + gx
                    pts[i][1] = cy + vy + gy

                # Distance constraint relaxation
                for _ in range(chain.iterations):
                    pts[0][0], pts[0][1] = ax, ay
                    for i in range(chain.segments - 1):
                        dx = pts[i + 1][0] - pts[i][0]
                        dy = pts[i + 1][1] - pts[i][1]
                        dist = math.hypot(dx, dy)
                        if dist < 1e-6:
                            continue
                        diff = (dist - chain.segment_length) / dist
                        if i == 0:
                            pts[i + 1][0] -= dx * diff
                            pts[i + 1][1] -= dy * diff
                        else:
                            pts[i][0] += dx * diff * 0.5
                            pts[i][1] += dy * diff * 0.5
                            pts[i + 1][0] -= dx * diff * 0.5
                            pts[i + 1][1] -= dy * diff * 0.5

            # Build render queue sorted by (z_index, kind_order, name)
            # kind_order: 0=chain, 1=smear, 2=bone
            canvas = Image.new('RGBA', (self.width, self.height), TRANSPARENT)
            draw_items: list[tuple[int, int, str, object]] = []

            for chain in self.chains:
                draw_items.append((chain.z_index, 0, chain.name, ('chain', chain)))

            for name in order:
                bone = self.bones[name]
                pose = poses[name]
                if not pose.visible:
                    continue
                z_eff = bone.z_index + pose.z_offset
                if prev_world is not None and bone.smear is not None:
                    smear_img = self._synthesize_smear(bone, prev_world[name], world[name])
                    if smear_img is not None:
                        draw_items.append((z_eff, 1, name, ('smear', smear_img)))
                draw_items.append((z_eff, 2, name, ('bone', bone, world[name])))

            draw_items.sort(key=lambda item: (item[0], item[1], item[2]))

            for _, _, _, payload in draw_items:
                tag = payload[0]
                if tag == 'chain':
                    ch = payload[1]
                    _render_verlet_chain(canvas, [(p[0], p[1]) for p in chain_pos[ch.name]], ch)
                elif tag == 'smear':
                    _blit_binary_rgba(canvas, payload[1], 0, 0)
                elif tag == 'bone':
                    bone_obj, (wx, wy, wa) = payload[1], payload[2]
                    # Integer grid snap before compositing
                    snap_x = int(round(wx))
                    snap_y = int(round(wy))
                    rot_img, rpx, rpy = _rotate_sprite_with_pivot(
                        bone_obj.sprite, bone_obj.pivot, wa, bone_obj.rotation_mode
                    )
                    _blit_binary_rgba(canvas, rot_img, snap_x - rpx, snap_y - rpy)

            frames.append(canvas)
            prev_world = dict(world)

        return frames


def export_rig_animation(
    frames: Sequence[Image.Image],
    durations_ms: Sequence[int],
    actions: Sequence[Mapping[str, object]],
    out_dir: str | Path,
    *,
    force: bool = False,
) -> dict:
    """Write deterministic PNG frames + `animation.json` compatible with animation_export & export_aseprite."""
    if not frames:
        raise PixelArtError('export_rig_animation: at least one frame is required')
    if len(frames) != len(durations_ms):
        raise PixelArtError('export_rig_animation: frames and durations_ms length mismatch')

    target = Path(out_dir)
    if target.exists() and not force:
        raise PixelArtError(f'output directory already exists: {target}; pass --force to overwrite')
    target.mkdir(parents=True, exist_ok=True)

    frame_entries = []
    file_hashes: dict[str, str] = {}
    for i, (img, dur) in enumerate(zip(frames, durations_ms)):
        fname = f'frame-{i:04d}.png'
        fpath = target / fname
        # Deterministic PNG save (optimize=False, fixed compress_level)
        img.convert('RGBA').save(fpath, format='PNG', compress_level=9)
        file_hashes[fname] = hashlib.sha256(fpath.read_bytes()).hexdigest()
        frame_entries.append({'image': fname, 'duration_ms': int(dur)})

    manifest = {
        'version': 1,
        'kind': 'png-animation',
        'frames': frame_entries,
        'actions': [
            {
                'name': str(a['name']),
                'range': [int(a['range'][0]), int(a['range'][1])],
                'direction': str(a.get('direction', 'forward')),
            }
            for a in actions
        ],
    }
    manifest_path = target / 'animation.json'
    manifest_bytes = (json.dumps(manifest, indent=2, ensure_ascii=False) + '\n').encode('utf-8')
    manifest_path.write_bytes(manifest_bytes)
    file_hashes['animation.json'] = hashlib.sha256(manifest_bytes).hexdigest()

    return {
        'out_dir': str(target.resolve()),
        'animation_json': str(manifest_path.resolve()),
        'frame_count': len(frames),
        'actions': [a['name'] for a in manifest['actions']],
        'sha256': file_hashes,
    }


# ---------------------------------------------------------------------------
# Built-in Demo: `knight_idle_slash` (with Verlet cape & Sword Smear Frame)
# ---------------------------------------------------------------------------


def _sprite_from_rows(rows: Sequence[str], palette: Mapping[str, RGBA | None]) -> Image.Image:
    h = len(rows)
    w = len(rows[0])
    img = Image.new('RGBA', (w, h), TRANSPARENT)
    px = img.load()
    for y, row in enumerate(rows):
        for x, ch in enumerate(row):
            col = palette.get(ch)
            if col is not None:
                px[x, y] = col
    return img


def build_knight_idle_slash(
    rotation_mode: str = 'rotsprite',
) -> tuple[Rig, list[Keyframe], list[int], list[dict]]:
    """Build the built-in `knight_idle_slash` procedural rigged character demo (48x48, 10 frames)."""
    pal: dict[str, RGBA | None] = {
        '.': None,
        'K': (20, 22, 32, 255),      # Outline
        'S': (155, 168, 190, 255),   # Steel mid
        'H': (220, 232, 248, 255),   # Steel highlight
        'D': (92, 104, 126, 255),    # Steel shadow
        'G': (236, 192, 64, 255),    # Gold trim
        'R': (196, 48, 56, 255),     # Crimson plume/cape
        'B': (110, 68, 44, 255),     # Leather belt/boots
        'V': (42, 52, 74, 255),      # Visor slit
        'W': (248, 252, 255, 255),   # Blade glint
    }

    head_sprite = _sprite_from_rows(
        [
            '....RRR...',
            '...KRRRK..',
            '..KKHHKK..',
            '.KHHSSSHK.',
            '.KHSVVVSK.',
            '.KDSSSSDK.',
            '..KDDDDK..',
            '...KKKK...',
        ],
        pal,
    )
    torso_sprite = _sprite_from_rows(
        [
            '.KKKKKKKK.',
            'KHHSSSSDDK',
            'KHSSGGSSDK',
            'KSSGGGGSSK',
            'KDSSSSSSDK',
            'KBBBBBBBBK',
            '.KDDDDDDK.',
            '..KKKKKK..',
        ],
        pal,
    )
    legs_sprite = _sprite_from_rows(
        [
            '.KKK..KKK.',
            '.KDK..KDK.',
            '.KBK..KBK.',
            'KBBK..KBBK',
            'KKKK..KKKK',
        ],
        pal,
    )
    shield_sprite = _sprite_from_rows(
        [
            '.KKKKKK.',
            'KGGGGGGK',
            'KGSSSSGK',
            'KGSGGSGK',
            'KGDDDDGK',
            '.KGGGGK.',
            '..KKKK..',
        ],
        pal,
    )
    sword_sprite = _sprite_from_rows(
        [
            '..KW..',
            '..KHK.',
            '..KHK.',
            '..KSK.',
            '..KSK.',
            '..KSK.',
            '..KDK.',
            '..KDK.',
            'KKGGKK',
            'KGGGGK',
            '..KBK.',
            '..KGB.',
            '..KKK.',
        ],
        pal,
    )

    rig = Rig(width=48, height=48)
    rig.add_bone(
        Bone(
            name='torso',
            sprite=torso_sprite,
            pivot=(5, 4),
            parent=None,
            local_pos=(22.0, 26.0),
            z_index=0,
            rotation_mode=rotation_mode,
        )
    )
    rig.add_bone(
        Bone(
            name='legs',
            sprite=legs_sprite,
            pivot=(5, 0),
            parent='torso',
            local_pos=(0.0, 4.0),
            z_index=-1,
            rotation_mode=rotation_mode,
        )
    )
    rig.add_bone(
        Bone(
            name='head',
            sprite=head_sprite,
            pivot=(5, 7),
            parent='torso',
            local_pos=(0.0, -4.0),
            z_index=2,
            rotation_mode=rotation_mode,
        )
    )
    rig.add_bone(
        Bone(
            name='shield',
            sprite=shield_sprite,
            pivot=(4, 3),
            parent='torso',
            local_pos=(-6.0, 1.0),
            z_index=3,
            rotation_mode=rotation_mode,
        )
    )
    rig.add_bone(
        Bone(
            name='sword',
            sprite=sword_sprite,
            pivot=(3, 10),
            parent='torso',
            local_pos=(6.0, 0.0),
            local_angle=15.0,
            z_index=4,
            rotation_mode=rotation_mode,
            smear=SmearConfig(
                palette=(
                    (248, 252, 255, 255),  # Highlight
                    (220, 232, 248, 255),  # Midtone
                    (155, 168, 190, 255),  # Trail
                ),
                angle_threshold_deg=30.0,
                speed_threshold_px=5.0,
                substeps=7,
            ),
        )
    )

    # Verlet cape trailing behind torso
    rig.add_chain(
        VerletChain(
            name='cape',
            parent_bone='torso',
            attach_offset=(-3.0, -2.0),
            segments=5,
            segment_length=2.8,
            color=(196, 48, 56, 255),
            outline_color=(20, 22, 32, 255),
            width_px=3,
            taper=True,
            z_index=-2,
            gravity=(0.0, 1.2),
            wind=(-0.9, 0.0),
            damping=0.80,
            wind_fn=lambda f: (-1.4 - 0.6 * math.sin(f * 1.1), -0.2 * math.cos(f * 0.9)),
        )
    )

    # Subtle spring on head plume/bob
    rig.add_spring(SpringSecondary(name='head_bob', target_bone='head', stiffness=0.4, damping=0.6))

    # 10 frames: [0..3] idle, [4..9] slash with rapid swing from frame 5 -> 6 -> 7
    keyframes = [
        Keyframe(
            frame=0,
            poses={
                'torso': BonePose(dx=0.0, dy=0.0, angle=0.0),
                'head': BonePose(angle=0.0),
                'sword': BonePose(angle=0.0),
                'shield': BonePose(dx=0.0, dy=0.0),
            },
            easing='ease_in_out',
        ),
        Keyframe(
            frame=2,
            poses={
                'torso': BonePose(dx=0.0, dy=1.0, angle=0.0),
                'head': BonePose(dy=0.5, angle=3.0),
                'sword': BonePose(angle=8.0),
                'shield': BonePose(dy=1.0),
            },
            easing='ease_in_out',
        ),
        Keyframe(
            frame=3,
            poses={
                'torso': BonePose(dx=0.0, dy=0.0, angle=0.0),
                'head': BonePose(dy=0.0, angle=0.0),
                'sword': BonePose(angle=2.0),
                'shield': BonePose(dy=0.0),
            },
            easing='linear',
        ),
        # Slash anticipation (wind-up)
        Keyframe(
            frame=4,
            poses={
                'torso': BonePose(dx=-2.0, dy=0.0, angle=-8.0),
                'head': BonePose(angle=-6.0),
                'sword': BonePose(dx=-1.0, dy=-2.0, angle=-55.0),
                'shield': BonePose(dx=-1.0, dy=1.0),
            },
            easing='ease_in',
        ),
        Keyframe(
            frame=5,
            poses={
                'torso': BonePose(dx=-2.0, dy=-1.0, angle=-10.0),
                'head': BonePose(angle=-8.0),
                'sword': BonePose(dx=-1.0, dy=-3.0, angle=-75.0),
                'shield': BonePose(dx=-2.0, dy=1.0),
            },
            easing='linear',
        ),
        # High-speed downward slash! (triggers automatic Smear Frame: -75 -> +65 = 140 deg!)
        Keyframe(
            frame=6,
            poses={
                'torso': BonePose(dx=3.0, dy=1.0, angle=12.0),
                'head': BonePose(angle=8.0),
                'sword': BonePose(dx=2.0, dy=1.0, angle=65.0),
                'shield': BonePose(dx=-2.0, dy=0.0),
            },
            easing='ease_out',
        ),
        # Follow-through
        Keyframe(
            frame=7,
            poses={
                'torso': BonePose(dx=4.0, dy=2.0, angle=15.0),
                'head': BonePose(angle=10.0),
                'sword': BonePose(dx=2.0, dy=2.0, angle=105.0),
                'shield': BonePose(dx=-2.0, dy=1.0),
            },
            easing='ease_out',
        ),
        # Recovery
        Keyframe(
            frame=9,
            poses={
                'torso': BonePose(dx=0.0, dy=0.0, angle=0.0),
                'head': BonePose(angle=0.0),
                'sword': BonePose(dx=0.0, dy=0.0, angle=0.0),
                'shield': BonePose(dx=0.0, dy=0.0),
            },
            easing='linear',
        ),
    ]

    durations_ms = [140, 140, 140, 140, 90, 80, 60, 80, 100, 120]
    actions = [
        {'name': 'idle', 'range': [0, 4], 'direction': 'forward'},
        {'name': 'slash', 'range': [4, 10], 'direction': 'forward'},
    ]
    return rig, keyframes, durations_ms, actions


def build_parser() -> argparse.ArgumentParser:
    cli = argparse.ArgumentParser(
        description='Procedural pixel-art skeletal animation & pixel-perfect rotation engine.'
    )
    cli.add_argument(
        '--demo',
        choices=('knight_idle_slash',),
        default='knight_idle_slash',
        help='Built-in rigged demo character to render.',
    )
    cli.add_argument(
        '--rotation',
        choices=('rotsprite', 'clean_edge'),
        default='rotsprite',
        help='Pixel-perfect rotation kernel (default: rotsprite).',
    )
    cli.add_argument('--out-dir', type=Path, required=True, help='Output directory for frames + animation.json.')
    cli.add_argument('--aseprite', type=Path, default=None, help='Optional path to also export .aseprite.')
    cli.add_argument('--force', action='store_true', help='Overwrite existing output directory/files.')
    cli.add_argument('--compact', action='store_true', help='Emit compact single-line JSON output.')
    return cli


def main(argv: Sequence[str] | None = None) -> None:
    configure_stdio()
    cli = build_parser()
    args = cli.parse_args(argv)
    rig, keyframes, durations_ms, actions = build_knight_idle_slash(args.rotation)
    frames = rig.render_frames(keyframes, len(durations_ms))
    report = export_rig_animation(frames, durations_ms, actions, args.out_dir, force=args.force)
    if args.aseprite is not None:
        import export_aseprite as ase

        ase_report = ase.export_from_animation(
            report['animation_json'],
            args.aseprite,
            layer_name=args.demo,
            force=args.force,
            verify=True,
        )
        report['aseprite'] = ase_report
    print(json.dumps(report, ensure_ascii=False, separators=(',', ':') if args.compact else None))


if __name__ == '__main__':
    entry(main)
