import math
import re

from PIL import Image, ImageDraw, ImageFont

from .film_type import _font


_SIZE = (720, 1280)
_SHAPES = ('circle', 'star', 'rect', 'ring', 'line', 'text', 'polygon')
_LIMITS = ((-1440, 2160), (-2560, 3840), (0, 2560), (-3600, 3600))


def _number(value, fallback, low, high):
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return fallback
    if isinstance(value, float) and not math.isfinite(value):
        return fallback
    return min(high, max(low, value))


def _color(value, default):
    return value if isinstance(value, str) and re.fullmatch(r'#[0-9a-fA-F]{6}', value) else default


def _pose(values, defaults):
    if not isinstance(values, (tuple, list)):
        return defaults
    return tuple(_number(values[index], default, *_LIMITS[index]) if index < len(values) else default
                 for index, default in enumerate(defaults))


def _points(values):
    if not isinstance(values, (tuple, list)):
        return []
    return [(_number(pair[0], 0.5, 0, 1) - 0.5, _number(pair[1], 0.5, 0, 1) - 0.5)
            for pair in values[:64] if isinstance(pair, (tuple, list)) and len(pair) == 2]


def _label(canvas, text, color, center, size, angle):
    if not isinstance(text, str):
        return
    text = ' '.join(text[:64].split()).encode('utf-8', 'ignore').decode()[:28]
    if not text:
        return
    height = max(2, min(360, round(size), 1440 // len(text)))
    try:
        font = _font('msyhbd.ttc', height)
    except (OSError, RuntimeError):
        font = ImageFont.load_default()
        text = text.encode('latin-1', 'replace').decode('latin-1')
    left, top, right, bottom = font.getbbox(text)
    label = Image.new('L', (right - left + 8, bottom - top + 8))
    ImageDraw.Draw(label).text((4 - left, 4 - top), text, fill=255, font=font)
    if label.width > 1320:
        label.thumbnail((1320, 720), Image.Resampling.LANCZOS)
    if angle % 360:
        label = label.rotate(-angle, Image.Resampling.BICUBIC, expand=True)
    canvas.paste(color, (round(center[0] - label.width / 2), round(center[1] - label.height / 2)), label)


def motion_art(progress, spec):
    """Render ordered layers. Sizes are diameters or font pixels, angles clockwise degrees."""
    spec = spec if isinstance(spec, dict) else {}
    canvas = Image.new('RGB', (1440, 2560), _color(spec.get('bg'), '#193247'))
    draw = ImageDraw.Draw(canvas)
    phase = _number(progress, 0, 0, 1)
    phase = phase * phase * (3 - 2 * phase)
    layers = spec.get('layers')
    for layer in layers[:40] if isinstance(layers, list) else ():
        if not isinstance(layer, dict) or layer.get('shape') not in _SHAPES:
            continue
        shape = layer['shape']
        color = _color(layer.get('color'), '#fff3d8')
        start = _pose(layer.get('a'), (360, 640, 72 if shape == 'text' else 180, 0))
        finish = _pose(layer.get('b'), start)
        left, top, size, angle = (initial + (final - initial) * phase for initial, final in zip(start, finish))
        if shape == 'text':
            size = min(88, size)
            top = max(100, min(780, top))
        if size < 0.5:
            continue
        left *= 2
        top *= 2
        if shape == 'text':
            _label(canvas, layer.get('text'), color, (left, top), 2 * size, angle)
            continue
        if shape in ('circle', 'ring'):
            bounds = (left - size, top - size, left + size, top + size)
            if shape == 'circle':
                draw.ellipse(bounds, fill=color)
            else:
                draw.ellipse(bounds, outline=color, width=max(2, round(size * 0.075)))
            continue
        points = _points(layer.get('points'))
        if shape == 'star':
            points = [(math.sin(index * math.pi / 5) * radius, -math.cos(index * math.pi / 5) * radius)
                      for index, radius in enumerate((0.5, 0.21) * 5)]
        elif shape == 'rect':
            points = [(-0.5, -0.3), (0.5, -0.3), (0.5, 0.3), (-0.5, 0.3)]
        elif shape == 'line' and len(points) < 2:
            points = [(-0.5, 0), (0.5, 0)]
        elif len(points) < 3 and shape == 'polygon':
            continue
        horizontal = math.cos(math.radians(angle)) * 2 * size
        vertical = math.sin(math.radians(angle)) * 2 * size
        vertices = [(round(left + horizontal * across - vertical * down),
                     round(top + vertical * across + horizontal * down)) for across, down in points]
        if shape == 'line':
            width = max(2, min(48, round(size * 0.045)))
            draw.line(vertices, fill=color, width=width, joint='curve')
            radius = width / 2
            for across, down in (vertices[0], vertices[-1]):
                draw.ellipse((across - radius, down - radius, across + radius, down + radius), fill=color)
        else:
            draw.polygon(vertices, fill=color)
    return canvas.resize(_SIZE, Image.Resampling.LANCZOS)
