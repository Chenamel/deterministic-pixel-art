"""Deterministic 2D Fixed-Point SDF + Smooth-Minimum (smin) CSG Organic Builder.

Replaces antialiased vector/SVG workflows with 100% integer-pixel, binary-alpha,
byte-deterministic pixel art synthesis. Exports both RGBA PNG and standard DPA
JSON v1 (`kind: "grid"`) specifications.

Zero external dependencies beyond Python 3.10+ standard library and Pillow.
"""
from __future__ import annotations

import argparse
from collections import deque
from io import BytesIO
import json
import math
from pathlib import Path
import sys

sys.dont_write_bytecode = True
from typing import Callable

from PIL import Image

try:
    from recipes._common import configure_stdio
except (ImportError, SystemExit):
    try:
        from _common import configure_stdio
    except (ImportError, SystemExit):
        def configure_stdio() -> None:
            for stream in (sys.stdout, sys.stderr):
                if stream is None or not hasattr(stream, "reconfigure"):
                    continue
                try:
                    stream.reconfigure(encoding="utf-8", errors="replace")
                except (OSError, ValueError, LookupError):
                    try:
                        stream.reconfigure(errors="replace")
                    except (OSError, ValueError):
                        pass

# Fixed-point scale (Q16.16) for deterministic quantized distance evaluation
FIXED_SCALE = 65536

# Standard 4x4 Bayer ordered dithering threshold matrix (values 0..15)
BAYER_4X4: tuple[tuple[int, ...], ...] = (
    (0, 8, 2, 10),
    (12, 4, 14, 6),
    (3, 11, 1, 9),
    (15, 7, 13, 5),
)

SDF = Callable[[float, float], float]


# ---------------------------------------------------------------------------
# Fixed-Point Helpers
# ---------------------------------------------------------------------------

def to_fixed(value: float) -> int:
    """Convert float distance to deterministic Q16.16 fixed-point integer."""
    return int(round(value * FIXED_SCALE))


def from_fixed(value: int) -> float:
    """Convert Q16.16 fixed-point integer back to float."""
    return value / FIXED_SCALE


# ---------------------------------------------------------------------------
# 2D SDF Primitives
# ---------------------------------------------------------------------------

def circle(cx: float, cy: float, r: float) -> SDF:
    """Exact 2D signed distance to a circle centered at (cx, cy) with radius r."""
    def _eval(x: float, y: float) -> float:
        return math.hypot(x - cx, y - cy) - r
    return _eval


def ellipse(cx: float, cy: float, rx: float, ry: float) -> SDF:
    """2D signed distance approximation to an axis-aligned ellipse (1px-accurate near boundary)."""
    inv_rx = 1.0 / rx
    inv_ry = 1.0 / ry
    inv_rx2 = inv_rx * inv_rx
    inv_ry2 = inv_ry * inv_ry

    def _eval(x: float, y: float) -> float:
        px = x - cx
        py = y - cy
        k0 = math.hypot(px * inv_rx, py * inv_ry)
        if k0 < 1e-9:
            return -min(rx, ry)
        k1 = math.hypot(px * inv_rx2, py * inv_ry2)
        return k0 * (k0 - 1.0) / k1
    return _eval


def round_rect(cx: float, cy: float, hw: float, hh: float, r: float = 0.0) -> SDF:
    """Exact 2D signed distance to a rounded rectangle centered at (cx, cy)."""
    r = min(r, hw, hh)
    bx = hw - r
    by = hh - r

    def _eval(x: float, y: float) -> float:
        qx = abs(x - cx) - bx
        qy = abs(y - cy) - by
        out_d = math.hypot(max(qx, 0.0), max(qy, 0.0))
        in_d = min(max(qx, qy), 0.0)
        return out_d + in_d - r
    return _eval


def capsule(ax: float, ay: float, bx: float, by: float, r: float) -> SDF:
    """Exact 2D signed distance to a capsule (line segment AB inflated by radius r)."""
    bax = bx - ax
    bay = by - ay
    ba_dot = bax * bax + bay * bay

    def _eval(x: float, y: float) -> float:
        pax = x - ax
        pay = y - ay
        h = 0.0 if ba_dot < 1e-12 else max(0.0, min(1.0, (pax * bax + pay * bay) / ba_dot))
        return math.hypot(pax - bax * h, pay - bay * h) - r
    return _eval


