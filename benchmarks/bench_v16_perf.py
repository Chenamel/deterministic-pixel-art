"""Micro-benchmark suite for pixelart core engine performance (v1.6)."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import statistics
import sys
import time

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / 'src'
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from pixelart.analysis import inspect_image
from pixelart.core import make_preview, validate
from pixelart.edit import recolor_image, verify_edit
from pixelart.review import review
from pixelart.toolkit import analyze_advisory, compile_state_set


def _make_sprite(w: int, h: int) -> Image.Image:
    img = Image.new('RGBA', (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    pad = max(4, w // 8)
    draw.rectangle((pad, pad, w - pad - 1, h - pad - 1), fill=(24, 28, 36, 255))
    draw.rectangle((pad + 2, pad + 2, w - pad - 3, h - pad - 3), fill=(68, 124, 196, 255))
    draw.rectangle((pad + 6, pad + 6, w // 2, h // 2), fill=(224, 180, 72, 255))
    draw.rectangle((w // 2, h // 2, w - pad - 6, h - pad - 6), fill=(180, 64, 92, 255))
    draw.rectangle((pad + 3, pad + 3, pad + 5, pad + 5), fill=(16, 18, 22, 255))
    draw.rectangle((w // 3, h // 3, w // 3 + 4, h // 3 + 4), fill=(255, 255, 255, 128))
    img.putpixel((2, 2), (255, 240, 120, 255))
    return img


def _make_modified(base: Image.Image, *, outside: bool = False) -> Image.Image:
    out = base.copy()
    w, h = out.size
    draw = ImageDraw.Draw(out)
    draw.rectangle((w // 4, h // 4, w // 2, h // 2), fill=(92, 210, 140, 255))
    if outside:
        draw.rectangle((4, 4, 8, 8), fill=(255, 80, 80, 255))
    return out


def _make_state_set_spec(size: int) -> dict:
    return {
        'version': 1,
        'kind': 'state-set',
        'base': {
            'version': 1,
            'kind': 'draw',
            'size': [size, size],
            'operations': [
                {'op': 'rect', 'x': 4, 'y': 4, 'w': size - 8, 'h': size - 8, 'color': '#20242C'},
                {'op': 'rect', 'x': 6, 'y': 6, 'w': size - 12, 'h': size - 12, 'color': '#447CC4'},
                {'op': 'rect', 'x': 10, 'y': 10, 'w': size // 3, 'h': size // 3, 'color': '#E0B448'},
            ],
        },
        'regions': {
            'body': [6, 6, size - 12, size - 12],
            'badge': [10, 10, size // 3, size // 3],
        },
        'states': {
            'idle': {},
            'active': {
                'region_recolor': [
                    {'region': 'badge', 'map': {'#E0B448': '#5CD28C'}},
                ],
                'patches': [
                    {
                        'id': 'glow',
                        'region': 'badge',
                        'ops': [{'op': 'rect', 'x': 12, 'y': 12, 'w': 4, 'h': 4, 'color': '#FFFFFF'}],
                    }
                ],
            },
        },
    }


def _bench(fn, *, repeats: int = 5, warmup: int = 1) -> float:
    for _ in range(warmup):
        t0 = time.perf_counter()
        fn()
        if time.perf_counter() - t0 > 1.5:
            repeats = 1
            break
    times = []
    for _ in range(repeats):
        t0 = time.perf_counter()
        fn()
        times.append((time.perf_counter() - t0) * 1000.0)
    return round(statistics.median(times), 3)


def run_benchmarks(include_128_state_set: bool = True) -> dict[str, float]:
    img128 = _make_sprite(128, 128)
    mod128_in = _make_modified(img128, outside=False)
    mod128_out = _make_modified(img128, outside=True)
    regions128 = [[32, 32, 64, 64]]
    recolor_map = {
        '#447CC4': '#38A89D',
        '#E0B448': '#F06A4E',
        '#B4405C': '#9B5DE5',
    }
    spec64 = _make_state_set_spec(64)
    spec128 = _make_state_set_spec(128)

    results: dict[str, float] = {}
    results['compile_state_set (64x64)'] = _bench(lambda: compile_state_set(spec64), repeats=3, warmup=1)
    if include_128_state_set:
        results['compile_state_set (128x128)'] = _bench(lambda: compile_state_set(spec128), repeats=3, warmup=1)
    results['verify_edit valid (128x128)'] = _bench(
        lambda: verify_edit(mod128_in, img128, regions=regions128), repeats=5
    )
    results['verify_edit violation (128x128)'] = _bench(
        lambda: verify_edit(mod128_out, img128, regions=regions128), repeats=5
    )
    results['recolor_image (128x128)'] = _bench(
        lambda: recolor_image(img128, recolor_map, regions=regions128), repeats=5
    )
    results['analyze_advisory (128x128)'] = _bench(lambda: analyze_advisory(img128), repeats=5)
    results['inspect_image (128x128)'] = _bench(
        lambda: inspect_image(img128, comparison=mod128_in), repeats=5
    )
    results['make_preview (128x128, 4x)'] = _bench(
        lambda: make_preview(img128, scale=4, background='checker'), repeats=5
    )
    results['validate (128x128)'] = _bench(
        lambda: validate(img128, {'size': [128, 128], 'max_colors': 16, 'nonempty': True}), repeats=5
    )
    results['review (128x128)'] = _bench(
        lambda: review(img128, comparison=mod128_in), repeats=3
    )
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description='Benchmark pixelart v1.6 core performance.')
    parser.add_argument('--json', action='store_true', help='Emit JSON results.')
    parser.add_argument('--skip-128-state-set', action='store_true', help='Skip 128x128 compile_state_set.')
    args = parser.parse_args()
    results = run_benchmarks(include_128_state_set=not args.skip_128_state_set)
    if args.json:
        print(json.dumps(results, indent=2))
    else:
        print(f"{'Benchmark':<34} {'Median (ms)':>12}")
        print('-' * 48)
        for name, ms in results.items():
            print(f'{name:<34} {ms:>12.3f}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
