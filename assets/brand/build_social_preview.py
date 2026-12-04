"""Build deterministic 1280x640 GitHub Social Preview covers (EN & ZH-CN)."""

from pathlib import Path
import json

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[2]
WIDTH = 1280
HEIGHT = 640

PALETTE_SWATCHES = (
    '17212B',
    '583F3D',
    '98634F',
    'B96D69',
    'B38656',
    'D6B775',
    'F0E1B9',
    '325A60',
    '438B87',
    '74B7A4',
    '7475A3',
    'D1D9E5',
)
SPRITE_NAMES = ('tonic', 'journal', 'lantern', 'map', 'satchel', 'crystal')


def load_font(candidates, size):
    """Pick the first available system TrueType font, or Pillow's default."""
    for path in candidates:
        font_path = Path(path)
        if font_path.is_file():
            return ImageFont.truetype(str(font_path), size=size)
    return ImageFont.load_default(size=size)


def make_fonts(lang):
    """Return bold/regular UI fonts tuned for EN or ZH-CN legibility."""
    if lang == 'zh-CN':
        bold = (
            'C:/Windows/Fonts/msyhbd.ttc',
            'C:/Windows/Fonts/simhei.ttf',
            'C:/Windows/Fonts/segoeuib.ttf',
        )
        reg = (
            'C:/Windows/Fonts/msyh.ttc',
            'C:/Windows/Fonts/simsun.ttc',
            'C:/Windows/Fonts/segoeui.ttf',
        )
    else:
        bold = (
            'C:/Windows/Fonts/segoeuib.ttf',
            'C:/Windows/Fonts/arialbd.ttf',
        )
        reg = (
            'C:/Windows/Fonts/segoeui.ttf',
            'C:/Windows/Fonts/arial.ttf',
        )
    return {
        'pill': load_font(bold, 14),
        'card_title': load_font(bold, 14),
        'bullet': load_font(reg, 18),
        'footer': load_font(reg, 14),
        'caption': load_font(bold, 13),
    }


def draw_pixel_points(draw, points, x0, y0, scale, color):
    """Render integer pixel points shifted to (x0, y0) at exact integer scale."""
    min_x = min(px for px, _ in points)
    min_y = min(py for _, py in points)
    for px, py in points:
        rx = x0 + (px - min_x) * scale
        ry = y0 + (py - min_y) * scale
        draw.rectangle(
            (rx, ry, rx + scale - 1, ry + scale - 1),
            fill=color,
        )


def draw_pixel_arrow(draw, x, y, color):
    """Draw a crisp 24px horizontal pixel arrow centered vertically on y."""
    draw.rectangle((x, y - 2, x + 16, y + 1), fill=color)
    draw.rectangle((x + 14, y - 6, x + 17, y + 5), fill=color)
    draw.rectangle((x + 18, y - 4, x + 20, y + 3), fill=color)
    draw.rectangle((x + 21, y - 2, x + 23, y + 1), fill=color)


def load_lantern_diff():
    """Crop lantern before/after (64,0,96,32) and compute exact 106-px diff mask."""
    before_atlas = Image.open(ROOT / 'demos/travel-kit/assets/before.png').convert(
        'RGBA'
    )
    after_atlas = Image.open(ROOT / 'demos/travel-kit/assets/after.png').convert('RGBA')
    box = (64, 0, 96, 32)
    before = before_atlas.crop(box)
    after = after_atlas.crop(box)
    diff = Image.new('RGBA', (32, 32), (0, 0, 0, 0))
    changed = 0
    for py in range(32):
        for px in range(32):
            bp = before.getpixel((px, py))
            ap = after.getpixel((px, py))
            if bp[3]:
                diff.putpixel((px, py), (71, 90, 96, 255))
            if bp != ap:
                diff.putpixel((px, py), (244, 209, 134, 255))
                changed += 1
    if changed != 106:
        raise ValueError(f'Expected 106 changed lantern pixels, got {changed}')
    return before, after, diff


