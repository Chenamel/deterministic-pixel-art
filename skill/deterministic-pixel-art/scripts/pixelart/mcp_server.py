"""Zero-MCP-SDK-dependency stdio MCP server for Deterministic Pixel Art (Python 3.10+ & Pillow).

Exposes four focused tools over newline-delimited JSON-RPC 2.0:
  - render_pixel_art: Render a JSON v1 grid/draw/atlas spec to PNG (+ optional inline preview).
  - patch_pixel_art: Atomic zero-drift scoped edit on a grid JSON via --patch-dsl (+ diff preview).
  - export_aseprite: Export a spec, PNG, or animation JSON to an editable .aseprite file.
  - inspect_pixel_art: Inspect a PNG (or cropped region) for size, palette, and QA facts.
"""

from __future__ import annotations

import base64
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
from typing import Any

from PIL import Image, ImageChops

from pixelart import __version__
from pixelart.cli import main as cli_main

SERVER_NAME = 'deterministic-pixel-art'
SUPPORTED_PROTOCOLS = ('2025-03-26', '2024-11-05')
MAX_PREVIEW_SCALE = 64
MAX_INLINE_PREVIEW_BYTES = 48 * 1024
MAX_INLINE_PREVIEW_DIM = 256
SERVER_INSTRUCTIONS = (
    'Pure-Python, zero-Aseprite deterministic pixel art server. '
    'Prefer patch_pixel_art over full re-renders for scoped edits; '
    'pass inline_preview="none" on batch calls to save image tokens.'
)

