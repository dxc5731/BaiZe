"""Offline transparent Vlog stickers. Run with Manim Community 0.19.2 and Pillow."""

import math
from pathlib import Path

import numpy as np
from manim import Camera, Polygon, VMobject, VGroup
from PIL import Image


INK = '#39405C'
WHITE = '#FFF8DF'
GOLD = '#FFCE61'
CORAL = '#F47B75'


def point(horizontal, vertical):
    return np.array((horizontal, vertical, 0.0))


def patch(vertices, fill, color=INK, width=6):
    return Polygon(*(point(*pair) for pair in vertices), fill_opacity=1, fill_color=fill,
                   stroke_width=width, stroke_color=color)


def stroke(vertices, color, width):
    return VMobject(stroke_width=width, stroke_color=color).set_points_smoothly([point(*pair) for pair in vertices])


def spark(horizontal, vertical, radius):
    angles = np.arange(8) * math.pi / 4
    vertices = [(horizontal + radius * (.25 if index % 2 else .8) * math.cos(angle),
                 vertical + radius * (.25 if index % 2 else 1) * math.sin(angle))
                for index, angle in enumerate(angles)]
    return patch(vertices, GOLD, WHITE, 4)


def flight():
    route = stroke([(-7.4, -1.9), (-5.2, -.1), (-3.4, -.4), (-1.4, -1.1), (-.6, -.1),
                    (-1.7, .7), (-2.4, -.5), (-.9, -1.6), (1.2, -1.25), (3.4, .25), (5.6, 1.9)], WHITE, 6)
    tip = (1.81, .88)
    plane = VGroup(
        patch([(-1.68, .57), tip, (-.66, -.27)], WHITE),
        patch([(-.66, -.27), tip, (-.52, -1.1)], '#80C9DB'),
        patch([(-.52, -1.1), (-.02, -.4), (.39, -.49)], '#578BAF'),
        patch([(-.25, -.33), tip, (.72, -1.28)], '#D4F4F1'),
        stroke([(-1.08, .42), (-.41, .48), (.46, .61)], '#FCB16A', 4),
        stroke([(.2, -.34), (.57, -.65), (.68, -.76)], WHITE, 5),
    )
    return route, plane


def plane_frame(progress, route, plane):
    travel = .03 + .97 * (1 - (1 - progress) ** 1.4)
    center = route.point_from_proportion(travel)
    tangent = center - route.point_from_proportion(travel - .009)
    direction = math.atan2(tangent[1], tangent[0])
    painted = VGroup()
    for start in np.arange(.0, travel - .035, .033):
        section = route.copy().pointwise_become_partial(route, start, min(start + .017, travel - .032))
        painted.add(section.copy().set_stroke(INK, 10), section)
    painted.add(plane.copy().scale(.77 + .19 * progress).rotate(direction - .46).move_to(center))
    for index, location in enumerate([(-5.2, 1.2), (-3.3, -2), (2.8, 2.1), (5.5, -.8)]):
        glow = math.sin(math.pi * max(0, min(1, (progress - index * .19) * 2.6)))
        if glow > .06:
            painted.add(spark(*location, glow * .47))
    return painted


def ribbon_frame(progress):
    ease = 1 - math.exp(-8 * progress) * math.cos(12 * progress)
    center = point(.15, .65)
    ribbon = VGroup()
    for sign in (-1, 1):
        tail = VGroup(
            patch([(0, .75), (1.22, .2), (2.82, -1.23), (4.6, -1.64), (3.69, -2.06), (4.08, -2.77),
                   (2.07, -2.08), (.56, -.57)], CORAL),
            stroke([(.91, -.31), (2.48, -1.72), (3.76, -2.18)], '#FFBE93', 5))
        side = VGroup(
            patch([(.05, .72), (1.68, 1.92), (3.44, 2.52), (4.19, 2.39), (4.46, 1.84), (4.22, .18),
                   (3.8, -.31), (2.84, -.39), (1.3, .02)], '#FF9A88'),
            patch([(.53, .63), (2.74, .39), (3.9, .65), (4.21, .23), (3.76, -.31), (2.8, -.38)], '#CF526B'),
            stroke([(1.18, 1.17), (2.34, 1.77), (3.32, 2.06)], WHITE, 7),
            stroke([(.48, .73), (1.5, .94), (2.45, .98)], '#C95665', 4))
        if sign < 0:
            side.stretch(-1, 0, about_point=point(0, 0))
            tail.stretch(-1, 0, about_point=point(0, 0))
        tail.rotate(sign * (.18 * math.sin(progress * 10) - (1 - ease) * .72), about_point=center)
        side.rotate(sign * (.055 * math.sin(progress * 9) + (1 - ease) * .63), about_point=center)
        ribbon.add(tail, side)
    ribbon.add(patch([(-.6, .98), (-.32, 1.23), (.42, 1.22), (.69, .88), (.48, .04), (-.32, -.08), (-.68, .22)], GOLD),
               stroke([(-.38, .82), (-.20, .95), (.18, .98)], WHITE, 7))
    ribbon.scale(.33 + .67 * ease).rotate(.10 * math.sin(6.28 * progress) - .06)
    for index, location in enumerate([(-5.7, .68), (-4.9, 2.53), (5.65, 1.54), (4.79, -1.13)]):
        ribbon.add(spark(*location, .32 + .16 * math.sin(index * 5 + progress * 13)))
    return ribbon


def render():
    output = Path(__file__).with_suffix('')
    output.mkdir(exist_ok=True)
    camera = Camera(pixel_width=640, pixel_height=360, frame_width=16, frame_height=9, background_opacity=0)
    route, plane = flight()
    for name in ('plane', 'ribbon'):
        frames = []
        for index in range(36):
            progress = index / 35
            graphic = plane_frame(progress, route, plane) if name == 'plane' else ribbon_frame(progress)
            camera.reset()
            camera.capture_mobjects([graphic])
            image = camera.get_image().resize((320, 180), Image.Resampling.LANCZOS)
            alpha = min(1., (index + 1) / 4, (36 - index) / 5)
            image.putalpha(image.getchannel('A').point(lambda value: round(value * alpha)))
            frames.append(image)
        durations = [round((index + 1) * 1000 / 24) - round(index * 1000 / 24) for index in range(36)]
        frames[0].save(output / f'{name}.webp', save_all=True, append_images=frames[1:],
                       duration=durations, loop=0, quality=92, method=5)


if __name__ == '__main__':
    render()
