"""Pure-Python native Aseprite (.aseprite) binary writer and self-checking reader.

Zero external dependencies beyond Python 3.10+ stdlib and Pillow.
Implements the official Aseprite binary specification (little-endian):
  - 128-byte File Header (Magic 0xA5E0, 32-bit RGBA)
  - Frame Header (Magic 0xF1FA, duration_ms, chunk count)
  - Layer Chunk (0x2004): names, visibility, opacity, blend mode
  - Palette Chunk (0x2019): RGBA entries with optional names
  - Cel Chunk (0x2005, Type 2 Compressed Image): zlib level 9, auto-cropped bbox
  - Tags Chunk (0x2018): frame ranges, loop direction, names (compatible with animation.json)
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import struct
import zlib

_RECIPES_DIR = Path(__file__).resolve().parent
if str(_RECIPES_DIR) not in sys.path:
    sys.path.insert(0, str(_RECIPES_DIR))

from PIL import Image
from _common import PixelArtError, configure_stdio, entry, render
from _animation_project import MAX_JSON_BYTES, freeze_sources, plan, read_bounded
from pixelart.core import color as parse_dpa_color
from pixelart.jsonio import parse_json

ASE_FILE_MAGIC = 0xA5E0
ASE_FRAME_MAGIC = 0xF1FA

CHUNK_LAYER = 0x2004
CHUNK_CEL = 0x2005
CHUNK_TAGS = 0x2018
CHUNK_PALETTE = 0x2019

CEL_TYPE_RAW = 0
CEL_TYPE_LINKED = 1
CEL_TYPE_COMPRESSED = 2

LAYER_FLAG_VISIBLE = 1
LAYER_FLAG_EDITABLE = 2
LAYER_FLAG_LOCK_MOVEMENT = 4
LAYER_FLAG_BACKGROUND = 8
LAYER_FLAG_PREFER_LINKED = 16
LAYER_FLAG_COLLAPSED = 32
LAYER_FLAG_REFERENCE = 64

DIRECTION_TO_CODE = {
    'forward': 0,
    'reverse': 1,
    'pingpong': 2,
    'pingpong_reverse': 3,
}
CODE_TO_DIRECTION = {v: k for k, v in DIRECTION_TO_CODE.items()}

_FILE_HEADER_STRUCT = struct.Struct('<IHHHHHIHIIB3sHBBhhHH84s')
_FRAME_HEADER_STRUCT = struct.Struct('<IHHH2sI')
_CHUNK_HEADER_STRUCT = struct.Struct('<IH')
_LAYER_HEADER_STRUCT = struct.Struct('<HHHHHHB3s')
_CEL_HEADER_STRUCT = struct.Struct('<HhhBHh5s')
_TAGS_HEADER_STRUCT = struct.Struct('<H8s')
_TAG_ENTRY_STRUCT = struct.Struct('<HHBH6s3sB')
_PALETTE_HEADER_STRUCT = struct.Struct('<III8s')
_PALETTE_ENTRY_STRUCT = struct.Struct('<HBBBB')


@dataclass(frozen=True)
class AsepriteLayer:
    """Layer metadata for Layer Chunk (0x2004)."""

    name: str = 'Layer 1'
    visible: bool = True
    opacity: int = 255
    blend_mode: int = 0
    editable: bool = True
    layer_type: int = 0
    child_level: int = 0

    def flags(self) -> int:
        value = 0
        if self.visible:
            value |= LAYER_FLAG_VISIBLE
        if self.editable:
            value |= LAYER_FLAG_EDITABLE
        return value


@dataclass(frozen=True)
class AsepriteTag:
    """Animation tag metadata for Tags Chunk (0x2018). Frames are 0-based inclusive."""

    name: str
    from_frame: int
    to_frame: int
    direction: str = 'forward'
    repeat: int = 0
    color: tuple[int, int, int] = (0, 0, 0)


@dataclass(frozen=True)
class AsepritePaletteEntry:
    """Single palette color entry for Palette Chunk (0x2019)."""

    rgba: tuple[int, int, int, int]
    name: str | None = None


@dataclass(frozen=True)
class AsepriteCel:
    """Image cel bound to a layer index within a frame."""

    layer_index: int
    image: Image.Image
    opacity: int = 255
    z_index: int = 0


@dataclass(frozen=True)
class AsepriteFrame:
    """Single animation frame holding duration and per-layer cels."""

    duration_ms: int
    cels: tuple[AsepriteCel, ...]


def _pack_string(value: str) -> bytes:
    encoded = value.encode('utf-8')
    if len(encoded) > 0xFFFF:
        raise PixelArtError(f'aseprite string exceeds 65535 bytes: {value[:32]!r}')
    return struct.pack('<H', len(encoded)) + encoded


def _unpack_string(data: memoryview, offset: int) -> tuple[str, int]:
    if offset + 2 > len(data):
        raise PixelArtError('aseprite: truncated string length')
    (length,) = struct.unpack_from('<H', data, offset)
    offset += 2
    if offset + length > len(data):
        raise PixelArtError('aseprite: truncated string payload')
    text = bytes(data[offset : offset + length]).decode('utf-8')
    return text, offset + length


def _pack_chunk(chunk_type: int, payload: bytes) -> bytes:
    size = _CHUNK_HEADER_STRUCT.size + len(payload)
    return _CHUNK_HEADER_STRUCT.pack(size, chunk_type) + payload


def _encode_layer_chunk(layer: AsepriteLayer) -> bytes:
    if not 0 <= layer.opacity <= 255:
        raise PixelArtError(f'layer opacity out of range 0..255: {layer.opacity}')
    payload = _LAYER_HEADER_STRUCT.pack(
        layer.flags(),
        layer.layer_type,
        layer.child_level,
        0,
        0,
        layer.blend_mode,
        layer.opacity,
        b'\x00\x00\x00',
    ) + _pack_string(layer.name)
    return _pack_chunk(CHUNK_LAYER, payload)


def _encode_palette_chunk(entries: Sequence[AsepritePaletteEntry]) -> bytes:
    if not entries:
        entries = (AsepritePaletteEntry((0, 0, 0, 0), None),)
    count = len(entries)
    parts = [
        _PALETTE_HEADER_STRUCT.pack(count, 0, count - 1, b'\x00' * 8)
    ]
    for entry_item in entries:
        r, g, b, a = entry_item.rgba
        has_name = bool(entry_item.name)
        flags = 1 if has_name else 0
        parts.append(_PALETTE_ENTRY_STRUCT.pack(flags, r, g, b, a))
        if has_name:
            parts.append(_pack_string(entry_item.name or ''))
    return _pack_chunk(CHUNK_PALETTE, b''.join(parts))


def _encode_tags_chunk(tags: Sequence[AsepriteTag], frame_count: int) -> bytes:
    parts = [_TAGS_HEADER_STRUCT.pack(len(tags), b'\x00' * 8)]
    for tag in tags:
        if tag.direction not in DIRECTION_TO_CODE:
            raise PixelArtError(f'unknown tag direction: {tag.direction!r}')
        if not (0 <= tag.from_frame <= tag.to_frame < frame_count):
            raise PixelArtError(
                f'tag {tag.name!r} frame range [{tag.from_frame}, {tag.to_frame}] '
                f'out of bounds for {frame_count} frames'
            )
        r, g, b = tag.color
        parts.append(
            _TAG_ENTRY_STRUCT.pack(
                tag.from_frame,
                tag.to_frame,
                DIRECTION_TO_CODE[tag.direction],
                tag.repeat,
                b'\x00' * 6,
                bytes((r & 0xFF, g & 0xFF, b & 0xFF)),
                0,
            )
        )
        parts.append(_pack_string(tag.name))
    return _pack_chunk(CHUNK_TAGS, b''.join(parts))


def _normalize_transparent_rgba(img: Image.Image) -> Image.Image:
    """Normalize all alpha==0 pixels to (0, 0, 0, 0) for canonical RGBA handling."""
    rgba = img.convert('RGBA')
    mask = rgba.getchannel('A').point(lambda a: 255 if a else 0)
    zero = Image.new('RGBA', rgba.size, (0, 0, 0, 0))
    return Image.composite(rgba, zero, mask)


def _encode_cel_chunk(
    cel: AsepriteCel, canvas_width: int, canvas_height: int
) -> bytes | None:
    if not 0 <= cel.opacity <= 255:
        raise PixelArtError(f'cel opacity out of range 0..255: {cel.opacity}')
    rgba_img = _normalize_transparent_rgba(cel.image)
    if rgba_img.size != (canvas_width, canvas_height):
        raise PixelArtError(
            f'cel image size {rgba_img.size} does not match canvas {(canvas_width, canvas_height)}'
        )
    alpha = rgba_img.getchannel('A')
    bbox = alpha.getbbox()
    if bbox is None:
        return None
    x0, y0, x1, y1 = bbox
    if x0 > 0x7FFF or y0 > 0x7FFF:
        raise PixelArtError(
            f'cel origin {(x0, y0)} exceeds signed 16-bit Aseprite limit (32767)'
        )
    cropped = rgba_img.crop(bbox)
    w, h = cropped.size
    compressed = zlib.compress(cropped.tobytes(), level=9)
    header = _CEL_HEADER_STRUCT.pack(
        cel.layer_index,
        x0,
        y0,
        cel.opacity,
        CEL_TYPE_COMPRESSED,
        cel.z_index,
        b'\x00' * 5,
    )
    body = struct.pack('<HH', w, h) + compressed
    return _pack_chunk(CHUNK_CEL, header + body)


def extract_palette_from_images(
    images: Sequence[Image.Image],
    *,
    named_entries: Sequence[AsepritePaletteEntry] = (),
) -> list[AsepritePaletteEntry]:
    """Deterministically collect unique RGBA colors (named entries first, then scan order)."""
    entries: list[AsepritePaletteEntry] = []
    seen: set[tuple[int, int, int, int]] = set()
    for item in named_entries:
        rgba = tuple(int(c) & 0xFF for c in item.rgba)
        if rgba not in seen:
            seen.add(rgba)
            entries.append(AsepritePaletteEntry(rgba, item.name))
    for img in images:
        rgba_img = img.convert('RGBA')
        raw = rgba_img.tobytes()
        mv = memoryview(raw)
        for i in range(0, len(mv), 4):
            a = mv[i + 3]
            if a == 0:
                continue
            rgba = (mv[i], mv[i + 1], mv[i + 2], a)
            if rgba not in seen:
                seen.add(rgba)
                entries.append(AsepritePaletteEntry(rgba, None))
    if not entries:
        entries.append(AsepritePaletteEntry((0, 0, 0, 0), None))
    return entries


def encode_aseprite(
    width: int,
    height: int,
    frames: Sequence[AsepriteFrame],
    *,
    layers: Sequence[AsepriteLayer] | None = None,
    palette: Sequence[AsepritePaletteEntry] | None = None,
    tags: Sequence[AsepriteTag] | None = None,
    grid: tuple[int, int, int, int] = (0, 0, 16, 16),
) -> bytes:
    """Encode frames, layers, palette, and tags into deterministic `.aseprite` bytes."""
    if not (1 <= width <= 0xFFFF and 1 <= height <= 0xFFFF):
        raise PixelArtError(f'canvas size out of range: {(width, height)}')
    if not frames:
        raise PixelArtError('at least one frame is required')
    if len(frames) > 0xFFFF:
        raise PixelArtError(f'frame count exceeds 65535: {len(frames)}')

    layer_list = list(layers) if layers is not None else [AsepriteLayer('Layer 1')]
    if not layer_list:
        raise PixelArtError('at least one layer is required')
    tag_list = list(tags) if tags is not None else []

    if palette is None:
        all_images = [cel.image for frame in frames for cel in frame.cels]
        palette_list = extract_palette_from_images(all_images)
    else:
        palette_list = list(palette)
        if not palette_list:
            palette_list = [AsepritePaletteEntry((0, 0, 0, 0), None)]

    encoded_frames: list[bytes] = []
    for frame_idx, frame in enumerate(frames):
        if not 0 <= frame.duration_ms <= 0xFFFF:
            raise PixelArtError(
                f'frame[{frame_idx}] duration_ms out of range 0..65535: {frame.duration_ms}'
            )
        chunks: list[bytes] = []
        if frame_idx == 0:
            chunks.append(_encode_palette_chunk(palette_list))
            for layer in layer_list:
                chunks.append(_encode_layer_chunk(layer))
            if tag_list:
                chunks.append(_encode_tags_chunk(tag_list, len(frames)))
        for cel in frame.cels:
            if not 0 <= cel.layer_index < len(layer_list):
                raise PixelArtError(
                    f'frame[{frame_idx}] cel layer_index {cel.layer_index} out of bounds'
                )
            chunk = _encode_cel_chunk(cel, width, height)
            if chunk is not None:
                chunks.append(chunk)

        chunk_count = len(chunks)
        old_chunks = chunk_count if chunk_count < 0xFFFF else 0xFFFF
        body = b''.join(chunks)
        frame_bytes = _FRAME_HEADER_STRUCT.size + len(body)
        frame_header = _FRAME_HEADER_STRUCT.pack(
            frame_bytes,
            ASE_FRAME_MAGIC,
            old_chunks,
            frame.duration_ms,
            b'\x00\x00',
            chunk_count,
        )
        encoded_frames.append(frame_header + body)

    frames_payload = b''.join(encoded_frames)
    total_size = _FILE_HEADER_STRUCT.size + len(frames_payload)
    grid_x, grid_y, grid_w, grid_h = grid
    speed = frames[0].duration_ms if frames[0].duration_ms > 0 else 100
    num_colors = min(len(palette_list), 0xFFFF)

    file_header = _FILE_HEADER_STRUCT.pack(
        total_size,
        ASE_FILE_MAGIC,
        len(frames),
        width,
        height,
        32,  # color depth: 32-bit RGBA
        1,   # flags: bit 0 = layer opacity valid
        speed,
        0,
        0,
        0,   # transparent palette index (unused for RGBA)
        b'\x00\x00\x00',
        num_colors,
        1,   # pixel width
        1,   # pixel height
        grid_x,
        grid_y,
        grid_w,
        grid_h,
        b'\x00' * 84,
    )
    return file_header + frames_payload


def _alpha_composite_with_opacity(
    base: Image.Image, overlay: Image.Image, opacity: int
) -> Image.Image:
    if opacity <= 0:
        return base
    if opacity < 255:
        ov = overlay.copy()
        r, g, b, a = ov.split()
        a = a.point(lambda v: (v * opacity + 127) // 255)
        ov = Image.merge('RGBA', (r, g, b, a))
    else:
        ov = overlay
    return Image.alpha_composite(base, ov)


def parse_aseprite_bytes(
    data: bytes, *, include_images: bool = False
) -> dict:
    """Parse `.aseprite` binary bytes and reconstruct all metadata and pixel buffers."""
    mv = memoryview(data)
    if len(mv) < _FILE_HEADER_STRUCT.size:
        raise PixelArtError('aseprite: file shorter than 128-byte header')

    (
        file_size,
        magic,
        num_frames,
        width,
        height,
        color_depth,
        flags,
        speed,
        _zero1,
        _zero2,
        transparent_index,
        _ignore,
        num_colors,
        pixel_w,
        pixel_h,
        grid_x,
        grid_y,
        grid_w,
        grid_h,
        _reserved,
    ) = _FILE_HEADER_STRUCT.unpack_from(mv, 0)

    if magic != ASE_FILE_MAGIC:
        raise PixelArtError(f'aseprite: bad file magic 0x{magic:04X}, expected 0xA5E0')
    if file_size != len(mv):
        raise PixelArtError(
            f'aseprite: header file_size {file_size} != actual {len(mv)}'
        )
    if color_depth != 32:
        raise PixelArtError(
            f'aseprite: only 32-bit RGBA supported by reader, got {color_depth}'
        )

    layers: list[dict] = []
    palette: list[dict] = []
    tags: list[dict] = []
    frames_meta: list[dict] = []
    # Map (frame_idx, layer_idx) -> (full_canvas_rgba_image, cel_meta)
    cel_store: dict[tuple[int, int], tuple[Image.Image, dict]] = {}

    offset = _FILE_HEADER_STRUCT.size
    for frame_idx in range(num_frames):
        if offset + _FRAME_HEADER_STRUCT.size > len(mv):
            raise PixelArtError(f'aseprite: truncated frame[{frame_idx}] header')
        (
            frame_bytes,
            frame_magic,
            old_chunks,
            duration_ms,
            _f_reserved,
            new_chunks,
        ) = _FRAME_HEADER_STRUCT.unpack_from(mv, offset)
        if frame_magic != ASE_FRAME_MAGIC:
            raise PixelArtError(
                f'aseprite: frame[{frame_idx}] bad magic 0x{frame_magic:04X}'
            )
        frame_end = offset + frame_bytes
        if frame_end > len(mv):
            raise PixelArtError(f'aseprite: frame[{frame_idx}] extends past EOF')
        chunk_count = new_chunks if new_chunks != 0 else old_chunks
        cursor = offset + _FRAME_HEADER_STRUCT.size

        frame_cels_meta: list[dict] = []
        for chunk_idx in range(chunk_count):
            if cursor + _CHUNK_HEADER_STRUCT.size > frame_end:
                raise PixelArtError(
                    f'aseprite: truncated chunk header in frame[{frame_idx}][{chunk_idx}]'
                )
            chunk_size, chunk_type = _CHUNK_HEADER_STRUCT.unpack_from(mv, cursor)
            if chunk_size < _CHUNK_HEADER_STRUCT.size or cursor + chunk_size > frame_end:
                raise PixelArtError(
                    f'aseprite: invalid chunk size {chunk_size} in frame[{frame_idx}]'
                )
            c_start = cursor + _CHUNK_HEADER_STRUCT.size
            c_end = cursor + chunk_size

            if chunk_type == CHUNK_LAYER:
                (
                    l_flags,
                    l_type,
                    child_level,
                    _def_w,
                    _def_h,
                    blend_mode,
                    l_opacity,
                    _l_res,
                ) = _LAYER_HEADER_STRUCT.unpack_from(mv, c_start)
                name, _ = _unpack_string(mv, c_start + _LAYER_HEADER_STRUCT.size)
                layers.append(
                    {
                        'index': len(layers),
                        'name': name,
                        'visible': bool(l_flags & LAYER_FLAG_VISIBLE),
                        'editable': bool(l_flags & LAYER_FLAG_EDITABLE),
                        'flags': l_flags,
                        'layer_type': l_type,
                        'child_level': child_level,
                        'blend_mode': blend_mode,
                        'opacity': l_opacity,
                    }
                )
            elif chunk_type == CHUNK_PALETTE:
                if c_start + _PALETTE_HEADER_STRUCT.size > c_end:
                    raise PixelArtError('aseprite: truncated palette header')
                pal_size, first_idx, last_idx, _p_res = _PALETTE_HEADER_STRUCT.unpack_from(
                    mv, c_start
                )
                if first_idx > last_idx or last_idx >= pal_size:
                    raise PixelArtError(
                        f'aseprite: palette index range [{first_idx}, {last_idx}] '
                        f'out of bounds for palette size {pal_size}'
                    )
                p_cur = c_start + _PALETTE_HEADER_STRUCT.size
                # Resize palette list if needed
                while len(palette) < pal_size:
                    palette.append(
                        {
                            'index': len(palette),
                            'rgba': [0, 0, 0, 0],
                            'hex': '#00000000',
                            'name': None,
                        }
                    )
                for p_idx in range(first_idx, last_idx + 1):
                    if p_cur + _PALETTE_ENTRY_STRUCT.size > c_end:
                        raise PixelArtError(
                            f'aseprite: truncated palette entry at index {p_idx}'
                        )
                    e_flags, r, g, b, a = _PALETTE_ENTRY_STRUCT.unpack_from(mv, p_cur)
                    p_cur += _PALETTE_ENTRY_STRUCT.size
                    e_name = None
                    if e_flags & 1:
                        e_name, p_cur = _unpack_string(mv, p_cur)
                    hex_str = (
                        f'#{r:02X}{g:02X}{b:02X}'
                        if a == 255
                        else f'#{r:02X}{g:02X}{b:02X}{a:02X}'
                    )
                    palette[p_idx] = {
                        'index': p_idx,
                        'rgba': [r, g, b, a],
                        'hex': hex_str,
                        'name': e_name,
                    }
            elif chunk_type == CHUNK_TAGS:
                num_tags, _t_res = _TAGS_HEADER_STRUCT.unpack_from(mv, c_start)
                t_cur = c_start + _TAGS_HEADER_STRUCT.size
                for _ in range(num_tags):
                    (
                        from_frame,
                        to_frame,
                        direction_code,
                        repeat,
                        _t_future,
                        rgb_bytes,
                        _t_extra,
                    ) = _TAG_ENTRY_STRUCT.unpack_from(mv, t_cur)
                    t_cur += _TAG_ENTRY_STRUCT.size
                    tag_name, t_cur = _unpack_string(mv, t_cur)
                    tags.append(
                        {
                            'name': tag_name,
                            'from_frame': from_frame,
                            'to_frame': to_frame,
                            'direction': CODE_TO_DIRECTION.get(direction_code, 'forward'),
                            'direction_code': direction_code,
                            'repeat': repeat,
                            'color': [rgb_bytes[0], rgb_bytes[1], rgb_bytes[2]],
                        }
                    )
            elif chunk_type == CHUNK_CEL:
                (
                    layer_idx,
                    cel_x,
                    cel_y,
                    cel_opacity,
                    cel_type,
                    z_index,
                    _c_res,
                ) = _CEL_HEADER_STRUCT.unpack_from(mv, c_start)
                body_pos = c_start + _CEL_HEADER_STRUCT.size
                if cel_type == CEL_TYPE_LINKED:
                    (linked_frame,) = struct.unpack_from('<H', mv, body_pos)
                    linked = cel_store.get((linked_frame, layer_idx))
                    if linked is None:
                        raise PixelArtError(
                            f'aseprite: linked cel refers to missing ({linked_frame}, {layer_idx})'
                        )
                    canvas_img = linked[0].copy()
                    cel_w, cel_h = width, height
                elif cel_type in (CEL_TYPE_RAW, CEL_TYPE_COMPRESSED):
                    cel_w, cel_h = struct.unpack_from('<HH', mv, body_pos)
                    pix_data = bytes(mv[body_pos + 4 : c_end])
                    if cel_type == CEL_TYPE_COMPRESSED:
                        pix_data = zlib.decompress(pix_data)
                    expected = cel_w * cel_h * 4
                    if len(pix_data) != expected:
                        raise PixelArtError(
                            f'aseprite: cel pixel byte length {len(pix_data)} != {expected}'
                        )
                    cel_img = Image.frombytes('RGBA', (cel_w, cel_h), pix_data)
                    canvas_img = Image.new('RGBA', (width, height), (0, 0, 0, 0))
                    canvas_img.paste(cel_img, (cel_x, cel_y))
                else:
                    raise PixelArtError(f'aseprite: unsupported cel_type {cel_type}')

                c_meta = {
                    'layer_index': layer_idx,
                    'x': cel_x,
                    'y': cel_y,
                    'width': cel_w,
                    'height': cel_h,
                    'opacity': cel_opacity,
                    'cel_type': cel_type,
                    'z_index': z_index,
                    'rgba_sha256': hashlib.sha256(canvas_img.tobytes()).hexdigest(),
                }
                cel_store[(frame_idx, layer_idx)] = (canvas_img, c_meta)
                frame_cels_meta.append(c_meta)

            cursor = c_end

        # Composite visible layers in layer order
        composited = Image.new('RGBA', (width, height), (0, 0, 0, 0))
        layer_images: dict[int, Image.Image] = {}
        for l_info in layers:
            li = l_info['index']
            stored = cel_store.get((frame_idx, li))
            if stored is None:
                continue
            cel_canvas, cel_meta = stored
            layer_images[li] = cel_canvas
            if not l_info['visible']:
                continue
            eff_opacity = (l_info['opacity'] * cel_meta['opacity'] + 127) // 255
            composited = _alpha_composite_with_opacity(composited, cel_canvas, eff_opacity)

        frame_record: dict = {
            'index': frame_idx,
            'duration_ms': duration_ms,
            'cels': frame_cels_meta,
            'composite_sha256': hashlib.sha256(composited.tobytes()).hexdigest(),
        }
        if include_images:
            frame_record['composite_image'] = composited
            frame_record['layer_images'] = layer_images
        frames_meta.append(frame_record)
        offset = frame_end

    return {
        'header': {
            'file_size': file_size,
            'magic': f'0x{magic:04X}',
            'frames': num_frames,
            'width': width,
            'height': height,
            'color_depth': color_depth,
            'flags': flags,
            'speed': speed,
            'transparent_index': transparent_index,
            'num_colors': num_colors,
            'pixel_ratio': [pixel_w, pixel_h],
            'grid': [grid_x, grid_y, grid_w, grid_h],
        },
        'layers': layers,
        'palette': palette,
        'tags': tags,
        'frames': frames_meta,
        'file_sha256': hashlib.sha256(data).hexdigest(),
    }


def inspect_aseprite(
    path: str | Path, *, include_images: bool = False
) -> dict:
    """Read and parse an `.aseprite` file from disk for lossless verification."""
    data = Path(path).read_bytes()
    return parse_aseprite_bytes(data, include_images=include_images)


def write_aseprite(
    out_path: str | Path,
    width: int,
    height: int,
    frames: Sequence[AsepriteFrame],
    *,
    layers: Sequence[AsepriteLayer] | None = None,
    palette: Sequence[AsepritePaletteEntry] | None = None,
    tags: Sequence[AsepriteTag] | None = None,
    grid: tuple[int, int, int, int] = (0, 0, 16, 16),
    force: bool = False,
    verify: bool = True,
) -> dict:
    """Encode, write, and optionally round-trip verify an `.aseprite` file."""
    target = Path(out_path)
    if target.exists() and not force:
        raise PixelArtError(f'output already exists: {target}; pass --force to overwrite')
    raw = encode_aseprite(
        width, height, frames, layers=layers, palette=palette, tags=tags, grid=grid
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(raw)
    report: dict = {
        'out': str(target.resolve()),
        'bytes': len(raw),
        'sha256': hashlib.sha256(raw).hexdigest(),
        'width': width,
        'height': height,
        'frames': len(frames),
        'layers': len(layers) if layers is not None else 1,
        'tags': len(tags) if tags is not None else 0,
        'verified': False,
    }
    if verify:
        parsed = parse_aseprite_bytes(raw, include_images=True)
        if parsed['header']['frames'] != len(frames):
            raise PixelArtError('aseprite verify failed: frame count mismatch')
        for f_idx, (src_frame, parsed_frame) in enumerate(zip(frames, parsed['frames'])):
            if parsed_frame['duration_ms'] != src_frame.duration_ms:
                raise PixelArtError(f'aseprite verify failed: frame[{f_idx}] duration mismatch')
            for cel in src_frame.cels:
                expected_rgba = _normalize_transparent_rgba(cel.image)
                actual_rgba = parsed_frame['layer_images'].get(cel.layer_index)
                if actual_rgba is None:
                    if expected_rgba.getchannel('A').getbbox() is not None:
                        raise PixelArtError(
                            f'aseprite verify failed: missing cel ({f_idx}, {cel.layer_index})'
                        )
                elif _normalize_transparent_rgba(actual_rgba).tobytes() != expected_rgba.tobytes():
                    raise PixelArtError(
                        f'aseprite verify failed: pixel mismatch at ({f_idx}, {cel.layer_index})'
                    )
        report['palette_size'] = len(parsed['palette'])
        report['verified'] = True
    return report


def export_from_spec(
    spec_path: str | Path,
    out_path: str | Path,
    *,
    layer_name: str = 'Layer 1',
    duration_ms: int = 100,
    force: bool = False,
    verify: bool = True,
) -> dict:
    """Render a DPA JSON v1 spec and export it directly to `.aseprite`."""
    spec_file = Path(spec_path)
    spec_obj = parse_json(spec_file.read_text(encoding='utf-8-sig'))
    image = render(spec_obj).convert('RGBA')

    named_entries: list[AsepritePaletteEntry] = []
    if isinstance(spec_obj, Mapping) and isinstance(spec_obj.get('palette'), Mapping):
        for name, raw_val in spec_obj['palette'].items():
            rgba = parse_dpa_color(raw_val)
            named_entries.append(AsepritePaletteEntry(rgba, str(name)))

    palette = extract_palette_from_images([image], named_entries=named_entries)
    frames = (AsepriteFrame(duration_ms, (AsepriteCel(0, image),)),)
    layers = (AsepriteLayer(layer_name),)
    return write_aseprite(
        out_path,
        image.width,
        image.height,
        frames,
        layers=layers,
        palette=palette,
        force=force,
        verify=verify,
    )


def export_from_png(
    png_path: str | Path,
    out_path: str | Path,
    *,
    layer_name: str = 'Layer 1',
    duration_ms: int = 100,
    force: bool = False,
    verify: bool = True,
) -> dict:
    """Export a single PNG image to `.aseprite`."""
    with Image.open(Path(png_path)) as opened:
        image = opened.convert('RGBA')
    palette = extract_palette_from_images([image])
    frames = (AsepriteFrame(duration_ms, (AsepriteCel(0, image),)),)
    layers = (AsepriteLayer(layer_name),)
    return write_aseprite(
        out_path,
        image.width,
        image.height,
        frames,
        layers=layers,
        palette=palette,
        force=force,
        verify=verify,
    )


def export_from_animation(
    animation_path: str | Path,
    out_path: str | Path,
    *,
    layer_name: str = 'Layer 1',
    force: bool = False,
    verify: bool = True,
) -> dict:
    """Export an `animation_export.py` compatible `animation.json` to multi-frame `.aseprite` with Tags."""
    anim_file = Path(animation_path)
    project = parse_json(
        read_bounded(anim_file, MAX_JSON_BYTES, 'animation JSON bytes').decode('utf-8-sig')
    )
    normalized, sequences = plan(project)
    paths, _snapshots, decoded, _records = freeze_sources(
        normalized, sequences, anim_file.resolve().parent
    )
    images = [decoded[p].convert('RGBA') for p in paths]
    width, height = images[0].size

    frames = tuple(
        AsepriteFrame(
            duration_ms=int(frame_def['duration_ms']),
            cels=(AsepriteCel(0, img),),
        )
        for frame_def, img in zip(normalized['frames'], images)
    )
    tags = tuple(
        AsepriteTag(
            name=action['name'],
            from_frame=int(action['range'][0]),
            to_frame=int(action['range'][1]) - 1,
            direction=action.get('direction', 'forward'),
        )
        for action in normalized['actions']
    )
    palette = extract_palette_from_images(images)
    layers = (AsepriteLayer(layer_name),)
    return write_aseprite(
        out_path,
        width,
        height,
        frames,
        layers=layers,
        palette=palette,
        tags=tags,
        force=force,
        verify=verify,
    )


def build_parser() -> argparse.ArgumentParser:
    cli = argparse.ArgumentParser(
        description='Pure-Python native Aseprite (.aseprite) binary exporter and inspector.'
    )
    source = cli.add_mutually_exclusive_group(required=True)
    source.add_argument('--spec', type=Path, help='DPA JSON v1 specification to render and export.')
    source.add_argument('--png', type=Path, help='Single PNG image to export.')
    source.add_argument(
        '--animation',
        type=Path,
        help='png-animation v1 JSON (compatible with animation_export.py) to export with Tags.',
    )
    source.add_argument('--inspect', type=Path, help='Inspect an existing .aseprite file as JSON.')
    cli.add_argument('--out', type=Path, help='Destination .aseprite file path (required for export).')
    cli.add_argument('--layer-name', default='Layer 1', help='Default layer name.')
    cli.add_argument(
        '--duration-ms',
        type=int,
        default=100,
        help='Frame duration in milliseconds for --spec or --png (default: 100).',
    )
    cli.add_argument('--force', action='store_true', help='Overwrite existing output file.')
    cli.add_argument(
        '--no-verify',
        action='store_true',
        help='Skip post-write lossless round-trip verification.',
    )
    cli.add_argument('--compact', action='store_true', help='Emit compact single-line JSON output.')
    return cli


def main(argv: Sequence[str] | None = None) -> None:
    configure_stdio()
    cli = build_parser()
    args = cli.parse_args(argv)
    if args.inspect is not None:
        result = inspect_aseprite(args.inspect, include_images=False)
        print(json.dumps(result, ensure_ascii=False, separators=(',', ':') if args.compact else None))
        return
    if args.out is None:
        cli.error('--out is required unless --inspect is used')
    verify = not args.no_verify
    if args.spec is not None:
        result = export_from_spec(
            args.spec,
            args.out,
            layer_name=args.layer_name,
            duration_ms=args.duration_ms,
            force=args.force,
            verify=verify,
        )
    elif args.png is not None:
        result = export_from_png(
            args.png,
            args.out,
            layer_name=args.layer_name,
            duration_ms=args.duration_ms,
            force=args.force,
            verify=verify,
        )
    else:
        result = export_from_animation(
            args.animation,
            args.out,
            layer_name=args.layer_name,
            force=args.force,
            verify=verify,
        )
    print(json.dumps(result, ensure_ascii=False, separators=(',', ':') if args.compact else None))


if __name__ == '__main__':
    entry(main)