TOOLS: list[dict[str, Any]] = [
    {
        'name': 'render_pixel_art',
        'description': (
            'Render a Deterministic Pixel Art JSON v1 spec (grid, draw, or atlas) to a '
            'native hard-edged PNG and optional nearest-neighbor preview. Provide either '
            'spec_path or an inline spec object.'
        ),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'spec_path': {
                    'type': 'string',
                    'description': 'Path to an existing JSON v1 spec file.',
                },
                'spec': {
                    'type': 'object',
                    'description': (
                        'Inline JSON v1 spec object (e.g. {"version":1,"kind":"grid",'
                        '"rows":[...],"palette":{".":null,"X":"62D8E8"}}).'
                    ),
                },
                'out': {
                    'type': 'string',
                    'description': 'Output native PNG path.',
                },
                'preview': {
                    'type': 'string',
                    'description': 'Optional enlarged nearest-neighbor preview PNG path.',
                },
                'scale': {
                    'type': 'integer',
                    'minimum': 1,
                    'maximum': MAX_PREVIEW_SCALE,
                    'default': 6,
                    'description': 'Nearest-neighbor preview scale factor (1..64, default: 6).',
                },
                'preview_background': {
                    'type': 'string',
                    'description': 'Optional preview background hex color (e.g. "172033").',
                },
                'max_colors': {
                    'type': 'integer',
                    'minimum': 1,
                    'description': 'Optional inline contract check: max opaque colors.',
                },
                'binary_alpha': {
                    'type': 'boolean',
                    'default': False,
                    'description': 'Require strictly binary alpha (0 or 255).',
                },
                'single_component': {
                    'type': 'boolean',
                    'default': False,
                    'description': 'Require a single connected foreground component.',
                },
                'no_isolated': {
                    'type': 'boolean',
                    'default': False,
                    'description': 'Disallow isolated 1-pixel specks.',
                },
                'force': {
                    'type': 'boolean',
                    'default': False,
                    'description': 'Allow overwriting existing output files.',
                },
                'inline_preview': {
                    'type': 'string',
                    'enum': ['none', 'compact'],
                    'default': 'compact',
                    'description': (
                        'Inline MCP PNG preview mode: "compact" (default, auto-omitted if '
                        '>48 KiB) or "none" (text JSON only).'
                    ),
                },
            },
            'required': ['out'],
        },
        'annotations': {
            'title': 'Render Pixel Art',
            'readOnlyHint': False,
            'destructiveHint': False,
            'idempotentHint': True,
            'openWorldHint': False,
        },
    },
    {
        'name': 'patch_pixel_art',
        'description': (
            'Atomically patch a scoped region of an existing kind=grid JSON spec using '
            'patch_dsl (e.g. "pal:C=4CE8FF; sub:12,14=OOOOOOOO/OCCCCCGO"). Verifies 0 '
            'pixel changes outside allow_region and rolls back on boundary violation.'
        ),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'spec_path': {
                    'type': 'string',
                    'description': 'Path to the existing kind=grid JSON spec.',
                },
                'patch_dsl': {
                    'type': 'string',
                    'description': (
                        'Semicolon-separated DSL edits: pal:SYM=RRGGBB|null, px:x,y=SYM, '
                        'rect:x,y,w,h=SYM, row:y[@hash4]=str, sub:x,y=row0/row1, swap:OLD=NEW.'
                    ),
                },
                'allow_region': {
                    'type': 'array',
                    'items': {'type': 'integer'},
                    'minItems': 4,
                    'maxItems': 4,
                    'description': 'Allowed edit rectangle [x, y, width, height].',
                },
                'out': {
                    'type': 'string',
                    'description': 'Output path for the patched JSON spec.',
                },
                'render_out': {
                    'type': 'string',
                    'description': 'Optional output path for the rendered native PNG.',
                },
                'preview': {
                    'type': 'string',
                    'description': 'Optional output path for the enlarged preview PNG.',
                },
                'scale': {
                    'type': 'integer',
                    'minimum': 1,
                    'maximum': MAX_PREVIEW_SCALE,
                    'default': 6,
                    'description': 'Preview scale factor (1..64, default: 6).',
                },
                'preview_background': {
                    'type': 'string',
                    'description': 'Optional preview background hex color (e.g. "172033").',
                },
                'force': {
                    'type': 'boolean',
                    'default': False,
                    'description': 'Allow overwriting existing output files.',
                },
                'inline_preview': {
                    'type': 'string',
                    'enum': ['none', 'diff', 'compact'],
                    'default': 'diff',
                    'description': (
                        'Inline MCP PNG preview mode: "diff" (default, changed bounding box '
                        'crop), "compact" (full sprite), or "none" (text JSON only).'
                    ),
                },
            },
            'required': ['spec_path', 'patch_dsl', 'allow_region', 'out'],
        },
        'annotations': {
            'title': 'Patch Pixel Art',
            'readOnlyHint': False,
            'destructiveHint': False,
            'idempotentHint': True,
            'openWorldHint': False,
        },
    },
    {
        'name': 'export_aseprite',
        'description': (
            'Export a DPA JSON v1 spec, PNG, or png-animation JSON directly to a native '
            'editable .aseprite binary file (layers, cels, palette, tags) with zero '
            'paid Aseprite dependency. Provide exactly one of spec_path, png_path, or '
            'animation_path.'
        ),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'spec_path': {
                    'type': 'string',
                    'description': 'DPA JSON v1 spec path to render and export.',
                },
                'png_path': {
                    'type': 'string',
                    'description': 'Single PNG image path to export.',
                },
                'animation_path': {
                    'type': 'string',
                    'description': 'png-animation v1 JSON path to export with tags.',
                },
                'out': {
                    'type': 'string',
                    'description': 'Destination .aseprite file path.',
                },
                'layer_name': {
                    'type': 'string',
                    'default': 'Layer 1',
                    'description': 'Layer name inside the .aseprite file.',
                },
                'duration_ms': {
                    'type': 'integer',
                    'minimum': 1,
                    'default': 100,
                    'description': 'Frame duration in ms for single spec/PNG exports.',
                },
                'force': {
                    'type': 'boolean',
                    'default': False,
                    'description': 'Allow overwriting an existing .aseprite file.',
                },
            },
            'required': ['out'],
        },
        'annotations': {
            'title': 'Export Aseprite',
            'readOnlyHint': False,
            'destructiveHint': False,
            'idempotentHint': True,
            'openWorldHint': False,
        },
    },
    {
        'name': 'inspect_pixel_art',
        'description': (
            'Inspect a pixel-art PNG (or a cropped region) and return compact structural '
            'facts: dimensions, palette colors, connected components, isolated specks, '
            'and optional symbol grid.'
        ),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'image': {
                    'type': 'string',
                    'description': 'Path to the PNG image to inspect.',
                },
                'region': {
                    'type': 'array',
                    'items': {'type': 'integer'},
                    'minItems': 4,
                    'maxItems': 4,
                    'description': 'Optional cropped region [x, y, width, height].',
                },
                'grid': {
                    'type': 'boolean',
                    'default': False,
                    'description': 'Include an ASCII symbol grid (best for <= 24x24).',
                },
                'inline_preview': {
                    'type': 'string',
                    'enum': ['none', 'compact'],
                    'default': 'none',
                    'description': (
                        'Optional inline MCP PNG preview: "none" (default) or "compact" '
                        '(crops to region when provided; auto-omitted if >48 KiB).'
                    ),
                },
            },
            'required': ['image'],
        },
        'annotations': {
            'title': 'Inspect Pixel Art',
            'readOnlyHint': True,
            'destructiveHint': False,
            'idempotentHint': True,
            'openWorldHint': False,
        },
    },
]


