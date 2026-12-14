"""Regression tests ensuring documentation CLI examples match real parsers and flags."""

from __future__ import annotations

import json
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from pixelart.core import PixelArtError
from pixelart.toolkit import parse_patch_dsl_for_grid

DOC_FILES = (
    ROOT / 'skill-content/SKILL.md',
    ROOT / 'skill-content/references/advanced-recipes.md',
    ROOT / 'skill-content/references/benchmark.md',
    ROOT / 'README.md',
    ROOT / 'README.zh-CN.md',
    ROOT / 'docs/usage.md',
    ROOT / 'docs/usage.zh-CN.md',
    ROOT / 'docs/benchmark.md',
    ROOT / 'docs/benchmark.zh-CN.md',
    ROOT / 'INSTALL.md',
)

FORBIDDEN_DSL_PATTERNS = (
    re.compile(r'ADD\s+[A-Za-z]='),
    re.compile(r'SET\s+\d+,\d+\s+'),
    re.compile(r'replace\([^)]*->'),
    re.compile(r'\bline\(\s*x0\s*,'),
)


def _extract_python_commands(markdown_text: str) -> list[str]:
    commands: list[str] = []
    # 1. Fenced code blocks
    for block in re.findall(r'```[^\n]*\n(.*?)```', markdown_text, flags=re.DOTALL):
        for raw_line in block.splitlines():
            line = raw_line.strip()
            if not line or line.startswith('#'):
                continue
            if line.startswith(('python -B ', '<python> -B ')):
                commands.append(line)
    # 2. Inline code commands in markdown tables (e.g. advanced-recipes.md)
    for snippet in re.findall(r'`([^`]+)`', markdown_text):
        line = snippet.strip()
        if line.startswith(('python -B ', '<python> -B ')):
            commands.append(line)
    return commands


def _resolve_script_path(token: str) -> Path | None:
    cleaned = token.replace('\\', '/')
    replacements = (
        ('deterministic-pixel-art/scripts/recipes/', 'recipes/'),
        ('deterministic-pixel-art/scripts/', 'src/'),
        ('<skill>/scripts/recipes/', 'recipes/'),
        ('<skill>/scripts/', 'src/'),
        ('<r>/', 'recipes/'),
    )
    for prefix, target in replacements:
        if cleaned.startswith(prefix):
            cleaned = target + cleaned[len(prefix) :]
            break
    candidate = ROOT / cleaned
    return candidate if candidate.is_file() else None


def _get_help_flags(script: Path, subcommand: str | None) -> set[str]:
    cmd = [sys.executable, '-B', str(script)]
    if subcommand:
        cmd.append(subcommand)
    cmd.append('--help')
    result = subprocess.run(
        cmd,
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding='utf-8',
        timeout=20,
    )
    if result.returncode != 0:
        raise AssertionError(
            f'--help failed for {script.name} {subcommand or ""}: {result.stderr}'
        )
    text = result.stdout + '\n' + result.stderr
    return set(re.findall(r'--[a-zA-Z0-9][a-zA-Z0-9-]*', text))


