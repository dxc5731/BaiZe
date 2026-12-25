from math import cos, exp, pi, sin, tau

from PIL import Image, ImageDraw


INK = '#462d34'
MILK = '#fff8e6'
GOLD = '#ffce57'
PINK = '#ff8ba9'
MINT = '#76dbcd'
SKY = '#78bce6'
ORANGE = '#f89442'
PALETTE = (PINK, GOLD, MINT, MILK, SKY)


def _ease(value):
    value = min(1, max(0, value))
    return value * value * (3 - 2 * value)


def _polar(center, radius, angle):
    return center[0] + radius * cos(angle), center[1] + radius * sin(angle)


class _Pen:
    def __init__(self, texture):
        self.draw = ImageDraw.Draw(texture)
        self.pose(0, 0)

    def pose(self, left, top, width=1, height=1, tilt=0):
        self.origin = left, top
        self.horizontal = width * cos(tilt), width * sin(tilt)
        self.vertical = -height * sin(tilt), height * cos(tilt)

    def point(self, left, top):
        return tuple(round(2 * (base + left * horizontal + top * vertical)) for base, horizontal, vertical in
                     zip(self.origin, self.horizontal, self.vertical))

    def line(self, points, color=INK, width=4):
        self.draw.line([self.point(*point) for point in points], fill=color, width=round(2 * width), joint='curve')

    def poly(self, points, color, edge=INK, width=4):
        self.draw.polygon([self.point(*point) for point in points], fill=color)
        if edge:
            self.line([*points, points[0]], edge, width)

    def oval(self, left, top, wide, tall, color, edge=None, width=4):
        if abs(self.horizontal[1]) < 0.001 and self.horizontal[0] > 0:
            bounds = [self.point(left - wide, top - tall), self.point(left + wide, top + tall)]
            self.draw.ellipse(bounds, fill=color, outline=edge, width=round(width * 2))
        else:
            self.poly([(left + wide * cos(step * tau / 36), top + tall * sin(step * tau / 36))
                       for step in range(36)], color, edge, width)

    def star(self, left, top, radius, color=GOLD):
        self.poly([_polar((left, top), radius * (0.31 if index % 2 else 1), index * pi / 4)
                   for index in range(8)], color, MILK, 2)

    def arc(self, left, top, wide, tall, start, end, color, width):
        self.line([(left + wide * cos(start + (end - start) * step / 24),
                    top + tall * sin(start + (end - start) * step / 24)) for step in range(25)], color, width)


def _cursor(pen, phase):
    approach = 1 - _ease(phase / 0.34)
    click = exp(-((phase - 0.36) * 20) ** 2)
    center = 443, 286
    burst = _ease((phase - 0.33) / 0.57)
    if burst > 0:
        for index in range(14):
            angle = index * tau / 14 + 0.18 * burst
            distance = (130 + index % 4 * 35) * burst ** 0.6
            left, top = _polar(center, distance, angle)
            size = max(1, round((4 + index % 3) * sin(pi * burst) ** 0.45))
            pen.pose(round(left), round(top + 75 * burst ** 3), size, size)
            pen.poly([(-1, -4), (1, -4), (1, -1), (4, -1), (4, 1), (1, 1), (1, 4), (-1, 4),
                      (-1, 1), (-4, 1), (-4, -1), (-1, -1)], PALETTE[index % 5], INK, 2)
            pen.oval(0, 0, 0.8, 0.8, MILK)
    pen.pose(*center)
    pulse = 0.9 + 0.12 * sin(15 * phase) + 0.45 * click
    pen.star(0, 0, 54 * pulse)
    pen.pose(443 + 240 * approach + 112 * _ease((phase - 0.43) / 0.46),
             286 + 141 * approach + 62 * _ease((phase - 0.4) / 0.46), 1 - click * 0.23, 1 - click * 0.23)
    path = [(0, 0), (0, 135), (34, 105), (63, 167), (98, 151), (69, 91), (112, 89)]
    pen.poly([(left + 8, top + 10) for left, top in path], '#5d4679', MILK, 9)
    pen.poly(path, MILK, INK, 8)
    pen.line([(13, 100), (13, 32), (69, 76)], SKY, 5)


