"""Unified pixel-asset workflow toolkit CLI (route, deliver, patch-draw, verify, rebuild)."""

import sys

if __name__ == '__main__':
    # CLI runs leave read-only Skill script trees free of __pycache__ files.
    sys.dont_write_bytecode = True

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import tempfile

from _common import resolve_portable_output
from pixelart.compat import require_pillow
from pixelart.core import PixelArtError, make_preview
from pixelart.output import add_output_options, publish
from pixelart.spec import render
from pixelart.toolkit import (
    ContractViolationError,
    SUPPORTED_MODES,
    analyze_advisory,
    check_declared_contract,
    deliver_asset,
    inspect_draw_ops,
    parse_patch_dsl_for_draw,
    patch_draw,
    rebuild_and_verify,
    route_intent,
    _alpha_diff_stats,
    _read_static_png,
)
from pixelart.edit import verify_edit
from pixelart.jsonio import parse_json, read_json


_HEX64_RE = re.compile(r'^[0-9a-f]{64}$')
_COMPACT_DROP_KEYS = frozenset({'version', 'mode', 'limitations', 'note'})
_COMPACT_PATH_KEYS = frozenset(
    {'output', 'render_output', 'preview_output', 'image', 'out_dir', 'source', 'zip'}
)
_COMPACT_HASH_KEYS = frozenset({'rgba_sha256', 'base_sha256', 'output_sha256'})


def _shorten_path(val, cwd):
    try:
        p = Path(val)
        if p.is_absolute():
            rel = os.path.relpath(str(p.resolve()), str(Path(cwd).resolve()))
            if len(rel) < len(val):
                return rel.replace('\\', '/')
    except (OSError, ValueError):
        pass
    return val


def _compact_value(obj, *, cwd):
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if k in _COMPACT_DROP_KEYS:
                continue
            if v is None or v is False or v == 0 or v == [] or v == {}:
                continue
            if isinstance(v, str):
                if k in _COMPACT_PATH_KEYS:
                    v = _shorten_path(v, cwd)
                elif k in _COMPACT_HASH_KEYS and _HEX64_RE.match(v):
                    v = v[:12]
                out[k] = v
            else:
                cv = _compact_value(v, cwd=cwd)
                if cv is None or cv is False or cv == 0 or cv == [] or cv == {}:
                    continue
                out[k] = cv
        return out
    if isinstance(obj, list):
        return [_compact_value(item, cwd=cwd) for item in obj]
    return obj


def _dump_json(payload, *, compact=False):
    if compact:
        return json.dumps(
            _compact_value(payload, cwd=Path.cwd()),
            ensure_ascii=False,
            separators=(',', ':'),
        )
    return json.dumps(payload, ensure_ascii=False, indent=2)


def _reject_json_constant(token):
    raise PixelArtError(f'invalid JSON constant {token!r}')