def segment(ax: float, ay: float, bx: float, by: float, thickness: float = 1.0) -> SDF:
    """Exact 2D signed distance to a segment AB with given stroke thickness."""
    return capsule(ax, ay, bx, by, thickness * 0.5)


# ---------------------------------------------------------------------------
# CSG Boolean Operations
# ---------------------------------------------------------------------------

def union(a: SDF, b: SDF) -> SDF:
    """Hard boolean union: min(a, b)."""
    def _eval(x: float, y: float) -> float:
        da = a(x, y)
        db = b(x, y)
        return da if da < db else db
    return _eval


def subtract(a: SDF, b: SDF) -> SDF:
    """Hard boolean subtraction (a minus b): max(a, -b)."""
    def _eval(x: float, y: float) -> float:
        da = a(x, y)
        db = -b(x, y)
        return da if da > db else db
    return _eval


def intersect(a: SDF, b: SDF) -> SDF:
    """Hard boolean intersection: max(a, b)."""
    def _eval(x: float, y: float) -> float:
        da = a(x, y)
        db = b(x, y)
        return da if da > db else db
    return _eval


def smin_value(a: float, b: float, k: float) -> float:
    """Polynomial smooth minimum (quadratic smin) of two signed distances."""
    if k <= 0.0:
        return a if a < b else b
    h = max(k - abs(a - b), 0.0) / k
    return (a if a < b else b) - h * h * k * 0.25


def smin(a: SDF, b: SDF, k: float) -> SDF:
    """Polynomial smooth union CSG operator."""
    def _eval(x: float, y: float) -> float:
        return smin_value(a(x, y), b(x, y), k)
    return _eval


def union_all(sdfs: list[SDF]) -> SDF:
    """Hard union of a non-empty list of SDFs."""
    if not sdfs:
        raise ValueError("union_all requires at least one SDF")
    def _eval(x: float, y: float) -> float:
        best = sdfs[0](x, y)
        for fn in sdfs[1:]:
            d = fn(x, y)
            if d < best:
                best = d
        return best
    return _eval


def smin_all(sdfs: list[SDF], k: float) -> SDF:
    """Iterative polynomial smooth union of a non-empty list of SDFs."""
    if not sdfs:
        raise ValueError("smin_all requires at least one SDF")
    def _eval(x: float, y: float) -> float:
        acc = sdfs[0](x, y)
        for fn in sdfs[1:]:
            acc = smin_value(acc, fn(x, y), k)
        return acc
    return _eval


# ---------------------------------------------------------------------------
# Color & Palette Helpers
# ---------------------------------------------------------------------------

def parse_hex_color(hex_str: str) -> tuple[int, int, int, int]:
    s = hex_str.lstrip("#")
    if len(s) == 6:
        return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16), 255)
    if len(s) == 8:
        return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16), int(s[6:8], 16))
    raise ValueError(f"Expected 6 or 8 hex digits, got {hex_str!r}")


def rgba_to_hex(rgba: tuple[int, int, int, int]) -> str:
    r, g, b, a = rgba
    if a == 255:
        return f"#{r:02x}{g:02x}{b:02x}"
    return f"#{r:02x}{g:02x}{b:02x}{a:02x}"


# ---------------------------------------------------------------------------
# Rasterizer: Fixed-Point SDF -> 1px Outline + Gradient Lighting + Bayer + DPA JSON v1
# ---------------------------------------------------------------------------

def _normalize_light(light_dir: tuple[float, float, float]) -> tuple[float, float, float]:
    lx, ly, lz = light_dir
    mag = math.sqrt(lx * lx + ly * ly + lz * lz)
    if mag < 1e-9:
        return (-0.5, -0.6, 0.6245)
    return (lx / mag, ly / mag, lz / mag)


def _select_ramp_index(shade: float, ramp_len: int, x: int, y: int, dither: bool) -> int:
    if ramp_len <= 1:
        return 0
    clamped = max(0.0, min(1.0, shade))
    pos = clamped * (ramp_len - 1)
    lo = int(math.floor(pos))
    if lo >= ramp_len - 1:
        return ramp_len - 1
    if not dither:
        return min(ramp_len - 1, int(round(pos)))
    frac = pos - lo
    threshold = (BAYER_4X4[y & 3][x & 3] + 0.5) / 16.0
    return lo + 1 if frac > threshold else lo


