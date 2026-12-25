"""Deterministic Autotile Synthesis (Dual-Grid 5->16 & Blob47 13->47) + Engine Exporters.

Zero external dependencies beyond Python 3.10+ standard library and Pillow.
All pixel operations are 100% integer-pixel, non-antialiased, and byte-deterministic.
"""
from __future__ import annotations

import argparse
from io import BytesIO
import json
from pathlib import Path
import sys

sys.dont_write_bytecode = True
import xml.etree.ElementTree as ET

from PIL import Image

try:
    from recipes._common import configure_stdio
except (ImportError, SystemExit):
    try:
        from _common import configure_stdio
    except (ImportError, SystemExit):
        def configure_stdio() -> None:
            for stream in (sys.stdout, sys.stderr):
                if stream is None or not hasattr(stream, "reconfigure"):
                    continue
                try:
                    stream.reconfigure(encoding="utf-8", errors="replace")
                except (OSError, ValueError, LookupError):
                    try:
                        stream.reconfigure(errors="replace")
                    except (OSError, ValueError):
                        pass

# ---------------------------------------------------------------------------
# Dual-Grid 4-corner bitmask constants & mapping (5 core seeds + full -> 16)
# ---------------------------------------------------------------------------

DG_TL = 1 << 0  # 1: Top-Left corner
DG_TR = 1 << 1  # 2: Top-Right corner
DG_BR = 1 << 2  # 4: Bottom-Right corner
DG_BL = 1 << 3  # 8: Bottom-Left corner

DUAL_GRID_SEED_NAMES = (
    "empty",
    "single_corner",
    "straight_edge",
    "opposite_corners",
    "three_corners",
    "full",
)

# Canonical seed orientations:
# - empty:            0000 (0)
# - single_corner:    TL filled (mask 1)
# - straight_edge:    TL + TR filled, i.e. top edge (mask 3)
# - opposite_corners: TL + BR filled (mask 5)
# - three_corners:    TL + TR + BR filled, BL empty (mask 7)
# - full:             TL + TR + BR + BL filled (mask 15)
#
# Rotating 90 deg clockwise shifts bits: TL(1)->TR(2)->BR(4)->BL(8)->TL(1).
DUAL_GRID_BITMASK_TABLE: dict[int, tuple[str, int]] = {
    0: ("empty", 0),
    1: ("single_corner", 0),
    2: ("single_corner", 90),
    4: ("single_corner", 180),
    8: ("single_corner", 270),
    3: ("straight_edge", 0),
    6: ("straight_edge", 90),
    12: ("straight_edge", 180),
    9: ("straight_edge", 270),
    5: ("opposite_corners", 0),
    10: ("opposite_corners", 90),
    7: ("three_corners", 0),
    14: ("three_corners", 90),
    13: ("three_corners", 180),
    11: ("three_corners", 270),
    15: ("full", 0),
}

# ---------------------------------------------------------------------------
# Blob47 8-neighbor bitmask constants & 256 -> 47 canonical reduction
# ---------------------------------------------------------------------------

BIT_N = 1 << 0    # 1
BIT_NE = 1 << 1   # 2
BIT_E = 1 << 2    # 4
BIT_SE = 1 << 3   # 8
BIT_S = 1 << 4    # 16
BIT_SW = 1 << 5   # 32
BIT_W = 1 << 6    # 64
BIT_NW = 1 << 7   # 128

BLOB47_SEED_NAMES = (
    "full",
    "edge_top",
    "edge_right",
    "edge_bottom",
    "edge_left",
    "outer_tl",
    "outer_tr",
    "outer_br",
    "outer_bl",
    "inner_tl",
    "inner_tr",
    "inner_br",
    "inner_bl",
)


def reduce_blob47_mask(raw_mask: int) -> int:
    """Reduce an 8-neighbor bitmask (0..255) to its canonical Blob47 mask.

    Diagonal bits are preserved only when both adjacent cardinal bits are set.
    """
    m = raw_mask & 0xFF
    out = m & (BIT_N | BIT_E | BIT_S | BIT_W)
    if (m & BIT_N) and (m & BIT_E) and (m & BIT_NE):
        out |= BIT_NE
    if (m & BIT_S) and (m & BIT_E) and (m & BIT_SE):
        out |= BIT_SE
    if (m & BIT_S) and (m & BIT_W) and (m & BIT_SW):
        out |= BIT_SW
    if (m & BIT_N) and (m & BIT_W) and (m & BIT_NW):
        out |= BIT_NW
    return out


# Complete 256 -> 47 lookup table
BLOB47_REDUCTION_256: tuple[int, ...] = tuple(
    reduce_blob47_mask(m) for m in range(256)
)

