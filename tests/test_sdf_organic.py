"""Unit tests for recipes/sdf_organic.py (Fixed-Point SDF + smin CSG + DPA JSON v1)."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
SRC_ROOT = REPO_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from pixelart import render as dpa_render
from recipes import sdf_organic


class TestSDFPrimitivesAndCSG(unittest.TestCase):
    def test_primitives_sign_and_values(self):
        c = sdf_organic.circle(10.0, 10.0, 5.0)
        self.assertAlmostEqual(c(10.0, 10.0), -5.0, places=5)
        self.assertAlmostEqual(c(15.0, 10.0), 0.0, places=5)
        self.assertAlmostEqual(c(18.0, 10.0), 3.0, places=5)

        e = sdf_organic.ellipse(10.0, 10.0, 6.0, 4.0)
        self.assertLess(e(10.0, 10.0), 0.0)
        self.assertAlmostEqual(e(16.0, 10.0), 0.0, places=4)
        self.assertGreater(e(20.0, 10.0), 0.0)

        rr = sdf_organic.round_rect(10.0, 10.0, 6.0, 4.0, 1.5)
        self.assertLess(rr(10.0, 10.0), 0.0)
        self.assertAlmostEqual(rr(16.0, 10.0), 0.0, places=5)
        self.assertGreater(rr(17.0, 15.0), 0.0)

        cap = sdf_organic.capsule(4.0, 10.0, 16.0, 10.0, 2.0)
        self.assertAlmostEqual(cap(10.0, 10.0), -2.0, places=5)
        self.assertAlmostEqual(cap(10.0, 12.0), 0.0, places=5)
        self.assertAlmostEqual(cap(19.0, 10.0), 1.0, places=5)

        seg = sdf_organic.segment(4.0, 10.0, 16.0, 10.0, thickness=2.0)
        self.assertAlmostEqual(seg(10.0, 10.0), -1.0, places=5)
        self.assertAlmostEqual(seg(10.0, 11.0), 0.0, places=5)

    def test_csg_boolean_and_smin(self):
        a = sdf_organic.circle(8.0, 10.0, 4.0)
        b = sdf_organic.circle(12.0, 10.0, 4.0)

        u = sdf_organic.union(a, b)
        self.assertAlmostEqual(u(10.0, 10.0), -2.0, places=5)

        sub = sdf_organic.subtract(a, b)
        self.assertGreater(sub(12.0, 10.0), 0.0)
        self.assertLess(sub(5.0, 10.0), 0.0)

        inter = sdf_organic.intersect(a, b)
        self.assertLess(inter(10.0, 10.0), 0.0)
        self.assertGreater(inter(5.0, 10.0), 0.0)

        sm = sdf_organic.smin(a, b, k=3.0)
        # Smooth union must be strictly smoother (<= hard union) near the seam
        self.assertLess(sm(10.0, 13.5), u(10.0, 13.5))


class TestOrganicPresetsAndDPACompatibility(unittest.TestCase):
    def test_all_three_presets_topology_alpha_and_dpa_grid(self):
        for name, (gen_fn, default_size) in sdf_organic.PRESET_GENERATORS.items():
            with self.subTest(preset=name):
                img, spec = gen_fn(size=default_size, seed=0, dither=True)
                self.assertEqual(img.size, (default_size, default_size))
                self.assertEqual(img.mode, "RGBA")

                # 100% binary alpha: zero semi-transparent pixels (no antialiasing)
                alphas = set(img.getchannel("A").tobytes())
                self.assertEqual(alphas, {0, 255})

                # 0 isolated noise pixels and single 4-connected component
                self.assertEqual(sdf_organic.count_isolated_pixels(img), 0)
                self.assertEqual(sdf_organic.count_connected_components(img), 1)

                # Valid DPA JSON v1 grid spec that renders pixel-identically via pixelart.render
                self.assertEqual(spec["version"], 1)
                self.assertEqual(spec["kind"], "grid")
                self.assertEqual(spec["size"], [default_size, default_size])
                rendered = dpa_render(spec)
                self.assertEqual(rendered.tobytes(), img.tobytes())

    def test_byte_level_determinism(self):
        img1, spec1 = sdf_organic.generate_rpg_tree(size=48, seed=7, dither=True)
        img2, spec2 = sdf_organic.generate_rpg_tree(size=48, seed=7, dither=True)
        h1 = hashlib.sha256(sdf_organic.encode_png_deterministic(img1)).hexdigest()
        h2 = hashlib.sha256(sdf_organic.encode_png_deterministic(img2)).hexdigest()
        self.assertEqual(h1, h2)
        self.assertEqual(
            json.dumps(spec1, sort_keys=True),
            json.dumps(spec2, sort_keys=True),
        )

    def test_dither_toggle(self):
        img_on, _ = sdf_organic.generate_boulder(size=32, seed=0, dither=True)
        img_off, _ = sdf_organic.generate_boulder(size=32, seed=0, dither=False)
        self.assertEqual(set(img_on.getchannel("A").tobytes()), {0, 255})
        self.assertEqual(set(img_off.getchannel("A").tobytes()), {0, 255})
        self.assertNotEqual(img_on.tobytes(), img_off.tobytes())

    def test_cli_generates_all_presets(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "organic"
            rc = sdf_organic.main(["--preset", "all", "--out-dir", str(out_dir)])
            self.assertEqual(rc, 0)
            for name in ("rpg_tree", "boulder", "slime"):
                self.assertTrue((out_dir / f"{name}.png").is_file())
                self.assertTrue((out_dir / f"{name}.json").is_file())


if __name__ == "__main__":
    unittest.main()
