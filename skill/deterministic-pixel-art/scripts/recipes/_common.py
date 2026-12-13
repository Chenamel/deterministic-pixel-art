"""Shared mechanics for editable recipes; no output writes at import time."""

import argparse
from collections.abc import Mapping
from itertools import groupby
import json
from pathlib import Path
import sys

sys.dont_write_bytecode = True

RUNTIME = Path(__file__).resolve().parents[1]
if not (RUNTIME / 'pixelart').is_dir():
    RUNTIME = RUNTIME / 'src'
sys.path.insert(0, str(RUNTIME))
try:
    from pixelart import PixelArtError, render, make_preview
    from pixelart.core import color, dimensions
    from pixelart.metadata import layout_record
    from pixelart.output import add_output_options, publish, resolve_portable_output
except ImportError as exc:
    raise SystemExit(
        'Recipes need Python 3.10+ and Pillow>=10.4,<13. Install the Skill requirements.txt in your task environment.'
    ) from exc


def rect(x, y, w, h, color):
    return dict(op='rect', x=x, y=y, w=w, h=h, color=color)


def poly(points, color):
    return dict(op='polygon', points=points, color=color)


def line(points, color):
    return dict(op='line', points=points, color=color)


def spec(size, ops, background=None):
    return dict(
        version=1, kind='draw', size=size, background=background, operations=ops
    )


def points_for(size, ops):
    image = render(spec(size, ops))
    alpha = image.getchannel('A')
    bbox = alpha.getbbox()
    if bbox is None:
        return set()
    x0, y0, x1, y1 = bbox
    width = x1 - x0
    height = y1 - y0
    data = alpha.crop(bbox).tobytes()
    return {
        (x0 + dx, y0 + dy)
        for dy in range(height)
        for dx in range(width)
        if data[dy * width + dx]
    }


def clipped(size, op, body):
    return dict(
        op='points',
        points=[list(p) for p in sorted(points_for(size, [op]) & body)],
        color=op['color'],
    )


def clipped_ops(size, ops, body):
    """Clip single-color primitives to a point set from the current surface.

    Only adjacent runs of equal RGBA colors are merged, preserving draw order.
    Rectangles, points, lines and polygons are supported. As with clipped(),
    fully transparent fills select no pixels; they do not erase the surface.
    """
    dimensions(size)

    def fill_color(operation):
        if not isinstance(operation, Mapping):
            raise PixelArtError('clipped_ops: expected an operation object')
        if operation.get('op') not in ('rect', 'points', 'line', 'polygon'):
            raise PixelArtError('clipped_ops: expected rect, points, line or polygon')
        return color(operation.get('color'))

    result = []
    for rgba, group in groupby(ops, key=fill_color):
        batch = list(group)
        selected = sorted(points_for(size, batch) & body)
        if selected:
            result.append(
                dict(op='points', points=[list(p) for p in selected], color=list(rgba))
            )
    return result


def parser(
    description, *, force_help="Explicitly replace this recipe's existing outputs."
):
    result = argparse.ArgumentParser(description=description)
    result.add_argument('--out-dir', type=Path, required=True)
    result.add_argument('--force', action='store_true', help=force_help)
    result.add_argument(
        '--compact',
        action='store_true',
        help='Emit compact single-line JSON output.',
    )
    add_output_options(result)
    return result


def asset_files(data, *, background='243449', context=None):
    image = render(data)
    files = {
        'asset.json': data,
        'asset.png': image,
        'layout.json': layout_record(image),
        'preview.png': make_preview(image, 3, background),
    }
    if context is not None:
        files['context.json'] = context
    return files


def emit(args, files):
    publish(
        {args.out_dir / name: value for name, value in files.items()},
        force=args.force,
        portable=resolve_portable_output(args.portable_output),
    )
    if getattr(args, 'compact', False):
        print(
            json.dumps(
                dict(out_dir=str(args.out_dir), files=sorted(files)),
                ensure_ascii=False,
                separators=(',', ':'),
            )
        )
    else:
        print(
            json.dumps(
                dict(
                    out_dir=str(args.out_dir),
                    files=sorted(files),
                    note='Editable recipe output; inspect at native size. No automatic aesthetic acceptance.',
                )
            )
        )


def configure_stdio() -> None:
    """Configure stdout/stderr for UTF-8 with graceful replacement fallback."""
    for stream in (sys.stdout, sys.stderr):
        if stream is None or not hasattr(stream, 'reconfigure'):
            continue
        try:
            stream.reconfigure(encoding='utf-8', errors='replace')
        except (OSError, ValueError, LookupError):
            try:
                stream.reconfigure(errors='replace')
            except (OSError, ValueError):
                pass


def entry(main):
    configure_stdio()
    try:
        main()
    except (OSError, ValueError) as exc:
        print(json.dumps(dict(error=str(exc)), ensure_ascii=False), file=sys.stderr)
        raise SystemExit(2)