# Standard 12x4 Godot 3x3 minimal layout (47 tiles + 1 empty slot at (11, 3)).
# Grouped logically by silhouette family for clean visual inspection in Godot/Tiled.
BLOB47_LAYOUT_12X4: tuple[tuple[int, int, int], ...] = (
    # Row 0: isolated, 1-edge caps, straight corridors, basic 3x3 outer frame
    (0, 0, 0),
    (1, 0, BIT_S),
    (2, 0, BIT_N | BIT_S),
    (3, 0, BIT_N),
    (4, 0, BIT_E),
    (5, 0, BIT_E | BIT_W),
    (6, 0, BIT_W),
    (7, 0, BIT_E | BIT_SE | BIT_S),
    (8, 0, BIT_E | BIT_SE | BIT_S | BIT_SW | BIT_W),
    (9, 0, BIT_S | BIT_SW | BIT_W),
    (10, 0, BIT_N | BIT_NE | BIT_E | BIT_SE | BIT_S),
    (11, 0, BIT_N | BIT_NE | BIT_E | BIT_SE | BIT_S | BIT_SW | BIT_W | BIT_NW),
    # Row 1: remaining outer frame + L-corners without diagonals + T-junctions
    (0, 1, BIT_N | BIT_S | BIT_SW | BIT_W | BIT_NW),
    (1, 1, BIT_N | BIT_NE | BIT_E),
    (2, 1, BIT_N | BIT_NE | BIT_E | BIT_W | BIT_NW),
    (3, 1, BIT_N | BIT_W | BIT_NW),
    (4, 1, BIT_E | BIT_S),
    (5, 1, BIT_S | BIT_W),
    (6, 1, BIT_N | BIT_E),
    (7, 1, BIT_N | BIT_W),
    (8, 1, BIT_E | BIT_S | BIT_W),
    (9, 1, BIT_N | BIT_E | BIT_S),
    (10, 1, BIT_N | BIT_S | BIT_W),
    (11, 1, BIT_N | BIT_E | BIT_W),
    # Row 2: T-junctions with 1 diagonal + 4-way cross & 1-diagonal crosses
    (0, 2, BIT_E | BIT_SE | BIT_S | BIT_W),
    (1, 2, BIT_E | BIT_S | BIT_SW | BIT_W),
    (2, 2, BIT_N | BIT_NE | BIT_E | BIT_S),
    (3, 2, BIT_N | BIT_E | BIT_SE | BIT_S),
    (4, 2, BIT_N | BIT_S | BIT_SW | BIT_W),
    (5, 2, BIT_N | BIT_S | BIT_W | BIT_NW),
    (6, 2, BIT_N | BIT_NE | BIT_E | BIT_W),
    (7, 2, BIT_N | BIT_E | BIT_W | BIT_NW),
    (8, 2, BIT_N | BIT_E | BIT_S | BIT_W),
    (9, 2, BIT_N | BIT_NE | BIT_E | BIT_S | BIT_W),
    (10, 2, BIT_N | BIT_E | BIT_SE | BIT_S | BIT_W),
    (11, 2, BIT_N | BIT_E | BIT_S | BIT_SW | BIT_W),
    # Row 3: remaining 1-, 2-, and 3-diagonal crosses (11 tiles; (11,3) empty)
    (0, 3, BIT_N | BIT_E | BIT_S | BIT_W | BIT_NW),
    (1, 3, BIT_N | BIT_NE | BIT_E | BIT_SE | BIT_S | BIT_W),
    (2, 3, BIT_N | BIT_E | BIT_SE | BIT_S | BIT_SW | BIT_W),
    (3, 3, BIT_N | BIT_E | BIT_S | BIT_SW | BIT_W | BIT_NW),
    (4, 3, BIT_N | BIT_NE | BIT_E | BIT_S | BIT_W | BIT_NW),
    (5, 3, BIT_N | BIT_NE | BIT_E | BIT_S | BIT_SW | BIT_W),
    (6, 3, BIT_N | BIT_E | BIT_SE | BIT_S | BIT_W | BIT_NW),
    (7, 3, BIT_N | BIT_NE | BIT_E | BIT_SE | BIT_S | BIT_SW | BIT_W),
    (8, 3, BIT_N | BIT_E | BIT_SE | BIT_S | BIT_SW | BIT_W | BIT_NW),
    (9, 3, BIT_N | BIT_NE | BIT_E | BIT_S | BIT_SW | BIT_W | BIT_NW),
    (10, 3, BIT_N | BIT_NE | BIT_E | BIT_SE | BIT_S | BIT_W | BIT_NW),
)

