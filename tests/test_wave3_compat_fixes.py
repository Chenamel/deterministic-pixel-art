"""Regression tests for Wave 3-C security, Windows/GBK compat, and exporter fixes."""

from __future__ import annotations

import io
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest import mock

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
RECIPES_DIR = REPO_ROOT / 'recipes'
if str(RECIPES_DIR) not in sys.path:
    sys.path.insert(0, str(RECIPES_DIR))

from recipes import (
    _common,
    anim_rig,
    autotile,
    export_aseprite,
    iso_scene,
    normal_map,
    oklab_palette,
    sdf_organic,
    studio,
)


class TestP01StudioDomXss(unittest.TestCase):
    def test_render_asset_lists_uses_dom_apis_not_innerhtml(self) -> None:
        html = studio.render_studio_html(None)
        start = html.index('function renderAssetLists()')
        end = html.index('async function prepareAnimationFrames()')
        body = html[start:end]
        self.assertNotIn('.innerHTML', body)
        self.assertIn('createAssetItemElement', body)
        self.assertIn('document.createElement', html)
        self.assertIn('nameSpan.textContent =', html)
        self.assertIn('nameSpan.title =', html)

    def test_offline_bundle_escapes_script_closing_tag(self) -> None:
        bundle = {
            'scan': {
                'root': 'test',
                'revision': '0' * 16,
                'truncated': False,
                'images': [
                    {
                        'path': '</script><img src=x onerror=alert(1)>.png',
                        'name': 'xss.png',
                        'width': 1,
                        'height': 1,
                        'bytes': 10,
                        'mtime_ns': 1,
                        'is_preview': False,
                    }
                ],
                'specs': [],
                'aseprite': [],
                'animations': [],
                'layouts': [],
            },
            'images': {},
        }
        html = studio.render_studio_html(bundle)
        self.assertNotIn('</script><img src=x', html)
        self.assertIn('<\\/script><img src=x', html)


class TestP04ConfigureStdio(unittest.TestCase):
    def test_configure_stdio_prefers_utf8_replace_and_degrades_gracefully(self) -> None:
        calls: list[dict] = []

        class GoodStream:
            def reconfigure(self, **kwargs):
                calls.append(kwargs)

        class FallbackStream:
            def __init__(self) -> None:
                self.calls: list[dict] = []

            def reconfigure(self, **kwargs):
                self.calls.append(kwargs)
                if 'encoding' in kwargs:
                    raise LookupError('no utf-8')

        fallback = FallbackStream()
        with mock.patch.object(sys, 'stdout', GoodStream()), mock.patch.object(
            sys, 'stderr', fallback
        ):
            _common.configure_stdio()

        self.assertEqual(calls, [{'encoding': 'utf-8', 'errors': 'replace'}])
        self.assertEqual(
            fallback.calls,
            [{'encoding': 'utf-8', 'errors': 'replace'}, {'errors': 'replace'}],
        )

    def test_configure_stdio_handles_stringio_without_reconfigure(self) -> None:
        with mock.patch.object(sys, 'stdout', io.StringIO()), mock.patch.object(
            sys, 'stderr', io.StringIO()
        ):
            _common.configure_stdio()

    def test_all_cli_modules_expose_and_call_configure_stdio(self) -> None:
        for mod in (
            studio,
            anim_rig,
            autotile,
            export_aseprite,
            iso_scene,
            oklab_palette,
            sdf_organic,
            normal_map,
        ):
            self.assertTrue(
                callable(getattr(mod, 'configure_stdio', None)),
                f'{mod.__name__} missing configure_stdio',
            )

        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / 'gbk_out'
            with mock.patch.object(autotile, 'configure_stdio') as m_auto:
                rc = autotile.main(['--mode', 'dual_grid', '--out-dir', str(out_dir)])
                self.assertEqual(rc, 0)
                m_auto.assert_called_once()


