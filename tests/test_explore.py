"""Unit tests for recipes/explore.py batch parameter exploration & deterministic Top-K selection."""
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
RECIPES = ROOT / 'recipes'
EXPLORE_CLI = RECIPES / 'explore.py'

for p in (SRC, RECIPES):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from pixelart.spec import render as render_v1


class ExploreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='explore_test_')
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)

    def _env(self):
        env = dict(os.environ, PYTHONIOENCODING='utf-8')
        env['PYTHONPATH'] = str(SRC) + os.pathsep + str(RECIPES)
        return env

    def run_explore_cli(self, *args):
        return subprocess.run(
            [sys.executable, '-B', str(EXPLORE_CLI), *map(str, args)],
            cwd=self.folder,
            capture_output=True,
            text=True,
            encoding='utf-8',
            env=self._env(),
            timeout=60,
        )

    def test_scene_ir_json_grid_exploration_and_contact_sheet(self):
        base_ir = {
            'version': 1,
            'kind': 'scene-ir',
            'size': [24, 24],
            'palette': {
                'outline': '#181425',
                'roof_col': '#C84B31',
                'wall_col': '#E8D5B7',
                'door_col': '#5C3D2E',
            },
            'parts': [
                {
                    'name': 'body',
                    'shape': 'rect',
                    'x': 5,
                    'y': 12,
                    'w': 14,
                    'h': 10,
                    'fill': 'wall_col',
                    'outline': 'outline',
                },
                {
                    'name': 'roof',
                    'shape': 'rect',
                    'x': 3,
                    'y': 4,
                    'w': 18,
                    'h': 8,
                    'fill': 'roof_col',
                    'outline': 'outline',
                },
                {
                    'name': 'door',
                    'shape': 'rect',
                    'w': 4,
                    'h': 5,
                    'attach_to': 'body.bc',
                    'anchor': 'bc',
                    'fill': 'door_col',
                },
            ],
        }
        base_file = self.folder / 'house.ir.json'
        base_file.write_text(json.dumps(base_ir), encoding='utf-8')

        grid_json = json.dumps({
            'roof_h': [6, 8, 10],
            'outline': ['#181425', '#2B1E16'],
        })
        out_dir = self.folder / 'explore_ir'
        res = self.run_explore_cli(
            '--base', base_file,
            '--grid-inline', grid_json,
            '--out-dir', out_dir,
            '--top-k', '4',
            '--scale', '6',
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        report = json.loads(res.stdout)
        self.assertEqual(report['source_mode'], 'scene-ir')
        self.assertEqual(report['total_variants'], 6)
        self.assertEqual(report['top_k'], 4)
        self.assertEqual([w['label'] for w in report['winners']], ['A', 'B', 'C', 'D'])

        sheet_path = Path(report['contact_sheet'])
        self.assertTrue(sheet_path.is_file())
        with Image.open(sheet_path) as sheet:
            self.assertEqual(sheet.mode, 'RGBA')
            # 2x2 layout of 24x24 (1x + 6x=144) cards must be large enough
            self.assertGreater(sheet.size[0], 300)
            self.assertGreater(sheet.size[1], 300)

        # Every winner spec_path must be valid DPA JSON v1 renderable by pixelart.render
        for w in report['winners']:
            spec_p = Path(w['spec_path'])
            png_p = Path(w['png_path'])
            self.assertTrue(spec_p.is_file() and png_p.is_file())
            spec_data = json.loads(spec_p.read_text(encoding='utf-8'))
            self.assertEqual(spec_data['version'], 1)
            rebuilt = render_v1(spec_data)
            with Image.open(png_p) as saved:
                self.assertEqual(rebuilt.tobytes(), saved.convert('RGBA').tobytes())

    def test_pdl_base_and_disqualification_of_broken_variants(self):
        # Base PDL where setting stray_x=0 creates a disconnected 1px speck,
        # while stray_x=10 merges it inside the body (clean single component).
        pdl_text = '\n'.join([
            'SIZE 20 20',
            'PAL o=#181425 body=#63C74D accent=#FEE761',
            'PART core rect 6 6 8 8 fill=body outline=o',
            'PART dot rect 10 10 1 1 fill=accent',
        ])
        pdl_file = self.folder / 'gem.pdl'
        pdl_file.write_text(pdl_text, encoding='utf-8')

        grid_json = json.dumps({
            'dot_x': [0, 9, 10],
            'o': ['#181425', '#2B1E16'],
        })
        out_dir = self.folder / 'explore_pdl'
        res = self.run_explore_cli(
            '--base', pdl_file,
            '--grid-inline', grid_json,
            '--out-dir', out_dir,
            '--top-k', '4',
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        report = json.loads(res.stdout)
        self.assertEqual(report['total_variants'], 6)
        # dot_x=0 creates an isolated speck + 2 components -> 2 disqualified variants
        self.assertEqual(report['disqualified_count'], 2)
        self.assertEqual(report['qualified_count'], 4)
        self.assertFalse(report['fallback_used'])
        # None of the Top-4 winners should have dot_x == 0
        for w in report['winners']:
            self.assertFalse(w['disqualified'])
            self.assertNotEqual(w['params']['dot_x'], 0)

    def test_sdf_organic_preset_12_variants_deterministic(self):
        grid = {
            'size': [24, 32],
            'seed': [0, 1, 2],
            'outline': ['#142338', '#2B1E16'],
        }
        grid_file = self.folder / 'grid12.json'
        grid_file.write_text(json.dumps(grid), encoding='utf-8')

        out1 = self.folder / 'sdf_run1'
        out2 = self.folder / 'sdf_run2'
        r1 = self.run_explore_cli('--preset', 'slime', '--grid', grid_file, '--out-dir', out1)
        r2 = self.run_explore_cli('--preset', 'slime', '--grid', grid_file, '--out-dir', out2)
        self.assertEqual(r1.returncode, 0, r1.stderr)
        self.assertEqual(r2.returncode, 0, r2.stderr)

        rep1 = json.loads(r1.stdout)
        rep2 = json.loads(r2.stdout)
        self.assertEqual(rep1['total_variants'], 12)
        self.assertEqual(rep1['top_k'], 4)
        # Byte-identical Contact Sheet and identical ranking across runs
        self.assertEqual(
            [w['params'] for w in rep1['winners']],
            [w['params'] for w in rep2['winners']],
        )
        self.assertEqual(
            [w['score'] for w in rep1['winners']],
            [w['score'] for w in rep2['winners']],
        )
        self.assertEqual(
            Path(rep1['contact_sheet']).read_bytes(),
            Path(rep2['contact_sheet']).read_bytes(),
        )

    def test_max_variants_hard_limit_and_truncate(self):
        # 4 * 3 * 3 = 36 > 32
        big_grid = json.dumps({
            'size': [20, 24, 28, 32],
            'seed': [0, 1, 2],
            'outline': ['#142338', '#2B1E16', '#181425'],
        })
        res_err = self.run_explore_cli(
            '--preset', 'boulder',
            '--grid-inline', big_grid,
            '--out-dir', self.folder / 'too_big',
        )
        self.assertEqual(res_err.returncode, 2)
        self.assertIn('exceeding limit 32', res_err.stderr)

        res_trunc = self.run_explore_cli(
            '--preset', 'boulder',
            '--grid-inline', big_grid,
            '--out-dir', self.folder / 'truncated',
            '--truncate',
            '--top-k', '2',
        )
        self.assertEqual(res_trunc.returncode, 0, res_trunc.stderr)
        rep = json.loads(res_trunc.stdout)
        self.assertEqual(rep['total_variants'], 32)
        self.assertEqual(rep['top_k'], 2)


if __name__ == '__main__':
    unittest.main()
