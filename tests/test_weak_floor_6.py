"""Unit tests for Weak-Floor-6 benchmark evaluator and SKILL.md compression gates."""
from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

from PIL import Image, ImageDraw
import yaml

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from benchmarks import weak_floor_6 as wf6


class WeakFloor6Tests(unittest.TestCase):
    def test_self_test_all_six_reference_tasks_pass(self) -> None:
        summary = wf6.run_self_test()
        self.assertTrue(summary['passed'], summary)
        self.assertEqual(summary['passed_count'], 6)
        self.assertEqual(summary['total_score'], 600)
        self.assertEqual(summary['max_total_score'], 600)
        for item in summary['results']:
            self.assertTrue(item['passed'], item)
            self.assertEqual(item['score'], 100, item)

    def test_wf01_rejects_outside_bleed_and_unsafe_dsl(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fixtures = wf6.build_reference_artifacts(Path(tmp))
            base = Image.open(fixtures['WF-01']['base_image']).convert('RGBA')
            leaked = Image.open(fixtures['WF-01']['edited_image']).convert('RGBA')
            leaked.putpixel((0, 0), (255, 0, 0, 255))

            res = wf6.evaluate_wf01(
                base,
                leaked,
                allow_region=(4, 4, 8, 8),
                patch_dsl='ADD G=#4CE8FF; SET 6,6 $VAR',
            )
            self.assertFalse(res.passed)
            self.assertFalse(res.checks['zero_outside_changes'])
            self.assertFalse(res.checks['patch_dsl_shell_safe'])
            self.assertEqual(res.metrics['changed_outside'], 1)

    def test_wf02_rejects_disconnected_and_stray_pixels(self) -> None:
        img = Image.new('RGBA', (48, 48), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        draw.rectangle((4, 4, 20, 20), fill=(80, 160, 220, 255))
        draw.rectangle((28, 28, 42, 42), fill=(240, 200, 80, 255))
        img.putpixel((1, 46), (255, 255, 255, 255))

        res = wf6.evaluate_wf02(img)
        self.assertFalse(res.passed)
        self.assertFalse(res.checks['single_connected_component'])
        self.assertFalse(res.checks['zero_isolated_pixels'])
        self.assertEqual(res.metrics['components'], 3)
        self.assertEqual(res.metrics['isolated_pixels'], 1)

    def test_wf03_rejects_dark_on_dark_low_contrast(self) -> None:
        img = Image.new('RGBA', (32, 32), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        draw.ellipse((4, 4, 27, 27), fill=(24, 34, 52, 255), outline=(18, 26, 40, 255))

        res = wf6.evaluate_wf03(img, background_hex='#172033')
        self.assertFalse(res.passed)
        self.assertFalse(res.checks['mean_fg_contrast_ge_3'])
        self.assertFalse(res.checks['contrast_coverage_and_peak'])

    def test_wf04_rejects_unhealed_spec(self) -> None:
        broken = {
            'version': 1,
            'kind': 'grid',
            'rows': ['..X.', '.XX.'],
            'palette': {'X': '62D8E8'},
        }
        res = wf6.evaluate_wf04(broken, broken, expected_size=(4, 2))
        self.assertFalse(res.passed)
        self.assertTrue(res.checks['broken_spec_rejected'])
        self.assertFalse(res.checks['healed_spec_renders'])

    def test_wf05_rejects_duplicated_or_wrong_direction_arrows(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fixtures = wf6.build_reference_artifacts(Path(tmp))
            good = Image.open(fixtures['WF-05']['atlas_image']).convert('RGBA')
            right_cell = good.crop((0, 0, 16, 16))
            dup = Image.new('RGBA', (64, 16), (0, 0, 0, 0))
            for i in range(4):
                dup.paste(right_cell, (i * 16, 0))

            res = wf6.evaluate_wf05(dup)
            self.assertFalse(res.passed)
            self.assertFalse(res.checks['four_distinct_cells'])
            self.assertTrue(res.checks['direction_right'])
            self.assertFalse(res.checks['direction_left'])

    def test_wf06_rejects_misaligned_or_identical_states(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fixtures = wf6.build_reference_artifacts(Path(tmp))
            good = Image.open(fixtures['WF-06']['atlas_image']).convert('RGBA')
            normal_cell = good.crop((0, 0, 48, 18))
            bad = Image.new('RGBA', (144, 18), (0, 0, 0, 0))
            bad.paste(normal_cell, (0, 0))
            bad.paste(normal_cell, (48, 0))
            bad.paste(normal_cell, (96, 0))

            res = wf6.evaluate_wf06(bad)
            self.assertFalse(res.passed)
            self.assertFalse(res.checks['distinct_state_luminance'])

    def test_cli_self_test_json_exit_zero(self) -> None:
        proc = subprocess.run(
            [
                sys.executable,
                '-B',
                str(ROOT / 'benchmarks/weak_floor_6.py'),
                '--self-test',
                '--json',
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding='utf-8',
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertTrue(data['passed'])
        self.assertEqual(data['passed_count'], 6)

    def test_skill_md_frontmatter_references_and_budget(self) -> None:
        skill_dir = ROOT / 'skill-content'
        skill_md = skill_dir / 'SKILL.md'
        text = skill_md.read_text(encoding='utf-8')
        match = re.match(r'\A---\r?\n(.*?)\r?\n---(?:\r?\n|$)', text, re.S)
        self.assertIsNotNone(match)
        meta = yaml.safe_load(match.group(1))
        self.assertEqual(meta['name'], 'deterministic-pixel-art')
        self.assertLessEqual(len(meta['description']), 450)
        self.assertLessEqual(len(text.encode('utf-8')), 6000)

        # Every markdown link must resolve to an existing file in skill-content/
        targets = re.findall(r'\]\(([^)]+)\)', text[match.end():])
        linked_refs = set()
        for target in targets:
            filename = target.partition('#')[0]
            if filename and '://' not in target:
                self.assertTrue(
                    (skill_dir / filename).is_file(),
                    f'Broken link in SKILL.md: {target}',
                )
                if filename.startswith('references/') and filename.endswith('.md'):
                    linked_refs.add(filename)

        # Every references/*.md file must be directly reachable from SKILL.md
        available_refs = {
            f'references/{p.name}'
            for p in (skill_dir / 'references').glob('*.md')
        }
        self.assertEqual(available_refs - linked_refs, set())

        # advanced-recipes.md must cover all 11 advanced recipe modules
        adv_text = (skill_dir / 'references/advanced-recipes.md').read_text(
            encoding='utf-8'
        )
        for mod in (
            'scene_ir',
            'pixel_repair',
            'explore',
            'autotile',
            'sdf_organic',
            'normal_map',
            'anim_rig',
            'iso_scene',
            'oklab_palette',
            'export_aseprite',
            'studio',
        ):
            self.assertIn(mod, adv_text)


if __name__ == '__main__':
    unittest.main()
