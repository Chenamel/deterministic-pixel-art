"""Dual-Channel Heightmap Normal Map Generator + Bayer Ordered Dithering Relighter.

Combines:
1. Exact linear-time 2-pass Meijster Euclidean Distance Transform (EDT) on the
   alpha silhouette to produce plump 2.5D volume height (avoiding fake-bump
   artifacts of luminance-only Sobel).
2. Adjustable fusion with surface luminance detail + Pillow ImageFilter.Kernel
   Sobel 3x3 C-level convolution to compute tangent-space normal maps (OpenGL
   or DirectX Y convention).
3. Deterministic 4x4 Bayer ordered-dither relighting locked strictly to a target
   color palette.

Zero external dependencies beyond Python 3.10+ standard library and Pillow.
"""
from __future__ import annotations

import argparse
from io import BytesIO
import json
import math
from pathlib import Path
import sys

sys.dont_write_bytecode = True

from PIL import Image, ImageFilter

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

MAX_PIXELS = 4_194_304

# Standard 4x4 Bayer ordered dithering threshold matrix (0..15)
BAYER_4X4: tuple[tuple[int, ...], ...] = (
    (0, 8, 2, 10),
    (12, 4, 14, 6),
    (3, 11, 1, 9),
    (15, 7, 13, 5),
)

# Pillow C-accelerated 3x3 Sobel kernels.
# Raw sum for 0..255 input lies in [-1020, +1020].
# With scale=8 and offset=128, output maps cleanly to [0.5, 255.5] without clipping.
_SOBEL_X_KERNEL = ImageFilter.Kernel(
    size=(3, 3),
    kernel=(-1, 0, 1, -2, 0, 2, -1, 0, 1),
    scale=8,
    offset=128,
)
# Pillow's 3x3 filter applies kernel row 0 to y+1 (bottom) and row 2 to y-1 (top),
# so (1, 2, 1, 0, 0, 0, -1, -2, -1) computes +dH/dy (positive when bottom > top).
_SOBEL_Y_KERNEL = ImageFilter.Kernel(
    size=(3, 3),
    kernel=(1, 2, 1, 0, 0, 0, -1, -2, -1),
    scale=8,
    offset=128,
)


# ---------------------------------------------------------------------------
# Linear-Time 2-Pass Meijster Exact Euclidean Distance Transform (Pure Python)
# ---------------------------------------------------------------------------

