"""Unit tests for `recipes/iso_scene.py` (2:1 isometric tiles, boxes, extrude, DPA JSON v1 round-trip)."""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[1]
RECIPES_DIR = REPO_ROOT / 'recipes'
SRC_DIR = REPO_ROOT / 'src'
for p in (str(RECIPES_DIR), str(SRC_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

import iso_scene as iso
from pixelart.core import Canvas, PixelArtError
from pixelart.spec import render


def _count_isolated_pixels(img: Image.Image) -> int:
    """Count opaque pixels with zero 8-connected opaque neighbors."""
    rgba = img.convert('RGBA')
    w, h = rgba.size
    px = rgba.load()
    opaque = {(x, y) for y in range(h) for x in range(w) if px[x, y][3] > 0}
    isolated = 0
    for x, y in opaque:
        has_nb = False
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                if dx == 0 and dy == 0:
                    continue
                if (x + dx, y + dy) in opaque:
                    has_nb = True
                    break
            if has_nb:
                break
        if not has_nb:
            isolated += 1
    return isolated


def _row_extents(img: Image.Image) -> list[tuple[int, int, int]]:
    """Return `(y, x_min, x_max)` for every non-empty scanline."""
    rgba = img.convert('RGBA')
    w, h = rgba.size
    px = rgba.load()
    extents = []
    for y in range(h):
        xs = [x for x in range(w) if px[x, y][3] > 0]
        if xs:
            extents.append((y, xs[0], xs[-1]))
    return extents


class TestIsoPrimitives(unittest.TestCase):
    def test_iso_tile_strict_2_to_1_slope_and_zero_isolated(self):
        cv = Canvas(48, 32)
        iso.iso_tile(cv, 24, 16, 16, 8, fill='#6A8CAF', outline='#1E293B')

        self.assertEqual(_count_isolated_pixels(cv.image), 0)
        extents = _row_extents(cv.image)
        self.assertEqual(len(extents), 16)

        # Top half (rows 0..7): each row widens by exact 2px on left AND 2px on right
        for i in range(7):
            _, l0, r0 = extents[i]
            _, l1, r1 = extents[i + 1]
            self.assertEqual(l0 - l1, 2, f'top-left step at row {i} is not 2:1')
            self.assertEqual(r1 - r0, 2, f'top-right step at row {i} is not 2:1')

        # Equator rows 7 and 8 share identical span
        self.assertEqual(extents[7][1:], extents[8][1:])

        # Bottom half (rows 8..15): each row narrows by exact 2px on left AND 2px on right
        for i in range(8, 15):
            _, l0, r0 = extents[i]
            _, l1, r1 = extents[i + 1]
            self.assertEqual(l1 - l0, 2, f'bottom-left step at row {i} is not 2:1')
            self.assertEqual(r0 - r1, 2, f'bottom-right step at row {i} is not 2:1')

    def test_iso_tile_rejects_non_2_to_1_ratio(self):
        cv = Canvas(32, 32)
        with self.assertRaises(PixelArtError):
            iso.iso_tile(cv, 16, 16, 12, 8, fill='#FFFFFF')

    def test_iso_tile_gap_free_tessellation(self):
        cv = Canvas(64, 48)
        ry = 4
        ox, oy = 32, 12
        all_sets = []
        for gy in range(2):
            for gx in range(2):
                sx, sy = iso.iso_grid_to_screen(ox, oy, gx, gy, 0, tile_ry=ry)
                pts = iso.iso_tile(cv, sx, sy, 2 * ry, ry, fill='#88AA66')
                all_sets.append(pts)

        # Zero overlap between adjacent tiles
        total_individual = sum(len(s) for s in all_sets)
        union_pts = set().union(*all_sets)
        self.assertEqual(total_individual, len(union_pts))

        # Every scanline of the 2x2 diamond patch is contiguous (zero internal gaps)
        for y, x0, x1 in _row_extents(cv.image):
            for x in range(x0, x1 + 1):
                self.assertIn((x, y), union_pts, f'gap inside tessellated 2x2 floor at {(x, y)}')

    def test_iso_box_strict_2_to_1_slopes_three_faces_and_shadow(self):
        cv = Canvas(64, 64)
        top_c = '#E2B878'
        left_c = '#B38348'
        right_c = '#7C5328'
        outline_c = '#1C181C'
        shadow_c = '#333C4A'

        iso.iso_box(
            cv,
            32,
            24,
            wx=6,
            wy=6,
            h=10,
            top_color=top_c,
            left_color=left_c,
            right_color=right_c,
            outline=outline_c,
            shadow_color=shadow_c,
        )

        self.assertEqual(_count_isolated_pixels(cv.image), 0)

        # Verify all 5 colors appear and no off-palette colors exist
        raw = cv.image.tobytes()
        colors = {
            (raw[i], raw[i + 1], raw[i + 2], raw[i + 3])
            for i in range(0, len(raw), 4)
        }
        expected_palette = {
            iso.TRANSPARENT,
            iso.parse_dpa_color(top_c),
            iso.parse_dpa_color(left_c),
            iso.parse_dpa_color(right_c),
            iso.parse_dpa_color(outline_c),
            iso.parse_dpa_color(shadow_c),
        }
        self.assertEqual(colors, expected_palette)

        # Check strict 2:1 silhouette slopes on box without shadow
        cv_clean = Canvas(64, 64)
        iso.iso_box(
            cv_clean,
            32,
            24,
            wx=6,
            wy=6,
            h=10,
            top_color=top_c,
            left_color=left_c,
            right_color=right_c,
            outline=outline_c,
        )
        extents = _row_extents(cv_clean.image)
        # Top 6 rows widen by 2px per row on each side
        for i in range(5):
            self.assertEqual(extents[i][1] - extents[i + 1][1], 2)
            self.assertEqual(extents[i + 1][2] - extents[i][2], 2)
        # Middle vertical walls keep constant x_min and x_max
        for i in range(5, 5 + 11):
            self.assertEqual(extents[i][1], extents[5][1])
            self.assertEqual(extents[i][2], extents[5][2])
        # Bottom 6 rows narrow by 2px per row on each side (ending at 2px front tip)
        tail_start = len(extents) - 6
        for i in range(tail_start, len(extents) - 1):
            self.assertEqual(extents[i + 1][1] - extents[i][1], 2)
            self.assertEqual(extents[i][2] - extents[i + 1][2], 2)

    def test_iso_prism_and_extrude_painters_order(self):
        cv = Canvas(64, 64)
        # Back cell (0,0) height 1 vs front cell (1,1) height 2
        heightmap = [
            [1, 0],
            [0, 2],
        ]
        iso.iso_extrude(
            cv,
            32,
            32,
            heightmap,
            tile_ry=4,
            unit_h=6,
            outline='#111111',
        )
        self.assertEqual(_count_isolated_pixels(cv.image), 0)

        cv_prism = Canvas(64, 64)
        iso.iso_prism(
            cv_prism,
            32,
            32,
            footprint=[(0, 0), (1, 0), (0, 1)],
            h=8,
            top_color='#99CCFF',
            left_color='#6699CC',
            right_color='#336699',
            outline='#112233',
        )
        self.assertEqual(_count_isolated_pixels(cv_prism.image), 0)

    def test_dpa_json_v1_roundtrip_and_determinism(self):
        img1 = iso.build_iso_crate_tower()
        img2 = iso.build_iso_crate_tower()

        self.assertEqual(img1.size, (96, 96))
        self.assertEqual(img1.tobytes(), img2.tobytes())
        self.assertEqual(_count_isolated_pixels(img1), 0)

        spec_dict = iso.image_to_dpa_grid_spec(img1)
        self.assertEqual(spec_dict['version'], 1)
        self.assertEqual(spec_dict['kind'], 'grid')

        # Pixel-for-pixel exact rebuild via pixelart.spec.render
        rebuilt = render(spec_dict)
        self.assertEqual(rebuilt.size, img1.size)
        self.assertEqual(rebuilt.tobytes(), img1.tobytes())

    def test_cli_demo_end_to_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / 'iso_out'
            proc = subprocess.run(
                [
                    sys.executable,
                    '-B',
                    str(RECIPES_DIR / 'iso_scene.py'),
                    '--demo',
                    'iso_crate_tower',
                    '--out-dir',
                    str(out_dir),
                ],
                capture_output=True,
                text=True,
                check=True,
            )
            payload = json.loads(proc.stdout)
            self.assertEqual(payload['size'], [96, 96])
            self.assertTrue(Path(payload['png']).is_file())
            self.assertTrue(Path(payload['json']).is_file())
            self.assertTrue(Path(payload['preview']).is_file())

            loaded_spec = json.loads(Path(payload['json']).read_text(encoding='utf-8'))
            rebuilt = render(loaded_spec)
            with Image.open(payload['png']) as saved_png:
                self.assertEqual(rebuilt.tobytes(), saved_png.convert('RGBA').tobytes())


if __name__ == '__main__':
    unittest.main()
