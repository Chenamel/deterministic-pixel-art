import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / 'src/pixel_art.py'


class CliTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='像素 art ')
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.spec = self.folder / '输入 spec.json'
        self.spec.write_text(json.dumps({'kind': 'grid', 'rows': ['ab'],
            'palette': {'a': '123456', 'b': None}}), encoding='utf-8')
        self.out = self.folder / '子目录' / '输出 image.png'

    def run_cli(self, *args):
        return subprocess.run([sys.executable, '-B', str(CLI), *map(str, args)], cwd=self.folder,
                              capture_output=True, text=True, encoding='utf-8',
                              env={**os.environ, 'PYTHONIOENCODING': 'utf-8'}, timeout=30)

    def test_render_validate_preview_from_unicode_working_directory(self):
        metadata = self.folder / '布局.json'
        enlarged = self.folder / '预览.png'
        result = self.run_cli('render', '--spec', self.spec, '--out', self.out,
                              '--preview', enlarged, '--metadata', metadata, '--scale', 3)
        self.assertEqual(result.returncode, 0, result.stderr)
        with Image.open(self.out) as image:
            self.assertEqual((image.mode, image.size), ('RGBA', (2, 1)))
        with Image.open(enlarged) as image:
            self.assertEqual(image.size, (6, 3))
        self.assertEqual(json.loads(metadata.read_text(encoding='utf-8'))['size'], [2, 1])
        render_report = json.loads(result.stdout)
        self.assertEqual(render_report['advisory']['isolated_pixels_4conn'], 1)
        self.assertEqual(render_report['advisory']['components_8conn_count'], 1)
        self.assertEqual(render_report['advisory']['components_8conn_sizes'], [1])
        self.assertEqual(render_report['advisory']['components_8conn_bboxes'], [[0, 0, 1, 1]])
        self.assertIn('hints', render_report['advisory'])
        self.assertEqual(self.run_cli('validate', '--image', self.out).returncode, 0)
        self.assertEqual(self.run_cli('preview', '--image', self.out, '--out', self.folder / '另一个.png').returncode, 0)

    def test_reject_overwrite_and_input_output_alias(self):
        self.assertEqual(self.run_cli('render', '--spec', self.spec, '--out', self.out).returncode, 0)
        before = self.out.read_bytes()
        self.assertEqual(self.run_cli('render', '--spec', self.spec, '--out', self.out).returncode, 2)
        self.assertEqual(self.out.read_bytes(), before)
        self.assertEqual(self.run_cli('render', '--spec', self.spec, '--out', self.spec, '--force').returncode, 2)
        self.assertEqual(self.run_cli('render', '--spec', self.spec, '--out', self.out, '--force').returncode, 0)

    def test_invalid_spec_or_rules_does_not_create_any_output(self):
        self.spec.write_text('{"kind":"grid","rows":["?"],"palette":{}}', encoding='utf-8')
        result = self.run_cli('render', '--spec', self.spec, '--out', self.out)
        self.assertEqual(result.returncode, 2)
        self.assertFalse(self.out.parent.exists())
        self.spec.write_text('{"kind":"draw","size":[2,2],"operations":[]}', encoding='utf-8')
        rules = self.folder / 'rules.json'
        rules.write_text('{"nonempty":true}', encoding='utf-8')
        result = self.run_cli('render', '--spec', self.spec, '--out', self.out, '--rules', rules)
        self.assertEqual(result.returncode, 1)
        self.assertFalse(self.out.exists())

    def test_duplicate_json_key_is_rejected(self):
        self.spec.write_text('{"kind":"draw","kind":"grid"}', encoding='utf-8')
        self.assertEqual(self.run_cli('render', '--spec', self.spec, '--out', self.out).returncode, 2)

    def test_import_creates_no_files(self):
        code = 'import sys; sys.path.insert(0, sys.argv[1]); import pixelart; import pixelart.cli; import pixel_art'
        before = sorted(str(p.relative_to(self.folder)) for p in self.folder.rglob('*'))
        result = subprocess.run([sys.executable, '-B', '-c', code, str(ROOT / 'src')], cwd=self.folder,
                                capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(before, sorted(str(p.relative_to(self.folder)) for p in self.folder.rglob('*')))

    def test_cli_without_B_creates_no_pycache(self):
        tree = self.folder / 'skill_scripts'
        shutil.copytree(ROOT / 'src/pixelart', tree / 'pixelart', ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        shutil.copytree(ROOT / 'recipes', tree / 'recipes', ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        shutil.copyfile(ROOT / 'src/pixel_art.py', tree / 'pixel_art.py')
        out_png = self.folder / 'rendered.png'
        delivery_dir = self.folder / 'delivery'
        commands = (
            [str(tree / 'pixel_art.py'), '--help'],
            [str(tree / 'pixel_art.py'), 'render', '--spec', str(self.spec), '--out', str(out_png)],
            [str(tree / 'pixel_art.py'), 'inspect', '--image', str(out_png)],
            [str(tree / 'recipes/asset_toolkit.py'), '--help'],
            [str(tree / 'recipes/asset_toolkit.py'), 'deliver', '--source', str(self.spec), '--mode', 'grid', '--out-dir', str(delivery_dir)],
        )
        for cmd in commands:
            result = subprocess.run([sys.executable, *cmd], cwd=self.folder,
                                    capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
        leftovers = [str(p.relative_to(tree)) for p in tree.rglob('*') if '__pycache__' in p.parts or p.suffix in ('.pyc', '.pyo')]
        self.assertEqual(leftovers, [])

    def test_pixel_art_entrypoint_reexports_public_api(self):
        code = (
            'import sys; sys.path.insert(0, sys.argv[1]); '
            'import pixelart, pixel_art; '
            'assert pixel_art.__all__ == pixelart.__all__; '
            'assert all(getattr(pixel_art, name) is getattr(pixelart, name) for name in pixelart.__all__)'
        )
        result = subprocess.run([sys.executable, '-B', '-c', code, str(ROOT / 'src')], cwd=self.folder,
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_render_inline_contract_expanded_advisory_and_preview_fields(self):
        sym_spec = self.folder / 'sym.json'
        sym_spec.write_text(json.dumps({
            'version': 1, 'kind': 'grid',
            'rows': ['.aa.', 'abba', 'abba', '.aa.'],
            'palette': {'.': None, 'a': '112233', 'b': 'FF5566'},
        }), encoding='utf-8')
        preview_png = self.folder / 'sym-4x.png'
        res = self.run_cli(
            'render', '--spec', sym_spec, '--out', self.out,
            '--preview', preview_png, '--preview-background', '172033', '--scale', 4,
            '--max-colors', 2, '--binary-alpha', '--single-component', '--no-isolated', '--x-silhouette-symmetric',
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(res.stdout)
        self.assertEqual(data['preview_size'], [16, 16])
        self.assertEqual(data['preview_background'], '172033')
        self.assertEqual(data['advisory']['unique_visible_rgba_colors'], 2)
        self.assertEqual(data['advisory']['semi_transparent_pixels'], 0)
        self.assertEqual(data['advisory']['opaque_bbox'], [0, 0, 4, 4])
        self.assertTrue(data['advisory']['x_silhouette_symmetric'])
        self.assertTrue(data['advisory']['x_color_symmetric'])
        self.assertEqual(data['contract'], {'passed': True, 'failures': []})

        fail_out = self.folder / 'fail.png'
        res_fail = self.run_cli(
            'render', '--spec', sym_spec, '--out', fail_out,
            '--max-colors', 1, '--x-silhouette-symmetric',
        )
        self.assertEqual(res_fail.returncode, 0, res_fail.stderr)
        fail_data = json.loads(res_fail.stdout)
        self.assertFalse(fail_data['contract']['passed'])
        self.assertEqual(len(fail_data['contract']['failures']), 1)

    def test_structured_fix_hint_and_patch_grid_atomic_rollback(self):
        # Unknown symbol -> fix_hint + hint_doc
        bad_spec = self.folder / 'bad.json'
        bad_spec.write_text('{"version":1,"kind":"grid","rows":["?"],"palette":{".":null}}', encoding='utf-8')
        bad_res = self.run_cli('render', '--spec', bad_spec, '--out', self.out)
        self.assertEqual(bad_res.returncode, 2)
        bad_err = json.loads(bad_res.stderr)
        self.assertIn('fix_hint', bad_err)
        self.assertEqual(bad_err.get('hint_doc'), 'references/formats.md')

        # Build 4x4 grid + inspect --row-hashes
        grid_spec = self.folder / 'grid.json'
        grid_spec.write_text(json.dumps({
            'version': 1, 'kind': 'grid',
            'rows': ['oooo', 'oAAo', 'oAAo', 'oooo'],
            'palette': {'o': '141824', 'A': 'F2C14E'},
        }), encoding='utf-8')
        grid_png = self.folder / 'grid.png'
        self.assertEqual(self.run_cli('render', '--spec', grid_spec, '--out', grid_png).returncode, 0)
        ins_res = self.run_cli('inspect', '--image', grid_png, '--grid', '--row-hashes')
        self.assertEqual(ins_res.returncode, 0, ins_res.stderr)
        ins_data = json.loads(ins_res.stdout)
        self.assertEqual(len(ins_data['row_hashes']), 4)

        # Palette collision -> structured fix_hint (must NOT suggest --force!)
        col_patch = self.folder / 'col_patch.json'
        col_patch.write_text(json.dumps({
            'palette_add': {'A': 'FFFFFF'},
            'region_edits': [{'x': 1, 'y': 1, 'rows': ['AA', 'AA']}],
        }), encoding='utf-8')
        col_out = self.folder / 'col.json'
        col_res = self.run_cli('patch-grid', '--spec', grid_spec, '--patch', col_patch, '--out', col_out)
        self.assertEqual(col_res.returncode, 2)
        self.assertFalse(col_out.exists())
        col_err = json.loads(col_res.stderr)
        self.assertIn('fix_hint', col_err)
        self.assertNotIn('--force', col_err['fix_hint'])

        # Out-of-region violation -> atomic rollback with zero disk write
        oob_patch = self.folder / 'oob_patch.json'
        oob_patch.write_text(json.dumps({
            'palette_add': {'C': '4CE8FF'},
            'region_edits': [{'x': 0, 'y': 1, 'rows': ['CC']}],
        }), encoding='utf-8')
        oob_out = self.folder / 'oob.json'
        oob_res = self.run_cli(
            'patch-grid', '--spec', grid_spec, '--patch', oob_patch,
            '--allow-region', '1', '1', '2', '2', '--out', oob_out,
        )
        self.assertEqual(oob_res.returncode, 2)
        self.assertFalse(oob_out.exists())
        self.assertIn('rolled_back=true', oob_res.stderr)

        # Mismatched expect_hash -> atomic rollback
        badhash_patch = self.folder / 'badhash.json'
        badhash_patch.write_text(json.dumps({
            'row_edits': [{'y': 1, 'row': 'oAAo', 'expect_hash': '0000'}],
        }), encoding='utf-8')
        bh_res = self.run_cli('patch-grid', '--spec', grid_spec, '--patch', badhash_patch, '--out', oob_out)
        self.assertEqual(bh_res.returncode, 2)
        self.assertFalse(oob_out.exists())

        # Valid patch-grid with #RRGGBB normalized palette_add + folded render + preview + contract
        ok_patch = self.folder / 'ok_patch.json'
        ok_patch.write_text(json.dumps({
            'palette_add': {'o': '#141824', 'C': '4CE8FF'},
            'region_edits': [{'x': 1, 'y': 1, 'rows': ['CC', 'CC']}],
        }), encoding='utf-8')
        ok_json = self.folder / 'edited.json'
        ok_png = self.folder / 'edited.png'
        ok_prev = self.folder / 'edited-4x.png'
        ok_res = self.run_cli(
            'patch-grid', '--spec', grid_spec, '--patch', ok_patch,
            '--allow-region', '1', '1', '2', '2', '--out', ok_json,
            '--render-out', ok_png, '--preview', ok_prev, '--preview-background', '172033', '--scale', 4,
            '--max-colors', 2, '--binary-alpha', '--single-component', '--no-isolated',
        )
        self.assertEqual(ok_res.returncode, 0, ok_res.stderr)
        ok_data = json.loads(ok_res.stdout)
        self.assertEqual(ok_data['status'], 'ok')
        self.assertFalse(ok_data['rolled_back'])
        self.assertEqual(ok_data['changed_inside'], 4)
        self.assertEqual(ok_data['changed_outside'], 0)
        self.assertEqual(ok_data['preview_size'], [16, 16])
        self.assertEqual(ok_data['preview_background'], '172033')
        self.assertEqual(ok_data['contract'], {'passed': True, 'failures': []})
        self.assertTrue(ok_png.exists() and ok_prev.exists())


if __name__ == '__main__':
    unittest.main()
