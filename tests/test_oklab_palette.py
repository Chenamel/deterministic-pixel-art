"""Unit tests for OKLCH Hue-Shifting palette engine and foreground-protected quantizer."""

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

import oklab_palette as okp
from pixelart.spec import render


class TestOklabPalette(unittest.TestCase):
    def test_srgb_oklch_roundtrip(self):
        samples = [
            (0, 0, 0),
            (255, 255, 255),
            (255, 0, 0),
            (0, 255, 0),
            (0, 0, 255),
            (59, 140, 74),
            (139, 90, 43),
            (122, 139, 153),
            (210, 80, 175),
        ]
        for rgb in samples:
            L, C, h = okp.srgb_to_oklch(rgb)
            reconstructed = okp.oklch_to_srgb(L, C, h)
            for a, b in zip(rgb, reconstructed):
                self.assertLessEqual(abs(a - b), 1, f'roundtrip drift for {rgb} -> {reconstructed}')

    def test_generate_ramp_hue_shifting_and_determinism(self):
        # Test across multiple hues: green, crimson, teal
        for base_hex in ('#3B8C4A', '#C83E3B', '#2D9AA8'):
            ramp1 = okp.generate_ramp(base_hex, steps=5, warm_highlight_deg=24.0, cool_shadow_deg=28.0)
            ramp2 = okp.generate_ramp(base_hex, steps=5, warm_highlight_deg=24.0, cool_shadow_deg=28.0)
            self.assertEqual(ramp1, ramp2)
            self.assertEqual(len(ramp1), 5)
            # Center step preserves exact base_hex
            self.assertEqual(ramp1[2], base_hex)

            oklch_steps = [okp.srgb_to_oklch(okp.parse_hex_rgb(hx)) for hx in ramp1]
            lightnesses = [x[0] for x in oklch_steps]
            # Strictly increasing lightness from shadow -> highlight
            self.assertTrue(
                all(lightnesses[i] < lightnesses[i + 1] for i in range(4)),
                f'non-monotonic lightness for {base_hex}: {lightnesses}',
            )

            base_h = oklch_steps[2][2]
            shadow_h = oklch_steps[0][2]
            highlight_h = oklch_steps[4][2]

            # Highlight moves closer to warm yellow (95 deg)
            self.assertLess(
                abs(okp.shortest_hue_delta(highlight_h, okp.WARM_YELLOW_HUE_DEG)),
                abs(okp.shortest_hue_delta(base_h, okp.WARM_YELLOW_HUE_DEG)),
                f'highlight did not shift warmer for {base_hex}: base={base_h}, hi={highlight_h}',
            )
            # Shadow moves closer to cool blue-violet (265 deg)
            self.assertLess(
                abs(okp.shortest_hue_delta(shadow_h, okp.COOL_BLUE_VIOLET_HUE_DEG)),
                abs(okp.shortest_hue_delta(base_h, okp.COOL_BLUE_VIOLET_HUE_DEG)),
                f'shadow did not shift cooler for {base_hex}: base={base_h}, sh={shadow_h}',
            )

    def test_generate_semantic_palette_feeds_dpa_spec(self):
        pal = okp.generate_semantic_palette({'leaf': '#3B8C4A', 'wood': '#8B5A2B'}, steps=5)
        self.assertEqual(len(pal), 10)
        self.assertEqual(pal['leaf_base'], '#3B8C4A')
        self.assertEqual(pal['wood_base'], '#8B5A2B')
        spec = {
            'version': 1,
            'kind': 'draw',
            'size': [8, 8],
            'palette': pal,
            'operations': [
                {'op': 'rect', 'x': 0, 'y': 0, 'w': 8, 'h': 8, 'color': 'wood_shadow'},
                {'op': 'rect', 'x': 2, 'y': 2, 'w': 4, 'h': 4, 'color': 'leaf_highlight'},
            ],
        }
        img = render(spec)
        self.assertEqual(img.size, (8, 8))
        self.assertEqual(img.getpixel((3, 3))[:3], okp.parse_hex_rgb(pal['leaf_highlight']))

    def test_swap_palette_ramp_p_mode_and_rgba(self):
        src_ramp = okp.generate_ramp('#3B8C4A', steps=5)
        dst_ramp = okp.generate_ramp('#B84A9E', steps=5)
        untouched = (20, 30, 40)

        # 1) RGBA mode: preserves alpha and untouched pixels
        rgba_img = Image.new('RGBA', (7, 2), (0, 0, 0, 0))
        for i, hx in enumerate(src_ramp):
            rgba_img.putpixel((i, 0), (*okp.parse_hex_rgb(hx), 255))
            rgba_img.putpixel((i, 1), (*okp.parse_hex_rgb(hx), 128))
        rgba_img.putpixel((5, 0), (*untouched, 255))
        # (6, 0) remains transparent (0, 0, 0, 0)

        swapped_rgba = okp.swap_palette_ramp(rgba_img, src_ramp, dst_ramp)
        self.assertEqual(swapped_rgba.mode, 'RGBA')
        for i, hx in enumerate(dst_ramp):
            self.assertEqual(swapped_rgba.getpixel((i, 0)), (*okp.parse_hex_rgb(hx), 255))
            self.assertEqual(swapped_rgba.getpixel((i, 1)), (*okp.parse_hex_rgb(hx), 128))
        self.assertEqual(swapped_rgba.getpixel((5, 0)), (*untouched, 255))
        self.assertEqual(swapped_rgba.getpixel((6, 0)), (0, 0, 0, 0))

        # 2) P mode (indexed): O(256) palette table swap preserving transparency index
        p_img = Image.new('P', (6, 1))
        pal_flat = [0] * 768
        for i, hx in enumerate(src_ramp):
            pal_flat[i * 3 : i * 3 + 3] = list(okp.parse_hex_rgb(hx))
        pal_flat[5 * 3 : 5 * 3 + 3] = list(untouched)
        p_img.putpalette(pal_flat)
        p_img.info['transparency'] = 5
        for i in range(6):
            p_img.putpixel((i, 0), i)

        swapped_p = okp.swap_palette_ramp(p_img, src_ramp, dst_ramp)
        self.assertEqual(swapped_p.mode, 'P')
        self.assertEqual(swapped_p.info.get('transparency'), 5)
        converted = swapped_p.convert('RGB')
        for i, hx in enumerate(dst_ramp):
            self.assertEqual(converted.getpixel((i, 0)), okp.parse_hex_rgb(hx))
        self.assertEqual(converted.getpixel((5, 0)), untouched)

    def _make_butterfly_scene(self) -> tuple[Image.Image, Image.Image, list[tuple[int, int]]]:
        """64x64 scene: rich 64-color forest gradient + dark butterfly + 4px bright white spots."""
        w, h = 64, 64
        img = Image.new('RGBA', (w, h), (0, 0, 0, 0))
        mask = Image.new('L', (w, h), 0)

        # Rich background gradient with many distinct green/teal/blue hues
        for y in range(h):
            for x in range(w):
                r = 18 + (x // 2)
                g = 52 + (y // 2) * 2
                b = 44 + ((x + y) // 4) * 2
                img.putpixel((x, y), (r, g, b, 255))

        # Leave top-left 2x2 transparent to verify alpha preservation
        for y in range(2):
            for x in range(2):
                img.putpixel((x, y), (0, 0, 0, 0))

        # Dark indigo butterfly wings (small foreground silhouette)
        for y in range(24, 40):
            for x in range(24, 40):
                img.putpixel((x, y), (26, 22, 58, 255))
                mask.putpixel((x, y), 255)

        # 4 tiny 1px white wing spots (< 0.1% of canvas!)
        spots = [(28, 29), (35, 29), (29, 34), (34, 34)]
        for sx, sy in spots:
            img.putpixel((sx, sy), (255, 255, 255, 255))
            mask.putpixel((sx, sy), 255)

        return img, mask, spots

    def test_quantize_preserves_butterfly_white_spots_under_16_colors(self):
        img, mask, spots = self._make_butterfly_scene()

        # 1) With fg_mask + fg_weight=8.0 (no explicit protected_colors)
        q_masked = okp.quantize_with_foreground_protection(
            img, max_colors=16, fg_mask=mask, fg_weight=8.0
        )
        q_masked_2 = okp.quantize_with_foreground_protection(
            img, max_colors=16, fg_mask=mask, fg_weight=8.0
        )
        self.assertEqual(q_masked.tobytes(), q_masked_2.tobytes())

        used_colors = {
            q_masked.getpixel((x, y))[:3]
            for y in range(64)
            for x in range(64)
            if q_masked.getpixel((x, y))[3] > 0
        }
        self.assertLessEqual(len(used_colors), 16)
        # Transparent corner untouched
        self.assertEqual(q_masked.getpixel((0, 0)), (0, 0, 0, 0))
        # All 4 butterfly white spots remain bright white (L > 0.92, RGB >= 240)
        for sx, sy in spots:
            r, g, b, a = q_masked.getpixel((sx, sy))
            self.assertEqual(a, 255)
            self.assertGreaterEqual(min(r, g, b), 240, f'white spot swallowed at {(sx, sy)}: {(r, g, b)}')

        # 2) With explicit protected_colors=['#FFFFFF'] -> 100% exact #FFFFFF retention
        q_locked = okp.quantize_with_foreground_protection(
            img, max_colors=16, fg_mask=mask, fg_weight=8.0, protected_colors=['#FFFFFF']
        )
        locked_used = {
            q_locked.getpixel((x, y))[:3]
            for y in range(64)
            for x in range(64)
            if q_locked.getpixel((x, y))[3] > 0
        }
        self.assertLessEqual(len(locked_used), 16)
        for sx, sy in spots:
            self.assertEqual(q_locked.getpixel((sx, sy)), (255, 255, 255, 255))

        # 3) With fg_mask=None (auto contrast-saliency detection)
        q_auto = okp.quantize_with_foreground_protection(img, max_colors=16, fg_weight=8.0)
        auto_used = {
            q_auto.getpixel((x, y))[:3]
            for y in range(64)
            for x in range(64)
            if q_auto.getpixel((x, y))[3] > 0
        }
        self.assertLessEqual(len(auto_used), 16)
        for sx, sy in spots:
            r, g, b, a = q_auto.getpixel((sx, sy))
            self.assertEqual(a, 255)
            self.assertGreaterEqual(min(r, g, b), 240, f'auto-saliency missed white spot: {(r, g, b)}')

    def test_cli_ramp_swap_quantize(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # CLI: ramp
            ramp_proc = subprocess.run(
                [
                    sys.executable,
                    '-B',
                    str(RECIPES_DIR / 'oklab_palette.py'),
                    'ramp',
                    '--base',
                    '#3B8C4A',
                    '--steps',
                    '5',
                ],
                capture_output=True,
                text=True,
                check=True,
            )
            ramp_data = json.loads(ramp_proc.stdout)
            self.assertEqual(len(ramp_data['ramp']), 5)
            self.assertEqual(ramp_data['ramp'][2], '#3B8C4A')

            # CLI: swap
            src_ramp = ramp_data['ramp']
            dst_ramp = okp.generate_ramp('#D05A30', steps=5)
            in_png = root / 'in.png'
            out_swap = root / 'swapped.png'
            im = Image.new('RGBA', (5, 1))
            for i, hx in enumerate(src_ramp):
                im.putpixel((i, 0), (*okp.parse_hex_rgb(hx), 255))
            im.save(in_png)

            swap_proc = subprocess.run(
                [
                    sys.executable,
                    '-B',
                    str(RECIPES_DIR / 'oklab_palette.py'),
                    'swap',
                    '--in',
                    str(in_png),
                    '--out',
                    str(out_swap),
                    '--src',
                    ','.join(src_ramp),
                    '--dst',
                    ','.join(dst_ramp),
                ],
                capture_output=True,
                text=True,
                check=True,
            )
            swap_data = json.loads(swap_proc.stdout)
            self.assertEqual(swap_data['swapped_colors'], 5)
            with Image.open(out_swap) as sw:
                self.assertEqual(sw.getpixel((2, 0))[:3], okp.parse_hex_rgb('#D05A30'))

            # CLI: quantize
            scene, mask, spots = self._make_butterfly_scene()
            scene_png = root / 'scene.png'
            mask_png = root / 'mask.png'
            out_q = root / 'quantized.png'
            scene.save(scene_png)
            mask.save(mask_png)

            q_proc = subprocess.run(
                [
                    sys.executable,
                    '-B',
                    str(RECIPES_DIR / 'oklab_palette.py'),
                    'quantize',
                    '--in',
                    str(scene_png),
                    '--out',
                    str(out_q),
                    '--max-colors',
                    '16',
                    '--fg-mask',
                    str(mask_png),
                    '--protect',
                    '#FFFFFF',
                ],
                capture_output=True,
                text=True,
                check=True,
            )
            q_data = json.loads(q_proc.stdout)
            self.assertLessEqual(q_data['output_colors'], 16)
            self.assertIn('#FFFFFF', q_data['palette'])


if __name__ == '__main__':
    unittest.main()
