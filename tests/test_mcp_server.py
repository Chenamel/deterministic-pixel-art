"""Unit tests for the zero-dependency stdio MCP server."""

from __future__ import annotations

import base64
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

from PIL import Image

SRC_DIR = Path(__file__).resolve().parents[1] / 'src'
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from pixelart.mcp_server import (
    SERVER_INSTRUCTIONS,
    SERVER_NAME,
    _encode_inline_png,
    dispatch_request,
    serve_stdio,
)


class McpServerTests(unittest.TestCase):
    def test_initialize_ping_and_tools_list(self) -> None:
        init_resp = dispatch_request(
            {
                'jsonrpc': '2.0',
                'id': 0,
                'method': 'initialize',
                'params': {'protocolVersion': '2025-03-26'},
            }
        )
        self.assertIsNotNone(init_resp)
        assert init_resp is not None
        self.assertEqual(init_resp['id'], 0)
        self.assertEqual(init_resp['result']['protocolVersion'], '2025-03-26')
        self.assertEqual(init_resp['result']['serverInfo']['name'], SERVER_NAME)

        self.assertIsNone(
            dispatch_request({'jsonrpc': '2.0', 'method': 'notifications/initialized'})
        )
        self.assertIsNone(dispatch_request({'jsonrpc': '2.0', 'method': 'ping'}))

        ping_resp = dispatch_request({'jsonrpc': '2.0', 'id': 2, 'method': 'ping'})
        self.assertEqual(ping_resp, {'jsonrpc': '2.0', 'id': 2, 'result': {}})

        list_resp = dispatch_request(
            {'jsonrpc': '2.0', 'id': 3, 'method': 'tools/list'}
        )
        assert list_resp is not None
        names = [tool['name'] for tool in list_resp['result']['tools']]
        self.assertEqual(
            names,
            [
                'render_pixel_art',
                'patch_pixel_art',
                'export_aseprite',
                'inspect_pixel_art',
            ],
        )

    def test_render_patch_inspect_and_export_aseprite_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            spec_path = root / 'gem.json'
            png_path = root / 'gem.png'
            preview_path = root / 'gem-6x.png'
            patched_spec = root / 'gem-patched.json'
            patched_png = root / 'gem-patched.png'
            ase_path = root / 'gem.aseprite'

            spec = {
                'version': 1,
                'kind': 'grid',
                'rows': [
                    '....',
                    '.OO.',
                    '.OX.',
                    '....',
                ],
                'palette': {
                    '.': None,
                    'O': '16223D',
                    'X': '62D8E8',
                },
            }
            spec_path.write_text(json.dumps(spec), encoding='utf-8')

            render_resp = dispatch_request(
                {
                    'jsonrpc': '2.0',
                    'id': 10,
                    'method': 'tools/call',
                    'params': {
                        'name': 'render_pixel_art',
                        'arguments': {
                            'spec_path': str(spec_path),
                            'out': str(png_path),
                            'preview': str(preview_path),
                            'scale': 4,
                            'binary_alpha': True,
                        },
                    },
                }
            )
            assert render_resp is not None
            self.assertFalse(render_resp['result']['isError'])
            self.assertTrue(png_path.is_file())
            self.assertTrue(preview_path.is_file())

            patch_resp = dispatch_request(
                {
                    'jsonrpc': '2.0',
                    'id': 11,
                    'method': 'tools/call',
                    'params': {
                        'name': 'patch_pixel_art',
                        'arguments': {
                            'spec_path': str(spec_path),
                            'patch_dsl': 'pal:G=F7B955; px:2,2=G',
                            'allow_region': [2, 2, 1, 1],
                            'out': str(patched_spec),
                            'render_out': str(patched_png),
                        },
                    },
                }
            )
            assert patch_resp is not None
            self.assertFalse(patch_resp['result']['isError'])
            self.assertTrue(patched_spec.is_file())
            self.assertTrue(patched_png.is_file())

            inspect_resp = dispatch_request(
                {
                    'jsonrpc': '2.0',
                    'id': 12,
                    'method': 'tools/call',
                    'params': {
                        'name': 'inspect_pixel_art',
                        'arguments': {
                            'image': str(patched_png),
                            'grid': True,
                        },
                    },
                }
            )
            assert inspect_resp is not None
            self.assertFalse(inspect_resp['result']['isError'])
            inspect_payload = json.loads(inspect_resp['result']['content'][0]['text'])
            self.assertEqual(inspect_payload['source_size'], [4, 4])

            ase_resp = dispatch_request(
                {
                    'jsonrpc': '2.0',
                    'id': 13,
                    'method': 'tools/call',
                    'params': {
                        'name': 'export_aseprite',
                        'arguments': {
                            'spec_path': str(patched_spec),
                            'out': str(ase_path),
                            'layer_name': 'Gem',
                        },
                    },
                }
            )
            assert ase_resp is not None
            self.assertFalse(ase_resp['result']['isError'])
            self.assertTrue(ase_path.is_file())
            self.assertGreater(ase_path.stat().st_size, 128)

    def test_validation_flag_injection_and_unicode_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cn_dir = root / '测试 像素'
            cn_dir.mkdir()
            png_path = cn_dir / '宝石.png'
            grid_spec = {
                'version': 1,
                'kind': 'grid',
                'rows': ['....', '.OO.', '.OX.', '....'],
                'palette': {'.': None, 'O': '16223D', 'X': '62D8E8'},
            }

            ok_resp = dispatch_request(
                {
                    'jsonrpc': '2.0',
                    'id': 20,
                    'method': 'tools/call',
                    'params': {
                        'name': 'render_pixel_art',
                        'arguments': {'spec': grid_spec, 'out': str(png_path)},
                    },
                }
            )
            assert ok_resp is not None
            self.assertFalse(ok_resp['result']['isError'])

            # Missing required fields must return isError=True, never raise KeyError.
            for tool, args in (
                ('inspect_pixel_art', {}),
                ('export_aseprite', {'png_path': str(png_path)}),
                ('export_aseprite', {'png_path': str(png_path), 'out': str(root / 'a.aseprite'), 'duration_ms': None}),
                ('patch_pixel_art', {'spec_path': str(root / 'x.json')}),
                ('inspect_pixel_art', {'image': str(png_path), 'region': [0, 0, True, 2]}),
                ('render_pixel_art', {'spec': grid_spec, 'out': str(root / 's.png'), 'preview': str(root / 'p.png'), 'scale': 500}),
            ):
                resp = dispatch_request(
                    {
                        'jsonrpc': '2.0',
                        'id': 21,
                        'method': 'tools/call',
                        'params': {'name': tool, 'arguments': args},
                    }
                )
                assert resp is not None
                self.assertTrue(resp['result']['isError'], msg=f'{tool} {args}')

            # Flag injection via values starting with '-' must not trigger argparse usage/help.
            inj_resp = dispatch_request(
                {
                    'jsonrpc': '2.0',
                    'id': 22,
                    'method': 'tools/call',
                    'params': {
                        'name': 'render_pixel_art',
                        'arguments': {
                            'spec': grid_spec,
                            'out': str(root / 'fi.png'),
                            'preview': str(root / 'fi-p.png'),
                            'preview_background': '--force',
                        },
                    },
                }
            )
            assert inj_resp is not None
            self.assertTrue(inj_resp['result']['isError'])
            self.assertNotIn('usage:', inj_resp['result']['content'][0]['text'])

            # Non-dict params must return JSON-RPC -32602.
            bad_params = dispatch_request(
                {'jsonrpc': '2.0', 'id': 23, 'method': 'tools/call', 'params': 'bad'}
            )
            assert bad_params is not None
            self.assertEqual(bad_params['error']['code'], -32602)

    def test_stdio_stream_and_error_handling(self) -> None:
        in_stream = io.StringIO(
            json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'ping'})
            + '\n'
            + '{invalid json\n'
            + json.dumps(
                {
                    'jsonrpc': '2.0',
                    'id': 2,
                    'method': 'tools/call',
                    'params': {'name': 'missing_tool', 'arguments': {}},
                }
            )
            + '\n'
        )
        out_stream = io.StringIO()
        self.assertEqual(serve_stdio(in_stream, out_stream), 0)
        lines = [json.loads(line) for line in out_stream.getvalue().splitlines() if line]
        self.assertEqual(len(lines), 3)
        self.assertEqual(lines[0]['result'], {})
        self.assertEqual(lines[1]['error']['code'], -32700)
        self.assertEqual(lines[2]['error']['code'], -32602)

    def test_protocol_compliance_annotations_and_empty_lists(self) -> None:
        init_resp = dispatch_request(
            {
                'jsonrpc': '2.0',
                'id': 1,
                'method': 'initialize',
                'params': {'protocolVersion': '2025-03-26'},
            }
        )
        assert init_resp is not None
        self.assertEqual(init_resp['result']['instructions'], SERVER_INSTRUCTIONS)
        self.assertIn('resources', init_resp['result']['capabilities'])
        self.assertIn('prompts', init_resp['result']['capabilities'])

        res_list = dispatch_request({'jsonrpc': '2.0', 'id': 2, 'method': 'resources/list'})
        tpl_list = dispatch_request({'jsonrpc': '2.0', 'id': 3, 'method': 'resources/templates/list'})
        prm_list = dispatch_request({'jsonrpc': '2.0', 'id': 4, 'method': 'prompts/list'})
        self.assertEqual(res_list, {'jsonrpc': '2.0', 'id': 2, 'result': {'resources': []}})
        self.assertEqual(tpl_list, {'jsonrpc': '2.0', 'id': 3, 'result': {'resourceTemplates': []}})
        self.assertEqual(prm_list, {'jsonrpc': '2.0', 'id': 4, 'result': {'prompts': []}})

        # 2025-03-26 includes annotations; 2024-11-05 omits them via serve_stdio negotiation.
        tools_new = dispatch_request(
            {'jsonrpc': '2.0', 'id': 5, 'method': 'tools/list'},
            protocol_version='2025-03-26',
        )
        assert tools_new is not None
        self.assertTrue(all('annotations' in t for t in tools_new['result']['tools']))

        in_stream = io.StringIO(
            json.dumps(
                {
                    'jsonrpc': '2.0',
                    'id': 10,
                    'method': 'initialize',
                    'params': {'protocolVersion': '2024-11-05'},
                }
            )
            + '\n'
            + json.dumps({'jsonrpc': '2.0', 'id': 11, 'method': 'tools/list'})
            + '\n'
        )
        out_stream = io.StringIO()
        self.assertEqual(serve_stdio(in_stream, out_stream), 0)
        lines = [json.loads(line) for line in out_stream.getvalue().splitlines() if line]
        self.assertEqual(lines[0]['result']['protocolVersion'], '2024-11-05')
        self.assertTrue(all('annotations' not in t for t in lines[1]['result']['tools']))

    def test_inline_preview_compact_diff_region_and_size_limit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            spec_path = root / 'icon.json'
            png_path = root / 'icon.png'
            patched_path = root / 'icon-patched.json'
            spec = {
                'version': 1,
                'kind': 'grid',
                'rows': ['....', '.OO.', '.OX.', '....'],
                'palette': {'.': None, 'O': '16223D', 'X': '62D8E8'},
            }
            spec_path.write_text(json.dumps(spec), encoding='utf-8')

            # Default render returns inline ImageContent PNG.
            r_default = dispatch_request(
                {
                    'jsonrpc': '2.0',
                    'id': 30,
                    'method': 'tools/call',
                    'params': {
                        'name': 'render_pixel_art',
                        'arguments': {'spec_path': str(spec_path), 'out': str(png_path)},
                    },
                }
            )
            assert r_default is not None
            self.assertFalse(r_default['result']['isError'])
            self.assertEqual(len(r_default['result']['content']), 2)
            img_block = r_default['result']['content'][1]
            self.assertEqual(img_block['type'], 'image')
            self.assertEqual(img_block['mimeType'], 'image/png')
            decoded = base64.b64decode(img_block['data'])
            self.assertTrue(decoded.startswith(b'\x89PNG'))

            # inline_preview="none" omits image.
            r_none = dispatch_request(
                {
                    'jsonrpc': '2.0',
                    'id': 31,
                    'method': 'tools/call',
                    'params': {
                        'name': 'render_pixel_art',
                        'arguments': {
                            'spec_path': str(spec_path),
                            'out': str(root / 'icon2.png'),
                            'inline_preview': 'none',
                        },
                    },
                }
            )
            assert r_none is not None
            self.assertEqual(len(r_none['result']['content']), 1)

            # Default patch returns diff crop + bbox metadata.
            p_diff = dispatch_request(
                {
                    'jsonrpc': '2.0',
                    'id': 32,
                    'method': 'tools/call',
                    'params': {
                        'name': 'patch_pixel_art',
                        'arguments': {
                            'spec_path': str(spec_path),
                            'patch_dsl': 'pal:Y=FFAA22; px:2,2=Y',
                            'allow_region': [2, 2, 1, 1],
                            'out': str(patched_path),
                        },
                    },
                }
            )
            assert p_diff is not None
            self.assertFalse(p_diff['result']['isError'])
            self.assertEqual(len(p_diff['result']['content']), 2)
            p_meta = json.loads(p_diff['result']['content'][0]['text'])
            self.assertEqual(p_meta['inline_preview_mode'], 'diff')
            self.assertIn('inline_preview_bbox', p_meta)

            # Inspect defaults to text-only, and returns image when inline_preview="compact".
            i_none = dispatch_request(
                {
                    'jsonrpc': '2.0',
                    'id': 33,
                    'method': 'tools/call',
                    'params': {'name': 'inspect_pixel_art', 'arguments': {'image': str(png_path)}},
                }
            )
            assert i_none is not None
            self.assertEqual(len(i_none['result']['content']), 1)

            i_img = dispatch_request(
                {
                    'jsonrpc': '2.0',
                    'id': 34,
                    'method': 'tools/call',
                    'params': {
                        'name': 'inspect_pixel_art',
                        'arguments': {
                            'image': str(png_path),
                            'region': [1, 1, 2, 2],
                            'inline_preview': 'compact',
                        },
                    },
                }
            )
            assert i_img is not None
            self.assertEqual(len(i_img['result']['content']), 2)

            # Invalid inline_preview value returns isError=True.
            bad_prev = dispatch_request(
                {
                    'jsonrpc': '2.0',
                    'id': 35,
                    'method': 'tools/call',
                    'params': {
                        'name': 'render_pixel_art',
                        'arguments': {
                            'spec_path': str(spec_path),
                            'out': str(root / 'bad.png'),
                            'inline_preview': 'gif',
                        },
                    },
                }
            )
            assert bad_prev is not None
            self.assertTrue(bad_prev['result']['isError'])

            # Hard byte-limit auto-omission guard.
            tiny_img = Image.new('RGBA', (8, 8), (255, 0, 0, 255))
            omitted_block, omitted_meta = _encode_inline_png(
                tiny_img, mode='compact', max_bytes=10
            )
            self.assertIsNone(omitted_block)
            self.assertTrue(omitted_meta['inline_preview_omitted'])
            self.assertEqual(omitted_meta['inline_preview_omitted_reason'], 'size_limit')


if __name__ == '__main__':
    unittest.main()