def _add_deliver_parser(subparsers):
    cmd = subparsers.add_parser(
        'deliver',
        help='Build, verify (3-tier), preview, independently rebuild, and optionally ZIP-pack an asset.',
    )
    cmd.add_argument(
        '--source',
        type=Path,
        required=True,
        help='Input .json spec/project or .png image.',
    )
    cmd.add_argument(
        '--out-dir',
        type=Path,
        required=True,
        help='Fresh output directory (no silent overwrite).',
    )
    cmd.add_argument(
        '--mode',
        choices=SUPPORTED_MODES,
        default='auto',
        help='Source mode or auto-detect (default: auto). grid accepts JSON v1 kind grid and kind draw.',
    )
    cmd.add_argument(
        '--metadata', type=Path, help='Optional layout.json sidecar for PNG inputs.'
    )
    cmd.add_argument(
        '--baseline',
        type=Path,
        help='Original PNG baseline for png-native diff/boundary verification.',
    )
    cmd.add_argument(
        '--allow-region',
        type=int,
        nargs=4,
        action='append',
        metavar=('X', 'Y', 'W', 'H'),
        help='Allowed edit rectangle [x y w h]; repeatable.',
    )
    cmd.add_argument(
        '--mask', type=Path, help='Optional PNG mask (L/1 intensity or RGBA/LA alpha).'
    )
    cmd.add_argument(
        '--recolor',
        type=Path,
        help='Optional color-mapping JSON for png-native scoped recolor.',
    )
    cmd.add_argument(
        '--patch',
        type=Path,
        help='Optional explicit pixel/rect patch JSON for png-native edit.',
    )
    cmd.add_argument(
        '--allow-alpha-change',
        action='store_true',
        help='Explicitly allow alpha channel changes during png-native local edits.',
    )
    cmd.add_argument('--replace-cell', help='Named atlas cell to replace (atlas mode).')
    cmd.add_argument(
        '--replacement', type=Path, help='Replacement JSON v1 spec for --replace-cell.'
    )
    cmd.add_argument(
        '--disable-patch',
        action='append',
        default=[],
        help='Patch ID to disable for clean local rollback (state-set mode); repeatable.',
    )
    cmd.add_argument(
        '--contract', type=Path, help='Optional declared structural contract JSON.'
    )
    cmd.add_argument(
        '--scale',
        type=int,
        default=4,
        help='Integer nearest-neighbor preview scale (default: 4).',
    )
    cmd.add_argument(
        '--background',
        default='checker',
        help='Preview background: checker or RRGGBB[AA].',
    )
    cmd.add_argument(
        '--pack-zip', type=Path, help='Optional deterministic ZIP archive output path.'
    )
    cmd.add_argument(
        '--extra-file',
        type=Path,
        action='append',
        default=[],
        help='Optional extra file (e.g. brief/notes) to include under extras/ and in the ZIP.',
    )
    cmd.add_argument(
        '--force',
        action='store_true',
        help='Explicitly allow replacing existing output files.',
    )
    add_output_options(cmd)


def _add_patch_draw_parser(subparsers):
    cmd = subparsers.add_parser(
        'patch-draw',
        help='Inspect draw operation indices or apply one scoped operation slice to a draw spec (with optional folded render/preview).',
    )
    cmd.add_argument(
        '--source', type=Path, required=True, help='Editable JSON v1 draw source.'
    )
    cmd.add_argument(
        '--inspect-ops',
        action='store_true',
        help='Read-only mode (accepts only --source, --offset, --limit): print file_sha256 and operation summaries.',
    )
    cmd.add_argument(
        '--offset', type=int, help='First zero-based index to inspect (default: 0).'
    )
    cmd.add_argument(
        '--limit',
        type=int,
        help='Operations per inspection page (default: 50, max: 200).',
    )
    patch_src = cmd.add_mutually_exclusive_group()
    patch_src.add_argument(
        '--patch', type=Path, help='JSON v1 draw operation slice file.'
    )
    patch_src.add_argument(
        '--patch-inline',
        dest='patch_inline',
        help='Inline JSON string for the draw operation slice (or "-" to read JSON from stdin).',
    )
    patch_src.add_argument(
        '--patch-stdin',
        dest='patch_stdin',
        action='store_true',
        help='Read JSON v1 draw operation slice from stdin.',
    )
    patch_src.add_argument(
        '--patch-dsl',
        dest='patch_dsl',
        help='Quote-free patch DSL (semicolon-separated: pal:SYM=RRGGBB|null;px:x,y=SYM;rect:x,y,w,h=SYM;row:y=str;sub:x,y=r0/r1;swap:OLD=NEW).',
    )
    cmd.add_argument('--out', type=Path, help='Output editable JSON v1 draw file.')
    cmd.add_argument(
        '--render-out', type=Path, help='Optional folded 1x PNG render output path.'
    )
    cmd.add_argument(
        '--preview',
        type=Path,
        help='Optional folded nearest-neighbor preview PNG output path.',
    )
    cmd.add_argument(
        '--preview-background',
        default=None,
        help='Preview background: checker, transparent, or RRGGBB[AA] (default: checker).',
    )
    cmd.add_argument(
        '--scale',
        type=int,
        default=None,
        help='Integer nearest-neighbor preview scale (default: 4).',
    )
    cmd.add_argument(
        '--allow-region',
        type=int,
        nargs=4,
        action='append',
        metavar=('X', 'Y', 'W', 'H'),
        help='Allowed edit rectangle [x y w h]; repeatable.',
    )
    cmd.add_argument(
        '--mask', type=Path, help='Optional PNG mask (L/1 intensity or RGBA/LA alpha).'
    )
    cmd.add_argument(
        '--allow-alpha-change',
        action='store_true',
        help='Allow alpha changes inside the edit scope.',
    )
    cmd.add_argument(
        '--force',
        action='store_true',
        help='Explicitly allow replacing an existing output file.',
    )
    cmd.add_argument(
        '--compact',
        action='store_true',
        help='Emit token-compressed single-line JSON output.',
    )
    add_output_options(cmd)


