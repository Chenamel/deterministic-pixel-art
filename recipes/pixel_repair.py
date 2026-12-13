"""Algorithmic Pixel QA Diagnosis, Explicit Auto-Repair, and Dual-Channel Text View.

Zero external dependencies beyond Python 3.10+ stdlib and Pillow.
"""
from __future__ import annotations

import argparse
from collections import Counter
import json
import math
from pathlib import Path
import sys

sys.dont_write_bytecode = True
from typing import Any, Iterable

from PIL import Image

_NEIGHBORS_4 = ((-1, 0), (1, 0), (0, -1), (0, 1))
_NEIGHBORS_8 = (
    (-1, -1), (0, -1), (1, -1),
    (-1, 0),           (1, 0),
    (-1, 1),  (0, 1),  (1, 1),
)
# Clockwise 8-neighbor order for Moore-Neighbor boundary tracing
_MOORE_CW = (
    (1, 0), (1, 1), (0, 1), (-1, 1),
    (-1, 0), (-1, -1), (0, -1), (1, -1),
)
_ASCII_SYMBOLS = (
    'ABCDEFGHIJKLMNOPQRSTUVWXYZ'
    'abcdefghijklmnopqrstuvwxyz'
    '0123456789@#%&$*+=-:;'
)

REPAIR_RULES = ('de-corner', 'de-stray', 'clamp-binary-alpha', 'fix-symmetry')
MAX_PIXELS = 4_194_304
_VALUE_RAMP = '.-=+#@'
_VALUE_THRESHOLDS = (0.20, 0.35, 0.52, 0.72, 0.86)


def _configure_streams() -> None:
    """Force UTF-8 only on non-TTY redirected streams to avoid GBK TTY garbling."""
    for stream in (sys.stdout, sys.stderr):
        is_tty = bool(hasattr(stream, 'isatty') and stream.isatty())
        if not is_tty and hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8')


def _can_encode_half_block(stream: Any = None) -> bool:
    """Return False when an interactive TTY cannot encode Unicode half-block glyphs."""
    target = sys.stdout if stream is None else stream
    is_tty = bool(hasattr(target, 'isatty') and target.isatty())
    if not is_tty:
        return True
    enc = getattr(target, 'encoding', None) or 'utf-8'
    try:
        '▀'.encode(enc)
        return True
    except (UnicodeEncodeError, LookupError):
        return False


def _check_image_size(
    img: Image.Image,
    *,
    allow_large: bool = False,
    max_pixels: int = MAX_PIXELS,
) -> None:
    w, h = img.size
    total = w * h
    if not allow_large and total > max_pixels:
        raise ValueError(
            f'image has {total} pixels ({w}x{h}), exceeding MAX_PIXELS={max_pixels}; '
            'pass --allow-large or allow_large=True to override'
        )


def _srgb_to_oklab_l(r: int, g: int, b: int) -> float:
    """Compute perceptual OKLab lightness L in [0.0, 1.0] for an sRGB triple."""
    def _lin(ch: int) -> float:
        s = ch / 255.0
        return s / 12.92 if s <= 0.04045 else ((s + 0.055) / 1.055) ** 2.4

    lr, lg, lb = _lin(r), _lin(g), _lin(b)
    l_ = max(0.0, 0.4122214708 * lr + 0.5363325363 * lg + 0.0514459929 * lb) ** (1.0 / 3.0)
    m_ = max(0.0, 0.2119034982 * lr + 0.6806995451 * lg + 0.1073969566 * lb) ** (1.0 / 3.0)
    s_ = max(0.0, 0.0883024619 * lr + 0.2817188376 * lg + 0.6299787005 * lb) ** (1.0 / 3.0)
    return max(0.0, min(1.0, 0.2104542553 * l_ + 0.7936177850 * m_ - 0.0040720468 * s_))


def _value_char_for_l(lightness: float) -> str:
    for idx, thresh in enumerate(_VALUE_THRESHOLDS):
        if lightness < thresh:
            return _VALUE_RAMP[idx]
    return _VALUE_RAMP[-1]


def _normalize_roi(
    roi: tuple[int, int, int, int] | list[int] | None,
    w: int,
    h: int,
) -> tuple[int, int, int, int]:
    if roi is None:
        return (0, 0, w, h)
    if len(roi) != 4:
        raise ValueError(f'roi must be a 4-tuple (x, y, w, h), got {roi!r}')
    rx, ry, rw, rh = (int(roi[0]), int(roi[1]), int(roi[2]), int(roi[3]))
    if rw <= 0 or rh <= 0:
        raise ValueError(f'roi width and height must be > 0, got {roi!r}')
    x0 = max(0, rx)
    y0 = max(0, ry)
    x1 = min(w, rx + rw)
    y1 = min(h, ry + rh)
    if x1 <= x0 or y1 <= y0:
        raise ValueError(f'roi {roi!r} does not intersect image bounds {w}x{h}')
    return (x0, y0, x1 - x0, y1 - y0)


def _count_8_components_roi(
    pixels: list[tuple[int, int, int, int]],
    w: int,
    x0: int,
    y0: int,
    rw: int,
    rh: int,
) -> int:
    visited = bytearray(rw * rh)
    comps = 0
    for ly in range(rh):
        gy = y0 + ly
        row_off = gy * w
        lrow = ly * rw
        for lx in range(rw):
            lidx = lrow + lx
            if visited[lidx] or not _is_opaque(pixels[row_off + x0 + lx]):
                continue
            comps += 1
            visited[lidx] = 1
            stack = [(lx, ly)]
            while stack:
                cx, cy = stack.pop()
                for dx, dy in _NEIGHBORS_8:
                    nx, ny = cx + dx, cy + dy
                    if 0 <= nx < rw and 0 <= ny < rh:
                        nidx = ny * rw + nx
                        if not visited[nidx] and _is_opaque(pixels[(y0 + ny) * w + (x0 + nx)]):
                            visited[nidx] = 1
                            stack.append((nx, ny))
    return comps


def _rgba_grid(img: Image.Image) -> tuple[int, int, list[tuple[int, int, int, int]]]:
    rgba = img.convert('RGBA')
    w, h = rgba.size
    raw = rgba.tobytes()
    pixels = [
        (raw[i], raw[i + 1], raw[i + 2], raw[i + 3])
        for i in range(0, len(raw), 4)
    ]
    return w, h, pixels


def _grid_to_image(w: int, h: int, pixels: list[tuple[int, int, int, int]]) -> Image.Image:
    buf = bytearray(w * h * 4)
    for i, (r, g, b, a) in enumerate(pixels):
        off = i * 4
        buf[off] = r
        buf[off + 1] = g
        buf[off + 2] = b
        buf[off + 3] = a
    return Image.frombytes('RGBA', (w, h), bytes(buf))


