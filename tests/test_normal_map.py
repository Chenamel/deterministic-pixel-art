"""Unit tests for recipes/normal_map.py (Meijster EDT, Sobel normal map, Bayer relight)."""
from __future__ import annotations

import hashlib
import math
from pathlib import Path
import sys
import tempfile
import unittest

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from recipes import normal_map


def _bruteforce_edt(alpha: bytes, w: int, h: int) -> list[float]:
    """Exact O(W^2 * H^2) reference EDT treating canvas border as outside."""
    zeros = []
    for y in range(-1, h + 1):
        for x in range(-1, w + 1):
            if x < 0 or x >= w or y < 0 or y >= h or alpha[y * w + x] == 0:
                zeros.append((x, y))
    out = [0.0] * (w * h)
    for y in range(h):
        for x in range(w):
            if alpha[y * w + x] == 0:
                out[y * w + x] = 0.0
            else:
                best = 1e18
                for zx, zy in zeros:
                    d2 = (x - zx) * (x - zx) + (y - zy) * (y - zy)
                    if d2 < best:
                        best = d2
                out[y * w + x] = math.sqrt(best)
    return out


class TestMeijsterEDT(unittest.TestCase):
    def test_exact_match_against_bruteforce_on_concave_shape(self):
        w, h = 17, 15
        alpha = bytearray(w * h)
        # Concave C-shape with an internal hole
        for y in range(2, 13):
            for x in range(2, 15):
                if 5 <= x <= 11 and 5 <= y <= 9:
                    continue
                if x >= 11 and 6 <= y <= 8:
                    continue
                alpha[y * w + x] = 255

        fast = normal_map.meijster_edt_2d(bytes(alpha), w, h, border_is_outside=True)
        ref = _bruteforce_edt(bytes(alpha), w, h)
        max_err = max(abs(a - b) for a, b in zip(fast, ref))
        self.assertLess(max_err, 1e-6)


class TestNormalMapAndRelight(unittest.TestCase):
    def _make_disc_sprite(self, size: int = 32) -> Image.Image:
        buf = bytearray(size * size * 4)
        cx = cy = size * 0.5
        r = size * 0.40
        for y in range(size):
            for x in range(size):
                if math.hypot((x + 0.5) - cx, (y + 0.5) - cy) <= r:
                    p = (y * size + x) * 4
                    buf[p : p + 4] = bytes((128, 128, 128, 255))
        return Image.frombytes("RGBA", (size, size), bytes(buf))

    def test_convex_dome_normal_directions_opengl_and_directx(self):
        disc = self._make_disc_sprite(32)
        n_gl = normal_map.generate_normal_map(disc, detail_weight=0.0, strength=2.5, flip_y=False)
        n_dx = normal_map.generate_normal_map(disc, detail_weight=0.0, strength=2.5, flip_y=True)

        # Transparent corner stays alpha=0
        self.assertEqual(n_gl.getpixel((0, 0))[3], 0)

        # Center points outward (+Z)
        cr, cg, cb, ca = n_gl.getpixel((16, 16))
        self.assertEqual(ca, 255)
        self.assertGreater(cb, 240)
        self.assertLess(abs(cr - 128), 10)
        self.assertLess(abs(cg - 128), 10)

        # Left slope points -X (R < 128), right slope points +X (R > 128)
        self.assertLess(n_gl.getpixel((6, 16))[0], 115)
        self.assertGreater(n_gl.getpixel((25, 16))[0], 140)

        # Top slope: OpenGL +Y up (G > 128), DirectX +Y down (G < 128)
        self.assertGreater(n_gl.getpixel((16, 6))[1], 140)
        self.assertLess(n_dx.getpixel((16, 6))[1], 115)

        # Bottom slope: OpenGL -Y down (G < 128), DirectX +Y down (G > 128)
        self.assertLess(n_gl.getpixel((16, 25))[1], 115)
        self.assertGreater(n_dx.getpixel((16, 25))[1], 140)

    def test_relight_strict_palette_lock_and_light_direction(self):
        disc = self._make_disc_sprite(32)
        n_gl = normal_map.generate_normal_map(disc, detail_weight=0.15, strength=2.5, flip_y=False)
        palette = ["#1a1c2c", "#3b5dc9", "#41a6f6", "#73eff7"]
        allowed = {(0, 0, 0, 0)} | {
            (int(c[1:3], 16), int(c[3:5], 16), int(c[5:7], 16), 255) for c in palette
        }

        lit_left = normal_map.relight(n_gl, palette, light_dir=(-0.8, 0.2, 0.5), dither=True)
        lit_right = normal_map.relight(n_gl, palette, light_dir=(0.8, 0.2, 0.5), dither=True)

        # Strict palette lock + binary alpha
        for img in (lit_left, lit_right):
            raw = img.tobytes()
            colors = {
                (raw[i], raw[i + 1], raw[i + 2], raw[i + 3])
                for i in range(0, len(raw), 4)
            }
            self.assertTrue(colors.issubset(allowed))

        # Left-lit average luminance on left half > right half; opposite for right-lit
        def _half_luma(img: Image.Image, left: bool) -> float:
            total = 0.0
            count = 0
            xs = range(0, 16) if left else range(16, 32)
            for y in range(32):
                for x in xs:
                    r, g, b, a = img.getpixel((x, y))
                    if a > 0:
                        total += 0.299 * r + 0.587 * g + 0.114 * b
                        count += 1
            return total / max(1, count)

        self.assertGreater(_half_luma(lit_left, True), _half_luma(lit_left, False))
        self.assertGreater(_half_luma(lit_right, False), _half_luma(lit_right, True))

        # DirectX normal map relit with flip_y=True matches OpenGL relit
        n_dx = normal_map.generate_normal_map(disc, detail_weight=0.15, strength=2.5, flip_y=True)
        lit_dx = normal_map.relight(
            n_dx, palette, light_dir=(-0.8, 0.2, 0.5), dither=True, flip_y=True
        )
        self.assertEqual(lit_left.tobytes(), lit_dx.tobytes())

    def test_byte_level_determinism_and_cli(self):
        disc = self._make_disc_sprite(32)
        n1 = normal_map.generate_normal_map(disc)
        n2 = normal_map.generate_normal_map(disc)
        self.assertEqual(
            hashlib.sha256(normal_map.encode_png_deterministic(n1)).hexdigest(),
            hashlib.sha256(normal_map.encode_png_deterministic(n2)).hexdigest(),
        )

        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "nmap"
            rc = normal_map.main(["--out-dir", str(out_dir)])
            self.assertEqual(rc, 0)
            self.assertTrue((out_dir / "normal.png").is_file())
            self.assertTrue((out_dir / "relit.png").is_file())


if __name__ == "__main__":
    unittest.main()
