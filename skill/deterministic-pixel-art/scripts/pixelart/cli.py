"""Portable CLI; invalid specs/rules fail before output creation. Errors are JSON."""

import argparse
import json
from pathlib import Path
import sys

from PIL import Image, UnidentifiedImageError
from . import PixelArtError, make_preview, render, validate
from .compat import require_pillow
from .output import add_output_options, publish, resolve_portable_output
from .jsonio import read_json


def check_alias(inputs, outputs):
    inputs = {Path(p).resolve() for p in inputs if p is not None}
    outputs = [Path(p).resolve() for p in outputs if p is not None]
    if len(set(outputs)) != len(outputs) or inputs & set(outputs):
        raise PixelArtError('output paths must be distinct and must not replace inputs')


def read_image(path):
    from .core import dimensions

    with Image.open(path) as opened:
        dimensions(opened.size)
        return opened.copy()


def _read_edit_png(path, operation):
    """Reject unsupported source/mask formats before copying away frame info."""
    from .core import dimensions

    with path.open('rb') as handle:
        header = handle.read(33)
    if (
        len(header) < 33
        or header[:8] != b'\x89PNG\r\n\x1a\n'
        or header[12:16] != b'IHDR'
    ):
        raise PixelArtError(f'{operation}: expected a PNG input')
    if header[24] > 8:
        raise PixelArtError(f'{operation}: PNG bit depth above 8 is not supported')
    with Image.open(path) as opened:
        dimensions(opened.size)
        if getattr(opened, 'n_frames', 1) != 1:
            raise PixelArtError(
                f'{operation}: animated/multiframe PNG is not supported'
            )
        return opened.copy()