def draw_pill(draw, x, y, text, font, text_color):
    """Draw a compact status pill with crisp 1px border."""
    bbox = draw.textbbox((0, 0), text, font=font)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]
    pad_x = 14
    height = 30
    draw.rounded_rectangle(
        (x, y, x + tw + pad_x * 2, y + height),
        radius=6,
        fill='#182A3B',
        outline='#2B4355',
        width=1,
    )
    ty = y + (height - th) // 2 - bbox[1]
    draw.text((x + pad_x, ty), text, font=font, fill=text_color)


def render_cover(lang, out_path):
    """Render one 1280x640 Social Preview cover for `en` or `zh-CN`."""
    fonts = make_fonts(lang)
    is_zh = lang == 'zh-CN'

    canvas = Image.new('RGBA', (WIDTH, HEIGHT), '#101D2C')
    draw = ImageDraw.Draw(canvas)

    # Subtle 16px pixel grid dots + inner accent border
    for gx in range(16, WIDTH, 16):
        for gy in range(16, HEIGHT, 16):
            draw.point((gx, gy), fill='#172739')
    draw.rounded_rectangle(
        (18, 18, WIDTH - 19, HEIGHT - 19),
        radius=12,
        outline='#1D3247',
        width=1,
    )

    # Left column: Badge + 3 pills
    badge = Image.open(
        ROOT / 'assets/brand/logo-kit/badge-dark/pixel-anchor-128.png'
    ).convert('RGBA')
    canvas.paste(badge, (64, 60), badge)

    pills = (
        (
            ('MIT 开源 · v1.5', '#62D8E8'),
            ('AI AGENT SKILL · DSH', '#F4DEAB'),
            ('PYTHON 3.10+ · PILLOW', '#9BB1BC'),
        )
        if is_zh
        else (
            ('OPEN SOURCE · MIT', '#62D8E8'),
            ('AI AGENT SKILL · DSH', '#F4DEAB'),
            ('PYTHON 3.10+ · PILLOW', '#9BB1BC'),
        )
    )
    for idx, (label, color) in enumerate(pills):
        draw_pill(draw, 212, 66 + idx * 43, label, fonts['pill'], color)

    # Left column: Hero pixel title from existing identity specs (exact 3x)
    header_file = 'header-zh-CN-dark.json' if is_zh else 'header-en-dark.json'
    header_spec = json.loads(
        (ROOT / 'assets/brand/identity' / header_file).read_text(encoding='utf-8')
    )
    draw_pixel_points(
        draw, header_spec['operations'][6]['points'], 64, 216, 3, '#DAE9EC'
    )
    draw_pixel_points(
        draw, header_spec['operations'][7]['points'], 64, 262, 3, '#DAE9EC'
    )
    draw.rectangle((64, 328, 564, 329), fill='#2B4355')
    draw.rectangle((64, 328, 128, 329), fill='#62D8E8')
    sub_y = 344 if is_zh else 348
    draw_pixel_points(
        draw, header_spec['operations'][8]['points'], 64, sub_y, 3, '#9BB1BC'
    )

    # Left column: 3 crisp value bullets
    bullets = (
        (
            ('#62D8E8', '原生像素网格直出，告别 AI 涂抹发糊'),
            ('#74B7A4', '每张 PNG 同步交付可编辑 JSON 源文件'),
            ('#F4DEAB', '精确局部修改，范围外零像素偏移'),
        )
        if is_zh
        else (
            ('#62D8E8', 'Hard-edged sprites, icons & pixel UI'),
            ('#74B7A4', 'Editable JSON specs alongside every PNG'),
            ('#F4DEAB', 'Atomic scoped edits with 0 outside drift'),
        )
    )
    for idx, (sq_color, text) in enumerate(bullets):
        by = 414 + idx * 48
        draw.rectangle((64, by + 6, 73, by + 15), fill=sq_color)
        draw.text((86, by), text, font=fonts['bullet'], fill='#D5E3E8')

    # Right column — Top Card: 6 sprites + 12-color palette
    draw.rounded_rectangle(
        (620, 56, 1216, 316),
        radius=14,
        fill='#182A3B',
        outline='#2B4355',
        width=1,
    )
    top_title = (
        '原创旅行套组  ·  6 件 32×32 原生像素道具'
        if is_zh
        else "WAYFARER'S KIT  ·  6 × 32px NATIVE SPRITES"
    )
    draw.text((646, 74), top_title, font=fonts['card_title'], fill='#8CB6AC')

    for idx, name in enumerate(SPRITE_NAMES):
        sx = 650 + idx * 92
        sy = 112
        draw.rounded_rectangle(
            (sx, sy, sx + 75, sy + 75),
            radius=6,
            fill='#111B23',
            outline='#2B4355',
            width=1,
        )
        sprite = Image.open(ROOT / 'demos/travel-kit/assets' / f'{name}.png').convert(
            'RGBA'
        )
        enlarged = sprite.resize((64, 64), Image.Resampling.NEAREST)
        canvas.paste(enlarged, (sx + 6, sy + 6), enlarged)

    for idx, hex_color in enumerate(PALETTE_SWATCHES):
        px = 658 + idx * 44
        draw.rectangle(
            (px, 212, px + 35, 227),
            fill='#' + hex_color,
            outline='#2B4355',
        )

    top_footer = (
        '统一 12 色材质色板  ·  192×160 物品栏  ·  可编辑源文件'
        if is_zh
        else 'Unified 12-color palette  ·  192×160 UI  ·  Editable JSON'
    )
    draw.text((658, 250), top_footer, font=fonts['footer'], fill='#9BB1BC')

    # Right column — Bottom Card: Scoped edit 106px diff
    draw.rounded_rectangle(
        (620, 336, 1216, 584),
        radius=14,
        fill='#182A3B',
        outline='#2B4355',
        width=1,
    )
    b_prefix = (
        '精确局改  ·  仅改 106 像素  ·  '
        if is_zh
        else 'SCOPED EDIT  ·  106 PX CHANGED  ·  '
    )
    b_highlight = '范围外 0 改动' if is_zh else '0 OUTSIDE'
    draw.text((646, 354), b_prefix, font=fonts['card_title'], fill='#B8C6C6')
    prefix_w = draw.textlength(b_prefix, font=fonts['card_title'])
    draw.text(
        (646 + prefix_w, 354),
        b_highlight,
        font=fonts['card_title'],
        fill='#F4DEAB',
    )

    before, after, diff = load_lantern_diff()
    frames = (
        (670, '#35454D', before, '修改前' if is_zh else 'BEFORE'),
        (850, '#D6B775', after, '修改后' if is_zh else 'AFTER'),
        (1030, '#62D8E8', diff, '精确差异蒙版' if is_zh else '106 PX DIFF'),
    )
    for fx, border_color, img, caption in frames:
        draw.rounded_rectangle(
            (fx, 392, fx + 135, 527),
            radius=8,
            fill='#111B23',
            outline=border_color,
            width=1,
        )
        enlarged = img.resize((128, 128), Image.Resampling.NEAREST)
        canvas.paste(enlarged, (fx + 4, 396), enlarged)
        cw = draw.textlength(caption, font=fonts['caption'])
        draw.text(
            (fx + (136 - cw) // 2, 540),
            caption,
            font=fonts['caption'],
            fill='#CAD2CD',
        )

    draw_pixel_arrow(draw, 816, 460, '#62D8E8')
    draw_pixel_arrow(draw, 996, 460, '#62D8E8')

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.convert('RGB').save(out_path, format='PNG', optimize=True)


def main():
    outputs = (
        ('en', ROOT / 'docs/images/brand/social-preview.png'),
        ('zh-CN', ROOT / 'docs/images/brand/social-preview-zh-CN.png'),
    )
    for lang, path in outputs:
        render_cover(lang, path)
    print(
        json.dumps(
            {
                'outputs': [str(p) for _, p in outputs],
                'size': [WIDTH, HEIGHT],
            }
        )
    )


if __name__ == '__main__':
    main()
