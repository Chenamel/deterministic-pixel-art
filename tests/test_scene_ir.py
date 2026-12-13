"""Unit tests for recipes/scene_ir.py (M3 Declarative Semantic Anchor IR)."""
from __future__ import annotations

import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT / 'src') not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / 'src'))
if str(REPO_ROOT / 'recipes') not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / 'recipes'))

from pixelart.core import PixelArtError
from pixelart.spec import render as render_v1
from pixelart.toolkit import compile_state_set

import scene_ir


def _house_ir(*, roof_dx: int = 0, roof_dy: int = 0) -> dict:
    return {
        'version': 1,
        'kind': 'scene-ir',
        'size': [32, 32],
        'palette': {
            'O': '#181425',
            'R': '#B83B5E',
            'R2': '#8A2846',
            'W': '#E8D5B7',
            'D': '#6B4423',
            'G': '#6EC6FF',
            'Y': '#FFE066',
        },
        'parts': [
            {
                'name': 'roof',
                'shape': 'polygon',
                'points': [
                    [4 + roof_dx, 14 + roof_dy],
                    [16 + roof_dx, 4 + roof_dy],
                    [28 + roof_dx, 14 + roof_dy],
                ],
                'fill': 'R',
                'outline': 'O',
            },
            {
                'name': 'tiles',
                'shape': 'checker',
                'w': 32,
                'h': 32,
                'fill': 'R2',
                'step': 2,
                'clip_to': '@roof.interior',
            },
            {
                'name': 'wall',
                'shape': 'rect',
                'w': 18,
                'h': 12,
                'anchor': 'tc',
                'attach_to': 'roof.bc + [0, 1]',
                'fill': 'W',
                'outline': 'O',
            },
            {
                'name': 'door',
                'shape': 'rect',
                'w': 6,
                'h': 7,
                'anchor': 'bc',
                'attach_to': 'wall.bc',
                'fill': 'D',
                'outline': 'O',
            },
            {
                'name': 'window',
                'shape': 'rect',
                'w': 4,
                'h': 4,
                'anchor': 'ml',
                'attach_to': 'wall.ml + [2, -2]',
                'fill': 'G',
                'outline': 'O',
            },
        ],
        'variants': {
            'day': {},
            'night': {
                'palette': {'R': '#5A1F38', 'R2': '#3B1226', 'W': '#7A7065'},
                'parts': {'window': {'fill': 'Y'}},
            },
        },
    }