BLOB47_CANONICAL_MASKS: frozenset[int] = frozenset(
    m for _, _, m in BLOB47_LAYOUT_12X4
)

assert len(BLOB47_LAYOUT_12X4) == 47
assert len(BLOB47_CANONICAL_MASKS) == 47
assert BLOB47_CANONICAL_MASKS == frozenset(BLOB47_REDUCTION_256)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _rotate_cw(img: Image.Image, degrees_cw: int) -> Image.Image:
    """Lossless integer-pixel clockwise rotation by 0/90/180/270 degrees."""
    deg = degrees_cw % 360
    if deg == 0:
        return img.copy()
    if deg == 90:
        return img.transpose(Image.Transpose.ROTATE_270)
    if deg == 180:
        return img.transpose(Image.Transpose.ROTATE_180)
    if deg == 270:
        return img.transpose(Image.Transpose.ROTATE_90)
    raise ValueError(f"Unsupported clockwise rotation: {degrees_cw}")


def _validate_seed_tiles(
    seeds: dict[str, Image.Image],
    required_names: tuple[str, ...],
    *,
    require_even: bool = False,
) -> tuple[int, int]:
    missing = [name for name in required_names if name not in seeds]
    if missing:
        raise ValueError(f"Missing required seed tiles: {missing}")
    first = seeds[required_names[0]]
    w, h = first.size
    if w <= 0 or h <= 0:
        raise ValueError(f"Invalid tile size: {(w, h)}")
    if require_even and (w % 2 != 0 or h % 2 != 0):
        raise ValueError(f"Tile size must be even for quadrant synthesis, got {(w, h)}")
    for name in required_names:
        img = seeds[name]
        if img.size != (w, h):
            raise ValueError(
                f"Seed tile '{name}' size {img.size} does not match expected {(w, h)}"
            )
    return w, h


def encode_png_deterministic(img: Image.Image) -> bytes:
    """Encode an RGBA image to byte-deterministic PNG bytes."""
    buf = BytesIO()
    img.convert("RGBA").save(buf, format="PNG", compress_level=9, optimize=False)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Dual-Grid 5 -> 16 Synthesis
# ---------------------------------------------------------------------------

