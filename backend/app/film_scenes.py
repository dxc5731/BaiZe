import math
from functools import lru_cache

from PIL import Image, ImageDraw

from .film_city import city
from .film_graphics import motion_art
from .film_orbit import orbit
from .film_type import _font


@lru_cache(maxsize=4)
def _sky(top, bottom):
    gradient = Image.linear_gradient('L').resize((720, 1280))
    return Image.composite(Image.new('RGB', gradient.size, bottom), Image.new('RGB', gradient.size, top), gradient)


def portal(progress):
    frame = _sky('#150d41', '#5a2792').copy()
    draw = ImageDraw.Draw(frame, 'RGBA')
    center = (360 + 77 * math.sin(progress * math.tau), 550 + 110 * progress)
    for step in range(72):
        angle = step * 2.4 + progress * .4
        radius = 900 * ((step / 72 + progress * .85) % 1) ** 2
        points = [(center[0] + math.cos(angle) * distance, center[1] + math.sin(angle) * distance)
                  for distance in (radius, radius * 1.22)]
        draw.line(points, (132, 238, 255, 158), max(1, int(radius / 112)))
    for step in range(13):
        depth = (step / 13 + progress * 1.8) % 1
        radius = 30 + 990 * depth ** 3
        tilt = .51 * math.sin(progress * 5 + depth * 2)
        corners = [(center[0] + math.cos(tilt + corner * math.pi / 2) * radius,
                    center[1] + math.sin(tilt + corner * math.pi / 2) * radius) for corner in range(4)]
        draw.line(corners + corners[:1], ('#fd77be', '#4ee6ef', '#ffd373')[step % 3], max(1, int(depth ** 3 * 18)))
    for index, name in enumerate(['ESC', 'CTRL', 'SHIFT', 'TAB', 'ALT', 'ENTER']):
        phase = (index / 6 + progress * .86) % 1
        size = 55 + int(178 * phase)
        key = Image.new('RGBA', (size, size))
        face = ImageDraw.Draw(key)
        for offset, color in [(12, '#983464'), (5, '#ffc7ec'), (0, '#fff5dc')]:
            face.rounded_rectangle((4, 5 + offset, size - 5, size - 18 + offset), size // 6, color, '#291846', 3)
        face.text((size // 2, size // 2 - 5), name, font=_font('arialbd.ttf', size // 5), anchor='mm', fill='#4c247b')
        key = key.rotate(45 * math.sin(index + progress * 5), Image.Resampling.BICUBIC, expand=True)
        angle = index * 2.4 + progress * 2.5
        frame.paste(key, (int(center[0] + math.cos(angle) * phase * 730 - key.width / 2),
                          int(center[1] + math.sin(angle) * phase * 730 - key.height / 2)), key)
    draw = ImageDraw.Draw(frame)
    scale = .52 + 1.8 * progress ** 3
    cursor = [(center[0] + (across - 43) * scale, center[1] + (down - 70) * scale)
              for across, down in [(0, 0), (0, 148), (39, 109), (69, 177), (96, 163), (64, 97), (117, 97)]]
    draw.polygon(cursor, '#ffec6c', '#251440', width=6)
    return frame


def ticket(progress):
    frame = _sky('#f39172', '#ffdaa5').copy()
    draw = ImageDraw.Draw(frame, 'RGBA')
    for number in range(-20, 20):
        left = number * 84 + int(168 * progress)
        draw.line((left, 0, left - 360, 1280), (255, 250, 207, 80), 24)
    card = Image.new('RGBA', (650, 425))
    pen = ImageDraw.Draw(card)
    pen.rounded_rectangle((10, 12, 639, 414), 34, '#472339')
    pen.rounded_rectangle((5, 4, 633, 402), 34, '#fff9e6', '#39253a', 6)
    pen.rounded_rectangle((22, 20, 615, 382), 22, outline='#d55043', width=3)
    pen.text((50, 45), 'BAIZE   /   EXPRESS', font=_font('arialbd.ttf', 30), fill='#aa332a')
    pen.text((44, 112), '周末通行证', font=_font('STXINGKA.TTF', 82), fill='#38243c')
    pen.text((52, 245), 'ONE WAY     /     001', font=_font('arialbd.ttf', 26), fill='#ad4c3d')
    for index in range(74):
        left = 55 + index * 5
        pen.line((left, 303, left, 353), '#39253a', 1 + (index * 7 % 4))
    for top in range(32, 372, 22):
        pen.line((461, top, 461, top + 11), '#ac423c', 3)
    if progress > .49:
        pen.ellipse((480, 100, 604, 224), outline='#dc373f', width=7)
        pen.ellipse((509, 150, 575, 202), '#dc373f')
        for left, top in [(494, 137), (518, 118), (545, 119), (568, 137)]:
            pen.ellipse((left, top, left + 19, top + 26), '#dc373f')
    card = card.rotate(7 - 14 * progress, Image.Resampling.BICUBIC, expand=True)
    frame.paste(card, ((720 - card.width) // 2, int(620 - card.height / 2 + 750 * max(0, 1 - progress * 4) ** 3)), card)
    bottom = int(640 - 820 * min(1, abs(progress - .49) * 3) ** 2)
    draw = ImageDraw.Draw(frame)
    draw.rounded_rectangle((393, bottom - 970, 644, bottom), 118, '#fff9ea', '#39253a', 7)
    for offset in [171, 247, 323]:
        draw.polygon([(395, bottom - offset), (554, bottom - offset - 26), (398, bottom - offset - 54)], '#ec8441')
    for left in [470, 557]:
        draw.arc((left - 24, bottom - 88, left + 24, bottom + 11), 195, 320, '#43223a', 6)
    if .49 < progress < .72:
        for index in range(16):
            angle = math.tau * index / 16
            draw.line([(520 + math.cos(angle) * radius, 580 + math.sin(angle) * radius)
                       for radius in (138, 152 + (progress - .49) * 520)], '#fffde2', 7)
    return frame


def scene_frame(shot, progress, final=False):
    scene = shot.get('scene')
    if scene == 'portal':
        return portal(progress)
    if scene == 'city':
        return city(progress)
    if scene == 'ticket':
        return ticket(progress)
    if scene == 'orbit':
        return orbit(progress)
    design = shot.get('motionDesign')
    if design and design.get('path') and design.get('colors'):
        colors = design['colors']
        layers = []
        for number, (left, top) in enumerate(design['path']):
            target = design['path'][(number + 1) % len(design['path'])]
            for offset in range(4):
                layers.append(dict(shape='ring' if offset == 0 else 'circle', color=colors[(number + offset) % 3],
                                   a=[left * 720, top * 1280 - 40 * offset, 160 / (offset + 1), 0],
                                   b=[target[0] * 720 + 36 * offset, target[1] * 1280, 380 / (offset + 1) ** 2, 0]))
        return motion_art(progress, dict(bg='#fff8ef', layers=layers))
    spec = shot.get('spec')
    if not isinstance(spec, dict) or not spec.get('layers'):
        return city(progress)
    artwork = motion_art(progress, spec)
    if final and progress > .45:
        blend = min(1, (progress - .45) / .16)
        return Image.blend(artwork, city((progress - .45) / .55), blend * blend * (3 - 2 * blend))
    return artwork
