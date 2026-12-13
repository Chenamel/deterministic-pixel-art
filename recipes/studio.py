"""Zero-build Local Preview Studio and [DPA_PIN] human-in-the-loop server.

Pure Python standard library (zero third-party dependencies, zero npm build).
Serves an embedded single-file HTML/CSS/Canvas studio for deterministic pixel
art outputs, or exports a self-contained offline HTML preview bundle.

Usage:
    python -B recipes/studio.py --dir <out_dir> --port 0
    python -B recipes/studio.py --dir <out_dir> --export-html preview.html
"""

from __future__ import annotations

import argparse
import base64
import hashlib
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path, PurePosixPath
import shlex
import struct
import sys

sys.dont_write_bytecode = True
from typing import Any
from urllib.parse import parse_qs, urlparse
import webbrowser

try:
    from recipes._common import configure_stdio
except (ImportError, SystemExit):
    try:
        from _common import configure_stdio
    except (ImportError, SystemExit):
        def configure_stdio() -> None:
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

PNG_SIGNATURE = b'\x89PNG\r\n\x1a\n'
SKIP_DIRS = frozenset({
    '.git',
    '.hg',
    '.svn',
    '__pycache__',
    'node_modules',
    '.venv',
    'venv',
    '.pytest_cache',
})
MAX_SCAN_FILES = 512
MAX_JSON_BYTES = 2 * 1024 * 1024
MAX_EMBED_IMAGE_BYTES = 8 * 1024 * 1024
PREVIEW_HINTS = ('preview', '-2x', '-3x', '-4x', '-6x', '-8x', '_6x', 'seams', 'contact')


def read_png_dimensions(path: Path) -> tuple[int, int] | None:
    """Read (width, height) from a PNG IHDR chunk without external libraries."""
    try:
        with path.open('rb') as handle:
            header = handle.read(24)
    except OSError:
        return None
    if len(header) < 24 or header[:8] != PNG_SIGNATURE:
        return None
    length, chunk_type = struct.unpack('>I4s', header[8:16])
    if chunk_type != b'IHDR' or length < 8:
        return None
    width, height = struct.unpack('>II', header[16:24])
    if width <= 0 or height <= 0 or width > 16384 or height > 16384:
        return None
    return width, height