def synthesize_dual_grid(
    seeds: dict[str, Image.Image],
) -> tuple[Image.Image, dict]:
    """Synthesize a 4x4 (16-tile) Dual-Grid atlas from 5 core seeds + full.

    Args:
        seeds: Mapping with keys 'empty', 'single_corner', 'straight_edge',
            'opposite_corners', 'three_corners', and 'full'.

    Returns:
        (atlas_image, layout_dict)
    """
    tw, th = _validate_seed_tiles(seeds, DUAL_GRID_SEED_NAMES)
    if tw != th:
        raise ValueError(f"Dual-Grid requires square tiles for 90-deg rotation, got {(tw, th)}")

    rgba_seeds = {k: seeds[k].convert("RGBA") for k in DUAL_GRID_SEED_NAMES}
    atlas = Image.new("RGBA", (tw * 4, th * 4), (0, 0, 0, 0))
    tiles_meta = []

    for mask in range(16):
        seed_name, rot_cw = DUAL_GRID_BITMASK_TABLE[mask]
        tile = _rotate_cw(rgba_seeds[seed_name], rot_cw)
        col = mask % 4
        row = mask // 4
        x = col * tw
        y = row * th
        atlas.paste(tile, (x, y))
        tiles_meta.append(
            {
                "mask": mask,
                "col": col,
                "row": row,
                "x": x,
                "y": y,
                "seed": seed_name,
                "rotation_cw": rot_cw,
                "corners": {
                    "tl": bool(mask & DG_TL),
                    "tr": bool(mask & DG_TR),
                    "br": bool(mask & DG_BR),
                    "bl": bool(mask & DG_BL),
                },
            }
        )

    layout = {
        "version": 1,
        "mode": "dual_grid",
        "tile_size": [tw, th],
        "columns": 4,
        "rows": 4,
        "atlas_size": [tw * 4, th * 4],
        "bit_definitions": {"TL": DG_TL, "TR": DG_TR, "BR": DG_BR, "BL": DG_BL},
        "bitmask_table": {
            str(m): {"seed": s, "rotation_cw": r, "col": m % 4, "row": m // 4}
            for m, (s, r) in DUAL_GRID_BITMASK_TABLE.items()
        },
        "tiles": tiles_meta,
    }
    return atlas, layout


# ---------------------------------------------------------------------------
# Blob47 13 -> 47 Quadrant Synthesis
# ---------------------------------------------------------------------------

def _pick_quadrant_seed(
    horiz: bool,
    vert: bool,
    diag: bool,
    *,
    edge_h: str,
    edge_v: str,
    outer: str,
    inner: str,
) -> str:
    if not horiz and not vert:
        return outer
    if horiz and not vert:
        return edge_h
    if not horiz and vert:
        return edge_v
    return "full" if diag else inner


def compose_blob47_tile(
    rgba_seeds: dict[str, Image.Image],
    canonical_mask: int,
    tw: int,
    th: int,
) -> Image.Image:
    """Compose a single Blob47 tile by stitching 4 quadrants from the 13 core seeds."""
    hw = tw // 2
    hh = th // 2
    m = reduce_blob47_mask(canonical_mask)

    n = bool(m & BIT_N)
    ne = bool(m & BIT_NE)
    e = bool(m & BIT_E)
    se = bool(m & BIT_SE)
    s = bool(m & BIT_S)
    sw = bool(m & BIT_SW)
    w = bool(m & BIT_W)
    nw = bool(m & BIT_NW)

    tl_seed = _pick_quadrant_seed(
        w, n, nw, edge_h="edge_top", edge_v="edge_left", outer="outer_tl", inner="inner_tl"
    )
    tr_seed = _pick_quadrant_seed(
        e, n, ne, edge_h="edge_top", edge_v="edge_right", outer="outer_tr", inner="inner_tr"
    )
    br_seed = _pick_quadrant_seed(
        e, s, se, edge_h="edge_bottom", edge_v="edge_right", outer="outer_br", inner="inner_br"
    )
    bl_seed = _pick_quadrant_seed(
        w, s, sw, edge_h="edge_bottom", edge_v="edge_left", outer="outer_bl", inner="inner_bl"
    )

    tile = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
    tile.paste(rgba_seeds[tl_seed].crop((0, 0, hw, hh)), (0, 0))
    tile.paste(rgba_seeds[tr_seed].crop((hw, 0, tw, hh)), (hw, 0))
    tile.paste(rgba_seeds[br_seed].crop((hw, hh, tw, th)), (hw, hh))
    tile.paste(rgba_seeds[bl_seed].crop((0, hh, hw, th)), (0, hh))
    return tile


def synthesize_blob47(
    seeds: dict[str, Image.Image],
) -> tuple[Image.Image, dict]:
    """Synthesize a 12x4 (47-tile Godot 3x3 minimal) Blob47 atlas from 13 core seeds."""
    tw, th = _validate_seed_tiles(seeds, BLOB47_SEED_NAMES, require_even=True)
    rgba_seeds = {k: seeds[k].convert("RGBA") for k in BLOB47_SEED_NAMES}

    cols, rows = 12, 4
    atlas = Image.new("RGBA", (tw * cols, th * rows), (0, 0, 0, 0))
    tiles_meta = []
    canonical_to_slot: dict[int, tuple[int, int]] = {}

    for col, row, mask in BLOB47_LAYOUT_12X4:
        tile = compose_blob47_tile(rgba_seeds, mask, tw, th)
        x = col * tw
        y = row * th
        atlas.paste(tile, (x, y))
        canonical_to_slot[mask] = (col, row)
        tiles_meta.append(
            {
                "mask": mask,
                "col": col,
                "row": row,
                "tile_id": row * cols + col,
                "x": x,
                "y": y,
                "neighbors": {
                    "n": bool(mask & BIT_N),
                    "ne": bool(mask & BIT_NE),
                    "e": bool(mask & BIT_E),
                    "se": bool(mask & BIT_SE),
                    "s": bool(mask & BIT_S),
                    "sw": bool(mask & BIT_SW),
                    "w": bool(mask & BIT_W),
                    "nw": bool(mask & BIT_NW),
                },
            }
        )

    layout = {
        "version": 1,
        "mode": "blob47",
        "tile_size": [tw, th],
        "columns": cols,
        "rows": rows,
        "tile_count": 47,
        "atlas_size": [tw * cols, th * rows],
        "bit_definitions": {
            "N": BIT_N,
            "NE": BIT_NE,
            "E": BIT_E,
            "SE": BIT_SE,
            "S": BIT_S,
            "SW": BIT_SW,
            "W": BIT_W,
            "NW": BIT_NW,
        },
        "reduction_table_256": list(BLOB47_REDUCTION_256),
        "mask_to_slot": {str(m): list(slot) for m, slot in sorted(canonical_to_slot.items())},
        "tiles": tiles_meta,
    }
    return atlas, layout


# ---------------------------------------------------------------------------
# Pure-Text Engine Exporters (Godot 4 .tres & Tiled .tsx)
# ---------------------------------------------------------------------------

_GODOT_BLOB47_BITS: tuple[tuple[int, str], ...] = (
    (BIT_E, "right_side"),
    (BIT_SE, "bottom_right_corner"),
    (BIT_S, "bottom_side"),
    (BIT_SW, "bottom_left_corner"),
    (BIT_W, "left_side"),
    (BIT_NW, "top_left_corner"),
    (BIT_N, "top_side"),
    (BIT_NE, "top_right_corner"),
)

_GODOT_DUAL_GRID_BITS: tuple[tuple[int, str], ...] = (
    (DG_TL, "top_left_corner"),
    (DG_TR, "top_right_corner"),
    (DG_BR, "bottom_right_corner"),
    (DG_BL, "bottom_left_corner"),
)


def _escape_tres_string(value: str) -> str:
    return (
        str(value)
        .replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
    )


def export_godot_tileset_tres(
    layout: dict,
    *,
    texture_res_path: str = "res://tileset.png",
    terrain_name: str = "Terrain",
    terrain_color: tuple[float, float, float, float] = (0.35, 0.72, 0.35, 1.0),
) -> str:
    """Export a Godot 4 (format=3) TileSet .tres with CanvasTexture Nearest & peering_bits."""
    mode = layout.get("mode")
    if mode not in ("blob47", "dual_grid"):
        raise ValueError(
            f"Unsupported autotile mode: {mode!r}; expected 'blob47' or 'dual_grid'"
        )
    tw, th = layout["tile_size"]
    r, g, b, a = terrain_color
    safe_texture_path = _escape_tres_string(texture_res_path)
    safe_terrain_name = _escape_tres_string(terrain_name)

    # Godot 4 terrain_set mode: 0 = Match Corners and Sides (Blob47), 1 = Match Corners (Dual-Grid)
    terrain_mode = 0 if mode == "blob47" else 1
    bit_map = _GODOT_BLOB47_BITS if mode == "blob47" else _GODOT_DUAL_GRID_BITS

    lines: list[str] = [
        '[gd_resource type="TileSet" load_steps=4 format=3]',
        "",
        f'[ext_resource type="Texture2D" path="{safe_texture_path}" id="1_atlas"]',
        "",
        '[sub_resource type="CanvasTexture" id="CanvasTexture_nearest"]',
        'diffuse_texture = ExtResource("1_atlas")',
        "texture_filter = 1",
        "",
        '[sub_resource type="TileSetAtlasSource" id="TileSetAtlasSource_1"]',
        'texture = SubResource("CanvasTexture_nearest")',
        f"texture_region_size = Vector2i({tw}, {th})",
    ]

    for entry in layout["tiles"]:
        col = entry["col"]
        row = entry["row"]
        mask = entry["mask"]
        lines.append(f"{col}:{row}/0 = 0")
        if mode == "dual_grid" and mask == 0:
            continue
        lines.append(f"{col}:{row}/0/terrain_set = 0")
        lines.append(f"{col}:{row}/0/terrain = 0")
        for bit_val, bit_name in bit_map:
            if mask & bit_val:
                lines.append(f"{col}:{row}/0/terrains_peering_bit/{bit_name} = 0")

    lines.extend(
        [
            "",
            "[resource]",
            f"tile_size = Vector2i({tw}, {th})",
            f"terrain_set_0/mode = {terrain_mode}",
            f'terrain_set_0/terrain_0/name = "{safe_terrain_name}"',
            f"terrain_set_0/terrain_0/color = Color({r:.4f}, {g:.4f}, {b:.4f}, {a:.4f})",
            'sources/0 = SubResource("TileSetAtlasSource_1")',
            "",
        ]
    )
    return "\n".join(lines)


def export_tiled_tsx(
    layout: dict,
    *,
    image_source: str = "tileset.png",
    tileset_name: str = "Autotile",
    terrain_name: str = "Terrain",
    terrain_color: str = "#59b859",
) -> str:
    """Export a Tiled .tsx tileset XML with complete Wang Set definitions."""
    mode = layout["mode"]
    tw, th = layout["tile_size"]
    cols = layout["columns"]
    rows = layout["rows"]
    aw, ah = layout["atlas_size"]
    tile_count = cols * rows

    root = ET.Element(
        "tileset",
        {
            "version": "1.10",
            "tiledversion": "1.11.0",
            "name": tileset_name,
            "tilewidth": str(tw),
            "tileheight": str(th),
            "tilecount": str(tile_count),
            "columns": str(cols),
        },
    )
    ET.SubElement(
        root,
        "image",
        {"source": image_source, "width": str(aw), "height": str(ah)},
    )

    wangsets = ET.SubElement(root, "wangsets")
    wang_type = "mixed" if mode == "blob47" else "corner"
    icon_tile = (
        layout["mask_to_slot"][str(255)][1] * cols + layout["mask_to_slot"][str(255)][0]
        if mode == "blob47"
        else 15
    )
    wangset = ET.SubElement(
        wangsets,
        "wangset",
        {"name": f"{tileset_name}Set", "type": wang_type, "tile": str(icon_tile)},
    )
    ET.SubElement(
        wangset,
        "wangcolor",
        {
            "name": terrain_name,
            "color": terrain_color,
            "tile": str(icon_tile),
            "probability": "1",
        },
    )

    # Tiled wangid order: Top, TopRight, Right, BottomRight, Bottom, BottomLeft, Left, TopLeft
    for entry in layout["tiles"]:
        col = entry["col"]
        row = entry["row"]
        mask = entry["mask"]
        tile_id = row * cols + col
        if mode == "blob47":
            bits = [
                1 if (mask & BIT_N) else 0,
                1 if (mask & BIT_NE) else 0,
                1 if (mask & BIT_E) else 0,
                1 if (mask & BIT_SE) else 0,
                1 if (mask & BIT_S) else 0,
                1 if (mask & BIT_SW) else 0,
                1 if (mask & BIT_W) else 0,
                1 if (mask & BIT_NW) else 0,
            ]
        else:
            bits = [
                0,
                1 if (mask & DG_TR) else 0,
                0,
                1 if (mask & DG_BR) else 0,
                0,
                1 if (mask & DG_BL) else 0,
                0,
                1 if (mask & DG_TL) else 0,
            ]
        ET.SubElement(
            wangset,
            "wangtile",
            {"tileid": str(tile_id), "wangid": ",".join(str(b) for b in bits)},
        )

    ET.indent(root, space="  ")
    xml_body = ET.tostring(root, encoding="unicode")
    return f'<?xml version="1.0" encoding="UTF-8"?>\n{xml_body}\n'


# ---------------------------------------------------------------------------
# Built-In Procedural Example Seed Generators (Grass / Stone)
# ---------------------------------------------------------------------------

_THEMES: dict[str, dict[str, tuple[int, int, int, int]]] = {
    "grass": {
        "outline": (26, 44, 30, 255),
        "border": (49, 89, 44, 255),
        "base": (78, 138, 62, 255),
        "light": (118, 179, 77, 255),
        "accent": (156, 209, 102, 255),
    },
    "stone": {
        "outline": (34, 36, 48, 255),
        "border": (74, 79, 96, 255),
        "base": (118, 124, 142, 255),
        "light": (158, 165, 182, 255),
        "accent": (196, 204, 218, 255),
    },
}


def _surface_color(theme: str, x: int, y: int) -> tuple[int, int, int, int]:
    pal = _THEMES[theme]
    if theme == "grass":
        h = (x * 73 + y * 137 + (x ^ y) * 31) & 15
        if h == 0:
            return pal["accent"]
        if h in (1, 2, 5):
            return pal["light"]
        if h == 14:
            return pal["border"]
        return pal["base"]
    # stone brick mortar + highlight pattern
    if y % 8 == 0:
        return pal["border"]
    brick_offset = 4 if (y // 8) % 2 == 1 else 0
    if (x + brick_offset) % 8 == 0:
        return pal["border"]
    if y % 8 == 1 or (x + brick_offset) % 8 == 1:
        return pal["light"]
    if (x * 41 + y * 83) % 19 == 0:
        return pal["accent"]
    return pal["base"]


def _render_mask_tile(
    tile_size: int,
    theme: str,
    inside_fn,
) -> Image.Image:
    pal = _THEMES[theme]
    w = h = tile_size
    mask = [[bool(inside_fn(x, y, w, h)) for x in range(w)] for y in range(h)]
    buf = bytearray(w * h * 4)

    for y in range(h):
        for x in range(w):
            if not mask[y][x]:
                continue
            # Check 4-neighborhood for edge/outline detection (within tile)
            is_outer = False
            is_near_outer = False
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                nx, ny = x + dx, y + dy
                if 0 <= nx < w and 0 <= ny < h and not mask[ny][nx]:
                    is_outer = True
                    break
            if not is_outer:
                for dx, dy in ((2, 0), (-2, 0), (0, 2), (0, -2)):
                    nx, ny = x + dx, y + dy
                    if 0 <= nx < w and 0 <= ny < h and not mask[ny][nx]:
                        is_near_outer = True
                        break
            if is_outer:
                rgba = pal["outline"]
            elif is_near_outer:
                rgba = pal["light"] if y < h // 2 else pal["border"]
            else:
                rgba = _surface_color(theme, x, y)
            idx = (y * w + x) * 4
            buf[idx : idx + 4] = bytes(rgba)
    return Image.frombytes("RGBA", (w, h), bytes(buf))


def make_procedural_dual_grid_seeds(
    theme: str = "grass",
    tile_size: int = 16,
) -> dict[str, Image.Image]:
    """Create the 6 procedural seed tiles for Dual-Grid synthesis."""
    if theme not in _THEMES:
        raise ValueError(f"Unknown theme '{theme}'; expected one of {sorted(_THEMES)}")
    if tile_size < 8 or tile_size % 2 != 0:
        raise ValueError(f"tile_size must be an even integer >= 8, got {tile_size}")

    r = tile_size * 0.55

    def _dist2(x: int, y: int, cx: float, cy: float) -> float:
        dx = (x + 0.5) - cx
        dy = (y + 0.5) - cy
        return dx * dx + dy * dy

    return {
        "empty": Image.new("RGBA", (tile_size, tile_size), (0, 0, 0, 0)),
        "single_corner": _render_mask_tile(
            tile_size, theme, lambda x, y, w, h: _dist2(x, y, 0.0, 0.0) <= r * r
        ),
        "straight_edge": _render_mask_tile(
            tile_size, theme, lambda x, y, w, h: y < h // 2
        ),
        "opposite_corners": _render_mask_tile(
            tile_size,
            theme,
            lambda x, y, w, h: _dist2(x, y, 0.0, 0.0) <= r * r
            or _dist2(x, y, float(w), float(h)) <= r * r,
        ),
        "three_corners": _render_mask_tile(
            tile_size,
            theme,
            lambda x, y, w, h: _dist2(x, y, 0.0, float(h)) > (tile_size * 0.45) ** 2,
        ),
        "full": _render_mask_tile(tile_size, theme, lambda x, y, w, h: True),
    }


def make_procedural_blob47_seeds(
    theme: str = "grass",
    tile_size: int = 16,
) -> dict[str, Image.Image]:
    """Create the 13 procedural seed tiles for Blob47 quadrant synthesis."""
    if theme not in _THEMES:
        raise ValueError(f"Unknown theme '{theme}'; expected one of {sorted(_THEMES)}")
    if tile_size < 8 or tile_size % 2 != 0:
        raise ValueError(f"tile_size must be an even integer >= 8, got {tile_size}")

    pal = _THEMES[theme]
    w = h = tile_size
    rim = max(2, tile_size // 8)
    cut = max(2, tile_size // 4)

    def _make_tile(pixel_fn) -> Image.Image:
        buf = bytearray(w * h * 4)
        for y in range(h):
            for x in range(w):
                rgba = pixel_fn(x, y)
                if rgba is not None:
                    idx = (y * w + x) * 4
                    buf[idx : idx + 4] = bytes(rgba)
        return Image.frombytes("RGBA", (w, h), bytes(buf))

    def _edge_pixel(x: int, y: int, dist_from_edge: int, is_top_or_left: bool):
        if dist_from_edge == 0:
            return pal["outline"]
        if dist_from_edge < rim:
            return pal["light"] if is_top_or_left else pal["border"]
        return _surface_color(theme, x, y)

    def _outer_corner_pixel(x: int, y: int, dx: int, dy: int, is_lit: bool):
        # Rounded 1px corner cutout at the very outer corner
        if dx == 0 and dy == 0:
            return None
        if (dx == 0 and dy <= 1) or (dy == 0 and dx <= 1):
            return pal["outline"]
        d = min(dx, dy)
        if d == 0 or (dx == 1 and dy == 1):
            return pal["outline"]
        if d < rim:
            return pal["light"] if is_lit else pal["border"]
        return _surface_color(theme, x, y)

    def _inner_corner_pixel(x: int, y: int, dx: int, dy: int):
        # Small notch at the corner where diagonal neighbor is empty
        if dx < cut - 1 and dy < cut - 1:
            return None
        if (dx == cut - 1 and dy <= cut - 1) or (dy == cut - 1 and dx <= cut - 1):
            return pal["outline"]
        if (dx == cut and dy <= cut) or (dy == cut and dx <= cut):
            return pal["border"]
        return _surface_color(theme, x, y)

    return {
        "full": _make_tile(lambda x, y: _surface_color(theme, x, y)),
        "edge_top": _make_tile(lambda x, y: _edge_pixel(x, y, y, True)),
        "edge_bottom": _make_tile(lambda x, y: _edge_pixel(x, y, h - 1 - y, False)),
        "edge_left": _make_tile(lambda x, y: _edge_pixel(x, y, x, True)),
        "edge_right": _make_tile(lambda x, y: _edge_pixel(x, y, w - 1 - x, False)),
        "outer_tl": _make_tile(lambda x, y: _outer_corner_pixel(x, y, x, y, True)),
        "outer_tr": _make_tile(lambda x, y: _outer_corner_pixel(x, y, w - 1 - x, y, True)),
        "outer_br": _make_tile(lambda x, y: _outer_corner_pixel(x, y, w - 1 - x, h - 1 - y, False)),
        "outer_bl": _make_tile(lambda x, y: _outer_corner_pixel(x, y, x, h - 1 - y, False)),
        "inner_tl": _make_tile(lambda x, y: _inner_corner_pixel(x, y, x, y)),
        "inner_tr": _make_tile(lambda x, y: _inner_corner_pixel(x, y, w - 1 - x, y)),
        "inner_br": _make_tile(lambda x, y: _inner_corner_pixel(x, y, w - 1 - x, h - 1 - y)),
        "inner_bl": _make_tile(lambda x, y: _inner_corner_pixel(x, y, x, h - 1 - y)),
    }


def generate_example_bundle(
    *,
    mode: str = "blob47",
    theme: str = "grass",
    tile_size: int = 16,
    res_prefix: str = "res://",
) -> dict[str, bytes | str | dict]:
    """Generate a complete self-contained tileset bundle (PNG + layout + .tres + .tsx)."""
    if mode == "dual_grid":
        seeds = make_procedural_dual_grid_seeds(theme=theme, tile_size=tile_size)
        atlas, layout = synthesize_dual_grid(seeds)
    elif mode == "blob47":
        seeds = make_procedural_blob47_seeds(theme=theme, tile_size=tile_size)
        atlas, layout = synthesize_blob47(seeds)
    else:
        raise ValueError(f"Unsupported mode '{mode}'; expected 'dual_grid' or 'blob47'")

    atlas_name = f"{theme}_{mode}_atlas.png"
    normalized_prefix = res_prefix if res_prefix.endswith("/") else f"{res_prefix}/"
    color_hex = "#59b859" if theme == "grass" else "#7d8496"
    color_rgba = (0.35, 0.72, 0.35, 1.0) if theme == "grass" else (0.49, 0.52, 0.59, 1.0)
    tres = export_godot_tileset_tres(
        layout,
        texture_res_path=f"{normalized_prefix}{atlas_name}",
        terrain_name=theme.capitalize(),
        terrain_color=color_rgba,
    )
    tsx = export_tiled_tsx(
        layout,
        image_source=atlas_name,
        tileset_name=f"{theme}_{mode}",
        terrain_name=theme.capitalize(),
        terrain_color=color_hex,
    )
    return {
        atlas_name: encode_png_deterministic(atlas),
        "layout.json": json.dumps(layout, ensure_ascii=False, indent=2) + "\n",
        f"{theme}_{mode}.tres": tres,
        f"{theme}_{mode}.tsx": tsx,
    }


def main(argv: list[str] | None = None) -> int:
    configure_stdio()
    cli = argparse.ArgumentParser(
        description="Deterministic Dual-Grid (5->16) & Blob47 (13->47) autotile synthesizer."
    )
    cli.add_argument("--mode", choices=("dual_grid", "blob47"), default="blob47")
    cli.add_argument("--theme", choices=("grass", "stone"), default="grass")
    cli.add_argument("--tile-size", type=int, default=16)
    cli.add_argument("--out-dir", type=Path, required=True)
    cli.add_argument(
        "--res-prefix",
        default="res://",
        help="Godot resource path prefix for the atlas PNG in the .tres file (e.g. res://assets/tiles/).",
    )
    cli.add_argument("--compact", action="store_true", help="Emit compact single-line JSON output.")
    args = cli.parse_args(argv)

    bundle = generate_example_bundle(
        mode=args.mode,
        theme=args.theme,
        tile_size=args.tile_size,
        res_prefix=args.res_prefix,
    )
    args.out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for name, payload in bundle.items():
        target = args.out_dir / name
        if isinstance(payload, bytes):
            target.write_bytes(payload)
        else:
            target.write_text(str(payload), encoding="utf-8", newline="\n")
        written.append(name)

    payload = {"out_dir": str(args.out_dir), "files": sorted(written)}
    print(json.dumps(payload, ensure_ascii=False, separators=(",", ":") if args.compact else None))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
