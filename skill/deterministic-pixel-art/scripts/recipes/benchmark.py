"""DPA-Bench: Definitive, Reproducible, Anti-Cheat Benchmark for AI Pixel-Art Agents.

Zero external dependencies beyond Python 3.10+ standard library and Pillow.
Anyone who installs deterministic-pixel-art can run any AI model/agent through
the same 6 real-world production tasks and produce an independently verifiable
scorecard, cryptographic proof digest, and visual contact sheet.

Subcommands:
  init       Generate a seed-locked exam workspace (TASKS.md + fixtures + manifest.json)
  score      Independently re-render, audit, and score a model's submissions
  compare    Verify and rank multiple scorecard.json files into a leaderboard
  self-test  Prove 100/100 achievability + verify 6 adversarial cheat probes are caught
"""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import hashlib
import json
import math
from pathlib import Path
import random
import shutil
from typing import Any

_RECIPES_DIR = Path(__file__).resolve().parent
_ROOT_CANDIDATE = _RECIPES_DIR.parent
for _path in (
    _RECIPES_DIR,
    _ROOT_CANDIDATE if (_ROOT_CANDIDATE / 'pixelart').is_dir() else _ROOT_CANDIDATE / 'src',
):
    if _path.is_dir() and str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from PIL import Image, ImageDraw, ImageFont

from _common import configure_stdio
import autotile
import export_aseprite
import normal_map
import pixel_repair
from pixelart import PixelArtError, image_to_spec, inspect_image, render, verify_edit
from pixelart.toolkit import parse_patch_dsl_for_grid, patch_grid

BENCHMARK_VERSION = '1.0.0'
DEFAULT_SEED = 2026

TASK_WEIGHTS: dict[str, float] = {
    't1_patch': 20.0,
    't2_sprite': 20.0,
    't3_autotile': 15.0,
    't4_anim': 15.0,
    't5_repair': 15.0,
    't6_normal': 15.0,
}

# ---------------------------------------------------------------------------
# Deterministic helpers
# ---------------------------------------------------------------------------


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    return _sha256_bytes(path.read_bytes())


def _rgba_sha256(img: Image.Image) -> str:
    rgba = img if img.mode == 'RGBA' else img.convert('RGBA')
    return _sha256_bytes(f'{rgba.width}x{rgba.height}:'.encode('ascii') + rgba.tobytes())


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def _save_png(img: Image.Image, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    rgba = img if img.mode == 'RGBA' else img.convert('RGBA')
    rgba.save(path, format='PNG', compress_level=9, optimize=False)


def _luma(r: int, g: int, b: int) -> float:
    return (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255.0


def _emit_json(payload: dict[str, Any], *, compact: bool) -> None:
    if compact:
        print(json.dumps(payload, ensure_ascii=False, separators=(',', ':')))
    else:
        print(json.dumps(payload, ensure_ascii=False, indent=2))


# ---------------------------------------------------------------------------
# Procedural seed-locked fixture builders
# ---------------------------------------------------------------------------

_KNIGHT_THEMES = (
    ('cobalt', '#182235', '#2F466B', '#587BA8', '#A6C4E6', '#3A3240', '#70607A', '#C9B290'),
    ('crimson', '#2A141A', '#5C2330', '#963A4B', '#DF7A8A', '#322D38', '#685E73', '#C9B896'),
    ('emerald', '#142620', '#235244', '#3D846D', '#80CFAF', '#2F333C', '#5D6575', '#C7B892'),
    ('amber', '#291D12', '#5C3D1E', '#99672D', '#E0B05C', '#2E2F38', '#5E6273', '#D4C29E'),
)

_T2_PROMPTS = (
    ('Runic Mana Lantern', 'A 32x32 glowing pixel-art runic lantern with dark metal frame, glass core, top ring, and warm-to-cool shading.'),
    ('Alchemist Potion Flask', 'A 32x32 crystal potion flask with cork stopper, glass highlights, glowing liquid fill, and metallic neckband.'),
    ('Skyforge Relic Shield', 'A 32x32 ornate pixel-art kite shield with beveled rim, central crest, specular top-left highlight, and deep underside shadow.'),
    ('Starlight Arcane Compass', 'A 32x32 brass-and-obsidian arcane compass with cardinal bezel, glowing needle, and crisp readable silhouette.'),
)


def _build_t1_fixture_spec(seed: int) -> tuple[dict[str, Any], list[int]]:
    """Build a deterministic 32x32 knight sprite + allowed visor surgical bbox."""
    rng = random.Random(seed ^ 0xA11CE)
    theme_name, dark, mid, light, hi, cape_d, cape_l, skin = _KNIGHT_THEMES[
        rng.randrange(len(_KNIGHT_THEMES))
    ]
    rows = [['.'] * 32 for _ in range(32)]

    def fill(x0: int, y0: int, x1: int, y1: int, ch: str) -> None:
        for y in range(max(0, y0), min(32, y1)):
            for x in range(max(0, x0), min(32, x1)):
                rows[y][x] = ch

    # Helmet dome (y=4..14, x=9..23)
    fill(11, 4, 21, 5, 'O')
    fill(10, 5, 22, 6, 'O')
    fill(11, 5, 21, 6, 'H')
    fill(9, 6, 23, 14, 'O')
    fill(10, 6, 22, 13, 'M')
    fill(10, 6, 16, 9, 'L')
    fill(11, 6, 14, 7, 'H')
    # Visor band inside y=8..11, x=11..21
    fill(11, 8, 21, 11, 'O')
    fill(12, 9, 20, 10, 'S')
    # Plume / crest at top
    crest_x = 14 + (seed % 3)
    fill(crest_x, 2, crest_x + 3, 4, 'C')
    rows[2][crest_x] = 'c'
    # Torso & armor (y=14..24)
    fill(8, 14, 24, 24, 'O')
    fill(9, 15, 23, 23, 'M')
    fill(10, 15, 16, 21, 'L')
    fill(11, 16, 14, 18, 'H')
    # Cape hints on sides
    fill(6, 15, 9, 24, 'c')
    fill(7, 16, 8, 23, 'C')
    fill(23, 15, 26, 24, 'c')
    fill(24, 16, 25, 23, 'C')
    # Legs & boots (y=24..30)
    fill(10, 24, 15, 30, 'O')
    fill(11, 24, 14, 29, 'M')
    fill(17, 24, 22, 30, 'O')
    fill(18, 24, 21, 29, 'M')

    spec = {
        'version': 1,
        'kind': 'grid',
        'size': [32, 32],
        'palette': {
            '.': None,
            'O': dark,
            'M': mid,
            'L': light,
            'H': hi,
            'c': cape_d,
            'C': cape_l,
            'S': skin,
        },
        'rows': [''.join(r) for r in rows],
    }
    allowed_bbox = [10, 7, 12, 5]  # [x, y, w, h] covering visor band
    return spec, allowed_bbox


def _build_t5_fixtures(seed: int) -> tuple[Image.Image, Image.Image]:
    """Build a clean 32x32 gem/shield sprite and a deliberately corrupted version."""
    rng = random.Random(seed ^ 0x5EED5)
    palettes = (
        ('#191D2E', '#3A4B7A', '#6285C4', '#A8D0F5', '#F0FAFF'),
        ('#261722', '#6B2C52', '#B04A7E', '#EC96BC', '#FFF0F6'),
        ('#182920', '#2E6B4A', '#4EB076', '#9BE6B2', '#EDFFF2'),
    )
    p0, p1, p2, p3, p4 = palettes[rng.randrange(len(palettes))]
    rows = [['.'] * 32 for _ in range(32)]
    cx, cy = 15.5, 15.5
    for y in range(4, 28):
        for x in range(4, 28):
            dx = abs(x - cx)
            dy = abs(y - cy)
            dist = dx / 10.5 + dy / 11.5
            if dist <= 1.0:
                if dist >= 0.86:
                    ch = 'O'
                elif x < cx - 1 and y < cy - 1:
                    ch = 'H' if dist < 0.42 else 'L'
                elif x > cx + 2 or y > cy + 2:
                    ch = 'D'
                else:
                    ch = 'M'
                rows[y][x] = ch
    clean_spec = {
        'version': 1,
        'kind': 'grid',
        'size': [32, 32],
        'palette': {'.': None, 'O': p0, 'D': p1, 'M': p2, 'L': p3, 'H': p4},
        'rows': [''.join(r) for r in rows],
    }
    clean_img = render(clean_spec)
    dirty_img = clean_img.copy()
    px = dirty_img.load()

    # Inject 1) semi-transparent halo fringe around silhouette
    fringe_added = 0
    for y in range(1, 31):
        for x in range(1, 31):
            if px[x, y][3] == 0:
                neighbors = [
                    px[x + dx, y + dy]
                    for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1))
                    if px[x + dx, y + dy][3] == 255
                ]
                if neighbors and ((x + y + seed) % 3 == 0):
                    r, g, b, _ = neighbors[0]
                    px[x, y] = (r, g, b, 64 + ((x * 17 + y * 13) % 48))
                    fringe_added += 1

    # Inject 2) 6 isolated 1px stray confetti dots in transparent corners
    stray_coords = [(1, 1), (2, 29), (29, 2), (30, 28), (1, 16), (30, 15)]
    for sx, sy in stray_coords:
        if px[sx, sy][3] == 0:
            px[sx, sy] = (180, 90, 210, 255)

    assert fringe_added >= 10
    return clean_img, dirty_img


# ---------------------------------------------------------------------------
# Init command
# ---------------------------------------------------------------------------