def _safe_rel_posix(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def _is_preview_filename(rel_posix: str) -> bool:
    stem = Path(rel_posix).stem.lower()
    return any(hint in stem for hint in PREVIEW_HINTS)


def _read_json_bounded(path: Path) -> dict[str, Any] | None:
    try:
        if path.stat().st_size > MAX_JSON_BYTES:
            return None
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _classify_json(rel_posix: str, data: dict[str, Any]) -> str | None:
    name = Path(rel_posix).name.lower()
    if name == 'animation.json' or name.endswith('-animation.json') or name.endswith('_animation.json'):
        return 'animation'
    if name == 'layout.json' or name.endswith('-layout.json') or name.endswith('_layout.json'):
        return 'layout'
    if data.get('version') == 1 and data.get('kind') in ('grid', 'draw', 'atlas', 'rows'):
        return 'spec'
    if 'frames' in data and ('actions' in data or 'frame_size' in data):
        return 'animation'
    if 'cells' in data and 'size' in data:
        return 'layout'
    return None


def _normalize_rel_posix(base_dir: Path, target: str) -> str:
    """Normalize a relative animation frame path without mangling leading dots."""
    base_posix = base_dir.as_posix()
    joined = f'{base_posix}/{target}' if base_posix not in ('', '.') else target
    norm = os.path.normpath(joined.replace('\\', '/')).replace('\\', '/')
    if norm == '.':
        return ''
    if norm.startswith('./'):
        norm = norm[2:]
    return PurePosixPath(norm).as_posix()


def _resolve_animation_frames(rel_posix: str, data: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract normalized frame entries from an animation manifest."""
    base_dir = Path(rel_posix).parent
    raw_frames = data.get('frames')
    resolved: list[dict[str, Any]] = []
    if isinstance(raw_frames, list):
        for idx, item in enumerate(raw_frames):
            if isinstance(item, dict) and isinstance(item.get('image'), str):
                img_rel = _normalize_rel_posix(base_dir, item['image'])
                resolved.append({
                    'name': str(item.get('name') or f'frame_{idx}'),
                    'image': img_rel,
                    'duration_ms': int(item.get('duration_ms') or data.get('default_duration_ms') or 125),
                })
            elif isinstance(item, str):
                img_rel = _normalize_rel_posix(base_dir, item)
                resolved.append({
                    'name': f'frame_{idx}',
                    'image': img_rel,
                    'duration_ms': int(data.get('default_duration_ms') or 125),
                })
    elif isinstance(raw_frames, dict):
        for key, item in raw_frames.items():
            if isinstance(item, dict) and isinstance(item.get('image'), str):
                img_rel = _normalize_rel_posix(base_dir, item['image'])
                resolved.append({
                    'name': str(key),
                    'image': img_rel,
                    'duration_ms': int(item.get('duration_ms') or data.get('default_duration_ms') or 125),
                })
    return resolved


def scan_directory(root_dir: Path | str) -> dict[str, Any]:
    """Scan a pixel-art output directory for PNGs, JSON v1 specs, Aseprite, animation & layout."""
    root = Path(root_dir).resolve()
    if not root.is_dir():
        raise FileNotFoundError(f'Directory not found: {root}')

    images: list[dict[str, Any]] = []
    specs: list[dict[str, Any]] = []
    aseprite: list[dict[str, Any]] = []
    animations: list[dict[str, Any]] = []
    layouts: list[dict[str, Any]] = []
    rev_hash = hashlib.sha1()
    scanned = 0
    truncated = False

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith('.'))
        current_dir = Path(dirpath)
        for filename in sorted(filenames):
            full = current_dir / filename
            if full.is_symlink() or not full.is_file():
                continue
            try:
                resolved_full = full.resolve()
                resolved_full.relative_to(root)
            except (OSError, ValueError):
                continue

            suffix = full.suffix.lower()
            if suffix not in ('.png', '.json', '.aseprite', '.ase'):
                continue

            if scanned >= MAX_SCAN_FILES:
                truncated = True
                dirnames.clear()
                break

            scanned += 1
            rel = _safe_rel_posix(resolved_full, root)
            try:
                st = resolved_full.stat()
            except OSError:
                continue

            rev_hash.update(f'{rel}|{st.st_size}|{st.st_mtime_ns}\n'.encode('utf-8'))

            if suffix == '.png':
                dims = read_png_dimensions(resolved_full)
                if dims is None:
                    continue
                images.append({
                    'path': rel,
                    'name': filename,
                    'width': dims[0],
                    'height': dims[1],
                    'bytes': st.st_size,
                    'mtime_ns': st.st_mtime_ns,
                    'is_preview': _is_preview_filename(rel),
                })
            elif suffix in ('.aseprite', '.ase'):
                aseprite.append({
                    'path': rel,
                    'name': filename,
                    'bytes': st.st_size,
                    'mtime_ns': st.st_mtime_ns,
                })
            elif suffix == '.json':
                data = _read_json_bounded(resolved_full)
                if data is None:
                    continue
                category = _classify_json(rel, data)
                if category == 'spec':
                    size = data.get('size')
                    if not size and isinstance(data.get('rows'), list) and data['rows']:
                        size = [len(data['rows'][0]), len(data['rows'])]
                    palette = data.get('palette') if isinstance(data.get('palette'), dict) else {}
                    specs.append({
                        'path': rel,
                        'name': filename,
                        'kind': data.get('kind'),
                        'size': size,
                        'palette_count': len(palette),
                        'bytes': st.st_size,
                        'mtime_ns': st.st_mtime_ns,
                    })
                elif category == 'animation':
                    animations.append({
                        'path': rel,
                        'name': filename,
                        'frames': _resolve_animation_frames(rel, data),
                        'actions': data.get('actions') if isinstance(data.get('actions'), dict) else {},
                        'frame_size': data.get('frame_size'),
                        'bytes': st.st_size,
                        'mtime_ns': st.st_mtime_ns,
                    })
                elif category == 'layout':
                    layouts.append({
                        'path': rel,
                        'name': filename,
                        'size': data.get('size'),
                        'cells': data.get('cells') if isinstance(data.get('cells'), (list, dict)) else [],
                        'bytes': st.st_size,
                        'mtime_ns': st.st_mtime_ns,
                    })
        if truncated:
            break

    # Prefer 1x native PNGs first, then previews
    images.sort(key=lambda item: (item['is_preview'], item['path']))

    return {
        'root': root.name,
        'revision': rev_hash.hexdigest()[:16],
        'truncated': truncated,
        'images': images,
        'specs': specs,
        'aseprite': aseprite,
        'animations': animations,
        'layouts': layouts,
    }


def resolve_safe_path(root_dir: Path, rel_path: str) -> Path | None:
    """Resolve a relative POSIX path strictly inside root_dir; reject traversal."""
    if not rel_path or rel_path.startswith('/') or '\\' in rel_path:
        return None
    parts = rel_path.split('/')
    if any(part in ('', '.', '..') for part in parts):
        return None
    root = root_dir.resolve()
    candidate = (root / Path(*parts)).resolve()
    try:
        candidate.relative_to(root)
    except ValueError:
        return None
    if candidate.is_symlink() or not candidate.is_file():
        return None
    return candidate


def build_dpa_pin_instruction(
    asset_path: str,
    *,
    region: tuple[int, int, int, int] | list[int] | None = None,
    pixel: tuple[int, int] | list[int] | None = None,
    color: str | None = None,
    spec_path: str | None = None,
    note: str = '',
) -> str:
    """Build a structured [DPA_PIN] Agent instruction with patch-grid command skeleton."""
    payload: dict[str, Any] = {'asset': asset_path}
    region_tuple: tuple[int, int, int, int] | None = None
    if region is not None and len(region) == 4:
        rx, ry, rw, rh = (int(region[0]), int(region[1]), int(region[2]), int(region[3]))
        if rw > 0 and rh > 0:
            region_tuple = (rx, ry, rw, rh)
            payload['region'] = [rx, ry, rw, rh]
    if pixel is not None and len(pixel) == 2:
        payload['pixel'] = [int(pixel[0]), int(pixel[1])]
    if color:
        norm_color = color.strip().upper()
        if not norm_color.startswith('#'):
            norm_color = '#' + norm_color
        payload['color'] = norm_color
    if note.strip():
        payload['note'] = note.strip()

    pin_line = '[DPA_PIN] ' + json.dumps(payload, ensure_ascii=False, separators=(',', ':'))
    lines = [pin_line]

    if spec_path:
        spec_arg = spec_path
    elif asset_path:
        spec_arg = str(PurePosixPath(asset_path.replace('\\', '/')).with_suffix('.json'))
    else:
        spec_arg = '<spec.json>'

    if spec_arg != '<spec.json>':
        sp = PurePosixPath(spec_arg.replace('\\', '/'))
        out_spec = str(sp.with_name(sp.stem + '-edited.json'))
    else:
        out_spec = '<out.json>'

    out_png = asset_path or '<out.png>'
    if asset_path:
        ap = PurePosixPath(out_png.replace('\\', '/'))
        preview_png = str(ap.with_name(ap.stem + '-6x.png'))
    else:
        preview_png = '<preview-6x.png>'

    q_spec = shlex.quote(spec_arg)
    q_out_spec = shlex.quote(out_spec)
    q_out_png = shlex.quote(out_png)
    q_preview = shlex.quote(preview_png)

    if region_tuple is not None:
        rx, ry, rw, rh = region_tuple
        desc = f'请仅修改 `{asset_path}` 的框选区域 (x={rx}, y={ry}, w={rw}, h={rh})，保持框外像素零改动。'
        if note.strip():
            desc += f' 修改要求：{note.strip()}'
        lines.append(desc)
        lines.append(
            f'python -B scripts/pixel_art.py patch-grid --spec {q_spec} --patch patch.json '
            f'--allow-region {rx} {ry} {rw} {rh} --out {q_out_spec} --render-out {q_out_png} '
            f'--preview {q_preview} --force'
        )
    elif 'pixel' in payload or 'color' in payload:
        parts = []
        if 'pixel' in payload:
            px, py = payload['pixel']
            parts.append(f'像素 ({px}, {py})')
        if 'color' in payload:
            parts.append(f'色值 {payload["color"]}')
        desc = f'请基于 `{asset_path}` 的 {" / ".join(parts)} 进行局部调整，保持无关像素不变。'
        if note.strip():
            desc += f' 修改要求：{note.strip()}'
        lines.append(desc)
        if 'pixel' in payload:
            px, py = payload['pixel']
            lines.append(
                f'python -B scripts/pixel_art.py patch-grid --spec {q_spec} --patch patch.json '
                f'--allow-region {px} {py} 1 1 --out {q_out_spec} --render-out {q_out_png} '
                f'--preview {q_preview} --force'
            )
    else:
        lines.append(f'请针对 `{asset_path}` 执行受限局部修改。')

    return '\n'.join(lines)


STUDIO_HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>DPA Local Preview Studio</title>
<style>
:root{
  --bg:#0f1218;--panel:#161b24;--panel2:#1d2430;--border:#2b3545;
  --text:#e6edf7;--muted:#8b9bb4;--accent:#38bdf8;--accent2:#f59e0b;
  --ok:#22c55e;--danger:#ef4444;
  --mono:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
  --sans:system-ui,-apple-system,"Segoe UI",Roboto,"PingFang SC","Microsoft YaHei",sans-serif;
}
*{box-sizing:border-box}
html,body{margin:0;height:100%;background:var(--bg);color:var(--text);font-family:var(--sans);font-size:13px;overflow:hidden}
.app{display:grid;grid-template-columns:240px 1fr 310px;grid-template-rows:44px 1fr;height:100vh}
.topbar{grid-column:1/-1;display:flex;align-items:center;gap:10px;padding:0 14px;background:var(--panel);border-bottom:1px solid var(--border)}
.brand{font-weight:700;letter-spacing:.3px;display:flex;align-items:center;gap:8px}
.dot{width:8px;height:8px;border-radius:50%;background:var(--ok)}
.dot.offline{background:var(--accent2)}
.pill{font-size:11px;padding:2px 8px;border-radius:999px;background:var(--panel2);border:1px solid var(--border);color:var(--muted)}
.spacer{flex:1}
.btn{background:var(--panel2);color:var(--text);border:1px solid var(--border);border-radius:6px;padding:4px 9px;font-size:12px;cursor:pointer;line-height:1.3}
.btn:hover{border-color:var(--accent);background:#232c3b}
.btn.active{background:rgba(56,189,248,.16);border-color:var(--accent);color:#fff;font-weight:600}
.btn.primary{background:var(--accent);border-color:var(--accent);color:#06121c;font-weight:600}
.btn.primary:hover{filter:brightness(1.08)}
.btn.warn{border-color:var(--accent2);color:var(--accent2)}
.sidebar,.inspector{background:var(--panel);overflow-y:auto;padding:10px;display:flex;flex-direction:column;gap:12px}
.sidebar{border-right:1px solid var(--border)}
.inspector{border-left:1px solid var(--border)}
.sec-title{font-size:11px;text-transform:uppercase;letter-spacing:.7px;color:var(--muted);margin:0 0 6px;display:flex;justify-content:space-between;align-items:center}
.asset-list{display:flex;flex-direction:column;gap:4px}
.asset-item{display:flex;align-items:center;justify-content:space-between;gap:6px;padding:6px 8px;border-radius:6px;border:1px solid transparent;cursor:pointer;background:transparent;color:var(--text);text-align:left;width:100%}
.asset-item:hover{background:var(--panel2)}
.asset-item.active{background:rgba(56,189,248,.14);border-color:var(--accent)}
.asset-name{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-family:var(--mono);font-size:12px}
.asset-meta{font-size:11px;color:var(--muted);flex:none}
.stage-col{display:flex;flex-direction:column;min-width:0;min-height:0;background:#0b0e13}
.toolbar{display:flex;flex-wrap:wrap;align-items:center;gap:6px;padding:8px 12px;background:var(--panel);border-bottom:1px solid var(--border)}
.sep{width:1px;height:18px;background:var(--border);margin:0 2px}
.stage{position:relative;flex:1;overflow:hidden;display:flex;align-items:center;justify-content:center;user-select:none;cursor:crosshair}
.stage.bg-checker{background:repeating-conic-gradient(#1f2633 0% 25%,#141922 0% 50%) 50%/16px 16px}
.stage.bg-dark{background:#12151c}
.stage.bg-light{background:#eef1f6}
.stage.bg-gray{background:#6b7280}
.stage.panning{cursor:grabbing}
canvas#mainCanvas{image-rendering:pixelated;image-rendering:crisp-edges;display:block;box-shadow:0 0 0 1px rgba(255,255,255,.12)}
.mini-wrap{position:absolute;right:12px;bottom:12px;background:rgba(15,18,24,.88);border:1px solid var(--border);border-radius:8px;padding:8px;display:flex;flex-direction:column;align-items:center;gap:4px;pointer-events:none}
.mini-box{padding:4px;border-radius:4px;background:repeating-conic-gradient(#263042 0% 25%,#171d28 0% 50%) 50%/8px 8px}
canvas#miniCanvas{image-rendering:pixelated;image-rendering:crisp-edges;display:block}
.hud{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:8px;padding:6px 12px;background:var(--panel);border-top:1px solid var(--border);font-family:var(--mono);font-size:11px;color:var(--muted)}
.card{background:var(--panel2);border:1px solid var(--border);border-radius:8px;padding:10px;display:flex;flex-direction:column;gap:8px}
.palette-grid{display:flex;flex-wrap:wrap;gap:5px}
.swatch{display:flex;align-items:center;gap:5px;padding:3px 6px;border-radius:5px;border:1px solid var(--border);background:var(--panel);cursor:pointer;font-family:var(--mono);font-size:11px;color:var(--text)}
.swatch.active{border-color:var(--accent);box-shadow:0 0 0 1px var(--accent)}
.swatch-chip{width:14px;height:14px;border-radius:3px;border:1px solid rgba(255,255,255,.25);flex:none}
.recolor-row{display:flex;align-items:center;gap:6px;font-family:var(--mono);font-size:11px}
.recolor-row input[type=color]{width:26px;height:22px;padding:0;border:1px solid var(--border);background:none;cursor:pointer;border-radius:4px}
textarea.pin-box{width:100%;min-height:112px;resize:vertical;background:#0c1016;color:#d6e4ff;border:1px solid var(--border);border-radius:6px;padding:8px;font-family:var(--mono);font-size:11px;line-height:1.45}
input.note-input{width:100%;background:#0c1016;color:var(--text);border:1px solid var(--border);border-radius:6px;padding:5px 8px;font-size:12px}
.row{display:flex;align-items:center;gap:6px;flex-wrap:wrap}
.anim-bar{display:none;align-items:center;gap:8px;padding:6px 12px;background:#131924;border-bottom:1px solid var(--border);flex-wrap:wrap}
.anim-bar.show{display:flex}
.toast{position:fixed;bottom:42px;left:50%;transform:translateX(-50%);background:#0ea5e9;color:#04111a;font-weight:600;padding:6px 14px;border-radius:999px;font-size:12px;opacity:0;pointer-events:none;transition:opacity .18s}
.toast.show{opacity:1}
.muted{color:var(--muted);font-size:11px}
</style>
</head>
<body>
<div class="app">
  <header class="topbar">
    <div class="brand"><span id="statusDot" class="dot"></span>DPA Local Preview Studio</div>
    <span id="rootBadge" class="pill">—</span>
    <span id="statusPill" class="pill">Live · Polling</span>
    <div class="spacer"></div>
    <button class="btn active" data-mode="inspect">1× 检视 / Pin</button>
    <button class="btn" data-mode="animate">动画 / 洋葱皮</button>
    <button class="btn" data-mode="tile">3×3 无缝瓦片</button>
    <button class="btn" data-mode="recolor">调色板试换</button>
  </header>

  <aside class="sidebar">
    <div>
      <div class="sec-title"><span>PNG 图像</span><span id="imgCount">0</span></div>
      <div id="imageList" class="asset-list"></div>
    </div>
    <div>
      <div class="sec-title"><span>JSON v1 / Layout / Anim</span><span id="metaCount">0</span></div>
      <div id="metaList" class="asset-list"></div>
    </div>
    <div>
      <div class="sec-title"><span>Aseprite 工程</span><span id="aseCount">0</span></div>
      <div id="aseList" class="asset-list"></div>
    </div>
  </aside>

  <main class="stage-col">
    <div class="toolbar">
      <span class="muted">缩放:</span>
      <button class="btn" id="zoomOut">−</button>
      <span id="zoomLabel" class="pill">Auto</span>
      <button class="btn" id="zoomIn">+</button>
      <button class="btn" id="zoomFit">适应</button>
      <div class="sep"></div>
      <span class="muted">背景:</span>
      <button class="btn active" data-bg="checker">棋盘</button>
      <button class="btn" data-bg="dark">深</button>
      <button class="btn" data-bg="light">浅</button>
      <button class="btn" data-bg="gray">灰</button>
      <div class="sep"></div>
      <button class="btn active" id="toggleGrid">像素网格</button>
      <button class="btn active" id="toggleMini">1×小窗</button>
      <button class="btn" id="toggleSeam" style="display:none">瓦片缝线</button>
      <div class="spacer"></div>
      <button class="btn active" id="toolPin" title="拖拽框选 [DPA_PIN] 区域，或单击取色">框选 Pin</button>
      <button class="btn" id="toolPan" title="拖拽平移画布 (也可按住空格或中键平移)">平移</button>
    </div>

    <div id="animBar" class="anim-bar">
      <button class="btn primary" id="animPlay">播放</button>
      <button class="btn" id="animPrev">◀ 上帧</button>
      <button class="btn" id="animNext">下帧 ▶</button>
      <span id="animFrameLabel" class="pill">1 / 1</span>
      <label class="muted">FPS: <input id="animFps" type="range" min="1" max="24" value="8" style="vertical-align:middle;width:80px"> <span id="animFpsVal">8</span></label>
      <button class="btn" id="toggleOnion">洋葱皮 (Onion Skin)</button>
      <span id="animSourceInfo" class="muted"></span>
    </div>

    <div id="stage" class="stage bg-checker">
      <canvas id="mainCanvas"></canvas>
      <div id="miniWrap" class="mini-wrap">
        <div class="mini-box"><canvas id="miniCanvas"></canvas></div>
        <span class="muted">1× 原生</span>
      </div>
    </div>

    <div class="hud">
      <span id="hudLeft">就绪 · 拖拽框选区域或点击像素取色</span>
      <span id="hudRight">—</span>
    </div>
  </main>

  <aside class="inspector">
    <div class="card">
      <div class="sec-title"><span>[DPA_PIN] 框选回注 Agent</span><button class="btn" id="clearPin">清除</button></div>
      <div id="pinSummary" class="muted">在画布拖拽框选 (x, y, w, h) 或点击色块生成精确指令</div>
      <input id="pinNote" class="note-input" placeholder="可选修改备注，如：提亮边缘高光、修补锯齿">
      <textarea id="pinOutput" class="pin-box" readonly></textarea>
      <div class="row">
        <button class="btn primary" id="copyPin">一键复制 Agent 指令</button>
      </div>
    </div>

    <div class="card">
      <div class="sec-title"><span>色板 &amp; 压暗高亮</span><button class="btn" id="clearHighlight">清除高亮</button></div>
      <div id="paletteGrid" class="palette-grid"></div>
    </div>

    <div id="recolorCard" class="card" style="display:none">
      <div class="sec-title"><span>实时调色板试换</span><button class="btn warn" id="resetRecolor">重置</button></div>
      <div id="recolorList" style="display:flex;flex-direction:column;gap:5px;max-height:220px;overflow:auto"></div>
      <div class="row">
        <button class="btn primary" id="exportRecolor">导出 recolor 映射 JSON</button>
        <button class="btn" id="copyRecolorCli">复制 --map 参数</button>
      </div>
    </div>
  </aside>
</div>
<div id="toast" class="toast"></div>

<script>
const OFFLINE_BUNDLE = __OFFLINE_BUNDLE_JSON__;
const ZOOMS = [1, 2, 3, 4, 6, 8, 10, 12, 16];

const state = {
  scan: null,
  revision: null,
  activePath: null,
  mode: 'inspect',      // inspect | animate | tile | recolor
  tool: 'pin',          // pin | pan
  bg: 'checker',
  zoom: 'fit',
  panX: 0,
  panY: 0,
  showGrid: true,
  showMini: true,
  showSeam: true,
  highlightHex: null,
  pinRegion: null,      // {x,y,w,h}
  pinPixel: null,       // {x,y,hex}
  drag: null,
  hover: null,
  imgEl: null,
  imgData: null,        // {w,h,pixels,palette,opaqueCount,isolated4}
  recolorMap: {},       // {'#RRGGBB': '#RRGGBB'}
  animFrames: [],       // [{name, path, img}]
  animIndex: 0,
  animPlaying: false,
  animFps: 8,
  animOnion: false,
  animTimer: null,
};

const $ = (id) => document.getElementById(id);
const mainCanvas = $('mainCanvas');
const mainCtx = mainCanvas.getContext('2d');
const miniCanvas = $('miniCanvas');
const miniCtx = miniCanvas.getContext('2d');
const stageEl = $('stage');

function toast(msg) {
  const el = $('toast');
  el.textContent = msg;
  el.classList.add('show');
  clearTimeout(toast._t);
  toast._t = setTimeout(() => el.classList.remove('show'), 1800);
}

function copyText(text) {
  if (navigator.clipboard && navigator.clipboard.writeText) {
    return navigator.clipboard.writeText(text).catch(() => fallbackCopy(text));
  }
  return fallbackCopy(text);
}
function fallbackCopy(text) {
  const ta = document.createElement('textarea');
  ta.value = text;
  ta.style.position = 'fixed';
  ta.style.opacity = '0';
  document.body.appendChild(ta);
  ta.select();
  try { document.execCommand('copy'); } catch {}
  document.body.removeChild(ta);
  return Promise.resolve();
}

function rgbToHex(r, g, b) {
  return '#' + [r, g, b].map(v => v.toString(16).padStart(2, '0')).join('').toUpperCase();
}
function hexToRgb(hex) {
  const h = hex.replace('#', '');
  return [parseInt(h.slice(0,2), 16), parseInt(h.slice(2,4), 16), parseInt(h.slice(4,6), 16)];
}

function effectiveZoom() {
  if (!state.imgData) return 1;
  const mult = state.mode === 'tile' ? 3 : 1;
  const bw = state.imgData.w * mult;
  const bh = state.imgData.h * mult;
  if (state.zoom !== 'fit') return state.zoom;
  const rect = stageEl.getBoundingClientRect();
  const availW = Math.max(64, rect.width - 40);
  const availH = Math.max(64, rect.height - 40);
  const raw = Math.floor(Math.min(availW / bw, availH / bh));
  let best = 1;
  for (const z of ZOOMS) if (z <= raw) best = z;
  return best;
}

function analyzeImage(img) {
  const w = img.naturalWidth, h = img.naturalHeight;
  const c = document.createElement('canvas');
  c.width = w; c.height = h;
  const ctx = c.getContext('2d');
  ctx.drawImage(img, 0, 0);
  const pixels = ctx.getImageData(0, 0, w, h).data;
  const counts = new Map();
  let opaqueCount = 0, isolated4 = 0;
  const isOp = (x, y) => x >= 0 && x < w && y >= 0 && y < h && pixels[(y * w + x) * 4 + 3] > 0;
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      const i = (y * w + x) * 4;
      if (pixels[i + 3] === 0) continue;
      opaqueCount++;
      if (!isOp(x-1,y) && !isOp(x+1,y) && !isOp(x,y-1) && !isOp(x,y+1)) isolated4++;
      const hex = rgbToHex(pixels[i], pixels[i+1], pixels[i+2]);
      const e = counts.get(hex);
      if (e) e.count++; else counts.set(hex, { hex, count: 1 });
    }
  }
  const palette = [...counts.values()].sort((a, b) => b.count - a.count).map(e => ({
    ...e, pct: opaqueCount ? Math.round((e.count / opaqueCount) * 100) : 0
  }));
  return { w, h, pixels, palette, opaqueCount, isolated4 };
}

function imageUrlFor(relPath) {
  if (OFFLINE_BUNDLE && OFFLINE_BUNDLE.images && OFFLINE_BUNDLE.images[relPath]) {
    return OFFLINE_BUNDLE.images[relPath];
  }
  return '/api/image?path=' + encodeURIComponent(relPath) + '&rev=' + encodeURIComponent(state.revision || '0');
}

function loadImage(relPath) {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => resolve(img);
    img.onerror = reject;
    img.src = imageUrlFor(relPath);
  });
}

async function selectImage(relPath, preserveView = false) {
  if (!relPath) return;
  state.activePath = relPath;
  if (!preserveView) {
    state.highlightHex = null;
    state.pinRegion = null;
    state.pinPixel = null;
    state.recolorMap = {};
    state.panX = 0;
    state.panY = 0;
  }
  try {
    const img = await loadImage(relPath);
    state.imgEl = img;
    state.imgData = analyzeImage(img);
    renderAssetLists();
    renderPalette();
    renderRecolorControls();
    updatePinOutput();
    renderStage();
  } catch (err) {
    toast('加载图像失败: ' + relPath);
  }
}

function buildRecoloredCanvas(srcImg, mapObj) {
  const w = srcImg.naturalWidth, h = srcImg.naturalHeight;
  const c = document.createElement('canvas');
  c.width = w; c.height = h;
  const ctx = c.getContext('2d');
  ctx.drawImage(srcImg, 0, 0);
  const keys = Object.keys(mapObj);
  if (!keys.length) return c;
  const id = ctx.getImageData(0, 0, w, h);
  const d = id.data;
  const lut = new Map();
  for (const k of keys) lut.set(k.toUpperCase(), hexToRgb(mapObj[k]));
  for (let i = 0; i < d.length; i += 4) {
    if (d[i + 3] === 0) continue;
    const hex = rgbToHex(d[i], d[i+1], d[i+2]);
    const rep = lut.get(hex);
    if (rep) { d[i] = rep[0]; d[i+1] = rep[1]; d[i+2] = rep[2]; }
  }
  ctx.putImageData(id, 0, 0);
  return c;
}

function tintFrameCanvas(srcImg, rTint, gTint, bTint, alphaScale) {
  const w = srcImg.naturalWidth, h = srcImg.naturalHeight;
  const c = document.createElement('canvas');
  c.width = w; c.height = h;
  const ctx = c.getContext('2d');
  ctx.drawImage(srcImg, 0, 0);
  const id = ctx.getImageData(0, 0, w, h);
  const d = id.data;
  for (let i = 0; i < d.length; i += 4) {
    if (d[i + 3] === 0) continue;
    d[i] = Math.round(d[i] * 0.4 + rTint * 0.6);
    d[i+1] = Math.round(d[i+1] * 0.4 + gTint * 0.6);
    d[i+2] = Math.round(d[i+2] * 0.4 + bTint * 0.6);
    d[i+3] = Math.round(d[i+3] * alphaScale);
  }
  ctx.putImageData(id, 0, 0);
  return c;
}

function renderStage() {
  if (!state.imgEl || !state.imgData) return;
  const z = effectiveZoom();
  $('zoomLabel').textContent = state.zoom === 'fit' ? `Auto (${z}×)` : `${z}×`;

  let sourceImg = state.imgEl;
  if (state.mode === 'animate' && state.animFrames.length > 0) {
    const cur = state.animFrames[state.animIndex % state.animFrames.length];
    if (cur && cur.img) sourceImg = cur.img;
  }

  const w = sourceImg.naturalWidth, h = sourceImg.naturalHeight;
  const mult = state.mode === 'tile' ? 3 : 1;
  const cw = w * mult * z, ch = h * mult * z;
  mainCanvas.width = cw;
  mainCanvas.height = ch;
  mainCanvas.style.transform = `translate(${state.panX}px, ${state.panY}px)`;
  mainCtx.imageSmoothingEnabled = false;
  mainCtx.clearRect(0, 0, cw, ch);

  const drawSrc = Object.keys(state.recolorMap).length ? buildRecoloredCanvas(sourceImg, state.recolorMap) : sourceImg;

  if (state.mode === 'tile') {
    for (let ty = 0; ty < 3; ty++) {
      for (let tx = 0; tx < 3; tx++) {
        mainCtx.drawImage(drawSrc, tx * w * z, ty * h * z, w * z, h * z);
      }
    }
    if (state.showSeam) {
      mainCtx.strokeStyle = 'rgba(56,189,248,0.55)';
      mainCtx.lineWidth = 1;
      mainCtx.setLineDash([4, 3]);
      for (let i = 1; i < 3; i++) {
        mainCtx.beginPath(); mainCtx.moveTo(i * w * z + 0.5, 0); mainCtx.lineTo(i * w * z + 0.5, ch); mainCtx.stroke();
        mainCtx.beginPath(); mainCtx.moveTo(0, i * h * z + 0.5); mainCtx.lineTo(cw, i * h * z + 0.5); mainCtx.stroke();
      }
      mainCtx.setLineDash([]);
    }
  } else {
    // Onion skin in animation mode
    if (state.mode === 'animate' && state.animOnion && state.animFrames.length > 1) {
      const n = state.animFrames.length;
      const prevF = state.animFrames[(state.animIndex - 1 + n) % n];
      const nextF = state.animFrames[(state.animIndex + 1) % n];
      if (prevF && prevF.img) {
        const prevC = tintFrameCanvas(prevF.img, 244, 63, 94, 0.32);
        mainCtx.drawImage(prevC, 0, 0, cw, ch);
      }
      if (nextF && nextF.img) {
        const nextC = tintFrameCanvas(nextF.img, 34, 197, 94, 0.28);
        mainCtx.drawImage(nextC, 0, 0, cw, ch);
      }
    }
    mainCtx.drawImage(drawSrc, 0, 0, cw, ch);
  }

  // Palette dim-highlight overlay (inspect / recolor mode)
  if (state.highlightHex && state.mode !== 'tile' && state.imgData && state.imgData.w === w && state.imgData.h === h) {
    const px = state.imgData.pixels;
    mainCtx.fillStyle = 'rgba(8,10,15,0.72)';
    for (let y = 0; y < h; y++) {
      for (let x = 0; x < w; x++) {
        const i = (y * w + x) * 4;
        if (px[i + 3] === 0) continue;
        if (rgbToHex(px[i], px[i+1], px[i+2]) !== state.highlightHex) {
          mainCtx.fillRect(x * z, y * z, z, z);
        }
      }
    }
  }

  // Pixel grid when zoom >= 4
  if (state.showGrid && z >= 4) {
    mainCtx.strokeStyle = state.bg === 'light' ? 'rgba(0,0,0,0.15)' : 'rgba(255,255,255,0.14)';
    mainCtx.lineWidth = 1;
    mainCtx.beginPath();
    for (let x = 1; x < w * mult; x++) {
      mainCtx.moveTo(x * z + 0.5, 0);
      mainCtx.lineTo(x * z + 0.5, ch);
    }
    for (let y = 1; y < h * mult; y++) {
      mainCtx.moveTo(0, y * z + 0.5);
      mainCtx.lineTo(cw, y * z + 0.5);
    }
    mainCtx.stroke();
  }

  // Pin selection rectangle
  if (state.pinRegion && state.mode !== 'tile') {
    const r = state.pinRegion;
    mainCtx.fillStyle = 'rgba(56,189,248,0.14)';
    mainCtx.fillRect(r.x * z, r.y * z, r.w * z, r.h * z);
    mainCtx.strokeStyle = '#38bdf8';
    mainCtx.lineWidth = 2;
    mainCtx.setLineDash([5, 3]);
    mainCtx.strokeRect(r.x * z + 1, r.y * z + 1, Math.max(1, r.w * z - 2), Math.max(1, r.h * z - 2));
    mainCtx.setLineDash([]);
  }

  // Hover pixel reticle
  if (state.hover && state.mode !== 'tile') {
    mainCtx.strokeStyle = 'rgba(255,255,255,0.9)';
    mainCtx.lineWidth = 1;
    mainCtx.strokeRect(state.hover.x * z + 0.5, state.hover.y * z + 0.5, Math.max(1, z - 1), Math.max(1, z - 1));
  }

  // 1x native mini preview
  $('miniWrap').style.display = state.showMini ? 'flex' : 'none';
  miniCanvas.width = w;
  miniCanvas.height = h;
  const maxMini = 96;
  const scale = Math.min(1, maxMini / Math.max(w, h));
  miniCanvas.style.width = Math.max(1, Math.round(w * scale)) + 'px';
  miniCanvas.style.height = Math.max(1, Math.round(h * scale)) + 'px';
  miniCtx.imageSmoothingEnabled = false;
  miniCtx.clearRect(0, 0, w, h);
  miniCtx.drawImage(drawSrc, 0, 0);

  // HUD right
  const a = state.imgData;
  $('hudRight').textContent = `${a.w}×${a.h} · ${a.palette.length} 色 · 覆盖 ${Math.round((a.opaqueCount / (a.w * a.h)) * 100)}% · 孤立点 ${a.isolated4}`;
}

function stripExtension(p) {
  const s = String(p || '');
  const slash = Math.max(s.lastIndexOf('/'), s.lastIndexOf('\\'));
  const dot = s.lastIndexOf('.');
  return dot > slash + 1 ? s.slice(0, dot) : s;
}

function quoteShellPath(p) {
  const s = String(p || '');
  return '"' + s.replace(/\\/g, '\\\\').replace(/"/g, '\\"') + '"';
}

function buildPinText() {
  if (!state.activePath) return '';
  const payload = { asset: state.activePath };
  if (state.pinRegion) {
    payload.region = [state.pinRegion.x, state.pinRegion.y, state.pinRegion.w, state.pinRegion.h];
  }
  if (state.pinPixel) {
    payload.pixel = [state.pinPixel.x, state.pinPixel.y];
    if (state.pinPixel.hex) payload.color = state.pinPixel.hex;
  } else if (state.highlightHex) {
    payload.color = state.highlightHex;
  }
  const note = $('pinNote').value.trim();
  if (note) payload.note = note;

  const lines = ['[DPA_PIN] ' + JSON.stringify(payload)];
  const basePath = stripExtension(state.activePath);
  const specGuess = basePath + '.json';
  const outSpec = basePath + '-edited.json';
  const previewPng = basePath + '-6x.png';

  if (state.pinRegion) {
    const r = state.pinRegion;
    lines.push(`请仅修改 \`${state.activePath}\` 的框选区域 (x=${r.x}, y=${r.y}, w=${r.w}, h=${r.h})，保持框外像素零改动。` + (note ? ` 修改要求：${note}` : ''));
    lines.push(`python -B scripts/pixel_art.py patch-grid --spec ${quoteShellPath(specGuess)} --patch patch.json --allow-region ${r.x} ${r.y} ${r.w} ${r.h} --out ${quoteShellPath(outSpec)} --render-out ${quoteShellPath(state.activePath)} --preview ${quoteShellPath(previewPng)} --force`);
  } else if (payload.pixel || payload.color) {
    const desc = [payload.pixel ? `像素 (${payload.pixel[0]}, ${payload.pixel[1]})` : '', payload.color ? `色值 ${payload.color}` : ''].filter(Boolean).join(' / ');
    lines.push(`请基于 \`${state.activePath}\` 的 ${desc} 进行局部调整，保持无关像素不变。` + (note ? ` 修改要求：${note}` : ''));
    if (payload.pixel) {
      lines.push(`python -B scripts/pixel_art.py patch-grid --spec ${quoteShellPath(specGuess)} --patch patch.json --allow-region ${payload.pixel[0]} ${payload.pixel[1]} 1 1 --out ${quoteShellPath(outSpec)} --render-out ${quoteShellPath(state.activePath)} --preview ${quoteShellPath(previewPng)} --force`);
    }
  } else {
    lines.push(`请针对 \`${state.activePath}\` 执行受限局部修改。`);
  }
  return lines.join('\n');
}

function updatePinOutput() {
  const txt = buildPinText();
  $('pinOutput').value = txt;
  if (state.pinRegion) {
    const r = state.pinRegion;
    $('pinSummary').textContent = `框选区域: x=${r.x}, y=${r.y}, w=${r.w}, h=${r.h}`;
  } else if (state.pinPixel) {
    $('pinSummary').textContent = `点选像素: (${state.pinPixel.x}, ${state.pinPixel.y}) ${state.pinPixel.hex || '透明'}`;
  } else if (state.highlightHex) {
    $('pinSummary').textContent = `选中色块: ${state.highlightHex}`;
  } else {
    $('pinSummary').textContent = '在画布拖拽框选 (x, y, w, h) 或点击色块生成精确指令';
  }
}

function renderPalette() {
  const grid = $('paletteGrid');
  grid.innerHTML = '';
  if (!state.imgData) return;
  for (const entry of state.imgData.palette.slice(0, 32)) {
    const btn = document.createElement('button');
    btn.className = 'swatch' + (state.highlightHex === entry.hex ? ' active' : '');
    btn.title = `${entry.hex} (${entry.count} px · ${entry.pct}%) 点击压暗高亮并选中 Pin 色值`;
    btn.innerHTML = `<span class="swatch-chip" style="background:${entry.hex}"></span><span>${entry.hex}</span>`;
    btn.onclick = () => {
      state.highlightHex = state.highlightHex === entry.hex ? null : entry.hex;
      state.pinPixel = null;
      renderPalette();
      updatePinOutput();
      renderStage();
    };
    grid.appendChild(btn);
  }
}

function renderRecolorControls() {
  const list = $('recolorList');
  list.innerHTML = '';
  if (!state.imgData) return;
  for (const entry of state.imgData.palette.slice(0, 24)) {
    const row = document.createElement('div');
    row.className = 'recolor-row';
    const curVal = state.recolorMap[entry.hex] || entry.hex;
    row.innerHTML = `<span class="swatch-chip" style="background:${entry.hex}"></span><span>${entry.hex}</span><span>→</span>`;
    const picker = document.createElement('input');
    picker.type = 'color';
    picker.value = curVal;
    const label = document.createElement('span');
    label.textContent = curVal;
    picker.oninput = () => {
      const next = picker.value.toUpperCase();
      if (next === entry.hex) delete state.recolorMap[entry.hex];
      else state.recolorMap[entry.hex] = next;
      label.textContent = next;
      renderStage();
    };
    row.appendChild(picker);
    row.appendChild(label);
    list.appendChild(row);
  }
}

function createAssetItemElement(tagName, nameText, metaText) {
  const el = document.createElement(tagName);
  el.className = 'asset-item';
  const nameSpan = document.createElement('span');
  nameSpan.className = 'asset-name';
  nameSpan.title = String(nameText);
  nameSpan.textContent = String(nameText);
  const metaSpan = document.createElement('span');
  metaSpan.className = 'asset-meta';
  metaSpan.textContent = String(metaText);
  el.appendChild(nameSpan);
  el.appendChild(metaSpan);
  return el;
}

function renderAssetLists() {
  const scan = state.scan;
  if (!scan) return;
  $('rootBadge').textContent = scan.root || 'workspace';
  $('imgCount').textContent = scan.images.length;
  $('metaCount').textContent = scan.specs.length + scan.animations.length + scan.layouts.length;
  $('aseCount').textContent = scan.aseprite.length;

  const imgList = $('imageList');
  imgList.textContent = '';
  for (const item of scan.images) {
    const b = createAssetItemElement('button', item.path, `${item.width}×${item.height}`);
    if (item.path === state.activePath) b.classList.add('active');
    b.onclick = () => selectImage(item.path, false);
    imgList.appendChild(b);
  }

  const metaList = $('metaList');
  metaList.textContent = '';
  const allMeta = [
    ...scan.specs.map(s => ({ label: s.path, tag: s.kind || 'spec' })),
    ...scan.animations.map(a => ({ label: a.path, tag: `anim(${a.frames.length})` })),
    ...scan.layouts.map(l => ({ label: l.path, tag: 'layout' })),
  ];
  for (const m of allMeta) {
    const div = createAssetItemElement('div', m.label, m.tag);
    div.style.cursor = 'default';
    metaList.appendChild(div);
  }

  const aseList = $('aseList');
  aseList.textContent = '';
  for (const a of scan.aseprite) {
    const div = createAssetItemElement('div', a.path, '.ase');
    div.style.cursor = 'default';
    aseList.appendChild(div);
  }
}

async function prepareAnimationFrames() {
  const scan = state.scan;
  if (!scan) return;
  let frameSpecs = [];
  if (scan.animations.length > 0 && scan.animations[0].frames.length > 0) {
    frameSpecs = scan.animations[0].frames;
    $('animSourceInfo').textContent = `来源: ${scan.animations[0].path}`;
  } else {
    const nonPreview = scan.images.filter(i => !i.is_preview);
    const pool = nonPreview.length ? nonPreview : scan.images;
    frameSpecs = pool.map(i => ({ name: i.name, image: i.path, duration_ms: 125 }));
    $('animSourceInfo').textContent = `目录序列 (${frameSpecs.length} 帧)`;
  }
  const loaded = [];
  for (const f of frameSpecs) {
    try {
      const img = await loadImage(f.image);
      loaded.push({ name: f.name, path: f.image, duration_ms: f.duration_ms || 125, img });
    } catch {}
  }
  state.animFrames = loaded;
  state.animIndex = 0;
  updateAnimLabel();
  renderStage();
}

function updateAnimLabel() {
  const total = Math.max(1, state.animFrames.length);
  const idx = Math.min(total, state.animIndex + 1);
  const cur = state.animFrames[state.animIndex];
  $('animFrameLabel').textContent = `${idx} / ${total}` + (cur ? ` · ${cur.name}` : '');
}

function setAnimPlaying(playing) {
  state.animPlaying = playing;
  $('animPlay').textContent = playing ? '暂停' : '播放';
  clearInterval(state.animTimer);
  if (playing && state.animFrames.length > 1) {
    const ms = Math.max(30, Math.round(1000 / state.animFps));
    state.animTimer = setInterval(() => {
      state.animIndex = (state.animIndex + 1) % state.animFrames.length;
      updateAnimLabel();
      renderStage();
    }, ms);
  }
}

function canvasPixelFromEvent(e) {
  if (!state.imgData) return null;
  const rect = mainCanvas.getBoundingClientRect();
  if (rect.width <= 0 || rect.height <= 0) return null;
  const mult = state.mode === 'tile' ? 3 : 1;
  const x = Math.floor(((e.clientX - rect.left) / rect.width) * state.imgData.w * mult) % state.imgData.w;
  const y = Math.floor(((e.clientY - rect.top) / rect.height) * state.imgData.h * mult) % state.imgData.h;
  if (x < 0 || y < 0 || x >= state.imgData.w || y >= state.imgData.h) return null;
  const idx = (y * state.imgData.w + x) * 4;
  const a = state.imgData.pixels[idx + 3];
  const hex = a > 0 ? rgbToHex(state.imgData.pixels[idx], state.imgData.pixels[idx+1], state.imgData.pixels[idx+2]) : null;
  return { x, y, hex, a };
}

stageEl.addEventListener('mousedown', (e) => {
  if (e.button === 1 || state.tool === 'pan' || e.altKey) {
    state.drag = { type: 'pan', sx: e.clientX, sy: e.clientY, ox: state.panX, oy: state.panY };
    stageEl.classList.add('panning');
    return;
  }
  if (e.button !== 0 || state.mode === 'tile') return;
  const pt = canvasPixelFromEvent(e);
  if (!pt) return;
  state.drag = { type: 'pin', x0: pt.x, y0: pt.y, x1: pt.x, y1: pt.y, moved: false };
});

window.addEventListener('mousemove', (e) => {
  if (state.drag) {
    if (state.drag.type === 'pan') {
      state.panX = state.drag.ox + (e.clientX - state.drag.sx);
      state.panY = state.drag.oy + (e.clientY - state.drag.sy);
      renderStage();
      return;
    }
    if (state.drag.type === 'pin') {
      const pt = canvasPixelFromEvent(e);
      if (pt) {
        if (pt.x !== state.drag.x0 || pt.y !== state.drag.y0) state.drag.moved = true;
        state.drag.x1 = pt.x;
        state.drag.y1 = pt.y;
        const x = Math.min(state.drag.x0, state.drag.x1);
        const y = Math.min(state.drag.y0, state.drag.y1);
        const w = Math.abs(state.drag.x1 - state.drag.x0) + 1;
        const h = Math.abs(state.drag.y1 - state.drag.y0) + 1;
        state.pinRegion = { x, y, w, h };
        state.pinPixel = null;
        updatePinOutput();
        renderStage();
      }
      return;
    }
  }
  const pt = canvasPixelFromEvent(e);
  state.hover = pt;
  if (pt) {
    $('hudLeft').textContent = `(${pt.x}, ${pt.y}) ${pt.hex || '透明'} α=${pt.a}`;
  }
  renderStage();
});

window.addEventListener('mouseup', (e) => {
  if (!state.drag) return;
  const d = state.drag;
  state.drag = null;
  stageEl.classList.remove('panning');
  if (d.type === 'pin' && !d.moved) {
    const pt = canvasPixelFromEvent(e);
    if (pt) {
      state.pinRegion = null;
      state.pinPixel = { x: pt.x, y: pt.y, hex: pt.hex };
      if (pt.hex) state.highlightHex = pt.hex;
      renderPalette();
      updatePinOutput();
      renderStage();
    }
  }
});

stageEl.addEventListener('wheel', (e) => {
  e.preventDefault();
  const cur = effectiveZoom();
  const dir = e.deltaY < 0 ? 1 : -1;
  let idx = ZOOMS.findIndex(z => z >= cur);
  if (idx < 0) idx = ZOOMS.length - 1;
  const nextIdx = Math.max(0, Math.min(ZOOMS.length - 1, idx + dir));
  state.zoom = ZOOMS[nextIdx];
  renderStage();
}, { passive: false });

stageEl.addEventListener('dblclick', () => {
  state.zoom = 'fit'; state.panX = 0; state.panY = 0; renderStage();
});

// Controls wiring
document.querySelectorAll('[data-mode]').forEach(btn => {
  btn.onclick = () => {
    document.querySelectorAll('[data-mode]').forEach(b => b.classList.remove('active'));
    btn.classList.add('active');
    state.mode = btn.dataset.mode;
    $('animBar').classList.toggle('show', state.mode === 'animate');
    $('recolorCard').style.display = state.mode === 'recolor' ? 'flex' : 'none';
    $('toggleSeam').style.display = state.mode === 'tile' ? 'inline-block' : 'none';
    if (state.mode !== 'animate') setAnimPlaying(false);
    if (state.mode === 'animate') prepareAnimationFrames();
    else renderStage();
  };
});

document.querySelectorAll('[data-bg]').forEach(btn => {
  btn.onclick = () => {
    document.querySelectorAll('[data-bg]').forEach(b => b.classList.remove('active'));
    btn.classList.add('active');
    state.bg = btn.dataset.bg;
    stageEl.className = 'stage bg-' + state.bg;
    renderStage();
  };
});

$('zoomIn').onclick = () => {
  const cur = effectiveZoom();
  const next = ZOOMS.find(z => z > cur) || ZOOMS[ZOOMS.length - 1];
  state.zoom = next; renderStage();
};
$('zoomOut').onclick = () => {
  const cur = effectiveZoom();
  const prev = [...ZOOMS].reverse().find(z => z < cur) || 1;
  state.zoom = prev; renderStage();
};
$('zoomFit').onclick = () => { state.zoom = 'fit'; state.panX = 0; state.panY = 0; renderStage(); };
$('toggleGrid').onclick = (e) => { state.showGrid = !state.showGrid; e.target.classList.toggle('active', state.showGrid); renderStage(); };
$('toggleMini').onclick = (e) => { state.showMini = !state.showMini; e.target.classList.toggle('active', state.showMini); renderStage(); };
$('toggleSeam').onclick = (e) => { state.showSeam = !state.showSeam; e.target.classList.toggle('active', state.showSeam); renderStage(); };
$('toolPin').onclick = () => { state.tool = 'pin'; $('toolPin').classList.add('active'); $('toolPan').classList.remove('active'); };
$('toolPan').onclick = () => { state.tool = 'pan'; $('toolPan').classList.add('active'); $('toolPin').classList.remove('active'); };
$('clearHighlight').onclick = () => { state.highlightHex = null; renderPalette(); updatePinOutput(); renderStage(); };
$('clearPin').onclick = () => { state.pinRegion = null; state.pinPixel = null; updatePinOutput(); renderStage(); };
$('pinNote').oninput = () => updatePinOutput();
$('copyPin').onclick = () => {
  const txt = $('pinOutput').value;
  if (!txt) return;
  copyText(txt).then(() => toast('已复制 [DPA_PIN] Agent 指令'));
};

$('animPlay').onclick = () => setAnimPlaying(!state.animPlaying);
$('animPrev').onclick = () => {
  if (!state.animFrames.length) return;
  state.animIndex = (state.animIndex - 1 + state.animFrames.length) % state.animFrames.length;
  updateAnimLabel(); renderStage();
};
$('animNext').onclick = () => {
  if (!state.animFrames.length) return;
  state.animIndex = (state.animIndex + 1) % state.animFrames.length;
  updateAnimLabel(); renderStage();
};
$('animFps').oninput = (e) => {
  state.animFps = Number(e.target.value) || 8;
  $('animFpsVal').textContent = state.animFps;
  if (state.animPlaying) setAnimPlaying(true);
};
$('toggleOnion').onclick = (e) => {
  state.animOnion = !state.animOnion;
  e.target.classList.toggle('active', state.animOnion);
  renderStage();
};

$('resetRecolor').onclick = () => { state.recolorMap = {}; renderRecolorControls(); renderStage(); };
$('exportRecolor').onclick = () => {
  const mapClean = {};
  for (const [k, v] of Object.entries(state.recolorMap)) {
    mapClean[k.replace('#', '')] = v.replace('#', '');
  }
  const payload = JSON.stringify(mapClean, null, 2) + '\n';
  const blob = new Blob([payload], { type: 'application/json' });
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = 'recolor-map.json';
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  toast('已导出 recolor-map.json');
};
$('copyRecolorCli').onclick = () => {
  const pairs = Object.entries(state.recolorMap).map(([k, v]) => `--map ${k.replace('#','')} ${v.replace('#','')}`);
  if (!pairs.length) { toast('尚未修改任何色板颜色'); return; }
  copyText(pairs.join(' ')).then(() => toast('已复制 recolor --map 参数'));
};

async function applyScan(scan) {
  const changed = scan.revision !== state.revision;
  state.scan = scan;
  state.revision = scan.revision;
  renderAssetLists();
  if (!state.activePath && scan.images.length > 0) {
    await selectImage(scan.images[0].path, false);
  } else if (changed && state.activePath) {
    const exists = scan.images.some(i => i.path === state.activePath);
    if (exists) await selectImage(state.activePath, true);
    else if (scan.images.length > 0) await selectImage(scan.images[0].path, false);
    if (state.mode === 'animate') await prepareAnimationFrames();
  }
}

async function pollAssets() {
  try {
    const res = await fetch('/api/assets', { cache: 'no-store' });
    if (!res.ok) return;
    const scan = await res.json();
    await applyScan(scan);
  } catch {}
}

if (OFFLINE_BUNDLE) {
  $('statusDot').classList.add('offline');
  $('statusPill').textContent = 'Offline HTML';
  applyScan(OFFLINE_BUNDLE.scan);
} else {
  pollAssets();
  setInterval(pollAssets, 1500);
}
window.addEventListener('resize', renderStage);
</script>
</body>
</html>
"""


def render_studio_html(offline_bundle: dict[str, Any] | None = None) -> str:
    """Render the single-file Studio HTML, optionally embedding an offline asset bundle."""
    payload = 'null' if offline_bundle is None else json.dumps(
        offline_bundle, ensure_ascii=False, separators=(',', ':')
    ).replace('</', '<\\/')
    return STUDIO_HTML_TEMPLATE.replace('__OFFLINE_BUNDLE_JSON__', payload)


def export_offline_html(root_dir: Path | str, out_file: Path | str) -> dict[str, Any]:
    """Export a self-contained single-page offline HTML preview for root_dir."""
    root = Path(root_dir).resolve()
    scan = scan_directory(root)
    embedded_images: dict[str, str] = {}
    for item in scan['images']:
        full = resolve_safe_path(root, item['path'])
        if full is None:
            continue
        raw = full.read_bytes()
        if len(raw) > MAX_EMBED_IMAGE_BYTES:
            continue
        b64 = base64.b64encode(raw).decode('ascii')
        embedded_images[item['path']] = f'data:image/png;base64,{b64}'

    bundle = {
        'scan': scan,
        'images': embedded_images,
    }
    html_text = render_studio_html(bundle)
    destination = Path(out_file)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(html_text, encoding='utf-8')
    return {
        'ok': True,
        'mode': 'export-html',
        'output': str(destination.resolve()),
        'revision': scan['revision'],
        'images': len(embedded_images),
        'specs': len(scan['specs']),
        'animations': len(scan['animations']),
        'layouts': len(scan['layouts']),
        'aseprite': len(scan['aseprite']),
    }


def _make_handler(root_dir: Path) -> type[BaseHTTPRequestHandler]:
    root = root_dir.resolve()
    html_bytes = render_studio_html(None).encode('utf-8')

    class StudioHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            # Keep stdout/stderr clean for machine callers and tests
            return

        def _send_bytes(self, status: int, content_type: str, body: bytes) -> None:
            self.send_response(status)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, status: int, obj: Any) -> None:
            raw = json.dumps(obj, ensure_ascii=False).encode('utf-8')
            self._send_bytes(status, 'application/json; charset=utf-8', raw)

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            route = parsed.path

            if route in ('/', '/index.html'):
                self._send_bytes(HTTPStatus.OK, 'text/html; charset=utf-8', html_bytes)
                return

            if route == '/api/assets':
                try:
                    data = scan_directory(root)
                except FileNotFoundError as exc:
                    self._send_json(HTTPStatus.NOT_FOUND, {'error': str(exc)})
                    return
                self._send_json(HTTPStatus.OK, data)
                return

            if route == '/api/image':
                params = parse_qs(parsed.query)
                rel = (params.get('path') or [''])[0]
                target = resolve_safe_path(root, rel)
                if target is None or target.suffix.lower() != '.png':
                    self._send_json(HTTPStatus.NOT_FOUND, {'error': 'image not found'})
                    return
                try:
                    raw = target.read_bytes()
                except OSError:
                    self._send_json(HTTPStatus.NOT_FOUND, {'error': 'image unreadable'})
                    return
                self._send_bytes(HTTPStatus.OK, 'image/png', raw)
                return

            if route == '/api/file':
                params = parse_qs(parsed.query)
                rel = (params.get('path') or [''])[0]
                target = resolve_safe_path(root, rel)
                if target is None or target.suffix.lower() != '.json':
                    self._send_json(HTTPStatus.NOT_FOUND, {'error': 'file not found'})
                    return
                try:
                    raw = target.read_bytes()
                except OSError:
                    self._send_json(HTTPStatus.NOT_FOUND, {'error': 'file unreadable'})
                    return
                self._send_bytes(HTTPStatus.OK, 'application/json; charset=utf-8', raw)
                return

            self._send_json(HTTPStatus.NOT_FOUND, {'error': 'not found'})

    return StudioHandler


def create_studio_server(
    root_dir: Path | str,
    *,
    host: str = '127.0.0.1',
    port: int = 0,
) -> ThreadingHTTPServer:
    """Create a ThreadingHTTPServer bound to (host, port) for root_dir."""
    root = Path(root_dir).resolve()
    if not root.is_dir():
        raise FileNotFoundError(f'Directory not found: {root}')
    handler = _make_handler(root)
    server = ThreadingHTTPServer((host, port), handler)
    server.daemon_threads = True
    return server


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description='Zero-build Local Preview Studio and [DPA_PIN] server for deterministic pixel art.'
    )
    parser.add_argument('--dir', type=Path, required=True, help='Output directory to scan and preview.')
    parser.add_argument('--host', default='127.0.0.1', help='Bind host (default: 127.0.0.1).')
    parser.add_argument('--port', type=int, default=0, help='Bind port (0 selects a free ephemeral port).')
    parser.add_argument('--open', action='store_true', dest='open_browser', help='Open studio URL in default browser.')
    parser.add_argument(
        '--export-html',
        type=Path,
        default=None,
        help='Export a standalone offline HTML preview file instead of starting the HTTP server.',
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    configure_stdio()
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    if args.export_html is not None:
        report = export_offline_html(args.dir, args.export_html)
        print(json.dumps(report, ensure_ascii=False))
        return 0

    server = create_studio_server(args.dir, host=args.host, port=args.port)
    actual_host, actual_port = server.server_address[:2]
    url = f'http://{actual_host}:{actual_port}/'
    print(json.dumps({'ok': True, 'mode': 'serve', 'url': url, 'dir': str(args.dir.resolve())}, ensure_ascii=False), flush=True)
    if args.open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
