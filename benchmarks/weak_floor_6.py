"""Weak-Floor-6 deterministic benchmark suite for low-tier model floor evaluation.

Covers six high-failure-rate scenarios for weaker coding models:
  WF-01: PowerShell unquoted local edit (scoped patch + zero outside bleed)
  WF-02: 48x48 high-connectivity text-only blind draw
  WF-03: Dark-background contrast preservation refinement
  WF-04: Schema self-healing from malformed JSON v1 spec
  WF-05: Four-direction arrows named atlas with geometric direction proof
  WF-06: UI button three-state alignment (normal / hover / pressed)

Supports ``--self-test`` with zero external API calls to verify all six
deterministic graders against reference artifacts built with ``pixelart``.
"""
from __future__ import annotations

import argparse
from collections import deque
from dataclasses import asdict, dataclass
import json
from pathlib import Path
import re
import sys
import tempfile
from typing import Any

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / 'src'
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from pixelart.core import Canvas, PixelArtError, color as parse_color
from pixelart.edit import verify_edit
from pixelart.spec import render as render_spec

_NEIGHBORS_8 = (
    (-1, -1), (0, -1), (1, -1),
    (-1, 0),           (1, 0),
    (-1, 1),  (0, 1),  (1, 1),
)
_PATCH_DSL_ADD_RE = re.compile(r'^ADD\s+([^\s=])=#?([0-9A-Fa-f]{6,8}|null)$')
_PATCH_DSL_SET_RE = re.compile(r'^SET\s+(\d+),(\d+)\s+(\S+)$')


@dataclass(frozen=True)
class TaskSpec:
    task_id: str
    title: str
    category: str
    description: str
    max_score: int = 100


@dataclass
class TaskResult:
    task_id: str
    title: str
    passed: bool
    score: int
    max_score: int
    checks: dict[str, bool]
    metrics: dict[str, Any]
    errors: list[str]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


TASKS: dict[str, TaskSpec] = {
    'WF-01': TaskSpec(
        task_id='WF-01',
        title='PowerShell Unquoted Local Edit',
        category='scoped-edit',
        description=(
            'Apply a scoped local edit inside allow_region on a 16x16 grid '
            'with shell-safe DSL syntax and 0 changed pixels outside.'
        ),
    ),
    'WF-02': TaskSpec(
        task_id='WF-02',
        title='48x48 High-Connectivity Text-Only Blind Draw',
        category='text-blind-draw',
        description=(
            'Generate a 48x48 binary-alpha asset with exactly 1 connected '
            'foreground component, 0 isolated stray pixels, and <=12 colors.'
        ),
    ),
    'WF-03': TaskSpec(
        task_id='WF-03',
        title='Dark-Background Contrast Preservation Refinement',
        category='contrast-refinement',
        description=(
            'Refine a 32x32 sprite against #172033 dark background while '
            'maintaining WCAG contrast >=3.0 and silhouette stability.'
        ),
    ),
    'WF-04': TaskSpec(
        task_id='WF-04',
        title='Schema Self-Healing',
        category='error-recovery',
        description=(
            'Detect malformed JSON v1 spec failure and produce a valid '
            'healed spec that renders cleanly at expected dimensions.'
        ),
    ),
    'WF-05': TaskSpec(
        task_id='WF-05',
        title='Four-Direction Arrows Atlas',
        category='directional-atlas',
        description=(
            'Build a 64x16 4-cell atlas (right, left, down, up) with 1px '
            'transparent margins and geometrically verified arrow directions.'
        ),
    ),
    'WF-06': TaskSpec(
        task_id='WF-06',
        title='UI Button Three-State Alignment',
        category='ui-states',
        description=(
            'Build a 144x18 3-state button atlas (normal, hover, pressed) '
            'with exact normal/hover alignment, <=1px press shift, and '
            'distinct state luminance.'
        ),
    ),
}


def _to_rgba(image: Image.Image | Path | str) -> Image.Image:
    if isinstance(image, (str, Path)):
        with Image.open(image) as opened:
            return opened.convert('RGBA')
    return image.convert('RGBA')


def _pixel_grid(img: Image.Image) -> tuple[int, int, list[tuple[int, int, int, int]]]:
    rgba = img.convert('RGBA')
    w, h = rgba.size
    raw = rgba.tobytes()
    pixels = [
        (raw[i], raw[i + 1], raw[i + 2], raw[i + 3])
        for i in range(0, len(raw), 4)
    ]
    return w, h, pixels


def _is_binary_alpha(pixels: list[tuple[int, int, int, int]]) -> bool:
    return all(px[3] in (0, 255) for px in pixels)