def _jelly(pen, phase):
    cycle = phase * 2.45
    lift = abs(sin(cycle * pi))
    squash = exp(-(lift * 4.5) ** 2)
    left = 90 + 260 * phase
    pen.oval(left, 593, 105 - 44 * lift, 12, (52, 19, 54, 80))
    pen.pose(left, 583 - 165 * lift, 1 + 0.22 * squash, 1 - 0.32 * squash, 0.08 * sin(tau * cycle))
    outline = [(-102, -18), (-100, -42), (-74, -134), (-65, -148), (-43, -159), (-12, -162),
               (33, -160), (63, -151), (74, -137), (100, -45), (102, -20), (91, -7), (65, 0),
               (28, 4), (-31, 5), (-79, -2)]
    pen.poly(outline, '#e25588', MILK, 13)
    pen.poly(outline, '#e25588', INK, 4)
    pen.poly([(-95, -36), (-69, -135), (-55, -148), (56, -148), (69, -135), (94, -36),
              (64, -25), (42, -35), (18, -25), (-6, -33), (-42, -22), (-69, -31)], '#ff9dbb', None)
    pen.oval(0, -139, 68, 21, '#ffd1da')
    pen.oval(-20, -144, 29, 5, MILK)
    pen.line([(-58, -119), (-68, -82)], MILK, 11)
    pen.oval(-70, -69, 4, 6, MILK)
    pen.line([(14, -163), (23, -195), (36, -205)], '#447c57', 5)
    pen.oval(12, -165, 21, 20, '#f04c61', INK, 3)
    pen.oval(4, -173, 6, 4, MILK)
    for side in (-1, 1):
        pen.oval(34 * side, -89, 6, 9 - 6 * squash, INK)
        pen.oval(47 * side, -71, 13, 7, '#f36689')
        pen.star(side * (115 + 20 * lift), -130 + side * 42, 16 + 9 * lift, MINT)
    pen.arc(0, -83, 13, 10, 0, pi, INK, 4)


def _orange(pen, phase):
    center = 510 - 54 * phase, 365 - 102 * sin(phase * pi)
    separation = sin(pi * _ease((phase - 0.22) / 0.75))
    for index in range(18):
        angle = tau * index / 18 + phase
        reach = 109 + separation * (55 + index % 4 * 20)
        left, top = _polar(center, reach, angle)
        pen.pose(left, top + 45 * phase, tilt=angle)
        pen.oval(0, 0, 4 + 13 * separation, 5 + index % 3, '#ffaf23', MILK, 2)
    for index in range(8):
        angle = index * pi / 4 + phase * tau * 0.74
        pen.pose(*_polar(center, separation * (31 + 16 * (index % 2)), angle), tilt=angle)
        for radius, fill, edge in [(103, '#fb7726', MILK), (90, '#fff2bf', None), (81, '#ffb021', None)]:
            pen.poly([(8, 0)] + [_polar((0, 0), radius, (step - 6) * pi / 48) for step in range(13)], fill, edge, 4)
        for ray in (-0.24, -0.06, 0.14, 0.26):
            pen.line([_polar((0, 0), 22, ray), _polar((0, 0), 76, ray)], '#ffdb70', 3)
        pen.oval(65, -12, 9, 3, MILK)
        pen.oval(54, 9, 4, 2, MILK)
    pen.pose(center[0] - 62, center[1] - 104 - separation * 55, tilt=0.2 * sin(tau * phase))
    pen.poly([(4, 14), (-17, -23), (-50, -43), (-96, -44), (-84, -16), (-64, 6), (-34, 15)], '#599d67', MILK, 4)
    pen.line([(-80, -36), (-25, 1), (10, 17)], '#daf19d', 3)