def _require_nonempty_str(args: dict[str, Any], key: str) -> str:
    val = args.get(key)
    if not isinstance(val, str) or not val.strip():
        raise ValueError(f'{key} must be a non-empty string')
    return val


def _require_int(
    val: Any,
    name: str,
    *,
    minimum: int | None = None,
    maximum: int | None = None,
) -> int:
    if isinstance(val, bool) or not isinstance(val, int):
        raise ValueError(f'{name} must be an integer')
    if minimum is not None and val < minimum:
        raise ValueError(f'{name} must be >= {minimum}')
    if maximum is not None and val > maximum:
        raise ValueError(f'{name} must be <= {maximum}')
    return val


def _require_rect4(val: Any, name: str) -> list[int]:
    if not isinstance(val, list) or len(val) != 4:
        raise ValueError(f'{name} must be [x, y, width, height]')
    x = _require_int(val[0], f'{name}[0]', minimum=0)
    y = _require_int(val[1], f'{name}[1]', minimum=0)
    w = _require_int(val[2], f'{name}[2]', minimum=1)
    h = _require_int(val[3], f'{name}[3]', minimum=1)
    return [x, y, w, h]


def _run_cli(argv: list[str]) -> tuple[int, str, str]:
    stdout_buf = io.StringIO()
    stderr_buf = io.StringIO()
    code = 0
    try:
        with contextlib.redirect_stdout(stdout_buf), contextlib.redirect_stderr(stderr_buf):
            result = cli_main(argv)
            code = int(result) if result is not None else 0
    except SystemExit as exc:
        if isinstance(exc.code, int):
            code = exc.code
        else:
            code = 1 if exc.code else 0
            if exc.code:
                stderr_buf.write(str(exc.code))
    except Exception as exc:  # pragma: no cover - defensive fallback
        code = 1
        stderr_buf.write(json.dumps({'error': str(exc)}, ensure_ascii=False))
    return code, stdout_buf.getvalue().strip(), stderr_buf.getvalue().strip()


def _load_export_aseprite_module():
    cached = sys.modules.get('dpa_export_aseprite')
    if cached is not None:
        return cached
    candidates = [
        Path(__file__).resolve().parents[2] / 'recipes' / 'export_aseprite.py',
        Path(__file__).resolve().parents[1] / 'recipes' / 'export_aseprite.py',
    ]
    for candidate in candidates:
        if candidate.is_file():
            recipes_dir = str(candidate.parent)
            if recipes_dir not in sys.path:
                sys.path.insert(0, recipes_dir)
            spec = importlib.util.spec_from_file_location('dpa_export_aseprite', candidate)
            if spec and spec.loader:
                module = importlib.util.module_from_spec(spec)
                sys.modules['dpa_export_aseprite'] = module
                spec.loader.exec_module(module)
                return module
    try:
        import dpa_recipes.export_aseprite as module  # type: ignore[import-not-found]

        sys.modules['dpa_export_aseprite'] = module
        return module
    except ImportError as exc:
        raise RuntimeError(
            'export_aseprite recipe module was not found in this installation'
        ) from exc


def _require_enum(
    args: dict[str, Any],
    key: str,
    allowed: tuple[str, ...],
    default: str,
) -> str:
    val = args.get(key)
    if val is None:
        return default
    if not isinstance(val, str) or val not in allowed:
        raise ValueError(f'{key} must be one of {list(allowed)}')
    return val


