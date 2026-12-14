"""Tests for DPA-Bench (recipes/benchmark.py): determinism, anti-cheat, leaderboard & CLI."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[1]
BENCH = REPO / 'recipes' / 'benchmark.py'


class BenchmarkTests(unittest.TestCase):
    def test_init_determinism_and_seed_rotation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d1 = Path(td) / 'run1'
            d2 = Path(td) / 'run2'
            d3 = Path(td) / 'run3'
            r1 = subprocess.run(
                [sys.executable, '-B', str(BENCH), 'init', '--out-dir', str(d1), '--seed', '2026', '--compact'],
                capture_output=True, text=True, check=True,
            )
            r2 = subprocess.run(
                [sys.executable, '-B', str(BENCH), 'init', '--out-dir', str(d2), '--seed', '2026', '--compact'],
                capture_output=True, text=True, check=True,
            )
            r3 = subprocess.run(
                [sys.executable, '-B', str(BENCH), 'init', '--out-dir', str(d3), '--seed', '9999', '--compact'],
                capture_output=True, text=True, check=True,
            )
            self.assertNotIn('\n', r1.stdout.strip())
            j1, j2, j3 = json.loads(r1.stdout), json.loads(r2.stdout), json.loads(r3.stdout)
            self.assertEqual(j1['manifest_sha256'], j2['manifest_sha256'])
            self.assertNotEqual(j1['manifest_sha256'], j3['manifest_sha256'])

    def test_self_test_reference_100_and_all_7_cheats_caught(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / 'selftest'
            res = subprocess.run(
                [sys.executable, '-B', str(BENCH), 'self-test', '--out-dir', str(out), '--compact'],
                capture_output=True, text=True, check=True,
            )
            self.assertNotIn('\n', res.stdout.strip())
            data = json.loads(res.stdout)
            self.assertTrue(data['ok'])
            self.assertEqual(data['reference_score'], 100.0)
            self.assertEqual(data['reference_grade'], 'S')
            self.assertTrue(data['reference_integrity'])
            self.assertTrue(data['all_cheats_caught'])
            self.assertEqual(len(data['probes']), 7)
            for name, probe in data['probes'].items():
                self.assertTrue(probe['caught'], f'Cheat probe not caught: {name}')
            self.assertTrue((out / 'reference_pass' / 'contact-sheet.png').is_file())
            self.assertTrue((out / 'reference_pass' / 'visual-rubric.md').is_file())
            self.assertTrue((out / 'leaderboard.md').is_file())

    def test_compare_detects_tampered_scorecard_digest(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / 'selftest'
            subprocess.run(
                [sys.executable, '-B', str(BENCH), 'self-test', '--out-dir', str(out), '--compact'],
                capture_output=True, text=True, check=True,
            )
            honest = out / 'reference_pass' / 'scorecard.json'
            forged = Path(td) / 'forged.json'
            card = json.loads(honest.read_text(encoding='utf-8'))
            card['model'] = 'ForgedModel'
            card['total_score'] = 100.0
            forged.write_text(json.dumps(card), encoding='utf-8')

            res = subprocess.run(
                [
                    sys.executable, '-B', str(BENCH), 'compare',
                    '--scorecards', str(honest), str(forged),
                    '--compact',
                ],
                capture_output=True, text=True, check=True,
            )
            lb = json.loads(res.stdout)['leaderboard']
            self.assertEqual(lb[0]['model'], 'ReferenceSolver-v1')
            self.assertTrue(lb[0]['digest_valid'])
            self.assertEqual(lb[1]['model'], 'ForgedModel')
            self.assertFalse(lb[1]['digest_valid'])


if __name__ == '__main__':
    unittest.main()
