"""Unit tests for CLI lazy-import slimming, patch-grid/patch-draw single-turn folding,
--text-view dual-channel inspection, and explicit --auto-repair integration.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'src'
CLI = SRC / 'pixel_art.py'
TOOLKIT_CLI = ROOT / 'recipes' / 'asset_toolkit.py'

if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


class CliFoldingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='cli_fold_')
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)

    def _env(self):
        env = dict(os.environ, PYTHONIOENCODING='utf-8')
        env['PYTHONPATH'] = str(SRC)
        env.pop('PIXELART_PORTABLE_OUTPUT', None)
        return env

    def run_cli(self, *args, stdin_text=None):
        return subprocess.run(
            [sys.executable, '-B', str(CLI), *map(str, args)],
            cwd=self.folder,
            input=stdin_text,
            capture_output=True,
            text=True,
            encoding='utf-8',
            env=self._env(),
            timeout=30,
        )

    def run_toolkit(self, *args, stdin_text=None):
        return subprocess.run(
            [sys.executable, '-B', str(TOOLKIT_CLI), *map(str, args)],
            cwd=self.folder,
            input=stdin_text,
            capture_output=True,
            text=True,
            encoding='utf-8',
            env=self._env(),
            timeout=30,
        )

    def test_lazy_imports_cli_module_and_render_skip_heavy_modules(self):
        # 1) Importing pixelart.cli alone must NOT import PIL or heavy submodules
        code_import = (
            'import json, sys; sys.path.insert(0, sys.argv[1]); '
            'import pixelart.cli; '
            'print(json.dumps(sorted(m for m in sys.modules if m.startswith(("pixelart.", "PIL")))))'
        )
        res = subprocess.run(
            [sys.executable, '-B', '-c', code_import, str(SRC)],
            cwd=self.folder,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        loaded_import = set(json.loads(res.stdout))
        for forbidden in (
            'pixelart.toolkit',
            'pixelart.review',
            'pixelart.analysis',
            'pixelart.assembly',
            'pixelart.edit',
            'pixelart.ingest',
        ):
            self.assertNotIn(forbidden, loaded_import)

        # 2) Running `render` must NOT pull in toolkit / review / analysis / assembly / edit / ingest
        spec = self.folder / 'mini.json'
        out_png = self.folder / 'mini.png'
        spec.write_text(
            json.dumps({
                'version': 1,
                'kind': 'grid',
                'rows': ['oooo', 'oAAo', 'oAAo', 'oooo'],
                'palette': {'o': '#181425', 'A': '#F2C14E'},
            }),
            encoding='utf-8',
        )
        code_render = (
            'import json, sys; sys.path.insert(0, sys.argv[1]); '
            'from pixelart.cli import main; '
            'rc = main(["render", "--spec", sys.argv[2], "--out", sys.argv[3]]); '
            'assert rc == 0; '
            'print(json.dumps(sorted(m for m in sys.modules if m.startswith("pixelart."))))'
        )
        res2 = subprocess.run(
            [sys.executable, '-B', '-c', code_render, str(SRC), str(spec), str(out_png)],
            cwd=self.folder,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(res2.returncode, 0, res2.stderr)
        loaded_render = set(json.loads(res2.stdout.strip().splitlines()[-1]))
        for forbidden in (
            'pixelart.toolkit',
            'pixelart.review',
            'pixelart.analysis',
            'pixelart.assembly',
            'pixelart.edit',
            'pixelart.ingest',
        ):
            self.assertNotIn(forbidden, loaded_render)

    def test_patch_grid_inline_and_stdin_eliminate_temp_file_tax(self):
        spec = self.folder / 'grid.json'
        spec.write_text(
            json.dumps({
                'version': 1,
                'kind': 'grid',
                'rows': ['oooo', 'oAAo', 'oAAo', 'oooo'],
                'palette': {'o': '#141824', 'A': '#F2C14E'},
            }),
            encoding='utf-8',
        )
        patch_payload = json.dumps({
            'palette_add': {'C': '#4CE8FF'},
            'region_edits': [{'x': 1, 'y': 1, 'rows': ['CC', 'CC']}],
        })

        # --patch-inline
        out_inline = self.folder / 'inline.json'
        png_inline = self.folder / 'inline.png'
        prev_inline = self.folder / 'inline_4x.png'
        res_in = self.run_cli(
            'patch-grid',
            '--spec', spec,
            '--patch-inline', patch_payload,
            '--allow-region', '1', '1', '2', '2',
            '--out', out_inline,
            '--render-out', png_inline,
            '--preview', prev_inline,
            '--scale', '4',
        )
        self.assertEqual(res_in.returncode, 0, res_in.stderr)
        data_in = json.loads(res_in.stdout)
        self.assertEqual(data_in['status'], 'ok')
        self.assertEqual(data_in['changed_inside'], 4)
        self.assertEqual(data_in['changed_outside'], 0)
        self.assertTrue(png_inline.exists() and prev_inline.exists())
        # Ensure no leftover patch temp file in working dir
        self.assertFalse(any('patch' in p.name for p in self.folder.iterdir()))

        # --patch-stdin
        out_stdin = self.folder / 'stdin.json'
        png_stdin = self.folder / 'stdin.png'
        res_st = self.run_cli(
            'patch-grid',
            '--spec', spec,
            '--patch-stdin',
            '--allow-region', '1', '1', '2', '2',
            '--out', out_stdin,
            '--render-out', png_stdin,
            stdin_text=patch_payload,
        )
        self.assertEqual(res_st.returncode, 0, res_st.stderr)
        self.assertEqual(out_inline.read_bytes(), out_stdin.read_bytes())
        self.assertEqual(png_inline.read_bytes(), png_stdin.read_bytes())

        # Mutual exclusion: --patch and --patch-inline together rejected
        dummy_patch = self.folder / 'p.json'
        dummy_patch.write_text(patch_payload, encoding='utf-8')
        res_mut = self.run_cli(
            'patch-grid',
            '--spec', spec,
            '--patch', dummy_patch,
            '--patch-inline', patch_payload,
            '--out', self.folder / 'bad.json',
        )
        self.assertEqual(res_mut.returncode, 2)

    def test_render_text_view_and_auto_repair_integration(self):
        # Grid with:
        # 1) semi-transparent pixel 's' (alpha=0x80 -> clamped to 255)
        # 2) isolated floating speck 'x' at (0,0) -> removed by de-stray
        # 3) clean 4x4 core
        spec = self.folder / 'dirty.json'
        spec.write_text(
            json.dumps({
                'version': 1,
                'kind': 'grid',
                'rows': [
                    'x.....',
                    '......',
                    '..oooo',
                    '..oAso',
                    '..oAAo',
                    '..oooo',
                ],
                'palette': {
                    '.': None,
                    'x': '#FF0000',
                    'o': '#181425',
                    'A': '#F2C14E',
                    's': '#F2C14E80',
                },
            }),
            encoding='utf-8',
        )
        out_png = self.folder / 'repaired.png'
        res = self.run_cli(
            'render',
            '--spec', spec,
            '--out', out_png,
            '--auto-repair', 'clamp-binary-alpha,de-stray',
            '--text-view',
            '--binary-alpha',
            '--no-isolated',
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(res.stdout)
        self.assertIn('repairs_applied', data)
        self.assertGreaterEqual(data['repairs_count'], 2)
        applied_rules = {r['rule'] for r in data['repairs_applied']}
        self.assertIn('clamp-binary-alpha', applied_rules)
        self.assertIn('de-stray', applied_rules)
        self.assertEqual(data['contract'], {'passed': True, 'failures': []})
        self.assertIn('# TEXT-VIEW 6x6', data['text_view'])
        self.assertIn('# DIFF-VIEW 6x6', data['diff_view'])
        self.assertIn('BEFORE', data['diff_view'])
        self.assertIn('DIFF(!)', data['diff_view'])

        # Verify pixel (0,0) is now transparent and (4,3) is fully opaque
        with Image.open(out_png) as img:
            self.assertEqual(img.getpixel((0, 0))[3], 0)
            self.assertEqual(img.getpixel((4, 3))[3], 255)

        # Unknown repair rule fails with exit code 2
        res_bad = self.run_cli(
            'render',
            '--spec', spec,
            '--out', self.folder / 'fail.png',
            '--auto-repair', 'nonexistent-rule',
        )
        self.assertEqual(res_bad.returncode, 2)

    def test_patch_grid_text_view_and_auto_repair(self):
        spec = self.folder / 'base.json'
        spec.write_text(
            json.dumps({
                'version': 1,
                'kind': 'grid',
                'rows': [
                    '......',
                    '..oooo',
                    '..oAAo',
                    '..oAAo',
                    '..oooo',
                    '......',
                ],
                'palette': {'.': None, 'o': '#181425', 'A': '#F2C14E'},
            }),
            encoding='utf-8',
        )
        # Patch introduces a stray floating pixel at (0,0) and recolors (3,2)
        patch = json.dumps({
            'palette_add': {'C': '#4CE8FF'},
            'region_edits': [
                {'x': 0, 'y': 0, 'rows': ['C']},
                {'x': 3, 'y': 2, 'rows': ['C']},
            ],
        })
        out_json = self.folder / 'patched.json'
        out_png = self.folder / 'patched.png'
        res = self.run_cli(
            'patch-grid',
            '--spec', spec,
            '--patch-inline', patch,
            '--out', out_json,
            '--render-out', out_png,
            '--auto-repair', 'de-stray',
            '--text-view',
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(res.stdout)
        self.assertEqual(data['status'], 'ok')
        self.assertGreaterEqual(data['repairs_count'], 1)
        self.assertIn('# TEXT-VIEW 6x6', data['text_view'])
        self.assertIn('# DIFF-VIEW 6x6', data['diff_view'])
        with Image.open(out_png) as img:
            # Stray pixel at (0,0) was cleaned up
            self.assertEqual(img.getpixel((0, 0))[3], 0)

    def test_patch_draw_single_turn_folding(self):
        draw_spec = {
            'version': 1,
            'kind': 'draw',
            'size': [6, 5],
            'background': '343B4A',
            'palette': {'gold': 'FFCC00', 'blue': '0066FF'},
            'operations': [
                {'op': 'rect', 'x': 1, 'y': 1, 'w': 3, 'h': 2, 'color': 'gold'},
                {'op': 'line', 'points': [[0, 4], [3, 4]], 'color': 'gold'},
            ],
        }
        src = self.folder / 'draw_src.json'
        src.write_text(json.dumps(draw_spec), encoding='utf-8')

        # Single-turn fold: --patch-inline (base_sha256="auto") + --render-out + --preview + --scale 6
        inline_patch = json.dumps({
            'version': 1,
            'base_sha256': 'auto',
            'at': 0,
            'remove': 1,
            'insert': [{'op': 'rect', 'x': 1, 'y': 1, 'w': 3, 'h': 2, 'color': 'blue'}],
        })
        out_json = self.folder / 'draw_out.json'
        out_png = self.folder / 'draw_out.png'
        out_prev = self.folder / 'draw_prev.png'

        res = self.run_toolkit(
            'patch-draw',
            '--source', src,
            '--patch-inline', inline_patch,
            '--allow-region', '1', '1', '3', '2',
            '--out', out_json,
            '--render-out', out_png,
            '--preview', out_prev,
            '--scale', '6',
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        report = json.loads(res.stdout)
        self.assertEqual(report['changed_rgba_pixels'], 6)
        self.assertEqual(report['preview_size'], [36, 30])
        self.assertEqual(report['scale'], 6)
        self.assertTrue(out_json.exists() and out_png.exists() and out_prev.exists())
        with Image.open(out_png) as img:
            self.assertEqual(img.size, (6, 5))
            self.assertEqual(img.getpixel((1, 1)), (0, 102, 255, 255))
        with Image.open(out_prev) as prev:
            self.assertEqual(prev.size, (36, 30))

        # --patch-stdin also works with --render-out
        out_json2 = self.folder / 'draw_out2.json'
        out_png2 = self.folder / 'draw_out2.png'
        res2 = self.run_toolkit(
            'patch-draw',
            '--source', src,
            '--patch-stdin',
            '--allow-region', '1', '1', '3', '2',
            '--out', out_json2,
            '--render-out', out_png2,
            stdin_text=inline_patch,
        )
        self.assertEqual(res2.returncode, 0, res2.stderr)
        self.assertEqual(out_png.read_bytes(), out_png2.read_bytes())

        # --inspect-ops still rejects folded editing/render flags
        res_bad = self.run_toolkit(
            'patch-draw',
            '--source', src,
            '--inspect-ops',
            '--render-out', self.folder / 'nope.png',
        )
        self.assertEqual(res_bad.returncode, 2)


if __name__ == '__main__':
    unittest.main()