class TestP11NormalMapPaddingAndLimit(unittest.TestCase):
    def test_1x1_solid_pixel_is_exact_flat_normal(self) -> None:
        px = Image.new('RGBA', (1, 1), (128, 128, 128, 255))
        for border_is_outside in (True, False):
            n = normal_map.generate_normal_map(
                px, detail_weight=0.0, strength=2.0, border_is_outside=border_is_outside
            )
            self.assertEqual(n.getpixel((0, 0)), (128, 128, 255, 255))

    def test_2x2_solid_pixels_no_border_distortion(self) -> None:
        img = Image.new('RGBA', (2, 2), (128, 128, 128, 255))
        # border_is_outside=False -> replicated edges -> flat normal everywhere
        n_flat = normal_map.generate_normal_map(
            img, detail_weight=0.0, strength=2.0, border_is_outside=False
        )
        for y in range(2):
            for x in range(2):
                self.assertEqual(n_flat.getpixel((x, y)), (128, 128, 255, 255))

        # border_is_outside=True -> symmetric convex dome across all 4 corners
        n_dome = normal_map.generate_normal_map(
            img, detail_weight=0.0, strength=2.0, border_is_outside=True
        )
        tl = n_dome.getpixel((0, 0))
        tr = n_dome.getpixel((1, 0))
        bl = n_dome.getpixel((0, 1))
        br = n_dome.getpixel((1, 1))
        self.assertLess(tl[0], 128)
        self.assertGreater(tr[0], 128)
        self.assertGreater(tl[1], 128)
        self.assertLess(bl[1], 128)
        self.assertEqual(tl[0] + tr[0], 255)
        self.assertEqual(bl[0] + br[0], 255)
        self.assertEqual(tl[1] + bl[1], 255)
        self.assertEqual(tr[1] + br[1], 255)

    def test_max_pixels_guard_and_allow_large_override(self) -> None:
        self.assertEqual(normal_map.MAX_PIXELS, 4_194_304)
        img = Image.new('RGBA', (5, 5), (120, 140, 160, 255))
        with mock.patch.object(normal_map, 'MAX_PIXELS', 16):
            with self.assertRaises(ValueError):
                normal_map.generate_normal_map(img)
            res = normal_map.generate_normal_map(img, allow_large=True)
            self.assertEqual(res.size, (5, 5))

            with tempfile.TemporaryDirectory() as tmp:
                inp = Path(tmp) / 'in.png'
                out_dir = Path(tmp) / 'out'
                img.save(inp)
                with self.assertRaises(ValueError):
                    normal_map.main(['--input', str(inp), '--out-dir', str(out_dir)])
                rc = normal_map.main(
                    ['--input', str(inp), '--out-dir', str(out_dir), '--allow-large']
                )
                self.assertEqual(rc, 0)


class TestP12AndP212AsepriteFixes(unittest.TestCase):
    def test_dirty_transparent_pixels_verify_cleanly(self) -> None:
        img = Image.new('RGBA', (6, 6), (255, 0, 128, 0))
        # Place opaque pixels with a dirty transparent hole inside bbox
        img.putpixel((1, 1), (20, 180, 240, 255))
        img.putpixel((4, 4), (240, 180, 20, 255))
        img.putpixel((2, 2), (99, 88, 77, 0))

        with tempfile.TemporaryDirectory() as tmp:
            out_ase = Path(tmp) / 'dirty.aseprite'
            report = export_aseprite.write_aseprite(
                out_ase,
                6,
                6,
                (export_aseprite.AsepriteFrame(100, (export_aseprite.AsepriteCel(0, img),)),),
                verify=True,
            )
            self.assertTrue(report['verified'])

    def test_malformed_palette_index_raises_pixel_art_error(self) -> None:
        img = Image.new('RGBA', (2, 2), (10, 20, 30, 255))
        valid = bytearray(
            export_aseprite.encode_aseprite(
                2,
                2,
                (export_aseprite.AsepriteFrame(100, (export_aseprite.AsepriteCel(0, img),)),),
            )
        )
        # Locate CHUNK_PALETTE (0x2019) in frame 0 (starts at offset 128 + 16 = 144)
        chunk_offset = 128 + 16
        _c_size, c_type = struct.unpack_from('<IH', valid, chunk_offset)
        self.assertEqual(c_type, export_aseprite.CHUNK_PALETTE)
        # Corrupt pal_size=1, first_idx=0, last_idx=5 (last_idx >= pal_size)
        struct.pack_into('<III', valid, chunk_offset + 6, 1, 0, 5)
        with self.assertRaises(export_aseprite.PixelArtError):
            export_aseprite.parse_aseprite_bytes(bytes(valid))


