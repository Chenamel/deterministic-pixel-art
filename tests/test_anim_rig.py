"""Unit tests for `recipes/anim_rig.py` (Fast RotSprite, CleanEdge, Rig, Verlet, Smear, Aseprite interop)."""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

from collections import deque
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

import anim_rig as ar
import animation_export as anim_exp
import export_aseprite as ase


def _unique_rgba(img: Image.Image) -> set[tuple[int, int, int, int]]:
    rgba = img.convert('RGBA')
    raw = rgba.tobytes()
    return {
        (raw[i], raw[i + 1], raw[i + 2], raw[i + 3])
        for i in range(0, len(raw), 4)
    }


def _count_connected_components_8(img: Image.Image) -> int:
    rgba = img.convert('RGBA')
    w, h = rgba.size
    px = rgba.load()
    opaque = {
        (x, y) for y in range(h) for x in range(w) if px[x, y][3] > 0
    }
    visited: set[tuple[int, int]] = set()
    components = 0
    for pt in opaque:
        if pt in visited:
            continue
        components += 1
        q = deque([pt])
        visited.add(pt)
        while q:
            cx, cy = q.popleft()
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    if dx == 0 and dy == 0:
                        continue
                    nb = (cx + dx, cy + dy)
                    if nb in opaque and nb not in visited:
                        visited.add(nb)
                        q.append(nb)
    return components


class TestPixelPerfectRotation(unittest.TestCase):
    def _make_sword_sprite(self) -> Image.Image:
        pal = {
            '.': None,
            'K': (20, 22, 32, 255),
            'H': (220, 232, 248, 255),
            'S': (155, 168, 190, 255),
            'G': (236, 192, 64, 255),
        }
        rows = [
            '...KK...',
            '..KHHK..',
            '..KHSK..',
            '..KHSK..',
            '..KHSK..',
            '..KHSK..',
            '..KHSK..',
            'KKGGGGKK',
            'KGGGGGGK',
            '...KK...',
            '...KK...',
        ]
        return ar._sprite_from_rows(rows, pal)

    def test_rotsprite_and_clean_edge_palette_alpha_and_determinism(self):
        sprite = self._make_sword_sprite()
        allowed_colors = _unique_rgba(sprite) | {ar.TRANSPARENT}

        for fn_name, fn in (
            ('rotsprite', ar.rotate_fast_rotsprite),
            ('clean_edge', ar.rotate_clean_edge),
        ):
            for angle in (15, 30, 45, 90, 135, 180, 270):
                with self.subTest(kernel=fn_name, angle=angle):
                    out1 = fn(sprite, angle)
                    out2 = fn(sprite, angle)

                    # Byte-for-byte determinism
                    self.assertEqual(out1.size, out2.size)
                    self.assertEqual(out1.tobytes(), out2.tobytes())

                    # Strictly subset of original palette & binary alpha only
                    colors = _unique_rgba(out1)
                    self.assertTrue(
                        colors.issubset(allowed_colors),
                        f'{fn_name}@{angle} introduced off-palette colors: {colors - allowed_colors}',
                    )
                    for r, g, b, a in colors:
                        self.assertIn(a, (0, 255))

                    # Must remain non-empty
                    self.assertIsNotNone(out1.getchannel('A').getbbox())

    def test_cardinal_90_four_times_lossless(self):
        sprite = self._make_sword_sprite()
        for fn in (ar.rotate_fast_rotsprite, ar.rotate_clean_edge):
            cur = sprite
            for _ in range(4):
                cur = fn(cur, 90)
            self.assertEqual(cur.size, sprite.size)
            self.assertEqual(cur.tobytes(), sprite.tobytes())

    def test_rotsprite_thin_line_no_break(self):
        # 1px horizontal line across a 16x16 canvas
        line_img = Image.new('RGBA', (16, 16), ar.TRANSPARENT)
        for x in range(2, 14):
            line_img.putpixel((x, 8), (240, 240, 255, 255))

        for angle in (15, 30, 45, 90):
            with self.subTest(angle=angle):
                rotated = ar.rotate_fast_rotsprite(line_img, angle)
                self.assertEqual(
                    _count_connected_components_8(rotated),
                    1,
                    f'1px line broke into multiple components at {angle} deg',
                )

    def test_clean_edge_outline_priority_protection(self):
        # 10x10 square with 1px dark outline and bright interior
        img = Image.new('RGBA', (10, 10), ar.TRANSPARENT)
        outline = (16, 16, 24, 255)
        fill = (240, 210, 80, 255)
        for y in range(1, 9):
            for x in range(1, 9):
                is_edge = x in (1, 8) or y in (1, 8)
                img.putpixel((x, y), outline if is_edge else fill)

        rot = ar.rotate_clean_edge(img, 30, highest_color=outline)
        colors = _unique_rgba(rot)
        self.assertIn(outline, colors)
        self.assertIn(fill, colors)
        self.assertTrue(colors.issubset({outline, fill, ar.TRANSPARENT}))