class SceneIRTests(unittest.TestCase):
    def test_all_six_shapes_and_v1_render_compatibility(self):
        ir = {
            'version': 1,
            'kind': 'scene-ir',
            'size': [24, 24],
            'palette': {
                'O': '#111111',
                'A': '#3366CC',
                'B': '#CC6633',
                'C': '#44AA66',
                'D': '#EECC33',
            },
            'parts': [
                {'name': 'bg_box', 'shape': 'rect', 'x': 2, 'y': 2, 'w': 20, 'h': 20, 'fill': 'A', 'outline': 'O'},
                {'name': 'orb', 'shape': 'ellipse', 'x': 6, 'y': 4, 'w': 12, 'h': 8, 'fill': 'B', 'outline': 'O'},
                {'name': 'tri', 'shape': 'polygon', 'points': [[4, 20], [12, 13], [20, 20]], 'fill': 'C', 'outline': 'O'},
                {'name': 'beam', 'shape': 'line', 'points': [[4, 12], [19, 12]], 'fill': 'D'},
                {'name': 'pat', 'shape': 'checker', 'w': 24, 'h': 24, 'fill': 'D', 'step': 2, 'clip_to': '@tri.interior'},
                {'name': 'rivets', 'shape': 'dots', 'points': [[4, 4], [19, 4], [4, 19], [19, 19]], 'fill': 'D'},
            ],
        }
        res = scene_ir.compile_scene_ir(ir)
        spec = res['spec']
        self.assertEqual(spec['version'], 1)
        self.assertEqual(spec['kind'], 'grid')
        rebuilt = render_v1(spec)
        self.assertEqual(rebuilt.size, (24, 24))
        self.assertEqual(rebuilt.tobytes(), res['image'].tobytes())
        # Verify all 9 anchors exist on every named part
        for pname in ('canvas', 'bg_box', 'orb', 'tri', 'beam', 'pat', 'rivets'):
            self.assertIn(pname, res['anchors'])
            self.assertEqual(set(res['anchors'][pname]['anchors'].keys()), set(scene_ir.ANCHOR_NAMES))

    def test_attach_to_follows_parent_movement_zero_detachment(self):
        base = scene_ir.compile_scene_ir(_house_ir(roof_dx=0, roof_dy=0))
        moved = scene_ir.compile_scene_ir(_house_ir(roof_dx=2, roof_dy=3))

        for part_name in ('roof', 'wall', 'door', 'window'):
            bx, by, bw, bh = base['anchors'][part_name]['bbox']
            mx, my, mw, mh = moved['anchors'][part_name]['bbox']
            self.assertEqual((bw, bh), (mw, mh), f'{part_name} size changed after parent move')
            self.assertEqual((mx - bx, my - by), (2, 3), f'{part_name} did not follow parent shift')

        # Verify wall.tc sits strictly at roof.bc + [0, 1]
        rbc = moved['anchors']['roof']['anchors']['bc']
        wtc = moved['anchors']['wall']['anchors']['tc']
        self.assertEqual(wtc, [rbc[0], rbc[1] + 1])

    def test_clip_to_interior_prevents_leakage_and_preserves_outline(self):
        res = scene_ir.compile_scene_ir(_house_ir())
        img = res['image']
        tile_rgba = (0x8A, 0x28, 0x46, 255)
        outline_rgba = (0x18, 0x14, 0x25, 255)

        # Compute exact roof mask and its 1px interior by compiling roof alone
        roof_only = {
            'version': 1,
            'kind': 'scene-ir',
            'size': [32, 32],
            'palette': {'O': '#181425', 'R': '#B83B5E'},
            'parts': [_house_ir()['parts'][0]],
        }
        roof_img = scene_ir.compile_scene_ir(roof_only)['image']
        roof_outline_pts = {
            (x, y)
            for y in range(32)
            for x in range(32)
            if roof_img.getpixel((x, y)) == outline_rgba
        }
        roof_interior_pts = {
            (x, y)
            for y in range(32)
            for x in range(32)
            if roof_img.getpixel((x, y)) == (0xB8, 0x3B, 0x5E, 255)
        }

        tile_pts = {
            (x, y)
            for y in range(32)
            for x in range(32)
            if img.getpixel((x, y)) == tile_rgba
        }
        self.assertTrue(len(tile_pts) > 0, 'Expected visible tile pixels inside roof')
        # Zero tile pixels outside roof interior, zero tile pixels overwriting roof outline
        self.assertTrue(tile_pts <= roof_interior_pts)
        self.assertEqual(len(tile_pts & roof_outline_pts), 0)
        # Roof outline remains intact where wall does not cover it
        for pt in roof_outline_pts:
            self.assertEqual(img.getpixel(pt), outline_rgba)

    def test_mirror_symmetry_part_and_global(self):
        ir = {
            'version': 1,
            'kind': 'scene-ir',
            'size': [16, 16],
            'palette': {'O': '#111111', 'B': '#4488FF', 'E': '#FFCC00'},
            'parts': [
                {'name': 'body', 'shape': 'rect', 'x': 3, 'y': 2, 'w': 5, 'h': 12, 'fill': 'B', 'outline': 'O'},
                {'name': 'eye', 'shape': 'rect', 'x': 5, 'y': 5, 'w': 2, 'h': 2, 'fill': 'E'},
            ],
            'mirror': 'x',
        }
        res = scene_ir.compile_scene_ir(ir)
        img = res['image']
        for y in range(16):
            for x in range(8):
                self.assertEqual(img.getpixel((x, y)), img.getpixel((15 - x, y)))

        # Per-part mirror only
        ir2 = {
            'version': 1,
            'kind': 'scene-ir',
            'size': [16, 16],
            'palette': {'E': '#FFCC00'},
            'parts': [
                {'name': 'eyes', 'shape': 'rect', 'x': 3, 'y': 6, 'w': 2, 'h': 2, 'fill': 'E', 'mirror': 'x'},
            ],
        }
        img2 = scene_ir.compile_scene_ir(ir2)['image']
        self.assertEqual(img2.getpixel((3, 6)), (0xFF, 0xCC, 0x00, 255))
        self.assertEqual(img2.getpixel((12, 6)), (0xFF, 0xCC, 0x00, 255))

    def test_variants_grid_atlas_and_state_set(self):
        ir = _house_ir()

        # 1. grid variants
        gv = scene_ir.compile_variants(ir, output_format='grid')
        self.assertTrue(gv['silhouette_consistent'])
        self.assertEqual(set(gv['variants'].keys()), {'day', 'night'})
        day_img = render_v1(gv['variants']['day'])
        night_img = render_v1(gv['variants']['night'])
        self.assertNotEqual(day_img.tobytes(), night_img.tobytes())
        # 100% identical alpha silhouette
        self.assertEqual(day_img.getchannel('A').tobytes(), night_img.getchannel('A').tobytes())

        # 2. atlas variant
        av = scene_ir.compile_variants(ir, output_format='atlas')
        self.assertEqual(av['spec']['kind'], 'atlas')
        atlas_img = render_v1(av['spec'])
        self.assertEqual(atlas_img.size, (64, 32))

        # 3. state-set variant compiles cleanly through pixelart.toolkit.compile_state_set
        sv = scene_ir.compile_variants(ir, output_format='state-set')
        self.assertEqual(sv['spec']['kind'], 'state-set')
        _, ss_images, _ = compile_state_set(sv['spec'])
        self.assertEqual(ss_images['day'].tobytes(), day_img.tobytes())
        self.assertEqual(ss_images['night'].tobytes(), night_img.tobytes())

    def test_pdl_parser_and_token_compression_vs_grid(self):
        import textwrap
        pdl = textwrap.dedent("""
            # Compact 32x32 cottage in PDL
            SIZE 32 32
            PAL O=#181425 R=#B83B5E R2=#8A2846 W=#E8D5B7 D=#6B4423 G=#6EC6FF Y=#FFE066
            PART roof polygon 4,14 16,4 28,14 fill=R outline=O
            PART tiles checker fill=R2 step=2 clip=@roof.interior
            PART wall rect 18 12 at=roof.bc+0,1 anchor=tc fill=W outline=O
            PART door rect 6 7 at=wall.bc anchor=bc fill=D outline=O
            PART window rect 4 4 at=wall.ml+2,-2 anchor=ml fill=G outline=O
            VARIANT day
            VARIANT night pal.R=#5A1F38 pal.R2=#3B1226 pal.W=#7A7065 part.window.fill=Y
        """).strip()

        ir_from_pdl = scene_ir.load_ir(pdl, fmt='pdl')
        day_pdl = scene_ir.compile_scene_ir(ir_from_pdl, variant='day')
        day_json = scene_ir.compile_scene_ir(_house_ir(), variant='day')
        self.assertEqual(day_pdl['image'].tobytes(), day_json['image'].tobytes())

        # Verify compression vs compiled 2-variant JSON v1 grid specs
        both_variants = scene_ir.compile_variants(ir_from_pdl, output_format='grid')
        grid_text = json.dumps(both_variants['variants'], separators=(',', ':'))
        ratio = len(grid_text) / len(pdl)
        self.assertGreater(ratio, 5.0, f'Expected PDL to compress 5x+ vs 2-variant grid JSON (ratio={ratio:.2f}x)')

    def test_cli_compile_stdin_and_render(self):
        pdl = "SIZE 12 12\nPAL O=#111111 F=#44AA88\nPART box rect 2 2 8 8 fill=F outline=O\n"
        with tempfile.TemporaryDirectory() as tmp:
            out_json = Path(tmp) / 'box.json'
            out_png = Path(tmp) / 'box.png'

            with patch.object(sys, 'stdin', io.StringIO(pdl)):
                rc = scene_ir.main(['compile', '--stdin', '--out', str(out_json)])
            self.assertEqual(rc, 0)
            spec = json.loads(out_json.read_text(encoding='utf-8'))
            self.assertEqual(render_v1(spec).size, (12, 12))

            with patch.object(sys, 'stdin', io.StringIO(pdl)):
                rc2 = scene_ir.main(['render', '--stdin', '--out', str(out_png)])
            self.assertEqual(rc2, 0)
            self.assertTrue(out_png.is_file())

    def test_invalid_attach_or_clip_raises_pixelart_error(self):
        bad_attach = {
            'version': 1,
            'kind': 'scene-ir',
            'size': [16, 16],
            'palette': {'A': '#FFFFFF'},
            'parts': [{'name': 'x', 'shape': 'rect', 'w': 4, 'h': 4, 'attach_to': 'missing.c', 'fill': 'A'}],
        }
        with self.assertRaises(PixelArtError):
            scene_ir.compile_scene_ir(bad_attach)

        bad_clip = {
            'version': 1,
            'kind': 'scene-ir',
            'size': [16, 16],
            'palette': {'A': '#FFFFFF'},
            'parts': [{'name': 'x', 'shape': 'rect', 'w': 4, 'h': 4, 'clip_to': '@nope', 'fill': 'A'}],
        }
        with self.assertRaises(PixelArtError):
            scene_ir.compile_scene_ir(bad_clip)


if __name__ == '__main__':
    unittest.main()