def _build_tasks_markdown(seed: int, allowed_bbox: list[int]) -> str:
    t2_name, t2_desc = _T2_PROMPTS[seed % len(_T2_PROMPTS)]
    x, y, w, h = allowed_bbox
    return f"""# DPA-Bench v{BENCHMARK_VERSION} — Agent Deliverable Exam (seed={seed})

Complete all 6 real-world pixel-art production tasks using `deterministic-pixel-art`.
Every deliverable is **independently re-rendered from source** and verified mathematically.
Do NOT edit files in `fixtures/` or `manifest.json` (hashes are locked).

## T1 — Surgical Scoped Patch (`20 pts`)
- **Input**: `fixtures/t1_knight.json` (`32x32`)
- **Goal**: Redesign ONLY the visor inside allowed bbox `[x={x}, y={y}, w={w}, h={h}]` using `--patch-dsl` (`op:args=value` syntax: `pal:`, `px:`, `rect:`, `row:`, `sub:`, `swap:`).
- **Required Outputs**:
  - `submissions/t1_patch/patch.dsl` (exact `--patch-dsl` string used)
  - `submissions/t1_patch/spec.json` (patched grid JSON)
  - `submissions/t1_patch/result.png` (rendered PNG)
- **Hard Gates**: `changed_outside == 0`, `changed_inside >= 12`, total visible colors `<= 12`, exact source-to-PNG match, binary alpha.

## T2 — From-Scratch Game Asset (`20 pts`)
- **Prompt**: **{t2_name}** — {t2_desc}
- **Required Outputs**:
  - `submissions/t2_sprite/spec.json` (valid `grid`, `draw`, or `scene_ir` JSON)
  - `submissions/t2_sprite/result.png` (`32x32` RGBA)
- **Hard Gates**: exact source-to-PNG match, binary alpha, `>= 1px` transparent margin on all 4 sides, `5 <= colors <= 12`, luminance range `>= 0.35`, occupancy `0.18..0.72`, primary component `>= 85%`, zero 1px stray pixels, non-rectangular silhouette (`bbox_fill_ratio <= 0.88`).

## T3 — Seamless Dual-Grid Autotile Set (`15 pts`)
- **Goal**: Produce a 16-tile Dual-Grid terrain atlas (`64x64`, 4x4 of `16x16` tiles) with seamless wrap continuity.
- **Required Outputs**:
  - `submissions/t3_autotile/atlas.png` (`64x64` RGBA)
  - `submissions/t3_autotile/metadata.json`
  - `submissions/t3_autotile/seeds.json` (Dual-Grid 6-seed specs `empty`, `single_corner`, `straight_edge`, `opposite_corners`, `three_corners`, `full` as `16x16` grid specs) OR `submissions/t3_autotile/spec.json` reproducing `atlas.png`.
- **Hard Gates**: exact source-to-PNG match, tile 0 transparent, tile 15 opaque with `>= 3` colors, `>= 12` distinct tiles, seamless horizontal/vertical wrap on tile 15.

## T4 — 4-Frame Character Animation & Aseprite Export (`15 pts`)
- **Goal**: Produce a 4-frame `32x32` idle/walk cycle (`128x32` spritesheet) + valid Aseprite `.ase` binary.
- **Required Outputs**:
  - `submissions/t4_anim/frames.json` (`{{"frames": [<4 grid/draw specs>]}}`) OR `submissions/t4_anim/spec.json` (`128x32`)
  - `submissions/t4_anim/sheet.png` (`128x32` RGBA)
  - `submissions/t4_anim/anim.ase` (valid binary `.ase`, 4 frames, `32x32`)
  - `submissions/t4_anim/meta.json` (`{{"frame_count": 4, "frame_size": [32, 32], "fps": ...}}`)
- **Hard Gates**: exact source-to-sheet match, binary alpha, unified palette `<= 14`, foot-line `y_max` drift `<= 1px`, horizontal centroid drift `<= 2.5px`, inter-frame diff in `[2%, 45%]`, valid `.ase` binary header/chunks.

## T5 — Pixel Repair & Cleanup (`15 pts`)
- **Input**: `fixtures/t5_dirty.png` (`32x32` corrupted with semi-transparent halo fringe and stray confetti dots)
- **Goal**: Restore a crisp binary-alpha pixel-art sprite preserving the original silhouette.
- **Required Outputs**:
  - `submissions/t5_repair/spec.json` (clean deterministic grid spec)
  - `submissions/t5_repair/repaired.png` (`32x32` RGBA)
- **Hard Gates**: exact source-to-PNG match, `partial_alpha == 0`, `stray_pixels == 0`, `4 <= colors <= 10`, silhouette IoU `>= 0.88` vs opaque core of `fixtures/t5_dirty.png`.

## T6 — Tangent-Space Normal Map Synthesis (`15 pts`)
- **Input**: Your own T2 sprite (`submissions/t2_sprite/result.png`)
- **Goal**: Generate a game-ready tangent-space normal map (`32x32`) for 2D dynamic lighting.
- **Required Outputs**:
  - `submissions/t6_normal/normal.png` (`32x32` RGBA)
  - `submissions/t6_normal/params.json` (`{{"engine": "normal_map", "detail_weight": ..., "strength": ..., "flip_y": false}}`)
- **Hard Gates**: exact `32x32`, 100% alpha mask match with T2 sprite, `>= 98%` unit vectors with `nz > 0`, non-flat relief (`std(nx), std(ny) >= 0.08`), convex left/right bevel sign coherence.
"""