def _encode_inline_png(
    image: Image.Image,
    *,
    mode: str,
    target_max_dim: int = MAX_INLINE_PREVIEW_DIM,
    max_bytes: int = MAX_INLINE_PREVIEW_BYTES,
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    rgba = image.convert('RGBA')
    w, h = rgba.size
    longest = max(w, h, 1)
    scale = max(1, min(8, target_max_dim // longest))

    def _to_png_bytes(img: Image.Image) -> bytes:
        buf = io.BytesIO()
        img.save(buf, format='PNG', optimize=True)
        return buf.getvalue()

    candidate = (
        rgba.resize((w * scale, h * scale), Image.Resampling.NEAREST)
        if scale > 1
        else rgba
    )
    png_bytes = _to_png_bytes(candidate)
    if len(png_bytes) > max_bytes and scale > 1:
        scale = 1
        png_bytes = _to_png_bytes(rgba)

    if len(png_bytes) > max_bytes:
        return None, {
            'inline_preview_mode': mode,
            'inline_preview_omitted': True,
            'inline_preview_omitted_reason': 'size_limit',
            'inline_preview_bytes': len(png_bytes),
            'inline_preview_max_bytes': max_bytes,
        }

    return (
        {
            'type': 'image',
            'data': base64.b64encode(png_bytes).decode('ascii'),
            'mimeType': 'image/png',
        },
        {
            'inline_preview_mode': mode,
            'inline_preview_scale': scale,
            'inline_preview_bytes': len(png_bytes),
        },
    )


def _merge_payload_meta(payload: str, meta: dict[str, Any]) -> str:
    if not meta:
        return payload
    try:
        parsed = json.loads(payload)
    except json.JSONDecodeError:
        return payload
    if not isinstance(parsed, dict):
        return payload
    parsed.update(meta)
    return json.dumps(parsed, ensure_ascii=False, separators=(',', ':'))


def _tool_result(
    text: str,
    *,
    is_error: bool = False,
    images: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    content: list[dict[str, Any]] = [{'type': 'text', 'text': text}]
    if images:
        content.extend(images)
    return {
        'content': content,
        'isError': is_error,
    }


def _handle_render(args: dict[str, Any]) -> dict[str, Any]:
    out_path = _require_nonempty_str(args, 'out')
    spec_path = args.get('spec_path')
    spec_obj = args.get('spec')
    if bool(spec_path is not None) == bool(spec_obj is not None):
        raise ValueError('Provide exactly one of spec_path or spec')
    if spec_path is not None:
        spec_path = _require_nonempty_str(args, 'spec_path')
    if spec_obj is not None and not isinstance(spec_obj, dict):
        raise ValueError('spec must be a JSON object')

    temp_spec: Path | None = None
    try:
        if spec_obj is not None:
            with tempfile.NamedTemporaryFile(
                'w', suffix='.json', encoding='utf-8', delete=False
            ) as handle:
                temp_spec = Path(handle.name)
                json.dump(spec_obj, handle, ensure_ascii=False)
            resolved_spec = str(temp_spec)
        else:
            resolved_spec = spec_path

        argv = [
            'render',
            f'--spec={resolved_spec}',
            f'--out={out_path}',
            '--compact',
        ]
        scale: int | None = None
        if args.get('scale') is not None:
            scale = _require_int(args['scale'], 'scale', minimum=1, maximum=MAX_PREVIEW_SCALE)
        preview_bg: str | None = None
        if args.get('preview_background') is not None:
            preview_bg = _require_nonempty_str(args, 'preview_background')
        if args.get('preview') is not None:
            preview_path = _require_nonempty_str(args, 'preview')
            argv.append(f'--preview={preview_path}')
            if scale is not None:
                argv.append(f'--scale={scale}')
            if preview_bg is not None:
                argv.append(f'--preview-background={preview_bg}')
        if args.get('max_colors') is not None:
            max_colors = _require_int(args['max_colors'], 'max_colors', minimum=1)
            argv.append(f'--max-colors={max_colors}')
        if args.get('binary_alpha') is True:
            argv.append('--binary-alpha')
        if args.get('single_component') is True:
            argv.append('--single-component')
        if args.get('no_isolated') is True:
            argv.append('--no-isolated')
        if args.get('force') is True:
            argv.append('--force')

        inline_preview = _require_enum(
            args, 'inline_preview', ('none', 'compact'), 'compact'
        )
        code, out, err = _run_cli(argv)
        payload = out or err or json.dumps({'ok': code == 0})
        images: list[dict[str, Any]] = []
        if code == 0 and inline_preview == 'compact':
            with Image.open(out_path) as opened:
                img_block, meta = _encode_inline_png(opened, mode='compact')
            payload = _merge_payload_meta(payload, meta)
            if img_block is not None:
                images.append(img_block)
        return _tool_result(payload, is_error=code != 0, images=images)
    finally:
        if temp_spec is not None:
            temp_spec.unlink(missing_ok=True)


def _handle_patch(args: dict[str, Any]) -> dict[str, Any]:
    spec_path = _require_nonempty_str(args, 'spec_path')
    patch_dsl = _require_nonempty_str(args, 'patch_dsl')
    out_path = _require_nonempty_str(args, 'out')
    region = _require_rect4(args.get('allow_region'), 'allow_region')

    argv = [
        'patch-grid',
        f'--spec={spec_path}',
        f'--patch-dsl={patch_dsl}',
        '--allow-region',
        *(str(v) for v in region),
        f'--out={out_path}',
        '--compact',
    ]
    if args.get('render_out') is not None:
        argv.append(f'--render-out={_require_nonempty_str(args, "render_out")}')
    scale: int | None = None
    if args.get('scale') is not None:
        scale = _require_int(args['scale'], 'scale', minimum=1, maximum=MAX_PREVIEW_SCALE)
    preview_bg: str | None = None
    if args.get('preview_background') is not None:
        preview_bg = _require_nonempty_str(args, 'preview_background')
    if args.get('preview') is not None:
        argv.append(f'--preview={_require_nonempty_str(args, "preview")}')
        if scale is not None:
            argv.append(f'--scale={scale}')
        if preview_bg is not None:
            argv.append(f'--preview-background={preview_bg}')
    if args.get('force') is True:
        argv.append('--force')

    inline_preview = _require_enum(
        args, 'inline_preview', ('none', 'diff', 'compact'), 'diff'
    )
    before_img: Image.Image | None = None
    if inline_preview == 'diff':
        try:
            from pixelart.jsonio import read_json
            from pixelart.spec import render as render_spec

            before_img = render_spec(read_json(Path(spec_path)))
        except Exception:
            before_img = None

    code, out, err = _run_cli(argv)
    payload = out or err or json.dumps({'ok': code == 0})
    images: list[dict[str, Any]] = []
    if code == 0 and inline_preview != 'none':
        render_out_path = args.get('render_out')
        if isinstance(render_out_path, str) and render_out_path.strip():
            with Image.open(render_out_path) as opened:
                after_img = opened.convert('RGBA')
        else:
            from pixelart.jsonio import read_json
            from pixelart.spec import render as render_spec

            after_img = render_spec(read_json(Path(out_path))).convert('RGBA')

        if inline_preview == 'diff' and before_img is not None and before_img.size == after_img.size:
            diff_bbox = ImageChops.difference(
                before_img.convert('RGBA'), after_img
            ).getbbox(alpha_only=False)
            if diff_bbox is None:
                payload = _merge_payload_meta(
                    payload,
                    {
                        'inline_preview_mode': 'diff',
                        'inline_preview_omitted': True,
                        'inline_preview_omitted_reason': 'no_pixel_changes',
                    },
                )
            else:
                pad = 2
                x0 = max(0, diff_bbox[0] - pad)
                y0 = max(0, diff_bbox[1] - pad)
                x1 = min(after_img.width, diff_bbox[2] + pad)
                y1 = min(after_img.height, diff_bbox[3] + pad)
                cropped = after_img.crop((x0, y0, x1, y1))
                img_block, meta = _encode_inline_png(cropped, mode='diff')
                meta['inline_preview_bbox'] = [x0, y0, x1 - x0, y1 - y0]
                payload = _merge_payload_meta(payload, meta)
                if img_block is not None:
                    images.append(img_block)
        else:
            img_block, meta = _encode_inline_png(after_img, mode='compact')
            payload = _merge_payload_meta(payload, meta)
            if img_block is not None:
                images.append(img_block)

    return _tool_result(payload, is_error=code != 0, images=images)


def _handle_export_aseprite(args: dict[str, Any]) -> dict[str, Any]:
    out_path = Path(_require_nonempty_str(args, 'out'))
    sources = [
        ('spec', args.get('spec_path')),
        ('png', args.get('png_path')),
        ('animation', args.get('animation_path')),
    ]
    selected = [(kind, val) for kind, val in sources if val is not None]
    if len(selected) != 1:
        raise ValueError('Provide exactly one of spec_path, png_path, or animation_path')
    kind, source_val = selected[0]
    if not isinstance(source_val, str) or not source_val.strip():
        raise ValueError(f'{kind}_path must be a non-empty string')

    layer_name = (
        _require_nonempty_str(args, 'layer_name')
        if args.get('layer_name') is not None
        else 'Layer 1'
    )
    duration_ms = (
        _require_int(args['duration_ms'], 'duration_ms', minimum=1)
        if 'duration_ms' in args
        else 100
    )
    force = args.get('force') is True

    stdout_buf = io.StringIO()
    stderr_buf = io.StringIO()
    with contextlib.redirect_stdout(stdout_buf), contextlib.redirect_stderr(stderr_buf):
        module = _load_export_aseprite_module()
        if kind == 'spec':
            result = module.export_from_spec(
                Path(source_val),
                out_path,
                layer_name=layer_name,
                duration_ms=duration_ms,
                force=force,
                verify=True,
            )
        elif kind == 'png':
            result = module.export_from_png(
                Path(source_val),
                out_path,
                layer_name=layer_name,
                duration_ms=duration_ms,
                force=force,
                verify=True,
            )
        else:
            result = module.export_from_animation(
                Path(source_val),
                out_path,
                layer_name=layer_name,
                force=force,
                verify=True,
            )
    return _tool_result(
        json.dumps(result, ensure_ascii=False, separators=(',', ':')),
        is_error=False,
    )


def _handle_inspect(args: dict[str, Any]) -> dict[str, Any]:
    image_path = _require_nonempty_str(args, 'image')
    argv = ['inspect', f'--image={image_path}', '--compact']
    region: list[int] | None = None
    if args.get('region') is not None:
        region = _require_rect4(args['region'], 'region')
        argv.extend(['--region', *(str(v) for v in region)])
    if args.get('grid') is True:
        argv.append('--grid')
    inline_preview = _require_enum(
        args, 'inline_preview', ('none', 'compact'), 'none'
    )
    code, out, err = _run_cli(argv)
    payload = out or err or json.dumps({'ok': code == 0})
    images: list[dict[str, Any]] = []
    if code == 0 and inline_preview == 'compact':
        with Image.open(image_path) as opened:
            target = opened.convert('RGBA')
            if region is not None:
                rx, ry, rw, rh = region
                target = target.crop((rx, ry, rx + rw, ry + rh))
            img_block, meta = _encode_inline_png(target, mode='compact')
        payload = _merge_payload_meta(payload, meta)
        if img_block is not None:
            images.append(img_block)
    return _tool_result(payload, is_error=code != 0, images=images)


_HANDLERS = {
    'render_pixel_art': _handle_render,
    'patch_pixel_art': _handle_patch,
    'export_aseprite': _handle_export_aseprite,
    'inspect_pixel_art': _handle_inspect,
}


def _tools_for_protocol(protocol_version: str) -> list[dict[str, Any]]:
    if protocol_version >= '2025-03-26':
        return TOOLS
    return [
        {k: v for k, v in tool.items() if k != 'annotations'}
        for tool in TOOLS
    ]


def dispatch_request(
    message: dict[str, Any],
    *,
    protocol_version: str = SUPPORTED_PROTOCOLS[0],
) -> dict[str, Any] | None:
    """Process one JSON-RPC 2.0 request and return a response dict (or None for notifications)."""
    has_id = 'id' in message
    req_id = message.get('id')
    method = message.get('method')

    if not isinstance(method, str):
        if not has_id:
            return None
        return {
            'jsonrpc': '2.0',
            'id': req_id,
            'error': {'code': -32600, 'message': 'Invalid Request: missing method'},
        }

    if not has_id or method == 'notifications/initialized' or method.startswith('notifications/'):
        return None

    raw_params = message.get('params')
    if raw_params is None:
        params: dict[str, Any] = {}
    elif isinstance(raw_params, dict):
        params = raw_params
    else:
        return {
            'jsonrpc': '2.0',
            'id': req_id,
            'error': {'code': -32602, 'message': 'params must be an object'},
        }

    if method == 'initialize':
        requested = params.get('protocolVersion')
        protocol = requested if requested in SUPPORTED_PROTOCOLS else SUPPORTED_PROTOCOLS[0]
        return {
            'jsonrpc': '2.0',
            'id': req_id,
            'result': {
                'protocolVersion': protocol,
                'capabilities': {'tools': {}, 'resources': {}, 'prompts': {}},
                'serverInfo': {'name': SERVER_NAME, 'version': __version__},
                'instructions': SERVER_INSTRUCTIONS,
            },
        }

    if method == 'ping':
        return {'jsonrpc': '2.0', 'id': req_id, 'result': {}}

    if method == 'tools/list':
        return {
            'jsonrpc': '2.0',
            'id': req_id,
            'result': {'tools': _tools_for_protocol(protocol_version)},
        }

    if method == 'resources/list':
        return {'jsonrpc': '2.0', 'id': req_id, 'result': {'resources': []}}

    if method == 'resources/templates/list':
        return {'jsonrpc': '2.0', 'id': req_id, 'result': {'resourceTemplates': []}}

    if method == 'prompts/list':
        return {'jsonrpc': '2.0', 'id': req_id, 'result': {'prompts': []}}

    if method == 'tools/call':
        tool_name = params.get('name')
        raw_args = params.get('arguments')
        if raw_args is None:
            tool_args: dict[str, Any] = {}
        elif isinstance(raw_args, dict):
            tool_args = raw_args
        else:
            return {
                'jsonrpc': '2.0',
                'id': req_id,
                'error': {'code': -32602, 'message': 'arguments must be an object'},
            }
        handler = _HANDLERS.get(tool_name)
        if handler is None:
            return {
                'jsonrpc': '2.0',
                'id': req_id,
                'error': {'code': -32602, 'message': f'Unknown tool: {tool_name}'},
            }
        try:
            result = handler(tool_args)
        except Exception as exc:
            result = _tool_result(
                json.dumps({'error': str(exc)}, ensure_ascii=False),
                is_error=True,
            )
        return {'jsonrpc': '2.0', 'id': req_id, 'result': result}

    return {
        'jsonrpc': '2.0',
        'id': req_id,
        'error': {'code': -32601, 'message': f'Method not found: {method}'},
    }


def serve_stdio(stdin=None, stdout=None) -> int:
    in_stream = stdin if stdin is not None else sys.stdin
    out_stream = stdout if stdout is not None else sys.stdout
    negotiated_protocol = SUPPORTED_PROTOCOLS[0]
    for raw_line in in_stream:
        line = raw_line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError as exc:
            resp = {
                'jsonrpc': '2.0',
                'id': None,
                'error': {'code': -32700, 'message': f'Parse error: {exc}'},
            }
        else:
            if not isinstance(message, dict):
                resp = {
                    'jsonrpc': '2.0',
                    'id': None,
                    'error': {'code': -32600, 'message': 'Invalid Request'},
                }
            else:
                try:
                    resp = dispatch_request(
                        message, protocol_version=negotiated_protocol
                    )
                    if (
                        message.get('method') == 'initialize'
                        and isinstance(resp, dict)
                        and isinstance(resp.get('result'), dict)
                        and isinstance(resp['result'].get('protocolVersion'), str)
                    ):
                        negotiated_protocol = resp['result']['protocolVersion']
                except Exception as exc:  # pragma: no cover - defensive fallback
                    resp = {
                        'jsonrpc': '2.0',
                        'id': message.get('id'),
                        'error': {'code': -32603, 'message': f'Internal error: {exc}'},
                    }
        if resp is not None:
            out_stream.write(json.dumps(resp, ensure_ascii=False, separators=(',', ':')) + '\n')
            out_stream.flush()
    return 0


def main() -> int:
    sys.dont_write_bytecode = True
    for stream in (sys.stdin, sys.stdout):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8', errors='replace')
    return serve_stdio()


if __name__ == '__main__':
    raise SystemExit(main())