def rasterize_sdf(
    width: int,
    height: int,
    layers: list[dict],
    *,
    outline_color: str = "#1a1c2c",
    light_dir: tuple[float, float, float] = (-0.55, -0.65, 0.52),
    dither: bool = True,
    outline_thickness: float = 1.0,
    ambient: float = 0.22,
    cleanup_isolated: bool = True,
) -> tuple[Image.Image, dict]:
    """Rasterize one or more SDF layers to an integer-pixel RGBA PNG and DPA JSON v1 grid.

    Each layer dict contains:
        - "sdf": callable (x, y) -> float
        - "ramp": list[str] of hex colors ordered dark -> light
        - "prefix": optional single-char or short tag (used for symbol allocation)
        - "flat": optional bool (if True, uses ramp[0] without shading, e.g. eyes/accents)
        - "no_outline": optional bool (if True, does not get internal outline override)

    Returns:
        (PIL.Image RGBA, DPA JSON v1 grid spec dict)
    """
    if width <= 0 or height <= 0:
        raise ValueError(f"Invalid canvas size: {(width, height)}")
    if not layers:
        raise ValueError("layers must be non-empty")
    for idx, layer in enumerate(layers):
        if not layer.get("ramp"):
            raise ValueError(f"layers[{idx}]['ramp'] must be non-empty")

    lx, ly, lz = _normalize_light(light_dir)
    outline_rgba = parse_hex_color(outline_color)
    outline_fixed_lo = -to_fixed(outline_thickness)

    # Evaluate combined silhouette SDF in Q16.16 fixed-point
    n_pixels = width * height
    total_d_fixed = [0] * n_pixels
    layer_d_fixed: list[list[int]] = []

    for layer in layers:
        fn = layer["sdf"]
        arr = [0] * n_pixels
        for y in range(height):
            py = y + 0.5
            row_off = y * width
            for x in range(width):
                arr[row_off + x] = to_fixed(fn(x + 0.5, py))
        layer_d_fixed.append(arr)

    for i in range(n_pixels):
        best = layer_d_fixed[0][i]
        for arr in layer_d_fixed[1:]:
            if arr[i] < best:
                best = arr[i]
        total_d_fixed[i] = best

    # Binary interior mask: d(p) <= 0
    mask = bytearray(n_pixels)
    for i in range(n_pixels):
        if total_d_fixed[i] <= 0:
            mask[i] = 1

    # Remove any 1-pixel isolated orphan noise (0 4-connected neighbors) if requested
    if cleanup_isolated:
        for y in range(height):
            row_off = y * width
            for x in range(width):
                idx = row_off + x
                if not mask[idx]:
                    continue
                has_neighbor = (
                    (x > 0 and mask[idx - 1])
                    or (x + 1 < width and mask[idx + 1])
                    or (y > 0 and mask[idx - width])
                    or (y + 1 < height and mask[idx + width])
                )
                if not has_neighbor:
                    mask[idx] = 0

    # Allocate RGBA bytearray and deterministic palette symbols
    rgba_buf = bytearray(n_pixels * 4)
    color_to_symbol: dict[tuple[int, int, int, int], str] = {}
    symbol_pool = "oabcdefghijklmnpqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789!@#$%^&*+=?"
    next_sym_idx = 0

    def _get_symbol(rgba: tuple[int, int, int, int]) -> str:
        nonlocal next_sym_idx
        sym = color_to_symbol.get(rgba)
        if sym is None:
            if next_sym_idx >= len(symbol_pool):
                raise ValueError("Palette exceeds maximum single-char grid symbols")
            sym = symbol_pool[next_sym_idx]
            next_sym_idx += 1
            color_to_symbol[rgba] = sym
        return sym

    # Pre-register outline symbol as 'o'
    _get_symbol(outline_rgba)
    layer_ramps = [[parse_hex_color(c) for c in layer["ramp"]] for layer in layers]

    eps = 0.25
    inv_2eps = 1.0 / (2.0 * eps)
    rows_chars: list[list[str]] = [["."] * width for _ in range(height)]

    for y in range(height):
        py = y + 0.5
        row_off = y * width
        for x in range(width):
            idx = row_off + x
            if not mask[idx]:
                continue

            df = total_d_fixed[idx]
            # Hard-threshold 1px auto-outline: -1 < d(p) <= 0
            is_outline = outline_fixed_lo < df <= 0
            if not is_outline:
                # Also guarantee silhouette boundary pixels next to transparent space are outlined
                if (
                    x == 0
                    or x + 1 == width
                    or y == 0
                    or y + 1 == height
                    or not mask[idx - 1]
                    or not mask[idx + 1]
                    or not mask[idx - width]
                    or not mask[idx + width]
                ):
                    is_outline = True

            # Choose topmost layer containing this pixel (later layers override earlier ones)
            active_idx = 0
            for li in range(len(layers) - 1, -1, -1):
                if layer_d_fixed[li][idx] <= 0:
                    active_idx = li
                    break

            layer = layers[active_idx]
            ramp = layer_ramps[active_idx]

            if is_outline and not layer.get("no_outline", False):
                rgba = outline_rgba
            elif layer.get("flat", False) or len(ramp) == 1:
                rgba = ramp[0]
            else:
                fn = layer["sdf"]
                px = x + 0.5
                gx = (fn(px + eps, py) - fn(px - eps, py)) * inv_2eps
                gy = (fn(px, py + eps) - fn(px, py - eps)) * inv_2eps
                # Combine outward 2D SDF gradient with interior depth dome for 3D normal
                depth = max(0.0, -from_fixed(layer_d_fixed[active_idx][idx]))
                gmag = math.hypot(gx, gy)
                if gmag > 1e-6:
                    nx = gx / gmag
                    ny = gy / gmag
                else:
                    nx, ny = 0.0, 0.0
                # Blend from edge-aligned normal to facing-camera dome normal as depth grows
                dome = min(1.0, depth / max(3.0, min(width, height) * 0.22))
                edge_w = math.sqrt(max(0.0, 1.0 - dome * dome))
                nx *= edge_w
                ny *= edge_w
                nz = dome
                nmag = math.sqrt(nx * nx + ny * ny + nz * nz)
                if nmag > 1e-9:
                    nx /= nmag
                    ny /= nmag
                    nz /= nmag
                ndotl = max(0.0, nx * lx + ny * ly + nz * lz)
                shade = ambient + (1.0 - ambient) * ndotl
                band = _select_ramp_index(shade, len(ramp), x, y, dither)
                rgba = ramp[band]

            rgba_buf[idx * 4 : idx * 4 + 4] = bytes(rgba)
            rows_chars[y][x] = _get_symbol(rgba)

    img = Image.frombytes("RGBA", (width, height), bytes(rgba_buf))
    palette_dict: dict[str, str | None] = {".": None}
    for rgba, sym in color_to_symbol.items():
        palette_dict[sym] = rgba_to_hex(rgba)

    grid_spec = {
        "version": 1,
        "kind": "grid",
        "size": [width, height],
        "palette": palette_dict,
        "rows": ["".join(r) for r in rows_chars],
    }
    return img, grid_spec


