import math
import os
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


INK = '#34385b'
PAPER = '#fffcef'
SUN = '#ffe57d'
STYLES = {
    'pop': ('msyhbd.ttc', 85, 4, SUN, '#ed88a5'),
    'ink': ('STXINGKA.TTF', 99, 3, PAPER, '#44507b'),
    'ticket': ('simhei.ttf', 78, -3, INK, '#eb6953'),
    'poster': ('STHUPO.TTF', 97, 1, '#fff4a3', '#465ba4'),
    'note': ('STXINGKA.TTF', 92, 5, '#213a4f', '#ffb8bb'),
    'comic': ('STHUPO.TTF', 90, -4, PAPER, '#52568d'),
    'editorial': ('STZHONGS.TTF', 75, 0, PAPER, '#252c48'),
}


@lru_cache(maxsize=64)
def _font(name, size):
    folder = Path(os.getenv('WINDIR', 'C:/Windows')) / 'Fonts'
    for candidate in (folder / name, folder / 'msyh.ttc',
                      Path('/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc'),
                      Path('/System/Library/Fonts/PingFang.ttc')):
        if candidate.exists():
            return ImageFont.truetype(str(candidate), size, index=2 if 'Noto' in candidate.name else 0)
    raise RuntimeError('请安装中文字体 Noto Sans CJK 或微软雅黑')


def _clean(value, limit):
    return ' '.join(value[:limit].split()) if isinstance(value, str) else ''


def _ease(value):
    value = max(0, min(1, value))
    return value * value * (3 - 2 * value)


def _spark(draw, center, height, color):
    horizontal, vertical = center
    draw.polygon([(horizontal + offset * height, vertical + rise * height) for offset, rise in
                  [(0, -1), (.17, -.2), (.75, 0), (.17, .2), (0, 1), (-.17, .2), (-.75, 0), (-.17, -.2)]], color)


@lru_cache(maxsize=72)
def _layout(text, face, preferred, width):
    for size in range(preferred, 23, -2):
        font = _font(face, size)
        advances = [0.0]
        for letter in text:
            advances.append(advances[-1] + font.getlength(letter))
        if advances[-1] <= width:
            return font, (text,)
        if advances[-1] > width * 2:
            continue
        breaks = [offset for offset in range(1, len(text))
                  if max(advances[offset], advances[-1] - advances[offset]) <= width
                  and text[offset] not in '。！？」》、，：；…）”～,.!?'
                  and text[offset - 1] not in '（「“《']
        if breaks:
            def penalty(offset):
                balance = abs(advances[-1] - 2 * advances[offset])
                return balance - (size * 3.5 if text[offset - 1] in '，。！？、：； ' else 0)
            split = min(breaks, key=penalty)
            return font, (text[:split], text[split:])
    return font, tuple(text[start:start + 18] for start in range(0, len(text), 18))


def _tape(draw, left, top, color):
    draw.polygon([(left, top + 9), (left + 100, top), (left + 97, top + 9), (left + 102, top + 16),
                  (left + 100, top + 27), (left + 1, top + 36), (left + 5, top + 27), (left, top + 19)], color)
    for index in range(5):
        across = left + 12 + 18 * index
        down = top + 12 - 1.6 * index
        draw.line((across, down, across + 9, down + 17), PAPER, width=3)