def _check_folded_outputs(args, extra_inputs):
    if args.render_out is None and args.preview is None:
        return
    outputs = [
        p.resolve() for p in (args.out, args.render_out, args.preview) if p is not None
    ]
    inputs = {Path(p).resolve() for p in extra_inputs if p is not None}
    if len(set(outputs)) != len(outputs):
        raise PixelArtError('patch-draw: output paths must be distinct')
    if inputs & set(outputs):
        raise PixelArtError('patch-draw: output path aliases input path')
    if not args.force:
        for extra_out in (args.render_out, args.preview):
            if extra_out is not None and extra_out.resolve().exists():
                raise PixelArtError(
                    f'patch-draw: output already exists: {extra_out}; use --force to replace'
                )


def _run_patch_draw(args):
    if args.inspect_ops:
        if (
            args.patch is not None
            or args.patch_inline is not None
            or args.patch_stdin
            or args.patch_dsl is not None
            or args.out is not None
            or args.render_out is not None
            or args.preview is not None
            or args.preview_background is not None
            or args.scale is not None
            or args.allow_region
            or args.mask is not None
            or args.allow_alpha_change
            or args.force
            or args.portable_output is not None
        ):
            raise PixelArtError(
                'patch-draw: --inspect-ops accepts only --source, --offset and --limit'
            )
        return inspect_draw_ops(
            args.source,
            offset=0 if args.offset is None else args.offset,
            limit=50 if args.limit is None else args.limit,
        )
    if args.offset is not None or args.limit is not None:
        raise PixelArtError('patch-draw: --offset and --limit require --inspect-ops')
    has_patch = (
        args.patch is not None
        or args.patch_inline is not None
        or args.patch_stdin
        or args.patch_dsl is not None
    )
    if not has_patch or args.out is None:
        raise PixelArtError(
            'patch-draw: editing requires --patch (or --patch-inline / --patch-stdin / --patch-dsl) and --out'
        )

    portable = resolve_portable_output(args.portable_output)
    _check_folded_outputs(args, (args.source, args.patch, args.mask))

    if args.patch is not None:
        report = patch_draw(
            args.source,
            args.patch,
            args.out,
            regions=args.allow_region,
            mask=args.mask,
            allow_alpha_change=args.allow_alpha_change,
            force=args.force,
            portable=portable,
        )
    else:
        if args.patch_dsl is not None:
            if not args.source.is_file():
                raise PixelArtError(f'patch-draw: source not found: {args.source}')
            raw_source = args.source.read_bytes()
            draw_spec = parse_json(
                raw_source.decode('utf-8-sig'), parse_constant=_reject_json_constant
            )
            parsed_patch = parse_patch_dsl_for_draw(
                args.patch_dsl,
                draw_spec,
                sha256(raw_source).hexdigest(),
                regions=args.allow_region,
            )
        else:
            if args.patch_inline == '-' or args.patch_stdin:
                raw_patch = sys.stdin.read()
            else:
                raw_patch = args.patch_inline
            if not raw_patch or not raw_patch.strip():
                raise PixelArtError('patch-draw: inline/stdin patch payload is empty')
            try:
                parsed_patch = parse_json(
                    raw_patch, parse_constant=_reject_json_constant
                )
            except json.JSONDecodeError as exc:
                raise PixelArtError(
                    f'patch-draw: invalid inline JSON ({exc.msg} at col {exc.colno}); '
                    'in PowerShell 5.1, double quotes inside --patch-inline are stripped by native argument parsing.',
                    fix_hint='Use quote-free --patch-dsl, pipe JSON via --patch-inline - / --patch-stdin, or pass --patch <file.json>.',
                    error_code='SHELL_QUOTE_CORRUPTION',
                    copy_fix='--patch-inline -',
                ) from exc
            if not isinstance(parsed_patch, dict):
                raise PixelArtError('patch-draw: patch must be a JSON object')
            # Single-turn fold: allow base_sha256="auto" (or omitted) on inline/stdin patches to skip separate --inspect-ops.
            if parsed_patch.get('base_sha256') in (None, 'auto'):
                if not args.source.is_file():
                    raise PixelArtError(f'patch-draw: source not found: {args.source}')
                parsed_patch = {
                    'version': 1,
                    **parsed_patch,
                    'base_sha256': sha256(args.source.read_bytes()).hexdigest(),
                }
        with tempfile.TemporaryDirectory(prefix='dpa_draw_patch_') as tmpdir:
            tmp_patch = Path(tmpdir) / 'patch.json'
            tmp_patch.write_text(
                json.dumps(parsed_patch, ensure_ascii=False, allow_nan=False),
                encoding='utf-8',
            )
            report = patch_draw(
                args.source,
                tmp_patch,
                args.out,
                regions=args.allow_region,
                mask=args.mask,
                allow_alpha_change=args.allow_alpha_change,
                force=args.force,
                portable=portable,
            )

    if args.render_out is not None or args.preview is not None:
        require_pillow()
        edited_spec = read_json(args.out)
        edited_img = render(edited_spec)
        scale = 4 if args.scale is None else args.scale
        preview_bg = (
            'checker' if args.preview_background is None else args.preview_background
        )
        extra_artifacts = {}
        if args.render_out is not None:
            extra_artifacts[args.render_out] = edited_img
        preview_img = None
        if args.preview is not None:
            preview_img = make_preview(
                edited_img,
                scale,
                None if preview_bg == 'transparent' else preview_bg,
            )
            extra_artifacts[args.preview] = preview_img
        publish(extra_artifacts, force=args.force, portable=portable)
        if args.render_out is not None:
            report['render_output'] = str(args.render_out.resolve())
        if preview_img is not None:
            report['preview_output'] = str(args.preview.resolve())
            report['preview_size'] = list(preview_img.size)
            report['preview_background'] = preview_bg
            report['scale'] = scale
    return report


