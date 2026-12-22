import base64
import io
import math
import os
from concurrent.futures import ThreadPoolExecutor
import re
import subprocess
from datetime import date
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
from imageio_ffmpeg import get_ffmpeg_exe
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageOps

from .film_animation import animate
from .film_direction import accent, motion_frames, render_motion, review
from .film_music import compose
from .film_scenes import scene_frame
from .film_type import INK, PAPER, _font, decorate


SIZE = (720, 1280)
FPS = 24
PER_BEAT = FPS // 2
SCENES = ('portal', 'ticket', 'orbit', 'city', 'art')
CUTS = ('iris', 'zoom', 'flash', 'whip', 'strips', 'hard')


def timeline(plan):
    shots = plan['shots']
    real = sum(shot.get('beats', 7) for shot in shots)
    bridges = {index for index, shot in enumerate(shots) if shot.get('scene') in SCENES}
    for index in [*range(len(shots) - 1, -1, -2), *range(len(shots))]:
        if len(bridges) * 12 >= math.ceil(real * 2 / 3):
            break
        bridges.add(index)
    generated = max(4 * len(bridges), math.ceil(real * 2 / 3))
    length, extra = divmod(generated, len(bridges))
    sequence = []
    for index, shot in enumerate(shots):
        sequence.append((False, shot, shot.get('beats', 7)))
        if index in bridges:
            if shot.get('scene') not in SCENES:
                shot = dict(shot, scene='art', line=shot.get('headline') or plan['title'],
                            spec=dict(bg='#94d9ff', layers=[dict(shape='ring', color=color,
                                      a=[90 * number, 580, 45, 0], b=[360, 580, 150 * number, 75])
                                      for number, color in enumerate(['#ffd382', '#f3a9ad', '#58d5c2', '#cbb1f6'], 1)]))
            sequence.append((True, shot, length + int(extra > 0)))
            extra -= 1
    return sequence


def _ease(value):
    value = min(1, max(0, value))
    return value * value * (3 - 2 * value)


