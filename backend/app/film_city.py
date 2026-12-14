import math
import random
from functools import lru_cache

import numpy as np
from PIL import Image, ImageDraw, ImageFilter


def _gradient(height, width, stops):
    rows = np.arange(height)
    palette = np.array([bytes.fromhex(color) for _, color in stops], dtype='S3').view('u1').reshape(-1, 3)
    values = np.stack([np.interp(rows, [pos for pos, _ in stops], channel) for channel in palette.T], axis=1)
    return np.broadcast_to(values[:, None], (height, width, 3)).astype('f')


def _noise(rng, shape, width, height):
    field = Image.fromarray(rng.standard_normal((height, width), dtype='f'))
    return np.asarray(field.resize(shape, Image.Resampling.BICUBIC))


@lru_cache(maxsize=1)
def _sky():
    rng = np.random.default_rng(902)
    sky = _gradient(850, 800, [(0, '243669'), (173, '5566a2'), (325, 'ac7fa6'), (445, 'fa918a'),
                               (562, 'ffba79'), (663, 'ffe698'), (849, 'ff7764')])
    row, column = np.ogrid[:850, :800]
    distance = np.hypot(column - 491, row - 598)
    for scale, strength in ((260, 0.41), (130, 0.76), (71, 0.97)):
        light = np.exp(-(distance / scale) ** 2)[:, :, None] * strength
        sky += (np.array([255, 247, 159]) - sky) * light
    sky[distance <= 47] = (255, 255, 231)
    for layer in range(2):
        cloud = np.zeros((850, 800), 'f')
        for level in range(7):
            cloud += _noise(rng, (800, 850), (4 + layer) << level, (11 + layer * 8) << level) * .65 ** level
        cloud += np.sin((row + .17 * column) / (56 - 34 * layer)) * .45
        cloud -= np.maximum(0, 210 - row) / 94 + np.maximum(0, row - 460) / 133
        cloud -= np.maximum(0, 195 - distance) / 84
        density = np.clip((cloud - .15 - .36 * layer) * 3.5, 0, 1)
        lit = np.clip((cloud - np.roll(cloud, -11, axis=0)) * .61 + .20, 0, 1)
        shade = _gradient(850, 800, [(0, '303e72'), (277, '755e93'), (477, 'd06485'), (657, 'fc896e')])
        glow = _gradient(850, 800, [(0, 'a872ad'), (326, 'fc9188'), (472, 'ffcb86'), (657, 'fff8ac')])
        pigment = shade + (glow - shade) * lit[:, :, None]
        sky += (pigment - sky) * density[:, :, None] * (.86 - layer * .24)
    sky += np.exp(-(distance / 93) ** 2)[:, :, None] * [24, 17, 5]
    sky += rng.normal(0, 1.15, size=(850, 800, 1))
    frame = Image.fromarray(sky.clip(0, 255).astype('uint8'))
    draw = ImageDraw.Draw(frame, 'RGBA')
    for _ in range(72):
        left, top = rng.integers(0, 800), rng.integers(0, 236)
        draw.point((int(left), int(top)), (255, 242, 212, int(rng.integers(30, 189))))
    for offset in range(92):
        draw.line((84 + offset * 2, 294 - offset, 86 + offset * 2, 293 - offset), (255, 215, 195, offset + 18), 2)
    return frame