def _add_verify_parser(subparsers):
    cmd = subparsers.add_parser(
        'verify',
        help='Run 3-tier verification (required / contract / advisory) on a PNG without modifying files.',
    )
    cmd.add_argument(
        '--image', type=Path, required=True, help='Candidate PNG to inspect and verify.'
    )
    cmd.add_argument(
        '--baseline',
        type=Path,
        help='Optional baseline PNG for edit-boundary and alpha checks.',
    )
    cmd.add_argument(
        '--allow-region',
        type=int,
        nargs=4,
        action='append',
        metavar=('X', 'Y', 'W', 'H'),
        help='Allowed edit rectangle [x y w h]; repeatable.',
    )
    cmd.add_argument('--mask', type=Path, help='Optional PNG mask (L/1 or RGBA/LA).')
    cmd.add_argument(
        '--allow-alpha-change',
        action='store_true',
        help='Allow alpha differences vs baseline.',
    )
    cmd.add_argument(
        '--contract', type=Path, help='Optional declared structural contract JSON.'
    )


def _add_rebuild_parser(subparsers):
    cmd = subparsers.add_parser(
        'rebuild',
        help='Verify ZIP CRC / SHA-256 manifest and independently rebuild PNGs into a fresh directory.',
    )
    cmd.add_argument(
        '--input', type=Path, required=True, help='Delivery directory or .zip bundle.'
    )
    cmd.add_argument(
        '--out-dir',
        type=Path,
        required=True,
        help='Fresh output directory for rebuilt PNGs.',
    )
    cmd.add_argument(
        '--force',
        action='store_true',
        help='Explicitly allow replacing existing files.',
    )
    add_output_options(cmd)


def _add_route_parser(subparsers):
    cmd = subparsers.add_parser(
        'route',
        help='Recommend source mode, CLI entrypoint, and fallback path for a natural-language request.',
    )
    cmd.add_argument(
        '--prompt',
        required=True,
        help='Natural-language description of the pixel asset task.',
    )


