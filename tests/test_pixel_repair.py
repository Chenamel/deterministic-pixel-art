"""Unit tests for recipes/pixel_repair.py (Algorithmic Pixel QA & Auto-Repair)."""
from __future__ import annotations

import json
import math
from pathlib import Path
import sys
import tempfile
import unittest

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT / 'recipes') not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / 'recipes'))

import pixel_repair


def _from_ascii(rows: list[str], cmap: dict[str, tuple[int, int, int, int]]) -> Image.Image:
    h = len(rows)
    w = len(rows[0])
    img = Image.new('RGBA', (w, h), (0, 0, 0, 0))
    px = img.load()
    for y, row in enumerate(rows):
        for x, ch in enumerate(row):
            if ch in cmap:
                px[x, y] = cmap[ch]
    return img


def _count_8_components(img: Image.Image, target_rgba: tuple[int, int, int, int]) -> int:
    w, h = img.size
    px = img.load()
    pts = {(x, y) for y in range(h) for x in range(w) if px[x, y] == target_rgba}
    comps = 0
    while pts:
        comps += 1
        seed = next(iter(pts))
        pts.remove(seed)
        stack = [seed]
        while stack:
            cx, cy = stack.pop()
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    if dx == 0 and dy == 0:
                        continue
                    nb = (cx + dx, cy + dy)
                    if nb in pts:
                        pts.remove(nb)
                        stack.append(nb)
    return comps