class TestP14AutotileGodotTres(unittest.TestCase):
    def test_godot_tres_load_steps_4_and_escaping_and_mode_validation(self) -> None:
        bundle = autotile.generate_example_bundle(mode='dual_grid', theme='grass', tile_size=8)
        layout = json.loads(bundle['layout.json'])
        tres = autotile.export_godot_tileset_tres(
            layout,
            texture_res_path='res://dir/"quoted"\\tile.png',
            terrain_name='Moss "A"\\B',
        )
        self.assertIn('[gd_resource type="TileSet" load_steps=4 format=3]', tres)
        self.assertIn('path="res://dir/\\"quoted\\"\\\\tile.png"', tres)
        self.assertIn('terrain_set_0/terrain_0/name = "Moss \\"A\\"\\\\B"', tres)

        bad_layout = dict(layout, mode='invalid_mode')
        with self.assertRaises(ValueError):
            autotile.export_godot_tileset_tres(bad_layout)


class TestP15P17P213StudioAndDsh(unittest.TestCase):
    def test_dpa_pin_quoting_non_png_and_force(self) -> None:
        cmd = studio.build_dpa_pin_instruction(
            'my dir/hero (1).webp',
            region=(1, 2, 3, 4),
        )
        self.assertIn("'my dir/hero (1).json'", cmd)
        self.assertIn("'my dir/hero (1)-edited.json'", cmd)
        self.assertIn("'my dir/hero (1).webp'", cmd)
        self.assertIn('--force', cmd)

        client_js = (REPO_ROOT / 'integrations' / 'dsh' / 'client.js').read_text(encoding='utf-8')
        self.assertIn('function stripExtension(', client_js)
        self.assertIn('function quoteShellPath(', client_js)
        self.assertIn(' --force', client_js)

        studio_html = studio.render_studio_html(None)
        self.assertIn('function stripExtension(', studio_html)
        self.assertIn('function quoteShellPath(', studio_html)
        self.assertIn('--force', studio_html)

    def test_scan_directory_truncation_and_dot_path_normalization(self) -> None:
        frames = studio._resolve_animation_frames(
            'anim/animation.json',
            {'frames': ['./f0.png', '.hidden.png', {'image': '..weird.png'}]},
        )
        self.assertEqual([f['image'] for f in frames], ['anim/f0.png', 'anim/.hidden.png', 'anim/..weird.png'])

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for idx in range(5):
                sub = root / f'd{idx}'
                sub.mkdir()
                (sub / f'f{idx}.ase').write_bytes(b'ASE')

            with mock.patch.object(studio, 'MAX_SCAN_FILES', 2):
                res = studio.scan_directory(root)
                self.assertTrue(res['truncated'])
                self.assertEqual(len(res['aseprite']), 2)

            res_full = studio.scan_directory(root)
            self.assertFalse(res_full['truncated'])
            self.assertEqual(len(res_full['aseprite']), 5)

    def test_dsh_package_json_relaxes_node_engine(self) -> None:
        pkg = json.loads(
            (REPO_ROOT / 'integrations' / 'dsh' / 'package.json').read_text(encoding='utf-8')
        )
        self.assertEqual(pkg['engines']['node'], '>=20.0.0')


class TestP210SdfOrganicRampValidation(unittest.TestCase):
    def test_empty_ramp_raises_value_error(self) -> None:
        with self.assertRaises(ValueError):
            sdf_organic.rasterize_sdf(
                8,
                8,
                [{'sdf': sdf_organic.circle(4.0, 4.0, 3.0), 'ramp': []}],
            )
        with self.assertRaises(ValueError):
            sdf_organic.rasterize_sdf(
                8,
                8,
                [{'sdf': sdf_organic.circle(4.0, 4.0, 3.0)}],
            )


if __name__ == '__main__':
    unittest.main()