def _is_opaque(px: tuple[int, int, int, int]) -> bool:
    return px[3] > 0


def _luminance(px: tuple[int, int, int, int]) -> float:
    return 0.299 * px[0] + 0.587 * px[1] + 0.114 * px[2]


def _find_isolated_coords(
    w: int,
    h: int,
    pixels: list[tuple[int, int, int, int]],
    *,
    max_coords: int = 128,
) -> dict[str, Any]:
    """Find 4-connected floating opaque specks and 8-isolated single-color stray pixels."""
    fg_4: list[list[int]] = []
    color_8: list[list[int]] = []
    combined: list[list[int]] = []
    total_fg_4 = 0
    total_color_8 = 0

    for y in range(h):
        for x in range(w):
            px = pixels[y * w + x]
            if not _is_opaque(px):
                continue

            # 1) 4-connected floating foreground speck (record for 4-nb telemetry)
            has_opaque_4 = False
            for dx, dy in _NEIGHBORS_4:
                nx, ny = x + dx, y + dy
                if 0 <= nx < w and 0 <= ny < h and _is_opaque(pixels[ny * w + nx]):
                    has_opaque_4 = True
                    break
            if not has_opaque_4:
                total_fg_4 += 1
                if len(fg_4) < max_coords:
                    fg_4.append([x, y])

            # 2) 8-connected single-color isolation (preserves valid 1px diagonal strokes,
            #    while catching both floating specks and stray single-pixel color dots)
            has_same_8 = False
            for dx, dy in _NEIGHBORS_8:
                nx, ny = x + dx, y + dy
                if 0 <= nx < w and 0 <= ny < h and pixels[ny * w + nx] == px:
                    has_same_8 = True
                    break
            if not has_same_8:
                if has_opaque_4:
                    total_color_8 += 1
                    if len(color_8) < max_coords:
                        color_8.append([x, y])
                if len(combined) < max_coords:
                    combined.append([x, y])

    return {
        'coords': combined,
        'fg_4_coords': fg_4,
        'color_8_coords': color_8,
        'total_fg_4': total_fg_4,
        'total_color_8': total_color_8,
        'total': total_fg_4 + total_color_8,
    }


def _is_double_outline_inner_corner(
    x: int,
    y: int,
    w: int,
    h: int,
    pixels: list[tuple[int, int, int, int]],
    outline_color_set: set[tuple[int, int, int, int]] | None = None,
) -> tuple[bool, tuple[int, int, int, int] | None]:
    """Check if ``(x, y)`` is a topologically redundant inner L-corner on a 1px outline.

    Returns ``(is_corner, backfill_color)``.
    """
    px = pixels[y * w + x]
    if not _is_opaque(px):
        return False, None
    if outline_color_set is not None and px not in outline_color_set:
        return False, None

    # All 4 cardinal neighbors must be opaque so removing (x, y) never leaks background.
    for dx, dy in _NEIGHBORS_4:
        nx, ny = x + dx, y + dy
        if not (0 <= nx < w and 0 <= ny < h) or not _is_opaque(pixels[ny * w + nx]):
            return False, None

    # Check the 4 L-orientations: N1=(x+dx, y), N2=(x, y+dy) both match outline color px,
    # outer diagonal D_out=(x+dx, y+dy) is transparent, and opposite interior exists.
    for dx in (-1, 1):
        for dy in (-1, 1):
            n1 = pixels[y * w + (x + dx)]
            n2 = pixels[(y + dy) * w + x]
            if n1 != px or n2 != px:
                continue
            ox, oy = x + dx, y + dy
            d_out_opaque = 0 <= ox < w and 0 <= oy < h and _is_opaque(pixels[oy * w + ox])
            if d_out_opaque:
                continue

            # Candidate interior neighbors (opposite sides of the L)
            opp_cardinals = [
                pixels[y * w + (x - dx)],
                pixels[(y - dy) * w + x],
            ]
            interior_candidates = [c for c in opp_cardinals if _is_opaque(c) and c != px]
            if not interior_candidates:
                ix, iy = x - dx, y - dy
                if 0 <= ix < w and 0 <= iy < h:
                    diag_in = pixels[iy * w + ix]
                    if _is_opaque(diag_in) and diag_in != px:
                        interior_candidates.append(diag_in)
            if not interior_candidates:
                continue

            # Topological safety: verify 8-connectivity of px's same-color 8-neighbors
            # remains intact if (x, y) is removed.
            same_nb = [
                (x + ndx, y + ndy)
                for ndx, ndy in _NEIGHBORS_8
                if 0 <= x + ndx < w and 0 <= y + ndy < h and pixels[(y + ndy) * w + (x + ndx)] == px
            ]
            if len(same_nb) >= 2 and not _points_8_connected(same_nb):
                continue

            # Pick deterministic mode interior color
            counts = Counter(interior_candidates)
            backfill = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
            return True, backfill

    return False, None


def _points_8_connected(pts: list[tuple[int, int]]) -> bool:
    if len(pts) <= 1:
        return True
    pt_set = set(pts)
    visited = {pts[0]}
    stack = [pts[0]]
    while stack:
        cx, cy = stack.pop()
        for dx, dy in _NEIGHBORS_8:
            nb = (cx + dx, cy + dy)
            if nb in pt_set and nb not in visited:
                visited.add(nb)
                stack.append(nb)
    return len(visited) == len(pt_set)


def _find_double_outline_coords(
    w: int,
    h: int,
    pixels: list[tuple[int, int, int, int]],
    *,
    outline_colors: Iterable[tuple[int, int, int, int]] | None = None,
    max_coords: int = 128,
) -> tuple[list[list[int]], int]:
    outline_set = set(outline_colors) if outline_colors is not None else None
    coords: list[list[int]] = []
    total = 0
    for y in range(1, h - 1):
        for x in range(1, w - 1):
            is_corner, _ = _is_double_outline_inner_corner(x, y, w, h, pixels, outline_set)
            if is_corner:
                total += 1
                if len(coords) < max_coords:
                    coords.append([x, y])
    return coords, total


