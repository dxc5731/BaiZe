from functools import lru_cache
from math import cos, pi, sin, tau
from random import Random

import numpy as np
from PIL import Image, ImageDraw


CREAM = '#fff0bc'
INK = '#361e4d'
CHERRY = '#f63361'
PINK = '#ff97b9'
CYAN = '#64efdc'
SUN = '#ffcf53'


def _star(draw, center, size, color):
    left, top = center
    draw.polygon([(left + cos(step * pi / 4) * size * (.26 if step % 2 else .77),
                   top + sin(step * pi / 4) * size * (.26 if step % 2 else 1)) for step in range(8)], color)


@lru_cache(maxsize=1)
def _galaxy():
    rows, cols = np.mgrid[:1410, :840].astype('float32')
    radial = ((cols - 424) / 470) ** 2 + ((rows - 630) / 570) ** 2
    lane = (rows + cols * .65 - 770 + 60 * np.sin(cols / 145)) / 169
    nebula = np.exp(-radial)[:, :, None] * [110, 34, 83] + np.exp(-lane ** 2)[:, :, None] * [26, 36, 83]
    grain = np.random.default_rng(70).normal(0, 4, (*rows.shape, 1))
    sky = Image.fromarray(np.clip([12, 15, 53] + nebula + grain, 0, 255).astype('uint8'))
    draw = ImageDraw.Draw(sky, 'RGBA')
    random = Random(74)
    for step in range(2000):
        left, top = random.randrange(840), random.randrange(1410)
        radius = random.choice((0, 0, 1, 1, 2))
        draw.ellipse((left - radius, top - radius, left + radius, top + radius),
                     (255, 234, 195, random.randrange(35, 205)))
    for offset, color in enumerate(('#ff6982', '#ffae67', '#ffe1a3', '#69ecdc')):
        draw.arc((-248 + offset * 11, -616 + offset * 11, 1190 - offset * 11, 370 - offset * 11),
                 0, 180, color, width=6)
    for row in range(680, 1120, 10):
        for col in range(row % 20, 834, 10):
            radius = 3 * max(0, 1 - abs(row + col * .46 - 1170) / 107)
            if radius > .45:
                draw.ellipse((col - radius, row - radius, col + radius, row + radius), (255, 132, 190, 80))
    return sky


@lru_cache(maxsize=1)
def _sun():
    art = Image.new('RGBA', (900, 900))
    draw = ImageDraw.Draw(art)
    random = Random(548)
    for radius, color in [(444, INK), (436, CREAM), (426, '#f9542a'), (412, '#ff9421'),
                          (386, '#ffce42'), (376, CREAM), (349, '#ffdea2')]:
        draw.circle((450, 450), radius, color)

    def point(angle, radius):
        return (450 + radius * cos(angle), 450 + radius * sin(angle))

    for index in range(440):
        draw.circle(point(random.uniform(0, tau), random.uniform(389, 415)), random.uniform(1, 4),
                    random.choice(('#ffbd3e', '#ee641c', '#ffde5e')))
    for wedge in range(10):
        angle = tau * wedge / 10
        edge = [point(angle + step * .0059 - .295, 337 + 4 * sin(step / 19)) for step in range(101)]
        draw.polygon([point(angle, 17), point(angle - .225, 53), *edge, point(angle + .225, 53)],
                     ['#ff9325', '#ff742e', '#ff883b', '#ff751b'][wedge % 4])
        for channel in range(16):
            phase = angle + (channel - 7.5) * .034
            for group in range(3):
                start = random.uniform(56, 156) + group * 77
                tint = random.choice(('#ffbc3b', '#ffdc6b', '#fb641b', '#ff9a38', '#ffc44c'))
                draw.line((point(phase, start), point(phase + .008, min(330, start + random.uniform(16, 66)))),
                          tint, width=random.randrange(3, 10))
        for dot in range(19):
            draw.circle(point(angle + random.uniform(-.26, .26), random.uniform(86, 324)),
                        random.uniform(2, 4), '#ffdc74')
        if wedge % 3 == 1:
            draw.polygon([point(angle, 94), point(angle + .075, 141), point(angle, 159),
                          point(angle - .075, 141)], CREAM)
        draw.line((point(angle + .314, 0), point(angle + .314, 361)), CREAM, width=12)
    draw.circle((450, 450), 40, CREAM)
    draw.circle((450, 450), 19, '#ffca49')
    return art