# ---------------------------------------------------------------------------
# Topology Diagnostics (Connected Components & Isolated Pixel Check)
# ---------------------------------------------------------------------------

def count_connected_components(img: Image.Image) -> int:
    """Count 4-connected opaque components (alpha > 0)."""
    rgba = img.convert("RGBA")
    w, h = rgba.size
    alpha = rgba.getchannel("A").tobytes()
    visited = bytearray(w * h)
    components = 0

    for y in range(h):
        row_off = y * w
        for x in range(w):
            idx = row_off + x
            if alpha[idx] == 0 or visited[idx]:
                continue
            components += 1
            queue = deque([(x, y)])
            visited[idx] = 1
            while queue:
                cx, cy = queue.popleft()
                for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    nx, ny = cx + dx, cy + dy
                    if 0 <= nx < w and 0 <= ny < h:
                        nidx = ny * w + nx
                        if alpha[nidx] > 0 and not visited[nidx]:
                            visited[nidx] = 1
                            queue.append((nx, ny))
    return components


def count_isolated_pixels(img: Image.Image) -> int:
    """Count opaque pixels with zero 4-connected opaque neighbors."""
    rgba = img.convert("RGBA")
    w, h = rgba.size
    alpha = rgba.getchannel("A").tobytes()
    isolated = 0
    for y in range(h):
        row_off = y * w
        for x in range(w):
            idx = row_off + x
            if alpha[idx] == 0:
                continue
            has_neighbor = (
                (x > 0 and alpha[idx - 1] > 0)
                or (x + 1 < w and alpha[idx + 1] > 0)
                or (y > 0 and alpha[idx - w] > 0)
                or (y + 1 < h and alpha[idx + w] > 0)
            )
            if not has_neighbor:
                isolated += 1
    return isolated