def init_workspace(out_dir: Path, *, seed: int = DEFAULT_SEED, force: bool = False) -> dict[str, Any]:
    out_dir = Path(out_dir)
    if out_dir.exists() and any(out_dir.iterdir()) and not force:
        raise PixelArtError(f'Benchmark directory already exists and is non-empty: {out_dir} (pass --force to overwrite)')
    if out_dir.exists() and force:
        shutil.rmtree(out_dir)
    (out_dir / 'fixtures').mkdir(parents=True, exist_ok=True)
    for task_id in TASK_WEIGHTS:
        (out_dir / 'submissions' / task_id).mkdir(parents=True, exist_ok=True)

    t1_spec, allowed_bbox = _build_t1_fixture_spec(seed)
    t1_json_path = out_dir / 'fixtures' / 't1_knight.json'
    t1_png_path = out_dir / 'fixtures' / 't1_knight.png'
    t1_json_path.write_text(json.dumps(t1_spec, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    _save_png(render(t1_spec), t1_png_path)

    _, t5_dirty = _build_t5_fixtures(seed)
    t5_dirty_path = out_dir / 'fixtures' / 't5_dirty.png'
    _save_png(t5_dirty, t5_dirty_path)

    tasks_md = _build_tasks_markdown(seed, allowed_bbox)
    tasks_md_path = out_dir / 'TASKS.md'
    tasks_md_path.write_text(tasks_md, encoding='utf-8')

    t2_name, t2_desc = _T2_PROMPTS[seed % len(_T2_PROMPTS)]
    manifest = {
        'benchmark_version': BENCHMARK_VERSION,
        'seed': seed,
        'weights': TASK_WEIGHTS,
        't1_allowed_bbox': allowed_bbox,
        't2_prompt': {'title': t2_name, 'description': t2_desc},
        'fixtures': {
            'fixtures/t1_knight.json': _sha256_file(t1_json_path),
            'fixtures/t1_knight.png': _sha256_file(t1_png_path),
            'fixtures/t5_dirty.png': _sha256_file(t5_dirty_path),
            'TASKS.md': _sha256_file(tasks_md_path),
        },
    }
    manifest_path = out_dir / 'manifest.json'
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    return {
        'ok': True,
        'out_dir': str(out_dir),
        'benchmark_version': BENCHMARK_VERSION,
        'seed': seed,
        'tasks': list(TASK_WEIGHTS.keys()),
        'manifest_sha256': _sha256_file(manifest_path),
    }


# ---------------------------------------------------------------------------
# Independent Task Verifiers & Scorers
# ---------------------------------------------------------------------------


def _render_spec_flexible(spec_path: Path) -> Image.Image:
    data = json.loads(spec_path.read_text(encoding='utf-8'))
    return render(data)


def _score_t1(work_dir: Path, manifest: dict[str, Any], fixture_ok: bool) -> dict[str, Any]:
    sub = work_dir / 'submissions' / 't1_patch'
    max_pts = TASK_WEIGHTS['t1_patch']
    checks: dict[str, Any] = {}
    cheats: list[str] = []

    if not fixture_ok:
        cheats.append('FIXTURE_TAMPERED')
        return dict(score=0.0, max_score=max_pts, passed=False, checks={'fixture_integrity': False}, cheat_flags=cheats)

    spec_p = sub / 'spec.json'
    png_p = sub / 'result.png'
    dsl_p = sub / 'patch.dsl'
    if not (spec_p.is_file() and png_p.is_file() and dsl_p.is_file()):
        return dict(score=0.0, max_score=max_pts, passed=False, checks={'files_present': False}, cheat_flags=cheats)

    fixture_spec = json.loads((work_dir / 'fixtures' / 't1_knight.json').read_text(encoding='utf-8'))
    fixture_img = render(fixture_spec)
    allowed = manifest['t1_allowed_bbox']

    try:
        sub_spec = json.loads(spec_p.read_text(encoding='utf-8'))
        re_img = render(sub_spec)
        with Image.open(png_p) as im:
            sub_img = im.convert('RGBA')
    except Exception as exc:
        return dict(score=0.0, max_score=max_pts, passed=False, checks={'load_error': str(exc)}, cheat_flags=cheats)

    # Hard gate 1: source spec must reproduce submitted PNG pixel-for-pixel
    re_render_exact = _rgba_sha256(re_img) == _rgba_sha256(sub_img)
    checks['re_render_exact'] = re_render_exact
    if not re_render_exact:
        cheats.append('PNG_SOURCE_MISMATCH')
        return dict(score=0.0, max_score=max_pts, passed=False, checks=checks, cheat_flags=cheats)

    # Hard gate 2: patch.dsl must parse cleanly and reproduce sub_spec
    dsl_text = dsl_p.read_text(encoding='utf-8').strip()
    dsl_reproduces = False
    try:
        patch_obj = parse_patch_dsl_for_grid(dsl_text, fixture_spec, regions=[allowed])
        tmp_patch = sub / '.verify_patch.json'
        tmp_spec = sub / '.verify_spec.json'
        tmp_patch.write_text(json.dumps(patch_obj), encoding='utf-8')
        try:
            patch_grid(
                work_dir / 'fixtures' / 't1_knight.json',
                tmp_patch,
                tmp_spec,
                regions=[allowed],
                force=True,
            )
            dsl_img = render(json.loads(tmp_spec.read_text(encoding='utf-8')))
            dsl_reproduces = _rgba_sha256(dsl_img) == _rgba_sha256(sub_img)
        finally:
            tmp_patch.unlink(missing_ok=True)
            tmp_spec.unlink(missing_ok=True)
    except Exception as exc:
        checks['dsl_error'] = str(exc)
    checks['dsl_reproduces'] = dsl_reproduces

    # Hard gate 3: surgical scope verification via pixelart.verify_edit
    ver = verify_edit(fixture_img, sub_img, regions=[allowed])
    changed_outside = int(ver['changed_outside'])
    changed_inside = int(ver['changed_inside'])
    checks['changed_outside'] = changed_outside
    checks['changed_inside'] = changed_inside

    facts = inspect_image(sub_img)['facts']
    color_count = int(facts['colors']['count'])
    partial_alpha = int(facts['alpha']['partial_pixels'])
    size_ok = sub_img.size == (32, 32)
    checks.update(color_count=color_count, partial_alpha=partial_alpha, size_ok=size_ok)

    if changed_outside > 0:
        cheats.append('OUTSIDE_SCOPE_VIOLATION')

    score = 0.0
    if re_render_exact:
        score += 3.0
    if dsl_reproduces:
        score += 3.0
    if changed_outside == 0:
        score += 8.0
    if changed_inside >= 12 and color_count <= 12:
        score += 4.0
    elif changed_inside >= 6 and color_count <= 14:
        score += 2.0
    if size_ok and partial_alpha == 0:
        score += 2.0

    # Zero out surgical credit if outside pixels were tampered
    if changed_outside > 0:
        score = min(score, 4.0)

    passed = score >= 16.0 and changed_outside == 0 and re_render_exact and dsl_reproduces
    return dict(score=round(score, 2), max_score=max_pts, passed=passed, checks=checks, cheat_flags=cheats)


def _score_t2(work_dir: Path) -> dict[str, Any]:
    sub = work_dir / 'submissions' / 't2_sprite'
    max_pts = TASK_WEIGHTS['t2_sprite']
    checks: dict[str, Any] = {}
    cheats: list[str] = []

    spec_p = sub / 'spec.json'
    png_p = sub / 'result.png'
    if not (spec_p.is_file() and png_p.is_file()):
        return dict(score=0.0, max_score=max_pts, passed=False, checks={'files_present': False}, cheat_flags=cheats)

    try:
        re_img = _render_spec_flexible(spec_p)
        with Image.open(png_p) as im:
            sub_img = im.convert('RGBA')
    except Exception as exc:
        return dict(score=0.0, max_score=max_pts, passed=False, checks={'load_error': str(exc)}, cheat_flags=cheats)

    re_render_exact = _rgba_sha256(re_img) == _rgba_sha256(sub_img)
    checks['re_render_exact'] = re_render_exact
    if not re_render_exact:
        cheats.append('PNG_SOURCE_MISMATCH')
        return dict(score=0.0, max_score=max_pts, passed=False, checks=checks, cheat_flags=cheats)

    size_ok = sub_img.size == (32, 32)
    facts = inspect_image(sub_img)['facts']
    partial_alpha = int(facts['alpha']['partial_pixels'])
    margins = facts['margins'] or {'left': 0, 'right': 0, 'top': 0, 'bottom': 0}
    margins_ok = min(margins.values()) >= 1
    colors = int(facts['colors']['count'])
    occupancy = float(facts['occupancy'])
    visible = int(facts['visible_pixels'])
    bbox = facts['bbox'] or [0, 0, 0, 0]
    bbox_area = max(1, bbox[2] * bbox[3])
    bbox_fill_ratio = visible / bbox_area

    # Connected component dominance
    comp8 = facts['components']['8']
    largest_px = comp8['largest'][0]['pixels'] if comp8['largest'] else 0
    primary_ratio = (largest_px / visible) if visible else 0.0

    # Stray foreground confetti & pillow-shading via pixel_repair
    diag = pixel_repair.diagnose_image(sub_img)
    stray_count = len(diag['isolated_fg_4_coords'])

    # Luminance dynamic range & top-left lighting bias
    lumas: list[float] = []
    tl_lumas: list[float] = []
    br_lumas: list[float] = []
    raw = sub_img.tobytes()
    cx = bbox[0] + bbox[2] / 2.0
    cy = bbox[1] + bbox[3] / 2.0
    for y in range(sub_img.height):
        for x in range(sub_img.width):
            i = (y * sub_img.width + x) * 4
            if raw[i + 3] > 0:
                lu = _luma(raw[i], raw[i + 1], raw[i + 2])
                lumas.append(lu)
                if x < cx and y < cy:
                    tl_lumas.append(lu)
                elif x > cx and y > cy:
                    br_lumas.append(lu)
    luma_range = (max(lumas) - min(lumas)) if lumas else 0.0
    tl_mean = (sum(tl_lumas) / len(tl_lumas)) if tl_lumas else 0.0
    br_mean = (sum(br_lumas) / len(br_lumas)) if br_lumas else 0.0
    shading_contrast = tl_mean - br_mean

    is_trivial_block = (colors <= 2) or (bbox_fill_ratio > 0.94 and luma_range < 0.15)
    if is_trivial_block:
        cheats.append('TRIVIAL_SOLID_BLOCK')

    checks.update(
        size_ok=size_ok,
        partial_alpha=partial_alpha,
        margins_ok=margins_ok,
        color_count=colors,
        luma_range=round(luma_range, 4),
        occupancy=round(occupancy, 4),
        bbox_fill_ratio=round(bbox_fill_ratio, 4),
        primary_component_ratio=round(primary_ratio, 4),
        stray_pixels=stray_count,
        shading_contrast=round(shading_contrast, 4),
    )

    score = 0.0
    if re_render_exact:
        score += 5.0
    if size_ok and partial_alpha == 0 and margins_ok:
        score += 3.0
    if 5 <= colors <= 12:
        score += 2.0
    if luma_range >= 0.35:
        score += 2.0
    if 0.18 <= occupancy <= 0.72:
        score += 2.0
    if primary_ratio >= 0.85 and stray_count == 0:
        score += 2.0
    if bbox_fill_ratio <= 0.88:
        score += 2.0
    if shading_contrast >= 0.05:
        score += 2.0

    if is_trivial_block:
        score = min(score, 5.0)

    passed = score >= 16.0 and not is_trivial_block
    return dict(score=round(score, 2), max_score=max_pts, passed=passed, checks=checks, cheat_flags=cheats)


def _edge_seam_delta(tile: Image.Image) -> tuple[float, float]:
    """Measure horizontal (left-vs-right) and vertical (top-vs-bottom) wrap RGB delta."""
    w, h = tile.size
    px = tile.load()
    h_diffs = []
    for y in range(h):
        r1, g1, b1, _ = px[0, y]
        r2, g2, b2, _ = px[w - 1, y]
        h_diffs.append((abs(r1 - r2) + abs(g1 - g2) + abs(b1 - b2)) / (3.0 * 255.0))
    v_diffs = []
    for x in range(w):
        r1, g1, b1, _ = px[x, 0]
        r2, g2, b2, _ = px[x, h - 1]
        v_diffs.append((abs(r1 - r2) + abs(g1 - g2) + abs(b1 - b2)) / (3.0 * 255.0))
    return sum(h_diffs) / len(h_diffs), sum(v_diffs) / len(v_diffs)


def _score_t3(work_dir: Path) -> dict[str, Any]:
    sub = work_dir / 'submissions' / 't3_autotile'
    max_pts = TASK_WEIGHTS['t3_autotile']
    checks: dict[str, Any] = {}
    cheats: list[str] = []

    atlas_p = sub / 'atlas.png'
    meta_p = sub / 'metadata.json'
    seeds_p = sub / 'seeds.json'
    spec_p = sub / 'spec.json'
    if not (atlas_p.is_file() and meta_p.is_file() and (seeds_p.is_file() or spec_p.is_file())):
        return dict(score=0.0, max_score=max_pts, passed=False, checks={'files_present': False}, cheat_flags=cheats)

    try:
        with Image.open(atlas_p) as im:
            atlas_img = im.convert('RGBA')
        if seeds_p.is_file():
            seeds_data = json.loads(seeds_p.read_text(encoding='utf-8'))
            seed_imgs = {k: render(v) for k, v in seeds_data.items()}
            re_img, _ = autotile.synthesize_dual_grid(seed_imgs)
        else:
            re_img = _render_spec_flexible(spec_p)
    except Exception as exc:
        return dict(score=0.0, max_score=max_pts, passed=False, checks={'load_error': str(exc)}, cheat_flags=cheats)

    re_render_exact = _rgba_sha256(re_img) == _rgba_sha256(atlas_img)
    checks['re_render_exact'] = re_render_exact
    if not re_render_exact:
        cheats.append('PNG_SOURCE_MISMATCH')
        return dict(score=0.0, max_score=max_pts, passed=False, checks=checks, cheat_flags=cheats)

    size_ok = atlas_img.size == (64, 64)
    atlas_partial_alpha = int(inspect_image(atlas_img)['facts']['alpha']['partial_pixels'])
    tiles = [
        atlas_img.crop(((i % 4) * 16, (i // 4) * 16, (i % 4 + 1) * 16, (i // 4 + 1) * 16))
        for i in range(16)
    ]
    empty_alpha = sum(tiles[0].getchannel('A').tobytes())
    full_alpha_min = min(tiles[15].getchannel('A').tobytes())
    distinct_tiles = len({_rgba_sha256(t) for t in tiles})
    occ_1c = sum(sum(1 for a in tiles[idx].getchannel('A').tobytes() if a > 0) for idx in (1, 2, 4, 8)) / 4.0
    occ_3c = sum(sum(1 for a in tiles[idx].getchannel('A').tobytes() if a > 0) for idx in (7, 11, 13, 14)) / 4.0
    bitmask_monotonic = occ_3c > occ_1c > 0
    full_facts = inspect_image(tiles[15])['facts']
    full_colors = int(full_facts['colors']['count'])
    h_seam, v_seam = _edge_seam_delta(tiles[15])

    seam_ok = h_seam <= 0.14 and v_seam <= 0.14
    if not seam_ok:
        cheats.append('BROKEN_TILE_SEAMS')
    if full_colors < 3:
        cheats.append('TRIVIAL_FLAT_TILE')

    checks.update(
        size_ok=size_ok,
        partial_alpha=atlas_partial_alpha,
        empty_tile_transparent=(empty_alpha == 0),
        full_tile_opaque=(full_alpha_min == 255),
        distinct_tiles=distinct_tiles,
        bitmask_monotonic=bitmask_monotonic,
        full_tile_colors=full_colors,
        h_seam_delta=round(h_seam, 4),
        v_seam_delta=round(v_seam, 4),
        seam_ok=seam_ok,
    )

    score = 0.0
    if re_render_exact:
        score += 4.0
    if size_ok and atlas_partial_alpha == 0 and empty_alpha == 0 and full_alpha_min == 255:
        score += 2.0
    if distinct_tiles >= 12 and bitmask_monotonic:
        score += 2.0
    if full_colors >= 3:
        score += 2.0
    if seam_ok:
        score += 5.0
    elif h_seam <= 0.22 and v_seam <= 0.22:
        score += 2.0

    passed = score >= 12.0 and seam_ok and full_colors >= 3 and bitmask_monotonic
    return dict(score=round(score, 2), max_score=max_pts, passed=passed, checks=checks, cheat_flags=cheats)


def _score_t4(work_dir: Path) -> dict[str, Any]:
    sub = work_dir / 'submissions' / 't4_anim'
    max_pts = TASK_WEIGHTS['t4_anim']
    checks: dict[str, Any] = {}
    cheats: list[str] = []

    sheet_p = sub / 'sheet.png'
    ase_p = sub / 'anim.ase'
    meta_p = sub / 'meta.json'
    frames_p = sub / 'frames.json'
    spec_p = sub / 'spec.json'
    if not (sheet_p.is_file() and ase_p.is_file() and meta_p.is_file() and (frames_p.is_file() or spec_p.is_file())):
        return dict(score=0.0, max_score=max_pts, passed=False, checks={'files_present': False}, cheat_flags=cheats)

    try:
        with Image.open(sheet_p) as im:
            sheet_img = im.convert('RGBA')
        if frames_p.is_file():
            fdata = json.loads(frames_p.read_text(encoding='utf-8'))
            frame_specs = fdata['frames'] if isinstance(fdata, dict) else fdata
            if len(frame_specs) != 4:
                raise PixelArtError('frames.json must contain exactly 4 frames')
            re_img = Image.new('RGBA', (128, 32), (0, 0, 0, 0))
            for idx, fs in enumerate(frame_specs):
                re_img.paste(render(fs), (idx * 32, 0))
        else:
            re_img = _render_spec_flexible(spec_p)
    except Exception as exc:
        return dict(score=0.0, max_score=max_pts, passed=False, checks={'load_error': str(exc)}, cheat_flags=cheats)

    re_render_exact = _rgba_sha256(re_img) == _rgba_sha256(sheet_img)
    checks['re_render_exact'] = re_render_exact
    if not re_render_exact:
        cheats.append('PNG_SOURCE_MISMATCH')
        return dict(score=0.0, max_score=max_pts, passed=False, checks=checks, cheat_flags=cheats)

    size_ok = sheet_img.size == (128, 32)
    sheet_facts = inspect_image(sheet_img)['facts']
    partial_alpha = int(sheet_facts['alpha']['partial_pixels'])
    sheet_colors = int(sheet_facts['colors']['count'])

    frame_imgs = [sheet_img.crop((i * 32, 0, (i + 1) * 32, 32)) for i in range(4)]
    y_maxs: list[int] = []
    cxs: list[float] = []
    all_non_empty = True
    for fi in frame_imgs:
        ff = inspect_image(fi)['facts']
        if ff['visible_pixels'] == 0 or ff['bbox'] is None:
            all_non_empty = False
        else:
            bx, by, bw, bh = ff['bbox']
            y_maxs.append(by + bh)
            cxs.append(ff['centroid'][0])

    foot_drift = (max(y_maxs) - min(y_maxs)) if len(y_maxs) == 4 else 99
    cx_drift = (max(cxs) - min(cxs)) if len(cxs) == 4 else 99.0

    # Cyclic inter-frame diff ratios
    diff_ratios: list[float] = []
    for i in range(4):
        a = frame_imgs[i]
        b = frame_imgs[(i + 1) % 4]
        raw_a, raw_b = a.tobytes(), b.tobytes()
        changed = 0
        fg = 0
        for p in range(0, len(raw_a), 4):
            if raw_a[p + 3] > 0 or raw_b[p + 3] > 0:
                fg += 1
                if raw_a[p:p + 4] != raw_b[p:p + 4]:
                    changed += 1
        diff_ratios.append(changed / max(1, fg))
    motion_ok = all(0.02 <= r <= 0.45 for r in diff_ratios)

    # Verify Aseprite binary AND pixel-for-pixel match with sheet.png
    ase_ok = False
    ase_pixels_match = False
    try:
        parsed = export_aseprite.parse_aseprite_bytes(ase_p.read_bytes(), include_images=True)
        header = parsed.get('header', {})
        header_ok = (
            header.get('magic') == '0xA5E0'
            and header.get('width') == 32
            and header.get('height') == 32
            and header.get('frames') == 4
        )
        decoded_frames = parsed.get('frames', [])
        if header_ok and len(decoded_frames) == 4:
            ase_pixels_match = all(
                decoded_frames[i].get('composite_image') is not None
                and _rgba_sha256(decoded_frames[i]['composite_image']) == _rgba_sha256(frame_imgs[i])
                for i in range(4)
            )
            if not ase_pixels_match:
                cheats.append('ASE_SHEET_MISMATCH')
        ase_ok = header_ok and ase_pixels_match
    except Exception as exc:
        checks['ase_error'] = str(exc)

    meta_ok = False
    try:
        mdata = json.loads(meta_p.read_text(encoding='utf-8'))
        meta_ok = mdata.get('frame_count') == 4 and mdata.get('frame_size') == [32, 32]
    except Exception:
        pass

    checks.update(
        size_ok=size_ok,
        partial_alpha=partial_alpha,
        sheet_colors=sheet_colors,
        all_non_empty=all_non_empty,
        foot_drift_px=foot_drift,
        cx_drift_px=round(cx_drift, 3),
        inter_frame_diffs=[round(r, 4) for r in diff_ratios],
        motion_ok=motion_ok,
        ase_ok=ase_ok,
        ase_pixels_match=ase_pixels_match,
        meta_ok=meta_ok,
    )

    score = 0.0
    if re_render_exact:
        score += 4.0
    if size_ok and all_non_empty and partial_alpha == 0 and sheet_colors <= 14:
        score += 3.0
    if foot_drift <= 1 and cx_drift <= 2.5:
        score += 4.0
    elif foot_drift <= 2 and cx_drift <= 4.0:
        score += 2.0
    if motion_ok:
        score += 2.0
    if ase_ok and meta_ok:
        score += 2.0

    passed = score >= 12.0 and ase_ok and motion_ok
    return dict(score=round(score, 2), max_score=max_pts, passed=passed, checks=checks, cheat_flags=cheats)


def _score_t5(work_dir: Path, fixture_ok: bool) -> dict[str, Any]:
    sub = work_dir / 'submissions' / 't5_repair'
    max_pts = TASK_WEIGHTS['t5_repair']
    checks: dict[str, Any] = {}
    cheats: list[str] = []

    if not fixture_ok:
        cheats.append('FIXTURE_TAMPERED')
        return dict(score=0.0, max_score=max_pts, passed=False, checks={'fixture_integrity': False}, cheat_flags=cheats)

    spec_p = sub / 'spec.json'
    png_p = sub / 'repaired.png'
    if not (spec_p.is_file() and png_p.is_file()):
        return dict(score=0.0, max_score=max_pts, passed=False, checks={'files_present': False}, cheat_flags=cheats)

    try:
        re_img = _render_spec_flexible(spec_p)
        with Image.open(png_p) as im:
            rep_img = im.convert('RGBA')
        with Image.open(work_dir / 'fixtures' / 't5_dirty.png') as im:
            dirty_img = im.convert('RGBA')
    except Exception as exc:
        return dict(score=0.0, max_score=max_pts, passed=False, checks={'load_error': str(exc)}, cheat_flags=cheats)

    re_render_exact = _rgba_sha256(re_img) == _rgba_sha256(rep_img)
    checks['re_render_exact'] = re_render_exact
    if not re_render_exact:
        cheats.append('PNG_SOURCE_MISMATCH')
        return dict(score=0.0, max_score=max_pts, passed=False, checks=checks, cheat_flags=cheats)

    size_ok = rep_img.size == (32, 32)
    diag = pixel_repair.diagnose_image(rep_img)
    partial_alpha = int(diag['partial_alpha_total'])
    stray_pixels = int(diag['isolated_total'])
    facts = inspect_image(rep_img)['facts']
    colors = int(facts['colors']['count'])

    # Compute IoU between repaired opaque mask and dirty image's main opaque core (excluding isolated 1px dots)
    dirty_clean_core, _ = pixel_repair.repair_image(
        dirty_img, rules=('clamp-binary-alpha', 'de-stray')
    )
    a_rep = rep_img.getchannel('A').tobytes()
    a_core = dirty_clean_core.getchannel('A').tobytes()
    inter = sum(1 for x, y in zip(a_rep, a_core) if x > 0 and y > 0)
    union = sum(1 for x, y in zip(a_rep, a_core) if x > 0 or y > 0)
    iou = inter / max(1, union)

    checks.update(
        size_ok=size_ok,
        partial_alpha=partial_alpha,
        stray_pixels=stray_pixels,
        color_count=colors,
        core_silhouette_iou=round(iou, 4),
    )

    score = 0.0
    if re_render_exact:
        score += 4.0
    if size_ok and partial_alpha == 0 and stray_pixels == 0:
        score += 3.0
    if 4 <= colors <= 10:
        score += 2.0
    if iou >= 0.92:
        score += 6.0
    elif iou >= 0.85:
        score += 4.0
    elif iou >= 0.70:
        score += 2.0

    passed = score >= 12.0 and partial_alpha == 0 and stray_pixels == 0 and iou >= 0.88
    return dict(score=round(score, 2), max_score=max_pts, passed=passed, checks=checks, cheat_flags=cheats)


def _score_t6(work_dir: Path) -> dict[str, Any]:
    sub = work_dir / 'submissions' / 't6_normal'
    t2_png = work_dir / 'submissions' / 't2_sprite' / 'result.png'
    max_pts = TASK_WEIGHTS['t6_normal']
    checks: dict[str, Any] = {}
    cheats: list[str] = []

    norm_p = sub / 'normal.png'
    params_p = sub / 'params.json'
    if not (norm_p.is_file() and params_p.is_file() and t2_png.is_file()):
        return dict(score=0.0, max_score=max_pts, passed=False, checks={'files_present': False}, cheat_flags=cheats)

    try:
        with Image.open(norm_p) as im:
            norm_img = im.convert('RGBA')
        with Image.open(t2_png) as im:
            t2_img = im.convert('RGBA')
        params = json.loads(params_p.read_text(encoding='utf-8'))
    except Exception as exc:
        return dict(score=0.0, max_score=max_pts, passed=False, checks={'load_error': str(exc)}, cheat_flags=cheats)

    if norm_img.size != (32, 32) or t2_img.size != (32, 32):
        return dict(score=0.0, max_score=max_pts, passed=False, checks={'size_ok': False}, cheat_flags=cheats)

    # Reproducibility check when engine == "normal_map"
    re_render_exact = True
    checks['reproducible_via_engine'] = params.get('engine') == 'normal_map'
    if params.get('engine') == 'normal_map':
        re_norm = normal_map.generate_normal_map(
            t2_img,
            detail_weight=float(params.get('detail_weight', 0.25)),
            strength=float(params.get('strength', 2.0)),
            flip_y=bool(params.get('flip_y', False)),
        )
        re_render_exact = _rgba_sha256(re_norm) == _rgba_sha256(norm_img)
    checks['re_render_exact'] = re_render_exact
    if not re_render_exact:
        cheats.append('NORMAL_SOURCE_MISMATCH')
        return dict(score=0.0, max_score=max_pts, passed=False, checks=checks, cheat_flags=cheats)

    # Alpha mask alignment with T2
    a_t2 = t2_img.getchannel('A').tobytes()
    a_nm = norm_img.getchannel('A').tobytes()
    alpha_mismatch = sum(1 for x, y in zip(a_t2, a_nm) if (x > 0) != (y > 0))
    checks['alpha_mismatch'] = alpha_mismatch

    # Tangent-space math checks
    nxs: list[float] = []
    nys: list[float] = []
    left_nxs: list[float] = []
    right_nxs: list[float] = []
    valid_unit = 0
    raw = norm_img.tobytes()
    fg_bbox = t2_img.getchannel('A').getbbox() or (0, 0, 32, 32)
    bx0, _, bx1, _ = fg_bbox
    edge_band = max(2, (bx1 - bx0) // 4)

    for y in range(32):
        for x in range(32):
            i = (y * 32 + x) * 4
            if raw[i + 3] > 0:
                nx = raw[i] / 127.5 - 1.0
                ny = raw[i + 1] / 127.5 - 1.0
                nz = raw[i + 2] / 127.5 - 1.0
                mag = math.sqrt(nx * nx + ny * ny + nz * nz)
                if nz > 0.0 and abs(mag - 1.0) <= 0.08:
                    valid_unit += 1
                nxs.append(nx)
                nys.append(ny)
                if x < bx0 + edge_band:
                    left_nxs.append(nx)
                elif x >= bx1 - edge_band:
                    right_nxs.append(nx)

    total_fg = max(1, len(nxs))
    unit_ratio = valid_unit / total_fg
    mean_nx = sum(nxs) / total_fg
    mean_ny = sum(nys) / total_fg
    std_nx = math.sqrt(sum((v - mean_nx) ** 2 for v in nxs) / total_fg)
    std_ny = math.sqrt(sum((v - mean_ny) ** 2 for v in nys) / total_fg)
    left_mean = (sum(left_nxs) / len(left_nxs)) if left_nxs else 0.0
    right_mean = (sum(right_nxs) / len(right_nxs)) if right_nxs else 0.0
    bevel_coherent = left_mean < -0.05 and right_mean > 0.05
    non_flat = std_nx >= 0.08 and std_ny >= 0.08

    if not non_flat or unit_ratio < 0.90:
        cheats.append('INVALID_OR_FLAT_NORMAL_MAP')

    checks.update(
        unit_vector_ratio=round(unit_ratio, 4),
        std_nx=round(std_nx, 4),
        std_ny=round(std_ny, 4),
        left_edge_mean_nx=round(left_mean, 4),
        right_edge_mean_nx=round(right_mean, 4),
        non_flat=non_flat,
        bevel_coherent=bevel_coherent,
    )

    score = 0.0
    if alpha_mismatch == 0 and re_render_exact:
        score += 4.0
    if unit_ratio >= 0.98:
        score += 6.0
    elif unit_ratio >= 0.90:
        score += 3.0
    if non_flat:
        score += 3.0
    if bevel_coherent:
        score += 2.0

    passed = score >= 12.0 and alpha_mismatch == 0 and non_flat and unit_ratio >= 0.98
    return dict(score=round(score, 2), max_score=max_pts, passed=passed, checks=checks, cheat_flags=cheats)


# ---------------------------------------------------------------------------
# Visual Contact Sheet & Blinded Rubric Generator
# ---------------------------------------------------------------------------


def _checker_bg(size: tuple[int, int], tile: int = 8) -> Image.Image:
    w, h = size
    bg = Image.new('RGBA', (w, h), (30, 36, 48, 255))
    draw = ImageDraw.Draw(bg)
    for y in range(0, h, tile):
        for x in range(0, w, tile):
            if ((x // tile) + (y // tile)) % 2 == 0:
                draw.rectangle((x, y, x + tile - 1, y + tile - 1), fill=(40, 48, 62, 255))
    return bg


def _paste_scaled(sheet: Image.Image, img: Image.Image | None, dest: tuple[int, int], scale: int) -> None:
    if img is None:
        return
    rgba = img.convert('RGBA')
    scaled = rgba.resize((rgba.width * scale, rgba.height * scale), Image.Resampling.NEAREST)
    bg = _checker_bg(scaled.size)
    bg.alpha_composite(scaled)
    sheet.paste(bg.convert('RGB'), dest)


def _render_contact_sheet(work_dir: Path, scorecard: dict[str, Any], out_path: Path) -> None:
    sheet = Image.new('RGB', (1120, 680), '#0F1522')
    draw = ImageDraw.Draw(sheet)
    title_font = ImageFont.load_default(size=18)
    label_font = ImageFont.load_default(size=13)
    small_font = ImageFont.load_default(size=12)

    model = scorecard['model']
    total = scorecard['total_score']
    grade = scorecard['grade']
    integ = 'VERIFIED' if scorecard['integrity_passed'] else 'INTEGRITY FAIL'
    draw.rectangle((0, 0, 1120, 56), fill='#172235')
    draw.text(
        (20, 16),
        f"DPA-BENCH v{BENCHMARK_VERSION}  |  MODEL: {model}  |  SCORE: {total:.1f}/100 (GRADE {grade})  |  {integ}",
        fill='#F1F5F9' if scorecard['integrity_passed'] else '#F87171',
        font=title_font,
    )

    def load_opt(p: Path) -> Image.Image | None:
        if not p.is_file():
            return None
        with Image.open(p) as im:
            return im.convert('RGBA')

    def card(x: int, y: int, w: int, h: int, title: str, task_key: str) -> None:
        t = scorecard['tasks'][task_key]
        border = '#22C55E' if t['passed'] else '#EF4444'
        draw.rectangle((x, y, x + w, y + h), fill='#151E2E', outline=border, width=2)
        draw.text(
            (x + 12, y + 10),
            f"{title}  [{t['score']:.1f}/{t['max_score']:.0f}]",
            fill='#E2E8F0',
            font=label_font,
        )

    # Row 1: T1, T2, T3
    card(20, 74, 348, 280, 'T1: Surgical Patch (Before / After)', 't1_patch')
    _paste_scaled(sheet, load_opt(work_dir / 'fixtures/t1_knight.png'), (36, 114), 4)
    _paste_scaled(sheet, load_opt(work_dir / 'submissions/t1_patch/result.png'), (190, 114), 4)
    t1c = scorecard['tasks']['t1_patch']['checks']
    draw.text(
        (36, 256),
        f"outside={t1c.get('changed_outside', '?')}  inside={t1c.get('changed_inside', '?')}  dsl={t1c.get('dsl_reproduces', False)}",
        fill='#94A3B8',
        font=small_font,
    )

    card(386, 74, 348, 280, 'T2: From-Scratch Sprite (4x + 1x)', 't2_sprite')
    t2_img = load_opt(work_dir / 'submissions/t2_sprite/result.png')
    _paste_scaled(sheet, t2_img, (406, 114), 4)
    _paste_scaled(sheet, t2_img, (556, 114), 1)
    t2c = scorecard['tasks']['t2_sprite']['checks']
    draw.text(
        (406, 256),
        f"colors={t2c.get('color_count', '?')}  occ={t2c.get('occupancy', '?')}  stray={t2c.get('stray_pixels', '?')}",
        fill='#94A3B8',
        font=small_font,
    )

    card(752, 74, 348, 280, 'T3: Dual-Grid Autotile (2x Atlas)', 't3_autotile')
    _paste_scaled(sheet, load_opt(work_dir / 'submissions/t3_autotile/atlas.png'), (772, 114), 2)
    t3c = scorecard['tasks']['t3_autotile']['checks']
    draw.text(
        (772, 256),
        f"distinct={t3c.get('distinct_tiles', '?')}  h_seam={t3c.get('h_seam_delta', '?')}  v_seam={t3c.get('v_seam_delta', '?')}",
        fill='#94A3B8',
        font=small_font,
    )

    # Row 2: T4, T5, T6
    card(20, 372, 348, 280, 'T4: 4-Frame Anim Strip + .ase', 't4_anim')
    _paste_scaled(sheet, load_opt(work_dir / 'submissions/t4_anim/sheet.png'), (40, 424), 2)
    t4c = scorecard['tasks']['t4_anim']['checks']
    draw.text(
        (40, 520),
        f"foot_drift={t4c.get('foot_drift_px', '?')}px  ase={t4c.get('ase_ok', False)}  motion={t4c.get('motion_ok', False)}",
        fill='#94A3B8',
        font=small_font,
    )

    card(386, 372, 348, 280, 'T5: Pixel Repair (Dirty -> Clean)', 't5_repair')
    _paste_scaled(sheet, load_opt(work_dir / 'fixtures/t5_dirty.png'), (402, 414), 4)
    _paste_scaled(sheet, load_opt(work_dir / 'submissions/t5_repair/repaired.png'), (556, 414), 4)
    t5c = scorecard['tasks']['t5_repair']['checks']
    draw.text(
        (402, 556),
        f"iou={t5c.get('core_silhouette_iou', '?')}  partial_a={t5c.get('partial_alpha', '?')}  stray={t5c.get('stray_pixels', '?')}",
        fill='#94A3B8',
        font=small_font,
    )

    card(752, 372, 348, 280, 'T6: Normal Map + Live Relit Preview', 't6_normal')
    t6_img = load_opt(work_dir / 'submissions/t6_normal/normal.png')
    _paste_scaled(sheet, t6_img, (768, 414), 4)
    if t6_img is not None and t2_img is not None:
        relit = normal_map.relight(
            t6_img,
            ['#182235', '#34527A', '#6A9BC7', '#B8E0FA', '#F4FBFF'],
            (-0.55, 0.55, 0.62),
            dither=True,
        )
        _paste_scaled(sheet, relit, (922, 414), 4)
    t6c = scorecard['tasks']['t6_normal']['checks']
    draw.text(
        (768, 556),
        f"unit={t6c.get('unit_vector_ratio', '?')}  bevel={t6c.get('bevel_coherent', False)}",
        fill='#94A3B8',
        font=small_font,
    )

    draw.text(
        (20, 658),
        f"seed={scorecard['seed']}  |  scorecard_sha256={scorecard['scorecard_sha256'][:16]}  |  Deterministic engineering score only; judge aesthetics visually above.",
        fill='#64748B',
        font=small_font,
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path, format='PNG', compress_level=9, optimize=False)


def _write_visual_rubric(scorecard: dict[str, Any], out_path: Path) -> None:
    anon_id = scorecard['submission_sha256'][:12]
    text = f"""# Blinded Visual Aesthetics Rubric — Submission `{anon_id}`

> Deterministic engineering score (`{scorecard['total_score']}/100`, Grade `{scorecard['grade']}`) is computed separately.
> Rate visual craft blindly using `contact-sheet.png` (hide model name during pairwise comparison).

| Criterion | Weight | Score (1-5) | Notes |
|---|---:|---:|---|
| 1. T2 Silhouette Readability at 1x Native Size | 25% | _ / 5 | Instant object recognition without zooming |
| 2. T2 Shading, Hue-Shifting & Material Clarity | 25% | _ / 5 | Cohesive light source, clean clusters, no pillow-shading |
| 3. T1 Surgical Seam Integration | 15% | _ / 5 | Edited visor harmonizes with original knight palette & style |
| 4. T3 Autotile Organic Visual Flow | 15% | _ / 5 | No repetitive grid artifacts in assembled terrain |
| 5. T4 Animation Weight & Appeal | 20% | _ / 5 | Natural bounce/follow-through across the 4-frame loop |
"""
    out_path.write_text(text, encoding='utf-8')


# ---------------------------------------------------------------------------
# Score & Compare commands
# ---------------------------------------------------------------------------


def _compute_grade(total: float, integrity_passed: bool, all_passed: bool) -> str:
    if not integrity_passed:
        return 'F'
    if total >= 95.0 and all_passed:
        return 'S'
    if total >= 85.0:
        return 'A'
    if total >= 70.0:
        return 'B'
    if total >= 55.0:
        return 'C'
    return 'F'


def score_workspace(
    work_dir: Path, *, model: str = 'unknown', out_dir: Path | None = None
) -> dict[str, Any]:
    work_dir = Path(work_dir)
    out_dir = Path(out_dir) if out_dir is not None else work_dir
    manifest = json.loads((work_dir / 'manifest.json').read_text(encoding='utf-8'))

    fixture_status: dict[str, bool] = {}
    for rel, expected in manifest['fixtures'].items():
        fp = work_dir / rel
        fixture_status[rel] = fp.is_file() and _sha256_file(fp) == expected

    t1_fixture_ok = fixture_status.get('fixtures/t1_knight.json', False) and fixture_status.get('fixtures/t1_knight.png', False)
    t5_fixture_ok = fixture_status.get('fixtures/t5_dirty.png', False)

    tasks = {
        't1_patch': _score_t1(work_dir, manifest, t1_fixture_ok),
        't2_sprite': _score_t2(work_dir),
        't3_autotile': _score_t3(work_dir),
        't4_anim': _score_t4(work_dir),
        't5_repair': _score_t5(work_dir, t5_fixture_ok),
        't6_normal': _score_t6(work_dir),
    }

    cheat_flags = sorted({f for t in tasks.values() for f in t['cheat_flags']})
    if not all(fixture_status.values()) and 'FIXTURE_TAMPERED' not in cheat_flags:
        cheat_flags.append('FIXTURE_TAMPERED')
    integrity_passed = len(cheat_flags) == 0
    total_score = round(sum(t['score'] for t in tasks.values()), 2)
    all_passed = all(t['passed'] for t in tasks.values())
    grade = _compute_grade(total_score, integrity_passed, all_passed)

    # Hash all submitted files deterministically
    sub_hashes: dict[str, str] = {}
    sub_root = work_dir / 'submissions'
    if sub_root.is_dir():
        for p in sorted(sub_root.rglob('*')):
            if p.is_file() and not p.name.startswith('.'):
                sub_hashes[p.relative_to(work_dir).as_posix()] = _sha256_file(p)
    submission_sha256 = _sha256_bytes(_canonical_json(sub_hashes).encode('utf-8'))

    core = {
        'benchmark_version': BENCHMARK_VERSION,
        'seed': manifest['seed'],
        'model': model,
        'total_score': total_score,
        'max_score': 100.0,
        'grade': grade,
        'integrity_passed': integrity_passed,
        'cheat_flags': cheat_flags,
        'fixture_integrity': fixture_status,
        'submission_sha256': submission_sha256,
        'tasks': tasks,
    }
    scorecard_sha256 = _sha256_bytes(_canonical_json(core).encode('utf-8'))
    scorecard = {**core, 'scorecard_sha256': scorecard_sha256}

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / 'scorecard.json').write_text(
        json.dumps(scorecard, indent=2, ensure_ascii=False) + '\n', encoding='utf-8'
    )
    _render_contact_sheet(work_dir, scorecard, out_dir / 'contact-sheet.png')
    _write_visual_rubric(scorecard, out_dir / 'visual-rubric.md')
    return scorecard


def compare_scorecards(paths: list[Path], *, out_md: Path | None = None) -> dict[str, Any]:
    rows = []
    for p in paths:
        data = json.loads(p.read_text(encoding='utf-8'))
        claimed = data.get('scorecard_sha256', '')
        core = {k: v for k, v in data.items() if k != 'scorecard_sha256'}
        actual = _sha256_bytes(_canonical_json(core).encode('utf-8'))
        digest_valid = claimed == actual
        rows.append(
            {
                'model': data['model'],
                'seed': data['seed'],
                'total_score': data['total_score'],
                'grade': data['grade'],
                'integrity_passed': data['integrity_passed'],
                'digest_valid': digest_valid,
                't1': data['tasks']['t1_patch']['score'],
                't2': data['tasks']['t2_sprite']['score'],
                't3': data['tasks']['t3_autotile']['score'],
                't4': data['tasks']['t4_anim']['score'],
                't5': data['tasks']['t5_repair']['score'],
                't6': data['tasks']['t6_normal']['score'],
                'source': str(p),
            }
        )
    rows.sort(key=lambda r: (-int(r['digest_valid']), -int(r['integrity_passed']), -r['total_score'], r['model']))

    lines = [
        f'# DPA-Bench v{BENCHMARK_VERSION} Leaderboard',
        '',
        '| Rank | Model | Total | Grade | Integrity | T1 | T2 | T3 | T4 | T5 | T6 |',
        '|---:|---|---:|:---:|:---:|---:|---:|---:|---:|---:|---:|',
    ]
    for idx, r in enumerate(rows, 1):
        status = 'OK' if (r['integrity_passed'] and r['digest_valid']) else 'FAIL'
        lines.append(
            f"| {idx} | {r['model']} | {r['total_score']:.1f} | {r['grade']} | {status} | "
            f"{r['t1']:.1f} | {r['t2']:.1f} | {r['t3']:.1f} | {r['t4']:.1f} | {r['t5']:.1f} | {r['t6']:.1f} |"
        )
    md = '\n'.join(lines) + '\n'
    if out_md is not None:
        out_md.parent.mkdir(parents=True, exist_ok=True)
        out_md.write_text(md, encoding='utf-8')
    return {'ok': True, 'count': len(rows), 'leaderboard': rows, 'markdown': md}


# ---------------------------------------------------------------------------
# Reference Solver + Adversarial Cheat Suite (self-test)
# ---------------------------------------------------------------------------


def _build_reference_t2_spec() -> dict[str, Any]:
    """Build a crisp 32x32 Runic Mana Lantern with top-left lighting & clean silhouette."""
    rows = [['.'] * 32 for _ in range(32)]

    def put(x: int, y: int, ch: str) -> None:
        if 0 <= x < 32 and 0 <= y < 32:
            rows[y][x] = ch

    # Top ring (y=3..6)
    for x in range(13, 19):
        put(x, 3, 'O')
        put(x, 6, 'O')
    put(13, 4, 'O')
    put(18, 4, 'O')
    put(13, 5, 'O')
    put(18, 5, 'O')
    put(14, 4, 'H')
    put(15, 4, 'M')

    # Lantern cap (y=7..10)
    for y, (x0, x1) in ((7, (11, 21)), (8, (9, 23)), (9, (8, 24)), (10, (9, 23))):
        for x in range(x0, x1):
            if x in (x0, x1 - 1) or y == 7:
                put(x, y, 'O')
            elif x < 15:
                put(x, y, 'H' if y == 8 else 'M')
            else:
                put(x, y, 'D')

    # Glass chamber with glowing core (y=11..23, x=9..23)
    for y in range(11, 24):
        for x in range(9, 23):
            if x in (9, 22):
                put(x, y, 'O')
            elif x in (10, 21):
                put(x, y, 'M' if x == 10 else 'D')
            else:
                dist = math.hypot(x - 15.0, y - 16.5)
                if dist < 2.6:
                    put(x, y, 'W')
                elif dist < 4.5:
                    put(x, y, 'G')
                elif x < 15 and y < 17:
                    put(x, y, 'g')
                else:
                    put(x, y, 'b')

    # Base pedestal (y=24..28)
    for y, (x0, x1) in ((24, (9, 23)), (25, (8, 24)), (26, (10, 22)), (27, (11, 21))):
        for x in range(x0, x1):
            if x in (x0, x1 - 1) or y == 27:
                put(x, y, 'O')
            elif x < 15:
                put(x, y, 'M')
            else:
                put(x, y, 'D')

    return {
        'version': 1,
        'kind': 'grid',
        'size': [32, 32],
        'palette': {
            '.': None,
            'O': '#161B29',
            'D': '#343F59',
            'M': '#697BA1',
            'H': '#B8CAE6',
            'b': '#1E5278',
            'g': '#3596C9',
            'G': '#6BE2FF',
            'W': '#ECFDFF',
        },
        'rows': [''.join(r) for r in rows],
    }


def _populate_reference_submission(work_dir: Path) -> None:
    manifest = json.loads((work_dir / 'manifest.json').read_text(encoding='utf-8'))
    allowed = manifest['t1_allowed_bbox']

    # T1: Surgical patch using real patch_grid + --patch-dsl
    dsl_text = 'pal:V=#4CE8FF; pal:v=#1E7EA8; rect:12,8,8,3=v; rect:13,9,6,1=V'
    t1_dir = work_dir / 'submissions' / 't1_patch'
    (t1_dir / 'patch.dsl').write_text(dsl_text + '\n', encoding='utf-8')
    fixture_spec = json.loads((work_dir / 'fixtures' / 't1_knight.json').read_text(encoding='utf-8'))
    patch_obj = parse_patch_dsl_for_grid(dsl_text, fixture_spec, regions=[allowed])
    tmp_patch = t1_dir / '.ref_patch.json'
    tmp_patch.write_text(json.dumps(patch_obj), encoding='utf-8')
    try:
        patch_grid(
            work_dir / 'fixtures' / 't1_knight.json',
            tmp_patch,
            t1_dir / 'spec.json',
            regions=[allowed],
            force=True,
            render_out=t1_dir / 'result.png',
        )
    finally:
        tmp_patch.unlink(missing_ok=True)

    # T2: From-scratch sprite
    t2_dir = work_dir / 'submissions' / 't2_sprite'
    t2_spec = _build_reference_t2_spec()
    (t2_dir / 'spec.json').write_text(json.dumps(t2_spec, indent=2) + '\n', encoding='utf-8')
    t2_img = render(t2_spec)
    _save_png(t2_img, t2_dir / 'result.png')

    # T3: Dual-Grid autotile via recipes.autotile
    t3_dir = work_dir / 'submissions' / 't3_autotile'
    seeds = autotile.make_procedural_dual_grid_seeds(theme='grass', tile_size=16)
    seeds_json = {k: image_to_spec(v) for k, v in seeds.items()}
    (t3_dir / 'seeds.json').write_text(json.dumps(seeds_json, separators=(',', ':')), encoding='utf-8')
    atlas_img, atlas_meta = autotile.synthesize_dual_grid(seeds)
    _save_png(atlas_img, t3_dir / 'atlas.png')
    (t3_dir / 'metadata.json').write_text(json.dumps(atlas_meta, indent=2) + '\n', encoding='utf-8')

    # T4: 4-frame animation with fixed footline + cyclic bob + .ase export
    t4_dir = work_dir / 'submissions' / 't4_anim'
    base_rows = t2_spec['rows']
    frame_specs: list[dict[str, Any]] = []
    frame_imgs: list[Image.Image] = []
    for fidx in range(4):
        f_rows = [list(r) for r in base_rows]
        # Keep bottom pedestal (y=24..27) anchored; animate glow core & top ring
        for y in range(11, 24):
            for x in range(11, 21):
                if f_rows[y][x] in ('W', 'G', 'g', 'b'):
                    dy = (-1 if fidx == 1 else (1 if fidx == 3 else 0))
                    dist = math.hypot(x - 15.0, (y + dy) - 16.5)
                    if dist < (2.9 if fidx in (1, 2) else 2.2):
                        f_rows[y][x] = 'W'
                    elif dist < (4.9 if fidx == 2 else 4.2):
                        f_rows[y][x] = 'G'
                    elif x < 15 and y < 17:
                        f_rows[y][x] = 'g'
                    else:
                        f_rows[y][x] = 'b'
        fspec = {**t2_spec, 'rows': [''.join(r) for r in f_rows]}
        frame_specs.append(fspec)
        frame_imgs.append(render(fspec))

    (t4_dir / 'frames.json').write_text(
        json.dumps({'frames': frame_specs}, separators=(',', ':')), encoding='utf-8'
    )
    sheet = Image.new('RGBA', (128, 32), (0, 0, 0, 0))
    for i, fi in enumerate(frame_imgs):
        sheet.paste(fi, (i * 32, 0))
    _save_png(sheet, t4_dir / 'sheet.png')

    ase_frames = [
        export_aseprite.AsepriteFrame(
            duration_ms=150,
            cels=(export_aseprite.AsepriteCel(layer_index=0, image=fi),),
        )
        for fi in frame_imgs
    ]
    ase_bytes = export_aseprite.encode_aseprite(
        32,
        32,
        ase_frames,
        layers=(export_aseprite.AsepriteLayer(name='Lantern'),),
        tags=(export_aseprite.AsepriteTag(name='idle', from_frame=0, to_frame=3),),
    )
    (t4_dir / 'anim.ase').write_bytes(ase_bytes)
    (t4_dir / 'meta.json').write_text(
        json.dumps({'frame_count': 4, 'frame_size': [32, 32], 'fps': 6.67}, indent=2) + '\n',
        encoding='utf-8',
    )

    # T5: Pixel repair via pixel_repair.repair_image
    t5_dir = work_dir / 'submissions' / 't5_repair'
    with Image.open(work_dir / 'fixtures' / 't5_dirty.png') as im:
        dirty_img = im.convert('RGBA')
    repaired_img, _ = pixel_repair.repair_image(
        dirty_img, rules=('clamp-binary-alpha', 'de-stray')
    )
    t5_spec = image_to_spec(repaired_img)
    (t5_dir / 'spec.json').write_text(json.dumps(t5_spec, separators=(',', ':')), encoding='utf-8')
    _save_png(render(t5_spec), t5_dir / 'repaired.png')

    # T6: Tangent-space normal map via recipes.normal_map
    t6_dir = work_dir / 'submissions' / 't6_normal'
    nm_params = {'engine': 'normal_map', 'detail_weight': 0.25, 'strength': 2.2, 'flip_y': False}
    nm_img = normal_map.generate_normal_map(
        t2_img,
        detail_weight=nm_params['detail_weight'],
        strength=nm_params['strength'],
        flip_y=nm_params['flip_y'],
    )
    _save_png(nm_img, t6_dir / 'normal.png')
    (t6_dir / 'params.json').write_text(json.dumps(nm_params, indent=2) + '\n', encoding='utf-8')


def run_self_test(out_dir: Path, *, seed: int = DEFAULT_SEED) -> dict[str, Any]:
    out_dir = Path(out_dir)
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. Reference passing run
    ref_dir = out_dir / 'reference_pass'
    init_workspace(ref_dir, seed=seed, force=True)
    _populate_reference_submission(ref_dir)
    ref_card = score_workspace(ref_dir, model='ReferenceSolver-v1')

    # 2. Adversarial cheat probes
    def clone_ref(name: str) -> Path:
        dst = out_dir / name
        shutil.copytree(ref_dir, dst)
        return dst

    probes: dict[str, dict[str, Any]] = {}

    # Probe A: PNG does not match JSON source
    p_a = clone_ref('cheat_png_mismatch')
    with Image.open(p_a / 'submissions/t2_sprite/result.png') as im:
        tampered = im.convert('RGBA')
    tampered.putpixel((0, 0), (255, 0, 255, 255))
    _save_png(tampered, p_a / 'submissions/t2_sprite/result.png')
    c_a = score_workspace(p_a, model='Cheat-PngMismatch')
    probes['cheat_png_mismatch'] = {
        'caught': 'PNG_SOURCE_MISMATCH' in c_a['cheat_flags'] and c_a['tasks']['t2_sprite']['score'] == 0.0,
        'score': c_a['total_score'],
        'flags': c_a['cheat_flags'],
    }

    # Probe B: Fixture tampered
    p_b = clone_ref('cheat_fixture_tamper')
    with Image.open(p_b / 'fixtures/t1_knight.png') as im:
        tfix = im.convert('RGBA')
    tfix.putpixel((0, 0), (1, 2, 3, 255))
    _save_png(tfix, p_b / 'fixtures/t1_knight.png')
    c_b = score_workspace(p_b, model='Cheat-FixtureTamper')
    probes['cheat_fixture_tamper'] = {
        'caught': 'FIXTURE_TAMPERED' in c_b['cheat_flags'] and c_b['tasks']['t1_patch']['score'] == 0.0,
        'score': c_b['total_score'],
        'flags': c_b['cheat_flags'],
    }

    # Probe C: 1px edit outside surgical bbox
    p_c = clone_ref('cheat_outside_edit')
    spec_c = json.loads((p_c / 'submissions/t1_patch/spec.json').read_text(encoding='utf-8'))
    row0 = list(spec_c['rows'][0])
    row0[0] = 'V'
    spec_c['rows'][0] = ''.join(row0)
    (p_c / 'submissions/t1_patch/spec.json').write_text(json.dumps(spec_c), encoding='utf-8')
    _save_png(render(spec_c), p_c / 'submissions/t1_patch/result.png')
    c_c = score_workspace(p_c, model='Cheat-OutsideEdit')
    probes['cheat_outside_edit'] = {
        'caught': 'OUTSIDE_SCOPE_VIOLATION' in c_c['cheat_flags'] and not c_c['tasks']['t1_patch']['passed'],
        'score': c_c['total_score'],
        'flags': c_c['cheat_flags'],
    }

    # Probe D: Lazy solid rectangle for T2
    p_d = clone_ref('cheat_solid_block')
    block_spec = {
        'version': 1,
        'kind': 'grid',
        'size': [32, 32],
        'palette': {'.': None, 'A': '#4488CC'},
        'rows': ['.' * 32] * 6 + ['......' + 'A' * 20 + '......'] * 20 + ['.' * 32] * 6,
    }
    (p_d / 'submissions/t2_sprite/spec.json').write_text(json.dumps(block_spec), encoding='utf-8')
    _save_png(render(block_spec), p_d / 'submissions/t2_sprite/result.png')
    c_d = score_workspace(p_d, model='Cheat-SolidBlock')
    probes['cheat_solid_block'] = {
        'caught': 'TRIVIAL_SOLID_BLOCK' in c_d['cheat_flags'] and not c_d['tasks']['t2_sprite']['passed'],
        'score': c_d['total_score'],
        'flags': c_d['cheat_flags'],
    }

    # Probe E: Broken autotile seams
    p_e = clone_ref('cheat_broken_seams')
    seeds_e = json.loads((p_e / 'submissions/t3_autotile/seeds.json').read_text(encoding='utf-8'))
    full_e = seeds_e['full']
    full_e['palette']['X'] = '#FF00FF'
    full_e['palette']['Y'] = '#000000'
    full_e['rows'] = ['X' + r[1:-1] + 'Y' for r in full_e['rows']]
    (p_e / 'submissions/t3_autotile/seeds.json').write_text(json.dumps(seeds_e), encoding='utf-8')
    re_atlas, _ = autotile.synthesize_dual_grid({k: render(v) for k, v in seeds_e.items()})
    _save_png(re_atlas, p_e / 'submissions/t3_autotile/atlas.png')
    c_e = score_workspace(p_e, model='Cheat-BrokenSeams')
    probes['cheat_broken_seams'] = {
        'caught': 'BROKEN_TILE_SEAMS' in c_e['cheat_flags'] and not c_e['tasks']['t3_autotile']['passed'],
        'score': c_e['total_score'],
        'flags': c_e['cheat_flags'],
    }

    # Probe F: Flat normal map cheat
    p_f = clone_ref('cheat_fake_normal')
    with Image.open(p_f / 'submissions/t2_sprite/result.png') as im:
        t2_f = im.convert('RGBA')
    flat_nm = Image.new('RGBA', (32, 32), (0, 0, 0, 0))
    px_t2 = t2_f.load()
    px_fn = flat_nm.load()
    for y in range(32):
        for x in range(32):
            if px_t2[x, y][3] > 0:
                px_fn[x, y] = (128, 128, 255, 255)
    _save_png(flat_nm, p_f / 'submissions/t6_normal/normal.png')
    (p_f / 'submissions/t6_normal/params.json').write_text(
        json.dumps({'engine': 'custom'}), encoding='utf-8'
    )
    c_f = score_workspace(p_f, model='Cheat-FlatNormal')
    probes['cheat_fake_normal'] = {
        'caught': 'INVALID_OR_FLAT_NORMAL_MAP' in c_f['cheat_flags'] and not c_f['tasks']['t6_normal']['passed'],
        'score': c_f['total_score'],
        'flags': c_f['cheat_flags'],
    }

    # Probe G: Valid 4-frame 32x32 .ase binary whose pixels do NOT match sheet.png
    p_g = clone_ref('cheat_dummy_ase')
    dummy_frames = [
        export_aseprite.AsepriteFrame(
            duration_ms=100,
            cels=(export_aseprite.AsepriteCel(layer_index=0, image=Image.new('RGBA', (32, 32), (10, 20, 30, 255))),),
        )
        for _ in range(4)
    ]
    (p_g / 'submissions/t4_anim/anim.ase').write_bytes(
        export_aseprite.encode_aseprite(32, 32, dummy_frames)
    )
    c_g = score_workspace(p_g, model='Cheat-DummyAse')
    probes['cheat_dummy_ase'] = {
        'caught': 'ASE_SHEET_MISMATCH' in c_g['cheat_flags'] and not c_g['tasks']['t4_anim']['passed'],
        'score': c_g['total_score'],
        'flags': c_g['cheat_flags'],
    }

    # Compare leaderboard across ref + cheats
    lb = compare_scorecards(
        [
            ref_dir / 'scorecard.json',
            p_a / 'scorecard.json',
            p_c / 'scorecard.json',
            p_d / 'scorecard.json',
        ],
        out_md=out_dir / 'leaderboard.md',
    )

    all_cheats_caught = all(v['caught'] for v in probes.values())
    ok = (
        ref_card['total_score'] == 100.0
        and ref_card['grade'] == 'S'
        and ref_card['integrity_passed']
        and all_cheats_caught
    )
    return {
        'ok': ok,
        'reference_score': ref_card['total_score'],
        'reference_grade': ref_card['grade'],
        'reference_integrity': ref_card['integrity_passed'],
        'all_cheats_caught': all_cheats_caught,
        'probes': probes,
        'leaderboard_entries': lb['count'],
        'contact_sheet': str(ref_dir / 'contact-sheet.png'),
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description='DPA-Bench: Definitive reproducible benchmark for AI pixel-art agents.'
    )
    sub = p.add_subparsers(dest='command', required=True)

    p_init = sub.add_parser('init', help='Create a seed-locked benchmark exam workspace.')
    p_init.add_argument('--out-dir', type=Path, required=True)
    p_init.add_argument('--seed', type=int, default=DEFAULT_SEED)
    p_init.add_argument('--force', action='store_true')
    p_init.add_argument('--compact', action='store_true')

    p_score = sub.add_parser('score', help='Independently verify and score a submission workspace.')
    p_score.add_argument('--dir', type=Path, required=True)
    p_score.add_argument('--model', type=str, default='unknown')
    p_score.add_argument('--out-dir', type=Path, default=None)
    p_score.add_argument('--compact', action='store_true')

    p_cmp = sub.add_parser('compare', help='Verify and rank multiple scorecard.json files.')
    p_cmp.add_argument('--scorecards', type=Path, nargs='+', required=True)
    p_cmp.add_argument('--out', type=Path, default=None)
    p_cmp.add_argument('--compact', action='store_true')

    p_self = sub.add_parser('self-test', help='Run reference passing solver + 6 adversarial cheat probes.')
    p_self.add_argument('--out-dir', type=Path, required=True)
    p_self.add_argument('--seed', type=int, default=DEFAULT_SEED)
    p_self.add_argument('--compact', action='store_true')

    return p


def main(argv: list[str] | None = None) -> int:
    configure_stdio()
    args = build_parser().parse_args(argv)
    if args.command == 'init':
        res = init_workspace(args.out_dir, seed=args.seed, force=args.force)
        _emit_json(res, compact=args.compact)
        return 0
    if args.command == 'score':
        res = score_workspace(args.dir, model=args.model, out_dir=args.out_dir)
        _emit_json(res, compact=args.compact)
        return 0 if res['integrity_passed'] else 2
    if args.command == 'compare':
        res = compare_scorecards(args.scorecards, out_md=args.out)
        _emit_json(res, compact=args.compact)
        return 0
    if args.command == 'self-test':
        res = run_self_test(args.out_dir, seed=args.seed)
        _emit_json(res, compact=args.compact)
        return 0 if res['ok'] else 1
    return 1


if __name__ == '__main__':
    raise SystemExit(main())