def _card(draw, style, width, height, shade):
    if style == 'note':
        torn = [(offset, height + (offset * 13) % 7) for offset in range(width, -1, -9)]
        draw.polygon([(0, 3), (width, 0), *torn], '#fff4cf')
        draw.line((20, 4, 20, height), '#f4a493', 2)
    elif style == 'ticket':
        draw.rounded_rectangle((0, 0, width, height), 12, PAPER)
        draw.rounded_rectangle((6, 6, width - 6, height - 6), 8, outline=shade, width=2)
        for side in (0, width):
            draw.ellipse((side - 11, height // 2 - 11, side + 11, height // 2 + 11), (0, 0, 0, 0))
        for offset in range(21, width - 20, 15):
            draw.line((offset, height - 14, offset + 7, height - 14), shade, 2)
    elif style == 'editorial':
        draw.rectangle((0, 0, width, height), (26, 32, 49, 215))
        for offset in range(13, width - 16, 25):
            for down in (7, height - 12):
                draw.rounded_rectangle((offset, down, offset + 12, down + 5), 1, PAPER)
    elif style == 'comic':
        draw.rounded_rectangle((4, 8, width + 4, height + 8), 39, INK)
        draw.rounded_rectangle((0, 0, width, height), 39, PAPER, outline=INK, width=4)
        tip = width - 78
        draw.polygon([(tip - 18, height - 8), (tip + 30, height + 27), (tip + 18, height - 8)], PAPER)
        draw.line((tip - 9, height, tip + 30, height + 27, tip + 21, height), INK, 4)


@lru_cache(maxsize=48)
def _lettering(headline, text, style, phase, featured, quoted):
    face, size, angle, color, shade = STYLES[style]
    short = len(text) <= 7
    if not short:
        face = {'ink': 'STKAITI.TTF', 'note': 'STKAITI.TTF', 'editorial': 'STZHONGS.TTF'}.get(style, 'msyhbd.ttc')
        size = 55 if len(text) <= 16 else 47
    if featured:
        size += 12
    font, rows = _layout(text, face, size, 548)
    widths = [round(font.getlength(row)) for row in rows]
    row_height = font.size + (18 if short else 13)
    card = style in ('note', 'ticket', 'comic', 'editorial')
    width = max(168, max(widths) + 70)
    height = row_height * len(rows) + 42
    inner = Image.new('RGBA', (width + 112, height + 164))
    draw = ImageDraw.Draw(inner)
    base = 91
    left = 53
    if card:
        panel = Image.new('RGBA', (width + 26, height + 56))
        _card(ImageDraw.Draw(panel), style, width, height, shade)
        inner.alpha_composite(panel, (left, base))
        if style == 'note':
            _tape(draw, left + width - 133, base - 19, shade)
    if headline and not featured and headline not in text and not short and style in ('poster', 'ticket', 'note'):
        tag_font = _font('msyhbd.ttc', 26)
        tag_width = round(tag_font.getlength(headline)) + 32
        draw.polygon([(left + 7, base - 44), (left + tag_width + 16, base - 44),
                      (left + tag_width + 6, base - 4), (left - 3, base - 4)], shade if style != 'note' else SUN)
        draw.text((left + 8 + tag_width / 2, base - 26), headline, font=tag_font, anchor='mm',
                  fill=INK if style == 'note' else PAPER)
    if quoted and not short and style in ('editorial', 'ink', 'comic'):
        draw.text((left + 11, base - 24), '“', font=_font('georgiab.ttf', 82), anchor='lm',
                  fill=SUN, stroke_width=3, stroke_fill=INK)
    progress = phase / 12
    for row_index, (row, row_width) in enumerate(zip(rows, widths)):
        row_phase = _ease((progress - row_index * .22) / .77)
        center = base + 19 + row_height * (row_index + .5)
        start = left + (width - row_width) / 2
        if style == 'note':
            draw.line((left + 28, center + row_height / 2, left + width - 17, center + row_height / 2), '#b2cbd0', 2)
        if style == 'poster':
            edge = start - 13 + (row_width + 24) * row_phase
            draw.polygon([(start - 14, center + 1), (edge, center - 10), (edge - 5, center + font.size * .49),
                          (start - 21, center + font.size * .54)], shade)
        if style == 'ink' and row_index == len(rows) - 1:
            draw.arc((start, center + font.size * .49, start + row_width, center + font.size * .76),
                     190, 190 + round(154 * row_phase), '#ffbb78', 4)
        if short and style in ('comic', 'pop', 'poster'):
            cursor = start
            for number, letter in enumerate(row):
                advance = font.getlength(letter)
                stage = min(1, max(0, (progress - .45 * number / len(row)) / .55))
                if stage:
                    jump = (1 - stage) ** 2 * 30 - math.sin(stage * math.pi) * 13
                    wobble = (-1) ** number * (5 if style != 'poster' else 0)
                    point = cursor + advance / 2, center + jump + wobble
                    if style == 'comic':
                        fill = INK if number % 2 == 0 else '#d44659'
                        draw.text(point, letter, font=font, fill=fill, anchor='mm')
                    else:
                        draw.text((point[0] + 5, point[1] + 7), letter, font=font, fill=shade,
                                  stroke_width=6, stroke_fill=shade, anchor='mm')
                        draw.text(point, letter, font=font, fill=color if number % 2 == 0 else PAPER,
                                  anchor='mm', stroke_width=4, stroke_fill=INK)
                cursor += advance
        else:
            fill = INK if style in ('note', 'ticket', 'comic') else color
            outline = 0 if card else 4
            offset = (1 - row_phase) * (-26 if row_index % 2 == 0 else 26)
            draw.text((left + width / 2 + offset, center), row, font=font, fill=fill, anchor='mm',
                      stroke_width=outline, stroke_fill=INK)
    if style in ('ink', 'pop', 'comic'):
        _spark(draw, (left + width - 1, base + 7), 13 + 12 * progress, SUN)
        _spark(draw, (left + width + 22, base - 16), 9, PAPER)
    if style == 'pop':
        for number in range(3):
            draw.line((left + 6, base + 28 + 11 * number, left - 22, base + 4 + 26 * number), SUN, 5)
    if angle:
        inner = inner.rotate(angle, resample=Image.Resampling.BICUBIC, expand=True)
    return inner


def decorate(frame, shot, fraction, index, count, title, ending):
    shot = shot if isinstance(shot, dict) else {}
    phase = max(0., min(1., fraction))
    opening = index == 0 and phase < .425 and _clean(title, 18)
    closing = index == count - 1 and phase >= .575 and _clean(ending, 18)
    featured = bool(opening or closing)
    headline = _clean(shot.get('headline'), 8)
    text = opening or closing or _clean(shot.get('caption'), 60) or headline
    if not text:
        return
    style = _clean(shot.get('style'), 12)
    if featured:
        style = 'ink' if closing else 'pop'
    elif style not in STYLES:
        style = tuple(STYLES)[index % len(STYLES)]
    position = _clean(shot.get('position'), 10)
    if featured:
        position = 'bottom' if closing else 'top'
    if shot.get('after'):
        phase = max(0, min(1, (phase - .5 if phase >= .5 else phase) * 2))
    if closing:
        phase = max(0., (phase - .76) / .24)
    elif opening:
        phase = min(1., phase / .24)
    progress = min(1., phase / (.21 if featured or shot.get('after') else .16))
    args = (headline, text, style)
    mode = (featured, bool(shot.get('quoted')))
    layer = _lettering(*args, round(progress * 12), *mode)
    final = _lettering(*args, 12, *mode).getbbox()
    if not final:
        return
    left, top, right, bottom = final
    horizontal = {'left': 42 - left, 'right': 678 - right}.get(position, 360 - (left + right) / 2)
    center = {'top': 276, 'bottom': 1014, 'center': 743, 'left': 915, 'right': 323}.get(position, 1014)
    vertical = center - (top + bottom) / 2
    if style in ('comic', 'ticket', 'editorial'):
        horizontal += (1 - progress) ** 3 * (-46 if position != 'right' else 46)
    vertical += 3 * math.sin(phase * math.pi * 2) + 20 * (1 - progress) ** 2
    bounds = layer.getbbox()
    if not bounds:
        return
    horizontal = max(18 - bounds[0], min(702 - bounds[2], horizontal))
    vertical = max(146 - bounds[1], min(1186 - bounds[3], vertical))
    opacity = min(_ease(phase / .055), _ease((1 - phase) / .065))
    mask = layer.getchannel('A')
    if opacity < 1:
        mask = mask.point(lambda value: round(value * opacity))
    frame.paste(layer, (round(horizontal), round(vertical)), mask)