def _sugar(pen, phase):
    for index in range(65):
        height = (index * 0.618 + phase * 1.15) % 1
        angle = index * 2.1 + tau * (phase * 1.6 + height)
        radius = 35 + height * 163
        left = 230 + radius * cos(angle) + 55 * sin(height * pi * 1.5 + phase * tau)
        top = 635 - 468 * height + 0.29 * radius * sin(angle)
        size = (0.75 + 0.29 * sin(angle)) * (sin(pi * height) ** 0.35)
        pen.pose(left, top, size, size, angle * 1.6)
        color = PALETTE[index % 5]
        if index % 7 == 0:
            pen.star(0, 0, 22, color)
        elif index % 5 == 0:
            pen.poly([(-22, -12), (0, -3), (22, -12), (22, 12), (0, 3), (-22, 12)], color, MILK, 3)
            pen.oval(0, 0, 12, 12, color, INK, 2)
            pen.line([(-5, 9), (6, -9)], MILK, 4)
        else:
            pen.line([(-11, 0), (11, 0)], MILK, 12 * size + 1)
            pen.line([(-10, 0), (10, 0)], color, 8 * size + 1)
    for orbit in range(3):
        origin = 224 + 43 * sin(phase * 8 + orbit)
        start = -phase * tau * 1.4 + orbit
        pen.pose(origin, 505 - 114 * orbit, tilt=-0.15)
        pen.arc(0, 0, 103 + 32 * orbit, 30, start, start + pi * 0.85, MILK, 4)
        pen.arc(0, 7, 98 + 32 * orbit, 32, start + 0.4, start + 2.1, GOLD, 2)


def _cat(pen, phase):
    appear = _ease(phase / 0.26) * _ease((1 - phase) / 0.22)
    reach = _ease((phase - 0.26) / 0.21) * _ease((0.83 - phase) / 0.19)
    blink = exp(-((phase - 0.55) * 27) ** 2)
    left, top = 888 - 271 * appear, 356 + 11 * sin(tau * phase)
    pen.pose(left, top, tilt=-0.32 + 0.09 * sin(tau * phase))
    pen.oval(45, 131, 111, 146, ORANGE, MILK, 7)
    pen.oval(23, 141, 83, 126, MILK)
    for side in (-1, 1):
        pen.poly([(side * 126, -29), (side * 117, -133), (side * 111, -146),
                  (side * 90, -139), (side * 31, -80)], ORANGE, INK, 6)
        pen.poly([(side * 102, -52), (side * 103, -121), (side * 59, -82)], '#ffb8ac', None)
    pen.oval(0, 0, 134, 105, ORANGE, INK, 5)
    pen.oval(-49, 28, 78, 60, MILK)
    pen.oval(49, 28, 78, 60, MILK)
    pen.oval(0, 47, 100, 53, MILK)
    pen.poly([(-67, 0), (-22, -29), (0, -62), (25, -25), (65, 7)], MILK, None)
    for offset in (-28, 0, 28):
        pen.poly([(offset - 10, -94), (offset + 9, -94), (offset, -68)], '#bd5e33', None)
    for side in (-1, 1):
        eye = side * 53
        pen.oval(eye, 3, 13, 2 + 16 * (1 - blink), INK)
        if blink < 0.7:
            pen.oval(eye - 4, -3, 4, 5 * (1 - blink), MILK)
        pen.oval(side * 83, 31, 16, 8, '#ffb5a0')
        pen.arc(side * 13, 29, 13, 11, 0, pi, INK, 4)
        for row in range(3):
            pen.line([(side * 96, 21 + row * 10), (side * 154, 11 + row * 17)], INK, 3)
    pen.poly([(-10, 16), (10, 16), (0, 26)], '#df7781', INK, 3)
    paw = left - 66 - 125 * reach, top + 202 - 56 * reach + 25 * sin(phase * tau * 2)
    pen.pose(*paw, tilt=-0.45)
    shoulder = (78 + 129 * reach, 5 + 48 * reach)
    pen.line([shoulder, (3, 0)], INK, 86)
    pen.line([shoulder, (3, 0)], MILK, 78)
    pen.oval(0, 0, 58, 52, MILK, INK, 4)
    for offset in (-1, 0, 1):
        pen.oval(offset * 27, -30 + abs(offset) * 9, 9, 12, PINK)
    pen.oval(0, 13, 22, 16, PINK)
    pen.star(-85 - 16 * reach, -67, 14 + 15 * reach)


