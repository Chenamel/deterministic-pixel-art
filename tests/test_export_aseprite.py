"""Unit tests for pure-Python native `.aseprite` writer and inspector."""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import hashlib
import json
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[1]
RECIPES_DIR = REPO_ROOT / 'recipes'
SRC_DIR = REPO_ROOT / 'src'
for p in (str(RECIPES_DIR), str(SRC_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

import export_aseprite as ase
from pixelart.spec import render


class TestExportAseprite(unittest.TestCase):
    def test_header_magic_and_determinism(self):
        img = Image.new('RGBA', (16, 16), (0, 0, 0, 0))
        for y in range(4, 12):
            for x in range(4, 12):
                img.putpixel((x, y), (220, 60, 40, 255))

        frames = [ase.AsepriteFrame(125, (ase.AsepriteCel(0, img),))]
        raw1 = ase.encode_aseprite(16, 16, frames)
        raw2 = ase.encode_aseprite(16, 16, frames)

        # Cross-run byte-for-byte determinism
        self.assertEqual(raw1, raw2)
        self.assertEqual(
            hashlib.sha256(raw1).hexdigest(),
            hashlib.sha256(raw2).hexdigest(),
        )

        # Verify 128-byte header magic & fields directly via struct
        file_size, magic, n_frames, w, h, bpp, flags = struct.unpack_from('<IHHHHHI', raw1, 0)
        self.assertEqual(file_size, len(raw1))
        self.assertEqual(magic, 0xA5E0)
        self.assertEqual(n_frames, 1)
        self.assertEqual((w, h), (16, 16))
        self.assertEqual(bpp, 32)
        self.assertEqual(flags, 1)

        # Verify parsed inspection matches
        parsed = ase.parse_aseprite_bytes(raw1, include_images=True)
        self.assertEqual(parsed['header']['magic'], '0xA5E0')
        self.assertEqual(parsed['header']['pixel_ratio'], [1, 1])
        self.assertEqual(parsed['frames'][0]['duration_ms'], 125)
        # Auto-cropped bbox should be x=4, y=4, w=8, h=8
        cel_meta = parsed['frames'][0]['cels'][0]
        self.assertEqual((cel_meta['x'], cel_meta['y']), (4, 4))
        self.assertEqual((cel_meta['width'], cel_meta['height']), (8, 8))
        self.assertEqual(cel_meta['cel_type'], ase.CEL_TYPE_COMPRESSED)
        # 100% lossless RGBA pixel match
        self.assertEqual(
            parsed['frames'][0]['layer_images'][0].tobytes(),
            img.tobytes(),
        )

    def test_multilayer_palette_and_empty_cel(self):
        bg = Image.new('RGBA', (12, 10), (30, 40, 60, 255))
        fg = Image.new('RGBA', (12, 10), (0, 0, 0, 0))
        fg.putpixel((2, 3), (255, 220, 80, 255))
        fg.putpixel((9, 7), (255, 255, 255, 180))
        empty = Image.new('RGBA', (12, 10), (0, 0, 0, 0))

        layers = [
            ase.AsepriteLayer('Background', visible=True, opacity=255, blend_mode=0),
            ase.AsepriteLayer('Highlights_高亮', visible=True, opacity=200, blend_mode=0),
            ase.AsepriteLayer('HiddenGuide', visible=False, opacity=128, blend_mode=0),
        ]
        palette = [
            ase.AsepritePaletteEntry((30, 40, 60, 255), 'night_bg'),
            ase.AsepritePaletteEntry((255, 220, 80, 255), 'gold'),
            ase.AsepritePaletteEntry((255, 255, 255, 180), 'sparkle'),
        ]
        frames = [
            ase.AsepriteFrame(
                100,
                (
                    ase.AsepriteCel(0, bg),
                    ase.AsepriteCel(1, fg),
                    ase.AsepriteCel(2, empty),
                ),
            )
        ]

        raw = ase.encode_aseprite(12, 10, frames, layers=layers, palette=palette)
        parsed = ase.parse_aseprite_bytes(raw, include_images=True)

        self.assertEqual(len(parsed['layers']), 3)
        self.assertEqual(parsed['layers'][0]['name'], 'Background')
        self.assertEqual(parsed['layers'][1]['name'], 'Highlights_高亮')
        self.assertEqual(parsed['layers'][1]['opacity'], 200)
        self.assertFalse(parsed['layers'][2]['visible'])

        # Empty cel is omitted from binary chunks
        cel_layers = [c['layer_index'] for c in parsed['frames'][0]['cels']]
        self.assertEqual(cel_layers, [0, 1])

        # Palette names and RGBA round-trip
        self.assertEqual(len(parsed['palette']), 3)
        self.assertEqual(parsed['palette'][0]['name'], 'night_bg')
        self.assertEqual(parsed['palette'][1]['rgba'], [255, 220, 80, 255])
        self.assertEqual(parsed['palette'][2]['rgba'], [255, 255, 255, 180])

        # Exact pixel match per layer
        self.assertEqual(parsed['frames'][0]['layer_images'][0].tobytes(), bg.tobytes())
        self.assertEqual(parsed['frames'][0]['layer_images'][1].tobytes(), fg.tobytes())

    def test_multiframe_tags_and_animation_json_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            frame_imgs = []
            for idx, rgba in enumerate(
                [
                    (200, 40, 40, 255),
                    (40, 200, 40, 255),
                    (40, 80, 220, 255),
                    (240, 220, 40, 255),
                ]
            ):
                im = Image.new('RGBA', (8, 8), (0, 0, 0, 0))
                im.putpixel((idx, idx), rgba)
                im.save(root / f'f{idx}.png')
                frame_imgs.append(im)

            anim_manifest = {
                'version': 1,
                'kind': 'png-animation',
                'frames': [
                    {'image': 'f0.png', 'duration_ms': 100},
                    {'image': 'f1.png', 'duration_ms': 120},
                    {'image': 'f2.png', 'duration_ms': 80},
                    {'image': 'f3.png', 'duration_ms': 160},
                ],
                'actions': [
                    {'name': 'idle', 'range': [0, 2], 'direction': 'forward'},
                    {'name': 'walk', 'range': [1, 4], 'direction': 'pingpong'},
                    {'name': 'recoil', 'range': [2, 4], 'direction': 'reverse'},
                ],
            }
            anim_path = root / 'animation.json'
            anim_path.write_text(json.dumps(anim_manifest), encoding='utf-8')
            out_a = root / 'out_a.aseprite'
            out_b = root / 'out_b.aseprite'

            rep_a = ase.export_from_animation(anim_path, out_a)
            rep_b = ase.export_from_animation(anim_path, out_b)

            self.assertTrue(rep_a['verified'])
            self.assertEqual(rep_a['sha256'], rep_b['sha256'])
            self.assertEqual(out_a.read_bytes(), out_b.read_bytes())

            parsed = ase.inspect_aseprite(out_a, include_images=True)
            self.assertEqual(parsed['header']['frames'], 4)
            self.assertEqual(
                [f['duration_ms'] for f in parsed['frames']],
                [100, 120, 80, 160],
            )
            self.assertEqual(
                [(t['name'], t['from_frame'], t['to_frame'], t['direction']) for t in parsed['tags']],
                [
                    ('idle', 0, 1, 'forward'),
                    ('walk', 1, 3, 'pingpong'),
                    ('recoil', 2, 3, 'reverse'),
                ],
            )
            for idx, expected in enumerate(frame_imgs):
                self.assertEqual(
                    parsed['frames'][idx]['layer_images'][0].tobytes(),
                    expected.tobytes(),
                )

    def test_spec_and_png_cli_and_inspect(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            spec = {
                'version': 1,
                'kind': 'grid',
                'palette': {
                    '.': '#00000000',
                    'A': '#FF5500',
                    'B': '#00AAFF',
                },
                'rows': [
                    '..AA..',
                    '.ABBA.',
                    '..BB..',
                ],
            }
            spec_path = root / 'sprite.json'
            spec_path.write_text(json.dumps(spec), encoding='utf-8')
            out_spec = root / 'from_spec.aseprite'

            proc = subprocess.run(
                [
                    sys.executable,
                    '-B',
                    str(RECIPES_DIR / 'export_aseprite.py'),
                    '--spec',
                    str(spec_path),
                    '--out',
                    str(out_spec),
                ],
                capture_output=True,
                text=True,
                check=True,
            )
            payload = json.loads(proc.stdout)
            self.assertTrue(payload['verified'])
            self.assertEqual((payload['width'], payload['height']), (6, 3))

            expected_img = render(spec).convert('RGBA')
            inspected = ase.inspect_aseprite(out_spec, include_images=True)
            self.assertEqual(
                inspected['frames'][0]['composite_image'].tobytes(),
                expected_img.tobytes(),
            )
            pal_names = [e['name'] for e in inspected['palette']]
            self.assertIn('A', pal_names)
            self.assertIn('B', pal_names)

            # Test --png and --inspect CLI
            png_path = root / 'single.png'
            expected_img.save(png_path)
            out_png = root / 'from_png.aseprite'
            subprocess.run(
                [
                    sys.executable,
                    '-B',
                    str(RECIPES_DIR / 'export_aseprite.py'),
                    '--png',
                    str(png_path),
                    '--out',
                    str(out_png),
                ],
                capture_output=True,
                text=True,
                check=True,
            )
            inspect_proc = subprocess.run(
                [
                    sys.executable,
                    '-B',
                    str(RECIPES_DIR / 'export_aseprite.py'),
                    '--inspect',
                    str(out_png),
                ],
                capture_output=True,
                text=True,
                check=True,
            )
            inspect_json = json.loads(inspect_proc.stdout)
            self.assertEqual(inspect_json['header']['magic'], '0xA5E0')
            self.assertEqual(
                inspect_json['frames'][0]['composite_sha256'],
                hashlib.sha256(expected_img.tobytes()).hexdigest(),
            )


if __name__ == '__main__':
    unittest.main()