# ---------------------------------------------------------------------------
# Built-In Parameterized Organic Examples: rpg_tree, boulder, slime
# ---------------------------------------------------------------------------

def _jitter(seed: int, slot: int, amplitude: float) -> float:
    """Deterministic zero-dependency hash jitter in [-amplitude, +amplitude]."""
    v = ((seed * 1103515245 + slot * 12345 + 0x9E3779B9) & 0xFFFFFFFF)
    v ^= v >> 16
    v = (v * 0x7FEB352D) & 0xFFFFFFFF
    v ^= v >> 15
    norm = (v & 0xFFFF) / 32767.5 - 1.0
    return norm * amplitude


def generate_rpg_tree(
    size: int = 48,
    *,
    seed: int = 0,
    dither: bool = True,
) -> tuple[Image.Image, dict]:
    """Generate a parameterized organic RPG tree via smin CSG."""
    s = float(size)
    cx = s * 0.5

    # Trunk + flared roots smoothly blended with smin
    trunk_main = capsule(cx, s * 0.52, cx, s * 0.84, s * 0.085)
    root_l = capsule(cx - s * 0.02, s * 0.78, cx - s * 0.14, s * 0.87, s * 0.048)
    root_r = capsule(cx + s * 0.02, s * 0.78, cx + s * 0.14, s * 0.87, s * 0.048)
    trunk_sdf = smin_all([trunk_main, root_l, root_r], k=s * 0.06)

    # Multi-lobe organic foliage canopy via smin
    j1 = _jitter(seed, 1, s * 0.03)
    j2 = _jitter(seed, 2, s * 0.03)
    lobes = [
        circle(cx + j1, s * 0.34, s * 0.22),
        circle(cx - s * 0.17, s * 0.42 + j2, s * 0.16),
        circle(cx + s * 0.17, s * 0.43 - j2, s * 0.16),
        circle(cx - s * 0.09, s * 0.24, s * 0.14),
        circle(cx + s * 0.10, s * 0.25, s * 0.13),
        ellipse(cx, s * 0.46, s * 0.26, s * 0.14),
    ]
    canopy_sdf = smin_all(lobes, k=s * 0.08)

    layers = [
        {
            "sdf": trunk_sdf,
            "ramp": ["#472d3c", "#6e4234", "#9e6343", "#c98b5b"],
        },
        {
            "sdf": canopy_sdf,
            "ramp": ["#1e4a38", "#2f7546", "#58a84a", "#9cd663"],
        },
    ]
    return rasterize_sdf(
        size,
        size,
        layers,
        outline_color="#141b24",
        light_dir=(-0.55, -0.65, 0.52),
        dither=dither,
    )


def generate_boulder(
    size: int = 32,
    *,
    seed: int = 0,
    dither: bool = True,
) -> tuple[Image.Image, dict]:
    """Generate a craggy organic boulder via smin + CSG subtraction facets."""
    s = float(size)
    cx = s * 0.5
    cy = s * 0.55
    jx = _jitter(seed, 1, s * 0.04)
    jy = _jitter(seed, 2, s * 0.03)

    body = smin_all(
        [
            ellipse(cx + jx, cy, s * 0.34, s * 0.26),
            circle(cx - s * 0.14, cy + s * 0.06, s * 0.18),
            circle(cx + s * 0.15, cy + s * 0.04 + jy, s * 0.19),
            round_rect(cx, cy + s * 0.10, s * 0.30, s * 0.12, s * 0.08),
        ],
        k=s * 0.09,
    )
    # Carve a subtle natural top-right crag chip
    chip = circle(cx + s * 0.28, cy - s * 0.24, s * 0.12)
    boulder_sdf = subtract(body, chip)

    layers = [
        {
            "sdf": boulder_sdf,
            "ramp": ["#3b4052", "#5f667a", "#8d96ab", "#c2cadb"],
        }
    ]
    return rasterize_sdf(
        size,
        size,
        layers,
        outline_color="#1d202b",
        light_dir=(-0.60, -0.65, 0.46),
        dither=dither,
    )