def meijster_edt_2d(
    alpha_bytes: bytes,
    width: int,
    height: int,
    *,
    border_is_outside: bool = True,
) -> list[float]:
    """Compute exact 2D Euclidean Distance Transform to nearest alpha==0 pixel in O(W*H).

    Implements Meijster, Roerdink, and Hesselink (2000) two-pass separable EDT.
    Returns a flat list of length width*height with Euclidean distances (0.0 on background).
    """
    if width <= 0 or height <= 0:
        raise ValueError(f"Invalid dimensions: {(width, height)}")
    if len(alpha_bytes) != width * height:
        raise ValueError("alpha_bytes length must equal width * height")

    inf = width + height + 4

    # Pass 1: Column-wise vertical distance g[y * width + x]
    g = [0] * (width * height)
    for x in range(width):
        # Top-to-bottom scan
        prev = 0 if border_is_outside else inf
        for y in range(height):
            idx = y * width + x
            if alpha_bytes[idx] == 0:
                prev = 0
            else:
                prev = prev + 1
            g[idx] = prev
        # Bottom-to-top scan
        prev = 0 if border_is_outside else inf
        for y in range(height - 1, -1, -1):
            idx = y * width + x
            if g[idx] == 0:
                prev = 0
            else:
                cand = prev + 1
                if cand < g[idx]:
                    g[idx] = cand
                prev = g[idx]

    # Pass 2: Row-wise exact Euclidean lower envelope of parabolas
    # Pad each row with 1 sentinel column on left and right when border_is_outside=True
    pad = 1 if border_is_outside else 0
    row_len = width + 2 * pad
    dist = [0.0] * (width * height)

    s = [0] * row_len
    t = [0] * row_len
    g_row = [0] * row_len
    g_sq = [0] * row_len

    for y in range(height):
        row_off = y * width
        if pad:
            g_row[0] = 0
            g_sq[0] = 0
            g_row[row_len - 1] = 0
            g_sq[row_len - 1] = 0
        for x in range(width):
            v = g[row_off + x]
            g_row[x + pad] = v
            g_sq[x + pad] = v * v

        # Build lower envelope
        q = 0
        s[0] = 0
        t[0] = 0
        for u in range(1, row_len):
            gu_sq = g_sq[u]
            while q >= 0:
                sq = s[q]
                tq = t[q]
                # Compare f(tq, sq) vs f(tq, u)
                lhs = (tq - sq) * (tq - sq) + g_sq[sq]
                rhs = (tq - u) * (tq - u) + gu_sq
                if lhs > rhs:
                    q -= 1
                else:
                    break
            if q < 0:
                q = 0
                s[0] = u
                t[0] = 0
            else:
                sq = s[q]
                # Intersection point sep(sq, u) = floor((u^2 - sq^2 + g(u)^2 - g(sq)^2) / (2*(u - sq)))
                num = (u * u - sq * sq) + (gu_sq - g_sq[sq])
                den = 2 * (u - sq)
                w_sep = 1 + (num // den)
                if w_sep < row_len:
                    q += 1
                    s[q] = u
                    t[q] = w_sep

        # Evaluate envelope right-to-left
        for u in range(row_len - 1, -1, -1):
            while q > 0 and u < t[q]:
                q -= 1
            if pad <= u < width + pad:
                x = u - pad
                if alpha_bytes[row_off + x] == 0:
                    dist[row_off + x] = 0.0
                else:
                    dx = u - s[q]
                    d2 = dx * dx + g_sq[s[q]]
                    dist[row_off + x] = math.sqrt(d2)

    return dist


# ---------------------------------------------------------------------------
# Dual-Channel Heightmap & Normal Map Generation
# ---------------------------------------------------------------------------

def _check_pixel_limit(width: int, height: int, *, allow_large: bool = False) -> None:
    if width <= 0 or height <= 0:
        raise ValueError(f"Invalid dimensions: {(width, height)}")
    if not allow_large and width * height > MAX_PIXELS:
        raise ValueError(
            f"Image pixel count {width * height} ({width}x{height}) exceeds "
            f"MAX_PIXELS={MAX_PIXELS}; pass allow_large=True (or --allow-large) to override"
        )


def _pad_heightmap_1px(height_img: Image.Image, *, replicate: bool) -> Image.Image:
    w, h = height_img.size
    padded = Image.new("L", (w + 2, h + 2), 0)
    padded.paste(height_img, (1, 1))
    if replicate:
        padded.paste(height_img.crop((0, 0, w, 1)), (1, 0))
        padded.paste(height_img.crop((0, h - 1, w, h)), (1, h + 1))
        padded.paste(padded.crop((1, 0, 2, h + 2)), (0, 0))
        padded.paste(padded.crop((w, 0, w + 1, h + 2)), (w + 1, 0))
    return padded


def build_heightmap(
    img: Image.Image,
    *,
    detail_weight: float = 0.25,
    bevel_radius: float | None = None,
    border_is_outside: bool = True,
    allow_large: bool = False,
) -> Image.Image:
    """Build a fused 8-bit heightmap ('L') from silhouette volume EDT + luminance detail.

    Args:
        img: Input RGBA sprite.
        detail_weight: Blend weight in [0.0, 1.0] for luminance detail vs silhouette volume.
        bevel_radius: Distance (in pixels) over which the silhouette dome reaches full height.
            If None, defaults to the sprite's maximum interior EDT distance.
        border_is_outside: Whether pixels outside canvas bounds count as transparent.
        allow_large: Allow images exceeding MAX_PIXELS.

    Returns:
        8-bit grayscale ('L') heightmap image.
    """
    if not (0.0 <= detail_weight <= 1.0):
        raise ValueError(f"detail_weight must be in [0, 1], got {detail_weight}")

    _check_pixel_limit(*img.size, allow_large=allow_large)
    rgba = img.convert("RGBA")
    w, h = rgba.size
    raw = rgba.tobytes()
    alpha = rgba.getchannel("A").tobytes()

    edt = meijster_edt_2d(alpha, w, h, border_is_outside=border_is_outside)
    max_d = max(edt) if edt else 0.0
    radius = float(bevel_radius) if bevel_radius is not None else max(1.0, max_d)
    radius = max(1e-6, radius)

    vol_weight = 1.0 - detail_weight
    height_buf = bytearray(w * h)

    for i in range(w * h):
        if alpha[i] == 0:
            height_buf[i] = 0
            continue
        # Smooth spherical bevel curve: sqrt(1 - (1 - t)^2) for t in [0, 1]
        t = min(1.0, edt[i] / radius)
        one_minus_t = 1.0 - t
        h_vol = math.sqrt(max(0.0, 1.0 - one_minus_t * one_minus_t))

        p = i * 4
        lum = (0.299 * raw[p] + 0.587 * raw[p + 1] + 0.114 * raw[p + 2]) / 255.0
        fused = vol_weight * h_vol + detail_weight * lum
        height_buf[i] = max(0, min(255, int(round(fused * 255.0))))

    return Image.frombytes("L", (w, h), bytes(height_buf))


def generate_normal_map(
    img: Image.Image,
    *,
    detail_weight: float = 0.25,
    strength: float = 2.0,
    bevel_radius: float | None = None,
    flip_y: bool = False,
    border_is_outside: bool = True,
    allow_large: bool = False,
) -> Image.Image:
    """Generate a tangent-space normal map RGBA image using Meijster EDT + Pillow Sobel 3x3.

    Convention:
        - flip_y=False (OpenGL): +X right (R>128), +Y up (G>128), +Z out (B>128).
        - flip_y=True (DirectX): +X right (R>128), +Y down (G>128), +Z out (B>128).
    Transparent pixels retain alpha=0 with neutral tangent RGB (128, 128, 255, 0).
    """
    _check_pixel_limit(*img.size, allow_large=allow_large)
    rgba = img.convert("RGBA")
    w, h = rgba.size
    alpha = rgba.getchannel("A").tobytes()

    height_img = build_heightmap(
        rgba,
        detail_weight=detail_weight,
        bevel_radius=bevel_radius,
        border_is_outside=border_is_outside,
        allow_large=allow_large,
    )

    # Pad 1px around heightmap so Pillow's 3x3 Sobel kernel evaluates border pixels accurately
    padded_height = _pad_heightmap_1px(height_img, replicate=not border_is_outside)
    sobel_x = padded_height.filter(_SOBEL_X_KERNEL).crop((1, 1, w + 1, h + 1)).tobytes()
    sobel_y = padded_height.filter(_SOBEL_Y_KERNEL).crop((1, 1, w + 1, h + 1)).tobytes()

    # Scale factor converting signed [-128..127] kernel delta to slope
    slope_scale = strength / 32.0

    out = bytearray(w * h * 4)
    for i in range(w * h):
        p = i * 4
        if alpha[i] == 0:
            out[p] = 128
            out[p + 1] = 128
            out[p + 2] = 255
            out[p + 3] = 0
            continue

        gx = (sobel_x[i] - 128) * slope_scale
        gy = (sobel_y[i] - 128) * slope_scale

        # Convex surface: dH/dx > 0 on left side -> normal points left (-X)
        # Convex surface: dH/dy > 0 on top side -> normal points up (+Y in OpenGL)
        nx = -gx
        ny = gy
        nz = 1.0
        inv_len = 1.0 / math.sqrt(nx * nx + ny * ny + nz * nz)
        nx *= inv_len
        ny *= inv_len
        nz *= inv_len

        g_gl = max(0, min(255, int(round((ny * 0.5 + 0.5) * 255.0))))
        out[p] = max(0, min(255, int(round((nx * 0.5 + 0.5) * 255.0))))
        out[p + 1] = (255 - g_gl) if flip_y else g_gl
        out[p + 2] = max(0, min(255, int(round((nz * 0.5 + 0.5) * 255.0))))
        out[p + 3] = 255

    return Image.frombytes("RGBA", (w, h), bytes(out))


# ---------------------------------------------------------------------------
# Deterministic Palette-Locked Relighting with 4x4 Bayer Ordered Dithering
# ---------------------------------------------------------------------------

def _parse_palette(palette: list[str | tuple[int, ...]]) -> list[tuple[int, int, int, int]]:
    if not palette:
        raise ValueError("palette must contain at least one color")
    parsed: list[tuple[int, int, int, int]] = []
    for item in palette:
        if isinstance(item, str):
            s = item.lstrip("#")
            if len(s) == 6:
                parsed.append((int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16), 255))
            elif len(s) == 8:
                parsed.append(
                    (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16), int(s[6:8], 16))
                )
            else:
                raise ValueError(f"Invalid hex color: {item!r}")
        elif isinstance(item, (tuple, list)) and len(item) in (3, 4):
            r, g, b = int(item[0]), int(item[1]), int(item[2])
            a = int(item[3]) if len(item) == 4 else 255
            parsed.append((r, g, b, a))
        else:
            raise ValueError(f"Unsupported palette entry: {item!r}")
    return parsed