def _run_verify(args):
    require_pillow()
    img = _read_static_png(args.image).convert('RGBA')
    failures = []
    details = {}

    if args.baseline is not None:
        base = _read_static_png(args.baseline).convert('RGBA')
        mask_img = _read_static_png(args.mask) if args.mask is not None else None
        if args.allow_region or mask_img is not None:
            vrep = verify_edit(img, base, regions=args.allow_region, mask=mask_img)
            details['boundary'] = vrep
            if not vrep['valid']:
                failures.append(
                    f'edit boundary violated: {vrep["changed_outside"]} RGBA pixel(s) outside allowed scope'
                )
        alpha_stats = _alpha_diff_stats(base, img)
        details['alpha'] = alpha_stats
        if not args.allow_alpha_change and alpha_stats['alpha_changed_pixels'] > 0:
            failures.append(
                f'alpha lock violated: {alpha_stats["alpha_changed_pixels"]} pixel(s) changed alpha'
            )

    contract = read_json(args.contract) if args.contract is not None else None
    c_ok, c_fail, c_det = check_declared_contract(img, contract)
    failures.extend(c_fail)
    details['declared_contract'] = c_det

    report = {
        'version': 1,
        'image': str(args.image.resolve()),
        'tiers': {
            'required': {'pillow_compatible': True, 'rgba_8bit': True},
            'contract': {
                'passed': len(failures) == 0,
                'failures': failures,
                'details': details,
            },
            'advisory': analyze_advisory(img),
        },
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if failures:
        raise SystemExit(1)


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8')

    parser = argparse.ArgumentParser(
        description='Pixel-asset workflow toolkit: route, deliver, patch-draw, verify, and rebuild.'
    )
    sub = parser.add_subparsers(dest='command', required=True)
    _add_route_parser(sub)
    _add_deliver_parser(sub)
    _add_patch_draw_parser(sub)
    _add_verify_parser(sub)
    _add_rebuild_parser(sub)
    args = parser.parse_args(argv)

    try:
        if args.command == 'route':
            result = route_intent(args.prompt)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.command == 'patch-draw':
            result = _run_patch_draw(args)
            print(_dump_json(result, compact=args.compact))
            return 0
        if args.command == 'verify':
            _run_verify(args)
            return 0
        if args.command == 'deliver':
            result = deliver_asset(
                args.source,
                args.out_dir,
                mode=args.mode,
                metadata=args.metadata,
                baseline=args.baseline,
                allow_regions=args.allow_region,
                mask=args.mask,
                recolor_path=args.recolor,
                patch_path=args.patch,
                allow_alpha_change=args.allow_alpha_change,
                replace_cell_name=args.replace_cell,
                replacement_path=args.replacement,
                disabled_patches=args.disable_patch,
                contract_path=args.contract,
                scale=args.scale,
                background=args.background,
                pack_zip=args.pack_zip,
                extra_files=args.extra_file,
                force=args.force,
                portable=resolve_portable_output(args.portable_output),
            )
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.command == 'rebuild':
            result = rebuild_and_verify(
                args.input,
                args.out_dir,
                force=args.force,
                portable=resolve_portable_output(args.portable_output),
            )
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
    except ContractViolationError as exc:
        payload = {'error': str(exc), 'tier': 'contract'}
        if exc.report is not None:
            payload['details'] = exc.report
        if getattr(exc, 'error_code', None):
            payload['error_code'] = exc.error_code
        if getattr(exc, 'fix_hint', None):
            payload['fix_hint'] = exc.fix_hint
        if getattr(exc, 'hint_doc', None):
            payload['hint_doc'] = exc.hint_doc
        if getattr(exc, 'copy_fix', None) is not None:
            payload['copy_fix'] = exc.copy_fix
        print(json.dumps(payload, ensure_ascii=False, indent=2), file=sys.stderr)
        return 1
    except (PixelArtError, OSError, ValueError) as exc:
        payload = {'error': str(exc), 'tier': 'required'}
        if getattr(exc, 'error_code', None):
            payload['error_code'] = exc.error_code
        if getattr(exc, 'fix_hint', None):
            payload['fix_hint'] = exc.fix_hint
        if getattr(exc, 'hint_doc', None):
            payload['hint_doc'] = exc.hint_doc
        if getattr(exc, 'copy_fix', None) is not None:
            payload['copy_fix'] = exc.copy_fix
        print(
            json.dumps(payload, ensure_ascii=False, indent=2),
            file=sys.stderr,
        )
        return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
