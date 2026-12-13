"""Deterministic OKLCH Hue-Shifting palette engine and foreground-protected quantizer.

Zero external dependencies beyond Python 3.10+ stdlib and Pillow.
Provides:
  - Exact deterministic sRGB <-> Linear RGB <-> OKLab <-> OKLCH conversions
  - generate_ramp(): pixel-art warm-highlight / cool-shadow hue-shifted ramps
  - generate_semantic_palette(): DPA JSON v1 ready palette dictionary builder
  - swap_palette_ramp(): lossless P-mode / memoryview fast palette recoloring
  - quantize_with_foreground_protection(): strict max_colors budget quantizer
    with foreground mask weighting and locked color slots to protect small
    high-salience foreground features (e.g., butterfly white spots, eye gleams).
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
from collections.abc import Iterable, Mapping, Sequence
import json
import math
from pathlib import Path

_RECIPES_DIR = Path(__file__).resolve().parent
if str(_RECIPES_DIR) not in sys.path:
    sys.path.insert(0, str(_RECIPES_DIR))

from PIL import Image
from _common import PixelArtError, configure_stdio, entry

# Standard pixel-art warm yellow highlight and cool blue-violet shadow targets in OKLCH degrees
WARM_YELLOW_HUE_DEG = 95.0
COOL_BLUE_VIOLET_HUE_DEG = 265.0

_SEMANTIC_NAMES_BY_STEPS = {
    3: ('shadow', 'base', 'highlight'),
    4: ('shadow', 'dark', 'base', 'highlight'),
    5: ('shadow', 'dark', 'base', 'light', 'highlight'),
    6: ('deep', 'shadow', 'dark', 'base', 'light', 'highlight'),
    7: ('deep', 'shadow', 'dark', 'base', 'light', 'bright', 'highlight'),
}


def _clamp(value: float, lo: float, hi: float) -> float:
    return lo if value < lo else (hi if value > hi else value)


def _cbrt(x: float) -> float:
    """Cross-version deterministic cube root (works identically on Python 3.10+)."""
    if x == 0.0:
        return 0.0
    return math.copysign(abs(x) ** (1.0 / 3.0), x)


def _round_byte(value: float) -> int:
    """Deterministic half-up rounding to [0, 255]."""
    clamped = _clamp(value, 0.0, 1.0)
    return int(math.floor(clamped * 255.0 + 0.5))


def parse_hex_rgb(value: str | Sequence[int]) -> tuple[int, int, int]:
    """Parse '#RRGGBB', 'RRGGBB', '#RGB', or an (r, g, b[, a]) sequence into (r, g, b)."""
    if isinstance(value, str):
        text = value.strip().lstrip('#')
        if len(text) == 3:
            text = ''.join(ch * 2 for ch in text)
        if len(text) == 8:
            text = text[:6]
        if len(text) != 6:
            raise PixelArtError(f'expected 6-digit hex color, got {value!r}')
        try:
            r = int(text[0:2], 16)
            g = int(text[2:4], 16)
            b = int(text[4:6], 16)
        except ValueError as exc:
            raise PixelArtError(f'invalid hex color {value!r}') from exc
        return (r, g, b)
    if isinstance(value, Sequence) and len(value) in (3, 4):
        rgb = tuple(int(c) for c in value[:3])
        if any(not 0 <= c <= 255 for c in rgb):
            raise PixelArtError(f'RGB channels must be in 0..255: {rgb}')
        return rgb
    raise PixelArtError(f'unsupported color format: {value!r}')


def rgb_to_hex(rgb: tuple[int, int, int]) -> str:
    return f'#{rgb[0]:02X}{rgb[1]:02X}{rgb[2]:02X}'


def srgb_channel_to_linear(c: float) -> float:
    c = _clamp(c, 0.0, 1.0)
    if c <= 0.04045:
        return c / 12.92
    return ((c + 0.055) / 1.055) ** 2.4


def linear_channel_to_srgb(c: float) -> float:
    c = _clamp(c, 0.0, 1.0)
    if c <= 0.0031308:
        return 12.92 * c
    return 1.055 * (c ** (1.0 / 2.4)) - 0.055


def srgb_to_linear(rgb: tuple[int, int, int]) -> tuple[float, float, float]:
    return (
        srgb_channel_to_linear(rgb[0] / 255.0),
        srgb_channel_to_linear(rgb[1] / 255.0),
        srgb_channel_to_linear(rgb[2] / 255.0),
    )


def linear_to_srgb(linear_rgb: tuple[float, float, float]) -> tuple[int, int, int]:
    return (
        _round_byte(linear_channel_to_srgb(linear_rgb[0])),
        _round_byte(linear_channel_to_srgb(linear_rgb[1])),
        _round_byte(linear_channel_to_srgb(linear_rgb[2])),
    )


def linear_rgb_to_oklab(
    r: float, g: float, b: float
) -> tuple[float, float, float]:
    l_ = _cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b)
    m_ = _cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b)
    s_ = _cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b)
    L = 0.2104542553 * l_ + 0.7936177850 * m_ - 0.0040720468 * s_
    a = 1.9779984951 * l_ - 2.4285922050 * m_ + 0.4505937099 * s_
    b_ = 0.0259040371 * l_ + 0.7827717662 * m_ - 0.8086757660 * s_
    return (L, a, b_)


def oklab_to_linear_rgb(
    L: float, a: float, b: float
) -> tuple[float, float, float]:
    l_ = L + 0.3963377774 * a + 0.2158037573 * b
    m_ = L - 0.1055613458 * a - 0.0638541728 * b
    s_ = L - 0.0894841775 * a - 1.2914855480 * b
    l = l_ * l_ * l_
    m = m_ * m_ * m_
    s = s_ * s_ * s_
    r = +4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s
    g = -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s
    b_ = -0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s
    return (r, g, b_)


def oklab_to_oklch(L: float, a: float, b: float) -> tuple[float, float, float]:
    C = math.hypot(a, b)
    h = (math.degrees(math.atan2(b, a)) % 360.0) if C > 1e-12 else 0.0
    return (L, C, h)


def oklch_to_oklab(L: float, C: float, h: float) -> tuple[float, float, float]:
    rad = math.radians(h)
    return (L, C * math.cos(rad), C * math.sin(rad))


def srgb_to_oklab(rgb: tuple[int, int, int]) -> tuple[float, float, float]:
    return linear_rgb_to_oklab(*srgb_to_linear(rgb))


def srgb_to_oklch(rgb: tuple[int, int, int]) -> tuple[float, float, float]:
    return oklab_to_oklch(*srgb_to_oklab(rgb))


def _in_srgb_gamut(linear_rgb: tuple[float, float, float], eps: float = 1e-7) -> bool:
    return all(-eps <= c <= 1.0 + eps for c in linear_rgb)


def oklch_to_srgb(L: float, C: float, h: float) -> tuple[int, int, int]:
    """Convert OKLCH to sRGB with deterministic chroma-preserving binary-search gamut mapping."""
    L = _clamp(L, 0.0, 1.0)
    C = max(0.0, C)
    h = h % 360.0
    lin = oklab_to_linear_rgb(*oklch_to_oklab(L, C, h))
    if _in_srgb_gamut(lin):
        return linear_to_srgb(lin)
    lo, hi = 0.0, C
    for _ in range(28):
        mid = 0.5 * (lo + hi)
        cand = oklab_to_linear_rgb(*oklch_to_oklab(L, mid, h))
        if _in_srgb_gamut(cand):
            lo = mid
        else:
            hi = mid
    return linear_to_srgb(oklab_to_linear_rgb(*oklch_to_oklab(L, lo, h)))


def oklab_to_srgb(L: float, a: float, b: float) -> tuple[int, int, int]:
    return oklch_to_srgb(*oklab_to_oklch(L, a, b))


def shortest_hue_delta(src_deg: float, dst_deg: float) -> float:
    """Signed shortest angular difference from src_deg to dst_deg in (-180, +180]."""
    return ((dst_deg - src_deg + 180.0) % 360.0) - 180.0


def _shift_hue_toward(
    base_hue: float, target_hue: float, max_shift_deg: float, strength: float
) -> float:
    delta = shortest_hue_delta(base_hue, target_hue)
    capped = math.copysign(min(abs(delta), abs(max_shift_deg)), delta)
    return (base_hue + capped * strength) % 360.0


def generate_ramp(
    base_hex: str,
    steps: int = 5,
    warm_highlight_deg: float = 24.0,
    cool_shadow_deg: float = 28.0,
    *,
    lightness_span: float = 0.34,
    chroma_taper: float = 0.16,
    highlight_target_deg: float = WARM_YELLOW_HUE_DEG,
    shadow_target_deg: float = COOL_BLUE_VIOLET_HUE_DEG,
) -> list[str]:
    """Generate a deterministic pixel-art hue-shifted color ramp (darkest -> brightest).

    Highlights shift toward warm yellow (highlight_target_deg, default 95 deg);
    shadows shift toward cool blue-violet (shadow_target_deg, default 265 deg).
    The center step preserves base_hex verbatim when steps is odd.
    """
    if not isinstance(steps, int) or steps < 1:
        raise PixelArtError(f'steps must be a positive integer, got {steps!r}')
    base_rgb = parse_hex_rgb(base_hex)
    base_canonical = rgb_to_hex(base_rgb)
    if steps == 1:
        return [base_canonical]

    L0, C0, h0 = srgb_to_oklch(base_rgb)
    is_achromatic = C0 < 0.012
    mid = (steps - 1) / 2.0

    # Ensure lightness moves monotonically without collapsing at black/white
    dark_room = max(0.05, min(lightness_span, L0 - 0.12))
    light_room = max(0.05, min(lightness_span, 0.96 - L0))

    ramp: list[str] = []
    for i in range(steps):
        t = (i - mid) / mid  # -1.0 (darkest) .. 0.0 (base) .. +1.0 (brightest)
        if abs(t) < 1e-12:
            ramp.append(base_canonical)
            continue
        if t < 0.0:
            strength = -t
            L = _clamp(L0 - strength * dark_room, 0.08, 0.98)
            if is_achromatic:
                h = shadow_target_deg % 360.0
                C = C0 + 0.018 * strength
            else:
                h = _shift_hue_toward(h0, shadow_target_deg, cool_shadow_deg, strength)
                C = max(0.0, C0 * (1.0 - chroma_taper * strength * strength))
        else:
            strength = t
            L = _clamp(L0 + strength * light_room, 0.08, 0.98)
            if is_achromatic:
                h = highlight_target_deg % 360.0
                C = C0 + 0.018 * strength
            else:
                h = _shift_hue_toward(h0, highlight_target_deg, warm_highlight_deg, strength)
                C = max(0.0, C0 * (1.0 - chroma_taper * strength * strength))
        ramp.append(rgb_to_hex(oklch_to_srgb(L, C, h)))
    return ramp


def generate_semantic_palette(
    base_colors: Mapping[str, str],
    steps: int = 5,
    warm_highlight_deg: float = 24.0,
    cool_shadow_deg: float = 28.0,
    *,
    lightness_span: float = 0.34,
) -> dict[str, str]:
    """Generate a DPA JSON v1 compatible flat palette dictionary from named base colors."""
    if not isinstance(base_colors, Mapping) or not base_colors:
        raise PixelArtError('base_colors must be a nonempty mapping of name -> hex')
    suffixes = _SEMANTIC_NAMES_BY_STEPS.get(steps)
    palette: dict[str, str] = {}
    for name, base_hex in base_colors.items():
        if not isinstance(name, str) or not name.strip():
            raise PixelArtError(f'invalid semantic color group name: {name!r}')
        ramp = generate_ramp(
            base_hex,
            steps=steps,
            warm_highlight_deg=warm_highlight_deg,
            cool_shadow_deg=cool_shadow_deg,
            lightness_span=lightness_span,
        )
        for idx, hex_color in enumerate(ramp):
            suffix = suffixes[idx] if suffixes is not None else str(idx)
            palette[f'{name}_{suffix}'] = hex_color
    return palette


def swap_palette_ramp(
    image: Image.Image,
    src_ramp: Sequence[str | Sequence[int]],
    dst_ramp: Sequence[str | Sequence[int]],
) -> Image.Image:
    """Losslessly recolor an image by swapping src_ramp colors to dst_ramp colors.

    - For 'P' (indexed) images: mutates the palette table via memoryview in O(256)
      without touching pixel indices or transparency metadata.
    - For 'RGBA'/'RGB' images: performs fast byte-level memoryview substitution
      while preserving alpha channels and all non-ramp pixels bit-for-bit.
    """
    if not src_ramp or len(src_ramp) != len(dst_ramp):
        raise PixelArtError('src_ramp and dst_ramp must be nonempty and of equal length')
    src_rgbs = [parse_hex_rgb(c) for c in src_ramp]
    dst_rgbs = [parse_hex_rgb(c) for c in dst_ramp]
    mapping = dict(zip(src_rgbs, dst_rgbs))

    if image.mode == 'P':
        raw_pal = image.getpalette()
        if raw_pal is None:
            raise PixelArtError('P-mode image has no palette')
        pal_buf = bytearray(raw_pal)
        mv = memoryview(pal_buf)
        for i in range(0, len(mv) - 2, 3):
            key = (mv[i], mv[i + 1], mv[i + 2])
            replacement = mapping.get(key)
            if replacement is not None:
                mv[i] = replacement[0]
                mv[i + 1] = replacement[1]
                mv[i + 2] = replacement[2]
        out = image.copy()
        out.putpalette(bytes(pal_buf))
        if 'transparency' in image.info:
            out.info['transparency'] = image.info['transparency']
        return out

    byte_map = {bytes(k): bytes(v) for k, v in mapping.items()}
    if image.mode == 'RGBA':
        buf = bytearray(image.tobytes())
        mv = memoryview(buf)
        for i in range(0, len(mv), 4):
            if mv[i + 3] == 0:
                continue
            key_bytes = bytes(mv[i : i + 3])
            rep = byte_map.get(key_bytes)
            if rep is not None:
                mv[i : i + 3] = rep
        return Image.frombytes('RGBA', image.size, bytes(buf))

    if image.mode == 'RGB':
        buf = bytearray(image.tobytes())
        mv = memoryview(buf)
        for i in range(0, len(mv), 3):
            key_bytes = bytes(mv[i : i + 3])
            rep = byte_map.get(key_bytes)
            if rep is not None:
                mv[i : i + 3] = rep
        return Image.frombytes('RGB', image.size, bytes(buf))

    # Fallback: convert to RGBA, swap, return RGBA
    return swap_palette_ramp(image.convert('RGBA'), src_rgbs, dst_rgbs)


def _normalize_fg_mask(
    fg_mask: Image.Image | Sequence[Sequence[int | bool]] | Iterable[tuple[int, int]] | None,
    width: int,
    height: int,
) -> bytes | None:
    """Convert supported fg_mask representations into a flat width*height bytes mask (0 or 1)."""
    if fg_mask is None:
        return None
    if isinstance(fg_mask, Image.Image):
        if fg_mask.size != (width, height):
            raise PixelArtError(
                f'fg_mask size {fg_mask.size} does not match image {(width, height)}'
            )
        if fg_mask.mode == 'RGBA':
            alpha = fg_mask.getchannel('A').tobytes()
            return bytes(1 if v > 0 else 0 for v in alpha)
        gray = fg_mask.convert('L').tobytes()
        return bytes(1 if v > 0 else 0 for v in gray)

    if isinstance(fg_mask, Sequence) and not isinstance(fg_mask, (str, bytes)):
        if len(fg_mask) == height and all(
            isinstance(row, Sequence) and len(row) == width for row in fg_mask
        ):
            out = bytearray(width * height)
            for y, row in enumerate(fg_mask):
                base = y * width
                for x, val in enumerate(row):
                    if val:
                        out[base + x] = 1
            return bytes(out)

    # Iterable of (x, y) coordinate pairs
    out = bytearray(width * height)
    for pt in fg_mask:
        x, y = int(pt[0]), int(pt[1])
        if 0 <= x < width and 0 <= y < height:
            out[y * width + x] = 1
    return bytes(out)


def _oklab_dist_sq(
    c1: tuple[float, float, float], c2: tuple[float, float, float]
) -> float:
    dL = c1[0] - c2[0]
    da = c1[1] - c2[1]
    db = c1[2] - c2[2]
    return dL * dL + da * da + db * db


def quantize_with_foreground_protection(
    image: Image.Image,
    max_colors: int,
    fg_mask: Image.Image | Sequence[Sequence[int | bool]] | Iterable[tuple[int, int]] | None = None,
    fg_weight: float = 8.0,
    protected_colors: Sequence[str | Sequence[int]] | None = None,
) -> Image.Image:
    """Quantize an image to <= max_colors while protecting small salient foreground features.

    Combines:
      1. Locked color slots (`protected_colors`) that are never shifted or dropped.
      2. Foreground-weighted OKLab farthest-point seeding + deterministic weighted K-Means
         on the unique color histogram (never random, 100% reproducible).
      3. Automatic contrast-saliency boosting when `fg_mask` is omitted.
    """
    if not isinstance(max_colors, int) or max_colors < 1:
        raise PixelArtError(f'max_colors must be >= 1, got {max_colors!r}')
    if fg_weight < 1.0:
        raise PixelArtError(f'fg_weight must be >= 1.0, got {fg_weight!r}')

    rgba = image.convert('RGBA')
    width, height = rgba.size
    mask_bytes = _normalize_fg_mask(fg_mask, width, height)

    raw = rgba.tobytes()
    mv = memoryview(raw)
    # Build deterministic histogram: rgb -> [bg_count, fg_count]
    hist: dict[tuple[int, int, int], list[int]] = {}
    pixel_count = width * height
    for idx in range(pixel_count):
        off = idx * 4
        if mv[off + 3] == 0:
            continue
        rgb = (mv[off], mv[off + 1], mv[off + 2])
        entry_counts = hist.get(rgb)
        if entry_counts is None:
            entry_counts = [0, 0]
            hist[rgb] = entry_counts
        if mask_bytes is not None and mask_bytes[idx]:
            entry_counts[1] += 1
        else:
            entry_counts[0] += 1

    # Deduplicate protected colors in deterministic order
    locked_rgbs: list[tuple[int, int, int]] = []
    locked_set: set[tuple[int, int, int]] = set()
    if protected_colors:
        for col in protected_colors:
            rgb = parse_hex_rgb(col)
            if rgb not in locked_set:
                locked_set.add(rgb)
                locked_rgbs.append(rgb)
    if len(locked_rgbs) > max_colors:
        raise PixelArtError(
            f'protected_colors count ({len(locked_rgbs)}) exceeds max_colors ({max_colors})'
        )

    if not hist or len(hist) <= max_colors:
        out = rgba.copy()
        out.info['palette_hex'] = [rgb_to_hex(c) for c in sorted(hist)]
        return out

    # Sort unique colors deterministically
    unique_rgbs = sorted(hist.keys())
    labs = [srgb_to_oklab(c) for c in unique_rgbs]

    # Compute deterministic per-color weights
    weights: list[float] = []
    if mask_bytes is not None:
        for c in unique_rgbs:
            bg_n, fg_n = hist[c]
            # Small-area foreground features get boosted by fg_weight AND a mild
            # rarity floor so even 2-4 pixel white spots stay competitive against
            # large smooth background gradients.
            fg_boost = fg_n * fg_weight
            if fg_n > 0:
                fg_boost = max(fg_boost, fg_weight * 4.0)
            weights.append(float(bg_n) + fg_boost)
    else:
        total_opaque = sum(v[0] for v in hist.values())
        mean_L = sum(labs[i][0] * hist[unique_rgbs[i]][0] for i in range(len(unique_rgbs))) / total_opaque
        mean_a = sum(labs[i][1] * hist[unique_rgbs[i]][0] for i in range(len(unique_rgbs))) / total_opaque
        mean_b = sum(labs[i][2] * hist[unique_rgbs[i]][0] for i in range(len(unique_rgbs))) / total_opaque
        mean_lab = (mean_L, mean_a, mean_b)
        for i, c in enumerate(unique_rgbs):
            cnt = hist[c][0]
            dist = math.sqrt(_oklab_dist_sq(labs[i], mean_lab))
            area_frac = cnt / total_opaque
            # Small, high-contrast accent colors automatically get saliency boost
            if area_frac <= 0.05 and dist >= 0.22:
                weights.append(max(float(cnt) * fg_weight, fg_weight * 4.0 * dist))
            else:
                weights.append(float(cnt))

    # Build initial centroids: locked first, then deterministic weighted farthest-point
    centroids: list[tuple[float, float, float]] = [srgb_to_oklab(c) for c in locked_rgbs]
    locked_count = len(centroids)
    chosen_indices: set[int] = set()

    if not centroids:
        # Pick highest-weighted color first (tie-break by smallest index)
        best_i = max(range(len(unique_rgbs)), key=lambda i: (weights[i], -i))
        centroids.append(labs[best_i])
        chosen_indices.add(best_i)

    min_dists = [
        min(_oklab_dist_sq(labs[i], cen) for cen in centroids)
        for i in range(len(unique_rgbs))
    ]
    while len(centroids) < max_colors:
        best_i = -1
        best_score = -1.0
        for i in range(len(unique_rgbs)):
            if i in chosen_indices:
                continue
            d2 = min_dists[i]
            if d2 <= 1e-12:
                continue
            score = weights[i] * d2
            if score > best_score:
                best_score = score
                best_i = i
        if best_i < 0:
            break
        new_cen = labs[best_i]
        centroids.append(new_cen)
        chosen_indices.add(best_i)
        for i in range(len(unique_rgbs)):
            d2 = _oklab_dist_sq(labs[i], new_cen)
            if d2 < min_dists[i]:
                min_dists[i] = d2

    # Deterministic weighted K-Means in OKLab (locked centroids stay fixed)
    num_c = len(centroids)
    assignments = [0] * len(unique_rgbs)
    for _ in range(20):
        changed = False
        for i, lab in enumerate(labs):
            best_k = 0
            best_d = _oklab_dist_sq(lab, centroids[0])
            for k in range(1, num_c):
                d = _oklab_dist_sq(lab, centroids[k])
                if d < best_d:
                    best_d = d
                    best_k = k
            if assignments[i] != best_k:
                assignments[i] = best_k
                changed = True
        if not changed:
            break

        # Recompute free centroids only
        sum_L = [0.0] * num_c
        sum_a = [0.0] * num_c
        sum_b = [0.0] * num_c
        sum_w = [0.0] * num_c
        for i, k in enumerate(assignments):
            if k < locked_count:
                continue
            w = weights[i]
            lab = labs[i]
            sum_L[k] += lab[0] * w
            sum_a[k] += lab[1] * w
            sum_b[k] += lab[2] * w
            sum_w[k] += w
        for k in range(locked_count, num_c):
            if sum_w[k] > 0.0:
                centroids[k] = (
                    sum_L[k] / sum_w[k],
                    sum_a[k] / sum_w[k],
                    sum_b[k] / sum_w[k],
                )

    # Materialize final sRGB palette (locked colors verbatim, free centroids gamut-mapped)
    palette_rgbs: list[tuple[int, int, int]] = list(locked_rgbs)
    palette_set = set(palette_rgbs)
    for k in range(locked_count, num_c):
        rgb = oklab_to_srgb(*centroids[k])
        if rgb not in palette_set:
            palette_set.add(rgb)
            palette_rgbs.append(rgb)

    palette_labs = [srgb_to_oklab(c) for c in palette_rgbs]
    rgb_to_mapped_bytes: dict[tuple[int, int, int], bytes] = {}
    for i, rgb in enumerate(unique_rgbs):
        if rgb in palette_set:
            rgb_to_mapped_bytes[rgb] = bytes(rgb)
            continue
        lab = labs[i]
        best_k = 0
        best_d = _oklab_dist_sq(lab, palette_labs[0])
        for k in range(1, len(palette_labs)):
            d = _oklab_dist_sq(lab, palette_labs[k])
            if d < best_d:
                best_d = d
                best_k = k
        rgb_to_mapped_bytes[rgb] = bytes(palette_rgbs[best_k])

    out_buf = bytearray(raw)
    out_mv = memoryview(out_buf)
    for idx in range(pixel_count):
        off = idx * 4
        if out_mv[off + 3] == 0:
            continue
        rgb = (out_mv[off], out_mv[off + 1], out_mv[off + 2])
        out_mv[off : off + 3] = rgb_to_mapped_bytes[rgb]

    result = Image.frombytes('RGBA', (width, height), bytes(out_buf))
    used_colors = sorted(
        {
            (out_mv[i], out_mv[i + 1], out_mv[i + 2])
            for i in range(0, len(out_mv), 4)
            if out_mv[i + 3] > 0
        }
    )
    result.info['palette_hex'] = [rgb_to_hex(c) for c in used_colors]
    return result


def _parse_csv_colors(value: str) -> list[str]:
    items = [part.strip() for part in value.split(',') if part.strip()]
    if not items:
        raise PixelArtError('expected a comma-separated list of hex colors')
    return items


def build_parser() -> argparse.ArgumentParser:
    cli = argparse.ArgumentParser(
        description='OKLCH deterministic hue-shifting palette engine and foreground-protected quantizer.'
    )
    sub = cli.add_subparsers(dest='command', required=True)

    p_ramp = sub.add_parser('ramp', help='Generate an OKLCH hue-shifted color ramp or semantic palette.')
    p_ramp.add_argument('--base', help='Base hex color (e.g. #3B8C4A).')
    p_ramp.add_argument(
        '--semantic',
        action='append',
        default=[],
        help='Named base color pair name=#HEX (repeatable) to emit a DPA JSON v1 palette dict.',
    )
    p_ramp.add_argument('--steps', type=int, default=5, help='Number of steps per ramp (default: 5).')
    p_ramp.add_argument(
        '--warm-deg', type=float, default=24.0, help='Max warm highlight hue shift in degrees.'
    )
    p_ramp.add_argument(
        '--cool-deg', type=float, default=28.0, help='Max cool shadow hue shift in degrees.'
    )
    p_ramp.add_argument(
        '--lightness-span', type=float, default=0.34, help='OKLab lightness span from center.'
    )

    p_swap = sub.add_parser('swap', help='Losslessly swap a color ramp in an image.')
    p_swap.add_argument('--in', dest='in_path', type=Path, required=True, help='Input PNG path.')
    p_swap.add_argument('--out', dest='out_path', type=Path, required=True, help='Output PNG path.')
    p_swap.add_argument('--src', required=True, help='Comma-separated source ramp hex colors.')
    p_swap.add_argument('--dst', required=True, help='Comma-separated destination ramp hex colors.')
    p_swap.add_argument('--force', action='store_true', help='Overwrite existing output file.')

    p_quant = sub.add_parser('quantize', help='Quantize an image with foreground feature protection.')
    p_quant.add_argument('--in', dest='in_path', type=Path, required=True, help='Input PNG path.')
    p_quant.add_argument('--out', dest='out_path', type=Path, required=True, help='Output PNG path.')
    p_quant.add_argument('--max-colors', type=int, required=True, help='Strict color budget.')
    p_quant.add_argument('--fg-mask', type=Path, help='Optional foreground mask PNG.')
    p_quant.add_argument(
        '--fg-weight', type=float, default=8.0, help='Foreground weight multiplier (default: 8.0).'
    )
    p_quant.add_argument(
        '--protect',
        help='Optional comma-separated hex colors to lock in the palette.',
    )
    p_quant.add_argument('--force', action='store_true', help='Overwrite existing output file.')
    return cli


def main(argv: Sequence[str] | None = None) -> None:
    configure_stdio()
    cli = build_parser()
    args = cli.parse_args(argv)

    if args.command == 'ramp':
        if args.semantic:
            pairs: dict[str, str] = {}
            for item in args.semantic:
                if '=' not in item:
                    raise PixelArtError(f'expected name=#HEX in --semantic, got {item!r}')
                k, v = item.split('=', 1)
                pairs[k.strip()] = v.strip()
            palette = generate_semantic_palette(
                pairs,
                steps=args.steps,
                warm_highlight_deg=args.warm_deg,
                cool_shadow_deg=args.cool_deg,
                lightness_span=args.lightness_span,
            )
            print(json.dumps({'steps': args.steps, 'palette': palette}, ensure_ascii=False))
            return
        if not args.base:
            cli.error('either --base or --semantic is required')
        ramp = generate_ramp(
            args.base,
            steps=args.steps,
            warm_highlight_deg=args.warm_deg,
            cool_shadow_deg=args.cool_deg,
            lightness_span=args.lightness_span,
        )
        oklch = [
            {
                'hex': hx,
                'L': round(L, 5),
                'C': round(C, 5),
                'h': round(h, 2),
            }
            for hx in ramp
            for L, C, h in (srgb_to_oklch(parse_hex_rgb(hx)),)
        ]
        print(
            json.dumps(
                {'base': rgb_to_hex(parse_hex_rgb(args.base)), 'steps': args.steps, 'ramp': ramp, 'oklch': oklch},
                ensure_ascii=False,
            )
        )
        return

    if args.command == 'swap':
        if args.out_path.exists() and not args.force:
            raise PixelArtError(f'output already exists: {args.out_path}; pass --force to overwrite')
        src_ramp = _parse_csv_colors(args.src)
        dst_ramp = _parse_csv_colors(args.dst)
        with Image.open(args.in_path) as opened:
            image = opened.copy()
        swapped = swap_palette_ramp(image, src_ramp, dst_ramp)
        args.out_path.parent.mkdir(parents=True, exist_ok=True)
        swapped.save(args.out_path, format='PNG')
        print(
            json.dumps(
                {
                    'out': str(args.out_path.resolve()),
                    'mode': swapped.mode,
                    'size': list(swapped.size),
                    'swapped_colors': len(src_ramp),
                },
                ensure_ascii=False,
            )
        )
        return

    if args.command == 'quantize':
        if args.out_path.exists() and not args.force:
            raise PixelArtError(f'output already exists: {args.out_path}; pass --force to overwrite')
        with Image.open(args.in_path) as opened:
            image = opened.convert('RGBA')
        mask_img = None
        if args.fg_mask is not None:
            with Image.open(args.fg_mask) as m_opened:
                mask_img = m_opened.copy()
        protected = _parse_csv_colors(args.protect) if args.protect else None
        quantized = quantize_with_foreground_protection(
            image,
            max_colors=args.max_colors,
            fg_mask=mask_img,
            fg_weight=args.fg_weight,
            protected_colors=protected,
        )
        args.out_path.parent.mkdir(parents=True, exist_ok=True)
        quantized.save(args.out_path, format='PNG')
        palette_hex = quantized.info.get('palette_hex', [])
        print(
            json.dumps(
                {
                    'out': str(args.out_path.resolve()),
                    'size': list(quantized.size),
                    'max_colors': args.max_colors,
                    'output_colors': len(palette_hex),
                    'palette': palette_hex,
                },
                ensure_ascii=False,
            )
        )


if __name__ == '__main__':
    entry(main)
