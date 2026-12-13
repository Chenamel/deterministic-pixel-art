"""Unit tests for recipes/autotile.py (Dual-Grid 5->16, Blob47 13->47, Godot/Tiled export)."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from recipes import autotile


class TestDualGrid(unittest.TestCase):
    def test_synthesize_dual_grid_16_tiles_and_rotations(self):
        seeds = autotile.make_procedural_dual_grid_seeds(theme="grass", tile_size=16)
        atlas, layout = autotile.synthesize_dual_grid(seeds)

        self.assertEqual(atlas.size, (64, 64))
        self.assertEqual(atlas.mode, "RGBA")
        self.assertEqual(layout["mode"], "dual_grid")
        self.assertEqual(len(layout["tiles"]), 16)
        self.assertEqual(len(layout["bitmask_table"]), 16)

        # Verify binary alpha (no antialiasing)
        alphas = set(atlas.getchannel("A").tobytes())
        self.assertTrue(alphas.issubset({0, 255}))

        # Verify mask 0 is empty and mask 15 is full
        tile_0 = atlas.crop((0, 0, 16, 16))
        self.assertEqual(set(tile_0.getchannel("A").tobytes()), {0})
        tile_15 = atlas.crop((48, 48, 64, 64))
        self.assertEqual(set(tile_15.getchannel("A").tobytes()), {255})

        # Verify single_corner (mask 1 -> TL) rotated 90 CW equals mask 2 (TR)
        tile_1 = atlas.crop((16, 0, 32, 16))
        tile_2 = atlas.crop((32, 0, 48, 16))
        self.assertEqual(
            tile_1.transpose(Image.Transpose.ROTATE_270).tobytes(),
            tile_2.tobytes(),
        )

    def test_dual_grid_determinism_and_stone_theme(self):
        b1 = autotile.generate_example_bundle(mode="dual_grid", theme="stone", tile_size=16)
        b2 = autotile.generate_example_bundle(mode="dual_grid", theme="stone", tile_size=16)
        self.assertEqual(set(b1.keys()), set(b2.keys()))
        for key in b1:
            raw1 = b1[key] if isinstance(b1[key], bytes) else b1[key].encode("utf-8")
            raw2 = b2[key] if isinstance(b2[key], bytes) else b2[key].encode("utf-8")
            self.assertEqual(
                hashlib.sha256(raw1).hexdigest(),
                hashlib.sha256(raw2).hexdigest(),
                f"Non-deterministic output for {key}",
            )


class TestBlob47(unittest.TestCase):
    def test_reduction_table_256_to_47(self):
        self.assertEqual(len(autotile.BLOB47_REDUCTION_256), 256)
        unique_masks = set(autotile.BLOB47_REDUCTION_256)
        self.assertEqual(len(unique_masks), 47)
        self.assertEqual(unique_masks, autotile.BLOB47_CANONICAL_MASKS)

        # Diagonal bits without both adjacent cardinals must be stripped
        self.assertEqual(autotile.reduce_blob47_mask(autotile.BIT_NE), 0)
        self.assertEqual(
            autotile.reduce_blob47_mask(autotile.BIT_N | autotile.BIT_NE),
            autotile.BIT_N,
        )
        # Diagonal bit with both adjacent cardinals must be preserved
        ne_valid = autotile.BIT_N | autotile.BIT_E | autotile.BIT_NE
        self.assertEqual(autotile.reduce_blob47_mask(ne_valid), ne_valid)

    def test_synthesize_blob47_12x4_and_quadrants(self):
        seeds = autotile.make_procedural_blob47_seeds(theme="grass", tile_size=16)
        self.assertEqual(len(seeds), 13)
        atlas, layout = autotile.synthesize_blob47(seeds)

        self.assertEqual(atlas.size, (192, 64))
        self.assertEqual(layout["columns"], 12)
        self.assertEqual(layout["rows"], 4)
        self.assertEqual(layout["tile_count"], 47)
        self.assertEqual(len(layout["tiles"]), 47)

        # Binary alpha only
        alphas = set(atlas.getchannel("A").tobytes())
        self.assertTrue(alphas.issubset({0, 255}))

        # Slot (11, 3) is the single empty slot in 12x4 layout
        empty_slot = atlas.crop((11 * 16, 3 * 16, 12 * 16, 4 * 16))
        self.assertEqual(set(empty_slot.getchannel("A").tobytes()), {0})

        # Mask 255 (all neighbors) must equal the 'full' seed exactly
        col_full, row_full = layout["mask_to_slot"]["255"]
        full_tile = atlas.crop(
            (col_full * 16, row_full * 16, (col_full + 1) * 16, (row_full + 1) * 16)
        )
        self.assertEqual(full_tile.tobytes(), seeds["full"].tobytes())

    def test_blob47_determinism(self):
        b1 = autotile.generate_example_bundle(mode="blob47", theme="grass", tile_size=16)
        b2 = autotile.generate_example_bundle(mode="blob47", theme="grass", tile_size=16)
        for key in b1:
            raw1 = b1[key] if isinstance(b1[key], bytes) else b1[key].encode("utf-8")
            raw2 = b2[key] if isinstance(b2[key], bytes) else b2[key].encode("utf-8")
            self.assertEqual(
                hashlib.sha256(raw1).hexdigest(),
                hashlib.sha256(raw2).hexdigest(),
            )


class TestEngineExportersAndCLI(unittest.TestCase):
    def test_godot_tres_blob47_and_dual_grid(self):
        for mode, expected_tiles, expected_mode in (("blob47", 47, 0), ("dual_grid", 16, 1)):
            bundle = autotile.generate_example_bundle(mode=mode, theme="grass", tile_size=16)
            tres = bundle[f"grass_{mode}.tres"]
            self.assertIn('[gd_resource type="TileSet" load_steps=4 format=3]', tres)
            self.assertIn('[sub_resource type="CanvasTexture" id="CanvasTexture_nearest"]', tres)
            self.assertIn("texture_filter = 1", tres)
            self.assertIn(f"terrain_set_0/mode = {expected_mode}", tres)
            self.assertIn("terrains_peering_bit/", tres)
            # Count declared tile entries "<col>:<row>/0 = 0"
            tile_lines = [line for line in tres.splitlines() if line.endswith("/0 = 0")]
            self.assertEqual(len(tile_lines), expected_tiles)

    def test_tiled_tsx_xml_structure(self):
        for mode, expected_wang_type, expected_count in (
            ("blob47", "mixed", 47),
            ("dual_grid", "corner", 16),
        ):
            bundle = autotile.generate_example_bundle(mode=mode, theme="stone", tile_size=16)
            tsx = bundle[f"stone_{mode}.tsx"]
            root = ET.fromstring(tsx)
            self.assertEqual(root.tag, "tileset")
            self.assertEqual(root.attrib["tilewidth"], "16")
            self.assertEqual(root.attrib["tileheight"], "16")
            img = root.find("image")
            self.assertIsNotNone(img)
            wangset = root.find("./wangsets/wangset")
            self.assertIsNotNone(wangset)
            self.assertEqual(wangset.attrib["type"], expected_wang_type)
            wangtiles = wangset.findall("wangtile")
            self.assertEqual(len(wangtiles), expected_count)
            for wt in wangtiles:
                parts = wt.attrib["wangid"].split(",")
                self.assertEqual(len(parts), 8)
                self.assertTrue(all(p in ("0", "1") for p in parts))

    def test_cli_generates_complete_bundle(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "out"
            rc = autotile.main(
                ["--mode", "blob47", "--theme", "stone", "--tile-size", "16", "--out-dir", str(out_dir)]
            )
            self.assertEqual(rc, 0)
            self.assertTrue((out_dir / "stone_blob47_atlas.png").is_file())
            self.assertTrue((out_dir / "layout.json").is_file())
            self.assertTrue((out_dir / "stone_blob47.tres").is_file())
            self.assertTrue((out_dir / "stone_blob47.tsx").is_file())
            layout = json.loads((out_dir / "layout.json").read_text(encoding="utf-8"))
            self.assertEqual(layout["tile_count"], 47)


if __name__ == "__main__":
    unittest.main()