class TestRigAnimationAndInterop(unittest.TestCase):
    def test_knight_rig_determinism_smear_and_verlet(self):
        rig1, kfs1, durs1, actions1 = ar.build_knight_idle_slash('rotsprite')
        rig2, kfs2, durs2, actions2 = ar.build_knight_idle_slash('rotsprite')

        frames1 = rig1.render_frames(kfs1, len(durs1))
        frames2 = rig2.render_frames(kfs2, len(durs2))

        self.assertEqual(len(frames1), 10)
        for idx, (f1, f2) in enumerate(zip(frames1, frames2)):
            self.assertEqual(f1.size, (48, 48))
            self.assertEqual(f1.tobytes(), f2.tobytes(), f'frame {idx} non-deterministic')
            # Binary alpha check
            for _, _, _, a in _unique_rgba(f1):
                self.assertIn(a, (0, 255))

        # Verify automatic Smear Frame fired on frame 6 (rapid sword swing)
        rig_no_smear, kfs_ns, durs_ns, _ = ar.build_knight_idle_slash('rotsprite')
        rig_no_smear.bones['sword'].smear = None
        frames_no_smear = rig_no_smear.render_frames(kfs_ns, len(durs_ns))

        # Frame 0 (idle) should be identical with or without smear
        self.assertEqual(frames1[0].tobytes(), frames_no_smear[0].tobytes())
        # Frame 6 (slash impact) must differ and contain extra smear pixels
        self.assertNotEqual(frames1[6].tobytes(), frames_no_smear[6].tobytes())
        opaque_with = sum(1 for a in frames1[6].getchannel('A').tobytes() if a > 0)
        opaque_without = sum(1 for a in frames_no_smear[6].getchannel('A').tobytes() if a > 0)
        self.assertGreater(opaque_with, opaque_without)

        # Verify Verlet cape moves between idle frame 0 and slash frame 7
        cape_color = (196, 48, 56, 255)
        cape_pts_0 = {
            (x, y)
            for y in range(48)
            for x in range(48)
            if frames1[0].getpixel((x, y)) == cape_color
        }
        cape_pts_7 = {
            (x, y)
            for y in range(48)
            for x in range(48)
            if frames1[7].getpixel((x, y)) == cape_color
        }
        self.assertTrue(len(cape_pts_0) > 0 and len(cape_pts_7) > 0)
        self.assertNotEqual(cape_pts_0, cape_pts_7)

    def test_export_compatible_with_aseprite_and_animation_export(self):
        rig, kfs, durs, actions = ar.build_knight_idle_slash('clean_edge')
        frames = rig.render_frames(kfs, len(durs))

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            rig_out = tmp_path / 'knight_rig'
            report = ar.export_rig_animation(frames, durs, actions, rig_out)
            anim_json = Path(report['animation_json'])
            self.assertTrue(anim_json.is_file())

            # 1. Direct lossless pack & round-trip via recipes/export_aseprite.py
            ase_path = tmp_path / 'knight.aseprite'
            ase_report = ase.export_from_animation(
                anim_json, ase_path, layer_name='Knight', verify=True
            )
            self.assertTrue(ase_report['verified'])
            self.assertEqual(ase_report['frames'], len(frames))
            self.assertEqual(ase_report['tags'], 2)

            parsed = ase.inspect_aseprite(ase_path, include_images=True)
            self.assertEqual([t['name'] for t in parsed['tags']], ['idle', 'slash'])
            self.assertEqual(parsed['tags'][0]['from_frame'], 0)
            self.assertEqual(parsed['tags'][0]['to_frame'], 3)
            self.assertEqual(parsed['tags'][1]['from_frame'], 4)
            self.assertEqual(parsed['tags'][1]['to_frame'], 9)

            for i, expected_img in enumerate(frames):
                actual_img = parsed['frames'][i]['composite_image']
                self.assertEqual(
                    actual_img.tobytes(),
                    expected_img.tobytes(),
                    f'Aseprite round-trip pixel mismatch on frame {i}',
                )
                self.assertEqual(parsed['frames'][i]['duration_ms'], durs[i])

            # 2. Direct compatibility with recipes/animation_export.py
            exp_out = tmp_path / 'anim_export_out'
            exp_files = anim_exp.export(anim_json, exp_out)
            self.assertIn('animation.json', exp_files)
            self.assertIn('report.json', exp_files)

    def test_cli_demo_end_to_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / 'cli_knight'
            ase_file = Path(tmp) / 'cli_knight.aseprite'
            proc = subprocess.run(
                [
                    sys.executable,
                    '-B',
                    str(RECIPES_DIR / 'anim_rig.py'),
                    '--demo',
                    'knight_idle_slash',
                    '--out-dir',
                    str(out_dir),
                    '--aseprite',
                    str(ase_file),
                ],
                capture_output=True,
                text=True,
                check=True,
            )
            payload = json.loads(proc.stdout)
            self.assertEqual(payload['frame_count'], 10)
            self.assertTrue(ase_file.is_file())
            self.assertTrue(payload['aseprite']['verified'])


if __name__ == '__main__':
    unittest.main()
