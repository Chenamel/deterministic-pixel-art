"""Wave 3-A unit tests: P0-2 auto-repair boundary/palette preservation, P0-3 quote-proof
--patch-dsl & --patch-inline -, self-healing error payloads, RLE-Grid, --compact token
compression, advisory parity, and weak-coupled value regression guard.
"""

from hashlib import sha256
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'src'
CLI = SRC / 'pixel_art.py'
TOOLKIT_CLI = ROOT / 'recipes' / 'asset_toolkit.py'

if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from pixelart import cli as pixelart_cli  # noqa: E402
from pixelart.core import PixelArtError  # noqa: E402
from pixelart.spec import decode_rle_rows, encode_rle_rows, render  # noqa: E402
from pixelart.toolkit import analyze_advisory  # noqa: E402


class Wave3CoreCliTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='wave3_cli_')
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

    # ------------------------------------------------------------------
    # Task 1: P0-2 patch-grid --auto-repair boundary, alpha lock & palette
    # ------------------------------------------------------------------
    def test_p0_2_auto_repair_respects_allow_region_alpha_lock_and_palette(self):
        # 8x8 grid with:
        # - stray pixel 'X' at (0,0) OUTSIDE allow_region [2,2,5,5]
        # - inner L-corner 'O' at (3,3) INSIDE allow_region [2,2,5,5] (de-corner turns O -> A, same alpha=255)
        spec_path = self.folder / 'corner.json'
        spec_data = {
            'version': 1,
            'kind': 'grid',
            'rows': [
                'X.......',
                '........',
                '...OOOO.',
                '..OOAAO.',
                '..OAAAO.',
                '..OAAAO.',
                '..OOOOO.',
                '........',
            ],
            'palette': {
                '.': None,
                'X': '#FF0000',
                'O': '#181425',
                'A': '#F2C14E',
                'B': '#4CE8FF',
            },
        }
        spec_path.write_text(json.dumps(spec_data), encoding='utf-8')
        out_json = self.folder / 'repaired.json'
        out_png = self.folder / 'repaired.png'

        # Patch 2-pixel block (4,4)-(5,4) inside [2,2,5,5] from A -> B, then run de-stray,de-corner
        res = self.run_cli(
            'patch-grid',
            '--spec',
            spec_path,
            '--patch-dsl',
            'rect:4,4,2,1=B',
            '--allow-region',
            '2',
            '2',
            '5',
            '5',
            '--out',
            out_json,
            '--render-out',
            out_png,
            '--auto-repair',
            'de-stray,de-corner',
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        report = json.loads(res.stdout)
        self.assertEqual(report['status'], 'ok')
        self.assertEqual(report['changed_outside'], 0)
        self.assertEqual(report['alpha_changed_pixels'], 0)
        # output_sha256 must match actual written JSON bytes
        self.assertEqual(
            report['output_sha256'], sha256(out_json.read_bytes()).hexdigest()
        )
        self.assertEqual(report['changed_pixels'], report['changed_rgba_pixels'])
        self.assertGreaterEqual(report['repairs_count'], 1)

        # Verify original semantic palette symbols are preserved (NOT replaced by 0/1)
        written_spec = json.loads(out_json.read_text(encoding='utf-8'))
        for sym in ('.', 'X', 'O', 'A', 'B'):
            self.assertIn(sym, written_spec['palette'])
        # Stray pixel 'X' at (0,0) outside allow_region MUST remain untouched
        self.assertEqual(written_spec['rows'][0][0], 'X')
        # Inner L-corner at (3,3) inside allow_region was repaired to 'A'
        self.assertEqual(written_spec['rows'][3][3], 'A')
        # Patched pixel at (4,4) is 'B'
        self.assertEqual(written_spec['rows'][4][4], 'B')
        # Advisory was recalculated and contains all required keys
        self.assertEqual(report['advisory']['size'], [8, 8])
        self.assertIn('components_8conn_sizes', report['advisory'])

    def test_p0_2_auto_repair_blocks_alpha_change_unless_allowed(self):
        # Grid with an isolated opaque pixel 'X' at (1,1) inside allow_region [0,0,3,3]
        spec_path = self.folder / 'stray_in.json'
        spec_path.write_text(
            json.dumps(
                {
                    'version': 1,
                    'kind': 'grid',
                    'rows': [
                        '......',
                        '.X....',
                        '......',
                        '...OO.',
                        '...OO.',
                        '......',
                    ],
                    'palette': {
                        '.': None,
                        'X': '#FF0000',
                        'O': '#181425',
                        'B': '#00FF00',
                    },
                }
            ),
            encoding='utf-8',
        )
        # 1) Without --allow-alpha-change, de-stray MUST NOT turn opaque X (alpha=255) into transparent (alpha=0)
        out_locked = self.folder / 'locked.json'
        png_locked = self.folder / 'locked.png'
        res_locked = self.run_cli(
            'patch-grid',
            '--spec',
            spec_path,
            '--patch-dsl',
            'px:1,1=B',
            '--allow-region',
            '0',
            '0',
            '3',
            '3',
            '--out',
            out_locked,
            '--render-out',
            png_locked,
            '--auto-repair',
            'de-stray',
        )
        self.assertEqual(res_locked.returncode, 0, res_locked.stderr)
        rep_locked = json.loads(res_locked.stdout)
        self.assertEqual(rep_locked['repairs_count'], 0)
        self.assertEqual(rep_locked['alpha_changed_pixels'], 0)
        with Image.open(png_locked) as img:
            self.assertEqual(img.getpixel((1, 1))[3], 255)

        # 2) With --allow-alpha-change, de-stray cleans up (1,1) to alpha=0
        out_open = self.folder / 'open.json'
        png_open = self.folder / 'open.png'
        res_open = self.run_cli(
            'patch-grid',
            '--spec',
            spec_path,
            '--patch-dsl',
            'px:1,1=B',
            '--allow-region',
            '0',
            '0',
            '3',
            '3',
            '--allow-alpha-change',
            '--out',
            out_open,
            '--render-out',
            png_open,
            '--auto-repair',
            'de-stray',
        )
        self.assertEqual(res_open.returncode, 0, res_open.stderr)
        rep_open = json.loads(res_open.stdout)
        self.assertEqual(rep_open['repairs_count'], 1)
        self.assertEqual(rep_open['alpha_changed_pixels'], 1)
        with Image.open(png_open) as img:
            self.assertEqual(img.getpixel((1, 1))[3], 0)

    # ------------------------------------------------------------------
    # Task 2: P0-3 --patch-inline -, SHELL_QUOTE_CORRUPTION & --patch-dsl
    # ------------------------------------------------------------------
    def test_p0_3_patch_inline_dash_and_shell_quote_corruption(self):
        spec = self.folder / 'grid.json'
        spec.write_text(
            json.dumps(
                {
                    'version': 1,
                    'kind': 'grid',
                    'rows': ['oooo', 'oAAo', 'oAAo', 'oooo'],
                    'palette': {'o': '#141824', 'A': '#F2C14E'},
                }
            ),
            encoding='utf-8',
        )
        patch_json = json.dumps(
            {
                'palette_add': {'C': '#4CE8FF'},
                'region_edits': [{'x': 1, 'y': 1, 'rows': ['CC', 'CC']}],
            }
        )

        # --patch-inline - reads from stdin
        out_dash = self.folder / 'dash.json'
        res_dash = self.run_cli(
            'patch-grid',
            '--spec',
            spec,
            '--patch-inline',
            '-',
            '--allow-region',
            '1',
            '1',
            '2',
            '2',
            '--out',
            out_dash,
            stdin_text=patch_json,
        )
        self.assertEqual(res_dash.returncode, 0, res_dash.stderr)
        self.assertEqual(json.loads(res_dash.stdout)['changed_inside'], 4)

        # Simulated PowerShell 5.1 quote stripping -> SHELL_QUOTE_CORRUPTION
        res_corrupt = self.run_cli(
            'patch-grid',
            '--spec',
            spec,
            '--patch-inline',
            '{palette_add:{C:#4CE8FF},region_edits:[{x:1,y:1,rows:[CC]}]}',
            '--out',
            self.folder / 'bad.json',
        )
        self.assertEqual(res_corrupt.returncode, 2)
        err = json.loads(res_corrupt.stderr)
        self.assertEqual(err['error_code'], 'SHELL_QUOTE_CORRUPTION')
        self.assertIn('PowerShell 5.1', err['error'])
        self.assertIn('copy_fix', err)

        # Same for patch-draw
        draw_spec = self.folder / 'draw.json'
        draw_spec.write_text(
            json.dumps(
                {
                    'version': 1,
                    'kind': 'draw',
                    'size': [4, 4],
                    'background': '141824',
                    'palette': {'gold': 'F2C14E', 'cyan': '4CE8FF'},
                    'operations': [
                        {'op': 'rect', 'x': 1, 'y': 1, 'w': 2, 'h': 2, 'color': 'gold'}
                    ],
                }
            ),
            encoding='utf-8',
        )
        draw_patch = json.dumps(
            {
                'version': 1,
                'base_sha256': 'auto',
                'at': 0,
                'remove': 1,
                'insert': [
                    {'op': 'rect', 'x': 1, 'y': 1, 'w': 2, 'h': 2, 'color': 'cyan'}
                ],
            }
        )
        res_ddash = self.run_toolkit(
            'patch-draw',
            '--source',
            draw_spec,
            '--patch-inline',
            '-',
            '--allow-region',
            '1',
            '1',
            '2',
            '2',
            '--out',
            self.folder / 'draw_dash.json',
            stdin_text=draw_patch,
        )
        self.assertEqual(res_ddash.returncode, 0, res_ddash.stderr)

        res_dcorrupt = self.run_toolkit(
            'patch-draw',
            '--source',
            draw_spec,
            '--patch-inline',
            '{at:0,remove:1,insert:[]}',
            '--allow-region',
            '1',
            '1',
            '2',
            '2',
            '--out',
            self.folder / 'draw_bad.json',
        )
        self.assertEqual(res_dcorrupt.returncode, 2)
        derr = json.loads(res_dcorrupt.stderr)
        self.assertEqual(derr['error_code'], 'SHELL_QUOTE_CORRUPTION')
        self.assertIn('PowerShell 5.1', derr['error'])

    def test_p0_3_patch_dsl_all_directives_and_boundary_rollback(self):
        spec = self.folder / 'dsl_src.json'
        rows = [
            'oooooo',
            'oAAAAo',
            'oAAAAo',
            'oAAAAo',
            'oAAAAo',
            'oooooo',
        ]
        spec.write_text(
            json.dumps(
                {
                    'version': 1,
                    'kind': 'grid',
                    'rows': rows,
                    'palette': {'o': '#141824', 'A': '#F2C14E', '.': None},
                }
            ),
            encoding='utf-8',
        )
        row2_hash = sha256(rows[2].encode('utf-8')).hexdigest()[:4]

        # Test pal, px, rect, sub, swap, row@hash4 in quote-free DSL
        out1 = self.folder / 'dsl_out1.json'
        dsl = (
            f'pal:C=4CE8FF;pal:D=FF55AA;pal:T=null;'
            f'px:1,1=C;rect:2,1,2,1=D;sub:1,3=CD/DC;row:2@{row2_hash}=oCCDD' + 'o'
        )
        res1 = self.run_cli(
            'patch-grid',
            '--spec',
            spec,
            '--patch-dsl',
            dsl,
            '--allow-region',
            '1',
            '1',
            '4',
            '4',
            '--out',
            out1,
        )
        self.assertEqual(res1.returncode, 0, res1.stderr)
        written = json.loads(out1.read_text(encoding='utf-8'))
        self.assertEqual(written['palette']['C'], '#4CE8FF')
        self.assertIsNone(written['palette']['T'])
        self.assertEqual(written['rows'][1], 'oCDDAo')
        self.assertEqual(written['rows'][2], 'oCCDDo')
        self.assertEqual(written['rows'][3], 'oCDAAo')
        self.assertEqual(written['rows'][4], 'oDCAAo')

        # Test swap scoped to --allow-region
        out_swap = self.folder / 'dsl_swap.json'
        res_swap = self.run_cli(
            'patch-grid',
            '--spec',
            spec,
            '--patch-dsl',
            'pal:C=4CE8FF;swap:A=C',
            '--allow-region',
            '1',
            '1',
            '2',
            '2',
            '--out',
            out_swap,
        )
        self.assertEqual(res_swap.returncode, 0, res_swap.stderr)
        swapped = json.loads(out_swap.read_text(encoding='utf-8'))
        self.assertEqual(swapped['rows'][1], 'oCCAAo')
        self.assertEqual(swapped['rows'][2], 'oCCAAo')
        self.assertEqual(swapped['rows'][3], 'oAAAAo')

        # Boundary violation via --patch-dsl rolls back cleanly
        out_oob = self.folder / 'dsl_oob.json'
        res_oob = self.run_cli(
            'patch-grid',
            '--spec',
            spec,
            '--patch-dsl',
            'pal:C=4CE8FF;px:0,0=C',
            '--allow-region',
            '1',
            '1',
            '4',
            '4',
            '--out',
            out_oob,
        )
        self.assertEqual(res_oob.returncode, 2)
        self.assertFalse(out_oob.exists())

        # patch-draw --patch-dsl
        draw_spec = self.folder / 'dsl_draw.json'
        draw_spec.write_text(
            json.dumps(
                {
                    'version': 1,
                    'kind': 'draw',
                    'size': [6, 6],
                    'background': '141824',
                    'palette': {'gold': 'F2C14E'},
                    'operations': [
                        {'op': 'rect', 'x': 1, 'y': 1, 'w': 4, 'h': 4, 'color': 'gold'}
                    ],
                }
            ),
            encoding='utf-8',
        )
        draw_out = self.folder / 'dsl_draw_out.json'
        draw_png = self.folder / 'dsl_draw_out.png'
        res_draw = self.run_toolkit(
            'patch-draw',
            '--source',
            draw_spec,
            '--patch-dsl',
            'pal:C=4CE8FF;px:2,2=C;rect:3,2,2,2=C',
            '--allow-region',
            '1',
            '1',
            '4',
            '4',
            '--out',
            draw_out,
            '--render-out',
            draw_png,
        )
        self.assertEqual(res_draw.returncode, 0, res_draw.stderr)
        with Image.open(draw_png) as img:
            self.assertEqual(img.getpixel((2, 2)), (0x4C, 0xE8, 0xFF, 255))
            self.assertEqual(img.getpixel((4, 3)), (0x4C, 0xE8, 0xFF, 255))

    # ------------------------------------------------------------------
    # Task 3: Self-Healing Error Payloads
    # ------------------------------------------------------------------
    def test_self_healing_error_payloads(self):
        # 0) PixelArtError backward compatibility + new fields
        err_old = PixelArtError('plain error', fix_hint='do x')
        self.assertIsNone(err_old.error_code)
        self.assertIsNone(err_old.copy_fix)
        err_new = PixelArtError('coded', error_code='TEST_CODE', copy_fix={'a': 1})
        self.assertEqual(err_new.error_code, 'TEST_CODE')
        self.assertEqual(err_new.copy_fix, {'a': 1})

        # 1) SCHEMA_ALIAS_FIELD (dimensions instead of size) on draw & grid
        alias_spec = self.folder / 'alias.json'
        alias_spec.write_text(
            json.dumps(
                {
                    'version': 1,
                    'kind': 'draw',
                    'dimensions': [8, 8],
                    'operations': [],
                }
            ),
            encoding='utf-8',
        )
        res_alias = self.run_cli(
            'render', '--spec', alias_spec, '--out', self.folder / 'a.png'
        )
        self.assertEqual(res_alias.returncode, 2)
        e_alias = json.loads(res_alias.stderr)
        self.assertEqual(e_alias['error_code'], 'SCHEMA_ALIAS_FIELD')
        self.assertEqual(e_alias['copy_fix'], {'size': [8, 8]})

        # 2) MISSING_TRANSPARENT_SYMBOL ('.' missing from palette)
        missing_dot = self.folder / 'nodot.json'
        missing_dot.write_text(
            json.dumps(
                {
                    'version': 1,
                    'kind': 'grid',
                    'rows': ['.OO.', 'OOOO'],
                    'palette': {'O': '#111111'},
                }
            ),
            encoding='utf-8',
        )
        res_dot = self.run_cli(
            'render', '--spec', missing_dot, '--out', self.folder / 'b.png'
        )
        self.assertEqual(res_dot.returncode, 2)
        e_dot = json.loads(res_dot.stderr)
        self.assertEqual(e_dot['error_code'], 'MISSING_TRANSPARENT_SYMBOL')
        self.assertEqual(e_dot['copy_fix'], {'palette': {'.': None}})

        # 3) ROW_WIDTH_MISMATCH
        bad_width = self.folder / 'badwidth.json'
        bad_width.write_text(
            json.dumps(
                {
                    'version': 1,
                    'kind': 'grid',
                    'rows': ['OOOO', 'OO', 'OOOO'],
                    'palette': {'O': '#111111'},
                }
            ),
            encoding='utf-8',
        )
        res_w = self.run_cli(
            'render', '--spec', bad_width, '--out', self.folder / 'c.png'
        )
        self.assertEqual(res_w.returncode, 2)
        e_w = json.loads(res_w.stderr)
        self.assertEqual(e_w['error_code'], 'ROW_WIDTH_MISMATCH')
        self.assertEqual(e_w['copy_fix']['expected_width'], 4)
        self.assertEqual(e_w['copy_fix']['mismatched_rows'][0]['y'], 1)
        self.assertEqual(e_w['copy_fix']['mismatched_rows'][0]['actual_width'], 2)

        # 4) PALETTE_KEY_COLLISION in patch-grid
        base_grid = self.folder / 'base.json'
        base_grid.write_text(
            json.dumps(
                {
                    'version': 1,
                    'kind': 'grid',
                    'rows': ['OOOO', 'OAAO', 'OOOO'],
                    'palette': {'O': '#111111', 'A': '#FF0000'},
                }
            ),
            encoding='utf-8',
        )
        res_col = self.run_cli(
            'patch-grid',
            '--spec',
            base_grid,
            '--patch-inline',
            json.dumps(
                {
                    'palette_add': {'A': '#00FF00'},
                    'region_edits': [{'x': 1, 'y': 1, 'rows': ['A']}],
                }
            ),
            '--out',
            self.folder / 'col.json',
        )
        self.assertEqual(res_col.returncode, 2)
        e_col = json.loads(res_col.stderr)
        self.assertEqual(e_col['error_code'], 'PALETTE_KEY_COLLISION')
        self.assertIn('palette_add', e_col['copy_fix'])

        # 5) STALE_BASE_SHA256 in patch-draw
        draw_src = self.folder / 'draw_stale.json'
        draw_src.write_text(
            json.dumps(
                {
                    'version': 1,
                    'kind': 'draw',
                    'size': [4, 4],
                    'operations': [
                        {
                            'op': 'rect',
                            'x': 0,
                            'y': 0,
                            'w': 4,
                            'h': 4,
                            'color': '#112233',
                        }
                    ],
                }
            ),
            encoding='utf-8',
        )
        live_sha = sha256(draw_src.read_bytes()).hexdigest()
        stale_patch = self.folder / 'stale_patch.json'
        stale_patch.write_text(
            json.dumps(
                {
                    'version': 1,
                    'base_sha256': '0' * 64,
                    'at': 0,
                    'remove': 1,
                    'insert': [
                        {
                            'op': 'rect',
                            'x': 0,
                            'y': 0,
                            'w': 4,
                            'h': 4,
                            'color': '#223344',
                        }
                    ],
                }
            ),
            encoding='utf-8',
        )
        res_stale = self.run_toolkit(
            'patch-draw',
            '--source',
            draw_src,
            '--patch',
            stale_patch,
            '--allow-region',
            '0',
            '0',
            '4',
            '4',
            '--out',
            self.folder / 'draw_stale_out.json',
        )
        self.assertEqual(res_stale.returncode, 2)
        e_stale = json.loads(res_stale.stderr)
        self.assertEqual(e_stale['error_code'], 'STALE_BASE_SHA256')
        self.assertEqual(e_stale['copy_fix'], {'base_sha256': live_sha})

    # ------------------------------------------------------------------
    # Task 4: Native RLE-Grid support
    # ------------------------------------------------------------------
    def test_rle_grid_lossless_roundtrip_and_render_parity(self):
        plain_rows = [
            '................',
            '................',
            '................',
            '................',
            '......OOOO......',
            '.....OAAAAO.....',
            '.....OAAAAO.....',
            '......OOOO......',
        ]
        encoded = encode_rle_rows(plain_rows)
        self.assertEqual(encoded[0], '16.*4')
        self.assertEqual(decode_rle_rows(encoded), plain_rows)

        palette = {'.': None, 'O': '#181425', 'A': '#F2C14E'}
        img_plain = render(
            {'version': 1, 'kind': 'grid', 'rows': plain_rows, 'palette': palette}
        )
        img_rle = render(
            {
                'version': 1,
                'kind': 'grid',
                'rle': True,
                'rows': encoded,
                'palette': palette,
            }
        )
        self.assertEqual(img_plain.size, img_rle.size)
        self.assertEqual(img_plain.tobytes(), img_rle.tobytes())

        # Non-RLE grid with digit symbols still works untouched
        digit_img = render(
            {
                'version': 1,
                'kind': 'grid',
                'rows': ['010', '101'],
                'palette': {'0': '#000000', '1': '#FFFFFF'},
            }
        )
        self.assertEqual(digit_img.size, (3, 2))
        self.assertEqual(digit_img.getpixel((1, 0)), (255, 255, 255, 255))

    # ------------------------------------------------------------------
    # Task 5: --compact compression, diff-only text-view & advisory parity
    # ------------------------------------------------------------------
    def test_compact_output_text_view_full_and_advisory_parity(self):
        spec = self.folder / 'sprite.json'
        spec.write_text(
            json.dumps(
                {
                    'version': 1,
                    'kind': 'grid',
                    'rows': [
                        '......',
                        '.OOOO.',
                        '.OAAO.',
                        '.OAAO.',
                        '.OOOO.',
                        '......',
                    ],
                    'palette': {'.': None, 'O': '#181425', 'A': '#F2C14E'},
                }
            ),
            encoding='utf-8',
        )
        out_png = self.folder / 'sprite.png'

        # 1) Advisory parity between cli._lightweight_advisory and toolkit.analyze_advisory
        img = render(json.loads(spec.read_text(encoding='utf-8')))
        light_adv = pixelart_cli._lightweight_advisory(img)
        full_adv = analyze_advisory(img)
        self.assertEqual(set(light_adv.keys()), set(full_adv.keys()))
        self.assertEqual(light_adv['size'], [6, 6])
        self.assertTrue(light_adv['human_visual_check_required'])
        self.assertIn('Advisory heuristics only', light_adv['note'])

        # 2) render --compact
        res_render = self.run_cli(
            'render', '--spec', spec, '--out', out_png, '--compact'
        )
        self.assertEqual(res_render.returncode, 0, res_render.stderr)
        raw_out = res_render.stdout.strip()
        self.assertNotIn('\n', raw_out)
        self.assertNotIn(': ', raw_out)
        data_r = json.loads(raw_out)
        self.assertNotIn('version', data_r)
        self.assertNotIn('mode', data_r)
        self.assertEqual(data_r['output'], 'sprite.png')
        self.assertEqual(len(data_r['rgba_sha256']), 12)
        self.assertNotIn('note', data_r['advisory'])

        # 3) inspect --compact
        res_insp = self.run_cli('inspect', '--image', out_png, '--compact')
        self.assertEqual(res_insp.returncode, 0, res_insp.stderr)
        self.assertNotIn('\n', res_insp.stdout.strip())
        data_i = json.loads(res_insp.stdout)
        self.assertNotIn('limitations', data_i)
        self.assertNotIn('version', data_i)

        # 4) patch-grid --compact --text-view omits text_view and emits only diff_view;
        #    --text-view-full includes both.
        out_patched = self.folder / 'patched.json'
        res_pg = self.run_cli(
            'patch-grid',
            '--spec',
            spec,
            '--patch-dsl',
            'pal:C=4CE8FF;px:2,2=C',
            '--allow-region',
            '1',
            '1',
            '4',
            '4',
            '--out',
            out_patched,
            '--compact',
            '--text-view',
        )
        self.assertEqual(res_pg.returncode, 0, res_pg.stderr)
        data_pg = json.loads(res_pg.stdout)
        self.assertIn('diff_view', data_pg)
        self.assertNotIn('text_view', data_pg)
        self.assertEqual(len(data_pg['output_sha256']), 12)
        self.assertEqual(data_pg['output'], 'patched.json')

        out_patched2 = self.folder / 'patched_full.json'
        res_pg_full = self.run_cli(
            'patch-grid',
            '--spec',
            spec,
            '--patch-dsl',
            'pal:C=4CE8FF;px:2,2=C',
            '--allow-region',
            '1',
            '1',
            '4',
            '4',
            '--out',
            out_patched2,
            '--compact',
            '--text-view-full',
        )
        self.assertEqual(res_pg_full.returncode, 0, res_pg_full.stderr)
        data_pg_full = json.loads(res_pg_full.stdout)
        self.assertIn('diff_view', data_pg_full)
        self.assertIn('text_view', data_pg_full)

        # 5) Non-compact patch-grid advisory includes the 4 newly completed keys
        out_patched3 = self.folder / 'patched_nc.json'
        res_pg_nc = self.run_cli(
            'patch-grid',
            '--spec',
            spec,
            '--patch-dsl',
            'pal:C=4CE8FF;px:2,2=C',
            '--out',
            out_patched3,
        )
        self.assertEqual(res_pg_nc.returncode, 0, res_pg_nc.stderr)
        adv_nc = json.loads(res_pg_nc.stdout)['advisory']
        for key in (
            'components_8conn_sizes',
            'components_8conn_bboxes',
            'dark_exact_2x2_blocks',
            'perimeter_edge_spikes',
        ):
            self.assertIn(key, adv_nc)

        # 6) patch-draw --compact
        draw_spec = self.folder / 'draw_c.json'
        draw_spec.write_text(
            json.dumps(
                {
                    'version': 1,
                    'kind': 'draw',
                    'size': [4, 4],
                    'background': '141824',
                    'operations': [
                        {
                            'op': 'rect',
                            'x': 1,
                            'y': 1,
                            'w': 2,
                            'h': 2,
                            'color': '#F2C14E',
                        }
                    ],
                }
            ),
            encoding='utf-8',
        )
        res_dc = self.run_toolkit(
            'patch-draw',
            '--source',
            draw_spec,
            '--patch-dsl',
            'pal:C=4CE8FF;px:1,1=C',
            '--allow-region',
            '1',
            '1',
            '2',
            '2',
            '--out',
            self.folder / 'draw_c_out.json',
            '--compact',
        )
        self.assertEqual(res_dc.returncode, 0, res_dc.stderr)
        self.assertNotIn('\n', res_dc.stdout.strip())
        dc_data = json.loads(res_dc.stdout)
        self.assertNotIn('version', dc_data)
        self.assertEqual(len(dc_data['base_sha256']), 12)

    # ------------------------------------------------------------------
    # Task 6: Weak-coupled analyze_value_regression guard
    # ------------------------------------------------------------------
    def test_value_regression_guard_weak_coupling(self):
        spec = self.folder / 'guard.json'
        spec.write_text(
            json.dumps(
                {
                    'version': 1,
                    'kind': 'grid',
                    'rows': ['OOOO', 'OAAO', 'OAAO', 'OOOO'],
                    'palette': {'O': '#181425', 'A': '#F2C14E'},
                }
            ),
            encoding='utf-8',
        )
        fake_mod = types.SimpleNamespace(
            analyze_value_regression=lambda before, after: {
                'regressed': True,
                'warnings': ['contrast_drop: local luminance range collapsed by 40%'],
            }
        )
        out_warn = self.folder / 'guard_warn.json'
        buf = io.StringIO()
        with (
            mock.patch.object(
                pixelart_cli, '_load_pixel_repair', return_value=fake_mod
            ),
            mock.patch.object(sys, 'stdout', buf),
        ):
            rc = pixelart_cli.main(
                [
                    'patch-grid',
                    '--spec',
                    str(spec),
                    '--patch-dsl',
                    'pal:C=4CE8FF;px:1,1=C',
                    '--out',
                    str(out_warn),
                ]
            )
        self.assertEqual(rc, 0)
        data = json.loads(buf.getvalue())
        self.assertIn('regression_guard', data)
        self.assertTrue(data['regression_guard']['regressed'])

        # Without warnings, regression_guard is omitted
        quiet_mod = types.SimpleNamespace(
            analyze_value_regression=lambda before, after: {
                'regressed': False,
                'warnings': [],
            }
        )
        out_ok = self.folder / 'guard_ok.json'
        buf2 = io.StringIO()
        with (
            mock.patch.object(
                pixelart_cli, '_load_pixel_repair', return_value=quiet_mod
            ),
            mock.patch.object(sys, 'stdout', buf2),
        ):
            rc2 = pixelart_cli.main(
                [
                    'patch-grid',
                    '--spec',
                    str(spec),
                    '--patch-dsl',
                    'pal:C=4CE8FF;px:1,1=C',
                    '--out',
                    str(out_ok),
                ]
            )
        self.assertEqual(rc2, 0)
        data2 = json.loads(buf2.getvalue())
        self.assertNotIn('regression_guard', data2)


if __name__ == '__main__':
    unittest.main()