@lru_cache(maxsize=3)
def _skyline(depth):
    rng = random.Random(101 + depth)
    layer = Image.new('RGBA', (940, 847))
    draw = ImageDraw.Draw(layer)
    colors = ['#bd6582', '#824f78', '#453d64']
    base = colors[depth]
    if depth == 0:
        for offset, tint in [(0, '#dd8080'), (43, '#bf6b7c')]:
            ridge = [(column, int(579 + offset + 103 * math.sin(.004 * column) + 20 * math.sin(column / 31)
                                  + 6 * math.sin(column / 6) + rng.random() * 4)) for column in range(940)]
            draw.polygon(ridge + [(939, 847), (0, 847)], tint)
    left = -5
    while left < 940:
        width = rng.randint(10 + depth * 5, 32 + depth * 12)
        top = rng.randint(627 + depth * 55, 724 + depth * 41)
        if rng.random() < .12:
            top -= rng.randint(48, 109)
        if 375 < left < 585:
            top = max(top, 667 + 29 * depth)
        right = left + width
        draw.rectangle((left, top, right, 847), base)
        side = max(4, width // 5)
        draw.rectangle((right - side, top, right, 847), ['#ee947e', '#ab6681', '#705176'][depth])
        draw.rectangle((left + 3, top - 5, left + width // 2, top), base)
        if rng.random() < .4:
            draw.line((left + 6, top, left + 6, top - 22), base, 2)
            draw.point((left + 6, top - 22), '#ffb04f')
        for level in range(top + 6, 844, 7 + depth * 2):
            for window in range(left + 3, right - side - 2, 5 + depth * 2):
                if rng.random() < .41:
                    draw.rectangle((window, level, window + 1 + depth, level + depth),
                                   rng.choice(['#ffd898', '#ffae6b', '#fca98a', '#a57b99']))
        left = right + rng.randrange(-3, 3)
    if depth == 1:
        center = 242
        for sign in (-1, 1):
            draw.line((center, 489, center + 9 * sign, 632, center + 39 * sign, 744), base, 4)
        for level in range(537, 740, 11):
            width = int(2 + (level - 534) ** 2 / 1310)
            draw.line((center - width, level, center + width, level), base, 2)
            draw.line((center - width, level, center + width, level + 11), base)
            draw.line((center + width, level, center - width, level + 11), base)
        for level, width in [(511, 5), (565, 13), (637, 22)]:
            draw.rectangle((center - width, level, center + width, level + 7), base)
            draw.line((center - width, level + 1, center + width, level + 1), '#ffdb81', 2)
        draw.ellipse((240, 486, 244, 490), '#fff3bb')
    return layer


@lru_cache(maxsize=1)
def _train():
    rng = random.Random(89)
    train = Image.new('RGBA', (1548, 163))
    draw = ImageDraw.Draw(train)
    dark = '#26243e'
    for start in (0, 510, 1020):
        right = start + 504
        draw.rectangle((start + 10, 115, right - 12, 138), dark)
        for wheel in (start + 37, start + 59, right - 67, right - 45):
            draw.ellipse((wheel - 11, 134, wheel + 11, 155), '#171d32')
            draw.ellipse((wheel - 5, 139, wheel + 5, 149), '#51405a')
        for offset in range(start + 96, right - 77, 53):
            draw.rectangle((offset, 133, offset + 44, 146), '#29243e')
        draw.rectangle((start - 7, 49, start + 10, 124), dark)
        draw.rounded_rectangle((start, 37, right, 132), 9, '#a14e56', outline=dark, width=2)
        draw.rounded_rectangle((start + 2, 35, right - 2, 107), 9, '#ffd697', outline=dark, width=2)
        draw.rectangle((start + 2, 47, right - 2, 99), '#da896a')
        draw.line((start + 8, 37, right - 9, 37), '#fff0b2', 3)
        draw.line((start + 2, 112, right - 2, 112), '#ffb95f', 3)
        draw.rectangle((start + 2, 126, right - 2, 130), '#6a3652')
        for piece in (start + 32, start + 206, start + 372):
            draw.rounded_rectangle((piece, 24, piece + 81, 34), 4, '#55415b', outline=dark)
            for vent in range(piece + 8, piece + 76, 5):
                draw.line((vent, 27, vent, 31), '#ad7170')
        for offset in range(3):
            door = start + 12 + offset * 157
            draw.rectangle((door, 51, door + 47, 128), '#a8585c', outline=dark)
            draw.line((door + 23, 52, door + 23, 128), dark)
            for panel in (door + 4, door + 27):
                draw.rounded_rectangle((panel, 57, panel + 15, 93), 3, '#ffd578', outline=dark, width=2)
                draw.line((panel + 1, 67, panel + 14, 62), '#fff5c9', 2)
            for window in (door + 54, door + 102):
                draw.rounded_rectangle((window, 54, window + 43, 94), 4, dark)
                draw.rounded_rectangle((window + 3, 57, window + 40, 91), 3, rng.choice(['#ffda80', '#ffefa2', '#ffb766']))
                draw.line((window + 4, 61, window + 39, 61), '#fff6c6', 2)
                draw.line((window + 3, 68, window + 40, 68), '#c0835f')
                for _ in range(rng.randint(0, 2)):
                    passenger = window + rng.randrange(9, 33)
                    level = rng.randint(70, 84)
                    draw.ellipse((passenger - 5, level - 6, passenger + 5, level + 5), '#674154')
                    draw.polygon([(passenger - 3, level + 4), (passenger + 3, level + 4),
                                  (passenger + 9, 91), (passenger - 9, 91)], '#674154')
                draw.line((window + 22, 56, window + 22, 91), '#734859', 2)
        draw.rounded_rectangle((right - 24, 55, right - 6, 89), 3, dark)
        draw.line((start + 118, 32, start + 147, 13, start + 108, 1, start + 66, 1), dark, 3)
    draw.polygon([(1495, 38), (1523, 44), (1547, 101), (1544, 132), (1495, 132)], '#73394e', outline=dark)
    draw.polygon([(1501, 52), (1522, 54), (1538, 91), (1501, 91)], '#33304e')
    draw.polygon([(1501, 54), (1522, 55), (1526, 65), (1501, 74)], '#895669')
    draw.line((1496, 103, 1545, 104), '#ffd47c', 4)
    draw.ellipse((1530, 107, 1544, 121), '#fffec0')
    draw.ellipse((2, 107, 10, 114), '#ff5049')
    return train


@lru_cache(maxsize=1)
def _water():
    water = _gradient(449, 720, [(0, '8c5d88'), (123, 'ef856d'), (208, '974a74'), (449, '252e58')])
    rng = np.random.default_rng(405)
    jitter = _noise(rng, (720, 449), 17, 347) * 7 + _noise(rng, (720, 449), 5, 126) * 9
    return water, jitter


def _river(frame, progress):
    paint, waves = _water()
    row, column = np.ogrid[:449, :720]
    flow = np.sin(np.arange(449) * .49 + progress * 13)
    offset = (flow * 4 + np.sin(np.arange(449) * .09 - progress * 9) * 3).astype(int)
    ripple = waves[row, (column + offset[:, None]) % 720]
    reflected = np.asarray(frame)[(830 - row * .79).astype(int), np.clip(column + ripple.astype(int), 0, 719)]
    mix = paint * .48 + reflected * .52 + ripple[:, :, None] * .64
    glow = np.exp(-((column - 491 + progress * 16 + ripple * 3) / (16 + row * .17)) ** 2)
    mix += (glow * np.maximum(0, .3 + ripple * .05))[:, :, None] * [159, 110, 48]
    frame.paste(Image.fromarray(mix.clip(0, 255).astype('uint8')), (0, 831))


def city(progress):
    progress = min(1., max(0., progress))
    drift = round(progress * 16)
    frame = Image.new('RGB', (720, 1280))
    frame.paste(_sky(), (-drift, 0))
    for depth, speed in enumerate((33, 67, 143)):
        skyline = _skyline(depth)
        frame.paste(skyline, (-round(progress * speed), 0), skyline)
    draw = ImageDraw.Draw(frame)
    for number, (start, altitude, span) in enumerate([(26, 427, 16), (76, 389, 12), (118, 413, 9), (2, 376, 11), (184, 365, 8)]):
        horizontal = start + 351 * progress
        vertical = altitude - 86 * progress + 6 * math.sin(number * 2 + progress * 8)
        flap = math.sin(progress * 26 + number * 5) * span * .45
        draw.line((horizontal - span, vertical - flap, horizontal - span * .5, vertical - flap * .7 - 3,
                   horizontal, vertical, horizontal + span * .5, vertical - flap * .7 - 3,
                   horizontal + span, vertical - flap), '#573955', 2)
    bridge = '#252440'
    draw.rectangle((0, 818, 720, 831), bridge)
    draw.line((0, 817, 720, 817), '#ffbe73', 2)
    for beam in range(-round(progress * 274), 770, 39):
        draw.line((beam, 818, beam + 17, 831, beam + 36, 818), '#65506a', 3)
    for support in range(-round(progress * 274), 981, 234):
        draw.line((support, 662, support, 820), '#3a334f', 4)
        draw.line((support, 678, support + 44, 663, support - 8, 663), '#3a334f', 3)
    draw.line((0, 663, 720, 663), '#362d4c', 2)
    front = round(-20 + 2320 * progress)
    train = _train()
    frame.paste(train, (front - train.width, 663), train)
    if -110 < front < 840:
        bloom = Image.new('RGBA', (260, 164))
        light = ImageDraw.Draw(bloom)
        light.polygon([(76, 80), (259, 44), (259, 113)], (255, 187, 79, 92))
        light.ellipse((52, 58, 100, 106), (255, 226, 121, 172))
        bloom = bloom.filter(ImageFilter.GaussianBlur(13))
        frame.paste(bloom, (front - 87, 695), bloom)
    _river(frame, progress)
    for support in range(-round(progress * 274), 981, 234):
        draw.polygon([(support - 36, 826), (support + 36, 826), (support + 16, 841),
                      (support + 12, 894), (support - 12, 894), (support - 16, 841)], bridge)
        draw.line((support + 12, 839, support + 11, 892), '#a57579', 3)
        draw.ellipse((support - 21, 889, support + 25, 900), '#443456')
    foreground = '#191c34'
    for mast in range(96 - 771 - round(progress * 957), 840, 771):
        draw.polygon([(mast - 7, 404), (mast + 6, 404), (mast + 14, 1280), (mast - 14, 1280)], foreground)
        draw.line((mast + 6, 407, mast + 12, 1187), '#6a475e', 2)
        for level, reach in [(444, 72), (507, 54)]:
            draw.line((mast - reach, level, mast + reach, level), foreground, 8)
            draw.line((mast - reach + 14, level, mast, level + 40, mast + reach - 14, level), foreground, 4)
            for mount in (mast - reach + 8, mast + reach - 8):
                draw.line((mount, level - 18, mount, level), foreground, 5)
                for tick in range(3):
                    draw.line((mount - 5, level - 6 * tick - 4, mount + 5, level - 6 * tick - 4), foreground, 2)
                curve = [(mount + step, level - 18 + 49 * (1 - (step / 385.5 - 1) ** 2)) for step in range(0, 772, 3)]
                draw.line(curve, foreground, 2)
        draw.rectangle((mast - 19, 566, mast + 24, 629), '#282840', outline=foreground, width=4)
        draw.line((mast - 12, 575, mast + 17, 575), '#765369', 2)
    for level in (1158, 1214, 1266):
        draw.line((0, level, 720, level), foreground, 12 if level == 1158 else 5)
        draw.line((0, level - 6, 720, level - 6), '#814d65', 2)
    for post in range(-round(progress * 1350) % 122 - 32, 751, 122):
        draw.line((post, 1151, post, 1280), foreground, 14)
    return frame
