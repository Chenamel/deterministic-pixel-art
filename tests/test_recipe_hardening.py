"""Tests for recipe bytecode hygiene, stdio guards, and --compact CLI output."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[1]
RECIPES_DIR = REPO / 'recipes'


class RecipeHardeningTests(unittest.TestCase):
    def test_all_recipes_disable_bytecode_and_guard_stdio(self) -> None:
        recipes = sorted(
            p for p in RECIPES_DIR.glob('*.py') if not p.name.startswith('_')
        )
        self.assertGreaterEqual(len(recipes), 25)
        for path in recipes:
            text = path.read_text(encoding='utf-8')
            self.assertIn(
                'dont_write_bytecode',
                text,
                f'{path.name} must disable bytecode writes before local imports',
            )
            has_stdio = any(
                tok in text
                for tok in (
                    'entry(',
                    'configure_stdio',
                    '_configure_streams',
                    'reconfigure',
                )
            )
            self.assertTrue(has_stdio, f'{path.name} must guard stdout/stderr encoding')

    def test_compact_cli_outputs_single_line_json(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out = Path(td)
            cases = [
                [
                    sys.executable,
                    '-B',
                    str(RECIPES_DIR / 'icons.py'),
                    '--out-dir',
                    str(out / 'icons'),
                    '--compact',
                ],
                [
                    sys.executable,
                    '-B',
                    str(RECIPES_DIR / 'autotile.py'),
                    '--mode',
                    'dual_grid',
                    '--out-dir',
                    str(out / 'auto'),
                    '--compact',
                ],
                [
                    sys.executable,
                    '-B',
                    str(RECIPES_DIR / 'sdf_organic.py'),
                    '--preset',
                    'slime',
                    '--size',
                    '16',
                    '--out-dir',
                    str(out / 'sdf'),
                    '--compact',
                ],
                [
                    sys.executable,
                    '-B',
                    str(RECIPES_DIR / 'normal_map.py'),
                    '--out-dir',
                    str(out / 'nm'),
                    '--compact',
                ],
                [
                    sys.executable,
                    '-B',
                    str(RECIPES_DIR / 'iso_scene.py'),
                    '--out-dir',
                    str(out / 'iso'),
                    '--compact',
                ],
                [
                    sys.executable,
                    '-B',
                    str(RECIPES_DIR / 'anim_rig.py'),
                    '--out-dir',
                    str(out / 'rig'),
                    '--compact',
                ],
            ]
            for cmd in cases:
                res = subprocess.run(cmd, capture_output=True, text=True, check=True)
                line = res.stdout.strip()
                self.assertNotIn(
                    '\n', line, f'{cmd[2]} --compact must emit single-line JSON'
                )
                data = json.loads(line)
                self.assertIsInstance(data, dict)

            # pixel_repair --diagnose --compact should collapse indent=2 to single-line JSON
            slime_png = out / 'sdf' / 'slime.png'
            res_full = subprocess.run(
                [
                    sys.executable,
                    '-B',
                    str(RECIPES_DIR / 'pixel_repair.py'),
                    str(slime_png),
                    '--diagnose',
                ],
                capture_output=True,
                text=True,
                check=True,
            )
            res_compact = subprocess.run(
                [
                    sys.executable,
                    '-B',
                    str(RECIPES_DIR / 'pixel_repair.py'),
                    str(slime_png),
                    '--diagnose',
                    '--compact',
                ],
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertIn('\n', res_full.stdout.strip())
            self.assertNotIn('\n', res_compact.stdout.strip())
            self.assertLess(len(res_compact.stdout), len(res_full.stdout))
            self.assertEqual(
                json.loads(res_compact.stdout), json.loads(res_full.stdout)
            )


if __name__ == '__main__':
    unittest.main()