def relight(
    normal_img: Image.Image,
    palette: list[str | tuple[int, ...]],
    light_dir: tuple[float, float, float] = (-0.5, 0.6, 0.6245),
    *,
    dither: bool = True,
    ambient: float = 0.10,
    flip_y: bool = False,
    allow_large: bool = False,
) -> Image.Image:
    """Relight a tangent-space normal map into a strictly locked target palette.

    Args:
        normal_img: RGBA tangent-space normal map.
        palette: Ordered sequence of colors from darkest shadow to brightest highlight.
        light_dir: 3D light direction vector (lx, ly, lz) in OpenGL tangent space
            (+X right, +Y up, +Z toward viewer).
        dither: Apply 4x4 Bayer ordered dithering between adjacent palette bands.
        ambient: Minimum ambient illumination floor in [0, 1].
        flip_y: Set True if normal_img was encoded in DirectX (+Y down) convention.
        allow_large: Allow images exceeding MAX_PIXELS.

    Returns:
        Relit RGBA PIL Image using ONLY colors from `palette` (plus transparent).
    """
    _check_pixel_limit(*normal_img.size, allow_large=allow_large)
    pal = _parse_palette(palette)
    lx, ly, lz = light_dir
    lmag = math.sqrt(lx * lx + ly * ly + lz * lz)
    if lmag < 1e-9:
        lx, ly, lz = 0.0, 0.0, 1.0
    else:
        lx, ly, lz = lx / lmag, ly / lmag, lz / lmag

    rgba = normal_img.convert("RGBA")
    w, h = rgba.size
    raw = rgba.tobytes()
    out = bytearray(w * h * 4)
    n_bands = len(pal)
    y_decode = -1.0 if flip_y else 1.0

    for y in range(h):
        row_off = y * w
        bayer_row = BAYER_4X4[y & 3]
        for x in range(w):
            p = (row_off + x) * 4
            if raw[p + 3] == 0:
                continue

            nx = (raw[p] / 255.0) * 2.0 - 1.0
            ny = ((raw[p + 1] / 255.0) * 2.0 - 1.0) * y_decode
            nz = (raw[p + 2] / 255.0) * 2.0 - 1.0
            nmag = math.sqrt(nx * nx + ny * ny + nz * nz)
            if nmag > 1e-9:
                nx /= nmag
                ny /= nmag
                nz /= nmag

            ndotl = max(0.0, nx * lx + ny * ly + nz * lz)
            shade = max(0.0, min(1.0, ambient + (1.0 - ambient) * ndotl))

            if n_bands == 1:
                idx = 0
            else:
                pos = shade * (n_bands - 1)
                lo = int(math.floor(pos))
                if lo >= n_bands - 1:
                    idx = n_bands - 1
                elif dither:
                    threshold = (bayer_row[x & 3] + 0.5) / 16.0
                    idx = lo + 1 if (pos - lo) > threshold else lo
                else:
                    idx = min(n_bands - 1, int(round(pos)))

            out[p : p + 4] = bytes(pal[idx])

    return Image.frombytes("RGBA", (w, h), bytes(out))