def main(argv=None):
    # JSON and Unicode paths have a stable wire encoding even on legacy Windows locales.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(
        description='Deterministic pixel asset renderer (JSON v1 / DSL).'
    )
    commands = parser.add_subparsers(dest='command', required=True)
    draw = commands.add_parser('render')
    draw.add_argument('--spec', type=Path, required=True)
    draw.add_argument('--out', type=Path, required=True)
    draw.add_argument('--preview', type=Path)
    draw.add_argument(
        '--preview-background',
        default='checker',
        help='Background for --preview: checker, transparent or RRGGBB.',
    )
    draw.add_argument('--metadata', type=Path)
    draw.add_argument('--embed-metadata', action='store_true')
    draw.add_argument('--scale', type=int, default=8)
    draw.add_argument('--rules', type=Path)
    draw.add_argument('--force', action='store_true')
    draw.add_argument('--max-colors', type=int)
    draw.add_argument('--binary-alpha', action='store_true')
    draw.add_argument('--single-component', action='store_true')
    draw.add_argument('--no-isolated', action='store_true')
    draw.add_argument('--x-silhouette-symmetric', action='store_true')
    preview = commands.add_parser('preview')
    preview.add_argument('--image', type=Path, required=True)
    preview.add_argument('--out', type=Path, required=True)
    preview.add_argument('--scale', type=int, default=8)
    preview.add_argument('--background', default='checker')
    preview.add_argument('--force', action='store_true')
    check = commands.add_parser('validate')
    check.add_argument('--image', type=Path, required=True)
    check.add_argument('--rules', type=Path)
    review_cmd = commands.add_parser(
        'review',
        help='Advisory contact sheet and contextual warnings; never edits the input.',
    )
    review_cmd.add_argument('--image', type=Path, required=True)
    review_cmd.add_argument('--out-dir', type=Path, required=True)
    review_cmd.add_argument('--context', type=Path)
    review_cmd.add_argument('--compare', type=Path)
    review_cmd.add_argument('--metadata', type=Path)
    review_cmd.add_argument('--force', action='store_true')
    inspect_cmd = commands.add_parser(
        'inspect', help='Bounded pixel facts and optional exact symbol grid.'
    )
    inspect_cmd.add_argument('--image', type=Path, required=True)
    inspect_cmd.add_argument('--context', type=Path)
    inspect_cmd.add_argument('--metadata', type=Path)
    inspect_cmd.add_argument('--compare', type=Path)
    scope = inspect_cmd.add_mutually_exclusive_group()
    scope.add_argument('--region', type=int, nargs=4, metavar=('X', 'Y', 'W', 'H'))
    scope.add_argument('--cell')
    inspect_cmd.add_argument('--grid', action='store_true')
    inspect_cmd.add_argument('--row-hashes', action='store_true')
    inspect_cmd.add_argument('--out', type=Path)
    inspect_cmd.add_argument('--force', action='store_true')
    patch_grid_cmd = commands.add_parser(
        'patch-grid',
        help='Atomic scoped local edit on a JSON v1 grid spec with boundary rollback and optional render.',
    )
    patch_grid_cmd.add_argument('--spec', type=Path, required=True)
    patch_grid_cmd.add_argument('--patch', type=Path, required=True)
    patch_grid_cmd.add_argument('--out', type=Path, required=True)
    patch_grid_cmd.add_argument(
        '--allow-region',
        type=int,
        nargs=4,
        action='append',
        metavar=('X', 'Y', 'W', 'H'),
    )
    patch_grid_cmd.add_argument('--allow-alpha-change', action='store_true')
    patch_grid_cmd.add_argument('--render-out', type=Path)
    patch_grid_cmd.add_argument('--preview', type=Path)
    patch_grid_cmd.add_argument('--preview-background', default='checker')
    patch_grid_cmd.add_argument('--scale', type=int, default=8)
    patch_grid_cmd.add_argument('--max-colors', type=int)
    patch_grid_cmd.add_argument('--binary-alpha', action='store_true')
    patch_grid_cmd.add_argument('--single-component', action='store_true')
    patch_grid_cmd.add_argument('--no-isolated', action='store_true')
    patch_grid_cmd.add_argument('--x-silhouette-symmetric', action='store_true')
    patch_grid_cmd.add_argument('--force', action='store_true')
    ingest_cmd = commands.add_parser(
        'import', help='Lossless decoded 8-bit PNG to an editable JSON v1 spec.'
    )
    ingest_cmd.add_argument('--image', type=Path, required=True)
    ingest_cmd.add_argument('--out', type=Path, required=True)
    ingest_scope = ingest_cmd.add_mutually_exclusive_group()
    ingest_scope.add_argument(
        '--region', type=int, nargs=4, metavar=('X', 'Y', 'W', 'H')
    )
    ingest_scope.add_argument(
        '--cell',
        help='Import one named cell using verified sidecar, embedded or in-memory layout.',
    )
    ingest_cmd.add_argument(
        '--metadata',
        type=Path,
        help='Verified layout: import editable named cells with exact RGBA copy assembly.',
    )
    ingest_cmd.add_argument('--force', action='store_true')
    replace_cmd = commands.add_parser(
        'replace-cell',
        help='Replace one named atlas cell; optionally render PNG and fresh metadata.',
    )
    replace_cmd.add_argument('--spec', type=Path, required=True)
    replace_cmd.add_argument('--cell', required=True)
    replace_cmd.add_argument('--replacement', type=Path, required=True)
    replace_cmd.add_argument(
        '--out', type=Path, required=True, help='Editable candidate JSON.'
    )
    replace_cmd.add_argument('--image-out', type=Path)
    replace_cmd.add_argument(
        '--metadata', type=Path, help='Output layout for --image-out.'
    )
    replace_cmd.add_argument('--force', action='store_true')
    recolor_cmd = commands.add_parser(
        'recolor',
        help='Replace exact RGBA colors inside declared regions/mask; never infer objects.',
    )
    recolor_cmd.add_argument('--image', type=Path, required=True)
    recolor_cmd.add_argument(
        '--map',
        dest='mapping',
        nargs=2,
        action='append',
        required=True,
        metavar=('FROM', 'TO'),
        help='Repeat for simultaneous original-pixel mappings. Colors are RRGGBB or RRGGBBAA.',
    )
    recolor_cmd.add_argument(
        '--allow-region',
        type=int,
        nargs=4,
        action='append',
        metavar=('X', 'Y', 'W', 'H'),
    )
    recolor_cmd.add_argument('--allow-mask', type=Path)
    recolor_cmd.add_argument(
        '--metadata', type=Path, help='Verified source layout; not an output path.'
    )
    recolor_cmd.add_argument(
        '--out',
        type=Path,
        required=True,
        help='Candidate PNG with fresh embedded layout/digest.',
    )
    recolor_cmd.add_argument('--report', type=Path)
    recolor_cmd.add_argument(
        '--metadata-out', type=Path, help='Optional fresh candidate layout sidecar.'
    )
    recolor_cmd.add_argument('--force', action='store_true')
    verify_cmd = commands.add_parser(
        'verify',
        help='Check that RGBA edits stay within declared regions or mask; not an aesthetic test.',
    )
    verify_cmd.add_argument('--image', type=Path, required=True)
    verify_cmd.add_argument('--compare', type=Path, required=True)
    verify_cmd.add_argument(
        '--allow-region',
        type=int,
        nargs=4,
        action='append',
        metavar=('X', 'Y', 'W', 'H'),
    )
    verify_cmd.add_argument('--allow-mask', type=Path)
    verify_cmd.add_argument('--out', type=Path)
    verify_cmd.add_argument('--force', action='store_true')
    assemble_cmd = commands.add_parser(
        'assemble',
        help='Assemble bounded PNG components with explicit copy/over, overlap and coverage contracts.',
    )
    assemble_cmd.add_argument('--project', type=Path, required=True)
    assemble_cmd.add_argument('--out', type=Path, required=True)
    assemble_cmd.add_argument('--report', type=Path)
    assemble_cmd.add_argument('--seams', type=Path)
    assemble_cmd.add_argument('--preview', type=Path)
    assemble_cmd.add_argument('--scale', type=int, default=2)
    assemble_cmd.add_argument('--preview-background', default='checker')
    assemble_cmd.add_argument('--force', action='store_true')
    for writer in (
        draw,
        preview,
        review_cmd,
        inspect_cmd,
        patch_grid_cmd,
        ingest_cmd,
        replace_cmd,
        recolor_cmd,
        verify_cmd,
        assemble_cmd,
    ):
        add_output_options(writer)
    args = parser.parse_args(argv)
    try:
        require_pillow()
        # Read-only commands do not depend on an output environment setting.
        if args.command != 'validate' and (
            args.command not in ('inspect', 'verify') or args.out
        ):
            args.portable_output = resolve_portable_output(args.portable_output)
        if args.command == 'assemble':
            from .assembly import load_project, assemble, seam_sheet

            project, sources, paths = load_project(args.project)
            check_alias(
                [args.project, *paths],
                [args.out, args.report, args.seams, args.preview],
            )
            image, report = assemble(project, sources)
            artifacts = {args.out: image}
            if args.seams:
                artifacts[args.seams] = seam_sheet(image, report)
            if args.preview:
                artifacts[args.preview] = make_preview(
                    image,
                    args.scale,
                    None
                    if args.preview_background == 'transparent'
                    else args.preview_background,
                )
            if args.report:
                artifacts[args.report] = report
            publish(artifacts, force=args.force, portable=args.portable_output)
            print(
                json.dumps(
                    dict(
                        output=str(args.out.resolve()),
                        parts=len(report['parts']),
                        uncovered_pixels=report['uncovered_pixels'],
                        rgba_sha256=report['rgba_sha256'],
                    )
                )
            )
            return 0
        if args.command == 'verify':
            from .edit import verify_edit

            check_alias([args.image, args.compare, args.allow_mask], [args.out])
            report = verify_edit(
                _read_edit_png(args.image, 'verify.image'),
                _read_edit_png(args.compare, 'verify.compare'),
                regions=args.allow_region,
                mask=_read_edit_png(args.allow_mask, 'verify.mask')
                if args.allow_mask
                else None,
            )
            if args.out:
                publish(
                    {args.out: report}, force=args.force, portable=args.portable_output
                )
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0 if report['valid'] else 1
        if args.command == 'recolor':
            from copy import deepcopy
            from .context import _context
            from .edit import recolor_image, verify_edit
            from .metadata import encode_png, layout_record, merge_layout

            check_alias(
                [args.image, args.allow_mask, args.metadata],
                [args.out, args.report, args.metadata_out],
            )
            source = _read_edit_png(args.image, 'recolor')
            mask = (
                _read_edit_png(args.allow_mask, 'recolor') if args.allow_mask else None
            )
            context, layout_verification = merge_layout(
                source, metadata=read_json(args.metadata) if args.metadata else None
            )
            _context(context, source.size)
            image, report = recolor_image(
                source, args.mapping, regions=args.allow_region, mask=mask
            )
            report['verification'] = verify_edit(
                image, source, regions=args.allow_region, mask=mask
            )
            if 'atlas' in context:
                image.info['pixelart'] = deepcopy(context['atlas'])
            fresh = layout_record(image)
            report.update(
                output=str(args.out.resolve()),
                rgba_sha256=fresh['rgba_sha256'],
                source_layout_verification=layout_verification,
            )
            artifacts = {args.out: encode_png(image, fresh)}
            if args.report:
                artifacts[args.report] = report
            if args.metadata_out:
                artifacts[args.metadata_out] = fresh
            publish(artifacts, force=args.force, portable=args.portable_output)
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0
        if args.command == 'replace-cell':
            from .edit import replace_cell
            from .ingest import spec_bytes
            from .metadata import layout_record

            check_alias(
                [args.spec, args.replacement], [args.out, args.image_out, args.metadata]
            )
            if args.metadata and not args.image_out:
                raise PixelArtError('replace-cell: --metadata requires --image-out')
            spec = replace_cell(
                read_json(args.spec), args.cell, read_json(args.replacement)
            )
            artifacts = {args.out: spec_bytes(spec)}
            if args.image_out:
                image = render(spec)
                artifacts[args.image_out] = image
                if args.metadata:
                    artifacts[args.metadata] = layout_record(image)
            publish(artifacts, force=args.force, portable=args.portable_output)
            print(
                json.dumps(
                    dict(output=str(args.out.resolve()), cell=args.cell),
                    ensure_ascii=False,
                )
            )
            return 0
        if args.command == 'patch-grid':
            from .toolkit import patch_grid

            contract_opts = {
                'max_colors': args.max_colors,
                'binary_alpha': args.binary_alpha,
                'single_component': args.single_component,
                'no_isolated': args.no_isolated,
                'x_silhouette_symmetric': args.x_silhouette_symmetric,
            }
            report = patch_grid(
                args.spec,
                args.patch,
                args.out,
                regions=args.allow_region,
                allow_alpha_change=args.allow_alpha_change,
                force=args.force,
                portable=args.portable_output,
                render_out=args.render_out,
                preview_out=args.preview,
                preview_background=args.preview_background,
                scale=args.scale,
                contract_opts=contract_opts,
            )
            print(json.dumps(report, ensure_ascii=False))
            return 0
        if args.command == 'inspect':
            from .analysis import inspect_image

            check_alias(
                [args.image, args.context, args.metadata, args.compare], [args.out]
            )
            report = inspect_image(
                read_image(args.image),
                read_json(args.context) if args.context else None,
                region=args.region,
                cell=args.cell,
                grid=args.grid,
                comparison=read_image(args.compare) if args.compare else None,
                metadata=read_json(args.metadata) if args.metadata else None,
            )
            if (
                args.row_hashes
                and isinstance(report.get('grid'), dict)
                and isinstance(report['grid'].get('rows'), list)
            ):
                from .toolkit import _row_hash4

                report['row_hashes'] = [
                    f'{idx:02d}:{_row_hash4(r)}'
                    for idx, r in enumerate(report['grid']['rows'])
                ]
            if args.out:
                publish(
                    {args.out: report}, force=args.force, portable=args.portable_output
                )
                print(json.dumps(dict(output=str(args.out.resolve()), advisory=True)))
            else:
                print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0
        if args.command == 'import':
            from .ingest import image_to_spec, spec_bytes

            check_alias([args.image, args.metadata], [args.out])
            with args.image.open('rb') as handle:
                header = handle.read(33)
            if (
                len(header) < 33
                or header[:8] != b'\x89PNG\r\n\x1a\n'
                or header[12:16] != b'IHDR'
            ):
                raise PixelArtError('import: expected a PNG input')
            if header[24] > 8:
                raise PixelArtError('import: PNG bit depth above 8 is not supported')
            with Image.open(args.image) as opened:
                spec = image_to_spec(
                    opened,
                    region=args.region,
                    metadata=read_json(args.metadata) if args.metadata else None,
                    cell=args.cell,
                )
                imported_size = spec.get('size', list(opened.size))
            publish(
                {args.out: spec_bytes(spec)},
                force=args.force,
                portable=args.portable_output,
            )
            print(
                json.dumps(
                    dict(
                        output=str(args.out.resolve()),
                        kind=spec['kind'],
                        size=imported_size,
                        lossless_rgba=True,
                    )
                )
            )
            return 0
        if args.command == 'review':
            # Keep the optional review module out of existing render/validate startup.
            from .review import review

            source = read_image(args.image)
            comparison = None
            if args.compare:
                comparison = read_image(args.compare)
            report, sheet, difference = review(
                source,
                read_json(args.context) if args.context else None,
                comparison,
                metadata=read_json(args.metadata) if args.metadata else None,
            )
            artifacts = {'report.json': report, 'review.png': sheet}
            if difference is not None:
                artifacts['difference.png'] = difference
            inputs = {
                p.resolve()
                for p in (args.image, args.context, args.compare, args.metadata)
                if p
            }
            destinations = {name: (args.out_dir / name).resolve() for name in artifacts}
            if inputs & set(destinations.values()):
                raise PixelArtError('review outputs must not replace inputs')
            if not args.force and any(p.exists() for p in destinations.values()):
                raise PixelArtError(
                    'review output already exists; choose another directory or use --force'
                )
            publish(
                {destinations[name]: artifact for name, artifact in artifacts.items()},
                force=args.force,
                portable=args.portable_output,
            )
            print(
                json.dumps(
                    {
                        'advisory': True,
                        'warnings': len(report['warnings']),
                        'outputs': {k: str(v) for k, v in destinations.items()},
                    },
                    ensure_ascii=False,
                )
            )
            return 0
        outputs = [
            p.resolve()
            for p in (
                getattr(args, 'out', None),
                getattr(args, 'preview', None),
                getattr(args, 'metadata', None),
            )
            if p
        ]
        inputs = [
            p.resolve()
            for p in (
                getattr(args, 'spec', None),
                getattr(args, 'image', None),
                getattr(args, 'rules', None),
            )
            if p
        ]
        if len(set(outputs)) != len(outputs) or set(outputs) & set(inputs):
            raise PixelArtError(
                'output paths must be distinct and must not replace inputs'
            )
        if not getattr(args, 'force', False) and any(p.exists() for p in outputs):
            raise PixelArtError(
                'output already exists; choose another path or use --force'
            )
        if args.command == 'render':
            spec = (
                args.spec.read_text(encoding='utf-8-sig')
                if args.spec.suffix.lower() == '.dsl'
                else read_json(args.spec)
            )
            image = render(spec)
            report = validate(image, read_json(args.rules) if args.rules else None)
            if not report['valid']:
                print(json.dumps(report, ensure_ascii=False))
                return 1
            enlarged = (
                make_preview(
                    image,
                    args.scale,
                    None
                    if args.preview_background == 'transparent'
                    else args.preview_background,
                )
                if args.preview
                else None
            )
            from .metadata import layout_record, encode_png
            from .toolkit import _evaluate_inline_contract, analyze_advisory

            metadata = layout_record(image)
            facts = analyze_advisory(image)
            advisory = {
                key: facts[key]
                for key in (
                    'opaque_pixels',
                    'semi_transparent_pixels',
                    'unique_visible_rgba_colors',
                    'opaque_bbox',
                    'x_silhouette_symmetric',
                    'x_color_symmetric',
                    'components_8conn_count',
                    'components_8conn_sizes',
                    'components_8conn_bboxes',
                    'isolated_pixels_4conn',
                    'dark_exact_2x2_blocks',
                    'perimeter_edge_spikes',
                    'hints',
                )
            }
            contract = None
            contract_opts = {
                'max_colors': args.max_colors,
                'binary_alpha': args.binary_alpha,
                'single_component': args.single_component,
                'no_isolated': args.no_isolated,
                'x_silhouette_symmetric': args.x_silhouette_symmetric,
            }
            if any(v is not None and v is not False for v in contract_opts.values()):
                contract = _evaluate_inline_contract(facts, contract_opts)
            artifacts = {
                args.out: encode_png(image, metadata) if args.embed_metadata else image
            }
            if enlarged:
                artifacts[args.preview] = enlarged
            if args.metadata:
                artifacts[args.metadata] = metadata
            publish(artifacts, force=args.force, portable=args.portable_output)
            payload = {
                'output': str(args.out.resolve()),
                **metadata,
                'advisory': advisory,
            }
            if enlarged is not None:
                payload['preview_output'] = str(args.preview.resolve())
                payload['preview_size'] = list(enlarged.size)
                payload['preview_background'] = args.preview_background
            if contract is not None:
                payload['contract'] = contract
            print(json.dumps(payload, ensure_ascii=False))
        else:
            with Image.open(args.image) as opened:
                image = opened.copy()
            if args.command == 'validate':
                report = validate(image, read_json(args.rules) if args.rules else None)
                print(json.dumps(report, ensure_ascii=False))
                return 0 if report['valid'] else 1
            image = make_preview(
                image,
                args.scale,
                None if args.background == 'transparent' else args.background,
            )
            publish({args.out: image}, force=args.force, portable=args.portable_output)
            print(
                json.dumps(
                    {'output': str(args.out.resolve()), 'size': list(image.size)},
                    ensure_ascii=False,
                )
            )
        return 0
    except (PixelArtError, OSError, ValueError, UnidentifiedImageError) as exc:
        msg = str(exc)
        err = {'error': msg}
        fix_hint = getattr(exc, 'fix_hint', None)
        hint_doc = getattr(exc, 'hint_doc', None)
        if fix_hint is None:
            low = msg.lower()
            if (
                'refusing to overwrite' in low
                or 'output already exists' in low
                or 'use --force' in low
            ):
                fix_hint = 'Use a new candidate output filename, or pass --force if replacement is explicitly intended.'
            elif (
                'hard link' in low
                or 'cross-device' in low
                or ('link' in low and 'portable' in low)
            ):
                fix_hint = 'Pass --portable-output (or set PIXELART_PORTABLE_OUTPUT=1) on filesystems that reject hard links.'
                hint_doc = hint_doc or 'references/workflows.md'
            elif 'unknown' in low and ('symbol' in low or 'palette' in low):
                fix_hint = 'Ensure every character in rows exists in palette (use null for transparent, e.g. ".": null).'
                hint_doc = hint_doc or 'references/formats.md'
            elif 'row' in low and ('length' in low or 'width' in low or 'same' in low):
                fix_hint = (
                    'Ensure every string in rows has the exact same character count.'
                )
                hint_doc = hint_doc or 'references/formats.md'
            elif 'palette' in low or 'version' in low or 'kind' in low:
                hint_doc = hint_doc or 'references/formats.md'
        if fix_hint:
            err['fix_hint'] = fix_hint
        if hint_doc:
            err['hint_doc'] = hint_doc
        print(json.dumps(err, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