class PixelRepairTests(unittest.TestCase):
    def test_diagnose_and_de_corner_preserves_connectivity(self):
        O = (20, 20, 30, 255)
        I = (180, 120, 80, 255)
        # Octagon-like shape with redundant inner L-corners at (2,2), (7,2), (2,7), (7,7)
        rows = [
            '..........',
            '...OOOO...',
            '..OOIIOO..',
            '.OOIIIIOO.',
            '.OIIIIIIO.',
            '.OIIIIIIO.',
            '.OOIIIIOO.',
            '..OOIIOO..',
            '...OOOO...',
            '..........',
        ]
        img = _from_ascii(rows, {'O': O, 'I': I})
        diag = pixel_repair.diagnose_image(img)
        self.assertGreaterEqual(len(diag['double_outline_coords']), 4)
        self.assertIn([3, 2], diag['double_outline_coords'])
        self.assertIn([6, 2], diag['double_outline_coords'])

        # Repair with explicit de-corner rule
        repaired, repairs = pixel_repair.repair_image(img, rules=['de-corner'])
        self.assertTrue(len(repairs) >= 4)
        # Outline remains a single 8-connected loop (connectivity preserved!)
        self.assertEqual(_count_8_components(repaired, O), 1)
        # Zero interior pixels touch transparent background in 4-connectivity
        w, h = repaired.size
        rpx = repaired.load()
        for y in range(h):
            for x in range(w):
                if rpx[x, y] == I:
                    for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                        self.assertGreater(rpx[x + dx, y + dy][3], 0)
        # Post-repair diagnosis finds zero remaining double-outline corners
        diag_after = pixel_repair.diagnose_image(repaired)
        self.assertEqual(diag_after['double_outline_total'], 0)

    def test_de_stray_respects_whitelist_and_preserves_diagonals(self):
        O = (20, 20, 30, 255)
        B = (60, 120, 200, 255)
        S = (255, 40, 40, 255)  # stray red speck
        rows = [
            '..........',
            '.S........',  # floating speck at (1,1)
            '..........',
            '..BBBBBB..',
            '..BSBBBB..',  # stray color speck at (3,4)
            '..BBBBBB..',
            '..BBBBSB..',  # whitelisted speck at (6,6)
            '..BBBBBB..',
            '.O........',  # 1px diagonal outline (1,8),(2,9) must be preserved
            '..O.......',
        ]
        img = _from_ascii(rows, {'O': O, 'B': B, 'S': S})
        diag = pixel_repair.diagnose_image(img)
        self.assertIn([1, 1], diag['isolated_coords'])
        self.assertIn([3, 4], diag['isolated_coords'])
        self.assertIn([6, 6], diag['isolated_coords'])
        # Diagonal line pixels are 8-connected to each other -> not flagged as stray
        self.assertNotIn([1, 8], diag['isolated_coords'])
        self.assertNotIn([2, 9], diag['isolated_coords'])

        repaired, repairs = pixel_repair.repair_image(
            img, rules=['de-stray'], allowed_specks=[(6, 6)]
        )
        # (1,1) floating speck cleared to transparent, (3,4) backfilled with B, (6,6) preserved
        self.assertEqual(repaired.getpixel((1, 1)), (0, 0, 0, 0))
        self.assertEqual(repaired.getpixel((3, 4)), B)
        self.assertEqual(repaired.getpixel((6, 6)), S)
        self.assertEqual(repaired.getpixel((1, 8)), O)
        self.assertEqual(repaired.getpixel((2, 9)), O)
        self.assertEqual(len(repairs), 2)

    def test_clamp_binary_alpha_and_no_silent_mutation(self):
        img = Image.new('RGBA', (6, 6), (0, 0, 0, 0))
        img.putpixel((2, 2), (100, 150, 200, 200))  # >= 128 -> opaque
        img.putpixel((3, 3), (100, 150, 200, 50))   # < 128 -> transparent

        # Empty rules must never modify pixels
        untouched, no_repairs = pixel_repair.repair_image(img, rules=[])
        self.assertEqual(untouched.tobytes(), img.tobytes())
        self.assertEqual(no_repairs, [])

        repaired, repairs = pixel_repair.repair_image(img, rules=['clamp-binary-alpha'])
        self.assertEqual(repaired.getpixel((2, 2)), (100, 150, 200, 255))
        self.assertEqual(repaired.getpixel((3, 3)), (0, 0, 0, 0))
        self.assertEqual(len(repairs), 2)

    def test_fix_symmetry_within_threshold_and_skips_above_threshold(self):
        B = (80, 160, 220, 255)
        rows = [
            '........',
            '..BBBB..',
            '.BBBBBB.',
            '.BBBBB..',  # missing 1 pixel at (6, 3)
            '..BBBB..',
            '........',
        ]
        img = _from_ascii(rows, {'B': B})
        repaired, repairs = pixel_repair.repair_image(
            img, rules=['fix-symmetry'], symmetry_max_diff=4, symmetry_dominant='left'
        )
        self.assertEqual(len(repairs), 1)
        self.assertEqual(repaired.getpixel((6, 3)), B)

        # If mismatch count exceeds symmetry_max_diff, do not alter
        repaired2, repairs2 = pixel_repair.repair_image(
            img, rules=['fix-symmetry'], symmetry_max_diff=0
        )
        self.assertEqual(len(repairs2), 0)
        self.assertEqual(repaired2.tobytes(), img.tobytes())

    def test_jaggy_runs_detection(self):
        O = (30, 30, 30, 255)
        # Top edge has horizontal runs [3, 1, 3] stepping down-right: classic jaggy pinch
        rows = [
            '................',
            '..OOO...........',
            '.....O..........',
            '......OOO.......',
            '.........OOO....',
            '..OOOOOOOOOO....',
            '..OOOOOOOOOO....',
            '..OOOOOOOOOO....',
            '................',
        ]
        img = _from_ascii(rows, {'O': O})
        diag = pixel_repair.diagnose_image(img)
        run_patterns = [item['runs'] for item in diag['jaggy_runs']]
        self.assertIn([3, 1, 3], run_patterns)

    def test_pillow_shading_rho_distinguishes_pillow_vs_directional_vs_flat(self):
        # 1. Flat interior with dark 1px outline -> rho == 0.0, not pillow shaded
        flat = Image.new('RGBA', (20, 20), (0, 0, 0, 0))
        for y in range(2, 18):
            for x in range(2, 18):
                is_edge = x in (2, 17) or y in (2, 17)
                flat.putpixel((x, y), (20, 20, 20, 255) if is_edge else (140, 140, 140, 255))
        d_flat = pixel_repair.diagnose_image(flat)
        self.assertEqual(d_flat['pillow_shading_rho'], 0.0)
        self.assertFalse(d_flat['pillow_shading']['is_pillow_shaded'])

        # 2. Concentric pillow-shaded disc -> high rho, low directional coherence
        pillow = Image.new('RGBA', (24, 24), (0, 0, 0, 0))
        cx, cy, rad = 11.5, 11.5, 9.5
        for y in range(24):
            for x in range(24):
                dist = math.hypot(x - cx, y - cy)
                if dist <= rad:
                    v = int(max(20, min(250, 245 - (dist / rad) * 200)))
                    pillow.putpixel((x, y), (v, v, v, 255))
        d_pillow = pixel_repair.diagnose_image(pillow)
        self.assertGreater(d_pillow['pillow_shading_rho'], 0.90)
        self.assertTrue(d_pillow['pillow_shading']['is_pillow_shaded'])

        # 3. Top-left directional lit disc -> high directional coherence, not pillow shaded
        dir_lit = Image.new('RGBA', (24, 24), (0, 0, 0, 0))
        for y in range(24):
            for x in range(24):
                dist = math.hypot(x - cx, y - cy)
                if dist <= rad:
                    # Brightest at top-left, darkest at bottom-right
                    t = ((x - 2) + (y - 2)) / 38.0
                    v = int(max(30, min(245, 240 - t * 190)))
                    dir_lit.putpixel((x, y), (v, v, v, 255))
        d_dir = pixel_repair.diagnose_image(dir_lit)
        self.assertGreater(d_dir['pillow_shading']['directional_coherence'], 0.85)
        self.assertFalse(d_dir['pillow_shading']['is_pillow_shaded'])

    def test_text_view_ascii_half_block_and_diff_view(self):
        O = (24, 20, 37, 255)
        F = (184, 59, 94, 255)
        before = _from_ascii(
            [
                '........',
                '..OOOO..',
                '.OOFFOO.',
                '.OFFFFO.',
                '..OOOO..',
                '........',
            ],
            {'O': O, 'F': F},
        )
        ascii_view = pixel_repair.render_text_view(before, half_block=False)
        self.assertIn('# TEXT-VIEW 8x6 (mode=ascii)', ascii_view)
        self.assertIn('# LEGEND:', ascii_view)
        self.assertIn('0| ', ascii_view)

        # Large image auto-selects half-block 2:1 mode
        big = Image.new('RGBA', (16, 40), (0, 0, 0, 0))
        for y in range(4, 35):
            for x in range(4, 12):
                big.putpixel((x, y), O)
        hb_view = pixel_repair.render_text_view(big)
        self.assertIn('half-block 2:1', hb_view)
        self.assertTrue(any(ch in hb_view for ch in ('█', '▀', '▄')))

        # 3-column diff view around changed_bbox + 2px pad
        after = before.copy()
        after.putpixel((2, 2), F)
        diff_txt = pixel_repair.render_diff_view(before, after, pad=2)
        self.assertIn('BEFORE', diff_txt)
        self.assertIn('AFTER', diff_txt)
        self.assertIn('DIFF(!)', diff_txt)
        self.assertIn('changed=1', diff_txt)
        self.assertIn('!', diff_txt)

        # Identical images report NO DIFF
        self.assertIn('NO DIFF', pixel_repair.render_diff_view(before, before))

    def test_cli_end_to_end(self):
        O = (20, 20, 30, 255)
        B = (60, 120, 200, 255)
        img = _from_ascii(
            [
                '......',
                '.O....',
                '......',
                '..BB..',
                '..BB..',
                '......',
            ],
            {'O': O, 'B': B},
        )
        with tempfile.TemporaryDirectory() as tmp:
            in_path = Path(tmp) / 'in.png'
            out_path = Path(tmp) / 'out.png'
            img.save(in_path)
            rc = pixel_repair.main([
                str(in_path),
                '--auto-repair', 'de-stray',
                '--out', str(out_path),
                '--text-view',
            ])
            self.assertEqual(rc, 0)
            self.assertTrue(out_path.is_file())
            fixed = Image.open(out_path).convert('RGBA')
            self.assertEqual(fixed.getpixel((1, 1)), (0, 0, 0, 0))


if __name__ == '__main__':
    unittest.main()
