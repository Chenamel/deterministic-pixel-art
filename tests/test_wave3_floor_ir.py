"""Wave 3-B unit tests: pixel_repair, scene_ir, and explore upgrades."""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import unittest
from unittest.mock import patch

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / 'src'
RECIPES_DIR = REPO_ROOT / 'recipes'
for _p in (SRC_DIR, RECIPES_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from pixelart.core import PixelArtError
from pixelart.spec import render as render_v1

import explore
import oklab_palette
import pixel_repair
import scene_ir


class _FakeTTYStream:
    def __init__(self, *, is_tty: bool, encoding: str) -> None:
        self._is_tty = is_tty
        self.encoding = encoding
        self.reconfigured_to: list[str] = []

    def isatty(self) -> bool:
        return self._is_tty

    def reconfigure(self, *, encoding: str) -> None:
        self.reconfigured_to.append(encoding)
        self.encoding = encoding


class PixelRepairWave3Tests(unittest.TestCase):
    def test_p1_2_tty_utf8_and_gbk_half_block_fallback(self):
        tty_gbk = _FakeTTYStream(is_tty=True, encoding='gbk')
        pipe_gbk = _FakeTTYStream(is_tty=False, encoding='gbk')
        with patch.object(sys, 'stdout', tty_gbk), patch.object(sys, 'stderr', pipe_gbk):
            pixel_repair._configure_streams()
        # Interactive TTY is never forcibly reconfigured; non-TTY pipe is forced to UTF-8
        self.assertEqual(tty_gbk.reconfigured_to, [])
        self.assertEqual(pipe_gbk.reconfigured_to, ['utf-8'])

        # Tall image (>32px) would auto-select half-block, but GBK TTY must degrade to ASCII
        tall = Image.new('RGBA', (8, 36), (0, 0, 0, 0))
        for y in range(4, 32):
            for x in range(2, 6):
                tall.putpixel((x, y), (40, 80, 120, 255))
        with patch.object(sys, 'stdout', _FakeTTYStream(is_tty=True, encoding='gbk')):
            txt = pixel_repair.render_text_view(tall)
        self.assertIn('(mode=ascii)', txt)
        self.assertFalse(any(ch in txt for ch in ('▀', '▄', '█')))

    def test_p1_6_max_pixels_guard_and_allow_large(self):
        self.assertEqual(pixel_repair.MAX_PIXELS, 4_194_304)
        huge = Image.new('RGBA', (4096, 1025), (0, 0, 0, 0))  # 4,198,400 > MAX_PIXELS
        with self.assertRaises(ValueError):
            pixel_repair.diagnose_image(huge)
        with self.assertRaises(ValueError):
            pixel_repair.repair_image(huge, rules=[])
        with self.assertRaises(ValueError):
            pixel_repair.render_text_view(huge, roi=(0, 0, 4, 4))

        # Explicit allow_large=True succeeds cleanly
        view = pixel_repair.render_text_view(huge, roi=(0, 0, 4, 4), allow_large=True)
        self.assertIn('roi=[0,0,4,4]', view)

        # CLI blocks without --allow-large and allows with --allow-large
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / 'huge.png'
            huge.save(p)
            err_buf = io.StringIO()
            with patch.object(sys, 'stderr', err_buf):
                rc_block = pixel_repair.main([str(p), '--text-view', '--roi', '0,0,4,4'])
            self.assertEqual(rc_block, 2)
            self.assertIn('MAX_PIXELS', err_buf.getvalue())

            out_buf = io.StringIO()
            with patch.object(sys, 'stdout', out_buf):
                rc_ok = pixel_repair.main([str(p), '--text-view', '--roi', '0,0,4,4', '--allow-large'])
            self.assertEqual(rc_ok, 0)
            self.assertIn('roi=[0,0,4,4]', out_buf.getvalue())

    def test_analyze_value_regression_brightening_and_topology_split(self):
        before = Image.new('RGBA', (12, 12), (0, 0, 0, 0))
        dark = (20, 22, 30, 255)      # OKLab L < 0.35
        mid = (110, 120, 130, 255)    # 0.35 <= L < 0.72
        light = (230, 235, 240, 255)  # L >= 0.72

        # Single connected 8x4 bar with alternating dark/mid/light columns
        for y in range(4, 8):
            for x in range(2, 10):
                col = dark if x < 5 else (mid if x < 8 else light)
                before.putpixel((x, y), col)

        # 1) One-sided brightening collapse: brighten all 12 dark pixels to light
        washed = before.copy()
        for y in range(4, 8):
            for x in range(2, 5):
                washed.putpixel((x, y), light)

        reg = pixel_repair.analyze_value_regression(before, washed)
        self.assertEqual(reg['before']['buckets']['dark'], 12)
        self.assertEqual(reg['after']['buckets']['dark'], 0)
        self.assertGreaterEqual(reg['changed'], 8)
        self.assertGreaterEqual(reg['brightened_ratio'], 0.80)
        self.assertIn('ONE_SIDED_BRIGHTENING_COLLAPSE', reg['issue_codes'])
        self.assertNotIn('TOPOLOGY_SPLIT', reg['issue_codes'])

        # 2) Topology split: erase vertical bridge at x=5 so 1 component splits into 2
        split = before.copy()
        for y in range(4, 8):
            split.putpixel((5, y), (0, 0, 0, 0))
        reg_split = pixel_repair.analyze_value_regression(before, split, roi=(1, 3, 10, 6))
        self.assertEqual(reg_split['c8_before'], 1)
        self.assertEqual(reg_split['c8_after'], 2)
        topo_issues = [it for it in reg_split['issues'] if it['code'] == 'TOPOLOGY_SPLIT']
        self.assertEqual(len(topo_issues), 1)
        self.assertEqual(topo_issues[0]['severity'], 'error')

    def test_render_text_view_value_mode_and_roi_zoom(self):
        img = Image.new('RGBA', (40, 40), (0, 0, 0, 0))
        ramp_cols = [
            (15, 15, 20, 255),
            (55, 55, 65, 255),
            (105, 105, 115, 255),
            (155, 155, 165, 255),
            (205, 205, 215, 255),
            (245, 245, 250, 255),
        ]
        for y in range(4, 36):
            for x in range(4, 36):
                band = min(5, (x - 4) * 6 // 32)
                img.putpixel((x, y), ramp_cols[band])

        # >32px auto-downsamples 2x2 in value mode and preserves all 6 tiers
        val_view = pixel_repair.render_text_view(img, mode='value')
        self.assertIn('(mode=value 2x2)', val_view)
        for ch in ('.', '-', '=', '+', '#', '@'):
            self.assertIn(ch, val_view)

        # ROI renders 1:1 zoomed view with exact ROI header
        roi_view = pixel_repair.render_text_view(img, mode='value', roi=(8, 8, 8, 6))
        self.assertIn('(mode=value 1:1) roi=[8,8,8,6]', roi_view)
        self.assertIn(' 8| ', roi_view)
        self.assertIn('13| ', roi_view)


class SceneIRWave3Tests(unittest.TestCase):
    def test_p1_3a_pdl_comment_preserves_hex_colors(self):
        pdl = textwrap.dedent("""
            # Full-line comment
            SIZE 12 12 # canvas dimensions
            BG #112233 # dark sky background
            PAL O=#181425 F=#AABBCC # palette comment
            PART box rect 2 2 8 8 fill=F outline=O # main box
        """).strip()
        ir = scene_ir.load_ir(pdl, fmt='pdl')
        self.assertEqual(ir['background'], '#112233')
        self.assertEqual(ir['palette']['O'], '#181425')
        self.assertEqual(ir['palette']['F'], '#AABBCC')
        compiled = scene_ir.compile_scene_ir(ir)
        self.assertEqual(compiled['image'].getpixel((0, 0)), (0x11, 0x22, 0x33, 255))

    def test_p1_3b_z_order_decoupled_from_anchor_and_cycle_error(self):
        # Shadow has z=-1 and attaches to body (z=0) declared after it
        ir = {
            'version': 1,
            'kind': 'scene-ir',
            'size': [20, 20],
            'palette': {'S': '#202030', 'B': '#66CC88'},
            'parts': [
                {
                    'name': 'shadow',
                    'shape': 'rect',
                    'w': 10,
                    'h': 4,
                    'anchor': 'c',
                    'attach_to': 'body.bc',
                    'fill': 'S',
                    'z': -1,
                },
                {
                    'name': 'body',
                    'shape': 'rect',
                    'x': 6,
                    'y': 4,
                    'w': 8,
                    'h': 8,
                    'fill': 'B',
                    'z': 0,
                },
            ],
        }
        res = scene_ir.compile_scene_ir(ir)
        img = res['image']
        # Body bottom-center is at (9, 11); body (z=0) must draw ON TOP of shadow (z=-1)
        self.assertEqual(img.getpixel((9, 11)), (0x66, 0xCC, 0x88, 255))
        # Shadow extends below body at y=12..13
        self.assertEqual(img.getpixel((9, 12)), (0x20, 0x20, 0x30, 255))

        # Cyclic attach_to raises explicit PixelArtError
        cyclic = {
            'version': 1,
            'kind': 'scene-ir',
            'size': [16, 16],
            'palette': {'A': '#FFFFFF'},
            'parts': [
                {'name': 'a', 'shape': 'rect', 'w': 4, 'h': 4, 'attach_to': 'b.c', 'fill': 'A'},
                {'name': 'b', 'shape': 'rect', 'w': 4, 'h': 4, 'attach_to': 'a.c', 'fill': 'A'},
            ],
        }
        with self.assertRaises(PixelArtError) as ctx:
            scene_ir.compile_scene_ir(cyclic)
        self.assertIn('cyclic', str(ctx.exception).lower())

    def test_p2_11_and_p1_4_validation_extreme_polygon_and_integer_raster(self):
        # Invalid outline_neighborhood
        bad_nb = {
            'version': 1,
            'kind': 'scene-ir',
            'size': [12, 12],
            'palette': {'O': '#111111', 'F': '#44AA88'},
            'parts': [{
                'name': 'box',
                'shape': 'rect',
                'x': 2,
                'y': 2,
                'w': 8,
                'h': 8,
                'fill': 'F',
                'outline': 'O',
                'outline_neighborhood': 6,
            }],
        }
        with self.assertRaises(PixelArtError):
            scene_ir.compile_scene_ir(bad_nb)

        # Extreme out-of-bounds polygon must clip cleanly without memory blowup
        huge_poly = {
            'version': 1,
            'kind': 'scene-ir',
            'size': [16, 16],
            'palette': {'F': '#336699'},
            'parts': [{
                'name': 'giant',
                'shape': 'polygon',
                'points': [[-100000, -100000], [100000, -100000], [100000, 100000], [-100000, 100000]],
                'fill': 'F',
            }],
        }
        res = scene_ir.compile_scene_ir(huge_poly)
        self.assertEqual(res['anchors']['giant']['pixel_count'], 256)
        self.assertEqual(res['image'].getpixel((0, 0)), (0x33, 0x66, 0x99, 255))

        # Pure-integer Bresenham line check: diagonal (0,0)->(7,7) hits exact diagonal
        diag_ir = {
            'version': 1,
            'kind': 'scene-ir',
            'size': [8, 8],
            'palette': {'L': '#FF0000'},
            'parts': [{'name': 'diag', 'shape': 'line', 'points': [[0, 0], [7, 7]], 'fill': 'L'}],
        }
        diag_img = scene_ir.compile_scene_ir(diag_ir)['image']
        for i in range(8):
            self.assertEqual(diag_img.getpixel((i, i)), (255, 0, 0, 255))
        self.assertEqual(diag_img.getpixel((0, 1)), (0, 0, 0, 0))

    def test_pdl_ramp_directive_and_patch_subcommand(self):
        pdl = textwrap.dedent("""
            SIZE 16 16
            RAMP wood #8B5A2B steps=4
            PAL O=#181425 R=#B83B5E
            PART roof rect 2 2 12 4 fill=R outline=O
            PART wall rect 4 6 8 8 fill=wood_base outline=wood_shadow
        """).strip()
        ir = scene_ir.load_ir(pdl, fmt='pdl')
        expected_ramp = oklab_palette.generate_ramp('#8B5A2B', steps=4)
        self.assertEqual(ir['palette']['wood_shadow'], expected_ramp[0])
        self.assertEqual(ir['palette']['wood_dark'], expected_ramp[1])
        self.assertEqual(ir['palette']['wood_base'], expected_ramp[2])
        self.assertEqual(ir['palette']['wood_highlight'], expected_ramp[3])

        with tempfile.TemporaryDirectory() as tmp:
            pdl_path = Path(tmp) / 'a.pdl'
            out_json = Path(tmp) / 'patched.json'
            out_png = Path(tmp) / 'rendered.png'
            pdl_path.write_text(pdl, encoding='utf-8')

            out_buf = io.StringIO()
            with patch.object(sys, 'stdout', out_buf):
                rc = scene_ir.main([
                    'patch',
                    '--in', str(pdl_path),
                    '--ops', 'SET pal.R=#112233;SET part.roof.h=6',
                    '--out', str(out_json),
                    '--compact',
                ])
            self.assertEqual(rc, 0)
            spec = json.loads(out_json.read_text(encoding='utf-8'))
            img = render_v1(spec)
            # Patched roof now has height 6 (y=2..7) and interior fill #112233
            self.assertEqual(img.getpixel((3, 3)), (0x11, 0x22, 0x33, 255))

            # Render with --auto-repair, --text-view, --compact
            render_buf = io.StringIO()
            with patch.object(sys, 'stdout', render_buf):
                rc2 = scene_ir.main([
                    'render',
                    str(pdl_path),
                    '--out', str(out_png),
                    '--auto-repair', 'de-stray',
                    '--text-view',
                    '--compact',
                ])
            self.assertEqual(rc2, 0)
            self.assertTrue(out_png.is_file())
            lines = render_buf.getvalue().splitlines()
            first_json = json.loads(lines[0])
            self.assertEqual(first_json['auto_repair'], ['de-stray'])
            self.assertIn('# TEXT-VIEW 16x16', render_buf.getvalue())

    def test_directional_primitives_arrow_chevron_triangle(self):
        for shape in ('arrow', 'chevron', 'triangle'):
            for d in ('up', 'down', 'left', 'right'):
                pdl = f'SIZE 16 16\nPAL C=#44AAFF\nPART p {shape} 2 2 11 11 dir={d} fill=C\n'
                res = scene_ir.compile_scene_ir(scene_ir.load_ir(pdl, fmt='pdl'))
                self.assertGreater(res['anchors']['p']['pixel_count'], 8, f'{shape} {d} too sparse')

            # Missing dir must raise PixelArtError
            bad = {
                'version': 1,
                'kind': 'scene-ir',
                'size': [16, 16],
                'palette': {'C': '#44AAFF'},
                'parts': [{'name': 'p', 'shape': shape, 'x': 2, 'y': 2, 'w': 9, 'h': 9, 'fill': 'C'}],
            }
            with self.assertRaises(PixelArtError):
                scene_ir.compile_scene_ir(bad)

    def test_ui_button_states_and_pressed_margin_overflow(self):
        imgs = {}
        for st in ('normal', 'hover', 'pressed', 'disabled'):
            pdl = (
                'SIZE 24 16\n'
                'PAL O=#181425 B=#3B78C8\n'
                f'PART btn ui_button 2 2 20 12 state={st} press_dy=1 content_box=12,6 fill=B outline=O\n'
            )
            res = scene_ir.compile_scene_ir(scene_ir.load_ir(pdl, fmt='pdl'))
            imgs[st] = res['image']
            self.assertIn('content_box', res['anchors']['btn'])

        # All 4 states produce distinct visual renders
        self.assertEqual(len({im.tobytes() for im in imgs.values()}), 4)

        # Pressed state with content_box too tall for press_dy=1 triggers PRESSED_MARGIN_OVERFLOW
        overflow_pdl = (
            'SIZE 24 16\n'
            'PAL O=#181425 B=#3B78C8\n'
            'PART btn ui_button 2 2 20 10 state=pressed press_dy=1 content_box=12,8 fill=B outline=O\n'
        )
        with self.assertRaises(PixelArtError) as ctx:
            scene_ir.compile_scene_ir(scene_ir.load_ir(overflow_pdl, fmt='pdl'))
        self.assertIn('PRESSED_MARGIN_OVERFLOW', str(ctx.exception))


class ExploreWave3Tests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='explore_w3_')
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)

    def _run_cli(self, *args: str, stdin_text: str | None = None) -> subprocess.CompletedProcess[str]:
        env = dict(os.environ, PYTHONIOENCODING='utf-8')
        env['PYTHONPATH'] = str(SRC_DIR) + os.pathsep + str(RECIPES_DIR)
        return subprocess.run(
            [sys.executable, '-B', str(RECIPES_DIR / 'explore.py'), *args],
            cwd=self.folder,
            input=stdin_text,
            capture_output=True,
            text=True,
            encoding='utf-8',
            env=env,
            timeout=60,
        )

    def test_p0_3_grid_inline_stdin_and_powershell_hint(self):
        grid_json = json.dumps({'size': [20, 24], 'seed': [0, 1]})
        out_dir = self.folder / 'stdin_run'
        res = self._run_cli(
            '--preset', 'slime',
            '--grid-inline', '-',
            '--out-dir', str(out_dir),
            '--top-k', '2',
            stdin_text=grid_json,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        report = json.loads(res.stdout)
        self.assertEqual(report['total_variants'], 4)
        self.assertEqual(report['top_k'], 2)

        # Simulated PowerShell 5.1 quote-stripped inline JSON produces helpful error hint
        bad = self._run_cli(
            '--preset', 'slime',
            '--grid-inline', '{size:[20,24]}',
            '--out-dir', str(self.folder / 'bad_run'),
        )
        self.assertEqual(bad.returncode, 2)
        self.assertIn('PowerShell 5.1', bad.stderr)
        self.assertIn('--grid-inline -', bad.stderr)

    def test_compact_and_text_report(self):
        grid_json = json.dumps({'size': [20, 24], 'seed': [0, 1]})
        compact_dir = self.folder / 'compact_run'
        res = self._run_cli(
            '--preset', 'boulder',
            '--grid-inline', grid_json,
            '--out-dir', str(compact_dir),
            '--top-k', '2',
            '--compact',
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        raw_out = res.stdout.strip()
        # Zero-indent single-line JSON
        self.assertNotIn('\n', raw_out)
        data = json.loads(raw_out)
        self.assertNotIn('all_variants', data)
        # Relative short paths (not absolute)
        self.assertFalse(Path(data['contact_sheet']).is_absolute())
        self.assertFalse(Path(data['winners'][0]['png_path']).is_absolute())

        # --text-report prints score comparison table + 2x2 value thumbnails
        text_dir = self.folder / 'text_run'
        res_txt = self._run_cli(
            '--preset', 'boulder',
            '--grid-inline', grid_json,
            '--out-dir', str(text_dir),
            '--top-k', '2',
            '--text-report',
        )
        self.assertEqual(res_txt.returncode, 0, res_txt.stderr)
        self.assertIn('# EXPLORE TEXT REPORT', res_txt.stdout)
        self.assertIn('| Label | Score | Status |', res_txt.stdout)
        self.assertIn('## Variant A', res_txt.stdout)
        self.assertIn('(mode=value 2x2)', res_txt.stdout)


if __name__ == '__main__':
    unittest.main()