class DocCliContractTests(unittest.TestCase):
    def test_no_legacy_or_invented_patch_dsl_syntax_in_docs(self):
        for doc in DOC_FILES:
            text = doc.read_text(encoding='utf-8')
            for pattern in FORBIDDEN_DSL_PATTERNS:
                match = pattern.search(text)
                self.assertIsNone(
                    match,
                    f'Found obsolete/invalid --patch-dsl syntax {match.group(0)!r} in {doc.relative_to(ROOT)}'
                    if match
                    else '',
                )

    def test_all_documented_patch_dsl_snippets_parse_cleanly(self):
        sample_spec = {
            'version': 1,
            'kind': 'grid',
            'palette': {
                '.': None,
                'a': '#36CFC9',
                'h': '#DCFFF4',
                'O': '#111111',
                'G': '#228822',
            },
            'rows': ['.' * 24 for _ in range(24)],
        }
        found_snippets = 0
        for doc in DOC_FILES:
            text = doc.read_text(encoding='utf-8')
            for dsl in re.findall(r'--patch-dsl\s+"([^"]+)"', text):
                found_snippets += 1
                payload = parse_patch_dsl_for_grid(dsl, sample_spec)
                self.assertIsInstance(
                    payload,
                    dict,
                    f'--patch-dsl in {doc.relative_to(ROOT)} did not produce a patch dict: {dsl!r}',
                )
                self.assertTrue(
                    any(
                        k in payload
                        for k in ('palette_add', 'region_edits', 'row_edits')
                    ),
                    f'--patch-dsl in {doc.relative_to(ROOT)} produced empty payload: {dsl!r}',
                )
        self.assertGreaterEqual(found_snippets, 3)

    def test_invalid_patch_dsl_returns_self_healing_syntax_hint(self):
        sample_spec = {
            'version': 1,
            'kind': 'grid',
            'palette': {'.': None, 'a': '#36CFC9'},
            'rows': ['....', '.aa.', '.aa.', '....'],
        }
        with self.assertRaises(PixelArtError) as ctx:
            parse_patch_dsl_for_grid('ADD C=#4CE8FF; SET 0,0 CC', sample_spec)
        err = ctx.exception
        self.assertEqual(err.error_code, 'INVALID_PATCH_DSL')
        self.assertIn('pal:SYM=RRGGBB|null', err.fix_hint or '')
        self.assertIn('sub:x,y=r0/r1', err.fix_hint or '')
        self.assertIn('swap:OLD=NEW', err.fix_hint or '')
        self.assertIsNotNone(err.copy_fix)

        with tempfile.TemporaryDirectory(prefix='dpa_dsl_err_') as tmpdir:
            out_path = Path(tmpdir) / 'out.json'
            proc = subprocess.run(
                [
                    sys.executable,
                    '-B',
                    str(ROOT / 'src/pixel_art.py'),
                    'patch-grid',
                    '--spec',
                    str(ROOT / 'examples/gem-16.json'),
                    '--patch-dsl',
                    'replace(x->h)',
                    '--out',
                    str(out_path),
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                encoding='utf-8',
                timeout=20,
            )
            self.assertEqual(proc.returncode, 2)
            payload = json.loads(proc.stderr)
            self.assertEqual(payload.get('error_code'), 'INVALID_PATCH_DSL')
            self.assertIn('pal:SYM=RRGGBB|null', payload.get('fix_hint', ''))
            self.assertIn('--patch-dsl', payload.get('copy_fix', ''))

    def test_all_documented_cli_flags_exist_in_real_argparse(self):
        help_cache: dict[tuple[Path, str | None], set[str]] = {}
        subcommand_scripts = {
            'pixel_art.py',
            'asset_toolkit.py',
            'scene_ir.py',
            'oklab_palette.py',
            'benchmark.py',
        }
        checked_commands = 0

        for doc in DOC_FILES:
            text = doc.read_text(encoding='utf-8')
            for cmd_line in _extract_python_commands(text):
                tokens = shlex.split(cmd_line)
                if len(tokens) < 3:
                    continue
                script = _resolve_script_path(tokens[2])
                if script is None:
                    self.fail(
                        f'Documented script path does not exist in {doc.relative_to(ROOT)}: {tokens[2]}'
                    )
                args = tokens[3:]
                if not args or args == ['--help']:
                    continue
                subcommand = None
                flag_start = 0
                if script.name in subcommand_scripts and not args[0].startswith('-'):
                    subcommand = args[0]
                    flag_start = 1
                key = (script, subcommand)
                if key not in help_cache:
                    help_cache[key] = _get_help_flags(script, subcommand)
                valid_flags = help_cache[key]
                used_flags = [tok for tok in args[flag_start:] if tok.startswith('--')]
                for flag in used_flags:
                    self.assertIn(
                        flag,
                        valid_flags,
                        f'Unknown flag {flag!r} for {script.name} {subcommand or ""} '
                        f'in {doc.relative_to(ROOT)}: {cmd_line}',
                    )
                # Guard required --grid / --grid-inline on explore.py
                if script.name == 'explore.py':
                    self.assertTrue(
                        '--grid' in used_flags or '--grid-inline' in used_flags,
                        f'explore.py command missing --grid/--grid-inline in {doc.relative_to(ROOT)}: {cmd_line}',
                    )
                checked_commands += 1

        self.assertGreaterEqual(checked_commands, 25)

    def test_usage_doc_key_commands_execute_end_to_end(self):
        with tempfile.TemporaryDirectory(prefix='dpa_usage_e2e_') as tmpdir:
            out = Path(tmpdir)
            commands = (
                [
                    sys.executable,
                    '-B',
                    str(ROOT / 'src/pixel_art.py'),
                    'patch-grid',
                    '--spec',
                    str(ROOT / 'examples/gem-16.json'),
                    '--patch-dsl',
                    'pal:c=4CE8FF; swap:a=c; px:4,5=h',
                    '--out',
                    str(out / 'gem-edited.json'),
                    '--render-out',
                    str(out / 'gem-edited.png'),
                    '--preview',
                    str(out / 'gem-edited-preview.png'),
                    '--compact',
                ],
                [
                    sys.executable,
                    '-B',
                    str(ROOT / 'recipes/explore.py'),
                    '--preset',
                    'slime',
                    '--grid-inline',
                    '{"seed":[0,1,2,3]}',
                    '--out-dir',
                    str(out / 'explore-slime'),
                    '--top-k',
                    '4',
                    '--scale',
                    '6',
                    '--compact',
                ],
            )
            for cmd in commands:
                proc = subprocess.run(
                    cmd,
                    cwd=ROOT,
                    capture_output=True,
                    text=True,
                    encoding='utf-8',
                    timeout=30,
                )
                self.assertEqual(
                    proc.returncode,
                    0,
                    f'Command failed ({proc.returncode}): {cmd}\nSTDERR: {proc.stderr}\nSTDOUT: {proc.stdout}',
                )


if __name__ == '__main__':
    unittest.main()