@lru_cache(maxsize=6)
def _sweet(kind):
    art = Image.new('RGBA', (300, 300))
    draw = ImageDraw.Draw(art)
    if kind == 'donut':
        draw.circle((150, 155), 124, '#ce632e', INK, width=7)
        draw.circle((150, 144), 117, '#ffbf65')
        rim = [(150 + cos(step / 180 * tau) * (106 + 8 * sin(step * .31)),
                138 + sin(step / 180 * tau) * (106 + 8 * sin(step * .31))) for step in range(180)]
        draw.polygon(rim, PINK, CHERRY, width=5)
        draw.circle((150, 147), 39, '#c94b42', INK, width=7)
        draw.circle((150, 152), 31, (0, 0, 0, 0))
        random = Random(83)
        for index in range(36):
            phase, radius = random.random() * tau, random.uniform(58, 92)
            left, top = 150 + radius * cos(phase), 138 + radius * sin(phase)
            draw.line((left, top, left + random.uniform(-14, 14), top + 11),
                      random.choice((CREAM, CYAN, SUN, INK)), width=7)
    elif kind == 'ice':
        draw.polygon([(79, 117), (151, 284), (224, 117)], '#ffb453', INK, width=7)
        for step in (0, 1, 2, 3):
            draw.line((98 + 13 * step, 155 + 30 * step, 151 + 16 * step, 131 + step * 24), '#c96433', 5)
            draw.line((202 - 13 * step, 155 + 30 * step, 149 - 16 * step, 131 + step * 24), '#c96433', 5)
        draw.circle((150, 101), 81, PINK, INK, width=7)
        for index in range(4):
            draw.circle((82 + index * 45, 134), 28, PINK)
        draw.arc((94, 46, 206, 158), 183, 267, CREAM, 11)
        draw.circle((173, 31), 23, CHERRY, INK, 5)
        draw.arc((172, 0, 222, 55), 184, 262, CYAN, 6)
    elif kind == 'berry':
        draw.polygon([(44, 96), (73, 55), (157, 46), (233, 59), (259, 98), (244, 160),
                      (177, 254), (145, 266), (111, 230), (47, 141)], CHERRY, INK, width=8)
        draw.polygon([(148, 63), (97, 24), (107, 58), (43, 53), (91, 84), (76, 122),
                      (139, 91), (173, 122), (184, 88), (255, 76), (192, 52), (216, 22)], CYAN, INK, 5)
        for row in range(4):
            for col in range(5 - row):
                left, top = 87 + row * 16 + col * 32, 133 + row * 28
                draw.ellipse((left, top, left + 9, top + 15), CREAM)
    else:
        for side in (-1, 1):
            draw.polygon([(150 + side * delta, top) for delta, top in
                          ((48, 150), (136, 91), (126, 127), (144, 154), (122, 176), (135, 207))],
                         CYAN, INK, 7)
        draw.circle((150, 150), 75, CREAM, INK, 7)
        for index in range(5):
            spiral = [(150 + radius * cos(index * tau / 5 + radius / 49),
                       150 + radius * sin(index * tau / 5 + radius / 49)) for radius in range(66)]
            draw.line(spiral, '#ed416e', width=15)
        draw.arc((93, 93, 207, 207), 191, 259, '#ffffff', 7)
    return art