def _trace_outer_contour(
    mask: list[bool], w: int, h: int
) -> list[list[tuple[int, int]]]:
    """Trace outer 8-connected boundary contours of foreground components."""
    visited_comp = [False] * (w * h)
    contours: list[list[tuple[int, int]]] = []

    for sy in range(h):
        for sx in range(w):
            idx = sy * w + sx
            if not mask[idx] or visited_comp[idx]:
                continue
            # Flood-fill component to mark visited and check size
            comp_pts: set[tuple[int, int]] = set()
            stack = [(sx, sy)]
            visited_comp[idx] = True
            while stack:
                cx, cy = stack.pop()
                comp_pts.add((cx, cy))
                for dx, dy in _NEIGHBORS_8:
                    nx, ny = cx + dx, cy + dy
                    if 0 <= nx < w and 0 <= ny < h:
                        nidx = ny * w + nx
                        if mask[nidx] and not visited_comp[nidx]:
                            visited_comp[nidx] = True
                            stack.append((nx, ny))
            if len(comp_pts) < 8:
                continue

            # Start at topmost-leftmost pixel (sx, sy); backtrack pixel is (sx - 1, sy)
            start = (sx, sy)
            contour = [start]
            curr = start
            back_dir = 4  # (-1, 0) west
            max_steps = len(comp_pts) * 4 + 16
            for _ in range(max_steps):
                found = False
                for step in range(1, 9):
                    d = (back_dir + step) % 8
                    dx, dy = _MOORE_CW[d]
                    nx, ny = curr[0] + dx, curr[1] + dy
                    if (nx, ny) in comp_pts:
                        curr = (nx, ny)
                        back_dir = (d + 4) % 8
                        found = True
                        break
                if not found or curr == start:
                    break
                contour.append(curr)
            if len(contour) >= 8:
                contours.append(contour)
    return contours


def _detect_jaggy_runs(
    w: int,
    h: int,
    pixels: list[tuple[int, int, int, int]],
    *,
    max_runs: int = 64,
) -> list[dict[str, Any]]:
    """Detect boundary chain-code run-length monotonicity breaks (e.g. ``[3, 1, 3]``)."""
    mask = [_is_opaque(p) for p in pixels]
    contours = _trace_outer_contour(mask, w, h)
    jaggies: list[dict[str, Any]] = []

    for contour in contours:
        # Build step directions along closed contour
        steps: list[tuple[int, tuple[int, int]]] = []
        n = len(contour)
        for i in range(n):
            x0, y0 = contour[i]
            x1, y1 = contour[(i + 1) % n]
            dx, dy = x1 - x0, y1 - y0
            if (dx, dy) in _MOORE_CW:
                steps.append((_MOORE_CW.index((dx, dy)), (x0, y0)))
        if len(steps) < 6:
            continue

        # Extract horizontal/vertical runs along monotonic staircase segments:
        # Each pixel segment of constant y (horizontal) or constant x (vertical).
        for axis_name, axis_idx in (('horizontal', 1), ('vertical', 0)):
            # Group consecutive contour points sharing the same y (horizontal run) or x (vertical run)
            seg_runs: list[tuple[int, int, list[tuple[int, int]]]] = []
            # Each entry: (primary_dir_sign, run_len, points)
            i = 0
            while i < n:
                j = i + 1
                while j < n and contour[j][axis_idx] == contour[i][axis_idx]:
                    j += 1
                pts = contour[i:j]
                other_idx = 1 - axis_idx
                if len(pts) >= 1:
                    sign = 0
                    if len(pts) >= 2:
                        diff = pts[-1][other_idx] - pts[0][other_idx]
                        sign = 1 if diff > 0 else (-1 if diff < 0 else 0)
                    seg_runs.append((sign, len(pts), pts))
                i = j

            # Check consecutive triplets of runs stepping monotonically in the same quadrant
            for k in range(len(seg_runs) - 2):
                s0, l0, p0 = seg_runs[k]
                s1, l1, p1 = seg_runs[k + 1]
                s2, l2, p2 = seg_runs[k + 2]
                # Require consecutive rows/cols to step monotonically by +/-1
                v0 = p0[0][axis_idx]
                v1 = p1[0][axis_idx]
                v2 = p2[0][axis_idx]
                if not ((v1 - v0) == (v2 - v1) and abs(v1 - v0) == 1):
                    continue
                # Same progression direction along the run axis
                other_idx = 1 - axis_idx
                m0 = p0[-1][other_idx] - p0[0][other_idx]
                m2 = p2[-1][other_idx] - p2[0][other_idx]
                step01 = p1[0][other_idx] - p0[-1][other_idx]
                step12 = p2[0][other_idx] - p1[-1][other_idx]
                if step01 * step12 < 0 or (m0 != 0 and m2 != 0 and m0 * m2 < 0):
                    continue

                is_pinch = (l1 == 1 and l0 >= 2 and l2 >= 2 and max(l0, l2) >= 3)
                is_spike = (
                    abs(l0 - l1) >= 2
                    and abs(l2 - l1) >= 2
                    and (l1 - l0) * (l1 - l2) > 0
                )
                if is_pinch or is_spike:
                    all_pts = p0 + p1 + p2
                    xs = [pt[0] for pt in all_pts]
                    ys = [pt[1] for pt in all_pts]
                    jaggies.append({
                        'runs': [l0, l1, l2],
                        'direction': axis_name,
                        'center_coord': [p1[0][0], p1[0][1]],
                        'span_bbox': [min(xs), min(ys), max(xs) - min(xs) + 1, max(ys) - min(ys) + 1],
                    })
                    if len(jaggies) >= max_runs:
                        return jaggies
    return jaggies


def _edt_1d(f: list[float]) -> list[float]:
    """Exact 1D squared Euclidean distance transform (Felzenszwalb & Huttenlocher)."""
    n = len(f)
    v = [0] * n
    z = [0.0] * (n + 1)
    k = 0
    v[0] = 0
    z[0] = -math.inf
    z[1] = math.inf
    for q in range(1, n):
        while True:
            r = v[k]
            s = ((f[q] + q * q) - (f[r] + r * r)) / (2.0 * (q - r))
            if s <= z[k]:
                k -= 1
            else:
                break
        k += 1
        v[k] = q
        z[k] = s
        z[k + 1] = math.inf

    out = [0.0] * n
    k = 0
    for q in range(n):
        while z[k + 1] < q:
            k += 1
        d = q - v[k]
        out[q] = d * d + f[v[k]]
    return out


def _edt_2d_foreground(mask: list[bool], w: int, h: int) -> list[float]:
    """Exact 2D Euclidean distance from each foreground pixel to the nearest background pixel."""
    inf = float(w * w + h * h + 1)
    # Pad by 1 pixel of background around the image so canvas border counts as boundary
    pw, ph = w + 2, h + 2
    grid = [0.0] * (pw * ph)
    for y in range(h):
        for x in range(w):
            if mask[y * w + x]:
                grid[(y + 1) * pw + (x + 1)] = inf

    # Transform columns
    for x in range(pw):
        col = [grid[y * pw + x] for y in range(ph)]
        res = _edt_1d(col)
        for y in range(ph):
            grid[y * pw + x] = res[y]

    # Transform rows
    for y in range(ph):
        row = grid[y * pw : (y + 1) * pw]
        res = _edt_1d(row)
        grid[y * pw : (y + 1) * pw] = res

    return [
        math.sqrt(grid[(y + 1) * pw + (x + 1)])
        for y in range(h)
        for x in range(w)
    ]