def generate_slime(
    size: int = 32,
    *,
    seed: int = 0,
    dither: bool = True,
) -> tuple[Image.Image, dict]:
    """Generate a cute gelatinous RPG slime via smin dome + skirt + specular + eyes."""
    s = float(size)
    cx = s * 0.5
    squish = _jitter(seed, 1, s * 0.02)

    dome = ellipse(cx, s * 0.54 + squish, s * 0.30, s * 0.26)
    skirt = round_rect(cx, s * 0.68, s * 0.34, s * 0.10, s * 0.09)
    body_sdf = smin(dome, skirt, k=s * 0.11)

    eye_r = max(1.1, s * 0.055)
    eyes_sdf = union(
        circle(cx - s * 0.11, s * 0.58, eye_r),
        circle(cx + s * 0.11, s * 0.58, eye_r),
    )
    specular_sdf = ellipse(cx - s * 0.11, s * 0.41, max(1.4, s * 0.07), max(1.0, s * 0.045))

    layers = [
        {
            "sdf": body_sdf,
            "ramp": ["#1b4d7a", "#2b82b8", "#59c1e8", "#a8ebff"],
        },
        {
            "sdf": specular_sdf,
            "ramp": ["#f0fcff"],
            "flat": True,
            "no_outline": True,
        },
        {
            "sdf": eyes_sdf,
            "ramp": ["#141824"],
            "flat": True,
            "no_outline": True,
        },
    ]
    return rasterize_sdf(
        size,
        size,
        layers,
        outline_color="#142338",
        light_dir=(-0.50, -0.70, 0.51),
        dither=dither,
    )


PRESET_GENERATORS = {
    "rpg_tree": (generate_rpg_tree, 48),
    "boulder": (generate_boulder, 32),
    "slime": (generate_slime, 32),
}


def encode_png_deterministic(img: Image.Image) -> bytes:
    buf = BytesIO()
    img.convert("RGBA").save(buf, format="PNG", compress_level=9, optimize=False)
    return buf.getvalue()


def main(argv: list[str] | None = None) -> int:
    configure_stdio()
    cli = argparse.ArgumentParser(
        description="Deterministic 2D Fixed-Point SDF + smin CSG Organic Builder."
    )
    cli.add_argument("--preset", choices=(*PRESET_GENERATORS.keys(), "all"), default="all")
    cli.add_argument("--size", type=int, default=0, help="Override canvas size (0 = preset default).")
    cli.add_argument("--seed", type=int, default=0)
    cli.add_argument("--no-dither", action="store_true")
    cli.add_argument("--out-dir", type=Path, required=True)
    cli.add_argument("--compact", action="store_true", help="Emit compact single-line JSON output.")
    args = cli.parse_args(argv)

    names = list(PRESET_GENERATORS.keys()) if args.preset == "all" else [args.preset]
    args.out_dir.mkdir(parents=True, exist_ok=True)
    written = []

    for name in names:
        fn, default_size = PRESET_GENERATORS[name]
        sz = args.size if args.size > 0 else default_size
        img, spec = fn(size=sz, seed=args.seed, dither=not args.no_dither)
        png_path = args.out_dir / f"{name}.png"
        json_path = args.out_dir / f"{name}.json"
        png_path.write_bytes(encode_png_deterministic(img))
        json_path.write_text(
            json.dumps(spec, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        written.extend([png_path.name, json_path.name])

    payload = {"out_dir": str(args.out_dir), "files": sorted(written)}
    print(json.dumps(payload, ensure_ascii=False, separators=(",", ":") if args.compact else None))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
