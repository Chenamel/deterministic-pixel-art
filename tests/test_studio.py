"""Unit tests for recipes/studio.py and integrations/dsh 0.3.0 updates."""

from __future__ import annotations

import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import zlib

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from recipes import studio


def _make_minimal_png(width: int, height: int, rgba: tuple[int, int, int, int] = (98, 216, 232, 255)) -> bytes:
    """Create a valid RGBA PNG in pure stdlib (no Pillow required)."""
    def _chunk(tag: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(tag + payload) & 0xFFFFFFFF
        return struct.pack('>I', len(payload)) + tag + payload + struct.pack('>I', crc)

    ihdr = struct.pack('>IIBBBBB', width, height, 8, 6, 0, 0, 0)
    row = b'\x00' + bytes(rgba) * width
    idat = zlib.compress(row * height)
    return (
        b'\x89PNG\r\n\x1a\n'
        + _chunk(b'IHDR', ihdr)
        + _chunk(b'IDAT', idat)
        + _chunk(b'IEND', b'')
    )


class StudioScanTests(unittest.TestCase):
    def test_scan_directory_classifies_all_supported_assets_and_tracks_revision(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'hero.png').write_bytes(_make_minimal_png(16, 24))
            (root / 'hero-6x.png').write_bytes(_make_minimal_png(96, 144))
            (root / 'hero.json').write_text(
                json.dumps({
                    'version': 1,
                    'kind': 'grid',
                    'rows': ['..', 'XX'],
                    'palette': {'.': None, 'X': '62D8E8'},
                }),
                encoding='utf-8',
            )
            (root / 'animation.json').write_text(
                json.dumps({
                    'version': 1,
                    'frame_size': [16, 24],
                    'frames': [{'name': 'idle_0', 'image': 'hero.png', 'duration_ms': 120}],
                    'actions': {'idle': [0]},
                }),
                encoding='utf-8',
            )
            (root / 'layout.json').write_text(
                json.dumps({'size': [16, 24], 'cells': {'hero': [0, 0, 16, 24]}}),
                encoding='utf-8',
            )
            (root / 'hero.aseprite').write_bytes(b'\x00' * 32)

            result = studio.scan_directory(root)
            self.assertEqual(len(result['images']), 2)
            # 1x primary PNG is sorted before preview PNG
            self.assertEqual(result['images'][0]['path'], 'hero.png')
            self.assertFalse(result['images'][0]['is_preview'])
            self.assertEqual((result['images'][0]['width'], result['images'][0]['height']), (16, 24))
            self.assertTrue(result['images'][1]['is_preview'])

            self.assertEqual(len(result['specs']), 1)
            self.assertEqual(result['specs'][0]['kind'], 'grid')
            self.assertEqual(len(result['animations']), 1)
            self.assertEqual(result['animations'][0]['frames'][0]['image'], 'hero.png')
            self.assertEqual(len(result['layouts']), 1)
            self.assertEqual(len(result['aseprite']), 1)

            rev1 = result['revision']
            (root / 'frame2.png').write_bytes(_make_minimal_png(16, 24, (255, 100, 50, 255)))
            rev2 = studio.scan_directory(root)['revision']
            self.assertNotEqual(rev1, rev2)


class StudioServerTests(unittest.TestCase):
    def test_ephemeral_http_server_endpoints_and_traversal_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'out'
            root.mkdir()
            secret = Path(tmp) / 'secret.png'
            secret.write_bytes(_make_minimal_png(4, 4))

            png_bytes = _make_minimal_png(12, 8, (10, 200, 120, 255))
            (root / 'tile.png').write_bytes(png_bytes)
            (root / 'layout.json').write_text(json.dumps({'size': [12, 8], 'cells': []}), encoding='utf-8')

            server = studio.create_studio_server(root, host='127.0.0.1', port=0)
            host, port = server.server_address[:2]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f'http://{host}:{port}'
            try:
                # GET /
                with urllib.request.urlopen(f'{base}/') as resp:
                    self.assertEqual(resp.status, 200)
                    html = resp.read().decode('utf-8')
                    self.assertIn('DPA Local Preview Studio', html)
                    self.assertIn('[DPA_PIN]', html)
                    self.assertIn('Onion Skin', html)
                    self.assertIn('3×3 无缝瓦片', html)

                # GET /api/assets
                with urllib.request.urlopen(f'{base}/api/assets') as resp:
                    self.assertEqual(resp.status, 200)
                    assets = json.loads(resp.read().decode('utf-8'))
                    self.assertEqual(len(assets['images']), 1)
                    self.assertEqual(assets['images'][0]['path'], 'tile.png')
                    self.assertEqual(assets['images'][0]['width'], 12)
                    self.assertEqual(assets['images'][0]['height'], 8)

                # GET /api/image
                with urllib.request.urlopen(f'{base}/api/image?path=tile.png') as resp:
                    self.assertEqual(resp.status, 200)
                    self.assertEqual(resp.headers.get('Content-Type'), 'image/png')
                    self.assertEqual(resp.read(), png_bytes)

                # GET /api/file
                with urllib.request.urlopen(f'{base}/api/file?path=layout.json') as resp:
                    self.assertEqual(resp.status, 200)
                    self.assertEqual(json.loads(resp.read().decode('utf-8'))['size'], [12, 8])

                # Path traversal must be rejected with 404
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(f'{base}/api/image?path=../secret.png')
                self.assertEqual(ctx.exception.code, 404)
                ctx.exception.close()
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=3)