def _analyze_pillow_shading(
    w: int, h: int, pixels: list[tuple[int, int, int, int]]
) -> dict[str, Any]:
    """Compute EDT-luminance Pearson correlation and gradient directional coherence."""
    mask = [_is_opaque(p) for p in pixels]
    edt = _edt_2d_foreground(mask, w, h)

    # Use interior pixels (edt > 1.0) so a flat sprite with a dark 1px outline has rho == 0.
    interior_indices = [i for i, d in enumerate(edt) if mask[i] and d > 1.0]
    if len(interior_indices) < 6:
        return {
            'rho': 0.0,
            'directional_coherence': 0.0,
            'radial_alignment': 0.0,
            'interior_pixels': len(interior_indices),
            'is_pillow_shaded': False,
        }

    ds = [edt[i] for i in interior_indices]
    ls = [_luminance(pixels[i]) for i in interior_indices]
    n = len(interior_indices)
    mean_d = sum(ds) / n
    mean_l = sum(ls) / n
    var_d = sum((d - mean_d) ** 2 for d in ds)
    var_l = sum((l - mean_l) ** 2 for l in ls)

    if var_d <= 1e-12 or var_l <= 1e-12:
        rho = 0.0
    else:
        cov = sum((d - mean_d) * (l - mean_l) for d, l in zip(ds, ls))
        rho = cov / math.sqrt(var_d * var_l)

    # Compute luminance gradients and EDT gradients on interior pixels
    sum_gx = 0.0
    sum_gy = 0.0
    sum_mag = 0.0
    radial_dots: list[float] = []

    lum_grid = [_luminance(p) if _is_opaque(p) else 0.0 for p in pixels]
    for idx in interior_indices:
        x = idx % w
        y = idx // w
        if x == 0 or x == w - 1 or y == 0 or y == h - 1:
            continue
        if not (mask[idx - 1] and mask[idx + 1] and mask[idx - w] and mask[idx + w]):
            continue
        gx = 0.5 * (lum_grid[idx + 1] - lum_grid[idx - 1])
        gy = 0.5 * (lum_grid[idx + w] - lum_grid[idx - w])
        gmag = math.hypot(gx, gy)
        if gmag < 1e-6:
            continue
        sum_gx += gx
        sum_gy += gy
        sum_mag += gmag

        dx_edt = 0.5 * (edt[idx + 1] - edt[idx - 1])
        dy_edt = 0.5 * (edt[idx + w] - edt[idx - w])
        dmag = math.hypot(dx_edt, dy_edt)
        if dmag > 1e-6:
            radial_dots.append((gx * dx_edt + gy * dy_edt) / (gmag * dmag))

    directional_coherence = (math.hypot(sum_gx, sum_gy) / sum_mag) if sum_mag > 1e-9 else 0.0
    radial_alignment = (sum(radial_dots) / len(radial_dots)) if radial_dots else 0.0
    is_pillow = bool(rho >= 0.65 and directional_coherence < 0.45 and radial_alignment >= 0.50)

    return {
        'rho': round(rho, 4),
        'directional_coherence': round(directional_coherence, 4),
        'radial_alignment': round(radial_alignment, 4),
        'interior_pixels': len(interior_indices),
        'is_pillow_shaded': is_pillow,
    }