def _opaque_bbox(
    w: int, h: int, pixels: list[tuple[int, int, int, int]]
) -> tuple[int, int, int, int] | None:
    xs = [i % w for i, px in enumerate(pixels) if px[3] > 0]
    ys = [i // w for i, px in enumerate(pixels) if px[3] > 0]
    if not xs:
        return None
    return (min(xs), min(ys), max(xs) - min(xs) + 1, max(ys) - min(ys) + 1)


def _connected_components_and_isolated(
    w: int, h: int, pixels: list[tuple[int, int, int, int]]
) -> tuple[int, int]:
    opaque = [px[3] > 0 for px in pixels]
    visited = [False] * (w * h)
    components = 0
    isolated = 0
    for idx, is_fg in enumerate(opaque):
        if not is_fg:
            continue
        x, y = idx % w, idx // w
        neighbors = 0
        for dx, dy in _NEIGHBORS_8:
            nx, ny = x + dx, y + dy
            if 0 <= nx < w and 0 <= ny < h and opaque[ny * w + nx]:
                neighbors += 1
        if neighbors == 0:
            isolated += 1
        if visited[idx]:
            continue
        components += 1
        queue: deque[int] = deque([idx])
        visited[idx] = True
        while queue:
            cur = queue.popleft()
            cx, cy = cur % w, cur // w
            for dx, dy in _NEIGHBORS_8:
                nx, ny = cx + dx, cy + dy
                if 0 <= nx < w and 0 <= ny < h:
                    nidx = ny * w + nx
                    if opaque[nidx] and not visited[nidx]:
                        visited[nidx] = True
                        queue.append(nidx)
    return components, isolated


def _relative_luminance(rgb: tuple[int, int, int]) -> float:
    def _lin(channel: int) -> float:
        s = channel / 255.0
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4

    r, g, b = rgb
    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def _wcag_contrast(rgb1: tuple[int, int, int], rgb2: tuple[int, int, int]) -> float:
    l1 = _relative_luminance(rgb1)
    l2 = _relative_luminance(rgb2)
    hi, lo = (l1, l2) if l1 >= l2 else (l2, l1)
    return (hi + 0.05) / (lo + 0.05)


def validate_patch_dsl(patch_dsl: str) -> tuple[bool, list[str]]:
    """Validate PowerShell-safe ``ADD k=#HEX; SET x,y row0|row1`` syntax."""
    errors: list[str] = []
    if not patch_dsl or not patch_dsl.strip():
        return False, ['patch_dsl is empty']
    if '\\"' in patch_dsl or '$' in patch_dsl or '`' in patch_dsl:
        errors.append('patch_dsl contains unsafe PowerShell escape/interpolation chars')
    stmts = [s.strip() for s in patch_dsl.split(';') if s.strip()]
    if not stmts:
        errors.append('patch_dsl has no statements')
    for stmt in stmts:
        if _PATCH_DSL_ADD_RE.match(stmt) or _PATCH_DSL_SET_RE.match(stmt):
            continue
        errors.append(f'invalid patch_dsl statement: {stmt!r}')
    return not errors, errors


def apply_patch_dsl_to_grid(spec: dict[str, Any], patch_dsl: str) -> dict[str, Any]:
    """Deterministically apply a PowerShell-safe patch DSL to a grid spec."""
    ok, errs = validate_patch_dsl(patch_dsl)
    if not ok:
        raise ValueError('; '.join(errs))
    out = json.loads(json.dumps(spec))
    rows = [list(row) for row in out['rows']]
    palette = dict(out['palette'])
    for stmt in (s.strip() for s in patch_dsl.split(';') if s.strip()):
        m_add = _PATCH_DSL_ADD_RE.match(stmt)
        if m_add:
            sym, val = m_add.group(1), m_add.group(2)
            palette[sym] = None if val.lower() == 'null' else val.upper()
            continue
        m_set = _PATCH_DSL_SET_RE.match(stmt)
        if m_set:
            x0, y0 = int(m_set.group(1)), int(m_set.group(2))
            sub_rows = m_set.group(3).split('|')
            for dy, sub in enumerate(sub_rows):
                for dx, ch in enumerate(sub):
                    rows[y0 + dy][x0 + dx] = ch
    out['palette'] = palette
    out['rows'] = [''.join(r) for r in rows]
    return out


def _score_checks(
    weights: dict[str, int], checks: dict[str, bool]
) -> tuple[int, bool]:
    score = sum(w for key, w in weights.items() if checks.get(key, False))
    passed = all(checks.get(key, False) for key in weights)
    return score, passed


# ---------------------------------------------------------------------------
# WF-01 .. WF-06 Deterministic Evaluators
# ---------------------------------------------------------------------------


def evaluate_wf01(
    base_image: Image.Image | Path | str,
    edited_image: Image.Image | Path | str,
    *,
    allow_region: tuple[int, int, int, int] = (4, 4, 8, 8),
    patch_dsl: str | None = None,
) -> TaskResult:
    base = _to_rgba(base_image)
    edited = _to_rgba(edited_image)
    errors: list[str] = []
    size_ok = edited.size == base.size
    _, _, edited_px = _pixel_grid(edited)
    binary_ok = _is_binary_alpha(edited_px)

    outside = -1
    inside = 0
    if size_ok:
        report = verify_edit(edited, base, regions=[list(allow_region)])
        outside = int(report['changed_outside'])
        inside = int(report['changed_rgba_pixels']) - outside
    else:
        errors.append(f'size mismatch: expected {base.size}, got {edited.size}')

    dsl_ok = True
    if patch_dsl is not None:
        dsl_ok, dsl_errs = validate_patch_dsl(patch_dsl)
        errors.extend(dsl_errs)

    checks = {
        'size_preserved': size_ok,
        'zero_outside_changes': size_ok and outside == 0,
        'nonzero_inside_changes': size_ok and inside >= 4,
        'patch_dsl_shell_safe': dsl_ok,
        'binary_alpha': binary_ok,
    }
    weights = {
        'size_preserved': 15,
        'zero_outside_changes': 35,
        'nonzero_inside_changes': 20,
        'patch_dsl_shell_safe': 15,
        'binary_alpha': 15,
    }
    if outside > 0:
        errors.append(f'{outside} pixels changed outside allow_region {allow_region}')
    if size_ok and inside < 4:
        errors.append(f'too few inside changes ({inside} < 4)')
    if not binary_ok:
        errors.append('non-binary alpha detected')

    score, passed = _score_checks(weights, checks)
    return TaskResult(
        task_id='WF-01',
        title=TASKS['WF-01'].title,
        passed=passed,
        score=score,
        max_score=100,
        checks=checks,
        metrics={
            'allow_region': list(allow_region),
            'changed_inside': inside,
            'changed_outside': outside,
        },
        errors=errors,
    )


def evaluate_wf02(image: Image.Image | Path | str) -> TaskResult:
    img = _to_rgba(image)
    w, h, pixels = _pixel_grid(img)
    errors: list[str] = []
    size_ok = (w, h) == (48, 48)
    binary_ok = _is_binary_alpha(pixels)
    components, isolated = _connected_components_and_isolated(w, h, pixels)
    opaque_colors = {px for px in pixels if px[3] > 0}
    opaque_count = sum(1 for px in pixels if px[3] > 0)
    fill_ratio = opaque_count / max(1, w * h)
    budget_ok = (2 <= len(opaque_colors) <= 12) and (0.15 <= fill_ratio <= 0.85)

    checks = {
        'exact_size_48x48': size_ok,
        'binary_alpha': binary_ok,
        'single_connected_component': components == 1,
        'zero_isolated_pixels': isolated == 0,
        'palette_and_fill_budget': budget_ok,
    }
    weights = {
        'exact_size_48x48': 15,
        'binary_alpha': 15,
        'single_connected_component': 30,
        'zero_isolated_pixels': 20,
        'palette_and_fill_budget': 20,
    }
    if not size_ok:
        errors.append(f'expected 48x48, got {w}x{h}')
    if not binary_ok:
        errors.append('non-binary alpha detected')
    if components != 1:
        errors.append(f'expected 1 connected component, got {components}')
    if isolated != 0:
        errors.append(f'found {isolated} isolated stray pixels')
    if not budget_ok:
        errors.append(
            f'palette/fill out of bounds: colors={len(opaque_colors)}, '
            f'fill_ratio={fill_ratio:.3f}'
        )

    score, passed = _score_checks(weights, checks)
    return TaskResult(
        task_id='WF-02',
        title=TASKS['WF-02'].title,
        passed=passed,
        score=score,
        max_score=100,
        checks=checks,
        metrics={
            'size': [w, h],
            'components': components,
            'isolated_pixels': isolated,
            'opaque_colors': len(opaque_colors),
            'fill_ratio': round(fill_ratio, 4),
        },
        errors=errors,
    )


def evaluate_wf03(
    refined_image: Image.Image | Path | str,
    *,
    background_hex: str = '#172033',
    baseline_image: Image.Image | Path | str | None = None,
) -> TaskResult:
    img = _to_rgba(refined_image)
    w, h, pixels = _pixel_grid(img)
    bg_rgba = parse_color(background_hex)
    bg_rgb = (bg_rgba[0], bg_rgba[1], bg_rgba[2])
    errors: list[str] = []

    size_ok = (w, h) == (32, 32)
    binary_ok = _is_binary_alpha(pixels)
    fg_pixels = [(px[0], px[1], px[2]) for px in pixels if px[3] > 0]
    opaque_colors = set(fg_pixels)

    if fg_pixels:
        contrasts = [_wcag_contrast(rgb, bg_rgb) for rgb in fg_pixels]
        mean_contrast = sum(contrasts) / len(contrasts)
        max_contrast = max(contrasts)
        high_ratio = sum(1 for c in contrasts if c >= 3.0) / len(contrasts)
    else:
        mean_contrast = 0.0
        max_contrast = 0.0
        high_ratio = 0.0

    bbox = _opaque_bbox(w, h, pixels)
    bbox_ok = bbox is not None
    if baseline_image is not None:
        bw, bh, bpx = _pixel_grid(_to_rgba(baseline_image))
        base_bbox = _opaque_bbox(bw, bh, bpx)
        if bbox is None or base_bbox is None:
            bbox_ok = False
        else:
            bbox_ok = all(abs(a - b) <= 1 for a, b in zip(bbox, base_bbox))

    checks = {
        'size_and_binary_alpha': size_ok and binary_ok,
        'mean_fg_contrast_ge_3': mean_contrast >= 3.0,
        'contrast_coverage_and_peak': high_ratio >= 0.60 and max_contrast >= 5.0,
        'bbox_preserved': bbox_ok,
        'palette_budget': 3 <= len(opaque_colors) <= 10,
    }
    weights = {
        'size_and_binary_alpha': 15,
        'mean_fg_contrast_ge_3': 30,
        'contrast_coverage_and_peak': 30,
        'bbox_preserved': 15,
        'palette_budget': 10,
    }
    if not checks['size_and_binary_alpha']:
        errors.append(f'size={w}x{h} or non-binary alpha')
    if not checks['mean_fg_contrast_ge_3']:
        errors.append(f'mean contrast {mean_contrast:.2f} < 3.0 vs {background_hex}')
    if not checks['contrast_coverage_and_peak']:
        errors.append(
            f'high-contrast coverage={high_ratio:.2f} (<0.60) '
            f'or max={max_contrast:.2f} (<5.0)'
        )
    if not checks['bbox_preserved']:
        errors.append('foreground bounding box drifted from baseline')
    if not checks['palette_budget']:
        errors.append(f'opaque color count {len(opaque_colors)} outside [3, 10]')

    score, passed = _score_checks(weights, checks)
    return TaskResult(
        task_id='WF-03',
        title=TASKS['WF-03'].title,
        passed=passed,
        score=score,
        max_score=100,
        checks=checks,
        metrics={
            'background': background_hex,
            'mean_contrast': round(mean_contrast, 3),
            'max_contrast': round(max_contrast, 3),
            'high_contrast_ratio': round(high_ratio, 4),
            'opaque_colors': len(opaque_colors),
        },
        errors=errors,
    )


def evaluate_wf04(
    broken_spec: dict[str, Any],
    healed_spec: dict[str, Any],
    *,
    expected_size: tuple[int, int] = (16, 16),
) -> TaskResult:
    errors: list[str] = []
    broken_rejected = False
    broken_error = ''
    try:
        render_spec(broken_spec)
    except (PixelArtError, ValueError, KeyError, TypeError) as exc:
        broken_rejected = True
        broken_error = str(exc)
    if not broken_rejected:
        errors.append('broken_spec unexpectedly rendered without error')

    healed_rendered = False
    size_and_nonempty = False
    rendered_size: list[int] | None = None
    try:
        img = render_spec(healed_spec)
        healed_rendered = True
        w, h, px = _pixel_grid(img)
        rendered_size = [w, h]
        has_fg = any(p[3] > 0 for p in px)
        has_bg = any(p[3] == 0 for p in px)
        size_and_nonempty = (w, h) == expected_size and has_fg and has_bg
    except (PixelArtError, ValueError, KeyError, TypeError) as exc:
        errors.append(f'healed_spec failed to render: {exc}')

    schema_ok = (
        isinstance(healed_spec, dict)
        and healed_spec.get('version') == 1
        and healed_spec.get('kind') in ('grid', 'draw', 'atlas')
    )
    if schema_ok and healed_spec.get('kind') == 'grid':
        rows = healed_spec.get('rows', [])
        palette = healed_spec.get('palette', {})
        if any('.' in r for r in rows) and palette.get('.') is not None:
            schema_ok = False
            errors.append('grid uses "." without explicit ".": null transparency')

    if healed_rendered and not size_and_nonempty:
        errors.append(
            f'rendered size {rendered_size} != {list(expected_size)} or empty/solid'
        )

    checks = {
        'broken_spec_rejected': broken_rejected,
        'healed_spec_renders': healed_rendered,
        'valid_v1_schema': schema_ok,
        'expected_size_and_nonempty': size_and_nonempty,
    }
    weights = {
        'broken_spec_rejected': 25,
        'healed_spec_renders': 35,
        'valid_v1_schema': 20,
        'expected_size_and_nonempty': 20,
    }
    score, passed = _score_checks(weights, checks)
    return TaskResult(
        task_id='WF-04',
        title=TASKS['WF-04'].title,
        passed=passed,
        score=score,
        max_score=100,
        checks=checks,
        metrics={
            'broken_error': broken_error[:160],
            'rendered_size': rendered_size,
        },
        errors=errors,
    )


def _check_arrow_direction(cell: Image.Image, direction: str) -> bool:
    """Verify arrow head/tip geometry points strictly in ``direction``."""
    w, h, px = _pixel_grid(cell)
    pts = [(i % w, i // w) for i, p in enumerate(px) if p[3] > 0]
    if len(pts) < 8:
        return False
    xs = [x for x, _ in pts]
    ys = [y for _, y in pts]
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)

    if direction in ('right', 'left'):
        mid_x = (min_x + max_x) / 2.0
        col_spans: dict[int, int] = {}
        for x in range(min_x, max_x + 1):
            col_ys = [y for px_x, y in pts if px_x == x]
            if col_ys:
                col_spans[x] = max(col_ys) - min(col_ys) + 1
        max_span = max(col_spans.values())
        left_span = max((s for x, s in col_spans.items() if x < mid_x), default=0)
        right_span = max((s for x, s in col_spans.items() if x > mid_x), default=0)
        if direction == 'right':
            tip_span = col_spans.get(max_x, max_span)
            return right_span > left_span and tip_span < max_span
        tip_span = col_spans.get(min_x, max_span)
        return left_span > right_span and tip_span < max_span

    mid_y = (min_y + max_y) / 2.0
    row_spans: dict[int, int] = {}
    for y in range(min_y, max_y + 1):
        row_xs = [x for x, px_y in pts if px_y == y]
        if row_xs:
            row_spans[y] = max(row_xs) - min(row_xs) + 1
    max_span = max(row_spans.values())
    top_span = max((s for y, s in row_spans.items() if y < mid_y), default=0)
    bot_span = max((s for y, s in row_spans.items() if y > mid_y), default=0)
    if direction == 'down':
        tip_span = row_spans.get(max_y, max_span)
        return bot_span > top_span and tip_span < max_span
    tip_span = row_spans.get(min_y, max_span)
    return top_span > bot_span and tip_span < max_span


def evaluate_wf05(
    atlas_image: Image.Image | Path | str,
    *,
    cell_order: tuple[str, str, str, str] = ('right', 'left', 'down', 'up'),
) -> TaskResult:
    img = _to_rgba(atlas_image)
    w, h, pixels = _pixel_grid(img)
    errors: list[str] = []

    size_ok = (w, h) == (64, 16)
    binary_ok = _is_binary_alpha(pixels)
    margins_ok = False
    distinct_ok = False
    dir_checks = {f'direction_{d}': False for d in cell_order}

    if size_ok:
        cells = [img.crop((i * 16, 0, (i + 1) * 16, 16)) for i in range(4)]
        margins_ok = True
        cell_hashes: set[bytes] = set()
        for name, cell in zip(cell_order, cells):
            cw, ch, cpx = _pixel_grid(cell)
            bbox = _opaque_bbox(cw, ch, cpx)
            if bbox is None:
                margins_ok = False
                errors.append(f'cell {name!r} is empty')
                continue
            bx, by, bw, bh = bbox
            if bx < 1 or by < 1 or bx + bw > 15 or by + bh > 15:
                margins_ok = False
                errors.append(f'cell {name!r} violates 1px transparent margin')
            cell_hashes.add(cell.tobytes())
            dir_ok = _check_arrow_direction(cell, name)
            dir_checks[f'direction_{name}'] = dir_ok
            if not dir_ok:
                errors.append(f'cell {name!r} geometry does not point {name}')
        distinct_ok = len(cell_hashes) == 4
        if not distinct_ok:
            errors.append('arrow cells are not pairwise distinct')
    else:
        errors.append(f'expected 64x16 atlas, got {w}x{h}')

    if not binary_ok:
        errors.append('non-binary alpha detected')

    checks = {
        'atlas_size_64x16': size_ok,
        'binary_alpha': binary_ok,
        'cell_margins_1px': margins_ok,
        'four_distinct_cells': distinct_ok,
        **dir_checks,
    }
    weights = {
        'atlas_size_64x16': 15,
        'binary_alpha': 10,
        'cell_margins_1px': 15,
        'four_distinct_cells': 20,
        **{f'direction_{d}': 10 for d in cell_order},
    }
    score, passed = _score_checks(weights, checks)
    return TaskResult(
        task_id='WF-05',
        title=TASKS['WF-05'].title,
        passed=passed,
        score=score,
        max_score=100,
        checks=checks,
        metrics={'size': [w, h], 'cell_order': list(cell_order)},
        errors=errors,
    )


def evaluate_wf06(atlas_image: Image.Image | Path | str) -> TaskResult:
    img = _to_rgba(atlas_image)
    w, h, pixels = _pixel_grid(img)
    errors: list[str] = []

    size_ok = (w, h) == (144, 18) and _is_binary_alpha(pixels)
    nh_aligned = False
    pressed_aligned = False
    luma_ok = False
    zero_isolated = False
    metrics: dict[str, Any] = {'size': [w, h]}

    if (w, h) == (144, 18):
        normal = img.crop((0, 0, 48, 18))
        hover = img.crop((48, 0, 96, 18))
        pressed = img.crop((96, 0, 144, 18))
        n_w, n_h, n_px = _pixel_grid(normal)
        h_w, h_h, h_px = _pixel_grid(hover)
        p_w, p_h, p_px = _pixel_grid(pressed)

        n_mask = [p[3] > 0 for p in n_px]
        h_mask = [p[3] > 0 for p in h_px]
        inter = sum(a and b for a, b in zip(n_mask, h_mask))
        union = sum(a or b for a, b in zip(n_mask, h_mask))
        iou = inter / union if union else 0.0
        nh_aligned = union > 0 and iou == 1.0

        n_bbox = _opaque_bbox(n_w, n_h, n_px)
        p_bbox = _opaque_bbox(p_w, p_h, p_px)
        if n_bbox and p_bbox:
            dy = p_bbox[1] - n_bbox[1]
            pressed_aligned = (
                p_bbox[0] == n_bbox[0]
                and p_bbox[2] == n_bbox[2]
                and 0 <= dy <= 1
                and abs(p_bbox[3] - n_bbox[3]) <= 1
            )
            metrics['pressed_dy'] = dy

        def _mean_luma(cpx: list[tuple[int, int, int, int]]) -> float:
            vals = [_relative_luminance((p[0], p[1], p[2])) for p in cpx if p[3] > 0]
            return sum(vals) / len(vals) if vals else 0.0

        n_luma = _mean_luma(n_px)
        h_luma = _mean_luma(h_px)
        p_luma = _mean_luma(p_px)
        distinct_bytes = len({normal.tobytes(), hover.tobytes(), pressed.tobytes()})
        luma_ok = distinct_bytes == 3 and h_luma > n_luma
        metrics.update(
            normal_hover_iou=round(iou, 4),
            luma={'normal': round(n_luma, 4), 'hover': round(h_luma, 4),
                  'pressed': round(p_luma, 4)},
        )

        total_iso = (
            _connected_components_and_isolated(n_w, n_h, n_px)[1]
            + _connected_components_and_isolated(h_w, h_h, h_px)[1]
            + _connected_components_and_isolated(p_w, p_h, p_px)[1]
        )
        zero_isolated = total_iso == 0
        metrics['isolated_pixels'] = total_iso
    else:
        errors.append(f'expected 144x18 button atlas, got {w}x{h}')

    if not size_ok:
        errors.append('invalid size or non-binary alpha')
    if (w, h) == (144, 18) and not nh_aligned:
        errors.append('normal and hover silhouettes are not aligned (IoU < 1.0)')
    if (w, h) == (144, 18) and not pressed_aligned:
        errors.append('pressed state misaligned (>1px shift or width mismatch)')
    if (w, h) == (144, 18) and not luma_ok:
        errors.append('states are not distinct or hover is not brighter than normal')
    if (w, h) == (144, 18) and not zero_isolated:
        errors.append('isolated stray pixels detected in button states')

    checks = {
        'atlas_size_144x18': size_ok,
        'normal_hover_silhouette_aligned': nh_aligned,
        'pressed_alignment_within_1px': pressed_aligned,
        'distinct_state_luminance': luma_ok,
        'zero_isolated_pixels': zero_isolated,
    }
    weights = {
        'atlas_size_144x18': 15,
        'normal_hover_silhouette_aligned': 25,
        'pressed_alignment_within_1px': 20,
        'distinct_state_luminance': 25,
        'zero_isolated_pixels': 15,
    }
    score, passed = _score_checks(weights, checks)
    return TaskResult(
        task_id='WF-06',
        title=TASKS['WF-06'].title,
        passed=passed,
        score=score,
        max_score=100,
        checks=checks,
        metrics=metrics,
        errors=errors,
    )


# ---------------------------------------------------------------------------
# Reference Artifact Builders (Zero-API Deterministic Self-Test)
# ---------------------------------------------------------------------------


def build_reference_artifacts(work_dir: Path) -> dict[str, Any]:
    """Build deterministic reference fixtures for all 6 Weak-Floor-6 tasks."""
    work_dir.mkdir(parents=True, exist_ok=True)

    # WF-01: 16x16 chest grid + PowerShell-safe patch DSL inside (4, 4, 8, 8)
    wf01_rows = [
        '................',
        '................',
        '..OOOOOOOOOOOO..',
        '..OCCCCCCCCCCO..',
        '..OCBBBBBBBBCO..',
        '..OCBBBBBBBBCO..',
        '..OCBBBBBBBBCO..',
        '..OCBBBBBBBBCO..',
        '..OCBBBBBBBBCO..',
        '..OCBBBBBBBBCO..',
        '..OCBBBBBBBBCO..',
        '..OCBBBBBBBBCO..',
        '..OCCCCCCCCCCO..',
        '..OOOOOOOOOOOO..',
        '................',
        '................',
    ]
    wf01_base_spec = {
        'version': 1,
        'kind': 'grid',
        'rows': wf01_rows,
        'palette': {'.': None, 'O': '1C140F', 'C': '8C5A2B', 'B': 'C28E36'},
    }
    wf01_dsl = 'ADD G=#4CE8FF; SET 6,6 GGGG|GGGG|GGGG|GGGG'
    wf01_edited_spec = apply_patch_dsl_to_grid(wf01_base_spec, wf01_dsl)
    wf01_base_png = work_dir / 'wf01_base.png'
    wf01_edited_png = work_dir / 'wf01_edited.png'
    render_spec(wf01_base_spec).save(wf01_base_png)
    render_spec(wf01_edited_spec).save(wf01_edited_png)

    # WF-02: 48x48 high-connectivity emblem built via Canvas API
    cv2 = Canvas(48, 48)
    cv2.ellipse(6, 6, 36, 36, '3678B8', outline_color='141C2B', thickness=2)
    cv2.ellipse(12, 12, 24, 24, '62D8E8', outline_color='1F4E78', thickness=1)
    cv2.rect(20, 14, 8, 20, 'F7B955')
    cv2.rect(14, 20, 20, 8, 'F7B955')
    cv2.rect(22, 16, 4, 16, 'FFF4C2')
    wf02_png = work_dir / 'wf02_emblem_48.png'
    render_spec(cv2.to_spec()).save(wf02_png)

    # WF-03: 32x32 dark-bg contrast preserved sprite + baseline
    cv3_base = Canvas(32, 32)
    cv3_base.ellipse(4, 4, 24, 24, '22304A', outline_color='1A2234')
    wf03_base_png = work_dir / 'wf03_base.png'
    render_spec(cv3_base.to_spec()).save(wf03_base_png)

    cv3_ref = Canvas(32, 32)
    cv3_ref.ellipse(4, 4, 24, 24, '4FA8E8', outline_color='9AE6FF')
    cv3_ref.ellipse(8, 8, 16, 16, '7CE0F4')
    cv3_ref.rect(11, 10, 6, 4, 'FFFFFF')
    wf03_ref_png = work_dir / 'wf03_refined.png'
    render_spec(cv3_ref.to_spec()).save(wf03_ref_png)

    # WF-04: broken grid missing ".": null vs healed grid
    wf04_broken = {
        'version': 1,
        'kind': 'grid',
        'rows': ['.' * 16] * 4 + ['....XXXXXXXX....'] * 8 + ['.' * 16] * 4,
        'palette': {'X': '62D8E8'},
    }
    wf04_healed = {
        'version': 1,
        'kind': 'grid',
        'rows': ['.' * 16] * 4 + ['....XXXXXXXX....'] * 8 + ['.' * 16] * 4,
        'palette': {'.': None, 'X': '62D8E8'},
    }

    # WF-05: 64x16 four-direction arrows atlas (right, left, down, up)
    right_pts = [[3, 7], [9, 7], [9, 4], [13, 8], [9, 11], [9, 9], [3, 9]]
    arrow_polys = {
        'right': right_pts,
        'left': [[15 - x, y] for x, y in right_pts],
        'down': [[y, x] for x, y in right_pts],
        'up': [[y, 15 - x] for x, y in right_pts],
    }
    wf05_spec = {
        'version': 1,
        'kind': 'atlas',
        'columns': 4,
        'cells': [
            {
                'name': name,
                'spec': {
                    'version': 1,
                    'kind': 'draw',
                    'size': [16, 16],
                    'operations': [
                        {'op': 'polygon', 'points': pts, 'color': '36CFC9'}
                    ],
                },
            }
            for name, pts in arrow_polys.items()
        ],
    }
    wf05_png = work_dir / 'wf05_arrows.png'
    render_spec(wf05_spec).save(wf05_png)

    # WF-06: 144x18 3-state UI button atlas (normal, hover, pressed)
    def _button_cell(fill: str, tl: str, br: str, dy: int = 0) -> dict[str, Any]:
        h = 14 - dy
        return {
            'version': 1,
            'kind': 'draw',
            'size': [48, 18],
            'operations': [
                {'op': 'rect', 'x': 2, 'y': 2 + dy, 'w': 44, 'h': h, 'color': '141C2B'},
                {'op': 'rect', 'x': 3, 'y': 3 + dy, 'w': 42, 'h': h - 2, 'color': fill},
                {'op': 'bevel', 'x': 3, 'y': 3 + dy, 'w': 42, 'h': h - 2,
                 'tl': tl, 'br': br, 'thickness': 1},
            ],
        }

    wf06_spec = {
        'version': 1,
        'kind': 'atlas',
        'columns': 3,
        'cells': [
            {'name': 'normal', 'spec': _button_cell('3B6EA5', '6BA3DC', '24466B', 0)},
            {'name': 'hover', 'spec': _button_cell('528EC9', '8BC4F7', '305A86', 0)},
            {'name': 'pressed', 'spec': _button_cell('2B5482', '1D3B5C', '5C8EC4', 1)},
        ],
    }
    wf06_png = work_dir / 'wf06_buttons.png'
    render_spec(wf06_spec).save(wf06_png)

    return {
        'WF-01': {
            'base_image': wf01_base_png,
            'edited_image': wf01_edited_png,
            'allow_region': (4, 4, 8, 8),
            'patch_dsl': wf01_dsl,
        },
        'WF-02': {'image': wf02_png},
        'WF-03': {
            'refined_image': wf03_ref_png,
            'baseline_image': wf03_base_png,
            'background_hex': '#172033',
        },
        'WF-04': {
            'broken_spec': wf04_broken,
            'healed_spec': wf04_healed,
            'expected_size': (16, 16),
        },
        'WF-05': {'atlas_image': wf05_png},
        'WF-06': {'atlas_image': wf06_png},
    }


def run_self_test(selected_tasks: list[str] | None = None) -> dict[str, Any]:
    """Run all (or selected) Weak-Floor-6 evaluators on reference artifacts."""
    task_ids = selected_tasks or list(TASKS.keys())
    with tempfile.TemporaryDirectory(prefix='wf6_self_test_') as tmp:
        fixtures = build_reference_artifacts(Path(tmp))
        results: list[TaskResult] = []
        for tid in task_ids:
            if tid == 'WF-01':
                results.append(evaluate_wf01(**fixtures['WF-01']))
            elif tid == 'WF-02':
                results.append(evaluate_wf02(**fixtures['WF-02']))
            elif tid == 'WF-03':
                results.append(evaluate_wf03(**fixtures['WF-03']))
            elif tid == 'WF-04':
                results.append(evaluate_wf04(**fixtures['WF-04']))
            elif tid == 'WF-05':
                results.append(evaluate_wf05(**fixtures['WF-05']))
            elif tid == 'WF-06':
                results.append(evaluate_wf06(**fixtures['WF-06']))
            else:
                raise ValueError(f'Unknown task id: {tid}')

    total_score = sum(r.score for r in results)
    max_total = sum(r.max_score for r in results)
    all_passed = all(r.passed for r in results)
    return {
        'suite': 'weak-floor-6',
        'passed': all_passed,
        'passed_count': sum(1 for r in results if r.passed),
        'total_tasks': len(results),
        'total_score': total_score,
        'max_total_score': max_total,
        'results': [r.to_dict() for r in results],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description='Weak-Floor-6 deterministic benchmark evaluator.'
    )
    parser.add_argument(
        '--self-test',
        action='store_true',
        help='Run zero-API deterministic self-test across all 6 reference tasks.',
    )
    parser.add_argument(
        '--list',
        action='store_true',
        help='List all Weak-Floor-6 task specifications.',
    )
    parser.add_argument(
        '--task',
        action='append',
        choices=list(TASKS.keys()),
        help='Filter to specific task IDs (repeatable).',
    )
    parser.add_argument(
        '--json',
        action='store_true',
        help='Emit machine-readable JSON output.',
    )
    args = parser.parse_args(argv)

    if args.list:
        payload = [asdict(spec) for spec in TASKS.values()]
        if args.json:
            print(json.dumps(payload, indent=2))
        else:
            for spec in TASKS.values():
                print(f'{spec.task_id}: {spec.title} [{spec.category}]')
        return 0

    if not args.self_test:
        parser.error('pass --self-test or --list')

    summary = run_self_test(args.task)
    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        for item in summary['results']:
            status = 'PASS' if item['passed'] else 'FAIL'
            print(
                f"{item['task_id']} [{status}] "
                f"{item['score']:>3}/{item['max_score']}  {item['title']}"
            )
        print(
            f"Summary: {summary['passed_count']}/{summary['total_tasks']} passed "
            f"({summary['total_score']}/{summary['max_total_score']})"
        )
    return 0 if summary['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