def _mounted(frame, background=None):
    if frame.size == SIZE:
        return frame
    if background is None:
        blur = ImageOps.fit(frame, (90, 160)).filter(ImageFilter.GaussianBlur(9))
        background = ImageEnhance.Brightness(blur).enhance(.65).resize(SIZE)
    photo = ImageOps.contain(frame, SIZE)
    result = background.copy()
    result.paste(photo, ((720 - photo.width) // 2, (1280 - photo.height) // 2))
    return result


def _photos(path, motion, frames):
    with Image.open(path) as source:
        source.draft('RGB', (1100, 1800))
        photo = ImageOps.exif_transpose(source).convert('RGB')
    photo.thumbnail((2100, 2100))
    if not .45 < photo.width / photo.height < .88:
        photo = _mounted(photo)
    width = min(photo.width, photo.height * 9 / 16)
    for step in range(frames):
        fraction = _ease(step / (frames - 1))
        zoom = 1.1 if motion in ('left', 'right') else 1 + .2 * (1 - fraction if motion == 'pull' else fraction)
        view_width = width / zoom
        view_height = view_width * 16 / 9
        center = {'left': .94 - .88 * fraction, 'right': .06 + .88 * fraction}.get(motion, .5)
        left = max(0, (photo.width - view_width) * center)
        top = max(0, (photo.height - view_height) * .45)
        bounds = (left, top, min(photo.width, left + view_width), min(photo.height, top + view_height))
        yield photo.resize(SIZE, Image.Resampling.BILINEAR, box=bounds)


def _videos(path, frames, peak):
    command = [get_ffmpeg_exe(), '-nostdin', '-hide_banner', '-protocol_whitelist', 'file,pipe', '-f', 'mov']
    probe = subprocess.run([*command, '-i', str(path)], stderr=subprocess.PIPE, timeout=12)
    result = re.search(rb'Duration: (\d+):(\d+):([\d.]+)', probe.stderr)
    seconds = frames / FPS
    duration = sum(float(part) * unit for part, unit in zip(result.groups(), (3600, 60, 1))) if result else seconds
    stretch = min(4, seconds / max(.05, min(seconds * 1.45, duration)))
    filters = f'setpts=(PTS-STARTPTS)*{stretch:.6f},fps={FPS},scale=720:1280:force_original_aspect_ratio=decrease'
    start = max(0, min(duration - seconds / stretch, duration * peak - .55 * seconds / stretch))
    params = [*command, '-loglevel', 'error', '-ss', f'{start:.6f}', '-i', str(path), '-an', '-vf', filters,
              '-frames:v', str(frames), '-pix_fmt', 'rgb24', '-vcodec', 'ppm', '-f', 'image2pipe', '-']
    frame = None
    with subprocess.Popen(params, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as process:
        try:
            for step in range(frames):
                marker = process.stdout.readline()
                if marker == b'P6\n':
                    width, height = map(int, process.stdout.readline().split())
                    process.stdout.readline()
                    frame = _mounted(Image.frombytes('RGB', (width, height), process.stdout.read(width * height * 3)))
                elif frame is None or marker:
                    raise ValueError('视频内容无法解码')
                yield frame.copy()
        finally:
            if process.poll() is None:
                process.kill()


@lru_cache(maxsize=1)
def _shade():
    gradient = Image.new('L', (1, 1280))
    gradient.putdata([int(150 * _ease(1 - row / 228) + 153 * _ease((row - 786) / 490)) for row in range(1280)])
    return gradient.resize(SIZE)


def _cut(frame, kind, strength, incoming):
    amount = _ease(strength)
    if kind == 'hard' or amount <= 0:
        return frame
    tint = '#fff3ba' if kind == 'flash' else '#95d9ff'
    if kind == 'zoom':
        edge = int(amount * 153)
        bound = int(edge * 16 / 9)
        frame = frame.crop((edge, bound, 720 - edge, 1280 - bound)).resize(SIZE)
        frame = frame.filter(ImageFilter.GaussianBlur(amount * 7))
    if kind in ('zoom', 'flash'):
        return Image.blend(frame, Image.new('RGB', SIZE, tint), amount ** 3)
    draw = ImageDraw.Draw(frame)
    if kind == 'iris':
        mask = Image.new('L', SIZE, 255)
        radius = int(750 * (1 - amount))
        ImageDraw.Draw(mask).ellipse((360 - radius, 640 - radius, 360 + radius, 640 + radius), 0)
        frame.paste('#ffbfd2', (0, 0, *SIZE), mask)
        draw.ellipse((360 - radius, 640 - radius, 360 + radius, 640 + radius), outline='#fff1bf', width=10)
    elif kind == 'strips':
        for strip in range(6):
            height = round(1420 * _ease(amount * 1.5 - strip * .1))
            top = 1340 - height if incoming else -120
            draw.rounded_rectangle((120 * strip, top, 120 * strip + 120, top + height + 60), 60,
                                   ('#ffc9dd', '#fff1aa', '#bde9ff')[strip % 3])
    else:
        edge = int(932 * amount) - 106
        if incoming:
            edge = 720 - edge
        side = 720 if incoming else 0
        draw.polygon([(side, 0), (edge + 100, 0), (edge - 100, 1280), (side, 1280)], tint)
        draw.line((edge + 100, 0, edge - 100, 1280), '#ffe983', 18)
    return frame


def _frames(items, plan, sequence, preview=False):
    last = None
    for number, (generated, shot, beats) in enumerate(sequence):
        frames = beats * PER_BEAT
        item = items[shot['index']]
        if generated and shot.get('animation'):
            source = motion_frames(shot['animation'], frames)
        elif generated and shot.get('illustration'):
            source = _photos(shot['illustration'], shot.get('pan', 'pull'), frames)
        elif generated:
            source = (scene_frame(shot, step / (frames - 1), final=number == len(sequence) - 1) for step in range(frames))
        elif item['kind'] == 'image':
            source = _photos(item['path'], shot['motion'], frames)
        else:
            source = _videos(item['path'], frames, shot.get('peak', .5))
        samples = {round(frames * .43), round(frames * .69)} if not generated else {round(frames * .54)}
        for step, frame in enumerate(source):
            if preview and step not in samples:
                if step > max(samples):
                    break
                continue
            fraction = step / (frames - 1)
            if not generated:
                frame = ImageEnhance.Color(frame).enhance(1.12)
                frame.paste('#322c53', (0, 0, *SIZE), _shade().point(lambda value: value // 2))
            if not generated:
                sticker = shot.get('decal')
                if shot.get('hideSticker') or accent(frame, shot, step):
                    pass
                elif sticker is not None and .19 < fraction < .87:
                    scale = min(_ease((fraction - .19) * 8), _ease((.87 - fraction) * 9))
                    size = max(1, int(138 * scale))
                    layer = sticker.resize((size, size)).rotate(7 * math.sin(fraction * 10), expand=True)
                    top = 955 if shot.get('position') in ('top', 'right') else 246
                    horizontal = 125 if shot.get('stickerSide') == 'left' else 595
                    frame.paste(layer, (horizontal - layer.width // 2, top - layer.height // 2), layer)
                elif sticker is None:
                    animate(frame, shot.get('effect'), fraction)
                opening = number == 0
                closing = number >= len(sequence) - 2 and not any(not entry[0] for entry in sequence[number+1:]) and not shot.get('quoted')
                begin = .24 if opening else 0
                end = .76 if closing else 1
                if fraction < begin:
                    decorate(frame, {}, fraction, 0, 2, plan['title'], '')
                elif fraction >= end:
                    decorate(frame, {}, fraction, 1, 2, '', plan['ending'])
                else:
                    phase = (fraction - begin) / (end - begin)
                    second = bool(shot.get('after')) and phase >= .5
                    words = dict(shot, caption=shot['after']) if second else shot
                    decorate(frame, words, phase, 1, 3, '', '')
            if last is not None and step < 10 and (generated or sequence[number - 1][0]):
                amount = _ease((step + 1) / 10)
                if generated:
                    focus = shot.get('motionDesign', {}).get('focus', [.5, .5])
                    center = (int(720 * focus[0]), int(1280 * focus[1]))
                    radius = int(1490 * amount)
                    mask = Image.new('L', SIZE)
                    ImageDraw.Draw(mask).ellipse((center[0]-radius, center[1]-radius, center[0]+radius, center[1]+radius), 255)
                    frame = Image.composite(frame, last, mask.filter(ImageFilter.GaussianBlur(25)))
                else:
                    frame = Image.blend(last, frame, amount)
            elif number and step < 8:
                previous = sequence[number - 1][1]
                kind = previous.get('cut') if not sequence[number - 1][0] else None
                frame = _cut(frame, kind if kind in CUTS else CUTS[number % 5], (8 - step) / 8, True)
            elif number + 1 < len(sequence) and not generated and not sequence[number + 1][0] and frames - step <= 8:
                kind = shot.get('cut') if not generated else None
                frame = _cut(frame, kind if kind in CUTS else CUTS[(number + 1) % 5], (9 - frames + step) / 8, False)
            if step == frames - 1:
                last = frame.copy()
            if not generated:
                label = date.fromisoformat(item['date']).strftime('%Y . %m . %d')
                draw = ImageDraw.Draw(frame, 'RGBA')
                draw.rounded_rectangle((39, 46, 296, 105), 22, (255, 252, 235, 239))
                draw.ellipse((55, 67, 71, 83), '#ff89a6')
                draw.text((84, 75), label, font=_font('georgia.ttf', 30), anchor='lm', fill=INK)
            yield (generated, shot, frame) if preview else frame


def _illustrate(sequence, folder):
    key = os.getenv('BAIZE_FILM_KEY')
    if not key or os.getenv('BAIZE_FILM_ILLUSTRATE') == '0':
        return

    def paint(shot):
        sheet = shot.get('sheet', False)
        prompt = ('Hand-painted gouache '
                  'and colored pencil, textured paper, warm sunlight, bright lemon, candy pink and sky blue. '
                  'Playful Japanese stationery editorial illustration. No people, '
                  'no letters or borders. Subject: ' + shot['visual'])
        prompt += (' Exactly FOUR isolated die-cut stickers on pure white, 2 by 2 equal grid, no grid lines. '
                   'Each sticker centered in its own quadrant with generous white margins. In reading order.' if sheet else
                   ' Single full bleed vertical painting, center for 9:16 crop, bright window light, tangible paper grain.')
        try:
            response = httpx.post('https://api.kksj.org/v1/images/generations', timeout=95,
                                  headers={'Authorization': f'Bearer {key}'},
                                  json=dict(model='gpt-image-2.6', size='1024x1024' if sheet else '1024x1536', n=1, prompt=prompt))
            response.raise_for_status()
            raw = base64.b64decode(response.json()['data'][0]['b64_json'], validate=True)
            path = folder / f"art-{shot['index']}.jpg"
            with Image.open(io.BytesIO(raw)) as image:
                if image.width * image.height > 8_000_000:
                    return
                if sheet:
                    grid = image.convert('RGB').resize((768, 768))
                    for number, target in enumerate(real):
                        left, top = (number % 2) * 384, (number // 2) * 384
                        tile = grid.crop((left, top, left + 384, top + 384)).convert('RGBA')
                        ImageDraw.floodfill(tile, (0, 0), (255, 255, 255, 0), thresh=48)
                        if tile.getbbox():
                            target['decal'] = tile
                    return
                image.convert('RGB').save(path, quality=96)
            shot['illustration'] = path
        except (httpx.HTTPError, KeyError, ValueError, TypeError, IndexError, OSError, Image.DecompressionBombError):
            return

    targets = [shot for generated, shot, _ in sequence if generated and shot.get('visual') and not shot.get('illustration')
               and shot.get('motionDesign', {}).get('stage', 'illustration') == 'illustration']
    real = [shot for generated, shot, _ in sequence if not generated and shot.get('sticker')][:4]
    jobs = targets[:6]
    if real:
        objects = [shot['sticker'] for shot in real] + ['yellow star', 'pink bow', 'blue flower']
        jobs.append(dict(sheet=True, visual=', '.join(objects[:4]), index='stickers'))
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(paint, jobs))


def render_film(items: list[dict], plan: dict, output: Path) -> tuple[int, int]:
    sequence = timeline(plan)
    with TemporaryDirectory(dir=output.parent) as folder:
        sequence = [(generated, shot.copy(), beats) for generated, shot, beats in sequence]
        _illustrate(sequence, Path(folder))
        render_motion(sequence, Path(folder))
        review(sequence, _frames(items, plan, sequence, preview=True))
        music = Path(folder) / 'score.wav'
        compose(music, [beats for _, _, beats in sequence])
        command = [get_ffmpeg_exe(), '-hide_banner', '-loglevel', 'error', '-f', 'rawvideo', '-pix_fmt', 'rgb24',
                   '-s', '720x1280', '-r', str(FPS), '-i', 'pipe:0', '-i', str(music), '-c:v', 'libx264',
                   '-pix_fmt', 'yuv420p', '-preset', 'veryfast', '-crf', '17', '-threads', '4',
                   '-c:a', 'aac', '-b:a', '160k', '-movflags', '+faststart', str(output)]
        with subprocess.Popen(command, stdin=subprocess.PIPE) as encoder:
            try:
                for frame in _frames(items, plan, sequence):
                    encoder.stdin.write(frame.tobytes())
                encoder.stdin.close()
                if encoder.wait(timeout=30):
                    raise RuntimeError('成片编码失败')
            finally:
                if encoder.poll() is None:
                    encoder.kill()
        return (sum('illustration' in shot for generated, shot, _ in sequence if generated),
                sum('decal' in shot for generated, shot, _ in sequence if not generated))