def encode_png_deterministic(img: Image.Image) -> bytes:
    buf = BytesIO()
    img.convert("RGBA").save(buf, format="PNG", compress_level=9, optimize=False)
    return buf.getvalue()


def _make_demo_sprite(size: int = 32) -> Image.Image:
    """Create a simple synthetic circular sprite for standalone CLI self-testing."""
    buf = bytearray(size * size * 4)
    cx = cy = size * 0.5
    r = size * 0.40
    for y in range(size):
        for x in range(size):
            d = math.hypot((x + 0.5) - cx, (y + 0.5) - cy)
            if d <= r:
                idx = (y * size + x) * 4
                # Add subtle deterministic surface texture
                tex = 16 if ((x + y) & 3) == 0 else 0
                buf[idx : idx + 4] = bytes((120 + tex, 140 + tex, 175 + tex, 255))
    return Image.frombytes("RGBA", (size, size), bytes(buf))


def main(argv: list[str] | None = None) -> int:
    configure_stdio()
    cli = argparse.ArgumentParser(
        description="Dual-channel heightmap normal map generator + Bayer relighter."
    )
    cli.add_argument("--input", type=Path, default=None, help="Input RGBA PNG (omit for built-in demo).")
    cli.add_argument("--out-dir", type=Path, required=True)
    cli.add_argument("--detail-weight", type=float, default=0.25)
    cli.add_argument("--strength", type=float, default=2.0)
    cli.add_argument("--flip-y", action="store_true", help="Use DirectX (+Y down) normal convention.")
    cli.add_argument(
        "--light",
        type=float,
        nargs=3,
        default=[-0.5, 0.6, 0.6245],
        metavar=("LX", "LY", "LZ"),
    )
    cli.add_argument(
        "--palette",
        default="#1a1c2c,#3b5dc9,#41a6f6,#73eff7",
        help="Comma-separated hex palette ordered dark -> light.",
    )
    cli.add_argument("--no-dither", action="store_true")
    cli.add_argument(
        "--allow-large",
        action="store_true",
        help=f"Allow input images exceeding MAX_PIXELS ({MAX_PIXELS}).",
    )
    cli.add_argument("--compact", action="store_true", help="Emit compact single-line JSON output.")
    args = cli.parse_args(argv)

    if args.input:
        with Image.open(args.input) as opened:
            _check_pixel_limit(*opened.size, allow_large=args.allow_large)
            src = opened.convert("RGBA")
    else:
        src = _make_demo_sprite(32)
    normal = generate_normal_map(
        src,
        detail_weight=args.detail_weight,
        strength=args.strength,
        flip_y=args.flip_y,
        allow_large=args.allow_large,
    )
    pal = [c.strip() for c in args.palette.split(",") if c.strip()]
    lit = relight(
        normal,
        pal,
        light_dir=tuple(args.light),
        dither=not args.no_dither,
        flip_y=args.flip_y,
        allow_large=args.allow_large,
    )

    args.out_dir.mkdir(parents=True, exist_ok=True)
    (args.out_dir / "normal.png").write_bytes(encode_png_deterministic(normal))
    (args.out_dir / "relit.png").write_bytes(encode_png_deterministic(lit))
    payload = {"out_dir": str(args.out_dir), "files": ["normal.png", "relit.png"]}
    print(json.dumps(payload, ensure_ascii=False, separators=(",", ":") if args.compact else None))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