def _arrow(pen, phase):
    def route(progress):
        return 64 + 560 * progress - 103 * sin(2 * tau * progress), 487 - 291 * progress + 94 * cos(2 * tau * progress)

    progress = _ease(phase)
    for index in range(56):
        start = index / 56
        if start > progress:
            break
        end = min(start + 0.011, progress)
        pen.line([route(start), route(end)], INK, 8)
        pen.line([route(start), route(end)], MILK, 5)
    pen.pose(87, 573, tilt=-0.07)
    pen.line([(0, -138), (0, 48)], INK, 16)
    pen.line([(0, -138), (0, 48)], MILK, 8)
    for offset, color, direction in [(-122, GOLD, 1), (-75, MINT, -1)]:
        pen.poly([(-54, offset), (61, offset), (83, offset + 18), (61, offset + 36), (-54, offset + 36)], color, INK)
        pen.line([(-22, offset + 18), (40, offset + 18)], INK, 4)
        tip = 40 if direction > 0 else -22
        pen.line([(tip - direction * 14, offset + 9), (tip, offset + 18), (tip - direction * 14, offset + 27)], INK, 4)
    pen.pose(*route(progress), tilt=-0.41 + 0.21 * sin(tau * phase * 2))
    pen.poly([(-76, -40), (88, -10), (-53, 12)], MILK, INK)
    pen.poly([(-53, 12), (88, -10), (-32, 56)], SKY, INK)
    pen.poly([(-32, 56), (-14, 17), (88, -10)], '#468baf', INK)
    pen.poly([(-14, 17), (88, -10), (18, 65)], GOLD, INK)
    pen.star(5, -59, 18)


def _train(pen, phase):
    for index in range(13):
        left = index * 64 - 76 * phase
        roof = 483 - (index * 41 % 121)
        pen.pose(left, roof)
        pen.poly([(0, 169), (0, 0), (9, 0), (9, -12), (43, -12), (43, 0), (58, 0), (58, 169)],
                 (38, 65, 85, 182), None)
        if index % 3 == 0:
            pen.line([(22, -12), (22, -42)], MILK, 2)
            pen.star(22, -46, 6)
        for row in range(4):
            for column in range(3):
                if (index + 2 * column + row) % 4:
                    pen.line([(12 + 16 * column, 10 + 21 * row), (12 + 16 * column, 21 + 21 * row)], GOLD, 5)
    pen.pose(0, 0)
    pen.line([(0, 535), (720, 535)], INK, 12)
    pen.line([(0, 531), (720, 531)], MILK, 4)
    front = -30 + phase * 1260
    for index in range(3):
        pen.pose(front - index * 190, 500 - 2 * sin(phase * 39 + index))
        for wheel in (-142, -42):
            pen.oval(wheel, 12, 17, 17, INK, MILK, 3)
            pen.oval(wheel, 12, 6, 6, GOLD)
            pen.line([(wheel, 12), _polar((wheel, 12), 14, phase * 64)], MILK, 3)
        tip = [(4, -30), (4, 0)] if index else [(-3, -50), (23, -24), (28, -12), (19, -2)]
        pen.poly([(-179, 4), (-179, -71), (-165, -83), (-29, -83), (-10, -71), *tip], MILK, INK, 5)
        pen.line([(-175, -14), (6, -14)], '#e56c56', 12)
        for column in range(4):
            window = -164 + column * 37
            pen.poly([(window, -64), (window + 28, -64), (window + 28, -31), (window, -31)], '#34556c', INK, 2)
            pen.line([(window + 5, -39), (window + 15, -58)], SKY, 4)
        if not index:
            pen.oval(11, -16, 9, 7, GOLD, INK, 2)
            pen.star(37, -17, 19 + 4 * sin(phase * 24))


_EFFECTS = {'cursor': _cursor, 'jelly': _jelly, 'orange': _orange, 'sugar': _sugar,
            'cat': _cat, 'arrow': _arrow, 'train': _train}


def animate(frame, effect, fraction):
    painter = _EFFECTS.get(effect)
    if not painter or not 0.1 < fraction < 0.9:
        return
    phase = (fraction - 0.1) / 0.8
    opacity = min(_ease(phase * 7), _ease((1 - phase) * 7))
    texture = Image.new('RGBA', (1440, 1440))
    painter(_Pen(texture), phase)
    bounds = texture.getbbox()
    if not bounds:
        return
    layer = texture.crop(bounds)
    layer = layer.resize(((layer.width + 1) // 2, (layer.height + 1) // 2), Image.Resampling.LANCZOS)
    mask = layer.getchannel('A')
    if opacity < 1:
        mask = mask.point(lambda value: round(value * opacity))
    frame.paste(layer, (bounds[0] // 2, 170 + bounds[1] // 2), mask)