def _paste(canvas, art, center, size, angle):
    side = max(2, round(size))
    art = art.resize((side, side), Image.Resampling.LANCZOS).rotate(angle, Image.Resampling.BICUBIC)
    canvas.paste(art, (round(center[0] - side / 2), round(center[1] - side / 2)), art)


def orbit(progress: float) -> Image.Image:
    progress = max(0, min(1, progress))
    left = round(60 + 45 * sin(progress * pi))
    top = round(100 - 75 * progress)
    frame = _galaxy().crop((left, top, left + 720, top + 1280))
    draw = ImageDraw.Draw(frame, 'RGBA')
    random = Random(30)
    for index in range(52):
        phase = random.uniform(0, tau)
        center = (random.randrange(720) + 16 * cos(progress * 4 + phase), random.randrange(1070) + 34 * progress)
        _star(draw, center, (1.1 + sin(progress * 16 + phase)) * random.uniform(2, 11),
              random.choice((CREAM, CYAN, SUN, PINK)))
    for index in range(6):
        phase = (progress * 1.39 + index * .184) % 1
        head = (958 - 1210 * phase, 20 + index * 109 + 452 * phase)
        color = [PINK, CYAN, SUN][index % 3]
        draw.polygon([head, (head[0] + 172, head[1] - 86), (head[0] + 9, head[1] + 2)], color)
        _star(draw, head, 15, CREAM)
    zoom = 1.02 - .43 * (1 - progress) ** 8 + .25 * progress ** 8
    center = (360 + 17 * sin(progress * tau), 539 + 22 * cos(progress * tau))
    tilt = -.39 + .21 * sin(progress * 4.3)

    def point(angle, size):
        across = cos(angle) * size * zoom
        down = sin(angle) * size * .43 * zoom
        return (center[0] + across * cos(tilt) - down * sin(tilt),
                center[1] + across * sin(tilt) + down * cos(tilt))

    for radius in range(324, 216, -8):
        draw.circle(center, radius * zoom, (255, 129, 45, 9))
    for index in range(70):
        angle = index * tau / 70 + progress * .32
        for distance in range(269, 323, 8):
            radius = (327 - distance) / 25 * zoom
            draw.circle((center[0] + distance * zoom * cos(angle), center[1] + distance * zoom * sin(angle)),
                        radius, (255, 201, 108, 127))
    for front in (False, True):
        if front:
            _paste(frame, _sun(), center, 467 * zoom, -progress * 162)
            _star(draw, (center[0] - zoom * 147, center[1] - zoom * 152), 30 + 13 * sin(progress * 20), CREAM)
        for radius, color, width in ((324, CYAN, 3), (334, CREAM, 6), (344, CHERRY, 4), (365, PINK, 2)):
            points = [point((step / 130 + (0 if front else 1)) * pi, radius) for step in range(131)]
            draw.line(points, color, width=width, joint='curve')
        for index in range(39):
            angle = index * tau / 39 + progress * 3.65
            if (sin(angle) >= 0) == front:
                draw.circle(point(angle, 358), (1.8 + sin(angle)) * zoom, CREAM)
        for index, kind in enumerate(('ice', 'candy', 'berry', 'donut', 'candy')):
            angle = index * tau / 5 + progress * 4.1 - 1.63
            if (sin(angle) >= 0) == front:
                size = (123 + sin(angle) * 55) * zoom
                _paste(frame, _sweet(kind), point(angle, 325 + index % 2 * 45), size,
                       22 * sin(angle * 3) + (progress * 270 if kind in ('donut', 'candy') else 0))
    for index, kind in enumerate(('berry', 'donut', 'ice')):
        phase = (progress - index * .31) / .36
        if 0 <= phase <= 1:
            position = (1000 - phase * 1310, 1030 - 276 * phase - 54 * sin(phase * pi))
            _paste(frame, _sweet(kind), position, 166 + 116 * sin(phase * pi), 14 + phase * 73)
    return frame