class StudioPinAndExportTests(unittest.TestCase):
    def test_build_dpa_pin_instruction_region_and_pixel(self):
        region_cmd = studio.build_dpa_pin_instruction(
            'chest.png',
            region=(12, 14, 8, 8),
            color='62d8e8',
            note='提亮金属扣边缘',
        )
        first_line = region_cmd.splitlines()[0]
        self.assertTrue(first_line.startswith('[DPA_PIN] '))
        payload = json.loads(first_line[len('[DPA_PIN] '):])
        self.assertEqual(payload['asset'], 'chest.png')
        self.assertEqual(payload['region'], [12, 14, 8, 8])
        self.assertEqual(payload['color'], '#62D8E8')
        self.assertIn('patch-grid', region_cmd)
        self.assertIn('--allow-region 12 14 8 8', region_cmd)

        pixel_cmd = studio.build_dpa_pin_instruction(
            'hero.png',
            pixel=(3, 5),
            color='#ffaa00',
        )
        self.assertIn('[DPA_PIN]', pixel_cmd)
        self.assertIn('--allow-region 3 5 1 1', pixel_cmd)
        self.assertIn('#FFAA00', pixel_cmd)

    def test_export_offline_html_via_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'assets'
            root.mkdir()
            (root / 'sprite.png').write_bytes(_make_minimal_png(8, 8, (255, 0, 128, 255)))
            out_html = Path(tmp) / 'offline' / 'preview.html'

            proc = subprocess.run(
                [
                    sys.executable,
                    '-B',
                    str(ROOT / 'recipes' / 'studio.py'),
                    '--dir',
                    str(root),
                    '--export-html',
                    str(out_html),
                ],
                capture_output=True,
                text=True,
                encoding='utf-8',
                check=True,
            )
            summary = json.loads(proc.stdout.strip())
            self.assertTrue(summary['ok'])
            self.assertEqual(summary['mode'], 'export-html')
            self.assertEqual(summary['images'], 1)
            self.assertTrue(out_html.is_file())
            content = out_html.read_text(encoding='utf-8')
            self.assertIn('data:image/png;base64,', content)
            self.assertIn('sprite.png', content)
            self.assertNotIn('__OFFLINE_BUNDLE_JSON__', content)


class DshIntegrationContractTests(unittest.TestCase):
    def test_dsh_package_json_relaxes_cordis_dev_dependency(self):
        pkg_path = ROOT / 'integrations' / 'dsh' / 'package.json'
        manifest = json.loads(pkg_path.read_text(encoding='utf-8'))
        self.assertEqual(manifest['name'], 'dsh-skill-deterministic-pixel-art')
        self.assertEqual(manifest['peerDependencies']['@deepseek-ai/cordis'], '*')
        self.assertEqual(manifest['peerDependencies']['@deepseek-ai/dsh-skill'], '*')
        cordis_dev = manifest['devDependencies']['@deepseek-ai/cordis']
        self.assertNotEqual(cordis_dev, '~4.1.0')
        self.assertIn('>=4.1.0', cordis_dev)
        self.assertIn('<5.0.0', cordis_dev)

    def test_dsh_client_js_includes_dpa_pin_and_keeps_pure_projection(self):
        client_path = ROOT / 'integrations' / 'dsh' / 'client.js'
        source = client_path.read_text(encoding='utf-8')
        self.assertIn('formatDpaPinPrompt', source)
        self.assertIn('[DPA_PIN]', source)
        self.assertIn('patch-grid', source)
        self.assertIn('--allow-region', source)
        self.assertIn('框选Pin', source)
        self.assertIn('props.useProjection', source)


if __name__ == '__main__':
    unittest.main()