def diagnose_image(
    img: Image.Image,
    *,
    max_coords: int = 128,
    outline_colors: Iterable[tuple[int, int, int, int]] | None = None,
    allow_large: bool = False,
) -> dict[str, Any]:
    """Run precise topological and shading QA diagnosis on an image.

    Returns exact coordinate lists for isolated specks, double-outline inner
    corners, jaggy boundary runs, semi-transparent pixels, X-axis symmetry
    mismatches, and pillow-shading correlation metrics.
    """
    _check_image_size(img, allow_large=allow_large)
    w, h, pixels = _rgba_grid(img)
    visible_pixels = sum(1 for p in pixels if _is_opaque(p))

    iso = _find_isolated_coords(w, h, pixels, max_coords=max_coords)
    double_coords, double_total = _find_double_outline_coords(
        w, h, pixels, outline_colors=outline_colors, max_coords=max_coords
    )
    jaggies = _detect_jaggy_runs(w, h, pixels, max_runs=max_coords)
    pillow = _analyze_pillow_shading(w, h, pixels)

    partial_alpha_coords: list[list[int]] = []
    partial_alpha_total = 0
    for i, px in enumerate(pixels):
        if 0 < px[3] < 255:
            partial_alpha_total += 1
            if len(partial_alpha_coords) < max_coords:
                partial_alpha_coords.append([i % w, i // w])

    sym_mismatch_coords: list[list[int]] = []
    sym_mismatch_total = 0
    for y in range(h):
        for x in range(w // 2):
            mx = w - 1 - x
            if _is_opaque(pixels[y * w + x]) != _is_opaque(pixels[y * w + mx]):
                sym_mismatch_total += 1
                if len(sym_mismatch_coords) < max_coords:
                    sym_mismatch_coords.append([x, y])

    return {
        'size': [w, h],
        'visible_pixels': visible_pixels,
        'isolated_coords': iso['coords'],
        'isolated_fg_4_coords': iso['fg_4_coords'],
        'isolated_color_8_coords': iso['color_8_coords'],
        'isolated_total': iso['total'],
        'double_outline_coords': double_coords,
        'double_outline_total': double_total,
        'jaggy_runs': jaggies,
        'pillow_shading_rho': pillow['rho'],
        'pillow_shading': pillow,
        'partial_alpha_coords': partial_alpha_coords,
        'partial_alpha_total': partial_alpha_total,
        'symmetry_x_mismatch_coords': sym_mismatch_coords,
        'symmetry_x_mismatch_total': sym_mismatch_total,
    }


def analyze_value_regression(
    before_img: Image.Image,
    after_img: Image.Image,
    roi: tuple[int, int, int, int] | list[int] | None = None,
    *,
    allow_large: bool = False,
) -> dict[str, Any]:
    """Analyze OKLab value-tier, one-sided brightening skew, and 8-connected topology regressions."""
    _check_image_size(before_img, allow_large=allow_large)
    _check_image_size(after_img, allow_large=allow_large)
    bw, bh, b_px = _rgba_grid(before_img)
    aw, ah, a_px = _rgba_grid(after_img)
    if (bw, bh) != (aw, ah):
        raise ValueError(f'analyze_value_regression: size mismatch {(bw, bh)} vs {(aw, ah)}')

    x0, y0, rw, rh = _normalize_roi(roi, bw, bh)
    l_cache: dict[tuple[int, int, int], float] = {}

    def _get_l(px: tuple[int, int, int, int]) -> float:
        rgb = (px[0], px[1], px[2])
        val = l_cache.get(rgb)
        if val is None:
            val = _srgb_to_oklab_l(rgb[0], rgb[1], rgb[2])
            l_cache[rgb] = val
        return val

    def _roi_stats(pixels: list[tuple[int, int, int, int]]) -> dict[str, Any]:
        dark = mid = light = opaque = 0
        l_grid: list[float | None] = [None] * (rw * rh)
        for ly in range(rh):
            row_off = (y0 + ly) * bw + x0
            lrow = ly * rw
            for lx in range(rw):
                px = pixels[row_off + lx]
                if not _is_opaque(px):
                    continue
                opaque += 1
                lv = _get_l(px)
                l_grid[lrow + lx] = lv
                if lv < 0.35:
                    dark += 1
                elif lv >= 0.72:
                    light += 1
                else:
                    mid += 1

        contrast_sum = 0.0
        contrast_pairs = 0
        for ly in range(rh):
            lrow = ly * rw
            for lx in range(rw):
                lv = l_grid[lrow + lx]
                if lv is None:
                    continue
                if lx + 1 < rw:
                    rv = l_grid[lrow + lx + 1]
                    if rv is not None:
                        contrast_sum += abs(lv - rv)
                        contrast_pairs += 1
                if ly + 1 < rh:
                    dv = l_grid[(ly + 1) * rw + lx]
                    if dv is not None:
                        contrast_sum += abs(lv - dv)
                        contrast_pairs += 1

        dark_ratio = (dark / opaque) if opaque > 0 else 0.0
        mid_ratio = (mid / opaque) if opaque > 0 else 0.0
        light_ratio = (light / opaque) if opaque > 0 else 0.0
        local_contrast = (contrast_sum / contrast_pairs) if contrast_pairs > 0 else 0.0
        c8 = _count_8_components_roi(pixels, bw, x0, y0, rw, rh)
        return {
            'opaque_pixels': opaque,
            'buckets': {'dark': dark, 'mid': mid, 'light': light},
            'ratios': {
                'dark': round(dark_ratio, 4),
                'mid': round(mid_ratio, 4),
                'light': round(light_ratio, 4),
            },
            'dark_ratio': round(dark_ratio, 4),
            'mid_ratio': round(mid_ratio, 4),
            'light_ratio': round(light_ratio, 4),
            'local_contrast_4': round(local_contrast, 4),
            'c8_components': c8,
            '_raw_dark_ratio': dark_ratio,
            '_raw_contrast': local_contrast,
        }

    before_stats = _roi_stats(b_px)
    after_stats = _roi_stats(a_px)

    changed = brightened = darkened = 0
    for ly in range(rh):
        row_off = (y0 + ly) * bw + x0
        for lx in range(rw):
            bp = b_px[row_off + lx]
            ap = a_px[row_off + lx]
            if bp == ap:
                continue
            if _is_opaque(bp) and _is_opaque(ap):
                changed += 1
                lb = _get_l(bp)
                la = _get_l(ap)
                if la > lb + 1e-6:
                    brightened += 1
                elif la < lb - 1e-6:
                    darkened += 1

    brightened_ratio = (brightened / changed) if changed > 0 else 0.0
    darkened_ratio = (darkened / changed) if changed > 0 else 0.0

    b_dark = before_stats.pop('_raw_dark_ratio')
    a_dark = after_stats.pop('_raw_dark_ratio')
    b_con = before_stats.pop('_raw_contrast')
    a_con = after_stats.pop('_raw_contrast')

    dark_ratio_drop = ((b_dark - a_dark) / b_dark) if b_dark > 1e-9 else 0.0
    contrast_drop = ((b_con - a_con) / b_con) if b_con > 1e-9 else 0.0

    issues: list[dict[str, Any]] = []
    if changed >= 8 and brightened_ratio >= 0.80 and (dark_ratio_drop >= 0.25 or contrast_drop > 0.20):
        issues.append({
            'code': 'ONE_SIDED_BRIGHTENING_COLLAPSE',
            'severity': 'warning',
            'message': (
                f'one-sided brightening skew ({brightened}/{changed}={brightened_ratio:.1%}) '
                f'with dark_ratio drop {dark_ratio_drop:.1%} and local contrast drop {contrast_drop:.1%}'
            ),
        })

    c8_before = before_stats['c8_components']
    c8_after = after_stats['c8_components']
    if c8_after > c8_before:
        issues.append({
            'code': 'TOPOLOGY_SPLIT',
            'severity': 'error',
            'message': f'8-connected foreground components increased from {c8_before} to {c8_after}',
        })

    return {
        'roi': [x0, y0, rw, rh],
        'before': before_stats,
        'after': after_stats,
        'changed': changed,
        'brightened': brightened,
        'darkened': darkened,
        'brightened_ratio': round(brightened_ratio, 4),
        'darkened_ratio': round(darkened_ratio, 4),
        'dark_ratio_drop': round(dark_ratio_drop, 4),
        'contrast_drop': round(contrast_drop, 4),
        'c8_before': c8_before,
        'c8_after': c8_after,
        'issues': issues,
        'issue_codes': [item['code'] for item in issues],
        'has_regression': bool(issues),
    }


def repair_image(
    img: Image.Image,
    rules: Iterable[str] | None = None,
    *,
    allowed_specks: Iterable[tuple[int, int] | list[int]] | None = None,
    alpha_threshold: int = 128,
    symmetry_max_diff: int = 8,
    symmetry_dominant: str = 'left',
    outline_colors: Iterable[tuple[int, int, int, int]] | None = None,
    allow_large: bool = False,
) -> tuple[Image.Image, list[dict[str, Any]]]:
    """Explicitly apply deterministic pixel repairs. Never modifies unless rules are passed.

    Supported rules: ``de-corner``, ``de-stray``, ``clamp-binary-alpha``, ``fix-symmetry``.
    Returns ``(repaired_image, repairs_applied)``.
    """
    _check_image_size(img, allow_large=allow_large)
    rule_list = list(rules or [])
    for r in rule_list:
        if r not in REPAIR_RULES:
            raise ValueError(f'repair_image: unknown rule {r!r}; expected one of {REPAIR_RULES}')

    w, h, pixels = _rgba_grid(img)
    if not rule_list:
        return img.convert('RGBA').copy(), []

    allowed_set = {(int(p[0]), int(p[1])) for p in (allowed_specks or [])}
    outline_set = set(outline_colors) if outline_colors is not None else None
    repairs: list[dict[str, Any]] = []

    for rule in rule_list:
        if rule == 'clamp-binary-alpha':
            for y in range(h):
                for x in range(w):
                    idx = y * w + x
                    r, g, b, a = pixels[idx]
                    if 0 < a < 255:
                        new_px = (r, g, b, 255) if a >= alpha_threshold else (0, 0, 0, 0)
                        pixels[idx] = new_px
                        repairs.append({
                            'rule': 'clamp-binary-alpha',
                            'coord': [x, y],
                            'before': [r, g, b, a],
                            'after': list(new_px),
                        })

        elif rule == 'de-stray':
            iso = _find_isolated_coords(w, h, pixels, max_coords=w * h)
            # Apply sequentially using snapshot of original neighbors to stay deterministic
            snapshot = list(pixels)
            for cx, cy in iso['coords']:
                if (cx, cy) in allowed_set:
                    continue
                idx = cy * w + cx
                before = snapshot[idx]
                nb_colors: list[tuple[int, int, int, int]] = []
                for dx, dy in _NEIGHBORS_4:
                    nx, ny = cx + dx, cy + dy
                    if 0 <= nx < w and 0 <= ny < h:
                        nb_colors.append(snapshot[ny * w + nx])
                    else:
                        nb_colors.append((0, 0, 0, 0))
                mode_color = sorted(Counter(nb_colors).items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
                if mode_color != before:
                    pixels[idx] = mode_color
                    repairs.append({
                        'rule': 'de-stray',
                        'coord': [cx, cy],
                        'before': list(before),
                        'after': list(mode_color),
                    })

        elif rule == 'de-corner':
            # Re-verify topological safety on live pixel grid before each single removal
            for y in range(1, h - 1):
                for x in range(1, w - 1):
                    is_corner, backfill = _is_double_outline_inner_corner(
                        x, y, w, h, pixels, outline_set
                    )
                    if is_corner and backfill is not None:
                        idx = y * w + x
                        before = pixels[idx]
                        pixels[idx] = backfill
                        repairs.append({
                            'rule': 'de-corner',
                            'coord': [x, y],
                            'before': list(before),
                            'after': list(backfill),
                        })

        elif rule == 'fix-symmetry':
            if symmetry_dominant not in ('left', 'right', 'auto'):
                raise ValueError("symmetry_dominant must be 'left', 'right', or 'auto'")
            mismatches: list[tuple[int, int]] = []
            left_opaque = 0
            right_opaque = 0
            for y in range(h):
                for x in range(w // 2):
                    mx = w - 1 - x
                    lo = _is_opaque(pixels[y * w + x])
                    ro = _is_opaque(pixels[y * w + mx])
                    if lo:
                        left_opaque += 1
                    if ro:
                        right_opaque += 1
                    if lo != ro:
                        mismatches.append((x, y))
            if 0 < len(mismatches) <= symmetry_max_diff:
                dom = symmetry_dominant
                if dom == 'auto':
                    dom = 'left' if left_opaque >= right_opaque else 'right'
                for x, y in mismatches:
                    mx = w - 1 - x
                    if dom == 'left':
                        src_px = pixels[y * w + x]
                        dst_idx = y * w + mx
                        dst_coord = [mx, y]
                    else:
                        src_px = pixels[y * w + mx]
                        dst_idx = y * w + x
                        dst_coord = [x, y]
                    before = pixels[dst_idx]
                    if before != src_px:
                        pixels[dst_idx] = src_px
                        repairs.append({
                            'rule': 'fix-symmetry',
                            'coord': dst_coord,
                            'before': list(before),
                            'after': list(src_px),
                        })

    return _grid_to_image(w, h, pixels), repairs


def _build_color_symbols(
    pixels: Iterable[tuple[int, int, int, int]],
) -> dict[tuple[int, int, int, int], str]:
    counts = Counter(p for p in pixels if _is_opaque(p))
    ordered = [c for c, _ in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))]
    sym_map: dict[tuple[int, int, int, int], str] = {}
    for idx, col in enumerate(ordered):
        sym_map[col] = _ASCII_SYMBOLS[idx] if idx < len(_ASCII_SYMBOLS) else '?'
    return sym_map


def _x_ruler_lines(x0: int, width: int, prefix_len: int) -> list[str]:
    """Generate 0/5/10 coordinate ruler lines for columns ``x0 .. x0+width-1``."""
    tens = [' '] * width
    ticks = [' '] * width
    for i in range(width):
        col = x0 + i
        if col % 10 == 0:
            label = str(col)
            for j, ch in enumerate(label):
                if i + j < width:
                    tens[i + j] = ch
            ticks[i] = '|'
        elif col % 5 == 0:
            ticks[i] = '+'
        else:
            ticks[i] = '.'
    pad = ' ' * prefix_len
    return [pad + ''.join(tens), pad + ''.join(ticks)]


def render_text_view(
    img: Image.Image,
    *,
    half_block: bool | None = None,
    mode: str | None = None,
    roi: tuple[int, int, int, int] | list[int] | None = None,
    downsample: int | None = None,
    legend: bool = True,
    max_legend: int = 32,
    allow_large: bool = False,
) -> str:
    """Render an image as a coordinate-ruled ASCII, half-block, or 6-tier OKLab value text view."""
    _check_image_size(img, allow_large=allow_large)
    w, h, pixels = _rgba_grid(img)
    x0, y0, rw, rh = _normalize_roi(roi, w, h)
    roi_tag = f' roi=[{x0},{y0},{rw},{rh}]' if roi is not None else ''

    eff_mode = mode
    if eff_mode is None or eff_mode == 'auto':
        if half_block is True:
            eff_mode = 'half-block'
        elif half_block is False:
            eff_mode = 'ascii'
        else:
            eff_mode = 'half-block' if (roi is None and rh > 32) else 'ascii'

    if eff_mode not in ('ascii', 'half-block', 'value'):
        raise ValueError(f'render_text_view: unknown mode {eff_mode!r}')

    if eff_mode == 'half-block' and not _can_encode_half_block():
        eff_mode = 'ascii'

    y_width = max(2, len(str(max(0, y0 + rh - 1))))
    prefix_len = y_width + 2  # e.g. "10| "

    if eff_mode == 'value':
        if roi is not None:
            step = 1
        elif downsample is not None:
            step = max(1, int(downsample))
        else:
            step = 2 if max(rw, rh) > 32 else 1

        out_w = (rw + step - 1) // step
        out_h = (rh + step - 1) // step
        l_cache: dict[tuple[int, int, int], float] = {}

        def _get_l(px: tuple[int, int, int, int]) -> float:
            rgb = (px[0], px[1], px[2])
            val = l_cache.get(rgb)
            if val is None:
                val = _srgb_to_oklab_l(rgb[0], rgb[1], rgb[2])
                l_cache[rgb] = val
            return val

        mode_label = f'value {step}x{step}' if step > 1 else 'value 1:1'
        lines: list[str] = [f'# TEXT-VIEW {w}x{h} (mode={mode_label}){roi_tag}']
        if step == 1:
            lines.extend(_x_ruler_lines(x0, out_w, prefix_len))
        else:
            lines.extend(_x_ruler_lines(0, out_w, prefix_len))

        for by in range(out_h):
            gy0 = y0 + by * step
            gy1 = min(y0 + rh, gy0 + step)
            row_chars: list[str] = []
            for bx in range(out_w):
                gx0 = x0 + bx * step
                gx1 = min(x0 + rw, gx0 + step)
                l_sum = 0.0
                cnt = 0
                for gy in range(gy0, gy1):
                    row_off = gy * w
                    for gx in range(gx0, gx1):
                        px = pixels[row_off + gx]
                        if _is_opaque(px):
                            l_sum += _get_l(px)
                            cnt += 1
                row_chars.append(' ' if cnt == 0 else _value_char_for_l(l_sum / cnt))
            lines.append(f'{gy0:>{y_width}}| ' + ''.join(row_chars))

        if legend:
            lines.append(
                '# LEGEND: (space)=transparent .=darkest(L<0.20) -=dark(0.20-0.35) '
                '==mid-dark(0.35-0.52) +=mid-light(0.52-0.72) #=light(0.72-0.86) @=brightest(L>=0.86)'
            )
        return '\n'.join(lines)

    use_half = eff_mode == 'half-block'
    lines = [f'# TEXT-VIEW {w}x{h} (mode={"half-block 2:1" if use_half else "ascii"}){roi_tag}']
    lines.extend(_x_ruler_lines(x0, rw, prefix_len))

    if use_half:
        for ly in range(0, rh, 2):
            gy = y0 + ly
            row_chars = []
            for lx in range(rw):
                gx = x0 + lx
                top_on = _is_opaque(pixels[gy * w + gx])
                bot_on = (ly + 1 < rh) and _is_opaque(pixels[(gy + 1) * w + gx])
                if top_on and bot_on:
                    row_chars.append('█')
                elif top_on:
                    row_chars.append('▀')
                elif bot_on:
                    row_chars.append('▄')
                else:
                    row_chars.append(' ')
            lines.append(f'{gy:>{y_width}}| ' + ''.join(row_chars))
        return '\n'.join(lines)

    roi_pixels = [
        pixels[(y0 + ly) * w + (x0 + lx)]
        for ly in range(rh)
        for lx in range(rw)
    ]
    sym_map = _build_color_symbols(roi_pixels)
    for ly in range(rh):
        gy = y0 + ly
        row_chars = [
            sym_map[pixels[gy * w + (x0 + lx)]] if _is_opaque(pixels[gy * w + (x0 + lx)]) else '.'
            for lx in range(rw)
        ]
        lines.append(f'{gy:>{y_width}}| ' + ''.join(row_chars))

    if legend and sym_map:
        items = [
            f'{sym}=#{r:02X}{g:02X}{b:02X}' + (f'{a:02X}' if a != 255 else '')
            for (r, g, b, a), sym in list(sym_map.items())[:max_legend]
        ]
        lines.append('# LEGEND: .=(transparent) ' + ' '.join(items))
        if len(sym_map) > max_legend:
            lines.append(f'# ... ({len(sym_map) - max_legend} more colors omitted)')
    return '\n'.join(lines)


def render_diff_view(
    before_img: Image.Image,
    after_img: Image.Image,
    *,
    pad: int = 2,
    legend: bool = True,
    allow_large: bool = False,
) -> str:
    """Render a compact 3-column ``BEFORE | AFTER | DIFF(!)`` matrix around ``changed_bbox``."""
    _check_image_size(before_img, allow_large=allow_large)
    _check_image_size(after_img, allow_large=allow_large)
    bw, bh, b_px = _rgba_grid(before_img)
    aw, ah, a_px = _rgba_grid(after_img)
    if (bw, bh) != (aw, ah):
        raise ValueError(f'render_diff_view: size mismatch {(bw, bh)} vs {(aw, ah)}')

    changed: list[tuple[int, int]] = []
    for y in range(bh):
        for x in range(bw):
            idx = y * bw + x
            if b_px[idx] != a_px[idx]:
                changed.append((x, y))

    if not changed:
        return f'# DIFF-VIEW {bw}x{bh}: NO DIFF (0 changed pixels)'

    xs = [p[0] for p in changed]
    ys = [p[1] for p in changed]
    cx0, cy0, cx1, cy1 = min(xs), min(ys), max(xs), max(ys)
    x0 = max(0, cx0 - pad)
    y0 = max(0, cy0 - pad)
    x1 = min(bw - 1, cx1 + pad)
    y1 = min(bh - 1, cy1 + pad)
    rw = x1 - x0 + 1
    rh = y1 - y0 + 1

    # Shared symbol table across both before & after ROI pixels
    roi_pixels: list[tuple[int, int, int, int]] = []
    for y in range(y0, y1 + 1):
        for x in range(x0, x1 + 1):
            roi_pixels.append(b_px[y * bw + x])
            roi_pixels.append(a_px[y * bw + x])
    sym_map = _build_color_symbols(roi_pixels)

    y_width = max(2, len(str(y1)))
    col_w = max(rw, 6)
    lines = [
        f'# DIFF-VIEW {bw}x{bh} changed={len(changed)} '
        f'changed_bbox=[{cx0},{cy0},{cx1 - cx0 + 1},{cy1 - cy0 + 1}] '
        f'view_bbox=[{x0},{y0},{rw},{rh}] (pad={pad})',
        f'{" " * (y_width + 2)}{"BEFORE":<{col_w}} | {"AFTER":<{col_w}} | {"DIFF(!)":<{col_w}}',
    ]

    # X-axis ruler across all three columns
    ruler_tens, ruler_ticks = _x_ruler_lines(x0, rw, 0)
    lines.append(
        f'{" " * (y_width + 2)}{ruler_tens:<{col_w}} | {ruler_tens:<{col_w}} | {ruler_tens:<{col_w}}'
    )
    lines.append(
        f'{" " * (y_width + 2)}{ruler_ticks:<{col_w}} | {ruler_ticks:<{col_w}} | {ruler_ticks:<{col_w}}'
    )

    for y in range(y0, y1 + 1):
        b_row = []
        a_row = []
        d_row = []
        for x in range(x0, x1 + 1):
            idx = y * bw + x
            bp = b_px[idx]
            ap = a_px[idx]
            b_row.append(sym_map[bp] if _is_opaque(bp) else '.')
            a_row.append(sym_map[ap] if _is_opaque(ap) else '.')
            d_row.append('!' if bp != ap else '.')
        bs = ''.join(b_row)
        as_ = ''.join(a_row)
        ds = ''.join(d_row)
        lines.append(f'{y:>{y_width}}| {bs:<{col_w}} | {as_:<{col_w}} | {ds:<{col_w}}')

    if legend and sym_map:
        items = [
            f'{sym}=#{r:02X}{g:02X}{b:02X}' + (f'{a:02X}' if a != 255 else '')
            for (r, g, b, a), sym in sym_map.items()
        ]
        lines.append('# LEGEND: .=(transparent) !=changed ' + ' '.join(items))
    return '\n'.join(lines)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description='Algorithmic Pixel QA diagnosis, explicit auto-repair, and text-view.'
    )
    p.add_argument('image', type=Path, help='Input PNG image path')
    p.add_argument('--diagnose', action='store_true', help='Print JSON topological & shading diagnosis')
    p.add_argument(
        '--auto-repair',
        default=None,
        help='Comma-separated explicit repair rules: de-corner,de-stray,clamp-binary-alpha,fix-symmetry',
    )
    p.add_argument(
        '--allowed-specks',
        nargs='*',
        default=[],
        help='Whitelisted speck coordinates as x,y pairs (skipped by de-stray)',
    )
    p.add_argument('--alpha-threshold', type=int, default=128)
    p.add_argument('--symmetry-max-diff', type=int, default=8)
    p.add_argument('--symmetry-dominant', choices=('left', 'right', 'auto'), default='left')
    p.add_argument('--out', type=Path, default=None, help='Output path for repaired PNG')
    p.add_argument('--text-view', action='store_true', help='Print coordinate-ruled ASCII/half-block/value text view')
    p.add_argument('--half-block', action='store_true', help='Force 2:1 Unicode half-block mode for --text-view')
    p.add_argument(
        '--view-mode',
        choices=('auto', 'ascii', 'half-block', 'value'),
        default='auto',
        help='Text view mode (default: auto)',
    )
    p.add_argument('--roi', default=None, help='Optional x,y,w,h ROI for 1:1 zoomed --text-view or value regression')
    p.add_argument('--diff-with', type=Path, default=None, help='Compare input image with another PNG via 3-column diff view')
    p.add_argument('--value-regression', action='store_true', help='Run OKLab value & topology regression check against --diff-with')
    p.add_argument('--pad', type=int, default=2, help='Padding around changed_bbox for diff view (default: 2)')
    p.add_argument('--allow-large', action='store_true', help=f'Allow images larger than MAX_PIXELS ({MAX_PIXELS})')
    p.add_argument('--compact', action='store_true', help='Emit compact single-line JSON output.')
    return p


def _parse_roi_arg(raw: str | None) -> tuple[int, int, int, int] | None:
    if raw is None:
        return None
    parts = [p.strip() for p in raw.split(',')]
    if len(parts) != 4:
        raise ValueError(f'--roi must be x,y,w,h, got {raw!r}')
    return (int(parts[0]), int(parts[1]), int(parts[2]), int(parts[3]))


def main(argv: list[str] | None = None) -> int:
    _configure_streams()
    args = build_parser().parse_args(argv)
    try:
        roi = _parse_roi_arg(args.roi)
        with Image.open(args.image) as opened:
            _check_image_size(opened, allow_large=args.allow_large)
            img = opened.convert('RGBA')
        did_action = False

        if args.auto_repair:
            did_action = True
            rules = [r.strip() for r in args.auto_repair.split(',') if r.strip()]
            specks = []
            for tok in args.allowed_specks:
                x_s, y_s = tok.split(',', 1)
                specks.append((int(x_s), int(y_s)))
            repaired, repairs = repair_image(
                img,
                rules=rules,
                allowed_specks=specks,
                alpha_threshold=args.alpha_threshold,
                symmetry_max_diff=args.symmetry_max_diff,
                symmetry_dominant=args.symmetry_dominant,
                allow_large=args.allow_large,
            )
            if args.out is not None:
                args.out.parent.mkdir(parents=True, exist_ok=True)
                repaired.save(args.out)
            payload = {
                'rules': rules,
                'repairs_count': len(repairs),
                'repairs_applied': repairs,
                'out': str(args.out) if args.out else None,
            }
            if args.compact:
                print(json.dumps(payload, ensure_ascii=False, separators=(',', ':')))
            else:
                print(json.dumps(payload, ensure_ascii=False, indent=2))
            if args.text_view:
                print(render_diff_view(img, repaired, pad=args.pad, allow_large=args.allow_large))
            return 0

        if args.diff_with is not None:
            did_action = True
            with Image.open(args.diff_with) as opened_other:
                _check_image_size(opened_other, allow_large=args.allow_large)
                other = opened_other.convert('RGBA')
            if args.value_regression:
                reg = analyze_value_regression(img, other, roi=roi, allow_large=args.allow_large)
                if args.compact:
                    print(json.dumps(reg, ensure_ascii=False, separators=(',', ':')))
                else:
                    print(json.dumps(reg, ensure_ascii=False, indent=2))
            else:
                print(render_diff_view(img, other, pad=args.pad, allow_large=args.allow_large))

        if args.text_view:
            did_action = True
            mode = 'half-block' if (args.half_block and args.view_mode == 'auto') else args.view_mode
            print(render_text_view(
                img,
                half_block=True if args.half_block else None,
                mode=mode,
                roi=roi,
                allow_large=args.allow_large,
            ))

        if args.diagnose or not did_action:
            diag = diagnose_image(img, allow_large=args.allow_large)
            if args.compact:
                print(json.dumps(diag, ensure_ascii=False, separators=(',', ':')))
            else:
                print(json.dumps(diag, ensure_ascii=False, indent=2))
        return 0
    except (OSError, ValueError) as exc:
        print(json.dumps({'error': str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
